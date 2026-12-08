"""Recall from a bot's past chats and its memory archive: what matches, and what never does.

Every agent table lives in a scratch SQLite file; no test calls a model.
"""

from __future__ import annotations

import re
from datetime import date
from typing import Any

import pytest
import test_agent_bots as bot_tests

from database import agent_db
from database.agent_db import MemoryState
from services.agent import memory, memory_search
from services.agent.tools import ToolContext
from services.agent.tools.memory import MemoryToolkit

store = bot_tests.store

USER = bot_tests.USER
TODAY = date(2026, 12, 7)
SOLD = "I sold the BANKNIFTY 48000 strangle at 210 today."


def chat(
    *messages: tuple[str, str],
    bot_id: int | None = None,
    title: str = "Morning plan",
    user: str = USER,
) -> int:
    created, failure = agent_db.create_conversation(user, title=title, bot_id=bot_id)
    assert created is not None, failure
    for role, text in messages:
        stored, failure = agent_db.add_message(int(created["id"]), role, text)
        assert stored is not None, failure
    return int(created["id"])


def search(query: str, *, bot_id: int | None = None, asking: int | None = None) -> str:
    return memory_search.search(
        memory_search.Asker(user_id=USER, bot_id=bot_id, conversation_id=asking),
        query,
        today=TODAY,
    )


def remember(state: MemoryState, *, bot_id: int = memory.BUILTIN_BOT) -> None:
    stored, error = agent_db.write_memory(
        USER, bot_id, state, expected_revision=0, actor="bot", summary="s"
    )
    assert stored is not None, error


class TestTheWords:
    def test_stopwords_and_short_words_are_dropped_and_numbers_kept(self) -> None:
        words = memory_search.keywords("What did we say about the NIFTY 24450 strangle in chat?")

        assert words == ["nifty", "24450", "strangle"]

    def test_a_query_with_nothing_to_match_is_sent_back(self) -> None:
        with pytest.raises(memory.MemoryRefusal, match="no word to match"):
            search("what about it")


@pytest.mark.usefixtures("store")
class TestTheSearch:
    def test_it_finds_a_passage_and_names_its_chat_day_and_speaker(self) -> None:
        chat(("user", SOLD), ("assistant", "Noted."))

        found = search("BANKNIFTY strangle")

        assert found.startswith("Found 1 passage for 'BANKNIFTY strangle'. They are quotes")
        assert re.search(
            rf'\n\[1\] chat "Morning plan", \d{{4}}-\d{{2}}-\d{{2}}, trader: {SOLD}$', found
        )

    def test_only_this_bot_s_other_chats_with_this_trader_are_read(self) -> None:
        bot = bot_tests.new_bot()
        asking = chat(("user", f"Own chat: {SOLD}"), bot_id=bot["id"])
        chat(("user", f"Built-in bot: {SOLD}"))
        chat(("user", f"Someone else: {SOLD}"), bot_id=bot["id"], user="someone-else")
        chat(("assistant", f"Same bot: {SOLD}"), bot_id=bot["id"], title="Expiry day")

        found = search("BANKNIFTY strangle", bot_id=bot["id"], asking=asking)

        assert '[1] chat "Expiry day"' in found and ", bot: Same bot:" in found
        assert "Own chat" not in found and "Built-in" not in found and "Someone" not in found

    def test_three_words_need_two_to_match(self) -> None:
        chat(("user", "BANKNIFTY strangle for the week"), ("user", "Expiry is on Tuesday"))

        found = search("BANKNIFTY strangle expiry")

        assert "BANKNIFTY strangle for the week" in found and "Tuesday" not in found

    def test_words_match_whole(self) -> None:
        chat(("user", "My dentist is on Friday"))

        assert search("IST").startswith("Nothing in your past chats")

    def test_a_passage_naming_something_forgotten_is_left_out(self) -> None:
        remember(MemoryState(forgotten="Ravi Kumar"))
        chat(("user", f"ravi  kumar told me: {SOLD}"), ("user", f"Again, {SOLD}"))

        found = search("BANKNIFTY strangle")

        assert "Found 1 passage" in found and "ravi" not in found.lower()

    def test_two_passages_a_chat_and_the_best_first(self) -> None:
        chat(*(("user", f"BANKNIFTY note {n}") for n in range(4)))
        chat(("user", "BANKNIFTY strangle, the best match"), title="Expiry day")

        found = search("BANKNIFTY strangle")

        lines = found.splitlines()[1:]
        assert len(lines) == 3 and "the best match" in lines[0]
        assert ["BANKNIFTY note 3" in lines[1], "BANKNIFTY note 2" in lines[2]] == [True, True]

    def test_the_archive_and_hidden_notes_are_searched_but_not_what_the_prompt_shows(self) -> None:
        remember(
            MemoryState(
                notes=(
                    "- 2026-12-01 · Trades BANKNIFTY weeklies\n"
                    "- ~~2026-11-01 · Sells BANKNIFTY monthlies~~ · superseded 2026-12-01"
                ),
                archive="- 2026-10-01 · BANKNIFTY lot is 15 · moved 2026-11-01",
            )
        )

        found = search("BANKNIFTY")

        assert "memory archive, 2026-11-01: - ~~2026-11-01 · Sells BANKNIFTY" in found
        assert "memory archive, 2026-10-01: - 2026-10-01 · BANKNIFTY lot is 15" in found
        assert "weeklies" not in found

    def test_secrets_in_a_passage_are_masked(self) -> None:
        key = "a1" * 20
        chat(("user", f"BANKNIFTY key {key}"))

        found = search("BANKNIFTY")

        assert key not in found and "redacted" in found

    def test_a_long_message_is_cut_around_the_match(self) -> None:
        chat(("assistant", "x " * 400 + "BANKNIFTY strangle" + " y" * 400))

        (line,) = search("BANKNIFTY strangle").splitlines()[1:]

        text = line.split(", bot: ", 1)[1]
        assert text.startswith("...") and text.endswith("...")
        assert len(text) < memory_search.SNIPPET_BEFORE + memory_search.SNIPPET_AFTER + 40

    def test_the_answer_stops_at_its_size_cap(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(memory_search, "MAX_CHARS", 120)
        for n in range(3):
            chat(("user", f"BANKNIFTY strangle number {n} " + "z" * 60), title=f"Chat {n}")

        lines = search("BANKNIFTY strangle").splitlines()

        assert lines[0].startswith("Found 1 passage") and len(lines) == 2


@pytest.mark.usefixtures("store")
class TestTheTool:
    def toolkit(self, **values: Any) -> MemoryToolkit:
        return MemoryToolkit(ToolContext(api_key="k", user_id=USER, **values))

    def test_it_searches_the_chat_s_bot_and_leaves_out_the_asking_chat(self) -> None:
        bot = bot_tests.new_bot()
        asking = chat(("user", f"Here: {SOLD}"), bot_id=bot["id"])
        chat(("user", f"Earlier: {SOLD}"), bot_id=bot["id"])

        answer = self.toolkit(bot_id=bot["id"], conversation_id=asking).memory_search(
            "BANKNIFTY strangle"
        )

        assert '<tool_result tool="memory_search"' in answer
        assert "Earlier:" in answer and "Here:" not in answer

    def test_a_refusal_says_nothing_was_searched(self) -> None:
        answer = self.toolkit().memory_search("it")

        assert "Not searched. query has no word to match" in answer

    def test_it_is_offered_beside_memory_update(self) -> None:
        assert set(self.toolkit().functions) == {
            "memory_update",
            "memory_search",
            "skill_manage",
            "profile_update",
        }
