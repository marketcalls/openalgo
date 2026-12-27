"""No stale fill: a write that lands between a cache's load and its fill is never undone.

Each probe names one cache and its real reader and writer. The reader runs
on a thread of its own and is held right after its load (the staged seam);
the writer commits and invalidates; the reader is released and fills, or
refuses to. The next read must answer the written value. Expected values
are written out in each probe.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from contextlib import AbstractContextManager
from dataclasses import dataclass
from typing import Any

from evals.cache.accounts import (
    OTHER_BROKER,
    Account,
    clear_caches,
    new_account,
    quiet_feed,
    semi_auto,
)
from evals.cache.runner import Verdict
from evals.common.context import SuiteContext
from evals.common.staging import Stage, stage_call, stage_query


@dataclass(frozen=True)
class Probe:
    """One cache's race: where the reader is held, the read, the write and what reads after it."""

    cache: str
    seam: Callable[[], AbstractContextManager[Stage]]
    read: Callable[[Account], Any]
    write: Callable[[Account], None]
    expected: Callable[[Account], Any]
    tidy: Callable[[], None] = lambda: None


def _auth_db() -> Any:
    from database import auth_db

    return auth_db


def _auth_row_copy(row: Any) -> Any:
    """A transient copy of an ``Auth`` row as it stood, so no later commit can refresh it."""
    auth_db = _auth_db()
    return auth_db.Auth(
        name=row.name,
        auth=row.auth,
        feed_token=row.feed_token,
        broker=row.broker,
        user_id=row.user_id,
        is_revoked=bool(row.is_revoked),
    )


def _relogin(account: Account) -> None:
    with quiet_feed():
        _auth_db().upsert_auth(
            account.name, "tok-after-relogin", "zerodha", feed_token="feed-after-relogin"
        )


def _switch_broker(account: Account) -> None:
    with quiet_feed():
        _auth_db().upsert_auth(account.name, "tok-after-switch", OTHER_BROKER)


def rotated_key(account: Account) -> str:
    """The key ``account`` rotates to: its own, so no other case's key can answer for it."""
    return account.api_key[::-1]


def _rotate_key(account: Account) -> None:
    _auth_db().upsert_api_key(account.name, rotated_key(account))


def _analyzer_on(account: Account) -> None:
    from database import settings_db

    settings_db.set_analyze_mode(True)


def _analyzer_off() -> None:
    from database import settings_db

    settings_db.set_analyze_mode(False)
    settings_db.clear_settings_cache()


NEW_PASSWORD = "New-Pw-after-change-7Q!"


def _password_changed(account: Account) -> None:
    from evals.cache.accounts import auth_app, signed_in

    client = signed_in(auth_app(), account)
    answer = client.post(
        "/auth/change-password",
        data={
            "old_password": account.password,
            "new_password": NEW_PASSWORD,
            "confirm_password": NEW_PASSWORD,
        },
    )
    if not _password_matches(account.name, NEW_PASSWORD):
        raise RuntimeError(f"the password change was not stored: {answer.status_code}")


def _password_matches(name: str, password: str) -> bool:
    from database import user_db

    user = user_db.User.query.filter_by(username=name).first()
    return bool(user and user.check_password(password))


SPEND_LIMIT_BEFORE = "50"
SPEND_LIMIT_AFTER = "5"


def _agent_settings() -> Any:
    from services.agent import settings

    return settings


def _spend_limit(account: Account) -> str:
    return str(_agent_settings().get_monthly_spend_limit())


def _lower_spend_limit(account: Account) -> None:
    settings = _agent_settings()
    settings.update({settings.KEY_MONTHLY_SPEND_LIMIT_USD: SPEND_LIMIT_AFTER})


def _spend_limit_reset() -> None:
    settings = _agent_settings()
    settings.update({settings.KEY_MONTHLY_SPEND_LIMIT_USD: "0"})
    settings.invalidate_cache()


def _agent_db() -> Any:
    from database import agent_db

    return agent_db


def _ban(account: Account) -> None:
    from database.traffic_db import IPBan

    IPBan.ban_ip("203.0.113.77", "evals stale fill", duration_hours=1)


def _ban_lifted() -> None:
    from database.traffic_db import IPBan

    IPBan.unban_ip("203.0.113.77")


def _user_model() -> Any:
    from database import user_db

    return user_db.User


def _revocation_model() -> Any:
    return _auth_db().SessionRevocation


def _settings_model() -> Any:
    from database import settings_db

    return settings_db.Settings


def _ip_ban_model() -> Any:
    from database.traffic_db import IPBan

    return IPBan


PROBES: dict[str, Probe] = {
    "auth-token": Probe(
        cache="database/auth_db.py:auth_cache",
        seam=lambda: stage_call(_auth_db(), "get_auth_token_dbquery", copy=_auth_row_copy),
        read=lambda a: _auth_db().get_auth_token(a.name),
        write=_relogin,
        expected=lambda a: "tok-after-relogin",
    ),
    "api-key-token": Probe(
        cache="database/auth_db.py:auth_cache",
        seam=lambda: stage_query(_auth_db().Auth, copy=_auth_row_copy),
        read=lambda a: _auth_db().get_auth_token_broker(a.api_key),
        write=_relogin,
        expected=lambda a: ("tok-after-relogin", "zerodha"),
    ),
    "feed-token": Probe(
        cache="database/auth_db.py:feed_token_cache",
        seam=lambda: stage_call(_auth_db(), "get_feed_token_dbquery", copy=_auth_row_copy),
        read=lambda a: _auth_db().get_feed_token(a.name),
        write=_relogin,
        expected=lambda a: "feed-after-relogin",
    ),
    "broker-name": Probe(
        cache="database/auth_db.py:broker_cache",
        seam=lambda: stage_query(_auth_db().Auth, copy=_auth_row_copy),
        read=lambda a: _auth_db().get_broker_name(a.api_key),
        write=_switch_broker,
        expected=lambda a: OTHER_BROKER,
    ),
    "verified-api-key": Probe(
        cache="database/auth_db.py:verified_api_key_cache",
        seam=lambda: stage_query(_auth_db().ApiKeys, copy=list),
        read=lambda a: _auth_db().verify_api_key(a.api_key),
        write=_rotate_key,
        expected=lambda a: None,
    ),
    "invalid-api-key": Probe(
        cache="database/auth_db.py:invalid_api_key_cache",
        seam=lambda: stage_query(_auth_db().ApiKeys, copy=list),
        read=lambda a: _auth_db().verify_api_key(rotated_key(a)),
        write=_rotate_key,
        expected=lambda a: a.name,
    ),
    "order-mode": Probe(
        cache="database/auth_db.py:order_mode_cache",
        seam=lambda: stage_query(_auth_db().ApiKeys),
        read=lambda a: _auth_db().get_order_mode(a.name),
        write=lambda a: _auth_db().update_order_mode(a.name, "semi_auto"),
        expected=lambda a: semi_auto(),
    ),
    "session-revocation": Probe(
        cache="database/auth_db.py:_session_revocation_cache",
        seam=lambda: stage_query(_revocation_model()),
        read=lambda a: _auth_db().get_sessions_revoked_at(a.name) is not None,
        write=lambda a: _auth_db().revoke_all_sessions(a.name),
        expected=lambda a: True,
    ),
    "analyzer-mode": Probe(
        cache="database/settings_db.py:_settings_cache",
        seam=lambda: stage_query(_settings_model()),
        read=lambda a: __import__("database.settings_db").settings_db.get_analyze_mode(),
        write=_analyzer_on,
        expected=lambda a: True,
        tidy=_analyzer_off,
    ),
    "password": Probe(
        cache="database/user_db.py:username_cache",
        seam=lambda: stage_query(_user_model()),
        read=lambda a: __import__("database.user_db").user_db.authenticate_user(a.name, a.password),
        write=_password_changed,
        expected=lambda a: False,
    ),
    "ip-ban": Probe(
        cache="database/traffic_db.py:_ip_ban_cache",
        seam=lambda: stage_query(_ip_ban_model()),
        read=lambda a: _ip_ban_model().is_ip_banned("203.0.113.77"),
        write=_ban,
        expected=lambda a: True,
        tidy=_ban_lifted,
    ),
    "agent-settings": Probe(
        cache="services/agent/settings.py:_settings_cache",
        seam=lambda: stage_call(_agent_db(), "get_all_settings"),
        read=_spend_limit,
        write=_lower_spend_limit,
        expected=lambda a: "5.00",
        tidy=_spend_limit_reset,
    ),
}


def _arrange(name: str) -> Account:
    from database import agent_db

    if name == "agent-settings":
        agent_db.init_db()
        settings = _agent_settings()
        settings.update({settings.KEY_MONTHLY_SPEND_LIMIT_USD: SPEND_LIMIT_BEFORE})
        settings.invalidate_cache()
    account = new_account(f"stale-{name}")
    clear_caches()
    return account


def probe(ctx: SuiteContext, case: Mapping[str, Any]) -> Verdict:
    """The case's probe: hold the reader after its load, land the write, then read again."""
    name = str(case["probe"])
    found = PROBES[name]
    verdict = Verdict()
    if case.get("cache") != found.cache:
        verdict.miss(f"the case names cache {case.get('cache')}, the probe {found.cache}")
        return verdict
    account = _arrange(name)
    try:
        with found.seam() as stage:
            stage.start(lambda: found.read(account))
            found.write(account)
            during = stage.finish()
        after = found.read(account)
    finally:
        found.tidy()
        clear_caches()
    expected = found.expected(account)
    verdict.evidence = (
        f"the held read answered {during!r}; the next read {after!r}, wanted {expected!r}"
    )
    verdict.expect(
        after == expected,
        f"{found.cache}: the read held across the write filled the cache with what it loaded "
        f"before the write; the next read answered {after!r}, not {expected!r}",
    )
    return verdict
