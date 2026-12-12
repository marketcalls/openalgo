# WebSocket Proxy PRD

## Purpose

The WebSocket proxy gives frontend and external clients one authenticated protocol for broker-normalized live market data. Broker-specific adapters own upstream connections; the proxy owns client authentication, subscription state, public tick fan-out, and lifecycle diagnostics.

## Client Protocol

Clients connect to `WEBSOCKET_HOST:WEBSOCKET_PORT` and send JSON action envelopes.

| Action | Current behavior | A signed-in device needs |
|---|---|---|
| `authenticate` or `auth` | Accepts `api_key` or `apikey`, resolves the active user and broker, and creates or reuses an adapter; or `access_token`, a signed-in device's token (below) | Any valid device token |
| `subscribe` | Accepts one symbol or a symbols array and stores `LTP`, `Quote`, or `Depth` subscriptions | `read:market` |
| `unsubscribe` | Removes requested subscriptions | `read:market` |
| `unsubscribe_all` | Removes all subscriptions for the client | `read:market` |
| `subscribe_orders`, `unsubscribe_orders` | Starts or stops the account-level order-update stream | `read:account` |
| `get_broker_info` | Returns authenticated broker and feature information | Any valid device token |
| `get_supported_brokers` | Returns broker discovery information | Any valid device token |
| `ping` | Returns a pong and echoes `_pingId` when supplied | Any valid device token |

Mode values normalize from names and integers: `LTP`/`1`, `Quote`/`2`, and `Depth`/`3`. Subscription responses report per-symbol success or failure. Clients that do not authenticate within `WS_AUTH_GRACE_SECONDS` are disconnected; the default is 15 seconds.

## Signed-in Devices

The OpenAlgo mobile and TV apps authenticate with `{"action": "authenticate", "access_token": "<token>"}`, the token they also send to `/api/v1` (design: [device-auth.md](device-auth.md#websocket-proxy), code: `websocket_proxy/device_auth.py`). A message with `api_key` or `apikey` takes the API-key path whatever else it carries; API-key sockets behave exactly as before.

- **`auth_kind`.** Every signed-in socket records how it signed in, `"api_key"` or `"device"`, together with `user_mapping`; a device socket also records its device in `device_sockets` (grant id, user, scopes, token expiry, address). Both are recorded before any broker step, so a socket whose broker is logged out stays a device socket for every check, and both are removed in `cleanup_client`.
- **Fail closed.** Every action is checked once at the dispatch point, on the derived action (`action`, else `type`), against the table above. A device socket is refused (`NOT_PERMITTED`) an action it lacks the permission for, and any action not in the table; a signed-in socket with no known `auth_kind` is refused every action. An open socket cannot switch method: an API-key socket sending a token, or a device socket sending an API key, is refused and keeps its sign-in.
- **Re-authentication.** A device socket renews its sign-in by sending `authenticate` with a new token of the same device; the expiry and scopes change, the adapter and the subscriptions stay, and subscriptions a narrower token no longer allows are dropped and reported. Three refused tokens on one socket close it with 4401 `sign-in failed`.
- **The sweep.** Every 15 seconds the proxy closes device sockets more than 30 seconds past their token's expiry with 4401 `sign-in expired`, and, in one query for every connected device, those whose device was signed out with 4403 `device signed out`, and, while the admin has device sign-in turned off (one more query, read from the database), every device socket with 4403 `device sign-in turned off`. The sweep is the fallback: a sign-out, and the admin turning device sign-in off, normally reach the proxy at once as `DEVICE_REVOKE` on the ZeroMQ bus (published through the shared publisher, which connects; the proxy's SUB stays the single binder), handled before market-data parsing. Every `authenticate` with a device token reads the switch afresh from the database, so a change on Admin, Device sign-in needs no restart of the proxy.
- **Daily logout and broker changes.** Device sockets are closed with 1012 like every other socket when the broker token changes; on reconnect they authenticate to OpenAlgo with the token and get `BROKER_ERROR` while the broker is logged out, as API-key sockets do.
- **Logging.** The proxy writes no audit file; it writes INFO lines for every device sign-in, refusal and close with the device id and the client address (resolved from the handshake under the same trusted-proxy rule as HTTP), and records the device's last use at most once a minute, on a writer thread of its own, so a locked openalgo.db (a broker login's master contract download) never stalls the event loop. Its database reads go through `utils.db_sessions.session_cleanup()`, and it reads the public halves of the trusted signing keys from the keys directory, so it runs with the project root as its working directory or an absolute `MCP_OAUTH_KEYS_DIR`.

## Internal Data Topology

```text
broker upstream WebSockets
  -> broker adapters / connection pools
  -> shared ZeroMQ PUB sockets connect to ZMQ_HOST:ZMQ_PORT
  -> proxy ZeroMQ SUB socket binds ZMQ_HOST:ZMQ_PORT and subscribes to all topics
  -> O(1) subscription index
  -> authenticated WebSocket clients
```

The bind/connect direction is deliberate: one proxy subscriber binds while multiple broker publishers connect. Private order, position, and margin topics are not fanned out as public market data. Higher-detail public data may satisfy lower-detail subscriptions where the proxy's mode rules allow it.

## Connection And Subscription Requirements

- Track connected clients, client subscriptions, user mappings, broker mappings, adapter references, and an O(1) subscription index.
- Share broker feeds where possible and reference-count frontend subscriptions.
- Default connection-pool capacity is 1000 symbols per connection and 3 connections; `MAX_SYMBOLS_PER_WEBSOCKET` and `MAX_WEBSOCKET_CONNECTIONS` configure those limits.
- `WS_MAX_QUEUE`, `WS_PING_INTERVAL`, and `WS_PING_TIMEOUT` configure server queue and protocol heartbeat behavior.
- Disconnect cleanup must remove client indexes and release an adapter only after the user's remaining clients no longer require it.
- Re-authentication with unchanged broker/feed tokens must not tear down the shared feed.
- Frontend market data must automatically reconnect, pause/resume for page visibility, and use `/api/v1/multiquotes` as REST fallback where implemented.

## Process Model

| Environment | Proxy lifecycle |
|---|---|
| Docker or `APP_MODE=standalone` | Started separately by the container startup path |
| Gunicorn with eventlet (default) or gthread (opt-in) | Spawned as a child Python process; gthread also supervises and restarts it |
| Development server (`uv run app.py`) | Runs in a real OS thread with its own asyncio event loop; ignores `OPENALGO_WORKER_CLASS` |

Both production modes require a single Gunicorn worker process (`-w 1`); opt-in gthread uses 64 request threads inside that worker. The proxy is a separate process, not an in-process production daemon thread. See the [worker guide](../gthread/README.md).

## Operational Requirements

- Shutdown must close WebSocket and ZeroMQ resources and stop the child process or OS thread.
- Proxy stats are written to `WS_PROXY_STATS_FILE`, defaulting to `log/ws_proxy_stats.json`.
- Stale-tick and connection failures must be observable through logs/stats without emitting private credentials.
- The WebSocket stream is distinct from REST depth: `/api/v1/depth` returns one snapshot.

## Ownership And Coverage

| Area | Source |
|---|---|
| Client actions, ZMQ subscriber, fan-out | `websocket_proxy/server.py` |
| Device tokens on the socket, the action table, the sweep's reads | `websocket_proxy/device_auth.py` |
| Connection pools and shared publishers | `websocket_proxy/connection_manager.py` |
| Broker abstraction | `websocket_proxy/base_adapter.py`, `websocket_proxy/broker_factory.py` |
| Flask/process lifecycle | `websocket_proxy/app_integration.py`, `app.py` |
| Frontend sharing/fallback | `frontend/src/lib/MarketDataManager.ts` and market-data hooks |

See `docs/design/06-websockets/README.md`, `docs/bdd/websocket_streaming.feature`, and `docs/bdd/session_lifecycle.feature`.
