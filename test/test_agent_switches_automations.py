"""Switches that stop a bot's work without deleting it: each bot's "Automations on",
"Pause all", a paused price watch or check-back, and a chat-app link switched off."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
import test_agent_bots as bot_tests
import test_agent_chat_apps as chat_app_tests
import test_agent_check_backs as check_back_tests
import test_agent_order_watches as order_tests
import test_agent_routine_triggers as trigger_tests
import test_agent_routines as routine_tests
import test_agent_watches as watch_tests
import test_migrate_agent as migrate_tests
from agent_engines_harness import scratch_agent_db

from database import agent_db
from services.agent import (
    automation_switches,
    bots,
    channel_approvals,
    chat_bridge,
    check_backs,
    events,
    inbox,
    order_watches,
    routine_calls,
    routines,
    watches,
)
from services.agent.order_watches import OrderState

pytestmark = pytest.mark.usefixtures("rollover_half_a_day_away")

USER = bot_tests.USER
OTHER = bot_tests.OTHER
NOW = routine_tests.NOW
routes = bot_tests.routes
call = bot_tests.call
Starter = routine_tests.Starter
bridge = chat_app_tests.bridge
published = chat_app_tests.published


@pytest.fixture
def store(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[None]:
    _session, cleanup = scratch_agent_db(monkeypatch, tmp_path)
    monkeypatch.setattr(routines, "trading_day", lambda _day: True)
    monkeypatch.setattr(events, "publish", lambda _name, _payload=None: None)
    yield
    cleanup()


def scheduled(bot_id: int | None = None) -> int:
    return routine_tests.made(bot_id=bot_id)


def builtin_automations_on() -> bool:
    return bool(agent_db.builtin_bot().automations_on)


def enabled(routine_id: int) -> bool:
    stored = agent_db.get_routine(routine_id, USER)
    assert stored is not None
    return bool(stored["enabled"])


def scheduled_ids() -> set[int]:
    return {routine.id for routine in agent_db.scheduled_routines()}


def open_item(item_id: int) -> bool:
    item = agent_db.get_inbox_item(USER, item_id)
    return item is not None and item["state"] == agent_db.INBOX_OPEN


def bot_off(bot_id: int) -> None:
    updated, failure = agent_db.update_bot(bot_id, USER, {"automations_on": False})
    assert updated is not None, failure


@pytest.mark.usefixtures("store")
class TestABotsAutomations:
    def test_a_bot_switched_off_runs_none_of_its_routines_and_each_keeps_its_switch(
        self,
    ) -> None:
        bot = bot_tests.new_bot()
        routine = scheduled(bot["id"])
        builtin_routine = scheduled()
        bot_off(bot["id"])
        starter = Starter()

        assert routines.run_due(starter, NOW) == 1

        ((_user, chat, _message, _options, _origin),) = starter.asked
        row = agent_db.get_conversation(chat, USER)
        assert row is not None and row.bot_id is None
        assert routine_tests.runs(routine) == []
        assert routine_tests.runs(builtin_routine)[0][0] == "started"
        assert enabled(routine)

    def test_switched_back_on_it_runs_again_but_never_a_time_missed_while_off(self) -> None:
        bot = bot_tests.new_bot()
        routine = scheduled(bot["id"])
        bot_off(bot["id"])
        assert routine not in scheduled_ids()

        updated, failure = agent_db.update_bot(bot["id"], USER, {"automations_on": True})

        assert updated is not None and updated["automations_on"] is True, failure
        assert routine in scheduled_ids()
        assert routines.run_due(Starter(), NOW) == 0
        assert routine_tests.runs(routine) == []

    def test_the_built_in_bot_has_the_same_switch(self) -> None:
        routine = scheduled()
        assert automation_switches.set_bot(USER, None, False) is None

        assert routines.run_due(Starter(), NOW) == 0
        assert builtin_automations_on() is False
        assert enabled(routine)

        assert automation_switches.set_bot(USER, None, True) is None
        assert routine in scheduled_ids()
        assert routines.run_due(Starter(), NOW) == 0

    def test_a_new_bot_has_its_automations_on(self) -> None:
        assert bot_tests.new_bot()["automations_on"] is True

    def test_an_event_routine_of_a_bot_switched_off_starts_nothing(self) -> None:
        bot = bot_tests.new_bot()
        routine, _ = trigger_tests.made("event", event={"on": "order_rejected"}, bot_id=bot["id"])
        bot_off(bot["id"])

        assert routine_calls.on_event(trigger_tests.rejected()) == 0
        assert trigger_tests.runs(routine) == []
        assert enabled(routine)

    def test_a_run_waiting_when_its_bot_was_switched_off_does_not_start(self) -> None:
        bot = bot_tests.new_bot()
        routine, _ = trigger_tests.made("event", event={"on": "order_rejected"}, bot_id=bot["id"])
        assert routine_calls.on_event(trigger_tests.rejected()) == 1
        bot_off(bot["id"])
        starter = Starter()

        assert routine_calls.start_waiting(starter) == 0

        assert starter.asked == []
        assert [(run["status"], run["outcome"]) for run in trigger_tests.runs(routine)] == [
            ("failed", routine_calls.AUTOMATIONS_PAUSED)
        ]

    def test_run_now_says_the_automations_are_paused(self) -> None:
        bot = bot_tests.new_bot()
        routine = scheduled(bot["id"])
        bot_off(bot["id"])

        outcome, message = routines.run_now(routine, USER, Starter())

        assert outcome is None
        assert message == routine_calls.PAUSED
        assert routine_tests.runs(routine) == []


@pytest.mark.usefixtures("store")
class TestPauseAll:
    def test_pause_all_stops_every_bot_and_keeps_every_switch(self) -> None:
        bot = bot_tests.new_bot()
        mine = scheduled(bot["id"])
        builtin_routine = scheduled()
        event_routine, _ = trigger_tests.made("event", event={"on": "order_rejected"})

        assert agent_db.set_automations_paused(True)

        assert routines.run_due(Starter(), NOW) == 0
        assert routine_calls.on_event(trigger_tests.rejected()) == 0
        assert trigger_tests.runs(event_routine) == []
        assert all(enabled(routine) for routine in (mine, builtin_routine, event_routine))
        stored = agent_db.get_bot(bot["id"], USER)
        assert stored is not None and bool(stored.automations_on)
        assert builtin_automations_on() is True

    def test_resuming_runs_none_of_the_times_missed_while_paused(self) -> None:
        mine = scheduled(bot_tests.new_bot()["id"])
        builtin_routine = scheduled()
        assert agent_db.set_automations_paused(True)
        assert scheduled_ids() == set()

        assert agent_db.set_automations_paused(False)

        assert scheduled_ids() == {mine, builtin_routine}
        assert routines.run_due(Starter(), NOW) == 0

    def test_a_switch_that_cannot_be_read_starts_nothing(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        scheduled()

        def unreadable(_key: str, _default: bool) -> bool:
            raise agent_db.SQLAlchemyError("locked")

        monkeypatch.setattr(agent_db, "_switch_now", unreadable)

        assert agent_db.scheduled_routines() == []
        assert routines.run_due(Starter(), NOW) == 0


@pytest.mark.usefixtures("store")
class TestWebhookWhilePaused:
    @pytest.mark.parametrize("why", ["routine", "bot", "builtin", "all"])
    def test_a_call_to_a_paused_routine_is_told_it_is_paused_and_runs_nothing(
        self, routes: Any, why: str
    ) -> None:
        bot = bot_tests.new_bot()
        routine, token = trigger_tests.made(
            "webhook", bot_id=None if why == "builtin" else bot["id"]
        )
        if why == "routine":
            agent_db.update_routine(routine, USER, {"enabled": False})
        elif why == "bot":
            bot_off(bot["id"])
        elif why == "builtin":
            assert automation_switches.set_bot(USER, None, False) is None
        else:
            assert agent_db.set_automations_paused(True)

        status, body = trigger_tests.post(routes, token, {"signal": "breakout"})

        assert (status, body) == (409, {"status": "paused", "message": routine_calls.PAUSED})
        assert trigger_tests.runs(routine) == []

    def test_switched_back_on_the_call_runs(self, routes: Any) -> None:
        routine, token = trigger_tests.made("webhook")
        assert agent_db.set_automations_paused(True)
        assert trigger_tests.post(routes, token, {"a": 1})[0] == 409
        assert agent_db.set_automations_paused(False)

        status, body = trigger_tests.post(routes, token, {"a": 2})

        assert status == 202 and body["status"] == "accepted"
        assert len(trigger_tests.runs(routine)) == 1


@pytest.mark.usefixtures("store")
class TestAutomationRoutes:
    def test_a_bot_s_switch_is_turned_off_and_on_from_the_page(self, routes: Any) -> None:
        bot = bot_tests.new_bot()

        status, body = call(routes, "patch", f"/bots/{bot['id']}/automations", {"on": False})
        assert status == 200 and body["data"] == {"on": False}
        stored = agent_db.get_bot(bot["id"], USER)
        assert stored is not None and not stored.automations_on

        assert call(routes, "patch", "/bots/builtin/automations", {"on": False})[0] == 200
        assert builtin_automations_on() is False

        status, listed = call(routes, "get", "/bots/all/routines")
        assert status == 200
        assert listed["automations"] == {
            "paused_all": False,
            "on": {"builtin": False, str(bot["id"]): False},
        }

    @pytest.mark.parametrize("body", [{"on": "no"}, {"on": 0}, {}, {"on": None}])
    def test_the_switch_takes_only_true_or_false(self, routes: Any, body: Any) -> None:
        status, _ = call(routes, "patch", "/bots/builtin/automations", body)

        assert status == 400
        assert builtin_automations_on() is True

    def test_another_trader_s_bot_is_not_found(self, routes: Any) -> None:
        theirs = bot_tests.new_bot(OTHER)

        status, _ = call(routes, "patch", f"/bots/{theirs['id']}/automations", {"on": False})

        assert status == 404
        stored = agent_db.get_bot(theirs["id"], OTHER)
        assert stored is not None and bool(stored.automations_on)

    def test_pause_all_is_read_and_set_from_the_page(self, routes: Any) -> None:
        assert call(routes, "get", "/automations/pause")[1]["data"] == {"paused": False}

        status, body = call(routes, "put", "/automations/pause", {"paused": True})

        assert status == 200 and body["data"] == {"paused": True}
        assert agent_db.automations_paused() is True
        assert call(routes, "get", "/bots/builtin/routines")[1]["automations"] == {
            "paused_all": True,
            "on": {"builtin": True},
        }
        assert call(routes, "put", "/automations/pause", {"paused": "yes"})[0] == 400
        assert agent_db.automations_paused() is True


def watch_reader(price: float) -> watch_tests.Prices:
    return watch_tests.Prices({watch_tests.NIFTY: price})


@pytest.mark.usefixtures("store")
class TestPausedWatches:
    def test_a_paused_watch_is_not_checked_and_resumed_it_fires(self) -> None:
        chat = check_back_tests.conversation()
        watch = watch_tests.stored(chat)
        row, failure = agent_db.set_watch_paused(watch, USER, True)
        assert row is not None and row["status"] == "paused", failure
        reader = watch_reader(24500.0)

        assert watches.check(reader, NOW) == 0
        assert reader.asked == []
        assert watch_tests.status_of(watch) == "paused"

        row, failure = agent_db.set_watch_paused(watch, USER, False)
        assert row is not None and row["status"] == "watching", failure
        assert watches.check(reader, NOW) == 1
        assert watch_tests.status_of(watch) == "fired"

    def test_a_paused_watch_still_ends_at_its_time(self) -> None:
        watch = watch_tests.stored(check_back_tests.conversation(), until=NOW + timedelta(hours=1))
        agent_db.set_watch_paused(watch, USER, True)

        watches.check(watch_reader(1.0), NOW + timedelta(hours=2))

        assert watch_tests.status_of(watch) == "expired"

    def test_a_paused_watch_still_counts_against_the_chat_s_watches(self) -> None:
        chat = check_back_tests.conversation()
        made = [watch_tests.stored(chat) for _ in range(agent_db.WATCHES_PER_CHAT)]
        agent_db.set_watch_paused(made[0], USER, True)

        _row, failure = agent_db.add_watch(
            USER,
            None,
            chat,
            agent_db.NewWatch("NIFTY", "NSE_INDEX", "above", 25000.0, "x", NOW, None, {}),
        )

        assert failure == f"This chat already has {agent_db.WATCHES_PER_CHAT} watches."

    def test_a_paused_watch_is_named_as_paused_to_the_bot(self) -> None:
        chat = check_back_tests.conversation()
        agent_db.set_watch_paused(watch_tests.stored(chat), USER, True)

        section = watches.section(chat, USER)

        assert section is not None and "(paused by the trader: not checked" in section.body

    def test_an_ended_or_another_trader_s_watch_is_not_paused(self) -> None:
        chat = check_back_tests.conversation()
        watch = watch_tests.stored(chat)
        assert agent_db.cancel_watch(watch, chat, USER)[0]

        assert agent_db.set_watch_paused(watch, USER, True) == (None, agent_db.WATCH_ENDED)
        theirs = watch_tests.stored(check_back_tests.conversation(OTHER), user=OTHER)
        assert agent_db.set_watch_paused(theirs, USER, True) == (None, agent_db.WATCH_NOT_FOUND)


class AnyStarter:
    """A turn starter that records the chat of each turn it starts, whatever started it."""

    def __init__(self) -> None:
        self.chats: list[int] = []

    def __call__(self, _user: str, chat: int, _message: str, _options: dict, _origin: str) -> Any:
        self.chats.append(chat)
        return check_back_tests.STARTED


@pytest.mark.usefixtures("store")
class TestSwitchesHoldWatchesAndCheckBacks:
    def test_pause_all_holds_a_due_check_back_and_it_starts_once_resumed(self) -> None:
        check_back = check_back_tests.stored(check_back_tests.conversation(), due=NOW)
        assert agent_db.set_automations_paused(True)
        starter = check_back_tests.Starter()

        assert check_backs.run_due(starter, check_backs.utcnow()) == 0
        assert check_back_tests.status_of(check_back) == ("pending", None)

        assert agent_db.set_automations_paused(False)
        assert check_backs.run_due(starter, check_backs.utcnow()) == 1
        assert check_back_tests.status_of(check_back)[0] == "started"

    @pytest.mark.usefixtures("background_starts_not_spaced")
    def test_a_bot_switched_off_holds_only_its_own_check_backs_and_price_watches(self) -> None:
        bot = bot_tests.new_bot()
        theirs = check_back_tests.conversation(bot_id=bot["id"])
        mine = check_back_tests.conversation()
        held = check_back_tests.stored(theirs, due=NOW, bot_id=bot["id"])
        check_back_tests.stored(mine, due=NOW)
        held_watch = watch_tests.stored(theirs, bot_id=bot["id"])
        watch_tests.stored(mine)
        bot_off(bot["id"])
        starter = AnyStarter()
        reader = watch_reader(24500.0)

        assert watches.check(reader, NOW) == 1
        assert check_backs.run_due(starter, NOW) == 2

        assert watch_tests.status_of(held_watch) == "watching"
        assert check_back_tests.status_of(held)[0] == "pending"
        assert starter.chats == [mine, mine]

    def test_pause_all_does_not_check_a_price_watch_until_resumed(self) -> None:
        watch = watch_tests.stored(check_back_tests.conversation())
        assert agent_db.set_automations_paused(True)
        reader = watch_reader(24500.0)

        assert watches.check(reader, NOW) == 0
        assert reader.asked == []

        assert agent_db.set_automations_paused(False)
        assert watches.check(reader, NOW) == 1
        assert watch_tests.status_of(watch) == "fired"

    def test_an_order_that_ends_while_held_is_noted_and_brings_the_bot_back_once_on(
        self,
    ) -> None:
        chat = check_back_tests.conversation()
        watch = order_tests.watched(chat)
        assert automation_switches.set_bot(USER, None, False) is None
        order_watches.forget_all()
        starter = AnyStarter()

        order_watches.on_update(order_tests.update("complete", average_price=24398.5))

        assert watch_tests.status_of(watch) == "fired"
        assert check_backs.run_due(starter, check_backs.utcnow()) == 0
        assert automation_switches.set_bot(USER, None, True) is None
        assert check_backs.run_due(starter, check_backs.utcnow()) == 1
        assert starter.chats == [chat]

    def test_a_routine_due_when_pause_all_goes_on_mid_tick_does_not_start(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        routine = scheduled()
        read = agent_db.scheduled_routines

        def read_then_pause() -> list[agent_db.ScheduledRoutine]:
            found = read()
            assert agent_db.set_automations_paused(True)
            return found

        monkeypatch.setattr(agent_db, "scheduled_routines", read_then_pause)
        starter = Starter()

        assert routines.run_due(starter, NOW) == 0
        assert starter.asked == []
        assert routine_tests.runs(routine) == []

    def test_a_check_back_due_when_its_bot_goes_off_mid_tick_does_not_start(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        bot = bot_tests.new_bot()
        chat = check_back_tests.conversation(bot_id=bot["id"])
        check_back = check_back_tests.stored(chat, due=NOW, bot_id=bot["id"])
        read = agent_db.due_check_backs

        def read_then_switch_off(now: Any, limit: int = 20) -> list[agent_db.DueCheckBack]:
            found = read(now, limit)
            bot_off(bot["id"])
            return found

        monkeypatch.setattr(agent_db, "due_check_backs", read_then_switch_off)
        starter = check_back_tests.Starter()

        assert check_backs.run_due(starter, NOW) == 0
        assert starter.asked == []
        assert check_back_tests.status_of(check_back) == ("pending", None)


@pytest.mark.usefixtures("store")
class TestPausedCheckBacks:
    def test_a_check_back_due_while_paused_waits_and_starts_once_resumed(self) -> None:
        chat = check_back_tests.conversation()
        check_back = check_back_tests.stored(chat, due=NOW)
        row, failure = agent_db.set_check_back_paused(check_back, USER, True)
        assert row is not None and row["status"] == "paused", failure
        starter = check_back_tests.Starter()

        assert check_backs.run_due(starter, NOW + timedelta(minutes=5)) == 0
        assert starter.asked == []
        assert check_back_tests.status_of(check_back) == ("paused", None)

        agent_db.set_check_back_paused(check_back, USER, False)
        assert check_backs.run_due(starter, check_backs.utcnow()) == 1
        assert check_back_tests.status_of(check_back)[0] == "started"

    def test_one_paused_for_days_is_not_missed_once_resumed(self) -> None:
        chat = check_back_tests.conversation()
        check_back = check_back_tests.stored(chat, due=NOW)
        agent_db.set_check_back_paused(check_back, USER, True)
        agent_db.set_check_back_paused(check_back, USER, False)
        starter = check_back_tests.Starter()

        assert check_backs.run_due(starter, check_backs.utcnow()) == 1

        ((_user, _chat, message, _options),) = starter.asked
        assert "Check-back set for" in message

    def test_a_paused_check_back_is_named_as_paused_to_the_bot(self) -> None:
        chat = check_back_tests.conversation()
        check_back = check_back_tests.stored(chat, due=NOW + timedelta(hours=1))
        agent_db.set_check_back_paused(check_back, USER, True)

        section = check_backs.section(chat, USER)

        assert section is not None and "(paused by the trader: it does not start" in section.body

    def test_a_paused_one_can_still_change_where_it_also_sends_and_stays_paused(self) -> None:
        chat = check_back_tests.conversation()
        check_back = check_back_tests.stored(chat, due=NOW + timedelta(hours=1))
        watch = watch_tests.stored(chat)
        agent_db.set_check_back_paused(check_back, USER, True)
        agent_db.set_watch_paused(watch, USER, True)

        for model, row_id in ((agent_db.AgCheckBack, check_back), (agent_db.AgWatch, watch)):
            assert agent_db.change_send_to(model, row_id, chat, USER, ["telegram"], {}) == (
                True,
                None,
            )
            assert agent_db.send_to_stored(model, row_id, USER) == ["telegram"]
        assert check_back_tests.status_of(check_back)[0] == "paused"
        assert watch_tests.status_of(watch) == "paused"

    def test_a_started_check_back_is_not_paused(self) -> None:
        check_back = check_back_tests.stored(check_back_tests.conversation(), due=NOW)
        assert check_backs.run_due(check_back_tests.Starter(), NOW) == 1

        found = agent_db.set_check_back_paused(check_back, USER, True)

        assert found == (None, agent_db.CHECK_BACK_ENDED)


@pytest.mark.usefixtures("store")
class TestWatchAndCheckBackRoutes:
    def test_the_automations_page_lists_and_pauses_a_bot_s_watches_and_check_backs(
        self, routes: Any
    ) -> None:
        bot = bot_tests.new_bot()
        chat = check_back_tests.conversation(bot_id=bot["id"])
        watch = watch_tests.stored(chat, bot_id=bot["id"])
        check_back = check_back_tests.stored(chat, due=NOW + timedelta(days=1), bot_id=bot["id"])
        builtin_watch = watch_tests.stored(check_back_tests.conversation())

        status, listed = call(routes, "get", f"/bots/{bot['id']}/watches")
        assert status == 200 and [row["id"] for row in listed["data"]] == [watch]
        everyone = call(routes, "get", "/bots/all/watches")[1]["data"]
        assert [row["id"] for row in everyone] == [watch, builtin_watch]

        status, body = call(routes, "patch", f"/watches/{watch}", {"paused": True})
        assert status == 200 and body["data"]["status"] == "paused"
        status, body = call(routes, "patch", f"/check-backs/{check_back}", {"paused": True})
        assert status == 200 and body["data"]["status"] == "paused"
        listed = call(routes, "get", f"/bots/{bot['id']}/check-backs")[1]["data"]
        assert [(row["id"], row["status"]) for row in listed] == [(check_back, "paused")]

    def test_a_resumed_order_watch_is_checked_against_the_book_at_once(
        self, routes: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        chat = check_back_tests.conversation()
        filled, still_open = order_tests.watched(chat), order_tests.watched(chat, orderid="777")
        for watch in (filled, still_open):
            assert call(routes, "patch", f"/watches/{watch}", {"paused": True})[0] == 200
        book = {order_tests.ORDER_ID: OrderState("complete", average_price=24398.5), "777": None}
        looked: list[str] = []

        def read_state(order: agent_db.WatchedOrder) -> OrderState | None:
            looked.append(order.orderid)
            return book[order.orderid]

        monkeypatch.setattr(order_watches, "read_state", read_state)
        order_watches.forget_all()

        status, body = call(routes, "patch", f"/watches/{filled}", {"paused": False})
        assert status == 200 and body["data"]["status"] == "fired"
        status, body = call(routes, "patch", f"/watches/{still_open}", {"paused": False})
        assert status == 200 and body["data"]["status"] == "watching"
        assert looked == [order_tests.ORDER_ID, "777"]
        assert watch_tests.status_of(filled) == "fired"

    def test_a_bad_body_or_another_trader_s_item_is_refused(self, routes: Any) -> None:
        theirs = watch_tests.stored(check_back_tests.conversation(OTHER), user=OTHER)
        mine = watch_tests.stored(check_back_tests.conversation())

        assert call(routes, "patch", f"/watches/{mine}", {"paused": "yes"})[0] == 400
        assert call(routes, "patch", f"/watches/{theirs}", {"paused": True})[0] == 404
        assert call(routes, "patch", "/check-backs/999", {"paused": True})[0] == 404
        assert watch_tests.status_of(theirs) == "watching"


class TestChatLinksSwitchedOff:
    def test_a_link_switched_off_answers_one_line_and_starts_nothing(
        self, bridge: Any, routes: Any
    ) -> None:
        bot = bot_tests.new_bot(name="Swing desk")
        chat_app_tests.paired(bot["id"])

        status, _ = call(routes, "patch", "/channels/telegram", {"enabled": False})
        assert status == 200
        app = chat_app_tests.Messages()

        chat_bridge.answer(chat_app_tests.account(), "How is NIFTY?", app)

        assert bridge.started == []
        assert app.said == [chat_bridge.paused_here("Swing desk")]
        assert agent_db.list_conversations(USER) == []
        assert chat_app_tests.link()["enabled"] is False

    def test_switched_back_on_it_answers(self, bridge: Any, routes: Any) -> None:
        chat_app_tests.paired()
        assert call(routes, "patch", "/channels/telegram", {"enabled": False})[0] == 200
        assert call(routes, "patch", "/channels/telegram", {"enabled": True})[0] == 200
        app = chat_app_tests.Messages()

        chat_bridge.answer(chat_app_tests.account(), "How is NIFTY?", app)

        assert len(bridge.started) == 1
        assert app.said == ["NIFTY is up."]

    def test_an_approval_pressed_in_a_paused_app_says_it_waits_in_openalgo_with_the_link(
        self, bridge: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("HOST_SERVER", "https://algo.example.in")
        chat_app_tests.paired()
        assert agent_db.set_channel_enabled(USER, "telegram", False)
        token = channel_approvals.hold(
            channel_approvals.Waiting(USER, 42, "run-1", "Buy 1 NIFTY", True, True, "req-1")
        )

        said = chat_bridge.decide(chat_app_tests.link(), token, True, chat_app_tests.Messages())

        assert said == (
            f"Telegram is off for {bots.builtin_name()}, so this request waits in OpenAlgo: "
            "https://algo.example.in/agent/c/42"
        )
        assert channel_approvals.is_held(token)

    def test_a_press_whose_request_has_gone_points_at_the_inbox(
        self, bridge: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("HOST_SERVER", "https://algo.example.in")
        chat_app_tests.paired()
        assert agent_db.set_channel_enabled(USER, "telegram", False)

        said = chat_bridge.decide(chat_app_tests.link(), "gone", False, chat_app_tests.Messages())

        assert said.endswith("waits in OpenAlgo: https://algo.example.in/agent/inbox")

    def test_a_report_question_is_not_offered_where_the_link_is_off_and_no_reply_answers_it(
        self, bridge: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        chat_app_tests.paired()
        assert agent_db.set_channel_enabled(USER, "telegram", False)
        pinged: list[tuple[Any, ...]] = []
        monkeypatch.setattr(inbox, "ping_question", lambda *args: pinged.append(args))
        sent: list[str] = []
        _main, item_id = chat_app_tests.TestReportQuestions().asked(monkeypatch, sent=sent)
        app = chat_app_tests.Messages()

        chat_bridge.answer(chat_app_tests.account(), "Yes, buy 1", app)

        assert bridge.started == []
        assert app.said == [chat_bridge.paused_here(bots.builtin_name())]
        assert len(sent) == 1 and "Your next message here" not in sent[0]
        assert [args[3] for args in pinged] == ["Buy SBIN?"]
        assert open_item(item_id)

    def test_a_question_held_before_the_link_went_off_waits_until_it_is_on_again(
        self, bridge: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        chat_app_tests.paired()
        main, item_id = chat_app_tests.TestReportQuestions().asked(monkeypatch)
        assert agent_db.set_channel_enabled(USER, "telegram", False)

        chat_bridge.answer(chat_app_tests.account(), "Yes, buy 1", chat_app_tests.Messages())

        assert bridge.started == []
        assert open_item(item_id)
        assert agent_db.set_channel_enabled(USER, "telegram", True)
        chat_bridge.answer(chat_app_tests.account(), "Yes, buy 1", chat_app_tests.Messages())
        assert [chat for _user, chat, _words, _trading in bridge.started] == [main]

    def test_the_switch_takes_only_true_or_false(self, bridge: Any, routes: Any) -> None:
        chat_app_tests.paired()

        assert call(routes, "patch", "/channels/telegram", {"enabled": "off"})[0] == 400
        assert call(routes, "patch", "/channels/telegram", {})[0] == 400
        assert chat_app_tests.link()["enabled"] is True


def test_a_store_from_before_the_switches_gains_them_on_and_keeps_its_rows(tmp_path: Path) -> None:
    migration = migrate_tests.migration
    engine = migrate_tests._engine(tmp_path, "switches.db")
    try:
        assert migration.apply(engine)
        with engine.begin() as connection:
            connection.exec_driver_sql("ALTER TABLE ag_bot DROP COLUMN automations_on")
            connection.exec_driver_sql("ALTER TABLE ag_channel DROP COLUMN enabled")
            connection.exec_driver_sql("ALTER TABLE ag_check_back DROP COLUMN resumed_at")
            connection.exec_driver_sql(
                "INSERT INTO ag_bot (user_id, name, may_trade, paper, archived, position, "
                "created_at, updated_at) VALUES ('trader', 'Options desk', 0, 0, 0, 0, "
                "'2026-12-01 00:00:00', '2026-12-01 00:00:00')"
            )
            connection.exec_driver_sql(
                "INSERT INTO ag_channel (user_id, kind, external_id, chat_id, label, trading, "
                "created_at) VALUES ('trader', 'telegram', '5550001', '5550001', '@trader', 0, "
                "'2026-12-01 00:00:00')"
            )

        assert migration.apply(engine)

        with engine.connect() as connection:
            bots = connection.exec_driver_sql("SELECT name, automations_on FROM ag_bot").all()
            links = connection.exec_driver_sql("SELECT label, enabled FROM ag_channel").all()
        assert bots == [("Options desk", 1)]
        assert links == [("@trader", 1)]
        assert "resumed_at" in migrate_tests._columns(engine, "ag_check_back")
        assert migration.schema_drift(engine) == ([], [], [])
    finally:
        engine.dispose()
