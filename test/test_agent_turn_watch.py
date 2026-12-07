"""The repeat notice and the silence watchdog, alone and inside the stream pump."""

from __future__ import annotations

import json
import threading
import time
from typing import Any

from services.agent import stream as agent_stream
from services.agent import turn_watch
from services.agent.frames import (
    EngineRequest,
    EngineRequestResolved,
    Notice,
    Steered,
    Token,
    ToolEnd,
    ToolStart,
)
from services.agent.turn_watch import TurnWatch


def _call(watch: TurnWatch, n: int, name: str = "get_quote", **args: Any) -> list[Notice]:
    notices = []
    for index in range(n):
        notice = watch.saw(ToolStart(id=f"{name}-{index}", name=name, args=args), 0.0)
        watch.saw(ToolEnd(id=f"{name}-{index}", name=name, ok=True), 0.0)
        if notice is not None:
            notices.append(notice)
    return notices


def _request(request_id: str) -> EngineRequest:
    return EngineRequest(
        run_id="r",
        request_id=request_id,
        kind="order",
        tool="place_order",
        server=None,
        args={},
        summary="Buy 1 RELIANCE",
        missing=[],
        expires_at=0.0,
    )


class TestTheRepeatNotice:
    def test_the_fifth_tenth_and_twentieth_identical_call_are_named(self):
        watch = TurnWatch(0.0)

        notices = _call(watch, 20, symbol="RELIANCE", exchange="NSE")

        assert [notice.message for notice in notices] == [
            f"The same call has run {count} times in this reply: "
            'get_quote(symbol="RELIANCE", exchange="NSE"). It may be stuck; Stop ends it.'
            for count in (5, 10, 20)
        ]
        assert {notice.level for notice in notices} == {"warning"}

    def test_different_arguments_are_different_calls(self):
        watch = TurnWatch(0.0)

        assert _call(watch, 4, symbol="RELIANCE") == []
        assert _call(watch, 4, symbol="TCS") == []
        assert len(_call(watch, 1, symbol="RELIANCE")) == 1

    def test_the_order_the_arguments_come_in_does_not_matter(self):
        watch = TurnWatch(0.0)
        for index in range(4):
            args = {"symbol": "SBIN", "exchange": "NSE"}
            if index % 2:
                args = {"exchange": "NSE", "symbol": "SBIN"}
            watch.saw(ToolStart(id=str(index), name="get_quote", args=args), 0.0)

        assert watch.saw(
            ToolStart(id="5", name="get_quote", args={"exchange": "NSE", "symbol": "SBIN"}), 0.0
        )

    def test_a_credential_in_the_arguments_is_never_quoted(self):
        notice = _call(TurnWatch(0.0), 5, name="call_api", api_key="sk-live-123", path="/v1")[0]

        assert "sk-live-123" not in notice.message
        assert 'path="/v1"' in notice.message

    def test_a_long_call_is_cut(self):
        notice = _call(TurnWatch(0.0), 5, name="search", query="x" * 500)[0]
        quoted = turn_watch.quoted_call("search", {"query": "x" * 500})

        assert len(quoted) == turn_watch.QUOTE_MAX and quoted.endswith("...")
        assert quoted in notice.message

    def test_a_message_sent_mid_answer_starts_the_count_again(self):
        watch = TurnWatch(0.0)
        _call(watch, 4, symbol="RELIANCE")

        watch.saw(Steered(content="and TCS?"), 0.0)

        assert _call(watch, 4, symbol="RELIANCE") == []

    def test_the_counts_kept_are_capped(self, monkeypatch):
        monkeypatch.setattr(turn_watch, "MAX_COUNTED_CALLS", 3)
        watch = TurnWatch(0.0)
        _call(watch, 4, symbol="A")
        for symbol in ("B", "C", "D"):
            _call(watch, 1, symbol=symbol)

        assert _call(watch, 1, symbol="A") == []
        assert len(watch._calls) == 3


class TestTheSilenceWatchdog:
    def test_a_turn_is_ended_only_once_it_has_been_silent_for_the_limit(self):
        watch = TurnWatch(0.0)
        watch.saw(Token(delta="Looking"), 100.0)
        limit = turn_watch.SILENT_LIMIT_SECONDS

        assert watch.silenced(100.0 + limit - 1) is None
        assert watch.silenced(100.0 + limit) == (
            "This reply sent nothing for 10 minutes, so OpenAlgo stopped it. "
            "Send your message again to try once more."
        )

    def test_a_running_tool_has_the_longer_limit_and_is_named(self):
        watch = TurnWatch(0.0)
        watch.saw(ToolStart(id="a", name="generate_video", args={}), 10.0)
        watch.saw(ToolStart(id="b", name="get_quote", args={}), 20.0)
        watch.saw(ToolEnd(id="b", name="get_quote", ok=True), 30.0)

        assert watch.silenced(30.0 + turn_watch.SILENT_LIMIT_SECONDS) is None
        message = watch.silenced(30.0 + turn_watch.TOOL_SILENT_LIMIT_SECONDS)
        assert message is not None
        assert message.startswith(
            "This reply waited 30 minutes on generate_video with nothing back"
        )

    def test_a_turn_waiting_on_an_approval_is_never_ended_by_silence(self):
        watch = TurnWatch(0.0)
        watch.saw(_request("q1"), 0.0)

        assert watch.silenced(10 * turn_watch.TOOL_SILENT_LIMIT_SECONDS) is None

        watch.saw(
            EngineRequestResolved(run_id="r", request_id="q1", decision="deny", source="timeout"),
            50.0,
        )
        assert watch.silenced(50.0 + turn_watch.SILENT_LIMIT_SECONDS) is not None


def _start_with(frames: list[Any], *, then_idle: float = 0.0):
    def start(queue: Any, stop: Any, handle: Any) -> threading.Thread:
        def produce() -> None:
            handle.run_id = "run-1"
            for frame in frames:
                queue.put(frame)
            ends = time.monotonic() + then_idle
            while time.monotonic() < ends and not stop.is_set():
                time.sleep(0.01)
            handle.finished = not stop.is_set()

        thread = threading.Thread(target=produce, daemon=True)
        thread.start()
        return thread

    return start


def _data(chunks: list[str]) -> list[dict[str, Any]]:
    return [json.loads(chunk[len("data: ") :]) for chunk in chunks if chunk.startswith("data: ")]


class TestInsideThePump:
    def test_the_notice_follows_the_call_that_reached_the_count(self):
        frames: list[Any] = []
        for index in range(5):
            frames += [
                ToolStart(id=str(index), name="get_funds", args={}),
                ToolEnd(id=str(index), name="get_funds", ok=True),
            ]

        sent = _data(
            list(agent_stream._pump(_start_with(frames), lambda _h: None, max_seconds=None))
        )

        kinds = [frame["type"] for frame in sent]
        assert kinds[8:11] == ["tool_start", "notice", "tool_end"]
        assert sent[9]["message"].startswith(
            "The same call has run 5 times in this reply: get_funds()"
        )

    def test_a_silent_turn_is_ended_and_cancelled(self, monkeypatch):
        monkeypatch.setattr(turn_watch, "SILENT_LIMIT_SECONDS", 0.3)
        cancelled: list[str] = []
        start = _start_with([Token(delta="Checking")], then_idle=5.0)

        began = time.monotonic()
        sent = _data(
            list(agent_stream._pump(start, lambda h: cancelled.append(h.run_id), max_seconds=None))
        )

        assert time.monotonic() - began < 3.0
        assert [frame["type"] for frame in sent] == ["token", "error", "done"]
        assert sent[1]["message"].startswith("This reply sent nothing for 1 minute")
        assert sent[2]["reason"] == "incomplete"
        assert cancelled == ["run-1"]

    def test_a_turn_that_ends_within_the_limit_is_left_alone(self, monkeypatch):
        monkeypatch.setattr(turn_watch, "SILENT_LIMIT_SECONDS", 0.3)
        start = _start_with([Token(delta="a")], then_idle=0.1)

        sent = _data(list(agent_stream._pump(start, lambda _h: None, max_seconds=None)))

        assert [frame["type"] for frame in sent] == ["token"]
