"""Price watches: plain code watching a price, and the bot coming back to its chat when met."""

from __future__ import annotations

from collections.abc import Iterator, Mapping, Sequence
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
import test_agent_bots as bot_tests
import test_agent_check_backs as check_back_tests
from agent_engines_harness import scratch_agent_db

from database import agent_db
from services import quotes_service
from services.agent import check_backs, clock, events, report_delivery, watches
from services.agent.tools import ToolContext
from services.agent.tools import watch as watch_tool
from services.agent.tools.watch import WatchToolkit
from services.agent.unattended import TurnStart

pytestmark = pytest.mark.usefixtures("rollover_half_a_day_away")

USER = bot_tests.USER
OTHER = bot_tests.OTHER
routes = bot_tests.routes
conversation = check_back_tests.conversation

NOW = check_back_tests.NOW
NIFTY = ("NIFTY", "NSE_INDEX")


@pytest.fixture
def store(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[list[tuple[str, Any]]]:
    _session, cleanup = scratch_agent_db(monkeypatch, tmp_path)
    published: list[tuple[str, Any]] = []
    monkeypatch.setattr(
        events, "publish", lambda name, payload=None: published.append((name, payload))
    )
    yield published
    cleanup()


@pytest.fixture
def market(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """The symbol list and a quote the tool reads; ``ltp`` None makes the quote fail."""
    quote: dict[str, Any] = {"ltp": 24380.0, "listed": True}
    monkeypatch.setattr(watch_tool, "is_listed", lambda _symbol, _exchange: quote["listed"])

    def get_quotes(symbol: str, exchange: str, api_key: str | None = None) -> Any:
        if quote["ltp"] is None:
            return False, {"status": "error", "message": "Broker session expired"}, 401
        return True, {"status": "success", "data": {"ltp": quote["ltp"]}}, 200

    monkeypatch.setattr(quotes_service, "get_quotes", get_quotes)
    return quote


def toolkit(chat: int | None, **values: Any) -> WatchToolkit:
    return WatchToolkit(ToolContext(api_key="k", conversation_id=chat, user_id=USER, **values))


def stored(chat: int, *, when: str = "above 24450", user: str = USER, **values: Any) -> int:
    condition, level = watches.condition_of(when)
    row, failure = agent_db.add_watch(
        user,
        values.get("bot_id"),
        chat,
        agent_db.NewWatch(
            symbol=NIFTY[0],
            exchange=NIFTY[1],
            condition=condition,
            level=level,
            note=values.get("note", "Check the straddle"),
            expires_at=values.get("until", NOW + timedelta(days=7)),
            set_price=24380.0,
            options=values.get("options", {"trading_enabled": False, "web_search": True}),
        ),
    )
    assert row is not None, failure
    return int(row["id"])


def status_of(watch_id: int) -> str:
    row = agent_db.db_session.get(agent_db.AgWatch, watch_id)
    assert row is not None
    agent_db.db_session.refresh(row)
    return str(row.status)


class Prices:
    """A price reader answering ``prices`` and recording each call."""

    def __init__(self, prices: Mapping[tuple[str, str], float] | None = None) -> None:
        self.prices = dict(prices or {})
        self.asked: list[tuple[str, list[tuple[str, str]]]] = []

    def __call__(
        self, user: str, pairs: Sequence[tuple[str, str]]
    ) -> Mapping[tuple[str, str], float]:
        self.asked.append((user, list(pairs)))
        return self.prices


class TestCondition:
    @pytest.mark.parametrize(
        ("when", "expected"),
        [
            ("above 24450", ("above", 24450.0)),
            ("Above 24,450.50", ("above", 24450.5)),
            ("below  980", ("below", 980.0)),
        ],
    )
    def test_when_is_above_or_below_a_price(self, when: str, expected: tuple[str, float]) -> None:
        assert watches.condition_of(when) == expected

    @pytest.mark.parametrize("when", ["crosses 24450", "above", "above -5", "above 0", "24450"])
    def test_anything_else_is_refused_with_how_to_say_it(self, when: str) -> None:
        with pytest.raises(watches.WatchRefusal):
            watches.condition_of(when)

    def test_a_level_is_met_at_the_level_itself(self) -> None:
        assert watches.met("above", 24450, 24450)
        assert watches.met("below", 24450, 24450)
        assert not watches.met("above", 24450, 24449.95)

    def test_a_batched_quote_gives_the_prices_it_carried(self) -> None:
        response = {
            "status": "success",
            "results": [
                {"symbol": "NIFTY", "exchange": "NSE_INDEX", "data": {"ltp": 24452.3}},
                {"symbol": "INFY", "exchange": "NSE", "data": {"ltp": 0}},
                {"symbol": "TCS", "exchange": "NSE", "error": "not subscribed"},
            ],
        }

        assert watches.prices_of(response) == {NIFTY: 24452.3}


@pytest.mark.usefixtures("store")
class TestTool:
    def test_a_watch_goes_to_the_bot_s_chat_apps_by_default(self, market: dict[str, Any]) -> None:
        chat = conversation()
        check_back_tests.paired_app("telegram", conversation_id=None)

        toolkit(chat).watch_price("NIFTY", "NSE_INDEX", "above 24450", "Check the straddle")

        (row,) = agent_db.watches_of(chat, USER) or []
        assert row["send_to"] == ["telegram"]

    def test_a_watch_with_no_chat_app_on_its_bot_is_sent_nowhere_else(
        self, market: dict[str, Any]
    ) -> None:
        other = bot_tests.new_bot(name="mossbot")
        check_back_tests.paired_app("telegram", bot_id=other["id"], conversation_id=None)
        chat = conversation()

        toolkit(chat).watch_price("NIFTY", "NSE_INDEX", "above 24450", "Check the straddle")

        (row,) = agent_db.watches_of(chat, USER) or []
        assert row["send_to"] == []

    def test_a_watch_is_set_with_the_price_now_and_named_in_the_prompt(
        self, market: dict[str, Any]
    ) -> None:
        chat = conversation()

        reply = toolkit(chat).watch_price("NIFTY", "NSE_INDEX", "above 24450", "Check the straddle")

        assert "NIFTY at or above 24,450.00 (now 24,380.00)" in reply
        section = watches.section(chat, USER)
        assert section is not None
        assert "NIFTY (NSE_INDEX) at or above 24,450.00, last seen 24,380.00" in section.body
        assert "Check the straddle" in section.body

    def test_a_level_already_passed_is_not_set(self, market: dict[str, Any]) -> None:
        chat = conversation()

        reply = toolkit(chat).watch_price("NIFTY", "NSE_INDEX", "below 24500", "x")

        assert "already at or below 24,500.00" in reply
        assert agent_db.watches_of(chat, USER) == []

    def test_a_symbol_not_listed_is_not_set(self, market: dict[str, Any]) -> None:
        market["listed"] = False
        chat = conversation()

        reply = toolkit(chat).watch_price("NIFTEE", "NSE_INDEX", "above 1", "x")

        assert "NIFTEE is not listed on NSE_INDEX" in reply

    def test_a_watch_is_set_when_the_price_cannot_be_read_now(self, market: dict[str, Any]) -> None:
        market["ltp"] = None
        chat = conversation()

        reply = toolkit(chat).watch_price("NIFTY", "NSE_INDEX", "above 24450", "x")

        assert reply.count("Watch #") == 1 and "now " not in reply
        (row,) = agent_db.watches_of(chat, USER) or []
        assert row["set_price"] is None

    def test_cancel_drops_one_set_in_this_chat_only(self, market: dict[str, Any]) -> None:
        chat, elsewhere = conversation(), conversation()
        mine, theirs = stored(chat), stored(elsewhere)

        assert "is dropped" in toolkit(chat).watch_price(cancel=mine)
        assert agent_db.WATCH_NOT_FOUND in toolkit(chat).watch_price(cancel=theirs)
        assert (status_of(mine), status_of(theirs)) == ("cancelled", "watching")

    def test_a_chat_has_at_most_ten(self, market: dict[str, Any]) -> None:
        chat = conversation()
        for _ in range(agent_db.WATCHES_PER_CHAT):
            stored(chat)

        reply = toolkit(chat).watch_price("NIFTY", "NSE_INDEX", "above 24450", "x")

        assert "already has 10 watches" in reply

    def test_a_routine_s_run_sets_no_watch(self, market: dict[str, Any]) -> None:
        chat = conversation()

        reply = toolkit(chat, turn_origin="routine").watch_price(
            "NIFTY", "NSE_INDEX", "above 24450", "x"
        )

        assert "sets no watches" in reply


class TestCheck:
    def test_a_met_watch_fires_once_into_a_check_back_due_now(
        self, store: list[tuple[str, Any]]
    ) -> None:
        chat = conversation()
        watch = stored(chat, options={"trading_enabled": True, "web_search": False})
        prices = Prices({NIFTY: 24452.3})

        assert watches.check(prices, NOW) == 1
        assert watches.check(prices, NOW + timedelta(seconds=15)) == 0

        assert status_of(watch) == "fired"
        (due,) = agent_db.due_check_backs(NOW)
        assert due.watch_id == watch and due.options == {
            "trading_enabled": True,
            "web_search": False,
        }
        assert due.note == "Check the straddle"
        assert check_backs.opening(due, NOW) == (
            "[Watch] NIFTY (NSE_INDEX) is at 24,452.30, at or above 24,450.00 as you watched "
            "for: Check the straddle"
        )
        assert ("agent_watches", {"conversation_id": chat}) in store
        assert ("agent_check_backs", {"conversation_id": chat}) in store

    def test_a_long_note_reaches_the_watch_s_turn_whole(self, store: list[tuple[str, Any]]) -> None:
        note = "Check the straddle " + "and the skew " * 36
        note = note[: watches.NOTE_CHARS].strip()
        chat = conversation()
        stored(chat, note=note)

        watches.check(Prices({NIFTY: 24452.3}), NOW)

        (due,) = agent_db.due_check_backs(NOW)
        assert check_backs.opening(due, NOW).endswith(f"as you watched for: {note}")

    def test_an_unmet_watch_keeps_watching_and_remembers_the_price(
        self, store: list[tuple[str, Any]]
    ) -> None:
        chat = conversation()
        watch = stored(chat)

        watches.check(Prices({NIFTY: 24401.0}), NOW)
        store.clear()
        watches.check(Prices({NIFTY: 24401.0}), NOW + timedelta(seconds=15))
        unchanged = list(store)
        watches.check(Prices({NIFTY: 24410.5}), NOW + timedelta(seconds=30))

        assert status_of(watch) == "watching"
        assert agent_db.due_check_backs(NOW) == []
        (row,) = agent_db.watches_of(chat, USER) or []
        assert row["last_price"] == 24410.5
        assert unchanged == []
        assert store == [("agent_watches", {"conversation_id": chat})]

    def test_one_quote_call_a_trader_asks_each_pair_once(
        self, store: list[tuple[str, Any]]
    ) -> None:
        chat, theirs = conversation(), conversation(OTHER)
        stored(chat)
        stored(chat, when="below 24000")
        stored(theirs, user=OTHER)
        prices = Prices()

        watches.check(prices, NOW)

        assert sorted(prices.asked) == sorted([(OTHER, [NIFTY]), (USER, [NIFTY])])

    def test_a_price_that_cannot_be_read_leaves_the_watch_watching(
        self, store: list[tuple[str, Any]]
    ) -> None:
        watch = stored(conversation())

        def broken(
            _user: str, _pairs: Sequence[tuple[str, str]]
        ) -> Mapping[tuple[str, str], float]:
            raise RuntimeError("broker down")

        assert watches.check(broken, NOW) == 0
        assert status_of(watch) == "watching"

    def test_a_watch_past_its_time_ends_unmet_and_is_not_read(
        self, store: list[tuple[str, Any]]
    ) -> None:
        chat = conversation()
        watch = stored(chat, until=NOW - timedelta(seconds=1))
        prices = Prices({NIFTY: 99999.0})

        watches.check(prices, NOW)

        assert status_of(watch) == "expired"
        assert prices.asked == []
        assert [row["status"] for row in agent_db.watches_of(chat, USER) or []] == ["expired"]

    def test_the_clock_starts_a_met_watch_s_turn_in_the_same_tick(
        self, store: list[tuple[str, Any]]
    ) -> None:
        chat = conversation()
        stored(chat)
        asked: list[tuple[int, str, str]] = []

        def start(
            _user: str, conversation_id: int, message: str, _options: dict, origin: str
        ) -> TurnStart:
            asked.append((conversation_id, message, origin))
            return TurnStart(started=True)

        clock.tick(start, NOW, read_prices=Prices({NIFTY: 24452.3}))

        ((asked_chat, message, origin),) = asked
        assert (asked_chat, origin) == (chat, check_backs.WATCH_ORIGIN)
        assert message.startswith("[Watch] NIFTY (NSE_INDEX) is at 24,452.30")

    def test_deleting_the_chat_deletes_its_watches(self, store: list[tuple[str, Any]]) -> None:
        chat = conversation()
        stored(chat)

        assert agent_db.delete_conversation(chat, USER) == (True, None)

        assert agent_db.db_session.query(agent_db.AgWatch).count() == 0


@pytest.mark.usefixtures("store")
class TestRoutes:
    def test_a_chat_s_watches_are_listed_and_cancelled(self, routes: Any) -> None:
        chat = conversation()
        watch = stored(chat)

        status, body = bot_tests.call(routes, "get", f"/conversations/{chat}/watches")
        assert status == 200 and [row["id"] for row in body["data"]] == [watch]
        assert bot_tests.call(routes, "delete", f"/conversations/{chat}/watches/{watch}")[0] == 200

        assert bot_tests.call(routes, "get", f"/conversations/{chat}/watches")[1]["data"] == []

    def test_the_page_changes_where_one_is_also_sent(
        self, routes: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(report_delivery, "set_up", lambda _name: True)
        chat = conversation()
        watch = stored(chat)

        status, body = bot_tests.call(
            routes, "patch", f"/conversations/{chat}/watches/{watch}", {"send_to": ["whatsapp"]}
        )

        assert status == 200, body
        (row,) = bot_tests.call(routes, "get", f"/conversations/{chat}/watches")[1]["data"]
        assert row["send_to"] == ["whatsapp"]

    def test_a_chat_keeps_a_chosen_channel_that_stopped_being_set_up(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(report_delivery, "set_up", lambda name: name != "slack")
        chat = conversation()
        watch = stored(chat, options={"trading_enabled": False, "send_to": ["slack"]})

        reply = toolkit(chat).watch_price(change=watch, send_to=["telegram", "slack"])

        assert "Not changed" not in reply, reply
        (row,) = agent_db.watches_of(chat, USER) or []
        assert row["send_to"] == ["telegram", "slack"]

    def test_another_trader_s_chat_and_watch_are_not_found(self, routes: Any) -> None:
        theirs = conversation(OTHER)
        watch = stored(theirs, user=OTHER)
        assert (
            bot_tests.call(
                routes, "patch", f"/conversations/{theirs}/watches/{watch}", {"send_to": []}
            )[0]
            == 404
        )

        assert bot_tests.call(routes, "get", f"/conversations/{theirs}/watches")[0] == 404
        assert (
            bot_tests.call(routes, "delete", f"/conversations/{theirs}/watches/{watch}")[0] == 404
        )
        assert status_of(watch) == "watching"
