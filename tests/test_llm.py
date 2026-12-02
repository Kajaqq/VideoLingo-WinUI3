"""The config cache, ask_gpt (keys, replies, log, API check) and the translation prompts; offline."""
import importlib
import json

import pytest

from core.utils import config_utils

ask_gpt = importlib.import_module("core.utils.ask_gpt")  # the package exports the function under the same name


@pytest.fixture
def config(tmp_path, monkeypatch):
    path = tmp_path / "config.yaml"
    path.write_text("# comment\napi:\n  model: first\nwhisper:\n  language: en\n", encoding="utf-8")
    monkeypatch.setattr(config_utils, "CONFIG_PATH", str(path))
    config_utils._forget_config()
    yield path
    config_utils._forget_config()


def test_load_key_follows_edits_of_the_file(config):
    assert config_utils.load_key("api.model") == "first"
    config.write_text("api:\n  model: second-and-longer\n", encoding="utf-8")
    assert config_utils.load_key("api.model") == "second-and-longer"


def test_changing_a_loaded_value_does_not_change_the_config(config):
    whisper = config_utils.load_key("whisper")
    whisper["language"] = "ja"
    assert config_utils.load_key("whisper.language") == "en"


def test_update_key_is_seen_by_the_next_load(config):
    assert config_utils.load_key("api.model") == "first"
    config_utils.update_key("api.model", "third")
    assert config_utils.load_key("api.model") == "third"
    config_utils.update_keys({"api.model": "fourth"})
    assert config_utils.load_key("api.model") == "fourth"
    assert config.read_text(encoding="utf-8").startswith("# comment")


@pytest.fixture
def log_folder(tmp_path, monkeypatch):
    monkeypatch.setattr(ask_gpt, "GPT_LOG_FOLDER", str(tmp_path))
    ask_gpt._LOG_INDEX.clear()
    yield tmp_path
    ask_gpt._LOG_INDEX.clear()


def save(prompt, resp, title="t", **usage):
    ask_gpt._save_cache("m", prompt, json.dumps(resp), "json", resp, log_title=title, usage=usage or None)


def test_appended_log_is_the_json_list_json_dump_writes(log_folder):
    entries = []
    for i in range(3):
        save(f"p{i}", {"n": i, "text": "ü"}, cost=0.5)
        entries.append({"model": "m", "prompt": f"p{i}", "resp_content": json.dumps({"n": i, "text": "ü"}),
                        "resp_type": "json", "resp": {"n": i, "text": "ü"}, "message": None, "cost": 0.5})
    text = (log_folder / "t.json").read_text(encoding="utf-8")
    assert json.loads(text) == entries
    assert text == json.dumps(entries, ensure_ascii=False, indent=4)


def test_cached_responses_are_found_and_the_first_one_wins(log_folder):
    save("p", {"n": 1})
    save("p", {"n": 2})
    assert ask_gpt._load_cache("p", "json", "t") == {"n": 1}
    assert ask_gpt._load_cache("other", "json", "t") is False
    assert ask_gpt._load_cache("p", "json", "other-title") is False


def test_the_log_is_read_again_when_it_changes_on_disk(log_folder):
    save("p", {"n": 1})
    file = log_folder / "t.json"
    file.unlink()  # e.g. archived by the cleanup
    assert ask_gpt._load_cache("p", "json", "t") is False
    save("p", {"n": 2})
    assert json.loads(file.read_text(encoding="utf-8"))[0]["resp"] == {"n": 2}

    # Edited by hand, with a different size
    file.write_text(json.dumps([{"prompt": "p", "resp_type": "json", "resp": {"n": 3}}]), encoding="utf-8")
    assert ask_gpt._load_cache("p", "json", "t") == {"n": 3}
    save("q", {"n": 4})
    assert [item["resp"] for item in json.loads(file.read_text(encoding="utf-8"))] == [{"n": 3}, {"n": 4}]


def test_an_existing_empty_list_gets_its_first_entry(log_folder):
    file = log_folder / "t.json"
    file.write_text("[]\n", encoding="utf-8")
    save("p", {"n": 1})
    save("q", {"n": 2})
    assert [item["resp"] for item in json.loads(file.read_text(encoding="utf-8"))] == [{"n": 1}, {"n": 2}]


def test_clients_are_reused_per_server_and_key(monkeypatch):
    created = []

    def fake_openai(**kwargs):
        created.append(kwargs)
        return object()

    monkeypatch.setattr(ask_gpt, "OpenAI", fake_openai)
    first = ask_gpt.get_client("k", "https://openrouter.ai/api/v1", True)
    assert ask_gpt.get_client("k", "https://openrouter.ai/api/v1", True) is first
    assert ask_gpt.get_client("other", "https://openrouter.ai/api/v1", True) is not first
    assert ask_gpt.get_client("k", "http://localhost:11434/v1", False) is not first
    assert len(created) == 3
    assert "default_headers" in created[0] and "default_headers" not in created[2]


# ------------------------------------------------------------------
# ask_gpt: a local LLM needs no API key (#415, #540)
# ------------------------------------------------------------------

def _ask_gpt_module():
    import sys
    import core.utils  # noqa: F401  (core.utils.ask_gpt the attribute is the function)
    return sys.modules["core.utils.ask_gpt"]


@pytest.mark.parametrize("base_url,local", [
    ("http://localhost:11434/v1", True),
    ("http://127.0.0.1:1234", True),
    ("http://192.168.1.20:8000/v1", True),
    ("http://host.docker.internal:11434/v1", True),
    ("http://[::1]:8080/v1", True),
    ("0.0.0.0:8000", True),
    ("https://api.openai.com/v1", False),
    ("https://localhost.example.com/v1", False),
    ("https://8.8.8.8/v1", False),
    ("", False),
])
def test_is_local_endpoint(base_url, local):
    assert _ask_gpt_module().is_local_endpoint(base_url) is local


@pytest.mark.parametrize("key,base_url,expected", [
    ("sk-test", "https://api.openai.com/v1", "sk-test"),
    ("sk-test", "http://localhost:11434/v1", "sk-test"),
    ("", "http://localhost:11434/v1", "not-needed"),
    (None, "http://127.0.0.1:1234/v1", "not-needed"),
])
def test_get_api_key(monkeypatch, key, base_url, expected):
    module = _ask_gpt_module()
    monkeypatch.setattr(module, "load_key", {"api.key": key, "api.base_url": base_url}.get)
    assert module.get_api_key() == expected


def test_empty_key_for_a_hosted_endpoint_is_still_an_error(monkeypatch):
    module = _ask_gpt_module()
    monkeypatch.setattr(module, "load_key", {"api.key": "", "api.base_url": "https://api.openai.com/v1"}.get)
    with pytest.raises(ValueError, match="API key is not set"):
        module.get_api_key()


# ------------------------------------------------------------------
# ask_gpt: replies of reasoning models and chatty models (#478, #490, #422)
# ------------------------------------------------------------------

@pytest.mark.parametrize("content,expected", [
    ('{"message": "success"}', {"message": "success"}),
    ('```json\n{"message": "success"}\n```', {"message": "success"}),
    ('<think>\nThe user wants {"message": "draft"}.\n</think>\n\n{"message": "success"}', {"message": "success"}),
    ('<think>plan</think>\n```json\n{"message": "success"}\n```', {"message": "success"}),
    ('reasoning without the opening tag {"a": 1}</think>{"message": "success"}', {"message": "success"}),
    ('Here is an example {"message": "draft"} and the answer:\n```json\n{"message": "success"}\n```\nHope it helps {ok}',
     {"message": "success"}),
    ('```json\n{"message": "draft"}\n```\nCorrected:\n```json\n{"message": "success"}\n```', {"message": "success"}),
    ('Sure! {"message": "success"}', {"message": "success"}),
    ('{"message": "success",}', {"message": "success"}),
    ('{"1": {"origin": "a ```code``` b", "direct": "甲"}}', {"1": {"origin": "a ```code``` b", "direct": "甲"}}),
])
def test_parse_json_response(content, expected):
    assert _ask_gpt_module().parse_json_response(content) == expected


@pytest.mark.parametrize("content", ["", None, "I cannot help with that.", "<think>still thinking", "[1, 2, 3]", '"success"'])
def test_parse_json_response_rejects_a_reply_without_an_object(content):
    with pytest.raises(ValueError, match="not a JSON object"):
        _ask_gpt_module().parse_json_response(content)


@pytest.mark.parametrize("base_url,expected", [
    ("https://api.openai.com/v1", "https://api.openai.com/v1"),
    ("https://api.openai.com", "https://api.openai.com/v1"),
    ("https://api.openai.com/", "https://api.openai.com/v1"),
    ("https://api.openai.com/v1/", "https://api.openai.com/v1"),
    ("https://api.openai.com/v1/chat/completions", "https://api.openai.com/v1"),
    ("https://api.openai.com/v1/chat/completions/", "https://api.openai.com/v1"),
    ("http://localhost:11434/v1/chat/completions", "http://localhost:11434/v1"),
    (" https://api.deepseek.com ", "https://api.deepseek.com/v1"),
    ("https://ark.cn-beijing.volces.com/api/v3/chat/completions", "https://ark.cn-beijing.volces.com/api/v3"),
])
def test_normalize_base_url(base_url, expected):
    assert _ask_gpt_module().normalize_base_url(base_url) == expected


def test_normalize_base_url_keeps_other_api_versions():
    assert _ask_gpt_module().normalize_base_url("https://open.bigmodel.cn/api/paas/v4/") == "https://open.bigmodel.cn/api/paas/v4"


# ------------------------------------------------------------------
# sidebar: API check reports the real error (#465, #405, #390, #440)
# ------------------------------------------------------------------

class _FakeCompletions:
    def __init__(self, outcome):
        self.outcome, self.calls = outcome, 0

    def create(self, **params):
        self.calls += 1
        if isinstance(self.outcome, Exception):
            raise self.outcome
        from types import SimpleNamespace
        message = SimpleNamespace(content=self.outcome)
        return SimpleNamespace(choices=[SimpleNamespace(message=message)])


def _check_api(monkeypatch, tmp_path, outcome, key="sk-test"):
    from types import SimpleNamespace
    import core.st_utils.sidebar_setting as sidebar

    module = _ask_gpt_module()
    completions = _FakeCompletions(outcome)
    config = {"api.key": key, "api.base_url": "https://api.example.com/v1/chat/completions",
              "api.model": "test-model", "api.llm_support_json": False}
    seen = {}

    def fake_openai(api_key, base_url):
        seen.update(api_key=api_key, base_url=base_url)
        return SimpleNamespace(chat=SimpleNamespace(completions=completions))

    monkeypatch.setattr(module, "load_key", config.get)
    monkeypatch.setattr(module, "OpenAI", fake_openai)
    monkeypatch.setattr(module, "GPT_LOG_FOLDER", str(tmp_path))
    return sidebar.check_api(), completions, seen


def test_check_api_success(monkeypatch, tmp_path):
    result, completions, seen = _check_api(monkeypatch, tmp_path, '<think>ok</think>{"message": "success"}')

    assert result == (True, "")
    assert seen == {"api_key": "sk-test", "base_url": "https://api.example.com/v1"}
    assert completions.calls == 1


def test_check_api_reports_the_error_without_retrying(monkeypatch, tmp_path):
    result, completions, _ = _check_api(monkeypatch, tmp_path, ConnectionError("model `test-model` not found"))

    assert result == (False, "ConnectionError: model `test-model` not found")
    assert completions.calls == 1


def test_check_api_is_not_answered_from_the_cache(monkeypatch, tmp_path):
    import core.st_utils.sidebar_setting as sidebar

    _check_api(monkeypatch, tmp_path, '{"message": "success"}')
    monkeypatch.setattr(sidebar.time, "time", lambda: 1.0)
    result, completions, _ = _check_api(monkeypatch, tmp_path, ConnectionError("key revoked"))

    assert result[0] is False
    assert completions.calls == 1


def test_check_api_without_key(monkeypatch, tmp_path):
    result, completions, _ = _check_api(monkeypatch, tmp_path, '{"message": "success"}', key="")

    assert result == (False, "ValueError: API key is not set")
    assert completions.calls == 0


# ------------------------------------------------------------------
# _4_2_translate: a first sentence longer than the chunk size (replaces PR #479)
# ------------------------------------------------------------------

def test_split_chunks_has_no_empty_chunk(tmp_path, monkeypatch):
    import core._4_2_translate as translate

    sentences = ["x" * 50, "short one", "short two", "y" * 50, "short three"]
    source = tmp_path / "split_by_meaning.txt"
    source.write_text("\n".join(sentences), encoding="utf-8")
    monkeypatch.setattr(translate, "_3_2_SPLIT_BY_MEANING", str(source))

    chunks = translate.split_chunks_by_chars(chunk_size=30, max_i=10)

    assert all(chunk.strip() for chunk in chunks)
    assert "\n".join(chunks).split("\n") == sentences


# ------------------------------------------------------------------
# translate_lines: extra keys, and a polish step that fails (#433)
# ------------------------------------------------------------------

def _translate_lines(monkeypatch, replies, reflect=True):
    import core.translate_lines as module

    calls = []

    def fake_ask_gpt(prompt, resp_type=None, valid_def=None, log_title="default"):
        calls.append(log_title)
        reply = replies[log_title]
        if isinstance(reply, Exception):
            raise reply
        check = valid_def(reply)
        if check["status"] != "success":
            raise ValueError(check["message"])
        return reply

    monkeypatch.setattr(module, "ask_gpt", fake_ask_gpt)
    monkeypatch.setattr(module, "load_key", lambda key: reflect)
    monkeypatch.setattr(module, "check_cancel", lambda: None)
    monkeypatch.setattr(module, "generate_shared_prompt", lambda *args: "shared")
    monkeypatch.setattr(module, "get_prompt_faithfulness", lambda *args: "faith")
    monkeypatch.setattr(module, "get_prompt_expressiveness", lambda *args: "express")
    return module, calls


FAITH = {"1": {"origin": "Hello.", "direct": "你好。"}, "2": {"origin": "Bye.", "direct": "再见。"}}


def test_translation_ignores_keys_the_model_added(monkeypatch):
    module, _ = _translate_lines(monkeypatch, {
        "translate_faithfulness": {**FAITH, "note": "two lines translated"},
        "translate_expressiveness": {"analysis": "fine", "1": {"free": "你好呀。"}, "2": {"free": "回头见。"}},
    })

    assert module.translate_lines("Hello.\nBye.", None, None, None, None) == ("你好呀。\n回头见。", "Hello.\nBye.")


def test_failed_polish_step_falls_back_to_the_direct_translation(monkeypatch):
    module, calls = _translate_lines(monkeypatch, {
        "translate_faithfulness": FAITH,
        "translate_expressiveness": {"1": {"free": "你好呀。"}, "2": "回头见。"},
    })

    assert module.translate_lines("Hello.\nBye.", None, None, None, None) == ("你好。\n再见。", "Hello.\nBye.")
    assert calls == ["translate_faithfulness", "translate_expressiveness"]


def test_failed_faithful_translation_is_still_an_error(monkeypatch):
    module, _ = _translate_lines(monkeypatch, {"translate_faithfulness": {"1": FAITH["1"]}})

    with pytest.raises(ValueError, match="Missing required key"):
        module.translate_lines("Hello.\nBye.", None, None, None, None)


# ------------------------------------------------------------------
# The style of the translation in the words of the user (#112, #504)
# ------------------------------------------------------------------

STYLE_SECTION = (
    "### Translation Style\n"
    "The user asks for the following style. Follow it in the translation, without changing the meaning of the original:\n"
    "<translation_style>\ncolloquial, short sentences\n</translation_style>\n\n"
)


def _prompts(monkeypatch, style, reflect, **missing):
    import core.prompts as prompts
    settings = {"target_language": "简体中文", "reflect_translate": reflect}
    monkeypatch.setattr(prompts, "load_key", lambda key: settings[key])
    monkeypatch.setattr(prompts, "load_key_or", lambda key, default: default if missing else style)
    monkeypatch.setattr(prompts, "get_source_language", lambda: "en")
    shared = prompts.generate_shared_prompt("before", "after", "summary", "notes")
    faithful = {"1": {"origin": "Hello.", "direct": "你好。"}}
    return prompts.get_prompt_faithfulness("Hello.", shared), prompts.get_prompt_expressiveness(faithful, "Hello.", shared)


@pytest.mark.parametrize("reflect", [True, False])
@pytest.mark.parametrize("style", ["", "   ", None])
def test_prompts_without_a_translation_style(monkeypatch, reflect, style):
    plain = _prompts(monkeypatch, "", reflect, missing=True)

    assert _prompts(monkeypatch, style, reflect) == plain
    assert not any("Translation Style" in prompt for prompt in plain)
    assert "</subsequent_content>" in plain[0] and "notes\n\n<translation_principles>" in plain[0]
    assert "notes\n\n<Translation Analysis Steps>" in plain[1]


def test_translation_style_goes_into_the_polish_step(monkeypatch):
    plain = _prompts(monkeypatch, "", True)
    faithfulness, expressiveness = _prompts(monkeypatch, " colloquial, short sentences\n", True)

    assert faithfulness == plain[0]
    assert expressiveness == plain[1].replace("<Translation Analysis Steps>", STYLE_SECTION + "<Translation Analysis Steps>")


def test_translation_style_without_the_polish_step(monkeypatch):
    plain = _prompts(monkeypatch, "", False)
    faithfulness, _ = _prompts(monkeypatch, "colloquial, short sentences", False)

    assert faithfulness == plain[0].replace("<translation_principles>", STYLE_SECTION + "<translation_principles>")
