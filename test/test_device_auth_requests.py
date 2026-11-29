"""Device sign-in: sign-in requests, the approval rules and polling.

Design: docs/prd/device-auth.md, "Device authorization", "Approval page" and
"Without an authenticator code, what protects the approval".
"""

import json
from datetime import datetime, timedelta

import pytest
from flask import Flask

from database import device_auth_db as db
from services import device_auth_service as svc
from test.test_device_auth_db import bind_device_db
from utils import jsonl_audit
from utils.device_auth import audit, client_ip, codes

LAN_DEVICE = "192.168.1.23"
LAN_BROWSER = "192.168.1.40"
INTERNET_DEVICE = "49.36.12.7"


class Clock:
    def __init__(self):
        self.now = datetime(2026, 11, 28, 10, 0, 0)

    def __call__(self):
        return self.now

    def advance(self, **kw):
        self.now += timedelta(**kw)


@pytest.fixture
def clock(monkeypatch):
    c = Clock()
    monkeypatch.setattr(svc, "_utcnow", c)
    return c


@pytest.fixture
def audit_path(monkeypatch, tmp_path):
    path = tmp_path / "device_auth.jsonl"
    monkeypatch.setattr(audit, "_log", jsonl_audit.BoundedJsonlLog(path))
    return path


@pytest.fixture(autouse=True)
def env(monkeypatch, tmp_path, clock, audit_path):
    for key in ("DEVICE_AUTH_ENABLED", "DEVICE_AUTH_WRITE_ENABLED", "DEVICE_AUTH_TRUSTED_PROXIES"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr(client_ip, "_docker_gateway", lambda: None)
    monkeypatch.setattr(svc, "_has_api_key", lambda username: True)
    engine, session = bind_device_db(monkeypatch, tmp_path)
    yield
    session.remove()
    engine.dispose()


def _events(path):
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def _start(ip=LAN_DEVICE, client_id="openalgo-mobile", scope=None, name="Pixel 8"):
    return svc.start_authorization(
        client_id=client_id,
        scope=scope,
        device_name=name,
        ip=ip,
        host="192.168.1.20:5000",
        user_agent="OpenAlgoMobile/0.3.0",
    )


def _approve(start, *, scopes=("read:market",), typed=None, ip=LAN_BROWSER, fresh=True):
    return svc.approve_request(
        user_code=start.user_code,
        scopes=list(scopes),
        typed_code=typed,
        user="trader",
        ip=ip,
        password_fresh=fresh,
    )


def _row(start):
    db.db_session.expire_all()
    return (
        db.db_session.query(db.DeviceAuthorization)
        .filter_by(device_code_digest=codes.digest(start.device_code))
        .one()
    )


# --- start ---------------------------------------------------------------------


def test_a_new_request_is_pending_and_stores_digests_only(audit_path):
    start = _start()
    assert start.expires_in == 600
    assert start.interval == 5
    assert codes.normalize_user_code(start.user_code)
    row = _row(start)
    assert row.status == "pending"
    assert row.device_code_digest == codes.digest(start.device_code)
    assert row.user_code_digest == codes.digest(codes.normalize_user_code(start.user_code))
    assert row.requested_scopes == "read:market read:account write:orders read:charts"
    assert row.request_ip == LAN_DEVICE
    assert row.request_network == "local network"
    assert row.request_host == "192.168.1.20:5000"
    assert row.user_agent == "OpenAlgoMobile/0.3.0"
    assert row.device_name == "Pixel 8"
    plain = {start.device_code, start.user_code, codes.normalize_user_code(start.user_code)}
    for column in db.DeviceAuthorization.__table__.columns:
        assert getattr(row, column.name) not in plain, column.name
    created = [e for e in _events(audit_path) if e["event"] == "request.created"]
    assert len(created) == 1
    entry = created[0]
    assert entry["client_id"] == "openalgo-mobile"
    assert entry["network"] == "local network"
    assert entry["scopes_requested"] == [
        "read:market",
        "read:account",
        "write:orders",
        "read:charts",
    ]
    text = audit_path.read_text(encoding="utf-8")
    for secret in plain:
        assert secret not in text


def test_unknown_client_and_bad_scope_are_refused():
    with pytest.raises(svc.DeviceFlowError) as err:
        _start(client_id="openalgo-desktop")
    assert err.value.error == "invalid_client"
    for scope in ("write:charts", "admin", "read:market write:charts"):
        with pytest.raises(svc.DeviceFlowError) as err:
            _start(scope=scope)
        assert err.value.error == "invalid_scope"


def test_device_name_is_cleaned():
    start = _start(name="Pіxel")
    assert _row(start).device_name == "OpenAlgo Mobile"


def test_the_21st_pending_request_is_refused():
    for i in range(20):
        _start(ip=f"10.0.{i}.1")
    with pytest.raises(svc.DeviceFlowError) as err:
        _start(ip="10.0.99.1")
    assert err.value.error == "temporarily_unavailable"
    assert err.value.status == 429
    assert err.value.retry_after == 60


def test_the_fourth_pending_request_from_one_address_is_refused():
    for _ in range(3):
        _start(ip=INTERNET_DEVICE)
    with pytest.raises(svc.DeviceFlowError) as err:
        _start(ip=INTERNET_DEVICE)
    assert err.value.status == 429
    assert "Too many sign-in requests" in err.value.description
    # Another address still gets codes.
    _start(ip="49.36.99.1")


def test_expired_requests_do_not_count_toward_the_caps(clock):
    for _ in range(3):
        _start(ip=INTERNET_DEVICE)
    clock.advance(minutes=11)
    _start(ip=INTERNET_DEVICE)


def test_forged_headers_do_not_dodge_the_per_address_cap():
    app = Flask(__name__)
    for i in range(4):
        with app.test_request_context(
            "/",
            headers={"CF-Connecting-IP": f"10.9.9.{i}", "True-Client-IP": f"10.8.8.{i}"},
            environ_base={"REMOTE_ADDR": INTERNET_DEVICE},
        ):
            ip = client_ip.client_address()
            if i < 3:
                _start(ip=ip)
            else:
                with pytest.raises(svc.DeviceFlowError):
                    _start(ip=ip)


def test_a_user_code_collision_draws_again(monkeypatch):
    first = _start()
    drawn = iter([first.user_code, "BCDF-GHJK"])
    monkeypatch.setattr(svc.codes, "new_user_code", lambda: next(drawn))
    second = _start(ip="10.0.0.9")
    assert second.user_code == "BCDF-GHJK"


# --- lookup --------------------------------------------------------------------


def test_lookup_on_the_same_network(audit_path, clock):
    start = _start()
    clock.advance(seconds=20)
    page = svc.lookup_request(user_code=start.user_code, viewer="trader", viewer_ip=LAN_BROWSER)
    assert page["client_name"] == "OpenAlgo Mobile"
    assert page["device_name"] == "Pixel 8"
    assert page["request_ip"] == LAN_DEVICE
    assert page["request_network"] == "local network"
    assert page["age_seconds"] == 20
    assert page["same_network"] is True
    assert page["show_code"] is True
    assert page["user_code"] == start.user_code
    ticks = {s["name"]: s["ticked"] for s in page["scopes"]}
    assert ticks == {
        "read:market": True,
        "read:account": True,
        "write:orders": False,
        "read:charts": True,
    }
    labels = {s["name"]: s["label"] for s in page["scopes"]}
    assert labels["write:orders"] == "Trading"
    assert labels["read:charts"] == "Charts"
    viewed = [e for e in _events(audit_path) if e["event"] == "request.viewed"]
    assert viewed and viewed[0]["viewer"] == "trader" and viewed[0]["same_network"] is True


def test_lookup_on_a_different_network_hides_the_code():
    start = _start(ip=INTERNET_DEVICE)
    page = svc.lookup_request(user_code=start.user_code, viewer="trader", viewer_ip=LAN_BROWSER)
    assert page["same_network"] is False
    assert page["show_code"] is False
    assert "user_code" not in page
    assert start.user_code not in json.dumps(page)
    assert codes.normalize_user_code(start.user_code) not in json.dumps(page)
    assert page["request_network"] == "internet"


def test_lookup_names_only_a_recognised_host(monkeypatch):
    start = _start()
    monkeypatch.setattr(svc, "host_is_recognised", lambda host: False)
    page = svc.lookup_request(user_code=start.user_code, viewer="trader", viewer_ip=LAN_BROWSER)
    assert page["request_host"] is None
    assert page["host_recognised"] is False
    monkeypatch.setattr(svc, "host_is_recognised", lambda host: True)
    page = svc.lookup_request(user_code=start.user_code, viewer="trader", viewer_ip=LAN_BROWSER)
    assert page["request_host"] == "192.168.1.20:5000"


def test_lookup_accepts_spacing_and_case():
    start = _start()
    loose = start.user_code.lower().replace("-", " ")
    assert svc.lookup_request(user_code=loose, viewer="trader", viewer_ip=LAN_BROWSER)


def test_lookup_returns_none_for_unknown_expired_and_decided_codes(clock):
    assert svc.lookup_request(user_code="BCDF-GHJK", viewer="trader", viewer_ip=LAN_BROWSER) is None
    assert svc.lookup_request(user_code="nonsense", viewer="trader", viewer_ip=LAN_BROWSER) is None
    denied = _start()
    svc.deny_request(user_code=denied.user_code, username="trader", ip=LAN_BROWSER)
    assert (
        svc.lookup_request(user_code=denied.user_code, viewer="trader", viewer_ip=LAN_BROWSER)
        is None
    )
    approved = _start(ip="10.0.0.2")
    assert _approve(approved)["ok"]
    assert (
        svc.lookup_request(user_code=approved.user_code, viewer="trader", viewer_ip=LAN_BROWSER)
        is None
    )
    expiring = _start(ip="10.0.0.3")
    clock.advance(minutes=10, seconds=1)
    assert (
        svc.lookup_request(user_code=expiring.user_code, viewer="trader", viewer_ip=LAN_BROWSER)
        is None
    )


def test_writes_off_hides_trading_on_the_page(monkeypatch):
    start = _start()
    monkeypatch.setenv("DEVICE_AUTH_WRITE_ENABLED", "False")
    page = svc.lookup_request(user_code=start.user_code, viewer="trader", viewer_ip=LAN_BROWSER)
    assert [s["name"] for s in page["scopes"]] == ["read:market", "read:account", "read:charts"]


# --- approve -------------------------------------------------------------------


def test_approval_needs_a_fresh_password():
    start = _start()
    assert _approve(start, fresh=False) == {"ok": False, "reason": "not_fresh"}
    assert _row(start).status == "pending"


def test_different_network_needs_the_typed_code(audit_path):
    start = _start(ip=INTERNET_DEVICE)
    assert _approve(start) == {"ok": False, "reason": "code_required"}
    assert _approve(
        start, typed="BCDF-GHJK" if start.user_code != "BCDF-GHJK" else "BCDF-GHJL"
    ) == {
        "ok": False,
        "reason": "code_mismatch",
    }
    assert _approve(start, typed=start.user_code.lower().replace("-", ""))["ok"] is True
    row = _row(start)
    assert row.status == "approved"
    approved = [e for e in _events(audit_path) if e["event"] == "request.approved"]
    assert approved[0]["same_network"] is False
    assert approved[0]["code_typed"] is True
    assert approved[0]["approved_by"] == "trader"
    assert approved[0]["scopes"] == ["read:market"]


def test_the_third_mismatch_denies_the_request(audit_path):
    start = _start(ip=INTERNET_DEVICE)
    wrong = "BCDF-GHJK" if start.user_code != "BCDF-GHJK" else "BCDF-GHJL"
    assert _approve(start, typed=wrong)["reason"] == "code_mismatch"
    assert _approve(start, typed=wrong)["reason"] == "code_mismatch"
    assert _approve(start, typed=wrong)["reason"] == "denied"
    row = _row(start)
    assert row.status == "denied"
    assert row.deny_reason == "code_mismatch"
    assert row.code_mismatches == 3
    # Even the right code cannot approve it now.
    assert _approve(start, typed=start.user_code)["reason"] == "gone"
    events = _events(audit_path)
    attempts = [e["attempt"] for e in events if e["event"] == "request.code_mismatch"]
    assert attempts == [1, 2, 3]
    denied = [e for e in events if e["event"] == "request.denied"]
    assert denied[0]["reason"] == "code_mismatch"
    with pytest.raises(svc.DeviceFlowError) as err:
        svc.poll(device_code=start.device_code, client_id="openalgo-mobile", ip=INTERNET_DEVICE)
    assert err.value.error == "access_denied"


def test_same_network_needs_no_typed_code(audit_path):
    start = _start()
    assert _approve(start)["ok"] is True
    approved = [e for e in _events(audit_path) if e["event"] == "request.approved"]
    assert approved[0]["same_network"] is True
    assert approved[0]["code_typed"] is False


def test_trading_needs_no_authenticator_code(monkeypatch):
    from database import user_db

    def fail(*a, **k):
        raise AssertionError("the authenticator code must never be checked for a device approval")

    monkeypatch.setattr(user_db.User, "verify_totp", fail, raising=False)
    start = _start()
    assert _approve(start, scopes=("read:market", "write:orders"))["ok"] is True
    assert _row(start).granted_scopes == "read:market write:orders"


def test_trading_is_granted_only_when_posted():
    start = _start()
    assert _approve(start, scopes=("read:market", "read:account"))["ok"] is True
    assert "write:orders" not in _row(start).granted_scopes


@pytest.mark.parametrize(
    "scopes",
    [(), ("write:charts",), ("admin",), ("read:market", "write:charts"), "read:market", None],
)
def test_bad_scope_sets_are_refused(scopes):
    start = _start()
    result = svc.approve_request(
        user_code=start.user_code,
        scopes=scopes if scopes is None or isinstance(scopes, str) else list(scopes),
        typed_code=None,
        user="trader",
        ip=LAN_BROWSER,
        password_fresh=True,
    )
    assert result == {"ok": False, "reason": "invalid_scope"}
    assert _row(start).status == "pending"


def test_a_scope_the_device_did_not_ask_for_is_refused():
    start = _start(client_id="openalgo-tv")
    assert _approve(start, scopes=("read:market", "write:orders"))["reason"] == "invalid_scope"


def test_trading_with_writes_off_is_refused(monkeypatch):
    start = _start()
    monkeypatch.setenv("DEVICE_AUTH_WRITE_ENABLED", "False")
    assert _approve(start, scopes=("read:market", "write:orders"))["reason"] == "invalid_scope"
    assert _approve(start, scopes=("read:market",))["ok"] is True


def test_no_api_key_is_refused(monkeypatch):
    monkeypatch.setattr(svc, "_has_api_key", lambda username: False)
    start = _start()
    assert _approve(start)["reason"] == "no_api_key"


def test_approving_an_unknown_or_decided_code_is_gone():
    assert svc.approve_request(
        user_code="BCDF-GHJK",
        scopes=["read:market"],
        typed_code=None,
        user="trader",
        ip=LAN_BROWSER,
        password_fresh=True,
    ) == {"ok": False, "reason": "gone"}


def test_approval_records_the_approver():
    start = _start()
    _approve(start, ip=LAN_BROWSER)
    row = _row(start)
    assert row.approved_by == "trader"
    assert row.approver_ip == LAN_BROWSER
    assert row.approver_network == "local network"
    assert row.decided_at is not None


# --- deny ----------------------------------------------------------------------


def test_deny(audit_path):
    start = _start()
    assert svc.deny_request(user_code=start.user_code, username="trader", ip=LAN_BROWSER) is True
    assert _row(start).status == "denied"
    assert _row(start).deny_reason == "trader"
    assert svc.deny_request(user_code=start.user_code, username="trader", ip=LAN_BROWSER) is False
    denied = [e for e in _events(audit_path) if e["event"] == "request.denied"]
    assert denied[0]["reason"] == "trader"


# --- poll ----------------------------------------------------------------------


def _poll(start, client_id="openalgo-mobile"):
    return svc.poll(device_code=start.device_code, client_id=client_id, ip=LAN_DEVICE)


def test_polling_before_approval_is_pending(clock):
    start = _start()
    with pytest.raises(svc.DeviceFlowError) as err:
        _poll(start)
    assert err.value.error == "authorization_pending"
    assert err.value.status == 400


def test_polling_too_soon_slows_down_and_caps_at_60(clock):
    start = _start()
    with pytest.raises(svc.DeviceFlowError):
        _poll(start)
    intervals = []
    for _ in range(14):
        clock.advance(seconds=1)
        with pytest.raises(svc.DeviceFlowError) as err:
            _poll(start)
        assert err.value.error == "slow_down"
        intervals.append(err.value.interval)
    assert intervals[:3] == [10, 15, 20]
    assert max(intervals) == 60
    assert _row(start).interval_seconds == 60
    clock.advance(seconds=61)
    with pytest.raises(svc.DeviceFlowError) as err:
        _poll(start)
    assert err.value.error == "authorization_pending"


def test_polling_after_the_interval_is_not_slowed(clock):
    start = _start()
    for _ in range(3):
        with pytest.raises(svc.DeviceFlowError) as err:
            _poll(start)
        assert err.value.error == "authorization_pending"
        clock.advance(seconds=5)


def test_polling_after_expiry(clock):
    start = _start()
    clock.advance(minutes=10, seconds=1)
    with pytest.raises(svc.DeviceFlowError) as err:
        _poll(start)
    assert err.value.error == "expired_token"


def test_polling_after_deny(clock):
    start = _start()
    svc.deny_request(user_code=start.user_code, username="trader", ip=LAN_BROWSER)
    with pytest.raises(svc.DeviceFlowError) as err:
        _poll(start)
    assert err.value.error == "access_denied"


def test_polling_with_another_client_or_an_unknown_code(clock):
    start = _start()
    with pytest.raises(svc.DeviceFlowError) as err:
        _poll(start, client_id="openalgo-tv")
    assert err.value.error == "invalid_grant"
    with pytest.raises(svc.DeviceFlowError) as err:
        svc.poll(device_code="x" * 43, client_id="openalgo-mobile", ip=LAN_DEVICE)
    assert err.value.error == "invalid_grant"
    with pytest.raises(svc.DeviceFlowError) as err:
        svc.poll(device_code="", client_id="openalgo-mobile", ip=LAN_DEVICE)
    assert err.value.error == "invalid_request"
