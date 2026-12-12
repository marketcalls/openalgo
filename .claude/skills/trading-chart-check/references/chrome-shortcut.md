# Claude in Chrome shortcut: /trading check

The same check, saved as a shortcut inside the Claude in Chrome extension so
it can run from the browser's side panel without Claude Code. The extension
cannot run the probe script, so the shortcut covers the visual part only; the
data checks are `scripts/probe.py` and the TR-* and HF-* rows (sections 5.1 and 5.2) of
`docs/audit/qa_audit/broker/broker-qa-audit-checklist.md`, run by
`qa_sandbox.py`.

To install: open the Claude in Chrome side panel, create a shortcut (for
example `/trading-check`), and paste the prompt below. Start it from a tab that
already shows /trading on the OpenAlgo server to check: the prompt uses that
tab's origin, so another host or port works unchanged.

```text
Validate the OpenAlgo /trading chart terminal across every exchange the logged-in broker supports. Read-only: never place, modify or cancel an order, and leave One-Click off.

Setup
- Use the origin of the current tab (for example http://127.0.0.1:5000) as <ORIGIN> everywhere below. If the tab is not on /trading, open <ORIGIN>/trading. If it redirects to /login, stop and ask me to sign in.
- Before changing anything, record what the chart shows now: the symbol and exchange in the toolbar, and the value of localStorage key oa-trading-p0-interval (it may be absent). You put these back at the end.
- Read the broker badge in the top-right toolbar.
- Find the exchanges the broker supports: open the symbol search and note the segment chips it shows (Index, Cash, F&O, Currency, Commodity, Crypto). The chips name segments, not exchanges, so take each segment's exchanges from the samples below (Cash: NSE, BSE; F&O: NFO, BFO; Currency: CDS, BCD; Commodity: MCX, NCDEX, NCO; Index: the _INDEX exchanges), or ask me for the supported_exchanges list in broker/<name>/plugin.json. Every exchange needs at least one sample; an exchange you cannot find a tradeable symbol for is reported as untested, never as passing.
- Load each symbol directly: <ORIGIN>/trading?symbol=<SYMBOL>&exchange=<EXCHANGE>

Samples (replace expiries with the nearest live ones)
- NSE: RELIANCE, SBIN
- BSE: RELIANCE
- NSE_INDEX: NIFTY, BANKNIFTY, FINNIFTY, INDIAVIX
- BSE_INDEX: SENSEX, BANKEX
- NFO: nearest NIFTY future, nearest BANKNIFTY future, a near-ATM weekly NIFTY call
- BFO: nearest SENSEX future
- CDS: nearest monthly USDINR future (weekly contracts are often untraded)
- MCX: nearest CRUDEOIL future, a GOLDM future
- Any other supported exchange (BCD, NCDEX, NCO, MCX_INDEX, GLOBAL_INDEX, CRYPTO and so on): its most liquid contract, or the nearest future, from the symbol search.

For each symbol
1. Move the mouse off the chart, onto the bottom status bar. The header OHLC follows the bar under the pointer, so a pointer over the chart gives false readings.
2. Wait 5 seconds. Confirm candles render, the header shows the right symbol and exchange, and there is no "Could not load" or "invalid candle" message. "No data for <symbol> on 1m" is fine for a contract with no volume and no open interest.
3. Read the live price label on the right price axis. Read it again 8 to 10 seconds later. It should change, or a new bar should form. A thinly traded contract (BSE equity, BFO, weekly CDS) may not move, and nothing moves outside market hours; say so instead of failing it.
4. Check every interval the timeframe dropdown offers (it depends on the broker; for TradeSmart: 1m 2m 3m 5m 10m 15m 30m 45m 1h 2h 3h 4h D W M Q Y; Q and Y are a quarter and a year). The interval can be set with localStorage key oa-trading-p0-interval and a reload. An "Unknown source candle boundaries" message means a bar outside the market session in the history the chart builds that interval from.
5. On D, look for a candle that runs down to 0, which flattens the whole price scale.
6. Check the browser console for errors.

Finally, put the chart back: load <ORIGIN>/trading?symbol=<recorded symbol>&exchange=<recorded exchange>, and set oa-trading-p0-interval back to the recorded value, or remove the key if it was absent. Reload and confirm the chart shows what it showed before.

Known to be fine (do not report)
- Volume on the bar still forming stays at 0 until the chart's periodic history refresh. The live stream carries no volume.
- NSE and BSE cash and index bars go flat from 15:15 to 15:30 on days up to 4 December 2026 (the closing session then); from 7 December 2026 cash trades continuously to 15:30. The NFO and BFO session runs to 15:45, and an index future or option stops at 15:30 on its expiry day, so its bars that day end there.
- The open of the bar still forming may jump once when the history refresh fixes it.
- Weekly, monthly and yearly charts of a recently listed futures contract have only a few bars.

Defects to report
- "Could not load <symbol> on <interval>" for any interval, with the message's second line.
- A daily candle with an open, high or low of 0.
- A price label that never updates on a liquid contract during market hours.
- A "Could not load" or "No data" message that leaves the previous symbol's chart, header and order buttons showing behind it.

Report
A table with columns: exchange, symbol, intervals that load, intervals that fail (with the message), live price moving (yes/no/thin/closed), other defects. Then list every supported exchange you could not test.
```
