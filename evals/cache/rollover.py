"""Time and the second device: no broker token past the daily rollover, and a second login rebuilds nothing.

Indian broker tokens die at the rollover (``SESSION_EXPIRY_TIME``, 03:00 IST
by default). A cache entry of a token, or the token row itself, must not be
handed to an API call after it. A second device signing in to the same
broker session must clear Flask's caches but must neither tear down the
shared feed nor rebuild the symbol cache (#2533).
"""

from __future__ import annotations

import datetime as dt
import os
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from typing import Any

import pytz

from evals.cache.accounts import BROKER, auth_app, clear_caches, new_account, quiet_feed
from evals.cache.runner import Verdict
from evals.common.context import SuiteContext

IST = pytz.timezone("Asia/Kolkata")


class FakeClock:
    """A monotonic clock a case moves by hand, for a cache built with it."""

    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


@contextmanager
def frozen_wall_clock(ist: dt.datetime) -> Iterator[None]:
    """``datetime.datetime.now()`` answers ``ist`` for code that imports the class when it runs."""
    real = dt.datetime
    frozen = IST.localize(ist)

    class Frozen(real):
        @classmethod
        def now(cls, tz: Any = None) -> dt.datetime:
            return frozen.astimezone(tz) if tz is not None else frozen.replace(tzinfo=None)

    dt.datetime = Frozen  # type: ignore[misc]  # the frozen clock is the point
    try:
        yield
    finally:
        dt.datetime = real  # type: ignore[misc]  # as above


def _ist(text: str) -> dt.datetime:
    return dt.datetime.strptime(text, "%Y-%m-%d %H:%M")


def ttl_outlives_rollover(ctx: SuiteContext, case: Mapping[str, Any]) -> Verdict:
    """An auth cache entry is never served past the rollover after it was filled.

    The TTL comes from ``get_session_based_cache_ttl()`` with the wall clock at
    the case's import time; the cache is built as ``auth_db`` builds
    ``auth_cache``, on a clock the case moves to the fill and then to just
    after the next rollover.
    """
    from database import auth_db

    verdict = Verdict()
    seen = []
    for scenario in case["scenarios"]:
        imported, filled, read = (_ist(scenario[key]) for key in ("imported", "filled", "read"))
        with frozen_wall_clock(imported):
            ttl = auth_db.get_session_based_cache_ttl()
        clock = FakeClock()
        cache = type(auth_db.auth_cache)(maxsize=auth_db.auth_cache.maxsize, ttl=ttl, timer=clock)
        clock.now = (filled - imported).total_seconds()
        cache["auth-trader"] = "yesterdays-token"
        clock.now = (read - imported).total_seconds()
        served = cache.get("auth-trader")
        seen.append(f"imported {imported:%H:%M}, TTL {ttl} s, filled {filled:%d %H:%M}: {served!r}")
        verdict.expect(
            served is None,
            f"imported at {imported:%H:%M} IST the TTL is {ttl} s, so a token cached at "
            f"{filled:%H:%M} is still served at {read:%H:%M}, after the {case['rollover']} rollover",
        )
    verdict.evidence = (
        f"auth_cache.ttl is fixed at import: {auth_db.auth_cache.ttl:g} s in this run. "
        + "; ".join(seen)
    )
    return verdict


def _login_issued(name: str, hours_ago: float) -> None:
    """Record the broker login that issued the stored token, ``hours_ago`` before now (IST, naive)."""
    from database import auth_db

    issued = dt.datetime.now(IST).replace(tzinfo=None) - dt.timedelta(hours=hours_ago)
    auth_db.db_session.add(
        auth_db.LoginAttempt(
            username=name,
            status="success",
            login_type="oauth",
            broker=BROKER,
            timestamp=issued,
        )
    )
    auth_db.db_session.commit()


def api_after_rollover(ctx: SuiteContext, case: Mapping[str, Any]) -> Verdict:
    """After the rollover, an API call is not handed the token a login issued before it (#1858)."""
    from database import auth_db
    from utils.broker_keys import token_still_current

    verdict = Verdict()
    account = new_account("rollover-api")
    _login_issued(account.name, float(case["issued_hours_ago"]))
    try:
        current = token_still_current(account.name, BROKER)
        verdict.expect(
            not current,
            "the case's token is not from before the rollover, so it proves nothing",
        )
        cached = auth_db.get_auth_token_broker(account.api_key)
        clear_caches()
        fresh = auth_db.get_auth_token_broker(account.api_key)
        for label, answer in (("from the cache", cached), ("from the database", fresh)):
            verdict.expect(
                answer == (None, None),
                f"an API call {label} is handed the broker token issued "
                f"{case['issued_hours_ago']} h ago, before the rollover",
            )
        verdict.evidence = (
            f"token_still_current says {current}; the API path answered a token "
            f"{'yes' if cached[0] else 'no'} (cache), {'yes' if fresh[0] else 'no'} (database)"
        )
    finally:
        clear_caches()
    return verdict


def _seed_symbols(rows: list[Mapping[str, Any]]) -> None:
    from database import symbol

    symbol.init_db()
    symbol.db_session.query(symbol.SymToken).delete()
    for row in rows:
        symbol.db_session.add(symbol.SymToken(**row))
    symbol.db_session.commit()
    symbol.db_session.remove()


def _contract_ready_today(broker: str) -> None:
    from database import master_contract_status_db as status_db

    status_db.init_broker_status(broker)
    status_db.update_status(broker, "success", "evals seed", total_symbols=2)
    with status_db.SessionLocal() as session:
        row = session.query(status_db.MasterContractStatus).filter_by(broker=broker).one()
        row.last_download_time = dt.datetime.now(IST).replace(tzinfo=None)
        row.is_ready = True
        session.commit()


@contextmanager
def _counted_rebuilds() -> Iterator[dict[str, int]]:
    import utils.auth_utils as auth_utils
    from database.token_db_enhanced import BrokerSymbolCache

    counts = {"rebuilds": 0, "downloads": 0, "cached_loads": 0}
    saved = (
        BrokerSymbolCache.load_all_symbols,
        auth_utils.try_start_master_contract_download,
        auth_utils.try_start_cached_master_contract_load,
        auth_utils._run_catch_up_tasks_quietly,
    )
    real_load = BrokerSymbolCache.load_all_symbols

    def rebuild(self: Any, broker: str) -> bool:
        counts["rebuilds"] += 1
        return bool(real_load(self, broker))

    def counter(name: str) -> Any:
        def count(*args: Any, **kwargs: Any) -> bool:
            counts[name] += 1
            return True

        return count

    BrokerSymbolCache.load_all_symbols = rebuild  # type: ignore[method-assign]  # counted, then run
    auth_utils.try_start_master_contract_download = counter("downloads")
    auth_utils.try_start_cached_master_contract_load = counter("cached_loads")
    auth_utils._run_catch_up_tasks_quietly = lambda: None
    try:
        yield counts
    finally:
        (
            BrokerSymbolCache.load_all_symbols,
            auth_utils.try_start_master_contract_download,
            auth_utils.try_start_cached_master_contract_load,
            auth_utils._run_catch_up_tasks_quietly,
        ) = saved


def second_device(ctx: SuiteContext, case: Mapping[str, Any]) -> Verdict:
    """A second device resuming the session clears Flask's caches, keeps the feed and the symbol cache (#2533)."""
    from database import auth_db
    from database.master_contract_cache_hook import load_symbols_to_cache
    from database.token_db_enhanced import get_cache
    from utils.auth_utils import start_master_contract_for_login

    auth_app()
    verdict = Verdict()
    saved_cutoff = os.environ.get("MASTER_CONTRACT_CUTOFF_TIME")
    os.environ["MASTER_CONTRACT_CUTOFF_TIME"] = "00:00"
    try:
        _seed_symbols(list(case["symbols"]))
        _contract_ready_today(BROKER)
        verdict.expect(load_symbols_to_cache(BROKER), "the seeded symbols did not load")
        before = get_cache().valid_snapshot()
        account = new_account("second-device")
        auth_db.get_auth_token(account.name)
        with quiet_feed() as spy, _counted_rebuilds() as counts:
            auth_db.upsert_auth(
                account.name,
                account.token,
                BROKER,
                feed_token=account.feed_token,
                user_id="AB1234",
            )
            path = start_master_contract_for_login(BROKER)
        after = get_cache().valid_snapshot()
        verdict.expect(len(auth_db.auth_cache) == 0, "Flask's auth cache was not cleared")
        verdict.expect(not spy.pool_teardowns, "the shared feed's pools were torn down")
        verdict.expect(not spy.published, f"invalidations were published: {spy.published}")
        verdict.expect(path == "loaded", f"the login took the {path!r} path, not 'loaded'")
        verdict.expect(
            counts == {"rebuilds": 0, "downloads": 0, "cached_loads": 0},
            f"the symbol cache was rebuilt or the contract fetched again: {counts}",
        )
        verdict.expect(after is before, "the symbol cache's snapshot was replaced")
        verdict.evidence = (
            f"path {path}; {counts}; teardowns {len(spy.pool_teardowns)}; published {spy.published}"
        )
    finally:
        if saved_cutoff is None:
            os.environ.pop("MASTER_CONTRACT_CUTOFF_TIME", None)
        else:
            os.environ["MASTER_CONTRACT_CUTOFF_TIME"] = saved_cutoff
        clear_caches()
    return verdict


def revoked_single_event(ctx: SuiteContext, case: Mapping[str, Any]) -> Verdict:
    """After a revoke, repeated API lookups cost at most one database read in the TTL (#2086)."""
    from database import auth_db
    from evals.common.sql import QueryCounter

    verdict = Verdict()
    account = new_account("revoked-storm")
    with quiet_feed():
        auth_db.upsert_auth(account.name, account.token, BROKER, revoke=True)
    clear_caches()
    auth_db.verify_api_key(account.api_key)
    calls = int(case["calls"])
    with QueryCounter() as counter, counter.scope("lookups"):
        answers = [auth_db.get_auth_token_broker(account.api_key) for _ in range(calls)]
    statements = counter.total("lookups")
    verdict.measure("statements", statements, "statements")
    verdict.expect(
        all(answer == (None, None) for answer in answers), "a revoked session handed out a token"
    )
    verdict.expect(
        statements <= int(case["max_statements"]),
        f"{calls} lookups of a revoked session ran {statements} statements, "
        f"at most {case['max_statements']} allowed",
    )
    verdict.evidence = f"{calls} lookups, {statements} statements"
    clear_caches()
    return verdict
