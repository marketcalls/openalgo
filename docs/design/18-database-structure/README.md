# 18 - Database Structure

## Store Inventory

OpenAlgo uses local persistence split by workload. Defaults come from `.sample.env`.

| Store | Configuration | Default | Responsibility |
|---|---|---|---|
| Main | `DATABASE_URL` | `sqlite:///db/openalgo.db` | Users, auth, API keys, settings, strategies, Flow, calendar, messaging config, chart prefs, Action Center, scalping, device sign-in, chart sync |
| Traffic | `LOGS_DATABASE_URL` | `sqlite:///db/logs.db` | HTTP traffic, 404 activity, IP bans/security data |
| Latency | `LATENCY_DATABASE_URL` | `sqlite:///db/latency.db` | API/broker timing telemetry |
| Health | `HEALTH_DATABASE_URL` | `sqlite:///db/health.db` | FD, memory, DB, WebSocket, thread metrics |
| Sandbox | `SANDBOX_DATABASE_URL` | `sqlite:///db/sandbox.db` | Simulated orders, trades, positions, holdings, funds, config, GTT tables |
| Historify | implementation path setting | `db/historify.duckdb` | Candles, catalog, watchlist, jobs, metadata, schedules |

The sample environment currently names `HISTORIFY_DATABASE_URL`, while `database/historify_db.py` reads `HISTORIFY_DATABASE_PATH`. This is a known configuration naming conflict, not a documentation alias; see `docs/prd/CONFLICTS.md`.

## Engine Policy

`database/engine_factory.py` creates SQLite engines with `NullPool`. Each scoped session gets a short-lived connection instead of retaining file descriptors across long-running worker lifetimes. `check_same_thread=False` allows scoped use across the app's thread model, but callers still must not share a SQLAlchemy session concurrently.

`app.py` registers teardown removal for the scoped sessions used by database modules. Adding a new scoped session requires adding it to the teardown inventory or using a context-managed pattern that closes it reliably.

## Main Database Domains

| Module | Main tables/concern |
|---|---|
| `auth_db.py`, `user_db.py` | Broker auth, API keys, active sessions, login audit, local user |
| `broker_keys_db.py` | Encrypted per-broker application keys and one-use pending-login digests |
| `settings_db.py`, `leverage_db.py` | Analyzer and application settings |
| `chartink_db.py`, `flow_db.py` | Automation definitions and executions |
| `action_center_db.py` | Pending semi-auto requests and approval outcome |
| `market_calendar_db.py`, `qty_freeze_db.py` | Exchange calendar and freeze quantities |
| `telegram_db.py`, `whatsapp_db.py` | Bot configuration, linked users, notification state |
| `oauth_db.py` | Remote MCP clients and refresh tokens; `oauth_signing_keys`, shared by Remote MCP and device sign-in |
| `device_auth_db.py` | `device_auth_settings` (the Admin, Device sign-in row), `device_authorizations`, `device_grants`, `device_refresh_tokens` |
| `chart_sync_db.py` | `chart_sync_state` and `chart_sync_drawings`, the chart setup the web saves for devices |
| `chart_prefs_db.py`, `strategy_portfolio_db.py` | Workspace and portfolio state |
| `scalping_db.py` | Mode-separated tracked legs and stop/trailing-stop configuration |

Device sign-in stores device codes, user codes and refresh tokens only as HMAC-SHA256 digests keyed from `API_KEY_PEPPER` (no column is Fernet-encrypted, so neither re-encryption list changes). See [62 Device Sign-in and Chart Sync](../62-device-sign-in-and-chart-sync/README.md).

## Sandbox Database

Sandbox initialization is self-healing: startup must ensure every required table exists even if a prior initialization was partial. The sandbox GTT tables (`sandbox_gtt`, `sandbox_gtt_legs`) back the analyzer GTT services; `sandbox/gtt_manager.py` owns every transition. `sandbox_stop_triggers` holds one row for each resting SL order whose trigger was touched, with that trigger; `sandbox/stop_triggers.py` writes it with the order's status and removes it when the order ends. Order, trade, position and GTT prices use `SandboxPrice` (`database/sandbox_types.py`): still `DECIMAL(10, 2)`, read in full for a crypto exchange and at two places for every other. `sandbox_positions.contract_value` and `sandbox_trades.contract_value` keep the size of a crypto contract (`sandbox/contract_size.py`), because the broker's list drops the contract once it has expired; they are empty for an Indian exchange.

The sandbox managers own execution, order state, position netting, holdings/T+1 behavior, funds/margin, square-off, and settlement. No live broker order call belongs in this database layer.

## Historify DuckDB

Historify is columnar rather than SQLAlchemy/SQLite. It stores:

- `market_data` and indexes for OHLCV/OI queries.
- `watchlist` and `data_catalog`.
- Download job and job-item state.
- Symbol metadata.
- Schedules and schedule executions.

The history REST service reads it only when `source="db"`; default history remains broker API data.

## Time And Secrets

- Persist timezone-aware values where the model supports them; user-facing market/session behavior is generally IST.
- Never log or copy decrypted API keys, broker tokens, TOTP secrets, bot tokens, or OAuth credentials.
- Encryption helpers are module-specific because not every store derives Fernet keys identically.

## Schema Changes

There is no general Alembic migration layer. Every schema change requires an idempotent script in `upgrade/`, registered in `upgrade/migrate_all.py`, because existing installations upgrade through that runner. Startup `create_all` or a startup-only repair is not a substitute. Scripts support `--status`, preserve customized values, and backfill from existing data. Test on both fresh files and populated copies with the prior schema; handle SQLite constraint changes with a table rebuild or appropriate index migration.

A migration in `REQUIRED_MIGRATIONS` (`upgrade/migrate_all.py`) makes the runner exit non-zero when it fails; `migrate_device_auth.py` is one, because without its tables every device sign-in fails. `migrate_chart_sync.py` is deliberately not required: the app creates its tables at startup. `upgrade/rotate_pepper.py` and `upgrade/reset_admin_password.py` are run by an operator, never by the runner, and both sign out every signed-in device.

## Backups

Back up all six configured stores before an upgrade. Keep the original `.env` with the backup: its pepper and Fernet salt protect saved broker keys and tokens. Copying only `openalgo.db` omits traffic/security history, latency/health telemetry, sandbox state, and local historical candles.
