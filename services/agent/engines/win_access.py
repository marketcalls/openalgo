"""Windows access lists of OpenAlgo's own folders for engines.

A folder under ``%LOCALAPPDATA%`` takes its access list from the profile, which
can let other accounts of the machine in: Codex's Windows sandbox gives its
``CodexSandboxUsers`` group read access to ``AppData``, and with it every file
below. :func:`protect` gives a folder an access list of its own, not taken from
its parent, that lets in only this account and SYSTEM, and Windows passes it
down to everything the folder holds. :func:`read` says whom a file or folder
lets in. Neither exists elsewhere: they raise ``OSError``, and POSIX folders
are checked by their mode.
"""

from __future__ import annotations

import functools
import sys
from dataclasses import dataclass
from pathlib import Path

SYSTEM = "S-1-5-18"
ADMINISTRATORS = "S-1-5-32-544"
EVERYONE = "S-1-1-0"
#: An entry that lets someone in, of a kind whose account OpenAlgo does not read.
UNREAD_ENTRY = "an entry OpenAlgo cannot read"


@dataclass(frozen=True)
class AccessList:
    """Whom a file or folder lets in.

    ``protected``: it does not take its parent's entries. ``owner``: the SID of
    its owner, who can always change the list. ``allowed``: the SID of every
    entry that lets anyone in, in order; :data:`EVERYONE` for a missing list,
    which lets everyone in.
    """

    protected: bool
    owner: str
    allowed: tuple[str, ...]


def strangers(access: AccessList, user: str) -> tuple[str, ...]:
    """The accounts ``access`` lets in besides ``user``, SYSTEM and Administrators,
    its owner included, each once."""
    trusted = {user, SYSTEM, ADMINISTRATORS}
    found = [sid for sid in (access.owner, *access.allowed) if sid not in trusted]
    return tuple(dict.fromkeys(found))


def is_this_accounts_alone(access: AccessList, user: str) -> bool:
    """Whether ``access`` is what :func:`protect` leaves: its own, letting in only
    ``user`` and SYSTEM, and owned by one of them or by Administrators."""
    return (
        access.protected
        and access.owner in {user, SYSTEM, ADMINISTRATORS}
        and all(sid in {user, SYSTEM} for sid in access.allowed)
    )


if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes

    _SE_FILE_OBJECT = 1
    _OWNER_SECURITY_INFORMATION = 0x00000001
    _DACL_SECURITY_INFORMATION = 0x00000004
    _PROTECTED_DACL_SECURITY_INFORMATION = 0x80000000
    _SE_DACL_PROTECTED = 0x1000
    _SDDL_REVISION_1 = 1
    _TOKEN_QUERY = 0x0008
    _TOKEN_USER = 1
    _ACL_SIZE_INFORMATION = 2
    #: ACCESS_ALLOWED_ACE and ACCESS_ALLOWED_CALLBACK_ACE: a 4-byte header and a
    #: 4-byte mask, then the account's SID.
    _ALLOWED_SID_AT_8 = frozenset({0x0, 0x9})
    #: The four ACCESS_DENIED kinds: an entry that only keeps someone out.
    _DENIED = frozenset({0x1, 0x6, 0xA, 0xC})

    class _AceHeader(ctypes.Structure):
        _fields_ = (
            ("AceType", ctypes.c_ubyte),
            ("AceFlags", ctypes.c_ubyte),
            ("AceSize", wintypes.WORD),
        )

    class _AclSize(ctypes.Structure):
        _fields_ = (
            ("AceCount", wintypes.DWORD),
            ("AclBytesInUse", wintypes.DWORD),
            ("AclBytesFree", wintypes.DWORD),
        )

    _out = ctypes.POINTER(ctypes.c_void_p)
    _advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _advapi32.GetNamedSecurityInfoW.restype = wintypes.DWORD
    _advapi32.GetNamedSecurityInfoW.argtypes = (
        wintypes.LPCWSTR,
        ctypes.c_int,
        wintypes.DWORD,
        _out,
        _out,
        _out,
        _out,
        _out,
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
    _advapi32.GetSecurityDescriptorControl.restype = wintypes.BOOL
    _advapi32.GetSecurityDescriptorControl.argtypes = (
        ctypes.c_void_p,
        ctypes.POINTER(wintypes.WORD),
        ctypes.POINTER(wintypes.DWORD),
    )
    _advapi32.GetSecurityDescriptorDacl.restype = wintypes.BOOL
    _advapi32.GetSecurityDescriptorDacl.argtypes = (
        ctypes.c_void_p,
        ctypes.POINTER(wintypes.BOOL),
        _out,
        ctypes.POINTER(wintypes.BOOL),
    )
    _advapi32.GetAclInformation.restype = wintypes.BOOL
    _advapi32.GetAclInformation.argtypes = (
        ctypes.c_void_p,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.c_int,
    )
    _advapi32.GetAce.restype = wintypes.BOOL
    _advapi32.GetAce.argtypes = (ctypes.c_void_p, wintypes.DWORD, _out)
    _advapi32.ConvertSidToStringSidW.restype = wintypes.BOOL
    _advapi32.ConvertSidToStringSidW.argtypes = (ctypes.c_void_p, ctypes.POINTER(wintypes.LPWSTR))
    _advapi32.ConvertStringSidToSidW.restype = wintypes.BOOL
    _advapi32.ConvertStringSidToSidW.argtypes = (wintypes.LPCWSTR, _out)
    _advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW.restype = wintypes.BOOL
    _advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW.argtypes = (
        wintypes.LPCWSTR,
        wintypes.DWORD,
        _out,
        ctypes.POINTER(wintypes.ULONG),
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
    _advapi32.LookupAccountSidW.restype = wintypes.BOOL
    _advapi32.LookupAccountSidW.argtypes = (
        wintypes.LPCWSTR,
        ctypes.c_void_p,
        wintypes.LPWSTR,
        ctypes.POINTER(wintypes.DWORD),
        wintypes.LPWSTR,
        ctypes.POINTER(wintypes.DWORD),
        ctypes.POINTER(ctypes.c_int),
    )
    _kernel32.LocalFree.restype = ctypes.c_void_p
    _kernel32.LocalFree.argtypes = (ctypes.c_void_p,)
    _kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    _kernel32.GetCurrentProcess.argtypes = ()
    _kernel32.CloseHandle.restype = wintypes.BOOL
    _kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)

    def _failed(call: str, code: int | None = None) -> OSError:
        code = ctypes.get_last_error() if code is None else code
        return OSError(code, f"{call}: {ctypes.FormatError(code).strip()}")

    def _sid_text(sid: int | None) -> str:
        if not sid:
            raise OSError("no SID where one was expected")
        text = wintypes.LPWSTR()
        if not _advapi32.ConvertSidToStringSidW(sid, ctypes.byref(text)):
            raise _failed("ConvertSidToStringSidW")
        try:
            return str(text.value)
        finally:
            _kernel32.LocalFree(ctypes.cast(text, ctypes.c_void_p))

    @functools.cache
    def this_account() -> str:
        """The SID of the account this process runs as."""
        token = wintypes.HANDLE()
        if not _advapi32.OpenProcessToken(
            _kernel32.GetCurrentProcess(), _TOKEN_QUERY, ctypes.byref(token)
        ):
            raise _failed("OpenProcessToken")
        try:
            size = wintypes.DWORD()
            _advapi32.GetTokenInformation(token, _TOKEN_USER, None, 0, ctypes.byref(size))
            buffer = ctypes.create_string_buffer(size.value)
            if not _advapi32.GetTokenInformation(
                token, _TOKEN_USER, buffer, size, ctypes.byref(size)
            ):
                raise _failed("GetTokenInformation")
            return _sid_text(ctypes.c_void_p.from_buffer(buffer).value)
        finally:
            _kernel32.CloseHandle(token)

    def _allowed(dacl: int | None) -> tuple[str, ...]:
        if not dacl:
            return (EVERYONE,)
        size = _AclSize()
        if not _advapi32.GetAclInformation(
            dacl, ctypes.byref(size), ctypes.sizeof(size), _ACL_SIZE_INFORMATION
        ):
            raise _failed("GetAclInformation")
        found: list[str] = []
        for index in range(size.AceCount):
            ace = ctypes.c_void_p()
            if not _advapi32.GetAce(dacl, index, ctypes.byref(ace)) or not ace.value:
                raise _failed("GetAce")
            kind = _AceHeader.from_address(ace.value).AceType
            if kind in _DENIED:
                continue
            found.append(_sid_text(ace.value + 8) if kind in _ALLOWED_SID_AT_8 else UNREAD_ENTRY)
        return tuple(found)

    def read(path: Path) -> AccessList:
        """Whom ``path`` lets in; a link is followed."""
        owner = ctypes.c_void_p()
        dacl = ctypes.c_void_p()
        descriptor = ctypes.c_void_p()
        code = _advapi32.GetNamedSecurityInfoW(
            str(path),
            _SE_FILE_OBJECT,
            _OWNER_SECURITY_INFORMATION | _DACL_SECURITY_INFORMATION,
            ctypes.byref(owner),
            None,
            ctypes.byref(dacl),
            None,
            ctypes.byref(descriptor),
        )
        if code:
            raise _failed(f"GetNamedSecurityInfoW {path}", code)
        try:
            control = wintypes.WORD()
            revision = wintypes.DWORD()
            if not _advapi32.GetSecurityDescriptorControl(
                descriptor, ctypes.byref(control), ctypes.byref(revision)
            ):
                raise _failed("GetSecurityDescriptorControl")
            return AccessList(
                protected=bool(control.value & _SE_DACL_PROTECTED),
                owner=_sid_text(owner.value),
                allowed=_allowed(dacl.value),
            )
        finally:
            _kernel32.LocalFree(descriptor)

    def protect(path: Path) -> None:
        """Give the folder ``path`` an access list of its own: full control for this
        account and SYSTEM, passed down to everything in it, and nothing else.

        Windows passes it down to what the folder already holds
        (``SetNamedSecurityInfoW``), replacing the entries each took from it.
        """
        sddl = f"D:P(A;OICI;FA;;;SY)(A;OICI;FA;;;{this_account()})"
        descriptor = ctypes.c_void_p()
        if not _advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW(
            sddl, _SDDL_REVISION_1, ctypes.byref(descriptor), None
        ):
            raise _failed("ConvertStringSecurityDescriptorToSecurityDescriptorW")
        try:
            present = wintypes.BOOL()
            dacl = ctypes.c_void_p()
            defaulted = wintypes.BOOL()
            if not _advapi32.GetSecurityDescriptorDacl(
                descriptor, ctypes.byref(present), ctypes.byref(dacl), ctypes.byref(defaulted)
            ):
                raise _failed("GetSecurityDescriptorDacl")
            if not present.value or not dacl.value:
                raise OSError("the access list OpenAlgo built is empty")
            code = _advapi32.SetNamedSecurityInfoW(
                str(path),
                _SE_FILE_OBJECT,
                _DACL_SECURITY_INFORMATION | _PROTECTED_DACL_SECURITY_INFORMATION,
                None,
                None,
                dacl,
                None,
            )
            if code:
                raise _failed(f"SetNamedSecurityInfoW {path}", code)
        finally:
            _kernel32.LocalFree(descriptor)

    def account_name(sid: str) -> str:
        """``DOMAIN\\name`` for ``sid``, or ``sid`` itself when no account has it."""
        binary = ctypes.c_void_p()
        if not sid.startswith("S-") or not _advapi32.ConvertStringSidToSidW(
            sid, ctypes.byref(binary)
        ):
            return sid
        try:
            name = ctypes.create_unicode_buffer(256)
            domain = ctypes.create_unicode_buffer(256)
            name_size = wintypes.DWORD(len(name))
            domain_size = wintypes.DWORD(len(domain))
            use = ctypes.c_int()
            if not _advapi32.LookupAccountSidW(
                None,
                binary,
                name,
                ctypes.byref(name_size),
                domain,
                ctypes.byref(domain_size),
                ctypes.byref(use),
            ):
                return sid
            return f"{domain.value}\\{name.value}" if domain.value else name.value
        finally:
            _kernel32.LocalFree(binary)

else:

    def this_account() -> str:
        """Windows only."""
        raise OSError("Windows accounts exist only on Windows")

    def read(path: Path) -> AccessList:
        """Windows only."""
        raise OSError(f"{path}: Windows access lists exist only on Windows")

    def protect(path: Path) -> None:
        """Windows only."""
        raise OSError(f"{path}: Windows access lists exist only on Windows")

    def account_name(sid: str) -> str:
        """``sid`` itself: no Windows accounts here."""
        return sid
