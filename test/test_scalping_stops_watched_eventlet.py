"""The scalping monitor's retry, its reload after a switch and its client, under eventlet.

Production's default worker is eventlet: there the monitor's worker is a
greenlet, and its waits must leave the hub free. Each case runs in a
subprocess, because ``eventlet.monkey_patch()`` cannot be undone.

Run with ``uv run --with eventlet==0.41.2 pytest test/test_scalping_stops_watched_eventlet.py``;
eventlet is installed by the production installer, not by pyproject.
"""

import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

pytest.importorskip(
    "eventlet",
    reason="eventlet is installed by the production installer, not by pyproject",
)

ROOT = Path(__file__).resolve().parents[1]

PREAMBLE = """
import eventlet
eventlet.monkey_patch()

import time

import psutil

import extensions
import services.scalping_risk_monitor_service as mod
import services.websocket_client as websocket_client
from database import scalping_db, settings_db
from utils import broker_keys, real_threading

real_threading.start_hub_worker()
extensions.socketio.emit = lambda *a, **k: None
broker_keys.is_logged_out = lambda: False
settings_db.Base.metadata.create_all(settings_db.engine)
scalping_db.Base.metadata.create_all(scalping_db.engine)


def empty_tables():
    scalping_db.db_session.query(scalping_db.ScalpingSLState).delete()
    scalping_db.db_session.commit()
    settings_db.Settings.query.delete()
    settings_db.db_session.commit()
    settings_db._settings_cache.invalidate("analyze_mode")


def save(symbol, mode):
    assert scalping_db.upsert_sl_state(dict(
        symbol=symbol, exchange="NFO", product="NRML", mode=mode, side="BUY",
        entry_price=100.0, quantity=75, initial_sl=90.0, current_sl=90.0))


class Feed:
    connected = alive = True

    def __init__(self):
        self.symbols, self.callbacks = set(), {}

    def register_callback(self, kind, callback):
        self.callbacks.setdefault(kind, []).append(callback)

    def subscribe(self, symbols, mode="LTP"):
        self.symbols |= {s["symbol"] for s in symbols}
        return {"status": "success"}


feed, tries, is_there = Feed(), [], [True]


def connect(api_key):
    tries.append(time.monotonic())
    if not is_there[0]:
        raise ConnectionError("not logged in")
    return feed


def wait_for(is_met, seconds=10):
    with eventlet.Timeout(seconds):
        while not is_met():
            eventlet.sleep(0.01)


empty_tables()
settings_db.set_analyze_mode(False)
websocket_client.get_websocket_client = connect
monitor = mod.ScalpingRiskMonitor()
monitor._resolve_api_key = lambda: "key"
"""

LATE_FEED = """
mod.FEED_WAITS_SEC = (0.3,)
is_there[0] = False
save("LIVE", "live")
threads = psutil.Process().num_threads()
monitor.start()
wait_for(lambda: tries)

longest, last = 0.0, time.monotonic()
while len(tries) < 3:
    eventlet.sleep(0.01)
    longest, last = max(longest, time.monotonic() - last), time.monotonic()
assert longest < 0.25, f"the hub stood still for {longest:.2f}s"
assert psutil.Process().num_threads() == threads

is_there[0] = True
wait_for(lambda: monitor._sync_thread is None)
assert feed.symbols == {"LIVE"}
"""

SWITCH_FROM_A_REAL_THREAD = """
save("LIVE", "live")
save("SANDBOX", "analyze")
monitor.start()
wait_for(lambda: monitor._sync_thread is None)
assert feed.symbols == {"LIVE"}

real = eventlet.patcher.original("threading")
switched = []
thread = real.Thread(
    target=lambda: switched.append(
        real_threading.run_on_hub(settings_db.set_analyze_mode, True, timeout=10)))
thread.start()
wait_for(lambda: switched and monitor._sync_thread is None)
assert "SANDBOX" in feed.symbols
"""

STOP = """
mod.FEED_WAITS_SEC = (60.0,)
is_there[0] = False
save("LIVE", "live")
monitor.start()
wait_for(lambda: tries)
eventlet.sleep(0.1)
monitor.stop()
wait_for(lambda: monitor._sync_thread is None, seconds=2)
"""

A_REFUSED_CLIENT_READS_THE_LOGIN = """
import asyncio
import threading

read_on_hub, found = [], []
broker_keys.read_login_mark = (
    lambda: read_on_hub.append(real_threading.on_hub_thread()) or "login")
client = websocket_client.WebSocketClient("key")
client.running = True
dispatcher = threading.Thread(target=client._run_dispatch_loop, daemon=True)
dispatcher.start()


def ask_from_the_loops_thread():
    loop = asyncio.new_event_loop()
    found.append(loop.run_until_complete(client._look_for_login()))
    loop.close()


real_threading.Thread(target=ask_from_the_loops_thread, daemon=True).start()
wait_for(lambda: found)
assert found == ["login"] and read_on_hub == [True], (found, read_on_hub)

client._has_ended = True
wait_for(lambda: not dispatcher.is_alive())
"""


@pytest.mark.parametrize(
    "body",
    [LATE_FEED, SWITCH_FROM_A_REAL_THREAD, STOP, A_REFUSED_CLIENT_READS_THE_LOGIN],
    ids=["a late feed", "a switch from a real thread", "a stop", "a refused client"],
)
def test_under_eventlet(body):
    script = PREAMBLE + textwrap.dedent(body) + "\nempty_tables()\nprint('OK')\n"
    result = subprocess.run(
        [sys.executable, "-c", script],
        capture_output=True,
        text=True,
        timeout=120,
        cwd=str(ROOT),
    )
    assert "OK" in result.stdout, result.stderr[-4000:]
