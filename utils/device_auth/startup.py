"""Device sign-in at startup: what the app registers, and whether it is on.

``app.py`` calls :func:`init_device_auth` once, right after it registers and
CSRF-exempts ``/api/v1``, and before the Remote MCP block. Device sign-in is on
by default (``DEVICE_AUTH_ENABLED`` absent means on) and independent of
``MCP_HTTP_ENABLED``: it registers none of Remote MCP's routes and changes none
of its settings.

Always, whatever the switch says:

- discovery (``GET /.well-known/openalgo-device``), so an app can tell "turned
  off here" from an older server without the feature;
- the ``/api/v1`` gate, so a request with only a Bearer header is answered in
  the feature's own words ("turned off", "not ready") and a request with an API
  key runs exactly as before.

When ``device_auth_ready()`` (the switch is on and ``API_KEY_PEPPER`` has at
least 32 characters): the three device tables, Remote MCP's
``oauth_signing_keys`` table where an install never turned MCP on (that table
alone: the other MCP tables are MCP's to create), the signing key both share,
retention, then the machine endpoints (``/oauth/device/*``, CSRF-exempt: a
device holds no cookie) and the session API behind the pages
(``/devices/api/*``, CSRF-checked like every other page call). The Docker
gateway warning of ``utils/device_auth/client_ip.py`` runs then too, and this
machine's own addresses are read once for the approval page.

A preparation that fails (the database or the keys directory) leaves the app
running with device sign-in off: it is logged once, discovery says
``server_not_ready`` and the gate says so, rather than an app being pointed at
endpoints that were never registered. A change to any switch needs a restart.

Design: docs/prd/device-auth.md, "Configuration", "Data model and migration"
and "Backwards compatibility".
"""

from __future__ import annotations

from utils.device_auth import device_auth_ready, device_write_enabled, mark_startup_failed
from utils.logging import get_logger

logger = get_logger(__name__)

OFF_BY_SWITCH = (
    "Device sign-in is off: DEVICE_AUTH_ENABLED is 'False' in .env. The OpenAlgo mobile "
    "and TV apps keep using your API key."
)
OFF_SHORT_PEPPER = (
    "Device sign-in is off: API_KEY_PEPPER in .env is shorter than 32 characters, which "
    "device sign-in needs. The OpenAlgo mobile and TV apps keep using your API key."
)
OFF_NOT_PREPARED = (
    "Device sign-in is off: its tables or its signing key could not be prepared (details "
    "below). The OpenAlgo mobile and TV apps keep using your API key; restart OpenAlgo "
    "once the cause is fixed."
)


def _prepare() -> None:
    """Tables, the shared signing key, retention. Raises when the first two fail."""
    from database import device_auth_db, oauth_db
    from utils.oauth_keys import ensure_signing_key

    try:
        device_auth_db.init_db()
        # Remote MCP's key table, which an install that never turned MCP on lacks.
        oauth_db.OAuthSigningKey.__table__.create(bind=oauth_db.engine, checkfirst=True)
        ensure_signing_key()

        from services.device_auth_service import purge_expired

        try:
            purge_expired()
        except Exception:
            logger.exception("Device sign-in: old sign-in requests could not be cleared at startup")
    finally:
        # Startup runs outside any request, so no teardown releases these.
        device_auth_db.db_session.remove()
        oauth_db.db_session.remove()


def init_device_auth(app, csrf, api_bp=None) -> bool:
    """Register device sign-in on ``app``.

    Args:
        app: The Flask app, with ``api_bp`` already registered on it.
        csrf: The app's ``CSRFProtect``; the three machine endpoints are
            exempted from it, the session API is not.
        api_bp: The ``/api/v1`` blueprint; ``restx_api.api_v1_bp`` when None.

    Returns:
        True when device sign-in is on and its endpoints are registered.
    """
    from blueprints.device_oauth import MACHINE_VIEWS, device_oauth_bp, device_wellknown_bp
    from utils.device_auth.api_gate import install_api_v1_gate

    if api_bp is None:
        from restx_api import api_v1_bp as api_bp

    app.register_blueprint(device_wellknown_bp)
    # Flask refuses bp.before_request once the blueprint is registered, which
    # it is by now, so the gate goes on the app's hooks for that blueprint.
    install_api_v1_gate(api_bp, app)

    ok, reason = device_auth_ready()
    if not ok:
        if reason == "server_not_ready":
            logger.error(OFF_SHORT_PEPPER)
        else:
            logger.info(OFF_BY_SWITCH)
        return False

    try:
        _prepare()
    except Exception:
        logger.exception(OFF_NOT_PREPARED)
        mark_startup_failed()
        return False

    from blueprints.devices import devices_bp

    app.register_blueprint(device_oauth_bp)
    app.register_blueprint(devices_bp)
    for name in MACHINE_VIEWS:
        # By the registered view, as app.py exempts its webhooks.
        csrf.exempt(app.view_functions[name])

    from utils.device_auth import public_base
    from utils.device_auth.client_ip import check_docker_gateway_trust

    check_docker_gateway_trust()
    public_base._machine_addresses()  # read once, now, for the approval page

    trading = "with" if device_write_enabled() else "without"
    logger.info(
        "Device sign-in is on: the OpenAlgo mobile and TV apps can sign in with a code, "
        f"{trading} Trading (DEVICE_AUTH_ENABLED and DEVICE_AUTH_WRITE_ENABLED in .env)."
    )
    return True


__all__ = ["init_device_auth"]
