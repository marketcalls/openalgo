"""Safe environment defaults for tests collected outside an installation.

Database URLs are assigned, not defaulted. setdefault() would let an exported
DATABASE_URL or SANDBOX_DATABASE_URL win, so a developer or CI box with the
production values in its environment would run this suite against the real
databases - resetting funds and creating orders in live sandbox state. The
credentials below are still setdefault(), since those are only placeholders.
"""

import os

import pytest

os.environ.setdefault("API_KEY_PEPPER", "0" * 64)
os.environ.setdefault("APP_KEY", "test-only-app-key")

# Neutralise dotenv before anything can call it.
#
# utils/config.py runs load_dotenv(override=True) at import, which re-reads the
# operator's .env and overwrites the assignments below. Whether that happens
# depends purely on which module a given test imports first, so the suite wrote
# to the isolated databases on some runs and to the real ones on others -- the
# Flow QA tests putting seven workflows into the operator's Flow Editor, needing
# manual deletion. Disabling the loader here is confined to the test harness and
# makes the isolation below hold whatever the import order turns out to be.
import dotenv

dotenv.load_dotenv = lambda *args, **kwargs: False
dotenv.main.load_dotenv = dotenv.load_dotenv

# Every port and bus address on a fresh loopback port of this session's own,
# and no connection to the ports a running OpenAlgo holds.
#
# A running OpenAlgo's websocket proxy binds the ZeroMQ bus on ZMQ_PORT and
# every publisher connects to it. A test that stores or revokes a broker login
# publishes CACHE_INVALIDATE_* for its user, and on the default port that
# reaches a developer's running app and drops the cached session of any user
# with the same name. HOST_SERVER and FLASK_PORT name the running app itself,
# which holds the developer's broker session, so a test that posts to it
# places real orders. The ports the starting environment names are read
# before they are replaced, and the session's own never land on one. Set
# before the first app import, since most of these are read at import, and
# inherited by every child process a test starts.
from live_app_guard import install, named_ports  # noqa: E402

from utils.isolated_ports import DEFAULT_PORTS, isolate  # noqa: E402


def _guard_the_running_app():
    named = named_ports(os.environ)
    own = isolate()
    while {int(own[name]) for name in DEFAULT_PORTS} & named:
        own = isolate()
    return install(named)


_live_app_guard = _guard_the_running_app()


def _fail_on_refusal(report) -> None:
    refused = _live_app_guard.take_unreported()
    if refused and not report.failed:
        report.outcome = "failed"
        report.longrepr = "\n".join(refused)


@pytest.hookimpl(hookwrapper=True)
def pytest_make_collect_report(collector):
    """A module that reached for a running OpenAlgo while it was imported fails, even if it caught the refusal."""
    outcome = yield
    _fail_on_refusal(outcome.get_result())


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    """A test that reached for a running OpenAlgo fails, even if it caught the refusal."""
    outcome = yield
    _fail_on_refusal(outcome.get_result())


def pytest_terminal_summary(terminalreporter):
    if _live_app_guard.refusals:
        terminalreporter.section("connections refused to a running OpenAlgo")
        for refusal in _live_app_guard.refusals:
            terminalreporter.write_line(refusal)


# Bind ``openalgo`` to the installed SDK before pytest sets up the repository
# root. The root carries an ``__init__.py``, so pytest imports it as a package
# named ``openalgo`` during setup and puts its parent directory first on
# sys.path. A module that first imported ``openalgo.ta`` after that point got
# the repository instead of the SDK, and every agent toolkit built on it was
# silently skipped, so whether a test saw the market tools depended on which
# test had happened to import the SDK first. Production never has the parent
# directory on sys.path; this is confined to the test harness.
import openalgo  # noqa: E402,F401

# Assigned unconditionally: test isolation must not be overridable from the
# environment.
os.environ["DATABASE_URL"] = "sqlite:///db/openalgo-test.db"
os.environ["SANDBOX_DATABASE_URL"] = "sqlite:///db/sandbox-test.db"
os.environ["LOGS_DATABASE_URL"] = "sqlite:///db/logs-test.db"
os.environ["LATENCY_DATABASE_URL"] = "sqlite:///db/latency-test.db"

# utils.logging calls setup_logging() at import time and always attaches a JSON
# handler on $LOG_DIR/errors.jsonl, so every error a test deliberately provokes
# was appended to the operator's production log -- the file CLAUDE.md names as
# the first place to look when debugging. Worse, setup_logging truncates that
# file to its last 1000 lines on startup, so a test run could evict real errors.
os.environ["LOG_DIR"] = "log/test"

# The agent's own key goes to an owner-only file beside the test database,
# never into the developer's Windows Credential Manager or macOS Keychain.
os.environ["AGENT_VAULT_STORE"] = "file"
os.environ.pop("AGENT_VAULT_DIR", None)

# utils.broker_keys reads the .env file itself to learn which broker .env sets
# (os.environ holds whichever broker was logged in last). Point it at a file
# that does not exist, so no test reads the operator's broker keys and every
# test starts with no .env broker. A test that needs one writes its own file
# and points env_file_path at it.
from pathlib import Path  # noqa: E402

import utils.broker_keys as _broker_keys  # noqa: E402

_broker_keys.env_file_path = lambda: Path(__file__).resolve().parent / "__no_env_file_for_tests__"
_broker_keys._STARTUP_VALUES = dict.fromkeys(_broker_keys.ENV_VARS.values())


@pytest.fixture(autouse=True)
def _device_settings_read_afresh():
    """No test reads the device sign-in settings another test stored or cached.

    They are cached per process (utils/device_auth/settings.py), and a test's
    database is a file of its own, so a copy left by one test would answer the
    next one's read. Only when a test has imported the module.
    """
    import sys

    module = sys.modules.get("utils.device_auth.settings")
    if module is not None:
        module._reset_for_tests()
    yield
    module = sys.modules.get("utils.device_auth.settings")
    if module is not None:
        module._reset_for_tests()


@pytest.fixture(autouse=True)
def _agent_turn_context_read_afresh():
    """No test's chat turn uses a bot context another test's turn held.

    Conversation and bot ids restart in each test's database, so a held copy
    would answer the next test's turn. Only when a test has imported the module.
    """
    import sys

    module = sys.modules.get("services.agent.turn_context")
    if module is not None:
        module._reset_for_tests()
    yield


@pytest.fixture
def rollover_half_a_day_away(monkeypatch):
    """The daily session rollover twelve hours from now, so a sign-in stamped
    with the real clock lasts the whole test."""
    from datetime import datetime, timedelta

    import pytz

    later = datetime.now(pytz.timezone("Asia/Kolkata")) + timedelta(hours=12)
    monkeypatch.setenv("SESSION_EXPIRY_TIME", later.strftime("%H:%M"))


@pytest.fixture(autouse=True)
def _free_the_broker_login_slot():
    """A test that stops while a login holds the broker slot must not refuse the next one's.

    Nor may a test's staged or pinned keys (a token read outside a request
    pins for a minute), or the record of what it published, reach the next:
    every test runs in the same thread and context.
    """
    _broker_keys._slot.update(broker=None, holders=set(), until=0.0)
    _broker_keys._staged.set(None)
    _broker_keys._published["state"] = None
    yield
    _broker_keys._staged.set(None)
    _broker_keys._published["state"] = None


# These are manual diagnostics, not pytest modules. test_bot_web.py starts the
# Telegram bot from its module body. The WebSocket scripts require a live proxy,
# operator API key and timed terminal interaction; their ``test_*`` helpers take
# ordinary arguments rather than fixtures. The order scripts place real orders,
# or switch analyzer mode, on the running instance with the operator's
# OPENALGO_API_KEY, and the Telegram chart script writes a linked user, so a
# pytest run must never start them. The option, Telegram alert and strategy
# editor scripts post to the running instance at 127.0.0.1:5000, and the mstock
# script places orders there whenever OPENALGO_API_KEY is set; the guard above
# refuses each of those connections.
#
# Keep the scripts runnable directly while preventing collection from starting
# external services or misclassifying their function parameters as fixtures.
collect_ignore = [
    "test_all_order_types_execution.py",
    "test_analyzer_toggle_restriction.py",
    "test_bot_web.py",
    "test_mstock.py",
    "test_multi_option_greeks_api.py",
    "test_option_greeks_api.py",
    "test_option_symbol_api.py",
    "test_options_multiorder_api.py",
    "test_options_order_api.py",
    "test_python_editor.py",
    "test_telegram_alert_api.py",
    "test_telegram_charts.py",
    "test_websocket.py",
    "test_websocket_service.py",
]


# The OpenScript state files, kept out of the operator's own.
#
# Three files under strategies/ say what each deployment runs on, which
# deployments a trader means to have running, and what has been asked of a run
# that is still going. They are the same class of thing as the databases and the
# log above: a test that writes one is writing a trader's own state.
#
# This is not hypothetical. The runner blueprint restores schedules and runs at
# import, which reads the running file, and a run recorded there whose process
# has gone is started again or dropped. A suite run on a machine with live
# strategies cleared the record of every one of them, so the next restart of the
# real application brought none of them back.
#
# Reassigned rather than configured, because these are not settings: nothing an
# operator installs should have a knob for where a trader's strategies live.
def _isolate_openscript_state() -> None:
    from pathlib import Path

    here = Path("strategies") / "test"
    here.mkdir(parents=True, exist_ok=True)

    from services import openscript_commands, openscript_run_config, openscript_running

    openscript_run_config.CONFIG_FILE = here / "openscript_run_configs.json"
    openscript_running.STATE_FILE = here / "openscript_running.json"
    openscript_commands.COMMAND_FILE = here / "openscript_commands.json"

    import blueprints.openscript_runner as runner_blueprint

    runner_blueprint.SCHEDULES_FILE = here / "openscript_runner_schedules.json"


_isolate_openscript_state()


# A fake sleep for one module, never for the whole interpreter.
#
# ``monkeypatch.setattr(module.time, "sleep", fake)`` looks local but is not:
# ``module.time`` is the one shared ``time`` module, so every thread in the
# process gets the fake. The suite shares one interpreter with threads earlier
# tests left running, and chartink's order loop idles on ``time.sleep(0.1)``.
# Given a recorder, that loop spun at full speed appending 0.1 to the test's
# list, the test's ``assert slept == []`` failed on millions of entries, and
# formatting that failure while the loop held the GIL ran past the 120s timeout
# (gthread-migration on main, run 38561590951).
#
# This swaps the module's own ``time`` name for a proxy instead: the fake
# answers ``sleep`` and everything else is the real module.
class _ModuleTime:
    def __init__(self, sleep):
        self.sleep = sleep

    def __getattr__(self, name):
        import time

        return getattr(time, name)


@pytest.fixture
def module_sleep(monkeypatch):
    """Return ``patch(module, fake)``, which fakes ``time.sleep`` for that module only."""
    import time

    def patch(module, fake):
        current = getattr(module, "time", None)
        assert current is time or isinstance(current, _ModuleTime), (
            f"{module.__name__} does not reach sleep through 'import time'"
        )
        monkeypatch.setattr(module, "time", _ModuleTime(fake))
        return fake

    return patch
