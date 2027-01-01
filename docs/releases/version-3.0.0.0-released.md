# Version 3.0.0.0 Released

**Date: 1st January 2027**

**This release shows which strategy holds each position, order and trade, in Live and in the Sandbox. Your bots now answer on Slack and Discord as well as Telegram and WhatsApp, each bot has one approval level for all its tools, and a usage page shows what your bots cost and who started the work. One button takes an AI engine through its setup, Grok Build joins the engines on Linux and Docker, and the assistant can draw a whole dashboard. Depth reaches 200 levels on Dhan and 30 on Upstox. A stop-loss exit is never sent twice, the Sandbox handles crypto contract sizes and fractions, and the live data of ten brokers now checks the broker's certificate before it sends your login.**

This is the first release after 2.0.4.4, with 56 commits since that release, excluding automated frontend build commits and including this release. It builds on the v3 look of 2.0.4.4:
- **Books:** Positions, Order Book and Trade Book name the strategy or the page behind every row, and filter by it. A strategy's Live and Sandbox figures are counted apart, and its position ends when you close it.
- **Agent:** Slack and Discord, approval levels, usage meters, one-button engine setup, the Grok Build SDK engine, dashboards and Exa web search.
- **Trading safety:** stop-loss exits, orders with an unclear answer at Paytm, IIFL Capital and CoinDCX, and the Sandbox's margin, stops and settlement.
- **Brokers:** deeper market depth on Dhan and Upstox, Nubra's new market data service, seconds charts and OCO orders on Firstock, and fixes for Fyers, Kotak, Shoonya and Dhan.
- **Rules of the exchanges:** NSE's freeze limits of December 2026, BSE's charges from 1 January 2027 and the 2027 holidays.

**To upgrade**
- **Look at your stops on the Scalping page before you update.** A stop that the page showed but nothing watched is watched after the update, and it fires at once if the price is already beyond it.
- **Update now if you use Nubra.** Its old market data service ended on 31 December 2026, and quotes, charts and live prices do not work without this release.
- **Update soon if you use live data from 5paisa, Alice Blue, Angel One, Firstock, Fyers, INDmoney, Motilal Oswal, mStock, Upstox or Zerodha**, or if you import Parquet files that others made. Both had a security hole that this release closes (Security below).
- **Migrations:** run `cd upgrade && uv run migrate_all.py` (Docker runs it at start), then restart OpenAlgo. Five migrations are new: approval levels, where a saved report to Slack or Discord goes, the Sandbox's contract sizes, its touched stops, and Live and Sandbox apart in the strategy book. `migrate_qty_freeze.py` replaces `migrate_qty_freeze_nov_2026.py`, the holiday migration adds 2027, and `migrate_agent.py` adds one column for the usage page. Each one is safe to run twice, and your holidays, bots and chats stay as you set them. So do your freeze limits, except that on this first run one equal to a limit OpenAlgo shipped before counts as OpenAlgo's own.
- **Python packages:** `orjson` is removed, `pyarrow` moves to 26.0.1, `kaleido` to 1.5.2 and `choreographer` to 1.4.0. The normal update installs them. On an Ubuntu server run `update.sh` a second time, because the first run does not remove the old `orjson` yet. A strategy of your own that imports `orjson` needs Python's `json` instead. The web pages come already built.
- **Download the master contract again** on Firstock, Kotak, Nubra and Shoonya. It brings back symbols that were missing and corrects types and tick sizes.
- **Daily data in Historify:** daily Firstock candles downloaded before this release carry the wrong date, and some of Dhan's have a close outside their high and low. Delete them and download them again.
- **Strategies used in both modes:** new trades count in Live or in Sandbox only. A position with orders from both, or with no record left, goes on counting in both until you say which it was, in the notice on the Positions page.
- **The charting page has moved** from `/trading` to `/charts`. Old links and bookmarks still open it.
- **Sandbox:** resting orders that had lost their margin get it back at the next start, so the available balance can drop. A stop-limit order already open when you update waits for its trigger once more. Close positions and cancel orders in a fraction of a coin before you go back to 2.0.4.4, which cannot read them.
- **The Positions CSV export has a new Strategy column** after Product. A script that reads the file by column number needs the new order.

**Highlights**

- **Positions by strategy (#2972)**: a Strategy column names who holds each position, a strategy or the page of OpenAlgo you ordered from, and Settings groups or filters by it. Two strategies that cancel each other out at the broker keep their own shares. A figure that OpenAlgo's own orders do not explain shows `--`, not a guess. Close asks first when a strategy and something else share the position, and never acts in the other mode.
- **Order Book and Trade Book by strategy (#2996)**: the same names and the same filter in both books, off until you choose one, and in the CSV export.
- **Live and Sandbox apart, and positions that end (#2972)**: the Strategy P&L node in Flow counts new trades in the mode they were sent in, no longer Sandbox and Live together. Closing a position on the Positions page ends it for every strategy that held it, where the broker sends OpenAlgo its order updates (see Known limits), and an intraday position ends with its day.
- **Slack and Discord (#2887, #2915)**: talk to your bots in a direct message, approve or deny a call from its buttons and receive reports there. Neither needs a public address. A card or a question is answered only by the account and in the chat it was sent to.
- **One approval level per bot (#2886)**: Ask for approval, Approve for me or Full access, for every tool, and a chat can choose its own. Orders keep their own approval at every level. Every existing bot works as before.
- **Usage page (#2885)**: Agent settings, Usage shows each week's tokens and spend by who started the work (you, a routine, a chat app) and by bot. `usage` answers with it in every chat app, and a routine can send it every week.
- **One button takes an engine through its setup (#2892, #2930)**: it always does the step still missing, up to the safety check. OpenCode is downloaded for you; Claude Code, Codex and Antigravity are still installed with their maker's own command, which the card shows. An engine that passes is in the model menu at once; the "Use for chats" switch is gone.
- **Grok Build SDK, a new engine (#2883)**: the Agent on a paid Grok Build plan through Grok Build's own SDK, with sign-in from the browser. It is for Linux and Docker, on Linux kernel 6.7 or newer, and has no order tools. It does not start on Windows yet and is not available on macOS (see Known limits).
- **Dashboards in the chat (#2884, #2888)**: headline numbers, donuts, rankings, maps, heatmaps and before-and-after charts in one view. A number nobody read is always labelled, and market figures are never typed in. A view that would draw blank is refused, and the assistant is told what to correct.
- **Exa for web search (#2999)**: one key finds pages, reads them and answers a question with its sources. The providers are listed by name, and the page says which one really answers.
- **200-level depth on Dhan (#2899) and 30-level depth on Upstox (#2898)**: with Dhan's Data APIs Pro plan and Upstox Plus, on NSE and NFO.
- **A stop on the Scalping page sends its exit once (#2909)**: when the broker's answer is lost or unclear, OpenAlgo no longer sends the exit again, which could leave you in a new position the other way. It tells you, on every page and in the chat apps where you have order alerts on, how much went out and what to check. A large exit that went out in part is finished, not repeated.
- **Every stop on the page is watched (#2925)**: also after a switch between Live and Sandbox, after a broker login and after a restart.
- **An order with an unclear answer goes out once (#2910)**: at Paytm, IIFL Capital and CoinDCX, which used to repeat it. The message says to check the order book.
- **The live feed keeps a message that arrives as its wait ends (#3039)**: a price, an order update or a device's sign-out that arrived at that moment was thrown away. It happened between messages a fraction of a second or more apart, and we saw it on Windows. Order placement requests do not travel on this feed, but a stop on the Scalping page, or anything else that follows live prices, could react one price later.
- **A sturdier Sandbox (#2891, #2908)**: resting orders keep their margin, reversals hold the right margin and a triggered stop-limit order fills. Crypto contracts use their contract size, full price and fractions of a coin, and settle at 17:30 IST.
- **NSE freeze limits (#2997)**: BANKNIFTY is 600, down from 900, and FINNIFTY 1,200, down from 1,800. 125 F&O stocks change, and 36 new symbols have a limit. NSE's list for January comes out after December's last trading day and is not in this release.
- **BSE charges from 1 January 2027 (#2998)**: Sensex and Bankex options cost more and BSE shares cost less. The Sandbox, its calculator and the charges API switch by themselves on that day.
- **2027 market holidays (#2968)**: on every exchange, with MCX's evening sessions. A day on which only currency closes no longer closes the other exchanges.
- **Charts, a shorter account menu and a calmer frame (#2958, #2962, #2963)**: the charting page is called Charts, the side rail folds from its top, scroll bars show only while you scroll, and the striped line in Sandbox mode is gone.
- **Firstock (#3009)**: charts with 1 to 30 second candles, OCO orders, live order updates, faster long history with open interest, a feed that recovers by itself, and the reason when an order is refused. Firstock keeps the seconds candles of the last two market days only and shares no list of OCO orders.
- **Nubra (#2902, #2928)**: moved to Nubra's Market Data V2 before the old service ended on 31 December 2026. Index prices and option open interest stay after the close, and holdings show their quantity and price.
- **Fyers (#2880, #2896, #2940)**: the option chain shows the prices of the expiry you ask for, where a later expiry showed the nearest one's. Ten-year daily charts of futures load. In the GTT book each OCO leg stays with its own trigger, so a limit is no longer shown and sent again against the wrong one.
- **Kotak (#2881)**: contracts whose number another exchange also uses are kept, such as NATURALGAS futures on MCX and 1,107 currency contracts.
- **Dhan (#2935)**: Daily and Weekly charts of futures such as CRUDEOIL, GOLDM and NIFTY load again. Monthly charts of MCX contracts still do not.
- **Shoonya (#3000, #3001)**: SENSEX50 contracts are no longer stored as SENSEX, tick sizes on NSE and BSE are right, currency candles read in rupees, and the 2m, 45m and 3h charts load.

**Security**

- **Live data of ten brokers checks the broker's certificate (#3003)**: 5paisa, Alice Blue, Angel One, Firstock, Fyers, INDmoney, Motilal Oswal, mStock, Upstox and Zerodha. These connections accepted any certificate, so someone able to intercept the connection could have received your broker login and sent false prices (GHSA-f33w-773j-pxxv). Every feed address of these brokers had a valid certificate on 30 December 2026; it was not tried with a login at each of them. If live data stops after the update and the log says "certificate verify failed", check the server's date and time first.
- **Parquet import (#3006)**: a crafted Parquet file could crash OpenAlgo or run code on its computer. `pyarrow` 26.0.1 closes this (GHSA-9v8h-qqgm-4m35).
- **orjson removed (#2901)**: it has known vulnerabilities, one of them critical, and no fixed release.
- **Web packages (#2889, #2901, #3008)**: axios 1.22.0, ws 8.23.4, parse5 8.1.1, probe-image-size 7.5.0, domutils 4.1.2 and postcss-selector-parser 7.2.1.

**Known limits**

- **Grok Build SDK** does not start on Windows yet, because the boundary OpenAlgo puts around it is stricter than Grok Build's package can run in. On macOS it is not offered. On Linux it needs kernel 6.7 or newer, which Ubuntu 22.04 and Debian 12 do not start with, and it has not yet been tried there with a paid account: its Test button tells you whether it runs. The other engines work as before.
- **Flow's Options Order and Multi-Leg nodes use one lot size per underlying.** While the exchange lists two for the same one, as it does after it revises them, the order can be refused or be for another quantity than you asked. Check the quantity in the Sandbox first. A correction is prepared for a later release.
- **Close All in Live** closes your positions, but the strategies that held them still show an intraday position until the day ends, and any other after that. Close on a single position ends it for its strategies, but not in Live at a broker that sends OpenAlgo no order updates: CoinDCX, CompositEdge, Delta Exchange, Dhan Sandbox, 5paisa XTS, HDFC Securities, HDFC Sky, IBulls, IIFL, JainamXTS, mStock, Paytm Money, Rupeezy and Wisdom Capital. There, check an exit built on the Strategy P&L node after you close by hand.
- **The Sandbox calculator** takes no symbol, so it charges every BSE option as a Sensex or Bankex one. Sandbox trades and the charges API charge each by its own rate, except Sensex 50 options at Zebu, which pay the Sensex rate.
- **Historify's Parquet import** stores candles in January 1970 when their date column is kept in milliseconds or microseconds. Give the file a `timestamp` column of whole seconds (Unix time) instead.
- **Diwali, 29 October 2027**, is marked closed until the exchanges announce the Muhurat timings.

**Contributors**

- **@marketcalls** - strategy names in Positions, Order Book and Trade Book, Slack and Discord, approval levels, usage page, engine setup, Grok Build SDK, dashboards, Exa, the Scalping stops, the Sandbox corrections, the certificate checks, freeze limits, charges and holidays, the frame and Charts, dependencies, tests and the release.
- **@Kalaiviswa** - 30-level depth on Upstox (#2898) and 200-level depth on Dhan (#2899), Nubra Market Data V2 and prices after the close (#2928, #2902), Firstock (#3009), Shoonya (#3000, #3001), Fyers history and option chain (#2896, #2880), Kotak (#2881), Dhan candles (#2935, reported in #2805), and the documentation (#2894, #2904).
- **@punksterlabs** - Sandbox stop-loss orders (#1704), contract size (#1628), orders table migration (#1703) and crypto settlement time (#1659), merged through #2891 and #2908.
- **@dmchandru (Chandru Dhanasekar)** - margin of resting Sandbox orders (#2282), merged through #2891.
- **@vivek386sx (Vivek)** - cancelling very small Sandbox orders (#2802), merged through #2891.
- **@vivek-darsanapu** - margin of delivery buys at settlement (#2412), merged through #2891.
- **@jay23606 (Jay)** - Fyers OCO legs kept with their triggers (#2940).
- **@santhiprakash (Santhi Prakash)** - tests that no longer disturb each other (#2751), reported by **@aakash-code** (#2544).
- **@sbt987 (BZ)** - reported the instrument types at Shoonya (#2990).
- **@venugopalreddy22169-a11y** - reported fractional crypto quantities in the Sandbox (#2903).
- **Lukasz Mikula of Monethic** - reported the missing certificate checks (GHSA-f33w-773j-pxxv).

**Links**

- Repository: https://github.com/marketcalls/openalgo
- Documentation: https://docs.openalgo.in
- Python SDK: https://pypi.org/project/openalgo/
- Discord: https://www.openalgo.in/discord
- YouTube: https://www.youtube.com/@openalgo
- Issues: https://github.com/marketcalls/openalgo/issues

The full list of changes is in [CHANGELOG.md](../CHANGELOG.md).
