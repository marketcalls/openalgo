"""The web's save and summary routes, and errors in the API's shape.

``PUT /chart-sync/api/state`` and ``GET /chart-sync/api/summary`` take the
signed-in session and the app's global CSRF protection, and never read the
``Authorization`` header (a reverse proxy may add one). The PUT reads the
account's credentials first and answers 503 ``check_unavailable`` when they
cannot be read, so nothing unchecked is stored. Every refusal is JSON in the
API's shape with a sentence a trader can read; nothing redirects, and a view's
own 404 never reaches the app's 404 tracker.
"""

from __future__ import annotations

import ast
import io
import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
import pytz
from cryptography.fernet import Fernet
from flask import Flask, jsonify
from itsdangerous import URLSafeTimedSerializer
from sqlalchemy import select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import scoped_session, sessionmaker
from werkzeug.exceptions import NotFound

import database.alert_channels_db as alert_channels_db
import database.auth_db as auth_db
import database.broker_keys_db as broker_keys_db
import database.telegram_db as telegram_db
import utils.session as session_utils
from database.engine_factory import create_db_engine

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "test" / "fixtures" / "chart_sync"
USER = "trader"
API_KEY = "6f1c0d3e9b8a7f6e5d4c3b2a19081726354433221100ffeeddccbbaa99887766"
SECRET_KEY = "chart-sync-route-tests"


@pytest.fixture(autouse=True)
def _limiter_left_as_found():
    """The shared limiter: no counts carried between tests, and its switch put back."""
    from limiter import limiter

    def reset():
        # No storage until the limiter has been given an app.
        if getattr(limiter, "_storage", None) is not None:
            limiter.reset()

    enabled = limiter.enabled
    reset()
    yield
    reset()
    limiter.enabled = enabled


@pytest.fixture
def store(tmp_path, monkeypatch):
    """The chart setup tables and every table the credential reader reads."""
    from database import chart_sync_db
    from services import chart_sync_service

    engine = create_db_engine(f"sqlite:///{(tmp_path / 'openalgo.db').as_posix()}")
    session = scoped_session(sessionmaker(autocommit=False, autoflush=False, bind=engine))
    monkeypatch.setattr(chart_sync_db, "engine", engine)
    monkeypatch.setattr(chart_sync_db, "db_session", session)
    chart_sync_service._unavailable_log.clear()
    chart_sync_db.init_db()
    for module in (auth_db, broker_keys_db, telegram_db, alert_channels_db):
        monkeypatch.setattr(module, "engine", engine)
    auth_db.ApiKeys.__table__.create(engine)
    auth_db.Auth.__table__.create(engine)
    broker_keys_db.BrokerKey.__table__.create(engine)
    telegram_db.BotConfig.__table__.create(engine)
    alert_channels_db.AlertChannelRow.__table__.create(engine)
    for name in ("BROKER_API_KEY", "BROKER_API_SECRET", "APP_KEY", "API_KEY_PEPPER"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(session_utils, "is_session_expiry_disabled", lambda: True)
    monkeypatch.setattr(auth_db, "get_sessions_revoked_at", lambda username: None)
    monkeypatch.setattr(auth_db, "get_pre_broker_revoked_at", lambda username: None)
    yield chart_sync_db
    session.remove()
    engine.dispose()


def _app(*, csrf: bool = False, rate_limits: bool = False) -> Flask:
    from blueprints.chart_sync import chart_sync_bp
    from limiter import limiter

    app = Flask(__name__)
    app.secret_key = SECRET_KEY
    app.config["WTF_CSRF_ENABLED"] = csrf
    app.config["RATELIMIT_ENABLED"] = rate_limits
    limiter.init_app(app)
    if csrf:
        from flask_wtf.csrf import CSRFProtect

        CSRFProtect(app)
    app.register_blueprint(chart_sync_bp)

    @app.errorhandler(404)
    def app_not_found(error):
        # Stands in for app.py's handler, which counts the 404 against the
        # visitor's address before it answers.
        from database.traffic_db import Error404Tracker

        Error404Tracker.track_404("203.0.113.9", "/x")
        return jsonify({"status": "error", "message": "Not found"}), 404

    return app


def _sign_in(client) -> None:
    stamp = datetime.now(pytz.timezone("Asia/Kolkata")).isoformat()
    with client.session_transaction() as cookie:
        cookie.update({"user": USER, "logged_in": True, "login_time": stamp, "auth_at": stamp})


def _client(**kwargs):
    client = _app(**kwargs).test_client()
    _sign_in(client)
    return client


def _fixture_bytes(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()


def _put(client, data: bytes | None = None, **kwargs):
    headers = {"Content-Type": "application/json", **kwargs.pop("headers", {})}
    if data is None:
        data = _fixture_bytes("put_first_run.json")
    return client.put("/chart-sync/api/state", data=data, headers=headers, **kwargs)


def _stored(db) -> list:
    with db.engine.connect() as conn:
        return conn.execute(select(db.ChartSyncDrawing.instrument)).all()


def _error_shape(response, status: int, reason: str | None) -> dict:
    assert response.status_code == status
    assert response.mimetype == "application/json"
    payload = response.get_json()
    assert payload["status"] == "error"
    assert payload["message"].endswith(".") and payload["message"][0].isupper()
    assert payload.get("reason") == reason
    return payload


def test_a_signed_in_save_stores_and_answers_per_part(store):
    client = _client()

    response = _put(client)

    assert response.status_code == 200
    payload = response.get_json()
    assert payload["status"] == "success"
    data = payload["data"]
    assert data["revision"] == 1
    assert len(data["store_id"]) == 16
    assert data["saved_at"].endswith("Z")
    assert data["workspace"] == "taken"
    assert sorted(map(tuple, data["taken"])) == [
        ("grid", "p0", "NSE:INFY"),
        ("grid", "p0", "NSE_INDEX:NIFTY"),
        ("grid", "p1", "NSE:M%26M"),
    ]
    assert data["devices_reading"] is False
    assert data["removed_private"] == 0 and data["removed_credentials"] == 0
    assert len(_stored(store)) == 3
    for header in response.headers.getlist("Set-Cookie"):
        assert header.startswith("session="), header


def test_the_summary_returns_the_stores_identity(store):
    client = _client()
    saved = _put(client).get_json()["data"]

    response = client.get("/chart-sync/api/summary", headers={"Accept": "application/json"})

    assert response.status_code == 200
    data = response.get_json()["data"]
    assert data["store_id"] == saved["store_id"]
    assert data["revision"] == 1
    assert data["saved_at"] == saved["saved_at"]
    assert data["writer_id"] == "q2Jx0bE1n9wYxk3a"
    assert data["devices_reading"] is False
    assert data["pruned_contexts"] == {}
    for header in response.headers.getlist("Set-Cookie"):
        assert header.startswith("session="), header


def test_without_a_session_both_routes_are_a_json_401(store):
    client = _app().test_client()

    put = _put(client)
    summary = client.get("/chart-sync/api/summary", headers={"Accept": "application/json"})

    for response in (put, summary):
        assert response.status_code == 401
        assert response.get_json()["error"] == "session_expired"
    assert _stored(store) == []


def test_an_authorization_header_is_neither_read_nor_refused(store, monkeypatch):
    from database.traffic_db import InvalidAPIKeyTracker

    monkeypatch.setattr(
        InvalidAPIKeyTracker,
        "track_invalid_api_key",
        lambda *a, **k: pytest.fail("the header was treated as an API key"),
    )
    client = _client()

    response = _put(client, headers={"Authorization": "Bearer junk"})

    assert response.status_code == 200
    assert len(_stored(store)) == 3

    # A Bearer header alone is no session: refused by the session check.
    stranger = _app().test_client()
    response = _put(
        stranger,
        data=json.dumps(
            {
                "mode": "replace",
                "writer": "q2Jx0bE1n9wYxk3a",
                "library": "2.7.5",
                "drawings": {"grid": {"p9": {"NSE:X": {"version": 2, "drawings": []}}}},
            }
        ).encode(),
        headers={"Authorization": "Bearer junk"},
    )
    assert response.status_code == 401
    assert len(_stored(store)) == 3


def _csrf_token(client) -> str:
    raw = "a" * 40
    with client.session_transaction() as cookie:
        cookie["csrf_token"] = raw
    return URLSafeTimedSerializer(SECRET_KEY, salt="wtf-csrf-token").dumps(raw)


def test_a_missing_or_expired_csrf_token_is_a_json_400_with_reason_csrf(store):
    client = _client(csrf=True)

    missing = _put(client)
    expired = _put(client, headers={"X-CSRFToken": "not-a-token"})

    for response in (missing, expired):
        payload = _error_shape(response, 400, "csrf")
        assert payload["message"] == (
            "Your session's form token expired. The chart setup will be saved again in a moment."
        )
        assert "error" not in payload  # not the app handler's shape
    assert _stored(store) == []

    ok = _put(client, headers={"X-CSRFToken": _csrf_token(client)})
    assert ok.status_code == 200


class _Unreadable(io.RawIOBase):
    def readable(self):
        return True

    def readinto(self, buffer):
        raise AssertionError("the body was read")


def test_a_body_over_a_mebibyte_is_a_413_before_it_is_read(store):
    client = _client()

    response = client.put(
        "/chart-sync/api/state",
        headers={"Content-Type": "application/json"},
        environ_overrides={"wsgi.input": _Unreadable(), "CONTENT_LENGTH": str(1_048_577)},
    )

    payload = _error_shape(response, 413, "request_too_large")
    assert payload["message"] == (
        "This change is too large to save at once. It will be saved in parts."
    )


def test_a_body_without_a_length_is_read_to_a_mebibyte_and_one_byte(store):
    client = _client()
    body = io.BytesIO(b" " * 1_048_577)

    response = client.put(
        "/chart-sync/api/state",
        headers={"Content-Type": "application/json"},
        environ_overrides={
            "wsgi.input": body,
            "wsgi.input_terminated": True,
            "CONTENT_LENGTH": "",
        },
    )

    _error_shape(response, 413, "request_too_large")
    assert body.tell() <= 1_048_577


def test_more_than_a_thousand_entries_is_a_413(store):
    body = {
        "mode": "replace",
        "writer": "q2Jx0bE1n9wYxk3a",
        "library": "2.7.5",
        "drawings": {"grid": {"p0": {f"NSE:S{i}": None for i in range(1_001)}}},
    }
    response = _put(_client(), data=json.dumps(body).encode())
    _error_shape(response, 413, "request_too_large")


def test_a_malformed_envelope_is_a_json_400_malformed(store):
    response = _put(_client(), data=b'{"mode": "merge"}')

    payload = _error_shape(response, 400, "malformed")
    assert payload["message"] == "The chart setup could not be read. Reload the page and try again."


def test_one_bad_entry_is_skipped_and_the_rest_stores(store):
    body = json.loads(_fixture_bytes("put_first_run.json"))
    body["drawings"]["grid"]["p0"]["NSE:V4"] = {"version": 4, "drawings": []}

    response = _put(_client(), data=json.dumps(body).encode())

    assert response.status_code == 200
    assert response.get_json()["data"]["skipped"] == [
        {"context": "grid", "pane": "p0", "instrument": "NSE:V4", "reason": "unsupported_version"}
    ]
    assert len(_stored(store)) == 3


def _foreign(value: str) -> str:
    return Fernet(Fernet.generate_key()).encrypt(value.encode()).decode()


def test_credentials_that_cannot_be_read_pause_the_save(store, monkeypatch):
    from blueprints import chart_sync
    from utils.chart_sync import credentials

    warnings: list[str] = []
    monkeypatch.setattr(chart_sync.logger, "warning", lambda message, *a: warnings.append(message))
    chart_sync._paused_log.clear()
    client = _client()

    # A value that does not decrypt (a pepper or salt changed).
    with store.engine.begin() as conn:
        conn.execute(
            auth_db.ApiKeys.__table__.insert().values(
                user_id=USER, api_key_hash="h", api_key_encrypted=_foreign(API_KEY)
            )
        )
    undecryptable = _put(client)

    # A database error.
    with store.engine.begin() as conn:
        conn.execute(auth_db.ApiKeys.__table__.delete())

    def broken(*args, **kwargs):
        raise OperationalError("SELECT ...", {}, Exception("disk I/O error"))

    monkeypatch.setattr(credentials, "_rows", broken)
    database_error = _put(client)

    for response in (undecryptable, database_error):
        payload = _error_shape(response, 503, "check_unavailable")
        assert payload["message"] == (
            "Chart sync is paused: a saved key or token could not be read. "
            "Generate the API key again or log in to the broker again."
        )
    assert _stored(store) == []
    assert store.read_head(USER) is None
    # One warning per hour, in a trader's words, never a value.
    assert len(warnings) == 1
    assert API_KEY not in warnings[0]
    assert "Chart sync is paused" in warnings[0]


def test_a_credential_in_the_body_is_removed_and_logged_as_a_count(store, monkeypatch):
    from blueprints import chart_sync

    with store.engine.begin() as conn:
        conn.execute(
            auth_db.ApiKeys.__table__.insert().values(
                user_id=USER, api_key_hash="h", api_key_encrypted=auth_db.encrypt_token(API_KEY)
            )
        )
    warnings: list[str] = []
    monkeypatch.setattr(chart_sync.logger, "warning", lambda message, *a: warnings.append(message))
    body = json.loads(_fixture_bytes("put_first_run.json"))
    body["workspace"]["panes"][0]["settings"]["feed"] = f"https://x/?apikey={API_KEY}"
    body["workspace"]["panes"][0]["settings"]["botToken"] = "123:abc"

    response = _put(_client(), data=json.dumps(body).encode())

    assert response.status_code == 200
    data = response.get_json()["data"]
    assert data["removed_private"] == 1
    assert data["removed_credentials"] == 1
    head = store.read_head(USER, with_texts=True)
    assert API_KEY not in head.workspace and "botToken" not in head.workspace
    assert len(warnings) == 1
    assert "1" in warnings[0] and API_KEY not in warnings[0] and "123:abc" not in warnings[0]


def test_missing_tables_are_a_json_503_logged_once(store, monkeypatch):
    from services import chart_sync_service

    warnings: list[str] = []
    monkeypatch.setattr(
        chart_sync_service.logger, "warning", lambda message, *a: warnings.append(message)
    )
    with store.engine.begin() as conn:
        conn.exec_driver_sql("DROP TABLE chart_sync_drawings")
        conn.exec_driver_sql("DROP TABLE chart_sync_state")
    client = _client()

    responses = [
        _put(client),
        _put(client),
        client.get("/chart-sync/api/summary", headers={"Accept": "application/json"}),
    ]

    for response in responses:
        payload = _error_shape(response, 503, "unavailable")
        assert payload["message"] == (
            "Chart setup cannot be saved yet. Restart OpenAlgo to finish its update."
        )
    assert len(warnings) == 1


def test_the_sixty_first_save_in_a_minute_is_a_json_429(store):
    client = _client(rate_limits=True)

    statuses = [_put(client).status_code for _ in range(60)]
    response = _put(client)

    assert statuses == [200] * 60
    payload = _error_shape(response, 429, "rate_limited")
    assert payload["message"] == "Too many chart setup requests. Try again in a minute."
    assert "Location" not in response.headers

    # Another account has its own budget.
    other = _app(rate_limits=True).test_client()
    stamp = datetime.now(pytz.timezone("Asia/Kolkata")).isoformat()
    with other.session_transaction() as cookie:
        cookie.update({"user": "other", "logged_in": True, "login_time": stamp, "auth_at": stamp})
    assert _put(other).status_code == 200


def test_the_thirty_first_summary_in_a_minute_is_a_json_429(store):
    client = _client(rate_limits=True)
    headers = {"Accept": "application/json"}

    statuses = [
        client.get("/chart-sync/api/summary", headers=headers).status_code for _ in range(30)
    ]
    response = client.get("/chart-sync/api/summary", headers=headers)

    assert statuses == [200] * 30
    _error_shape(response, 429, "rate_limited")


def test_a_failure_is_a_json_500_after_the_exception_is_logged(store, monkeypatch):
    from blueprints import chart_sync
    from services import chart_sync_service

    logged: list[str] = []
    monkeypatch.setattr(chart_sync.logger, "exception", lambda message, *a: logged.append(message))
    monkeypatch.setattr(
        chart_sync_service, "save", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom"))
    )
    monkeypatch.setattr(
        chart_sync_service, "summary", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom"))
    )
    client = _client()

    for response in (
        _put(client),
        client.get("/chart-sync/api/summary", headers={"Accept": "application/json"}),
    ):
        payload = _error_shape(response, 500, None)
        assert payload["message"] == (
            "The chart setup could not be saved or read. Try again in a minute."
        )
        assert "Location" not in response.headers
        assert "boom" not in payload["message"]
    assert len(logged) == 2


def test_a_views_own_404_is_json_and_never_counted(store, monkeypatch):
    from database.traffic_db import Error404Tracker
    from services import chart_sync_service

    monkeypatch.setattr(
        Error404Tracker, "track_404", lambda *a, **k: pytest.fail("a view's 404 was counted")
    )
    monkeypatch.setattr(
        chart_sync_service, "summary", lambda *a, **k: (_ for _ in ()).throw(NotFound())
    )

    response = _client().get("/chart-sync/api/summary", headers={"Accept": "application/json"})

    _error_shape(response, 404, "not_found")


def test_the_blueprint_answers_every_error_status_it_owns_in_the_apis_shape():
    from blueprints.chart_sync import chart_sync_bp

    handled = set(chart_sync_bp.error_handler_spec[None])
    assert {400, 404, 405, 413, 429, 500, 503} <= handled


def test_the_routes_are_the_designs(store):
    from blueprints.chart_sync import chart_sync_bp

    app = _app()
    # The save and the read share a path, each with its own view.
    rules: dict[str, list[str]] = {}
    for rule in app.url_map.iter_rules():
        if rule.endpoint.startswith(f"{chart_sync_bp.name}."):
            methods = rules.setdefault(rule.rule, [])
            methods.extend(rule.methods - {"HEAD", "OPTIONS"})
            methods.sort()
    assert rules == {
        "/chart-sync/api/state": ["GET", "PUT"],
        "/chart-sync/api/summary": ["GET"],
        "/chart-sync/api/modules/<sha256>": ["GET"],
        "/chart-sync/api/instrument": ["GET"],
    }


def test_app_py_registers_the_blueprint_and_answers_its_404s_in_json():
    tree = ast.parse((ROOT / "app.py").read_text(encoding="utf-8"))
    imports = [
        (node.module, alias.name)
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom)
        for alias in node.names
    ]
    assert ("blueprints.chart_sync", "chart_sync_bp") in imports
    registered = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and getattr(node.func, "attr", None) == "register_blueprint"
        and node.args
        and getattr(node.args[0], "id", None) == "chart_sync_bp"
    ]
    assert len(registered) == 1

    handler = next(
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.FunctionDef) and node.name == "not_found_error"
    )
    namespaces = [
        node
        for node in ast.walk(handler)
        if isinstance(node, ast.Tuple)
        and any(isinstance(e, ast.Constant) and e.value == "/api/" for e in node.elts)
    ]
    assert len(namespaces) == 1
    values = [e.value for e in namespaces[0].elts]
    assert values == ["/api/", "/flow/api/", "/flow/webhook/", "/chart-sync/api/"]


def test_no_message_names_a_code_a_field_or_an_exception():
    import re

    from blueprints import chart_sync

    for name in dir(chart_sync):
        if not name.endswith("_MESSAGE"):
            continue
        message = getattr(chart_sync, name)
        assert message.endswith("."), name
        assert not re.search(r"\b[1-5]\d\d\b", message), name
        assert not re.search(r"Error|Exception|JSON|CSRF|[{}_\[\]]", message), name


def test_the_save_never_starts_a_thread_or_an_event_loop():
    source = (ROOT / "blueprints" / "chart_sync.py").read_text(encoding="utf-8")
    service = (ROOT / "services" / "chart_sync_service.py").read_text(encoding="utf-8")
    for text in (source, service):
        assert "asyncio" not in text
        assert "Thread(" not in text and "Executor" not in text


def test_now_is_server_time_in_the_reply(store):
    before = datetime.now(UTC).replace(tzinfo=None, microsecond=0)
    data = _put(_client()).get_json()["data"]
    saved = datetime.strptime(data["saved_at"], "%Y-%m-%dT%H:%M:%SZ")
    assert saved >= before
