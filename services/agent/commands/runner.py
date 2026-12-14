"""Running one command: its shell, its folder, its limits, its output, and Stop.

A command runs in the bot's working folder with :func:`shell.environment` as
its whole environment, a time limit, and an output cap. Its output (stdout and
stderr together, in the order written) is read by a real thread that counts
every byte: past :data:`OUTPUT_BYTES` the command is stopped. The model and
the trader get the start and the end of the output, cut once its secrets are
hidden; while it runs, each piece is handed to ``on_output`` for the tool step.

The command and everything it starts are one :class:`ProcessTree`: a Job
Object on Windows, a process group of its own elsewhere. :func:`stop_run`
kills the trees of one chat turn (the trader pressed Stop), :func:`stop_all`
every tree (OpenAlgo is stopping).

Its memory is capped three ways: the tree's resident memory, weighed while it
runs, stops it past :data:`MEMORY_MB`; on Windows its Job Object commits no
more than that; on Linux :data:`LIMITS_BOOTSTRAP` sets ``RLIMIT_DATA`` to it
before the shell starts. Off Windows the bootstrap also sets ``RLIMIT_NPROC``
to the user's tasks plus :data:`TASKS`. ``RLIMIT_AS`` is left alone: V8 and Go
reserve far more address space than they use, so Node or a Go tool would not
start under it. macOS holds no memory limit for a process (see
:data:`KERNEL_HOLDS_DATA_LIMIT`), so there only the weighing stops a command.

On Linux, when the sandbox passed its self-check, the command runs inside it
(:mod:`.sandbox`); when the self-check failed, no command runs.
"""

from __future__ import annotations

import codecs
import os
import secrets
import shutil
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from services.agent import process_tree
from services.agent.commands import sandbox, shell
from services.agent.process_tree import ProcessTree
from services.agent.safety.audit import redact_secrets
from utils import install_kind, real_threading, runtime
from utils.logging import get_logger

logger = get_logger(__name__)

DEFAULT_SECONDS = 120
MIN_SECONDS = 5
MAX_SECONDS = 900
#: Most output a command may write before it is stopped.
OUTPUT_BYTES = 1024 * 1024
HEAD_BYTES = 4 * 1024
TAIL_BYTES = 12 * 1024
#: Most output handed to ``on_output`` while a command runs.
STREAMED_BYTES = 64 * 1024
READ_BYTES = 4096
#: Most processes a command's Job Object lets run at once.
PROCESSES = 64
#: Most tasks a command may add to its user's elsewhere; Linux counts each thread.
TASKS = 512
MEMORY_MB = 2048
MEMORY_BYTES = MEMORY_MB * 1024 * 1024
#: SECURITY: whether the kernel holds ``RLIMIT_DATA`` for the command. XNU on Apple
#: silicon refuses it below about 418 GB with EINVAL (macOS 12 to 15, Apple developer
#: forums thread 702803), and macOS enforces no other per-process memory limit, so
#: there no limit is asked for and only the weighing every
#: :data:`MEMORY_EVERY_SECONDS` stops a command; memory taken between two weighings
#: is not held.
KERNEL_HOLDS_DATA_LIMIT = sys.platform != "darwin"
#: The data limit the bootstrap is given where the kernel holds none: it sets nothing.
NO_DATA_LIMIT = 0
MEMORY_EVERY_SECONDS = 0.5
LIMITS_BOOTSTRAP = """
import os, resource, sys
for name, value in ((resource.RLIMIT_DATA, int(sys.argv[1])), (resource.RLIMIT_NPROC, int(sys.argv[2]))):
    if value <= 0:
        continue
    try:
        hard = resource.getrlimit(name)[1]
        if hard != resource.RLIM_INFINITY:
            value = min(value, hard)
        resource.setrlimit(name, (value, value))
    except (ValueError, OSError):
        pass
os.execvp(sys.argv[3], sys.argv[3:])
"""
POLL_SECONDS = 0.05
MAX_COMMAND_CHARS = 8000
SANDBOX_TEMP = "/tmp"

STOPPED_FOR_TIME = "time"
STOPPED_FOR_OUTPUT = "output"
STOPPED_FOR_MEMORY = "memory"
STOPPED_BY_TRADER = "stop"

NOT_STARTED = "The shell could not start."
NOT_HELD = "The command could not be held so that all it starts ends with it, so it did not run."
SANDBOX_REFUSED = (
    "The sandbox that hides OpenAlgo's folder failed its self-check, so no command runs on this "
    "computer."
)


@dataclass(frozen=True)
class Result:
    """How one command ended.

    Attributes:
        exit_code: Its exit code, None when it did not start or was stopped.
        output: The start and end of what it wrote, secrets hidden, with a
            line where the middle was cut.
        seconds: How long it ran.
        stopped: Why it was stopped, one of the ``STOPPED_*`` values, or empty.
        not_started: Why it did not start, or empty.
        written: Every byte it wrote, kept or not.
    """

    exit_code: int | None
    output: str
    seconds: float
    stopped: str = ""
    not_started: str = ""
    written: int = 0


class _Output:
    """A command's output, read by a real thread that counts every byte."""

    def __init__(self, on_output: Callable[[str], object] | None) -> None:
        self._lock = real_threading.Lock()
        self.over = real_threading.Event()
        self.total = 0
        self._streamed = 0
        self._kept = bytearray()
        self._on_output = on_output
        self._decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
        self._reader: object | None = None
        self.read_end, self.write_end = os.pipe()

    def discard(self) -> None:
        for fd in (self.read_end, self.write_end):
            os.close(fd)

    def start(self) -> None:
        os.close(self.write_end)
        reader = real_threading.Thread(target=self._read, name="command-output", daemon=True)
        reader.start()
        self._reader = reader

    def _read(self) -> None:
        real_os = runtime.original("os")
        try:
            while True:
                chunk = real_os.read(self.read_end, READ_BYTES)
                if not chunk:
                    return
                with self._lock:
                    self.total += len(chunk)
                    if self.total > OUTPUT_BYTES:
                        self.over.set()
                        return
                    self._keep(chunk)
                    piece = self._streamable(chunk)
                self._stream(piece)
        except OSError:
            return
        finally:
            real_os.close(self.read_end)

    def _keep(self, chunk: bytes) -> None:
        self._kept += chunk

    def _streamable(self, chunk: bytes) -> bytes:
        """The part of ``chunk`` still to stream; called holding the lock."""
        if self._on_output is None:
            return b""
        piece = chunk[: max(0, STREAMED_BYTES - self._streamed)]
        self._streamed += len(piece)
        return piece

    def _stream(self, piece: bytes) -> None:
        if self._on_output is None or not piece:
            return
        text = self._decoder.decode(piece)
        if not text:
            return
        try:
            self._on_output(text.replace("\r\n", "\n"))
        except Exception:
            logger.exception("A command's live output could not be passed on")

    def finish(self) -> None:
        reader = self._reader
        if isinstance(reader, real_threading.Thread) and not real_threading.join(
            reader, process_tree.KILL_WAIT_SECONDS
        ):
            logger.warning("A command's output pipe stayed open after it was killed")

    def shown(self) -> str:
        """Its start and end, cut from the whole output once its secrets are hidden.

        SECURITY: hidden before the cut, since a secret the cut splits shows all but
        the part cut away, and neither part is then known as a secret.
        """
        with self._lock:
            raw = bytes(self._kept)
        hidden = redact_secrets(_text(raw)).encode("utf-8")
        dropped = len(hidden) - HEAD_BYTES - TAIL_BYTES
        if dropped <= 0:
            return _text(hidden).strip()
        head, tail = hidden[:HEAD_BYTES], hidden[-TAIL_BYTES:]
        return f"{_text(head)}\n... ({dropped:,} bytes cut) ...\n{_text(tail)}".strip()


def _text(raw: bytes) -> str:
    return raw.decode("utf-8", errors="replace").replace("\r\n", "\n")


@dataclass(eq=False)
class _Running:
    tree: ProcessTree
    stop: Any = field(default_factory=real_threading.Event)


_live: dict[str, set[_Running]] = {}
_live_lock = real_threading.Lock()


def _remember(run_id: str, running: _Running) -> None:
    with _live_lock:
        _live.setdefault(run_id, set()).add(running)


def _forget(run_id: str, running: _Running) -> None:
    with _live_lock:
        group = _live.get(run_id)
        if group is not None:
            group.discard(running)
            if not group:
                del _live[run_id]


def stop_run(run_id: str) -> int:
    """Stop every command of one chat turn; returns how many were running.

    Never blocks: each command's own thread sees the stop within
    :data:`POLL_SECONDS` and kills its tree.
    """
    with _live_lock:
        group = list(_live.get(run_id, ()))
    for running in group:
        running.stop.set()
    return len(group)


def stop_all() -> None:
    """Kill every command still running, as OpenAlgo stops."""
    with _live_lock:
        everything = [running for group in _live.values() for running in group]
    for running in everything:
        running.stop.set()
        running.tree.kill()


def _spawn(
    argv: list[str], folder: str, env: dict[str, str], output: _Output
) -> subprocess.Popen[bytes] | None:
    extra: dict[str, object] = {}
    if process_tree.SPAWN_FLAGS:
        extra["creationflags"] = process_tree.SPAWN_FLAGS
    else:
        extra["start_new_session"] = True
    try:
        return subprocess.Popen(  # type: ignore[call-overload]
            argv,
            cwd=folder,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=output.write_end,
            stderr=output.write_end,
            **extra,
        )
    except OSError:
        logger.exception("Could not start a command's shell")
        return None


def _watch(running: _Running, output: _Output, deadline: float) -> str:
    stop = running.stop
    weighed = 0.0
    while not running.tree.ended():
        now = time.monotonic()
        if stop.is_set():
            return STOPPED_BY_TRADER
        if now >= deadline:
            return STOPPED_FOR_TIME
        if output.over.is_set():
            return STOPPED_FOR_OUTPUT
        if now - weighed >= MEMORY_EVERY_SECONDS:
            weighed = now
            if running.tree.weigh() > MEMORY_MB:
                return STOPPED_FOR_MEMORY
        real_threading.sleep(POLL_SECONDS)
    if stop.is_set():
        return STOPPED_BY_TRADER
    return STOPPED_FOR_OUTPUT if output.over.is_set() else ""


@dataclass(frozen=True)
class _Launch:
    argv: list[str]
    folder: str
    env: dict[str, str]


def limited(argv: list[str]) -> list[str]:
    """``argv`` started under the memory and task limits of :data:`LIMITS_BOOTSTRAP`; as it
    is on Windows, whose Job Object holds them. The memory limit is asked for only where
    :data:`KERNEL_HOLDS_DATA_LIMIT`."""
    if os.name == "nt":
        return argv
    tasks = TASKS + process_tree.user_tasks()
    data = MEMORY_BYTES if KERNEL_HOLDS_DATA_LIMIT else NO_DATA_LIMIT
    bootstrap = [sys.executable, "-I", "-S", "-c", LIMITS_BOOTSTRAP]
    return [*bootstrap, str(data), str(tasks), *argv]


def _launch(command: str, folder: str, own: str) -> _Launch | str:
    """How the command starts here, or why it cannot."""
    status = sandbox.ready()
    marker = secrets.token_hex(16)
    argv = shell.line(shell.find(), command)
    if status.state == sandbox.REFUSING:
        from services.agent.commands import settings

        return settings.CONTAINER_BWRAP_REFUSED if install_kind.in_container() else SANDBOX_REFUSED
    home = Path(folder) / shell.HOME_FOLDER
    try:
        home.mkdir(exist_ok=True)
    except OSError:
        return f"OpenAlgo could not make the bot's home folder {home}."
    if status.state == sandbox.ON and status.bwrap is not None:
        boxed = sandbox.wrap(status.bwrap, folder, argv, sandbox.hidden_paths())
        env = shell.environment(str(home), SANDBOX_TEMP, marker)
        return _Launch(limited(boxed), folder, env)
    return _Launch(limited(argv), folder, shell.environment(str(home), own, marker))


def run(
    command: str,
    folder: str,
    *,
    seconds: int,
    run_id: str,
    on_output: Callable[[str], object] | None = None,
) -> Result:
    """Run ``command`` in ``folder`` to its end, its limit or Stop; blocks the caller until then.

    Call from a real thread: it waits by polling with the unpatched sleep.

    Args:
        command: The command as the model wrote it and the trader approved it.
        folder: The absolute working folder; it must exist.
        seconds: Its time limit.
        run_id: The chat turn it belongs to, for :func:`stop_run`.
        on_output: Called with each piece of output as it is written, from
            the reader thread.
    """
    if not Path(folder).is_dir():
        return Result(None, "", 0.0, not_started=f"The working folder {folder} does not exist.")
    own = tempfile.mkdtemp(prefix="openalgo-command-")
    try:
        launch = _launch(command, folder, own)
        if isinstance(launch, str):
            return Result(None, "", 0.0, not_started=launch)
        return _run(launch, seconds, run_id, _Output(on_output))
    finally:
        shutil.rmtree(own, ignore_errors=True)


def _run(launch: _Launch, seconds: int, run_id: str, output: _Output) -> Result:
    started = time.monotonic()
    process = _spawn(launch.argv, launch.folder, launch.env, output)
    if process is None:
        output.discard()
        return Result(None, "", 0.0, not_started=NOT_STARTED)
    tree = ProcessTree(
        process,
        launch.env[shell.MARKER_ENV],
        shell.MARKER_ENV,
        process_tree.job_for(process.pid, PROCESSES, MEMORY_BYTES),
    )
    if not tree.held:
        tree.kill()
        output.discard()
        return Result(None, "", 0.0, not_started=NOT_HELD)
    running = _Running(tree)
    _remember(run_id, running)
    try:
        output.start()
        resumed = tree.resume()
        stopped = _watch(running, output, started + seconds) if resumed else ""
    finally:
        tree.kill()
        _forget(run_id, running)
        output.finish()
    if not resumed:
        return Result(None, "", 0.0, not_started=NOT_HELD)
    return Result(
        exit_code=None if stopped else process.returncode,
        output=output.shown(),
        seconds=time.monotonic() - started,
        stopped=stopped,
        written=output.total,
    )
