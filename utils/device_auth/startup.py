"""Device sign-in at startup: what the app registers, and what it prepares.

``app.py`` calls :func:`init_device_auth` once, right after it registers and
CSRF-exempts ``/api/v1``, and before the Remote MCP block. Device sign-in is
independent of ``MCP_HTTP_ENABLED``: it registers none of Remote MCP's routes
and changes none of its settings.

Whether it is on is the admin's switch on Admin, Device sign-in, stored in the
database and read when used (``utils/device_auth/settings.py``): off on a
fresh install and after an upgrade until the admin turns it on, and a change
takes effect without a restart. So everything is registered whatever the
switch says, and each part answers for itself while it is off:

- discovery (``GET /.well-known/openalgo-device``) says ``turned_off``, so an
  app can tell "turned off here" from an older server without the feature;
- the ``/api/v1`` gate answers a request with only a Bearer header in the
  feature's own words ("turned off", "not ready"), and a request with an API
  key runs exactly as before;
- the machine endpoints (``/oauth/device/*``, CSRF-exempt: a device holds no
  cookie) answer 404 as an install without the feature does, except that a
  device's own sign-out still works;
- the session API behind the pages (``/devices/api/*``, CSRF-checked) lists
  and signs out devices, and refuses a new approval.

Always prepared: the four device tables (the settings among them) and Remote
MCP's ``oauth_signing_keys`` table where an install never turned MCP on (that
table alone: the other MCP tables are MCP's to create), as the migration
makes them. Prepared when device sign-in is on, here at startup or when the
admin turns it on (:func:`prepare`): the signing key both share, retention,
the Docker gateway warning of ``utils/device_auth/client_ip.py``, and this
machine's own addresses for the approval page.

A preparation that fails (the database or the keys directory) leaves the app
running and device sign-in not ready: it is logged once, discovery says
``server_not_ready`` and the gate says so, rather than an app being pointed at
a sign-in that cannot finish. Saving it on again on the admin page retries.

Design: docs/prd/device-auth.md, "Configuration", "Data model and migration"
and "Backwards compatibility".
"""

from __future__ import annotations

from utils.device_auth import (
    device_auth_enabled,
    device_write_enabled,
    mark_not_prepared,
    mark_prepared,
    pepper_long_enough,
)
from utils.logging import get_logger

logger = get_logger(__name__)

#: Where the admin turns it on.
WHERE = "Admin, Device sign-in"

OFF_BY_SWITCH = (
    f"Device sign-in is off. To let the OpenAlgo mobile and TV apps sign in with a code, "
    f"turn it on in {WHERE}."
)
OFF_SHORT_PEPPER = (
    "Device sign-in cannot start: API_KEY_PEPPER in .env is shorter than 32 characters, "
    "which device sign-in needs."
)
OFF_NOT_PREPARED = (
    "Device sign-in is not ready: its tables or its signing key could not be prepared "
    f"(details below). Once the cause is fixed, save it on again in {WHERE}, or restart "
    "OpenAlgo."
)

#: What the admin page says when turning it on could not prepare it.
NOT_PREPARED_FOR_ADMIN = (
    "Device sign-in could not be turned on: its signing key or tables could not be "
    "prepared. The OpenAlgo log has the details; fix the cause and turn it on again."
)


class NotPrepared(RuntimeError):
    """Device sign-in could not be prepared, so it may not be turned on.

    Attributes:
        message: A sentence for the admin page.
    """

    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


def _create_tables() -> None:
    """The device tables and MCP's key table, as the migration makes them. Raises on failure."""
    from database import device_auth_db, oauth_db

    try:
        device_auth_db.init_db()
        # Remote MCP's key table, which an install that never turned MCP on lacks.
        oauth_db.OAuthSigningKey.__table__.create(bind=oauth_db.engine, checkfirst=True)
    finally:
        # Startup runs outside any request, so no teardown releases these.
        device_auth_db.db_session.remove()
        oauth_db.db_session.remove()


def _prepare() -> None:
    """Tables, the shared signing key, retention. Raises when the first two fail."""
    from database import device_auth_db, oauth_db
    from utils.oauth_keys import ensure_signing_key

    try:
        _create_tables()
        ensure_signing_key()

        from services.device_auth_service import purge_expired

        try:
            purge_expired()
        except Exception:
            logger.exception("Device sign-in: old sign-in requests could not be cleared")
    finally:
        device_auth_db.db_session.remove()
        oauth_db.db_session.remove()


def prepare() -> None:
    """Make device sign-in ready in this process: what it needs before a device signs in.

    Run at startup when it is on, and by the admin page before turning it on.
    Idempotent. On success the "not ready" mark of an earlier failure is cleared.

    Raises:
        NotPrepared: ``API_KEY_PEPPER`` is too short, or the tables or the
            signing key could not be made (logged, and the process marked not
            ready).
    """
    if not pepper_long_enough():
        raise NotPrepared(
            "Device sign-in cannot be turned on: API_KEY_PEPPER in .env is shorter than 32 "
            "characters, which device sign-in needs."
        )
    try:
        _prepare()
    except Exception as exc:
        logger.exception(OFF_NOT_PREPARED)
        mark_not_prepared()
        raise NotPrepared(NOT_PREPARED_FOR_ADMIN) from exc

    from utils.device_auth import public_base
    from utils.device_auth.client_ip import check_docker_gateway_trust

    check_docker_gateway_trust()
    public_base._machine_addresses()  # read once, now, for the approval page
    mark_prepared()


def init_device_auth(app, csrf, api_bp=None) -> bool:
    """Register device sign-in on ``app``, and prepare it when it is on.

    Args:
        app: The Flask app, with ``api_bp`` already registered on it.
        csrf: The app's ``CSRFProtect``; the three machine endpoints are
            exempted from it, the session API is not.
        api_bp: The ``/api/v1`` blueprint; ``restx_api.api_v1_bp`` when None.

    Returns:
        True when device sign-in is on and ready now.
    """
    from blueprints.device_oauth import MACHINE_VIEWS, device_oauth_bp, device_wellknown_bp
    from blueprints.devices import devices_bp
    from utils.device_auth.api_gate import install_api_v1_gate

    if api_bp is None:
        from restx_api import api_v1_bp as api_bp

    app.register_blueprint(device_wellknown_bp)
    # Flask refuses bp.before_request once the blueprint is registered, which
    # it is by now, so the gate goes on the app's hooks for that blueprint.
    install_api_v1_gate(api_bp, app)
    app.register_blueprint(device_oauth_bp)
    app.register_blueprint(devices_bp)
    for name in MACHINE_VIEWS:
        # By the registered view, as app.py exempts its webhooks.
        csrf.exempt(app.view_functions[name])

    try:
        _create_tables()
    except Exception:
        logger.exception(OFF_NOT_PREPARED)
        mark_not_prepared()
        return False

    if not device_auth_enabled(fresh=True):
        logger.info(OFF_BY_SWITCH)
        return False
    if not pepper_long_enough():
        logger.error(OFF_SHORT_PEPPER)
        return False
    try:
        prepare()
    except NotPrepared:
        return False

    trading = "with" if device_write_enabled() else "without"
    logger.info(
        "Device sign-in is on: the OpenAlgo mobile and TV apps can sign in with a code, "
        f"{trading} Trading ({WHERE})."
    )
    return True


__all__ = ["NOT_PREPARED_FOR_ADMIN", "NotPrepared", "init_device_auth", "prepare"]
