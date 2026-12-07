"""Chat apps: pairing a Telegram account with a one-time code, and unpairing it."""

from __future__ import annotations

import asyncio
import types
from collections.abc import Iterator
from datetime import timedelta
from typing import Any

import pytest
import test_agent_bots as bot_tests

from blueprints import agent as agent_routes
from database import agent_db
from database.agent_db import ChannelAccount
from services.agent import channels, events, telegram_chat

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
        assert agent_db.channel_owner("telegram", "5550001", "5550001") == USER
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
        assert agent_db.channel_owner("telegram", "1", "1") is None
        assert agent_db.channel_owner("telegram", "2", "2") == OTHER

    def test_messages_count_only_from_the_chat_it_paired_in(self, published: list[str]) -> None:
        channels.pair(account("7", chat_id="7"), channels.new_code(USER, "telegram").text)

        assert agent_db.channel_owner("telegram", "7", "7") == USER
        assert agent_db.channel_owner("telegram", "7", "-100200") is None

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
    def run(self, command: str, chat_type: str, args: list[str], monkeypatch: Any) -> list[str]:
        from services import telegram_bot_service as module

        sent: list[str] = []

        async def reply_text(text: str, **_kwargs: Any) -> None:
            sent.append(text)

        monkeypatch.setattr(module, "log_command", lambda *_args: None)
        service = module.TelegramBotService.__new__(module.TelegramBotService)
        update = types.SimpleNamespace(
            effective_user=types.SimpleNamespace(id=9, username="trader", full_name="T"),
            effective_chat=types.SimpleNamespace(id=9, type=chat_type),
            message=types.SimpleNamespace(reply_text=reply_text),
        )
        handler = getattr(service, f"cmd_{command}")
        asyncio.run(handler(update, types.SimpleNamespace(args=args)))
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


@pytest.fixture
def telegram_bot(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    state: dict[str, Any] = {"running": True, "bot_username": "openalgo_test_bot"}
    monkeypatch.setattr(agent_routes, "_telegram_bot", lambda: dict(state))
    return state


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
