"""Device sign-in: access tokens, key trust and the emergency key replacement.

Design: docs/prd/device-auth.md, "Tokens" and "Keyed digests and key trust"
(I-7). Remote MCP must not be affected: its tokens keep verifying where they do
today (``utils.oauth_tokens.verify_access_token``, which ``/mcp`` calls) and are
refused by the device verifier, which the /api/v1 gate and the WebSocket proxy
call; an install whose MCP signing key exists before this feature keeps it.

``oauth_store`` is shared with the other device sign-in test files: it points
Remote MCP's tables and key directory at ``tmp_path``.
"""

import json
import time
from datetime import datetime, timedelta

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from flask import Flask
from joserfc import jwt
from joserfc.jwk import RSAKey

from database import oauth_db
from utils import oauth_keys, oauth_tokens
from utils.device_auth import tokens

MCP_URL = "https://demo.openalgo.in"


@pytest.fixture
def oauth_store(monkeypatch, tmp_path):
    """Remote MCP's tables in a scratch database and its keys in a scratch dir."""
    from database.engine_factory import create_db_engine

    engine = create_db_engine(f"sqlite:///{tmp_path / 'oauth.db'}")
    original_bind = oauth_db.db_session.session_factory.kw.get("bind")
    oauth_db.db_session.remove()
    oauth_db.db_session.configure(bind=engine)
    oauth_db.Base.metadata.create_all(bind=engine)
    keys_dir = tmp_path / "keys"
    monkeypatch.setattr(oauth_keys, "KEYS_DIR", keys_dir)
    monkeypatch.setenv("MCP_PUBLIC_URL", MCP_URL)
    tokens._reset_key_cache_for_tests()
    yield keys_dir
    tokens._reset_key_cache_for_tests()
    oauth_db.db_session.remove()
    oauth_db.db_session.configure(bind=original_bind)
    engine.dispose()


def _issue(**overrides):
    values = {
        "username": "trader",
        "client_id": "openalgo-mobile",
        "grant_public_id": "gid-1",
        "scope": "read:account read:market",
        "not_after": None,
    }
    values.update(overrides)
    return tokens.issue_device_access_token(**values)


def _attacker_key(kid):
    private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = private.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )
    key = RSAKey.import_key(pem, parameters={"kid": kid})
    public = key.as_dict(private=False)
    public.update({"use": "sig", "alg": "RS256", "kid": kid})
    return pem, key, public


def _device_claims(**overrides):
    now = int(time.time())
    claims = {
        "iss": tokens.DEVICE_ISSUER,
        "aud": tokens.DEVICE_AUDIENCE,
        "sub": "trader",
        "client_id": "openalgo-mobile",
        "did": "gid-1",
        "scope": "read:market",
        "iat": now,
        "exp": now + 900,
        "jti": "j",
    }
    claims.update(overrides)
    return claims


def _signed_with_active(claims, header_overrides=None):
    row = oauth_keys.ensure_signing_key()
    key = RSAKey.import_key(oauth_keys.load_private_pem(row), parameters={"kid": row.kid})
    header = {"alg": "RS256", "kid": row.kid, "typ": "at+jwt"}
    header.update(header_overrides or {})
    return jwt.encode(header, claims, key)


# --- issue and verify -----------------------------------------------------------


def test_an_issued_token_verifies_and_carries_every_claim(oauth_store):
    token, expires_in, jti = _issue()
    assert expires_in == 900
    claims = tokens.verify_device_access_token(token)
    assert claims["iss"] == "urn:openalgo:device-auth"
    assert claims["aud"] == "urn:openalgo:api"
    assert claims["sub"] == "trader"
    assert claims["client_id"] == "openalgo-mobile"
    assert claims["did"] == "gid-1"
    assert claims["scope"] == "read:account read:market"
    assert claims["jti"] == jti
    assert claims["exp"] - claims["iat"] == 900
    from joserfc import jws

    header = jws.extract_compact(token.encode()).protected
    assert header["typ"] == "at+jwt"
    assert header["alg"] == "RS256"
    assert header["kid"] == oauth_keys.ensure_signing_key().kid


def test_exp_never_passes_not_after(oauth_store):
    not_after = int(time.time()) + 120
    token, expires_in, _ = _issue(not_after=not_after)
    claims = tokens.verify_device_access_token(token)
    assert claims["exp"] == not_after
    assert expires_in <= 120


def test_a_not_after_in_the_past_issues_nothing(oauth_store):
    with pytest.raises(ValueError):
        _issue(not_after=int(time.time()) - 1)


def test_the_signing_key_is_created_with_mcp_off(oauth_store, monkeypatch):
    monkeypatch.delenv("MCP_HTTP_ENABLED", raising=False)
    assert oauth_db.get_active_signing_key() is None
    _issue()
    assert oauth_db.get_active_signing_key() is not None


# --- MCP and device tokens are not interchangeable ------------------------------


def test_a_real_mcp_token_is_refused_by_the_device_verifier(oauth_store):
    mcp_token, _, _ = oauth_tokens.issue_access_token(
        user_id=1, client_id="claude", scope="read:market"
    )
    # It still verifies where /mcp checks it.
    assert oauth_tokens.verify_access_token(mcp_token)["client_id"] == "claude"
    with pytest.raises(tokens.DeviceTokenError) as err:
        tokens.verify_device_access_token(mcp_token)
    assert err.value.kind == "wrong_token"


def test_a_device_token_is_refused_by_the_mcp_verifier(oauth_store):
    token, _, _ = _issue()
    with pytest.raises(oauth_tokens.AccessTokenError):
        oauth_tokens.verify_access_token(token)


def test_mcp_route_accepts_its_own_token_and_refuses_a_device_token(
    oauth_store, monkeypatch, tmp_path
):
    import blueprints.mcp_http as mcp_http
    from limiter import limiter

    monkeypatch.setattr(mcp_http, "init_http_transport", lambda: None)
    monkeypatch.setattr(mcp_http, "_AUDIT_PATH", tmp_path / "mcp.jsonl")
    app = Flask(__name__)
    app.config["TESTING"] = True
    app.config["RATELIMIT_ENABLED"] = False
    limiter.init_app(app)
    app.register_blueprint(mcp_http.mcp_http_bp)
    client = app.test_client()
    ping = {"jsonrpc": "2.0", "id": 1, "method": "ping"}

    mcp_token, _, _ = oauth_tokens.issue_access_token(
        user_id=1, client_id="claude", scope="read:market"
    )
    ok = client.post("/mcp", json=ping, headers={"Authorization": f"Bearer {mcp_token}"})
    assert ok.status_code == 200
    assert ok.get_json()["result"] == {}

    device_token, _, _ = _issue()
    refused = client.post("/mcp", json=ping, headers={"Authorization": f"Bearer {device_token}"})
    assert refused.status_code == 401


def test_an_mcp_key_from_before_this_feature_keeps_working(oauth_store):
    """An install that already ran Remote MCP: its key is reused, never replaced."""
    row, path = oauth_keys.generate_keypair()
    before = {
        "kid": row.kid,
        "public_jwk": row.public_jwk,
        "private_path": row.private_path,
        "is_active": row.is_active,
    }
    pem_before = open(path, "rb").read()
    mcp_token, _, _ = oauth_tokens.issue_access_token(
        user_id=1, client_id="claude", scope="read:market write:orders"
    )

    device_token, _, _ = _issue()
    assert tokens.verify_device_access_token(device_token)["sub"] == "trader"

    from joserfc import jws

    assert jws.extract_compact(device_token.encode()).protected["kid"] == row.kid
    oauth_db.db_session.expire_all()
    rows = oauth_db.OAuthSigningKey.query.all()
    assert len(rows) == 1
    after = rows[0]
    assert {
        "kid": after.kid,
        "public_jwk": after.public_jwk,
        "private_path": after.private_path,
        "is_active": after.is_active,
    } == before
    assert after.rotated_at is None
    assert open(path, "rb").read() == pem_before
    assert oauth_tokens.verify_access_token(mcp_token)["client_id"] == "claude"
    assert [k["kid"] for k in oauth_keys.public_jwks()["keys"]] == [row.kid]


# --- tampered tokens ---------------------------------------------------------------


def test_mcp_audience_typ_jwt_and_wrong_issuer_are_refused(oauth_store):
    for claims, header in [
        (_device_claims(aud=f"{MCP_URL}/mcp"), None),
        (_device_claims(iss=MCP_URL), None),
        (_device_claims(), {"typ": "JWT"}),
        (_device_claims(aud=[tokens.DEVICE_AUDIENCE, "other"]), None),
    ]:
        token = _signed_with_active(claims, header)
        with pytest.raises(tokens.DeviceTokenError) as err:
            tokens.verify_device_access_token(token)
        assert err.value.kind == "wrong_token"


@pytest.mark.parametrize("missing", ["sub", "did", "exp", "client_id", "scope", "jti"])
def test_a_token_missing_a_claim_is_refused(oauth_store, missing):
    claims = _device_claims()
    del claims[missing]
    with pytest.raises(tokens.DeviceTokenError) as err:
        tokens.verify_device_access_token(_signed_with_active(claims))
    assert err.value.kind == "wrong_token"


def test_alg_none_is_refused_as_a_bad_signature(oauth_store):
    import base64

    row = oauth_keys.ensure_signing_key()

    def b64(obj):
        return base64.urlsafe_b64encode(json.dumps(obj).encode()).rstrip(b"=").decode()

    token = f"{b64({'alg': 'none', 'kid': row.kid, 'typ': 'at+jwt'})}.{b64(_device_claims())}."
    with pytest.raises(tokens.DeviceTokenError) as err:
        tokens.verify_device_access_token(token)
    assert err.value.kind == "bad_signature"


def test_hs256_signed_with_the_public_key_is_refused(oauth_store):
    import base64
    import hashlib
    import hmac

    row = oauth_keys.ensure_signing_key()
    public_pem = RSAKey.import_key(oauth_keys.load_private_pem(row)).public_key.public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    )

    def b64(raw):
        return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()

    head = b64(json.dumps({"alg": "HS256", "kid": row.kid, "typ": "at+jwt"}).encode())
    body = b64(json.dumps(_device_claims()).encode())
    sig = hmac.new(public_pem, f"{head}.{body}".encode(), hashlib.sha256).digest()
    token = f"{head}.{body}.{b64(sig)}"
    with pytest.raises(tokens.DeviceTokenError) as err:
        tokens.verify_device_access_token(token)
    assert err.value.kind == "bad_signature"


@pytest.mark.parametrize("junk", ["", "abc", "a.b.c", "x" * 10000, "eyJhbGciOiJSUzI1NiJ9.e30.sig"])
def test_junk_is_malformed_or_a_bad_signature(oauth_store, junk):
    with pytest.raises(tokens.DeviceTokenError) as err:
        tokens.verify_device_access_token(junk)
    assert err.value.kind in {"malformed", "bad_signature"}


def test_a_flipped_signature_is_a_bad_signature(oauth_store):
    token, _, _ = _issue()
    head, body, sig = token.split(".")
    flipped = sig[:-2] + ("A" if sig[-2] != "A" else "B") + sig[-1]
    with pytest.raises(tokens.DeviceTokenError) as err:
        tokens.verify_device_access_token(f"{head}.{body}.{flipped}")
    assert err.value.kind == "bad_signature"


def test_expiry_and_leeway(oauth_store, monkeypatch):
    token, _, _ = _issue()
    exp = tokens.verify_device_access_token(token)["exp"]
    monkeypatch.setattr(tokens, "_now", lambda: exp + 29)
    assert tokens.verify_device_access_token(token)["sub"] == "trader"
    monkeypatch.setattr(tokens, "_now", lambda: exp + 31)
    with pytest.raises(tokens.DeviceTokenError) as err:
        tokens.verify_device_access_token(token)
    assert err.value.kind == "expired"


# --- key trust (I-7) -------------------------------------------------------------


def _plant(kid, public_jwk, private_path, active=False):
    oauth_db.db_session.add(
        oauth_db.OAuthSigningKey(
            kid=kid,
            algorithm="RS256",
            public_jwk=json.dumps(public_jwk),
            private_path=str(private_path),
            is_active=active,
            created_at=datetime.utcnow(),
            rotated_at=datetime.utcnow() if not active else None,
        )
    )
    oauth_db.db_session.commit()


def _attacker_token(key, kid):
    return jwt.encode({"alg": "RS256", "kid": kid, "typ": "at+jwt"}, _device_claims(), key)


def test_a_planted_key_outside_the_keys_dir_is_refused(oauth_store, tmp_path):
    oauth_keys.ensure_signing_key()
    pem, key, public = _attacker_key("evil")
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    (outside / "evil.pem").write_bytes(pem)
    _plant("evil", public, outside / "evil.pem")
    tokens._reset_key_cache_for_tests()
    assert "evil" not in {k.kid for k in tokens.trusted_public_keys().keys}
    with pytest.raises(tokens.DeviceTokenError) as err:
        tokens.verify_device_access_token(_attacker_token(key, "evil"))
    assert err.value.kind == "bad_signature"


def test_a_planted_key_pointing_at_a_real_key_file_is_refused(oauth_store):
    real = oauth_keys.ensure_signing_key()
    _pem, key, public = _attacker_key("evil")
    _plant("evil", public, real.private_path)
    tokens._reset_key_cache_for_tests()
    with pytest.raises(tokens.DeviceTokenError) as err:
        tokens.verify_device_access_token(_attacker_token(key, "evil"))
    assert err.value.kind == "bad_signature"


def test_a_rewritten_public_jwk_on_the_real_row_is_refused(oauth_store):
    real = oauth_keys.ensure_signing_key()
    _pem, key, public = _attacker_key(real.kid)
    oauth_db.OAuthSigningKey.query.filter_by(kid=real.kid).update(
        {"public_jwk": json.dumps(public)}
    )
    oauth_db.db_session.commit()
    tokens._reset_key_cache_for_tests()
    with pytest.raises(tokens.DeviceTokenError):
        tokens.verify_device_access_token(_attacker_token(key, real.kid))


def test_a_planted_file_inside_the_keys_dir_needs_file_access(oauth_store):
    """Only a writer of the keys directory can add a trusted key; the row alone never does."""
    oauth_keys.ensure_signing_key()
    pem, key, public = _attacker_key("evil")
    _plant("evil", public, oauth_store / "missing.pem")
    tokens._reset_key_cache_for_tests()
    with pytest.raises(tokens.DeviceTokenError):
        tokens.verify_device_access_token(_attacker_token(key, "evil"))


def test_a_symlink_out_of_the_keys_dir_is_refused(oauth_store, tmp_path):
    oauth_keys.ensure_signing_key()
    pem, key, public = _attacker_key("evil")
    outside = tmp_path / "out.pem"
    outside.write_bytes(pem)
    link = oauth_store / "evil.pem"
    try:
        link.symlink_to(outside)
    except OSError as exc:
        if getattr(exc, "winerror", None) != 1314:
            raise
        pytest.skip("This Windows account cannot create symbolic links.")
    _plant("evil", public, link)
    tokens._reset_key_cache_for_tests()
    with pytest.raises(tokens.DeviceTokenError):
        tokens.verify_device_access_token(_attacker_token(key, "evil"))


def test_unknown_kid_reloads_are_throttled(oauth_store, monkeypatch):
    oauth_keys.ensure_signing_key()
    _pem, key, _public = _attacker_key("nobody")
    calls = []
    real_loader = tokens._load_trusted

    def counting_loader():
        calls.append(1)
        return real_loader()

    monkeypatch.setattr(tokens, "_load_trusted", counting_loader)
    clock = [1000.0]
    monkeypatch.setattr(tokens, "_monotonic", lambda: clock[0])
    tokens._reset_key_cache_for_tests()
    tokens.trusted_public_keys()
    assert len(calls) == 1
    for _ in range(5):
        with pytest.raises(tokens.DeviceTokenError):
            tokens.verify_device_access_token(_attacker_token(key, "nobody"))
    # The first unknown kid may reload once; the rest wait out the 10 s.
    assert len(calls) == 2
    clock[0] += 11
    with pytest.raises(tokens.DeviceTokenError):
        tokens.verify_device_access_token(_attacker_token(key, "nobody"))
    assert len(calls) == 3
    # A known kid inside the 60 s does not reload.
    token, _, _ = _issue()
    tokens.verify_device_access_token(token)
    assert len(calls) == 3
    clock[0] += 61
    tokens.verify_device_access_token(token)
    assert len(calls) == 4


def test_derived_keys_are_cached_per_kid_path_and_mtime(oauth_store, monkeypatch):
    oauth_keys.ensure_signing_key()
    reads = []
    real_read = tokens._public_jwk_from_pem

    def counting(path):
        reads.append(path)
        return real_read(path)

    monkeypatch.setattr(tokens, "_public_jwk_from_pem", counting)
    tokens._reset_key_cache_for_tests()
    tokens.trusted_public_keys(force=True)
    tokens.trusted_public_keys(force=True)
    assert len(reads) == 1


# --- emergency key replacement (M-9) -------------------------------------------------


def test_replace_signing_key_now_ends_every_old_token_at_once(oauth_store):
    old = oauth_keys.ensure_signing_key()
    device_token, _, _ = _issue()
    mcp_token, _, _ = oauth_tokens.issue_access_token(
        user_id=1, client_id="claude", scope="read:market"
    )
    tokens.verify_device_access_token(device_token)

    new_kid = tokens.replace_signing_key_now()
    assert new_kid != old.kid
    with pytest.raises(tokens.DeviceTokenError):
        tokens.verify_device_access_token(device_token)
    assert old.kid not in [k["kid"] for k in oauth_keys.public_jwks()["keys"]]
    assert [k["kid"] for k in oauth_keys.public_jwks()["keys"]] == [new_kid]
    with pytest.raises(oauth_tokens.AccessTokenError):
        oauth_tokens.verify_access_token(mcp_token)
    # New tokens of both kinds work with the new key.
    fresh, _, _ = _issue()
    assert tokens.verify_device_access_token(fresh)["sub"] == "trader"
    mcp_fresh, _, _ = oauth_tokens.issue_access_token(
        user_id=1, client_id="claude", scope="read:market"
    )
    assert oauth_tokens.verify_access_token(mcp_fresh)["client_id"] == "claude"


def test_replace_does_not_rewrite_older_rotations(oauth_store):
    first = oauth_keys.ensure_signing_key()
    long_ago = datetime.utcnow() - timedelta(days=90)
    oauth_db.OAuthSigningKey.query.filter_by(kid=first.kid).update(
        {"is_active": False, "rotated_at": long_ago}
    )
    oauth_db.db_session.commit()
    oauth_keys.ensure_signing_key()
    tokens.replace_signing_key_now()
    oauth_db.db_session.expire_all()
    assert oauth_db.OAuthSigningKey.query.filter_by(kid=first.kid).one().rotated_at == long_ago


def test_oauth_modules_are_unchanged_by_this_feature():
    """Remote MCP's code is reused, never edited."""
    import subprocess
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    base = subprocess.run(
        ["git", "merge-base", "HEAD", "origin/main"],
        cwd=root,
        capture_output=True,
        text=True,
    )
    if base.returncode != 0:
        pytest.skip("no origin/main to compare with")
    diff = subprocess.run(
        [
            "git",
            "diff",
            "--name-only",
            base.stdout.strip(),
            "--",
            "utils/oauth_keys.py",
            "utils/oauth_tokens.py",
            "utils/oauth_codes.py",
            "database/oauth_db.py",
            "blueprints/mcp_oauth.py",
            "blueprints/mcp_http.py",
        ],
        cwd=root,
        capture_output=True,
        text=True,
    )
    assert diff.stdout.strip() == ""


def test_the_key_loader_never_uses_remote_mcps_session(oauth_store, monkeypatch):
    """It reads through a short-lived session, so it holds no connection afterwards."""
    oauth_keys.ensure_signing_key()
    oauth_db.db_session.remove()

    def refuse(*a, **k):
        raise AssertionError("the device key loader must not use oauth_db.db_session")

    monkeypatch.setattr(oauth_db.db_session, "query", refuse)
    tokens._reset_key_cache_for_tests()
    assert len(tokens.trusted_public_keys(force=True).keys) == 1
    assert not oauth_db.db_session.registry.has()
