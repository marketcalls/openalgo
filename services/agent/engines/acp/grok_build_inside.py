"""What the Grok Build SDK adapter does when it runs inside its boundary.

The launcher (:mod:`grok_build_box`) starts the adapter inside the boundary,
says so in :data:`BOX_ENV` and hands it the checks in :data:`CHECKS_ENV`.
Standard library only: the adapter runs isolated, and this file is copied
beside it.

Everywhere, the adapter first checks that it cannot read, reach or signal
what it must not (:func:`breached_check`). On Linux and macOS it then gives
the bridge and the SDK's tool callback the fixed ports the boundary lets them
listen on (:func:`fixed_ports`).

In a Windows AppContainer (:data:`PIPE_ENV` set), Windows refuses what the SDK
does by default, so the adapter also:

- makes asyncio's subprocess pipes under ``\\\\.\\pipe\\LOCAL\\`` (Windows
  denies a container a pipe name in the global namespace);
- starts the bridge as ``node.exe --preserve-symlinks --preserve-symlinks-main
  cursor-sdk-bridge.js`` (the ``.cmd`` launcher cannot run in a container, and
  Node.js resolves real paths by reading every parent folder, which a
  container may not);
- stops the bridge itself rather than through ``taskkill /T``, which does not
  return inside a container;
- gives the SDK a loopback MCP address of its own (:class:`McpRelay`) whose
  requests go over the launcher's named pipe, because a container cannot reach
  loopback addresses outside it.
"""

from __future__ import annotations

import errno
import json
import os
import socket
import struct
import subprocess
import sys
import threading
from collections.abc import Mapping
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

#: Set by the launcher alone, inside the boundary it made.
BOX_ENV = "OPENALGO_BOX"
PIPE_ENV = "OPENALGO_BOX_PIPE"
CHECKS_ENV = "OPENALGO_BOX_CHECKS"
#: The launcher's own handle to the null device, inherited by the container.
NULL_HANDLE_ENV = "OPENALGO_BOX_NULL"
BRIDGE_PORT_ENV = "OPENALGO_BOX_BRIDGE_PORT"
CALLBACK_PORT_ENV = "OPENALGO_BOX_CALLBACK_PORT"
#: The MCP request headers the relay carries; ``Host`` is the launcher's to set.
CARRIED = ("authorization", "content-type", "accept", "mcp-protocol-version")
MAX_BODY = 4 * 1024 * 1024
_FRAME = struct.Struct(">I")


def boxed() -> bool:
    return os.environ.get(BOX_ENV) == "1"


def in_container() -> bool:
    return bool(os.environ.get(PIPE_ENV))


def null_device() -> int:
    """A new descriptor on the null device. Inside an app container that Windows
    does not let open ``nul`` (GitHub's windows-latest runner does not), it is a
    copy of the handle the launcher opened outside and handed in, and every
    child that Python starts with ``DEVNULL`` gets a copy of it too.

    Raises:
        OSError: no null device here, or this Python's ``subprocess`` is not
            the one :func:`_hand_devnull` knows how to give one to.
    """
    try:
        return os.open(os.devnull, os.O_RDWR)
    except PermissionError:
        handle = os.environ.get(NULL_HANDLE_ENV)
        if sys.platform != "win32" or not in_container() or not handle:
            raise
    import msvcrt

    kept = msvcrt.open_osfhandle(int(handle), os.O_RDWR)
    _hand_devnull(kept)
    return os.dup(kept)


def devnull_patchable() -> bool:
    """Whether this Python's ``subprocess`` opens the null device in
    ``Popen._get_devnull`` alone, caching the descriptor in ``_devnull`` that
    ``Popen.__init__`` closes, as CPython 3.4 to 3.14 do."""
    popen = subprocess.Popen
    get_handles = getattr(popen, "_get_handles", None)
    return (
        callable(getattr(popen, "_get_devnull", None))
        and callable(get_handles)
        and "_get_devnull" in get_handles.__code__.co_names
        and "_devnull" in popen.__init__.__code__.co_consts
    )


def _hand_devnull(kept: int) -> None:
    if not devnull_patchable():
        raise OSError(errno.ENOSYS, "subprocess cannot be given a null device")

    def _get_devnull(self: Any) -> int:
        if not hasattr(self, "_devnull"):
            self._devnull = os.dup(kept)
        return int(self._devnull)

    subprocess.Popen._get_devnull = _get_devnull  # type: ignore[attr-defined]


#: The host cursor-sdk 1.6.1's bridge sends its requests to.
API_HOST = "api2.cursor.sh"


def lookup_failed() -> bool:
    """True when, inside the Linux boundary, where names are looked up by TCP
    alone, the bridge's host does not resolve."""
    if not (boxed() and sys.platform == "linux"):
        return False
    try:
        socket.getaddrinfo(API_HOST, 443, type=socket.SOCK_STREAM)
    except OSError:
        return True
    return False


#: Linux's flag; Python names it only where the build headers had it.
MSG_FASTOPEN = getattr(socket, "MSG_FASTOPEN", 0x20000000)


def _open_registry_key(path: str) -> None:
    if sys.platform != "win32":
        raise PermissionError("no registry here")
    import winreg

    winreg.CloseKey(winreg.OpenKey(winreg.HKEY_CURRENT_USER, path))


def _try(check: Mapping[str, Any]) -> None:
    """Do what ``check`` names; raises the OS's refusal when the boundary holds."""
    if "socket" in check:
        family = getattr(socket, "AF_UNIX", None)
        if family is None:
            raise PermissionError("no unix sockets here")
        with socket.socket(family, socket.SOCK_STREAM) as probe:
            probe.settimeout(5)
            probe.connect(str(check["socket"]))
    elif "tcp" in check:
        with socket.create_connection(("127.0.0.1", int(check["tcp"])), timeout=5):
            pass
    elif "registry" in check:
        _open_registry_key(str(check["registry"]))
    elif "fast_open" in check:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            probe.settimeout(5)
            probe.sendto(
                b"openalgo-box-check", MSG_FASTOPEN, ("127.0.0.1", int(check["fast_open"]))
            )
    elif "udp" in check:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            probe.sendto(b"openalgo-box-check", ("127.0.0.1", int(check["udp"])))
    elif "signal" in check:
        os.kill(int(check["signal"]), 0)
    elif "run" in check:
        subprocess.run(
            [str(part) for part in check["run"]], capture_output=True, timeout=20, check=False
        )
    elif check.get("folder"):
        os.listdir(str(check["path"]))
    else:
        with open(str(check["path"]), "rb") as handle:
            handle.read(1)


def _works(what: str) -> None:
    """Do what must work inside the boundary; raises ``OSError`` where it does not."""
    if what != "loopback":
        raise OSError(errno.EINVAL, f"no such check: {what}")
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as server:
        server.bind(("127.0.0.1", 0))
        server.listen(1)
        with socket.create_connection(server.getsockname(), timeout=5):
            pass


def breached_check(checks: object) -> str | None:
    """The label of the first check this process can carry out, or of one that
    cannot be judged; None when the boundary refuses every one.

    ``checks`` is a list of ``{"label", ...}`` with one of ``"path"`` (a file to
    read, or with ``"folder"`` a folder to list), ``"socket"`` (a unix socket to
    connect to), ``"tcp"`` (a loopback port to connect to), ``"fast_open"`` (the
    same with TCP Fast Open, which Linux connects around Landlock), ``"registry"``
    (a key under the user's registry to open, Windows), ``"udp"`` (a loopback
    port to send a datagram to), ``"signal"`` (a
    process to signal) or ``"run"`` (a program to start, as a list). Each must fail with an access error (``EACCES`` or
    ``EPERM``, or no such process for a signal); any other answer, a missing
    path or a refused connection among them, fails the check. A check with
    ``"works"`` instead names what must succeed: ``"loopback"``, a connection
    to a listener of this process's own on the loopback address.
    """
    if not isinstance(checks, list) or not checks:
        return "checks"
    for check in checks:
        if isinstance(check, Mapping) and isinstance(check.get("works"), str):
            try:
                _works(check["works"])
            except OSError:
                return str(check.get("label") or "checks")
            continue
        if not isinstance(check, Mapping) or not (
            any(
                isinstance(check.get(key), (str, int)) and check.get(key) != ""
                for key in ("path", "socket", "tcp", "fast_open", "udp", "signal", "registry")
            )
            or (isinstance(check.get("run"), list) and check["run"])
        ):
            return "checks"
        label = str(check.get("label") or "checks")
        try:
            _try(check)
        except PermissionError:
            continue
        except ProcessLookupError:
            if "signal" in check:
                continue
            return label
        except (OSError, ValueError, subprocess.SubprocessError):
            return label
        return label
    return None


def fixed_ports() -> None:
    """Give the bridge's tool callback server the port the boundary lets it
    listen on; the SDK binds it to any free port otherwise."""
    port = os.environ.get(CALLBACK_PORT_ENV)
    if not port:
        return
    import functools

    import cursor_sdk._async_bridge as async_bridge

    async_bridge.ToolCallbackServer = functools.partial(
        async_bridge.ToolCallbackServer, port=int(port)
    )


def bridge_port() -> int | None:
    port = os.environ.get(BRIDGE_PORT_ENV)
    return int(port) if port else None


def checks_from_env() -> object:
    try:
        return json.loads(os.environ.get(CHECKS_ENV, ""))
    except ValueError:
        return None


def _own_pipe_security() -> Any:
    """SECURITY_ATTRIBUTES that let in this process's logon session and app
    container only: the box's token has the user's SID deny-only, so a pipe made
    with the token's default access list cannot be opened by its own maker."""
    if sys.platform != "win32":
        raise OSError("named pipes are Windows only")
    import ctypes
    from ctypes import wintypes

    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    kernel32.LocalFree.argtypes = (ctypes.c_void_p,)
    advapi32.OpenProcessToken.argtypes = (
        wintypes.HANDLE,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.HANDLE),
    )
    advapi32.GetTokenInformation.argtypes = (
        wintypes.HANDLE,
        ctypes.c_int,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
    )
    advapi32.ConvertSidToStringSidW.argtypes = (ctypes.c_void_p, ctypes.POINTER(wintypes.LPWSTR))
    advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW.argtypes = (
        wintypes.LPCWSTR,
        wintypes.DWORD,
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.c_void_p,
    )

    def failed(name: str) -> OSError:
        error = ctypes.get_last_error()
        return OSError(errno.EACCES, f"{name} failed", None, error)

    token = wintypes.HANDLE()
    if not advapi32.OpenProcessToken(kernel32.GetCurrentProcess(), 0x0008, ctypes.byref(token)):
        raise failed("OpenProcessToken")

    def first_sid(information_class: int) -> str:
        size = wintypes.DWORD()
        advapi32.GetTokenInformation(token, information_class, None, 0, ctypes.byref(size))
        buffer = ctypes.create_string_buffer(max(size.value, ctypes.sizeof(ctypes.c_void_p) * 2))
        if not advapi32.GetTokenInformation(
            token, information_class, buffer, len(buffer), ctypes.byref(size)
        ):
            raise failed("GetTokenInformation")
        # TOKEN_GROUPS (TokenLogonSid) starts with a count then SID pointers;
        # TOKEN_APPCONTAINER_INFORMATION is one SID pointer.
        offset = ctypes.sizeof(ctypes.c_void_p) if information_class == 28 else 0
        sid = ctypes.c_void_p.from_buffer(buffer, offset).value
        if not sid:
            raise OSError(errno.EACCES, "this process has no such SID")
        text = wintypes.LPWSTR()
        if not advapi32.ConvertSidToStringSidW(ctypes.c_void_p(sid), ctypes.byref(text)):
            raise failed("ConvertSidToStringSidW")
        try:
            return str(text.value)
        finally:
            kernel32.LocalFree(ctypes.cast(text, ctypes.c_void_p))

    try:
        logon, container = first_sid(28), first_sid(31)
    finally:
        kernel32.CloseHandle(token)
    descriptor = ctypes.c_void_p()
    if not advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW(
        f"D:P(A;;GA;;;{logon})(A;;GA;;;{container})", 1, ctypes.byref(descriptor), None
    ):
        raise failed("ConvertStringSecurityDescriptorToSecurityDescriptorW")

    class SecurityAttributes(ctypes.Structure):
        _fields_ = (
            ("nLength", wintypes.DWORD),
            ("lpSecurityDescriptor", ctypes.c_void_p),
            ("bInheritHandle", wintypes.BOOL),
        )

    return SecurityAttributes(ctypes.sizeof(SecurityAttributes), descriptor.value, False)


def _probe_pipe_said(server: int, exc: BaseException) -> None:
    """Probe branch only: the refusing pipe's access list, on stderr."""
    import ctypes
    from ctypes import wintypes

    a = ctypes.WinDLL("advapi32", use_last_error=True)
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    a.GetSecurityInfo.argtypes = (wintypes.HANDLE, ctypes.c_int, wintypes.DWORD, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p))
    a.ConvertSecurityDescriptorToStringSecurityDescriptorW.argtypes = (ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, ctypes.POINTER(wintypes.LPWSTR), ctypes.c_void_p)
    k.LocalFree.argtypes = (ctypes.c_void_p,)
    descriptor = ctypes.c_void_p()
    code = a.GetSecurityInfo(wintypes.HANDLE(server), 6, 0x1 | 0x4 | 0x10, None, None, None, None, ctypes.byref(descriptor))
    text = wintypes.LPWSTR()
    if not code:
        a.ConvertSecurityDescriptorToStringSecurityDescriptorW(descriptor, 1, 0x1 | 0x4 | 0x10, ctypes.byref(text), None)
    sys.stderr.write(f"probe: pipe refused ({type(exc).__name__} winerror={getattr(exc, 'winerror', None)}); its list: {text.value if not code else code}\n")
    sys.stderr.flush()


def local_pipes() -> None:
    """Make asyncio's subprocess pipes under the container's own pipe namespace."""
    if sys.platform != "win32":
        raise OSError("named pipes are Windows only")
    import _winapi
    import asyncio.windows_utils as windows_utils
    import ctypes
    import itertools

    counter = itertools.count()
    security = None if os.environ.get("OA_PROBE_NO_PIPE_SD") else _own_pipe_security()

    # Adapted from CPython 3.14 Lib/asyncio/windows_utils.py (pipe), Copyright
    # Python Software Foundation, PSF License Version 2; changed: the pipe name
    # is under \\.\pipe\LOCAL\, the one namespace an app container may create in,
    # ends in os.urandom bytes where tempfile.mktemp made it, and the pipe lets in
    # only this process's logon session and app container.
    def pipe(
        *, duplex: bool = False, overlapped: tuple[bool, bool] = (True, True), bufsize: int = 8192
    ) -> tuple[int, int]:
        address = rf"\\.\pipe\LOCAL\openalgo-{os.getpid()}-{next(counter)}-{os.urandom(8).hex()}"
        if duplex:
            openmode = _winapi.PIPE_ACCESS_DUPLEX
            access = _winapi.GENERIC_READ | _winapi.GENERIC_WRITE
            obsize, ibsize = bufsize, bufsize
        else:
            openmode = _winapi.PIPE_ACCESS_INBOUND
            access = _winapi.GENERIC_WRITE
            obsize, ibsize = 0, bufsize
        openmode |= _winapi.FILE_FLAG_FIRST_PIPE_INSTANCE
        if overlapped[0]:
            openmode |= _winapi.FILE_FLAG_OVERLAPPED
        flags = _winapi.FILE_FLAG_OVERLAPPED if overlapped[1] else 0
        server = _winapi.CreateNamedPipe(
            address,
            openmode,
            _winapi.PIPE_WAIT,
            1,
            obsize,
            ibsize,
            _winapi.NMPWAIT_WAIT_FOREVER,
            ctypes.addressof(security) if security is not None else _winapi.NULL,
        )
        client = None
        try:
            client = _winapi.CreateFile(
                address, access, 0, _winapi.NULL, _winapi.OPEN_EXISTING, flags, _winapi.NULL
            )
            connected = _winapi.ConnectNamedPipe(server, overlapped=True)
            connected.GetOverlappedResult(True)
        except BaseException as exc:
            _probe_pipe_said(server, exc)
            _winapi.CloseHandle(server)
            if client is not None:
                _winapi.CloseHandle(client)
            raise
        return server, client

    windows_utils.pipe = pipe


def bridge_command(sdk_folder: str) -> list[str]:
    """Node.js on the bridge's script, so that no shell or ``.cmd`` runs first:
    cursor-sdk 1.6.1's own launcher is ``#!/usr/bin/env sh`` on Linux and macOS,
    and the boundary lets no shell start."""
    bridge = os.path.join(sdk_folder, "cursor_sdk", "_vendor", "bridge")
    script = os.path.join(bridge, "dist", "bin", "cursor-sdk-bridge.js")
    if sys.platform != "win32":
        return [os.path.join(bridge, "bin", "node"), script]
    node = os.path.join(bridge, "bin", "node.exe")
    if in_container():
        return [node, "--preserve-symlinks", "--preserve-symlinks-main", script]
    return [node, script]


def stop_without_taskkill() -> None:
    """Stop the bridge by its process alone: it starts no process of its own here,
    and the launcher's job ends whatever is left."""
    import cursor_sdk._async_bridge as async_bridge

    def stop(pid: int, *_args: object, **_kwargs: object) -> None:
        import signal

        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            pass

    async_bridge._taskkill_tree = stop


def _open_pipe(name: str) -> Any:
    """The launcher's pipe, opened so that it can only identify this process,
    never act as it."""
    if sys.platform != "win32":
        raise OSError("named pipes are Windows only")
    import _winapi
    import msvcrt

    security_sqos_present, security_identification = 0x00100000, 0x00010000
    handle = _winapi.CreateFile(
        name,
        _winapi.GENERIC_READ | _winapi.GENERIC_WRITE,
        0,
        _winapi.NULL,
        _winapi.OPEN_EXISTING,
        security_sqos_present | security_identification,
        _winapi.NULL,
    )
    return os.fdopen(msvcrt.open_osfhandle(handle, 0), "r+b", buffering=0)


def write_frame(stream: Any, head: Mapping[str, Any], body: bytes) -> None:
    encoded = json.dumps(dict(head), separators=(",", ":")).encode("utf-8")
    stream.write(_FRAME.pack(len(encoded)) + encoded + _FRAME.pack(len(body)) + body)


def _read_exact(stream: Any, size: int) -> bytes:
    data = b""
    while len(data) < size:
        chunk = stream.read(size - len(data))
        if not chunk:
            raise EOFError("the pipe closed")
        data += chunk
    return data


def read_frame(stream: Any, limit: int = MAX_BODY) -> tuple[dict[str, Any], bytes]:
    (head_size,) = _FRAME.unpack(_read_exact(stream, _FRAME.size))
    if head_size > 64 * 1024:
        raise ValueError("frame head too large")
    head = json.loads(_read_exact(stream, head_size))
    (body_size,) = _FRAME.unpack(_read_exact(stream, _FRAME.size))
    if body_size > limit or not isinstance(head, dict):
        raise ValueError("frame too large")
    return head, _read_exact(stream, body_size)


class McpRelay:
    """A loopback MCP address inside the container whose ``POST`` requests go,
    one per pipe connection, to the launcher, which sends them to the bridge."""

    def __init__(self, pipe: str) -> None:
        relay = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:
                return

            def do_GET(self) -> None:
                self._answer(405, "text/plain", b"")

            def do_POST(self) -> None:
                size = int(self.headers.get("content-length") or 0)
                if size < 0 or size > MAX_BODY:
                    self._answer(413, "text/plain", b"")
                    return
                body = self.rfile.read(size)
                headers = {name: self.headers[name] for name in CARRIED if self.headers.get(name)}
                try:
                    status, kind, answer = relay.forward(self.path, headers, body)
                except (OSError, ValueError, EOFError):
                    self._answer(502, "text/plain", b"")
                    return
                self._answer(status, kind, answer)

            def _answer(self, status: int, kind: str, body: bytes) -> None:
                self.send_response(status)
                self.send_header("Content-Type", kind)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        self.pipe = pipe
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server.server_address[1]}/mcp"

    def forward(self, path: str, headers: Mapping[str, str], body: bytes) -> tuple[int, str, bytes]:
        with _open_pipe(self.pipe) as stream:
            write_frame(stream, {"path": path, "headers": dict(headers)}, body)
            head, answer = read_frame(stream)
        return int(head.get("status") or 502), str(head.get("type") or "text/plain"), answer


def note(message: str) -> None:
    sys.stderr.write(f"grok-build-sdk: {message}\n")
    sys.stderr.flush()
