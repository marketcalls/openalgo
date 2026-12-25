"""Chat apps: pairing a Telegram account with a one-time code, and unpairing it."""

from __future__ import annotations

import asyncio
import itertools
import json
import threading
import time
import types
from collections.abc import Iterable, Iterator
from datetime import timedelta
from typing import Any

import httpx
import pytest
import test_agent_bots as bot_tests
import test_agent_routines as routine_tests
from agent_engines_harness import agent_app
from test_agent_check_backs import wait_until

from blueprints import agent as agent_routes
from database import agent_db
from database.agent_db import ChannelAccount
from services.agent import (
    bots,
    channel_approvals,
    channels,
    chat_bridge,
    chat_markdown,
    events,
    inbox,
    live_turns,
    report_delivery,
    telegram_chat,
)
from services.agent import stream as agent_stream
from services.agent.unattended import ChannelResume, FollowedTurn, TurnStart
from services.telegram_alert_service import telegram_alert_service

USER = bot_tests.USER
OTHER = bot_tests.OTHER
store = bot_tests.store
routes = bot_tests.routes
call = bot_tests.call

ACCOUNT = ChannelAccount("telegram", "5550001", "5550001", "@trader")


@pytest.fixture
def published(monkeypatch: pytest.MonkeyPatch, store: None) -> Iterator[list[str]]:
    channels._reset_for_tests()
    names: list[str] = []
    monkeypatch.setattr(events, "publish", lambda name, _payload=None: names.append(name))
    yield names
    channels._reset_for_tests()


def owner(kind: str, external_id: str, chat_id: str) -> str | None:
    return (agent_db.channel_link(kind, external_id, chat_id) or {}).get("user_id")


def link_of(external_id: str) -> dict[str, Any]:
    found = agent_db.channel_link("telegram", external_id, external_id)
    assert found is not None
    return found


def account(external_id: str = "5550001", chat_id: str | None = None) -> ChannelAccount:
    return ChannelAccount("telegram", external_id, chat_id or external_id, "@trader")


class TestCodes:
    def test_a_code_is_twelve_plain_symbols_in_groups_of_four(self, published: list[str]) -> None:
        code = channels.new_code(USER, "telegram")

        groups = code.text.split("-")
        assert [len(group) for group in groups] == [4, 4, 4]
        assert set("".join(groups)) <= set(channels.ALPHABET)
        assert not set("01ILO") & set(channels.ALPHABET)
        assert code.expires_at - agent_db.utcnow() <= channels.LIFE

    def test_a_code_pairs_the_account_that_sends_it_once(self, published: list[str]) -> None:
        code = channels.new_code(USER, "telegram")

        first = channels.pair(account(), code.text)
        again = channels.pair(account("5550002"), code.text)

        assert first == channels.Pairing(USER)
        assert again == channels.Pairing(None, channels.WRONG)
        assert owner("telegram", "5550001", "5550001") == USER
        assert published == [events.CHANNELS]

    def test_spaces_dashes_and_case_do_not_matter(self, published: list[str]) -> None:
        code = channels.new_code(USER, "telegram")

        typed = " ".join(code.text.replace("-", "").lower())

        assert channels.pair(account(), typed).user_id == USER

    def test_an_expired_code_pairs_nobody(self, published: list[str]) -> None:
        code = channels.new_code(USER, "telegram")
        later = agent_db.utcnow() + channels.LIFE + timedelta(seconds=1)

        assert channels.pair(account(), code.text, now=later).refusal == channels.WRONG
        assert agent_db.channels_of(USER) == []

    def test_a_new_code_replaces_the_traders_earlier_one(self, published: list[str]) -> None:
        old = channels.new_code(USER, "telegram")
        new = channels.new_code(USER, "telegram")

        assert channels.pair(account(), old.text).refusal == channels.WRONG
        assert channels.pair(account(), new.text).user_id == USER

    def test_five_wrong_codes_lock_the_account_for_five_minutes(self, published: list[str]) -> None:
        now = agent_db.utcnow()
        code = channels.new_code(USER, "telegram", now=now)
        answers = [channels.pair(account(), "WRONG-CODE-HERE", now=now).refusal for _ in range(5)]

        locked = channels.pair(account(), code.text, now=now + timedelta(minutes=4))
        other = channels.pair(account("5550002"), code.text, now=now + timedelta(minutes=4))

        assert answers == [channels.WRONG] * 4 + [channels.LOCKED]
        assert locked.refusal == channels.LOCKED
        assert other.user_id == USER

    def test_the_lock_lifts_after_five_minutes(self, published: list[str]) -> None:
        now = agent_db.utcnow()
        for _ in range(5):
            channels.pair(account(), "nope", now=now)
        later = now + channels.LOCKED_FOR + timedelta(seconds=1)
        code = channels.new_code(USER, "telegram", now=later)

        assert channels.pair(account(), code.text, now=later).user_id == USER

    def test_wrong_codes_spread_out_never_lock(self, published: list[str]) -> None:
        now = agent_db.utcnow()
        for step in range(8):
            moment = now + step * (channels.TRY_WINDOW / 4)
            assert channels.pair(account(), "nope", now=moment).refusal == channels.WRONG


class TestPairings:
    def test_pairing_again_replaces_either_sides_earlier_pairing(
        self, published: list[str]
    ) -> None:
        channels.pair(account("1"), channels.new_code(USER, "telegram").text)
        channels.pair(account("2"), channels.new_code(USER, "telegram").text)
        channels.pair(account("2"), channels.new_code(OTHER, "telegram").text)

        assert agent_db.channels_of(USER) == []
        assert owner("telegram", "1", "1") is None
        assert owner("telegram", "2", "2") == OTHER

    def test_messages_count_only_from_the_chat_it_paired_in(self, published: list[str]) -> None:
        channels.pair(account("7", chat_id="7"), channels.new_code(USER, "telegram").text)

        assert owner("telegram", "7", "7") == USER
        assert owner("telegram", "7", "-100200") is None

    def test_a_pairing_starts_with_trading_off(self, published: list[str]) -> None:
        channels.pair(account(), channels.new_code(USER, "telegram").text)

        (paired,) = agent_db.channels_of(USER) or []
        assert paired["kind"] == "telegram"
        assert paired["label"] == "@trader"
        assert paired["trading"] is False

    def test_unpairing_from_the_app_or_the_page(self, published: list[str]) -> None:
        channels.pair(account(), channels.new_code(USER, "telegram").text)

        assert channels.unpair_account("telegram", "5550001") == USER
        assert channels.unpair_account("telegram", "5550001") is None
        channels.pair(account(), channels.new_code(USER, "telegram").text)
        assert channels.unpair(USER, "telegram") is True
        assert channels.unpair(USER, "telegram") is False
        assert published.count(events.CHANNELS) == 4

    def test_deleting_its_chat_or_its_bot_keeps_the_pairing(self, published: list[str]) -> None:
        bot = bot_tests.new_bot()
        chat = bot_tests.conversation(bot_id=bot["id"])
        channels.pair(account(), channels.new_code(USER, "telegram").text)
        row = agent_db.db_session.query(agent_db.AgChannel).one()
        row.bot_id, row.conversation_id = bot["id"], chat
        agent_db.db_session.commit()

        assert agent_db.delete_conversation(chat, USER)[0]
        (after_chat,) = agent_db.channels_of(USER) or []
        assert (after_chat["bot_id"], after_chat["conversation_id"]) == (bot["id"], None)
        assert agent_db.delete_bot(bot["id"], USER)[0]
        (after_bot,) = agent_db.channels_of(USER) or []
        assert (after_bot["bot_id"], after_bot["conversation_id"]) == (None, None)


class TestTelegramReplies:
    def test_pairing_answers_with_the_trader(self, published: list[str]) -> None:
        code = channels.new_code(USER, "telegram")

        reply = telegram_chat.pair_reply("9", "9", "private", "@trader", code.text)

        assert reply == telegram_chat.PAIRED.format(user=USER)

    def test_a_group_never_pairs(self, published: list[str]) -> None:
        code = channels.new_code(USER, "telegram")

        reply = telegram_chat.pair_reply("9", "-100200", "group", "@trader", code.text)

        assert reply == telegram_chat.PRIVATE_ONLY
        assert agent_db.channels_of(USER) == []

    def test_no_code_says_how(self, published: list[str]) -> None:
        assert telegram_chat.pair_reply("9", "9", "private", "@trader", "  ") == telegram_chat.HOW

    def test_a_wrong_code_says_so(self, published: list[str]) -> None:
        reply = telegram_chat.pair_reply("9", "9", "private", "@trader", "ABCD")

        assert reply == channels.WRONG

    def test_unpairing_answers(self, published: list[str]) -> None:
        telegram_chat.pair_reply(
            "9", "9", "private", "@t", channels.new_code(USER, "telegram").text
        )

        assert telegram_chat.unpair_reply("9") == telegram_chat.UNPAIRED
        assert telegram_chat.unpair_reply("9") == telegram_chat.NOT_PAIRED

    def test_a_store_that_fails_is_a_reply_not_an_error(
        self, published: list[str], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def broken(*_args: Any) -> Any:
            raise RuntimeError("down")

        monkeypatch.setattr(channels, "pair", broken)
        monkeypatch.setattr(channels, "unpair_account", broken)

        assert telegram_chat.pair_reply("9", "9", "private", "@t", "X") == channels.NOT_STORED
        assert telegram_chat.unpair_reply("9") == telegram_chat.NOT_UNPAIRED

    def test_an_account_is_named_by_its_handle_else_its_name(self) -> None:
        assert telegram_chat.label_of("trader", "A Trader", 9) == "@trader"
        assert telegram_chat.label_of(None, "A Trader", 9) == "A Trader"
        assert telegram_chat.label_of(None, None, 9) == "9"


class TestTheBotCommands:
    def service(self, monkeypatch: Any) -> Any:
        from services import telegram_bot_service as module

        monkeypatch.setattr(module, "log_command", lambda *_args: None)
        return module.TelegramBotService.__new__(module.TelegramBotService)

    def update(self, chat_type: str, sent: list[Any], text: str = "") -> Any:
        async def reply_text(said: str, **kwargs: Any) -> None:
            markup = kwargs.get("reply_markup")
            sent.append(said if markup is None else (said, markup))

        return types.SimpleNamespace(
            effective_user=types.SimpleNamespace(id=9, username="trader", full_name="T"),
            effective_chat=types.SimpleNamespace(id=9, type=chat_type),
            message=types.SimpleNamespace(reply_text=reply_text, text=text),
        )

    def run(self, command: str, chat_type: str, args: list[str], monkeypatch: Any) -> list[Any]:
        sent: list[Any] = []
        handler = getattr(self.service(monkeypatch), f"cmd_{command}")
        asyncio.run(handler(self.update(chat_type, sent), types.SimpleNamespace(args=args)))
        return sent

    def test_pair_and_unpair_from_telegram(
        self, published: list[str], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        code = channels.new_code(USER, "telegram")

        paired = self.run("pair", "private", code.text.split("-"), monkeypatch)
        unpaired = self.run("unpair", "private", [], monkeypatch)

        assert paired == [telegram_chat.PAIRED.format(user=USER)]
        assert unpaired == [telegram_chat.UNPAIRED]

    def test_pair_in_a_group_is_refused(
        self, published: list[str], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        code = channels.new_code(USER, "telegram")

        assert self.run("pair", "supergroup", [code.text], monkeypatch) == [
            telegram_chat.PRIVATE_ONLY
        ]

    def test_new_stop_and_bots_answer_a_paired_account(
        self, published: list[str], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        channels.pair(account("9"), channels.new_code(USER, "telegram").text)

        assert self.run("new", "private", [], monkeypatch) == [
            telegram_chat.NEW_CHAT.format(bot=bots.builtin_name())
        ]
        assert self.run("stop", "private", [], monkeypatch) == [telegram_chat.NOTHING_RUNS]
        ((text, markup),) = self.run("bots", "private", [], monkeypatch)
        assert text == telegram_chat.PICK_BOT
        assert [row[0].callback_data for row in markup.inline_keyboard] == ["agent:bot:builtin"]

    def test_a_bot_button_switches_and_says_so(
        self, published: list[str], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        desk = bot_tests.new_bot()
        channels.pair(account("9"), channels.new_code(USER, "telegram").text)
        edited: list[str] = []

        async def answer() -> None:
            return None

        async def edit_message_text(text: str) -> None:
            edited.append(text)

        query = types.SimpleNamespace(
            data=f"agent:bot:{desk['id']}",
            from_user=types.SimpleNamespace(id=9),
            message=types.SimpleNamespace(chat=types.SimpleNamespace(id=9), text="Which bot?"),
            answer=answer,
            edit_message_text=edit_message_text,
        )
        service = self.service(monkeypatch)

        asyncio.run(service.agent_button(types.SimpleNamespace(callback_query=query), None))

        assert edited == [telegram_chat.SWITCHED.format(bot="Options desk")]
        assert link_of("9")["bot_id"] == desk["id"]

    def test_a_plain_message_goes_to_the_bridge(
        self, published: list[str], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        taken: list[tuple[ChannelAccount, str]] = []
        monkeypatch.setattr(
            chat_bridge, "take", lambda found, words, _sender: taken.append((found, words))
        )
        service = self.service(monkeypatch)

        asyncio.run(service.on_agent_message(self.update("private", [], "Is NIFTY up?"), None))

        assert taken == [(ChannelAccount("telegram", "9", "9", "@trader"), "Is NIFTY up?")]


@pytest.fixture
def telegram_bot(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    state: dict[str, Any] = {"running": True, "bot_username": "openalgo_test_bot"}
    monkeypatch.setattr(agent_routes, "_telegram_bot", lambda: dict(state))
    return state


class TestTheTradingSwitch:
    def test_the_page_lets_a_pairing_trade(self, routes: Any, published: list[str]) -> None:
        channels.pair(account(), channels.new_code(USER, "telegram").text)

        status, _body = call(routes, "patch", "/channels/telegram", {"trading": True})

        assert status == 200
        assert link()["trading"] is True
        assert published[-1] == events.CHANNELS

    def test_it_takes_only_true_or_false(self, routes: Any, published: list[str]) -> None:
        channels.pair(account(), channels.new_code(USER, "telegram").text)

        status, _body = call(routes, "patch", "/channels/telegram", {"trading": "yes"})

        assert status == 400
        assert link()["trading"] is False

    def test_no_pairing_no_switch(self, routes: Any, published: list[str]) -> None:
        assert call(routes, "patch", "/channels/telegram", {"trading": True})[0] == 404
        assert call(routes, "patch", "/channels/slack", {"trading": True})[0] == 404


class TestRoutes:
    def test_the_page_makes_a_code_and_lists_the_pairing(
        self, routes: Any, published: list[str], telegram_bot: dict[str, Any]
    ) -> None:
        status, made = call(routes, "post", "/channels/telegram/code")
        assert status == 200
        assert made["data"]["bot_username"] == "openalgo_test_bot"
        assert made["data"]["expires_at"].endswith("+00:00")

        channels.pair(account(), made["data"]["code"])
        status, listed = call(routes, "get", "/channels")

        assert status == 200
        assert [row["label"] for row in listed["data"]["channels"]] == ["@trader"]
        assert listed["data"]["telegram"] == telegram_bot

    def test_no_code_while_the_telegram_bot_is_stopped(
        self, routes: Any, published: list[str], telegram_bot: dict[str, Any]
    ) -> None:
        telegram_bot["running"] = False

        status, body = call(routes, "post", "/channels/telegram/code")

        assert status == 409
        assert body["kind"] == "config"

    def test_unpairing_from_the_page(
        self, routes: Any, published: list[str], telegram_bot: dict[str, Any]
    ) -> None:
        channels.pair(account(), channels.new_code(USER, "telegram").text)

        removed = call(routes, "delete", "/channels/telegram")
        again = call(routes, "delete", "/channels/telegram")

        assert removed[0] == 200
        assert again[0] == 404
        assert agent_db.channels_of(USER) == []

    def test_an_unknown_app_is_not_found(
        self, routes: Any, published: list[str], telegram_bot: dict[str, Any]
    ) -> None:
        assert call(routes, "post", "/channels/fax/code")[0] == 404
        assert call(routes, "delete", "/channels/fax")[0] == 404

    def test_a_trader_sees_only_their_own_pairing(
        self, routes: Any, published: list[str], telegram_bot: dict[str, Any]
    ) -> None:
        channels.pair(account(), channels.new_code(OTHER, "telegram").text)

        status, listed = call(routes, "get", "/channels")

        assert status == 200
        assert listed["data"]["channels"] == []
        assert call(routes, "delete", "/channels/telegram")[0] == 404


# ---------------------------------------------------------------------------
# Talking to a bot from Telegram
# ---------------------------------------------------------------------------


def data(frame: dict[str, Any]) -> str:
    return f"data: {json.dumps(frame)}\n\n"


TOKENS = [data({"type": "token", "delta": "NIFTY is "}), data({"type": "token", "delta": "up."})]
DONE = data({"type": "done", "reason": "stop"})


class Messages:
    def __init__(self) -> None:
        self.said: list[str] = []
        self.asked: list[tuple[str, str, bool]] = []
        self.log: list[str] = []
        self.typing = 0

    def say(self, text: str) -> None:
        self.said.append(text)
        self.log.append(f"say: {text}")

    def working(self) -> None:
        self.typing += 1

    def ask(self, text: str, token: str, can_approve: bool, can_save: bool = False) -> None:
        self.asked.append((text, token, can_approve))
        self.log.append("ask")


class Frames:
    """A turn's frames that remembers being closed, as a follower must be."""

    def __init__(self, chunks: Iterable[str]) -> None:
        self._chunks = itertools.chain([": keep-alive\n\n"], chunks)
        self.closed = False

    def __iter__(self) -> Frames:
        return self

    def __next__(self) -> str:
        return next(self._chunks)

    def close(self) -> None:
        self.closed = True


@pytest.fixture
def bridge(
    monkeypatch: pytest.MonkeyPatch, published: list[str]
) -> Iterator[types.SimpleNamespace]:
    started: list[tuple[str, int, str, bool]] = []
    resumed: list[tuple[str, int, ChannelResume, bool]] = []
    state = types.SimpleNamespace(
        chunks=[*TOKENS, DONE], refusal=None, started=started, resumed=resumed, frames=None
    )

    def followed() -> FollowedTurn:
        if state.refusal is not None:
            return FollowedTurn(state.refusal, None)
        state.frames = Frames(state.chunks)
        return FollowedTurn(TurnStart(started=True), state.frames)

    def start(user_id: str, conversation_id: int, message: str, trading: bool) -> FollowedTurn:
        started.append((user_id, conversation_id, message, trading))
        return followed()

    def resume(
        user_id: str, conversation_id: int, answer: ChannelResume, trading: bool
    ) -> FollowedTurn:
        resumed.append((user_id, conversation_id, answer, trading))
        return followed()

    channel_approvals._reset_for_tests()
    monkeypatch.setattr(
        chat_bridge, "_connection", chat_bridge._Connection(agent_app(), start, resume)
    )
    monkeypatch.setattr(chat_bridge, "WORKING_EVERY_SECONDS", 0.01)
    monkeypatch.setattr(
        chat_bridge, "spawn_background", lambda work, _name: threading.Thread(target=work).start()
    )
    yield state
    channel_approvals._reset_for_tests()


def paired(bot_id: int | None = None) -> None:
    channels.pair(account(), channels.new_code(USER, "telegram").text)
    if bot_id is not None:
        agent_db.point_channel(USER, "telegram", bot_id, None)


def link() -> dict[str, Any]:
    return link_of("5550001")


class TestTheBridge:
    def test_a_message_opens_a_chat_with_the_pairings_bot_and_answers(self, bridge: Any) -> None:
        bot = bot_tests.new_bot()
        paired(bot["id"])
        app = Messages()

        chat_bridge.answer(account(), "  How is   NIFTY doing today?  ", app)

        ((user, chat, words, trading),) = bridge.started
        assert (user, words, trading) == (USER, "  How is   NIFTY doing today?  ", False)
        row = agent_db.get_conversation(chat, USER)
        assert row is not None
        opened = agent_db.conversation_to_dict(row)
        assert (opened["bot_id"], opened["title"]) == (bot["id"], "How is NIFTY doing today?")
        assert link()["conversation_id"] == chat
        assert app.said == ["NIFTY is up."]
        assert bridge.frames.closed

    def test_the_next_message_goes_to_the_same_chat(self, bridge: Any) -> None:
        paired()

        chat_bridge.answer(account(), "first", Messages())
        chat_bridge.answer(account(), "second", Messages())

        first, second = bridge.started
        assert first[1] == second[1]

    def test_a_deleted_chat_is_followed_by_a_new_one(self, bridge: Any) -> None:
        paired()
        chat_bridge.answer(account(), "first", Messages())
        assert agent_db.delete_conversation(bridge.started[0][1], USER)[0]

        chat_bridge.answer(account(), "second", Messages())

        row = agent_db.get_conversation(bridge.started[1][1], USER)
        assert row is not None
        opened = agent_db.conversation_to_dict(row)
        assert opened["title"] == "second"
        assert link()["conversation_id"] == opened["id"]

    def test_a_chat_of_another_bot_is_not_written_to(self, bridge: Any) -> None:
        desk = bot_tests.new_bot()
        paired()
        theirs = bot_tests.conversation(bot_id=desk["id"])
        agent_db.point_channel(USER, "telegram", None, theirs)

        chat_bridge.answer(account(), "hello", Messages())

        assert bridge.started[0][1] != theirs

    def test_an_account_not_paired_is_ignored(self, bridge: Any) -> None:
        app = Messages()

        chat_bridge.answer(account("666"), "hello", app)

        assert (bridge.started, app.said) == ([], [])

    def test_a_pairing_from_another_chat_is_ignored(self, bridge: Any) -> None:
        paired()
        app = Messages()

        chat_bridge.answer(account(chat_id="-100200"), "hello", app)

        assert (bridge.started, app.said) == ([], [])

    def test_a_chat_still_answering_is_not_sent_another(
        self, bridge: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        paired()
        monkeypatch.setattr(live_turns, "busy", lambda *_args: True)
        app = Messages()

        chat_bridge.answer(account(), "again", app)

        assert (bridge.started, app.said) == ([], [chat_bridge.BUSY])

    def test_a_message_sent_while_the_chat_answers_waits_for_its_turn(
        self, bridge: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        paired()
        monkeypatch.setattr(live_turns, "busy", lambda *_args: True)
        queued: list[tuple[str, str, dict]] = []

        def keep(user_id: str, _conversation_id: int, words: str, channel: Any) -> bool:
            queued.append((user_id, words, dict(channel)))
            return True

        monkeypatch.setattr(chat_bridge._connection, "queue", keep)
        app = Messages()

        chat_bridge.answer(account(), "And my positions?", app)

        assert (bridge.started, app.said) == ([], [chat_bridge.QUEUED])
        assert [(user, words, channel["kind"]) for user, words, channel in queued] == [
            (USER, "And my positions?", "telegram")
        ]

    def test_a_turn_that_cannot_start_says_why(self, bridge: Any) -> None:
        paired()
        bridge.refusal = TurnStart(reason="Options desk is archived.")
        app = Messages()

        chat_bridge.answer(account(), "hello", app)

        assert app.said == ["Options desk is archived."]

    def test_every_stream_slot_taken_reads_as_busy(self, bridge: Any) -> None:
        paired()
        bridge.refusal = TurnStart(busy=True)
        app = Messages()

        chat_bridge.answer(account(), "hello", app)

        assert app.said == [chat_bridge.BUSY]

    def test_questions_come_with_their_options_numbered(self, bridge: Any) -> None:
        paired()
        bridge.chunks = [
            data({"type": "token", "delta": "Before I size it:"}),
            data(
                {
                    "type": "question",
                    "id": "q1",
                    "questions": [
                        {
                            "question": "Which expiry?",
                            "options": [{"label": "Weekly"}, {"label": "Monthly"}],
                        }
                    ],
                }
            ),
            DONE,
        ]
        app = Messages()

        chat_bridge.answer(account(), "Sell a strangle", app)

        assert app.said == ["Before I size it:\n\nWhich expiry?\n1. Weekly\n2. Monthly"]

    def test_an_engine_request_is_offered_with_buttons_at_once(self, bridge: Any) -> None:
        paired()
        bridge.chunks = [data(ENGINE_ORDER), *TOKENS, DONE]
        app = Messages()

        chat_bridge.answer(account(), "Buy the dip", app)

        ((text, token, can_approve),) = app.asked
        assert text == chat_bridge.ASKS.format(what="Buy 10 SBIN on NSE at market (MIS). (paper)")
        assert can_approve
        assert token
        assert app.said == ["NIFTY is up."]

    def test_a_paused_api_turn_offers_its_calls_and_says_nothing_more(self, bridge: Any) -> None:
        paired()
        bridge.chunks = [data(PAUSED_ORDER), data({"type": "done", "reason": "paused"})]
        app = Messages()

        chat_bridge.answer(account(), "Sell the gap", app)

        ((text, _token, can_approve),) = app.asked
        assert text == chat_bridge.ASKS.format(what="Sell 5 RELIANCE on NSE at limit 2900.")
        assert can_approve
        assert app.said == []

    def test_words_before_a_pause_come_before_its_buttons(self, bridge: Any) -> None:
        paired()
        bridge.chunks = [data({"type": "token", "delta": "Placing it now."}), data(PAUSED_ORDER)]
        app = Messages()

        chat_bridge.answer(account(), "Sell the gap", app)

        assert app.log == ["say: Placing it now.", "ask"]

    def test_a_call_missing_an_argument_can_only_be_denied(self, bridge: Any) -> None:
        paired()
        bridge.chunks = [data({**ENGINE_ORDER, "missing": ["quantity"]}), DONE]
        app = Messages()

        chat_bridge.answer(account(), "Buy the dip", app)

        ((text, _token, can_approve),) = app.asked
        assert "It lacks quantity" in text
        assert not can_approve

    def test_a_connector_call_shows_what_would_be_sent(self, bridge: Any) -> None:
        paired()
        connector = {
            "tool_call_id": "c1",
            "tool_name": "request_mcp_action",
            "args": {"server": "desk", "tool": "post", "arguments": {"text": "hi"}},
            "missing": [],
        }
        bridge.chunks = [data({**PAUSED_ORDER, "requirements": [connector]})]
        app = Messages()

        chat_bridge.answer(account(), "Tell the desk", app)

        ((text, _token, _can),) = app.asked
        assert '"arguments": {"text": "hi"}' in text

    @pytest.mark.parametrize("engine", [False, True])
    def test_a_connector_call_too_long_to_show_whole_is_approved_only_in_openalgo(
        self, bridge: Any, engine: bool
    ) -> None:
        paired()
        args = {"server": "desk", "tool": "post", "arguments": {"text": "x" * 2000}}
        frame = (
            {**ENGINE_ORDER, "kind": "connector", "tool": "post", "server": "desk", "args": args}
            if engine
            else {
                **PAUSED_ORDER,
                "requirements": [
                    {
                        "tool_call_id": "c1",
                        "tool_name": "request_mcp_action",
                        "args": args,
                        "missing": [],
                    }
                ],
            }
        )
        bridge.chunks = [data(frame)]
        app = Messages()

        chat_bridge.answer(account(), "Tell the desk", app)

        ((text, _token, can_approve),) = app.asked
        assert not can_approve
        assert "too long to show here in full" in text and "x" * 1400 in text

    def test_messages_sent_at_once_share_the_chat_the_first_opens(
        self, bridge: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        paired()
        opened_holding: list[bool] = []
        create = agent_db.create_conversation

        def opening(*args: Any, **kwargs: Any) -> Any:
            opened_holding.append(chat_bridge._pointing.locked())
            return create(*args, **kwargs)

        monkeypatch.setattr(agent_db, "create_conversation", opening)
        senders = [
            threading.Thread(target=chat_bridge.answer, args=(account(), words, Messages()))
            for words in ("first", "second", "third")
        ]
        for sender in senders:
            sender.start()
        for sender in senders:
            sender.join(timeout=30)

        assert opened_holding == [True]
        assert len({chat for _user, chat, _words, _trading in bridge.started}) == 1

    def test_a_message_sent_while_a_turn_is_starting_is_told_the_bot_is_busy(
        self, bridge: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        paired()
        starting = threading.Event()
        release = threading.Event()
        begin = chat_bridge._connection.start
        assert begin is not None

        def slow(*args: Any) -> FollowedTurn:
            starting.set()
            release.wait(timeout=30)
            return begin(*args)

        monkeypatch.setattr(chat_bridge._connection, "start", slow)
        sender = threading.Thread(target=chat_bridge.answer, args=(account(), "first", Messages()))
        sender.start()
        assert starting.wait(timeout=30)
        second = Messages()

        chat_bridge.answer(account(), "second", second)
        release.set()
        sender.join(timeout=30)

        assert second.said == [chat_bridge.BUSY]
        assert [words for _user, _chat, words, _trading in bridge.started] == ["first"]

    def test_an_error_is_told(self, bridge: Any) -> None:
        paired()
        bridge.chunks = [data({"type": "error", "message": "The model is unavailable."}), DONE]
        app = Messages()

        chat_bridge.answer(account(), "hello", app)

        assert app.said == ["The model is unavailable."]

    def test_the_trader_sees_the_bot_working(self, bridge: Any) -> None:
        paired()

        def slow() -> Iterator[str]:
            yield TOKENS[0]
            time.sleep(0.1)
            yield DONE

        bridge.chunks = slow()
        app = Messages()

        chat_bridge.answer(account(), "hello", app)

        assert app.typing >= 1

    def test_the_pairings_trading_switch_reaches_the_turn(self, bridge: Any) -> None:
        paired()
        assert channels.set_trading(USER, "telegram", True) is True

        chat_bridge.answer(account(), "hello", Messages())

        assert bridge.started[0][3] is True

    def test_not_connected_yet_says_so(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(chat_bridge, "_connection", chat_bridge._Connection())
        app = Messages()

        chat_bridge.answer(account(), "hello", app)

        assert app.said == [chat_bridge.NOT_CONNECTED]


ENGINE_ORDER: dict[str, Any] = {
    "type": "engine_request",
    "run_id": "engine-run",
    "request_id": "req-1",
    "kind": "order",
    "tool": "place_order",
    "server": None,
    "args": {},
    "summary": "Buy 10 SBIN on NSE at market (MIS).",
    "missing": [],
    "expires_at": 0,
    "paper": True,
}

NEW_CODE_ORDERS = (
    "It places no orders. Only you can turn that on, on the Automations page, after "
    "reading it; new code turns it off until you confirm again."
)
ENGINE_CODE: dict[str, Any] = {
    **ENGINE_ORDER,
    "request_id": "req-code",
    "kind": "confirmation",
    "tool": "routine_code",
    "args": {
        "code": "print('the close')\n",
        "routine": 0,
        "name": "Close report",
        "task": "",
        "kind": "code",
        "when": "weekdays at 15:35",
        "event": "",
        "time_limit": 60,
        "orders": NEW_CODE_ORDERS,
    },
    "summary": "Save a new code routine: Close report.",
    "paper": False,
}

ENGINE_RESUME: dict[str, Any] = {
    **ENGINE_ORDER,
    "request_id": "req-resume",
    "kind": "confirmation",
    "tool": "routine_resume",
    "args": {
        "routine": 3,
        "name": "Desk",
        "kind": "code",
        "when": "Weekdays at 09:20 IST",
        "orders": "Its code places orders without asking you: Places orders is on.",
        "ai_runs_per_day": 0,
    },
    "summary": "Resume routine #3: Desk.",
    "paper": False,
}

ENGINE_DELETE: dict[str, Any] = {
    **ENGINE_ORDER,
    "request_id": "req-delete",
    "kind": "confirmation",
    "tool": "routine_delete",
    "args": {
        "routine": 5,
        "name": "NHPC quote",
        "bot": "mossbot",
        "kind": "ai",
        "when": "Weekdays at 09:20 IST",
        "task": "Quote NHPC",
    },
    "summary": "Delete routine #5: NHPC quote.",
    "paper": False,
}

ENGINE_AI_RESUME: dict[str, Any] = {
    **ENGINE_RESUME,
    "request_id": "req-ai-resume",
    "args": {
        "routine": 4,
        "name": "Open",
        "kind": "ai",
        "when": "Weekdays at 09:20 IST",
        "task": "Buy SBIN at the open",
        "orders": "It trades on its own: its orders go out without asking you.",
        "ai_runs_per_day": 30,
    },
    "summary": "Resume routine #4: Open.",
}

PAUSED_ORDER: dict[str, Any] = {
    "type": "confirm",
    "run_id": "api-run",
    "session_id": "session-1",
    "requirements": [
        {
            "id": "req-a",
            "tool_call_id": "call-a",
            "tool_name": "place_order",
            "args": {
                "symbol": "RELIANCE",
                "exchange": "NSE",
                "action": "SELL",
                "quantity": 5,
                "price_type": "LIMIT",
                "price": 2900,
            },
            "missing": [],
            "kind": "confirmation",
        }
    ],
}


def kept(frame: dict[str, Any]) -> None:
    """Open the Inbox item of an engine request, as the bridge does when it parks the call."""
    if frame.get("type") != "engine_request":
        return
    opened = agent_db.open_inbox_item(
        USER,
        None,
        None,
        agent_db.NewInboxItem(
            kind="approval",
            origin="chat",
            subject="Asked from the app",
            text=str(frame.get("summary") or ""),
            card={"source": "engine", "missing": list(frame.get("missing") or [])},
            run_id=str(frame["run_id"]),
            request_id=str(frame["request_id"]),
        ),
    )
    assert opened is not None


def offered(frame: dict[str, Any]) -> str:
    """Offer ``frame`` from the paired trader's chat 7: the token its buttons carry."""
    kept(frame)
    app = Messages()
    chat_bridge.offer(frame, chat_bridge.Turn(USER, 7, True), app)
    ((_text, token, _can),) = app.asked
    return token


class TestReportQuestions:
    def asked(
        self, monkeypatch: pytest.MonkeyPatch, run_id: int = 7, sent: list[str] | None = None
    ) -> tuple[int, int]:
        """A routine's report that asks, written into the main chat and sent to Telegram;
        what Telegram was sent goes into ``sent``."""
        main = agent_db.special_chat(USER, None, "main", "Main")
        assert main is not None
        item_id = inbox.report_question(
            main,
            {
                "id": run_id,
                "user_id": USER,
                "routine": {"name": "Gap scan", "options": {"send_to": ["telegram"]}},
                "report_text": "A gap up.\n\nQuestion: Buy SBIN?",
            },
            "Buy SBIN?",
        )
        assert item_id is not None
        said = [] if sent is None else sent

        def send_one(_name: str, _user_id: str, text: str, _place: str | None) -> str:
            said.append(text)
            return report_delivery.DELIVERED

        monkeypatch.setattr(report_delivery, "send_one", send_one)
        report_delivery._queue(
            "telegram",
            report_delivery.Outgoing(
                run_id, 1, USER, "Gap scan", "Question: Buy SBIN?", "Buy SBIN?"
            ),
        )
        assert report_delivery.drain(10)
        return main, item_id

    def test_the_next_message_answers_it_in_the_chat_the_report_is_in(
        self, bridge: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        paired()
        main, item_id = self.asked(monkeypatch)
        app = Messages()

        chat_bridge.answer(account(), "Yes, buy 1", app)

        ((user, chat, words, trading),) = bridge.started
        assert (user, chat, words, trading) == (USER, main, "Yes, buy 1", False)
        assert app.said == ["NIFTY is up."]
        settled = agent_db.get_inbox_item(USER, item_id)
        assert settled is not None and settled["state"] != agent_db.INBOX_OPEN
        chat_bridge.answer(account(), "And NIFTY?", Messages())
        assert bridge.started[1][1] != main

    def test_a_question_answered_elsewhere_first_leaves_the_message_in_its_own_chat(
        self, bridge: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        paired()
        main, item_id = self.asked(monkeypatch)
        item = inbox.check(USER, item_id)
        assert inbox.claim_question(item)

        chat_bridge.answer(account(), "Hello", Messages())

        ((_user, chat, _words, _trading),) = bridge.started
        assert chat != main

    def test_a_busy_chat_keeps_the_question_for_the_next_message(
        self, bridge: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        paired()
        main, item_id = self.asked(monkeypatch)
        bridge.refusal = TurnStart(busy=True)
        app = Messages()

        chat_bridge.answer(account(), "Yes, buy 1", app)

        assert app.said == [chat_bridge.BUSY]
        assert agent_db.get_inbox_item(USER, item_id)["state"] == agent_db.INBOX_OPEN
        bridge.refusal = None
        chat_bridge.answer(account(), "Yes, buy 1", Messages())
        assert bridge.started[-1][1] == main

    def test_an_answer_sent_while_the_reports_chat_answers_is_never_queued_as_a_message(
        self, bridge: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        paired()
        _main, item_id = self.asked(monkeypatch)
        monkeypatch.setattr(live_turns, "busy", lambda *_args: True)
        queued: list[str] = []

        def keep(_user_id: str, _conversation_id: int, words: str, _channel: Any) -> bool:
            queued.append(words)
            return True

        monkeypatch.setattr(chat_bridge._connection, "queue", keep)
        app = Messages()

        chat_bridge.answer(account(), "Yes, buy 1", app)

        assert (queued, app.said) == ([], [chat_bridge.BUSY])
        assert agent_db.get_inbox_item(USER, item_id)["state"] == agent_db.INBOX_OPEN

    def test_a_reply_before_the_report_reaches_its_busy_chat_says_so_and_answers_later(
        self, bridge: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        paired()
        coming_for(monkeypatch, None)
        monkeypatch.setattr(report_delivery, "send_one", lambda *_args: report_delivery.DELIVERED)
        report_delivery._queue(
            "telegram",
            report_delivery.Outgoing(7, 1, USER, "Gap scan", "Question: Buy SBIN?", "Buy SBIN?"),
        )
        assert report_delivery.drain(10)
        app = Messages()

        chat_bridge.answer(account(), "Yes, buy 1", app)

        assert bridge.started == []
        assert app.said == [chat_bridge.QUESTION_NOT_OPEN]
        main = agent_db.special_chat(USER, None, "main", "Main")
        item_id = inbox.report_question(
            main,
            {
                "id": 7,
                "user_id": USER,
                "routine": {"name": "Gap scan", "options": {"send_to": ["telegram"]}},
                "report_text": "A gap up.\n\nQuestion: Buy SBIN?",
            },
            "Buy SBIN?",
        )
        chat_bridge.answer(account(), "Yes, buy 1", Messages())
        ((_user, chat, words, _trading),) = bridge.started
        assert (chat, words) == (main, "Yes, buy 1")
        settled = agent_db.get_inbox_item(USER, item_id)
        assert settled is not None and settled["state"] != agent_db.INBOX_OPEN

    def test_a_pairing_with_another_bot_never_answers_this_bot_s_question(
        self, bridge: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        other = bot_tests.new_bot()
        paired(other["id"])
        main, item_id = self.asked(monkeypatch)

        chat_bridge.answer(account(), "Yes, buy 1", Messages())

        ((_user, chat, _words, _trading),) = bridge.started
        assert chat != main
        assert agent_db.get_inbox_item(USER, item_id)["state"] == agent_db.INBOX_OPEN

    def test_a_pairing_with_another_bot_writes_to_its_own_chat_before_the_question_opens(
        self, bridge: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        other = bot_tests.new_bot()
        paired(other["id"])
        request_id = f"{inbox.REPORT_REQUEST}{held_question_run()}"
        channel_approvals.hold_question("telegram", USER, request_id)
        app = Messages()

        chat_bridge.answer(account(), "Yes, buy 1", app)

        assert chat_bridge.QUESTION_NOT_OPEN not in app.said
        ((_user, _chat, words, _trading),) = bridge.started
        assert words == "Yes, buy 1"
        held = channel_approvals.take_question("telegram", USER)
        assert held is not None and held.request_id == request_id

    def test_waiting_for_the_question_to_open_never_lengthens_its_life(
        self, bridge: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        paired()
        clock = [0.0]
        monkeypatch.setattr(
            channel_approvals, "time", types.SimpleNamespace(monotonic=lambda: clock[0])
        )
        request_id = f"{inbox.REPORT_REQUEST}{held_question_run()}"
        channel_approvals.hold_question("telegram", USER, request_id)
        clock[0] = channel_approvals.QUESTION_LIFE_SECONDS - 60
        early = Messages()
        chat_bridge.answer(account(), "Yes, buy 1", early)
        assert early.said == [chat_bridge.QUESTION_NOT_OPEN]

        clock[0] = channel_approvals.QUESTION_LIFE_SECONDS + 60
        late = Messages()
        chat_bridge.answer(account(), "Yes, buy 1", late)

        assert chat_bridge.QUESTION_NOT_OPEN not in late.said
        ((_user, _chat, words, _trading),) = bridge.started
        assert words == "Yes, buy 1"

    def test_a_question_given_back_never_replaces_a_newer_one(self) -> None:
        channel_approvals._reset_for_tests()
        channel_approvals.hold_question("telegram", USER, "run-7", now=0.0)
        older = channel_approvals.take_question("telegram", USER, now=1.0)
        assert older is not None
        channel_approvals.hold_question("telegram", USER, "run-8", now=2.0)

        channel_approvals.give_back_question("telegram", USER, older)

        newest = channel_approvals.take_question("telegram", USER, now=3.0)
        assert newest is not None and newest.request_id == "run-8"


def held_question_run(bot_id: int | None = None) -> int:
    """A run of a routine of ``bot_id`` whose report asks and still waits for its chat."""
    routine_id = routine_tests.made(bot_id=bot_id)
    run_id = agent_db.claim_routine_run(routine_id, USER, routine_tests.NOW, "started")
    assert run_id is not None
    assert agent_db.record_run_report(run_id, "held", text="A gap.", question="Buy SBIN?")
    return run_id


def coming_for(monkeypatch: pytest.MonkeyPatch, bot_id: int | None, run_id: int = 7) -> None:
    """Run ``run_id``'s report question on its way to the chat of ``bot_id``, its item not open."""
    monkeypatch.setattr(
        agent_db,
        "coming_question",
        lambda run, _user: agent_db.ComingQuestion(bot_id) if run == run_id else None,
    )


class TestDeciding:
    def test_approve_on_an_engine_request_answers_it(
        self, bridge: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        paired()
        answered: list[tuple[Any, ...]] = []
        monkeypatch.setattr(
            chat_bridge.engine_approvals,
            "answer",
            lambda run_id, request_id, *, user_id, allow, note=None: answered.append(
                (run_id, request_id, user_id, allow)
            ),
        )
        token = offered(ENGINE_ORDER)

        said = chat_bridge.decide(link(), token, True, Messages())

        assert said == chat_bridge.APPROVED
        assert answered == [("engine-run", "req-1", USER, True)]
        assert chat_bridge.decide(link(), token, True, Messages()) == chat_bridge.ENDED

    @pytest.mark.parametrize(
        ("refused", "kept"),
        [
            (inbox.Refused("Your answers could not be read. Try again in a moment.", 503), True),
            (inbox.Refused("Only the chat's own page can answer this.", 409), False),
        ],
    )
    def test_a_refusal_says_why_and_a_passing_one_keeps_the_buttons(
        self, bridge: Any, monkeypatch: pytest.MonkeyPatch, refused: Any, kept: bool
    ) -> None:
        paired()

        def answer_engine(*_args: Any, **_kwargs: Any) -> None:
            raise refused

        monkeypatch.setattr(chat_bridge.inbox, "answer_engine", answer_engine)
        token = offered(ENGINE_ORDER)

        said = chat_bridge.decide(link(), token, True, Messages())

        assert said == refused.message
        monkeypatch.setattr(chat_bridge.inbox, "answer_engine", lambda *_a, **_k: None)
        again = chat_bridge.decide(link(), token, True, Messages())
        assert again == (chat_bridge.APPROVED if kept else chat_bridge.ENDED)

    def test_an_engines_code_is_never_approved_from_the_app(
        self, bridge: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        paired()
        answered: list[tuple[Any, ...]] = []
        monkeypatch.setattr(
            chat_bridge.engine_approvals,
            "answer",
            lambda run_id, request_id, *, user_id, allow, note=None: answered.append(
                (request_id, allow)
            ),
        )
        bridge.chunks = [data(ENGINE_CODE), DONE]
        app = Messages()

        chat_bridge.answer(account(), "Write me a close report", app)

        ((text, token, can_approve),) = app.asked
        assert text == chat_bridge.READ_CODE.format(
            what=f"{chat_bridge.SAVES_CODE}: Close report.\n{NEW_CODE_ORDERS}"
        )
        assert not can_approve
        assert chat_bridge.decide(link(), token, True, Messages()) == chat_bridge.ENDED
        assert answered == []

        assert chat_bridge.decide(link(), offered(ENGINE_CODE), False, Messages()) == (
            chat_bridge.DENIED
        )
        assert answered == [("req-code", False)]

    def test_an_engines_resume_is_shown_as_stored_and_can_be_approved(
        self, bridge: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        paired()
        answered: list[tuple[Any, ...]] = []
        monkeypatch.setattr(
            chat_bridge.engine_approvals,
            "answer",
            lambda run_id, request_id, *, user_id, allow, note=None: answered.append(
                (request_id, allow)
            ),
        )
        app = Messages()
        kept(ENGINE_RESUME)

        chat_bridge.offer(ENGINE_RESUME, chat_bridge.Turn(USER, 7, True), app)

        ((text, token, can_approve),) = app.asked
        assert text == chat_bridge.ASKS.format(
            what="Resume routine #3: Desk\nKind: Code\nRuns: Weekdays at 09:20 IST\n"
            "Its code places orders without asking you: Places orders is on."
        )
        assert can_approve
        assert chat_bridge.decide(link(), token, True, Messages()) == chat_bridge.APPROVED
        assert answered == [("req-resume", True)]

    def test_an_engines_delete_shows_the_routine_and_its_bot_and_can_be_approved(
        self, bridge: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        paired()
        answered: list[tuple[Any, ...]] = []
        monkeypatch.setattr(
            chat_bridge.engine_approvals,
            "answer",
            lambda run_id, request_id, *, user_id, allow, note=None: answered.append(
                (request_id, allow)
            ),
        )
        app = Messages()
        kept(ENGINE_DELETE)

        chat_bridge.offer(ENGINE_DELETE, chat_bridge.Turn(USER, 7, True), app)

        ((text, token, can_approve),) = app.asked
        assert text == chat_bridge.ASKS.format(
            what="Delete routine #5: NHPC quote\nBot: mossbot\nKind: AI\n"
            "Runs: Weekdays at 09:20 IST\nTask: Quote NHPC\n" + chat_bridge.DELETE_GOES
        )
        assert can_approve
        assert chat_bridge.decide(link(), token, True, Messages()) == chat_bridge.APPROVED
        assert answered == [("req-delete", True)]

    def test_an_engines_resume_of_a_routine_that_trades_alone_shows_its_ai_run_limit(
        self, bridge: Any
    ) -> None:
        paired()
        app = Messages()

        chat_bridge.offer(ENGINE_AI_RESUME, chat_bridge.Turn(USER, 7, True), app)

        ((text, _token, can_approve),) = app.asked
        assert text == chat_bridge.ASKS.format(
            what="Resume routine #4: Open\nKind: AI\nRuns: Weekdays at 09:20 IST\n"
            "Task: Buy SBIN at the open\n"
            "AI runs: at most 30 a day\n"
            "It trades on its own: its orders go out without asking you."
        )
        assert can_approve

    def test_an_engines_resume_with_a_task_too_long_to_show_is_approved_on_the_page(
        self, bridge: Any
    ) -> None:
        paired()
        long_task = {**ENGINE_AI_RESUME, "args": {**ENGINE_AI_RESUME["args"], "task": "x" * 2000}}
        app = Messages()

        chat_bridge.offer(long_task, chat_bridge.Turn(USER, 7, True), app)

        ((text, _token, can_approve),) = app.asked
        assert "too long to show here in full" in text and "x" * 2000 in text
        assert not can_approve

    def test_an_engines_request_of_a_tool_the_app_cannot_show_is_never_approved_here(
        self, bridge: Any
    ) -> None:
        paired()
        unknown = {
            **ENGINE_CODE,
            "request_id": "req-other",
            "tool": "routine_delete_all",
            "args": {"everything": True},
            "summary": "Run routine_delete_all.",
        }
        app = Messages()

        chat_bridge.offer(unknown, chat_bridge.Turn(USER, 7, True), app)

        ((text, _token, can_approve),) = app.asked
        assert text == chat_bridge.TOO_LONG.format(what="Run routine_delete_all.")
        assert not can_approve

    def test_a_request_answered_elsewhere_says_so(
        self, bridge: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        paired()

        def already(*_args: Any, **_kwargs: Any) -> None:
            raise chat_bridge.engine_approvals.AlreadyAnswered("done")

        monkeypatch.setattr(chat_bridge.engine_approvals, "answer", already)

        assert chat_bridge.decide(link(), offered(ENGINE_ORDER), False, Messages()) == (
            chat_bridge.engine_approvals.ALREADY_ANSWERED
        )

    def test_another_traders_press_takes_nothing(self, bridge: Any) -> None:
        paired()
        token = offered(ENGINE_ORDER)
        theirs = {**link(), "user_id": OTHER}

        assert chat_bridge.decide(theirs, token, True, Messages()) == chat_bridge.ENDED
        assert channel_approvals.take(token, USER) is not None

    def test_approve_without_an_approve_button_is_refused(self, bridge: Any) -> None:
        paired()
        token = offered({**ENGINE_ORDER, "missing": ["quantity"]})

        assert chat_bridge.decide(link(), token, True, Messages()) == chat_bridge.ENDED

    def test_a_paused_api_run_is_resumed_and_followed_to_its_answer(self, bridge: Any) -> None:
        paired()
        token = offered(PAUSED_ORDER)
        app = Messages()

        said = chat_bridge.decide(link(), token, False, app)

        assert said == chat_bridge.DENIED
        ((user, chat, answer, trading),) = bridge.resumed
        assert (user, chat, trading) == (USER, 7, True)
        assert answer == ChannelResume("api-run", "session-1", (("call-a", "place_order"),), False)
        assert wait_until(lambda: app.said == ["NIFTY is up."])

    def test_a_resume_that_cannot_start_says_why(self, bridge: Any) -> None:
        paired()
        bridge.refusal = TurnStart(reason=agent_routes.RUN_BEING_RESUMED)

        said = chat_bridge.decide(link(), offered(PAUSED_ORDER), True, Messages())

        assert said == agent_routes.RUN_BEING_RESUMED


SAVES = [
    (
        "save_python_strategy",
        {"filename": "ema_cross", "description": "", "source": "print(1)\n", "hidden": []},
        "Save the Python strategy ema_cross.",
    ),
    (
        "save_openscript",
        {"filename": "ema.oscript", "replace": True, "source": "plot(close)\n", "hidden": []},
        "Replace the OpenScript study ema.oscript.",
    ),
    (
        "save_flow",
        {"name": "Funds (imported)", "workflow": '{"nodes": []}', "hidden": []},
        "Save the flow: Funds (imported).",
    ),
]


def saving(tool: str, args: dict[str, Any], *, engine: bool) -> dict[str, Any]:
    """A save waiting for the trader, as an engine's request or an API turn's pause."""
    if engine:
        return {
            **ENGINE_CODE,
            "request_id": "req-save",
            "tool": tool,
            "args": args,
            "summary": chat_bridge.engine_approvals.confirmation_summary(tool, args),
        }
    return {
        **PAUSED_ORDER,
        "requirements": [
            {
                "id": "req-save",
                "tool_call_id": "call-save",
                "tool_name": tool,
                "args": args,
                "missing": [],
                "kind": "confirmation",
            }
        ],
    }


class TestSavesAreApprovedOnThePage:
    @pytest.mark.parametrize("engine", [False, True], ids=["api", "engine"])
    @pytest.mark.parametrize(("tool", "args", "summary"), SAVES, ids=[tool for tool, *_ in SAVES])
    def test_a_save_is_never_approved_from_the_app_and_can_be_denied(
        self,
        bridge: Any,
        monkeypatch: pytest.MonkeyPatch,
        engine: bool,
        tool: str,
        args: dict[str, Any],
        summary: str,
    ) -> None:
        paired()
        answered: list[tuple[str, bool]] = []
        monkeypatch.setattr(
            chat_bridge.engine_approvals,
            "answer",
            lambda _run, request_id, *, user_id, allow, note=None: answered.append(
                (request_id, allow)
            ),
        )
        frame = saving(tool, args, engine=engine)
        app = Messages()

        chat_bridge.offer(frame, chat_bridge.Turn(USER, 7, True), app)

        ((text, token, can_approve),) = app.asked
        assert text == chat_bridge.READ_CODE.format(what=summary)
        assert not can_approve
        assert chat_bridge.decide(link(), token, True, Messages()) == chat_bridge.ENDED
        assert answered == [] and bridge.resumed == []

        assert chat_bridge.decide(link(), offered(frame), False, Messages()) == chat_bridge.DENIED
        if engine:
            assert answered == [("req-save", False)]
        else:
            ((_user, _chat, resume, _trading),) = bridge.resumed
            assert resume.approved is False and resume.calls == (("call-save", tool),)

    def test_an_api_turn_s_routine_code_is_approved_on_the_page_only(self, bridge: Any) -> None:
        paired()
        frame = {
            **PAUSED_ORDER,
            "requirements": [
                {
                    "id": "req-code",
                    "tool_call_id": "call-code",
                    "tool_name": "routine_code",
                    "args": ENGINE_CODE["args"],
                    "missing": [],
                }
            ],
        }
        app = Messages()

        chat_bridge.offer(frame, chat_bridge.Turn(USER, 7, True), app)

        ((text, _token, can_approve),) = app.asked
        assert text == chat_bridge.READ_CODE.format(
            what=f"{chat_bridge.SAVES_CODE}: Close report.\n{NEW_CODE_ORDERS}"
        )
        assert not can_approve

    def test_an_api_turn_s_call_the_app_has_no_line_for_is_not_approved_here(
        self, bridge: Any
    ) -> None:
        paired()
        frame = {
            **PAUSED_ORDER,
            "requirements": [
                {
                    "id": "req-other",
                    "tool_call_id": "call-other",
                    "tool_name": "routine_delete_all",
                    "args": {"everything": True},
                    "missing": [],
                }
            ],
        }
        app = Messages()

        chat_bridge.offer(frame, chat_bridge.Turn(USER, 7, True), app)

        ((text, _token, can_approve),) = app.asked
        assert text == chat_bridge.TOO_LONG.format(what="Run routine_delete_all.")
        assert not can_approve

    def test_an_api_turn_s_order_is_still_approved_from_the_app(self, bridge: Any) -> None:
        paired()
        app = Messages()

        chat_bridge.offer(PAUSED_ORDER, chat_bridge.Turn(USER, 7, True), app)

        ((_text, _token, can_approve),) = app.asked
        assert can_approve


class TestHeldCalls:
    def waiting(self, user: str = USER) -> channel_approvals.Waiting:
        return channel_approvals.Waiting(user, 7, "run", "Buy", True, False, request_id="r")

    def test_a_press_takes_its_call_once(self) -> None:
        channel_approvals._reset_for_tests()
        token = channel_approvals.hold(self.waiting())

        assert channel_approvals.take(token, USER) == self.waiting()
        assert channel_approvals.take(token, USER) is None
        assert len(token) == 12

    def test_a_held_call_ends_after_a_day(self) -> None:
        channel_approvals._reset_for_tests()
        token = channel_approvals.hold(self.waiting(), now=0.0)

        assert channel_approvals.take(token, USER, now=channel_approvals.LIFE_SECONDS) is None

    def test_the_oldest_held_calls_make_room(self) -> None:
        channel_approvals._reset_for_tests()
        first = channel_approvals.hold(self.waiting(), now=0.0)
        for _ in range(channel_approvals.LIMIT):
            channel_approvals.hold(self.waiting(), now=1.0)

        assert channel_approvals.take(first, USER, now=2.0) is None
        assert len(channel_approvals._held) == channel_approvals.LIMIT
        channel_approvals._reset_for_tests()


class TestTheResumeClaim:
    def test_a_run_has_one_resume_at_a_time(self) -> None:
        assert agent_stream.claim_resume("run-claim", now=10.0)
        assert not agent_stream.claim_resume("run-claim", now=11.0)
        agent_stream.release_resume("run-claim")
        assert agent_stream.claim_resume("run-claim", now=12.0)
        agent_stream.release_resume("run-claim")

    def test_a_claim_whose_stream_never_ran_is_taken_over(self) -> None:
        assert agent_stream.claim_resume("run-stale", now=0.0)
        assert agent_stream.claim_resume(
            "run-stale", now=agent_stream.RESUME_CLAIM_STALE_SECONDS + 1
        )
        agent_stream.release_resume("run-stale")

    def test_two_claims_at_one_clock_reading_are_one_claim(self) -> None:
        assert agent_stream.claim_resume("run-same", now=5.0)
        assert not agent_stream.claim_resume("run-same", now=5.0)
        agent_stream.release_resume("run-same")

    def test_the_claim_is_given_back_when_the_resumed_stream_ends(self) -> None:
        assert agent_stream.claim_resume("run-ends")

        chunks = agent_stream.resuming("run-ends", iter([DONE]))
        assert not agent_stream.claim_resume("run-ends")
        assert list(chunks) == [DONE]

        assert agent_stream.claim_resume("run-ends")
        agent_stream.release_resume("run-ends")

    def test_the_page_cannot_resume_a_run_a_chat_app_is_resuming(
        self, routes: Any, published: list[str]
    ) -> None:
        chat = bot_tests.conversation()
        assert agent_stream.claim_resume("run-busy")
        try:
            status, body = call(
                routes,
                "post",
                "/chat/confirm",
                {
                    "run_id": "run-busy",
                    "session_id": "s",
                    "conversation_id": chat,
                    "decisions": {"call-a": True},
                },
            )
        finally:
            agent_stream.release_resume("run-busy")

        assert status == 409
        assert body["message"] == agent_routes.RUN_BEING_RESUMED

    def test_a_chat_app_cannot_resume_a_run_the_page_is_resuming(
        self, routes: Any, published: list[str]
    ) -> None:
        chat = bot_tests.conversation()
        resume = ChannelResume("run-page", "s", (("call-a", "place_order"),), True)
        assert agent_stream.claim_resume("run-page")
        try:
            with agent_app().app_context():
                followed = agent_routes.start_channel_resume(USER, chat, resume, False)
        finally:
            agent_stream.release_resume("run-page")

        assert followed.frames is None
        assert followed.start.reason == agent_routes.RUN_BEING_RESUMED


class TestSwitchingAndStopping:
    def test_bots_lists_the_built_in_first_and_leaves_archived_ones_out(
        self, published: list[str]
    ) -> None:
        desk = bot_tests.new_bot()
        archived = bot_tests.new_bot(name="Old desk")
        agent_db.db_session.query(agent_db.AgBot).filter_by(id=archived["id"]).update(
            {"archived": True}
        )
        agent_db.db_session.commit()

        choices = chat_bridge.bot_choices(USER)

        assert [choice.bot_id for choice in choices] == [None, desk["id"]]
        assert choices[0].name == bots.builtin_name()

    def test_switching_bots_starts_a_new_chat_with_it(self, bridge: Any) -> None:
        desk = bot_tests.new_bot()
        paired()
        chat_bridge.answer(account(), "hello", Messages())

        name = chat_bridge.switch_bot(link(), desk["id"])

        assert name == "Options desk"
        assert (link()["bot_id"], link()["conversation_id"]) == (desk["id"], None)

    def test_another_traders_bot_cannot_be_chosen(self, published: list[str]) -> None:
        theirs = bot_tests.new_bot(OTHER)
        paired()

        assert chat_bridge.switch_bot(link(), theirs["id"]) is None
        assert link()["bot_id"] is None

    def test_new_starts_a_new_chat_with_the_same_bot(self, bridge: Any) -> None:
        desk = bot_tests.new_bot()
        paired(desk["id"])
        chat_bridge.answer(account(), "hello", Messages())

        assert chat_bridge.new_chat(link()) == "Options desk"
        assert (link()["bot_id"], link()["conversation_id"]) == (desk["id"], None)

    def test_stop_stops_the_turn_in_the_pairings_chat(
        self, bridge: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        paired()
        chat_bridge.answer(account(), "hello", Messages())
        stopped: list[tuple[int, str]] = []
        monkeypatch.setattr(live_turns, "busy", lambda *_args: True)
        monkeypatch.setattr(live_turns, "stop", lambda *args: stopped.append(args))

        assert chat_bridge.stop_turn(link()) is True
        assert stopped == [(link()["conversation_id"], USER)]

    def test_stop_with_nothing_running(self, published: list[str]) -> None:
        paired()

        assert chat_bridge.stop_turn(link()) is False


def telegram_api(posted: list[tuple[str, dict[str, Any]]]) -> httpx.Client:
    def answer(request: httpx.Request) -> httpx.Response:
        posted.append((str(request.url), json.loads(request.content)))
        return httpx.Response(200, json={"ok": True})

    return httpx.Client(transport=httpx.MockTransport(answer))


class TestTelegramMessages:
    def test_long_answers_are_cut_at_line_breaks(self) -> None:
        text = "\n".join(f"line {n} " + "x" * 90 for n in range(100))

        cut = chat_markdown.pieces(text, telegram_chat.MESSAGE_CHARS)

        assert all(len(piece) <= telegram_chat.MESSAGE_CHARS for piece in cut)
        assert "\n".join(cut) == text
        assert all(piece.startswith("line ") for piece in cut)

    def test_a_line_longer_than_a_message_is_cut_anyway(self) -> None:
        cut = chat_markdown.pieces("y" * 9000, telegram_chat.MESSAGE_CHARS)

        assert [len(piece) for piece in cut] == [4000, 4000, 1000]

    def test_the_messenger_sends_plain_text_and_the_typing_action(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        posted: list[tuple[str, dict[str, Any]]] = []
        monkeypatch.setattr(telegram_chat, "_bot_token", lambda: "123:abc")
        monkeypatch.setattr(telegram_alert_service, "is_bot_active", lambda: True)

        sender = telegram_chat.TelegramMessenger("42", telegram_api(posted))
        sender.say("Hello *there*")
        sender.working()

        assert posted == [
            (
                "https://api.telegram.org/bot123:abc/sendMessage",
                {"chat_id": "42", "text": "Hello there"},
            ),
            (
                "https://api.telegram.org/bot123:abc/sendChatAction",
                {"chat_id": "42", "action": "typing"},
            ),
        ]

    def test_with_no_bot_token_nothing_is_sent(self, monkeypatch: pytest.MonkeyPatch) -> None:
        posted: list[tuple[str, dict[str, Any]]] = []
        monkeypatch.setattr(telegram_chat, "_bot_token", lambda: None)

        telegram_chat.TelegramMessenger("42", telegram_api(posted)).say("hi")

        assert posted == []

    def test_only_a_private_chats_words_reach_the_bridge(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        taken: list[tuple[Any, str]] = []
        monkeypatch.setattr(
            chat_bridge, "take", lambda found, words, _m: taken.append((found, words))
        )
        monkeypatch.setattr(telegram_chat, "_bot_token", lambda: None)

        telegram_chat.on_message("9", "-100200", "group", "@t", "hello")
        telegram_chat.on_message("9", "9", "private", "@t", "   ")
        telegram_chat.on_message("9", "9", "private", "@t", "hello")

        assert taken == [(ChannelAccount("telegram", "9", "9", "@t"), "hello")]

    def test_commands_from_an_account_not_paired(self, published: list[str]) -> None:
        assert telegram_chat.new_chat_reply("9", "9") == telegram_chat.NOT_PAIRED
        assert telegram_chat.stop_reply("9", "9") == telegram_chat.NOT_PAIRED
        assert telegram_chat.bots_reply("9", "9") == telegram_chat.BotButtons(
            telegram_chat.NOT_PAIRED
        )
        assert telegram_chat.switch_reply("9", "9", "agent:bot:builtin") == telegram_chat.NOT_PAIRED

    def test_a_long_offer_is_sent_whole_with_its_buttons_on_the_last_part(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        posted: list[tuple[str, dict[str, Any]]] = []
        monkeypatch.setattr(telegram_chat, "_bot_token", lambda: "123:abc")
        monkeypatch.setattr(telegram_alert_service, "is_bot_active", lambda: True)
        calls = "\n".join(f"Send this to a connector: {n} " + "z" * 1361 for n in range(4))
        offer = chat_bridge.ASKS.format(what=calls)

        telegram_chat.TelegramMessenger("42", telegram_api(posted)).ask(offer, "tok", True)

        texts = [payload["text"] for _url, payload in posted]
        assert len(texts) > 1 and all(len(text) <= telegram_chat.MESSAGE_CHARS for text in texts)
        assert "\n".join(texts) == offer
        assert [("reply_markup" in payload) for _url, payload in posted] == [False] * (
            len(texts) - 1
        ) + [True]

    def test_a_long_offer_whose_part_did_not_arrive_offers_only_deny(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        posted: list[dict[str, Any]] = []

        def busy_first(request: httpx.Request) -> httpx.Response:
            posted.append(json.loads(request.content))
            return httpx.Response(429 if len(posted) == 1 else 200, json={"ok": len(posted) > 1})

        monkeypatch.setattr(telegram_chat, "_bot_token", lambda: "123:abc")
        monkeypatch.setattr(telegram_alert_service, "is_bot_active", lambda: True)
        sender = telegram_chat.TelegramMessenger(
            "42", httpx.Client(transport=httpx.MockTransport(busy_first))
        )

        sender.ask("y" * 9000, "tok", True)

        assert len(posted) == 2
        assert posted[1]["text"] == telegram_chat.PART_LOST
        assert posted[1]["reply_markup"] == {
            "inline_keyboard": [[{"text": "Deny", "callback_data": "agent:no:tok"}]]
        }

    def test_the_messenger_offers_approve_and_deny(self, monkeypatch: pytest.MonkeyPatch) -> None:
        posted: list[tuple[str, dict[str, Any]]] = []
        monkeypatch.setattr(telegram_chat, "_bot_token", lambda: "123:abc")
        monkeypatch.setattr(telegram_alert_service, "is_bot_active", lambda: True)
        sender = telegram_chat.TelegramMessenger("42", telegram_api(posted))

        sender.ask("Buy 10 SBIN?", "tok", True)
        sender.ask("Lacks quantity", "tik", False)

        rows = [payload["reply_markup"]["inline_keyboard"] for _url, payload in posted]
        assert rows == [
            [
                [
                    {"text": "Approve", "callback_data": "agent:ok:tok"},
                    {"text": "Deny", "callback_data": "agent:no:tok"},
                ]
            ],
            [[{"text": "Deny", "callback_data": "agent:no:tik"}]],
        ]

    def test_a_decision_button_keeps_what_was_asked(
        self, published: list[str], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        paired()
        decided: list[tuple[str, bool]] = []

        def decide(_link: dict[str, Any], token: str, approve: bool, _sender: Any) -> str:
            decided.append((token, approve))
            return "Denied."

        monkeypatch.setattr(chat_bridge, "decide", decide)

        shown = telegram_chat.button_reply("5550001", "5550001", "agent:no:tok", "Buy 10 SBIN?")

        assert shown == "Buy 10 SBIN?\n\nDenied."
        assert decided == [("tok", False)]

    def test_bot_buttons_and_switching(self, published: list[str]) -> None:
        desk = bot_tests.new_bot()
        paired()

        listed = telegram_chat.bots_reply("5550001", "5550001")
        switched = telegram_chat.switch_reply("5550001", "5550001", f"agent:bot:{desk['id']}")

        assert listed.buttons == (
            (bots.builtin_name(), "agent:bot:builtin"),
            ("Options desk", f"agent:bot:{desk['id']}"),
        )
        assert switched == telegram_chat.SWITCHED.format(bot="Options desk")
        assert telegram_chat.switch_reply("5550001", "5550001", "agent:bot:x1") == (
            telegram_chat.NO_SUCH_BOT
        )


class TestTheRealTurn:
    def test_a_channel_turn_stores_the_traders_own_words_and_follows_them(
        self, routes: Any, published: list[str], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(
            agent_routes.agent_stream, "stream_run", lambda *_a, **_k: iter([*TOKENS, DONE])
        )
        chat = bot_tests.conversation()
        with agent_app().app_context():
            followed = agent_routes.start_channel_turn(USER, chat, "Is NIFTY up?", False)
            assert followed.start == TurnStart(started=True)
            assert followed.frames is not None
            reading = chat_bridge.read(
                chat_bridge.frames_of(followed.frames),
                Messages(),
                chat_bridge.Turn(USER, chat, False),
            )
            followed.frames.close()  # type: ignore[attr-defined]

        assert reading.answer() == "NIFTY is up."
        assert wait_until(lambda: not live_turns.busy(chat, USER))
        asked, answered = agent_db.list_messages(chat)
        assert (asked["role"], asked["content"], asked.get("origin")) == (
            "user",
            "Is NIFTY up?",
            None,
        )
        assert answered["content"] == "NIFTY is up."
