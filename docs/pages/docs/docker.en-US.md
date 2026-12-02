# Docker installation

## Requirements

Use a Linux NVIDIA GPU host with Docker, a compatible driver and the
[NVIDIA Container Toolkit](https://docs.nvidia.com/datacenter/cloud-native/container-toolkit/latest/install-guide.html).
The host does not need the CUDA Toolkit installed separately for this image.
The driver must support the selected image runtime and the GPU itself.

## Build the checked-out source

Run in a clean public checkout before adding credentials to `config.yaml`.
The Dockerfile copies this checkout, including its configuration, rather than
cloning another revision from GitHub. `.dockerignore` excludes local caches,
outputs and private notes, but does not sanitize a modified configuration file.

```bash
docker build -t videolingo .
```

The image is `nvidia/cuda:12.8.1-cudnn-runtime-ubuntu24.04`. uv installs Python 3.14
into it and runs `uv sync --locked` with the `local-asr`, `demucs` and `cu128` extras against
`uv.lock`, so the image gets exactly the locked versions: Torch/torchaudio 2.9.1 and
torchvision 0.24.1 from the cu128 index (2.9 is the first PyTorch line with Python 3.14 wheels), and Demucs 4.1. No GPU is required at build time.
For a much smaller API-only image (ElevenLabs or MAI speech recognition), remove the three
`--extra` options from the `uv sync` line of the Dockerfile.

The image is Linux, so local recognition uses the default Qwen3-ASR + ForcedAligner
through the official qwen-asr package (Transformers 4.57, Hub <1) on CUDA. WhisperX
is not in the image; to add it, append `--extra whisperx` to the `uv sync` line of
the Dockerfile (see [WhisperX](whisperx-manual.en-US.md)).
`env_check.py --prepare` downloads FFmpeg and ffprobe during the image build.
Ubuntu supplies Noto CJK fonts and image runtime libraries.

## Run and preserve data

```bash
docker run -d --name videolingo --gpus all -p 127.0.0.1:8501:8501 -v videolingo-output:/app/output -v videolingo-history:/app/history -v videolingo-models:/app/_model_cache -v videolingo-cache:/app/.cache -v videolingo-hf:/root/.cache/huggingface videolingo
```

Open `http://localhost:8501`. Named volumes preserve output, history and model/ASR
caches when the container is replaced. Mount a local `config.yaml` and
`custom_terms.xlsx` separately if those settings must also persist; the files
must exist before mounting, and configuration needs write access for sidebar edits.

Models (Qwen3-ASR 1.7B/0.6B and the ForcedAligner, several GB) are downloaded to
the Hugging Face cache volume on first use, not bundled at build time.
Stop the container with `docker stop videolingo`. Port binding above is local-only;
remote access requires an intentionally configured listening address and access controls.

## Verification scope

The build fails if `uv.lock` does not match `pyproject.toml` (`--locked`) or FFmpeg cannot be prepared.
Source-level checks do not prove a successful image build or GPU processing.
Third-party prebuilt images are not guaranteed to match this checkout's dependencies.
