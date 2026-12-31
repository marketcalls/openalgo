"""A ChatGPT plan, wired into the agent: requests, models, the transfer and billing.

``services/agent/chatgpt_oauth.py`` is tested on its own in
``test_agent_chatgpt_oauth.py``. This file tests what plugs into it:

* a plan row runs as LiteLLM ``openai/responses/<slug>`` with the access token
  as its bearer, read again for every request, and every request is held to
  the plan preview's rules (``chatgpt_plan.enforce``);
* the model list comes from ``/v1/models`` when it answers, and from
  OpenAlgo's own list when it does not;
* a sign-in made with the tool on another computer is uploaded with a
  single-use import code and then renewed with this server's own host id;
* a usage frame never prices a plan turn.

Nothing here talks to OpenAI. The plan's endpoints are a
``chatgpt_siwc_fakes.SyntheticIssuer`` on 127.0.0.1, and a request test fails
if anything tries to connect anywhere else.
"""

from __future__ import annotations

import importlib.util
import json
import logging
import os
import re
import socket
import subprocess
import sys
import textwrap
import time
from datetime import datetime
from importlib.util import find_spec
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qsl, urlsplit

import pytest
import pytz
from chatgpt_siwc_fakes import (
    ALL_SCOPES,
    DIRECT,
    ISSUED_CLIENT_ID,
    MemoryStore,
    SyntheticIssuer,
    text_reply,
    tool_call_reply,
)
from flask import Blueprint, Flask

import blueprints.agent as agent_routes
from limiter import limiter
from services.agent import (
    builder,
    catalog,
    chatgpt_models,
    chatgpt_oauth,
    chatgpt_plan,
    chatgpt_transfer,
)
from services.agent.error_messages import trader_message
from services.agent.frames import Error, ErrorKind, Usage
from services.agent.providers import litellm_model_id, validate_provider_config
from services.agent.stream import EventTranslator, _kind_for_name

pytestmark = pytest.mark.usefixtures("rollover_half_a_day_away")

PROJECT_ROOT = Path(__file__).resolve().parents[1]
USER = "chatgpt-wiring-tests"
SYSTEM_PROMPT = "You are OpenAlgo's trading assistant."

#: Shares its bare name with nothing on `openai`.
SUBSCRIPTION_ONLY = "gpt-5.3-instant"

#: Shares its bare name with an `openai` model; only the prefix separates them.
SHARED_NAME = "gpt-5.4"


# ---------------------------------------------------------------------------
# Helpers and fixtures
# ---------------------------------------------------------------------------


class Event:
    """Anything with an `event` attribute is an agno event as far as we care."""

    def __init__(self, **fields: object) -> None:
        self.__dict__.update(fields)


def usage_frames(
    resolved_model: str | None,
    reported_model: str | None,
    reported_cost: float | None,
) -> list[Usage]:
    """Run one synthetic turn and return every usage frame it produced."""
    translator = EventTranslator(1, model=resolved_model)
    produced = list(
        translator.translate(
            Event(
                event="ModelRequestCompleted",
                model=reported_model,
                input_tokens=1000,
                output_tokens=500,
                total_tokens=1500,
                cache_read_tokens=0,
                reasoning_tokens=0,
                time_to_first_token=0.4,
            )
        )
    )
    produced += translator.translate(
        Event(
            event="RunCompleted",
            metrics=Event(
                input_tokens=1200,
                output_tokens=600,
                total_tokens=1800,
                cache_read_tokens=0,
                reasoning_tokens=0,
                time_to_first_token=0.4,
                cost=reported_cost,
            ),
        )
    )
    return [frame for frame in produced if isinstance(frame, Usage)]


def model_row(
    model_name: str, kind: str = "litellm", base_url: str | None = None
) -> SimpleNamespace:
    """An `ag_provider_model` row, with only the fields the routes and builder read."""
    return SimpleNamespace(
        id=7,
        provider_kind=kind,
        model_name=model_name,
        display_name=f"Test {model_name}",
        base_url=base_url,
        enabled=True,
        is_default=False,
        supports_reasoning=False,
        default_reasoning_effort="off",
        supports_vision=False,
        tools_unreliable=False,
    )


def query(url: str) -> dict[str, str]:
    return dict(parse_qsl(urlsplit(url).query, keep_blank_values=True))


@pytest.fixture(autouse=True)
def store(monkeypatch):
    """Never read the machine's real ChatGPT sign-in, or keep a code between tests."""
    memory = MemoryStore()
    monkeypatch.setattr(chatgpt_oauth, "_store", memory)
    chatgpt_oauth._reset_for_tests()
    chatgpt_transfer._reset_for_tests()
    chatgpt_models._live.clear()
    chatgpt_models._unavailable.clear()
    yield memory
    chatgpt_oauth._reset_for_tests()
    chatgpt_transfer._reset_for_tests()
    chatgpt_models._live.clear()
    chatgpt_models._unavailable.clear()


@pytest.fixture
def issuer(store):
    server = SyntheticIssuer()
    chatgpt_oauth.use_test_issuer(server.origin)
    yield server
    chatgpt_oauth.use_test_issuer(None)
    server.close()


def seed(store: MemoryStore, record: dict) -> dict:
    store.put(record)
    store.settings[chatgpt_oauth.SETTING_HOST_ID] = record["host_id"]
    chatgpt_oauth._reset_for_tests()
    return record


@pytest.fixture
def signed_in(issuer, store) -> dict:
    return seed(store, issuer.stored_record())


@pytest.fixture
def loopback_only(monkeypatch):
    """Refuse every connection that does not stay on this machine."""
    real_connect = socket.socket.connect
    refused: list[str] = []

    def connect(sock, address):
        host = address[0] if isinstance(address, tuple) else str(address)
        if sock.family in (socket.AF_INET, socket.AF_INET6) and host not in ("127.0.0.1", "::1"):
            refused.append(host)
            raise OSError(f"a test connection to {host} was refused")
        return real_connect(sock, address)

    monkeypatch.setattr(socket.socket, "connect", connect)
    yield refused
    assert refused == []


@pytest.fixture
def keyless_row(monkeypatch):
    """Resolve one model row with no API key stored for it."""

    def install(row: SimpleNamespace) -> None:
        monkeypatch.setattr(builder.agent_db, "get_model", lambda model_id: row)
        monkeypatch.setattr(builder.agent_db, "resolve_api_key", lambda row_id, kind: (None, None))

    return install


def plan_model(keyless_row, name: str = SHARED_NAME, effort: str | None = None):
    keyless_row(model_row(f"chatgpt/{name}"))
    resolved = builder.resolve_model(7)
    return builder.build_model(resolved, reasoning_effort=effort)


def run_turn(model, prompt: str = "Quote SBIN", tools=(), **run) -> list:
    from agno.agent import Agent

    agent = Agent(model=model, tools=list(tools), instructions=SYSTEM_PROMPT, telemetry=False)
    return list(agent.run(prompt, stream=True, **run))


def responses_seen(issuer: SyntheticIssuer) -> list[dict]:
    return issuer.inference_requests("/v1/responses")


def answer(events: list) -> str:
    return "".join(
        event.content
        for event in events
        if getattr(event, "event", "") == "RunContent" and isinstance(event.content, str)
    )


def run_error(events: list):
    errors = [event for event in events if getattr(event, "event", "") == "RunError"]
    assert errors, [getattr(event, "event", "") for event in events]
    return errors[-1]


# ---------------------------------------------------------------------------
# The provider takes no key
# ---------------------------------------------------------------------------


class TestTheProviderAsksForNoKey:
    def test_the_catalogue_reports_the_provider_keyless(self):
        info = {provider.id: provider for provider in catalog.list_providers()}
        assert "chatgpt" in info
        assert info["chatgpt"].needs_key is False
        assert info["chatgpt"].needs_base_url is False
        assert info["chatgpt"].provider_kind == "litellm"

    @pytest.mark.parametrize("name", [SHARED_NAME, SUBSCRIPTION_ONLY])
    def test_a_plan_row_saves_without_a_key(self, name):
        assert validate_provider_config("litellm", f"chatgpt/{name}", None, has_key=False) is None

    @pytest.mark.parametrize(
        ("kind", "name"),
        [("litellm", f"openai/{SHARED_NAME}"), ("litellm", SHARED_NAME), ("openai", SHARED_NAME)],
    )
    def test_every_other_row_still_needs_one(self, kind, name):
        error = validate_provider_config(kind, name, None, has_key=False)
        assert error is not None
        assert "API key" in error

    def test_the_row_keeps_its_prefix(self):
        assert litellm_model_id("litellm", f"chatgpt/{SHARED_NAME}") == f"chatgpt/{SHARED_NAME}"

    def test_the_carve_out_fails_closed_when_the_module_cannot_be_imported(self, monkeypatch):
        import services.agent.providers as providers_module

        monkeypatch.setitem(sys.modules, "services.agent.chatgpt_oauth", None)

        assert providers_module._is_subscription(f"chatgpt/{SHARED_NAME}") is False
        error = validate_provider_config("litellm", f"chatgpt/{SHARED_NAME}", None, has_key=False)
        assert error is not None


# ---------------------------------------------------------------------------
# The run gate and the model
# ---------------------------------------------------------------------------


class TestTheRunGate:
    def test_a_plan_row_with_no_sign_in_is_a_clean_typed_error(self, keyless_row):
        keyless_row(model_row(f"chatgpt/{SHARED_NAME}"))

        with pytest.raises(builder.MissingCredential) as caught:
            builder.resolve_model(7)

        assert caught.value.message == chatgpt_oauth.SIGN_IN_SENTENCE
        assert caught.value.status == 409

    def test_a_metered_model_is_never_asked_about_a_plan(self, monkeypatch, keyless_row):
        calls: list[int] = []
        monkeypatch.setattr(
            builder.chatgpt_oauth, "ensure_ready", lambda: calls.append(1) or (True, None)
        )
        keyless_row(model_row("llama3", kind="ollama", base_url="http://127.0.0.1:11434"))

        builder.resolve_model(7)

        assert calls == []

    def test_resolving_and_building_do_no_network_work(self, monkeypatch, keyless_row, signed_in):
        def forbidden(*args: object, **kwargs: object):
            raise AssertionError("resolving a plan row reached the network")

        monkeypatch.setattr(chatgpt_oauth, "_new_client", forbidden)
        monkeypatch.setattr(chatgpt_oauth, "access_token", forbidden)

        model = plan_model(keyless_row)

        assert model.id == f"openai/responses/{SHARED_NAME}"

    def test_a_plan_row_builds_the_plan_model_on_openais_api(self, keyless_row, signed_in, issuer):
        model = plan_model(keyless_row)

        assert type(model).__name__ == "ChatGptPlanModel"
        assert model.id == f"openai/responses/{SHARED_NAME}"
        assert model.api_base == f"{issuer.origin}/v1"
        assert model.temperature is None
        assert model.top_p is None
        assert model.name == f"Test chatgpt/{SHARED_NAME}"

    def test_the_real_endpoint_is_openais_api(self):
        assert chatgpt_oauth.inference_base() == "https://api.openai.com/v1"

    def test_the_model_never_shows_its_token(self, keyless_row, signed_in):
        model = plan_model(keyless_row)
        token = signed_in["tokens"]["access"]

        params = model.get_request_params()

        assert params["api_key"] == token
        assert token not in repr(params)
        assert token not in repr(model.api_key)
        assert params["client"] is chatgpt_plan.http_handler()

    def test_a_copy_of_the_model_still_reads_the_current_token(self, keyless_row, signed_in, store):
        import copy

        copied = copy.deepcopy(plan_model(keyless_row))
        record = store.record()
        record["tokens"]["access"] = "at_replaced_token_value"
        store.put(record)
        chatgpt_oauth._reset_for_tests()

        assert copied.api_key == "at_replaced_token_value"


# ---------------------------------------------------------------------------
# The request a plan turn sends
# ---------------------------------------------------------------------------


class TestThePlanRequest:
    def test_a_turn_sends_exactly_what_the_preview_accepts(
        self, keyless_row, signed_in, issuer, loopback_only
    ):
        issuer.knobs.replies = [tool_call_reply("get_quote", {"symbol": "SBIN"}), text_reply("100")]

        def get_quote(symbol: str) -> str:
            """Quote a symbol."""
            return "100"

        events = run_turn(plan_model(keyless_row, effort="low"), tools=[get_quote])

        assert answer(events) == "100"
        requests = responses_seen(issuer)
        assert len(requests) == 2
        for seen in requests:
            body = seen["body"]
            assert seen["method"] == "POST"
            assert seen["authorization"] == f"Bearer {signed_in['tokens']['access']}"
            assert body["model"] == SHARED_NAME
            assert body["store"] is False
            assert body["stream"] is True
            assert SYSTEM_PROMPT in body["instructions"]
            assert all(item.get("role") != "system" for item in body["input"])
            assert "previous_response_id" not in body
            assert not set(body) & chatgpt_plan.UNSUPPORTED_FIELDS
            assert [tool["type"] for tool in body["tools"]] == ["function"]
            assert body["tools"][0]["name"] == "get_quote"
            assert "function" not in body["tools"][0]
        follow_up = requests[1]["body"]["input"]
        assert [item.get("type") for item in follow_up][-2:] == [
            "function_call",
            "function_call_output",
        ]

    def test_a_turn_that_outlives_its_token_carries_a_renewed_one(
        self, keyless_row, signed_in, issuer, store, loopback_only
    ):
        issuer.knobs.replies = [tool_call_reply("get_quote", {"symbol": "SBIN"}), text_reply("100")]

        def get_quote(symbol: str) -> str:
            """Quote a symbol; the access token runs out while it does."""
            record = store.record()
            record["tokens"]["expires_at"] = time.time() + 5
            store.put(record)
            chatgpt_oauth._reset_for_tests()
            return "100"

        events = run_turn(plan_model(keyless_row), tools=[get_quote])

        assert answer(events) == "100"
        first, second = responses_seen(issuer)
        renewed = store.record()["tokens"]["access"]
        assert first["authorization"] == f"Bearer {signed_in['tokens']['access']}"
        assert second["authorization"] == f"Bearer {renewed}"
        assert renewed != signed_in["tokens"]["access"]
        assert issuer.refresh_presented == [signed_in["tokens"]["refresh"]]

    def test_an_audio_attachment_is_refused_with_a_sentence(
        self, keyless_row, signed_in, issuer, loopback_only
    ):
        from agno.media import Audio

        events = run_turn(
            plan_model(keyless_row), audio=[Audio(content=b"RIFF0000WAVEfmt ", format="wav")]
        )

        error = run_error(events)
        assert error.content == chatgpt_plan.AUDIO_SENTENCE
        assert responses_seen(issuer) == []

    def test_a_turn_without_a_sign_in_says_so_and_sends_nothing(
        self, keyless_row, signed_in, issuer, store, loopback_only
    ):
        model = plan_model(keyless_row)
        store.put(None)
        chatgpt_oauth._reset_for_tests()

        error = run_error(run_turn(model))

        assert error.content == chatgpt_oauth.SIGN_IN_SENTENCE
        assert responses_seen(issuer) == []

    def test_only_streamed_turns_are_sent(self, keyless_row, signed_in):
        model = plan_model(keyless_row)

        for call in (model.invoke, model.ainvoke, model.ainvoke_stream):
            with pytest.raises(chatgpt_plan.ChatGptPlanRequestError):
                call([], None)

    def test_the_handler_sends_the_bearer_nowhere_but_the_responses_endpoint(
        self, signed_in, issuer
    ):
        handler = chatgpt_plan.http_handler()
        body = {"model": SHARED_NAME, "input": []}

        for url in (
            "https://example.com/v1/responses",
            f"{issuer.origin}/v1/models",
            f"{issuer.origin}/v1/responses/extra",
        ):
            with pytest.raises(chatgpt_plan.ChatGptPlanRequestError):
                handler.post(url, json=body, stream=True)
        with pytest.raises(chatgpt_plan.ChatGptPlanRequestError):
            handler.post(f"{issuer.origin}/v1/responses", json=body, stream=False)
        assert responses_seen(issuer) == []

    def test_the_model_test_route_uses_the_plan_request(
        self, client, monkeypatch, signed_in, issuer, loopback_only
    ):
        recorded = route_test_row(monkeypatch)

        body = client.post("/agent/api/models/7/test").get_json()

        assert body["ok"] is True, body
        assert recorded == [(True, None)]
        (seen,) = responses_seen(issuer)
        assert seen["authorization"] == f"Bearer {signed_in['tokens']['access']}"
        assert seen["body"]["store"] is False
        assert seen["body"]["stream"] is True
        assert "max_output_tokens" not in seen["body"]

    def test_the_model_test_route_without_a_sign_in_says_so(
        self, client, monkeypatch, issuer, loopback_only
    ):
        recorded = route_test_row(monkeypatch)

        body = client.post("/agent/api/models/7/test").get_json()

        assert body["ok"] is False
        assert body["message"] == chatgpt_oauth.SIGN_IN_SENTENCE
        assert recorded == [(False, chatgpt_oauth.SIGN_IN_SENTENCE)]
        assert responses_seen(issuer) == []


def route_test_row(monkeypatch) -> list[tuple[bool, str | None]]:
    row = model_row(f"chatgpt/{SHARED_NAME}")
    recorded: list[tuple[bool, str | None]] = []
    monkeypatch.setattr(agent_routes.agent_db, "get_model", lambda model_id: row)
    monkeypatch.setattr(
        agent_routes.agent_db, "resolve_api_key", lambda model_id, kind: (None, None)
    )
    monkeypatch.setattr(
        agent_routes.agent_db,
        "record_model_test",
        lambda model_id, ok, message: recorded.append((ok, message)),
    )
    monkeypatch.setattr(agent_routes.agent_db, "provider_model_to_dict", lambda row: {"id": 7})
    monkeypatch.setattr(agent_routes, "_with_resolved_capabilities", lambda data: data)
    return recorded


class TestEnforce:
    """The rules on their own, for bodies LiteLLM does not send today."""

    def test_leading_system_items_become_instructions(self):
        body = chatgpt_plan.enforce(
            {
                "model": SHARED_NAME,
                "instructions": "First.",
                "input": [
                    {"type": "message", "role": "system", "content": "Second."},
                    {"role": "system", "content": [{"type": "input_text", "text": "Third."}]},
                    {"type": "message", "role": "user", "content": "Hello"},
                    {"type": "message", "role": "system", "content": "Later."},
                ],
            }
        )

        assert body["instructions"] == "First.\n\nSecond.\n\nThird."
        assert body["input"] == [
            {"type": "message", "role": "user", "content": "Hello"},
            {"type": "message", "role": "developer", "content": "Later."},
        ]

    def test_unsupported_fields_are_dropped_and_store_and_stream_are_set(self):
        sent = dict.fromkeys(chatgpt_plan.UNSUPPORTED_FIELDS, 1)
        sent.update(
            model=SHARED_NAME, input=[], store=True, stream=False, reasoning={"effort": "low"}
        )

        body = chatgpt_plan.enforce(sent)

        assert body == {
            "model": SHARED_NAME,
            "input": [],
            "store": False,
            "stream": True,
            "reasoning": {"effort": "low"},
        }
        assert {"previous_response_id", "service_tier", "max_output_tokens", "temperature"} <= (
            chatgpt_plan.UNSUPPORTED_FIELDS
        )

    def test_tools_are_functions(self):
        body = chatgpt_plan.enforce(
            {
                "input": "Hello",
                "tools": [
                    {"type": "function", "function": {"name": "quote", "parameters": {}}},
                    {"type": "web_search_preview"},
                    {"type": "image_generation"},
                    {"type": "custom", "name": "grammar_tool"},
                ],
                "tool_choice": "auto",
            }
        )

        assert body["input"] == [{"type": "message", "role": "user", "content": "Hello"}]
        assert body["tools"] == [
            {"type": "function", "name": "quote", "parameters": {}},
            {"type": "custom", "name": "grammar_tool"},
        ]

    def test_no_supported_tool_leaves_no_tool_choice(self):
        body = chatgpt_plan.enforce(
            {"input": [], "tools": [{"type": "file_search"}], "tool_choice": "auto"}
        )

        assert "tools" not in body
        assert "tool_choice" not in body

    @pytest.mark.parametrize(
        "item",
        [
            {"role": "user", "content": [{"type": "input_audio", "input_audio": {"data": "AAAA"}}]},
            {"type": "input_audio", "input_audio": {"data": "AAAA"}},
        ],
    )
    def test_audio_is_refused(self, item):
        with pytest.raises(chatgpt_plan.ChatGptPlanRequestError) as caught:
            chatgpt_plan.enforce({"input": [item]})

        assert str(caught.value) == chatgpt_plan.AUDIO_SENTENCE

    @pytest.mark.parametrize(
        "body",
        [
            None,
            {"input": 5},
            {"input": [], "instructions": ["not", "text"]},
            {"input": [{"role": "system", "content": [{"type": "input_image"}]}]},
            {"input": [], "tools": "all"},
        ],
    )
    def test_an_unreadable_body_is_refused(self, body):
        with pytest.raises(chatgpt_plan.ChatGptPlanRequestError):
            chatgpt_plan.enforce(body)

    def test_the_body_given_is_not_changed(self):
        sent = {"input": [{"role": "system", "content": "S"}], "temperature": 1}
        before = json.dumps(sent)

        chatgpt_plan.enforce(sent)

        assert json.dumps(sent) == before


# ---------------------------------------------------------------------------
# What a failed plan turn says
# ---------------------------------------------------------------------------


class TestAFailedPlanTurn:
    def test_a_plan_refusal_keeps_its_sentence(self):
        for name in ("ChatGptOAuthError", "ChatGptPlanRequestError"):
            assert _kind_for_name(name) == ErrorKind.CONFIG

        translator = EventTranslator(1, model=f"chatgpt/{SHARED_NAME}")
        frames = translator.fail(chatgpt_plan.ChatGptPlanRequestError(chatgpt_plan.AUDIO_SENTENCE))

        assert frames[0].message == chatgpt_plan.AUDIO_SENTENCE
        assert frames[0].kind == ErrorKind.CONFIG

    @pytest.mark.parametrize(
        ("code", "words"),
        [
            ("subscription_sharing_usage_limit_exceeded", "usage limit"),
            ("subscription_sharing_usage_unavailable", "usage right now"),
            ("subscription_sharing_user_not_eligible", "cannot be used"),
            ("subscription_sharing_unsupported_capability", "API key"),
            ("subscription_sharing_route_not_supported", "API key"),
            ("subscription_sharing_invalid_user", "Sign in with ChatGPT again"),
            ("subscription_sharing_user_unavailable", "right now"),
            ("chatpass_v2_scope_not_authorized", "allow plan usage"),
            ("chatpass_v2_invalid_authorization_context", "Sign in with ChatGPT again"),
        ],
    )
    def test_each_documented_plan_error_has_its_sentence(self, code, words):
        text = (
            'litellm.BadRequestError: OpenAIException - {"error": {"code": "' + code + '", '
            '"message": "Plan usage problem."}}'
        )

        sentence = trader_message(ErrorKind.PROVIDER, ["BadRequestError"], text, provider="openai")

        assert words in sentence
        assert "OpenAI" not in sentence

    @pytest.mark.parametrize(
        ("status", "error", "words"),
        [
            (
                429,
                {"type": "usage_limit_error", "code": "subscription_sharing_usage_limit_exceeded"},
                "usage limit",
            ),
            (
                503,
                {"type": "server_error", "code": "subscription_sharing_usage_unavailable"},
                "usage right now",
            ),
            (
                503,
                {"type": "server_error", "code": "subscription_sharing_user_unavailable"},
                "right now",
            ),
            (
                400,
                {
                    "type": "invalid_request_error",
                    "code": "subscription_sharing_unsupported_capability",
                },
                "API key",
            ),
        ],
    )
    def test_a_real_turn_openai_refuses_shows_the_plan_sentence(
        self, keyless_row, signed_in, issuer, loopback_only, monkeypatch, status, error, words
    ):
        monkeypatch.setenv("LITELLM_LOCAL_MODEL_COST_MAP", "True")
        issuer.knobs.responses_status = status
        issuer.knobs.responses_error = {"error": {**error, "message": "Plan usage problem."}}

        events = run_turn(plan_model(keyless_row))
        translator = EventTranslator(1, model=f"chatgpt/{SHARED_NAME}")
        frames = [frame for event in events for frame in translator.translate(event)]
        errors = [frame for frame in frames if isinstance(frame, Error)]

        assert errors, [getattr(event, "event", "") for event in events]
        assert errors[-1].kind == ErrorKind.PROVIDER
        assert words in errors[-1].message
        assert "OpenAI" not in errors[-1].message
        assert signed_in["tokens"]["access"] not in errors[-1].message

    @pytest.mark.parametrize(
        ("slug", "kind"),
        [
            ("throttling_error", ErrorKind.PROVIDER),
            ("internal_server_error", ErrorKind.PROVIDER),
            ("model_provider_error", ErrorKind.PROVIDER),
            ("model_authentication_error", ErrorKind.PROVIDER),
        ],
    )
    def test_a_run_error_named_by_its_slug_is_classified_as_its_class(self, slug, kind):
        translator = EventTranslator(1, model=f"openai/{SHARED_NAME}")

        frames = translator.translate(
            Event(event="RunError", error_type=slug, content="Provider said no.")
        )

        errors = [frame for frame in frames if isinstance(frame, Error)]
        assert errors[-1].kind == kind

    def test_a_refused_bearer_on_a_plan_turn_asks_for_a_new_sign_in(self):
        class AuthenticationError(Exception):
            llm_provider = "openai"
            status_code = 401

        translator = EventTranslator(1, model=f"chatgpt/{SHARED_NAME}")
        frames = translator.fail(
            AuthenticationError('OpenAIException - {"detail": "Unauthorized"}')
        )

        assert "ChatGPT" in frames[0].message
        assert "API key" not in frames[0].message

    def test_the_same_failure_on_a_metered_turn_names_openai(self):
        class AuthenticationError(Exception):
            llm_provider = "openai"
            status_code = 401

        translator = EventTranslator(1, model=f"openai/{SHARED_NAME}")
        frames = translator.fail(
            AuthenticationError('OpenAIException - {"detail": "Unauthorized"}')
        )

        assert "OpenAI" in frames[0].message


# ---------------------------------------------------------------------------
# The model list
# ---------------------------------------------------------------------------


class TestTheModelList:
    def test_the_live_list_is_the_source_when_it_answers(self, signed_in, issuer, loopback_only):
        listing = chatgpt_models.plan_models()

        assert listing.source == chatgpt_models.SOURCE_LIVE
        assert [model.as_dict() for model in listing.models] == [
            {"id": "chatgpt/gpt-5.4", "slug": "gpt-5.4", "display_name": "GPT-5.4"},
            {"id": "chatgpt/gpt-6.2-sol", "slug": "gpt-6.2-sol", "display_name": "GPT-6.2 Sol"},
        ]
        (seen,) = issuer.inference_requests("/v1/models")
        assert seen["method"] == "GET"
        assert seen["authorization"] == f"Bearer {signed_in['tokens']['access']}"

    def test_the_live_list_is_kept_for_a_while(self, signed_in, issuer):
        chatgpt_models.plan_models()
        chatgpt_models.plan_models()

        assert len(issuer.inference_requests("/v1/models")) == 1

    def test_a_live_list_that_failed_is_not_asked_again_for_a_while(self, signed_in, issuer):
        issuer.knobs.models_status = 503

        first = chatgpt_models.plan_models()
        second = chatgpt_models.plan_models()

        assert len(issuer.inference_requests("/v1/models")) == 1
        assert second.source == chatgpt_models.SOURCE_FALLBACK
        assert second.message == first.message and "own list" in second.message

    def test_without_a_sign_in_the_fallback_is_shown_and_nothing_is_fetched(self, issuer):
        listing = chatgpt_models.plan_models()

        assert listing.source == chatgpt_models.SOURCE_FALLBACK
        assert listing.message == ""
        assert {model.model_id for model in listing.models} == {
            model.id for model in catalog.list_models("chatgpt")
        }
        assert issuer.inference_requests("/v1/models") == []

    @pytest.mark.parametrize(
        ("knob", "value"),
        [("models_status", 503), ("models_status", 401), ("models_body", {"data": []})],
    )
    def test_a_live_list_that_fails_falls_back_and_says_why(self, signed_in, issuer, knob, value):
        setattr(issuer.knobs, knob, value)

        listing = chatgpt_models.plan_models()

        assert listing.source == chatgpt_models.SOURCE_FALLBACK
        assert "own list" in listing.message
        assert listing.models

    def test_only_listed_usable_slugs_are_kept_once(self):
        body = {
            "models": [
                {"slug": "gpt-a", "display_name": "A", "visibility": "list"},
                {"slug": "gpt-a", "display_name": "A again", "visibility": "list"},
                {"slug": "gpt-hidden", "display_name": "H", "visibility": "hide"},
                {"slug": "has space", "display_name": "S", "visibility": "list"},
                {"slug": "gpt-b", "visibility": "list"},
                "not an object",
            ]
        }

        models = chatgpt_models.parse_live_models(body)

        assert [(model.slug, model.display_name) for model in models] == [
            ("gpt-a", "A"),
            ("gpt-b", "gpt-b"),
        ]

    def test_the_routes_offer_the_live_list(self, client, signed_in, issuer):
        listed = client.get("/agent/api/chatgpt/models").get_json()
        picker = client.get("/agent/api/catalog/models?provider=chatgpt").get_json()

        assert listed["source"] == "live"
        assert [model["slug"] for model in listed["data"]] == ["gpt-5.4", "gpt-6.2-sol"]
        assert picker["source"] == "live"
        assert [row["qualified_id"] for row in picker["data"]] == [
            "chatgpt/gpt-5.4",
            "chatgpt/gpt-6.2-sol",
        ]
        assert picker["data"][0]["display_name"] == "GPT-5.4"
        assert all(row["input_price_per_million"] is None for row in picker["data"])
        assert signed_in["tokens"]["access"] not in json.dumps([listed, picker])


# ---------------------------------------------------------------------------
# Billing
# ---------------------------------------------------------------------------


class TestAPlanTurnReportsTokensAndNoCost:
    def test_a_frame_defaults_to_metered(self):
        assert Usage().billing == "metered"
        assert Usage().to_dict()["billing"] == "metered"

    def test_the_catalogue_declines_to_price_a_plan_model(self):
        assert catalog.estimate_cost(f"chatgpt/{SHARED_NAME}", 1000, 500) is None
        assert catalog.estimate_cost(f"openai/{SHARED_NAME}", 1000, 500) > 0

    def test_a_reported_zero_is_not_rendered_as_free(self):
        frame = usage_frames(f"chatgpt/{SHARED_NAME}", f"chatgpt/{SHARED_NAME}", 0.0)[-1]

        assert frame.billing == "subscription"
        assert frame.cost_usd is None
        assert frame.total_tokens == 1800

    def test_the_reported_api_model_does_not_price_a_plan_turn(self):
        """A plan turn reaches LiteLLM as `openai/responses/<slug>`, a priced name."""
        frame = usage_frames(f"chatgpt/{SHARED_NAME}", SHARED_NAME, 0.25)[-1]

        assert frame.billing == "subscription"
        assert frame.cost_usd is None

    def test_a_bare_reported_name_does_not_re_price_the_turn(self):
        assert catalog.get_model_meta(SUBSCRIPTION_ONLY) is None

        frame = usage_frames(f"chatgpt/{SUBSCRIPTION_ONLY}", SUBSCRIPTION_ONLY, 0.0)[-1]

        assert frame.billing == "subscription"
        assert frame.cost_usd is None
        assert frame.model == SUBSCRIPTION_ONLY

    def test_a_metered_turn_keeps_its_real_price(self):
        frame = usage_frames(f"openai/{SHARED_NAME}", f"openai/{SHARED_NAME}", None)[-1]

        assert frame.billing == "metered"
        assert frame.cost_usd == pytest.approx(
            catalog.estimate_cost(f"openai/{SHARED_NAME}", 1200, 600)
        )


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------


def _signed_in_session(test_client) -> None:
    with test_client.session_transaction() as flask_session:
        flask_session["logged_in"] = True
        flask_session["user"] = USER
        flask_session["login_time"] = datetime.now(pytz.timezone("Asia/Kolkata")).isoformat()


@pytest.fixture
def client(monkeypatch):
    """A Flask app carrying only this blueprint, with a logged-in session."""
    monkeypatch.setattr(limiter, "enabled", False)
    application = Flask(__name__)
    application.config.update(
        TESTING=True, SECRET_KEY="agent-chatgpt-wiring-tests", PROPAGATE_EXCEPTIONS=True
    )
    application.register_blueprint(agent_routes.agent_bp)
    test_client = application.test_client()
    _signed_in_session(test_client)
    return test_client


@pytest.fixture
def csrf_app(monkeypatch):
    """The blueprint behind CSRF protection, exempted the way app.py exempts it."""
    from flask_wtf import CSRFProtect
    from flask_wtf.csrf import generate_csrf

    monkeypatch.setattr(limiter, "enabled", False)
    application = Flask(__name__)
    application.config.update(TESTING=True, SECRET_KEY="csrf-tests", WTF_CSRF_ENABLED=True)
    csrf = CSRFProtect(application)
    application.register_blueprint(agent_routes.agent_bp)
    for name in agent_routes.CSRF_EXEMPT_VIEWS:
        csrf.exempt(application.view_functions[name])
    application.add_url_rule("/csrf-token", "csrf_token", lambda: generate_csrf())
    auth_stub = Blueprint("auth", __name__)
    auth_stub.add_url_rule("/login", "login", lambda: "login")
    application.register_blueprint(auth_stub)
    return application


def csrf_header(test_client) -> dict[str, str]:
    return {"X-CSRFToken": test_client.get("/csrf-token").get_data(as_text=True)}


def new_code(client) -> str:
    response = client.post("/agent/api/chatgpt/import-code")
    assert response.status_code == 200, response.get_json()
    return response.get_json()["data"]["code"]


def upload(test_client, code: str, record: object):
    return test_client.post("/agent/api/chatgpt/import", json={"code": code, "record": record})


class TestTheSettingsRoutes:
    def test_status_carries_what_the_panel_needs_and_no_token(self, client, signed_in):
        local = client.get("/agent/api/chatgpt/status").get_json()["data"]
        proxied = client.get(
            "/agent/api/chatgpt/status", headers={"X-Forwarded-For": "203.0.113.9"}
        ).get_json()["data"]

        assert local["authorised"] is True
        assert local["direct_sign_in"] is True
        assert proxied["direct_sign_in"] is False
        assert local["old_sign_in_removed"] is False
        text = json.dumps(local)
        for secret in signed_in["tokens"].values():
            if isinstance(secret, str):
                assert secret not in text

    def test_status_reports_an_old_sign_in_was_removed(self, client, store):
        store.settings[chatgpt_oauth.SETTING_RECONNECT_REQUIRED] = "true"

        data = client.get("/agent/api/chatgpt/status").get_json()["data"]

        assert data["old_sign_in_removed"] is True

    def test_a_remote_browser_is_refused_before_anything_starts(self, client, monkeypatch):
        def forbidden(*, force: bool):
            raise AssertionError("a remote request started a sign-in")

        monkeypatch.setattr(chatgpt_oauth, "start_login", forbidden)

        forwarded = client.post(
            "/agent/api/chatgpt/login", json={}, headers={"X-Forwarded-For": "203.0.113.9"}
        )
        remote = client.post(
            "/agent/api/chatgpt/login", json={}, environ_base={"REMOTE_ADDR": "203.0.113.9"}
        )

        for response in (forwarded, remote):
            assert response.status_code == 403
            assert response.get_json()["message"] == chatgpt_oauth.LOOPBACK_ONLY_SENTENCE

    def test_login_returns_the_page_to_open(self, client, monkeypatch):
        pending = chatgpt_oauth.LoginStatus(
            state=chatgpt_oauth.LOGIN_PENDING,
            flow_id="flow-1",
            started_at=1000.0,
            expires_at=1900.0,
            authorization_url="https://auth.openai.com/api/accounts/authorize?client_id=x",
        )
        monkeypatch.setattr(chatgpt_oauth, "login_status", chatgpt_oauth.LoginStatus)
        monkeypatch.setattr(chatgpt_oauth, "start_login", lambda *, force: pending)

        body = client.post("/agent/api/chatgpt/login", json={}).get_json()

        assert body["authorization_url"] == pending.authorization_url
        assert "authorization_url" not in body["data"]
        assert body["reused"] is False

    @pytest.mark.parametrize("removed, revoked", [(True, True), (True, False), (False, True)])
    def test_signing_out_reports_what_it_removed_and_revoked(
        self, client, monkeypatch, removed, revoked
    ):
        seen: list[bool] = []

        def forget(*, forget_account: bool) -> chatgpt_oauth.SignOut:
            seen.append(forget_account)
            return chatgpt_oauth.SignOut(
                removed=removed, revoked=revoked, transferred=False, message="Done."
            )

        monkeypatch.setattr(chatgpt_oauth, "forget", forget)

        body = client.delete("/agent/api/chatgpt/session").get_json()
        client.delete("/agent/api/chatgpt/session", json={"forget_account": True})

        assert (body["removed"], body["revoked"], body["message"]) == (removed, revoked, "Done.")
        assert seen == [False, True]

    def test_the_setup_gate_carries_the_authorisation(self, client, monkeypatch):
        monkeypatch.setattr(agent_routes.chatgpt_oauth, "is_authorised", lambda: True)

        assert client.get("/agent/api/status").get_json()["chatgpt_authorised"] is True

    def test_every_route_but_the_upload_needs_a_session(self, csrf_app, store):
        anonymous = csrf_app.test_client()
        headers = csrf_header(anonymous)

        for method, path in (
            ("get", "/agent/api/chatgpt/status"),
            ("post", "/agent/api/chatgpt/login"),
            ("post", "/agent/api/chatgpt/cancel"),
            ("delete", "/agent/api/chatgpt/session"),
            ("get", "/agent/api/chatgpt/models"),
            ("post", "/agent/api/chatgpt/import-code"),
            ("get", "/agent/api/chatgpt/sign-in-tool"),
        ):
            response = getattr(anonymous, method)(path, headers=headers)
            assert response.status_code in (302, 401), f"{method} {path} was not refused"
        assert chatgpt_transfer._issued is None

        response = upload(anonymous, "AAAAA-AAAAA-AAAAA-AAAAA", {})
        assert response.status_code == 403


class TestTheImportCode:
    def test_it_needs_a_csrf_token(self, csrf_app):
        signed = csrf_app.test_client()
        _signed_in_session(signed)

        refused = signed.post("/agent/api/chatgpt/import-code")
        made = signed.post("/agent/api/chatgpt/import-code", headers=csrf_header(signed))

        assert refused.status_code == 400
        assert made.status_code == 200

    def test_it_lives_ten_minutes_and_stays_out_of_logs(self, client, caplog):
        caplog.set_level(logging.DEBUG)
        before = time.time()

        response = client.post("/agent/api/chatgpt/import-code")
        data = response.get_json()["data"]

        assert response.headers["Cache-Control"] == "no-store"
        assert set(data) == {"code", "expires_at"}
        groups = data["code"].split("-")
        assert [len(group) for group in groups] == [5, 5, 5, 5]
        assert set("".join(groups)) <= set(chatgpt_transfer.CODE_ALPHABET)
        assert before + 595 <= data["expires_at"] <= time.time() + 600
        assert data["code"] not in caplog.text

    def test_a_new_code_replaces_the_last_one(self, client):
        first = new_code(client)
        second = new_code(client)

        assert first != second
        assert chatgpt_transfer.claim_import_code(first) is False
        assert chatgpt_transfer.claim_import_code(second) is True

    def test_case_spaces_and_dashes_are_forgiven(self, client):
        code = new_code(client)

        assert chatgpt_transfer.claim_import_code(" " + code.lower().replace("-", " ") + " ")

    def test_a_wrong_code_spends_nothing(self, client):
        code = new_code(client)

        assert chatgpt_transfer.claim_import_code("AAAAA-AAAAA-AAAAA-AAAAA") is False
        assert chatgpt_transfer.claim_import_code(None) is False
        assert chatgpt_transfer.claim_import_code("x" * 1000) is False
        assert chatgpt_transfer.claim_import_code(code) is True


class TestTheImport:
    def test_a_good_record_is_stored_with_this_servers_host_id(self, client, issuer, store):
        record = issuer.credential_file()
        record["ext_agent_host_id"] = "urn:uuid:11111111-1111-4111-8111-111111111111"

        response = upload(client, new_code(client), record)

        assert response.status_code == 200, response.get_json()
        body = response.get_json()
        assert body["data"] == {"plan_usage_allowed": True}
        kept = store.record()
        assert kept["host_id"] == store.settings[chatgpt_oauth.SETTING_HOST_ID]
        assert kept["host_id"] != record["ext_agent_host_id"]
        assert kept["transferred"] is True
        assert kept["tokens"]["refresh"] == record["refresh_token"]
        assert chatgpt_oauth.is_authorised()

    def test_the_server_then_renews_and_signs_in_again_with_its_own_host_id(
        self, client, issuer, store
    ):
        record = issuer.credential_file()
        record["ext_agent_host_id"] = "urn:uuid:11111111-1111-4111-8111-111111111111"
        assert upload(client, new_code(client), record).status_code == 200
        server_host = store.settings[chatgpt_oauth.SETTING_HOST_ID]

        kept = store.record()
        kept["tokens"]["expires_at"] = time.time() + 5
        store.put(kept)
        chatgpt_oauth._reset_for_tests()
        renewed = chatgpt_oauth.access_token()

        (refresh,) = issuer.token_posts("refresh_token")
        assert refresh["client_id"] == ISSUED_CLIENT_ID
        assert refresh["refresh_token"] == record["refresh_token"]
        assert renewed != record["access_token"]
        assert store.record()["host_id"] == server_host
        assert store.record()["transferred"] is True

        started = chatgpt_oauth.start_login()
        try:
            asked = query(started.authorization_url)
            assert asked["ext_agent_host_id"] == server_host
            assert asked["client_id"] == ISSUED_CLIENT_ID
        finally:
            chatgpt_oauth.cancel_login()

    def test_a_code_admits_one_upload(self, client, issuer):
        code = new_code(client)
        assert upload(client, code, issuer.credential_file()).status_code == 200

        again = upload(client, code, issuer.credential_file())

        assert again.status_code == 403
        assert again.get_json()["message"] == agent_routes.CHATGPT_IMPORT_CODE_REFUSED

    def test_an_expired_code_is_refused(self, client, issuer, store, monkeypatch):
        monkeypatch.setattr(chatgpt_transfer, "IMPORT_CODE_LIFETIME_SECONDS", -1)

        response = upload(client, new_code(client), issuer.credential_file())

        assert response.status_code == 403
        assert store.record() is None

    def test_a_refused_record_spends_the_code(self, client, issuer, store):
        code = new_code(client)
        bad = issuer.credential_file(key="rogue")

        assert upload(client, code, bad).status_code == 400
        assert upload(client, code, issuer.credential_file()).status_code == 403
        assert store.record() is None

    @pytest.mark.parametrize(
        "make",
        [
            pytest.param(lambda issuer: issuer.credential_file(key="rogue"), id="bad signature"),
            pytest.param(
                lambda issuer: issuer.credential_file(audience="app_someone_else"),
                id="wrong audience",
            ),
            pytest.param(
                lambda issuer: issuer.credential_file(
                    scopes=[scope for scope in ALL_SCOPES if scope != DIRECT]
                ),
                id="no direct scope",
            ),
            pytest.param(
                lambda issuer: {**issuer.credential_file(), "subject": "user-2"},
                id="claimed subject differs",
            ),
            pytest.param(lambda issuer: {"client_id": "x"}, id="not a record"),
        ],
    )
    def test_a_record_that_does_not_verify_is_refused(self, client, issuer, store, make):
        response = upload(client, new_code(client), make(issuer))

        assert response.status_code == 400
        assert response.get_json()["status"] == "error"
        assert store.record() is None

    def test_another_account_than_the_one_held_is_refused(self, client, issuer, store):
        seed(store, issuer.stored_record(subject="user-1"))

        response = upload(client, new_code(client), issuer.credential_file(subject="user-2"))

        assert response.status_code == 400
        assert store.record()["subject"] == "user-1"

    def test_an_oversized_or_malformed_upload_is_refused(self, client, issuer):
        code = new_code(client)
        huge = client.post(
            "/agent/api/chatgpt/import",
            data=json.dumps({"code": code, "record": {"pad": "x" * 70_000}}),
            content_type="application/json",
        )
        listed = client.post("/agent/api/chatgpt/import", json=[code])

        assert huge.status_code == 413
        assert listed.status_code == 400
        assert upload(client, code, issuer.credential_file()).status_code == 200

    def test_the_upload_needs_no_session_and_no_csrf_token(self, csrf_app, issuer, store):
        signed = csrf_app.test_client()
        _signed_in_session(signed)
        code = signed.post("/agent/api/chatgpt/import-code", headers=csrf_header(signed))
        tool = csrf_app.test_client()

        response = upload(tool, code.get_json()["data"]["code"], issuer.credential_file())

        assert response.status_code == 200, response.get_json()
        assert store.record() is not None

    @pytest.mark.parametrize(
        ("knob", "sentence"),
        [
            pytest.param("jwks", chatgpt_oauth._KEYS_UNAVAILABLE, id="keys unavailable"),
            pytest.param("save", chatgpt_oauth._SAVE_FAILED, id="not saved"),
            pytest.param("renewal", chatgpt_oauth._IMPORT_CHECK_LATER, id="renewal unavailable"),
        ],
    )
    def test_a_record_that_cannot_be_checked_or_kept_right_now_is_a_503(
        self, client, issuer, store, knob, sentence
    ):
        record = issuer.credential_file(saved_ago=2 * 3600 if knob == "renewal" else 0)
        if knob == "jwks":
            issuer.knobs.jwks_status = 503
        elif knob == "save":
            store.save_ok = False
        else:
            issuer.knobs.refresh_status = 503
            issuer.knobs.refresh_error = "server_error"

        response = upload(client, new_code(client), record)

        assert response.status_code == 503
        assert response.get_json()["message"] == sentence
        assert store.record() is None

    def test_a_record_saved_earlier_and_uploaded_late_is_renewed_and_kept(
        self, client, issuer, store
    ):
        record = issuer.credential_file(saved_ago=6 * 3600)

        response = upload(client, new_code(client), record)

        assert response.status_code == 200, response.get_json()
        kept = store.record()
        assert kept["transferred"] is True
        assert kept["tokens"]["refresh"] != record["refresh_token"]
        assert issuer.refresh_presented == [record["refresh_token"]]

    def test_nothing_from_the_upload_reaches_a_response_or_a_log(self, client, issuer, caplog):
        caplog.set_level(logging.DEBUG)
        record = issuer.credential_file()
        bad = issuer.credential_file(key="rogue")
        code_bad = new_code(client)
        refused = upload(client, code_bad, bad)
        code_good = new_code(client)
        stored = upload(client, code_good, record)
        reused = upload(client, code_good, record)

        replies = " ".join(
            response.get_data(as_text=True) for response in (refused, stored, reused)
        )
        secrets_seen = [code_bad, code_good]
        for source in (record, bad):
            secrets_seen += [source[name] for name in ("access_token", "refresh_token", "id_token")]
        for secret in secrets_seen:
            assert secret not in replies
            assert secret not in caplog.text
        assert "trader@example.com" not in replies


def _load_probe():
    spec = importlib.util.spec_from_file_location(
        "chatgpt_plan_probe", PROJECT_ROOT / "scripts" / "chatgpt_plan_probe.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class TestTheProbe:
    def test_it_checks_the_sign_in_the_list_and_one_turn_and_shows_no_secret(
        self, signed_in, issuer, loopback_only, capsys, monkeypatch
    ):
        monkeypatch.setenv("LITELLM_LOCAL_MODEL_COST_MAP", "True")
        said: list[str] = []

        assert _load_probe().probe(say=said.append) == 0

        text = " | ".join(said)
        assert f"Responses request:  completed on {SHARED_NAME}, answer 'ok'" in text
        assert "Account:            trader@example.com" in text
        assert len(responses_seen(issuer)) == 1
        assert issuer.refresh_presented == []
        for value in signed_in["tokens"].values():
            if isinstance(value, str):
                assert value not in text
        assert signed_in["client_id"] not in text
        printed = capsys.readouterr()
        for value in signed_in["tokens"].values():
            if isinstance(value, str):
                assert value not in printed.out + printed.err

    def test_it_never_renews_an_access_token_about_to_run_out(self, issuer, store, loopback_only):
        seed(store, issuer.stored_record(expires_in=300))
        probe = _load_probe()
        said: list[str] = []

        assert probe.probe(say=said.append) == 1

        assert said[-1] == probe.RENEW_FIRST
        assert issuer.refresh_presented == []
        assert issuer.token_posts("refresh_token") == []
        assert responses_seen(issuer) == []
        assert issuer.inference_requests("/v1/models") == []


class TestTheWireContract:
    def test_the_login_reply_the_frontend_test_reads_is_the_one_the_route_sends(
        self, client, loopback_only
    ):
        fixture = json.loads(
            (
                PROJECT_ROOT / "frontend" / "src" / "api" / "fixtures" / "chatgpt-login-reply.json"
            ).read_text(encoding="utf-8")
        )
        try:
            sent = client.post("/agent/api/chatgpt/login", json={}).get_json()
        finally:
            chatgpt_oauth.cancel_login()

        assert set(sent) == set(fixture)
        assert set(sent["data"]) == set(fixture["data"])
        assert "authorization_url" not in sent["data"]
        for name in ("authorization_url", "flow_id"):
            assert isinstance(sent[name], str) and sent[name]
        assert isinstance(sent["expires_at"], float)
        fixed = query(fixture["authorization_url"])
        assert set(query(sent["authorization_url"])) == set(fixed)
        assert fixed["client_id"] == "dynamic_agent_client"
        assert fixed["redirect_uri"].startswith("http://127.0.0.1:")
        assert sent["authorization_url"].split("?")[0] == fixture["authorization_url"].split("?")[0]

    def test_the_panel_test_quotes_the_sentences_the_server_sends(self):
        source = (
            PROJECT_ROOT
            / "frontend"
            / "src"
            / "components"
            / "agent"
            / "config"
            / "ChatGptSubscriptionPanel.test.tsx"
        ).read_text(encoding="utf-8")

        for sentence in (
            chatgpt_oauth._NOT_REVOKED_MESSAGE,
            chatgpt_oauth._TRANSFERRED_MESSAGE,
            chatgpt_oauth._ACCOUNT_REMOVED_MESSAGE,
            chatgpt_oauth._DIFFERENT_ACCOUNT,
        ):
            assert sentence in source, sentence

    def test_the_security_audit_knows_the_upload_is_meant_to_be_public(self, monkeypatch):
        monkeypatch.syspath_prepend(str(PROJECT_ROOT / ".claude" / "skills" / "security-audit"))
        import audit

        monkeypatch.setattr(audit, "findings", [])
        public = [
            row
            for row in audit.check_route_protection()
            if Path(row["file"]).name == "agent.py" and "/chatgpt/" in row["path"]
        ]

        assert public == []
        assert any(re.search(p, "/api/chatgpt/import") for p in audit.PUBLIC_ROUTE_ALLOWLIST)
        assert not any(
            re.search(p, "/api/chatgpt/import-code") for p in audit.PUBLIC_ROUTE_ALLOWLIST
        )


class TestTheSignInTool:
    def test_it_is_served_from_this_server_as_a_file(self, client):
        response = client.get("/agent/api/chatgpt/sign-in-tool")

        assert response.status_code == 200
        assert response.get_data() == (PROJECT_ROOT / "scripts" / "chatgpt_sign_in.py").read_bytes()
        assert response.headers["Content-Disposition"] == (
            'attachment; filename="chatgpt_sign_in.py"'
        )
        assert response.headers["Cache-Control"] == "no-store"
        assert response.headers["X-Content-Type-Options"] == "nosniff"

    def test_a_missing_tool_is_a_404_with_a_sentence(self, client, monkeypatch, tmp_path):
        monkeypatch.setattr(agent_routes, "CHATGPT_SIGN_IN_TOOL", tmp_path / "absent.py")

        response = client.get("/agent/api/chatgpt/sign-in-tool")

        assert response.status_code == 404
        assert "sign-in tool" in response.get_json()["message"]


# ---------------------------------------------------------------------------
# Under eventlet
# ---------------------------------------------------------------------------

requires_eventlet = pytest.mark.skipif(
    find_spec("eventlet") is None,
    reason="eventlet is installed by the production installer, not by pyproject",
)

EVENTLET_CASE = """
import eventlet
eventlet.monkey_patch()

import json
import os
import sys
import time

sys.path[:0] = [os.environ["OA_TEST_REPO"], os.environ["OA_TEST_DIR"]]

from utils import real_threading

real_threading.start_hub_worker()

from chatgpt_siwc_fakes import MemoryStore
from services.agent import chatgpt_models, chatgpt_oauth, chatgpt_transfer

store = MemoryStore()
chatgpt_oauth._store = store
chatgpt_oauth.use_test_issuer(os.environ["OA_TEST_ISSUER"])
store.put(json.loads(os.environ["OA_TEST_RECORD"]))

ticks = []


def tick():
    while True:
        ticks.append(time.monotonic())
        eventlet.sleep(0.02)


ticker = eventlet.spawn(tick)
eventlet.sleep(0.1)
start = time.monotonic()
code, _expires = chatgpt_transfer.new_import_code()
listed = eventlet.spawn(chatgpt_models.live_models)
claimed = eventlet.spawn(chatgpt_transfer.claim_import_code, code)
slugs = [model.slug for model in listed.wait()]
end = time.monotonic()
ticker.kill()

inside = [start] + [t for t in ticks if start <= t <= end] + [end]
gap = max(b - a for a, b in zip(inside, inside[1:]))
assert slugs == ["gpt-5.4", "gpt-6.2-sol"], slugs
assert claimed.wait() is True
assert end - start >= 0.45, end - start
assert gap < 0.2, f"the hub stalled for {gap:.2f}s"
print("OK")
"""


@requires_eventlet
def test_the_live_list_and_the_import_code_keep_the_hub_ticking(issuer, tmp_path):
    issuer.knobs.models_delay = 0.5
    environment = dict(os.environ)
    environment.update(
        OA_TEST_REPO=str(PROJECT_ROOT),
        OA_TEST_DIR=str(PROJECT_ROOT / "test"),
        OA_TEST_ISSUER=issuer.origin,
        OA_TEST_RECORD=json.dumps(issuer.stored_record()),
        LOG_TO_FILE="False",
        LOG_DIR=str(tmp_path / "log"),
    )
    result = subprocess.run(
        [sys.executable, "-c", textwrap.dedent(EVENTLET_CASE)],
        capture_output=True,
        text=True,
        timeout=180,
        env=environment,
        cwd=str(PROJECT_ROOT),
    )

    assert "OK" in result.stdout, result.stdout[-3000:] + result.stderr[-3000:]
