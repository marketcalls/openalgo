"""When WhatsApp logs OpenAlgo's linked device out, the trader is told unasked.

Before this, the logout reached only the server log, the /whatsapp page, the
send API and Flow's WhatsApp node, so an unattended server stopped sending
WhatsApp alerts without a word. Now the trader is told once per logout, until
the device is paired again: an item in the agent Inbox, and an alert on every
other alert channel that is switched on. The alert is not a group on the
/alerts page, as nobody would choose not to hear that their alerts stopped,
and WhatsApp itself is never asked to carry it.
"""

from __future__ import annotations

import types
from collections.abc import Iterator
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from agent_engines_harness import scratch_agent_db

from database import agent_db
from events.channel_events import WHATSAPP_LOGGED_OUT_TOPIC, WhatsAppLoggedOutEvent
from services import whatsapp_logout_notice as notice
from services.agent import events, inbox
from services.alerts import router, settings
from services.alerts.categories import ALERTS_STOPPED, CATEGORY_BY_TOPIC, CATEGORY_IDS
from services.alerts.channels.base import AlertChannel
from services.alerts.formatting import (
    WHATSAPP_LOGGED_OUT,
    WHATSAPP_LOGGED_OUT_TITLE,
    build_message,
)
from services.alerts.registry import get_channel
from subscribers import alert_subscriber

TRADER = "trader"
PAGE_URL = "https://algo.example.com/whatsapp"


def _event(username: str = TRADER) -> WhatsAppLoggedOutEvent:
    return WhatsAppLoggedOutEvent(username=username, link=PAGE_URL)


def _alert():
    alert = router.alert_for(_event())
    assert alert is not None
    return alert


# ---------------------------------------------------------------------------
# The alert: not a group, every channel that is on, never WhatsApp
# ---------------------------------------------------------------------------


def test_it_is_not_a_group_a_trader_can_untick():
    assert ALERTS_STOPPED not in CATEGORY_IDS
    assert CATEGORY_BY_TOPIC[WHATSAPP_LOGGED_OUT_TOPIC] == ALERTS_STOPPED


@pytest.mark.parametrize(
    ("enabled", "groups", "receives"),
    [
        (True, frozenset(CATEGORY_IDS), True),
        (True, frozenset(), True),
        (False, frozenset(CATEGORY_IDS), False),
    ],
    ids=["every group", "no group", "switched off"],
)
def test_every_channel_that_is_on_receives_it_whatever_its_groups(enabled, groups, receives):
    channel_settings = settings.ChannelSettings(enabled=enabled, categories=groups)

    assert channel_settings.receives(ALERTS_STOPPED) is receives


def test_the_alert_is_for_the_trader_and_carries_the_pairing_page():
    alert = _alert()

    assert (alert.category, alert.api_type, alert.username) == (
        ALERTS_STOPPED,
        WHATSAPP_LOGGED_OUT,
        TRADER,
    )
    assert alert.request_data["link"] == PAGE_URL


class Recording:
    """A channel that writes down the alerts it is handed."""

    def __init__(self, name: str):
        self.name = name
        self.label = name.title()
        self.received: list = []

    def deliver(self, alert) -> None:
        self.received.append(alert)


class Bus:
    def __init__(self) -> None:
        self.published: list = []

    def publish(self, event) -> None:
        self.published.append(event)


@pytest.fixture
def channels(monkeypatch: pytest.MonkeyPatch):
    """Telegram on with no group, WhatsApp on with every group, Slack on, Discord off."""
    bus = Bus()
    found = (Recording("telegram"), Recording("whatsapp"), Recording("slack"), Recording("discord"))
    routed = {
        "telegram": settings.ChannelSettings(enabled=True, categories=frozenset()),
        "whatsapp": settings.ChannelSettings(enabled=True, categories=frozenset(CATEGORY_IDS)),
        "slack": settings.ChannelSettings(enabled=True, categories=frozenset({"orders_placed"})),
        "discord": settings.ChannelSettings(enabled=False, categories=frozenset(CATEGORY_IDS)),
    }
    monkeypatch.setattr(alert_subscriber, "bus", bus)
    monkeypatch.setattr(alert_subscriber, "CHANNELS", found)
    monkeypatch.setattr(router, "settings_for", lambda channel: routed[channel.name])
    return types.SimpleNamespace(bus=bus, found=found, routed=routed)


def test_every_other_channel_that_is_on_is_handed_it_and_whatsapp_never(channels):
    alert_subscriber.raise_alert(_event())
    (alert,) = channels.bus.published
    alert_subscriber.deliver_alert(alert)

    assert {channel.name: len(channel.received) for channel in channels.found} == {
        "telegram": 1,
        "whatsapp": 0,
        "slack": 1,
        "discord": 0,
    }


def test_no_alert_is_raised_when_only_whatsapp_is_on(channels):
    for name in ("telegram", "slack"):
        channels.routed[name] = settings.ChannelSettings(enabled=False, categories=frozenset())

    alert_subscriber.raise_alert(_event())

    assert channels.bus.published == []


def test_the_message_says_what_stopped_and_where_to_pair_again():
    alert = _alert()

    message = build_message(alert.api_type, alert.request_data, alert.response_data)

    assert message.title == WHATSAPP_LOGGED_OUT_TITLE
    assert message.banner is None, "a logout is not an order: no mode banner"
    assert "WhatsApp alerts" in message.lines[0]
    assert message.lines[1] == f"Pair it again: {PAGE_URL}"
    assert message.lines[-1].startswith("Time: ")


@pytest.fixture
def telegram_sent(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    import services.telegram_alert_service as telegram

    sent: list[str] = []
    monkeypatch.setattr(telegram.telegram_alert_service, "is_bot_active", lambda: True)
    monkeypatch.setattr(
        telegram,
        "get_telegram_user_by_username",
        lambda username: (
            {"telegram_id": 7, "notifications_enabled": True} if username == TRADER else None
        ),
    )
    monkeypatch.setattr(
        telegram.alert_executor, "submit", lambda fn, telegram_id, message: sent.append(message)
    )
    return sent


def _telegram() -> AlertChannel:
    channel = get_channel("telegram")
    assert channel is not None
    return channel


def test_telegram_sends_it_to_the_trader_while_the_bot_runs(telegram_sent):
    _telegram().deliver(_alert())

    (message,) = telegram_sent
    assert message.startswith(f"*{WHATSAPP_LOGGED_OUT_TITLE}*\n")
    assert "LIVE MODE" not in message
    assert PAGE_URL in message


def test_telegram_sends_nothing_while_its_bot_is_stopped(telegram_sent, monkeypatch):
    import services.telegram_alert_service as telegram

    monkeypatch.setattr(telegram.telegram_alert_service, "is_bot_active", lambda: False)

    _telegram().deliver(_alert())

    assert telegram_sent == []


# ---------------------------------------------------------------------------
# The Inbox item: one per logout, settled by pairing again
# ---------------------------------------------------------------------------


@pytest.fixture
def agent_store(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[list[str]]:
    _session, cleanup = scratch_agent_db(monkeypatch, tmp_path)
    changed: list[str] = []
    monkeypatch.setattr(events, "publish", lambda name, _payload=None: changed.append(name))
    yield changed
    cleanup()


@pytest.fixture
def pings(monkeypatch: pytest.MonkeyPatch, agent_store: list[str]) -> list[Any]:
    published: list[Any] = []
    monkeypatch.setattr(inbox, "bus", types.SimpleNamespace(publish=published.append))
    return published


def _open_items(user: str = TRADER) -> list[dict]:
    listing = agent_db.inbox_of(user)
    assert listing is not None
    return listing.rows


def _opened_an_hour_ago(item_id: int) -> None:
    agent_db.db_session.query(agent_db.AgInbox).filter(agent_db.AgInbox.id == item_id).update(
        {agent_db.AgInbox.created_at: agent_db.utcnow() - timedelta(hours=1)}
    )
    agent_db.db_session.commit()


def _settled(item_id: int) -> tuple[str, str | None]:
    item = agent_db.get_inbox_item(TRADER, item_id)
    assert item is not None
    return item["state"], item["outcome"]


def test_a_stopped_channel_opens_one_item_until_it_is_back(agent_store, pings):
    assert inbox.channel_stopped(
        TRADER, "whatsapp", "WhatsApp logged OpenAlgo out", "Pair.", "/whatsapp"
    )
    assert not inbox.channel_stopped(TRADER, "whatsapp", "Again", "Again.", "/whatsapp")

    (item,) = _open_items()
    assert (item["kind"], item["origin"], item["link"], item["subject"]) == (
        "channel",
        "channel",
        "/whatsapp",
        "WhatsApp logged OpenAlgo out",
    )
    assert item["card"] == {"fix": "/whatsapp", "channel": "whatsapp"}
    assert item["bot_id"] is None and item["conversation_id"] is None
    assert pings == [], "the alert channels hear of it from the alert, not as a needs-you ping"
    assert events.INBOX in agent_store, "the Inbox page is not told"

    inbox.channel_back("whatsapp", "You paired WhatsApp again.")

    assert _open_items() == []
    assert inbox.channel_stopped(TRADER, "whatsapp", "Logged out again", "Pair.", "/whatsapp")
    assert len(_open_items()) == 1


def test_an_item_opened_before_the_channel_was_set_up_again_holds_nothing_back(agent_store, pings):
    """An item a failed settle left open hid every later stop of the channel."""
    assert inbox.channel_stopped(TRADER, "whatsapp", "First", "Pair.", "/whatsapp")
    (first,) = _open_items()
    _opened_an_hour_ago(first["id"])
    set_up_again = agent_db.utcnow()

    assert inbox.channel_stopped(
        TRADER, "whatsapp", "Second", "Pair.", "/whatsapp", since=set_up_again
    )
    assert not inbox.channel_stopped(
        TRADER, "whatsapp", "Third", "Pair.", "/whatsapp", since=set_up_again
    )
    inbox.channel_back("whatsapp", "You paired WhatsApp again.", before=set_up_again)

    (second,) = _open_items()
    assert second["subject"] == "Second"
    assert _settled(first["id"]) == ("settled", "You paired WhatsApp again.")


def test_the_item_can_be_dismissed(agent_store, pings):
    inbox.channel_stopped(TRADER, "whatsapp", "WhatsApp logged OpenAlgo out", "Pair.", "/whatsapp")
    (item,) = _open_items()

    inbox.dismiss(TRADER, item["id"])

    assert _open_items() == []


def test_an_inbox_that_cannot_store_it_says_so(monkeypatch, agent_store):
    def broken(*_args, **_kwargs):
        raise RuntimeError("database is locked")

    monkeypatch.setattr(agent_db, "open_inbox_item", broken)

    assert inbox.channel_stopped(TRADER, "whatsapp", "Subject", "Text", "/whatsapp") is None


# ---------------------------------------------------------------------------
# Telling the trader: once per logout, reset by pairing again
# ---------------------------------------------------------------------------


@pytest.fixture
def told(monkeypatch: pytest.MonkeyPatch, agent_store, pings) -> list[Any]:
    published: list[Any] = []
    monkeypatch.setattr(notice, "bus", types.SimpleNamespace(publish=published.append))
    monkeypatch.setenv("HOST_SERVER", "https://algo.example.com/")
    monkeypatch.setattr(notice, "_admin_username", lambda: "admin")
    return published


def test_a_logout_tells_the_owner_once_until_the_device_is_paired_again(told):
    assert notice.tell_trader(TRADER, None) is True
    assert notice.tell_trader(TRADER, None) is False, "the same logout told twice"

    (event,) = told
    assert isinstance(event, WhatsAppLoggedOutEvent)
    assert (event.username, event.link) == (TRADER, PAGE_URL)
    (item,) = _open_items()
    assert item["link"] == "/whatsapp"

    notice.paired_again()

    assert _open_items() == []
    assert notice.tell_trader(TRADER, None) is True
    assert len(told) == 2


def test_a_logout_after_a_settle_that_failed_is_told_and_closes_the_earlier_item(told, monkeypatch):
    """A re-pairing whose settle failed left the item open, and it hid the next logout."""
    assert notice.tell_trader(TRADER, None) is True
    (first,) = _open_items()
    with monkeypatch.context() as failing:
        failing.setattr(agent_db, "settle_inbox_items", lambda *_args, **_kwargs: [])
        notice.paired_again()
    _opened_an_hour_ago(first["id"])
    paired_at = agent_db.utcnow()

    assert notice.tell_trader(TRADER, paired_at) is True
    assert notice.tell_trader(TRADER, paired_at) is False, "the same logout told twice"

    assert len(told) == 2
    (second,) = _open_items()
    assert second["id"] != first["id"]
    assert _settled(first["id"]) == ("settled", notice.PAIRED_AGAIN)


def test_unlinking_closes_the_item(told):
    assert notice.tell_trader(TRADER, None) is True
    (item,) = _open_items()

    notice.unlinked()

    assert _open_items() == []
    assert _settled(item["id"]) == ("settled", notice.UNLINKED)


def test_a_pairing_with_no_owner_tells_the_admin(told):
    assert notice.tell_trader(None, None) is True

    assert told[0].username == "admin"
    assert len(_open_items("admin")) == 1


def test_with_no_account_to_tell_nothing_is_sent(told, monkeypatch):
    monkeypatch.setattr(notice, "_admin_username", lambda: None)

    assert notice.tell_trader(None, None) is False
    assert told == []


def test_an_inbox_that_cannot_store_it_still_sends_the_alert(told, monkeypatch):
    monkeypatch.setattr(inbox, "channel_stopped", lambda *_args, **_kwargs: None)

    assert notice.tell_trader(TRADER, None) is True
    assert notice.tell_trader(TRADER, None) is True, "better told twice than not at all"
    assert len(told) == 2


def test_telling_the_trader_never_raises(told, monkeypatch):
    def broken(*_args, **_kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(inbox, "channel_stopped", broken)

    assert notice.tell_trader(TRADER, None) is False
