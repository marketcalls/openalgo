"""An order mode OpenAlgo cannot read refuses every API order instead of sending it.

Semi-Auto mode holds each order from an API key in the Action Center until the
trader approves it. A database error, a locked SQLite file, a missing API key
row or a stored value that is neither mode therefore cannot be read as Auto:
the trader may have asked to approve every order. Each order path below meets
a mode read that fails and must refuse with the reason, without reaching the
call that sends to the broker. Semi-Auto still queues or blocks, and Auto still
sends.

The broker is never reached: each path's sending call is replaced by a fake
that records the call, and the account lives in a temporary database.
"""

import ast
import os
import sqlite3
import threading
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import scoped_session, sessionmaker
from sqlalchemy.pool import NullPool

import database.action_center_db as action_center_db
import database.auth_db as auth_db
import database.settings_db as settings_db

# The app loads restx_api before the order services, and importing an order
# service first meets their import cycle half initialised.
import restx_api  # noqa: F401, I001
import services.analyzer_service as analyzer_service
import services.basket_order_service as basket_order_service
import services.cancel_all_order_service as cancel_all_order_service
import services.cancel_gtt_order_service as cancel_gtt_order_service
import services.cancel_order_service as cancel_order_service
import services.close_position_service as close_position_service
import services.modify_gtt_order_service as modify_gtt_order_service
import services.modify_order_service as modify_order_service
import services.options_multiorder_service as options_multiorder_service
import services.order_router_service as order_router_service
import services.place_gtt_order_service as place_gtt_order_service
import services.place_options_order_service as place_options_order_service
import services.place_order_service as place_order_service
import services.place_smart_order_service as place_smart_order_service
import services.split_order_service as split_order_service
from utils.event_bus import Event, bus

USER = "mode-trader"
KEY = "mode-fails-closed-api-key"

UNREADABLE = (
    "OpenAlgo could not read whether this account needs your approval for orders, "
    "so nothing was sent. Try again in a moment."
)
UNREADABLE_TOGGLE = (
    "OpenAlgo could not read whether this account needs your approval for orders, "
    "so analyzer mode was not changed. Try again in a moment."
)
QUEUED = "Order queued for approval in Action Center"
INVALID_KEY = "Invalid openalgo apikey"

ORDER = {
    "strategy": "mode-test",
    "exchange": "NSE",
    "symbol": "SBIN",
    "action": "BUY",
    "quantity": "1",
    "pricetype": "MARKET",
    "product": "MIS",
    "price": "0",
    "trigger_price": "0",
    "disclosed_quantity": "0",
}
OPTION_ORDER = {
    "strategy": "mode-test",
    "underlying": "NIFTY",
    "exchange": "NSE_INDEX",
    "expiry_date": "30DEC26",
    "offset": "ATM",
    "option_type": "CE",
    "action": "BUY",
    "quantity": "75",
    "pricetype": "MARKET",
    "product": "MIS",
}
OPTION_LEG = {"offset": "ATM", "option_type": "CE", "action": "BUY", "quantity": 75}
GTT = {
    "strategy": "mode-test",
    "symbol": "SBIN",
    "exchange": "NSE",
    "trigger_type": "SINGLE",
    "legs": [{"action": "BUY", "trigger_price": 500, "price": 500, "quantity": 1}],
}


@dataclass(frozen=True)
class OrderPath:
    """One API-key order path: how to call it and the call that sends to the broker."""

    name: str
    module: object
    send: str
    call: Callable[[], tuple]
    semi_auto: str | None = None
    unreadable: str = UNREADABLE


QUEUEING = [
    OrderPath(
        "placeorder",
        place_order_service,
        "place_order_with_auth",
        lambda: place_order_service.place_order(dict(ORDER), api_key=KEY),
    ),
    OrderPath(
        "smartorder",
        place_smart_order_service,
        "place_smart_order_with_auth",
        lambda: place_smart_order_service.place_smart_order(
            dict(ORDER, position_size="1"), api_key=KEY
        ),
    ),
    OrderPath(
        "basketorder",
        basket_order_service,
        "process_basket_order_with_auth",
        lambda: basket_order_service.place_basket_order(
            {"strategy": "mode-test", "orders": [dict(ORDER)]}, api_key=KEY
        ),
    ),
    OrderPath(
        "splitorder",
        split_order_service,
        "split_order_with_auth",
        lambda: split_order_service.split_order(
            dict(ORDER, quantity="10", splitsize="5"), api_key=KEY
        ),
    ),
    OrderPath(
        "optionsorder",
        place_options_order_service,
        "place_order",
        lambda: place_options_order_service.place_options_order(dict(OPTION_ORDER), api_key=KEY),
    ),
    OrderPath(
        "optionsmultiorder",
        options_multiorder_service,
        "process_multiorder_with_auth",
        lambda: options_multiorder_service.place_options_multiorder(
            {
                "strategy": "mode-test",
                "underlying": "NIFTY",
                "exchange": "NSE_INDEX",
                "legs": [dict(OPTION_LEG)],
            },
            api_key=KEY,
        ),
    ),
    OrderPath(
        "placegttorder",
        place_gtt_order_service,
        "place_gtt_order_with_auth",
        lambda: place_gtt_order_service.place_gtt_order(dict(GTT), api_key=KEY),
    ),
]

BLOCKED = [
    OrderPath(
        "cancelorder",
        cancel_order_service,
        "cancel_order_with_auth",
        lambda: cancel_order_service.cancel_order("1001", api_key=KEY),
        semi_auto=(
            "Cancel order operation is not allowed in Semi-Auto mode. "
            "Please switch to Auto mode to cancel orders."
        ),
    ),
    OrderPath(
        "cancelallorder",
        cancel_all_order_service,
        "cancel_all_orders_with_auth",
        lambda: cancel_all_order_service.cancel_all_orders({"strategy": "mode-test"}, api_key=KEY),
        semi_auto=(
            "Cancel all orders operation is not allowed in Semi-Auto mode. "
            "Please switch to Auto mode to cancel orders."
        ),
    ),
    OrderPath(
        "modifyorder",
        modify_order_service,
        "modify_order_with_auth",
        lambda: modify_order_service.modify_order(
            dict(ORDER, orderid="1001", price="501"), api_key=KEY
        ),
        semi_auto=(
            "Modify order operation is not allowed in Semi-Auto mode. "
            "Please switch to Auto mode to modify orders."
        ),
    ),
    OrderPath(
        "closeposition",
        close_position_service,
        "close_position_with_auth",
        lambda: close_position_service.close_position(
            {"strategy": "mode-test", "symbol": "SBIN", "exchange": "NSE", "product": "MIS"},
            api_key=KEY,
        ),
        semi_auto=(
            "Close position operation is not allowed in Semi-Auto mode. "
            "Please switch to Auto mode to close positions."
        ),
    ),
    OrderPath(
        "cancelgttorder",
        cancel_gtt_order_service,
        "cancel_gtt_order_with_auth",
        lambda: cancel_gtt_order_service.cancel_gtt_order("T1001", api_key=KEY),
        semi_auto="Cancel GTT order is not allowed in Semi-Auto mode. Switch to Auto mode.",
    ),
    OrderPath(
        "modifygttorder",
        modify_gtt_order_service,
        "modify_gtt_order_with_auth",
        lambda: modify_gtt_order_service.modify_gtt_order(
            dict(GTT, trigger_id="T1001"), api_key=KEY
        ),
        semi_auto="Modify GTT order is not allowed in Semi-Auto mode. Switch to Auto mode.",
    ),
]

ANALYZER_TOGGLE = OrderPath(
    "analyzertoggle",
    analyzer_service,
    "toggle_analyzer_mode_with_auth",
    lambda: analyzer_service.toggle_analyzer_mode({"mode": True}, api_key=KEY),
    semi_auto=(
        "Analyzer mode cannot be switched through the API while Semi-Auto mode is on. "
        "Switch it yourself from the top bar in OpenAlgo."
    ),
    unreadable=UNREADABLE_TOGGLE,
)

EVERY_PATH = [*QUEUEING, *BLOCKED, ANALYZER_TOGGLE]
SERVICE_MODULES = {path.module for path in EVERY_PATH}


def _path_id(path):
    return path.name


def _mode_name(mode):
    return getattr(mode, "value", mode)


@pytest.fixture(autouse=True)
def account(tmp_path, monkeypatch):
    """One account with an API key in Auto mode, in a temporary database."""
    engine = create_engine(
        f"sqlite:///{tmp_path / 'openalgo.db'}",
        poolclass=NullPool,
        connect_args={"check_same_thread": False},
    )
    action_center_session = scoped_session(
        sessionmaker(autocommit=False, autoflush=False, bind=engine)
    )
    auth_session = scoped_session(sessionmaker(autocommit=False, autoflush=False, bind=engine))
    action_center_query = action_center_db.Base.__dict__["query"]
    auth_query = auth_db.Base.__dict__["query"]
    monkeypatch.setattr(action_center_db, "engine", engine)
    monkeypatch.setattr(action_center_db, "db_session", action_center_session)
    monkeypatch.setattr(auth_db, "engine", engine)
    monkeypatch.setattr(auth_db, "db_session", auth_session)
    action_center_db.Base.query = action_center_session.query_property()
    auth_db.Base.query = auth_session.query_property()
    action_center_db.Base.metadata.create_all(bind=engine)
    auth_db.Base.metadata.create_all(bind=engine)
    for cache in (
        auth_db.order_mode_cache,
        auth_db.verified_api_key_cache,
        auth_db.invalid_api_key_cache,
    ):
        cache.clear()

    auth_db.upsert_api_key(USER, KEY)
    assert auth_db.verify_api_key(KEY) == USER
    try:
        yield
    finally:
        action_center_session.remove()
        auth_session.remove()
        engine.dispose()
        action_center_db.Base.query = action_center_query
        auth_db.Base.query = auth_query
        for cache in (
            auth_db.order_mode_cache,
            auth_db.verified_api_key_cache,
            auth_db.invalid_api_key_cache,
        ):
            cache.clear()


@pytest.fixture(autouse=True)
def live_session(monkeypatch):
    """Live mode with a broker session, and no Socket.IO or option chain lookups."""
    monkeypatch.setattr(settings_db, "get_analyze_mode", lambda: False)
    for module in SERVICE_MODULES:
        monkeypatch.setattr(module, "get_analyze_mode", lambda: False, raising=False)
        monkeypatch.setattr(
            module,
            "get_auth_token_broker",
            lambda *_args, **_kwargs: ("broker-token", "fakebroker"),
            raising=False,
        )
    monkeypatch.setattr(order_router_service, "emit_from_any_thread", lambda *_a, **_k: None)
    monkeypatch.setattr(
        place_options_order_service,
        "get_option_symbol",
        lambda **_kwargs: (
            True,
            {"symbol": "NIFTY30DEC2626000CE", "exchange": "NFO", "underlying_ltp": 26000.0},
            200,
        ),
    )


@pytest.fixture
def events(monkeypatch):
    published: list[Event] = []
    monkeypatch.setattr(bus, "publish", published.append)
    return published


@pytest.fixture
def sends(monkeypatch):
    """Every path's sending call, faked: each call is recorded and answered as accepted."""
    sent = []

    def fake_send_for(path):
        def fake_send(*args, **kwargs):
            sent.append((path.name, args, kwargs))
            return True, {"status": "success", "orderid": "B1001"}, 200

        return fake_send

    for path in EVERY_PATH:
        monkeypatch.setattr(path.module, path.send, fake_send_for(path))
    return sent


def _fail_mode_reads(monkeypatch):
    """Every ApiKeys query raises as SQLite does while another writer holds the lock."""

    def locked(*_args, **_kwargs):
        raise OperationalError(
            "SELECT api_keys.order_mode FROM api_keys",
            {},
            sqlite3.OperationalError("database is locked"),
        )

    class LockedQuery:
        filter_by = staticmethod(locked)
        all = staticmethod(locked)

    monkeypatch.setattr(auth_db.ApiKeys, "query", LockedQuery())


def _switch_mode(mode):
    """Switch the account's mode; the switch clears the verified-key cache, so check the key again."""
    assert auth_db.update_order_mode(USER, mode) is True
    assert auth_db.verify_api_key(KEY) == USER


def _store_raw_mode(value):
    row = auth_db.ApiKeys.query.filter_by(user_id=USER).first()
    row.order_mode = value
    auth_db.db_session.commit()
    auth_db.order_mode_cache.clear()


@pytest.mark.parametrize("path", EVERY_PATH, ids=_path_id)
def test_an_unreadable_order_mode_refuses_and_sends_nothing(path, monkeypatch, sends, events):
    _fail_mode_reads(monkeypatch)

    result = path.call()

    assert result == (False, {"status": "error", "message": path.unreadable}, 503)
    assert sends == []
    monkeypatch.undo()
    assert action_center_db.get_pending_count(USER) == 0


@pytest.mark.parametrize("path", BLOCKED, ids=_path_id)
def test_an_unreadable_order_mode_reaches_the_order_log_of_a_blocked_action(
    path, monkeypatch, sends, events
):
    _fail_mode_reads(monkeypatch)

    path.call()

    assert [event.response_data for event in events] == [{"status": "error", "message": UNREADABLE}]


def test_a_failed_mode_read_is_not_cached_and_the_next_read_finds_semi_auto(monkeypatch):
    _switch_mode("semi_auto")
    with monkeypatch.context() as locked:
        _fail_mode_reads(locked)
        assert _mode_name(auth_db.get_order_mode(USER)) == "unknown"
        assert auth_db.order_mode_cache.get(USER) is None

    assert _mode_name(auth_db.get_order_mode(USER)) == "semi_auto"


def test_an_order_sent_after_the_database_recovers_waits_for_approval(monkeypatch, sends):
    _switch_mode("semi_auto")
    with monkeypatch.context() as locked:
        _fail_mode_reads(locked)
        refused = place_order_service.place_order(dict(ORDER), api_key=KEY)

    queued = place_order_service.place_order(dict(ORDER), api_key=KEY)

    assert refused == (False, {"status": "error", "message": UNREADABLE}, 503)
    assert queued[0] is True
    assert queued[1]["message"] == QUEUED
    assert sends == []
    assert action_center_db.get_pending_count(USER) == 1


@pytest.mark.parametrize("stored", [None, "", "SEMI_AUTO", "manual", "unknown"])
def test_a_stored_mode_that_is_neither_refuses_and_is_not_cached(stored, sends):
    _store_raw_mode(stored)

    result = place_order_service.place_order(dict(ORDER), api_key=KEY)

    assert result == (False, {"status": "error", "message": UNREADABLE}, 503)
    assert sends == []
    assert auth_db.order_mode_cache.get(USER) is None


def test_a_verified_key_whose_row_is_gone_is_refused(sends):
    # The verified-key cache vouches for a key for hours, so an order can
    # arrive after its row has been deleted by hand or a restore.
    auth_db.ApiKeys.query.filter_by(user_id=USER).delete()
    auth_db.db_session.commit()
    assert auth_db.verify_api_key(KEY) == USER

    result = place_order_service.place_order(dict(ORDER), api_key=KEY)

    assert result == (False, {"status": "error", "message": UNREADABLE}, 503)
    assert sends == []


@pytest.mark.parametrize("path", [QUEUEING[0], BLOCKED[0]], ids=_path_id)
def test_a_key_that_could_not_be_checked_is_refused_before_anything_is_sent(
    path, monkeypatch, sends, events
):
    # verify_api_key answers None both for a wrong key and for a read that
    # failed; the broker token read after it may then succeed.
    auth_db.verified_api_key_cache.clear()
    _fail_mode_reads(monkeypatch)

    result = path.call()

    assert result == (False, {"status": "error", "message": INVALID_KEY}, 403)
    assert sends == []
    assert events == []


@pytest.mark.parametrize("path", QUEUEING, ids=_path_id)
def test_semi_auto_still_queues_the_order(path, sends):
    _switch_mode("semi_auto")

    ok, body, status = path.call()

    assert (ok, status) == (True, 200)
    assert body["message"] == QUEUED
    assert sends == []
    assert action_center_db.get_pending_count(USER) == 1


@pytest.mark.parametrize("path", BLOCKED, ids=_path_id)
def test_semi_auto_still_blocks_the_action(path, sends, events):
    _switch_mode("semi_auto")

    result = path.call()

    assert result == (False, {"status": "error", "message": path.semi_auto}, 403)
    assert sends == []
    assert [event.response_data for event in events] == [
        {"status": "error", "message": path.semi_auto}
    ]


@pytest.mark.parametrize("path", EVERY_PATH, ids=_path_id)
def test_auto_still_sends(path, sends):
    ok, _body, status = path.call()

    assert (ok, status) == (True, 200)
    assert [name for name, _args, _kwargs in sends] == [path.name]
    assert action_center_db.get_pending_count(USER) == 0


def test_semi_auto_refuses_the_analyzer_switch_from_an_api_key(sends):
    """The mode is found by the user the key belongs to: a lookup by the key itself finds no row."""
    _switch_mode("semi_auto")

    result = ANALYZER_TOGGLE.call()

    assert result == (False, {"status": "error", "message": ANALYZER_TOGGLE.semi_auto}, 403)
    assert sends == []


def test_in_sandbox_mode_an_unreadable_mode_still_refuses_a_new_order(monkeypatch, sends):
    monkeypatch.setattr(settings_db, "get_analyze_mode", lambda: True)
    monkeypatch.setattr(place_order_service, "get_analyze_mode", lambda: True)
    _fail_mode_reads(monkeypatch)

    result = place_order_service.place_order(dict(ORDER), api_key=KEY)

    assert result == (False, {"status": "error", "message": UNREADABLE}, 503)
    assert sends == []


def test_in_sandbox_mode_a_cancel_does_not_read_the_mode(monkeypatch, sends):
    monkeypatch.setattr(settings_db, "get_analyze_mode", lambda: True)
    monkeypatch.setattr(cancel_order_service, "get_analyze_mode", lambda: True)
    _fail_mode_reads(monkeypatch)

    ok, _body, status = cancel_order_service.cancel_order("1001", api_key=KEY)

    assert (ok, status) == (True, 200)
    assert [name for name, _args, _kwargs in sends] == ["cancelorder"]


@pytest.fixture
def scalping_monitor(monkeypatch):
    """The scalping stop monitor in Live mode, with its feed, updates and stop table faked."""
    import database.scalping_db as scalping_db
    import services.scalping_risk_monitor_service as scalping_monitor_service

    monitor = scalping_monitor_service.ScalpingRiskMonitor()
    monkeypatch.setattr(monitor, "_states", {})
    monkeypatch.setattr(monitor, "_exit_inflight", set())
    monkeypatch.setattr(monitor, "_last_exit_attempt", {})
    monkeypatch.setattr(monitor, "_last_persist", {})
    monkeypatch.setattr(scalping_monitor_service, "EXIT_RETRY_COOLDOWN_SEC", 0.0)
    monkeypatch.setattr(monitor, "_mode", lambda: "live")
    monkeypatch.setattr(monitor, "_resolve_auth", lambda: (KEY, None, None))
    monkeypatch.setattr(monitor, "_live_net_qty", lambda *_args: 1)
    monkeypatch.setattr(monitor, "_unsubscribe", lambda _symbols: None)
    monkeypatch.setattr(monitor, "_emit_update", lambda *_args, **_kwargs: None)
    deleted = []
    monkeypatch.setattr(
        scalping_db, "delete_sl_state", lambda *args, **kwargs: deleted.append(args)
    )
    exit_done = threading.Event()
    exit_worker = monitor._exit_worker

    def signalling_exit_worker(*args):
        try:
            exit_worker(*args)
        finally:
            exit_done.set()

    monkeypatch.setattr(monitor, "_exit_worker", signalling_exit_worker)
    key = scalping_monitor_service._slkey("SBIN", "NSE", "MIS")
    monitor._states[key] = {
        "symbol": "SBIN",
        "exchange": "NSE",
        "product": "MIS",
        "mode": "live",
        "side": "BUY",
        "entry_price": 500.0,
        "current_sl": 490.0,
        "initial_sl": 490.0,
        "target": 0.0,
        "trailing_enabled": False,
        "trailing_step": 0.0,
        "highest_price": 500.0,
        "lowest_price": 500.0,
    }
    return SimpleNamespace(monitor=monitor, key=key, deleted=deleted, exit_done=exit_done)


STOP_BREACHING_TICK = {
    "type": "market_data",
    "symbol": "SBIN",
    "exchange": "NSE",
    "mode": "LTP",
    "data": {"ltp": 489.0},
}


def test_a_stop_loss_exit_refused_for_an_unreadable_mode_keeps_the_stop_for_the_next_tick(
    scalping_monitor, monkeypatch, sends
):
    """A refused exit leaves the position open, so its stop stays and fires on the next tick."""
    with monkeypatch.context() as locked:
        _fail_mode_reads(locked)
        scalping_monitor.monitor._on_tick(dict(STOP_BREACHING_TICK))
        assert scalping_monitor.exit_done.wait(10)

    assert sends == []
    assert scalping_monitor.key in scalping_monitor.monitor._states
    assert scalping_monitor.deleted == []

    scalping_monitor.exit_done.clear()
    scalping_monitor.monitor._on_tick(dict(STOP_BREACHING_TICK))
    assert scalping_monitor.exit_done.wait(10)

    assert [name for name, _args, _kwargs in sends] == ["placeorder"]
    assert scalping_monitor.key not in scalping_monitor.monitor._states
    assert scalping_monitor.deleted == [("SBIN", "NSE", "MIS")]


REPO = Path(__file__).resolve().parent.parent
NOT_APPLICATION_CODE = {".git", ".venv", "node_modules", "frontend", "test", "docs", "db", "log"}
MODE_READERS = {
    "evals/cache/accounts.py": "empties the mode cache so a cache eval case starts cold, and sends no order",
    "evals/cache/events.py": "checks that a mode switch reaches the next mode read, and sends no order",
    "evals/cache/performance.py": "times the mode read on the cache eval's replay of order requests, and sends no order",
    "evals/cache/stale_fill.py": "stages a mode read across a mode switch to prove the cache is not refilled stale, and sends no order",
    "database/auth_db.py": "defines get_order_mode and owns its cache",
    "services/order_router_service.py": "the helper every order path reads the mode through",
    "blueprints/apikey.py": "shows the mode on the API Key page and sends no order",
    "evals/security/identity.py": "checks that a request of one account left another account's mode unchanged, and sends no order",
}


def _application_sources():
    for directory, subdirectories, files in os.walk(REPO):
        if directory == str(REPO):
            subdirectories[:] = [d for d in subdirectories if d not in NOT_APPLICATION_CODE]
        subdirectories[:] = [d for d in subdirectories if d != "__pycache__"]
        for name in files:
            if name.endswith(".py"):
                yield Path(directory, name)


def _reads_the_mode(tree):
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and node.id == "get_order_mode":
            return True
        if isinstance(node, ast.Attribute) and node.attr in {"get_order_mode", "order_mode_cache"}:
            return True
        if isinstance(node, ast.alias) and node.name in {"get_order_mode", "order_mode_cache"}:
            return True
        if isinstance(node, ast.FunctionDef) and node.name == "get_order_mode":
            return True
    return False


def _reads_the_column(tree):
    return any(
        isinstance(node, ast.Attribute) and node.attr == "order_mode" for node in ast.walk(tree)
    )


def _parsed_sources_naming_the_mode():
    for path in _application_sources():
        source = path.read_text(encoding="utf-8")
        if "order_mode" in source:
            relative = path.relative_to(REPO).as_posix()
            yield relative, ast.parse(source, filename=relative)


def _mode_read_keys(tree):
    """Each get_order_mode call's argument, and what its function assigned to it."""
    keys = []
    for function in ast.walk(tree):
        if not isinstance(function, ast.FunctionDef):
            continue
        assigned = {
            node.targets[0].id: ast.unparse(node.value)
            for node in ast.walk(function)
            if isinstance(node, ast.Assign)
            and len(node.targets) == 1
            and isinstance(node.targets[0], ast.Name)
        }
        for node in ast.walk(function):
            if isinstance(node, ast.Call) and ast.unparse(node.func).endswith("get_order_mode"):
                argument = ast.unparse(node.args[0]) if node.args else ""
                keys.append((argument, assigned.get(argument)))
    return keys


def test_only_the_order_router_reads_the_order_mode():
    """No order path reads the mode its own way, where a failed read could pass for Auto."""
    mode_readers = set()
    column_readers = set()
    for relative, tree in _parsed_sources_naming_the_mode():
        if _reads_the_mode(tree):
            mode_readers.add(relative)
        if _reads_the_column(tree):
            column_readers.add(relative)

    assert mode_readers == set(MODE_READERS), (
        "Read the order mode through services.order_router_service "
        "(hold_for_approval or refuse_unless_auto), never with get_order_mode: "
        "the helper refuses a mode it cannot read."
    )
    assert column_readers == {"database/auth_db.py"}


def test_every_mode_read_is_keyed_by_the_user():
    """The mode is found by the user the API key or the session names, never by the key."""
    keys = {}
    for relative, tree in _parsed_sources_naming_the_mode():
        reads = _mode_read_keys(tree)
        if reads:
            keys[relative] = reads

    assert keys == {
        "evals/cache/events.py": [("account.name", None)],
        "evals/cache/performance.py": [("name", None)],
        "services/order_router_service.py": [("user_id", "verify_api_key(api_key)")],
        "blueprints/apikey.py": [("login_username", "session['user']")],
        "evals/security/identity.py": [("OTHER", None)],
    }
