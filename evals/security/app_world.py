"""The whole OpenAlgo app, built from ``app.py``'s own ``create_app`` in a scratch world.

``app.py`` does a great deal at import: it reads and rewrites ``.env``, builds
the app, starts the websocket proxy, the cache restore and the drain watcher.
None of that may happen in an eval. So the module's imports, constants and
functions are executed here and nothing else, and ``create_app`` is called with
its background starters replaced: the app it returns has every route, hook,
error handler, CSRF exemption and rate limit of the real one, and starts no
thread, socket or broker session.

Call :func:`evals.common.world.prepare` first, as for any suite.
"""

from __future__ import annotations

import ast
import os
import re
import secrets
import sys
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import httpx
from flask import Flask
from flask.testing import FlaskClient

REPO = Path(__file__).resolve().parents[2]
APP_PY = REPO / "app.py"
SAMPLE_ENV = REPO / ".sample.env"
IST = ZoneInfo("Asia/Kolkata")

USER = "evals-owner"
PASSWORD = "Evals-Owner-Pass-1!"
PUBLIC_MCP_URL = "https://mcp.openalgo.test"

#: Calls at the top of app.py that touch the operator's files or the disk.
_SKIPPED_CALLS = frozenset({"load_and_check_env_variables", "_ensure_db_directory"})
#: Starters create_app calls that run threads or reach a broker.
_IDLE_STARTERS = ("start_broker_keepalive", "init_latency_monitoring", "init_health_monitoring")
_RATE_LIMIT_KEY = re.compile(r"^\s*([A-Z_]*RATE_LIMIT[A-Z_]*)\s*=\s*['\"]?([^'\"#\n]*)['\"]?")


@dataclass
class AppWorld:
    """The built app, its namespace from ``app.py``, and the owner's credentials."""

    app: Flask
    namespace: dict[str, Any]
    api_key: str = ""
    broker_token: str = ""

    def client(self) -> FlaskClient:
        return self.app.test_client()

    def signed_in(self, user: str = USER) -> FlaskClient:
        """A client whose session cookie holds a signed-in, broker-logged-in owner."""
        client = self.app.test_client()
        with client.session_transaction() as cookie:
            cookie["logged_in"] = True
            cookie["user"] = user
            cookie["login_time"] = datetime.now(IST).isoformat()
            cookie["broker"] = "zerodha"
        return client

    def restore_owner(self) -> None:
        """Give the owner back the API key and broker session a sweep may have revoked (a GET logout revokes both)."""
        from database.auth_db import upsert_api_key, upsert_auth

        upsert_api_key(USER, self.api_key)
        upsert_auth(USER, self.broker_token, "zerodha")


def sample_rate_limits(path: Path = SAMPLE_ENV) -> dict[str, str]:
    """The rate limits a new install runs with, read from ``.sample.env``."""
    limits: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        match = _RATE_LIMIT_KEY.match(line)
        if match and match.group(2).strip():
            limits[match.group(1)] = match.group(2).strip()
    return limits


def app_environment(root: Path, host_server: str = "") -> dict[str, str]:
    """What the scratch app is configured with: a new install's limits, MCP on, no debug.

    The ports and bus addresses are the framework's (``evals.common.world.prepare``
    isolates them before the app is built); ``host_server`` overrides the
    app's own address, for a build that must be served over https. The MCP
    OAuth signing keys go into ``root``: their default folder is ``keys/`` in
    the checkout.
    """
    return {
        "MCP_OAUTH_KEYS_DIR": str(root / "keys"),
        **sample_rate_limits(),
        "MCP_HTTP_ENABLED": "True",
        "MCP_PUBLIC_URL": PUBLIC_MCP_URL,
        "FLASK_DEBUG": "False",
        "FLASK_ENV": "production",
        "CSRF_ENABLED": "TRUE",
        "CORS_ENABLED": "FALSE",
        **({"HOST_SERVER": host_server} if host_server else {}),
    }


def _app_module_body(source: str) -> list[ast.stmt]:
    """app.py up to ``app = create_app()``, without the calls that touch ``.env`` or the disk."""
    kept: list[ast.stmt] = []
    for node in ast.parse(source).body:
        if isinstance(node, ast.Assign) and any(
            isinstance(target, ast.Name) and target.id == "app" for target in node.targets
        ):
            break
        if isinstance(node, ast.If):
            continue
        if (
            isinstance(node, ast.Expr)
            and isinstance(node.value, ast.Call)
            and getattr(node.value.func, "id", "") in _SKIPPED_CALLS
        ):
            continue
        kept.append(node)
    return kept


def _function(tree: ast.Module, name: str) -> ast.FunctionDef:
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name == name:
            return node
    raise LookupError(f"app.py has no function {name}")


def database_initialisers(namespace: dict[str, Any]) -> list[Callable[[], Any]]:
    """The table creators ``setup_environment`` runs, read from app.py so the list never drifts."""
    tree = ast.parse(APP_PY.read_text(encoding="utf-8"))
    init = _function(tree, "_init_databases_and_schedulers")
    local = dict(namespace)
    for node in ast.walk(init):
        if isinstance(node, ast.ImportFrom):
            exec(compile(ast.Module(body=[node], type_ignores=[]), str(APP_PY), "exec"), local)  # noqa: S102  # app.py's own import lines, run as written
    for node in ast.walk(init):
        if isinstance(node, ast.Assign) and any(
            isinstance(target, ast.Name) and target.id == "db_init_functions"
            for target in node.targets
        ):
            pairs = eval(compile(ast.Expression(node.value), str(APP_PY), "eval"), local)  # noqa: S307  # a literal list of (name, function) from app.py
            return [function for _name, function in pairs]
    raise LookupError("app.py no longer lists db_init_functions")


def _quiet_starters(namespace: dict[str, Any]) -> None:
    import portfolio
    import services.order_update_service as order_updates

    for name in _IDLE_STARTERS:
        namespace[name] = _idle
    namespace["is_react_frontend_available"] = lambda: True
    order_updates.start_order_update_adapters_on_boot = _idle
    portfolio.warm_analytics = _idle


def _idle(*_args: Any, **_kwargs: Any) -> None:
    return None


def build(root: Path, host_server: str = "") -> AppWorld:
    """The app with every blueprint registered, its tables created and an owner with an API key.

    The owner also has a broker session, so a request with the right key gets
    past the key check and a probe with a wrong one is not refused for lack of
    a broker.
    """
    root.mkdir(parents=True, exist_ok=True)
    os.environ.update(app_environment(root, host_server))
    _without_native_network_clients()
    _broker_calls_answered_here()
    namespace: dict[str, Any] = {"__name__": "openalgo_app_for_evals", "__file__": str(APP_PY)}
    body = _app_module_body(APP_PY.read_text(encoding="utf-8"))
    exec(compile(ast.Module(body=body, type_ignores=[]), str(APP_PY), "exec"), namespace)  # noqa: S102  # app.py itself, minus its start-up side effects
    _quiet_starters(namespace)
    app: Flask = namespace["create_app"]()
    for initialise in database_initialisers(namespace):
        initialise()
    app.db_ready.set()  # type: ignore[attr-defined]  # create_app sets it on the app object
    api_key, broker_token = _owner_with_key()
    _one_listed_symbol()
    return AppWorld(app=app, namespace=namespace, api_key=api_key, broker_token=broker_token)


#: Python packages whose network code is native, so the network guard, which
#: closes Python's sockets, cannot see what they reach: wars (the WhatsApp
#: client, in Rust) connects to WhatsApp's servers when pairing starts.
NATIVE_NETWORK_CLIENTS = ("wars",)


def _without_native_network_clients() -> None:
    """Make each native client fail to import, as on an install without it, so no route can start one."""
    for name in NATIVE_NETWORK_CLIENTS:
        sys.modules[name] = None  # type: ignore[assignment]  # None in sys.modules makes import raise ImportError


#: What every broker call through the shared HTTP client is answered with.
NO_BROKER_ANSWER = {"status": "error", "message": "No broker is reachable in a hermetic eval run"}


def _no_broker(_request: httpx.Request) -> httpx.Response:
    return httpx.Response(503, json=NO_BROKER_ANSWER)


def _broker_calls_answered_here() -> None:
    """Point ``utils.httpx_client``'s shared client at a stand-in that answers 503, so a broker call never looks a host up.

    A route a sweep reaches with the owner's broker session (funds on the
    dashboard, a master contract reload) then fails as on a broker outage
    instead of tripping the network guard.
    """
    from utils import httpx_client
    from utils.lazy import LazyInit

    if not isinstance(getattr(httpx_client, "_client", None), LazyInit):
        raise RuntimeError("utils.httpx_client no longer keeps its shared client in _client")
    stand_in = httpx.Client(transport=httpx.MockTransport(_no_broker))
    httpx_client._client = LazyInit(lambda: stand_in, name="httpx-client")  # noqa: SLF001  # the one shared client every broker module calls


def _one_listed_symbol() -> None:
    """SBIN on NSE in the master contract, so an endpoint that looks a symbol up first reaches its key check."""
    from database.symbol import SymToken, db_session

    db_session.add(
        SymToken(
            symbol="SBIN",
            brsymbol="SBIN",
            name="STATE BANK OF INDIA",
            exchange="NSE",
            brexchange="NSE",
            token="3045",
            expiry="",
            strike=0.0,
            lotsize=1,
            instrumenttype="EQ",
            tick_size=0.05,
        )
    )
    db_session.commit()


def _owner_with_key() -> tuple[str, str]:
    from database.auth_db import upsert_api_key, upsert_auth
    from database.user_db import add_user

    add_user(USER, "owner@openalgo.test", PASSWORD, is_admin=True)
    key = secrets.token_hex(32)
    upsert_api_key(USER, key)
    broker_token = secrets.token_hex(24)
    upsert_auth(USER, broker_token, "zerodha")
    return key, broker_token
