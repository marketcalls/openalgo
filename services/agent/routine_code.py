"""A routine's Python, run in a process of its own with a time limit, an output cap and a memory cap.

The shape is the strategy host's (``blueprints/python_strategy.py``): a child
process in a group of its own, its output written to files rather than a pipe,
resource limits set inside the child before the script runs, every wait a
poll with a sleep between, and the whole tree killed when it must stop. It is
copied rather than imported: that host keeps long-lived strategies with their
own registry, configs, market-hours enforcer and scheduler, and hands each one
a copy of the server's environment and the account's API key, none of which a
run that lasts seconds should have.

A run gets a folder of its own as its working directory and its temp folder,
removed when it ends. It stops when it runs past its time limit, writes more
than :data:`OUTPUT_BYTES`, or holds more than :data:`MEMORY_MB` of memory;
the memory cap is also set as ``RLIMIT_AS`` where the OS has it.

SECURITY: the script runs as the OpenAlgo user, so it can read what that user
can read. It is handed no secret of the server: its environment is built from
:data:`PASSED_ENV` and what the caller adds, never a copy of ``os.environ``,
and the caller adds a key that works only for this run (``routine_keys``),
never the account's API key.
"""

from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import psutil

from utils.logging import get_logger

logger = get_logger(__name__)

IS_WINDOWS = os.name == "nt"

#: Seconds a run may take unless the trader sets another: within a minute, so
#: a routine every minute finishes before its next time.
TIME_LIMIT = 60
SHORTEST = 5
#: A quarter of the CPU hour the strategy host allows a strategy that runs all day.
LONGEST = 900
CODE_CHARS = 20_000
#: What a run may write to stdout and stderr together before it is stopped.
OUTPUT_BYTES = 1_000_000
#: What is kept and delivered of its output: a Telegram message holds 4096.
SHOWN_OUTPUT = 4000
SHOWN_ERRORS = 1000
#: The strategy host's memory limit, read from the same setting.
MEMORY_MB = int(os.getenv("STRATEGY_MEMORY_LIMIT_MB", "1024") or 1024)
FILES_OPEN = 256
PROCESSES = 256
POLL_SECONDS = 0.1
MEMORY_EVERY_SECONDS = 0.5
KILL_WAIT_SECONDS = 5.0

PASSED_ENV = (
    "PATH",
    "SYSTEMROOT",
    "SYSTEMDRIVE",
    "WINDIR",
    "COMSPEC",
    "PATHEXT",
    "LANG",
    "LC_ALL",
    "TZ",
    "HTTP_PROXY",
    "HTTPS_PROXY",
    "NO_PROXY",
    "http_proxy",
    "https_proxy",
    "no_proxy",
    "SSL_CERT_FILE",
    "SSL_CERT_DIR",
    "REQUESTS_CA_BUNDLE",
)

INPUT_FILE = "input.json"
SCRIPT_FILE = "routine.py"

CHILD_BOOTSTRAP = """
import runpy, sys
script, seconds, megabytes, files, processes = sys.argv[1], *map(int, sys.argv[2:6])
try:
    import resource
except ImportError:
    resource = None
if resource is not None:
    wanted = (
        ("RLIMIT_AS", megabytes * 1024 * 1024),
        ("RLIMIT_CPU", seconds),
        ("RLIMIT_NOFILE", files),
        ("RLIMIT_NPROC", processes),
    )
    for name, value in wanted:
        limit = getattr(resource, name, None)
        if limit is None:
            continue
        try:
            hard = resource.getrlimit(limit)[1]
            if hard != resource.RLIM_INFINITY:
                value = min(value, hard)
            resource.setrlimit(limit, (value, hard))
        except (ValueError, OSError):
            pass
sys.argv = [script]
runpy.run_path(script, run_name="__main__")
"""

STOPPED_FOR_TIME = "time"
STOPPED_FOR_OUTPUT = "output"
STOPPED_FOR_MEMORY = "memory"
NOT_STARTED = "Its Python process could not start."

_live: set[subprocess.Popen[bytes]] = set()
_live_lock = threading.Lock()


class CodeRefusal(ValueError):
    """Code or a time limit a routine cannot keep; the message says why."""


def checked_code(raw: Any) -> str:
    """A routine's Python as sent, once it compiles.

    Raises:
        CodeRefusal: It is empty, too long, or does not compile; a syntax
            error names its line.
    """
    if not isinstance(raw, str) or not raw.strip():
        raise CodeRefusal("A code routine needs its Python code.")
    if len(raw) > CODE_CHARS:
        raise CodeRefusal(f"A routine's code is at most {CODE_CHARS:,} characters.")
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
    """

    exit_code: int | None
    output: str
    errors: str
    seconds: float
    stopped: str = ""
    limit: int = TIME_LIMIT
    not_started: str = ""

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


def run(
    code: str,
    *,
    seconds: int,
    env: Mapping[str, str],
    given: Mapping[str, Any],
) -> Outcome:
    """Run ``code`` to its end or its limit; blocks the caller until then.

    Args:
        code: The script, already checked.
        seconds: Its time limit.
        env: What its environment adds to :data:`PASSED_ENV`.
        given: What the run hands the script, written as JSON to the file
            ``OPENALGO_ROUTINE_INPUT`` names.
    """
    folder = Path(tempfile.mkdtemp(prefix="openalgo-routine-"))
    started = time.monotonic()
    try:
        (folder / SCRIPT_FILE).write_text(code, encoding="utf-8")
        (folder / INPUT_FILE).write_text(json.dumps(dict(given), default=str), encoding="utf-8")
        with (
            (folder / "stdout.txt").open("wb") as out,
            (folder / "stderr.txt").open("wb") as err,
        ):
            process = _spawn(folder, seconds, _environment(folder, env), out, err)
        if process is None:
            return Outcome(None, "", "", 0.0, limit=seconds, not_started=NOT_STARTED)
        stopped = _watch(process, folder, started + seconds)
        return Outcome(
            exit_code=process.returncode,
            output=_shown(_read(folder / "stdout.txt"), SHOWN_OUTPUT),
            errors=_read(folder / "stderr.txt")[-SHOWN_ERRORS:].strip(),
            seconds=time.monotonic() - started,
            stopped=stopped,
            limit=seconds,
        )
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def _environment(folder: Path, added: Mapping[str, str]) -> dict[str, str]:
    env = {name: os.environ[name] for name in PASSED_ENV if name in os.environ}
    env.update(
        {
            "TEMP": str(folder),
            "TMP": str(folder),
            "TMPDIR": str(folder),
            "HOME": str(folder),
            "USERPROFILE": str(folder),
            "OPENALGO_ROUTINE_INPUT": str(folder / INPUT_FILE),
        }
    )
    env.update(added)
    return env


def _spawn(
    folder: Path, seconds: int, env: dict[str, str], out: Any, err: Any
) -> subprocess.Popen[bytes] | None:
    command = [
        sys.executable,
        "-I",
        "-u",
        "-X",
        "utf8",
        "-c",
        CHILD_BOOTSTRAP,
        str(folder / SCRIPT_FILE),
        str(seconds),
        str(MEMORY_MB),
        str(FILES_OPEN),
        str(PROCESSES),
    ]
    extra: dict[str, Any] = {}
    if IS_WINDOWS:
        extra["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW
    else:
        extra["start_new_session"] = True
    try:
        process = subprocess.Popen(
            command,
            cwd=folder,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=out,
            stderr=err,
            **extra,
        )
    except OSError:
        logger.exception("Could not start a routine's Python")
        return None
    with _live_lock:
        _live.add(process)
    return process


def _watch(process: subprocess.Popen[bytes], folder: Path, deadline: float) -> str:
    """Wait for the run to end, polling; kill its tree when it passes a limit. Why it was stopped."""
    stopped = ""
    weighed = 0.0
    try:
        while process.poll() is None:
            now = time.monotonic()
            if now >= deadline:
                stopped = STOPPED_FOR_TIME
            elif _written(folder) > OUTPUT_BYTES:
                stopped = STOPPED_FOR_OUTPUT
            elif now - weighed >= MEMORY_EVERY_SECONDS:
                weighed = now
                if _memory_mb(process.pid) > MEMORY_MB:
                    stopped = STOPPED_FOR_MEMORY
            if stopped:
                kill_tree(process)
                break
            time.sleep(POLL_SECONDS)
    finally:
        with _live_lock:
            _live.discard(process)
    return stopped


def _written(folder: Path) -> int:
    total = 0
    for name in ("stdout.txt", "stderr.txt"):
        try:
            total += (folder / name).stat().st_size
        except OSError:
            continue
    return total


def _memory_mb(pid: int) -> float:
    try:
        parent = psutil.Process(pid)
        family = [parent, *parent.children(recursive=True)]
    except psutil.Error:
        return 0.0
    total = 0
    for member in family:
        try:
            total += member.memory_info().rss
        except psutil.Error:
            continue
    return total / (1024 * 1024)


def kill_tree(process: subprocess.Popen[bytes]) -> bool:
    """Kill a run and every process it started; True once it is gone."""
    try:
        family = psutil.Process(process.pid).children(recursive=True)
    except psutil.Error:
        family = []
    if sys.platform != "win32":
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except OSError:
            logger.debug("The process group of %s was already gone", process.pid)
    for member in family:
        try:
            member.kill()
        except psutil.Error:
            continue
    try:
        process.kill()
    except OSError:
        logger.debug("Process %s was already gone", process.pid)
    deadline = time.monotonic() + KILL_WAIT_SECONDS
    while process.poll() is None and time.monotonic() < deadline:
        time.sleep(POLL_SECONDS)
    return process.poll() is not None


def stop_all() -> None:
    """Kill every run still going, as OpenAlgo stops."""
    with _live_lock:
        running = list(_live)
    for process in running:
        kill_tree(process)


def _read(path: Path) -> str:
    try:
        with path.open("rb") as handle:
            text = handle.read(OUTPUT_BYTES).decode("utf-8", errors="replace")
    except OSError:
        return ""
    return text.replace("\r\n", "\n")


def _shown(text: str, limit: int) -> str:
    text = text.rstrip()
    if len(text) <= limit:
        return text
    return f"{text[:limit].rstrip()}\n(cut: it printed {len(text):,} characters)"
