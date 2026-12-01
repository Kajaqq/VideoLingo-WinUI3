import os
import re
import json
import ipaddress
from threading import Lock
from urllib.parse import urlparse
import json_repair
from openai import OpenAI
from core.utils.config_utils import load_key, load_key_or
from rich import print as rprint
from core.utils.decorator import except_handler

# ------------
# cache gpt response
# ------------

LOCK = Lock()
GPT_LOG_FOLDER = 'output/gpt_log'

# Each log stays a JSON list on disk. Reading and rewriting the whole list on every request
# grew with the length of the video, under one lock for all workers. Instead, the responses of
# a file are indexed in memory once, and new entries are appended in place of the closing `]`.
# The index is read again when the file changed in another way (deleted, archived, edited).
_LOG_INDEX = {}  # absolute path -> {"stamp": (mtime_ns, size) or None, "resps": {(prompt, resp_type): resp}}


def _log_file(log_title):
    return os.path.abspath(os.path.join(GPT_LOG_FOLDER, f"{log_title}.json"))


def _file_stamp(file):
    try:
        stat = os.stat(file)
    except FileNotFoundError:
        return None
    return stat.st_mtime_ns, stat.st_size


def _log_index(file):
    """The responses of a log file by (prompt, resp_type), the first one of each; call with LOCK held."""
    stamp = _file_stamp(file)
    index = _LOG_INDEX.get(file)
    if index is None or index["stamp"] != stamp:
        resps = {}
        if stamp is not None:
            with open(file, 'r', encoding='utf-8') as f:
                for item in json.load(f):
                    resps.setdefault((item["prompt"], item["resp_type"]), item["resp"])
        index = _LOG_INDEX[file] = {"stamp": stamp, "resps": resps}
    return index


def _append_entry(file, entry):
    """Add one entry to the JSON list of `file` without rewriting the entries before it."""
    text = json.dumps(entry, ensure_ascii=False, indent=4)
    text = "\n".join("    " + line for line in text.splitlines())  # as json.dump(logs, indent=4) lays it out
    with open(file, 'r+b') as f:
        f.seek(0, os.SEEK_END)
        pos = f.tell()
        char = prev = b""
        # Find the closing bracket of the list, skipping trailing whitespace
        while pos > 0:
            f.seek(pos - 1)
            char = f.read(1)
            if not char.isspace():
                break
            pos -= 1
        if char != b"]" or pos < 2:
            raise ValueError(f"{file} is not a JSON list")
        # An empty list has `[` right before `]`
        before = pos - 1
        while before > 0:
            f.seek(before - 1)
            prev = f.read(1)
            if not prev.isspace():
                break
            before -= 1
        separator = "\n" if prev == b"[" else ",\n"
        f.seek(before)
        f.truncate()
        f.write((separator + text + "\n]").encode("utf-8"))


def _save_cache(model, prompt, resp_content, resp_type, resp, message=None, log_title="default", usage=None):
    entry = {"model": model, "prompt": prompt, "resp_content": resp_content, "resp_type": resp_type, "resp": resp, "message": message}
    if usage:
        entry.update(usage)  # cost, served_model, provider when the server reports them
    with LOCK:
        file = _log_file(log_title)
        os.makedirs(os.path.dirname(file), exist_ok=True)
        index = _log_index(file)
        try:
            if index["stamp"] is None:
                raise FileNotFoundError(file)
            _append_entry(file, entry)
        except (OSError, ValueError):
            # New file, or one that is no longer a JSON list: write it whole as before
            logs = []
            if index["stamp"] is not None:
                try:
                    with open(file, 'r', encoding='utf-8') as f:
                        logs = json.load(f)
                except ValueError:
                    logs = []
                if not isinstance(logs, list):
                    logs = []
            logs.append(entry)
            with open(file, 'w', encoding='utf-8') as f:
                json.dump(logs, f, ensure_ascii=False, indent=4)
        index["resps"].setdefault((prompt, resp_type), resp)
        index["stamp"] = _file_stamp(file)


def _load_cache(prompt, resp_type, log_title):
    with LOCK:
        file = _log_file(log_title)
        return _log_index(file)["resps"].get((prompt, resp_type), False)

# ------------
# api key
# ------------

LOCAL_API_KEY = "not-needed"  # the OpenAI client refuses an empty key; local servers ignore it

def is_local_endpoint(base_url):
    """Ollama, LM Studio, vLLM... on this machine or the private network need no API key."""
    host = (urlparse(base_url if "//" in str(base_url) else f"//{base_url}").hostname or "").lower()
    if host in ("localhost", "host.docker.internal") or host.endswith((".local", ".localhost")):
        return True
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return False
    return address.is_loopback or address.is_private or address.is_unspecified

def get_api_key():
    key = load_key("api.key")
    if key:
        return key
    if is_local_endpoint(load_key("api.base_url")):
        return LOCAL_API_KEY
    raise ValueError("API key is not set")

# ------------
# base url
# ------------

def normalize_base_url(base_url):
    """Accept the forms people paste: with or without /v1, or the full chat completions URL."""
    base_url = str(base_url or "").strip()
    if 'ark' in base_url:
        return "https://ark.cn-beijing.volces.com/api/v3" # huoshan base url
    base_url = re.sub(r'/chat/completions/?$', '', base_url.rstrip('/'))
    if 'v1' not in base_url and not re.search(r'/v\d+$', base_url):  # e.g. .../api/paas/v4
        base_url = base_url.strip('/') + '/v1'
    return base_url

# ------------
# openrouter
# ------------

# App attribution: requests show up as VideoLingo in the user's OpenRouter activity
OPENROUTER_HEADERS = {"HTTP-Referer": "https://github.com/Huanshere/VideoLingo", "X-OpenRouter-Title": "VideoLingo"}

def is_openrouter(base_url):
    host = (urlparse(base_url if "//" in str(base_url) else f"//{base_url}").hostname or "").lower()
    return host == "openrouter.ai" or host.endswith(".openrouter.ai")

def openrouter_body(json_mode):
    """OpenRouter-only request fields from api.openrouter.* (all optional)."""
    from core.settings_options import OPENROUTER_SORTS, OPENROUTER_EFFORTS
    body = {}
    fallbacks = [str(m).strip() for m in load_key_or("api.openrouter.fallback_models", []) or [] if str(m).strip()]
    if fallbacks:
        body["models"] = fallbacks
    provider = {}
    sort = load_key_or("api.openrouter.sort", "")
    if sort and sort in OPENROUTER_SORTS:
        provider["sort"] = sort
    if load_key_or("api.openrouter.deny_data_collection", False):
        provider["data_collection"] = "deny"
    if json_mode:
        provider["require_parameters"] = True  # only providers that honour response_format
    if provider:
        body["provider"] = provider
    effort = load_key_or("api.openrouter.reasoning_effort", "")
    if effort and effort in OPENROUTER_EFFORTS:
        body["reasoning"] = {"effort": effort, "exclude": True}
    return body

def usage_details(resp_raw):
    """(cost, served model, provider) of a response; cost is None when the server does not report it."""
    extra = getattr(resp_raw, "model_extra", None) or {}
    usage = getattr(resp_raw, "usage", None)
    cost = (getattr(usage, "model_extra", None) or {}).get("cost") if usage is not None else None
    return (float(cost) if isinstance(cost, (int, float)) else None), getattr(resp_raw, "model", None), extra.get("provider")

# ------------
# client
# ------------

# One client per server and key: its connection pool keeps the connections open between
# requests, so each request does not pay for a new TCP and TLS handshake. The OpenAI client
# is safe to share between the worker threads.
_CLIENTS = {}
_CLIENTS_LOCK = Lock()

def get_client(api_key, base_url, openrouter):
    key = (OpenAI, api_key, base_url, openrouter)
    with _CLIENTS_LOCK:
        client = _CLIENTS.get(key)
        if client is None:
            client = (OpenAI(api_key=api_key, base_url=base_url, default_headers=OPENROUTER_HEADERS) if openrouter
                      else OpenAI(api_key=api_key, base_url=base_url))
            _CLIENTS[key] = client
        return client

# ------------
# parse json response
# ------------

def parse_json_response(resp_content):
    """Read the JSON object of a reply that may carry reasoning or prose around it."""
    text = re.sub(r'<think>.*?</think>', '', resp_content or '', flags=re.DOTALL | re.IGNORECASE)
    text = re.split(r'</think>', text, flags=re.IGNORECASE)[-1]  # opening tag cut off by the server
    text = re.sub(r'<think>.*', '', text, flags=re.DOTALL | re.IGNORECASE)  # reasoning never closed
    blocks = re.findall(r'```(?:json)?[ \t]*\n(.*?)```', text, flags=re.DOTALL | re.IGNORECASE)
    candidates = [block for block in reversed(blocks) if '{' in block] + [text]
    resp = None
    for candidate in candidates:
        resp = json_repair.loads(candidate)
        if isinstance(resp, list):  # prose with several braces: the answer is the last object
            resp = next((item for item in reversed(resp) if isinstance(item, dict)), resp)
        if isinstance(resp, dict) and resp:
            return resp
    raise ValueError(f"❎ API response is not a JSON object: {str(resp_content)[:200]!r}")

# ------------
# ask gpt once
# ------------

@except_handler("GPT request failed", retry=5)
def ask_gpt(prompt, resp_type=None, valid_def=None, log_title="default"):
    api_key = get_api_key()
    # check cache
    cached = _load_cache(prompt, resp_type, log_title)
    if cached:
        rprint("use cache response")
        return cached

    model = load_key("api.model")
    base_url = normalize_base_url(load_key("api.base_url"))
    openrouter = is_openrouter(base_url)
    client = get_client(api_key, base_url, openrouter)
    response_format = {"type": "json_object"} if resp_type == "json" and load_key("api.llm_support_json") else None

    messages = [{"role": "user", "content": prompt}]

    params = dict(
        model=model,
        messages=messages,
        timeout=300
    )
    if response_format is not None:
        params["response_format"] = response_format
    if openrouter and (body := openrouter_body(response_format is not None)):
        params["extra_body"] = body
    resp_raw = client.chat.completions.create(**params)

    cost, served_model, provider = usage_details(resp_raw)
    usage = {key: value for key, value in (("cost", cost), ("served_model", served_model if served_model != model else None),
                                           ("provider", provider)) if value is not None}
    if cost is not None:
        from core.task_runner import TaskRunner
        TaskRunner.add_cost(cost)

    # process and return full result
    resp_content = resp_raw.choices[0].message.content
    if resp_type == "json":
        try:
            resp = parse_json_response(resp_content)
        except ValueError as e:
            _save_cache(model, prompt, resp_content, resp_type, None, log_title="error", message=str(e), usage=usage)
            raise
    else:
        resp = resp_content
    
    # check if the response format is valid
    if valid_def:
        valid_resp = valid_def(resp)
        if valid_resp['status'] != 'success':
            _save_cache(model, prompt, resp_content, resp_type, resp, log_title="error", message=valid_resp['message'], usage=usage)
            raise ValueError(f"❎ API response error: {valid_resp['message']}")

    _save_cache(model, prompt, resp_content, resp_type, resp, log_title=log_title, usage=usage)
    return resp


if __name__ == '__main__':
    from rich import print as rprint
    
    result = ask_gpt("""test respond ```json\n{\"code\": 200, \"message\": \"success\"}\n```""", resp_type="json")
    rprint(f"Test json output result: {result}")
