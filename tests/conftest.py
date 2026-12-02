"""Shared fixtures."""
from contextlib import ExitStack
from pathlib import Path

import pytest
import yaml


# ------------
# The local API with its own config.yaml and task runner
# ------------

@pytest.fixture
def api_client(tmp_path, monkeypatch):
    """api_client(config) -> a TestClient of api.py in tmp_path.

    config is a dict (dumped as YAML) or the text of config.yaml. The task runner is
    stopped at the end, and its thread must have finished.
    """
    import api
    from fastapi.testclient import TestClient
    from core.task_runner import TaskRunner

    stack = ExitStack()

    def make(config):
        monkeypatch.chdir(tmp_path)
        text = config if isinstance(config, str) else yaml.safe_dump(config)
        Path("config.yaml").write_text(text, encoding="utf-8")
        monkeypatch.setattr(api, "runner", TaskRunner())
        monkeypatch.delenv("VIDEOLINGO_API_TOKEN", raising=False)
        # Requests from other hosts are rejected; see "Requests are local only" in AGENTS.md
        return stack.enter_context(TestClient(api.app, base_url="http://127.0.0.1:8000"))

    yield make
    stack.close()
    api.runner.stop()
    if api.runner._thread:
        api.runner._thread.join(3)
        assert not api.runner._thread.is_alive()
