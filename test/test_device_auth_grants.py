"""Device sign-in: devices, refresh rotation with reuse detection, and sign-out.

Design: docs/prd/device-auth.md, "Refresh token", "Revocation", "Connected
devices page" and "Data model and migration" (retention). M-4, M-5, M-9, I-5.

``signed_in_device`` is shared with later device sign-in test files.
"""

import calendar
import json
from datetime import datetime, timedelta

import pytest

from database import device_auth_db as db
from services import device_auth_service as svc
from test.test_device_auth_db import bind_device_db
from test.test_device_auth_requests import Clock
from test.test_device_auth_tokens import oauth_store  # noqa: F401
from utils import jsonl_audit
from utils.device_auth import audit, client_ip, codes, revocation_bus, tokens

LAN_DEVICE = "192.168.1.23"
LAN_BROWSER = "192.168.1.40"


@pytest.fixture
def clock(monkeypatch):
    c = Clock()
    monkeypatch.setattr(svc, "_utcnow", c)
    monkeypatch.setattr(tokens, "_now", lambda: calendar.timegm(c.now.utctimetuple()))
    return c


@pytest.fixture
def published(monkeypatch):
    sent = []
    monkeypatch.setattr(
        svc, "publish_device_revoked", lambda gid, user: sent.append((gid, user)) or True
    )
    return sent


@pytest.fixture
def audit_path(monkeypatch, tmp_path):
    path = tmp_path / "device_auth.jsonl"
    monkeypatch.setattr(audit, "_log", jsonl_audit.BoundedJsonlLog(path))
    return path


@pytest.fixture(autouse=True)
def env(monkeypatch, tmp_path, clock, audit_path, published, oauth_store):  # noqa: F811
    for key in ("DEVICE_AUTH_ENABLED", "DEVICE_AUTH_WRITE_ENABLED", "DEVICE_AUTH_TRUSTED_PROXIES"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr(client_ip, "_docker_gateway", lambda: None)
    monkeypatch.setattr(svc, "_has_api_key", lambda username: True)
    svc._reset_caches_for_tests()
    engine, session = bind_device_db(monkeypatch, tmp_path)
    yield
    svc._reset_caches_for_tests()
    session.remove()
    engine.dispose()


def _events(path, name=None):
    if not path.exists():
        return []
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    return [r for r in rows if name is None or r["event"] == name]


def approved_request(scopes=("read:market", "read:account"), client_id="openalgo-mobile"):
    start = svc.start_authorization(
        client_id=client_id,
        scope=None,
        device_name="Pixel 8",
        ip=LAN_DEVICE,
        host="192.168.1.20:5000",
        user_agent="test",
    )
    assert svc.approve_request(
        user_code=start.user_code,
        scopes=list(scopes),
        typed_code=None,
        user="trader",
        ip=LAN_BROWSER,
        password_fresh=True,
    ) == {"ok": True}
    return start


def signed_in_device(scopes=("read:market", "read:account"), client_id="openalgo-mobile"):
    start = approved_request(scopes, client_id)
    return svc.poll(device_code=start.device_code, client_id=client_id, ip=LAN_DEVICE)


def _refresh(token, client_id="openalgo-mobile", scope=None):
    return svc.refresh(refresh_token=token, client_id=client_id, scope=scope, ip=LAN_DEVICE)


def _grant(public_id):
    db.db_session.expire_all()
    return db.db_session.query(db.DeviceGrant).filter_by(public_id=public_id).one()


def _tokens(grant):
    return (
        db.db_session.query(db.DeviceRefreshToken)
        .filter_by(grant_id=grant.id)
        .order_by(db.DeviceRefreshToken.id)
        .all()
    )


# --- poll success -------------------------------------------------------------


def test_polling_an_approved_request_returns_the_token_response(audit_path):
    start = approved_request()
    body = svc.poll(device_code=start.device_code, client_id="openalgo-mobile", ip=LAN_DEVICE)
    assert set(body) == {
        "access_token",
        "token_type",
        "expires_in",
        "refresh_token",
        "scope",
        "device_id",
    }
    assert body["token_type"] == "Bearer"
    assert body["expires_in"] == 900
    assert body["refresh_token"].startswith("oadr_")
    assert body["scope"] == "read:market read:account"
    claims = tokens.verify_device_access_token(body["access_token"])
    assert claims["did"] == body["device_id"]
    assert claims["sub"] == "trader"
    assert claims["scope"] == "read:market read:account"
    grants = db.db_session.query(db.DeviceGrant).all()
    assert len(grants) == 1
    grant = grants[0]
    assert grant.public_id == body["device_id"]
    assert grant.username == "trader"
    assert grant.approved_ip == LAN_BROWSER
    assert grant.requested_ip == LAN_DEVICE
    assert grant.absolute_expires_at is None
    assert len(_tokens(grant)) == 1
    assert _tokens(grant)[0].token_digest == codes.digest(body["refresh_token"])
    req = db.db_session.query(db.DeviceAuthorization).one()
    assert req.status == "consumed"
    assert req.grant_id == grant.id
    issued = _events(audit_path, "token.issued")
    assert issued and issued[0]["device_id"] == grant.public_id
    text = audit_path.read_text(encoding="utf-8")
    assert body["refresh_token"] not in text and body["access_token"] not in text

    with pytest.raises(svc.DeviceFlowError) as err:
        svc.poll(device_code=start.device_code, client_id="openalgo-mobile", ip=LAN_DEVICE)
    assert err.value.error == "invalid_grant"
    assert db.db_session.query(db.DeviceGrant).count() == 1


# --- refresh rotation ---------------------------------------------------------------


def test_refresh_rotates(clock):
    first = signed_in_device()
    clock.advance(days=3)
    second = _refresh(first["refresh_token"])
    assert second["refresh_token"] != first["refresh_token"]
    assert second["device_id"] == first["device_id"]
    grant = _grant(first["device_id"])
    old, new = _tokens(grant)
    assert old.revoke_reason == "rotated"
    assert old.used_at == clock.now
    assert new.parent_id == old.id
    assert new.revoked_at is None
    assert grant.expires_at == clock.now + timedelta(days=30)
    assert grant.last_refresh_at == clock.now
    assert grant.last_used_via == "refresh"


def test_retry_grace_answers_once(clock, audit_path):
    first = signed_in_device()
    clock.advance(minutes=20)
    second = _refresh(first["refresh_token"])
    clock.advance(seconds=30)
    third = _refresh(first["refresh_token"])
    assert third["refresh_token"] not in (first["refresh_token"], second["refresh_token"])
    grant = _grant(first["device_id"])
    old, superseded, fresh = _tokens(grant)
    assert old.grace_used_at == clock.now
    assert superseded.revoke_reason == "superseded"
    assert fresh.parent_id == old.id and fresh.revoked_at is None
    assert [e["grace"] for e in _events(audit_path, "token.refreshed")] == [False, True]
    # The superseded successor no longer works and is treated as reuse.
    with pytest.raises(svc.DeviceFlowError):
        _refresh(second["refresh_token"])
    assert _grant(first["device_id"]).revoke_reason == "reuse_detected"


def test_a_second_presentation_within_the_grace_is_reuse(clock, published, audit_path):
    first = signed_in_device()
    _refresh(first["refresh_token"])
    clock.advance(seconds=10)
    _refresh(first["refresh_token"])
    clock.advance(seconds=10)
    with pytest.raises(svc.DeviceFlowError) as err:
        _refresh(first["refresh_token"])
    assert err.value.error == "invalid_grant"
    grant = _grant(first["device_id"])
    assert grant.revoke_reason == "reuse_detected"
    assert all(t.revoked_at is not None for t in _tokens(grant))
    assert (first["device_id"], "trader") in published
    assert _events(audit_path, "refresh.reuse_detected")
    assert svc.live_grant(first["device_id"]) is None


def test_another_client_cannot_use_the_grace(clock):
    first = signed_in_device()
    second = _refresh(first["refresh_token"])
    with pytest.raises(svc.DeviceFlowError) as err:
        _refresh(first["refresh_token"], client_id="openalgo-tv")
    assert err.value.error == "invalid_grant"
    grant = _grant(first["device_id"])
    assert grant.revoked_at is None
    assert _tokens(grant)[0].grace_used_at is None
    # The real successor still works.
    _refresh(second["refresh_token"])


def test_reuse_after_the_successor_was_used(clock):
    first = signed_in_device()
    second = _refresh(first["refresh_token"])
    clock.advance(seconds=5)
    _refresh(second["refresh_token"])
    with pytest.raises(svc.DeviceFlowError):
        _refresh(first["refresh_token"])
    assert _grant(first["device_id"]).revoke_reason == "reuse_detected"


def test_reuse_after_61_seconds(clock):
    first = signed_in_device()
    _refresh(first["refresh_token"])
    clock.advance(seconds=61)
    with pytest.raises(svc.DeviceFlowError):
        _refresh(first["refresh_token"])
    assert _grant(first["device_id"]).revoke_reason == "reuse_detected"


def test_refresh_may_narrow_but_never_widen(clock):
    first = signed_in_device(scopes=("read:market", "read:account"))
    narrowed = _refresh(first["refresh_token"], scope="read:market")
    assert narrowed["scope"] == "read:market"
    assert tokens.verify_device_access_token(narrowed["access_token"])["scope"] == "read:market"
    with pytest.raises(svc.DeviceFlowError) as err:
        _refresh(narrowed["refresh_token"], scope="read:market read:account")
    assert err.value.error == "invalid_scope"
    with pytest.raises(svc.DeviceFlowError) as err:
        _refresh(narrowed["refresh_token"], scope="read:market write:orders")
    assert err.value.error == "invalid_scope"
    # A refused widening does not burn the token.
    assert _refresh(narrowed["refresh_token"])["scope"] == "read:market"


def test_expired_refresh_token_is_invalid_grant(clock):
    first = signed_in_device()
    clock.advance(days=30, seconds=1)
    with pytest.raises(svc.DeviceFlowError) as err:
        _refresh(first["refresh_token"])
    assert err.value.error == "invalid_grant"


def test_revoked_grant_and_client_mismatch_are_invalid_grant(clock):
    first = signed_in_device()
    with pytest.raises(svc.DeviceFlowError) as err:
        _refresh(first["refresh_token"], client_id="openalgo-tv")
    assert err.value.error == "invalid_grant"
    with pytest.raises(svc.DeviceFlowError) as err:
        _refresh(first["refresh_token"], client_id="nobody")
    assert err.value.error == "invalid_client"
    svc.sign_out(first["device_id"], reason="signed_out")
    with pytest.raises(svc.DeviceFlowError) as err:
        _refresh(first["refresh_token"])
    assert err.value.error == "invalid_grant"
    with pytest.raises(svc.DeviceFlowError) as err:
        _refresh("oadr_unknown")
    assert err.value.error == "invalid_grant"
    with pytest.raises(svc.DeviceFlowError) as err:
        _refresh("")
    assert err.value.error == "invalid_request"


def test_a_trading_grant_ends_after_90_days(clock):
    trading = signed_in_device(scopes=("read:market", "write:orders"))
    reading = signed_in_device(scopes=("read:market",))
    grant = _grant(trading["device_id"])
    assert grant.absolute_expires_at == grant.created_at + timedelta(days=90)
    assert _grant(reading["device_id"]).absolute_expires_at is None
    t_token, r_token = trading["refresh_token"], reading["refresh_token"]
    for _ in range(8):
        clock.advance(days=10)
        t_token = _refresh(t_token)["refresh_token"]
        r_token = _refresh(r_token)["refresh_token"]
    clock.advance(days=9, hours=23)
    t_token = _refresh(t_token)["refresh_token"]
    clock.advance(hours=1)
    with pytest.raises(svc.DeviceFlowError) as err:
        _refresh(t_token)
    assert err.value.error == "invalid_grant"
    assert _grant(trading["device_id"]).revoke_reason == "trading_period_ended"
    # A read-only grant keeps rolling.
    assert _refresh(r_token)["device_id"] == reading["device_id"]
    recent = svc.list_devices("trader")["recent"]
    assert [d["reason"] for d in recent if d["device_id"] == trading["device_id"]] == [
        "trading_period_ended"
    ]


def test_access_tokens_never_outlive_the_trading_period(clock):
    trading = signed_in_device(scopes=("read:market", "write:orders"))
    token = trading["refresh_token"]
    for _ in range(4):
        clock.advance(days=20)
        token = _refresh(token)["refresh_token"]
    clock.advance(days=9, hours=23, minutes=55)
    body = _refresh(token)
    assert body["expires_in"] == 300
    claims = tokens.verify_device_access_token(body["access_token"])
    absolute = _grant(trading["device_id"]).absolute_expires_at
    assert claims["exp"] == calendar.timegm(absolute.utctimetuple())
    refresh_row = _tokens(_grant(trading["device_id"]))[-1]
    assert refresh_row.expires_at <= absolute


# --- sign-out --------------------------------------------------------------------------


def test_sign_out_revokes_the_grant_and_its_tokens(published, audit_path):
    first = signed_in_device()
    assert svc.live_grant(first["device_id"]) is not None
    assert svc.sign_out(first["device_id"], reason="signed_out") is True
    grant = _grant(first["device_id"])
    assert grant.revoke_reason == "signed_out"
    assert all(t.revoked_at is not None for t in _tokens(grant))
    assert svc.live_grant(first["device_id"]) is None
    assert published == [(first["device_id"], "trader")]
    assert _events(audit_path, "device.signed_out")[0]["reason"] == "signed_out"
    assert svc.sign_out(first["device_id"], reason="signed_out") is False
    assert svc.sign_out("unknown", reason="signed_out") is False


def test_sign_out_invalidates_strictly_after_the_commit(monkeypatch):
    first = signed_in_device()
    order = []
    real_commit = db.db_session.commit
    real_invalidate = svc.grant_cache.invalidate

    def commit():
        order.append("commit")
        return real_commit()

    def invalidate(key=None):
        order.append("invalidate")
        return real_invalidate(key)

    monkeypatch.setattr(db.db_session, "commit", commit)
    monkeypatch.setattr(svc.grant_cache, "invalidate", invalidate)
    svc.sign_out(first["device_id"], reason="signed_out")
    assert order.index("invalidate") > order.index("commit")


def test_sign_out_all(published):
    a = signed_in_device()
    b = signed_in_device(client_id="openalgo-tv")
    assert svc.sign_out_all("trader", reason="password_changed") == 2
    for body in (a, b):
        assert _grant(body["device_id"]).revoke_reason == "password_changed"
        assert svc.live_grant(body["device_id"]) is None
    assert {g for g, _ in published} == {a["device_id"], b["device_id"]}
    assert svc.sign_out_all("trader", reason="password_changed") == 0


def test_sign_out_all_can_replace_the_signing_key(monkeypatch, audit_path):
    body = signed_in_device()
    called = []
    monkeypatch.setattr(svc.tokens, "replace_signing_key_now", lambda: called.append(1) or "kid")
    svc.sign_out_all("trader", reason="signed_out", replace_signing_key=True)
    assert called == [1]
    assert _events(audit_path, "signing_key.replaced")[0]["by"] == "trader"
    assert _grant(body["device_id"]).revoked_at is not None


def test_sign_out_by_refresh(published):
    body = signed_in_device()
    svc.sign_out_by_refresh(body["refresh_token"], "openalgo-tv")
    assert _grant(body["device_id"]).revoked_at is None
    svc.sign_out_by_refresh(body["refresh_token"], "openalgo-mobile")
    assert _grant(body["device_id"]).revoke_reason == "device_signed_out"
    svc.sign_out_by_refresh("oadr_nothing", "openalgo-mobile")
    svc.sign_out_by_refresh("", "openalgo-mobile")


# --- live grant cache ------------------------------------------------------------------


def test_live_grant_is_cached_and_owned(monkeypatch):
    body = signed_in_device(scopes=("read:market", "write:orders"))
    snap = svc.live_grant(body["device_id"])
    assert snap.username == "trader"
    assert snap.client_id == "openalgo-mobile"
    assert snap.scopes == frozenset({"read:market", "write:orders"})
    loads = []
    real = svc._load_grant
    monkeypatch.setattr(svc, "_load_grant", lambda gid: loads.append(gid) or real(gid))
    svc.live_grant(body["device_id"])
    assert loads == []
    assert svc.live_grant("nobody") is None


def test_live_grant_refuses_a_grant_past_its_trading_period(clock):
    body = signed_in_device(scopes=("read:market", "write:orders"))
    assert svc.live_grant(body["device_id"]) is not None
    clock.advance(days=90, seconds=1)
    assert svc.live_grant(body["device_id"]) is None


# --- list ----------------------------------------------------------------------------


def test_list_devices(clock):
    body = signed_in_device(scopes=("read:market", "write:orders"))
    other = signed_in_device()
    svc.sign_out(other["device_id"], reason="signed_out")
    listing = svc.list_devices("trader")
    (row,) = listing["active"]
    assert row["device_id"] == body["device_id"]
    assert row["device_name"] == "Pixel 8"
    assert row["client_name"] == "OpenAlgo Mobile"
    assert row["scopes"] == ["read:market", "write:orders"]
    assert row["scope_labels"] == ["Market data", "Trading"]
    assert row["new"] is True
    assert row["approved_ip"] == LAN_BROWSER
    assert row["approved_network"] == "local network"
    assert row["requested_ip"] == LAN_DEVICE
    assert row["requested_network"] == "local network"
    assert row["lapses_at"].startswith("2026-12-28")
    assert row["trading_ends_at"].startswith("2027-02-26")
    (gone,) = listing["recent"]
    assert gone["device_id"] == other["device_id"]
    assert gone["reason"] == "signed_out"
    clock.advance(hours=25)
    assert svc.list_devices("trader")["active"][0]["new"] is False
    assert svc.list_devices("someone_else") == {"active": [], "recent": []}


def test_a_lapsed_device_is_listed_as_lapsed(clock):
    body = signed_in_device()
    clock.advance(days=31)
    listing = svc.list_devices("trader")
    assert listing["active"] == []
    assert [d["reason"] for d in listing["recent"]] == ["lapsed"]
    assert svc.live_grant(body["device_id"]) is None


# --- touch ---------------------------------------------------------------------------


def test_touch_writes_at_most_once_a_minute(clock, monkeypatch):
    body = signed_in_device()
    writes = []
    real = svc._write_touch
    monkeypatch.setattr(svc, "_write_touch", lambda *a, **k: writes.append(a) or real(*a, **k))
    svc.touch(body["device_id"], ip="192.168.1.50", via="api")
    svc.touch(body["device_id"], ip="192.168.1.50", via="api")
    clock.advance(seconds=30)
    svc.touch(body["device_id"], ip="192.168.1.50", via="ws")
    assert len(writes) == 1
    grant = _grant(body["device_id"])
    assert grant.last_used_ip == "192.168.1.50"
    assert grant.last_used_via == "api"
    clock.advance(seconds=31)
    svc.touch(body["device_id"], ip="192.168.1.51", via="ws")
    assert len(writes) == 2
    assert _grant(body["device_id"]).last_used_via == "ws"


# --- retention -----------------------------------------------------------------------


def test_purge_expired_removes_exactly_what_the_rules_name(clock):
    keep = signed_in_device()
    revoked = signed_in_device()
    svc.sign_out(revoked["device_id"], reason="signed_out")
    approved_request()
    session = db.db_session
    rotated = _refresh(keep["refresh_token"])

    # Requests older than a day go; devices stay.
    clock.advance(days=1, seconds=1)
    counts = svc.purge_expired()
    assert counts["requests"] == 3
    assert session.query(db.DeviceAuthorization).count() == 0
    assert session.query(db.DeviceGrant).count() == 2

    # The kept device is used again before it lapses.
    clock.advance(days=28)
    _refresh(rotated["refresh_token"])
    assert len(_tokens(_grant(keep["device_id"]))) == 3

    # Revoked more than 30 days ago: that grant and its tokens go.
    clock.advance(days=1)
    counts = svc.purge_expired()
    assert counts["grants"] == 1
    assert {g.public_id for g in session.query(db.DeviceGrant).all()} == {keep["device_id"]}
    revoked_tokens = (
        session.query(db.DeviceRefreshToken)
        .filter(db.DeviceRefreshToken.grant_id != _grant(keep["device_id"]).id)
        .count()
    )
    assert revoked_tokens == 0
    # The kept device's first token, rotated 30 days ago, stays until 31.
    assert len(_tokens(_grant(keep["device_id"]))) == 3

    clock.advance(days=1)
    svc.purge_expired()
    remaining = _tokens(_grant(keep["device_id"]))
    assert len(remaining) == 2
    assert remaining[-1].revoked_at is None


def test_purge_removes_a_grant_lapsed_more_than_30_days_ago(clock):
    signed_in_device()
    clock.advance(days=61)
    counts = svc.purge_expired()
    assert counts["grants"] == 1
    assert db.db_session.query(db.DeviceRefreshToken).count() == 0


def test_a_new_sign_in_request_runs_the_retention(clock):
    approved_request()
    clock.advance(days=1, seconds=1)
    svc.start_authorization(
        client_id="openalgo-tv",
        scope=None,
        device_name="TV",
        ip="192.168.1.60",
        host="192.168.1.20:5000",
        user_agent="t",
    )
    assert db.db_session.query(db.DeviceAuthorization).count() == 1
