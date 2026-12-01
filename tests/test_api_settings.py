"""GET/PATCH /settings and the batched config writer; offline, config.yaml in a temp dir."""
from pathlib import Path
import threading

from fastapi.testclient import TestClient
import pytest
import yaml

import api
from core.task_runner import TaskRunner
from core.utils import config_utils

CONFIG = """\
# top comment
api:
  key: 'sk-secret'
  base_url: 'https://example.invalid/v1'
  model: 'model-a'
max_workers: 4
target_language: 'English'
whisper:
  language: 'en'
  detected_language: 'en'
  elevenlabs_api_key: ''
  # keep this comment
  runtime: 'local'
burn_subtitles: true
subtitle:
  max_length: 80
pause_before_translate: false
"""


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    Path("config.yaml").write_text(CONFIG, encoding="utf-8")
    monkeypatch.setattr(api, "runner", TaskRunner())
    with TestClient(api.app, base_url="http://127.0.0.1:8000") as client:
        yield client
    api.runner.stop()
    if api.runner._thread:
        api.runner._thread.join(3)


def saved():
    return yaml.safe_load(Path("config.yaml").read_text(encoding="utf-8"))


def patch(client, changes, version=None):
    version = version or client.get("/settings").json()["version"]
    return client.patch("/settings", json={"version": version, "changes": changes})


def test_get_masks_secrets(client):
    body = client.get("/settings").json()
    assert body["settings"]["api"] == {"key": None, "base_url": "https://example.invalid/v1", "model": "model-a"}
    assert body["settings"]["whisper"]["elevenlabs_api_key"] is None
    assert body["secrets"] == {"api.key": True, "whisper.elevenlabs_api_key": False}
    assert "sk-secret" not in client.get("/settings").text
    assert len(body["version"]) == 64


def test_patch_applies_all_changes_and_keeps_comments(client):
    before = client.get("/settings").json()["version"]
    response = patch(client, {"api.model": "model-b", "max_workers": 2, "burn_subtitles": False,
                              "whisper.language": "ja", "whisper.elevenlabs_api_key": "el-key"}, before)
    assert response.status_code == 200
    body = response.json()
    assert body["settings"]["api"]["model"] == "model-b"
    assert body["secrets"]["whisper.elevenlabs_api_key"] is True
    assert body["version"] != before and body["version"] == client.get("/settings").json()["version"]
    data = saved()
    assert data["max_workers"] == 2 and data["burn_subtitles"] is False
    assert data["whisper"]["language"] == data["whisper"]["detected_language"] == "ja"
    text = Path("config.yaml").read_text(encoding="utf-8")
    assert "# top comment" in text and "# keep this comment" in text
    assert "model: 'model-b'" in text  # the quoting style is kept
    assert not Path("config.yaml.tmp").exists()


def test_stale_version_is_a_conflict(client):
    version = client.get("/settings").json()["version"]
    assert patch(client, {"api.model": "model-b"}, version).status_code == 200
    assert patch(client, {"api.model": "model-c"}, version).status_code == 409
    assert saved()["api"]["model"] == "model-b"


@pytest.mark.parametrize("changes", [
    {"api.model": "model-b", "no_such_key": 1},
    {"api.model": "model-b", "api.model.deeper": "x"},
    {"api.model": "model-b", "max_workers": "4"},
    {"api.model": "model-b", "burn_subtitles": 1},
    {"api.model": "model-b", "max_workers": True},
    {"api.model": "model-b", "api.key": None},
])
def test_invalid_change_rejects_the_whole_batch(client, changes):
    before = Path("config.yaml").read_bytes()
    response = patch(client, changes)
    assert response.status_code == 422
    assert Path("config.yaml").read_bytes() == before


def test_settings_added_after_an_older_config(client):
    response = patch(client, {"whisper.backend": "whisperx", "pause_after_translate": True,
                              "subtitle.dub_video_subtitles": "bilingual",
                              "subtitle.style.translation.font_size": 20})
    assert response.status_code == 200, response.text
    data = saved()
    assert data["whisper"]["backend"] == "whisperx" and data["pause_after_translate"] is True
    assert data["subtitle"]["dub_video_subtitles"] == "bilingual"
    assert data["subtitle"]["style"] == {"translation": {"font_size": 20}}
    assert patch(client, {"pause_after_translate": "yes"}).status_code == 422


def test_request_shape(client):
    version = client.get("/settings").json()["version"]
    assert client.patch("/settings", json={"version": version, "changes": {}}).status_code == 422
    assert client.patch("/settings", json={"changes": {"max_workers": 2}}).status_code == 422
    assert client.patch("/settings", json={"version": version, "changes": {"max_workers": 2}, "x": 1}).status_code == 422


def test_patch_is_refused_while_an_operation_is_active(client):
    entered, release = threading.Event(), threading.Event()
    def work():
        entered.set()
        assert release.wait(3)
    version = client.get("/settings").json()["version"]
    api.runner.start([("Slow step", work)])
    try:
        assert entered.wait(1)
        assert patch(client, {"max_workers": 2}, version).status_code == 409
        assert client.get("/settings").status_code == 200
    finally:
        release.set()
        api.runner._thread.join(3)
    assert saved()["max_workers"] == 4
    assert patch(client, {"max_workers": 2}, version).status_code == 200


def test_update_keys_without_version_and_float_from_int(tmp_path, monkeypatch):
    config = tmp_path / "config.yaml"
    config.write_text("subtitle:\n  target_multiplier: 1.0\n", encoding="utf-8")
    monkeypatch.setattr(config_utils, "CONFIG_PATH", str(config))
    version = config_utils.update_keys({"subtitle.target_multiplier": 2})
    data, current = config_utils.load_config()
    assert data["subtitle"]["target_multiplier"] == 2.0 and isinstance(data["subtitle"]["target_multiplier"], float)
    assert version == current


def test_crlf_config_is_written_like_update_key(tmp_path, monkeypatch):
    """A Windows checkout has CRLF line ends; update_keys must not leave \\r in the comments."""
    old, new = tmp_path / "old.yaml", tmp_path / "new.yaml"
    for path in (old, new):
        path.write_bytes(CONFIG.replace("\n", "\r\n").encode("utf-8"))
    monkeypatch.setattr(config_utils, "CONFIG_PATH", str(old))
    config_utils.update_key("api.model", "model-b")
    monkeypatch.setattr(config_utils, "CONFIG_PATH", str(new))
    config_utils.update_keys({"api.model": "model-b"})
    assert new.read_bytes() == old.read_bytes()
    assert b"\r\r" not in new.read_bytes() and b"# keep this comment" in new.read_bytes()
    assert config_utils.load_config()[0]["api"]["model"] == "model-b"


def test_parallel_reads_do_not_break_the_parser(tmp_path, monkeypatch):
    """The shared ruamel instance is not thread-safe; parallel API requests must not corrupt a parse."""
    from concurrent.futures import ThreadPoolExecutor
    config = tmp_path / "config.yaml"
    config.write_text(CONFIG, encoding="utf-8")
    monkeypatch.setattr(config_utils, "CONFIG_PATH", str(config))
    def read(i):
        return config_utils.load_config()[0]["api"]["model"] if i % 2 else config_utils.load_key("api.model")
    with ThreadPoolExecutor(16) as pool:
        assert set(pool.map(read, range(400))) == {"model-a"}
