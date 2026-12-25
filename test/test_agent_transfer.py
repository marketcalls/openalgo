"""Moving an agent: what its file holds and leaves out, and what an import brings, merges and skips."""

from __future__ import annotations

import io
import json
import zipfile
from collections.abc import Iterator
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from agent_engines_harness import agent_app, scratch_agent_db, signed_in

from blueprints.agent_transfer import agent_transfer_bp
from database import agent_db
from limiter import limiter
from services.agent import bots, journal, learned_skills, memory, routine_triggers, routines
from services.agent import settings as agent_settings
from services.agent.mcp import store
from services.agent.skills import uploads
from services.agent.transfer import importer

USER = "trader"
API = "/agent/api/transfer"
HEX_KEY = "0123456789abcdef0123456789abcdef01234567"
MODEL_KEY = "sk-plantedmodelkey4f9a8b7c6d5e3f2a"
HEADER_KEY = "planted-header-secret-77aa"
PAIRING = "planted-pairing-9911"
URL_KEY = "planted-url-key-5566"
VAULT_VALUE = "planted-vault-value-3344"
TOOL_ARG = "planted-tool-arg-1212"
TYPED_KEY = "sk-livetypedkeyabcdefghijklmnop"
PLANTED = (MODEL_KEY, HEADER_KEY, PAIRING, URL_KEY, VAULT_VALUE, TOOL_ARG, TYPED_KEY, HEX_KEY)
PAGE_TOKEN = "planted-page-token-8822"
PATH_KEY = "fedcba9876543210fedcba9876543210fedcba98"
CONNECTOR_TOKEN = "planted-connector-token-4411"
WEBHOOK_TOKEN = routine_triggers.new_token()
PAGE = f"https://example.com/{PATH_KEY}/results?id={PAGE_TOKEN}&access_token={PAGE_TOKEN}"
PAGE_AS_HELD = "https://example.com"
B64_TOKEN = "OTc4ZGM2YjEtNzQ4Ny00YzBkLWE1YWYtNDM5ZjQw"
BETA = f"https://tools.example.com/api/mcp/s/{B64_TOKEN}/mcp?ws={CONNECTOR_TOKEN}"
BETA_AS_HELD = "https://tools.example.com"
IMPORTED = 'imported from "OpenAlgo export of'
ACCOUNT_NUMBER = "planted-account-4411"

LIVE_NOTES = [
    '- 2026-12-01 · from chat "Morning" · prefers weekly expiries',
    "- 2026-12-02 · keeps the stop at 1% of capital · until 2099-01-01",
    "Always answer in English",
]
GONE_NOTES = [
    "- 2026-11-01 · trades BANKNIFTY on Thursdays · until 2026-11-02",
    "- ~~2026-11-03 · risks 2% a trade~~ · superseded 2026-11-04",
    f"- 2026-12-03 · my account number ends {ACCOUNT_NUMBER}",
]
ARCHIVE = "- 2026-10-01 · liked FINNIFTY once · moved 2026-11-01"


def transfer_app() -> Any:
    app = agent_app()
    app.register_blueprint(agent_transfer_bp)
    return app


def fresh_store(monkeypatch: pytest.MonkeyPatch, folder: Path) -> Any:
    folder.mkdir(parents=True, exist_ok=True)
    _session, cleanup = scratch_agent_db(monkeypatch, folder)
    return cleanup


@pytest.fixture
def client(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, rollover_half_a_day_away: None
) -> Iterator[Any]:
    cleanup = fresh_store(monkeypatch, tmp_path / "source")
    monkeypatch.setattr(limiter, "enabled", False)
    yield signed_in(transfer_app(), USER)
    cleanup()


def commit(*rows: Any) -> None:
    agent_db.db_session.add_all(rows)
    agent_db.db_session.commit()


def make_bot(name: str = "Options desk", **values: Any) -> int:
    created, failure = agent_db.create_bot(
        USER,
        bots.checked(
            {
                "name": name,
                "description": "Weekly options",
                "instructions": f"Keep answers short. My key is {HEX_KEY}.",
                "color": "teal",
                "face_color": "black",
                "shape": "hexagon",
                "toolkits": ["market"],
                "may_trade": True,
                "paper": True,
                **values,
            },
            creating=True,
        ),
    )
    assert created is not None, failure
    return int(created["id"])


def learn(bot_key: int, name: str, body: str, revision: int = 0) -> None:
    stored, failure = agent_db.write_learned_skill(
        USER,
        bot_key,
        name,
        learned_skills.checked(name, "Use when planning a trade", body),
        expected_revision=revision,
        actor="person",
        summary="Written by you",
    )
    assert stored, failure


def remember(bot_key: int, notes: list[str], archive: str = "", forgotten: str = "") -> None:
    state = agent_db.read_memory(USER, bot_key)
    assert state is not None
    stored, failure = agent_db.write_memory(
        USER,
        bot_key,
        agent_db.MemoryState(notes="\n".join(notes), archive=archive, forgotten=forgotten),
        expected_revision=state.revision,
        actor="person",
        summary="Edited by you",
    )
    assert stored is not None, failure


def chat(bot_id: int | None, title: str) -> int:
    made, failure = agent_db.create_conversation(USER, title=title, bot_id=bot_id)
    assert made is not None, failure
    return int(made["id"])


def seed() -> int:
    """A full agent: a bot with everything, the built-in bot, a pack, a connector, keys."""
    now = agent_db.utcnow()
    assert agent_db.set_secret("model:1:api_key", MODEL_KEY)[0]
    assert agent_db.set_secret(store.secret_name("alpha", "Authorization"), HEADER_KEY)[0]
    assert agent_db.set_secret("vault:broker", VAULT_VALUE)[0]
    commit(
        agent_db.AgMcpServer(
            key="alpha",
            source="custom",
            title="Alpha data",
            url=f"https://mcp.example.com/sse?api_key={URL_KEY}&region=in",
            description="Prices",
            use_for="",
            enabled=True,
            header_names=["Authorization"],
            trusted_tools=[],
            tool_permissions={},
            auth_method="header",
            config_rev=1,
            created_at=now,
            updated_at=now,
        ),
        agent_db.AgChannel(
            user_id=USER, kind="telegram", external_id=PAIRING, chat_id=PAIRING, label="phone"
        ),
    )
    agent_db.hold_secrets_for_masking()
    pack = uploads.checked_files(
        {"SKILL.md": "---\nname: swing-scan\ndescription: Use when scanning\n---\n\nHigher lows.\n"}
    )
    assert agent_db.store_uploaded_skill(pack, replacing=False)[0] is not None

    desk = make_bot()
    agent_db.db_session.query(agent_db.AgBot).filter_by(id=desk).update(
        {"connectors": ["alpha"], "skills": ["swing-scan"]}
    )
    agent_db.db_session.commit()
    remember(desk, LIVE_NOTES + GONE_NOTES, archive=ARCHIVE, forgotten="account number")
    learn(desk, "trade-plan", "- Size first")
    learn(desk, "trade-plan", "- Size first\n- Then the stop", revision=1)
    learn(memory.BUILTIN_BOT, "morning-scan", "- Scan the gainers")
    remember(memory.BUILTIN_BOT, ["- 2026-12-04 · trades NIFTY only"])

    values = routines.checked(
        {
            "name": "Open check",
            "task": "Check the open",
            "trigger": "schedule",
            "schedule": {"kind": "daily", "at": "09:20", "days": "12345"},
            "enabled": True,
            "options": {"web_search": True, "trading_enabled": True},
        },
        creating=True,
    )
    assert agent_db.create_routine(USER, desk, values)[0] is not None

    morning = chat(desk, "Morning")
    watch = agent_db.NewWatch(
        "NIFTY", "NSE", "above", 24500.0, "Tell me", now + timedelta(days=5), None, {}
    )
    assert agent_db.add_watch(USER, desk, morning, watch)[0] is not None
    agent_db.add_message(morning, "user", f"My saved key is {VAULT_VALUE} and {TYPED_KEY}")
    agent_db.add_message(
        morning,
        "assistant",
        "Noted, weekly expiries.",
        tools=[{"name": "get_quote", "args": {"api_key": TOOL_ARG, "symbol": "NIFTY"}}],
    )
    commit(
        agent_db.AgAudit(
            user_id=USER,
            bot_id=desk,
            phase="result",
            tool="place_order",
            args={"action": "BUY", "quantity": 75, "symbol": "NIFTY"},
            ok=True,
            paper=True,
            order_ids=["2512110001"],
            conversation_id=morning,
            ts=now,
        )
    )
    agent_settings.update({"max_order_value": "50000"})
    return desk


def plant_addresses(desk: int) -> None:
    """A watched page, a webhook routine and a connector, each with a token in its address."""
    now = agent_db.utcnow()
    schedule = {"kind": "daily", "at": "09:30", "days": "12345"}
    page: dict[str, Any] = {
        "name": "Results page",
        "task": "Tell me what changed",
        "trigger": "schedule",
    }
    page |= {"schedule": schedule, "kind": "check", "check_spec": {"type": "url", "url": PAGE}}
    assert agent_db.create_routine(USER, desk, page)[0] is not None
    hook: dict[str, Any] = {"name": "Alert hook", "task": "Read the alert", "trigger": "webhook"}
    hook |= {"webhook_hash": routine_triggers.digest(WEBHOOK_TOKEN)}
    assert agent_db.create_routine(USER, desk, hook)[0] is not None
    commit(
        agent_db.AgMcpServer(
            key="beta",
            source="custom",
            title="Beta tools",
            url=BETA,
            description="Tools",
            use_for="",
            enabled=True,
            header_names=[],
            trusted_tools=[],
            tool_permissions={},
            auth_method=None,
            config_rev=1,
            created_at=now,
            updated_at=now,
        )
    )
    agent_db.db_session.query(agent_db.AgBot).filter_by(id=desk).update(
        {"connectors": ["alpha", "beta"]}
    )
    agent_db.db_session.commit()


def download(client: Any, query: str = "") -> bytes:
    response = client.get(f"{API}/export{query}")
    assert response.status_code == 200, response.get_data(as_text=True)
    assert response.mimetype == "application/zip"
    assert response.headers["Cache-Control"] == "no-store"
    return response.get_data()


def entries(data: bytes) -> dict[str, Any]:
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        return {
            name: json.loads(archive.read(name)) if name.endswith(".json") else archive.read(name)
            for name in archive.namelist()
        }


def send(
    client: Any, path: str, data: bytes, *, name: str = "agent.zip", choices: Any = None
) -> tuple[int, Any]:
    query = {"file": name}
    if choices is not None:
        query["choices"] = json.dumps(choices)
    response = client.post(
        f"{API}/{path}",
        query_string=query,
        data=data,
        content_type="application/octet-stream",
    )
    return response.status_code, response.get_json(silent=True)


def bot_rows() -> list[dict[str, Any]]:
    return agent_db.list_bots(USER)


def named(name: str) -> dict[str, Any]:
    (row,) = [row for row in bot_rows() if row["name"] == name]
    return row


def facts(text: str) -> list[str]:
    return [memory.fact_of(line) for line in text.splitlines() if line.strip()]


def counts() -> dict[str, int]:
    session = agent_db.db_session
    return {
        model.__tablename__: session.query(model).count()
        for model in (
            agent_db.AgBot,
            agent_db.AgSkill,
            agent_db.AgSkillChange,
            agent_db.AgMemoryChange,
            agent_db.AgRoutine,
            agent_db.AgWatch,
            agent_db.AgConversation,
            agent_db.AgMessage,
            agent_db.AgImportedCall,
            agent_db.AgUploadedSkill,
            agent_db.AgMcpServer,
        )
    }


class TestExport:
    def test_the_file_holds_every_bot_and_what_each_learned(self, client: Any) -> None:
        seed()

        found = entries(download(client, "?chats=1"))

        manifest = found["manifest.json"]
        assert (manifest["format"], manifest["version"]) == ("openalgo.agent", 1)
        assert manifest["counts"]["bots"] == 2 and manifest["counts"]["skills"] == 2
        assert set(found) >= {
            "bots/builtin/bot.json",
            "bots/bot-1/bot.json",
            "bots/bot-1/memory.json",
            "bots/bot-1/skills.json",
            "bots/bot-1/journal.json",
            "bots/bot-1/routines.json",
            "bots/bot-1/watches.json",
            "bots/bot-1/chats.json",
            "connectors.json",
            "settings.json",
            "skills/swing-scan/SKILL.md",
        }
        desk = found["bots/bot-1/bot.json"]
        assert desk["profile"]["name"] == "Options desk"
        assert desk["switches"]["may_trade"] is True and desk["switches"]["skills"] == [
            "swing-scan"
        ]
        assert found["bots/bot-1/memory.json"] == {"notes": LIVE_NOTES, "archive": [ARCHIVE]}
        (skill,) = found["bots/bot-1/skills.json"]
        assert skill["body"] == "- Size first\n- Then the stop" and len(skill["history"]) == 2
        (call,) = found["bots/bot-1/journal.json"]["calls"]
        assert (call["tool"], call["outcome"], call["chat"]) == ("place_order", "done", "Morning")
        assert "symbol=NIFTY" in call["line"]
        (routine,) = found["bots/bot-1/routines.json"]
        assert routine["name"] == "Open check" and routine["schedule"]["at"] == "09:20"
        (watch,) = found["bots/bot-1/watches.json"]
        assert (watch["symbol"], watch["condition"], watch["level"]) == ("NIFTY", "above", 24500.0)
        (morning,) = found["bots/bot-1/chats.json"]
        assert [m["role"] for m in morning["messages"]] == ["user", "assistant"]

    def test_no_key_token_pairing_or_vault_value_is_anywhere_in_the_file(self, client: Any) -> None:
        seed()

        text = json.dumps({k: str(v) for k, v in entries(download(client, "?chats=1")).items()})

        for planted in PLANTED:
            assert planted not in text, planted
        for gone in ("BANKNIFTY", "risks 2%", "account number", ACCOUNT_NUMBER):
            assert gone not in text, gone
        connector = entries(download(client))["connectors.json"]["connectors"][0]
        assert connector["url"] == "https://mcp.example.com"
        assert connector["address_hidden"] is True
        assert connector["header_names"] == ["Authorization"]

    def test_no_token_in_an_address_reaches_the_file(self, client: Any) -> None:
        plant_addresses(seed())

        found = entries(download(client, "?chats=1"))

        text = json.dumps({k: str(v) for k, v in found.items()})
        hook = routine_triggers.digest(WEBHOOK_TOKEN)
        planted = (PAGE_TOKEN, PATH_KEY, B64_TOKEN, CONNECTOR_TOKEN, WEBHOOK_TOKEN, hook, PAIRING)
        for value in planted:
            assert value not in text, value
        routines_of = {r["name"]: r for r in found["bots/bot-1/routines.json"]}
        page = routines_of["Results page"]
        assert page["check"] == {"type": "url", "url": PAGE_AS_HELD}
        assert page["address_hidden"] is True
        assert routines_of["Open check"]["address_hidden"] is False
        assert routines_of["Alert hook"]["trigger"] == "webhook"
        listed = {c["key"]: c for c in found["connectors.json"]["connectors"]}
        assert (listed["beta"]["url"], listed["beta"]["address_hidden"]) == (BETA_AS_HELD, True)

    def test_every_common_key_shape_stays_out_of_memory_chats_and_skills(self, client: Any) -> None:
        import test_agent_redaction as redaction_tests

        desk = seed()
        values = [*redaction_tests.SECRET_SHAPES.values()]
        values += [value for _text, value in redaction_tests.NAMED_SHAPES.values()]
        texts = [*redaction_tests.SECRET_SHAPES.values()]
        texts += [text for text, _value in redaction_tests.NAMED_SHAPES.values()]
        said = " and ".join(texts)
        remember(desk, [f"- 2026-12-05 · {text}" for text in texts])
        learn(desk, "keys", f"- {said}")
        talk = chat(desk, "Keys")
        agent_db.add_message(talk, "user", said)
        agent_db.add_message(talk, "assistant", f"Saved: {said}")

        data = download(client, "?chats=1")

        with zipfile.ZipFile(io.BytesIO(data)) as made:
            blob = "".join(made.read(name).decode("utf-8") for name in made.namelist())
        assert "Saved:" in blob and "keys" in blob
        for value in values:
            assert value not in blob, value

    def test_a_host_label_that_reads_as_a_token_is_hidden(self) -> None:
        from services.agent.transfer import package

        uuid = "3f2b9c1e-8d4a-4f6b-9a2c-1e5d7b8c9a0f"
        hidden = {
            f"https://{uuid}.mcp.example.com/mcp": "https://hidden.mcp.example.com",
            "https://k7xq9z2mvb8wp4tr6ynd3hc5qz.mcp.example.com": "https://hidden.mcp.example.com",
            f"https://{B64_TOKEN}.example.com/": "https://hidden.example.com",
            "https://pants-quarter-elephant.trycloudflare.com/mcp": (
                "https://hidden.trycloudflare.com"
            ),
        }
        for url, held in hidden.items():
            assert package.portable_address(url) == package.Address(held, True), url
        for url in ("https://mcp.example.com", "https://api2.example.com", "http://127.0.0.1:8080"):
            assert package.portable_address(url) == package.Address(url, False), url

    def test_the_most_bots_a_trader_may_have_all_go_in_beside_the_built_in_bot(
        self, client: Any
    ) -> None:
        for number in range(bots.MAX_BOTS):
            make_bot(f"Desk {number}")

        data = download(client)

        found = entries(data)
        assert sum(path.endswith("/bot.json") for path in found) == bots.MAX_BOTS + 1
        assert found["manifest.json"]["counts"]["bots"] == bots.MAX_BOTS + 1
        summary = client.get(f"{API}/summary").get_json()["data"]
        assert summary["bots"] == bots.MAX_BOTS + 1
        status, review = send(client, "check", data)
        assert status == 200, review
        assert len(review["data"]["bots"]) == bots.MAX_BOTS + 1

    def test_chats_stay_out_unless_asked(self, client: Any) -> None:
        seed()

        found = entries(download(client))

        assert not any(name.endswith("chats.json") for name in found)
        assert found["manifest.json"]["chats"] is False

    def test_the_summary_counts_the_chats_before_the_file_is_made(self, client: Any) -> None:
        desk = seed()

        everything = client.get(f"{API}/summary").get_json()["data"]
        one = client.get(f"{API}/summary?bot={desk}").get_json()["data"]

        assert everything["bots"] == 2 and everything["uploaded"] == 1
        assert everything["chats"]["count"] == 1 and everything["chats"]["messages"] == 2
        assert everything["chats"]["bytes"] > 40
        assert one["bot_chats"]["count"] == 1
        assert client.get(f"{API}/summary?bot=builtin").get_json()["data"]["bot_chats"] == {
            "count": 0,
            "messages": 0,
            "bytes": 0,
        }

    def test_one_bot_exports_alone_with_the_skills_and_connectors_it_uses(
        self, client: Any
    ) -> None:
        desk = seed()

        found = entries(download(client, f"?bot={desk}"))

        assert {name.split("/")[1] for name in found if name.startswith("bots/")} == {"bot-0"}
        assert "settings.json" not in found and "skills/swing-scan/SKILL.md" in found
        assert [c["key"] for c in found["connectors.json"]["connectors"]] == ["alpha"]
        assert found["manifest.json"]["scope"] == "bot"
        bare = entries(download(client, f"?bot={desk}&memory=0"))
        assert "bots/bot-0/memory.json" not in bare and "bots/bot-0/journal.json" not in bare

    def test_another_traders_bot_or_a_wrong_name_is_not_found(self, client: Any) -> None:
        seed()
        created, _failure = agent_db.create_bot(
            "someone-else", bots.checked({"name": "Theirs"}, creating=True)
        )
        assert created is not None

        assert client.get(f"{API}/export?bot={created['id']}").status_code == 404
        assert client.get(f"{API}/export?bot=nope").status_code == 404


class TestRoundTrip:
    def test_an_export_imported_into_a_fresh_store_brings_every_learning(
        self, client: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        seed()
        data = download(client, "?chats=1")
        exported = entries(data)
        fresh_store(monkeypatch, tmp_path / "target")

        status, review = send(client, "check", data)
        assert status == 200, review
        shown = review["data"]
        assert [(b["key"], b["target"]) for b in shown["bots"]] == [
            ("builtin", "new"),
            ("bot-1", "new"),
        ]
        assert shown["bots"][1]["counts"]["facts"] == {"added": 3, "skipped": 0}
        assert shown["packs"]["added"] == ["swing-scan"] and shown["nothing_new"] is False
        assert bot_rows() == []

        status, body = send(client, "import", data)
        assert status == 201, body

        desk = named("Options desk")
        assert (desk["shape"], desk["toolkits"]) == ("hexagon", ["market"])
        assert desk["may_trade"] is False and desk["skills"] == [] and desk["model_id"] is None
        assert desk["connectors"] == ["alpha_data"]
        state = agent_db.read_memory(USER, desk["id"])
        assert state is not None
        assert facts(state.notes) == facts("\n".join(exported["bots/bot-1/memory.json"]["notes"]))
        assert all(IMPORTED in line for line in state.notes.splitlines())
        assert state.notes.splitlines()[1].endswith("until 2099-01-01")
        assert facts(state.archive) == facts(ARCHIVE) and IMPORTED in state.archive
        (skill,) = agent_db.list_learned_skills(USER, desk["id"]) or []
        assert (skill.name, skill.body, skill.enabled) == (
            "trade-plan",
            "- Size first\n- Then the stop",
            False,
        )
        history = agent_db.skill_changes(USER, desk["id"]) or []
        assert len(history) == 3 and history[0]["summary"].startswith("Imported from")
        (routine,) = agent_db.list_routines(USER, desk["id"]) or []
        assert routine["enabled"] is False and routine["name"] == "Open check"
        assert routine["options"]["trading_enabled"] is False
        assert routine["schedule"]["at"] == "09:20" and routine["has_address"] is False
        (watch,) = agent_db.active_watches_of(USER, desk["id"]) or []
        assert watch["status"] == "paused" and watch["level"] == 24500.0
        copy = named(agent_db.BUILTIN_BOT_NAME)
        assert copy["may_trade"] is False
        held = agent_db.read_memory(USER, copy["id"])
        assert held is not None and facts(held.notes) == ["trades NIFTY only"]
        assert IMPORTED in held.notes
        assert [s.name for s in agent_db.list_learned_skills(USER, copy["id"]) or []] == [
            "morning-scan"
        ]
        builtin = agent_db.read_memory(USER, memory.BUILTIN_BOT)
        assert builtin is not None and builtin.notes == ""
        assert agent_db.list_learned_skills(USER, memory.BUILTIN_BOT) == []
        (pack,) = agent_db.list_uploaded_skills() or []
        assert pack["name"] == "swing-scan"
        assert (bots.payload(None, USER) or {})["skills"] == []
        (connector,) = store.read_rows()
        assert (connector.key, connector.enabled, connector.header_names) == (
            "alpha_data",
            False,
            (),
        )
        assert connector.url == "https://mcp.example.com"
        assert agent_settings.get_all(fresh=True)["max_order_value"] != "50000.00"

    def test_imported_chats_are_found_by_a_past_chat_search_and_calls_show_in_the_journal(
        self, client: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        seed()
        data = download(client, "?chats=1")
        fresh_store(monkeypatch, tmp_path / "target")

        assert send(client, "import", data)[0] == 201

        desk = named("Options desk")
        found = agent_db.recall_messages(USER, desk["id"], ["weekly"]) or []
        assert [row["content"] for row in found] == ["Noted, weekly expiries."]
        day = journal.read(USER, desk["id"], journal.today())
        assert day is not None
        (call,) = journal.to_dict(day)["calls"]
        assert call["imported"] is True and call["chat"] == "Morning"
        assert call["conversation_id"] is None and "symbol=NIFTY" in call["line"]
        (morning,) = (
            agent_db.db_session.query(agent_db.AgConversation).filter_by(title="Morning").all()
        )
        assert morning.noticed_through is not None

    def test_an_address_with_its_values_hidden_comes_off_and_asks_for_the_real_one(
        self, client: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        plant_addresses(seed())
        data = download(client)
        status, here = send(client, "check", data)
        assert status == 200, here
        assert here["data"]["connectors"]["added"] == []
        offered = here["data"]["connectors"]["offered"]
        assert offered and all(offer["taken"] is False for offer in offered)

        fresh_store(monkeypatch, tmp_path / "target")
        status, review = send(client, "check", data)
        assert status == 200, review
        notes = "\n".join(review["data"]["notes"])
        assert 'The routine "Results page" comes off' in notes
        assert "The connector Beta tools comes off" in notes
        assert send(client, "import", data)[0] == 201

        (desk,) = [row for row in bot_rows() if row["name"] == "Options desk"]
        listed = {r["name"]: r for r in agent_db.list_routines(USER, desk["id"]) or []}
        page = listed["Results page"]
        assert (page["enabled"], page["check"]) == (False, {"type": "url", "url": PAGE_AS_HELD})
        assert listed["Alert hook"]["has_address"] is False
        beta = next(row for row in store.read_rows() if row.title == "Beta tools")
        assert (beta.url, beta.enabled) == (BETA_AS_HELD, False)

    def test_the_same_file_again_comes_in_new_unless_merged_where_it_went_which_adds_nothing(
        self, client: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        seed()
        data = download(client, "?chats=1")
        fresh_store(monkeypatch, tmp_path / "target")
        assert send(client, "import", data)[0] == 201
        before = counts()
        went = [named(agent_db.BUILTIN_BOT_NAME)["id"], named("Options desk")["id"]]

        status, review = send(client, "check", data)
        assert status == 200 and review["data"]["imported_before"] is True
        assert [b["target"] for b in review["data"]["bots"]] == ["new", "new"]
        assert [b["earlier"] for b in review["data"]["bots"]] == went
        merged = {"bots": {"builtin": went[0], "bot-1": went[1]}}
        status, review = send(client, "check", data, choices=merged)
        again = send(client, "import", data, choices=merged)

        assert status == 200 and review["data"]["nothing_new"] is True
        assert again[0] == 201
        assert counts() == before

    def test_the_settings_come_only_when_ticked_and_only_the_stricter_ones(
        self, client: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        seed()
        agent_settings.update({"trading_enabled": True, "allowed_exchanges": ["NSE"]})
        data = download(client)
        fresh_store(monkeypatch, tmp_path / "target")
        agent_settings.update({"max_order_value": "90000"})

        status, review = send(client, "check", data, choices={"settings": True})
        assert status == 200, review
        offered = {row["key"]: row["offered"] for row in review["data"]["settings"]}
        assert offered["max_order_value"] is True and offered["trading_enabled"] is False
        assert offered["allowed_exchanges"] is True

        assert send(client, "import", data, choices={"settings": True})[0] == 201

        now = agent_settings.get_all(fresh=True)
        assert now["max_order_value"] == "50000.00" and now["allowed_exchanges"] == ["NSE"]
        assert now["trading_enabled"] is False


class TestMerge:
    def test_merged_into_a_bot_here_it_keeps_every_field_and_the_file_text_goes_to_its_archive(
        self, client: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        seed()
        data = download(client)
        fresh_store(monkeypatch, tmp_path / "target")
        mine = make_bot(
            description=None,
            instructions="Mine.",
            shape="star",
            may_trade=False,
            toolkits=["options"],
        )
        remember(mine, ['- 2026-12-05 · from chat "x" · prefers weekly expiries.'])
        merged = {"bots": {"bot-1": mine}}

        status, review = send(client, "check", data, choices=merged)
        assert status == 200
        desk = review["data"]["bots"][1]
        assert desk["target"] == mine and desk["fills"] == []
        assert desk["offers"] == ["description", "instructions"]
        assert desk["profile"]["instructions"].startswith("Keep answers short.")
        assert desk["counts"]["facts"] == {"added": 0, "skipped": 1}
        assert len(desk["note_offers"]) == 2 and desk["note_takes"] == []

        assert send(client, "import", data, choices=merged)[0] == 201

        row = named("Options desk")
        assert (row["shape"], row["toolkits"], row["may_trade"]) == ("star", ["options"], False)
        assert (row["description"], row["instructions"]) == (None, "Mine.")
        assert agent_db.bot_changes(USER, mine) == []
        state = agent_db.read_memory(USER, mine)
        assert state is not None and len(state.notes.splitlines()) == 1
        assert all(line in state.archive for line in desk["note_offers"])
        assert 'imported from "job of Options desk" · Weekly options' in state.archive
        assert 'imported from "instructions of Options desk" · Keep answers short.' in (
            state.archive
        )

    def test_the_file_job_and_instructions_come_in_only_ticked_and_through_the_history(
        self, client: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        seed()
        data = download(client)
        fresh_store(monkeypatch, tmp_path / "target")
        mine = make_bot(description=None, instructions="Mine.")
        ticked = {"bots": {"bot-1": mine}, "take": {"bot-1": True}}

        status, review = send(client, "check", data, choices=ticked)
        assert status == 200, review
        assert review["data"]["bots"][1]["fills"] == ["description", "instructions"]
        assert send(client, "import", data, choices=ticked)[0] == 201

        row = named("Options desk")
        assert row["description"] == "Weekly options"
        assert row["instructions"].startswith("Keep answers short.")
        assert HEX_KEY not in row["instructions"]
        changes = {change["field"]: change for change in agent_db.bot_changes(USER, mine) or []}
        assert set(changes) == {"description", "instructions"}
        assert changes["instructions"]["before"] == "Mine."
        assert changes["instructions"]["restorable"] is True
        state = agent_db.read_memory(USER, mine)
        assert state is not None and "instructions of Options desk" not in state.archive
        status, body = send(client, "check", data, choices={"take": {"bot-1": "yes"}})
        assert status == 400 and "take" in body["message"]
        status, body = send(client, "check", data, choices={"notes": {"bot-1": "all"}})
        assert status == 400 and "notes" in body["message"]
        status, body = send(client, "check", data, choices={"connectors": {"alpha": 1}})
        assert status == 400 and "connectors" in body["message"]

    def test_a_skill_whose_name_is_taken_comes_in_under_a_new_name(
        self, client: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        seed()
        data = download(client)
        fresh_store(monkeypatch, tmp_path / "target")
        mine = make_bot()
        learn(mine, "trade-plan", "- My own plan")
        merged = {"bots": {"bot-1": mine}}

        status, review = send(client, "check", data, choices=merged)
        assert status == 200
        assert review["data"]["bots"][1]["renamed"] == [
            {"what": "skill", "from": "trade-plan", "to": "trade-plan-2"}
        ]

        assert send(client, "import", data, choices=merged)[0] == 201

        names = {s.name: s.body for s in agent_db.list_learned_skills(USER, mine) or []}
        assert names == {
            "trade-plan": "- My own plan",
            "trade-plan-2": "- Size first\n- Then the stop",
        }

    def test_a_bot_named_like_one_here_comes_in_as_a_new_bot_that_cannot_trade(
        self, client: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        seed()
        data = download(client)
        fresh_store(monkeypatch, tmp_path / "target")
        mine = make_bot(may_trade=True)

        status, review = send(client, "check", data)
        assert status == 200 and review["data"]["bots"][1]["target"] == "new"
        status, _body = send(client, "import", data)

        assert status == 201
        rows = [row for row in bot_rows() if row["name"] == "Options desk"]
        assert [(row["id"] == mine, row["may_trade"]) for row in rows] == [
            (True, True),
            (False, False),
        ]
        state = agent_db.read_memory(USER, mine)
        assert state is None or state.notes == ""

    def test_the_built_in_bot_of_a_file_becomes_a_new_bot_unless_the_trader_chooses(
        self, client: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        seed()
        data = download(client)
        fresh_store(monkeypatch, tmp_path / "target")
        mine = make_bot()

        status, review = send(client, "check", data)
        assert status == 200, review
        (builtin, _desk) = review["data"]["bots"]
        assert builtin["target"] == "new"
        assert [option["value"] for option in builtin["targets"]] == ["new", "builtin", mine]
        status, review = send(client, "check", data, choices={"bots": {"builtin": mine}})
        assert status == 200 and review["data"]["bots"][1]["target"] == "new"
        both = {"bots": {"bot-1": "builtin", "builtin": "builtin"}}
        status, review = send(client, "check", data, choices=both)
        assert status == 200 and "same bot" in review["data"]["blocked"]
        assert [bot["target"] for bot in review["data"]["bots"]] == ["builtin", "builtin"]
        status, body = send(client, "import", data, choices=both)
        assert status == 400 and "same bot" in body["message"]
        assert [row["id"] for row in bot_rows()] == [mine]

    def test_a_bot_merged_into_the_built_in_bot_leaves_it_as_it_is_unless_ticked(
        self, client: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        desk = seed()
        data = download(client, f"?bot={desk}")
        fresh_store(monkeypatch, tmp_path / "target")

        status, body = send(client, "import", data, choices={"bots": {"bot-0": "builtin"}})

        assert status == 201, body
        assert bot_rows() == []
        state = agent_db.read_memory(USER, memory.BUILTIN_BOT)
        assert state is not None and state.notes == ""
        assert set(facts("\n".join(LIVE_NOTES))) <= set(facts(state.archive))
        assert "instructions of Options desk" in state.archive
        builtin = agent_db.bot_to_dict(agent_db.builtin_bot())
        assert not builtin["description"] and not builtin["instructions"]
        assert agent_db.bot_changes(USER, agent_db.BUILTIN_BOT_KEY) == []

        fresh_store(monkeypatch, tmp_path / "ticked")
        choices = {"bots": {"bot-0": "builtin"}, "take": {"bot-0": True}}
        assert send(client, "import", data, choices=choices)[0] == 201
        builtin = agent_db.bot_to_dict(agent_db.builtin_bot())
        assert builtin["instructions"].startswith("Keep answers short.")
        assert HEX_KEY not in builtin["instructions"]
        assert (builtin["name"], builtin["may_trade"]) == (agent_db.BUILTIN_BOT_NAME, True)
        fields = {change["field"] for change in agent_db.bot_changes(USER, 0) or []}
        assert fields == {"description", "instructions"}

    def test_a_fact_the_trader_told_the_bot_to_forget_never_comes_back(
        self, client: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        seed()
        data = download(client)
        fresh_store(monkeypatch, tmp_path / "target")
        mine = make_bot()
        remember(mine, [], forgotten="weekly expiries")

        assert send(client, "import", data, choices={"bots": {"bot-1": mine}})[0] == 201

        state = agent_db.read_memory(USER, mine)
        assert state is not None and "weekly expiries" not in state.notes
        assert "weekly expiries" not in state.archive

    def test_undo_takes_an_imported_memory_back(
        self, client: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        seed()
        data = download(client)
        fresh_store(monkeypatch, tmp_path / "target")

        assert send(client, "import", data)[0] == 201

        desk = named("Options desk")
        (change,) = agent_db.memory_changes(USER, desk["id"]) or []
        assert change["actor"] == "person" and change["summary"].startswith("Imported from")


BUILTIN_PROFILE = {
    "name": "Desk",
    "description": "Watches NIFTY",
    "instructions": "Only options, and size first.",
    "color": "purple",
    "face_color": "white",
    "shape": "star",
    "toolkits": ["market"],
}


def builtin_settings() -> list[str]:
    rows = agent_db.db_session.query(agent_db.AgSetting.key)
    return sorted(key for (key,) in rows if key.startswith("builtin_bot"))


class TestTheBuiltInBot:
    def test_it_travels_with_its_whole_profile_and_its_switches_only_as_data(
        self, client: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        seed()
        switched: dict[str, Any] = {"connectors": ["alpha"], "skills": ["swing-scan"]}
        switched |= {"paper": True, "automations_on": False}
        assert agent_db.update_bot(None, USER, BUILTIN_PROFILE | switched)[0] is not None

        data = download(client, "?bot=builtin")

        sent = entries(data)["bots/builtin/bot.json"]
        assert sent["builtin"] is True
        assert {field: sent["profile"][field] for field in BUILTIN_PROFILE} == BUILTIN_PROFILE
        assert sent["profile"]["connectors"] == ["alpha"]
        assert sent["switches"] == {
            "may_trade": True,
            "paper": True,
            "automations_on": False,
            "archived": False,
            "skills": ["swing-scan"],
        }
        assert builtin_settings() == []

        fresh_store(monkeypatch, tmp_path / "target")
        status, review = send(client, "check", data)
        assert status == 200, review
        (shown,) = review["data"]["bots"]
        assert (shown["target"], shown["fills"]) == ("new", [])

        assert send(client, "import", data)[0] == 201

        copy = named("Desk")
        assert {field: copy[field] for field in BUILTIN_PROFILE} == BUILTIN_PROFILE
        assert copy["connectors"] == ["alpha_data"]
        assert (copy["skills"], copy["paper"], copy["automations_on"]) == ([], True, True)
        assert copy["may_trade"] is False and copy["model_id"] is None
        here = bots.payload(None, USER) or {}
        assert (here["name"], here["may_trade"]) == (bots.BUILTIN_NAME, True)
        assert not here["instructions"]
        assert builtin_settings() == []

    def test_merged_into_the_built_in_bot_it_brings_only_the_ticked_job_and_instructions(
        self, client: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        assert agent_db.update_bot(None, USER, BUILTIN_PROFILE)[0] is not None
        data = download(client, "?bot=builtin")
        fresh_store(monkeypatch, tmp_path / "target")
        assert agent_db.update_bot(None, USER, {"name": "Mine", "color": "teal"})[0] is not None
        merged = {"bots": {"builtin": "builtin"}}

        status, review = send(client, "check", data, choices=merged)
        assert status == 200, review
        (shown,) = review["data"]["bots"]
        assert (shown["offers"], shown["fills"]) == (["description", "instructions"], [])
        assert send(client, "import", data, choices=merged | {"take": {"builtin": True}})[0] == 201

        here = bots.payload(None, USER) or {}
        assert (here["name"], here["color"], here["shape"]) == ("Mine", "teal", "hexagon")
        assert here["description"] == BUILTIN_PROFILE["description"]
        assert here["instructions"] == BUILTIN_PROFILE["instructions"]
        assert here["toolkits"] is None and here["connectors"] is None
        assert builtin_settings() == []


class TestOneTransaction:
    def test_a_failure_part_way_leaves_nothing_of_the_file(
        self, client: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        from sqlalchemy.exc import OperationalError

        seed()
        data = download(client, "?chats=1")
        fresh_store(monkeypatch, tmp_path / "target")
        empty = counts()

        def disk_full(*_args: Any) -> None:
            raise OperationalError("insert", {}, Exception("disk full"))

        monkeypatch.setattr(importer, "_chats", disk_full)
        status, body = send(client, "import", data)

        assert status == 409 and body["message"] == importer.FAILED
        assert counts() == empty
        assert agent_db.db_session.query(agent_db.AgTransfer).count() == 0

    def test_a_memory_written_meanwhile_stops_the_whole_import(
        self, client: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        seed()
        data = download(client)
        fresh_store(monkeypatch, tmp_path / "target")
        empty = counts()
        monkeypatch.setattr(agent_db, "stage_memory_write", lambda *_a, **_k: None)

        status, body = send(client, "import", data)

        assert status == 409 and body["message"] == importer.CHANGED
        assert counts() == empty
