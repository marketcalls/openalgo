"""The Inbox: what needs the trader, one source the chat, the Inbox and the chat apps read."""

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
from sqlalchemy import text

from blueprints import agent as agent_routes
from database import agent_db
from database.agent_db import ChannelAccount
from limiter import limiter
from services.agent import channels, chat_bridge, check_backs, events, inbox, live_turns, routines
from services.agent.engines import approvals
from services.agent.switches import Switch
from services.agent.unattended import ChannelResume, TurnStart
from utils import stream_registry

pytestmark = pytest.mark.usefixtures("rollover_half_a_day_away")

USER = bot_tests.USER
OTHER = bot_tests.OTHER
NOW = check_back_tests.NOW
API = bot_tests.API
DONE = bot_tests.DONE
conversation = check_back_tests.conversation
wait_until = check_back_tests.wait_until


@pytest.fixture
def store(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[list[str]]:
    _session, cleanup = scratch_agent_db(monkeypatch, tmp_path)
    published: list[str] = []
    monkeypatch.setattr(events, "publish", lambda name, _payload=None: published.append(name))
    yield published
    cleanup()


@pytest.fixture
def pings(monkeypatch: pytest.MonkeyPatch, store: list[str]) -> list[Any]:
    published: list[Any] = []
    monkeypatch.setattr(inbox, "bus", types.SimpleNamespace(publish=published.append))
    return published


def frame(payload: dict[str, Any]) -> str:
    return f"data: {json.dumps(payload)}\n\n"


CONFIRM = {
    "type": "confirm",
    "run_id": "r1",
    "session_id": "s1",
    "requirements": [
        {
            "id": "req-1",
            "tool_call_id": "call-1",
            "tool_name": "place_order",
            "args": {"symbol": "SBIN", "action": "BUY", "quantity": 1},
            "missing": [],
        }
    ],
}
QUESTION = {
    "type": "question",
    "id": "q1",
    "questions": [{"question": "Which expiry?", "options": [{"label": "Weekly"}]}],
}


@pytest.fixture
def turns(monkeypatch: pytest.MonkeyPatch, store: list[str], pings: list[Any]) -> Iterator[Any]:
    """Turns on a default API model that answer ``frames``, and resume on ``resumed``."""
    monkeypatch.setattr(limiter, "enabled", False)
    monkeypatch.setattr(agent_routes, "_openalgo_api_key", lambda _username: "oa-test-key")
    monkeypatch.setattr(agent_routes.builder, "build_agent", lambda *_a, **_k: object())
    stream_registry._reset_for_tests()
    live_turns._reset_for_tests()
    frames: list[str] = [frame({"type": "token", "delta": "NIFTY is at 24,452."}), DONE]
    resumed: list[dict[str, Any]] = []

    def stream_run(*_args: Any, **_kwargs: Any) -> Iterator[str]:
        yield from frames

    def stream_continue(*_args: Any, **kwargs: Any) -> Iterator[str]:
        resumed.append(kwargs)
        yield DONE

    monkeypatch.setattr(agent_routes.agent_stream, "stream_run", stream_run)
    monkeypatch.setattr(agent_routes.agent_stream, "stream_continue", stream_continue)
    bot_tests.model_row("default-model")
    (model,) = agent_db.list_models()
    assert agent_db.record_model_test(model["id"], True) == (True, None)
    assert agent_db.set_default_model(model["id"]) == (True, None)
    app = agent_app()
    with app.app_context():
        yield types.SimpleNamespace(
            frames=frames, resumed=resumed, client=signed_in(app, USER), pings=pings, app=app
        )
    live_turns._reset_for_tests()
    stream_registry._reset_for_tests()


def items(user: str = USER) -> list[dict[str, Any]]:
    listed = agent_db.inbox_of(user)
    assert listed is not None
    return listed.rows


def approval(
    chat: int, *, run_id: str = "paused", user: str = USER, missing: tuple[str, ...] = ()
) -> int:
    """An open approval of an API run paused on ``place_order``, as a turn's end opens it."""
    item_id = agent_db.open_inbox_item(
        user,
        None,
        chat,
        agent_db.NewInboxItem(
            kind="approval",
            origin="routine",
            subject="Buy the dip",
            text="Buy 1 SBIN.",
            card={
                "source": "api",
                "session_id": "session-1",
                "requirements": [
                    {
                        "id": "req-1",
                        "tool_call_id": "call-1",
                        "tool_name": "place_order",
                        "args": {"symbol": "SBIN"},
                        "missing": list(missing),
                    }
                ],
            },
            run_id=run_id,
        ),
    )
    assert item_id is not None
    return item_id


def failure(user: str = USER, routine_id: int = 7) -> int:
    item_id = agent_db.open_inbox_item(
        user,
        None,
        None,
        agent_db.NewInboxItem(
            kind="failed", origin="routine", subject="Scan", text="Missed.", routine_id=routine_id
        ),
    )
    assert item_id is not None
    return item_id


def call(turns: Any, method: str, path: str, body: Any = None) -> tuple[int, Any]:
    response = getattr(turns.client, method)(f"{API}{path}", json=body)
    data = response.get_json(silent=True)
    return response.status_code, data


def conversation_on(surface: str) -> int:
    """A conversation the trader asked on ``surface``: the Agent chat, or the Trading page's panel."""
    created, failure = agent_db.create_conversation(USER, title="t", surface=surface)
    assert created is not None, failure
    return int(created["id"])


def built_on(monkeypatch: pytest.MonkeyPatch) -> list[Any]:
    """The context of every agent the routes build from now."""
    contexts: list[Any] = []

    def build_agent(context: Any, *_args: Any, **_kwargs: Any) -> object:
        contexts.append(context)
        return object()

    monkeypatch.setattr(agent_routes.builder, "build_agent", build_agent)
    return contexts


def begun(monkeypatch: pytest.MonkeyPatch) -> list[live_turns.LiveTurn]:
    """Every live turn the routes begin from now."""
    turns: list[live_turns.LiveTurn] = []
    real = live_turns.begin

    def begin(*args: Any, **kwargs: Any) -> live_turns.LiveTurn:
        turn = real(*args, **kwargs)
        turns.append(turn)
        return turn

    monkeypatch.setattr(agent_routes.live_turns, "begin", begin)
    return turns


def unattended(chat: int, origin: str = "routine") -> None:
    started = agent_routes.start_unattended_turn(USER, chat, "[Routine] Buy the dip", {}, origin)
    assert started == TurnStart(started=True)
    assert wait_until(lambda: not live_turns.busy(chat, USER))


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


class TestWhatOpensAnItem:
    def test_a_turns_answer_never_lands_in_the_inbox(self, turns: Any, store: list[str]) -> None:
        chat = conversation()

        unattended(chat, "check_back")

        assert items() == []
        assert turns.pings == []

    def test_a_server_turn_that_paused_opens_one_approval_and_pings(self, turns: Any) -> None:
        turns.frames[1:1] = [frame(CONFIRM)]
        chat = conversation()

        unattended(chat)

        (item,) = items()
        assert (item["kind"], item["origin"], item["run_id"], item["state"]) == (
            "approval",
            "routine",
            "r1",
            "open",
        )
        (requirement,) = item["card"]["requirements"]
        assert (requirement["tool_call_id"], requirement["kind"]) == ("call-1", "order")
        assert "SBIN" in requirement["summary"]
        (ping,) = turns.pings
        assert (ping.kind, ping.origin, ping.username) == ("approval", "routine", USER)

    @pytest.mark.parametrize("surface", ["chat", "chart"])
    def test_a_turn_the_trader_asked_that_paused_opens_its_item_without_a_ping(
        self, turns: Any, surface: str
    ) -> None:
        turns.frames[1:1] = [frame(CONFIRM)]
        chat = conversation_on(surface)

        response = turns.client.post(
            f"{API}/chat/stream",
            json={"message": "Buy SBIN", "conversation_id": chat, "surface": surface},
        )
        response.get_data()
        assert wait_until(lambda: not live_turns.busy(chat, USER))

        (item,) = items()
        assert (item["kind"], item["origin"], item["subject"], item["surface"]) == (
            "approval",
            "chat",
            "Buy SBIN",
            surface,
        )
        assert turns.pings == []

    def test_a_question_asked_beside_the_chart_is_settled_by_writing_in_the_panel(
        self, turns: Any
    ) -> None:
        turns.frames[1:1] = [frame(QUESTION)]
        chat = conversation_on("chart")
        asking = {"message": "Sell a straddle", "conversation_id": chat, "surface": "chart"}
        turns.client.post(f"{API}/chat/stream", json=asking).get_data()
        assert wait_until(lambda: not live_turns.busy(chat, USER))
        (asked,) = items()
        assert (asked["kind"], asked["surface"]) == ("question", "chart")
        turns.frames[1:2] = []

        answer = {"message": "Weekly", "conversation_id": chat, "surface": "chart"}
        turns.client.post(f"{API}/chat/stream", json=answer).get_data()

        assert items() == []

    def test_a_question_card_opens_a_question_the_trader_settles_by_writing(
        self, turns: Any
    ) -> None:
        turns.frames[1:1] = [frame(QUESTION)]
        chat = conversation()
        unattended(chat)
        (asked,) = items()
        assert (asked["kind"], asked["text"]) == ("question", "Which expiry?")
        turns.frames[1:2] = []

        response = turns.client.post(
            f"{API}/chat/stream", json={"message": "Weekly", "conversation_id": chat}
        )
        response.get_data()

        assert items() == []
        settled = agent_db.get_inbox_item(USER, asked["id"])
        assert settled is not None
        assert (settled["settled_by"], settled["outcome"]) == ("trader", inbox.ANSWERED_IN_CHAT)

    def test_a_connector_waiting_for_a_sign_in_links_to_it_until_signed_in(
        self, turns: Any
    ) -> None:
        page = "/agent/config/connectors/custom/fal"
        card = {"key": "fal", "title": "Fal", "state": "needs_sign_in", "page": page}
        turns.frames[1:1] = [
            frame({"type": "viz", "kind": "connector_sign_in", "spec": card, "title": "Fal"})
        ]
        chat = conversation()
        unattended(chat)
        (item,) = items()
        assert (item["kind"], item["link"]) == ("sign_in", page)

        inbox.connector_signed_in(page)

        assert items() == []

    def test_a_request_a_routine_allows_on_its_own_pings_nobody(self, turns: Any) -> None:
        request = types.SimpleNamespace(
            request_id="rq_1",
            run_id="run-1",
            user_id=USER,
            conversation_id=conversation(),
            kind="order",
            tool="place_order",
            server=None,
            args={},
            summary="Buy 1 SBIN.",
            missing=(),
            paper=False,
            expires_at=1_900_000_000.0,
        )

        inbox.engine_request_opened(request)
        inbox.engine_request_ended(
            types.SimpleNamespace(request=request, allow=True, source=approvals.Source.ROUTINE)
        )

        assert items() == []
        assert turns.pings == []


@pytest.mark.usefixtures("store")
class TestFailures:
    def test_a_routine_that_keeps_failing_has_one_item_that_says_the_latest(
        self, pings: list[Any], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(routines, "trading_day", lambda _day: True)
        routine_id = routine_tests.made()

        inbox.routine_failed(USER, None, routine_id, "Open check", "No model is set up.", 1)
        inbox.routine_failed(USER, None, routine_id, "Open check", "The key expired.", 2)

        (item,) = items()
        assert (item["kind"], item["routine_id"], item["subject"]) == (
            "failed",
            routine_id,
            "Open check",
        )
        assert item["text"] == "It could not run (2 times in a row). The key expired."
        assert len(pings) == 1

    def test_a_run_that_could_not_start_opens_the_routines_item(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(routines, "trading_day", lambda _day: True)
        routine_tests.made()

        routines.run_due(
            routine_tests.Starter(TurnStart(reason="No model is set up.")), routine_tests.NOW
        )

        (item,) = items()
        assert (item["kind"], item["origin"], item["conversation_id"]) == (
            "failed",
            "routine",
            None,
        )
        assert item["text"].endswith("No model is set up.")

    def test_a_run_that_starts_settles_the_routines_failure(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(routines, "trading_day", lambda _day: True)
        routine_id = routine_tests.made()
        inbox.routine_failed(USER, None, routine_id, "Open check", "Missed.", 1)

        routines.run_due(routine_tests.Starter(), routine_tests.NOW)

        assert items() == []

    def test_a_deleted_routine_takes_its_items_with_it(self) -> None:
        routine_id = routine_tests.made()
        inbox.routine_failed(USER, None, routine_id, "Open check", "Missed.", 1)

        assert agent_db.delete_routine(routine_id, USER) == (True, None)
        inbox.routine_removed(routine_id)

        assert items() == []

    def test_a_deleted_routine_takes_its_runs_approvals_with_it(self) -> None:
        routine_id = routine_tests.made()
        run_chat = conversation()
        agent_db.mark_run_chat(run_chat, routine_id)
        approval(run_chat)
        inbox.engine_request_opened(
            types.SimpleNamespace(
                conversation_id=run_chat,
                user_id=USER,
                kind="order",
                tool="place_order",
                server=None,
                args={"symbol": "SBIN"},
                summary="Buy 1 SBIN.",
                missing=[],
                paper=False,
                run_id="engine-run",
                request_id="engine-request",
                expires_at=NOW.timestamp() + 600,
            )
        )
        assert len(items()) == 2

        assert agent_db.delete_routine(routine_id, USER) == (True, None)
        inbox.routine_removed(routine_id)

        assert items() == []

    def test_a_check_back_that_never_started_says_why_in_its_chat(self) -> None:
        chat = conversation()
        check_back_tests.stored(chat, due=NOW - check_backs.LATE_LIMIT - timedelta(minutes=1))

        check_backs.run_due(check_back_tests.Starter(), NOW)

        (item,) = items()
        assert (item["kind"], item["conversation_id"]) == ("failed", chat)
        assert item["text"].startswith("Missed: OpenAlgo was not running")

    def test_an_engine_switched_off_is_one_item_until_it_passes(self) -> None:
        inbox.engine_notice(USER, "claude", "Claude is off", "It failed.", "/agent/config")
        inbox.engine_notice(USER, "claude", "Claude is off", "It failed again.", "/agent/config")

        (item,) = items()
        assert (item["kind"], item["text"]) == ("engine", "It failed again.")

        inbox.engine_passed("claude")

        assert items() == []


@pytest.mark.usefixtures("store")
class TestTheGate:
    def test_another_traders_item_is_not_found(self) -> None:
        theirs = approval(conversation(OTHER), user=OTHER)

        with pytest.raises(inbox.Refused) as refused:
            inbox.check(USER, theirs)

        assert refused.value.status == 404

    def test_a_settled_item_is_refused_with_how_it_ended(self) -> None:
        item_id = approval(conversation())
        assert agent_db.settle_inbox_item(item_id, "restart", inbox.EXPIRED_AT_RESTART)

        with pytest.raises(inbox.Refused) as refused:
            inbox.check(USER, item_id)

        assert (refused.value.status, refused.value.message) == (409, inbox.EXPIRED_AT_RESTART)

    def test_a_call_that_lacks_an_argument_cannot_be_approved_but_can_be_rejected(self) -> None:
        chat = conversation()
        item_id = approval(chat, missing=("quantity",))

        with pytest.raises(inbox.Refused) as refused:
            inbox.check(USER, item_id, approve=True)
        with pytest.raises(inbox.Refused):
            inbox.claim_api(USER, "paused", chat, {"call-1": True})

        assert refused.value.status == 409
        assert "quantity" in refused.value.message
        assert inbox.claim_api(USER, "paused", chat, {"call-1": False}) == item_id

    def test_a_run_is_resumed_once(self) -> None:
        chat = conversation()
        item_id = approval(chat)

        assert inbox.claim_api(USER, "paused", chat, {"call-1": True}) == item_id
        with pytest.raises(inbox.Refused) as refused:
            inbox.claim_api(USER, "paused", chat, {"call-1": True})

        assert refused.value.status == 409

    def test_a_run_in_another_chat_is_not_found(self) -> None:
        approval(conversation())

        with pytest.raises(inbox.Refused) as refused:
            inbox.claim_api(USER, "paused", conversation(), {"call-1": True})

        assert refused.value.status == 404

    def test_a_pause_with_no_item_may_be_rejected_but_never_approved(self) -> None:
        chat = conversation()

        assert inbox.claim_api(USER, "nothing", chat, {"call-1": False}) is None
        with pytest.raises(inbox.Refused) as refused:
            inbox.claim_api(USER, "nothing", chat, {"call-1": True})

        assert refused.value.message == inbox.NOT_KEPT

    def test_an_unreadable_inbox_refuses(self, monkeypatch: pytest.MonkeyPatch) -> None:
        def unreadable(*_args: Any, **_kwargs: Any) -> Any:
            raise agent_db.InboxUnreadable("locked")

        monkeypatch.setattr(agent_db, "inbox_item_of", unreadable)

        with pytest.raises(inbox.Refused) as refused:
            inbox.claim_api(USER, "paused", conversation(), {"call-1": False})

        assert refused.value.status == 503

    def test_an_approval_must_be_answered_not_dismissed(self) -> None:
        item_id = approval(conversation())

        with pytest.raises(inbox.Refused) as refused:
            inbox.dismiss(USER, item_id)

        assert refused.value.message == inbox.MUST_ANSWER
        inbox.dismiss(USER, failure())
        assert [item["id"] for item in items()] == [item_id]

    def test_writing_in_the_chat_passes_a_paused_call_by(self) -> None:
        chat = conversation()
        item_id = approval(chat)

        inbox.trader_wrote(USER, chat)

        settled = agent_db.get_inbox_item(USER, item_id)
        assert settled is not None
        assert (settled["state"], settled["outcome"]) == ("settled", inbox.WROTE_PAST)


class TestEngineRequests:
    @pytest.fixture
    def parked(self, store: list[str]) -> Iterator[Any]:
        approvals.reset_state()
        decided: list[Any] = []
        asker = approvals.Asker(
            session_id="b1",
            run_id="er1",
            user_id=USER,
            conversation_id=conversation(),
            engine_kind="claude",
        )
        ask = approvals.Ask(
            kind=approvals.RequestKind.ORDER,
            tool="place_order",
            server=None,
            args={"symbol": "SBIN", "action": "BUY", "quantity": 1},
            summary="Buy 1 SBIN.",
            missing=(),
        )
        request = approvals.open_request(asker, ask, decided.append)
        inbox.engine_request_opened(request)
        yield types.SimpleNamespace(request=request, decided=decided)
        approvals.reset_state()

    def test_the_request_opens_an_item_with_its_card(self, parked: Any) -> None:
        (item,) = items()
        assert (item["kind"], item["request_id"], item["card"]["source"]) == (
            "approval",
            parked.request.request_id,
            "engine",
        )
        assert item["expires_at"] is not None

    def test_an_answer_settles_it_once(self, parked: Any) -> None:
        request = parked.request

        inbox.answer_engine(USER, request.run_id, request.request_id, allow=True)
        with pytest.raises(inbox.Refused) as refused:
            inbox.answer_engine(USER, request.run_id, request.request_id, allow=True)

        assert refused.value.status == 409
        assert [decision.allow for decision in parked.decided] == [True]
        assert items() == []

    def test_an_expiry_or_the_turns_end_settles_it(self, parked: Any) -> None:
        (decision,) = approvals.expire_due(now=parked.request.deadline + 1)

        inbox.engine_request_ended(decision)

        settled = agent_db.inbox_item_of(USER, request_id=parked.request.request_id)
        assert settled is not None
        assert (settled["state"], settled["settled_by"]) == ("settled", "timeout")
        with pytest.raises(inbox.Refused):
            inbox.answer_engine(USER, "er1", parked.request.request_id, allow=False)

    def test_a_request_of_another_run_is_not_found(self, parked: Any) -> None:
        with pytest.raises(inbox.Refused) as refused:
            inbox.answer_engine(USER, "other-run", parked.request.request_id, allow=True)

        assert refused.value.status == 404
        assert parked.decided == []

    def test_a_request_whose_item_was_not_kept_is_never_approved(self, store: list[str]) -> None:
        approvals.reset_state()
        asker = approvals.Asker("b1", "er2", USER, conversation(), "claude")
        ask = approvals.Ask(approvals.RequestKind.ORDER, "place_order", None, {}, "Buy.", ())
        request = approvals.open_request(asker, ask, lambda _decision: None)

        with pytest.raises(inbox.Refused) as refused:
            inbox.answer_engine(USER, "er2", request.request_id, allow=True)
        inbox.answer_engine(USER, "er2", request.request_id, allow=False)

        assert refused.value.message == inbox.NOT_KEPT
        approvals.reset_state()

    def test_a_ping_is_only_for_an_item_still_open_from_a_server_turn(
        self, parked: Any, pings: list[Any]
    ) -> None:
        inbox.ping_request(USER, parked.request.request_id)
        assert pings == []

        agent_db.settle_inbox_items("resolved", user_id=USER)
        inbox.ping_request(USER, parked.request.request_id)
        assert pings == []


#: How long a turn held at its card waits for the press; never reached when the press comes.
PRESS_S = 30


@pytest.fixture
def held_at_the_card(monkeypatch: pytest.MonkeyPatch) -> threading.Event:
    """Hold each turn just after its ``confirm`` frame reaches its followers, until set.

    That is the moment a chat app or the page shows the card: a press made then
    comes before anything the turn does after its last frame.
    """
    pressed = threading.Event()
    real = live_turns.LiveTurn.append

    def append(turn: live_turns.LiveTurn, chunk: str) -> None:
        real(turn, chunk)
        if json.loads(chunk.removeprefix("data: ")).get("type") == "confirm":
            pressed.wait(PRESS_S)

    monkeypatch.setattr(live_turns.LiveTurn, "append", append)
    return pressed


def paired_link(kind: str) -> dict[str, Any]:
    account = ChannelAccount(kind, "5550001", "5550001", "@trader")
    assert channels.pair(account, channels.new_code(USER, kind).text).user_id == USER
    link = agent_db.channel_link(kind, "5550001", "5550001")
    assert link is not None and link.get("enabled") is True
    return link


class Pressing:
    """A chat app whose trader presses Approve the moment a card arrives."""

    def __init__(self, link: dict[str, Any], pressed: threading.Event) -> None:
        self.link, self.pressed = link, pressed
        self.answers: list[str] = []

    def say(self, text: str) -> None:
        pass

    def working(self) -> None:
        pass

    def show(self, media: Any) -> bool:
        return False

    def ask(self, text: str, token: str, can_approve: bool, can_save: bool = False) -> None:
        try:
            self.answers.append(chat_bridge.decide(self.link, token, True, self))
        finally:
            self.pressed.set()


class TestApprovedTheMomentItsCardShows:
    @pytest.mark.parametrize("kind", ["telegram", "whatsapp"])
    def test_a_chat_app_approve_pressed_as_the_card_arrives_resumes_the_run_once(
        self,
        turns: Any,
        monkeypatch: pytest.MonkeyPatch,
        held_at_the_card: threading.Event,
        kind: str,
    ) -> None:
        turns.frames[1:1] = [frame(CONFIRM)]
        chat = conversation()
        monkeypatch.setattr(
            chat_bridge,
            "_connection",
            chat_bridge._Connection(
                turns.app, agent_routes.start_channel_turn, agent_routes.start_channel_resume
            ),
        )
        app = Pressing(paired_link(kind), held_at_the_card)

        followed = agent_routes.start_channel_turn(USER, chat, "Buy 1 SBIN", True)
        chat_bridge.follow(followed, app, chat_bridge.Turn(USER, chat, True))

        assert app.answers == [chat_bridge.APPROVED]
        assert wait_until(lambda: not live_turns.busy(chat, USER))
        (resumed,) = turns.resumed
        assert (resumed["run_id"], resumed["decisions"]) == ("r1", {"call-1": True})
        assert items() == []

    @pytest.mark.parametrize("card", [CONFIRM, QUESTION])
    def test_a_turn_waits_on_the_trader_from_the_moment_its_answer_is_stored(
        self, turns: Any, monkeypatch: pytest.MonkeyPatch, card: dict[str, Any]
    ) -> None:
        turns.frames[1:1] = [frame(card)]
        chat = conversation()
        awaited: list[bool] = []
        real = live_turns.LiveTurn.mark_answered

        def mark_answered(turn: live_turns.LiveTurn, **kwargs: Any) -> None:
            real(turn, **kwargs)
            if not awaited:
                awaited.append(agent_routes._answer_awaited(chat, USER))

        monkeypatch.setattr(live_turns.LiveTurn, "mark_answered", mark_answered)

        turns.client.post(
            f"{API}/chat/stream", json={"message": "Buy 1 SBIN", "conversation_id": chat}
        ).get_data()

        assert awaited == [True]

    def test_a_card_held_back_still_goes_out_when_the_stream_fails_after_it(
        self, turns: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        chat = conversation()

        def stream_run(*_args: Any, **_kwargs: Any) -> Iterator[str]:
            yield frame(CONFIRM)
            raise RuntimeError("the stream broke after its card")

        monkeypatch.setattr(agent_routes.agent_stream, "stream_run", stream_run)

        body = turns.client.post(
            f"{API}/chat/stream", json={"message": "Buy 1 SBIN", "conversation_id": chat}
        ).get_data(as_text=True)

        assert '"type": "confirm"' in body
        assert [item["run_id"] for item in items()] == ["r1"]

    def test_the_page_approving_as_the_card_shows_resumes_the_run_once(
        self, turns: Any, held_at_the_card: threading.Event
    ) -> None:
        turns.frames[1:1] = [frame(CONFIRM)]
        chat = conversation()
        pressing = signed_in(turns.app, USER)
        answered: list[int] = []

        asked = turns.client.post(
            f"{API}/chat/stream",
            json={"message": "Buy 1 SBIN", "conversation_id": chat},
            buffered=False,
        )
        for chunk in asked.response:
            if b'"type": "confirm"' in chunk and not answered:
                approved = pressing.post(
                    f"{API}/chat/confirm",
                    json={
                        "run_id": "r1",
                        "session_id": "s1",
                        "conversation_id": chat,
                        "decisions": [{"id": "call-1", "approved": True, "tool": "place_order"}],
                    },
                )
                approved.get_data()
                answered.append(approved.status_code)
                held_at_the_card.set()

        assert answered == [200]
        assert wait_until(lambda: not live_turns.busy(chat, USER))
        (resumed,) = turns.resumed
        assert (resumed["run_id"], resumed["decisions"]) == ("r1", {"call-1": True})
        assert items() == []

    def test_the_inbox_holds_the_approval_as_soon_as_its_card_shows(
        self, turns: Any, held_at_the_card: threading.Event
    ) -> None:
        turns.frames[1:1] = [frame(CONFIRM)]
        chat = conversation()
        answering = signed_in(turns.app, USER)
        answered: list[int] = []

        asked = turns.client.post(
            f"{API}/chat/stream",
            json={"message": "Buy 1 SBIN", "conversation_id": chat},
            buffered=False,
        )
        for chunk in asked.response:
            if b'"type": "confirm"' in chunk and not answered:
                listed = [item["id"] for item in items() if item["run_id"] == "r1"]
                for item_id in listed:
                    response = answering.post(
                        f"{API}/inbox/{item_id}/answer", json={"decision": "approve"}
                    )
                    answered.append(response.status_code)
                answered.append(len(listed))
                held_at_the_card.set()

        assert answered == [200, 1]
        assert wait_until(lambda: not live_turns.busy(chat, USER))
        (resumed,) = turns.resumed
        assert resumed["decisions"] == {"call-1": True}
        assert items() == []


class TestRoutes:
    def test_the_list_is_what_is_open_and_its_count(self, turns: Any) -> None:
        chat = conversation()
        first, second = approval(chat, run_id="a"), approval(chat, run_id="b")
        settled = failure()
        assert agent_db.settle_inbox_item(settled, "dismissed")
        approval(conversation(OTHER), user=OTHER)

        status, body = call(turns, "get", "/inbox")

        assert status == 200
        assert [row["id"] for row in body["data"]["rows"]] == [second, first]
        assert body["data"]["count"] == 2

    def test_approving_from_the_inbox_resumes_the_run_once(self, turns: Any) -> None:
        chat = conversation()
        agent_db.add_message(chat, "user", "Buy SBIN")
        item_id = approval(chat)

        status, body = call(turns, "post", f"/inbox/{item_id}/answer", {"decision": "approve"})
        again = call(turns, "post", f"/inbox/{item_id}/answer", {"decision": "approve"})

        assert (status, body["data"]["settled"]) == (200, True), body
        assert wait_until(lambda: not live_turns.busy(chat, USER))
        (resumed,) = turns.resumed
        assert (resumed["run_id"], resumed["decisions"]) == ("paused", {"call-1": True})
        assert again[0] == 409
        assert items() == []

    def test_a_trading_panel_pause_approved_in_the_inbox_resumes_on_the_chart_unfollowed(
        self, turns: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        chat = conversation_on("chart")
        agent_db.add_message(chat, "user", "Buy SBIN")
        item_id = approval(chat)
        contexts, live = built_on(monkeypatch), begun(monkeypatch)

        status, body = call(turns, "post", f"/inbox/{item_id}/answer", {"decision": "approve"})

        assert (status, body["data"]["conversation_id"]) == (200, chat), body
        assert wait_until(lambda: not live_turns.busy(chat, USER))
        (resumed,) = turns.resumed
        assert resumed["decisions"] == {"call-1": True}
        assert [context.surface for context in contexts] == ["chart"]
        assert [turn.keep_unwatched for turn in live] == [True]
        assert items() == []

    @pytest.mark.parametrize("answered", ["app", "inbox"])
    def test_a_chat_app_turn_with_orders_off_resumes_naming_the_apps_switch(
        self, turns: Any, monkeypatch: pytest.MonkeyPatch, answered: str
    ) -> None:
        turns.frames[1:1] = [frame(CONFIRM)]
        chat = conversation()
        asked = agent_routes.start_channel_turn(USER, chat, "Buy 1 SBIN", False)
        assert asked.frames is not None
        list(asked.frames)
        assert wait_until(lambda: not live_turns.busy(chat, USER))
        (item,) = items()
        contexts = built_on(monkeypatch)

        if answered == "app":
            resume = ChannelResume("r1", "s1", (("call-1", "place_order"),), True)
            followed = agent_routes.start_channel_resume(USER, chat, resume, False)
            assert followed.frames is not None
            list(followed.frames)
        else:
            status, body = call(
                turns, "post", f"/inbox/{item['id']}/answer", {"decision": "approve"}
            )
            assert status == 200, body
        assert wait_until(lambda: not live_turns.busy(chat, USER))

        (resumed,) = contexts
        assert Switch.CHAT_APP_TRADING.value in resumed.switches_off
        assert resumed.trading_enabled is False

    def test_only_known_switches_come_back_off_a_stored_turn(self) -> None:
        notice = {
            "type": agent_routes.RUN_OPTIONS_NOTICE,
            "switches_off": ["chat_app_trading", "everything", 3, {"trading": True}],
        }

        stored = agent_routes._run_options_of({"notices": [notice]})

        assert stored.switches_off == {Switch.CHAT_APP_TRADING.value}

    def test_a_question_keeps_the_trading_switch_its_turn_asked_with(self, turns: Any) -> None:
        turns.frames[1:1] = [frame(QUESTION)]
        chat = conversation()
        started = agent_routes.start_unattended_turn(
            USER, chat, "[Routine] Buy the dip", {"trading_enabled": True}, "routine"
        )
        assert started == TurnStart(started=True)
        assert wait_until(lambda: not live_turns.busy(chat, USER))

        (asked,) = items()

        assert asked["card"]["trading"] is True

    @pytest.mark.parametrize(
        ("card", "asked", "runs"),
        [
            (None, True, False),
            ({"trading": False}, True, False),
            ({"trading": True}, True, True),
            ({"trading": True}, False, False),
        ],
    )
    def test_an_answer_trades_only_when_its_question_s_turn_did(
        self,
        turns: Any,
        monkeypatch: pytest.MonkeyPatch,
        card: dict[str, Any] | None,
        asked: bool,
        runs: bool,
    ) -> None:
        chat = conversation()
        item_id = agent_db.open_inbox_item(
            USER,
            None,
            chat,
            agent_db.NewInboxItem(
                kind="question", origin="chat", subject="S", text="Which?", card=card
            ),
        )
        queued: list[dict[str, Any]] = []
        queue = agent_db.queue_message

        def queue_message(*args: Any) -> Any:
            queued.append(dict(args[3]))
            return queue(*args)

        monkeypatch.setattr(agent_db, "queue_message", queue_message)

        status, body = call(
            turns,
            "post",
            f"/inbox/{item_id}/answer",
            {"text": "A: Weekly", "trading_enabled": asked},
        )

        assert status == 200, body
        assert queued == [{"trading_enabled": runs, "surface": "chat"}]
        assert wait_until(lambda: not live_turns.busy(chat, USER))

    @pytest.mark.parametrize("trading", ["yes", 1])
    def test_an_answer_with_a_trading_switch_that_is_not_true_or_false_is_refused(
        self, turns: Any, trading: Any
    ) -> None:
        chat = conversation()
        item_id = agent_db.open_inbox_item(
            USER,
            None,
            chat,
            agent_db.NewInboxItem(kind="question", origin="chat", subject="S", text="Which?"),
        )

        status, _body = call(
            turns,
            "post",
            f"/inbox/{item_id}/answer",
            {"text": "A: Weekly", "trading_enabled": trading},
        )

        assert status == 400
        assert len(items()) == 1

    def test_a_trading_panel_question_answered_in_the_inbox_runs_on_the_chart_unfollowed(
        self, turns: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        chat = conversation_on("chart")
        item_id = agent_db.open_inbox_item(
            USER,
            None,
            chat,
            agent_db.NewInboxItem(
                kind="question", origin="chat", subject="Straddle", text="Which expiry?"
            ),
        )
        contexts, live = built_on(monkeypatch), begun(monkeypatch)

        status, body = call(turns, "post", f"/inbox/{item_id}/answer", {"text": "A: Weekly"})

        assert status == 200, body
        assert wait_until(lambda: not live_turns.busy(chat, USER))
        assert [context.surface for context in contexts] == ["chart"]
        assert [turn.keep_unwatched for turn in live] == [True]
        said = [row for row in agent_db.list_messages(chat) if row["role"] == "user"]
        assert said[-1]["content"] == "A: Weekly"

    def test_the_list_says_where_each_item_is_answered(self, turns: Any) -> None:
        on_chat, on_chart = (
            approval(conversation_on("chat"), run_id="a"),
            approval(conversation_on("chart"), run_id="b"),
        )
        away = failure()

        status, body = call(turns, "get", "/inbox")

        assert status == 200
        where = {row["id"]: row["surface"] for row in body["data"]["rows"]}
        assert where == {on_chat: "chat", on_chart: "chart", away: None}

    def test_the_chats_confirm_and_the_inbox_share_one_gate(self, turns: Any) -> None:
        chat = conversation()
        agent_db.add_message(chat, "user", "Buy SBIN")
        item_id = approval(chat)
        assert inbox.claim_api(USER, "paused", chat, {"call-1": True}) == item_id

        response = turns.client.post(
            f"{API}/chat/confirm",
            json={
                "conversation_id": chat,
                "run_id": "paused",
                "session_id": "session-1",
                "decisions": {"call-1": True},
            },
        )

        assert response.status_code == 409
        assert turns.resumed == []

    def test_a_resume_that_cannot_start_opens_the_item_again(
        self, turns: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        chat = conversation()
        agent_db.add_message(chat, "user", "Buy SBIN")
        item_id = approval(chat)

        def broken(*_args: Any, **_kwargs: Any) -> Any:
            raise RuntimeError("no stream")

        monkeypatch.setattr(agent_routes, "_stream_response", broken)
        with pytest.raises(RuntimeError):
            call(turns, "post", f"/inbox/{item_id}/answer", {"decision": "approve"})

        assert [item["id"] for item in items()] == [item_id]

    def test_an_answer_to_a_question_is_sent_as_the_traders_next_message(self, turns: Any) -> None:
        chat = conversation()
        item_id = agent_db.open_inbox_item(
            USER,
            None,
            chat,
            agent_db.NewInboxItem(
                kind="question",
                origin="routine",
                subject="Scan",
                text="Which expiry?",
                card={"questions": [{"question": "Which expiry?", "options": []}]},
            ),
        )

        status, body = call(
            turns, "post", f"/inbox/{item_id}/answer", {"text": "Q: Which expiry?\nA: Weekly"}
        )

        assert status == 200, body
        assert wait_until(lambda: not live_turns.busy(chat, USER))
        said = [row for row in agent_db.list_messages(chat) if row["role"] == "user"]
        assert said[-1]["content"] == "Q: Which expiry?\nA: Weekly"
        assert said[-1]["origin"] is None
        assert items() == []

    def test_a_bad_answer_is_refused(self, turns: Any) -> None:
        item_id = approval(conversation())

        assert call(turns, "post", f"/inbox/{item_id}/answer", {"decision": "yes"})[0] == 400
        assert call(turns, "post", f"/inbox/{item_id}/answer", {"note": 3})[0] == 400
        assert call(turns, "post", f"/inbox/{failure()}/answer", {"text": "ok"})[0] == 409
        assert call(turns, "post", "/inbox/999/answer", {"decision": "approve"})[0] == 404

    def test_dismissing_and_another_traders_item(self, turns: Any) -> None:
        mine, theirs = failure(), failure(OTHER)

        assert call(turns, "delete", f"/inbox/{mine}")[0] == 200
        assert call(turns, "delete", f"/inbox/{mine}")[0] == 409
        assert call(turns, "delete", f"/inbox/{theirs}")[0] == 404
        assert len(items(OTHER)) == 1

    def test_a_chat_lists_its_open_items_for_its_cards(self, turns: Any) -> None:
        chat = conversation()
        item_id = approval(chat)
        approval(conversation(), run_id="elsewhere")

        status, body = call(turns, "get", f"/conversations/{chat}")

        assert status == 200
        assert [item["id"] for item in body["open_requests"]] == [item_id]


class TestAPanelChat:
    """A chat opened beside the chart, stored as the built-in bot's chat opened on trading."""

    @staticmethod
    def asked_on(chat: int, surface: str, message: str = "Buy SBIN") -> None:
        notices = agent_routes._run_options_notice(None, [], True, surface=surface)
        agent_db.add_message(chat, "user", message, notices=notices)

    def test_it_is_stored_as_a_chat_and_listed_on_the_chart(self, turns: Any) -> None:
        chat = conversation_on("chart")
        approval(chat)

        row = agent_db.get_conversation(chat, USER)
        status, body = call(turns, "get", "/inbox")

        assert row is not None
        assert (row.surface, row.opened_on) == ("chat", agent_db.OPENED_ON_TRADING)
        assert agent_routes._surface_of_chat(chat, USER) == "chart"
        assert status == 200
        assert [item["surface"] for item in body["data"]["rows"]] == ["chart"]

    def test_a_turn_records_the_surface_it_was_asked_on(self, turns: Any) -> None:
        chat = conversation_on("chart")
        asking = {"message": "Levels?", "conversation_id": chat, "surface": "chart"}

        turns.client.post(f"{API}/chat/stream", json=asking).get_data()

        assert wait_until(lambda: not live_turns.busy(chat, USER))
        (said,) = [row for row in agent_db.list_messages(chat) if row["role"] == "user"]
        options = [n for n in said["notices"] if n["type"] == agent_routes.RUN_OPTIONS_NOTICE]
        assert [entry.get("surface") for entry in options] == ["chart"]

    @pytest.mark.parametrize("surface", ["chat", "chart"])
    def test_an_approval_resumes_on_the_surface_its_turn_was_asked_on(
        self, turns: Any, monkeypatch: pytest.MonkeyPatch, surface: str
    ) -> None:
        chat = conversation_on("chart")
        self.asked_on(chat, surface)
        item_id = approval(chat)
        contexts = built_on(monkeypatch)

        status, body = call(turns, "post", f"/inbox/{item_id}/answer", {"decision": "approve"})

        assert status == 200, body
        assert wait_until(lambda: not live_turns.busy(chat, USER))
        assert [context.surface for context in contexts] == [surface]

    @pytest.mark.parametrize(("asked", "later"), [("chart", "chat"), ("chat", "chart")])
    def test_an_approval_resumes_on_its_own_turn_s_surface_after_a_later_question(
        self, turns: Any, monkeypatch: pytest.MonkeyPatch, asked: str, later: str
    ) -> None:
        chat = conversation_on("chart")
        self.asked_on(chat, asked, "Buy SBIN")
        item_id = inbox.approval_paused(
            USER,
            chat,
            "chat",
            "Buy SBIN",
            {
                "run_id": "paused",
                "session_id": "session-1",
                "requirements": [
                    {"id": "req-1", "tool_call_id": "call-1", "tool_name": "place_order"}
                ],
            },
        )
        self.asked_on(chat, later, "And NIFTY?")
        contexts = built_on(monkeypatch)

        status, body = call(turns, "post", f"/inbox/{item_id}/answer", {"decision": "approve"})

        assert status == 200, body
        assert wait_until(lambda: not live_turns.busy(chat, USER))
        assert [context.surface for context in contexts] == [asked]

    def test_a_resumed_run_that_pauses_again_resumes_with_the_question_that_started_it(
        self, turns: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        chat = conversation_on("chart")
        asked = agent_routes._run_options_notice(
            "high",
            [],
            False,
            paper=True,
            switches_off=frozenset({"connectors"}),
            surface="chart",
        )
        agent_db.add_message(chat, "user", "Buy SBIN then INFY", notices=asked)
        paused = {
            "run_id": "run-1",
            "session_id": "session-1",
            "requirements": [{"id": "req-1", "tool_call_id": "call-1", "tool_name": "place_order"}],
        }
        inbox.turn_ended(USER, chat, None, "", inbox.TurnLeft(confirm=paused))
        first = agent_db.inbox_item_of(USER, run_id="run-1")
        assert first is not None
        assert agent_db.settle_inbox_item(int(first["id"]), "trader", "approved")
        later = agent_routes._run_options_notice("low", [], True, surface="chat")
        agent_db.add_message(chat, "user", "And NIFTY?", notices=later)
        again = {**paused, "requirements": [{"id": "req-2", "tool_call_id": "call-2"}]}
        inbox.turn_ended(USER, chat, None, "", inbox.TurnLeft(confirm=again))
        second = agent_db.inbox_item_of(USER, run_id="run-1")
        assert second is not None and second["id"] != first["id"]
        built: list[tuple[Any, Any]] = []

        def build_agent(context: Any, *_args: Any, **kwargs: Any) -> object:
            built.append((context, kwargs.get("reasoning_effort")))
            return object()

        monkeypatch.setattr(agent_routes.builder, "build_agent", build_agent)

        status, body = call(turns, "post", f"/inbox/{second['id']}/answer", {"decision": "approve"})

        assert status == 200, body
        assert wait_until(lambda: not live_turns.busy(chat, USER))
        [(context, effort)] = built
        assert (context.surface, context.paper, context.web_search_enabled, effort) == (
            "chart",
            True,
            False,
            "high",
        )
        assert "connectors" in context.switches_off

    def test_a_question_a_resumed_run_asks_keeps_the_question_that_started_the_run(
        self, turns: Any
    ) -> None:
        chat = conversation_on("chart")
        self.asked_on(chat, "chart", "Buy SBIN then INFY")
        paused = {"run_id": "run-1", "session_id": "session-1", "requirements": [{"id": "r"}]}
        inbox.turn_ended(USER, chat, None, "", inbox.TurnLeft(confirm=paused))
        first = agent_db.inbox_item_of(USER, run_id="run-1")
        assert first is not None
        self.asked_on(chat, "chat", "And NIFTY?")
        asked = {"id": "q-1", "questions": [{"question": "Which expiry?"}]}

        inbox.turn_ended(USER, chat, None, "", inbox.TurnLeft(questions=[asked], run_id="run-1"))

        question = agent_db.inbox_item_of(USER, request_id="q-1")
        assert question is not None
        assert question["card"]["question_id"] == first["card"]["question_id"]

    @pytest.mark.parametrize(("asked", "later"), [("chart", "chat"), ("chat", "chart")])
    def test_an_answer_runs_on_its_own_turn_s_surface_after_a_later_question(
        self, turns: Any, monkeypatch: pytest.MonkeyPatch, asked: str, later: str
    ) -> None:
        chat = conversation_on("chart")
        self.asked_on(chat, asked, "Sell a straddle")
        item_id = inbox.question_asked(
            USER, chat, "chat", "Straddle", {"id": "q-1", "questions": [{"question": "Expiry?"}]}
        )
        self.asked_on(chat, later, "And NIFTY?")
        contexts = built_on(monkeypatch)

        status, body = call(turns, "post", f"/inbox/{item_id}/answer", {"text": "A: Weekly"})

        assert status == 200, body
        assert wait_until(lambda: not live_turns.busy(chat, USER))
        assert [context.surface for context in contexts] == [asked]

    @pytest.mark.parametrize("surface", ["chat", "chart"])
    def test_an_answer_runs_on_the_surface_its_question_was_asked_on(
        self, turns: Any, monkeypatch: pytest.MonkeyPatch, surface: str
    ) -> None:
        chat = conversation_on("chart")
        self.asked_on(chat, surface, "Sell a straddle")
        item_id = agent_db.open_inbox_item(
            USER,
            None,
            chat,
            agent_db.NewInboxItem(
                kind="question", origin="chat", subject="Straddle", text="Which expiry?"
            ),
        )
        contexts = built_on(monkeypatch)

        status, body = call(turns, "post", f"/inbox/{item_id}/answer", {"text": "A: Weekly"})

        assert status == 200, body
        assert wait_until(lambda: not live_turns.busy(chat, USER))
        assert [context.surface for context in contexts] == [surface]

    def test_a_question_queued_on_the_agent_page_runs_on_the_chat(
        self, turns: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        chat = conversation_on("chart")
        contexts = built_on(monkeypatch)

        status, body = call(
            turns, "post", f"/conversations/{chat}/queue", {"message": "And BANKNIFTY?"}
        )

        assert status in (200, 201), body
        assert body["started"] is True
        assert wait_until(lambda: not live_turns.busy(chat, USER))
        assert [context.surface for context in contexts] == ["chat"]


@pytest.mark.usefixtures("store")
class TestRestart:
    def test_a_restart_ends_every_approval_and_keeps_the_rest(self) -> None:
        chat = conversation()
        ended = approval(chat)
        kept = failure()
        asked = agent_db.open_inbox_item(
            USER,
            None,
            chat,
            agent_db.NewInboxItem(kind="question", origin="chat", subject="s", text="Which?"),
        )

        assert inbox.end_at_restart() == 1

        assert sorted(item["id"] for item in items()) == sorted([kept, asked])
        gone = agent_db.get_inbox_item(USER, ended)
        assert gone is not None
        assert (gone["settled_by"], gone["outcome"]) == ("restart", inbox.EXPIRED_AT_RESTART)
        assert inbox.end_at_restart() == 0


@pytest.mark.usefixtures("store")
class TestStore:
    def test_the_list_and_the_count_read_the_open_index(self) -> None:
        plan = agent_db.db_session.execute(
            text(
                "EXPLAIN QUERY PLAN SELECT id FROM ag_inbox WHERE user_id = :user "
                "AND state = 'open' ORDER BY id DESC LIMIT 100"
            ),
            {"user": USER},
        ).all()

        assert any("ix_ag_inbox_open" in str(row) for row in plan)

    def test_settled_items_are_pruned_and_open_ones_never(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(agent_db, "INBOX_KEPT", 2)
        still_open = failure()
        settled = [failure() for _ in range(4)]
        for item_id in settled:
            assert agent_db.settle_inbox_item(item_id, "dismissed")

        failure()

        remaining = agent_db.db_session.execute(text("SELECT id FROM ag_inbox")).scalars().all()
        assert still_open in remaining
        assert sorted(item for item in remaining if item in settled) == settled[2:]

    def test_deleting_the_chat_deletes_its_items(self) -> None:
        chat = conversation()
        approval(chat)
        kept = failure()

        assert agent_db.delete_conversation(chat, USER) == (True, None)

        assert [item["id"] for item in items()] == [kept]

    def test_rows_from_before_read_as_settled(self) -> None:
        agent_db.db_session.execute(
            text(
                "INSERT INTO ag_inbox (user_id, kind, origin, subject, text, created_at) "
                "VALUES (:user, 'result', 'routine', 'Scan', 'Done.', CURRENT_TIMESTAMP)"
            ),
            {"user": USER},
        )
        agent_db.db_session.commit()

        assert items() == []
