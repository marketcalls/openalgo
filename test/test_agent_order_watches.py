"""Order watches: the order's own update brings the bot back to the chat that watched it."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import timedelta
from typing import Any

import pytest
import test_agent_watches as watch_tests

from database import agent_db, auth_db, settings_db
from events.order_events import OrderUpdateEvent
from services import orderstatus_service
from services.agent import check_backs, clock, order_watches, watches
from services.agent.order_watches import OrderState
from services.agent.unattended import TurnStart

pytestmark = pytest.mark.usefixtures("rollover_half_a_day_away")

USER = watch_tests.USER
OTHER = watch_tests.OTHER
NOW = watch_tests.NOW
store = watch_tests.store
routes = watch_tests.routes
conversation = watch_tests.conversation
toolkit = watch_tests.toolkit

ORDER_ID = "250408000989443"
OPEN_ORDER = {
    "orderid": ORDER_ID,
    "symbol": "NIFTY24DECFUT",
    "exchange": "NFO",
    "action": "BUY",
    "quantity": 50,
    "price": 24400.0,
    "pricetype": "LIMIT",
    "product": "NRML",
    "order_status": "open",
    "average_price": 0.0,
}


@pytest.fixture(autouse=True)
def nothing_remembered() -> Iterator[None]:
    order_watches.forget_all()
    yield
    order_watches.forget_all()


@pytest.fixture
def book(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """Today's order book the tool reads, an id not in it answering 404; ``reached``
    holds the traders whose broker sends order updates, and ``mode`` the book's mode."""
    orders: dict[str, Any] = {ORDER_ID: dict(OPEN_ORDER)}

    def get_order_status(status_data: dict[str, Any], api_key: str | None = None) -> Any:
        order = orders.get(status_data["orderid"])
        if order is None:
            return False, {"status": "error", "message": "Order not found"}, 404
        mode = {"mode": orders["mode"]} if "mode" in orders else {}
        return True, {"status": "success", "data": order, **mode}, 200

    monkeypatch.setattr(orderstatus_service, "get_order_status", get_order_status)
    monkeypatch.setattr(order_watches, "updates_reach", lambda user: user in orders["reached"])
    orders["reached"] = {USER}
    return orders


def update(status: str, *, user: str | None = USER, **values: Any) -> OrderUpdateEvent:
    return OrderUpdateEvent(
        orderid=values.pop("orderid", ORDER_ID),
        symbol="NIFTY24DECFUT",
        exchange="NFO",
        action="BUY",
        quantity=50,
        order_status=status,
        request_data={} if user is None else {"user_id": user},
        **values,
    )


def watched(chat: int, *, user: str = USER, orderid: str = ORDER_ID, **values: Any) -> int:
    row, failure = agent_db.add_watch(
        user,
        None,
        chat,
        agent_db.NewWatch(
            symbol="NIFTY24DECFUT",
            exchange="NFO",
            condition=agent_db.ORDER_CONDITION,
            level=0.0,
            note=values.get("note", "Place the stop at 24,300"),
            expires_at=values.get("until", check_backs.utcnow() + timedelta(days=1)),
            set_price=None,
            options={"trading_enabled": True, "web_search": False},
            orderid=orderid,
        ),
    )
    assert row is not None, failure
    return int(row["id"])


def sandbox_reads(monkeypatch: pytest.MonkeyPatch, *, platform_on_paper: bool) -> list[bool]:
    """Whether each order lookup reached the sandbox, with the platform in analyze mode or not."""
    reads: list[bool] = []

    def get_order_status(status_data: dict[str, Any], api_key: str | None = None) -> Any:
        reads.append(settings_db.get_analyze_mode())
        return True, {"status": "success", "data": {**OPEN_ORDER, "order_status": "complete"}}, 200

    monkeypatch.setattr(settings_db, "_settings_cache", {"analyze_mode": platform_on_paper})
    monkeypatch.setattr(auth_db, "get_api_key_for_tradingview", lambda _user: "key")
    monkeypatch.setattr(orderstatus_service, "get_order_status", get_order_status)
    return reads


def openings() -> list[str]:
    due = agent_db.due_check_backs(check_backs.utcnow() + timedelta(days=2))
    return [check_backs.opening(row, row.due_at) for row in due]


class TestWords:
    def test_a_fill_says_how_many_at_what_price(self) -> None:
        state = OrderState("complete", "NIFTY24DECFUT", "NFO", "BUY", 50, 50, 24398.5)

        assert order_watches.fire_words(ORDER_ID, state) == (
            f"Order {ORDER_ID} (BUY 50 NIFTY24DECFUT, NFO) is complete: 50 filled at "
            "24,398.50. You watched it for"
        )

    @pytest.mark.parametrize(
        ("state", "said"),
        [
            (OrderState("rejected", reason="Insufficient margin"), "rejected: Insufficient margin"),
            (OrderState("cancelled", quantity=50, filled=20), "cancelled, 20 of 50 filled first"),
            (OrderState("complete"), "complete"),
        ],
    )
    def test_each_ending_says_what_happened(self, state: OrderState, said: str) -> None:
        assert order_watches.outcome(state) == said

    @pytest.mark.parametrize(
        ("raw", "status"),
        [
            ("COMPLETE", "complete"),
            ("Canceled", "cancelled"),
            ("trigger_pending", "trigger pending"),
        ],
    )
    def test_a_broker_s_spelling_of_a_status_is_read_as_ours(self, raw: str, status: str) -> None:
        assert order_watches.status_of(raw) == status

    def test_the_longest_fired_words_fit_the_watch(self) -> None:
        order = OrderState("rejected", "S" * 60, "E" * 20, "BUY", 99999, reason="r" * 120)
        price = agent_db.ActiveWatch(1, USER, 1, "S" * 60, "E" * 20, "above", 1e12, "n", None)
        room = agent_db.AgWatch.__table__.c.fired_words.type.length

        assert len(order_watches.fire_words("9" * order_watches.ID_CHARS, order)) <= room
        assert len(watches.fire_words(price, 1e12)) <= room


@pytest.mark.usefixtures("store")
class TestTool:
    def test_an_open_order_is_watched_and_named_in_the_prompt(self, book: dict[str, Any]) -> None:
        chat = conversation()

        reply = toolkit(chat).watch_order(ORDER_ID, "Place the stop at 24,300")

        assert f"the order {ORDER_ID} (BUY 50 NIFTY24DECFUT, NFO), open now" in reply
        (row,) = agent_db.watches_of(chat, USER) or []
        assert (row["orderid"], row["condition"]) == (ORDER_ID, "order")
        section = watches.section(chat, USER)
        assert section is not None
        assert f"order {ORDER_ID} (NIFTY24DECFUT, NFO), until it ends or" in section.body

    def test_a_numeric_id_is_read_as_its_digits(self, book: dict[str, Any]) -> None:
        reply = toolkit(conversation()).watch_order(int(ORDER_ID), "x")

        assert "Watch #" in reply

    def test_an_order_not_in_today_s_book_is_not_watched(self, book: dict[str, Any]) -> None:
        chat = conversation()

        reply = toolkit(chat).watch_order("123", "x")

        assert "No order 123 is in today's order book" in reply
        assert agent_db.watches_of(chat, USER) == []

    def test_an_order_that_already_ended_is_not_watched(self, book: dict[str, Any]) -> None:
        book[ORDER_ID].update(order_status="complete", average_price=24398.5)

        reply = toolkit(conversation()).watch_order(ORDER_ID, "x")

        assert "is already complete: 50 filled at 24,398.50" in reply

    def test_an_ending_seen_while_it_was_being_set_fires_it_at_once(
        self, book: dict[str, Any]
    ) -> None:
        chat = conversation()
        order_watches.on_update(update("complete", average_price=24398.5, filled_quantity=50))

        toolkit(chat).watch_order(ORDER_ID, "Place the stop")

        assert [row["status"] for row in agent_db.watches_of(chat, USER) or []] == []
        assert openings() == [
            f"[Watch] Order {ORDER_ID} (BUY 50 NIFTY24DECFUT, NFO) is complete: 50 filled at "
            "24,398.50. You watched it for: Place the stop"
        ]

    def test_a_live_order_is_not_watched_when_its_broker_sends_no_updates(
        self, book: dict[str, Any]
    ) -> None:
        book["reached"] = set()

        reply = toolkit(conversation()).watch_order(ORDER_ID, "x")

        assert "sends OpenAlgo no order updates" in reply and "check_back" in reply

    def test_a_paper_order_is_watched_on_any_broker(self, book: dict[str, Any]) -> None:
        book["reached"] = set()
        book["mode"] = "analyze"

        assert "Watch #" in toolkit(conversation()).watch_order(ORDER_ID, "x")
        assert agent_db.watched_orders(check_backs.utcnow()) == [
            agent_db.WatchedOrder(USER, ORDER_ID, paper=True)
        ]

    def test_a_live_order_s_watch_is_looked_up_in_the_live_book(self, book: dict[str, Any]) -> None:
        assert "Watch #" in toolkit(conversation()).watch_order(ORDER_ID, "x")
        assert agent_db.watched_orders(check_backs.utcnow()) == [
            agent_db.WatchedOrder(USER, ORDER_ID, paper=False)
        ]

    def test_an_unreadable_update_feed_leaves_the_order_unread(
        self, book: dict[str, Any], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def busy(_user: str) -> bool:
            raise RuntimeError("the adapter registry is busy")

        monkeypatch.setattr(order_watches, "updates_reach", busy)

        reply = toolkit(conversation()).watch_order(ORDER_ID, "x")

        assert "Could not read order" in reply and "no order updates" not in reply

    def test_a_routine_s_run_watches_no_order(self, book: dict[str, Any]) -> None:
        reply = toolkit(conversation(), turn_origin="routine").watch_order(ORDER_ID, "x")

        assert "sets no watches" in reply

    def test_watch_price_s_cancel_drops_an_order_watch(self, book: dict[str, Any]) -> None:
        chat = conversation()
        watch = watched(chat)

        assert "is dropped" in toolkit(chat).watch_price(cancel=watch)
        assert watch_tests.status_of(watch) == "cancelled"


@pytest.mark.usefixtures("store")
class TestUpdates:
    def test_an_update_that_ends_the_order_fires_its_watches_once(
        self, store: list[tuple[str, Any]]
    ) -> None:
        chat = conversation()
        watch = watched(chat)

        order_watches.on_update(update("REJECTED", rejection_reason="Insufficient margin"))
        order_watches.on_update(update("REJECTED", rejection_reason="Insufficient margin"))

        assert watch_tests.status_of(watch) == "fired"
        assert openings() == [
            f"[Watch] Order {ORDER_ID} (BUY 50 NIFTY24DECFUT, NFO) is rejected: Insufficient "
            "margin. You watched it for: Place the stop at 24,300"
        ]
        assert ("agent_watches", {"conversation_id": chat}) in store

    @pytest.mark.parametrize(
        "event",
        [
            update("open"),
            update("trigger pending"),
            update("complete", user=OTHER),
            update("complete", user=None),
            update("complete", orderid="999"),
        ],
        ids=["open", "trigger-pending", "another-trader", "no-owner", "another-order"],
    )
    def test_an_update_that_is_not_this_trader_s_ending_fires_nothing(
        self, event: OrderUpdateEvent
    ) -> None:
        watch = watched(conversation())

        order_watches.on_update(event)

        assert watch_tests.status_of(watch) == "watching"

    def test_the_price_check_leaves_order_watches_alone(self) -> None:
        watch = watched(conversation())
        prices = watch_tests.Prices()

        watches.check(prices, NOW)

        assert prices.asked == []
        assert watch_tests.status_of(watch) == "watching"

    def test_an_order_watch_past_its_time_ends_unmet(self) -> None:
        watch = watched(conversation(), until=NOW - timedelta(seconds=1))

        watches.check(watch_tests.Prices(), NOW)

        assert watch_tests.status_of(watch) == "expired"

    def test_at_start_an_order_that_ended_meanwhile_fires_its_watch(self) -> None:
        ended, still_open = watched(conversation()), watched(conversation(), orderid="777")
        states = {ORDER_ID: OrderState("cancelled"), "777": OrderState("open")}

        fired = order_watches.reconcile(lambda order: states.get(order.orderid), NOW)

        assert fired == 1
        assert watch_tests.status_of(ended) == "fired"
        assert watch_tests.status_of(still_open) == "watching"

    @pytest.mark.parametrize(
        ("paper", "platform_on_paper", "reads"),
        [
            (True, False, [True]),
            (True, True, [True]),
            (False, False, [False]),
            (False, True, []),
        ],
    )
    def test_at_start_an_order_is_looked_up_in_the_book_it_was_watched_in(
        self,
        monkeypatch: pytest.MonkeyPatch,
        paper: bool,
        platform_on_paper: bool,
        reads: list[bool],
    ) -> None:
        looked = sandbox_reads(monkeypatch, platform_on_paper=platform_on_paper)

        state = order_watches.read_state(agent_db.WatchedOrder(USER, ORDER_ID, paper))

        assert looked == reads
        assert (state.status if state else None) == ("complete" if reads else None)

    def test_the_clock_starts_the_turn_with_the_order_s_ending(self) -> None:
        chat = conversation()
        watched(chat)
        order_watches.on_update(update("complete", average_price=24398.5, filled_quantity=50))
        asked: list[tuple[int, str, str]] = []

        def start(
            _user: str, conversation_id: int, message: str, _options: dict, origin: str
        ) -> TurnStart:
            asked.append((conversation_id, message, origin))
            return TurnStart(started=True)

        clock.tick(start, check_backs.utcnow(), read_prices=watch_tests.Prices())

        ((asked_chat, message, origin),) = asked
        assert (asked_chat, origin) == (chat, check_backs.WATCH_ORIGIN)
        assert message.startswith(
            f"[Watch] Order {ORDER_ID} (BUY 50 NIFTY24DECFUT, NFO) is complete"
        )


class TestSubscription:
    def test_the_agent_listens_on_the_critical_lane_once(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from utils import event_bus

        subscribed: list[tuple[str, bool]] = []
        monkeypatch.setattr(
            event_bus.bus,
            "subscribe",
            lambda topic, _callback, name="", critical=False: subscribed.append((topic, critical)),
        )
        monkeypatch.setattr(order_watches, "_subscribed", type(order_watches._subscribed)())

        assert order_watches.subscribe() is True
        assert order_watches.subscribe() is False
        assert subscribed == [("order.update", True)]

    def test_a_trader_s_updates_reach_while_their_adapter_runs(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from services import order_update_service

        monkeypatch.setattr(
            order_update_service,
            "get_order_update_status",
            lambda: {USER: {"broker": "zerodha", "connected": False}},
        )

        assert order_watches.updates_reach(USER) is True
        assert order_watches.updates_reach(OTHER) is False
