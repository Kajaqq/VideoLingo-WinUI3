from core.utils import *
import subprocess
from core.asr_backend.audio_preprocess import (process_transcription, convert_video_to_audio, prepare_audio_for_asr,
                                               split_audio, save_results, normalize_audio_volume, extract_audio_stream)
from core._1_ytdlp import find_media_file
from core.utils.models import *
from core.asr_backend import transcription_cache as cache

def local_backend(whisper):
    """Local ASR backend: "qwen" (default) or "whisperx" (install the packages yourself)."""
    backend = str(whisper.get("backend", "qwen")).lower()
    if backend not in ("qwen", "whisperx"):
        raise ValueError(f"whisper.backend must be 'qwen' or 'whisperx', got {backend!r}")
    return backend

WHISPERX_NOT_INSTALLED = (
    "WhisperX is not installed. "
    "Run uv run start.py --whisperx to add it (docs/pages/docs/whisperx-manual.en-US.md), "
    "or set whisper.backend to qwen."
)

def prepare_audio(media_file, media_type, demucs):
    """The audio of the input for the recognition and the dubbing. Returns the audio with the voice."""
    if media_type == "video":
        convert_video_to_audio(media_file)
    else:
        prepare_audio_for_asr(media_file)

    # Demucs vocal separation:
    if not demucs:
        return _RAW_AUDIO_FILE
    from importlib.util import find_spec
    if find_spec("demucs") is None:
        raise RuntimeError("Vocal separation is not installed. Restart VideoLingo with `uv run start.py` "
                           "(it installs Demucs when demucs is on), or turn it off in settings.")
    from core.asr_backend.demucs_vl import demucs_audio
    demucs_audio()
    return normalize_audio_volume(_VOCAL_AUDIO_FILE, _VOCAL_AUDIO_FILE, format="mp3")

@check_file_exists(_2_CLEANED_CHUNKS)
def transcribe():
    runtime = load_key("whisper.runtime")
    if runtime not in ("local", "elevenlabs", "mai"):
        raise ValueError("Select local, elevenlabs or mai for whisper.runtime. The 302.ai WhisperX cloud service has been retired.")
    if runtime == "local" and local_backend(load_key("whisper")) == "whisperx":
        from importlib.util import find_spec
        if find_spec("whisperx") is None:
            raise RuntimeError(WHISPERX_NOT_INSTALLED)
    if runtime == "mai":
        from core.asr_backend.mai_asr import configured_credentials
        configured_credentials()
    # 1. prepare audio
    media_file, media_type = find_media_file()
    whisper = dict(load_key("whisper"))
    demucs = load_key("demucs")
    if runtime == "local":
        whisper["backend"] = local_backend(whisper)
        if whisper["backend"] == "qwen":
            from core.asr_backend import qwen_asr_local
            whisper["qwen_model"] = qwen_asr_local.model_size(whisper.get("qwen_model"))
            whisper["qwen_engine"] = qwen_asr_local.resolve_engine(whisper.get("qwen_engine"))
    key = cache.cache_key(media_file, whisper, demucs) if whisper.get("cache", True) else None
    cached = cache.read_result(key, "complete") if key else None
    vocal_audio = prepare_audio(media_file, media_type, demucs)

    # Downstream alignment/dubbing still needs the prepared audio on a cache hit.
    if cached:
        check_cancel()
        update_key("whisper.detected_language", cached["language"])
        save_results(process_transcription(cached["result"]))
        rprint("[green]Reused transcription from the content cache.[/green]")
        return

    # 3. Extract audio
    if runtime == "mai" and str(whisper.get("mai_provider", "azure")).lower() == "openrouter":
        # OpenRouter's upstream has a roughly 60-second processing timeout.
        segments = split_audio(_RAW_AUDIO_FILE, target_len=120, win=15)
    else:
        segments = split_audio(_RAW_AUDIO_FILE)
    
    # 4. Transcribe audio by clips
    all_results = []
    language = None
    if runtime == "local" and whisper["backend"] == "qwen":
        from core.asr_backend.qwen_asr_local import transcribe_audio as ts
        rprint(f"[cyan]🎤 Transcribing audio with local Qwen3-ASR {whisper['qwen_model']} + ForcedAligner...[/cyan]")
    elif runtime == "local":
        from core.asr_backend.whisperX_local import transcribe_audio as ts
        rprint("[cyan]🎤 Transcribing audio with local WhisperX...[/cyan]")
    elif runtime == "elevenlabs":
        from core.asr_backend.elevenlabs_asr import transcribe_audio_elevenlabs as ts
        rprint("[cyan]🎤 Transcribing audio with ElevenLabs API...[/cyan]")
    elif runtime == "mai":
        from core.asr_backend.mai_asr import transcribe_audio_mai as ts, selected_provider
        rprint(f"[cyan]🎤 Transcribing audio with MAI-Transcribe-2 via {selected_provider()}...[/cyan]")
    else:
        raise ValueError(f"Unsupported ASR runtime: {runtime}")

    # OpenRouter takes compressed audio: without vocal separation it gets the audio stream of the
    # input itself, copied without re-encoding (see mai_asr.openrouter_audio), instead of the MP3
    # that was transcoded from it for the other steps.
    asr_audio = vocal_audio
    if runtime == "mai" and selected_provider() == "openrouter" and not demucs:
        try:
            asr_audio = extract_audio_stream(media_file)
        except (OSError, subprocess.CalledProcessError) as error:
            rprint(f"[yellow]⚠️ Could not copy the audio stream of the input ({error}); using {vocal_audio}[/yellow]")

    def transcribe_segment(start, end):
        """(result, language) of one segment, from the cache when it has it."""
        check_cancel()
        part = f"{start}_{end}"
        cached = cache.read_result(key, part) if key else None
        if cached:
            return cached["result"], cached["language"]
        result = ts(_RAW_AUDIO_FILE, asr_audio, start, end)
        check_cancel()
        language = whisper["language"] if whisper["language"] != "auto" else result.get("language")
        if key:
            cache.write_result(key, part, result, language)
        return result, language

    total = len(segments)
    report_progress(0, total, f"Transcribed 0/{total} audio segments")
    if runtime != "mai" or total == 1:
        # Local models share this machine's GPU/CPU, and the ElevenLabs backend does not
        # retry rate limits: one segment at a time. MAI retries 429 and 5xx answers.
        results = []
        for index, (start, end) in enumerate(segments):
            results.append(transcribe_segment(start, end))
            report_progress(index + 1, total, f"Transcribed {index + 1}/{total} audio segments")
    else:
        # Cloud requests mostly wait for the server, and the segments do not depend on each other
        from concurrent.futures import ThreadPoolExecutor, as_completed
        try:
            workers = int(load_key("max_workers") or 4)
        except KeyError:
            workers = 4
        workers = max(1, min(workers, total))
        results = [None] * total
        with ThreadPoolExecutor(max_workers=workers) as executor:
            futures = {executor.submit(transcribe_segment, start, end): index
                       for index, (start, end) in enumerate(segments)}
            try:
                for done, future in enumerate(as_completed(futures), 1):
                    results[futures[future]] = future.result()
                    report_progress(done, total, f"Transcribed {done}/{total} audio segments")
            except BaseException:
                for future in futures:
                    future.cancel()
                raise

    for result, segment_language in results:
        if segment_language:
            language = segment_language
            update_key("whisper.detected_language", language)
        all_results.append(result)

    # 5. Combine results
    combined_result = {'segments': []}
    for result in all_results:
        combined_result['segments'].extend(result['segments'])
    
    # 6. Process df
    df = process_transcription(combined_result)
    check_cancel()
    if df.empty:
        # Silence (or a wrong recognition language) yields no words; later steps need at least one.
        raise ValueError("No speech was recognized in the audio. Check the source audio, "
                         "or set the recognition language explicitly and retry.")
    save_results(df)
    if key:
        cache.write_result(key, "complete", combined_result, language)
        
if __name__ == "__main__":
    transcribe()
