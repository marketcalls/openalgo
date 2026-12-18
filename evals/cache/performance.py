"""How fast the caches on the hot paths answer, how often they answer without the database, and what the symbol cache costs.

Every latency is a per-operation time in microseconds: a batch of operations
is timed and divided, so the timer's own cost does not swamp a lookup that
takes a fraction of a microsecond. Each workload warms up once and repeats
(:func:`evals.common.timing.measure`); a case reports the median across
repeats of each run's p50, p95, p99 and maximum.
"""

from __future__ import annotations

import gc
import hashlib
import itertools
import random
import secrets
import time
import tracemalloc
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from typing import Any

from evals.cache import symbols
from evals.cache.runner import Verdict
from evals.common.context import SuiteContext
from evals.common.sql import QueryCounter
from evals.common.timing import RunStats, measure

BROKER = "zerodha"
_loaded: dict[str, str | None] = {"fixture": None}


def repeats(ctx: SuiteContext, case: Mapping[str, Any]) -> int:
    return int(case["repeats"][ctx.profile])


def per_op_us(operation: Callable[[int], object], count: int, batch: int) -> list[float]:
    """Microseconds per operation, one sample per batch of ``batch`` calls."""
    samples = []
    for start in range(0, count, batch):
        began = time.perf_counter()
        for index in range(start, start + batch):
            operation(index)
        samples.append((time.perf_counter() - began) * 1_000_000 / batch)
    return samples


def record(verdict: Verdict, prefix: str, stats: RunStats, unit: str = "us") -> None:
    verdict.measurements.extend(stats.measurements(prefix, unit))


def timed(
    ctx: SuiteContext,
    case: Mapping[str, Any],
    operation: Callable[[int], object],
    count: int,
    batch: int,
) -> RunStats:
    return measure(lambda: per_op_us(operation, count, batch), warmup=1, repeats=repeats(ctx, case))


def ensure_fixture(label: str, rows: Callable[[], Sequence[symbols.Row]]) -> int:
    """Load the named fixture into the scratch master contract and the symbol cache, once per process."""
    from database import token_db_enhanced

    if _loaded["fixture"] != label or not token_db_enhanced.get_cache().is_cache_valid():
        stored = rows()
        symbols.store(stored)
        _loaded["fixture"] = label
    return token_db_enhanced.get_cache().stats.total_symbols


def _hundred_thousand() -> tuple[symbols.Row, ...]:
    return symbols.generated(100_000 // len(symbols.EXCHANGES) + 1, 2026)


@contextmanager
def no_feed_teardown() -> Iterator[None]:
    """A login stores its token without reaching the websocket feed, pools or order adapters."""
    from database import auth_db

    original = auth_db._tear_down_feed
    auth_db._tear_down_feed = lambda *args, **kwargs: None
    try:
        yield
    finally:
        auth_db._tear_down_feed = original


@contextmanager
def signed_in(count: int) -> Iterator[list[tuple[str, str]]]:
    """``count`` users with a broker session and an API key each; removed afterwards."""
    from database import auth_db

    auth_db.init_db()
    users = [
        (f"evals-perf-{secrets.token_hex(4)}", f"evals-key-{secrets.token_hex(16)}")
        for _ in range(count)
    ]
    try:
        with no_feed_teardown():
            for name, key in users:
                auth_db.upsert_auth(name, f"token-{name}", BROKER, feed_token=f"feed-{name}")
                auth_db.upsert_api_key(name, key)
        yield users
    finally:
        names = [name for name, _key in users]
        auth_db.Auth.query.filter(auth_db.Auth.name.in_(names)).delete(synchronize_session=False)
        auth_db.ApiKeys.query.filter(auth_db.ApiKeys.user_id.in_(names)).delete(
            synchronize_session=False
        )
        auth_db.db_session.commit()
        auth_db.db_session.remove()
        auth_db.invalidate_user_cache("evals-perf")


def locked_cache_latency(ctx: SuiteContext, case: Mapping[str, Any]) -> Verdict:
    """The shared LockedTTLCache answers a hit and a miss in about a microsecond."""
    from utils.thread_safe_cache import LockedTTLCache

    verdict = Verdict()
    size = int(case["entries"])
    count, batch = int(case["operations"]), int(case["batch"])
    calls = count * (1 + repeats(ctx, case))
    cache = LockedTTLCache(maxsize=size * 2 + calls, ttl=3600)
    for index in range(size):
        cache[f"key-{index}"] = index
    present = [f"key-{index}" for index in range(size)]
    absent = [f"gone-{index}" for index in range(size)]
    new = [f"new-{index}" for index in range(calls)]
    record(verdict, "hit", timed(ctx, case, lambda i: cache.get(present[i % size]), count, batch))
    record(verdict, "miss", timed(ctx, case, lambda i: cache.get(absent[i % size]), count, batch))
    verdict.expect(
        len(cache) == size, f"{len(cache) - size} keys were filled before the fills were timed"
    )
    next_new = itertools.count()
    fills = timed(
        ctx, case, lambda i: cache.get_or_load(new[next(next_new)], lambda: i), count, batch
    )
    record(verdict, "fill", fills)
    verdict.expect(
        len(cache) == size + calls,
        f"{calls} fills stored {len(cache) - size} new entries: a measured fill was a hit",
    )
    verdict.evidence = f"{size} entries, {count} operations per run in batches of {batch}"
    return verdict


def auth_token_latency(ctx: SuiteContext, case: Mapping[str, Any]) -> Verdict:
    """A broker token read from the cache against one read from the database and decrypted."""
    from database import auth_db

    verdict = Verdict()
    with signed_in(1) as users:
        name = users[0][0]
        verdict.expect(
            auth_db.get_auth_token(name) == f"token-{name}", "the stored token does not read back"
        )
        hit = timed(ctx, case, lambda i: auth_db.get_auth_token(name), int(case["hits"]), 50)

        def missed(_index: int) -> object:
            auth_db.auth_cache.invalidate(f"auth-{name}")
            return auth_db.get_auth_token(name)

        miss = timed(ctx, case, missed, int(case["misses"]), 5)
    record(verdict, "hit", hit)
    record(verdict, "miss", miss)
    verdict.measure("miss_over_hit", stats_ratio(miss, hit), "x")
    return verdict


def stats_ratio(slow: RunStats, fast: RunStats) -> float:
    fast_p50 = fast.median_of("p50")
    return round(slow.median_of("p50") / fast_p50, 1) if fast_p50 else 0.0


def api_key_latency(ctx: SuiteContext, case: Mapping[str, Any]) -> Verdict:
    """An API key verified from the cache against one verified with Argon2."""
    from database import auth_db

    verdict = Verdict()
    with signed_in(1) as users:
        name, key = users[0]
        digest = hashlib.sha256(key.encode()).hexdigest()
        verdict.expect(auth_db.verify_api_key(key) == name, "the API key does not verify")
        hit = timed(ctx, case, lambda i: auth_db.verify_api_key(key), int(case["hits"]), 50)

        def missed(_index: int) -> object:
            auth_db.verified_api_key_cache.invalidate(digest)
            return auth_db.verify_api_key(key)

        miss = timed(ctx, case, missed, int(case["misses"]), 1)
    record(verdict, "hit", hit)
    record(verdict, "miss", miss, "us")
    verdict.measure("miss_over_hit", stats_ratio(miss, hit), "x")
    return verdict


def symbol_lookup_latency(ctx: SuiteContext, case: Mapping[str, Any]) -> Verdict:
    """Lookups and searches over a master contract of about 100,000 symbols."""
    from database import token_db_enhanced as tde

    verdict = Verdict()
    total = ensure_fixture("100k", _hundred_thousand)
    snap = tde.get_cache()._snap
    pairs = list(snap.by_symbol_exchange)
    rng = random.Random(int(case["seed"]))
    picked = [pairs[rng.randrange(len(pairs))] for _ in range(int(case["lookups"]))]
    record(
        verdict,
        "get_token",
        timed(ctx, case, lambda i: tde.get_token(*picked[i]), len(picked), 100),
    )
    tokens = [(snap.by_symbol_exchange[pair].token, pair[1]) for pair in picked]
    record(
        verdict,
        "get_symbol",
        timed(ctx, case, lambda i: tde.get_symbol(*tokens[i]), len(tokens), 100),
    )
    queries = list(case["searches"])
    search = timed(
        ctx, case, lambda i: tde.search_symbols(queries[i % len(queries)]), len(queries), 1
    )
    record(verdict, "search", search, "us")
    verdict.measure("symbols", total, "symbols")
    return verdict


def symbol_memory(ctx: SuiteContext, case: Mapping[str, Any]) -> Verdict:
    """What one load of about 100,000 symbols keeps in memory, and its peak while loading."""
    from database import symbol as symbol_db
    from database import token_db_enhanced as tde

    verdict = Verdict()
    total = ensure_fixture("100k", _hundred_thousand)
    tde.clear_cache()
    gc.collect()
    tracemalloc.start()
    try:
        before = tracemalloc.get_traced_memory()[0]
        began = time.perf_counter()
        loaded = tde.load_cache_for_broker(symbols.BROKER)
        seconds = time.perf_counter() - began
        symbol_db.db_session.remove()
        gc.collect()
        current, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    verdict.expect(loaded, "the symbol cache did not load")
    kept = current - before
    per_100k = kept * 100_000 / total / (1024 * 1024)
    verdict.measure("mb_per_100k", round(per_100k, 2), "MB")
    verdict.measure("bytes_per_symbol", round(kept / total), "B")
    verdict.measure(
        "peak_mb_per_100k", round((peak - before) * 100_000 / total / (1024 * 1024), 2), "MB"
    )
    verdict.measure("load_seconds", round(seconds, 2), "s")
    verdict.evidence = f"{total} symbols keep {kept / (1024 * 1024):.1f} MB, peak {(peak - before) / (1024 * 1024):.1f} MB"
    return verdict


def _statements(counter: QueryCounter) -> int:
    return sum(counter.counts.values())


def symbol_fallback_after_rollover(ctx: SuiteContext, case: Mapping[str, Any]) -> Verdict:
    """After the 03:00 reset every symbol lookup goes to the database until the next login: what that costs."""
    from database import token_db_enhanced as tde

    verdict = Verdict()
    ensure_fixture("100k", _hundred_thousand)
    pairs = list(tde.get_cache()._snap.by_symbol_exchange)
    rng = random.Random(int(case["seed"]))
    picked = [pairs[rng.randrange(len(pairs))] for _ in range(int(case["lookups"]))]
    record(
        verdict, "cached", timed(ctx, case, lambda i: tde.get_token(*picked[i]), len(picked), 50)
    )
    with symbols.past_the_reset():
        verdict.expect(
            tde.get_cache().valid_snapshot() is None, "the snapshot is still valid past its reset"
        )
        record(
            verdict,
            "fallback",
            timed(ctx, case, lambda i: tde.get_token(*picked[i]), len(picked), 10),
        )
        with QueryCounter() as counter:
            answers = [tde.get_token(*pair) for pair in picked]
        missing = sum(1 for answer in answers if answer is None)
        verdict.expect(
            missing == 0, f"{missing} lookups found nothing in the database after the reset"
        )
        verdict.measure(
            "fallback.statements_per_lookup", _statements(counter) / len(picked), "statements"
        )
        queries = list(case["searches"])
        search = timed(
            ctx, case, lambda i: tde.search_symbols(queries[i % len(queries)]), len(queries), 1
        )
        record(verdict, "fallback.search", search)
    from database import symbol as symbol_db

    symbol_db.db_session.remove()
    return verdict


class Replay:
    """A replayed day of API traffic over a few users, counting cache hits and SQL per read path."""

    def __init__(self, users: Sequence[tuple[str, str]], pairs: Sequence[tuple[str, str]]) -> None:
        self.users = list(users)
        self.pairs = list(pairs)
        self.calls: dict[str, int] = {}
        self.hits: dict[str, int] = {}
        self.statements: dict[str, int] = {}

    def call(
        self, path: str, counter: QueryCounter, was_cached: bool, read: Callable[[], object]
    ) -> object:
        before = _statements(counter)
        answer = read()
        self.statements[path] = self.statements.get(path, 0) + _statements(counter) - before
        self.calls[path] = self.calls.get(path, 0) + 1
        self.hits[path] = self.hits.get(path, 0) + int(was_cached)
        return answer

    def request(self, kind: str, user: int, pair: tuple[str, str], counter: QueryCounter) -> None:
        from database import auth_db
        from database import token_db_enhanced as tde

        name, key = self.users[user]
        digest = hashlib.sha256(key.encode()).hexdigest()
        self.call(
            "verify_api_key",
            counter,
            auth_db.verified_api_key_cache.get(digest) is not None,
            lambda: auth_db.verify_api_key(key),
        )
        if kind == "order":
            self.call(
                "get_order_mode",
                counter,
                auth_db.order_mode_cache.get(name) is not None,
                lambda: auth_db.get_order_mode(name),
            )
        cached = auth_db.auth_cache.get(f"{digest}_False") is not None
        self.call(
            "get_auth_token_broker", counter, cached, lambda: auth_db.get_auth_token_broker(key)
        )
        if kind != "funds":
            valid = tde.get_cache().valid_snapshot() is not None
            self.call("get_token", counter, valid, lambda: tde.get_token(*pair))


def replay_hit_ratio(ctx: SuiteContext, case: Mapping[str, Any]) -> Verdict:
    """Over a replayed day with a re-login and an order mode switch in it, how often each read path is answered from its cache."""
    from database import auth_db

    verdict = Verdict()
    ensure_fixture(
        "replay", lambda: symbols.generated(int(case["per_exchange"]), int(case["seed"]))
    )
    from database import token_db_enhanced as tde

    pairs = list(tde.get_cache()._snap.by_symbol_exchange)
    rng = random.Random(int(case["seed"]))
    kinds, weights = zip(*case["mix"].items(), strict=True)
    events = {int(at): event for at, event in case["events"].items()}
    with signed_in(int(case["users"])) as users, QueryCounter() as counter, no_feed_teardown():
        auth_db.invalidate_user_cache("evals-perf")
        replay = Replay(users, pairs)
        for number in range(int(case["requests"])):
            event = events.get(number)
            if event == "relogin":
                name = users[1][0]
                auth_db.upsert_auth(name, f"token-{name}-2", BROKER, feed_token=f"feed-{name}-2")
            elif event == "order_mode":
                auth_db.update_order_mode(users[-1][0], "semi_auto")
            user = min(int(rng.expovariate(1.5)), len(users) - 1)
            pair = pairs[min(int(rng.paretovariate(1.2)) - 1, len(pairs) - 1)]
            replay.request(rng.choices(kinds, weights)[0], user, pair, counter)
    for path, calls in sorted(replay.calls.items()):
        verdict.measure(f"hit_ratio.{path}", round(replay.hits[path] / calls, 4), "fraction")
        verdict.measure(
            f"statements_per_call.{path}", round(replay.statements[path] / calls, 4), "statements"
        )
    verdict.payload = {"calls": replay.calls, "hits": replay.hits, "statements": replay.statements}
    verdict.evidence = f"calls {replay.calls}; hits {replay.hits}; statements {replay.statements}"
    return verdict
