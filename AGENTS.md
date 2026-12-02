# AGENTS.md

VideoLingo: video → ASR → LLM translation → bilingual subtitles → TTS dubbing. Python **3.14** (3.12 and 3.13 still work; Intel Macs stay on 3.12; 3.15 is not supported), FFmpeg, `uv` 0.11.25+. PyTorch is 2.9.1 everywhere except Intel Macs (2.2.2); WhisperX 3.8.6 pins torch 2.8, so a scoped uv override in `pyproject.toml` moves its pins to 2.9 (see the comment there before touching torch pins). `torch_versions()` in `env_check.py` repeats the pins and must change with them.

There are three front ends on one Python core: the Streamlit page (`st.py`), the local API (`api.py`), and a native Windows app in `desktop/` (WinUI 3, C#, .NET 10) that is a pure client of that API. The desktop app covers the subtitle workflow only (no dubbing); see `desktop/README.md`.

For how the system works (stages, backends, data contracts, API endpoints), read `Architecture.md` before changing pipeline, ASR, TTS or typesetting code. Topic-specific design notes live in `docs/*.md` (audio timeline, loudness, FFmpeg runtime, API, downloads). This file only lists commands and the rules that are easy to break.

## Commands

```bash
uv run start.py            # uv sync (extras from config.yaml), fetch FFmpeg, launch Streamlit UI (port 8501)
uv run start.py --api      # local FastAPI server (http://127.0.0.1:8000/docs)
uv run start.py --check    # environment health check (installs nothing)
uv run start.py --install  # sync the environment (uv sync) and fetch FFmpeg, create config.yaml from the example, no launch
uv run start.py --local-asr / --demucs / --whisperx / --torch cpu|cu126   # add an optional extra (kept on later runs)
uv run --no-sync pytest -q                         # offline test suite (after start.py has synced)
uv run --no-sync pytest -q -n 6 --dist loadfile    # the same on 6 worker processes, about twice as fast
uv run --no-sync pytest -q tests/test_api.py -k status   # single file / single test
```

Desktop app (Windows, .NET 10 SDK; no Python needed for its tests):

```powershell
dotnet build desktop/VideoLingo.Desktop.sln -p:Platform=x64
dotnet test desktop/tests/VideoLingo.Client.Tests
dotnet publish desktop/src/VideoLingo.Desktop -p:PublishProfile=win-x64   # self-contained, desktop/publish/win-x64/
```

- No linter or formatter is configured.
- `tests/test_pipeline_integration.py` is a real end-to-end run that spends API credits. It is skipped unless `VIDEOLINGO_TEST_AUDIO` and `VIDEOLINGO_TEST_API_KEY` are set. Don't run it unless asked.
- Tests must stay offline (mock network/LLM/TTS, write media into pytest temp dirs) and pass on Windows too.
- Tests must also pass in parallel (`pytest-xdist`, in the `dev` group). Don't share files outside pytest temp dirs between test files. `--dist loadfile` keeps each file on one worker. More workers than about 6 is slower, because each worker spends ~10 s on imports and collection. For a single file or test, run without `-n`.
- Use `--no-sync` with `uv run` for anything but `start.py`: a plain `uv run` syncs without the extras that `start.py` chose. Tests that need local ASR, Demucs or Hugging Face skip themselves in an API-only environment.

## Rules that are easy to break

- **UI and API share one core.** `st.py` and `api.py` both run `core/pipeline.py` through `core/task_runner.py`. A pipeline change must work for both, and the desktop app sees it only through the API.
- **Step functions are referenced by string.** `SUBTITLE_STEPS` / `TRANSCRIBE_STEPS` / `DUBBING_STEPS` in `core/pipeline.py` name functions as `"module.function"`. Renaming or moving a stage function means updating those strings.
- **Stale outputs skip stages.** `@check_file_exists` skips a stage when its output file exists. When testing a changed stage, delete its output under `output/` first.
- **Use the path constants.** All `output/` paths come from `core/utils/models.py`; don't hard-code them.
- **Never swallow `StopTask`.** Long loops should call `TaskRunner.check_cancel()`. Broad `except Exception` blocks must let `StopTask` through (as `@except_handler` does), or Stop/Pause stops working.
- **LLM answers are cached.** `core/utils/ask_gpt.py` caches by prompt in `output/gpt_log/`. An unchanged prompt replays the old answer, so clear `output/gpt_log/` when testing LLM-side changes. Prompts live in `core/prompts.py`.
- **Config goes through `core/utils/config_utils.py`** (`load_key`, `load_key_or`, `update_key`). It holds a lock and preserves comments in `config.yaml`. Don't write the YAML directly.
- **Dependencies live in `pyproject.toml` + `uv.lock`.** Run `uv lock` after changing a pin and commit both. The base install is API-only and has no PyTorch. Local models are extras: `local-asr` (Qwen3-ASR, silero-vad, librosa), `demucs` and `whisperx` (used with `local-asr`); on Windows/Linux each needs one PyTorch extra, `cu128`, `cu126` (Maxwell/Pascal GPUs) or `cpu` (they conflict). `start.py` picks the extras from its flags, from `config.yaml` (`whisper.runtime: local`, `demucs: true`) and from what is already installed, and syncs with `--inexact`, so spaCy models downloaded at runtime survive. Code that imports an extra's package must import it lazily and fail with a message that says how to install it; never import `torch`, `huggingface_hub` or the ASR/Demucs packages at module level in code the base install runs. `env_check.py` does what uv can't: FFmpeg download, Linux CJK fonts, health checks.
- **Keep package `__init__` imports lazy.** `core/__init__.py` and `core/utils/__init__.py` defer heavy imports so `env_check.py` and partial environments can import them before every dependency is installed.
- **New TTS method** needs a module in `core/tts_backend/`, a branch in `tts_main.py`, and an entry in `PROVIDERS` in `core/st_utils/tts_settings.py`.
- **Spreadsheet cells** in intermediate `.xlsx` files are parsed with `parse_task_literal()` (`core/utils/task_literals.py`), never `eval`.
- **Joining words** uses `join_words()` / `get_joiner()` from `config_utils.py`, because zh, yue, ja, th, lo, km, my and bo have no spaces.
- **Never commit real API keys in `config.yaml`.**
- **Docs: English only.** Update only English docs (`README.md`, `*.en-US.md`, `docs/*.md`). Non-English docs (`*.zh-CN.md` and other translations) are out of scope for this repo: don't edit them. This does not cover the UI string files in `translations/*.json`, which must stay complete.

## Local API and the desktop app

The API contract is in `docs/api.md` (design notes: `docs/native-ui-api.md`). The desktop app talks only to it, so the API is the boundary between the two halves.

- **Response shapes are a contract.** The C# records in `desktop/src/VideoLingo.Client/ApiModels.cs` map the snake_case JSON of `api.py`. Renaming or removing a field in `/status`, `/settings`, `/input`, `/review/*`, `/health` or an `/events` payload breaks the app; update the records and `desktop/tests/VideoLingo.Client.Tests` with it.
- **API level.** When the app needs a new endpoint or field, raise `API_LEVEL` in `api.py` and `RequiredApiLevel` in `desktop/src/VideoLingo.Desktop/Services/BackendHost.cs` together. The app refuses an older backend.
- **Launch protocol.** `BackendHost` runs `uv run start.py --api --port 0` (or `api.py --port 0` with `VIDEOLINGO_PYTHON`) and waits for the stdout line `VIDEOLINGO_API_READY port=N`. Keep that line, the `--port` option of `start.py` and `api.py`, and `POST /shutdown` working.
- **Requests are local only.** A middleware in `api.py` rejects other `Host` headers and, when `VIDEOLINGO_API_TOKEN` is set, requests without `Authorization: Bearer <token>`. API tests must create `TestClient(api.app, base_url="http://127.0.0.1:8000")`, as the existing ones do.
- **Live events.** `TaskRunner` emits `state`, `step`, `progress`, `cost` and `log` events that `GET /events` streams as SSE. Call `report_progress(done, total, detail)` (`core/utils`) in long loops so the app shows progress inside a step. Long-lived streams must end when the server shuts down, or `/shutdown` hangs.
- **Settings over the API.** `PATCH /settings` writes through `update_keys()` with the `version` from `GET /settings`, all or nothing. Secret values (keys named `key`, `*_key`, `*token`, `*_api`) come back as `null`, so a client must never send `null` back for them. A setting that older `config.yaml` files lack must be listed in `addable_keys()` in `api.py`; a setting with fixed choices goes in `enum_settings()` in `core/settings_options.py`, which the Streamlit sidebar shares.
- **Pause messages identify the review checkpoints.** The desktop Review page recognises them by the file names `terminology.json` and `translation_results.xlsx` in `REVIEW_*` / `INVALID_*` in `core/pipeline.py`. Keep those names in the messages.
- **The app never writes `config.yaml` or `output/` itself.** It only reads finished files in `output/` (under `/health.root`) to play and save subtitles. Everything else goes through the API.

## UI translations

UI strings are keys passed to `translate()` (`translations/translations.py`), including pipeline step labels and pause messages. Every key must exist in all 7 files in `translations/*.json` (`en`, `zh-CN`, `zh-HK`, `ja`, `es`, `ru`, `fr`). Brand and provider names are not translated. `tests/test_ui_translations.py` enforces this.

The desktop app does not use `translations/*.json`. Its strings live in `desktop/src/VideoLingo.Desktop/Strings/en-US/Resources.resw`, referenced with `x:Uid` in XAML or `Loc.Get` / `Loc.Format` in C#; don't hard-code UI text. Step labels and pause messages reach it from the API in English.

## Code style (from `.cursorrules`, Python)

- Mark large sections with banner comments:
  ```python
  # ------------
  # comment
  # ------------
  ```
- Avoid heavy inline comments inside functions. No type annotations on function parameters.
- Comments and `print` output in English.

Desktop C#: nullable reference types are on; build warnings should stay at zero. Page and service code changes UI-bound state only on the UI thread (`TaskState` and `BackendHost` post through the dispatcher), and pages unsubscribe in `OnNavigatedFrom` because they are cached. The media player must release files in `output/` before anything archives or replaces them.
