"""The Windows launcher only installs uv and hands everything else to start.py."""
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
BATCH = (ROOT / "OneKeyStart.bat").read_text(encoding="utf-8")


def test_launcher_delegates_to_start_py():
    lines = [line.strip() for line in BATCH.splitlines()]
    assert "uv run start.py --check" in lines
    assert any(line.startswith("uv run start.py 2>&1 | ") for line in lines)


def test_launcher_no_longer_manages_environments_itself():
    for legacy in ("installer.py", "setup_env.py", "conda", ".venvs", "python.exe"):
        assert legacy not in BATCH, legacy
