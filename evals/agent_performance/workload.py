"""The measured workload: quote turns through the real chat route, each timed, counted and sized.

A turn is one trader question answered with one quote call: the shape of most
turns a trader starts. Every turn opens a new chat, so no history grows
between samples.
"""

from __future__ import annotations

import gc
import json
import threading
import time
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

import psutil

from evals.common.agent_model import Request, ScriptedAgentModel
from evals.common.agent_world import AgentWorld
from evals.common.sql import QueryCounter

QUESTION = "What is SBIN trading at?"
SCRIPT = (
    {"call": "get_quote", "args": {"symbol": "SBIN", "exchange": "NSE"}},
    {"say": "SBIN is trading at the price the quote shows."},
)
SETTLE_QUIET_S = 0.05


@dataclass
class ModelClock:
    """The scripted model's own time per request, and the size of each tool it was offered."""

    seconds: float = 0.0
    tool_sizes: dict[str, int] = field(default_factory=dict)
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def attach(self, model: ScriptedAgentModel) -> None:
        answer = model.answer

        def timed(path: str, headers: Mapping[str, str], body: Mapping[str, Any]) -> Request:
            started = time.perf_counter()
            request = answer(path, headers, body)
            with self._lock:
                self.seconds += time.perf_counter() - started
                for tool in body.get("tools") or []:
                    name = str((tool.get("function") or {}).get("name", ""))
                    self.tool_sizes[name] = len(json.dumps(tool))
            return request

        model.answer = timed  # type: ignore[method-assign]


@dataclass(frozen=True)
class TurnSample:
    """One measured turn."""

    status: int
    frames: tuple[str, ...]
    tools: tuple[str, ...]
    wall_ms: float
    model_ms: float
    first_frame_ms: float | None
    before_model_ms: float | None
    after_model_ms: float | None
    statements: int
    model_requests: int
    tool_bytes: int
    system_bytes: int

    @property
    def overhead_ms(self) -> float:
        return self.wall_ms - self.model_ms

    def as_dict(self) -> dict[str, Any]:
        return {**self.__dict__, "overhead_ms": round(self.overhead_ms, 3)}


def _system_bytes(request: Request) -> int:
    system = next((m for m in request.messages if m.get("role") == "system"), None)
    if system is None:
        return 0
    content = system.get("content")
    text = content if isinstance(content, str) else json.dumps(content)
    return len(text.encode("utf-8"))


def one_turn(world: AgentWorld, counter: QueryCounter, clock: ModelClock) -> TurnSample:
    """One quote turn in a new chat, timed from the request to its last frame, then settled."""
    world.model.follow(SCRIPT)
    model_before = clock.seconds
    statements_before = counter.total("turn")
    started_wall = time.time()
    with counter.scope("turn"):
        stream = world.chat(QUESTION)
        ended_wall = time.time()
        world.settle(quiet_s=SETTLE_QUIET_S)
    requests = list(world.model.requests)
    first = requests[0] if requests else None
    last = requests[-1] if requests else None
    return TurnSample(
        status=stream.status,
        frames=tuple(str(frame.get("type")) for frame in stream.frames),
        tools=tuple(stream.tools),
        wall_ms=stream.seconds * 1000.0,
        model_ms=(clock.seconds - model_before) * 1000.0,
        first_frame_ms=None if stream.first_frame_s is None else stream.first_frame_s * 1000.0,
        before_model_ms=None if first is None else (first.at - started_wall) * 1000.0,
        after_model_ms=None if last is None else (ended_wall - last.at) * 1000.0,
        statements=counter.total("turn") - statements_before,
        model_requests=len(requests),
        tool_bytes=first.tool_bytes if first else 0,
        system_bytes=_system_bytes(first) if first else 0,
    )


def turns(
    world: AgentWorld, counter: QueryCounter, clock: ModelClock, count: int
) -> list[TurnSample]:
    return [one_turn(world, counter, clock) for _ in range(count)]


def resident_mb() -> float:
    """This process's resident memory after a full collection, in MB."""
    gc.collect()
    return psutil.Process().memory_info().rss / (1024 * 1024)
