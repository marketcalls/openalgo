"""WhatsApp: the trader talks to their bots in their chat with themselves."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import datetime
from typing import Any

import pytest
import test_agent_bots as bot_tests
import test_agent_chat_apps as chat_tests
from test_agent_check_backs import wait_until

from blueprints import agent as agent_routes
from database import agent_db
from database.agent_db import ChannelAccount
from services import whatsapp_bot_service as wbs
from services.agent import bots, channels, chat_bridge, events, whatsapp_chat

USER = bot_tests.USER
OTHER = bot_tests.OTHER
store = bot_tests.store
routes = bot_tests.routes
call = bot_tests.call
published = chat_tests.published
bridge = chat_tests.bridge

ME = "919876543210@s.whatsapp.net"
ME_ON_A_DEVICE = "919876543210:12@s.whatsapp.net"
FRIEND = "919800000001@s.whatsapp.net"
GROUP = "120363000000000001@g.us"
PAIRED_AT = datetime(2026, 12, 8, 9, 0)


@pytest.fixture(autouse=True)
def linked(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(whatsapp_chat, "_pairing", lambda: (USER, PAIRED_AT))


class TestTheSelfChat:
    def test_the_owners_chat_with_themselves_from_any_of_their_devices(self) -> None:
        assert wbs.is_self_chat(ME, ME_ON_A_DEVICE, False)
        assert wbs.is_self_chat(ME, ME, False)

    def test_a_chat_with_someone_else_is_not_it(self) -> None:
        assert not wbs.is_self_chat(FRIEND, ME_ON_A_DEVICE, False)

    def test_a_group_is_not_it(self) -> None:
        assert not wbs.is_self_chat(GROUP, ME, True)
        assert not wbs.is_self_chat(GROUP, ME, False)

    def test_a_message_with_no_sender_of_its_own_is_never_it(self) -> None:
        assert not wbs.is_self_chat(ME, "", False)
        assert not wbs.is_self_chat("", ME, False)

    def test_hidden_numbers_match_only_each_other(self) -> None:
        assert wbs.is_self_chat("1234567@lid", "1234567:3@lid", False)
        assert not wbs.is_self_chat("1234567@lid", ME, False)


class TestSentTexts:
    def test_a_sent_text_is_recognised_once(self) -> None:
        sent = wbs.SentTexts()
        sent.add("NIFTY is up.")

        assert sent.came_back("  NIFTY is up.  ")
        assert not sent.came_back("NIFTY is up.")

    def test_a_text_sent_ten_minutes_ago_is_forgotten(self) -> None:
        now = [0.0]
        sent = wbs.SentTexts(clock=lambda: now[0])
        sent.add("NIFTY is up.")

        now[0] = wbs.SentTexts.SECONDS + 1

        assert not sent.came_back("NIFTY is up.")

    def test_blank_texts_are_not_kept(self) -> None:
        sent = wbs.SentTexts()
        sent.add(None)
        sent.add("   ")

        assert not sent.came_back("")


class Inbound:
    """A WhatsApp bot service whose agent hand-off and command pool are recorded."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, owner: str | None = USER) -> None:
        self.service = wbs.WhatsAppBotService()
        self.agent: list[tuple[str, str]] = []
        self.commands: list[tuple[str, str]] = []
        monkeypatch.setattr(wbs, "get_bot_config", lambda: {"owner_username": owner, "own_jid": ME})
        monkeypatch.setattr(
            whatsapp_chat, "on_self_chat", lambda who, text: self.agent.append((who, text))
        )
        monkeypatch.setattr(
            self.service,
            "_submit_command",
            lambda chat, _sender, text: self.commands.append((chat, text)),
        )

    def message(
        self,
        text: str,
        chat: str = ME,
        author: str = ME_ON_A_DEVICE,
        from_me: bool = True,
        group: bool = False,
    ) -> None:
        self.service._handle_inbound(
            None, ("message", from_me, author or chat, chat, text, author, group)
        )


class TestTheInbound:
    def test_words_in_the_self_chat_go_to_the_owners_bot(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        inbound = Inbound(monkeypatch)

        inbound.message("  How is NIFTY?  ")

        assert inbound.agent == [(USER, "How is NIFTY?")]
        assert inbound.commands == []

    def test_the_agents_commands_go_to_it_and_the_rest_stay_with_the_bot(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        inbound = Inbound(monkeypatch)

        inbound.message("/bots")
        inbound.message("/positions")

        assert inbound.agent == [(USER, "/bots")]
        assert inbound.commands == [(ME, "/positions")]

    def test_words_in_any_other_chat_never_reach_the_agent(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        inbound = Inbound(monkeypatch)

        inbound.message("See you at five", chat=FRIEND)
        inbound.message("Lunch?", chat=GROUP, group=True)
        inbound.message("Hi", author=FRIEND, from_me=False)
        inbound.message("Hello", author="")

        assert inbound.agent == []
        assert inbound.commands == []

    def test_a_copy_of_what_the_device_sent_is_not_read_as_the_owners(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        inbound = Inbound(monkeypatch)
        inbound.service._sent.add("NIFTY is up.")

        inbound.message("NIFTY is up.")
        inbound.message("NIFTY is up.")

        assert inbound.agent == [(USER, "NIFTY is up.")]

    def test_a_copy_of_what_the_device_sent_never_runs_as_a_command(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        inbound = Inbound(monkeypatch)
        inbound.service._sent.add("/closeall is what you asked about.")
        inbound.service._sent.add("/positions")

        inbound.message("/closeall is what you asked about.")
        inbound.message("/positions", chat=FRIEND)

        assert inbound.agent == []
        assert inbound.commands == []

    def test_with_no_owner_recorded_the_words_reach_nobody(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        inbound = Inbound(monkeypatch, owner=None)

        inbound.message("How is NIFTY?")
        inbound.message("/new")

        assert inbound.agent == []
        assert inbound.commands == []

    def test_what_the_device_sends_is_remembered(self, monkeypatch: pytest.MonkeyPatch) -> None:
        inbound = Inbound(monkeypatch)

        class Client:
            def send(self, *_args: Any, **_kwargs: Any) -> str:
                return "sent-id"

        monkeypatch.setattr(inbound.service, "_wa", Client())

        report = inbound.service._send_on_bot_thread(None, "Approved. Your bot goes on.")

        assert report["sent"] == [inbound.service._SELF_MARKER]
        assert inbound.service._sent.came_back("Approved. Your bot goes on.")


@pytest.fixture
def offers() -> Iterator[None]:
    whatsapp_chat._reset_for_tests()
    yield
    whatsapp_chat._reset_for_tests()


@pytest.fixture
def inline(monkeypatch: pytest.MonkeyPatch, bridge: Any) -> None:
    """Run the bridge's work at once, for what never follows a turn."""
    monkeypatch.setattr(chat_bridge, "spawn_background", lambda work, _name: work())


def turned_on(trading: bool = False) -> None:
    channels.turn_on(USER, ChannelAccount(whatsapp_chat.KIND, USER, whatsapp_chat.SELF_CHAT, "+91"))
    if trading:
        channels.set_trading(USER, whatsapp_chat.KIND, True)


def link() -> dict[str, Any]:
    found = agent_db.channel_link(whatsapp_chat.KIND, USER, whatsapp_chat.SELF_CHAT)
    assert found is not None
    return found


def messenger(sent: list[str], *, refused: int = 0) -> whatsapp_chat.WhatsAppMessenger:
    """A messenger whose first ``refused`` sends do not arrive."""

    def send(text: str) -> bool:
        sent.append(text)
        return len(sent) > refused

    return whatsapp_chat.WhatsAppMessenger(USER, send=send)


class TestTalkingFromWhatsApp:
    def test_words_start_a_turn_and_the_answer_comes_back(self, bridge: Any, offers: None) -> None:
        turned_on()
        sent: list[str] = []

        whatsapp_chat.on_self_chat(USER, "How is NIFTY?", messenger(sent))

        wait_until(lambda: sent == ["NIFTY is up."])
        ((user, conversation_id, words, trading),) = bridge.started
        assert (user, words, trading) == (USER, "How is NIFTY?", False)
        assert link()["conversation_id"] == conversation_id

    def test_a_pairing_that_trades_asks_for_trading(self, bridge: Any, offers: None) -> None:
        turned_on(trading=True)
        sent: list[str] = []

        whatsapp_chat.on_self_chat(USER, "Buy SBIN", messenger(sent))

        wait_until(lambda: bool(sent))
        assert bridge.started[0][3] is True

    def test_with_whatsapp_off_a_note_to_self_is_left_alone(
        self, inline: None, bridge: Any, offers: None
    ) -> None:
        sent: list[str] = []

        whatsapp_chat.on_self_chat(USER, "Buy milk", messenger(sent))

        assert bridge.started == []
        assert sent == []

    def test_long_answers_are_cut_into_whatsapp_sized_messages(self) -> None:
        sent: list[str] = []

        messenger(sent).say("z" * 8000)

        assert [len(piece) for piece in sent] == [3500, 3500, 1000]

    @pytest.mark.parametrize(
        "relinked",
        [(OTHER, PAIRED_AT), (USER, datetime(2026, 12, 8, 9, 5)), (None, None)],
        ids=["by-someone-else", "by-the-same-trader", "unlinked"],
    )
    def test_a_turn_says_nothing_more_once_whatsapp_is_linked_again(
        self,
        relinked: tuple[str | None, datetime | None],
        offers: None,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        sent: list[str] = []
        talking = messenger(sent)
        talking.say("NIFTY is up.")

        monkeypatch.setattr(whatsapp_chat, "_pairing", lambda: relinked)
        talking.say("Your positions are flat.")
        talking.ask("Buy 10 SBIN.", "token", True)

        assert sent == ["NIFTY is up."]
        assert whatsapp_chat._take_offer(USER) == whatsapp_chat._Offer("token", can_approve=False)


class TestApprovingFromWhatsApp:
    def test_a_call_is_offered_and_approve_answers_it(
        self, bridge: Any, offers: None, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        turned_on()
        answered: list[tuple[Any, ...]] = []
        monkeypatch.setattr(
            chat_bridge.engine_approvals,
            "answer",
            lambda run_id, request_id, *, user_id, allow, note=None: answered.append(
                (run_id, request_id, user_id, allow)
            ),
        )
        sent: list[str] = []
        chat_tests.kept(chat_tests.ENGINE_ORDER)
        chat_bridge.offer(chat_tests.ENGINE_ORDER, chat_bridge.Turn(USER, 7, True), messenger(sent))

        whatsapp_chat.on_self_chat(USER, "Approve.", messenger(sent))

        wait_until(lambda: chat_bridge.APPROVED in sent)
        assert sent[0].endswith(whatsapp_chat.REPLY_EITHER)
        assert "Buy 10 SBIN on NSE at market (MIS). (paper)" in sent[0]
        assert answered == [("engine-run", "req-1", USER, True)]

    def test_a_call_that_cannot_be_approved_can_still_be_denied(
        self, bridge: Any, offers: None, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        turned_on()
        answered: list[bool] = []
        monkeypatch.setattr(
            chat_bridge.engine_approvals,
            "answer",
            lambda *_args, user_id, allow, note=None: answered.append(allow),
        )
        sent: list[str] = []
        lacking = {**chat_tests.ENGINE_ORDER, "missing": ["the broker login"]}
        chat_tests.kept(lacking)
        chat_bridge.offer(lacking, chat_bridge.Turn(USER, 7, True), messenger(sent))

        whatsapp_chat.on_self_chat(USER, "approve", messenger(sent))
        whatsapp_chat.on_self_chat(USER, "deny", messenger(sent))

        wait_until(lambda: chat_bridge.DENIED in sent)
        assert sent[0].endswith(whatsapp_chat.REPLY_DENY)
        assert sent[1] == whatsapp_chat.CANNOT_APPROVE
        assert answered == [False]

    def test_a_long_call_whose_part_did_not_arrive_can_only_be_denied(
        self, bridge: Any, offers: None, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        turned_on()
        answered: list[bool] = []
        monkeypatch.setattr(
            chat_bridge.engine_approvals,
            "answer",
            lambda *_args, user_id, allow, note=None: answered.append(allow),
        )
        sent: list[str] = []
        long_order = {**chat_tests.ENGINE_ORDER, "summary": "Buy SBIN. " + "z" * 5000}
        chat_tests.kept(long_order)
        chat_bridge.offer(long_order, chat_bridge.Turn(USER, 7, True), messenger(sent, refused=1))

        assert sent[-1] == whatsapp_chat.PART_LOST
        whatsapp_chat.on_self_chat(USER, "approve", messenger(sent))
        whatsapp_chat.on_self_chat(USER, "deny", messenger(sent))

        wait_until(lambda: chat_bridge.DENIED in sent)
        assert whatsapp_chat.CANNOT_APPROVE in sent
        assert answered == [False]

    def test_a_call_whose_message_did_not_arrive_can_only_be_denied(
        self, bridge: Any, offers: None, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        turned_on()
        answered: list[bool] = []
        monkeypatch.setattr(
            chat_bridge.engine_approvals,
            "answer",
            lambda *_args, user_id, allow, note=None: answered.append(allow),
        )
        sent: list[str] = []
        chat_tests.kept(chat_tests.ENGINE_ORDER)
        chat_bridge.offer(
            chat_tests.ENGINE_ORDER, chat_bridge.Turn(USER, 7, True), messenger(sent, refused=1)
        )

        whatsapp_chat.on_self_chat(USER, "approve", messenger(sent))
        whatsapp_chat.on_self_chat(USER, "deny", messenger(sent))

        wait_until(lambda: chat_bridge.DENIED in sent)
        assert whatsapp_chat.CANNOT_APPROVE in sent
        assert answered == [False]

    def test_an_older_offers_message_never_makes_a_newer_one_approvable(self, offers: None) -> None:
        def send(_text: str) -> bool:
            whatsapp_chat._hold_offer(USER, whatsapp_chat._Offer("newer", can_approve=False))
            return True

        whatsapp_chat.WhatsAppMessenger(USER, send=send).ask("Buy SBIN.", "older", True)

        assert whatsapp_chat._take_offer(USER) == whatsapp_chat._Offer("newer", can_approve=False)

    def test_approve_with_nothing_offered_is_words_for_the_bot(
        self, bridge: Any, offers: None
    ) -> None:
        turned_on()
        sent: list[str] = []

        whatsapp_chat.on_self_chat(USER, "approve", messenger(sent))

        wait_until(lambda: bool(sent))
        assert bridge.started[0][2] == "approve"

    def test_a_paused_run_is_resumed_and_followed(self, bridge: Any, offers: None) -> None:
        turned_on()
        sent: list[str] = []
        chat_bridge.offer(
            chat_tests.PAUSED_ORDER, chat_bridge.Turn(USER, 7, False), messenger(sent)
        )

        whatsapp_chat.on_self_chat(USER, "deny", messenger(sent))

        wait_until(lambda: "NIFTY is up." in sent)
        ((_user, _chat, resume, _trading),) = bridge.resumed
        assert resume.approved is False
        assert chat_bridge.DENIED in sent


class TestCommandsFromWhatsApp:
    def test_bots_lists_them_numbered_and_bot_n_switches(
        self, inline: None, bridge: Any, offers: None
    ) -> None:
        desk = bot_tests.new_bot()
        turned_on()
        sent: list[str] = []

        whatsapp_chat.on_self_chat(USER, "/bots", messenger(sent))
        whatsapp_chat.on_self_chat(USER, "/bot 2", messenger(sent))

        assert sent[0].startswith(f"1. {bots.builtin_name()}\n2. Options desk\n\n")
        assert sent[1] == whatsapp_chat.SWITCHED.format(bot="Options desk")
        assert link()["bot_id"] == desk["id"]

    @pytest.mark.parametrize(
        ("typed", "said"),
        [
            ("/bot 9", whatsapp_chat.NO_SUCH_BOT.format(number=9)),
            ("/bot", whatsapp_chat.HOW_TO_PICK),
            ("/bot desk", whatsapp_chat.HOW_TO_PICK),
            ("/stop", whatsapp_chat.NOTHING_RUNS),
        ],
    )
    def test_a_command_that_does_nothing_says_why(
        self, inline: None, bridge: Any, offers: None, typed: str, said: str
    ) -> None:
        turned_on()
        sent: list[str] = []

        whatsapp_chat.on_self_chat(USER, typed, messenger(sent))

        assert sent == [said]

    def test_new_starts_a_new_chat_with_the_same_bot(
        self, inline: None, bridge: Any, offers: None
    ) -> None:
        turned_on()
        agent_db.point_channel(USER, whatsapp_chat.KIND, None, 41)
        sent: list[str] = []

        whatsapp_chat.on_self_chat(USER, "/NEW", messenger(sent))

        assert sent == [whatsapp_chat.NEW_CHAT.format(bot=bots.builtin_name())]
        assert link()["conversation_id"] is None

    def test_with_whatsapp_off_a_command_says_how_to_turn_it_on(
        self, inline: None, bridge: Any, offers: None
    ) -> None:
        sent: list[str] = []

        whatsapp_chat.on_self_chat(USER, "/new", messenger(sent))

        assert sent == [whatsapp_chat.NOT_ON]


@pytest.fixture
def whatsapp_device(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    config: dict[str, Any] = {
        "is_paired": True,
        "is_active": True,
        "owner_username": USER,
        "own_phone": "919876543210",
    }
    monkeypatch.setattr(agent_routes, "_whatsapp_config", lambda: dict(config))
    return config


class TestRoutes:
    def test_the_trader_who_linked_whatsapp_turns_it_on(
        self, routes: Any, published: list[str], whatsapp_device: dict[str, Any]
    ) -> None:
        status, body = call(routes, "post", "/channels/whatsapp")
        listed = call(routes, "get", "/channels")[1]["data"]

        assert status == 200
        assert body["data"]["label"] == "+919876543210"
        assert link()["user_id"] == USER
        assert listed["whatsapp"] == {"linked": True, "yours": True, "running": True}
        assert [row["kind"] for row in listed["channels"]] == ["whatsapp"]
        assert published == [events.CHANNELS]

    @pytest.mark.parametrize(
        ("config", "words"),
        [
            ({"is_paired": False}, "Link WhatsApp on the WhatsApp page first."),
            ({"owner_username": OTHER}, "WhatsApp is linked to OpenAlgo by another user."),
        ],
    )
    def test_nobody_else_can_turn_it_on(
        self,
        routes: Any,
        published: list[str],
        whatsapp_device: dict[str, Any],
        config: dict[str, Any],
        words: str,
    ) -> None:
        whatsapp_device.update(config)

        status, body = call(routes, "post", "/channels/whatsapp")

        assert (status, body["kind"]) == (409, "config")
        assert body["message"] == words
        assert agent_db.channels_of(USER) == []

    def test_whatsapp_trades_and_turns_off_like_any_app(
        self, routes: Any, published: list[str], whatsapp_device: dict[str, Any]
    ) -> None:
        call(routes, "post", "/channels/whatsapp")

        assert call(routes, "patch", "/channels/whatsapp", {"trading": True})[0] == 200
        assert link()["trading"] is True
        assert call(routes, "delete", "/channels/whatsapp")[0] == 200
        assert agent_db.channels_of(USER) == []

    def test_only_whatsapp_turns_on_without_a_code(
        self, routes: Any, published: list[str], whatsapp_device: dict[str, Any]
    ) -> None:
        assert call(routes, "post", "/channels/telegram")[0] == 404
        assert call(routes, "post", "/channels/fax")[0] == 404
