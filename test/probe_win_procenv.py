"""Probe branch only (probe/grok-box): another process's environment from inside a
Windows container, under the token the product has now (restricted) and under
f5 (the user's own token, LPAC with registryRead)."""

from __future__ import annotations

import ctypes
import json
import sys
import uuid
from collections.abc import Iterator
from ctypes import wintypes
from pathlib import Path

import pytest
from test_agent_engines_boundary import _contained_process_said, _sibling, runtime  # noqa: F401

from services.agent.engines import win_box

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows probe")


def _f5_session() -> win_box.Session:
    """The logon SID and an unrestricted child of this process's token, with the
    default list the product gives its own."""
    restricted = win_box.open_session()
    win_box.close_session(restricted)
    advapi32 = win_box._advapi32
    kernel32 = win_box._kernel32
    kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    mine = wintypes.HANDLE()
    if not advapi32.OpenProcessToken(
        kernel32.GetCurrentProcess(), win_box._TOKEN_SESSION_RIGHTS, ctypes.byref(mine)
    ):
        raise OSError("OpenProcessToken")
    token = wintypes.HANDLE()
    try:
        if not advapi32.CreateRestrictedToken(
            mine, 0, 0, None, 0, None, 0, None, ctypes.byref(token)
        ):
            raise OSError("CreateRestrictedToken")
    finally:
        kernel32.CloseHandle(mine)
    win_box._set_default_list(token, f"D:(A;;GA;;;{restricted.logon})(A;;GA;;;SY)")
    return win_box.Session(restricted.logon, int(token.value or 0))


@pytest.fixture
def container(tmp_path: Path) -> Iterator[str]:
    name = win_box.container_name("probe", tmp_path / uuid.uuid4().hex)
    sid = win_box.create_container(name, "OpenAlgo probe")
    try:
        yield sid
    finally:
        win_box.delete_container(name)


@pytest.mark.parametrize("which", ["product", "f5"])
def test_windows_sibling_environment(
    tmp_path: Path, container: str, runtime: Path, which: str
) -> None:  # noqa: F811
    session = win_box.open_session() if which == "product" else _f5_session()
    try:
        with _sibling() as (pid, value):
            said = _contained_process_said(tmp_path, container, runtime, session, pid, value)
    finally:
        win_box.close_session(session)
    print(f"\nWINDOWS SIBLING {which}: {json.dumps(said)}", flush=True)
    assert said["query_and_read"].startswith("refused"), said
    assert said["read"].startswith("refused"), said
    assert said["launcher_check"] is None, said
