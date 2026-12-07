"""A chat's prompt keeps its bot's name, skills and notes steady between turns.

A provider re-writes its cached copy of the prompt whenever the prompt changes,
so the bot's own saves wait until the chat has been quiet for an hour. The
trader's edits apply on the next turn.
"""

from __future__ import annotations

import threading
import types
from datetime import date
from typing import Any

import pytest
import test_agent_bots as bot_tests

from database import agent_db
from database.agent_db import MemoryState
from services.agent import memory, turn_context
from utils.thread_safe_cache import LockedTTLCache

USER = bot_tests.USER
store = bot_tests.store
routes = bot_tests.routes


def context(name: str) -> turn_context.BotContext:
    return turn_context.BotContext(name=name, skills=None, notes=None)


class Reads:
    def __init__(self, *names: str) -> None:
        self.names = list(names)
        self.count = 0

    def __call__(self) -> turn_context.BotContext:
        self.count += 1
        return context(self.names.pop(0))


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> types.SimpleNamespace:
    now = types.SimpleNamespace(value=0.0)
    held = LockedTTLCache(
        maxsize=turn_context.MAX_CHATS, ttl=turn_context.QUIET_SECONDS, timer=lambda: now.value
    )
    monkeypatch.setattr(turn_context, "_held", held)
    return now


class TestHeld:
    def test_a_chat_keeps_the_context_its_first_turn_read(self, clock: Any) -> None:
        reads = Reads("first", "second")

        assert turn_context.held(USER, 1, 5, reads).name == "first"
        assert turn_context.held(USER, 1, 5, reads).name == "first"
        assert reads.count == 1

    def test_each_turn_starts_the_quiet_hour_again(self, clock: Any) -> None:
        reads = Reads("first", "second")
        turn_context.held(USER, 1, 5, reads)

        clock.value += turn_context.QUIET_SECONDS - 1
        turn_context.held(USER, 1, 5, reads)
        clock.value += turn_context.QUIET_SECONDS - 1

        assert turn_context.held(USER, 1, 5, reads).name == "first"

    def test_after_an_hour_without_a_turn_it_reads_again(self, clock: Any) -> None:
        reads = Reads("first", "second")
        turn_context.held(USER, 1, 5, reads)

        clock.value += turn_context.QUIET_SECONDS + 1

        assert turn_context.held(USER, 1, 5, reads).name == "second"

    def test_a_new_day_reads_again_so_notes_kept_until_yesterday_drop_out(
        self, clock: Any
    ) -> None:
        reads = Reads("yesterday", "today")
        turn_context.held(USER, 1, 5, reads, today=date(2026, 12, 7))

        clock.value += 60

        assert turn_context.held(USER, 1, 5, reads, today=date(2026, 12, 8)).name == "today"
        assert turn_context.held(USER, 1, 5, reads, today=date(2026, 12, 8)).name == "today"
        assert reads.count == 2

    def test_each_chat_and_each_bot_hold_their_own(self, clock: Any) -> None:
        turn_context.held(USER, 1, 5, Reads("chat one"))

        assert turn_context.held(USER, 2, 5, Reads("chat two")).name == "chat two"
        assert turn_context.held(USER, 1, 6, Reads("other bot")).name == "other bot"

    def test_a_release_makes_every_chat_of_that_bot_read_again(self, clock: Any) -> None:
        turn_context.held(USER, 1, 5, Reads("old"))
        turn_context.held(USER, 2, 5, Reads("old"))
        turn_context.held(USER, 3, 6, Reads("kept"))

        turn_context.release(USER, 5)

        assert turn_context.held(USER, 1, 5, Reads("new")).name == "new"
        assert turn_context.held(USER, 2, 5, Reads("new")).name == "new"
        assert turn_context.held(USER, 3, 6, Reads("unused")).name == "kept"

    def test_a_copy_read_while_a_release_ran_is_used_once_and_not_kept(self, clock: Any) -> None:
        def read_then_release() -> turn_context.BotContext:
            turn_context.release(USER, 5)
            return context("read before the edit")

        assert turn_context.held(USER, 1, 5, read_then_release).name == "read before the edit"
        assert turn_context.held(USER, 1, 5, Reads("after the edit")).name == "after the edit"

    def test_a_release_from_another_thread_mid_read_is_not_lost(self, clock: Any) -> None:
        reading = threading.Event()
        released = threading.Event()

        def slow_read() -> turn_context.BotContext:
            reading.set()
            assert released.wait(5)
            return context("stale")

        turn = threading.Thread(target=lambda: turn_context.held(USER, 1, 5, slow_read))
        turn.start()
        assert reading.wait(5)
        turn_context.release(USER, 5)
        released.set()
        turn.join(5)

        assert turn_context.held(USER, 1, 5, Reads("fresh")).name == "fresh"


def notes_section_of(routes: Any, turn: int) -> str:
    (_asked, kwargs) = routes.built[turn]
    (notes,) = [s for s in kwargs["extra_sections"] if s.key == memory.NOTES_KEY]
    return notes.body


def name_section_of(routes: Any, turn: int) -> str:
    (_asked, kwargs) = routes.built[turn]
    return kwargs["extra_sections"][0].body


def bot_saves(notes: str, revision: int) -> None:
    stored, message = agent_db.write_memory(
        USER,
        memory.BUILTIN_BOT,
        MemoryState(notes=notes),
        expected_revision=revision,
        actor="bot",
        summary="s",
    )
    assert stored is not None, message


class TestATurn:
    def test_a_note_the_bot_saves_reaches_its_open_chat_after_the_quiet_hour(
        self, routes: Any
    ) -> None:
        chat = bot_tests.conversation()
        bot_saves("- 2026-12-01 · Likes NIFTY", 0)
        bot_tests.chat(routes, conversation_id=chat)

        bot_saves("- 2026-12-01 · Likes BANKNIFTY", 1)
        bot_tests.chat(routes, conversation_id=chat)
        bot_tests.chat(routes)

        assert "Likes NIFTY" in notes_section_of(routes, 1)
        assert "Likes BANKNIFTY" in notes_section_of(routes, 2)

    def test_the_trader_s_own_edit_reaches_the_open_chat_at_once(self, routes: Any) -> None:
        chat = bot_tests.conversation()
        bot_saves("- 2026-12-01 · Likes NIFTY", 0)
        bot_tests.chat(routes, conversation_id=chat)

        status, _payload = bot_tests.call(
            routes, "put", "/bots/builtin/memory", {"notes": "Swing trader", "revision": 1}
        )
        bot_tests.chat(routes, conversation_id=chat)

        assert status == 200
        assert "Swing trader" in notes_section_of(routes, 1)

    def test_a_rename_by_the_trader_reaches_the_open_chat_at_once(self, routes: Any) -> None:
        bot = bot_tests.new_bot(name="Desk")
        chat = bot_tests.conversation(bot_id=bot["id"])
        bot_tests.chat(routes, conversation_id=chat)

        status, _payload = bot_tests.call(
            routes, "patch", f"/bots/{bot['id']}", {"name": "Scalper"}
        )
        bot_tests.chat(routes, conversation_id=chat)

        assert status == 200
        assert name_section_of(routes, 0).startswith("Your name is Desk.")
        assert name_section_of(routes, 1).startswith("Your name is Scalper.")

    def test_instructions_the_trader_edits_apply_at_once(self, routes: Any) -> None:
        bot = bot_tests.new_bot(name="Desk", instructions="Trade NIFTY.")
        chat = bot_tests.conversation(bot_id=bot["id"])
        bot_tests.chat(routes, conversation_id=chat)

        agent_db.update_bot(bot["id"], USER, {"instructions": "Trade BANKNIFTY."})
        bot_tests.chat(routes, conversation_id=chat)

        assert "Trade BANKNIFTY." in name_section_of(routes, 1)
