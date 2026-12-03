"""The web's watchlists, read by a signed-in device: ``GET /watchlist/api/device/lists``.

OpenAlgo TV shows the trader's OpenAlgo web watchlists, read only. The route
takes a device token with ``read:charts`` (Charts) and nothing else, through
device sign-in's own guard, exactly as chart sync's device-only
``/chart-sync/api/instrument`` does: no Bearer header is a 401 whatever cookie
or API key comes with it, a token without Charts is a 403, and the session
routes under ``/watchlist/api/`` stay session only. The reply is the account's
lists in their display order, each with its instruments in order, with a
strong ETag derived from the body; ``If-None-Match`` answers 304.

Discovery carries a ``watchlists`` block built from the address the device
used, and the Charts description says it covers watchlists.

Design: docs/prd/chart-sync.md, "Watchlists for devices"; OpenAlgo TV design,
section 8.
"""

from __future__ import annotations

import ast
import hashlib
import json
import re
import secrets
from pathlib import Path

import pytest
from flask import Flask, redirect
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import scoped_session, sessionmaker

import utils.session as session_utils
from database.engine_factory import create_db_engine
from test.test_device_auth_db import store_device_settings
from test.test_device_auth_grants import signed_in_device
from test.test_device_auth_guard import (
    LAN_DEVICE,
    bearer,
    device_env,  # noqa: F401
    forbid_web_session,
)
from test.test_device_auth_tokens import oauth_store  # noqa: F401
from utils import oauth_tokens

ROOT = Path(__file__).resolve().parents[1]
PATH = "/watchlist/api/device/lists"
USER = "trader"
OTHER = "someone-else"
LAN_BASE = "http://192.168.1.20:5000"
DOMAIN_BASE = "https://demo.openalgo.in"
INTERNET_DEVICE = "49.36.12.7"
CHARTS_REFUSED = (
    "This device was not allowed to read charts. Sign it out and sign it in again with "
    "Charts ticked."
)
TURNED_OFF = "Device sign-in is turned off on this server."
CHARTS_DESCRIPTION = (
    "Reading your chart layouts, indicators and their settings, drawings, OpenScript "
    "studies and watchlists. Custom JavaScript indicators stay on the web."
)
ETAG = re.compile(r'^"wl1-[0-9a-f]{32}"$')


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
def wl(monkeypatch, tmp_path):
    """The watchlist store on a scratch SQLite file of this test's own."""
    from database import watchlist_db

    engine = create_db_engine(f"sqlite:///{tmp_path / 'watchlists.db'}")
    session = scoped_session(sessionmaker(autocommit=False, autoflush=False, bind=engine))
    monkeypatch.setattr(watchlist_db, "engine", engine)
    monkeypatch.setattr(watchlist_db, "db_session", session)
    watchlist_db.Base.metadata.create_all(engine)
    yield watchlist_db
    session.remove()
    engine.dispose()


def _app(*, rate_limits: bool = False) -> Flask:
    """The watchlist blueprints, with the app's browser-shaped 429 and 500 handlers."""
    from blueprints.watchlist import watchlist_bp, watchlist_device_bp
    from limiter import limiter

    app = Flask(__name__)
    app.config["TESTING"] = True
    app.secret_key = "device-watchlists-tests"
    app.config["RATELIMIT_ENABLED"] = rate_limits
    limiter.init_app(app)
    app.register_blueprint(watchlist_bp)
    app.register_blueprint(watchlist_device_bp)

    # app.py answers these for browsers; a device must never be redirected.
    @app.errorhandler(429)
    def app_rate_limited(error):
        return redirect("/rate-limited")

    @app.errorhandler(500)
    def app_server_error(error):
        return redirect("/error")

    return app


@pytest.fixture
def app(wl):
    return _app()


def _get(client, path=PATH, **kwargs):
    kwargs.setdefault("environ_base", {"REMOTE_ADDR": LAN_DEVICE})
    headers = {"Accept": "application/json", **kwargs.pop("headers", {})}
    return client.get(path, headers=headers, **kwargs)


def _tv_token(scopes=("read:market", "read:charts")):
    """A signed-in OpenAlgo TV's access token (the account is ``trader``)."""
    return signed_in_device(scopes, client_id="openalgo-tv")["access_token"]


def _events(path, name):
    if not path.exists():
        return []
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    return [row for row in rows if row["event"] == name]


def _seed(wl):
    """Two lists for the trader shown Banks first, and one for another account."""
    other = wl.create_watchlist(OTHER, "Not yours", [{"symbol": "SECRETCO", "exchange": "BSE"}])
    nifty = wl.create_watchlist(USER, "Nifty 50")
    for symbol in ("RELIANCE", "TCS", "INFY"):
        wl.add_item(USER, nifty["id"], symbol, "NSE")
    wl.add_item(USER, nifty["id"], "NIFTY", "NSE_INDEX")
    banks = wl.create_watchlist(USER, "Banks")
    for symbol in ("HDFCBANK", "ICICIBANK"):
        wl.add_item(USER, banks["id"], symbol, "NSE")
    wl.add_item(USER, banks["id"], "BANKNIFTY", "NSE_INDEX")

    # The trader dragged Banks to the front and NIFTY to the top of Nifty 50.
    by_name = {row["name"]: row for row in wl.get_watchlists(USER)}
    wl.db_session.query(wl.Watchlist).filter_by(id=banks["id"]).update({"position": 0})
    wl.db_session.query(wl.Watchlist).filter_by(id=nifty["id"]).update({"position": 1})
    wl.db_session.commit()
    items = {item["symbol"]: item["id"] for item in by_name["Nifty 50"]["items"]}
    assert wl.reorder_items(
        USER, nifty["id"], [items["NIFTY"], items["RELIANCE"], items["TCS"], items["INFY"]]
    )
    return {"nifty": nifty["id"], "banks": banks["id"], "other": other["id"]}


def _expected(ids):
    return {
        "version": 1,
        "lists": [
            {
                "id": ids["banks"],
                "name": "Banks",
                "items": [
                    {"symbol": "HDFCBANK", "exchange": "NSE"},
                    {"symbol": "ICICIBANK", "exchange": "NSE"},
                    {"symbol": "BANKNIFTY", "exchange": "NSE_INDEX"},
                ],
            },
            {
                "id": ids["nifty"],
                "name": "Nifty 50",
                "items": [
                    {"symbol": "NIFTY", "exchange": "NSE_INDEX"},
                    {"symbol": "RELIANCE", "exchange": "NSE"},
                    {"symbol": "TCS", "exchange": "NSE"},
                    {"symbol": "INFY", "exchange": "NSE"},
                ],
            },
        ],
    }


# --- answered ------------------------------------------------------------------------


def test_a_device_with_charts_reads_its_lists_in_display_order(app, wl, monkeypatch):
    ids = _seed(wl)
    touched = forbid_web_session(monkeypatch, app)

    response = _get(app.test_client(), headers=bearer(_tv_token()))

    assert response.status_code == 200, response.get_data(as_text=True)
    assert response.get_json() == _expected(ids)
    assert response.headers["Content-Type"] == "application/json"
    assert "Set-Cookie" not in response.headers
    # Decided by the token alone: no web session check and no session read.
    assert touched == []


def test_another_accounts_lists_never_reach_the_device(app, wl):
    _seed(wl)

    text = _get(app.test_client(), headers=bearer(_tv_token())).get_data(as_text=True)

    assert "Not yours" not in text
    assert "SECRETCO" not in text


def test_the_phone_with_charts_reads_them_too(app, wl):
    ids = _seed(wl)
    token = signed_in_device(("read:charts",))["access_token"]

    response = _get(app.test_client(), headers=bearer(token))

    assert response.status_code == 200
    assert response.get_json() == _expected(ids)


def test_an_account_with_no_lists_gets_an_empty_list(app, wl):
    wl.create_watchlist(OTHER, "Not yours", [{"symbol": "SECRETCO", "exchange": "BSE"}])

    response = _get(app.test_client(), headers=bearer(_tv_token()))

    assert response.status_code == 200
    assert response.get_json() == {"version": 1, "lists": []}
    assert ETAG.match(response.headers["ETag"])


def test_an_empty_list_is_listed_with_no_items(app, wl):
    created = wl.create_watchlist(USER, "Empty")

    response = _get(app.test_client(), headers=bearer(_tv_token()))

    assert response.get_json() == {
        "version": 1,
        "lists": [{"id": created["id"], "name": "Empty", "items": []}],
    }


def test_instruments_at_the_same_position_keep_the_order_they_were_added_in(app, wl):
    created = wl.create_watchlist(USER, "Ties")
    for symbol in ("AAA", "BBB", "CCC"):
        wl.add_item(USER, created["id"], symbol, "NSE")
    wl.db_session.query(wl.WatchlistItem).update({"position": 0})
    wl.db_session.commit()

    response = _get(app.test_client(), headers=bearer(_tv_token()))

    symbols = [item["symbol"] for item in response.get_json()["lists"][0]["items"]]
    assert symbols == ["AAA", "BBB", "CCC"]


def test_the_reply_stays_within_the_stores_limits(app, wl):
    """50 lists and 250 instruments a list, even when rows beyond them were written."""
    for number in range(wl.MAX_LISTS_PER_USER + 1):
        wl.db_session.add(wl.Watchlist(user_id=USER, name=f"List {number}", position=number))
    wl.db_session.commit()
    first = wl.db_session.query(wl.Watchlist).filter_by(name="List 0").one()
    for number in range(wl.MAX_ITEMS_PER_LIST + 1):
        wl.db_session.add(
            wl.WatchlistItem(
                watchlist_id=first.id, symbol=f"SYM{number}", exchange="NSE", position=number
            )
        )
    wl.db_session.commit()

    lists = _get(app.test_client(), headers=bearer(_tv_token())).get_json()["lists"]

    assert len(lists) == wl.MAX_LISTS_PER_USER == 50
    assert [row["name"] for row in lists] == [f"List {n}" for n in range(50)]
    assert len(lists[0]["items"]) == wl.MAX_ITEMS_PER_LIST == 250
    assert lists[0]["items"][-1] == {"symbol": "SYM249", "exchange": "NSE"}


def test_the_reply_carries_chart_syncs_read_headers(app, wl):
    from services.chart_sync_service import _HEADERS as CHART_SYNC_READ_HEADERS

    _seed(wl)

    response = _get(app.test_client(), headers=bearer(_tv_token()))

    for name, value in CHART_SYNC_READ_HEADERS.items():
        assert response.headers[name] == value, name
    assert response.headers["Cache-Control"] == "private, no-cache"
    assert response.headers["X-Content-Type-Options"] == "nosniff"
    assert "Authorization" in response.headers["Vary"]


# --- ETag ----------------------------------------------------------------------------


def test_the_etag_is_strong_and_derived_from_the_body(app, wl):
    _seed(wl)

    response = _get(app.test_client(), headers=bearer(_tv_token()))

    etag = response.headers["ETag"]
    assert ETAG.match(etag), etag
    assert etag == f'"wl1-{hashlib.sha256(response.get_data()).hexdigest()[:32]}"'


def test_if_none_match_answers_304_with_no_body(app, wl):
    _seed(wl)
    client = app.test_client()
    token = _tv_token()
    etag = _get(client, headers=bearer(token)).headers["ETag"]

    for header in (etag, f"W/{etag}", f'"wl1-other", {etag}', "*"):
        response = _get(client, headers={**bearer(token), "If-None-Match": header})
        assert response.status_code == 304, header
        assert response.get_data() == b""
        assert response.headers["ETag"] == etag
        assert response.headers["Cache-Control"] == "private, no-cache"
        assert "Content-Type" not in response.headers


def test_a_stale_etag_gets_the_lists(app, wl):
    ids = _seed(wl)

    response = _get(
        app.test_client(), headers={**bearer(_tv_token()), "If-None-Match": '"wl1-stale"'}
    )

    assert response.status_code == 200
    assert response.get_json() == _expected(ids)


def test_the_etag_changes_when_an_instrument_is_added(app, wl):
    ids = _seed(wl)
    client = app.test_client()
    token = _tv_token()
    before = _get(client, headers=bearer(token)).headers["ETag"]

    assert wl.add_item(USER, ids["banks"], "SBIN", "NSE") is not None
    response = _get(client, headers={**bearer(token), "If-None-Match": before})

    assert response.status_code == 200
    assert response.headers["ETag"] != before
    assert ETAG.match(response.headers["ETag"])
    banks = response.get_json()["lists"][0]
    assert banks["items"][-1] == {"symbol": "SBIN", "exchange": "NSE"}


def test_the_etag_changes_when_a_list_is_renamed_or_reordered(app, wl):
    ids = _seed(wl)
    client = app.test_client()
    token = _tv_token()
    seen = {_get(client, headers=bearer(token)).headers["ETag"]}

    assert wl.rename_watchlist(USER, ids["banks"], "PSU and private banks")
    seen.add(_get(client, headers=bearer(token)).headers["ETag"])
    items = [item["id"] for item in wl.get_watchlists(USER)[0]["items"]]
    assert wl.reorder_items(USER, ids["banks"], list(reversed(items)))
    seen.add(_get(client, headers=bearer(token)).headers["ETag"])

    assert len(seen) == 3


def test_another_accounts_change_leaves_the_etag_as_it_was(app, wl):
    ids = _seed(wl)
    client = app.test_client()
    token = _tv_token()
    before = _get(client, headers=bearer(token)).headers["ETag"]

    wl.add_item(OTHER, ids["other"], "ANOTHER", "NSE")

    assert _get(client, headers={**bearer(token), "If-None-Match": before}).status_code == 304


# --- refused, as chart sync's device-only route refuses ------------------------------


def _assert_device_refusal(response, status, error):
    assert response.status_code == status
    payload = response.get_json()
    assert payload["status"] == "error"
    assert payload["error"] == error
    assert response.headers["WWW-Authenticate"].startswith('Bearer realm="openalgo"')
    assert response.headers["Cache-Control"] == "no-store"
    assert "RELIANCE" not in response.get_data(as_text=True)
    assert "ETag" not in response.headers


def test_no_sign_in_at_all_is_a_401(app, wl):
    _seed(wl)

    _assert_device_refusal(_get(app.test_client()), 401, "invalid_request")


def test_an_api_key_alone_is_a_401(app, wl):
    _seed(wl)
    api_key = secrets.token_hex(32)

    for kwargs in (
        {"headers": {"X-API-KEY": api_key}},
        {"query_string": {"apikey": api_key}},
    ):
        _assert_device_refusal(_get(app.test_client(), **kwargs), 401, "invalid_request")


def test_a_web_session_alone_is_a_401(app, wl, monkeypatch):
    """Even a session the web's own check would accept: this route is for devices."""
    _seed(wl)
    monkeypatch.setattr(session_utils, "check_session_validity", lambda view: view)
    monkeypatch.setattr(session_utils, "is_session_valid", lambda *a, **k: True)
    client = app.test_client()
    with client.session_transaction() as cookie:
        cookie.update({"user": USER, "logged_in": True})

    _assert_device_refusal(_get(client), 401, "invalid_request")


def test_a_device_without_charts_is_refused_with_the_scope_named(app, wl):
    _seed(wl)

    response = _get(app.test_client(), headers=bearer(_tv_token(("read:market",))))

    _assert_device_refusal(response, 403, "insufficient_scope")
    assert response.get_json()["message"] == CHARTS_REFUSED
    assert 'scope="read:charts"' in response.headers["WWW-Authenticate"]


def test_a_refusal_of_a_genuine_token_is_audited(app, wl, device_env):  # noqa: F811
    grant = signed_in_device(("read:market",), client_id="openalgo-tv")

    _get(app.test_client(), headers=bearer(grant["access_token"]))

    entries = _events(device_env, "api.refused")
    assert [(e["device_id"], e["endpoint"], e["reason"]) for e in entries] == [
        (grant["device_id"], PATH, "scope")
    ]


def test_a_remote_mcp_token_is_refused(app, wl):
    _seed(wl)
    mcp_token, _, _ = oauth_tokens.issue_access_token(
        user_id=1, client_id="claude", scope="read:market read:account"
    )

    _assert_device_refusal(_get(app.test_client(), headers=bearer(mcp_token)), 401, "invalid_token")


def test_a_signed_out_device_is_refused(app, wl):
    from services import device_auth_service as svc

    _seed(wl)
    grant = signed_in_device(("read:charts",), client_id="openalgo-tv")
    assert svc.sign_out(grant["device_id"], reason="test")

    _assert_device_refusal(
        _get(app.test_client(), headers=bearer(grant["access_token"])), 401, "invalid_token"
    )


def test_while_device_sign_in_is_off_a_token_is_refused(app, wl):
    _seed(wl)
    token = _tv_token()
    store_device_settings(enabled=False)

    response = _get(app.test_client(), headers=bearer(token))

    _assert_device_refusal(response, 401, "invalid_token")
    assert response.get_json()["message"] == TURNED_OFF


def test_a_failed_read_is_a_json_500_that_lists_nothing(app, wl, monkeypatch):
    from blueprints import watchlist

    _seed(wl)
    token = _tv_token()
    logged: list[str] = []
    monkeypatch.setattr(watchlist.logger, "exception", lambda message, *a: logged.append(message))
    wl.Base.metadata.drop_all(wl.engine)

    response = _get(app.test_client(), headers=bearer(token))

    assert response.status_code == 500
    assert response.get_json() == {
        "status": "error",
        "message": "Your watchlists could not be read. Try again in a minute.",
    }
    text = response.get_data(as_text=True)
    assert "no such table" not in text and "Banks" not in text
    assert "ETag" not in response.headers
    assert "Location" not in response.headers
    assert len(logged) == 1


def test_the_store_raises_when_it_cannot_read_rather_than_answering_no_lists(wl):
    """An empty reply would tell the TV the trader has no watchlists."""
    wl.create_watchlist(USER, "Banks")
    wl.Base.metadata.drop_all(wl.engine)

    with pytest.raises(OperationalError, match="no such table"):
        wl.device_watchlists(USER)


# --- rate limit ----------------------------------------------------------------------


def test_the_61st_read_of_one_device_in_a_minute_is_a_json_429(wl):
    client = _app(rate_limits=True).test_client()
    first = bearer(_tv_token())
    second = bearer(_tv_token())

    statuses = [_get(client, headers=first).status_code for _ in range(60)]
    response = _get(client, headers=first)

    assert statuses == [200] * 60
    assert response.status_code == 429
    assert response.get_json() == {
        "status": "error",
        "message": "Too many watchlist requests. Try again in a minute.",
        "reason": "rate_limited",
    }
    assert response.headers["Retry-After"] == "60"
    assert "Location" not in response.headers
    assert _get(client, headers=second).status_code == 200


def test_the_rate_is_chart_syncs_state_read_rate():
    from blueprints import chart_sync, watchlist

    assert watchlist.DEVICE_LISTS_RATE_LIMIT == chart_sync.STATE_RATE_LIMIT


# --- only this route ------------------------------------------------------------------


def test_a_device_token_on_the_web_lists_route_is_still_refused(app, wl):
    _seed(wl)

    response = _get(app.test_client(), "/watchlist/api/lists", headers=bearer(_tv_token()))

    assert response.status_code == 401
    assert response.get_json()["error"] == "session_expired"
    assert "RELIANCE" not in response.get_data(as_text=True)


def test_no_other_watchlist_route_takes_a_device_token(app, wl):
    """Every other /watchlist/api/ route and method refuses a token with every scope."""
    ids = _seed(wl)
    before = wl.get_watchlists(USER)
    token = signed_in_device(
        ("read:market", "read:account", "write:orders", "read:charts"), client_id="openalgo-mobile"
    )["access_token"]
    client = app.test_client()
    tried = []

    for rule in app.url_map.iter_rules():
        if not rule.rule.startswith("/watchlist/api/") or rule.rule == PATH:
            continue
        path = rule.rule.replace("<int:watchlist_id>", str(ids["banks"])).replace(
            "<int:item_id>", "1"
        )
        for method in sorted(rule.methods - {"HEAD", "OPTIONS"}):
            response = client.open(
                path,
                method=method,
                json={"name": "Taken", "symbol": "SBIN", "exchange": "NSE", "order": []},
                headers={"Accept": "application/json", **bearer(token)},
                environ_base={"REMOTE_ADDR": LAN_DEVICE},
            )
            assert response.status_code == 401, (method, path)
            assert response.get_json()["error"] == "session_expired", (method, path)
            tried.append((method, rule.rule))

    assert len(tried) == 8
    assert wl.get_watchlists(USER) == before


def test_the_web_routes_keep_the_session_check_alone():
    """Every view on the web's watchlist blueprint is ``check_session_validity`` and nothing else."""
    tree = ast.parse((ROOT / "blueprints" / "watchlist.py").read_text(encoding="utf-8"))
    web_views = [
        node
        for node in tree.body
        if isinstance(node, ast.FunctionDef)
        and any(ast.unparse(d).startswith("watchlist_bp.route(") for d in node.decorator_list)
    ]
    assert len(web_views) == 8
    for view in web_views:
        decorators = [ast.unparse(d) for d in view.decorator_list]
        assert decorators[1:] == ["check_session_validity"], view.name


def test_the_device_route_is_the_device_only_guard_for_charts():
    tree = ast.parse((ROOT / "blueprints" / "watchlist.py").read_text(encoding="utf-8"))
    view = next(
        node
        for node in tree.body
        if isinstance(node, ast.FunctionDef) and node.name == "device_lists"
    )
    assert [ast.unparse(d) for d in view.decorator_list] == [
        "watchlist_device_bp.route('/watchlist/api/device/lists', methods=['GET'])",
        "device_only(READ_CHARTS)",
        "limiter.limit(DEVICE_LISTS_RATE_LIMIT, key_func=_device_rate_key)",
    ]


def test_the_app_registers_both_watchlist_blueprints():
    tree = ast.parse((ROOT / "app.py").read_text(encoding="utf-8"))
    create_app = next(
        node
        for node in tree.body
        if isinstance(node, ast.FunctionDef) and node.name == "create_app"
    )
    calls = {ast.unparse(node) for node in ast.walk(create_app) if isinstance(node, ast.Call)}
    assert "app.register_blueprint(watchlist_bp)" in calls
    assert "app.register_blueprint(watchlist_device_bp)" in calls


def test_chart_sync_and_watchlists_share_device_sign_ins_guard():
    from blueprints import chart_sync, watchlist
    from utils.device_auth import guard

    assert chart_sync.device_only is guard.device_only
    assert watchlist.device_only is guard.device_only
    source = (ROOT / "blueprints" / "chart_sync.py").read_text(encoding="utf-8")
    assert "def _device_only" not in source
    assert "@device_only(READ_CHARTS)\n@limiter.limit(INSTRUMENT_RATE_LIMIT" in source


# --- discovery and the scope -----------------------------------------------------------


@pytest.fixture
def discovery_client(monkeypatch):
    from blueprints import device_oauth
    from limiter import limiter

    monkeypatch.delenv("WEBSOCKET_URL", raising=False)
    monkeypatch.setenv("HOST_SERVER", "http://127.0.0.1:5000")
    monkeypatch.setenv("WEBSOCKET_HOST", "0.0.0.0")
    monkeypatch.setenv("WEBSOCKET_PORT", "8765")
    app = Flask(__name__)
    app.config["TESTING"] = True
    app.config["RATELIMIT_ENABLED"] = False
    limiter.init_app(app)
    app.register_blueprint(device_oauth.device_wellknown_bp)
    return app.test_client()


@pytest.mark.parametrize(
    "base, ip", [(LAN_BASE, LAN_DEVICE), (DOMAIN_BASE, INTERNET_DEVICE)], ids=["lan", "domain"]
)
def test_discovery_names_the_watchlists_endpoint_from_the_address_used(discovery_client, base, ip):
    response = discovery_client.get(
        "/.well-known/openalgo-device", base_url=base, environ_base={"REMOTE_ADDR": ip}
    )

    assert response.status_code == 200
    body = response.get_json()
    assert body["watchlists"] == {
        "version": 1,
        "lists_endpoint": f"{base}/watchlist/api/device/lists",
    }
    # Beside chart sync's block, from the same base.
    assert body["chart_sync"]["state_endpoint"] == f"{base}/chart-sync/api/state"


def test_discovery_and_the_reply_name_the_same_version():
    from blueprints import device_oauth, watchlist

    assert device_oauth.WATCHLISTS_VERSION == watchlist.WATCHLISTS_VERSION == 1


def test_discovery_while_off_says_nothing_of_watchlists(discovery_client):
    store_device_settings(enabled=False)

    body = discovery_client.get(
        "/.well-known/openalgo-device", base_url=LAN_BASE, environ_base={"REMOTE_ADDR": LAN_DEVICE}
    ).get_json()

    assert body["device_sign_in"] is False
    assert "watchlists" not in body


def test_the_charts_permission_says_it_covers_watchlists():
    from utils.device_auth.scopes import READ_CHARTS, get_scope

    charts = get_scope(READ_CHARTS)

    assert "watchlists" in charts.description
    assert charts.description == CHARTS_DESCRIPTION
    assert charts.label == "Charts"
