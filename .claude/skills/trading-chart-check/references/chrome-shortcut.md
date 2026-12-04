# Claude in Chrome shortcut: /trading check

The same check, saved as a shortcut inside the Claude in Chrome extension so
it can run from the browser's side panel without Claude Code. The extension
cannot run the probe script, so the shortcut covers the visual part only;
the data checks are `scripts/probe.py` and the TR-* and HF-* rows of
`docs/audit/qa_audit/broker/broker-qa-audit-checklist.md` (sections 5.1 and
5.2, run by `qa_sandbox.py`).

To install: open the Claude in Chrome side panel, create a shortcut (for
example `/trading-check`), and paste the prompt below.

```text
Validate the OpenAlgo /trading chart terminal across every supported exchange for the logged-in broker. Read-only: never place, modify or cancel an order, and leave One-Click off.

Setup
- Open http://127.0.0.1:5000/trading. If it redirects to /login, stop and ask me to sign in.
- Read the broker badge in the top-right toolbar.
- Load each symbol directly: http://127.0.0.1:5000/trading?symbol=<SYMBOL>&exchange=<EXCHANGE>

Samples (one or more per exchange; replace expiries with the nearest live ones)
- NSE: RELIANCE, SBIN
- BSE: RELIANCE
- NSE_INDEX: NIFTY, BANKNIFTY, FINNIFTY, INDIAVIX
- BSE_INDEX: SENSEX, BANKEX
- NFO: nearest NIFTY future, nearest BANKNIFTY future, a near-ATM weekly NIFTY call
- BFO: nearest SENSEX future
- CDS: nearest monthly USDINR future (weekly contracts are often untraded)
- MCX: nearest CRUDEOIL future, a GOLDM future
- Skip any exchange the broker does not support.

For each symbol
1. Move the mouse off the chart, onto the bottom status bar. The header OHLC follows the bar under the pointer, so a pointer over the chart gives false readings.
2. Wait 5 seconds. Confirm candles render, the header shows the right symbol and exchange, and there is no "No data", "Could not load" or "invalid candle" message.
3. Read the live price label on the right price axis. Read it again 8 to 10 seconds later. It should change, or a new bar should form. A thinly traded contract (BSE equity, BFO, weekly CDS) may not move; say so instead of failing it.
4. Check every interval in the timeframe dropdown: 1m 2m 3m 5m 10m 15m 30m 45m 1h 2h 3h 4h D W M 3M 12M. The interval can be set with localStorage key oa-trading-p0-interval and a reload. An "Unknown source candle boundaries" message means a bar outside the market session in the history the chart builds that interval from.
5. On D, look for a candle that runs down to 0, which flattens the whole price scale.
6. Check the browser console for errors.
7. Afterwards put the chart back on the symbol and interval it showed before you started.

Known to be fine (do not report)
- Volume on the bar still forming stays at 0 until the chart's periodic history refresh. The live stream carries no volume.
- NSE equity and index bars go flat from 15:15 to 15:30 (closing session). The NFO and BFO session runs to 15:40.
- The open of the bar still forming may jump once when the history refresh fixes it.
- Weekly, monthly and yearly charts of a recently listed futures contract have only a few bars.

Defects to report
- "Could not load <symbol> on <interval>" for any interval, with the message's second line.
- A daily candle with an open or low of 0.
- A price label that never updates on a liquid contract.
- A "Could not load" or "No data" message that leaves the previous symbol's chart, header and order buttons showing behind it.

Report
A table with columns: exchange, symbol, intervals that load, intervals that fail (with the message), live price moving (yes/no/thin), other defects.
```
