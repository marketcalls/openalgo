"""A one-bot file an earlier OpenAlgo exported still imports, by the rules a bot made here keeps."""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from agent_engines_harness import agent_app, scratch_agent_db, signed_in

from blueprints.agent_transfer import agent_transfer_bp
from database import agent_db
from limiter import limiter
from services.agent import bot_file, bots, learned_skills, memory

USER = "trader"
API = "/agent/api/transfer"
KEY = "0123456789abcdef0123456789abcdef01234567"


@pytest.fixture
def client(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, rollover_half_a_day_away: None
) -> Iterator[Any]:
    _session, cleanup = scratch_agent_db(monkeypatch, tmp_path)
    monkeypatch.setattr(limiter, "enabled", False)
    app = agent_app()
    app.register_blueprint(agent_transfer_bp)
    yield signed_in(app, USER)
    cleanup()


def bot_document(**bot: Any) -> dict:
    return {"format": bot_file.FORMAT, "version": 1, "bot": {"name": "Scout", **bot}}


def post_file(client: Any, path: str, document: Any, choices: Any = None) -> tuple[int, Any]:
    raw = document if isinstance(document, bytes) else json.dumps(document).encode()
    query = {"file": "scout.openalgo-bot.json"}
    if choices is not None:
        query["choices"] = json.dumps(choices)
    response = client.post(
        f"{API}/{path}",
        query_string=query,
        data=raw,
        content_type="application/octet-stream",
    )
    return response.status_code, response.get_json(silent=True)


EARLIER_EXPORT = bot_document(
    name="Options desk",
    description="Weekly options",
    instructions="Keep answers short.",
    color="teal",
    face_color="black",
    shape="hexagon",
    toolkits=["market", "options"],
    skills=[
        {
            "name": "trade-plan",
            "description": "Use when planning a trade",
            "body": "- Size first\n- Then the stop",
        }
    ],
    memory="- 2026-12-04 · prefers weekly expiries",
)


class TestImport:
    def test_a_file_from_an_earlier_openalgo_comes_in_as_a_new_bot_that_may_not_trade(
        self, client: Any
    ) -> None:
        status, body = post_file(client, "import", EARLIER_EXPORT)

        assert status == 201, body
        (made,) = agent_db.list_bots(USER)
        assert made["name"] == "Options desk"
        assert (made["color"], made["face_color"], made["shape"]) == ("teal", "black", "hexagon")
        assert made["toolkits"] == ["market", "options"]
        assert made["may_trade"] is False and made["paper"] is False
        assert made["model_id"] is None and made["connectors"] is None
        (skill,) = agent_db.list_learned_skills(USER, made["id"]) or []
        assert (skill.name, skill.enabled) == ("trade-plan", False)
        state = agent_db.read_memory(USER, made["id"])
        assert state is not None
        assert (
            state.notes == '- 2026-12-04 · imported from "Options desk" · prefers weekly expiries'
        )
        assert state.archive == ""
        (noted,) = agent_db.memory_changes(USER, made["id"]) or []
        assert noted["actor"] == "person" and noted["summary"] == "Imported from Options desk"

    def test_imported_again_into_the_bot_it_made_it_adds_nothing(self, client: Any) -> None:
        assert post_file(client, "import", EARLIER_EXPORT)[0] == 201
        (made,) = agent_db.list_bots(USER)

        status, review = post_file(client, "check", EARLIER_EXPORT)
        (shown,) = review["data"]["bots"]
        assert status == 200 and (shown["target"], shown["earlier"]) == ("new", made["id"])
        merged = {"bots": {shown["key"]: made["id"]}}
        status, review = post_file(client, "check", EARLIER_EXPORT, merged)

        assert status == 200 and review["data"]["nothing_new"] is True
        assert post_file(client, "import", EARLIER_EXPORT, merged)[0] == 201
        assert len(agent_db.list_bots(USER)) == 1

    def test_fields_a_file_should_not_carry_are_dropped(self, client: Any) -> None:
        status, body = post_file(
            client,
            "import",
            bot_document(
                id=99,
                may_trade=True,
                paper=True,
                model_id=5,
                connectors=["alpha"],
                position=-4,
                toolkits=["market", "teleport"],
                instructions=f"Use {KEY} for orders.",
            ),
        )

        assert status == 201, body
        (made,) = agent_db.list_bots(USER)
        assert made["id"] != 99 and made["may_trade"] is False and made["paper"] is False
        assert made["model_id"] is None and made["connectors"] is None and made["position"] == 0
        assert made["toolkits"] == ["market"]
        assert KEY not in made["instructions"]

    def test_a_credential_in_the_name_of_a_bot_from_a_file_is_masked(self, client: Any) -> None:
        status, body = post_file(client, "import", bot_document(name=f"Desk {KEY}"))

        assert status == 201, body
        (made,) = agent_db.list_bots(USER)
        assert KEY not in made["name"] and "redacted" in made["name"]

    def test_the_check_shows_what_would_be_stored_and_stores_nothing(self, client: Any) -> None:
        status, body = post_file(
            client,
            "check",
            bot_document(
                instructions=f"Key {KEY}",
                skills=[{"name": "trade-plan", "description": "Use when sizing", "body": "- Size"}],
                memory="- 2026-12-04 · one\n\n- 2026-12-04 · two",
            ),
        )

        assert status == 200, body
        shown = body["data"]
        assert shown["kind"] == "bot_file" and shown["label"] == "Scout"
        (bot,) = shown["bots"]
        assert (bot["name"], bot["target"]) == ("Scout", "new")
        assert bot["counts"]["skills"]["added"] == 1 and bot["counts"]["facts"]["added"] == 2
        assert agent_db.list_bots(USER) == []

    @pytest.mark.parametrize(
        ("document", "message"),
        [
            (
                {"format": bot_file.FORMAT, "version": 2, "bot": {"name": "Scout"}},
                "This file was made by a newer OpenAlgo. Update, then import it again.",
            ),
            ({"format": bot_file.FORMAT, "version": 1}, "The file has no bot in it."),
            (bot_document(name=""), "The bot's name is required."),
            (bot_document(name=7), "The bot's name must be text."),
            (bot_document(shape="cube"), "The bot's shape must be one of"),
            (
                bot_document(skills=[{"name": "Trade Plan", "description": "Use", "body": "x"}]),
                "Skill 1: A skill name is lowercase words",
            ),
            (bot_document(skills=[{"name": "trade-plan"}]), "Skill 1 needs a name"),
            (
                bot_document(
                    skills=[
                        {"name": "trade-plan", "description": "Use when a", "body": "x"},
                        {"name": "trade-plans", "description": "Use when b", "body": "y"},
                    ]
                ),
                "The file has two skills named like trade-plans.",
            ),
            (
                bot_document(
                    skills=[
                        {"name": f"skill-{n}", "description": "Use when", "body": "x"}
                        for n in range(learned_skills.MAX_SKILLS + 1)
                    ]
                ),
                f"A bot keeps at most {learned_skills.MAX_SKILLS} skills.",
            ),
            (bot_document(memory="x\n" * (memory.MAX_LINES + 1)), "Memory holds at most"),
        ],
    )
    def test_a_file_that_breaks_a_rule_is_refused_with_the_reason_and_nothing_is_stored(
        self, client: Any, document: Any, message: str
    ) -> None:
        for path in ("check", "import"):
            status, body = post_file(client, path, document)

            assert status == 400, body
            assert body["message"].startswith(message)
        assert agent_db.list_bots(USER) == []

    def test_a_file_over_its_size_limit_is_refused(
        self, client: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(bot_file, "MAX_BYTES", 200)

        status, body = post_file(client, "import", bot_document(instructions="x" * 300))

        assert status == 400 and body["message"].startswith("A bot file is at most")
        assert agent_db.list_bots(USER) == []

    def test_an_import_past_the_bot_limit_is_refused(
        self, client: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(bots, "MAX_BOTS", 1)
        created, _failure = agent_db.create_bot(
            USER, bots.checked({"name": "Options desk"}, creating=True)
        )
        assert created is not None

        status, body = post_file(client, "import", bot_document())

        assert status == 400 and "keeps at most 1" in body["message"]
        assert len(agent_db.list_bots(USER)) == 1
