"""Single-instance guard for the Nifty Two Options runner.

The runner is started in its own process group so it survives the server that
started it. The service used to know it only through an in-memory ``Popen``, so
a hard crash or a Ctrl+C on the development server left a runner placing orders
while the page said "not running" and Start spawned a second copy.

The guard is an OS-level exclusive lock on a file beside the state file. The
kernel releases it when the process dies, so a stale pid can never block a new
run, and a pid alone is never trusted: liveness is the lock, and the number in
the file only tells a person which process to look at. Both the runner (which
claims it for its lifetime) and the server (which probes it) use this module,
so they agree on one file whatever the working directory is.
"""

from __future__ import annotations

import os
import platform
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
LOCK_FILE = PROJECT_ROOT / "strategies" / "nifty_options_runner.lock"

_IS_WINDOWS = platform.system().lower() == "windows"

# The claimed handle, kept for the life of the process. Closing it, or letting
# it be collected, would release the lock this module exists to hold.
_HELD = None


def _open():
    """Open the lock file without truncating it, creating it if absent."""
    LOCK_FILE.parent.mkdir(parents=True, exist_ok=True)
    flags = os.O_RDWR | os.O_CREAT | getattr(os, "O_BINARY", 0)
    return os.fdopen(os.open(LOCK_FILE, flags, 0o600), "r+b")


def _lock(handle) -> bool:
    try:
        if _IS_WINDOWS:
            import msvcrt

            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except OSError:
        return False


def _unlock(handle) -> None:
    try:
        if _IS_WINDOWS:
            import msvcrt

            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
    except OSError:
        pass


def _ready(handle) -> None:
    """Give the lock a byte to sit on. Windows cannot lock past EOF.

    Byte 0 is the lock itself; the pid lives from byte 1 so a probe can read it
    while the holder keeps byte 0 locked. Windows byte-range locks are
    mandatory, so a pid written in the locked byte could never be read.
    """
    handle.seek(0, os.SEEK_END)
    if handle.tell() == 0:
        try:
            handle.write(b"\n")
            handle.flush()
        except OSError:
            # A holder that is between locking byte 0 and writing its pid.
            pass


def claim() -> int | None:
    """Take the runner lock for this process, returning its pid or None.

    The handle stays open in this module until :func:`release` or the process
    exits; the OS releases the lock either way.
    """
    global _HELD
    if _HELD is not None:
        return os.getpid()
    try:
        handle = _open()  # noqa: SIM115 - held for the process lifetime
    except OSError:
        return None
    try:
        _ready(handle)
        if not _lock(handle):
            handle.close()
            return None
        handle.seek(0)
        handle.truncate(1)
        handle.seek(1)
        handle.write(str(os.getpid()).encode("ascii"))
        handle.flush()
    except OSError:
        handle.close()
        return None
    _HELD = handle
    return os.getpid()


def release() -> None:
    """Let go of the lock, if this process holds it."""
    global _HELD
    handle = _HELD
    _HELD = None
    if handle is None:
        return
    _unlock(handle)
    try:
        handle.close()
    except OSError:
        pass


def probe() -> tuple[bool, int | None]:
    """Whether a runner holds the lock, and the pid it wrote if readable.

    A free lock is claimed and released at once, so this never leaves it held.
    The file itself is kept: it is the lock's name, and removing it while
    another process is about to open it would split the guard in two.
    """
    try:
        handle = _open()
    except OSError:
        return False, None
    try:
        _ready(handle)
        if _lock(handle):
            _unlock(handle)
            return False, None
        handle.seek(1)
        raw = handle.read(32).decode("ascii", "replace").strip()
        return True, int(raw) if raw.isdigit() else None
    except OSError:
        return True, None
    finally:
        handle.close()
