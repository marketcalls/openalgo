# Device Sign-in PRD

## Purpose

A phone or TV app signs in to the trader's own OpenAlgo with a short code
instead of a copied API key. The device shows a code and a QR; the trader
approves it on the OpenAlgo web while signed in, ticks what the device may do,
and the device receives short-lived tokens it refreshes on its own. The REST
API (`/api/v1/*`) and the WebSocket proxy accept those tokens next to the API
key, which keeps working exactly as it does today.

The mechanism is the OAuth 2.0 Device Authorization Grant (RFC 8628), built on
the signing keys and token code of the Remote MCP OAuth server
([remote-mcp.md](remote-mcp.md)). It is one mechanism for the OpenAlgo mobile
app now and a separate Android TV charting app later; the server side stays
generic.

The implementation plan is [device-auth-plan.md](device-auth-plan.md).

## Goals

- A device never holds the long-lived API key. It holds a 15-minute access
  token and a 30-day rotating refresh token, both revocable from the web.
- Signing in from a TV remote takes one short code; on a phone it takes one tap
  (`verification_uri_complete`) and a confirmation in the browser.
- The trader decides per device: market data, account, trading. Trading needs
  the authenticator code at approval.
- The same tokens work on `/api/v1/*` and on the WebSocket proxy, on a LAN
  install (`http://<lan-ip>:5000`, `ws://<lan-ip>:8765`) and on a domain install
  (`https://demo.openalgo.in`, `wss://demo.openalgo.in/ws`).
- A Connected devices page lists every signed-in device with when and where it
  was last used, and signs any of them out at once, closing its live
  WebSocket.
- Nothing changes for TradingView, Amibroker, ChartInk, GoCharting, Excel,
  Python, Flow or MCP: every request that works today is handled by the same
  code path it is today.

## Non-goals

- Third-party clients. There is no client registration; only the first-party
  `openalgo-mobile` and `openalgo-tv` clients exist.
- Multi-user accounts. OpenAlgo is single-user per deployment; a grant belongs
  to that one user.
- Proof-of-possession tokens (DPoP, mTLS). Tokens are bearer tokens, like the
  API key. A later version can bind them to a device key without changing the
  approval flow.
- Replacing the API key for external platforms. They cannot set headers and
  keep using it.
- Changing Remote MCP. Its routes, gate (`MCP_HTTP_ENABLED`), tokens and admin
  page stay as they are; only the signing keys are shared.
- Chart-state sync and device access to custom indicators and OpenScript. That
  is a follow-up feature; this design reserves what it needs (see
  [Follow-up: chart sync](#follow-up-chart-sync)).

## How it works

```
Device                          OpenAlgo (Flask)                    Trader's browser
  |  POST /oauth/device/code ---->|                                        |
  |<-- device_code, user_code,    |                                        |
  |    verification_uri(_complete)|                                        |
  |  shows code + QR              |                                        |
  |                               |<--- GET /device?user_code=BDKF-QRTW ---|  (signed in;
  |                               |---- device, client, scopes, origin --->|   else /login
  |                               |<--- POST approve (scopes, TOTP) -------|   and back)
  |  POST /oauth/device/token --->|  (every `interval` seconds)            |
  |<-- access_token (15 min JWT), |                                        |
  |    refresh_token (30 days)    |                                        |
  |  /api/v1/* with               |                                        |
  |  Authorization: Bearer ...  ->|  gate: verify, scope, grant live,      |
  |                               |  substitute the account's API key      |
  |  ws: {"action":"authenticate",|                                        |
  |       "access_token": ...}  ->|  WebSocket proxy (own process) verifies|
  |                               |  with the shared public keys           |
```

## Configuration

| Key | Default | Meaning |
|---|---|---|
| `DEVICE_AUTH_ENABLED` | `True` when absent | Master switch. Independent of `MCP_HTTP_ENABLED`. `False` unregisters the device endpoints, makes the API and the proxy refuse device tokens with "Device sign-in is turned off on this server", and leaves existing grants in the database untouched (they work again if it is turned back on and they have not lapsed). |

- Added to `.sample.env` with a comment, as `DEVICE_AUTH_ENABLED = 'True'`. An
  existing `.env` without the key gets the feature on after the upgrade, which
  is the owner's decision ("on by default in the new release").
- Lifetimes are fixed, not configurable: access 900 s, refresh 30 days rolling,
  device code 600 s, polling interval 5 s. The MCP TTL variables
  (`MCP_OAUTH_ACCESS_TTL`, `MCP_OAUTH_REFRESH_TTL`) do not apply.
- The feature refuses to start (logs one error, discovery reports it off) when
  `API_KEY_PEPPER` is shorter than 32 characters, as Remote MCP does. The
  official installers always generate a 64-character pepper.
- The switch is read at startup by the app and by the WebSocket proxy process
  (which loads `.env` itself); changing it needs a restart, like every `.env`
  key.

## Clients

Two first-party public clients, defined in code
(`utils/device_auth/clients.py`), not in the `oauth_clients` table:

| `client_id` | Shown as | Default scopes when the request names none | May request |
|---|---|---|---|
| `openalgo-mobile` | OpenAlgo Mobile | `read:market read:account write:orders` | every grantable scope |
| `openalgo-tv` | OpenAlgo TV | `read:market read:account` | every grantable scope |

- Public clients (`token_endpoint_auth_method: none`). A public client cannot
  prove its identity, so anybody can send `client_id=openalgo-mobile`. The
  client name on the approval page is a claim, and the page says so in plain
  words ("This request says it is OpenAlgo Mobile"). The protection against a
  stranger's device is the code the trader must have seen on their own screen,
  not the client id.
- No Dynamic Client Registration for devices: a DCR client could call itself
  "OpenAlgo Mobile" and would add a table, an approval queue and a migration
  for nothing a fixed list does not already do. A new first-party client is a
  code change.
- `device_name` is supplied by the device (for example "Pixel 8"), limited to
  40 printable characters after trimming; anything else is replaced by the
  client's display name. It is shown as the device's own label, never as a
  verified fact.

## Scopes

One catalogue (`utils/device_auth/scopes.py`) drives the token endpoint, the
API gate, the proxy, the approval page and the Connected devices page. The
three grantable scopes have the same names and meaning as Remote MCP's.

| Scope | Approval page label | Covers | Status |
|---|---|---|---|
| `read:market` | Market data | Quotes, depth, history, option chains and Greeks, symbol search, expiries, holidays and timings, research tools; WebSocket market data | Grantable |
| `read:account` | Account | Orders, trades, positions, holdings, funds, margin, analyzer status, strategy runs; WebSocket order updates | Grantable |
| `write:orders` | Trading | Place, modify and cancel orders, close positions, GTT orders, analyzer on/off, strategy start/stop/close. Needs the authenticator code at approval | Grantable |
| `read:charts` | Charts | Reading the trader's chart layouts, indicators and their settings, drawings, custom indicators and OpenScript studies | Reserved |
| `write:charts` | Change charts | Saving chart layouts, indicator settings and drawings | Reserved |

- Each catalogue entry carries `label`, `description`, `grantable`,
  `requires_totp`. The approval page and the Connected devices page render the
  checkboxes and labels from the server's catalogue, never from a list of their
  own, so the follow-up turns the chart scopes on by flipping `grantable` with
  no page change.
- A reserved scope is not advertised in `scopes_supported`, is refused with
  `invalid_scope` by `/oauth/device/code`, and is never placed in a token.
  Discovery lists it under `scopes_reserved` so an app can tell "not yet" from
  "unknown".
- Refreshing can narrow a grant's scopes, never widen them.

## Endpoints

All machine endpoints take `application/x-www-form-urlencoded` bodies (RFC
8628 and RFC 6749), answer JSON with `Cache-Control: no-store`, are CSRF-exempt
(no cookie is involved) and send no CORS headers (native apps need none). They
live in `blueprints/device_oauth.py`, under `/oauth/device/` so they never
collide with Remote MCP's `/oauth/authorize`, `/oauth/token`, `/oauth/revoke`,
`/oauth/register` and `/oauth/jwks.json`, which are registered only when
`MCP_HTTP_ENABLED` is on.

| Method | Path | Registered | Purpose |
|---|---|---|---|
| GET | `/.well-known/openalgo-device` | Always | Discovery; says whether device sign-in is on |
| POST | `/oauth/device/code` | When enabled | RFC 8628 device authorization request |
| POST | `/oauth/device/token` | When enabled | Device-code grant and refresh grant |
| POST | `/oauth/device/revoke` | When enabled | RFC 7009; signs this device out |

Why separate endpoints rather than adding the device grant to `/oauth/token`:
that route exists only when Remote MCP is on, and device sign-in must work with
MCP off. Registering parts of the MCP blueprint without MCP would change MCP's
gate, and a shared token endpoint would put device refresh tokens next to MCP
client authentication. Sharing the keys and the JWT code is the reuse that
matters.

### Discovery: `GET /.well-known/openalgo-device`

Unauthenticated, cheap, always registered (also when the switch is off).
`/.well-known/*` is already in the 404 tracker's safe list, so an app probing
an older server that lacks the route is never counted toward an IP ban; it gets
a 404 and keeps the API key path.

```json
{
  "device_sign_in": true,
  "openalgo_version": "2.0.3.7",
  "device_authorization_endpoint": "https://demo.openalgo.in/oauth/device/code",
  "token_endpoint": "https://demo.openalgo.in/oauth/device/token",
  "revocation_endpoint": "https://demo.openalgo.in/oauth/device/revoke",
  "verification_uri": "https://demo.openalgo.in/device",
  "grant_types_supported": ["urn:ietf:params:oauth:grant-type:device_code", "refresh_token"],
  "token_endpoint_auth_methods_supported": ["none"],
  "clients_supported": ["openalgo-mobile", "openalgo-tv"],
  "scopes_supported": ["read:market", "read:account", "write:orders"],
  "scopes_reserved": ["read:charts", "write:charts"],
  "api_bearer": true,
  "websocket": {
    "url": "wss://demo.openalgo.in/ws",
    "auth_field": "access_token",
    "reachable_from_network": true
  }
}
```

When the switch is off the body is `{"device_sign_in": false,
"openalgo_version": "...", "reason": "turned_off"}`; when the pepper is too
short, `"reason": "server_not_ready"`. Every URL is built from the address the
device used (see [Addresses](#addresses-lan-and-domain-installs)).

### Device authorization: `POST /oauth/device/code`

| Parameter | Required | Notes |
|---|---|---|
| `client_id` | Yes | `openalgo-mobile` or `openalgo-tv`; anything else is `invalid_client` (400) |
| `scope` | No | Space-delimited grantable scopes; defaults to the client's defaults; a reserved or unknown scope is `invalid_scope` (400) |
| `device_name` | No | OpenAlgo extension, 1 to 40 printable characters |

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

- `device_code`: `secrets.token_urlsafe(32)` (256 bits). Stored only as its
  SHA-256 digest, the precedent set by `broker_login_states` and
  `password_reset_grants`: a copy of the table completes nothing.
- `user_code`: 8 characters from the RFC 8628 section 6.1 alphabet
  `BCDFGHJKLMNPQRSTVWXZ` (20 consonants: no vowels so no words, no 0/O or 1/I
  confusion), shown as `XXXX-XXXX`, about 34.6 bits. Input is normalised
  (uppercase, every character outside the alphabet dropped, so `bdkf qrtw`
  and `BDKF-QRTW` match). Stored as the SHA-256 digest of the normalised code;
  a partial unique index keeps it unique among pending requests, and a
  collision on insert draws again.
- At most 20 requests may be pending per install and 3 per requesting IP;
  beyond that the answer is 429 `temporarily_unavailable` with `Retry-After:
  60` and "Too many sign-in requests are waiting. Try again in a few minutes."
- The request records the requesting IP, the `Host` the device used, its
  `User-Agent` (first 200 characters) and the time, all shown to the approver.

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
| `access_denied` | The trader pressed Deny, or five wrong authenticator codes were entered for it |
| `expired_token` | The ten minutes ran out before approval |
| `invalid_grant` | Unknown or already used device code, client mismatch, unknown, expired or revoked refresh token, or a reused refresh token (which also signs the device out) |
| `invalid_client` | Unknown `client_id` |
| `invalid_scope` | A refresh asked for a scope outside the grant |
| `unsupported_grant_type` | Any other `grant_type` |
| `invalid_request` | A missing parameter |

The device-code grant is claimed once: an `UPDATE ... SET status='consumed'
WHERE id=? AND status='approved'` that only one caller can win, inside the same
transaction that creates the grant and its first refresh token. A second poll
with the same code gets `invalid_grant`.

### Revoke: `POST /oauth/device/revoke`

`token` (a refresh token), optional `token_type_hint=refresh_token`,
`client_id`. Always 200 (RFC 7009 section 2.2). A recognised refresh token
signs its whole device out (the grant, every refresh token, its WebSocket), the
same as Sign out on the Connected devices page; this is what the app's own
Sign out calls. Access tokens are not accepted here; they lapse in 15 minutes
and the grant check refuses them as soon as the grant is revoked.

## Addresses: LAN and domain installs

Every URL a device receives (discovery, `verification_uri`,
`verification_uri_complete`, the WebSocket URL) is built by one helper,
`utils/device_auth/public_base.py`, from the address the device itself used.
`HOST_SERVER` (often `http://127.0.0.1:5000`) and `MCP_PUBLIC_URL` are never
used for them, because a phone cannot reach `127.0.0.1`.

Base URL:

1. **Host** is the request's `Host` header, accepted only if it is a hostname,
   an IPv4 address or a bracketed IPv6 address with an optional port, at most
   255 characters, with no user info, path or whitespace. Anything else is
   refused with 400 `invalid_request`; nothing is echoed back.
2. **Scheme** is `https` when the request arrived over TLS, or when it came
   through a local reverse proxy (peer is loopback or a Unix socket, or
   `TRUST_PROXY_HEADERS=TRUE`) that sent `X-Forwarded-Proto: https`, or when
   the host equals `HOST_SERVER`'s host and `HOST_SERVER` is `https`.
   Otherwise `http`. `X-Forwarded-Host` is honoured under the same trust rule.
3. The result is `scheme://host[:port]` with no path.

Echoing the `Host` is safe here because the links go back only to the device
that sent the request: unlike a password-reset mail, no third party receives a
link built from an attacker's header, and an attacker running their own device
flow can display any URL on their own screen anyway.

WebSocket URL in discovery:

- If `WEBSOCKET_URL`'s host equals the request's host, it is returned as
  configured (a domain install: `wss://demo.openalgo.in/ws`).
- Otherwise it is `ws://<request host without port>:<WEBSOCKET_PORT>` (or
  `wss://` when the base is `https`), and `reachable_from_network` is `false`
  when `WEBSOCKET_HOST` is a loopback address, so the app can say "The server's
  live feed only listens on that computer. Set WEBSOCKET_HOST to 0.0.0.0 in
  .env and restart OpenAlgo." The same holds for the web port: a device on the
  LAN reaches the app only when `FLASK_HOST_IP` is `0.0.0.0` or the LAN address.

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
404 counted against the phone's IP. It needs an OpenAlgo sign-in, not a broker
login: a device is linked to the OpenAlgo account, not to today's broker
session, and its grant outlives the 3:00 AM rollover. The session JSON API
behind it uses `check_signed_in`.

What the phone sees through `verification_uri_complete`:

1. The app shows the code and "Approve in browser". It opens the link in the
   system browser or a Custom Tab, never an in-app WebView, which could read
   the OpenAlgo password and session.
2. Signed out: the page keeps the code in `sessionStorage` and sends the
   browser to `/login`. After the password (and the login TOTP, if set) the
   login page returns to `/device?user_code=...` instead of `/broker`. The
   return target is a fixed allowlist (`/device` only), so it is not an open
   redirect.
3. Signed in: the page looks the code up and shows

   - "Sign in a device?" and the code in large type: "Check that your device
     shows BDKF-QRTW."
   - "This request says it is OpenAlgo Mobile, on a device called Pixel 8."
   - "Requested 20 seconds ago from 192.168.1.23 on your local network" (or
     "from 49.36.12.7 on the internet"), and the address the device used.
   - One checkbox per grantable scope the device asked for, ticked, with the
     catalogue's label and description; the trader may untick any. At least
     one must stay ticked.
   - When Trading is ticked, an authenticator code field: "Enter the 6-digit
     code from your authenticator app to let this device trade."
   - Approve and Deny. A warning line: "Only approve if you started this
     sign-in yourself, just now. Never approve a code someone sent you."

4. After Approve: "Done. Go back to your device; it signs in within a few
   seconds." with a link to Connected devices.

Rules:

- No list of pending requests anywhere. A request is reachable only by its
  code, so a trader cannot be led to approve a stranger's request by picking
  it from a list.
- A GET never approves; Approve is a CSRF-checked POST.
- Trading always needs a valid authenticator code entered on this form,
  whatever the Profile 2FA switches say, because a device then trades
  unattended for up to 30 days at a time. This is stricter than Remote MCP,
  which asks only when `totp_required_for_mcp` is on (open question 1).
  Every account has a TOTP secret from setup; if the trader never added it to
  an authenticator app, the page links to Profile, which shows the QR.
- Five wrong codes for one request deny it (`access_denied` on the device).
- No API key on the account: Approve is disabled with "Create your API key on
  the API Key page first. Your devices use it on the server and never see it."
  (see [Identity](#identity-for-the-existing-services)).
- Expired, already decided or unknown code: "This code has expired or was
  already used. Start the sign-in again on your device."
- The approval writes an audit entry and a WARNING log line (shown on
  Diagnostics), as Remote MCP's write notice does.

Session JSON API (`blueprints/devices.py`, all `check_signed_in`, POSTs
CSRF-checked):

| Method | Path | Purpose |
|---|---|---|
| GET | `/devices/api/catalogue` | Scope catalogue, switch state, whether an API key exists |
| GET | `/devices/api/request?user_code=` | Look up a pending request |
| POST | `/devices/api/request/approve` | `{user_code, scopes, totp_code?}` |
| POST | `/devices/api/request/deny` | `{user_code}` |
| GET | `/devices/api/list` | Connected devices |
| POST | `/devices/api/<device_id>/sign-out` | Sign one device out |
| POST | `/devices/api/sign-out-all` | Sign every device out |

## Tokens

### Access token

RS256 JWT signed with the active key from `oauth_signing_keys` (private PEM
under `keys/`, the same key pair Remote MCP uses; created at startup when no
key exists, also with MCP off). Issued by `utils/device_auth/tokens.py`, which
calls `utils/oauth_keys` directly; `utils/oauth_tokens.py` is not changed.

| Part | Value |
|---|---|
| header `typ` | `at+jwt` (RFC 9068); MCP tokens say `JWT` |
| `iss` | `urn:openalgo:device-auth` |
| `aud` | `urn:openalgo:api` (REST and WebSocket) |
| `sub` | The OpenAlgo username (the identity `api_keys.user_id` and `auth.name` use) |
| `client_id` | `openalgo-mobile` or `openalgo-tv` |
| `did` | The grant's public id |
| `scope` | Space-delimited granted scopes |
| `iat`, `exp` | `exp = iat + 900` |
| `jti` | 16 random bytes, url-safe |

- Issuer and audience are host-independent constants. A token minted through
  `http://192.168.1.20:5000` must work on `wss://demo.openalgo.in/ws` and the
  other way round; Remote MCP's `MCP_PUBLIC_URL`-based claims cannot do that.
- Not interchangeable with MCP: the device verifier requires `typ=at+jwt`,
  this `iss` and this `aud`; the MCP verifier requires `aud =
  MCP_PUBLIC_URL/mcp`. Tests prove both directions.
- Verification: algorithm pinned to RS256, signature against the public keys
  in `oauth_signing_keys` (the same set `public_jwks()` returns), `iss`, `aud`,
  `exp` with 30 s leeway, `did` and `sub` present. The key set is cached per
  process for 60 s and reloaded at most every 10 s when a token names an
  unknown `kid`, so a key generated in another process is picked up and a
  stream of junk `kid`s does not hammer the database.
- The signature check is the first step, before any database read.

### Refresh token

`oadr_` followed by `secrets.token_urlsafe(32)`. The prefix lets secret
scanners and log redaction recognise it. Stored only as its SHA-256 digest in
`device_refresh_tokens`, with an O(1) lookup by digest.

Why not `oauth_refresh_tokens`: that table stores Argon2 hashes, so a refresh
verifies the presented token against every row of the client. A device
refreshes every 15 minutes while in use and every rotation keeps its
predecessor for reuse detection, and all phones share one `client_id`; within
days each refresh would run thousands of Argon2 verifications. A 256-bit random
secret needs no slow hash. Separate tables also keep MCP's kill switch
(`revoke_all_tokens`) from signing phones out.

Rotation on every refresh, and the expiry rolls: each new refresh token lapses
30 days after it was issued, so a device unused for 30 days must be approved
again, and a device used daily stays signed in until it is signed out. The
algorithm:

1. Look up the digest. Unknown: `invalid_grant`.
2. Grant revoked, client mismatch, or token expired: `invalid_grant`.
3. Current token: claim it with `UPDATE ... SET revoked_at=now,
   revoke_reason='rotated', used_at=now WHERE id=? AND revoked_at IS NULL`;
   the one caller that changes a row issues the successor in the same commit
   and updates the grant's `last_refresh_at` and `expires_at`.
4. **Retry grace.** A token rotated less than 60 seconds ago whose successor
   has never been used: the successor is claimed the same way (reason
   `superseded`) and a fresh successor is issued. This covers the common
   mobile case of a refresh whose response was lost, which would otherwise
   sign the phone out. An attacker replaying a stolen token inside that minute
   gains at most until the real device's next refresh, when the superseded
   token is presented and step 5 signs the device out for both.
5. Anything else (rotated earlier, superseded, a lost claim race outside the
   grace): reuse. The whole grant is revoked (`reuse_detected`), its WebSocket
   closed, an audit entry and a WARNING written, and the answer is
   `invalid_grant`. The Connected devices page shows "Signed out: its sign-in
   was used from two places."

The app must refresh single-flight (one refresh in flight at a time), or its
own two refreshes look like a replay.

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
`Authorization` header, never in a body or query string, so they stay out of
URLs and logs.

### The device path

1. Device sign-in off: 401 `invalid_token`, "Device sign-in is turned off on
   this server."
2. Parse `Authorization: Bearer <token>`; empty or malformed: 401
   `invalid_request`.
3. Verify the token. Failure: 401 `invalid_token`. A token with a bad
   signature or unparseable contents is counted by `InvalidAPIKeyTracker`
   (SHA-256 prefix, as invalid API keys are), so a scanner is banned by the
   existing rules; an expired but genuine token is not counted, so a phone
   back from sleep is never banned.
4. Look up the endpoint in the scope map by `(request.url_rule.rule,
   request.method)`. Not mapped: 403 `insufficient_scope`, "Signed-in devices
   cannot use this part of the API. Use your API key for it." Mapped scope not
   in the token: 403 `insufficient_scope` with `scope="<needed>"`, for example
   "This device was not allowed to trade. Sign it out and sign it in again
   with Trading ticked."
5. The grant must be live: `device_grants` row by `did`, not revoked, owned by
   `sub`. Cached per process for 30 s in a `LockedTTLCache`, and the cache entry
   is dropped in-process at the moment of any sign-out, so a sign-out refuses
   the next REST request at once (Remote MCP leaves access tokens usable until
   they expire; devices do not). Revoked or missing: 401 `invalid_token`,
   "This device was signed out. Sign in again from the app."
6. Resolve the identity (below). No API key on the account: 403, "Create your
   API key on the API Key page; signed-in devices use it on the server."
7. Record `g.device` (grant id, client, scopes, jti) for audit, update the
   grant's last use (at most once a minute per grant), and for `write:orders`
   register an `after_request` audit entry.

Error bodies keep the API's shape and add the OAuth fields:
`{"status": "error", "message": "<sentence for a trader>", "error":
"invalid_token"}`, with `WWW-Authenticate: Bearer realm="openalgo",
error="..."` (RFC 6750 section 3).

The hook runs before an endpoint's own `@limiter.limit`, so verification
happens for requests the limiter would later refuse. It is cheap (one RS256
verification, then a cached lookup) and junk tokens feed the IP ban; the
endpoint's limit still applies to every request the gate lets through.

### Identity for the existing services

Every `/api/v1` service is written against the API key:
`get_auth_token_broker(api_key)`, `verify_api_key(api_key)`, order mode and
the Action Center by the key's user, analyzer logging. Rewriting about 70
endpoints and their services to take a user would be a large change on the
order path. Instead the gate substitutes the account's own API key into the
request, server-side, after the token has been verified and scope-checked:

- The key is read from `api_keys.api_key_encrypted` for `sub` and decrypted
  (`get_api_key_for_tradingview(user_id)`), once per request, never cached in
  plaintext and never logged.
- POST: the parsed JSON object gets `apikey` set, and the request's cached
  JSON is replaced (`request._cached_json = (data, data)`), so
  `request.json`, `request.get_json()` and `get_json(silent=True)` all return
  it. A body that is not a JSON object is 400 `invalid_request`.
- GET: `request.args` is replaced by a copy with `apikey` added.
- Nothing is written to the WSGI environ, so the traffic logger and security
  middleware (which run outside Flask) never see the key.

Consequences, all intended:

- Services, order mode (auto or semi-auto through the Action Center), analyzer
  mode, the sandbox, order logs (which already strip `apikey`) and broker
  dispatch behave for a device exactly as for the API key.
- Regenerating the API key does not sign devices out: the next request uses
  the new key. The API Key page says so and points to Connected devices.
- The device never sees the key. No `/api/v1` response echoes the `apikey`
  field (the services pop it before logging and build responses from broker
  data); a test sends a Bearer request to every mapped endpoint with a stub
  service layer and asserts the key's value appears in no response body.
- This relies on two Werkzeug 3.1 details (`_cached_json` and the
  `args` cached property). A contract test fails on a Werkzeug upgrade that
  changes either, before any trader does.

### Scope map

`utils/device_auth/api_scope_map.py` maps every registered `/api/v1`
method and path (77 pairs, the inventory in [../api/README.md](../api/README.md))
to a scope or to "not for devices". Anything not in the map is refused (deny
by default). A test walks the app's `url_map` and fails when a registered pair
is in neither list, so a new endpoint cannot ship without a decision; restx's
own routes (`/api/v1/swagger.json` and the root, if registered) are "not for
devices".

`write:orders` (18): the MCP map's write tools plus the GTT and strategy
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
| POST | `/api/v1/analyzer/toggle` (switches Live and Sandbox; MCP treats it as write) |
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
the broker), and an app uses it to test the connection whatever the trader
ticked.

Not for devices (16), refused whatever the token holds:

| Method | Path | Why |
|---|---|---|
| GET, POST | `/api/v1/telegram/config` | Bot administration |
| POST | `/api/v1/telegram/start` | Bot administration |
| POST | `/api/v1/telegram/stop` | Bot administration |
| POST | `/api/v1/telegram/webhook` | Telegram's own callback, authenticated by its secret header |
| GET | `/api/v1/telegram/users` | Bot administration |
| POST | `/api/v1/telegram/broadcast` | Bot administration |
| GET | `/api/v1/telegram/stats` | Bot administration |
| GET, POST | `/api/v1/telegram/preferences` | Bot administration |
| POST | `/api/v1/telegram/notify` | Sending alerts: a phone and a TV have notifications of their own, and the approval page would have to explain a fourth capability. MCP files these under `read:account`; a later version can map them if an app needs them |
| POST | `/api/v1/whatsapp/notify` | As above |
| POST | `/api/v1/slack/notify` | As above |
| POST | `/api/v1/discord/notify` | As above |
| GET | `/api/v1/chart` | Saved TradingView chart preferences: chart state, reserved for `read:charts` |
| POST | `/api/v1/chart` | Reserved for `write:charts` |

18 + 17 + 25 + 1 + 16 = 77.

## Token auth outside `/api/v1`

The checks above are one function, so other blueprints can opt in later
without rework:

```python
# utils/device_auth/guard.py
def authenticate_device_request(required_scope: str | None) -> DeviceIdentity:
    """Verify the request's Bearer device token for one scope.

    Raises DeviceAuthError(status, error, message, scope) on refusal.
    Steps 1 to 5 of the device path: switch, header, token, scope, live grant.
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
  precedence rule, the scope map and the API-key substitution. Nothing else in
  the gate is `/api/v1`-specific.
- A view opts in by replacing `@check_session_validity` with
  `@session_or_device("read:charts")` and reading the user through
  `current_username()` instead of `session["user"]`. The views of
  `blueprints/custom_indicators.py` (`/custom-indicators/index.json`,
  `/custom-indicators/<file>`) and the read views of `blueprints/openscript.py`
  (`/openscript/index.json`, `/openscript/<file>`, `/openscript/program/<file>`,
  `/openscript/instrument`) are the first expected users. OpenScript's POST
  and DELETE stay web-only: a saved script can trade when it runs, so writing
  one is not chart access.
- The proxy uses the same verifier (`tokens.verify_device_access_token`) and
  the same grant check, with its own action-to-scope table.

## WebSocket proxy

The proxy runs in its own process under gunicorn and Docker (a thread only on
the development server) and reaches the database through `DATABASE_URL`, as it
does for API keys today. It needs only the public keys in
`oauth_signing_keys`, never the private key.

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

The proxy verifies the token as the REST gate does (signature, `typ`, `iss`,
`aud`, `exp`), checks the grant in the database, takes the user from `sub` and
the broker from that user's `auth` row (`get_broker_name_for_user`), then runs
the same adapter create-or-reuse code as the API-key path, which is extracted
into one method both paths call. Failures are `AUTHENTICATION_ERROR` with a
sentence ("Your device's sign-in has lapsed. Refresh it and connect again.",
"This device was signed out. Sign in again from the app.", "Device sign-in is
turned off on this server."). Three failed authentications on one socket close
it.

### Scope per action

| Action | Needs |
|---|---|
| `authenticate`, `ping`, `get_broker_info`, `get_supported_brokers` | Any valid device token |
| `subscribe`, `unsubscribe`, `unsubscribe_all` | `read:market` |
| `subscribe_orders`, `unsubscribe_orders` | `read:account` |

A refused action answers `NOT_PERMITTED` with "This device was not given
market data access." (or account access). An action not in the table is
refused for device sockets, as on REST.

### Session lifetime against token expiry

A socket authenticated with a token lives no longer than the token unless the
device re-authenticates on the same socket:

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

- **At once:** a sign-out in the Flask process publishes `DEVICE_REVOKE` on the
  ZeroMQ bus through `SharedZmqPublisher` (the publisher cache invalidation
  already uses; it connects, the proxy's SUB binds, per the bus invariant)
  with `{"grant_id": ..., "user_id": ...}`. The proxy's listener handles the
  topic before market-data parsing and closes every socket of that grant with
  close code 4403 "device signed out". The app goes back to sign-in and does
  not retry.
- **Fallback:** ZeroMQ PUB/SUB can drop a message (a publisher that has just
  connected, a proxy restarting), so the same sweep reads the revocation state
  of every connected grant in one query and closes the revoked ones. A
  sign-out reaches the socket in under a second normally and within 15 s at
  worst.
- A broker re-login or the daily rollover closes device sockets with 1012 as
  it closes every socket today; the app re-authenticates with its token.

| Close code | Meaning for the app |
|---|---|
| 4401 | Authenticate again: no auth within the grace window (today's use) or the token lapsed. Refresh, reconnect |
| 4403 | This device was signed out. Back to sign-in; do not retry |
| 1012 | Broker credentials changed (today's use). Reconnect and authenticate |

The proxy keeps per-socket device state (grant id, scopes, expiry) in a dict
beside `user_mapping`, removed in `cleanup_client`; its database reads use
`utils.db_sessions.session_cleanup()` so no connection is held between
messages. It writes no audit file (two processes trimming one file would race);
it logs through `get_logger` and updates the grant's last use at most once a
minute.

## Connected devices page (`/devices`)

Registered three ways (CLAUDE.md "Adding a page"): `App.tsx` inside `Layout`,
`blueprints/react_app.py`, and a `profileMenuItems` entry "Connected devices"
after API Key. Added to `PRE_BROKER_PATHS`, so it opens before a broker login.

- One row per active device: device name; app (OpenAlgo Mobile, OpenAlgo TV);
  permissions as labels from the catalogue; signed in (date); last used
  (relative time, IP, "local network" or "internet", and whether by API, live
  feed or refresh); "Signs out on <date> if unused" (the current refresh
  token's expiry); and **Sign out**, which asks to confirm.
- **Sign out all devices** with a confirmation.
- Devices signed out in the last 30 days are listed below, greyed, with why:
  by you, password changed, used from two places, lapsed.
- A banner when the switch is off ("Device sign-in is turned off on this
  server. Set DEVICE_AUTH_ENABLED to True in .env and restart to use it.") and
  when no API key exists.
- No pending requests are shown (see the approval page rules).
- The API Key page gets one line: "Regenerating the key does not sign out your
  devices. Manage them under Connected devices."

## Revocation

| Trigger | Effect |
|---|---|
| Sign out (one device) on the page | Grant and all its refresh tokens revoked (`signed_out`), grant cache entry dropped, `DEVICE_REVOKE` published |
| Sign out all devices | The same for every grant |
| App's own sign-out (`/oauth/device/revoke`) | The same for that device (`device_signed_out`) |
| Refresh token reuse | The same for that device (`reuse_detected`) |
| Password change or reset (`change_password`, `change_password_api`, `reset_password`, `reset_password_email`) | Every device (`password_changed`); a password change is the trader's response to a suspected compromise |
| Logout, broker logout, daily rollover, API key regeneration, MCP kill switch | No effect on devices |
| `DEVICE_AUTH_ENABLED=False` | Tokens refused while off; grants kept |
| 30 days without a refresh | The device lapses; listed as "lapsed" |

## Rate limits

Per IP through the existing Flask-Limiter (`memory://`, moving window), plus
the per-request caps in the endpoints.

| Endpoint | Limit | Extra |
|---|---|---|
| `POST /oauth/device/code` | 10 per minute, 30 per hour | 20 pending per install, 3 per IP |
| `POST /oauth/device/token` | 60 per minute | `slow_down` per device code (polling at 5 s is 12 per minute) |
| `POST /oauth/device/revoke` | 20 per minute | |
| `GET /.well-known/openalgo-device` | 30 per minute | |
| `GET /devices/api/request` | 10 per minute, 50 per hour | Needs a sign-in |
| `POST /devices/api/request/approve`, `deny` | 10 per minute | Five wrong authenticator codes deny the request |
| `/devices/api/list`, sign-out routes | 30 per minute | |
| `/api/v1/*` with a token | The endpoint's existing limit | Junk tokens counted toward the IP ban |
| WebSocket authenticate | 3 failures per socket, then closed | |

## Audit logging

`log/device_auth.jsonl`, one JSON object per line, bounded like
`log/mcp.jsonl` (5000 lines kept once the file passes 2 MB, rewritten through a
temporary file), through a small shared helper `utils/jsonl_audit.py` with one
lock per file. Written only by the Flask process.

| Event | Fields (besides `ts`, `event`, `ip`) |
|---|---|
| `request.created` | `client_id`, `device_name`, `host`, `scopes_requested` |
| `request.approved` | `request_id`, `scopes`, `approved_by`, `totp` (true when a code was checked) |
| `request.denied` | `request_id`, `reason` (`trader`, `totp_failures`) |
| `token.issued` | `device_id`, `client_id`, `scopes`, `jti` |
| `token.refreshed` | `device_id`, `jti`, `grace` (true on the retry path) |
| `refresh.reuse_detected` | `device_id` |
| `device.signed_out` | `device_id`, `reason` |
| `api.write` | `device_id`, `jti`, `endpoint`, `status`, `params_hash` (SHA-256 prefix of the body without `apikey`), `duration_ms` |
| `api.refused` | `device_id` (when known), `endpoint`, `reason` (`scope`, `not_for_devices`, `signed_out`, `no_api_key`) |

Never logged anywhere: access tokens, refresh tokens, device codes, user codes,
authenticator codes, the API key, request bodies. Reads on `/api/v1` are not
logged per call; the grant's last-use columns record them. Each approval,
reuse detection and sign-out also writes a WARNING line, so it shows on
Diagnostics.

## Data model and migration

Three tables in `db/openalgo.db`, in `database/device_auth_db.py`: engine from
`database.engine_factory.create_db_engine()` (NullPool), the module's
`db_session` added to `utils/db_sessions` so `app.py`'s teardown and
`session_cleanup()` release it.

`device_authorizations` (pending sign-ins):

| Column | Type | Notes |
|---|---|---|
| `id` | Integer PK | |
| `device_code_digest` | String(64), unique | SHA-256 hex |
| `user_code_digest` | String(64), indexed | Partial unique index `WHERE status = 'pending'` |
| `client_id` | String(32) | |
| `device_name` | String(64) | |
| `requested_scopes`, `granted_scopes` | String(255) | Granted is null until approved |
| `status` | String(16) | `pending`, `approved`, `denied`, `consumed`, `expired` |
| `deny_reason` | String(32), null | |
| `interval_seconds` | Integer, default 5 | Grows on `slow_down` |
| `last_poll_at` | DateTime, null | |
| `request_ip`, `request_host`, `user_agent` | String(45), String(255), String(200) | |
| `totp_failures` | Integer, default 0 | |
| `approved_by`, `approver_ip` | String(255), String(45), null | |
| `created_at`, `expires_at`, `decided_at`, `consumed_at` | DateTime | |
| `grant_id` | Integer FK, null | Set when consumed |

`device_grants` (one per connected device):

| Column | Type | Notes |
|---|---|---|
| `id` | Integer PK | |
| `public_id` | String(32), unique | `did` claim and `device_id`; `secrets.token_urlsafe(16)` |
| `username` | String(255), indexed | |
| `client_id`, `device_name`, `scopes` | | |
| `created_at`, `approved_ip` | | |
| `last_used_at`, `last_used_ip`, `last_used_via` | | `api`, `ws`, `refresh` |
| `last_refresh_at`, `expires_at` | DateTime | `expires_at` mirrors the current refresh token's expiry |
| `revoked_at`, `revoke_reason` | DateTime, String(32), null; `revoked_at` indexed | |

`device_refresh_tokens`:

| Column | Type | Notes |
|---|---|---|
| `id` | Integer PK | |
| `grant_id` | Integer FK, indexed | |
| `token_digest` | String(64), unique | SHA-256 hex |
| `parent_id` | Integer FK, null | |
| `created_at`, `expires_at`, `used_at` | DateTime | |
| `revoked_at`, `revoke_reason` | DateTime, String(32), null | `rotated`, `superseded`, `grant_revoked` |

- **Migration:** `upgrade/migrate_device_auth.py` creates the three tables and
  their indexes, and `oauth_signing_keys` when an install never enabled Remote
  MCP (the device tokens need the key table; the private key is generated at
  first startup, not by the migration, because the migration may run as
  another user than the app). Idempotent (checks `sqlite_master` and `PRAGMA
  index_list`), `--status`, nothing to backfill, registered in `MIGRATIONS` and
  in `REQUIRED_MIGRATIONS` (without its tables every device sign-in fails).
  The app also creates the tables at startup (`init_db()`), as the
  password-reset grants do.
- **Retention:** at startup and on each new device sign-in request: requests
  older than a day are deleted; refresh-token rows whose grant was revoked or
  lapsed more than 30 days ago, and rotated rows older than 31 days, are
  deleted; grants revoked or lapsed more than 30 days ago are deleted. A
  device in daily use adds at most 96 refresh rows a day, all pruned after 31
  days.
- **Rotation of the pepper:** no column here is Fernet-encrypted (only
  digests), so neither rotation list (`env_check._migrate_fernet_db`,
  `upgrade/rotate_pepper.py`) changes. A pepper rotation re-encrypts the API
  key, which the gate decrypts per request, so devices keep working.

## Threat model

| Threat | Mitigation |
|---|---|
| **Device-code phishing**: an attacker starts a sign-in on their own device and sends the trader the code or the `verification_uri_complete` link, hoping it is approved | The page says the request's origin (IP, local network or internet, the address used, how long ago), the code to compare with the trader's own screen, and "never approve a code someone sent you"; codes live 10 minutes; trading additionally needs the authenticator code; every approval is audited, logged as a WARNING and listed on Connected devices with one-click sign-out. Open question 2 asks whether approvals should also be sent as an alert |
| **Brute force of user codes** | A code is accepted only on a signed-in session, so guessing one needs the trader's password first, and that attacker already owns the account. Still: 34.6 bits, 10-minute life, at most 20 pending, lookup limited to 10 per minute per IP. The device code (256 bits) is what the unauthenticated poller presents, and it cannot be guessed |
| **Stolen web session cookie** used to mint a 30-day device grant | Without the authenticator code it can grant only reading scopes; the grant appears on Connected devices; a password change signs every device out |
| **Stolen access token** | 15-minute life; scope-limited; refused on REST at the next request after a sign-out and closed on the WebSocket within a second (15 s at worst) |
| **Stolen refresh token** | Rotation with reuse detection: the next refresh by either party signs the device out for both; the 60 s retry grace delays detection by at most one access-token lifetime. The app keeps it in Android Keystore-backed storage |
| **Tokens on plain HTTP on the LAN** | Same exposure as the API key today, but bounded by lifetime, scope and revocation. The app refuses cleartext to public addresses (its own URL rules); the user guide recommends HTTPS |
| **Host header manipulation** | Links go back only to the requester; the `Host` is validated and never used for anything sent to a third party; forwarded headers are trusted only from a local proxy or with `TRUST_PROXY_HEADERS` |
| **MCP token used on the API, or a device token on `/mcp`** | Different `typ`, `iss` and `aud`; each verifier requires its own; tested both ways |
| **Session cookie on an HTTPS install over LAN HTTP** | Secure cookie not kept; the approval page detects it and tells the trader to use the domain address |
| **Device learns the API key** | Substitution happens server-side after verification; no response echoes `apikey`; a test asserts it across every mapped endpoint |
| **Flooding pending requests** | Per-IP limits and caps (20 per install, 3 per IP); approval needs a code, so a flood cannot be approved |
| **A device past its scopes** | Deny-by-default map on REST, an action table on the WebSocket, a completeness test on the map |
| **Single-user deployment** | The grant stores the approving username; the token's `sub` must match the grant; there is no way to approve for another user |
| **Clickjacking the approval page** | The global CSP's `frame-ancestors 'self'` applies; Approve is a POST with a CSRF token |

## Runtime constraints

- **Eventlet default, gthread opt-in, development server:** no `asyncio`, no
  real threads and no new executors in the Flask process. The gate's quiet
  path (no Bearer header) is one header read. Caches are `LockedTTLCache`;
  claims are compare-and-set `UPDATE`s, so two gthread threads polling or
  refreshing at once cannot both win. The audit helper's lock is a plain
  `threading.Lock` around file I/O, as `mcp.jsonl`'s is.
- **The proxy** stays unpatched asyncio in its own process; its database
  reads are short indexed queries made on the loop, as API-key verification is
  today, and the sweep is one query per 15 s.
- **ZeroMQ:** the revocation topic is published through the existing
  `SharedZmqPublisher` (connects; the proxy's SUB stays the single binder).
  Nothing binds, nothing changes `ZMQ_PORT`.
- **File descriptors:** one engine (NullPool), sessions released by teardown or
  `session_cleanup()`, no new sockets or threads. Run `fd-audit` on the change.

## Backwards compatibility

- Requests with an API key: unchanged byte for byte, including their errors.
- Requests without any API key: today a 400 validation error; with a Bearer
  header they may now succeed, or get 401 or 403 with OAuth error fields.
- WebSocket `api_key` authentication: unchanged; `access_token` is new.
- Remote MCP: routes, gate, tables, kill switch and tokens unchanged. Its
  signing key now also signs device tokens, and with MCP off the key is still
  created at startup.
- Database: three new tables (and `oauth_signing_keys` where missing). An older
  OpenAlgo ignores them; a downgrade leaves devices unable to sign in and the
  app falls back to the API key.
- Discovery 404 on an older server: the app keeps the API key path. The app's
  minimum server stays 2.0.3.0.

## What the mobile app needs from the server

1. `GET /.well-known/openalgo-device` at the address the trader entered.
   200 with `device_sign_in: true`: offer "Sign in with a code". 200 with
   `false`: say why (`turned_off`: "Device sign-in is turned off on this
   server"; `server_not_ready`) and offer the API key. 404 or HTML: an older
   server; offer the API key.
2. `device_authorization_endpoint`, `token_endpoint`, `revocation_endpoint`
   and `verification_uri` from discovery, never built by the app, so a reverse
   proxy path or port is respected.
3. `client_id=openalgo-mobile` (the TV app `openalgo-tv`), `scope`, and
   `device_name`.
4. The polling contract: wait `interval`, add 5 s on `slow_down`, stop on
   `access_denied` or `expired_token`, stop at `expires_in`.
5. `Authorization: Bearer <access_token>` on `/api/v1` with no `apikey`
   anywhere in the request; refresh single-flight at about 80 percent of
   `expires_in` or on a 401 `invalid_token`; on refresh `invalid_grant`, back
   to sign-in.
6. `websocket.url` and `websocket.reachable_from_network` from discovery as a
   hint next to its own URL rules; `{"action": "authenticate",
   "access_token": ...}`; re-authenticate on the open socket before
   `expires_at`; 4401 refresh and reconnect, 4403 back to sign-in.
7. `device_id` from the token response, to mark "this device" if a later
   version shows the device list in the app.
8. Sign-out calls `revocation_endpoint` with the refresh token.

## Follow-up: chart sync

A later feature syncs the `/trading` chart state (indicators and their
settings, layouts, drawings) across the web, the mobile app and the TV app, and
makes the trader's custom indicators (`strategies/indicators`, served by
`blueprints/custom_indicators.py`) and OpenScript studies and strategies
(`strategies/openscript`, `blueprints/openscript.py`) available on devices.
Today that state lives only in the browser's `localStorage`
(`frontend/src/lib/trading/terminal.ts`, a namespace per pane, through a
pluggable preferences storage). What it will need from this feature, all of
which this design provides or reserves:

- **Scopes:** `read:charts` and `write:charts`, reserved in the catalogue.
  Turning them on is setting `grantable=True`, adding them to the clients'
  defaults if wanted, and mapping endpoints. The approval page shows them as
  "Charts" and "Change charts" checkboxes from the catalogue; a device already
  signed in keeps its scopes (refresh cannot widen) and must be signed in
  again to get them.
- **Token auth for session routes:** `session_or_device(scope)` and
  `current_username()` for the custom-indicator views and the OpenScript read
  views, with no change to the gate. OpenScript writes stay web-only.
- **Existing `/api/v1/chart`:** today "not for devices"; the follow-up maps
  GET to `read:charts` and POST to `write:charts` in the scope map, or retires
  it in favour of the new store.
- **A server-side chart-state store and API** (new table and endpoints, owned
  by the follow-up), behind `session_or_device`, and a server-backed
  implementation of `terminal.ts`'s pluggable preferences storage for the web.
- **Change notification:** the web gets Socket.IO; devices would need a
  WebSocket proxy topic (for example `chart_state_changed`, `read:charts` in
  the proxy's action table) published through the same ZeroMQ path as
  `DEVICE_REVOKE`.
- **Audit:** chart writes would be audited like `api.write`, with their own
  event name.
- **Not provided here:** conflict resolution between devices, the storage
  format, and how a device runs a JavaScript chart indicator module.

## Ownership

| Area | Source |
|---|---|
| Switch, readiness | `utils/device_auth/__init__.py` |
| Clients and scope catalogue | `utils/device_auth/clients.py`, `utils/device_auth/scopes.py` |
| Codes, digests | `utils/device_auth/codes.py` |
| Access tokens | `utils/device_auth/tokens.py` (keys from `utils/oauth_keys.py`) |
| Grants, refresh rotation, sign-out | `services/device_auth_service.py` |
| Persistence | `database/device_auth_db.py` |
| Device-facing URLs | `utils/device_auth/public_base.py` |
| Bearer check, opt-in decorator | `utils/device_auth/guard.py` |
| `/api/v1` gate and scope map | `utils/device_auth/api_gate.py`, `utils/device_auth/api_scope_map.py` |
| Revocation over ZeroMQ | `utils/device_auth/revocation_bus.py` |
| Audit | `utils/jsonl_audit.py`, `utils/device_auth/audit.py` |
| Machine endpoints, discovery | `blueprints/device_oauth.py` |
| Session API | `blueprints/devices.py` |
| WebSocket | `websocket_proxy/device_auth.py`, `websocket_proxy/server.py` |
| Startup, registration | `app.py` |
| Migration | `upgrade/migrate_device_auth.py` |
| Pages | `frontend/src/pages/DeviceApprove.tsx`, `frontend/src/pages/ConnectedDevices.tsx` |

## Open questions for the owner

1. Trading always asks for the authenticator code at approval, even when the
   Profile 2FA switches are off (Remote MCP asks only when "require for MCP" is
   on). Keep it unconditional?
2. Should every new device sign-in also be sent as an alert on the channels the
   trader set up (Telegram, WhatsApp, Slack, Discord), as a new "Device
   sign-ins" group on `/alerts`? This design writes the audit entry and a
   WARNING line only.
