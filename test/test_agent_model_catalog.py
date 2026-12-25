"""The model menu's catalog: every connected AI with all its models, and a pick that adds a row."""

from __future__ import annotations

import threading
from datetime import datetime
from types import SimpleNamespace

import pytest
import pytz
from flask import Blueprint, Flask
from sqlalchemy import create_engine
from sqlalchemy.orm import scoped_session, sessionmaker
from sqlalchemy.pool import NullPool

import blueprints.agent as agent_routes
from database import agent_db, agent_engines_db
from limiter import limiter
from services.agent import catalog, chatgpt_models, chatgpt_oauth, model_catalog
from services.agent.engines import chat as engine_chat
from services.agent.engines import discovery
from services.agent.engines.models import EngineModels
from services.agent.engines.spec import EngineModel, get_spec

pytestmark = pytest.mark.usefixtures("rollover_half_a_day_away")

SECRET_KEY = "agent-model-catalog-tests"
USER = "model-catalog-tests"
CATALOG = "/agent/api/model-catalog"


def info(provider: str, name: str, *, tools=True, reasoning=False, vision=False):
    qualified = name if name.startswith(f"{provider}/") else f"{provider}/{name}"
    return catalog.ModelInfo(
        id=name,
        provider=provider,
        qualified_id=qualified,
        catalog_key=qualified,
        mode="chat",
        max_input_tokens=None,
        max_output_tokens=None,
        input_price_per_million=None,
        output_price_per_million=None,
        supports_function_calling=tools,
        supports_vision=vision,
        supports_reasoning=reasoning,
    )


LISTED = {
    "openai": [
        info("openai", "gpt-5.4", reasoning=True, vision=True),
        info("openai", "gpt-5.4-mini"),
        info("openai", "gpt-image-talker", tools=False),
    ],
    "anthropic": [info("anthropic", "claude-sonnet-5", reasoning=True)],
    "groq": [info("groq", "groq/llama-4-scout"), info("groq", "groq/qwen-4-32b")],
    "gemini": [info("gemini", "gemini/gemini-3-flash")],
}

OPENCODE_MODELS = EngineModels(
    source="cli",
    options=(
        EngineModel(
            "opencode/opencode-go/deepseek-v4.1-flash", "deepseek-v4.1-flash", "OpenCode Go"
        ),
        EngineModel("opencode/opencode/big-pickle", "Big Pickle", "OpenCode Zen"),
    ),
    default="opencode/opencode/big-pickle",
    answered=True,
)


@pytest.fixture
def store(monkeypatch, tmp_path):
    engine = create_engine(f"sqlite:///{(tmp_path / 'agent.db').as_posix()}", poolclass=NullPool)
    for table in (agent_db.AgProviderModel, agent_db.AgSecret, agent_db.AgEngine):
        table.__table__.create(engine)
    session = scoped_session(sessionmaker(autocommit=False, autoflush=False, bind=engine))
    monkeypatch.setattr(agent_db, "db_session", session)
    yield session
    session.remove()
    engine.dispose()


@pytest.fixture
def connected(monkeypatch, store):
    """LiteLLM's lists, no plan sign-in, and every engine off, until a test connects one."""
    monkeypatch.setattr(catalog, "list_models", lambda provider: list(LISTED.get(provider, [])))
    monkeypatch.setattr(chatgpt_oauth, "is_authorised", lambda: False)
    monkeypatch.setattr(discovery, "never_runs_here", lambda spec: None)
    monkeypatch.setattr(discovery, "current_state", lambda kind: None)
    return store


def store_key(name: str) -> None:
    agent_db.db_session.add(
        agent_db.AgSecret(name=name, ciphertext="sealed", fingerprint="...abcd")
    )
    agent_db.db_session.commit()


def add_row(kind: str, name: str, *, enabled=True, base_url=None, key_scope=None) -> int:
    created, failure = agent_db.create_model(
        {
            "provider_kind": kind,
            "model_name": name,
            "display_name": name,
            "base_url": base_url,
            "enabled": enabled,
        }
    )
    assert created is not None, failure
    if key_scope == "model":
        store_key(agent_db.model_secret_name(created["id"]))
    return int(created["id"])


def stored(row_id: int) -> agent_db.AgProviderModel:
    row = agent_db.get_model(row_id)
    assert row is not None
    return row


def turn_engine_on(monkeypatch, kind: str, models: EngineModels) -> None:
    real = agent_engines_db.engine_switch

    def switch(asked: str):
        if asked == kind:
            return SimpleNamespace(enabled=True, confinement="confined")
        return real(asked)

    monkeypatch.setattr(agent_engines_db, "engine_switch", switch)
    monkeypatch.setattr(
        discovery,
        "current_state",
        lambda asked: SimpleNamespace(models=models, sign_in=None) if asked == kind else None,
    )


def ais() -> dict[str, model_catalog.Ai]:
    return {ai.key: ai for ai in model_catalog.connected_ais()}


def names(ai: model_catalog.Ai) -> list[str]:
    return [model.name for model in ai.models]


class TestApiKeys:
    def test_a_stored_key_brings_every_model_that_can_call_tools(self, connected):
        store_key("provider:openai")

        listed = ais()

        assert list(listed) == ["api:openai"]
        assert names(listed["api:openai"]) == ["gpt-5.4", "gpt-5.4-mini"]
        assert listed["api:openai"].adder is not None
        assert listed["api:openai"].models[0].reasoning

    def test_without_a_key_or_a_row_no_api_provider_is_listed(self, connected):
        assert ais() == {}

    def test_a_row_on_a_model_only_key_lists_its_rows_and_adds_nothing(self, connected):
        row = add_row("anthropic", "claude-sonnet-5", key_scope="model")

        listed = ais()["api:anthropic"]

        assert [(model.name, model.row_id) for model in listed.models] == [("claude-sonnet-5", row)]
        assert listed.adder is None

    def test_a_shared_litellm_key_lists_the_one_provider_it_serves(self, connected):
        store_key("provider:litellm")
        row = add_row("litellm", "groq/llama-4-scout")
        own = add_row("litellm", "gemini/gemini-3-flash", key_scope="model")

        listed = ais()

        assert names(listed["litellm:groq"]) == ["groq/llama-4-scout", "groq/qwen-4-32b"]
        assert listed["litellm:groq"].models[0].row_id == row
        assert listed["litellm:groq"].adder is not None
        assert [model.row_id for model in listed["litellm:gemini"].models] == [own]
        assert listed["litellm:gemini"].adder is None

    @pytest.mark.parametrize("kind", ["openai", "anthropic"])
    def test_a_shared_key_a_row_sends_to_its_own_base_url_brings_no_vendor_models(
        self, connected, kind
    ):
        store_key(agent_db.provider_secret_name(kind))
        vendor = LISTED[kind][0].id
        row = add_row(kind, vendor, base_url="https://gateway.example/v1")

        listed = ais()[f"api:{kind}"]

        assert [(model.name, model.row_id) for model in listed.models] == [(vendor, row)]
        assert listed.adder is None
        assert model_catalog.pick(f"api:{kind}", vendor) == row
        assert len(agent_db.list_models()) == 1

    def test_a_row_with_its_own_key_on_another_base_url_leaves_the_shared_key_the_vendors(
        self, connected
    ):
        store_key("provider:openai")
        add_row("openai", "gpt-5.4", base_url="https://gateway.example/v1", key_scope="model")

        listed = ais()["api:openai"]

        assert listed.adder is not None
        assert "gpt-5.4-mini" in names(listed)

    def test_a_litellm_key_two_providers_share_adds_for_neither(self, connected):
        store_key("provider:litellm")
        add_row("litellm", "groq/llama-4-scout")
        add_row("litellm", "gemini/gemini-3-flash")

        listed = ais()

        assert listed["litellm:groq"].adder is None
        assert listed["litellm:gemini"].adder is None
        assert names(listed["litellm:groq"]) == ["groq/llama-4-scout"]


class TestRows:
    def test_every_enabled_row_is_listed_and_a_switched_off_one_is_not(self, connected):
        store_key("provider:openai")
        kept = add_row("openai", "gpt-5.4")
        add_row("openai", "gpt-5.4-mini", enabled=False)
        own = add_row("openai", "ft:gpt-5.4:desk")
        local = add_row("ollama", "qwen3:8b", base_url="http://localhost:11434")

        listed = ais()

        assert [(model.name, model.row_id) for model in listed["api:openai"].models] == [
            ("gpt-5.4", kept),
            ("ft:gpt-5.4:desk", own),
        ]
        assert [model.row_id for model in listed["local:ollama"].models] == [local]
        assert [ai.section for ai in listed.values()] == ["api", "local"]

    def test_a_plan_row_stays_listed_after_a_sign_out(self, connected):
        row = add_row("litellm", "chatgpt/gpt-5.4")

        listed = ais()

        assert listed["plan"].title == "ChatGPT plan"
        assert [model.row_id for model in listed["plan"].models] == [row]
        assert listed["plan"].adder is None


class TestPlanAndEngines:
    def test_a_signed_in_plan_lists_its_models(self, connected, monkeypatch):
        monkeypatch.setattr(chatgpt_oauth, "is_authorised", lambda: True)
        rows = [
            {**info("chatgpt", "gpt-5.4", reasoning=True).as_dict(), "display_name": "GPT-5.4"},
            {**info("chatgpt", "gpt-5.3-instant").as_dict(), "display_name": "GPT-5.3 Instant"},
        ]
        monkeypatch.setattr(chatgpt_models, "catalog_rows", lambda: (None, rows))

        plan = ais()["plan"]

        assert [(model.name, model.label) for model in plan.models] == [
            ("chatgpt/gpt-5.4", "GPT-5.4"),
            ("chatgpt/gpt-5.3-instant", "GPT-5.3 Instant"),
        ]
        assert plan.section == "cloud" and plan.adder is not None

    def test_an_engine_on_for_chats_lists_its_models_with_their_sign_in(
        self, connected, monkeypatch
    ):
        turn_engine_on(monkeypatch, "opencode", OPENCODE_MODELS)

        opencode = ais()["engine:opencode"]

        assert [(model.name, model.label) for model in opencode.models] == [
            ("opencode/default", "Its default model"),
            (
                "opencode/opencode/opencode-go/deepseek-v4.1-flash",
                "OpenCode Go: deepseek-v4.1-flash",
            ),
            ("opencode/opencode/opencode/big-pickle", "OpenCode Zen: Big Pickle"),
        ]
        assert opencode.default == "opencode/default"
        assert not opencode.models[0].reasoning

    @pytest.mark.parametrize("kind", sorted(engine_chat.CHAT_ENGINES))
    def test_every_chat_engine_lists_the_models_it_listed_the_same_way(
        self, connected, monkeypatch, kind
    ):
        listed = EngineModels(
            source="cli",
            options=(EngineModel("model-a", "Model A"), EngineModel("model-b", "Model B", "Plan")),
            default="model-b",
            answered=True,
        )
        turn_engine_on(monkeypatch, kind, listed)

        ai = ais()[f"engine:{kind}"]

        assert ai.title == get_spec(kind).title and ai.adder is not None
        assert [(model.name, model.label, model.source_id) for model in ai.models] == [
            (f"{kind}/default", "Its default model", None),
            (f"{kind}/model-a", "Model A", "model-a"),
            (f"{kind}/model-b", "Plan: Model B", "model-b"),
        ]
        assert ai.default == f"{kind}/default"
        thinks = kind in engine_chat.TAKES_EFFORT
        assert [model.reasoning for model in ai.models] == [thinks, thinks, thinks]

    @pytest.mark.parametrize("listed", [None, EngineModels(source="cli", answered=True)])
    def test_an_engine_that_lists_no_models_offers_its_default_model(
        self, connected, monkeypatch, listed
    ):
        turn_engine_on(monkeypatch, "antigravity", listed)

        ai = ais()["engine:antigravity"]

        assert [(model.name, model.label) for model in ai.models] == [
            ("antigravity/default", "Its default model")
        ]
        assert ai.default == "antigravity/default" and ai.adder is not None

    def test_engine_rows_added_on_the_engines_page_stay_the_traders_with_their_ids(
        self, connected, monkeypatch
    ):
        turn_engine_on(monkeypatch, "opencode", OPENCODE_MODELS)
        listed_row = add_row("engine", "opencode/opencode/opencode/big-pickle")
        default_row = add_row("engine", "opencode/default")

        opencode = ais()["engine:opencode"]

        assert [(model.name, model.row_id) for model in opencode.models] == [
            ("opencode/default", default_row),
            ("opencode/opencode/opencode-go/deepseek-v4.1-flash", None),
            ("opencode/opencode/opencode/big-pickle", listed_row),
        ]
        assert model_catalog.pick("engine:opencode", "opencode/default") == default_row
        assert len(agent_db.list_models()) == 2

    def test_an_engine_that_is_off_or_untested_lists_only_its_rows(self, connected, monkeypatch):
        monkeypatch.setattr(
            discovery, "current_state", lambda kind: SimpleNamespace(models=OPENCODE_MODELS)
        )
        row = add_row("engine", "opencode/opencode/big-pickle")

        opencode = ais()["engine:opencode"]

        assert [model.row_id for model in opencode.models] == [row]
        assert opencode.adder is None

    def test_an_engine_that_answers_no_chats_is_not_listed(self, connected, monkeypatch):
        turn_engine_on(monkeypatch, "grok_build", OPENCODE_MODELS)

        assert "engine:grok_build" not in ais()

    def test_one_kind_failing_leaves_the_others_listed(self, connected, monkeypatch):
        store_key("provider:openai")
        monkeypatch.setattr(chatgpt_oauth, "is_authorised", lambda: True)

        def broken():
            raise RuntimeError("plan list down")

        monkeypatch.setattr(chatgpt_models, "catalog_rows", broken)

        assert list(ais()) == ["api:openai"]


class TestPick:
    def test_a_model_with_a_row_picks_that_row_and_adds_none(self, connected):
        store_key("provider:openai")
        row = add_row("openai", "gpt-5.4")

        assert model_catalog.pick("api:openai", "gpt-5.4") == row
        assert len(agent_db.list_models()) == 1

    def test_a_model_without_a_row_adds_one_with_what_the_catalog_knows(self, connected):
        store_key("provider:openai")
        existing = add_row("openai", "gpt-5.4-mini")

        picked = model_catalog.pick("api:openai", "gpt-5.4")

        added = stored(picked)
        assert added.provider_kind == "openai"
        assert added.model_name == "gpt-5.4"
        assert added.display_name == "gpt-5.4"
        assert added.enabled and added.supports_reasoning and added.supports_vision
        assert not added.is_default
        assert stored(existing).model_name == "gpt-5.4-mini"

    def test_a_shared_litellm_key_adds_the_qualified_name(self, connected):
        store_key("provider:litellm")
        add_row("litellm", "groq/llama-4-scout")

        added = stored(model_catalog.pick("litellm:groq", "groq/qwen-4-32b"))

        assert added.provider_kind == "litellm"
        assert added.model_name == "groq/qwen-4-32b"

    @pytest.mark.parametrize(
        ("ai", "model", "words"),
        [
            ("api:openai", "gpt-image-talker", "does not list"),
            ("api:openai", "made-up-model", "does not list"),
            ("api:anthropic", "claude-sonnet-5", "not connected"),
        ],
    )
    def test_a_model_the_ai_does_not_list_or_an_ai_not_connected_adds_nothing(
        self, connected, ai, model, words
    ):
        store_key("provider:openai")

        with pytest.raises(model_catalog.CatalogRefusal) as refused:
            model_catalog.pick(ai, model)

        assert words in refused.value.sentence
        assert agent_db.list_models() == []

    def test_an_ai_known_only_from_its_rows_adds_no_other_model(self, connected):
        store_key("provider:litellm")
        add_row("litellm", "groq/llama-4-scout")
        add_row("litellm", "gemini/gemini-3-flash")

        with pytest.raises(model_catalog.CatalogRefusal) as refused:
            model_catalog.pick("litellm:groq", "groq/qwen-4-32b")

        assert "does not list" in refused.value.sentence
        assert len(agent_db.list_models()) == 2

    def test_an_engine_pick_adds_its_row_the_way_agent_settings_does(self, connected, monkeypatch):
        turn_engine_on(monkeypatch, "opencode", OPENCODE_MODELS)
        added: list[tuple[str, str | None]] = []

        def add_engine_model(kind, model):
            added.append((kind, model))
            row = add_row("engine", engine_chat.EngineModelName(kind, model).model_name)
            return {"id": row}, "added"

        monkeypatch.setattr(engine_chat, "add_engine_model", add_engine_model)

        picked = model_catalog.pick(
            "engine:opencode", "opencode/opencode/opencode-go/deepseek-v4.1-flash"
        )

        assert added == [("opencode", "opencode/opencode-go/deepseek-v4.1-flash")]
        assert stored(picked).model_name == "opencode/opencode/opencode-go/deepseek-v4.1-flash"

    def test_an_engine_pick_of_its_default_model_adds_its_default_row(self, connected, monkeypatch):
        turn_engine_on(monkeypatch, "opencode", OPENCODE_MODELS)
        added: list[tuple[str, str | None]] = []

        def add_engine_model(kind, model):
            added.append((kind, model))
            row = add_row("engine", engine_chat.EngineModelName(kind, model).model_name)
            return {"id": row}, "added"

        monkeypatch.setattr(engine_chat, "add_engine_model", add_engine_model)

        picked = model_catalog.pick("engine:opencode", "opencode/default")

        assert added == [("opencode", None)]
        assert stored(picked).model_name == "opencode/default"

    def test_two_picks_of_one_model_at_once_add_one_row_and_both_get_it(
        self, connected, monkeypatch
    ):
        store_key("provider:openai")
        both_checked = threading.Barrier(2, timeout=1)
        real = agent_db._duplicate_model_exists

        def checked_together(*args, **kwargs):
            found = real(*args, **kwargs)
            try:
                both_checked.wait()
            except threading.BrokenBarrierError:
                pass
            return found

        monkeypatch.setattr(agent_db, "_duplicate_model_exists", checked_together)
        picked: list[int] = []
        refused: list[str] = []

        def pick():
            try:
                picked.append(model_catalog.pick("api:openai", "gpt-5.4"))
            except model_catalog.CatalogRefusal as exc:
                refused.append(exc.sentence)
            finally:
                agent_db.db_session.remove()

        threads = [threading.Thread(target=pick) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(15)

        assert refused == []
        assert len(picked) == 2 and picked[0] == picked[1]
        assert [row["id"] for row in agent_db.list_models()] == [picked[0]]

    def test_a_pick_lists_only_the_ai_it_names(self, connected, monkeypatch):
        store_key("provider:openai")
        asked: list[str] = []

        def listing(name: str):
            def ais(_self, _rows) -> list[model_catalog.Ai]:
                asked.append(name)
                return []

            return ais

        for kind in (model_catalog.EngineModels, model_catalog.PlanModels):
            monkeypatch.setattr(kind, "ais", listing(kind.__name__))

        assert stored(model_catalog.pick("api:openai", "gpt-5.4")).model_name == "gpt-5.4"
        assert asked == []

    def test_an_engine_refusal_reaches_the_trader_as_its_sentence(self, connected, monkeypatch):
        turn_engine_on(monkeypatch, "opencode", OPENCODE_MODELS)

        def refuse(kind, model):
            raise engine_chat.EngineRefusal("Run the safety test for OpenCode first.")

        monkeypatch.setattr(engine_chat, "add_engine_model", refuse)

        with pytest.raises(model_catalog.CatalogRefusal) as refused:
            model_catalog.pick("engine:opencode", "opencode/opencode/opencode/big-pickle")
        assert refused.value.sentence == "Run the safety test for OpenCode first."


def _app() -> Flask:
    app = Flask(__name__)
    app.config.update(TESTING=True, SECRET_KEY=SECRET_KEY, PROPAGATE_EXCEPTIONS=True)
    app.register_blueprint(agent_routes.agent_bp)
    auth_stub = Blueprint("auth", __name__)
    auth_stub.add_url_rule("/login", "login", lambda: "login")
    app.register_blueprint(auth_stub)
    return app


@pytest.fixture
def client(monkeypatch, connected):
    monkeypatch.setattr(limiter, "enabled", False)
    test_client = _app().test_client()
    with test_client.session_transaction() as cookie:
        cookie["logged_in"] = True
        cookie["user"] = USER
        cookie["login_time"] = datetime.now(pytz.timezone("Asia/Kolkata")).isoformat()
    return test_client


class TestRoutes:
    def test_the_catalog_lists_each_ai_with_its_models_and_rows(self, client):
        store_key("provider:openai")
        row = add_row("openai", "gpt-5.4")

        response = client.get(CATALOG)

        assert response.status_code == 200
        (openai,) = response.get_json()["data"]
        assert openai == {
            "key": "api:openai",
            "title": "OpenAI",
            "section": "api",
            "addable": True,
            "default": None,
            "models": [
                {"name": "gpt-5.4", "label": "gpt-5.4", "reasoning": True, "row_id": row},
                {
                    "name": "gpt-5.4-mini",
                    "label": "gpt-5.4-mini",
                    "reasoning": False,
                    "row_id": None,
                },
            ],
            "typed": None,
        }

    def test_a_pick_answers_with_the_row_as_the_model_list_shows_it(self, client):
        store_key("provider:openai")

        response = client.post(
            f"{CATALOG}/pick", json={"ai": "api:openai", "model": "gpt-5.4-mini"}
        )

        assert response.status_code == 200
        row = response.get_json()["data"]
        assert row["model_name"] == "gpt-5.4-mini" and row["enabled"]
        again = client.post(f"{CATALOG}/pick", json={"ai": "api:openai", "model": "gpt-5.4-mini"})
        assert again.get_json()["data"]["id"] == row["id"]

    @pytest.mark.parametrize(
        "body",
        [
            {},
            {"ai": "api:openai"},
            {"ai": "api:openai", "model": 3},
            {"ai": "x", "model": "y", "z": 1},
        ],
    )
    def test_a_pick_that_names_no_ai_and_model_is_refused(self, client, body):
        response = client.post(f"{CATALOG}/pick", json=body)

        assert response.status_code == 400
        assert agent_db.list_models() == []

    def test_a_refused_pick_says_why(self, client):
        response = client.post(f"{CATALOG}/pick", json={"ai": "api:openai", "model": "gpt-5.4"})

        assert response.status_code == 400
        assert "not connected" in response.get_json()["message"]

    def test_the_catalog_needs_a_session(self, connected, monkeypatch):
        monkeypatch.setattr(limiter, "enabled", False)

        response = _app().test_client().get(CATALOG)

        assert response.status_code in (302, 401)


class TestListingOrder:
    def test_lists_the_vendors_latest_aliases_then_newest_general_models_then_snapshots(
        self, monkeypatch, connected
    ):
        listed = [
            "gpt-4o-2024-11-20",
            "gpt-audio-mini",
            "gpt-5",
            "ft:davinci-002",
            "gpt-5-2",
            "gpt-4.1",
            "gpt-sol-latest",
            "gpt-5-1",
            "gpt-4o-search-preview",
        ]
        monkeypatch.setitem(LISTED, "openai", [info("openai", name) for name in listed])
        store_key(agent_db.provider_secret_name("openai"))

        (ai,) = model_catalog.connected_ais()

        assert [model.name for model in ai.models] == [
            "gpt-sol-latest",
            "gpt-5-2",
            "gpt-5-1",
            "gpt-5",
            "gpt-4.1",
            "ft:davinci-002",
            "gpt-4o-2024-11-20",
            "gpt-4o-search-preview",
            "gpt-audio-mini",
        ]

    def test_lists_a_model_the_catalogue_repeats_once(self, monkeypatch, connected):
        repeated = [info("anthropic", "claude-opus-latest")] * 2
        monkeypatch.setitem(LISTED, "anthropic", repeated)
        store_key(agent_db.provider_secret_name("anthropic"))

        (ai,) = model_catalog.connected_ais()

        assert [model.name for model in ai.models] == ["claude-opus-latest"]
