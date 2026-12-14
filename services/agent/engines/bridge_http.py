"""The bridge's MCP endpoint over HTTP, for an engine that takes MCP servers only by URL.

MCP's streamable HTTP transport, the part an engine's client needs: each
JSON-RPC message is one ``POST`` to the endpoint, a request answered with one
``application/json`` response and a notification or response with ``202``.
No ``GET`` stream, no MCP session id and no chunked bodies. Pure functions
over bytes: ``bridge_host`` owns the sockets, the session and the calls.

Security invariant: every request must name the endpoint's own loopback
address and port in ``Host`` (a page that rebinds a name to 127.0.0.1 sends
its own name) and carry the turn's bearer token, compared in constant time.
A refused request gets a fixed answer that repeats nothing it sent, and the
connection closes once it is written.
"""

from __future__ import annotations

import hmac
import json
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from services.agent.engines.bridge_child import DEFAULT_PROTOCOL_VERSION, SERVER_INFO

PATH = "/mcp"
HEAD_MAX_BYTES = 4096
MAX_HEADERS = 32

PARSE_ERROR = -32700
INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602

_REASONS = {
    200: "OK",
    202: "Accepted",
    400: "Bad Request",
    401: "Unauthorized",
    403: "Forbidden",
    404: "Not Found",
    405: "Method Not Allowed",
    411: "Length Required",
    413: "Content Too Large",
    431: "Request Header Fields Too Large",
    501: "Not Implemented",
}
_SINGLE = ("host", "authorization", "content-length", "transfer-encoding")


class Refused(Exception):
    """The request is refused with ``status``; the connection closes after the answer."""

    def __init__(self, status: int) -> None:
        super().__init__(status)
        self.status = status


@dataclass(frozen=True)
class Head:
    """A request's line and headers; header names lower case."""

    method: str
    target: str
    headers: Mapping[str, str]
    size: int

    @property
    def body_length(self) -> int:
        """The ``Content-Length`` of a ``POST``.

        Raises:
            Refused: A chunked body, or no length.
        """
        if "transfer-encoding" in self.headers:
            raise Refused(501)
        raw = self.headers.get("content-length")
        if raw is None or not raw.isdigit() or len(raw) > 9:
            raise Refused(411)
        return int(raw)


def parse_head(buffer: bytes | bytearray) -> Head | None:
    """The request head at the start of ``buffer``, or None until it is complete.

    Raises:
        Refused: The head is malformed, too long, or repeats a header that must
            be single.
    """
    end = buffer.find(b"\r\n\r\n", 0, HEAD_MAX_BYTES + 4)
    if end < 0:
        if len(buffer) > HEAD_MAX_BYTES:
            raise Refused(431)
        return None
    try:
        text = bytes(buffer[:end]).decode("ascii")
    except UnicodeDecodeError:
        raise Refused(400) from None
    lines = text.split("\r\n")
    parts = lines[0].split(" ")
    if len(parts) != 3 or parts[2] not in ("HTTP/1.1", "HTTP/1.0") or len(lines) > MAX_HEADERS:
        raise Refused(400)
    headers: dict[str, str] = {}
    for line in lines[1:]:
        name, colon, value = line.partition(":")
        name = name.strip().lower()
        if not colon or not name or name != name.strip() or " " in name:
            raise Refused(400)
        if name in _SINGLE and name in headers:
            raise Refused(400)
        headers[name] = value.strip()
    return Head(method=parts[0], target=parts[1], headers=headers, size=end + 4)


def check(head: Head, port: int, token: str) -> None:
    """Refuse a request for another host, without the turn's token, or for another path.

    Raises:
        Refused: 403 for the host, 401 for the token, 404 for the path and 405
            for a method other than ``POST``.
    """
    if head.headers.get("host") != f"127.0.0.1:{port}":
        raise Refused(403)
    sent = head.headers.get("authorization", "").encode("utf-8", "surrogateescape")
    if not hmac.compare_digest(sent, f"Bearer {token}".encode("ascii")):
        raise Refused(401)
    if head.target != PATH:
        raise Refused(404)
    if head.method != "POST":
        raise Refused(405)


def response(
    status: int, message: Mapping[str, Any] | None = None, *, close: bool = False
) -> bytes:
    """One HTTP/1.1 response carrying ``message`` as JSON, or no body."""
    body = (
        json.dumps(message, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        if message is not None
        else b""
    )
    lines = [f"HTTP/1.1 {status} {_REASONS[status]}", f"Content-Length: {len(body)}"]
    if message is not None:
        lines.append("Content-Type: application/json")
    if status == 405:
        lines.append("Allow: POST")
    if close:
        lines.append("Connection: close")
    return ("\r\n".join(lines) + "\r\n\r\n").encode("ascii") + body


def refusal(status: int) -> bytes:
    return response(status, close=True)


def result(request_id: Any, value: Any) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": request_id, "result": value}


def error(request_id: Any, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": message}}


@dataclass(frozen=True)
class Forward:
    """A request the session answers: its tool list, or one call."""

    request_id: Any
    kind: str
    name: str = ""
    arguments: Mapping[str, Any] | None = None


def route(body: bytes) -> bytes | Forward:
    """The response to one ``POST`` body, or the request the session must answer.

    Mirrors ``bridge_child``'s stdio server: ``initialize`` and ``ping`` are
    answered here, a notification or a response is accepted, a batch or an
    unknown method is refused in JSON-RPC.
    """
    try:
        message = json.loads(body)
    except (ValueError, RecursionError):
        return response(400, error(None, PARSE_ERROR, "Parse error"))
    if not isinstance(message, dict):
        return response(400, error(None, INVALID_REQUEST, "Invalid request"))
    method = message.get("method")
    if "id" not in message:
        return response(202)
    request_id = message["id"]
    if not isinstance(method, str):
        if "result" in message or "error" in message:
            return response(202)
        return response(400, error(request_id, INVALID_REQUEST, "Invalid request"))
    raw_params = message.get("params")
    params = raw_params if isinstance(raw_params, dict) else {}
    if method == "initialize":
        version = params.get("protocolVersion")
        return response(
            200,
            result(
                request_id,
                {
                    "protocolVersion": version
                    if isinstance(version, str) and version
                    else DEFAULT_PROTOCOL_VERSION,
                    "capabilities": {"tools": {"listChanged": False}},
                    "serverInfo": SERVER_INFO,
                },
            ),
        )
    if method == "ping":
        return response(200, result(request_id, {}))
    if method == "tools/list":
        return Forward(request_id, "list")
    if method == "tools/call":
        name, arguments = params.get("name"), params.get("arguments", {})
        if not isinstance(name, str) or not isinstance(arguments, dict | None):
            return response(200, error(request_id, INVALID_PARAMS, "Invalid params"))
        return Forward(request_id, "call", name, arguments or {})
    return response(200, error(request_id, METHOD_NOT_FOUND, f"Method not found: {method[:80]}"))


def answer(request_id: Any, message: Mapping[str, Any]) -> bytes:
    """The response carrying the session's answer ``message`` to the request ``request_id``."""
    if message.get("type") == "tools":
        return response(200, result(request_id, {"tools": message.get("tools") or []}))
    return response(200, result(request_id, message.get("result")))
