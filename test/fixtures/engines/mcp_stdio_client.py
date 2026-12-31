"""A small MCP client over stdio, standard library only.

It starts a server from an ``mcpServers`` entry (``command``, ``args``,
``env``) the way a CLI does, with the caller's environment plus the entry's
``env``, and speaks newline-delimited JSON-RPC 2.0 to it. The bridge tests use
it to drive ``bridge_child.py``; a fake CLI can use it to act as the MCP client
of the server its ``mcp.json`` mounts.
"""

from __future__ import annotations

import json
import os
import queue
import subprocess
import threading
import time


class McpClientError(Exception):
    pass


class StdioMcpClient:
    def __init__(self, command, args=(), env=None, cwd=None, base_env=None):
        full_env = dict(os.environ if base_env is None else base_env)
        full_env.update(env or {})
        self.proc = subprocess.Popen(
            [command, *args],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=full_env,
            cwd=cwd,
        )
        if self.proc.stdin is None or self.proc.stdout is None or self.proc.stderr is None:
            raise McpClientError("the server was started without its pipes")
        self._stdin = self.proc.stdin
        self._stdout = self.proc.stdout
        self._stderr = self.proc.stderr
        self._lines: queue.Queue = queue.Queue()
        self._kept: dict = {}
        self._next_id = 0
        self._lock = threading.Lock()
        self._reader = threading.Thread(target=self._pump, daemon=True)
        self._reader.start()
        self.stderr = b""

    @classmethod
    def from_entry(cls, entry, cwd=None, base_env=None):
        return cls(
            entry["command"],
            entry.get("args") or (),
            env=entry.get("env"),
            cwd=cwd,
            base_env=base_env,
        )

    def _pump(self):
        for line in self._stdout:
            self._lines.put(line)
        self._lines.put(None)

    def send_raw(self, data: bytes) -> None:
        self._stdin.write(data)
        self._stdin.flush()

    def send(self, message: dict) -> None:
        self.send_raw(json.dumps(message).encode("utf-8") + b"\n")

    def notify(self, method, params=None):
        message = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            message["params"] = params
        self.send(message)

    def send_request(self, method, params=None):
        with self._lock:
            self._next_id += 1
            request_id = self._next_id
        message = {"jsonrpc": "2.0", "id": request_id, "method": method}
        if params is not None:
            message["params"] = params
        self.send(message)
        return request_id

    def read(self, timeout=30.0):
        """The next message the server wrote, or None once its stdout closed."""
        try:
            line = self._lines.get(timeout=timeout)
        except queue.Empty:
            raise McpClientError(f"no answer within {timeout} s") from None
        if line is None:
            self._lines.put(None)
            return None
        return json.loads(line)

    def wait_for(self, request_id, timeout=30.0):
        deadline = time.monotonic() + timeout
        while request_id not in self._kept:
            message = self.read(max(0.01, deadline - time.monotonic()))
            if message is None:
                raise McpClientError("the server closed its output")
            self._kept[message.get("id")] = message
        return self._kept.pop(request_id)

    def request(self, method, params=None, timeout=30.0):
        return self.wait_for(self.send_request(method, params), timeout)

    def initialize(self, version="2025-06-18"):
        answer = self.request(
            "initialize",
            {
                "protocolVersion": version,
                "capabilities": {},
                "clientInfo": {"name": "test-client", "version": "1"},
            },
        )
        self.notify("notifications/initialized")
        return answer

    def list_tools(self):
        return self.request("tools/list")["result"]["tools"]

    def call_tool(self, name, arguments=None, timeout=None):
        """Waits ``MCP_TOOL_TIMEOUT`` milliseconds by default, as Claude Code does."""
        if timeout is None:
            timeout = float(os.environ.get("MCP_TOOL_TIMEOUT") or 60000) / 1000
        return self.request(
            "tools/call", {"name": name, "arguments": arguments or {}}, timeout=timeout
        )["result"]

    def close(self, timeout=15.0):
        """Close stdin and wait for the server to exit; its exit code."""
        try:
            self._stdin.close()
        except OSError:
            pass
        try:
            code = self.proc.wait(timeout)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            code = self.proc.wait(timeout)
        self._reader.join(timeout)
        self.stderr = self._stderr.read()
        self._stdout.close()
        self._stderr.close()
        return code
