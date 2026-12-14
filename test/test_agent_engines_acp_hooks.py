"""The ACP core's hooks for an engine with its own quirks, driven line by line.

Each test feeds the core the agent's JSON-RPC lines and reads what it sends
back, with no process started. The spec is OpenCode's with one hook changed,
so OpenCode's own behaviour is the control.
"""

from __future__ import annotations

import dataclasses
import json

import pytest

from services.agent.engines import procs
from services.agent.engines.spec import SignIn, get_spec


def test_a_pasted_code_sign_in_is_started_by_openalgo():
    sign_in = SignIn(
        kind="pasted_code",
        terminal_args=("login",),
        account_label="Google",
        login_args=("login", "--no-browser"),
    )

    assert sign_in.started_by_openalgo is True


def test_a_pasted_code_sign_in_without_its_command_is_not_started_by_openalgo():
    sign_in = SignIn(kind="pasted_code", terminal_args=("login",), account_label="Google")

    assert sign_in.started_by_openalgo is False


def test_a_spec_may_mount_the_bridge_over_http():
    spec = dataclasses.replace(get_spec("opencode"), bridge_mount="acp_http")

    assert spec.bridge_mount == "acp_http"


def test_an_unknown_bridge_mount_is_still_refused():
    with pytest.raises(ValueError, match="unknown bridge mount"):
        dataclasses.replace(get_spec("opencode"), bridge_mount="acp_websocket")


@pytest.fixture
def scratch(monkeypatch, tmp_path):
    monkeypatch.setattr(procs, "SCRATCH_BASE", tmp_path / "scratch")
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    return tmp_path


def line(message: dict) -> bytes:
    return json.dumps(message).encode("utf-8") + b"\n"


def sent(step) -> list[dict]:
    return [json.loads(raw) for raw in step.send]
