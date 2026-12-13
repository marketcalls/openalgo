"""Finding a question or an answer in past chats, and opening a chat on an older one.

Every agent table lives in a scratch SQLite file.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from agent_engines_harness import agent_app, scratch_agent_db, signed_in

from database import agent_db
from database.agent_db import ELLIPSIS, SNIPPET_AFTER, SNIPPET_BEFORE, message_snippet
from limiter import limiter

pytestmark = pytest.mark.usefixtures("rollover_half_a_day_away")

USER = "search-tests"
API = "/agent/api"


@pytest.fixture
def store(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[None]:
    _session, cleanup = scratch_agent_db(monkeypatch, tmp_path)
    yield
    cleanup()


@pytest.fixture
def client(store, monkeypatch: pytest.MonkeyPatch) -> Any:
    monkeypatch.setattr(limiter, "enabled", False)
    return signed_in(agent_app(), USER)


def chat(title: str, *turns: tuple[str, str], user: str = USER, surface: str = "chat") -> int:
    row, failure = agent_db.create_conversation(user, surface=surface, title=title)
    assert row is not None, failure
    for role, content in turns:
        added, failure = agent_db.add_message(row["id"], role, content)
        assert added is not None, failure
    return int(row["id"])


def found(query: str, **fields: Any) -> list[tuple[str, str]]:
    return [
        (hit["title"], hit["snippet"]) for hit in agent_db.search_messages(USER, query, **fields)
    ]


class TestSnippet:
    def test_a_match_in_a_long_message_shows_with_what_is_around_it(self):
        content = "a" * 200 + " NIFTY closed higher " + "b" * 200

        snippet, start, length = message_snippet(content, "nifty")

        assert snippet.startswith(ELLIPSIS) and snippet.endswith(ELLIPSIS)
        assert snippet[start : start + length] == "NIFTY"
        assert len(snippet) <= SNIPPET_BEFORE + SNIPPET_AFTER + len("NIFTY") + 2 * len(ELLIPSIS)

    def test_a_match_near_the_start_has_nothing_cut_before_it(self):
        snippet, start, length = message_snippet("NIFTY closed higher", "nifty")

        assert (snippet, start, length) == ("NIFTY closed higher", 0, 5)

    def test_line_breaks_read_as_one_space(self):
        snippet, start, length = message_snippet("Levels:\n\n- 24,500\n- BANKNIFTY", "bank")

        assert snippet == "Levels: - 24,500 - BANKNIFTY"
        assert snippet[start : start + length] == "BANK"


class TestSearch:
    def test_questions_and_answers_are_found_newest_first_whatever_their_case(self, store):
        chat("Monday", ("user", "How did nifty close?"), ("assistant", "NIFTY closed at 24,500."))
        chat("Tuesday", ("user", "And Nifty today?"))

        assert found("NIFTY") == [
            ("Tuesday", "And Nifty today?"),
            ("Monday", "NIFTY closed at 24,500."),
            ("Monday", "How did nifty close?"),
        ]

    def test_a_hit_names_its_chat_message_and_match(self, store):
        conversation_id = chat("Monday", ("user", "Is BANKNIFTY weak?"))

        (hit,) = agent_db.search_messages(USER, "banknifty")

        assert hit["conversation_id"] == conversation_id and hit["role"] == "user"
        assert agent_db.list_messages(conversation_id)[0]["id"] == hit["message_id"]
        assert hit["snippet"][hit["match_start"] : hit["match_start"] + hit["match_length"]] == (
            "BANKNIFTY"
        )
        assert hit["created_at"].endswith(("Z", "+00:00"))

    def test_another_users_chats_are_never_searched(self, store):
        chat("Mine", ("user", "NIFTY levels"))
        chat("Theirs", ("user", "NIFTY levels"), user="someone-else")

        assert found("nifty") == [("Mine", "NIFTY levels")]

    def test_wildcards_and_backslashes_are_searched_as_typed(self, store):
        chat("Odd", ("user", "Up 50% on SBIN_EQ at C:\\data"), ("assistant", "Up 500 on SBINXEQ"))

        assert len(found("50%")) == 1
        assert len(found("SBIN_EQ")) == 1
        assert len(found("C:\\data")) == 1

    def test_one_letter_finds_nothing(self, store):
        chat("Monday", ("user", "a question"))

        assert found("a") == [] and found("  q ") == []

    def test_tool_calls_and_summaries_are_not_searched(self, store):
        conversation_id = chat("Monday", ("user", "Quote please"))
        agent_db.add_message(
            conversation_id, "assistant", "Done.", tools=[{"name": "get_quote", "args": "NIFTY"}]
        )
        agent_db.add_message(conversation_id, "compaction", "Summary: NIFTY talk")

        assert found("nifty") == []

    def test_a_surface_narrows_the_chats_searched(self, store):
        chat("Typed", ("user", "NIFTY?"), surface="chat")
        chat("Spoken", ("user", "NIFTY?"), surface="voice")

        assert found("nifty", surface=["chat"]) == [("Typed", "NIFTY?")]

    def test_a_trading_panel_chat_is_searched_with_the_typed_chats(self, store):
        chat("Typed", ("user", "NIFTY?"), surface="chat")
        chat("Trading", ("user", "NIFTY?"), surface="chart")

        assert sorted(found("nifty", surface=["chat"])) == [
            ("Trading", "NIFTY?"),
            ("Typed", "NIFTY?"),
        ]

    def test_at_most_the_limit_comes_back(self, store):
        chat("Many", *[("user", f"NIFTY {index}") for index in range(5)])

        assert len(found("nifty", limit=3)) == 3


class TestThrough:
    def test_a_chat_opens_far_enough_back_to_show_an_older_message(self, store):
        conversation_id = chat("Long", *[("user", f"Question {index}") for index in range(8)])
        oldest = agent_db.list_messages(conversation_id)[0]["id"]

        assert len(agent_db.list_messages(conversation_id, limit=3)) == 3
        shown = agent_db.list_messages(conversation_id, limit=3, through=oldest + 1)

        assert [row["content"] for row in shown] == [f"Question {index}" for index in range(1, 8)]

    def test_a_message_already_shown_reads_the_usual_rows(self, store):
        conversation_id = chat("Long", *[("user", f"Question {index}") for index in range(8)])
        newest = agent_db.list_messages(conversation_id)[-1]["id"]

        assert len(agent_db.list_messages(conversation_id, limit=3, through=newest)) == 3


class TestRoutes:
    def test_search_answers_the_signed_in_users_hits(self, client):
        chat("Monday", ("user", "How did NIFTY close?"))

        response = client.get(f"{API}/conversations/search?q=nifty&surface=chat,voice")

        assert response.status_code == 200
        assert [hit["title"] for hit in response.get_json()["data"]] == ["Monday"]

    @pytest.mark.parametrize(
        ("query", "message"),
        [
            ("q=nifty&limit=many", "limit must be a whole number"),
            ("q=nifty&surface=desk", "surface must be one of"),
        ],
    )
    def test_search_refuses_what_it_cannot_read(self, client, query, message):
        response = client.get(f"{API}/conversations/search?{query}")

        assert response.status_code == 400
        assert message in response.get_json()["message"]

    def test_a_chat_opened_through_an_older_message_includes_it(self, client):
        conversation_id = chat("Long", *[("user", f"Question {index}") for index in range(3)])
        oldest = agent_db.list_messages(conversation_id)[0]["id"]

        response = client.get(f"{API}/conversations/{conversation_id}?through={oldest}")

        assert response.status_code == 200
        assert response.get_json()["messages"][0]["id"] == oldest

    def test_through_must_be_a_message_id(self, client):
        conversation_id = chat("Long", ("user", "Question"))

        response = client.get(f"{API}/conversations/{conversation_id}?through=first")

        assert response.status_code == 400
