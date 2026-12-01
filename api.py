"""Local, single-user API. Start from the repository root with uv run start.py --api."""
from pathlib import Path
import asyncio
import hmac
import json
import os
import re
import shutil
import sys
from threading import Lock
from typing import Literal
from urllib.parse import urlparse

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field



def _configure_utf8_console():
    """Allow Rich and task threads to print Unicode on Windows."""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")


_configure_utf8_console()

from core.pipeline import get_steps
from core.task_runner import TaskRunner
from core.utils.config_utils import ConfigConflict, load_config, load_key, update_key, update_keys

app =FastAPI(title="VideoLingo", description="One operation at a time, using config.yaml and output/.")
runner = TaskRunner()
operation_lock = Lock()
OUTPUT = Path("output")
ROOT = Path(__file__).resolve().parent
API_LEVEL = 2  # raised when a client needs to know about new endpoints
ALLOWED_HOSTS = {"127.0.0.1", "localhost", "[::1]"}
server = None  # the uvicorn server when started from __main__, for /shutdown


# ------------
# host check and optional token
# ------------

@app.middleware("http")
async def local_only(request: Request, call_next):
    """Refuse other Host headers (DNS rebinding) and, with VIDEOLINGO_API_TOKEN set, requests without it."""
    host = request.headers.get("host", "")
    host = host.rsplit(":", 1)[0] if not host.endswith("]") else host
    if host not in ALLOWED_HOSTS:
        return JSONResponse({"detail": "Only local requests are accepted"}, status_code=400)
    token = os.environ.get("VIDEOLINGO_API_TOKEN")
    given = request.headers.get("authorization", "").encode("utf-8", "replace")
    if token and not hmac.compare_digest(given, f"Bearer {token}".encode("utf-8")):
        return JSONResponse({"detail": "Missing or wrong token"}, status_code=401)
    return await call_next(request)


class InputRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source: str = Field(min_length=1, description="Local file path or HTTP(S) video URL; an SRT file to translate subtitles without a video")
    subtitles: str | None = Field(default=None, min_length=1, description="Local SRT file that is used instead of the recognition")
    existing: Literal["reject", "archive", "replace"] = "reject"


class RunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    stage: Literal["transcribe", "subtitles", "dubbing", "all"] = "all"
    dubbing: bool = False
    target_language: str | None = Field(default=None, min_length=1)
    source_language: str | None = Field(default=None, min_length=1)


class SettingsPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: str = Field(min_length=1, description="The version from GET /settings; a stale one returns 409")
    changes: dict[str, object] = Field(min_length=1, description="Dotted keys, as in config.yaml, mapped to new values")


def require_idle():
    if runner.is_active:
        raise HTTPException(409, "An operation is active; wait for /status before continuing.")


def archive_output():
    from core.utils.onekeycleanup import cleanup
    cleanup()
    if OUTPUT.exists() and any(OUTPUT.iterdir()):
        raise RuntimeError("Some output files could not be archived; inspect output/ before retrying.")


def subtitle_file(path):
    """The SRT file of a request, which has to be one with subtitles in it."""
    from core._2_import_subtitles import read_cues
    path = Path(path).resolve()
    if not path.is_file() or path.suffix.lower() != ".srt" or path.is_relative_to(OUTPUT.resolve()):
        raise HTTPException(422, "Subtitles must be an existing SRT file outside output/")
    try:
        read_cues(path.read_bytes())
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return path


def prepare_input(source, existing, subtitles=None):
    from core._1_ytdlp import (download_video_ytdlp, write_input_manifest,
                              sanitize_filename, GENERATED_AUDIO_NAMES, GENERATED_VIDEO_NAMES)
    from core._2_import_subtitles import add_input_subtitles
    if OUTPUT.exists() and any(OUTPUT.iterdir()):
        if existing == "archive":
            archive_output()
        elif existing == "replace":
            shutil.rmtree(OUTPUT)
    OUTPUT.mkdir(exist_ok=True)
    if urlparse(source).scheme in {"http", "https"}:
        download_video_ytdlp(source, resolution=load_key("ytb_resolution"))
    elif Path(source).suffix.lower() == ".srt":
        subtitles = Path(source)
    else:
        source = Path(source)
        name = sanitize_filename(source.stem) + source.suffix.lower()
        if name.lower() in GENERATED_AUDIO_NAMES | GENERATED_VIDEO_NAMES:
            name = "input_" + name
        destination = OUTPUT / name
        shutil.copy2(source, destination)
        kind = "video" if source.suffix.lower()[1:] in load_key("allowed_video_formats") else "audio"
        write_input_manifest(str(destination), kind)
    if subtitles:
        add_input_subtitles(subtitles.name, subtitles.read_bytes())


@app.post("/input", status_code=202)
def set_input(request: InputRequest):
    """Prepare input in the background; poll /status before POST /run."""
    with operation_lock:
        require_idle()
        parsed = urlparse(request.source)
        if parsed.scheme in {"http", "https"}:
            if not parsed.netloc:
                raise HTTPException(422, "Invalid URL")
            source = request.source
        else:
            source = Path(request.source).resolve()
            if not source.is_file():
                raise HTTPException(422, "Source file does not exist")
            if source.is_relative_to(OUTPUT.resolve()):
                raise HTTPException(422, "Source must be outside output/; use /run for an existing input.")
            formats = load_key("allowed_video_formats") + load_key("allowed_audio_formats")
            if source.suffix.lower() == ".srt":
                source = subtitle_file(source)
            elif source.suffix.lower()[1:] not in formats:
                raise HTTPException(422, "Unsupported media format")
            source = str(source)
        subtitles = subtitle_file(request.subtitles) if request.subtitles else None
        if OUTPUT.exists() and any(OUTPUT.iterdir()) and request.existing == "reject":
            raise HTTPException(409, "output/ is not empty; explicitly choose archive or replace.")
        runner.start([("Prepare input", lambda: prepare_input(source, request.existing, subtitles))])
        return {"accepted": True}


@app.post("/run", status_code=202)
def run(request: RunRequest):
    """Run or retry the shared pipeline. Parameters are saved to config.yaml."""
    with operation_lock:
        require_idle()
        from core._1_ytdlp import find_media_file
        try:
            _, kind = find_media_file()
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
        needs_dubbing = request.stage == "dubbing" or (request.stage == "all" and request.dubbing)
        if needs_dubbing and kind in ("audio", "subtitle"):
            raise HTTPException(422, "Input without a video supports subtitles only, as in the UI.")
        if request.stage == "dubbing" and not all((OUTPUT / name).exists() for name in ("src.srt", "trans.srt")):
            raise HTTPException(409, "Generate subtitles before starting dubbing.")
        if request.target_language is not None:
            update_key("target_language", request.target_language)
        if request.source_language is not None:
            update_key("whisper.language", request.source_language)
        runner.start(get_steps(request.stage, request.dubbing))
        return {"accepted": True}


@app.get("/status")
def status():
    """In-memory execution state; output files survive server restarts."""
    seq = runner.seq  # read first: events after it are not reflected below
    files = sorted(p.name for p in OUTPUT.glob("*") if p.is_file() and not p.name.startswith('.'))
    return {
        "seq": seq,
        "run_id": runner.run_id or None,
        "state": runner.state,
        "active": runner.is_active,
        "step": runner.current_label or None,
        "step_index": runner.current_step,
        "total_steps": runner.total_steps,
        "progress": runner.progress,
        "detail": runner.detail or None,
        "error": runner.error_msg or None,
        "pause_message": runner.pause_message or None,
        "files": files,
    }


@app.post("/pause")
def pause():
    """Pause a running task at its next check point (between steps, or inside long loops)."""
    with operation_lock:
        if runner.state != "running":
            raise HTTPException(409, "No task is running.")
        runner.pause()
        return {"state": runner.state}


@app.post("/resume")
def resume():
    """Continue a paused task, such as the checkpoints of pause_before_translate and pause_after_translate."""
    with operation_lock:
        if runner.state != "paused":
            raise HTTPException(409, "No task is paused.")
        runner.resume()
        return {"state": runner.state}


@app.post("/stop")
def stop():
    """Cooperative stop: wait until active=false before another operation."""
    with operation_lock:
        runner.stop()
        return {"state": runner.state}


# ------------
# settings
# ------------

def addable_keys():
    """Settings the UI adds to a config.yaml written before they existed, with an example value for the type."""
    from core.utils.subtitle_style import DEFAULT_STYLE, BURN_MODE_KEYS
    keys = {
        "whisper.backend": "qwen", "whisper.mai_provider": "azure", "whisper.mai_api_key": "",
        "whisper.mai_region": "", "whisper.mai_openrouter_api_key": "",
        "translation_style": "", "pause_after_translate": False, "subtitle.target_multiplier": 1.0,
    }
    keys.update({key: default for key, default in BURN_MODE_KEYS.values()})
    keys.update({f"subtitle.style.{kind}.{key}": value
                 for kind, style in DEFAULT_STYLE.items() for key, value in style.items()})
    return keys


def is_secret(name):
    return name == "key" or name.endswith(("_key", "token"))


def masked_settings(data, prefix="", secrets=None):
    """Plain JSON of the config with secret values replaced by None; secrets maps their keys to whether they are set."""
    secrets = {} if secrets is None else secrets
    if isinstance(data, dict):
        plain = {}
        for name, value in data.items():
            key = f"{prefix}{name}"
            if is_secret(str(name)) and not isinstance(value, (dict, list)):
                secrets[key] = bool(value)
                plain[name] = None
            else:
                plain[name] = masked_settings(value, key + ".", secrets)[0]
        return plain, secrets
    if isinstance(data, list):
        return [masked_settings(value, prefix, secrets)[0] for value in data], secrets
    for kind in (bool, int, float, str):
        if isinstance(data, kind):
            return kind(data), secrets
    return data, secrets


def settings_response():
    data, version = load_config()
    settings, secrets = masked_settings(data)
    return {"version": version, "settings": settings, "secrets": secrets}


@app.get("/settings")
def get_settings():
    """config.yaml as JSON. Secret values are null; `secrets` says which of them are set."""
    return settings_response()


@app.patch("/settings")
def patch_settings(request: SettingsPatch):
    """Change several settings at once: all or nothing, only while no operation is active."""
    with operation_lock:
        require_idle()
        try:
            update_keys(request.changes, expected_version=request.version, addable=addable_keys())
        except ConfigConflict as exc:
            raise HTTPException(409, "config.yaml changed since it was read; GET /settings and retry.") from exc
        except KeyError as exc:
            raise HTTPException(422, exc.args[0]) from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        return settings_response()


@app.get("/files/{name}")
def file(name: str):
    path = (OUTPUT / name).resolve()
    if path.parent != OUTPUT.resolve() or name.startswith('.') or not path.is_file():
        raise HTTPException(404, "Output file not found")
    return FileResponse(path, filename=path.name)


@app.post("/archive", status_code=202)
def archive():
    """Move output into history/ using the existing archive behavior."""
    with operation_lock:
        require_idle()
        if not OUTPUT.exists() or not any(OUTPUT.iterdir()):
            raise HTTPException(409, "No output to archive")
        runner.start([("Archive output", archive_output)])
        return {"accepted": True}


# ------------
# live events (Server-Sent Events)
# ------------

def sse(seq, kind, data):
    return f"id: {seq}\nevent: {kind}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


@app.get("/events")
async def events(request: Request, after: int | None = None, follow: bool = True):
    """Live state, step, progress and log events. Without `after` or Last-Event-ID the stream starts
    with a `snapshot` (the /status payload); a reconnect replays what was missed, or sends a
    snapshot when it is no longer kept. `follow=false` ends the stream after the replay."""
    header = request.headers.get("last-event-id", "")
    if after is None and header.isdigit():
        after = int(header)

    async def stream():
        last = after
        quiet = 0.0
        if last is None:
            snapshot = status()
            last = snapshot["seq"]
            yield sse(last, "snapshot", snapshot)
        while True:
            batch, complete = runner.events_after(last)
            if not complete:
                snapshot = status()
                last = snapshot["seq"]
                yield sse(last, "snapshot", snapshot)
                batch = runner.events_after(last)[0]
            for seq, kind, data in batch:
                yield sse(seq, kind, data)
                last = seq
            if not follow or await request.is_disconnected():
                return
            quiet = 0.0 if batch else quiet + 0.2
            if quiet >= 15:
                yield ": ping\n\n"
                quiet = 0.0
            await asyncio.sleep(0.2)

    return StreamingResponse(stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


# ------------
# lifecycle
# ------------

def app_version():
    match = re.search(r"VERSION\s*=\s*['\"]([^'\"]+)", (ROOT / "setup.py").read_text(encoding="utf-8"))
    return match.group(1) if match else None


@app.get("/health")
def health():
    """For launchers: the server is up; `api` is raised when endpoints are added, `root` is the repository."""
    return {"ok": True, "version": app_version(), "api": API_LEVEL, "root": str(ROOT)}


@app.post("/shutdown")
def shutdown():
    """Stop the server when no operation is active."""
    with operation_lock:
        require_idle()
        if server is None:
            raise HTTPException(503, "The server was not started by api.py and can not stop itself.")
        server.should_exit = True
        return {"stopping": True}


class LogTee:
    """Passes console output through and sends each line as a `log` event while a task is active."""
    ANSI = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")

    def __init__(self, stream, sink):
        self._stream, self._sink = stream, sink
        self._buffer = ""
        self._lock = Lock()

    def write(self, text):
        written = self._stream.write(text)
        with self._lock:
            self._buffer += text
            *lines, self._buffer = re.split(r"\r\n|\r|\n", self._buffer)
        for line in lines:
            line = self.ANSI.sub("", line).rstrip()
            if line.strip():
                self._sink(line[:2000])
        return written

    def flush(self):
        self._stream.flush()

    def __getattr__(self, name):
        return getattr(self._stream, name)


def log_line(text):
    if runner.is_active:
        runner.emit_log(text)


def main():
    import argparse
    import socket
    import uvicorn

    parser = argparse.ArgumentParser(description="VideoLingo local API")
    parser.add_argument("--port", type=int, default=8000, help="0 picks a free port")
    args = parser.parse_args()
    port = args.port
    if port == 0:
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]

    sys.stdout = LogTee(sys.stdout, log_line)
    sys.stderr = LogTee(sys.stderr, log_line)

    class ReadyServer(uvicorn.Server):
        async def startup(self, sockets=None):
            await super().startup(sockets)
            if not self.should_exit:
                # Launchers wait for this line
                print(f"VIDEOLINGO_API_READY port={port}", flush=True)

    global server
    server = ReadyServer(uvicorn.Config(app, host="127.0.0.1", port=port))
    server.run()


if __name__ == "__main__":
    main()
