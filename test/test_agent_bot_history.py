"""A bot's history: what each edit changed, and the earlier instructions it keeps.

Every agent table lives in a scratch SQLite file.
"""

from __future__ import annotations

from typing import Any

import pytest
import test_agent_bots as bot_tests

from database import agent_db
from services.agent import bot_history

store = bot_tests.store
routes = bot_tests.routes

USER = bot_tests.USER
OTHER = bot_tests.OTHER
KEY = "sk-" + "a1B2c3D4e5F6g7H8i9J0k1L2m3N4o5P6"


def bot(**values: Any) -> dict[str, Any]:
    return {
        "name": "Options desk",
        "description": None,
        "instructions": None,
        "color": "blue",
        "model_id": None,
        "reasoning_effort": None,
        "toolkits": None,
        "connectors": None,
        "may_trade": False,
        "paper": False,
        "position": 0,
        **values,
    }


def edit(bot_id: int, **values: Any) -> dict:
    updated, failure = agent_db.update_bot(bot_id, USER, values, journal=bot_history.changes)
    assert updated is not None, failure
    return updated


def history(bot_id: int, user: str = USER) -> list[dict]:
    listed = agent_db.bot_changes(user, bot_id)
    assert listed is not None
    return listed


class TestTheChanges:
    def test_each_changed_field_is_one_change_in_the_editor_s_order(self) -> None:
        found = bot_history.changes(
            bot(),
            bot(
                may_trade=True,
                paper=True,
                name="Swing desk",
                toolkits=["market", "memory"],
                position=3,
            ),
        )

        assert [change.summary for change in found] == [
            'Name: "Options desk" to "Swing desk"',
            "Tools: all to market, memory",
            "Trading: off to on",
            "Paper trading: off to on",
        ]
        assert not any(change.restorable for change in found)

    def test_an_unset_value_reads_as_what_it_means(self) -> None:
        found = bot_history.changes(
            bot(reasoning_effort="high", connectors=[], description="Weekly options"),
            bot(),
        )

        assert [change.summary for change in found] == [
            'Description: "Weekly options" to none',
            "Reasoning: high to the model's own",
            "External data: none to all",
        ]

    def test_instructions_are_kept_whole_and_offered_back(self) -> None:
        earlier = "Answer in two lines.\n\nNever suggest stocks."

        (change,) = bot_history.changes(bot(instructions=earlier), bot(instructions="Be brief."))

        assert change.summary == "Instructions: 43 to 9 characters"
        assert (change.before, change.after, change.restorable) == (earlier, "Be brief.", True)

    def test_instructions_holding_a_key_are_masked_and_never_offered_back(self) -> None:
        (change,) = bot_history.changes(
            bot(instructions=f"Use the key {KEY}."), bot(instructions="Be brief.")
        )

        assert KEY not in change.before and "redacted" in change.before
        assert change.restorable is False

    def test_every_field_of_a_bot_but_its_place_is_kept(self) -> None:
        assert set(bot_history.LABELS) == set(agent_db.BOT_FIELDS) - {"position"}

    @pytest.mark.usefixtures("store")
    def test_a_model_reads_as_its_name(self) -> None:
        chosen = bot_tests.model_row("Fast model")

        (change,) = bot_history.changes(bot(), bot(model_id=chosen))

        assert change.summary == "Model: the default model to Fast model"


@pytest.mark.usefixtures("store")
class TestTheStore:
    def test_an_edit_keeps_its_changes_newest_first(self) -> None:
        created = bot_tests.new_bot(instructions="Answer in two lines.")

        edit(created["id"], instructions="Be brief.")
        edit(created["id"], name="Swing desk", may_trade=True)

        listed = history(created["id"])
        assert [(row["field"], row["actor"]) for row in listed] == [
            ("name", "person"),
            ("may_trade", "person"),
            ("instructions", "person"),
        ]
        assert listed[2]["before"] == "Answer in two lines."
        assert listed[2]["restorable"] is True

    def test_an_edit_that_changes_nothing_keeps_nothing(self) -> None:
        created = bot_tests.new_bot()

        edit(created["id"], name="Options desk")

        assert history(created["id"]) == []

    def test_only_the_newest_changes_are_kept(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(agent_db, "BOT_CHANGES_KEPT", 3)
        created = bot_tests.new_bot()

        for index in range(5):
            edit(created["id"], description=f"Version {index}")

        assert [row["after"] for row in history(created["id"])] == [
            '"Version 4"',
            '"Version 3"',
            '"Version 2"',
        ]

    def test_an_edit_whose_history_cannot_be_kept_is_not_made(self) -> None:
        created = bot_tests.new_bot()

        def broken(_before: Any, _after: Any) -> list[agent_db.BotChange]:
            raise RuntimeError("journal down")

        updated, failure = agent_db.update_bot(
            created["id"], USER, {"name": "Swing desk"}, journal=broken
        )

        assert (updated, failure) == (None, "Could not update the bot")
        row = agent_db.get_bot(created["id"], USER)
        assert row is not None and row.name == "Options desk"

    def test_deleting_a_bot_deletes_its_history(self) -> None:
        created = bot_tests.new_bot()
        edit(created["id"], name="Swing desk")

        assert agent_db.delete_bot(created["id"], USER) == (True, None)

        assert history(created["id"]) == []

    def test_another_trader_s_bot_has_no_history_here(self) -> None:
        created = bot_tests.new_bot()
        edit(created["id"], name="Swing desk")

        assert history(created["id"], OTHER) == []


class TestTheRoutes:
    def test_an_edit_through_the_api_is_kept_and_listed(self, routes: Any) -> None:
        created = bot_tests.new_bot(instructions="Answer in two lines.")

        status, _body = bot_tests.call(
            routes, "patch", f"/bots/{created['id']}", {"instructions": "Be brief."}
        )
        assert status == 200

        status, body = bot_tests.call(routes, "get", f"/bots/{created['id']}/changes")
        assert status == 200
        (change,) = body["data"]
        assert change["summary"] == "Instructions: 20 to 9 characters"
        assert (change["before"], change["restorable"]) == ("Answer in two lines.", True)

    def test_another_trader_s_bot_is_not_found(self, routes: Any) -> None:
        theirs = bot_tests.new_bot(OTHER)

        status, _body = bot_tests.call(routes, "get", f"/bots/{theirs['id']}/changes")

        assert status == 404
