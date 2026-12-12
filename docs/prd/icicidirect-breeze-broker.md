# PRD: ICICI Direct (Breeze API) broker

Status: Phase 1 built on the working tree (not committed). Section 13 records what was built, where it departs from section 11, and the items that need a decision or a live probe before release.
Owner: personal fork (openalgo-web).
Sources read for this PRD:

- ICICI Direct Breeze API reference: https://api.icicidirect.com/breezeapi/documents/index.html#introduction (read on 9 Dec 2026)
- Official SDK `breeze-connect` 1.0.69 from PyPI (`breeze_connect/breeze_connect.py`, `config.py`): used to confirm request signing, session exchange, body serialisation and the instrument master layout. The docs omit some of these details.
- Public security master `https://directlink.icicidirect.com/MotherAppMaster/SecurityMaster.zip` (downloaded once to inspect columns, not committed).
- Repository history: an earlier `broker/icici/` plugin existed and was removed in commit `bded0869d` (9 May 2025, "removing icici plugin and references"). Its `api/`, `mapping/` and `database/` modules are historical reference only; the current plugin contracts differ, so nothing is copied from it.

---

## 1. Problem

A trader on this fork cannot route orders or read positions through ICICI Direct. The Breeze API is ICICI Direct's developer API for their retail clients. OpenAlgo has no working plugin for it, so ICICI Direct accounts cannot appear on Select Broker, cannot sign in, and cannot be used by strategies, Flow, the scalping terminal or the REST API.

Remnants of the removed plugin still exist: `blueprints/brlogin.py` has a dead `elif broker == "icici":` branch that reads an `apisession` query parameter and calls an `auth_function` that no longer exists. This PRD replaces that branch; it does not extend it.

## 2. Goals

1. An ICICI Direct trader can save the Breeze AppKey and secret, sign in once a day through ICICI's login page, and see the broker as connected on Select Broker.
2. Live equity (NSE) and F&O (NFO) orders can be placed, modified, cancelled and squared off through the common `/api/v1/` contract, under the same invariants as every other broker (orders decided under lock, fail-closed reads, static IP handled by the broker, no market orders).
3. Order book, trade book, positions, holdings, funds and quotes read through the common contract and are normalised like every other broker.
4. Historical candles for NSE and NFO through the common history contract, within the documented rate limits.
5. The instrument master (`SymToken`) reproduces the OpenAlgo symbol format and passes the Nifty 500 check.
6. Sandbox mode (analyzer) works for ICICI Direct without any change, because it never reaches the broker.

## 3. Non-goals (this PRD)

- BSE and MCX. The Breeze docs state that securities listed on BSE and MCX are not available on the Breeze API.
- Margin and Option Plus orders. The docs prohibit placing, modifying or cancelling them through Breeze.
- A broker-side sandbox. The Breeze docs describe no sandbox environment. Simulation is OpenAlgo's Sandbox (analyzer mode).
- MTF and BTST product types, unless the answers to section 11 ask for them.
- Changes to `restx_api/`, the shared order services or the risk core. Broker-specific behaviour stays inside `broker/icicidirect/`.

## 4. Users and scenarios

- **Trader with an ICICI Direct account and a registered static IP.** Signs in from Broker Configuration / Select Broker, places a limit order from the Orders page, sees it in the order book, and squares off at day end.
- **Trader who has not registered a static IP yet.** Must be told, in plain language, that orders are refused by ICICI Direct until a static IP is registered, and where to do it. OpenAlgo must not show a status code.
- **Strategy running on Live with ICICI Direct.** Stops, targets and trails come from `services/risk/`; the broker plugin only translates orders.
- **Trader who sends a market order** (through the UI, a webhook or the API). The order must be refused before anything is sent, with the next step named (use a limit order), unless section 11 says otherwise.

## 5. What the Breeze API requires (facts from the docs and the SDK)

### 5.1 Authentication and session

| Fact | Source | Consequence for OpenAlgo |
| --- | --- | --- |
| The AppKey is the app's identity; the secret key signs every request. | Docs, "Checksum Computation & Login" | Two credentials, stored like Upstox: `BROKER_API_KEY` = AppKey, `BROKER_API_SECRET` = secret key. |
| The app registers a redirect URL. The docs show `https://127.0.0.1` in the example. | Docs, "Registration" | The redirect URL the trader registers decides how OpenAlgo receives the login answer (question 6). |
| Login starts at `https://api.icicidirect.com/apiuser/login?api_key=<URL-encoded AppKey>`. | Docs, "Login" | `utils/broker_login.login_url` builds this address. |
| After login the address bar carries `API_Session`. The SDK and the removed plugin read it as the `apisession` query parameter. | Docs; SDK; removed `brlogin.py` branch | The callback reads `apisession` and tolerates `API_Session` casing. Verify against a real login (question 6). |
| `API_Session` is exchanged with `GET customerdetails`, body `{"SessionToken": API_Session, "AppKey": AppKey}`. The response's `Success.session_token` is base64 of `user_id:session_key`. | Docs; SDK `api_util` | The stored token is that base64 string. Each request sends it as `X-SessionToken`, and the `user_id` is decoded for the websocket later. |
| Every request carries `X-AppKey`, `X-SessionToken`, `X-Timestamp` (UTC, ISO 8601, zero milliseconds, `...000Z`) and `X-Checksum: token <sha256>` where the digest is over `timestamp + body + secret_key`. | Docs, "Request Headers" | The body string that is hashed must be the exact string that is sent. Serialise once with `json.dumps(body, separators=(",", ":"))`. |
| A request is honoured only if the server and client timestamps are within 60 seconds. | Docs | Clock skew on the VPS is a trader-visible failure; the message must name the clock, not a status code. |
| Session lifetime is not stated in the docs. | Docs (absent) | Default to the standard daily rollover (question 8). Verify on a real account. |

### 5.2 Transport quirks

- **Bodies on GET and DELETE.** Most reads and the order-detail, cancel and position calls send a JSON body with GET or DELETE, not query parameters. The historical v2 endpoint is the exception and takes query parameters. The shared `utils/httpx_client` must send a body on GET and DELETE; this is verified in the first implementation step, not assumed.
- **Two hosts.** `https://api.icicidirect.com/breezeapi/api/v1/` for most calls; `https://breezeapi.icicidirect.com/api/v2/` for `historicalcharts` (v2). Streaming uses `livefeeds.icicidirect.com` (orders) and `livestream.icicidirect.com` (ticks), phase 2.
- **Error bodies.** Errors carry `Status` and `Error` (for example `Invalid session.`, `Public Key does not exist.`, `Resource not available.`). The SDK maps these to: session wrong, app key wrong, session expired. OpenAlgo maps the same three to trader sentences.

### 5.3 Limits and regulatory rules (from the docs)

| Rule | Value | Consequence |
| --- | --- | --- |
| REST rate limit | 100 calls per minute and 5,000 per day | Quotes and history need a pacer and a daily budget. The instrument master is downloaded once a day, not per request. |
| Combined order rate | 10 per second across placement, cancellation, modification and square-off | An order-class pacer (`check_queue_wait(kind="order")`) refuses instead of sleeping under gthread. |
| Static IP | Orders only from the IP registered with ICICI Direct; the primary or secondary IP can be changed once per week | Trader-visible refusal text must say so. The plugin cannot fix it. |
| Keys per account | One API key for an unregistered algo (Breeze API) | OpenAlgo must not assume several keys for one account. |
| Market orders | Not permitted through Breeze | `MARKET` is refused or emulated (question 3). |
| Margin and Option Plus orders | Not placeable, modifiable or cancellable through Breeze | Not exposed by the plugin. |
| `user_remark` | No spaces and no special characters | The order's remark is sanitised or dropped before sending. |
| `validity_date` | No effect on execution | Accepted and dropped, never sent as if it mattered. |
| Exchanges | NSE and NFO (BSE and MCX are not available) | `plugin.json` lists `NSE`, `NFO` (plus `NSE_INDEX` for index quotes if the master provides it). Anything else is refused before a payload is built. |

### 5.4 Order API (summary of the docs)

| Operation | Method and path | Key fields |
| --- | --- | --- |
| Place | `POST /api/v1/order` | `stock_code`, `exchange_code` (NSE, NFO), `product` (cash, btst, futures, options), `action` (buy, sell), `order_type` (limit, stoploss), `quantity` (string), `price` (string), `validity` (day, ioc), `expiry_date` (ISO 8601, required for F&O), `right` (call, put, others), `strike_price` (string), `stoploss`, `disclosed_quantity`, `user_remark`. Response: `Success.order_id`. |
| Order detail | `GET /api/v1/order` (body) | `exchange_code`, `order_id`. |
| Order list | `GET /api/v1/order` (body) | `exchange_code`, `from_date`, `to_date` (window at most 10 days). |
| Cancel | `DELETE /api/v1/order` (body) | `order_id`, `exchange_code`. |
| Modify | `PUT /api/v1/order` (body) | `order_id`, `exchange_code`, `quantity`, `price`, `order_type`, `validity`, `expiry_date`, `right`, `strike_price`. |
| Square-off | `POST /api/v1/squareoff` | `stock_code`, `exchange_code`, `quantity`, `action`, `product_type`, `expiry_date`, `right`, `strike_price`, `order_type`, `price`, `validity`. |
| Trades | `GET /api/v1/trades` (body) | `from_date`, `to_date`, `exchange_code`, optional filters. |
| Positions | `GET /api/v1/portfoliopositions` (body) | `exchange_code`, `from_date`, `to_date`, `stock_code`. |
| Holdings | `GET /api/v1/portfolioholdings` (body) | `exchange_code`, `from_date`, `to_date`, `stock_code`. |
| Funds | `GET /api/v1/funds` (body) | Session and key only. |
| Margin | `GET /api/v1/margin` (body) | `exchange_code`. |
| Quotes | `GET /api/v1/quotes` (body) | `stock_code`, `exchange_code`, `product_type`, `expiry_date`, `right`, `strike_price` (F&O). |
| Option chain | `GET /api/v1/OptionChain` (body) | Not in phase 1 (the options tools use their own path). |
| History (v1) | `GET /api/v1/historicalcharts` (body) | `interval` (1minute, 5minute, 30minute, 1day), `from_date`, `to_date`, `stock_code`, `exchange_code`, `product_type`, `expiry_date`, `right`, `strike_price`. |
| History (v2) | `GET https://breezeapi.icicidirect.com/api/v2/historicalcharts` (query) | Adds `1second`. |
| GTT | `POST/GET/PUT/DELETE /api/v1/gttorder` | Optional; phase 2 (question 2). |

Timestamps in requests are ISO 8601 with `.000Z`, for example `2024-07-23T06:00:00.000Z`. The F&O master gives expiry as `23-Feb-2027`, so the conversion is an explicit, tested function.

### 5.5 Instrument master (from the SDK and inspected file)

Download: `https://directlink.icicidirect.com/MotherAppMaster/SecurityMaster.zip`, regenerated daily at 8:00 AM IST. It contains `NSEScripMaster.txt`, `FONSEScripMaster.txt`, `BSEScripMaster.txt`, `FOBSEScripMaster.txt`, `MCXScripMaster.txt`, `CDNSEScripMaster.txt`, `NDX` and `MF` files. Phase 1 reads `NSEScripMaster.txt` and `FONSEScripMaster.txt` only.

Observed columns in the inspected copy (downloaded 9 Dec 2026):

- `NSEScripMaster.txt`: `Token`, `ShortName` (Breeze `stock_code`), `Series` (EQ, BE, ...), `CompanyName`, `ticksize`, `Lotsize`, `Symbol` (the NSE base symbol), `ISINCode`, `ExchangeCode`. Example rows: `1660, ITC, EQ, ITC LIMITED, Symbol ITC`; `5900, AXIBAN, EQ, AXIS BANK LIMITED, Symbol AXISBANK`; `3456, TATMOT, EQ, TATA MOTORS PAX VEHICLES LTD, Symbol TMPV`.
- `FONSEScripMaster.txt`: `Token`, `InstrumentName` (FUTIDX, FUTSTK, OPTIDX, OPTSTK), `ShortName`, `Series`, `ExpiryDate` (`dd-Mon-yyyy`), `StrikePrice`, `OptionType` (CE, PE, XX), `TickSize`, `LotSize`, `CompanyName`, `ExchangeCode` (the underlying's NSE symbol for stocks, for example `360ONE` on `IIFWEA` options; `NIFTY 50` for the index futures row).

Consequences that the master-contract step must handle, and that a naive mapping gets wrong:

1. **The NSE base symbol is the `Symbol` column, never `ShortName`.** `ShortName` `TATMOT` is listed under `Symbol` `TMPV`, and `AXIBAN` under `AXISBANK`. Mapping `ShortName` directly would fail the Nifty 500 check.
2. **F&O base symbol** is `ExchangeCode` for stock contracts (`360ONE`), but `NIFTY 50` for index contracts, where the OpenAlgo base is `NIFTY`. Index bases need an explicit, tested mapping, not a string rule.
3. **Breeze `stock_code` for F&O** is `ShortName` (for example `IIFWEA`), so the plugin keeps `brsymbol` as the ShortName and the expiry, strike and option type, and builds the order from them.
4. **Series filter.** `BE` and other series rows exist beside `EQ`. Which series enter `SymToken` is decided by the Nifty 500 check and the series-suffix rules in `references/master-contract.md`, not by this PRD.

## 6. Proposed design

### 6.1 Plugin layout

```
broker/icicidirect/
  __init__.py
  plugin.json                 # broker_type IN_stock; supported_exchanges NSE, NFO; long_lived_token false
  api/__init__.py
  api/baseurl.py              # hosts and the signed-request helper (checksum, timestamp, session header)
  api/auth_api.py             # authenticate_broker(code): exchange apisession for session_token
  api/order_api.py            # place, modify, cancel, squareoff, books, positions, holdings
  api/data.py                 # BrokerData: quotes, history (depth if the REST endpoint carries it)
  api/funds.py                # get_margin_data(auth)
  api/margin_api.py           # phase 2 (question 2)
  api/gtt_api.py              # phase 2 (question 2)
  mapping/__init__.py
  mapping/transform_data.py   # OpenAlgo order -> Breeze body; product, action, validity, price-type maps
  mapping/order_data.py       # Breeze rows -> normalised rows
  mapping/expiry.py           # "23-Feb-2027" <-> "2027-02-23T06:00:00.000Z"
  database/__init__.py
  database/master_contract_db.py  # download zip, parse two files, build SymToken rows in one swap
  streaming/                  # phase 2 only
```

A single signed-request helper owns the checksum, the timestamp, the session header and the one serialised body. No other module builds these headers, so the body and the checksum cannot disagree.

### 6.2 Authentication flow

1. Trader saves AppKey and secret in Broker Configuration (stored like the other brokers' keys).
2. Trader clicks Login with ICICI Direct. The server records a pending login and builds `https://api.icicidirect.com/apiuser/login?api_key=...`.
3. Trader signs in on ICICI's page. ICICI sends the browser to the registered redirect URL with `apisession` (question 6 decides the URL, or the trader pastes it).
4. The callback exchanges `apisession` through `customerdetails`. On success it stores the base64 session token; the login commits under the existing commit guard.
5. Errors: wrong AppKey, wrong secret, expired `apisession`, and a network failure each get a sentence naming the next action.

No state parameter is documented for Breeze, so the match relies on the browser's cookie (the redirect-back rule in `CLAUDE.md`), not on a state echoed by the broker. This is a fact to verify on the first real login, not to assume.

### 6.3 Order translation (the decisions that matter)

| OpenAlgo | Breeze | Rule |
| --- | --- | --- |
| `LIMIT` | `order_type` `limit` | Direct. |
| `SL` | `order_type` `stoploss` with `price` (limit) and `stoploss` (trigger) | Direct. |
| `MARKET` | none | Refused, or emulated (question 3). Never sent. |
| `SL-M` | none | Refused, or emulated (question 4). Never sent. |
| `CNC` | `product` `cash` | Equity delivery. |
| `MIS` | `product` `cash` (unverified) | Decided by question 5; refused until verified if the answer says so. |
| `NRML` (F&O) | `product` `futures` or `options` | Direct. |
| `BUY` / `SELL` | `action` `buy` / `sell` | Direct. |
| `DAY` / `IOC` | `validity` `day` / `ioc` | Direct; `vtc` not used. |
| F&O option | `right` `call` / `put`, `strike_price`, `expiry_date` ISO | From the master row. |

An exchange not in `plugin.json` is refused before the payload is built. There is no default exchange.

### 6.4 Pacing and budgets

- **Orders:** an order-class pacer at 10 per second combined across place, modify, cancel and square-off. Under gthread it refuses with `BrokerBusyError` (busy, not data); under eventlet and the dev server it waits as the other plugins do.
- **Reads:** a read budget against 100 per minute and 5,000 per day. A refused read is an error, never an empty book.
- **Master:** one download per day at or after 08:00 IST, plus one on demand; a failed download keeps the old `SymToken` rows.

### 6.5 Trader-facing messages (examples to be finalised)

| Situation | Message (to the trader) |
| --- | --- |
| Order refused for IP | "ICICI Direct accepts orders only from the static IP registered with it. Register this server's IP in your ICICI Direct account, or wait for the weekly change window, then try again." |
| Market order sent | "ICICI Direct does not accept market orders through its API. Place a limit order instead." |
| Session rejected | "Your ICICI Direct session has ended. Log in to ICICI Direct again from Select Broker." |
| Clock skew | "This server's clock is more than a minute away from the internet time. Sync the clock, then try again." |
| Rate limit | "ICICI Direct limits API calls per minute. Try again shortly." |
| Wrong AppKey or secret | "ICICI Direct did not accept these API keys. Check the AppKey and secret key in Broker Configuration." |

No message contains a status code, an endpoint, a header name or the words "paper trading" or "arm".

### 6.6 Registration checklist (the three-place rule and the platform lists)

Every item below is needed for the broker to appear and work. It comes from the broker-integration skill and from the Upstox and Dhan_sandbox registrations.

- `.sample.env`: add `icicidirect` to `VALID_BROKERS`. Add an env var only if one is genuinely needed (none is planned).
- `start.sh`: the hardcoded `VALID_BROKERS` fallback (line 229) needs `icicidirect`. **Note: the Upstox commit `156719aa3` did not update it. The same fix is needed for `upstox_analytics` and `upstox_sandbox`.**
- `install/README.md`: broker list (line 48). Same gap for the Upstox variants.
- `utils/broker_login.py`: `CALLBACK_START_BROKERS` (and `STATE_BROKERS` only if a state is verified).
- `utils/broker_keys.py`: `BROKER_NAMES` entry `"icicidirect": "ICICI Direct"`.
- `utils/broker_setup_guide.py`: `GUIDES["icicidirect"]` with `sign_in: "redirect"`, fields `api_key` and `api_secret`, and the sign-in sentence.
- `utils/position_read.py`: display name map. **Note: Upstox variants are missing here too.**
- `blueprints/brlogin.py`: replace the dead `elif broker == "icici":` branch with `icicidirect`.
- `.github/workflows/ci.yml`: add the new broker's tests to the job lists where other brokers' tests are listed (only if the job lists them).
- `docs/CHANGELOG.md`: stanza before publish. `docs/INDEX.md` and broker docs if they list brokers.
- Frontend: no new page, so no `App.tsx`, `react_app.py` or `navigation.ts` change. Select Broker lists brokers from the server.

Not touched: `restx_api/` (broker-agnostic), `app.py`, `upgrade/migrate_all.py` (no schema change is expected: the broker keys reuse the existing `broker_keys` table).

## 7. Testing strategy

Unit and contract tests (no network, no real account):

1. **Signing:** the checksum equals SHA-256 of `timestamp + body + secret` for a fixed timestamp and body; the header set is exact.
2. **Body serialisation:** the body hashed is byte-identical to the body sent (GET and DELETE included).
3. **Session exchange:** `Success.session_token` decodes to `user:session` and is re-encoded as the header value; the three error shapes map to the three trader sentences.
4. **Order translation:** each row of table 6.3; `MARKET` and `SL-M` refused without a request; exchange outside `plugin.json` refused; `user_remark` sanitised; `validity_date` not sent.
5. **Expiry conversion:** `23-Feb-2027` to `2027-02-23T06:00:00.000Z`, and the inverse; a malformed date is refused.
6. **Master contract:** a fixture built from the inspected files (small excerpts committed under `test/` as fixtures, not the full 30 MB file) produces `Symbol`-based NSE rows, index F&O bases, and a failed download keeps the old rows. The Nifty 500 check runs against the full downloaded file in the QA gate.
7. **Pacing:** the order pacer refuses the eleventh order in one second under gthread, with the busy message, and books nothing for the refused one.
8. **Fail-closed reads:** an order-book, position or funds read that fails is an error, never an empty list or zero.
9. **Login race:** the competing-writer test pattern from `CLAUDE.md` (a second request lands between the check and the write).
10. **Credential logging:** `test/test_xts_credential_logging.py`-style guard extended to this broker; no token, key or secret appears in logs.

Gates before the work is called done (QA gatekeeper):

- `uv run python scripts/lint_changed.py` (Ruff strict on new files, mypy).
- `uv run pytest test/test_icicidirect_*.py -v`.
- The gthread suite on Linux or WSL (`test/test_gthread_*.py`), because pacing and login touch the gthread path.
- `fd-audit` on the HTTP client and any background thread.
- `verify` on every "fixed" or "safe" claim, including the GET-with-body transport claim.
- Nifty 500 check: `uv run python .claude/skills/broker-integration/scripts/check_nifty500.py --rows-csv rows.csv` must print `NIFTY 500 COMPLETE`.
- `uv run python -m evals --area orders --area login --area security`.
- Live probe (manual, by the trader): a small script that signs in, reads funds and quotes, and places and cancels a far-from-market limit order, run with the trader's own keys and a registered static IP. Not run by the agent, because it needs the trader's account.

## 8. Phased plan

**Phase 1: Sign-in, books, orders, quotes, history (NSE and NFO).**
Auth, signing, master contract, order and book reads, funds, quotes and history, the registrations in 6.6, tests in 7.

**Phase 2: Streaming and extras (only if answered yes in section 11).**
Socket.IO order-update stream (`livefeeds.icicidirect.com`), tick stream (`livestream.icicidirect.com`, up to 2,000 subscriptions). Each needs its own PRD section before work starts. The margin calculator is in phase 1 (section 13). GTT is not built in phase 1; see section 13.2.

Phase 1 is shippable on its own: a trader can trade and read without streaming.

## 9. Swarm decomposition

Follows `.cursor/skills/swarm-orchestrator/SKILL.md`. Overlapping directories are not assigned to two agents at once.

| Specialist | Writes | Depends on |
| --- | --- | --- |
| Broker core (trading-feature-builder, broker-integration) | `broker/icicidirect/**` (auth, signing, order, data, funds, master, mapping) | This PRD and the answers in section 11 |
| Platform registration (backend specialist) | `.sample.env`, `start.sh`, `install/README.md`, `utils/broker_login.py`, `utils/broker_keys.py`, `utils/broker_setup_guide.py`, `utils/position_read.py`, `blueprints/brlogin.py` (replace the dead branch) | The plugin key name from question 1 |
| Tests (backend specialist) | `test/test_icicidirect_*.py`, fixtures under `test/fixtures/icicidirect/` | Broker core interfaces |
| QA gatekeeper | No code. Runs section 7 gates on the integrated diff | Everything above |

The two Upstox follow-up gaps (`start.sh`, `install/README.md`, `utils/position_read.py`) are fixed in the same platform-registration step, in a separate commit, so the Upstox and ICICI changes do not mix.

Streaming (phase 2) is a separate specialist and a separate PR.

## 10. Risks

| Risk | Impact | Mitigation |
| --- | --- | --- |
| GET and DELETE with a JSON body is not sent by the shared client | Every read and cancel fails | Verify in step 1 with a local echo server; if it fails, use the request method the shared client supports and document it. |
| Redirect URL cannot be OpenAlgo's callback | Trader must paste `apisession` | Question 6 offers the paste path as the fallback, the same shape as the Upstox Analytics token. |
| `MIS` product semantics unverified | A trader's intraday order might be placed as delivery | Refuse `MIS` until a live probe confirms it (question 5). |
| Master base-symbol mismatch (`TATMOT`/`TMPV`, index F&O `NIFTY 50`) | Wrong symbol, wrong order | `Symbol` column for equity; explicit index base table; Nifty 500 check gates the release. |
| Static IP not registered | Every live order refused | Clear message; the probe checks it before any order. |
| Rate limit 100 per minute | Quotes or history stall | Read budget and refusal as busy; history batched per symbol. |
| Session lifetime unknown | Trader logged out at an unexpected time, or a session kept too long | Default daily rollover (question 8); verify on a real account. |
| Breeze changes the documented shape | Silent failure | Contract tests on the documented sample responses; the probe in section 7. |

## 11. Decisions (answered 9 Dec 2026)

Each answer below replaces the open question it answered. Sections 3, 5.4, 6.3, 6.6 and 8 follow these answers.

1. **Plugin key and display name:** `icicidirect`, shown as "ICICI Direct". The dead `icici` branch in `brlogin.py` is replaced, not extended.
2. **Phase 1 scope:** books, orders, quotes, history, funds, plus the margin calculator and GTT. Section 3 is updated so GTT and margin are in scope.
3. **MARKET orders:** emulated, not refused. The order is sent as a LIMIT priced with the shared MPP slabs (`utils/mpp_slab.py`), with a quote read first. If the quote is unavailable or the LTP is not positive, the order is refused, never sent at price 0.
4. **SL-M orders:** emulated as Breeze `stoploss` (stop-limit) with the limit on the correct side of the trigger, offset by the MPP slab, snapped to tick, at least one tick past the trigger (the rules in `references/order-type-emulation.md`, Pattern B).
5. **Equity product:** MIS and CNC both map to Breeze `cash`. Intraday and delivery behaviour is therefore unverified until the live probe runs; the PRD records that gap as a live-test item.
6. **Login redirect:** OpenAlgo's callback URL (`http://127.0.0.1:5000/icicidirect/callback`, or the trader's own host) is registered on the Breeze app. ICICI returns `apisession` to it. The paste fallback is not built in phase 1.
7. **Live verification:** the trader runs the live probe with their own keys and a registered static IP. The agent does not receive keys.
8. **Session lifetime:** standard daily rollover at 03:00 IST.
9. **Streaming:** phase 2, separate PR. Phase 1 quotes and history are REST only.

Market-data note: Breeze's REST rate limit is 100 calls per minute. Option tools that request many symbols will hit the fallback per-symbol loop, so a batch quote method is part of the phase 1 build if the rate allows it, otherwise the tools must be told to use fewer symbols.

## 12. Documentation to update with the feature

- This PRD (kept current with answers).
- `docs/CHANGELOG.md`: a stanza for the release that includes it, written for a trader deciding whether to upgrade, stating what is refused (market orders, SL-M, BSE, MCX) and what is not yet modelled.
- Broker list in `install/README.md` and the broker overview in `docs/` where brokers are listed.
- The user guide page for brokers, if one lists sign-in methods.
- The architecture docs only if a component or flow changes; a broker plugin does not change the architecture diagrams.

## 13. Implementation status and open items (9 Dec 2026)

This section records what the working tree does today. Where it differs from section 11, the difference is listed in 13.2 and needs a decision.

### 13.1 What is built (phase 1)

Plugin `broker/icicidirect/`, key `icicidirect`, display name "ICICI Direct", exchanges NSE and NFO, equity and derivatives.

| Area | Built | Where |
| --- | --- | --- |
| Sign-in | Server-built login address, callback exchanges `apisession` through `customerdetails`, session token stored only when it decodes as `user:session`. Token never logged. | `api/auth_api.py`, `api/baseurl.py` |
| Signing | `X-Checksum = "token " + SHA-256(timestamp + body + secret)`, UTC timestamp, body bytes identical to the bytes hashed, on GET and DELETE too. | `api/baseurl.py` |
| Orders | LIMIT, SL (`stoploss`), MARKET emulated as a protected LIMIT from the shared MPP slabs, SL-M emulated as `stoploss` snapped to tick. Modify, cancel, cancel-all and close-all, smart orders on the position read. | `api/order_api.py`, `mapping/order_data.py` |
| Books | Order book and trade book for today, positions, holdings (365 days, NSE). A failed read is an error, never an empty list. | `api/order_api.py` |
| Funds | Available cash from `unallocated_balance`; utilised debits from `block_by_trade_balance`. A reply without either field is refused. | `api/funds.py` |
| Margin | Margin calculator for a basket of positions; the total, span and exposure are read from the reply, a missing field is absent, not zero. | `api/margin_api.py`, `mapping/margin_data.py` |
| Quotes | Last price and day prices from the Breeze quote; a quote with no positive last price is refused. | `api/data.py` |
| Candles | 1 minute, 5 minute, 30 minute and daily, NSE and NFO, through the v2 `historicalcharts` call. Other intervals are refused before any call. | `api/data.py` |
| Instrument master | `SecurityMaster.zip` parsed into `SymToken` (equity and F&O); a failed download keeps the old rows, in one transaction. | `database/master_contract_db.py` |
| Pacing | 100 calls per minute, 5,000 per day, 10 orders per second. Under gthread an order past the ceiling is refused as busy; under eventlet and the dev server it waits. | `api/pacer.py` |
| Errors | Each refusal is a trader sentence (`api/errors.py`). The reply rules are below. | `api/errors.py` |

Reply rules (`api/baseurl.parse_reply`): a non-2xx HTTP answer is a failed read, whatever its body says; a body with `Error` or a `Status` other than 200 is refused with the sentence for its text; a reply with no `Success` field is refused. A `Success` that is present and null is the empty book. These rules exist because a failure with no Breeze envelope, read as an empty book, would make an open position look flat and size an order against it.

### 13.2 Departures from section 11 (decisions needed)

1. **GTT is deferred (decided 9 Dec 2026).** Section 11 item 2 put GTT in phase 1. The trader chose to defer it: GTT gets its own PRD section, written after the live probe confirms the Breeze GTT shape on a real account. Until then the GTT calls for this broker return the platform's existing "GTT orders are not supported for broker 'icicidirect' yet" message. That wording is the platform's, not this plugin's, and it names the broker key rather than the display name; changing it is a separate change.
2. **No market depth.** Breeze's REST quote sends the best bid and offer only. `get_depth` refuses with the sentence in `api/errors.py` (`NO_DEPTH`) instead of padding a five-level ladder with empty levels. Without this method the shared depth path would report Python's missing-attribute text to the trader.
3. **No index quotes.** `NSE_INDEX` is not in `plugin.json`, because the index spot codes are not verified against a live account. Option tools that need an index spot price for this broker will not have one until the probe confirms the codes.
4. **MARKET and SL-M are emulated, not refused** (section 11 items 3 and 4), as built.
5. **MIS and CNC both send `cash`** (section 11 item 5). A MIS order therefore has no intraday square-off from the broker; OpenAlgo's own auto square-off is the only one. This is a live-probe item (13.3).

### 13.3 Live probe (the trader runs it, with their own keys and a registered static IP)

The agent has no keys and has run nothing against the broker. Before a release, the probe must confirm:

- Sign-in: the callback receives `apisession`, `customerdetails` returns a session token, and a restart keeps the session until the 03:00 IST rollover.
- Funds: `unallocated_balance` and `block_by_trade_balance` are present on a real account; their names are as the docs state, not as the SDK reads them.
- Positions: the sign of a short. The book is read as `action` Buy or Sell with an unsigned `quantity`; a short is expected as Sell. Confirm with one short and one long.
- Empty book: the reply for an empty order book, trade book and position book (an empty `Success` list, a null `Success`, or an error text). An error text is refused, so an empty book that comes back as an error will show as a failed read until this is confirmed.
- Holdings window and the order and trade list date windows: confirm a day's orders appear with the window used.
- Quotes: the best bid and offer field names and the day prices as sent.
- Candles: the `historicalcharts` reply shape and the timestamps (IST) for an NSE equity and an NFO contract.
- MIS: whether `cash` with a MIS intent is accepted, and what the broker does at 15:20 IST with an open MIS position.
- Static IP: a refused order names the IP sentence, not a status code.
- Strike scaling for index and stock options against the master's `StrikePrice`.
- BANKNIFTY and other index F&O bases: the `NIFTY BANK` to `BANKNIFTY` mapping in `INDEX_BASES` against the full master.

### 13.4 Test evidence

- `test/test_icicidirect_*.py`: master contract, signing and session, order translation, orders and books, pacing, quotes and candles. These run without a network or a real account.
- `test/test_position_read_failure.py` has an `icicidirect` spec: an open position read that fails sends no order, for every failure shape.
- `test/test_broker_plugin_boundaries.py` and `test/test_broker_keys.py` pass.
- The gthread suite and the Nifty 500 check have not been run in this working tree (Windows; the Nifty 500 check needs the full master file). They are release gates in section 7.

### 13.5 Docs and changelog still to do

- `docs/CHANGELOG.md` stanza, written when the release is cut (it must state the refusals: BSE, MCX, depth, index quotes, GTT if deferred, and the emulated MARKET and SL-M).
- Registrations are in place in `.sample.env`, `start.sh`, `install/README.md`, `install/Docker-install-readme.md`, `utils/broker_login.py`, `utils/broker_keys.py`, `utils/broker_setup_guide.py`, `utils/position_read.py`, `blueprints/brlogin.py` and `blueprints/admin.py`. The CI job lists were not checked against `.github/workflows/ci.yml` (6.6).
