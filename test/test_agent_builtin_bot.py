"""The built-in bot as a bot like any other: its row, its edits, and its turns.

Every agent table lives in a scratch SQLite file. No test calls a model: the
chat route's agent and stream are stubbed and record what they were given, and
an engine turn is stopped once its tools are opened.
"""

from __future__ import annotations

import sys
import types
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
import test_agent_bots as bot_tests
from agent_engines_harness import scratch_agent_db
from sqlalchemy import text
from sqlalchemy.exc import OperationalError

import blueprints.agent as agent_routes
from database import agent_db
from services.agent import automation_switches, bot_file, bots, learned_skills, memory
from services.agent.engines import bridge_host
from services.agent.engines import chat as engine_chat
from services.agent.engines.chat import TurnTools
from services.agent.tools import ToolContext

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "upgrade"))

import migrate_agent_builtin_bot as migration  # noqa: E402

pytestmark = pytest.mark.usefixtures("rollover_half_a_day_away")

USER = bot_tests.USER
API = bot_tests.API
routes = bot_tests.routes
two_connectors = bot_tests.two_connectors
call = bot_tests.call
chat = bot_tests.chat
new_bot = bot_tests.new_bot
model_row = bot_tests.model_row

GREEN_HEXAGON = {"color": "green", "face_color": None, "shape": "hexagon"}
#: Every API model kind; an engine is the other kind a model row can be.
API_KINDS = tuple(kind for kind in agent_db.PROVIDER_KINDS if kind != agent_db.ENGINE_PROVIDER_KIND)
BASE_URL = "http://127.0.0.1:11434/v1"
NARROW = {
    "toolkits": ["market"],
    "connectors": ["alpha"],
    "skills": ["openscript"],
    "may_trade": False,
}
SCOPE_FIELDS = (
    "toolkits",
    "connectors",
    "skills",
    "skill_toolkits",
    "skills_off",
    "trading_enabled",
    "web_search_enabled",
    "mcp_enabled",
    "paper",
)


@pytest.fixture
def store(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[None]:
    _session, cleanup = scratch_agent_db(monkeypatch, tmp_path)
    yield
    cleanup()


def stored(**values: Any) -> dict:
    """The built-in bot's row after the trader changed ``values``."""
    updated, failure = agent_db.update_bot(None, USER, bots.checked(values, creating=False))
    assert updated is not None, failure
    return updated


def look(row: dict) -> dict:
    return {field: row[field] for field in GREEN_HEXAGON}


def keep_setting(key: str, value: str) -> None:
    agent_db.db_session.add(agent_db.AgSetting(key=key, value=value))
    agent_db.db_session.commit()


def drop_row() -> None:
    agent_db.db_session.query(agent_db.AgBuiltinBot).delete()
    agent_db.db_session.commit()


def scope(context: ToolContext) -> dict[str, Any]:
    return {field: getattr(context, field) for field in SCOPE_FIELDS}


def test_every_field_a_bot_has_the_built_in_bot_has_too() -> None:
    own_only = {"id", "user_id", *agent_db.OWN_BOT_FIELDS}
    stamps = {"created_at", "updated_at"}
    bot_columns = {column.name for column in agent_db.AgBot.__table__.columns} - own_only
    builtin_columns = {column.name for column in agent_db.AgBuiltinBot.__table__.columns}

    assert builtin_columns - {"id"} == bot_columns
    assert set(agent_db.BUILTIN_BOT_FIELDS) == bot_columns - stamps
    assert set(bots.checked({"name": "x"}, creating=True)) == set(agent_db.BOT_FIELDS)


@pytest.mark.usefixtures("store")
class TestTheRow:
    def test_a_new_install_gets_the_green_hexagon_running_as_the_built_in_bot_always_ran(
        self,
    ) -> None:
        row = bots.payload(None, USER)

        assert row is not None
        assert look(row) == GREEN_HEXAGON
        assert (row["id"], row["name"], row["archived"]) == (None, "OpenAlgo", False)
        assert bots.builtin() == bots.Bot(id=None, name="OpenAlgo", may_trade=True)
        assert row["automations_on"] is True

    def test_an_upgrade_keeps_the_name_skills_and_switch_the_settings_held(self) -> None:
        drop_row()
        keep_setting(agent_db.SETTING_BUILTIN_BOT_NAME, "  bossbot ")
        keep_setting(agent_db.SETTING_BUILTIN_BOT_SKILLS, '["openscript"]')
        keep_setting(agent_db.SETTING_BUILTIN_BOT_AUTOMATIONS, "false")

        assert agent_db.settle_builtin_bot() == agent_db.BUILTIN_BOT_MADE

        row = bots.payload(None, USER)
        assert row is not None
        assert (row["name"], row["skills"], row["automations_on"]) == (
            "bossbot",
            ["openscript"],
            False,
        )
        assert look(row) == GREEN_HEXAGON
        assert bots.builtin() == bots.Bot(
            id=None, name="bossbot", skills=frozenset({"openscript"}), may_trade=True
        )

    def test_settling_again_changes_nothing_the_trader_set(self) -> None:
        mine = stored(color="blue", shape="circle", face_color="white", toolkits=["market"])
        keep_setting(agent_db.SETTING_BUILTIN_BOT_NAME, "an old name")

        assert agent_db.settle_builtin_bot() is None
        assert agent_db.settle_builtin_bot() is None

        assert bots.payload(None, USER) == mine

    def test_a_row_with_no_look_gets_the_green_hexagon_and_only_that(self) -> None:
        stored(name="Desk", color=None, shape=None)

        assert agent_db.settle_builtin_bot() == agent_db.BUILTIN_BOT_LOOK_GIVEN

        row = bots.payload(None, USER)
        assert row is not None and look(row) == GREEN_HEXAGON and row["name"] == "Desk"
        stored(color="blue", shape=None)
        assert agent_db.settle_builtin_bot() is None
        assert (bots.payload(None, USER) or {})["color"] == "blue"

    def test_a_row_that_cannot_be_read_refuses_the_turn_instead_of_running_on_defaults(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def locked(*_args: Any, **_kwargs: Any) -> Any:
            raise OperationalError("SELECT", {}, Exception("database is locked"))

        monkeypatch.setattr(agent_db.db_session, "query", locked)

        with pytest.raises(bots.BotUnreadable):
            bots.builtin()
        with pytest.raises(bots.BotUnreadable):
            bots.of_conversation(None, USER)

    def test_a_deleted_model_sends_the_built_in_bot_back_to_the_default(self) -> None:
        model_id = model_row("its-model")
        assert stored(model_id=model_id)["model_id"] == model_id

        assert agent_db.delete_model(model_id) == (True, None)

        assert bots.builtin().model_id is None

    def test_an_uploaded_skill_renamed_or_deleted_follows_on_the_built_in_bot(self) -> None:
        skill_md = "---\nname: option-plan\ndescription: Use when planning.\n---\nSize first.\n"
        pack = agent_db.UploadedPack(
            name="option-plan",
            description="Use when planning.",
            files={"SKILL.md": skill_md},
            sha256="0" * 64,
            size=len(skill_md),
        )
        assert agent_db.store_uploaded_skill(pack, replacing=False)[1] is None
        stored(skills=["flow-builder", "option-plan"])

        renamed = replace(pack, name="option-plan-uploaded")
        assert agent_db.rename_uploaded_skill("option-plan", renamed) is None
        assert bots.builtin().skills == frozenset({"flow-builder", "option-plan-uploaded"})

        assert agent_db.delete_uploaded_skill("option-plan-uploaded") is True
        assert bots.builtin().skills == frozenset({"flow-builder"})

    def test_the_built_in_bot_on_paper_counts_as_a_paper_bot(self) -> None:
        assert agent_db.any_paper_bot() is False

        stored(paper=True)

        assert agent_db.any_paper_bot() is True


class TestMigration:
    @pytest.fixture
    def old_store(self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[str]:
        """A database from before the row: a chat, a bot, the three settings, no table."""
        _session, cleanup = scratch_agent_db(monkeypatch, tmp_path)
        agent_db.create_conversation(USER, title="Old chat")
        new_bot()
        keep_setting(agent_db.SETTING_BUILTIN_BOT_NAME, "bossbot")
        keep_setting(agent_db.SETTING_BUILTIN_BOT_SKILLS, '["flow-builder"]')
        with agent_db.engine.begin() as connection:
            connection.execute(text("DROP TABLE ag_builtin_bot"))
        url = str(agent_db.engine.url)
        monkeypatch.setattr(migration, "get_database_url", lambda: url)
        monkeypatch.setenv("DATABASE_URL", url)
        yield url
        cleanup()

    def run(self, monkeypatch: pytest.MonkeyPatch, *args: str) -> int:
        monkeypatch.setattr(sys, "argv", ["migrate_agent_builtin_bot.py", *args])
        return migration.main()

    def test_status_reports_and_changes_nothing(
        self, old_store: str, monkeypatch: pytest.MonkeyPatch, capsys: Any
    ) -> None:
        assert self.run(monkeypatch, "--status") == 0

        said = capsys.readouterr().out
        assert "Would add the ag_builtin_bot table." in said
        assert "name 'bossbot', look green hexagon, skills flow-builder" in said
        assert migration.TABLE not in migration.tables(agent_db.engine)

    def test_it_runs_twice_and_the_second_run_changes_nothing(
        self, old_store: str, monkeypatch: pytest.MonkeyPatch, capsys: Any
    ) -> None:
        assert self.run(monkeypatch, "--status") == 0
        assert self.run(monkeypatch) == 0
        first = bots.payload(None, USER)
        assert self.run(monkeypatch) == 0

        said = capsys.readouterr().out
        assert "[OK] Added the ag_builtin_bot table" in said
        assert "[OK] Added its row: name 'bossbot'" in said
        assert "Already there: name 'bossbot'" in said
        assert first is not None and bots.payload(None, USER) == first
        assert look(first) == GREEN_HEXAGON
        assert (first["skills"], first["may_trade"], first["toolkits"]) == (
            ["flow-builder"],
            True,
            None,
        )
        assert [row["title"] for row in agent_db.list_conversations(USER)] == ["Old chat"]
        assert len(agent_db.list_bots(USER)) == 1

    def test_it_never_clobbers_what_the_trader_set(
        self, old_store: str, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        assert self.run(monkeypatch) == 0
        mine = stored(name="Desk", color="purple", shape="star", connectors=[])

        assert self.run(monkeypatch) == 0

        assert bots.payload(None, USER) == mine

    def test_it_asks_for_the_agent_tables_first(
        self, old_store: str, monkeypatch: pytest.MonkeyPatch, capsys: Any
    ) -> None:
        with agent_db.engine.begin() as connection:
            connection.execute(text("DROP TABLE ag_setting"))

        assert self.run(monkeypatch) == 1
        assert self.run(monkeypatch, "--status") == 0
        assert "Run migrate_agent.py first" in capsys.readouterr().out


class TestEditing:
    @pytest.mark.usefixtures("two_connectors")
    def test_every_field_of_a_bot_is_saved_on_the_built_in_bot_and_kept_in_its_history(
        self, routes: Any
    ) -> None:
        model_id = model_row("its-model")
        values = {
            "name": "Desk",
            "description": "Watches NIFTY",
            "instructions": "Only options.",
            "color": "purple",
            "face_color": "black",
            "shape": "star",
            "model_id": model_id,
            "reasoning_effort": "high",
            "toolkits": ["market"],
            "connectors": ["beta"],
            "may_trade": False,
            "paper": True,
        }

        status, body = call(routes, "patch", "/bots/builtin", values)

        assert status == 200, body
        listed = call(routes, "get", "/bots")[1]
        assert listed["data"] == []
        assert {field: listed["builtin"][field] for field in values} == values
        status, history = call(routes, "get", "/bots/builtin/changes")
        assert status == 200
        assert {row["field"] for row in history["data"]} >= {"name", "instructions", "toolkits"}

    def test_reset_look_returns_it_to_the_green_hexagon(self, routes: Any) -> None:
        assert call(routes, "patch", "/bots/builtin", {"color": "red", "shape": "egg"})[0] == 200

        status, body = call(routes, "patch", "/bots/builtin", dict(agent_db.BUILTIN_BOT_LOOK))

        assert status == 200 and look(body["data"]) == GREEN_HEXAGON

    def test_it_is_never_archived_or_deleted(self, routes: Any) -> None:
        status, body = call(routes, "patch", "/bots/builtin", {"archived": True})
        assert status == 409 and body["message"] == agent_db.BUILTIN_BOT_STAYS
        status, body = call(routes, "delete", "/bots/builtin")
        assert status == 409 and body["message"] == agent_db.BUILTIN_BOT_STAYS
        assert agent_db.update_bot(None, USER, {"archived": True}) == (
            None,
            agent_db.BUILTIN_BOT_STAYS,
        )

        assert call(routes, "patch", "/bots/builtin", {"archived": False})[0] == 200
        assert bots.builtin().archived is False
        chat(routes)
        assert len(routes.built) == 1

    def test_its_automations_switch_is_a_field_of_its_row(self, routes: Any) -> None:
        assert automation_switches.set_bot(USER, None, False) is None

        assert (bots.payload(None, USER) or {})["automations_on"] is False
        assert agent_db.automations_on_now(None) is False
        assert call(routes, "get", "/bots/builtin/automations")[1]["data"]["on"] == {
            "builtin": False
        }

    def test_its_file_carries_its_name_look_job_and_tools(self, routes: Any) -> None:
        values = {
            "name": "Desk",
            "description": "Watches NIFTY",
            "instructions": "Only options.",
            "color": "purple",
            "shape": "star",
            "toolkits": ["market"],
        }
        assert call(routes, "patch", "/bots/builtin", values)[0] == 200

        response = routes.client.get(f"{API}/bots/builtin/export")

        assert response.status_code == 200
        exported = response.get_json()["bot"]
        assert {field: exported[field] for field in values} == values
        assert bot_file.file_name("Desk") in response.headers["Content-Disposition"]

    def test_its_memory_journal_and_skills_are_kept_under_key_0(self, routes: Any) -> None:
        assert memory.owner_bot(None) == agent_db.BUILTIN_BOT_KEY == 0
        other = new_bot()
        notes = "- 2026-12-14 \u00b7 trades NIFTY only"
        status, body = call(routes, "put", "/bots/builtin/memory", {"notes": notes, "revision": 0})
        assert status == 200, body
        skill, failure = agent_db.write_learned_skill(
            USER,
            agent_db.BUILTIN_BOT_KEY,
            "morning-scan",
            learned_skills.checked("morning-scan", "Use when scanning", "- Gap first"),
            expected_revision=0,
            actor="person",
            summary="Added by you",
        )
        assert skill, failure
        result, failure = agent_db.add_message(
            bot_tests.conversation(), "assistant", "Bought one lot of NIFTY"
        )
        assert result is not None, failure

        kept = agent_db.read_memory(USER, agent_db.BUILTIN_BOT_KEY)
        assert kept is not None and kept.notes == notes
        assert call(routes, "get", "/bots/builtin/memory")[1]["data"]["notes"] == notes
        listed = call(routes, "get", "/bots/builtin/skills")[1]["data"]
        assert [found["name"] for found in listed] == ["morning-scan"]
        replies = call(routes, "get", "/bots/builtin/journal")[1]["data"]["replies"]
        assert [reply["text"] for reply in replies] == ["Bought one lot of NIFTY"]
        exported = routes.client.get(f"{API}/bots/builtin/export?memory=1").get_json()["bot"]
        assert [found["name"] for found in exported["skills"]] == ["morning-scan"]
        assert exported["memory"] == notes

        theirs = call(routes, "get", f"/bots/{other['id']}/memory")[1]["data"]["notes"]
        assert theirs == "", "the built-in bot's notes reached another bot"
        assert call(routes, "get", f"/bots/{other['id']}/skills")[1]["data"] == []
        assert call(routes, "get", f"/bots/{other['id']}/journal")[1]["data"]["replies"] == []
        assert call(routes, "get", "/bots/nobot/memory")[0] == 404


def engine_turn(routes: Any, monkeypatch: pytest.MonkeyPatch, kind: str, **body: Any) -> Any:
    """Start an engine turn of ``kind`` and stop it once its tools are opened.

    Returns:
        The context the engine's tools were opened with, and the prompt sections.
    """
    seen: dict[str, Any] = {}

    def open_tools(asked: ToolContext, _spec: Any, *, orders: bool) -> TurnTools:
        seen["context"] = asked
        return TurnTools(bridge=bot_tests.NO_BRIDGE, sections=())

    def claim(_turn: Any, **kwargs: Any) -> None:
        seen["sections"] = [section.key for section in kwargs["tools"].sections]
        raise engine_chat.EngineRefusal("stopped before the engine", status=503)

    monkeypatch.setattr(
        engine_chat,
        "check_turn",
        lambda *_a, **_k: types.SimpleNamespace(
            spec=types.SimpleNamespace(kind=kind), target=types.SimpleNamespace(model=None)
        ),
    )
    monkeypatch.setattr(agent_routes.quick_model, "for_engine", lambda *_a, **_k: None)
    monkeypatch.setattr(engine_chat, "effort_for", lambda *_a: None)
    monkeypatch.setattr(agent_routes, "_engine_sign_in_command", lambda _kind: None)
    monkeypatch.setattr(engine_chat, "open_tools", open_tools)
    monkeypatch.setattr(engine_chat, "claim", claim)

    response = routes.client.post(f"{API}/chat/stream", json={"message": "Hello", **body})

    assert response.status_code == 503, response.get_data(as_text=True)
    return seen["context"]


def engine_model(kind: str) -> int:
    created, failure = agent_db.create_model(
        {"provider_kind": "engine", "model_name": f"{kind}/default", "display_name": kind}
    )
    assert created is not None, failure
    return int(created["id"])


@pytest.mark.usefixtures("two_connectors")
class TestTurns:
    """The built-in bot's toolkits, connectors and skills limit a turn as another bot's do."""

    def test_an_api_chat_turn(self, routes: Any) -> None:
        stored(**NARROW)
        bot = new_bot(**NARROW)

        chat(routes, trading_enabled=True)
        chat(routes, bot_id=bot["id"], trading_enabled=True)

        (builtin_turn, _), (bot_turn, _) = routes.built
        assert scope(builtin_turn) == scope(bot_turn)
        assert builtin_turn.toolkits is not None and "market" in builtin_turn.toolkits
        assert "options" not in builtin_turn.toolkits
        assert builtin_turn.connectors == {"alpha"}
        assert builtin_turn.skills == frozenset({"openscript"})
        assert builtin_turn.trading_enabled is False

    def test_a_trading_panel_turn(self, routes: Any) -> None:
        stored(**NARROW, instructions="Only NIFTY.")

        bot_tests.chat(routes, surface="chart", trading_enabled=True)

        ((asked, kwargs),) = routes.built
        assert asked.toolkits is not None and "market" in asked.toolkits
        assert "options" not in asked.toolkits
        assert asked.connectors == {"alpha"}
        assert asked.trading_enabled is False
        assert "openscript" in asked.skills
        (section,) = [s for s in kwargs["extra_sections"] if s.key == bots.SECTION_KEY]
        assert section.body.endswith("Only NIFTY.")

    @pytest.mark.parametrize("provider_kind", API_KINDS)
    def test_a_spoken_question_runs_on_the_built_in_bots_api_model(
        self, routes: Any, provider_kind: str
    ) -> None:
        own = model_row("its-model", provider_kind=provider_kind, base_url=BASE_URL)
        stored(model_id=own)
        chat_id = bot_tests.conversation()

        bot_tests.chat(routes, conversation_id=chat_id, surface="chat")
        bot_tests.chat(routes, conversation_id=chat_id, surface="voice")
        bot_tests.chat(routes, surface="voice")

        assert [kwargs["model_id"] for _asked, kwargs in routes.built] == [own, own, own]

    @pytest.mark.parametrize("provider_kind", API_KINDS)
    def test_a_spoken_question_runs_on_a_named_bots_api_model(
        self, routes: Any, provider_kind: str
    ) -> None:
        own = model_row("its-model", provider_kind=provider_kind, base_url=BASE_URL)
        bot = new_bot(model_id=own)

        bot_tests.chat(
            routes, conversation_id=bot_tests.conversation(bot_id=bot["id"]), surface="voice"
        )

        ((_, spoken),) = routes.built
        assert spoken["model_id"] == own

    def test_a_spoken_question_runs_on_the_chats_own_model_or_the_one_it_names(
        self, routes: Any
    ) -> None:
        stored(model_id=model_row("its-model"))
        chat_id = bot_tests.conversation()
        moved_to = model_row("chat-model")
        named = model_row("named-model")
        assert agent_db.set_conversation_model(chat_id, USER, moved_to)[1] is None

        bot_tests.chat(routes, conversation_id=chat_id, surface="voice")
        bot_tests.chat(routes, conversation_id=chat_id, surface="voice", model_id=named)

        assert [kwargs["model_id"] for _asked, kwargs in routes.built] == [moved_to, named]

    @pytest.mark.parametrize("kind", ["claude_code", "codex"])
    def test_a_spoken_question_to_a_bot_on_an_engine_is_refused_as_engines_refuse_it(
        self, routes: Any, kind: str
    ) -> None:
        stored(model_id=engine_model(kind))

        response = routes.client.post(
            f"{API}/chat/stream", json={"message": "Hello", "surface": "voice"}
        )

        assert response.status_code == 400, response.get_data(as_text=True)
        assert response.get_json()["message"] == engine_chat.CHAT_ONLY
        assert routes.built == [], "it ran on the default model instead of its bot's"

    def test_a_trading_panel_turn_runs_on_the_built_in_bots_api_model(self, routes: Any) -> None:
        own = model_row("its-model")
        stored(model_id=own)

        bot_tests.chat(routes, surface="chart")

        ((_, on_its_model),) = routes.built
        assert on_its_model["model_id"] == own

    @pytest.mark.parametrize("kind", ["claude_code", "codex"])
    def test_a_trading_panel_turn_runs_on_the_built_in_bots_engine(
        self, routes: Any, monkeypatch: pytest.MonkeyPatch, kind: str
    ) -> None:
        stored(**NARROW, model_id=engine_model(kind))

        turn = engine_turn(routes, monkeypatch, kind, surface="chart", trading_enabled=True)

        assert turn.surface == "chart"
        assert turn.connectors == {"alpha"}
        assert "openscript" in turn.skills
        assert turn.trading_enabled is False

    @pytest.mark.parametrize("kind", ["claude_code", "codex"])
    def test_an_engine_turn(self, routes: Any, monkeypatch: pytest.MonkeyPatch, kind: str) -> None:
        engine = engine_model(kind)
        stored(**NARROW, model_id=engine)
        bot = new_bot(**NARROW, model_id=engine)

        builtin_turn = engine_turn(routes, monkeypatch, kind, trading_enabled=True)
        bot_turn = engine_turn(routes, monkeypatch, kind, bot_id=bot["id"], trading_enabled=True)

        assert scope(builtin_turn) == scope(bot_turn)
        assert builtin_turn.connectors == {"alpha"}
        assert builtin_turn.trading_enabled is False
        sessions = [bridge_host.open_session(turn) for turn in (builtin_turn, bot_turn)]
        try:
            offered, bots_offered = (set(session.allowed_tools) for session in sessions)
        finally:
            for session in sessions:
                session.close()
            bridge_host.stop()
        assert offered == bots_offered
        assert not any("placeorder" in name for name in offered)
