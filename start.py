# /// script
# requires-python = ">=3.12,<3.15"
# dependencies = ["ruamel.yaml>=0.19.1,<0.20"]
# ///
"""Sync VideoLingo's environment with uv, then start the web UI or the local API.

`uv run start.py` runs this file in a small script environment (the header above), so
uv does not sync the project before this script has chosen the right extras:

    uv run start.py                  sync, then start the web UI
    uv run start.py --api [--port N] sync, then start the local HTTP API
    uv run start.py --check          check the environment without installing anything
    uv run start.py --install        sync and prepare the environment without starting anything
    uv run start.py --local-asr      add local ASR (Qwen3-ASR, PyTorch; kept on later runs)
    uv run start.py --demucs         add Demucs vocal separation (PyTorch; kept on later runs)
    uv run start.py --whisperx       add the WhisperX backend (implies --local-asr; kept on later runs)
    uv run start.py --torch cpu      CPU-only PyTorch for those extras (remembered by the environment)
    uv run start.py --torch cu126    CUDA 12.6 PyTorch for Maxwell and Pascal GPUs (cu128 needs Volta or newer)

The base install has no PyTorch. Local ASR and Demucs are also added when config.yaml selects
them (whisper.runtime "local", demucs true), so switching to them in the app installs them on
the next start.

The environment is `.venv`, or the folder in UV_PROJECT_ENVIRONMENT. It uses Python 3.14
(.python-version), except on Intel Macs, which stay on 3.12. uv 0.11.25 or later is required.
"""

from __future__ import annotations

import argparse
import os
import platform
import shutil
import subprocess
from pathlib import Path


ROOT = Path(__file__).resolve().parent

# ------------
# Environment location
# ------------

def environment_dir():
    """The folder uv syncs: UV_PROJECT_ENVIRONMENT, else .venv."""
    configured = os.environ.get("UV_PROJECT_ENVIRONMENT")
    if configured:
        path = Path(configured).expanduser()
        return path if path.is_absolute() else ROOT / path
    local = ROOT / ".venv"
    return local


def python_path(venv):
    return venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def site_packages(venv):
    if os.name == "nt":
        return venv / "Lib" / "site-packages"
    found = sorted((venv / "lib").glob("python3.*/site-packages"))
    return found[-1] if found else venv / "lib" / f"python{python_request()}" / "site-packages"


def installed_version(venv, name):
    """Version of an installed distribution, read from its .dist-info folder name."""
    folder = site_packages(venv)
    if not folder.is_dir():
        return None
    for info in folder.glob(f"{name}-*.dist-info"):
        return info.name[len(name) + 1:-len(".dist-info")]
    return None


def ensure_config():
    """Create config.yaml from config.yaml.example on the first run; False when neither exists."""
    config = ROOT / "config.yaml"
    if config.is_file():
        return True
    example = ROOT / "config.yaml.example"
    if not example.is_file():
        print("ERROR: config.yaml and config.yaml.example are both missing.")
        return False
    shutil.copyfile(example, config)
    print("Created config.yaml from config.yaml.example.")
    return True


def find_uv():
    """uv sets UV for the commands it runs; otherwise look on PATH."""
    uv = os.environ.get("UV")
    if uv and Path(uv).is_file():
        return uv
    return shutil.which("uv")


# ------------
# Sync options
# ------------

def load_config():
    """config.yaml as a dict; empty when it is missing or unreadable."""
    try:
        from ruamel.yaml import YAML
        config = YAML(typ="safe").load((ROOT / "config.yaml").read_text(encoding="utf-8"))
    except Exception:
        return {}
    return config if isinstance(config, dict) else {}


def config_features(config):
    """Extras that config.yaml needs: local ASR when whisper.runtime is local, Demucs when on."""
    whisper = config.get("whisper") or {}
    if not isinstance(whisper, dict):
        whisper = {}
    features = set()
    if str(whisper.get("runtime", "local")).lower() == "local":
        features.add("local-asr")
    if config.get("demucs") is True:
        features.add("demucs")
    return features


def torch_choice(requested, venv):
    """Explicit --torch wins; otherwise keep the build already installed, else CUDA 12.8."""
    if requested:
        return requested
    build = (installed_version(venv, "torch") or "").partition("+")[2]
    return build if build in ("cpu", "cu126") else "cu128"


def selected_features(args, venv, config):
    """Extras to sync: asked for now, needed by config.yaml, or already installed."""
    features = config_features(config)
    if args.local_asr or installed_version(venv, "qwen_asr") or installed_version(venv, "mlx_audio"):
        features.add("local-asr")
    if args.demucs or installed_version(venv, "demucs"):
        features.add("demucs")
    if args.whisperx or installed_version(venv, "whisperx"):
        features.update({"local-asr", "whisperx"})
    return features


def sync_options(args, venv, config=None):
    # --inexact keeps packages that are not in the lock: spaCy language models are
    # installed at runtime with `uv pip install` and must survive the next sync.
    options = ["--inexact"]
    features = selected_features(args, venv, load_config() if config is None else config)
    for extra in ("local-asr", "demucs", "whisperx"):
        if extra in features:
            options += ["--extra", extra]
    if features:
        options += ["--extra", torch_choice(args.torch, venv)]
    return options


def python_request():
    """Python version for the environment. Intel Macs stay on 3.12: NumPy 1.26 and PyTorch 2.2.2,
    the last builds for them, have no newer wheels."""
    if platform.system() == "Darwin" and platform.machine() == "x86_64":
        return "3.12"
    return "3.14"


def unsupported_platform(local_asr=True):
    """Explain why the selected stack cannot install here, before uv fails on missing wheels."""
    if platform.system() != "Darwin" or platform.machine() == "x86_64":
        return None
    if platform.machine() != "arm64":
        return f"Unsupported macOS CPU architecture: {platform.machine()}"
    release = platform.mac_ver()[0]
    try:
        major = int(release.split(".")[0])
    except ValueError:
        return None
    if major < 14 and local_asr:
        return (f"Apple Silicon needs macOS 14 or newer: mlx (used by the default Qwen3-ASR engine) "
                f"only ships macOS 14+ wheels, and this Mac runs macOS {release}.")
    return None


def uv_environment(venv):
    """Environment for `uv sync`. `uv run start.py` sets VIRTUAL_ENV to uv's script environment;
    uv would warn that it does not match the project environment, so drop it."""
    env = os.environ.copy()
    env["UV_PROJECT_ENVIRONMENT"] = str(venv)
    env.pop("VIRTUAL_ENV", None)
    return env


def venv_environment(python, uv):
    """Environment for running VideoLingo's Python. `uv run start.py` sets VIRTUAL_ENV to uv's
    script environment; spaCy's model download (`uv pip install`) must target VideoLingo's."""
    venv = Path(python).parent.parent
    env = os.environ.copy()
    env["VIRTUAL_ENV"] = str(venv)
    paths = [str(Path(python).parent)]
    if uv:
        paths.append(str(Path(uv).parent))
    env["PATH"] = os.pathsep.join(paths + [env.get("PATH", "")])
    env.pop("PYTHONHOME", None)
    return env


# ------------
# Entry point
# ------------

def build_parser():
    parser = argparse.ArgumentParser(description="Sync the environment with uv, then start VideoLingo")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--api", action="store_true", help="start the local HTTP API instead of the web UI")
    mode.add_argument("--check", action="store_true", help="check the environment without installing or launching")
    mode.add_argument("--install", action="store_true", help="sync and prepare the environment, then exit")
    parser.add_argument("--port", type=int, help="port of the local HTTP API (with --api; 0 picks a free one)")
    parser.add_argument("--local-asr", action="store_true", help="also install local ASR (Qwen3-ASR and PyTorch)")
    parser.add_argument("--demucs", action="store_true", help="also install Demucs vocal separation (and PyTorch)")
    parser.add_argument("--whisperx", action="store_true", help="also install the optional WhisperX backend")
    parser.add_argument("--torch", choices=("cu128", "cu126", "cpu"),
                        help="PyTorch build for Windows/Linux, used by the local extras; cu126 for "
                             "Maxwell/Pascal GPUs (default: keep the installed one, else cu128)")
    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.port is not None and not args.api:
        parser.error("--port needs --api")

    uv = find_uv()
    venv = environment_dir()
    python = python_path(venv)

    if args.check:
        if not python.is_file():
            print("ERROR: No VideoLingo environment found. Run uv run start.py to install it.")
            return 1
        status = 0
        if not (ROOT / "config.yaml").is_file():
            print("ERROR: config.yaml is missing. Run uv run start.py --install to create it.")
            status = 1
        if uv:
            # Compares the environment with uv.lock; installs nothing.
            sync = subprocess.run([uv, "sync", "--check", *sync_options(args, venv), "--python", python_request()], cwd=ROOT,
                                  env=uv_environment(venv), capture_output=True, text=True)
            if sync.returncode:
                print("ERROR: The environment does not match uv.lock. Run uv run start.py to update it.")
                print(sync.stderr.strip())
                status = 1
        check = subprocess.run([str(python), "env_check.py", "--check"], cwd=ROOT, env=venv_environment(python, uv))
        return status or check.returncode

    if not uv:
        print("ERROR: uv was not found. Install it (https://docs.astral.sh/uv/) and run: uv run start.py")
        return 1
    if not ensure_config():
        return 1
    options = sync_options(args, venv)
    if args.torch and "--extra" not in options:
        print(f"Note: --torch {args.torch} has no effect without local models. "
              f"Add --local-asr or --demucs to install them with that PyTorch build.")
    reason = unsupported_platform(local_asr="local-asr" in options)
    if reason:
        print(f"ERROR: {reason}")
        return 1

    # An environment on another Python version (say 3.12 before the move to 3.14) is rebuilt.
    sync = subprocess.run([uv, "sync", *options, "--python", python_request()], cwd=ROOT, env=uv_environment(venv))
    if sync.returncode:
        print("ERROR: uv sync failed. Check the messages above and your connection, then run uv run start.py again.")
        return sync.returncode
    if not python.is_file():
        print("ERROR: VideoLingo's Python environment was not created.")
        return 1
    env = venv_environment(python, uv)
    prepared = subprocess.run([str(python), "env_check.py", "--prepare", "--quiet"], cwd=ROOT, env=env)
    if prepared.returncode or args.install:
        if args.install and not prepared.returncode:
            print("VideoLingo is installed. Start it with: uv run start.py")
        return prepared.returncode

    command = ["api.py"] if args.api else ["-m", "streamlit", "run", "st.py"]
    if args.api and args.port is not None:
        command += ["--port", str(args.port)]
    return subprocess.run([str(python), *command], cwd=ROOT, env=env).returncode


if __name__ == "__main__":
    raise SystemExit(main())
