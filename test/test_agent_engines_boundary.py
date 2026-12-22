"""The operating system's boundary around an engine that must not read outside its folders.

On Windows each test makes a real AppContainer of its own, runs a system
program in it against a planted file, and removes the container again. No
test needs administrator rights or reaches the network.
"""

from __future__ import annotations

import os
import sys
import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest

from services.agent.engines import win_box

windows = pytest.mark.skipif(sys.platform != "win32", reason="AppContainers are Windows only")


def test_a_folder_has_one_container_and_another_folder_another(tmp_path: Path) -> None:
    first = win_box.container_name("grok_build", tmp_path / "c-1")
    assert first == win_box.container_name("grok_build", tmp_path / "c-1")
    assert first != win_box.container_name("grok_build", tmp_path / "c-2")
    assert first != win_box.container_name("other", tmp_path / "c-1")
    assert len(first) <= win_box.MAX_NAME
    assert first.startswith("OpenAlgo.grok-build.")


@pytest.mark.skipif(sys.platform == "win32", reason="the stubs are for other systems")
def test_elsewhere_every_call_refuses() -> None:
    with pytest.raises(OSError, match="only on Windows"):
        win_box.create_container("OpenAlgo.x.y", "x")


@pytest.fixture
def container(tmp_path: Path) -> Iterator[str]:
    name = win_box.container_name("test", tmp_path / uuid.uuid4().hex)
    sid = win_box.create_container(name, "OpenAlgo test")
    try:
        yield sid
    finally:
        win_box.delete_container(name)


def _findstr(
    target: Path, sid: str, out_folder: Path, capabilities: tuple[str, ...] = ()
) -> tuple[int, str]:
    import msvcrt

    out_path = out_folder / f"{uuid.uuid4().hex}.txt"
    with out_path.open("wb") as out:
        handle = msvcrt.get_osfhandle(out.fileno())
        os.set_handle_inheritable(handle, True)
        job = win_box.new_job(1)
        try:
            program = Path(os.environ["SystemRoot"]) / "System32" / "findstr.exe"
            started = win_box.start(
                [str(program), "/r", ".", str(target)],
                win_box.Box(sid, capabilities, job),
                env={"SystemRoot": os.environ["SystemRoot"]},
                cwd=out_folder,
                handles=(handle, handle, handle),
            )
            try:
                code = win_box.wait(started)
            finally:
                win_box.close_handle(started.handle)
        finally:
            win_box.close_handle(job)
    return code, out_path.read_text(errors="replace")


@windows
def test_a_contained_program_reads_only_where_it_was_let_in(tmp_path: Path, container: str) -> None:
    granted, outside, out = tmp_path / "granted", tmp_path / "outside", tmp_path / "out"
    for folder in (granted, outside, out):
        folder.mkdir()
    (granted / "ok.txt").write_text("granted line\n")
    (outside / "planted.txt").write_text("planted line\n")
    win_box.allow(granted, container, win_box.READ)
    win_box.allow(out, container, win_box.MODIFY)

    assert _findstr(granted / "ok.txt", container, out) == (0, "granted line\n")
    code, said = _findstr(outside / "planted.txt", container, out)
    assert code != 0
    assert "planted line" not in said


@windows
def test_a_capability_lets_every_container_holding_it_read(tmp_path: Path, container: str) -> None:
    shared, out = tmp_path / "shared", tmp_path / "out"
    shared.mkdir()
    out.mkdir()
    (shared / "program.txt").write_text("program line\n")
    capability = win_box.capability_sid(f"openAlgoTest{uuid.uuid4().hex[:8]}")
    win_box.allow(shared, capability, win_box.READ)
    win_box.allow(out, container, win_box.MODIFY)

    assert _findstr(shared / "program.txt", container, out)[0] != 0
    assert _findstr(shared / "program.txt", container, out, (capability,)) == (0, "program line\n")


@windows
def test_revoking_removes_the_containers_entry(tmp_path: Path, container: str) -> None:
    granted, out = tmp_path / "granted", tmp_path / "out"
    granted.mkdir()
    out.mkdir()
    (granted / "ok.txt").write_text("granted line\n")
    win_box.allow(granted, container, win_box.READ)
    win_box.allow(out, container, win_box.MODIFY)
    win_box.revoke(granted, container)

    assert _findstr(granted / "ok.txt", container, out)[0] != 0
