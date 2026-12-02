FROM nvidia/cuda:12.8.1-cudnn-runtime-ubuntu24.04

# Set environment variables
ENV DEBIAN_FRONTEND=noninteractive

RUN apt-get update && apt-get install -y --no-install-recommends \
    curl ca-certificates git build-essential fonts-noto-cjk fontconfig libgl1 libglib2.0-0 \
    && rm -rf /var/lib/apt/lists/*

# uv installs Python 3.14 (.python-version) and the locked dependencies with the local model extras
# (local ASR and Demucs on CUDA 12.8 PyTorch). For an API-only image, drop the three --extra
# options; for WhisperX as well, add --extra whisperx.
COPY --from=ghcr.io/astral-sh/uv:latest /uv /uvx /usr/local/bin/
ENV UV_PROJECT_ENVIRONMENT=/opt/videolingo \
    UV_PYTHON_INSTALL_DIR=/opt/uv-python \
    UV_LINK_MODE=copy

# Build the checked-out source, not a different revision cloned during the build.
WORKDIR /app
COPY pyproject.toml uv.lock .python-version ./
RUN uv sync --locked --inexact --no-group dev --extra local-asr --extra demucs --extra cu128
COPY . .
RUN /opt/videolingo/bin/python env_check.py --prepare

# VIRTUAL_ENV points spaCy's model download (uv pip install) at this environment.
ENV PATH="/opt/videolingo/bin:${PATH}" \
    VIRTUAL_ENV=/opt/videolingo
ENV PYTHONUTF8=1

# The Chinese and Japanese subtitle faces (about 30 MB): a container loses what it downloads into
# fonts/ when it is recreated. Not fatal: without a network here they are downloaded on first use.
RUN python -c "from core.utils import subtitle_fonts as f; [f.fetch(family) for family in f.DOWNLOADS]" || true

EXPOSE 8501

CMD ["python", "-m", "streamlit", "run", "st.py", "--server.address=0.0.0.0", "--server.headless=true"]
