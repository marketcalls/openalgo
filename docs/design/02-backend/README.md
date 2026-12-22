# 02 - Backend Architecture

## Overview

OpenAlgo uses Flask 3.1 with Flask-RESTX, Flask-SocketIO, Flask-Limiter, Flask-WTF CSRF, SQLAlchemy, APScheduler, DuckDB, ZeroMQ, and a separate asyncio WebSocket proxy. Python `>=3.12` is required.

The backend is a single-user application. Production requires exactly one Gunicorn worker process (`-w 1`) because Socket.IO and other application state are in-process. Eventlet is the default worker; `OPENALGO_WORKER_CLASS='gthread'` opts into a fixed pool of 64 request threads through the supplied launcher. `uv run app.py` uses standard threading and ignores that setting. See the [worker switching guide](../../gthread/README.md).

Process-local caches and the EventBus are not cross-process coordination mechanisms. Cross-process market-data and selected cache invalidation paths use ZeroMQ.

## Request Surfaces

| Surface | Registration | Authentication |
|---|---|---|
| REST v1 | `restx_api/__init__.py`, prefix `/api/v1` | OpenAlgo API key, or a signed-in device's Bearer token checked by a `before_request` gate; CSRF exempt |
| Session APIs and webhooks | `blueprints/*.py` | Flask session, webhook secret, or explicit exemption |
| React bundle | `blueprints/react_app.py` | Route-specific frontend/auth gates |
| Socket.IO | `extensions.py` and subscribers | Flask/Socket.IO lifecycle |
| Market-data WebSocket | `websocket_proxy/server.py`, port 8765 | Authenticate action with API key, or a signed-in device's access token |
| Remote MCP | Conditional in `app.py` | OAuth 2.1 bearer tokens |
| Device sign-in | `blueprints/device_oauth.py` (`/.well-known/openalgo-device`, `/oauth/device/*`), `blueprints/devices.py` (`/devices/api/*`), always registered | None for discovery; the device code or refresh token for the machine endpoints; Flask session and CSRF for the session API |
| Chart sync | `blueprints/chart_sync.py`, prefix `/chart-sync` | Flask session (web save), or a device token with `read:charts` (device reads) |

Flask-RESTX's Swagger UI is intentionally disabled through `doc=False`. `docs/api` is the maintained external contract.

## Application Factory

`create_app()` initializes Flask, Socket.IO, EventBus subscribers, CSRF, limiter, CORS, CSP, security middleware, traffic/latency/health hooks, React routes, RESTX, feature blueprints, and teardown handlers. Remote MCP blueprints are imported and registered only when `MCP_HTTP_ENABLED=True` passes startup safety checks. Device sign-in (`init_device_auth()`) is registered right after RESTX on every install, whatever its admin switch says, and is independent of Remote MCP.

## Service Flow

```text
HTTP resource or blueprint
        |
        v
schema/session validation
        |
        v
service orchestration
   |          |          |
   v          v          v
live broker  sandbox   Action Center
module       manager   pending execution
        |
        v
typed EventBus events -> log / Socket.IO / Telegram / WhatsApp subscribers
```

Order services strip sensitive fields before logging events. Analyzer mode routes supported operations to sandbox managers. Semi-auto mode queues eligible operations in Action Center and blocks specific destructive calls according to each service's policy.

## Persistence

SQLAlchemy modules use scoped sessions and `NullPool` for SQLite. `app.py` removes known scoped sessions after every request. Historify owns a separate DuckDB file and its own connection discipline. See [18 Database Structure](../18-database-structure/).

## Background Components

- APScheduler jobs for Flow, Python strategies, Historify, and maintenance paths.
- Sandbox execution, square-off, and settlement workers.
- Broker keepalive service.
- Scalping risk monitor that subscribes to live ticks and survives browser navigation.
- Telegram/WhatsApp service startup when configured.
- WebSocket proxy child process under either Gunicorn worker, a separately started process in Docker, or a real OS thread in direct development startup.
- Health metrics and database initialization work.

## Security Boundaries

- `APP_KEY` and `API_KEY_PEPPER` are startup requirements.
- Broker tokens, saved broker application keys, and retrievable API keys are Fernet-encrypted; API-key verification uses Argon2 plus a pepper.
- Session routes retain CSRF except explicit callbacks/webhooks/logout/health exemptions.
- `/api/v1` is CSRF-exempt because it uses API-key authentication, or a signed-in device's Bearer token; neither involves a cookie.
- Device sign-in keeps device codes and refresh tokens only as digests keyed from `API_KEY_PEPPER`, and signs its access tokens with the key pair it shares with Remote MCP. See [62 Device Sign-in and Chart Sync](../62-device-sign-in-and-chart-sync/README.md).
- CORS, CSP, proxy-header trust, IP bans, cookie security, and session expiry are environment controlled.
- Debug mode on a non-loopback host is refused unless explicitly overridden; Remote MCP refuses debug mode.

## Key Files

| File | Purpose |
|---|---|
| `app.py` | Factory, registration, setup, startup |
| `restx_api/__init__.py` | Public v1 namespace registry |
| `blueprints/react_app.py` | SPA serving and route aliases |
| `services/order_router_service.py` | Auto/semi-auto routing |
| `utils/plugin_loader.py` | Broker discovery and lazy auth imports |
| `database/engine_factory.py` | SQLite engine policy |
| `utils/event_bus.py` | Per-process async event dispatch |
| `websocket_proxy/app_integration.py` | Proxy lifecycle selection |
