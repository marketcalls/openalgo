# Partly ported from OpenMausBot (server/drivers/agents-mcp.ts), Copyright 2026 Milind Soni and OpenMausBot contributors, Apache License 2.0; changed: ported to Python and adapted.
"""OpenAlgo's MCP server for one engine turn, as the engine's CLI starts it.

The CLI starts it as ``<python> -I bridge_child.py`` with ``OA_BRIDGE_ADDR``
(``127.0.0.1:<port>``) and ``OA_BRIDGE_TOKEN`` in its environment. It imports
nothing from OpenAlgo. It proves the token to the bridge host over loopback
TCP before it reads stdin, answers ``initialize`` and ``ping`` itself, forwards
``tools/list`` and ``tools/call`` to the host as length-prefixed JSON frames,
answers any other request with -32601, and exits when stdin closes. Requests
are newline-delimited JSON-RPC 2.0, as MCP's stdio transport defines them.

While a ``tools/call`` that carries ``_meta.progressToken`` waits for the host,
every :data:`PROGRESS_EVERY_S` it sends ``notifications/progress`` for it: an
MCP client that gives up on a call after a fixed time unless progress comes
(opencode 1.19.0 calls with ``resetTimeoutOnProgress`` and a 60 s timeout)
then waits through the trader's approval. Each ``call`` frame says whether the
call carried one (``progress``). ``notifications/cancelled`` for a call still
waiting goes to the host as a ``cancel`` frame, and the call is never
answered, as MCP's cancellation asks; every other notification is ignored.
"""

from __future__ import annotations

import json
import os
import socket
import struct
import sys
import threading
from typing import Any, BinaryIO

ADDR_ENV = "OA_BRIDGE_ADDR"
TOKEN_ENV = "OA_BRIDGE_TOKEN"
LOOPBACK = "127.0.0.1"
MAX_LINE_BYTES = 1024 * 1024
MAX_FRAME_BYTES = 4 * 1024 * 1024
CONNECT_LIMIT_S = 10.0
DEFAULT_PROTOCOL_VERSION = "2025-06-18"
PROGRESS_EVERY_S = 20.0
SERVER_INFO = {"name": "openalgo", "version": "1"}

PARSE_ERROR = -32700
INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602
INTERNAL_ERROR = -32603

TOOLS_GONE = "OpenAlgo's tools are no longer available for this reply."
CALL_GONE = "OpenAlgo has closed the tools of this reply, so the call did not run."

_HEADER = struct.Struct(">I")

JsonObject = dict[str, Any]


class Refused(Exception):
    """The host did not accept this child's token, or could not be reached."""


def encode_frame(message: JsonObject) -> bytes:
    """One length-prefixed frame: a 4-byte big-endian length, then UTF-8 JSON."""
    body = json.dumps(message, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return _HEADER.pack(len(body)) + body


def _read_exact(sock: socket.socket, size: int) -> bytes | None:
    chunks = bytearray()
    while len(chunks) < size:
        chunk = sock.recv(size - len(chunks))
        if not chunk:
            return None
        chunks += chunk
    return bytes(chunks)


class HostLink:
    """The one connection to the bridge host. ``send`` may be called from any thread."""

    def __init__(self, sock: socket.socket) -> None:
        self._sock = sock
        self._send_lock = threading.Lock()

    def send(self, message: JsonObject) -> None:
        frame = encode_frame(message)
        with self._send_lock:
            self._sock.sendall(frame)

    def receive(self) -> JsonObject | None:
        """The next frame, or None once the host has closed the connection."""
        header = _read_exact(self._sock, _HEADER.size)
        if header is None:
            return None
        (size,) = _HEADER.unpack(header)
        if size > MAX_FRAME_BYTES:
            return None
        body = _read_exact(self._sock, size)
        if body is None:
            return None
        message = json.loads(body)
        return message if isinstance(message, dict) else None

    def close(self) -> None:
        try:
            self._sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        self._sock.close()


def _port(address: str) -> int:
    host, _, port = address.rpartition(":")
    if host != LOOPBACK or not port.isdigit() or not 0 < int(port) < 65536:
        raise Refused("the bridge address is not a loopback port")
    return int(port)


def connect(address: str, token: str) -> HostLink:
    """Connect to the host and prove ``token``.

    Raises:
        Refused: The address is not loopback, the host cannot be reached, or
            it closed the connection instead of accepting the token.
    """
    port = _port(address)
    try:
        sock = socket.create_connection((LOOPBACK, port), timeout=CONNECT_LIMIT_S)
    except OSError as exc:
        raise Refused("the bridge host could not be reached") from exc
    link = HostLink(sock)
    try:
        link.send({"type": "hello", "token": token})
        answer = link.receive()
    except (OSError, ValueError) as exc:
        link.close()
        raise Refused("the bridge host did not answer") from exc
    if answer is None or answer.get("type") != "welcome":
        link.close()
        raise Refused("the bridge host refused this token")
    sock.settimeout(None)
    return link


def _error(request_id: Any, code: int, message: str) -> JsonObject:
    return {"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": message}}


def _result(request_id: Any, result: Any) -> JsonObject:
    return {"jsonrpc": "2.0", "id": request_id, "result": result}


def _gone_answer(request_id: Any, kind: str) -> JsonObject:
    if kind == "list":
        return _error(request_id, INTERNAL_ERROR, TOOLS_GONE)
    return _result(request_id, {"content": [{"type": "text", "text": CALL_GONE}], "isError": True})


class Server:
    """Answers the CLI's requests; the host's answers arrive on :meth:`read_host`'s thread."""

    def __init__(self, link: HostLink, out: BinaryIO) -> None:
        self._link = link
        self._out = out
        self._write_lock = threading.Lock()
        self._lock = threading.Lock()
        self._pending: dict[int, tuple[Any, str]] = {}
        self._progress: dict[int, tuple[str | int, int]] = {}
        self._seq = 0
        self._host_gone = False
        self._stopped = threading.Event()

    def write(self, message: JsonObject) -> None:
        line = json.dumps(message, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        with self._write_lock:
            self._out.write(line + b"\n")
            self._out.flush()

    def handle_line(self, line: bytes) -> None:
        try:
            message = json.loads(line)
        except (ValueError, RecursionError):
            self.write(_error(None, PARSE_ERROR, "Parse error"))
            return
        if not isinstance(message, dict):
            self.write(_error(None, INVALID_REQUEST, "Invalid request"))
            return
        method = message.get("method")
        if "id" not in message:
            if method == "notifications/cancelled":
                params = message.get("params")
                self._cancel(params.get("requestId") if isinstance(params, dict) else None)
            return
        request_id = message["id"]
        if not isinstance(method, str):
            if "result" not in message and "error" not in message:
                self.write(_error(request_id, INVALID_REQUEST, "Invalid request"))
            return
        params = message.get("params")
        self._dispatch(request_id, method, params if isinstance(params, dict) else {})

    def _dispatch(self, request_id: Any, method: str, params: JsonObject) -> None:
        if method == "initialize":
            version = params.get("protocolVersion")
            self.write(
                _result(
                    request_id,
                    {
                        "protocolVersion": version
                        if isinstance(version, str) and version
                        else DEFAULT_PROTOCOL_VERSION,
                        "capabilities": {"tools": {"listChanged": False}},
                        "serverInfo": SERVER_INFO,
                    },
                )
            )
        elif method == "ping":
            self.write(_result(request_id, {}))
        elif method == "tools/list":
            self._forward(request_id, "list", {})
        elif method == "tools/call":
            name, arguments = params.get("name"), params.get("arguments", {})
            if not isinstance(name, str) or not isinstance(arguments, dict | None):
                self.write(_error(request_id, INVALID_PARAMS, "Invalid params"))
                return
            token = _progress_token(params)
            self._forward(
                request_id,
                "call",
                {"name": name, "arguments": arguments or {}, "progress": token is not None},
                token,
            )
        else:
            self.write(_error(request_id, METHOD_NOT_FOUND, f"Method not found: {method}"))

    def _forward(
        self, request_id: Any, kind: str, payload: JsonObject, token: str | int | None = None
    ) -> None:
        with self._lock:
            gone = self._host_gone
            if not gone:
                self._seq += 1
                seq = self._seq
                self._pending[seq] = (request_id, kind)
                if token is not None:
                    self._progress[seq] = (token, 0)
        if gone:
            self.write(_gone_answer(request_id, kind))
            return
        try:
            self._link.send({"type": kind, "id": seq, **payload})
        except OSError:
            self.host_lost()

    def _cancel(self, request_id: Any) -> None:
        """Withdraw the waiting call the engine sent as ``request_id``, if there is one."""
        if request_id is None or isinstance(request_id, bool):
            return
        with self._lock:
            seq = next(
                (
                    seq
                    for seq, (waiting, kind) in self._pending.items()
                    if kind == "call" and waiting == request_id
                ),
                None,
            )
            if seq is None or self._host_gone:
                return
            del self._pending[seq]
            self._progress.pop(seq, None)
        try:
            self._link.send({"type": "cancel", "id": seq})
        except OSError:
            self.host_lost()

    def read_host(self) -> None:
        """Relay the host's answers until it closes the connection."""
        try:
            while True:
                message = self._link.receive()
                if message is None:
                    return
                self._answer(message)
        except (OSError, ValueError):
            return
        finally:
            self.host_lost()

    def _answer(self, message: JsonObject) -> None:
        seq = message.get("id")
        with self._lock:
            entry = self._pending.pop(seq, None) if isinstance(seq, int) else None
            self._progress.pop(seq, None)
        if entry is None:
            return
        request_id, kind = entry
        if kind == "list" and message.get("type") == "tools":
            self.write(_result(request_id, {"tools": message.get("tools") or []}))
        elif kind == "call" and message.get("type") == "result":
            self.write(_result(request_id, message.get("result")))
        else:
            self.write(_gone_answer(request_id, kind))

    def host_lost(self) -> None:
        with self._lock:
            self._host_gone = True
            pending = list(self._pending.values())
            self._pending.clear()
            self._progress.clear()
        for request_id, kind in pending:
            self.write(_gone_answer(request_id, kind))

    def report_progress(self) -> None:
        """Send progress for every waiting call that asked for it, until :meth:`stop`.

        Sent under the lock an answer takes its call out under, so no progress
        for a call follows its answer.
        """
        while not self._stopped.wait(PROGRESS_EVERY_S):
            with self._lock:
                for seq, (token, sent) in list(self._progress.items()):
                    self._progress[seq] = (token, sent + 1)
                    self.write(
                        {
                            "jsonrpc": "2.0",
                            "method": "notifications/progress",
                            "params": {"progressToken": token, "progress": sent + 1},
                        }
                    )

    def stop(self) -> None:
        self._stopped.set()


def _progress_token(params: JsonObject) -> str | int | None:
    meta = params.get("_meta")
    token = meta.get("progressToken") if isinstance(meta, dict) else None
    if isinstance(token, bool) or not isinstance(token, str | int):
        return None
    return token


def serve(stdin: BinaryIO, server: Server) -> None:
    """Read requests until stdin closes. A line over :data:`MAX_LINE_BYTES` is refused."""
    while True:
        line = stdin.readline(MAX_LINE_BYTES + 1)
        if not line:
            return
        if len(line) > MAX_LINE_BYTES:
            while line and not line.endswith(b"\n"):
                line = stdin.readline(MAX_LINE_BYTES)
            server.write(_error(None, INVALID_REQUEST, "Request too large"))
            continue
        line = line.strip()
        if line:
            server.handle_line(line)


def main() -> int:
    try:
        link = connect(os.environ.get(ADDR_ENV, ""), os.environ.get(TOKEN_ENV, ""))
    except Refused as exc:
        sys.stderr.write(f"OpenAlgo bridge: {exc}\n")
        return 2
    server = Server(link, sys.stdout.buffer)
    reader = threading.Thread(target=server.read_host, name="bridge-host", daemon=True)
    reader.start()
    threading.Thread(target=server.report_progress, name="bridge-progress", daemon=True).start()
    try:
        serve(sys.stdin.buffer, server)
    finally:
        server.stop()
        link.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
