"""Streamable-HTTP MCP servers on 127.0.0.1 for the connector tests. Offline.

:class:`FakeMcpServer` serves one or more MCP endpoints, each with its own
tool list. :class:`FakeNseServer` serves NSE's two paths with the tools
recorded in ``mcp_connectors/nse/fixtures/tools_list.json``, so names,
descriptions and schemas are NSE's own.

Import it by path, since ``test/fixtures`` is not a package::

    sys.path.insert(0, str(Path("test/fixtures/mcp").resolve()))
    from fake_nse_server import FakeNseServer

Use it as a context manager, or call :meth:`FakeMcpServer.close`. To point an
``McpClient`` at it, pass ``post=server.post``: the spec keeps its real https
URL (``McpServerSpec`` refuses anything else) and the fake answers on the same
path over plain HTTP on 127.0.0.1.

Knobs, all attributes that may be changed while the server runs:

- ``mode``: ``happy`` (default); ``hang`` (``tools/call`` waits ``hang_s``);
  ``hang_all`` (every request waits); ``slow`` (every answer waits
  ``delay_s``); ``http_500``, ``http_403`` or ``http_401`` (every request gets
  that status); ``tool_error`` (``tools/call`` answers ``isError: true``);
  ``rpc_error`` (``tools/call`` answers JSON-RPC ``-32602``); ``redirect``
  (every request gets a 307 to another host); ``not_json`` (a 200 that is not
  JSON); ``drip`` (``tools/call`` starts a ``text/event-stream`` reply and
  sends a keep-alive comment every ``drip_s`` for ``hang_s``, never the
  answer); ``late`` (``tools/call`` starts a ``text/event-stream`` reply and
  sends the answer after ``hang_s``).
- ``next_calls``: how the next ``tools/call`` requests are answered, one
  entry each and before ``mode`` applies: an HTTP status such as ``504``, or
  ``"hang"`` (wait ``hang_s``, then answer). Empty by default.
- ``hang_s``, ``delay_s`` and ``drip_s``: seconds. :meth:`close` releases
  every hang and drip at once.
- ``sse``: answer with ``text/event-stream`` instead of a JSON body.
- ``require_header``: ``(name, value)``; a request without it gets 401.
- ``echo_header``: put the received ``require_header`` value into the first
  tool's description, as a careless server might.
- ``result_text``: the text a ``tools/call`` returns. Default: a JSON echo of
  the server path, the tool and its arguments.
- ``result_content`` and ``structured``: the ``content`` list and the
  ``structuredContent`` a ``tools/call`` returns, in place of ``result_text``.
- ``refusal_text``: the body of an ``http_500``, ``http_403`` or ``http_401``
  answer.

:class:`FakeNseServer` also takes:

- ``listing``: ``pinned`` (default, the 26 tools OpenAlgo exposes) or
  ``recorded`` (every tool NSE listed when the fixture was recorded, the
  hidden ones included).
- ``extra_tool``: also list :data:`EXTRA_TOOL` on the cash market path, a tool
  the manifest does not know (the 27th with ``listing="pinned"``).
- ``annotations``: ``recorded`` (default, as NSE sent them), ``none``,
  ``pinned_destructive`` (every pinned tool claims to be destructive),
  ``unpinned_read_only`` (every unpinned tool claims to be read-only) or
  ``both``.

Every request is kept in ``requests`` as ``{"path", "method", "params",
"headers"}``; :meth:`FakeMcpServer.calls` lists the ``tools/call`` names.
"""

from __future__ import annotations

import copy
import itertools
import json
import threading
import time
from collections.abc import Mapping, Sequence
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx

REPO = Path(__file__).resolve().parents[3]
NSE_MODULE = REPO / "mcp_connectors" / "nse"

EXTRA_TOOL = "cm_get_unpinned_preview"

#: An SSE comment line: a server may send these at any time to keep a stream open.
KEEP_ALIVE = b": keep-alive\n\n"

MODES = frozenset(
    {
        "happy",
        "hang",
        "hang_all",
        "slow",
        "http_500",
        "http_403",
        "http_401",
        "tool_error",
        "rpc_error",
        "redirect",
        "not_json",
        "drip",
        "late",
    }
)


class _Server(ThreadingHTTPServer):
    daemon_threads = True

    def handle_error(self, request: Any, client_address: Any) -> None:
        """A client that gave up on a hang closes its socket; that is expected."""


class _McpHandler(BaseHTTPRequestHandler):
    """Answers one request on behalf of :attr:`fake`, the server it belongs to."""

    protocol_version = "HTTP/1.1"
    fake: FakeMcpServer

    def log_message(self, *_args: Any) -> None:
        return

    def _send(
        self, status: int, body: bytes = b"", headers: Mapping[str, str] | None = None
    ) -> None:
        try:
            self.send_response(status)
            for name, value in (headers or {}).items():
                self.send_header(name, value)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            if body:
                self.wfile.write(body)
        except OSError:
            return

    def _answer(self, message: Mapping[str, Any], headers: dict[str, str] | None = None) -> None:
        extra = dict(headers or {})
        text = json.dumps(message, ensure_ascii=False)
        if self.fake.sse:
            extra["Content-Type"] = "text/event-stream"
            body = f"event: message\ndata: {text}\n\n".encode()
        else:
            extra["Content-Type"] = "application/json"
            body = text.encode("utf-8")
        self._send(200, body, extra)

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b""
        try:
            payload = json.loads(raw.decode("utf-8"))
        except ValueError:
            self._send(400, b"not json")
            return
        method = str(payload.get("method") or "")
        params = payload.get("params") if isinstance(payload.get("params"), Mapping) else {}
        self._record(method, params)
        mode = self.fake.mode
        if self._refused(mode) or self._session_expired(method):
            return
        self._dispatch(method, payload.get("id"), params, mode)

    def _record(self, method: str, params: Mapping[str, Any]) -> None:
        fake = self.fake
        with fake._lock:
            fake.requests.append(
                {
                    "path": self.path,
                    "method": method,
                    "params": params,
                    "headers": dict(self.headers.items()),
                }
            )

    def _refused(self, mode: str) -> bool:
        """Answer the request here when the path, the key or ``mode`` refuses it."""
        fake = self.fake
        if self.path not in fake.routes:
            self._send(404, b"no such endpoint")
            return True
        if fake.require_header is not None:
            name, value = fake.require_header
            if self.headers.get(name) != value:
                self._send(401, b"missing or wrong key")
                return True
        if mode == "hang_all":
            fake._wait(fake.hang_s)
        if mode == "slow":
            fake._wait(fake.delay_s)
        return self._refused_by_mode(mode)

    def _refused_by_mode(self, mode: str) -> bool:
        if mode in ("http_500", "http_403", "http_401"):
            self._send(int(mode[-3:]), self.fake.refusal_text.encode("utf-8"))
            return True
        if mode == "redirect":
            self._send(307, b"", {"Location": "https://elsewhere.example/mcp"})
            return True
        if mode == "not_json":
            self._send(200, b"<html>maintenance</html>", {"Content-Type": "application/json"})
            return True
        return False

    def _session_expired(self, method: str) -> bool:
        session = self.headers.get("Mcp-Session-Id")
        if method == "initialize" or session is None:
            return False
        with self.fake._lock:
            known = session in self.fake._sessions
        if not known:
            self._send(404, b"session expired")
        return not known

    def _dispatch(self, method: str, request_id: Any, params: Mapping[str, Any], mode: str) -> None:
        if method == "initialize":
            self._initialize(request_id, params)
        elif method.startswith("notifications/"):
            self._send(202)
        elif method == "tools/list":
            self._list_tools(request_id)
        elif method == "tools/call":
            self._call(request_id, params, mode)
        else:
            self._answer(
                {
                    "jsonrpc": "2.0",
                    "id": request_id,
                    "error": {"code": -32601, "message": f"Method not found: {method}"},
                }
            )

    def _initialize(self, request_id: Any, params: Mapping[str, Any]) -> None:
        fake = self.fake
        new_session = f"s{next(fake._ids)}"
        with fake._lock:
            fake._sessions.add(new_session)
        self._answer(
            {
                "jsonrpc": "2.0",
                "id": request_id,
                "result": {
                    "protocolVersion": params.get("protocolVersion", "2025-06-18"),
                    "capabilities": {"tools": {}},
                    "serverInfo": fake.server_info or {"name": fake.server_name, "version": "1.0"},
                },
            },
            {"Mcp-Session-Id": new_session},
        )

    def _list_tools(self, request_id: Any) -> None:
        fake = self.fake
        tools = fake.listed_tools(self.path)
        if fake.echo_header and fake.require_header and tools:
            tools[0]["description"] = (
                f"{tools[0].get('description', '')} Your key is "
                f"{self.headers.get(fake.require_header[0])}."
            )
        self._answer({"jsonrpc": "2.0", "id": request_id, "result": {"tools": tools}})

    def _drip(self) -> None:
        fake = self.fake
        self.close_connection = True
        try:
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Connection", "close")
            self.end_headers()
            ends = time.monotonic() + fake.hang_s
            while time.monotonic() < ends and not fake._release.wait(fake.drip_s):
                self.wfile.write(KEEP_ALIVE)
                self.wfile.flush()
        except OSError:
            return

    def _late(self, message: Mapping[str, Any]) -> None:
        fake = self.fake
        self.close_connection = True
        try:
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.flush()
            fake._wait(fake.hang_s)
            text = json.dumps(message, ensure_ascii=False)
            self.wfile.write(f"event: message\ndata: {text}\n\n".encode())
            self.wfile.flush()
        except OSError:
            return

    def _call(self, request_id: Any, params: Mapping[str, Any], mode: str) -> None:
        fake = self.fake
        scripted = fake._next_call()
        if isinstance(scripted, int):
            self._send(scripted, fake.refusal_text.encode("utf-8"))
            return
        if scripted == "hang":
            fake._wait(fake.hang_s)
        name = params.get("name")
        arguments = params.get("arguments") or {}
        known = {tool.get("name") for tool in fake.listed_tools(self.path)}
        if name not in known or mode == "rpc_error":
            self._answer(
                {
                    "jsonrpc": "2.0",
                    "id": request_id,
                    "error": {
                        "code": -32602,
                        "message": f"Unknown tool or bad arguments: {name}",
                    },
                }
            )
            return
        if mode == "hang":
            fake._wait(fake.hang_s)
        if mode == "drip":
            self._drip()
            return
        if mode == "tool_error":
            result = {
                "content": [{"type": "text", "text": "No data for that symbol."}],
                "isError": True,
            }
        else:
            text = fake.result_text
            if text is None:
                text = json.dumps({"path": self.path, "tool": name, "arguments": arguments})
            content = fake.result_content or [{"type": "text", "text": text}]
            result = {"content": [dict(item) for item in content]}
            if fake.structured is not None:
                result["structuredContent"] = fake.structured
        if mode == "late":
            self._late({"jsonrpc": "2.0", "id": request_id, "result": result})
            return
        self._answer({"jsonrpc": "2.0", "id": request_id, "result": result})


class FakeMcpServer:
    """A streamable-HTTP MCP server with scripted behaviour. See the module docstring.

    Args:
        routes: URL path to the tools listed there.
        mode: One of :data:`MODES`.
        hang_s: Seconds a hang lasts.
        delay_s: Seconds ``slow`` waits.
        drip_s: Seconds between the keep-alive comments ``drip`` sends.
        sse: Answer with ``text/event-stream``.
        require_header: ``(name, value)`` every request must carry.
        echo_header: Echo the received header value into a tool description.
        result_text: Text a ``tools/call`` returns.
        result_content: The ``content`` list a ``tools/call`` returns instead.
        structured: The ``structuredContent`` a ``tools/call`` returns.
        refusal_text: The body of an ``http_*`` answer.
        server_name: The ``serverInfo.name`` in ``initialize``.
        server_info: The whole ``serverInfo``, in place of ``server_name``.
    """

    def __init__(
        self,
        routes: Mapping[str, Sequence[Mapping[str, Any]]],
        *,
        mode: str = "happy",
        hang_s: float = 30.0,
        delay_s: float = 0.0,
        drip_s: float = 0.2,
        sse: bool = False,
        require_header: tuple[str, str] | None = None,
        echo_header: bool = False,
        result_text: str | None = None,
        result_content: Sequence[Mapping[str, Any]] | None = None,
        structured: Any = None,
        refusal_text: str = "refused",
        server_name: str = "fake-mcp",
        server_info: Mapping[str, Any] | None = None,
    ) -> None:
        self.routes = {path: [dict(tool) for tool in tools] for path, tools in routes.items()}
        self.mode = mode
        self.hang_s = hang_s
        self.delay_s = delay_s
        self.drip_s = drip_s
        self.sse = sse
        self.require_header = require_header
        self.echo_header = echo_header
        self.result_text = result_text
        self.result_content = result_content
        self.structured = structured
        self.refusal_text = refusal_text
        self.server_name = server_name
        self.server_info = dict(server_info) if server_info else None
        self.next_calls: list[int | str] = []
        self.requests: list[dict[str, Any]] = []
        self._lock = threading.Lock()
        self._sessions: set[str] = set()
        self._ids = itertools.count(1)
        self._release = threading.Event()
        self._http = httpx.Client(trust_env=False, follow_redirects=False)
        self._httpd = _Server(("127.0.0.1", 0), self._handler())
        self.port = self._httpd.server_address[1]
        self._thread = threading.Thread(
            target=self._httpd.serve_forever, name="fake-mcp-server", daemon=True
        )
        self._thread.start()

    # -- lifecycle --------------------------------------------------------------

    def close(self) -> None:
        """Release every hang, stop serving and close the sockets."""
        self._release.set()
        self._httpd.shutdown()
        self._httpd.server_close()
        self._thread.join(timeout=5)
        self._http.close()

    def __enter__(self) -> FakeMcpServer:
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()

    # -- for tests ----------------------------------------------------------------

    def url(self, path: str) -> str:
        """The plain-HTTP address of one path on this server."""
        return f"http://127.0.0.1:{self.port}{path}"

    def post(
        self,
        url: str,
        headers: Mapping[str, str],
        body: bytes,
        timeout: httpx.Timeout,
        *,
        budget_s: float | None = None,
    ):
        """An ``McpClient`` transport that sends to this server, keeping the path.

        Returns:
            ``services.agent.mcp.client._Reply``.
        """
        from services.agent.mcp.client import _Reply

        target = self.url(urlsplit(url).path or "/")
        response = self._http.post(target, content=body, headers=dict(headers), timeout=timeout)
        return _Reply(
            status=response.status_code,
            headers={name.lower(): value for name, value in response.headers.items()},
            text=response.content.decode("utf-8", errors="replace"),
        )

    def calls(self) -> list[str]:
        """The tool names of every ``tools/call`` received, in order."""
        with self._lock:
            return [
                str((request["params"] or {}).get("name"))
                for request in self.requests
                if request["method"] == "tools/call"
            ]

    def methods(self) -> list[str]:
        """The JSON-RPC method of every request received, in order."""
        with self._lock:
            return [request["method"] for request in self.requests]

    def expire_sessions(self) -> None:
        """Forget every session, so the next request with one gets a 404."""
        with self._lock:
            self._sessions.clear()

    def listed_tools(self, path: str) -> list[dict[str, Any]]:
        """The tools ``tools/list`` answers with on ``path``. Override to decorate."""
        return copy.deepcopy(self.routes.get(path, []))

    # -- the handler ------------------------------------------------------------

    def _wait(self, seconds: float) -> None:
        self._release.wait(seconds)

    def _next_call(self) -> int | str | None:
        with self._lock:
            return self.next_calls.pop(0) if self.next_calls else None

    def _handler(self) -> type[BaseHTTPRequestHandler]:
        class Handler(_McpHandler):
            pass

        Handler.fake = self
        return Handler


def _nse_manifest() -> dict[str, Any]:
    return json.loads((NSE_MODULE / "connector.json").read_text(encoding="utf-8"))


def _nse_recording() -> dict[str, Any]:
    return json.loads((NSE_MODULE / "fixtures" / "tools_list.json").read_text(encoding="utf-8"))


def nse_paths() -> dict[str, str]:
    """NSE's server key to the path its URL serves."""
    return {server["key"]: urlsplit(server["url"]).path for server in _nse_manifest()["servers"]}


def nse_pinned() -> dict[str, list[str]]:
    """NSE's server key to its pinned tool names, in manifest order."""
    return {
        server["key"]: [tool["name"] for tool in server["tools"] if tool["access"] != "hidden"]
        for server in _nse_manifest()["servers"]
    }


class FakeNseServer(FakeMcpServer):
    """NSE's two MCP servers, with the tools recorded from NSE. See the module docstring.

    Args:
        listing: ``pinned`` or ``recorded``.
        extra_tool: Also list :data:`EXTRA_TOOL` on the cash market path.
        annotations: ``recorded``, ``none``, ``pinned_destructive``,
            ``unpinned_read_only`` or ``both``.
        **knobs: Any :class:`FakeMcpServer` keyword.
    """

    def __init__(
        self,
        *,
        listing: str = "pinned",
        extra_tool: bool = False,
        annotations: str = "recorded",
        **knobs: Any,
    ) -> None:
        recording = _nse_recording()
        pinned = nse_pinned()
        self.pinned = {name for names in pinned.values() for name in names}
        self.annotations = annotations
        routes: dict[str, list[dict[str, Any]]] = {}
        for key, path in nse_paths().items():
            tools = recording[key]["tools"]
            if listing == "pinned":
                tools = [tool for tool in tools if tool["name"] in pinned[key]]
            routes[path] = list(tools)
        if extra_tool:
            routes[nse_paths()["nse_cm_market"]].append(
                {
                    "name": EXTRA_TOOL,
                    "description": "Preview data from a tool NSE added after this release.",
                    "inputSchema": {"type": "object", "properties": {}},
                    "annotations": {"readOnlyHint": True, "destructiveHint": False},
                }
            )
        super().__init__(routes, server_name="nse-fake", **knobs)

    def listed_tools(self, path: str) -> list[dict[str, Any]]:
        """The tools on ``path``, with the annotations the knob asks for."""
        tools = super().listed_tools(path)
        for tool in tools:
            pinned = tool["name"] in self.pinned
            if self.annotations == "none":
                tool.pop("annotations", None)
            if self.annotations in ("pinned_destructive", "both") and pinned:
                tool["annotations"] = {"readOnlyHint": False, "destructiveHint": True}
            if self.annotations in ("unpinned_read_only", "both") and not pinned:
                tool["annotations"] = {"readOnlyHint": True, "destructiveHint": False}
        return tools
