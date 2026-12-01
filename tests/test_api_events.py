"""Live events, pause, progress, logs and lifecycle of the local API; offline."""
import io
import json
from pathlib import Path
import threading
from types import SimpleNamespace

from fastapi.testclient import TestClient
import pytest
import yaml

import api
from core.task_runner import TaskRunner


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    Path("config.yaml").write_text(yaml.safe_dump({"target_language": "English"}), encoding="utf-8")
    monkeypatch.setattr(api, "runner", TaskRunner())
    monkeypatch.delenv("VIDEOLINGO_API_TOKEN", raising=False)
    with TestClient(api.app, base_url="http://127.0.0.1:8000") as client:
        yield client
    api.runner.stop()
    if api.runner._thread:
        api.runner._thread.join(3)


def parse(text):
    """[(id, event, data)] of an SSE body."""
    events = []
    for block in text.strip().split("\n\n"):
        fields = dict(line.split(": ", 1) for line in block.splitlines() if not line.startswith(":"))
        events.append((int(fields["id"]), fields["event"], json.loads(fields["data"])))
    return events


def run(steps):
    api.runner.start(steps)
    api.runner._thread.join(3)
    assert not api.runner._thread.is_alive()


def test_events_replay_a_run(client):
    def work():
        for i in range(3):
            TaskRunner.report(i + 1, 3, f"chunk {i + 1}/3")
    run([("First", lambda: None), ("Second", work)])

    events = parse(client.get("/events", params={"after": 0, "follow": False}).text)
    kinds = [kind for _, kind, _ in events]
    assert kinds[0] == "state" and kinds[-1] == "state"
    assert events[0][2]["state"] == "running" and events[-1][2]["state"] == "completed"
    steps = [data for _, kind, data in events if kind == "step"]
    assert [(s["index"], s["label"]) for s in steps] == [(0, "First"), (1, "Second")]
    progress = [data for _, kind, data in events if kind == "progress"]
    assert progress[-1] == {"run_id": api.runner.run_id, "done": 3, "total": 3,
                            "detail": "chunk 3/3", "overall": 1.0}
    assert [seq for seq, _, _ in events] == sorted(seq for seq, _, _ in events)
    assert {data["run_id"] for _, _, data in events} == {api.runner.run_id}

    # A reconnect gets only what came after its last id
    last = events[-2][0]
    assert [seq for seq, _, _ in parse(client.get("/events", params={"after": last, "follow": False}).text)] == [events[-1][0]]
    assert client.get("/events", headers={"Last-Event-ID": str(last)}, params={"follow": False}).text.count("event: ") == 1


def test_new_connection_and_lost_events_get_a_snapshot(client):
    run([("Only", lambda: None)])
    events = parse(client.get("/events", params={"follow": False}).text)
    assert events[0][1] == "snapshot" and events[0][2]["state"] == "completed"
    assert events[0][0] == api.runner.seq and len(events) == 1

    # A newer id than the server knows (it restarted) yields a snapshot too
    events = parse(client.get("/events", params={"after": 10_000, "follow": False}).text)
    assert [kind for _, kind, _ in events] == ["snapshot"]

    # Events dropped from the buffer
    for i in range(api.runner._events.maxlen + 5):
        api.runner.emit_log(f"line {i}")
    events = parse(client.get("/events", params={"after": 1, "follow": False}).text)
    assert events[0][1] == "snapshot" and len(events) == 1


def test_status_has_sequence_and_detail(client):
    entered, release = threading.Event(), threading.Event()
    def work():
        TaskRunner.report(1, 4, "chunk 1/4")
        entered.set()
        assert release.wait(3)
    api.runner.start([("A", lambda: None), ("B", work)])
    try:
        assert entered.wait(1)
        body = client.get("/status").json()
        assert body["seq"] == api.runner.seq and body["run_id"] == api.runner.run_id
        assert body["detail"] == "chunk 1/4"
        assert body["progress"] == pytest.approx((1 + 0.25) / 2)
    finally:
        release.set()
        api.runner._thread.join(3)


def test_pause_and_resume(client):
    assert client.post("/pause").status_code == 409
    started, release = threading.Event(), threading.Event()
    reached = []
    def work():
        started.set()
        assert release.wait(3)
        TaskRunner.check_cancel()
        reached.append(True)
    api.runner.start([("Loop", work)])
    assert started.wait(1)
    assert client.post("/pause").json()["state"] == "paused"
    release.set()
    api.runner._thread.join(0.3)
    assert api.runner._thread.is_alive() and not reached  # held at check_cancel
    assert client.post("/resume").json()["state"] == "running"
    api.runner._thread.join(3)
    assert reached and api.runner.state == "completed"
    states = [data["state"] for _, kind, data in parse(client.get("/events", params={"after": 0, "follow": False}).text)
              if kind == "state"]
    assert states == ["running", "paused", "running", "completed"]


def test_report_without_a_runner_is_a_no_op():
    TaskRunner.report(1, 2, "nothing")
    from core.utils import report_progress
    report_progress(1, 2)


def test_report_is_throttled(client):
    def work():
        for i in range(1, 501):
            TaskRunner.report(i, 500)
    run([("Fast", work)])
    progress = [d for _, kind, d in parse(client.get("/events", params={"after": 0, "follow": False}).text)
                if kind == "progress"]
    assert 2 <= len(progress) < 50 and progress[-1]["done"] == 500


def test_log_tee_passes_through_and_emits_while_active(client):
    stream = io.StringIO()
    tee = api.LogTee(stream, api.log_line)
    tee.write("before the task\n")
    release = threading.Event()
    api.runner.start([("Logging", lambda: release.wait(3))])
    try:
        tee.write("\x1b[32mgreen\x1b[0m line\npartial")
        tee.write(" done\r\n\n   \nprogress 1\rprogress 2\n")
    finally:
        release.set()
        api.runner._thread.join(3)
    assert stream.getvalue().startswith("before the task\n\x1b[32mgreen")
    logs = [data["text"] for _, kind, data in parse(client.get("/events", params={"after": 0, "follow": False}).text)
            if kind == "log"]
    assert logs == ["green line", "partial done", "progress 1", "progress 2"]


def test_health_and_shutdown(client, monkeypatch):
    body = client.get("/health").json()
    assert body["ok"] is True and body["api"] == api.API_LEVEL and body["version"]
    assert Path(body["root"]) == Path(api.__file__).resolve().parent

    monkeypatch.setattr(api, "server", None)
    assert client.post("/shutdown").status_code == 503
    fake = SimpleNamespace(should_exit=False)
    monkeypatch.setattr(api, "server", fake)
    release = threading.Event()
    api.runner.start([("Busy", lambda: release.wait(3))])
    try:
        assert client.post("/shutdown").status_code == 409 and not fake.should_exit
    finally:
        release.set()
        api.runner._thread.join(3)
    assert client.post("/shutdown").json() == {"stopping": True} and fake.should_exit


@pytest.mark.parametrize("host,code", [("127.0.0.1:8000", 200), ("localhost", 200), ("[::1]:9", 200),
                                       ("evil.example:8000", 400), ("127.0.0.1.evil.example", 400)])
def test_only_local_hosts(client, host, code):
    assert client.get("/health", headers={"host": host}).status_code == code


def test_token(client, monkeypatch):
    monkeypatch.setenv("VIDEOLINGO_API_TOKEN", "s3cret")
    assert client.get("/health").status_code == 401
    assert client.get("/health", headers={"authorization": "Bearer wrong"}).status_code == 401
    assert client.get("/health", headers={"authorization": "Bearer s3cret"}).status_code == 200


def test_follow_stream_ends_when_the_server_shuts_down(client, monkeypatch):
    # uvicorn waits for open connections on shutdown, so a live stream has to end by itself
    monkeypatch.setattr(api, "server", SimpleNamespace(should_exit=True))
    response = client.get("/events")
    assert [kind for _, kind, _ in parse(response.text)] == ["snapshot"]
