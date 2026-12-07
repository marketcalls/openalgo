"""Chat apps: pairing a Telegram account with a one-time code, and unpairing it."""

from __future__ import annotations

import asyncio
import itertools
import json
import time
import types
from collections.abc import Iterable, Iterator
from datetime import timedelta
from typing import Any

import httpx
import pytest
import test_agent_bots as bot_tests
from agent_engines_harness import agent_app
from test_agent_check_backs import wait_until

from blueprints import agent as agent_routes
from database import agent_db
from database.agent_db import ChannelAccount
from services.agent import bots, channels, chat_bridge, events, live_turns, telegram_chat
from services.agent.unattended import FollowedTurn, TurnStart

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
            message=types.SimpleNamespace(chat=types.SimpleNamespace(id=9)),
            answer=answer,
            edit_message_text=edit_message_text,
        )
        service = self.service(monkeypatch)

        asyncio.run(service.agent_bot_button(types.SimpleNamespace(callback_query=query), None))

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
        self.typing = 0

    def say(self, text: str) -> None:
        self.said.append(text)

    def working(self) -> None:
        self.typing += 1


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
    state = types.SimpleNamespace(
        chunks=[*TOKENS, DONE], refusal=None, started=started, frames=None
    )

    def start(user_id: str, conversation_id: int, message: str, trading: bool) -> FollowedTurn:
        started.append((user_id, conversation_id, message, trading))
        if state.refusal is not None:
            return FollowedTurn(state.refusal, None)
        state.frames = Frames(state.chunks)
        return FollowedTurn(TurnStart(started=True), state.frames)

    monkeypatch.setattr(chat_bridge, "_connection", chat_bridge._Connection(None, start))
    monkeypatch.setattr(chat_bridge, "WORKING_EVERY_SECONDS", 0.01)
    yield state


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

    def test_a_call_waiting_on_approval_is_told_at_once(self, bridge: Any) -> None:
        paired()
        bridge.chunks = [
            data(
                {
                    "type": "engine_request",
                    "request_id": "r1",
                    "summary": "Post a note to the trading desk channel.",
                    "tool": "request_mcp_action",
                }
            ),
            *TOKENS,
            DONE,
        ]
        app = Messages()

        chat_bridge.answer(account(), "Tell the desk", app)

        assert app.said == [
            chat_bridge.WAITS_ON_PAGE.format(what="Post a note to the trading desk channel"),
            "NIFTY is up.",
        ]

    def test_a_paused_api_turn_names_its_calls(self, bridge: Any) -> None:
        paired()
        bridge.chunks = [
            data({"type": "confirm", "run_id": "r", "requirements": [{"tool_name": "notify"}]})
        ]
        app = Messages()

        chat_bridge.answer(account(), "Ping me", app)

        assert app.said == [
            chat_bridge.WAITS_ON_PAGE.format(what="notify"),
            chat_bridge.NO_ANSWER,
        ]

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

    def test_not_connected_yet_says_so(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(chat_bridge, "_connection", chat_bridge._Connection())
        app = Messages()

        chat_bridge.answer(account(), "hello", app)

        assert app.said == [chat_bridge.NOT_CONNECTED]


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

        cut = telegram_chat.pieces(text)

        assert all(len(piece) <= telegram_chat.MESSAGE_CHARS for piece in cut)
        assert "\n".join(cut) == text
        assert all(piece.startswith("line ") for piece in cut)

    def test_a_line_longer_than_a_message_is_cut_anyway(self) -> None:
        cut = telegram_chat.pieces("y" * 9000)

        assert [len(piece) for piece in cut] == [4000, 4000, 1000]

    def test_the_messenger_sends_plain_text_and_the_typing_action(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        posted: list[tuple[str, dict[str, Any]]] = []
        monkeypatch.setattr(telegram_chat, "_bot_token", lambda: "123:abc")

        sender = telegram_chat.TelegramMessenger("42", telegram_api(posted))
        sender.say("Hello *there*")
        sender.working()

        assert posted == [
            (
                "https://api.telegram.org/bot123:abc/sendMessage",
                {"chat_id": "42", "text": "Hello *there*"},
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
            reading = chat_bridge.read(chat_bridge.frames_of(followed.frames), Messages())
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
