import importlib.util
from pathlib import Path
from types import SimpleNamespace

import pytest


spec = importlib.util.spec_from_file_location("installer", Path(__file__).parents[1] / "scripts/install.py")
installer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(installer)


def test_launchd_removal_race_is_retried(monkeypatch):
    results = iter([1, 1, 0])
    calls = []
    def run(args, **kwargs):
        calls.append(args)
        return SimpleNamespace(returncode=next(results), stderr="still unloading")
    monkeypatch.setattr(installer.subprocess, "run", run)
    monkeypatch.setattr(installer.time, "sleep", lambda _: None)
    installer.start_service()
    assert len(calls) == 3


def test_persistent_launchd_failure_is_reported(monkeypatch):
    monkeypatch.setattr(installer.subprocess, "run", lambda *a, **k: SimpleNamespace(returncode=5, stderr="launchd unavailable"))
    monkeypatch.setattr(installer.time, "sleep", lambda _: None)
    with pytest.raises(RuntimeError, match="launchd unavailable"):
        installer.start_service()
