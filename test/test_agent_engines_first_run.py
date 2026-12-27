"""A new install with only an engine reaches the Agent chat once the engine is on.

Signing in and the safety Test are all such an install does on the Engines page.
An engine that is on gets its default model row, once, and the setup gate opens;
an engine that already has a model row gets no other. These tests go through the
API's ``enabled`` field, which older clients send.

Every agent table lives in a temporary SQLite file; ``codex`` and ``agy`` are
the offline fakes in ``test/fixtures/engines``, each signed in. Codex lists its
models and Antigravity lists none.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest
from agent_engines_harness import (
    agent_app,
    confine,
    isolate,
    scratch_agent_db,
    signed_in,
    wait_until,
)
from test_agent_engines_antigravity import refreshed, sign_in_offline

import blueprints.agent as agent_routes
from database import agent_db
from limiter import limiter
from services.agent.engines import discovery
from services.agent.engines.acp import core as acp_core

pytestmark = pytest.mark.usefixtures("rollover_half_a_day_away")

USER = "engines-first-run-tests"
API = "/agent/api"
ENGINES = f"{API}/engines"
KINDS = ("codex", "antigravity")


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> Iterator[Any]:
    _session, cleanup = scratch_agent_db(monkeypatch, tmp_path)
    isolate(monkeypatch, tmp_path, fakes=("codex", "agy"))
    monkeypatch.setattr(limiter, "enabled", False)
    # POSIX: a plain mkdir leaves a folder open to others (umask 022), which the
    # engines folder check refuses, so discovery makes them 0700 before the sign-in.
    refreshed()
    sign_in_offline()
    yield signed_in(agent_app(), USER)
    assert wait_until(lambda: not discovery.snapshot().refreshing, 60)
    discovery.reset_state()
    acp_core.forget_homes()
    cleanup()


def ask(client: Any, method: str, path: str, body: Any = None) -> tuple[int, Any]:
    kwargs = {} if body is None else {"json": body}
    response = getattr(client, method)(path, **kwargs)
    return response.status_code, response.get_json(silent=True)


def configured(client: Any) -> bool:
    status, body = ask(client, "get", f"{API}/status")
    assert status == 200, body
    return bool(body["configured"])


def switch(client: Any, kind: str, enabled: bool) -> None:
    status, body = ask(client, "put", f"{ENGINES}/{kind}", {"enabled": enabled})
    assert status == 200, body


def engine_rows(kind: str) -> list[dict[str, Any]]:
    return [
        row
        for row in agent_db.list_models()
        if row["provider_kind"] == agent_db.ENGINE_PROVIDER_KIND
        and str(row["model_name"]).startswith(f"{kind}/")
    ]


def existing_row(model_name: str, *, enabled: bool) -> int:
    created, failure = agent_db.create_model(
        {
            "provider_kind": agent_db.ENGINE_PROVIDER_KIND,
            "model_name": model_name,
            "display_name": model_name,
            "enabled": enabled,
        }
    )
    assert created is not None, failure
    return int(created["id"])


@pytest.mark.parametrize("kind", KINDS)
def test_an_engine_switched_on_after_its_test_opens_the_chat_on_its_default_model(client, kind):
    confine(kind)
    assert configured(client) is False

    switch(client, kind, True)

    assert configured(client) is True
    (row,) = engine_rows(kind)
    assert row["model_name"] == f"{kind}/default"
    assert row["enabled"] is True and row["last_test_ok"] is True
    status, body = ask(client, "get", f"{API}/model-catalog")
    assert status == 200, body
    (ai,) = [entry for entry in body["data"] if entry["key"] == f"engine:{kind}"]
    first = ai["models"][0]
    assert (first["name"], first["label"], first["row_id"]) == (
        f"{kind}/default",
        "Its default model",
        row["id"],
    )


@pytest.mark.parametrize("kind", KINDS)
def test_switching_it_off_and_on_again_keeps_one_default_row(client, kind):
    confine(kind)

    for enabled in (True, True, False, True):
        switch(client, kind, enabled)

    assert [row["model_name"] for row in engine_rows(kind)] == [f"{kind}/default"]
    assert configured(client) is True


def test_switched_off_it_closes_the_chat_again(client):
    confine("codex")
    switch(client, "codex", True)

    switch(client, "codex", False)

    assert configured(client) is False
    assert [row["model_name"] for row in engine_rows("codex")] == ["codex/default"]


def test_an_install_whose_only_model_is_off_is_told_where_to_switch_it_on(client, monkeypatch):
    monkeypatch.setattr(agent_routes, "_openalgo_api_key", lambda _username: "oa-test-key")
    confine("codex")
    switch(client, "codex", True)
    (row,) = engine_rows("codex")
    assert ask(client, "patch", f"{API}/models/{row['id']}", {"enabled": False})[0] == 200
    assert configured(client) is False

    status, body = ask(client, "post", f"{API}/chat/stream", {"message": "What is INFY at?"})

    assert status == 409, body
    assert body["configured"] is False
    assert "back on in Agent settings > Models" in body["message"]


@pytest.mark.parametrize("enabled", [True, False])
def test_an_engine_that_already_has_a_model_row_gets_no_other(client, enabled):
    kept = existing_row("codex/gpt-6", enabled=enabled)
    confine("codex")

    switch(client, "codex", True)

    assert [row["id"] for row in engine_rows("codex")] == [kept]
    assert configured(client) is enabled
