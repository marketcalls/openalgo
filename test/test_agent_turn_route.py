"""Which model answers a message: the chosen one, or the provider's quick one."""

from __future__ import annotations

import pytest

from services.agent import turn_route
from services.agent.turn_route import classify, fast_model, route

CLAUDE = ["claude-opus-5-5", "claude-sonnet-5-5", "claude-haiku-5-5", "claude-haiku-4-5"]


@pytest.mark.parametrize(
    "text",
    [
        "What is a covered call?",
        "Where is NIFTY now?",
        "What does RSI mean",
        "thanks",
    ],
)
def test_a_short_question_with_nothing_to_act_on_is_simple(text: str) -> None:
    assert classify(text) == "simple"


@pytest.mark.parametrize(
    "text",
    [
        "Buy 1 SBIN at market",
        "sell half my RELIANCE",
        "Exit all positions",
        "square off NIFTY futures",
        "close my SBIN position",
        "cancel the pending order",
        "modify the stop loss to 820",
        "place a GTT for INFY",
        "add 10 more TCS",
        "What qty should I take?",
    ],
)
def test_anything_that_could_lead_to_an_order_is_never_simple(text: str) -> None:
    assert classify(text) == "complex"


@pytest.mark.parametrize(
    "text",
    [
        "Write a Python strategy for the 9 and 21 EMA cross",
        "backtest this on SBIN",
        "compare HDFCBANK and ICICIBANK",
        "`ta.ema(close, 9)`",
        "read https://www.nseindia.com/reports/fii-dii",
        "yes",
        "go ahead",
        "x" * (turn_route.SIMPLE_CHARS + 1),
        "one\ntwo\nthree\nfour\nfive",
        "what? why? how?",
        "",
    ],
)
def test_work_code_links_long_text_and_go_aheads_are_complex(text: str) -> None:
    assert classify(text) == "complex"


def test_an_attachment_makes_any_message_complex() -> None:
    assert classify("What is this?", attachments=1) == "complex"


def test_after_an_answer_that_used_tools_only_thanks_is_simple() -> None:
    assert classify("and RELIANCE?", prior_turn_used_tools=True) == "complex"
    assert classify("thanks!", prior_turn_used_tools=True) == "simple"


def test_the_quick_model_is_the_first_fast_one_of_the_same_vendor() -> None:
    assert fast_model(CLAUDE, "claude-opus-5-5") == "claude-haiku-5-5"
    assert fast_model(["gpt-5.5", "gpt-5.5-mini", "gpt-5.5-nano"], "gpt-5.5") == "gpt-5.5-mini"
    assert (
        fast_model(
            ["openrouter/google/gemini-3-flash", "openrouter/anthropic/claude-haiku-5-5"],
            "openrouter/anthropic/claude-opus-5-5",
        )
        == "openrouter/anthropic/claude-haiku-5-5"
    )


def test_there_is_no_quick_model_when_the_chosen_one_is_quick_or_none_is_offered() -> None:
    assert fast_model(CLAUDE, "claude-haiku-5-5") is None
    assert fast_model(["claude-opus-5-5", "claude-sonnet-5-5"], "claude-opus-5-5") is None
    assert fast_model(["gemini-3-flash"], "claude-opus-5-5") is None


def test_a_simple_message_moves_to_the_quick_model() -> None:
    moved = route("Where is NIFTY now?", current="claude-opus-5-5", options=CLAUDE)

    assert moved == turn_route.Route("simple", "claude-haiku-5-5")


def test_a_complex_message_stays_on_the_chosen_model() -> None:
    kept = route("Buy 1 SBIN", current="claude-opus-5-5", options=CLAUDE)

    assert kept == turn_route.Route("complex")


def test_a_long_conversation_stays_on_the_chosen_model() -> None:
    window = 200_000
    limit = int(turn_route.QUICK_CONTEXT_SHARE * window)

    def window_of(_model: str) -> int:
        return window

    fits = route(
        "thanks",
        current="claude-opus-5-5",
        options=CLAUDE,
        signals=turn_route.Signals(context_tokens=limit),
        window_of=window_of,
    )
    too_long = route(
        "thanks",
        current="claude-opus-5-5",
        options=CLAUDE,
        signals=turn_route.Signals(context_tokens=limit + 1),
        window_of=window_of,
    )

    assert fits.quick == "claude-haiku-5-5"
    assert too_long == turn_route.Route("simple")


def test_an_unknown_window_is_taken_as_the_fallback() -> None:
    limit = int(turn_route.QUICK_CONTEXT_SHARE * turn_route.FALLBACK_WINDOW)

    assert (
        route(
            "thanks",
            current="claude-opus-5-5",
            options=CLAUDE,
            signals=turn_route.Signals(context_tokens=limit + 1),
        ).quick
        is None
    )
