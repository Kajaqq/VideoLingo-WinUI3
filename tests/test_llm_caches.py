"""The config.yaml cache and the LLM response log; offline."""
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
