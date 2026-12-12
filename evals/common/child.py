"""A child process in a suite's scratch world: ``python -m evals.common.child <root> <module:function>``.

Some of OpenAlgo runs as a process of its own in production, such as the
websocket proxy beside a gunicorn worker. A suite that needs the real one
starts it here, in a child that shares the world: it inherits the parent's
environment, which :func:`evals.common.world.prepare` already pointed at the
world's databases, keys, pepper and ports, so both processes read the same
data and meet on the same bus. Before the child imports its target it keeps
``.env`` and the broker keys file unread and closes the network to everything
but loopback, as the worker does for the suite.
"""

from __future__ import annotations

import asyncio
import importlib
import inspect
import os
import socket
import subprocess
import sys
import time
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import IO

REPO = Path(__file__).resolve().parents[2]
STOP_WAIT_S = 10.0


class ChildFailed(RuntimeError):
    """A child that exited, or never opened its port, before the suite was done with it."""


@dataclass
class Child:
    """A running child: its process and the file its output goes to."""

    process: subprocess.Popen[bytes]
    log: Path

    def output(self) -> str:
        """Everything the child has written so far."""
        return self.log.read_text(encoding="utf-8", errors="replace") if self.log.exists() else ""

    def running(self) -> bool:
        return self.process.poll() is None


def _listening(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.settimeout(0.2)
        return probe.connect_ex(("127.0.0.1", port)) == 0


def wait_for_port(child: Child, port: int, timeout_s: float) -> None:
    """Return once ``port`` accepts on loopback; raise when the child exits or time runs out."""
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if not child.running():
            raise ChildFailed(
                f"the child exited {child.process.returncode}: {child.output()[-2000:]}"
            )
        if _listening(port):
            return
        time.sleep(0.1)
    raise ChildFailed(
        f"the child did not listen on {port} in {timeout_s:g} s: {child.output()[-2000:]}"
    )


def _stop(process: subprocess.Popen[bytes]) -> None:
    if process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=STOP_WAIT_S)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=STOP_WAIT_S)


@contextmanager
def child_world(
    target: str,
    root: Path,
    *,
    name: str,
    args: Sequence[str] = (),
    port: int | None = None,
    timeout_s: float = 60.0,
) -> Iterator[Child]:
    """Run ``target`` (``module:function``) in a child of this world until the block ends.

    Args:
        target: The function to run; a coroutine function is run to its end
            on a fresh event loop.
        root: The world's scratch folder; the child's output goes to
            ``<root>/<name>.log``.
        name: A short name for the log file.
        args: Strings passed to the function.
        port: A loopback port the child listens on once it is ready; the block
            starts only then.
        timeout_s: How long the child may take to open ``port``.
    """
    log = root / f"{name}.log"
    handle: IO[bytes] = log.open("wb")
    process = subprocess.Popen(  # noqa: S603  # this interpreter, running a module of this repository
        [sys.executable, "-m", "evals.common.child", str(root), target, *args],
        cwd=REPO,
        env=os.environ.copy(),
        stdout=handle,
        stderr=subprocess.STDOUT,
    )
    child = Child(process, log)
    try:
        if port is not None:
            wait_for_port(child, port, timeout_s)
        yield child
    finally:
        _stop(process)
        handle.close()


def _enter_world(root: Path) -> None:
    from evals.common.world import _no_broker_env_file, _no_dotenv, close_network

    _no_dotenv()
    _no_broker_env_file(root)
    close_network()


def main(argv: Sequence[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    root, target, rest = Path(args[0]), args[1], args[2:]
    _enter_world(root)
    module_name, _, function_name = target.partition(":")
    run = getattr(importlib.import_module(module_name), function_name)
    outcome = run(*rest)
    if inspect.iscoroutine(outcome):
        asyncio.run(outcome)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
