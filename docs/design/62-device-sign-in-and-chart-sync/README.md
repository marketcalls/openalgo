# 62 - Device Sign-in and Chart Sync

## Overview

OpenAlgo 2.0.3.7 adds two connected features for the OpenAlgo mobile and TV apps:

- **Device sign-in.** An app signs in with a short code (an OAuth 2.0 device authorization grant, RFC 8628) instead of the API key. The trader approves it on the web at `/device` and ticks what it may do. The app then calls `/api/v1` and the WebSocket proxy with a 15-minute Bearer access token, renewed with a rotating refresh token. The device never sees the API key.
- **Chart sync.** The web's `/trading` saves its chart setup to the server, and a device given the Charts permission reads it each time its app opens. It is one way: the web writes, devices only read.

The API key keeps working exactly as before for every other client. Device sign-in is an extra way in, not a replacement, and it is independent of Remote MCP (`MCP_HTTP_ENABLED`).

Trader guides: [Device Sign-in](../../userguide/device-sign-in.md), [Turn On Device Sign-in](../../userguide/device-sign-in.md), [Approve a Device](../../userguide/device-sign-in.md), [Connected Devices](../../userguide/device-sign-in.md), [Addresses: LAN and Domain](../../userguide/device-sign-in.md), [Proxies, Docker and Tunnels](../../userguide/device-sign-in.md) and [Chart Sync](https://docs.openalgo.in/new-features/chart-sync). Client contract: [Device Sign-in API](../../api/README.md#signed-in-devices-bearer-token).

## Components And Process Boundaries

| Process | Part | Role |
|---|---|---|
| Flask app | `blueprints/device_oauth.py` | Discovery `GET /.well-known/openalgo-device` and the machine endpoints under `/oauth/device/`: `code`, `token`, `revoke` |
| Flask app | `blueprints/devices.py` | Session JSON API under `/devices/api/` behind the approval page and Connected devices |
| Flask app | `blueprints/admin.py` | `GET` and `PUT /admin/api/device-sign-in`, the Admin, Device sign-in page |
| Flask app | `utils/device_auth/api_gate.py` | One `before_request` hook on `api_v1_bp`: Bearer precedence, scope check, API-key substitution |
| Flask app | `utils/device_auth/guard.py` | `authenticate_device_request(scope)`, `session_or_device(scope)` and `current_username()` for views outside `/api/v1` |
| Flask app | `services/device_auth_service.py` | Sign-in requests, approval, grants, refresh rotation, sign-out, retention |
| Flask app | `blueprints/chart_sync.py`, `services/chart_sync_service.py`, `services/chart_sync_modules.py`, `utils/chart_sync/` | Chart sync store, device reads, module manifest, scrubbing and the credential check |
| WebSocket proxy (own process) | `websocket_proxy/device_auth.py` | Device tokens on the socket, the per-action permission table, the sweep's reads |
| Both | `database/device_auth_db.py`, `oauth_signing_keys`, the keys directory | Device tables, the shared RS256 key pair |
| Browser | `frontend/src/pages/DeviceApprove.tsx`, `ConnectedDevices.tsx`, `admin/DeviceSignIn.tsx`, `hooks/useChartSync.ts` | Approval page, Connected devices, Admin page, the web's chart-setup save |

`app.py` calls `init_device_auth()` (`utils/device_auth/startup.py`) right after it registers and CSRF-exempts `/api/v1`, before the Remote MCP block. Every route is always registered whatever the switch says, so turning the feature on or off needs no restart; each part checks the switch on every request. The machine endpoints are CSRF-exempt because a device holds no cookie; the `/devices/api/*` POSTs are CSRF-checked.

## Configuration

All settings live in the one-row `device_auth_settings` table, edited on **Admin, Device sign-in** (`/admin/device-sign-in`). Nothing is read from `.env`. The `.env` keys of pre-release builds (`DEVICE_AUTH_ENABLED`, `DEVICE_AUTH_WRITE_ENABLED`, `DEVICE_AUTH_TRUSTED_PROXIES`, `DEVICE_AUTH_CLIENT_IP_HEADER`) are ignored and nothing is imported from them.

| Setting (page label) | Default | Effect |
|---|---|---|
| `enabled` (Device sign-in) | Off, on a fresh install and after an upgrade | Off: discovery says `turned_off`, `code` and `token` answer 404, the approval page refuses, and the API and the proxy refuse device tokens. Grants are kept |
| `write_enabled` (Allow devices to trade) | On | Off: Trading (`write:orders`) is not grantable, and the gate and proxy ignore it in any token |
| `trusted_proxies` (Advanced) | `local` | Who may name a client's address: `local` (loopback or Unix socket), `docker_gateway`, IP addresses or CIDR ranges, or `none` |
| `client_ip_header` (Advanced) | `X-Real-IP` | The one header a trusted proxy sets; `X-Forwarded-For`, `CF-Connecting-IP` or `True-Client-IP` for other front ends |

- `utils/device_auth/settings.py` `current()` keeps the row for 30 s (`LockedTTLCache`); a save invalidates this process's copy after its commit. A database that cannot be read answers the defaults (off), uncached: the feature fails closed.
- `GET` and `PUT /admin/api/device-sign-in` need the admin's web session (`check_session_validity`); the `PUT` is CSRF-checked and limited to 30 per minute. Every change is audited as `settings.changed` with a WARNING line for Diagnostics.
- Turning it on first runs `prepare()` in the web process (the signing key, retention, the Docker gateway check, this machine's own addresses). A failed preparation, or an `API_KEY_PEPPER` shorter than 32 characters, refuses the save and leaves it off; discovery then says `server_not_ready`.
- Turning it off publishes `device_sign_in_off` on the `DEVICE_REVOKE` topic, so the proxy closes every device socket at once. Nobody is signed out.
- Lifetimes are fixed in code: access token 900 s, refresh token 30 days rolling, 90 days absolute for a grant with Trading, device code 600 s, polling interval 5 s (each `slow_down` adds 5 s, up to 60 s), password freshness 10 minutes.

## Clients And Scopes

Two first-party public clients are defined in code (`utils/device_auth/clients.py`), not in `oauth_clients`, and there is no dynamic registration for devices:

| `client_id` | Shown as | Default scopes |
|---|---|---|
| `openalgo-mobile` | OpenAlgo Mobile | `read:market read:account write:orders read:charts` |
| `openalgo-tv` | OpenAlgo TV | `read:market read:account read:charts` |

A public client cannot prove who it is, so the approval page says "This request says it is OpenAlgo Mobile". The device's own `device_name` is trimmed to 40 characters of ASCII letters, digits, space and `-_.()'` and always shown in quotes.

One catalogue, `utils/device_auth/scopes.py`, drives the token endpoint, the gate, the proxy and both pages:

| Scope | Label | Grantable | Ticked on the approval page |
|---|---|---|---|
| `read:market` | Market data | Yes | Yes |
| `read:account` | Account | Yes | Yes |
| `write:orders` | Trading | Yes, unless Allow devices to trade is off | Never; the trader ticks it |
| `read:charts` | Charts | Yes | Yes |
| `write:charts` | Change charts | Reserved | Not shown |

A refresh can narrow a grant's scopes, never widen them. A reserved scope is refused with `invalid_scope` and listed in discovery's `scopes_reserved`.

## Sign-in Flow

1. The app reads discovery and posts `client_id`, `scope` and `device_name` to `POST /oauth/device/code`. It gets a 256-bit `device_code`, an 8-character `user_code` (alphabet `BCDFGHJKLMNPQRSTVWXZ`, shown as `XXXX-XXXX`), `verification_uri(_complete)`, `expires_in` 600 and `interval` 5.
2. The trader opens `/device?user_code=...`. Signed out, the page keeps the code in `sessionStorage` (`frontend/src/lib/deviceReturn.ts`) and returns to `/device` after the login; `/device` is the only return target.
3. The page looks the request up with a POST (`/devices/api/request/lookup`), so the code never sits in a query string the server logs, and shows the client, the device's name, when and from which address and network it asked.
4. **Password freshness.** Approve needs `session["password_verified_at"]` within 10 minutes (`utils/device_auth/freshness.py`). The login form stamps it; otherwise `/devices/api/confirm-password` asks exactly what the login asks. Five failures in 15 minutes lock approvals for 15 minutes.
5. **Different network: type the code.** When the device and the browser are on different networks, the code is not shown and the approve call must carry the typed code; three wrong codes deny the request.
6. An account without an API key cannot approve: the gate substitutes that key on every device call.
7. The app polls `POST /oauth/device/token` every `interval` seconds. The approved request is claimed once by a compare-and-set in the same transaction that creates the grant and its first refresh token.

There is no list of pending requests anywhere: a request is reachable only by its code.

## Tokens

The access token is an RS256 JWT signed with the active row of `oauth_signing_keys`, the key pair Remote MCP uses (created at startup when device sign-in is on, even with MCP off).

| Part | Value |
|---|---|
| header `typ` | `at+jwt` |
| `iss` | `urn:openalgo:device-auth` |
| `aud` | `urn:openalgo:api` (REST and WebSocket) |
| `sub` | The OpenAlgo username |
| `client_id`, `did`, `scope`, `jti` | Client, the grant's public id, granted scopes, 16 random bytes |
| `exp` | `iat + 900`, never past the grant's absolute expiry |

- Issuer and audience do not depend on the host, so a token minted through `http://192.168.1.20:5000` also works on `wss://<your-domain>/ws`.
- Device and MCP tokens are not interchangeable: the device verifier requires these `typ`, `iss` and `aud` values, and `/mcp` requires `aud = MCP_PUBLIC_URL/mcp`.
- **Key trust.** A key row is trusted only when its `private_path` resolves inside the keys directory (`MCP_OAUTH_KEYS_DIR`, default `keys/`) and the PEM's public half equals the row's `public_jwk`. A database-only writer cannot plant a key. The proxy therefore reads the PEM files and must run from the project root or with an absolute `MCP_OAUTH_KEYS_DIR`.
- **Refresh tokens** are `oadr_` plus 43 url-safe characters. Each refresh rotates the token. A token rotated less than 60 seconds ago, presented by the same client while its successor is unused, is accepted once (a lost response on a mobile network). Any other reuse signs the whole device out (`reuse_detected`).

**Keyed digests.** Device codes, user codes and refresh tokens are stored only as `HMAC-SHA256(k, value)`, with `k = HKDF-SHA256(API_KEY_PEPPER, info="openalgo device-auth v1")` (`utils/device_auth/codes.py`). A plain hash would not stop someone with write access to `openalgo.db` but not `.env` from planting a token. Rotating the pepper (`upgrade/rotate_pepper.py`) therefore signs every device out.

## REST: Bearer Next To The API Key

`utils/device_auth/api_gate.py` is one `before_request` hook on `api_v1_bp`; no `restx_api` resource changed.

| Request | Path taken |
|---|---|
| No `Authorization: Bearer`, or `OPTIONS` | Today's path |
| Any API key: JSON `apikey`, query `apikey` or `X-API-KEY` | Today's path; a Bearer header next to it is ignored, never verified |
| Bearer header and no API key | Device path |

The device path checks, in order: the switch, the header, the token (a bad signature or unparseable token counts toward the IP ban; an expired genuine one does not), the scope map, and a live grant (30 s cache, invalidated after every sign-out commit). It then decrypts the account's API key (`get_api_key_for_tradingview`) and puts it into the request on the server: into the parsed JSON (`request._cached_json`) for a POST, into a copy of `request.args` for a GET. Nothing is written to the WSGI environ, so the traffic log never sees the key, and `async_log_order` drops `apikey` from every logged body. Every service, order mode (including semi-auto through the Action Center), analyzer mode and the sandbox then behave exactly as for the API key. A token is read from the header only, never from a query string or body.

Refusals keep the API's JSON shape and add `error`, with `WWW-Authenticate: Bearer realm="openalgo", error="..."`: 401 `invalid_request` or `invalid_token`, 403 `insufficient_scope` (with `scope="..."` when a permission is missing), and 400 `invalid_request` for a body that is not a JSON object.

**Scope map** (`utils/device_auth/api_scope_map.py`), deny by default: 17 `write:orders`, 17 `read:account`, 25 `read:market`, 1 any scope (`POST /api/v1/ping`) and 17 not for devices (`/analyzer/toggle`, the Telegram bot endpoints, the four notify endpoints, `GET` and `POST /chart`), 77 in all. A test walks the app's URL map and fails when a registered pair is in neither list. The full table is on [Bearer Tokens on /api/v1](../../api/README.md#signed-in-devices-bearer-token).

Views outside `/api/v1` opt in through `utils/device_auth/guard.py`: `session_or_device("read:charts")` decides a request with a Bearer header by the token alone and otherwise runs `check_session_validity` as before.

## WebSocket Proxy

A device sends `{"action": "authenticate", "access_token": "<access_token>"}`; a message carrying `api_key` or `apikey` takes the API-key path whatever else it carries.

- The proxy verifies the token and the grant, then records `user_mapping`, `auth_kind = "device"` and `device_sockets` together, before any broker step, so a socket whose broker is logged out is still a device socket for every check. Both kinds of socket record `auth_kind`; one without it is refused every action.
- Every action is checked at the dispatch point on `action`, else `type`: `subscribe`, `unsubscribe` and `unsubscribe_all` need `read:market`; `subscribe_orders` and `unsubscribe_orders` need `read:account`; anything else not in the table is refused with `NOT_PERMITTED`.
- Sending `authenticate` again with a new token of the same device renews the socket without touching the adapter or subscriptions. A socket cannot switch between API key and token.
- Every `authenticate` with a device token reads the switch from the database, not the 30 s copy.

| Close code | Reason |
|---|---|
| 4401 | `sign-in expired` (more than 30 s past `exp`), `sign-in failed` (three refused tokens), or `auth timeout` (any client) |
| 4403 | `device signed out`, or `device sign-in turned off` |
| 1012 | Broker credentials changed, as for every socket (including the daily logout) |

**Revocation reaches the socket.** A sign-out in Flask publishes `device_revoked` with the grant id on the `DEVICE_REVOKE` topic through `SharedZmqPublisher` (`utils/device_auth/revocation_bus.py`; it connects, the proxy's SUB stays the single binder). The proxy handles that topic before market-data parsing. PUB/SUB can drop a message, so a sweep every 15 s also reads the revocation state of every connected grant, and the switch while any device socket is open. The proxy writes no audit file; it logs INFO lines with the grant id and address and records last use at most once a minute on its own writer thread.

## Client Address And Network

Every use of a client's address (the approval page's network rule, the per-address limits, `last_used_ip`, the audit log) goes through `utils/device_auth/client_ip.py`, never `utils/ip_helper.get_real_ip()`, which with `TRUST_PROXY_HEADERS=TRUE` prefers headers the official nginx passes through from the client.

1. The peer is `REMOTE_ADDR`; an empty peer is a Unix socket.
2. From a trusted proxy, the address is the configured header; for `X-Forwarded-For`, its right-most entry that is not itself a trusted proxy.
3. From a trusted proxy that did not name the client in a way the feature can rely on, the address is `unknown`, with one WARNING naming the setting.
4. Otherwise the peer, and every forwarded header is ignored. `X-Forwarded-Host` is never read.

Network classes: `local network` (loopback, RFC 1918, 100.64.0.0/10, link-local, IPv6 unique-local and link-local) or `internet`. Two addresses are on the same network when equal, when both are local, or when both are public in one IPv4 /24 or IPv6 /64. Anything involving `unknown` is a different network. Inside Docker every connection arrives from the gateway; until Trusted proxies is `local,docker_gateway`, that address is `unknown` and is never counted toward the IP ban.

From an `internet` address, `code` and `token` refuse plain HTTP ("Use this server's https address to sign in."); from 2.0.3.8 so they do from an `unknown` one ("This server cannot tell which network this device connects from, so it needs its https address. An admin can set Trusted proxies in Admin, Device sign-in."), and `revoke` stays open to plain HTTP because refusing would keep an exposed token working. Every URL a device receives is built by `utils/device_auth/public_base.py` from the request's `Host` (validated), never from `HOST_SERVER` or `MCP_PUBLIC_URL`. Discovery's WebSocket URL is `WEBSOCKET_URL` when its host matches, otherwise `ws://<host>:<WEBSOCKET_PORT>`, with `reachable_from_network: false` when `WEBSOCKET_HOST` is loopback.

## What Signs A Device Out

| Event | Devices |
|---|---|
| Sign out on Connected devices, or the app's own sign-out (`/oauth/device/revoke`) | That device |
| Sign out all devices | Every device; pending and approved requests are denied too |
| Sign out all with "Also replace the signing key" | Every device, plus a new key pair with no overlap, so every outstanding access token stops at once, Remote MCP's included |
| Password change or reset on the web (`change_password`, `change_password_api`, `reset_password`) or `upgrade/reset_admin_password.py` | Every device (`password_changed`); the script writes to the database, so a running server's sweep closes sockets within 15 s and the gate's cache refuses REST within 30 s |
| Rotating `API_KEY_PEPPER` | Every device, because no digest matches |
| Refresh-token reuse; 30 days unused; 90 days after approval with Trading | That device |
| Logout, broker logout, the daily 03:00 logout, API key regeneration, the Remote MCP kill switch | None |
| Admin turns device sign-in off | None: tokens are refused and live feeds closed until it is back on |

**Independent of the 03:00 logout.** No device code path reads the session cookie or calls `check_session_validity`. After 03:00 a device call runs the API-key code path and gets the same answer an API-key client gets while the broker is logged out; its socket is closed with 1012 and gets `BROKER_ERROR` on reconnect until the broker logs in again. Refresh keeps working, so no new approval is needed.

## Rate Limits

| Endpoint | Key | Limit |
|---|---|---|
| `GET /.well-known/openalgo-device` | Client address | 30 per minute |
| `POST /oauth/device/code` | Client address; install | 10 per minute and 30 per hour; 120 per hour per install; at most 20 pending per install and 3 per address |
| `POST /oauth/device/token`, device-code grant | Device-code digest; client address | 20 per minute; 120 per minute per address |
| `POST /oauth/device/token`, refresh grant | Refresh-token digest | 10 per minute, no address limit, so anonymous traffic cannot block a valid refresh |
| `POST /oauth/device/revoke` | Client address | 20 per minute |
| `/devices/api/request/lookup` | Session user | 10 per minute, 50 per hour |
| `/devices/api/confirm-password` | Session user | 5 per minute |
| `/devices/api/request/approve`, `deny` | Session user | 10 per minute |
| `/devices/api/list`, sign-out routes | Session user | 30 per minute |
| `/api/v1/*` with a token | The endpoint's existing limit | Junk tokens also feed the IP ban |

## Audit Log

`log/device_auth.jsonl`, written only by the Flask process through `utils/jsonl_audit.py`, keeps 5,000 lines once the file passes 2 MB. Events include `request.created`, `request.viewed`, `reauth.ok`/`reauth.failed`, `request.approved`, `request.code_mismatch`, `request.denied`, `token.issued`, `token.refreshed`, `refresh.reuse_detected`, `device.signed_out`, `signing_key.replaced`, `settings.changed`, `api.write` (with a hash prefix of the body, never the body) and `api.refused`. Tokens, codes, passwords, the API key and request bodies are never written. Approvals, reuse, sign-outs, key replacement and locked confirmations also log a WARNING line marked for Diagnostics (`extra={DIAGNOSTICS: True}`, `utils/logging.py`), which `log/errors.jsonl` takes beside ERROR lines, so they appear on Diagnostics from 2.0.3.8 (in 2.0.3.7 the file took errors only and they did not).

## Data Model And Migration

Device sign-in adds four tables to `db/openalgo.db` (`database/device_auth_db.py`, `NullPool` engine, its session in `utils/db_sessions`):

| Table | Holds |
|---|---|
| `device_auth_settings` | The one settings row; no row means the defaults (off) |
| `device_authorizations` | Pending sign-ins: code digests, client, scopes, status, request address, network, host and user agent |
| `device_grants` | One row per signed-in device: public id, user, scopes, approval and last-use details, absolute expiry, revocation |
| `device_refresh_tokens` | Refresh-token digests, parent, expiry, grace and revocation |

Chart sync adds two (`database/chart_sync_db.py`): `chart_sync_state` (one row per user: workspace, preferences, custom indicator ids, revision, store id, scrub version) and `chart_sync_drawings` (one row per drawings document, keyed by user, context, pane and instrument).

- `upgrade/migrate_device_auth.py` creates the four tables and their indexes, plus `oauth_signing_keys` where Remote MCP was never enabled. It is in `REQUIRED_MIGRATIONS`: without its tables every device sign-in fails. The settings table is created empty, so device sign-in is off after an upgrade.
- `upgrade/migrate_chart_sync.py` is optional: the app creates its tables at startup, and its failure never stops an upgrade.
- The app also creates every table at startup. The private signing key is generated by the app, not the migration, because the migration may run as another user.
- Retention, at startup and on each new sign-in request: requests older than a day are deleted, rotated refresh tokens after 31 days, and grants (with their tokens) revoked or lapsed more than 30 days ago.

## Chart Sync

### Web write path

`frontend/src/hooks/useChartSync.ts` reads what `/trading` already keeps in `localStorage` and IndexedDB; the chart's own store is unchanged.

- A save is sent 2 s after the last change, one at a time, as `PUT /chart-sync/api/state` with the session and CSRF token. Each request is at most 768 KiB and 1,000 drawings entries; the server refuses a body over 1 MiB with a JSON 413 before parsing. Big saves go in parts chained on the revision.
- Studies, chart settings, layout and drawings count as changes; a pan, zoom, history load, alert or click does not.
- **First run.** The first time `/trading` opens after the upgrade, every grid entry and the context on screen go up as `first_run`, so nothing a browser already holds is lost.
- A trader whose server reports no device reading charts (`devices_reading` false in `/chart-sync/api/summary`) sees nothing new: no toast, no wait. With a device reading charts, a few toasts say when something could not be shared (too many studies or drawings, a setting holding a saved credential, repeated save failures).
- Never synced: the web view (range, bar spacing), alerts, one-click and other trading preferences, the list of named workspaces.

### Secrets never reach the store

Applied by the server to every part, at any depth (`utils/chart_sync/document.py`, `SCRUB_VERSION = 2`):

1. A member is removed when its normalized name contains `token`, `secret`, `password`, `passwd`, `passphrase`, `apikey`, `privatekey`, `credential` or `webhook`, equals `pin`, `mpin`, `totp`, `otp`, `jwt` or `bearer`, or is on the chart library's own list.
2. Every credential the server holds for the account (`utils/chart_sync/credentials.py`: the API key, broker keys and tokens, the Telegram bot token, alert-channel webhook addresses, `APP_KEY` and `API_KEY_PEPPER`) is searched for in every value and name; a hit is emptied or removed.
3. Every assembled reply is searched again before it leaves. Rows scrubbed under an older rule are scrubbed again before a device reads them.
4. **Fail closed.** When a credential cannot be read or decrypted, saves and device reads answer 503 `check_unavailable` and nothing is stored or served.

### Device read routes

| Method | Path | Who |
|---|---|---|
| GET | `/chart-sync/api/state?v=1&budget=<bytes>` | Web session, or a device with `read:charts`; ETag, `If-None-Match` 304, gzip from 1 KiB; budget default 1,200,000, at most 8,388,608 |
| GET | `/chart-sync/api/modules/<sha256>` | Web session, or a device with `read:charts`; one OpenScript source by content hash, cached as immutable |
| GET | `/chart-sync/api/instrument` | Device with `read:charts` only (no browser path) |
| PUT | `/chart-sync/api/state` | Web session with CSRF, never a device |
| GET | `/chart-sync/api/summary` | Web session, never a device |
| GET | `/watchlist/api/device/lists` | From 2.0.3.9: device with `read:charts` only (`watchlist_device_bp`, `@device_only("read:charts")`); the account's web watchlists, read only, with an ETag and `If-None-Match` 304; 60 requests a minute per device. The web's `/watchlist/api/*` routes stay session only |

Per-device limits (per account for the web): state 60, modules 300, instrument 120 requests a minute. Discovery's `chart_sync` block carries these URLs (and, from 2.0.3.9, its `watchlists` block the watchlist route), so an app never builds them. The web's own `/openscript/*` and `/custom-indicators/*` routes stay session only.

### Module manifest

`services/chart_sync_modules.py` lists `strategies/indicators/*.js` and `strategies/openscript/*.oscript` by SHA-256: 64 files per kind, 256 KiB per file and 4 MiB in all. A symbolic link or a file holding one of the account's credentials is skipped with its reason. **In 2.0.3.7 no custom JavaScript indicator reaches a device**: a device's manifest lists each under `skipped` with `not_on_devices`, and asking for one by hash is a JSON 404 with the same reason. OpenScript sources, built-in studies, settings and drawings are served.

## Key Files

| File | Purpose |
|---|---|
| `blueprints/device_oauth.py` | Discovery and `/oauth/device/code`, `token`, `revoke` |
| `blueprints/devices.py` | Approval and Connected devices session API |
| `blueprints/admin.py` | `/admin/api/device-sign-in` |
| `blueprints/react_app.py` | `/device` and `/devices`, served with `frame-ancestors 'none'` and `X-Frame-Options: DENY` |
| `services/device_auth_service.py` | Requests, grants, rotation, sign-out, retention |
| `utils/device_auth/api_gate.py`, `api_scope_map.py` | `/api/v1` Bearer gate and scope map |
| `utils/device_auth/guard.py` | Token checks for views outside `/api/v1` |
| `utils/device_auth/scopes.py`, `clients.py` | Scope catalogue and first-party clients |
| `utils/device_auth/tokens.py`, `codes.py` | Access tokens, key trust, keyed digests, user codes |
| `utils/device_auth/client_ip.py`, `public_base.py` | Client address, network class, device-facing URLs |
| `utils/device_auth/settings.py`, `startup.py` | Admin settings and preparation |
| `utils/device_auth/freshness.py`, `audit.py`, `revocation_bus.py` | Password freshness, audit log, `DEVICE_REVOKE` |
| `websocket_proxy/device_auth.py` | Device sockets in the proxy |
| `database/device_auth_db.py`, `database/chart_sync_db.py` | Device and chart sync tables |
| `blueprints/chart_sync.py`, `services/chart_sync_service.py`, `services/chart_sync_modules.py`, `utils/chart_sync/` | Chart sync |
| `upgrade/migrate_device_auth.py`, `upgrade/migrate_chart_sync.py` | Migrations |
| `frontend/src/pages/DeviceApprove.tsx`, `ConnectedDevices.tsx`, `admin/DeviceSignIn.tsx` | Pages |
| `frontend/src/hooks/useChartSync.ts`, `frontend/src/lib/trading/chartSync.ts` | Web chart-setup save |
