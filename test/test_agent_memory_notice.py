"""Noticing: what a pass reads, what it keeps, and when it runs at all.

Every agent table lives in a scratch SQLite file. The model is a stub that
answers with a fixed JSON array and records what it was asked.
"""

from __future__ import annotations

import json
from datetime import date
from typing import Any

import pytest
import test_agent_bots as bot_tests
from test_agent_compaction import StubModel

from database import agent_db
from database.agent_db import MemoryState
from services.agent import memory, memory_notice, usage_ledger
from services.agent import settings as agent_settings

store = bot_tests.store
routes = bot_tests.routes

USER = bot_tests.USER
TODAY = date(2026, 12, 7)
SAID = [
    "I only trade NIFTY weekly options, never stocks.",
    "Keep your answers short, two lines at most.",
    "What is the NIFTY spot right now?",
    "Maybe I would try BANKNIFTY if it were cheaper.",
    "My broker is Zerodha.",
    "Ok thanks.",
]


def answer(*items: dict[str, str]) -> str:
    return "Here you go:\n" + json.dumps(list(items))


@pytest.fixture
def model(monkeypatch: pytest.MonkeyPatch) -> StubModel:
    stub = StubModel(answer())
    monkeypatch.setattr(memory_notice, "_model", lambda _model_id, _chars: stub)
    return stub


@pytest.fixture
def booked(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    calls: list[dict[str, Any]] = []

    def book(*_args: Any, **kwargs: Any) -> bool:
        calls.append(kwargs)
        return True

    monkeypatch.setattr(usage_ledger, "book_summary", book)
    return calls


def chat_of(messages: list[str], *, bot_id: int | None = None, title: str = "Morning plan") -> int:
    created, failure = agent_db.create_conversation(USER, title=title, bot_id=bot_id)
    assert created is not None, failure
    conversation_id = int(created["id"])
    for text in messages:
        for role, content in (("user", text), ("assistant", f"Reply to: {text}")):
            stored, failure = agent_db.add_message(conversation_id, role, content)
            assert stored is not None, failure
    return conversation_id


def notice(conversation_id: int, bot_id: int | None = None) -> list[str]:
    return memory_notice.notice(memory_notice.Chat(conversation_id, USER, bot_id), today=TODAY)


def notes(bot_id: int = memory.BUILTIN_BOT) -> str:
    state = agent_db.read_memory(USER, bot_id)
    assert state is not None
    return state.notes


class TestTheAnswer:
    def test_items_are_read_from_the_array_and_anything_else_is_none(self) -> None:
        items = memory_notice.parse(
            answer({"fact": "Trades NIFTY", "quote": "I only trade NIFTY", "until": ""})
        )

        assert items == [memory_notice.Item("Trades NIFTY", "I only trade NIFTY")]
        assert memory_notice.parse("no array here") == []
        assert memory_notice.parse("[not json]") == []
        assert memory_notice.parse('[{"fact": "no quote"}, 3]') == []

    def test_at_most_three_items_are_read(self) -> None:
        many = [{"fact": f"Fact {n}", "quote": f"quote {n} words"} for n in range(5)]

        assert len(memory_notice.parse(json.dumps(many))) == memory_notice.MAX_ITEMS

    def test_the_transcript_keeps_the_newest_lines_and_cuts_answers(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(memory_notice, "MAX_SOURCE_CHARS", 60)
        rows = [
            {"role": "user", "content": "first   question"},
            {"role": "assistant", "content": "x" * 1000},
            {"role": "user", "content": "last question"},
        ]

        text = memory_notice.transcript(rows)

        assert text == "TRADER: last question"
        monkeypatch.setattr(memory_notice, "MAX_SOURCE_CHARS", 10_000)
        lines = memory_notice.transcript(rows).splitlines()
        assert lines[0] == "TRADER: first question"
        assert len(lines[1]) == len("ASSISTANT: ") + memory_notice.MAX_ASSISTANT_LINE_CHARS


class TestTheEvidence:
    ROWS = [
        {"role": "user", "content": "I only trade  NIFTY weekly options."},
        {"role": "assistant", "content": "You said you trade BANKNIFTY monthlies."},
    ]

    def test_a_fact_is_kept_only_on_the_trader_s_own_words(self) -> None:
        items = [
            memory_notice.Item("Trades NIFTY weeklies", "i only trade nifty weekly"),
            memory_notice.Item("Trades BANKNIFTY", "you trade BANKNIFTY monthlies"),
            memory_notice.Item("Trades options", "options"),
            memory_notice.Item("Made up", "I never said this at all"),
        ]

        kept = memory_notice.verified(items, self.ROWS, [])

        assert [item.fact for item in kept] == ["Trades NIFTY weeklies"]

    def test_a_fact_naming_something_forgotten_is_dropped(self) -> None:
        items = [memory_notice.Item("Trades NIFTY weeklies", "I only trade NIFTY weekly")]

        assert memory_notice.verified(items, self.ROWS, ["nifty"]) == []


@pytest.mark.usefixtures("store")
class TestAPass:
    def test_it_keeps_proven_facts_marked_noticed_and_books_its_tokens(
        self, model: StubModel, booked: list[dict[str, Any]]
    ) -> None:
        conversation_id = chat_of(SAID)
        model.text = answer(
            {"fact": "Trades only NIFTY weekly options", "quote": SAID[0], "until": ""},
            {"fact": "Uses Zerodha", "quote": "My broker is Zerodha", "until": ""},
            {"fact": "Trades BANKNIFTY", "quote": "Reply to: Maybe I would try", "until": ""},
        )

        kept = notice(conversation_id)

        assert kept == ["Trades only NIFTY weekly options", "Uses Zerodha"]
        assert notes().splitlines() == [
            '- 2026-12-07 · from chat "Morning plan" (noticed) · Trades only NIFTY weekly options',
            '- 2026-12-07 · from chat "Morning plan" (noticed) · Uses Zerodha',
        ]
        changes = agent_db.memory_changes(USER, memory.BUILTIN_BOT) or []
        assert [change["summary"] for change in changes] == [
            "Noticed: Uses Zerodha",
            "Noticed: Trades only NIFTY weekly options",
        ]
        assert [call["kind"] for call in booked] == [usage_ledger.MEMORY]
        (messages,) = model.asked
        assert messages[0].content == memory_notice.INSTRUCTIONS
        assert str(messages[1].content).startswith(f"TRADER: {SAID[0]}\nASSISTANT: Reply to:")

    def test_it_waits_for_enough_new_trader_messages_and_reads_each_once(
        self, model: StubModel, booked: list[dict[str, Any]]
    ) -> None:
        conversation_id = chat_of(SAID[:5])
        assert notice(conversation_id) == [] and model.asked == []

        agent_db.add_message(conversation_id, "user", SAID[5])
        notice(conversation_id)
        notice(conversation_id)

        assert len(model.asked) == 1
        for text in SAID:
            agent_db.add_message(conversation_id, "user", f"Later: {text}")
        notice(conversation_id)
        second = str(model.asked[1][1].content).splitlines()
        assert second[0] == f"TRADER: Later: {SAID[0]}"
        assert f"TRADER: {SAID[1]}" not in second

    def test_it_writes_the_memory_of_the_chat_s_bot(self, model: StubModel) -> None:
        bot = bot_tests.new_bot()
        conversation_id = chat_of(SAID, bot_id=bot["id"])
        model.text = answer({"fact": "Uses Zerodha", "quote": "My broker is Zerodha"})

        notice(conversation_id, bot_id=bot["id"])

        assert notes(bot["id"]).endswith("(noticed) · Uses Zerodha")
        assert notes() == ""

    def test_a_fact_already_kept_or_forgotten_is_not_kept_again(self, model: StubModel) -> None:
        agent_db.write_memory(
            USER,
            memory.BUILTIN_BOT,
            MemoryState(notes="- 2026-12-01 · Uses Zerodha", forgotten="weekly options"),
            expected_revision=0,
            actor="bot",
            summary="s",
        )
        conversation_id = chat_of(SAID)
        model.text = answer(
            {"fact": "Uses Zerodha", "quote": "My broker is Zerodha"},
            {"fact": "Trades only NIFTY weekly options", "quote": SAID[0]},
        )

        assert notice(conversation_id) == []
        assert notes() == "- 2026-12-01 · Uses Zerodha"

    def test_no_model_means_no_pass_and_the_messages_stay_unread(
        self, monkeypatch: pytest.MonkeyPatch, model: StubModel
    ) -> None:
        conversation_id = chat_of(SAID)
        monkeypatch.setattr(memory_notice, "_model", lambda _model_id, _chars: None)

        assert notice(conversation_id) == []

        monkeypatch.setattr(memory_notice, "_model", lambda _model_id, _chars: model)
        notice(conversation_id)
        assert len(model.asked) == 1

    def test_a_failed_model_call_leaves_the_messages_unread(self, model: StubModel) -> None:
        conversation_id = chat_of(SAID)
        model.fail = True

        with pytest.raises(RuntimeError):
            notice(conversation_id)

        model.fail = False
        notice(conversation_id)
        assert len(model.asked) == 2

    def test_marking_a_chat_read_leaves_its_place_in_the_list(self) -> None:
        older = chat_of(["a"], title="Older")
        newer = chat_of(["b"], title="Newer")

        assert agent_db.set_noticed_through(older, 1)

        listed = agent_db.list_conversations(USER)
        assert [row["id"] for row in listed][:2] == [newer, older]


@pytest.mark.usefixtures("store")
class TestWhenItRuns:
    def test_nothing_starts_while_the_switch_is_off(self, monkeypatch: pytest.MonkeyPatch) -> None:
        started: list[Any] = []
        monkeypatch.setattr(memory_notice, "start", started.append)
        chat = memory_notice.Chat(1, USER, None)

        memory_notice.after_turn(chat)
        monkeypatch.setattr(agent_settings, "is_memory_notice_enabled", lambda **_: True)
        memory_notice.after_turn(None)
        memory_notice.after_turn(chat)

        assert started == [chat]

    def test_one_pass_at_a_time_a_chat(self, monkeypatch: pytest.MonkeyPatch) -> None:
        import threading

        gate = threading.Event()
        ran: list[int] = []

        def slow(chat: memory_notice.Chat, **_: Any) -> list[str]:
            ran.append(chat.conversation_id)
            assert gate.wait(10)
            return []

        monkeypatch.setattr(memory_notice, "notice", slow)
        chat = memory_notice.Chat(5, USER, None)

        first = memory_notice.start(chat)
        assert first is not None
        assert memory_notice.start(chat) is None
        gate.set()
        first.join(10)

        again = memory_notice.start(chat)
        assert again is not None
        again.join(10)
        assert ran == [5, 5]

    def test_the_switch_ships_off(self) -> None:
        assert agent_settings.get_setting_defaults()[agent_settings.KEY_MEMORY_NOTICE] is False


class TestTheChatRoute:
    def test_a_turn_hands_its_chat_and_bot_to_noticing(
        self, routes: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        seen: list[memory_notice.Chat | None] = []
        monkeypatch.setattr(memory_notice, "after_turn", seen.append)
        bot = bot_tests.new_bot()

        bot_tests.chat(routes, bot_id=bot["id"])

        (chat,) = seen
        assert chat is not None and (chat.user_id, chat.bot_id) == (USER, bot["id"])
        (listed, *_rest) = agent_db.list_conversations(USER)
        assert chat.conversation_id == listed["id"]

    def test_a_bot_that_keeps_no_memory_hands_nothing(
        self, routes: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        seen: list[memory_notice.Chat | None] = []
        monkeypatch.setattr(memory_notice, "after_turn", seen.append)
        bot = bot_tests.new_bot(toolkits=["market"])

        bot_tests.chat(routes, bot_id=bot["id"])

        assert seen == [None]
