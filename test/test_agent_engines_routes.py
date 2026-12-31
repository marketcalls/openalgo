"""The Engines routes of /agent/config, through the Flask test client.

Every CLI here is an offline fake from ``test/fixtures/engines``, found on a
temporary PATH with a temporary HOME, and ``ag_engine`` lives in a temporary
SQLite file. No test runs a real vendor CLI or reads the real profile.

Every reply goes through :func:`ask`, which fails the test when the body holds
a value from the environment or the token line every fake login prints.
"""

from __future__ import annotations

import re
import time
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
import pytz
from agent_engines_harness import (
    IS_WINDOWS,
    PROVIDER_KEYS,
    calls,
    isolate,
    launcher,
    sample_env_names,
    set_knobs,
    wait_until,
    write_launcher,
)
from flask import Blueprint, Flask
from flask_wtf.csrf import CSRFProtect
from itsdangerous import URLSafeTimedSerializer
from sqlalchemy import create_engine
from sqlalchemy.orm import scoped_session, sessionmaker
from sqlalchemy.pool import NullPool

import blueprints.agent as agent_routes
from database import agent_db
from limiter import limiter
from services.agent.engines import device_login, discovery, procs, win_access

pytestmark = pytest.mark.usefixtures("rollover_half_a_day_away")

SECRET_KEY = "agent-engines-routes-tests"
USER = "engines-routes-tests"
ENGINES = "/agent/api/engines"

CANARY = "canary-env-value-5d1e9"
SECRET_NAMES = frozenset(
    {name for name in sample_env_names() if re.search(r"KEY|SECRET|PEPPER|TOKEN|PASSWORD", name)}
    | set(PROVIDER_KEYS)
)

#: The token line every fake login prints, standing in for one a real CLI echoes.
LEAK = "secret-token-fixture"
CODEX_PAGE = "https://auth.openai.com/codex/device"
CODEX_CODE = "0CSG-0IXIM"
OFF_ALLOWLIST_HOST = "evil.example"

SNAPSHOT_KEYS = {
    "switched_off",
    "kind",
    "title",
    "available",
    "unavailable_reason",
    "installed",
    "path",
    "candidates",
    "cli_path",
    "version",
    "needs_update",
    "signed_in",
    "account",
    "sign_in_method",
    "confinement",
    "changed_since_test",
    "retesting",
    "testing",
    "test_waiting",
    "last_test",
    "test_refusal",
    "tests_after_sign_in",
    "test_paid_with",
    "set_up_step",
    "signing_in",
    "checking",
    "confinement_reason",
    "loads_personal_instructions",
    "tripped_by",
    "sandbox_blocked",
    "enabled",
    "reason",
    "install_command",
    "sign_in_kind",
    "sign_in_account",
    "sign_in_command",
    "sign_out_command",
    "command_prompt_forms",
    "sign_in_per_provider",
    "sign_ins",
    "can_sign_out",
    "holds_sign_in",
    "signs_in_own_home",
    "own_copy",
    "keys",
    "link_hosts",
    "docs_url",
    "models",
    "models_note",
    "test_model",
    "test_note",
    "checked_at",
    "command_sandbox",
}
FLOW_KEYS = {"kind", "flow_id", "state", "verification_url", "user_code", "expires_at", "message"}

_NO_BODY = object()


@pytest.fixture
def store(monkeypatch, tmp_path):
    """``agent_db`` on a scratch SQLite file holding only the engines and the models."""
    engine = create_engine(f"sqlite:///{(tmp_path / 'agent.db').as_posix()}", poolclass=NullPool)
    agent_db.AgEngine.__table__.create(engine)
    agent_db.AgProviderModel.__table__.create(engine)
    agent_db.AgEngineSession.__table__.create(engine)
    session = scoped_session(sessionmaker(autocommit=False, autoflush=False, bind=engine))
    monkeypatch.setattr(agent_db, "db_session", session)
    yield session
    session.remove()
    engine.dispose()


@pytest.fixture
def engines(monkeypatch, tmp_path, store):
    iso = isolate(monkeypatch, tmp_path)
    for name in SECRET_NAMES:
        monkeypatch.setenv(name, CANARY)
    yield iso
    device_login.reset_state()
    assert wait_until(lambda: not discovery._in_flight, timeout=90)
    discovery.reset_state()


def _app(*, csrf: bool = False) -> Flask:
    app = Flask(__name__)
    app.config.update(
        TESTING=True,
        SECRET_KEY=SECRET_KEY,
        PROPAGATE_EXCEPTIONS=True,
        WTF_CSRF_ENABLED=csrf,
    )
    if csrf:
        CSRFProtect(app)
    app.register_blueprint(agent_routes.agent_bp)
    # `check_session_validity` redirects to `auth.login`; this stub is only its url_for target.
    auth_stub = Blueprint("auth", __name__)
    auth_stub.add_url_rule("/login", "login", lambda: "login")
    app.register_blueprint(auth_stub)
    return app


def _sign_in(client) -> None:
    with client.session_transaction() as cookie:
        cookie["logged_in"] = True
        cookie["user"] = USER
        cookie["login_time"] = datetime.now(pytz.timezone("Asia/Kolkata")).isoformat()


@pytest.fixture
def client(monkeypatch, engines):
    monkeypatch.setattr(limiter, "enabled", False)
    test_client = _app().test_client()
    _sign_in(test_client)
    return test_client


def ask(client, method: str, path: str, body=_NO_BODY, headers=None):
    """``(status, json)``, after checking the raw body carries no secret."""
    kwargs = {} if body is _NO_BODY else {"json": body}
    response = getattr(client, method)(path, headers=headers or {}, **kwargs)
    text = response.get_data(as_text=True)
    assert CANARY not in text, f"{method} {path} sent an environment value"
    assert LEAK not in text, f"{method} {path} sent a line of the CLI's output"
    return response.status_code, response.get_json(silent=True)


def checked(client) -> dict:
    """Ask for a refresh and return the listing once it has finished."""
    status, _ = ask(client, "post", f"{ENGINES}/refresh")
    assert status == 202
    assert wait_until(
        lambda: not ask(client, "get", ENGINES)[1]["data"]["refreshing"], timeout=90, poll=0.2
    )
    return ask(client, "get", ENGINES)[1]["data"]


def rows(listing: dict) -> dict[str, dict]:
    return {row["kind"]: row for row in listing["engines"]}


def flow_until(client, kind: str, states: tuple[str, ...], timeout: float = 60) -> dict:
    seen: dict = {}

    def reached() -> bool:
        status, body = ask(client, "get", f"{ENGINES}/{kind}/sign-in")
        assert status == 200
        seen["flow"] = body["data"]
        return seen["flow"]["state"] in states

    assert wait_until(reached, timeout=timeout, poll=0.1), seen.get("flow")
    return seen["flow"]


def login_calls(home: Path, cli: str) -> list[dict]:
    return [call for call in calls(home, cli) if call["argv"] == ["login", "--device-auth"]]


def approve(home: Path, cli: str) -> None:
    (home / ".oa-fake" / f"{cli}-approve").write_text("", encoding="utf-8")


def saved_engines() -> dict[str, dict[str, Any]]:
    settings = agent_db.engine_settings()
    assert settings is not None
    return settings


def assert_sentence(message: str | None) -> None:
    assert isinstance(message, str) and message.strip()
    assert message.rstrip().endswith((".", ")")) or ":" in message, message
    assert not re.search(r"Traceback|Exception|[{}\[\]]", message), message


# ---------------------------------------------------------------------------
# Session, CSRF and the refusals every route shares
# ---------------------------------------------------------------------------

ROUTES = (
    ("get", ENGINES),
    ("post", f"{ENGINES}/refresh"),
    ("put", f"{ENGINES}/codex"),
    ("post", f"{ENGINES}/codex/sign-in"),
    ("get", f"{ENGINES}/codex/sign-in"),
    ("delete", f"{ENGINES}/codex/sign-in"),
    ("post", f"{ENGINES}/codex/sign-out"),
    ("post", f"{ENGINES}/codex/set-up"),
)


def test_every_engine_route_needs_a_session(monkeypatch, engines):
    monkeypatch.setattr(limiter, "enabled", False)
    anonymous = _app().test_client()

    for method, path in ROUTES:
        status, _ = ask(anonymous, method, path, {"cli_path": None})
        assert status in (302, 401), f"{method} {path} was not refused"

    assert all(calls(engines.home, cli) == [] for cli in ("claude", "codex", "grok"))
    assert agent_db.engine_settings() == {}


def _csrf_token(client) -> str:
    raw = "c" * 40
    with client.session_transaction() as cookie:
        cookie["csrf_token"] = raw
    return URLSafeTimedSerializer(SECRET_KEY, salt="wtf-csrf-token").dumps(raw)


def test_every_engine_change_needs_the_csrf_token(monkeypatch, engines):
    monkeypatch.setattr(limiter, "enabled", False)
    protected = _app(csrf=True).test_client()
    _sign_in(protected)

    for method, path in ROUTES:
        if method == "get":
            continue
        for headers in ({}, {"X-CSRFToken": "not-a-token"}):
            status, _ = ask(protected, method, path, {"cli_path": None}, headers)
            assert status == 400, f"{method} {path} ran without a CSRF token"
    assert all(calls(engines.home, cli) == [] for cli in ("claude", "codex", "grok"))

    token = {"X-CSRFToken": _csrf_token(protected)}
    status, body = ask(protected, "put", f"{ENGINES}/codex", {"cli_path": None}, token)
    assert status == 200 and body["data"]["kind"] == "codex"
    status, _ = ask(protected, "get", ENGINES)
    assert status == 200


@pytest.mark.parametrize("method,suffix", [(m, p.split("/codex", 1)[1]) for m, p in ROUTES[2:]])
def test_an_unknown_engine_is_a_404_sentence(client, method, suffix):
    status, body = ask(client, method, f"{ENGINES}/nope{suffix}", {"cli_path": None})

    assert status == 404
    assert body == {"status": "error", "message": "Unknown engine."}


def test_unreadable_engine_settings_are_a_sentence_not_a_trace(client, monkeypatch):
    monkeypatch.setattr(agent_db, "engine_settings", lambda: None)

    for method, path in (("get", ENGINES), ("post", f"{ENGINES}/refresh")):
        status, body = ask(client, method, path)
        assert status == 500
        assert body["message"] == agent_routes.ENGINE_SETTINGS_UNREADABLE


# ---------------------------------------------------------------------------
# Listing and refresh
# ---------------------------------------------------------------------------


def test_the_listing_has_the_engine_snapshot_shape(client, engines):
    set_knobs(engines.home, "codex", status="out")
    started = time.time()

    listing = checked(client)

    assert set(listing) == {"engines", "refreshing", "run_as", "command_shell", "docker"}
    assert listing["docker"] is None
    assert listing["command_shell"] == ("powershell" if IS_WINDOWS else "sh")
    assert listing["refreshing"] is False
    assert listing["run_as"] is None or set(listing["run_as"]) == {"user", "home"}
    assert [row["kind"] for row in listing["engines"]] == [
        "claude_code",
        "codex",
        "grok",
        "opencode",
        "antigravity",
        "grok_build",
    ]
    for row in listing["engines"]:
        assert set(row) == SNAPSHOT_KEYS, row["kind"]
        assert row["confinement"] == "untested" and row["changed_since_test"] is False
        assert row["command_sandbox"] is None
        assert row["cli_path"] is None
        assert row["enabled"] is False
        assert isinstance(row["checked_at"], int) and row["checked_at"] >= int(started) - 1
        assert row["account"] is None or isinstance(row["account"], str)

    by_kind = rows(listing)
    claude, codex = by_kind["claude_code"], by_kind["codex"]
    assert claude["installed"] is True and claude["version"] == "2.1.300"
    assert claude["sign_in_kind"] == "terminal" and claude["can_sign_out"] is False
    assert claude["link_hosts"] == [] and claude["signed_in"] is True
    assert claude["sign_in_method"] == "subscription"
    assert codex["sign_in_kind"] == "device" and codex["can_sign_out"] is True
    assert codex["link_hosts"] == ["auth.openai.com"] and codex["signed_in"] is False
    assert codex["sign_in_method"] is None
    assert by_kind["grok"]["link_hosts"] == ["x.ai", "grok.com"]
    assert all(row["sandbox_blocked"] is False for row in listing["engines"])


def test_the_listing_says_when_codexs_own_sandbox_cannot_start(client, engines, monkeypatch):
    monkeypatch.setattr(discovery.procs, "IS_LINUX", True)
    set_knobs(engines.home, "codex", own_sandbox="blocked")

    by_kind = rows(checked(client))

    assert by_kind["codex"]["sandbox_blocked"] is True
    assert by_kind["claude_code"]["sandbox_blocked"] is False


@pytest.mark.parametrize(
    ("status", "method"),
    [("in", "subscription"), ("api-key", "api_key"), ("api-key-new", "api_key"), ("out", None)],
)
def test_the_listing_says_how_an_engine_is_signed_in(client, engines, status, method):
    set_knobs(engines.home, "codex", status=status)

    codex = rows(checked(client))["codex"]

    assert codex["sign_in_method"] == method
    assert codex["signed_in"] is (method is not None)


def test_the_listing_carries_each_engines_models(client, engines):
    by_kind = rows(checked(client))

    assert by_kind["codex"]["models"] == {
        "source": "cli",
        "default": "gpt-6-luna",
        "options": [
            {"id": "gpt-6-luna", "label": "GPT-6-Luna"},
            {"id": "gpt-5.6-luna", "label": "GPT-5.6-Luna"},
        ],
    }
    assert by_kind["codex"]["models_note"] is None
    claude = by_kind["claude_code"]
    assert claude["models"]["source"] == "openalgo" and claude["models"]["default"] is None
    assert claude["models_note"] is None


def test_a_signed_out_engine_says_why_it_has_no_models(client, engines):
    set_knobs(engines.home, "codex", status="out")

    codex = rows(checked(client))["codex"]

    assert codex["models"] is None
    assert codex["models_note"] == "Sign in to Codex to see its models."


def test_check_again_asks_codex_for_its_models_afresh(client, engines):
    def listings() -> int:
        return sum(1 for call in calls(engines.home, "codex") if call["argv"][:1] == ["app-server"])

    checked(client)
    assert listings() == 1

    status, _ = ask(client, "post", f"{ENGINES}/refresh")
    assert status == 202
    assert wait_until(lambda: not discovery._in_flight, timeout=90)
    assert listings() == 2

    ask(client, "get", ENGINES)
    assert listings() == 2


def test_grok_build_is_unavailable_on_windows(client, monkeypatch, engines):
    monkeypatch.setattr(agent_routes, "current_platform", lambda: "win32")

    grok = rows(checked(client))["grok"]
    status, body = ask(client, "post", f"{ENGINES}/grok/sign-in", {})

    assert grok["available"] is False and grok["can_sign_out"] is False
    windows_grok = (
        "OpenAlgo does not support Grok Build on Windows yet. "
        "On this system OpenAlgo offers Claude Code, Codex, OpenCode, Antigravity"
        " and Grok Build SDK."
    )
    assert grok["unavailable_reason"] == windows_grok
    assert status == 400 and body["message"] == windows_grok
    assert login_calls(engines.home, "grok") == []


def test_inside_docker_the_listing_says_where_commands_run_and_codex_signs_in(
    client, monkeypatch, engines
):
    monkeypatch.setattr(discovery, "in_docker", lambda: True)
    set_knobs(engines.home, "codex", status="out", login="approve")

    listing = checked(client)
    put_status, put_body = ask(
        client, "put", f"{ENGINES}/codex", {"cli_path": str(launcher(engines.bin, "codex"))}
    )
    sign_in_status, sign_in_body = ask(client, "post", f"{ENGINES}/codex/sign-in", {})

    assert listing["docker"] == {"container": "openalgo-web", "volume": "openalgo_home"}
    assert listing["run_as"] is None
    rows = {row["kind"]: row for row in listing["engines"]}
    for kind in ("claude_code", "codex"):
        assert rows[kind]["available"] is True and rows[kind]["unavailable_reason"] is None
    assert put_status == 200, put_body
    assert sign_in_status == 200, sign_in_body
    assert flow_until(client, "codex", ("pending",))["user_code"] == CODEX_CODE
    assert login_calls(engines.home, "codex")
    assert wait_until(lambda: not discovery._in_flight, timeout=90)


@pytest.mark.skipif(not IS_WINDOWS, reason="Windows access lists")
def test_an_engines_folder_windows_will_not_make_private_keeps_only_antigravity_off(
    client, monkeypatch, engines
):
    kept = ("available", "installed", "signed_in", "enabled", "confinement", "reason")
    before = rows(checked(client))

    def denied(path):
        raise OSError(5, "Access is denied")

    monkeypatch.setattr(win_access, "protect", denied)
    monkeypatch.setattr(win_access, "is_this_accounts_alone", lambda access, user: False)
    set_knobs(engines.home, "codex", status="out", login="approve")
    after = rows(checked(client))
    sign_in_status, sign_in_body = ask(client, "post", f"{ENGINES}/codex/sign-in", {})

    assert (
        f"under {procs.scratch_root_path()}, which other accounts"
        in (after["antigravity"]["reason"])
    )
    assert "The other engines are not affected." in after["antigravity"]["reason"]
    assert before["antigravity"]["sign_in_command"] is not None
    assert after["antigravity"]["sign_in_command"] is None
    for kind in ("claude_code", "opencode"):
        assert {key: after[kind][key] for key in kept} == {key: before[kind][key] for key in kept}
    assert after["codex"]["installed"] is True and after["codex"]["available"] is True
    assert sign_in_status == 200, sign_in_body
    assert flow_until(client, "codex", ("pending",))["user_code"] == CODEX_CODE
    assert wait_until(lambda: not discovery._in_flight, timeout=90)


def test_outside_docker_the_listing_names_no_container(client, engines):
    assert checked(client)["docker"] is None


def test_a_version_that_times_out_reads_installed_with_no_version(client, monkeypatch, engines):
    set_knobs(engines.home, "claude", version_mode="slow", sleep=20)
    monkeypatch.setattr(discovery, "VERSION_TIMEOUT_S", 1.0)

    claude = rows(checked(client))["claude_code"]

    assert claude["installed"] is True and claude["version"] is None
    assert_sentence(claude["reason"])


def test_refresh_answers_at_once_and_runs_one_more_at_most(client, engines):
    set_knobs(engines.home, "claude", version_mode="slow", sleep=2)

    started = time.monotonic()
    answers = [ask(client, "post", f"{ENGINES}/refresh") for _ in range(5)]
    elapsed = time.monotonic() - started
    assert wait_until(lambda: not discovery._in_flight, timeout=90)

    assert elapsed < 2
    assert answers == [(202, {"status": "success", "data": {"refreshing": True}})] * 5
    versions = [call for call in calls(engines.home, "claude") if call["argv"] == ["--version"]]
    assert len(versions) == 2


# ---------------------------------------------------------------------------
# The program path override
# ---------------------------------------------------------------------------


def test_a_program_path_is_saved_once_it_answers_as_that_engine(client, engines):
    other = write_launcher(engines.root / "other", "codex", "fake_codex_app_server.py")

    status, body = ask(client, "put", f"{ENGINES}/codex", {"cli_path": f"  {other}  "})

    assert status == 200, body
    assert body["data"]["kind"] == "codex" and body["data"]["cli_path"] == str(other)
    assert body["message"] == f"Codex 0.174.0 found at {other}."
    assert saved_engines()["codex"]["cli_path"] == str(other)

    assert wait_until(lambda: not discovery._in_flight, timeout=90)
    codex = rows(ask(client, "get", ENGINES)[1]["data"])["codex"]
    assert codex["cli_path"] == str(other)
    assert Path(codex["path"]).resolve() == Path(other).resolve()


def _refused_paths(engines) -> list[str]:
    claude_as_codex = write_launcher(engines.root / "imposter", "codex", "fake_claude.py")
    return [
        str(claude_as_codex),
        "npm install -g @openai/codex",
        "codex",
        str(engines.root / "missing" / "codex"),
        str(engines.root),
    ]


def test_another_program_or_a_pasted_line_is_refused_and_nothing_saved(client, engines):
    for path in _refused_paths(engines):
        status, body = ask(client, "put", f"{ENGINES}/codex", {"cli_path": path})

        assert status == 400, path
        assert_sentence(body["message"])
    assert agent_db.engine_settings() == {}


def test_a_program_answering_as_another_is_refused(client, engines):
    set_knobs(engines.home, "codex", version_mode="wrong-program")

    status, body = ask(
        client, "put", f"{ENGINES}/codex", {"cli_path": str(launcher(engines.bin, "codex"))}
    )

    assert status == 400
    assert_sentence(body["message"])
    assert "curl" not in body["message"]
    assert agent_db.engine_settings() == {}


@pytest.mark.parametrize("cleared", [None, "", "   "])
def test_null_or_empty_goes_back_to_the_automatic_search(client, engines, cleared):
    saved = str(launcher(engines.bin, "codex"))
    assert ask(client, "put", f"{ENGINES}/codex", {"cli_path": saved})[0] == 200

    status, body = ask(client, "put", f"{ENGINES}/codex", {"cli_path": cleared})

    assert status == 200
    assert body["message"] == "Codex goes back to the automatic search."
    assert body["data"]["cli_path"] is None
    assert saved_engines()["codex"]["cli_path"] is None


@pytest.mark.parametrize(
    "body,expected",
    [
        ({"enabled": True}, "Run the safety test for Codex first."),
        ({"cli_path": None, "confinement": "confined"}, "Send either the chat switch or"),
        ({"cli_path": None, "enabled": False}, "Send either the chat switch or"),
        ({}, "Nothing to update"),
        ({"cli_path": 5}, "Enter the full path to Codex's program"),
        (["cli_path"], "The request body must be a JSON object"),
    ],
)
def test_only_the_program_path_can_be_saved(client, engines, body, expected):
    status, answer = ask(client, "put", f"{ENGINES}/codex", body)

    assert status == 400
    assert answer["message"].startswith(expected)
    assert agent_db.engine_settings() == {}
    assert calls(engines.home, "codex") == []


# ---------------------------------------------------------------------------
# Device sign-in, end to end against the codex fake
# ---------------------------------------------------------------------------


def test_codex_sign_in_shows_the_page_and_code_then_signs_in(client, engines):
    set_knobs(engines.home, "codex", status="out", login="approve")
    checked(client)

    status, body = ask(client, "post", f"{ENGINES}/codex/sign-in", {})
    assert status == 200, body
    started = body["data"]
    assert set(started) == FLOW_KEYS
    assert started["state"] in ("starting", "pending") and started["flow_id"]

    pending = flow_until(client, "codex", ("pending",))
    assert pending["flow_id"] == started["flow_id"]
    assert pending["verification_url"] == CODEX_PAGE
    assert pending["user_code"] == CODEX_CODE
    assert isinstance(pending["expires_at"], int) and pending["expires_at"] > time.time()
    assert pending["message"] == ""

    approve(engines.home, "codex")
    done = flow_until(client, "codex", ("signed_in", "failed"))
    final = ask(client, "get", f"{ENGINES}/codex/sign-in")
    assert done["state"] == "signed_in" and done["message"] == "Codex is signed in."
    assert done["user_code"] is None and done["verification_url"] is None
    assert CODEX_CODE not in str(final) and CODEX_PAGE not in str(final)

    assert wait_until(lambda: not discovery._in_flight, timeout=90)
    assert rows(ask(client, "get", ENGINES)[1]["data"])["codex"]["signed_in"] is True
    (login,) = login_calls(engines.home, "codex")
    assert not SECRET_NAMES & set(login["env_names"])


def test_a_sign_in_running_is_returned_and_cancel_stops_it(client, engines):
    set_knobs(engines.home, "codex", status="out", login="never-finishes")
    checked(client)

    first = ask(client, "post", f"{ENGINES}/codex/sign-in", {})[1]["data"]
    flow_until(client, "codex", ("pending",))
    again = ask(client, "post", f"{ENGINES}/codex/sign-in", {})[1]["data"]
    status, body = ask(client, "delete", f"{ENGINES}/codex/sign-in")
    repeat = ask(client, "delete", f"{ENGINES}/codex/sign-in")

    assert again["flow_id"] == first["flow_id"] and again["state"] == "pending"
    assert len(login_calls(engines.home, "codex")) == 1
    assert status == 200
    cancelled = body["data"]
    assert cancelled["state"] == "cancelled" and cancelled["message"] == "Sign-in cancelled."
    assert cancelled["user_code"] is None and cancelled["verification_url"] is None
    assert CODEX_CODE not in str(body)
    assert repeat[0] == 200 and repeat[1]["data"]["state"] == "cancelled"


@pytest.mark.parametrize(
    "mode,expected",
    [
        ("declined", "ChatGPT sign-in did not finish."),
        ("old", "This copy of Codex is too old to sign in with a code."),
        ("off-allowlist", "Codex showed a sign-in page that is not one of"),
    ],
)
def test_a_failed_sign_in_says_why_without_repeating_the_clis_output(
    client, engines, mode, expected
):
    set_knobs(engines.home, "codex", status="out", login=mode)
    checked(client)

    assert ask(client, "post", f"{ENGINES}/codex/sign-in", {})[0] == 200
    flow = flow_until(client, "codex", ("signed_in", "failed", "expired", "cancelled"))
    final = ask(client, "get", f"{ENGINES}/codex/sign-in")

    assert flow["state"] == "failed"
    assert flow["message"].startswith(expected)
    assert flow["user_code"] is None and flow["verification_url"] is None
    assert CODEX_CODE not in str(final) and OFF_ALLOWLIST_HOST not in str(final)


def test_sign_in_before_any_check_is_refused_with_a_sentence(client, engines):
    status, body = ask(client, "post", f"{ENGINES}/codex/sign-in", {})

    assert status == 409
    assert body["message"].startswith("OpenAlgo has not checked Codex yet.")
    assert login_calls(engines.home, "codex") == []


def test_no_sign_in_yet_reads_idle(client):
    status, body = ask(client, "get", f"{ENGINES}/codex/sign-in")

    assert status == 200
    assert body["data"] == {
        "kind": "codex",
        "flow_id": None,
        "state": "idle",
        "verification_url": None,
        "user_code": None,
        "expires_at": None,
        "message": "",
    }


def test_claude_code_is_never_signed_in_or_out_from_here(client, engines):
    checked(client)

    sign_in = ask(client, "post", f"{ENGINES}/claude_code/sign-in", {"force": True})
    poll = ask(client, "get", f"{ENGINES}/claude_code/sign-in")
    cancel = ask(client, "delete", f"{ENGINES}/claude_code/sign-in")
    sign_out = ask(client, "post", f"{ENGINES}/claude_code/sign-out")

    assert sign_in[0] == 400
    assert "in a terminal on the machine running OpenAlgo" in sign_in[1]["message"]
    for status, body in (poll, cancel):
        assert status == 200 and body["data"]["state"] == "idle"
        assert body["data"]["flow_id"] is None
    assert sign_out[0] == 400
    assert sign_out[1]["message"].startswith("Sign Claude Code out yourself")
    shell = "PowerShell or Command Prompt" if IS_WINDOWS else "a terminal"
    assert f"in {shell} on the machine running OpenAlgo" in sign_out[1]["message"]
    assert sign_out[1]["message"].endswith(
        " auth logout (Command Prompt)" if IS_WINDOWS else " auth logout"
    )
    claude_argv = [call["argv"] for call in calls(engines.home, "claude")]
    assert ["auth", "login"] not in claude_argv and ["auth", "logout"] not in claude_argv


# ---------------------------------------------------------------------------
# Sign-out, end to end against the codex fake
# ---------------------------------------------------------------------------


def test_codex_sign_out_runs_the_clis_own_sign_out(client, engines):
    checked(client)

    status, body = ask(client, "post", f"{ENGINES}/codex/sign-out")

    assert status == 200, body
    assert set(body["data"]) == SNAPSHOT_KEYS and body["data"]["kind"] == "codex"
    assert ["logout"] in [call["argv"] for call in calls(engines.home, "codex")]
    assert wait_until(lambda: not discovery._in_flight, timeout=90)
    assert rows(ask(client, "get", ENGINES)[1]["data"])["codex"]["signed_in"] is False


def test_a_sign_out_of_a_cli_signed_out_elsewhere_refreshes_the_row(client, engines):
    set_knobs(engines.home, "codex", status="in")
    assert rows(checked(client))["codex"]["signed_in"] is True
    set_knobs(engines.home, "codex", status="out")

    status, body = ask(client, "post", f"{ENGINES}/codex/sign-out")

    assert status == 200, body
    assert ["logout"] not in [call["argv"] for call in calls(engines.home, "codex")]
    assert wait_until(lambda: not discovery._in_flight, timeout=90)
    assert rows(ask(client, "get", ENGINES)[1]["data"])["codex"]["signed_in"] is False


def test_a_sign_out_that_fails_is_a_sentence(client, engines):
    set_knobs(engines.home, "codex", logout="fails")
    checked(client)

    status, body = ask(client, "post", f"{ENGINES}/codex/sign-out")

    assert status == 409
    assert body["message"].startswith("Codex could not remove its sign-in")


# ---------------------------------------------------------------------------
# What the routes do with what the device login hands back
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("operation", ["start", "status", "cancel"])
def test_an_unexpected_failure_is_a_generic_sentence(client, monkeypatch, operation):
    def broken(*_args, **_kwargs):
        raise RuntimeError(f"{CODEX_CODE} {CANARY} {LEAK}")

    monkeypatch.setattr(device_login, operation, broken)
    method = {"start": "post", "status": "get", "cancel": "delete"}[operation]

    status, body = ask(client, method, f"{ENGINES}/codex/sign-in", {})

    assert status == 500
    assert_sentence(body["message"])
    assert "Codex" in body["message"] and CODEX_CODE not in body["message"]


@pytest.mark.parametrize("status_code,expected", [(409, 409), (400, 400), (500, 400)])
def test_a_refusal_carries_the_traders_sentence(client, monkeypatch, status_code, expected):
    def refuse(*_args, **_kwargs):
        raise device_login.SignInRefused("busy", "Codex is busy.", status_code=status_code)

    monkeypatch.setattr(device_login, "start", refuse)

    status, body = ask(client, "post", f"{ENGINES}/codex/sign-in", {})

    assert (status, body["message"]) == (expected, "Codex is busy.")


LIVE = {"kind": "codex", "flow_id": "f1", "state": "pending", "expires_at": 1_900_000_000}


@pytest.mark.parametrize(
    "kind,flow,expected",
    [
        (
            "codex",
            device_login.LoginStatus(
                "codex",
                "signed_in",
                "f1",
                verification_url=CODEX_PAGE,
                user_code=CODEX_CODE,
                message=f"Enter {CODEX_CODE} again.",
            ),
            {"state": "signed_in", "user_code": None, "verification_url": None},
        ),
        (
            "codex",
            {**LIVE, "verification_url": f"https://{OFF_ALLOWLIST_HOST}/codex/device"}
            | {"user_code": CODEX_CODE},
            {"state": "pending", "user_code": None, "verification_url": None},
        ),
        (
            "codex",
            {**LIVE, "verification_url": CODEX_PAGE, "user_code": "not a code"},
            {"state": "pending", "user_code": None, "verification_url": None},
        ),
        (
            "codex",
            {**LIVE, "verification_url": CODEX_PAGE, "user_code": CODEX_CODE, "message": "hi"},
            {"verification_url": CODEX_PAGE, "user_code": CODEX_CODE, "message": ""},
        ),
        (
            "grok",
            {
                **LIVE,
                "kind": "grok",
                "verification_url": "https://accounts.x.ai/device?user_code=AAAA-BBBB",
                "user_code": "WDJB-MJHT",
            },
            {"user_code": None, "verification_url": None},
        ),
        ("codex", {**LIVE, "state": "mystery"}, {"state": "failed", "message": ""}),
        ("codex", {**LIVE, "flow_id": "x" * 500}, {"flow_id": None}),
        ("codex", {**LIVE, "expires_at": float("inf")}, {"expires_at": None}),
        ("codex", {**LIVE, "expires_at": 1_900_000_000.7}, {"expires_at": 1_900_000_000}),
        ("codex", {**LIVE, "state": "failed", "message": "x" * 600}, {"state": "failed"}),
        ("codex", None, {"state": "idle", "flow_id": None}),
    ],
)
def test_a_flow_is_checked_again_before_it_is_sent(client, monkeypatch, kind, flow, expected):
    monkeypatch.setattr(device_login, "status", lambda _kind: flow)

    status, body = ask(client, "get", f"{ENGINES}/{kind}/sign-in")

    assert status == 200
    data = body["data"]
    assert set(data) == FLOW_KEYS and data["kind"] == kind
    for key, value in expected.items():
        assert data[key] == value, key
    if data["state"] not in ("starting", "pending"):
        assert CODEX_CODE not in str(body) and "WDJB-MJHT" not in str(body)
        assert len(data["message"]) <= agent_routes.MAX_SIGN_IN_MESSAGE_CHARS


def test_a_sign_out_result_that_did_not_finish_is_a_409(client, monkeypatch, engines):
    checked(client)
    unfinished = SimpleNamespace(ok=False, message="Codex is still signing out.", finished=False)
    monkeypatch.setattr(device_login, "sign_out", lambda *_a, **_k: unfinished)

    status, body = ask(client, "post", f"{ENGINES}/codex/sign-out")

    assert (status, body["message"]) == (409, "Codex is still signing out.")


# ---------------------------------------------------------------------------
# Remote browsers, models and the store
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "remote_addr,headers,remote",
    [
        ("127.0.0.1", {}, False),
        ("::1", {}, False),
        ("::ffff:127.0.0.1", {}, False),
        ("203.0.113.9", {}, True),
        ("127.0.0.1", {"X-Forwarded-For": "203.0.113.9"}, True),
        ("127.0.0.1", {"Forwarded": "for=203.0.113.9"}, True),
        ("not-an-address", {}, True),
    ],
)
def test_a_browser_is_remote_unless_it_is_on_this_machine(remote_addr, headers, remote):
    with _app().test_request_context(environ_base={"REMOTE_ADDR": remote_addr}, headers=headers):
        assert agent_routes._browser_is_remote() is remote


def test_an_engine_is_never_added_as_a_model(client, monkeypatch):
    def never(*_args, **_kwargs):
        raise AssertionError("an engine model reached the store")

    monkeypatch.setattr(agent_db, "create_model", never)
    monkeypatch.setattr(agent_db, "set_secret", never, raising=False)

    status, body = ask(
        client,
        "post",
        "/agent/api/models",
        {"provider_kind": "engine", "model_id": "codex", "display_name": "Codex"},
    )

    assert status == 400
    assert body["message"] == agent_routes.ENGINE_MODEL_REFUSED


def test_the_store_keeps_one_row_per_engine_and_resets_it_on_a_new_path(store):
    assert agent_db.set_engine_cli_path("codex", None) == (True, None)
    assert agent_db.engine_settings() == {}

    assert agent_db.set_engine_cli_path("codex", " /opt/codex/bin/codex ") == (True, None)
    row = store.query(agent_db.AgEngine).filter_by(kind="codex").one()
    assert row.cli_path == "/opt/codex/bin/codex"
    assert (row.enabled, row.confinement) == (False, "untested")

    row.enabled, row.confinement, row.confined_fingerprint = True, "confined", "abc"
    store.commit()
    assert agent_db.set_engine_cli_path("codex", "/opt/codex/bin/codex") == (True, None)
    assert saved_engines()["codex"]["enabled"] is True

    assert agent_db.set_engine_cli_path("codex", "/usr/local/bin/codex") == (True, None)
    store.expire_all()
    row = store.query(agent_db.AgEngine).filter_by(kind="codex").one()
    assert (row.enabled, row.confinement, row.confined_fingerprint) == (False, "untested", None)

    row.confinement = "something-else"
    store.commit()
    assert saved_engines()["codex"]["confinement"] == "untested"

    assert agent_db.set_engine_cli_path("codex", None) == (True, None)
    assert saved_engines()["codex"]["cli_path"] is None


@pytest.mark.parametrize(
    "kind,path",
    [
        ("Codex", "/opt/codex"),
        ("codex; drop", "/opt/codex"),
        ("codex", ""),
        ("codex", "   "),
        ("codex", "x" * (agent_db.MAX_ENGINE_CLI_PATH_CHARS + 1)),
    ],
)
def test_the_store_refuses_a_bad_kind_or_path(store, kind, path):
    saved, sentence = agent_db.set_engine_cli_path(kind, path)

    assert saved is False
    assert_sentence(sentence)
    assert agent_db.engine_settings() == {}
