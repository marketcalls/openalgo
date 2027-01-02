"""Broker keys saved in OpenAlgo, the .env-first resolver, and the login layer.

A trader keeps keys for several brokers and logs in to one at a time. The .env
file comes first: the broker it names always uses its .env keys, and the saved
keys serve every other broker. The broker plugins read their keys from the
process environment, so choosing a broker writes its keys there.

Around that sits the login layer modelled on OpenAlgo Desktop: a broker login
is started by the server and the callback completes only a login this browser
started; a logout or password change ends every device's sign-in; a sign-in
that never reached a broker login ends at the daily rollover.

Each test runs on its own SQLite file and its own .env file.
"""

import contextvars
import json
import os
import subprocess
import sys
import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
import pytz
from flask import Flask
from sqlalchemy.exc import OperationalError

import blueprints.auth as auth_bp_module
import database.auth_db as auth_db
import database.broker_keys_db as keys_db
import utils.broker_keys as broker_keys
import utils.broker_login as broker_login
import utils.broker_switch as broker_switch
from blueprints import brlogin
from blueprints.broker_config import broker_config_bp
from blueprints.broker_credentials import broker_credentials_bp
from database.engine_factory import create_db_engine
from utils.session import end_session_if_signed_out, last_rollover_boundary

pytestmark = pytest.mark.usefixtures("rollover_half_a_day_away")

ROOT = Path(__file__).resolve().parents[1]
IST = pytz.timezone("Asia/Kolkata")
USER = "trader"

ENV_ZERODHA = {
    "BROKER_API_KEY": "zkey123",
    "BROKER_API_SECRET": "zsecret456",
    "BROKER_API_KEY_MARKET": "",
    "BROKER_API_SECRET_MARKET": "",
    "REDIRECT_URL": "http://127.0.0.1:5000/zerodha/callback",
}
SAVED_FYERS = {
    "api_key": "FYAPP-100",
    "api_secret": "fyers-secret-value",
    "api_key_market": "",
    "api_secret_market": "",
}


# --------------------------------------------------------------------------
# Fixtures
# --------------------------------------------------------------------------


def _swap_store(monkeypatch, module, engine, session_name="db_session"):
    from sqlalchemy.orm import scoped_session, sessionmaker

    session = scoped_session(sessionmaker(autocommit=False, autoflush=False, bind=engine))
    monkeypatch.setattr(module, "engine", engine)
    monkeypatch.setattr(module, session_name, session)
    # Swapped by hand: monkeypatch reads the old value with getattr, and a
    # query property read on the declarative base itself raises.
    previous = module.Base.__dict__["query"]
    module.Base.query = session.query_property()
    module.Base.metadata.create_all(engine)
    return session, previous


@pytest.fixture
def stores(tmp_path, monkeypatch):
    """The auth tables and the broker keys table on a file of their own."""
    engine = create_db_engine(f"sqlite:///{(tmp_path / 'openalgo.db').as_posix()}")
    auth_session, auth_query = _swap_store(monkeypatch, auth_db, engine)
    keys_session, keys_query = _swap_store(monkeypatch, keys_db, engine)
    auth_db._session_revocation_cache.invalidate()
    # Tests store broker sessions directly, not through upsert_auth, which is
    # what drops these caches in the app: a token cached by one test must not
    # answer the next one's read.
    auth_db.auth_cache.clear()
    broker_keys.forget_logged_in_broker()
    broker_login.clear_pending_logins()
    try:
        yield SimpleNamespace(engine=engine, auth=auth_session, keys=keys_session)
    finally:
        auth_db._session_revocation_cache.invalidate()
        auth_db.auth_cache.clear()
        broker_keys.forget_logged_in_broker()
        broker_login.clear_pending_logins()
        auth_db.Base.query = auth_query
        keys_db.Base.query = keys_query
        auth_session.remove()
        keys_session.remove()
        engine.dispose()


@pytest.fixture
def environment(tmp_path, monkeypatch):
    """A clean process environment and a .env file the test controls.

    Every broker variable is registered with monkeypatch first, so whatever the
    code under test writes into os.environ is undone afterwards.
    """
    for var in broker_keys.ENV_VARS.values():
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("VALID_BROKERS", "zerodha,fyers,angel,compositedge,fivepaisa,dhan")
    monkeypatch.setenv("HOST_SERVER", "http://127.0.0.1:5000")
    env_file = tmp_path / ".env"
    monkeypatch.setattr(broker_keys, "env_file_path", lambda: env_file)
    monkeypatch.setattr(
        broker_keys, "_STARTUP_VALUES", dict.fromkeys(broker_keys.ENV_VARS.values())
    )

    def write(values):
        env_file.write_text("".join(f"{k} = '{v}'\n" for k, v in values.items()), encoding="utf-8")
        for var, value in values.items():
            os.environ[var] = value

    return SimpleNamespace(write=write, file=env_file)


def _save_fyers():
    ok, _ = keys_db.save_broker_keys("fyers", SAVED_FYERS, "http://127.0.0.1:5000/fyers/callback")
    assert ok


def _logged_in(broker, fresh=True):
    """Store a broker session, the broker login that issued it, and a device on it."""
    now = datetime.now(IST)
    login = now if fresh else last_rollover_boundary() - timedelta(hours=1)
    auth_db.db_session.add(
        auth_db.Auth(name=USER, auth=auth_db.encrypt_token("tok"), broker=broker, is_revoked=False)
    )
    auth_db.db_session.add(
        auth_db.LoginAttempt(
            username=USER,
            status="success",
            login_type="oauth",
            broker=broker,
            timestamp=login.replace(tzinfo=None),
        )
    )
    auth_db.db_session.add(
        auth_db.ActiveSession(
            username=USER,
            session_id=os.urandom(8).hex(),
            broker=broker,
            login_time=login.replace(tzinfo=None),
            last_seen=login.replace(tzinfo=None),
        )
    )
    auth_db.db_session.commit()
    broker_keys.forget_logged_in_broker()


def _app(csrf=False):
    app = Flask(__name__)
    app.secret_key = "test-secret"
    app.config["WTF_CSRF_ENABLED"] = csrf
    app.register_blueprint(auth_bp_module.auth_bp)
    app.register_blueprint(brlogin.brlogin_bp)
    app.register_blueprint(broker_credentials_bp)
    app.register_blueprint(broker_config_bp)
    if csrf:
        from flask_wtf.csrf import CSRFProtect

        CSRFProtect(app).exempt(app.view_functions["brlogin.broker_callback"])

    # The same hook app.py registers ahead of every route. Wrapped, as there:
    # a before_request that returns a value answers the request with it.
    @app.before_request
    def _drop_ended_sessions():
        end_session_if_signed_out()

    app.add_url_rule("/dashboard", "dashboard_bp.dashboard", lambda: "dashboard")
    app.broker_auth_functions = {}
    return app


def _signed_in(app, **extra):
    client = app.test_client()
    with client.session_transaction() as sess:
        sess["user"] = USER
        sess["auth_at"] = datetime.now(UTC).isoformat()
        sess.update(extra)
    return client


def _csrf(client):
    return client.get("/auth/csrf-token").get_json()["csrf_token"]


JSON = {"Accept": "application/json"}


def _probe(client):
    """Whether a browser is still signed in to OpenAlgo: 200, or 401 when it is not."""
    return client.get("/api/broker/list", headers=JSON).status_code


_REAL_BLOCKERS = broker_switch._blockers


@pytest.fixture(autouse=True)
def _nothing_runs(monkeypatch):
    """No Live automation, unless a test says otherwise (broker_switch._blockers)."""
    monkeypatch.setattr(broker_switch, "_blockers", lambda username: (0, 0, 0, 0))


# --------------------------------------------------------------------------
# The resolver: .env first, saved keys for every other broker
# --------------------------------------------------------------------------


def test_the_env_broker_wins_over_keys_saved_for_it(stores, environment):
    environment.write(ENV_ZERODHA)
    keys_db.save_broker_keys("zerodha", {"api_key": "saved-zerodha"}, None)

    keys = broker_keys.resolve("zerodha")

    assert keys.source == "env"
    assert keys.api_key == "zkey123"


def test_saved_keys_serve_every_other_broker(stores, environment):
    environment.write(ENV_ZERODHA)
    _save_fyers()

    keys = broker_keys.use_broker_keys("fyers")

    assert keys.source == "saved"
    assert os.environ["BROKER_API_KEY"] == "FYAPP-100"
    assert os.environ["BROKER_API_SECRET"] == "fyers-secret-value"
    assert os.environ["REDIRECT_URL"] == "http://127.0.0.1:5000/fyers/callback"


def test_switching_back_puts_the_env_keys_back(stores, environment):
    environment.write({**ENV_ZERODHA, "BROKER_API_KEY_MARKET": "zmarket"})
    _save_fyers()

    broker_keys.use_broker_keys("fyers")
    assert os.environ["BROKER_API_KEY_MARKET"] == ""
    broker_keys.use_broker_keys("zerodha")

    assert os.environ["BROKER_API_KEY"] == "zkey123"
    assert os.environ["BROKER_API_KEY_MARKET"] == "zmarket"
    assert os.environ["REDIRECT_URL"] == ENV_ZERODHA["REDIRECT_URL"]


def test_a_pure_env_install_writes_nothing(stores, environment):
    """The ~4,75,000 .env installs: their broker resolves to what is in place."""
    environment.write(ENV_ZERODHA)

    keys = broker_keys.resolve("zerodha")
    before = broker_keys.publication_generation()

    assert broker_keys.publish_broker_keys(keys) is True
    assert broker_keys.publication_generation() == before
    assert os.environ["BROKER_API_KEY"] == "zkey123"


def test_an_empty_value_never_creates_a_variable(stores, environment):
    environment.write(ENV_ZERODHA)
    os.environ.pop("BROKER_API_KEY_MARKET")
    _save_fyers()

    broker_keys.use_broker_keys("fyers")

    assert "BROKER_API_KEY_MARKET" not in os.environ


def test_no_keys_anywhere_is_refused_in_plain_words(stores, environment):
    environment.write(ENV_ZERODHA)

    with pytest.raises(broker_keys.BrokerKeysRefused) as refused:
        broker_keys.use_broker_keys("angel")

    assert "No API key is saved for Angel One" in str(refused.value)


def test_env_sets_no_broker_without_an_api_key(stores, environment):
    environment.write({**ENV_ZERODHA, "BROKER_API_KEY": ""})

    assert broker_keys.env_broker() is None
    assert broker_keys.resolve("zerodha") is None


def test_the_broker_list_names_each_broker_once_env_first(stores, environment, monkeypatch):
    environment.write(ENV_ZERODHA)
    _save_fyers()
    keys_db.save_broker_keys("zerodha", {"api_key": "shadowed"}, None)
    keys_db.save_broker_keys("upstox", {"api_key": "not-enabled"}, None)

    listed = broker_keys.configured_brokers()

    assert [(b["broker"], b["source"]) for b in listed] == [("zerodha", "env"), ("fyers", "saved")]


def test_a_joined_key_is_checked_part_by_part():
    assert broker_keys.key_format_error("dhan", "client:::key") is None
    assert broker_keys.key_format_error("fivepaisa", "ukey:::uid:::code") is None
    assert broker_keys.key_format_error("zerodha", "anything") is None
    assert (
        broker_keys.key_format_error("dhan", "only-one-part")
        == "Dhan needs the Client ID and API Key, each in its own box."
    )
    assert (
        broker_keys.key_format_error("fivepaisa", "ukey::::::code")
        == "Enter the User ID to save 5 Paisa."
    )
    # Shoonya, TradeSmart and Zebu read joined keys too, so theirs are checked as well.
    for broker in ("flattrade", "shoonya", "tradesmart", "zebu"):
        assert broker_keys.key_format_error(broker, "one-part") is not None


def test_each_joined_key_is_asked_for_one_box_per_part():
    """No trader types the ::: a broker reads between the values of one key."""
    from utils.broker_setup_guide import GUIDES

    parted = {
        broker: [part["label"] for part in field["parts"]]
        for broker, entry in GUIDES.items()
        for field in entry["fields"]
        if field.get("parts")
    }
    assert parted == {
        "dhan": ["Client ID", "API Key"],
        "fivepaisa": ["User Key", "User ID", "Client Code"],
        "flattrade": ["Client ID", "API Key"],
        "shoonya": ["User ID", "Client ID"],
        "tradesmart": ["User ID", "App ID"],
        "zebu": ["User ID", "Client ID"],
    }
    for entry in GUIDES.values():
        for field in entry["fields"]:
            parts = field.get("parts", ())
            texts = [field["label"], field["hint"], *(p["label"] + p["hint"] for p in parts)]
            assert not any(":::" in text for text in texts), entry["name"]
            assert all(p["label"] and p["hint"] for p in parts)


def test_each_broker_links_to_its_own_setup_guide():
    from utils.broker_setup_guide import GUIDES, docs_url

    assert docs_url("fivepaisa") == "https://docs.openalgo.in/connect-brokers/brokers/5paisa"
    assert docs_url("kotak") == "https://docs.openalgo.in/connect-brokers/brokers/kotak-securities"
    # The crypto brokers have no page on docs.openalgo.in yet.
    assert {broker for broker in GUIDES if docs_url(broker) is None} == {"coindcx", "deltaexchange"}
    pages = [docs_url(broker) for broker in GUIDES if docs_url(broker)]
    assert len(set(pages)) == len(pages)


# --------------------------------------------------------------------------
# One broker at a time
# --------------------------------------------------------------------------


def test_staged_keys_are_read_by_their_own_request_only(stores, environment):
    """AUDIT R01. A login's callback calls its broker with that broker's keys
    while the logged-in broker keeps trading. Every other request (another
    thread under gthread, another greenlet under eventlet) must keep reading
    the logged-in broker's keys: they were written to the process before, and
    the logged-in broker's funds request went out with the other broker's key
    and its own token."""
    environment.write(ENV_ZERODHA)
    _save_fyers()
    _logged_in("zerodha")
    broker_keys.use_broker_keys("zerodha")
    seen = {}

    def other_request():
        seen["other"] = (os.getenv("BROKER_API_KEY"), os.environ.get("BROKER_API_SECRET"))

    keys, token = broker_keys.stage_broker_keys("fyers")
    try:
        seen["staged"] = (os.environ["BROKER_API_KEY"], os.getenv("BROKER_API_SECRET"))
        seen["market"] = "BROKER_API_KEY_MARKET" in os.environ
        thread = threading.Thread(target=other_request)
        thread.start()
        thread.join()
    finally:
        broker_keys.unstage_broker_keys(token)
    seen["after"] = os.environ["BROKER_API_KEY"]

    assert keys.broker == "fyers"
    assert seen == {
        "staged": ("FYAPP-100", "fyers-secret-value"),
        # Fyers has no market data key: it reads as unset, not as Zerodha's.
        "market": False,
        "other": ("zkey123", "zsecret456"),
        "after": "zkey123",
    }


def test_the_logged_in_brokers_requests_never_carry_a_staged_key(stores, environment, monkeypatch):
    """AUDIT R01, as the audit reproduced it: the real Fyers funds call made
    while a Zerodha login exchanges its code sends Fyers' own key."""
    import broker.fyers.api.funds as fyers_funds

    _save_fyers()
    environment.write(ENV_ZERODHA)
    _logged_in("fyers")
    broker_keys.use_broker_keys("fyers")
    sent = []

    class Transport:
        def get(self, url, headers=None, **kwargs):
            sent.append(headers.get("Authorization"))
            raise RuntimeError("stop here")

    monkeypatch.setattr(fyers_funds, "get_httpx_client", lambda: Transport())
    _keys, token = broker_keys.stage_broker_keys("zerodha")
    try:
        thread = threading.Thread(target=lambda: _call_quietly(fyers_funds.get_margin_data, "tok"))
        thread.start()
        thread.join()
    finally:
        broker_keys.unstage_broker_keys(token)

    assert sent == ["FYAPP-100:tok"]


def _call_quietly(function, *args):
    try:
        function(*args)
    except Exception:
        pass


def test_the_live_broker_itself_and_startup_are_allowed(stores, environment):
    environment.write(ENV_ZERODHA)
    _save_fyers()
    _logged_in("fyers")

    assert broker_keys.use_broker_keys("fyers").source == "saved"
    assert broker_keys.apply_logged_in_broker_keys().broker == "fyers"


def test_a_session_from_before_the_rollover_does_not_hold_the_slot(stores, environment):
    """A token left from yesterday is dead at the broker and must not block."""
    environment.write(ENV_ZERODHA)
    _save_fyers()
    _logged_in("zerodha", fresh=False)

    assert broker_keys.live_broker() is None
    assert broker_keys.use_broker_keys("fyers").broker == "fyers"


def test_a_revoked_token_does_not_hold_the_slot(stores, environment):
    environment.write(ENV_ZERODHA)
    _save_fyers()
    _logged_in("zerodha")
    row = auth_db.Auth.query.filter_by(name=USER).one()
    row.is_revoked = True
    auth_db.db_session.commit()

    assert broker_keys.live_broker() is None


def test_every_broker_login_has_a_mark_of_its_own(stores, environment):
    before = broker_keys.read_login_mark()
    _logged_in("zerodha")
    first = broker_keys.read_login_mark()
    again = broker_keys.read_login_mark()
    auth_db.upsert_auth(USER, "tok", "zerodha")
    second = broker_keys.read_login_mark()
    auth_db.upsert_auth(USER, "", "", revoke=True)

    assert before is None
    assert first and first == again
    assert second and second != first
    assert broker_keys.read_login_mark() is None


def test_a_token_from_before_the_rollover_has_no_mark(stores, environment):
    _logged_in("zerodha", fresh=False)

    assert broker_keys.read_login_mark() is None
    assert broker_keys.is_logged_out()


@pytest.mark.parametrize("is_fresh", [True, False])
def test_a_token_whose_login_record_was_cleared_does_not_count_as_logged_out(
    stores, environment, is_fresh
):
    _logged_in("zerodha", fresh=is_fresh)
    auth_db.clear_login_attempts()

    assert not broker_keys.is_logged_out()
    assert broker_keys.read_login_mark()
    assert broker_keys.live_broker() is None

    auth_db.upsert_auth(USER, "", "", revoke=True)
    assert broker_keys.is_logged_out()


def test_an_api_key_counts_as_replaced_only_when_another_one_can_be_read(stores, environment):
    is_replaced_without_any = auth_db.is_api_key_replaced("old")
    auth_db.upsert_api_key(USER, "new")

    assert not is_replaced_without_any
    assert auth_db.is_api_key_replaced("old")
    assert not auth_db.is_api_key_replaced("new")

    auth_db.ApiKeys.query.one().api_key_encrypted = "encrypted under another salt"
    auth_db.db_session.commit()
    assert not auth_db.is_api_key_replaced("old")

    auth_db.ApiKeys.__table__.drop(stores.engine)
    with pytest.raises(OperationalError):
        auth_db.is_api_key_replaced("old")


def test_a_login_that_cannot_be_read_does_not_count_as_logged_out(stores, environment):
    auth_db.Auth.__table__.drop(stores.engine)

    assert not broker_keys.is_logged_out()
    with pytest.raises(OperationalError):
        broker_keys.read_login_mark()


def test_startup_restores_the_logged_in_brokers_keys(stores, environment):
    """A restart loses what a login wrote; startup writes it back."""
    environment.write(ENV_ZERODHA)
    _save_fyers()
    _logged_in("fyers")

    broker_keys.apply_logged_in_broker_keys()

    assert os.environ["BROKER_API_KEY"] == "FYAPP-100"


# --------------------------------------------------------------------------
# Storage
# --------------------------------------------------------------------------


def test_keys_are_encrypted_at_rest(stores, environment):
    _save_fyers()

    with stores.engine.connect() as conn:
        from sqlalchemy import text

        raw = conn.execute(text("SELECT api_key, api_secret FROM broker_keys")).one()

    assert "FYAPP-100" not in raw[0] and "fyers-secret-value" not in raw[1]
    assert (
        auth_db.decrypt_token(raw[1])
        == "openalgo.broker_keys.v1|fyers|api_secret|fyers-secret-value"
    )


def test_a_ciphertext_moved_to_another_row_or_field_is_not_trusted(stores, environment):
    """Each value is bound to its broker and field, as Desktop binds AES-GCM
    ciphertexts: copying the fyers secret into the angel row (or into fyers's
    own api_key column) must not make it angel's secret."""
    _save_fyers()
    keys_db.save_broker_keys("angel", {"api_key": "angel-app", "api_secret": "angel-secret"}, None)
    from sqlalchemy import text

    with stores.engine.begin() as conn:
        secret = conn.execute(
            text("SELECT api_secret FROM broker_keys WHERE broker = 'fyers'")
        ).scalar_one()
        conn.execute(
            text("UPDATE broker_keys SET api_secret = :v WHERE broker = 'angel'"), {"v": secret}
        )
        conn.execute(
            text("UPDATE broker_keys SET api_key = :v WHERE broker = 'fyers'"), {"v": secret}
        )

    assert keys_db.get_broker_keys("angel").api_secret == ""
    assert keys_db.get_broker_keys("fyers").api_key == ""
    assert broker_keys.resolve("fyers") is None


def test_the_salt_rotation_re_encrypts_saved_keys(tmp_path, monkeypatch):
    """utils/env_check._migrate_fernet_db moves every auth_db Fernet column off
    the legacy static salt; broker keys must be in its list, or they could not
    be read after the rotation."""
    import base64

    from cryptography.fernet import Fernet
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
    from sqlalchemy import text

    import utils.env_check as env_check

    pepper = "p" * 64
    new_salt = os.urandom(16).hex()

    def fernet(salt):
        kdf = PBKDF2HMAC(algorithm=hashes.SHA256(), length=32, salt=salt, iterations=100000)
        return Fernet(base64.urlsafe_b64encode(kdf.derive(pepper.encode())))

    db_file = tmp_path / "openalgo.db"
    engine = create_db_engine(f"sqlite:///{db_file.as_posix()}")
    keys_db.Base.metadata.create_all(engine)
    bound = "openalgo.broker_keys.v1|fyers|api_secret|fyers-secret-value"
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO broker_keys (broker, api_key, api_secret, api_key_market, "
                "api_secret_market, redirect_url) VALUES ('fyers', '', :s, '', '', '')"
            ),
            {"s": fernet(b"openalgo_static_salt").encrypt(bound.encode()).decode()},
        )
    engine.dispose()
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{db_file.as_posix()}")

    env_check._migrate_fernet_db(str(tmp_path / ".env"), pepper, new_salt)

    engine = create_db_engine(f"sqlite:///{db_file.as_posix()}")
    with engine.connect() as conn:
        stored = conn.execute(text("SELECT api_secret FROM broker_keys")).scalar_one()
    engine.dispose()
    assert fernet(bytes.fromhex(new_salt)).decrypt(stored.encode()).decode() == bound


def test_an_empty_field_keeps_the_saved_value(stores, environment):
    _save_fyers()

    keys_db.save_broker_keys("fyers", {"api_key": "", "api_secret": "rotated"}, None)
    stored = keys_db.get_broker_keys("fyers")

    assert stored.api_key == "FYAPP-100"
    assert stored.api_secret == "rotated"
    assert keys_db.save_broker_keys("angel", {"api_secret": "x"}, None)[0] is False


def test_a_missing_table_is_not_an_error(tmp_path, monkeypatch, caplog):
    engine = create_db_engine(f"sqlite:///{(tmp_path / 'empty.db').as_posix()}")
    monkeypatch.setattr(keys_db, "engine", engine)
    from sqlalchemy.orm import scoped_session, sessionmaker

    session = scoped_session(sessionmaker(bind=engine))
    monkeypatch.setattr(keys_db, "db_session", session)
    previous = keys_db.Base.__dict__["query"]
    keys_db.Base.query = session.query_property()
    try:
        assert keys_db.get_broker_keys("fyers") is None
        assert keys_db.list_broker_keys() == []
    finally:
        keys_db.Base.query = previous
        engine.dispose()
    assert not [r for r in caplog.records if r.levelname == "ERROR"]


# --------------------------------------------------------------------------
# Broker Configuration and Select Broker, as OpenAlgo Desktop has them
# --------------------------------------------------------------------------


def _put(client, broker, sign_out=False, **form):
    query = "?sign_out=true" if sign_out else ""
    return client.put(f"/api/broker/credentials/{broker}{query}", json=form)


def _forget(client, broker, sign_out=False):
    query = "?sign_out=true" if sign_out else ""
    return client.delete(f"/api/broker/credentials/{broker}{query}")


def _listed(client):
    data = client.get("/api/broker/list").get_json()["data"]
    return data, {b["id"]: b for b in data["brokers"]}


def test_the_broker_pages_need_an_openalgo_sign_in(stores, environment):
    client = _app().test_client()

    assert client.get("/api/broker/list", headers=JSON).status_code == 401
    assert client.put("/api/broker/credentials/fyers", json={}, headers=JSON).status_code == 401
    assert client.delete("/api/broker/credentials/fyers", headers=JSON).status_code == 401


def test_every_broker_is_listed_before_any_broker_login(stores, environment):
    """A new install adds its first broker here, before any broker login."""
    data, brokers = _listed(_signed_in(_app()))

    assert data["logged_in"] is None and data["switch_refusal"] is None
    assert sorted(brokers) == sorted(broker_keys.enabled_brokers())
    assert not any(b["configured"] or b["active"] for b in brokers.values())
    fyers = brokers["fyers"]
    assert fyers["name"] == "Fyers" and fyers["sign_in"] == "redirect"
    assert [f["label"] for f in fyers["fields"]] == ["App ID", "App Secret"]
    assert fyers["redirect_url"] == fyers["redirect_url_automatic"]
    assert fyers["redirect_url"] == "http://127.0.0.1:5000/fyers/callback"
    assert "NSE" in fyers["exchanges"]
    # A form broker has no redirect URL.
    assert brokers["angel"]["redirect_url"] is None


def test_the_list_gives_each_part_of_a_joined_key_and_the_brokers_guide(stores, environment):
    _, brokers = _listed(_signed_in(_app()))

    fivepaisa = brokers["fivepaisa"]
    key = fivepaisa["fields"][0]
    assert key["key"] == "api_key"
    assert [p["label"] for p in key["parts"]] == ["User Key", "User ID", "Client Code"]
    assert fivepaisa["docs_url"] == "https://docs.openalgo.in/connect-brokers/brokers/5paisa"
    assert "parts" not in brokers["zerodha"]["fields"][0]


def test_a_joined_key_with_an_empty_part_is_not_saved(stores, environment):
    client = _signed_in(_app())

    reply = _put(client, "fivepaisa", api_key="ukey::::::code", api_secret="enc-key")

    assert reply.status_code == 400
    assert reply.get_json()["message"] == "Enter the User ID to save 5 Paisa."
    assert broker_keys.resolve("fivepaisa") is None
    saved = _put(client, "fivepaisa", api_key="ukey:::uid:::code", api_secret="enc-key")
    assert saved.status_code == 200
    assert broker_keys.resolve("fivepaisa").api_key == "ukey:::uid:::code"


def test_the_list_never_returns_a_secret(stores, environment):
    environment.write(ENV_ZERODHA)
    _save_fyers()

    response = _signed_in(_app()).get("/api/broker/list")
    brokers = {b["id"]: b for b in response.get_json()["data"]["brokers"]}

    body = response.get_data(as_text=True)
    for secret in ("fyers-secret-value", "FYAPP-100", "zsecret456", "zkey123"):
        assert secret not in body
    saved = {b: {f["key"]: f["saved"] for f in brokers[b]["fields"]} for b in ("zerodha", "fyers")}
    # An API key shows a prefix, a secret no character of itself.
    assert saved["zerodha"] == {"api_key": "zkey12********", "api_secret": "********"}
    assert saved["fyers"] == {"api_key": "FYAPP-********", "api_secret": "********"}
    assert (brokers["zerodha"]["source"], brokers["fyers"]["source"]) == ("env", "saved")
    assert response.headers["Cache-Control"] == "no-store"


def test_the_list_names_the_logged_in_broker_and_why_it_cannot_switch(
    stores, environment, monkeypatch
):
    environment.write(ENV_ZERODHA)
    _save_fyers()
    _logged_in("zerodha")
    monkeypatch.setattr(broker_switch, "_blockers", lambda username: (0, 1, 0, 0))

    data, brokers = _listed(_signed_in(_app()))

    assert data["logged_in"] == "zerodha"
    assert brokers["zerodha"]["active"] and not brokers["fyers"]["active"]
    assert data["switch_refusal"].startswith("Zerodha still has 1 running Live OpenScript run.")


@pytest.mark.parametrize(
    "broker, form, expected, status",
    [
        ("fyers", {"api_key": "k\nREDIRECT_URL=x", "api_secret": "s"}, "line break", 400),
        ("fyers", {"api_key": "k" * 2000, "api_secret": "s"}, "longer than", 400),
        (
            "dhan",
            {"api_key": "plain", "api_secret": "s"},
            "Dhan needs the Client ID and API Key, each in its own box.",
            400,
        ),
        (
            "fyers",
            {
                "api_key": "k",
                "api_secret": "s",
                "redirect_url": "https://x.example/zerodha/callback",
            },
            "ending in /fyers/callback",
            400,
        ),
        (
            "fyers",
            {"api_key": "k", "api_secret": "s", "redirect_url": "javascript:x/fyers/callback"},
            "full address",
            400,
        ),
        (
            "angel",
            {"api_key": "k", "redirect_url": "https://x.example/angel/callback"},
            "does not use a redirect URL",
            400,
        ),
        ("fyers", {"api_key": "k"}, "Enter the App Secret to save Fyers.", 400),
        ("fyers", {}, "Nothing to save", 400),
        ("upstox-x", {"api_key": "k"}, "Choose a broker from the list.", 404),
    ],
)
def test_saving_refuses_bad_input(stores, environment, broker, form, expected, status):
    response = _put(_signed_in(_app()), broker, **form)

    assert response.status_code == status
    assert expected in response.get_json()["message"]
    assert keys_db.list_broker_keys() == []


def test_saving_a_broker_keeps_its_keys_in_openalgo(stores, environment):
    """Nothing is written to .env and nothing needs a restart."""
    environment.write(ENV_ZERODHA)
    before = environment.file.read_bytes()
    client = _signed_in(_app())

    saved = _put(client, "fyers", api_key="FYAPP-100", api_secret="fyers-secret-value")
    kept = _put(client, "fyers", api_secret="fyers-secret-2")
    _, brokers = _listed(client)

    assert saved.get_json() == {
        "status": "success",
        "message": "Saved your Fyers settings.",
        "signed_out": False,
    }
    assert kept.status_code == 200
    stored = broker_keys.resolve("fyers")
    assert (stored.api_key, stored.api_secret) == ("FYAPP-100", "fyers-secret-2")
    assert brokers["fyers"]["configured"] and not brokers["fyers"]["active"]
    assert environment.file.read_bytes() == before


def test_saving_the_env_brokers_keys_writes_env(stores, environment):
    """The broker .env names keeps its keys there, and .env still comes first."""
    environment.write(ENV_ZERODHA)

    response = _put(_signed_in(_app()), "zerodha", api_secret="new-zerodha-secret")

    assert response.status_code == 200
    assert "BROKER_API_SECRET = 'new-zerodha-secret'" in environment.file.read_text()
    assert keys_db.get_broker_keys("zerodha") is None
    assert broker_keys.resolve("zerodha").api_secret == "new-zerodha-secret"


def test_the_redirect_url_is_automatic_or_the_traders_own(stores, environment, monkeypatch):
    client = _signed_in(_app())
    custom = "https://trade.example.com/fyers/callback"

    _put(client, "fyers", api_key="FYAPP-100", api_secret="s", redirect_url="")
    monkeypatch.setenv("HOST_SERVER", "https://new.example.com")
    automatic = broker_keys.resolve("fyers").redirect_url
    _put(client, "fyers", redirect_url=custom)
    kept = broker_keys.resolve("fyers").redirect_url
    _put(client, "fyers", api_secret="s2")
    still = broker_keys.resolve("fyers").redirect_url
    # "Use automatic" sends the automatic address itself.
    _put(client, "fyers", redirect_url="https://new.example.com/fyers/callback")
    _, brokers = _listed(client)

    assert automatic == "https://new.example.com/fyers/callback"
    assert kept == still == custom
    assert keys_db.get_broker_keys("fyers").redirect_url == ""
    assert brokers["fyers"]["redirect_url_is_default"] is True


def test_new_keys_for_the_logged_in_broker_end_its_session_once_confirmed(
    stores, environment, monkeypatch
):
    """A session belongs to the keys it signed in with."""
    monkeypatch.setattr(auth_bp_module.socketio, "emit", lambda *a, **k: None)
    _save_fyers()
    _logged_in("fyers")
    client = _signed_in(_app())

    asked = _put(client, "fyers", api_secret="new-secret")
    unchanged = keys_db.get_broker_keys("fyers").api_secret
    confirmed = _put(client, "fyers", sign_out=True, api_secret="new-secret")

    assert asked.status_code == 409
    assert "confirm to save them" in asked.get_json()["message"]
    assert unchanged == "fyers-secret-value"
    assert confirmed.get_json()["signed_out"] is True
    assert confirmed.get_json()["message"] == (
        "Saved your Fyers keys and ended its session. Log in again to use them."
    )
    assert keys_db.get_broker_keys("fyers").api_secret == "new-secret"
    assert broker_keys.live_broker() is None
    assert _probe(client) == 200


def test_a_redirect_url_alone_leaves_the_session_running(stores, environment):
    _save_fyers()
    _logged_in("fyers")

    response = _put(
        _signed_in(_app()), "fyers", redirect_url="https://t.example.com/fyers/callback"
    )

    assert response.get_json()["signed_out"] is False
    assert broker_keys.live_broker() == "fyers"


def test_forgetting_a_broker(stores, environment, monkeypatch):
    monkeypatch.setattr(auth_bp_module.socketio, "emit", lambda *a, **k: None)
    environment.write(ENV_ZERODHA)
    _save_fyers()
    keys_db.save_broker_keys("upstox", {"api_key": "up", "api_secret": "us"}, None)
    monkeypatch.setenv("VALID_BROKERS", "zerodha,fyers,upstox")
    _logged_in("fyers")
    client = _signed_in(_app())

    env_broker = _forget(client, "zerodha")
    plain = _forget(client, "upstox")
    again = _forget(client, "upstox")
    asked = _forget(client, "fyers")
    confirmed = _forget(client, "fyers", sign_out=True)

    assert env_broker.status_code == 400 and ".env file" in env_broker.get_json()["message"]
    assert plain.get_json() == {
        "status": "success",
        "message": "Forgot your Upstox keys.",
        "signed_out": False,
    }
    assert again.status_code == 404
    assert asked.status_code == 409
    assert confirmed.get_json()["message"] == "Signed out of Fyers and forgot its keys."
    assert keys_db.get_broker_keys("fyers") is None
    assert broker_keys.live_broker() is None


def test_live_automation_keeps_the_logged_in_broker(stores, environment, monkeypatch):
    """Ending the session for new keys or a forget is refused like a switch."""
    _save_fyers()
    _logged_in("fyers")
    monkeypatch.setattr(broker_switch, "_blockers", lambda username: (0, 0, 1, 0))
    client = _signed_in(_app())

    saved = _put(client, "fyers", sign_out=True, api_secret="new")
    forgot = _forget(client, "fyers", sign_out=True)

    assert saved.status_code == forgot.status_code == 409
    assert "1 running Python strategy" in saved.get_json()["message"]
    assert keys_db.get_broker_keys("fyers").api_secret == "fyers-secret-value"
    assert broker_keys.live_broker() == "fyers"


def test_a_login_under_way_holds_off_its_keys(stores, environment):
    _save_fyers()
    holder = broker_keys.hold_login_slot("fyers")
    try:
        client = _signed_in(_app())
        saved = _put(client, "fyers", api_secret="new")
        forgot = _forget(client, "fyers")
    finally:
        broker_keys.release_login_slot(holder)

    assert saved.status_code == forgot.status_code == 409
    assert "A login to Fyers is under way" in saved.get_json()["message"]
    assert keys_db.get_broker_keys("fyers").api_secret == "fyers-secret-value"


def test_writes_need_the_csrf_token(stores, environment):
    client = _signed_in(_app(csrf=True))
    form = {"api_key": "FYAPP-100", "api_secret": "s"}

    refused = _put(client, "fyers", **form)
    accepted = client.put(
        "/api/broker/credentials/fyers", json=form, headers={"X-CSRFToken": _csrf(client)}
    )
    forget_refused = _forget(client, "fyers")

    assert refused.status_code == 400 and forget_refused.status_code == 400
    assert accepted.status_code == 200


def test_profile_server_settings_still_save_to_env(stores, environment):
    environment.write(ENV_ZERODHA)
    client = _signed_in(_app())

    saved = client.post("/api/broker/credentials", data={"host_server": "https://algo.example.com"})
    keys = client.post("/api/broker/credentials", data={"broker_api_key": "k"})

    assert saved.get_json()["restart_required"] is True
    assert "HOST_SERVER = 'https://algo.example.com'" in environment.file.read_text()
    # Keys are saved on Broker Configuration, not here.
    assert keys.status_code == 400


# --------------------------------------------------------------------------
# Starting a broker login on the server, and checking the answer
# --------------------------------------------------------------------------


@pytest.fixture
def completed(monkeypatch):
    """Record completed logins instead of running the real session setup."""
    calls = []

    def fake_success(auth_token, user, broker, **kwargs):
        from flask import g

        calls.append((auth_token, user, broker))
        g.broker_login_completed = True
        return "logged in"

    monkeypatch.setattr(brlogin, "handle_auth_success", fake_success)
    return calls


def test_open_dashboard_joins_the_live_session(stores, environment, monkeypatch):
    """On the web the logged-in broker may have been logged in to on another
    device, so Open Dashboard on its card joins that session first."""
    from flask import jsonify

    joined = []

    def fake_resume(username):
        joined.append(username)
        return jsonify({"status": "success", "redirect": "/dashboard"})

    _logged_in("zerodha")
    client = _signed_in(_app())
    monkeypatch.setattr(auth_bp_module, "_try_resume_broker_session", fake_resume)
    resumed = client.post("/auth/broker/resume")
    monkeypatch.setattr(auth_bp_module, "_try_resume_broker_session", lambda username: None)
    ended = client.post("/auth/broker/resume")

    assert resumed.get_json()["status"] == "success" and joined == [USER]
    assert ended.status_code == 409
    assert (
        ended.get_json()["message"] == "That broker session has ended. Log in to the broker again."
    )
    assert _app().test_client().post("/auth/broker/resume").status_code == 401
    assert _signed_in(_app(csrf=True)).post("/auth/broker/resume").status_code == 400


def test_open_dashboard_does_not_trust_a_cookie_whose_session_was_revoked(
    stores, environment, monkeypatch
):
    """Issue #2564. The broker ended the session and it was revoked, but this
    browser's cookie still said logged in: Open Dashboard answered success and
    the dashboard had no token. The cookie is dropped and the stored session
    checked, which has ended."""
    environment.write(ENV_ZERODHA)
    _logged_in("zerodha")
    auth_db.upsert_auth(USER, "", "zerodha", revoke=True)
    client = _signed_in(
        _app(), logged_in=True, login_time=datetime.now(IST).isoformat(), broker="zerodha"
    )

    answer = client.post("/auth/broker/resume")

    assert answer.status_code == 409
    assert answer.get_json()["message"] == (
        "That broker session has ended. Log in to the broker again."
    )
    with client.session_transaction() as sess:
        assert "logged_in" not in sess and "broker" not in sess


def test_open_dashboard_says_when_the_broker_did_not_answer(stores, environment, monkeypatch):
    environment.write(ENV_ZERODHA)
    client = _signed_in(_app())

    def unchecked(username):
        from flask import g

        g.broker_resume_outcome = "unknown"

    monkeypatch.setattr(auth_bp_module, "_try_resume_broker_session", unchecked)
    answer = client.post("/auth/broker/resume")

    assert answer.status_code == 409
    assert answer.get_json()["message"] == (
        "The broker did not answer. Try again, or log in to the broker again."
    )


def test_a_relogin_starts_a_sign_in_on_the_broker_this_browser_is_on(stores, environment):
    """Issue #2564. After Open Dashboard was refused the card offers Login with
    the same broker, and that sign-in must start, not send the browser back to
    the dashboard of the session that ended."""
    environment.write(ENV_ZERODHA)
    _logged_in("zerodha")
    client = _signed_in(
        _app(), logged_in=True, login_time=datetime.now(IST).isoformat(), broker="zerodha"
    )

    shortcut = client.post("/auth/broker/login", json={"broker": "zerodha"}).get_json()
    relogin = client.post("/auth/broker/login", json={"broker": "zerodha", "relogin": True})

    assert shortcut["url"] == "/dashboard"
    assert relogin.status_code == 200
    assert relogin.get_json()["url"].startswith("https://kite.zerodha.com/")


@pytest.mark.parametrize("value", ["true", 1, None, [True]])
def test_a_relogin_that_is_not_a_boolean_is_refused(stores, environment, value):
    environment.write(ENV_ZERODHA)
    client = _signed_in(_app())

    answer = client.post("/auth/broker/login", json={"broker": "zerodha", "relogin": value})

    assert answer.status_code == 400
    assert answer.get_json()["message"] == "Choose a broker from the list."


def test_the_slot_is_not_held_by_devices_or_resumes_of_yesterdays_token(stores, environment):
    """Issue #2564. A device that resumed yesterday's token after the rollover
    made the token look live, so the card stayed Active with only Open
    Dashboard. Only a broker login since the rollover issues a live token."""
    environment.write(ENV_ZERODHA)
    _logged_in("zerodha", fresh=False)
    now = datetime.now(IST).replace(tzinfo=None)
    auth_db.db_session.add(
        auth_db.ActiveSession(
            username=USER, session_id="today", broker="zerodha", login_time=now, last_seen=now
        )
    )
    for login_type in ("resume", "totp_resume"):
        auth_db.db_session.add(
            auth_db.LoginAttempt(
                username=USER,
                status="success",
                login_type=login_type,
                broker="zerodha",
                timestamp=now,
            )
        )
    auth_db.db_session.commit()

    assert broker_keys.live_broker() is None
    assert broker_keys.token_issued_since_rollover(USER, "zerodha") is False


def test_a_resume_is_recorded_as_a_resume_not_a_broker_login(
    stores, environment, commit, monkeypatch
):
    """Issue #2564. A resume was recorded as "oauth", the record that dates the
    token, so every resume made yesterday's token look issued today."""
    import broker.zerodha.api.funds as funds

    environment.write(ENV_ZERODHA)
    _logged_in("zerodha")
    monkeypatch.setattr(funds, "get_margin_data", lambda token: {"availablecash": "1"})
    with _app().test_request_context("/auth/login", method="POST"):
        from flask import session

        session["user"] = USER
        resumed = auth_bp_module._try_resume_broker_session(USER)

    assert resumed[1] == 200
    latest = auth_db.LoginAttempt.query.order_by(auth_db.LoginAttempt.id.desc()).first()
    assert (latest.status, latest.login_type, latest.broker) == ("success", "resume", "zerodha")
    assert auth_db.LoginAttempt.query.filter_by(login_type="oauth").count() == 1


def test_the_server_builds_the_sign_in_address(stores, environment):
    _save_fyers()
    client = _signed_in(_app())

    body = client.post("/auth/broker/login", json={"broker": "fyers"}).get_json()

    assert body["url"].startswith(
        "https://api-t1.fyers.in/api/v3/generate-authcode?client_id=FYAPP-100"
    )
    assert "fyers-secret-value" not in body["url"]
    with client.session_transaction() as sess:
        assert sess["broker_login"]["broker"] == "fyers"


def test_a_login_to_another_broker_starts_unless_live_automation_runs(
    stores, environment, monkeypatch
):
    """Desktop parity: logging in to another broker is allowed while one is
    live (its session ends when the new login completes), and refused while
    the live broker still runs Live automation."""
    environment.write(ENV_ZERODHA)
    _save_fyers()
    _logged_in("zerodha")
    client = _signed_in(_app())

    started = client.post("/auth/broker/login", json={"broker": "fyers"})
    monkeypatch.setattr(broker_switch, "_blockers", lambda username: (1, 0, 0, 2))
    refused = client.post("/auth/broker/login", json={"broker": "fyers"})

    assert started.status_code == 200
    assert os.environ["BROKER_API_KEY"] == "zkey123"
    assert refused.status_code == 409
    assert refused.get_json()["message"] == (
        "Zerodha still has 1 running Live strategy and 2 positions under scalping "
        "protection. They are not moved to another broker. First stop the strategies "
        "and protection, then switch. Nothing was changed."
    )


def test_starting_a_login_needs_a_listed_broker(stores, environment):
    response = _signed_in(_app()).post("/auth/broker/login", json={"broker": "../etc"})

    assert response.status_code == 400


def test_an_answer_no_login_started_is_refused(stores, environment, completed):
    """PINNED DEFECT. Any request token arriving while the trader was signed in
    completed a login, so a link could connect OpenAlgo to someone else's account."""
    environment.write(ENV_ZERODHA)
    exchanged = []
    app = _app()
    app.broker_auth_functions = {
        "zerodha_auth": lambda code: exchanged.append(code) or ("attacker-token", None)
    }

    response = _signed_in(app).get("/zerodha/callback?request_token=attacker")

    assert response.status_code == 302
    assert (
        response.headers["Location"]
        .split("&broker=")[0]
        .endswith("/broker?error=login_not_started")
    )
    assert completed == []
    # Refused before the code ever reaches the broker.
    assert exchanged == []


def test_a_refusal_names_the_broker_so_its_card_shows_it(stores, environment, completed):
    """Select Broker shows the sentence on that broker's card, as OpenAlgo Desktop does."""
    environment.write(ENV_ZERODHA)
    app = _app()
    app.broker_auth_functions = {"zerodha_auth": lambda code: ("t", None)}

    response = _signed_in(app).get("/zerodha/callback?request_token=x")

    assert response.headers["Location"] == "/broker?error=login_not_started&broker=zerodha"


def test_a_sign_in_that_starts_at_the_callback_needs_a_started_login(stores, environment):
    """A link opening /<broker>/callback must not start a sign-in (some brokers
    text the trader an OTP when it does) unless the trader pressed Connect."""
    keys_db.save_broker_keys("angel", {"api_key": "angel-app"}, None)
    app = _app()
    app.broker_auth_functions = {"angel_auth": lambda *a: (None, None, "unused")}
    client = _signed_in(app)

    linked = client.get("/angel/callback")
    client.post("/auth/broker/login", json={"broker": "angel"})
    started = client.get("/angel/callback")

    assert (
        linked.headers["Location"].split("&broker=")[0].endswith("/broker?error=login_not_started")
    )
    assert started.headers["Location"].endswith("/broker/angel/totp")


def test_a_started_login_completes_once(stores, environment, completed):
    environment.write(ENV_ZERODHA)
    app = _app()
    app.broker_auth_functions = {"zerodha_auth": lambda code: ("access", None)}
    client = _signed_in(app)

    client.post("/auth/broker/login", json={"broker": "zerodha"})
    state = _state_of(client)
    first = client.get(f"/zerodha/callback?request_token=ok&state={state}")
    replay = client.get(f"/zerodha/callback?request_token=ok&state={state}")

    assert first.get_data(as_text=True) == "logged in"
    assert completed == [("zkey123:access", USER, "zerodha")]
    assert (
        replay.headers["Location"].split("&broker=")[0].endswith("/broker?error=login_not_started")
    )


def test_the_callback_runs_with_the_saved_keys(stores, environment, completed):
    environment.write(ENV_ZERODHA)
    _save_fyers()
    seen = {}

    def fyers_auth(code):
        seen["key"] = os.getenv("BROKER_API_KEY")
        return "fy-token", None

    app = _app()
    app.broker_auth_functions = {"fyers_auth": fyers_auth}
    client = _signed_in(app)
    url = client.post("/auth/broker/login", json={"broker": "fyers"}).get_json()["url"]
    state = url.rsplit("state=", 1)[1]

    client.get(f"/fyers/callback?auth_code=c&state={state}")

    assert seen["key"] == "FYAPP-100"
    assert completed == [("fy-token", USER, "fyers")]


def test_a_state_broker_answer_is_checked_against_its_state(stores, environment, completed):
    _save_fyers()
    app = _app()
    app.broker_auth_functions = {"fyers_auth": lambda code: ("fy-token", None)}
    starter = _signed_in(app)
    starter.post("/auth/broker/login", json={"broker": "fyers"})

    # Another signed-in browser carrying a state it made up.
    wrong = _signed_in(app).get("/fyers/callback?auth_code=c&state=guessed")

    assert (
        wrong.headers["Location"].split("&broker=")[0].endswith("/broker?error=login_not_started")
    )
    assert completed == []


def _xts_post(client, state=None, token="xts-access"):
    query = f"?state={state}" if state else ""
    return client.post(
        f"/compositedge/callback{query}",
        data=f'session={{"accessToken": "{token}"}}',
        content_type="application/x-www-form-urlencoded",
    )


@pytest.fixture
def xts(stores, environment, monkeypatch):
    """CompositEdge with saved keys and an admin account, as the callback needs."""
    import database.user_db as user_db

    monkeypatch.setattr(user_db, "find_user_by_username", lambda: SimpleNamespace(username=USER))
    keys_db.save_broker_keys("compositedge", {"api_key": "ce-app", "api_secret": "ce-secret"}, None)
    app = _app()
    app.broker_auth_functions = {
        "compositedge_auth": lambda token: ("ce-token", "feed", "uid", None)
    }
    return app


def _started_xts_state(app):
    url = (
        _signed_in(app)
        .post("/auth/broker/login", json={"broker": "compositedge"})
        .get_json()["url"]
    )
    from urllib.parse import parse_qs, unquote, urlparse

    return_url = unquote(parse_qs(urlparse(url).query)["returnURL"][0])
    return parse_qs(urlparse(return_url).query)["state"][0]


def test_the_xts_return_address_carries_the_state(xts):
    url = (
        _signed_in(xts)
        .post("/auth/broker/login", json={"broker": "compositedge"})
        .get_json()["url"]
    )

    assert url.startswith(
        "https://xts.compositedge.com/interactive/thirdparty?appKey=ce-app&returnURL="
    )
    assert "http%3A%2F%2F127.0.0.1%3A5000%2Fcompositedge%2Fcallback%3Fstate%3D" in url


def test_an_xts_post_without_the_state_is_refused(xts, completed):
    """PINNED DEFECT. CompositEdge posts back without the cookie, and any such
    post logged the admin in with no password and no check at all."""
    _started_xts_state(xts)
    stranger = xts.test_client()

    missing = _xts_post(stranger)
    guessed = _xts_post(stranger, state="guessed")

    assert (
        missing.headers["Location"].split("&broker=")[0].endswith("/broker?error=login_not_started")
    )
    assert (
        guessed.headers["Location"].split("&broker=")[0].endswith("/broker?error=login_not_started")
    )
    with stranger.session_transaction() as sess:
        assert "user" not in sess and "logged_in" not in sess
    assert completed == []


def test_an_xts_post_with_the_state_completes_once(xts, completed):
    state = _started_xts_state(xts)

    accepted = _xts_post(xts.test_client(), state=state)
    replay = _xts_post(xts.test_client(), state=state)

    assert accepted.get_data(as_text=True) == "logged in"
    assert completed == [("ce-token", USER, "compositedge")]
    assert (
        replay.headers["Location"].split("&broker=")[0].endswith("/broker?error=login_not_started")
    )


def test_a_login_form_post_needs_the_csrf_token(stores, environment):
    keys_db.save_broker_keys("angel", {"api_key": "angel-app"}, None)
    calls = []
    app = _app(csrf=True)
    app.broker_auth_functions = {
        "angel_auth": lambda *args: calls.append(args) or (None, None, "Wrong PIN")
    }
    client = _signed_in(app)
    form = {"userid": "A1", "pin": "1234", "totp": "123456"}
    token = _csrf(client)
    client.post("/auth/broker/login", json={"broker": "angel"}, headers={"X-CSRFToken": token})

    refused = client.post("/angel/callback", data=form, headers={"Accept": "application/json"})
    client.post(
        "/angel/callback",
        data={**form, "csrf_token": token},
        headers={"Accept": "application/json"},
    )

    assert refused.status_code == 400
    assert refused.get_json()["code"] == "form_expired"
    assert calls == [("A1", "1234", "123456")]


# --------------------------------------------------------------------------
# Sessions: a logout ends every device's sign-in; a broker-less sign-in ends
# at the rollover
# --------------------------------------------------------------------------


def test_a_revocation_ends_every_earlier_sign_in(stores, environment):
    # A broker is configured, so a signed-in browser gets 200 from the probe.
    environment.write(ENV_ZERODHA)
    app = _app()
    other_device = _signed_in(app)
    assert _probe(other_device) == 200

    auth_db.revoke_all_sessions(USER)

    assert _probe(other_device) == 401
    with other_device.session_transaction() as sess:
        assert "user" not in sess
    assert _probe(_signed_in(app)) == 200


def test_a_revoked_broker_session_is_no_longer_valid(stores, environment):
    from utils.session import is_session_valid

    app = _app()
    signed_in = datetime.now(IST).isoformat()
    with app.test_request_context("/"):
        from flask import session

        session.update(user=USER, logged_in=True, login_time=signed_in, auth_at=signed_in)
        assert is_session_valid() is True
        auth_db.revoke_all_sessions(USER)
        assert is_session_valid() is False


def test_a_broker_less_sign_in_ends_at_the_rollover(stores, environment):
    environment.write(ENV_ZERODHA)
    app = _app()
    stale = _signed_in(app)
    with stale.session_transaction() as sess:
        sess["auth_at"] = (last_rollover_boundary() - timedelta(minutes=1)).isoformat()
    legacy = app.test_client()
    with legacy.session_transaction() as sess:
        sess["user"] = USER

    assert _probe(stale) == 401
    assert _probe(legacy) == 401
    assert _probe(_signed_in(app)) == 200


def test_logout_and_password_changes_record_the_revocation(stores, environment, monkeypatch):
    revoked = []
    monkeypatch.setattr(auth_db, "revoke_all_sessions", lambda name: revoked.append(name))
    monkeypatch.setattr(auth_bp_module, "upsert_auth", lambda *a, **k: 1)
    monkeypatch.setattr(auth_bp_module.socketio, "emit", lambda *a, **k: None)
    app = _app()

    broker_less = _signed_in(app)
    broker_less.post("/auth/logout", headers={"Sec-Fetch-Site": "same-origin"})
    assert revoked == []  # signing out of the broker page ends only that browser

    logged_in = _signed_in(app, logged_in=True, login_time=datetime.now(IST).isoformat())
    logged_in.post("/auth/logout", headers={"Sec-Fetch-Site": "same-origin"})
    assert revoked == [USER]


# --------------------------------------------------------------------------
# The websocket proxy, 5paisa, the migration and the startup check
# --------------------------------------------------------------------------


def test_the_proxy_puts_the_keys_in_place_after_importing_the_adapter(monkeypatch):
    import websocket_proxy.broker_factory as factory

    order = []
    monkeypatch.setattr(
        factory, "_get_adapter_class", lambda name: order.append("import") or object
    )
    monkeypatch.setattr(
        broker_keys,
        "use_broker_keys",
        lambda broker, check_live=True: order.append(("keys", broker, check_live)),
    )

    factory.create_broker_adapter("fyers", use_pooling=False)

    assert order == ["import", ("keys", "fyers", False)]


def test_fivepaisa_reads_its_keys_when_called(monkeypatch):
    """PINNED DEFECT. 5paisa split BROKER_API_KEY at import, so importing it with
    another broker's keys in place raised, and it kept stale keys after a switch."""
    import importlib

    monkeypatch.setenv("BROKER_API_KEY", "not-a-5paisa-key")
    order_api = importlib.reload(importlib.import_module("broker.fivepaisa.api.order_api"))
    data = importlib.reload(importlib.import_module("broker.fivepaisa.api.data"))

    monkeypatch.setenv("BROKER_API_KEY", "UK:::UID:::CL1")

    assert order_api._client_request() == {"head": {"key": "UK"}, "body": {"ClientCode": "CL1"}}
    assert data._fivepaisa_keys() == ("UK", "UID", "CL1")


def _migrate(db_file, *args):
    env = {**os.environ, "DATABASE_URL": f"sqlite:///{db_file.as_posix()}"}
    return subprocess.run(
        [sys.executable, str(Path("upgrade") / "migrate_broker_keys.py"), *args],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )


def test_the_migration_adds_its_tables_once(tmp_path):
    db_file = tmp_path / "openalgo.db"
    import sqlite3
    from contextlib import closing

    # closing(): a sqlite3 connection used as a context manager commits but
    # stays open, and Windows cannot remove a file that is still open.
    with closing(sqlite3.connect(db_file)) as conn:
        conn.execute("CREATE TABLE users (id INTEGER PRIMARY KEY)")
        conn.commit()

    status = _migrate(db_file, "--status")
    assert status.returncode == 0, status.stdout + status.stderr
    assert "Would create 3 table(s) and add 0 column(s)." in status.stdout

    first = _migrate(db_file)
    again = _migrate(db_file)

    assert first.returncode == 0 and "[OK] Created broker_keys" in first.stdout
    assert again.returncode == 0 and "[SKIP] All tables already exist" in again.stdout
    with closing(sqlite3.connect(db_file)) as conn:
        names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master")}
    assert {
        "broker_keys",
        "session_revocations",
        "broker_login_states",
        "ix_broker_keys_broker",
    } <= names
    with closing(sqlite3.connect(db_file)) as conn:
        columns = {r[1] for r in conn.execute("PRAGMA table_info(broker_keys)")}
    assert "rate_plan" in columns


def test_the_migration_adds_only_what_is_missing(tmp_path):
    """A database that already has some of the tables (an earlier build of
    this change, or a start that created them) gets the rest, and its rows
    are left alone."""
    import sqlite3
    from contextlib import closing

    db_file = tmp_path / "openalgo.db"
    with closing(sqlite3.connect(db_file)) as conn:
        conn.execute(
            "CREATE TABLE broker_keys (id INTEGER PRIMARY KEY, broker VARCHAR(50) NOT NULL UNIQUE, "
            "api_key TEXT NOT NULL, api_secret TEXT NOT NULL, api_key_market TEXT NOT NULL, "
            "api_secret_market TEXT NOT NULL, redirect_url VARCHAR(500) NOT NULL, "
            "created_at DATETIME, updated_at DATETIME)"
        )
        conn.execute(
            "INSERT INTO broker_keys (broker, api_key, api_secret, api_key_market, "
            "api_secret_market, redirect_url) VALUES ('fyers', 'c1', 'c2', '', '', '')"
        )
        conn.commit()

    status = _migrate(db_file, "--status")
    applied = _migrate(db_file)

    assert "Would create 2 table(s) and add 1 column(s)." in status.stdout
    assert "broker_keys            present" in status.stdout
    assert "broker_keys.rate_plan" in status.stdout
    assert "[OK] Created session_revocations" in applied.stdout
    # The API plan column (Fyers Standard or Prime) reaches an install that
    # already had the broker keys table, empty: every broker on its default.
    assert "[OK] Added broker_keys.rate_plan" in applied.stdout
    assert "Created broker_keys" not in applied.stdout
    with closing(sqlite3.connect(db_file)) as conn:
        assert conn.execute("SELECT broker, api_key, rate_plan FROM broker_keys").fetchall() == [
            ("fyers", "c1", None)
        ]
    again = _migrate(db_file)
    assert again.returncode == 0 and "[SKIP] All columns already exist" in again.stdout


def test_the_migration_creates_no_database(tmp_path):
    db_file = tmp_path / "absent.db"

    result = _migrate(db_file)

    assert result.returncode == 0
    assert not db_file.exists()


def _run_startup_check(tmp_path, redirect_url):
    """Run the real startup check against a copy of .sample.env."""
    root = tmp_path / "install"
    (root / "utils").mkdir(parents=True)
    (root / "utils" / "env_check.py").write_text(
        (ROOT / "utils" / "env_check.py").read_text(encoding="utf-8"), encoding="utf-8"
    )
    sample = (ROOT / ".sample.env").read_text(encoding="utf-8")
    (root / ".sample.env").write_text(sample, encoding="utf-8")
    lines = []
    for line in sample.splitlines():
        key = line.split("=", 1)[0].strip()
        if key == "REDIRECT_URL":
            line = f"REDIRECT_URL = '{redirect_url}'"
        elif key in ("BROKER_API_KEY", "BROKER_API_SECRET") and not redirect_url:
            line = f"{key} = ''"
        elif key in ("APP_KEY", "API_KEY_PEPPER"):
            line = f"{key} = '{os.urandom(32).hex()}'"
        lines.append(line)
    (root / ".env").write_text("\n".join(lines) + "\n", encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if not k.startswith(("BROKER_", "REDIRECT_"))}
    return subprocess.run(
        [
            sys.executable,
            "-c",
            "import sys; sys.path.insert(0, sys.argv[1]); "
            "from utils.env_check import load_and_check_env_variables as check; "
            "check(); print('STARTED')",
            str(root),
        ],
        cwd=root,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )


def test_startup_accepts_an_env_without_a_broker(tmp_path):
    result = _run_startup_check(tmp_path, "")

    assert "STARTED" in result.stdout, result.stdout + result.stderr
    assert "add your broker keys in Broker Configuration" in result.stdout


def _bare_install(tmp_path):
    """A fresh download: the startup check and .sample.env, no .env, no database."""
    root = tmp_path / "fresh"
    (root / "utils").mkdir(parents=True)
    (root / "utils" / "env_check.py").write_text(
        (ROOT / "utils" / "env_check.py").read_text(encoding="utf-8"), encoding="utf-8"
    )
    (root / ".sample.env").write_bytes((ROOT / ".sample.env").read_bytes())
    return root


def _start(root):
    env = {k: v for k, v in os.environ.items() if not k.startswith(("BROKER_", "REDIRECT_"))}
    for key in ("APP_KEY", "API_KEY_PEPPER", "FERNET_SALT", "DATABASE_URL"):
        env.pop(key, None)
    return subprocess.run(
        [
            sys.executable,
            "-c",
            "import sys; sys.path.insert(0, sys.argv[1]); "
            "from utils.env_check import load_and_check_env_variables as check; "
            "check(); print('STARTED')",
            str(root),
        ],
        cwd=root,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )


def test_a_fresh_download_starts_and_writes_its_own_env(tmp_path):
    """Download OpenAlgo, run it: .env is created with fresh keys and no broker."""
    from dotenv import dotenv_values

    root = _bare_install(tmp_path)

    result = _start(root)

    assert "STARTED" in result.stdout, result.stdout + result.stderr
    assert "Created .env from .sample.env" in result.stdout
    created = dotenv_values(root / ".env")
    sample = dotenv_values(root / ".sample.env")
    assert len(created["APP_KEY"]) == 64 and len(created["API_KEY_PEPPER"]) == 64
    assert len(created["FERNET_SALT"]) == 32
    for key in ("APP_KEY", "API_KEY_PEPPER", "FERNET_SALT"):
        assert "PLACEHOLDER" not in created[key]
        int(created[key], 16)
    for key in ("BROKER_API_KEY", "BROKER_API_SECRET", "REDIRECT_URL"):
        assert created[key] == ""
    assert created["FLASK_HOST_IP"] == sample["FLASK_HOST_IP"] == "127.0.0.1"
    assert created["ENV_CONFIG_VERSION"] == sample["ENV_CONFIG_VERSION"]
    if os.name == "posix":
        assert (root / ".env").stat().st_mode & 0o077 == 0
    assert not list(root.glob(".env.*.tmp"))


def test_every_fresh_install_gets_its_own_keys(tmp_path):
    from dotenv import dotenv_values

    first, second = _bare_install(tmp_path / "a"), _bare_install(tmp_path / "b")
    _start(first)
    _start(second)

    assert dotenv_values(first / ".env")["APP_KEY"] != dotenv_values(second / ".env")["APP_KEY"]


@pytest.mark.parametrize("database", ["openalgo.db", "openalgo2.db", "logs.db"])
def test_no_env_is_made_over_an_existing_database(tmp_path, database):
    """New keys would make the stored passwords and tokens unreadable, whatever
    the database is called (a second instance keeps openalgo2.db)."""
    root = _bare_install(tmp_path)
    (root / "db").mkdir()
    (root / "db" / database).write_bytes(b"")

    result = _start(root)

    assert result.returncode == 1
    assert not (root / ".env").exists()
    assert "restore your .env" in result.stdout


def test_a_fresh_clone_with_only_the_db_readme_gets_its_env(tmp_path):
    root = _bare_install(tmp_path)
    (root / "db").mkdir()
    (root / "db" / "readme.txt").write_text("database files live here\n", encoding="utf-8")

    result = _start(root)

    assert "STARTED" in result.stdout, result.stdout + result.stderr
    assert (root / ".env").exists()


def test_an_existing_env_is_never_rewritten(tmp_path):
    from utils.env_check import create_env_from_sample

    env = tmp_path / ".env"
    env.write_text("APP_KEY = 'mine'\n", encoding="utf-8")

    assert create_env_from_sample(str(env), str(ROOT / ".sample.env")) is False
    assert env.read_text(encoding="utf-8") == "APP_KEY = 'mine'\n"


def test_a_route_needing_a_broker_login_keeps_a_broker_less_sign_in(stores, environment):
    """PINNED DEFECT. Found driving the broker keys page: a browser error made
    the page report it to a route that needs a broker login, the decorator
    treated the broker-less sign-in as expired, revoked tokens, broadcast a
    logout and cleared the session, so the next save went back to /login."""
    from utils.session import check_session_validity

    _logged_in("zerodha")
    app = _app()

    @app.route("/needs-broker")
    @check_session_validity
    def needs_broker():
        return "ok"

    client = _signed_in(app)
    refused = client.get("/needs-broker", headers={"Accept": "application/json"})

    assert refused.status_code == 401
    with client.session_transaction() as sess:
        assert sess["user"] == USER
    assert client.get("/api/broker/credentials").status_code == 200
    assert auth_db.Auth.query.filter_by(name=USER).one().is_revoked is False


REAL_ENV_LINES = {
    "APP_KEY": "a1" * 32,
    "API_KEY_PEPPER": "b2" * 32,
    "FERNET_SALT": "c3" * 16,
    "BROKER_API_KEY": "zkey123",
    "BROKER_API_SECRET": "zsecret456",
    "BROKER_API_KEY_MARKET": "",
    "BROKER_API_SECRET_MARKET": "",
    "REDIRECT_URL": "http://127.0.0.1:5000/zerodha/callback",
}


def _existing_install(tmp_path):
    """An install that already has a .env with its own keys and broker."""
    root = _bare_install(tmp_path)
    lines = []
    for line in (root / ".sample.env").read_text(encoding="utf-8").splitlines():
        key = line.split("=", 1)[0].strip()
        if key in REAL_ENV_LINES and not line.lstrip().startswith("#"):
            line = f"{key} = '{REAL_ENV_LINES[key]}'"
        lines.append(line)
    # API_KEY_PEPPER then FERNET_SALT adjacent, as a provisioned install has them.
    text = "\n".join(lines) + "\n"
    (root / ".env").write_text(text, encoding="utf-8")
    return root


def test_startup_never_changes_an_existing_envs_keys_or_broker(tmp_path):
    """An existing .env keeps its APP_KEY, pepper, salt and broker values, on a
    server or a container restart. The only edit startup may make to such a
    file is moving the FERNET_SALT line next to API_KEY_PEPPER, value kept;
    after that, starting again leaves the file byte for byte as it was."""
    import hashlib

    from dotenv import dotenv_values

    root = _existing_install(tmp_path)

    first = _start(root)
    settled = hashlib.sha256((root / ".env").read_bytes()).hexdigest()
    second = _start(root)

    assert "STARTED" in first.stdout, first.stdout + first.stderr
    assert "STARTED" in second.stdout
    assert "Created .env" not in first.stdout
    after = dotenv_values(root / ".env")
    for key, value in REAL_ENV_LINES.items():
        assert after[key] == value, key
    assert hashlib.sha256((root / ".env").read_bytes()).hexdigest() == settled


def test_using_saving_and_forgetting_other_brokers_never_writes_the_env_file(stores, environment):
    """Broker keys reach the plugins through the process environment only; the
    .env file is read, never written, by using a broker, saving or forgetting
    another broker's keys, or starting a login."""
    environment.write(ENV_ZERODHA)
    _save_fyers()
    before = environment.file.read_bytes()
    client = _signed_in(_app())

    broker_keys.use_broker_keys("fyers")
    broker_keys.use_broker_keys("zerodha")
    _put(client, "fyers", api_secret="other")
    _forget(client, "fyers")
    client.post("/auth/broker/login", json={"broker": "zerodha"})

    assert environment.file.read_bytes() == before


# --------------------------------------------------------------------------
# The started-login state lives in the database, as hashes
# --------------------------------------------------------------------------


def _start_zerodha(app):
    client = _signed_in(app)
    client.post("/auth/broker/login", json={"broker": "zerodha"})
    with client.session_transaction() as sess:
        marker = dict(sess["broker_login"])
    return client, marker


def _state_of(client):
    """The state of the login this browser started, as the broker brings it back."""
    with client.session_transaction() as sess:
        return sess["broker_login"]["state"]


def test_a_started_login_survives_a_restart(stores, environment, completed):
    """The trader is at the broker's site when OpenAlgo restarts: the login
    still completes, because its state is in the database, not in memory."""
    environment.write(ENV_ZERODHA)
    app = _app()
    app.broker_auth_functions = {"zerodha_auth": lambda code: ("access", None)}
    client, marker = _start_zerodha(app)
    cookie = client.get_cookie("session").value

    restarted = _app()
    restarted.broker_auth_functions = {"zerodha_auth": lambda code: ("access", None)}
    browser = restarted.test_client()
    browser.set_cookie("session", cookie)
    answer = browser.get(f"/zerodha/callback?request_token=ok&state={marker['state']}")

    assert answer.get_data(as_text=True) == "logged in"
    assert completed == [("zkey123:access", USER, "zerodha")]


def test_only_digests_of_the_login_state_are_stored(stores, environment):
    import hashlib

    from sqlalchemy import text

    environment.write(ENV_ZERODHA)
    _client, marker = _start_zerodha(_app())

    with stores.engine.connect() as conn:
        row = conn.execute(text("SELECT nonce_hash, state_hash FROM broker_login_states")).one()

    assert row[0] == hashlib.sha256(marker["nonce"].encode()).hexdigest()
    assert row[1] == hashlib.sha256(marker["state"].encode()).hexdigest()
    assert marker["nonce"] not in row and marker["state"] not in row


def test_an_expired_login_is_refused(stores, environment, completed):
    from sqlalchemy import text

    environment.write(ENV_ZERODHA)
    app = _app()
    app.broker_auth_functions = {"zerodha_auth": lambda code: ("access", None)}
    client, _marker = _start_zerodha(app)
    with stores.engine.begin() as conn:
        conn.execute(text("UPDATE broker_login_states SET expires_at = '2000-01-01 00:00:00'"))

    answer = client.get("/zerodha/callback?request_token=ok")

    assert (
        answer.headers["Location"].split("&broker=")[0].endswith("/broker?error=login_not_started")
    )
    assert completed == []


def test_the_started_logins_stay_few(stores, environment):
    environment.write(ENV_ZERODHA)
    client = _signed_in(_app())

    for _ in range(keys_db.MAX_LOGIN_STATES + 5):
        client.post("/auth/broker/login", json={"broker": "zerodha"})

    assert keys_db.BrokerLoginState.query.count() == keys_db.MAX_LOGIN_STATES


def test_a_started_login_is_used_up_by_exactly_one_answer(stores, environment):
    keys_db.record_login_state("zerodha", "nonce-1", "state-1")
    state_id = keys_db.find_login_state("zerodha", nonce="nonce-1")

    assert keys_db.consume_login_state(state_id) is True
    assert keys_db.consume_login_state(state_id) is False
    assert keys_db.find_login_state("zerodha", nonce="nonce-1") is None


def test_a_copied_sample_env_starts_with_fresh_keys_and_no_broker(tmp_path):
    """cp .sample.env .env, then start: the public placeholder keys are replaced
    with fresh random ones and the "<broker>" placeholder means no broker is set
    in .env, so the broker is added in OpenAlgo. It used to stop startup."""
    from dotenv import dotenv_values

    root = _bare_install(tmp_path)
    (root / ".env").write_bytes((root / ".sample.env").read_bytes())

    first = _start(root)
    keys = dotenv_values(root / ".env")
    second = _start(root)

    assert "STARTED" in first.stdout, first.stdout + first.stderr
    assert "No broker is set in .env" in first.stdout
    assert "Created .env" not in first.stdout
    for key, length in (("APP_KEY", 64), ("API_KEY_PEPPER", 64), ("FERNET_SALT", 32)):
        assert "PLACEHOLDER" not in keys[key], key
        assert len(keys[key]) == length and int(keys[key], 16) >= 0
    # A later start keeps the keys it was given.
    assert "STARTED" in second.stdout
    assert dotenv_values(root / ".env") == keys


@pytest.fixture
def commit(monkeypatch):
    """The real handle_auth_success, with what reaches outside the test stubbed:
    the master contract, Socket.IO, and the feed and order-feed teardown."""
    from extensions import socketio
    from utils import auth_utils

    monkeypatch.setattr(auth_utils, "should_download_master_contract", lambda b: (False, "test"))
    monkeypatch.setattr(auth_utils, "try_start_cached_master_contract_load", lambda b: False)
    monkeypatch.setattr(auth_utils, "try_start_master_contract_download", lambda b, **k: False)
    monkeypatch.setattr(auth_utils, "start_master_contract_for_login", lambda b: "stubbed")
    emitted = []
    monkeypatch.setattr(socketio, "emit", lambda *a, **k: emitted.append(a[0]))
    noop = lambda *a, **k: None  # noqa: E731
    monkeypatch.setitem(
        sys.modules,
        "database.cache_invalidation",
        SimpleNamespace(publish_all_cache_invalidation=noop),
    )
    monkeypatch.setitem(
        sys.modules, "websocket_proxy.broker_factory", SimpleNamespace(cleanup_pools_for_user=noop)
    )
    monkeypatch.setattr("services.order_update_service.start_order_update_adapter", noop)
    monkeypatch.setattr("services.order_update_service.stop_order_update_adapter", noop)
    return emitted


def _commit(broker, token="new-token", path="/", **session_values):
    """Run the real commit of a login to `broker` from a fresh browser."""
    from utils.auth_utils import handle_auth_success

    with _app().test_request_context(path):
        from flask import session

        session["user"] = USER
        session["auth_at"] = datetime.now(UTC).isoformat()
        session.update(session_values)
        answer = handle_auth_success(token, USER, broker)
        return answer, dict(session)


def test_a_completed_login_to_another_broker_ends_the_live_session(stores, environment, commit):
    """Desktop parity: the old session ends when the new login completes, on
    every device; the browser that logged in stays signed in, on the new one."""
    environment.write(ENV_ZERODHA)
    _save_fyers()
    _logged_in("zerodha")
    broker_keys.use_broker_keys("zerodha")
    app = _app()
    other_device = _signed_in(app, logged_in=True, login_time=datetime.now(IST).isoformat())

    answer, this_session = _commit("fyers", "fy-token")

    row = auth_db.Auth.query.filter_by(name=USER).one()
    assert answer.status_code == 302
    assert (row.broker, row.is_revoked, auth_db.decrypt_token(row.auth)) == (
        "fyers",
        False,
        "fy-token",
    )
    assert broker_keys.live_broker() == "fyers"
    assert os.environ["BROKER_API_KEY"] == "FYAPP-100"
    assert _probe(other_device) == 401
    assert "force_logout" in commit
    with app.test_request_context("/"):
        from flask import session

        session.update(this_session)
        from utils.session import sign_in_revoked

        assert sign_in_revoked() is False
        assert session["broker"] == "fyers"


def test_a_failed_store_leaves_the_logged_in_broker_connected(
    stores, environment, commit, monkeypatch
):
    """AUDIT R11. The old session was ended before the new token was stored,
    so a write that failed left no broker connected at all."""
    from utils import auth_utils

    environment.write(ENV_ZERODHA)
    _save_fyers()
    _logged_in("zerodha")
    broker_keys.use_broker_keys("zerodha")
    other_device = _signed_in(_app(), logged_in=True, login_time=datetime.now(IST).isoformat())
    monkeypatch.setattr(auth_utils, "upsert_auth", lambda *a, **k: None)

    answer, this_session = _commit("fyers", "fy-token")

    row = auth_db.Auth.query.filter_by(name=USER).one()
    assert answer.status_code == 302
    assert (row.broker, row.is_revoked) == ("zerodha", False)
    assert broker_keys.live_broker() == "zerodha"
    assert os.environ["BROKER_API_KEY"] == "zkey123"
    assert _probe(other_device) == 200
    assert commit == []
    assert "logged_in" not in this_session


def test_a_login_that_would_strand_live_automation_does_not_complete(
    stores, environment, commit, monkeypatch
):
    """Checked again when the login completes: the old broker stays logged in,
    and the trader is sent back to its card with the reason."""
    environment.write(ENV_ZERODHA)
    _save_fyers()
    _logged_in("zerodha")
    monkeypatch.setattr(broker_switch, "_blockers", lambda username: (2, 0, 0, 0))

    refusal = broker_switch.refusal_for_login("fyers", USER)
    answer, _ = _commit("fyers", path="/fyers/callback")

    assert refusal.startswith("Zerodha still has 2 running Live strategies.")
    assert answer.headers["Location"] == "/broker?error=switch_refused&broker=fyers"
    assert broker_keys.live_broker() == "zerodha"
    assert auth_db.Auth.query.filter_by(name=USER).one().broker == "zerodha"


def test_a_logged_in_crypto_broker_keeps_its_session_past_the_rollover(
    stores, environment, monkeypatch
):
    """Delta Exchange trades around the clock. The installer turns the daily
    expiry off when it is chosen at install time; a crypto broker whose keys are
    saved in OpenAlgo never passed the installer, so the logged-in broker
    decides. An abandoned Delta login decides nothing: its callback put Delta's
    keys in the environment, but the stored session is unchanged."""
    from utils.session import is_session_expiry_disabled

    monkeypatch.delenv("DISABLE_SESSION_EXPIRY", raising=False)
    monkeypatch.setenv("VALID_BROKERS", "zerodha,deltaexchange")
    environment.write(ENV_ZERODHA)
    keys_db.save_broker_keys("deltaexchange", {"api_key": "d-key", "api_secret": "d-sec"}, None)
    broker_keys.forget_logged_in_broker()

    broker_keys.use_broker_keys("deltaexchange")
    assert os.environ["BROKER_API_KEY"] == "d-key"
    assert is_session_expiry_disabled() is False

    _logged_in("deltaexchange")
    broker_keys.forget_logged_in_broker()
    assert is_session_expiry_disabled() is True
    assert broker_keys.broker_type("../zerodha") == ""


def _password_changed_today(broker):
    """A live broker token whose device sessions a password change cleared."""
    now = datetime.now(IST).replace(tzinfo=None)
    auth_db.db_session.add(
        auth_db.Auth(name=USER, auth=auth_db.encrypt_token("tok"), broker=broker, is_revoked=False)
    )
    auth_db.db_session.add(
        auth_db.LoginAttempt(
            username=USER, status="success", login_type="oauth", broker=broker, timestamp=now
        )
    )
    auth_db.db_session.commit()


def test_a_password_change_does_not_free_the_broker_slot(stores, environment):
    """PINNED DEFECT (review). A password change clears every device session but
    leaves the broker token live; the slot was judged by device sessions alone,
    so a login to another broker wrote its keys under the live session."""
    environment.write(ENV_ZERODHA)
    _save_fyers()
    _password_changed_today("zerodha")

    assert auth_db.get_active_sessions(USER) == []
    client = _signed_in(_app())
    started = client.post("/auth/broker/login", json={"broker": "fyers"})
    listed = client.get("/api/broker/list").get_json()["data"]

    # Still the logged-in broker, and starting another login wrote nothing.
    assert listed["logged_in"] == "zerodha"
    assert started.status_code == 200
    assert os.environ["BROKER_API_KEY"] == "zkey123"


def test_a_login_recorded_before_the_rollover_does_not_hold_the_slot(stores, environment):
    environment.write(ENV_ZERODHA)
    _save_fyers()
    auth_db.db_session.add(
        auth_db.Auth(
            name=USER, auth=auth_db.encrypt_token("tok"), broker="zerodha", is_revoked=False
        )
    )
    auth_db.db_session.add(
        auth_db.LoginAttempt(
            username=USER,
            status="success",
            login_type="oauth",
            broker="zerodha",
            timestamp=(last_rollover_boundary() - timedelta(hours=2)).replace(tzinfo=None),
        )
    )
    auth_db.db_session.commit()

    assert broker_keys.live_broker() is None


def test_a_sign_in_is_never_stamped_at_or_before_the_last_revocation(stores, environment):
    """PINNED DEFECT (review). Windows with Python 3.12 ticks about every 15 ms:
    ending a broker session revoked and re-stamped this browser in one tick,
    and the browser it promised to keep signed in read as ended."""
    from sqlalchemy import text

    from utils.session import mark_signed_in, sign_in_revoked

    future = datetime.now(UTC) + timedelta(milliseconds=50)
    with stores.engine.begin() as conn:
        conn.execute(
            text("INSERT INTO session_revocations (username, revoked_at) VALUES (:u, :t)"),
            {"u": USER, "t": future.replace(tzinfo=None)},
        )
    auth_db._session_revocation_cache.invalidate()

    with _app().test_request_context("/"):
        from flask import session

        session["user"] = USER
        mark_signed_in()

        assert datetime.fromisoformat(session["auth_at"]) > future
        assert sign_in_revoked() is False


def test_what_counts_as_live_automation(tmp_path, monkeypatch):
    """Strategy module runs in Live mode, OpenScript runs started Live, and while
    the platform is live, running Python strategies and protected positions."""
    import database.settings_db as settings_db
    import database.strategy_module_db as sm
    import services.openscript_run_config as run_config
    import services.openscript_running as running

    engine = create_db_engine(f"sqlite:///{(tmp_path / 'sm.db').as_posix()}")
    session, previous = _swap_store(monkeypatch, sm, engine)
    try:
        for i, (status, mode) in enumerate(
            [("running", "live"), ("running", "sandbox"), ("stopped", "live")]
        ):
            strategy = sm.SmStrategy(
                user_id=USER,
                name=f"s{i}",
                universe_tab="index",
                underlying="NIFTY",
                underlying_exchange="NSE_INDEX",
                webhook_token_hash=f"{i:064d}",
                status=status,
            )
            session.add(strategy)
            session.flush()
            run = sm.SmStrategyRun(strategy_id=strategy.id, mode=mode)
            session.add(run)
            session.flush()
            strategy.current_run_id = run.id
        session.commit()
        modes = {"a": "live", "b": "sandbox", "c": ""}
        monkeypatch.setattr(running, "all_running", lambda: dict.fromkeys(modes, {}))
        monkeypatch.setattr(run_config, "run_mode_of", lambda name: modes[name])
        python_host = SimpleNamespace(snapshot_running_strategies=lambda: [("1", "x"), ("2", "y")])
        monitor = SimpleNamespace(protected_count=lambda: 3)
        scalping = SimpleNamespace(get_scalping_risk_monitor=lambda: monitor)
        monkeypatch.setitem(sys.modules, "blueprints.python_strategy", python_host)
        monkeypatch.setitem(sys.modules, "services.scalping_risk_monitor_service", scalping)

        monkeypatch.setattr(settings_db, "get_analyze_mode", lambda: False)
        live_platform = _REAL_BLOCKERS(USER)
        monkeypatch.setattr(settings_db, "get_analyze_mode", lambda: True)
        analyzer = _REAL_BLOCKERS(USER)
    finally:
        sm.Base.query = previous
        session.remove()
        engine.dispose()

    # An OpenScript run with no recorded mode follows the platform.
    assert live_platform == (1, 2, 2, 3)
    assert analyzer == (1, 1, 0, 0)


def test_no_strategy_table_means_none_running(tmp_path, monkeypatch):
    import database.strategy_module_db as sm

    engine = create_db_engine(f"sqlite:///{(tmp_path / 'empty.db').as_posix()}")
    from sqlalchemy.orm import scoped_session, sessionmaker

    monkeypatch.setattr(sm, "db_session", scoped_session(sessionmaker(bind=engine)))
    previous = sm.Base.__dict__["query"]
    sm.Base.query = sm.db_session.query_property()
    try:
        assert sm.count_live_running_strategies(USER) == 0
    finally:
        sm.Base.query = previous
        engine.dispose()


def test_a_check_that_cannot_run_refuses_the_switch(monkeypatch):
    def broken(username):
        raise RuntimeError("database unavailable")

    monkeypatch.setattr(broker_switch, "_blockers", broken)

    assert broker_switch.switch_refusal("zerodha", USER) == (
        "OpenAlgo could not check whether anything still runs on Zerodha. "
        "Nothing was changed. Try again."
    )


def test_a_login_to_the_logged_in_broker_ends_nothing(stores, environment, commit):
    environment.write(ENV_ZERODHA)
    _logged_in("zerodha")
    other_device = _signed_in(_app(), logged_in=True, login_time=datetime.now(IST).isoformat())

    assert broker_switch.refusal_for_login("zerodha", USER) is None
    answer, _ = _commit("zerodha", "tok")

    assert answer.status_code == 302
    assert broker_keys.live_broker() == "zerodha"
    assert _probe(other_device) == 200
    assert "force_logout" not in commit


@pytest.mark.parametrize(("broker", "other_devices"), [("deltaexchange", 401), ("fyers", 200)])
def test_logins_the_rollover_ended_stay_ended_after_a_crypto_login(
    stores, environment, commit, broker, other_devices
):
    """A crypto login turns the daily expiry off, and with it what kept an
    earlier broker's login, or a copy of its cookie, signed out."""
    environment.write(ENV_ZERODHA)
    _save_fyers()
    _logged_in("zerodha", fresh=False)
    assert broker_keys.live_broker() is None
    other_device = _signed_in(_app(), logged_in=True, login_time=datetime.now(IST).isoformat())

    _commit(broker, "new-token")

    assert broker_keys.live_broker() == broker
    assert _probe(other_device) == other_devices


def test_a_crypto_login_after_a_logout_keeps_the_sign_ins_since(stores, environment, commit):
    """The logout ended every earlier one already."""
    environment.write(ENV_ZERODHA)
    _logged_in("zerodha")
    auth_db.upsert_auth(USER, "", "", revoke=True)
    auth_db.revoke_all_sessions(USER)
    other_device = _signed_in(_app())

    _commit("deltaexchange", "new-token")

    assert broker_keys.live_broker() == "deltaexchange"
    assert _probe(other_device) == 200
    assert "force_logout" not in commit


def test_an_expired_device_spares_a_login_that_is_still_finishing(
    stores, environment, commit, monkeypatch
):
    """Closing the old feed can take seconds, with the new token stored already."""
    from flask import session

    from utils.session import revoke_user_tokens

    environment.write(ENV_ZERODHA)
    _logged_in("zerodha", fresh=False)
    yesterday = last_rollover_boundary() - timedelta(hours=1)

    asked = []

    def close_the_old_feed(*_args, **_options):
        if asked:
            return
        asked.append("an expired device asks for a page")
        with _app().test_request_context("/"):
            session.update(user=USER, logged_in=True, login_time=yesterday.isoformat())
            revoke_user_tokens(revoke_db_tokens=True)

    monkeypatch.setitem(
        sys.modules,
        "websocket_proxy.broker_factory",
        SimpleNamespace(cleanup_pools_for_user=close_the_old_feed),
    )

    _commit("zerodha", "token-of-today")

    assert asked
    row = auth_db.Auth.query.filter_by(name=USER).populate_existing().one()
    assert (row.is_revoked, auth_db.decrypt_token(row.auth)) == (False, "token-of-today")


def test_a_login_during_the_teardown_of_an_expired_one_keeps_its_device(
    stores, environment, commit, monkeypatch
):
    """Without its device on the list, the next expired one would end its token."""
    from flask import session

    from utils.session import revoke_user_tokens

    environment.write(ENV_ZERODHA)
    _logged_in("zerodha", fresh=False)
    yesterday = last_rollover_boundary() - timedelta(hours=1)
    logins = []

    def close_the_old_feed(*_args, **_options):
        if not logins:
            logins.append("the trader logs in meanwhile")
            _commit("zerodha", "token-of-today")

    monkeypatch.setitem(
        sys.modules,
        "websocket_proxy.broker_factory",
        SimpleNamespace(cleanup_pools_for_user=close_the_old_feed),
    )

    for _expired_device in range(2):
        with _app().test_request_context("/"):
            session.update(user=USER, logged_in=True, login_time=yesterday.isoformat())
            revoke_user_tokens(revoke_db_tokens=True)

    assert logins
    row = auth_db.Auth.query.filter_by(name=USER).populate_existing().one()
    assert (row.is_revoked, auth_db.decrypt_token(row.auth)) == (False, "token-of-today")
    assert len(auth_db.get_active_sessions(USER)) == 1


@pytest.mark.parametrize("moment", ["before the notice", "before the old feed closes"])
def test_a_login_stored_since_keeps_its_pages_and_its_feed(
    stores, environment, commit, monkeypatch, moment
):
    """What ending an expired login still has to do would end the new one's."""
    from flask import session

    from extensions import socketio
    from utils.session import revoke_user_tokens

    environment.write(ENV_ZERODHA)
    _logged_in("zerodha", fresh=False)
    yesterday = last_rollover_boundary() - timedelta(hours=1)
    told, stopped = [], []
    clear_user_sessions = auth_db.clear_user_sessions

    def log_in_again():
        monkeypatch.setattr(auth_db, "clear_user_sessions", clear_user_sessions)
        _commit("zerodha", "token-of-today")

    def clear(username):
        clear_user_sessions(username)
        if moment == "before the notice":
            log_in_again()

    def emit(event, *_args, **_options):
        if event == "force_logout":
            told.append(event)
            log_in_again()

    monkeypatch.setattr(auth_db, "clear_user_sessions", clear)
    monkeypatch.setattr(socketio, "emit", emit)
    monkeypatch.setattr(
        "services.order_update_service.stop_order_update_adapter", lambda user: stopped.append(user)
    )

    with _app().test_request_context("/"):
        session.update(user=USER, logged_in=True, login_time=yesterday.isoformat())
        revoke_user_tokens(revoke_db_tokens=True)

    assert len(told) == (0 if moment == "before the notice" else 1)
    assert stopped == []
    assert auth_db.get_auth_token(USER) == "token-of-today"


def test_the_old_feed_closes_when_the_store_cannot_be_read_again(
    stores, environment, commit, monkeypatch
):
    from flask import session

    import utils.session as session_utils

    environment.write(ENV_ZERODHA)
    _logged_in("zerodha", fresh=False)
    yesterday = last_rollover_boundary() - timedelta(hours=1)
    stopped = []
    stored_login = session_utils._stored_login

    def unreadable_once_ended(username):
        stored = stored_login(username)
        if stored[2]:
            raise RuntimeError("database is locked")
        return stored

    monkeypatch.setattr(session_utils, "_stored_login", unreadable_once_ended)
    monkeypatch.setattr(
        "services.order_update_service.stop_order_update_adapter", lambda user: stopped.append(user)
    )

    with _app().test_request_context("/"):
        session.update(user=USER, logged_in=True, login_time=yesterday.isoformat())
        session_utils.revoke_user_tokens(revoke_db_tokens=True)

    assert stopped == [USER]


def test_a_crypto_login_ends_a_resumed_one_too(stores, environment, commit):
    """A password change ended the login that was resumed afterwards."""
    environment.write(ENV_ZERODHA)
    _logged_in("zerodha", fresh=False)
    auth_db.revoke_all_sessions(USER)
    auth_db.log_login_attempt(USER, status="success", login_type="resume", broker="zerodha")
    other_device = _signed_in(_app(), logged_in=True, login_time=datetime.now(IST).isoformat())

    _commit("deltaexchange", "new-token")

    assert _probe(other_device) == 401


def test_a_crypto_login_again_ends_nothing(stores, environment, commit):
    environment.write(ENV_ZERODHA)
    _logged_in("deltaexchange")
    auth_db.upsert_auth(USER, "", "deltaexchange", revoke=True)
    assert broker_keys.live_broker() is None
    other_device = _signed_in(_app(), logged_in=True, login_time=datetime.now(IST).isoformat())

    _commit("deltaexchange", "new-token")

    assert _probe(other_device) == 200


def test_a_login_that_is_not_stored_leaves_the_browser_on_its_broker(
    stores, environment, commit, monkeypatch
):
    """The broker in the cookie decides whether the login outlives the rollover."""
    from utils import auth_utils

    environment.write(ENV_ZERODHA)
    _save_fyers()
    _logged_in("zerodha")
    broker_keys.use_broker_keys("zerodha")
    monkeypatch.setattr(auth_utils, "upsert_auth", lambda *a, **k: None)
    app = _app()
    app.broker_auth_functions = {"fyers_auth": lambda code: ("fy-token", None)}
    client = _signed_in(
        app, logged_in=True, broker="zerodha", login_time=datetime.now(IST).isoformat()
    )
    url = client.post("/auth/broker/login", json={"broker": "fyers"}).get_json()["url"]

    answer = client.get(f"/fyers/callback?auth_code=c&state={url.rsplit('state=', 1)[1]}")

    assert answer.headers["Location"].endswith("/auth/broker")
    with client.session_transaction() as cookie:
        assert cookie["broker"] == "zerodha"


def test_a_login_that_does_not_complete_never_touches_the_live_brokers_keys(stores, environment):
    """The callback of a login to another broker calls that broker with its
    own keys, staged for that request only, while the logged-in broker keeps
    its keys; refused, failed or only showing a form, nothing changes."""
    environment.write(ENV_ZERODHA)
    _save_fyers()
    _logged_in("zerodha")
    broker_keys.use_broker_keys("zerodha")
    app = _app()
    seen = {}

    def failing_exchange(code):
        seen["key"] = os.getenv("BROKER_API_KEY")
        seen["process"] = broker_keys._process_value("BROKER_API_KEY")
        return None, "Invalid auth code"

    app.broker_auth_functions = {"fyers_auth": failing_exchange}
    client = _signed_in(app)
    url = client.post("/auth/broker/login", json={"broker": "fyers"}).get_json()["url"]
    client.get(f"/fyers/callback?auth_code=c&state={url.rsplit('state=', 1)[1]}")

    assert seen == {"key": "FYAPP-100", "process": "zkey123"}
    assert os.environ["BROKER_API_KEY"] == "zkey123"
    assert broker_keys.login_slot_broker() is None


def test_a_refused_callback_leaves_a_login_under_way_alone(stores, environment):
    """PINNED DEFECT (security review). A refused or forged callback must not
    change the keys or the slot of a login in the middle of its exchange."""
    environment.write(ENV_ZERODHA)
    _save_fyers()
    _logged_in("zerodha")
    broker_keys.use_broker_keys("zerodha")
    holder = broker_keys.hold_login_slot("fyers")
    try:
        forged = _signed_in(_app()).get("/angel/callback?request_token=x")
        held = broker_keys.login_slot_held(holder)
    finally:
        broker_keys.release_login_slot(holder)

    assert (
        forged.headers["Location"].split("&broker=")[0].endswith("/broker?error=login_not_started")
    )
    assert held is True
    assert os.environ["BROKER_API_KEY"] == "zkey123"


def test_a_resume_waits_for_a_login_under_way(stores, environment):
    environment.write(ENV_ZERODHA)
    _save_fyers()
    _logged_in("zerodha")
    broker_keys.use_broker_keys("zerodha")
    for broker in ("fyers", "zerodha"):
        holder = broker_keys.hold_login_slot(broker)
        try:
            with _app().test_request_context("/"):
                resumed = auth_bp_module._try_resume_broker_session(USER)
            held = broker_keys.login_slot_held(holder)
        finally:
            broker_keys.release_login_slot(holder)

        assert resumed is None
        assert held is True
        assert os.environ["BROKER_API_KEY"] == "zkey123"


def test_a_completed_login_publishes_its_own_keys(stores, environment, commit):
    environment.write(ENV_ZERODHA)
    _save_fyers()
    _logged_in("zerodha")
    broker_keys.use_broker_keys("zerodha")
    app = _app()
    app.broker_auth_functions = {"fyers_auth": lambda code: ("fy-token", None)}
    client = _signed_in(app)
    url = client.post("/auth/broker/login", json={"broker": "fyers"}).get_json()["url"]

    answer = client.get(f"/fyers/callback?auth_code=c&state={url.rsplit('state=', 1)[1]}")

    assert answer.headers["Location"].endswith("/dashboard")
    assert auth_db.Auth.query.filter_by(name=USER).one().broker == "fyers"
    assert os.environ["BROKER_API_KEY"] == "FYAPP-100"
    assert broker_keys.login_slot_broker() is None


def test_a_password_change_ends_every_other_sign_in(stores, environment, monkeypatch):
    revoked = []
    monkeypatch.setattr(auth_db, "revoke_all_sessions", lambda name: revoked.append(name))
    monkeypatch.setattr(auth_db, "clear_user_sessions", lambda name: None)
    monkeypatch.setattr(auth_bp_module.socketio, "emit", lambda *a, **k: None)
    user = SimpleNamespace(id=1, check_password=lambda pw: True, set_password=lambda pw: None)
    monkeypatch.setattr(
        auth_bp_module,
        "User",
        SimpleNamespace(
            query=SimpleNamespace(filter_by=lambda **k: SimpleNamespace(first=lambda: user))
        ),
    )
    monkeypatch.setattr(auth_bp_module, "db_session", SimpleNamespace(commit=lambda: None))
    # The user store is a stand-in here; test_password_reset_grants.py covers
    # the open resets a password change ends.
    monkeypatch.setattr(auth_bp_module, "clear_password_reset_grants", lambda user_id: True)
    client = _signed_in(_app(), logged_in=True, login_time=datetime.now(IST).isoformat())

    response = client.post(
        "/auth/change-password",
        data={
            "old_password": "Old-pass1!",
            "new_password": "New-pass2!",
            "confirm_password": "New-pass2!",
        },
    )

    assert response.status_code == 200, response.get_data(as_text=True)
    assert revoked == [USER]


def test_a_started_login_is_won_by_exactly_one_of_two_racing_answers(stores, environment):
    """Answers for one login arriving together (a double redirect, a replay):
    the delete decides, so exactly one completes it."""
    import threading

    keys_db.record_login_state("zerodha", "nonce-race", "state-race")
    state_id = keys_db.find_login_state("zerodha", nonce="nonce-race")
    barrier = threading.Barrier(8)
    results = []

    def answer():
        barrier.wait()
        results.append(keys_db.consume_login_state(state_id))

    threads = [threading.Thread(target=answer) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)

    assert sorted(results) == [False] * 7 + [True]


def test_an_answer_whose_login_was_used_up_meanwhile_is_refused(stores, environment, completed):
    """Two answers for one login pass the entry check together. The one whose
    code exchange finishes second finds the login used up and must not
    complete a second time."""
    environment.write(ENV_ZERODHA)
    app = _app()
    client, marker = _start_zerodha(app)

    def exchange_while_the_other_answer_wins(code):
        keys_db.consume_login_state(keys_db.find_login_state("zerodha", nonce=marker["nonce"]))
        return "access", None

    app.broker_auth_functions = {"zerodha_auth": exchange_while_the_other_answer_wins}
    answer = client.get("/zerodha/callback?request_token=ok")

    assert (
        answer.headers["Location"].split("&broker=")[0].endswith("/broker?error=login_not_started")
    )
    assert completed == []


def test_an_answer_replayed_with_the_earlier_cookie_is_refused(stores, environment, completed):
    """Sessions are signed cookies, so the cookie from before the answer still
    carries the marker. The started login itself is used up, so a replay with
    that cookie, or a second redirect sent with it, completes nothing."""
    environment.write(ENV_ZERODHA)
    app = _app()
    app.broker_auth_functions = {"zerodha_auth": lambda code: ("access", None)}
    client, marker = _start_zerodha(app)
    cookie = client.get_cookie("session").value

    first = client.get(f"/zerodha/callback?request_token=ok&state={marker['state']}")
    replay_browser = app.test_client()
    replay_browser.set_cookie("session", cookie)
    replay = replay_browser.get(f"/zerodha/callback?request_token=ok&state={marker['state']}")

    assert first.get_data(as_text=True) == "logged in"
    assert (
        replay.headers["Location"].split("&broker=")[0].endswith("/broker?error=login_not_started")
    )
    assert completed == [("zkey123:access", USER, "zerodha")]


def test_the_last_check_matches_an_answer_by_itself(stores, environment):
    """verify_broker_return is what completes a login. The callback's entry
    check usually refuses first, so its own matching is pinned here."""
    keys_db.record_login_state("zerodha", "nonce-z", "state-z")
    keys_db.record_login_state("fyers", "nonce-f", "state-f")

    keys_db.record_login_state("angel", "nonce-a", "state-a")

    with _app().test_request_context():
        # Nothing started from this browser, and no state.
        with pytest.raises(broker_login.BrokerLoginRefused):
            broker_login.verify_broker_return("zerodha")
        # A broker that answers with the cookie cannot complete on a state alone.
        with pytest.raises(broker_login.BrokerLoginRefused):
            broker_login.verify_broker_return("angel", state="state-a")
        # Zerodha brings its state back: it completes by that, once.
        broker_login.verify_broker_return("zerodha", state="state-z")
        with pytest.raises(broker_login.BrokerLoginRefused):
            broker_login.verify_broker_return("zerodha", state="state-z")
        # A state issued for another broker.
        with pytest.raises(broker_login.BrokerLoginRefused):
            broker_login.verify_broker_return("pocketful", state="state-f")

        broker_login.verify_broker_return("fyers", state="state-f")
        with pytest.raises(broker_login.BrokerLoginRefused):
            broker_login.verify_broker_return("fyers", state="state-f")


def test_dhan_consent_needs_a_started_login(stores, environment, monkeypatch):
    """PINNED DEFECT (review). /dhan/initiate-oauth asked Dhan for a consent
    for any signed-in browser that opened it, a link from another site too."""
    from broker.dhan.api import auth_api as dhan_auth

    keys_db.save_broker_keys("dhan", {"api_key": "1100:::dhan-key", "api_secret": "s"}, None)
    asked = []
    monkeypatch.setattr(
        dhan_auth, "generate_consent", lambda client: asked.append(client) or ("c1", None)
    )
    monkeypatch.setattr(dhan_auth, "get_login_url", lambda consent: "https://auth.dhan.co/login")
    client = _signed_in(_app())

    linked = client.get("/dhan/initiate-oauth")
    assert (
        linked.headers["Location"].split("&broker=")[0].endswith("/broker?error=login_not_started")
    )
    assert asked == []

    client.post("/auth/broker/login", json={"broker": "dhan"})
    started = client.get("/dhan/initiate-oauth")
    assert started.status_code == 200
    assert asked == ["1100"]


def test_iifl_capital_carries_the_state_and_its_answer_is_checked(
    stores, environment, completed, monkeypatch
):
    """IIFL Capital returns to the callback address as given, by a GET or a
    POST; the state rides on that address, as OpenAlgo Desktop sends it."""
    from urllib.parse import parse_qs, urlparse

    import database.user_db as user_db

    monkeypatch.setattr(user_db, "find_user_by_username", lambda: SimpleNamespace(username=USER))
    monkeypatch.setenv("VALID_BROKERS", "iiflcapital")
    keys_db.save_broker_keys("iiflcapital", {"api_key": "iifl-app", "api_secret": "iifl-sec"}, None)
    app = _app()
    app.broker_auth_functions = {"iiflcapital_auth": lambda code, client: ("iifl-token", None)}
    starter = _signed_in(app)
    starter.post("/auth/broker/login", json={"broker": "iiflcapital"})

    start = starter.get("/iiflcapital/callback")
    return_url = parse_qs(urlparse(start.headers["Location"]).query)["redirecturl"][0]
    state = parse_qs(urlparse(return_url).query)["state"][0]

    forged = app.test_client().post(
        "/iiflcapital/callback?state=guessed", data={"authCode": "x", "clientId": "c"}
    )
    answered = app.test_client().post(
        f"/iiflcapital/callback?state={state}", data={"authCode": "a1", "clientId": "c1"}
    )

    assert (
        forged.headers["Location"].split("&broker=")[0].endswith("/broker?error=login_not_started")
    )
    assert answered.get_data(as_text=True) == "logged in"
    assert [c[2] for c in completed] == ["iiflcapital"]


def test_a_state_broker_answer_needs_its_state_even_in_the_browser_that_started(
    stores, environment, completed
):
    """PINNED DEFECT (review). The browser marker alone let any code through for
    a broker that echoes the state: with a login pending for Fyers, a link
    carrying someone else's code and a wrong or missing state completed it."""
    _save_fyers()
    exchanged = []
    app = _app()
    app.broker_auth_functions = {
        "fyers_auth": lambda code: exchanged.append(code) or ("fy-token", None)
    }
    client = _signed_in(app)
    url = client.post("/auth/broker/login", json={"broker": "fyers"}).get_json()["url"]
    state = url.rsplit("state=", 1)[1]

    wrong = client.get("/fyers/callback?auth_code=attacker&state=guessed")
    missing = client.get("/fyers/callback?auth_code=attacker")
    right = client.get(f"/fyers/callback?auth_code=mine&state={state}")

    assert (
        wrong.headers["Location"].split("&broker=")[0].endswith("/broker?error=login_not_started")
    )
    assert (
        missing.headers["Location"].split("&broker=")[0].endswith("/broker?error=login_not_started")
    )
    assert right.get_data(as_text=True) == "logged in"
    # Refused before the code ever reaches the broker.
    assert exchanged == ["mine"]
    assert completed == [("fy-token", USER, "fyers")]


def test_an_iifl_capital_answer_without_its_state_never_completes(
    stores, environment, completed, monkeypatch
):
    """IIFL Capital starts at the callback with no state, so a stateless request
    from the browser that pressed Connect gets in; an answer without the state
    must still not complete the login."""
    monkeypatch.setenv("VALID_BROKERS", "iiflcapital")
    keys_db.save_broker_keys("iiflcapital", {"api_key": "iifl-app", "api_secret": "iifl-sec"}, None)
    app = _app()
    app.broker_auth_functions = {"iiflcapital_auth": lambda code, client: ("iifl-token", None)}
    client = _signed_in(app)
    client.post("/auth/broker/login", json={"broker": "iiflcapital"})

    answer = client.get("/iiflcapital/callback?authCode=attacker&clientId=c")

    assert (
        answer.headers["Location"].split("&broker=")[0].endswith("/broker?error=login_not_started")
    )
    assert completed == []


def test_an_rmoney_login_starts_at_the_callback_with_saved_keys(
    stores, environment, completed, monkeypatch
):
    """RMoney has no OAuth redirect: the callback signs in with the saved key and
    secret, for the browser that pressed Connect and no other."""
    monkeypatch.setenv("VALID_BROKERS", "rmoney")
    keys_db.save_broker_keys("rmoney", {"api_key": "rm-app", "api_secret": "rm-sec"}, None)
    app = _app()
    app.broker_auth_functions = {"rmoney_auth": lambda *args: ("tok", "feed", "AB1", None)}
    client = _signed_in(app)
    client.post("/auth/broker/login", json={"broker": "rmoney"})

    other = _signed_in(app).get("/rmoney/callback")
    start = client.get("/rmoney/callback")

    assert start.get_data(as_text=True) == "logged in"
    assert completed == [("tok", USER, "rmoney")]
    assert (
        other.headers["Location"].split("&broker=")[0].endswith("/broker?error=login_not_started")
    )


def test_a_refused_rmoney_login_is_reported(stores, environment, completed, monkeypatch):
    monkeypatch.setenv("VALID_BROKERS", "rmoney")
    keys_db.save_broker_keys("rmoney", {"api_key": "rm-app", "api_secret": "rm-sec"}, None)
    app = _app()
    app.broker_auth_functions = {
        "rmoney_auth": lambda *args: (None, None, None, "API error: Invalid appKey")
    }
    client = _signed_in(app)
    client.post("/auth/broker/login", json={"broker": "rmoney"})

    client.get("/rmoney/callback")

    assert completed == []


# --------------------------------------------------------------------------
# One login at a time writes its keys: the broker login slot
# --------------------------------------------------------------------------


def test_starting_a_login_leaves_the_keys_in_place(stores, environment):
    """Starting a login only builds the sign-in address. It used to write the
    keys too, which let a second device's start replace them underneath a
    login that was still exchanging its code."""
    environment.write(ENV_ZERODHA)
    _save_fyers()
    broker_keys.use_broker_keys("zerodha")

    response = _signed_in(_app()).post("/auth/broker/login", json={"broker": "fyers"})

    assert response.status_code == 200
    assert os.environ["BROKER_API_KEY"] == "zkey123"


def test_a_login_under_way_keeps_another_brokers_login_out(stores, environment, completed):
    """PINNED DEFECT (review). Two devices logging in to different brokers at
    once: while one callback exchanged its code, the other put its own keys in
    place, and the first stored its token alongside the second broker's keys."""
    environment.write(ENV_ZERODHA)
    _save_fyers()
    app = _app()
    other = _signed_in(app)
    url = other.post("/auth/broker/login", json={"broker": "fyers"}).get_json()["url"]
    state = url.rsplit("state=", 1)[1]
    during = {}

    def zerodha_exchange(code):
        # The other device starts and answers while this exchange is under way,
        # each in a context of its own, as a request on another thread or
        # greenlet is: the test client otherwise runs a request made inside a
        # request on the outer one's Flask g.
        separate = contextvars.Context().run
        during["start"] = separate(
            lambda: other.post("/auth/broker/login", json={"broker": "fyers"})
        ).status_code
        during["answer"] = separate(lambda: other.get(f"/fyers/callback?auth_code=c&state={state}"))
        during["key"] = os.getenv("BROKER_API_KEY")
        return "access", None

    app.broker_auth_functions = {
        "zerodha_auth": zerodha_exchange,
        "fyers_auth": lambda code: ("fy-token", None),
    }
    client = _signed_in(app)
    client.post("/auth/broker/login", json={"broker": "zerodha"})
    client.get(f"/zerodha/callback?request_token=ok&state={_state_of(client)}")

    assert during["start"] == 409
    assert (
        during["answer"]
        .headers["Location"]
        .split("&broker=")[0]
        .endswith("/broker?error=broker_unavailable")
    )
    assert during["key"] == "zkey123"
    assert completed == [("zkey123:access", USER, "zerodha")]
    assert os.environ["BROKER_API_KEY"] == "zkey123"
    # The slot is free again once that login has finished.
    assert other.post("/auth/broker/login", json={"broker": "fyers"}).status_code == 200


def test_a_login_that_fails_gives_the_slot_back(stores, environment):
    environment.write(ENV_ZERODHA)
    app = _app()
    client = _signed_in(app)

    app.broker_auth_functions = {"zerodha_auth": lambda code: (None, "Invalid request token")}
    client.post("/auth/broker/login", json={"broker": "zerodha"})
    client.get("/zerodha/callback?request_token=bad")
    assert broker_keys.login_slot_broker() is None

    def broken(code):
        raise RuntimeError("the broker did not answer")

    app.broker_auth_functions = {"zerodha_auth": broken}
    client.post("/auth/broker/login", json={"broker": "zerodha"})
    try:
        client.get("/zerodha/callback?request_token=ok")
    except RuntimeError:
        pass
    assert broker_keys.login_slot_broker() is None


def test_a_stuck_login_holds_the_slot_for_a_while_only(monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(broker_keys, "time", SimpleNamespace(monotonic=lambda: now[0]))
    stuck = broker_keys.hold_login_slot("zerodha")
    with pytest.raises(broker_keys.BrokerKeysRefused, match="A login to Zerodha is under way"):
        broker_keys.hold_login_slot("fyers")

    now[0] += broker_keys.LOGIN_SLOT_SECONDS + 1
    fyers = broker_keys.hold_login_slot("fyers")
    # The stuck login finishing late frees nothing of the one that took over.
    broker_keys.release_login_slot(stuck)
    assert broker_keys.login_slot_broker() == "fyers"
    broker_keys.release_login_slot(fyers)
    assert broker_keys.login_slot_broker() is None


def test_logins_racing_for_the_slot_let_exactly_one_broker_in():
    """Logins to the same broker share the slot; another broker waits for all of them."""
    import threading

    barrier = threading.Barrier(8)
    held = []
    lock = threading.Lock()

    def take(broker):
        barrier.wait()
        try:
            holder = broker_keys.hold_login_slot(broker)
        except broker_keys.BrokerKeysRefused:
            return
        with lock:
            held.append((broker, holder))

    threads = [threading.Thread(target=take, args=(b,)) for b in ("zerodha", "fyers") * 4]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)

    assert len(held) == 4
    assert len({broker for broker, _ in held}) == 1
    for _, holder in held[:-1]:
        broker_keys.release_login_slot(holder)
    assert broker_keys.login_slot_broker() == held[-1][0]
    broker_keys.release_login_slot(held[-1][1])
    assert broker_keys.login_slot_broker() is None


def test_a_link_to_another_brokers_callback_leaves_a_logged_in_session_alone(stores, environment):
    """PINNED DEFECT (review, older than this change). A logged-in session that
    opened /<other broker>/callback was switched to that broker."""
    app = _app()
    client = _signed_in(
        app, logged_in=True, login_time=datetime.now(IST).isoformat(), broker="zerodha"
    )

    client.get("/fyers/callback?auth_code=x")

    with client.session_transaction() as sess:
        assert sess["broker"] == "zerodha"


@pytest.fixture
def password_paths(monkeypatch):
    """The two other password routes, with the user store and teardown stubbed."""
    revoked = []
    monkeypatch.setattr(auth_db, "revoke_all_sessions", lambda name: revoked.append(name))
    monkeypatch.setattr(auth_db, "clear_user_sessions", lambda name: None)
    monkeypatch.setattr(auth_bp_module.socketio, "emit", lambda *a, **k: None)
    user = SimpleNamespace(
        id=1, username=USER, check_password=lambda pw: True, set_password=lambda pw: None
    )
    monkeypatch.setattr(
        auth_bp_module,
        "User",
        SimpleNamespace(
            query=SimpleNamespace(filter_by=lambda **k: SimpleNamespace(first=lambda: user))
        ),
    )
    monkeypatch.setattr(auth_bp_module, "find_user_by_email", lambda email: user)
    monkeypatch.setattr(auth_bp_module, "db_session", SimpleNamespace(commit=lambda: None))
    # The store's record of approved resets is stubbed with the store: the
    # reset here is one the server approved, and a password change ends none.
    # test_password_reset_grants.py covers the record itself.
    monkeypatch.setattr(
        auth_bp_module, "reset_password_with_grant", lambda user_id, token_hash, password: True
    )
    monkeypatch.setattr(auth_bp_module, "clear_password_reset_grants", lambda user_id: True)
    return revoked


def test_the_form_password_change_ends_every_other_sign_in(stores, environment, password_paths):
    client = _signed_in(_app(), logged_in=True, login_time=datetime.now(IST).isoformat())

    response = client.post(
        "/auth/change",
        json={"old_password": "Old-pass1!", "new_password": "New-pass2!"},
    )

    assert response.status_code == 200, response.get_data(as_text=True)
    assert password_paths == [USER]


def test_a_password_reset_ends_every_sign_in(stores, environment, password_paths):
    client = _app().test_client()
    with client.session_transaction() as sess:
        sess["reset_token"] = auth_bp_module._hash_reset_token("reset-token-1")
        sess["reset_email"] = "trader@example.com"

    response = client.post(
        "/auth/reset-password",
        json={
            "step": "password",
            "email": "trader@example.com",
            "token": "reset-token-1",
            "password": "New-pass2!",
        },
    )

    assert response.status_code == 200, response.get_data(as_text=True)
    assert password_paths == [USER]


def test_a_crypto_login_gets_a_cookie_past_the_rollover(stores, environment, monkeypatch):
    """PINNED DEFECT (review round 2). The cookie lifetime is set before the
    login's session is stored, so it must follow the broker being logged in
    to, not the stored session, or a Delta Exchange login with keys saved in
    OpenAlgo got a cookie that ran out at the next rollover."""
    from utils.session import get_session_expiry_time

    monkeypatch.delenv("DISABLE_SESSION_EXPIRY", raising=False)
    broker_keys.forget_logged_in_broker()

    assert get_session_expiry_time("deltaexchange") == timedelta(days=365)
    assert get_session_expiry_time("zerodha") < timedelta(days=1)


# --------------------------------------------------------------------------
# Audit of PR 2337 (fresh, 65/100): one test per finding, written as the
# policy that must hold. Each was seen to fail on the code the audit read.
# --------------------------------------------------------------------------


def _url_state(url):
    """The state a sign-in address hands the broker, wherever it rides."""
    from urllib.parse import parse_qs, unquote, urlparse

    query = parse_qs(urlparse(url).query)
    if "redirect_params" in query:
        query = parse_qs(unquote(query["redirect_params"][0]))
    return query["state"][0]


def test_a_logout_does_not_open_a_switch_under_live_automation(
    stores, environment, commit, monkeypatch
):
    """AUDIT R02 (admission). A logout clears the stored session and leaves its
    Live automation running, so the switch check, which looked only at a
    stored session, let any other broker in after it."""
    environment.write(ENV_ZERODHA)
    _save_fyers()
    _logged_in("zerodha")
    auth_db.log_login_attempt(USER, status="success", login_type="oauth", broker="zerodha")
    monkeypatch.setattr(broker_switch, "_blockers", lambda username: (1, 0, 0, 0))
    app = _app()
    device = _signed_in(app, logged_in=True, login_time=datetime.now(IST).isoformat())

    device.post("/auth/logout")
    fresh = _signed_in(app)
    other = fresh.post("/auth/broker/login", json={"broker": "fyers"})
    same = fresh.post("/auth/broker/login", json={"broker": "zerodha"})

    assert broker_keys.live_broker() is None
    assert other.status_code == 409
    assert other.get_json()["message"].startswith("Zerodha still has 1 running Live strategy")
    assert same.status_code == 200
    assert broker_switch.previous_broker(USER) == "zerodha"


def test_a_sign_out_cancels_every_started_broker_login(xts, commit):
    """AUDIT R03. A started login outlived a logout or password reset, and the
    XTS post-back, which arrives without the cookie, signed a fresh browser in
    with it."""
    state = _started_xts_state(xts)
    assert auth_db.revoke_all_sessions(USER)
    stranger = xts.test_client()

    answer = _xts_post(stranger, state=state)

    assert (
        answer.headers["Location"].split("&broker=")[0].endswith("/broker?error=login_not_started")
    )
    with stranger.session_transaction() as sess:
        assert "user" not in sess and "logged_in" not in sess
    assert auth_db.Auth.query.filter_by(name=USER).first() is None


def test_a_sign_out_during_the_exchange_stops_the_login(xts, commit):
    """AUDIT R03. The sign-out lands while the broker exchange is under way."""
    state = _started_xts_state(xts)

    def exchange(token):
        auth_db.revoke_all_sessions(USER)
        return "ce-token", "feed", "uid", None

    xts.broker_auth_functions = {"compositedge_auth": exchange}
    stranger = xts.test_client()
    answer = _xts_post(stranger, state=state)

    assert "/broker?error=" in answer.headers["Location"]
    with stranger.session_transaction() as sess:
        assert "logged_in" not in sess
    assert auth_db.Auth.query.filter_by(name=USER).first() is None


def test_a_sign_out_after_the_answer_was_matched_stops_the_commit(stores, environment, commit):
    """AUDIT R03. The last window: the answer is matched, then a sign-out lands
    before the token is stored. The commit compares when the login started."""
    from flask import g

    from utils.auth_utils import handle_auth_success

    _save_fyers()
    with _app().test_request_context("/fyers/callback"):
        from flask import session

        session["user"] = USER
        g.broker_login_started_at = datetime.now(UTC) - timedelta(seconds=5)
        auth_db.revoke_all_sessions(USER)
        answer = handle_auth_success("fy-token", USER, "fyers")
        logged_in = session.get("logged_in")

    assert answer.headers["Location"] == "/broker?error=signed_out&broker=fyers"
    assert logged_in is None
    assert auth_db.Auth.query.filter_by(name=USER).first() is None


@pytest.mark.parametrize(
    "broker,keys,answer",
    [
        ("zerodha", {"api_key": "zkey"}, "request_token"),
        ("upstox", {"api_key": "ukey", "api_secret": "usecret"}, "code"),
        ("paytm", {"api_key": "pkey", "api_secret": "psecret"}, "requestToken"),
    ],
)
def test_the_answer_must_bring_back_its_own_state(
    stores, environment, completed, monkeypatch, broker, keys, answer
):
    """AUDIT R04. Zerodha, Upstox and Paytm were matched by the browser's
    marker alone, which shows a login was started, not that this code belongs
    to it. Each now gets a state and must bring it back."""
    monkeypatch.setenv("VALID_BROKERS", f"{broker},fyers")
    keys_db.save_broker_keys(broker, keys, None)
    _save_fyers()
    app = _app()
    app.broker_auth_functions = {
        f"{broker}_auth": lambda *a: (
            ("access", "feed", None) if broker == "paytm" else ("access", None)
        )
    }
    client = _signed_in(app)
    url = client.post("/auth/broker/login", json={"broker": broker}).get_json()["url"]
    state = _url_state(url)
    other = _url_state(
        client.post("/auth/broker/login", json={"broker": "fyers"}).get_json()["url"]
    )
    client.post("/auth/broker/login", json={"broker": broker})
    state = _state_of(client)

    missing = client.get(f"/{broker}/callback?{answer}=c")
    wrong = client.get(f"/{broker}/callback?{answer}=c&state=wrong")
    foreign = client.get(f"/{broker}/callback?{answer}=c&state={other}")
    right = client.get(f"/{broker}/callback?{answer}=c&state={state}")
    replay = client.get(f"/{broker}/callback?{answer}=c&state={state}")

    for refused in (missing, wrong, foreign, replay):
        assert (
            refused.headers["Location"]
            .split("&broker=")[0]
            .endswith("/broker?error=login_not_started")
        )
    assert right.get_data(as_text=True) == "logged in"
    assert [c[2] for c in completed] == [broker]


def test_the_zerodha_address_round_trips_the_state():
    """AUDIT R04. Kite returns redirect_params on the return address as sent."""
    keys = broker_keys.BrokerKeys(
        broker="zerodha",
        api_key="zkey",
        api_secret="",
        api_key_market="",
        api_secret_market="",
        redirect_url="",
        source="saved",
    )
    url = broker_login.login_url(keys, "st-1")

    assert url == (
        "https://kite.zerodha.com/connect/login?v=3&api_key=zkey&redirect_params=state%3Dst-1"
    )


@pytest.fixture
def dhan(stores, environment, monkeypatch):
    """Dhan with a configured client id; the consent exchange and checks stubbed."""
    import broker.dhan.api.auth_api as dhan_auth
    import broker.dhan.api.funds as dhan_funds

    keys_db.save_broker_keys("dhan", {"api_key": "1100:::dhan-app", "api_secret": "ds"}, None)
    exchanged = []

    def consume(token_id):
        exchanged.append(token_id)
        return "dhan-access", {"dhan_client_id": consume.client}

    consume.client = "1100"
    monkeypatch.setattr(dhan_auth, "consume_consent", consume)
    monkeypatch.setattr(dhan_funds, "test_auth_token", lambda token: (True, None))
    monkeypatch.setattr(dhan_funds, "get_client_id", lambda token: consume.client)
    app = _app()
    app.broker_auth_functions = {"dhan_auth": dhan_auth.authenticate_broker}
    client = _signed_in(app)
    client.post("/auth/broker/login", json={"broker": "dhan"})
    return SimpleNamespace(client=client, exchanged=exchanged, consume=consume)


def _consented(client):
    with client.session_transaction() as sess:
        sess["consent_app_id"] = "consent-1"


def test_a_dhan_redirect_never_carries_a_ready_token(dhan, completed):
    """AUDIT R05. A tokenId over 100 characters was taken as a ready access
    token, so a redirect could hand OpenAlgo any account's token."""
    _consented(dhan.client)

    answer = dhan.client.get("/dhan/callback?tokenId=" + "x" * 300)

    assert "/broker?error=login_not_started" in answer.headers["Location"]
    assert dhan.exchanged == [] and completed == []


def test_a_dhan_redirect_needs_the_consent_this_browser_asked_for(dhan, completed):
    answer = dhan.client.get("/dhan/callback?tokenId=t-1")

    assert "/broker?error=login_not_started" in answer.headers["Location"]
    assert dhan.exchanged == [] and completed == []


def test_a_dhan_login_for_another_account_is_refused(dhan, completed):
    """AUDIT R05. The token worked, so the funds check passed; it belonged to
    another account than the configured client id."""
    _consented(dhan.client)
    dhan.consume.client = "9999"

    answer = dhan.client.get("/dhan/callback?tokenId=t-1")

    assert answer.headers["Location"] == "/broker?error=account_mismatch&broker=dhan"
    assert completed == []


def test_a_dhan_login_for_the_configured_account_completes(dhan, completed):
    _consented(dhan.client)

    answer = dhan.client.get("/dhan/callback?tokenId=t-1")

    assert answer.get_data(as_text=True) == "logged in"
    assert completed == [("dhan-access", USER, "dhan")]


def test_a_pasted_dhan_token_for_another_account_is_refused(dhan, completed):
    dhan.consume.client = "9999"

    answer = dhan.client.post("/dhan/callback", data={"access_token": "y" * 200}, headers=JSON)

    assert answer.status_code == 409
    assert answer.get_json()["code"] == "account_mismatch"
    assert completed == []


def test_logging_out_before_a_broker_login_ends_copies_of_that_sign_in(stores, environment, commit):
    """AUDIT R06. Only a logout with a broker session recorded anything, so a
    copy of a pre-broker cookie kept managing broker keys after the logout.
    The devices on the broker session are left alone."""
    _logged_in("zerodha")
    app = _app()
    trading = _signed_in(app, logged_in=True, login_time=datetime.now(IST).isoformat())
    browser = _signed_in(app)
    copy = app.test_client()
    copy.set_cookie("session", browser.get_cookie("session").value)

    browser.post("/auth/logout")

    assert _probe(copy) == 401
    assert _probe(trading) == 200
    assert broker_keys.live_broker() == "zerodha"


def test_a_resume_holds_the_slot_alone_until_it_commits(stores, environment, commit, monkeypatch):
    """AUDIT R07. The resume checked the slot, then wrote its keys and
    validated the token with nothing held, so a login could take the slot in
    between and the resume overwrote that login's keys."""
    import broker.zerodha.api.funds as funds

    environment.write(ENV_ZERODHA)
    _save_fyers()
    _logged_in("zerodha")
    broker_keys.use_broker_keys("zerodha")
    during = {}

    def validate(token):
        for broker in ("fyers", "zerodha"):
            try:
                broker_keys.release_login_slot(broker_keys.hold_login_slot(broker))
                during[broker] = "taken"
            except broker_keys.BrokerKeysRefused:
                during[broker] = "refused"
        return {"availablecash": "1"}

    monkeypatch.setattr(funds, "get_margin_data", validate)
    with _app().test_request_context("/auth/login", method="POST"):
        from flask import session

        session["user"] = USER
        resumed = auth_bp_module._try_resume_broker_session(USER)

    assert during == {"fyers": "refused", "zerodha": "refused"}
    assert resumed[1] == 200
    assert broker_keys.login_slot_broker() is None


def test_a_resume_of_a_session_that_ended_meanwhile_stores_nothing(
    stores, environment, commit, monkeypatch
):
    """AUDIT R07. A logout landed while the resume validated the token."""
    import broker.zerodha.api.funds as funds

    environment.write(ENV_ZERODHA)
    _logged_in("zerodha")

    def validate(token):
        auth_db.upsert_auth(USER, "", "", revoke=True)
        return {"availablecash": "1"}

    monkeypatch.setattr(funds, "get_margin_data", validate)
    with _app().test_request_context("/auth/login", method="POST"):
        from flask import session

        session["user"] = USER
        resumed = auth_bp_module._try_resume_broker_session(USER)
        logged_in = session.get("logged_in")

    assert resumed is None and logged_in is None
    assert auth_db.Auth.query.filter_by(name=USER).one().is_revoked is True


def test_a_login_that_lost_its_slot_only_discards_its_result(
    stores, environment, commit, monkeypatch
):
    """AUDIT R08. A login whose slot ran out and was taken over still stored
    its token and its broker's keys once its exchange returned."""
    environment.write(ENV_ZERODHA)
    _save_fyers()
    clock = [1000.0]
    monkeypatch.setattr(broker_keys, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    app = _app()
    late = _signed_in(app)
    late.post("/auth/broker/login", json={"broker": "zerodha"})
    late_state = _state_of(late)
    seen = {}

    def slow_exchange(code):
        # The lease runs out; a Fyers login takes the slot and commits.
        clock[0] += broker_keys.LOGIN_SLOT_SECONDS + 1
        holder = broker_keys.hold_login_slot("fyers")
        auth_db.upsert_auth(USER, "fy-token", "fyers")
        seen["published"] = broker_keys.publish_broker_keys(broker_keys.resolve("fyers"))
        broker_keys.release_login_slot(holder)
        return "late-access", None

    app.broker_auth_functions = {"zerodha_auth": slow_exchange}
    answer = late.get(f"/zerodha/callback?request_token=c&state={late_state}")

    assert seen["published"] is True
    assert answer.headers["Location"] == "/broker?error=login_failed&broker=zerodha"
    assert auth_db.Auth.query.filter_by(name=USER).one().broker == "fyers"
    assert broker_keys._process_value("BROKER_API_KEY") == "FYAPP-100"


def test_keys_changed_during_a_login_are_never_stored_with_its_token(stores, environment, commit):
    """AUDIT R09. The keys were saved again while the login exchanged its code
    with the old ones; the token went in with keys it does not belong to."""
    _save_fyers()
    app = _app()

    def exchange(code):
        keys_db.save_broker_keys("fyers", {"api_key": "FYAPP-200"}, None)
        return "fy-token", None

    app.broker_auth_functions = {"fyers_auth": exchange}
    client = _signed_in(app)
    url = client.post("/auth/broker/login", json={"broker": "fyers"}).get_json()["url"]

    answer = client.get(f"/fyers/callback?auth_code=c&state={_url_state(url)}")

    assert answer.headers["Location"] == "/broker?error=login_failed&broker=fyers"
    assert auth_db.Auth.query.filter_by(name=USER).first() is None
    assert broker_keys._process_value("BROKER_API_KEY") is None


def test_a_logged_in_browser_can_start_the_switch_it_confirmed(stores, environment, completed):
    """AUDIT R10. A browser on Zerodha asking for Fyers was sent to the
    dashboard and nothing was started, so the confirmed switch never ran."""
    environment.write(ENV_ZERODHA)
    _save_fyers()
    _logged_in("zerodha")
    app = _app()
    app.broker_auth_functions = {"fyers_auth": lambda code: ("fy-token", None)}
    client = _signed_in(
        app, logged_in=True, login_time=datetime.now(IST).isoformat(), broker="zerodha"
    )

    same = client.post("/auth/broker/login", json={"broker": "zerodha"}).get_json()["url"]
    url = client.post("/auth/broker/login", json={"broker": "fyers"}).get_json()["url"]
    answer = client.get(f"/fyers/callback?auth_code=c&state={_url_state(url)}")

    assert same == "/dashboard"
    assert url.startswith("https://api-t1.fyers.in/")
    assert answer.get_data(as_text=True) == "logged in"
    assert completed == [("fy-token", USER, "fyers")]


def test_the_setup_guide_matches_where_each_login_goes(stores, environment, monkeypatch, offline):
    """AUDIT R12. Shoonya and Zebu were described as a form in OpenAlgo while
    their login redirects to the broker's site. Every listed broker's login is
    started here and followed to where it goes."""
    from utils.broker_setup_guide import GUIDES

    def no_network(*args, **kwargs):
        raise RuntimeError("no network in this test")

    monkeypatch.setattr(httpx.Client, "send", no_network)
    checked = {}
    for broker, guide in GUIDES.items():
        if guide["sign_in"] not in ("redirect", "form"):
            continue
        monkeypatch.setenv("VALID_BROKERS", broker)
        keys_db.save_broker_keys(
            broker,
            {
                "api_key": "user1:::app1",
                "api_secret": "s",
                "api_key_market": "m",
                "api_secret_market": "ms",
            },
            None,
        )
        app = _app()
        app.broker_auth_functions = {f"{broker}_auth": no_network}
        client = _signed_in(app)
        url = client.post("/auth/broker/login", json={"broker": broker}).get_json()["url"]
        if url.startswith("/"):
            try:
                url = client.get(url).headers.get("Location") or ""
            except Exception:
                continue
        if url.startswith("http"):
            checked[broker] = "redirect"
        elif url.startswith(f"/broker/{broker}"):
            checked[broker] = "form"

    wrong = {b: kind for b, kind in checked.items() if GUIDES[b]["sign_in"] != kind}
    assert wrong == {}
    assert {"shoonya", "zebu", "angel", "fyers", "zerodha"} <= set(checked)


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="start.sh runs in the Linux container; Windows only simulates POSIX mode bits",
)
def test_startup_keeps_the_security_keys_file_private(tmp_path):
    """AUDIT R13. start.sh created the keys file 0600, then opened every file
    under db with chmod -R 755. Runs start.sh's own permission block."""
    import stat

    script = (ROOT / "start.sh").read_text(encoding="utf-8")
    start = script.index('if [ -w "." ]; then\n    # Set more permissive permissions')
    block = script[start : script.index("\nfi\n", start) + 4]
    for name in ("db", "log", "strategies", "keys"):
        (tmp_path / name).mkdir()
    keys_file = tmp_path / "db" / ".openalgo-keys"
    keys_file.write_text("APP_KEY=x\n")
    keys_file.chmod(0o600)

    subprocess.run(
        ["bash", "-c", block],
        cwd=tmp_path,
        env={**os.environ, "KEYS_FILE": str(keys_file)},
        check=True,
        capture_output=True,
    )

    assert stat.S_IMODE(keys_file.stat().st_mode) == 0o600
    assert stat.S_IMODE((tmp_path / "db").stat().st_mode) == 0o755


def test_no_compose_file_creates_a_folder_named_env():
    """AUDIT R14. The long form alone does not stop Docker creating a folder
    when .env is missing; bind.create_host_path does."""
    import yaml

    compose = yaml.safe_load((ROOT / "docker-compose.yaml").read_text(encoding="utf-8"))
    binds = [
        v
        for service in compose["services"].values()
        for v in service.get("volumes", [])
        if isinstance(v, dict) and v.get("target") == "/app/.env"
    ]
    assert binds and all(v["bind"]["create_host_path"] is False for v in binds)
    for installer in ("install/install-docker.sh", "install/install-docker-multi-custom-ssl.sh"):
        text = (ROOT / installer).read_text(encoding="utf-8")
        assert "./.env:/app/.env" not in text, installer
        assert "target: /app/.env\n        bind:\n          create_host_path: false" in text


def test_a_login_form_needs_a_started_login_and_uses_it_up(stores, environment, completed):
    """AUDIT C01. OpenAlgo's own login form completed without a login started
    from Select Broker, and a started one stayed open after the form used it."""
    keys_db.save_broker_keys("angel", {"api_key": "angel-app"}, None)
    app = _app()
    sent = []
    app.broker_auth_functions = {
        "angel_auth": lambda *a: sent.append(a) or ("angel-token", "feed", None)
    }
    form = {"clientid": "A1", "pin": "1234", "totp": "123456"}
    unstarted = _signed_in(app)
    started = _signed_in(app)
    started.post("/auth/broker/login", json={"broker": "angel"})

    refused = unstarted.post("/angel/callback", data=form, headers=JSON)
    accepted = started.post("/angel/callback", data=form, headers=JSON)
    again = started.post("/angel/callback", data=form, headers=JSON)

    assert refused.get_json()["code"] == "login_not_started"
    assert accepted.get_data(as_text=True) == "logged in"
    assert again.get_json()["code"] == "login_not_started"
    # The PIN and TOTP reach the broker only for the started login.
    assert sent == [("A1", "1234", "123456")]
    assert completed == [("angel-token", USER, "angel")]
    assert keys_db.BrokerLoginState.query.count() == 0


@pytest.mark.parametrize(("typed", "sent_totp"), [("042917", "042917"), ("", "")])
def test_sahi_logs_in_from_its_card_with_an_optional_code(
    stores, environment, completed, monkeypatch, typed, sent_totp
):
    """Sahi's login card asks for the TOTP code of a TOTP key and passes a
    blank one for a Regular key; the API key and secret come from the keys."""
    monkeypatch.setenv("VALID_BROKERS", "zerodha,sahi")
    keys_db.save_broker_keys("sahi", {"api_key": "pk_1", "api_secret": "sahi_sk_1"}, None)
    app = _app()
    sent = []
    app.broker_auth_functions = {
        "sahi_auth": lambda code, totp=None: sent.append((code, totp)) or ("sahi-token", None)
    }
    client = _signed_in(app)
    client.post("/auth/broker/login", json={"broker": "sahi"})

    card = client.get("/sahi/callback")
    accepted = client.post("/sahi/callback", data={"totp": typed}, headers=JSON)

    assert card.headers["Location"].endswith("/broker/sahi/totp")
    assert accepted.get_data(as_text=True) == "logged in"
    assert sent == [("sahi", sent_totp)]
    assert completed == [("sahi-token", USER, "sahi")]


def test_the_migration_adds_the_pre_broker_column_to_an_existing_table(tmp_path):
    """An install that created session_revocations before the column existed."""
    import sqlite3

    db_file = tmp_path / "openalgo.db"
    con = sqlite3.connect(db_file)
    con.execute(
        "CREATE TABLE session_revocations (username VARCHAR(255) PRIMARY KEY, revoked_at DATETIME NOT NULL)"
    )
    con.execute("INSERT INTO session_revocations VALUES ('trader', '2026-10-30 10:00:00')")
    con.commit()
    con.close()

    status = _migrate(db_file, "--status")
    first = _migrate(db_file)
    second = _migrate(db_file)

    assert "session_revocations.pre_broker_revoked_at" in status.stdout
    assert "[OK] Added session_revocations.pre_broker_revoked_at" in first.stdout
    assert "[SKIP] All columns already exist" in second.stdout
    con = sqlite3.connect(db_file)
    rows = con.execute(
        "SELECT username, revoked_at, pre_broker_revoked_at FROM session_revocations"
    ).fetchall()
    con.close()
    assert rows == [("trader", "2026-10-30 10:00:00", None)]


def test_the_broker_logged_in_at_a_moment_is_read_from_the_login_records(stores):
    """Login attempts are stored in IST, order times in UTC: an order at 04:00
    UTC (09:30 IST) went to the broker logged in at 09:15 IST, not to one logged
    in at 10:00 IST, and before any broker login there is none."""
    for hour, minute, broker in ((9, 15, "zerodha"), (10, 0, "fyers")):
        auth_db.db_session.add(
            auth_db.LoginAttempt(
                username=USER,
                status="success",
                login_type="oauth",
                broker=broker,
                timestamp=datetime(2026, 10, 30, hour, minute),
            )
        )
    auth_db.db_session.add(
        auth_db.LoginAttempt(
            username=USER,
            status="success",
            login_type="password",
            broker=None,
            timestamp=datetime(2026, 10, 30, 9, 20),
        )
    )
    auth_db.db_session.commit()

    assert auth_db.broker_logged_in_at(USER, datetime(2026, 10, 30, 4, 0)) == "zerodha"
    assert auth_db.broker_logged_in_at(USER, datetime(2026, 10, 30, 4, 45)) == "fyers"
    assert auth_db.broker_logged_in_at(USER, datetime(2026, 10, 30, 3, 0)) is None
    assert auth_db.broker_logged_in_at("someone-else", datetime(2026, 10, 30, 4, 0)) is None


# --------------------------------------------------------------------------
# Re-review of PR 2337 (82/100): the cut between a login's final checks and
# its write. Each case lands a competing writer exactly there, as the
# re-review's probes did, and states what must hold.
# --------------------------------------------------------------------------


def _fyers_login(app):
    client = _signed_in(app)
    url = client.post("/auth/broker/login", json={"broker": "fyers"}).get_json()["url"]
    return client, f"/fyers/callback?auth_code=good&state={_url_state(url)}"


def _at_the_write(monkeypatch, action):
    """Run `action` as the token write begins: after every check made before it."""
    from utils import auth_utils

    original = auth_utils.upsert_auth

    def landing(*args, **kwargs):
        action(*args, **kwargs)
        return original(*args, **kwargs)

    monkeypatch.setattr(auth_utils, "upsert_auth", landing)


def test_a_sign_out_landing_at_the_write_stores_nothing(stores, environment, commit, monkeypatch):
    """AUDIT N01. A logout or password reset after the final check lost to the
    login's write: the broker token was stored unrevoked."""
    _save_fyers()
    app = _app()
    app.broker_auth_functions = {"fyers_auth": lambda code: ("new-fyers-token", None)}
    _at_the_write(monkeypatch, lambda *a, **k: auth_db.revoke_all_sessions(USER))
    client, address = _fyers_login(app)

    answer = client.get(address)

    assert answer.headers["Location"] == "/broker?error=signed_out&broker=fyers"
    assert auth_db.Auth.query.filter_by(name=USER).first() is None
    assert broker_keys._process_value("BROKER_API_KEY") is None


def test_a_sign_out_landing_at_the_write_gives_a_cookieless_browser_nothing(
    xts, commit, monkeypatch
):
    """AUDIT N01. The XTS post-back arrives without a cookie: a sign-out after
    its final check used to be overridden by a fresh, working sign-in."""
    state = _started_xts_state(xts)
    _at_the_write(monkeypatch, lambda *a, **k: auth_db.revoke_all_sessions(USER))
    stranger = xts.test_client()

    answer = _xts_post(stranger, state=state)

    assert "/broker?error=signed_out" in answer.headers["Location"]
    with stranger.session_transaction() as sess:
        assert "user" not in sess and "logged_in" not in sess
    assert _probe(stranger) == 401
    assert auth_db.Auth.query.filter_by(name=USER).first() is None


def test_a_sign_out_after_the_commit_ends_the_cookieless_session_it_opened(xts, commit):
    """The session the XTS post-back opens dates from the commit, so a logout
    anywhere afterwards ends it like any other sign-in."""
    state = _started_xts_state(xts)
    stranger = xts.test_client()
    _xts_post(stranger, state=state)
    assert _probe(stranger) == 200

    auth_db.revoke_all_sessions(USER)

    assert _probe(stranger) == 401


def test_a_key_change_landing_at_the_write_stores_nothing(stores, environment, commit, monkeypatch):
    """AUDIT N01. A key save that passed its own checks landed after the login's
    digest check, and the token went in with keys it does not belong to."""
    _save_fyers()
    app = _app()
    app.broker_auth_functions = {"fyers_auth": lambda code: ("token-for-old-keys", None)}
    _at_the_write(
        monkeypatch,
        lambda *a, **k: keys_db.save_broker_keys("fyers", {"api_key": "FYAPP-200"}, None),
    )
    client, address = _fyers_login(app)

    answer = client.get(address)

    assert answer.headers["Location"] == "/broker?error=login_failed&broker=fyers"
    assert auth_db.Auth.query.filter_by(name=USER).first() is None
    assert broker_keys._process_value("BROKER_API_KEY") is None


def test_a_login_whose_slot_was_taken_at_the_write_never_overwrites_the_new_one(
    stores, environment, commit, monkeypatch
):
    """AUDIT N01. Fyers passed its checks, its lease ran out, a Zerodha login
    took the slot and committed, and Fyers then overwrote it."""
    environment.write(ENV_ZERODHA)
    _save_fyers()
    clock = [1000.0]
    monkeypatch.setattr(broker_keys, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    app = _app()
    app.broker_auth_functions = {
        "fyers_auth": lambda code: ("late-fyers-token", None),
        "zerodha_auth": lambda code: ("new-zerodha-token", None),
    }
    other = _signed_in(app)
    zerodha_url = other.post("/auth/broker/login", json={"broker": "zerodha"}).get_json()["url"]
    other_address = f"/zerodha/callback?request_token=good&state={_url_state(zerodha_url)}"
    seen = {}

    def takeover(name, token, broker, **kwargs):
        if broker == "fyers":
            clock[0] += broker_keys.LOGIN_SLOT_SECONDS + 1
            seen["other"] = contextvars.Context().run(lambda: other.get(other_address))

    _at_the_write(monkeypatch, takeover)
    client, address = _fyers_login(app)

    answer = client.get(address)

    assert seen["other"].headers["Location"].endswith("/dashboard")
    assert answer.headers["Location"] == "/broker?error=login_failed&broker=fyers"
    assert auth_db.Auth.query.filter_by(name=USER).one().broker == "zerodha"
    assert auth_db.get_auth_token(USER) == "zkey123:new-zerodha-token"
    assert broker_keys._process_value("BROKER_API_KEY") == "zkey123"


def _fyers_transport(monkeypatch):
    import broker.fyers.api.funds as funds

    sent = []
    monkeypatch.setattr(funds, "_cache", {})
    monkeypatch.setattr(funds, "_rate_limit", {})

    def get(url, **kwargs):
        sent.append(kwargs["headers"]["Authorization"])
        return SimpleNamespace(raise_for_status=lambda: None, json=lambda: {"code": 401})

    monkeypatch.setattr(funds, "get_httpx_client", lambda: SimpleNamespace(get=get))
    return funds, sent


def test_a_request_never_pairs_the_new_token_with_the_old_keys(
    stores, environment, commit, monkeypatch
):
    """AUDIT N02. The new token was stored before the new keys were published,
    so a request in between sent Zerodha's key with Fyers' token."""
    funds, sent = _fyers_transport(monkeypatch)
    environment.write(ENV_ZERODHA)
    _save_fyers()
    _logged_in("zerodha")
    broker_keys.use_broker_keys("zerodha")
    from utils import auth_utils

    original = auth_utils.upsert_auth

    def store_then_other_request(*args, **kwargs):
        result = original(*args, **kwargs)
        token = auth_db.get_auth_token(USER)
        contextvars.Context().run(funds.get_margin_data, token)
        return result

    monkeypatch.setattr(auth_utils, "upsert_auth", store_then_other_request)
    app = _app()
    app.broker_auth_functions = {"fyers_auth": lambda code: ("new-fyers-token", None)}
    client, address = _fyers_login(app)

    client.get(address)

    assert sent == ["FYAPP-100:new-fyers-token"]


def test_a_request_holding_the_old_token_keeps_the_old_keys(stores, environment, monkeypatch):
    """AUDIT N02, the other side of the cut: a request that read the old
    broker's token keeps that broker's keys though new keys are published
    before its broker call."""
    funds, sent = _fyers_transport(monkeypatch)
    environment.write(ENV_ZERODHA)
    _save_fyers()
    _logged_in("fyers")
    broker_keys.use_broker_keys("fyers")

    def old_request():
        token = auth_db.get_auth_token(USER)
        # A switch publishes meanwhile, from a request of its own.
        contextvars.Context().run(broker_keys.use_broker_keys, "zerodha")
        funds.get_margin_data(token)

    contextvars.Context().run(old_request)

    assert sent == ["FYAPP-100:tok"]
    assert broker_keys._process_value("BROKER_API_KEY") == "zkey123"


@pytest.mark.parametrize("origin", ["redirect", "manual"])
def test_a_dhan_login_whose_account_dhan_did_not_confirm_is_refused(dhan, completed, origin):
    """AUDIT N04. With a client id configured, an account Dhan did not report
    was taken as a match."""
    dhan.consume.client = None
    if origin == "redirect":
        _consented(dhan.client)
        answer = dhan.client.get("/dhan/callback?tokenId=consent-token")
        assert answer.headers["Location"] == "/broker?error=account_unverified&broker=dhan"
    else:
        answer = dhan.client.post("/dhan/callback", data={"access_token": "x" * 200}, headers=JSON)
        assert answer.get_json()["code"] == "account_unverified"
    assert completed == []


def test_the_session_identity_comes_from_one_read_of_the_stored_row(stores, commit):
    """AUDIT N03. The token, its broker and its account are read together."""
    auth_db.upsert_api_key(USER, "platform-key")
    auth_db.upsert_auth(USER, "token-for-B", "dhan", user_id=" B ")

    assert auth_db.get_session_identity("platform-key") == ("token-for-B", "dhan", "B")
    auth_db.upsert_auth(USER, "", "", revoke=True)
    assert auth_db.get_session_identity("platform-key") == (None, None, None)
    assert auth_db.get_session_identity("not-a-key") == (None, None, None)


@pytest.mark.parametrize("account_mode", ["missing", "changed_between_reads"])
def test_a_run_bound_to_an_account_never_sends_another_accounts_token(
    stores, environment, commit, monkeypatch, account_mode
):
    """AUDIT N03, with real stored sessions: a run bound to Dhan account A, and
    a session holding account B's token, either naming no account or with a
    login to A landing between a token read and an account read."""
    import restx_api  # noqa: F401  (before the service modules, as the strategy tests do)
    import services.place_order_service as place
    from services.strategy_module import order_dispatch as dispatch

    auth_db.upsert_api_key(USER, "platform-key")
    auth_db.upsert_auth(
        USER, "token-for-B", "dhan", user_id=None if account_mode == "missing" else "B"
    )
    if account_mode == "changed_between_reads":
        original = dispatch.session_account

        def login_a_between_reads(username):
            auth_db.upsert_auth(USER, "token-for-A", "dhan", user_id="A")
            return original(username)

        monkeypatch.setattr(dispatch, "session_account", login_a_between_reads)
    sent = []
    monkeypatch.setattr(
        place,
        "place_order_with_auth",
        lambda order, token, broker, original, force_live=False: (
            sent.append(token) or (True, {"orderid": "X"}, 200)
        ),
    )

    result = dispatch.dispatch_order(
        mode="live",
        api_key="platform-key",
        binding=dispatch.BrokerBinding("dhan", account="A", user_id=USER),
        order={
            "symbol": "S",
            "exchange": "NSE",
            "action": "BUY",
            "quantity": "1",
            "product": "MIS",
            "pricetype": "MARKET",
        },
    )

    assert result.ok is False
    assert sent == []


def test_a_resume_after_this_browsers_sign_in_was_ended_stores_nothing(
    stores, environment, commit, monkeypatch
):
    """A sign-out between this browser's password sign-in and its resume: the
    resume starts after it, so only the browser's own sign-in time shows that
    it was ended, and the commit must not stamp it signed in again."""
    import broker.zerodha.api.funds as funds

    environment.write(ENV_ZERODHA)
    _logged_in("zerodha")
    monkeypatch.setattr(funds, "get_margin_data", lambda token: {"availablecash": "1"})
    signed_in_at = datetime.now(UTC) - timedelta(seconds=30)
    auth_db.revoke_all_sessions(USER)

    with _app().test_request_context("/auth/login", method="POST"):
        from flask import session

        session["user"] = USER
        session["auth_at"] = signed_in_at.isoformat()
        resumed = auth_bp_module._try_resume_broker_session(USER)
        logged_in = session.get("logged_in")

    assert resumed is None and logged_in is None


# --------------------------------------------------------------------------
# Re-review of PR 2337 (89/100), A01: a token read and the keys it pins must
# belong to one configuration, whatever lands between the two.
# --------------------------------------------------------------------------


def _reconfigure_at_the_pin(monkeypatch, app, change):
    """Run a key rotation and re-login, or a forget and a switch, from another
    browser, exactly between a token read and the pin of its keys."""
    original = auth_db._pin_keys
    once = []

    def other_browser():
        client = _signed_in(app)
        if change == "rotate_same_broker":
            saved = client.put(
                "/api/broker/credentials/fyers?sign_out=true", json={"api_key": "FYAPP-200"}
            )
            chosen = "fyers"
        else:
            saved = client.delete("/api/broker/credentials/fyers?sign_out=true")
            chosen = "zerodha"
        assert saved.status_code == 200
        url = client.post("/auth/broker/login", json={"broker": chosen}).get_json()["url"]
        callback = (
            f"/fyers/callback?auth_code=good&state={_url_state(url)}"
            if chosen == "fyers"
            else f"/zerodha/callback?request_token=good&state={_url_state(url)}"
        )
        assert client.get(callback).headers["Location"].endswith("/dashboard")

    def landing(broker):
        if not once:
            once.append(True)
            contextvars.Context().run(other_browser)
        return original(broker)

    monkeypatch.setattr(auth_db, "_pin_keys", landing)


@pytest.mark.parametrize("change", ["rotate_same_broker", "forget_then_switch"])
@pytest.mark.parametrize("path", ["cached", "fresh", "api_key"])
def test_a_token_read_never_pins_a_later_configuration(
    stores, environment, commit, monkeypatch, change, path
):
    """AUDIT A01. The token was read, then the keys rotated (or the broker was
    forgotten and another logged in), and the old token was paired with the
    new keys: FYAPP-200:tok, or zkey123:tok. Acceptable: the old token with its
    own keys, the new session with its keys, or no token at all."""
    funds, sent = _fyers_transport(monkeypatch)
    environment.write(ENV_ZERODHA)
    _save_fyers()
    _logged_in("fyers")
    broker_keys.use_broker_keys("fyers")
    auth_db.upsert_api_key(USER, "platform-key")
    auth_db.get_auth_token(USER)  # the cached path finds the token in the cache
    app = _app()
    app.broker_auth_functions = {
        "fyers_auth": lambda code: ("new-fyers-token", None),
        "zerodha_auth": lambda code: ("new-zerodha-token", None),
    }
    _reconfigure_at_the_pin(monkeypatch, app, change)

    if path == "api_key":
        # An API caller goes by the broker it is handed with the token.
        with app.test_request_context("/api/v1/funds", method="POST"):
            token, broker = auth_db.get_auth_token_broker("platform-key")
            pinned = os.getenv("BROKER_API_KEY")
            if broker == "fyers":
                funds.get_margin_data(token)
        expected_key = {"fyers": ("FYAPP-100", "FYAPP-200"), "zerodha": ("zkey123",)}
        assert broker is None or pinned in expected_key[broker], (broker, pinned)
    else:
        # A page or UI action of a browser logged in to Fyers dispatches
        # through Fyers, whatever the token read finds.
        with app.test_request_context("/api/v1/funds", method="POST"):
            from flask import session

            session.update(user=USER, logged_in=True, broker="fyers")
            token = auth_db.get_auth_token(USER, bypass_cache=path == "fresh")
            if token:
                funds.get_margin_data(token)

    coherent = {"FYAPP-100:tok", "FYAPP-200:new-fyers-token"}
    assert set(sent) <= coherent, sent
    assert token != "tok" or sent == ["FYAPP-100:tok"]


def test_a_token_whose_keys_are_gone_is_not_returned(stores, environment, monkeypatch):
    """AUDIT A01. The token's broker has no keys any more (forgotten), so no
    matching keys can be pinned: the token is refused rather than sent with the
    process's keys."""
    funds, sent = _fyers_transport(monkeypatch)
    environment.write(ENV_ZERODHA)
    _save_fyers()
    _logged_in("fyers")
    broker_keys.use_broker_keys("zerodha")  # the process holds another broker's keys
    keys_db.delete_broker_keys("fyers")

    with _app().test_request_context("/api/v1/funds", method="POST"):
        token = auth_db.get_auth_token(USER)

    assert token is None
    assert sent == []


def test_a_pin_that_fails_returns_no_token(stores, environment, monkeypatch):
    _save_fyers()
    _logged_in("fyers")
    broker_keys.use_broker_keys("fyers")

    def broken(broker):
        raise RuntimeError("no keys")

    monkeypatch.setattr(broker_keys, "pin_keys_for", broken)
    with _app().test_request_context("/api/v1/funds", method="POST"):
        assert auth_db.get_auth_token(USER) is None
        assert auth_db.get_auth_token_broker("no-such-key") == (None, None)


def test_a_background_pin_belongs_to_its_token_read_not_to_a_time(stores, environment, monkeypatch):
    """AUDIT A01. Outside a request (a scheduler job, a strategy tick) a pin
    lasted 60 seconds, so a slow job's broker call could outlive it and fall
    back to whichever keys the process had by then. It now lasts until that
    context's next token read."""
    funds, sent = _fyers_transport(monkeypatch)
    environment.write(ENV_ZERODHA)
    _save_fyers()
    _logged_in("fyers")
    broker_keys.use_broker_keys("fyers")
    clock = [1000.0]
    monkeypatch.setattr(broker_keys, "time", SimpleNamespace(monotonic=lambda: clock[0]))

    def slow_job():
        token = auth_db.get_auth_token(USER)
        contextvars.Context().run(broker_keys.use_broker_keys, "zerodha")
        clock[0] += 3600
        funds.get_margin_data(token)

    contextvars.Context().run(slow_job)

    assert sent == ["FYAPP-100:tok"]


# --------------------------------------------------------------------------
# Re-audit of PR 2337 at d9b689ece, B01: a UI route picks its broker module
# from the browser's session, so the token it reads must be that broker's.
# --------------------------------------------------------------------------


def _ui_app(monkeypatch):
    """The app with the order routes, analyzer off, and every broker request recorded."""
    # restx_api before the service modules, as the strategy tests do.
    import restx_api  # noqa: F401, I001
    import blueprints.orders as orders

    sent = []

    def response(method, url, **kwargs):
        sent.append((method, url, (kwargs.get("headers") or {}).get("Authorization")))
        return SimpleNamespace(
            status_code=200,
            raise_for_status=lambda: None,
            json=lambda: {"code": 401, "s": "error", "message": "test transport"},
            text="{}",
            content=b"{}",
            headers={},
        )

    transport = SimpleNamespace(
        get=lambda url, **kw: response("GET", url, **kw),
        post=lambda url, **kw: response("POST", url, **kw),
        put=lambda url, **kw: response("PUT", url, **kw),
        patch=lambda url, **kw: response("PATCH", url, **kw),
        delete=lambda url, **kw: response("DELETE", url, **kw),
        request=lambda method, url, **kw: response(method, url, **kw),
    )
    for name, module in list(sys.modules.items()):
        if name.startswith(("broker.fyers", "broker.zerodha", "utils.httpx_client")) and hasattr(
            module, "get_httpx_client"
        ):
            monkeypatch.setattr(module, "get_httpx_client", lambda: transport)
        if name.startswith(("blueprints.", "services.", "database.settings_db")) and hasattr(
            module, "get_analyze_mode"
        ):
            monkeypatch.setattr(module, "get_analyze_mode", lambda: False)
        if name.startswith("services.") and hasattr(module, "bus"):
            monkeypatch.setattr(module.bus, "publish", lambda *a, **k: None, raising=False)
    import broker.fyers.api.funds as funds

    monkeypatch.setattr(funds, "_cache", {})
    monkeypatch.setattr(funds, "_rate_limit", {})
    app = _app()
    app.register_blueprint(orders.orders_bp)
    app.broker_auth_functions = {
        "fyers_auth": lambda code: ("new-fyers-token", None),
        "zerodha_auth": lambda code: ("new-zerodha-token", None),
    }
    return app, sent


_UI_ACTIONS = {
    "dashboard": ("GET", "/auth/dashboard-data", None),
    "cancel": ("POST", "/cancel_order", {"orderid": "old-fyers-order"}),
    "cancel_all": ("POST", "/cancel_all_orders", {}),
    "modify": (
        "POST",
        "/modify_order",
        {
            "orderid": "old-fyers-order",
            "symbol": "SBIN",
            "exchange": "NSE",
            "action": "BUY",
            "product": "MIS",
            "pricetype": "LIMIT",
            "price": "500",
            "quantity": "1",
        },
    ),
    "close_position": (
        "POST",
        "/close_position",
        {"symbol": "SBIN", "exchange": "NSE", "product": "MIS"},
    ),
    "close_all": ("POST", "/close_all_positions", {}),
    "orderbook": ("GET", "/orderbook", None),
}


@pytest.mark.parametrize("action", sorted(_UI_ACTIONS))
def test_a_ui_action_never_reaches_one_broker_with_another_brokers_session(
    stores, environment, commit, monkeypatch, action
):
    """AUDIT B01. The browser is on Fyers; at its token read another device
    forgets Fyers and logs in to Zerodha. The token read correctly moved to the
    Zerodha session, but the route still dispatched through Fyers, so the
    dashboard's funds call and a cancel went to Fyers carrying Zerodha's key
    and token. Acceptable: the Fyers request intact, or no request at all. A
    cancel of a Fyers order must never reach anyone with Zerodha's session."""
    environment.write(ENV_ZERODHA)
    _save_fyers()
    _logged_in("fyers")
    broker_keys.use_broker_keys("fyers")
    app, sent = _ui_app(monkeypatch)
    browser = _signed_in(
        app, logged_in=True, broker="fyers", login_time=datetime.now(IST).isoformat()
    )
    _reconfigure_at_the_pin(monkeypatch, app, "forget_then_switch")
    method, path, body = _UI_ACTIONS[action]

    if method == "GET":
        browser.get(path, headers=JSON)
    else:
        browser.post(path, json=body, headers=JSON)

    assert auth_db.Auth.query.filter_by(name=USER).one().broker == "zerodha"
    for _method, url, authorization in sent:
        assert "zerodha" not in (authorization or ""), (url, authorization)
        assert "zkey123" not in (authorization or ""), (url, authorization)
        assert authorization in (None, "FYAPP-100:tok"), (url, authorization)


def test_a_browser_on_one_account_is_not_handed_another_accounts_token(stores):
    """AUDIT B01, same broker: another device logged in to the same broker with
    another account, which signs no device out. A page or action of this
    browser, still on its own account, must not act with the other account's
    token."""
    auth_db.db_session.add(
        auth_db.Auth(
            name=USER,
            auth=auth_db.encrypt_token("token-of-B"),
            broker="dhan",
            user_id="B",
            is_revoked=False,
        )
    )
    auth_db.db_session.commit()

    with _app().test_request_context("/cancel_order", method="POST"):
        from flask import session

        session.update(user=USER, logged_in=True, broker="dhan", USER_ID="A")
        on_account_a = auth_db.get_auth_token(USER)
        session["USER_ID"] = "B"
        on_account_b = auth_db.get_auth_token(USER)

    assert on_account_a is None
    assert on_account_b == "token-of-B"


def test_only_a_browser_on_a_broker_is_held_to_it(stores):
    """The API, scheduler jobs and a browser before any broker login carry no
    broker of their own: they get the stored session as before."""
    auth_db.db_session.add(
        auth_db.Auth(name=USER, auth=auth_db.encrypt_token("tok"), broker="fyers", is_revoked=False)
    )
    auth_db.db_session.commit()

    outside = auth_db.get_auth_token(USER)
    with _app().test_request_context("/api/v1/funds", method="POST"):
        api_request = auth_db.get_auth_token(USER)
    with _app().test_request_context("/broker"):
        from flask import session

        session.update(user=USER)
        before_broker_login = auth_db.get_auth_token(USER)

    assert outside == api_request == before_broker_login == "tok"


# --------------------------------------------------------------------------
# The API plan a broker's requests are paced for (Fyers Standard or Prime)
# --------------------------------------------------------------------------


def test_fyers_offers_standard_then_prime_and_starts_on_standard(stores, environment):
    _, brokers = _listed(_signed_in(_app()))

    fyers = brokers["fyers"]
    assert [p["id"] for p in fyers["rate_plans"]] == ["standard", "prime"]
    assert fyers["rate_plan"] == "standard"
    assert "50 a minute" in fyers["rate_plans"][0]["hint"]
    # A broker with one plan sends none, as OpenAlgo Desktop does.
    assert brokers["zerodha"]["rate_plans"] == [] and brokers["zerodha"]["rate_plan"] is None


def test_choosing_prime_is_saved_and_applies_without_ending_the_session(
    stores, environment, monkeypatch
):
    import broker.fyers.api.rate_limiter as fyers_limiter

    _save_fyers()
    _logged_in("fyers")
    client = _signed_in(_app())
    fyers_limiter.forget_plan()
    assert fyers_limiter.current_plan() == "standard"

    response = client.put("/api/broker/rate-plan/fyers", json={"plan": "prime"})

    assert response.status_code == 200
    assert response.get_json()["message"] == "Fyers requests are now paced for the Prime plan."
    assert keys_db.get_rate_plan("fyers") == "prime"
    # The limiter in this process reads the new plan on its next call.
    assert fyers_limiter.current_plan() == "prime"
    _, brokers = _listed(client)
    assert brokers["fyers"]["rate_plan"] == "prime" and brokers["fyers"]["active"]
    fyers_limiter.forget_plan()


def test_a_plan_the_broker_does_not_offer_is_refused(stores, environment):
    client = _signed_in(_app())

    bad = client.put("/api/broker/rate-plan/fyers", json={"plan": "gold"})
    none = client.put("/api/broker/rate-plan/zerodha", json={"plan": "prime"})

    assert bad.status_code == 400 and none.status_code == 400
    assert bad.get_json()["message"] == "Fyers has no API plan called gold."
    assert keys_db.get_rate_plan("fyers") is None and keys_db.get_rate_plan("zerodha") is None
    assert (
        _app()
        .test_client()
        .put("/api/broker/rate-plan/fyers", json={"plan": "prime"}, headers=JSON)
        .status_code
        == 401
    )


def test_a_plan_for_an_env_broker_is_kept_in_a_row_without_keys(stores, environment):
    """Fyers keys in .env have no saved row: choosing Prime adds one that holds
    the plan alone, and it does not read as saved keys anywhere."""
    environment.write(
        {
            "BROKER_API_KEY": "ENVAPP-100",
            "BROKER_API_SECRET": "env-secret",
            "REDIRECT_URL": "http://127.0.0.1:5000/fyers/callback",
        }
    )
    client = _signed_in(_app())

    assert client.put("/api/broker/rate-plan/zerodha", json={"plan": "prime"}).status_code == 400
    assert client.put("/api/broker/rate-plan/fyers", json={"plan": "prime"}).status_code == 200

    assert keys_db.get_rate_plan("fyers") == "prime"
    assert keys_db.get_broker_keys("fyers").api_key == ""
    _, brokers = _listed(client)
    assert brokers["fyers"]["source"] == "env" and brokers["fyers"]["rate_plan"] == "prime"


def test_a_plan_only_row_is_not_saved_keys(stores, environment):
    client = _signed_in(_app())
    assert keys_db.save_rate_plan("fyers", "prime")

    _, brokers = _listed(client)
    assert not brokers["fyers"]["configured"] and brokers["fyers"]["source"] is None
    assert brokers["fyers"]["rate_plan"] == "prime"
    assert _forget(client, "fyers").status_code == 404
    # Keys saved onto that row still need the API key, as for a new broker.
    assert not keys_db.save_broker_keys("fyers", {"api_secret": "only-secret"})[0]
    _save_fyers()
    assert keys_db.get_broker_keys("fyers").api_key == SAVED_FYERS["api_key"]
    assert keys_db.get_rate_plan("fyers") == "prime"


def test_forgetting_a_broker_keeps_its_plan(stores, environment):
    client = _signed_in(_app())
    _save_fyers()
    assert keys_db.save_rate_plan("fyers", "prime")

    assert _forget(client, "fyers").status_code == 200

    assert keys_db.get_rate_plan("fyers") == "prime"
    stored = keys_db.get_broker_keys("fyers")
    assert stored.api_key == "" and stored.api_secret == "" and stored.redirect_url == ""
    _, brokers = _listed(client)
    assert not brokers["fyers"]["configured"]
    assert _forget(client, "fyers").status_code == 404


def test_forgetting_a_broker_with_no_plan_removes_its_row(stores, environment):
    client = _signed_in(_app())
    _save_fyers()

    assert _forget(client, "fyers").status_code == 200

    assert keys_db.get_broker_keys("fyers") is None and keys_db.get_rate_plan("fyers") is None
