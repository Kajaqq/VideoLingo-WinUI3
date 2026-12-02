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
# OpenRouter only; "" leaves the choice to OpenRouter / the model
OPENROUTER_SORTS = ("", "price", "throughput", "latency")
OPENROUTER_EFFORTS = ("", "none", "minimal", "low", "medium", "high", "xhigh")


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
    from core.utils.subtitle_style import BURN_MODES, VIDEO_OUTPUTS, VIDEO_OUTPUT_KEY
    return {
        "whisper.runtime": ASR_RUNTIMES,
        "whisper.backend": LOCAL_BACKENDS,
        "whisper.mai_provider": MAI_PROVIDERS,
        "subtitle.sub_video_subtitles": BURN_MODES,
        "subtitle.dub_video_subtitles": BURN_MODES,
        VIDEO_OUTPUT_KEY: VIDEO_OUTPUTS,
        "ytb_resolution": YTB_RESOLUTIONS,
        "api.openrouter.sort": OPENROUTER_SORTS,
        "api.openrouter.reasoning_effort": OPENROUTER_EFFORTS,
    }


def is_installed(module):
    return importlib.util.find_spec(module) is not None


def demucs_available():
    """Whether vocal separation can be turned on: installed, or installable by the next
    `uv run start.py` (the `demucs` extra), which has no Intel macOS build."""
    import platform
    intel_mac = platform.system() == "Darwin" and platform.machine() == "x86_64"
    return is_installed("demucs") or not intel_mac


def setting_options(configured_language=None):
    """Everything a settings page needs to fill its dropdowns."""
    from core.utils.config_utils import load_key_or
    return {
        "recognition_languages": [{"code": code, "label": label}
                                  for label, code in recognition_languages(configured_language).items()],
        "enums": {key: list(values) for key, values in enum_settings().items()},
        "whisperx_installed": is_installed("whisperx"),
        "demucs_available": demucs_available(),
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


def per_million(price):
    """OpenRouter prices are USD per token as strings; routers use "-1" (unknown)."""
    try:
        value = float(price)
    except (TypeError, ValueError):
        return None
    return round(value * 1_000_000, 4) if value >= 0 else None


def fetch_model_details(base_url, api_key):
    """Price, context and JSON support per model from OpenRouter's /models; [] for other servers."""
    import requests
    from core.utils.ask_gpt import is_openrouter, normalize_base_url

    if not base_url or not is_openrouter(base_url):
        return []
    try:
        resp = requests.get(normalize_base_url(base_url) + "/models",
                            headers={"Authorization": f"Bearer {api_key}"} if api_key else {}, timeout=10)
        resp.raise_for_status()
        data = resp.json().get("data", [])
    except Exception:
        return []
    details = []
    for model in data:
        if "id" not in model:
            continue
        pricing = model.get("pricing") or {}
        parameters = model.get("supported_parameters") or []
        details.append({
            "id": model["id"],
            "name": model.get("name") or model["id"],
            "context_length": model.get("context_length"),
            "prompt_price": per_million(pricing.get("prompt")),
            "completion_price": per_million(pricing.get("completion")),
            "json": "response_format" in parameters or "structured_outputs" in parameters,
            "reasoning": "reasoning" in parameters,
        })
    return sorted(details, key=lambda m: m["id"])


def fetch_credits(base_url, api_key):
    """Usage and limit of an OpenRouter key from /key; None for other servers or on errors."""
    import requests
    from core.utils.ask_gpt import is_openrouter, normalize_base_url

    if not base_url or not api_key or not is_openrouter(base_url):
        return None
    try:
        resp = requests.get(normalize_base_url(base_url) + "/key",
                            headers={"Authorization": f"Bearer {api_key}"}, timeout=10)
        resp.raise_for_status()
        data = resp.json().get("data") or {}
    except Exception:
        return None
    return {key: data.get(key) for key in ("usage", "limit", "limit_remaining", "is_free_tier")}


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
