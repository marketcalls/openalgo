"""Bots: what is stored, what a bot's run is offered and taught, and the routes.

Every agent table lives in a scratch SQLite file. No test calls a model: the
chat route's agent and stream are stubbed and record what they were given.
"""

from __future__ import annotations

import re
import types
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from agent_connector_fakes import connector
from agent_engines_harness import agent_app, scratch_agent_db, signed_in
from sqlalchemy.exc import OperationalError

import blueprints.agent as agent_routes
from database import agent_db, agent_engines_db
from limiter import limiter
from services.agent import (
    bot_history,
    bot_profile,
    bot_setup,
    bots,
    events,
    learned_skills,
    memory,
    prompts,
)
from services.agent import tools as agent_tools
from services.agent.commands.levels import CommandGrant
from services.agent.engines import chat as engine_chat
from services.agent.engines.chat import TurnTools
from services.agent.mcp import prompt as mcp_prompt
from services.agent.mcp import registry
from services.agent.skills import catalog
from services.agent.skills import registry as skill_registry
from services.agent.skills.prompt import off_section, skills_section
from services.agent.tools import ToolContext
from services.agent.tools.memory import MemoryToolkit
from utils import stream_registry

pytestmark = pytest.mark.usefixtures("rollover_half_a_day_away")

USER = "bots-tests"
OTHER = "someone-else"
API = "/agent/api"
DONE = 'data: {"type": "done", "reason": "stop"}\n\n'
NO_BRIDGE: Any = None


@pytest.fixture
def store(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[None]:
    _session, cleanup = scratch_agent_db(monkeypatch, tmp_path)
    yield
    cleanup()


@pytest.fixture
def two_connectors(monkeypatch: pytest.MonkeyPatch) -> None:
    pinned = (connector("alpha"), connector("beta"))
    monkeypatch.setattr(registry, "connectors", lambda: pinned)


def model_row(name: str = "gpt-test", **extra: Any) -> int:
    created, failure = agent_db.create_model(
        {"provider_kind": "openai", "model_name": name, "display_name": name, **extra}
    )
    assert created is not None, failure
    return int(created["id"])


def new_bot(user: str = USER, **values: Any) -> dict:
    created, failure = agent_db.create_bot(
        user, bots.checked({"name": "Options desk", **values}, creating=True)
    )
    assert created is not None, failure
    return created


def conversation(user: str = USER, bot_id: int | None = None) -> int:
    created, failure = agent_db.create_conversation(user, title="t", bot_id=bot_id)
    assert created is not None, failure
    return int(created["id"])


def paused_on(chat_id: int, run_id: str = "paused", user: str = USER) -> None:
    """The Inbox item of a run paused on a call, as its turn's end opens it."""
    opened = agent_db.open_inbox_item(
        user,
        None,
        chat_id,
        agent_db.NewInboxItem(
            kind="approval",
            origin="chat",
            subject="Buy one lot",
            text="Buy one lot.",
            card={"source": "api", "requirements": []},
            run_id=run_id,
        ),
    )
    assert opened is not None


def context(**values: Any) -> ToolContext:
    asked: dict[str, Any] = {
        "conversation_id": 7,
        "trading_enabled": True,
        "web_search_enabled": True,
        "mcp_enabled": True,
    }
    return ToolContext(api_key="k", **{**asked, **values})


@pytest.mark.usefixtures("store")
class TestStore:
    def test_a_chat_naming_a_bot_that_is_gone_never_runs_as_the_built_in_bot(self) -> None:
        with pytest.raises(bots.BotUnreadable):
            bots.of_conversation({"bot_id": 999}, USER)

    def test_a_bot_that_cannot_be_read_is_an_error_not_a_missing_bot(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        bot = new_bot(paper=True)

        def locked(*_args: Any, **_kwargs: Any) -> Any:
            raise OperationalError("SELECT", {}, Exception("database is locked"))

        monkeypatch.setattr(agent_db.db_session, "query", locked)

        with pytest.raises(OperationalError):
            agent_db.get_bot(bot["id"], USER)
        with pytest.raises(bots.BotUnreadable):
            bots.of_conversation({"bot_id": bot["id"]}, USER)

    def test_a_bot_is_listed_only_to_its_owner_in_its_order(self) -> None:
        second = new_bot(name="Second", position=2)
        first = new_bot(name="First", position=1)
        new_bot(OTHER, name="Theirs")

        assert [row["id"] for row in agent_db.list_bots(USER)] == [first["id"], second["id"]]
        assert agent_db.get_bot(first["id"], OTHER) is None

    def test_a_new_bot_may_not_trade_and_uses_every_tool(self) -> None:
        created = new_bot()

        assert created["may_trade"] is False
        assert created["toolkits"] is None
        assert created["connectors"] is None
        assert created["model_id"] is None

    def test_a_bot_keeps_its_shape(self) -> None:
        created = new_bot(shape="ghost")

        updated, failure = agent_db.update_bot(
            created["id"], USER, bots.checked({"shape": "star"}, creating=False)
        )

        assert created["shape"] == "ghost"
        assert failure is None and updated is not None and updated["shape"] == "star"
        assert new_bot()["shape"] is None

    def test_an_update_changes_only_the_fields_it_names(self) -> None:
        created = new_bot(instructions="Watch NIFTY.")

        updated, failure = agent_db.update_bot(
            created["id"], USER, bots.checked({"name": "Renamed"}, creating=False)
        )

        assert failure is None and updated is not None
        assert updated["name"] == "Renamed"
        assert updated["instructions"] == "Watch NIFTY."

    def test_deleting_a_bot_keeps_its_chats_under_the_built_in_bot(self) -> None:
        created = new_bot()
        kept = conversation(bot_id=created["id"])

        assert agent_db.delete_bot(created["id"], USER) == (True, None)

        row = agent_db.get_conversation(kept, USER)
        assert row is not None and row.bot_id is None
        assert agent_db.delete_bot(created["id"], USER) == (False, agent_db.BOT_NOT_FOUND)

    def test_somebody_else_cannot_change_or_delete_a_bot(self) -> None:
        created = new_bot()

        assert agent_db.update_bot(created["id"], OTHER, {"name": "x"}) == (
            None,
            agent_db.BOT_NOT_FOUND,
        )
        assert agent_db.delete_bot(created["id"], OTHER) == (False, agent_db.BOT_NOT_FOUND)

    def test_the_chat_list_filters_by_bot(self) -> None:
        created = new_bot()
        mine = conversation(bot_id=created["id"])
        builtin = conversation()

        def ids(of_bot: agent_db.OfBot | None) -> set[int]:
            return {row["id"] for row in agent_db.list_conversations(USER, of_bot=of_bot)}

        assert ids(agent_db.OfBot(created["id"])) == {mine}
        assert ids(agent_db.OfBot(None)) == {builtin}
        assert ids(None) == {mine, builtin}

    def test_deleting_a_model_sends_its_bots_and_chats_back_to_the_default(self) -> None:
        model_id = model_row()
        bot = new_bot(model_id=model_id)
        chat = conversation(bot_id=bot["id"])
        assert agent_db.set_conversation_model(chat, USER, model_id)[0] is not None

        assert agent_db.delete_model(model_id) == (True, None)

        stored_bot = agent_db.get_bot(bot["id"], USER)
        stored_chat = agent_db.get_conversation(chat, USER)
        assert stored_bot is not None and stored_bot.model_id is None
        assert stored_chat is not None and stored_chat.model_id is None

    def test_a_chat_keeps_its_own_model_until_set_back(self) -> None:
        chat = conversation()
        model_id = model_row()

        moved, failure = agent_db.set_conversation_model(chat, USER, model_id)
        assert failure is None and moved is not None and moved["model_id"] == model_id

        back, _failure = agent_db.set_conversation_model(chat, USER, None)
        assert back is not None and back["model_id"] is None


@pytest.mark.usefixtures("store")
class TestChecked:
    def test_a_name_is_required(self) -> None:
        with pytest.raises(ValueError, match="name is required"):
            bots.checked({"name": "  "}, creating=True)

    def test_instructions_are_capped(self) -> None:
        with pytest.raises(ValueError, match="instructions is longer"):
            bots.checked(
                {"name": "x", "instructions": "a" * (bots.INSTRUCTIONS_CHARS + 1)}, creating=True
            )

    def test_a_toolkit_that_does_not_exist_is_refused(self) -> None:
        with pytest.raises(ValueError, match="toolkits names what does not exist: nope"):
            bots.checked({"name": "x", "toolkits": ["market", "nope"]}, creating=True)

    def test_a_toolkit_of_another_surface_is_refused(self) -> None:
        chart_only = {
            spec.key
            for spec in agent_tools.registered_specs()
            if agent_tools.SURFACE_CHAT not in spec.surfaces
        }
        for key in chart_only:
            with pytest.raises(ValueError, match="does not exist"):
                bots.checked({"name": "x", "toolkits": [key]}, creating=True)

    @pytest.mark.usefixtures("two_connectors")
    def test_a_connector_that_does_not_exist_is_refused(self) -> None:
        assert bots.checked({"name": "x", "connectors": ["beta", "alpha"]}, creating=True)[
            "connectors"
        ] == ["alpha", "beta"]
        with pytest.raises(ValueError, match="connectors names what does not exist: gamma"):
            bots.checked({"name": "x", "connectors": ["gamma"]}, creating=True)

    def test_a_model_must_be_enabled(self) -> None:
        enabled = model_row("on")
        disabled = model_row("off", enabled=False)

        assert bots.checked({"name": "x", "model_id": enabled}, creating=True)["model_id"] == (
            enabled
        )
        with pytest.raises(ValueError, match="no enabled model"):
            bots.checked({"name": "x", "model_id": disabled}, creating=True)
        with pytest.raises(ValueError, match="model's id"):
            bots.checked({"name": "x", "model_id": True}, creating=True)

    def test_an_effort_must_be_known(self) -> None:
        with pytest.raises(ValueError, match="reasoning_effort"):
            bots.checked({"name": "x", "reasoning_effort": "max"}, creating=True)

    def test_trading_and_paper_are_true_or_false_never_a_string(self) -> None:
        for flag in ("may_trade", "paper"):
            assert bots.checked({flag: False}, creating=False) == {flag: False}
            for wrong in ("false", "true", 0, 1, None):
                with pytest.raises(ValueError, match=f"{flag} must be true or false"):
                    bots.checked({flag: wrong}, creating=False)

    def test_an_update_checks_only_what_it_names(self) -> None:
        assert bots.checked({"may_trade": True}, creating=False) == {"may_trade": True}

    def test_a_face_is_white_black_or_cut_out(self) -> None:
        for face in ("white", "black", None):
            assert bots.checked({"face_color": face}, creating=False) == {"face_color": face}
        assert bots.checked({"name": "x"}, creating=True)["face_color"] is None
        with pytest.raises(ValueError, match="face_color must be one of white, black, or null"):
            bots.checked({"face_color": "red"}, creating=False)

    def test_a_bot_is_archived_and_restored_and_its_history_says_so(self) -> None:
        created = new_bot()
        assert created["archived"] is False

        archived, failure = agent_db.update_bot(
            created["id"],
            USER,
            bots.checked({"archived": True}, creating=False),
            journal=bot_history.changes,
        )
        assert failure is None and archived is not None and archived["archived"] is True
        assert bots.by_id(created["id"], USER) == replace(bots.from_row(created), archived=True)
        agent_db.update_bot(created["id"], USER, {"archived": False}, journal=bot_history.changes)

        history = agent_db.bot_changes(USER, created["id"])
        assert history is not None
        assert [row["summary"] for row in history] == ["Restored", "Archived"]
        with pytest.raises(ValueError, match="archived must be true or false"):
            bots.checked({"archived": "yes"}, creating=False)

    def test_a_shape_is_one_of_the_bodies_or_the_candle(self) -> None:
        for shape in (*bots.BODY_SHAPES, None):
            assert bots.checked({"shape": shape}, creating=False) == {"shape": shape}
        assert bots.checked({"name": "x"}, creating=True)["shape"] is None
        with pytest.raises(ValueError, match="shape must be one of candle, circle"):
            bots.checked({"shape": "triangle"}, creating=False)


@pytest.mark.usefixtures("store")
class TestOwnProfile:
    @pytest.fixture
    def told(self, monkeypatch: pytest.MonkeyPatch) -> list[str]:
        published: list[str] = []
        monkeypatch.setattr(events, "publish", lambda event, data=None: published.append(event))
        return published

    def test_a_bot_renames_itself_and_its_history_says_the_bot_did(self, told: list[str]) -> None:
        created = new_bot(description="Options")
        tools = MemoryToolkit(context(user_id=USER, bot_id=created["id"]))

        reply = tools.profile_update(name="  Desk two ", description="Options and futures")

        assert "Your name is now Desk two." in reply
        assert "Your description is now: Options and futures" in reply
        renamed = bots.by_id(created["id"], USER)
        assert renamed is not None
        assert (renamed.name, renamed.description) == ("Desk two", "Options and futures")
        history = agent_db.bot_changes(USER, created["id"])
        assert history is not None
        assert {(row["field"], row["actor"]) for row in history} == {
            ("name", "bot"),
            ("description", "bot"),
        }
        assert told == [events.BOTS]

    def test_the_built_in_bot_renames_itself_and_answers_to_the_new_name(
        self, told: list[str]
    ) -> None:
        tools = MemoryToolkit(context(user_id=USER, bot_id=None))

        assert "Your name is now bossbot." in tools.profile_update(name="bossbot")

        assert bots.builtin_name() == "bossbot"
        assert bots.by_id(None, USER) == replace(bots.builtin(), name="bossbot")
        assert bots.section(bots.builtin()).body == "Your name is bossbot."
        history = agent_db.bot_changes(USER, agent_db.BUILTIN_BOT_KEY)
        assert history is not None
        assert [(row["field"], row["actor"]) for row in history] == [("name", "bot")]
        assert told == [events.BOTS]

    def test_the_built_in_bot_describes_itself_as_another_bot_does(self, told: list[str]) -> None:
        tools = MemoryToolkit(context(user_id=USER, bot_id=None))

        reply = tools.profile_update(description="Watches NIFTY options")

        assert "Your description is now: Watches NIFTY options" in reply
        assert bots.builtin().description == "Watches NIFTY options"
        assert told == [events.BOTS]

    def test_a_change_that_cannot_be_made_is_refused_in_words_the_bot_can_use(
        self, told: list[str]
    ) -> None:
        bot_id = new_bot()["id"]
        builtin_tools = MemoryToolkit(context(user_id=USER, bot_id=None))
        bot_tools = MemoryToolkit(context(user_id=USER, bot_id=bot_id))

        assert "Give a new name, a new description, or both." in bot_tools.profile_update()
        assert "Give a new name" in builtin_tools.profile_update()
        assert bot_setup.OUTSIDE_SETUP in builtin_tools.profile_update(instructions="Be brief")
        assert f"longer than {bots.NAME_CHARS}" in bot_tools.profile_update(name="x" * 81)
        with pytest.raises(bot_profile.ProfileRefusal, match=re.escape(agent_db.BOT_NOT_FOUND)):
            bot_profile.update(OTHER, bot_id, name="Mine now")
        assert bots.builtin_name() == bots.BUILTIN_NAME
        assert told == []


class TestScope:
    @pytest.mark.usefixtures("store")
    def test_the_built_in_bot_changes_only_the_skills_of_the_context(self) -> None:
        asked = context()

        scoped = bots.scoped(asked, bots.builtin())

        assert replace(scoped, skill_toolkits=frozenset(), skills_off=()) == asked
        assert scoped.skills == frozenset()
        assert [name for name, _title in scoped.skills_off] == [
            "openscript",
            "flow-builder",
            "backtesting",
        ]
        assert scoped.skill_toolkits == {bots.SKILL_CARD_TOOLKIT}

    @pytest.mark.parametrize("commands_on", [False, True], ids=["commands off", "commands on"])
    def test_a_bot_offers_only_its_toolkits(self, commands_on: bool, tmp_path: Path) -> None:
        bot = bots.Bot(id=1, name="b", toolkits=frozenset({"market", "symbols"}), may_trade=True)
        grant = CommandGrant(level="ask", folder=str(tmp_path), bot_id=1, bot_name="b")
        asked = context(commands=grant if commands_on else None)

        keys = {spec.key for spec in agent_tools.select_specs(bots.scoped(asked, bot))}

        offered = {"market", "symbols", bots.ORDERS_TOOLKIT, bots.SETTING_TOOLKIT}
        offered |= {bots.SHOW_DATA_TOOLKIT, bots.SKILL_CARD_TOOLKIT, bots.USAGE_TOOLKIT}
        assert keys == offered | ({bots.COMMANDS_TOOLKIT} if commands_on else set())

    def test_may_trade_alone_decides_the_order_tools(self) -> None:
        with pytest.raises(ValueError, match="does not exist: orders"):
            bots.checked({"name": "x", "toolkits": ["market", "orders"]}, creating=True)
        assert bots.ORDERS_TOOLKIT not in bots.toolkit_choices()

    def test_a_bot_that_may_not_trade_never_gets_the_order_tools(self) -> None:
        bot = bots.Bot(id=1, name="b", may_trade=False)

        scoped = bots.scoped(context(), bot)

        assert scoped.trading_enabled is False
        assert "orders" not in {spec.key for spec in agent_tools.select_specs(scoped)}

    def test_may_trade_never_turns_trading_on(self) -> None:
        bot = bots.Bot(id=1, name="b", may_trade=True)

        assert bots.scoped(context(trading_enabled=False), bot).trading_enabled is False

    def test_without_their_toolkits_the_web_and_connector_switches_go_off(self) -> None:
        bot = bots.Bot(id=1, name="b", toolkits=frozenset({"market"}))

        scoped = bots.scoped(context(), bot)

        assert scoped.web_search_enabled is False
        assert scoped.mcp_enabled is False

    @pytest.mark.usefixtures("two_connectors")
    def test_a_bot_reaches_only_its_connectors_and_is_taught_only_those(self) -> None:
        offered = registry.connectors_for_surface("chat", frozenset({"beta"}))
        section = mcp_prompt.mcp_prompt_section("chat", connectors=frozenset({"beta"}))

        assert [item.spec.key for item in offered] == ["beta"]
        assert section is not None
        assert "- beta (BETA)" in section.body
        assert "alpha" not in section.body
        assert mcp_prompt.mcp_prompt_section("chat", connectors=frozenset()) is None


def tool_owners(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> dict[str, str]:
    _session, cleanup = scratch_agent_db(monkeypatch, tmp_path)
    owners: dict[str, str] = {}
    try:
        for surface in sorted(agent_tools.ALL_SURFACES):
            asked = context(
                surface=surface,
                mcp_enabled=False,
                skills=frozenset({"openscript"}),
                skill_toolkits=skill_registry.brought_toolkits(),
                skills_off=(("flow-builder", "Flow"),),
            )
            for spec in agent_tools.select_specs(asked):
                for toolkit in agent_tools.build_toolkits(asked, only={spec.key}):
                    for name in toolkit.functions:
                        owners.setdefault(name, spec.key)
    finally:
        cleanup()
    return owners


def every_section_a_bot_is_taught() -> list[prompts.PromptSection]:
    index = learned_skills.index_of(
        [agent_db.LearnedSkill("trade-plan", "Use when planning a trade", "- Size first")]
    )
    built_in_skills = skills_section(
        catalog.loaded(skill_registry.builtin_names(), agent_tools.SURFACE_CHAT)
    )
    assert index is not None and built_in_skills is not None
    found: list[prompts.PromptSection] = []
    pending = [
        *prompts.sections_for(agent_tools.SURFACE_CHAT),
        prompts.ENGINE_SDK_SECTION,
        prompts.ENGINE_BRIDGE_SDK_SECTION,
        prompts.ENGINE_LIVE_SECTION,
        prompts.ENGINE_OPENUI_SECTION,
        memory.RULES,
        bot_setup.SECTION,
        index,
        built_in_skills,
        off_section((("openscript", "OpenScript"),), card=True),
        off_section((("openscript", "OpenScript"),), card=False),
    ]
    while pending:
        section = pending.pop()
        if section not in found:
            found.append(section)
        if section.fallback is not None:
            pending.append(section.fallback)
    return found


class TestPromptTies:
    def test_each_section_is_tied_to_the_toolkits_whose_tools_it_names(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        owners = tool_owners(monkeypatch, tmp_path)
        assert len(owners) > 20

        for section in every_section_a_bot_is_taught():
            named = {name for name in owners if re.search(rf"\b{re.escape(name)}\b", section.body)}
            assert section.toolkits == {owners[name] for name in named}, (
                f"{section.key} names {sorted(named)}"
            )

    def test_a_bot_without_a_sections_toolkits_is_not_taught_it(self) -> None:
        text = prompts.build_system_prompt(toolkits=frozenset({"market"}))

        assert prompts.INDICATORS_SECTION.title not in text
        assert prompts.OPENUI_LANG_SECTION.title not in text
        assert prompts.SDK_GUIDE_TOOL not in text
        assert prompts.OPENALGO_SDK_SECTION.title in text

    def test_every_toolkit_keeps_the_prompt_as_it_was(self) -> None:
        every = prompts.build_system_prompt(
            toolkits=frozenset(bots.toolkit_choices()) | bots.ALWAYS_OFFERED
        )

        assert every == prompts.build_system_prompt()

    def test_an_engine_bot_without_the_sdk_guide_gets_the_reference(self) -> None:
        text = prompts.build_engine_system_prompt(read_tools=True, toolkits=frozenset({"market"}))

        assert prompts.SDK_GUIDE_TOOL not in text
        assert "the `openalgo` SDK is the only supported way" in text

    def test_the_bot_section_names_the_bot_and_carries_its_job_and_instructions(self) -> None:
        bot = bots.Bot(
            id=3,
            name="Options desk",
            description=" Options only ",
            instructions="  Only talk about options.  ",
        )

        section = bots.section(bot)

        assert section.title == "YOU ARE OPTIONS DESK"
        assert section.body == (
            "Your name is Options desk.\nYour job: Options only\n\nOnly talk about options."
        )
        assert bots.section(bots.Bot(id=None, name="OpenAlgo")).body == "Your name is OpenAlgo."
        assert bots.section(bots.Bot(id=3, name="x", instructions=" ")).body == "Your name is x."


@pytest.fixture
def routes(
    monkeypatch: pytest.MonkeyPatch, store: None, rollover_half_a_day_away: None
) -> Iterator[types.SimpleNamespace]:
    """The agent blueprint with a default API model whose agent and stream are stubbed."""
    monkeypatch.setattr(limiter, "enabled", False)
    monkeypatch.setattr(agent_routes, "_openalgo_api_key", lambda _username: "oa-test-key")
    stream_registry._reset_for_tests()
    built: list[tuple[ToolContext, dict]] = []

    def build_agent(asked: ToolContext, **kwargs: Any) -> object:
        built.append((asked, kwargs))
        return object()

    monkeypatch.setattr(agent_routes.builder, "build_agent", build_agent)
    monkeypatch.setattr(agent_routes.agent_stream, "stream_run", lambda *_a, **_k: iter([DONE]))
    default = model_row("default-model")
    assert agent_db.record_model_test(default, True) == (True, None)
    assert agent_db.set_default_model(default) == (True, None)
    client = signed_in(agent_app(), USER)
    yield types.SimpleNamespace(client=client, built=built, default=default)
    stream_registry._reset_for_tests()


def call(routes: types.SimpleNamespace, method: str, path: str, body: Any = None) -> Any:
    response = getattr(routes.client, method)(f"{API}{path}", json=body)
    return response.status_code, response.get_json(silent=True)


def chat(routes: types.SimpleNamespace, **body: Any) -> int:
    response = routes.client.post(f"{API}/chat/stream", json={"message": "Hello", **body})
    assert response.status_code == 200, response.get_data(as_text=True)
    response.get_data()
    return response.status_code


class TestRoutes:
    def test_a_chat_has_a_page_address_of_its_own(self) -> None:
        from flask import Flask

        from blueprints.react_app import react_bp

        app = Flask(__name__)
        app.register_blueprint(react_bp)
        pages = app.url_map.bind("localhost")

        assert pages.match("/agent/c/42") == ("react.react_agent_chat", {"conversation_id": 42})
        assert pages.match("/agent") == ("react.react_agent", {})

    def test_the_built_in_bot_is_listed_by_its_name_and_each_edit_tells_every_page(
        self, routes: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        told: list[str] = []
        monkeypatch.setattr(events, "publish", lambda event, data=None: told.append(event))
        assert call(routes, "patch", "/bots/builtin", {"name": "bossbot"})[0] == 200

        builtin = call(routes, "get", "/bots")[1]["builtin"]
        assert (builtin["id"], builtin["name"]) == (None, "bossbot")
        bot_id = call(routes, "post", "/bots", {"name": "Scalper"})[1]["data"]["id"]
        assert call(routes, "patch", f"/bots/{bot_id}", {"name": "Scalper two"})[0] == 200
        assert call(routes, "delete", f"/bots/{bot_id}")[0] == 200

        assert told == [events.BOTS, events.BOTS, events.BOTS, events.BOTS, events.INBOX]

    def test_bots_are_created_listed_changed_and_deleted(self, routes: Any) -> None:
        status, created = call(routes, "post", "/bots", {"name": "Scalper", "may_trade": True})
        assert status == 201
        bot_id = created["data"]["id"]

        status, listed = call(routes, "get", "/bots")
        assert status == 200
        assert [row["name"] for row in listed["data"]] == ["Scalper"]
        assert (listed["builtin"]["id"], listed["builtin"]["name"]) == (None, bots.BUILTIN_NAME)
        (market,) = [item for item in listed["toolkits"] if item["key"] == "market"]
        assert market["description"]
        assert bots.ORDERS_TOOLKIT not in {item["key"] for item in listed["toolkits"]}

        status, changed = call(routes, "patch", f"/bots/{bot_id}", {"toolkits": ["market"]})
        assert status == 200 and changed["data"]["toolkits"] == ["market"]

        assert call(routes, "delete", f"/bots/{bot_id}")[0] == 200
        assert call(routes, "delete", f"/bots/{bot_id}")[0] == 404

    def test_a_bad_bot_is_refused_with_the_reason(self, routes: Any) -> None:
        status, body = call(routes, "post", "/bots", {"name": "x", "toolkits": ["nope"]})

        assert status == 400
        assert "nope" in body["message"]

    def test_a_chat_opened_with_a_bot_runs_as_that_bot(self, routes: Any) -> None:
        model_id = model_row("bot-model")
        bot = new_bot(
            instructions="Only options.",
            toolkits=["market", "options"],
            model_id=model_id,
            reasoning_effort="high",
        )

        chat(routes, bot_id=bot["id"], trading_enabled=True)

        (asked, kwargs) = routes.built[0]
        assert asked.toolkits == {
            "market",
            "options",
            *bots.ALWAYS_OFFERED,
            bots.SKILL_CARD_TOOLKIT,
        }
        assert asked.trading_enabled is False
        assert kwargs["model_id"] == model_id
        assert kwargs["reasoning_effort"] == "high"
        assert [section.key for section in kwargs["extra_sections"]] == [bots.SECTION_KEY]
        (row,) = agent_db.list_conversations(USER, of_bot=agent_db.OfBot(bot["id"]))
        assert row["bot_id"] == bot["id"]

    def test_a_chat_keeps_its_bot_and_its_own_model_on_later_turns(self, routes: Any) -> None:
        bot = new_bot(model_id=model_row("bot-model"))
        chat_id = conversation(bot_id=bot["id"])
        own = model_row("own-model")
        assert agent_db.set_conversation_model(chat_id, USER, own)[0] is not None

        chat(routes, conversation_id=chat_id)

        (asked, kwargs) = routes.built[0]
        assert kwargs["model_id"] == own
        assert asked.trading_enabled is False

    def test_the_built_in_bot_runs_on_the_default_model_with_every_tool(self, routes: Any) -> None:
        chat(routes)

        (asked, kwargs) = routes.built[0]
        assert asked.toolkits is None
        assert asked.connectors is None
        assert kwargs["model_id"] is None
        assert [section.key for section in kwargs["extra_sections"]] == [
            bots.SECTION_KEY,
            memory.RULES_KEY,
        ]

    def test_a_model_named_in_the_request_still_wins(self, routes: Any) -> None:
        bot = new_bot(model_id=model_row("bot-model"))
        asked_for = model_row("asked-for")

        chat(routes, bot_id=bot["id"], model_id=asked_for)

        assert routes.built[0][1]["model_id"] == asked_for

    def test_a_new_chat_keeps_the_model_its_first_message_named(self, routes: Any) -> None:
        bot = new_bot(model_id=model_row("bot-model"))
        asked_for = model_row("asked-for")

        chat(routes, bot_id=bot["id"], model_id=asked_for)
        (row,) = agent_db.list_conversations(USER)
        chat(routes, conversation_id=row["id"])

        assert row["model_id"] == asked_for
        assert [kwargs["model_id"] for _asked, kwargs in routes.built] == [asked_for, asked_for]

    def test_a_new_chat_that_names_its_bots_model_follows_the_bot(self, routes: Any) -> None:
        bot_model = model_row("bot-model")
        bot = new_bot(model_id=bot_model)

        chat(routes, bot_id=bot["id"], model_id=bot_model)

        (row,) = agent_db.list_conversations(USER)
        assert row["model_id"] is None

    def test_a_summary_by_hand_is_written_by_the_chats_model(
        self, routes: Any, monkeypatch: Any
    ) -> None:
        bot = new_bot(model_id=model_row("bot-model"))
        chat_id = conversation(bot_id=bot["id"])
        folded_with: list[Any] = []
        monkeypatch.setattr(agent_routes.compaction, "refusal_by_hand", lambda _cid: None)
        monkeypatch.setattr(agent_routes.builder, "resolve_model", lambda _model_id: None)

        def fold_now(_cid: int, model_id: Any) -> tuple[dict, str]:
            folded_with.append(model_id)
            return {"id": 1}, "folded"

        monkeypatch.setattr(agent_routes.compaction, "fold_now", fold_now)

        status, body = call(routes, "post", f"/conversations/{chat_id}/compact", {})

        assert status == 200, body
        assert folded_with == [bot["model_id"]]

    def test_an_archived_bot_answers_nothing_until_it_is_restored(self, routes: Any) -> None:
        bot = new_bot(name="Desk")
        chat(routes, bot_id=bot["id"])
        (opened,) = agent_db.list_conversations(USER)
        assert call(routes, "patch", f"/bots/{bot['id']}", {"archived": True})[0] == 200

        old = routes.client.post(
            f"{API}/chat/stream", json={"message": "Again", "conversation_id": opened["id"]}
        )
        spoken = routes.client.post(
            f"{API}/chat/stream",
            json={"message": "Again", "conversation_id": opened["id"], "surface": "voice"},
        )
        fresh = routes.client.post(
            f"{API}/chat/stream", json={"message": "Hi", "bot_id": bot["id"]}
        )
        empty, body = call(routes, "post", "/conversations", {"bot_id": bot["id"]})

        assert old.status_code == spoken.status_code == fresh.status_code == empty == 409
        assert old.get_json()["message"] == (
            "Desk is archived. Restore it from Archived bots in the sidebar to chat with it."
        )
        assert body["kind"] == "config"
        assert len(agent_db.list_conversations(USER)) == 1
        status, listed = call(routes, "get", "/bots")
        assert status == 200 and listed["data"][0]["archived"] is True

        assert call(routes, "patch", f"/bots/{bot['id']}", {"archived": False})[0] == 200
        chat(routes, conversation_id=opened["id"])

    def test_a_missing_bot_is_refused_before_a_chat_opens(self, routes: Any) -> None:
        response = routes.client.post(f"{API}/chat/stream", json={"message": "Hi", "bot_id": 999})

        assert response.status_code == 404
        assert agent_db.list_conversations(USER) == []

    def test_an_empty_chat_opens_under_its_bot(self, routes: Any) -> None:
        bot = new_bot()

        status, created = call(routes, "post", "/conversations", {"bot_id": bot["id"]})
        missing, _body = call(routes, "post", "/conversations", {"bot_id": 999})
        chart, _body = call(
            routes, "post", "/conversations", {"bot_id": bot["id"], "surface": "chart"}
        )

        assert status == 201 and created["data"]["bot_id"] == bot["id"]
        assert missing == 404
        assert chart == 400

    def test_the_chat_list_filters_by_bot(self, routes: Any) -> None:
        bot = new_bot()
        mine = conversation(bot_id=bot["id"])
        builtin = conversation()

        _status, of_bot = call(routes, "get", f"/conversations?bot_id={bot['id']}")
        _status, of_builtin = call(routes, "get", "/conversations?bot_id=builtin")
        status, _body = call(routes, "get", "/conversations?bot_id=x")

        assert [row["id"] for row in of_bot["data"]] == [mine]
        assert [row["id"] for row in of_builtin["data"]] == [builtin]
        assert status == 400

    def test_a_chat_moves_to_another_model_and_back(self, routes: Any) -> None:
        chat_id = conversation()
        other = model_row("other")

        status, moved = call(routes, "put", f"/conversations/{chat_id}/model", {"model_id": other})
        assert status == 200 and moved["data"]["model_id"] == other

        status, back = call(routes, "put", f"/conversations/{chat_id}/model", {"model_id": None})
        assert status == 200 and back["data"]["model_id"] is None

    def test_a_chat_on_an_engine_cannot_move_to_an_api_model(self, routes: Any) -> None:
        chat_id = conversation()
        assert agent_engines_db.pin_conversation(chat_id, "claude_code") is not None

        status, body = call(
            routes, "put", f"/conversations/{chat_id}/model", {"model_id": model_row("api")}
        )

        assert status == 409
        assert body["message"] == engine_chat.pin_sentence("claude_code", None)

    def test_somebody_elses_chat_cannot_be_moved(self, routes: Any) -> None:
        chat_id = conversation(OTHER)

        status, _body = call(routes, "put", f"/conversations/{chat_id}/model", {"model_id": None})

        assert status == 404

    def test_an_approval_resumes_as_the_chats_bot(self, routes: Any, monkeypatch: Any) -> None:
        model_id = model_row("bot-model")
        bot = new_bot(model_id=model_id, toolkits=["market"], may_trade=True)
        chat_id = conversation(bot_id=bot["id"])
        question, _failure = agent_db.add_message(chat_id, "user", "Buy one lot")
        assert question is not None
        notices = [{"type": "confirm", "tool": "place_order"}, {"type": "run", "run_id": "paused"}]
        answer, _failure = agent_db.add_message(chat_id, "assistant", "", notices=notices)
        assert answer is not None
        monkeypatch.setattr(
            agent_routes.agent_stream, "stream_continue", lambda *_a, **_k: iter([DONE])
        )

        paused_on(chat_id)
        response = routes.client.post(
            f"{API}/chat/confirm",
            json={
                "conversation_id": chat_id,
                "run_id": "paused",
                "session_id": "session-1",
                "decisions": {"call-1": True},
                "trading_enabled": True,
            },
        )

        assert response.status_code == 200, response.get_data(as_text=True)
        response.get_data()
        ((asked, kwargs),) = routes.built
        assert kwargs["model_id"] == model_id
        assert asked.toolkits == {"market", *bots.ALWAYS_OFFERED, bots.SKILL_CARD_TOOLKIT}
        assert asked.turn_origin is None

    def test_an_approval_resumes_a_routine_s_turn_as_the_routine_s(
        self, routes: Any, monkeypatch: Any
    ) -> None:
        chat_id = conversation()
        opening, _failure = agent_db.add_message(
            chat_id,
            "user",
            "[Routine] Open check. Task: Buy one lot",
            origin="routine",
            notices=[{"type": agent_routes.RUN_OPTIONS_NOTICE, "search_words": "Read SBIN news"}],
        )
        assert opening is not None
        notices = [{"type": "confirm", "tool": "place_order"}, {"type": "run", "run_id": "paused"}]
        agent_db.add_message(chat_id, "assistant", "", notices=notices)
        monkeypatch.setattr(
            agent_routes.agent_stream, "stream_continue", lambda *_a, **_k: iter([DONE])
        )

        paused_on(chat_id)
        response = routes.client.post(
            f"{API}/chat/confirm",
            json={
                "conversation_id": chat_id,
                "run_id": "paused",
                "session_id": "session-1",
                "decisions": {"call-1": True},
            },
        )

        assert response.status_code == 200, response.get_data(as_text=True)
        response.get_data()
        ((asked, _kwargs),) = routes.built
        assert asked.turn_origin == "routine"
        assert asked.extras["user_message"] == "Read SBIN news"

    def test_a_spoken_question_in_a_bots_chat_runs_as_that_bot(self, routes: Any) -> None:
        bot = new_bot(
            toolkits=["market"], may_trade=True, paper=True, instructions="Watch the open"
        )
        chat_id = conversation(bot_id=bot["id"])

        chat(routes, conversation_id=chat_id, surface="voice", trading_enabled=True)

        ((asked, kwargs),) = routes.built
        assert asked.bot_id == bot["id"]
        assert asked.paper is True
        assert asked.toolkits == {"market", *bots.ALWAYS_OFFERED}
        (section,) = [s for s in kwargs["extra_sections"] if s.key == bots.SECTION_KEY]
        assert "Watch the open" in section.body

    def test_a_chat_whose_bot_cannot_be_read_is_refused(
        self, routes: Any, monkeypatch: Any
    ) -> None:
        bot = new_bot(paper=True)
        chat_id = conversation(bot_id=bot["id"])

        def unreadable(*_args: Any) -> Any:
            raise OperationalError("SELECT", {}, Exception("database is locked"))

        monkeypatch.setattr(agent_db, "get_bot", unreadable)
        response = routes.client.post(
            f"{API}/chat/stream", json={"message": "Buy", "conversation_id": chat_id}
        )

        assert response.status_code == 503
        assert response.get_json()["message"] == "Could not read this chat's bot. Try again."
        assert routes.built == []

    def test_an_approval_keeps_the_sandbox_its_question_was_asked_on(
        self, routes: Any, monkeypatch: Any
    ) -> None:
        bot = new_bot(toolkits=["market"], may_trade=True, paper=True)
        chat_id = conversation(bot_id=bot["id"])
        notices = agent_routes._run_options_notice(None, [], True, paper=True)
        question, _failure = agent_db.add_message(chat_id, "user", "Buy one lot", notices=notices)
        assert question is not None
        paused = [{"type": "confirm", "tool": "place_order"}, {"type": "run", "run_id": "paused"}]
        answer, _failure = agent_db.add_message(chat_id, "assistant", "", notices=paused)
        assert answer is not None
        assert call(routes, "patch", f"/bots/{bot['id']}", {"paper": False})[0] == 200
        monkeypatch.setattr(
            agent_routes.agent_stream, "stream_continue", lambda *_a, **_k: iter([DONE])
        )

        paused_on(chat_id)
        response = routes.client.post(
            f"{API}/chat/confirm",
            json={
                "conversation_id": chat_id,
                "run_id": "paused",
                "session_id": "session-1",
                "decisions": {"call-1": True},
                "trading_enabled": True,
            },
        )

        assert response.status_code == 200, response.get_data(as_text=True)
        response.get_data()
        ((asked, _kwargs),) = routes.built
        assert asked.paper is True

    def test_an_approval_after_a_message_steered_in_keeps_how_its_question_was_asked(
        self, routes: Any, monkeypatch: Any
    ) -> None:
        bot = new_bot(toolkits=["market"], may_trade=True, paper=True)
        chat_id = conversation(bot_id=bot["id"])
        notices = agent_routes._run_options_notice(None, [], False, paper=True)
        question, _failure = agent_db.add_message(chat_id, "user", "Buy one lot", notices=notices)
        assert question is not None
        agent_routes._store_steer(
            agent_routes._TurnRecorder(), chat_id, {"content": "Make it NIFTY"}
        )
        paused = [{"type": "confirm", "tool": "place_order"}, {"type": "run", "run_id": "paused"}]
        answer, _failure = agent_db.add_message(chat_id, "assistant", "", notices=paused)
        assert answer is not None
        assert [(row["content"], row["sent_mid_turn"]) for row in agent_db.list_messages(chat_id)][
            :2
        ] == [("Buy one lot", False), ("Make it NIFTY", True)]
        assert call(routes, "patch", f"/bots/{bot['id']}", {"paper": False})[0] == 200
        monkeypatch.setattr(
            agent_routes.agent_stream, "stream_continue", lambda *_a, **_k: iter([DONE])
        )

        paused_on(chat_id)
        response = routes.client.post(
            f"{API}/chat/confirm",
            json={
                "conversation_id": chat_id,
                "run_id": "paused",
                "session_id": "session-1",
                "decisions": {"call-1": True},
                "trading_enabled": True,
            },
        )

        assert response.status_code == 200, response.get_data(as_text=True)
        response.get_data()
        ((asked, _kwargs),) = routes.built
        assert asked.paper is True
        assert asked.web_search_enabled is False


class TestEngineRoute:
    def test_an_engine_chat_opened_with_a_bot_is_scoped_and_taught_as_that_bot(
        self, routes: Any, monkeypatch: Any
    ) -> None:
        created, failure = agent_db.create_model(
            {
                "provider_kind": "engine",
                "model_name": "claude_code/default",
                "display_name": "Claude Code",
            }
        )
        assert created is not None, failure
        bot = new_bot(
            model_id=created["id"], instructions="Only options.", toolkits=["market", "options"]
        )
        seen: dict[str, Any] = {}
        spec = types.SimpleNamespace(kind="claude_code")

        def open_tools(asked: ToolContext, _spec: Any, *, orders: bool) -> TurnTools:
            seen["context"] = asked
            return TurnTools(bridge=NO_BRIDGE, sections=())

        def claim(_turn: Any, **kwargs: Any) -> None:
            seen["tools"] = kwargs["tools"]
            raise engine_chat.EngineRefusal("stopped before the engine", status=503)

        monkeypatch.setattr(
            engine_chat,
            "check_turn",
            lambda *_a, **_k: types.SimpleNamespace(
                spec=spec, target=types.SimpleNamespace(model=None)
            ),
        )
        monkeypatch.setattr(agent_routes.quick_model, "for_engine", lambda *_a, **_k: None)
        monkeypatch.setattr(engine_chat, "effort_for", lambda *_a: None)
        monkeypatch.setattr(agent_routes, "_engine_sign_in_command", lambda _kind: None)
        monkeypatch.setattr(engine_chat, "open_tools", open_tools)
        monkeypatch.setattr(engine_chat, "claim", claim)

        response = routes.client.post(
            f"{API}/chat/stream", json={"message": "Hello", "bot_id": bot["id"]}
        )

        assert response.status_code == 503
        assert seen["context"].toolkits == {
            "market",
            "options",
            *bots.ALWAYS_OFFERED,
            bots.SKILL_CARD_TOOLKIT,
        }
        assert seen["context"].web_search_enabled is False
        assert [section.key for section in seen["tools"].sections] == [bots.SECTION_KEY]

    def test_an_engine_turns_prompt_follows_its_toolkits(self) -> None:
        scoped = TurnTools(bridge=NO_BRIDGE, sections=(), toolkits=frozenset({"market"}))
        every = TurnTools(bridge=NO_BRIDGE, sections=())

        assert prompts.SDK_GUIDE_TOOL not in engine_chat.system_prompt(tools=scoped)
        assert prompts.SDK_GUIDE_TOOL in engine_chat.system_prompt(tools=every)
