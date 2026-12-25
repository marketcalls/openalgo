# OpenAlgo API Documentation

This directory documents the registered OpenAlgo v1 REST API and the separate WebSocket protocol. The source of truth for REST registration is `restx_api/__init__.py`; request validation is defined in `restx_api/schemas.py`, `restx_api/data_schemas.py`, `restx_api/account_schema.py`, and `restx_api/strategy_schema.py`.

## Base URLs

```text
REST API:  http://127.0.0.1:5000/api/v1
WebSocket: ws://127.0.0.1:8765
```

Replace the local host with the configured HTTPS/WSS domain in a remote deployment.

## Authentication

Most POST endpoints accept the OpenAlgo API key as `apikey` in a JSON object. GET endpoints accept it as the `apikey` query parameter. Telegram and WhatsApp management endpoints, and the Slack and Discord notify endpoints, may also accept `X-API-KEY`; the Telegram webhook authenticates with `X-Telegram-Bot-Api-Secret-Token` instead of an OpenAlgo key.

```json
{
  "apikey": "<your_app_apikey>"
}
```

Never put broker credentials or broker access tokens in these requests. The OpenAlgo API key resolves the active broker session server-side.

### Signed-in devices (Bearer token)

The OpenAlgo mobile and TV apps sign in with a short code instead of the API key ([device sign-in](../userguide/device-sign-in.md); design in [prd/device-auth.md](../prd/device-auth.md)). Device sign-in is off until the admin turns it on in Admin, Device sign-in (`/admin/device-sign-in`); the change applies at once, with no restart and nothing in `.env`. A signed-in device sends its access token in the `Authorization` header and no API key:

```http
POST /api/v1/quotes
Authorization: Bearer <access_token>
Content-Type: application/json

{"symbol": "SBIN", "exchange": "NSE"}
```

**Which way a request is read.** A request that carries an API key anywhere (`apikey` in the JSON body, `apikey` as a query parameter, or an `X-API-KEY` header) is handled exactly as before, and a Bearer header next to the key is ignored, never verified. So TradingView, Amibroker, ChartInk, Excel, Python scripts and a Flow HTTP node see no change. Only a request with a Bearer header and no API key is checked as a device's. The token is read from the header only: an `access_token` in a query string or a body is never read.

**What the server does with it.** It verifies the token, checks that the device was given the endpoint's permission and is still signed in, then puts the account's own API key into the request on the server. Every service, order mode, analyzer mode, the sandbox and the order logs behave for a device exactly as for the API key, and the device never sees the key. A body that is not a JSON object is refused with 400 `invalid_request`.

**Errors** keep the API's shape and add the OAuth `error` field, with `WWW-Authenticate: Bearer realm="openalgo", error="..."` (RFC 6750):

```json
{"status": "error", "message": "This device was signed out. Sign in again from the app.", "error": "invalid_token"}
```

| Status | `error` | When |
|---|---|---|
| 401 | `invalid_request` | The Bearer header is empty or malformed |
| 401 | `invalid_token` | Device sign-in is turned off or not ready on this server; the token is not valid or has expired (the app refreshes it); the device was signed out |
| 403 | `insufficient_scope` | The device was not given this endpoint's permission (the `scope` in `WWW-Authenticate` names it); the endpoint is not for devices; Trading from devices is turned off; the account has no API key |
| 400 | `invalid_request` | A device's body is not a JSON object |

**Permissions (scope map).** Every one of the 84 method/path pairs below is mapped, and anything not mapped is refused: Trading (`write:orders`) 17, Account (`read:account`) 17, Market data (`read:market`) 25, any granted permission 1 (`POST /api/v1/ping`), and 24 not for devices whatever the token holds (`POST /api/v1/analyzer/toggle`, the Telegram bot's own endpoints, the four notify endpoints, the Historify endpoints and `/api/v1/chart`). The full table is in [Scope map](../prd/device-auth.md#scope-map); the code is `utils/device_auth/api_scope_map.py`.

**The daily 03:00 logout never signs a device out.** After it, a device's call answers exactly as the same call with the API key does (for example `403` "Invalid openalgo apikey" while the broker is logged out) until the broker is logged in again on the OpenAlgo web; the device needs no new approval. A password change, Sign out on the Connected devices page and a pepper rotation do sign devices out.

**Signing in** uses four endpoints outside `/api/v1`, all form-encoded (RFC 8628 and RFC 6749) and answered with `Cache-Control: no-store`:

| Method | Path | Purpose |
|---|---|---|
| GET | `/.well-known/openalgo-device` | Discovery: whether device sign-in is on, and every URL an app needs, built from the address it used |
| POST | `/oauth/device/code` | Start a sign-in: a device code to poll with and a user code to show |
| POST | `/oauth/device/token` | The device-code grant (polled every `interval` seconds) and the refresh grant |
| POST | `/oauth/device/revoke` | The app's own Sign out (RFC 7009) |

An access token lasts 15 minutes (900 s) and is renewed with the refresh token, which rotates on every use and lapses after 30 days without one. A device given Trading must be approved again 90 days after its approval.

### Chart sync for signed-in devices

The chart setup the web saves on `/trading` (studies and their settings, chart settings, drawings, and the OpenScript studies they use) is read by a device given Charts (`read:charts`), with the same Bearer header, from three endpoints outside `/api/v1`. Discovery's `chart_sync` block carries their URLs, built from the address the device used, so an app never builds the paths itself. Saving is the web's alone: nothing a device does is written back. Design: [Device read API](../prd/chart-sync.md#device-read-api).

| Method | Path | Who | Purpose |
|---|---|---|---|
| GET | `/chart-sync/api/state?v=1&budget=<bytes>` | The signed-in web session, or a device with Charts | The chart setup and its module manifest, with an ETag. `If-None-Match` answers 304, `Accept-Encoding: gzip` compresses a reply of 1 KiB or more. `v` is the highest version the app reads (1 when absent; anything but a positive integer is a 400). `budget` bounds the drawings sent (default 1,200,000, at most 8,388,608) ([details](../prd/chart-sync.md#get-chart-syncapistate)) |
| GET | `/chart-sync/api/modules/<sha256>` | The signed-in web session, or a device with Charts | One file by the SHA-256 the manifest listed: an OpenScript source as `text/plain`, cached as immutable. A changed or unknown hash is a JSON 404 ([details](../prd/chart-sync.md#get-chart-syncapimodulessha256)) |
| GET | `/chart-sync/api/instrument?symbol=<symbol>&exchange=<exchange>` | A device with Charts only (a request without a Bearer header is a 401) | The instrument facts an OpenScript study reads, the same as the web's `/openscript/instrument` ([details](../prd/chart-sync.md#instrument-facts)) |
| PUT | `/chart-sync/api/state` | The signed-in web session with its CSRF token, never a device | The web's save |
| GET | `/chart-sync/api/summary` | The signed-in web session, never a device | The web's own bookkeeping, including whether a device reads charts |

- **No custom JavaScript indicator reaches a device in this release** (OpenAlgo 2.0.3.7). A device's manifest lists none: each is under `skipped` with `reason: "not_on_devices"`, and asking for one by its hash is a JSON 404 with the same reason. The web session gets the full listing.
- **A device never receives a key or a token.** Every reply is searched for each credential the server holds before it leaves, and a file holding one is never listed. While those credentials cannot be read, every read answers 503 with `reason: "check_unavailable"` and serves nothing.
- **Refusals.** A token without Charts is 403 `insufficient_scope` with `scope="read:charts"` in `WWW-Authenticate`; a signed-out device, a bad token and a Remote MCP access token are 401; a Bearer header is decided by the token alone, even next to a signed-in session. The API key is not accepted on these endpoints, in a query, a body or a header (401).
- **Rate limits**, per device (per account for the web): state 60, modules 300 and instrument 120 requests a minute, each answered over the limit with a JSON 429.
- A device approved before Charts could be given, or with Charts unticked, signs in again to get it: a refresh never adds a permission.

## Registered REST Inventory

The current v1 surface contains **84 method/path pairs**. A resource with both GET and POST counts as two endpoints.

### Order Management

| Method | Path | Documentation |
|---|---|---|
| POST | `/placeorder` | [Place order](./order-management/placeorder.md) |
| POST | `/placesmartorder` | [Place smart order](./order-management/placesmartorder.md) |
| POST | `/optionsorder` | [Options order](./order-management/optionsorder.md) |
| POST | `/optionsmultiorder` | [Options multi-order](./order-management/optionsmultiorder.md) |
| POST | `/basketorder` | [Basket order](./order-management/basketorder.md) |
| POST | `/splitorder` | [Split order](./order-management/splitorder.md) |
| POST | `/modifyorder` | [Modify order](./order-management/modifyorder.md) |
| POST | `/cancelorder` | [Cancel order](./order-management/cancelorder.md) |
| POST | `/cancelallorder` | [Cancel all orders](./order-management/cancelallorder.md) |
| POST | `/closeposition` | [Close positions](./order-management/closeposition.md) |
| POST | `/placegttorder` | [Place GTT](./order-management/placegttorder.md) |
| POST | `/modifygttorder` | [Modify GTT](./order-management/modifygttorder.md) |
| POST | `/cancelgttorder` | [Cancel GTT](./order-management/cancelgttorder.md) |
| POST | `/gttorderbook` | [GTT order book](./order-management/gttorderbook.md) |

### Order And Account Information

| Method | Path | Documentation |
|---|---|---|
| POST | `/orderstatus` | [Order status](./order-information/orderstatus.md) |
| POST | `/openposition` | [Open position](./order-information/openposition.md) |
| POST | `/funds` | [Funds](./account-services/funds.md) |
| POST | `/margin` | [Margin](./account-services/margin.md) |
| POST | `/charges` | [Charges](./account-services/charges.md) |
| POST | `/orderbook` | [Order book](./account-services/orderbook.md) |
| POST | `/tradebook` | [Trade book](./account-services/tradebook.md) |
| POST | `/positionbook` | [Position book](./account-services/positionbook.md) |
| POST | `/holdings` | [Holdings](./account-services/holdings.md) |

### Market Data And Symbols

| Method | Path | Documentation |
|---|---|---|
| POST | `/quotes` | [Quote](./market-data/quotes.md) |
| POST | `/multiquotes` | [Multiple quotes](./market-data/multiquotes.md) |
| POST | `/depth` | [Market depth](./market-data/depth.md) |
| POST | `/history` | [Historical candles](./market-data/history.md) |
| POST | `/intervals` | [Supported intervals](./market-data/intervals.md) |
| GET | `/ticker/<string:symbol>` | [Ticker-compatible history](./market-data/ticker.md) |
| POST | `/symbol` | [Symbol information](./symbol-services/symbol.md) |
| POST | `/search` | [Symbol search](./symbol-services/search.md) |
| POST | `/expiry` | [Expiry dates](./symbol-services/expiry.md) |
| GET | `/instruments` | [Instrument master](./symbol-services/instruments.md) |

### Historify

| Method | Path | Description |
|---|---|---|
| POST | `/historify/watchlist/add` | [Watchlist add](./historify.md) |
| POST | `/historify/watchlist/bulk` | [Watchlist bulk](./historify.md) |
| POST | `/historify/watchlist/list` | [Watchlist list](./historify.md) |
| POST | `/historify/watchlist/remove` | [Watchlist remove](./historify.md) |
| POST | `/historify/download` | [Download watchlist](./historify.md) |
| POST | `/historify/jobs/status` | [Job status](./historify.md) |
| POST | `/historify/schedules/create` | [Create schedule](./historify.md) |

### Options Analytics

| Method | Path | Documentation |
|---|---|---|
| POST | `/optionsymbol` | [Resolve option symbol](./options-services/optionsymbol.md) |
| POST | `/optionchain` | [Option chain](./options-services/optionchain.md) |
| POST | `/syntheticfuture` | [Synthetic future](./options-services/syntheticfuture.md) |
| POST | `/optiongreeks` | [Option Greeks](./options-services/optiongreeks.md) |
| POST | `/multioptiongreeks` | [Batch option Greeks](./options-services/multioptiongreeks.md) |

### Portfolio, SIP, And Sector Analysis

These endpoints analyze historical prices and current holdings; they do not place orders.

| Method | Path | Documentation |
|---|---|---|
| GET | `/portfolio/benchmarks` | [Portfolio analysis](./analytics-services/portfolio.md) |
| POST | `/portfolio/backtest` | [Portfolio analysis](./analytics-services/portfolio.md) |
| POST | `/portfolio/tearsheet` | [Portfolio analysis](./analytics-services/portfolio.md) |
| POST | `/portfolio/holdings` | [Portfolio analysis](./analytics-services/portfolio.md) |
| GET | `/sip/frequencies` | [SIP backtester](./analytics-services/sip.md) |
| POST | `/sip/backtest` | [SIP backtester](./analytics-services/sip.md) |
| GET | `/sectorrotation/options` | [Sector rotation](./analytics-services/sectorrotation.md) |
| POST | `/sectorrotation` | [Sector rotation](./analytics-services/sectorrotation.md) |

The SIP frequency and sector-rotation option lists need no API key. All analysis requests verify the key even when reading local Historify data; `source="api"` additionally needs a broker session. Portfolio holdings analysis always requires a broker session.

### Calendar, Analyzer, And Preferences

| Method | Path | Documentation |
|---|---|---|
| POST | `/market/holidays` | [Market holidays](./market-calendar/holidays.md) |
| POST | `/market/timings` | [Market timings](./market-calendar/timings.md) |
| POST | `/analyzer` | [Analyzer status](./analyzer-services/analyzerstatus.md) |
| POST | `/analyzer/toggle` | [Toggle analyzer mode](./analyzer-services/analyzertoggle.md) |
| POST | `/pnl/symbols` | [Sandbox P&L by symbol](./analyzer-services/pnlsymbols.md) |
| GET | `/chart` | [Read chart preferences](./chart-services/chart.md) |
| POST | `/chart` | [Update chart preferences](./chart-services/chart.md) |
| POST | `/ping` | [Authenticated ping](./utility-services/ping.md) |

There is no public `/api/v1/checkholiday` endpoint. Use `/market/timings` for a date; its response identifies holiday/closed sessions through the returned market schedule.

### Strategy Module

Multi-leg options strategies with end-to-end risk management, plus a signal-driven mode for TradingView alerts. Lifecycle and reads only: nothing here can create a strategy, edit its configuration, enable live trading, rotate a webhook token, or delete anything. See the [strategy module API](./strategy-services/README.md) for the shared conventions and vocabularies.

| Method | Path | Documentation |
|---|---|---|
| POST | `/strategy/list` | [List strategies](./strategy-services/list.md) |
| POST | `/strategy/status` | [Strategy status](./strategy-services/status.md) |
| POST | `/strategy/start` | [Start a run](./strategy-services/start.md) |
| POST | `/strategy/stop` | [Stop the current run](./strategy-services/stop.md) |
| POST | `/strategy/close_all` | [Close every leg](./strategy-services/close_all.md) |
| POST | `/strategy/close_leg` | [Close one leg](./strategy-services/close_leg.md) |
| POST | `/strategy/runs` | [Run history](./strategy-services/runs.md) |
| POST | `/strategy/orders` | [Order history](./strategy-services/orders.md) |
| POST | `/strategy/events` | [Risk-event audit trail](./strategy-services/events.md) |

`mode` is required on `/strategy/start` and is never defaulted; omitting it is a 400, not a live order. Live trading is opt-in per strategy, and a strategy that is not yours returns 404 rather than 403.

The module also exposes a public webhook at `POST /strategy/webhook/<token>`, which is **not** under `/api/v1` and takes no `apikey`: the URL token identifies the strategy. It is documented on the [webhook page](./strategy-services/webhook.md) and is not counted in the v1 inventory above.

### Messaging

| Method | Path | Documentation |
|---|---|---|
| GET, POST | `/telegram/config` | [Telegram REST surface](./telegram-services/README.md) |
| POST | `/telegram/start` | [Telegram REST surface](./telegram-services/README.md) |
| POST | `/telegram/stop` | [Telegram REST surface](./telegram-services/README.md) |
| POST | `/telegram/webhook` | [Telegram REST surface](./telegram-services/README.md) |
| GET | `/telegram/users` | [Telegram REST surface](./telegram-services/README.md) |
| POST | `/telegram/broadcast` | [Telegram REST surface](./telegram-services/README.md) |
| POST | `/telegram/notify` | [Telegram REST surface](./telegram-services/README.md) |
| GET | `/telegram/stats` | [Telegram REST surface](./telegram-services/README.md) |
| GET, POST | `/telegram/preferences` | [Telegram REST surface](./telegram-services/README.md) |
| POST | `/whatsapp/notify` | [WhatsApp notification](./whatsapp-services/notify.md) |
| POST | `/slack/notify` | [Slack notification](./slack-services/notify.md) |
| POST | `/discord/notify` | [Discord notification](./discord-services/notify.md) |

The Telegram resource contributes 11 method/path pairs. Its webhook acknowledges validated updates but does not yet dispatch them, and the REST broadcast handler currently returns zero delivery counts. Those limitations are documented on the Telegram page.

The four `notify` endpoints post a message you write. Each refuses with HTTP 409 when its channel cannot send, and each names the missing step:

| Endpoint | Refused while |
|---|---|
| `/telegram/notify` | The Telegram bot is stopped |
| `/whatsapp/notify` | No WhatsApp device is paired and connected |
| `/slack/notify` | Slack is switched off on `/alerts`, or no Slack webhook is saved |
| `/discord/notify` | Discord is switched off on `/alerts`, or no Discord webhook is saved |

The **Alerts** page (`/alerts`) switches each channel on or off and chooses which order events it hears about. That switch applies to `notify` for Slack and Discord only. For Telegram and WhatsApp it, and the event groups for every channel, govern the automatic order alerts, which need no API call.

## WebSocket Protocol

WebSocket streaming is not mounted below `/api/v1`. Clients connect to the proxy on port `8765`, authenticate, and send action messages. A signed-in device authenticates with `{"action": "authenticate", "access_token": "<token>"}` instead of the API key; see [the WebSocket format](../prompt/websockets-format.md#signed-in-devices).

| Mode | Documentation |
|---|---|
| LTP | [LTP subscription](./websocket-streaming/ltp.md) |
| Quote | [Quote subscription](./websocket-streaming/quote.md) |
| Depth | [Depth subscription](./websocket-streaming/depth.md) |
| Order Updates | [Order-update stream](./websocket-streaming/order-updates.md) |

Supported actions are `authenticate`, `subscribe`, `unsubscribe`, `unsubscribe_all`, `subscribe_orders`, `unsubscribe_orders`, `get_broker_info`, `get_supported_brokers`, and `ping`.

## Order Constants

### Exchanges

`NSE`, `BSE`, `NFO`, `BFO`, `CDS`, `BCD`, `MCX`, `NCDEX`, `NCO`, `NSE_INDEX`, `BSE_INDEX`, `MCX_INDEX`, `GLOBAL_INDEX`, and `CRYPTO` are recognized by the shared validation constants. Broker capability metadata determines which subset is usable for the active broker.

### Products And Price Types

| Kind | Values |
|---|---|
| Product | `MIS`, `CNC`, `NRML` |
| Price type | `MARKET`, `LIMIT`, `SL`, `SL-M` |
| Action | `BUY`, `SELL` (lowercase is normalized by order schemas) |

Regular order, smart-order, basket, split, and modify schemas accept numeric quantities. Fractional quantities are allowed only for `CRYPTO`; non-crypto quantities must be whole numbers. Options order quantities remain positive integers.

## Response And Status Conventions

Most JSON resources return `status: "success"` or `status: "error"`, but broker payloads are normalized only at the wrapper level and some resources intentionally return CSV, plain text, or an empty webhook acknowledgement. Treat each endpoint page as authoritative for its payload.

Common status codes are:

| Code | Meaning |
|---|---|
| 200 | Request handled successfully |
| 400 | Invalid JSON, schema validation failure, unsupported mode, or invalid request state |
| 401 | Missing or invalid authentication on endpoints that use 401; a signed-in device's token that is invalid, expired or signed out (`invalid_token`) |
| 403 | Invalid API key or operation blocked by mode/policy; a device without this endpoint's permission (`insufficient_scope`) |
| 404 | Broker module, symbol, order, or linked messaging user not found |
| 422 | Historical data or analysis inputs cannot support the requested calculation |
| 429 | Request rate limit, or a broker-queue/guard refusal before sending |
| 500 | Unhandled internal or broker error |
| 502 | Place/smart order may have been sent but its broker response was lost; reconcile before retrying |
| 501 | Active broker does not support the operation (for example live GTT) |
| 503 | The account's order mode (Auto or Semi-Auto) could not be read; nothing was sent or queued |

### Order outcomes and retries

A successful placement acknowledgement is not proof of a fill. Check the order book/status and trade book or order-update stream for execution. A transport failure after a write may mean the broker accepted the order: `/placeorder` and `/placesmartorder` return `502` with a message asking you to check the order book when the shared transport detects a lost response. Do not automatically resend that order. Basket and split calls report that message on the affected child result; inspect every child even when the batch request itself returns `200`.

An order mode that cannot be read is refused before anything happens. Every order placement, modify, cancel, cancel-all, close-position and GTT request, and `/analyzer/toggle`, first reads whether the account is in Auto or Semi-Auto mode (in analyzer mode the modify, cancel and close requests skip that read). When the read fails, or the stored mode is neither, the request returns `503` with "OpenAlgo could not read whether this account needs your approval for orders, so nothing was sent. Try again in a moment." Nothing was sent to the broker or queued in the Action Center, so sending it again is safe.

A gthread broker queue refusal is different: the request was refused before sending and returns `429`. The same status can also originate from a rate limiter or broker, so use the response message and endpoint context. No blanket retry guarantee or universal idempotency key is provided by this API.

## Rate Limits

Defaults from `.sample.env` are `API_RATE_LIMIT="50 per second"`, `ORDER_RATE_LIMIT="10 per second"`, and `SMART_ORDER_RATE_LIMIT="10 per second"`. Some messaging endpoints use their own limiter. All values are deployment configuration and may contain compound semicolon-separated limits. See [rate limiting](./rate-limiting.md).

## Client Libraries

The Python client is available as `openalgo` and is pinned by this application at `2.0.5` (see `pyproject.toml`). Go and Node.js examples in `examples/` demonstrate direct REST integration; they are not declared here as separately versioned official SDK releases.
