"""The device-only instrument facts route, ``GET /chart-sync/api/instrument``.

An OpenScript study on a phone reads its instrument's exchange, time zone,
tick, lot size and session from the same
``services/openscript_instrument_service.get_instrument_facts`` the web's
``/openscript/instrument`` calls. The web route stays session only; devices
get this one, which takes a device token with ``read:charts`` and nothing
else: no Bearer header is a 401 even with a session cookie, a token without
Charts is a 403, and a Remote MCP token is a 401. Like every chart sync reply
to a device it is searched for every credential the server holds before it
leaves, and nothing is served when they cannot be read.

Design: docs/prd/chart-sync.md, "Endpoints", "Instrument facts" and "Rate
limits"; chart-sync-plan.md, task D2.
"""

from __future__ import annotations

import ast
import json
from pathlib import Path

import pytest
from flask import Flask, jsonify

from test.test_device_auth_guard import (
    LAN_DEVICE,
    bearer,
    device_env,  # noqa: F401
    device_token,
    forbid_web_session,
)
from test.test_device_auth_tokens import oauth_store  # noqa: F401
from utils import oauth_tokens
from utils.chart_sync.credentials import Credentials, CredentialsUnavailable

ROOT = Path(__file__).resolve().parents[1]
PATH = "/chart-sync/api/instrument"
API_KEY = "6f1c0d3e9b8a7f6e5d4c3b2a19081726354433221100ffeeddccbbaa99887766"
BROKER_TOKEN = "eyJhbGciOiJIUzI1NiJ9.broker-session-token-0123456789"
CHARTS_REFUSED = (
    "This device was not allowed to read charts. Sign it out and sign it in again with "
    "Charts ticked."
)
FACTS = {
    "symbol": "INFY",
    "contractFound": True,
    "instrument": {
        "exchange": "NSE",
        "timezone": "Asia/Kolkata",
        "tickSize": 0.05,
        "lotSize": 1,
        "instrumentType": "equity",
        "hasVolume": True,
        "hasOpenInterest": False,
    },
    "today": None,
}


@pytest.fixture(autouse=True)
def _env(device_env):  # noqa: F811
    return device_env


@pytest.fixture(autouse=True)
def _limiter_left_as_found():
    from limiter import limiter

    def reset():
        if getattr(limiter, "_storage", None) is not None:
            limiter.reset()

    enabled = limiter.enabled
    reset()
    yield
    reset()
    limiter.enabled = enabled


@pytest.fixture
def held(monkeypatch):
    """The credentials the route reads, as the reader would return them."""
    from blueprints import chart_sync

    state = {"value": Credentials((("api_key", API_KEY), ("broker_token", BROKER_TOKEN)))}

    def read(username):
        assert username == "trader"
        value = state["value"]
        if isinstance(value, Exception):
            raise value
        return value

    monkeypatch.setattr(chart_sync, "account_credentials", read)
    return state


@pytest.fixture
def facts(monkeypatch):
    from blueprints import chart_sync

    calls: list[tuple[str, str]] = []
    answer = {"value": FACTS}

    def get(symbol, exchange):
        calls.append((symbol, exchange))
        value = answer["value"]
        if isinstance(value, Exception):
            raise value
        return json.loads(json.dumps(value))

    monkeypatch.setattr(chart_sync, "get_instrument_facts", get)
    answer["calls"] = calls
    return answer


def _app(*, rate_limits: bool = False) -> Flask:
    from blueprints.chart_sync import chart_sync_bp
    from limiter import limiter

    app = Flask(__name__)
    app.config["TESTING"] = True
    app.secret_key = "instrument-route-tests"
    app.config["RATELIMIT_ENABLED"] = rate_limits
    limiter.init_app(app)
    app.register_blueprint(chart_sync_bp)

    @app.errorhandler(404)
    def app_not_found(error):
        return jsonify({"status": "error", "message": "Not found"}), 404

    return app


@pytest.fixture
def app():
    return _app()


def _get(client, query="?symbol=INFY&exchange=NSE", **kwargs):
    kwargs.setdefault("environ_base", {"REMOTE_ADDR": LAN_DEVICE})
    headers = {"Accept": "application/json", **kwargs.pop("headers", {})}
    return client.get(PATH + query, headers=headers, **kwargs)


def _charts_token(scopes=("read:market", "read:charts")):
    token, _device_id = device_token(scopes)
    return token


# --- answered ---------------------------------------------------------------------


def test_a_device_with_charts_gets_the_facts_the_web_route_would(app, held, facts, monkeypatch):
    touched = forbid_web_session(monkeypatch, app)

    response = _get(app.test_client(), headers=bearer(_charts_token()))

    assert response.status_code == 200, response.get_json()
    assert response.get_json() == {"status": "success", **FACTS}
    assert facts["calls"] == [("INFY", "NSE")]
    assert response.headers["Cache-Control"] == "private, no-cache"
    assert response.headers["X-Content-Type-Options"] == "nosniff"
    assert "Authorization" in response.headers["Vary"]
    assert "Set-Cookie" not in response.headers
    # Decided by the token alone: no web session check and no session read.
    assert touched == []


def test_the_exchange_is_read_in_capitals_and_the_symbol_trimmed(app, held, facts):
    response = _get(
        app.test_client(), "?symbol=%20INFY%20&exchange=nse", headers=bearer(_charts_token())
    )

    assert response.status_code == 200
    assert facts["calls"] == [("INFY", "NSE")]


@pytest.mark.parametrize(
    "query, sentence",
    [
        ("?exchange=NSE", "Pick a symbol from the search to read its details."),
        (
            "?symbol=" + "X" * 65 + "&exchange=NSE",
            "Pick a symbol from the search to read its details.",
        ),
        (
            "?symbol=INFY&exchange=nse!",
            "Pick the symbol again from the search, so its exchange comes with it.",
        ),
        ("?symbol=INFY", "Pick the symbol again from the search, so its exchange comes with it."),
    ],
)
def test_a_bad_symbol_or_exchange_is_a_json_400(app, held, facts, query, sentence):
    response = _get(app.test_client(), query, headers=bearer(_charts_token()))

    assert response.status_code == 400
    assert response.get_json() == {"status": "error", "message": sentence, "reason": "malformed"}
    assert facts["calls"] == []


def test_the_rules_for_a_symbol_and_an_exchange_are_the_web_routes(app):
    """Copied from blueprints/openscript.py, so a service never imports a blueprint; pinned equal."""
    from blueprints import chart_sync

    tree = ast.parse((ROOT / "blueprints" / "openscript.py").read_text(encoding="utf-8"))
    values = {
        node.targets[0].id: node.value
        for node in tree.body
        if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name)
    }
    assert values["_EXCHANGE_CODE"].args[0].value == chart_sync.EXCHANGE_CODE.pattern
    assert values["_MAX_SYMBOL_LENGTH"].value == chart_sync.MAX_SYMBOL_LENGTH


def test_a_failure_is_a_json_500_that_echoes_nothing(app, held, facts, monkeypatch):
    from blueprints import chart_sync

    logged: list[str] = []
    monkeypatch.setattr(chart_sync.logger, "exception", lambda message, *a: logged.append(message))
    facts["value"] = RuntimeError("master contract locked")

    response = _get(
        app.test_client(), "?symbol=WEIRD1&exchange=NSE", headers=bearer(_charts_token())
    )

    assert response.status_code == 500
    payload = response.get_json()
    assert payload == {
        "status": "error",
        "message": "The chart setup could not be saved or read. Try again in a minute.",
    }
    assert "WEIRD1" not in response.get_data(as_text=True)
    assert len(logged) == 1


# --- the secrets check -------------------------------------------------------------


def test_nothing_is_served_while_the_credentials_cannot_be_read(app, held, facts):
    held["value"] = CredentialsUnavailable()

    response = _get(app.test_client(), headers=bearer(_charts_token()))

    assert response.status_code == 503
    assert response.get_json() == {
        "status": "error",
        "message": (
            "Chart sync is paused: a saved key or token could not be read. "
            "Generate the API key again or log in to the broker again."
        ),
        "reason": "check_unavailable",
    }
    assert facts["calls"] == []


@pytest.mark.parametrize("planted", [API_KEY, BROKER_TOKEN, json.dumps(BROKER_TOKEN)[1:-1]])
def test_a_reply_holding_a_credential_is_never_sent(app, held, facts, planted):
    facts["value"] = {**FACTS, "instrument": {**FACTS["instrument"], "note": planted}}

    response = _get(app.test_client(), headers=bearer(_charts_token()))

    assert response.status_code == 503
    assert response.get_json()["reason"] == "check_unavailable"
    text = response.get_data(as_text=True)
    assert API_KEY not in text and BROKER_TOKEN not in text


def test_a_symbol_that_is_a_credential_is_not_echoed_back(app, held, facts):
    facts["value"] = {**FACTS, "symbol": API_KEY}

    response = _get(
        app.test_client(), f"?symbol={API_KEY}&exchange=NSE", headers=bearer(_charts_token())
    )

    assert response.status_code == 503
    assert API_KEY not in response.get_data(as_text=True)


# --- refused -----------------------------------------------------------------------


def test_a_device_without_charts_is_refused_with_the_scope_named(app, held, facts):
    response = _get(app.test_client(), headers=bearer(_charts_token(("read:market",))))

    assert response.status_code == 403
    payload = response.get_json()
    assert payload["error"] == "insufficient_scope"
    assert payload["message"] == CHARTS_REFUSED
    assert 'scope="read:charts"' in response.headers["WWW-Authenticate"]
    assert facts["calls"] == []


def test_a_session_cookie_alone_is_refused(app, held, facts):
    client = app.test_client()
    with client.session_transaction() as cookie:
        cookie.update({"user": "trader", "logged_in": True})

    response = _get(client)

    assert response.status_code == 401
    assert response.get_json()["error"] == "invalid_request"
    assert "Bearer" in response.headers["WWW-Authenticate"]
    assert facts["calls"] == []


def test_no_sign_in_at_all_is_a_401(app, held, facts):
    for headers in ({}, {"X-API-KEY": API_KEY}):
        response = _get(
            app.test_client(), f"?symbol=INFY&exchange=NSE&apikey={API_KEY}", headers=headers
        )
        assert response.status_code == 401
    assert facts["calls"] == []


def test_a_remote_mcp_token_is_refused(app, held, facts):
    mcp_token, _, _ = oauth_tokens.issue_access_token(
        user_id=1, client_id="claude", scope="read:market read:account"
    )

    response = _get(app.test_client(), headers=bearer(mcp_token))

    assert response.status_code == 401
    assert response.get_json()["error"] == "invalid_token"
    assert facts["calls"] == []


def test_a_signed_out_device_is_refused(app, held, facts):
    from services import device_auth_service as svc

    token, device_id = device_token(("read:charts",))
    assert svc.sign_out(device_id, reason="test")

    response = _get(app.test_client(), headers=bearer(token))

    assert response.status_code == 401
    assert facts["calls"] == []


def test_the_121st_request_of_one_device_in_a_minute_is_a_json_429(held, facts):
    app = _app(rate_limits=True)
    client = app.test_client()
    first = bearer(_charts_token())
    second = bearer(_charts_token())

    statuses = [_get(client, headers=first).status_code for _ in range(120)]
    response = _get(client, headers=first)

    assert statuses == [200] * 120
    assert response.status_code == 429
    assert response.get_json()["reason"] == "rate_limited"
    assert _get(client, headers=second).status_code == 200


# --- the web route is unchanged ----------------------------------------------------


def test_the_web_route_stays_session_only():
    tree = ast.parse((ROOT / "blueprints" / "openscript.py").read_text(encoding="utf-8"))
    view = next(
        node
        for node in tree.body
        if isinstance(node, ast.FunctionDef) and node.name == "instrument"
    )
    decorators = [ast.unparse(d) for d in view.decorator_list]
    assert decorators == [
        "openscript_bp.route('/instrument', methods=['GET'])",
        "check_session_validity",
    ]
