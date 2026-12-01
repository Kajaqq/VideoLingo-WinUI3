from ruamel.yaml import YAML
import copy
import hashlib
import os
import threading
import unicodedata

CONFIG_PATH = 'config.yaml'
lock = threading.Lock()

yaml = YAML()
yaml.preserve_quotes = True

# -----------------------
# load & update config
# -----------------------

# Parsing config.yaml with ruamel takes ~10 ms and the LLM steps read several keys per request
# from many threads, so the parsed file is kept until its path, size or modification time changes.
_cache = {"stamp": None, "data": None}


def _stamp(path):
    stat = os.stat(path)
    return os.path.abspath(path), stat.st_mtime_ns, stat.st_size


def _cached_config():
    """The parsed config.yaml; call with `lock` held (the shared YAML instance is not thread-safe)."""
    stamp = _stamp(CONFIG_PATH)
    if _cache["stamp"] != stamp:
        with open(CONFIG_PATH, 'r', encoding='utf-8') as file:
            _cache["data"] = yaml.load(file)
        _cache["stamp"] = stamp
    return _cache["data"]


def _forget_config():
    _cache["stamp"] = _cache["data"] = None


def load_key(key):
    with lock:
        value = _cached_config()
        for k in key.split('.'):
            if isinstance(value, dict) and k in value:
                value = value[k]
            else:
                raise KeyError(f"Key '{k}' not found in configuration")
        # Callers may change what they get; the cached copy must stay as the file says
        return copy.deepcopy(value) if isinstance(value, (dict, list)) else value

def load_key_or(key, default):
    """Read an optional key; config.yaml files written before the key existed keep working."""
    try:
        return load_key(key)
    except KeyError:
        return default

def update_key(key, new_value, add_missing=False):
    """Set an existing key; add_missing=True also creates a new leaf (settings added after the user's config.yaml)."""
    with lock:
        with open(CONFIG_PATH, 'r', encoding='utf-8') as file:
            data = yaml.load(file)

        keys = key.split('.')
        current = data
        for k in keys[:-1]:
            if isinstance(current, dict) and k in current:
                current = current[k]
            else:
                return False

        if isinstance(current, dict) and (keys[-1] in current or add_missing):
            current[keys[-1]] = new_value
            # Keep manual source-language changes atomic for UI and CLI callers.
            if key == "whisper.language" and new_value != "auto":
                current["detected_language"] = new_value
            with open(CONFIG_PATH, 'w', encoding='utf-8') as file:
                yaml.dump(data, file)
            _forget_config()
            return True
        else:
            raise KeyError(f"Key '{keys[-1]}' not found in configuration")


# -----------------------
# batched, versioned updates (local API)
# -----------------------

class ConfigConflict(Exception):
    """config.yaml changed since the version the caller read."""


def _version(raw):
    return hashlib.sha256(raw).hexdigest()


def _parse(raw):
    # Like reading in text mode: CRLF files must not leave \r in the comments that are written back
    return yaml.load(raw.decode('utf-8').replace('\r\n', '\n'))


def load_config():
    """(data, version) from one read of config.yaml; version is the SHA-256 of its bytes."""
    # The shared YAML instance is not thread-safe: parse under the lock too
    with lock:
        with open(CONFIG_PATH, 'rb') as file:
            raw = file.read()
        return _parse(raw), _version(raw)


def _check_type(key, current, value):
    if current is None:
        return value
    if isinstance(current, bool):
        ok = isinstance(value, bool)
    elif isinstance(current, int):
        ok = isinstance(value, int) and not isinstance(value, bool)
    elif isinstance(current, float):
        ok = isinstance(value, (int, float)) and not isinstance(value, bool)
        value = float(value) if ok else value
    elif isinstance(current, str):
        ok = isinstance(value, str)
        # Keep the quoting style of the file ('...' stays '...')
        value = type(current)(value) if ok and type(current) is not str else value
    elif isinstance(current, list):
        ok = isinstance(value, list)
    elif isinstance(current, dict):
        ok = isinstance(value, dict)
    else:
        ok = type(value) is type(current)
    if not ok:
        raise ValueError(f"'{key}' expects {type(current).__name__}, got {type(value).__name__}")
    return value


def update_keys(changes, expected_version=None, addable=None):
    """Apply {dotted_key: value} with one atomic write, all or nothing; returns the new version.

    A key must exist, unless it is in `addable` ({dotted_key: example value}), whose missing
    parents are created too. Values must have the type of the current (or example) value.
    """
    addable = addable or {}
    with lock:
        with open(CONFIG_PATH, 'rb') as file:
            raw = file.read()
        if expected_version is not None and _version(raw) != expected_version:
            raise ConfigConflict("config.yaml changed since it was read")
        data = _parse(raw)

        for key, value in changes.items():
            keys = key.split('.')
            current = data
            for k in keys[:-1]:
                if isinstance(current, dict) and k not in current and key in addable:
                    current[k] = {}
                if not isinstance(current, dict) or not isinstance(current.get(k), dict):
                    raise KeyError(f"Key '{key}' not found in configuration")
                current = current[k]
            if keys[-1] in current:
                value = _check_type(key, current[keys[-1]], value)
            elif key in addable:
                value = _check_type(key, addable[key], value)
            else:
                raise KeyError(f"Key '{key}' not found in configuration")
            current[keys[-1]] = value
            if key == "whisper.language" and value != "auto":
                current["detected_language"] = value

        tmp = CONFIG_PATH + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as file:
            yaml.dump(data, file)
        os.replace(tmp, CONFIG_PATH)
        _forget_config()
        with open(CONFIG_PATH, 'rb') as file:
            return _version(file.read())


# basic utils
def get_source_language():
    whisper = load_key("whisper")
    language = whisper["language"]
    if language == "auto":
        language = whisper.get("detected_language")
    if not isinstance(language, str) or not language or language == "auto":
        raise ValueError("Source language is unknown. Run transcription first or select a language.")
    return language


# Written without spaces between words. Any other language (everything else Qwen3-ASR or
# WhisperX can detect, e.g. ko, vi, pt, ar) joins with a space unless config.yaml says otherwise.
LANGUAGES_WITHOUT_SPACE = {"zh", "yue", "ja", "th", "lo", "km", "my", "bo"}


def get_joiner(language):
    if language in load_key_or('language_split_with_space', []):
        return " "
    elif language in load_key_or('language_split_without_space', []):
        return ""
    if not isinstance(language, str) or not language or language == "auto":
        raise ValueError(f"Unsupported language code: {language!r}")
    return "" if language.lower() in LANGUAGES_WITHOUT_SPACE else " "


# Scripts that are written without spaces; their letters never get a space from join_words.
_UNSPACED_SCRIPTS = ("CJK", "HIRAGANA", "KATAKANA", "HALFWIDTH KATAKANA", "IDEOGRAPHIC", "BOPOMOFO",
                     "THAI", "LAO", "KHMER", "MYANMAR", "TIBETAN")


def _spaced_word_char(char):
    """A letter or digit of a script written with spaces (Latin, Cyrillic, Hangul, digits, ...)."""
    if not char.isalnum():
        return False
    try:
        return not unicodedata.name(char).startswith(_UNSPACED_SCRIPTS)
    except ValueError:
        return True


def get_text_joiner(text):
    """Joiner for text whose language code is unknown (translations): follow its script."""
    letters = [char for char in str(text) if char.isalpha()]
    unspaced = sum(1 for char in letters if not _spaced_word_char(char))
    return "" if unspaced * 2 > len(letters) else " "


def join_words(words, joiner):
    """Join words/tokens with the language joiner, keeping code-switched words apart.

    With the "" joiner (zh/ja/th...), a space is added only between two words of spaced
    scripts: when the left part ends and the right part starts with such a letter/digit
    ("Hello" + "Fiona" -> "Hello Fiona"), or the left ends with ASCII ,.!?;: and the right
    starts with such a letter ("Hello," + "Fiona"). CJK next to CJK and CJK next to Latin stay
    unspaced as before ("有个" + "meeting" + "啊" -> "有个meeting啊"). Consecutive digits
    stay together (Japanese tokenizers split years into single digits). The " " joiner is unchanged.
    """
    words = [str(word) for word in words]
    if joiner:
        return joiner.join(words)
    text = ""
    for word in words:
        if text and word:
            left, right = text[-1], word[0]
            if (not (left.isdecimal() and right.isdecimal())
                    and _spaced_word_char(right)
                    and (_spaced_word_char(left) or (left in ",.!?;:" and right.isalpha()))):
                text += " "
        text += word
    return text

if __name__ == "__main__":
    print(load_key('language_split_with_space'))
