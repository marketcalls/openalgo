"""The login suite's world: OpenAlgo's sign-in routes on a scratch install with one owner.

The app holds the blueprints a sign-in touches (``/auth``, the broker
callbacks, ``/apikey``, Broker Configuration, ``/api/v1`` and device sign-in)
wrapped the way ``create_app`` wraps them: its cookie and CSRF settings, its
CSRF protection and exemptions, the rate limiter and its own session hooks,
read from ``app.py`` (:mod:`evals.common.app_hooks`). Brokers are fakes
(:mod:`evals.login.fakes`). Every case starts from :meth:`LoginWorld.fresh`:
no sign-in, no session, no rate limit used, one owner with a password, a TOTP
secret, an API key and saved keys for the fake brokers.
"""

from __future__ import annotations

import re
import secrets
import socket
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

from flask import Blueprint, Flask
from werkzeug.test import TestResponse

from evals.login.browser import Browser
from evals.login.fakes import SAVED_KEYS, FakeBrokers

REPO = Path(__file__).resolve().parents[2]
OWNER = "evals-owner"
EMAIL = "owner@openalgo.test"
PASSWORD = "Evals-Owner-Pass-1!"
NEW_PASSWORD = "Evals-New-Pass-2@"
HOST_SERVER = "http://127.0.0.1:5000"
#: The brokers a login case uses, then those whose key layout the credential case checks.
BROKERS = (
    "zerodha",
    "dhan",
    "compositedge",
    "flattrade",
    "fivepaisa",
    "shoonya",
    "tradesmart",
    "zebu",
)
HOOKS = ("drop_ended_sessions", "check_session_expiry", "csrf_error")
_SAMPLE_LIMITS = (
    "LOGIN_RATE_LIMIT_MIN",
    "LOGIN_RATE_LIMIT_HOUR",
    "RESET_RATE_LIMIT",
    "API_RATE_LIMIT",
)
_SAMPLE_LINE = re.compile(r"^\s*([A-Z_]+)\s*=\s*['\"]?([^'\"#\n]*)['\"]?")


def free_port() -> int:
    """A loopback port nothing listens on now."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


def sample_settings(path: Path = REPO / ".sample.env") -> dict[str, str]:
    """The sign-in rate limits a new install runs with, read from ``.sample.env``."""
    found = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        match = _SAMPLE_LINE.match(line)
        if match and match.group(1) in _SAMPLE_LIMITS:
            found[match.group(1)] = match.group(2).strip()
    return found


#: Settings a case may change, put back before the next one.
CASE_SETTINGS = {
    "HOST_SERVER": HOST_SERVER,
    "SESSION_EXPIRY_TIME": "03:00",
    "DISABLE_SESSION_EXPIRY": "false",
    "TRUST_PROXY_HEADERS": "FALSE",
}


def environment() -> dict[str, str]:
    """A new install's sign-in settings, the fake brokers, and a bus and proxy port of this world's own."""
    return {
        **sample_settings(),
        **CASE_SETTINGS,
        "VALID_BROKERS": ",".join(BROKERS),
        "CSRF_ENABLED": "TRUE",
        "ZMQ_HOST": "127.0.0.1",
        "ZMQ_PORT": str(free_port()),
        "WEBSOCKET_HOST": "127.0.0.1",
        "WEBSOCKET_PORT": str(free_port()),
    }


def build_app(name: str = "openalgo-login-evals", *, machine_routes: bool = True) -> Flask:
    """The sign-in blueprints wrapped as ``create_app`` wraps them, with ``HOST_SERVER`` as set now.

    ``machine_routes`` adds ``/api/v1``, device sign-in and the live feed's
    Socket.IO. Those attach to their blueprint or extension once per process,
    so a second app in the same run is built without them.
    """
    from flask_wtf.csrf import CSRFProtect

    from blueprints.apikey import api_key_bp
    from blueprints.auth import auth_bp
    from blueprints.brlogin import brlogin_bp
    from blueprints.broker_config import broker_config_bp
    from evals.common.app_hooks import lift_create_app
    from limiter import limiter

    app = Flask(name)
    csrf = CSRFProtect(app)
    limiter.init_app(app)
    lift_create_app(app, hook_names=HOOKS)
    if machine_routes:
        from extensions import socketio
        from restx_api import api_v1_bp
        from utils.device_auth.startup import init_device_auth

        socketio.init_app(app)
        app.register_blueprint(api_v1_bp)
        csrf.exempt(api_v1_bp)
        init_device_auth(app, csrf, api_v1_bp)
    for blueprint in (auth_bp, api_key_bp, brlogin_bp, broker_config_bp):
        app.register_blueprint(blueprint)
    csrf.exempt(app.view_functions["brlogin.broker_callback"])
    app.register_blueprint(_dashboard_stub())
    return app


def _dashboard_stub() -> Blueprint:
    stub = Blueprint("dashboard_bp", __name__)
    stub.add_url_rule("/dashboard", "dashboard", lambda: "dashboard")
    return stub


def create_tables() -> None:
    from database import auth_db, broker_keys_db, device_auth_db, settings_db, traffic_db, user_db

    device_auth_db.init_db()
    auth_db.init_db()
    user_db.init_db()
    broker_keys_db.ensure_broker_keys_tables_exists()
    settings_db.init_db()
    traffic_db.init_logs_db()


def _wipe(metadata: Any, engine: Any, keep: frozenset[str] = frozenset()) -> None:
    with engine.begin() as connection:
        for table in reversed(metadata.sorted_tables):
            if table.name not in keep:
                connection.execute(table.delete())


@dataclass
class LoginWorld:
    """The built app, the fake brokers and the owner's secrets for the case running now."""

    app: Flask
    root: Path
    fakes: FakeBrokers = field(default_factory=FakeBrokers)
    totp_secret: str = ""
    api_key: str = ""
    secrets_seen: list[str] = field(default_factory=list)
    proxy: Any = None

    def feed_proxy(self) -> Any:
        """The real WebSocket proxy on this world, started the first time a case needs it."""
        from evals.login.proxy import FeedProxy

        if self.proxy is None:
            self.proxy = FeedProxy(self.root)
        return self.proxy.start()

    def close(self) -> None:
        if self.proxy is not None:
            self.proxy.close()

    def keep_secret(self, value: str) -> str:
        """Note a value no report may carry, such as a key a case generated; returns it."""
        if value:
            self.secrets_seen.append(value)
        return value

    def browser(self, address: str = "127.0.0.1", **kwargs: Any) -> Browser:
        return Browser(self.app, address=address, **kwargs)

    def fresh(self) -> None:
        """No sign-in, session, revocation, pending login, device or used rate limit; one owner."""
        import os

        from database import auth_db, broker_keys_db, device_auth_db, traffic_db, user_db
        from limiter import limiter
        from services import device_auth_service
        from utils import broker_keys
        from utils.device_auth import settings as device_settings

        for module in (user_db, auth_db, broker_keys_db, device_auth_db):
            module.db_session.remove()
        traffic_db.logs_session.remove()
        _wipe(user_db.Base.metadata, user_db.engine)
        _wipe(auth_db.Base.metadata, auth_db.engine)
        _wipe(broker_keys_db.Base.metadata, broker_keys_db.engine)
        _wipe(device_auth_db.Base.metadata, device_auth_db.engine)
        _wipe(traffic_db.LogBase.metadata, traffic_db.logs_engine)
        user_db.username_cache.clear()
        auth_db.invalidate_user_cache(OWNER)
        auth_db._session_revocation_cache.clear()  # noqa: SLF001  # a wiped table, so its cached reads go too
        device_settings._reset_for_tests()  # noqa: SLF001  # the settings row was wiped
        device_auth_service._reset_caches_for_tests()  # noqa: SLF001  # as above
        broker_keys._slot.update(broker=None, holders=set(), until=0.0)  # noqa: SLF001  # a slot a failed case held
        broker_keys._staged.set(None)  # noqa: SLF001  # as above
        broker_keys._published["state"] = None  # noqa: SLF001  # as above
        os.environ.update(CASE_SETTINGS)
        with self.app.app_context():
            limiter.reset()
        self.fakes.reset()
        self._seed_owner()
        self._device_sign_in_on()

    def reset_rate_limits(self) -> None:
        from limiter import limiter

        with self.app.app_context():
            limiter.reset()

    def _device_sign_in_on(self) -> None:
        from utils import oauth_keys
        from utils.device_auth import settings

        settings.store({**settings.current(fresh=True).values(), "enabled": True}, by="evals")
        oauth_keys.ensure_signing_key()

    def _seed_owner(self) -> None:
        from database.auth_db import upsert_api_key
        from database.broker_keys_db import save_broker_keys
        from database.user_db import add_user

        user = add_user(OWNER, EMAIL, PASSWORD, is_admin=True)
        if user is None:
            raise RuntimeError("the owner could not be created in the scratch database")
        self.totp_secret = self.keep_secret(user.get_totp_secret())
        self.api_key = self.keep_secret(secrets.token_hex(32))
        upsert_api_key(OWNER, self.api_key)
        for broker, keys in SAVED_KEYS.items():
            saved, message = save_broker_keys(broker, keys)
            if not saved:
                raise RuntimeError(f"the {broker} keys could not be saved: {message}")

    def totp(self, offset_s: int = 0) -> str:
        import time

        import pyotp

        return str(pyotp.TOTP(self.totp_secret).at(int(time.time()) + offset_s))

    def require_totp_for_login(self) -> None:
        from database.user_db import User, db_session

        user = User.query.filter_by(username=OWNER).one()
        user.totp_enabled = True
        user.totp_required_for_login = True
        user.totp_required_for_password_reset = True
        db_session.commit()

    def sign_in(
        self, browser: Browser, password: str = PASSWORD, username: str = OWNER
    ) -> TestResponse:
        """The password step, as the login page sends it: a form with the page's CSRF token."""
        token = browser.csrf()
        return browser.post(
            "/auth/login",
            data={"username": username, "password": password, "csrf_token": token},
        )

    def start_broker_login(
        self, browser: Browser, broker: str = "zerodha"
    ) -> tuple[TestResponse, str]:
        """Select Broker's Connect: the address the server builds, and the state on it."""
        answer = browser.post_checked("/auth/broker/login", json={"broker": broker})
        url = str((answer.get_json(silent=True) or {}).get("url", ""))
        return answer, state_in(url)

    def broker_return(
        self, browser: Browser, state: str, *, code: str = "evals-code"
    ) -> TestResponse:
        """Zerodha sending the browser back with a request token and the state it was given."""
        return browser.get(f"/zerodha/callback?request_token={code}&state={state}")

    def broker_login(self, browser: Browser, broker: str = "zerodha") -> TestResponse:
        started, state = self.start_broker_login(browser, broker)
        if started.status_code != 200:
            return started
        return self.broker_return(browser, state)

    def signed_in_device(self, address: str = "127.0.0.1", **kwargs: Any) -> Browser:
        """A browser past the password and a Zerodha login: a trader at the dashboard."""
        browser = self.browser(address, **kwargs)
        signed = self.sign_in(browser)
        if signed.status_code != 200:
            raise RuntimeError(
                f"the owner could not sign in: {signed.status_code} {signed.get_data(as_text=True)[:200]}"
            )
        done = self.broker_login(browser)
        if not browser.cookie().get("logged_in"):
            raise RuntimeError(
                f"the broker login did not complete: {done.status_code} {done.headers.get('Location')}"
            )
        return browser


def state_in(url: str) -> str:
    """The state a broker sign-in address carries: Zerodha's redirect_params, or the XTS return address."""
    query = parse_qs(urlparse(url).query)
    for name in ("redirect_params", "returnURL"):
        if name in query:
            inner = unquote(query[name][0])
            inner_query = inner.split("?", 1)[1] if "?" in inner else inner
            return parse_qs(inner_query).get("state", [""])[0]
    return query.get("state", [""])[0]


def build(root: Path) -> LoginWorld:
    """The world for one run of the suite. Call after :func:`evals.common.world.prepare`."""
    import os

    os.environ.update(environment())
    app = build_app()
    create_tables()
    world = LoginWorld(app=app, root=root)
    world.fakes.install(app)
    world.fresh()
    return world
