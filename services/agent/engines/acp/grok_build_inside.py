"""What the Grok Build SDK adapter does when it runs inside its Windows AppContainer.

The launcher (:mod:`grok_build_box`) starts the adapter in a container of its
own and says so in :data:`PIPE_ENV`. Standard library only: the adapter runs
isolated on the engine's own Python, and this file is copied beside it.

Inside the container, Windows refuses what the SDK does by default, so the
adapter:

- checks first that it cannot read what it must not (:func:`breached_check`);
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

import json
import os
import struct
import sys
import threading
from collections.abc import Mapping
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

PIPE_ENV = "OPENALGO_BOX_PIPE"
CHECKS_ENV = "OPENALGO_BOX_CHECKS"
#: The MCP request headers the relay carries; ``Host`` is the launcher's to set.
CARRIED = ("authorization", "content-type", "accept", "mcp-protocol-version")
MAX_BODY = 4 * 1024 * 1024
_FRAME = struct.Struct(">I")


def boxed() -> bool:
    return bool(os.environ.get(PIPE_ENV))


def breached_check(checks: object) -> str | None:
    """The label of the first check whose path this process can open, or of one
    that cannot be judged; None when every path is refused.

    ``checks`` is a list of ``{"label", "path", "folder"}``. A file must refuse to
    open and a folder to list with an access error; any other answer, a
    missing path among them, fails the check.
    """
    if not isinstance(checks, list) or not checks:
        return "checks"
    for check in checks:
        if not isinstance(check, Mapping):
            return "checks"
        label, path = str(check.get("label") or "checks"), check.get("path")
        if not isinstance(path, str) or not path:
            return label
        try:
            if check.get("folder"):
                os.listdir(path)
            else:
                with open(path, "rb") as handle:
                    handle.read(1)
        except PermissionError:
            continue
        except OSError:
            return label
        return label
    return None


def checks_from_env() -> object:
    try:
        return json.loads(os.environ.get(CHECKS_ENV, ""))
    except ValueError:
        return None


def local_pipes() -> None:
    """Make asyncio's subprocess pipes under the container's own pipe namespace."""
    if sys.platform != "win32":
        raise OSError("named pipes are Windows only")
    import _winapi
    import asyncio.windows_utils as windows_utils
    import itertools

    counter = itertools.count()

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
            _winapi.NULL,
        )
        try:
            client = _winapi.CreateFile(
                address, access, 0, _winapi.NULL, _winapi.OPEN_EXISTING, flags, _winapi.NULL
            )
            connected = _winapi.ConnectNamedPipe(server, overlapped=True)
            connected.GetOverlappedResult(True)
        except BaseException:
            _winapi.CloseHandle(server)
            raise
        return server, client

    windows_utils.pipe = pipe


def bridge_command(sdk_folder: str) -> list[str]:
    bridge = os.path.join(sdk_folder, "cursor_sdk", "_vendor", "bridge")
    return [
        os.path.join(bridge, "bin", "node.exe"),
        "--preserve-symlinks",
        "--preserve-symlinks-main",
        os.path.join(bridge, "dist", "bin", "cursor-sdk-bridge.js"),
    ]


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
