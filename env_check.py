"""Health check and post-sync setup for VideoLingo's Python environment.

`uv sync` (run by start.py) installs the packages from pyproject.toml and uv.lock.
This script covers what a package manager cannot:
- ``--prepare`` downloads the managed FFmpeg/ffprobe pair and, on Linux, Noto CJK fonts.
- ``--check`` / ``--quick-check`` report whether the environment can run VideoLingo.

Run it with the environment's own Python (start.py does), never with uv's script Python.
"""

from __future__ import annotations

import argparse
import importlib
import importlib.metadata as metadata
import os
import platform
import shutil
import subprocess
import sys
from pathlib import Path

from runtime_libraries import configure_ffmpeg, validate_ffmpeg


ROOT = Path(__file__).resolve().parent
WHISPERX_DOC = "docs/pages/docs/whisperx-manual.en-US.md"


# ------------
# Package and platform probes
# ------------

def package_version(name) -> str | None:
    try:
        return metadata.version(name)
    except metadata.PackageNotFoundError:
        return None


def import_ok(module) -> bool:
    try:
        importlib.import_module(module)
        return True
    except Exception:
        return False


def apple_silicon() -> bool:
    return platform.system() == "Darwin" and platform.machine() == "arm64"


def intel_mac() -> bool:
    return platform.system() == "Darwin" and platform.machine() == "x86_64"


def python_version() -> tuple[int, int]:
    return sys.version_info[:2]


def supported_pythons() -> set[tuple[int, int]]:
    """Intel Macs stay on 3.12: NumPy 1.26 and PyTorch 2.2.2 have no newer wheels."""
    return {(3, 12)} if intel_mac() else {(3, 12), (3, 13), (3, 14)}


def torch_versions() -> tuple[str, str]:
    # Must match the pins in pyproject.toml. PyTorch 2.2.x is the last wheel family published for Intel macOS.
    return ("2.2.2", "0.17.2") if intel_mac() else ("2.9.1", "0.24.1")


def qwen_asr_package() -> str:
    """Package providing the default Qwen3-ASR backend on this platform."""
    return "mlx-audio" if apple_silicon() else "qwen-asr"


def torch_builds() -> set[str]:
    """Local version tags of torch, torchaudio and torchvision ("cpu" when there is none)."""
    return {(package_version(name) or "").partition("+")[2] or "cpu" for name in ("torch", "torchaudio", "torchvision")}


def detect_nvidia_gpu() -> bool:
    if platform.system() == "Darwin":
        return False
    try:
        return subprocess.run(["nvidia-smi"], capture_output=True, text=True, timeout=10).returncode == 0
    except Exception:
        return False


def load_config() -> dict:
    from ruamel.yaml import YAML
    from ruamel.yaml.error import YAMLError
    try:
        config = YAML(typ="safe").load((ROOT / "config.yaml").read_text(encoding="utf-8"))
    except (OSError, ValueError, YAMLError):
        return {}
    return config if isinstance(config, dict) else {}


def local_asr_selected() -> bool:
    whisper = load_config().get("whisper") or {}
    return str(whisper.get("runtime", "local")).lower() == "local"


def whisperx_selected() -> bool:
    whisper = load_config().get("whisper") or {}
    return whisper.get("runtime", "local") == "local" and whisper.get("backend", "qwen") == "whisperx"


def demucs_selected() -> bool:
    return load_config().get("demucs") is True


# ------------
# Post-sync setup: FFmpeg and Linux fonts
# ------------

def prepare_ffmpeg(quiet=False) -> bool:
    try:
        configure_ffmpeg(download=True, required=True)
        message = validate_ffmpeg()
        if not quiet:
            print("  " + message)
    except Exception as exc:
        print(f"ERROR: Automatic FFmpeg setup failed: {exc}. Check your connection and run uv run start.py again.")
        return False
    return True


def noto_cjk_font_available() -> bool:
    if platform.system() != "Linux" or not shutil.which("fc-match"):
        return False
    result = subprocess.run(["fc-match", "Noto Sans CJK SC"], capture_output=True, text=True)
    output = f"{result.stdout} {result.stderr}".lower()
    return result.returncode == 0 and "noto" in output and "cjk" in output


def _privileged_command(cmd) -> list[str] | None:
    if hasattr(os, "geteuid") and os.geteuid() == 0:
        return cmd
    if shutil.which("sudo"):
        return ["sudo", *cmd]
    return None


def install_linux_noto_fonts() -> None:
    if platform.system() != "Linux" or noto_cjk_font_available():
        return
    print("Installing Noto CJK fonts for subtitle burn-in...")
    if os.path.exists("/etc/debian_version"):
        cmd = ["apt-get", "install", "-y", "fonts-noto-cjk"]
    elif shutil.which("dnf"):
        cmd = ["dnf", "install", "-y", "google-noto-sans-cjk-fonts"]
    elif shutil.which("yum"):
        cmd = ["yum", "install", "-y", "google-noto-sans-cjk-fonts"]
    elif shutil.which("pacman"):
        cmd = ["pacman", "-S", "--noconfirm", "noto-fonts-cjk"]
    else:
        print("  Warning: unsupported Linux distribution; please install Noto CJK fonts manually.")
        return
    cmd = _privileged_command(cmd)
    if cmd is None:
        print("  Warning: sudo not found; please install Noto CJK fonts manually.")
        return
    try:
        subprocess.run(cmd, check=True)
        if shutil.which("fc-cache"):
            subprocess.run(["fc-cache", "-f"], check=False)
    except Exception as exc:
        print(f"  Warning: failed to install Noto CJK fonts automatically: {exc}")


def prepare(quiet=False) -> int:
    ok = prepare_ffmpeg(quiet=quiet)
    install_linux_noto_fonts()
    return 0 if ok else 1


# ------------
# Health check
# ------------

def health_check(quiet=False, quick=False) -> int:
    errors: list[str] = []
    warnings: list[str] = []
    if python_version() not in supported_pythons():
        wanted = " or ".join(f"{major}.{minor}" for major, minor in sorted(supported_pythons()))
        errors.append(f"VideoLingo uses Python {wanted} here; run uv run start.py to rebuild the environment")
    torch_version, vision_version = torch_versions()
    required = {
        "streamlit": None,
        "openai": None,
        "pandas": None,
        "spacy": "3.8.",
    }
    local_asr = local_asr_selected()
    demucs = demucs_selected()
    if local_asr:
        required[qwen_asr_package()] = None
    for package, prefix in required.items():
        version = package_version(package)
        if version is None:
            hint = " (local ASR is selected; run uv run start.py to install it)" if package == qwen_asr_package() else ""
            errors.append(f"missing package: {package}{hint}")
        elif prefix and not version.split("+")[0].startswith(prefix):
            errors.append(f"{package} version {version} does not match expected {prefix}*")
    torch_needed = local_asr or (demucs and package_version("demucs") is not None)
    if torch_needed or package_version("torch") is not None:
        torch_required = {"torch": torch_version, "torchaudio": torch_version, "torchvision": vision_version}
        for package, prefix in torch_required.items():
            version = package_version(package)
            if version is None:
                if torch_needed:
                    errors.append(f"missing package: {package}")
            elif not version.split("+")[0].startswith(prefix):
                errors.append(f"{package} version {version} does not match expected {prefix}*")
        builds = torch_builds()
        if len(builds) != 1:
            errors.append("torch, torchaudio and torchvision must use the same CPU/CUDA build; run uv run start.py")
        elif not quick and builds == {"cpu"} and detect_nvidia_gpu():
            warnings.append("NVIDIA GPU found but PyTorch is the CPU build; run uv run start.py --torch cu128")
    if demucs and package_version("demucs") is None:
        warnings.append("demucs is not installed; vocal separation will be unavailable. Run uv run start.py to install it")
    if platform.system() == "Linux" and not noto_cjk_font_available():
        warnings.append("Noto CJK fonts are not installed; CJK subtitle burn-in may fail")
    try:
        configure_ffmpeg(required=True)
        if not errors and not quick:
            validate_ffmpeg()
    except (RuntimeError, OSError, subprocess.SubprocessError) as exc:
        errors.append(f"FFmpeg runtime check failed: {exc}")
    if not errors and not quick and whisperx_selected():
        if package_version("whisperx") is None:
            errors.append("whisper.backend is whisperx but WhisperX is not installed; run "
                          f"uv run start.py --whisperx (see {WHISPERX_DOC})")
        else:
            # Our WhisperX path uses CLI decoding and passes waveforms to pyannote, so
            # TorchCodec's optional filename decoder need not load.
            try:
                probe = subprocess.run(
                    [sys.executable, "-c", "from runtime_libraries import check_whisperx_runtime; "
                     "check_whisperx_runtime()"],
                    cwd=ROOT, capture_output=True, text=True, timeout=60,
                )
                if probe.returncode:
                    errors.append("WhisperX audio runtime check failed. Check the whisperx extra and the "
                                  f"managed FFmpeg installation; see {WHISPERX_DOC}.\n" + probe.stderr)
            except (OSError, subprocess.TimeoutExpired) as exc:
                errors.append(f"WhisperX audio runtime check failed: {exc}")
    if not quiet:
        print("\nEnvironment check")
        print(f"  python: {sys.version.split()[0]} ({sys.prefix})")
        for package in ["streamlit", "spacy", "torch", "torchaudio", qwen_asr_package(), "demucs", "whisperx"]:
            version = package_version(package)
            if version or package != "whisperx":
                print(f"  {package}: {version or 'not installed'}")
        for warning in warnings:
            print(f"  WARN: {warning}")
        for error in errors:
            print(f"  ERROR: {error}")
    return 1 if errors else 0


# ------------
# Informational reports
# ------------

def print_asr_summary() -> None:
    """Describe local Qwen settings without loading models or changing configuration."""
    whisper = load_config().get("whisper") or {}
    size = str(whisper.get("qwen_model", "1.7b")).lower() if isinstance(whisper, dict) else "1.7b"
    model = f"Qwen3-ASR-{size.upper()}" if size in ("0.6b", "1.7b") else "Qwen3-ASR-1.7B"
    device, precision, note = "Device information unavailable", None, None
    try:
        if apple_silicon():
            device, precision = "Apple Silicon / MLX", "8-bit"
        else:
            import torch
            if torch.cuda.is_available():
                properties = torch.cuda.get_device_properties(0)
                memory = properties.total_memory / (1024 ** 3)
                device = f"{properties.name} ({memory:.1f} GiB)"
                precision = "BF16" if torch.cuda.is_bf16_supported() else "FP16"
                if round(memory) < 8:
                    note = "For limited GPU memory, Qwen3-ASR-0.6B is available in the model settings."
            else:
                device, precision = "CPU", "FP32"
                note = "CPU recognition is slow. Qwen3-ASR-0.6B is available in the model settings."
    except (ImportError, RuntimeError, OSError):
        pass  # An informational hardware probe must not fail an otherwise healthy check.

    print("\nLocal ASR")
    print(f"  Device: {device}")
    print(f"  Model: {model}" + (f" ({precision})" if precision else ""))
    print("  Aligner: Qwen3-ForcedAligner-0.6B")
    if note:
        print("  " + note)


def print_storage_report() -> None:
    """Read-only: where models and FFmpeg come from, so existing copies can be reused."""
    print("\nStorage")
    try:
        from huggingface_hub import constants, scan_cache_dir
    except ImportError:
        print("  Hugging Face model cache: not used (local ASR is not installed)")
    else:
        try:
            cache = Path(constants.HF_HUB_CACHE)
            if os.environ.get("HF_HUB_CACHE"):
                source = "HF_HUB_CACHE"
            elif os.environ.get("HUGGINGFACE_HUB_CACHE"):
                source = "HUGGINGFACE_HUB_CACHE"
            elif os.environ.get("HF_HOME"):
                source = "HF_HOME"
            else:
                source = "default"
            print(f"  Hugging Face model cache ({source}): {cache}")
            repos = sorted(scan_cache_dir(cache).repos, key=lambda r: r.repo_id) if cache.is_dir() else []
            for repo in repos:
                if repo.repo_type == "model" and repo.size_on_disk:
                    print(f"    {repo.repo_id}: {repo.size_on_disk / 1024 ** 3:.2f} GB")
            if not any(r.size_on_disk for r in repos):
                print("    (empty) Models download here on first use. To share models that another tool "
                      "already downloaded, set HF_HOME to that tool's cache folder.")
        except Exception as exc:  # informational only
            print(f"  Hugging Face model cache: unavailable ({exc})")
    try:
        model_dir = load_config().get("model_dir")
        local = (ROOT / model_dir).resolve() if model_dir else None
        names = sorted(p.name for p in local.iterdir() if p.is_dir()) if local and local.is_dir() else []
        print(f"  Local model folder (model_dir, checked first): {local} ({', '.join(names) or 'empty'})")
    except Exception:
        pass
    override = os.environ.get("VIDEOLINGO_FFMPEG_DIR")
    print(f"  FFmpeg: {override + ' (VIDEOLINGO_FFMPEG_DIR)' if override else 'managed copy inside this environment'}")


# ------------
# Entry point
# ------------

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Check or finish setting up VideoLingo's environment")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true", help="full health check with runtime probes")
    mode.add_argument("--quick-check", action="store_true",
                      help="check installed packages and FFmpeg files without runtime probes")
    mode.add_argument("--prepare", action="store_true", help="download FFmpeg (and Linux CJK fonts) when missing")
    parser.add_argument("--quiet", action="store_true", help="print only problems")
    return parser


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    if args.prepare:
        return prepare(quiet=args.quiet)
    if args.quick_check:
        return health_check(quiet=args.quiet, quick=True)
    status = health_check(quiet=args.quiet)
    if not args.quiet:
        if local_asr_selected() and package_version(qwen_asr_package()):
            print_asr_summary()
        print_storage_report()
    return status


if __name__ == "__main__":
    raise SystemExit(main())
