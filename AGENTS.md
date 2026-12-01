# AGENTS.md

VideoLingo: video → ASR → LLM translation → bilingual subtitles → TTS dubbing. Python **3.12 only**, FFmpeg, `uv`.

For how the system works (stages, backends, data contracts, API endpoints), read `Architecture.md` before changing pipeline, ASR, TTS or typesetting code. Topic-specific design notes live in `docs/*.md` (audio timeline, loudness, FFmpeg runtime, API, downloads). This file only lists commands and the rules that are easy to break.

## Commands

```bash
uv run start.py            # set up env if needed, launch Streamlit UI (port 8501)
uv run start.py --api      # local FastAPI server (http://127.0.0.1:8000/docs)
uv run start.py --check    # environment health check
python -m pytest -q                                # offline test suite (needs app deps + FFmpeg)
python -m pytest -q tests/test_api.py -k status    # single file / single test
```

- No linter or formatter is configured.
- `tests/test_pipeline_integration.py` is a real end-to-end run that spends API credits. It is skipped unless `VIDEOLINGO_TEST_AUDIO` and `VIDEOLINGO_TEST_API_KEY` are set. Don't run it unless asked.
- Tests must stay offline (mock network/LLM/TTS, write media into pytest temp dirs) and pass on Windows too.

## Rules that are easy to break

- **UI and API share one core.** `st.py` and `api.py` both run `core/pipeline.py` through `core/task_runner.py`. A pipeline change must work for both.
- **Step functions are referenced by string.** `SUBTITLE_STEPS` / `TRANSCRIBE_STEPS` / `DUBBING_STEPS` in `core/pipeline.py` name functions as `"module.function"`. Renaming or moving a stage function means updating those strings.
- **Stale outputs skip stages.** `@check_file_exists` skips a stage when its output file exists. When testing a changed stage, delete its output under `output/` first.
- **Use the path constants.** All `output/` paths come from `core/utils/models.py`; don't hard-code them.
- **Never swallow `StopTask`.** Long loops should call `TaskRunner.check_cancel()`. Broad `except Exception` blocks must let `StopTask` through (as `@except_handler` does), or Stop/Pause stops working.
- **LLM answers are cached.** `core/utils/ask_gpt.py` caches by prompt in `output/gpt_log/`. An unchanged prompt replays the old answer, so clear `output/gpt_log/` when testing LLM-side changes. Prompts live in `core/prompts.py`.
- **Config goes through `core/utils/config_utils.py`** (`load_key`, `load_key_or`, `update_key`). It holds a lock and preserves comments in `config.yaml`. Don't write the YAML directly.
- **Keep package `__init__` imports lazy.** `core/__init__.py` and `core/utils/__init__.py` defer heavy imports so the installer can import them before dependencies exist.
- **New TTS method** needs a module in `core/tts_backend/`, a branch in `tts_main.py`, and an entry in `PROVIDERS` in `core/st_utils/tts_settings.py`.
- **Spreadsheet cells** in intermediate `.xlsx` files are parsed with `parse_task_literal()` (`core/utils/task_literals.py`), never `eval`.
- **Joining words** uses `join_words()` / `get_joiner()` from `config_utils.py`, because zh, yue, ja, th, lo, km, my and bo have no spaces.
- **Never commit real API keys in `config.yaml`.**

## UI translations

UI strings are keys passed to `translate()` (`translations/translations.py`), including pipeline step labels and pause messages. Every key must exist in all 7 files in `translations/*.json` (`en`, `zh-CN`, `zh-HK`, `ja`, `es`, `ru`, `fr`). Brand and provider names are not translated. `tests/test_ui_translations.py` enforces this.

## Code style (from `.cursorrules`)

- Mark large sections with banner comments:
  ```python
  # ------------
  # comment
  # ------------
  ```
- Avoid heavy inline comments inside functions. No type annotations on function parameters.
- Comments and `print` output in English.
