"""The Linux sandbox an API model's commands run in: bubblewrap with OpenAlgo's folder hidden.

On Linux with a working ``bwrap``, a command runs in its own PID, IPC and UTS
namespaces, dies with OpenAlgo, sees the machine's files read-only, OpenAlgo's
folder and ``/tmp`` as empty folders, and its working folder as the one place
it may write. The network is the host's.

The sandbox is used only after its self-check passed (:func:`status`): a probe
run inside the same bwrap line a command gets must not see OpenAlgo's folder,
its ``.env`` or a canary file in it, and must write its working folder. A failed self-check refuses every
command on this machine (``refusing``) rather than running it unconfined while
the setting says it is hidden.

Everywhere else (Windows, macOS, Linux without bwrap, Docker's default seccomp
profile, which refuses user namespaces) the state is ``off`` and the setting
says OpenAlgo's folder cannot be hidden.
"""

from __future__ import annotations

import os
import secrets
import shutil
import sys
import tempfile
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from utils import real_threading, runtime
from utils.logging import get_logger

logger = get_logger(__name__)

_subprocess = runtime.original("subprocess")

PROJECT_ROOT = Path(__file__).resolve().parents[3]

ON = "on"
OFF = "off"
REFUSING = "refusing"
CHECKING = "checking"

NOT_LINUX = "not_linux"
NO_BWRAP = "no_bwrap"
USERNS_REFUSED = "userns_refused"
SELF_CHECK_FAILED = "self_check_failed"

PROBE_SECONDS = 10.0
CANARY_FILE = ".openalgo-sandbox-canary"
PASSED = "sandbox-probe-passed"


@dataclass(frozen=True)
class Status:
    """Whether commands run in the sandbox here.

    Attributes:
        state: :data:`ON`, :data:`OFF`, :data:`REFUSING` or :data:`CHECKING`.
        reason: Why it is not on, one of the reason constants; None when on.
        bwrap: The bubblewrap program, when one was found.
    """

    state: str
    reason: str | None = None
    bwrap: str | None = None


_lock = real_threading.Lock()
_status: Status | None = None
_checking = False
_checked = real_threading.Event()


def hidden_paths() -> list[str]:
    """The folders a command must not see: OpenAlgo's, and its database's when elsewhere."""
    paths = [str(PROJECT_ROOT)]
    url = os.environ.get("DATABASE_URL", "")
    prefix = "sqlite:///"
    if url.startswith(prefix):
        folder = str(Path(url[len(prefix) :]).resolve().parent)
        if not folder.startswith(str(PROJECT_ROOT)) and folder not in paths:
            paths.append(folder)
    return paths


def wrap(bwrap: str, folder: str, line: Sequence[str], hidden: Sequence[str]) -> list[str]:
    """``line`` as it runs inside the sandbox, in ``folder``."""
    args = [
        bwrap,
        "--die-with-parent",
        "--new-session",
        "--unshare-pid",
        "--unshare-ipc",
        "--unshare-uts",
        "--ro-bind",
        "/",
        "/",
        "--dev",
        "/dev",
        "--proc",
        "/proc",
        "--tmpfs",
        "/tmp",
    ]
    for path in hidden:
        args += ["--tmpfs", path]
    args += ["--bind", folder, folder, "--chdir", folder, "--", *line]
    return args


def _detect() -> Status:
    if not sys.platform.startswith("linux"):
        return Status(OFF, NOT_LINUX)
    bwrap = shutil.which("bwrap")
    if bwrap is None:
        return Status(OFF, NO_BWRAP)
    try:
        probe = _subprocess.run(
            [bwrap, "--ro-bind", "/", "/", "--unshare-pid", "--die-with-parent", "/bin/true"],
            stdin=_subprocess.DEVNULL,
            stdout=_subprocess.DEVNULL,
            stderr=_subprocess.DEVNULL,
            timeout=PROBE_SECONDS,
            check=False,
        )
    except (OSError, _subprocess.TimeoutExpired):
        return Status(REFUSING, USERNS_REFUSED, bwrap)
    if probe.returncode != 0:
        return Status(REFUSING, USERNS_REFUSED, bwrap)
    return _self_check(bwrap)


PROBE_SCRIPT = (
    'root="$1"; work="$2"; '
    '[ -e "$root/app.py" ] && echo seen-root; '
    '[ -e "$root/.env" ] && echo seen-env; '
    f'[ -e "$root/{CANARY_FILE}" ] && echo seen-canary; '
    f'echo probe > "$work/probe" || echo no-write; echo {PASSED}'
)


def _self_check(bwrap: str) -> Status:
    """Run the probe in the sandbox a command would get; :data:`ON` only when it saw nothing."""
    canary = PROJECT_ROOT / CANARY_FILE
    work = Path(tempfile.mkdtemp(prefix="openalgo-sandbox-check-"))
    try:
        canary.write_text(secrets.token_hex(8), encoding="utf-8")
        line = wrap(
            bwrap,
            str(work),
            ["/bin/sh", "-c", PROBE_SCRIPT, "probe", str(PROJECT_ROOT), str(work)],
            hidden_paths(),
        )
        result = _subprocess.run(
            line,
            stdin=_subprocess.DEVNULL,
            capture_output=True,
            timeout=PROBE_SECONDS,
            env={"PATH": "/usr/bin:/bin"},
            check=False,
        )
        said = result.stdout.decode("utf-8", errors="replace").split()
        wrote = (work / "probe").is_file()
    except (OSError, _subprocess.TimeoutExpired):
        logger.exception("The command sandbox's self-check could not run")
        return Status(REFUSING, SELF_CHECK_FAILED, bwrap)
    finally:
        canary.unlink(missing_ok=True)
        shutil.rmtree(work, ignore_errors=True)
    if said != [PASSED] or not wrote:
        logger.warning("The command sandbox's self-check failed: %s", said)
        return Status(REFUSING, SELF_CHECK_FAILED, bwrap)
    return Status(ON, None, bwrap)


def _run_check() -> None:
    global _status, _checking
    try:
        found = _detect()
    except Exception:
        logger.exception("Could not check the command sandbox")
        found = Status(REFUSING, SELF_CHECK_FAILED)
    with _lock:
        _status = found
        _checking = False
    _checked.set()


def status() -> Status:
    """Whether commands run in the sandbox; never blocks.

    The first call on Linux starts the self-check on a real thread and answers
    :data:`CHECKING` until it ends.
    """
    global _checking
    with _lock:
        if _status is not None:
            return _status
        if not sys.platform.startswith("linux"):
            return Status(OFF, NOT_LINUX)
        start = not _checking
        _checking = True
    if start:
        real_threading.Thread(target=_run_check, name="command-sandbox-check", daemon=True).start()
    return Status(CHECKING)


def ready(timeout: float = PROBE_SECONDS * 3) -> Status:
    """The checked status, waiting for the self-check; call from a real thread only."""
    first = status()
    if first.state != CHECKING:
        return first
    if not real_threading.wait_for(_checked, timeout):
        return Status(REFUSING, SELF_CHECK_FAILED)
    return status()


def reset_for_tests() -> None:
    """Forget the checked status."""
    global _status, _checking
    with _lock:
        _status = None
        _checking = False
    _checked.clear()
