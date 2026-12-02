# WhisperX (optional)

VideoLingo's default local speech recognition is **Qwen3-ASR + Qwen3-ForcedAligner**; see the [Start guide](start.en-US.md#asr-runtime). WhisperX is still a local backend (`whisper.backend: whisperx`), including the forced Belle model for Chinese. It is not installed by default; it is the optional `whisperx` extra in `pyproject.toml`.

Consider WhisperX when you want to compare against Qwen, want the punctuation-enhanced Belle Whisper model for Chinese, or already rely on a WhisperX-based workflow.

## Support

| Platform | Supported? | Notes |
|:---------|:-----------|:------|
| Windows / Linux | Yes | Installed into the VideoLingo environment by `--whisperx`. Windows CPU recognition, pyannote VAD and alignment were verified without system FFmpeg or working TorchCodec; Linux inference has not been run |
| macOS | **No** | On Apple Silicon the default MLX backend needs `huggingface-hub>=1`, while WhisperX 3.8.6 needs `huggingface-hub<1`. Intel Macs stay on PyTorch 2.2.2, older than WhisperX needs. The extra installs nothing on macOS |

## Install

From the VideoLingo folder:

```bash
uv run start.py --whisperx
```

This adds `whisperx>=3.8.6,<3.9`, `ctranslate2>=4.5,<5`, `pyannote-audio>=4.0.4,<5` and `torchcodec>=0.9,<0.10` from `uv.lock`, together with the `local-asr` extra and PyTorch. WhisperX 3.8 needs Transformers 4 and pins Torch/torchaudio 2.8, which has no Python 3.14 wheels; a uv override in `pyproject.toml`, scoped to WhisperX 3.8.6, moves only WhisperX's own pins to Torch 2.9.1, the version VideoLingo uses everywhere. Transcription, alignment, Silero VAD and Demucs output were bit-identical between Torch 2.8.0 and 2.9.1 on CPU, on Python 3.13 and 3.14 (GPU not compared). The versions match the local ASR environment, so the PyTorch build (cu128 or `--torch cpu`) does not change. Later starts keep WhisperX installed. To remove it, run `uv sync --extra local-asr --extra cu128` (or `--extra cpu` for a CPU-only environment). That exact sync also removes downloaded spaCy models; they are downloaded again when needed.

If WhisperX is already installed in a separate environment on this computer, the packages still have to be installed here, because VideoLingo imports WhisperX in its own process. The models do not: set `HF_HOME` to the cache folder of that installation, and `large-v3`, the Belle model and the Hugging Face aligners (for example Chinese and Japanese) are reused instead of downloaded again. The English, French, German, Spanish and Italian aligners come from torchaudio and are stored under `TORCH_HOME` (default `~/.cache/torch`). To pre-place a complete local copy under `model_dir` instead, use `_model_cache/large-v3` (the model name), or `_model_cache/Belle-whisper-large-v3-zh-punct-fasterwhisper` when the recognition language is `zh`. See [Where files are stored](start.en-US.md#storage).

After enabling the local WhisperX backend below, run `uv run start.py --check`. It checks the environment VideoLingo uses and exercises FFmpeg decoding and pyannote's in-memory audio path; it does not require TorchCodec's file decoder.

## Enable

In the sidebar choose "ASR Runtime: Local" → "Local ASR Backend: WhisperX (optional install)", or set in `config.yaml`:

```yaml
whisper:
  runtime: 'local'
  backend: 'whisperx'
  model: 'large-v3'   # WhisperX only. large-v3-turbo is rewritten to large-v3
  language: 'en'
```

- `whisper.model` accepts `large-v3`. A name containing `turbo` (including `large-v3-turbo`) is rewritten to `large-v3` before loading, because turbo loops on repeated words in this pipeline. The cache key uses `large-v3` as well.
- With recognition language `zh`, the WhisperX path forces `Huan69/Belle-whisper-large-v3-zh-punct-fasterwhisper` and ignores `whisper.model`.
- If Chinese is detected while the recognition language is not `zh`, the WhisperX path stops and asks you to select Chinese explicitly.
- The transcription cache key includes the backend, so WhisperX and Qwen results are never reused for each other.

<a id="cuda-runtime"></a>
## GPU runtime (CUDA 12 cuBLAS / cuDNN 9)

The default Qwen path only needs the CUDA runtime bundled with PyTorch. WhisperX uses CTranslate2 (faster-whisper), whose GPU execution also needs **CUDA 12 cuBLAS and cuDNN 9** accessible to the process. See [faster-whisper's GPU requirements](https://github.com/SYSTRAN/faster-whisper#gpu) and [CTranslate2 4.5's cuDNN 9 transition](https://github.com/OpenNMT/CTranslate2/releases/tag/v4.5.0).

- If the libraries are missing on Windows, obtain CUDA 12 libraries from NVIDIA's [CUDA 12.8 Update 1 archive](https://developer.nvidia.com/cuda-12-8-1-download-archive) and cuDNN 9 **for CUDA 12** from [NVIDIA](https://developer.nvidia.com/cudnn-downloads). Add the actual DLL directories to PATH and reopen the terminal. Do not invent a cuDNN directory by substituting the PyTorch build tag into an example path.
- On Linux, follow faster-whisper's linked instructions for exposing the installed cuBLAS/cuDNN libraries through `LD_LIBRARY_PATH` before starting Python. The Docker image is based on `cudnn-runtime` and includes these libraries.

<a id="ffmpeg-runtime"></a>
## FFmpeg: no manual installation

WhisperX in VideoLingo reuses the FFmpeg CLI that `start.py` downloads automatically. It decodes files with `whisperx.audio.load_audio`, then passes NumPy audio to transcription/alignment. WhisperX passes an in-memory `waveform` and `sample_rate` to pyannote, which officially supports this even when TorchCodec cannot load. No extra shared FFmpeg build or PATH configuration is required for this pipeline.

This was verified on Windows with WhisperX 3.8.6, pyannote-audio 4.0.7 and TorchCodec 0.7.0: system PATH cleared, managed FFmpeg 8.0.1 enabled, and TorchCodec import confirmed to fail. The actual VideoLingo backend completed a 15.05-second English sample with tiny.en on CPU, pyannote VAD and word alignment (35 words). Large/Belle models and Linux/macOS inference were not exercised in this experiment.

TorchCodec remains installed to satisfy pyannote's Python package dependencies. Its shared-library decoder is only needed if custom code asks TorchCodec or pyannote to read filenames directly. That separate usage requires compatible shared libraries (TorchCodec 0.7 supports FFmpeg 4–7); the managed static executable does not provide them. On Windows, the optional `VIDEOLINGO_FFMPEG_DLL_DIR` override remains available for such custom usage. See [pyannote's audio input implementation](https://github.com/pyannote/pyannote-audio/blob/4.0.4/src/pyannote/audio/core/io.py).

## macOS: use a separate environment

The `whisperx` extra installs nothing on macOS. On Apple Silicon the default dependencies install mlx-audio (Transformers 5, `huggingface-hub>=1`), while WhisperX 3.8.6 requires `huggingface-hub<1`, so they cannot share one environment. To use WhisperX on a Mac, create a separate virtual environment for it. This repository does not ship a setup for that environment, and the combination has not been verified.

<a id="common-errors"></a>
## Common errors

1. **`local_files_only=True`**: The selected local Whisper model or cache is incomplete. Check the model directory for `config.json`, `model.bin` and `tokenizer.json`. An offline lookup cannot download missing weights; a ping alone does not establish model availability.
2. **`cublas64_12.dll not found`**: The process cannot locate CUDA 12 cuBLAS. Check the selected environment, its Torch CUDA build and library search paths using the [GPU runtime](#cuda-runtime) section. A newer driver alone does not supply this DLL.
3. **Whisper model loading segfaults silently**: ctranslate2 version mismatches cuDNN version. Ensure `ctranslate2>=4.5.0` (supports cuDNN 9, which PyTorch 2.6+ ships with).
4. **`RuntimeError: Weights only load failed`**: PyTorch ≥2.6 changed `torch.load` default behavior. Already fixed via monkey-patch in `whisperX_local.py`. If you see this, your code is not up to date.
5. **WhisperX transcription hangs in Streamlit (CPU/GPU idle)**: `librosa.load()` deadlocks in Streamlit's non-main thread. Already fixed by replacing it with `whisperx.audio.load_audio()` (ffmpeg subprocess). If you see this, your code is not up to date.
6. **TorchCodec could not load warning**: This alone does not prevent VideoLingo's WhisperX pipeline from working, because it passes decoded waveforms to pyannote. Run `uv run start.py --check` to verify that audio path. Custom code passing filenames to pyannote needs the separate shared-library decoder described [above](#ffmpeg-runtime).
7. **`WhisperX is not installed`**: `whisper.backend` is `whisperx` but the package is not installed. Recognition stops before preparing audio. Run `uv run start.py --whisperx`, or set `whisper.backend` back to `qwen`.
