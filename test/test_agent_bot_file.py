"""A bot as a file: what its export holds, and what an import keeps of a file."""

from __future__ import annotations

import json
import types
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from agent_engines_harness import agent_app, scratch_agent_db, signed_in

from database import agent_db
from limiter import limiter
from services.agent import bot_file, bots, learned_skills, memory

USER = "trader"
OTHER = "someone-else"
API = "/agent/api"
KEY = "0123456789abcdef0123456789abcdef01234567"


@pytest.fixture
def client(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, rollover_half_a_day_away: None
) -> Iterator[Any]:
    _session, cleanup = scratch_agent_db(monkeypatch, tmp_path)
    monkeypatch.setattr(limiter, "enabled", False)
    yield signed_in(agent_app(), USER)
    cleanup()


def desk(user: str = USER, **values: Any) -> int:
    created, failure = agent_db.create_bot(
        user,
        bots.checked(
            {
                "name": "Options desk",
                "description": "Weekly options",
                "instructions": f"Keep answers short. My key is {KEY}.",
                "color": "teal",
                "face_color": "black",
                "shape": "hexagon",
                "toolkits": ["market", "options"],
                "may_trade": True,
                "paper": True,
                **values,
            },
            creating=True,
        ),
    )
    assert created is not None, failure
    return int(created["id"])


def learn(bot_key: int, name: str) -> None:
    stored, failure = agent_db.write_learned_skill(
        USER,
        bot_key,
        name,
        learned_skills.checked(name, "Use when planning a trade", "- Size first\n- Then the stop"),
        expected_revision=0,
        actor="person",
        summary="Added by you",
    )
    assert stored, failure


def remember(bot_key: int, notes: str) -> None:
    stored, failure = agent_db.write_memory(
        USER,
        bot_key,
        agent_db.MemoryState(notes=notes, archive="- old fact"),
        expected_revision=0,
        actor="person",
        summary="Edited by you",
    )
    assert stored is not None, failure


def exported(client: Any, ref: str, *, with_memory: bool = False) -> tuple[Any, dict]:
    response = client.get(f"{API}/bots/{ref}/export" + ("?memory=1" if with_memory else ""))
    assert response.status_code == 200, response.get_data(as_text=True)
    return response, json.loads(response.get_data(as_text=True))


def post_file(client: Any, path: str, document: Any) -> tuple[int, Any]:
    raw = document if isinstance(document, bytes) else json.dumps(document).encode()
    response = client.post(f"{API}{path}", data=raw, content_type="application/json")
    return response.status_code, response.get_json(silent=True)


def bot_document(**bot: Any) -> dict:
    return {"format": bot_file.FORMAT, "version": 1, "bot": {"name": "Scout", **bot}}


class TestExport:
    def test_a_bot_file_holds_its_definition_and_never_its_trading_model_or_ids(
        self, client: Any
    ) -> None:
        bot_id = desk()
        learn(bot_id, "trade-plan")
        remember(bot_id, "- 2026-12-04 · prefers weekly expiries")

        response, document = exported(client, str(bot_id))

        assert response.headers["Content-Disposition"] == (
            'attachment; filename="options-desk.openalgo-bot.json"'
        )
        assert response.headers["Cache-Control"] == "no-store"
        assert document["format"] == bot_file.FORMAT and document["version"] == 1
        bot = document["bot"]
        assert set(bot) == {
            "name",
            "description",
            "instructions",
            "color",
            "face_color",
            "shape",
            "toolkits",
            "skills",
        }
        assert bot["name"] == "Options desk" and bot["shape"] == "hexagon"
        assert bot["toolkits"] == ["market", "options"]
        assert KEY not in bot["instructions"] and "redacted" in bot["instructions"]
        assert bot["skills"] == [
            {
                "name": "trade-plan",
                "description": "Use when planning a trade",
                "body": "- Size first\n- Then the stop",
            }
        ]

    def test_its_notes_go_in_only_when_asked_and_its_archive_never(self, client: Any) -> None:
        bot_id = desk()
        remember(bot_id, "- 2026-12-04 · prefers weekly expiries")

        _response, document = exported(client, str(bot_id), with_memory=True)

        assert document["bot"]["memory"] == "- 2026-12-04 · prefers weekly expiries"
        assert "old fact" not in json.dumps(document)

    def test_the_built_in_bot_exports_its_name_skills_and_notes(self, client: Any) -> None:
        learn(memory.BUILTIN_BOT, "morning-scan")
        remember(memory.BUILTIN_BOT, "- 2026-12-04 · trades NIFTY only")

        _response, document = exported(client, "builtin", with_memory=True)

        bot = document["bot"]
        assert bot["name"] == bots.BUILTIN_NAME and bot["instructions"] is None
        assert [skill["name"] for skill in bot["skills"]] == ["morning-scan"]
        assert bot["memory"] == "- 2026-12-04 · trades NIFTY only"

    def test_a_credential_in_its_name_or_a_skill_s_name_stays_out_of_the_file(
        self, client: Any
    ) -> None:
        bot = desk(name=f"Desk {KEY}")
        learn(bot, f"plan-{KEY}")
        learn(bot, "option-trade-plan")

        response, document = exported(client, str(bot))

        assert KEY not in json.dumps(document)
        assert "redacted" in document["bot"]["name"]
        names = sorted(skill["name"] for skill in document["bot"]["skills"])
        assert names[0] == "option-trade-plan" and names[1].startswith("redacted-skill-")
        assert KEY not in response.headers["Content-Disposition"]
        status, body = post_file(client, "/bots/import", document)
        assert status == 201, body

    def test_another_traders_bot_is_not_found(self, client: Any) -> None:
        theirs = desk(OTHER)

        assert client.get(f"{API}/bots/{theirs}/export").status_code == 404
        assert client.get(f"{API}/bots/nope/export").status_code == 404


class TestImport:
    def test_an_exported_bot_comes_back_as_a_new_bot_that_may_not_trade(self, client: Any) -> None:
        bot_id = desk()
        learn(bot_id, "trade-plan")
        remember(bot_id, "- 2026-12-04 · prefers weekly expiries")
        _response, document = exported(client, str(bot_id), with_memory=True)

        status, body = post_file(client, "/bots/import", document)

        assert status == 201, body
        made = body["data"]
        assert made["id"] != bot_id and made["name"] == "Options desk"
        assert (made["color"], made["face_color"], made["shape"]) == ("teal", "black", "hexagon")
        assert made["toolkits"] == ["market", "options"]
        assert made["may_trade"] is False and made["paper"] is False
        assert made["model_id"] is None and made["connectors"] is None
        assert [skill.name for skill in agent_db.list_learned_skills(USER, made["id"]) or []] == [
            "trade-plan"
        ]
        state = agent_db.read_memory(USER, made["id"])
        assert state is not None
        assert state.notes == "- 2026-12-04 · prefers weekly expiries" and state.archive == ""
        (noted,) = agent_db.memory_changes(USER, made["id"]) or []
        assert (noted["actor"], noted["summary"]) == ("person", bot_file.IMPORTED)
        (learned,) = agent_db.skill_changes(USER, made["id"]) or []
        assert (learned["actor"], learned["summary"]) == ("person", bot_file.IMPORTED)

    def test_fields_a_file_should_not_carry_are_dropped(self, client: Any) -> None:
        status, body = post_file(
            client,
            "/bots/import",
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
        made = body["data"]
        assert made["id"] != 99 and made["may_trade"] is False and made["paper"] is False
        assert made["model_id"] is None and made["connectors"] is None and made["position"] == 0
        assert made["toolkits"] == ["market"]
        assert KEY not in made["instructions"]

    def test_a_credential_in_the_name_of_a_bot_from_a_file_is_masked(self, client: Any) -> None:
        status, body = post_file(client, "/bots/import", bot_document(name=f"Desk {KEY}"))

        assert status == 201, body
        assert KEY not in body["data"]["name"] and "redacted" in body["data"]["name"]

    def test_the_check_shows_what_would_be_stored_and_stores_nothing(self, client: Any) -> None:
        status, body = post_file(
            client,
            "/bots/import/check",
            bot_document(
                instructions=f"Key {KEY}",
                skills=[{"name": "trade-plan", "description": "Use when sizing", "body": "- Size"}],
                memory="- 2026-12-04 · one\n\n- 2026-12-04 · two",
            ),
        )

        assert status == 200, body
        shown = body["data"]
        assert shown["name"] == "Scout" and KEY not in shown["instructions"]
        assert shown["toolkits"] is None
        assert shown["skills"] == ["trade-plan"] and shown["memory_lines"] == 2
        assert agent_db.list_bots(USER) == []

    @pytest.mark.parametrize(
        ("document", "message"),
        [
            (b"not json", "This is not a bot file: it is not JSON."),
            ({"format": "other", "version": 1, "bot": {}}, "This is not an OpenAlgo bot file."),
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
        for path in ("/bots/import/check", "/bots/import"):
            status, body = post_file(client, path, document)

            assert status == 400, body
            assert body["message"].startswith(message)
        assert agent_db.list_bots(USER) == []

    def test_a_file_over_the_size_limit_is_refused_unread(
        self, client: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(bot_file, "MAX_BYTES", 200)

        status, body = post_file(client, "/bots/import", bot_document(instructions="x" * 300))

        assert status == 413 and body["message"].startswith("A bot file is at most")
        assert agent_db.list_bots(USER) == []

    def test_an_import_past_the_bot_limit_is_refused(
        self, client: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(bots, "MAX_BOTS", 1)
        desk()

        status, body = post_file(client, "/bots/import", bot_document())

        assert status == 400 and body["message"] == "A user may have at most 1 bots"

    def test_a_failed_import_leaves_no_bot_and_no_skills(
        self, client: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        journalled = agent_db._journal_skill
        calls = types.SimpleNamespace(count=0)

        def second_fails(*args: Any, **kwargs: Any) -> None:
            calls.count += 1
            if calls.count == 2:
                raise RuntimeError("disk full")
            journalled(*args, **kwargs)

        monkeypatch.setattr(agent_db, "_journal_skill", second_fails)
        document = bot_document(
            skills=[
                {"name": "trade-plan", "description": "Use when sizing", "body": "- Size"},
                {"name": "exit-rules", "description": "Use when exiting", "body": "- Stop"},
            ],
            memory="- 2026-12-04 · one",
        )

        status, _body = post_file(client, "/bots/import", document)

        assert status == 500
        assert agent_db.list_bots(USER) == []
        assert agent_db.list_learned_skills(USER, 1) == []
        state = agent_db.read_memory(USER, 1)
        assert state is not None and state.revision == 0


class TestFileName:
    @pytest.mark.parametrize(
        ("name", "expected"),
        [
            ("Options desk", "options-desk.openalgo-bot.json"),
            ("  Nifty: 0DTE / scalps!  ", "nifty-0dte-scalps.openalgo-bot.json"),
            ("....", "bot.openalgo-bot.json"),
        ],
    )
    def test_the_download_is_named_after_the_bot(self, name: str, expected: str) -> None:
        assert bot_file.file_name(name) == expected
