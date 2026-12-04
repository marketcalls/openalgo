"""NDJSON JSON-RPC 2.0 with a child process, read from a real thread.

Codex's app-server and the ACP agents speak one JSON message per line on stdin
and stdout. :class:`Channel` sends requests and notifications and waits for a
request's answer, bounded in time and in memory: a line that is not a JSON
object is skipped, a line over :data:`MAX_LINE_BYTES` is dropped with one
warning, and a child that writes more than ``output_cap`` bytes in all ends the
channel. A request the child sends is answered ``-32601`` (method not found).
Nothing a child writes is logged: an answer can carry an email or a path.

Every wait blocks its OS thread, so a channel is used only from a real thread
from ``utils.real_threading``, never from the eventlet hub.
"""

from __future__ import annotations

import json
import time
from typing import Any

from services.agent.engines.procs import PROBE_POLL_S, PipeReader
from utils import real_threading
from utils.logging import get_logger

logger = get_logger(__name__)

MAX_LINE_BYTES = 1024 * 1024
METHOD_NOT_FOUND = -32601
_READ_CHUNK = 64 * 1024


class ChannelClosed(Exception):
    """The child exited, closed its output, stopped reading, or wrote past the cap."""


class RpcError(Exception):
    """The child answered a request with a JSON-RPC error. Only its code is kept."""

    def __init__(self, code: object) -> None:
        self.code = code if type(code) is int else None
        super().__init__(f"JSON-RPC error {self.code}")


def _decode(line: bytes) -> dict[str, Any] | None:
    try:
        message = json.loads(line)
    except (ValueError, RecursionError):
        return None
    return message if isinstance(message, dict) else None


class Channel:
    """One child's stdin and stdout as a JSON-RPC connection.

    Args:
        proc: A child started by :func:`services.agent.engines.procs.spawn`
            with both stdin and stdout piped.
        output_cap: Bytes the child may write in all before the channel ends.
    """

    def __init__(self, proc: Any, *, output_cap: int) -> None:
        self._proc = proc
        self._reader = PipeReader(proc.stdout)
        self._pending = bytearray()
        self._read_total = 0
        self._output_cap = output_cap
        self._dropping_line = False
        self._warned_long_line = False
        self._next_id = 1

    def notify(self, method: str, params: object = None) -> None:
        """Send a notification, which gets no answer."""
        message: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            message["params"] = params
        self._write(message)

    def request(self, method: str, params: object, *, deadline: float) -> Any:
        """Send a request and return its ``result``.

        Raises:
            RpcError: The child answered with an error.
            ChannelClosed: The child went away first.
            TimeoutError: ``deadline`` (a ``time.monotonic()`` value) passed first.
        """
        request_id = self._next_id
        self._next_id += 1
        self._write({"jsonrpc": "2.0", "id": request_id, "method": method, "params": params})
        while True:
            message = self._next_message(deadline)
            if "method" in message:
                if "id" in message:
                    self._refuse(message["id"])
                continue
            if type(message.get("id")) is int and message["id"] == request_id:
                if "error" in message:
                    error = message["error"]
                    raise RpcError(error.get("code") if isinstance(error, dict) else None)
                return message.get("result")

    def _refuse(self, request_id: object) -> None:
        self._write(
            {
                "jsonrpc": "2.0",
                "id": request_id,
                "error": {"code": METHOD_NOT_FOUND, "message": "Method not found"},
            }
        )

    def _write(self, message: dict[str, Any]) -> None:
        line = json.dumps(message, separators=(",", ":")).encode("utf-8") + b"\n"
        try:
            self._proc.stdin.write(line)
            self._proc.stdin.flush()
        except (OSError, ValueError) as exc:
            raise ChannelClosed("the child stopped reading") from exc

    def _next_message(self, deadline: float) -> dict[str, Any]:
        while True:
            line = self._take_line()
            if line is not None:
                message = _decode(line)
                if message is not None:
                    return message
                continue
            if self._reader.eof:
                raise ChannelClosed("the child closed its output")
            if time.monotonic() >= deadline:
                raise TimeoutError
            if not self._pull():
                real_threading.sleep(PROBE_POLL_S)

    def _pull(self) -> bool:
        data = self._reader.read(_READ_CHUNK)
        if not data:
            return False
        self._read_total += len(data)
        if self._read_total > self._output_cap:
            raise ChannelClosed("the child wrote more than the channel keeps")
        self._pending += data
        return True

    def _take_line(self) -> bytes | None:
        """The next whole line, ``b""`` for a dropped one, or None until more arrives."""
        end = self._pending.find(b"\n")
        if end < 0:
            if len(self._pending) > MAX_LINE_BYTES:
                self._pending.clear()
                self._dropping_line = True
                self._warn_long_line()
            return None
        line = bytes(self._pending[:end])
        del self._pending[: end + 1]
        if self._dropping_line or end > MAX_LINE_BYTES:
            self._dropping_line = False
            self._warn_long_line()
            return b""
        return line

    def _warn_long_line(self) -> None:
        if not self._warned_long_line:
            self._warned_long_line = True
            logger.warning(f"An engine wrote a line over {MAX_LINE_BYTES} bytes; it was dropped")
