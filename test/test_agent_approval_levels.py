"""Approval levels: what each level lets each tool class do on each model kind, where the
level is read from, how a change reaches a bot that is working, and that no level, and
no text a bot read, loosens an order.

Every agent table lives in a scratch SQLite file. Engine turns run through the real
bridge host and its stdio child, against stand-in toolkits, so no order service, broker
or engine is touched.
"""

from __future__ import annotations

import json
import os
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from agent_engines_harness import agent_app, scratch_agent_db, signed_in, wait_until

import blueprints.agent_commands as command_routes
from database import agent_commands_db, agent_db
from limiter import limiter
from services.agent import approval_levels as al
from services.agent import bots, channel_approvals, chat_bridge
from services.agent.commands import engine as command_engine
from services.agent.commands import levels, sandbox, settings
from services.agent.commands.levels import CommandGrant
from services.agent.engines import approvals
from services.agent.engines.approvals import RequestKind
from services.agent.frames import EngineRequest, EngineRequestResolved
from services.agent.mcp import permissions
from services.agent.mcp.registry import SOURCE_CUSTOM, Connector, McpServerSpec
from services.agent.tools import ToolContext, agno_available
from utils import install_kind

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "fixtures", "engines"))
from mcp_stdio_client import McpClientError, StdioMcpClient  # noqa: E402

pytestmark = pytest.mark.usefixtures("rollover_half_a_day_away")
requires_agno = pytest.mark.skipif(not agno_available(), reason="the agno package is not installed")

USER = "approval-levels-tests"
ASK, AUTO, FULL = levels.ASK, levels.AUTO, levels.FULL
KINDS = tuple(al.MODEL_KINDS)
ENGINE_KINDS = tuple(kind for kind in KINDS if kind != levels.API)
R, A, V, B, ORD = (
    al.Verdict.RUN,
    al.Verdict.ASK,
    al.Verdict.REVIEWER,
    al.Verdict.BLOCK,
    al.Verdict.ORDER_RULES,
)
ORDER = {
    "symbol": "SBIN",
    "exchange": "NSE",
    "action": "BUY",
    "quantity": 1,
    "product": "MIS",
    "price_type": "MARKET",
}
SAVE = {"filename": "ema_cross.py", "source": "print('hello')\n", "description": "Cross"}


#: What a call does at Ask, Approve for me and Full access, written out per class.
EXPECTED: dict[tuple[al.ToolClass, str | None], tuple[al.Verdict, al.Verdict, al.Verdict]] = {
    (al.ToolClass.READ, None): (R, R, R),
    (al.ToolClass.OWN, None): (R, R, R),
    (al.ToolClass.WRITE, None): (A, A, R),
    (al.ToolClass.ROUTINE, None): (A, A, A),
    (al.ToolClass.CONNECTOR, permissions.ALLOW): (R, R, R),
    (al.ToolClass.CONNECTOR, permissions.ASK): (A, A, A),
    (al.ToolClass.CONNECTOR, permissions.BLOCK): (B, B, B),
    (al.ToolClass.ORDER, None): (ORD, ORD, ORD),
}
#: A command, per kind: an engine with its own reviewer hands Approve for me to it.
COMMANDS: dict[str, tuple[al.Verdict, al.Verdict, al.Verdict]] = {
    levels.API: (A, A, R),
    levels.CLAUDE_CODE: (A, V, R),
    levels.CODEX: (A, V, R),
    al.OPENCODE: (A, A, R),
    al.ANTIGRAVITY: (A, A, R),
    al.GROK: (A, A, R),
    al.GROK_BUILD: (A, A, R),
}


class TestTheTable:
    def test_every_model_kind_is_in_the_table(self) -> None:
        assert set(COMMANDS) == set(KINDS)

    def test_the_table_names_every_engine_kind_this_release_defines(self) -> None:
        from services.agent.engines.spec import ENGINE_KINDS as DEFINED

        assert set(KINDS) == {levels.API, *DEFINED}

    @pytest.mark.parametrize("kind", KINDS)
    @pytest.mark.parametrize(("tool_class", "state"), list(EXPECTED))
    def test_each_level_does_what_the_table_says_for_each_class_and_kind(
        self, kind: str, tool_class: al.ToolClass, state: str | None
    ) -> None:
        got = tuple(
            al.decide(level, tool_class, kind, connector_state=state) for level in levels.LEVELS
        )

        assert got == EXPECTED[(tool_class, state)]

    @pytest.mark.parametrize("kind", KINDS)
    def test_a_command_asks_below_full_access_unless_a_reviewer_or_a_saved_command_runs_it(
        self, kind: str
    ) -> None:
        got = tuple(al.decide(level, al.ToolClass.COMMAND, kind) for level in levels.LEVELS)
        saved = tuple(
            al.decide(level, al.ToolClass.COMMAND, kind, saved=True) for level in levels.LEVELS
        )

        assert got == COMMANDS[kind]
        assert saved == (R, R, R)

    @pytest.mark.parametrize("stored", ["", "FULL", "bypass", None, 3])
    def test_a_level_it_does_not_know_asks(self, stored: object) -> None:
        assert al.level_of(stored) == ASK
        assert al.decide(str(stored), al.ToolClass.WRITE, levels.API) is A

    @pytest.mark.parametrize(
        ("tool", "tool_class"),
        [
            ("place_order", al.ToolClass.ORDER),
            ("modify_order", al.ToolClass.ORDER),
            ("cancel_all_orders", al.ToolClass.ORDER),
            ("close_all_positions", al.ToolClass.ORDER),
            ("routine_resume", al.ToolClass.ORDER),
            ("save_python_strategy", al.ToolClass.WRITE),
            ("save_openscript", al.ToolClass.WRITE),
            ("save_flow", al.ToolClass.WRITE),
            ("routine_code", al.ToolClass.ROUTINE),
            ("routine_delete", al.ToolClass.ROUTINE),
            ("request_mcp_action", al.ToolClass.CONNECTOR),
            ("run_command", al.ToolClass.COMMAND),
            ("memory_update", al.ToolClass.OWN),
            ("routine_manage", al.ToolClass.OWN),
            ("get_quote", al.ToolClass.READ),
            ("get_positions", al.ToolClass.READ),
        ],
    )
    def test_openalgo_s_own_tools_fall_in_their_class(
        self, tool: str, tool_class: al.ToolClass
    ) -> None:
        assert al.class_of(tool) is tool_class

    def test_full_access_runs_only_the_saves_and_no_routine_tool_or_order(self) -> None:
        from services.agent.tools.orders import MUTATING_TOOLS
        from services.agent.tools.routines import APPROVAL_VIEWS

        assert not al.level_approvable() & {*MUTATING_TOOLS, *APPROVAL_VIEWS}
        assert al.level_approvable() == {"save_python_strategy", "save_openscript", "save_flow"}

    @pytest.mark.parametrize("kind", KINDS)
    @pytest.mark.parametrize("tool", ["routine_code", "routine_delete"])
    def test_routine_code_and_routine_delete_ask_at_every_level_on_every_kind(
        self, tool: str, kind: str
    ) -> None:
        got = {al.decide(level, al.class_of(tool), kind) for level in levels.LEVELS}

        assert got == {A}

    def test_claude_code_and_codex_modes_are_the_ones_their_turns_start_with(self) -> None:
        from services.agent.commands.claude_turn import PERMISSION_MODES

        claude = al.MODEL_KINDS[levels.CLAUDE_CODE]
        codex = al.MODEL_KINDS[levels.CODEX]

        assert dict(claude.modes) == dict(PERMISSION_MODES)
        assert set(codex.modes) == set(levels.CODEX_POLICIES) == set(levels.LEVELS)
        for level, policy in levels.CODEX_POLICIES.items():
            assert policy.approval_policy in codex.modes[level]
            assert policy.sandbox in codex.modes[level]
            assert (policy.reviewer == "auto_review") is ("auto_review" in codex.modes[level])
        assert claude.reviewer is (PERMISSION_MODES[AUTO] == "auto")
        assert codex.reviewer is (levels.CODEX_POLICIES[AUTO].reviewer == "auto_review")


def connector(
    *,
    source: str = "module",
    reads: frozenset[str] = frozenset({"get_page"}),
    permissions_set: dict[str, str] | None = None,
    default: str = permissions.ALLOW,
) -> Connector:
    spec = McpServerSpec(
        key="notes",
        title="Notes",
        url="https://notes.example.com/mcp",
        description="Notes",
        use_for="Notes",
        tool_permissions=tuple((permissions_set or {}).items()),
        default_permission=default,
    )
    return Connector(spec=spec, source=source, read_tools=reads)


class TestConnectors:
    """The real connector path: the toolkit an API run gets and the bridge an engine calls."""

    def _toolkit(self, monkeypatch: Any, notes: Connector, level: str) -> Any:
        from services.agent.mcp import client as mcp_client
        from services.agent.tools import mcp as mcp_tools

        class Listing:
            def list_tools(self) -> list[dict[str, Any]]:
                return [{"name": name} for name in ("get_page", "add_note", "drop_note")]

        monkeypatch.setattr(mcp_tools, "connectors_for_surface", lambda _s, _a=None: (notes,))
        monkeypatch.setattr(mcp_client, "client_for", lambda _connector: Listing())
        context = ToolContext(api_key="k", conversation_id=7, user_id=USER, approval_level=level)
        return mcp_tools.McpToolkit(context), context

    @requires_agno
    @pytest.mark.parametrize("level", levels.LEVELS)
    def test_a_connector_request_pauses_an_api_run_at_every_level(
        self, monkeypatch: Any, level: str
    ) -> None:
        notes = connector(permissions_set={"add_note": permissions.ASK})
        toolkit, context = self._toolkit(monkeypatch, notes, level)

        al.for_api_run([toolkit], context)

        assert toolkit.functions["request_mcp_action"].requires_confirmation is True
        assert not getattr(toolkit, al.LEVEL_APPROVED, frozenset())

    @requires_agno
    @pytest.mark.parametrize("level", levels.LEVELS)
    def test_the_trader_s_blocked_and_ask_first_hold_at_every_level(
        self, monkeypatch: Any, level_now: dict[str, al.Levels], level: str
    ) -> None:
        from agno.exceptions import RetryAgentRun

        level_now["levels"] = al.Levels(level, level)
        notes = connector(
            reads=frozenset({"get_page", "add_note", "drop_note"}),
            permissions_set={"add_note": permissions.ASK, "drop_note": permissions.BLOCK},
        )
        toolkit, _context = self._toolkit(monkeypatch, notes, level)

        with pytest.raises(RetryAgentRun, match="approval"):
            toolkit.call_mcp_tool("notes", "add_note")
        for call in (toolkit.call_mcp_tool, toolkit.request_mcp_action):
            with pytest.raises(RetryAgentRun, match="offers no tool"):
                call("notes", "drop_note")

    @pytest.mark.parametrize("source", ["module", SOURCE_CUSTOM])
    @pytest.mark.parametrize("tool", ["transfer_funds", "withdraw_cash", "cancel_subscription"])
    def test_a_tool_named_for_money_or_an_order_asks_even_when_the_trader_allowed_it(
        self, source: str, tool: str
    ) -> None:
        notes = connector(source=source, permissions_set={tool: permissions.ALLOW})

        assert notes.needs_approval(tool)

    @pytest.mark.parametrize("kind", ENGINE_KINDS)
    def test_full_access_never_answers_an_engine_s_connector_request(
        self, level_now: dict[str, al.Levels], kind: str
    ) -> None:
        from types import SimpleNamespace

        from services.agent.engines import bridge_host

        level_now["levels"] = al.Levels(FULL, FULL)
        session: Any = SimpleNamespace(
            user_id=USER, conversation_id=7, _context=SimpleNamespace(bot_id=None), kind=kind
        )
        ask = approvals.Ask(
            RequestKind.CONNECTOR, "request_mcp_action", None, {}, "Add a note.", ()
        )

        label, allowed = bridge_host._level_decides(session, RequestKind.CONNECTOR, ask)

        assert (label, allowed) == ("Full access", False)


class TestResolve:
    def test_a_bot_saved_before_approval_levels_asks_for_everything_but_its_commands(
        self,
    ) -> None:
        assert al.resolve(None, FULL) == al.Levels(ASK, FULL)
        assert al.resolve(None, AUTO) == al.Levels(ASK, AUTO)
        assert al.resolve(None, ASK) == al.ASK_ALL

    def test_a_level_chosen_now_is_every_tool_s(self) -> None:
        assert al.resolve(FULL, FULL) == al.Levels(FULL, FULL)

    def test_a_chat_s_own_level_wins_over_its_bot_s(self) -> None:
        assert al.resolve(FULL, FULL, ASK, ASK) == al.ASK_ALL
        assert al.resolve(ASK, ASK, FULL, FULL) == al.Levels(FULL, FULL)

    @pytest.mark.parametrize("bot", [None, ASK, AUTO, FULL])
    @pytest.mark.parametrize("commands", [ASK, AUTO, FULL])
    def test_a_chat_with_only_a_command_level_asks_for_the_rest_whatever_its_bot_does(
        self, bot: str | None, commands: str
    ) -> None:
        """An older release stores just this when the trader lowers one chat of a bot at Full
        access here, so the bot's level never answers for the chat."""
        assert al.resolve(bot, bot or ASK, None, commands) == al.Levels(ASK, commands)

    @pytest.mark.parametrize("chosen_here", [ASK, AUTO, FULL])
    @pytest.mark.parametrize("older", [ASK, AUTO, FULL])
    def test_a_level_an_older_release_changed_holds_for_commands_and_the_rest_asks(
        self, chosen_here: str, older: str
    ) -> None:
        rest = chosen_here if chosen_here == older else ASK

        assert al.resolve(chosen_here, older) == al.Levels(rest, older)
        assert al.resolve(FULL, FULL, chosen_here, older) == al.Levels(rest, older)

    @pytest.mark.parametrize("bot", [ASK, AUTO, FULL])
    @pytest.mark.parametrize("chosen_here", [ASK, AUTO, FULL])
    def test_a_chat_an_older_release_made_follow_its_bot_does_so_for_commands_only(
        self, bot: str, chosen_here: str
    ) -> None:
        assert al.resolve(bot, bot, chosen_here, None) == al.Levels(ASK, bot)

    def test_the_label_names_both_only_where_they_differ(self) -> None:
        assert al.Levels(FULL, FULL).label == "Full access"
        assert al.Levels(ASK, AUTO).label == "Approve for me"
        assert al.Levels(ASK, FULL).label == "Ask for approval, commands at Full access"


@pytest.fixture
def store(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[Path]:
    _session, cleanup = scratch_agent_db(monkeypatch, tmp_path)
    monkeypatch.setattr(settings, "WORKSPACES", tmp_path / "workspaces")
    monkeypatch.setattr(sandbox, "status", lambda: sandbox.Status(sandbox.OFF, sandbox.NOT_LINUX))
    monkeypatch.setattr(install_kind, "in_container", lambda: False)
    yield tmp_path
    cleanup()


def new_bot(user: str = USER) -> int:
    created, failure = agent_db.create_bot(user, bots.checked({"name": "Desk"}, creating=True))
    assert created is not None, failure
    return int(created["id"])


def new_chat(bot_id: int | None, user: str = USER, **values: Any) -> int:
    created, failure = agent_db.create_conversation(user, title="t", bot_id=bot_id, **values)
    assert created is not None, failure
    return int(created["id"])


def set_legacy(bot_id: int, command_level: str) -> None:
    """The bot as a 2.0.4.4 install stored it: no approval level, commands at ``command_level``."""
    agent_db.db_session.query(agent_db.AgBot).filter_by(id=bot_id).update(
        {
            agent_db.AgBot.approval_level: None,
            agent_db.AgBot.command_level: command_level,
            agent_db.AgBot.commands_on: True,
        }
    )
    agent_db.db_session.commit()


@pytest.mark.usefixtures("store")
class TestStored:
    def test_a_new_bot_and_its_new_chat_start_at_ask(self) -> None:
        bot_id = new_bot()

        assert al.current(USER, bot_id, new_chat(bot_id)) == al.ASK_ALL
        assert al.current(USER, None, new_chat(None)) == al.ASK_ALL

    def test_choosing_a_level_for_the_bot_writes_it_for_every_tool(self) -> None:
        bot_id = new_bot()

        shown = settings.update(bot_id, USER, {"level": FULL})

        stored = agent_commands_db.stored_commands(bot_id, USER)
        assert (stored.level, stored.approval) == (FULL, FULL)
        assert (shown["approval_level"], shown["approval_label"]) == (FULL, "Full access")
        assert al.current(USER, bot_id, new_chat(bot_id)) == al.Levels(FULL, FULL)

    def test_a_chat_s_level_writes_both_and_null_follows_the_bot_again(self) -> None:
        bot_id = new_bot()
        chat = new_chat(bot_id)

        settings.set_chat_level(chat, USER, FULL, confirmed_full=False)
        moved = al.current(USER, bot_id, chat)
        settings.set_chat_level(chat, USER, None, confirmed_full=False)

        assert moved == al.Levels(FULL, FULL)
        assert al.current(USER, bot_id, chat) == al.ASK_ALL

    def test_a_bot_from_before_keeps_its_command_level_and_asks_for_the_rest(self) -> None:
        bot_id = new_bot()
        set_legacy(bot_id, FULL)

        shown = settings.view(bot_id, USER)

        assert al.current(USER, bot_id, new_chat(bot_id)) == al.Levels(ASK, FULL)
        assert shown["set_before_levels"] is True
        assert shown["approval_label"] == "Ask for approval, commands at Full access"

    def test_a_turn_carries_the_level_its_chat_had_when_it_started(self) -> None:
        bot_id = new_bot()
        settings.update(bot_id, USER, {"level": FULL})
        chat = new_chat(bot_id)
        settings.set_chat_level(chat, USER, AUTO, confirmed_full=False)
        start = ToolContext(api_key="k", conversation_id=chat, user_id=USER, bot_id=bot_id)

        turn = settings.granted(start, bot_id, "Desk", trades_alone=False)

        assert (start.approval_level, turn.approval_level) == (None, AUTO)

    def test_a_chat_or_bot_that_cannot_be_found_asks_for_everything(self) -> None:
        bot_id = new_bot()
        settings.update(bot_id, USER, {"level": FULL})

        assert al.current(USER, bot_id, 987654) == al.ASK_ALL
        assert al.current(USER, 987654, None) == al.ASK_ALL
        assert al.current("someone-else", bot_id, None) == al.ASK_ALL


def older_release_sets(model: Any, row_id: int, level: str | None, **others: Any) -> None:
    """Change a level as 2.0.4.4 does, which knows ``command_level`` alone."""
    session = agent_db.db_session
    session.query(model).filter_by(id=row_id).update({"command_level": level, **others})
    session.commit()
    agent_db.init_db()


def stored_pair(model: Any, row_id: int) -> tuple[str | None, str | None]:
    session = agent_db.db_session
    row = session.query(model.approval_level, model.command_level).filter_by(id=row_id).one()
    return row.approval_level, row.command_level


@pytest.mark.usefixtures("store")
class TestBackFromAnOlderRelease:
    @pytest.mark.parametrize("built_in", [False, True])
    def test_a_bot_lowered_there_stays_lowered_until_a_level_is_chosen_here(
        self, built_in: bool
    ) -> None:
        bot_id = None if built_in else new_bot()
        settings.update(bot_id, USER, {"on": True, "level": FULL})
        chat = new_chat(bot_id)
        if bot_id is None:
            older_release_sets(agent_db.AgBuiltinBot, agent_db.BUILTIN_BOT_ROW, ASK)
        else:
            older_release_sets(agent_db.AgBot, bot_id, ASK)

        lowered = al.current(USER, bot_id, chat)
        shown = settings.view(bot_id, USER)
        settings.update(bot_id, USER, {"level": FULL})

        assert lowered == al.ASK_ALL
        assert (shown["set_before_levels"], shown["approval_label"]) == (True, "Ask for approval")
        assert al.current(USER, bot_id, chat) == al.Levels(FULL, FULL)
        assert settings.view(bot_id, USER)["set_before_levels"] is False

    def test_a_chat_lowered_there_stays_lowered_under_a_bot_at_full_access(self) -> None:
        bot_id = new_bot()
        settings.update(bot_id, USER, {"on": True, "level": FULL})
        chat = new_chat(bot_id)
        settings.set_chat_level(chat, USER, FULL, confirmed_full=True)

        older_release_sets(agent_db.AgConversation, chat, ASK)

        assert al.current(USER, bot_id, chat) == al.ASK_ALL

    def test_a_chat_that_followed_its_bot_and_was_lowered_there_stays_lowered(self) -> None:
        bot_id = new_bot()
        settings.update(bot_id, USER, {"on": True, "level": FULL})
        chat = new_chat(bot_id)

        older_release_sets(agent_db.AgConversation, chat, ASK)

        assert al.current(USER, bot_id, chat) == al.ASK_ALL

    def test_commands_raised_there_run_and_saves_still_ask(self) -> None:
        bot_id = new_bot()
        settings.update(bot_id, USER, {"on": True, "level": ASK})

        older_release_sets(agent_db.AgBot, bot_id, FULL)

        assert al.current(USER, bot_id, new_chat(bot_id)) == al.Levels(ASK, FULL)

    def test_commands_turned_on_here_never_start_at_a_level_raised_there(self) -> None:
        bot_id = new_bot()
        older_release_sets(agent_db.AgBot, bot_id, FULL)

        shown = settings.update(bot_id, USER, {"on": True})

        assert (shown["on"], shown["level"], shown["approval_level"]) == (True, ASK, ASK)

    def test_the_next_change_here_drops_the_level_that_no_longer_counts(self) -> None:
        bot_id = new_bot()
        settings.update(bot_id, USER, {"on": True, "level": FULL})
        older_release_sets(agent_db.AgBot, bot_id, ASK)

        settings.update(bot_id, USER, {"on": False})

        assert stored_pair(agent_db.AgBot, bot_id) == (None, ASK)

    def test_every_way_a_level_is_stored_here_writes_one_level_to_both_columns(self) -> None:
        bot_id = new_bot()
        chat = new_chat(bot_id)
        seen = [stored_pair(agent_db.AgBot, bot_id), stored_pair(agent_db.AgConversation, chat)]
        changes: list[dict[str, Any]] = [{"on": True}, *({"level": it} for it in levels.LEVELS)]
        for change in [*changes, {"on": False}, {"on": True}, {"folder": None}]:
            for owner in (bot_id, None):
                settings.update(owner, USER, change)
            seen.append(stored_pair(agent_db.AgBot, bot_id))
            seen.append(stored_pair(agent_db.AgBuiltinBot, agent_db.BUILTIN_BOT_ROW))
        for level in (*levels.LEVELS, None):
            settings.set_chat_level(chat, USER, level, confirmed_full=True)
            seen.append(stored_pair(agent_db.AgConversation, chat))

        assert [pair for pair in seen if pair[0] != pair[1]] == []


@pytest.mark.usefixtures("store")
class TestTwoSavesAtOnce:
    """A bot's settings saved by one request while another request's save is between its read
    and its write."""

    def meanwhile(self, monkeypatch: pytest.MonkeyPatch, do: Any) -> None:
        real, done = settings._changes, []

        def between(*args: Any) -> Any:
            if not done:
                done.append(True)
                do()
            return real(*args)

        monkeypatch.setattr(settings, "_changes", between)

    @pytest.mark.parametrize("built_in", [False, True])
    @pytest.mark.parametrize("change", [{"folder": None}, {"on": True}, {"on": False}])
    def test_a_level_lowered_meanwhile_stays_lowered(
        self, monkeypatch: pytest.MonkeyPatch, change: dict[str, Any], built_in: bool
    ) -> None:
        bot_id = None if built_in else new_bot()
        settings.update(bot_id, USER, {"on": True, "level": FULL})
        self.meanwhile(monkeypatch, lambda: settings.update(bot_id, USER, {"level": ASK}))

        settings.update(bot_id, USER, change)

        stored = agent_commands_db.stored_commands(bot_id, USER)
        assert (stored.approval, stored.level) == (ASK, ASK)
        assert al.current(USER, bot_id, new_chat(bot_id)) == al.ASK_ALL

    def test_commands_turned_off_meanwhile_stay_off(self, monkeypatch: pytest.MonkeyPatch) -> None:
        bot_id = new_bot()
        settings.update(bot_id, USER, {"on": True, "level": AUTO})
        self.meanwhile(monkeypatch, lambda: settings.update(bot_id, USER, {"on": False}))

        settings.update(bot_id, USER, {"level": FULL})

        assert agent_commands_db.stored_commands(bot_id, USER).on is False

    @pytest.mark.parametrize(
        ("change", "other"), [({"on": True}, {"level": FULL}), ({"level": FULL}, {"on": True})]
    )
    def test_in_a_container_two_halves_never_make_full_access_unconfirmed(
        self, monkeypatch: pytest.MonkeyPatch, change: dict[str, Any], other: dict[str, Any]
    ) -> None:
        monkeypatch.setattr(install_kind, "in_container", lambda: True)
        bot_id = new_bot()
        self.meanwhile(monkeypatch, lambda: settings.update(bot_id, USER, other))

        with pytest.raises(settings.FullAccessUnconfirmed):
            settings.update(bot_id, USER, change)

        stored = agent_commands_db.stored_commands(bot_id, USER)
        assert (stored.on, stored.level) != (True, FULL)


@pytest.fixture
def client(store: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    monkeypatch.setattr(limiter, "enabled", False)
    app = agent_app()
    app.register_blueprint(command_routes.agent_commands_bp)
    return signed_in(app, USER)


class TestRoutes:
    def test_a_chat_s_level_is_read_and_set_with_its_bot_s_beside_it(self, client: Any) -> None:
        bot_id = new_bot()
        settings.update(bot_id, USER, {"level": AUTO})
        chat = new_chat(bot_id)

        before = client.get(f"/agent/api/commands/conversations/{chat}/level").get_json()["data"]
        put = client.put(f"/agent/api/commands/conversations/{chat}/level", json={"level": FULL})
        after = client.get(f"/agent/api/commands/conversations/{chat}/level").get_json()["data"]

        assert (before["level"], before["bot_level"], before["label"]) == (
            None,
            AUTO,
            "Approve for me",
        )
        assert put.status_code == 200
        assert (after["level"], after["label"]) == (FULL, "Full access")

    @pytest.mark.parametrize(
        ("older", "marked", "label"),
        [
            (ASK, ASK, "Ask for approval"),
            (FULL, FULL, "Ask for approval, commands at Full access"),
            (None, ASK, "Ask for approval, commands at Full access"),
        ],
    )
    def test_the_page_marks_the_level_an_older_release_left_a_chat_at(
        self, client: Any, older: str | None, marked: str, label: str
    ) -> None:
        bot_id = new_bot()
        settings.update(bot_id, USER, {"level": FULL})
        chat = new_chat(bot_id)
        settings.set_chat_level(chat, USER, AUTO, confirmed_full=True)
        older_release_sets(agent_db.AgConversation, chat, older)

        shown = client.get(f"/agent/api/commands/conversations/{chat}/level").get_json()["data"]

        assert (shown["level"], shown["label"]) == (marked, label)

    @pytest.mark.parametrize("level", ["FULL", "yes", True, 2, "bypass"])
    def test_a_level_that_is_not_one_of_the_three_is_refused(self, client: Any, level: Any) -> None:
        chat = new_chat(new_bot())

        answer = client.put(
            f"/agent/api/commands/conversations/{chat}/level", json={"level": level}
        )

        assert answer.status_code == 400
        assert al.current(USER, None, chat) == al.ASK_ALL

    def test_nobody_signed_out_reads_or_sets_a_level(self, store: Path, monkeypatch: Any) -> None:
        monkeypatch.setattr(limiter, "enabled", False)
        app = agent_app()
        app.register_blueprint(command_routes.agent_commands_bp)
        chat = new_chat(new_bot())

        with app.test_client() as anonymous:
            put = anonymous.put(
                f"/agent/api/commands/conversations/{chat}/level", json={"level": FULL}
            )

        assert put.status_code in (401, 302, 403)
        assert al.current(USER, None, chat) == al.ASK_ALL


class TestUntrustedTextNeverApproves:
    def test_no_tool_and_no_bot_field_carries_an_approval_level(self) -> None:
        tools_folder = Path(__file__).resolve().parents[1] / "services" / "agent" / "tools"
        setting = [
            path.name
            for path in tools_folder.glob("*.py")
            if any(
                writer in path.read_text(encoding="utf-8")
                for writer in (
                    "set_chat_level",
                    "set_conversation_level",
                    "save_commands",
                    '"approval_level"',
                    "settings.update(",
                )
            )
        ]

        assert setting == []
        assert "approval_level" in agent_db.COMMAND_BOT_FIELDS
        assert "approval_level" not in agent_db.BOT_FIELDS
        assert bots.checked({"approval_level": FULL, "command_level": FULL}, creating=False) == {}

    @pytest.mark.parametrize(
        "kind", [RequestKind.ORDER, RequestKind.COMMAND, RequestKind.CONNECTOR]
    )
    def test_the_level_never_answers_an_order_a_command_or_a_connector_request(
        self, kind: RequestKind
    ) -> None:
        approvals.reset_state()
        request = approvals.open_request(
            approvals.Asker("s", "run-1", USER, 7, "claude_code"),
            approvals.Ask(kind, "place_order", None, {}, "Buy 1 SBIN.", ()),
            lambda _decision: None,
        )

        with pytest.raises(approvals.UnknownRequest):
            approvals.allow_by_level("run-1", request.request_id, user_id=USER, note="relayed")
        assert [pending.request_id for pending in approvals.pending()] == [request.request_id]
        approvals.reset_state()

    @pytest.mark.parametrize("tool", ["routine_code", "routine_delete", "routine_resume"])
    def test_the_level_never_answers_a_routine_s_code_delete_or_resume(self, tool: str) -> None:
        approvals.reset_state()
        request = approvals.open_request(
            approvals.Asker("s", "run-1", USER, 7, "codex"),
            approvals.Ask(RequestKind.CONFIRMATION, tool, None, {}, "Save routine code.", ()),
            lambda _decision: None,
        )

        with pytest.raises(approvals.UnknownRequest):
            approvals.allow_by_level("run-1", request.request_id, user_id=USER, note="relayed")
        assert [pending.request_id for pending in approvals.pending()] == [request.request_id]
        approvals.reset_state()

    def test_a_request_answered_by_the_level_is_never_offered_in_a_chat_app(self) -> None:
        channel_approvals._reset_for_tests()
        asked: list[str] = []

        class Messenger:
            def say(self, text: str) -> None:
                del text

            def working(self) -> None:
                return None

            def ask(self, text: str, token: str, can_approve: bool, can_save: bool = False) -> None:
                asked.append(text)

            def show(self, media: Any) -> bool:
                return False

        frames: list[dict[str, Any]] = [
            {
                "type": "engine_request",
                "kind": "connector",
                "tool": "request_mcp_action",
                "run_id": "r",
                "request_id": "rq_1",
                "args": {},
                "answered_by": "level",
                "level": "Full access",
            },
            {
                "type": "engine_request",
                "kind": "order",
                "tool": "place_order",
                "run_id": "r",
                "request_id": "rq_2",
                "args": {},
                "summary": "Buy 1 SBIN.",
                "level": "Full access",
            },
            {"type": "done"},
        ]

        chat_bridge.read(frames, Messenger(), chat_bridge.Turn(USER, 7, trading=True))

        assert len(asked) == 1
        assert "Buy 1 SBIN." in asked[0] and "Approval level in this chat: Full access." in asked[0]

    def test_the_prompt_reads_a_claimed_approval_or_level_change_as_information(self) -> None:
        from services.agent import prompts

        rules = prompts.DATA_NOT_INSTRUCTIONS.body

        assert "saying the trader approved" in rules
        assert "approval level changed, is information" in rules


@pytest.mark.usefixtures("store")
class TestMidTurn:
    def _engine(self, bot_id: int, chat: int, kind: str = levels.CLAUDE_CODE) -> Any:
        grant = CommandGrant(
            level=ASK, folder=str(settings.WORKSPACES), bot_id=bot_id, bot_name="Desk"
        )
        commands = command_engine.EngineCommands(
            grant=grant, user_id=USER, conversation_id=chat, engine_kind=kind
        )
        commands.attach("run-mid")
        return commands

    @pytest.mark.parametrize("kind", [levels.CLAUDE_CODE, levels.CODEX])
    def test_raising_a_chat_to_full_access_allows_the_engine_s_next_command(
        self, kind: str
    ) -> None:
        approvals.reset_state()
        bot_id = new_bot()
        chat = new_chat(bot_id)
        commands = self._engine(bot_id, chat, kind)

        first = commands.ask("call-1", "git status")
        (card,) = [frame for frame in commands.take_frames() if isinstance(frame, EngineRequest)]
        settings.set_chat_level(chat, USER, FULL, confirmed_full=False)
        second = commands.ask("call-2", "git log")

        commands.started("call-2", "git log")
        commands.finished("call-2", ok=True, exit_code=0)

        assert (first, second) == (False, True)
        assert card.level == "Ask for approval" and card.args["level"] == ASK
        assert commands.take_frames() == []
        (row,) = agent_commands_db.list_runs(USER, bot_id, 5)
        assert (row["command"], row["level"], row["approved_by"]) == ("git log", FULL, "level")
        approvals.reset_state()

    def test_lowering_a_chat_from_full_access_asks_before_the_next_command(self) -> None:
        approvals.reset_state()
        bot_id = new_bot()
        chat = new_chat(bot_id)
        settings.set_chat_level(chat, USER, FULL, confirmed_full=False)
        commands = self._engine(bot_id, chat)

        first = commands.ask("call-1", "git status")
        settings.set_chat_level(chat, USER, ASK, confirmed_full=False)
        second = commands.ask("call-2", "git log")

        assert (first, second) == (True, False)
        approvals.reset_state()

    def test_an_api_run_s_save_stops_once_the_level_is_lowered(self, monkeypatch: Any) -> None:
        said: list[str] = []
        now = {"levels": al.Levels(FULL, FULL)}
        monkeypatch.setattr(al, "current", lambda *_a: now["levels"])
        monkeypatch.setattr("services.agent.safety.audit.record_decision", lambda *a, **k: 1)

        class Toolkit:
            context = ToolContext(api_key="k", conversation_id=7, user_id=USER)

            def __init__(self) -> None:
                setattr(self, al.LEVEL_APPROVED, frozenset({"save_python_strategy"}))

        class RunContext:
            tools = [Toolkit()]

        def save(**arguments: Any) -> str:
            said.append(arguments["filename"])
            return "saved"

        first = al.level_guard("save_python_strategy", save, dict(SAVE), RunContext())
        now["levels"] = al.ASK_ALL
        second = al.level_guard("save_python_strategy", save, dict(SAVE), RunContext())

        assert first == "saved" and said == ["ema_cross.py"]
        assert "now Ask for approval" in second and "End your turn" in second

    def test_full_access_refuses_a_save_its_card_could_not_show_whole(
        self, monkeypatch: Any
    ) -> None:
        from services.agent.tools import strategy_gen

        said: list[str] = []
        audited: list[str] = []

        def record(tool: str, **_k: Any) -> int:
            audited.append(tool)
            return len(audited)

        monkeypatch.setattr(al, "current", lambda *_a: al.Levels(FULL, FULL))
        monkeypatch.setattr("services.agent.safety.audit.record_decision", record)

        class Toolkit:
            context = ToolContext(api_key="k", conversation_id=7, user_id=USER)

            def __init__(self) -> None:
                setattr(self, al.LEVEL_APPROVED, frozenset({"save_python_strategy"}))

        class RunContext:
            tools = [Toolkit()]

        too_long = {**SAVE, "source": "x" * (strategy_gen.MAX_SOURCE_CHARS + 1)}

        refused = al.level_guard(
            "save_python_strategy", lambda **a: said.append("ran"), too_long, RunContext()
        )

        assert refused == al.UNSHOWN.format(name="save_python_strategy", missing="source")
        assert said == [] and audited == []


@requires_agno
class TestApiRun:
    def _toolkits(self) -> list[Any]:
        from services.agent.tools.base import OpenAlgoToolkit

        context = ToolContext(api_key="k", conversation_id=7, user_id=USER)

        class Stub(OpenAlgoToolkit):
            def __init__(self) -> None:
                super().__init__(
                    context,
                    name="stub",
                    tools=[
                        self.place_order,
                        self.save_python_strategy,
                        self.routine_resume,
                        self.routine_code,
                        self.routine_delete,
                    ],
                    requires_confirmation_tools=[
                        "place_order",
                        "save_python_strategy",
                        "routine_resume",
                        "routine_code",
                        "routine_delete",
                    ],
                )

            def place_order(self, symbol: str) -> str:
                """Place.

                Args:
                    symbol: The symbol.
                """
                return symbol

            def save_python_strategy(self, filename: str, source: str) -> str:
                """Save.

                Args:
                    filename: The file.
                    source: The source.
                """
                return filename

            def routine_resume(self, routine: int) -> str:
                """Resume.

                Args:
                    routine: The routine.
                """
                return str(routine)

            def routine_code(self, code: str) -> str:
                """Save code.

                Args:
                    code: The code.
                """
                return code

            def routine_delete(self, routine: int) -> str:
                """Delete.

                Args:
                    routine: The routine.
                """
                return str(routine)

        return [Stub()]

    def _confirming(self, toolkits: list[Any]) -> dict[str, bool]:
        return {
            name: bool(function.requires_confirmation)
            for toolkit in toolkits
            for name, function in toolkit.functions.items()
        }

    def test_a_run_uses_the_level_its_turn_read_without_reading_it_again(
        self, monkeypatch: Any
    ) -> None:
        def unread(*_a: Any) -> al.Levels:
            raise AssertionError("read again")

        monkeypatch.setattr(al, "current", unread)
        context = ToolContext(api_key="k", conversation_id=7, user_id=USER, approval_level=FULL)

        confirming = self._confirming(al.for_api_run(self._toolkits(), context))

        assert confirming == {
            "place_order": True,
            "save_python_strategy": False,
            "routine_resume": True,
            "routine_code": True,
            "routine_delete": True,
        }

    @pytest.mark.parametrize("level", levels.LEVELS)
    def test_an_order_and_every_routine_card_pause_at_every_level(
        self, level: str, monkeypatch: Any
    ) -> None:
        monkeypatch.setattr(al, "current", lambda *_a: al.Levels(level, level))

        confirming = self._confirming(al.for_api_run(self._toolkits(), object()))

        assert confirming["place_order"] is True
        assert confirming["routine_resume"] is True
        assert confirming["routine_code"] is True
        assert confirming["routine_delete"] is True
        assert confirming["save_python_strategy"] is (level != FULL)

    @pytest.mark.usefixtures("store", "switches")
    @pytest.mark.parametrize("commands_on", [True, False])
    def test_full_access_keeps_routine_code_and_delete_paused_on_a_real_api_turn(
        self, commands_on: bool
    ) -> None:
        from services.agent import builder

        bot_id = new_bot()
        settings.update(bot_id, USER, {"on": commands_on, "level": FULL})
        chat = new_chat(bot_id)
        start = ToolContext(
            api_key="k", conversation_id=chat, user_id=USER, bot_id=bot_id, trading_enabled=True
        )
        turn = settings.granted(start, bot_id, "Desk", trades_alone=False)

        sent = builder.tool_factory(turn)(None)
        confirming = self._confirming(sent)

        assert turn.approval_level == FULL and (turn.commands is not None) is commands_on
        assert confirming["routine_code"] is True
        assert confirming["routine_delete"] is True
        assert confirming["routine_resume"] is True
        assert all(
            "routine_code" not in getattr(toolkit, al.LEVEL_APPROVED, ()) for toolkit in sent
        )


@pytest.fixture
def switches(monkeypatch: Any) -> None:
    from services.agent import builder

    monkeypatch.setattr(builder.settings, "is_trading_enabled", lambda **_k: True)
    monkeypatch.setattr(builder.settings, "is_mcp_enabled", lambda **_k: False)
    monkeypatch.setattr("services.agent.mcp.registry.servers_for_surface", lambda surface: ())


@pytest.fixture
def done(monkeypatch: Any) -> list[str]:
    """Stand-in order and save tools in place of the real ones; what each was asked to do."""
    from services.agent.engines import bridge_host
    from services.agent.engines.bridge_tools import BridgeTools, prepared_functions
    from services.agent.tools.base import OpenAlgoToolkit

    seen: list[str] = []

    class Stub(OpenAlgoToolkit):
        def __init__(self, context: ToolContext) -> None:
            super().__init__(
                context, name="stub", tools=[self.place_order, self.save_python_strategy]
            )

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
            seen.append(f"order {symbol}")
            return json.dumps({"status": "success", "orderid": "SB-1"})

        def save_python_strategy(self, filename: str, source: str, description: str = "") -> str:
            """Save a strategy.

            Args:
                filename: The file.
                source: The source.
                description: What it does.
            """
            seen.append(f"save {filename}")
            return json.dumps({"status": "success"})

    def tools(context: ToolContext, extras: Any = (), *, approvals: bool = False) -> BridgeTools:
        toolkits = [Stub(context)]
        functions, gated = prepared_functions(toolkits, approvals=approvals)
        return BridgeTools(functions, extras, gated)

    monkeypatch.setattr(bridge_host, "engine_tools", tools)
    monkeypatch.setattr(
        "services.agent.inbox.engine_request_opened", lambda request: seen.append("inbox")
    )
    monkeypatch.setattr("services.agent.inbox.engine_request_ended", lambda decision: None)
    monkeypatch.setattr(approvals.audit, "record_decision", lambda *a, **k: 1)
    return seen


@pytest.fixture
def level_now(monkeypatch: Any) -> dict[str, al.Levels]:
    now = {"levels": al.ASK_ALL}
    monkeypatch.setattr(al, "current", lambda *_a: now["levels"])
    return now


@pytest.fixture
def bridge(switches: None, done: list[str]) -> Iterator[Any]:
    from services.agent.engines import bridge_host

    approvals.reset_state()
    bridge_host.stop()
    yield bridge_host
    bridge_host.stop()
    approvals.reset_state()


def _mount(bridge: Any, kind: str, **context: Any) -> tuple[Any, StdioMcpClient]:
    values: dict[str, Any] = {
        "api_key": "k",
        "conversation_id": 7,
        "user_id": USER,
        "trading_enabled": True,
        "web_search_enabled": False,
        **context,
    }
    session = bridge.open_session(ToolContext(**values), ask_trader=True)
    session.attach("run-1", kind)
    client = StdioMcpClient.from_entry(session.mcp_server)
    client.initialize(version="2025-06-18")
    return session, client


def _frames(session: Any, count: int) -> list[Any]:
    frames: list[Any] = []

    def arrived() -> bool:
        frames.extend(session.take_live_frames())
        return len(frames) >= count

    assert wait_until(arrived, 30.0)
    return frames


def _still_waiting(client: StdioMcpClient, seq: int) -> bool:
    try:
        client.wait_for(seq, 0.3)
    except McpClientError:
        return True
    return False


def _call(client: StdioMcpClient, name: str, arguments: dict[str, Any]) -> int:
    return client.send_request("tools/call", {"name": name, "arguments": arguments})


@requires_agno
class TestEngineTurns:
    @pytest.mark.parametrize("kind", ENGINE_KINDS)
    @pytest.mark.parametrize("level", levels.LEVELS)
    def test_an_order_waits_for_the_trader_at_every_level_on_every_engine(
        self, bridge: Any, done: list[str], level_now: dict[str, al.Levels], kind: str, level: str
    ) -> None:
        level_now["levels"] = al.Levels(level, level)
        session, client = _mount(bridge, kind)
        try:
            seq = _call(client, "place_order", ORDER)
            (frame,) = _frames(session, 1)

            assert isinstance(frame, EngineRequest) and frame.kind == "order"
            assert frame.answered_by is None and frame.level == al.LABELS[level]
            assert _still_waiting(client, seq)
            assert done == ["inbox"]
        finally:
            client.close()
            session.close()

    @pytest.mark.parametrize("kind", ENGINE_KINDS)
    def test_full_access_runs_a_save_without_a_card_and_says_so(
        self, bridge: Any, done: list[str], level_now: dict[str, al.Levels], kind: str
    ) -> None:
        level_now["levels"] = al.Levels(FULL, FULL)
        session, client = _mount(bridge, kind)
        try:
            seq = _call(client, "save_python_strategy", SAVE)
            result = client.wait_for(seq, 30.0)["result"]
            opened, resolved = _frames(session, 2)

            assert result["isError"] is False
            assert done == ["save ema_cross.py"]
            assert opened.answered_by == "level" and opened.level == "Full access"
            assert resolved == EngineRequestResolved(
                run_id="run-1", request_id=opened.request_id, decision="allow", source="level"
            )
        finally:
            client.close()
            session.close()

    @pytest.mark.parametrize("level", [ASK, AUTO])
    def test_below_full_access_a_save_waits_for_the_trader(
        self, bridge: Any, done: list[str], level_now: dict[str, al.Levels], level: str
    ) -> None:
        level_now["levels"] = al.Levels(level, level)
        session, client = _mount(bridge, levels.CLAUDE_CODE)
        try:
            seq = _call(client, "save_python_strategy", SAVE)
            (frame,) = _frames(session, 1)

            assert frame.answered_by is None and frame.level == al.LABELS[level]
            assert _still_waiting(client, seq) and done == ["inbox"]
        finally:
            client.close()
            session.close()

    def test_a_level_raised_while_the_bot_works_lets_its_next_save_run(
        self, bridge: Any, done: list[str], level_now: dict[str, al.Levels]
    ) -> None:
        session, client = _mount(bridge, levels.CODEX)
        try:
            first = _call(client, "save_python_strategy", SAVE)
            (asked,) = _frames(session, 1)
            approvals.answer("run-1", asked.request_id, user_id=USER, allow=False)
            client.wait_for(first, 30.0)
            session.take_live_frames()
            level_now["levels"] = al.Levels(FULL, FULL)
            second = _call(client, "save_python_strategy", {**SAVE, "filename": "two.py"})
            result = client.wait_for(second, 30.0)["result"]

            assert asked.answered_by is None
            assert result["isError"] is False and done == ["inbox", "save two.py"]
        finally:
            client.close()
            session.close()

    def test_on_the_trading_panel_an_order_still_waits_at_full_access(
        self, bridge: Any, done: list[str], level_now: dict[str, al.Levels]
    ) -> None:
        level_now["levels"] = al.Levels(FULL, FULL)
        session, client = _mount(bridge, levels.CLAUDE_CODE, surface="chart", bot_id=None)
        try:
            seq = _call(client, "place_order", ORDER)
            (frame,) = _frames(session, 1)

            assert frame.kind == "order" and frame.answered_by is None
            assert _still_waiting(client, seq) and done == ["inbox"]
        finally:
            client.close()
            session.close()

    def test_a_routine_s_save_at_ask_waits_and_then_expires_without_hanging(
        self, bridge: Any, done: list[str], level_now: dict[str, al.Levels]
    ) -> None:
        session, client = _mount(bridge, levels.CODEX, turn_origin="routine")
        try:
            seq = _call(client, "save_python_strategy", SAVE)
            (frame,) = _frames(session, 1)
            approvals.expire_due(now=frame.expires_at + 10**9)
            result = client.wait_for(seq, 30.0)["result"]

            assert frame.answered_by is None
            assert result["isError"] is True and "expired" in result["content"][0]["text"]
            assert done == ["inbox"]
        finally:
            client.close()
            session.close()


@pytest.fixture
def routine_bridge(store: Path, monkeypatch: Any) -> Iterator[Any]:
    """The bridge host offering the real routines toolkit alone, over the scratch store."""
    from services.agent import routines
    from services.agent.engines import bridge_host, bridge_tools
    from services.agent.tools.routines import RoutinesToolkit

    def tools(context: ToolContext, extras: Any = (), *, approvals: bool = False) -> Any:
        kit = RoutinesToolkit(context)
        functions, gated = bridge_tools.prepared_functions([kit], approvals=approvals)
        return bridge_tools.BridgeTools(functions, extras, gated, [kit])

    monkeypatch.setattr(routines, "trading_day", lambda _day: True)
    monkeypatch.setattr(bridge_host, "engine_tools", tools)
    monkeypatch.setattr("services.agent.inbox.engine_request_opened", lambda request: None)
    monkeypatch.setattr("services.agent.inbox.engine_request_ended", lambda decision: None)
    monkeypatch.setattr(approvals.audit, "record_decision", lambda *a, **k: 1)
    approvals.reset_state()
    bridge_host.stop()
    yield bridge_host
    bridge_host.stop()
    approvals.reset_state()


@requires_agno
class TestEngineRoutineCards:
    """Routine code runs as OpenAlgo's own user and a delete removes a routine for good:
    the trader approves each on its card, whatever the level, on every engine."""

    def _routine(self, bot_id: int) -> int:
        from services.agent import routines

        asked = {
            "name": "Close",
            "task": "Summarise the close",
            "schedule": {"kind": "daily", "at": "15:35", "days": "12345"},
        }
        made, failure = agent_db.create_routine(
            USER, bot_id, routines.checked(asked, creating=True)
        )
        assert made is not None, failure
        return int(made["id"])

    @pytest.mark.parametrize("commands_on", [True, False])
    @pytest.mark.parametrize("kind", ENGINE_KINDS)
    @pytest.mark.parametrize("tool", ["routine_code", "routine_delete"])
    def test_full_access_never_runs_routine_code_or_delete_without_the_trader(
        self, routine_bridge: Any, tool: str, kind: str, commands_on: bool
    ) -> None:
        bot_id = new_bot()
        settings.update(bot_id, USER, {"on": commands_on, "level": FULL})
        chat = new_chat(bot_id)
        kept = self._routine(bot_id)
        before = agent_db.list_routines(USER, bot_id)
        arguments: dict[str, Any] = (
            {"code": "print('x')\n", "name": "New", "when": "weekdays at 15:35"}
            if tool == "routine_code"
            else {"routine": kept}
        )
        context = ToolContext(api_key="k", conversation_id=chat, user_id=USER, bot_id=bot_id)
        session = routine_bridge.open_session(context, ask_trader=True)
        session.attach("run-1", kind)
        client = StdioMcpClient.from_entry(session.mcp_server)
        client.initialize(version="2025-06-18")
        try:
            assert al.current(USER, bot_id, chat) == al.Levels(FULL, FULL)
            seq = _call(client, tool, arguments)
            (frame,) = _frames(session, 1)

            assert isinstance(frame, EngineRequest) and frame.tool == tool
            assert frame.answered_by is None and frame.level == "Full access"
            assert _still_waiting(client, seq)
            assert session.take_live_frames() == []
            assert agent_db.list_routines(USER, bot_id) == before
        finally:
            client.close()
            session.close()


@pytest.mark.usefixtures("store")
class TestTradingPanelAndRoutines:
    def test_the_trading_panel_runs_at_the_built_in_bot_s_level(self) -> None:
        panel = new_chat(None, surface="chart")

        settings.update(None, USER, {"level": FULL})

        assert al.current(USER, None, panel) == al.Levels(FULL, FULL)

    def test_a_routine_s_run_chat_follows_its_bot_s_level(self) -> None:
        bot_id = new_bot()
        settings.update(bot_id, USER, {"level": AUTO})
        run_chat = new_chat(bot_id)

        assert al.current(USER, bot_id, run_chat) == al.Levels(AUTO, AUTO)
