"""A stop that did not close its position is heard: in the browser and on the phone.

At once when an order got no clear answer, twice more while it still shows as
open, and again after a restart, for a trader who is not looking at /scalping
or at OpenAlgo at all. The harness is in ``scalping_desk``.
"""

from __future__ import annotations

import pytest
from scalping_desk import LEG, SYMBOL

from database import scalping_db
from events import SplitCompletedEvent
from events.alert_events import AlertRaisedEvent
from events.scalping_events import StopExitEvent
from services import split_order_service
from services.alerts import router, settings
from services.alerts.categories import CATEGORY_IDS, OPENALGO_UPDATES
from services.alerts.channels.telegram import TelegramChannel
from services.alerts.formatting import build_message
from services.telegram_alert_service import TelegramAlertService

pytest_plugins = ["scalping_desk"]

UNCLEAR = {"one order": (75, ["lost_before"]), "split": (3600, ["lost_before", "lost_before"])}


class Heard(list):
    """The notices of a desk, with the seconds since the stop fired."""

    def __init__(self, desk) -> None:
        super().__init__()
        self._clock = desk.clock
        self._start = desk.clock.now
        self.at: list[int] = []

    def append(self, item) -> None:
        self.at.append(round(self._clock.now - self._start))
        super().append(item)


# ---------------------------------------------------------------- when


@pytest.mark.parametrize("order", UNCLEAR)
@pytest.mark.parametrize("timeout", [30, 120])
def test_the_trader_hears_before_the_position_is_read_again(desk, order, timeout) -> None:
    """The broker answers nothing any more, so every read takes as long as an order did.

    Zerodha's plugin first looks for the order by its tag, for two seconds.
    """
    opened, _script = UNCLEAR[order]
    exchange = desk.open(opened, ["slow"] * 2)
    desk.notices = heard = Heard(desk)
    desk.breach(1)
    assert exchange.reads == 1

    def slow_read() -> tuple[bool, dict, int]:
        desk.clock.sleep(timeout)
        return failed()

    exchange.position_answer = slow_read
    desk.clock.run(600)
    last_answer = 60 if order == "split" else 30
    assert last_answer <= heard.at[0] <= last_answer + 5


def failed() -> tuple[bool, dict, int]:
    return False, {"status": "error", "message": "timed out"}, 500


@pytest.mark.parametrize("order", UNCLEAR)
def test_the_trader_hears_at_once_then_after_five_and_fifteen_minutes(desk, order) -> None:
    desk.open(*UNCLEAR[order])
    desk.notices = heard = Heard(desk)
    desk.breach(3600)
    assert heard.at == [pytest.approx(when, abs=8) for when in (0, 300, 900)]
    assert len({message for _status, message in heard}) == 1
    assert [alert.text for alert in desk.alerts] == [message for _status, message in heard]


def test_no_reminder_when_the_position_cannot_be_read(desk) -> None:
    exchange = desk.open(75, ["lost_before"])
    desk.breach(10)
    exchange.position_answer = failed
    desk.breach(3600)
    assert len(desk.notices) == 1


@pytest.mark.parametrize("change", ["set_stop", "remove_stop", "arm_again"])
def test_no_reminder_once_the_trader_has_done_something(desk, change) -> None:
    desk.open(75, ["lost_before"])
    desk.breach(10)
    getattr(desk, change)()
    desk.clock.run(3600)
    assert len(desk.notices) == 1


def test_an_exit_after_arm_again_has_its_own_reminders_only(desk) -> None:
    exchange = desk.open(75, ["lost_before"])
    desk.breach(10)
    desk.arm_again()
    exchange.script = ["lost_before"]
    desk.breach(3600)
    assert len(exchange.asked) == 2
    assert len(desk.notices) == 1 + 3


def test_the_reminder_finds_the_position_closed_and_says_so(desk) -> None:
    exchange = desk.open(75, ["lost_before"])
    desk.breach(10)
    exchange.opened = 0
    desk.clock.run(3600)
    assert [status for status, _message in desk.notices] == ["error", "success"]
    assert [alert.needs_trader for alert in desk.alerts] == [True, False]
    assert not desk.stop_is_on()


def test_a_second_order_without_an_answer_is_told_at_once(desk) -> None:
    exchange = desk.open(5400, ["gateway", "refused", "refused"])
    desk.breach(1)
    assert len(desk.errors) == 1
    exchange.script = ["gateway", "refused"]
    desk.breach(6)
    assert len(desk.errors) == 2
    assert "2 got no clear answer from the broker, for 3600" in desk.errors[-1]


def test_a_reminder_does_not_read_the_book_of_the_other_mode(desk, monkeypatch) -> None:
    exchange = desk.open(75, ["lost_before"])
    desk.breach(10)
    exchange.opened = 0
    monkeypatch.setattr(desk.monitor, "_mode", lambda: "analyze")
    desk.clock.run(3600)
    assert len(scalping_db.get_active_sl_states("live")) == 1


# ---------------------------------------------------------------- after a restart


@pytest.mark.parametrize("script", [["lost_before"], ["refused"]], ids=["unclear", "refused"])
def test_after_a_restart_the_phone_hears_at_once_and_a_browser_when_it_opens(desk, script) -> None:
    desk.open(75, script + ["refused"] * 9)
    desk.breach(10)
    desk.alerts.clear()
    desk.start_app()
    assert len(desk.alerts) == 1
    shown = desk.open_browser()
    if script == ["refused"]:
        assert shown == []
        return
    (notice,) = shown
    assert notice["symbol"] == SYMBOL
    assert notice["stays"] and notice["seen_before"]
    assert notice["message"] == desk.alerts[0].text
    desk.clock.run(1000)
    assert len(desk.alerts) == 3


def test_a_browser_that_opens_is_shown_nothing_that_is_over(desk) -> None:
    desk.open(75, ["lost_before"])
    desk.breach(10)
    assert len(desk.open_browser()) == 1
    desk.arm_again()
    assert desk.open_browser() == []


# ---------------------------------------------------------------- in the browser


def test_the_message_stays_until_it_is_closed_and_the_next_takes_its_place(desk) -> None:
    exchange = desk.open(75, ["lost_before"])
    desk.breach(10)
    exchange.opened = 0
    desk.clock.run(400)
    needs_you, over = desk.shown
    assert (needs_you["status"], needs_you["stays"]) == ("error", True)
    assert (over["status"], over["stays"]) == ("success", False)
    assert needs_you["id"] == over["id"] == f"stop-exit:NFO:{SYMBOL}:NRML"


# ---------------------------------------------------------------- on the phone


EVENT = StopExitEvent(username="trader", **LEG, text="The stop has not closed it. Check it.")


def alert_for(event: StopExitEvent) -> AlertRaisedEvent:
    alert = router.alert_for(event)
    assert alert is not None
    return alert


@pytest.mark.parametrize(
    ("groups", "enabled", "is_sent"),
    [
        *[({group}, True, group != OPENALGO_UPDATES) for group in CATEGORY_IDS],
        (set(CATEGORY_IDS), False, False),
        (set(), True, False),
    ],
)
def test_every_channel_that_hears_of_orders_hears_of_it(
    monkeypatch, groups, enabled, is_sent
) -> None:
    chosen = settings.ChannelSettings(enabled=enabled, categories=frozenset(groups))
    monkeypatch.setattr(router, "settings_for", lambda _channel: chosen)
    alert = alert_for(EVENT)
    assert alert.username == "trader"
    assert bool(router.recipients(alert, [TelegramChannel()])) is is_sent


def test_what_telegram_is_sent(monkeypatch) -> None:
    import services.telegram_alert_service as telegram

    sent = []
    monkeypatch.setattr(telegram.telegram_alert_service, "is_bot_active", lambda: True)
    monkeypatch.setattr(
        telegram,
        "get_telegram_user_by_username",
        lambda name: {"telegram_id": 7, "notifications_enabled": name == "trader"},
    )
    monkeypatch.setattr(telegram.alert_executor, "submit", lambda *args: sent.append(args[1:]))
    TelegramChannel().deliver(alert_for(EVENT))
    ((telegram_id, message),) = sent
    assert telegram_id == 7
    assert message.startswith("*Stop Needs You*")
    assert "The stop has not closed it" in message


@pytest.mark.parametrize(
    ("needs_trader", "title"), [(True, "Stop Needs You"), (False, "Stop Exit Finished")]
)
@pytest.mark.parametrize("mode", ["live", "analyze"])
def test_what_every_channel_says(needs_trader, title, mode) -> None:
    event = StopExitEvent(**LEG, text="What happened.", needs_trader=needs_trader, mode=mode)
    alert = alert_for(event)
    message = build_message(alert.api_type, alert.request_data, alert.response_data)
    assert message.title == title
    assert f"Symbol: {SYMBOL}" in message.lines
    assert "What happened." in message.lines
    assert ("Mode: ANALYZE MODE - No Real Order" in message.lines) is (mode == "analyze")


@pytest.mark.parametrize(
    ("script", "said", "never"),
    [
        (["lost_before", "lost_before"], "No clear answer from the broker: 2", "rejected"),
        (["gateway", "empty"], "No clear answer from the broker: 2", "rejected"),
        (["fill", "no_id"], "No clear answer from the broker: 1", "rejected"),
        (["refused", "lost_before"], "No clear answer from the broker: 1", "rejected"),
        (["refused", "refused"], "All orders rejected", "No clear answer"),
        (["fill", "refused"], "Partial fill", "No clear answer"),
    ],
)
def test_the_alert_about_a_split_exit_calls_no_unclear_order_rejected(
    desk, monkeypatch, script, said, never
) -> None:
    published: list[object] = []
    monkeypatch.setattr(split_order_service.bus, "publish", published.append)
    desk.open(3600, script)
    desk.breach(1)
    desk.clock.run(10)
    (event, *_later) = [event for event in published if isinstance(event, SplitCompletedEvent)]
    lines = "\n".join(build_message("splitorder", event.request_data, event.response_data).lines)
    telegram = TelegramAlertService().format_order_details(
        "splitorder", event.request_data, event.response_data
    )
    for text in (lines, telegram):
        assert said in text
        assert never not in text
