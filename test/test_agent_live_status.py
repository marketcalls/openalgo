"""The live line under a running answer: its words, their order, their pace.

Every tool a bot can run has words a trader would use, built from its
arguments, and a kind of step the sidebar may show anywhere. An API model's
turn through the chat route carries the status frames; Claude Code's and
Codex's own frames are read in ``test_agent_engines_turns.py`` and
``test_agent_engines_codex.py``.
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

pytest.importorskip("agno")

from agent_engines_harness import scratch_agent_db  # noqa: E402
from agno.models.response import ModelResponse  # noqa: E402
from test_agent_follow_ups import (  # noqa: E402
    WAIT,
    api_turn,  # noqa: F401
    conversation,
    frames_of,
    start,
    store,  # noqa: F401
    stored,
)
from test_agent_steering import says  # noqa: E402

from services.agent import live_status, tool_phrases  # noqa: E402
from services.agent import tools as agent_tools  # noqa: E402
from services.agent.engines import bridge_tools  # noqa: E402
from services.agent.frames import STATUS_PHRASE_MAX, STATUS_STEPS  # noqa: E402
from services.agent.mcp import registry  # noqa: E402
from services.agent.skills import registry as skill_registry  # noqa: E402
from services.agent.tools import ToolContext  # noqa: E402

pytestmark = pytest.mark.usefixtures("rollover_half_a_day_away")


class Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


class Watched:
    """A turn's status, with the frames it sent and the steps the sidebar heard."""

    def __init__(self) -> None:
        self.clock = Clock()
        self.pushed: list[tuple[int, str]] = []
        self.status = live_status.TurnStatus(
            7, clock=self.clock, publish=lambda chat, step: self.pushed.append((chat, step))
        )
        self.sent: list[tuple[str, str]] = []

    def see(self, frame: dict[str, Any], after: float = 1.0) -> None:
        self.clock.now += after
        chunk = self.status.observe(frame)
        if chunk is not None:
            said = json.loads(chunk[len("data: ") :])
            assert said["type"] == "status"
            self.sent.append((said["phrase"], said["step"]))

    @property
    def shown(self) -> tuple[str, str]:
        return self.sent[-1] if self.sent else ("", "thinking")


def every_tool_name(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> set[str]:
    _session, cleanup = scratch_agent_db(monkeypatch, tmp_path)
    names: set[str] = set()
    try:
        for surface in sorted(agent_tools.ALL_SURFACES):
            asked = ToolContext(
                api_key="k",
                conversation_id=7,
                trading_enabled=True,
                web_search_enabled=True,
                mcp_enabled=True,
                surface=surface,
                skills=frozenset(skill.name for skill in skill_registry.SKILLS),
                skill_toolkits=skill_registry.brought_toolkits(),
            )
            for toolkit in agent_tools.build_toolkits(asked):
                names.update(toolkit.functions)
            engine = bridge_tools.tools_of(
                agent_tools.build_toolkits(asked, only=agent_tools.engine_keys()), approvals=True
            ).listing(defer=False)
            names.update(entry["name"] for entry in engine)
    finally:
        cleanup()
    always = {"describe_tools", "call_tool", "web_search", "web_fetch"}
    connectors = {"list_mcp_tools", "call_mcp_tool", "show_media", "request_mcp_action"}
    return names | always | connectors


# ---------------------------------------------------------------------------
# The words for every tool
# ---------------------------------------------------------------------------


def test_every_tool_a_bot_can_run_has_words_a_trader_would_use(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    names = every_tool_name(monkeypatch, tmp_path)

    missing = sorted(name for name in names if name not in tool_phrases.PHRASES)
    assert missing == []
    assert len(names) > 60
    for name in names:
        phrase, step = tool_phrases.tool_phrase(name, {})
        assert step in STATUS_STEPS, name
        assert name not in phrase and "_" not in phrase and "{" not in phrase, (name, phrase)
        assert phrase[:1].isupper() and len(phrase) <= STATUS_PHRASE_MAX, (name, phrase)
        assert not live_status.unsafe(phrase), (name, phrase)


@pytest.mark.parametrize(
    ("name", "args", "phrase", "step"),
    [
        (
            "get_quotes",
            {"symbols": [{"symbol": "NIFTY", "exchange": "NSE_INDEX"}]},
            "Checking the NIFTY price",
            "prices",
        ),
        (
            "get_quotes",
            {"symbols": [{"symbol": "NIFTY"}, {"symbol": "BANKNIFTY"}]},
            "Checking NIFTY and BANKNIFTY prices",
            "prices",
        ),
        (
            "get_quotes",
            {"symbols": [{"symbol": "A"}, {"symbol": "B"}, {"symbol": "C"}]},
            "Checking 3 prices",
            "prices",
        ),
        (
            "get_quote",
            {"symbol": "reliance", "exchange": "NSE"},
            "Checking the RELIANCE price",
            "prices",
        ),
        (
            "get_option_chain",
            {"underlying": "NIFTY", "exchange": "NSE_INDEX"},
            "Reading the NIFTY option chain",
            "options",
        ),
        ("get_positions", {}, "Looking at your positions", "account"),
        ("place_order", {"symbol": "SBIN", "quantity": 1}, "Preparing your order", "orders"),
        ("web_search", {"query": "nifty outlook"}, "Searching the web for “nifty outlook”", "web"),
        ("web_fetch", {"url": "https://www.nseindia.com/market"}, "Reading nseindia.com", "web"),
        (
            "compute_indicator",
            {"symbol": "NIFTY", "indicator": "rsi"},
            "Working out RSI on NIFTY",
            "analysis",
        ),
        ("close_position", {"symbol": "SBIN"}, "Closing your SBIN position", "orders"),
        (
            "run_backtest",
            {"strategy_code": 'class A(bt.Strategy):\n    symbol, interval = "sbin", "D"\n'},
            "Backtesting a strategy on SBIN",
            "analysis",
        ),
        (
            "run_backtest",
            {"strategy_code": "class A(bt.Strategy):\n    symbol = 'RELIANCE'\n"},
            "Backtesting a strategy on RELIANCE",
            "analysis",
        ),
        (
            "run_backtest",
            {"strategy_code": 'class A(bt.Strategy):\n    symbol = "{x}"\n'},
            "Backtesting a strategy",
            "analysis",
        ),
        ("run_backtest", {}, "Backtesting a strategy", "analysis"),
        ("indicator_help", {"names": "ema"}, "Reading about indicators", "reading"),
    ],
)
def test_a_tool_is_said_from_its_arguments(name, args, phrase, step) -> None:
    assert tool_phrases.tool_phrase(name, args) == (phrase, step)


def test_a_connector_call_names_the_connector(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        registry,
        "connector_by_key",
        lambda key: SimpleNamespace(title="Market Pulse") if key == "pulse" else None,
    )

    assert tool_phrases.tool_phrase("call_mcp_tool", {"server": "pulse", "tool": "x"}) == (
        "Working in Market Pulse",
        "connector",
    )
    assert tool_phrases.tool_phrase("call_mcp_tool", {"server": "gone"})[0] == (
        "Working in a connector"
    )


def test_arguments_that_do_not_look_like_a_symbol_or_carry_a_secret_are_never_shown() -> None:
    assert tool_phrases.tool_phrase("get_quote", {"symbol": '{"a": 1}'})[0] == "Checking a price"
    assert tool_phrases.tool_phrase("get_quote", {"symbol": ["NIFTY"]})[0] == "Checking a price"
    secret = "sk-" + "a" * 24
    phrase, _ = tool_phrases.tool_phrase("web_search", {"query": f"key {secret}"})
    assert secret not in phrase
    long, _ = tool_phrases.tool_phrase("web_search", {"query": "word " * 40})
    assert len(long) <= STATUS_PHRASE_MAX and long.endswith("”")


def test_a_tool_it_does_not_know_is_plain_work_never_its_name() -> None:
    assert tool_phrases.tool_phrase("mcp__x__strange_tool", {"a": 1}) == (
        "Working on it",
        "working",
    )


# ---------------------------------------------------------------------------
# The model's own words
# ---------------------------------------------------------------------------


def test_a_summary_heading_is_the_phrase_and_the_newest_one_wins() -> None:
    text = "**Checking Nifty levels**\n\nI pull the quote.\n\n**Weighing the option chain**\n\nThe"

    assert live_status.reasoning_title(text) == "Weighing the option chain"


def test_thinking_with_no_heading_gives_its_first_finished_clause() -> None:
    assert (
        live_status.reasoning_title("The trader wants NIFTY levels. Let me look.")
        == "The trader wants NIFTY levels"
    )
    assert (
        live_status.reasoning_title("first thought, done.\n\nstill writi") == "First thought, done"
    )
    assert live_status.reasoning_title("no clause yet") == ""


def test_the_model_s_words_lose_their_markdown_and_secrets_and_stay_short() -> None:
    secret = "sk-" + "b" * 30
    assert live_status.words(f"**Use** {secret} now.") == "Use redacted now"
    long = live_status.words("word " * 30)
    assert len(long) <= STATUS_PHRASE_MAX and long.endswith("…")


def test_the_sentence_before_a_tool_call_is_its_narration() -> None:
    assert live_status.narration("NIFTY is up. Let me check the chain.") == "Let me check the chain"


@pytest.mark.parametrize(
    "said",
    [
        'Let me call get_quotes with {"symbols": ["NIFTY"]}.',
        "I will run place_order for 50 NIFTY.",
        "Let me call getquotes for NIFTY.",
        "Calling placeorder for 50 NIFTY.",
        "I'll use mcp__openalgo__get_option_chain on NIFTY.",
        "Now getOptionChain for NIFTY.",
        "Check `positions` first.",
        "Run quotes(NIFTY) now.",
        "Send qty=50 to the desk.",
        "Calling list mcp tools.",
        "Using the request mcp action tool.",
        "Running routine manage with action create.",
        "Calling get quotes for NIFTY.",
        "Then symbol: NIFTY, quantity: 50, action: BUY.",
        "Setting quantity = 50.",
        "Sending quantity: 50 now.",
    ],
)
def test_words_that_name_a_tool_or_read_as_code_are_never_a_phrase(said: str) -> None:
    assert live_status.reasoning_title(said) == ""
    assert live_status.narration(said) == ""


@pytest.mark.parametrize(
    "said",
    [
        "Plan: buy 50 at the open.",
        "Waiting until 3:30 for the close.",
        "Placing the order after the open.",
        "Reading your order book.",
    ],
)
def test_plain_words_with_a_colon_or_a_tool_s_word_stay_a_phrase(said: str) -> None:
    assert live_status.narration(said) == said.rstrip(".")


def test_a_symbol_keeps_its_underscore() -> None:
    assert (
        live_status.reasoning_title("Weighing NIFTY_FUT against BANK_NIFTY spot. Then")
        == "Weighing NIFTY_FUT against BANK_NIFTY spot"
    )


def test_a_turn_whose_words_name_a_tool_shows_the_step_words_instead() -> None:
    turn = Watched()

    turn.see({"type": "reasoning", "delta": 'Let me call get_quotes with {"symbols": ...'})
    turn.see({"type": "reasoning", "delta": "}.\n\n"})
    assert turn.shown == ("", "thinking")

    turn.see({"type": "token", "delta": "I will run place_order for 50 NIFTY."})
    turn.see({"type": "tool_start", "id": "a", "name": "place_order", "args": {"symbol": "NIFTY"}})
    assert turn.shown == tool_phrases.tool_phrase("place_order", {"symbol": "NIFTY"})


def test_a_connector_tool_seen_in_the_turn_is_never_named_after() -> None:
    turn = Watched()

    turn.see(
        {
            "type": "tool_start",
            "id": "a",
            "name": "call_mcp_tool",
            "args": {"server": "kite", "tool": "kite-holdings"},
        }
    )
    turn.see({"type": "tool_end", "id": "a", "name": "call_mcp_tool", "ok": True})
    turn.see({"type": "reasoning", "delta": "Kiteholdings again for the totals.\n\n"})

    assert turn.shown == ("", "thinking")

    turn.see({"type": "reasoning", "delta": "Then kite holdings once more.\n\n"})

    assert turn.shown == ("", "thinking")


def test_a_tool_s_own_words_that_quote_code_fall_back_to_its_step() -> None:
    turn = Watched()

    turn.see(
        {
            "type": "tool_start",
            "id": "a",
            "name": "web_search",
            "args": {"query": "get_quotes api"},
        }
    )

    assert turn.shown == ("", "web")


# ---------------------------------------------------------------------------
# The order of the words
# ---------------------------------------------------------------------------


def test_the_words_follow_the_turn_in_their_order() -> None:
    turn = Watched()

    turn.see({"type": "start"})
    assert turn.sent == []

    turn.see({"type": "reasoning", "delta": "**Checking Nifty levels**\n\nFirst the quote."})
    turn.see({"type": "tool_start", "id": "a", "name": "get_quote", "args": {"symbol": "NIFTY"}})
    assert turn.shown == ("Checking Nifty levels", "prices")

    turn.see({"type": "tool_end", "id": "a", "name": "get_quote", "ok": True})
    assert turn.shown == ("", "thinking")

    turn.see({"type": "token", "delta": "Up 1%. Let me read the chain."})
    turn.see(
        {
            "type": "tool_start",
            "id": "b",
            "name": "get_option_chain",
            "args": {"underlying": "NIFTY"},
        }
    )
    assert turn.shown == ("Let me read the chain", "options")

    turn.see({"type": "tool_end", "id": "b", "name": "get_option_chain", "ok": True})
    turn.see({"type": "tool_start", "id": "c", "name": "get_positions", "args": {}})
    assert turn.shown == ("Looking at your positions", "account")

    turn.see({"type": "engine_request", "run_id": "r", "request_id": "q"})
    assert turn.shown == ("Waiting for your approval", "waiting")
    turn.see({"type": "engine_request_resolved", "run_id": "r", "request_id": "q"})
    assert turn.shown == ("Looking at your positions", "account")

    turn.see({"type": "tool_end", "id": "c", "name": "get_positions", "ok": True})
    turn.see({"type": "token", "delta": "Here is"})
    assert turn.shown == ("", "writing")

    sent = len(turn.sent)
    turn.see({"type": "done", "reason": "stop"})
    turn.see({"type": "token", "delta": "late"})
    assert len(turn.sent) == sent


def test_a_question_card_waits_for_the_trader_s_answer() -> None:
    turn = Watched()
    turn.see({"type": "question", "id": "q", "questions": []})

    assert turn.shown == ("Waiting for your answer", "asking")


def test_deltas_send_one_frame_a_gap_and_a_step_goes_out_at_once() -> None:
    turn = Watched()

    for index in range(100):
        turn.see({"type": "reasoning", "delta": f"**Step {index}**\n\n"}, after=0.001)
    assert len(turn.sent) == 1

    turn.clock.now += live_status.FRAME_GAP_S
    chunk = turn.status.tick()
    assert chunk is not None and "Step 99" in chunk

    turn.see({"type": "tool_start", "id": "a", "name": "get_funds", "args": {}}, after=0.001)
    turn.see({"type": "tool_end", "id": "a", "name": "get_funds", "ok": True}, after=0.001)
    assert turn.sent[-1] == ("", "thinking")


def test_the_sidebar_hears_a_tool_at_once_and_a_return_to_thinking_at_most_once_a_second() -> None:
    turn = Watched()

    turn.see({"type": "tool_start", "id": "a", "name": "get_quote", "args": {"symbol": "NIFTY"}})
    turn.see({"type": "tool_end", "id": "a", "ok": True}, after=0.1)
    turn.see(
        {"type": "tool_start", "id": "b", "name": "web_search", "args": {"query": "q"}}, after=0.1
    )
    turn.see({"type": "tool_end", "id": "b", "ok": True}, after=1.0)

    assert turn.pushed == [(7, "prices"), (7, "web"), (7, "thinking")]
    assert all(step in STATUS_STEPS for _chat, step in turn.pushed)


# ---------------------------------------------------------------------------
# Through the chat route, on an API model
# ---------------------------------------------------------------------------


def test_an_api_model_s_turn_says_what_it_does_and_stores_none_of_it(api_turn, monkeypatch):  # noqa: F811
    client, turn = api_turn
    pushed: list[tuple[int, str]] = []
    monkeypatch.setattr(
        live_status.agent_events, "status_changed", lambda chat, step: pushed.append((chat, step))
    )

    def heading_then_funds(_sent: list[tuple[str, str]]) -> ModelResponse:
        call = {
            "id": "call_0",
            "type": "function",
            "function": {"name": "get_funds", "arguments": "{}"},
        }
        return ModelResponse(
            role="assistant",
            reasoning_content="**Checking the cash on hand**\n\nThe trader asked for funds.",
            tool_calls=[call],
        )

    turn.script(heading_then_funds, says("You have 50000."))
    chat = conversation()
    response = start(client, chat, "What are my funds?")
    assert turn.tool_started.wait(WAIT)
    turn.release.set()
    frames = frames_of(response.get_data(as_text=True))
    response.close()

    said = [(frame["phrase"], frame["step"]) for frame in frames if frame["type"] == "status"]
    assert ("Checking the cash on hand", "account") in said
    types = [frame["type"] for frame in frames]
    assert types[-1] == "done" and "status" not in types[types.index("done") :]
    assert "account" in {step for _chat, step in pushed}
    assert all(chat_id == chat for chat_id, _step in pushed)
    assert stored(chat) == [("user", "What are my funds?"), ("assistant", "You have 50000.")]


def test_a_stored_tool_call_keeps_where_the_answer_was_when_it_started() -> None:
    from blueprints.agent import _TurnRecorder

    recorder = _TurnRecorder()
    for frame in (
        {"type": "token", "delta": "Checking \U0001f4c8 funds. "},
        {"type": "tool_start", "id": "c1", "name": "get_funds", "args": {}},
        {"type": "tool_end", "id": "c1", "name": "get_funds", "ok": True, "result": "{}"},
        {"type": "token", "delta": "You have enough."},
        {"type": "tool_start", "id": "c2", "name": "get_quote", "args": {}},
    ):
        recorder.observe(frame)

    assert [tool["at"] for tool in recorder.tools] == [19, 35]


# ---------------------------------------------------------------------------
# A call that changes something
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "name",
    sorted(set(bridge_tools.gated_kinds()) | {"place_order", "request_mcp_action"}),
)
def test_every_call_that_waits_for_the_trader_s_approval_says_it_writes(name: str) -> None:
    from services.agent.frames import ToolStart

    assert ToolStart(id="a", name=name, args={}).to_dict()["writes"] is True


@pytest.mark.parametrize(
    ("name", "args", "writes"),
    [
        ("routine_manage", {"action": "create"}, True),
        ("routine_manage", {"action": "pause"}, True),
        ("routine_manage", {"action": "list"}, False),
        ("routine_code", {}, True),
        ("save_flow", {}, True),
        ("get_quotes", {"symbols": []}, False),
        ("call_mcp_tool", {"server": "kite", "tool": "holdings"}, False),
        ("web_search", {"query": "nifty"}, False),
        ("mcp__openalgo__cancel_order", {}, True),
    ],
)
def test_a_call_says_whether_it_changes_something(name: str, args: dict, writes: bool) -> None:
    from services.agent.frames import ToolStart

    assert ToolStart(id="a", name=name, args=args).to_dict()["writes"] is writes


def test_a_stored_call_keeps_whether_it_changes_something() -> None:
    from blueprints.agent import _TurnRecorder

    recorder = _TurnRecorder()
    for frame in (
        {"type": "tool_start", "id": "c1", "name": "routine_delete", "args": {}, "writes": True},
        {"type": "tool_end", "id": "c1", "name": "routine_delete", "ok": False, "result": "x"},
        {"type": "tool_start", "id": "c2", "name": "get_quote", "args": {}, "writes": False},
    ):
        recorder.observe(frame)

    assert [tool.get("writes") for tool in recorder.tools] == [True, None]


def test_a_status_frame_held_back_by_its_gap_goes_out_while_the_model_is_quiet() -> None:
    import threading
    import time

    from services.agent import stream as agent_stream
    from services.agent.frames import Reasoning

    def start(queue: Any, stop: Any, handle: Any) -> threading.Thread:
        def produce() -> None:
            queue.put(Reasoning(delta="**Reading the chain**\n\n"))
            queue.put(Reasoning(delta="**Weighing the strikes**\n\n"))
            ends = time.monotonic() + 1.5
            while time.monotonic() < ends and not stop.is_set():
                time.sleep(0.01)
            handle.finished = True

        thread = threading.Thread(target=produce, daemon=True)
        thread.start()
        return thread

    status = live_status.TurnStatus(7, publish=lambda _chat, _step: None)
    said: list[tuple[float, str]] = []
    began = time.monotonic()
    for chunk in agent_stream._pump(start, lambda _handle: None, max_seconds=None):
        if chunk.startswith("data: "):
            frame = status.observe(json.loads(chunk[len("data: ") :]))
        else:
            frame = status.tick()
        if frame is not None:
            said.append((time.monotonic() - began, json.loads(frame[len("data: ") :])["phrase"]))

    assert [phrase for _at, phrase in said] == ["Reading the chain", "Weighing the strikes"]
    assert said[-1][0] < 1.2
