import base64
import json
import subprocess
import threading
import time
from urllib.parse import urlsplit

import requests
from rich import print as rprint

from core.asr_backend.audio_preprocess import audio_codec, audio_slice_copy, audio_slice_opus, audio_slice_wav
from core.utils import check_cancel, load_key, load_key_or, update_key

API_VERSION = "2025-10-15"
MODEL = "MAI-Transcribe-2"
CACHE_IDENTITY = f"{MODEL}:{API_VERSION}:clean:word:v1"
OPENROUTER_MODEL = "microsoft/mai-transcribe-2"
OPENROUTER_URL = "https://openrouter.ai/api/v1/audio/transcriptions"
OPENROUTER_CACHE_IDENTITY = f"{OPENROUTER_MODEL}:verbose_json:clean:word:v1"
ATTEMPTS = 3
RETRY_STATUS = {408, 429}
# Regions supported when this integration was written. A resource endpoint or
# region can also be entered manually when a region is not in this list.
REGIONS = ["eastus", "westus", "westus2", "northeurope", "southeastasia", "centralindia"]
_REGION_LOCK = threading.Lock()


def detect_region(api_key, regions=REGIONS, timeout=10):
    """Return the MAI region that accepts this key, or None.

    Speech keys are regional: the free STS token endpoint answers 200 only in the
    resource's own region, so no audio is sent and nothing is billed.
    """
    from concurrent.futures import ThreadPoolExecutor

    def accepts(region):
        try:
            response = requests.post(
                f"https://{region}.api.cognitive.microsoft.com/sts/v1.0/issueToken",
                headers={"Ocp-Apim-Subscription-Key": api_key, "Content-Length": "0"},
                timeout=timeout,
            )
            return response.status_code == 200
        except requests.RequestException:
            return False

    if not (api_key or "").strip():
        return None
    with ThreadPoolExecutor(max_workers=max(1, len(regions))) as pool:
        results = list(pool.map(accepts, regions))
    return next((region for region, ok in zip(regions, results) if ok), None)


def transcription_url(region):
    """Build the Fast Transcription URL from a region name or a full resource endpoint."""
    region = (region or "").strip().rstrip("/")
    if region.startswith("https://"):
        parsed = urlsplit(region)
        host = (parsed.hostname or "").lower()
        if (parsed.username or parsed.password or parsed.port or parsed.path or parsed.query
                or parsed.fragment or not (host.endswith(".cognitiveservices.azure.com")
                                        or host.endswith(".api.cognitive.microsoft.com"))):
            raise ValueError("Use an Azure Speech resource endpoint without a path or query")
        base = region
    elif region and region.isalnum():
        base = f"https://{region.lower()}.api.cognitive.microsoft.com"
    else:
        raise ValueError("Set whisper.mai_region to an Azure Speech region such as eastus")
    return f"{base}/speechtotext/transcriptions:transcribe?api-version={API_VERSION}"


def configured_credentials():
    """Fail before preparing media when the cloud runtime is unconfigured."""
    if selected_provider() == "openrouter":
        api_key = str(load_key_or("whisper.mai_openrouter_api_key", "") or "").strip()
        if not api_key or api_key.lower().startswith(("your_", "your ")):
            raise ValueError("Set whisper.mai_openrouter_api_key before using MAI-Transcribe via OpenRouter")
        return api_key, ""
    api_key = str(load_key_or("whisper.mai_api_key", "") or "").strip()
    if not api_key or api_key.lower().startswith(("your_", "your ")):
        raise ValueError("Set whisper.mai_api_key to an Azure Speech resource key before using MAI-Transcribe")
    region = str(load_key_or("whisper.mai_region", "") or "").strip()
    if region:
        transcription_url(region)
    return api_key, region


def selected_provider():
    provider = str(load_key_or("whisper.mai_provider", "azure") or "azure").strip().lower()
    if provider not in ("azure", "openrouter"):
        raise ValueError("whisper.mai_provider must be 'azure' or 'openrouter'")
    return provider


def request_definition(language):
    definition = {
        "enhancedMode": {
            "enabled": True,
            "model": MODEL,
            "modelOptions": {"timestamps": "word", "transcribeStyle": "clean"},
        }
    }
    if language and language != "auto":
        definition["locales"] = [language]
    return definition


def mai2whisper(result, offset=0.0):
    """Convert a MAI response into VideoLingo's WhisperX-style segments."""
    segments, locales = [], {}
    for phrase in result.get("phrases") or []:
        words = [
            {
                "word": word["text"],
                "start": offset + word["offsetMilliseconds"] / 1000,
                "end": offset + (word["offsetMilliseconds"] + word["durationMilliseconds"]) / 1000,
            }
            for word in phrase.get("words") or []
            if str(word.get("text", "")).strip()
        ]
        if not words:
            continue
        locale = phrase.get("locale")
        if locale:
            locales[locale] = locales.get(locale, 0) + len(words)
        segments.append({
            "text": phrase.get("text", "").strip(),
            "start": words[0]["start"],
            "end": words[-1]["end"],
            "words": words,
        })
    language = max(locales, key=locales.get).split("-")[0] if locales else None
    return {"segments": segments, "language": language}


def openrouter2whisper(result, offset=0.0):
    """Keep OpenRouter's word timing in the shared ASR result format."""
    words = [
        {"word": word["word"], "start": offset + word["start"],
         "end": offset + word["end"]}
        for word in result.get("words") or [] if str(word.get("word", "")).strip()
    ]
    text = str(result.get("text") or "").strip()
    if text and not words:
        raise ValueError("OpenRouter MAI-Transcribe returned text without word timestamps")
    segments = [{"text": text, "start": words[0]["start"],
                 "end": words[-1]["end"], "words": words}] if words else []
    language = result.get("language")
    return {"segments": segments, "language": language.split("-")[0] if language else None}


# Audio formats OpenRouter accepts, by the ffprobe codec name of the source:
# codec -> (OpenRouter `format`, ffmpeg muxer). The codec is sent as it is, only re-wrapped
# so that a slice can be cut; everything else is encoded to Opus.
# AAC is not here: OpenRouter lists aac and m4a, but MAI-Transcribe answers both, raw ADTS and
# MP4, with `invalid_audio` ("Format not recognised"), tested live in December 2026.
OPENROUTER_COPY_FORMATS = {
    "mp3": ("mp3", "mp3"),
    "flac": ("flac", "flac"),  # re-encoded losslessly, see OPENROUTER_LOSSLESS_CODECS
    "vorbis": ("ogg", "ogg"),
    "opus": ("ogg", "ogg"),
    **{codec: ("wav", "wav") for codec in (
        "pcm_s16le", "pcm_s24le", "pcm_s32le", "pcm_f32le", "pcm_u8", "pcm_alaw", "pcm_mulaw")},
}
# A copied FLAC keeps the sample count of the whole source in its header; FLAC to FLAC is
# bit-exact, so these are encoded again instead of copied.
OPENROUTER_LOSSLESS_CODECS = {"flac": "flac"}
# A slice copied from uncompressed or lossless audio can be large (2 minutes of 48 kHz stereo
# WAV is about 23 MB, a third more as base64); above this it is encoded to Opus instead.
OPENROUTER_MAX_COPY_BYTES = 20 * 1024 * 1024


def openrouter_audio(path, start=None, end=None):
    """(audio bytes, OpenRouter format) of the interval: the source codec when OpenRouter takes it, else Opus."""
    try:
        codec = audio_codec(path)
    except (OSError, subprocess.CalledProcessError) as error:
        rprint(f"[yellow]Could not read the audio codec of {path} ({error}); encoding to Opus[/yellow]")
        codec = None
    if codec in OPENROUTER_COPY_FORMATS:
        audio_format, muxer = OPENROUTER_COPY_FORMATS[codec]
        try:
            audio = audio_slice_copy(path, muxer, start, end, OPENROUTER_LOSSLESS_CODECS.get(codec, "copy"))
        except subprocess.CalledProcessError as error:
            detail = (error.stderr or b"").decode("utf-8", "replace").strip()[:300]
            rprint(f"[yellow]Copying the {codec} audio failed ({detail}); encoding to Opus[/yellow]")
        else:
            if audio and len(audio) <= OPENROUTER_MAX_COPY_BYTES:
                return audio, audio_format
            rprint(f"[yellow]The {codec} slice is {len(audio) / 2**20:.1f} MB; encoding to Opus[/yellow]")
    return audio_slice_opus(path, start, end), "ogg"


def transcribe_audio_mai(raw_audio_path, vocal_audio_path, start=None, end=None):
    rprint(f"[cyan]🎤 Transcribing with {MODEL}: {vocal_audio_path}[/cyan]")
    provider = selected_provider()
    api_key, region = configured_credentials()
    language = load_key("whisper.language")
    started = time.time()
    if provider == "azure" and not region:
        # Segments are transcribed in parallel: the first one detects the region for the others
        with _REGION_LOCK:
            region = str(load_key_or("whisper.mai_region", "") or "").strip()
            if not region:
                region = detect_region(api_key)
                if not region:
                    raise ValueError("The Azure Speech key was not accepted in any MAI-Transcribe region; check whisper.mai_api_key.")
                update_key("whisper.mai_region", region, add_missing=True)
    check_cancel()
    if provider == "openrouter":
        audio, audio_format = openrouter_audio(vocal_audio_path, start, end)
        url = OPENROUTER_URL
        payload = {
            "model": OPENROUTER_MODEL,
            "input_audio": {"data": base64.b64encode(audio).decode("ascii"), "format": audio_format},
            "response_format": "verbose_json", "timestamp_granularities": ["word"],
            "provider": {"options": {"azure": {"enhancedMode": {
                "modelOptions": {"transcribeStyle": "clean"}}}}},
        }
        if language and language != "auto":
            payload["language"] = language
        request_options = {"headers": {"Authorization": f"Bearer {api_key}"},
                           "json": payload, "timeout": 75}
    else:
        audio = audio_slice_wav(vocal_audio_path, start, end)
        url = transcription_url(region)
        request_options = {
            "headers": {"Ocp-Apim-Subscription-Key": api_key},
            "files": {
                "audio": ("audio.wav", audio, "audio/wav"),
                "definition": (None, json.dumps(request_definition(language)), "application/json"),
            },
            "timeout": 600,
        }
    for attempt in range(1, ATTEMPTS + 1):
        check_cancel()
        try:
            response = requests.post(url, **request_options)
        except (requests.ConnectionError, requests.Timeout) as error:
            if attempt == ATTEMPTS:
                raise
            rprint(f"[yellow]MAI-Transcribe connection failed ({error}); retrying {attempt}/{ATTEMPTS - 1}[/yellow]")
        else:
            retryable = response.status_code in RETRY_STATUS or 500 <= response.status_code < 600
            if response.ok or not retryable or attempt == ATTEMPTS:
                break
            rprint(f"[yellow]MAI-Transcribe HTTP {response.status_code}; retrying {attempt}/{ATTEMPTS - 1}[/yellow]")
        time.sleep(5 * attempt)
    if not response.ok:
        detail = response.text[:500].replace(api_key, "[REDACTED]")
        raise RuntimeError(f"MAI-Transcribe request failed: HTTP {response.status_code} {detail}")

    parsed = (openrouter2whisper if provider == "openrouter" else mai2whisper)(
        response.json(), start or 0.0)
    rprint(f"[green]✓ Transcription completed in {time.time() - started:.2f} seconds[/green]")
    return parsed
