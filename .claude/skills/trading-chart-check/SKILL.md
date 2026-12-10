---
name: trading-chart-check
description: Validate the OpenAlgo /trading chart terminal for the logged-in broker across every supported exchange and every interval its timeframe menu offers - history loads, live prices stream, no out-of-session or zero candles - with an API and WebSocket probe and then visually in Chrome (Claude in Chrome). Use when asked to check /trading or its charts, validate sample symbols across exchanges, check every interval or timeframe, confirm live streaming, or QA a broker's history after a data.py or master contract change. Also explains "Unknown source candle boundaries" and "History contains an invalid candle".
---

# /trading chart check

Read-only. Never place, modify or cancel an order. Leave One-Click off.
Run from the repo root with the app running (default http://127.0.0.1:5000;
`OPENALGO_HOST` and `OPENALGO_WS` override).

Three layers, cheapest first. Each finds what the next would only see as a
symptom.

| Layer | What | Where |
| --- | --- | --- |
| 1 | Probe: quotes, depth, history, live ticks, out-of-session and zero candles | `scripts/probe.py` |
| 2 | Audit rows TR-01..06 (/trading) and HF-01..06 (/historify), after the history rows (HS-*) | `docs/audit/qa_audit/broker/broker-qa-audit-checklist.md` sections 5.1 and 5.2, run by `qa_sandbox.py` |
| 3 | Visual: each exchange and interval drawn in Chrome, price moving | Claude in Chrome, below; `references/interval-runner.js`; `references/chrome-shortcut.md` for the extension's own shortcut |

## How /trading turns history into a chart

Knowing this makes every failure readable.

- The timeframe menu's presets (`TimeframeMenu.tsx`) run from 1s to Y (Q and Y are a quarter and a year). It offers every interval the broker lists, even one outside the presets (Fyers' 20m), and the presets the chart can build, so the list is broker-dependent. The broker serves the ones `/api/v1/intervals` lists (its `BrokerData.timeframe_map`). openalgo-charts builds the rest from the largest native interval that divides them. TradeSmart's natives `1m 3m 5m 10m 15m 30m 1h 2h D` give 17: those plus 2m from 1m, 45m from 15m, 3h from 1h, 4h from 2h, and W, M, Q and Y from D. The probe prints the list for the logged-in broker.
- How far back the chart loads is `lookbackDays` in `frontend/src/lib/trading/intervals.ts`: 1m 7 days, up to 5m 30, up to 15m 60, other minutes 120, hours 180, D three years, W five, M ten, Q about ten, Y thirty. A built interval fetches its source over the built interval's range, so 2m reads 30 days of 1m, 45m reads 120 days of 15m and Y reads 30 years of D.
- **"Unknown source candle boundaries"**: a built interval refuses the whole series when one source bar lies outside the market calendar's session for its day (`market_timings`, plus `market_holidays` and `market_holiday_exchanges` for special sessions). Muhurat counts: its session is only the hours the calendar gives it (2026: 14:20 to 15:30, F&O to 15:40). The fix belongs in the broker's history (`broker/<name>/api/data.py`), keeping bars inside the calendar's session, as Flattrade did in #2482 and TradeSmart in #2568. Never relax the chart. It also appears on every built interval (W, M, Q and Y from D included) of an exchange the market calendar has no hours for (no `market_timings` row: GLOBAL_INDEX, NCDEX), and when the browser's calendar has not loaded: with no calendar the chart cannot place any source bar (`sourceBounds` in `frontend/src/lib/trading/timeframeFeed.ts`). That is not a broker history fault.
- **"History contains an invalid candle"**: any interval refuses a series with one bar where a price is missing or not a number, the high is below the open, close or low, the low is above the open or close, or a volume is present but negative or not a number (`null` included). A zero price is drawn, not refused: the bar runs down to 0 and flattens the scale (TR-06).

## 1. Probe

```bash
uv run python .claude/skills/trading-chart-check/scripts/probe.py
# --seconds 40 (stream window)   --exchanges NSE,NFO,MCX
```

It reads the logged-in broker from `db/openalgo.db` and its exchanges from
`broker/<name>/plugin.json` (`--exchanges` must be a subset), and picks the
samples itself: cash and index names, nearest futures, a near-ATM weekly NIFTY
call, the nearest *monthly* USDINR (weeklies are often untraded), and for any
other exchange the nearest future or a listed symbol. An exchange with nothing
to sample is listed as untested, never as clean. It reads the API key in
process and never prints it. Never import `app` for the key: that starts a
second websocket proxy.

From `/api/v1/intervals` it works out the menu's intervals (every interval
the broker lists, and the presets the chart can build from them) and each one's
source, then reads every source over the widest range the chart reads it
(TradeSmart: 1m 30 days, 15m 120, 1h 180, D thirty years). It flags bars
outside the calendar session, candles the chart would refuse as invalid
(a missing or non-numeric price, a high below the open, close or low, a low
above the open or close, a negative or non-numeric volume), bars with a zero
price, and failed quote, depth or history calls. An exchange with no market
calendar gets one warning instead of a per-bar session check: the chart
cannot build any interval for it, whatever the broker sends. It streams LTP and Quote ticks; no ticks is a
defect only while the exchange's calendar session is open, a warning
otherwise. It ends with a `/trading?symbol=..&exchange=..` URL per sample for
layer 3.

## 2. Audit rows

`qa_sandbox.py` runs TR-01..06 and HF-01..06 right after the history rows
(HS-*; HS-23 is the one /trading leans on most). Read the rows in checklist
sections 5.1 and 5.2 before changing either. TR-* sample every supported
exchange from the symbol matrix, fall back to the master contract, and record
an exchange with nothing to sample as untested. HF-* read what Historify
already stored (`source=db`): a download needs the signed-in page, so
`QA_HISTORIFY="SYMBOL:EXCHANGE,..."` names stored symbols. The full run
switches the platform into analyzer mode for its order suites; the probe
covers the same chart ground without them.

## 3. Visual check in Chrome

Load the Claude in Chrome tools in one ToolSearch call (tabs_context_mcp,
navigate, computer, find, javascript_tool, read_console_messages,
browser_batch). If /trading redirects to /login, stop and ask the user to
sign in. **Never click Sign in on an autofilled password.**

Per sample: navigate to its URL, hover off the chart, wait 5s, screenshot,
wait 8s, zoom the right price axis `[1380,40,1500,620]`.

- **Move the mouse off the chart first** (the bottom status bar, about `[1100,660]`). The header OHLC follows the bar under the pointer; a pointer left over the chart once showed an old bar as an apparent 105-point jump.
- Read the live price label twice. It should change, or a new bar should form. A thinly traded contract (BSE equity, BFO, weekly CDS) may not move: report it as thin, not a failure. Outside market hours nothing moves.
- Read the console with a pattern (`error|invalid|fail|candle`). Tracking starts on the first read.

### Every interval

Every interval on every exchange is too many to click (TradeSmart: 17 intervals on 8 exchanges). Use
`references/interval-runner.js`:

- The interval is `localStorage['oa-trading-p0-interval']`. The symbol must come from the URL: a saved layout overwrites the stored symbol on reload.
- `javascript_tool` is cut off at 45s, so the runner schedules itself from a timer, loads each case in a same-origin iframe, and records "ok" or the text of the chart's state overlay (`data-chart-state` empty or error) in `window.__qaResults`. Poll it with `browser_batch` waits, keeping each batch under about 80s or the extension times out.
- Trust the page text, not a screenshot taken at 4 to 6s: that can catch the chart still loading, or the previous chart.
- The runner snapshots every `oa-trading-*` key before it starts, because the iframe saves its symbol, interval and layout where the trader's chart reads them. Screenshot every failure at a readable scale, then call `window.__qaRestore()` and reload the tab: the trader's symbol, interval and layout come back.

## Known to be fine (do not report)

- Volume on the bar still forming stays 0 until the chart's history refresh: the depth stream carries none (`terminal.ts` reconciles on refresh). The forming bar's open can jump once at that refresh.
- NSE and BSE cash and index bars go flat from 15:15 to 15:30 on days up to 4 December 2026 (the closing session then); from 7 December 2026 cash trades continuously to 15:30. NFO and BFO run to 15:45 in `market_timings`, and an index future or option stops at 15:30 on its expiry day, so its bars that day end there.
- "No data for X on 1m" for a contract with zero volume and OI. The runner records it as the overlay's text; judge it against the contract.
- W, M, Q and Y of a recently listed futures contract have only a few bars; an equity's monthly chart can show an unadjusted bonus or split.

## Defects to report

- "Could not load X on <interval>": name the source interval and the first out-of-session bar (the probe gives both).
- Bars before the open or at or after the close (HS-23, the probe).
- A daily candle with a zero open, high or low, usually the broker's "append today's candle from quotes" path copying an untraded contract's zeros.
- A price label that never updates on a liquid contract.
- A "Could not load" or "No data" message that leaves the previous symbol's chart, header and order buttons live beneath it (frontend).

## Report

A table: exchange, symbol, intervals that load, intervals that fail (with the
message), live price (yes, no, thin), other defects. Then each defect with the
symbol, interval, exact bar values and the likely file.

## Findings so far

- 2026-12-04, TradeSmart: everything streamed on all 8 exchanges. 2m failed on NSE, BSE, both indices, BFO and CDS; 45m and 3h on BSE, BSE index and CDS; 4h on CDS. Causes: Muhurat bars outside 14:20 to 15:30 (NSE 1m from 14:05, BSE from 14:13 plus 14:15 bars at 15m and 1h, CDS to 15:39) and BFO's 09:09 to 09:12 pre-open and 15:41 bars; also an untraded weekly USDINR's daily candle with open and low 0. The fix in `broker/tradesmart/api/data.py` (#2568) cleared the out-of-session bars. Shoonya and Zebu run the same broker platform: check them.
- Historify held RELIANCE 1m with two mid-minute timestamps (11 May 2026, 13:32:20 and 13:44:11), and bars that differ by about a tick from TradeSmart's, most likely downloaded under another broker.
