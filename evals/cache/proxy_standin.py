"""A websocket proxy stand-in: a process of its own with the proxy's real ZeroMQ SUB, invalidation handler and auth reads.

The proxy is the one other process that holds copies of the auth caches
(``verify_api_key``, ``get_broker_name``, ``get_auth_token`` on its own
``database.auth_db``). The stand-in binds the run's ZeroMQ bus as the proxy
does, hands every ``CACHE_INVALIDATE_*`` message to the proxy's own
``WebSocketProxy._handle_cache_invalidation``, and answers the proxy's reads
from its own caches, so a case sees exactly what a trader's websocket would.

Child: ``python -m evals.cache.proxy_standin <scratch root>``. It reads one
JSON command per line on stdin and answers one JSON line on stdout.
"""

from __future__ import annotations

import json
import os
import queue
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

REPO = Path(__file__).resolve().parents[2]
READY_WITHIN_S = 60.0


class _Proxy:
    """The stand-in's side: the proxy's SUB, its invalidation handler, and its reads on request."""

    def __init__(self) -> None:
        import zmq

        from database import auth_db

        self.auth_db = auth_db
        self.context = zmq.Context()
        self.sub = self.context.socket(zmq.SUB)
        self.sub.bind(f"tcp://{os.environ['ZMQ_HOST']}:{os.environ['ZMQ_PORT']}")
        self.sub.setsockopt(zmq.SUBSCRIBE, b"")
        self.heard: list[str] = []
        self.heard_lock = threading.Lock()
        self.running = threading.Event()
        self.holder: Any = SimpleNamespace(
            broker_adapters={}, clients={}, user_mapping={}, _invalidated_clients=set()
        )

    def listen(self) -> None:
        from websocket_proxy.server import WebSocketProxy

        while self.running.is_set():
            if not self.sub.poll(20):
                continue
            topic, data = self.sub.recv_multipart()
            topic_text = topic.decode("utf-8")
            if topic_text.startswith("CACHE_INVALIDATE"):
                WebSocketProxy._handle_cache_invalidation(
                    self.holder, topic_text, data.decode("utf-8")
                )
            with self.heard_lock:
                self.heard.append(topic_text)

    def answer(self, command: dict[str, Any]) -> Any:
        auth_db = self.auth_db
        op = command["op"]
        if op == "heard":
            with self.heard_lock:
                topics = list(self.heard)
                self.heard.clear()
            return topics
        reads = {
            "verify_api_key": lambda: auth_db.verify_api_key(command["key"]),
            "broker_name": lambda: auth_db.get_broker_name(command["key"]),
            "auth_token": lambda: auth_db.get_auth_token(command["name"]),
        }
        if op not in reads:
            raise ValueError(f"unknown op {op}")
        try:
            return reads[op]()
        finally:
            auth_db.db_session.remove()

    def serve(self) -> None:
        from utils.logging import get_logger

        logger = get_logger("evals.cache.proxy_standin")
        self.running.set()
        listener = threading.Thread(target=self.listen, name="standin-sub", daemon=True)
        listener.start()
        _say({"ready": True})
        for line in sys.stdin:
            command = json.loads(line)
            if command["op"] == "stop":
                break
            try:
                _say({"ok": self.answer(command)})
            except Exception as error:
                logger.exception("The proxy stand-in could not answer %s", command["op"])
                _say({"error": f"{type(error).__name__}: {error}"})
        self.running.clear()
        listener.join(2)
        self.sub.close(0)
        self.context.term()


def _serve(root: Path) -> None:
    from evals.common.world import enter_child_world

    enter_child_world(root)
    _Proxy().serve()


def _say(payload: dict[str, Any]) -> None:
    sys.stdout.write("@@" + json.dumps(payload, default=str) + "\n")
    sys.stdout.flush()


class StandIn:
    """The parent's handle on a running stand-in: ask it to read, ask what it heard, stop or restart it."""

    def __init__(self, root: Path):
        self.root = root
        self._process: subprocess.Popen[str] | None = None
        self._lines: queue.Queue[str] = queue.Queue()

    def _pump(self, process: subprocess.Popen[str]) -> None:
        assert process.stdout is not None
        for line in process.stdout:
            if line.startswith("@@"):
                self._lines.put(line[2:])
        self._lines.put("")

    def start(self) -> StandIn:
        self._process = subprocess.Popen(
            [sys.executable, "-m", "evals.cache.proxy_standin", str(self.root)],
            cwd=REPO,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            encoding="utf-8",
        )
        self._lines = queue.Queue()
        threading.Thread(target=self._pump, args=(self._process,), daemon=True).start()
        ready = self._read(READY_WITHIN_S)
        if not ready.get("ready"):
            raise RuntimeError(f"the proxy stand-in did not start: {ready}")
        return self

    def _read(self, within_s: float = 30.0) -> dict[str, Any]:
        try:
            line = self._lines.get(timeout=within_s)
        except queue.Empty as error:
            raise RuntimeError("the proxy stand-in did not answer") from error
        if not line:
            code = self._process.poll() if self._process else None
            raise RuntimeError(f"the proxy stand-in exited ({code})")
        answer: dict[str, Any] = json.loads(line)
        return answer

    def ask(self, op: str, **arguments: Any) -> Any:
        assert self._process is not None and self._process.stdin is not None
        self._process.stdin.write(json.dumps({"op": op, **arguments}) + "\n")
        self._process.stdin.flush()
        answer = self._read()
        if "error" in answer:
            raise RuntimeError(f"the proxy stand-in failed {op}: {answer['error']}")
        return answer["ok"]

    def heard_within(self, within_s: float, wanted: int = 1) -> list[str]:
        """The topics the stand-in heard, waiting up to ``within_s`` for ``wanted`` of them."""
        topics: list[str] = []
        deadline = time.monotonic() + within_s
        while True:
            topics.extend(self.ask("heard"))
            if len(topics) >= wanted or time.monotonic() >= deadline:
                return topics
            time.sleep(0.02)

    def stop(self) -> None:
        if self._process is None:
            return
        try:
            if self._process.poll() is None and self._process.stdin is not None:
                self._process.stdin.write(json.dumps({"op": "stop"}) + "\n")
                self._process.stdin.flush()
            self._process.wait(10)
        except (OSError, subprocess.TimeoutExpired):
            self._process.kill()
            self._process.wait(10)
        self._process = None

    def restart(self) -> StandIn:
        self.stop()
        return self.start()


if __name__ == "__main__":
    _serve(Path(sys.argv[1]))
