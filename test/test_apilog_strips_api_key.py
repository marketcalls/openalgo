"""The API key never reaches the order logs (M-2).

Four endpoints (analyzer, openposition, orderstatus, margin) pass the raw
request body to ``database.apilog_db.async_log_order`` on validation errors
and exceptions. ``async_log_order`` drops ``apikey`` and ``api_key`` itself, for
every caller, so neither an API-key client's key nor the key the device gate
substitutes is ever stored.

Design: docs/prd/device-auth.md, "Identity for the existing services".
"""

import json

import pytest
from flask import Flask
from sqlalchemy.orm import scoped_session, sessionmaker

from database import apilog_db
from database.engine_factory import create_db_engine

SECRET = "0123456789abcdef-secret-api-key-value"


@pytest.fixture
def order_logs(monkeypatch, tmp_path):
    """order_logs on a scratch file, written inline instead of on the executor."""
    engine = create_db_engine(f"sqlite:///{(tmp_path / 'logs.db').as_posix()}")
    session = scoped_session(sessionmaker(autocommit=False, autoflush=False, bind=engine))
    apilog_db.Base.metadata.create_all(engine)
    monkeypatch.setattr(apilog_db, "db_session", session)
    monkeypatch.setattr(
        apilog_db.executor, "submit", lambda fn, *a, **k: fn(*a, **k), raising=False
    )

    def rows():
        found = session.query(apilog_db.OrderLog).order_by(apilog_db.OrderLog.id).all()
        out = [(r.api_type, json.loads(r.request_data), r.response_data) for r in found]
        session.remove()
        return out

    yield rows
    session.remove()
    engine.dispose()


@pytest.mark.parametrize("field", ["apikey", "api_key"])
def test_a_logged_request_keeps_everything_but_the_key(order_logs, field):
    apilog_db.async_log_order("placeorder", {field: SECRET, "symbol": "SBIN"}, {"status": "ok"})
    [(api_type, request_data, response_data)] = order_logs()
    assert api_type == "placeorder"
    assert request_data == {"symbol": "SBIN"}
    assert SECRET not in response_data


def test_both_spellings_are_dropped_together(order_logs):
    apilog_db.async_log_order("margin", {"apikey": SECRET, "api_key": SECRET, "a": 1}, {})
    [(_, request_data, _)] = order_logs()
    assert request_data == {"a": 1}


def test_the_callers_dict_is_unchanged(order_logs):
    data = {"apikey": SECRET, "api_key": SECRET, "symbol": "SBIN"}
    before = dict(data)
    apilog_db.async_log_order("placeorder", data, {"status": "ok"})
    assert data == before


def test_a_body_that_is_not_an_object_is_stored_as_it_was(order_logs):
    apilog_db.async_log_order("margin", [1, 2], {})
    apilog_db.async_log_order("margin", None, {})
    assert [row[1] for row in order_logs()] == [[1, 2], None]


@pytest.fixture
def api_client(order_logs):
    from limiter import limiter
    from restx_api import api_v1_bp

    enabled = limiter.enabled
    app = Flask(__name__)
    app.config["TESTING"] = True
    app.config["RATELIMIT_ENABLED"] = False
    limiter.init_app(app)
    app.register_blueprint(api_v1_bp)
    yield app.test_client()
    limiter.enabled = enabled


@pytest.mark.parametrize(
    "path,api_type",
    [
        ("/api/v1/analyzer", "analyzer_status"),
        ("/api/v1/openposition", "openposition"),
        ("/api/v1/orderstatus", "orderstatus"),
        ("/api/v1/margin", "margin"),
    ],
)
def test_endpoints_that_log_the_raw_body_store_no_key(api_client, order_logs, path, api_type):
    resp = api_client.post(path, json={"apikey": SECRET, "not_a_field": "x"})
    assert resp.status_code == 400
    assert SECRET not in resp.get_data(as_text=True)
    rows = order_logs()
    assert rows, "the endpoint logged nothing"
    for logged_type, request_data, response_data in rows:
        assert logged_type == api_type
        assert "apikey" not in request_data
        assert SECRET not in json.dumps(request_data)
        assert SECRET not in response_data
        assert request_data.get("not_a_field") == "x"
