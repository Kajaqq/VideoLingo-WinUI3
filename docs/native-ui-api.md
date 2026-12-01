# API additions for a native Windows UI (sketch)

Status: implemented, and used by the WinUI 3 app in `desktop/` (see `desktop/README.md`).
The sections below are the original sketch; these notes list where the result differs.

`GET`/`PATCH /settings` with `update_keys`, `load_config` and `ConfigConflict` in
`config_utils.py` (tests in `tests/test_api_settings.py`). Differences from the sketch below:
the request needs `version`; `update_key` keeps its own write path for now.

Also implemented (see `docs/api.md`, tests in `tests/test_api_events.py`): `/events`, `/pause`,
`TaskRunner.report` / `report_progress` (called per ASR segment in `core/_2_asr.py`, covering
every runtime, and per translation chunk), the log tee, `/health`, `/shutdown`, `--port`, the
Host check and `VIDEOLINGO_API_TOKEN`. Differences: a new connection always starts with a
`snapshot`; there is no `files` event (refresh `/status` on `step`/`state` events).

Also implemented (tests in `tests/test_api_review.py`): `core/settings_options.py` (shared
with the sidebar), `/settings/options`, `/settings/check-llm`, `/settings/llm-models`,
`/settings/detect-azure-region`, enum checks in `PATCH /settings`, `GET /input`,
`transcribed` / `subtitled` in `/status`, `/review/terminology` / `/review/translation`, and
`GET /plan` (the step labels of a run before it starts).

One deliberate exception to the goal below: the desktop app reads finished files in `output/`
directly (it plays the input with the SRTs from `/health.root` + `output/`, and copies an SRT on
"Save as"). It still never writes `config.yaml` or `output/` itself.

Goal: a native front end (WinUI 3 / WPF) that
talks only to `uv run start.py --api` and never reads or writes `config.yaml` or `output/` itself.

Two gaps in today's API (`api.py`, see `docs/api.md`):

1. **Settings.** Only `target_language` and `source_language` can be set (through `/run`).
   Everything the Streamlit sidebar edits (`core/st_utils/sidebar_setting.py`) has no endpoint.
2. **Progress.** `/status` must be polled, `progress` only counts finished step groups,
   and console output (the useful part of a long run) is not visible at all.

---

## 1. Settings

### Endpoints

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/settings` | Whole config as JSON, secrets masked, plus a `version` |
| `PATCH` | `/settings` | Change several keys at once, atomically |
| `GET` | `/settings/options` | Choices for dropdowns (languages, ASR runtimes, TTS providers, …) |
| `POST` | `/settings/check-llm` | Same as the sidebar's "Check API" button |
| `GET` | `/settings/llm-models` | Model list from the configured `/v1/models` |
| `POST` | `/settings/detect-azure-region` | Same as the MAI "Detect Azure Speech region" button |

```http
GET /settings
200 {"version": "9f2c…", "settings": {"api": {"key": null, "base_url": "…", "model": "…"}, …},
     "secrets": {"api.key": true, "whisper.elevenlabs_api_key": false, …}}

PATCH /settings
{"version": "9f2c…", "changes": {"whisper.runtime": "mai", "whisper.mai_provider": "openrouter",
                                 "whisper.mai_openrouter_api_key": "sk-…"}}
200 {"version": "41ab…", "settings": {…}, "secrets": {…}}
```

### Rules

- **Dotted keys**, the same strings `load_key` / `update_key` use. The client sends only the
  keys the user changed, so masked secrets never round-trip.
- **Optimistic concurrency.** `version` is a SHA-256 of the `config.yaml` bytes. A PATCH whose
  `version` doesn't match returns `409` (someone edited the file by hand or through Streamlit);
  the client re-reads and shows the conflict.
- **Refuse while active.** `409` when `runner.is_active`. `docs/api.md` already says not to edit
  config during processing; now the server enforces it.
- **Known keys only.** A key must already exist, or be in `ADDABLE_KEYS`: the leaves the sidebar
  writes with `add_missing=True` (`whisper.backend`, `whisper.mai_*`, `translation_style`,
  `pause_after_translate`, `subtitle.*` burn settings, …), because older `config.yaml` files lack them.
  Anything else → `422`.
- **Type check** against the current value: bool stays bool, int may become float, str stays str,
  list stays list. Wrong type → `422` naming the key. Enum values are checked against `/settings/options`.
- **Secrets.** Leaves whose name ends in `key`, `api_key` or `token` come back as `null`, and
  `secrets` says whether each is set. This keeps keys off the screen and out of client logs;
  it is not access control (see Security below).
- `whisper.language` keeps its side effect (`update_key` also sets `detected_language`).

### Changes in `core/utils/config_utils.py`

`update_key` re-reads and rewrites the file per key, so five changes are five writes and a crash
in between leaves a half-applied config. Add one batched, atomic writer and a hash:

```python
def config_version():
    with lock:
        return hashlib.sha256(Path(CONFIG_PATH).read_bytes()).hexdigest()


def update_keys(changes, expected_version=None, addable=()):
    """Apply {dotted_key: value} under one lock with one atomic write; returns the new version."""
    with lock:
        raw = Path(CONFIG_PATH).read_bytes()
        if expected_version and hashlib.sha256(raw).hexdigest() != expected_version:
            raise ConfigConflict()
        data = yaml.load(raw.decode("utf-8"))
        for key, value in changes.items():
            _set_leaf(data, key, value, add_missing=key in addable)  # same walk + type check as update_key
        tmp = Path(CONFIG_PATH).with_suffix(".yaml.tmp")
        with open(tmp, "w", encoding="utf-8") as file:
            yaml.dump(data, file)
        os.replace(tmp, CONFIG_PATH)  # atomic on NTFS too
        return hashlib.sha256(Path(CONFIG_PATH).read_bytes()).hexdigest()
```

`update_key` can then become `update_keys({key: value}, addable=…)` so the UI, the API and the
pipeline share one write path. ruamel round-tripping keeps the comments as today.

### Options without Streamlit

`recognition_languages()` lives in `sidebar_setting.py` and `PROVIDERS` in `tts_settings.py`, both
of which import Streamlit. Move the plain data (language maps, runtimes, backends, TTS provider
list with their config keys) into a Streamlit-free module, e.g. `core/settings_options.py`,
which the sidebar and `/settings/options` both import. The AGENTS.md rule for new TTS methods
then points at that module instead of `tts_settings.py`.

`check_api()` and `_fetch_model_list()` move the same way; the endpoints call them directly
(synchronous, short timeouts, no `TaskRunner` involvement).

---

## 2. Progress and logs

### Event stream

`GET /events` — Server-Sent Events. One-way, auto-reconnect, plain HTTP; .NET 9+ parses it with
`System.Net.ServerSentEvents.SseParser`, so no WebSocket plumbing is needed on either side.

```
id: 42
event: step
data: {"run_id": "b1c…", "index": 3, "total": 9, "label": "Translate subtitles"}

id: 43
event: progress
data: {"run_id": "b1c…", "done": 17, "total": 64, "detail": "chunk 17/64", "overall": 0.36}

id: 44
event: log
data: {"run_id": "b1c…", "text": "✅ Translation chunk 17 finished"}

id: 45
event: state
data: {"run_id": "b1c…", "state": "paused", "pause_message": "…"}
```

Event kinds: `snapshot` (the full `/status` payload), `state`, `step`, `progress`, `log`, `files`
(the output file list changed, sent when a step ends).

- **Resume.** The client reconnects with `Last-Event-ID` (or `?after=42`). The server replays from
  an in-memory ring buffer. If the requested id has already fallen out of the buffer, or the
  server restarted, it sends a `snapshot` first, so the client never has to diff state.
- **`run_id`** is a new UUID per `runner.start()`; the client clears its log view when it changes.
- **Heartbeat**: a `: ping` comment every 15 s so a dead server is noticed.
- **`?follow=false`** ends the stream after the replay. Tests use it; `TestClient` cannot read an
  endless stream.
- `/status` stays for scripts and agents, plus the new `seq`, `run_id`, `detail` fields.

### Changes in `core/task_runner.py`

```python
# ------------
# event log
# ------------
seq: int = 0
run_id: str = ""
sub_done: int = 0
sub_total: int = 0
detail: str = ""
_events: deque = field(default_factory=lambda: deque(maxlen=2000))
_events_lock: threading.Lock = field(default_factory=threading.Lock)

def _emit(self, kind, **data):
    with self._events_lock:
        self.seq += 1
        self._events.append((self.seq, kind, {"run_id": self.run_id, **data}))

def events_after(self, seq):
    """(events, complete): complete is False when older events were dropped."""
    with self._events_lock:
        events = [e for e in self._events if e[0] > seq]
        oldest = self._events[0][0] if self._events else self.seq + 1
        return events, seq >= oldest - 1

@classmethod
def report(cls, done, total, detail=""):
    """Sub-step progress from long loops; a no-op outside a runner, like check_cancel."""
    runner = cls._current
    if runner is None:
        return
    runner.sub_done, runner.sub_total, runner.detail = done, total, detail
    runner._emit("progress", done=done, total=total, detail=detail, overall=runner.progress)
```

- `start`, `pause`, `resume`, `stop` and the end of `_run` emit `state`; each step emits `step`
  and resets `sub_done/sub_total`.
- `progress` becomes `(current_step + sub_done / sub_total) / total_steps`, so the bar moves
  inside a step instead of jumping once per group.
- Throttle `report` to about 10 events/s per runner so per-segment loops don't flood the buffer.
- `core/utils/__init__.py` exports a lazy `report_progress()` beside `check_cancel()`.

**Where to call `report_progress`** — the loops that already call `check_cancel()` and know their
length: translation chunks (`core/translate_lines.py` and its caller), Qwen ASR chunks
(`core/asr_backend/qwen_asr_local.py`), MAI uploads (`mai_asr.py`), TTS segment generation
(`core/tts_backend/*` via `tts_main.py`), the transcription cache loop. Steps without a natural
count (FFmpeg burn, Demucs) just show the step label; FFmpeg's `-progress pipe:1` could be parsed
later for a real percentage.

### Log capture

The pipeline prints with `print` and Rich from several threads (the translation pool uses
`max_workers`). `api.py` installs a line-buffered tee on `sys.stdout` / `sys.stderr` *before*
importing `core`, so Rich consoles bind to it:

- passes everything through to the real console (the terminal still shows the log);
- strips ANSI escapes, splits on newlines, and emits `log` events while `runner.is_active`;
- truncates very long lines (tracebacks are kept, one event per line).

### SSE endpoint

```python
@app.get("/events")
async def events(request: Request, after: int | None = None, follow: bool = True):
    last = after if after is not None else int(request.headers.get("last-event-id", 0) or 0)

    async def stream():
        nonlocal last
        quiet = 0.0
        while True:
            batch, complete = runner.events_after(last)
            if not complete:
                yield sse(runner.seq, "snapshot", status())
                batch = []
                last = runner.seq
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
                             headers={"Cache-Control": "no-cache"})
```

Polling the ring buffer every 200 ms keeps the runner thread free of asyncio; for a local
single-user server that is simpler than bridging a `threading.Condition` into the event loop.

---

## 3. Backend lifecycle (small, but the app needs it)

- `GET /health` → `{"ok": true, "version": "3.2.0", "api": 2}`. The app polls it after spawning
  `uv run start.py --api` and checks the `api` number to catch a stale backend.
- `POST /shutdown` → `409` while active, otherwise stops uvicorn. The app calls it on exit and
  kills the process tree only if that times out.
- Optional `--port 0` support in `start.py`, printing the chosen port, so the app never collides
  with something else on 8000.

---

## Security

The API is unauthenticated on `127.0.0.1`. With settings writable over HTTP, a malicious web
page becomes a slightly bigger concern:

- No CORS middleware (as today): browsers block cross-origin JSON `PATCH`/`POST` at the preflight.
- Add a **Host header check** (`127.0.0.1:<port>` / `localhost:<port>` only) to stop DNS
  rebinding, which would otherwise bypass the same-origin rule.
- Optional: the app generates a random token at launch, passes it in an environment variable,
  and sends it as `Authorization: Bearer …`; the server rejects requests without it.

---

## Tests (offline, in `tests/test_api.py`)

- `GET /settings` masks secrets and reports `secrets` correctly.
- `PATCH /settings`: success returns a new version; stale version → 409; while active → 409;
  unknown key → 422; key in `ADDABLE_KEYS` missing from the file → added; wrong type → 422;
  comments in `config.yaml` survive.
- `update_keys` leaves the file untouched when one of several keys is invalid.
- `/events?follow=false&after=0` replays `state`/`step`/`progress` for a fake two-step run;
  `after` older than the buffer yields a `snapshot` first; `run_id` changes between runs.
- `TaskRunner.report` is a no-op without a runner; `progress` includes sub-progress.
- Log tee: a `print` inside a step shows up as a `log` event with ANSI stripped.

## Suggested order

1. `update_keys` + `config_version` + `GET/PATCH /settings` (unblocks the settings page).
2. `TaskRunner` events + `/events` with `state`/`step` only (replaces polling).
3. `report_progress` call sites, then log capture.
4. Options module, check-llm / model list / Azure region, `/health`, `/shutdown`, Host check.
