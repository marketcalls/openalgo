"""Probe branch only: the Grok Build launcher with one Windows box variant.

python probe_box_variant.py <grok_build_box.py> --sdk <folder> --runtime <folder> [--login]
with OA_PROBE_VARIANT set to {"lpac": bool, "desktop": bool, "ui": bool, "caps": [names], "token": bool}.
"""

from __future__ import annotations

import dataclasses
import importlib.util
import json
import os
import sys
from pathlib import Path


def logon_sid() -> str:
    """The logon SID among this process's token groups (SE_GROUP_LOGON_ID)."""
    import ctypes
    from ctypes import wintypes

    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    advapi32.OpenProcessToken.argtypes = (wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE))
    advapi32.GetTokenInformation.argtypes = (wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD))
    advapi32.SetTokenInformation.argtypes = (wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD)
    advapi32.ConvertSidToStringSidW.argtypes = (ctypes.c_void_p, ctypes.POINTER(wintypes.LPWSTR))
    kernel32.LocalFree.argtypes = (ctypes.c_void_p,)
    token = wintypes.HANDLE()
    if not advapi32.OpenProcessToken(kernel32.GetCurrentProcess(), 0x8, ctypes.byref(token)):
        raise ctypes.WinError(ctypes.get_last_error())
    size = wintypes.DWORD()
    advapi32.GetTokenInformation(token, 2, None, 0, ctypes.byref(size))
    buffer = ctypes.create_string_buffer(size.value)
    if not advapi32.GetTokenInformation(token, 2, buffer, size, ctypes.byref(size)):
        raise ctypes.WinError(ctypes.get_last_error())

    class SidAndAttributes(ctypes.Structure):
        _fields_ = [("Sid", ctypes.c_void_p), ("Attributes", wintypes.DWORD)]

    count = ctypes.cast(buffer, ctypes.POINTER(wintypes.DWORD))[0]
    offset = ctypes.sizeof(ctypes.c_void_p)
    groups = (SidAndAttributes * count).from_buffer(buffer, offset)
    for group in groups:
        if group.Attributes & 0xC0000000 == 0xC0000000:
            text = wintypes.LPWSTR()
            if not advapi32.ConvertSidToStringSidW(ctypes.c_void_p(group.Sid), ctypes.byref(text)):
                raise ctypes.WinError(ctypes.get_last_error())
            value = text.value
            kernel32.LocalFree(ctypes.cast(text, ctypes.c_void_p))
            return str(value)
    raise OSError(f"no logon SID among {count} token groups")


def restricted_token(user: str, logon: str) -> int:
    """This process's token with the user's SID and Administrators deny-only,
    and a default access list for the logon SID and SYSTEM."""
    import ctypes
    from ctypes import wintypes

    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    advapi32.OpenProcessToken.argtypes = (wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE))
    advapi32.GetTokenInformation.argtypes = (wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD))
    advapi32.SetTokenInformation.argtypes = (wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD)
    advapi32.ConvertSidToStringSidW.argtypes = (ctypes.c_void_p, ctypes.POINTER(wintypes.LPWSTR))
    kernel32.LocalFree.argtypes = (ctypes.c_void_p,)

    def sid(text: str) -> ctypes.c_void_p:
        out = ctypes.c_void_p()
        if not advapi32.ConvertStringSidToSidW(text, ctypes.byref(out)):
            raise ctypes.WinError(ctypes.get_last_error())
        return out

    class SidAndAttributes(ctypes.Structure):
        _fields_ = [("Sid", ctypes.c_void_p), ("Attributes", wintypes.DWORD)]

    mine = wintypes.HANDLE()
    if not advapi32.OpenProcessToken(kernel32.GetCurrentProcess(), 0x1 | 0x2 | 0x8 | 0x80 | 0x100, ctypes.byref(mine)):
        raise ctypes.WinError(ctypes.get_last_error())
    disabled = (SidAndAttributes * 2)(SidAndAttributes(sid(user).value, 0), SidAndAttributes(sid("S-1-5-32-544").value, 0))
    new = wintypes.HANDLE()
    advapi32.CreateRestrictedToken.argtypes = (
        wintypes.HANDLE, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p,
        wintypes.DWORD, ctypes.c_void_p, ctypes.POINTER(wintypes.HANDLE),
    )
    if not advapi32.CreateRestrictedToken(mine, 0, 2, disabled, 0, None, 0, None, ctypes.byref(new)):
        raise ctypes.WinError(ctypes.get_last_error())
    descriptor = ctypes.c_void_p()
    if not advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW(
        f"D:(A;;GA;;;{logon})(A;;GA;;;SY)", 1, ctypes.byref(descriptor), None
    ):
        raise ctypes.WinError(ctypes.get_last_error())
    present, defaulted, acl = wintypes.BOOL(), wintypes.BOOL(), ctypes.c_void_p()
    if not advapi32.GetSecurityDescriptorDacl(descriptor, ctypes.byref(present), ctypes.byref(acl), ctypes.byref(defaulted)):
        raise ctypes.WinError(ctypes.get_last_error())
    holder = ctypes.c_void_p(acl.value)
    if not advapi32.SetTokenInformation(new, 6, ctypes.byref(holder), ctypes.sizeof(holder)):
        raise ctypes.WinError(ctypes.get_last_error())
    return int(new.value)


def apply(win_box: object, variant: dict, this_account=None) -> None:
    if not variant.get("lpac", True):
        win_box._ALL_APPLICATION_PACKAGES_OPT_OUT = 0
    if not variant.get("ui", True):
        win_box._JOB_UILIMIT_ALL = 0
    if not variant.get("desktop", True):
        close = win_box.close_desktop
        win_box.own_desktop = lambda *_args: None
        win_box.close_desktop = lambda desktop: None if desktop is None else close(desktop)
    names = variant.get("caps") or []
    if names:
        start = win_box.start
        extra = tuple(win_box.capability_sid(name) for name in names)

        def with_more(argv, box, **kwargs):
            more = dataclasses.replace(box, capabilities=(*box.capabilities, *extra))
            return start(argv, more, **kwargs)

        win_box.start = with_more
    if variant.get("token"):
        import ctypes
        from ctypes import wintypes

        logon = logon_sid()
        token = restricted_token(this_account(), logon)
        advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
        advapi32.CreateProcessAsUserW.restype = wintypes.BOOL
        advapi32.CreateProcessAsUserW.argtypes = (
            wintypes.HANDLE, wintypes.LPCWSTR, wintypes.LPWSTR, ctypes.c_void_p, ctypes.c_void_p, wintypes.BOOL,
            wintypes.DWORD, ctypes.c_void_p, wintypes.LPCWSTR,
            ctypes.POINTER(win_box._StartupInfoEx), ctypes.POINTER(win_box._ProcessInformation),
        )
        real = win_box._kernel32

        class AsUser:
            def __getattr__(self, name):
                return getattr(real, name)

            def CreateProcessW(self, *args):
                return advapi32.CreateProcessAsUserW(token, *args)

        win_box._kernel32 = AsUser()
        allow = win_box.allow

        def allow_both(path, sid, rights):
            allow(path, sid, rights)
            allow(path, logon, rights)

        win_box.allow = allow_both
        desktop = win_box.own_desktop
        win_box.own_desktop = lambda _user, container, capability: desktop(logon, container, capability)
        pipe = win_box.pipe_instance
        win_box.pipe_instance = lambda name, *, user, container, first: pipe(name, user=logon, container=container, first=first)


def main() -> int:
    variant = json.loads(os.environ.pop("OA_PROBE_VARIANT"))
    box_path = Path(sys.argv[1])
    sys.argv = [str(box_path), *sys.argv[2:]]
    spec = importlib.util.spec_from_file_location("openalgo_grok_build_box_probe", box_path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    apply(module.win_box, variant, module.win_access.this_account)
    if variant.get("token"):
        module._granted = lambda _path, _sid: False
    return int(module.main())


if __name__ == "__main__":
    sys.exit(main())
