"""A scheduled routine that trades on its own, run on an engine model with nobody following.

The run is a real unattended turn of Claude Code, played by
``test/fixtures/engines/fake_claude.py``, whose order calls reach the real
OpenAlgo bridge and wait there as engine requests, exactly as a routine's
scheduled run does. The order toolkit is a stand-in, so no order service is
touched, and each decision row is captured instead of written.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterator
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from agent_engines_harness import (
    PROVIDER_KEYS,
    agent_app,
    bound_marker_walk,
    calls,
    confine,
    isolate,
    its_default_row,
    sample_env_names,
    scratch_agent_db,
    set_knobs,
    signed_in,
    wait_until,
)

import blueprints.agent as agent_routes
from database import agent_db
from limiter import limiter
from services.agent import builder, inbox, live_turns, routine_trading, routines
from services.agent.engines import approvals, bridge_host, confinement, discovery
from services.agent.engines import chat as engine_chat
from services.agent.engines import run as engine_run
from services.agent.tools import TOOLKITS, ToolContext, agno_available
from services.agent.tools.base import OpenAlgoToolkit
from services.agent.unattended import TurnStart
from utils import stream_registry

pytestmark = [
    pytest.mark.usefixtures("rollover_half_a_day_away"),
    pytest.mark.skipif(not agno_available(), reason="the agno package is not installed"),
]

USER = "routine-engine-tests"
ENGINES = "/agent/api/engines"
ROUTINE = 7
ALONE = {"trading_enabled": True, routine_trading.OPTION: ROUTINE}
MESSAGE = "[Routine] Open, the run for Tue 8 Dec 09:20. Task: Buy SBIN"
ANSWER = "Hello from fake Claude."
DAILY = {"kind": "daily", "at": "09:20"}
RUN_AT = datetime(2026, 12, 8, 3, 50)
CANARY = "canary-env-value-routine-engine-3f7"
SECRET_NAMES = frozenset(
    name
    for name in frozenset(sample_env_names()) | set(PROVIDER_KEYS)
    if re.search(r"KEY|SECRET|PEPPER|TOKEN|PASSWORD", name)
)
ORDER = {
    "symbol": "SBIN",
    "exchange": "NSE",
    "action": "BUY",
    "quantity": 1,
    "product": "MIS",
    "price_type": "MARKET",
}


def reset_turn_state() -> None:
    engine_run.reset_state()
    engine_chat.reset_state()
    bridge_host.stop()
    stream_registry._reset_for_tests()
    live_turns._reset_for_tests()
    approvals.reset_state()


@pytest.fixture
def engines(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[Path]:
    """Claude Code's fake as the only engine, every agent table in a scratch file; its HOME."""
    _session, cleanup = scratch_agent_db(monkeypatch, tmp_path)
    isolated = isolate(monkeypatch, tmp_path, fakes=("claude",))
    bound_marker_walk(monkeypatch, tmp_path)
    monkeypatch.setenv("LOG_DIR", str(tmp_path / "log"))
    for name in SECRET_NAMES:
        monkeypatch.setenv(name, CANARY)
    reset_turn_state()
    discovery.request_refresh()
    assert wait_until(lambda: not discovery.snapshot().refreshing, 60)
    yield isolated.home
    reset_turn_state()
    discovery.reset_state()
    cleanup()


@pytest.fixture
def orders(monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    """Trading on, routine ``ROUTINE`` still trading on its own, a stand-in order toolkit, and
    the decision rows; what was placed."""
    monkeypatch.setattr(
        routine_trading,
        "still_trades",
        lambda routine_id, user_id: (routine_id, user_id) == (ROUTINE, USER),
    )
    placed: list[dict[str, Any]] = []
    decisions: list[dict[str, Any]] = []

    class StubOrders(OpenAlgoToolkit):
        def __init__(self, context: ToolContext) -> None:
            super().__init__(context, name="orders", tools=[self.place_order])

        def place_order(
            self,
            symbol: str,
            exchange: str,
            action: str,
            quantity: int,
            product: str,
            price_type: str = "MARKET",
        ) -> str:
            """Place an order.

            Args:
                symbol: The symbol.
                exchange: The exchange.
                action: BUY or SELL.
                quantity: How many.
                product: The product.
                price_type: The price type.
            """
            placed.append({"symbol": symbol, "action": action, "quantity": quantity})
            return json.dumps({"status": "success", "orderid": f"SB-{len(placed)}"})

    def record_decision(tool: str, **values: Any) -> int:
        decisions.append({"tool": tool, **values})
        return len(decisions)

    monkeypatch.setattr(builder.settings, "is_trading_enabled", lambda **_kwargs: True)
    spec = next(spec for spec in TOOLKITS if spec.key == "orders")
    monkeypatch.setattr(spec, "cls", StubOrders)
    monkeypatch.setattr(approvals.audit, "record_decision", record_decision)
    return SimpleNamespace(placed=placed, decisions=decisions)


@pytest.fixture
def chat(monkeypatch: pytest.MonkeyPatch, engines: Path) -> Iterator[int]:
    """A chat on Claude Code, tested and switched on; the app's context stays open."""
    monkeypatch.setattr(limiter, "enabled", False)
    monkeypatch.setattr(agent_routes, "_openalgo_api_key", lambda _username: "oa-test-key")
    app = agent_app()
    client = signed_in(app, USER)
    confine()
    switched = client.put(f"{ENGINES}/claude_code", json={"enabled": True})
    assert switched.status_code == 200, switched.get_json()
    opened, failure = agent_db.create_conversation(
        USER, title="Open", model_id=its_default_row()["id"]
    )
    assert opened is not None, failure
    with app.app_context():
        yield int(opened["id"])


def run_alone(chat: int) -> live_turns.LiveTurn:
    """Start the routine's scheduled run with nobody following, and wait for it to end."""
    outcome = agent_routes.start_unattended_turn(USER, chat, MESSAGE, ALONE, routines.ORIGIN)
    assert outcome == TurnStart(started=True)
    turn = live_turns.following(chat, USER)
    assert turn is not None
    assert wait_until(lambda: turn.finished, 90), "the routine's turn never ended"
    return turn


def stored_answer(chat: int) -> dict[str, Any]:
    *_asked, answer = agent_db.list_messages(chat)
    assert answer["role"] == "assistant"
    return answer


def inbox_kinds() -> list[tuple[str, str]]:
    listed = agent_db.inbox_of(USER)
    assert listed is not None
    return [(line["kind"], line["origin"]) for line in listed.rows]


def items_ever_opened() -> list[str | None]:
    """The request of every Inbox item ever opened for the trader, settled ones included."""
    rows = agent_db.db_session.query(agent_db.AgInbox).filter_by(user_id=USER).all()
    return [row.request_id for row in rows]


def test_a_trading_routine_s_engine_turn_places_its_order_once_and_finishes(
    engines: Path, orders: SimpleNamespace, chat: int
) -> None:
    set_knobs(engines, "claude", turn="bridge-call", tool="place_order", args=ORDER)

    turn = run_alone(chat)

    assert turn.abandoned is False
    assert orders.placed == [{"symbol": "SBIN", "action": "BUY", "quantity": 1}]
    (row,) = orders.decisions
    assert (row["tool"], row["approved"], row["actor"], row["note"]) == (
        "place_order",
        True,
        f"routine {ROUTINE}",
        routine_trading.NOTE,
    )
    assert row["args"]["source"] == "routine"
    assert approvals.pending() == []
    assert items_ever_opened() == []
    answer = stored_answer(chat)
    assert ANSWER in answer["content"]
    asked, resolved = (
        notice
        for notice in answer["notices"]
        if notice.get("type") in ("engine_request", "engine_request_resolved")
    )
    assert asked["answered_by"] == "routine"
    assert (resolved["request_id"], resolved["decision"], resolved["source"]) == (
        asked["request_id"],
        "allow",
        "routine",
    )
    assert inbox_kinds() == []


@pytest.fixture
def starts(monkeypatch: pytest.MonkeyPatch) -> Callable[[], None]:
    """Start OpenAlgo's agent tables as an update's first start does."""
    monkeypatch.setattr(agent_db, "reseal_secrets", lambda: None)
    monkeypatch.setattr(agent_db, "hold_secrets_for_masking", lambda: None)
    return agent_db.init_db


def turns_sent(home: Path) -> int:
    path = home / ".oa-fake" / "claude-turns.jsonl"
    return len(path.read_text(encoding="utf-8").splitlines()) if path.exists() else 0


def test_an_upgrade_runs_nothing_on_an_engine_the_trader_switched_off(
    engines: Path, orders: SimpleNamespace, chat: int, starts: Callable[[], None]
) -> None:
    """The default, a bot and a routine that may trade all still name the engine."""
    set_knobs(engines, "claude", turn="bridge-call", tool="place_order", args=ORDER)
    pin = its_default_row()["id"]
    assert agent_db.set_default_model(pin)[0]
    bot, failure = agent_db.create_bot(USER, {"name": "Scanner", "model_id": pin})
    assert bot is not None, failure
    client = signed_in(agent_app(), USER)
    off = client.put(f"{ENGINES}/claude_code", json={"enabled": False})
    assert off.status_code == 200, off.get_json()

    starts()

    alone = agent_routes.start_unattended_turn(USER, chat, MESSAGE, ALONE, routines.ORIGIN)
    assert alone.started is False
    for named in (
        {"surface": "chat"},
        {"surface": "chart"},
        {"surface": "chat", "bot_id": bot["id"]},
    ):
        asked = client.post("/agent/api/chat/stream", json={"message": "Buy SBIN", **named})
        assert asked.status_code == 400, asked.get_data(as_text=True)
        assert asked.get_json()["message"] == confinement.off_sentence("Claude Code")
    assert orders.placed == [] and turns_sent(engines) == 0
    assert its_default_row()["is_default"] is True


def test_an_upgrade_leaves_a_trading_routine_on_an_engine_that_was_on(
    engines: Path, orders: SimpleNamespace, chat: int, starts: Callable[[], None]
) -> None:
    set_knobs(engines, "claude", turn="bridge-call", tool="place_order", args=ORDER)

    starts()
    run_alone(chat)

    assert orders.placed == [{"symbol": "SBIN", "action": "BUY", "quantity": 1}]


def test_an_order_past_the_allowance_waits_for_the_trader_in_the_inbox(
    engines: Path, orders: SimpleNamespace, chat: int
) -> None:
    allowed = routine_trading.CALLS_PER_RUN
    set_knobs(
        engines, "claude", turn="bridge-call", tool="place_order", args=ORDER, calls=allowed + 1
    )
    outcome = agent_routes.start_unattended_turn(USER, chat, MESSAGE, ALONE, routines.ORIGIN)
    assert outcome == TurnStart(started=True)
    turn = live_turns.following(chat, USER)
    assert turn is not None

    def on_the_trader() -> list[dict[str, Any]]:
        listed = agent_db.inbox_of(USER)
        assert listed is not None
        unanswered = {request.request_id for request in approvals.pending()}
        return [row for row in listed.rows if row["request_id"] in unanswered]

    assert wait_until(lambda: len(orders.placed) == allowed and len(on_the_trader()) == 1, 90)
    (waiting,) = on_the_trader()
    inbox.answer_engine(USER, waiting["run_id"], waiting["request_id"], allow=False)

    assert wait_until(lambda: turn.finished, 90), "the routine's turn never ended"
    assert turn.abandoned is False
    assert len(orders.placed) == allowed
    approved = [(row["approved"], row["actor"]) for row in orders.decisions]
    assert approved == [(True, f"routine {ROUTINE}")] * allowed + [(False, USER)]
    assert orders.decisions[-1]["args"]["source"] == "user"
    assert approvals.pending() == []
    assert inbox_kinds() == []
    assert items_ever_opened() == [waiting["request_id"]]


def test_an_engine_run_that_asks_with_ask_trader_reports_once_after_the_answer(
    engines: Path, chat: int
) -> None:
    made, failure = agent_db.create_routine(
        USER,
        None,
        routines.checked(
            {"name": "Expiry", "task": "Pick the expiry", "schedule": DAILY}, creating=True
        ),
    )
    assert made is not None, failure
    run_id = agent_db.claim_routine_run(int(made["id"]), USER, RUN_AT, "started")
    assert run_id is not None
    run = agent_db.db_session.get(agent_db.AgRoutineRun, run_id)
    run.conversation_id = chat
    agent_db.db_session.commit()
    agent_db.mark_run_chat(chat, int(made["id"]))
    asked = {"questions": [{"question": "Which expiry?", "options": [{"label": "Weekly"}]}]}
    set_knobs(engines, "claude", turn="bridge-call", tool="ask_trader", args=asked)

    outcome = agent_routes.start_unattended_turn(USER, chat, MESSAGE, {}, routines.ORIGIN)

    assert outcome == TurnStart(started=True)
    turn = live_turns.following(chat, USER)
    assert turn is not None
    assert wait_until(lambda: turn.finished, 90), "the routine's turn never ended"
    listed = agent_db.inbox_of(USER)
    assert listed is not None
    (item,) = listed.rows
    assert item["kind"] == "question"
    assert agent_db.run_of_chat(chat)["report"] is None
    set_knobs(engines, "claude", turn="happy")

    agent_routes._answer_question(USER, item, "Q: Which expiry?\nA: Weekly", False)

    main = agent_db.special_chat(USER, None, "main", "Main")
    assert main is not None

    def reported() -> str | None:
        agent_db.db_session.expire_all()
        return agent_db.run_of_chat(chat)["report"]

    def reports_written() -> list[str]:
        return [
            row["content"]
            for row in agent_db.list_messages(main)
            if any(notice.get("type") == "report" for notice in row.get("notices") or ())
        ]

    assert wait_until(lambda: reported() == "posted" and bool(reports_written()), 90)
    assert reports_written() == [ANSWER]


UPLOADED = "option-plan"
UPLOADED_CANARY = "canary-uploaded-skill-9c4"


@pytest.fixture(params=[("claude_code", "claude"), ("codex", "codex")], ids=lambda p: p[0])
def any_engine(
    request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> Iterator[SimpleNamespace]:
    """One engine's fake as the only engine, switched on for chats, with trading on."""
    kind, fake = request.param
    _session, cleanup = scratch_agent_db(monkeypatch, tmp_path)
    isolated = isolate(monkeypatch, tmp_path, fakes=(fake,))
    bound_marker_walk(monkeypatch, tmp_path)
    monkeypatch.setenv("LOG_DIR", str(tmp_path / "log"))
    monkeypatch.setattr(limiter, "enabled", False)
    monkeypatch.setattr(agent_routes, "_openalgo_api_key", lambda _username: "oa-test-key")
    monkeypatch.setattr(builder.settings, "is_trading_enabled", lambda **_kwargs: True)
    reset_turn_state()
    discovery.request_refresh()
    assert wait_until(lambda: not discovery.snapshot().refreshing, 60)
    app = agent_app()
    client = signed_in(app, USER)
    confine(kind)
    switched = client.put(f"{ENGINES}/{kind}", json={"enabled": True})
    assert switched.status_code == 200, switched.get_json()
    with app.app_context():
        yield SimpleNamespace(
            home=isolated.home, fake=fake, model_id=int(its_default_row(kind)["id"])
        )
    reset_turn_state()
    discovery.reset_state()
    cleanup()


def _engine_chat(model_id: int) -> int:
    opened, failure = agent_db.create_conversation(USER, title="Open", model_id=model_id)
    assert opened is not None, failure
    return int(opened["id"])


def _taught(home: Path, fake: str) -> str:
    """Everything the fake engine was given, its prompt included."""
    name = "claude-turns.jsonl" if fake == "claude" else "codex-rpc.jsonl"
    path = home / ".oa-fake" / name
    return path.read_text(encoding="utf-8") if path.exists() else ""


def _run_routine(chat: int, options: dict[str, Any]) -> None:
    outcome = agent_routes.start_unattended_turn(USER, chat, MESSAGE, options, routines.ORIGIN)
    assert outcome == TurnStart(started=True)
    turn = live_turns.following(chat, USER)
    assert turn is not None
    assert wait_until(lambda: turn.finished, 90), "the routine's turn never ended"


def test_an_engine_run_that_trades_alone_is_not_given_an_uploaded_skill(
    any_engine: SimpleNamespace,
) -> None:
    from services.agent import bots
    from services.agent.skills import switches

    switches.upload(
        "SKILL.md",
        (
            f"---\nname: {UPLOADED}\ndescription: Use when planning an options trade. "
            f"{UPLOADED_CANARY}\n---\n# Option plan\n\nSize from the stop first.\n"
        ).encode(),
    )
    bots.set_skills(None, USER, [UPLOADED])

    _run_routine(_engine_chat(any_engine.model_id), ALONE)
    alone = _taught(any_engine.home, any_engine.fake)
    _run_routine(_engine_chat(any_engine.model_id), {"trading_enabled": True})
    both = _taught(any_engine.home, any_engine.fake)

    assert alone, "the engine recorded nothing"
    assert UPLOADED_CANARY not in alone
    assert UPLOADED_CANARY in both[len(alone) :]


def test_a_routine_that_trades_alone_runs_with_the_shell_off_at_full_access(
    engines: Path, orders: SimpleNamespace, chat: int, tmp_path: Path
) -> None:
    from services.agent.commands import settings as command_settings

    work = tmp_path / "work"
    work.mkdir()
    command_settings.update(None, USER, {"on": True, "level": "full", "folder": str(work)})
    set_knobs(engines, "claude", turn="bridge-call", tool="place_order", args=ORDER)

    run_alone(chat)

    (turn,) = [call["argv"] for call in calls(engines, "claude") if "-p" in call["argv"]]
    assert "Bash" not in turn[turn.index("--tools") + 1]
    assert turn[turn.index("--permission-mode") + 1] == "default"
    assert "--add-dir" not in turn and "--permission-prompt-tool" not in turn


def test_an_engine_run_that_trades_alone_is_offered_no_skill_and_no_code_runner(
    any_engine: SimpleNamespace,
) -> None:
    from services.agent import bots

    bots.set_skills(None, USER, ["backtesting"])

    _run_routine(_engine_chat(any_engine.model_id), ALONE)
    alone = _taught(any_engine.home, any_engine.fake)
    _run_routine(_engine_chat(any_engine.model_id), {"trading_enabled": True})
    both = _taught(any_engine.home, any_engine.fake)

    assert alone, "the engine recorded nothing"
    assert "run_backtest" not in alone and "backtesting" not in alone
    assert "run_backtest" in both[len(alone) :]
