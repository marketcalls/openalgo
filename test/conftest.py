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

# agno posts usage telemetry from a daemon thread through its own httpx client,
# which outlives the test that built the agent and reaches any test that patches
# httpx for the whole process.
os.environ["AGNO_TELEMETRY"] = "false"

# Importing app.py starts the update check, which asks GitHub for the latest
# release. A test that wants it on sets the switch itself.
os.environ["OPENALGO_UPDATE_CHECK"] = "False"

# utils.broker_keys reads the .env file itself to learn which broker .env sets
# (os.environ holds whichever broker was logged in last). Point it at a file
# that does not exist, so no test reads the operator's broker keys and every
# test starts with no .env broker. A test that needs one writes its own file
# and points env_file_path at it.
from pathlib import Path  # noqa: E402

import utils.broker_keys as _broker_keys  # noqa: E402

_broker_keys.env_file_path = lambda: Path(__file__).resolve().parent / "__no_env_file_for_tests__"
_broker_keys._STARTUP_VALUES = dict.fromkeys(_broker_keys.ENV_VARS.values())


def _line_feed_tokenizers() -> None:
    """Point every test's LiteLLM at the LF copies of its tiktoken encodings the app uses.

    LiteLLM's Windows wheel ships them with CRLF line endings; tiktoken 0.14
    deletes each on its hash check and downloads it again, which CI's runners
    reach unreliably. Found without importing LiteLLM, which would read them.
    """
    import importlib.util

    from services.agent import litellm_tokenizers

    spec = importlib.util.find_spec("litellm")
    if spec is None or not spec.submodule_search_locations:
        return
    bundled = Path(spec.submodule_search_locations[0]) / "litellm_core_utils" / "tokenizers"
    litellm_tokenizers.use_line_feed_copies(bundled, litellm_tokenizers.CACHE_DIR)


_line_feed_tokenizers()


def _migration_scripts_leave_the_lock_wait_alone() -> None:
    """Let a migration script imported by a test change no other test's database.

    Importing ``upgrade/_pragmas.py`` makes every SQLite connection of the process
    wait 15 seconds for a lock inside SQLite. A migration is a process of its own
    and the app never loads it, but here every test after the import would get that
    wait, and one that holds a lock on purpose would run into its time limit.
    ``database``, which the imports above load, gives each connection the app's
    pragmas already.
    """
    import sys
    import types

    sys.modules["_pragmas"] = types.ModuleType("_pragmas")


_migration_scripts_leave_the_lock_wait_alone()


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


@pytest.fixture(autouse=True)
def _agent_media_links_forgotten():
    """No test's show_media finds an address another test's connector answered with.

    Conversation ids restart in each test's database, so a recorded address
    would be offered to the next test's chat. Only when a test has imported the module.
    """
    import sys

    module = sys.modules.get("services.agent.media_links")
    if module is not None:
        module._reset_for_tests()
    yield


@pytest.fixture(autouse=True)
def _agent_background_runs_forgotten():
    """No test's background run waits behind, or is spaced from, another test's.

    The run queue keeps its running slots, its waiting runs and its last start
    per process, and every test runs on the same clock. Only when a test has
    imported the module.
    """
    import sys

    module = sys.modules.get("services.agent.run_queue")
    if module is not None:
        module._reset_for_tests()
    yield


@pytest.fixture
def background_starts_not_spaced(monkeypatch):
    """Background runs start with no time between them, for a test that starts
    several at one instant and is not about the spacing."""
    from datetime import timedelta

    from services.agent import run_queue

    monkeypatch.setattr(run_queue, "START_SPACING", timedelta(0))


def _is_loopback(host) -> bool:
    import ipaddress

    if host is None:
        return True
    if isinstance(host, bytes):
        host = host.decode("ascii", "replace")
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host.split("%")[0]).is_loopback
    except ValueError:
        return False


@pytest.fixture
def offline(monkeypatch):
    """No name lookup or connection past loopback; a test that tried one fails.

    A broker's real API answered CI's runners with a Cloudflare 504 a minute
    late, long enough for a test's rate window to reopen and send an order.
    """
    import socket

    reached: list[str] = []
    real_getaddrinfo = socket.getaddrinfo
    real_connect = socket.socket.connect
    real_connect_ex = socket.socket.connect_ex

    def refuse(host) -> None:
        reached.append(str(host))
        raise OSError(f"tests do not reach the network: {host}")

    def getaddrinfo(host, *args, **kwargs):
        if not _is_loopback(host):
            refuse(host)
        return real_getaddrinfo(host, *args, **kwargs)

    def connect(sock, address):
        if isinstance(address, tuple) and not _is_loopback(address[0]):
            refuse(address[0])
        return real_connect(sock, address)

    def connect_ex(sock, address):
        if isinstance(address, tuple) and not _is_loopback(address[0]):
            refuse(address[0])
        return real_connect_ex(sock, address)

    monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)
    monkeypatch.setattr(socket.socket, "connect", connect)
    monkeypatch.setattr(socket.socket, "connect_ex", connect_ex)
    yield
    assert not reached, f"the test reached the network: {sorted(set(reached))}"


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


_LIMITER: list = []


@pytest.fixture(autouse=True)
def _login_windows_read_afresh():
    """No test's request is refused on hits another file already made.

    ``limiter.py`` holds one process-wide Flask-Limiter. Once any file calls
    ``init_app`` the extension stays ``initialized`` and ``enabled`` for the
    whole run, so the per-route check fires on every later app's posts --
    even an app that never inits the limiter itself -- and counts them
    against one ``memory://`` window for 127.0.0.1. A file making more calls
    than a route allows in an hour (test_broker_keys posts ~50 broker logins
    against ``25 per hour``; test_password_reset_grants exceeds the ``15 per
    hour`` reset limit) is then refused with 429s, and a file that flips
    RATELIMIT_ENABLED off without restoring switches enforcement off for the
    rest of the run. Only when a test has imported the module.
    """
    import sys

    module = sys.modules.get("limiter")
    if module is not None:
        if not _LIMITER:
            _LIMITER.append(module.limiter.enabled)
        module.limiter.initialized = False
        module.limiter.enabled = _LIMITER[0]
        if getattr(module.limiter, "_storage", None) is not None:
            module.limiter.reset()
    yield
    module = sys.modules.get("limiter")
    if module is not None and _LIMITER:
        module.limiter.initialized = False
        module.limiter.enabled = _LIMITER[0]
        if getattr(module.limiter, "_storage", None) is not None:
            module.limiter.reset()


@pytest.fixture(autouse=True)
def _database_urls_stay_the_test_databases():
    """Every engine created during a test binds the isolated test files.

    The URLs are assigned at collection, not defaulted, so a module body or a
    test that rewrites one for its own run must not decide where the next
    file's engines write: a DATABASE_URL left at ``sqlite:///:memory:`` had
    every later import building engines on a fresh empty database -- SQLite
    hands each pooled connection a brand-new :memory:, so the next query saw
    tables that were never created.
    """
    os.environ["DATABASE_URL"] = "sqlite:///db/openalgo-test.db"
    os.environ["SANDBOX_DATABASE_URL"] = "sqlite:///db/sandbox-test.db"
    os.environ["LOGS_DATABASE_URL"] = "sqlite:///db/logs-test.db"
    os.environ["LATENCY_DATABASE_URL"] = "sqlite:///db/latency-test.db"
    yield


_AUTH_STORE: list = []


@pytest.fixture(autouse=True)
def _auth_store_is_the_test_store():
    """auth_db's engine, session and query stay the ones bound at collection.

    A test that points them at a store of its own must hand them back: every
    later file's auth rows would go to a database nothing else reads.
    test_orphaned_apikey's setup_test_db leaves auth_db on an in-memory
    SQLite. Only when a test has imported the module.
    """
    import sys

    module = sys.modules.get("database.auth_db")
    if module is not None:
        if not _AUTH_STORE:
            _AUTH_STORE.append((module.engine, module.db_session, module.Base.__dict__["query"]))
        module.engine, module.db_session, module.Base.query = _AUTH_STORE[0]
    yield
    module = sys.modules.get("database.auth_db")
    if module is not None and _AUTH_STORE:
        module.engine, module.db_session, module.Base.query = _AUTH_STORE[0]


# These are manual diagnostics, not pytest modules. test_bot_web.py starts the
# Telegram bot from its module body. The WebSocket scripts require a live proxy,
# operator API key and timed terminal interaction; their ``test_*`` helpers take
# ordinary arguments rather than fixtures. The order scripts place real orders,
# or switch analyzer mode, on the running instance with the operator's
# OPENALGO_API_KEY, and the Telegram chart script writes a linked user, so a
# pytest run must never start them. The others call whatever answers on
# 127.0.0.1:5000 with a placeholder key, often the trader's own app, where it
# can trip the invalid-key IP ban, or a broker's real API;
# test_manual_scripts_not_collected.py finds new ones. test_telegram_bot.py
# starts the stored bot and polls until interrupted, and the ``test_*`` helpers
# of test_rate_limits_mock.py take ordinary arguments rather than fixtures.
#
# Keep the scripts runnable directly while preventing collection from starting
# external services or misclassifying their function parameters as fixtures.
collect_ignore = [
    "test_all_order_types_execution.py",
    "test_analyzer_toggle_restriction.py",
    "test_bot_web.py",
    "test_broker.py",
    "test_broker_integration.py",
    "test_broker_protocol.py",
    "test_csrf.py",
    "test_flattrade_protocol.py",
    "test_greeks_live.py",
    "test_http_protocol.py",
    "test_mstock.py",
    "test_multi_option_greeks_api.py",
    "test_option_greeks_api.py",
    "test_option_symbol_api.py",
    "test_options_multiorder_api.py",
    "test_options_order_api.py",
    "test_python_editor.py",
    "test_rate_limits_mock.py",
    "test_telegram_alert_api.py",
    "test_telegram_bot.py",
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
