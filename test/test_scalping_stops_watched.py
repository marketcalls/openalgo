"""Every stop the Scalping page shows is watched: after a switch of the trading
mode, when the price feed comes late, and when another part of the app
unsubscribes its symbol. The monitor, the settings and the stop table are real;
the feed and the exit order are fakes.
"""

import json
import threading
import time
from contextlib import contextmanager
from types import SimpleNamespace

import pytest
from flask import Flask
from sqlalchemy import event
from sqlalchemy.exc import OperationalError
from websockets.sync.server import serve

import extensions
import services.analyzer_service as analyzer
import services.scalping_risk_monitor_service as mod
import services.telegram_bot_service as telegram
import services.websocket_client as websocket_client
from database import auth_db, scalping_db, settings_db, token_db, user_db
from services.scalping_exit import StopExit
from utils import broker_keys, stream_registry
from utils.constants import INVALID_API_KEY
from utils.order_outcome import OrderOutcome, Outcome

LIVE = "NIFTY29DEC2626000CE"
SANDBOX = "NIFTY29DEC2626000PE"
real_get_websocket_client = websocket_client.get_websocket_client


class Feed:
    """The one connection that every part of the app shares."""

    connected = alive = True
    api_key = "key"

    def __init__(self):
        self.callbacks = {}
        self.symbols = set()
        self.asked = []
        self.error = None
        self.refuses = set()
        self.while_asked = lambda: None

    def register_callback(self, kind, callback):
        self.callbacks.setdefault(kind, []).append(callback)

    def unregister_callback(self, kind, callback):
        self.callbacks[kind].remove(callback)

    def has_callback(self, kind, callback):
        return callback in self.callbacks.get(kind, ())

    def subscribe(self, symbols, mode="LTP"):
        names = {s["symbol"] for s in symbols}
        self.asked.append(names)
        if self.error:
            return {"status": "error", "message": self.error}
        self.symbols |= names - self.refuses
        self.while_asked()
        return {
            "status": "partial" if names & self.refuses else "success",
            "subscriptions": [
                {**s, "status": "error" if s["symbol"] in self.refuses else "success"}
                for s in symbols
            ],
        }

    def unsubscribe(self, symbols, mode="LTP"):
        self.symbols -= {s["symbol"] for s in symbols}
        done = [{**s, "mode": mode, "status": "success"} for s in symbols]
        for callback in self.callbacks.get("unsubscribe", ()):
            callback({"type": "unsubscribe", "status": "success", "successful": done})
        return {"status": "success", "successful": done}


class Desk:
    """A running monitor with its feed, and the trader's side of it."""

    def __init__(self, monitor):
        self.monitor = monitor
        self.feed = Feed()
        self.is_feed_there = True
        self.connects = 0
        self.exits = []

    def connect(self, _api_key):
        self.connects += 1
        if not self.is_feed_there:
            raise ConnectionError("not logged in")
        return self.feed

    def start(self):
        self.monitor.start()
        self.settle()

    def settle(self):
        wait_for(lambda: self.monitor._sync_thread is None)

    def switch(self, analyze):
        analyzer.apply_analyze_mode(analyze, with_scheduler=False, catchup=False)

    def save(self, symbol, mode, level=90.0, **fields):
        stop = {
            "symbol": symbol,
            "exchange": "NFO",
            "product": "NRML",
            "mode": mode,
            "side": "BUY",
            "entry_price": 100.0,
            "quantity": 75,
            "initial_sl": level,
            "current_sl": level,
            "highest_price": 100.0,
            "trailing_enabled": True,
            "trailing_step": 1.0,
            **fields,
        }
        assert scalping_db.upsert_sl_state(stop)

    def remove(self, symbol, mode):
        assert scalping_db.delete_sl_state(symbol, "NFO", "NRML", mode=mode)
        self.monitor.request_sync()

    def tick(self, symbol, price):
        data = {"type": "market_data", "symbol": symbol, "exchange": "NFO", "data": {"ltp": price}}
        self.monitor._on_tick(data)

    def exits_at(self, symbol, price):
        """Whether a tick at this price, if the feed delivers it, starts an exit."""
        before = len(self.exits)
        if symbol in self.feed.symbols:
            self.tick(symbol, price)
        time.sleep(0.05)
        return len(self.exits) > before

    def stop_of(self, symbol):
        return self.monitor._states[key_of(symbol)]


def key_of(symbol):
    return mod._slkey(symbol, "NFO", "NRML")


def stop_at(level):
    return {
        "symbol": LIVE,
        "exchange": "NFO",
        "product": "NRML",
        "side": "BUY",
        "entry_price": 100.0,
        "current_sl": level,
        "is_active": True,
    }


def sold_one_of_two(desk, symbol, mode):
    """An exit of 3600 that is tried again, with one of its two orders filled."""
    answers = [OrderOutcome(1800, Outcome.ACCEPTED), OrderOutcome(1800, Outcome.REFUSED)]
    unfinished = StopExit("SELL").settle(answers, time.monotonic())
    desk.monitor._exits[key_of(symbol), mode] = unfinished
    desk.monitor._last_exit_attempt[key_of(symbol)] = time.monotonic()
    return unfinished


def client_of(name):
    """A browser on one route of the Scalping page, signed in."""
    from blueprints import scalping

    app = Flask(__name__)
    app.register_blueprint(scalping.scalping_bp)
    app.view_functions[f"scalping_bp.{name}"] = getattr(scalping, name).__wrapped__
    return app.test_client()


@contextmanager
def no_database_after_a_commit():
    """What this thread asks the stop table once it has committed fails. Yields what it asked."""
    asked, commits, here = [], [], threading.get_ident()

    def committed(_connection):
        if threading.get_ident() == here:
            commits.append(True)

    def ask(_connection, _cursor, statement, *_):
        if commits and threading.get_ident() == here:
            asked.append(statement)
            raise OperationalError(statement, {}, Exception("database is locked"))

    event.listen(scalping_db.engine, "commit", committed)
    event.listen(scalping_db.engine, "before_cursor_execute", ask)
    try:
        yield asked
    finally:
        event.remove(scalping_db.engine, "commit", committed)
        event.remove(scalping_db.engine, "before_cursor_execute", ask)
    assert commits


def wait_for(is_met, seconds=5.0):
    end = time.monotonic() + seconds
    while not is_met():
        assert time.monotonic() < end, "it did not happen in time"
        time.sleep(0.01)


def told(caplog):
    return [r.getMessage() for r in caplog.records if r.name == mod.logger.name]


class NoWait:
    """Stands in for the monitor's event: every wait is over at once and is written down."""

    def __init__(self, before_wait=lambda count: None):
        self.waits = []
        self.before_wait = before_wait

    def set(self):
        pass

    def clear(self):
        pass

    def wait(self, seconds):
        self.waits.append(seconds)
        self.before_wait(len(self.waits))
        return False


def _empty_tables():
    scalping_db.db_session.query(scalping_db.ScalpingSLState).delete()
    scalping_db.db_session.commit()
    settings_db.Settings.query.delete()
    settings_db.db_session.commit()
    settings_db._settings_cache.invalidate("analyze_mode")


@pytest.fixture
def desk(monkeypatch):
    settings_db.Base.metadata.create_all(settings_db.engine)
    scalping_db.Base.metadata.create_all(scalping_db.engine)
    _empty_tables()
    monkeypatch.setattr(settings_db, "_mode_listeners", [])
    monkeypatch.setattr(analyzer, "_reconcile_sandbox", lambda *a, **k: None)
    monkeypatch.setattr(extensions.socketio, "emit", lambda *a, **k: None)
    monkeypatch.setattr(broker_keys, "is_logged_out", lambda: False)
    monkeypatch.setattr(mod, "FEED_WAITS_SEC", (0.05,))
    monkeypatch.setattr(mod, "CHANGED_LOOK_SEC", 0.05)

    monitor = object.__new__(mod.ScalpingRiskMonitor)
    monitor._init_once()
    monkeypatch.setattr(mod, "scalping_risk_monitor", monitor)
    desk = Desk(monitor)
    monkeypatch.setattr(monitor, "_resolve_api_key", lambda: "key")
    monkeypatch.setattr(monitor, "_exit_worker", lambda key, *rest: desk.exits.append(key))
    monkeypatch.setattr(websocket_client, "get_websocket_client", desk.connect)
    desk.switch(False)
    yield desk
    monitor.stop()
    desk.settle()
    _empty_tables()


# --- a switch of the trading mode


@pytest.mark.parametrize(
    "switch",
    [
        lambda analyze: analyzer.apply_analyze_mode(analyze, with_scheduler=False, catchup=False),
        telegram._write_analyze_mode_only,
    ],
    ids=["page, API and agent", "Telegram"],
)
def test_a_switch_brings_the_stops_of_the_new_mode(desk, switch):
    desk.save(LIVE, "live")
    desk.save(SANDBOX, "analyze")
    switch(True)
    desk.start()
    assert desk.feed.symbols == {SANDBOX}

    switch(False)
    desk.settle()

    assert not desk.exits_at(SANDBOX, 80.0)
    assert desk.exits_at(LIVE, 80.0)


def test_many_quick_switches_end_with_the_stops_of_the_last_mode(desk):
    desk.save(LIVE, "live")
    desk.save(SANDBOX, "analyze")
    desk.start()
    for analyze in [True, False] * 10:
        desk.switch(analyze)
    desk.settle()

    assert desk.exits_at(LIVE, 80.0)
    assert not desk.exits_at(SANDBOX, 80.0)
    assert desk.connects == 1


def test_a_switch_without_stops_connects_to_nothing(desk):
    desk.save(SANDBOX, "analyze")
    desk.start()
    desk.switch(False)
    desk.settle()

    assert desk.connects == 0


def test_a_switch_does_not_wait_for_the_reload(desk, monkeypatch):
    is_let_go = threading.Event()
    desk.save(LIVE, "live")
    desk.start()
    read = scalping_db.get_active_sl_states
    monkeypatch.setattr(
        scalping_db, "get_active_sl_states", lambda mode=None: is_let_go.wait(10) and read(mode)
    )
    began = time.monotonic()
    desk.switch(True)
    desk.switch(False)
    took = time.monotonic() - began
    is_let_go.set()

    assert took < 2


def test_a_switch_succeeds_when_the_reload_cannot_be_asked_for(desk):
    def fail():
        raise RuntimeError("no thread left")

    settings_db.on_analyze_mode_set(fail)
    desk.switch(True)

    assert settings_db.get_analyze_mode() is True


# --- a feed that comes late


def test_the_feed_is_asked_for_after_5_10_30_and_then_every_60_seconds(desk, monkeypatch, caplog):
    monkeypatch.setattr(mod, "FEED_WAITS_SEC", (5.0, 10.0, 30.0, 60.0))

    def before_wait(count):
        threads = [t for t in threading.enumerate() if t.name == "scalping-sync"]
        assert len(threads) == 1
        desk.is_feed_there = count == 6

    desk.monitor._wake = NoWait(before_wait)
    desk.is_feed_there = False
    desk.save(LIVE, "live")
    with caplog.at_level("INFO", logger=mod.logger.name):
        desk.start()

    assert desk.monitor._wake.waits == [5.0, 10.0, 30.0, 60.0, 60.0, 60.0]
    assert desk.exits_at(LIVE, 80.0)
    assert len(told(caplog)) == 2 and LIVE in told(caplog)[0]


def test_a_second_stop_without_prices_is_named_in_the_log_too(desk, monkeypatch, caplog):
    monkeypatch.setattr(token_db, "get_token", lambda symbol, exchange: "1")
    desk.feed.refuses = {LIVE, SANDBOX}
    desk.save(LIVE, "live")
    with caplog.at_level("INFO", logger=mod.logger.name):
        desk.monitor.start()
        wait_for(lambda: len(desk.feed.asked) > 3)
        assert len(told(caplog)) == 1
        desk.save(SANDBOX, "live")
        desk.monitor.request_sync()
        wait_for(lambda: len(told(caplog)) == 2)
        desk.remove(LIVE, "live")
        asked = len(desk.feed.asked)
        wait_for(lambda: len(desk.feed.asked) > asked + 3)
        desk.feed.refuses = set()
        desk.settle()

    assert SANDBOX in told(caplog)[1]
    assert len(told(caplog)) == 3


def test_a_switch_during_the_first_reload_is_not_missed(desk, monkeypatch):
    listeners = []
    monkeypatch.setattr(
        desk.monitor, "request_sync", lambda: listeners.extend(settings_db._mode_listeners)
    )
    desk.monitor.start()

    assert listeners


def test_a_failed_connect_is_not_repeated_before_the_broker_login(desk, monkeypatch):
    def before_wait(count):
        if count == 4:
            monkeypatch.setattr(broker_keys, "is_logged_out", lambda: False)
            desk.is_feed_there = True

    monkeypatch.setattr(broker_keys, "is_logged_out", lambda: True)
    desk.monitor._wake = NoWait(before_wait)
    desk.is_feed_there = False
    desk.save(LIVE, "live")
    desk.start()

    assert desk.connects == 2
    assert desk.feed.symbols == {LIVE}


def test_every_30th_look_connects_although_the_broker_seems_logged_out(desk, monkeypatch):
    connects = []

    def before_wait(count):
        connects.append(desk.connects)
        desk.is_feed_there = count == 60

    monkeypatch.setattr(broker_keys, "is_logged_out", lambda: True)
    desk.monitor._wake = NoWait(before_wait)
    desk.is_feed_there = False
    desk.save(LIVE, "live")
    desk.start()

    assert connects == [1] * 30 + [2] * 30
    assert desk.exits_at(LIVE, 80.0)


@pytest.mark.parametrize("asks", ["a save", "a switch"])
def test_what_the_trader_does_connects_although_the_broker_seems_logged_out(
    desk, monkeypatch, asks
):
    looked = threading.Event()

    def is_logged_out():
        looked.set()
        return True

    monkeypatch.setattr(broker_keys, "is_logged_out", is_logged_out)
    monkeypatch.setattr(mod, "FEED_WAITS_SEC", (0.05, 60.0))
    desk.is_feed_there = False
    desk.save(LIVE, "live")
    desk.monitor.start()
    assert looked.wait(5)
    assert desk.connects == 1

    desk.is_feed_there = True
    if asks == "a save":
        desk.save(LIVE, "live", level=85.0)
        desk.monitor.request_sync()
    else:
        desk.switch(False)
    desk.settle()

    assert desk.exits_at(LIVE, 80.0)


def test_the_retry_ends_with_the_last_stop(desk):
    desk.is_feed_there = False
    desk.save(LIVE, "live")
    desk.monitor.start()
    wait_for(lambda: desk.connects > 1)
    desk.remove(LIVE, "live")
    desk.settle()


@pytest.mark.parametrize("how", ["stop", "app stops"])
def test_the_retry_ends_with_the_app(desk, monkeypatch, how):
    monkeypatch.setattr(mod, "FEED_WAITS_SEC", (0.05, 60.0) if how == "stop" else (0.05,))
    desk.is_feed_there = False
    desk.save(LIVE, "live")
    desk.monitor.start()
    wait_for(lambda: desk.connects > 1)
    if how == "stop":
        desk.monitor.stop()
    else:
        monkeypatch.setattr(stream_registry, "should_stop", lambda: True)
    desk.settle()


# --- an answer that is an error


def test_an_error_answer_does_not_count_as_subscribed(desk):
    desk.feed.error = "Not connected or authenticated"
    desk.save(LIVE, "live")
    desk.monitor.start()
    wait_for(lambda: len(desk.feed.asked) > 1)
    assert desk.monitor._subscribed == set()

    desk.feed.error = None
    desk.settle()
    assert desk.exits_at(LIVE, 80.0)


def test_only_the_refused_symbol_is_asked_for_again(desk, monkeypatch):
    monkeypatch.setattr(token_db, "get_token", lambda symbol, exchange: "1")
    desk.feed.refuses = {SANDBOX}
    desk.save(LIVE, "live")
    desk.save(SANDBOX, "live")
    desk.monitor.start()
    wait_for(lambda: len(desk.feed.asked) > 1)
    desk.feed.refuses = set()
    desk.settle()

    assert desk.feed.asked[0] == {LIVE, SANDBOX}
    assert all(names == {SANDBOX} for names in desk.feed.asked[1:])
    assert desk.feed.symbols == {LIVE, SANDBOX}


def test_a_refused_contract_that_has_expired_is_not_asked_for_again(desk, monkeypatch):
    listed = []
    monkeypatch.setattr(token_db, "get_token", lambda symbol, exchange: listed.append(symbol))
    desk.feed.refuses = {LIVE}
    desk.save(LIVE, "live")
    desk.monitor.start()
    wait_for(lambda: len(listed) > 2)

    assert desk.feed.asked == [{LIVE}]


def test_a_reconnect_that_subscribes_nothing_starts_the_retry(desk):
    desk.save(LIVE, "live")
    desk.start()
    desk.feed.symbols.clear()
    desk.feed.error = "Timed out"
    desk.monitor._on_auth({"status": "success"})
    desk.feed.error = None
    desk.settle()

    assert desk.exits_at(LIVE, 80.0)


# --- what a reload keeps


def test_an_unsaved_trailed_level_survives_a_switch_there_and_back(desk):
    desk.save(LIVE, "live")
    desk.start()
    desk.tick(LIVE, 110.0)
    desk.tick(LIVE, 120.0)
    level = desk.stop_of(LIVE)["current_sl"]
    saved = scalping_db.get_active_sl_states(mode="live")[0]["current_sl"]
    assert level > saved

    desk.switch(True)
    desk.settle()
    desk.switch(False)
    desk.settle()

    assert desk.stop_of(LIVE)["current_sl"] == level
    assert desk.exits_at(LIVE, level - 0.5)


def test_a_level_whose_save_failed_survives_a_reload(desk, monkeypatch):
    desk.save(LIVE, "live")
    desk.start()
    monkeypatch.setattr(scalping_db, "upsert_sl_state", lambda stop: None)
    desk.tick(LIVE, 120.0)
    level = desk.stop_of(LIVE)["current_sl"]
    desk.monitor.request_sync()
    desk.settle()

    assert level > 90.0
    assert desk.stop_of(LIVE)["current_sl"] == level


@pytest.mark.parametrize("new_level", [70.0, 90.0], ids=["a new level", "the first level again"])
def test_a_level_the_trader_saves_while_it_trails_wins(desk, new_level):
    desk.save(LIVE, "live")
    desk.start()
    desk.tick(LIVE, 120.0)
    assert desk.stop_of(LIVE)["current_sl"] > 90.0

    desk.save(LIVE, "live", level=new_level)
    desk.monitor.request_sync()
    desk.settle()

    assert desk.stop_of(LIVE)["current_sl"] == new_level


def test_an_exit_a_tick_has_decided_on_goes_out_after_a_reload(desk):
    desk.save(LIVE, "live")
    desk.start()
    decided_for = desk.stop_of(LIVE)
    desk.monitor.request_sync()
    desk.settle()
    desk.monitor._dispatch_exit(key_of(LIVE), decided_for, "sl", 80.0)

    wait_for(lambda: desk.exits == [key_of(LIVE)])


def test_an_exit_decided_for_a_level_the_trader_has_replaced_does_not_go_out(desk):
    desk.save(LIVE, "live")
    desk.start()
    decided_for = desk.stop_of(LIVE)
    desk.save(LIVE, "live", level=70.0)
    desk.monitor.request_sync()
    desk.settle()
    desk.monitor._dispatch_exit(key_of(LIVE), decided_for, "sl", 80.0)

    assert not desk.exits_at(LIVE, 80.0)
    assert desk.exits_at(LIVE, 69.0)


def test_switches_during_an_exit_do_not_send_it_twice(desk):
    desk.save(LIVE, "live")
    desk.start()
    assert desk.exits_at(LIVE, 80.0)
    desk.switch(True)
    desk.switch(False)
    wait_for(lambda: not desk.monitor._sync_pending)

    assert not desk.exits_at(LIVE, 80.0)
    desk.monitor._exit_inflight.clear()


def test_an_exit_of_the_other_mode_does_not_take_the_stop_on_the_same_leg_with_it(desk):
    desk.save(LIVE, "live")
    desk.save(LIVE, "analyze", level=85.0)
    desk.start()
    assert desk.exits_at(LIVE, 80.0)
    desk.switch(True)
    wait_for(lambda: desk.monitor._states.get(key_of(LIVE), {}).get("mode") == "analyze")

    desk.monitor._clear_state(key_of(LIVE), LIVE, "NFO", "NRML", "live")
    desk.monitor._exit_inflight.clear()
    desk.settle()

    assert desk.stop_of(LIVE)["mode"] == "analyze"
    assert LIVE in desk.feed.symbols


def test_an_exit_that_ends_during_the_read_after_a_switch_leaves_the_other_stop_on(
    desk, monkeypatch
):
    desk.save(LIVE, "live")
    desk.save(LIVE, "analyze", level=85.0)
    desk.start()
    assert desk.exits_at(LIVE, 80.0)
    read = scalping_db.get_active_sl_states

    def end_the_exit_meanwhile(mode=None):
        rows = read(mode)
        if desk.monitor._exit_inflight:
            desk.monitor._exit_inflight.clear()
            desk.monitor._clear_state(key_of(LIVE), LIVE, "NFO", "NRML", "live")
        return rows

    monkeypatch.setattr(scalping_db, "get_active_sl_states", end_the_exit_meanwhile)
    desk.switch(True)
    desk.settle()

    assert desk.stop_of(LIVE)["mode"] == "analyze"
    assert LIVE in desk.feed.symbols


@pytest.mark.parametrize("has_thread", [True, False], ids=["a thread for it", "no thread"])
def test_unfinished_exits_that_could_not_be_read_are_read_again(desk, monkeypatch, has_thread):
    reads = []
    read = scalping_db.get_stop_exits

    def fail_twice(mode):
        reads.append(mode)
        if len(reads) <= 2:
            raise OperationalError("select", {}, Exception("database is locked"))
        return read(mode)

    monkeypatch.setattr(mod, "LOAD_AGAIN_SEC", 0.05)
    monkeypatch.setattr(scalping_db, "get_stop_exits", fail_twice)
    if not has_thread:
        monkeypatch.setattr(desk.monitor, "_in_background", lambda *work: False)
    desk.save(LIVE, "live")
    desk.start()
    assert desk.exits_at(LIVE, 80.0)
    wait_for(lambda: desk.monitor._modes_with_exits_loaded == {"live"})
    wait_for(lambda: not desk.monitor._modes_loading_again)

    assert reads == ["live"] * 3


def test_the_page_shows_what_needs_the_trader_before_the_stops_of_the_new_mode_are_watched(
    desk, monkeypatch
):
    from blueprints import scalping

    app = Flask(__name__)
    app.register_blueprint(scalping.scalping_bp)
    app.view_functions["scalping_bp.get_sl_states"] = scalping.get_sl_states.__wrapped__
    desk.save(LIVE, "live")
    desk.start()
    unclear = StopExit("SELL").settle([OrderOutcome(75, Outcome.UNKNOWN)], time.monotonic())
    desk.monitor._exits[key_of(LIVE), "live"] = unclear
    desk.switch(True)
    desk.settle()
    monkeypatch.setattr(desk.monitor, "sync", lambda: None)
    desk.switch(False)
    desk.settle()

    [row] = app.test_client().get("/scalping/api/sl").get_json()["data"]

    assert row["exit_state"] == unclear.state == "needs_you"
    assert row["exit_message"] == unclear.message


def test_a_failed_read_keeps_the_stops_and_is_repeated(desk, monkeypatch):
    desk.save(LIVE, "live")
    desk.start()
    read = scalping_db.get_active_sl_states
    failures = []

    def fail(mode=None):
        failures.append(mode)
        raise OperationalError("select", {}, Exception("database is locked"))

    monkeypatch.setattr(scalping_db, "get_active_sl_states", fail)
    desk.monitor.request_sync()
    wait_for(lambda: len(failures) > 1)
    assert desk.exits_at(LIVE, 80.0)

    monkeypatch.setattr(scalping_db, "get_active_sl_states", read)
    desk.settle()


def test_the_page_says_that_the_stops_could_not_be_read(desk, monkeypatch):
    from blueprints import scalping

    def fail(*args):
        raise OperationalError("select", {}, Exception("database is locked"))

    app = Flask(__name__)
    app.register_blueprint(scalping.scalping_bp)
    app.view_functions["scalping_bp.get_sl_states"] = scalping.get_sl_states.__wrapped__
    with monkeypatch.context() as broken:
        broken.setattr(scalping_db.db_session(), "query", fail)
        answer = app.test_client().get("/scalping/api/sl")

    assert answer.status_code == 500
    assert answer.get_json() == {"status": "error", "message": "Could not read the stop-losses"}


def test_a_stop_that_cannot_be_compared_with_the_one_before_is_not_saved(desk, monkeypatch):
    desk.save(LIVE, "live")
    sold_a_part = sold_one_of_two(desk, LIVE, "live")

    def fail(mode=None):
        raise OperationalError("select", {}, Exception("database is locked"))

    with monkeypatch.context() as broken:
        broken.setattr(scalping_db, "get_active_sl_states", fail)
        answer = client_of("upsert_sl").post("/scalping/api/sl", json=stop_at(85.0))

    assert answer.status_code == 500
    message = "The database could not be read, so nothing was changed. Try it again."
    assert answer.get_json() == {"status": "error", "message": message}
    assert [row["current_sl"] for row in scalping_db.get_active_sl_states("live")] == [90.0]
    assert desk.monitor._exits[key_of(LIVE), "live"] is sold_a_part


@pytest.mark.parametrize("is_closing", [False, True], ids=["no exit", "an exit under way"])
def test_a_stop_counts_as_saved_when_the_database_fails_right_after_it(desk, is_closing):
    desk.start()
    if is_closing:
        exit_key = key_of(LIVE), "live"
        sold_one_of_two(desk, LIVE, "live")
        desk.monitor._exit_inflight[exit_key] = desk.monitor._new_run(
            key_of(LIVE), {**stop_at(90.0), "mode": "live"}
        )

    with no_database_after_a_commit() as asked:
        answer = client_of("upsert_sl").post("/scalping/api/sl", json=stop_at(85.0))
    desk.settle()

    assert bool(asked) is is_closing
    assert answer.status_code == 200
    assert answer.get_json()["data"] == scalping_db.get_active_sl_states("live")[0]
    assert desk.stop_of(LIVE)["current_sl"] == 85.0


def test_a_stop_counts_as_removed_when_the_database_fails_right_after_it(desk):
    desk.save(LIVE, "live")
    desk.start()

    with no_database_after_a_commit():
        leg = {name: stop_at(85.0)[name] for name in ("symbol", "exchange", "product")}
        answer = client_of("delete_sl").delete("/scalping/api/sl", json=leg)
    desk.settle()

    assert answer.get_json() == {"status": "success", "deleted": True}
    assert not scalping_db.get_active_sl_states("live")
    assert not desk.monitor._states


def test_a_new_level_goes_with_its_exit_while_the_stop_of_the_other_mode_is_watched(
    desk, monkeypatch
):
    desk.save(LIVE, "analyze", entry_price=120.0)
    desk.save(LIVE, "live")
    desk.switch(True)
    desk.start()
    monkeypatch.setattr(desk.monitor, "sync", lambda: None)
    desk.switch(False)
    desk.settle()
    assert desk.stop_of(LIVE)["mode"] == "analyze"
    sold_one_of_two(desk, LIVE, "live")

    assert desk.monitor.save_stop({**stop_at(85.0), "mode": "live"})

    assert desk.monitor._exits[key_of(LIVE), "live"].accepted == 1800


# --- one connection for the whole app


def test_a_symbol_the_sandbox_engine_lets_go_of_is_subscribed_again(desk):
    desk.save(LIVE, "live")
    desk.start()
    desk.feed.unsubscribe([{"symbol": LIVE, "exchange": "NFO"}])
    desk.settle()

    assert desk.exits_at(LIVE, 80.0)


def test_a_symbol_let_go_of_while_it_is_asked_for_is_subscribed_again(desk):
    def let_go():
        desk.feed.while_asked = lambda: None
        desk.feed.unsubscribe([{"symbol": LIVE, "exchange": "NFO"}])

    desk.feed.while_asked = let_go
    desk.save(LIVE, "live")
    desk.start()

    assert desk.exits_at(LIVE, 80.0)


def test_a_symbol_let_go_of_again_and_again_is_asked_for_after_longer_waits(desk, monkeypatch):
    monkeypatch.setattr(mod, "FEED_WAITS_SEC", (5.0, 10.0, 30.0, 60.0))
    desk.monitor._wake = NoWait()
    desk.save(LIVE, "live")
    desk.start()
    for _ in range(7):
        desk.feed.unsubscribe([{"symbol": LIVE, "exchange": "NFO"}])
        desk.settle()

    assert desk.monitor._wake.waits == [5.0, 10.0, 30.0, 60.0, 60.0, 60.0]
    assert desk.exits_at(LIVE, 80.0)


def test_a_switch_leaves_the_other_modes_symbols_to_whoever_needs_them_now(desk):
    desk.save(LIVE, "live")
    desk.start()
    desk.switch(True)
    desk.settle()
    assert desk.feed.symbols == {LIVE}

    desk.switch(False)
    desk.settle()
    desk.remove(LIVE, "live")
    desk.settle()
    assert desk.feed.symbols == set()


class FeedServer:
    """A price feed on a real socket that answers as websocket_proxy/server.py does."""

    def __init__(self):
        self.symbols = set()
        self.sign_ins = []
        self.key = "key"
        self.broker_error = None
        self._connections = []
        self._server = serve(self._answer, "127.0.0.1", 0)
        self.port = self._server.socket.getsockname()[1]
        threading.Thread(target=self._server.serve_forever, daemon=True).start()

    def _sign_in(self, api_key):
        self.sign_ins.append(api_key)
        if api_key != self.key:
            return {"status": "error", "code": "AUTHENTICATION_ERROR", "message": INVALID_API_KEY}
        if self.broker_error:
            return {"status": "error", "code": "BROKER_ERROR", "message": self.broker_error}
        return {"type": "auth", "status": "success"}

    def drop(self):
        """Close every connection, as after a broker login or a new API key."""
        connections, self._connections = self._connections, []
        self.symbols = set()
        for connection in connections:
            connection.close(code=1012, reason="Broker credentials changed")

    def _answer(self, connection):
        self._connections.append(connection)
        for message in connection:
            request = json.loads(message)
            action = request["action"]
            if action == "authenticate":
                connection.send(json.dumps(self._sign_in(request["api_key"])))
                continue
            is_new = action == "subscribe"
            everything = [{"symbol": name, "exchange": "NFO"} for name in self.symbols]
            done = [
                {**s, "mode": "LTP", "status": "success"}
                for s in request.get("symbols", everything)
            ]
            names = {s["symbol"] for s in done}
            self.symbols = self.symbols | names if is_new else self.symbols - names
            answer = {
                "type": "subscribe" if is_new else "unsubscribe",
                "status": "success",
                "subscriptions" if is_new else "successful": done,
                "request_id": request.get("request_id"),
            }
            connection.send(json.dumps(answer))

    def close(self):
        self._server.shutdown()


@pytest.fixture
def server(desk, monkeypatch):
    """The desk with a live stop, on a real client and a real socket."""
    server = FeedServer()
    monkeypatch.setattr(
        websocket_client,
        "get_websocket_client",
        lambda key: real_get_websocket_client(key, host="127.0.0.1", port=server.port),
    )
    monkeypatch.setattr(websocket_client.WebSocketClient, "RECONNECT_MAX_BACKOFF_SECONDS", 0.05)
    monkeypatch.setattr(
        websocket_client.WebSocketClient, "SIGN_IN_WAITS_SECONDS", (0.05,), raising=False
    )
    monkeypatch.setattr(broker_keys, "read_login_mark", lambda: "login", raising=False)
    desk.save(LIVE, "live")
    desk.start()
    assert server.symbols == {LIVE}
    yield server
    desk.monitor.stop()
    desk.settle()
    for key in set(server.sign_ins):
        websocket_client.close_websocket_client(key)
    server.close()


def test_the_real_client_reports_a_symbol_that_was_let_go_of(desk, server):
    desk.monitor._ws.unsubscribe([{"symbol": LIVE, "exchange": "NFO"}], mode="LTP")
    wait_for(lambda: desk.monitor._taken_at)
    desk.settle()

    assert server.symbols == {LIVE}
    assert desk.monitor._subscribed == {mod._symkey(LIVE, "NFO")}


def test_a_reconnect_that_fails_at_the_broker_is_repeated_until_it_works(desk, server, caplog):
    with caplog.at_level("INFO", logger=mod.logger.name):
        server.broker_error = "Failed to connect to broker"
        server.drop()
        wait_for(lambda: len(server.sign_ins) > 3)
        wait_for(lambda: [r for r in caplog.records if r.name == mod.logger.name])
        assert LIVE in told(caplog)[0]

        server.broker_error = None
        wait_for(lambda: server.symbols == {LIVE})
        desk.settle()
    assert len(told(caplog)) == 2


def test_the_stops_follow_a_new_api_key(desk, server, monkeypatch):
    client = desk.monitor._ws
    monkeypatch.setattr(desk.monitor, "_resolve_api_key", lambda: "new key")
    monkeypatch.setattr(auth_db, "is_api_key_replaced", lambda key: key == "key", raising=False)
    server.key = "new key"
    server.drop()
    wait_for(lambda: server.symbols == {LIVE})
    desk.settle()

    assert desk.monitor._ws.api_key == "new key"
    assert not client.alive
    assert server.sign_ins == ["key", "key", "new key"]


def test_the_look_for_the_api_key_leaves_no_session_open(monkeypatch):
    """The thread that asks can live for as long as a stop has no prices."""
    monkeypatch.setattr(user_db, "find_user_by_username", lambda: SimpleNamespace(username="u"))
    monkeypatch.setattr(auth_db, "get_api_key_for_tradingview", lambda _name: auth_db.db_session())
    monitor = mod.ScalpingRiskMonitor()
    left_open = []

    def look() -> None:
        monitor._resolve_api_key()
        left_open.append(auth_db.db_session.registry.has())

    thread = threading.Thread(target=look)
    thread.start()
    thread.join(10)
    assert left_open == [False]


def test_a_key_check_that_failed_does_not_cost_the_prices(desk, server, monkeypatch):
    client = desk.monitor._ws
    monkeypatch.setattr(auth_db, "is_api_key_replaced", lambda key: False, raising=False)
    server.key = "not read"
    server.drop()
    wait_for(lambda: len(server.sign_ins) > 2)
    server.key = "key"
    wait_for(lambda: server.symbols == {LIVE})
    desk.settle()

    assert desk.monitor._ws is client and client.alive


def test_what_the_trader_does_has_a_refused_client_sign_in_again(desk, server, monkeypatch):
    real_client = websocket_client.WebSocketClient
    monkeypatch.setattr(real_client, "SIGN_IN_WAITS_SECONDS", (60,), raising=False)
    monkeypatch.setattr(real_client, "SIGN_IN_GAP_SECONDS", 0.05, raising=False)
    client = desk.monitor._ws
    server.broker_error = "Failed to connect to broker"
    server.drop()
    wait_for(lambda: len(server.sign_ins) == 2)
    server.broker_error = None
    time.sleep(0.6)
    assert len(server.sign_ins) == 2  # a look on the timer does not hurry it

    desk.save(LIVE, "live", level=85.0)
    desk.monitor.request_sync()
    wait_for(lambda: server.symbols == {LIVE})
    desk.settle()

    assert len(server.sign_ins) == 3
    assert desk.monitor._ws is client


def test_a_save_that_could_not_be_read_at_first_still_has_the_client_sign_in(desk, monkeypatch):
    asked: list[int] = []
    reads: list[str | None] = []
    desk.feed.sign_in_soon = lambda: asked.append(len(reads))
    desk.save(LIVE, "live")
    desk.start()
    desk.feed.authenticated = False
    read = scalping_db.get_active_sl_states

    def fail_twice(mode=None):
        reads.append(mode)
        if len(reads) <= 2:
            raise OperationalError("SELECT", {}, Exception("database is locked"))
        return read(mode)

    monkeypatch.setattr(scalping_db, "get_active_sl_states", fail_twice)
    desk.monitor.request_sync()
    wait_for(lambda: len(reads) > 4)
    desk.feed.authenticated = True
    desk.settle()

    assert asked == [3]


def test_a_symbol_let_go_of_is_not_taken_for_something_the_trader_did(desk):
    asked = []
    desk.feed.sign_in_soon = lambda: asked.append(1)
    desk.save(LIVE, "live")
    desk.start()
    desk.feed.authenticated = False
    desk.feed.unsubscribe([{"symbol": LIVE, "exchange": "NFO"}])
    wait_for(lambda: len(desk.feed.asked) == 2)
    time.sleep(0.3)
    assert not asked

    desk.monitor.request_sync()
    wait_for(lambda: asked)
    desk.feed.authenticated = True
    desk.settle()
    assert asked == [1]


class Move:
    """A desk with a live stop whose monitor is about to move to the client of a new API key."""

    def __init__(self, desk, monkeypatch):
        self.desk = desk
        self.old = desk.feed
        self.old.api_key = "key"
        desk.save(LIVE, "live")
        desk.start()
        self.new = desk.feed = Feed()
        self.new.api_key = "new key"
        monkeypatch.setattr(desk.monitor, "_resolve_api_key", lambda: "new key")

    def delivers(self, feed):
        return feed.has_callback("market_data", self.desk.monitor._on_tick)

    def tick(self, feed, price):
        data = {"symbol": LIVE, "exchange": "NFO", "data": {"ltp": price}}
        for callback in list(feed.callbacks.get("market_data", ())):
            callback(data)


@pytest.fixture
def move(desk, monkeypatch):
    return Move(desk, monkeypatch)


def test_the_old_client_delivers_until_the_stops_are_subscribed_on_the_new_one(desk, move):
    during = []
    move.new.while_asked = lambda: during.append((move.delivers(move.old), move.delivers(move.new)))
    move.new.error = "Not connected or authenticated"
    desk.monitor.request_sync()
    wait_for(lambda: len(move.new.asked) > 2)
    assert move.delivers(move.old)

    move.new.error = None
    desk.settle()

    assert during == [(True, True)]
    assert not any(move.old.callbacks.values())
    assert move.delivers(move.new)


def test_a_price_that_both_clients_deliver_sends_one_exit(desk, move, monkeypatch):
    monitor, exits = desk.monitor, []

    def reducing_exit(symbol, *rest):
        starting = rest[-2]
        assert starting([75])
        exits.append(symbol)
        time.sleep(0.2)
        return True, {"status": "success", "orderid": "1"}, 200

    monkeypatch.setattr(
        monitor, "_exit_worker", mod.ScalpingRiskMonitor._exit_worker.__get__(monitor)
    )
    monkeypatch.setattr(monitor, "_resolve_auth", lambda: ("key", None, None))
    monkeypatch.setattr(monitor, "_live_net_qty", lambda *a: 75)
    monkeypatch.setattr(mod, "EXIT_RETRY_COOLDOWN_SEC", 0)
    monkeypatch.setattr("blueprints.scalping._reducing_exit", reducing_exit)
    is_ready = threading.Barrier(2)

    def deliver(feed):
        is_ready.wait(5)
        end = time.monotonic() + 0.5
        while time.monotonic() < end or monitor._exit_inflight:
            assert time.monotonic() < end + 5
            move.tick(feed, 80.0)

    def both_deliver():
        assert move.delivers(move.old) and move.delivers(move.new)
        threads = [threading.Thread(target=deliver, args=(f,)) for f in (move.old, move.new)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

    move.new.while_asked = both_deliver
    monitor.request_sync()
    desk.settle()

    assert exits == [LIVE]
    assert monitor.protected_count() == 0


def test_a_refused_client_without_stops_starts_no_retry(desk, server):
    desk.remove(LIVE, "live")
    desk.settle()
    server.broker_error = "Failed to connect to broker"
    server.drop()
    wait_for(lambda: len(server.sign_ins) > 3)

    assert desk.monitor._sync_thread is None


def test_a_client_that_moves_to_the_new_key_meanwhile_keeps_delivering(desk, monkeypatch):
    desk.feed.api_key = "key"
    desk.save(LIVE, "live")
    desk.start()
    monkeypatch.setattr(desk.monitor, "_resolve_api_key", lambda: "new key")

    desk.monitor.request_sync()
    desk.settle()
    desk.feed.api_key = "new key"
    desk.monitor.request_sync()
    desk.settle()

    for kind in ("market_data", "auth", "unsubscribe", "error"):
        assert len(desk.feed.callbacks[kind]) == 1, kind


def test_the_client_of_the_old_key_is_used_until_the_new_one_is_there(desk, monkeypatch):
    desk.feed.api_key = "key"
    desk.start()
    desk.save(LIVE, "live")
    desk.monitor.request_sync()
    desk.settle()
    monkeypatch.setattr(desk.monitor, "_resolve_api_key", lambda: "new key")
    desk.is_feed_there = False
    desk.save(SANDBOX, "live")
    desk.monitor.request_sync()
    desk.settle()

    assert desk.feed.symbols == {LIVE, SANDBOX}
    assert desk.exits_at(SANDBOX, 80.0)
