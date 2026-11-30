"""Every credential the server holds is read strictly, so none reaches a device.

``account_credentials`` is what the chart setup save, the state read and the
module download search for. It must fail closed: the existing readers return
None alike for "no row", for a database error and for a value that does not
decrypt, so it selects the ciphertexts itself and raises
``CredentialsUnavailable`` for the last two, and chart sync pauses instead of
passing a key on unchecked. "No row" is simply no pattern. Nothing it builds,
prints or raises ever holds a value.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from cryptography.fernet import Fernet
from sqlalchemy import event
from sqlalchemy.exc import OperationalError

import database.alert_channels_db as alert_channels_db
import database.auth_db as auth_db
import database.broker_keys_db as broker_keys_db
import database.telegram_db as telegram_db
from database.engine_factory import create_db_engine
from utils.chart_sync import credentials as creds
from utils.chart_sync.credentials import (
    KINDS,
    Credentials,
    CredentialsUnavailable,
    account_credentials,
)

USER = "trader"
API_KEY = "6f1c0d3e9b8a7f6e5d4c3b2a19081726354433221100ffeeddccbbaa99887766"
AUTH_TOKEN = "eyJhbGciOiJIUzI1NiJ9.broker-auth-token-body"
FEED_TOKEN = "feed-token-0123456789"
SECRET_KEY = "samco-secret-key-abcdef"
AUX = "aux-param-value-1"
BROKER_KEY = "kite-api-key-abc123"
BROKER_SECRET = "kite-api-secret-def456"
BOT_TOKEN = "123456789:AAE-telegram-bot-token"
WEBHOOK = "https://hooks.slack.com/services/TFAKE/BFAKE/notarealslacktoken"
ENV_KEY = "env-broker-key-778899"
APP_KEY = "app-key-for-chart-sync-tests"
PEPPER = "p" * 64

PLANTED = (
    API_KEY,
    AUTH_TOKEN,
    FEED_TOKEN,
    SECRET_KEY,
    AUX,
    BROKER_KEY,
    BROKER_SECRET,
    BOT_TOKEN,
    WEBHOOK,
    ENV_KEY,
    APP_KEY,
    PEPPER,
)


def _foreign(value: str) -> str:
    """A ciphertext made with another key, as after a pepper or salt change."""
    return Fernet(Fernet.generate_key()).encrypt(value.encode()).decode()


@pytest.fixture
def store(tmp_path, monkeypatch):
    """Every table the reader reads, on one file, and a clean environment."""
    engine = create_db_engine(f"sqlite:///{(tmp_path / 'openalgo.db').as_posix()}")
    for module in (auth_db, broker_keys_db, telegram_db, alert_channels_db):
        monkeypatch.setattr(module, "engine", engine)
    auth_db.ApiKeys.__table__.create(engine)
    auth_db.Auth.__table__.create(engine)
    broker_keys_db.BrokerKey.__table__.create(engine)
    telegram_db.BotConfig.__table__.create(engine)
    alert_channels_db.AlertChannelRow.__table__.create(engine)
    for name in (
        "BROKER_API_KEY",
        "BROKER_API_SECRET",
        "BROKER_API_KEY_MARKET",
        "BROKER_API_SECRET_MARKET",
        "APP_KEY",
        "API_KEY_PEPPER",
    ):
        monkeypatch.delenv(name, raising=False)
    yield engine
    engine.dispose()


def _insert(engine, table, **values):
    with engine.begin() as conn:
        conn.execute(table.__table__.insert().values(**values))


def _plant_everything(engine, monkeypatch):
    _insert(
        engine,
        auth_db.ApiKeys,
        user_id=USER,
        api_key_hash="argon2",
        api_key_encrypted=auth_db.encrypt_token(API_KEY),
    )
    _insert(
        engine,
        auth_db.Auth,
        name=USER,
        auth=auth_db.encrypt_token(AUTH_TOKEN),
        feed_token=auth_db.encrypt_token(FEED_TOKEN),
        broker="zerodha",
        secret_api_key=auth_db.encrypt_token(SECRET_KEY),
        aux_param1=AUX,
    )
    _insert(
        engine,
        broker_keys_db.BrokerKey,
        broker="zerodha",
        api_key=broker_keys_db._encrypt("zerodha", "api_key", BROKER_KEY),
        api_secret=broker_keys_db._encrypt("zerodha", "api_secret", BROKER_SECRET),
        api_key_market="",
        api_secret_market="",
        redirect_url="http://127.0.0.1:5000/zerodha/callback",
    )
    _insert(
        engine,
        telegram_db.BotConfig,
        id=1,
        token=telegram_db.fernet.encrypt(BOT_TOKEN.encode()).decode(),
    )
    _insert(
        engine,
        alert_channels_db.AlertChannelRow,
        channel="slack",
        enabled=True,
        categories="",
        webhook_url=auth_db.encrypt_token(WEBHOOK),
        updated_at=datetime.now(UTC).replace(tzinfo=None),
    )
    monkeypatch.setenv("BROKER_API_KEY", ENV_KEY)
    monkeypatch.setenv("APP_KEY", APP_KEY)
    monkeypatch.setenv("API_KEY_PEPPER", PEPPER)


def test_every_kind_is_found_from_its_table_or_the_environment(store, monkeypatch):
    _plant_everything(store, monkeypatch)

    found = account_credentials(USER)

    assert set(found.patterns) == {
        ("api_key", API_KEY),
        ("broker_token", AUTH_TOKEN),
        ("broker_token", FEED_TOKEN),
        ("broker_token", SECRET_KEY),
        ("broker_token", AUX),
        ("broker_key", BROKER_KEY),
        ("broker_key", BROKER_SECRET),
        ("broker_key", ENV_KEY),
        ("telegram", BOT_TOKEN),
        ("alert_channel", WEBHOOK),
        ("server_secret", APP_KEY),
        ("server_secret", PEPPER),
    }
    assert set(found.values()) == set(PLANTED)
    assert {kind for kind, _ in found.patterns} == set(KINDS)


def test_another_accounts_rows_are_not_this_accounts(store, monkeypatch):
    _insert(
        store,
        auth_db.ApiKeys,
        user_id="someone-else",
        api_key_hash="argon2",
        api_key_encrypted=auth_db.encrypt_token(API_KEY),
    )
    _insert(
        store, auth_db.Auth, name="someone-else", auth=auth_db.encrypt_token(AUTH_TOKEN), broker="x"
    )

    assert account_credentials(USER).patterns == ()


def test_the_env_files_broker_keys_count_too(store, monkeypatch):
    import utils.broker_keys as broker_keys

    monkeypatch.setattr(
        broker_keys,
        "env_file_values",
        lambda: {
            "api_key": "dotenv-api-key-12345",
            "api_secret": "",
            "api_key_market": "",
            "api_secret_market": "",
            "redirect_url": "http://127.0.0.1:5000/zerodha/callback",
        },
    )

    assert account_credentials(USER).patterns == (("broker_key", "dotenv-api-key-12345"),)


@pytest.mark.parametrize(
    "plant",
    [
        lambda e: _insert(
            e, auth_db.ApiKeys, user_id=USER, api_key_hash="h", api_key_encrypted=_foreign(API_KEY)
        ),
        lambda e: _insert(
            e,
            auth_db.Auth,
            name=USER,
            auth=auth_db.encrypt_token(AUTH_TOKEN),
            feed_token=_foreign(FEED_TOKEN),
            broker="zerodha",
        ),
        lambda e: _insert(e, auth_db.Auth, name=USER, auth=_foreign(AUTH_TOKEN), broker="zerodha"),
        lambda e: _insert(
            e,
            broker_keys_db.BrokerKey,
            broker="zerodha",
            api_key=_foreign("openalgo.broker_keys.v1|zerodha|api_key|" + BROKER_KEY),
            api_secret="",
            api_key_market="",
            api_secret_market="",
            redirect_url="",
        ),
        lambda e: _insert(e, telegram_db.BotConfig, id=1, token=_foreign(BOT_TOKEN)),
        lambda e: _insert(
            e,
            alert_channels_db.AlertChannelRow,
            channel="discord",
            enabled=True,
            categories="",
            webhook_url=_foreign(WEBHOOK),
            updated_at=datetime(2026, 11, 28),
        ),
        lambda e: _insert(
            e,
            auth_db.ApiKeys,
            user_id=USER,
            api_key_hash="h",
            api_key_encrypted="not-fernet-at-all",
        ),
    ],
    ids=[
        "api key of another pepper",
        "feed token that does not decrypt",
        "auth token that does not decrypt",
        "broker key that does not decrypt",
        "telegram token that does not decrypt",
        "webhook that does not decrypt",
        "api key that is not ciphertext",
    ],
)
def test_a_stored_value_that_does_not_decrypt_raises(store, plant):
    plant(store)

    with pytest.raises(CredentialsUnavailable) as caught:
        account_credentials(USER)

    assert caught.value.__cause__ is None
    assert caught.value.__suppress_context__


def test_a_database_error_raises(store, monkeypatch):
    def broken(*args, **kwargs):
        raise OperationalError("SELECT ...", {}, Exception("disk I/O error"))

    monkeypatch.setattr(creds, "_rows", broken)

    with pytest.raises(CredentialsUnavailable):
        account_credentials(USER)


def test_a_missing_api_key_or_auth_table_raises_and_a_missing_optional_one_does_not(store):
    telegram_db.BotConfig.__table__.drop(store)
    alert_channels_db.AlertChannelRow.__table__.drop(store)
    broker_keys_db.BrokerKey.__table__.drop(store)
    assert account_credentials(USER).patterns == ()

    auth_db.ApiKeys.__table__.drop(store)
    with pytest.raises(CredentialsUnavailable):
        account_credentials(USER)


def test_no_rows_and_no_environment_give_no_patterns_and_no_error(store):
    found = account_credentials(USER)
    assert found.patterns == ()
    assert found.values() == ()


def test_values_split_on_the_multi_part_separator_and_short_parts_are_dropped(store, monkeypatch):
    monkeypatch.setenv("BROKER_API_KEY", "client:::abcdef1234567890")
    monkeypatch.setenv("BROKER_API_SECRET", "abc123")
    monkeypatch.setenv("APP_KEY", "abcdef1234567890")

    found = account_credentials(USER)

    # One value from two places is one pattern, under the kind seen first.
    assert found.patterns == (("broker_key", "abcdef1234567890"),)


def test_values_saved_before_encryption_are_patterns_as_stored(store):
    _insert(store, telegram_db.BotConfig, id=1, token=BOT_TOKEN)
    _insert(
        store,
        auth_db.Auth,
        name=USER,
        auth="pending",  # a placeholder row, written before the broker login
        broker="samco",
        is_revoked=True,
        secret_api_key=SECRET_KEY,
    )

    assert set(account_credentials(USER).patterns) == {
        ("telegram", BOT_TOKEN),
        ("broker_token", SECRET_KEY),
    }


def test_a_broker_key_loses_its_binding_and_one_bound_elsewhere_is_still_a_pattern(store):
    assert broker_keys_db._bound_prefix("zerodha", "api_key") == (
        "openalgo.broker_keys.v1|zerodha|api_key|"
    )
    _insert(
        store,
        broker_keys_db.BrokerKey,
        broker="zerodha",
        api_key=broker_keys_db._encrypt("zerodha", "api_key", BROKER_KEY),
        # Copied from another row: the broker reader refuses it, but its
        # plaintext is still the trader's secret.
        api_secret=broker_keys_db._encrypt("upstox", "api_secret", BROKER_SECRET),
        api_key_market=auth_db.encrypt_token("unbound-market-key-1"),
        api_secret_market="",
        redirect_url="",
    )

    assert set(account_credentials(USER).patterns) == {
        ("broker_key", BROKER_KEY),
        ("broker_key", BROKER_SECRET),
        ("broker_key", "unbound-market-key-1"),
    }


def test_nothing_it_builds_or_raises_shows_a_value(store, monkeypatch):
    _plant_everything(store, monkeypatch)
    found = account_credentials(USER)

    for text in (repr(found), str(found), f"{found}"):
        for value in PLANTED:
            assert value not in text
    assert repr(found) == (
        "Credentials(api_key=1, broker_key=3, broker_token=4, telegram=1, "
        "alert_channel=1, server_secret=2)"
    )

    _insert(
        store,
        alert_channels_db.AlertChannelRow,
        channel="discord",
        enabled=True,
        categories="",
        webhook_url=_foreign(WEBHOOK),
        updated_at=datetime(2026, 11, 28),
    )
    with pytest.raises(CredentialsUnavailable) as caught:
        account_credentials(USER)
    for text in (str(caught.value), repr(caught.value), caught.value.message):
        for value in PLANTED:
            assert value not in text
    assert caught.value.message == (
        "Chart sync is paused: a saved key or token could not be read. "
        "Generate the API key again or log in to the broker again."
    )


def test_it_reads_afresh_each_time(store, monkeypatch):
    assert account_credentials(USER).patterns == ()
    _insert(
        store,
        auth_db.ApiKeys,
        user_id=USER,
        api_key_hash="argon2",
        api_key_encrypted=auth_db.encrypt_token(API_KEY),
    )
    assert account_credentials(USER).patterns == (("api_key", API_KEY),)


def test_every_connection_it_opens_is_closed(store, monkeypatch):
    _plant_everything(store, monkeypatch)
    opened: list[int] = []
    closed: list[int] = []
    event.listen(store, "checkout", lambda *a: opened.append(1))
    event.listen(store, "checkin", lambda *a: closed.append(1))

    account_credentials(USER)
    _insert(store, telegram_db.BotConfig, id=2, token=_foreign(BOT_TOKEN))
    with pytest.raises(CredentialsUnavailable):
        account_credentials(USER)

    assert opened and len(opened) == len(closed)
