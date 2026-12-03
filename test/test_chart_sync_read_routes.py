"""Reading the chart setup and its modules: the web session, or a device with Charts.

``GET /chart-sync/api/state`` and ``GET /chart-sync/api/modules/<sha256>`` take
``session_or_device("read:charts")`` from device sign-in's guard: a request
with a Bearer header is decided by the token alone (no web session check, no
read of the session), one without goes through ``check_session_validity``
exactly as the web's other chart sync routes do. Each reads every credential
the server holds first and serves nothing while they cannot be read.

**Custom JavaScript indicators are not offered to devices in this release**
(owner decision, OpenAlgo 2.0.3.7 with app 0.2.0): a device's manifest has no
``indicators``, lists each one the listing would offer in ``skipped`` as
``not_on_devices``, and the module route answers a device asking for one with
a JSON 404. OpenScript sources, built-ins, settings and drawings sync as
designed; the web session keeps the full listing.

Design: docs/prd/chart-sync.md, "Device read API", "Modules for devices" and
"Security"; chart-sync-plan.md, task D1.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import re
from datetime import datetime
from pathlib import Path

import pytest
import pytz
from flask import Flask, jsonify
from sqlalchemy import update
from sqlalchemy.orm import scoped_session, sessionmaker

import database.alert_channels_db as alert_channels_db
import database.auth_db as auth_db
import database.broker_keys_db as broker_keys_db
import database.telegram_db as telegram_db
import services.chart_sync_modules as modules
import utils.session as session_utils
from database.engine_factory import create_db_engine
from test.test_device_auth_guard import (
    LAN_DEVICE,
    bearer,
    device_env,  # noqa: F401
    device_token,
    forbid_web_session,
)
from test.test_device_auth_tokens import oauth_store  # noqa: F401
from utils import oauth_tokens
from utils.chart_sync.document import SCRUB_VERSION, parse_save_request, sha256_hex

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "test" / "fixtures" / "chart_sync"
USER = "trader"
STATE = "/chart-sync/api/state"
MODULES = "/chart-sync/api/modules/"
API_KEY = "6f1c0d3e9b8a7f6e5d4c3b2a19081726354433221100ffeeddccbbaa99887766"
BOT_TOKEN = "7123456789:AAHdqTcvCH1vGWJxfSeofSAs0K5PALDsaw"
INDICATOR = b"export default function ({ registerIndicator }) { /* vwap bands */ }\n"
SCRIPT = b"study('RSI divergence')\nplot(rsi(close, 14))\n"
CHARTS_REFUSED = (
    "This device was not allowed to read charts. Sign it out and sign it in again with "
    "Charts ticked."
)
PAUSED = (
    "Chart sync is paused: a saved key or token could not be read. "
    "Generate the API key again or log in to the broker again."
)
NOT_ON_DEVICES = (
    "Custom JavaScript indicators are not sent to devices yet. They run on the OpenAlgo web."
)


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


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


@pytest.fixture(autouse=True)
def _fresh_module_caches():
    modules._HASH_CACHE.clear()
    modules._CHECK_CACHE.clear()
    yield
    modules._HASH_CACHE.clear()
    modules._CHECK_CACHE.clear()


@pytest.fixture(autouse=True)
def store(tmp_path, monkeypatch):
    """The chart setup tables and every table the credential reader reads, in a scratch file."""
    from blueprints import chart_sync
    from database import chart_sync_db
    from services import chart_sync_service

    engine = create_db_engine(f"sqlite:///{(tmp_path / 'openalgo.db').as_posix()}")
    session = scoped_session(sessionmaker(autocommit=False, autoflush=False, bind=engine))
    monkeypatch.setattr(chart_sync_db, "engine", engine)
    monkeypatch.setattr(chart_sync_db, "db_session", session)
    chart_sync_service._unavailable_log.clear()
    chart_sync_service._gzip_cache.clear()
    chart_sync_service._check_failure_log.clear()
    chart_sync._paused_log.clear()
    chart_sync_db.init_db()
    for module in (auth_db, broker_keys_db, telegram_db, alert_channels_db):
        monkeypatch.setattr(module, "engine", engine)
    auth_db.ApiKeys.__table__.create(engine)
    auth_db.Auth.__table__.create(engine)
    broker_keys_db.BrokerKey.__table__.create(engine)
    telegram_db.BotConfig.__table__.create(engine)
    alert_channels_db.AlertChannelRow.__table__.create(engine)
    for name in ("BROKER_API_KEY", "BROKER_API_SECRET"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(session_utils, "is_session_expiry_disabled", lambda: True)
    monkeypatch.setattr(auth_db, "get_sessions_revoked_at", lambda username: None)
    monkeypatch.setattr(auth_db, "get_pre_broker_revoked_at", lambda username: None)
    with engine.begin() as conn:
        conn.execute(
            auth_db.ApiKeys.__table__.insert().values(
                user_id=USER, api_key_hash="h", api_key_encrypted=auth_db.encrypt_token(API_KEY)
            )
        )
    yield chart_sync_db
    chart_sync_service._gzip_cache.clear()
    session.remove()
    engine.dispose()


@pytest.fixture(autouse=True)
def folders(tmp_path, monkeypatch):
    indicators = tmp_path / "indicators"
    openscript = tmp_path / "openscript"
    indicators.mkdir()
    openscript.mkdir()
    (indicators / "vwap_bands.js").write_bytes(INDICATOR)
    (openscript / "rsi_div.oscript").write_bytes(SCRIPT)
    monkeypatch.setattr(modules, "INDICATORS_DIR", indicators)
    monkeypatch.setattr(modules, "OPENSCRIPT_DIR", openscript)
    return indicators, openscript


@pytest.fixture
def saved(store):
    """The first-run fixture, saved by the web."""
    from services import chart_sync_service

    body = json.loads((FIXTURES / "put_first_run.json").read_text(encoding="utf-8"))
    body["custom_ids"] = {"vwap_bands": "vwap_bands.js"}
    request = parse_save_request(json.dumps(body).encode("utf-8"))
    return chart_sync_service.save(USER, request, openalgo_version="2.0.3.7")


def _app(*, rate_limits: bool = False) -> Flask:
    from blueprints.chart_sync import chart_sync_bp
    from limiter import limiter

    app = Flask(__name__)
    app.config["TESTING"] = True
    app.secret_key = "chart-sync-read-route-tests"
    app.config["WTF_CSRF_ENABLED"] = False
    app.config["RATELIMIT_ENABLED"] = rate_limits
    limiter.init_app(app)
    app.register_blueprint(chart_sync_bp)

    @app.errorhandler(404)
    def app_not_found(error):
        # Stands in for app.py's handler, which counts the 404 against the address.
        from database.traffic_db import Error404Tracker

        Error404Tracker.track_404("203.0.113.9", "/x")
        return jsonify({"status": "error", "message": "Not found"}), 404

    return app


@pytest.fixture
def app():
    return _app()


def _signed_in(client) -> None:
    stamp = datetime.now(pytz.timezone("Asia/Kolkata")).isoformat()
    with client.session_transaction() as cookie:
        cookie.update({"user": USER, "logged_in": True, "login_time": stamp, "auth_at": stamp})


def _get(client, path=STATE, **kwargs):
    kwargs.setdefault("environ_base", {"REMOTE_ADDR": LAN_DEVICE})
    headers = {"Accept": "application/json", **kwargs.pop("headers", {})}
    return client.get(path, headers=headers, **kwargs)


def _charts(scopes=("read:market", "read:account", "read:charts")) -> dict:
    token, _device_id = device_token(scopes)
    return bearer(token)


def _data(response) -> dict:
    payload = json.loads(response.get_data())
    assert payload["status"] == "success"
    return payload["data"]


def _assert_error(response, status: int, reason: str | None, message: str | None = None):
    assert response.status_code == status
    assert response.mimetype == "application/json"
    payload = response.get_json()
    assert payload["status"] == "error"
    assert payload.get("reason") == reason
    if message is not None:
        assert payload["message"] == message
    return payload


# --- the web session works as before ------------------------------------------------


def test_a_session_reads_the_setup_with_an_etag_and_a_304(app, saved):
    client = app.test_client()
    _signed_in(client)

    first = _get(client)

    assert first.status_code == 200, first.get_data(as_text=True)
    data = _data(first)
    assert data["store_id"] == saved.store_id
    assert data["revision"] == 1
    assert data["custom_ids"] == {"vwap_bands": "vwap_bands.js"}
    assert re.fullmatch(r'"cs1-[0-9a-f]{32}"', first.headers["ETag"])
    assert first.headers["Cache-Control"] == "private, no-cache"
    assert first.headers["X-Content-Type-Options"] == "nosniff"
    # The web session keeps the full listing, its own JavaScript indicators included.
    assert data["modules"]["indicators"] == [
        {"file": "vwap_bands.js", "sha256": _sha(INDICATOR), "bytes": len(INDICATOR)}
    ]

    again = _get(client, headers={"If-None-Match": first.headers["ETag"]})

    assert again.status_code == 304
    assert again.get_data() == b""
    assert again.headers["ETag"] == first.headers["ETag"]


def test_a_session_gets_module_bytes_of_either_kind(app, saved):
    client = app.test_client()
    _signed_in(client)

    indicator = _get(client, MODULES + _sha(INDICATOR))
    script = _get(client, MODULES + _sha(SCRIPT))

    assert indicator.status_code == 200
    assert indicator.get_data() == INDICATOR
    assert indicator.headers["Content-Type"] == "text/javascript; charset=utf-8"
    assert script.status_code == 200
    assert script.get_data() == SCRIPT


def test_without_a_session_or_token_nothing_is_read(app, saved):
    client = app.test_client()

    for path in (STATE, MODULES + _sha(SCRIPT)):
        response = _get(client, path)
        assert response.status_code == 401
        assert response.get_json()["error"] == "session_expired"


def test_the_saves_and_the_summary_still_take_the_session_alone(app, saved):
    client = app.test_client()
    _signed_in(client)
    body = (FIXTURES / "put_first_run.json").read_bytes()

    put = client.put(STATE, data=body, headers={"Content-Type": "application/json"})
    summary = _get(client, "/chart-sync/api/summary")

    assert put.status_code == 200
    assert summary.status_code == 200
    # A device token is no session for them.
    device = app.test_client()
    refused = device.put(
        STATE, data=body, headers={"Content-Type": "application/json", **_charts()}
    )
    assert refused.status_code == 401
    assert _get(device, "/chart-sync/api/summary", headers=_charts()).status_code == 401


# --- versions and budgets ------------------------------------------------------------


def test_v1_and_no_v_give_version_1_and_a_bad_v_is_a_json_400(app, saved):
    client = app.test_client()
    headers = _charts()

    for query in ("", "?v=1", "?v=7"):
        response = _get(client, STATE + query, headers=headers)
        assert response.status_code == 200
        assert _data(response)["version"] == 1

    for query in ("?v=x", "?v=0", "?budget=lots", "?budget=99999999"):
        _assert_error(
            _get(client, STATE + query, headers=headers),
            400,
            "malformed",
            "The chart setup could not be read. Update the app and try again.",
        )


# --- a device with Charts ---------------------------------------------------------


def test_a_device_with_charts_reads_the_setup_without_the_web_session(app, saved, monkeypatch):
    headers = _charts()
    touched = forbid_web_session(monkeypatch, app)

    response = _get(app.test_client(), headers=headers)

    assert response.status_code == 200, response.get_data(as_text=True)
    data = _data(response)
    assert data["store_id"] == saved.store_id
    assert data["workspace"]["panes"][0]["id"] == "p0"
    assert touched == []
    assert "Set-Cookie" not in response.headers
    assert response.headers["Vary"] == "Authorization, Cookie, Accept-Encoding"


def test_a_device_revalidates_with_its_etag(app, saved):
    client = app.test_client()
    headers = _charts()

    first = _get(client, headers=headers)
    etag = first.headers["ETag"]

    for value in (etag, f"W/{etag}", f'"other", {etag}', "*"):
        again = _get(client, headers={**headers, "If-None-Match": value})
        assert again.status_code == 304, value
        assert again.get_data() == b""
        assert again.headers["ETag"] == etag
    assert _get(client, headers={**headers, "If-None-Match": '"cs1-0"'}).status_code == 200


def test_a_device_reply_is_gzipped_when_it_asks(app, saved):
    client = app.test_client()
    headers = _charts()

    plain = _get(client, headers=headers)
    packed = _get(client, headers={**headers, "Accept-Encoding": "gzip"})

    assert packed.status_code == 200
    assert packed.headers["Content-Encoding"] == "gzip"
    assert gzip.decompress(packed.get_data()) == plain.get_data()
    assert packed.headers["ETag"] == plain.headers["ETag"]


def test_a_device_gets_openscript_and_no_custom_javascript_indicator(app, saved):
    """0.2.0: custom JavaScript indicators are not offered to devices (decision 9)."""
    client = app.test_client()
    headers = _charts()

    data = _data(_get(client, headers=headers))

    assert data["modules"] == {
        "indicators": [],
        "openscript": [
            {
                "file": "rsi_div.oscript",
                "id": "openscript:rsi_div",
                "sha256": _sha(SCRIPT),
                "bytes": len(SCRIPT),
            }
        ],
        "skipped": [{"file": "vwap_bands.js", "reason": "not_on_devices"}],
    }
    # custom_ids still names the file, so the phone drops the study and says why.
    assert data["custom_ids"] == {"vwap_bands": "vwap_bands.js"}

    script = _get(client, MODULES + _sha(SCRIPT), headers=headers)
    assert script.status_code == 200
    assert script.get_data() == SCRIPT
    assert script.headers["Content-Type"] == "text/plain; charset=utf-8"
    assert script.headers["Cache-Control"] == "private, max-age=31536000, immutable"
    assert script.headers["ETag"] == f'"{_sha(SCRIPT)}"'

    indicator = _get(client, MODULES + _sha(INDICATOR), headers=headers)
    _assert_error(indicator, 404, "not_on_devices", NOT_ON_DEVICES)
    assert INDICATOR not in indicator.get_data()
    assert indicator.headers["Cache-Control"] == "no-store"


def test_a_skip_for_another_reason_keeps_its_reason_on_a_device(app, saved, folders):
    indicators, _ = folders
    (indicators / "keyed.js").write_bytes(b"const k = '" + API_KEY.encode() + b"';\n")

    data = _data(_get(app.test_client(), headers=_charts()))

    assert data["modules"]["indicators"] == []
    assert data["modules"]["skipped"] == [
        {"file": "keyed.js", "reason": "contains_credential", "credential": "api_key"},
        {"file": "vwap_bands.js", "reason": "not_on_devices"},
    ]


def test_editing_an_indicator_leaves_a_devices_etag_and_moves_the_sessions(app, saved, folders):
    indicators, openscript = folders
    client = app.test_client()
    headers = _charts()
    browser = app.test_client()
    _signed_in(browser)
    device_etag = _get(client, headers=headers).headers["ETag"]
    session_etag = _get(browser).headers["ETag"]

    (indicators / "vwap_bands.js").write_bytes(INDICATOR + b"// tuned\n")

    assert _get(client, headers={**headers, "If-None-Match": device_etag}).status_code == 304
    assert _get(browser, headers={"If-None-Match": session_etag}).status_code == 200

    (openscript / "rsi_div.oscript").write_bytes(SCRIPT + b"// tuned\n")

    assert _get(client, headers={**headers, "If-None-Match": device_etag}).status_code == 200


def test_a_javascript_indicator_written_after_the_listing_is_never_sent(app, saved, monkeypatch):
    """The listing the route checks is taken before the service's own; a race still sends nothing."""
    from blueprints import chart_sync

    real = modules.manifest
    calls = {"n": 0}

    def empty_first(username, *, credentials):
        calls["n"] += 1
        listing = real(username, credentials=credentials)
        return modules.Manifest((), listing.openscript, listing.skipped, listing.digest)

    monkeypatch.setattr(chart_sync.chart_sync_modules, "manifest", empty_first)

    response = _get(app.test_client(), MODULES + _sha(INDICATOR), headers=_charts())

    _assert_error(response, 404, "not_on_devices", NOT_ON_DEVICES)
    assert INDICATOR not in response.get_data()
    assert calls["n"] == 1


def test_a_stale_or_malformed_hash_is_a_json_404_never_counted(app, saved, monkeypatch):
    from database.traffic_db import Error404Tracker

    monkeypatch.setattr(
        Error404Tracker, "track_404", lambda *a, **k: pytest.fail("a view's 404 was counted")
    )
    client = app.test_client()
    headers = _charts()

    stale = _get(client, MODULES + "ab" * 32, headers=headers)
    malformed = _get(client, MODULES + "NOT-A-HASH", headers=headers)

    _assert_error(
        stale, 404, None, "This indicator changed on OpenAlgo. Open the chart again to fetch it."
    )
    _assert_error(malformed, 404, None, "This indicator is not on OpenAlgo.")


# --- refused ------------------------------------------------------------------------


def test_a_device_without_charts_is_refused_on_both_routes(app, saved):
    client = app.test_client()
    headers = _charts(("read:market", "read:account"))

    for path in (STATE, MODULES + _sha(SCRIPT)):
        response = _get(client, path, headers=headers)
        assert response.status_code == 403
        payload = response.get_json()
        assert payload["error"] == "insufficient_scope"
        assert payload["message"] == CHARTS_REFUSED
        assert 'scope="read:charts"' in response.headers["WWW-Authenticate"]
        assert SCRIPT not in response.get_data()


def test_a_signed_out_device_is_refused_on_both_routes(app, saved):
    from services import device_auth_service as svc

    token, device_id = device_token(("read:charts",))
    client = app.test_client()
    assert _get(client, headers=bearer(token)).status_code == 200
    assert svc.sign_out(device_id, reason="test")

    for path in (STATE, MODULES + _sha(SCRIPT)):
        response = _get(client, path, headers=bearer(token))
        assert response.status_code == 401
        assert response.get_json()["error"] == "invalid_token"


def test_a_remote_mcp_token_is_refused_on_both_routes(app, saved):
    """Signed with the same keys, audience MCP_PUBLIC_URL/mcp: not a device token."""
    mcp_token, _, _ = oauth_tokens.issue_access_token(
        user_id=1, client_id="claude", scope="read:market read:account"
    )
    client = app.test_client()

    for path in (STATE, MODULES + _sha(SCRIPT)):
        response = _get(client, path, headers=bearer(mcp_token))
        assert response.status_code == 401
        assert response.get_json()["error"] == "invalid_token"
        assert SCRIPT not in response.get_data()


def test_a_bearer_token_decides_even_next_to_a_valid_session(app, saved):
    client = app.test_client()
    _signed_in(client)

    response = _get(client, headers={"Authorization": "Bearer not.a.token"})

    assert response.status_code == 401


def test_an_api_key_gets_nothing(app, saved):
    client = app.test_client()

    queried = _get(client, f"{STATE}?apikey={API_KEY}")
    bodied = client.get(STATE, json={"apikey": API_KEY}, environ_base={"REMOTE_ADDR": LAN_DEVICE})
    headed = _get(client, MODULES + _sha(SCRIPT), headers={"X-API-KEY": API_KEY})

    for response in (queried, bodied, headed):
        assert response.status_code == 401
        assert API_KEY not in response.get_data(as_text=True)
        assert SCRIPT not in response.get_data()


# --- credentials ----------------------------------------------------------------------


def test_unreadable_credentials_serve_nothing_on_either_path(app, saved, monkeypatch):
    from blueprints import chart_sync
    from utils.chart_sync.credentials import CredentialsUnavailable

    def unreadable(username):
        raise CredentialsUnavailable()

    monkeypatch.setattr(chart_sync, "account_credentials", unreadable)
    monkeypatch.setattr(
        modules, "manifest", lambda *a, **k: pytest.fail("a manifest was asked for unchecked")
    )
    device = app.test_client()
    browser = app.test_client()
    _signed_in(browser)

    for client, headers in ((device, _charts()), (browser, {})):
        for path in (STATE, MODULES + _sha(SCRIPT)):
            response = _get(client, path, headers=headers)
            _assert_error(response, 503, "check_unavailable", PAUSED)
            assert SCRIPT not in response.get_data()
            assert "drawings" not in response.get_data(as_text=True)


def test_a_credential_stored_in_a_row_is_scrubbed_before_a_device_sees_it(app, saved, store):
    document = json.dumps(
        {"version": 2, "drawings": [{"id": "d1", "tool": "text", "props": {"text": API_KEY}}]},
        separators=(",", ":"),
    )
    with store.engine.begin() as conn:
        conn.execute(
            update(store.ChartSyncDrawing)
            .where(store.ChartSyncDrawing.instrument == "NSE:INFY")
            .values(
                document=document,
                sha256=sha256_hex(document),
                bytes=len(document),
                scrub_version=SCRUB_VERSION,
            )
        )

    response = _get(app.test_client(), headers=_charts())

    assert response.status_code == 200
    assert API_KEY not in response.get_data(as_text=True)


def test_every_device_reply_passes_the_secrets_check(app, saved, store, folders, monkeypatch):
    """Plant every kind of credential the reader finds, then look in every reply a device can get."""
    indicators, openscript = folders
    with store.engine.begin() as conn:
        conn.execute(
            telegram_db.BotConfig.__table__.insert().values(
                id=1, token=telegram_db.fernet.encrypt(BOT_TOKEN.encode()).decode()
            )
        )
    (indicators / "keyed.js").write_bytes(b"const k = '" + API_KEY.encode() + b"';\n")
    (openscript / "bot.oscript").write_bytes(b"// " + BOT_TOKEN.encode() + b"\n")
    keyed_script = b"// " + BOT_TOKEN.encode() + b"\n"
    from utils.chart_sync.credentials import account_credentials

    planted = account_credentials(USER).values()
    assert API_KEY in planted and BOT_TOKEN in planted
    escaped = [json.dumps(value)[1:-1] for value in planted]

    client = app.test_client()
    charts = _charts()
    no_charts = _charts(("read:market",))
    state = _get(client, headers=charts)
    replies = [
        state,
        _get(client, headers={**charts, "Accept-Encoding": "gzip"}),
        _get(client, headers={**charts, "If-None-Match": state.headers["ETag"]}),
        _get(client, f"{STATE}?v=x", headers=charts),
        _get(client, MODULES + _sha(SCRIPT), headers=charts),
        _get(client, MODULES + _sha(INDICATOR), headers=charts),
        _get(client, MODULES + _sha(b"const k = '" + API_KEY.encode() + b"';\n"), headers=charts),
        _get(client, MODULES + _sha(keyed_script), headers=charts),
        _get(client, MODULES + "ab" * 32, headers=charts),
        _get(client, headers=no_charts),
        _get(client, MODULES + _sha(SCRIPT), headers=no_charts),
        _get(client, "/chart-sync/api/instrument?symbol=INFY&exchange=", headers=charts),
    ]

    for response in replies:
        body = response.get_data()
        if response.headers.get("Content-Encoding") == "gzip":
            body = gzip.decompress(body)
        text = body.decode("utf-8", "replace") + "\n" + str(response.headers)
        for value in (*planted, *escaped):
            assert value not in text, (response.status_code, response.headers.get("ETag"))
    skipped = _data(state)["modules"]["skipped"]
    assert {"file": "bot.oscript", "reason": "contains_credential", "credential": "telegram"} in (
        skipped
    )


# --- rate limits -----------------------------------------------------------------------


def test_the_61st_state_read_of_one_device_in_a_minute_is_a_json_429(saved):
    client = _app(rate_limits=True).test_client()
    first = _charts()
    second = _charts()

    statuses = [_get(client, headers=first).status_code for _ in range(60)]
    response = _get(client, headers=first)

    assert statuses == [200] * 60
    _assert_error(response, 429, "rate_limited")
    assert response.headers["Retry-After"] == "60"
    assert "Location" not in response.headers
    assert _get(client, headers=second).status_code == 200


# --- the routes ----------------------------------------------------------------------


def test_the_read_routes_use_device_sign_ins_guard_for_charts():
    source = (ROOT / "blueprints" / "chart_sync.py").read_text(encoding="utf-8")
    for view in ("get_state", "get_module"):
        found = re.search(
            r"@session_or_device\(READ_CHARTS\)\n@limiter\.limit\([A-Z_]+, key_func=_read_rate_key\)"
            rf"\ndef {view}\(",
            source,
        )
        assert found, view
    assert "verify_device_access_token" not in source
