"""Device sign-in races, under real threads, staged at the write.

CLAUDE.md "Tests for a race land the competing writer at the write": each
competitor is released at the compare-and-set itself (``claim_in``) or at the
cache fill, never before the last check. Every scenario runs twice: once with
the guard removed, which must show the defect (so the test cannot pass
vacuously), and once on the real code, which must not.

Design: docs/prd/device-auth.md, "Token", "Rotation on every refresh" and I-5.
These need no gunicorn: plain threads on a scratch SQLite file.
"""

import threading

import pytest

from database import device_auth_db as db
from services import device_auth_service as svc
from test.test_device_auth_db import bind_device_db
from test.test_device_auth_grants import approved_request, signed_in_device
from test.test_device_auth_tokens import oauth_store  # noqa: F401
from utils import jsonl_audit, oauth_keys
from utils.device_auth import audit, client_ip

LAN_DEVICE = "192.168.1.23"
TIMEOUT = 20

REAL_CLAIM_IN = db.claim_in


def _unguarded_claim_in(session, model, row_id, *, where, values):
    """The defect: an update that ignores what the row must still be."""
    return (
        session.query(model).filter(model.id == row_id).update(values, synchronize_session=False)
        == 1
    )


@pytest.fixture(autouse=True)
def env(monkeypatch, tmp_path, oauth_store):  # noqa: F811
    for key in ("DEVICE_AUTH_ENABLED", "DEVICE_AUTH_WRITE_ENABLED", "DEVICE_AUTH_TRUSTED_PROXIES"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr(client_ip, "_docker_gateway", lambda: None)
    monkeypatch.setattr(svc, "_has_api_key", lambda username: True)
    monkeypatch.setattr(svc, "publish_device_revoked", lambda gid, user: True)
    monkeypatch.setattr(audit, "_log", jsonl_audit.BoundedJsonlLog(tmp_path / "audit.jsonl"))
    svc._reset_caches_for_tests()
    engine, session = bind_device_db(monkeypatch, tmp_path)
    oauth_keys.ensure_signing_key()
    yield
    svc._reset_caches_for_tests()
    session.remove()
    engine.dispose()


def _staged_claim(monkeypatch, *, guarded, parties, when=lambda values: True):
    """Make the matching claims of ``parties`` threads meet at the write."""
    barrier = threading.Barrier(parties, timeout=TIMEOUT)
    inner = REAL_CLAIM_IN if guarded else _unguarded_claim_in

    def staged(session, model, row_id, *, where, values):
        if when(values):
            barrier.wait()
        return inner(session, model, row_id, where=where, values=values)

    monkeypatch.setattr(db, "claim_in", staged)


def _run(*targets):
    results = [None] * len(targets)

    def wrap(i, fn):
        try:
            results[i] = ("ok", fn())
        except Exception as exc:  # noqa: BLE001 - the outcome is what is compared
            results[i] = ("error", exc)
        finally:
            db.db_session.remove()

    threads = [
        threading.Thread(target=wrap, args=(i, fn), name=f"device-race-{i}")
        for i, fn in enumerate(targets)
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join(TIMEOUT)
        assert not t.is_alive(), "a racing thread did not finish"
    return results


def _live_refresh_tokens(grant_public_id):
    db.db_session.expire_all()
    grant = db.db_session.query(db.DeviceGrant).filter_by(public_id=grant_public_id).one()
    return (
        db.db_session.query(db.DeviceRefreshToken)
        .filter_by(grant_id=grant.id, revoked_at=None)
        .count()
    )


@pytest.mark.parametrize("guarded", [False, True], ids=["without-guard", "real"])
def test_two_polls_of_one_approved_code(monkeypatch, guarded):
    start = approved_request()
    _staged_claim(
        monkeypatch, guarded=guarded, parties=2, when=lambda v: v.get("status") == "consumed"
    )

    def poll():
        return svc.poll(device_code=start.device_code, client_id="openalgo-mobile", ip=LAN_DEVICE)

    # Two polls inside one interval would be slowed down before the claim;
    # this race is about the claim, so let both through the interval check.
    db.db_session.query(db.DeviceAuthorization).update({"interval_seconds": -1})
    db.db_session.commit()
    results = _run(poll, poll)
    winners = [r for r in results if r[0] == "ok"]
    db.db_session.expire_all()
    grants = db.db_session.query(db.DeviceGrant).count()
    if guarded:
        assert len(winners) == 1
        assert grants == 1
        loser = next(r for r in results if r[0] == "error")[1]
        assert getattr(loser, "error", None) == "invalid_grant"
    else:
        assert grants == 2, "the race was not staged: the unguarded claim should let both win"


@pytest.mark.parametrize("guarded", [False, True], ids=["without-guard", "real"])
def test_two_refreshes_of_one_current_token(monkeypatch, guarded):
    body = signed_in_device()
    _staged_claim(
        monkeypatch, guarded=guarded, parties=2, when=lambda v: v.get("revoke_reason") == "rotated"
    )

    def refresh():
        return svc.refresh(
            refresh_token=body["refresh_token"],
            client_id="openalgo-mobile",
            scope=None,
            ip=LAN_DEVICE,
        )

    results = _run(refresh, refresh)
    live = _live_refresh_tokens(body["device_id"])
    if guarded:
        assert live == 1
        assert sum(1 for r in results if r[0] == "ok") <= 2
        db.db_session.expire_all()
        grant = db.db_session.query(db.DeviceGrant).filter_by(public_id=body["device_id"]).one()
        graces = (
            db.db_session.query(db.DeviceRefreshToken)
            .filter(
                db.DeviceRefreshToken.grant_id == grant.id,
                db.DeviceRefreshToken.grace_used_at.isnot(None),
            )
            .count()
        )
        assert graces <= 1
    else:
        assert live == 2, "the race was not staged: both rotations should leave a live successor"


@pytest.mark.parametrize("guarded", [False, True], ids=["without-guard", "real"])
def test_a_sign_out_during_the_cache_fill(monkeypatch, guarded):
    body = signed_in_device()
    public_id = body["device_id"]
    svc.grant_cache.invalidate()
    real_load = svc._load_grant

    def load_then_sign_out(gid):
        snapshot = real_load(gid)
        assert snapshot is not None
        # The sign-out commits on its own thread after the row was read and
        # before get_or_load stores it.
        _run(lambda: svc.sign_out(gid, reason="signed_out"))
        return snapshot

    monkeypatch.setattr(svc, "_load_grant", load_then_sign_out)
    if not guarded:
        cache = svc.grant_cache

        absent = object()

        def naive_get_or_load(key, loader, should_cache=None):
            value = cache.get(key, absent)
            if value is not absent:
                return value
            value = loader()
            cache[key] = value
            return value

        monkeypatch.setattr(cache, "get_or_load", naive_get_or_load)
    first = svc.live_grant(public_id)
    assert first is not None  # its own caller asked before the sign-out
    monkeypatch.setattr(svc, "_load_grant", real_load)
    after = svc.live_grant(public_id)
    if guarded:
        assert after is None
    else:
        assert after is not None, "the race was not staged: the naive fill should keep it live"


@pytest.mark.parametrize("guarded", [False, True], ids=["without-guard", "real"])
def test_a_sign_out_between_a_refreshs_lookup_and_its_claim(monkeypatch, guarded):
    body = signed_in_device()
    inner = REAL_CLAIM_IN if guarded else _unguarded_claim_in
    fired = []

    def sign_out_first(session, model, row_id, *, where, values):
        if values.get("revoke_reason") == "rotated" and not fired:
            fired.append(1)
            _run(lambda: svc.sign_out(body["device_id"], reason="signed_out"))
        return inner(session, model, row_id, where=where, values=values)

    monkeypatch.setattr(db, "claim_in", sign_out_first)
    (outcome,) = _run(
        lambda: svc.refresh(
            refresh_token=body["refresh_token"],
            client_id="openalgo-mobile",
            scope=None,
            ip=LAN_DEVICE,
        )
    )
    live = _live_refresh_tokens(body["device_id"])
    if guarded:
        assert outcome[0] == "error"
        assert outcome[1].error == "invalid_grant"
        assert live == 0
    else:
        assert live == 1, "the race was not staged: the unguarded claim should rotate anyway"


@pytest.mark.parametrize("guarded", [False, True], ids=["without-guard", "real"])
def test_an_approval_and_a_deny_at_once(monkeypatch, guarded):
    start = svc.start_authorization(
        client_id="openalgo-mobile",
        scope=None,
        device_name="Pixel 8",
        ip=LAN_DEVICE,
        host="192.168.1.20:5000",
        user_agent="t",
    )
    _staged_claim(
        monkeypatch,
        guarded=guarded,
        parties=2,
        when=lambda v: v.get("status") in ("approved", "denied"),
    )

    def approve():
        return svc.approve_request(
            user_code=start.user_code,
            scopes=["read:market"],
            typed_code=None,
            user="trader",
            ip="192.168.1.40",
            password_fresh=True,
        )["ok"]

    def deny():
        return svc.deny_request(user_code=start.user_code, username="trader", ip="192.168.1.40")

    results = _run(approve, deny)
    successes = [r[1] for r in results if r[0] == "ok" and r[1] is True]
    db.db_session.expire_all()
    status = db.db_session.query(db.DeviceAuthorization).one().status
    if guarded:
        assert len(successes) == 1
        assert status in ("approved", "denied")
        assert (status == "approved") == (results[0][1] is True)
    else:
        assert len(successes) == 2, "the race was not staged: both decisions should report success"
