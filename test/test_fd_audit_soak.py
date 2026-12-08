"""The fd-audit soak script never signals a process on Windows.

There os.kill(pid, 0) sends CTRL_C_EVENT rather than probing the process, so a
liveness check would interrupt the dev server the script was pointed at.
"""

import importlib.util
import sys
from pathlib import Path
from types import ModuleType

import pytest

SOAK = Path(__file__).resolve().parents[1] / ".claude" / "skills" / "fd-audit" / "soak.py"


@pytest.fixture
def soak() -> ModuleType:
    spec = importlib.util.spec_from_file_location("fd_audit_soak", SOAK)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_on_windows_it_stops_before_signalling_the_target(
    soak: ModuleType, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    signalled: list[tuple[int, int]] = []
    monkeypatch.setattr(soak.os, "kill", lambda pid, sig: signalled.append((pid, sig)))
    monkeypatch.setattr(soak.platform, "system", lambda: "Windows")
    monkeypatch.setattr(sys, "argv", ["soak.py", "--pid", "4242", "--duration", "1"])

    assert soak.main() == 2
    assert signalled == []
    assert "Linux and macOS only" in capsys.readouterr().err
