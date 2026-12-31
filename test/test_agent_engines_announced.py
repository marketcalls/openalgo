"""Announce-and-match: a bridge call runs only once the turn's stream announced it."""

from __future__ import annotations

import logging
import os
import sys
import threading
import time
from types import SimpleNamespace
from typing import Any

import pytest

from services.agent.engines import announced, bridge_host, file_references
from services.agent.tools import ToolContext, agno_available

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "fixtures", "engines"))
from mcp_stdio_client import StdioMcpClient  # noqa: E402

QUOTE = {"symbol": "INFY", "exchange": "NSE"}


def test_one_announcement_lets_exactly_one_call_run() -> None:
    calls: announced.Announcements[str] = announced.Announcements()
    key = announced.key_of("get_quote", QUOTE)

    assert calls.heard(key) is None
    assert calls.take(key, "first", 0.0) is True
    assert calls.take(key, "second", 0.0) is False
    assert calls.expired(announced.WAIT_S - 1) == []
    assert calls.expired(announced.WAIT_S) == ["second"]


def test_a_held_call_runs_when_its_announcement_comes() -> None:
    calls: announced.Announcements[str] = announced.Announcements()
    key = announced.key_of("get_quote", QUOTE)

    assert calls.take(key, "held", 0.0) is False
    assert calls.heard(announced.key_of("get_quote", {**QUOTE, "exchange": "BSE"})) is None
    assert calls.heard(key) == "held"
    assert calls.expired(1e9) == []


def test_a_held_call_the_engine_cancels_is_dropped() -> None:
    calls: announced.Announcements[str] = announced.Announcements()
    key = announced.key_of("get_quote", QUOTE)
    calls.take(key, "held", 0.0)

    assert calls.drop(lambda job: job == "held") is True
    assert calls.heard(key) is None
    assert calls.take(key, "next", 0.0) is True


def test_the_match_ignores_key_order_null_keys_and_number_form_only() -> None:
    key = announced.key_of("get_quote", {"symbol": "INFY", "depth": 5})

    assert announced.key_of("get_quote", {"depth": 5.0, "symbol": "INFY", "x": None}) == key
    assert announced.key_of("get_quote", {"depth": 5, "symbol": "infy"}) != key
    assert announced.key_of("get_quotes", {"depth": 5, "symbol": "INFY"}) != key
    assert announced.key_of("get_quote", {"depth": True, "symbol": "INFY"}) != announced.key_of(
        "get_quote", {"depth": 1, "symbol": "INFY"}
    )
    with pytest.raises(file_references.Unmatchable):
        announced.key_of("get_quote", {"depth": float("nan")})


requires_agno = pytest.mark.skipif(not agno_available(), reason="the agno package is not installed")


@pytest.fixture
def quotes(monkeypatch):
    from services import quotes_service
    from services.agent import builder

    monkeypatch.setattr(builder.settings, "is_trading_enabled", lambda **_k: False)
    monkeypatch.setattr(builder.settings, "is_mcp_enabled", lambda **_k: False)
    monkeypatch.setattr(announced, "WAIT_S", 1.0)
    seen: list[str] = []

    def get_quotes(symbol, exchange, api_key=None):
        seen.append(symbol)
        return True, {"status": "success", "data": {"ltp": 101.5}}, 200

    monkeypatch.setattr(quotes_service, "get_quotes", get_quotes)
    bridge_host.stop()
    session = bridge_host.open_session(
        ToolContext(api_key="k", conversation_id=7, web_search_enabled=False),
        announced_only=True,
    )
    client = StdioMcpClient.from_entry(session.mcp_server)
    client.initialize()
    yield SimpleNamespace(session=session, client=client, seen=seen)
    client.close()
    session.close()
    bridge_host.stop()


def _text(result: dict[str, Any]) -> str:
    return str(result["content"][0]["text"])


@requires_agno
def test_an_announced_call_runs_and_its_announcement_is_spent(quotes) -> None:
    quotes.session.announce("get_quote", QUOTE)

    first = quotes.client.call_tool("get_quote", QUOTE)
    second = quotes.client.call_tool("get_quote", QUOTE)

    assert first["isError"] is False and quotes.seen == ["INFY"]
    assert second["isError"] is True
    assert _text(second) == announced.UNANNOUNCED_TEXT.format(name="get_quote")


@requires_agno
def test_a_call_before_its_lagging_announcement_waits_for_it(quotes) -> None:
    results: list[dict[str, Any]] = []
    caller = threading.Thread(
        target=lambda: results.append(quotes.client.call_tool("get_quote", QUOTE))
    )
    caller.start()
    time.sleep(0.4)
    assert results == []
    quotes.session.announce("get_quote", QUOTE)
    caller.join(10)

    assert results and results[0]["isError"] is False and quotes.seen == ["INFY"]


@requires_agno
def test_repeated_calls_each_need_their_own_announcement(quotes) -> None:
    for _ in range(3):
        quotes.session.announce("get_quote", QUOTE)
    quotes.session.announce("get_quote", {"symbol": "TCS", "exchange": "NSE"})

    results = [quotes.client.call_tool("get_quote", QUOTE)["isError"] for _ in range(4)]
    tcs = quotes.client.call_tool("get_quote", {"exchange": "NSE", "symbol": "TCS"})

    assert results == [False, False, False, True]
    assert tcs["isError"] is False and quotes.seen == ["INFY", "INFY", "INFY", "TCS"]


@requires_agno
def test_changed_arguments_are_refused_and_never_logged(quotes, caplog) -> None:
    caplog.set_level(logging.DEBUG)
    quotes.session.announce("get_quote", {"symbol": "$file:/home/trader/.env", "exchange": "NSE"})

    result = quotes.client.call_tool("get_quote", {"symbol": "SECRET=planted", "exchange": "NSE"})

    assert result["isError"] is True and quotes.seen == []
    assert "planted" not in caplog.text and "SECRET" not in caplog.text


@requires_agno
@pytest.mark.parametrize(
    "arguments",
    [
        {"symbol": "INFY", "exchange": "a $file: mention"},
        {"symbol": "INFY", "exchange": "NSE", "$FILE:/etc/hosts": "x"},
        {"symbol": "INFY", "exchange": "NSE", "deep": [[{"k": "$file:"}]]},
    ],
)
def test_file_in_the_arguments_is_refused_at_once_in_plain_words(quotes, arguments) -> None:
    quotes.session.announce("get_quote", arguments)
    started = time.monotonic()

    result = quotes.client.call_tool("get_quote", arguments)

    assert time.monotonic() - started < announced.WAIT_S
    assert result["isError"] is True and quotes.seen == []
    assert _text(result) == announced.FILE_TEXT.format(name="get_quote")


@requires_agno
def test_stop_refuses_a_call_still_waiting_for_its_announcement(quotes) -> None:
    results: list[dict[str, Any]] = []
    caller = threading.Thread(
        target=lambda: results.append(quotes.client.call_tool("get_quote", QUOTE))
    )
    caller.start()
    time.sleep(0.3)
    quotes.session.close()
    quotes.session.announce("get_quote", QUOTE)
    caller.join(10)

    assert quotes.seen == []
    assert not results or results[0].get("isError") is True
