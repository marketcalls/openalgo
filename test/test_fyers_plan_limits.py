"""Fyers market data WebSocket limits per API plan.

Fyers streams at most 100 symbols per user on Standard and 5,000 on Prime,
across all of the user's Data Socket connections together. The limits live in
broker/fyers/fyers_ws_limits.toml; the profile follows the plan saved on
Broker Configuration, Standard when unset or unknown. A symbol past the total
is refused at subscribe time with FYERS_PLAN_LIMIT and the counts, never
acknowledged and then dropped.
"""

import logging
import threading

import pytest

import broker.fyers.api.rate_limiter as rl
import broker.fyers.streaming.fyers_plan_limits as pl
import broker.fyers.streaming.fyers_websocket_adapter as fwa
import websocket_proxy.broker_factory as bf
from broker.fyers.streaming.fyers_plan_limits import (
    FyersLimitsConfigError,
    PlanProfile,
    TbtLimits,
)
from broker.fyers.streaming.fyers_websocket_adapter import FyersWebSocketAdapter

STANDARD = PlanProfile("standard", 100, 1, TbtLimits(1, 1))
PRIME = PlanProfile("prime", 5000, 1, TbtLimits(3, 5))

GOOD = """
schema_version = 1

[standard]
total_symbols = 100
max_connections = 1

[standard.tbt]
max_connections = 1
symbols_per_connection = 1

[prime]
total_symbols = 5000
max_connections = 1
"""


@pytest.fixture(autouse=True)
def _fresh():
    pl.forget_profiles()
    pl.forget_budgets()
    rl.forget_plan()
    yield
    pl.forget_profiles()
    pl.forget_budgets()
    rl.forget_plan()


def _write(tmp_path, text):
    path = tmp_path / "limits.toml"
    path.write_text(text, encoding="utf-8")
    return path


# --- the shipped file -------------------------------------------------------


def test_shipped_file_holds_the_documented_limits():
    profiles = pl.load_profiles()
    assert profiles["standard"] == STANDARD
    assert profiles["prime"] == PRIME


def test_shipped_tables_are_the_rate_limiter_plans():
    assert set(pl.load_profiles()) == set(rl.LIMITS)


def test_a_custom_file_without_tbt_applies_no_tbt_cap(tmp_path):
    profiles = pl.load_profiles(_write(tmp_path, GOOD))
    assert profiles["prime"].tbt is None
    assert profiles["standard"].tbt == TbtLimits(1, 1)


# --- derived caps, never stored ---------------------------------------------


@pytest.mark.parametrize(
    "total, connections, caps, cap",
    [
        (100, 3, [34, 33, 33], 34),
        (100, 1, [100], 100),
        (5000, 3, [1667, 1667, 1666], 1667),
        (7, 7, [1, 1, 1, 1, 1, 1, 1], 1),
    ],
)
def test_per_connection_caps_split_the_total(total, connections, caps, cap):
    profile = PlanProfile("standard", total, connections, None)
    assert profile.per_connection_caps() == caps
    assert sum(profile.per_connection_caps()) == total
    assert profile.per_connection_cap == cap


# --- plan to profile ---------------------------------------------------------


@pytest.mark.parametrize("plan", [None, "", "gold", "PRIME"])
def test_unset_or_unknown_plan_gets_standard(plan):
    assert pl.profile_for(plan) == STANDARD


def test_prime_plan_gets_prime():
    assert pl.profile_for("prime") == PRIME


def test_current_profile_follows_the_saved_plan(monkeypatch):
    import database.broker_keys_db as bkdb

    monkeypatch.setattr(bkdb, "get_rate_plan", lambda broker: "prime")
    assert pl.current_profile() == PRIME


def test_unreadable_saved_plan_falls_back_to_standard(monkeypatch):
    import database.broker_keys_db as bkdb

    def broken(broker):
        raise RuntimeError("database locked")

    monkeypatch.setattr(bkdb, "get_rate_plan", broken)
    assert pl.current_profile() == STANDARD


# --- a bad file is refused, naming the problem --------------------------------


BAD = [
    (GOOD.replace("schema_version = 1", "schema_version = 2"), "schema_version"),
    (GOOD.replace("schema_version = 1", ""), "schema_version"),
    (GOOD.split("[prime]")[0], "[prime]"),
    (GOOD.replace("total_symbols = 100", "total_symbols = 0"), "standard.total_symbols"),
    (GOOD.replace("total_symbols = 100", "total_symbols = -5"), "standard.total_symbols"),
    (GOOD.replace("total_symbols = 100", 'total_symbols = "100"'), "standard.total_symbols"),
    (GOOD.replace("total_symbols = 100", "total_symbols = true"), "standard.total_symbols"),
    (GOOD.replace("total_symbols = 100", "total_symbols = 100.0"), "standard.total_symbols"),
    (GOOD.replace("total_symbols = 100", "total_symbol = 100"), "standard.total_symbol"),
    (
        GOOD.replace("total_symbols = 5000", "total_symbols = 5000\nmax_conections = 2"),
        "prime.max_conections",
    ),
    (
        GOOD.replace("symbols_per_connection = 1", "symbols_per_connection = 0"),
        "standard.tbt.symbols_per_connection",
    ),
    (GOOD.replace("symbols_per_connection = 1", ""), "standard.tbt.symbols_per_connection"),
    (
        GOOD.replace("total_symbols = 100", "total_symbols = 2").replace(
            "max_connections = 1\n\n[standard.tbt]", "max_connections = 3\n\n[standard.tbt]"
        ),
        "standard.max_connections",
    ),
    (GOOD + "\n[gold]\ntotal_symbols = 1\nmax_connections = 1\n", "gold"),
    ("this is = = not toml", "not valid TOML"),
]


@pytest.mark.parametrize("text, named", BAD)
def test_bad_file_is_refused_naming_the_key(tmp_path, text, named):
    path = _write(tmp_path, text)
    with pytest.raises(FyersLimitsConfigError) as err:
        pl.load_profiles(path)
    assert named in str(err.value)
    assert str(path) in str(err.value)


def test_missing_file_is_refused(tmp_path):
    with pytest.raises(FyersLimitsConfigError, match="missing"):
        pl.load_profiles(tmp_path / "absent.toml")


def test_bad_file_is_not_cached(tmp_path, monkeypatch):
    monkeypatch.setattr(pl, "CONFIG_PATH", tmp_path / "absent.toml")
    with pytest.raises(FyersLimitsConfigError):
        pl.load_profiles()
    monkeypatch.setattr(pl, "CONFIG_PATH", _write(tmp_path, GOOD))
    assert pl.load_profiles()["standard"].total_symbols == 100


# --- the budget ---------------------------------------------------------------


def _fill(budget, n, socket=1, profile=STANDARD, prefix="S"):
    return [budget.admit(socket, f"NSE:{prefix}{i}", profile) for i in range(n)]


def test_the_101st_symbol_is_refused_with_counts():
    budget = pl.SymbolBudget("u")
    assert _fill(budget, 100) == [None] * 100
    refusal = budget.admit(1, "NSE:SBIN", STANDARD)
    assert refusal is not None
    response = refusal.response()
    assert response["code"] == "FYERS_PLAN_LIMIT"
    assert response["status"] == "error"
    assert (response["plan"], response["total_symbols"], response["in_use"]) == (
        "standard",
        100,
        100,
    )
    assert (response["subscribed"], response["lingering"]) == (100, 0)
    message = str(response["message"])
    assert "Standard plan streams at most 100 symbols" in message
    assert "NSE:SBIN was not subscribed" in message
    assert "choose Prime on Broker Configuration" in message


def test_prime_refusal_does_not_suggest_prime():
    profile = PlanProfile("prime", 2, 1, None)
    budget = pl.SymbolBudget("u")
    _fill(budget, 2, profile=profile)
    refusal = budget.admit(1, "NSE:X", profile)
    assert refusal is not None
    assert "Prime plan streams at most 2" in refusal.message
    assert "choose Prime" not in refusal.message


def test_resubscribe_and_second_mode_of_a_held_symbol_are_free():
    budget = pl.SymbolBudget("u")
    _fill(budget, 100)
    assert budget.admit(1, "NSE:S0", STANDARD) is None
    assert budget.admit(1, "NSE:S99", STANDARD) is None
    assert budget.counts() == (100, 100, 0)


def test_let_go_keeps_the_slot_until_the_socket_resets():
    budget = pl.SymbolBudget("u")
    _fill(budget, 100)
    budget.let_go(1, "NSE:S0")
    refusal = budget.admit(1, "NSE:NEW", STANDARD)
    assert refusal is not None
    assert (refusal.used, refusal.active, refusal.lingering) == (100, 99, 1)
    assert "99 subscribed, 1 unsubscribed but still held by Fyers" in refusal.message
    budget.socket_reset(1)
    assert budget.admit(1, "NSE:NEW", STANDARD) is None


def test_a_lingering_symbol_comes_back_free():
    budget = pl.SymbolBudget("u")
    _fill(budget, 100)
    budget.let_go(1, "NSE:S0")
    assert budget.admit(1, "NSE:S0", STANDARD) is None
    assert budget.counts() == (100, 100, 0)


def test_two_connections_of_one_user_share_one_total():
    profile = PlanProfile("standard", 100, 2, None)
    budget = pl.SymbolBudget("u")
    assert _fill(budget, 60, socket=1, profile=profile, prefix="A") == [None] * 60
    results = _fill(budget, 60, socket=2, profile=profile, prefix="B")
    assert results[:40] == [None] * 40
    assert all(r is not None for r in results[40:])


def test_two_users_do_not_share():
    a, b = pl.budget_for("alice"), pl.budget_for("bob")
    assert a is pl.budget_for("alice")
    _fill(a, 100)
    assert b.admit(1, "NSE:S0", STANDARD) is None


def test_more_connections_never_raise_the_total():
    profile = PlanProfile("standard", 100, 3, None)
    budget = pl.SymbolBudget("u")
    admitted = sum(r is None for s in (1, 2, 3) for r in _fill(budget, 50, s, profile, f"C{s}_"))
    assert admitted == 100


def test_a_connection_past_max_connections_is_refused():
    budget = pl.SymbolBudget("u")
    budget.attach(1)
    budget.attach(2)
    refusal = budget.admit(2, "NSE:SBIN", STANDARD)
    assert refusal is not None
    assert refusal.connection_number == 2
    assert "at most 1 connection(s)" in refusal.message
    assert budget.admit(1, "NSE:SBIN", STANDARD) is None


def test_a_closed_connection_gives_its_place_and_symbols_back():
    budget = pl.SymbolBudget("u")
    budget.attach(1)
    _fill(budget, 100, socket=1)
    budget.socket_closed(1)
    assert budget.counts() == (0, 0, 0)
    assert budget.admit(2, "NSE:SBIN", STANDARD) is None


def test_a_plan_change_applies_on_the_next_admit(monkeypatch):
    plan = {"now": "standard"}
    monkeypatch.setattr(rl, "current_plan", lambda: plan["now"])
    budget = pl.SymbolBudget("u")
    assert sum(r is None for r in (budget.admit(1, f"NSE:S{i}") for i in range(101))) == 100
    plan["now"] = "prime"
    assert budget.admit(1, "NSE:S100") is None


def test_a_downgrade_evicts_nothing_and_refuses_new_symbols(monkeypatch):
    plan = {"now": "prime"}
    monkeypatch.setattr(rl, "current_plan", lambda: plan["now"])
    budget = pl.SymbolBudget("u")
    assert all(budget.admit(1, f"NSE:S{i}") is None for i in range(150))
    plan["now"] = "standard"
    assert budget.admit(1, "NSE:S0") is None
    refusal = budget.admit(1, "NSE:NEW")
    assert refusal is not None and refusal.used == 150


def test_release_unsent_gives_the_slot_back():
    budget = pl.SymbolBudget("u")
    budget.admit(1, "NSE:SBIN", STANDARD)
    budget.release_unsent(1, "NSE:SBIN")
    assert budget.counts() == (0, 0, 0)


def test_burst_summary_is_one_line_and_names_the_first_refused():
    budget = pl.SymbolBudget("u")
    _fill(budget, 100)
    refusals = [budget.admit(1, f"NSE:R{i}", STANDARD) for i in range(25)]
    flags = [r.first_in_burst if r is not None else None for r in refusals]
    assert flags == [True] + [False] * 24
    summary = budget.drain_refused()
    assert summary is not None
    assert "\n" not in summary
    assert summary.startswith(
        "Fyers Standard plan: 100 symbols per user. Kept 100 (the first requested), refused 25: NSE:R0, NSE:R1"
    )
    assert summary.endswith("NSE:R19, ... (+5 more)")
    assert budget.drain_refused() is None


def test_concurrent_admits_never_pass_the_total():
    budget = pl.SymbolBudget("u")
    barrier = threading.Barrier(8)
    admitted = []

    def worker(n):
        barrier.wait()
        for i in range(30):
            if budget.admit(n, f"NSE:T{n}_{i}", PlanProfile("standard", 100, 8, None)) is None:
                admitted.append(1)

    threads = [threading.Thread(target=worker, args=(n,)) for n in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(admitted) == 100


# --- the adapter ----------------------------------------------------------------


class _Log(logging.Logger):
    def __init__(self):
        super().__init__("test_fyers_plan_limits")
        self.warnings: list[str] = []

    def warning(self, msg, *a, **k):
        self.warnings.append(str(msg))

    def info(self, *a, **k):
        pass

    debug = error = exception = info


class _FakeFyersAdapter:
    connected = True

    def __init__(self):
        self.quote, self.depth = [], []
        self.subscription_callbacks = {}

    def subscribe_quote(self, symbols, callback):
        self.quote.extend(s["symbol"] for s in symbols)

    def subscribe_depth(self, symbols, callback):
        self.depth.extend(s["symbol"] for s in symbols)

    def disconnect(self, clear_mappings=False):
        pass


class _Outer(FyersWebSocketAdapter):
    def __del__(self):
        pass


@pytest.fixture()
def plan(monkeypatch):
    chosen = {"now": "standard"}
    monkeypatch.setattr(rl, "current_plan", lambda: chosen["now"])
    return chosen


@pytest.fixture()
def outer(plan):
    o = object.__new__(_Outer)
    o.logger = _Log()
    o.lock = threading.Lock()
    o.subscriptions, o.active_callbacks = {}, {}
    o.connected = True
    o.fyers_adapter = _FakeFyersAdapter()
    o.socket = object()
    o.tbt_subscriptions, o.tbt_symbol_to_ticker, o.tbt_ticker_to_symbol = {}, {}, {}
    o.tbt_client = None
    o._hsm_batch_queue, o._hsm_batch_timer = [], None
    o._hsm_batch_lock = threading.Lock()
    o._hsm_callback_registry = {}
    o.HSM_BATCH_DELAY_SEC = 3600
    o._budget = pl.budget_for("u")
    o._budget.attach(id(o))
    yield o
    with o._hsm_batch_lock:
        if o._hsm_batch_timer is not None:
            o._hsm_batch_timer.cancel()


def _flush(o):
    o._hsm_batch_timer.cancel()
    o._flush_hsm_batch()


def test_standard_keeps_the_first_100_of_150_in_request_order(outer):
    results = [outer.subscribe(f"S{i}", "NSE", 2) for i in range(150)]
    assert [r["status"] for r in results[:100]] == ["success"] * 100
    assert all(r["code"] == "FYERS_PLAN_LIMIT" for r in results[100:])
    assert {it["symbol"] for it in outer._hsm_batch_queue} == {f"S{i}" for i in range(100)}
    _flush(outer)
    assert outer.fyers_adapter.quote == [f"S{i}" for i in range(100)]
    # One warning at the first refusal, one summary for the burst.
    assert len(outer.logger.warnings) == 2
    assert "S100 was not subscribed" in outer.logger.warnings[0]
    assert "Kept 100 (the first requested), refused 50" in outer.logger.warnings[1]


def test_an_all_refused_burst_is_still_summarised(outer):
    for i in range(100):
        outer.subscribe(f"S{i}", "NSE", 2)
    _flush(outer)
    outer.logger.warnings.clear()
    assert outer.subscribe("X", "NSE", 1)["code"] == "FYERS_PLAN_LIMIT"
    assert outer._hsm_batch_timer is not None
    _flush(outer)
    assert len(outer.logger.warnings) == 2
    assert "refused 1: NSE:X" in outer.logger.warnings[1]


def test_quote_and_depth_of_one_scrip_count_once(outer):
    for i in range(99):
        outer.subscribe(f"S{i}", "NSE", 2)
    assert outer.subscribe("SBIN", "NSE", 2)["status"] == "success"
    assert outer.subscribe("SBIN", "NSE", 3)["status"] == "success"
    assert outer.subscribe("SBIN", "NSE", 1)["status"] == "success"
    assert outer.subscribe("TCS", "NSE", 2)["code"] == "FYERS_PLAN_LIMIT"


def test_unsubscribed_symbol_lingers_until_the_socket_closes(outer):
    for i in range(100):
        outer.subscribe(f"S{i}", "NSE", 2)
    _flush(outer)
    outer.unsubscribe("S0", "NSE", 2)
    refused = outer.subscribe("NEW", "NSE", 2)
    assert refused["code"] == "FYERS_PLAN_LIMIT"
    assert (refused["subscribed"], refused["lingering"]) == (99, 1)


def test_one_mode_left_keeps_the_symbol_held(outer):
    outer.subscribe("SBIN", "NSE", 2)
    outer.subscribe("SBIN", "NSE", 3)
    outer.unsubscribe("SBIN", "NSE", 3)
    assert outer._budget.counts() == (1, 1, 0)


def test_last_unsubscribe_drops_the_socket_and_frees_every_slot(outer):
    for i in range(100):
        outer.subscribe(f"S{i}", "NSE", 2)
    _flush(outer)
    for i in range(100):
        outer.unsubscribe(f"S{i}", "NSE", 2)
    assert outer._budget.counts() == (0, 0, 0)


def test_disconnect_frees_the_budget(outer, monkeypatch):
    monkeypatch.setattr(outer, "_disconnect_tbt", lambda: None)
    monkeypatch.setattr(outer, "cleanup_zmq", lambda: None)
    for i in range(10):
        outer.subscribe(f"S{i}", "NSE", 2)
    outer.disconnect()
    assert outer._budget.counts() == (0, 0, 0)


def test_tbt_cap_falls_back_to_five_levels(outer, monkeypatch):
    class Tbt:
        def __init__(self):
            self.subscribed = []

        def subscribe(self, tickers, channel="1"):
            self.subscribed.extend(tickers)
            return True

    monkeypatch.setattr(fwa, "get_br_symbol", lambda s, e: f"NSE:{s}-EQ")
    outer.tbt_client = Tbt()
    first = outer.subscribe("SBIN:50", "NSE", 3)
    assert first["status"] == "success" and "actual_depth" not in first
    second = outer.subscribe("TCS:50", "NSE", 3)
    assert second["status"] == "success"
    assert second["actual_depth"] == 5
    assert outer.tbt_client.subscribed == ["NSE:SBIN-EQ"]
    assert any("50-level depth" in w for w in outer.logger.warnings)


def test_tbt_on_prime_allows_five_on_the_connection(outer, plan, monkeypatch):
    class Tbt:
        def subscribe(self, tickers, channel="1"):
            return True

    monkeypatch.setattr(fwa, "get_br_symbol", lambda s, e: f"NSE:{s}-EQ")
    plan["now"] = "prime"
    outer.tbt_client = Tbt()
    depths = [outer.subscribe(f"S{i}:50", "NSE", 3).get("actual_depth") for i in range(6)]
    assert depths == [None] * 5 + [5]


def test_initialize_refuses_to_start_on_a_bad_file(tmp_path, monkeypatch):
    monkeypatch.setattr(pl, "CONFIG_PATH", tmp_path / "absent.toml")
    o = object.__new__(_Outer)
    o.logger = _Log()
    with pytest.raises(FyersLimitsConfigError) as err:
        o.initialize("fyers", "u", {"access_token": "t"})
    assert "Fyers feed did not start" in str(err.value)
    assert "absent.toml" in str(err.value)


# The pool counts one symbol per distinct symbol string, and "<x>" and "<x>:50"
# are two strings for one budget instrument: two pool symbols per instrument,
# so a full plan share of N instruments can fill at most 2N pool symbols.
@pytest.mark.parametrize(
    "plan, limits", [("standard", (201, 1)), ("prime", (10001, 1)), ("gold", (201, 1))]
)
def test_pool_limits_sit_above_what_the_plan_can_fill(monkeypatch, plan, limits):
    monkeypatch.setattr(rl, "current_plan", lambda: plan)
    assert FyersWebSocketAdapter.pool_limits() == limits


def test_pool_ceiling_is_derived_from_the_spellings_and_the_plan_share(monkeypatch):
    profile = PlanProfile("standard", 100, 3, None)
    monkeypatch.setattr(fwa, "current_profile", lambda: profile)
    assert FyersWebSocketAdapter._SPELLINGS_PER_INSTRUMENT == ("", ":50")
    limits = FyersWebSocketAdapter.pool_limits()
    assert limits is not None
    ceiling, connections = limits
    assert connections == 3
    assert ceiling == 2 * 34 + 1
    assert ceiling * connections > 2 * profile.total_symbols
    # The plan's own per-connection limit is unchanged.
    assert profile.per_connection_cap == 34


def test_pool_limits_with_a_bad_file_leaves_the_pool_default(tmp_path, monkeypatch):
    monkeypatch.setattr(pl, "CONFIG_PATH", tmp_path / "absent.toml")
    assert FyersWebSocketAdapter.pool_limits() is None


# --- the broker_factory hook ---------------------------------------------------


class _RecordingPool:
    made: list[dict] = []

    def __init__(self, **kwargs):
        self.kwargs = kwargs
        _RecordingPool.made.append(kwargs)


@pytest.fixture()
def recording_pool(monkeypatch):
    _RecordingPool.made = []
    monkeypatch.setattr(bf, "ConnectionPool", _RecordingPool)
    monkeypatch.setattr(bf, "_POOLED_ADAPTERS", {})
    return _RecordingPool


def test_factory_sizes_the_pool_from_pool_limits(recording_pool):
    class Sized:
        @classmethod
        def pool_limits(cls):
            return 5000, 1

    bf._PooledAdapterWrapper(Sized, "sized")._ensure_pool("u")
    made = recording_pool.made[-1]
    assert (made["max_symbols_per_connection"], made["max_connections"]) == (5000, 1)


def test_factory_uses_env_when_pool_limits_returns_none(recording_pool):
    class Unsized:
        @classmethod
        def pool_limits(cls):
            return None

    bf._PooledAdapterWrapper(Unsized, "unsized")._ensure_pool("u")
    made = recording_pool.made[-1]
    assert made["max_symbols_per_connection"] == bf.MAX_SYMBOLS_PER_WEBSOCKET
    assert made["max_connections"] == bf.MAX_WEBSOCKET_CONNECTIONS


def test_factory_leaves_other_brokers_on_env(recording_pool):
    class Plain:
        pass

    bf._PooledAdapterWrapper(Plain, "zerodha")._ensure_pool("u")
    made = recording_pool.made[-1]
    assert made["max_symbols_per_connection"] == bf.MAX_SYMBOLS_PER_WEBSOCKET
    assert made["max_connections"] == bf.MAX_WEBSOCKET_CONNECTIONS


def test_factory_sizes_the_fyers_pool_from_the_plan(recording_pool, monkeypatch):
    monkeypatch.setattr(rl, "current_plan", lambda: "standard")
    bf._PooledAdapterWrapper(FyersWebSocketAdapter, "fyers")._ensure_pool("u")
    made = recording_pool.made[-1]
    assert (made["max_symbols_per_connection"], made["max_connections"]) == (201, 1)


# --- the real ConnectionPool in front of the adapter ----------------------------


@pytest.fixture()
def pooled(outer, monkeypatch):
    """The real factory and ConnectionPool, with the fake-wired adapter as its connection."""
    monkeypatch.setattr(bf, "_POOLED_ADAPTERS", {})
    pool = bf._PooledAdapterWrapper(FyersWebSocketAdapter, "fyers")._ensure_pool("u")
    pool.adapters = [outer]
    pool.adapter_symbol_counts = [0]
    pool.initialized = pool.connected = True
    return pool


def _assert_plan_refusal(result):
    assert result["status"] == "error"
    assert result["code"] == "FYERS_PLAN_LIMIT", result
    assert "Maximum capacity reached" not in result["message"]
    assert "Standard plan streams at most 100 symbols" in result["message"]


def test_through_the_pool_standard_keeps_100_of_150_and_refuses_with_the_plan(pooled):
    results = [pooled.subscribe(f"S{i}", "NSE", 2) for i in range(150)]
    assert [r["status"] for r in results[:100]] == ["success"] * 100
    for result in results[100:]:
        _assert_plan_refusal(result)
    assert (results[100]["in_use"], results[100]["subscribed"]) == (100, 100)
    assert sum(pooled.adapter_symbol_counts) == 100


def test_through_the_pool_quote_and_50_level_depth_never_let_the_pool_refuse_first(
    pooled, outer, monkeypatch
):
    class Tbt:
        def subscribe(self, tickers, channel="1"):
            return True

    monkeypatch.setattr(fwa, "get_br_symbol", lambda s, e: f"NSE:{s}-EQ")
    outer.tbt_client = Tbt()
    for i in range(100):
        assert pooled.subscribe(f"S{i}", "NSE", 2)["status"] == "success"
        assert pooled.subscribe(f"S{i}:50", "NSE", 3)["status"] == "success"
    # Two pool symbols per instrument, one budget instrument each.
    assert sum(pooled.adapter_symbol_counts) == 200
    assert outer._budget.counts() == (100, 100, 0)
    _assert_plan_refusal(pooled.subscribe("NEW", "NSE", 2))
    _assert_plan_refusal(pooled.subscribe("NEW:50", "NSE", 3))
