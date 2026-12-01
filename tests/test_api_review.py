"""Setting options and helpers, input state, and the review checkpoints of the local API; offline."""
import json
from pathlib import Path
import threading

from fastapi.testclient import TestClient
import pandas as pd
import pytest
import yaml

import api
from core import pipeline
from core.task_runner import TaskRunner

CONFIG = {
    "allowed_video_formats": ["mp4"], "allowed_audio_formats": ["wav", "mp3"],
    "api": {"key": "sk", "base_url": "https://example.invalid/v1", "model": "m"},
    "whisper": {"language": "en", "detected_language": "en", "runtime": "local", "mai_api_key": "azkey"},
    "subtitle": {"sub_video_subtitles": "bilingual"},
    "f5tts": {"302_api": "secret"},
    "pause_before_translate": True,
}


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    Path("config.yaml").write_text(yaml.safe_dump(CONFIG), encoding="utf-8")
    monkeypatch.setattr(api, "runner", TaskRunner())
    monkeypatch.delenv("VIDEOLINGO_API_TOKEN", raising=False)
    with TestClient(api.app, base_url="http://127.0.0.1:8000") as client:
        yield client
    api.runner.stop()
    if api.runner._thread:
        api.runner._thread.join(3)


def write_review_files():
    Path("output/log").mkdir(parents=True)
    Path("output/log/terminology.json").write_text(json.dumps(
        {"theme": "A talk", "terms": [{"src": "GPU", "tgt": "显卡", "note": "hardware"}]}), encoding="utf-8")
    pd.DataFrame({"Source": ["Hello.", "Bye."], "Translation": ["你好。", "再见。"],
                  "Other": [1, 2]}).to_excel("output/log/translation_results.xlsx", index=False)


def paused_at(message):
    """Start a task that pauses itself with `message`, like the pipeline checkpoints."""
    paused = threading.Event()
    def checkpoint():
        api.runner.pause(message)
        paused.set()
        TaskRunner.check_cancel()
    api.runner.start([("Checkpoint", checkpoint)])
    assert paused.wait(1)


# ------------
# options and helpers
# ------------

def test_options(client):
    body = client.get("/settings/options").json()
    codes = [lang["code"] for lang in body["recognition_languages"]]
    assert codes[0] == "auto" and "en" in codes and "zh" in codes
    assert body["enums"]["whisper.runtime"] == ["local", "elevenlabs", "mai"]
    assert body["enums"]["subtitle.sub_video_subtitles"] == ["bilingual", "translation", "source"]
    assert body["video_formats"] == ["mp4"] and body["audio_formats"] == ["wav", "mp3"]
    assert isinstance(body["whisperx_installed"], bool) and isinstance(body["demucs_available"], bool)


def test_enum_values_are_checked(client):
    version = client.get("/settings").json()["version"]
    bad = client.patch("/settings", json={"version": version, "changes": {"whisper.runtime": "302"}})
    assert bad.status_code == 422 and "local" in bad.json()["detail"]
    ok = client.patch("/settings", json={"version": version, "changes": {"whisper.runtime": "mai"}})
    assert ok.status_code == 200


def test_secret_302_key_is_masked(client):
    body = client.get("/settings").json()
    assert body["settings"]["f5tts"]["302_api"] is None and body["secrets"]["f5tts.302_api"] is True


def test_llm_helpers(client, monkeypatch):
    import core.settings_options as options
    monkeypatch.setattr(options, "check_api", lambda: (False, "ValueError: API key is not set"))
    assert client.post("/settings/check-llm").json() == {"ok": False, "error": "ValueError: API key is not set", "credits": None}
    monkeypatch.setattr(options, "check_api", lambda: (True, ""))
    assert client.post("/settings/check-llm").json() == {"ok": True, "error": None, "credits": None}
    seen = []
    monkeypatch.setattr(options, "fetch_model_list", lambda url, key: seen.append((url, key)) or ["a", "b"])
    assert client.get("/settings/llm-models").json() == {"models": ["a", "b"], "details": []}
    assert seen == [("https://example.invalid/v1", "sk")]


def test_detect_azure_region_saves_it(client, monkeypatch):
    import core.asr_backend.mai_asr as mai
    keys = []
    monkeypatch.setattr(mai, "detect_region", lambda key: keys.append(key) or "westeurope")
    assert client.post("/settings/detect-azure-region").json() == {"region": "westeurope"}
    assert keys == ["azkey"]
    assert yaml.safe_load(Path("config.yaml").read_text(encoding="utf-8"))["whisper"]["mai_region"] == "westeurope"
    monkeypatch.setattr(mai, "detect_region", lambda key: None)
    assert client.post("/settings/detect-azure-region").json() == {"region": None}


def test_sidebar_uses_the_shared_helpers():
    pytest.importorskip("streamlit")
    import core.settings_options as options
    import core.st_utils.sidebar_setting as sidebar
    assert sidebar.check_api is options.check_api
    assert sidebar.recognition_languages is options.recognition_languages


# ------------
# input and stage state
# ------------

def test_input_state(client):
    assert client.get("/input").json() == {"kind": None, "media": None, "subtitles": None, "error": None}
    Path("output").mkdir()
    Path("output/talk.mp4").write_bytes(b"video")
    body = client.get("/input").json()
    assert body["kind"] == "video" and Path(body["media"]) == Path("output/talk.mp4").resolve()
    Path("output/other.mp4").write_bytes(b"video")
    body = client.get("/input").json()
    assert body["kind"] is None and "not unique" in body["error"]


def test_stage_results(client):
    Path("output").mkdir()
    Path("output/talk.mp4").write_bytes(b"video")
    status = client.get("/status").json()
    assert (status["transcribed"], status["subtitled"]) == (False, False)
    Path("output/src.srt").write_text("1", encoding="utf-8")
    assert client.get("/status").json()["transcribed"] is True
    Path("output/trans.srt").write_text("1", encoding="utf-8")
    assert client.get("/status").json()["subtitled"] is False  # no subtitle video yet
    Path("output/.subtitle_done").touch()
    assert client.get("/status").json()["subtitled"] is True


# ------------
# review checkpoints
# ------------

def test_review_files_missing(client):
    assert client.get("/review/terminology").status_code == 404
    assert client.get("/review/translation").status_code == 404


def test_terminology_edit_at_its_pause(client):
    write_review_files()
    assert client.get("/review/terminology").json() == {
        "theme": "A talk", "terms": [{"src": "GPU", "tgt": "显卡", "note": "hardware"}]}
    terms = {"terms": [{"src": "GPU", "tgt": "图形处理器", "note": ""}, {"src": "CPU", "tgt": "处理器", "note": "x"}]}

    paused_at(pipeline.REVIEW_TRANSLATION)
    assert client.put("/review/terminology", json=terms).status_code == 409
    api.runner.stop()
    api.runner._thread.join(3)

    paused_at(pipeline.REVIEW_TERMINOLOGY)
    response = client.put("/review/terminology", json=terms)
    assert response.status_code == 200 and response.json()["terms"] == terms["terms"]
    saved = json.loads(Path("output/log/terminology.json").read_text(encoding="utf-8"))
    assert saved["theme"] == "A talk" and saved["terms"][1]["src"] == "CPU"
    assert pipeline.terminology_error() is None
    assert client.put("/review/terminology", json={"terms": [{"src": "x", "tgt": "y"}]}).status_code == 422


def test_terminology_edit_while_running_is_refused(client):
    write_review_files()
    release = threading.Event()
    api.runner.start([("Busy", lambda: release.wait(3))])
    try:
        assert client.put("/review/terminology", json={"terms": []}).status_code == 409
    finally:
        release.set()
        api.runner._thread.join(3)
    assert client.put("/review/terminology", json={"terms": []}).status_code == 200


def test_translation_edit_at_its_pause(client):
    write_review_files()
    rows = client.get("/review/translation").json()["rows"]
    assert rows == [{"source": "Hello.", "translation": "你好。"}, {"source": "Bye.", "translation": "再见。"}]
    source, translation = pipeline.read_translation()

    paused_at(pipeline.REVIEW_TRANSLATION)
    rows[1]["translation"] = "  回头见。 "
    response = client.put("/review/translation", json={"rows": rows})
    assert response.status_code == 200
    assert response.json()["rows"][1]["translation"] == "回头见。"
    assert pipeline.translation_error(source, translation) is None
    assert pd.read_excel("output/log/translation_results.xlsx")["Other"].tolist() == [1, 2]

    for bad in ([rows[0]], [rows[0], {"source": "Changed.", "translation": "x"}],
                [rows[0], {"source": "Bye.", "translation": "  "}]):
        assert client.put("/review/translation", json={"rows": bad}).status_code == 422
    assert pipeline.read_translation()[1] == ["你好。", "回头见。"]


def test_plan_lists_the_step_labels(client):
    labels = client.get("/plan", params={"stage": "subtitles"}).json()["steps"]
    assert labels == [label for label, _ in pipeline.SUBTITLE_STEPS] + ["Finalize subtitle outputs"]
    assert client.get("/plan", params={"stage": "transcribe"}).json()["steps"] == [l for l, _ in pipeline.TRANSCRIBE_STEPS]
    assert client.get("/plan", params={"stage": "nonsense"}).status_code == 422
