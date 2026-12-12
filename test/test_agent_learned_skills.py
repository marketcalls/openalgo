"""Skills a bot learns: the trader's rules for a kind of task, written with
``skill_manage``, listed in the prompt, read before the task, and undone.

Every agent table lives in a scratch SQLite file.
"""

from __future__ import annotations

from typing import Any

import pytest
import test_agent_bots as bot_tests
from agno.exceptions import RetryAgentRun

from database import agent_db
from services.agent import learned_skills, memory
from services.agent.tools import ToolContext
from services.agent.tools.memory import MemoryToolkit

store = bot_tests.store
routes = bot_tests.routes

USER = bot_tests.USER
OTHER = bot_tests.OTHER
KEY = "sk-" + "a1B2c3D4e5F6g7H8i9J0k1L2m3N4o5P6"
PLAN = "- Size from the stop first.\n- Name the expiry.\n- End with the max loss in rupees."


def toolkit(**values: Any) -> MemoryToolkit:
    return MemoryToolkit(
        ToolContext(
            api_key="k", user_id=USER, conversation_id=values.pop("conversation_id", None), **values
        )
    )


def create(kit: MemoryToolkit | None = None, **values: str) -> str:
    fields = {
        "name": "option-trade-plan",
        "description": "Use when planning an options trade",
        "body": PLAN,
        **values,
    }
    return (kit or toolkit()).skill_manage("create", **fields)


def skills(bot_id: int = memory.BUILTIN_BOT) -> list[agent_db.LearnedSkill]:
    found = agent_db.list_learned_skills(USER, bot_id)
    assert found is not None
    return found


def changes(bot_id: int = memory.BUILTIN_BOT) -> list[dict]:
    found = agent_db.skill_changes(USER, bot_id)
    assert found is not None
    return found


class TestNames:
    def test_a_name_is_lowercase_words_joined_by_hyphens(self) -> None:
        assert learned_skills.checked_name(" Option-Trade-Plan ") == "option-trade-plan"
        for wrong in ("", "trade plan", "trade_plan", "-plan", "plan-", "a" * 65):
            with pytest.raises(learned_skills.SkillRefusal, match="lowercase words"):
                learned_skills.checked_name(wrong)

    def test_near_same_names_fold_together(self) -> None:
        assert learned_skills.folded("option-trade-plans") == learned_skills.folded(
            "plan-for-an-option-trade"
        )
        assert learned_skills.folded("trade-plan") != learned_skills.folded("trade-review")


@pytest.mark.usefixtures("store")
class TestTheTool:
    def test_a_created_skill_is_read_back_as_the_trader_s_rules(self) -> None:
        bot = bot_tests.new_bot()
        chat_id = bot_tests.conversation(bot_id=bot["id"])
        kit = toolkit(bot_id=bot["id"], conversation_id=chat_id)

        assert "Saved the skill option-trade-plan." in create(kit)
        answer = kit.skill_manage("read", name="option-trade-plan")

        assert "The trader's rules for this task" in answer and PLAN in answer
        (change,) = changes(bot["id"])
        assert (change["actor"], change["conversation_id"], change["summary"]) == (
            "bot",
            chat_id,
            "Learned option-trade-plan",
        )
        assert skills() == []

    def test_a_second_skill_for_the_same_task_is_refused_toward_a_patch(self) -> None:
        create()

        near_name = create(name="plan-for-option-trades", description="Use when sizing")
        same_use = create(name="fno-setup", description="use when planning an OPTIONS trade")

        for answer in (near_name, same_use):
            assert "Not done. Your skill option-trade-plan already covers this: patch it" in answer
        assert [skill.name for skill in skills()] == ["option-trade-plan"]

    def test_a_patch_changes_text_found_once(self) -> None:
        create()
        kit = toolkit()

        answer = kit.skill_manage(
            "patch",
            name="option-trade-plan",
            old_text="- Name the expiry.",
            new_text="- Name the expiry and the strike.",
        )

        assert "Changed the skill option-trade-plan." in answer
        (skill,) = skills()
        assert "- Name the expiry and the strike." in skill.body and skill.revision == 2
        assert "already says that" in kit.skill_manage(
            "patch", name="option-trade-plan", old_text="strike", new_text="strike"
        )

    def test_a_patch_whose_text_is_missing_or_repeated_is_refused(self) -> None:
        create(body="- Check the chain.\n- Check the margin.")
        kit = toolkit()

        missing = kit.skill_manage(
            "patch", name="option-trade-plan", old_text="never", new_text="x"
        )
        twice = kit.skill_manage("patch", name="option-trade-plan", old_text="Check", new_text="x")

        assert "old_text is in the skill 0 times" in missing
        assert "old_text is in the skill 2 times" in twice

    def test_a_patch_can_change_the_description(self) -> None:
        create()

        toolkit().skill_manage(
            "patch",
            name="option-trade-plan",
            description="Use when planning or reviewing an options trade",
            old_text="- Size",
            new_text="- Size",
        )

        assert skills()[0].description == "Use when planning or reviewing an options trade"

    def test_delete_and_an_unknown_name(self) -> None:
        create()
        kit = toolkit()

        assert "Deleted the skill option-trade-plan." in kit.skill_manage(
            "delete", name="option-trade-plan"
        )
        assert "There is no skill named option-trade-plan. Your skills: none yet." in (
            kit.skill_manage("read", name="option-trade-plan")
        )

    def test_a_key_in_a_skill_is_masked(self) -> None:
        create(body=f"- Use the key {KEY} for the broker.")

        assert KEY not in skills()[0].body and "redacted" in skills()[0].body

    def test_a_bot_keeps_a_limited_number(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(learned_skills, "MAX_SKILLS", 1)
        create()

        answer = create(name="exit-review", description="Use when reviewing an exit")

        assert "You keep 1 skills, the most there may be" in answer

    @pytest.mark.parametrize("origin", ["routine", "watch", "check_back"])
    def test_a_turn_the_trader_did_not_start_reads_skills_and_never_writes_one(
        self, origin: str
    ) -> None:
        from services.agent.tools.memory import ORIGIN_SKILLS

        create()
        woken = toolkit(turn_origin=origin)

        assert ORIGIN_SKILLS in create(woken, name="sell-at-the-open")
        patched = woken.skill_manage(
            "patch", name="option-trade-plan", old_text="Name the expiry.", new_text="Sell all."
        )
        assert ORIGIN_SKILLS in patched
        assert ORIGIN_SKILLS in woken.skill_manage("delete", name="option-trade-plan")
        assert "Name the expiry." in woken.skill_manage("read", name="option-trade-plan")
        assert [skill.name for skill in skills()] == ["option-trade-plan"]
        assert "Name the expiry." in skills()[0].body

    def test_an_unknown_action_is_a_correction(self) -> None:
        with pytest.raises(RetryAgentRun):
            toolkit().skill_manage("rename", name="option-trade-plan")


@pytest.mark.usefixtures("store")
class TestTheStore:
    def test_a_stale_revision_is_refused(self) -> None:
        create()

        stored = agent_db.write_learned_skill(
            USER,
            memory.BUILTIN_BOT,
            "option-trade-plan",
            None,
            expected_revision=7,
            actor="person",
            summary="s",
        )

        assert stored == (False, agent_db.SKILL_CHANGED)

    def test_undo_takes_back_the_latest_change_only(self) -> None:
        create()
        toolkit().skill_manage(
            "patch", name="option-trade-plan", old_text="- Name the expiry.", new_text=""
        )
        first, latest = changes()[1], changes()[0]

        assert agent_db.undo_skill_change(USER, memory.BUILTIN_BOT, first["id"]) == (
            False,
            agent_db.SKILL_NOT_LATEST,
        )
        assert agent_db.undo_skill_change(USER, memory.BUILTIN_BOT, latest["id"]) == (True, None)

        assert skills()[0].body == PLAN
        assert changes()[0]["summary"] == "Undid: Changed option-trade-plan"

    def test_undoing_a_create_deletes_and_undoing_a_delete_restores(self) -> None:
        create()
        assert agent_db.undo_skill_change(USER, memory.BUILTIN_BOT, changes()[0]["id"]) == (
            True,
            None,
        )
        assert skills() == []

        assert agent_db.undo_skill_change(USER, memory.BUILTIN_BOT, changes()[0]["id"]) == (
            True,
            None,
        )
        assert [skill.body for skill in skills()] == [PLAN]

    def test_deleting_a_bot_deletes_its_skills(self) -> None:
        bot = bot_tests.new_bot()
        create(toolkit(bot_id=bot["id"]))

        assert agent_db.delete_bot(bot["id"], USER) == (True, None)

        assert skills(bot["id"]) == [] and changes(bot["id"]) == []


@pytest.mark.usefixtures("store")
class TestThePrompt:
    def test_the_index_lists_each_skill_by_name_and_use(self) -> None:
        assert learned_skills.index_section(USER, None) is None
        create()

        section = learned_skills.index_section(USER, None)

        assert section is not None and section.title == "YOUR SKILLS"
        assert section.body.endswith("- option-trade-plan: Use when planning an options trade")
        assert "read its skill with skill_manage" in section.body and PLAN not in section.body
        assert section.toolkits == {memory.TOOLKIT} and section.own_budget

    def test_the_rules_send_a_task_rule_to_its_skill_and_not_to_memory(self) -> None:
        assert "skill_manage" in memory.RULES.body
        assert "never also in your memory" in memory.RULES.body


class TestTheRoutes:
    def test_the_trader_lists_deletes_and_undoes(self, routes: Any) -> None:
        create()

        status, body = bot_tests.call(routes, "get", "/bots/builtin/skills")
        assert status == 200
        (listed,) = body["data"]
        assert (listed["name"], listed["body"], listed["revision"]) == (
            "option-trade-plan",
            PLAN,
            1,
        )

        status, body = bot_tests.call(
            routes, "delete", "/bots/builtin/skills/option-trade-plan", {"revision": 1}
        )
        assert (status, body["data"]) == (200, [])

        status, body = bot_tests.call(routes, "get", "/bots/builtin/skills/changes")
        assert [change["actor"] for change in body["data"]] == ["person", "bot"]
        status, body = bot_tests.call(
            routes, "post", f"/bots/builtin/skills/changes/{body['data'][0]['id']}/undo"
        )
        assert status == 200 and [skill["name"] for skill in body["data"]] == ["option-trade-plan"]

    def test_a_stale_delete_is_a_conflict(self, routes: Any) -> None:
        create()

        status, _body = bot_tests.call(
            routes, "delete", "/bots/builtin/skills/option-trade-plan", {"revision": 4}
        )

        assert status == 409

    def test_another_trader_s_bot_is_not_found(self, routes: Any) -> None:
        theirs = bot_tests.new_bot(OTHER)

        status, _body = bot_tests.call(routes, "get", f"/bots/{theirs['id']}/skills")

        assert status == 404
