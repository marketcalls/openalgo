"""Flask apps for a suite: the blueprints it tests, a signed-in test client, or real HTTP on a free port.

Build the app after :func:`evals.common.world.prepare`, since the blueprints
import the database modules.
"""

from __future__ import annotations

import secrets
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from flask import Blueprint, Flask
from flask.testing import FlaskClient

IST = ZoneInfo("Asia/Kolkata")
DEFAULT_USER = "evals"


def blueprint_app(*blueprints: Blueprint, name: str = "openalgo-evals") -> Flask:
    """A Flask app with ``blueprints`` and a stub ``auth.login`` for their sign-in redirects.

    CSRF is off and the secret key is new for each app.
    """
    app = Flask(name)
    app.config.update(TESTING=True, SECRET_KEY=secrets.token_hex(16), WTF_CSRF_ENABLED=False)
    for blueprint in blueprints:
        app.register_blueprint(blueprint)
    if "auth" not in app.blueprints:
        auth_stub = Blueprint("auth", __name__)
        auth_stub.add_url_rule("/login", "login", lambda: "login")
        app.register_blueprint(auth_stub)
    return app


def sign_in(client: FlaskClient, user: str = DEFAULT_USER) -> FlaskClient:
    """Write the three session keys ``utils.session`` checks, stamped with the real clock.

    Call it again before a request that may come after the daily session
    rollover; a long run otherwise ends signed out.
    """
    with client.session_transaction() as cookie:
        cookie["logged_in"] = True
        cookie["user"] = user
        cookie["login_time"] = datetime.now(IST).isoformat()
    return client


def signed_in_client(app: Flask, user: str = DEFAULT_USER) -> FlaskClient:
    return sign_in(app.test_client(), user)


@contextmanager
def served(app: Flask, host: str = "127.0.0.1") -> Iterator[str]:
    """Serve ``app`` over real HTTP on a free loopback port; yields its base URL.

    For a suite that needs real sockets: a client library, a browser, or
    timings that include the HTTP stack.
    """
    from werkzeug.serving import make_server

    server: Any = make_server(host, 0, app, threaded=True)
    thread = threading.Thread(target=server.serve_forever, name="evals-served-app", daemon=True)
    thread.start()
    try:
        yield f"http://{host}:{server.server_port}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=10)
