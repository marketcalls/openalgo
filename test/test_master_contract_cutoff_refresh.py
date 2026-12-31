"""A login keeps a loaded symbol cache, and a contract downloaded before the
cutoff is refreshed at the cutoff, not at the next login (issue #2533).

On 1 December a Kotak contract downloaded at 07:46 IST was downloaded again
at 10:35, when a second device resumed the session, because the first
download predated the 08:00 cutoff. The download and the cache rebuild held
the single worker for about 45 seconds of market hours. On days the download
was skipped, every later login still rebuilt the cache it already had, about
8 seconds of the worker each time.
"""

from __future__ import annotations

import threading
import types
from datetime import datetime

import pytest
import pytz

from utils import auth_utils

IST = pytz.timezone("Asia/Kolkata")
UTC = pytz.utc


def ist(hour, minute=0):
    return IST.localize(datetime(2026, 12, 1, hour, minute))


@pytest.fixture(autouse=True)
def no_master_contract_state(monkeypatch):
    monkeypatch.setattr(auth_utils, "_master_contract_running", set())
    monkeypatch.setattr(auth_utils, "_cutoff_refresh_pending", {})
    monkeypatch.delenv("MASTER_CONTRACT_CUTOFF_TIME", raising=False)


def last_download_at(monkeypatch, when):
    """The status row's last download time, stored naive in IST as the app does."""
    stored = None if when is None else when.astimezone(IST).replace(tzinfo=None)
    monkeypatch.setattr(auth_utils, "get_last_download_time", lambda broker: stored)


# --- Fix 1: a login keeps the cache that already holds the contract --------


def cache_holding(monkeypatch, broker, ready=True):
    snap = None if broker is None else types.SimpleNamespace(active_broker=broker)
    cache = types.SimpleNamespace(valid_snapshot=lambda: snap)
    import database.token_db_enhanced as token_db_enhanced

    monkeypatch.setattr(token_db_enhanced, "get_cache", lambda: cache)
    monkeypatch.setattr(auth_utils, "check_if_ready", lambda b: ready)


def test_symbols_are_loaded_when_the_cache_holds_the_broker(monkeypatch):
    cache_holding(monkeypatch, "kotak")
    assert auth_utils.symbols_already_loaded("kotak") is True


@pytest.mark.parametrize(
    ("held", "ready", "running"),
    [
        ("zerodha", True, False),  # another broker's symbols
        (None, True, False),  # nothing loaded, or past the daily reset
        ("kotak", False, False),  # the status row is not ready
        ("kotak", True, True),  # a download is rewriting the table
    ],
)
def test_symbols_are_not_loaded_otherwise(monkeypatch, held, ready, running):
    cache_holding(monkeypatch, held, ready=ready)
    if running:
        auth_utils._master_contract_running.add("kotak")
    assert auth_utils.symbols_already_loaded("kotak") is False


@pytest.fixture
def login_paths(monkeypatch):
    calls = []
    monkeypatch.setattr(
        auth_utils,
        "try_start_master_contract_download",
        lambda broker, **kwargs: calls.append(("download", broker, kwargs)) or True,
    )
    monkeypatch.setattr(
        auth_utils,
        "try_start_cached_master_contract_load",
        lambda broker: calls.append(("cached", broker)) or True,
    )
    catch_up = threading.Event()
    monkeypatch.setattr(auth_utils, "_run_catch_up_tasks_quietly", catch_up.set)
    return types.SimpleNamespace(calls=calls, catch_up=catch_up)


def test_a_login_keeps_symbols_already_loaded(monkeypatch, login_paths):
    monkeypatch.setattr(
        auth_utils, "should_download_master_contract", lambda b: (False, "downloaded at 08:28")
    )
    monkeypatch.setattr(auth_utils, "symbols_already_loaded", lambda b: True)

    assert auth_utils.start_master_contract_for_login("kotak") == "loaded"
    assert login_paths.calls == []
    assert login_paths.catch_up.wait(5), "the sandbox catch-up did not run"


def test_a_login_loads_the_saved_contract_when_the_cache_lacks_it(monkeypatch, login_paths):
    monkeypatch.setattr(
        auth_utils, "should_download_master_contract", lambda b: (False, "downloaded at 08:28")
    )
    monkeypatch.setattr(auth_utils, "symbols_already_loaded", lambda b: False)

    assert auth_utils.start_master_contract_for_login("kotak") == "cached"
    assert login_paths.calls == [("cached", "kotak")]


def test_a_login_still_downloads_a_contract_from_before_the_cutoff(monkeypatch, login_paths):
    """Loaded symbols do not stop a due download: a stale contract all day
    (the app restarted after the cutoff, or the refresh failed) costs more
    than one slow minute."""
    monkeypatch.setattr(
        auth_utils, "should_download_master_contract", lambda b: (True, "before the cutoff")
    )
    monkeypatch.setattr(auth_utils, "symbols_already_loaded", lambda b: True)

    assert auth_utils.start_master_contract_for_login("kotak") == "download"
    assert login_paths.calls == [("download", "kotak", {"reset_status": True})]


# --- Fix 2: the refresh at the cutoff ---------------------------------------


def test_a_download_before_the_cutoff_is_due_at_the_cutoff(monkeypatch):
    last_download_at(monkeypatch, ist(7, 46))
    assert auth_utils.cutoff_refresh_due_at("kotak", now=ist(7, 50)) == ist(8, 0)


@pytest.mark.parametrize(
    ("downloaded", "now"),
    [
        (ist(8, 28), ist(8, 30)),  # downloaded after the cutoff
        (ist(7, 46), ist(8, 0)),  # the cutoff has passed: the next login decides
        (ist(7, 46), ist(10, 35)),
        (IST.localize(datetime(2026, 11, 30, 7, 46)), ist(7, 50)),  # an earlier day
        (None, ist(7, 50)),  # never downloaded
    ],
)
def test_no_refresh_is_due_otherwise(monkeypatch, downloaded, now):
    last_download_at(monkeypatch, downloaded)
    assert auth_utils.cutoff_refresh_due_at("kotak", now=now) is None


def test_the_cutoff_follows_its_setting(monkeypatch):
    monkeypatch.setenv("MASTER_CONTRACT_CUTOFF_TIME", "08:45")
    last_download_at(monkeypatch, ist(8, 10))
    assert auth_utils.cutoff_refresh_due_at("kotak", now=ist(8, 20)) == ist(8, 45)


def test_a_crypto_broker_is_never_due(monkeypatch):
    """Its cutoff is 00:00 UTC, so every download of the UTC day is after it."""
    from utils.constants import CRYPTO_BROKERS

    crypto = sorted(CRYPTO_BROKERS)[0]
    last_download_at(monkeypatch, UTC.localize(datetime(2026, 12, 1, 0, 5)))
    assert (
        auth_utils.cutoff_refresh_due_at(crypto, now=UTC.localize(datetime(2026, 12, 1, 1))) is None
    )


@pytest.fixture
def refresh_world(monkeypatch):
    world = types.SimpleNamespace(live="kotak", due=True, started=True, downloads=[])
    import utils.broker_keys as broker_keys

    monkeypatch.setattr(broker_keys, "live_broker", lambda: world.live)
    monkeypatch.setattr(
        auth_utils, "should_download_master_contract", lambda b: (world.due, "test")
    )

    def start(broker, **kwargs):
        world.downloads.append((broker, kwargs))
        return world.started

    monkeypatch.setattr(auth_utils, "try_start_master_contract_download", start)
    return world


def test_the_refresh_downloads_a_stale_contract(refresh_world):
    assert auth_utils.run_cutoff_refresh("kotak") == "started"
    assert refresh_world.downloads == [("kotak", {"reset_status": True})]


def test_the_refresh_leaves_a_contract_a_login_refreshed(refresh_world):
    refresh_world.due = False
    assert auth_utils.run_cutoff_refresh("kotak") == "fresh"
    assert refresh_world.downloads == []


@pytest.mark.parametrize("live", [None, "zerodha"])
def test_the_refresh_needs_the_broker_still_logged_in(refresh_world, live):
    refresh_world.live = live
    assert auth_utils.run_cutoff_refresh("kotak") == "not logged in"
    assert refresh_world.downloads == []


def test_the_refresh_reports_a_running_download(refresh_world):
    refresh_world.started = False
    assert auth_utils.run_cutoff_refresh("kotak") == "busy"


@pytest.fixture
def threads_started(monkeypatch):
    started = []

    class RecordingThread:
        def __init__(self, target, args=(), daemon=None, name=None):
            self.target, self.args, self.name = target, args, name

        def start(self):
            started.append(self)

    monkeypatch.setattr(auth_utils, "Thread", RecordingThread)
    return started


def test_one_waiting_refresh_per_broker_and_cutoff(monkeypatch, threads_started):
    last_download_at(monkeypatch, ist(7, 46))
    assert auth_utils.schedule_cutoff_refresh("kotak", now=ist(7, 47)) == ist(8, 0)
    # A second login before the cutoff downloads again and schedules again.
    assert auth_utils.schedule_cutoff_refresh("kotak", now=ist(7, 55)) == ist(8, 0)

    assert len(threads_started) == 1
    assert threads_started[0].name == "master-contract-cutoff-refresh-kotak"
    assert threads_started[0].args == ("kotak", ist(8, 0))
    assert auth_utils._cutoff_refresh_pending == {"kotak": ist(8, 0)}


def test_nothing_is_scheduled_when_no_refresh_is_due(monkeypatch, threads_started):
    last_download_at(monkeypatch, ist(8, 28))
    assert auth_utils.schedule_cutoff_refresh("kotak", now=ist(8, 30)) is None
    assert auth_utils.schedule_cutoff_refresh(None) is None
    assert threads_started == []
    assert auth_utils._cutoff_refresh_pending == {}


def test_the_waiter_refreshes_at_the_cutoff_and_clears_its_entry(monkeypatch):
    outcomes = iter(["busy", "busy", "started"])
    attempts = []

    def run(broker):
        attempts.append(broker)
        return next(outcomes)

    monkeypatch.setattr(auth_utils, "run_cutoff_refresh", run)
    monkeypatch.setattr(auth_utils, "_CUTOFF_REFRESH_RETRY_SECONDS", 0)
    due_at = IST.localize(datetime(2020, 1, 1, 8, 0))  # already passed: fires at once
    auth_utils._cutoff_refresh_pending["kotak"] = due_at

    auth_utils._await_cutoff_refresh("kotak", due_at)

    assert attempts == ["kotak"] * 3, "a running download is waited out, then refreshed"
    assert auth_utils._cutoff_refresh_pending == {}


def test_the_waiter_gives_up_on_a_download_that_never_ends(monkeypatch):
    attempts = []
    monkeypatch.setattr(auth_utils, "run_cutoff_refresh", lambda b: attempts.append(b) or "busy")
    monkeypatch.setattr(auth_utils, "_CUTOFF_REFRESH_RETRY_SECONDS", 0)
    monkeypatch.setattr(auth_utils, "_CUTOFF_REFRESH_ATTEMPTS", 3)
    due_at = IST.localize(datetime(2020, 1, 1, 8, 0))
    auth_utils._cutoff_refresh_pending["kotak"] = due_at

    auth_utils._await_cutoff_refresh("kotak", due_at)

    assert attempts == ["kotak"] * 3
    assert auth_utils._cutoff_refresh_pending == {}


def test_the_waiter_keeps_a_newer_entry(monkeypatch):
    """A waiter that finishes after a newer one was scheduled leaves it alone."""
    monkeypatch.setattr(auth_utils, "run_cutoff_refresh", lambda b: "fresh")
    old = IST.localize(datetime(2020, 1, 1, 8, 0))
    newer = IST.localize(datetime(2020, 1, 1, 9, 0))
    auth_utils._cutoff_refresh_pending["kotak"] = newer

    auth_utils._await_cutoff_refresh("kotak", old)

    assert auth_utils._cutoff_refresh_pending == {"kotak": newer}


def test_a_finished_download_schedules_the_refresh(monkeypatch):
    """Wired into the one download path every broker shares."""
    import database.master_contract_cache_hook as cache_hook
    import database.symbol as symbol
    import database.token_db as token_db
    import sandbox.catch_up_processor as catch_up_processor

    real_import = auth_utils.importlib.import_module
    fake_module = types.SimpleNamespace(master_contract_download=lambda: "done")
    monkeypatch.setattr(
        auth_utils.importlib,
        "import_module",
        lambda name, *a: (
            fake_module
            if name == "broker.kotak.database.master_contract_db"
            else real_import(name, *a)
        ),
    )
    noop = lambda *a, **k: None  # noqa: E731
    monkeypatch.setattr(auth_utils, "update_status", noop)
    monkeypatch.setattr(auth_utils, "update_download_stats", noop)
    monkeypatch.setattr(auth_utils, "get_exchange_stats_from_db", lambda: {})
    monkeypatch.setattr(symbol, "normalize_derivative_underlyings", noop)
    monkeypatch.setattr(token_db, "get_symbol_count", lambda: 171011)
    monkeypatch.setattr(cache_hook, "hook_into_master_contract_download", noop)
    monkeypatch.setattr(catch_up_processor, "run_catch_up_tasks", noop)
    scheduled = []
    monkeypatch.setattr(auth_utils, "schedule_cutoff_refresh", scheduled.append)

    assert auth_utils._download_master_contract("kotak") == "done"
    assert scheduled == ["kotak"]
