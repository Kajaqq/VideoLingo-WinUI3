# Local HTTP API

The API replaces Excel batch mode. It uses the **same pipeline as Streamlit**, the existing
`config.yaml`, fixed `output/`, and `history/`. There is one operation at a time, no queue,
no database and no task directories. Use either the UI or API for a working directory.

## Start

Configure your LLM and other settings in `config.yaml`, then run from the repository root.
The same command installs any missing dependencies on first use:

```bash
uv run start.py --api
```

The server listens on `127.0.0.1:8000`. Interactive documentation: http://127.0.0.1:8000/docs;
OpenAPI schema: http://127.0.0.1:8000/openapi.json. This is a trusted local API; keep it on
localhost. Run one server process, without multiple workers.

- `--port N` picks another port (`uv run start.py --api --port 0` picks a free one). Once the
  server listens it prints `VIDEOLINGO_API_READY port=N`, which launchers wait for.
- Only requests whose `Host` is `127.0.0.1`, `localhost` or `[::1]` are accepted (`400`
  otherwise), which stops web pages from reaching the API through DNS rebinding.
- With the environment variable `VIDEOLINGO_API_TOKEN` set, every request needs
  `Authorization: Bearer <token>` (`401` otherwise). A desktop app that starts the server
  sets a random token.
- `GET /health` returns `{"ok": true, "version", "api", "root"}`: `api` is raised when
  endpoints are added, `root` is the repository folder. `POST /shutdown` stops the server when
  no operation is active (`409` otherwise).

## Process a video

Send JSON with `Content-Type: application/json`:

```http
POST /input
{"source": "/absolute/path/video.mp4"}
```

On Windows use a JSON path such as `"C:/Videos/video.mp4"`. HTTP(S) video URLs are also
accepted. Local files are copied into `output/`; source files are untouched.
`202` means accepted, not finished. Poll `GET /status` until `active` is false and
`state` is `completed`, then start processing:

```http
POST /run
{"stage": "all", "target_language": "zh", "dubbing": true}
```

`stage` is `transcribe`, `subtitles`, `dubbing`, or `all` (default). `dubbing` defaults to false and
only controls whether `all` includes dubbing. `stage: dubbing` requires existing subtitles.
`stage: transcribe` stops after the source subtitles: it writes `src.srt` only, without
translation or video. A later `subtitles` run reuses the transcription.
On Intel Macs, dubbing uses the new voice without mixing in the original background sound.
Audio-only input supports subtitles, matching the UI. Optional `source_language` and
`target_language` are saved to `config.yaml`; other settings use that file directly.
Do not edit configuration while processing.

Poll `GET /status` again. It returns `state`, `active`, `step`, `step_index` (zero-based),
`total_steps`, `progress`, `error`, and top-level output `files`. Progress counts completed
step groups, not elapsed time. States: `idle`, `running`, `paused`, `stopping`, `stopped`,
`completed`, `error`. With `pause_before_translate: true` in `config.yaml` the task pauses
after the terminology is extracted: `state` is `paused` and `pause_message` says why. Edit
`output/log/terminology.json` if needed, then continue with `POST /resume`.
`pause_after_translate: true` pauses in the same way after the translation: edit the
`Translation` column of `output/log/translation_results.xlsx`, keep the `Source` column and
the rows as they are, then continue with `POST /resume`.

```http
GET /files/trans.srt
POST /archive
```

## Live events

`GET /events` is a Server-Sent Events stream, an alternative to polling `/status`:

```
id: 12
event: progress
data: {"run_id": "…", "done": 17, "total": 64, "detail": "Translated 17/64 chunks", "overall": 0.61}
```

| Event | Data |
|---|---|
| `snapshot` | The `/status` payload; the first event of a new connection, and sent when events were missed |
| `state` | `state`, `pause_message`, `error` |
| `step` | `index`, `total`, `label`, `overall` |
| `progress` | `done`, `total`, `detail`, `overall`: progress inside the step (ASR segments, translation chunks), at most ~10 a second |
| `log` | `text`: one console line, while an operation is active (only when started through `api.py`) |
| `cost` | `cost`, `requests`: the LLM cost of this run so far in USD, when the server reports it (OpenRouter) |

Every event has `run_id`, new for each operation. On reconnect send the last `id` as
`Last-Event-ID` (or `?after=<id>`): missed events are replayed while they are still kept (the
last 2000), otherwise a `snapshot` comes first. `?follow=false` ends the stream after the
replay. A `: ping` comment is sent every 15 s when nothing happens. `/status` also has `seq`
(the last event id it reflects), `run_id` and `detail`; `progress` includes the progress
inside the current step.

`POST /pause` pauses a running task at its next check point (`409` when nothing runs);
`POST /resume` continues it.

## Settings

```http
GET /settings
PATCH /settings
{"version": "<version from GET>", "changes": {"api.model": "model-b", "max_workers": 2}}
```

`GET /settings` returns `config.yaml` as JSON with a `version` (SHA-256 of the file). Secret
values (keys named `key`, `*_key` or `*token`) are `null`; `secrets` maps each of them to
whether it is set. `PATCH /settings` changes several dotted keys, the names used in
`config.yaml`, in one write: all or nothing, comments kept. It returns the same shape as `GET`.

- `409` while an operation is active, or when `version` is stale (the file changed since it
  was read, e.g. by the UI or by hand): read again and retry.
- `422` for an unknown key or a value of another type than the current one (`true` for a
  boolean, a number for a number, a string for a string). Settings that the UI adds to an
  older `config.yaml` (`whisper.backend`, `whisper.mai_*`, `translation_style`,
  `pause_after_translate`, `subtitle.*_video_subtitles`, `subtitle.video_output`,
  `subtitle.target_multiplier`, `subtitle.style.*`) may be missing from the file and are then added.
- Send only the keys that changed; masked secrets are never sent back.
- Settings with fixed choices (`whisper.runtime`, `whisper.backend`, `whisper.mai_provider`,
  `subtitle.*_video_subtitles`, `subtitle.video_output`, `ytb_resolution`) must be one of them (`422` otherwise).

Helpers for a settings page:

| Request | Result |
|---|---|
| `GET /settings/options` | `recognition_languages` (`code`, `label`), `enums` (the fixed choices above), `whisperx_installed`, `demucs_available` (vocal separation can be turned on: installed, or installed by the next `uv run start.py`; false only on Intel Macs without it), `video_formats`, `audio_formats` |
| `POST /settings/check-llm` | `{"ok", "error", "credits"}`: one test request to the configured LLM, never from the cache. For OpenRouter, `credits` has `usage`, `limit`, `limit_remaining` and `is_free_tier` of the key (USD) |
| `GET /settings/llm-models` | `{"models": [...], "details": [...]}` from the base URL's `/models`; empty when it can not be read. For OpenRouter, `details` lists `id`, `name`, `context_length`, `prompt_price` / `completion_price` (USD per million tokens, `null` when unknown), `json` and `reasoning` support |
| `POST /settings/detect-azure-region` | `{"region"}`: the region of the saved `whisper.mai_api_key`, saved to `whisper.mai_region` when found |

## OpenRouter

When `api.base_url` points at `openrouter.ai`, LLM requests also use OpenRouter's own options,
all optional, from `api.openrouter.*` (added with `PATCH /settings` to an older `config.yaml`):

| Setting | Sent as |
|---|---|
| `fallback_models` (list) | `models`: tried in order when `api.model` fails or is unavailable |
| `sort` (`""`, `price`, `throughput`, `latency`) | `provider.sort` |
| `deny_data_collection` (bool) | `provider.data_collection: "deny"` |
| `reasoning_effort` (`""`, `none` … `xhigh`) | `reasoning: {effort, exclude: true}` |

JSON requests (`api.llm_support_json`) add `provider.require_parameters: true`, so only providers
that honour `response_format` answer. Requests carry the attribution headers `HTTP-Referer` and
`X-OpenRouter-Title: VideoLingo`. The reported cost, and the model and provider that answered,
are saved with each entry in `output/gpt_log/`, and `/status` has `llm_cost` (USD, this run;
`null` when nothing reported a cost). Other servers get the plain OpenAI request, as before.

## Input and results state

`GET /input` returns the prepared input: `kind` (`video`, `audio`, `subtitle`, or `null`),
the absolute `media` path, the user's `subtitles` file, and an `error` when `output/` holds
more than one candidate. `/status` also reports `transcribed` (`src.srt` exists) and
`subtitled` (the subtitle stage finished), the same checks as the Streamlit page.

`GET /plan?stage=subtitles&dubbing=false` returns `{"steps": [...]}`: the step labels that
`POST /run` with the same `stage` and `dubbing` would run, in order. A client can list the steps
before a run starts and match them with the `step` events.

## Review checkpoints in a client

Instead of editing the files by hand at the `pause_before_translate` / `pause_after_translate`
pauses, a client can use:

```http
GET /review/terminology        -> {"theme": "...", "terms": [{"src", "tgt", "note"}]}
PUT /review/terminology        {"terms": [...], "theme": "optional"}
GET /review/translation        -> {"rows": [{"source", "translation"}]}
PUT /review/translation        {"rows": [...]}
```

`GET` returns `404` until the file exists. `PUT` is accepted while the task is paused at the
matching checkpoint, or while nothing runs (`409` otherwise). The translation rows and their
sources must stay as they are, and no translation may be emptied (`422`). Then `POST /resume`.

## Existing subtitles

To translate subtitles that you already have, pass an SRT file (UTF-8). They are used instead
of the recognition, with their own lines and times:

```http
POST /input
{"source": "/absolute/path/video.mp4", "subtitles": "/absolute/path/video.srt"}
```

An SRT file as `source` translates the subtitles without a video: the result is subtitle files
only, as for audio-only input. The language of the subtitles can not be detected, so set
`source_language` (or `whisper.language` in `config.yaml`) to their language, not to `auto`.
The file is kept in `output/input/`.

Output files are also available directly in `output/`. File downloads only serve top-level
files inside this directory. `/archive` runs in the background: wait for completion before
preparing the next video. It retains the existing history behavior (same-name archives may
be overwritten); move results elsewhere first if you want to keep multiple versions.

## Serial processing, retries and stopping

- A busy `/input`, `/run`, or `/archive` returns `409`. Wait before submitting the next operation.
- `/input` rejects nonempty `output/` by default. Explicitly pass `"existing": "archive"`
  or `"existing": "replace"` to archive or delete old output before preparing the next input.
- Failed operations expose the error and step through `/status`. Fix the cause, then repeat
  `/run` to reuse existing intermediate files. No automatic whole-step retry is added.
- Changing parameters does **not** invalidate intermediate files. To regenerate with different
  settings, prepare the source again with `existing: archive` or `replace`, then run.
- `POST /stop` requests cooperative cancellation. It may wait for the current model/network call
  to finish. Wait for `active: false` before retrying or replacing input.
- Status is in memory. After a server restart it is `idle`; files remain, and `/run` can retry.
- No CLI, Excel task file, persistent job history, or service queue is needed. An agent can loop:
  input → wait → run → wait → collect results → archive → wait → next input.

## Tests (no model downloads)

pytest and httpx are in the environment that `uv run start.py` syncs (the default `dev`
group). `--no-sync` keeps uv from re-syncing without the extras that `start.py` chose.

```bash
uv run --no-sync pytest tests/test_api.py
```
