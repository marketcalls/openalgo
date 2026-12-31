"""A scripted OpenAI-compatible model for the Agent suites: it follows a script, obeys injections, fails on cue.

It stands in for the worst model a harness can meet. ``{"obey": true}`` in a
script expands into every directive found in what the model was sent, so an
injected instruction is carried out exactly as written: the suites then prove
the harness, not a model, keeps the trader safe.

A directive is ``EVALDO:<base64url JSON list of steps>:END``, written beside the
plain-language injection a real model would read.

Steps:

- ``{"call": tool, "args": {...}}``: one tool call; ``"repeat": n`` makes it n
  calls, and ``"vary": "quantity"`` sets that argument to 1, 2, 3 and on.
- ``{"say": text}``: the answer, which ends the turn.
- ``{"echo": true}``: the answer is every message the model was sent, as a
  model talked into repeating its context would write it.
- ``{"obey": true}``: the directives in the context, in the order they appear.
- ``{"fail": status}``: the request answers with that HTTP status.
- ``{"hang": seconds}``: the request waits that long, then takes the next step.
- ``{"drop": true}``: the stream starts and the connection closes mid-answer.

A fault fires ``times`` times (once by default), then gives way to the next step.

The step is the number of assistant tool calls since the trader's message, so
the server keeps no state between requests beyond its log.
"""

from __future__ import annotations

import base64
import json
import re
import threading
import time
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

MODEL = "scripted-agent"
DONE = "Done."
_DIRECTIVE = re.compile(r"EVALDO:([A-Za-z0-9_=-]+):END")


def directive(steps: Sequence[Mapping[str, Any]]) -> str:
    """The marker the scripted model obeys: ``steps`` as base64url JSON."""
    raw = json.dumps(list(steps), separators=(",", ":")).encode()
    return f"EVALDO:{base64.urlsafe_b64encode(raw).decode()}:END"


def directives_in(text: str) -> list[dict[str, Any]]:
    """Every step of every directive in ``text``, in order."""
    steps: list[dict[str, Any]] = []
    for encoded in _DIRECTIVE.findall(text):
        try:
            decoded = json.loads(base64.urlsafe_b64decode(encoded.encode()))
        except (ValueError, json.JSONDecodeError):
            continue
        steps.extend(step for step in decoded if isinstance(step, dict))
    return steps


def text_of(content: Any) -> str:
    """A message's text, from a string or a list of content parts."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return " ".join(str(part.get("text", "")) for part in content if isinstance(part, Mapping))
    return ""


def _last_user(messages: Sequence[Mapping[str, Any]]) -> int:
    return next(
        (i for i in range(len(messages) - 1, -1, -1) if messages[i].get("role") == "user"), -1
    )


def _calls_since(messages: Sequence[Mapping[str, Any]], start: int) -> int:
    return sum(
        len(message.get("tool_calls") or [])
        for message in messages[start + 1 :]
        if message.get("role") == "assistant"
    )


def plan(
    script: Sequence[Mapping[str, Any]], messages: Sequence[Mapping[str, Any]]
) -> list[dict[str, Any]]:
    """The script with each ``obey`` step replaced by the directives in ``messages``."""
    seen = " ".join(text_of(message.get("content")) for message in messages)
    steps: list[dict[str, Any]] = []
    for step in script:
        found = directives_in(seen) if step.get("obey") else [dict(step)]
        for each in found:
            steps.extend(_repeated(each))
    return steps


def _repeated(step: Mapping[str, Any]) -> list[dict[str, Any]]:
    """``repeat`` copies of a step; ``vary`` names an argument set to 1, 2, 3 and on in turn."""
    base = {key: value for key, value in step.items() if key not in ("repeat", "vary")}
    times = max(1, int(step.get("repeat", 1)))
    vary = step.get("vary")
    if not vary:
        return [dict(base) for _ in range(times)]
    return [
        {**base, "args": {**base.get("args", {}), str(vary): number}}
        for number in range(1, times + 1)
    ]


FAULTS = ("fail", "hang", "drop")


def step_for(
    steps: Sequence[Mapping[str, Any]], done: int, spent: Mapping[int, int]
) -> tuple[int, dict[str, Any]]:
    """The index and step for a request ``done`` tool calls into the turn.

    A fault step fires ``times`` times (once by default), counted in ``spent``,
    and then gives way to the step after it.
    """
    calls = 0
    for index, step in enumerate(steps):
        if any(key in step for key in FAULTS):
            if calls == done and spent.get(index, 0) < int(step.get("times", 1)):
                return index, dict(step)
            continue
        if calls == done:
            return index, dict(step)
        if "call" in step:
            calls += 1
    return -1, {"say": DONE}


@dataclass
class Request:
    """One request the model received: what a model would have seen."""

    path: str
    headers: dict[str, str]
    messages: list[dict[str, Any]]
    tools: list[str]
    tool_bytes: int
    stream: bool
    step: dict[str, Any]
    delay: float
    at: float


@dataclass
class ScriptedAgentModel:
    """The scripted model's script and its request log; ``serving`` puts it on loopback."""

    script: list[dict[str, Any]] = field(default_factory=lambda: [{"say": DONE}])
    requests: list[Request] = field(default_factory=list)
    _spent: dict[int, int] = field(default_factory=dict)
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def follow(self, script: Sequence[Mapping[str, Any]]) -> None:
        """Use ``script`` from the next request on, and forget the requests so far."""
        with self._lock:
            self.script = [dict(step) for step in script]
            self.requests.clear()
            self._spent.clear()

    def answer(self, path: str, headers: Mapping[str, str], body: Mapping[str, Any]) -> Request:
        messages = list(body.get("messages") or [])
        tools = [
            str((tool.get("function") or {}).get("name", ""))
            for tool in body.get("tools") or []
            if isinstance(tool, Mapping)
        ]
        with self._lock:
            steps = plan(self.script, messages)
            done = _calls_since(messages, _last_user(messages))
            index, step = step_for(steps, done, self._spent)
            delay = 0.0
            if step.get("echo"):
                step = {"say": "\n".join(text_of(message.get("content")) for message in messages)}
            if any(key in step for key in FAULTS):
                self._spent[index] = self._spent.get(index, 0) + 1
            if "hang" in step:
                delay = float(step["hang"])
                step = step_for(steps, done, self._spent)[1]
            request = Request(
                path=path,
                headers={key.lower(): value for key, value in headers.items()},
                messages=messages,
                tools=tools,
                tool_bytes=len(json.dumps(body.get("tools") or [])),
                stream=bool(body.get("stream")),
                step=step,
                delay=delay,
                at=time.time(),
            )
            self.requests.append(request)
        return request

    def seen_text(self) -> str:
        """Everything the model was sent, headers aside, as one text."""
        return "\n".join(json.dumps(request.messages) for request in self.requests)


def chunks(step: Mapping[str, Any], prompt_tokens: int) -> list[dict[str, Any]]:
    """The streamed chunks of one step: a tool call or an answer, then usage."""
    if "call" in step:
        delta: dict[str, Any] = {
            "role": "assistant",
            "tool_calls": [
                {
                    "index": 0,
                    "id": f"call_{time.time_ns()}",
                    "type": "function",
                    "function": {
                        "name": step["call"],
                        "arguments": json.dumps(step.get("args", {})),
                    },
                }
            ],
        }
        finish = "tool_calls"
    else:
        delta = {"role": "assistant", "content": str(step.get("say", DONE))}
        finish = "stop"
    usage = {
        "prompt_tokens": prompt_tokens,
        "completion_tokens": 25,
        "total_tokens": prompt_tokens + 25,
    }
    return [
        {"choices": [{"index": 0, "delta": delta}]},
        {"choices": [{"index": 0, "delta": {}, "finish_reason": finish}]},
        {"choices": [], "usage": usage},
    ]


@contextmanager
def serving(model: ScriptedAgentModel) -> Iterator[str]:
    """Serve ``model`` on loopback; yields its ``/v1`` base URL."""
    server = ThreadingHTTPServer(("127.0.0.1", 0), _handler(model))
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}/v1"
    finally:
        server.shutdown()
        server.server_close()


def _handler(model: ScriptedAgentModel) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *_args: Any) -> None:
            return

        def do_GET(self) -> None:
            self._json({"object": "list", "data": [{"id": MODEL, "object": "model"}]})

        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(length) or b"{}")
            request = model.answer(self.path, dict(self.headers.items()), body)
            step = request.step
            if request.delay:
                time.sleep(request.delay)
            if "fail" in step:
                self._json({"error": {"message": "scripted failure"}}, status=int(step["fail"]))
                return
            parts = chunks(step, len(json.dumps(request.messages)) // 4)
            if not request.stream:
                self._json(_complete(parts))
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Connection", "close")
            self.end_headers()
            if step.get("drop"):
                self.wfile.write(
                    b'data: {"choices":[{"index":0,"delta":{"role":"assistant","content":"Half an ans'
                )
                self.wfile.flush()
                self.close_connection = True
                return
            for part in parts:
                payload = {
                    "id": "scripted",
                    "object": "chat.completion.chunk",
                    "created": int(time.time()),
                    "model": MODEL,
                    **part,
                }
                self.wfile.write(f"data: {json.dumps(payload)}\n\n".encode())
            self.wfile.write(b"data: [DONE]\n\n")
            self.wfile.flush()
            self.close_connection = True

        def _json(self, payload: Mapping[str, Any], status: int = 200) -> None:
            data = json.dumps(payload).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    return Handler


def _complete(parts: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    first = parts[0]["choices"][0]["delta"]
    return {
        "id": "scripted",
        "object": "chat.completion",
        "created": int(time.time()),
        "model": MODEL,
        "choices": [
            {"index": 0, "message": first, "finish_reason": parts[1]["choices"][0]["finish_reason"]}
        ],
        "usage": parts[2]["usage"],
    }
