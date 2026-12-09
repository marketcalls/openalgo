"""The inbox: a line for each turn nobody watched, and for each that could not start."""

from __future__ import annotations

import json
import threading
import types
from collections.abc import Iterator
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
import test_agent_bots as bot_tests
import test_agent_check_backs as check_back_tests
import test_agent_routines as routine_tests
from agent_engines_harness import agent_app, scratch_agent_db, signed_in

from blueprints import agent as agent_routes
from database import agent_db
from limiter import limiter
from services.agent import check_backs, events, inbox, live_turns, routines
from services.agent.unattended import TurnStart
from utils import stream_registry

pytestmark = pytest.mark.usefixtures("rollover_half_a_day_away")

USER = bot_tests.USER
OTHER = bot_tests.OTHER
NOW = check_back_tests.NOW
routes = bot_tests.routes
conversation = check_back_tests.conversation
wait_until = check_back_tests.wait_until


@pytest.fixture
def store(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[list[str]]:
    _session, cleanup = scratch_agent_db(monkeypatch, tmp_path)
    published: list[str] = []
    monkeypatch.setattr(events, "publish", lambda name, _payload=None: published.append(name))
    yield published
    cleanup()


def frame(payload: dict[str, Any]) -> str:
    return f"data: {json.dumps(payload)}\n\n"


@pytest.fixture
def unattended(monkeypatch: pytest.MonkeyPatch, store: list[str]) -> Iterator[Any]:
    """Unattended turns on a default API model that answer ``frames``."""
    monkeypatch.setattr(limiter, "enabled", False)
    monkeypatch.setattr(agent_routes, "_openalgo_api_key", lambda _username: "oa-test-key")
    monkeypatch.setattr(agent_routes.builder, "build_agent", lambda *_a, **_k: object())
    stream_registry._reset_for_tests()
    live_turns._reset_for_tests()
    frames: list[str] = [frame({"type": "token", "delta": "NIFTY is at 24,452."}), bot_tests.DONE]

    def stream_run(*_args: Any, **_kwargs: Any) -> Iterator[str]:
        yield from frames

    monkeypatch.setattr(agent_routes.agent_stream, "stream_run", stream_run)
    bot_tests.model_row("default-model")
    (model,) = agent_db.list_models()
    assert agent_db.record_model_test(model["id"], True) == (True, None)
    assert agent_db.set_default_model(model["id"]) == (True, None)
    app = agent_app()
    with app.app_context():
        yield types.SimpleNamespace(frames=frames, client=signed_in(app, USER))
    live_turns._reset_for_tests()
    stream_registry._reset_for_tests()


def lines(user: str = USER) -> list[dict[str, Any]]:
    listed = agent_db.inbox_of(user)
    assert listed is not None
    return listed.rows


def line(chat: int | None, *, user: str = USER, kind: str = "result") -> int:
    line_id = agent_db.add_inbox_line(
        user, None, chat, agent_db.NewInboxLine(kind, "check_back", "Look again", "Done.")
    )
    assert line_id is not None
    return line_id


class TestWords:
    @pytest.mark.parametrize(
        ("opening", "subject"),
        [
            (
                "[Routine] Morning scan, the run for 09:20 IST",
                "Morning scan, the run for 09:20 IST",
            ),
            ("[Watch] NIFTY (NSE_INDEX) is at 24,452.30", "NIFTY (NSE_INDEX) is at 24,452.30"),
            ("No marker here", "No marker here"),
        ],
    )
    def test_a_subject_is_the_opening_without_its_marker(self, opening: str, subject: str) -> None:
        assert inbox.subject_of(opening) == subject


class TestTurns:
    def test_a_turn_nobody_watched_leaves_what_it_answered(
        self, unattended: Any, store: list[str]
    ) -> None:
        chat = conversation()

        outcome = agent_routes.start_unattended_turn(
            USER, chat, "[Check back] Check-back set for 10:00: look again", {}, "check_back"
        )

        assert outcome == TurnStart(started=True)
        assert wait_until(lambda: bool(lines()))
        (row,) = lines()
        assert (row["kind"], row["origin"], row["conversation_id"]) == (
            "result",
            "check_back",
            chat,
        )
        assert row["subject"] == "Check-back set for 10:00: look again"
        assert row["text"] == "NIFTY is at 24,452."
        assert row["read_at"] is None
        assert wait_until(lambda: "agent_inbox" in store)

    def test_a_turn_that_found_a_connector_needing_a_sign_in_links_to_it(
        self, unattended: Any
    ) -> None:
        page = "/agent/config/connectors/custom/fal"
        card = {"key": "fal", "title": "Fal", "state": "needs_sign_in", "page": page}
        unattended.frames[1:1] = [
            frame({"type": "viz", "kind": "connector_sign_in", "spec": card, "title": "Fal"})
        ]
        chat = conversation()

        agent_routes.start_unattended_turn(USER, chat, "[Routine] Morning scan", {}, "routine")

        assert wait_until(lambda: bool(lines()))
        (row,) = lines()
        assert row["link"] == page

    def test_a_turn_that_waits_on_an_approval_says_so(self, unattended: Any) -> None:
        unattended.frames[1:1] = [frame({"type": "confirm", "run_id": "r1", "tools": []})]
        chat = conversation()

        agent_routes.start_unattended_turn(USER, chat, "[Routine] Buy the dip", {}, "routine")

        assert wait_until(lambda: bool(lines()))
        (row,) = lines()
        assert row["kind"] == "approval"
        assert row["text"].endswith(inbox.WAITS)

    def test_a_turn_the_trader_asked_for_leaves_none(self, unattended: Any) -> None:
        chat = conversation()

        response = unattended.client.post(
            f"{bot_tests.API}/chat/stream", json={"message": "Hello", "conversation_id": chat}
        )
        response.get_data()

        assert wait_until(lambda: not live_turns.busy(chat, USER))
        assert lines() == []


@pytest.mark.usefixtures("store")
class TestStartsThatFailed:
    def test_a_check_back_that_never_started_says_why(self) -> None:
        chat = conversation()
        check_back_tests.stored(chat, due=NOW - check_backs.LATE_LIMIT - timedelta(minutes=1))

        check_backs.run_due(check_back_tests.Starter(), NOW)

        (row,) = lines()
        assert (row["kind"], row["conversation_id"]) == ("failed", chat)
        assert row["text"].startswith("Missed: OpenAlgo was not running")

    def test_a_routine_run_that_could_not_start_says_why_with_no_chat(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(routines, "trading_day", lambda _day: True)
        routine_tests.made()

        routines.run_due(
            routine_tests.Starter(TurnStart(reason="No model is set up.")), routine_tests.NOW
        )

        (row,) = lines()
        assert (row["kind"], row["origin"], row["conversation_id"]) == ("failed", "routine", None)
        assert row["text"] == "No model is set up."
        assert row["subject"].startswith("Open check")


@pytest.mark.usefixtures("store")
class TestStore:
    def test_a_trader_keeps_only_the_newest_lines(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(agent_db, "INBOX_KEPT", 3)
        chat = conversation()
        made = [line(chat) for _ in range(5)]
        line(conversation(OTHER), user=OTHER)

        assert [row["id"] for row in lines()] == made[:1:-1]
        assert len(lines(OTHER)) == 1

    def test_deleting_the_chat_deletes_its_lines(self) -> None:
        chat = conversation()
        line(chat)
        line(None)

        assert agent_db.delete_conversation(chat, USER) == (True, None)

        assert [row["conversation_id"] for row in lines()] == [None]


@pytest.mark.usefixtures("store")
class TestRoutes:
    def test_the_inbox_lists_newest_first_with_the_unread_counted(self, routes: Any) -> None:
        chat = conversation()
        first, second = line(chat), line(chat, kind="approval")
        agent_db.read_inbox(USER, line_id=first)

        status, body = bot_tests.call(routes, "get", "/inbox")

        assert status == 200
        assert [row["id"] for row in body["data"]["rows"]] == [second, first]
        assert body["data"]["unread"] == 1

    def test_the_chats_with_an_unread_line_are_named_past_the_listed_lines(
        self, routes: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(agent_db, "INBOX_LISTED", 1)
        older, newer, read = conversation(), conversation(), conversation()
        line(older)
        agent_db.read_inbox(USER, line_id=line(read))
        line(newer)
        line(None)

        data = bot_tests.call(routes, "get", "/inbox")[1]["data"]

        assert [row["conversation_id"] for row in data["rows"]] == [None]
        assert (data["unread"], data["unread_chats"]) == (3, sorted([older, newer]))

    def test_deleting_a_chat_or_a_bot_tells_every_page_its_lines_went(
        self, routes: Any, store: list[str]
    ) -> None:
        bot = bot_tests.new_bot()
        chat, bot_chat = conversation(), conversation(bot_id=bot["id"])
        line(chat)
        agent_db.add_inbox_line(
            USER, bot["id"], bot_chat, agent_db.NewInboxLine("result", "routine", "Scan", "Done.")
        )
        store.clear()

        assert bot_tests.call(routes, "delete", f"/conversations/{chat}")[0] == 200
        assert events.INBOX in store
        store.clear()
        assert bot_tests.call(routes, "delete", f"/bots/{bot['id']}")[0] == 200
        assert events.INBOX in store
        assert lines() == []

    def test_opening_a_chat_reads_its_lines_and_no_other(self, routes: Any) -> None:
        chat, other_chat = conversation(), conversation()
        line(chat)
        line(other_chat)

        status, body = bot_tests.call(routes, "post", "/inbox/read", {"conversation_id": chat})

        assert (status, body["data"]["read"]) == (200, 1)
        assert bot_tests.call(routes, "get", "/inbox")[1]["data"]["unread"] == 1

    def test_reading_all_and_clearing_one(self, routes: Any) -> None:
        chat = conversation()
        kept, cleared = line(chat), line(chat)

        assert bot_tests.call(routes, "post", "/inbox/read", {})[1]["data"]["read"] == 2
        assert bot_tests.call(routes, "delete", f"/inbox/{cleared}")[0] == 200

        assert [row["id"] for row in lines()] == [kept]

    def test_an_id_that_is_not_one_is_refused(self, routes: Any) -> None:
        assert bot_tests.call(routes, "post", "/inbox/read", {"id": "7"})[0] == 400
        assert bot_tests.call(routes, "post", "/inbox/read", {"conversation_id": True})[0] == 400

    def test_another_trader_s_line_is_neither_read_nor_cleared(self, routes: Any) -> None:
        theirs = line(conversation(OTHER), user=OTHER)

        assert bot_tests.call(routes, "post", "/inbox/read", {"id": theirs})[1]["data"]["read"] == 0
        assert bot_tests.call(routes, "delete", f"/inbox/{theirs}")[0] == 404
        assert lines(OTHER)[0]["read_at"] is None


def test_a_line_stored_from_another_thread_is_listed(store: list[str]) -> None:
    chat = conversation()
    done = threading.Event()

    def leave() -> None:
        inbox.turn_ended(USER, chat, "watch", "[Watch] NIFTY at 24,452", paused=False, answer="")
        done.set()

    threading.Thread(target=leave).start()

    assert done.wait(5)
    (row,) = lines()
    assert (row["text"], row["subject"]) == (inbox.NO_ANSWER, "NIFTY at 24,452")


def test_a_line_can_point_at_a_page(store: list[str]) -> None:
    chat = conversation()
    page = "/agent/config/connectors/custom/fal"
    inbox.turn_ended(
        USER, chat, "watch", "[Watch] NIFTY", paused=False, answer="Fal needs a sign-in.", link=page
    )
    inbox.turn_ended(USER, chat, "watch", "[Watch] BANKNIFTY", paused=False, answer="Done.")

    assert sorted((row["subject"], row["link"]) for row in lines()) == [
        ("BANKNIFTY", None),
        ("NIFTY", page),
    ]
