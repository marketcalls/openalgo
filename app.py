# Load and check environment variables before anything else
from utils.env_check import load_and_check_env_variables  # Import the environment check function

load_and_check_env_variables()

# =========================================================================
# SOCKS5 Proxy Configuration for REST / Order APIs
# =========================================================================
import os
import socket
import socks

if os.getenv("USE_SOCKS_PROXY", "false").lower() == "true":
    proxy_host = os.getenv("SOCKS_PROXY_HOST")
    proxy_port = int(os.getenv("SOCKS_PROXY_PORT", "1080"))
    proxy_user = os.getenv("SOCKS_PROXY_USER")
    proxy_pass = os.getenv("SOCKS_PROXY_PASS")


    try:
       
        print(f"[Init] SOCKS5 Proxy successfully configured via {proxy_host}:{proxy_port} for REST/Order APIs.")
    except Exception as e:
        print(f"[Init] Failed to configure SOCKS5 proxy: {e}")
# =========================================================================

import re
import sys



def _ensure_db_directory() -> None:
    """Create the SQLite database directory before any engine connects.

    On a fresh install ``db/`` does not exist yet, and the database engines (and
    their background threads) are created/used in parallel during startup. The
    first connection then fails with ``unable to open database file``, which can
    leave a database partially initialized. Creating the directory up front, before
    any database module is imported, removes that race. Derived from DATABASE_URL
    (all SQLite databases live under the same directory).
    """
    db_url = os.getenv("DATABASE_URL", "sqlite:///db/openalgo.db")
    if db_url.startswith("sqlite:///"):
        db_path = db_url.replace("sqlite:///", "", 1)
        db_dir = os.path.dirname(os.path.abspath(db_path))
        if db_dir:
            os.makedirs(db_dir, exist_ok=True)


_ensure_db_directory()

# Show loading indicator early (before heavy imports) so user sees immediate feedback.
# The full banner with "Ready" status prints later, right before the server accepts connections.
if __name__ == "__main__":
    _debug = os.getenv("FLASK_DEBUG", "False").lower() in ("true", "1", "t")
    _is_reloader_parent = _debug and os.environ.get("WERKZEUG_RUN_MAIN") != "true"
    if not _is_reloader_parent:
        print("\033[93mStarting OpenAlgo...\033[0m", flush=True)

import mimetypes

mimetypes.add_type("application/javascript", ".js")
mimetypes.add_type("text/css", ".css")
mimetypes.add_type("application/json", ".json")
mimetypes.add_type("application/font-woff", ".woff")
mimetypes.add_type("application/font-woff2", ".woff2")

from flask import Flask, session
from flask_wtf.csrf import CSRFProtect  # Import CSRF protection

from blueprints.admin import admin_bp  # Import the admin blueprint
from blueprints.agent import CSRF_EXEMPT_VIEWS as AGENT_CSRF_EXEMPT_VIEWS
from blueprints.agent import agent_bp  # Import the agent blueprint
from blueprints.agent_backtests import agent_backtests_bp  # The agent's backtest files
from blueprints.agent_commands import agent_commands_bp  # Bots run commands
from blueprints.agent_media import agent_media_bp  # Connector media in the Agent chat
from blueprints.agent_transfer import agent_transfer_bp
from blueprints.agent_views import agent_views_bp  # Data and values of Agent chat views
from blueprints.alert_channels import alert_channels_bp  # Alert channels (/alerts page)
from blueprints.alerts import alerts_bp  # Import the chart alert log blueprint
from blueprints.analyzer import analyzer_bp  # Import the analyzer blueprint
from blueprints.apikey import api_key_bp
from blueprints.arbitrage import arbitrage_bp  # Import the Arbitrage blueprint
from blueprints.auth import auth_bp
from blueprints.brlogin import brlogin_bp
from blueprints.broker_config import broker_config_bp  # Broker Configuration and Select Broker
from blueprints.broker_credentials import (
    broker_credentials_bp,  # Import the broker credentials blueprint
)
from blueprints.chart_sync import chart_sync_bp  # Web chart setup saved for devices
from blueprints.chart_test import chart_test_bp  # Standalone chart test page (dev/testing only)
from blueprints.chartink import chartink_bp  # Import the chartink blueprint
from blueprints.core import core_bp
from blueprints.custom_indicators import custom_indicators_bp  # User chart indicators
from blueprints.custom_straddle import custom_straddle_bp  # Import custom straddle blueprint
from blueprints.dashboard import dashboard_bp
from blueprints.flow import flow_bp  # Import the flow blueprint
from blueprints.gamma_density import gamma_density_bp  # Import the Gamma Density blueprint
from blueprints.gc_json import gc_json_bp
from blueprints.gex import gex_bp  # Import the GEX blueprint
from blueprints.health import health_bp  # Import the health monitoring blueprint
from blueprints.historify import historify_bp  # Import the historify blueprint
from blueprints.ivchart import ivchart_bp  # Import the IV chart blueprint
from blueprints.ivsmile import ivsmile_bp  # Import the IV Smile blueprint
from blueprints.latency import latency_bp  # Import the latency blueprint
from blueprints.leverage import leverage_bp  # Import the leverage blueprint
from blueprints.log import log_bp
from blueprints.logging import logging_bp  # Import the logging blueprint
from blueprints.master_contract_status import (
    master_contract_status_bp,  # Import the master contract status blueprint
)
from blueprints.oiprofile import oiprofile_bp  # Import the OI Profile blueprint
from blueprints.oitracker import oitracker_bp  # Import the OI tracker blueprint
from blueprints.openscript import openscript_bp  # Trader authored OpenScript sources
from blueprints.openscript_runner import openscript_runner_bp  # Runs one saved strategy
from blueprints.orders import orders_bp
from blueprints.platforms import platforms_bp
from blueprints.playground import playground_bp  # Import the API playground blueprint
from blueprints.pnltracker import pnltracker_bp  # Import the pnl tracker blueprint
from blueprints.postback import postback_bp  # Import broker postback (order updates) blueprint
from blueprints.python_strategy import initialize_with_app_context as init_python_strategy
from blueprints.python_strategy import python_strategy_bp  # Import the python strategy blueprint
from blueprints.react_app import (  # Import React frontend blueprint
    is_react_frontend_available,
    react_bp,
    serve_react_app,
)
from blueprints.sandbox import sandbox_bp  # Import the sandbox blueprint
from blueprints.scalping import scalping_bp  # Import the Scalping terminal blueprint
from blueprints.search import search_bp
from blueprints.security import security_bp  # Import the security blueprint
from blueprints.settings import settings_bp  # Import the settings blueprint
from blueprints.straddle_chart import straddle_bp  # Import the straddle chart blueprint
from blueprints.strategy_chart import strategy_chart_bp  # Import the strategy chart blueprint
from blueprints.strategy_module import strategy_module_bp  # Multi-leg options strategies with RMS
from blueprints.strategy_portfolio import strategy_portfolio_bp  # Strategy Builder portfolio
from blueprints.strike_profile import strike_profile_bp  # Import the Strike Profile blueprint
from blueprints.system_permissions import (
    system_permissions_bp,  # Import the system permissions blueprint
)
from blueprints.telegram import telegram_bp  # Import the telegram blueprint
from blueprints.traffic import traffic_bp  # Import the traffic blueprint
from blueprints.tv_json import tv_json_bp
from blueprints.updates import updates_bp  # A newer OpenAlgo release, for the header
from blueprints.vol_surface import vol_surface_bp  # Import the vol surface blueprint
from blueprints.watchlist import (  # The charting watchlist, and its read for devices
    watchlist_bp,
    watchlist_device_bp,
)
from blueprints.websocket_example import websocket_bp  # Import the websocket example blueprint
from blueprints.whatsapp import whatsapp_bp  # Import the WhatsApp blueprint
from cors import init_cors
from csp import apply_csp_middleware  # Import the CSP middleware
from database.action_center_db import init_db as ensure_action_center_tables_exists
from database.agent_db import init_db as ensure_agent_tables_exists
from database.alert_channels_db import init_db as ensure_alert_channel_tables_exists
from database.alert_log_db import init_db as ensure_alert_log_tables_exists
from database.analyzer_db import init_db as ensure_analyzer_tables_exists
from database.apilog_db import init_db as ensure_api_log_tables_exists
from database.apscheduler_jobstore_db import ensure_jobstore_tables_exist
from database.auth_db import init_db as ensure_auth_tables_exists
from database.broker_keys_db import ensure_broker_keys_tables_exists
from database.chart_sync_db import init_db as ensure_chart_sync_tables_exists
from database.chartink_db import init_db as ensure_chartink_tables_exists
from database.flow_db import init_db as ensure_flow_tables_exists
from database.historify_db import init_database as ensure_historify_tables_exists
from database.latency_db import init_latency_db as ensure_latency_tables_exists
from database.leverage_db import init_db as ensure_leverage_tables_exists
from database.sandbox_db import init_db as ensure_sandbox_tables_exists
from database.scalping_db import init_db as ensure_scalping_tables_exists
from database.settings_db import init_db as ensure_settings_tables_exists
from database.strategy_module_db import init_db as ensure_strategy_module_tables_exists
from database.symbol import init_db as ensure_master_contract_tables_exists
from database.telegram_db import get_bot_config
from database.traffic_db import init_logs_db as ensure_traffic_logs_exists
from database.user_db import init_db as ensure_user_tables_exists
from database.watchlist_db import init_db as ensure_watchlist_tables_exists
from database.whatsapp_db import (
    get_bot_config as get_whatsapp_bot_config,  # noqa: F401  (triggers module-level init_db)
)
from extensions import socketio  # Import SocketIO
from limiter import limiter  # Import the Limiter instance
from restx_api import api, api_v1_bp
from services.broker_keepalive_service import start_broker_keepalive
from services.telegram_bot_service import telegram_bot_service
from utils.health_monitor import init_health_monitoring  # Import health monitoring
from utils.latency_monitor import init_latency_monitoring  # Import latency monitoring
from utils.logging import (  # Import centralized logging
    get_logger,
    highlight_url,
    log_startup_banner,
)
from utils.plugin_loader import load_broker_auth_functions, load_broker_capabilities
from utils.security_middleware import init_security_middleware  # Import security middleware
from utils.socketio_error_handler import (
    init_socketio_error_handling,  # Import Socket.IO error handler
)
from utils.traffic_logger import init_traffic_logging  # Import traffic logging
from utils.version import get_version  # Import version management

# Import WebSocket proxy server - using relative import to avoid @ symbol issues
from websocket_proxy.app_integration import start_websocket_proxy

# Initialize logger
logger = get_logger(__name__)


def create_app():
    # Initialize Flask application
    app = Flask(__name__)

    # Initialize SocketIO
    socketio.init_app(app)  # Link SocketIO to the Flask app

    # Initialize EventBus subscribers
    from subscribers import register_all as register_event_subscribers

    register_event_subscribers()

    # Initialize CSRF protection
    csrf = CSRFProtect(app)

    # Store csrf instance in app config for use in other modules
    app.csrf = csrf

    # Initialize Flask-Limiter with the app object
    limiter.init_app(app)

    # Initialize Flask-CORS only when explicitly enabled.
    init_cors(app)

    # Apply Content Security Policy middleware
    apply_csp_middleware(app)

    # Initialize Socket.IO error handling
    init_socketio_error_handling(socketio)

    # Register custom Jinja2 filters
    from utils.number_formatter import format_indian_number

    app.jinja_env.filters["indian_number"] = format_indian_number

    # Environment variables
    # Security: Require APP_KEY (fail fast if missing). This is the Flask
    # secret used to sign session cookies and generate CSRF tokens. If it
    # were left as None, session/CSRF protection would silently break.
    # Must be at least 32 characters for cryptographic security.
    _app_key = os.getenv("APP_KEY")
    if not _app_key:
        raise RuntimeError(
            "CRITICAL: APP_KEY environment variable is not set. "
            "This is required to sign session cookies and CSRF tokens. "
            'Generate one using: python -c "import secrets; print(secrets.token_hex(32))"'
        )
    if len(_app_key) < 32:
        raise RuntimeError(
            f"CRITICAL: APP_KEY must be at least 32 characters (got {len(_app_key)}). "
            'Generate a secure key using: python -c "import secrets; print(secrets.token_hex(32))"'
        )
    app.secret_key = _app_key
    app.config["SQLALCHEMY_DATABASE_URI"] = os.getenv("DATABASE_URL")

    # Dynamic cookie security configuration based on HOST_SERVER
    HOST_SERVER = os.getenv("HOST_SERVER", "http://127.0.0.1:5000")
    USE_HTTPS = HOST_SERVER.startswith("https://")

    # Configure session cookie security
    session_cookie_name = os.getenv("SESSION_COOKIE_NAME", "session")
    app.config.update(
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=USE_HTTPS,
        SESSION_COOKIE_NAME=session_cookie_name,
        # PERMANENT_SESSION_LIFETIME is dynamically set at login to expire at 3:30 AM IST
    )

    # Add cookie prefix for HTTPS environments
    if USE_HTTPS:
        app.config["SESSION_COOKIE_NAME"] = f"__Secure-{session_cookie_name}"

    # CSRF configuration from environment variables
    csrf_enabled = os.getenv("CSRF_ENABLED", "TRUE").upper() == "TRUE"
    app.config["WTF_CSRF_ENABLED"] = csrf_enabled

    # Configure CSRF cookie security to match session cookie
    csrf_cookie_name = os.getenv("CSRF_COOKIE_NAME", "csrf_token")
    app.config.update(
        WTF_CSRF_COOKIE_HTTPONLY=True,
        WTF_CSRF_COOKIE_SAMESITE="Lax",
        WTF_CSRF_COOKIE_SECURE=USE_HTTPS,
        WTF_CSRF_COOKIE_NAME=csrf_cookie_name,
    )

    # Add cookie prefix for CSRF token in HTTPS environments
    if USE_HTTPS:
        app.config["WTF_CSRF_COOKIE_NAME"] = f"__Secure-{csrf_cookie_name}"

    # Parse CSRF time limit from environment
    csrf_time_limit = os.getenv("CSRF_TIME_LIMIT", "").strip()
    if csrf_time_limit:
        try:
            app.config["WTF_CSRF_TIME_LIMIT"] = int(csrf_time_limit)
        except ValueError:
            app.config["WTF_CSRF_TIME_LIMIT"] = None  # Default to no limit if invalid
    else:
        app.config["WTF_CSRF_TIME_LIMIT"] = None  # No time limit if empty

    # Register RESTx API blueprint first
    # Register React frontend blueprint FIRST for migrated routes
    # Register React frontend routes
    if is_react_frontend_available():
        app.register_blueprint(react_bp)
        logger.debug("React frontend enabled (frontend/dist found)")
    else:
        logger.warning("React frontend not available - run 'npm run build' in frontend/")

    app.register_blueprint(api_v1_bp)

    # Pull openstatz in on a background thread. It costs about 1.4s, almost all
    # of it matplotlib and seaborn behind its plotting module, which the
    # portfolio feature never uses -- every chart is drawn in the browser.
    # Warming here means the first backtest does not pay it and boot does not
    # block on it.
    from portfolio import warm_analytics
    warm_analytics()

    # Exempt API endpoints from CSRF protection (they use API key authentication)
    csrf.exempt(api_v1_bp)

    # Device sign-in (mobile and TV apps): always registered, on or off by the
    # admin's switch on Admin, Device sign-in (stored in the database, read when
    # used), independent of MCP_HTTP_ENABLED. See docs/prd/device-auth.md.
    from utils.device_auth.startup import init_device_auth
    init_device_auth(app, csrf, api_v1_bp)

    from services.agent.routine_keys import install as install_routine_keys
    install_routine_keys(api_v1_bp, app)

    # Initialize security middleware before traffic logging
    init_security_middleware(app)

    # Initialize traffic logging middleware after security
    init_traffic_logging(app)

    # Register other blueprints
    app.register_blueprint(auth_bp)
    app.register_blueprint(dashboard_bp)
    app.register_blueprint(orders_bp)
    app.register_blueprint(search_bp)
    app.register_blueprint(api_key_bp)
    app.register_blueprint(log_bp)
    app.register_blueprint(tv_json_bp)
    app.register_blueprint(gc_json_bp)
    app.register_blueprint(platforms_bp)
    app.register_blueprint(brlogin_bp)
    app.register_blueprint(core_bp)
    app.register_blueprint(analyzer_bp)
    app.register_blueprint(settings_bp)
    app.register_blueprint(chartink_bp)
    app.register_blueprint(traffic_bp)
    app.register_blueprint(latency_bp)
    app.register_blueprint(leverage_bp)  # Register Leverage blueprint
    app.register_blueprint(health_bp)  # Register Health monitoring blueprint
    app.register_blueprint(strategy_module_bp)  # Register Strategy Module blueprint
    app.register_blueprint(master_contract_status_bp)
    app.register_blueprint(websocket_bp)  # Register WebSocket example blueprint
    app.register_blueprint(chart_test_bp)  # Register standalone chart test page (dev/testing only)
    app.register_blueprint(custom_indicators_bp)  # Register user chart indicators blueprint
    app.register_blueprint(chart_sync_bp)  # Register chart sync (web chart setup for devices)
    app.register_blueprint(openscript_bp)  # Register trader authored OpenScript sources
    app.register_blueprint(openscript_runner_bp)  # Register the OpenScript strategy runner
    app.register_blueprint(pnltracker_bp)  # Register PnL tracker blueprint
    app.register_blueprint(python_strategy_bp)  # Register Python strategy blueprint
    app.register_blueprint(telegram_bp)  # Register Telegram blueprint
    app.register_blueprint(whatsapp_bp)  # Register WhatsApp blueprint
    app.register_blueprint(security_bp)  # Register Security blueprint
    app.register_blueprint(sandbox_bp)  # Register Sandbox blueprint
    app.register_blueprint(playground_bp)  # Register API playground blueprint
    app.register_blueprint(logging_bp)  # Register Logging blueprint
    app.register_blueprint(admin_bp)  # Register Admin blueprint
    app.register_blueprint(historify_bp)  # Register Historify blueprint
    app.register_blueprint(ivchart_bp)  # Register IV chart blueprint
    app.register_blueprint(scalping_bp)  # Register Scalping terminal blueprint
    app.register_blueprint(watchlist_bp)  # Register charting watchlist blueprint
    app.register_blueprint(watchlist_device_bp)  # Devices read the watchlists (read:charts)
    app.register_blueprint(alerts_bp)  # Register chart alert log blueprint
    app.register_blueprint(alert_channels_bp)  # Register alert channels (/alerts page)
    app.register_blueprint(updates_bp)  # A newer OpenAlgo release, for the header
    app.register_blueprint(oitracker_bp)  # Register OI tracker blueprint
    app.register_blueprint(gamma_density_bp)  # Register Gamma Density blueprint
    app.register_blueprint(straddle_bp)  # Register straddle chart blueprint
    app.register_blueprint(strategy_chart_bp)  # Register strategy chart blueprint
    app.register_blueprint(custom_straddle_bp)  # Register custom straddle blueprint
    app.register_blueprint(vol_surface_bp)  # Register vol surface blueprint
    app.register_blueprint(gex_bp)  # Register GEX blueprint
    app.register_blueprint(strike_profile_bp)  # Register Strike Profile blueprint
    app.register_blueprint(ivsmile_bp)  # Register IV Smile blueprint
    app.register_blueprint(oiprofile_bp)  # Register OI Profile blueprint
    app.register_blueprint(arbitrage_bp)  # Register Arbitrage blueprint
    app.register_blueprint(flow_bp)  # Register Flow blueprint
    app.register_blueprint(agent_bp)  # Register Agent blueprint
    app.register_blueprint(agent_commands_bp)  # Bots run commands
    app.register_blueprint(agent_media_bp)  # Connector media in the Agent chat
    app.register_blueprint(agent_transfer_bp)
    app.register_blueprint(agent_views_bp)  # Data and values of Agent chat views
    app.register_blueprint(agent_backtests_bp)  # The agent's backtest files
    app.register_blueprint(broker_credentials_bp)  # Register Broker credentials blueprint
    app.register_blueprint(broker_config_bp)  # Broker Configuration and Select Broker
    app.register_blueprint(system_permissions_bp)  # Register System permissions blueprint
    app.register_blueprint(strategy_portfolio_bp)  # Register Strategy Portfolio blueprint
    app.register_blueprint(postback_bp)  # Register broker postback (order-update webhook) blueprint

    # Remote MCP (HTTP + OAuth) — opt-in via MCP_HTTP_ENABLED. Off by default.
    # Pre-flight refusal: must NEVER coexist with FLASK_DEBUG=True (debug-mode
    # tracebacks would leak bearer tokens). See docs/prd/remote-mcp.md.
    if os.getenv("MCP_HTTP_ENABLED", "False").lower() == "true":
        # Match Flask's own truthy parsing (Flask accepts "1"/"t"/"true").
        # The narrow `== "true"` check we used to do let FLASK_DEBUG=1
        # slip past this guard while still putting Flask in debug mode.
        if os.getenv("FLASK_DEBUG", "False").lower() in ("true", "1", "t"):
            raise RuntimeError(
                "MCP_HTTP_ENABLED=True is not allowed with FLASK_DEBUG enabled. "
                "Debug-mode tracebacks leak bearer tokens. Disable one of them."
            )

        # Hard requirement: MCP_PUBLIC_URL anchors the JWT iss/aud claims.
        # Without it, tokens issued by two unconfigured instances would
        # validate against each other (security review finding H-1).
        if not os.getenv("MCP_PUBLIC_URL"):
            raise RuntimeError(
                "MCP_HTTP_ENABLED=True requires MCP_PUBLIC_URL to be set to "
                "the canonical HTTPS origin (e.g. https://mcp.yourdomain.com). "
                "Without it, JWT iss/aud claims collapse to empty strings and "
                "tokens become portable across instances."
            )

        # Crucial ordering: set OPENALGO_MCP_HTTP_BOOT BEFORE importing the
        # MCP HTTP blueprint. The blueprint transitively imports
        # mcp.mcpserver, which checks this env var to skip the stdio
        # argv requirement. Stdio launches never set this var, so their
        # behavior is unaffected.
        os.environ["OPENALGO_MCP_HTTP_BOOT"] = "1"

        from blueprints.mcp_http import mcp_http_bp
        from blueprints.mcp_oauth import mcp_oauth_bp, mcp_wellknown_bp
        from database.oauth_db import init_db as init_oauth_db
        from utils.oauth_keys import ensure_signing_key

        # Idempotent: tables created if missing, signing key generated on
        # first run. Ordering matters — ensure_signing_key writes a row
        # to oauth_signing_keys, so the table must exist first.
        init_oauth_db()
        ensure_signing_key()

        app.register_blueprint(mcp_oauth_bp)
        app.register_blueprint(mcp_wellknown_bp)
        app.register_blueprint(mcp_http_bp)

        # Externally-facing OAuth endpoints and the MCP transport are
        # called by hosted clients (claude.ai etc.) that have NO
        # OpenAlgo session cookie. Flask-WTF's global CSRFProtect would
        # 400 every request without these exemptions (security review
        # finding C-1). Authentication on these endpoints is via
        # Bearer token (transport) or client_secret + PKCE (token /
        # revoke) — CSRF cookie protection doesn't apply.
        # /oauth/authorize POST is intentionally NOT exempted: it's
        # browser-driven from the OpenAlgo session and uses the
        # rendered consent form's csrf_token field.
        with app.app_context():
            for endpoint in (
                "mcp_oauth_bp.token_endpoint",
                "mcp_oauth_bp.revoke_endpoint",
                "mcp_oauth_bp.register_client",
                "mcp_http_bp.mcp_dispatch",
                "mcp_http_bp.mcp_sse",
            ):
                view = app.view_functions.get(endpoint)
                if view is not None:
                    csrf.exempt(view)

        # Boot warnings for non-default security postures so an admin
        # who flipped these months ago and forgot is reminded on every
        # restart (security review finding L-3).
        from utils.mcp_oauth_policy import approval_required, order_placement_allowed

        if order_placement_allowed():
            logger.warning(
                "[MCP] Order placement is ON: connected AI clients can place, modify "
                "and cancel real orders. Turn it off under Admin > Remote MCP."
            )
        if not approval_required():
            logger.warning(
                "[MCP] Approval of new connectors is OFF: any registration can complete "
                "sign-in without admin review. Turn it on under Admin > Remote MCP."
            )

        logger.info("Remote MCP blueprints registered (OAuth + JSON-RPC dispatch + SSE).")

    # Exempt webhook endpoints from CSRF protection after app initialization
    with app.app_context():
        # Exempt webhook endpoints from CSRF protection
        csrf.exempt(app.view_functions["chartink_bp.webhook"])
        # The strategy module's inbound alert path. Unauthenticated by
        # design: the URL token is the credential, and TradingView cannot
        # carry a CSRF token.
        csrf.exempt(app.view_functions["strategy_module_bp.webhook"])
        # Broker postbacks are machine-to-machine POSTs — brokers cannot carry
        # a CSRF token; validation is per-broker (active-session match +
        # Zerodha checksum) inside blueprints/postback.py.
        csrf.exempt(app.view_functions["postback_bp.broker_postback"])
        csrf.exempt(app.view_functions["flow.trigger_webhook"])
        csrf.exempt(app.view_functions["flow.trigger_webhook_with_symbol"])

        # Exempt broker callback endpoints from CSRF protection (OAuth callbacks from external providers)
        csrf.exempt(app.view_functions["brlogin.broker_callback"])

        # The ChatGPT sign-in upload comes from a tool on the trader's own
        # computer with no session or CSRF token; its single-use import code is
        # the credential.
        for name in AGENT_CSRF_EXEMPT_VIEWS:
            csrf.exempt(app.view_functions[name])

        # auth.logout is deliberately NOT exempt. It is not "safe" in the CSRF
        # sense: it revokes the broker token, publishes CACHE_INVALIDATE_ALL
        # (tearing down the shared WebSocket feed), clears every device's
        # session and flushes the symbol cache. SameSite=Lax alone does not
        # cover it - ports are not part of the same-site check, so any other
        # service on the same host could forge the POST. The GET form is
        # covered separately by the fetch-metadata check in auth.logout, since
        # Flask-WTF never validates safe methods.

        # Exempt health check endpoints from CSRF (for AWS ELB, K8s probes)
        csrf.exempt(app.view_functions["health_bp.simple_health"])
        csrf.exempt(app.view_functions["health_bp.detailed_health_check"])

        # Initialize latency monitoring (after registering API blueprint)
        init_latency_monitoring(app)

        # Initialize health monitoring (background daemon thread)
        init_health_monitoring(app)

        # Keep the pooled broker HTTP connection warm during market hours so
        # orders never pay a fresh TCP+TLS handshake after an idle gap
        start_broker_keepalive()

        # Signal for "background DB table creation has finished". Created here
        # rather than in setup_environment() because the order-update boot
        # thread started just below has to wait on it, and it runs before
        # setup_environment() is ever called. setup_environment() reuses this
        # same event instead of replacing it.
        import threading as _th

        app.db_ready = _th.Event()

        # Start real-time order-update adapters for any existing broker
        # session (broker order-WS / postback ingestion -> OrderUpdateEvent ->
        # socketio + websocket_proxy relay). Runs on a background thread that
        # warms the ZMQ publisher immediately, then waits for db_ready before
        # touching the auth table.
        from services.order_update_service import start_order_update_adapters_on_boot

        start_order_update_adapters_on_boot(db_ready=app.db_ready)

        # NOTE: Python strategy scheduler is initialized in setup_environment()
        # AFTER database tables are created, to avoid "no such table" errors on fresh install

        # NOTE: Telegram bot auto-start moved to background init thread
        # (after DB tables are created) to avoid "no such table" on fresh install

    @app.before_request
    def wait_for_db_ready():
        """Block requests until background database initialization completes."""
        from flask import request

        # Static assets don't need DB
        if request.path.startswith("/static/") or request.path.startswith("/assets/"):
            return

        # Wait up to 30s for DB init (typically ~3.5s)
        if hasattr(app, "db_ready") and not app.db_ready.is_set():
            app.db_ready.wait(timeout=30)

    @app.before_request
    def drop_ended_sessions():
        """Clear a session a logout elsewhere ended, or a broker-less one past the rollover.

        Runs ahead of every check below, so no route sees a sign-in that has
        ended. Clearing only: a logout that ended it already revoked the broker
        token, and a broker-less sign-in holds no token.
        """
        from flask import request

        if request.path.startswith("/static/") or request.path.startswith("/assets/"):
            return

        from utils.session import end_session_if_signed_out

        end_session_if_signed_out()

    @app.before_request
    def check_session_expiry():
        """Check session validity before each request"""
        from flask import request

        from utils.session import is_session_valid, revoke_user_tokens

        # Skip session check for static files, API endpoints, and public routes
        if (
            request.path.startswith("/static/")
            or request.path.startswith("/api/")
            or request.path.startswith("/assets/")  # React frontend assets
            or request.path
            in [
                "/",
                "/auth/login",
                "/auth/reset-password",
                "/auth/csrf-token",
                "/auth/broker-config",
                "/auth/session-status",  # Session status check for React SPA
                "/auth/check-setup",  # Setup check for React SPA
                "/setup",
                "/download",
                "/faq",
                "/login",  # React login page
            ]
            or request.path.startswith("/auth/broker/")  # OAuth callbacks
            or request.path.startswith("/_reload-ws")
        ):  # WebSocket reload endpoint
            return

        # Check if user is logged in and session is expired
        if session.get("logged_in") and not is_session_valid():
            logger.info(f"Session expired for user: {session.get('user')} - revoking tokens")
            # Revoke the DB broker token at the daily rollover (same as manual logout).
            # Indian broker tokens are invalidated broker-side at ~3 AM IST, so a
            # preserved token is dead anyway; keeping it (revoke_db_tokens=False) made
            # the next login's session-resume path reuse a stale token and skip broker
            # OAuth, leaving the WebSocket feed dead with 403s until a restart (#1419).
            # Revoking sets is_revoked=True so _try_resume_broker_session refuses to
            # resume and forces a fresh broker authentication. Crypto/24-7 brokers never
            # reach this branch (is_session_valid() stays True when expiry is disabled).
            revoke_user_tokens(revoke_db_tokens=True)
            session.clear()
            # Don't redirect here, let individual routes handle it

    @app.errorhandler(400)
    def csrf_error(error):
        """Custom handler for CSRF errors (400 Bad Request)"""
        from flask import flash, jsonify, redirect, request, url_for

        error_description = str(error)

        from utils.url_redaction import redact_url_credentials

        logger.warning(
            f"CSRF Error on {redact_url_credentials(request.path)}: {error_description}"
        )

        # Check if it's a CSRF error
        if "CSRF" in error_description or "csrf" in error_description.lower():
            if request.is_json or request.path.startswith("/api"):
                return jsonify(
                    {
                        "error": "CSRF validation failed",
                        "message": "Security token expired or invalid. Please refresh the page and try again.",
                    }
                ), 400
            else:
                flash("Security token expired. Please try again.", "error")
                return redirect(request.referrer or url_for("auth.login"))

        # For other 400 errors
        return str(error), 400

    @app.errorhandler(404)
    def not_found_error(error):
        from flask import jsonify, request, session

        from database.traffic_db import Error404Tracker
        from utils.ip_helper import get_real_ip

        client_ip = get_real_ip()
        from utils.url_redaction import redact_url_credentials

        path = redact_url_credentials(request.path)

        # Skip 404 tracking for authenticated users (prevents self-ban during
        # login flows, broker OAuth callbacks, or normal navigation to
        # React routes that don't have explicit Flask endpoints)
        is_authenticated = session.get("logged_in", False)

        # Skip tracking for common browser/crawler requests that are not attack probes
        safe_prefixes = (
            "/favicon",
            "/robots.txt",
            "/sitemap",
            "/manifest",
            "/sw.js",
            "/.well-known",
            "/apple-touch-icon",
            "/service-worker",
            "/workbox",
        )

        if not is_authenticated and not path.startswith(safe_prefixes):
            Error404Tracker.track_404(client_ip, path)

        # Namespaces that must never answer with the React shell. serve_react_app
        # returns a 200 Response, and a Flask error handler keeps the status of a
        # Response it returns, so every unmatched path used to answer 200
        # text/html: an API client that mistyped an endpoint saw response.ok pass
        # with an unparseable body, and a request for a stale content-hashed
        # chunk got HTML that the browser then tried to execute as JavaScript,
        # white-screening the SPA with "Unexpected token '<'" instead of failing
        # cleanly. React routes without a Flask endpoint still fall through to
        # the shell, which is deliberate.
        if path.startswith(("/api/", "/flow/api/", "/flow/webhook/", "/chart-sync/api/")):
            return jsonify({"status": "error", "message": "Not found", "path": path}), 404

        if path.startswith(("/assets/", "/static/")) or "." in path.rsplit("/", 1)[-1]:
            return "Not Found", 404

        from flask import make_response

        resp = make_response(serve_react_app())
        resp.status_code = 404
        return resp

    @app.errorhandler(500)
    def internal_server_error(e):
        """Custom handler for 500 Internal Server Error"""
        from flask import redirect

        # Log the error
        logger.error(f"Server Error: {e}")

        # Redirect to React error page
        return redirect("/error")

    @app.errorhandler(429)
    def rate_limit_exceeded(e):
        """Custom handler for 429 Too Many Requests"""
        from flask import redirect, request

        # Log rate limit hit
        from utils.url_redaction import redact_url_credentials

        logger.warning(
            f"Rate limit exceeded for {request.remote_addr}: "
            f"{redact_url_credentials(request.path)}"
        )

        # For API requests, return JSON response
        if request.path.startswith("/api/"):
            return {
                "status": "error",
                "message": "Rate limit exceeded. Please slow down your requests.",
                "retry_after": 60,
            }, 429

        # For web requests, redirect to React rate-limited page
        return redirect("/rate-limited")

    @app.context_processor
    def inject_version():
        return {"version": get_version()}

    @app.route("/api/config/host")
    def get_host_config():
        """Return the HOST_SERVER configuration for frontend webhook URL generation"""
        from flask import jsonify

        host_server = os.getenv("HOST_SERVER", "http://127.0.0.1:5000")

        # Determine if webhook URL is externally accessible
        is_localhost = any(
            local in host_server.lower() for local in ["localhost", "127.0.0.1", "0.0.0.0"]
        )

        return jsonify({"host_server": host_server, "is_localhost": is_localhost})

    return app


def setup_environment(app):
    with app.app_context():
        # load broker plugins (lazy - no actual imports until login)
        app.broker_auth_functions = load_broker_auth_functions()
        load_broker_capabilities()  # cache plugin.json data in memory

    # Regenerate the gzip variants of the built frontend assets. These are no
    # longer committed with frontend/dist/ (they bloated the repository history
    # badly - see utils/precompress_assets), so they are rebuilt here from the
    # tracked originals whenever a `git pull` brings a new build.
    #
    # Deliberately synchronous, ahead of the background DB thread. Under
    # eventlet a threading.Thread is a green thread, so running ~3s of gzip
    # there would stall the entire worker mid-request; run at boot, before the
    # first request is served, it costs nothing anyone can observe. Subsequent
    # boots find every variant current and finish in ~30ms.
    from blueprints.react_app import FRONTEND_DIST
    from utils.precompress_assets import ensure_precompressed_assets

    ensure_precompressed_assets(FRONTEND_DIST)

    # Setup ngrok cleanup handlers (always register, regardless of ngrok being enabled)
    # This ensures proper cleanup on shutdown even if ngrok is enabled/disabled via UI
    # The actual tunnel creation happens in the __main__ block below
    from utils.ngrok_manager import setup_ngrok_handlers

    setup_ngrok_handlers()

    # Run database init + schedulers in background thread
    # Tables already exist after first run; this is a safety check
    import threading

    # Event to signal when DB init is complete (cache restoration and the
    # order-update boot scan wait on this). create_app() already created it so
    # the order-update thread could take a reference; only create one here if
    # setup_environment is somehow called against an app that skipped that.
    if not hasattr(app, "db_ready"):
        app.db_ready = threading.Event()

    def _init_databases_and_schedulers():
        with app.app_context():
            import time
            from concurrent.futures import ThreadPoolExecutor, as_completed

            from database.chart_prefs_db import ensure_chart_prefs_tables_exists
            from database.market_calendar_db import ensure_market_calendar_tables_exists
            from database.qty_freeze_db import ensure_qty_freeze_tables_exists
            from database.strategy_portfolio_db import (
                ensure_strategy_portfolio_tables_exists,
            )

            db_init_functions = [
                ("Auth DB", ensure_auth_tables_exists),
                # After Auth DB: it puts the logged-in broker's keys back in
                # place, reading the stored session from the auth table.
                ("Broker Keys DB", ensure_broker_keys_tables_exists),
                ("User DB", ensure_user_tables_exists),
                ("Master Contract DB", ensure_master_contract_tables_exists),
                ("API Log DB", ensure_api_log_tables_exists),
                ("Analyzer DB", ensure_analyzer_tables_exists),
                ("Settings DB", ensure_settings_tables_exists),
                ("Chartink DB", ensure_chartink_tables_exists),
                ("Traffic Logs DB", ensure_traffic_logs_exists),
                ("Latency DB", ensure_latency_tables_exists),
                ("Sandbox DB", ensure_sandbox_tables_exists),
                ("Strategy Module DB", ensure_strategy_module_tables_exists),
                ("Action Center DB", ensure_action_center_tables_exists),
                ("Chart Prefs DB", ensure_chart_prefs_tables_exists),
                ("Market Calendar DB", ensure_market_calendar_tables_exists),
                ("Qty Freeze DB", ensure_qty_freeze_tables_exists),
                ("Historify DB", ensure_historify_tables_exists),
                ("Flow DB", ensure_flow_tables_exists),
                ("Scalping DB", ensure_scalping_tables_exists),
                ("Watchlist DB", ensure_watchlist_tables_exists),
                ("Alert Log DB", ensure_alert_log_tables_exists),
                ("Alert Channels DB", ensure_alert_channel_tables_exists),
                ("Chart Sync DB", ensure_chart_sync_tables_exists),
                ("Leverage DB", ensure_leverage_tables_exists),
                ("Strategy Portfolio DB", ensure_strategy_portfolio_tables_exists),
                ("Agent DB", ensure_agent_tables_exists),
                # Created here, not left to APScheduler's own CREATE TABLE in
                # scheduler.start(). That DDL would otherwise run further down
                # this function, after db_ready releases the rest of the boot,
                # and has to win the write lock against it. This phase is
                # single-threaded, so the same DDL runs uncontended. See #1750.
                ("Scheduler Job Stores", ensure_jobstore_tables_exist),
            ]

            db_init_start = time.time()
            # max_workers=1 on purpose: most of the functions above target the
            # same file (openalgo.db), and SQLite permits one writer per file,
            # so running them concurrently made them contend for the write lock
            # rather than progress in parallel - the "database is locked" seen
            # on fresh installs. The parallelism was never real; serialising is
            # measurably faster on the restart path because it stops threads
            # queueing behind each other. See PR #1734.
            #
            # The executor is kept rather than a plain loop so each function
            # stays its own future: one database failing to initialise must not
            # abort the other nineteen.
            with ThreadPoolExecutor(max_workers=1) as executor:
                futures = {executor.submit(func): name for name, func in db_init_functions}
                for future in as_completed(futures):
                    db_name = futures[future]
                    try:
                        future.result()
                    except Exception:
                        logger.exception(f"Failed to initialize {db_name}")

            db_init_time = (time.time() - db_init_start) * 1000
            logger.debug(f"All databases initialized ({db_init_time:.0f}ms)")

            # The strategy book must be listening before any order can be
            # accepted: order.placed carries the only copy of the strategy tag,
            # so an order placed before this registration loses its attribution
            # permanently. Registered ahead of db_ready for that reason.
            # Retried rather than attempted once: the failure that matters here
            # is a transient one (the DB file briefly unavailable because the
            # out-of-process websocket proxy holds the write lock), and losing
            # it means every order placed afterwards is unattributable. Startup
            # still proceeds if it ultimately fails - a P&L ledger must not keep
            # the platform from trading - but the book then reports itself
            # unavailable instead of an innocent zero, so nothing downstream can
            # mistake it for a flat strategy.
            for _attempt in range(1, 4):
                try:
                    from database.strategy_book_db import init_strategy_book_db
                    from subscribers.strategy_book_subscriber import (
                        register as register_strategy_book,
                    )
                    from utils.event_bus import bus as _bus

                    init_strategy_book_db()
                    register_strategy_book(_bus)
                    break
                except Exception:
                    logger.exception(
                        f"Failed to initialize strategy book (attempt {_attempt} of 3)"
                    )
                    time.sleep(0.5 * _attempt)
            else:
                logger.error(
                    "Strategy book unavailable after 3 attempts. Orders will still be "
                    "placed, but per-strategy P&L will report an error until restart "
                    "rather than a misleading zero."
                )

            # Signal that DB tables are ready (unblocks cache restoration)
            app.db_ready.set()

            # Initialize schedulers AFTER database initialization
            try:
                init_python_strategy()
                logger.debug("Python strategy scheduler initialized")
            except Exception as e:
                logger.error(f"Failed to initialize Python strategy scheduler: {e}")

            try:
                from services.flow_scheduler_service import init_flow_scheduler

                init_flow_scheduler()
                logger.debug("Flow scheduler initialized")
            except Exception as e:
                logger.error(f"Failed to initialize Flow scheduler: {e}")

            try:
                from services.flow_order_update_monitor_service import (
                    restore_order_update_watches,
                )

                restore_order_update_watches()
            except Exception:
                logger.exception("Failed to restore Flow order-update watches")

            try:
                from services.flow_price_monitor_service import restore_price_alerts

                restore_price_alerts()
            except Exception:
                logger.exception("Failed to restore Flow price alerts")

            try:
                from services.flow_scheduler_service import reconcile_scheduler_jobs

                reconcile_scheduler_jobs()
            except Exception:
                logger.exception("Failed to reconcile Flow scheduler jobs")

            try:
                from services.historify_scheduler_service import init_historify_scheduler

                init_historify_scheduler(socketio=socketio)
                logger.debug("Historify scheduler initialized")
            except Exception as e:
                logger.error(f"Failed to initialize Historify scheduler: {e}")

            try:
                # Multi-leg options strategies with end-to-end risk management.
                # Starts its own order-update subscriber, crash recovery, price
                # feed, checkpoint writer and scheduler, in that order.
                from services.strategy_module.runtime import start_strategy_module

                start_strategy_module()
                logger.debug("Strategy module initialized")
            except Exception as e:
                logger.error(f"Failed to initialize Strategy module: {e}")

            try:
                # Server-side scalping SL / target / trailing-stop engine. Runs
                # browser-independently so stops keep working after the user
                # leaves /scalping or closes the tab. Idles when no SL is set.
                from services.scalping_risk_monitor_service import start_scalping_risk_monitor

                start_scalping_risk_monitor()
                logger.debug("Scalping risk monitor initialized")
            except Exception as e:
                logger.error(f"Failed to initialize Scalping risk monitor: {e}")

            # Auto-reconnect the WhatsApp bot if a paired session is persisted.
            # Without this, every server restart would leave is_ready()=False
            # and every /notify call would 409 "pair first" — even though the
            # encrypted session blob is sitting in openalgo.db ready to use.
            # We do this on a background thread so a slow WhatsApp handshake
            # never delays the Flask boot.
            def _autostart_whatsapp_bot():
                try:
                    from database.whatsapp_db import get_bot_config
                    from services.whatsapp_bot_service import whatsapp_bot_service

                    if not get_bot_config().get("is_paired"):
                        logger.debug("WhatsApp: no paired session, skipping auto-start")
                        return
                    ok, msg = whatsapp_bot_service.start_bot()
                    if ok:
                        logger.info("WhatsApp bot auto-started from persisted session")
                    else:
                        logger.warning("WhatsApp bot auto-start failed: %s", msg)
                except Exception:
                    logger.exception("WhatsApp bot auto-start crashed")

            import threading as _threading

            _threading.Thread(
                target=_autostart_whatsapp_bot,
                daemon=True,
                name="WhatsAppAutoStart",
            ).start()

            try:
                from blueprints.agent import (
                    background_engine,
                    queue_channel_message,
                    start_channel_resume,
                    start_channel_turn,
                    start_unattended_turn,
                )
                from services.agent import chat_bridge
                from services.agent import clock as agent_clock

                agent_clock.start(app, start_unattended_turn, background_engine)
                chat_bridge.connect(
                    app, start_channel_turn, start_channel_resume, queue_channel_message
                )
            except Exception:
                logger.exception("Could not start the agent clock")

            # Auto-start analyzer mode services (depends on DB being ready)
            try:
                from database.agent_db import any_paper_bot
                from database.settings_db import get_analyze_mode

                if get_analyze_mode() or any_paper_bot():
                    from sandbox.execution_thread import start_execution_engine
                    from sandbox.squareoff_thread import start_squareoff_scheduler

                    def start_engine():
                        success, message = start_execution_engine()
                        return ("execution_engine", success, message)

                    def start_scheduler():
                        success, message = start_squareoff_scheduler()
                        return ("squareoff_scheduler", success, message)

                    def run_catchup():
                        from sandbox.position_manager import catchup_missed_settlements

                        catchup_missed_settlements()
                        return ("catchup_settlement", True, "Completed")

                    with ThreadPoolExecutor(max_workers=3) as executor:
                        futures = [
                            executor.submit(start_engine),
                            executor.submit(start_scheduler),
                            executor.submit(run_catchup),
                        ]
                        for future in as_completed(futures):
                            try:
                                service_name, success, message = future.result()
                                if service_name == "execution_engine":
                                    if success:
                                        logger.debug(
                                            "Execution engine auto-started (Analyzer mode is ON)"
                                        )
                                    else:
                                        logger.warning(
                                            f"Failed to auto-start execution engine: {message}"
                                        )
                                elif service_name == "squareoff_scheduler":
                                    if success:
                                        logger.debug(
                                            "Square-off scheduler auto-started (Analyzer mode is ON)"
                                        )
                                    else:
                                        logger.warning(
                                            f"Failed to auto-start square-off scheduler: {message}"
                                        )
                                elif service_name == "catchup_settlement":
                                    logger.debug("Catch-up settlement check completed on startup")
                            except Exception as e:
                                logger.error(f"Error starting service: {e}")
            except Exception as e:
                logger.error(f"Error checking analyzer mode on startup: {e}")

            # Auto-start Telegram bot if it was active (after DB tables exist).
            # initialize_bot_sync is the one entry point: which validation path
            # it takes for this runtime is the service's decision, so this
            # block no longer inspects the runtime or builds an event loop.
            try:
                bot_config = get_bot_config()
                if bot_config.get("is_active") and bot_config.get("bot_token"):
                    logger.debug("Auto-starting Telegram bot (background)...")

                    success, message = telegram_bot_service.initialize_bot_sync(
                        token=bot_config["bot_token"]
                    )
                    if success:
                        success, message = telegram_bot_service.start_bot()
                        if success:
                            logger.debug(f"Telegram bot auto-started successfully: {message}")
                        else:
                            logger.error(f"Failed to auto-start Telegram bot: {message}")
                    else:
                        logger.error(f"Failed to initialize Telegram bot: {message}")
            except Exception as e:
                logger.error(f"Error auto-starting Telegram bot: {e}")

            try:
                from services.update_check import checker as update_checker

                update_checker.start()
            except Exception:
                logger.exception("Could not start the update check")

    threading.Thread(target=_init_databases_and_schedulers, daemon=True).start()


app = create_app()

# Explicitly call the setup environment function
setup_environment(app)

# Under eventlet, start the green thread that runs calls real OS threads hand
# to the hub (utils.real_threading.run_on_hub). This runs at import, on the
# hub's own thread, which is what it must be started from. A no-op under the
# gthread worker and the dev server, where nothing needs marshalling.
from utils.real_threading import start_hub_worker

start_hub_worker()

# Restore caches from database in background (not needed until first trade/lookup)
import threading


def _restore_caches_background():
    # Wait for DB tables to be created before querying
    app.db_ready.wait()
    with app.app_context():
        try:
            from database.cache_restoration import restore_all_caches

            cache_result = restore_all_caches()

            # A contract downloaded today before the cutoff, by a run that
            # stopped before the cutoff: refresh it then, as that run would
            # have (issue #2533).
            try:
                from utils.auth_utils import schedule_cutoff_refresh

                schedule_cutoff_refresh((cache_result.get("symbol_cache") or {}).get("broker"))
            except Exception:
                logger.exception("Could not schedule the master contract cutoff refresh")

            if cache_result["success"]:
                symbol_count = cache_result["symbol_cache"].get("symbols_loaded", 0)
                auth_count = cache_result["auth_cache"].get("tokens_loaded", 0)
                if symbol_count > 0 or auth_count > 0:
                    logger.debug(
                        f"Cache restoration: {symbol_count} symbols, {auth_count} auth tokens"
                    )
        except Exception as e:
            logger.debug(f"Cache restoration skipped: {e}")


threading.Thread(target=_restore_caches_background, daemon=True).start()


# Database session cleanup (teardown handler)
@app.teardown_appcontext
def shutdown_database_sessions(exception=None):
    """Remove all scoped sessions after each request to prevent FD leaks.

    The registry lives in utils/db_sessions.py so that background threads,
    which have no app context and never reach this handler, release exactly
    the same set.
    """
    from utils.db_sessions import remove_all_scoped_sessions

    remove_all_scoped_sessions()



# Integrate the WebSocket proxy server with the Flask app. Where it runs is
# decided in one place, websocket_proxy.app_integration.resolve_proxy_mode():
# a child *process* under gunicorn with either worker (so the proxy's asyncio
# loop never shares an eventlet hub, issue #1421, and under gthread stays out
# of the process that places orders), a real OS thread on the dev server, and
# nothing here under Docker, where start.sh runs it. Under eventlet that is
# exactly what this block used to decide itself.
logger.debug("Starting WebSocket proxy")
start_websocket_proxy(app)

# Under the gthread worker, end Socket.IO sessions as soon as gunicorn starts
# its graceful stop: each open session holds a worker thread, and a thread
# still held when the window closes turns the stop into a kill. A no-op under
# eventlet and on the dev server.
from utils.shutdown import start_drain_watcher

start_drain_watcher()

# Start Flask development server with SocketIO support if directly executed
if __name__ == "__main__":
    host_ip = os.getenv("FLASK_HOST_IP", "127.0.0.1")
    port = int(os.getenv("FLASK_PORT", 5000))
    debug = os.getenv("FLASK_DEBUG", "False").lower() in ("true", "1", "t")

    # Refuse to run the Werkzeug debugger on a non-loopback interface.
    # Werkzeug's interactive debugger is an RCE primitive — exposing it on a
    # public or LAN address is a critical risk, and a surprisingly common
    # misconfiguration (FLASK_DEBUG=True left on + FLASK_HOST_IP=0.0.0.0).
    # Users who explicitly need debug on a trusted LAN can set
    # FLASK_DEBUG_ALLOW_EXTERNAL=true to opt out of this guard.
    _LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1", ""}
    _allow_external_debug = os.getenv("FLASK_DEBUG_ALLOW_EXTERNAL", "False").lower() in (
        "true",
        "1",
        "t",
    )
    if debug and host_ip not in _LOOPBACK_HOSTS and not _allow_external_debug:
        sys.stderr.write(
            "\n"
            "\033[91m\033[1m"
            "REFUSING TO START: FLASK_DEBUG=True with FLASK_HOST_IP="
            f"{host_ip!r}\033[0m\n"
            "\033[91m"
            "The Werkzeug interactive debugger is an RCE primitive and must\n"
            "never be reachable from the network. Fix one of the following:\n"
            "  1. Set FLASK_DEBUG=False in .env (recommended for anything\n"
            "     beyond local development).\n"
            "  2. Set FLASK_HOST_IP=127.0.0.1 in .env to bind to loopback.\n"
            "  3. If you truly need debug on a trusted LAN, set\n"
            "     FLASK_DEBUG_ALLOW_EXTERNAL=true in .env to override this\n"
            "     guard. You are responsible for the consequences.\n"
            "\033[0m\n"
        )
        sys.exit(1)

    # Start ngrok tunnel if enabled
    should_start_ngrok = True
    if debug:
        should_start_ngrok = os.environ.get("WERKZEUG_RUN_MAIN") == "true"

    if should_start_ngrok and os.getenv("NGROK_ALLOW", "FALSE").upper() == "TRUE":
        from utils.ngrok_manager import start_ngrok_tunnel

        start_ngrok_tunnel(port)

    # Exclude strategies and logs directories from reloader
    reloader_options = {
        "exclude_patterns": [
            "*/strategies/*",
            "*/log/*",
            "*.log",
            "*.bak",
        ]
    }
    # Suppress Flask/Werkzeug's default startup banner — our banner replaces it
    import flask.cli

    flask.cli.show_server_banner = lambda *_: None

    # Print startup banner NOW — right before the server starts accepting connections.
    # When the user sees this banner, the portal is ready to load.
    if not debug or os.environ.get("WERKZEUG_RUN_MAIN") == "true":
        from utils.version import get_version as _get_ver

        _ver = _get_ver()
        _dip = host_ip
        if host_ip == "0.0.0.0":
            import socket as _sk

            try:
                _s = _sk.socket(_sk.AF_INET, _sk.SOCK_DGRAM)
                _s.connect(("8.8.8.8", 80))
                _dip = _s.getsockname()[0]
                _s.close()
            except Exception:
                _dip = "127.0.0.1"
        _wu = f"http://{_dip}:{port}"
        _wsu = f"ws://{_dip}:{os.getenv('WEBSOCKET_PORT', 8765)}"
        _du = "https://docs.openalgo.in"
        G, C, M, W, Y, R, BD, DM = (
            "\033[92m",
            "\033[96m",
            "\033[95m",
            "\033[97m",
            "\033[93m",
            "\033[0m",
            "\033[1m",
            "\033[2m",
        )
        _ae = re.compile(r"\x1B\[[0-9;]*m")

        def _vl(t):
            return len(_ae.sub("", t))

        _t = f" OpenAlgo v{_ver} "
        _sl = "Your Personal Algo Trading Platform"
        _samps = [
            "",
            _sl,
            f"{W}{BD}Endpoints{R}",
            f"{W}Web App{R}    {C}{_wu}{R}",
            f"{W}WebSocket{R}  {M}{_wsu}{R}",
            f"{W}Docs{R}       {Y}{_du}{R}",
            f"{W}Status{R}     {G}{BD}Ready{R}",
        ]
        _iw = max(50, max((_vl(s) for s in _samps), default=0))
        _W = max(_iw + 4, len(_t) + 5)
        _enc = getattr(sys.stdout, "encoding", None) or "utf-8"
        try:
            "\u256d\u256e\u2570\u256f\u2502\u2500".encode(_enc)
            TL, TR, BL, BR, H, V = "\u256d", "\u256e", "\u2570", "\u256f", "\u2500", "\u2502"
        except Exception:
            TL, TR, BL, BR, H, V = "+", "+", "+", "+", "-", "|"

        def _ml(t=""):
            p = max(_W - 4 - _vl(t), 0)
            return f"{C}{V}{R} {t}{' ' * p} {C}{V}{R}"

        _slp = max((_W - 4 - _vl(_sl)) // 2, 0)
        _srp = max(_W - 4 - _vl(_sl) - _slp, 0)
        _td = max(0, _W - 5 - len(_t))
        print(
            "\n".join(
                [
                    "",
                    f"{C}{TL}{H * 3}{G}{BD}{_t}{R}{C}{H * _td}{TR}{R}",
                    _ml(),
                    f"{C}{V}{R} {' ' * _slp}{DM}{_sl}{R}{' ' * _srp} {C}{V}{R}",
                    _ml(),
                    _ml(f"{W}{BD}Endpoints{R}"),
                    _ml(f"{W}Web App{R}    {C}{_wu}{R}"),
                    _ml(f"{W}WebSocket{R}  {M}{_wsu}{R}"),
                    _ml(f"{W}Docs{R}       {Y}{_du}{R}"),
                    _ml(),
                    _ml(f"{W}Status{R}     {G}{BD}Ready{R}"),
                    _ml(),
                    f"{C}{BL}{H * (_W - 2)}{BR}{R}",
                    "",
                ]
            ),
            flush=True,
        )

    # Ctrl+C must stop every background writer and release this thread's
    # sessions before the interpreter goes, or the instance keeps writing to
    # health.db and the next start contends with a live writer rather than a
    # stale lock (issue #2031). The schedulers count as writers: left running
    # they keep firing while the interpreter tears down, into thread pools it
    # has already closed, which is a traceback a tick until the process goes.
    # Only in the process that actually serves: the reloader parent has none of
    # this to stop, and under gunicorn this block never runs.
    if not debug or os.environ.get("WERKZEUG_RUN_MAIN") == "true":
        from utils.shutdown import install_signal_handlers

        install_signal_handlers()

    socketio.run(app, host=host_ip, port=port, debug=debug, reloader_options=reloader_options)
