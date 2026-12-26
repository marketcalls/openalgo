# Scalping Terminal (`/scalping`) — Product Requirements Document

**Status:** Implemented · **Branch:** `scalping` · **Last updated:** 2026-06-14

A keyboard-driven, low-latency options/futures/equity scalping terminal built into
OpenAlgo (Flask + React 19): a one-click scaling tool for fast intraday execution. It
reuses the existing broker session, unified WebSocket market-data feed, ZeroMQ bus,
SocketIO event bus, and service layer — no new broker plumbing.

---

## 1. Goals & non-goals

**Goals**
- Fire **MARKET** orders with a single keystroke (zero lookups on the hot path).
- Trade options (dual-leg CE/PE), futures, and equity across all supported segments.
- Enforce risk: predefined Auto SL/Target, per-position SL/TP/Trailing-SL, lot cap,
  freeze-quantity-safe exits.
- Keep the engine working **after the user leaves the page or closes the browser**.
- Be **fully event-driven (zero polling)** for prices, books, MTM, and risk triggers.
- **Segregate sandbox (Analyze) and live orders/state** completely.

**Non-goals**
- Multi-user. OpenAlgo is single-user-per-deployment.
- LIMIT/SL order types on the hot path (entries/exits are MARKET).
- Replacing the broker's master-contract data (lot sizes come from `SymToken`).

---

## 2. Order constants (authoritative — OpenAlgo format)

- **Exchange:** `NSE`, `BSE` (equity); `NFO`, `BFO`, `MCX`, `CDS` (derivatives);
  `NSE_INDEX`/`BSE_INDEX` (underlying quotes).
- **Product:** `MIS`, `NRML`, `CNC` — shown as raw codes (not Intraday/Margin/Delivery).
- **Price type:** `MARKET` (entries and exits).
- **Action:** `BUY`, `SELL`.

Defaults: Exchange `NFO`; Product `NRML` for F&O, `MIS` for equity; per-exchange default
underlying — NFO→NIFTY, BFO→SENSEX, MCX→CRUDEOIL, CDS→USDINR.

---

## 3. Functional requirements

### 3.1 Instrument selection
- **Exchange** selector: NSE, BSE, NFO, BFO, MCX, CDS.
- **Segment**: Equity (NSE/BSE only) · Options / Futures (F&O exchanges).
- **Underlying**: full dropdown of every F&O underlying for the exchange
  (`/scalping/api/all_underlyings`), indices first then stocks, type-to-filter — mirrors
  `/search/token`. Equity uses search-as-you-type.
- **Options**: nearest expiry auto-selected; CE strike + PE strike default to **ATM**.
  For MCX/CDS, ATM is derived from the current-month **future** LTP.
- **Futures**: nearest expiry auto-selected; framed `…FUT` symbol.

### 3.2 Order entry (keyboard)
- **One-Click** toggle (persisted across reloads); enabling it permits new
  risk-increasing entries.
- Options: `↑` Buy Call · `↓` Sell Call · `→` Buy Put · `←` Sell Put.
- Single-instrument (equity/futures): `↑/→` Buy · `↓/←` Sell.
- `F6` Close-All (scalping-scoped), `F7` Cancel-All. These safety actions fire even from
  inputs and even when One-Click is off. *(macOS treats F1–F12 as hardware keys by default — the
  on-screen Close-All / Cancel-All buttons always work; F6/F7 need Fn or the "use F-keys
  as standard function keys" setting.)*
- Lots configurable up to **MAX_LOTS = 20** per click; whole-lot validation server-side.
- Order-entry cooldown debounces accidental key-repeat.

### 3.3 Live tickers
- CE, PE, and underlying panels show LTP, change %, and an **OHLC range bar**
  (L→H with Open `○` and LTP `▲` markers). Underlying subscribes on its index/spot
  exchange (e.g. NIFTY on `NSE_INDEX`), or for MCX/CDS on the future the selected
  expiry's options are written on.

### 3.4 Position book
- Per-(symbol,exchange,product) rows: Side, Net Qty, LTP, **SL · TP · TSL**, Realized/
  Unrealized/Total P&L, Avg/Buy/Sell price & qty.
- Per-row **Close** (freeze-safe) and **Risk** (edit SL/Target/Trailing) buttons.
- Scoped Net Qty + MTM summary across scalping rows only.

### 3.5 Risk: SL / Target / Trailing-SL
- **Predefined Auto SL & Target** (global; Points or Percent, default Points) auto-attached
  to every new entry.
- Per-position SL, optional Target (TP), optional Trailing-SL (step) editable on demand.
- Direction-validated (a long stop must be below price, a short stop above).

### 3.6 Books scoping
- Position/Order/Trade books and Close-All are scoped to **instruments this terminal has
  traded** (the scalping list / `scalping_tracked_symbol`), since broker positions carry no
  strategy tag. Order/Trade books additionally show **today only**. A manual
  trade in the same symbol/exchange/product can share the broker position;
  tracking an instrument does not provide separate strategy ownership.

### 3.7 Freeze-quantity handling
- Exits split into whole-lot, freeze-sized chunks (e.g. NIFTY freeze 1800 / lot 65 → 27
  lots = 1755 per order); no single exit order exceeds the exchange freeze.

---

## 4. Server-side risk engine (event-driven, browser-independent)

`services/scalping_risk_monitor_service.py` — a singleton background monitor:

- **Event-driven, zero polling.** Consumes live ticks from the WebSocket proxy
  (`services/websocket_client.py`, LTP mode); each tick drives one evaluation. The watched
  symbol set changes only when an SL is saved/deleted or the mode is switched;
  trailing updates and auto-clears are pushed to the browser via a SocketIO
  `scalping_sl_update` event.
- **Looks again while a stop has no prices** (feed not there yet, subscription refused or
  taken away by another part of the app): after 5, 10, 30 and then every 60 seconds, in one
  thread that ends with the last such stop. While the broker seems logged out, only every
  30th look connects; a save, a removal, a switch and a start always do.
- **Browser-independent.** Works after the user leaves `/scalping` or closes the browser.
  The React `useTrailingSL` hook is now **config + display only** (no executor) — exactly
  one engine, no double-exit.
- **Freeze-safe exits** sized to the *current* live position via
  `blueprints.scalping._reducing_exit`.
- **No order of an exit is sent twice** (`services/scalping_exit.py`). Each order of an exit
  ends as accepted, refused or unknown, read from the broker's own answer
  (`utils/order_outcome.py`):
  - *Refused* means nothing is at the broker: OpenAlgo held the order back, the broker
    rejected it in its own words, or it asked for fewer requests (any HTTP 429). It is tried
    again while the price is beyond the stop, with waits of 3 s that double up to 60 s, and the
    position is read before each try. A position closed in the broker's own app meanwhile can be
    sold once more when the position book is late, so the row and the alert say to remove the
    stop first.
  - *Unknown* is everything else: a timeout, a dropped connection, HTTP 5xx, an answer that is
    empty, unreadable or has no order id, and any text that says to check the order book first.
    It is never sent again. Only a connection that was never made proves that nothing went out.
  - A price that a plugin reads for the order is marked in the plugin (`price_read()` in
    `utils/httpx_client.py`) and says nothing about the order.
  - From the first order that was accepted or is unknown, all tries together send no more
    than the exit set out to close. A position read can lower that, never raise it.
- **The SL is cleared** when every order was accepted or a successful read shows the position
  flat. A failed position read is never flat.
- **"Needs you".** An exit with an unknown order keeps its stop and does not fire by itself
  again. The row says what went out and what did not, with **Close** and **Arm again**. Saving a
  stop for the leg clears this too, and the new stop fires for the whole open position.
- **Told after 10 s without an answer.** When an order of an exit has had no answer for 10 s, the
  trader is told, once for each exit and on the same channels, to wait for the next message before
  closing anything by hand. The exit goes on as if nobody had looked. How it ended is always told,
  also when the trader closed the position, moved the stop or removed it meanwhile. A position read
  that hangs before any order goes out is not covered.
- **Told at once.** An order without a clear answer is told before the position is read again: in
  the browser, on every page, until the trader closes it, and to every alert channel that hears of
  orders ([alerts](../alerts.md)). Again after 5 and 15 minutes while a read shows the position
  open, and after a restart. WhatsApp connects some time after OpenAlgo has started, so a notice
  about a stop waits up to 2 minutes for it.
- **A stop saved while its exit is on its way** is for the position that exit is closing, and arms
  nothing again. It goes with an exit whose orders were all accepted, takes over for refused orders,
  and needs the trader when an order is unknown. The same holds between two tries, once a part was
  sold, for a stop with the same side and entry price that is saved within two minutes of the last
  try: it is a new level for the same position. What it does not cover is told. Any other stop saved
  after the exit has ended fires in full.
- **Each part has one sender, the stop or the trader.** Close from the row, Close all and F6 mark
  a leg before they read or send anything for it. A marked leg's stop starts no exit, and an exit
  under way waits before its next order (`split_order` asks an optional `may_go_on`):
  - A Close beside an exit reads the position, for 5 s at most, and sends the smaller of what was
    asked and what is open, less what the exit had accepted, what is on its way and what has no
    clear answer. It says what it leaves out. After a read that failed it goes by what the exit
    set out to close. A read that shows nothing open ends the exit. In Analyze the sandbox's
    answers count the same way.
  - The order that was on its way stays the stop's: refused, the stop goes on with it; unclear, it
    "needs you".
  - An order without a clear answer is repeated only by a Close pressed 3 s or more after the
    trader last heard of it.
  - Every order of the Close accepted: the stop is out of memory at once and goes with it. All
    refused: the exit goes on. A part refused, with every answer clear: the stop goes on with
    exactly that part, as with its own refused orders. Unclear: "Needs you" when the stop had
    fired. One that had not fired stays armed and sends nothing for 30 s. If the price is beyond
    it then, it sends at most what the book shows, less what the Close had accepted.
  - Close all marks all legs while it reads once for all, and then each only while its own orders
    go out. It reads a leg again when anything was sent for it since or more than 3 s have passed,
    and closes no more than was open at the press. When the first read fails or takes over 5 s
    nothing is sent, and the stops go on. A late answer is dropped.
  - A second Close of a leg gets a 409 until the first has its answer, and nothing is sent. For 3 s
    after that, what the first had accepted counts as closed, whatever the book shows. An order of
    the Scalping page that adds to the leg meanwhile is added to that. Close all leaves out a leg
    that is being closed and names it.
  - The mode is compared before each order, of the stop and of a Close. After a switch between Live
    and Analyze nothing more is sent, and an unfinished exit stays on record under its own mode.
  - Not covered: ways to close a position that do not know of a stop's exit under way. These are
    the close-position API, the sandbox's square-off at the end of the day, flows, agent and MCP
    tools, orders from a chart and the Sell key.
- **Removing the stop** ends its exit before the next order. The trader is told what went out and
  how much is open without a stop. A removal the database refuses is an error, and the stop stays
  on. After an exit or a Close the stop is out of memory first, and its row is deleted in the
  background. It neither fires nor shows meanwhile. When that fails it is tried again after 5, 30,
  120 and 600 s. If the last try fails too, about 13 minutes later, the row stays in the table, and
  the next restart brings the stop back, also one that has never fired.
- **Nothing is left open without a stop and without a word.** An exit or an accepted Close takes
  the stop with it, so what the page opened meanwhile has none. That is told at once, with the
  quantity. The position is also read 3 s after the last order, for 5 s at most: after every Close
  that took a stop off, and after an exit when a Close or an earlier try had a part in it or the
  page opened something in the 2 minutes before. What is open beyond what was told is told then, and
  so is a read that failed. The book of some brokers is later than 3 s and still shows what was
  closed, so the message says that it may be late. A book that does not show the last orders of the
  page yet cannot tell whether the ones just before the exit were closed, and the message says that.
  Not covered: what was added in the broker's own app when this read does not show it.
- **3 s between exits.** After an exit has ended, whatever its result, no stop of the same contract
  and product fires for 3 s, the time a position book needs. A stop saved after that, while the book
  is later still, can sell again: nothing tells it from a stop for a new position.
- **Restart-safe.** What an exit sends is saved in `scalping_stop_exit` before the first order
  goes out. After a restart only orders recorded as refused may go again. When the records cannot
  be read then, that is tried every 5 s, and stops fire without them meanwhile. If the save fails,
  the exit is sent all the same. The record is for one saved stop, and is ignored when the stop
  in the table is another one.
- **Reversed or added to.** A position turned to the other side ends the exit without an order.
  A quantity added after an order went out is not sold; the trader is told that it has no stop.
- **Reconnect-safe** (re-subscribes on auth), **FD-safe** (one shared WS connection, per-
  iteration scoped-session cleanup, `atexit` teardown).

Trailing rule: long stops only rise, short stops only fall; trailing starts only once the
position is ≥1 in profit.

---

## 5. Analyze (sandbox) vs Live segregation

- The books route per-mode server-side (services honour `get_analyze_mode()`).
- `scalping_tracked_symbol` and `scalping_sl_state` carry a **`mode`** column
  (`analyze`|`live`). The scalping list, SL states, Close-All, and books are filtered to the
  **current mode**, so sandbox state never appears in live (and vice-versa).
- The risk monitor only watches/acts on SLs matching the current mode; a mode mismatch is
  skipped, and the exit worker's live-position check is the backstop. A switch of the mode,
  from wherever it comes, makes it load the stops of the new mode
  (`database.settings_db.on_analyze_mode_set`).
- The React books re-fetch when the Analyze/Live toggle changes (query keys include
  `appMode`), so each mode shows its corresponding positions.

---

## 6. Non-functional requirements

- **Latency:** keypress → order with no blocking lookups on the hot path.
- **Event-driven:** no polling for prices, MTM, books, or risk triggers (WebSocket ticks +
  SocketIO order/SL events; `refetchOnWindowFocus` and mode-toggle are events, not timers).
- **FD hygiene:** shared singletons (WS client, scoped sessions removed in background
  threads), no per-call sockets/engines; audited per CLAUDE.md.
- **Security:** session + CSRF on all `/scalping` endpoints; server-side validation of
  action/exchange/product/quantity/lot-multiple/lot-cap; sandbox routing via api_key only.

---

## 7. Key APIs (`blueprints/scalping.py`)

| Endpoint | Purpose |
|---|---|
| `GET /scalping/api/all_underlyings` | All F&O underlyings for an exchange (indices first) |
| `GET /scalping/api/expiry` | Expiries for an underlying (options/futures) |
| `GET /scalping/api/strikes` | Option chain + ATM (NFO/BFO; MCX/CDS via future) |
| `GET /scalping/api/futures` | Futures contracts (nearest-first) |
| `GET /scalping/api/search` | Equity/instrument search |
| `POST /scalping/api/order` | Place MARKET order (validated, tracked w/ mode) |
| `POST /scalping/api/close_leg` | Freeze-safe single-leg exit; a success only when every order was accepted; 409 while another Close of the leg has no answer; `is_shown` when Analyze mode has shown the refusal itself |
| `POST /scalping/api/close_all` | Close scalping-scoped positions (current mode); a success only when every order was accepted; `left_out` names legs that another Close is closing; `is_shown` as above |
| `POST /scalping/api/cancel_all` | Cancel all open orders |
| `GET/POST/DELETE /scalping/api/sl` | SL/TP/TSL state (mode-scoped; notifies monitor); GET adds `exit_state` and `exit_message` of an unfinished exit; DELETE is an error when the stop could not be removed |
| `POST /scalping/api/sl/arm_again` | Let a stop that "needs you" fire again; 409 for any other stop |
| `GET/DELETE /scalping/api/tracked` | Scalping list (mode-scoped) |

---

## 8. Data model (`database/scalping_db.py`)

- **`ScalpingSLState`** — one row per leg's SL config: side, entry, qty, initial/current SL,
  trailing on/step, highest/lowest, target, **mode**, is_active.
- **`ScalpingTrackedSymbol`** — (symbol, exchange, product, **mode**) the terminal has traded.
- **`ScalpingStopExit`**: what the unfinished exit of a leg's stop has sent (**mode**-scoped).
  Created at startup; removed with the stop, or when the stop is saved again.

Both migrate idempotently (added `lowest_price`, `target`, `mode` columns).

---

## 9. Testing & validation

- **Unit:** `test/test_scalping_risk_monitor.py` (23 tests) — SL/TP/TSL triggers for long &
  short, trailing edge cases, event-driven `_on_tick`, and **mode segregation**.
- **Stop exits:** `test/test_scalping_stop_exit.py` drives the shipped routes, monitor and
  Zerodha plugin against a fake exchange that fails a test when more was sent than was open.
  `test/test_scalping_stop_changes.py` does the same while the trader moves, removes and saves the
  stop, `test/test_scalping_stop_close.py` and `test/test_scalping_stop_press.py` while they close
  it, and `test/test_scalping_stop_runs.py` with two contracts and a trader who does all of that at
  random. `test/test_scalping_stop_alerts.py` checks when and where the trader is told.
  `test/test_order_outcome.py` checks what each broker plugin's answers are taken for, and
  `test/test_broker_http2_answers.py` what a connection that closes too early is taken for.
- **Sandbox lifecycle:** `docs/scalping/ORDER_LIFECYCLE_TESTS.md` (20/20) — entry/scale/
  partial+full exit, short cycle, freeze-split (28→27+1), futures, guards, cancel-all,
  tracking; plus a live end-to-end of the server engine (entry → breach tick → auto-exit →
  flat → state cleared) which surfaced & fixed the sandbox-auth routing bug.
- **Static:** `npm run build` + biome (frontend), `ruff` (backend) — clean.

---

## 10. Known limitations / dependencies

- **CDS lot size = 1** in the current broker master contract (`SymToken`) — USDINR should
  be 1000. This is a **master-contract data issue (platform-wide)**, not a scalping defect;
  CDS orders will be mis-sized until the master contract is refreshed/fixed in the broker
  layer. NSE/BSE/NFO/BFO lot sizes are correct.
  MCX is resolved: Kite reports `lot_size = 1` for every MCX instrument because it counts
  MCX quantity in contracts, so `broker/zerodha` now writes the real lot (CRUDEOIL 100) to
  `SymToken.lotsize` and converts back to contracts at the Kite boundary. See
  `broker/zerodha/mapping/mcx_contract_size.py`.
- **macOS function keys:** F6/F7 may not reach the browser; on-screen buttons always work.
- The `scalping_sl_update` SocketIO push is best-effort (wrapped in try/except); the books
  still reconcile via order events regardless.
