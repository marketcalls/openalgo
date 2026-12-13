"""A bot's memory: the notes, the store and its history, the tool, the prompt, the routes.

Every agent table lives in a scratch SQLite file. No test calls a model: the
chat route's agent and stream are the bot tests' stubs, which record what they
were given.
"""

from __future__ import annotations

import types
from datetime import date
from typing import Any

import pytest
import test_agent_bots as bot_tests
from agno.exceptions import RetryAgentRun

from database import agent_db
from database.agent_db import MemoryState
from services.agent import bots, builder, memory, prompts
from services.agent.safety import audit
from services.agent.tools import ToolContext, engine_keys
from services.agent.tools.memory import MemoryToolkit

store = bot_tests.store
routes = bot_tests.routes

USER = bot_tests.USER
API = bot_tests.API
TODAY = date(2026, 12, 7)


#: One of each key shape the shared redaction hides, made up for these tests and
#: put together here, so no whole key-shaped literal sits in the source.
SECRET_SHAPES = {
    "jwt": ".".join(
        ["eyJ" + "hbGciOiJIUzI1NiJ9", "eyJ" + "zdWIiOiIxMjM0NTY3ODkwIn0", "dozjgN" * 4]
    ),
    "base64": "OTc4ZGM2YjEtNzQ4Ny00YzBk" + "LWE1YWYtNDM5ZjQwMDAx",
    "github": "gh" + "p_" + "16C7e42F292c6912E7710c838347Ae178B4a",
    "github_pat": "github" + "_pat_" + "11ABCDEFG0123456789_abcdefghijKLMNOP",
    "aws": "AK" + "IA" + "IOSFODNN7EXAMPLE",
    "slack": "xo" + "xb-" + "-".join(["1" * 12, "2" * 13, "AbCdEfGhIjKlMnOp"]),
    "google": "AI" + "za" + "SyD-9tSrke72PouQMnMX-a7eZSW0jkFMBWY",
    "gitlab": "gl" + "pat-" + "abcdefghij1234567890",
}
NAMED_SHAPES = {
    "address password": ("https://trader:hunter2pass@broker.example.com/login", "hunter2pass"),
    "apikey value": ("https://data.example.com/feed?apikey=qwertyuiop123456&s=1", "qwertyuiop"),
    "password value": ("password: Hunter2Hunter2!", "Hunter2Hunter2"),
    "secret in json": ('{"client_secret": "abcDEF123456"}', "abcDEF123456"),
}
KEPT = (
    "instrument_token=256265",
    "token: BANKNIFTY",
    "max_tokens=4096",
    "The NIFTY 50 rose 1.2% to 24310 today",
    "reliance_industries_quarterly_results_2026_Q3",
    "MyVeryLongClassNameForSomething1",
    "C:/Users/trader/AppData/Local/OpenAlgo/agent_workspaces/bot-3",
)


@pytest.mark.parametrize("shape", sorted(SECRET_SHAPES))
def test_every_common_key_shape_is_redacted(shape: str) -> None:
    value = SECRET_SHAPES[shape]

    assert value not in audit.redact_secrets(f"the key is {value} here")


@pytest.mark.parametrize("shape", sorted(NAMED_SHAPES))
def test_a_value_named_as_a_secret_is_redacted(shape: str) -> None:
    text, value = NAMED_SHAPES[shape]

    assert value not in audit.redact_secrets(text)


@pytest.mark.parametrize("text", KEPT)
def test_ordinary_text_is_kept(text: str) -> None:
    assert audit.redact_secrets(text) == text


def apply(state: MemoryState, action: str, **values: Any) -> memory.Written:
    return memory.applied(
        state, memory.Request(action=action, **values), today=TODAY, chat="Morning plan"
    )


def notes_of(*lines: str) -> MemoryState:
    return MemoryState(notes="\n".join(lines))


class TestTheNotes:
    def test_an_entry_is_one_dated_line_naming_its_chat(self) -> None:
        written = apply(MemoryState(), "append", text="Trades only  NIFTY\nweeklies.")

        assert written.state is not None
        assert written.state.notes == (
            '- 2026-12-07 · from chat "Morning plan" · Trades only NIFTY weeklies.'
        )
        assert written.reply == "Saved to your memory: Trades only NIFTY weeklies."

    def test_a_fact_that_ends_on_a_day_is_hidden_once_it_passes(self) -> None:
        written = apply(MemoryState(), "append", text="On leave", until="2026-12-10")
        assert written.state is not None
        line = written.state.notes

        assert line.endswith(" · until 2026-12-10")
        assert memory.visible(line, date(2026, 12, 10)) == line
        assert memory.visible(line, date(2026, 12, 11)) == ""

    @pytest.mark.parametrize(
        ("values", "says"),
        [
            ({"text": "  "}, "text is empty"),
            ({"text": "x" * (memory.MAX_ENTRY_CHARS + 1)}, "one fact per call"),
            ({"text": "On leave", "until": "next week"}, "YYYY-MM-DD"),
            ({"text": "On leave", "until": "2026-12-06"}, "already passed"),
        ],
    )
    def test_a_write_that_cannot_be_made_says_why(self, values: dict, says: str) -> None:
        with pytest.raises(memory.MemoryRefusal, match=says):
            apply(MemoryState(), "append", **values)

    def test_a_fact_already_kept_is_not_saved_twice(self) -> None:
        state = notes_of('- 2026-12-01 · from chat "x" · Risk per trade is 1 percent.')

        written = apply(state, "append", text="Risk per trade is  1 percent")

        assert written.state is None
        assert "already" in written.reply

    def test_a_changed_fact_strikes_the_old_entry_and_adds_the_new(self) -> None:
        state = notes_of("- 2026-12-01 · Risk per trade is 1 percent", "Prefers short answers")

        written = apply(
            state, "supersede", old_text="risk per trade", text="Risk per trade is 2 percent"
        )

        assert written.state is not None
        assert written.state.notes.splitlines() == [
            "- ~~2026-12-01 · Risk per trade is 1 percent~~ · superseded 2026-12-07",
            "Prefers short answers",
            '- 2026-12-07 · from chat "Morning plan" · Risk per trade is 2 percent',
        ]
        assert memory.visible(written.state.notes, TODAY).splitlines() == [
            "Prefers short answers",
            '- 2026-12-07 · from chat "Morning plan" · Risk per trade is 2 percent',
        ]

    def test_the_entry_to_change_must_be_named_exactly_once(self) -> None:
        state = notes_of("- 2026-12-01 · Likes NIFTY", "- 2026-12-02 · Likes NIFTY options")

        with pytest.raises(memory.MemoryRefusal, match="2 entries contain"):
            apply(state, "remove", old_text="likes nifty")
        with pytest.raises(memory.MemoryRefusal, match="No entry in your memory contains"):
            apply(state, "remove", old_text="BANKNIFTY")

    def test_forgetting_removes_whole_words_from_the_notes_and_the_archive(self) -> None:
        state = MemoryState(
            notes="- 2026-12-01 · Uses IST times\n- 2026-12-02 · Sees a dentist on Fridays",
            archive="- 2026-11-01 · IST is the timezone · moved 2026-12-01",
        )

        written = apply(state, "forget", text="ist")

        assert written.state is not None
        assert written.state.notes == "- 2026-12-02 · Sees a dentist on Fridays"
        assert written.state.archive == ""
        assert written.state.forgotten == "ist"
        assert written.reply.startswith("Forgot 2 entries naming 'ist'. A search of past chats")

    def test_forgetting_what_the_notes_do_not_hold_still_keeps_it_out_of_searches(self) -> None:
        state = notes_of("- 2026-12-01 · Likes NIFTY")

        written = apply(state, "forget", text="crypto")

        assert written.state is not None
        assert (written.state.notes, written.state.forgotten) == (state.notes, "crypto")
        assert written.summary == "Forgot no entries naming 'crypto'"
        assert apply(written.state, "forget", text="Crypto").state is None

    def test_every_write_keeps_what_was_forgotten(self) -> None:
        state = MemoryState(notes="- 2026-12-01 · Likes NIFTY", forgotten="old broker")

        written = apply(state, "append", text="Trades BANKNIFTY too")

        assert written.state is not None and written.state.forgotten == "old broker"

    def test_the_forgotten_list_is_capped(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(memory, "MAX_FORGOTTEN", 2)
        state = MemoryState(forgotten="one\ntwo")

        with pytest.raises(memory.MemoryRefusal, match="already keeps 2 forgotten phrases"):
            apply(state, "forget", text="three")

    def test_secrets_never_reach_the_notes(self) -> None:
        key = "a1" * 32
        written = apply(MemoryState(), "append", text=f"Their key is {key} and sk-{'x' * 20}")

        assert written.state is not None
        assert key not in written.state.notes
        assert "sk-xxxx" not in written.state.notes
        assert "«redacted 64 chars»" in written.state.notes

    def test_a_full_memory_moves_struck_then_expired_then_oldest_entries_out(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(memory, "MAX_LINES", 4)
        state = notes_of(
            "Written by hand",
            "- 2026-11-01 · Oldest live",
            "- ~~2026-11-02 · Old risk~~ · superseded 2026-11-03",
            "- 2026-11-04 · Short trip · until 2026-11-05",
        )

        first = apply(state, "append", text="New fact one")
        assert first.state is not None
        assert first.state.notes.splitlines()[1:] == [
            "- 2026-11-01 · Oldest live",
            "- 2026-11-04 · Short trip · until 2026-11-05",
            '- 2026-12-07 · from chat "Morning plan" · New fact one',
        ]
        second = apply(first.state, "append", text="New fact two")
        third = apply(second.state or MemoryState(), "append", text="New fact three")

        assert third.state is not None
        assert third.state.notes.splitlines() == [
            "Written by hand",
            '- 2026-12-07 · from chat "Morning plan" · New fact one',
            '- 2026-12-07 · from chat "Morning plan" · New fact two',
            '- 2026-12-07 · from chat "Morning plan" · New fact three',
        ]
        assert third.state.archive.splitlines() == [
            "- ~~2026-11-02 · Old risk~~ · superseded 2026-11-03 · moved 2026-12-07",
            "- 2026-11-04 · Short trip · until 2026-11-05 · moved 2026-12-07",
            "- 2026-11-01 · Oldest live · moved 2026-12-07",
        ]

    def test_lines_written_by_hand_are_never_moved(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(memory, "MAX_LINES", 2)

        with pytest.raises(memory.MemoryRefusal, match="full of lines the trader wrote by hand"):
            apply(notes_of("One by hand", "Two by hand"), "append", text="A new fact")


@pytest.mark.usefixtures("store")
class TestTheStore:
    def test_a_write_names_the_revision_it_was_made_from(self) -> None:
        first, error = agent_db.write_memory(
            USER, 3, notes_of("a"), expected_revision=0, actor="bot", summary="Saved: a"
        )
        assert error is None and first is not None and first.revision == 1

        stale, error = agent_db.write_memory(
            USER, 3, notes_of("b"), expected_revision=0, actor="bot", summary="Saved: b"
        )

        assert stale is None and error == agent_db.MEMORY_CHANGED
        assert agent_db.read_memory(USER, 3) == MemoryState(notes="a", revision=1)

    def test_each_bot_and_each_user_has_its_own(self) -> None:
        agent_db.write_memory(
            USER, 3, notes_of("three"), expected_revision=0, actor="bot", summary="s"
        )

        assert agent_db.read_memory(USER, 4) == MemoryState()
        assert agent_db.read_memory("someone-else", 3) == MemoryState()

    def test_undo_puts_back_the_latest_change_and_only_that(self) -> None:
        for revision, text in enumerate(("one", "two")):
            agent_db.write_memory(
                USER,
                3,
                MemoryState(notes=text, archive=f"archive {text}"),
                expected_revision=revision,
                actor="bot",
                summary=f"Saved: {text}",
            )
        latest, older = agent_db.memory_changes(USER, 3) or []
        assert [latest["summary"], older["summary"]] == ["Saved: two", "Saved: one"]

        refused, error = agent_db.undo_memory_change(USER, 3, older["id"], expected_revision=2)
        assert refused is None and error == agent_db.MEMORY_NOT_LATEST

        undone, error = agent_db.undo_memory_change(USER, 3, latest["id"], expected_revision=2)

        assert error is None
        assert undone == MemoryState(notes="one", archive="archive one", revision=3)
        (newest, *_rest) = agent_db.memory_changes(USER, 3) or []
        assert (newest["actor"], newest["summary"]) == ("undo", "Undid: Saved: two")

    def test_undoing_a_forget_brings_the_phrase_back_into_searches(self) -> None:
        agent_db.write_memory(USER, 3, notes_of("a"), expected_revision=0, actor="bot", summary="s")
        agent_db.write_memory(
            USER,
            3,
            MemoryState(notes="", forgotten="a"),
            expected_revision=1,
            actor="bot",
            summary="Forgot 1 entry naming 'a'",
        )
        (latest, *_rest) = agent_db.memory_changes(USER, 3) or []

        undone, error = agent_db.undo_memory_change(USER, 3, latest["id"], expected_revision=2)

        assert error is None and undone == MemoryState(notes="a", revision=3, forgotten="")

    def test_the_history_keeps_its_newest_rows(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(agent_db, "MEMORY_CHANGES_KEPT", 3)
        for revision in range(5):
            agent_db.write_memory(
                USER,
                3,
                notes_of(str(revision)),
                expected_revision=revision,
                actor="bot",
                summary=str(revision),
            )

        assert [row["summary"] for row in agent_db.memory_changes(USER, 3) or []] == ["4", "3", "2"]

    def test_deleting_a_bot_deletes_its_memory(self) -> None:
        bot = bot_tests.new_bot()
        agent_db.write_memory(
            USER, bot["id"], notes_of("x"), expected_revision=0, actor="bot", summary="s"
        )

        assert agent_db.delete_bot(bot["id"], USER) == (True, None)

        assert agent_db.read_memory(USER, bot["id"]) == MemoryState()
        assert agent_db.memory_changes(USER, bot["id"]) == []


def toolkit(**values: Any) -> MemoryToolkit:
    return MemoryToolkit(
        ToolContext(
            api_key="k", user_id=USER, conversation_id=values.pop("conversation_id", None), **values
        )
    )


@pytest.mark.usefixtures("store")
class TestTheTool:
    def test_it_saves_to_the_memory_of_the_chat_s_bot_and_names_the_chat(self) -> None:
        bot = bot_tests.new_bot()
        chat_id = bot_tests.conversation(bot_id=bot["id"])

        answer = toolkit(bot_id=bot["id"], conversation_id=chat_id).memory_update(
            "append", text="Trades only NIFTY weeklies"
        )

        assert "Saved to your memory" in answer
        state = agent_db.read_memory(USER, bot["id"])
        assert state is not None and state.notes.endswith(
            'from chat "t" · Trades only NIFTY weeklies'
        )
        (change,) = agent_db.memory_changes(USER, bot["id"]) or []
        assert (change["actor"], change["conversation_id"]) == ("bot", chat_id)

    def test_the_built_in_bot_has_a_memory_too(self) -> None:
        toolkit().memory_update("append", text="Prefers short answers")

        state = agent_db.read_memory(USER, memory.BUILTIN_BOT)
        assert state is not None and "Prefers short answers" in state.notes

    def test_an_unknown_action_is_sent_back_to_the_model(self) -> None:
        with pytest.raises(RetryAgentRun, match="'action' argument is invalid"):
            toolkit().memory_update("save", text="x")

    def test_a_refusal_says_nothing_was_saved(self) -> None:
        answer = toolkit().memory_update("supersede", old_text="nothing like it", text="x")

        assert "Not saved. No entry in your memory contains" in answer

    def test_a_write_that_lost_a_race_is_made_again(self, monkeypatch: pytest.MonkeyPatch) -> None:
        real = agent_db.write_memory
        calls: list[int] = []

        def first_loses(*args: Any, **kwargs: Any) -> Any:
            calls.append(1)
            if len(calls) == 1:
                return None, agent_db.MEMORY_CHANGED
            return real(*args, **kwargs)

        monkeypatch.setattr(agent_db, "write_memory", first_loses)

        assert "Saved" in toolkit().memory_update("append", text="Prefers short answers")
        assert len(calls) == 2

    def test_engines_are_offered_it(self) -> None:
        assert memory.TOOLKIT in engine_keys()


@pytest.mark.usefixtures("store")
class TestThePrompt:
    def test_the_notes_come_last_and_bring_their_own_budget(self) -> None:
        agent_db.write_memory(
            USER,
            0,
            notes_of(*[f"- 2026-12-01 · fact {n} " + "x" * 100 for n in range(150)]),
            expected_revision=0,
            actor="bot",
            summary="s",
        )
        notes = memory.notes_section(USER, None, today=TODAY)
        assert notes is not None
        platform = prompts.PromptSection(key="platform", title="P", body="p" * 1000)

        text = prompts.render_sections([platform, notes], max_chars=1100)

        assert text.startswith("P\n") and text.endswith("x" * 100)

    def test_no_notes_no_section(self) -> None:
        assert memory.notes_section(USER, None) is None

    def test_a_bot_without_the_memory_toolkit_is_taught_none_of_it(self, routes: Any) -> None:
        agent_db.write_memory(
            USER,
            0,
            notes_of("- 2026-12-01 · Likes NIFTY"),
            expected_revision=0,
            actor="bot",
            summary="s",
        )
        bot = bot_tests.new_bot(toolkits=["market"])

        bot_tests.chat(routes, bot_id=bot["id"])
        bot_tests.chat(routes)

        (_asked, without), (_asked2, built_in) = routes.built
        assert [section.key for section in without["extra_sections"]] == [bots.SECTION_KEY]
        assert [section.key for section in built_in["extra_sections"]] == [
            bots.SECTION_KEY,
            memory.RULES_KEY,
            memory.NOTES_KEY,
        ]
        assert "Likes NIFTY" in built_in["extra_sections"][2].body

    def test_a_turn_s_tools_know_its_bot(self, routes: Any) -> None:
        bot = bot_tests.new_bot()

        bot_tests.chat(routes, bot_id=bot["id"])

        (asked, _kwargs) = routes.built[0]
        assert asked.bot_id == bot["id"]


def call(
    routes: types.SimpleNamespace, method: str, path: str, body: Any = None
) -> tuple[int, Any]:
    return bot_tests.call(routes, method, path, body)


class TestTheRoutes:
    def test_the_trader_reads_and_edits_a_bot_s_memory(self, routes: Any) -> None:
        bot = bot_tests.new_bot()

        status, payload = call(routes, "get", f"/bots/{bot['id']}/memory")
        assert status == 200 and payload["data"]["revision"] == 0

        status, payload = call(
            routes, "put", f"/bots/{bot['id']}/memory", {"notes": "Swing trader\n", "revision": 0}
        )

        assert status == 200
        assert (
            payload["data"] | {"notes": "Swing trader", "revision": 1, "lines": 1}
            == payload["data"]
        )
        (change,) = agent_db.memory_changes(USER, bot["id"]) or []
        assert (change["actor"], change["summary"]) == ("person", "Edited by you")

    def test_the_trader_stops_forgetting_a_phrase(self, routes: Any) -> None:
        agent_db.write_memory(
            USER,
            memory.BUILTIN_BOT,
            MemoryState(notes="kept", forgotten="Ravi\nold broker"),
            expected_revision=0,
            actor="bot",
            summary="s",
        )

        status, payload = call(
            routes,
            "put",
            "/bots/builtin/memory",
            {"notes": "kept", "revision": 1, "forgotten": ["old broker"]},
        )

        assert status == 200 and payload["data"]["forgotten"] == ["old broker"]
        (change, *_rest) = agent_db.memory_changes(USER, memory.BUILTIN_BOT) or []
        assert change["summary"] == "Stopped forgetting 'Ravi'"

    def test_the_trader_cannot_add_to_what_is_forgotten(self, routes: Any) -> None:
        status, payload = call(
            routes, "put", "/bots/builtin/memory", {"notes": "", "revision": 0, "forgotten": ["x"]}
        )

        assert status == 400 and "only drop phrases" in payload["message"]

    def test_an_edit_made_from_an_old_copy_is_refused(self, routes: Any) -> None:
        call(routes, "put", "/bots/builtin/memory", {"notes": "a", "revision": 0})

        status, payload = call(routes, "put", "/bots/builtin/memory", {"notes": "b", "revision": 0})

        assert status == 409 and payload["message"] == agent_db.MEMORY_CHANGED

    def test_an_edit_over_the_size_cap_is_refused(self, routes: Any) -> None:
        status, payload = call(
            routes,
            "put",
            "/bots/builtin/memory",
            {"notes": "x" * (memory.MAX_BYTES + 1), "revision": 0},
        )

        assert status == 400 and "at most" in payload["message"]

    def test_the_latest_change_can_be_undone(self, routes: Any) -> None:
        call(routes, "put", "/bots/builtin/memory", {"notes": "a", "revision": 0})
        call(routes, "put", "/bots/builtin/memory", {"notes": "b", "revision": 1})
        status, payload = call(routes, "get", "/bots/builtin/memory/changes")
        latest = payload["data"][0]

        status, payload = call(
            routes, "post", f"/bots/builtin/memory/changes/{latest['id']}/undo", {"revision": 2}
        )

        assert status == 200 and payload["data"]["notes"] == "a"

    @pytest.mark.parametrize("ref", ["999", "abc"])
    def test_a_bot_that_is_not_the_trader_s_is_not_found(self, routes: Any, ref: str) -> None:
        assert call(routes, "get", f"/bots/{ref}/memory")[0] == 404

    def test_another_user_s_bot_is_not_found(self, routes: Any) -> None:
        other = bot_tests.new_bot(user=bot_tests.OTHER)

        assert call(routes, "get", f"/bots/{other['id']}/memory")[0] == 404
