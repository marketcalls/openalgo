"""A child process and everything it starts, held so they can be killed together.

A routine's Python (``routine_code``) and a bot's command (``commands.runner``)
both run this way. On Windows the first process starts suspended
(:data:`CREATE_SUSPENDED`) and runs only once it is in a Job Object that kills
all it holds when ended and lets it run at most a given number of processes at
once. Elsewhere it leads a session of its own whose process group is killed,
while its first process is still unreaped where the OS can wait without
reaping (``os.waitid``, which Python 3.12 lacks on macOS) so the group's id
cannot have passed to another, and so is every descendant seen while it ran
and every process of the user whose environment carries the run's marker,
which finds one that left the session.

SECURITY: code that clears its environment and leaves the session between two
polls escapes this, as code that asks another service to start a process
(WMI, cron, systemd) escapes a Job Object: a known open risk of everything run
this way.
"""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import time
from collections.abc import Callable

import psutil

from utils.logging import get_logger

logger = get_logger(__name__)

KILL_WAIT_SECONDS = 5.0
POLL_SECONDS = 0.1


class ProcessTree:
    """A process and every process it starts, killed together.

    Args:
        process: The first process, started suspended on Windows and as the
            leader of a new session elsewhere.
        marker: The random value its environment carries under ``marker_env``.
        marker_env: The environment variable the marker is in.
        job: Its Job Object on Windows (:func:`job_for`), None elsewhere.
    """

    def __init__(
        self,
        process: subprocess.Popen[bytes],
        marker: str,
        marker_env: str,
        job: int | None,
    ) -> None:
        self.process = process
        self.marker = marker
        self.marker_env = marker_env
        self.job = job
        self.held = sys.platform != "win32" or self.job is not None
        self.seen: dict[int, psutil.Process] = {}

    def resume(self) -> bool:
        """Let its first process run, started suspended on Windows until it is in its job.

        False when it could not be resumed: the run is killed then, rather than
        held suspended until its time limit.
        """
        if sys.platform != "win32":
            return True
        try:
            psutil.Process(self.process.pid).resume()
        except psutil.Error:
            logger.warning("Could not resume process %s", self.process.pid)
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
            end_job(self.job)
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
        for member in [*family, *self.seen.values(), *marked(self.marker_env, self.marker)]:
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


def user_tasks() -> int:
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


def marked(marker_env: str, marker: str) -> list[psutil.Process]:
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
            if process.environ().get(marker_env) == marker:
                found.append(process)
        except psutil.Error:
            continue
    return found


#: The ``creationflags`` that start a process in a new group with no window,
#: suspended until it is in its job; zero elsewhere, where a new session is used.
SPAWN_FLAGS = 0

job_for: Callable[[int, int, int | None], int | None]
end_job: Callable[[int], None]

if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes

    CREATE_SUSPENDED = 0x00000004
    SPAWN_FLAGS = (
        subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW | CREATE_SUSPENDED
    )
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

    def _windows_job_for(pid: int, processes: int, memory_bytes: int | None = None) -> int | None:
        """A Job Object holding process ``pid``, which kills all it holds when closed, lets
        it run at most ``processes`` at once and, with ``memory_bytes``, commit at most
        that much memory together; None when not made."""
        job = _kernel32.CreateJobObjectW(None, None)
        if not job:
            logger.warning("Could not make a Job Object for process %s", pid)
            return None
        limits = _ExtendedLimits()
        flags = _JOB_KILL_ON_CLOSE | _JOB_ACTIVE_PROCESSES
        if memory_bytes is not None:
            flags |= _JOB_MEMORY
            limits.JobMemoryLimit = memory_bytes
        limits.BasicLimitInformation.LimitFlags = flags
        limits.BasicLimitInformation.ActiveProcessLimit = processes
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
                "Could not put process %s in a Job Object (error %s)", pid, ctypes.get_last_error()
            )
            _kernel32.CloseHandle(job)
            return None
        return int(job)

    def _windows_end_job(job: int) -> None:
        _kernel32.TerminateJobObject(job, 1)
        _kernel32.CloseHandle(job)

    job_for = _windows_job_for
    end_job = _windows_end_job

else:
    CREATE_SUSPENDED = 0

    def _no_job(pid: int, processes: int, memory_bytes: int | None = None) -> int | None:
        return None

    def _no_end(job: int) -> None:
        return None

    job_for = _no_job
    end_job = _no_end
