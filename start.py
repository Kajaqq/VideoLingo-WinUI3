# /// script
# requires-python = "==3.12.*"
# dependencies = []
# ///
"""Sync VideoLingo's environment with uv, then start the web UI or the local API.

`uv run start.py` runs this file in an empty script environment (the header above), so
uv does not sync the project before this script has chosen the right extras:

    uv run start.py                  sync (CUDA 12.8 PyTorch by default), then start the web UI
    uv run start.py --api [--port N] sync, then start the local HTTP API
    uv run start.py --check          check the environment without installing anything
    uv run start.py --install        sync and prepare the environment without starting anything
    uv run start.py --torch cpu      switch to CPU-only PyTorch (remembered by the environment)
    uv run start.py --whisperx       add the optional WhisperX backend (kept on later runs)

The environment is `.venv`, or the folder in UV_PROJECT_ENVIRONMENT.
"""

from __future__ import annotations

import argparse
import os
import platform
import shutil
import subprocess
from pathlib import Path


ROOT = Path(__file__).resolve().parent
LEGACY_SHARED_VENV = Path.home() / ".venvs" / "videolingo"


# ------------
# Environment location
# ------------

def environment_dir():
    """The folder uv syncs: UV_PROJECT_ENVIRONMENT, else .venv. A shared venv made by
    older releases (~/.venvs/videolingo) keeps being used when there is no .venv."""
    configured = os.environ.get("UV_PROJECT_ENVIRONMENT")
    if configured:
        path = Path(configured).expanduser()
        return path if path.is_absolute() else ROOT / path
    local = ROOT / ".venv"
    if not local.exists() and python_path(LEGACY_SHARED_VENV).is_file():
        return LEGACY_SHARED_VENV
    return local


def python_path(venv):
    return venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def site_packages(venv):
    if os.name == "nt":
        return venv / "Lib" / "site-packages"
    return venv / "lib" / "python3.12" / "site-packages"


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

def torch_choice(requested, venv):
    """Explicit --torch wins; otherwise keep the build already installed, else CUDA 12.8."""
    if requested:
        return requested
    version = installed_version(venv, "torch") or ""
    return "cpu" if version.endswith("+cpu") else "cu128"


def sync_options(args, venv):
    # --inexact keeps packages that are not in the lock: spaCy language models are
    # installed at runtime with `uv pip install` and must survive the next sync.
    options = ["--inexact"]
    if torch_choice(args.torch, venv) == "cpu":
        options += ["--extra", "cpu", "--no-group", "cu128"]
    if args.whisperx or installed_version(venv, "whisperx"):
        options += ["--extra", "whisperx"]
    return options


def unsupported_platform():
    """Explain why the default stack cannot install here, before uv fails on missing wheels."""
    if platform.system() != "Darwin" or platform.machine() == "x86_64":
        return None
    if platform.machine() != "arm64":
        return f"Unsupported macOS CPU architecture: {platform.machine()}"
    release = platform.mac_ver()[0]
    try:
        major = int(release.split(".")[0])
    except ValueError:
        return None
    if major < 14:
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
    parser.add_argument("--torch", choices=("cu128", "cpu"),
                        help="PyTorch build for Windows/Linux (default: keep the installed one, else cu128)")
    parser.add_argument("--whisperx", action="store_true", help="also install the optional WhisperX backend")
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
            sync = subprocess.run([uv, "sync", "--check", *sync_options(args, venv)], cwd=ROOT,
                                  env=uv_environment(venv), capture_output=True, text=True)
            if sync.returncode:
                print("ERROR: The environment does not match uv.lock. Run uv run start.py to update it.")
                print(sync.stderr.strip())
                status = 1
        check = subprocess.run([str(python), "env_check.py", "--check"], cwd=ROOT, env=venv_environment(python, uv))
        return status or check.returncode

    reason = unsupported_platform()
    if reason:
        print(f"ERROR: {reason}")
        return 1
    if not uv:
        print("ERROR: uv was not found. Install it (https://docs.astral.sh/uv/) and run: uv run start.py")
        return 1
    if not ensure_config():
        return 1

    sync = subprocess.run([uv, "sync", *sync_options(args, venv)], cwd=ROOT, env=uv_environment(venv))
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
