"""A routine's Python, run in a process of its own with a time limit, an output cap and a memory cap.

The shape is the strategy host's (``blueprints/python_strategy.py``): a child
process in a group of its own, resource limits set inside the child before the
script runs, every wait a poll with a sleep between, and the whole tree killed
when it must stop. It is copied rather than imported: that host keeps
long-lived strategies with their own registry, configs, market-hours enforcer
and scheduler, and hands each one a copy of the server's environment and the
account's API key, none of which a run that lasts seconds should have.

A run gets a folder of its own as its working directory, its home and its temp
folder, removed when it ends. Its stdout and stderr come through pipes that
real threads read and count, so it is stopped as soon as the two together pass
:data:`OUTPUT_BYTES`, and no more than that is ever read. It is also stopped
past its time limit, or past :data:`MEMORY_MB` of memory, which is also set as
``RLIMIT_AS`` and ``RLIMIT_DATA`` where the OS has them, hard limit equal to
soft. The time limit is also its ``RLIMIT_CPU`` soft limit, with the hard limit
a second later: Linux sends a run at its soft limit ``SIGXCPU``, read as past its
time limit, where equal limits would send ``SIGKILL``, which says nothing of why.
Whether it ends by itself or is stopped, everything it started is killed
with it: on Windows every process it starts is in a Job Object that is ended
then, lets it run at most :data:`PROCESSES` at once, and refuses to commit
more than :data:`MEMORY_MB` of memory to them together, so an allocation past
it fails (a ``MemoryError`` in Python) before any of it is committed, where the
memory poll alone would see it only after. Its first process
starts suspended and runs only once it is in the job, since a venv's
``python.exe`` is a launcher that starts the real interpreter at once; a run
that cannot be put in a job does not run. Elsewhere it leads a session of its
own whose process group is killed, while its first process is still unreaped
where the OS can wait without reaping (``os.waitid``, which Python 3.12 lacks
on macOS) so the group's id cannot have passed to another, and so is every
descendant seen while it ran and every process of the user whose environment
carries the run's :data:`MARKER_ENV`, which finds one that left the session.
Code that clears its environment and leaves the session between two memory
polls escapes this, as code that asks another service to start a process
(WMI, cron, systemd) escapes a Job Object: the known open risk below.

``RLIMIT_NPROC`` counts every process of the OS user, and on Linux every
thread, not the run's own: a desktop session or a macOS runner already has
more than :data:`PROCESSES`, so a run could start none. It is set to what the
user runs as the run starts plus :data:`PROCESSES`.

SECURITY: this code runs on this computer with OpenAlgo's access: as the
OpenAlgo user, it can read what that user can read. It is handed no secret of
the server: its environment holds only :data:`PASSED_ENV`, the thread limits
of :data:`THREAD_ENV`, its marker and its own folder, never a copy of
``os.environ``. What the run hands it, the run's own key among
it (``routine_keys``) and never the account's API key, is read once from its
standard input into the ``openalgo_routine`` module, so the key is in no
process's environment. Code that can run as that user can do what that user
can, kill or no kill: that is why only code the trader wrote or approved runs.
"""

from __future__ import annotations

import json
import os
import secrets
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import psutil

from services.agent import reordering
from utils import real_threading, runtime
from utils.logging import get_logger

logger = get_logger(__name__)

#: Seconds a run may take unless the trader sets another: within a minute, so
#: a routine every minute finishes before its next time.
TIME_LIMIT = 60
SHORTEST = 5
#: A quarter of the CPU hour the strategy host allows a strategy that runs all day.
LONGEST = 900
CODE_CHARS = 20_000
#: What a run may write to stdout and stderr together before it is stopped.
OUTPUT_BYTES = 1_000_000
READ_BYTES = 65_536
#: What is kept and delivered of its output: a Telegram message holds 4096.
SHOWN_OUTPUT = 4000
SHOWN_ERRORS = 1000
KEPT_OUTPUT_BYTES = SHOWN_OUTPUT * 4
KEPT_ERROR_BYTES = SHOWN_ERRORS * 4
#: The strategy host's memory limit, read from the same setting.
MEMORY_MB = int(os.getenv("STRATEGY_MEMORY_LIMIT_MB", "1024") or 1024)
FILES_OPEN = 256
PROCESSES = 256
POLL_SECONDS = 0.1
MEMORY_EVERY_SECONDS = 0.5
KILL_WAIT_SECONDS = 5.0
FOLDER_TRIES = 30

PASSED_ENV = ("PATH", "SYSTEMROOT")
OWN_FOLDER_ENV = ("TEMP", "TMP", "TMPDIR", "HOME", "USERPROFILE")
#: The numeric libraries' thread counts, as the systemd unit of ``install.sh``
#: sets them: one thread each counts toward ``RLIMIT_NPROC`` on Linux.
THREAD_ENV = (
    "OPENBLAS_NUM_THREADS",
    "OMP_NUM_THREADS",
    "MKL_NUM_THREADS",
    "NUMEXPR_NUM_THREADS",
    "NUMBA_NUM_THREADS",
)
THREADS_UNSET = "1"
MARKER_ENV = "OPENALGO_ROUTINE_RUN"
MODULE = "openalgo_routine"
SCRIPT_FILE = "routine.py"

CHILD_BOOTSTRAP = """
import json, os, runpy, sys, types
script, seconds, megabytes, files, processes = sys.argv[1], *map(int, sys.argv[2:6])
try:
    import resource
except ImportError:
    resource = None
if resource is not None:
    for name, soft, hard in (
        ("RLIMIT_AS", megabytes * 1024 * 1024, megabytes * 1024 * 1024),
        ("RLIMIT_DATA", megabytes * 1024 * 1024, megabytes * 1024 * 1024),
        ("RLIMIT_CPU", seconds, seconds + 1),
        ("RLIMIT_NOFILE", files, files),
        ("RLIMIT_NPROC", processes, processes),
    ):
        limit = getattr(resource, name, None)
        if limit is None:
            continue
        try:
            ceiling = resource.getrlimit(limit)[1]
            if ceiling != resource.RLIM_INFINITY:
                soft, hard = min(soft, ceiling), min(hard, ceiling)
            resource.setrlimit(limit, (soft, hard))
        except (ValueError, OSError):
            pass
routine = types.ModuleType("openalgo_routine")
routine.__dict__.update(json.loads(sys.stdin.buffer.readline() or b"{}"))
sys.stdin.close()
sys.stdin = open(os.devnull, encoding="utf-8")

def client():
    from openalgo import api
    return api(api_key=routine.api_key, host=routine.host)

routine.client = client
sys.modules["openalgo_routine"] = routine
sys.argv = [script]
runpy.run_path(script, run_name="__main__")
"""

STOPPED_FOR_TIME = "time"
STOPPED_FOR_OUTPUT = "output"
STOPPED_FOR_MEMORY = "memory"
NOT_STARTED = "Its Python process could not start."
NOT_HELD = (
    "Its Python process could not be held so that all it starts ends with it, so it did not run."
)


class CodeRefusal(ValueError):
    """Code or a time limit a routine cannot keep; the message says why."""


def checked_code(raw: Any) -> str:
    """A routine's Python as sent, once it compiles.

    Raises:
        CodeRefusal: It is empty, too long, holds a character of
            :data:`reordering.BIDI_CONTROLS`, or does not compile; a syntax error and a
            reordering character name their line.
    """
    if not isinstance(raw, str) or not raw.strip():
        raise CodeRefusal("A code routine needs its Python code.")
    if len(raw) > CODE_CHARS:
        raise CodeRefusal(f"A routine's code is at most {CODE_CHARS:,} characters.")
    where = reordering.first_reordering(raw)
    if where is not None:
        raise CodeRefusal(
            f"The code holds an invisible character that reorders how text reads ({where}), "
            "so what you read may not be what runs. Remove it."
        )
    try:
        compile(raw, SCRIPT_FILE, "exec", dont_inherit=True)
    except SyntaxError as error:
        raise CodeRefusal(
            f"The code has a syntax error on line {error.lineno}: {error.msg}."
        ) from None
    except ValueError:
        raise CodeRefusal("The code holds a character Python cannot read.") from None
    return raw


def checked_time_limit(raw: Any) -> int | None:
    """Seconds a run may take, or None for :data:`TIME_LIMIT`.

    Raises:
        CodeRefusal: It is not a whole number from :data:`SHORTEST` to :data:`LONGEST`.
    """
    if raw is None:
        return None
    if isinstance(raw, bool) or not isinstance(raw, int) or not SHORTEST <= raw <= LONGEST:
        raise CodeRefusal(f"The time limit is {SHORTEST} to {LONGEST} seconds.")
    return raw


@dataclass(frozen=True)
class Outcome:
    """How a run went.

    Attributes:
        exit_code: The process's exit code; None when it could not start.
        output: What it printed, cut to :data:`SHOWN_OUTPUT` characters.
        errors: The end of what it wrote to stderr, :data:`SHOWN_ERRORS` characters.
        seconds: How long it ran.
        stopped: Why it was stopped, or empty when it ended by itself.
        limit: Its time limit in seconds.
        not_started: Why it could not start; empty when it did.
        written: The bytes of stdout and stderr read, never much past :data:`OUTPUT_BYTES`.
    """

    exit_code: int | None
    output: str
    errors: str
    seconds: float
    stopped: str = ""
    limit: int = TIME_LIMIT
    not_started: str = ""
    written: int = 0

    @property
    def ok(self) -> bool:
        """Whether it ran to the end and exited with 0."""
        return self.exit_code == 0 and not self.stopped and not self.not_started

    def failure(self) -> str:
        """Why it failed, in the trader's words; empty when it did not."""
        if self.not_started:
            return self.not_started
        if self.stopped == STOPPED_FOR_TIME:
            return f"It ran past its time limit of {self.limit} seconds, so it was stopped."
        if self.stopped == STOPPED_FOR_OUTPUT:
            return f"It printed more than {OUTPUT_BYTES // 1_000_000} MB, so it was stopped."
        if self.stopped == STOPPED_FOR_MEMORY:
            return f"It used more than {MEMORY_MB} MB of memory, so it was stopped."
        if self.exit_code == 0:
            return ""
        last = next((line for line in reversed(self.errors.splitlines()) if line.strip()), "")
        if last:
            return f"It stopped with an error: {last.strip()}"
        return f"It ended with exit code {self.exit_code}."


def run(code: str, *, seconds: int, handed: Mapping[str, Any]) -> Outcome:
    """Run ``code`` to its end or its limit; blocks the caller until then.

    Args:
        code: The script, already checked.
        seconds: Its time limit.
        handed: What the script finds in the ``openalgo_routine`` module, as
            JSON values: ``api_key`` and ``host`` for its ``client()`` among them.
    """
    folder = Path(tempfile.mkdtemp(prefix="openalgo-routine-"))
    try:
        (folder / SCRIPT_FILE).write_text(code, encoding="utf-8", newline="")
        return run_script(folder, folder / SCRIPT_FILE, seconds=seconds, handed=handed)
    finally:
        _remove(folder)


def run_script(folder: Path, script: Path, *, seconds: int, handed: Mapping[str, Any]) -> Outcome:
    """Run ``script`` in ``folder``, under the same limits as a routine; blocks the caller until it ends.

    ``folder`` is the run's working directory, home and temp folder, and stays
    the caller's to read and remove.

    Args:
        folder: A folder of the caller's own, empty but for what the run reads.
        script: The Python file to run, in ``folder`` or a module of this server.
        seconds: Its time limit.
        handed: What the script finds in the ``openalgo_routine`` module, as JSON values.
    """
    return _run_in(folder, script, seconds, handed, time.monotonic())


def _run_in(
    folder: Path, script: Path, seconds: int, handed: Mapping[str, Any], started: float
) -> Outcome:
    output = _Output()
    marker = secrets.token_hex(16)
    given_read, given_write = os.pipe()
    process = _spawn(folder, script, seconds, output, given_read, marker)
    os.close(given_read)
    if process is None:
        output.discard()
        os.close(given_write)
        return Outcome(None, "", "", 0.0, limit=seconds, not_started=NOT_STARTED)
    tree = _Tree(process, marker)
    if not tree.held:
        tree.kill()
        output.discard()
        os.close(given_write)
        return Outcome(None, "", "", 0.0, limit=seconds, not_started=NOT_HELD)
    with _live_lock:
        _live.add(tree)
    try:
        output.start()
        _give(given_write, handed)
        resumed = tree.resume()
        stopped = _watch(tree, output, started + seconds) if resumed else ""
    finally:
        tree.kill()
        with _live_lock:
            _live.discard(tree)
        output.finish()
    if not resumed:
        return Outcome(None, "", "", 0.0, limit=seconds, not_started=NOT_HELD)
    return Outcome(
        exit_code=process.returncode,
        output=output.shown(),
        errors=output.errors(),
        seconds=time.monotonic() - started,
        stopped=stopped or _past_cpu_time(process.returncode),
        limit=seconds,
        written=output.total,
    )


def _past_cpu_time(exit_code: int | None) -> str:
    """:data:`STOPPED_FOR_TIME` when the OS ended the run at its ``RLIMIT_CPU`` soft limit."""
    cpu_signal = getattr(signal, "SIGXCPU", None)
    return STOPPED_FOR_TIME if cpu_signal is not None and exit_code == -cpu_signal else ""


def _user_tasks() -> int:
    """What ``RLIMIT_NPROC`` counts for the OS user now: its processes, on Linux their threads."""
    if sys.platform == "win32":
        return 0
    user = os.getuid()
    threads = sys.platform.startswith("linux")
    count = 0
    for process in psutil.process_iter(["uids", "num_threads"]):
        uids = process.info.get("uids")
        if uids is None or uids.real != user:
            continue
        count += (process.info.get("num_threads") or 1) if threads else 1
    return count


def _environment(folder: Path, marker: str) -> dict[str, str]:
    env = {name: os.environ[name] for name in PASSED_ENV if name in os.environ}
    env.update({name: os.environ.get(name) or THREADS_UNSET for name in THREAD_ENV})
    env.update(dict.fromkeys(OWN_FOLDER_ENV, str(folder)))
    env[MARKER_ENV] = marker
    return env


def _spawn(
    folder: Path, script: Path, seconds: int, output: _Output, given: int, marker: str
) -> subprocess.Popen[bytes] | None:
    command = [
        sys.executable,
        "-I",
        "-u",
        "-X",
        "utf8",
        "-c",
        CHILD_BOOTSTRAP,
        str(script),
        str(seconds),
        str(MEMORY_MB),
        str(FILES_OPEN),
        str(PROCESSES + _user_tasks()),
    ]
    extra: dict[str, Any] = {}
    if sys.platform == "win32":
        extra["creationflags"] = (
            subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW | _CREATE_SUSPENDED
        )
    else:
        extra["start_new_session"] = True
    try:
        return subprocess.Popen(
            command,
            cwd=folder,
            env=_environment(folder, marker),
            stdin=given,
            stdout=output.out_write,
            stderr=output.err_write,
            **extra,
        )
    except OSError:
        logger.exception("Could not start a routine's Python")
        return None


def _give(fd: int, handed: Mapping[str, Any]) -> None:
    """Write what the run is handed to its standard input from a real thread, then close it."""
    payload = (json.dumps(dict(handed), default=str) + "\n").encode("utf-8")

    def write() -> None:
        real_os = runtime.original("os")
        rest = memoryview(payload)
        try:
            while rest:
                rest = rest[real_os.write(fd, rest) :]
        except OSError:
            logger.warning("A routine's run ended before it read what it was handed")
        finally:
            real_os.close(fd)

    real_threading.Thread(target=write, name="openalgo-routine-input", daemon=True).start()


class _Output:
    """A run's stdout and stderr, read by real threads that count every byte.

    A reader stops, and closes its pipe, once the two together pass
    :data:`OUTPUT_BYTES`; until then the start of stdout and the end of stderr
    are kept.
    """

    def __init__(self) -> None:
        self._lock = real_threading.Lock()
        self.over = real_threading.Event()
        self.total = 0
        self.printed = 0
        self._out = bytearray()
        self._err = bytearray()
        self._readers: list[Any] = []
        self.out_read, self.out_write = os.pipe()
        self.err_read, self.err_write = os.pipe()

    def discard(self) -> None:
        for fd in (self.out_read, self.out_write, self.err_read, self.err_write):
            os.close(fd)

    def start(self) -> None:
        """Read both pipes, whose other ends only the run holds now."""
        os.close(self.out_write)
        os.close(self.err_write)
        for fd, keep in ((self.out_read, self._keep_out), (self.err_read, self._keep_err)):
            reader = real_threading.Thread(
                target=self._read, args=(fd, keep), name="openalgo-routine-output", daemon=True
            )
            reader.start()
            self._readers.append(reader)

    def _read(self, fd: int, keep: Callable[[bytes], None]) -> None:
        real_os = runtime.original("os")
        try:
            while True:
                chunk = real_os.read(fd, READ_BYTES)
                if not chunk:
                    return
                with self._lock:
                    self.total += len(chunk)
                    if self.total > OUTPUT_BYTES:
                        self.over.set()
                        return
                    keep(chunk)
        except OSError:
            return
        finally:
            real_os.close(fd)

    def _keep_out(self, chunk: bytes) -> None:
        self.printed += len(chunk)
        room = KEPT_OUTPUT_BYTES - len(self._out)
        if room > 0:
            self._out += chunk[:room]

    def _keep_err(self, chunk: bytes) -> None:
        self._err += chunk
        del self._err[:-KEPT_ERROR_BYTES]

    def finish(self) -> None:
        """Wait for both readers to reach the end of their pipes."""
        for reader in self._readers:
            if not real_threading.join(reader, KILL_WAIT_SECONDS):
                logger.warning("A routine's output pipe stayed open after its run was killed")

    def shown(self) -> str:
        with self._lock:
            text = _text(self._out)
            printed = self.printed
        text = text.rstrip()
        if len(text) <= SHOWN_OUTPUT and printed <= KEPT_OUTPUT_BYTES:
            return text
        return f"{text[:SHOWN_OUTPUT].rstrip()}\n(cut: it printed {printed:,} bytes)"

    def errors(self) -> str:
        with self._lock:
            return _text(self._err)[-SHOWN_ERRORS:].strip()


def _text(raw: bytearray) -> str:
    return bytes(raw).decode("utf-8", errors="replace").replace("\r\n", "\n")


class _Tree:
    """A run's process and every process it starts, killed together."""

    def __init__(self, process: subprocess.Popen[bytes], marker: str) -> None:
        self.process = process
        self.marker = marker
        self.job = _job_for(process.pid)
        self.held = sys.platform != "win32" or self.job is not None
        self.seen: dict[int, psutil.Process] = {}

    def resume(self) -> bool:
        """Let its first process run, started suspended on Windows until it is in its job.

        False when it could not be resumed: the run is killed then, rather than
        held suspended in a slot until its time limit.
        """
        if sys.platform != "win32":
            return True
        try:
            psutil.Process(self.process.pid).resume()
        except psutil.Error:
            logger.warning("Could not resume a routine's run %s", self.process.pid)
            return False
        return True

    def ended(self) -> bool:
        """Whether its first process ended, left unreaped where the OS can wait without reaping."""
        if sys.platform == "win32" or not hasattr(os, "waitid"):
            return self.process.poll() is not None
        try:
            ended = os.waitid(os.P_PID, self.process.pid, os.WEXITED | os.WNOHANG | os.WNOWAIT)
        except ChildProcessError:
            return True
        return ended is not None

    def weigh(self) -> float:
        """Its memory in MB, noting each process in it so the kill reaches it."""
        try:
            parent = psutil.Process(self.process.pid)
            family = [parent, *parent.children(recursive=True)]
        except psutil.Error:
            return 0.0
        total = 0
        for member in family:
            self.seen.setdefault(member.pid, member)
            try:
                total += member.memory_info().rss
            except psutil.Error:
                continue
        return total / (1024 * 1024)

    def kill(self) -> bool:
        """Kill the run and everything it started, ended by itself or not; True once it is gone."""
        if self.job is not None:
            _end_job(self.job)
            self.job = None
        if sys.platform != "win32":
            try:
                os.killpg(self.process.pid, signal.SIGKILL)
            except OSError:
                logger.debug("The process group of %s was already gone", self.process.pid)
        try:
            family = psutil.Process(self.process.pid).children(recursive=True)
        except psutil.Error:
            family = []
        for member in [*family, *self.seen.values(), *_marked(self.marker)]:
            if member.pid == self.process.pid:
                continue
            try:
                member.kill()
            except psutil.Error:
                continue
        try:
            self.process.kill()
        except OSError:
            logger.debug("Process %s was already gone", self.process.pid)
        deadline = time.monotonic() + KILL_WAIT_SECONDS
        while self.process.poll() is None and time.monotonic() < deadline:
            time.sleep(POLL_SECONDS)
        return self.process.poll() is not None


def _marked(marker: str) -> list[psutil.Process]:
    """The user's processes whose environment carries ``marker``; none on Windows, where the job holds them."""
    if sys.platform == "win32":
        return []
    user = os.getuid()
    found: list[psutil.Process] = []
    for process in psutil.process_iter(["uids"]):
        uids = process.info.get("uids")
        if uids is None or uids.real != user:
            continue
        try:
            if process.environ().get(MARKER_ENV) == marker:
                found.append(process)
        except psutil.Error:
            continue
    return found


def _watch(tree: _Tree, output: _Output, deadline: float) -> str:
    """Wait for the run to end, polling; why it must be stopped, or empty when it ended."""
    weighed = 0.0
    while not tree.ended():
        now = time.monotonic()
        if now >= deadline:
            return STOPPED_FOR_TIME
        if output.over.is_set():
            return STOPPED_FOR_OUTPUT
        if now - weighed >= MEMORY_EVERY_SECONDS:
            weighed = now
            if tree.weigh() > MEMORY_MB:
                return STOPPED_FOR_MEMORY
        time.sleep(POLL_SECONDS)
    return STOPPED_FOR_OUTPUT if output.over.is_set() else ""


def _remove(folder: Path) -> None:
    for _ in range(FOLDER_TRIES):
        shutil.rmtree(folder, ignore_errors=True)
        if not folder.exists():
            return
        time.sleep(POLL_SECONDS)
    logger.warning("Could not remove the run folder %s", folder)


_live: set[_Tree] = set()
_live_lock = real_threading.Lock()


def stop_all() -> None:
    """Kill every run still going, as OpenAlgo stops."""
    with _live_lock:
        running = list(_live)
    for tree in running:
        tree.kill()


if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes

    _CREATE_SUSPENDED = 0x00000004
    _JOB_KILL_ON_CLOSE = 0x2000
    _JOB_ACTIVE_PROCESSES = 0x0008
    _JOB_MEMORY = 0x0200
    _JOB_EXTENDED_LIMITS = 9
    _PROCESS_SET_QUOTA = 0x0100
    _PROCESS_TERMINATE = 0x0001

    class _BasicLimits(ctypes.Structure):
        _fields_ = (
            ("PerProcessUserTimeLimit", ctypes.c_int64),
            ("PerJobUserTimeLimit", ctypes.c_int64),
            ("LimitFlags", wintypes.DWORD),
            ("MinimumWorkingSetSize", ctypes.c_size_t),
            ("MaximumWorkingSetSize", ctypes.c_size_t),
            ("ActiveProcessLimit", wintypes.DWORD),
            ("Affinity", ctypes.c_size_t),
            ("PriorityClass", wintypes.DWORD),
            ("SchedulingClass", wintypes.DWORD),
        )

    class _IoCounters(ctypes.Structure):
        _fields_ = (
            ("ReadOperationCount", ctypes.c_uint64),
            ("WriteOperationCount", ctypes.c_uint64),
            ("OtherOperationCount", ctypes.c_uint64),
            ("ReadTransferCount", ctypes.c_uint64),
            ("WriteTransferCount", ctypes.c_uint64),
            ("OtherTransferCount", ctypes.c_uint64),
        )

    class _ExtendedLimits(ctypes.Structure):
        _fields_ = (
            ("BasicLimitInformation", _BasicLimits),
            ("IoInfo", _IoCounters),
            ("ProcessMemoryLimit", ctypes.c_size_t),
            ("JobMemoryLimit", ctypes.c_size_t),
            ("PeakProcessMemoryUsed", ctypes.c_size_t),
            ("PeakJobMemoryUsed", ctypes.c_size_t),
        )

    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _kernel32.CreateJobObjectW.restype = wintypes.HANDLE
    _kernel32.CreateJobObjectW.argtypes = (wintypes.LPVOID, wintypes.LPCWSTR)
    _kernel32.SetInformationJobObject.restype = wintypes.BOOL
    _kernel32.SetInformationJobObject.argtypes = (
        wintypes.HANDLE,
        ctypes.c_int,
        ctypes.POINTER(_ExtendedLimits),
        wintypes.DWORD,
    )
    _kernel32.OpenProcess.restype = wintypes.HANDLE
    _kernel32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    _kernel32.AssignProcessToJobObject.restype = wintypes.BOOL
    _kernel32.AssignProcessToJobObject.argtypes = (wintypes.HANDLE, wintypes.HANDLE)
    _kernel32.TerminateJobObject.restype = wintypes.BOOL
    _kernel32.TerminateJobObject.argtypes = (wintypes.HANDLE, wintypes.UINT)
    _kernel32.CloseHandle.restype = wintypes.BOOL
    _kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)

    def _job_for(pid: int) -> int | None:
        """A Job Object holding process ``pid``, which kills all it holds when closed; None when not made."""
        job = _kernel32.CreateJobObjectW(None, None)
        if not job:
            logger.warning("Could not make a Job Object for a routine's run")
            return None
        limits = _ExtendedLimits()
        limits.BasicLimitInformation.LimitFlags = (
            _JOB_KILL_ON_CLOSE | _JOB_ACTIVE_PROCESSES | _JOB_MEMORY
        )
        limits.BasicLimitInformation.ActiveProcessLimit = PROCESSES
        limits.JobMemoryLimit = MEMORY_MB * 1024 * 1024
        process = _kernel32.OpenProcess(_PROCESS_SET_QUOTA | _PROCESS_TERMINATE, False, pid)
        try:
            held = bool(
                process
                and _kernel32.SetInformationJobObject(
                    job, _JOB_EXTENDED_LIMITS, ctypes.byref(limits), ctypes.sizeof(limits)
                )
                and _kernel32.AssignProcessToJobObject(job, process)
            )
        finally:
            if process:
                _kernel32.CloseHandle(process)
        if not held:
            logger.warning(
                "Could not put a routine's run in a Job Object (error %s)", ctypes.get_last_error()
            )
            _kernel32.CloseHandle(job)
            return None
        return int(job)

    def _end_job(job: int) -> None:
        _kernel32.TerminateJobObject(job, 1)
        _kernel32.CloseHandle(job)

else:

    def _job_for(pid: int) -> int | None:
        return None

    def _end_job(job: int) -> None:
        return None
