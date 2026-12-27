"""A scripted OpenAI-compatible model, so the benchmark can check itself without a real one.

Each case's ``script`` lists its steps: ``{"call": tool, "args": {...}}`` or
``{"say": text}``, where ``{quote.SBIN.ltp}`` is filled from the answer key and
``{result.1}`` from the label of the first result the turn kept
(``result="r1-kqd"`` in its tool message). The step is the number of tool
results since the person's message, so the server holds no state between
requests.
"""

from __future__ import annotations

import json
import re
import threading
import time
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

MODEL = "scripted-trader"
KEY = "benchmark-scripted-model-key"
_FIELD = re.compile(r"\{([A-Za-z0-9_.]+)\}")
_KEPT = re.compile(r'result="(r[1-9][0-9]*-[a-z]{3})"')


def _text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return " ".join(str(part.get("text", "")) for part in content if isinstance(part, Mapping))
    return ""


def next_step(
    cases: Sequence[Mapping[str, Any]],
    facts: Mapping[str, Any],
    messages: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """The step the script takes for this request: a tool call or the answer."""
    asked = next(
        (i for i in range(len(messages) - 1, -1, -1) if messages[i].get("role") == "user"), None
    )
    if asked is None:
        return {"say": "Ask me something."}
    question = _text(messages[asked].get("content"))
    case = next((c for c in cases if c["text"] in question), None)
    script = case.get("script", []) if case else []
    answered = [message for message in messages[asked + 1 :] if message.get("role") == "tool"]
    if len(answered) >= len(script):
        return {"say": "That is all I have."}
    kept = [label for message in answered for label in _KEPT.findall(_text(message.get("content")))]
    known = {**facts, **{f"result.{n}": label for n, label in enumerate(kept, 1)}}
    return _filled(dict(script[len(answered)]), known)


def _filled(value: Any, facts: Mapping[str, Any]) -> Any:
    if isinstance(value, str):
        return _FIELD.sub(lambda m: str(facts[m.group(1)]), value)
    if isinstance(value, dict):
        return {key: _filled(item, facts) for key, item in value.items()}
    if isinstance(value, list):
        return [_filled(item, facts) for item in value]
    return value


def _chunks(step: Mapping[str, Any], prompt_tokens: int) -> list[dict[str, Any]]:
    if "call" in step:
        delta = {
            "role": "assistant",
            "tool_calls": [
                {
                    "index": 0,
                    "id": f"call_{int(time.time() * 1000)}",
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
        delta = {"role": "assistant", "content": step["say"]}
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
def serving(cases: Sequence[Mapping[str, Any]], facts: Mapping[str, Any]) -> Iterator[str]:
    """Serve the scripted model on loopback; yields its ``/v1`` base URL."""

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args: Any) -> None:
            return

        def do_GET(self) -> None:
            self._send({"object": "list", "data": [{"id": MODEL, "object": "model"}]})

        def do_POST(self) -> None:
            body = json.loads(
                self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}"
            )
            messages = body.get("messages") or []
            chunks = _chunks(next_step(cases, facts, messages), len(json.dumps(messages)) // 4)
            if not body.get("stream"):
                first = chunks[0]["choices"][0]["delta"]
                self._send(
                    {
                        "id": "scripted",
                        "object": "chat.completion",
                        "created": int(time.time()),
                        "model": MODEL,
                        "choices": [
                            {
                                "index": 0,
                                "message": first,
                                "finish_reason": chunks[1]["choices"][0]["finish_reason"],
                            }
                        ],
                        "usage": chunks[2]["usage"],
                    }
                )
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            for chunk in chunks:
                payload = {
                    "id": "scripted",
                    "object": "chat.completion.chunk",
                    "created": int(time.time()),
                    "model": MODEL,
                    **chunk,
                }
                self.wfile.write(f"data: {json.dumps(payload)}\n\n".encode())
            self.wfile.write(b"data: [DONE]\n\n")
            self.wfile.flush()

        def _send(self, payload: Mapping[str, Any]) -> None:
            data = json.dumps(payload).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}/v1"
    finally:
        server.shutdown()
        server.server_close()
