"""Windows AppContainers: a process that reads, writes and connects only where it is let in.

An engine whose program must not read outside its own folders runs in an
AppContainer of its own. Windows then lets it open a file only where the
file's access list names the container's SID, or a capability SID the
container holds, or ``ALL APPLICATION PACKAGES`` (the system's own files). It
cannot reach loopback addresses outside its container, nor the local network
without ``privateNetworkClientServer``, which it is never given.

OpenAlgo makes one container per working folder (:func:`container_name`), so
one conversation's process cannot open another's folder, and one capability
SID per engine (:func:`capability_sid`) for the program folders every one of
them reads. None of this needs administrator rights.

Everything here exists on Windows only; elsewhere it raises ``OSError``.
"""

from __future__ import annotations

import hashlib
import os
import secrets
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

INTERNET_CLIENT = "S-1-15-3-1"
#: Read and run, for a program's folder.
READ = 0x1200A9
#: Read, write and delete inside, for a working folder.
MODIFY = 0x1301BF
#: The longest name ``CreateAppContainerProfile`` takes.
MAX_NAME = 64


def container_name(kind: str, folder: Path) -> str:
    """The container ``kind``'s process for ``folder`` runs in: the same for the
    same folder, another for any other."""
    digest = hashlib.sha256(os.path.normcase(os.path.abspath(folder)).encode("utf-8"))
    name = f"OpenAlgo.{kind.replace('_', '-')}.{digest.hexdigest()[:32]}"
    if len(name) > MAX_NAME:
        raise ValueError("container name too long")
    return name


@dataclass(frozen=True)
class Desktop:
    """A window station and desktop of the container's own (:func:`own_desktop`):
    ``name`` for :func:`start`, and the handles to close once its processes end."""

    name: str
    station: int
    desktop: int


@dataclass(frozen=True)
class Box:
    """Where :func:`start` runs a process: the container's SID, the capability
    SIDs it holds beside ``internetClient``, the job from :func:`new_job`, and
    the desktop from :func:`own_desktop`, if any."""

    container: str
    capabilities: tuple[str, ...]
    job: int
    desktop: Desktop | None = None


@dataclass(frozen=True)
class Started:
    """A process started in a container: its handle and id. Close the handle with
    :func:`close_handle`."""

    handle: int
    pid: int


if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes

    _HRESULT_ALREADY_EXISTS = 0x800700B7 - (1 << 32)
    _SE_FILE_OBJECT = 1
    _DACL_SECURITY_INFORMATION = 0x00000004
    _GRANT_ACCESS = 1
    _REVOKE_ACCESS = 4
    _SUB_CONTAINERS_AND_OBJECTS_INHERIT = 3
    _TRUSTEE_IS_SID = 0
    _TRUSTEE_IS_UNKNOWN = 0
    _SE_GROUP_ENABLED = 0x4
    _PROC_THREAD_ATTRIBUTE_HANDLE_LIST = 0x00020002
    _PROC_THREAD_ATTRIBUTE_SECURITY_CAPABILITIES = 0x00020009
    _PROC_THREAD_ATTRIBUTE_ALL_APPLICATION_PACKAGES_POLICY = 0x0002000F
    _ALL_APPLICATION_PACKAGES_OPT_OUT = 0x01
    _JOB_BASIC_UI_RESTRICTIONS = 4
    #: Handles, both clipboards, system parameters, display settings, global
    #: atoms, desktops and exiting Windows.
    _JOB_UILIMIT_ALL = 0xFF
    _GENERIC_ALL = 0x10000000
    _SE_WINDOW_OBJECT = 7
    _LABEL_SECURITY_INFORMATION = 0x00000010
    _UOI_NAME = 2
    _LOW_LABEL = "S:(ML;;NW;;;LW)"
    #: Every window station right but reading its screen and exiting Windows.
    _STATION_RIGHTS = 0x37F & ~0x200 & ~0x40
    _STATION_OPEN = 0x37F | 0x00020000 | 0x00040000 | 0x00080000
    _EXTENDED_STARTUPINFO_PRESENT = 0x00080000
    _CREATE_UNICODE_ENVIRONMENT = 0x00000400
    _CREATE_SUSPENDED = 0x00000004
    _CREATE_NO_WINDOW = 0x08000000
    _STARTF_USESTDHANDLES = 0x00000100
    _INFINITE = 0xFFFFFFFF
    _WAIT_OBJECT_0 = 0
    _JOB_EXTENDED_LIMITS = 9
    _JOB_KILL_ON_CLOSE = 0x00002000
    _JOB_ACTIVE_PROCESS = 0x00000008
    _JOB_DIE_ON_UNHANDLED_EXCEPTION = 0x00000400
    _PIPE_ACCESS_DUPLEX = 0x00000003
    _FILE_FLAG_FIRST_PIPE_INSTANCE = 0x00080000
    _PIPE_REJECT_REMOTE_CLIENTS = 0x00000008
    _PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    _TOKEN_QUERY = 0x0008
    _TOKEN_APP_CONTAINER_SID = 31
    _ERROR_PIPE_CONNECTED = 535
    _SDDL_REVISION_1 = 1
    _INVALID_HANDLE = wintypes.HANDLE(-1).value

    _userenv = ctypes.WinDLL("userenv")
    _user32 = ctypes.WinDLL("user32", use_last_error=True)
    _advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _kernelbase = ctypes.WinDLL("kernelbase", use_last_error=True)
    _PSID = ctypes.c_void_p

    class _SidAndAttributes(ctypes.Structure):
        _fields_ = (("Sid", _PSID), ("Attributes", wintypes.DWORD))

    class _SecurityCapabilities(ctypes.Structure):
        _fields_ = (
            ("AppContainerSid", _PSID),
            ("Capabilities", ctypes.POINTER(_SidAndAttributes)),
            ("CapabilityCount", wintypes.DWORD),
            ("Reserved", wintypes.DWORD),
        )

    class _Trustee(ctypes.Structure):
        _fields_ = (
            ("pMultipleTrustee", ctypes.c_void_p),
            ("MultipleTrusteeOperation", ctypes.c_int),
            ("TrusteeForm", ctypes.c_int),
            ("TrusteeType", ctypes.c_int),
            ("ptstrName", ctypes.c_void_p),
        )

    class _ExplicitAccess(ctypes.Structure):
        _fields_ = (
            ("grfAccessPermissions", wintypes.DWORD),
            ("grfAccessMode", ctypes.c_int),
            ("grfInheritance", wintypes.DWORD),
            ("Trustee", _Trustee),
        )

    class _StartupInfo(ctypes.Structure):
        _fields_ = (
            ("cb", wintypes.DWORD),
            ("lpReserved", wintypes.LPWSTR),
            ("lpDesktop", wintypes.LPWSTR),
            ("lpTitle", wintypes.LPWSTR),
            ("dwX", wintypes.DWORD),
            ("dwY", wintypes.DWORD),
            ("dwXSize", wintypes.DWORD),
            ("dwYSize", wintypes.DWORD),
            ("dwXCountChars", wintypes.DWORD),
            ("dwYCountChars", wintypes.DWORD),
            ("dwFillAttribute", wintypes.DWORD),
            ("dwFlags", wintypes.DWORD),
            ("wShowWindow", wintypes.WORD),
            ("cbReserved2", wintypes.WORD),
            ("lpReserved2", ctypes.c_void_p),
            ("hStdInput", wintypes.HANDLE),
            ("hStdOutput", wintypes.HANDLE),
            ("hStdError", wintypes.HANDLE),
        )

    class _StartupInfoEx(ctypes.Structure):
        _fields_ = (("StartupInfo", _StartupInfo), ("lpAttributeList", ctypes.c_void_p))

    class _ProcessInformation(ctypes.Structure):
        _fields_ = (
            ("hProcess", wintypes.HANDLE),
            ("hThread", wintypes.HANDLE),
            ("dwProcessId", wintypes.DWORD),
            ("dwThreadId", wintypes.DWORD),
        )

    class _SecurityAttributes(ctypes.Structure):
        _fields_ = (
            ("nLength", wintypes.DWORD),
            ("lpSecurityDescriptor", ctypes.c_void_p),
            ("bInheritHandle", wintypes.BOOL),
        )

    class _IoCounters(ctypes.Structure):
        _fields_ = tuple((name, ctypes.c_ulonglong) for name in ("r", "w", "o", "rb", "wb", "ob"))

    class _BasicLimits(ctypes.Structure):
        _fields_ = (
            ("PerProcessUserTimeLimit", ctypes.c_longlong),
            ("PerJobUserTimeLimit", ctypes.c_longlong),
            ("LimitFlags", wintypes.DWORD),
            ("MinimumWorkingSetSize", ctypes.c_size_t),
            ("MaximumWorkingSetSize", ctypes.c_size_t),
            ("ActiveProcessLimit", wintypes.DWORD),
            ("Affinity", ctypes.c_size_t),
            ("PriorityClass", wintypes.DWORD),
            ("SchedulingClass", wintypes.DWORD),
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

    _userenv.CreateAppContainerProfile.restype = ctypes.c_long
    _userenv.CreateAppContainerProfile.argtypes = (
        wintypes.LPCWSTR,
        wintypes.LPCWSTR,
        wintypes.LPCWSTR,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(_PSID),
    )
    _userenv.DeriveAppContainerSidFromAppContainerName.restype = ctypes.c_long
    _userenv.DeriveAppContainerSidFromAppContainerName.argtypes = (
        wintypes.LPCWSTR,
        ctypes.POINTER(_PSID),
    )
    _userenv.DeleteAppContainerProfile.restype = ctypes.c_long
    _userenv.DeleteAppContainerProfile.argtypes = (wintypes.LPCWSTR,)
    _kernelbase.DeriveCapabilitySidsFromName.restype = wintypes.BOOL
    _kernelbase.DeriveCapabilitySidsFromName.argtypes = (
        wintypes.LPCWSTR,
        ctypes.POINTER(ctypes.POINTER(_PSID)),
        ctypes.POINTER(wintypes.DWORD),
        ctypes.POINTER(ctypes.POINTER(_PSID)),
        ctypes.POINTER(wintypes.DWORD),
    )
    _advapi32.FreeSid.restype = ctypes.c_void_p
    _advapi32.FreeSid.argtypes = (_PSID,)
    _advapi32.ConvertSidToStringSidW.restype = wintypes.BOOL
    _advapi32.ConvertSidToStringSidW.argtypes = (_PSID, ctypes.POINTER(wintypes.LPWSTR))
    _advapi32.ConvertStringSidToSidW.restype = wintypes.BOOL
    _advapi32.ConvertStringSidToSidW.argtypes = (wintypes.LPCWSTR, ctypes.POINTER(_PSID))
    _advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW.restype = wintypes.BOOL
    _advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW.argtypes = (
        wintypes.LPCWSTR,
        wintypes.DWORD,
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.c_void_p,
    )
    _advapi32.GetNamedSecurityInfoW.restype = wintypes.DWORD
    _advapi32.GetNamedSecurityInfoW.argtypes = (
        wintypes.LPCWSTR,
        ctypes.c_int,
        wintypes.DWORD,
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.c_void_p,
        ctypes.POINTER(ctypes.c_void_p),
    )
    _advapi32.SetNamedSecurityInfoW.restype = wintypes.DWORD
    _advapi32.SetNamedSecurityInfoW.argtypes = (
        wintypes.LPWSTR,
        ctypes.c_int,
        wintypes.DWORD,
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_void_p,
    )
    _advapi32.SetEntriesInAclW.restype = wintypes.DWORD
    _advapi32.SetEntriesInAclW.argtypes = (
        wintypes.ULONG,
        ctypes.POINTER(_ExplicitAccess),
        ctypes.c_void_p,
        ctypes.POINTER(ctypes.c_void_p),
    )
    _advapi32.OpenProcessToken.restype = wintypes.BOOL
    _advapi32.OpenProcessToken.argtypes = (
        wintypes.HANDLE,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.HANDLE),
    )
    _advapi32.GetTokenInformation.restype = wintypes.BOOL
    _advapi32.GetTokenInformation.argtypes = (
        wintypes.HANDLE,
        ctypes.c_int,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
    )
    _kernel32.LocalFree.restype = ctypes.c_void_p
    _kernel32.LocalFree.argtypes = (ctypes.c_void_p,)
    _kernel32.CloseHandle.restype = wintypes.BOOL
    _kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
    _kernel32.InitializeProcThreadAttributeList.restype = wintypes.BOOL
    _kernel32.InitializeProcThreadAttributeList.argtypes = (
        ctypes.c_void_p,
        wintypes.DWORD,
        wintypes.DWORD,
        ctypes.POINTER(ctypes.c_size_t),
    )
    _kernel32.UpdateProcThreadAttribute.restype = wintypes.BOOL
    _kernel32.UpdateProcThreadAttribute.argtypes = (
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.c_size_t,
        ctypes.c_void_p,
        ctypes.c_size_t,
        ctypes.c_void_p,
        ctypes.c_void_p,
    )
    _kernel32.DeleteProcThreadAttributeList.restype = None
    _kernel32.DeleteProcThreadAttributeList.argtypes = (ctypes.c_void_p,)
    _kernel32.CreateProcessW.restype = wintypes.BOOL
    _kernel32.CreateProcessW.argtypes = (
        wintypes.LPCWSTR,
        wintypes.LPWSTR,
        ctypes.c_void_p,
        ctypes.c_void_p,
        wintypes.BOOL,
        wintypes.DWORD,
        ctypes.c_void_p,
        wintypes.LPCWSTR,
        ctypes.POINTER(_StartupInfoEx),
        ctypes.POINTER(_ProcessInformation),
    )
    _kernel32.ResumeThread.restype = wintypes.DWORD
    _kernel32.ResumeThread.argtypes = (wintypes.HANDLE,)
    _kernel32.TerminateProcess.restype = wintypes.BOOL
    _kernel32.TerminateProcess.argtypes = (wintypes.HANDLE, wintypes.UINT)
    _kernel32.WaitForSingleObject.restype = wintypes.DWORD
    _kernel32.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
    _kernel32.GetExitCodeProcess.restype = wintypes.BOOL
    _kernel32.GetExitCodeProcess.argtypes = (wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD))
    _kernel32.CreateJobObjectW.restype = wintypes.HANDLE
    _kernel32.CreateJobObjectW.argtypes = (ctypes.c_void_p, wintypes.LPCWSTR)
    _kernel32.SetInformationJobObject.restype = wintypes.BOOL
    _kernel32.SetInformationJobObject.argtypes = (
        wintypes.HANDLE,
        ctypes.c_int,
        ctypes.c_void_p,
        wintypes.DWORD,
    )
    _user32.CreateWindowStationW.restype = wintypes.HANDLE
    _user32.CreateWindowStationW.argtypes = (
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        ctypes.c_void_p,
    )
    _user32.GetUserObjectInformationW.restype = wintypes.BOOL
    _user32.GetUserObjectInformationW.argtypes = (
        wintypes.HANDLE,
        ctypes.c_int,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
    )
    _advapi32.GetSecurityInfo.restype = wintypes.DWORD
    _advapi32.GetSecurityInfo.argtypes = (
        wintypes.HANDLE,
        ctypes.c_int,
        wintypes.DWORD,
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.c_void_p,
        ctypes.POINTER(ctypes.c_void_p),
    )
    _advapi32.SetSecurityInfo.restype = wintypes.DWORD
    _advapi32.SetSecurityInfo.argtypes = (
        wintypes.HANDLE,
        ctypes.c_int,
        wintypes.DWORD,
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_void_p,
    )
    _advapi32.GetSecurityDescriptorSacl.restype = wintypes.BOOL
    _advapi32.GetSecurityDescriptorSacl.argtypes = (
        ctypes.c_void_p,
        ctypes.POINTER(wintypes.BOOL),
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(wintypes.BOOL),
    )
    _user32.GetProcessWindowStation.restype = wintypes.HANDLE
    _user32.GetProcessWindowStation.argtypes = ()
    _user32.SetProcessWindowStation.restype = wintypes.BOOL
    _user32.SetProcessWindowStation.argtypes = (wintypes.HANDLE,)
    _user32.CreateDesktopW.restype = wintypes.HANDLE
    _user32.CreateDesktopW.argtypes = (
        wintypes.LPCWSTR,
        wintypes.LPCWSTR,
        ctypes.c_void_p,
        wintypes.DWORD,
        wintypes.DWORD,
        ctypes.c_void_p,
    )
    _user32.CloseDesktop.restype = wintypes.BOOL
    _user32.CloseDesktop.argtypes = (wintypes.HANDLE,)
    _user32.CloseWindowStation.restype = wintypes.BOOL
    _user32.CloseWindowStation.argtypes = (wintypes.HANDLE,)
    _kernel32.AssignProcessToJobObject.restype = wintypes.BOOL
    _kernel32.AssignProcessToJobObject.argtypes = (wintypes.HANDLE, wintypes.HANDLE)
    _kernel32.IsProcessInJob.restype = wintypes.BOOL
    _kernel32.IsProcessInJob.argtypes = (
        wintypes.HANDLE,
        wintypes.HANDLE,
        ctypes.POINTER(wintypes.BOOL),
    )
    _kernel32.CreateNamedPipeW.restype = wintypes.HANDLE
    _kernel32.CreateNamedPipeW.argtypes = (
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.DWORD,
        ctypes.POINTER(_SecurityAttributes),
    )
    _kernel32.ConnectNamedPipe.restype = wintypes.BOOL
    _kernel32.ConnectNamedPipe.argtypes = (wintypes.HANDLE, ctypes.c_void_p)
    _kernel32.DisconnectNamedPipe.restype = wintypes.BOOL
    _kernel32.DisconnectNamedPipe.argtypes = (wintypes.HANDLE,)
    _kernel32.GetNamedPipeClientProcessId.restype = wintypes.BOOL
    _kernel32.GetNamedPipeClientProcessId.argtypes = (
        wintypes.HANDLE,
        ctypes.POINTER(wintypes.ULONG),
    )
    _kernel32.OpenProcess.restype = wintypes.HANDLE
    _kernel32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    _kernel32.ReadFile.restype = wintypes.BOOL
    _kernel32.ReadFile.argtypes = (
        wintypes.HANDLE,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
        ctypes.c_void_p,
    )
    _kernel32.WriteFile.restype = wintypes.BOOL
    _kernel32.WriteFile.argtypes = (
        wintypes.HANDLE,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
        ctypes.c_void_p,
    )

    def _failed(call: str, code: int | None = None) -> OSError:
        error = ctypes.get_last_error() if code is None else code
        return OSError(error, f"{call} failed ({error})")

    def _hresult(call: str, result: int) -> OSError:
        return OSError(result & 0xFFFFFFFF, f"{call} failed ({result & 0xFFFFFFFF:#x})")

    def _text(sid: int | None) -> str:
        out = wintypes.LPWSTR()
        if not sid or not _advapi32.ConvertSidToStringSidW(sid, ctypes.byref(out)):
            raise _failed("ConvertSidToStringSidW")
        try:
            return str(out.value)
        finally:
            _kernel32.LocalFree(ctypes.cast(out, ctypes.c_void_p))

    def _binary(sid: str) -> ctypes.c_void_p:
        out = _PSID()
        if not _advapi32.ConvertStringSidToSidW(sid, ctypes.byref(out)):
            raise _failed("ConvertStringSidToSidW")
        return out

    def container_sid(name: str) -> str:
        """The SID of the container ``name``, made or not."""
        sid = _PSID()
        result = _userenv.DeriveAppContainerSidFromAppContainerName(name, ctypes.byref(sid))
        if result != 0:
            raise _hresult("DeriveAppContainerSidFromAppContainerName", result)
        try:
            return _text(sid.value)
        finally:
            _advapi32.FreeSid(sid)

    def create_container(name: str, display: str) -> str:
        """Make the container ``name`` unless it exists, and return its SID."""
        sid = _PSID()
        result = _userenv.CreateAppContainerProfile(
            name, display, display, None, 0, ctypes.byref(sid)
        )
        if result == _HRESULT_ALREADY_EXISTS:
            return container_sid(name)
        if result != 0:
            raise _hresult("CreateAppContainerProfile", result)
        try:
            return _text(sid.value)
        finally:
            _advapi32.FreeSid(sid)

    def delete_container(name: str) -> None:
        """Remove the container ``name`` and its own folder; one that is gone is fine."""
        result = _userenv.DeleteAppContainerProfile(name)
        if result != 0:
            raise _hresult("DeleteAppContainerProfile", result)

    def capability_sid(name: str) -> str:
        """The capability SID Windows derives from ``name``."""
        groups = ctypes.POINTER(_PSID)()
        group_count = wintypes.DWORD()
        capabilities = ctypes.POINTER(_PSID)()
        capability_count = wintypes.DWORD()
        if not _kernelbase.DeriveCapabilitySidsFromName(
            name,
            ctypes.byref(groups),
            ctypes.byref(group_count),
            ctypes.byref(capabilities),
            ctypes.byref(capability_count),
        ):
            raise _failed("DeriveCapabilitySidsFromName")
        try:
            if capability_count.value < 1:
                raise OSError("DeriveCapabilitySidsFromName gave no capability SID")
            return _text(capabilities[0])
        finally:
            for index in range(group_count.value):
                _kernel32.LocalFree(groups[index])
            for index in range(capability_count.value):
                _kernel32.LocalFree(capabilities[index])
            _kernel32.LocalFree(ctypes.cast(groups, ctypes.c_void_p))
            _kernel32.LocalFree(ctypes.cast(capabilities, ctypes.c_void_p))

    def _change(path: Path, sid: str, mode: int, rights: int) -> None:
        dacl = ctypes.c_void_p()
        descriptor = ctypes.c_void_p()
        code = _advapi32.GetNamedSecurityInfoW(
            str(path),
            _SE_FILE_OBJECT,
            _DACL_SECURITY_INFORMATION,
            None,
            None,
            ctypes.byref(dacl),
            None,
            ctypes.byref(descriptor),
        )
        if code:
            raise _failed(f"GetNamedSecurityInfoW {path}", code)
        binary = _binary(sid)
        changed = ctypes.c_void_p()
        try:
            entry = _ExplicitAccess(
                rights,
                mode,
                _SUB_CONTAINERS_AND_OBJECTS_INHERIT,
                _Trustee(None, 0, _TRUSTEE_IS_SID, _TRUSTEE_IS_UNKNOWN, binary.value),
            )
            code = _advapi32.SetEntriesInAclW(1, ctypes.byref(entry), dacl, ctypes.byref(changed))
            if code:
                raise _failed("SetEntriesInAclW", code)
            code = _advapi32.SetNamedSecurityInfoW(
                str(path), _SE_FILE_OBJECT, _DACL_SECURITY_INFORMATION, None, None, changed, None
            )
            if code:
                raise _failed(f"SetNamedSecurityInfoW {path}", code)
        finally:
            _kernel32.LocalFree(changed)
            _kernel32.LocalFree(binary)
            _kernel32.LocalFree(descriptor)

    def allow(path: Path, sid: str, rights: int) -> None:
        """Let ``sid`` into ``path`` with ``rights``, passed down to everything in it."""
        _change(path, sid, _GRANT_ACCESS, rights)

    def revoke(path: Path, sid: str) -> None:
        """Remove every entry ``path`` holds of its own for ``sid``."""
        _change(path, sid, _REVOKE_ACCESS, 0)

    def new_job(active_processes: int) -> int:
        """A job that kills its processes when its last handle closes and holds at
        most ``active_processes`` at once."""
        job = _kernel32.CreateJobObjectW(None, None)
        if not job:
            raise _failed("CreateJobObjectW")
        limits = _ExtendedLimits()
        limits.BasicLimitInformation.LimitFlags = (
            _JOB_KILL_ON_CLOSE | _JOB_ACTIVE_PROCESS | _JOB_DIE_ON_UNHANDLED_EXCEPTION
        )
        limits.BasicLimitInformation.ActiveProcessLimit = active_processes
        interface = wintypes.DWORD(_JOB_UILIMIT_ALL)
        for kind, value, size in (
            (_JOB_EXTENDED_LIMITS, ctypes.byref(limits), ctypes.sizeof(limits)),
            (_JOB_BASIC_UI_RESTRICTIONS, ctypes.byref(interface), ctypes.sizeof(interface)),
        ):
            if not _kernel32.SetInformationJobObject(job, kind, value, size):
                error = ctypes.get_last_error()
                _kernel32.CloseHandle(job)
                raise _failed("SetInformationJobObject", error)
        return int(job)

    def environment_block(values: Mapping[str, str]) -> ctypes.Array[ctypes.c_wchar]:
        """``values`` as CreateProcessW reads them, sized in UTF-16 units: a
        character beyond U+FFFF, in a user name for one, takes two."""
        block = "".join(f"{key}={value}\0" for key, value in values.items()) + "\0"
        return ctypes.create_unicode_buffer(block, len(block.encode("utf-16-le")) // 2)

    def _descriptor(sddl: str) -> ctypes.c_void_p:
        descriptor = ctypes.c_void_p()
        if not _advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW(
            sddl, _SDDL_REVISION_1, ctypes.byref(descriptor), None
        ):
            raise _failed("ConvertStringSecurityDescriptorToSecurityDescriptorW")
        return descriptor

    def _object_name(handle: int) -> str:
        buffer = ctypes.create_unicode_buffer(256)
        needed = wintypes.DWORD()
        if not _user32.GetUserObjectInformationW(
            handle, _UOI_NAME, buffer, ctypes.sizeof(buffer), ctypes.byref(needed)
        ):
            raise _failed("GetUserObjectInformationW")
        return buffer.value

    def _open_station_to(station: int, capability: str) -> None:
        """Let holders of ``capability`` connect to ``station``, at low integrity,
        without reading its screen or exiting Windows."""
        dacl = ctypes.c_void_p()
        descriptor = ctypes.c_void_p()
        code = _advapi32.GetSecurityInfo(
            station,
            _SE_WINDOW_OBJECT,
            _DACL_SECURITY_INFORMATION,
            None,
            None,
            ctypes.byref(dacl),
            None,
            ctypes.byref(descriptor),
        )
        if code:
            raise _failed("GetSecurityInfo", code)
        binary = _binary(capability)
        changed = ctypes.c_void_p()
        label = _descriptor(_LOW_LABEL)
        try:
            entry = _ExplicitAccess(
                _STATION_RIGHTS,
                _GRANT_ACCESS,
                0,
                _Trustee(None, 0, _TRUSTEE_IS_SID, _TRUSTEE_IS_UNKNOWN, binary.value),
            )
            code = _advapi32.SetEntriesInAclW(1, ctypes.byref(entry), dacl, ctypes.byref(changed))
            if code:
                raise _failed("SetEntriesInAclW", code)
            sacl = ctypes.c_void_p()
            present, defaulted = wintypes.BOOL(), wintypes.BOOL()
            if not _advapi32.GetSecurityDescriptorSacl(
                label, ctypes.byref(present), ctypes.byref(sacl), ctypes.byref(defaulted)
            ):
                raise _failed("GetSecurityDescriptorSacl")
            for information, dacl_or_none, sacl_or_none in (
                (_DACL_SECURITY_INFORMATION, changed, None),
                (_LABEL_SECURITY_INFORMATION, None, sacl),
            ):
                code = _advapi32.SetSecurityInfo(
                    station, _SE_WINDOW_OBJECT, information, None, None, dacl_or_none, sacl_or_none
                )
                if code:
                    raise _failed("SetSecurityInfo", code)
        finally:
            _kernel32.LocalFree(changed)
            _kernel32.LocalFree(binary)
            _kernel32.LocalFree(descriptor)
            _kernel32.LocalFree(label)

    def own_desktop(user: str, container: str, capability: str) -> Desktop:
        """A desktop of its own, which only ``user`` and ``container`` may open,
        on a window station apart from the trader's: a process started there
        shares no screen, input or windows with the trader's desktop.

        Windows refuses this user a named window station, so it is the logon
        session's own unnamed one, which other sandboxes of the session share;
        holders of ``capability`` are let in to it."""
        station = _user32.CreateWindowStationW(None, 0, _STATION_OPEN, None)
        if not station:
            raise _failed("CreateWindowStationW")
        try:
            _open_station_to(station, capability)
            descriptor = _descriptor(f"D:P(A;;GA;;;{user})(A;;GA;;;{container}){_LOW_LABEL}")
            try:
                attributes = _SecurityAttributes(
                    ctypes.sizeof(_SecurityAttributes), descriptor.value, False
                )
                name = f"OpenAlgo-{secrets.token_hex(8)}"
                mine = _user32.GetProcessWindowStation()
                if not _user32.SetProcessWindowStation(station):
                    raise _failed("SetProcessWindowStation")
                try:
                    desktop = _user32.CreateDesktopW(
                        name, None, None, 0, _GENERIC_ALL, ctypes.byref(attributes)
                    )
                    error = ctypes.get_last_error()
                finally:
                    _user32.SetProcessWindowStation(mine)
            finally:
                _kernel32.LocalFree(descriptor)
            if not desktop:
                raise _failed("CreateDesktopW", error)
            return Desktop(f"{_object_name(station)}\\{name}", int(station), int(desktop))
        except BaseException:
            _user32.CloseWindowStation(station)
            raise

    def close_desktop(desktop: Desktop) -> None:
        _user32.CloseDesktop(desktop.desktop)
        _user32.CloseWindowStation(desktop.station)

    def start(
        argv: Sequence[str],
        box: Box,
        *,
        env: Mapping[str, str],
        cwd: Path,
        handles: tuple[int, int, int],
        extra: tuple[int, ...] = (),
    ) -> Started:
        """Start ``argv`` in ``box`` as a less privileged app container (one that
        entries for every app package do not let in, the user's registry among
        them), with ``handles`` (stdin, stdout, stderr) as its standard streams,
        ``extra`` inherited beside them, no other handle of this process, and on
        the box's own desktop when it has one."""
        app = _binary(box.container)
        held = [_binary(sid) for sid in (INTERNET_CLIENT, *box.capabilities)]
        caps = (_SidAndAttributes * len(held))(
            *(_SidAndAttributes(sid.value, _SE_GROUP_ENABLED) for sid in held)
        )
        security = _SecurityCapabilities(app.value, caps, len(held), 0)
        passed = sorted({*handles, *extra})
        inherited = (wintypes.HANDLE * len(passed))(*passed)
        opt_out = wintypes.DWORD(_ALL_APPLICATION_PACKAGES_OPT_OUT)
        size = ctypes.c_size_t()
        _kernel32.InitializeProcThreadAttributeList(None, 3, 0, ctypes.byref(size))
        attributes = ctypes.create_string_buffer(size.value)
        if not _kernel32.InitializeProcThreadAttributeList(attributes, 3, 0, ctypes.byref(size)):
            raise _failed("InitializeProcThreadAttributeList")
        try:
            for attribute, value, length in (
                (
                    _PROC_THREAD_ATTRIBUTE_SECURITY_CAPABILITIES,
                    ctypes.byref(security),
                    ctypes.sizeof(security),
                ),
                (_PROC_THREAD_ATTRIBUTE_HANDLE_LIST, inherited, ctypes.sizeof(inherited)),
                (
                    _PROC_THREAD_ATTRIBUTE_ALL_APPLICATION_PACKAGES_POLICY,
                    ctypes.byref(opt_out),
                    ctypes.sizeof(opt_out),
                ),
            ):
                if not _kernel32.UpdateProcThreadAttribute(
                    attributes, 0, attribute, value, length, None, None
                ):
                    raise _failed("UpdateProcThreadAttribute")
            info = _StartupInfoEx()
            info.StartupInfo.cb = ctypes.sizeof(_StartupInfoEx)
            if box.desktop is not None:
                info.StartupInfo.lpDesktop = box.desktop.name
            info.StartupInfo.dwFlags = _STARTF_USESTDHANDLES
            info.StartupInfo.hStdInput, info.StartupInfo.hStdOutput, info.StartupInfo.hStdError = (
                handles
            )
            info.lpAttributeList = ctypes.cast(attributes, ctypes.c_void_p)
            # CreateProcessW fails with ERROR_ENVVAR_NOT_FOUND for an AppContainer
            # whose environment lacks LOCALAPPDATA: the container's own folders are
            # found from it.
            values = {"LOCALAPPDATA": os.environ.get("LOCALAPPDATA", ""), **env}
            environment = environment_block(values)
            line = ctypes.create_unicode_buffer(_command_line(argv))
            process = _ProcessInformation()
            if not _kernel32.CreateProcessW(
                argv[0],
                line,
                None,
                None,
                True,
                _EXTENDED_STARTUPINFO_PRESENT
                | _CREATE_UNICODE_ENVIRONMENT
                | _CREATE_SUSPENDED
                | _CREATE_NO_WINDOW,
                environment,
                str(cwd),
                ctypes.byref(info),
                ctypes.byref(process),
            ):
                raise _failed("CreateProcessW")
        finally:
            _kernel32.DeleteProcThreadAttributeList(attributes)
            _kernel32.LocalFree(app)
            for sid in held:
                _kernel32.LocalFree(sid)
        try:
            if not _kernel32.AssignProcessToJobObject(box.job, process.hProcess):
                error = ctypes.get_last_error()
                _kernel32.TerminateProcess(process.hProcess, 1)
                _kernel32.CloseHandle(process.hProcess)
                raise _failed("AssignProcessToJobObject", error)
            _kernel32.ResumeThread(process.hThread)
        finally:
            _kernel32.CloseHandle(process.hThread)
        return Started(int(process.hProcess), int(process.dwProcessId))

    def wait(started: Started) -> int:
        """Wait for ``started`` to end and return its exit code."""
        if _kernel32.WaitForSingleObject(started.handle, _INFINITE) != _WAIT_OBJECT_0:
            raise _failed("WaitForSingleObject")
        code = wintypes.DWORD()
        if not _kernel32.GetExitCodeProcess(started.handle, ctypes.byref(code)):
            raise _failed("GetExitCodeProcess")
        return int(code.value)

    def close_handle(handle: int) -> None:
        _kernel32.CloseHandle(handle)

    def pipe_instance(name: str, *, user: str, container: str, first: bool) -> int:
        """One instance of the pipe ``name``: only ``user`` and ``container`` may
        open it, never from another machine, and the first instance fails when
        anyone made the name before."""
        sddl = f"D:P(A;;GA;;;{user})(A;;GRGW;;;{container})S:(ML;;NW;;;LW)"
        descriptor = ctypes.c_void_p()
        if not _advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW(
            sddl, _SDDL_REVISION_1, ctypes.byref(descriptor), None
        ):
            raise _failed("ConvertStringSecurityDescriptorToSecurityDescriptorW")
        try:
            attributes = _SecurityAttributes(
                ctypes.sizeof(_SecurityAttributes), descriptor.value, False
            )
            mode = _PIPE_ACCESS_DUPLEX | (_FILE_FLAG_FIRST_PIPE_INSTANCE if first else 0)
            handle = _kernel32.CreateNamedPipeW(
                name,
                mode,
                _PIPE_REJECT_REMOTE_CLIENTS,
                PIPE_INSTANCES,
                65536,
                65536,
                0,
                ctypes.byref(attributes),
            )
        finally:
            _kernel32.LocalFree(descriptor)
        if handle in (None, 0, _INVALID_HANDLE):
            raise _failed("CreateNamedPipeW")
        return int(handle)

    def accept(handle: int) -> None:
        """Wait for a client of the pipe instance ``handle``."""
        if not _kernel32.ConnectNamedPipe(handle, None):
            error = ctypes.get_last_error()
            if error != _ERROR_PIPE_CONNECTED:
                raise _failed("ConnectNamedPipe", error)

    def client_in(handle: int, container: str, job: int) -> bool:
        """Whether the client of the pipe instance ``handle`` is a process of
        ``job`` running in the container whose SID is ``container``."""
        pid = wintypes.ULONG()
        if not _kernel32.GetNamedPipeClientProcessId(handle, ctypes.byref(pid)):
            return False
        process = _kernel32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, pid.value)
        if not process:
            return False
        try:
            inside = wintypes.BOOL()
            if not _kernel32.IsProcessInJob(process, job, ctypes.byref(inside)) or not inside:
                return False
            token = wintypes.HANDLE()
            if not _advapi32.OpenProcessToken(process, _TOKEN_QUERY, ctypes.byref(token)):
                return False
            try:
                buffer = ctypes.create_string_buffer(256)
                needed = wintypes.DWORD()
                if not _advapi32.GetTokenInformation(
                    token, _TOKEN_APP_CONTAINER_SID, buffer, len(buffer), ctypes.byref(needed)
                ):
                    return False
                sid = ctypes.cast(buffer, ctypes.POINTER(ctypes.c_void_p))[0]
                return bool(sid) and _text(sid) == container
            finally:
                _kernel32.CloseHandle(token)
        finally:
            _kernel32.CloseHandle(process)

    def read_some(handle: int, size: int) -> bytes:
        """Up to ``size`` bytes from the pipe ``handle``; empty once it is closed."""
        buffer = ctypes.create_string_buffer(size)
        got = wintypes.DWORD()
        if not _kernel32.ReadFile(handle, buffer, size, ctypes.byref(got), None):
            return b""
        return buffer.raw[: got.value]

    def write_all(handle: int, data: bytes) -> None:
        """Write ``data`` to the pipe ``handle``."""
        view = memoryview(data)
        while view:
            sent = wintypes.DWORD()
            if not _kernel32.WriteFile(
                handle, bytes(view[:65536]), min(len(view), 65536), ctypes.byref(sent), None
            ):
                raise _failed("WriteFile")
            view = view[sent.value :]

    def disconnect(handle: int) -> None:
        _kernel32.DisconnectNamedPipe(handle)
        _kernel32.CloseHandle(handle)

else:

    def _absent() -> OSError:
        return OSError("AppContainers exist only on Windows")

    def container_sid(name: str) -> str:
        raise _absent()

    def create_container(name: str, display: str) -> str:
        raise _absent()

    def delete_container(name: str) -> None:
        raise _absent()

    def capability_sid(name: str) -> str:
        raise _absent()

    def allow(path: Path, sid: str, rights: int) -> None:
        raise _absent()

    def revoke(path: Path, sid: str) -> None:
        raise _absent()

    def new_job(active_processes: int) -> int:
        raise _absent()

    def own_desktop(user: str, container: str, capability: str) -> Desktop:
        raise _absent()

    def close_desktop(desktop: Desktop) -> None:
        raise _absent()

    def start(
        argv: Sequence[str],
        box: Box,
        *,
        env: Mapping[str, str],
        cwd: Path,
        handles: tuple[int, int, int],
        extra: tuple[int, ...] = (),
    ) -> Started:
        raise _absent()

    def wait(started: Started) -> int:
        raise _absent()

    def close_handle(handle: int) -> None:
        raise _absent()

    def pipe_instance(name: str, *, user: str, container: str, first: bool) -> int:
        raise _absent()

    def accept(handle: int) -> None:
        raise _absent()

    def client_in(handle: int, container: str, job: int) -> bool:
        raise _absent()

    def read_some(handle: int, size: int) -> bytes:
        raise _absent()

    def write_all(handle: int, data: bytes) -> None:
        raise _absent()

    def disconnect(handle: int) -> None:
        raise _absent()


#: Instances of one pipe at once: one per HTTP connection the engine keeps open.
PIPE_INSTANCES = 8


def _command_line(argv: Sequence[str]) -> str:
    import subprocess

    return subprocess.list2cmdline(list(argv))
