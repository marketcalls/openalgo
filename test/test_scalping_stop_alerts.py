"""A stop that did not close its position is heard: in the browser and on the phone.

Ten seconds after an order went out without an answer, and then how it ended. At
once when it got no clear one, twice more while it still shows as open, and
again after a restart, for a trader who is not looking at /scalping or at
OpenAlgo at all. The harness is in ``scalping_desk``.
"""

from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace

import greenlet
import pytest
from scalping_desk import LEG, SYMBOL, ThreadsInTheClock

from database import scalping_db
from events import SplitCompletedEvent
from events.alert_events import AlertRaisedEvent
from events.scalping_events import StopExitEvent
from services import split_order_service
from services.alerts import router, settings
from services.alerts.categories import CATEGORY_IDS, OPENALGO_UPDATES
from services.alerts.channels.telegram import TelegramChannel
from services.alerts.channels.whatsapp import WhatsAppChannel
from services.alerts.formatting import build_message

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


NO_ANSWER = (
    "No answer from the broker yet for 1 order of this exit. Check the order book. "
    "Wait for the next message before you close anything yourself."
)


@pytest.mark.parametrize(
    ("opened", "script", "when"),
    [
        (75, ["slow"], 10),
        (3600, ["slow", "slow"], 10),
        (5400, ["fill", "fill", "slow"], 11),
        (5400, ["fill@4", "fill@4", "fill@120"], 19),
    ],
)
def test_the_trader_hears_after_ten_seconds_without_an_answer(desk, opened, script, when) -> None:
    exchange = desk.open(opened, script)
    desk.notices = heard = Heard(desk)
    desk.breach(400)
    assert heard[0] == ("error", NO_ANSWER)
    assert heard.count(("error", NO_ANSWER)) == 1
    assert heard.at[0] == pytest.approx(when, abs=1)
    assert desk.alerts[0].text == NO_ANSWER
    assert desk.alerts[0].needs_trader
    assert len(exchange.asked) == len(script)


def test_who_heard_that_there_is_no_answer_hears_that_the_orders_went_out(desk) -> None:
    desk.open(3600, ["fill@30", "fill@30"])
    desk.notices = heard = Heard(desk)
    desk.breach(120)
    assert [status for status, _message in heard] == ["error", "success"]
    assert heard.at == [10, 60]
    assert heard[1][1] == "Every order to close the position has gone out."
    assert [alert.needs_trader for alert in desk.alerts] == [True, False]
    assert not desk.stop_is_on()


def test_who_heard_that_there_is_no_answer_hears_when_a_later_try_closes_it(desk) -> None:
    exchange = desk.open(75, ["refused@15"])
    desk.breach(120)
    waiting, refused, closed = desk.notices
    assert waiting == ("error", NO_ANSWER)
    assert refused[0] == "error"
    assert "It is tried again while the price is beyond the stop." in refused[1]
    assert closed[0] == "success"
    assert len(exchange.asked) == 2


def test_each_exit_says_only_once_that_there_is_no_answer(desk) -> None:
    desk.open(75, ["refused@12"] * 400)
    desk.breach(3600)
    assert desk.notices.count(("error", NO_ANSWER)) == 1
    desk.clock.run(130)
    desk.breach(60)
    assert desk.notices.count(("error", NO_ANSWER)) == 2
    assert "It is tried again" in desk.errors[-1]


ANSWERS = ["fill@25", "refused@25", "lost_resting@25", "gateway@25", "no_route@25"]
CHANGES = {
    "nothing": lambda desk: None,
    "closed": lambda desk: desk.close_row(desk.exchange.opened),
    "removed": lambda desk: desk.remove_stop(),
    "moved": lambda desk: desk.set_stop(distance=8.0),
}


@pytest.mark.parametrize("opened", [75, 3600])
@pytest.mark.parametrize("answer", ANSWERS)
@pytest.mark.parametrize("change", CHANGES)
def test_who_heard_that_there_is_no_answer_always_hears_the_end(
    desk, opened, answer, change
) -> None:
    """What a Close sends less than asked is said on the page alone, where they pressed it."""
    exchange = desk.open(opened, [answer])
    desk.tick()
    desk.clock.run(12)
    assert desk.notices == [("error", NO_ANSWER)]
    CHANGES[change](desk)
    desk.clock.run(60)
    exchange.faults.clear()
    assert len(desk.notices) > 1
    assert ("error", NO_ANSWER) not in desk.notices[1:]
    on_the_page = [message for _status, message in desk.notices if "your Close sen" not in message]
    assert [alert.text for alert in desk.alerts] == on_the_page
    assert len(on_the_page) > 1


@pytest.mark.parametrize(
    ("change", "answer", "end"),
    [
        (
            "closed",
            "fill@25",
            (
                "error",
                "The stop was sending an order when you closed the position. The broker confirmed "
                "the order to close 75. Your Close went out too, so 75 may have been closed twice. "
                "Check the order book and the position.",
            ),
        ),
        (
            "closed",
            "no_route@25",
            (
                "success",
                "The stop was sending an order when you closed the position. The order to close 75 "
                "was refused. Only your Close went out.",
            ),
        ),
        (
            "removed",
            "no_route@25",
            (
                "error",
                "The stop had already fired when you removed it. The order to close 75 was "
                "refused. It sends nothing more. 75 is still open and has no stop. Check the "
                "order book and the position.",
            ),
        ),
        (
            "removed",
            "fill@25",
            (
                "warning",
                "The stop had already fired when you removed it. Every order to close the position "
                "has gone out.",
            ),
        ),
    ],
)
def test_the_last_message_says_what_happened_and_what_to_check(desk, change, answer, end) -> None:
    exchange = desk.open(75, [answer])
    exchange.position_lag = 14.0 if answer == "fill@25" else 0.0
    desk.tick()
    desk.clock.run(12)
    CHANGES[change](desk)
    desk.clock.run(60)
    assert exchange.faults == (
        ["150 sent with 75 open"] if change + answer == "closedfill@25" else []
    )
    exchange.faults.clear()
    assert desk.notices == [("error", NO_ANSWER), end]


def test_a_close_that_did_not_finish_beside_an_exit_that_did_is_no_success(desk) -> None:
    exchange = desk.open(3600, ["fill", "refused"])
    exchange.position_lag = 3.0
    desk.tick()
    desk.clock.run(4)
    exchange.script = ["fill@5", "lost_resting"]
    desk.tick()
    desk.clock.run(1)
    body, _code = desk.close_row(1800)
    assert body["status"] == "error"
    exchange.faults.clear()
    status, message = desk.notices[-1]
    assert status == "error"
    assert "Your Close went out too, so 1800 may have been closed twice." in message


def test_the_end_never_comes_before_the_message_that_there_is_no_answer(desk, monkeypatch) -> None:
    desk.open(75, ["fill@10.3"])
    show = desk.monitor._show

    def slow_to_show(run, notice, **to) -> None:
        if notice["message"] == NO_ANSWER:
            desk.clock.sleep(3)
        show(run, notice, **to)

    monkeypatch.setattr(desk.monitor, "_show", slow_to_show)
    desk.tick()
    desk.clock.run(60)
    assert [status for status, _message in desk.notices] == ["error", "success"]


def test_an_exit_that_takes_long_but_is_answered_says_nothing(desk) -> None:
    exchange = desk.open(36_000, ["fill@4"] * 20)
    started = desk.clock.now
    desk.breach(120)
    assert exchange.asked[-1][1] - started > 70
    assert desk.notices == []


@pytest.mark.parametrize("order", UNCLEAR)
@pytest.mark.parametrize("timeout", [30, 120])
def test_the_trader_hears_before_the_position_is_read_again(desk, order, timeout) -> None:
    """The broker answers nothing any more, so every read takes as long as an order did.

    Zerodha's plugin first looks for the order by its tag, for two seconds.
    """
    opened, _script = UNCLEAR[order]
    exchange = desk.open(opened, ["slow"] * 2)
    desk.breach(20)
    desk.notices = heard = Heard(desk)
    assert exchange.reads == 1

    def slow_read() -> tuple[bool, dict, int]:
        desk.clock.sleep(timeout)
        return failed()

    exchange.position_answer = slow_read
    desk.clock.run(600)
    last_answer = 40 if order == "split" else 10
    assert last_answer <= heard.at[0] <= last_answer + 5
    assert "may have been placed" in heard[0][1]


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
    assert "2 got no clear answer, for 3600" in desk.errors[-1]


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


def alert_for(event: StopExitEvent | SplitCompletedEvent) -> AlertRaisedEvent:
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


@pytest.fixture
def telegram_messages(monkeypatch) -> list[tuple]:
    """What the Telegram channel sends: (Telegram id, message)."""
    import services.telegram_alert_service as telegram

    sent: list[tuple] = []
    monkeypatch.setattr(telegram.telegram_alert_service, "is_bot_active", lambda: True)
    monkeypatch.setattr(
        telegram,
        "get_telegram_user_by_username",
        lambda name: {"telegram_id": 7, "notifications_enabled": name == "trader"},
    )
    monkeypatch.setattr(telegram.alert_executor, "submit", lambda *args: sent.append(args[1:]))
    return sent


def test_what_telegram_is_sent(telegram_messages) -> None:
    TelegramChannel().deliver(alert_for(EVENT))
    ((telegram_id, message),) = telegram_messages
    assert telegram_id == 7
    assert message.startswith("*Stop Needs You*")
    assert "The stop has not closed it" in message


class WhatsApp:
    """The paired device, which connects ``after`` seconds."""

    def __init__(self, monkeypatch, clock, after: float) -> None:
        import services.whatsapp_alert_service as alerts
        import services.whatsapp_bot_service as bot

        self.sent: list[tuple[str, int]] = []
        self.asked = 0
        self.fails_once_with: BaseException | None = None
        self._clock = clock
        self._started = clock.now
        self._after = after
        device = SimpleNamespace(
            is_ready=self._is_ready, send_sync=self._send, unavailable_reason=lambda: None
        )
        monkeypatch.setattr(bot, "whatsapp_bot_service", device)
        config = {"is_paired": True, "owner_username": "trader"}
        monkeypatch.setattr(alerts, "get_bot_config", lambda: config)
        monkeypatch.setattr(alerts, "get_whatsapp_user_by_username", lambda _name: None)
        monkeypatch.setattr(alerts, "threading", ThreadsInTheClock(clock))
        monkeypatch.setattr(
            alerts.alert_executor, "submit", lambda send, *args: clock.at(0, lambda: send(*args))
        )

    def _is_ready(self) -> bool:
        self.asked += 1
        error, self.fails_once_with = self.fails_once_with, None
        if error is not None:
            raise error
        return self._clock.now - self._started >= self._after

    def _send(self, text: str, **_kwargs: object) -> dict:
        self.sent.append((text, round(self._clock.now - self._started)))
        return {"sent": 1}


@pytest.mark.parametrize("after", [0, 8, 100])
def test_a_notice_about_a_stop_waits_until_whatsapp_has_connected(
    monkeypatch, clock, after
) -> None:
    device = WhatsApp(monkeypatch, clock, after)
    WhatsAppChannel().deliver(alert_for(EVENT))
    clock.run(300)
    ((message, when),) = device.sent
    assert message.startswith("*Stop Needs You*")
    assert when == after


def test_the_notices_that_wait_for_whatsapp_arrive_in_order(monkeypatch, clock) -> None:
    device = WhatsApp(monkeypatch, clock, after=8.2)
    texts = ["first", "second", "third"]
    for wait, text in zip((0, 0.5, 0.7), texts, strict=True):
        alert = alert_for(replace(EVENT, text=text))
        clock.at(wait, lambda alert=alert: WhatsAppChannel().deliver(alert))
    clock.run(30)
    arrived = "".join(message for message, _when in device.sent)
    assert [arrived.count(text) for text in texts] == [1, 1, 1]
    assert sorted(texts, key=arrived.index) == texts
    WhatsAppChannel().deliver(alert_for(replace(EVENT, text="fourth")))
    clock.run(1)
    assert len(device.sent) == 4


@pytest.mark.parametrize(
    ("error", "sent_at_once"),
    [(RuntimeError("database is locked"), ["second"]), (greenlet.GreenletExit(), [])],
    ids=["an error", "the thread is ended"],
)
def test_a_notice_that_fails_holds_up_no_later_one(monkeypatch, clock, error, sent_at_once) -> None:
    device = WhatsApp(monkeypatch, clock, after=0)
    device.fails_once_with = error
    texts = ["first", "second", "third"]

    def arrived() -> list[str]:
        return [text for message, _when in device.sent for text in texts if text in message]

    for text in texts[:2]:
        WhatsAppChannel().deliver(alert_for(replace(EVENT, text=text)))
    clock.run(10)
    assert arrived() == sent_at_once
    WhatsAppChannel().deliver(alert_for(replace(EVENT, text="third")))
    clock.run(10)
    assert arrived() == ["second", "third"]


def test_a_notice_about_a_stop_is_dropped_when_whatsapp_stays_away(monkeypatch, clock) -> None:
    device = WhatsApp(monkeypatch, clock, after=200)
    WhatsAppChannel().deliver(alert_for(EVENT))
    clock.run(150)
    asked = device.asked
    clock.run(300)
    assert device.sent == []
    assert device.asked == asked


def test_an_order_alert_does_not_wait_for_whatsapp(monkeypatch, clock) -> None:
    device = WhatsApp(monkeypatch, clock, after=8)
    order = AlertRaisedEvent(
        api_type="placeorder",
        request_data=dict(LEG),
        response_data={"status": "success", "orderid": "7"},
        username="trader",
    )
    WhatsAppChannel().deliver(order)
    clock.run(300)
    assert device.sent == []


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
    desk, monkeypatch, telegram_messages, script, said, never
) -> None:
    published: list[object] = []
    monkeypatch.setattr(split_order_service.bus, "publish", published.append)
    desk.open(3600, script)
    desk.breach(1)
    desk.clock.run(10)
    (event, *_later) = [event for event in published if isinstance(event, SplitCompletedEvent)]
    message = build_message("splitorder", event.request_data, event.response_data)
    TelegramChannel().deliver(replace(alert_for(event), username="trader"))
    title = "Split Order Needs You" if "No clear" in said else "Split Order Executed"
    assert message.title == title
    assert telegram_messages[0][1].startswith(f"*{title}*")
    for text in ("\n".join(message.lines), telegram_messages[0][1]):
        assert said in text
        assert never not in text
