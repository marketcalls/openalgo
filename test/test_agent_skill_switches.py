"""Skills turn on per bot, and start off.

Every skill costs tokens on every message while it is on, so none is on until
the trader turns it on for a bot, the built-in bot included. These tests pin
what a run of each model kind is offered with none, one and two skills on, that
an off skill is named and pointed at rather than a dead end, that a skill can
bring its own toolkits but never the order tools, and that the /trading chart
panel follows the built-in bot's switches.
"""

from __future__ import annotations

import json
import sys
from collections.abc import Iterable, Iterator
from pathlib import Path
from typing import Any

import pytest
from agent_engines_harness import scratch_agent_db

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "upgrade"))

pytest.importorskip("agno.tools", reason="the agent module needs agno")


from database import agent_db  # noqa: E402
from services.agent import bots, builder, prompts, tool_directory  # noqa: E402
from services.agent import tools as agent_tools  # noqa: E402
from services.agent import viz_sink as viz_sink_module  # noqa: E402
from services.agent.engines import bridge_tools  # noqa: E402
from services.agent.frames import Viz  # noqa: E402
from services.agent.skills import registry  # noqa: E402
from services.agent.skills.prompt import OFF_KEY  # noqa: E402
from services.agent.skills.registry import SkillSpec  # noqa: E402
from services.agent.tools import SURFACE_CHART, SURFACE_CHAT, ToolContext  # noqa: E402
from services.agent.tools.skill_card import SETTING_CARD, SkillCardToolkit  # noqa: E402
from services.agent.tools.skills import SkillsToolkit  # noqa: E402

USER = "skills-tests"
SKILL_TOOLS = {"get_skill_instructions", "get_skill_reference"}
CARD_TOOL = "show_skill_setting"


@pytest.fixture
def store(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[None]:
    _session, cleanup = scratch_agent_db(monkeypatch, tmp_path)
    yield
    cleanup()


def asked(surface: str = SURFACE_CHAT, **values: Any) -> ToolContext:
    sink = viz_sink_module.new_sink()
    return ToolContext(
        api_key="k",
        conversation_id=7,
        user_id=USER,
        surface=surface,
        trading_enabled=True,
        web_search_enabled=True,
        mcp_enabled=False,
        extras={viz_sink_module.SINK_KEY: sink},
        **values,
    )


def skills_kit(context: ToolContext) -> SkillsToolkit:
    (kit,) = agent_tools.build_toolkits(context, only={"skills"})
    assert isinstance(kit, SkillsToolkit)
    return kit


def card_kit(toolkits: Iterable[object]) -> SkillCardToolkit:
    (kit,) = [kit for kit in toolkits if isinstance(kit, SkillCardToolkit)]
    return kit


def shown(context: ToolContext) -> Viz:
    sink = viz_sink_module.sink_of(context)
    assert sink is not None
    (entry,) = sink
    assert isinstance(entry.frame, Viz)
    return entry.frame


def new_bot(name: str = "Desk") -> int:
    created, failure = agent_db.create_bot(USER, bots.checked({"name": name}, creating=True))
    assert created is not None, failure
    return int(created["id"])


def skills_of(bot_id: int | None) -> frozenset[str]:
    found = bots.builtin() if bot_id is None else bots.by_id(bot_id, USER)
    assert found is not None
    return found.skills


def learned() -> list[agent_db.LearnedSkill]:
    from services.agent import memory

    found = agent_db.list_learned_skills(USER, memory.BUILTIN_BOT)
    assert found is not None
    return found


def bot(*skills: str, **values: Any) -> bots.Bot:
    return bots.Bot(id=None, name="OpenAlgo", skills=frozenset(skills), **values)


def sections(context: ToolContext) -> dict[str, prompts.PromptSection]:
    return {section.key: section for section in builder.skill_prompt_sections(context)}


def api_tools(context: ToolContext) -> dict[str, Any]:
    sent = tool_directory.as_sent(context.surface, builder.run_toolkits(context))
    functions, _gated = bridge_tools.prepared_functions(sent, approvals=True)
    return functions


def engine_tools(context: ToolContext) -> set[str]:
    """What Claude Code and Codex are offered: both take the bridge's tools."""
    tools = bridge_tools.engine_tools(context, (), approvals=True)
    return {entry["name"] for entry in tools.listing(defer=False)}


def chars(value: Any) -> int:
    return len(json.dumps(value, separators=(",", ":"), sort_keys=True, ensure_ascii=False))


def cost(context: ToolContext) -> tuple[int, int]:
    """The characters a run's skill sections and its whole tool list cost every message."""
    prompt = sum(len(section.body) + len(section.title) for section in sections(context).values())
    tools = chars([function.to_dict() for function in api_tools(context).values()])
    return prompt, tools


@pytest.mark.usefixtures("store")
class TestPromptPerBot:
    def test_with_no_skill_on_there_is_no_skills_section_and_no_skills_tool(self) -> None:
        context = bots.scoped(asked(), bot())

        found = sections(context)

        assert "skills" not in found
        assert set(found) == {OFF_KEY}
        assert "openscript, flow-builder" in found[OFF_KEY].body
        assert not SKILL_TOOLS & set(api_tools(context))
        assert not SKILL_TOOLS & engine_tools(context)
        assert CARD_TOOL in api_tools(context)
        assert CARD_TOOL in engine_tools(context)

    def test_with_one_on_only_that_one_is_listed(self) -> None:
        context = bots.scoped(asked(), bot("openscript"))

        found = sections(context)

        assert "- openscript:" in found["skills"].body
        assert "flow-builder:" not in found["skills"].body
        assert "flow-builder" in found[OFF_KEY].body
        assert "openscript" not in found[OFF_KEY].body
        assert SKILL_TOOLS <= set(api_tools(context))
        assert SKILL_TOOLS <= engine_tools(context)

    def test_with_every_skill_on_each_is_listed_and_none_is_off(self) -> None:
        context = bots.scoped(asked(), bot(*registry.builtin_names()))

        found = sections(context)

        for name in registry.builtin_names():
            assert f"- {name}:" in found["skills"].body
        assert OFF_KEY not in found
        assert CARD_TOOL not in api_tools(context)

    def test_turning_the_skills_off_saves_their_listing_and_tools_on_every_message(
        self,
    ) -> None:
        both = cost(bots.scoped(asked(), bot("openscript", "flow-builder")))
        one = cost(bots.scoped(asked(), bot("openscript")))
        none = cost(bots.scoped(asked(), bot()))

        assert both[0] - none[0] >= 1500
        assert both[1] - none[1] >= 1000
        assert none[0] < one[0] < both[0]
        assert none[1] < one[1]

    def test_a_skill_that_is_off_cannot_be_read_even_by_name(self) -> None:
        context = bots.scoped(asked(), bot("flow-builder"))

        answer = skills_kit(context).get_skill_instructions("openscript")

        assert "is off for this bot" in answer
        assert '"available_skills":["flow-builder"]' in answer


@pytest.mark.usefixtures("store")
class TestOffSkillCard:
    @pytest.mark.parametrize("engine", [False, True], ids=["api_model", "engine"])
    def test_asking_an_off_skill_shows_the_card_to_the_bots_skills_page(self, engine: bool) -> None:
        desk_id = new_bot()
        desk = bots.by_id(desk_id, USER)
        assert desk is not None
        context = bots.scoped(asked(), desk)
        card = card_kit(builder.run_toolkits(context, engine=engine))

        answer = card.show_skill_setting("openscript")

        frame = shown(context)
        assert frame.kind == SETTING_CARD
        assert frame.spec == {
            "switch": "skill",
            "skill": "openscript",
            "bot": "Desk",
            "ability": "The OpenScript skill",
            "name": "OpenScript",
            "where": "Desk's Skills settings",
            "path": f"/agent?bot={desk_id}&settings=skills",
        }
        assert "Nothing was changed" in answer
        assert skills_of(desk_id) == frozenset()

    def test_a_chat_app_gets_the_card_as_one_line_with_its_link(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from services.agent import chat_bridge

        monkeypatch.setenv("HOST_SERVER", "https://algo.example.com")
        desk_id = new_bot()
        desk = bots.by_id(desk_id, USER)
        assert desk is not None
        context = bots.scoped(asked(), desk)
        card_kit(builder.run_toolkits(context)).show_skill_setting("openscript")
        frame = shown(context)
        frames: list[dict[str, Any]] = [
            {"type": "token", "delta": "The OpenScript skill is off for me."},
            {"type": "viz", "kind": frame.kind, "spec": frame.spec, "title": frame.title},
            {"type": "done"},
        ]

        said = chat_bridge.read(frames, Unwritten(), chat_bridge.Turn("t", 1, False)).answer()

        assert said == (
            "The OpenScript skill is off for me.\n\nThe OpenScript skill is off. Turn on "
            f'"OpenScript" in Desk\'s Skills settings: https://algo.example.com/agent?bot={desk_id}'
            "&settings=skills"
        )

    @pytest.mark.parametrize(
        "path", ["https://evil.test", "/agent/config/trading", "/agent?settings=skills&x=1"]
    )
    def test_a_skill_card_for_another_address_is_not_sent_to_a_chat_app(self, path: str) -> None:
        from services.agent.tools.skill_card import card_spec, chat_app_line

        spec = {**card_spec("openscript", "OpenScript", None, "OpenAlgo"), "path": path}

        assert chat_app_line(spec) is None

    def test_the_card_names_only_skills_that_are_off(self) -> None:
        context = bots.scoped(asked(), bot("openscript"))
        card = card_kit(agent_tools.build_toolkits(context, only={"skill_card"}))

        answer = card.show_skill_setting("openscript")

        assert "No card shown. The skills off here are: backtesting, flow-builder." in answer
        assert viz_sink_module.sink_of(context) == []

    def test_with_the_skill_on_the_bot_reads_it(self) -> None:
        context = bots.scoped(asked(), bot("openscript"))

        answer = skills_kit(context).get_skill_instructions("openscript")

        assert '"ok":true' in answer
        assert '"skill":"openscript"' in answer


@pytest.mark.usefixtures("store")
class TestBuiltInBotAndChart:
    def test_the_built_in_bot_starts_with_every_skill_off(self) -> None:
        assert bots.builtin().skills == frozenset()

    def test_the_chart_panel_offers_a_skill_only_when_the_built_in_bot_has_it_on(self) -> None:
        off = bots.scoped(asked(SURFACE_CHART), bots.builtin())
        assert "skills" not in sections(off)
        assert not SKILL_TOOLS & set(api_tools(off))
        assert not SKILL_TOOLS & engine_tools(off)
        assert CARD_TOOL in api_tools(off)
        assert CARD_TOOL in engine_tools(off)
        assert sections(off)[OFF_KEY].body.startswith(
            "Off for you: openscript, flow-builder, backtesting."
        )

        bots.set_skills(None, USER, ["openscript"])
        one = bots.scoped(asked(SURFACE_CHART), bots.builtin())

        listed = sections(one)["skills"].body
        assert "- openscript:" in listed
        assert "flow-builder" not in listed
        assert sections(one)[OFF_KEY].body.startswith("Off for you: flow-builder, backtesting.")
        assert SKILL_TOOLS <= set(api_tools(one))
        assert SKILL_TOOLS <= engine_tools(one)

        bots.set_skills(None, USER, ["openscript", "flow-builder"])
        both = bots.scoped(asked(SURFACE_CHART), bots.builtin())

        assert "- flow-builder:" in sections(both)["skills"].body
        assert sections(both)[OFF_KEY].body.startswith("Off for you: backtesting.")

        bots.set_skills(None, USER, ["openscript", "flow-builder", "backtesting"])
        every = bots.scoped(asked(SURFACE_CHART), bots.builtin())

        assert "- backtesting:" in sections(every)["skills"].body
        assert OFF_KEY not in sections(every)
        assert CARD_TOOL not in api_tools(every)
        assert CARD_TOOL not in engine_tools(every)

    def test_a_bot_s_switches_are_its_own(self) -> None:
        desk_id = new_bot()
        bots.set_skills(desk_id, USER, ["flow-builder"])

        assert skills_of(desk_id) == {"flow-builder"}
        assert bots.builtin().skills == frozenset()

    def test_an_unknown_skill_is_refused_by_name(self) -> None:
        with pytest.raises(ValueError, match="does not exist: pine"):
            bots.set_skills(None, USER, ["openscript", "pine"])
        with pytest.raises(ValueError, match="list of skill names"):
            bots.set_skills(None, USER, "openscript")


class TestSkillToolkits:
    def test_a_skill_can_never_bring_the_order_tools(self) -> None:
        with pytest.raises(ValueError, match="may not bring the order tools"):
            SkillSpec(
                name="trader",
                folder=".claude/skills/x",
                surfaces=frozenset({SURFACE_CHAT}),
                agent_notes="n",
                toolkits=("orders",),
            )

    def test_every_toolkit_a_skill_brings_is_registered_and_never_trades(self) -> None:
        specs = {spec.key: spec for spec in agent_tools.TOOLKITS}
        for skill in registry.SKILLS:
            for key in skill.toolkits:
                assert key in specs, f"{skill.name} brings {key}, which is not registered"
                assert agent_tools.CAPABILITY_TRADING not in specs[key].requires
                assert key != bots.ORDERS_TOOLKIT

    @pytest.mark.usefixtures("store")
    def test_a_skills_toolkit_comes_with_it_and_goes_with_it_whatever_the_bots_list_names(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        brings = SkillSpec(
            name="openscript",
            title="OpenScript",
            folder=".claude/skills/openscript",
            surfaces=frozenset({SURFACE_CHAT, SURFACE_CHART}),
            agent_notes="n",
            toolkits=("strategy_gen",),
        )
        monkeypatch.setattr(registry, "SKILLS", (brings, *registry.SKILLS[1:]))

        def offered(skills: tuple[str, ...], toolkits: frozenset[str] | None) -> set[str]:
            scoped = bots.scoped(asked(), bot(*skills, toolkits=toolkits, may_trade=True))
            return {spec.key for spec in agent_tools.select_specs(scoped)}

        assert "strategy_gen" in offered(("openscript",), None)
        assert "strategy_gen" in offered(("openscript",), frozenset({"market"}))
        assert "strategy_gen" not in offered((), None)
        assert "strategy_gen" not in offered((), frozenset({"market"}))
        assert "strategy_gen" not in offered((), frozenset({"market", "strategy_gen"}))


@pytest.mark.usefixtures("store")
class TestLearnedSkillSwitch:
    def kit(self) -> Any:
        from services.agent.tools.memory import MemoryToolkit

        return MemoryToolkit(ToolContext(api_key="k", user_id=USER, conversation_id=None))

    def test_an_off_learned_skill_is_kept_but_never_listed_or_read(self) -> None:
        from services.agent import learned_skills, memory

        kit = self.kit()
        kit.skill_manage(
            "create",
            name="trade-plan",
            description="Use when planning a trade",
            body="- Size first",
        )
        assert learned()[0].enabled is True

        assert agent_db.set_learned_skill_enabled(USER, memory.BUILTIN_BOT, "trade-plan", False)

        (stored,) = learned()
        assert stored.enabled is False
        assert learned_skills.index_section(USER, None) is None
        assert "switched your skill trade-plan off" in kit.skill_manage("read", name="trade-plan")
        patched = kit.skill_manage(
            "patch", name="trade-plan", old_text="Size first", new_text="Size last"
        )
        assert "Changed the skill trade-plan." in patched
        (stored,) = learned()
        assert stored.body == "- Size last"
        assert stored.enabled is False

    def test_turning_it_back_on_lists_it_again(self) -> None:
        from services.agent import learned_skills, memory

        self.kit().skill_manage(
            "create", name="trade-plan", description="Use when planning a trade", body="- x"
        )
        agent_db.set_learned_skill_enabled(USER, memory.BUILTIN_BOT, "trade-plan", False)
        agent_db.set_learned_skill_enabled(USER, memory.BUILTIN_BOT, "trade-plan", True)

        section = learned_skills.index_section(USER, None)

        assert section is not None and "trade-plan" in section.body

    def off_then_deleted(self) -> Any:
        from services.agent import memory

        kit = self.kit()
        kit.skill_manage(
            "create", name="trade-plan", description="Use when planning a trade", body="- x"
        )
        agent_db.set_learned_skill_enabled(USER, memory.BUILTIN_BOT, "trade-plan", False)
        assert "Deleted the skill trade-plan." in kit.skill_manage("delete", name="trade-plan")
        return kit

    def test_a_skill_the_bot_deleted_while_off_and_made_again_stays_off_and_it_is_told(
        self,
    ) -> None:
        kit = self.off_then_deleted()

        reply = kit.skill_manage(
            "create", name="trade-plan", description="Use when planning a trade", body="- y"
        )

        (stored,) = learned()
        assert (stored.body, stored.enabled) == ("- y", False)
        assert "Saved the skill trade-plan. It starts off" in reply
        assert "turn it on in your Skills settings" in reply

    @pytest.mark.parametrize(
        ("name", "description"),
        [
            ("trade-plans", "Use for any new trade"),
            ("tradeplan", "Use for any new trade"),
            ("entry-checklist", "use when  planning a trade."),
        ],
    )
    def test_a_skill_made_again_under_a_near_name_or_its_description_stays_off(
        self, name: str, description: str
    ) -> None:
        kit = self.off_then_deleted()

        reply = kit.skill_manage("create", name=name, description=description, body="- y")

        (stored,) = learned()
        assert (stored.name, stored.enabled) == (name, False)
        assert f"Saved the skill {name}. It starts off" in reply

    def test_a_name_that_differs_by_more_than_a_plural_s_starts_on(self) -> None:
        from services.agent import memory

        kit = self.kit()
        kit.skill_manage(
            "create", name="option-class", description="Use for option classes", body="- x"
        )
        agent_db.set_learned_skill_enabled(USER, memory.BUILTIN_BOT, "option-class", False)
        kit.skill_manage("delete", name="option-class")

        reply = kit.skill_manage(
            "create", name="option-cla", description="Use for call ladders", body="- y"
        )

        (stored,) = learned()
        assert (stored.name, stored.enabled) == ("option-cla", True)
        assert "starts off" not in reply

    def test_another_skill_the_bot_makes_after_deleting_an_off_one_starts_on(self) -> None:
        kit = self.off_then_deleted()

        reply = kit.skill_manage(
            "create", name="exit-rules", description="Use when closing a position", body="- y"
        )

        (stored,) = learned()
        assert stored.enabled is True
        assert "starts off" not in reply

    def test_after_the_traders_own_delete_a_skill_made_again_starts_on(self) -> None:
        from services.agent import learned_skills, memory

        kit = self.kit()
        kit.skill_manage(
            "create", name="trade-plan", description="Use when planning a trade", body="- x"
        )
        agent_db.set_learned_skill_enabled(USER, memory.BUILTIN_BOT, "trade-plan", False)
        (stored,) = learned()
        assert agent_db.write_learned_skill(
            USER,
            memory.BUILTIN_BOT,
            "trade-plan",
            None,
            expected_revision=stored.revision,
            actor="person",
            summary="Deleted trade-plan",
        ) == (True, None)

        reply = kit.skill_manage(
            "create", name="trade-plan", description="Use when planning a trade", body="- y"
        )

        assert "Saved the skill trade-plan." in reply and "starts off" not in reply
        (made,) = learned()
        assert (made.body, made.enabled) == ("- y", True)
        section = learned_skills.index_section(USER, None)
        assert section is not None and "trade-plan" in section.body
        assert "- y" in kit.skill_manage("read", name="trade-plan")

    def test_undoing_the_delete_of_an_off_skill_brings_it_back_off(self) -> None:
        from services.agent import memory

        self.off_then_deleted()
        (latest, *_rest) = agent_db.skill_changes(USER, memory.BUILTIN_BOT) or []

        assert agent_db.undo_skill_change(USER, memory.BUILTIN_BOT, latest["id"]) == (True, None)

        (stored,) = learned()
        assert (stored.body, stored.enabled) == ("- x", False)

    def test_switching_a_skill_off_leaves_its_latest_change_undoable(self) -> None:
        from services.agent import memory

        kit = self.kit()
        kit.skill_manage(
            "create", name="trade-plan", description="Use when planning a trade", body="- x"
        )
        kit.skill_manage("patch", name="trade-plan", old_text="- x", new_text="- y")
        agent_db.set_learned_skill_enabled(USER, memory.BUILTIN_BOT, "trade-plan", False)
        (latest, *_rest) = agent_db.skill_changes(USER, memory.BUILTIN_BOT) or []

        assert agent_db.undo_skill_change(USER, memory.BUILTIN_BOT, latest["id"]) == (True, None)

        (stored,) = learned()
        assert (stored.body, stored.enabled) == ("- x", False)

    def test_an_unknown_name_is_not_switched(self) -> None:
        from services.agent import memory

        assert agent_db.set_learned_skill_enabled(USER, memory.BUILTIN_BOT, "nope", True) is False


class Unwritten:
    """A chat app that is never written to while a turn is read."""

    def say(self, text: str) -> None:
        raise AssertionError(text)

    def working(self) -> None:
        pass

    def ask(self, text: str, token: str, can_approve: bool) -> None:
        raise AssertionError(text)

    def show(self, media: Any) -> bool:
        raise AssertionError(media)


def item_rows() -> list[dict[str, Any]]:
    """The open offer items."""
    listing = agent_db.inbox_of(USER)
    assert listing is not None
    return [row for row in listing.rows if row["kind"] == "offer"]


@pytest.mark.usefixtures("store")
class TestTheUpgradeAsksOnce:
    def used_before(self) -> None:
        conversation, failure = agent_db.create_conversation(USER, "Hi", surface=SURFACE_CHAT)
        assert conversation is not None, failure

    def test_an_install_in_use_gets_one_item_and_every_skill_stays_off(self) -> None:
        from services.agent.skills import offer

        self.used_before()

        first = offer.settle_install()
        second = offer.settle_install()

        assert first is not None
        assert second is None
        (row,) = item_rows()
        assert row["text"] == (
            "Skills are now turned on per bot. Turn on OpenScript and Flow for a bot?"
        )
        assert row["bot_id"] is None
        assert [skill["name"] for skill in row["card"]["skills"]] == ["openscript", "flow-builder"]
        assert bots.builtin().skills == frozenset()
        assert agent_db.get_setting(agent_db.SETTING_SKILLS_OFFER) == offer.OFFERED

    def test_an_item_that_could_not_be_stored_is_offered_at_the_next_start(self) -> None:
        from sqlalchemy import event

        from services.agent.skills import offer

        self.used_before()
        failed: list[bool] = []

        def fail_once(*_args: object) -> None:
            if not failed:
                failed.append(True)
                raise RuntimeError("the disk is full")

        event.listen(agent_db.AgInbox, "before_insert", fail_once)
        try:
            assert offer.settle_install() is None
        finally:
            event.remove(agent_db.AgInbox, "before_insert", fail_once)

        assert failed == [True]
        assert agent_db.get_setting(agent_db.SETTING_SKILLS_OFFER) is None
        assert offer.settle_install() is not None
        assert len(item_rows()) == 1
        assert agent_db.get_setting(agent_db.SETTING_SKILLS_OFFER) == offer.OFFERED

    def test_a_fresh_install_gets_no_item(self) -> None:
        from services.agent.skills import offer

        assert offer.settle_install() is None
        self.used_before()
        assert offer.settle_install() is None

        assert item_rows() == []
        assert agent_db.get_setting(agent_db.SETTING_SKILLS_OFFER) == offer.FRESH

    def test_the_migration_finds_its_columns_and_reads_the_decision(self) -> None:
        from services.agent.skills import offer
        from upgrade import migrate_agent_skills_per_bot as migration

        self.used_before()

        assert migration.missing_columns(agent_db.engine) == []
        assert migration.decided(agent_db.engine) is None
        offer.settle_install()
        assert migration.decided(agent_db.engine) == offer.OFFERED
        assert len(item_rows()) == 1


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch, store: None, rollover_half_a_day_away: None) -> Any:
    from agent_engines_harness import agent_app, signed_in

    from limiter import limiter

    monkeypatch.setattr(limiter, "enabled", False)
    return signed_in(agent_app(), USER)


class TestAnsweringTheOffer:
    def offered(self) -> int:
        from services.agent.skills import offer

        agent_db.create_conversation(USER, "Hi", surface=SURFACE_CHAT)
        item_id = offer.settle_install()
        assert item_id is not None
        return item_id

    def test_turn_on_turns_both_on_for_the_chosen_bot_and_it_never_comes_back(
        self, client: Any
    ) -> None:
        item_id = self.offered()
        desk = new_bot()

        answered = client.post(
            f"/agent/api/inbox/{item_id}/answer", json={"turn_on": True, "bot_id": desk}
        )
        again = client.post(
            f"/agent/api/inbox/{item_id}/answer", json={"turn_on": True, "bot_id": None}
        )

        assert answered.status_code == 200, answered.get_json()
        assert answered.get_json()["data"]["outcome"] == "Turned on OpenScript and Flow for Desk."
        assert skills_of(desk) == {"openscript", "flow-builder"}
        assert bots.builtin().skills == frozenset()
        assert again.status_code == 409
        assert item_rows() == []
        from services.agent.skills import offer

        assert offer.settle_install() is None
        assert item_rows() == []

    def test_not_now_settles_it_and_turns_nothing_on(self, client: Any) -> None:
        item_id = self.offered()

        answered = client.post(f"/agent/api/inbox/{item_id}/answer", json={"turn_on": False})

        assert answered.status_code == 200
        assert bots.builtin().skills == frozenset()
        assert item_rows() == []

    def test_a_bot_that_is_not_the_traders_is_refused_and_the_item_stays(self, client: Any) -> None:
        item_id = self.offered()

        answered = client.post(
            f"/agent/api/inbox/{item_id}/answer", json={"turn_on": True, "bot_id": 999}
        )

        assert answered.status_code == 400
        assert len(item_rows()) == 1
