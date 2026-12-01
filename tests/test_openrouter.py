"""OpenRouter mode of the LLM client and its settings; offline, no network requests."""
import importlib
from pathlib import Path
from types import SimpleNamespace

from fastapi.testclient import TestClient
from openai.types.chat import ChatCompletion
import pytest
import yaml

import api
from core import settings_options
from core.task_runner import TaskRunner
module = importlib.import_module("core.utils.ask_gpt")  # the package exports the function under the same name

OPENROUTER = "https://openrouter.ai/api"


def completion(content, cost=None, model="deepseek/deepseek-v4", provider="DeepInfra"):
    """A real ChatCompletion with OpenRouter's extra fields, as the OpenAI SDK parses it."""
    data = {
        "id": "gen-1", "object": "chat.completion", "created": 1, "model": model, "provider": provider,
        "choices": [{"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": content}}],
        "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
    }
    if cost is not None:
        data["usage"]["cost"] = cost
    return ChatCompletion.model_validate(data)


@pytest.fixture
def llm(monkeypatch, tmp_path):
    """ask_gpt against a fake client; returns (set config, recorded calls)."""
    config = {"api.key": "sk-or-test", "api.base_url": OPENROUTER, "api.model": "deepseek/deepseek-v4",
              "api.llm_support_json": True}
    calls = []

    def fake_openai(**kwargs):
        def create(**params):
            calls.append({"client": kwargs, "params": params})
            return completion('{"message": "success"}', cost=0.0012)
        return SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))

    def load_key_or(key, default):
        return config.get(key, default)

    monkeypatch.setattr(module, "load_key", lambda key: config[key])
    monkeypatch.setattr(module, "load_key_or", load_key_or)
    monkeypatch.setattr(module, "OpenAI", fake_openai)
    monkeypatch.setattr(module, "GPT_LOG_FOLDER", str(tmp_path))
    return config, calls


def ask(prompt="p", resp_type="json"):
    return module.ask_gpt.__wrapped__(prompt, resp_type=resp_type, log_title="t")


@pytest.mark.parametrize("base_url,expected", [
    ("https://openrouter.ai/api", True), ("https://openrouter.ai/api/v1/chat/completions", True),
    ("openrouter.ai/api/v1", True), ("https://eu.openrouter.ai/api/v1", True),
    ("https://api.openai.com/v1", False), ("https://notopenrouter.ai/v1", False),
])
def test_is_openrouter(base_url, expected):
    assert module.is_openrouter(base_url) is expected


def test_defaults_send_only_attribution_and_json_routing(llm):
    _, calls = llm
    assert ask() == {"message": "success"}
    call = calls[0]
    assert call["client"]["base_url"] == "https://openrouter.ai/api/v1"
    assert call["client"]["default_headers"]["X-OpenRouter-Title"] == "VideoLingo"
    # JSON mode is only routed to providers that support response_format
    assert call["params"]["extra_body"] == {"provider": {"require_parameters": True}}
    assert call["params"]["response_format"] == {"type": "json_object"}


def test_settings_become_openrouter_fields(llm):
    config, calls = llm
    config.update({"api.openrouter.fallback_models": ["google/gemini-3-flash", " ", "qwen/qwen3"],
                   "api.openrouter.sort": "price", "api.openrouter.deny_data_collection": True,
                   "api.openrouter.reasoning_effort": "low"})
    ask(resp_type=None)
    assert calls[0]["params"]["extra_body"] == {
        "models": ["google/gemini-3-flash", "qwen/qwen3"],
        "provider": {"sort": "price", "data_collection": "deny"},
        "reasoning": {"effort": "low", "exclude": True},
    }


def test_unknown_values_are_not_sent(llm):
    config, calls = llm
    config.update({"api.openrouter.sort": "fastest", "api.openrouter.reasoning_effort": "huge",
                   "api.llm_support_json": False})
    ask()
    assert "extra_body" not in calls[0]["params"]


def test_other_servers_get_the_plain_request(llm):
    config, calls = llm
    config["api.base_url"] = "https://api.openai.com/v1"
    config["api.openrouter.sort"] = "price"
    ask()
    assert "extra_body" not in calls[0]["params"]
    assert "default_headers" not in calls[0]["client"]


def test_cost_and_served_model_are_logged_and_added_to_the_run(llm, tmp_path, monkeypatch):
    runner = TaskRunner()
    monkeypatch.setattr(TaskRunner, "_current", runner)
    ask("first")
    ask("second")
    assert runner.llm_requests == 2 and runner.llm_cost == pytest.approx(0.0024)
    assert [kind for _, kind, _ in runner._events][-1] == "cost"
    entry = yaml.safe_load(Path(tmp_path, "t.json").read_text(encoding="utf-8"))[0]
    assert entry["cost"] == 0.0012 and entry["provider"] == "DeepInfra"
    assert "served_model" not in entry  # same as the requested model


def test_usage_details_without_cost():
    cost, model, provider = module.usage_details(completion("x", model="m", provider=None))
    assert (cost, model, provider) == (None, "m", None)


def test_add_cost_outside_a_run_is_a_no_op(monkeypatch):
    monkeypatch.setattr(TaskRunner, "_current", None)
    TaskRunner.add_cost(1.0)


# ------------
# model details and credits
# ------------

class FakeResponse:
    def __init__(self, data):
        self.data = data

    def raise_for_status(self):
        pass

    def json(self):
        return self.data


def test_model_details_from_openrouter(monkeypatch):
    import requests
    seen = []
    models = {"data": [
        {"id": "b/json-model", "name": "JSON model", "context_length": 128000,
         "pricing": {"prompt": "0.0000005", "completion": "0.0000015"},
         "supported_parameters": ["response_format", "reasoning"]},
        {"id": "a/router", "pricing": {"prompt": "-1", "completion": "-1"}, "supported_parameters": []},
    ]}
    monkeypatch.setattr(requests, "get", lambda url, **kw: seen.append(url) or FakeResponse(models))
    details = settings_options.fetch_model_details(OPENROUTER, "sk")
    assert seen == ["https://openrouter.ai/api/v1/models"]
    assert details == [
        {"id": "a/router", "name": "a/router", "context_length": None, "prompt_price": None,
         "completion_price": None, "json": False, "reasoning": False},
        {"id": "b/json-model", "name": "JSON model", "context_length": 128000, "prompt_price": 0.5,
         "completion_price": 1.5, "json": True, "reasoning": True},
    ]


def test_details_and_credits_are_openrouter_only(monkeypatch):
    import requests
    monkeypatch.setattr(requests, "get", lambda *a, **k: pytest.fail("no request for other servers"))
    assert settings_options.fetch_model_details("https://api.openai.com/v1", "sk") == []
    assert settings_options.fetch_credits("https://api.openai.com/v1", "sk") is None


def test_credits(monkeypatch):
    import requests
    data = {"data": {"usage": 1.25, "limit": 10, "limit_remaining": 8.75, "is_free_tier": False, "label": "x"}}
    monkeypatch.setattr(requests, "get", lambda url, **kw: FakeResponse(data))
    assert settings_options.fetch_credits(OPENROUTER, "sk") == {
        "usage": 1.25, "limit": 10, "limit_remaining": 8.75, "is_free_tier": False}


# ------------
# settings API
# ------------

CONFIG = """\
api:
  key: 'sk-or-secret'
  base_url: 'https://openrouter.ai/api'
  model: 'deepseek/deepseek-v4'
  llm_support_json: true
max_workers: 4
target_language: 'English'
whisper:
  language: 'en'
  detected_language: 'en'
  runtime: 'local'
"""


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    Path("config.yaml").write_text(CONFIG, encoding="utf-8")
    monkeypatch.setattr(api, "runner", TaskRunner())
    with TestClient(api.app, base_url="http://127.0.0.1:8000") as client:
        yield client


def test_openrouter_settings_are_added_to_an_older_config(client):
    version = client.get("/settings").json()["version"]
    response = client.patch("/settings", json={"version": version, "changes": {
        "api.openrouter.fallback_models": ["qwen/qwen3"], "api.openrouter.sort": "throughput",
        "api.openrouter.deny_data_collection": True, "api.openrouter.reasoning_effort": "none"}})
    assert response.status_code == 200, response.text
    saved = yaml.safe_load(Path("config.yaml").read_text(encoding="utf-8"))["api"]["openrouter"]
    assert saved == {"fallback_models": ["qwen/qwen3"], "sort": "throughput",
                     "deny_data_collection": True, "reasoning_effort": "none"}


def test_openrouter_choices_are_checked(client):
    version = client.get("/settings").json()["version"]
    response = client.patch("/settings", json={"version": version, "changes": {"api.openrouter.sort": "fastest"}})
    assert response.status_code == 422
    options = client.get("/settings/options").json()["enums"]
    assert options["api.openrouter.sort"] == ["", "price", "throughput", "latency"]


def test_llm_models_and_check_include_openrouter_details(client, monkeypatch):
    detail = {"id": "m", "name": "M", "context_length": 1, "prompt_price": 0.1, "completion_price": 0.2,
              "json": True, "reasoning": False}
    monkeypatch.setattr(settings_options, "fetch_model_details", lambda base, key: [detail])
    monkeypatch.setattr(settings_options, "check_api", lambda: (True, ""))
    monkeypatch.setattr(settings_options, "fetch_credits", lambda base, key: {"limit_remaining": 3.5})
    assert client.get("/settings/llm-models").json() == {"models": ["m"], "details": [detail]}
    assert client.post("/settings/check-llm").json() == {"ok": True, "error": None, "credits": {"limit_remaining": 3.5}}


def test_status_reports_the_run_cost(client):
    assert client.get("/status").json()["llm_cost"] is None
    api.runner.llm_cost, api.runner.llm_requests = 0.0123456, 3
    assert client.get("/status").json()["llm_cost"] == 0.012346
