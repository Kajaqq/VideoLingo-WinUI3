"""Choices and checks of the settings, shared by the Streamlit sidebar and the local API.

No Streamlit here: the API and a native front end import this module too.
"""
import importlib.util
import time

# ------------
# choices
# ------------

# The languages shown first keep the order of the old dropdown
LANGUAGE_LABELS = {
    "en": "🇺🇸 English", "zh": "🇨🇳 简体中文", "es": "🇪🇸 Español", "ru": "🇷🇺 Русский",
    "fr": "🇫🇷 Français", "de": "🇩🇪 Deutsch", "it": "🇮🇹 Italiano", "ja": "🇯🇵 日本語",
    "yue": "🇭🇰 粵語", "ko": "🇰🇷 한국어", "pt": "🇵🇹 Português", "ar": "🇸🇦 العربية",
    "id": "🇮🇩 Bahasa Indonesia", "th": "🇹🇭 ไทย", "vi": "🇻🇳 Tiếng Việt", "tr": "🇹🇷 Türkçe",
    "hi": "🇮🇳 हिन्दी", "ms": "🇲🇾 Bahasa Melayu", "nl": "🇳🇱 Nederlands", "sv": "🇸🇪 Svenska",
    "da": "🇩🇰 Dansk", "fi": "🇫🇮 Suomi", "pl": "🇵🇱 Polski", "cs": "🇨🇿 Čeština",
    "fil": "🇵🇭 Filipino", "fa": "🇮🇷 فارسی", "el": "🇬🇷 Ελληνικά", "ro": "🇷🇴 Română",
    "hu": "🇭🇺 Magyar", "mk": "🇲🇰 Македонски",
}

ASR_RUNTIMES = ("local", "elevenlabs", "mai")
LOCAL_BACKENDS = ("qwen", "whisperx")
MAI_PROVIDERS = ("azure", "openrouter")
YTB_RESOLUTIONS = ("360", "1080", "best")


def recognition_languages(configured=None):
    """Label -> code for the recognition language dropdown: every Qwen3-ASR language."""
    from core.asr_backend.qwen_asr_local import ISO_TO_QWEN

    langs = {"Auto": "auto"}
    for code in [*LANGUAGE_LABELS, *ISO_TO_QWEN]:
        if code in ISO_TO_QWEN and code not in langs.values():
            langs[LANGUAGE_LABELS.get(code, ISO_TO_QWEN[code])] = code
    # A code set by hand in config.yaml (WhisperX and ElevenLabs know more languages) stays selectable
    if configured not in langs.values():
        langs[str(configured)] = configured
    return langs


def enum_settings():
    """Settings with a fixed set of values: dotted key -> allowed values."""
    from core.utils.subtitle_style import BURN_MODES
    return {
        "whisper.runtime": ASR_RUNTIMES,
        "whisper.backend": LOCAL_BACKENDS,
        "whisper.mai_provider": MAI_PROVIDERS,
        "subtitle.sub_video_subtitles": BURN_MODES,
        "subtitle.dub_video_subtitles": BURN_MODES,
        "ytb_resolution": YTB_RESOLUTIONS,
    }


def is_installed(module):
    return importlib.util.find_spec(module) is not None


def setting_options(configured_language=None):
    """Everything a settings page needs to fill its dropdowns."""
    from core.utils.config_utils import load_key_or
    return {
        "recognition_languages": [{"code": code, "label": label}
                                  for label, code in recognition_languages(configured_language).items()],
        "enums": {key: list(values) for key, values in enum_settings().items()},
        "whisperx_installed": is_installed("whisperx"),
        "demucs_available": is_installed("demucs"),
        "video_formats": list(load_key_or("allowed_video_formats", [])),
        "audio_formats": list(load_key_or("allowed_audio_formats", [])),
    }


# ------------
# LLM checks
# ------------

def fetch_model_list(base_url, api_key):
    """Fetch available models from OpenAI-compatible /v1/models endpoint."""
    import requests
    from core.utils.ask_gpt import is_local_endpoint, normalize_base_url

    if not base_url or (not api_key and not is_local_endpoint(base_url)):
        return []
    url = normalize_base_url(base_url) + "/models"
    try:
        resp = requests.get(
            url, headers={"Authorization": f"Bearer {api_key}"} if api_key else {}, timeout=10
        )
        resp.raise_for_status()
        data = resp.json().get("data", [])
        return sorted([m["id"] for m in data if "id" in m])
    except Exception:
        return []


def check_api():
    """Returns (is_valid, error): one request without retries, never answered from the cache."""
    from core.utils.ask_gpt import ask_gpt
    try:
        resp = ask_gpt.__wrapped__(
            f"This is a test ({time.time():.0f}), response 'message':'success' in json format.",
            resp_type="json",
            log_title="None",
        )
        if resp.get("message") == "success":
            return True, ""
        return False, f"Unexpected response: {str(resp)[:300]}"
    except Exception as e:
        return False, f"{type(e).__name__}: {str(e)[:500]}"
