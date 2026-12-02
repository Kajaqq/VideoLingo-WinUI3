# VideoLingo Architecture (v3.2.0)

## 1. Overview & Architectural Principles

**VideoLingo** is an end-to-end automated video transcription, translation, bilingual subtitle typesetting, and AI voice-cloning/dubbing workbench built around Python 3.14 (3.12 on Intel Macs) and FFmpeg.

Its architecture follows five core principles:

1. **File-Backed, Resumable 12-Stage Pipeline**: Stages communicate via canonical intermediate artifacts under `output/` (defined in `core/utils/models.py`). Previously completed steps are skipped on retry using `@check_file_exists(...)` (`core/utils/decorator.py`), and finished stages are marked with `output/.subtitle_done` and `output/.dubbing_done`.
2. **Single-Process Shared Core**: Both the interactive Streamlit web UI (`st.py`) and the local single-user FastAPI REST server (`api.py`) drive the same `core/pipeline.py` step definitions, `core/task_runner.py` execution engine, `config.yaml` configuration, and `output/` workspace.
3. **Dual-Track Audio Processing**: Separates raw audio (`output/audio/raw.mp3`) from Demucs-isolated vocal (`output/audio/vocal.mp3`) and background (`output/audio/background.mp3`) stems. Raw audio preserves acoustic context for primary ASR, isolated vocals improve forced word alignment, cloud ASR, and voice-cloning reference slicing, and the background stem is remixed under synthesized speech in the final dub.
4. **Pluggable AI Backends**: Transcription (`core/asr_backend/`), OpenAI-compatible LLM calls (`core/utils/ask_gpt.py`), and speech synthesis (`core/tts_backend/`) are abstracted behind uniform dispatchers.
5. **Cooperative Execution & Human-in-the-Loop Checkpoints**: A single background `TaskRunner` thread supports pause/resume/cancel (`StopTask`) across long-running loops and optional review pauses after terminology extraction and translation.

---

## 2. High-Level System Architecture

```mermaid
flowchart TD
    subgraph Launchers["Launchers & Deployment"]
        L1["start.py / OneKeyStart.bat"]
        L2["Dockerfile / VideoLingo_colab.ipynb"]
        L3["pyproject.toml + uv.lock / env_check.py / runtime_libraries.py"]
    end

    subgraph Interfaces["User & Automation Interfaces"]
        UI["Streamlit Web UI (st.py + core/st_utils)"]
        API["Local FastAPI REST API (api.py)"]
    end

    subgraph Orchestration["Pipeline Orchestration"]
        PL["core/pipeline.py (SUBTITLE_STEPS, TRANSCRIBE_STEPS, DUBBING_STEPS)"]
        TR["core/task_runner.py (TaskRunner + StopTask)"]
    end

    subgraph Pipeline["12-Stage Processing Pipeline"]
        S1["Stages 1-2: Media Ingestion, Audio Prep & ASR / SRT Import"]
        S2["Stages 3-4: SpaCy & LLM Splitting, Terminology & Translation"]
        S3["Stages 5-7: Visual Splitting, SRT Alignment, Typesetting & Burn"]
        S4["Stages 8-12: Dub Tasks, Reference Slicing, TTS, Merge & Mux"]
    end

    subgraph Services["Pluggable Backends & Cross-Cutting Services"]
        ASR["ASR Backends (core/asr_backend)"]
        NLP["SpaCy & Width Utils (core/spacy_utils, subtitle_width.py)"]
        LLM["LLM Gateway (core/utils/ask_gpt.py)"]
        TTS["TTS Backends (core/tts_backend)"]
        TYPE["ASS Typesetter & Fonts (typeset.py, subtitle_style.py, subtitle_fonts.py)"]
        CFG["Config & i18n (config_utils.py, translations)"]
        FFMPEG["Managed FFmpeg & GPU Acceleration (runtime_libraries.py)"]
    end

    subgraph Storage["Persistent Workspace & Caches"]
        CONF["config.yaml & custom_terms.xlsx"]
        OUT["output/ (media, log/, audio/, ass/, gpt_log/)"]
        CACHE[".cache/asr/ (Content-Addressed ASR Cache)"]
        HIST["history/ (Archived Runs via onekeycleanup.py)"]
        FONTS["fonts/ (Bundled Static & On-Demand CJK Fonts)"]
    end

    L1 --> UI
    L1 --> API
    L2 --> UI
    L3 --> L1

    UI --> PL
    API --> PL
    UI --> TR
    API --> TR
    PL --> TR

    TR --> S1
    S1 --> S2
    S2 --> S3
    S3 --> S4

    S1 --> ASR
    S2 --> NLP
    S2 --> LLM
    S3 --> LLM
    S3 --> TYPE
    S4 --> TTS
    S1 --> FFMPEG
    S3 --> FFMPEG
    S4 --> FFMPEG

    UI <--> CFG
    API <--> CFG
    CFG <--> CONF
    TYPE --> FONTS
    ASR <--> CACHE
    LLM <--> OUT
    S1 <--> OUT
    S2 <--> OUT
    S3 <--> OUT
    S4 <--> OUT
    UI --> HIST
    API --> HIST
```

---

## 3. Repository Structure

| Path | Responsibility |
|---|---|
| `start.py`, `OneKeyStart.bat` | PEP 723 launcher that runs `uv sync` and then the UI (default), `api.py` (`--api`), a check (`--check`) or only the install (`--install`); Windows one-click UTF-8 launcher that installs uv |
| `st.py`, `.streamlit/config.toml` | Streamlit web application entrypoint and server/upload limits (`maxUploadSize = 4096`) |
| `api.py` | Single-user local FastAPI REST server replacing legacy Excel batch processing |
| `pyproject.toml`, `uv.lock`, `env_check.py`, `runtime_libraries.py` | Dependencies (API-only base; `local-asr`, `demucs`, `whisperx` extras; `cu128` / `cu126` / `cpu` PyTorch extras) and their lock; post-sync FFmpeg download, Linux CJK fonts and health checks; managed `static-ffmpeg` / Windows DLL configuration |
| `Dockerfile`, `VideoLingo_colab.ipynb` | CUDA container image (`local-asr`, `demucs`, `cu128` extras, `uv sync --locked`) with pre-fetched CJK fonts and Google Colab + `pyngrok` notebook |
| `config.yaml`, `custom_terms.xlsx` | Runtime settings (v3.2.0) and user-supplied domain terminology glossary |
| `core/` | Pipeline definitions (`pipeline.py`), `TaskRunner` (`task_runner.py`), prompts (`prompts.py`), translation orchestration (`translate_lines.py`), and stage modules `_1_ytdlp.py` through `_12_dub_to_vid.py` |
| `core/asr_backend/` | Audio preprocessing, `htdemucs` vocal separation, Silero VAD edge trimming, `.cache/asr/` caching, and Qwen3-ASR / WhisperX / MAI-Transcribe-2 / ElevenLabs backends |
| `core/spacy_utils/` | Language-aware SpaCy model loader (`xx` blank sentencizer fallback) and 4-pass rule-based sentence splitters |
| `core/st_utils/` | Streamlit UI sections (`download_video_section.py`, `sidebar_setting.py`, `tts_settings.py`, `imports_and_utils.py`) |
| `core/tts_backend/` | TTS dispatcher (`tts_main.py`), syllable-based duration estimator (`estimate_duration.py`), and 8 provider integrations |
| `core/utils/` | Path registry (`models.py`), `ask_gpt.py`, `config_utils.py`, `decorator.py`, `task_literals.py`, `onekeycleanup.py`, `delete_retry_dubbing.py`, and the subtitle typography/font subsystem |
| `fonts/`, `scripts/build_subtitle_fonts.py` | 19 bundled static Noto/Roboto/Pretendard fonts (~4.4 MB), license docs (`fonts/licenses/`), and reproducible `fonttools` builder/verifier |
| `translations/` | 7 UI locale JSON bundles (`en`, `zh-CN`, `zh-HK`, `ja`, `es`, `ru`, `fr`), locale resolver (`translations.py`), and translated READMEs |
| `docs/` | Engineering design docs (`docs/*.md`) and Nextra/Next.js multi-language documentation website |
| `tests/` | ~390+ offline unit, contract, and regression tests across 29 files (plus opt-in E2E `test_pipeline_integration.py`) |

---

## 4. Entrypoints, UI & Local REST API

### Launchers & Deployment
- **`start.py`**: Declares PEP 723 metadata (`requires-python = ">=3.12,<3.15"`, only `ruamel.yaml` to read `config.yaml`) so `uv run start.py` does not sync the project before it chooses the extras. Runs `uv sync --inexact --python 3.14` on `.venv` (or `UV_PROJECT_ENVIRONMENT`), or `--python 3.12` on Intel Macs, whose last NumPy 1.26 and PyTorch 2.2.2 builds have no newer wheels; an environment on another version is rebuilt. The base install is API-only. It adds `--extra local-asr` when `whisper.runtime` is `local` (also the default when the key is missing), `--local-asr` is passed or qwen-asr/mlx-audio is installed; `--extra demucs` when `demucs: true`, `--demucs` is passed or Demucs is installed; `--extra whisperx` (with `local-asr`) when requested or already installed. With any of them it adds one PyTorch extra: the `--torch` choice (`cu128`, `cu126` for Maxwell/Pascal GPUs, or `cpu`), else the build already installed, else `cu128`. The macOS 14 check for Apple Silicon only applies with `local-asr`. `--inexact` keeps runtime-downloaded spaCy models. Then runs `env_check.py --prepare` and launches Streamlit (default) or `api.py` (`--api`). `--check` runs `uv sync --check` plus `env_check.py --check` and installs nothing.
- **`OneKeyStart.bat`**: Windows launcher enabling UTF-8 (`chcp 65001`, `PYTHONUTF8=1`), installing `uv` when missing, then running `uv run start.py` with its output piped through `scripts/streamlit-log.ps1` to `logs/videolingo_<timestamp>.log` (`--check-only` runs `uv run start.py --check`).
- **`env_check.py`**: Runs in the synced environment. `--prepare` downloads the managed FFmpeg pair and installs Noto CJK fonts on Linux; `--check` / `--quick-check` report missing packages, mixed PyTorch builds, FFmpeg problems and, when WhisperX is selected, its audio path. qwen-asr/mlx-audio and PyTorch are required only when `whisper.runtime` is `local`; a missing Demucs is a warning only when `demucs` is on.
- **Docker & Colab**: `Dockerfile` builds on `nvidia/cuda:12.8.1-cudnn-runtime-ubuntu24.04`, installs `fonts-noto-cjk`, copies uv in and runs `uv sync --locked --inexact --no-group dev --extra local-asr --extra demucs --extra cu128` into `/opt/videolingo`, then `env_check.py --prepare`, and pre-fetches on-demand CJK subtitle fonts (`core.utils.subtitle_fonts`). `VideoLingo_colab.ipynb` installs uv, runs `uv sync` with the same three extras into `.venv` and exposes Streamlit through `pyngrok`.

### Streamlit Web UI (`st.py` & `core/st_utils/`)
- **Sequential Main Workspace (`st.py`)**:
  1. `download_video_section()` (`core/st_utils/download_video_section.py`): Handles YouTube URL downloads (`360`/`1080`/`best` + optional cookies), local media uploads (`write_input_manifest()`), standalone or attached `.srt` uploads (`input_subtitles_section()`), media preview, and workspace reset.
  2. `text_processing_section()`: Exposes subtitle line-length controls (`max_split_length`, `subtitle.max_length`, `subtitle.target_multiplier` reset), triggers `"subtitles"` or `"transcribe"` runs via `st.session_state["_text_runner"]`, previews `output/output_sub.mp4` (an MKV is only named, browsers do not play it), offers an in-memory `.srt` ZIP download (`download_subtitle_zip_button()`), and archives runs (`cleanup()`).
  3. `audio_processing_section()`: Shown once subtitles are done for non-audio-only inputs; triggers `"dubbing"` via `st.session_state["_audio_runner"]`, surfaces `truncated_dubbing_lines()` warnings, previews `output/output_dub.mp4`, and offers targeted dubbing reset (`delete_dubbing_files()`).
- **Live Task Control**: `_task_control_panel(runner_key)` uses `@st.fragment(run_every=1)` to poll `TaskRunner`, render step progress and pause prompts, provide Pause / Resume / Stop controls, and trigger `st.rerun(scope="app")` on completion or acknowledgment.
- **Configuration Sidebar (`sidebar_setting.py` & `tts_settings.py`)**: A 420px sidebar with three expanders (*LLM Configuration*, *Subtitles Settings*, *Dubbing Settings*) reading/writing `config.yaml` directly via `config_utils.py`. `tts_settings.py` groups TTS methods by provider (`PROVIDERS`) and shares provider API keys via `KEY_PATHS`.

### Local FastAPI REST API (`api.py`)
Single-user HTTP API (default `http://127.0.0.1:8000`) sharing `config.yaml`, `output/`, a singleton `TaskRunner`, and a module-level `operation_lock` (`threading.Lock`) with strict `ConfigDict(extra="forbid")` schemas:

| Method & Path | Purpose | Key Behavior & Guards |
|---|---|---|
| `POST /input` | Ingest URL, local media, or `.srt` | `202` accepted; supports `existing="reject"\|"archive"\|"replace"` (`409` if busy or `output/` non-empty on `reject`; `422` on invalid URL/path/SRT) |
| `POST /run` | Start pipeline stage | `202` accepted; runs `stage="transcribe"\|"subtitles"\|"dubbing"\|"all"`, persists `target_language` / `source_language` to `config.yaml`; `409` if busy/missing prerequisites; `422` if dubbing audio-only |
| `GET /status` | Poll runner & workspace | `200`; returns `{state, active, step, step_index, total_steps, progress, error, pause_message, files}` |
| `POST /resume` | Resume paused checkpoint | `200`; resumes terminology/translation review pause (`409` if not paused) |
| `POST /stop` | Request cooperative stop | `200`; calls `runner.stop()` (caller polls `/status` until `active=false`) |
| `GET /files/{name}` | Download top-level `output/` file | `200` `FileResponse`; blocks dotfiles and path traversal (`404`) |
| `POST /archive` | Archive `output/` to `history/` | `202` accepted; runs `cleanup()` in background (`409` if busy or `output/` empty) |

---

## 5. Orchestration, Concurrency & Reliability

- **Lazy Package Initialization (`core/__init__.py`, `core/utils/__init__.py`)**: `core/__init__.py` configures FFmpeg (`required=False`) and uses PEP 562 `__getattr__` to defer importing stage modules `_1_ytdlp`..`_12_dub_to_vid`. `core/utils/__init__.py` similarly wraps heavy utility imports so `env_check.py` and partial environments can load `core.utils` before every dependency is installed.
- **Pipeline Planning (`core/pipeline.py`)**: Defines `SUBTITLE_STEPS` (5 step groups), `TRANSCRIBE_STEPS` (ingestion/ASR/splitting + source SRT), and `DUBBING_STEPS` (5 step groups) as `(translation_key, [dotted_callable, ...])` tuples resolved dynamically in `_execute()`. `get_steps(stage, dubbing)` clears `output/.subtitle_done` (`_TEXT_DONE_MARKER`) or `output/.dubbing_done` (`_AUDIO_DONE_MARKER`) before starting and touches them on clean completion. `check_tts_method()` validates `tts_method` against `core.st_utils.tts_settings.PROVIDERS`.
- **Interactive Checkpoints**: `pipeline.review_terminology()` (when `pause_before_translate` is enabled and `_4_2_TRANSLATION` is absent) and `pipeline.review_translation()` (when `pause_after_translate` is enabled and `_5_SPLIT_SUB` is absent) pause `TaskRunner` for user edits to `terminology.json` or `translation_results.xlsx`, validating edits (`terminology_error()`, `translation_error()`) upon resume and re-pausing on invalid edits.
- **Cooperative Task Execution (`core/task_runner.py`)**: `TaskRunner` executes steps sequentially in a single daemon thread, tracking `idle | running | paused | stopping | stopped | completed | error`. `TaskRunner.check_cancel()` blocks while paused and raises `StopTask` when stopping; it is invoked between steps, between sub-calls, and inside long loops. `@except_handler` (`core/utils/decorator.py`) always re-raises `StopTask` immediately without retrying.
- **Idempotency, Caching & Recovery**:
  - `@check_file_exists(file_path)` skips stages whose canonical output file already exists.
  - `.cache/asr/<sha256>/` (`transcription_cache.py`, schema v4) caches per-segment and complete ASR transcripts keyed by media MD5 + ASR config + installed ASR package versions.
  - `output/gpt_log/<log_title>.json` caches LLM responses by `(prompt, resp_type)`.
  - `onekeycleanup.py` (`cleanup()`) moves finished `output/` runs into `history/<sanitized_video_name>/`; `delete_retry_dubbing.py` (`delete_dubbing_files()`) clears dubbing outputs (`dub_src.srt`, `output_dub.mp4`, `output/audio/segs/`) for quick TTS retries.

---

## 6. End-to-End Processing Pipeline (Stages 1–12)

```mermaid
flowchart TD
    IN["Stage 1: Media Ingestion (_1_ytdlp.py)"] --> MAN["output/input_manifest.json + Media"]
    MAN -->|"User SRT provided"| IMP["Stage 2a: SRT Import (_2_import_subtitles.py)"]
    MAN -->|"Audio/Video ASR"| ASR["Stage 2b: Audio Prep, Demucs & ASR (_2_asr.py)"]

    ASR --> NLP["Stage 3.1: SpaCy 4-Pass Split (_3_1_split_nlp.py)"]
    NLP --> MEAN["Stage 3.2: LLM Semantic Split (_3_2_split_meaning.py)"]

    IMP -.->|"Populates chunks & split files directly"| SUM["Stage 4.1: Summary & Terms (_4_1_summarize.py)"]
    MEAN -->|"Full subtitle/dubbing"| SUM
    MEAN -->|"Transcribe-only mode"| SRT_ONLY["Stage 6: Source SRT Only (gen_source_subtitles)"]

    SUM -->|"Optional pause_before_translate"| TRN["Stage 4.2: Contextual Translation (_4_2_translate.py)"]
    TRN -->|"Optional pause_after_translate"| SPL["Stage 5: Visual Width Split & Align (_5_split_sub.py)"]
    SPL --> SRT["Stage 6: Exact Word Alignment & SRTs (_6_gen_sub.py)"]
    SRT --> BURN["Stage 7: ASS Typeset & FFmpeg Burn (_7_sub_into_vid.py)"]

    BURN -->|"Video + Subtitles complete"| TSK["Stage 8.1: Audio Task Prep (_8_1_audio_task.py)"]
    TSK --> CHK["Stage 8.2: Dub Chunk Merging (_8_2_dub_chunks.py)"]
    CHK --> REF["Stage 9: Reference Audio Slicing (_9_refer_audio.py)"]
    REF --> GEN["Stage 10: Parallel TTS & Speed Fit (_10_gen_audio.py)"]
    GEN --> MRG["Stage 11: Timeline Merge (_11_merge_audio.py)"]
    MRG --> MUX["Stage 12: Loudness Norm, Amix & Mux (_12_dub_to_vid.py)"]
```

### Stages 1–2: Media Ingestion, Audio Prep & ASR / Subtitle Import
- **Stage 1 (`core/_1_ytdlp.py`)**: Downloads remote media via `yt-dlp` (with native `youtube.proxy` and `youtube.cookies_path`) or indexes local uploads, writing `output/input_manifest.json` (`type`: `"video"`, `"audio"`, or `"subtitle"`).
- **Stage 2a (`core/_2_import_subtitles.py`)**: Optional bypass when a user supplies `.srt` subtitles (`add_input_subtitles()`, `import_subtitles()`). Requires explicit `whisper.language`, prepares audio if video exists, distributes cue durations proportionally by alphanumeric character count into `cleaned_chunks.xlsx`, and writes `split_by_nlp.txt` and `split_by_meaning.txt` so Stages 2b, 3.1, and 3.2 are skipped automatically.
- **Stage 2b (`core/_2_asr.py`, `core/asr_backend/`)**:
  - `audio_preprocess.py` extracts mono `output/audio/raw.mp3` (default `32000` Hz, `128k`, `-af aresample=async=1:first_pts=0`), splits long files (~30 min, or 2 min for MAI OpenRouter) at detected silences, and normalizes volume to `-20.0` dBFS (`-1.0` dBFS headroom).
  - `demucs_vl.py` runs `htdemucs` in streaming `300s` chunks (`5s` context) when `demucs=True`, atomically writing `output/audio/vocal.mp3` (normalized in place) and `output/audio/background.mp3`.
  - `speech_edges.py` uses Silero VAD (`threshold=0.35`, `SPEECH_PADDING_SECONDS=1.0`) to trim only outer non-speech edges of ASR windows while preserving internal pauses.
  - `transcription_cache.py` checks/populates `.cache/asr/<sha256>/<part|complete>.json`. Final word-level output (`text`, `start`, `end`, `speaker_id`) is written to `output/log/cleaned_chunks.xlsx`.

| ASR Backend (`whisper.runtime`) | Module | Execution & Key Features |
|---|---|---|
| **Qwen3-ASR (default local)** | `qwen_asr_local.py` | Dual-track: transcribes `raw.mp3` and aligns words on `vocal.mp3` via `Qwen3-ForcedAligner-0.6B`; supports `mlx` (Apple Silicon 8-bit), `transformers` (`qwen-asr`), and `audiocpp` HTTP; auto language voting, degeneration/script-mismatch retries, NFKD punctuation restoration |
| **WhisperX (optional local)** | `whisperX_local.py` | Dual-track: Faster-Whisper on `raw.mp3` + WhisperX alignment on `vocal.mp3`; configures Windows FFmpeg DLLs and patches `torch.load` (`weights_only=False`) |
| **MAI-Transcribe-2 (`mai`)** | `mai_asr.py` | Microsoft MAI-Transcribe-2 via `azure` Fast Transcription (`2025-10-15`, auto region detection) or `openrouter` (`microsoft/mai-transcribe-2`) on `vocal.mp3` slices with HTTP retry |
| **ElevenLabs (`elevenlabs`)** | `elevenlabs_asr.py` | Uploads `vocal.mp3` slices to `scribe_v1` with `diarize=True` and word timestamps; groups segments on `>1s` gaps or speaker changes |

### Stages 3–4: Text Segmentation & Contextual LLM Translation
- **Stage 3.1 (`core/_3_1_split_nlp.py`, `core/spacy_utils/`)**: `load_nlp_model.py` loads language-specific SpaCy models (falling back to `spacy.blank("xx")` + `sentencizer` when unavailable). Four sequential passes refine `cleaned_chunks.xlsx` into `output/log/split_by_nlp.txt`, deleting intermediate files after each pass:
  1. `split_by_mark.py` (punctuation sentence segmentation under 40 KB SudachiPy-safe batches)
  2. `split_by_comma.py` (splits commas separating valid subject+verb clauses with `>3` words per side)
  3. `split_by_connector.py` (splits before language-specific connectors with `>=5` words per side)
  4. `split_long_by_root.py` (dynamic programming split on syntactic roots/verbs/clauses for sentences `>60` tokens)
- **Stage 3.2 (`core/_3_2_split_meaning.py`)**: Runs up to 3 parallel LLM passes splitting sentences exceeding `max_split_length` tokens, mapping `[br]` cuts back onto exact ASR text via `SequenceMatcher` (with `mechanical_split()` fallback) → `output/log/split_by_meaning.txt`.
- **Stage 4.1 (`core/_4_1_summarize.py`)**: Summarizes transcript (`summary_length` chars) and extracts up to 15 domain terms, merging with `custom_terms.xlsx` → `output/log/terminology.json`.
- **Stage 4.2 (`core/_4_2_translate.py`, `core/translate_lines.py`, `core/prompts.py`)**: Groups lines into chunks (`<=600` chars / `<=10` lines) with 3 preceding + 2 following context lines, theme, and matched terminology (`search_things_to_note_in_prompt()`). Translates concurrently in two steps—**Faithfulness** (literal `"direct"`) followed by optional **Expressiveness** (`"reflect"` + fluent `"free"` when `reflect_translate=True`)—aligns preliminary timestamps, and trims over-long lines (`> min_trim_duration`) via `check_len_then_trim()` → `output/log/translation_results.xlsx`.

### Stages 5–7: Subtitle Splitting, SRT Alignment, Typesetting & Burning
- **Stage 5 (`core/_5_split_sub.py`, `core/utils/subtitle_width.py`)**: Measures visual line widths in `1/80`-landscape-row units across CJK/non-CJK font metrics (`TRANSLATION_ROWS = 1.65`), runs up to 3 parallel LLM split-and-align passes, and writes display pairs (`translation_results_for_subtitles.xlsx`) plus dubbing-oriented remerged pairs (`translation_results_remerged.xlsx`). Bypassed verbatim when user SRT was imported.
- **Stage 6 (`core/_6_gen_sub.py`)**: Sequentially matches `Source` lines back to word timestamps in `cleaned_chunks.xlsx`, closes `<1.0s` inter-cue gaps, cleans punctuation (`autocorrect_py`), and generates `output/{src.srt, trans.srt, src_trans.srt, trans_src.srt}` plus `output/audio/{src_subs_for_audio.srt, trans_subs_for_audio.srt}` (or `output/src.srt` only in transcribe-only mode).
- **Stage 7 (`core/_7_sub_into_vid.py`, `soft_subtitles.py`, `subtitle_style.py`, `typeset.py`, `subtitle_fonts.py`)**: Skipped for audio/subtitle-only inputs; writes a 1-frame black placeholder if `burn_subtitles=False` (the "make a subtitle video" switch). `subtitle.video_output` (`subtitle_style.get_video_output()`) then picks how the subtitles go in:
  - **`mp4` (default) / `mkv`, soft subtitles (`core/utils/soft_subtitles.py`)**: muxes the SRT files as subtitle tracks (`mov_text` in MP4, SRT in MKV) into `output/output_sub.mp4` or `output/output_sub.mkv`, copying the video and audio streams. Bilingual mode puts `src_trans.srt` first as the default track, then the translation and the source. If MP4 can not hold the audio stream it is converted to AAC; if it can not hold the video stream an MKV is written instead. Whichever of the two files this run does not write is deleted.
  - **`burn`**: builds fallback FFmpeg filter candidates (`subtitle_style.get_subtitle_filter_candidates`) and encodes `output/output_sub.mp4` (with optional `h264_nvenc`):
  1. **Primary (Built-in HarfBuzz ASS Typesetter — `typeset.py`)**: Used when no custom `font_name` is set. Classifies scripts (including Simplified/Traditional Chinese, Cantonese, Japanese, Korean, RTL, Indic, SE Asian), fetches/instantiates missing CJK static Book fonts (`subtitle_fonts.py`, SHA-256 verified), shapes text via `uharfbuzz`, runs Knuth-Plass-style DP + BudouX phrase breaking, reserves vertical slots to prevent secondary/main overlap, and emits separate `simple`/`complex` ASS scripts under `output/ass/`.
  2. **Fallback (Plain `subtitles` filter)**: Pre-wraps unspaced scripts (`subtitle_width.wrap_srt()`) with DP + optional BudouX and renders using `force_style`.

### Stages 8–12: Dubbing, TTS Synthesis & Final Muxing
- **Stage 8.1 (`core/_8_1_audio_task.py`, `core/tts_backend/estimate_duration.py`)**: Parses `output/audio/{src,trans}_subs_for_audio.srt`, merges or extends cues shorter than `min_subtitle_duration` (`2.5s`), estimates speaking time via `AdvancedSyllableEstimator` (supporting `en`, `zh`, `ja`, `fr`, `es`, `ko`), and writes `output/audio/tts_tasks.xlsx`.
- **Stage 8.2 (`core/_8_2_dub_chunks.py`)**: Calculates inter-row `gap`, `tolerance` (`1.5s`), `if_too_fast` flags against `speed_factor.accept` (`1.2`), groups up to 5 consecutive rows (`cut_off`) so slack absorbs faster lines, and aligns display lines from `output/trans.srt` and `output/src.srt` (`lines`, `src_lines`).
- **Stage 9 (`core/_9_refer_audio.py`)**: Runs `demucs_audio()` if `demucs` is installed (falling back to `raw.mp3`), and slices per-row `[start_time, end_time]` clips to `output/audio/refers/{number}.wav`.
- **Stage 10 (`core/_10_gen_audio.py`, `core/tts_backend/`)**: Dispatches TTS calls through `tts_main.py` (100ms silence for `<=1`-char inputs, 3 attempts, LLM text rewrite on final attempt, 0s duration guard + silence fallback). Runs 5 warm-up rows sequentially, then parallel `ThreadPoolExecutor` (`max_workers=1` for local `gpt_sovits`), applies 4-tier speed/gap alignment via FFmpeg `atempo` (`speed_factor.min..max`), and trims overflows with 50ms fade-out while recording truncations in `output/log/dub_truncated.json`.

| TTS Method (`tts_method`) | Module | Provider / Cloning Mechanism |
|---|---|---|
| `edge_tts` | `edge_tts.py` | Microsoft Edge TTS CLI subprocess |
| `openai_tts` | `openai_tts.py` | OpenAI-compatible `/audio/speech` HTTP endpoint |
| `fish_audio` | `fish_audio_tts.py` | Fish Audio msgpack API (`preset` voice ID or `clone` 15–30s stitched reference) |
| `sf_fish_tts` | `sf_fishtts.py` | SiliconFlow `fish-speech-1.4` (`preset`, cached `custom` upload, or per-line `dynamic` ref) |
| `sf_cosyvoice2` | `sf_cosyvoice2.py` | SiliconFlow `CosyVoice2-0.5B` streaming with <=15s 24 kHz reference slicing |
| `gpt_sovits` | `gpt_sovits_tts.py` | Local GPT-SoVITS v2 HTTP service (`127.0.0.1:9880`, auto-launched on Windows; `zh`/`en`) |
| `f5tts` | `_302_f5tts.py` | 302.ai hosted F5-TTS with uploaded normalized 8–14.5s reference clip |
| `custom_tts` | `custom_tts.py` | User-extensible custom provider stub |

- **Stage 11 (`core/_11_merge_audio.py`)**: Emits `output/dub.srt` and `output/dub_src.srt`, re-encodes `output/audio/segs/*.wav` to 16 kHz mono 64k MP3, and stitches them with `AudioSegment.silent` gaps into `output/dub.mp3`.
- **Stage 12 (`core/_12_dub_to_vid.py`)**: Applies two-pass gated loudness normalization (`loudnorm` measurement + peak-limited constant `volume` gain → `output/normalized_dub.wav`), mixes `output/audio/background.mp3` via FFmpeg `amix` if present (AAC 192k), adds the dubbed subtitles (soft `mov_text` tracks with the video copied when `subtitle.video_output` is `mp4` or `mkv`; burned with the Stage 7 typesetter/fallback chain when it is `burn`), and writes `output/output_dub.mp4` (skipped for audio-only inputs).

---

## 7. Cross-Cutting Subsystems

- **LLM Gateway (`core/utils/ask_gpt.py`)**: Wraps `openai.OpenAI` (`timeout=300`), auto-detects local endpoints (`localhost`, `host.docker.internal`, `.local`, private IPs using `"not-needed"` key), normalizes Volcengine `ark` / `/v1` base URLs, strips `<think>` tags and repairs JSON via `json_repair`, enforces custom `valid_def` validators, logs errors to `output/gpt_log/error.json`, caches responses in `output/gpt_log/<log_title>.json`, and retries 5 times with exponential backoff.
- **Configuration & Internationalization (`config.yaml`, `core/utils/config_utils.py`, `translations/`)**:
  - `config_utils.py` guards `config.yaml` with a module-level `threading.Lock()` using comment-preserving `ruamel.yaml`. Updating `whisper.language` to a non-`"auto"` value atomically updates `whisper.detected_language`. Script-aware `join_words()` / `get_joiner()` handle unspaced languages (`zh`, `yue`, `ja`, `th`, `lo`, `km`, `my`, `bo`) and code-switched Latin tokens.
  - `translations/translations.py` supports 7 UI locales (`en`, `zh-CN`, `zh-HK`, `ja`, `es`, `ru`, `fr`) resolved in order: `st.session_state` → `?lang=` query param → `Accept-Language` header → `config.yaml` → `"en"`.
- **Workspace Data Contracts (`core/utils/models.py`, `core/utils/task_literals.py`)**:
  - Key `output/` paths: `output/input_manifest.json`, `output/log/{cleaned_chunks.xlsx, split_by_nlp.txt, split_by_meaning.txt, terminology.json, translation_results.xlsx, translation_results_for_subtitles.xlsx, translation_results_remerged.xlsx, dub_truncated.json}`, `output/audio/{raw.mp3, vocal.mp3, background.mp3, tts_tasks.xlsx, refers/, segs/, tmp/, src_subs_for_audio.srt, trans_subs_for_audio.srt}`, `output/ass/`, `output/gpt_log/`, and final deliverables `output/{src.srt, trans.srt, src_trans.srt, trans_src.srt, output_sub.mp4 or output_sub.mkv, dub.mp3, dub.srt, dub_src.srt, normalized_dub.wav, output_dub.mp4}`.
  - `parse_task_literal()` safely deserializes spreadsheet cell literals containing NumPy 2 `np.float32(...)` / `np.float64(...)` representations via a constrained `ast.NodeTransformer`.
- **Environment, Runtime & Testing**:
  - `pyproject.toml` + `uv.lock` declare and lock the environment for Python 3.12 to 3.14 (`.python-version` picks 3.14; `audioop-lts` restores the `audioop` module pydub needs, which 3.13 removed; PyTorch is 2.9.1 on every Python version, the first line with 3.14 wheels, except 2.2.2 on Intel Macs; a uv `override-dependencies` entry scoped to WhisperX 3.8.6 moves only its own `torch~=2.8.0` pins to 2.9): Apple Silicon (`mlx-audio`, `transformers>=5.14`) vs Windows/Linux (`qwen-asr`, PyTorch 2.9.1 from the `cu128`, `cu126` or `cpu` extra), all in the optional `local-asr` extra; optional `demucs` and `whisperx` extras. `start.py` syncs it; `env_check.py` validates FFmpeg filters/encoders + Windows DLLs via `runtime_libraries.py`.
  - `tests/` contains ~390+ fast offline `pytest`/`unittest` tests across 29 files covering typography/libass rendering, ASR & audio loudness/timelines, API endpoints, TTS backends, core utilities, dependencies, and an opt-in end-to-end suite (`test_pipeline_integration.py`), alongside engineering design notes and a Nextra documentation site in `docs/`.
