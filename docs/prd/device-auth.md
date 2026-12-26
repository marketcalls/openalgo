# Device Sign-in PRD

## Purpose

A phone or TV app signs in to the trader's own OpenAlgo with a short code
instead of a copied API key. The device shows a code and a QR; the trader
approves it on the OpenAlgo web while signed in, ticks what the device may do,
and the device receives short-lived tokens it refreshes on its own. The REST
API (`/api/v1/*`) and the WebSocket proxy accept those tokens next to the API
key, which keeps working exactly as it does today.

The mechanism is the OAuth 2.0 Device Authorization Grant (RFC 8628), built on
the signing keys of the Remote MCP OAuth server ([remote-mcp.md](remote-mcp.md)).
It is one mechanism for the OpenAlgo mobile app now and a separate Android TV
charting app later; the server side stays generic.

The implementation plan is [device-auth-plan.md](device-auth-plan.md). The
independent security review of the first draft and how each finding was
resolved are at the end ([Review resolution](#review-resolution)).

## Owner decisions this design follows

The binding decisions (28 November 2026), in short:

- The device-code flow on both phone and TV; on a phone, one tap opens the
  approval page with the code filled in (`verification_uri_complete`).
- It covers `/api/v1/*` and the WebSocket proxy, on LAN installs and on
  self-hosted domains; every link a device shows is built from the address the
  device used.
- Reuse the Remote MCP OAuth building blocks: RS256 access tokens (15 minutes),
  opaque rotating refresh tokens (30 days, rolling), revocation, the scopes
  `read:market`, `read:account`, `write:orders`. Tokens for the API and the
  WebSocket have their own audience, not interchangeable with MCP tokens.
- The approval page shows the device and the permissions as checkboxes the
  approver can untick. **Approving Trading for any device, phone or TV, needs
  no authenticator code**: it needs the signed-in OpenAlgo web session and an
  explicit tick. Remote MCP's own write-scope TOTP rule is unchanged.
- **No new-device alerts** (Telegram or any other channel). The Connected
  devices list on the web is where devices are seen and removed; removal stops
  REST at once and closes the device's live WebSocket.
- ~~On by default with an `.env` switch~~, superseded on 29 November 2026: **no
  new configuration in `.env`**. The switches live in the web GUI's admin
  section, **Admin, Device sign-in** (`/admin/device-sign-in`), stored in the
  database; device sign-in is **off** on a fresh install and after an upgrade
  until the admin turns it on there, Trading from devices is allowed by default
  (each device still needs Trading ticked at approval), and a change takes
  effect without a restart. Independent of `MCP_HTTP_ENABLED`.
- The API key keeps working exactly as today for every other client; a device
  has no API-key fallback (it signs in with a code only).
- Chart sync is a later feature that syncs on app open, with no live push.

## Goals

- A device never holds the long-lived API key. It holds a 15-minute access
  token and a 30-day rotating refresh token, both revocable from the web.
- Signing in from a TV remote takes one short code; on a phone it takes one tap
  and a confirmation in the browser.
- The trader decides per device: market data, account, trading.
- The same tokens work on `/api/v1/*` and on the WebSocket proxy, on a LAN
  install (`http://<lan-ip>:5000`, `ws://<lan-ip>:8765`) and on a domain install
  (`https://demo.openalgo.in`, `wss://demo.openalgo.in/ws`).
- A device stays signed in across the daily 03:00 IST logout; after it, the
  device behaves exactly as an API-key client does until the broker is logged
  in again.
- A Connected devices page lists every signed-in device with when, where and
  from where it was approved and last used, and signs any of them out at once.
- Nothing changes for TradingView, Amibroker, ChartInk, GoCharting, Excel,
  Python, Flow or MCP: every request that works today is handled by the same
  code path it is today.

## Non-goals

- Third-party clients. Only the first-party `openalgo-mobile` and
  `openalgo-tv` clients exist; there is no client registration.
- Multi-user accounts. OpenAlgo is single-user per deployment.
- Proof-of-possession tokens (DPoP, mTLS). Tokens are bearer tokens, like the
  API key. A later version can bind them to a device key without changing the
  approval flow.
- Replacing the API key for external platforms.
- Changing Remote MCP. Its routes, gate, tokens, TOTP rule and admin page stay
  as they are. It shares the signing keys, and an emergency key replacement
  (see [Revocation](#revocation)) also ends MCP access tokens early.
- Alerts about device sign-ins (owner decision).
- Chart-state sync and device access to custom indicators and OpenScript. That
  is the follow-up feature, designed in [chart-sync.md](chart-sync.md); this
  design reserved what it needs and chart sync turned on `read:charts`
  ([Follow-up: chart sync](#follow-up-chart-sync)).
- Fixing the existing header trust of `utils/ip_helper.get_real_ip()` or the
  TOTP secret shown by `GET /auth/profile-data`. Both are pre-existing; this
  feature no longer depends on either (see I-1 and I-2 in the review
  resolution) and they are reported separately.

## How it works

```
Device                          OpenAlgo (Flask)                    Trader's browser
  |  POST /oauth/device/code ---->|                                        |
  |<-- device_code, user_code,    |                                        |
  |    verification_uri(_complete)|                                        |
  |  shows code + QR              |                                        |
  |                               |<--- GET /device?user_code=BDKF-QRTW ---|  (signed in;
  |                               |---- device, origin, same/different --->|   else /login
  |                               |     network, scopes                    |   and back)
  |                               |<--- confirm password if not fresh -----|
  |                               |<--- POST approve (scopes, typed code --|
  |                               |     when the network differs)          |
  |  POST /oauth/device/token --->|  (every `interval` seconds)            |
  |<-- access_token (15 min JWT), |                                        |
  |    refresh_token (30 days)    |                                        |
  |  /api/v1/* with               |                                        |
  |  Authorization: Bearer ...  ->|  gate: verify, scope, grant live,      |
  |                               |  substitute the account's API key      |
  |  ws: {"action":"authenticate",|                                        |
  |       "access_token": ...}  ->|  WebSocket proxy (own process) verifies|
  |                               |  with the trusted public keys          |
```

## Configuration

Four settings, set by the admin on **Admin, Device sign-in**
(`/admin/device-sign-in`, `frontend/src/pages/admin/DeviceSignIn.tsx`) and
stored in the `device_auth_settings` table (one row; no row means the
defaults). Nothing is read from `.env`: the four `.env` keys of the first
builds (`DEVICE_AUTH_ENABLED`, `DEVICE_AUTH_WRITE_ENABLED`,
`DEVICE_AUTH_TRUSTED_PROXIES`, `DEVICE_AUTH_CLIENT_IP_HEADER`) are gone from
`.sample.env`, the installers and the code, and an old `.env` that still has
them is ignored (nothing is imported from it).

| Setting (page label) | Default | Meaning |
|---|---|---|
| `enabled` (Device sign-in) | Off | Master switch, independent of `MCP_HTTP_ENABLED`. Off: discovery says `turned_off`, the machine endpoints answer 404 (below), the approval page refuses, and the API and the proxy refuse device tokens with "Device sign-in is turned off on this server". Existing grants are kept: they work again when it is turned back on, if they have not lapsed |
| `write_enabled` (Allow devices to trade) | On | Off makes Trading not grantable: it is left out of discovery and the approval page, and the gate and the proxy ignore `write:orders` in any token, so an operator can allow read-only devices (the counterpart of `MCP_OAUTH_WRITE_SCOPE_ENABLED`). On still needs Trading ticked for each device at approval |
| `trusted_proxies` (Advanced, Trusted proxies) | `local` | Who may tell the feature the client's real address. `local` means a loopback peer or a Unix-socket peer, which is how the official Ubuntu installers' nginx reaches gunicorn. `docker_gateway` adds the container's default gateway, which is how the host's nginx reaches a container the Docker installers publish on `127.0.0.1` only. Further IP addresses or CIDR ranges may follow, separated by commas. `none` trusts nobody. A save that names anything else is refused |
| `client_ip_header` (Advanced, Client IP header) | `X-Real-IP` | The one header a trusted proxy sets with the client's address. The official nginx blocks set `X-Real-IP $remote_addr`, which overwrites anything a client sent. `X-Forwarded-For` means its right-most entry that is not itself a trusted proxy (each proxy appends the address it saw); it is the setting for a tunnel or proxy on the same machine that does not set `X-Real-IP`, such as OpenAlgo's own ngrok tunnel, cloudflared or Caddy. `CF-Connecting-IP` or `True-Client-IP` only for an operator who fronts the install with that CDN and lets only its addresses reach nginx |

- **Off by default** (owner decision, 29 November 2026), on a fresh install
  and after an upgrade alike: the migration creates the table empty.
- **Read when used, no restart.** Every reader goes through
  `utils/device_auth/settings.py` `current()`, which keeps the row for 30 s
  (`LockedTTLCache`); a save invalidates this process's copy after its commit.
  The routes are always registered, and each part checks the switch on every
  request. The WebSocket proxy is a separate process: it reads the row afresh
  whenever a device authenticates, its 15 s sweep reads it while any device
  socket is open, and a save that turns device sign-in off publishes
  `device_sign_in_off` on the `DEVICE_REVOKE` topic, so every device socket
  closes at once (4403 "device sign-in turned off"; the sweep is the fallback).
- **The admin routes**, `GET` and `PUT /admin/api/device-sign-in`
  (`blueprints/admin.py`), need the admin's web session
  (`check_session_validity`, as every admin route) and the `PUT` the CSRF
  token. Every change is written to the audit log (`settings.changed`, with a
  WARNING line for Diagnostics). Turning it on first prepares it in the web
  process (the signing key, retention, the container check:
  `utils/device_auth/startup.py` `prepare()`); a preparation that fails, or an
  `API_KEY_PEPPER` shorter than 32 characters, refuses the save and leaves it
  off. Saving it on again retries a preparation that failed at startup.
- A database that cannot be read answers the defaults (off), uncached, and is
  logged once a minute: the feature fails closed.
- Lifetimes are fixed, not configurable: access 900 s, refresh 30 days
  rolling, an absolute 90 days for a grant that includes Trading (M-5), device
  code 600 s, polling interval 5 s, approval freshness 10 minutes. The MCP TTL
  variables do not apply.
- The feature is not ready (one error line, discovery reports
  `server_not_ready`) when `API_KEY_PEPPER` is shorter than 32 characters, as
  Remote MCP does.

## Clients

Two first-party public clients, defined in code
(`utils/device_auth/clients.py`), not in the `oauth_clients` table:

| `client_id` | Shown as | Default scopes when the request names none | May request |
|---|---|---|---|
| `openalgo-mobile` | OpenAlgo Mobile | `read:market read:account write:orders read:charts` | every grantable scope |
| `openalgo-tv` | OpenAlgo TV | `read:market read:account read:charts` | every grantable scope |

- Public clients (`token_endpoint_auth_method: none`). A public client cannot
  prove its identity: anybody can send `client_id=openalgo-mobile`. The page
  therefore says "This request says it is OpenAlgo Mobile". The protection
  against a stranger's device is the approval rules below, not the client id.
- No Dynamic Client Registration for devices: a DCR client could call itself
  "OpenAlgo Mobile" and would add a table, an approval queue and a migration
  for nothing a fixed list does not already do.
- `device_name` is supplied by the device (for example `Pixel 8`). It is
  trimmed, limited to 40 characters, and allowed only ASCII letters, digits,
  space and `-_.()'`; anything else is replaced by the client's display name
  (M-11). It is always shown in quotes after "the device calls itself", never
  as a verified fact. The same applies to the User-Agent.

## Scopes

One catalogue (`utils/device_auth/scopes.py`) drives the token endpoint, the
API gate, the proxy, the approval page and the Connected devices page.
`read:market`, `read:account` and `write:orders` have the same names and
meaning as Remote MCP's. `read:charts` is device sign-in's own (chart sync,
[chart-sync.md](chart-sync.md)); Remote MCP has no such scope and its
discovery does not list it.

| Scope | Approval page label | Covers | Status |
|---|---|---|---|
| `read:market` | Market data | Quotes, depth, history, option chains and Greeks, symbol search, expiries, holidays and timings, research tools; WebSocket market data | Grantable |
| `read:account` | Account | Orders, trades, positions, holdings, funds, margin, analyzer status, strategy runs; WebSocket order updates | Grantable |
| `write:orders` | Trading | Place, modify and cancel orders, close positions, GTT orders, strategy start, stop and close | Grantable unless the admin turned off Allow devices to trade |
| `read:charts` | Charts | Reading the trader's chart layouts, indicators and their settings, drawings, OpenScript studies and, from 2.0.3.9, watchlists (custom JavaScript indicators stay on the web in 2.0.3.7) | Grantable, ticked by default (chart sync's device reads, `/chart-sync/api/*`, and the watchlists, `/watchlist/api/device/lists`) |
| `write:charts` | Change charts | Saving chart layouts, indicator settings and drawings | Reserved |

- Each entry carries `label`, `description`, `grantable` and
  `default_ticked`. `write:orders` has `default_ticked=False`: on the approval
  page Trading is always unticked until the trader ticks it, whatever the
  device asked for (owner: "an explicit tick"). Charts is ticked; the trader
  may untick it, and that device then reads no chart setup.
- The pages render checkboxes and labels from the server's catalogue, never
  from a list of their own, so chart sync turned Charts on by flipping
  `grantable` with no page change.
- A reserved scope is not advertised in `scopes_supported`, is refused with
  `invalid_scope` by `/oauth/device/code`, and is never placed in a token.
  Discovery lists it under `scopes_reserved` so an app can tell "not yet" from
  "unknown".
- Refreshing can narrow a grant's scopes, never widen them: a device approved
  before Charts was grantable, or with Charts unticked, signs in again to get it.

## Client address and network

Every place this feature uses a client's address (the origin shown to the
approver, the same-or-different-network rule, the per-client rate limits and
caps, `last_used_ip`, the audit log) uses one resolver,
`utils/device_auth/client_ip.py`, and never `utils/ip_helper.get_real_ip()` or
`request.remote_addr` directly (I-2, I-8).

1. The peer is `REMOTE_ADDR`. An empty peer is a Unix socket.
2. If the peer is a trusted proxy (the Trusted proxies setting), the client
   address is the value of the Client IP header setting, parsed as one IP
   address. For `X-Forwarded-For` it is the right-most entry that is not
   itself a trusted proxy: each proxy appends the address it saw, so a tunnel
   in front of nginx is read through to the tunnel's client. A request with
   no forwarding header at all is the peer's own (a browser on the server).
3. From a trusted peer the client is `unknown` (fail safe) when that proxy
   did not name it in a way the feature can rely on, and one WARNING per
   process and cause names the Client IP header setting on Admin, Device
   sign-in, Advanced:
   - the configured header is missing or names no address while another
     forwarding header (`X-Real-IP`, `X-Forwarded-For`, `Forwarded`,
     `CF-Connecting-IP`, `True-Client-IP`) is present: a proxy the install
     was not set up for;
   - for `X-Real-IP`, the right-most `X-Forwarded-For` entry is another
     address: the official nginx blocks set both from `$remote_addr`, so this
     is a client's own `X-Real-IP`, passed on by a proxy that does not set it;
   - for `X-Real-IP`, the address named is itself a trusted proxy (a loopback
     address) and `X-Forwarded-For` lists an earlier hop: a tunnel in front of
     nginx.
4. Otherwise the client address is the peer, and every forwarded header
   (`X-Real-IP`, `X-Forwarded-For`, `X-Forwarded-Proto`, `X-Forwarded-Host`,
   `CF-Connecting-IP`, `True-Client-IP`) is ignored.
5. `X-Forwarded-Host` is never read: the official nginx blocks set `Host
   $host` but not `X-Forwarded-Host`, so a client's value would pass through.
   `X-Forwarded-Proto` is read only from a trusted proxy.

**Docker.** Inside a container every connection arrives from the bridge
gateway (172.17.0.1 or the compose network's gateway), whoever the client is.
The Docker installers (`install-docker.sh`, `install-docker-multi-custom-ssl.sh`)
publish the container on the host's `127.0.0.1` behind the host's nginx, so for
them the gateway is the proxy, and the admin sets Trusted proxies to
`local,docker_gateway` (the installers write nothing to `.env` for it; the
admin page names the untrusted gateway and offers the value with one button).
Until then (and for a plain `docker compose up` that publishes on every
interface) the gateway is not trusted, and an address equal to the container's
gateway is classed `unknown`: every approval from it counts as a different
network (typed code, warning), it is never counted toward the IP ban (that
would ban every client at once), and the app logs one WARNING naming the
setting when device sign-in is prepared. This fails safe instead of calling
the whole internet "your local network".

**Tunnels and other proxies on the same machine.** OpenAlgo's own ngrok tunnel
(`NGROK_ALLOW`, `utils/ngrok_manager.py`) connects to the app's port from
loopback, as cloudflared, Caddy or Traefik on the same host do, so the peer is
a trusted `local` one. ngrok appends the client to `X-Forwarded-For` and sets
no `X-Real-IP` (its documentation), so a client's own `X-Real-IP` passes
through it; cloudflared names the client in `CF-Connecting-IP` and
`X-Forwarded-For`. Falling back to the peer made every client of the tunnel
`127.0.0.1`, "your local network": the code shown with no warning and no
typed code, the per-address caps shared by the whole internet so one client
could block every sign-in, and no junk token ever counted toward a ban,
loopback being exempt. Under rule 3 those requests are `unknown` instead, with
the untrusted Docker gateway's consequences (a different network, never
counted toward the ban, the per-address caps shared by every client of that
proxy), and the warning tells the operator to set Client IP header to
`X-Forwarded-For` on the admin page, after which each device has its own
address again, with no restart. The same setting serves a tunnel in front of nginx,
since the walk skips nginx's loopback hop.

Network class of an address: `local network` for loopback, RFC 1918, CGNAT
(100.64.0.0/10), link-local and IPv6 unique-local and link-local addresses;
`internet` otherwise. Two addresses are on the **same network** when they are
equal, when both are `local network`, or when both are public and share an
IPv4 /24 or an IPv6 /64. Everything else, and anything involving an
`unknown` address, is a **different network**.

Why not reuse `get_real_ip()`: with `TRUST_PROXY_HEADERS=TRUE` (which the
installers set) it prefers `CF-Connecting-IP` and `True-Client-IP`, which the
official nginx blocks pass through from the client untouched. A request from
the internet could then claim to come from the trader's own network, which is
the very signal the approval page relies on.

## Endpoints

All machine endpoints take `application/x-www-form-urlencoded` bodies (RFC
8628 and RFC 6749), answer JSON with `Cache-Control: no-store`, set no cookie,
are CSRF-exempt (no cookie is involved) and send no CORS headers (native apps
need none). They live in `blueprints/device_oauth.py`, under `/oauth/device/`,
so they never collide with Remote MCP's `/oauth/authorize`, `/oauth/token`,
`/oauth/revoke`, `/oauth/register` and `/oauth/jwks.json`, which exist only
when `MCP_HTTP_ENABLED` is on.

| Method | Path | While device sign-in is off | Purpose |
|---|---|---|---|
| GET | `/.well-known/openalgo-device` | Says `turned_off` | Discovery; says whether device sign-in is on |
| POST | `/oauth/device/code` | 404 | RFC 8628 device authorization request |
| POST | `/oauth/device/token` | 404 | Device-code grant and refresh grant |
| POST | `/oauth/device/revoke` | Works | RFC 7009; signs this device out |

All four are always registered, so the admin's switch takes effect without a
restart. While it is off (or not ready) `code` and `token` answer 404 with
`{"error": "turned_off", "error_description": "Device sign-in is turned off on
this server."}` (or `server_not_ready`), as an install without the feature
does: an app reads discovery to tell why, and a refresh refused this way is
never `invalid_grant`, so no phone signs itself out and every device refreshes
again once the admin turns it back on. A device's own sign-out works while
device sign-in is merely turned off, since it only takes access away.

Why separate endpoints rather than adding the device grant to `/oauth/token`:
that route exists only when Remote MCP is on, and device sign-in must work with
MCP off. Registering parts of the MCP blueprint without MCP would change MCP's
gate. Sharing the keys is the reuse that matters.

**TLS from the internet (M-7).** `/oauth/device/code` and `/oauth/device/token`
refuse a request that did not arrive over TLS (directly, or through a trusted
proxy that says `X-Forwarded-Proto: https`) when the client address is on the
`internet`, with `invalid_request` and "Use this server's https address to sign
in." Plain HTTP from a `local network` address stays allowed, as decided for
LAN installs. A client classed `unknown` (an untrusted Docker gateway, or a
trusted proxy that did not name the client) may be on the internet, so it is
refused too, with "This server cannot tell which network this device connects
from, so it needs its https address. An admin can set Trusted proxies in Admin,
Device sign-in." (Codex review of #2526, fail closed.) `/oauth/device/revoke`
is deliberately exempt: the request has already carried the refresh token when
it is read, so refusing it would leave that exposed token working, and a token
someone rotated first still finds the device, so the sign-out ends theirs too.

### Discovery: `GET /.well-known/openalgo-device`

Unauthenticated, cheap, always registered, and answering the switch as it is
at that request. `/.well-known/*` is in the 404 tracker's safe list, so an app
probing an older server that lacks the route is never counted toward an IP
ban; it gets a 404, and the app says that server has no device sign-in. Sent with `Cache-Control: no-store` and `Vary:
Host`, because every URL in it depends on the address used (M-8).

```json
{
  "device_sign_in": true,
  "device_auth_version": 1,
  "openalgo_version": "2.0",
  "device_authorization_endpoint": "https://demo.openalgo.in/oauth/device/code",
  "token_endpoint": "https://demo.openalgo.in/oauth/device/token",
  "revocation_endpoint": "https://demo.openalgo.in/oauth/device/revoke",
  "verification_uri": "https://demo.openalgo.in/device",
  "grant_types_supported": ["urn:ietf:params:oauth:grant-type:device_code", "refresh_token"],
  "token_endpoint_auth_methods_supported": ["none"],
  "clients_supported": ["openalgo-mobile", "openalgo-tv"],
  "scopes_supported": ["read:market", "read:account", "write:orders", "read:charts"],
  "scopes_reserved": ["write:charts"],
  "api_bearer": true,
  "websocket": {
    "url": "wss://demo.openalgo.in/ws",
    "auth_field": "access_token",
    "reachable_from_network": true
  },
  "chart_sync": {
    "version": 1,
    "state_endpoint": "https://demo.openalgo.in/chart-sync/api/state",
    "module_endpoint": "https://demo.openalgo.in/chart-sync/api/modules/",
    "instrument_endpoint": "https://demo.openalgo.in/chart-sync/api/instrument"
  },
  "watchlists": {
    "version": 1,
    "lists_endpoint": "https://demo.openalgo.in/watchlist/api/device/lists"
  }
}
```

- `openalgo_version` is major and minor only. The app decides by
  `device_sign_in` and `device_auth_version`, not by version strings. (The
  exact version is already public at `/auth/app-info`; that pre-existing route
  is not changed here.)
- When the switch is off the body is `{"device_sign_in": false,
  "device_auth_version": 1, "reason": "turned_off"}` (the app shows its
  "turned off" screen, which points to Admin, Device sign-in); when the pepper
  is too short or the web process could not prepare the feature,
  `"reason": "server_not_ready"`.
- `reachable_from_network` is `false` only when `WEBSOCKET_HOST` is loopback,
  which a connection attempt reveals anyway; it lets the app tell the trader
  what to change.
- `chart_sync` names where a device with Charts reads the chart setup, its
  modules and instrument facts ([chart-sync.md](chart-sync.md#device-read-api));
  the app never builds these paths itself.
- `watchlists` (OpenAlgo 2.0.3.9) names where a device with Charts reads the
  web's watchlists ([chart-sync.md](chart-sync.md#watchlists-for-devices)); a
  server without the block does not have the route.
- Every URL is built from the address the device used (see
  [Device-facing links](#device-facing-links-lan-and-domain-installs)).

### Device authorization: `POST /oauth/device/code`

| Parameter | Required | Notes |
|---|---|---|
| `client_id` | Yes | `openalgo-mobile` or `openalgo-tv`; anything else is `invalid_client` (400) |
| `scope` | No | Space-delimited grantable scopes; defaults to the client's defaults; a reserved or unknown scope is `invalid_scope` (400) |
| `device_name` | No | OpenAlgo extension; see [Clients](#clients) |

```json
{
  "device_code": "<43 url-safe characters>",
  "user_code": "BDKF-QRTW",
  "verification_uri": "http://192.168.1.20:5000/device",
  "verification_uri_complete": "http://192.168.1.20:5000/device?user_code=BDKF-QRTW",
  "expires_in": 600,
  "interval": 5
}
```

- `device_code`: `secrets.token_urlsafe(32)` (256 bits).
- `user_code`: 8 characters from the RFC 8628 section 6.1 alphabet
  `BCDFGHJKLMNPQRSTVWXZ` (20 consonants: no vowels so no words, no 0/O or 1/I
  confusion), shown as `XXXX-XXXX`, about 34.6 bits. Input is normalised
  (uppercase, every character outside the alphabet dropped, so `bdkf qrtw`
  and `BDKF-QRTW` match).
- Both are stored only as keyed digests (see
  [Keyed digests](#keyed-digests-and-key-trust)); a partial unique index keeps
  the user code's digest unique among pending requests, and a collision on
  insert draws again.
- At most 20 requests may be pending per install and 3 per client address
  (resolved as above); beyond that the answer is 429
  `temporarily_unavailable` with `Retry-After: 60` and "Too many sign-in
  requests are waiting. Try again in a few minutes."
- The request records the client address, its network class, the `Host` the
  device used, the device's User-Agent (first 200 characters) and the time.

### Token: `POST /oauth/device/token`

Device-code grant:

| Parameter | Value |
|---|---|
| `grant_type` | `urn:ietf:params:oauth:grant-type:device_code` |
| `device_code` | From the authorization response |
| `client_id` | Must equal the request's client |

Refresh grant:

| Parameter | Value |
|---|---|
| `grant_type` | `refresh_token` |
| `refresh_token` | The current refresh token |
| `client_id` | Must equal the grant's client |
| `scope` | Optional; a subset of the grant's scopes |

Success (both grants):

```json
{
  "access_token": "<JWT>",
  "token_type": "Bearer",
  "expires_in": 900,
  "refresh_token": "oadr_<43 url-safe characters>",
  "scope": "read:account read:market write:orders",
  "device_id": "<grant public id>"
}
```

Errors are RFC 6749 section 5.2 JSON with status 400 unless noted:

| `error` | When |
|---|---|
| `authorization_pending` | Not decided yet |
| `slow_down` | Polled sooner than `interval` after the previous poll; that request's interval grows by 5 s, to at most 60 s, and the new value is returned as `interval` |
| `access_denied` | The trader pressed Deny |
| `expired_token` | The ten minutes ran out before approval |
| `invalid_grant` | Unknown or already used device code, client mismatch, unknown, expired or revoked refresh token, a grant past its absolute lifetime, or a reused refresh token (which also signs the device out) |
| `invalid_client` | Unknown `client_id` |
| `invalid_scope` | A refresh asked for a scope outside the grant |
| `invalid_request` | A missing parameter, or plain HTTP from the internet or from a client the server cannot place (`unknown`) |
| `unsupported_grant_type` | Any other `grant_type` |

The device-code grant is claimed once: an `UPDATE ... SET status='consumed'
WHERE id=? AND status='approved'` that only one caller can win, inside the
same transaction that creates the grant and its first refresh token.

### Revoke: `POST /oauth/device/revoke`

`token` (a refresh token), optional `token_type_hint=refresh_token`,
`client_id`. Always 200 (RFC 7009 section 2.2). A recognised refresh token
signs its whole device out (the grant, every refresh token, its WebSocket),
the same as Sign out on the Connected devices page; this is what the app's own
Sign out calls.

## Device-facing links: LAN and domain installs

Every URL a device receives (discovery, `verification_uri`,
`verification_uri_complete`, the WebSocket URL) is built by
`utils/device_auth/public_base.py` from the address the device used.
`HOST_SERVER` (often `http://127.0.0.1:5000`) and `MCP_PUBLIC_URL` are never
used for them, because a phone cannot reach `127.0.0.1`.

1. **Host** is the request's `Host` header (never `X-Forwarded-Host`),
   accepted only if it is a hostname, an IPv4 address or a bracketed IPv6
   address with an optional port, at most 255 characters, with no user info,
   path or whitespace. Anything else is 400 `invalid_request`; nothing is
   echoed back.
2. **Scheme** is `https` when the request arrived over TLS, or came through a
   trusted proxy that sent `X-Forwarded-Proto: https`, or the host equals
   `HOST_SERVER`'s host and `HOST_SERVER` is `https`. Otherwise `http`.
3. The result is `scheme://host[:port]` with no path.

Echoing the `Host` into the device's own links is safe: they go back only to
the device that sent the request, never to a third party, and an attacker
running their own device flow can display any URL on their own screen anyway.

Showing it to the approver is different, so the page shows the host as the
device used it only when it is recognised: equal to `HOST_SERVER`'s host,
`WEBSOCKET_URL`'s host, or one of this machine's own addresses (read once at
startup through `psutil.net_if_addrs()`). Otherwise it says "an address this
server does not recognise".

WebSocket URL in discovery:

- If `WEBSOCKET_URL`'s host equals the request's host, it is returned as
  configured (a domain install: `wss://demo.openalgo.in/ws`).
- Otherwise it is `ws://<request host without port>:<WEBSOCKET_PORT>` (or
  `wss://` when the base is `https`), and `reachable_from_network` is `false`
  when `WEBSOCKET_HOST` is a loopback address, so the app can say "The
  server's live feed only listens on that computer. Set WEBSOCKET_HOST to
  0.0.0.0 in .env and restart OpenAlgo." A device on the LAN reaches the web
  port only when `FLASK_HOST_IP` is `0.0.0.0` or the LAN address.

Known trap, documented in the user guide: on a domain install whose
`HOST_SERVER` is `https`, the session cookie is `Secure` (and `__Secure-`
prefixed), so signing in to the web over `http://<lan-ip>:5000` keeps no
session. A device on such an install should use the domain address. The
approval page detects this case (an `http` request on an install with
`USE_HTTPS`) and says so instead of looping on the login page.

## Approval page (`/device`)

A React page, lazy-loaded, outside the sidebar `Layout` (it must render well on
a phone that just opened a link), registered in `App.tsx` and
`blueprints/react_app.py` so a signed-out visit is a known route and never a
404 counted against the phone's IP. The `/device` and `/devices` HTML
responses carry their own `Content-Security-Policy` with `frame-ancestors
'none'` (the global directives otherwise unchanged) and `X-Frame-Options:
DENY`, so framing protection does not depend on `CSP_FRAME_ANCESTORS` (M-1).

It needs an OpenAlgo sign-in, not a broker login: a device is linked to the
OpenAlgo account, not to today's broker session. The session JSON API behind it
uses `check_signed_in`.

### Without an authenticator code, what protects the approval

The owner removed the authenticator code from device approvals. A stolen web
session cookie could otherwise turn into a device grant with Trading that
outlives the session, the daily logout and API key regeneration. Five rules
take the place of the code:

1. **Fresh password.** Approve needs a password check within the last 10
   minutes: `session["password_verified_at"]`, stamped by the login form
   (after the login authenticator step when the trader has one) and by the
   page's own "Confirm your password" step. Ten minutes is the life of a
   device code: a trader who starts a sign-in on a device and approves it is
   in one sitting, and a sign-in that recent belongs to that sitting. A cookie
   copied from a browser or a log is almost never that young, and without the
   password it cannot be refreshed. Sessions from before the upgrade carry no
   stamp and must confirm. The confirmation asks exactly what the login form
   asks: the password, plus the authenticator code only if the trader turned
   on 2FA for login. It never asks more than a fresh login would.
2. **Trading is never ticked for the trader.** It starts unticked on every
   approval; the trader ticks it.
3. **Different network: type the code.** When the device's request came from
   a different network than this browser (see
   [Client address and network](#client-address-and-network)), the page does
   not show the code, ignores the code in the link for the decision, and asks
   "Type the code your device shows". Approve sends the typed code and the
   server refuses a mismatch. A link sent by a stranger is then a dead end: the
   trader does not have the code. A phone approving its own request, or a TV on
   the home connection approved from a phone on the same Wi-Fi, keeps the
   one-tap flow.
4. **A clear warning.** On a different network the page shows, in the error
   colour: "This request came from a different network than this browser
   (49.36.12.7, the internet). If you did not start it yourself on a device in
   front of you, press Deny."
5. **Seen and removable.** Each approval is audited and logged as a WARNING
   (shown on Diagnostics); Connected devices lists it with a "New" label for
   24 hours, the address it was approved from and the address it asked from;
   Sign out takes effect at once. A password change signs every device out.
   This replaces the alert the review asked for, which the owner declined.

### What the phone sees through `verification_uri_complete`

1. The app shows the code and "Approve in browser". It opens the link in the
   system browser or a Custom Tab, never an in-app WebView, which could read
   the OpenAlgo password and session.
2. Signed out: the page normalises and validates the code (8 characters of
   the alphabet, nothing else stored), keeps it in `sessionStorage`, and sends
   the browser to `/login`. After the password (and the login authenticator
   step, if set) the login page returns to `/device?user_code=...` instead of
   `/broker`. The return target is a fixed allowlist (`/device` only), so it is
   not an open redirect. The fresh login also satisfies rule 1.
3. Signed in, the page looks the request up (a POST, so the code is not in a
   query string the server logs) and shows:

   - "Sign in a device?"
   - "This request says it is OpenAlgo Mobile, and the device calls itself
     'Pixel 8'."
   - "Requested 20 seconds ago from 192.168.1.23, your local network, the same
     network as this browser", or the different-network warning of rule 4.
   - The address the device used, or "an address this server does not
     recognise".
   - Same network: the code in large type, "Check that your device shows
     BDKF-QRTW." Different network: the code field of rule 3 instead.
   - One checkbox per grantable scope the device asked for, with the
     catalogue's label and description, ticked except Trading. At least one
     must stay ticked.
   - When the password check is older than 10 minutes: "Confirm your password
     to approve" before Approve is enabled.
   - Approve and Deny, and the line "Only approve a sign-in you started
     yourself, just now. Never approve a code someone sent you."

4. After Approve: "Done. Go back to your device; it signs in within a few
   seconds." with a link to Connected devices.

### Further rules

- No list of pending requests anywhere. A request is reachable only by its
  code.
- A GET never approves; Approve and Deny are CSRF-checked POSTs.
- Five wrong password confirmations in 15 minutes lock device approvals for 15
  minutes for the account (an in-process budget; one worker process), audited
  as `reauth.failed` and logged as a WARNING (I-4's concern, applied to the
  password).
- Three wrong typed codes for one request deny it (`access_denied`).
- No API key on the account: Approve is disabled with "Create your API key on
  the API Key page first. Your devices use it on the server and never see it."
- Expired, already decided or unknown code: "This code has expired or was
  already used. Start the sign-in again on your device."

### Session JSON API

`blueprints/devices.py`. Every route is `check_signed_in`; POSTs are
CSRF-checked; rate limits are keyed on the session's user.

| Method | Path | Purpose |
|---|---|---|
| GET | `/devices/api/catalogue` | Scope catalogue, switch states, whether an API key exists, whether the password check is fresh |
| POST | `/devices/api/request/lookup` | `{user_code}`: look up a pending request; audited `request.viewed` |
| POST | `/devices/api/confirm-password` | `{password, totp_code?}`: stamp `password_verified_at` |
| POST | `/devices/api/request/approve` | `{user_code, scopes, typed_code?}` |
| POST | `/devices/api/request/deny` | `{user_code}` |
| GET | `/devices/api/list` | Connected devices |
| POST | `/devices/api/<device_id>/sign-out` | Sign one device out |
| POST | `/devices/api/sign-out-all` | Sign every device out; with `{"replace_signing_key": true}` also replace the signing key at once (M-9) |

## Keyed digests and key trust

**Digests (I-7).** Device codes, user codes and refresh tokens are stored only
as `HMAC-SHA256(k, value)` hex, where `k = HKDF-SHA256(ikm=API_KEY_PEPPER,
salt=none, info="openalgo device-auth v1")`. Lookup stays one indexed equality
query. A plain SHA-256 digest would keep the secrets confidential but not
protect the rows: anyone able to write to `db/openalgo.db` without the `.env`
could plant the digest of a refresh token they chose, or an approved request,
and mint genuine `write:orders` tokens. Every other credential in that
database is already bound to the pepper (Argon2 for API keys and passwords,
Fernet for TOTP secrets and broker tokens), and this keeps that property.

**Key trust (I-7).** The verifiers (the API gate and the WebSocket proxy) do
not trust a row of `oauth_signing_keys` because it is in the database. A row is
trusted only when its `private_path` resolves inside the keys directory
(`MCP_OAUTH_KEYS_DIR`, default `keys/`, kept 0700 with 0600 files) and the
public half of the PEM there equals the row's `public_jwk`. The derived public
keys are cached per `(kid, path, mtime)`. A database-only writer cannot plant a
key, because it cannot write the file. This needs no change to Remote MCP's
table or code (a MAC column would have needed both, and trusting existing rows
on first use would have trusted a planted one). The proxy process therefore
reads the PEM files; it runs as the same user and already reads `.env` and the
database.

**Pepper rotation.** Rotating `API_KEY_PEPPER` changes `k`, so every pending
request and refresh token stops matching and every device must sign in again.
That is the intended effect of a compromise response; `upgrade/rotate_pepper.py`
says so in its output and its docstring. No column here is Fernet-encrypted,
so neither re-encryption list changes.

## Tokens

### Access token

RS256 JWT signed with the active key from `oauth_signing_keys`, the key pair
Remote MCP uses (created at startup when none exists, also with MCP off).
Issued by `utils/device_auth/tokens.py`, which calls `utils/oauth_keys`
directly; `utils/oauth_tokens.py` is not changed.

| Part | Value |
|---|---|
| header `typ` | `at+jwt` (RFC 9068); MCP tokens say `JWT` |
| `iss` | `urn:openalgo:device-auth` |
| `aud` | `urn:openalgo:api` (REST and WebSocket) |
| `sub` | The OpenAlgo username (the identity `api_keys.user_id` and `auth.name` use) |
| `client_id` | `openalgo-mobile` or `openalgo-tv` |
| `did` | The grant's public id |
| `scope` | Space-delimited granted scopes |
| `iat`, `exp` | `exp = iat + 900`, never past the grant's absolute expiry |
| `jti` | 16 random bytes, url-safe |

- Issuer and audience are host-independent constants, so a token minted
  through `http://192.168.1.20:5000` works on `wss://demo.openalgo.in/ws`.
- Not interchangeable with MCP: the device verifier requires `typ=at+jwt`,
  this `iss` and this `aud`; the MCP verifier requires `aud =
  MCP_PUBLIC_URL/mcp`. Tests prove both directions.
- Verification: algorithm pinned to RS256, signature against the trusted keys
  only (above), `iss`, `aud`, `exp` with 30 s leeway, `did` and `sub` present.
  The trusted key set is cached per process for 60 s and reloaded at most every
  10 s when a token names an unknown `kid`.
- The signature check is the first step, before any database read.

### Refresh token

`oadr_` followed by `secrets.token_urlsafe(32)`. The prefix lets secret
scanners and log redaction recognise it. Stored as its keyed digest in
`device_refresh_tokens`.

Why not `oauth_refresh_tokens`: that table stores Argon2 hashes, so a refresh
verifies the presented token against every row of the client. Devices refresh
every 15 minutes, every rotation keeps its predecessor for reuse detection, and
all phones share one `client_id`; within days each refresh would run thousands
of Argon2 verifications. Separate tables also keep MCP's kill switch
(`revoke_all_tokens`) from signing phones out.

Lifetime: each new refresh token lapses 30 days after it was issued, so a
device unused for 30 days must be approved again, and a device used daily stays
signed in. A grant that includes Trading also has an absolute lifetime of 90
days from approval (M-5): after it, refresh answers `invalid_grant` and the
trader approves the device again (session, fresh password, explicit tick).
Read-only grants have no absolute lifetime. Connected devices shows both dates.

Rotation on every refresh:

1. Look up the digest. Unknown: `invalid_grant`.
2. Grant revoked or past its absolute lifetime, client mismatch, or token
   expired: `invalid_grant`.
3. Current token: claim it with `UPDATE ... SET revoked_at=now,
   revoke_reason='rotated', used_at=now WHERE id=? AND revoked_at IS NULL`;
   the one caller that changes a row issues the successor in the same commit
   and updates the grant's `last_refresh_at` and `expires_at`.
4. **Retry grace, once (M-4).** A token rotated less than 60 seconds ago,
   presented with the same `client_id`, whose successor has never been used
   and whose grace has not been used (`grace_used_at IS NULL`, claimed with the
   same compare-and-set): the successor is revoked (`superseded`) and a fresh
   successor is issued. This covers a refresh whose response was lost on a
   mobile network. A second presentation of the same token is reuse.
5. Anything else (rotated earlier, superseded, grace already used, a lost
   claim race outside the grace): reuse. The whole grant is revoked
   (`reuse_detected`), its WebSocket closed, an audit entry and a WARNING
   written, and the answer is `invalid_grant`. Connected devices shows
   "Signed out: its sign-in was used from two places."

The app must refresh single-flight (one refresh in flight at a time), or its
own two refreshes look like a replay.

## Independence from the daily 03:00 logout

**How the daily logout works today** (no scheduled job; it is applied by the
first browser request after the boundary):

- `.sample.env`: `SESSION_EXPIRY_TIME = '03:00'` (IST) and
  `DISABLE_SESSION_EXPIRY = 'false'`.
- `utils/session.py`: `is_session_valid()` compares the cookie's `login_time`
  with the most recent boundary (`_todays_rollover_boundary`,
  `last_rollover_boundary`) and returns True without that check when
  `is_session_expiry_disabled()` is True: `DISABLE_SESSION_EXPIRY` set, or the
  logged-in broker's `plugin.json` says `crypto` (Delta Exchange), whose
  markets run around the clock. `get_session_expiry_time()` gives a crypto
  login a year-long cookie.
- `app.py`, `check_session_expiry` (an `app.before_request`): skips every
  path under `/api/` (and static files and a few public routes); for any other
  request whose cookie says `logged_in` and fails `is_session_valid()`, it
  calls `utils.session.revoke_user_tokens(revoke_db_tokens=True)` and clears
  the session.
- `revoke_user_tokens` (unless another device already signed in after the
  boundary, `_has_fresher_session`) publishes `CACHE_INVALIDATE_ALL` over
  ZeroMQ and revokes the stored broker token through
  `database.auth_db.upsert_auth(..., revoke=True)`, which sets
  `auth.is_revoked`.
- After that, an API-key call reaches `get_auth_token_broker(api_key)`, which
  returns no token for a revoked row, and the services answer as they do for
  any logged-out broker, for example `403 {"status": "error", "message":
  "Invalid openalgo apikey"}` from `services/quotes_service.py`,
  `services/funds_service.py`, `services/orderbook_service.py` and
  `services/place_order_service.py`.
- The proxy's `_handle_cache_invalidation` disconnects the user's adapter and
  pools and closes every socket of that user with 1012 "Broker credentials
  changed". A socket that then authenticates with the API key while the row is
  revoked gets `BROKER_ERROR` "No broker configuration found for user" from
  `authenticate_client` (`get_broker_name` finds no live row) and stays open.
  When the broker is logged in again, `upsert_auth` publishes the
  invalidation once more, the proxy closes the user's sockets with 1012, and a
  reconnect authenticates and streams.

**The rule for devices.** A device grant is independent of the web session
and the broker session:

- The 03:00 logout never signs a device out and never revokes a refresh
  token. Nothing in `revoke_user_tokens`, `upsert_auth` or
  `check_session_expiry` touches the device tables, and no device code path
  calls `check_session_validity`, `is_session_valid` or reads the session
  cookie: the machine endpoints, the `/api/v1` gate and the proxy are
  cookie-free, and `session_or_device` decides a Bearer request by the token
  alone. `check_session_expiry` skips `/api/` and acts only on a cookie that
  says `logged_in`, which device requests never carry.
- After 03:00 on an Indian-broker install, a device call behaves exactly like
  the same API-key call: the gate verifies the token and the grant (both still
  good), substitutes the API key, and the service answers from the revoked
  broker row with the same status and message. The app shows its existing
  "log in to your broker on the OpenAlgo web" state. This holds by
  construction, because the device call runs the API-key code path.
- The WebSocket matches API-key sockets: closed with 1012 at the moment the
  broker token is revoked; on reconnect, authenticated to OpenAlgo with the
  token and answered `BROKER_ERROR` "No broker configuration found for user"
  while the broker is logged out (the socket stays open and keeps its device
  state, so scope checks, the expiry sweep and revocation still apply); closed
  with 1012 again when the broker logs in; then authenticated and streaming on
  reconnect.
- Refresh keeps working across 03:00, so the app needs no re-approval.
- Crypto installs never run the logout (`is_session_expiry_disabled()`), so
  devices are unaffected there, as API-key clients are.

## REST API: Bearer next to the API key

`restx_api` endpoints are not changed. One `before_request` hook on
`api_v1_bp` (`utils/device_auth/api_gate.py`) handles device tokens.

### Which path a request takes

The hook returns immediately, and the request runs exactly as today, when any
of these holds:

- there is no `Authorization` header, or its scheme is not `Bearer`;
- the request carries an API key anywhere: an `apikey` key in the JSON body,
  an `apikey` query parameter, or an `X-API-KEY` header; the Bearer header is
  then ignored, not verified;
- the method is `OPTIONS`.

So every request that works today takes today's path, including a Flow HTTP
node or a proxy that adds its own `Authorization: Bearer` header next to an
API key. Only requests without any API key, which fail today with a
validation error, reach the device path. Tokens are accepted only in the
`Authorization` header; an `access_token` in a query string or a body field is
never read.

### The device path

1. Device sign-in off: 401 `invalid_token`, "Device sign-in is turned off on
   this server."
2. Parse `Authorization: Bearer <token>`; empty or malformed: 401
   `invalid_request`.
3. Verify the token. Failure: 401 `invalid_token`. A token with a bad
   signature or unparseable contents is counted by `InvalidAPIKeyTracker`
   against the client address from the feature's resolver; an expired but
   genuine token is not counted, so a phone back from sleep is never banned.
4. Look up the endpoint in the scope map by `(request.url_rule.rule,
   request.method)`. `HEAD` and any unmapped pair: 403 `insufficient_scope`,
   "Signed-in devices cannot use this part of the API. Use your API key for
   it." Mapped scope not in the token (or `write:orders` while the admin has
   Allow devices to trade off): 403 `insufficient_scope` with
   `scope="<needed>"`, for example "This device was not allowed to trade. Sign
   it out and sign it in again with Trading ticked."
5. The grant must be live: `device_grants` row by `did`, not revoked, within
   its absolute lifetime, owned by `sub`. Read through
   `LockedTTLCache.get_or_load()` (30 s); every sign-out path calls
   `invalidate(public_id)` strictly after its commit, which bumps the cache
   generation, so a lookup that read the row before the sign-out cannot store
   "live" afterwards (I-5). The in-process invalidation is immediate because
   production runs one worker process (`-w 1`); a sign-out from another
   process (the password-reset script) takes effect within the 30 s. Revoked
   or missing: 401 `invalid_token`, "This device was signed out. Sign in again
   from the app."
6. Resolve the identity (below). No API key on the account: 403, "Create your
   API key on the API Key page; signed-in devices use it on the server."
7. Record `g.device` (grant id, client, scopes, jti) for audit, update the
   grant's last use (at most once a minute per grant), and for `write:orders`
   register an `after_request` audit entry.

Nothing on this path checks the web session or the broker session: a logged-out
broker is reported by the service, exactly as for the API key.

Error bodies keep the API's shape and add the OAuth fields:
`{"status": "error", "message": "<sentence for a trader>", "error":
"invalid_token"}`, with `WWW-Authenticate: Bearer realm="openalgo",
error="..."` (RFC 6750 section 3).

The hook runs before an endpoint's own `@limiter.limit`. Verification is cheap
(one RS256 check, then a cached lookup) and junk tokens feed the IP ban; the
endpoint's limit still applies to every request the gate lets through.

### Identity for the existing services

Every `/api/v1` service is written against the API key:
`get_auth_token_broker(api_key)`, `verify_api_key(api_key)`, order mode and the
Action Center by the key's user, analyzer logging. Rewriting about 70
endpoints and their services to take a user would be a large change on the
order path. Instead the gate substitutes the account's own API key into the
request, server-side, after the token has been verified and scope-checked:

- The key is read from `api_keys.api_key_encrypted` for `sub` and decrypted
  (`get_api_key_for_tradingview(user_id)`), once per request, never cached in
  plaintext.
- POST: the parsed JSON object gets `apikey` set, and the request's cached
  JSON is replaced (`request._cached_json = (data, data)`), so `request.json`,
  `request.get_json()` and `get_json(silent=True)` all return it. A body that
  is not a JSON object is 400 `invalid_request`.
- GET: `request.args` is replaced by a copy with `apikey` added.
- Nothing is written to the WSGI environ, so the traffic logger and security
  middleware never see the key.
- **The key is never logged (M-2).** Four endpoints (`analyzer`,
  `openposition`, `orderstatus`, `margin`) pass the raw body to
  `database.apilog_db.async_log_order` on validation errors and exceptions.
  `async_log_order` now drops `apikey` and `api_key` from the request data
  itself, once, for every caller. This also stops API-key clients' keys from
  reaching `order_logs` on those paths.

Consequences, all intended:

- Services, order mode (auto or semi-auto through the Action Center), analyzer
  mode, the sandbox, order logs and broker dispatch behave for a device exactly
  as for the API key, including after the daily logout.
- Regenerating the API key does not sign devices out: the next request uses
  the new key. The regenerate confirmation on the API Key page lists the
  devices that have Trading and offers "Also sign out all devices" (M-6).
- The device never sees the key. No `/api/v1` response echoes the `apikey`
  field; a test drives every mapped endpoint through the gate on success and
  error paths and asserts the key's value appears in no response body and no
  `order_logs` row.
- This relies on two Werkzeug 3.1 details (`_cached_json` and the `args`
  cached property). A contract test fails on a Werkzeug upgrade that changes
  either.

### Scope map

`utils/device_auth/api_scope_map.py` maps every registered `/api/v1` method and
path (84 pairs, the inventory in [../api/README.md](../api/README.md)) to a
scope or to "not for devices". Anything not in the map is refused (deny by
default). A test walks the app's `url_map` and fails when a registered pair is
in neither list. flask-restx registers two routes of its own under the
blueprint even with `doc=False`, expected to be `GET /api/v1/swagger.json`
(endpoint `specs`) and `GET /api/v1/` (endpoint `root`); they are in "not for
devices" and the test names them one by one, failing if the set of restx routes
differs (M-14).

`write:orders` (17): the MCP map's write tools plus the GTT and strategy
lifecycle endpoints that send or close orders.

| Method | Path |
|---|---|
| POST | `/api/v1/placeorder` |
| POST | `/api/v1/placesmartorder` |
| POST | `/api/v1/modifyorder` |
| POST | `/api/v1/cancelorder` |
| POST | `/api/v1/closeposition` |
| POST | `/api/v1/cancelallorder` |
| POST | `/api/v1/basketorder` |
| POST | `/api/v1/splitorder` |
| POST | `/api/v1/optionsorder` |
| POST | `/api/v1/optionsmultiorder` |
| POST | `/api/v1/placegttorder` |
| POST | `/api/v1/modifygttorder` |
| POST | `/api/v1/cancelgttorder` |
| POST | `/api/v1/strategy/start` |
| POST | `/api/v1/strategy/stop` |
| POST | `/api/v1/strategy/close_all` |
| POST | `/api/v1/strategy/close_leg` |

`read:account` (17):

| Method | Path |
|---|---|
| POST | `/api/v1/funds` |
| POST | `/api/v1/orderbook` |
| POST | `/api/v1/tradebook` |
| POST | `/api/v1/positionbook` |
| POST | `/api/v1/holdings` |
| POST | `/api/v1/orderstatus` |
| POST | `/api/v1/openposition` |
| POST | `/api/v1/margin` (MCP: `calculate_margin` is account) |
| POST | `/api/v1/analyzer` (analyzer status) |
| POST | `/api/v1/gttorderbook` |
| POST | `/api/v1/pnl/symbols` |
| POST | `/api/v1/portfolio/holdings` |
| POST | `/api/v1/strategy/list` |
| POST | `/api/v1/strategy/status` |
| POST | `/api/v1/strategy/runs` |
| POST | `/api/v1/strategy/orders` |
| POST | `/api/v1/strategy/events` |

`read:market` (25):

| Method | Path |
|---|---|
| POST | `/api/v1/quotes` |
| POST | `/api/v1/multiquotes` |
| POST | `/api/v1/depth` |
| POST | `/api/v1/history` |
| POST | `/api/v1/intervals` |
| GET | `/api/v1/ticker/<string:symbol>` |
| POST | `/api/v1/symbol` |
| POST | `/api/v1/search` |
| POST | `/api/v1/expiry` |
| POST | `/api/v1/optionsymbol` |
| POST | `/api/v1/optionchain` |
| POST | `/api/v1/optiongreeks` |
| POST | `/api/v1/multioptiongreeks` |
| POST | `/api/v1/syntheticfuture` |
| GET | `/api/v1/instruments` |
| POST | `/api/v1/market/holidays` |
| POST | `/api/v1/market/timings` |
| POST | `/api/v1/charges` (prices one order from the published rates and the trader's plan) |
| GET | `/api/v1/portfolio/benchmarks` |
| POST | `/api/v1/portfolio/backtest` |
| POST | `/api/v1/portfolio/tearsheet` |
| GET | `/api/v1/sip/frequencies` |
| POST | `/api/v1/sip/backtest` |
| GET | `/api/v1/sectorrotation/options` |
| POST | `/api/v1/sectorrotation` |

Any granted scope (1): POST `/api/v1/ping`. It answers which broker is
connected, which every scope reveals anyway (the WebSocket's auth reply names
the broker), and an app uses it to test the connection.

Not for devices (24), refused whatever the token holds:

| Method | Path | Why |
|---|---|---|
| POST | `/api/v1/historify/watchlist/add` | Installation-wide Historify administration |
| POST | `/api/v1/historify/watchlist/bulk` | Installation-wide Historify administration |
| POST | `/api/v1/historify/watchlist/list` | Installation-wide Historify administration |
| POST | `/api/v1/historify/watchlist/remove` | Installation-wide Historify administration |
| POST | `/api/v1/historify/download` | Installation-wide Historify administration |
| POST | `/api/v1/historify/jobs/status` | Installation-wide Historify administration |
| POST | `/api/v1/historify/schedules/create` | Installation-wide Historify administration |
| POST | `/api/v1/analyzer/toggle` | Switches every surface at once (Flow, `/python`, TradingView webhooks) between Sandbox and Live; broader than "this device may trade" (M-3) |
| GET, POST | `/api/v1/telegram/config` | Bot administration |
| POST | `/api/v1/telegram/start` | Bot administration |
| POST | `/api/v1/telegram/stop` | Bot administration |
| POST | `/api/v1/telegram/webhook` | Telegram's own callback, authenticated by its secret header |
| GET | `/api/v1/telegram/users` | Bot administration |
| POST | `/api/v1/telegram/broadcast` | Bot administration |
| GET | `/api/v1/telegram/stats` | Bot administration |
| GET, POST | `/api/v1/telegram/preferences` | Bot administration |
| POST | `/api/v1/telegram/notify` | Sending alerts: a phone and a TV have notifications of their own, and the approval page would have to explain a fourth capability. MCP files these under `read:account` |
| POST | `/api/v1/whatsapp/notify` | As above |
| POST | `/api/v1/slack/notify` | As above |
| POST | `/api/v1/discord/notify` | As above |
| GET | `/api/v1/chart` | Saved TradingView chart preferences behind the API key. Chart sync did not map it: devices read the chart setup from `/chart-sync/api/state` |
| POST | `/api/v1/chart` | As above; `write:charts` stays reserved |

17 + 17 + 25 + 1 + 24 = 84, plus restx's own two routes.

## Token auth outside `/api/v1`

The checks above are one function, so other blueprints can opt in later
without rework:

```python
# utils/device_auth/guard.py
def authenticate_device_request(required_scope: str | None) -> DeviceIdentity:
    """Verify the request's Bearer device token for one scope.

    Raises DeviceAuthError(status, error, message, scope) on refusal.
    Steps 1 to 5 of the device path: switch, header, token, scope, live grant.
    Never reads the session cookie and never calls check_session_validity.
    """

def session_or_device(scope: str):
    """Decorator for a session-protected view that devices may also call.

    A request with a Bearer header is decided by the token alone (a cookie
    next to it is ignored); a request without one goes through
    check_session_validity exactly as today. On the token path
    g.device_identity is set and current_username() returns its user.
    """

def current_username() -> str | None:
    """session["user"] for a browser, the token's sub for a device."""
```

- `api_gate.py` is `authenticate_device_request` plus the `/api/v1`
  precedence rule, the scope map and the API-key substitution.
- A view opts in by replacing `@check_session_validity` with
  `@session_or_device("read:charts")` and reading the user through
  `current_username()` instead of `session["user"]`. Its first users are chart
  sync's device reads ([chart-sync.md](chart-sync.md#endpoints)):
  `GET /chart-sync/api/state` and `GET /chart-sync/api/modules/<sha256>` take
  `session_or_device("read:charts")`, and `GET /chart-sync/api/instrument` is
  device only, calling `authenticate_device_request("read:charts")` with no
  browser path (a request with no Bearer header is a 401).
- The web's own views stay session only: `blueprints/custom_indicators.py`
  (`/custom-indicators/index.json`, `/custom-indicators/<file>`) and
  `blueprints/openscript.py`, **`/openscript/instrument` included**. A device
  gets modules by content hash and instrument facts from the device-only route
  instead, because moving a web route to `session_or_device` would decide a
  proxied web request's Bearer header by the token alone and turn the web's
  own call into a 401. OpenScript's POST and DELETE stay web-only: a saved
  script can trade when it runs.
- The proxy uses the same verifier and grant check, with its own action table.

## WebSocket proxy

The proxy runs in its own process under gunicorn and Docker (a thread only on
the development server) and reaches the database through `DATABASE_URL`, as it
does for API keys today. It reads the public halves of the trusted signing
keys (see [Keyed digests and key trust](#keyed-digests-and-key-trust)).

### Authenticating

```json
{"action": "authenticate", "access_token": "<JWT>"}
```

`auth` is accepted as the action, as today. A message with `api_key` or
`apikey` takes today's path whatever else it carries. Success:

```json
{
  "type": "auth",
  "status": "success",
  "message": "Authentication successful",
  "broker": "zerodha",
  "user_id": "<username>",
  "auth_method": "device",
  "scopes": ["read:market", "read:account"],
  "expires_at": 1764331200,
  "supported_features": {"ltp": true, "quote": true, "depth": true}
}
```

Order of steps, so a device socket fails closed (I-6):

1. Verify the token (signature, `typ`, `iss`, `aud`, `exp`) and the grant.
   Failure: `AUTHENTICATION_ERROR` with a sentence ("Your device's sign-in has
   lapsed. Refresh it and connect again.", "This device was signed out. Sign in
   again from the app.", "Device sign-in is turned off on this server."), and
   nothing is recorded for the socket. Three failures on one socket close it.
2. Record, together and before any broker step, `user_mapping[client_id]`,
   `auth_kind[client_id] = "device"` and `device_sockets[client_id]` (grant
   id, user, scopes, expiry). From here the socket is a device socket for
   every check: scopes, the expiry sweep and revocation.
3. Resolve the broker from the user's `auth` row
   (`get_broker_name_for_user`) and run the adapter create-or-reuse code,
   extracted from today's `authenticate_client` into one `_attach_adapter`
   method that both paths call. A broker failure answers exactly as the
   API-key path does (`BROKER_ERROR` "No broker configuration found for user",
   `BROKER_INIT_ERROR`, `BROKER_CONNECTION_ERROR`) and leaves the socket
   authenticated to OpenAlgo with its device state, which is what the daily
   logout case needs.
4. An exception anywhere after step 2 that is not a broker answer removes all
   three entries before replying.

Other rules:

- The API-key path also records `auth_kind = "api_key"` with `user_mapping`.
  Its behaviour is otherwise unchanged.
- Every action is checked at the dispatch point, `process_client_message`,
  on the derived action (`data.get("action") or data.get("type")`), so the
  `type` alias cannot step around a check.
- A socket in `user_mapping` with no known `auth_kind` is refused every action
  (fail closed).
- An open socket cannot switch method: an API-key socket that sends an
  `access_token`, or a device socket that sends an `api_key`, gets
  `AUTHENTICATION_ERROR` "This connection is already signed in another way.
  Open a new connection." and keeps its current state.

### Scope per action

| Action | Needs |
|---|---|
| `authenticate`, `ping`, `get_broker_info`, `get_supported_brokers` | Any valid device token |
| `subscribe`, `unsubscribe`, `unsubscribe_all` | `read:market` |
| `subscribe_orders`, `unsubscribe_orders` | `read:account` |

A refused action answers `NOT_PERMITTED` with "This device was not given
market data access." (or account access). An action not in the table is
refused for device sockets.

### Session lifetime against token expiry

- Before `exp`, the app sends `authenticate` again with its new access token
  on the open socket. The proxy verifies it, requires the same `did` and
  `sub`, updates the socket's expiry and scopes without touching the adapter
  or the subscriptions, and answers `{"type": "auth", "status": "success",
  "reauthenticated": true, "expires_at": ...}`. Subscriptions a narrower scope
  no longer allows are dropped and reported.
- A sweep every 15 s closes any device socket more than 30 s past its `exp`
  with close code 4401 "sign-in expired". The app refreshes and reconnects.
- API-key sockets are not affected by any of this.

### Revocation reaches the socket

- **At once:** a sign-out in the Flask process publishes `DEVICE_REVOKE` on
  the ZeroMQ bus through `SharedZmqPublisher` (it connects; the proxy's SUB
  stays the single binder) with `{"grant_id": ..., "user_id": ...}`. The
  listener handles the topic before market-data parsing and closes every socket
  of that grant with 4403 "device signed out".
- **Fallback:** PUB/SUB can drop a message (a publisher that has just
  connected, a proxy restarting), so the sweep also reads the revocation state
  of every connected grant in one query and closes the revoked ones: under a
  second normally, within 15 s at worst.
- **Turned off:** the admin turning device sign-in off publishes
  `{"action": "device_sign_in_off"}` on the same topic, and the proxy closes
  every device socket with 4403 "device sign-in turned off"; API-key sockets
  stay. Nobody is signed out. The sweep reads the switch too (one query, only
  while a device socket is open), and every `authenticate` with a device token
  reads it afresh from the database rather than the process's 30 s copy. A
  switch that cannot be read closes nothing; new sign-ins read it as off.
- A broker re-login or the daily logout closes device sockets with 1012 as it
  closes every socket today (see the 03:00 section).

| Close code | Meaning for the app |
|---|---|
| 4401 | Authenticate again: no auth within the grace window (today's use) or the token lapsed. Refresh, reconnect |
| 4403 | This device was signed out ("device signed out"), or the admin turned device sign-in off ("device sign-in turned off"). One refresh tells which: `invalid_grant` is a sign-out, back to sign-in; a 404 sends the app to discovery, which says `turned_off`. Do not retry the socket |
| 1012 | Broker credentials changed (today's use, including the daily logout). Reconnect and authenticate |

The proxy keeps `auth_kind` and `device_sockets` beside `user_mapping`, all
removed in `cleanup_client`; its database reads use
`utils.db_sessions.session_cleanup()`. It writes no audit file (two processes
trimming one file would race); it writes INFO lines through `get_logger` for
every device authentication, refusal and close, with the grant id and the
client address (M-12), and updates the grant's last use at most once a minute,
on a writer thread of its own, never on the loop: the write waits for
openalgo.db's lock (up to 15 s, `database/__init__.py`), and a broker login's
master contract download holds that lock for seconds while every device
reconnects after the 1012 close.
The address comes from the WebSocket handshake under the same trusted-proxy
rule as HTTP.

## Connected devices page (`/devices`)

Registered three ways (CLAUDE.md "Adding a page"): `App.tsx` inside `Layout`,
`blueprints/react_app.py`, and a `profileMenuItems` entry "Connected devices"
after API Key. Added to `PRE_BROKER_PATHS`, so it opens before a broker login.

- One row per active device: device name (in quotes, as the device called
  itself); app (OpenAlgo Mobile, OpenAlgo TV); permissions as catalogue
  labels; "New" for 24 hours after approval; approved on (date) from (address
  and network) and requested from (address and network); last used (relative
  time, address, network, and whether by API, live feed or refresh); "Signs
  out on <date> if unused" and, for Trading, "Trading ends on <date>; approve
  it again after that" (the 90-day limit); and **Sign out**, which asks to
  confirm.
- **Sign out all devices** with a confirmation, and an emergency option in
  the same dialog: "Also replace the signing key. Use this if you think a
  device's sign-in was stolen. Every access token stops at once, including
  Remote MCP clients', which sign in again by themselves." (M-9).
- Devices signed out in the last 30 days are listed below, greyed, with why:
  by you, password changed, used from two places, lapsed, Trading period ended.
- Banners when the switch is off and when Trading from devices is turned off,
  each with a link to Admin, Device sign-in, and when no API key exists. While
  device sign-in is off the devices are still listed and can be signed out.
- No pending requests are shown.

## Revocation

| Trigger | Effect |
|---|---|
| Sign out (one device) on the page | Grant and all its refresh tokens revoked (`signed_out`), cache invalidated after the commit, `DEVICE_REVOKE` published |
| Sign out all devices | The same for every grant, and every sign-in request not collected yet, approved or still waiting, is denied with the sign-out's reason, so none becomes a device afterwards: each denial is a compare-and-set from pending or approved, so an approval already past its session checks when the sign-out runs either lands first and is denied with the rest, or finds its request gone |
| Sign out all with "replace the signing key" | The same, plus a new key pair and every previous key demoted with no overlap window, so every outstanding access token (device and MCP) stops verifying at once; MCP and any device refresh tokens are unaffected by the key change itself (the device ones are revoked by the sign-out) |
| App's own sign-out (`/oauth/device/revoke`) | The same for that device (`device_signed_out`) |
| Refresh token reuse | The same for that device (`reuse_detected`) |
| Password change or reset in the web (`change_password`, `change_password_api`, `reset_password`, `reset_password_email`) | Every device (`password_changed`), as Sign out all devices does (every request not collected yet, approved or still waiting, is denied too) |
| `upgrade/reset_admin_password.py` (outside Flask) | Every device, written to the database (`password_changed`), and every request not collected yet, approved or still waiting, is denied; the sweep closes sockets within 15 s and the gate's cache refuses REST within 30 s (M-6) |
| Pepper rotation | Every device, because no digest matches any more |
| Logout, broker logout, the daily 03:00 logout, API key regeneration, MCP kill switch | No effect on devices |
| The admin turns device sign-in off (Admin, Device sign-in) | Tokens refused while off, every device's live feed closed (4403 "device sign-in turned off"); grants kept, so devices work again when it is turned back on |
| 30 days without a refresh | The device lapses |
| 90 days after approving a grant with Trading | The grant ends (`trading_period_ended`) |

## Rate limits

Through the existing Flask-Limiter (`memory://`, moving window), with key
functions of this feature (I-8). `limiter.py`'s default key,
`get_remote_address`, is the same for every client behind the installers'
nginx (gunicorn on a Unix socket), so it is not used here.

| Endpoint | Key | Limit | Extra |
|---|---|---|---|
| `POST /oauth/device/code` | Client address (resolver) | 10 per minute, 30 per hour | 20 pending per install, 3 per address; an install-wide ceiling of 120 per hour |
| `POST /oauth/device/token`, device-code grant | Keyed digest of the device code | 20 per minute | `slow_down` per request; plus 120 per minute per client address |
| `POST /oauth/device/token`, refresh grant | Keyed digest of the presented refresh token | 10 per minute | No address or install-wide limit, so anonymous traffic can never cause a 429 for a valid refresh; a junk refresh costs one indexed lookup |
| `POST /oauth/device/revoke` | Client address | 20 per minute | |
| `GET /.well-known/openalgo-device` | Client address | 30 per minute | |
| `POST /devices/api/request/lookup` | Session user | 10 per minute, 50 per hour | |
| `POST /devices/api/confirm-password` | Session user | 5 per minute | Five failures in 15 minutes lock approvals for 15 minutes |
| `POST /devices/api/request/approve`, `deny` | Session user | 10 per minute | Three wrong typed codes deny the request |
| `/devices/api/list`, sign-out routes | Session user | 30 per minute | |
| `/api/v1/*` with a token | The endpoint's existing limit | | Junk tokens counted toward the IP ban |
| WebSocket authenticate | Per socket | 3 failures, then closed | |

The grant-type split on `/oauth/device/token` is done by the key function
reading `grant_type` from the form.

## Audit logging

`log/device_auth.jsonl`, one JSON object per line, bounded like
`log/mcp.jsonl` (5000 lines kept once the file passes 2 MB, rewritten through a
temporary file), through a small shared helper `utils/jsonl_audit.py` with one
lock per file. Written only by the Flask process. Every `ip` is the
resolver's client address.

| Event | Fields (besides `ts`, `event`, `ip`) |
|---|---|
| `request.created` | `request_id`, `client_id`, `device_name`, `host`, `network`, `scopes_requested` |
| `request.viewed` | `request_id`, `viewer` (session user), `same_network` |
| `reauth.ok`, `reauth.failed` | `user`, `failures_in_window` |
| `request.approved` | `request_id`, `scopes`, `approved_by`, `same_network`, `code_typed` |
| `request.code_mismatch` | `request_id`, `attempt` |
| `request.denied` | `request_id`, `reason` (`trader`, `code_mismatch`, or the reason of a sign-out of every device that refused a request not collected yet: `password_changed`, `signed_out`) |
| `token.issued` | `device_id`, `client_id`, `scopes`, `jti` |
| `token.refreshed` | `device_id`, `jti`, `grace` |
| `refresh.reuse_detected` | `device_id` |
| `device.signed_out` | `device_id`, `reason` |
| `signing_key.replaced` | `by` |
| `settings.changed` | `by` (the admin's session user), `changes` (each setting that changed, as `[before, after]`) |
| `api.write` | `device_id`, `jti`, `endpoint`, `status`, `params_hash` (SHA-256 prefix of the body without `apikey`), `duration_ms` |
| `api.refused` | `device_id` (when known), `endpoint`, `reason` (`scope`, `not_for_devices`, `signed_out`, `no_api_key`) |

Never written to this log or any OpenAlgo log: access tokens, refresh tokens,
device codes, user codes, passwords, the API key, request bodies. User codes
can still appear outside OpenAlgo's logs: `verification_uri_complete` puts one
in a URL, so it can reach the reverse proxy's access log and the browser's
history (M-13). That is harmless, because a code is useful only to a signed-in
session within its ten minutes, and the lookup itself is a POST so the code is
not in the server's own request line. Approvals, reuse detections, sign-outs,
key replacements and locked confirmations also write a WARNING line, so they
show on Diagnostics.

## Data model and migration

Four tables in `db/openalgo.db`, in `database/device_auth_db.py`: engine from
`database.engine_factory.create_db_engine()` (NullPool), the module's
`db_session` added to `utils/db_sessions` so `app.py`'s teardown and
`session_cleanup()` release it. The settings row is read and written through a
connection of its own (`read_settings_row`, `write_settings_row`), closed on
return, because the WebSocket proxy reads it too.

`device_auth_settings` (Admin, Device sign-in; one row, `id` 1, none means the
defaults):

| Column | Type | Notes |
|---|---|---|
| `id` | Integer PK | Always 1 |
| `enabled` | Boolean | Default false: off until the admin turns it on |
| `write_enabled` | Boolean | Default true |
| `trusted_proxies` | String(512) | Default `local` |
| `client_ip_header` | String(64) | Default `X-Real-IP` |
| `updated_at`, `updated_by` | DateTime, String(255), null | The last save |

`device_authorizations` (pending sign-ins):

| Column | Type | Notes |
|---|---|---|
| `id` | Integer PK | |
| `device_code_digest` | String(64), unique | Keyed digest |
| `user_code_digest` | String(64), indexed | Keyed digest; partial unique index `WHERE status = 'pending'` |
| `client_id` | String(32) | |
| `device_name` | String(64) | |
| `requested_scopes`, `granted_scopes` | String(255) | Granted is null until approved |
| `status` | String(16) | `pending`, `approved`, `denied`, `consumed`, `expired` |
| `deny_reason` | String(32), null | |
| `interval_seconds` | Integer, default 5 | Grows on `slow_down` |
| `last_poll_at` | DateTime, null | |
| `request_ip`, `request_network`, `request_host`, `user_agent` | String(45), String(16), String(255), String(200) | |
| `code_mismatches` | Integer, default 0 | |
| `approved_by`, `approver_ip`, `approver_network` | null until approved | |
| `created_at`, `expires_at`, `decided_at`, `consumed_at` | DateTime | |
| `grant_id` | Integer FK, null | Set when consumed |

`device_grants` (one per connected device):

| Column | Type | Notes |
|---|---|---|
| `id` | Integer PK | |
| `public_id` | String(32), unique | `did` claim and `device_id`; `secrets.token_urlsafe(16)` |
| `username` | String(255), indexed | |
| `client_id`, `device_name`, `scopes` | | |
| `created_at`, `approved_ip`, `approved_network`, `requested_ip`, `requested_network` | | |
| `absolute_expires_at` | DateTime, null | 90 days after approval when Trading is granted |
| `last_used_at`, `last_used_ip`, `last_used_via` | | `api`, `ws`, `refresh` |
| `last_refresh_at`, `expires_at` | DateTime | `expires_at` mirrors the current refresh token's expiry |
| `revoked_at`, `revoke_reason` | DateTime, String(32), null; `revoked_at` indexed | |

`device_refresh_tokens`:

| Column | Type | Notes |
|---|---|---|
| `id` | Integer PK | |
| `grant_id` | Integer FK, indexed | |
| `token_digest` | String(64), unique | Keyed digest |
| `parent_id` | Integer FK, null | |
| `created_at`, `expires_at`, `used_at`, `grace_used_at` | DateTime | |
| `revoked_at`, `revoke_reason` | DateTime, String(32), null | `rotated`, `superseded`, `grant_revoked` |

- **Migration:** `upgrade/migrate_device_auth.py` creates the four tables and
  their indexes (a table added since an earlier run, `device_auth_settings`,
  on the next run; the settings table is created empty, so device sign-in is
  off after an upgrade and nothing is imported from `.env`), and `oauth_signing_keys` when an install never enabled Remote
  MCP (the private key is generated at first startup, not by the migration,
  because the migration may run as another user than the app). Idempotent
  (checks `sqlite_master` and `PRAGMA index_list`), `--status`, nothing to
  backfill, registered in `MIGRATIONS` and in `REQUIRED_MIGRATIONS` (without
  its tables every device sign-in fails). The app also creates the tables at
  startup (`init_db()`), as the password-reset grants do.
- **Retention:** at startup and on each new sign-in request: requests older
  than a day are deleted; refresh-token rows whose grant was revoked or lapsed
  more than 30 days ago, and rotated rows older than 31 days, are deleted;
  grants revoked or lapsed more than 30 days ago are deleted.
- **Pepper rotation** signs every device out (above); `rotate_pepper.py`
  documents it. No column here is Fernet-encrypted.

## Threat model

| Threat | Mitigation |
|---|---|
| **Device-code phishing**: an attacker starts a sign-in on their own device and sends the trader the code or the `verification_uri_complete` link | From a different network the code must be typed from the device's own screen and is not shown, so a sent link cannot be approved; a red different-network warning; the origin comes from the trusted resolver and cannot be forged by headers; Trading is never ticked for the trader; codes live 10 minutes; every approval is audited, logged as a WARNING and listed on Connected devices with one-click sign-out. The owner declined alerts; these replace them |
| **Same-network phishing** (someone on the trader's Wi-Fi) | One-tap flow allowed by design; the code is shown for comparison, Trading starts unticked, the approval is listed as New with the request's address |
| **Stolen web session cookie** used to mint a device grant that outlives the session | Approve needs a password check within 10 minutes, which a copied cookie almost never has and cannot renew without the password; confirmations have an account-wide failure budget; Trading needs an explicit tick and ends after 90 days; the grant is listed with the address it was approved from; a password change signs every device out. Residual: a cookie stolen within 10 minutes of the trader's own login can approve, the same moment it could already place orders on the web directly; it would be visible on Connected devices |
| **Brute force of user codes** | Accepted only on a signed-in session; 34.6 bits, 10-minute life, at most 20 pending, lookup limited per user. Three wrong typed codes deny a request. The device code (256 bits) is what the unauthenticated poller presents |
| **Forged origin headers** (`CF-Connecting-IP`, `True-Client-IP`, `X-Forwarded-Host` passed through by nginx) | The feature's own resolver trusts one configured header from a configured proxy only, and never `X-Forwarded-Host` |
| **Rate-limit starvation** behind a proxy | Limits keyed on the resolved client, the device code or the refresh token, never on the proxy's address; a valid refresh can never be refused because of others' traffic |
| **Stolen access token** | 15-minute life; scope-limited; refused on REST at the next request after a sign-out and closed on the WebSocket within a second (15 s at worst); emergency key replacement ends all of them at once |
| **Stolen refresh token** | Rotation with reuse detection; the 60 s grace answers once; the app keeps the token in Android Keystore-backed storage |
| **Database written without the `.env`** | Keyed digests under the pepper and key trust anchored on the key files: a planted digest, request or public key is refused |
| **Tokens on plain HTTP** | Refused from the internet and from `unknown` clients on the code and token endpoints; on the LAN, the same exposure as the API key today, bounded by lifetime, scope and revocation |
| **Host header manipulation** | Device links go back only to the requester; the approver sees an unrecognised host as such |
| **MCP token on the API, or a device token on `/mcp`** | Different `typ`, `iss` and `aud`; each verifier requires its own; tested both ways |
| **Session cookie on an HTTPS install over LAN HTTP** | Detected; the page tells the trader to use the domain address |
| **Device learns the API key** | Substitution happens server-side; no response or log row carries it; tested across every mapped endpoint, success and error paths |
| **Half-authenticated WebSocket escaping checks** | Device state recorded with `user_mapping` before any broker step; unknown auth kind refused; checks at dispatch on the derived action; no method switch |
| **Grant cache refilled after sign-out** | Generation-checked `get_or_load`, invalidated after the commit |
| **Flooding pending requests** | Per-address limits and caps keyed on the real client; approval needs a code, so a flood cannot be approved |
| **A device past its scopes** | Deny-by-default map on REST, an action table on the WebSocket, completeness tests |
| **Unattended trading with no end** | Trading grants end 90 days after approval; Connected devices shows the date |
| **Clickjacking the approval page** | `frame-ancestors 'none'` and `X-Frame-Options: DENY` on `/device` and `/devices` regardless of `CSP_FRAME_ANCESTORS`; Approve is a POST with a CSRF token |

## Runtime constraints

- **Eventlet default, gthread opt-in, development server:** no `asyncio`, no
  real threads and no new executors in the Flask process. The gate's quiet
  path (no Bearer header) is one header read. Caches are `LockedTTLCache` with
  `get_or_load` and `invalidate`; claims are compare-and-set `UPDATE`s, so two
  gthread threads polling or refreshing at once cannot both win. The audit
  helper's lock is a plain `threading.Lock` around file I/O, as `mcp.jsonl`'s
  is. The confirmation failure budget is in-process, which is correct under the
  mandatory single worker.
- **The proxy** stays unpatched asyncio in its own process; its database reads
  are short indexed queries made on the loop, as API-key verification is
  today, and the sweep is one query per 15 s. Its one write, a device's last
  use, never runs on the loop: the loop hands it to one writer thread
  (`websocket_proxy/device_auth.py`, from `utils.real_threading`, so it is real
  in every proxy mode), one pending write per device, and returns.
- **ZeroMQ:** the revocation topic is published through the existing
  `SharedZmqPublisher` (connects; the proxy's SUB stays the single binder).
  Nothing binds, nothing changes `ZMQ_PORT`.
- **File descriptors:** one engine (NullPool), sessions released by teardown or
  `session_cleanup()`, key files read and closed, no new sockets, and one new
  thread, the proxy's last-use writer, started once and never per socket.
  Run `fd-audit` on the change.

## Backwards compatibility

- Requests with an API key: unchanged, including their errors, except that
  `order_logs` no longer stores the key on the four error paths that used to
  (M-2).
- Requests without any API key: today a 400 validation error; with a Bearer
  header they may now succeed, or get 401 or 403 with OAuth error fields.
- WebSocket `api_key` authentication: unchanged; `access_token` is new.
- Remote MCP: routes, gate, tables, kill switch, TOTP rule and tokens
  unchanged. Its signing key also signs device tokens; with MCP off the key is
  still created at startup; the emergency key replacement also ends MCP access
  tokens early.
- Daily logout and crypto installs: unchanged; devices are independent of
  both.
- Database: four new tables (and `oauth_signing_keys` where missing). An older
  OpenAlgo ignores them; a downgrade leaves devices unable to sign in.
- Configuration: none in `.env`. Device sign-in is off after the upgrade until
  the admin turns it on; an `.env` still holding the first builds'
  `DEVICE_AUTH_*` keys is ignored.
- Discovery 404 on an older server: that server has no device sign-in, which
  the app needs (it has no API-key path any more).

## What the mobile app needs from the server

1. `GET /.well-known/openalgo-device` at the address the trader entered.
   200 with `device_sign_in: true`: offer "Sign in with a code". 200 with
   `false`: say why (`turned_off`: the admin turns it on in Admin, Device
   sign-in, with no restart; `server_not_ready`). Devices get no API-key
   fallback: they sign in with a code only. 404 or HTML: an older server
   without device sign-in, which the app cannot use.
2. `device_authorization_endpoint`, `token_endpoint`, `revocation_endpoint`
   and `verification_uri` from discovery, never built by the app.
3. `client_id=openalgo-mobile` (the TV app `openalgo-tv`), `scope`, and an
   ASCII `device_name`.
4. The polling contract: wait `interval`, add 5 s on `slow_down`, stop on
   `access_denied` or `expired_token`, stop at `expires_in`.
5. Show the code on screen even when it offers the one-tap link: the trader
   may have to type it (approval from a different network).
6. Open the link in the system browser or a Custom Tab, never a WebView.
7. `Authorization: Bearer <access_token>` on `/api/v1` with no `apikey`
   anywhere in the request; refresh single-flight at about 80 percent of
   `expires_in` or on a 401 `invalid_token`; on refresh `invalid_grant`, back
   to sign-in.
8. A broker logged out (after 03:00 IST on Indian brokers) looks exactly as it
   does with the API key; keep the existing "log in to your broker" state, and
   do not sign the device out.
9. `websocket.url` and `websocket.reachable_from_network` from discovery as a
   hint next to its own URL rules; `{"action": "authenticate",
   "access_token": ...}`; re-authenticate on the open socket before
   `expires_at`; 4401 refresh and reconnect, 4403 back to sign-in, 1012
   reconnect and authenticate.
10. `device_id` from the token response, to mark "this device" if a later
    version shows the device list in the app.
11. Sign-out calls `revocation_endpoint` with the refresh token.

## Follow-up: chart sync

**Designed in [chart-sync.md](chart-sync.md) and built with OpenAlgo
2.0.3.7.** The web's `/trading` saves its chart setup to the server (one way:
the web is the single source of truth) and devices with Charts read it on
every app open; `read:charts` is grantable and ticked by default, discovery
carries the `chart_sync` block, and the web learns whether any device reads
charts from the Connected devices it already lists. In this release devices get
built-in indicators, OpenScript studies, settings and drawings, and no custom
JavaScript indicator (chart-sync.md, open point 1). The rest of this section is
what this design set out for it, kept for the record.

A later feature syncs the `/trading` chart state (indicators and their
settings, layouts, drawings) across the web, the mobile app and the TV app, and
makes the trader's custom indicators (`strategies/indicators`, served by
`blueprints/custom_indicators.py`) and OpenScript studies and strategies
(`strategies/openscript`, `blueprints/openscript.py`) available on devices.
Today that state lives only in the browser's `localStorage`
(`frontend/src/lib/trading/terminal.ts`, a namespace per pane, through a
pluggable preferences storage). Per the owner, it **syncs on app open**: the
first sign-in imports the web's `/trading` state, and every time the app opens
it syncs with the OpenAlgo web. There is no live push between devices.

What it will need from this feature, all provided or reserved here:

- **Scopes:** `read:charts` and `write:charts`, reserved in the catalogue.
  Turning them on is setting `grantable=True`, adding them to the clients'
  defaults if wanted, and mapping endpoints. The approval page shows them as
  "Charts" and "Change charts" checkboxes from the catalogue. A device already
  signed in keeps its scopes (refresh cannot widen) and must be signed in
  again to get them.
- **Token auth for session routes:** `session_or_device(scope)` and
  `current_username()` for the custom-indicator views and the OpenScript read
  views, with no change to the gate. OpenScript writes stay web-only.
- **Existing `/api/v1/chart`:** today "not for devices"; the follow-up maps GET
  to `read:charts` and POST to `write:charts`, or retires it in favour of the
  new store.
- **A server-side chart-state store and API** (owned by the follow-up), behind
  `session_or_device`, and a server-backed implementation of `terminal.ts`'s
  pluggable preferences storage for the web.
- **No WebSocket topic is needed**: sync on open is a plain request on app
  start (and on sign-in), so the proxy's action table stays as it is.
- **Audit:** chart writes would be audited like `api.write`, with their own
  event name.
- **Not provided here:** conflict resolution between devices (on-open sync
  needs a rule, for example last writer per pane by server timestamp), the
  storage format, and how a device runs a JavaScript chart indicator module.

## Ownership

| Area | Source |
|---|---|
| Switches, readiness | `utils/device_auth/__init__.py`, the stored settings in `utils/device_auth/settings.py` |
| Admin page and its routes | `frontend/src/pages/admin/DeviceSignIn.tsx`, `/admin/api/device-sign-in` in `blueprints/admin.py` |
| Clients and scope catalogue | `utils/device_auth/clients.py`, `utils/device_auth/scopes.py` |
| Codes, keyed digests | `utils/device_auth/codes.py` |
| Client address and network | `utils/device_auth/client_ip.py` |
| Access tokens, key trust, key replacement | `utils/device_auth/tokens.py` (keys from `utils/oauth_keys.py`) |
| Grants, refresh rotation, sign-out | `services/device_auth_service.py` |
| Persistence | `database/device_auth_db.py` |
| Device-facing URLs | `utils/device_auth/public_base.py` |
| Bearer check, opt-in decorator | `utils/device_auth/guard.py` |
| `/api/v1` gate and scope map | `utils/device_auth/api_gate.py`, `utils/device_auth/api_scope_map.py` |
| Key removed from order logs | `database/apilog_db.py` |
| Revocation over ZeroMQ | `utils/device_auth/revocation_bus.py` |
| Audit | `utils/jsonl_audit.py`, `utils/device_auth/audit.py` |
| Machine endpoints, discovery | `blueprints/device_oauth.py` |
| Session API, password confirmation | `blueprints/devices.py`, the login stamp in `blueprints/auth.py` |
| WebSocket | `websocket_proxy/device_auth.py`, `websocket_proxy/server.py` |
| Startup, registration | `app.py`, `utils/device_auth/startup.py` |
| Migration, scripts | `upgrade/migrate_device_auth.py`, `upgrade/reset_admin_password.py`, `upgrade/rotate_pepper.py` |
| Pages | `frontend/src/pages/DeviceApprove.tsx`, `frontend/src/pages/ConnectedDevices.tsx`, `frontend/src/pages/ApiKey.tsx` |

## Review resolution

The independent security review of the first draft (01f3130a1) found no
Critical, 9 Important and 14 Minor issues. Owner decisions 9 and 10, which
came after it, removed the authenticator code from device approvals and
declined alerts; findings that assumed either were re-evaluated.

| Finding | Resolution |
|---|---|
| I-1 Any session can read the TOTP secret, so the trading gate does not stop a stolen cookie | No TOTP gate any more (owner), so the secret no longer matters to this feature; the `profile-data` exposure is pre-existing and reported separately. What a stolen cookie could do is now limited by the 10-minute fresh-password rule with a failure budget, Trading never pre-ticked, the typed code on a different network, the 90-day Trading limit, listing with the approval address, and sign-out on password change. Threat-model row rewritten with the residual risk stated |
| I-2 The origin shown to the approver can be forged | New resolver (`client_ip.py`): one configured header from configured proxies only, never `CF-Connecting-IP`/`True-Client-IP` by default, never `X-Forwarded-Host`; unrecognised hosts shown as such. The Ubuntu nginx blocks already overwrite `X-Real-IP`, so they need no change; the admin sets Trusted proxies to `local,docker_gateway` on Docker (originally the Docker installers wrote it to `.env`; the setting moved to Admin, Device sign-in on 29 November 2026), and an untrusted Docker gateway is classed `unknown` (fail safe). Final review: a trusted local proxy that does not name the client in the configured header (OpenAlgo's own ngrok tunnel, cloudflared) made every internet client `127.0.0.1`; such a client is now `unknown` too, and the guide sets `X-Forwarded-For` for them |
| I-3 Anti-phishing controls beyond warning text | Same-or-different-network rule; on a different network the code is not shown and must be typed; red warning; Trading unticked always; device text labelled and ASCII-only. Alerts declined by the owner; replaced by the audit entry, the Diagnostics WARNING and the "New" listing |
| I-4 TOTP can be guessed repeatedly | No TOTP at approval (owner). The secret that remains, the password confirmation, has an account-wide budget (5 failures in 15 minutes lock approvals for 15 minutes), audited as `reauth.failed`; typed codes are capped at 3 per request |
| I-5 Grant cache refilled after sign-out | `get_or_load` with generation, `invalidate` strictly after the commit; race test at the fill; `-w 1` dependency stated |
| I-6 Device socket must fail closed | Auth kind and device state recorded with `user_mapping` before broker steps; rollback on non-broker failure; unknown kind refused; checks at dispatch on the derived action; no method switch |
| I-7 Digests and keys not bound to the pepper | HMAC-SHA256 under an HKDF key from the pepper for every code and token; signing keys trusted only when the key file matches; pepper rotation signs devices out, documented in `rotate_pepper.py` |
| I-8 Rate limits shared by every client behind a proxy | Key functions on the resolved client, the device-code digest, the refresh-token digest and the session user; a valid refresh can never get a 429 from others' traffic |
| I-9 Missing tests | Added to the plan: every test the review listed, plus the 03:00 and crypto cases |
| M-1 Clickjacking rests on an operator setting | `frame-ancestors 'none'` and `X-Frame-Options: DENY` on `/device` and `/devices` |
| M-2 Substituted key written to `order_logs` | `async_log_order` drops `apikey`/`api_key` centrally; tests on error paths and log rows |
| M-3 `analyzer/toggle` broader than trading | Moved to "not for devices" |
| M-4 Retry grace should answer once | `grace_used_at` claimed once; same `client_id` required; second presentation is reuse |
| M-5 Rolling refresh means unattended trading with no end | 90-day absolute lifetime for grants with Trading, shown on Connected devices; the rationale sentence corrected (re-approval needs no authenticator, per the owner) |
| M-6 Revocation misses two paths | `reset_admin_password.py` revokes every device; the API key regenerate confirmation lists Trading devices and offers to sign them all out |
| M-7 TLS not enforced from the internet | Code and token endpoints refuse plain HTTP from internet and `unknown` addresses; revoke accepts it, since refusing would keep an exposed token working |
| M-8 Discovery reveals too much, cacheable | `no-store` and `Vary: Host`; version reduced to major and minor plus `device_auth_version` |
| M-9 No immediate key rotation | "Also replace the signing key" with no overlap, on Sign out all |
| M-10 No read-only switch | Allow devices to trade, on Admin, Device sign-in (first an `.env` switch) |
| M-11 Confusable device names | ASCII letters, digits, space and `-_.()'`; shown in quotes as the device's own words |
| M-12 Audit gaps | `request.viewed`, `reauth.ok`, `reauth.failed`, `request.code_mismatch`; proxy INFO lines with grant id and address |
| M-13 User codes appear in logs | Sentence corrected (reverse-proxy logs and browser history can hold them, harmlessly); lookup is a POST; code validated before `sessionStorage` |
| M-14 Scope-map count conflicts with restx's own routes | The test names restx's two routes one by one beside the 17 |

## Open points for the owner

- M-5's 90-day limit on Trading grants is new: a phone used daily must be
  approved again once a quarter (no authenticator code; session, fresh
  password and the tick). Keep it, change the period, or drop it?
- Two pre-existing issues the review found are outside this feature and are
  reported separately: `GET /auth/profile-data` returns the TOTP secret to any
  signed-in session, and `utils/ip_helper.get_real_ip()` trusts
  `CF-Connecting-IP` and `True-Client-IP` that the installers' nginx passes
  through, which affects the existing IP bans.
