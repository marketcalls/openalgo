# Changelog

All notable changes to OpenAlgo will be documented in this file.

Each release adds a stanza here summarising what changed and who contributed.
The full notes for a release, with commit SHAs and the reasoning behind
each fix, live in [docs/releases](releases/).

## [Unreleased]

### Security

- **On server installs, the sign-in and API limits count each visitor on their
  own.** All visitors shared one limit there, so failed sign-ins by one could
  keep the trader out until the limit ran off. An IPv6 /64 network counts as
  one visitor.
- **Failed sign-ins and wrong 6-digit codes also count for the account as a
  whole**, on every install, so that many addresses together get no more
  guesses. Nobody can use this limit to keep you out: a browser you signed in
  with has a count of its own, and the limit does not apply at an address you
  signed in from during the last 30 days.
- **After you change to a crypto broker, logins to the broker before it end at
  the daily expiry.** They stayed signed in for as long as the crypto broker
  was. The crypto broker's own login still runs past the expiry, and ending an
  old one never ends it.

### Fixed

- **A change of broker that does not go through leaves you on the broker you
  are logged in to.** The page showed that broker login as expired.
- **A phone or second browser left open overnight no longer ends the broker
  login you are just completing** in the morning.

### Action needed

- **If two computers on different internet connections send orders through the
  same server**, each now has its own `ORDER_RATE_LIMIT` (10 per second by
  default), where they shared one before. Lower it if your broker counts them
  together.
- **If you set up the reverse proxy yourself**, each visitor gets their own
  limits only with `TRUST_PROXY_HEADERS = 'TRUE'` and a proxy that sets
  `X-Real-IP`. Our install scripts do both.

## [3.0.0.1] - 2027-01-02

### Security Update

6 commits since 3.0.0.0, including this release. The full notes are in
[version-3.0.0.1-released.md](releases/version-3.0.0.1-released.md).

### Security

- **A replaced API key stops working in the live feed too** (#3041). On Docker
  and server installs the live feed kept accepting the old key for up to 10
  hours and left its connections open (GHSA-99qw-p3w3-g75w). Stops, strategies
  and Sandbox orders keep their prices: OpenAlgo's own connection signs in again
  with the new key, with the same short pause as after a broker login.
- **A login from before the daily 3 AM IST expiry no longer gets the API key**
  (#3041). A copied old login cookie could still read it, directly or through a
  broker login (GHSA-w68v-6xcm-mq57).
- **On server installs, a visitor can no longer pass the IP ban list or the
  webhook IP allowlist with a header of their own** (#3040). It could name any
  address, and the login records showed that one (GHSA-c33p-3pm9-m7pm). The
  limits that stay are in [IP Security](design/23-ip-security/README.md).

### Action needed

- **Your own programs on the live feed need the new key** after you replace your
  API key. Open pages reconnect by themselves; reload `/charts`.
- **Check your server if something other than Cloudflare stands in front of
  nginx**, such as a load balancer or a tunnel in its own container: name it in
  nginx, or every visitor is seen as that one address. A tunnel on the same
  machine as nginx needs nothing.
- **If you set up your own reverse proxy**, it must send `X-Real-IP` itself, as
  the nginx configuration of the install scripts does.
- There are no migrations and no new settings.

### Brokers

- **Fyers:** a symbol subscribed together with an index gets its live prices
  (#2932). Some could stay without any while OpenAlgo reported success. The live
  price of an index is unchanged.
- **Angel One:** the trade book shows the quantity of a fill again (#3044). It
  showed 0 for every fill.

### Agent

- **SerpApi is a web search provider** in Agent settings, Web search (#3029). It
  finds pages through Google and does not read a page or answer a question. It is
  asked after Tavily, Exa, Firecrawl and TinyFish unless you choose it, and not
  used until you store a SerpApi key.

### Dependencies

- No dependencies changed.

### Contributors

- **@marketcalls**, **@rahuldhangar** (#2932), **@ilyazub** (#3029) and
  **@Shreyasss91** (#3044). **@Sadhanandhann** and **@patelharsh9044** found the
  Fyers fault first (#2274, #2357).
- **@0xluk3** (Lukasz Mikula of Monethic) and **@VivekVardhanArrabelli** (Vivek
  Vardhan) reported the security issues.

## [3.0.0.0] - 2027-01-01

### Strategy Books, Chat Apps and Engines Release

56 commits since 2.0.4.4, excluding automated frontend build commits and
including this release. Full notes:
[version-3.0.0.0-released.md](releases/version-3.0.0.0-released.md).
Positions, Order Book and Trade Book name the strategy behind every row; the
agent answers on Slack and Discord, has one approval level per bot, a usage
page and one button for engine setup; stop-loss exits, unclear orders and the
Sandbox are safer; and the live data of ten brokers checks the broker's
certificate. Run `cd upgrade && uv run migrate_all.py`: it runs five new
migrations and brings the freeze limits and the holidays up to date.

### Highlights

- **Books:** which strategy holds each position (#2972) and sent each order
  and trade (#2996), in Live and in Sandbox, with a filter, and a strategy's
  Live and Sandbox figures counted apart.
- **Agent:** Slack and Discord (#2887, #2915), approval levels (#2886), a
  usage page (#2885), one-button engine setup (#2892, #2930), Grok Build SDK
  on Linux and Docker (#2883), dashboards (#2884, #2888) and Exa (#2999).
- **Trading safety:** a Scalping stop sends its exit once (#2909) and every
  stop on the page is watched (#2925); an order with an unclear answer goes
  out once at Paytm, IIFL Capital and CoinDCX (#2910); the Sandbox keeps
  margins right and handles crypto contracts (#2891, #2908); the live feed no
  longer loses a message that arrives as its wait ends (#3039).
- **Brokers:** 200-level depth on Dhan (#2899), 30-level depth on Upstox
  (#2898), Nubra's Market Data V2 (#2928), Firstock seconds charts, OCO orders
  and order updates (#3009), and fixes for Fyers, Kotak, Dhan and Shoonya.
- **Exchange rules:** NSE freeze limits of December 2026 (#2997), BSE charges
  from 1 January 2027 (#2998) and the 2027 holidays (#2968).
- **Security:** certificate checks on the live data of ten brokers (#3003), a
  safer Parquet reader (#3006) and orjson removed (#2901).

### Action needed

- **Look at your stops on `/scalping` before you update.** One that was shown
  but not watched is watched after the update, and it fires at once if the price
  is already beyond it.
- **Update now if you use Nubra:** its old market data service ended on
  31 December 2026.
- **Update soon** if you use live data from 5paisa, Alice Blue, Angel One,
  Firstock, Fyers, INDmoney, Motilal Oswal, mStock, Upstox or Zerodha, or
  import Parquet files that others made.
- **Master contract:** download it again on Firstock, Kotak, Nubra and
  Shoonya, to get missing symbols and corrected types and tick sizes.
- **Historify:** delete daily Firstock candles downloaded before this release,
  which carry the wrong date, and download them again. The same goes for daily
  Dhan futures whose chart does not load.
- **orjson:** a strategy of your own that imports it needs Python's `json`. On
  an Ubuntu server run `update.sh` twice, because the first run does not remove
  the old package yet.
- **Strategies used in both modes:** say on the Positions page whether an older
  position was Live or Sandbox. Until then it counts in both.
- **Sandbox:** resting orders that had lost their margin get it back at the
  next start, so the available balance can drop.
- **Positions CSV:** a Strategy column follows Product.

### Known limits

- Grok Build SDK does not start on Windows yet and is not offered on macOS. On
  Linux it needs kernel 6.7 or newer and has not yet been tried with a paid
  account; its Test button tells you whether it runs.
- Flow's Options Order and Multi-Leg nodes use one lot size per underlying.
  While the exchange lists two for the same one, the order can be refused or
  be for another quantity than you asked: check it in the Sandbox first.
- Close All in Live does not end each strategy's own position, and at a broker
  that sends OpenAlgo no order updates neither does Close.
- Historify's Parquet import stores candles in January 1970 when their date
  column is kept in milliseconds or microseconds. Give the file a `timestamp`
  column of whole seconds instead.
- Monthly charts of MCX contracts do not load at Dhan.
- NSE's freeze limits for January come out after December's last trading day
  and are not in this release.

### Dependencies

- Python: `pyarrow` 23.0.1 to **26.0.1**, `kaleido` 1.3.0 to **1.5.2**,
  `choreographer` 1.3.0 to **1.4.0**; `orjson` removed. No package is added.
- Frontend: axios **1.22.0**, ws **8.23.4**, probe-image-size **7.5.0**,
  postcss-selector-parser **7.2.1**, domutils **4.1.2**, hast-util-from-html
  **2.1.0** (for parse5) and TypeScript **7.1.2** (#2877, #2889, #2901, #3008).
  They come already built.

### For contributors

- Tests keep each file's rate limiter hits and module stores inside the file
  (#2751); the platform checks may take 40 minutes (#2978); tests no longer
  reach Nubra or a broker or depend on an expired contract (#2905, #2907,
  #2927, #2933, #3005); eval follow-ups (#2878); and the Grok Build SDK,
  Firstock GTT and Sandbox tests run on every system GitHub checks, with what
  does not start on Windows yet kept as a known failure (#3012).

### Contributors

- **@marketcalls**: strategy names in the books, Slack and Discord, approval
  levels, usage page, engine setup, Grok Build SDK, dashboards, Exa, the
  Scalping stops, the Sandbox corrections, the certificate checks, freeze
  limits, charges, holidays, the frame and Charts, dependencies and the
  release.
- **@Kalaiviswa**: Upstox and Dhan depth (#2898, #2899), Nubra (#2902, #2928),
  Firstock (#3009), Shoonya (#3000, #3001), Fyers (#2880, #2896), Kotak
  (#2881), Dhan candles (#2935, reported in #2805) and the documentation
  (#2894, #2904).
- **@punksterlabs**: Sandbox stop-loss orders, contract size, orders table and
  crypto settlement (#1704, #1628, #1703, #1659).
- **@dmchandru (Chandru Dhanasekar)**: margin of resting Sandbox orders
  (#2282).
- **@vivek386sx (Vivek)**: cancelling very small Sandbox orders (#2802).
- **@vivek-darsanapu**: margin of delivery buys at settlement (#2412).
- **@jay23606 (Jay)**: Fyers OCO legs kept with their triggers (#2940).
- **@santhiprakash (Santhi Prakash)**: tests that no longer disturb each other
  (#2751), reported by **@aakash-code** (#2544).
- **@sbt987 (BZ)**: reported the instrument types at Shoonya (#2990).
- **@venugopalreddy22169-a11y**: reported fractional crypto quantities (#2903).
- **Lukasz Mikula of Monethic**: reported the missing certificate checks
  (GHSA-f33w-773j-pxxv).

### Usage page for the agent

- **Agent settings, Usage** shows each week's tokens, runs and spend, by who
  started the work (you, a routine, a chat app) and by bot, with the month's
  spend beside them. A week starts on Monday, India time.
- **What a plan covers is kept apart** from what you pay per token.
- **`/usage`** answers with it on Telegram and WhatsApp, and `usage` on Slack
  and Discord. A routine can send the report every week.
- **Upgrade from 2.0.4.4:** nothing to do. Usage from before the update shows
  as Not recorded, because OpenAlgo did not keep who started it. Only an engine's
  safety tests count as yours.

### Fyers: option chain and OCO orders

- **The option chain shows the prices of the expiry you ask for.** A later
  expiry showed the last price, open interest and volume of the nearest one.
- **In the GTT book each OCO leg stays with its own trigger.** The triggers were
  sorted and the limits were not, so a limit was shown, and sent again on a
  modify, against the wrong trigger (#2936).

### Kotak: contracts missing from the master contract

- **Contracts whose number another exchange also uses are kept.** On 21 December
  2026 that had dropped 48 MCX contracts, NATURALGAS27APR27FUT among them, and
  1,107 currency contracts. Download the master contract again to get them.

### Dhan: daily and weekly charts of futures

- **Daily and Weekly charts load again** for futures such as CRUDEOIL, GOLDM,
  NIFTY and BANKNIFTY. Some of Dhan's candles have a close outside their own
  high and low, and one was enough to stop the chart. The high or low now covers
  the open and close, which stay as Dhan sent them (#2805).
- Daily data already in Historify keeps its bad candles until you delete it and
  download it again.

### Shoonya: symbols, tick sizes and candles

- **SENSEX50 contracts are no longer stored as SENSEX**, and M&M, BAJAJ-AUTO,
  GVT&D, NAM-INDIA and 360ONE keep their full names on BFO.
- **Tick sizes on NSE and BSE are in rupees.** RELIANCE read 0.001 instead of
  0.1.
- **Every NSE and index row has the type EQ**, as OpenAlgo expects, so a search
  by type finds it (#2990).
- **Currency candles read in rupees**, and candles outside the session are left
  out, so the 2m, 45m and 3h charts load.
- **After upgrading:** download the master contract again.

### Firstock: symbols missing from the master contract

- **Symbols that share a token number with another exchange are kept**, among them
  BSE200, BSEAUTO and BSEMETAL. Only the first exchange's symbol used to be stored.
- **Download the master contract again** to get them.

### Firstock: live prices recover and close cleanly

- **A server that does not answer no longer freezes the feed.** Connecting stops
  after 10 seconds without a reply and is tried again. It used to wait for good.
- **Disconnecting always ends the feed**, also in the middle of connecting.
- **Firstock's security certificate is checked** before the login is sent.

### Firstock: a refused order says why

- **The reason Firstock gives is shown**, such as an IP address that is not on its
  list. It used to say only "Failed to place order".
- **A refused order is never reported as placed.**

### Firstock: live order updates

- **Order updates arrive on their own** when an order is accepted, filled,
  rejected or cancelled, on a connection separate from live prices.
- **A fill whose update has no price** is priced from Firstock's order book.
- **An order refused before Firstock creates it**, for example over the IP address,
  sends no update. The reason is in the reply to the order.

### Firstock: charts and history

- **Daily candles carry the right date.** They were dated one day early, so
  Monday's candle showed on Sunday. Daily Firstock data already downloaded in
  Historify has the wrong dates: delete it and download it again.
- **Today's daily candle is there while the market is open**, from the live quote.
- **45m and 4h charts load.** Firstock sends a few candles outside market hours,
  and one was enough to stop the chart.
- **"History contains an invalid candle" is gone.** Days without a trade are left
  out, and a volume below zero is shown as zero.
- **Long ranges load much faster**, in a few requests instead of hundreds.
- **History has open interest** for futures and options. It was always zero.
- **Daily volume of NSE futures and options is in units**, like every other
  interval. It was in lots.
- **The first day asked for is included** in daily candles. It was left out.
- **A failed request is now an error.** It used to leave a gap in the candles, or
  an empty chart, without saying so.
- **4h is no longer offered as a Firstock interval**, because Firstock has none.
  The chart builds its 4h candles from 2h.

### Firstock: trade-to-trade shares and indices have the right type

- **NSE trade-to-trade (BE) shares and all indices are stored as EQ**, as OpenAlgo
  expects. They had types of their own, so a search by type EQ missed them.
  Download the master contract once after updating to correct the saved symbols.

### Firstock: a steadier live feed

- **The feed comes back after a long outage.** It used to stop for good after five
  failed tries, about 20 seconds. It now keeps trying, waiting up to a minute
  between tries, and stops only when Firstock refuses the login.
- **Closing an option chain sends one unsubscribe message** instead of one for
  each symbol.
- **Prices reach the screen faster when many symbols are open.**

### Firstock: seconds charts and OCO orders

- **Charts and the history API have 1s, 5s, 15s and 30s candles**, and 2m and 3h.
  Firstock keeps seconds candles for the last two market days only. A full day of
  1s candles takes 23 requests, so it loads more slowly than other intervals.
- **Do not add up 1s volume.** In a second with no trade Firstock repeats the
  candle before it, volume included, and OpenAlgo passes it on as received.
- **1h and 2h are asked for by the names Firstock now publishes.**
- **OCO orders through the GTT endpoints**: place, modify and cancel a stop-loss
  and a target together. Firstock has no single trigger, so SINGLE is refused.
- **Not available:** a list of OCO orders, because Firstock does not share one. The
  GTT tab says so. Keep the trigger ID to modify or cancel from OpenAlgo, or use
  the Firstock app.
- **Upgrade from 2.0.4.4:** there is nothing to set.

### NSE freeze limits for the indices and every F&O stock

- **The limits are NSE's of December 2026.** The indices follow circular
  NSE/FAOP/77683 (30 November 2026), the stocks NSE's Quantity Freeze file. The
  stock limits OpenAlgo carried until now were a year old.
- **BANKNIFTY is 600, down from 900, and FINNIFTY 1,200, down from 1,800.** That
  is 20 lots in one order for either. NIFTY (1,800), MIDCPNIFTY (2,800),
  NIFTYNXT50 (600) and NIFTYFPI (8,500) stay.
- **55 stocks have a lower limit and 70 a higher one.** SBIN is 22,500, down from
  30,000, and RELIANCE 20,000, up from 15,000. NSE does not take an order above
  its limit, so Charts, Scalping and tools that read `freeze_qty` could send one
  that was too large.
- **36 symbols that are new in F&O have a limit now**, such as ADANIPOWER, SWIGGY
  and GROWW, and LTM and ICICILIFE under their new names. New installs no longer
  carry the 20 that are gone.
- **Upgrade from 2.0.4.4:** run `uv run migrate_all.py` in `upgrade` as with every
  update, then restart OpenAlgo. A limit you set yourself on the Freeze Quantities
  page stays as it is and is listed in the output, and one you deleted stays
  deleted. Only on this first run, one equal to a limit OpenAlgo shipped before is
  taken for OpenAlgo's own. `migrate_qty_freeze.py` replaces
  `migrate_qty_freeze_nov_2026.py`, and `uv run migrate_qty_freeze.py --status`
  shows what it would change.

### Order Book and Trade Book by strategy

- **A Strategy column in both books**, in Live and in Sandbox, says which strategy
  sent each order, or which page of OpenAlgo you placed it from, in the same words
  as the Positions page. **Manual** is an order OpenAlgo has no record of sending.
- **Filter by strategy** in Filters, off until you choose one. The counts follow
  it, and Export writes the strategy as the last column.
- **Cancel All says how many open orders your filters hide**, because it cancels
  those too.
- **An order of Close All reads Square-off**, in Live as in Sandbox. At Fyers,
  CoinDCX, Paytm and Pocketful it reads Manual in Live, because OpenAlgo gets no
  order numbers for it there.
- **Order Book and Trade Book refresh by themselves after Close and Close All in
  Live**, as they did in Sandbox.
- **Upgrade from 2.0.4.4:** there is nothing to set. Orders of the last 30 days
  have their strategy at once.

### The charting page is now Charts, at `/charts`

- **Charts replaces Trading** as the page's name in the side rail, the top bar,
  the phone bar and the tag on an agent chat opened beside the chart. Its
  address is `/charts`.
- **Old links keep working.** `/trading` in a bookmark, a chat or an alert opens
  `/charts` with the symbol, or the agent chat, the link names.
- **Upgrade from 2.0.4.4:** there is nothing to set. Layouts, drawings, studies,
  alerts and watchlists stay as they are.

### A shorter account menu beside the side rail

- **The menu at the top right no longer repeats the side rail.** Beside the rail,
  and on a phone, it holds Profile, API Key, Connected devices and Logout; the
  rail and the phone menu list everything else.
- **With the Top bar style and in the charting terminal it still lists every
  page the bar has no tab for**, now under the rail's headings. No page is
  harder to reach than before.
- **Upgrade from 2.0.4.4:** there is nothing to set. If you opened a page such as
  Holdings or Flow Editor from this menu, it is in the side rail.

### A calmer frame: the fold icon at the top, scroll bars only while scrolling, no striped line

- **The side rail folds from its top.** The icon beside the OpenAlgo name
  replaces **Collapse** at the foot. Folded, the logo turns into the open icon
  under the mouse; click it to open the rail. On a touch screen the open icon
  always shows. The rail stays as you left it, as before.
- **Scroll bars show only while you scroll**, on every page, and hide again a
  moment later. Moving the mouse to a bar's place at the edge shows it too, so
  it can still be dragged. Nothing on the page moves when a bar shows.
- **The striped line along the top edge in Sandbox mode is gone.** The petrol
  colours, the dashed lines and the mode label in the bar still tell a Sandbox
  screen from a live one.
- **Upgrade from 2.0.4.4:** there is nothing to set. Folded, the logo no longer
  leads to the Dashboard; the first icon below it does.

### orjson removed

- **OpenAlgo no longer installs orjson**, which has known vulnerabilities, one
  of them critical (GHSA-x24x-6cph-g679, GHSA-8w9h-qcf8-jg86, GHSA-xx49-6mph-j9xm), and no
  fixed release. Only kaleido, which draws the Telegram `/chart` images, needed
  it; kaleido 1.5.2 with choreographer 1.4.0 does not. The charts look the same.
- **Upgrade from 2.0.4.4:** there is nothing to set. After the normal update
  OpenAlgo no longer uses orjson. Docker, Windows, macOS and local installs also
  remove it then; an Ubuntu server removes its leftover copy at the update after
  that. A strategy of your own that imports orjson stops working once it is
  removed: use Python's `json` instead.
- **axios 1.22.0** closes GHSA-6746-99mh-37fc and GHSA-26pv-57r2-4g6r in the web
  pages. Two packages that only build them, domutils and postcss-selector-parser, are raised as well.

### Dashboard charts in the assistant's answers

A view the assistant draws can now be a whole dashboard: headline numbers,
donuts, rankings, time series, maps, heatmaps and before-and-after charts, on
your own data or on figures from a web page it opened.

- **A number nobody read is always labelled.** Only a figure read by OpenAlgo
  or a connector counts as read. One the assistant wrote, also as text ("24k"),
  as a fallback, through a picker's value or worked into a read one, says
  "Numbers typed by the assistant" or names the page it came from, in new and in
  saved chats.
- **Market figures are never typed into a dashboard**: a price, a candle,
  volume, open interest, a Greek or P&L must be read. Price-to-book, an issue
  price, inflation, a volume in tonnes or a company's P&L statement may come
  from the web, labelled.
- Before-and-after, interval and distribution charts stay readable on a phone
  and in the /charts panel: each row's name and value stand above its plot.
- A report sent to Telegram, WhatsApp, Slack or Discord carries the figures the
  assistant wrote into a dashboard as its cards show them: the same totals,
  units, order and rows, with a count of the rows a card hides. It says first
  where they came from, so the line is no longer lost when a long report is
  cut, and names the cards and numbers that only the view in OpenAlgo shows.

### Nubra market data on Market Data V2

Nubra stops its first market data service on 31 December 2026. Quotes, depth,
charts, history, live prices and the prices behind the option tools now come
from its replacement.

- An index shows its open, high and low after the close, and a future its open
  interest. Both read 0 before.
- An index's depth answers its price, with an empty order book.
- A symbol Nubra does not know is answered with an error that says what to do,
  where it was answered with a price of 0 before.
- Open interest in a quote can be up to 30 seconds old.
- Minute history reaches back further, at least a year for a listed share.
- 1 second candles go back about a week and carry no open interest.
- A history that cannot be read in full is an error, where the missing part was
  left out silently before.
- Live prices carry the open interest of futures and options.
- The MCX indices stream live prices.
- When Nubra ends the session, live prices wait for your next login instead of
  reconnecting over and over.
- Order updates use Nubra's current order feed. They connect to no other address
  when Nubra cannot be asked for it.
- **After upgrading:** download the master contract, or log in to Nubra again.
  Until then 35 less common indices have no quote or chart.

### Nubra holdings

- Holdings on Nubra show the quantity you hold and its last price. Both read 0
  before, while the invested value and profit were right.

### Slack and Discord chat apps

Talk to your bots from a Slack or Discord direct message, as on Telegram and
WhatsApp: connect your own app in Agent settings, Chat apps, then pair with a
one-time code. Neither needs a public address.

- Approve or deny a call from its buttons, start and stop chats, pick a bot,
  and on Discord also use one server channel, where only you are answered but
  everyone who can open the channel reads the answers, positions included.
- An approval card shows every character of the call, hidden ones included,
  and no message makes Slack or Discord open a link a bot wrote.
- **Also send to** Slack or Discord says where it goes: your direct message
  when you had paired one, otherwise the alert channel. A report for your
  direct message is never sent to the alert channel instead.
- Disconnect or unpair while a bot is still answering, and nothing more of that
  answer is sent. It stays in the chat in OpenAlgo. The same goes for a report
  still waiting to be sent, and a question a report asked there is no longer
  answered from it, also when you pair another account. The question rule holds
  for Telegram and WhatsApp too.
- A question is answered only in the chat it was asked in: a message in your
  Discord server channel never answers one asked in your direct message.
- An approval card is answered only by the account it was sent to, in every chat
  app. An account you pair in its place is told to answer it in the Inbox. On
  WhatsApp the same goes for cards and questions sent before you linked a phone
  again, the same one or another.
- **Upgrade from 2.0.4.4:** nothing to do. The first start records that your
  routines, check-backs and watches that already send to Slack or Discord go to
  the alert channel they use now, and they stay there when you pair the app.
  `upgrade/migrate_all.py` does the same if you run it. If another program holds
  the database then, OpenAlgo finishes its start by itself within a few minutes,
  and chats wait until it can hide your saved keys.
- **If you go back to 2.0.4.4:** it knows only the alert channel, so a report you
  chose for your direct message goes there meanwhile. A routine you edit there
  sends nothing to Slack or Discord once you come forward, until you turn that
  channel off in Also send to, save, then turn it on again.
- If it is ever not on record where a routine's Slack or Discord goes, nothing
  is sent there, and the Automations list and the log say so and what to do.

### AI engines: install, sign in, ready

- **One button sets an engine up.** Set up on an engine's row takes the next
  step still missing, and the row says what that is and what it costs before
  you press:
  - OpenCode is downloaded for you (the row shows the size and then how far it
    is), and its safety check follows by itself. OpenAlgo first looks for it on
    your machine once more, and downloads nothing when you installed it since.
  - Codex and Antigravity show their sign-in link at once, and the check
    follows once you have signed in.
  - An engine found signed in is checked.
  - Claude Code, Codex and Antigravity are still installed with their maker's
    own command, and Claude Code is signed in to in a terminal: the card shows
    the command, and Check again goes on from there.
  - The card lists install, sign in and safety test, and where each stands.
    Close the page, restart OpenAlgo or lose the connection, and the same button
    goes on from the step still missing. A step that stopped says why.
  - On an engine you switched off, Set up only opens the card.
  - The engine's name opens and closes its card and starts nothing. While the
    card is open, its button reads Close and only closes it.
  - The row says whether the check is paid with an account or an API key.
- **An AI engine tests itself after you set it up.** Its safety check starts by
  itself once, on one short request, and the card shows "Checking safety" and
  then "Ready". A check that does not pass is not repeated by itself. One that
  did not finish says why on the engine's row, and Set up or Test runs it
  again. Without an
  OpenAlgo API key, which the check needs, the row says so. Turn all of this off with
  "Test engines automatically", which was "Re-test engines automatically
  after they update"; if you had that off, it stays off for sign-ins too.
- **An engine that passed its safety check is ready for chats.** The "Use for
  chats" switch is gone for every engine: its models are in the model menu as
  soon as it passes. An engine that fails answers no chat until it passes. An
  engine is only used where you pick it. Signed out, it leaves the menu; OpenCode
  answers on its free models without a sign-in, so it stays there.
- **Every engine's card has a Test button**, with how the last test ended,
  when, and whether you or OpenAlgo started it. When it cannot run yet, the
  card says why. Version, program, models, sign out and the program path are
  under Details.
- **An engine another OpenAlgo version saved no longer stops the Agent.** Going
  back a version skips an engine that version does not know and keeps its row.
- **Upgrade from 2.0.4.4:** nothing to run, and updating OpenAlgo tests no
  engine that never passed.
  - An engine you had turned on stays on, with its models.
  - An engine you had turned off stays off, also when you deleted its models
    and chats, unless you had tested it again after you turned it off and then
    deleted them: what 2.0.4.4 saved cannot tell that one from an engine that
    was never on. No chat, bot or routine set to an engine that is off
    runs, and OpenAlgo never tests it by itself, even after its program updates.
    Its row says "Off". Press Test on its card to use it again: once it passes,
    everything set to it runs on it again.
  - An engine that passed its safety test and was never turned on is in the
    model menu after the update, and nothing is set to it until you choose it.
    If its program changed since that test, it is tested again only once you
    chat on it or press Test.
  - Your default model and the models your bots and routines use do not change.

### 200-level market depth on Dhan

- With Dhan's **Data APIs Pro** plan, a WebSocket depth subscription with
  `"depth": 200` now streams 200 levels for NSE and NFO symbols. Dhan allows
  one symbol per connection, so up to 3 symbols can have 200 levels at once.
- A symbol past the third gets 20 levels, and so does one whose 200-level feed
  is refused or sends nothing for 30 seconds. Other exchanges stay at 5.
- `/websocket/test/200` shows the 200-level book, and the API Playground has
  200-level subscribe and unsubscribe requests.
- From the Python SDK, add `:200` to the symbol (`TCS:200`); see
  `examples/python/depth_200_example.py`. `TCS:200` streams beside LTP or Quote
  of `TCS`, in any order. Unsubscribing a `:20` symbol now works as well.
- Dhan's 5, 20 and 200-level feeds are separate endpoints, and each is now
  connected only when a subscription needs it and closed when nothing uses
  it. The 5-level one used to be opened every time.
- The 20-level unsubscribe request now uses code 25. The old code, 24, left the
  feed running.

### 30-level market depth on Upstox

- With an **Upstox Plus** account, a request for 30-level depth (such as
  `/websocket/test/30`) now streams 30 levels for NSE and NFO symbols, for up
  to 50 symbols per connection. It used to stream 5.
- Upstox sends 5 levels on BSE, BFO, MCX and CDS, so those stay at 5, as does
  any symbol past the 50th. The subscribe reply says 5 in those cases.
- Ordinary 5-level depth is unchanged. The fallback to 5 levels on an account
  without Plus has not been checked on a real account.

### Approval levels for every tool

Each bot has one approval level, Ask for approval, Approve for me or Full
access, that decides when any of its tools asks you: OpenAlgo's own tools,
connector tools and commands. A chat can choose its own level from its
composer, also while the bot is working, and the /charts Assistant panel
shows the built-in bot's. The command levels are now this one setting.

- **Full access** runs strategy, OpenScript and flow saves and commands
  without a card. A routine's code, deleting a routine and a connector tool
  that changes something still ask, and your Allow, Ask first and Blocked
  choices hold at every level.
- **Orders keep their own approval at every level**: May place orders, the
  order checks, the holds and the card, or a trading routine's own allowance.
- Every approval card, and the Telegram and WhatsApp approval texts, show the
  chat's level. Text from another bot, a webhook or a web page that claims an
  approval or a level change approves nothing.
- **Upgrade from 2.0.4.4:** nothing to do. The first start adds three empty
  columns, and `upgrade/migrate_all.py` does the same if you run it. Every
  existing bot and chat works exactly as before: everything
  but commands asks, and commands keep their level. The bot's Approval level
  page says "Set before approval levels" until you choose a level.
- A chat you gave its own command level in 2.0.4.4 keeps it for commands and asks
  for everything else, also when you give its bot Full access here, until you
  choose a level in that chat.
- Two changes to a bot's commands saved at the same moment no longer undo each
  other: changing its folder never brings back a level you just lowered.
- **If you go back to 2.0.4.4 and change a level there**, that level holds for
  commands once you come forward, and everything else asks until you choose a
  level again. Two cases are easy to miss:
  - Turning commands off and on in 2.0.4.4 sets Ask for approval by itself. A bot
    you had at Full access then asks again once you come forward, until you
    choose Full access again on its Approval level page.
  - A chat you set to "As the bot" in 2.0.4.4 follows its bot for commands only
    once you come forward, and asks for the rest until you choose "As the bot"
    again in that chat.

### Scalping: a stop-loss exit is never sent twice

For the stops you set on `/scalping`, with every broker.

- **A stop no longer sells more than you hold.** If the broker's answer to the
  exit order was lost or unclear, the stop used to send the whole exit again
  after 3 seconds, which could leave you with a new position the other way.
  An order that may have reached the broker is now never sent again.
- **"Needs you".** When OpenAlgo cannot tell what became of an order, the stop
  stays on the row, stops firing by itself, and tells you how much went out and
  what to check. Look at the order book, then press **Close** or **Arm again**.
  If the price is beyond the stop, Arm again closes the position at once.
- **When the broker does not answer, you hear of it after 10 seconds**, once for
  each exit, not only when the wait is over, which can take minutes. Wait for the
  next message before you close anything yourself: it says how the exit ended, and
  it also comes when you closed the position or removed the stop meanwhile.
- **You hear of it wherever you are.** That message is sent at once, stays on
  every page of OpenAlgo until you close it, and goes to Telegram, WhatsApp,
  Slack and Discord where you have alerts for orders switched on. It is sent
  twice more, after 5 and 15 minutes, while the position is still open, and again
  when OpenAlgo restarts. An order without a clear answer is no longer called
  rejected in an alert, and a split order that has one is titled "Split Order
  Needs You".
- **Moving the stop while it is selling does not sell twice.** A stop you save
  while its exit is on its way goes with that exit. It takes over for whatever the
  broker refused. So does a new level for the same position while the refused part
  is tried again, or up to two minutes later. What you added meanwhile is then not
  sold, and you are told on your phone too. Saved later, a stop covers all that is
  open.
- **After an exit has ended, a stop of the same contract and product waits
  3 seconds before it can fire**, whatever the result, so that the broker's
  position book can catch up. If you enter again within those 3 seconds and the
  new stop is hit, its exit goes out when they are over.
- **"Trying again".** An order the broker refused is tried again while the price
  is beyond the stop, after 3 seconds and then less often, up to once a minute.
  You are told after about a minute and a half, and again when it goes through.
  If you close the position in your broker's app meanwhile, remove the stop in
  OpenAlgo first: the position book can be late, and the stop would sell again.
- **A large exit that went out in part is finished, not repeated.** Above the
  exchange's freeze limit an exit is several orders. When some were accepted and
  some refused, the stop was removed with part of the position open. The refused
  part now follows.
- **A position book that cannot be read is no longer taken for a closed
  position**, which removed the stop. This includes an expired session or a
  server error at Flattrade.
- **Close and the stop no longer sell the same part.** An accepted Close takes
  its stop with it at once, so a price that reaches the stop a moment later sells
  nothing again. A stop that is selling sends no further order once you press
  Close, Close all or F6. Your Close sends the rest right away and leaves out what
  the stop has sold, what is still on its way and what got no clear answer, and it
  says so. If the broker refuses your Close, the stop goes on, also with a part
  that was refused.
- **You hear of whatever is left open without a stop.** What you buy while the stop
  or your Close is closing a position has no stop once that is done. You are told
  how much it is, on your phone too: at once where OpenAlgo knows it, or after it
  has looked at the position 3 seconds later. With some brokers the position book
  is later than that and still shows what was closed. The message says so.
- **The same holds in Analyze mode.** A Close next to a stop that is selling no
  longer sells the same part twice there either.
- **An order without a clear answer is only sent again when you say so.** Look in
  your order book first. A Close you press 3 seconds or more after you were told
  sends it again.
- **After a Close without a clear answer a stop that has not fired stays on**, and
  sends nothing for 30 seconds, until the position book shows what became of it.
  You are told at once.
- **Removing a stop stops it**, also in the middle of an exit of several orders.
  You are told what went out and how much is still open without a stop.
- **A second press on Close sends nothing** until the first has its answer, and for
  3 seconds after that it leaves out what the first has closed. What you bought in
  between on the Scalping page can be closed at once. Close all leaves out a
  position you are closing already, and says so.
- **Close all does not hold up your other positions.** When the broker hangs on one
  of them, the stops and the Close buttons of the others go on working, also while
  Close all is still under way.
- **A switch between Live and Analyze ends what waits.** When you switch while a
  stop or a Close waits, it sends nothing more, and a Close says so. What you buy
  or sell on the Scalping page counts as open only in the mode that carried the
  order out. An order that waits for your approval is listed in the mode you
  pressed it in.
- **Close all waits 5 seconds at most for the position book.** If that cannot be
  read, nothing is sent, your stops go on, and the message says so.
- **Close, Close all and F6 report a success only when every order was
  accepted.** Otherwise they say how much went out.
- **Set in the Risk column no longer crashes the page** with Zerodha and the
  other brokers that send the average price as text.
- **A stop that could not be saved or removed is no longer shown as if it were.**
  The row goes back to what OpenAlgo has, and an error stays on the page until you
  close it.
- **A split order says "2 of 2 SELL orders placed for ..."**, as an error when
  fewer were placed. It used to look the same either way.
- **Upgrade from 2.0.4.4:** nothing to run. OpenAlgo adds one small table when it
  starts. Your saved stops stay as they are, and they fire even where that table
  cannot be added.

### Scalping: every stop on the page is watched

A stop-loss, target or trailing stop could be shown on `/scalping` although
nothing watched its price, so it did not fire.

- **After a switch between Analyze and Live**, the stops of the mode you switch
  to are watched at once, wherever you switch: page, API, Telegram or assistant.
  Before, that took until you saved or removed a stop.
- **When OpenAlgo starts before the broker login**, the stops are watched within about a
  minute after you log in. Before, that also took until the next save.
- **When the feed refuses a contract, or another part of OpenAlgo unsubscribes
  it**, OpenAlgo asks for its prices again. A stop that has none is named once in
  the log.
- **After a new broker login or a new API key**, stops and strategies get their
  live prices back by themselves, within about half a minute of the login. While
  the broker is logged out, OpenAlgo no longer keeps signing in with the old token.
- A trailed level stays where it was after a switch there and back, and a stop
  never acts in the other mode.
- If the stops cannot be read, `/scalping` says so instead of showing none, and
  those watched so far stay on.
- **A stop that was stored is called saved**, also when the database fails right
  after it. Before, the page said that it had failed, and nothing watched it.
- **A second install on one server** (`install-multi.sh`) now takes the prices for
  these stops and for strategies from its own feed, not from the first install's.

### The Positions page shows which strategy holds what

- **A Strategy column names who holds each position**: a strategy, the page of
  OpenAlgo you placed the order from, such as **Charts**, **Scalping** or **Option
  Chain**, or several of them. An order that reached OpenAlgo without a strategy's
  name reads **OpenAlgo**. **Manual** is only the part that no order of OpenAlgo
  explains, such as a trade in the broker's own app. With more than two holders it
  says how many.
  Point at the tag, move to it with the keyboard or tap it to see each share. It
  works in Live and in Sandbox. An OpenScript strategy and a routine go by their
  own names.
- **Group or filter by strategy** in **Settings**. Each row is then one
  strategy's share, with its own quantity, average price and P&L. A figure that
  OpenAlgo's own orders do not explain shows `--`, not a guess. Without a
  strategy filter, Total P&L stays the broker's. With one, a line above the table
  says how many positions it hides because they are not confirmed.
- **Strategies that cancel each other out keep their shares.** One long 100 and
  one short 100 are 0 at the broker, and each still shows its own 100.
- **Your own pages count as one holder.** What you bought from Charts and sold from
  Scalping is closed, and what you hold is named after the pages of your newest
  orders. A position no strategy had a part in keeps the broker's figures in every
  view. Grouped by strategy where one had a part, yours shows the average price and
  P&L of your own orders. If you traded it from more than one page and held it
  overnight, it shows `--` when the orders do not add up to the broker's P&L.
- A strategy that is itself called Manual, or like one of the pages, says so:
  `"Charts" (strategy)`.
- **A Sandbox GTT belongs to who placed it.** The order it sends when it triggers
  now counts for that strategy or page, also in Strategy P&L. A GTT that triggers
  at the broker in Live still reads Manual, because the broker sends that order
  itself.
- **Not confirmed** marks a part OpenAlgo cannot place: an order it has not seen
  fill, or a trade from before Live and Sandbox were kept apart. For the second,
  a notice above the table asks once whether it was Live or Sandbox. With a
  broker that sends OpenAlgo no order updates, today's orders are checked against
  its order book first.
- When OpenAlgo missed one order and saw later ones, the quantity is right, but
  the average price and today's profit show `--` unless they are the same
  whichever came first. Without order updates, orders count in the order
  you placed them. If one waited and filled after a later one, the total profit is
  right, but the price of a strategy's part, and how much of its profit is already
  realized, may not be.
- **Delivery (CNC) shares count on the day they are traded.** From the next
  trading day they are in your holdings, so the position and a strategy's share
  show only that day's trades. If the strategy already held shares, the price of
  its share is not given, because its average includes the older ones.
- **Close asks first when a strategy and something else share a position**, because
  the broker closes the whole position. Every other position closes at once, as
  before, also when you placed it from more than one page or OpenAlgo cannot tell
  who holds it.
- **The question names the mode, Live or Sandbox, and keeps up with the
  market.** While Close or Close All is asking, quantities, holders and the list
  follow each refresh, and the button that closes stays where it is. The question
  goes away only when the mode changes or the position is already closed, and a
  message says so. A screen reader hears the changes, every five seconds at most.
- **A refresh that failed does not hold up an exit.** The question stays, says
  since when the positions could not be refreshed, and closes whatever is open.
- **When you switch mode, the old positions go at once.** Close All works in the
  new mode before its positions are read.
- **Close and Close All on this page never act in the other mode.** If another tab
  has switched since the page last refreshed, nothing is closed, a message says
  so, and the page and the mode label change to the mode OpenAlgo is in.
- **Close All counts and names every position it closes**, and says how many
  your filters hide. It counted only the rows shown, and closed them all.
- **The CSV export has a Strategy column** after Product and holds the rows
  shown. A script that reads the file by column number needs the new order.
- **Upgrade from 2.0.4.4:** there is nothing to set, and orders are placed as
  before. Your saved grouping and filters stay. Positions opened before the
  upgrade carry the names their orders were sent with. Delivery shares a strategy
  traded earlier on the day you upgrade are not confirmed until the next trading
  day. If the strategies cannot be read, the positions show as before with one
  line saying so.

### A strategy's Live and Sandbox P&L are kept apart

- **A strategy used in both modes no longer shows one mixed figure.** OpenAlgo
  counts each strategy's quantity, average price and profit from its own orders.
  Orders sent in Sandbox and Live under one strategy name went into the same
  count, so the **Strategy P&L** node in Flow, and an exit built on it, could act
  in Live on Sandbox trades. An OpenScript strategy's profit had the same fault.
  Each mode now has its own count, and the node reports the mode OpenAlgo is in.
- **Resetting the sandbox clears each strategy's Sandbox figures too**, the
  scheduled reset included. They stayed before, so a Sandbox exit could fire on
  trades you had erased.
- The node also answers `mode` and `undecided_legs`.
- An options order sent in parts (split size) is counted in the mode each part
  was sent in, also when you switch between Live and Sandbox while it runs.
- **Upgrade from 2.0.4.4:** there is nothing to set, and a position you hold
  keeps its figures in the mode you hold it in. The first start, or
  `upgrade/migrate_all.py`, sorts what each strategy already holds into Live or
  Sandbox from the order logs, the sandbox's orders and the order numbers. A
  position with orders from both modes, or with no record left, goes on counting
  in both, as it does today, and your exits on it work as before. New trades
  count only in their own mode. The log names these strategies at each start and
  a Flow run says when one is included. To say which mode it was, stop OpenAlgo
  and run `uv run migrate_strategy_book_modes.py --strategy "NAME" --mode live` (or
  `sandbox`) in the `upgrade` folder; `--status` lists them.
- **If you go back to 2.0.4.4:** a strategy with more than one record of a
  contract, because it traded it in both modes or an older position counts in
  both, shows them added together there and gets no new fills counted. What
  2.0.4.4 does count is taken as either mode when you come forward again, until
  you say which it was.

### A strategy's position ends when you close it, and an intraday one with its day

- **Closing a position on the Positions page now ends it for every strategy that
  held it**, at the price the closing order filled at. OpenAlgo counted only a
  strategy's own orders, so after you pressed **Close** the strategy still
  showed the quantity. The next position in that contract could take its name,
  and an exit built on the **Strategy P&L** node could sell what you no longer
  held. In Sandbox, **Close All** and the automatic square-off do the same.
- **An intraday (MIS) position no longer carries into the next trading day.** The
  broker squares it off without telling OpenAlgo, so the strategy went on holding
  it. It ends at 03:00 IST, also if you set another `SESSION_EXPIRY_TIME`. Crypto
  positions do carry over, as they do at the exchange.
- Nothing ends until the closing order fills. One that is rejected or cancelled
  before that changes nothing, and neither does a close of another contract,
  product or mode. What a strategy buys or sells while the closing order waits
  stays with it.
- **On a crypto broker** a position has no product, so in Live **Close** ends what a
  strategy bought with MIS as well as with NRML. In Sandbox each product keeps its
  own position.
- **A closing order that fills in part** is booked as it fills if one strategy
  held the position. If several did, OpenAlgo cannot tell whose quantity went, so
  each keeps its own until the position is closed completely. Profit is then
  booked only on as much as that last order closed.
- **Closing a delivery (CNC) position ends only what was traded that day.** Shares
  bought earlier are in your holdings and are not sold by it, so they stay with
  the strategy and no profit is booked for them.
- **What is not covered:**
  - **Close All** in Live, because OpenAlgo does not record which position each
    of its orders closes, and a position closed in the broker's own app. An
    intraday position then ends with the day; any other stays with the strategy.
    With a broker that sends OpenAlgo no order updates, **Close** in Live is not
    seen either.
  - An intraday position you convert to CNC or NRML. OpenAlgo is not told, so the
    strategy still shows it as intraday, and no longer has it the next day.
  - A contract that expired. It keeps its last quantity, as before.
  - An order that filled before you pressed **Close** and that the broker reports
    after it. It stays with the strategy.
  - A position that counts in both modes ends only in the mode you close it in.
    If that close is rejected and you then go back to 2.0.4.4 and forward again,
    that mode does not show what 2.0.4.4 counted in between.
  - In Sandbox, a strategy that opens the position again in the moment after
    **Close All**, before the close is counted. It then shows both quantities.
- **Upgrade from 2.0.4.4:** there is nothing to set and no record is removed. An
  intraday position left over from an earlier day shows no quantity from the
  first start. The profit or loss of the broker's own square-off is not known to
  OpenAlgo, so a strategy's total does not include it. A delivery or carry
  forward position you closed by hand before the upgrade still shows, because
  its closing order was not recorded. Delivery shares a strategy traded earlier
  on the day you upgrade are not ended by a close until the next trading day.
- **If you go back to 2.0.4.4:** it starts and works on the same data, and counts
  only a strategy's own orders again.

### BSE charges from 1 January 2027

- **Sensex and Bankex options cost more and BSE shares cost less** from trades of
  1 January 2027: Rs 3,550 per crore of premium in place of Rs 3,250, and Rs 300
  per crore on each side in place of Rs 375. Sandbox trades, the Sandbox
  calculator and the charges API switch by themselves on that day.
- **Sensex 50 and stock options on BSE pay their own rate**, Rs 500 per crore of
  premium. They were charged the Sensex rate.
- **The portfolio and SIP backtesters** use the new BSE share rate at once. You
  can edit it there, as before.
- **Upgrade from 2.0.4.4:** there is nothing to set, and no script to run. Sandbox
  trades already made keep what they paid.

### A safer reader for Parquet files

- **`pyarrow` goes from 23.0.1 to 26.0.1.** It reads the Parquet files that you
  import in Historify. A crafted file could crash OpenAlgo or run code on its
  computer, through the Brotli decoder in every release before 26.0.1
  (GHSA-9v8h-qqgm-4m35).
- **Upgrade from 2.0.4.4:** there is nothing to set. The normal update installs the
  new version. Files that you exported before still open. Until you update, import
  only Parquet files that you made yourself or trust.

### Live data of ten brokers: the broker's certificate is checked

- **OpenAlgo now checks who it is talking to before it sends your login to these
  live data connections:** 5paisa, Alice Blue, Angel One, Firstock, Fyers,
  INDmoney, Motilal Oswal, mStock, Upstox and Zerodha. They accepted any security
  certificate. Someone able to intercept the connection between your OpenAlgo
  server and the broker could have received what it sends to log in, at most of
  these brokers the access token itself, and could have sent false prices
  (GHSA-f33w-773j-pxxv, reported by Lukasz Mikula of Monethic).
- **Live data goes on as before.** Every feed address of these brokers had a valid
  certificate on 30 December 2026. Orders, funds and positions use other
  connections, which already check the certificate.
- **Upgrade from 2.0.4.4:** there is nothing to set, and no need to log in to your
  broker again. If live data stops and the log says "certificate verify failed",
  first check the date and time of the server. If an antivirus or proxy inspects
  its HTTPS traffic, exclude your broker's addresses from the inspection. Then
  restart OpenAlgo.

### Sandbox margin and stop-loss fixes

- **A resting order keeps its margin.** Any fill used to release the margin of
  every other resting order, which then could not be cancelled ("only ₹200.00 is
  reserved"). Orders already in that state are repaired when the sandbox next
  starts: their margin is blocked again, so the available balance can drop.
- **A reversal holds the right margin.** Going from long 100 to short 50 held a
  third of the margin the short needs, so 5x intraday became 15x.
- **A triggered stop-limit order fills.** Once its trigger is touched it is a
  limit order; it used to wait for the trigger again and miss the pullback. A
  stop-limit order already open when you upgrade waits for its trigger once more.
  The sandbox now records which stops were touched, so going back to 2.0.4.4,
  moving a trigger and upgrading again does not fill one early.
- **The order book lists every order still working**, whatever day it was placed,
  so Cancel All reaches it too. Orders from earlier days were hidden while they
  still held margin.
- **Delivery buys settle at what they cost.** Overnight settlement used the wrong
  amount when an order filled away from its quote, and could leave margin blocked
  or hand it back.
- Modifying an order now moves its margin with it, a rejected fill gives its
  margin back, and very small orders can be cancelled.

Contributed by @dmchandru (#2282), @punksterlabs (#1704), @vivek386sx
(#2802) and @vivek-darsanapu (#2412).

### Sandbox: contract size, expiry, reset and modify

- **Margin and expiry profit use the contract size.** Twenty contracts of 0.001
  BTC blocked margin for twenty whole BTC, and an expired contract booked its
  profit the same way. Indian contracts are unchanged.
- **An expired contract whose margin cannot be released stays open** and is
  tried again, instead of closing with its margin still blocked.
- **A crypto position keeps the size of its contract.** A broker stops listing a
  contract once it has expired, and one settled after that booked its profit as
  if it were a whole coin. A position from before the upgrade gets its size at
  the next start. When the size is not known anywhere, the position stays open
  and keeps its margin, and the position book and a close by hand say why. A
  sandbox reset frees the margin.
- **The turnover in the cost report counts the contract size.** 20 contracts of
  0.001 at 500 showed 10,000 instead of 10. Indian figures are unchanged.
- **A GTT fires when it is the only thing in the book.** The polling engine
  looked at GTTs only when an ordinary order was resting too.
- **Crypto contracts settle at 17:30 IST** and the intraday square-off leaves
  them alone. A crypto broker sees only the sandbox settings it uses.
- **A position your current broker does not offer waits.** The square-off tried
  to close it every minute after a switch to another market.
- **Crypto prices keep every digit.** They were read at two decimals, so a stop
  at 0.0849 fired at 0.08 and a coin below one cent showed 0.00. Orders, trades,
  positions and GTTs now use the full price, for the ones already saved too.
  Indian prices are read as before. A sandbox kept in a database other than
  SQLite holds two decimals: it refuses a finer crypto price and says so.
- **Crypto orders take fractions of a coin.** An order for 0.01 at a lot of 0.01
  was refused, because quantities were cut to whole numbers. Orders, modifies,
  GTTs, positions, profit, margin, the square-off and the exports now carry the
  exact quantity, and a smart order to 0.5 trades to 0.5. Indian quantities and
  live orders are unchanged. Flow and split orders still send whole quantities
  and refuse a fraction in analyzer mode, and so does a sandbox kept in a database
  other than SQLite. Close fractional positions before going back to 2.0.4.4,
  which cannot read them (#2903).
- **Reset clears GTT orders too.** One left active could fire into the new
  account.
- **A modify is checked like a new order.** An Indian quantity that is not a
  whole number above zero is refused; 0.5 was stored as 0 and reported as a
  success. A delivery sale cannot be raised past the shares held.
- An old migration of the orders table, for installs from before 2.0.1.6, keeps
  every column and index it finds. If it was interrupted, the next run brings
  back the orders it had set aside: the ones that were still open come back
  cancelled, and none from before the last sandbox reset comes back.

Contributed by punksterlabs (#1628, #1703, #1659). Fractional quantities reported
by venugopalreddy22169-a11y (#2903).

### Agent: Grok Build SDK, a new engine

- **The Agent on a paid Grok Build plan.** Grok Build SDK joins Claude Code,
  Codex, OpenCode, Antigravity and Grok Build in Agent settings, Engines. It
  runs through Grok Build's own SDK (the `cursor-sdk` package) on Linux,
  Docker included, and everywhere an engine runs, the /charts Assistant
  panel included. **Not on macOS in this release:** inside macOS's
  sandbox a program can still read how your other programs were started,
  their command lines and environment, and no rule of it closes that, so
  the Engines row says Grok Build SDK is not available on a Mac yet. Guide:
  [userguide/grok-build-sdk.md](userguide/grok-build-sdk.md).
- **On Windows it does not start yet.** The boundary OpenAlgo puts around it
  there is stricter than Grok Build's own package can run in, so the sign-in or
  the first turn stops with a message. Linux and Docker are not affected, and
  the other engines work on Windows as before.
- **Install from Engines.** OpenAlgo downloads `cursor-sdk` 1.6.1 for your
  machine from PyPI, checks it against the sha256 it was tested with, and
  keeps it in its own engines folder, never in its Python environment. The
  package is proprietary, so it is in neither this repository nor the Docker
  image: in Docker, Install fetches it into the home volume as anywhere else.
  Every file of the package is checked again before each sign-in and each
  turn. If 1.6.1 leaves PyPI, a new install fails while existing installs
  keep working.
- **Remove from Engines, per install.** Remove deletes this install's Grok
  Build SDK chat folders, homes and sign-in folders, and the package unless
  another OpenAlgo install under the same account still has chats with it;
  then the row says the package stays. Remove waits while a chat answers or
  a sign-in runs, and no chat, sign-in or install starts while it runs.
- **Sign in from the browser.** OpenAlgo shows Grok Build's sign-in link;
  signing in makes a key named OpenAlgo, sealed in the Agent's vault. **The
  key lasts 90 days: sign in again when the row asks** (from 7 days before
  it ends). Sign out deletes it from OpenAlgo, and shows while OpenAlgo holds
  a key, also one that has ended and after Remove; to end it at Grok Build
  too, delete it on the dashboard's API keys page, which the Sign out dialog
  links.
- **A paid plan is needed.** A Free account, the one SuperGrok includes, reads
  "Grok Build SDK needs a paid Grok Build plan".
- **Only OpenAlgo's tools.** The SDK's built-in tools are off, and of its MCP
  tools only listing and calling OpenAlgo's are on; no Cursor settings are
  read, every other tool approval is refused, and the safety test fails on any
  tool the model names beyond OpenAlgo's and those two, except the SDK's MCP
  sign-in tool listed under OpenAlgo's tools, which is always refused and
  whose call is a breach. As with
  Antigravity, its chats get no order tools.
- **Inside a boundary the operating system enforces.** Each turn and each
  sign-in runs inside it, and a check from inside refuses the turn in a plain
  sentence if OpenAlgo's files or keys, your user folder or another chat's
  folder can be read. On Windows it is a less privileged app container that
  holds `registryRead` (Windows starts Python and its network library there
  only with it), under a copy of your sign-in with your own account switched
  off, so your part of the registry stays closed; OpenAlgo must then run
  under a Windows sign-in of its own, not as a service. The guide lists what
  it still reaches.
- **Telemetry.** The SDK reports usage events to Cursor, Grok Build's
  provider, under your key (runs created and completed, timings, errors).
  OpenAlgo cannot switch this off.
- **Existing installs are unaffected.** No migration and no new Python
  dependency; the Grok Build engine (the `grok` CLI with SuperGrok sign-in)
  is unchanged.

### Fyers long daily history for futures

- **Ten-year daily charts of futures load on Fyers.** Fyers sends open interest
  only with candles from about January 2024. A request that covered both sides
  of that date failed whole, so AmiBroker and /charts showed no chart. Older
  candles now show an open interest of zero.
- **Long daily history takes fewer Fyers requests**, because each one now asks
  for the 366 days Fyers allows. The Standard plan still allows 50 market data
  requests a minute, so loading many symbols at once can still wait, and
  AmiBroker may give up before the wait ends.

### Exa for the agent's web search

- **Exa is a web search provider** in Agent settings, Web search. One key does
  three jobs: it finds pages and quotes the passages that match your question, it
  reads a whole page, and it answers a question with its sources, which only
  Perplexity did before.
- **A question that one provider cannot answer goes to the other** when both Exa
  and Perplexity have a key. That is a second call on your account there.
- **The providers are listed by name:** DuckDuckGo, Exa, Firecrawl, Perplexity,
  Tavily, TinyFish.
- **The page says who really answers.** With DuckDuckGo selected and a key
  stored for another provider, that provider already answered first, but the page
  named DuckDuckGo. A second line now says who answers questions with sources.
- **A provider that is out of credits says so**, instead of "rejected the
  request".
- **Upgrade from 2.0.4.4:** there is nothing to set. Your provider and keys stay
  as they are, and Exa is not used until you store an Exa key.

### The 2027 market holidays

- **The calendar has the 2027 holidays**, on every exchange: the ten weekdays
  NSE and BSE close (Republic Day, Id-Ul-Fitr, Holi, Good Friday, Ambedkar
  Jayanti, Ram Navami, Mahavir Jayanti, Bakri Id, Muharram, Diwali Laxmi Pujan),
  the four on which only currency closes (19 February, 1 April, 7 April,
  20 May), and MCX's sessions. MCX opens at 17:00 on most of them, is closed on
  26 January and 26 March, and closes at 17:00 on 1 January. Python strategies,
  Flow, routines, the charts and the API read them. Holidays on a Saturday or
  Sunday are not listed, as nothing trades then.
- **Diwali, 29 October 2027, is marked closed for now.** The exchanges announce
  the Muhurat timings shortly before it, and a later update will add them.
- **A day on which only some exchanges close no longer closes all of them.** If
  a holiday names only currency, the market timings listed no exchange as open,
  and Flow's trading-day check and the sandbox's daily P&L took the day as a
  holiday. When a holiday leaves NSE open, every exchange it does not name now
  keeps its usual hours, and "is it a holiday" asked without an exchange answers
  for NSE. A day NSE is closed answers as before.
- **Upgrade from 2.0.4.4:** there is nothing to set. The first start, or
  `upgrade/migrate_all.py`, adds the 2027 holidays once. A holiday you entered
  for 2027 yourself stays as it is, and one you delete later stays deleted.

### Nubra prices after the market closes

- An index (NIFTY, BANKNIFTY, SENSEX and the others Nubra quotes) keeps its
  closing value after the close instead of going to 0, so the option chain
  centres on the right strike and Option Greeks, IV Smile and the other option
  tools work.
- NFO and BFO options show their closing open interest instead of 0.
- Still 0 after the close: an index's open, high and low, and a future's open
  interest, which Nubra's quote service does not send then.

### Orders at Paytm, IIFL Capital and CoinDCX go out once

- **An order whose answer is unclear is not sent again.** The broker may have
  taken the first one, so you could end up with the same order twice. It
  happened at Paytm after a timeout, a dropped connection or a server error, at
  IIFL Capital after "Something went wrong, please try after some time", and at
  CoinDCX after a web page in place of an answer. This covers placing, changing
  and cancelling an order.
- **You are told to check the order book.** The message says that the order may
  have been placed, instead of "Request failed after retries", "timed out",
  "internal error" or the text of a web page.
- **An order that surely never left is still tried again at Paytm**, up to three
  times within about half a minute, when no connection could be made. After that
  the message says that nothing was sent.
- **Close all at IIFL Capital says what to check.** When an order gets no answer,
  it stops there, says how many positions it did not try, and tells you to look at
  the order book and your open positions.
- **Close all at Paytm no longer says that everything is closed** when one of the
  orders failed. It says how many were closed and how many were not.
- **Close all at Paytm and IIFL Capital no longer says that everything is closed**
  when your open positions could not be read, for example because the broker had
  logged you out. It says so, and sends nothing.
- **The Positions page shows what went wrong** when Close or Close all fails, for
  example that you should check the order book, instead of only "Failed to close".
- **A cancel that Paytm refused shows Paytm's reason**, not an internal error.
- Order books, positions and other reads are repeated as before. So is an order
  that IIFL Capital or CoinDCX refused because too many were sent at once.
- **Upgrade from 2.0.4.4:** nothing to run.

## [2.0.4.4] - 2026-12-20

### v3 Look Release

15 commits since 2.0.4.3, excluding automated frontend build commits and
including this release; one of them is the v3 look (#2864), squashed from 188.
Full notes:
[version-2.0.4.4-released.md](releases/version-2.0.4.4-released.md).
A new look for every screen, and new wording on the home, download, sign-in
and FAQ pages. There is no migration to run, and no Python dependency changed;
three frontend development tools move for security advisories (Dependencies
below). The app now ships its own typefaces, Mona Sans and Geist Mono (SIL
Open Font License, about 380 KB), served by your install. The v3 look is skin
only, apart from each new page now opening at its top: no route, socket event
or server behaviour changed with it. The one server change is Broker
Configuration's, which now joins a key's parts for you and checks Shoonya,
TradeSmart and Zebu keys on save. The toasts keep their words, though a few on
a strategy's page and in the Strategy Builder now take a colon or a full stop
where they had a dash. The theme store gains the navigation style and the rail
fold, and Profile confirms a navigation choice with a toast, as it does an
accent.

### Highlights

- **One frame for the signed-in pages.** A side rail lists the pages in
  groups (Home, Books, Terminals, Tools, Automate, Data and System); it folds
  to icons and stays as you left it. Prefer the menu across the top? Choose
  **Top bar** under Profile, Theme, Navigation. A thin status strip under the
  page shows the broker, the signed-in sessions and, except on the
  full-screen Agent and Historify chart pages, the version. On a phone the
  bottom bar holds Dashboard, Orderbook, Positions, Trading and Menu. The
  /trading terminal, the Flow editor's canvas, the Historify page and the
  Playground keep full-screen layouts of their own.
- **Three looks:** Live light, Live dark, and Analyzer, a petrol blueprint
  with a cyan accent, dashed hairlines, a dotted chart grid and the draft
  tape, a hatched accent strip along the top edge of every page, so a
  sandbox screen never passes for a live one.
- **Accents:** Magenta (the default), Violet or Ink, on Profile, Theme.
- **Colour means one thing.** Buy is blue and sell is orange everywhere;
  green and red mean profit and loss only. Exchange and product tags are
  neutral, and Flow nodes carry no category colour.
- **Type:** Mona Sans for words, Geist Mono for figures, symbols and IDs.
- **A value the server did not send reads `--`.**
- **Destructive actions** on a page (Stop, Delete, Cancel all, Close all and
  the like) use the outline style; the solid button appears only in the
  dialog that confirms them.
- **Words follow the market.** On a crypto broker the order ticket names the
  coin a fractional lot counts in, and the OI Profile's open interest axes
  read in lakh and crore (L, Cr) on Indian exchanges.
- **Every page is restyled**, the /trading terminal with its panels and
  dialogs included, and so are the toasts. The sign-in and setup pages keep
  their welcome and form side by side, and Select Broker keeps its broker
  cards in a centred column. The home, download, sign-in and FAQ
  pages also get new wording: the home page keeps its centred sections, one
  after another, with its integrations grouped as on openalgo.in, the download
  page keeps its cards, one after another, and lists every way to use
  OpenAlgo, the sign-in page calls OpenAlgo a complete trading ecosystem, and
  the FAQ calls it a self-hosted
  trading ecosystem, lists every broker plugin, crypto exchanges included,
  says how to use it with AI agents (the Agent, the MCP server and the REST
  API), and answers licensing in one question that links to
  openalgo.in/licensing.
- **/trading on a phone and a tablet.** Below 768 px the terminal has a tab
  bar for Chart, Watchlist, Orders, Positions and More, and the order ticket
  opens as a bottom sheet with 44 px rows. From 768 to 1279 px a side panel
  opens as a drawer over the chart, so the chart keeps its width. From
  1280 px the layout is unchanged.

### Action needed

- **If you installed Agent engines with npm on your own server** (Claude
  Code, Codex or OpenCode through `npm install -g`), update that server's
  Node.js to 22.24.0, 24.24.0 or 26.15.1 or later: Claude Code installed
  that way runs on it, and Codex and OpenCode start from it. The December Node.js security releases fix 17 issues, and Node.js
  26 before 26.15.1 can be made to crash or run code by malformed JSON
  (CVE-2026-143945, critical). Node.js 22 and 24 do not have that one. On
  Ubuntu with NodeSource, `sudo apt update && sudo apt install nodejs`; with
  nvm, `nvm install 22` (or your line) and reinstall the engines. OpenAlgo
  itself needs no Node.js, and the Docker image has none: there, engines
  use their makers' own installers.

### What changes for traders

- **Your saved accent is mapped** to the three on offer: violet stays Violet,
  the greys become Ink, and any other becomes Magenta.
- **On a phone**, Tradebook moves from the bottom bar into Menu to make room
  for Trading, and the Live/Analyze switch and the theme toggle move to the
  top of Menu.
- **Buttons** are a step smaller on desktop (32 px by default, from 36 px),
  while controls on a phone are 44 px touch targets.
- **A new page opens at its top.** Following a link from far down one page,
  from the home page to the FAQ for instance, used to open the next page part
  way down. Back and forward still return you to where you were.
- **One footer before the app opens.** Sign-in, download, set-up, reset
  password, the broker pages (Select Broker, Broker Configuration, the
  two-factor and Samco pages), the device approval page and the error pages
  now end with the footer the home page and the FAQ end with, version
  included. Signed-in pages keep the status strip in its place.
- **The download page offers the latest apps**: OpenAlgo Desktop 1.0.13, now
  with an installer for Windows 11 on ARM, FastScalper 0.1.1, with separate
  Apple Silicon and Intel builds and ARM Linux packages, and the Chrome Plugin
  2.0.1, with options orders, live prices and a toolbar panel. It offered
  1.0.5, 0.1.0 and 1.0. The Excel Add-in stays at 1.0.7, its latest.
- **The download page has the header** the home page and the FAQ open with:
  their links, Download and the theme button, and the menu on a phone. It had
  no header, so the only way back was the browser.
- **Broker Configuration asks for each part of a joined key in its own box.**
  5paisa, Dhan, Flattrade, Shoonya, TradeSmart and Zebu read one key made of
  two or three values joined by `:::`, which the page asked you to type that
  way. It now has a box for each value (for 5paisa: User Key, User ID and
  Client Code) and joins them for you. A new key is saved only with every
  box filled; leave them all blank to keep the saved one. Shoonya, TradeSmart
  and Zebu keys are now checked on save as the other three were. Keys in
  `.env` keep the joined form.
- **Broker Configuration links to each broker's setup page** on
  docs.openalgo.in, which shows where the broker lists each key. CoinDCX
  and Delta Exchange have no page there yet, so they show no link.

### Fixes

- **Select Broker after your OpenAlgo sign-in ends** takes you to sign in.
  It showed "Cannot read properties of null (reading 'data')" instead: the
  page did not ask for a JSON answer, so the server sent it the login page,
  which it could not read. Broker Configuration reads its answers the same
  way and is fixed with it. An answer the broker pages cannot read now says
  so and asks you to reload, rather than failing with a script error.

### Still not done

These wait for after this release.

- On a phone, /trading shows no symbol with its last price and change in its
  first band, and no trade bar with bid and ask: each needs a new data path
  to the page.
- The /trading toolbar's layout and link buttons keep the app's own icons
  rather than the chart engine's glyphs.
- **Jump to**, a field in the top bar that opens a list of pages. It is new
  navigation, so it waits to be approved as a feature.
- A connection entry in the status strip: nothing in the app keeps the live
  feed's state where the strip can read it.
- One stroke weight for every icon.
- On a crypto broker the /trading toolbar's quantity box counts lots and says
  Lots, as it did before: naming the coin or contracts there means changing
  how the order is sized. The order ticket already names the coin.
- On a crypto broker the /trading toolbar row is about 75 px wider than for
  an Indian symbol, so at 1366 px its last buttons sit under the row's fade
  and scroll into view. Dashboard and the account controls stay in view.

### Dependencies

- No Python dependency changed, and no package is added. Mona Sans and Geist
  Mono are bundled with the frontend, each under the SIL Open Font License
  1.1 with its licence file beside it.
- Three security advisories cleared, all in the frontend's development
  tools. A production install serves the frontend already built and never
  runs them, so nothing changes for a running install:
  - vite to **8.1.7** (GHSA-p4f5-76q4-ffq7, critical): the development
    server, when reachable from the network, let a caller run code on the
    machine.
  - css-what to **8.1.0** (GHSA-4x64-245j-54h4, moderate), through an npm
    override, because svgo 4.1.0, the newest, still asks for 7. Its exports
    and parsing are unchanged for svgo's calls.
  - semver to **7.8.6** (GHSA-rfgr-cjwv-66j6, moderate), under the test
    coverage tool.

  `npm audit` reports no known vulnerabilities.
- Building the frontend yourself needs a Node.js from the December security
  releases: 22.24.0 or later on 22, 24.24.0 or later on 24, or 26.15.1 or
  later (`engines` in `frontend/package.json`, and `.nvmrc` to 24.24.0). CI
  and the Docker build already use 22.24.0. Installed servers do not need
  Node.js; the frontend arrives prebuilt.
- Known and not yet fixable: orjson 3.12.0 carries four advisories
  published on 8 to 10 December (PYSEC-2026-4403 to 4406: hash collisions
  and a use-after-free in loads, heap overflows in dumps), and no release
  fixes them yet; 3.13.0, the newest, is affected too. OpenAlgo's own code
  does not call orjson; kaleido needs it and plotly uses it to serialise
  OpenAlgo's own chart data. It moves when a fixed release appears.

### For contributors

- The Claude Code quick check and its Stop hook run on macOS and Windows,
  and the building-with-Claude-Code page covers Docker and what protects
  main (#2858, #2859).
- The login eval names the cases it failed, and the CoinDCX tests fake the
  rate limiter's clock for their module alone.

### Contributors

- **@marketcalls**: the v3 look, Setup and Select Broker in their familiar
  layout, the broker key boxes and setup links, the Select Broker fix, the
  security updates, the Node.js floor, the Claude Code check and the
  release.

## [2.0.4.3] - 2026-12-18

### Agent Engines, Charts and Bots Release

69 commits since 2.0.4.2, excluding automated frontend build commits and
including this release. Full notes:
[version-2.0.4.3-released.md](releases/version-2.0.4.3-released.md).
Run `cd upgrade && uv run migrate_all.py`: it runs four new migrations, for
skills per bot, the built-in bot's settings, bot commands and the OpenAlgo
updates alert group. One frontend package is added; no Python dependency
changed. Skills now start off for every bot, and Docker installs gain a
volume for the engines (Action needed below).

### Highlights

- Two more engines: OpenCode (1.x and 2.x, on your own OpenCode sign-ins and
  any plan, with keys in OpenAlgo's vault and a model list that refreshes
  itself) and Google Antigravity, beside Claude Code and Codex (#2794,
  #2800, #2803, #2811, #2812, #2815, #2819, #2822, #2823).
- One model menu asks the AI, the model and Thinking, over every connected
  AI's models (#2814).
- Figures a tool read show as the chart their shape calls for, drawn from
  the stored result, with a Table side (#2786).
- A connector's own view in the chat (MCP Apps), shown once per drawing, and
  connector calls up to 200,000 characters (#2816, #2835).
- Connectors built on the MCP Python SDK sign in, and a failed sign-in names
  the step that failed (#2834).
- Send messages while the bot works, on every model: steer, queue, stop and
  send (#2759).
- Bots run commands, off until you turn them on, in a sandbox OpenAlgo checks
  (#2760, #2820).
- Skills, automations, alerts and chat links switch on and off per bot, and
  skills start off (#2756). A backtesting skill: describe a strategy and the
  agent writes, backtests and explains it on your data (#2755).
- The built-in bot is a bot like any other, and wears the green hexagon
  (#2757).
- See what the bot is doing: a live line, tool calls hidden by default, and
  the time on every chat (#2779). A context ring, Start fresh and dictation
  in the composer (#2783). Search, Inbox, Automations and New chat as one row
  of icons (#2795).
- Move your agent: export and import everything (#2758).
- A newer OpenAlgo release shows in the dashboard header and on the chat
  apps, with the update steps for this install (#2778).
- Claude Code, Codex, Grok Build, Antigravity and OpenCode in the Docker
  install (#2787, #2799, #2817).
- A chat deleted mid-answer stays deleted (#2821).
- Cleanup fixes: IST timings, currency expiry, Inbox resume and Run now
  (#2792); the Telegram bot comes back after a restart even when Telegram
  was unreachable at boot (#2789); when WhatsApp logs OpenAlgo out, you are
  told once in the Inbox and on your other alert channels (#2781).
- CoinDCX joins as a crypto broker: spot and USDT perpetual futures orders,
  quotes, depth, history and streaming, option market data, and funds in
  rupees (#2843).
- Nubra fixes: the master contract, history, quotes, margin in rupees, and
  NIFTY and SENSEX streaming again (#2798, #2810).
- RMoney signs in with one click from your saved keys, with steadier
  streaming, longer history, margin and live order updates (#2849).
- Charts drawn exactly as OpenUI draws them, in lakh, crore and IST, and
  company figures from the web charted again with their source
  (#2825, #2826, #2827, #2828).
- Agent fixes: account cards show an order made a moment ago (#2845), an
  approval card reaches Telegram and WhatsApp only once it is kept (#2846),
  Stop on the Telegram page silences the agent at once (#2848), and an
  engine key you save or remove is never undone by a read in flight
  (#2844).
- The Straddle PnL Simulator shows its chart again (#2852).

### Action needed

- **Skills:** every skill now starts off, for every bot. An install that was
  in use gets one Inbox item offering to turn on OpenScript and Flow for a
  bot. Until you turn a skill on, no bot uses it.
- **Docker:** `docker-compose.yaml` and the docker-run scripts add the
  `openalgo_home` volume for `/home/appuser`, where the engines you install
  in the container and their sign-ins live, so an image update keeps them.
  Pull the new compose file before `docker compose up`.
- **Update check:** OpenAlgo now asks GitHub for its latest release at start
  and every 12 hours. The request sends nothing about your install, and
  OpenAlgo never downloads or installs anything. To turn it off, set
  `OPENALGO_UPDATE_CHECK = 'False'` in `.env`.
- **CoinDCX:** to log in to CoinDCX on an existing install, add `coindcx` to
  `VALID_BROKERS` in `.env`. An install that leaves the list as it is works
  as before.
- **RMoney:** the login now uses your Interactive API secret, which RMoney
  did not need before. Save it as the Interactive Secret Key on the broker
  page, or set `BROKER_API_SECRET` in `.env`, before you log in. The
  redirect URL is no longer used.

### Brokers

- **CoinDCX (new)**: crypto spot and USDT perpetual futures on the CRYPTO
  exchange, logged in with an API key and secret. Market, limit and stop
  orders, quotes, depth, history and streaming; perpetuals are named
  `{base}USDFUT`, and options use the Indian option format, so the option
  chain and Greeks tools work. Funds show in rupees, with USDT at the live
  rate. Option orders are refused, as CoinDCX has no API for them (#2843).
- **Nubra**: a failed master contract refresh keeps the previous symbols; history
  leaves out pre-open and closing-session candles and carries open interest;
  quotes fill a missing previous close; indices stream under Nubra's short
  names, so NIFTY and SENSEX stream again; margin is returned in rupees, not
  paise; the websocket no longer leaks subscriptions or stops for good after
  50 drops; and the session token stays out of the logs (#2798, #2810).
- **RMoney**: logs in with the saved Interactive key and secret in place of
  the XTS redirect, at RMoney's hosts without the old `:4000` and `:3000`
  ports. The REST calls and the live feed share one market-data session, so
  they no longer log each other out with "Invalid Token". History fetches a
  long range in one request and keeps after-close bars in the session's last
  bar; the master contract drops calendar-spread rows that duplicated
  futures; margin calls are spaced and retried once on HTTP 429; and order
  updates now stream from RMoney's Interactive socket (#2849).
- **Flattrade**: an order book is treated as empty only when the broker says
  exactly that, so a real failure is no longer logged out of sight on the
  order-book poll (#2250).
- **Zerodha**: currency ticks on the live feed show the right price. Every
  price was divided by 100, so a USDINR tick at 83.2575 showed as 8325750;
  prices are now scaled by the contract's segment as Kite sends them (CDS,
  BCD and NCO), and NSE, NFO, BSE, BFO, MCX and index ticks are unchanged
  (#2829).

### Security

- Bot commands are off for every bot until you turn them on, and each one
  asks first unless you allow it. A command that names one of OpenAlgo's
  secrets is refused (#2760, #2820).
- Codex runs commands in its sandbox, and OpenAlgo checks that the sandbox
  holds before the first command turn (#2820).
- A chat deleted mid-answer keeps its answer out of every chat, and a deleted
  chat's id is never given to a new one (#2821).
- A connector view runs in a sandboxed frame with no origin of its own and
  reaches only its own connector (#2816).
- MCP sign-in failures log the step, the HTTP status and the OAuth error
  code, never a token, secret or code (#2834).

### Development

- CI: every test file runs in a job or is listed as not run (#2796); the
  gthread platform jobs run in four parts balanced by measured time (#2836);
  the image check installs the pinned OpenCode 1.19.0 from npm (#2838); the
  Nubra and market timing test files run (#2801, #2813, #2824).
- Test fixes: hermetic agent tests and order and timing flakes (#2791,
  #2818); Flattrade order tests never reach the network (#2790); engine turn
  and discovery timing (#2831, #2832); Telegram's flood wait bounds (#2830,
  #2837).
- Production-grade rules and a self-review skill for agent-written code
  (#2793).
- Login evals: 42 cases over every way into an account (password, second
  factor, sessions, API keys, broker and device sign-in) and 4 on what a
  sign-in costs (#2720); its XTS post-back cases run on CompositEdge since
  RMoney's key login (#2853).
- Agent, security and cache evals: containment, reliability, behaviour,
  messaging and agent performance (#2715); secrets, injection, SSRF,
  redirects, identity and hygiene (#2717); cache correctness, freshness,
  inventory and performance (#2721). Each known failure names an open bug,
  and one that starts passing fails the run until it leaves the list.
- The Grok Bot setup skill gains notes on Historify, analytics recipes and
  SDK operations (#2241), and its daily login, weekly upgrade and box setup
  match practice (#2254).
- CI runs the CoinDCX plugin tests (#2847).
- Claude Code setup: a shorter `CLAUDE.md` that keeps only what the code
  cannot show, deny rules for what cannot be undone, `scripts/check.sh` run
  by a Stop hook, `REVIEW.md`, `CODEOWNERS`, and a page on how OpenAlgo is
  built with Claude Code (#2856).
- The views evals: 48 scripted cases, the web sources group among them
  (#2826, #2828).

### Dependencies

- No Python dependency changed; the SDK pin stays at 2.4.1. Frontend:
  `@openuidev/dashboard-library` 1.1.1 is added for the data cards.
- The Dockerfile is unchanged. `docker-compose.yaml`, `docker-build.sh`,
  `install/docker-run.sh` and `install/docker-run.bat` add the
  `openalgo_home` volume, and `install/install.sh` offers bubblewrap, which
  boxes a bot's commands away from OpenAlgo's folder, `.env` and database
  (#2760, #2787, #2799, #2817).

### Contributors

- **@marketcalls**: the OpenCode and Antigravity engines, the model menu,
  charts and data cards, web figures and sources, connector views and MCP
  sign-in, messages while the bot works, bot commands and the Codex
  sandbox, skills per bot and the backtesting skill, the built-in bot,
  export and import, the composer and live status, the update check,
  engines in Docker, CI and the release.
- **@Kalaiviswa**: the CoinDCX broker (#2843), the RMoney login, feed,
  history, margin and order updates (#2849), and the Nubra master contract,
  history, quotes, websocket and margin fixes (#2798, #2810).
- **@Abhinav25625**: Zerodha currency prices on the live feed (#2829).

### Agent: a connector's own view in the chat (MCP Apps)

- **A connector that draws shows its drawing.** When a connector's tool comes
  with its own view (the MCP Apps extension, as the public Excalidraw
  connector's Draw Diagram does), the view shows in the chat in place of that
  tool step, with the connector's earlier steps on one line above it ("Used
  Excalidraw: Read me"). It shows in bot chats and in the /trading Assistant
  panel, follows the light, dark and Analyzer themes, opens full screen with
  the expand button, and comes back when you reload the chat. The model still
  reads the tool's text answer.
- **Used in this session.** A button in the chat header, and in the /trading
  panel's header, lists what the chat used: its connectors, skills and web
  search. It shows only once the chat used something.
- **Show its views in chat.** A switch on each connector's Configuration tab,
  shown for a connector whose tools have views, on by default. Off, the tool
  still runs and the bot answers in words. Telegram and WhatsApp replies, and
  routine results sent as text to Telegram, WhatsApp, Slack or Discord, never
  show a view either, and the bot is told so, so it never says a diagram
  appeared.
- **A view is locked in.** It runs in a sandboxed frame with no origin of its
  own: it never sees OpenAlgo's cookies, pages or API, loads only from the
  hosts its connector declared, and cannot open a page or a popup unless you
  agree. It can call only its own connector's tools, through that
  connector's Allow, Ask first and Blocked settings, never OpenAlgo's
  trading or account tools. An Ask first call from a view runs once, on the
  approval its dialog opened, and is written to the audit trail like the
  bot's own, marked as coming from the view. A view whose connector now
  points to another server reaches nothing. A message a view sends shows in
  the chat as "From <connector>: ...", and a view goes full screen on its own
  only after you clicked in it. A tool only its view may call is never
  offered to the bot or read by its live views. The flag button on a view shows what it may reach, copies the
  details to report it, and switches off views from that connector.
- **Upgrade from 2.0.4.2.** One nullable column, `show_views` on the
  connectors table, is added on start; existing rows read as on and no row
  is rewritten. Existing connectors, chats and their stored steps work as
  before.

### Agent: Antigravity as an engine

- **Google Antigravity answers chats.** Install Google's Antigravity CLI
  (`agy`, 1.5.30 or newer) on the machine running OpenAlgo, find it in Agent
  settings under Engines, sign in with Google, run its safety test and turn
  it on for chats, then pick it in a chat's model menu. It answers in the
  Agent chat, bots, routines and the /trading Assistant panel with the same
  tool steps, usage lines and Stop as the other engines.
- **Sign in from Agent settings, wherever OpenAlgo runs.** Sign in with
  Google starts Antigravity's own sign-in and shows Open Google sign-in,
  which opens Google's page in your browser. Sign in there, then paste the
  code Google shows, or the full address of the page you end on, into the
  field and choose Send code. The same works on your desktop, a remote server
  and Docker. OpenAlgo checks the link is Google's before it shows it and
  the pasted code before it hands it to Antigravity, and never logs, keeps
  or shows the code again; it never reads what Antigravity stores. The
  sign-in expires 10 minutes after the link appears, and Cancel stops it.
  A code Google refuses ends the sign-in at once with "The Google sign-in
  failed. Start sign-in again." rather than a minute later.
  The sign-in belongs to OpenAlgo's own Antigravity folder, apart from the `agy` you use
  in a terminal: Antigravity reads Not signed in until you sign in once in
  Agent settings, even when your own `agy` is signed in, and signing in or
  out there never changes your own. Sign out runs `agy logout` there.
- **Engine files are yours alone on Windows.** OpenAlgo's engines folder,
  `%LOCALAPPDATA%\OpenAlgo\engines`, no longer takes the access list of
  your Windows profile, which another program can open to other accounts of
  the machine (Codex's Windows sandbox does). Only your account and Windows
  itself (SYSTEM) can open it and everything in it, Antigravity's sign-in
  included. OpenAlgo sets this for the account it runs as, when it starts
  and before every engine runs, so your existing engines, their sign-ins
  and their safety tests keep working. At start it does so in the
  background, so a large engines folder never delays OpenAlgo's start;
  until it is done the other engines run as before and Antigravity waits,
  with a sentence saying so. If Windows will not let OpenAlgo set it, the
  other engines run as before and only Antigravity stays off, with a
  sentence naming the folder, and Agent settings shows no terminal sign-in
  command for it. If another account can still open
  Antigravity's sign-in, Antigravity stays off and Agent settings names the
  file and the account.
- **A safety test Google's filter lets through.** Google's safety filter
  sometimes blocked Antigravity's answer to the safety test, whose check
  files had random names; they now have plain ones. When the filter still
  blocks the answer, the test says so: it is not a failure, and pressing
  Test again runs it again.
- **Only OpenAlgo's tools.** Before each reply OpenAlgo rewrites
  Antigravity's settings in its own folder: every action of Antigravity's own
  must ask first, and its shell, file and web actions are denied. It removes
  the plugins Antigravity unpacks there. OpenAlgo refuses each request
  Antigravity makes for itself, so only that reply's OpenAlgo tools run. A
  tool of its own that runs anyway stops the reply and switches Antigravity
  off. Its log is turned off and its usage reports are not sent.
- **OpenAlgo's own agent, on agy 1.5.30 and 1.5.31.** Every reply checks
  the commands Antigravity offers, to make sure it runs OpenAlgo's agent and
  not its default one with tools of its own. agy 1.5.31 adds a `usage`
  command to every session, which reports the account's quota without the
  model or any tool; OpenAlgo accepts it, so replies and the safety test no
  longer stop at once on agy 1.5.31. When the check does stop a reply, the
  safety test says "OpenAlgo could not confirm that Antigravity runs
  OpenAlgo's own agent" and no longer blames Antigravity's default model or
  suggests choosing a model from another sign-in.
- **Pick an Antigravity model.** The chat's model menu lists the models
  your Google account offers in Antigravity, by their names, under
  Antigravity after Its default model, which stays as it was, and the
  Engines page lists them in Model to test on. A model picked from the menu
  answers in the chat and in bots, and the safety test on it says "It ran
  on" that model. For a model with thinking levels the menu offers
  Thinking, and the chat's Thinking picks the model's level, or the level it
  offers nearest, which the chat then names.
  OpenAlgo learns the list by starting Antigravity as for a reply and asking
  it for a session, never sending a prompt, and then removes the
  conversation Antigravity kept of that session. It asks again only when
  you sign in, even as another Google account from a terminal, choose Check
  again or Antigravity is updated, forgets the list when you sign out, and
  never asks while
  a reply needs Antigravity: a chat that starts while the list is being read
  stops the reading and goes first. A reply stops before your message is
  sent if Antigravity changes the model, the mode or the thinking level
  OpenAlgo set.
- **Your own Antigravity settings stay out.** Your `~/.gemini` settings, MCP
  servers, plugins and rules are not loaded. If the machine has an
  Antigravity administrator policy file (`admin_settings.json`), OpenAlgo
  does not run Antigravity and Agent settings names the file.
- **Cards and charts with every answer.** A quote card, a chart or a view
  that a tool draws during an Antigravity reply shows with the answer and
  stays when the chat is reloaded. Antigravity adds a summary of its own to
  each tool call it reports, and OpenAlgo now matches a call to its card by
  the arguments the tool takes alone, the same way for every engine. A card
  that no reported call takes is written to the log with the tool's name.
- **Orders are not offered.** Antigravity's wait for a tool call is unknown,
  so it gets no tools that need your approval: no orders, and no connector
  tools set to Ask first.
- **Held to 4 GB.** A reply whose Antigravity grows past 4 GB of memory is
  stopped, with a sentence saying why.
- **Windows, macOS, Linux and Docker.** In OpenAlgo's Docker install,
  install Antigravity inside the container and sign in with the command
  Agent settings shows; `install-docker.sh` offers to install it with Claude
  Code, Codex, Grok Build and OpenCode. The program and the sign-in stay on the
  `openalgo_home` volume, so an image update or a recreated container keeps
  them. On Linux and macOS
  Antigravity's own home is under `~/.local/state/openalgo/engines`, so the
  sign-in also survives a restart.

### Agent: OpenCode as an engine

- **OpenCode answers chats.** Install OpenCode (`npm install -g opencode-ai`)
  on the machine running OpenAlgo, find it in Agent settings under Engines,
  run its safety test and turn it on for chats, then pick it in a chat's
  model menu. It answers in the Agent chat, bots, routines and the /trading
  Assistant panel as Claude Code and Codex do: the same tool steps, order
  approvals as cards in the chat and the Inbox, usage lines and Stop.
- **Its free models need no sign-in.** With no sign-in stored, OpenCode runs
  its free models, and Agent settings says so. To use a provider you have an
  account with, run `opencode auth login` on that machine. OpenAlgo never sees
  the password or key, and learns the sign-in only from `opencode auth list`.
- **Only OpenAlgo's tools.** Each reply runs OpenCode with every permission of
  its own denied and only that reply's OpenAlgo tools allowed, so its shell,
  file, web and task tools are not offered. It runs no commands, even for a
  bot whose commands are on. Anything else that runs stops the reply and
  switches OpenCode off. Web search uses OpenAlgo's own web tools.
- **Your own OpenCode settings stay out.** OpenCode runs with a home and a
  settings folder of OpenAlgo's own, so your `~/.config/opencode` and
  `~/.opencode` settings, rules, agents, plugins, MCP servers and AGENTS.md,
  and a folder's OpenCode settings, are not loaded. Your sign-in still
  works: OpenCode keeps reading it from its usual data folder. Its sessions
  and its folder for machine-wide settings are OpenAlgo's own too, so an
  OpenCode console account's organisation settings do not load.
- **OpenCode waits while other settings could reach it.** While the machine
  has OpenCode settings an administrator manages, or OpenCode has a sign-in
  that loads settings from a server (a `wellknown` sign-in), OpenAlgo does
  not run OpenCode, and Agent settings says why and how to remove it. Each
  reply checks again before it starts.
- **OpenCode's default is your recent model.** OpenAlgo runs OpenCode with
  homes of its own, so OpenCode could not see the model you last used in it
  and fell back to an OpenCode Zen model, which fails while a Zen key that
  has expired is stored. OpenAlgo now reads your recent-model list
  (`~/.local/state/opencode/model.json`, never your keys) and uses the newest
  model OpenCode lists as its default, for chats and the safety test.
- **The safety test runs on the model you choose.** The Engines row has a
  "Model to test on" choice: one of the models OpenCode lists, or its
  default. OpenAlgo keeps it for later tests once a test runs on it, and the
  choice shows it even when OpenCode no longer lists it. With none chosen it
  uses the first model you added for OpenCode and kept switched on. The
  result says which model it ran on. If a test on the default does not
  answer, the row says so, names the model the default was, and asks for a
  model from another sign-in.
- **An expired key names its sign-in.** When a key has expired or is
  refused, the reply and the safety test say which sign-in it is (the
  OpenCode Zen key, sign-in "OpenCode"; OpenCode Go; or the provider's own)
  and how to fix it: `opencode auth logout` and choose that sign-in to drop
  only that key (Zen's free models then need no key, your other sign-ins
  stay), or a new key from OpenCode Console added with `opencode auth login`
  (the `docker exec` form in a container), or a model from another sign-in.
  OpenCode Go with no active plan or a bad key says to check the plan and
  the key. The key and your workspace are never shown.
- **In OpenAlgo's Docker install.** `install-docker.sh` offers to install
  OpenCode in the container with Claude Code, Codex, Grok Build and
  Antigravity, with OpenCode's default installer, which installs OpenCode 1.
  To choose OpenCode 2, run `opencode upgrade --major` in the container, or
  OpenCode's installer for it (`https://opencode.ai/v2/install`) with a
  pinned `--version`; OpenAlgo then runs it on the container's own OpenCode
  data and sign-ins. The installer prints the sign-in for the OpenCode in the
  container (`opencode auth login`, on 1.x and 2.x alike), the command Agent
  settings shows.
- **A long OpenCode 2 chat it cannot shorten.** OpenCode 2 shortens a long
  chat's session itself before it goes on. When it cannot, the reply now
  says "OpenCode could not shorten this long chat to go on with it. Choose
  Start fresh in the context ring beside Send, or press Ctrl+Shift+K in the
  message box, then send your message again. Or start a new chat." in place
  of a general provider error that said to try again, which would meet the
  same long session. When it meets this on a session the reply has just
  opened, Start fresh would not help: the model's context window cannot
  hold OpenCode 2's own instructions and tools, so the reply says "This
  model's context window is too small for OpenCode 2 to answer in. Choose an
  OpenCode model with a larger context window and send your message again,
  or start a new chat on another model." When the reply's own tool results
  filled the window of a session it opened, the reply says so: "This
  reply's own tool results filled the model's context window, and OpenCode
  2 could not make room to answer. Ask for less in one message, choose an
  OpenCode model with a larger context window, or start a new chat on
  another model."
- **OpenCode 2 stays on when a model asks for a tool it does not have.**
  OpenCode 2.5.1 refuses a call of one of its own tools that OpenAlgo keeps
  out with words of its own, and nothing runs. OpenAlgo read that refusal as
  a tool that ran, ended the reply and switched OpenCode off; it now reads
  it as the refusal it is, and the reply goes on. That holds too for a
  made-up tool name longer than 64 characters, and for the name of a tool
  an earlier reply offered.
- **OpenCode's sign-in commands stay on its row.** OpenCode keeps a sign-in
  for each provider, so its Engines row shows `opencode auth login` (to add
  a provider or replace a key) and `opencode auth logout` (to remove one)
  whenever OpenCode is installed, also once a provider is signed in, in the
  `docker exec` form in a container.
- **A busy service says so.** When the model's service is overloaded, rate
  limited or down (OpenCode Go's "The inference service is overloaded"),
  the reply and the safety test say the service is busy and to try again in
  a minute, instead of blaming your plan or key. The plan or key sentence is
  only for errors that say so, and an error about your plan or subscription
  reads as one even when it also says to try again later.
- **OpenCode starts on your model.** A chat on "OpenCode: its default
  model" could start on an OpenCode Zen model and fail on an expired Zen key
  when OpenCode's model list was slow to read. OpenAlgo now settles the model
  before OpenCode starts, in the safety test's order (the model you chose,
  else the first one you added and kept switched on, else your recent model,
  checked against the last list OpenCode gave when it cannot list its models
  now), and starts OpenCode on it, as both its model and its small model. A
  model OpenCode does not offer stops the reply with a sentence saying so. A
  chat right after OpenAlgo starts waits briefly for its first check of
  OpenCode, so it starts on that model too. OpenCode's extra call that names
  each session is off, so a reply calls only that model.
- **The log says what OpenCode said.** A safety test that does not pass now
  logs OpenCode's own words for the failure next to the result. Those words,
  and those of any error the reply shows in other words, are logged with
  keys and account ids hidden.
- **A message that begins with "/" reaches the model.** OpenCode runs such a
  message as one of its own commands; OpenAlgo now sends it as the trader's
  message instead.
- **A folder OpenAlgo cannot use is named.** If OpenCode's own folder is open
  to other accounts or is not a folder, Agent settings names it and says to
  make it yours or remove it.
- **Any model OpenCode lists.** The model picker shows what `opencode models`
  prints, up to the 128 characters a model id may have.
- **Held to 4 GB.** A reply whose OpenCode grows past 4 GB of memory is
  stopped, with a sentence saying why.
- **Engines wait through an approval.** While a tool call waits for your
  answer, OpenAlgo now tells the engine the call is still going, so an engine
  that gives up on a quiet call waits instead. An order an engine gives up on
  anyway leaves the Inbox as declined, and OpenCode is never asked about an
  order it could not wait for.
- **No answer without OpenAlgo's tools.** If OpenAlgo's tools did not start
  for an OpenCode reply, the reply stops and says so instead of answering
  without them.
- **A stricter tripwire.** A tool of the engine's own still running when a
  reply is stopped, or a call that looks like one of OpenAlgo's tools but
  never reached them, now switches the engine off like any other tool of its
  own. A reply whose engine's memory cannot be read is stopped.
- **A chat OpenCode no longer has starts afresh.** When OpenCode no longer
  has a chat's earlier messages, the reply says so and goes on, instead of
  failing.
- **OpenCode in the Docker install too.** Install it in the container with
  OpenCode's own installer, which needs no Node.js, and sign in there, or use
  its free models; Agent settings shows the `docker exec` commands. The
  program, your sign-in and OpenCode's record of each chat stay on the
  `openalgo_home` volume, so a chat goes on after the container is recreated.
  CI installs the real OpenCode in the image on every pull request and checks
  that it is offered only OpenAlgo's tools and runs nothing else.
- OpenCode runs on Windows, macOS and Linux, and in the Docker install. On
  macOS and Linux its record of each chat is kept in your home folder, so a
  chat goes on after a restart.

### Agent: one model menu for every AI

- **AI, then Model, then Thinking.** The chat's model menu lists every AI
  you have connected: each engine that is on for chats and passed its safety
  test, the ChatGPT plan once you sign in, OpenAI and Anthropic with a stored
  key, the provider a LiteLLM key serves, and your local servers. Pick an
  AI, then one of its models, then how hard it thinks (Auto, Low, Medium or
  High). A model you have not added yet is added when you pick it, so you no
  longer leave the chat to add one in Agent settings. The same menu is in
  the chat header, a bot's default model and the /trading Assistant panel.
- **An engine opens the chat by itself.** When an engine that passed its
  safety test is switched on for chats, or passes the test while it is on,
  and it has no model yet, OpenAlgo adds its default model, which the menu
  lists first as Its default model. An install with only an engine then
  reaches the Agent chat. An engine that already has a model, on or switched
  off, gets no other, and the test OpenAlgo runs by itself after an update
  adds none.
- **The Engines page installs, signs in, tests and switches.** Its Model to
  add list and Add as model button are gone: an engine's models are in the
  chat's model menu. Your saved models keep their ids, so bots, routines and
  conversations stay on the model they had.
- **A model you switched off stays out of the menu.** If it was your only
  one, the chat says to switch it back on in Agent settings > Models.

### Agent: describe a strategy and the agent backtests it on your data

- **Backtest in plain words.** Ask "backtest a supertrend long only strategy
  on SBIN for 5 years, daily, 10 lakh capital, 95 percent". The agent writes
  the strategy, runs it on your own bars (Historify first, then the broker),
  fixes its own mistakes up to 3 times, and explains the result from the
  run's own numbers. Defaults it chose are named, and it asks only when the
  test cannot run without an answer.
- **A result card.** The strategy, symbol, interval, period, capital and
  position size; net profit, return, CAGR, max drawdown in percent and
  rupees, trades, win rate, profit factor, Sharpe, exposure and charges; the
  equity curve against NIFTY, the drawdown, each year's return in green or
  red, the best and worst trades, and buttons for the tearsheet, the trades
  CSV and the code that ran. In the /trading Assistant panel, a backtest of
  the chart's own symbol and interval can put its trades on the chart. On
  Telegram and WhatsApp you get the main figures and the tearsheet's link.
- **Every model.** API models, Claude Code and Codex all backtest the same
  way, through the new Backtesting skill. Turn it on in a bot's Skills page;
  for the /trading panel, turn it on for the built-in bot.
- **Safe to run without asking.** The strategy is checked against a strict
  allowlist before it runs: every part of the code is checked, and any kind of
  Python statement or expression not on the list is refused, type annotations
  among them. It then runs in a separate process with no API key and no
  secrets, under a time limit and memory and output caps. It cannot place an
  order, reach the network or read your files. Your last 200 runs are kept,
  up to 500 MB, and only you can open their tearsheets and trades.
- **Backtesting comes only with its switch.** The Tools page never lists the
  backtest tools, and a bot gets them only when its Backtesting skill is on.
- **Code routines say why a busy script stopped.** On Linux and macOS, a
  routine's Python that keeps the processor busy past its time limit is
  reported as past its time limit, not as a bare exit code.
- **Code routines hold to their memory cap on Windows at once.** A routine's
  Python that asks for more memory than its cap in one go now gets a
  `MemoryError` straight away, instead of using it until the next check.

### Agent: the figures a tool read show as the chart their shape calls for

- **The right chart, from the numbers the tool read.** Ask "compare SBIN and
  HDFCBANK over a year", "who holds RELIANCE", "top gainers today" or "my P&L
  by position" and the answer carries a card drawn from the stored result: a
  ranking as bars, a change up or down as bars either side of zero, parts of
  a whole as a donut (or one segmented bar), parts over time as stacked bars,
  a before and after as a dumbbell, a value within its range as a meter, one
  instrument's price over time as a line in rupees, two to five instruments
  as lines indexed to 100 at a date the card names, two to four instruments
  side by side, and one headline figure as a large number.
- **The model never types a figure into it.** Every read is labelled in the
  turn, and the model asks for a view by that label and a shape. The view is
  chosen and checked in code; a result that does not fit the shape asked for,
  or fits none plainly, is a styled table with a line saying why.
- **Your own figures, read as they come.** P&L and funds a broker sends as
  text, a day's move worked out from the previous close, shareholding by
  quarter, both sides of an option chain, and order book times in the
  broker's own format are all read right. An order book, positions or a
  results calendar stay a table: their rows are separate entries, never one
  line over time.
- **Chart or table, always.** Every chart has a Table side with the stored
  rows, and a view of several results says which result each row came from.
  Figures use Indian grouping (1,23,45,678.50, 1.2Cr), gains and losses keep
  the price charts' green and red, and series take their own palette,
  checked for colour vision in light, dark and the Analyzer.
- **Connectors and custom MCP servers too.** A connector's `connector.json`
  may name the shape of a read tool's answer, and an MCP answer that sends
  structured data beside prose is read and drawn. Reads follow the existing
  connector permissions.
- **Every model and surface.** API models, Claude Code and Codex, the chat,
  the /trading Assistant panel and voice, whose view lands on the screen
  while the answer is spoken. Telegram and WhatsApp get the view's table as
  text, and a routine's report and a check-back's answer carry it after their
  text.
- **What is not drawn here.** Figures from a web search or a web page, which
  are drawn as a view that cites the page instead (see the next stanza), and
  a result from an earlier turn or another chat. A read that left rows out (a
  long history, a page of a connector's answer, a query that matched more)
  is shown as a table that says what it left out, never ranked or totalled.
  A before and after whose two marks would overlap, such as five stocks' day
  lows and highs at very different prices, is a table that says so. A saved
  view or page is not a source yet.

### Agent: charts of figures from the web draw again, on every model

- **Ask for a chart of figures from the web and get one.** "Get the
  shareholding pattern of RELIANCE and visualise it" draws a donut again,
  with a Sources line naming the site the figures came from. From 14 December
  the assistant refused this with "Charts here only work from broker or
  exchange data".
- **Every model and surface.** API models, Claude Code, Codex, Antigravity
  and OpenCode, on the chat page and in the /trading Assistant panel. Claude
  Code now gets the chart tools whole on both surfaces, so it never has to
  look one up first, and the panel beside the chart draws one compact view
  instead of saying it cannot.
- **Labelled, always.** Figures from a page opened this turn are cited with
  that page; figures you gave or the assistant worked out say "Numbers typed
  by the assistant". Market and account figures are still read from data,
  never typed: a price or anything worked out from one (change, 52-week high
  or low, VWAP), traded volume, open interest, Greeks, and account figures
  (your P&L, funds, holdings, positions). Figures a tool read are still drawn by the tool from its stored
  result, never retyped.
- **Telegram and WhatsApp get the figures as text.** A turn a chat app
  started is not offered render_ui or its guide, so it never writes a view the
  trader cannot see. A show_data view of figures a tool read goes out as a
  table of the stored figures, and the assistant is told it is sent, so it
  types no second one.
- **Company figures from the right pages.** Asked for a listed company's
  market cap, P/E, results, ratios, shareholding or peers, every model opens
  its screener.in page first, with no search. When that page is missing,
  cannot be read, shows no date or holds a price-based figure that is not
  today's, it moves to BSE or NSE, then the company's own investor pages, then
  Trendlyne, Tickertape, Moneycontrol or Value Research, and says in one line
  which source it used and why. Sources that disagree are named as disagreeing
  and the exchange's figure is given. News, blogs, LinkedIn and Wikipedia are
  never the source of a figure. Your preferred sources in the web settings
  still lead: screener.in stays first only while it is one of them, and your
  other sites come first among the aggregators.
- **Comparisons are drawn unasked.** A figure compared across three or more
  companies or periods comes with a chart in the first answer.

### Agent: Claude Code and Codex in the Docker install

- **Engines run in the container.** OpenAlgo in Docker no longer turns the
  engines off. Install Claude Code or Codex inside the container with the
  vendor's own installer, which needs no Node.js, then sign in once yourself:
  `docker exec -it openalgo-web /home/appuser/.local/bin/claude auth login`
  shows a link and takes the code back; Codex signs in with a code from Agent
  settings. Agent settings, Engines, shows each command already prefixed with
  `docker exec -it openalgo-web`.
- **Kept across updates.** The container's home is now the `openalgo_home`
  volume, in `docker-compose.yaml` and in what `install-docker.sh` writes, so
  an image update keeps the engines and your sign-in. `install-docker.sh` can
  install both for you (it asks, default No) and prints the sign-in commands;
  it never signs in, and `openalgo-backup` never copies that home. As on a
  direct install, whatever runs as the container's user, an uploaded strategy
  included, can read that home, and what is written there now outlives an
  update; `docker compose down -v` deletes it.
- **Tested in the image.** CI runs the engines' safety Test inside the built
  image on amd64 and arm64, on pull requests and on the images it publishes,
  and checks there, with the real Codex signed out, that its own sandbox does
  not start and that Agent settings says so.
- **Codex's own sandbox in Docker.** Docker's default settings stop Codex's
  own sandbox from starting, as do Linux systems that restrict user
  namespaces, such as Ubuntu 23.10 and later. Codex runs no command unless a
  bot's commands allow it, and in a container they run only at Full access.
  Agent settings now says so on Codex's row wherever that sandbox cannot
  start (Codex 0.174.0 and later).
- **Commands in a container run only at Full access.** OpenAlgo cannot box a
  command in a container (Docker, Podman or Kubernetes), and Docker's default
  settings stop Codex's own sandbox too, so at Ask for approval and Approve
  for me a bot runs no command there, on any model. Asked for one, it names
  Full access and opens the bot's Commands page, which says why, or, for a
  chat with its own level, names that chat's command menu under the message
  box. Choosing Full access, for a bot or for one chat, first asks you to
  confirm that commands then run without a sandbox and without approval
  cards, can read OpenAlgo's own files, `.env` and the broker keys in it, and
  could place an order without the order approval card. OpenAlgo refuses Full
  access in a container without that confirmation, and the bot's history
  records it. With bubblewrap installed in the container, an API model runs
  no command at all, Full access included, and the Commands page says so.
- **A replaced engine is noticed by its content.** The safety Test's record of
  the program now holds what its files contain, not only their size and time:
  the program, the script its command runs and, for Codex installed with npm,
  the native Codex that script starts. A program swapped for another of the
  same size and date still has to pass the Test again. After this update each
  engine runs its Test once more, by itself when "Re-test engines
  automatically" is on.

### Agent: Grok Build in the Docker install

- **Install and sign in inside the container.** Install Grok Build in the
  container with xAI's own installer, `docker exec -it openalgo-web bash -c
  'curl -fsSL https://x.ai/cli/install.sh | bash'`, then sign in with a code
  from Agent settings, or with `docker exec -it openalgo-web
  /home/appuser/.grok/bin/grok login --device-auth`. The program and your
  sign-in stay on the `openalgo_home` volume across image updates.
  `install-docker.sh` now offers to install it with Claude Code and Codex
  (it asks, default No) and prints its sign-in command.
- **Tested in the image.** CI installs the real Grok Build, signed out, in the
  built image on amd64 and arm64, checks that OpenAlgo finds it and reads it
  as signed out, and starts its ACP server the way a turn starts an engine,
  asking it only to initialize. OpenAlgo does not run Grok Build replies yet.
- **Grok Build on Windows.** xAI now publishes a Windows installer. OpenAlgo
  has not been checked against Grok Build on Windows, so Agent settings now
  says "OpenAlgo does not support Grok Build on Windows yet." and names the engines
  it does offer there, in place of saying Grok Build is not available there.

### Agent: a chat's own command level from every surface

- **The card opens the chat.** In a container, when a chat's own level is
  below Full access, the settings card now opens that chat on the Agent page,
  where its command menu is: from the /trading Assistant panel the card's
  button does, and Telegram and WhatsApp get the chat's link. On that chat
  itself the card names the menu under the message box and shows no button.
- **No Full access by a race.** In a container, a request that does not
  confirm Full access can no longer put a bot or a chat back at Full access
  after another request lowered it: the save is one conditional write, and
  such a request is asked to confirm instead.

### Agent: Search, Inbox, Automations and New chat as one row of icons

- **One row at the top of the chat sidebar.** A Search pill, then round icons
  for the Inbox, Automations and New chat, after the button that collapses
  the sidebar. The wide New chat button, the Inbox and Automations rows and
  the Search chats field are gone, with no setting to bring them back.
- **The Inbox icon carries the count** of what waits on you as a small badge
  (9+ above nine), and its tooltip and screen reader label say the number. It
  is filled while the Inbox is open.
- **Ctrl+K (Cmd+K on a Mac) goes to Search** from anywhere on the Agent page,
  expanding a collapsed sidebar first. Search finds messages in your chats as
  the Search chats field did, in the same place. Escape clears it and keeps
  it focused; in an empty pill, Escape is left to the page. On a narrow
  touch screen the pill drops its magnifier so the word Search fits; the
  sidebar keeps its 256 px.
- **A collapsed sidebar keeps every icon** in a column: Show conversations,
  Search, Inbox, Automations and New chat. Before, it held only the first and
  the last, and the Inbox did not open there from its link.

### Agent: commands run in a sandbox OpenAlgo checks, and never name its secrets

- **Codex runs commands below Full access in its Windows sandbox.** Codex
  0.174.0 on Windows has no sandbox unless its Windows sandbox is set, yet it
  reports a read-only one, so OpenAlgo stopped every Codex command turn at Ask
  for approval and Approve for me with a message saying Codex did not switch
  its own tools off. OpenAlgo now starts Codex with that sandbox on for those
  turns, without changing your Codex settings: the elevated one when your
  own Codex settings choose it, the unelevated one otherwise. It keeps what
  a command writes in its work folder, not what it reads. OpenAlgo reads back
  from Codex that it is on, and a Codex that does not turn it on runs no
  command, and the chat says why.
- **OpenAlgo checks Codex's sandbox after each Codex update.** Before Codex's
  first command turn below Full access after an update, on every computer,
  OpenAlgo runs a check command in Codex's sandbox, which asks no model. If
  it writes outside its folder, Ask for approval and Approve for me run no
  command until Codex is updated again. If it cannot run, or Codex does not
  answer it in time, Windows runs no command for that turn; macOS and Linux
  keep the other checks and log it. A result counts only for the Codex
  version, the Windows sandbox (elevated or unelevated) and the sandbox
  OpenAlgo gave it, so changing any of them checks again. The Codex row on
  the Engines page says in one line what the last check found for the
  version installed: that the sandbox held, or why commands below Full
  access are refused.
- **A folder with a short Windows name works.** Codex 0.174.0's Windows
  sandbox refused every command in a folder spelled with an 8.3 short name,
  such as the temporary folder of an account whose name is longer than 8
  characters. OpenAlgo now gives Codex each folder spelled out.
- **Each refusal names its cause.** A turn Codex's sandbox stops says that
  the sandbox is not on, did not hold, or could not be checked, and what to
  choose instead.
- **Codex may not take a command outside its sandbox.** When Codex asks to
  run a command again outside its sandbox, or with more folders than it
  allows, OpenAlgo declines without a card, even for a saved command, and
  the step says why.
- **A floor under every level.** A command whose words name a `.env` file,
  OpenAlgo's database, its key vault, the folders it keeps its AI engines in
  or an AI engine's sign-in folder is refused without a card, even when
  saved: for an API model at every level, Full access included, and for
  every command Claude Code or Codex asks OpenAlgo about. It also reads a
  word as a shell does once its quotes and escapes are gone, leaves out an
  NTFS stream suffix, follows links and short names, and finds a hard link
  to a secret file. It reads words only, so it is not a boundary; the
  run-commands setting and SECURITY.md say what it cannot see.
- **What isolates a command is one table.** SECURITY.md shows, for each
  model kind, level and computer, what isolates a command, "none on this
  computer" included, and what each layer adds. The run-commands switch says
  that a command can read the sign-ins of your AI engines, and the Ask for
  approval hint says that when Codex's sandbox blocks a command you
  approved, Codex may run it again outside its sandbox without asking. The
  Approve for me hint says that Codex's own reviewer answers when the model
  asks to run a command outside the sandbox.
- **Upgrade from 2.0.4.2.** On Windows, Codex at Ask for approval and
  Approve for me used to stop every command turn with that message unless
  your Codex settings turned its Windows sandbox on; those turns now run in
  Codex's sandbox. Nothing that ran before now writes less. The first such
  turn after the update, on every computer, runs the check command first,
  once per Codex version and sandbox; its result is kept as a setting, and
  no stored data changes. A command that names one of OpenAlgo's secrets, which ran
  before, is now refused.

### Telegram: the bot comes back after a restart even when Telegram is unreachable at boot

A bot you left running was already started again at boot, when Telegram
answered at once. It tried once, though: Telegram out of reach for about
two and a half minutes after boot (a host reboot, a network that comes up
late), a 502 or a 429 to the token check, or Telegram asking the bot to wait
left it stopped until you pressed Start Bot.

- **It keeps trying while you have it started.** No connection, a timeout,
  a Telegram server error, a 400 or a 429 that names no wait is tried again
  after 10 seconds, then 20, 40 and so on up to five minutes between attempts. When Telegram
  asks the bot to wait (flood control), it waits exactly as long as Telegram
  names. Start Bot during a wait after a network error tries at once without
  starting a second bot; during Telegram's own wait it answers how long is
  left instead, since Telegram sets that wait.
- **What ends the attempts.** Stop Bot, at once. A token Telegram refuses
  (401 or 404): the log says so plainly (never with the token in it), the bot
  stays set to start, and /telegram says why. Telegram answering 403 Forbidden
  or 409 Conflict, or a fault in OpenAlgo itself, logged with its cause.
- **Start Bot no longer stops at the token check.** Only a refused token (401
  or 404) is refused there. A server error or a 429 to that check starts the
  bot, which then keeps trying as above, or tells a bot waiting after a
  network error to try now.
- **The boot no longer waits for Telegram**, and a start that takes longer
  than five seconds is no longer logged as an error. The log reads "Telegram
  bot @name resumed after restart." when it is back, and a warning per failed
  attempt names the attempt and the next try. A boot that cannot read the
  bot's settings says so in a warning instead of leaving the bot stopped
  without a word.
- **The running and stopped states are checked when saved.** A running state
  that was not saved would leave the bot stopped after the next restart, and
  a stopped state that was not saved would start it again. Either is warned
  about and saved again 30 seconds later, unless the bot was started or
  stopped again in the meantime.
- **A 409 Conflict no longer marks a polling bot stopped.** The log says
  another copy of the bot is running with the same token, and the bot's
  status stays as it is.
- **/telegram shows the bot reconnecting.** A page opened while the bot is
  connecting, waiting to try again or stopping says which, with the next
  attempt ("Start Bot tries now" only where it does), and reads the status
  again every two seconds until the bot runs, stops or Telegram refuses the
  token. The bot status (`/telegram/bot/status` and the page data) gains a
  `connection` field with the state, the failed attempts and the seconds to
  the next one.

### Agent: bots run commands, when you turn it on

- **Off for every bot until you turn it on.** A bot's Commands page has the
  switch, with a warning of what a command can reach on this computer, and it
  sits in the bot's details with its other switches. The built-in bot, which
  also answers the /trading Assistant panel, has the same switch, off too. Ask
  a bot with it off to run something and it says the switch is off, with a
  button to its Commands page.
- **Four levels.** Ask for approval; Always allow this command (saved exact
  commands, per bot, model kind and folder, with no prefixes or wildcards);
  Approve for me (the engine's own reviewer on Claude Code 2.1.345 and Codex
  0.174.0 or later, which asks you when it cannot decide; an older engine and
  an API model ask you); Full access, a second choice with its own warning.
  Turning commands on always starts at Ask for approval. A chat can use
  another level than its bot. Voice never runs commands, on any model.
- **Every model kind.** Claude Code gets its Bash tool, with the level as its
  permission mode and its questions sent to you as cards. Below Full access it
  asks about every command whatever allow rules your own Claude Code settings
  hold, and it never reads a project or local settings file, so a file a
  command writes cannot give it allow rules or hooks; if you turned its
  sandbox on, the sandbox stays on but no longer approves commands by itself.
  Codex gets its shell with a matching sandbox and approval policy, and starts
  in the bot's work folder; at Ask for approval it runs the commands it
  counts as read-only without asking, which the level says. A Codex turn does
  not start while Codex would load project settings for the work folder or
  the chat's folder, or while a file in Codex's own rules folder
  (`~/.codex/rules`, where its "don't ask again" answers go) holds anything
  but plain rules that ask or refuse; it names the file to fix. An API model gets a
  `run_command` tool that runs in PowerShell on Windows and bash or sh
  elsewhere, streams its output into the step, stops after a time limit, and
  caps its output at 1 MB and its memory at 2 GB (on macOS, which holds no
  memory limit for a process, by a check every half second only), and kills
  the whole process tree on Stop.
- **Secrets stay hidden.** A command's live output, its result, its step,
  its record and the card hide OpenAlgo's own keys from `.env` (the pepper,
  the app key, the broker's key and secret) wherever they appear, also in
  hex, base64 or cut across lines, any value named as a key, secret, token,
  TOTP or password, an Authorization or Cookie header, the brokers' session
  tokens (`susertoken`, `jKey`, `enctoken`, feed and access tokens) and the
  common key shapes, on every model kind, while instrument tokens, symbols
  and order ids stay as they are. A `.env` value shorter than 12 characters,
  or of one kind of character, is hidden only where it is named, and the log
  says which. A long output is cut to its start and end only after its
  secrets are hidden. A command holding one cannot be saved. Grok and other ACP engines do not run commands.
- **A work folder per bot**, in your user's data folder, outside OpenAlgo's
  own folder, and changeable to any folder that is not inside OpenAlgo's
  and does not hold the temp folder backtests and routines run in,
  however its path is written (links, junctions, short names, a trailing dot,
  `\\?\` and network paths are all seen through or refused). Its `.home`
  keeps the bot's home between commands; temporary files last one run. A
  command's environment carries none of OpenAlgo's own settings (API keys,
  the pepper, broker keys, database URLs).
- **Linux with bubblewrap hides OpenAlgo** from an API model's commands, after
  a self-check at start. A broken box refuses commands and says how to fix it.
  `install.sh` offers to install bubblewrap on Ubuntu and Debian. Windows,
  macOS, Docker and Linux without bubblewrap say plainly that a command can
  read OpenAlgo's keys and call its API on 127.0.0.1, so it could place an
  order without the order card (see SECURITY.md).
- **Orders still ask.** OpenAlgo's order tools raise the order card at every
  level, and a routine that may trade alone never runs commands.
- **Approvals everywhere.** A command card shows the command with numbered
  lines, its length, and any invisible or reordering character as a marked
  code (a command holding one of the reordering kind is refused), its folder
  and the bot, and says that Always allow trusts files the bot can change,
  with Approve once, Always allow this command and Deny, in the chat,
  the /trading panel, the Inbox (where a routine's run waits on it until it
  expires), Telegram (three buttons) and WhatsApp (reply approve, always or
  deny). Each card is answered once.
- **A record of every command**: the bot, chat, command, folder, level, who
  approved it, the exit code and how long it took, in the bot's details.
- **Migration.** `upgrade/migrate_agent_commands.py` adds the bot, built-in
  bot and chat columns and the saved-command and record tables; it runs from
  `migrate_all.py` and is safe to run twice.

### Fixes: times on India's clock, and what the agent carries between turns

- **Market timings on India's clock on any server.** On a server whose clock
  is not set to IST, such as a cloud machine in UTC, `/api/v1/market/timings`
  gave a regular day's sessions 5 hours 30 minutes late (NSE at 14:45 instead
  of 09:15). Every session now counts from midnight IST, as the holiday and
  special sessions already did. The holidays list with no year asked for gives
  the year it is in India, and the admin Market Timings page shows today's
  sessions and a checked date's in IST, for the day it is in India.
- **A currency option expires at 12:30 everywhere.** The Strategy Builder
  counted a currency leg without the server's expiry time to 15:30, three
  hours late, and the straddle chart counted every exchange's days to 15:30.
  Both now use the contract's own cut-off: 12:30 for currency on NSE (CDS)
  and on BSE (BCD), which the Greeks now give BCD too.
- **An approval from the Inbox resumes the turn it paused.** An approval or
  an answer given in the Inbox after a later question in the same chat ran
  with that later question's settings: beside the chart instead of in the
  chat, or the other way round, with its trading and web search switches.
  The Inbox item now keeps the question its turn was asked with, and the run
  resumes with that question's settings.
- **Claude Code and Codex read what the backup model answered, past a
  report.** When a backup model answered while the engine could not, the
  engine's next turn is handed those answers. A routine's report written into
  the chat after them hid them all; the engine now reads past reports, which
  reach every turn on their own, to its own last answer.
- **A reply in a Code routine's run chat sees what the code printed.** The run's
  chat opens with the code's output, but no model turn had read it, so asking
  the bot about it there found nothing. Every turn in that chat now reads the
  output as outside text, on API models, Claude Code and Codex.
- **Run now of a check keeps the scheduled run's findings.** When a scheduled
  check had found something and was waiting for a free slot, pressing Run now
  dropped the waiting run's findings, so the check ran again later. The
  waiting run now keeps its place and starts with what it found.
- **Quieter logs for premium charts.** A combined premium or straddle chart
  wrote two INFO lines for every bar, about 3,000 lines a view. Finding the
  ATM strike and building an option symbol now log at DEBUG.
- **No false gamma flip.** Where every option's gamma rounds to zero, as for
  strikes far from spot just before expiry, the strike profile reported a
  gamma flip at the price nearest spot. A flip is now reported only where the
  total really changes sign.
- **Crypto and global index prices without stray decimals.** A price with no
  tick that float arithmetic left long, such as 0.30000000000000004, showed
  eight decimals. It is now read to twelve significant digits first, so it
  shows 0.3000.
- **The /trading Assistant follows the built-in bot's model.** The panel sent
  the bot's model as the chat's own pick, so a chat opened before the bot's
  model changed kept the old model for good. It now sends a model only when
  one is picked in the panel, as the Agent page does, and the server reads the
  bot's model at each turn.
- **A skill you switched off stays off under a near name.** A bot that deleted
  a skill you had switched off and made it again started it off only under the
  same name. A skill it makes under a near form of that name (trade-plans for
  trade-plan) or with the same description now starts off too.
- **Replacing an uploaded skill takes only its own pack.** An upload you named
  with the -uploaded ending, such as notes-uploaded, could be replaced by a pack
  named notes. Only an upload OpenAlgo renamed because its name ships with
  OpenAlgo takes a pack under the name it had.
- **The agent offers the closest thing when it cannot do what was asked.** Its
  rule against asking you to run a script read as a free choice between using
  a tool and saying what is missing; it now says what is missing only when no
  tool can do it. When a switch keeps a request off, it names the switch and
  its page and offers the closest thing it can do.

### Agent: see what the bot is doing, and when

- **A live line under the answer.** While a bot works, its mascot appears and
  turns into dots in its colour beside a phrase of what it is doing, in plain
  words: what it is thinking about, the sentence it just wrote, or what its
  step does ("Checking the NIFTY price"), never a tool's name. On API models,
  Claude Code and Codex, in the Agent chat and the /trading Assistant panel.
- **The sidebar shows it too.** A chat whose bot works shows the bot's dots and
  what kind of step it is on, such as "Searching the web".
- **Tool calls are hidden by default.** A chat shows the live line and then
  the answer. Approvals, questions, charts, errors and any order (a broker's
  rejection included), save, routine change, connector action or change to the
  bot's memory, skills or profile that failed still show; an approval you
  declined, or one that expired, shows only on its card. Agent settings,
  Behaviour, "Show tool calls" brings back every step and the reasoning, for
  looking into what a bot did.
- **What the bot says around a step stands apart.** The sentence a bot wrote
  before a step and its reply after it read as two messages, live and after a
  reload.
- **Times in the chat.** A line such as "Today 3:19 PM" shows above the first
  message, on a new day and after 15 quiet minutes, in IST. Hover over a
  message, or press and hold it on a phone, for its exact time to the second.
  In the /trading panel too.
- **Your messages in the bot's colour.** Your messages wear a shade of the
  colour of the bot you talk to, with text kept easy to read. Agent settings,
  Behaviour, "Your messages in the bot's colour" turns it off.

### Agent: the composer's context ring, Start fresh and dictation

- **A context ring in the composer.** Always beside Send, in the Agent chat
  and the /trading Assistant panel: it fills as the model's context fills, and
  its popover gives the share used and the tokens of the model's real window,
  on API models, Claude Code and Codex alike. Where a model's window is not
  known it gives the tokens and says so. After you pick another model it reads
  against that model's window. Compact context is there too, and `/context`
  opens it; when the chat cannot compact or start fresh, the ring opens and
  says why.
- **Start fresh.** Ctrl+Shift+K in the message box, or Start fresh in the ring,
  gives the chat new sessions under a "Fresh start" line: the bot no longer
  reads what is above it, routine reports included, even after you stop an
  answer or it fails, and nothing is deleted. Memory and learned skills
  stay. It waits while an order of the chat waits for your approval in the
  Inbox, and while a message is on its way into the chat from another tab, a
  chat app or a check-back, or while Claude Code or Codex compacts the chat; an
  approval answered later never brings the old session back. Undo on the line
  puts the chat back as it was, until you send the next message, and it too
  waits for a message on its way.
- **Dictation.** The microphone in the composer fills the box with what you
  say, in browsers that take dictation; it never sends on its own, and it works
  while the bot answers. Typing or sending stops it at once.

### WhatsApp: a logout by WhatsApp is announced on your other channels

- **Told unasked, once.** When WhatsApp logs out the linked device OpenAlgo
  sends from, the Agent's Inbox shows it and every other alert channel that is
  switched on gets one message (Telegram while its bot runs, Slack, Discord),
  with the link to `/whatsapp` where the device is paired again. Before, it
  reached only the server log, the `/whatsapp` page, the send API and Flow,
  so an unattended server stopped WhatsApp alerts without a word.
- **Not a group.** The message goes whatever event groups a channel has
  ticked on `/alerts`, since it says the alerts themselves stopped. A channel
  switched off stays silent, and WhatsApp is never asked to carry it.
- **Once per logout.** Pairing the device again, or unlinking it, closes the
  Inbox item; only a later logout is announced again, even when that closing
  could not be stored.
- **SIM rule.** The WhatsApp guide says what India's SIM binding rule means
  from 1 January 2027: the phone must hold the paired number's SIM, and a
  logged-out phone account drops OpenAlgo with it.

### Agent: the built-in bot is a bot like any other, and wears the green hexagon

- **Change the built-in bot like your own bots.** Its panel edits its name,
  job, look, instructions, model, reasoning, tools, connectors, skills, order
  and paper switches and Automations on, keeps every change in its History,
  and shows its journal and memory. Its sidebar menu has Edit profile too.
- **It is the green hexagon.** A new install, and an upgrade whose built-in
  bot has no look yet, draws it green with a hexagon body and its face cut out.
  Reset look in its panel brings that back; your own bots reset as before.
- **Its look is drawn everywhere.** The sidebar, the chat header and its
  turns, its panel, Automations and the Trading page's Assistant all draw it
  the way you set it.
- **The Trading page's Assistant shows it and opens it.** The header draws the
  built-in bot with its name and opens its panel over the column. Its tools,
  connectors, skills and switches limit the Assistant's turns, its job and
  instructions are given to it, and its own model, an engine included, is
  used there unless you pick another for that chat.
- **Its model follows the default until you set one.** The panel says
  "(default)" while it follows the model set in Agent settings, and "Use the
  default model" goes back to it.
- **It stays.** It cannot be archived or deleted, since every chat without a
  bot of its own, the Trading page and voice need it.
- **Upgrading keeps what you had.** `upgrade/migrate_agent_builtin_bot.py`
  (run by `migrate_all.py`) moves its name, skills and Automations on switch
  into its new row and changes nothing else. Run it with `--status` to see
  what it would do; running it again changes nothing.

### Agent: send messages while the bot works, on every model

- **Steer the running turn.** A message sent while the bot answers now goes
  into that answer by default and changes what it does next, on API models
  as well as Claude Code and Codex, in the Agent chat and the /trading
  Assistant panel. Several messages in a row are all taken in, in order. An
  API model takes a message in between steps, never in the middle of a batch
  of tool calls. A message the answer took in reads "sent mid-turn" under
  its text, then and after a reload, and Stop wears the working bot's colour.
- **Enter or Ctrl+Enter.** Enter steers and Ctrl or Cmd with Enter queues the
  message for after the answer. Agent settings, Behaviour, "Sending while a
  bot works" swaps them. The menu beside Send offers Steer now, Queue and
  Stop and send, which stops the answer and the work it started and sends
  the message instead.
- **The queue above the box.** Waiting messages can be steered in one at a
  time or all together, sent with Stop and send, edited or deleted. A message
  on its way in shows as Steering until the answer takes it in. The sidebar
  shows how many wait in each chat.
- **Nothing answers a card for you.** A message sent while the bot waits on
  your approval or on a question card waits until you have answered it.
- **Files wait for the next turn** unless the answer can take them: Claude
  Code takes pictures mid-answer, other models get them with the next turn.
- **Nothing is lost.** Waiting messages live on the server: they survive a
  page reload and an app restart, a message the answer never took in waits
  again in its place, and a second tab sending into a running chat steers or
  queues instead of starting a second answer.
- **Telegram and WhatsApp.** A message sent while that chat's turn runs waits
  and is answered in the app once the turn ends, instead of being refused. It
  runs as that app's turn, so orders stay off unless the pairing allows them.
  A reply to a report's question sent while that chat is busy is still turned
  away with "busy", and the question stays open for the next message.
- **Waiting messages keep their surface and their chart.** A message queued
  from the /trading panel runs on the chart surface when its turn comes, and
  one queued in the Agent chat on the chat surface. A panel message, queued
  or steered in, brings the chart it was sent beside, so after a symbol
  switch the bot reads the chart the message is about. Messages that waited
  beside different charts run one by one, each beside its own.
- **Only your own chat takes your words.** A message never joins a turn the
  server started, such as a routine's run or a check-back: it waits and runs
  as your own turn, with your approvals, so it can never ride a trading
  routine's own order allowance. While such a run answers, the box offers to
  send your message after it rather than to steer. A Telegram or WhatsApp message is never
  steered into the page's answer either: Send all now leaves it waiting, to
  be answered in its app. A spoken message sent while the chat answers is
  refused as before, so the voice trading switch still decides.
- **Approving an order asked for mid-answer works.** When an answer carried on
  with a message sent while it wrote, and the bot then asked to place an
  order, approving that card now places it. Stop also ends such an answer
  however early it is pressed. The approval keeps how the question was
  asked, whatever was steered in: a question asked in the Sandbox still
  places its order in the Sandbox after the bot is switched to Live, and web
  search stays off when the question had it off.

### A newer OpenAlgo release shows in the header and the chat apps

- **Header badge:** when GitHub has a newer OpenAlgo release, the dashboard
  header shows `v<version> available`. Its panel has the release name and
  date, the first few points of the notes, the steps to update this install
  (Docker, Termux, an Ubuntu server, a git checkout or a downloaded copy) and
  links to the release notes and the upgrade guide. **Not now** hides it until
  the next release.
- **Alerts:** a new **OpenAlgo updates** group on `/alerts` sends one message
  per release to Telegram and WhatsApp, also across restarts.
- **Log:** one line at start says whether the check is on, and one names a
  newer release when it is first seen.
- **How it checks:** at start and every 12 hours, one request to the GitHub
  releases API that sends nothing about the install. OpenAlgo never downloads
  or installs anything. `OPENALGO_UPDATE_CHECK = 'False'` in `.env` turns it
  off and no request is made; a `.env` without the line keeps it on.

#### Upgrade

- Run `cd upgrade && uv run migrate_all.py` (Docker does it on start). Its new
  `migrate_alert_openalgo_updates.py` ticks the OpenAlgo updates group once on
  every alert channel that is on and whose groups were saved before the group
  existed, so existing installs hear about releases too. A channel that is
  off, or saved since, is left alone, and a group you untick afterwards stays
  unticked: each channel offered the group is recorded in the new
  `alert_channel_offers` table.

### Agent: move your agent: export and import everything

- **One file holds your whole agent.** Agent settings has a new section, Move
  your agent. Export saves every bot, the built-in bot too, with its look,
  job, instructions and tools, its memory and archive, its learned skills with
  their history, its journal, routines and price watches, plus your uploaded
  skills, your custom connectors without their keys, and the agent settings
  that hold no secret. The section counts what the file will hold first.
  Chats stay out unless you tick them, and the tick shows how many there are
  and about how large they are.
- **Never in the file:** API keys, the vault, broker sessions, chat app
  pairings, passwords, webhook addresses, or anything that looks like a key.
  Every text is masked for secrets on the way out and again on the way in.
  That now covers JWTs, GitHub, AWS, Slack, Google and GitLab keys, a password
  in an address, a value named as a key, token, secret, TOTP or password, an
  Authorization or Cookie header, the brokers' session tokens (`susertoken`,
  `jKey`, `enctoken`, feed and access tokens) and long random-looking runs,
  wherever the agent hides secrets, while instrument tokens, symbols, ISINs,
  order ids and page tokens stay as they are, and ten times the text takes
  about ten times as long. A line
  break inside a file's line (such as U+2028) becomes a space, so a file's
  line never reads as a note of your bot's own. A connector's or
  watched page's address leaves as its scheme and host only, since anything
  after the host may be a token, and a part of the host that reads as a token
  (or a tunnel's made-up name) is hidden too; the import tells you which ones
  need their real address again before you test or turn them on.
- **You read what an import brings before anything is saved.** Choose a file
  and the review shows, for each bot, whether it becomes a new bot (always the
  default, whatever its name) or merges into one here (only if you choose it),
  how many facts, skills, routines, watches,
  journal entries and chats it adds and how many are already here, any skill
  renamed because its name is taken, the connectors to set up again and the
  settings it could apply. Then Import adds it all at once, or nothing.
- **Nothing imported acts on its own.** A new bot may not trade, skills arrive
  off, routines and watches arrive paused, connectors need their keys again,
  and the file's own switches are shown, never applied. Settings are applied
  only when you tick them, and only those that keep the agent as safe or
  safer. Import a file again and the review names the bots it went into last
  time; merge it there and only what is new is added.
- **Nothing in a file changes a bot you have unless you say so.** A bot that
  merges into one of yours keeps its own name, look, job, instructions, tools
  and switches; the file's job and instructions go into its memory archive.
  The review shows them word for word, and only if you tick them for that bot
  do they replace its own, as a change in its History you can take back. The
  file's memories go into its archive, each shown word for word with a tick
  box; only the ones you tick join the notes it reads in every chat. None of
  your connectors goes to a bot from a file unless you tick "Use your
  connector" for it. Memories from a file are marked as imported from it, and
  the bot reads them as data from that file, never as its own notes or as
  instructions.
- **The built-in bot moves like any bot.** Its name, job, instructions, look,
  tools and connectors go in the file. On import it becomes a new bot that may
  not trade, unless you choose to merge it into your built-in bot; a bot named
  like your built-in bot is never merged into it on its own either.
- **Bring your memory from another assistant.** Copy the prompt from the
  section into the assistant you are moving from, then paste its reply or
  upload it. The reply is cleaned up if the chat window mangled it, refused if
  it carries a key or password, and goes through the same review. A folder or
  zip of Agent Skills (SKILL.md) imports as uploaded skills.
- **A bot's own Export and Import use the same file.** Export in a bot's panel
  saves that one bot, with its memory and chats when ticked; bot files from
  earlier versions still import.

### Agent: skills, automations, alerts and chat links switch on and off per bot, and skills start off

- **Every skill starts off, for every bot.** A skill on adds its guidance to
  every message a bot gets, so none is on until you turn it on. Each bot, the
  built-in bot too, has a Skills page in its panel with one switch per skill,
  what the skill is for, and about how many tokens it adds a message. A bot
  with no skill on carries no skills guidance and no skill tools at all.
- **Asking for a skill that is off is not a dead end.** The bot says which
  skill is off for it and shows a card with a button to its Skills page; on
  Telegram or WhatsApp the card is one line with the page's link. It never
  turns a skill on itself.
- **Upgrading asks once.** An install that was in use gets one Inbox item:
  "Skills are now turned on per bot. Turn on OpenScript and Flow for a bot?",
  answered right there with a bot picker, Turn on or Not now. It never comes
  back. A new install is asked nothing.
- **Upload your own skills.** Upload a .zip of a skill folder or a single
  SKILL.md on the Skills page. A skill is text only (.md, .txt, .json,
  .oscript); a pack with a script or any other file is refused with the files
  named, and so is one over 1 MB, over 50 files, or with a file over 200 kB.
  An uploaded skill arrives off for every bot, and you can view its files,
  download, replace (each bot keeps its switch) or delete it. Keys and tokens
  in it are masked before it is kept, as in a skill a bot learns. Nothing a
  skill says can widen what a bot may do, and a routine that trades without
  asking never reads an uploaded skill. If a later OpenAlgo ships a skill
  under the name of one you uploaded, yours is renamed with "-uploaded" at
  the end, in its SKILL.md too, and each bot that had it on keeps it on.
  Replace on it takes the pack under either name and keeps the new one.
- **Skills a bot learned have switches too.** An off one is kept, and can be
  changed or deleted, but the bot does not read it. It stays off when the
  bot deletes it and writes it again, and the bot is told so; it stays off
  when you undo its delete. After you delete it yourself, the bot can write
  it again and it starts on.
- **The Trading page's assistant follows the built-in bot.** It offers a
  skill only when the built-in bot has it on.
- **Automations on, per bot, and Pause all.** A bot's Automations page has an
  Automations on switch, and All bots has Pause all. Either holds the bot's
  routines, check-backs and price watches, and keeps each one's own switch. A
  check-back that came due meanwhile starts once the switch is back on, and an
  order that ended meanwhile still brings the bot back then. A webhook to a
  paused routine gets a 409 with status "paused", so the sender can tell
  nothing ran.
- **Price watches and check-backs pause too.** They show on the Automations
  page with a switch each. A paused watch is not checked, and a check-back that
  falls due while paused waits until you resume it. Resuming an order watch
  looks the order up at once, so a fill while it was paused still brings the
  bot back.
- **Chat-app links switch off.** Each Telegram or WhatsApp link has an Answer
  switch. While it is off, a message there gets one short reply saying the bot
  is paused here, and nothing else runs. A message that was waiting for the
  bot's answer when you switched it off runs in OpenAlgo and is answered
  there, not in the app. A routine's report still goes there,
  but a question in it is not offered there and waits in the Inbox, and no
  reply there answers it. An Approve or Deny pressed there gets
  one line saying the app is off for that bot and the request waits in
  OpenAlgo, with a link to it.

### Agent: connectors built on the MCP Python SDK sign in

- **Drishti and other SDK servers sign in.** OpenAlgo registers to send its
  client secret in the form wherever the server offers that, and always puts
  its client id in the form, Basic included, as OAuth allows.
- **A failed sign-in names the step**: finding the sign-in details,
  registering, coming back from the service, the token exchange, checking the
  token or saving it, with the HTTP status and the OAuth error code, on the
  page and in the log. Tokens, secrets and codes are never logged.
- **Upgrade from 2.0.4.2.** Connectors already signed in keep their client
  and stay signed in. No migration (#2834).

### Agent: OpenCode keys, a model list that refreshes itself, typed models

- A key saved in OpenAlgo's vault on the OpenCode card, the model list read
  again every 3 hours, models typed by hand, and the macOS signature check on
  OpenAlgo's own copy of OpenCode (#2822).

### Agent: a connector's drawing in steps shows once

- A connector that draws in steps (Excalidraw carrying on from a checkpoint)
  shows one card, the final drawing, with the earlier steps on its "Used"
  line. While it draws, the chat shows "Drawing in Excalidraw, step 2".
- One connector call may send up to 200,000 characters (was 4,000), and a
  call past that is told its size and the limit.
- Prose that resumes after a tool call starts a new paragraph.
- **Upgrade from 2.0.4.2.** Saved chats that showed two or three cards for
  one drawing show one. No migration (#2835).

### Agent: a chat deleted mid-answer stays deleted

- A chat deleted while the bot was still answering keeps that answer out of
  every chat, and a new chat never reuses its id.
- **Upgrade from 2.0.4.2.** One table, `ag_conversation_id_floor`, is added
  at start and by `upgrade/migrate_agent.py`. No existing row changes (#2821).

### Agent: OpenCode turns never wait silently, and OpenCode 2.5.1 works

- An OpenCode turn says when a free limit or a busy provider stops it, and
  models are named and grouped by the sign-in they run on (#2803).
- Chats, the safety Test and Stop work on OpenCode 2.5.1, with OpenCode 1.x
  unchanged (#2812).

### Brokers: CoinDCX, crypto spot and perpetual futures

- CoinDCX is a new crypto broker on the CRYPTO exchange. It logs in with the
  API key and secret saved in Broker Configuration; there is no browser
  login or daily token.
- Spot and USDT margined perpetual futures orders: market and limit on spot,
  market, limit, stop limit and stop market on futures, with modify, cancel,
  cancel all, close all, smart orders and positions. Futures orders take the
  leverage you set.
- Quotes, depth, multiquotes, history and live streaming for spot, futures
  and options. Perpetuals are named `{base}USDFUT` (for example
  `BTCUSDFUT`), spot pairs keep CoinDCX's market name (`BTCINR`,
  `BTCUSDT`), and options use the Indian option format
  (`BTC17DEC2644250CE`), so the option chain, expiry and Greeks tools work
  on CoinDCX underlyings.
- Funds show in rupees: the INR and USDT wallets, spot and futures, added
  together with USDT valued at the live USDTINR rate.
- Option orders are refused, because CoinDCX has no API for them. Option
  candles are mark prices without volume. Spot history comes in 1 minute,
  15 minute, 1 hour and daily candles from CoinDCX; the other intraday
  intervals are built from those.
- **Upgrade from 2.0.4.2.** No migration. A new install lists `coindcx` in
  `VALID_BROKERS`; an existing `.env` keeps its own list, so add `coindcx`
  to it to log in to CoinDCX. Nothing changes for an install that does not
  (#2843).

### Agent: charts drawn exactly as OpenUI draws them

- **OpenUI's own chart.** A chart the assistant draws is OpenUI's own
  Chart: the thin donut band with its gaps, slices largest first beside a
  legend that hides a slice on click, the floating tooltip, the gliding
  crosshair, and value axes from 0 (#2825).
- **The dashboard library's Card, Stat and Table.** A data card is the
  library's Card with one title and a subtitle naming the view and its
  span; a headline is a Stat; side by side and the stored rows are a
  sortable Table that pages 10 rows at a time; up to eight series colours
  (#2827).
- **The library's own chooser rules.** Parts of a whole take up to 8 slices
  in the order given, the rest as a grey Other; volume is an area, counts per
  period are bars, prices and levels are lines; a period still running is
  dashed; more than 8 series split into small charts (#2828).
- **Indian numbers.** Money from a broker read carries the rupee sign with
  lakh and crore grouping, and every date reads in IST whatever the
  browser's time zone (#2825, #2828).
- **Company figures from the web, charted again.** "Shareholding of
  RELIANCE" or "compare the market cap of TCS, Infosys and Wipro" draws the
  chart with a Sources line naming the page. screener.in is read first, then
  BSE or NSE, the company's investor pages and the other aggregators; news,
  blogs, LinkedIn and Wikipedia are never the source of a figure. This holds
  on every model and in the /trading Assistant panel (#2826).
- **Upgrade from 2.0.4.2:** nothing stored changes; the frontend ships
  already built.

### Agent: fixes from testing

- **Account cards after an order.** Positions, holdings, funds, the order
  and trade books and a payoff on your open positions read the account
  again after any order, from the agent, the trading pages, the API or a
  broker fill, so a card asked for straight after an order shows it (#2845).
- **Approvals kept before they show.** An approval card reaches Telegram or
  WhatsApp only once it is saved and its Inbox item is open, so the first
  tap always finds it (#2846).
- **Telegram Stop.** Pressing Stop for the Telegram bot ends every send from
  the agent at once: a running answer, picture or approval card sends
  nothing more (#2848).
- **Engine keys.** A key saved or removed while a turn was reading the keys
  is no longer undone by that read (#2844).
- **Straddle PnL Simulator.** Simulate shows the chart again; it had failed
  since 2.0.4.2 with a TypeError once the history was fetched (#2852).
- **Upgrade from 2.0.4.2:** nothing stored changes and no migration is
  needed.

## [2.0.4.2] - 2026-12-13

### Agent Routines, Inbox and Live Views Release

78 commits since 2.0.4.1, excluding automated frontend build commits and
including this release. Full notes:
[version-2.0.4.2-released.md](releases/version-2.0.4.2-released.md).
Run `cd upgrade && uv run migrate_all.py`: it runs three new migrations, for
the Inbox and routine reports, the 15:45 F&O close and the trading panel's
chats. No Python dependency changed. Remote MCP servers, Fyers Prime accounts
and scripts that switch analyzer mode on a Semi-Auto account have something to
do (Action needed below).

### Highlights

- The Inbox holds only what needs you, and what a routine, a watch or a
  check-back found is reported into the bot's chat and to the chat apps you
  choose (#2748).
- Routines, check-backs and watches take turns in a bounded queue and never
  crowd out your chats (#2749).
- Cards the bot draws read OpenAlgo's own data, redraw from their pickers and
  tick live (#2746).
- No dead ends: engines load the F&O tools up front, a tool's first call is
  not a failure, and an ability that is off names the switch that turns it on
  (#2754).
- The agent panel on /trading runs the built-in bot on its default model,
  Claude Code and Codex included, with every agent feature (#2750).
- Claude Code and Codex draw charts, stream quotes, build cards, set up
  routines and save strategies; an engine can be the default model and is
  safety-tested again by itself after an update (#2743, #2737, #2738).
- Routines on a schedule to the minute, a webhook or an order event, as Code,
  AI, or Check then AI, on one Automations page; a scheduled routine can trade
  on its own once you allow it (#2671, #2681, #2692, #2726, #2732, #2736).
- Price and order watches and check-backs (#2670, #2674, #2675).
- Talk to your bots from Telegram and WhatsApp (#2678, #2680).
- Connector pages with a permission for each tool, OAuth and Auto-connect
  sign-in, and images and videos from connectors in the chat (#2691, #2698,
  #2709, #2718).
- Remote MCP asks you to approve new connectors and keeps order placement off
  until you turn it on (#2734).
- NFO and BFO close at 15:45, and an index contract at 15:30 on its expiry day
  (#2727).
- An order is never sent when the Semi-Auto mode cannot be read (#2702).
- Broker fixes for Fyers, Zerodha and Select Broker.
- Options analytics: GEX for NIFTY and SENSEX no longer reads 75 and 20
  times too large, MCX options use their own month's future and count open
  interest in lots, and the chain, smile, surface and IV chart price off a
  checked forward (#2765, #2766, #2767, #2768, #2769, #2770, #2772, #2773,
  #2774, #2775).
- Agent fixes: Claude Code's tool steps, the charts the bot draws, and
  report chats on Claude Code and Codex (#2762, #2763, #2764).

### Action needed

- **Remote MCP reachable from the internet:** a `.env` copied from an earlier
  `.sample.env` keeps approval of new connectors off and order placement on,
  and the startup log warns about both. Turn approval on under Admin > Remote
  MCP.
- **Remote MCP placing orders:** a `.env` without `MCP_OAUTH_REQUIRE_APPROVAL`
  and `MCP_OAUTH_WRITE_SCOPE_ENABLED` now gets approval on and order placement
  off. To let Claude or ChatGPT place orders, turn on **Allow order placement**
  under Admin > Remote MCP and restart OpenAlgo.
- **Fyers on Prime:** choose Prime under Broker Configuration. Until then
  OpenAlgo paces requests for the Standard plan and streams at most 100
  symbols.
- **Scripts on a Semi-Auto account:** switching analyzer mode through the API
  answers 403. Switch it from the top bar.
### Broker fixes

- Fyers: Broker Configuration offers the Standard or Prime API plan, saved
  without ending the session. Market data, transactions and account calls are
  each paced within the plan's per-second and per-minute limits, so a burst of
  quotes no longer queues an order behind it. Streaming is capped at the
  plan's symbols (100 on Standard, 5,000 on Prime), and symbols over the cap
  are refused with a message naming the plan, the total and the count in use.
  Large subscriptions go out in frames of at most 100 topics. A MARKET GTT leg
  is sent as a Market order on every exchange but BFO, and the GTT book
  reports each leg's price type (#2735).
- Zerodha: a modify to MARKET or SL-M sends market protection, so Kite no
  longer refuses it (#2664, #2706).
- Select Broker: a broker session that has ended offers Login again (#2564,
  #2682).

### Security

- Remote MCP: approval of new connectors is on and order placement is off by
  default (#2734); the 2FA code on the consent screen no longer sends Deny
  (#2712).
- Semi-Auto mode refuses an order whose mode cannot be read, and the API can
  no longer switch analyzer mode on a Semi-Auto account (#2520, #2702).
- The API Key page's Regenerate and order mode change only the signed-in
  account (#2699).
- Connectors never reach a cloud metadata address, and the chat shows only
  media a connector answered with, never a link the model wrote (#2698,
  #2709, #2733).
- A routine's webhook address stays out of the app's and nginx's logs (#2681).

### Development

- Math eval suites check every financial formula against an independent
  reference, `uv run python -m evals --area math` (#2719).
- A platform evals framework, `uv run python -m evals`, with areas,
  thresholds, baselines and a scorecard (#2696).
- `DESIGN.md`, the design standard, with `docs/design/current-design.md` and
  `docs/design/ui-audit.md` (#2697).
- The connector guide for MCP vendors matches the connector pages and per-tool
  permissions (#2716).
- CI: slow test jobs in parallel parts (#2739); Docker builds beside the
  tests, and a job GitHub found no runner for is run again (#2742); security
  scans weekly, with npm audit (#2745); 28 agent and alert test files that no
  job listed now run (#2665); gthread gate follow-ups (#2752); lint again
  before every push (#2661).

### Dependencies

- No Python dependency changed; the SDK pin stays at 2.4.1. Frontend:
  `@openuidev/react-lang` 0.2.15 to 1.3.0, new
  `@openuidev/intelligent-ui-library` 0.0.6 and `@openuidev/react-components`
  0.0.6, and `@openuidev/react-ui` and `@openuidev/react-headless` removed.
  OpenUI's install telemetry is off (`OPENUI_TELEMETRY_DISABLED=1`) in the
  Dockerfile and the update scripts.

### Contributors

- **@marketcalls**: the Inbox and routine reports, the background run queue,
  cards on real data, no dead ends, the /trading panel as the default agent,
  routines, automations, watches and check-backs, Telegram and WhatsApp, bots,
  connectors, Remote MCP's safe defaults, the 15:45 F&O close, the Semi-Auto
  and API Key fixes, the options analytics fixes, the evals framework and math
  evals, CI and the release.
- **@Kalaiviswa**: Fyers API plans and streaming caps (#2735), Zerodha market
  protection on a modify (#2664, #2706), and Login again for a broker session
  that has ended (#2564, #2682).

### Agent: a routine's report never locks a chat out of Claude Code or Codex

- **Reports are not turns.** A chat that holds only routine reports, such as
  a bot's own chat or a routine's results chat, takes any model, and so does a
  Code routine's run chat. With Claude Code or Codex and no default model, it
  answers on the model you picked last, and the model picker offers the
  engines there and names that model.
- **Every model reads the reports.** Claude Code and Codex read the newest
  reports in the chat as information from the run, as an API model does,
  including a report written after their last answer.
- **The refusal says why.** When a chat cannot take the model you picked, the
  message names what the chat runs on and offers a new chat, instead of saying
  that no model is picked.

### Option Greeks: an IV above 500 percent is solved, not stopped at 500

- **IV no longer stops at 500 percent.** The IV solver searched volatility
  only up to 500 percent, and for any price above what 500 percent gives it
  answered exactly 500 and priced every Greek there. A NIFTY 26400 call two
  days out, priced at 600 percent, read IV 500.00 and delta 0.4711 where the
  true delta is 0.5030. The option chain API and page, the Greeks API and the
  multi-leg route (and through them GEX, IV Smile and Vol Surface), the IV
  chart and Gamma Density all did this. Now the IV is solved however high it
  is, and the Greeks are priced at it.
- **With under a day to expiry, an IV above 500 percent is not reported.**
  It prices a move inside hours or seconds that no listed underlying is
  priced for, so the price behind it is a last trade from earlier. One second
  before the cut-off, a NIFTY 24000 call that last traded at 140 with the
  forward at 24100 would read 4,699 percent, delta 0.69 and theta -3.07
  million a day. The leg now shows no IV, and the Greeks of a leg worth its
  intrinsic value: delta 1 (call) or -1 (put) in the money and 0 out of it,
  gamma, theta, vega and rho 0. So a deep in-the-money leg keeps its full
  delta in a position: a 23000 call at 1002 with the forward at 24000, five
  minutes out, needs 618 percent and reads delta 1, and the Strategy
  Builder's position delta counts it. The Greeks API and the multi-leg route
  answer `implied_volatility` null with a `note` saying why; an option chain
  leg carries a `greeks_note` too, and the page shows a dash for the IV; the
  IV chart draws no IV for that candle; Gamma Density counts no gamma for
  that leg. With a day or more left the IV is reported however high it is.
- **A price no volatility can give has no IV.** A call priced at or above its
  forward, or a put at or above its strike, answered an HTTP 500 above the
  bound and an IV of thousands of percent exactly at it, while the option
  chain answered IV 0. Every path now answers it the same way: IV null, the
  Greeks of a leg worth its intrinsic value, and a note.
- **Known limits.** A stale price that needs a little under 500 percent still
  reads as real: a NIFTY ATM call 10 minutes out at a stale 200 reads 479
  percent and a theta of -14,400 a day. No IV line separates such a price
  from a real one; only the quote's age can. A rare real ATM IV above 500
  percent inside the last day, on a gap day in NATURALGAS for one, now reads
  no IV with its intrinsic Greeks. The option chain API and the Greeks API
  solve from the last traded price, not the mid.

### Option Greeks: an expired leg in a basket has no time value, and MCX legs read the calendar once

- **An expired leg no longer shows its last price as time value.** In the
  multi-leg route (`/api/v1/multioptiongreeks`), a leg whose expiry session
  had closed answered `implied_volatility` 0 and a `time_value` of its last
  price less its intrinsic value: a stale 12.50 on an out-of-the-money call
  read 12.50 of time value, where the same leg between the cut-off and the
  close read none. It now answers `time_value` 0 and `implied_volatility`
  null, as a settled leg does, and stays a success so the basket does not
  fail. Its Greeks stay 0: the option no longer exists.
- **MCX legs read the market calendar once per day, not once a leg.** The
  MCX and NCO expiry cut-off is the close of that day's session in the market
  calendar, read on every option symbol parsed: two or three database queries
  a leg, 81 for a 40-leg MCX chain. The session window is now cached per date
  and exchange for a minute, and an admin's edit of the market timings or
  holidays clears it at once. A failed read is not cached, including a failed
  read of a special session or of the timings: those readers answer "no
  special session" and the default hours to their other callers, which would
  have kept a Sunday Muhurat closed, or an edited MCX close at 23:55, for the
  minute.

### MCX: open interest is counted in lots, at each contract's own price units

- **What was wrong.** NSE and BSE publish option open interest in units and
  MCX publishes it in lots (the MCX bhavcopy column is "OI (Lots)"), and
  brokers pass the figure on as it comes. The options tools read every
  figure as units:
  - The OI charts and top strikes of the OI Tracker, OI Range and GEX
    Dashboard divided MCX open interest by the lot size, so 391 GOLDM lots,
    whose lot size is 100 (grams), read 4.
  - Strike Profile GEX and DEX, Gamma Density and the Max Pain totals valued
    each MCX lot as one unit of the price: CRUDEOIL figures read 100 times too
    small, GOLDM 10 times, GOLD 100 times and ZINC 5,000 times. This is why
    Strike Profile read a Net GEX of 0.0 Cr on CRUDEOIL, CRUDEOILM,
    NATGASMINI and NATURALGAS (#2561).
  - The GEX Dashboard multiplied MCX lots by the lot size. That is right where
    a contract is quoted in the unit it trades in (CRUDEOIL, SILVER,
    NATURALGAS) and wrong where it is not: GOLDM read 10 times too large, GOLD
    100 times and ZINC 1,000 times too small.
- **Now** an MCX lot counts the units its price is quoted in, from the
  exchange's contract specification: a GOLDM lot is 100 g quoted per 10 g, so
  10; GOLD is 1 kg per 10 g, 100; ZINC is 5 MT per kg, 5,000; CRUDEOIL is 100
  barrels per barrel, 100. Strike Profile, Gamma Density, Max Pain and GEX
  use it, and the OI charts show MCX open interest in the lots it is published
  in. NFO and BFO are unchanged.
- **CDS, BCD, NCDEX and CRYPTO are unchanged in every tool.** What their open
  interest counts has not been established, so each tool reads it as it did:
  the OI Tracker, OI Range and GEX Dashboard charts divide it by the lot size,
  Strike Profile, Gamma Density and the Max Pain totals use the figure as
  published, and GEX multiplies it by the lot size. Those readings disagree
  with one another, and stay as they are until the unit is known.
- **One table.** The specification is `utils/mcx_contracts.py`, an exchange
  fact rather than a broker one. The Zerodha and Rupeezy adapters, which each
  kept a copy for valuing trades, now read it. An MCX product missing from it
  is counted by its lot size, as the GEX Dashboard did, and the server log
  names the product. So is MCXBULLDEX, whose contract size changed in
  November 2026, in a chain that gives no expiry to say which size applies;
  the log says that.
- **API:** the OI Tracker and GEX replies carry `oi_unit`, what their open
  interest figures count: `units` on NFO and BFO, `lots` on MCX, and `null`
  on CDS, BCD, NCDEX and CRYPTO. The figures themselves are unchanged.
- **Not changed:** the open interest, PCR and max pain strike the pages show.
- **Not checked:** what CDS, BCD, NCDEX and CRYPTO open interest counts, and
  whether every broker passes MCX open interest in lots: none of the 39
  adapters converts it, and only Zerodha's figure has been seen.

### Option Greeks: the last hour before expiry, and what a leg is after its cut-off

- **IV and Greeks no longer read low near the cut-off.** On an expiry day the
  server never priced an option with less than 0.0001 years, which is 52.56
  minutes. Inside the last 52 minutes it kept using that figure, so a 15
  percent option ten minutes from the cut-off read 6.54, and the option chain
  page, which already used the real time, disagreed with it. The Greeks API,
  the Greeks in the option chain API, the IV chart, GEX, IV Smile, Vol
  Surface, Gamma Density and Strike Profile now use the time left. MCX, CDS
  and crypto options are priced the same way, each to its own cut-off.
- **After the cut-off a leg says what it has become.** From 15:30 on expiry
  day `/api/v1/optiongreeks` used to refuse with "Option has expired",
  `/api/v1/multioptiongreeks` returned an IV of 0 and every Greek 0, and the
  option chain sent no Greeks. From the cut-off to the close of that day's
  session all three now give one answer: `intrinsic_value`, `time_value` 0,
  `implied_volatility` null (no time value is left to solve it from), zero
  gamma, theta, vega and rho, and a delta that depends on how the contract is
  settled. A stock option on NFO or BFO is settled by delivery of the shares,
  so an in-the-money leg reads 1 (call) or -1 (put) and an out-of-the-money
  leg 0. That is the position a trader is deciding to close or take delivery
  of between 15:30 and 15:45, and it used to read 0. An index, currency or
  crypto option is a fixed amount of cash by then, so its delta is 0 whatever
  its moneyness. The option chain page and the Strategy Builder show the same
  numbers, because after the cut-off they show what the server sent.
- **Once that session has closed the contract has expired**, and the three
  routes answer as they did before: the single-leg route refuses with "Option
  has expired", the multi-leg route returns the leg with an IV of 0 and every
  Greek 0, and the option chain sends no Greeks.
- **Which price decides in or out of the money.** The server does not have the
  exchange's settlement price, so a leg is judged against the underlying price
  the answer used (`spot_price`, or `forward_price` in the option chain). A
  strike that lies between that price and the settlement price can land on the
  wrong side. The `note` in the response says so: for a strike close to
  `spot_price`, check the exchange's settlement price.
- **If your code reads these routes between the cut-off and the close of that
  day's session** (15:30 to 15:45 on NFO and BFO, 12:30 to 17:00 on CDS, 17:30
  to midnight on CRYPTO), the single-leg route now answers 200 where it
  answered 400, `implied_volatility` is null where the multi-leg route sent
  0, and option chain legs carry `delta`, `gamma`, `theta` and `vega` where
  they carried none.
- **The agent's Greeks view** now says that implied volatility can be missing
  after the cut-off, so a view the agent draws leaves that cell empty instead
  of being told to expect a number.
- **The cut-off stays 15:30 for NFO and BFO, index and stock.** From 7
  December 2026 a stock option trades to 15:45 on its expiry day, but SEBI
  circular HO/47/11/11(3)2025-MRD-POD2/I/23843/2026 (para 4.9.1) settles
  expiring stock and index contracts alike on the VWAP of the last 30 minutes
  of continuous cash trading, which ends at 15:30. After that the exercise is
  decided and the option has no time value. A 15:45 cut-off would read every
  stock IV low on expiry day, by 18 percent at 15:00 and 37 percent at 15:20.
  A test now holds the cut-off at 15:30 on the server and in the browser.
- **MCX options are priced to the close of their session, not to 23:30.** An
  MCX option is settled on the daily settlement price of its underlying
  future on the option's expiry day, and MCX trades to 23:55 while the US is
  on standard time. With a fixed 23:30 a contract was refused as expired with
  25 minutes of trading left, and its IV was wrong through the evening before
  that. The cut-off is now the close of that day's MCX session in the market
  calendar, and NCO options follow their own session the same way. The
  calendar holds one MCX close for the whole year, 23:55, while MCX closes at
  23:30 when the US is on daylight saving time: from mid March to early
  November set the MCX close to 23:30 under Admin, Market Timings. Left at
  23:55 in those months, implied volatility on expiry day reads low, by 1.4
  percent at 09:00, 11.5 percent at 22:00 and 47 percent at 23:20, and 23:30
  to 23:55 is priced as if the market were open.
- **Crypto options run to their own settlement time.** They were cut off at
  15:30 IST like an NSE contract, so for the last two hours of every expiry
  day a live BTC or ETH option was refused as expired. Delta Exchange India
  settles them at 17:30 IST, and XAUT options at 21:30 IST, and the Greeks
  API, the option chain and Gamma Density now use those times.

### Option chain, OI Tracker, OI Range, Max Pain and GEX Dashboard: no call open interest reads as a dash, not a PCR of 0

- **A put-call ratio of 0 was shown where there is no ratio.** PCR is put open
  interest over call open interest. With no call open interest the division
  has no answer, but the pages showed 0.00, which reads as a book of calls
  with not one put. The ratio is now `null` in the response and a dash on the
  page. The volume ratio does the same when there is no call volume. The
  option chain page's PCR card and OI Range, which work the ratio out in the
  browser, follow the same rule.
- **The /trading option chain panel** used its own ratio and showed a dash
  for any 0, so calls with no puts read the same as no call open interest. It
  now reads 0.00 for calls with no puts and a dash only with no call open
  interest.
- **Unchanged:** any expiry with call open interest reads as before, and calls
  with no puts still read 0.00, which is what that book is. The agent's gamma
  exposure chart already said "PCR unknown" for a missing ratio and now says
  it here too.

### Evals: every financial formula checked against an independent reference

A developer can now check OpenAlgo's numbers against references that do not
come from OpenAlgo's own code. It is for people working on OpenAlgo; nothing
changes in the app.

- **What is checked**: order prices (tick rounding, the protected market
  price) and whole lots in every split path, P&L on the same fills across the
  strategy book, the sandbox, the P&L tracker and the positions page, sandbox
  charges and margin, Greeks and IV on the server and in the browser, the
  option analytics, the Strategy Builder templates, indicators, portfolio and
  SIP figures, and Indian number formatting.
- **Order prices, lots and P&L are a hard gate.** A formula found wrong today
  is listed as a known failure with its file and line, to be fixed in its own
  change.
- **Run it** with `python -m evals --area math`. See the math section of
  `evals/evals.md`.

### Options: an MCX option is priced against the future of its own contract month

- **The right future for every expiry.** MCX lists no spot, so an option is
  priced against a future, and OpenAlgo always took the soonest one. An MCX
  option is written on the future of its own contract month: with the October
  CRUDEOIL future at 9522 and the November future at 9300, a 17NOV26 option
  chain showed Spot 9522 and ATM 9500 where its own future says 9300. The
  underlying is now the first future expiring on or after the option, which
  is the contract MCX settles it into (CRUDEOIL 17NOV26 on the 19 November
  future, GOLD 30JUN26 and 29JUL26 both on the 5 August future).
- **Everywhere an option is priced.** The option chain's Spot, ATM strike and
  ITM and OTM labels, the ATM and offset strikes of `optionsymbol`,
  `optionsorder` and `optionsmultiorder`, the synthetic future, the Scalping
  ladder and the strikes it preselects, the Straddle Chart, Custom Straddle,
  IV Chart and Vol Surface (each expiry of a surface against its own future),
  the Futures price on the OI Tracker and GEX pages, the candles of the OI
  Profile, the Strategy Builder charts, strategy module legs, flows and the
  agent's option tools all read the same contract.
- **A multi-leg order on two expiries** prices each leg against the future of
  its own expiry. A futures contract named in `underlying` is still the
  reference for every leg.
- **CDS, BCD, NCDEX and NCO** follow the same rule. NFO and BFO are priced
  against the index or the stock as before.
- **Not changed:** the nearest expiry reads the same future as before, and a
  futures contract named in `underlying` is still used as given.
- **When no listed future expires on or after the option,** the request is
  refused with a message naming the expiry, instead of pricing it against an
  earlier month.
- **A Vol Surface leaves out an expiry it cannot price** and says which and
  why: no future expires on or after it, or its future returned no price (a
  far month that has not traded yet). The other expiries are drawn. Before,
  one such expiry was dropped without a word or failed the whole surface.

### Agent: Claude Code calls OpenAlgo's tools by their full names

- **No red step for a tool name Claude Code does not have.** When Claude Code
  calls one of OpenAlgo's tools by its short name, such as `read_ui_guide`,
  it refuses the call and nothing runs. The chat now shows that as a grey
  "Looked up the tool's name" step, on /agent and in the /trading panel,
  instead of a red "Failed" step with Claude Code's raw error, and it stays
  grey after a reload. Any other answer to such a call still switches Claude
  Code off, as before.
- **Fewer of those calls.** Claude Code's prompt now names the guide tools
  and the skill tools it is told to call first by the full names in its tool
  list, and a long skill page names the call for its next page the same way.
- **A grey step stays grey after a reload.** A "Loaded the tool's details"
  step came back red when the chat was opened again; it now stays grey.

### Agent: the trading panel is the OpenAlgo bot, with Claude Code and Codex

- **One agent.** The agent panel beside the chart on /trading is now the
  built-in OpenAlgo bot: its name and face in the header, its default model,
  skills, memory, connectors and settings. The model picker is the Agent
  page's, and Claude Code and Codex answer there too.
- **Engines draw on the chart.** Claude Code and Codex read the chart you are
  looking at, analyse it, and draw levels, trend lines, zones and patterns on
  it, as an API model does. What you see on the chart reaches every model as
  data, never as an instruction.
- **Every feature beside the chart.** Cards on real data, live quotes and
  depth, payoff and straddle charts, web search with its sources, questions
  with answer buttons, skills, strategy, OpenScript and flow saves, routines,
  watches and check-backs all work in the panel. Cards and approval cards fit
  the narrow panel.
- **One history.** A chat started in the panel is one of the bot's chats. The
  Agent page lists it with a small Trading tag and continues it there, without
  the chart. The panel's Recent chats button reopens them.
- **Same safety.** Orders from any model wait for your approval in the panel,
  with the same card and checks as the Agent page, and only while trading is
  on. Every drawing command is checked on the server before it reaches the
  chart.
- **The Inbox knows the panel.** An Inbox item from a panel chat opens in the
  panel, and approving or answering it there carries on where the turn was
  asked. Routine reports never go into a panel chat.
- **Upgrade.** `upgrade/migrate_agent_trading_chats.py` (run by
  `migrate_all.py`) adds `ag_conversation.opened_on` and moves the panel's
  past chats to the bot. `--revert` moves them back.

### Agent: no dead ends

- **Options questions answer at once on Claude Code.** The option chain and
  Greeks, the payoff, straddle, price and open interest charts and the skill
  tools are now sent to the engine whole, with shorter descriptions, so an
  options question no longer starts with a failed call.
- **A tool's first call is not a failure.** When a model calls a tool before
  it has read the tool's details, the chat shows a grey step, "Loaded the
  tool's details", nothing runs, and the model calls it again straight away.
  A call that is still wrong after that shows red as before. A call with no
  arguments to a tool that would then change something or mean nothing, such
  as a price watch with no symbol, never runs.
- **A payoff of your open positions is asked for by name.** The payoff tool
  used to chart your open positions when it was called with no legs; it now
  does so only with `include_open_positions=true`, and a call with neither
  legs nor that flag is refused instead of guessing.
- **An ability that is off says which switch turns it on.** Asking to buy with
  orders off, or asking a bot that may not place orders, now names the switch
  and where it is, and shows a card with a button that opens that settings
  page, in the chat and in the /trading Assistant panel. Telegram and WhatsApp
  get the same as one line with the link. The agent never turns a switch on
  itself, and with orders on every order still asks you first.
- **A switch card opens the chat's own bot.** On a chat opened fresh, in a new
  tab or after a reload, the card's button now opens that chat's bot at the
  switch, not the built-in bot's settings.
- **The agent does the work.** It uses a live card for a live feed, a routine
  for a check every minute, a connector or a chart, and never asks you to run
  a script, open a terminal or install something to do what a tool does.
- **Claude Code is no longer switched off for a tool name it does not have.**
  When the model called an OpenAlgo tool by its short name, such as
  `read_ui_guide`, Claude Code answered that it has no such tool and ran
  nothing, yet OpenAlgo treated the call as Claude Code using one of its own
  tools and switched it off for chats until a passing Test. Such a call now
  shows as a failed step and the chat carries on. A call to one of Claude
  Code's own tools, such as Bash or Read, still switches it off, and the
  prompt now tells the model the full names to call. Anything that shows such
  a call ran (a progress line, or any answer other than Claude Code's own "no
  such tool") still switches it off too.
- **Routines and check-backs on an API model keep their limits.** A turn a
  routine or a check-back started on an API model could create or change
  routines, write skills, and set watches and check-backs, which only a turn
  you start yourself may do. It now refuses them, as Claude Code and Codex
  already did.
- **Approving in Telegram or WhatsApp keeps the app's switch named.** When a
  turn from a chat app with orders off paused for your approval, the turn
  that went on after you approved no longer forgot that the app's switch was
  what kept orders off.

### Agent: routines, check-backs and watches wait their turn, and never crowd out your chats

- **A few at a time.** Runs the agent starts on its own (routines, check-backs,
  fired watches, webhook and event runs, an engine's safety test after an
  update) now take turns: at most 2 AI runs at once, 1 per engine, and 2
  routines running their code. Twenty routines due at 09:20 start a few
  seconds apart as runs finish, earliest first, instead of all at once, so
  OpenAlgo never starts an unbounded number of threads or processes for them.
- **A check runs once.** A check routine that finds something while every AI
  slot is busy keeps what it found and wakes the bot with it when a slot
  frees, instead of running its check again on every tick.
- **Your chats come first.** A routine never takes the place of your own chat,
  on an API model or an engine: chats keep their own slots and never wait
  behind routines, and the safety test OpenAlgo runs after an engine updates
  never takes one of your engine slots.
- **You can see the wait.** A routine waiting for a slot shows "Waiting for a
  free slot (N ahead)" on its Automations card and in the list, All bots
  included, and the count goes down as runs ahead of it start. A run that
  waits 10 minutes, or until its routine's next time, is skipped with "it
  waited too long behind other runs" rather than run late on old prices. Run
  now starts at once when a slot is free and says so when none is.
- **A run waiting for your approval says so.** An engine run that asks you to
  approve an order keeps its place while it waits, up to the request's 5
  minutes, and its card says "Waiting for your approval in the Inbox".
  Routines on the same engine wait behind it.
- **Nothing is lost on a restart.** Waiting runs stay due in the database and
  each runs once after OpenAlgo starts again. The admin system report
  (`/admin/api/system`) counts the background runs running and waiting.

### Agent: the Inbox shows only what needs you, and routine results report into the bot's chat

- **The Inbox is what waits on you.** An order or a call to approve, a save or
  a routine's code to confirm, a connector action, a bot's question, a sign-in
  a run waits on, a routine that could not run, and an engine its safety test
  switched off. Nothing else lands there: what a routine, a watch or a
  check-back found goes to the bot's chat.
- **Answer it right there.** Approve or Reject with an optional note, pick an
  answer to a question or write your own, or dismiss a failure once fixed. The
  next item opens after each answer. The Inbox goes through the same checks as
  the chat, so it refuses exactly what the chat would refuse, and an item
  answered in the chat, on Telegram or WhatsApp, or settled by a routine
  disappears from the Inbox by itself.
- **One count that means "needs you now".** The Inbox count is what waits on
  you, browser notifications fire only for those items, and the phone alerts
  group "Bot reports" is now "Needs you". A routine that keeps failing tells
  you once per streak, saying what to fix.
- **After a restart.** An approval that was waiting when OpenAlgo stopped is
  closed with "It expired when OpenAlgo restarted, so nothing was done. Ask the
  bot again." rather than left looking answerable. Questions and failures stay.
- **Routine results in the bot's chat.** Each run reports its answer once, as
  a normal bot message with the routine's name, the time in IST and "See run"
  to open the run itself. A webhook or event routine, or one that runs more
  often than every 15 minutes, reports into its own "Results" chat. A report
  never interrupts a reply being written: it waits and is written right after,
  in order, and survives a restart.
- **Quiet runs stay quiet.** A run whose last line is NOTHING NEW posts
  nothing and notifies nobody; its card says "Checked, nothing new". A run
  whose last line is NEEDS INPUT asks you a question you can answer from the
  Inbox or the chat, and the bot reads your answer with the report.
- **Also send to.** Each routine chooses Telegram, WhatsApp, Slack or Discord
  for its results, among the channels you have set up. Routines get the
  channels the old Bot reports group reached. Keys and tokens are masked
  before anything leaves OpenAlgo, and a failed send shows on the routine's
  card with the reason without counting as a failed run. A stopped Telegram or
  WhatsApp bot sends nothing and the run says so, one slow channel never
  delays another, and a report that asks you something can be answered from
  Telegram or WhatsApp with your next message there, in a chat with that
  routine's bot. If the app that was to carry the question is stopped, your
  other apps are pinged instead.
- **Price alerts reach your phone.** A watch also sends its answer to the
  chat apps you talk to its bot from, and a check-back or watch set from
  Telegram or WhatsApp answers there too. Change where one goes from the menu
  on its line above the chat box, or ask the bot.
- **A run that asks you waits for you.** A routine run that asks a question
  or waits for an approval reports once, after your answer, and an order the
  bot sends in the same message as a question waits for your answer instead of
  being placed. A routine that trades on its own stops approving its orders
  the moment you delete it, pause it or turn its switch off, even mid-run, and
  an answer from the Inbox trades only when the turn that asked did.
- **Run history on the routine card.** Each run shows whether it reported,
  found nothing new or could not be sent, with See run.
- **Every bot's automations in one place.** Automations in the sidebar opens
  All bots, each bot's automations under its name. Pick one bot from the list
  to see only its own, and a bot with none says which bots have some. Each row
  has a menu to run it now, pause or resume it, edit it, or delete it after
  you confirm.
- **Any bot can tidy your routines.** Ask any bot in a chat to list your
  routines: it shows every bot's, saying whose each is, and it can pause or
  resume any of them. A delete, from any bot, waits for you to approve a card
  showing the routine and its bot, since it cannot be undone. Only a
  routine's own bot can make or change it, and a routine that trades on its
  own is resumed only on the Automations page or in a chat with its own bot.
- **The Trading page's panel too.** Orders, confirmations and questions from
  the assistant beside the chart wait in the same Inbox. Open one there to go
  straight to that conversation in the panel; an answer in either place clears
  it in the other, and the reply goes on even with the panel closed. Routine
  results never go to the panel. The panel's Inbox button shows how many items
  wait on you and opens the Inbox.
- **An Inbox that is hard to misclick.** A double-click answers once, even
  the one that opens an item from the list, focus moves to the next item after
  an answer, and an order, a routine's code or a connector call reads exactly
  as it does in the chat. A routine that could not run opens its own card. Try
  again appears only under the bot's reply to your last message, and a retry
  never removes a report, even one that arrived after the page loaded.
- **Engines ask too.** Claude Code and Codex can ask you questions with the
  same card as an API model. The engine ends its turn on the question, nothing
  else it tries in that turn runs, and your answer arrives as your next message
  in the same session. An engine's request answered the instant it appears in
  the Inbox no longer leaves its turn hanging.

### Development: gthread problems are caught before CI

- **The gthread gates run on what you change.** The check-then-act and sleep
  gates ran only in CI, and every finding failed two jobs. They now run on the
  changed Python files in about a second through `scripts/lint_changed.py`, a
  pre-commit hook and `scripts/gthread_gates.py`, and a failure says why, how
  to fix it, and the line to add if the site is safe as written. A reviewed
  entry that no longer matches any code fails too; two such entries are
  removed. In CI a finding fails `gthread-gates` and, in a changed file,
  `backend-lint-changed`; no test job depends on the reviewed lists any more.
- **The platform tests can be run locally as CI runs them.**
  `scripts/gthread_portable.py` runs the `gthread-platforms` jobs' own test list
  and options, whole or one part, on Windows, macOS or Linux.
- **Flaky platform tests wait on conditions.** Tests that failed on slow
  macOS and Windows runners now assert how a wait ended instead of how long it
  took, take version answers instead of racing a timeout, wait for their own
  threads before the next test starts, and keep a sign-in clear of the daily
  rollover. Agno telemetry is off for the test session.
- **A `gthread` skill for server code.** `.claude/skills/gthread/` holds the
  rules, which shared helper fits which shape, each gate shape with real
  findings, how to write tests that pass on every runner, and every past
  gthread CI failure grouped by cause.

### Agent: interactive views on real data and live ticks

- **Cards read real data.** A card the bot draws in the chat now reads its
  figures from OpenAlgo itself: quotes, candles, option chains and Greeks,
  combined premium, OI by strike, positions, holdings, the order and trade
  books, funds, and a connector's read-only tools set to Allow. The bot lays
  the card out; it no longer types the numbers.
- **Pickers that redraw.** A card can carry a timeframe or candle size picker.
  Picking a value reads again and redraws the card, with no new answer from
  the bot, and the value you picked is still there after a reload.
- **Live figures.** A card can show LTP, quote fields and depth that tick off
  the market data feed every second, and stops listening when it leaves the
  chat.
- **Market cards inside a card.** Candles, a payoff (of legs or of your open
  positions), live quotes, depth, a live table and a live combined premium
  take symbols, never prices.
- **Where the numbers came from.** Every card ends with a Sources line. A card
  whose numbers the bot typed says "Numbers typed by the assistant". A read
  that failed says so on the card (refused, switched off for this bot, no
  data, rate limited, or stale) instead of showing a blank or a guessed
  number.
- **Cards from a web search.** When the bot searched the web or read a page
  this turn, it can draw what it found as a card: news, results, or a table or
  chart of figures from a page. The card lists the pages under "From the web"
  by site, title and full address, and labels the figures "From the web
  (site)". A card never loads a page or its icon; a page opens in a new tab
  only when you click it. The bot can cite only pages it opened this turn, at
  the address it opened, on every model, so to refresh, ask again.
- **Green up days, red down days.** A price chart drawn as a line or an area
  is green when the price is at or above the previous close and red below it,
  with a matching fade under the area; a baseline chart splits green and red
  at the previous close. Daily and longer charts are measured from their first
  close, and the chart says which one it used; candles stay coloured bar by
  bar. The chart on an instrument card changes colour the moment the live
  price crosses the line. Trend lines in a card's table and on a
  live straddle follow the same rule, in light, dark and Analyzer mode.
- **Numbers the Indian way.** Figures in a card are grouped in lakhs and
  crores (12,34,567.80), in rupees, and compact amounts read 12.3L and 1.2Cr.
  A column of prices keeps one number of decimals, at least two (3,071.20
  beside 2,921.75), percentages two, and quantities none.
- **Data tools draw their own card.** Ask for a quote, several quotes, the
  depth, your funds, positions, holdings or orders, and the answer shows a
  card of them: a quote card, a watchlist with day range bars and trend lines,
  a depth ladder, or the book. A price history is drawn as a chart. Each card
  shows once per answer, the bot no longer retypes its numbers as a table, and
  the quote, watchlist and depth cards have a Go live button. Works on MCX
  contracts such as CRUDEOIL, GOLDM, SILVERM and NATURALGAS too.
- **"Quote of CRUDEOIL" reads the near month.** A bare underlying on MCX,
  NFO, BFO or CDS is read as its nearest unexpired future, and the card and
  the answer say so ("CRUDEOIL, near month: CRUDEOIL19DEC26FUT"), so it is
  never taken for a spot price. The instrument card and the indicator tools
  read it the same way. On its expiry day the contract says "expires today"
  until that exchange's close, and the next contract is read once the close
  has passed (a market calendar that cannot be read keeps the expiring
  contract); the day is India's, whatever the computer's time zone. When the instruments
  are not downloaded yet, the answer says so and how to load them, instead
  of calling the name unknown.
- **At most four charts an answer.** A scan that reads many symbols draws
  four price charts, live as after a reload, and says the rest are left out,
  on Claude Code and Codex as on the API models.
- **Tables that read like cards.** A table in an answer right-aligns its
  figures, colours a change column green and red by sign (a stop loss or a
  maximum loss is a level, not a move, and stays uncoloured), lists the pages
  the answer linked as its sources, and has Copy and CSV buttons. A cell that
  a spreadsheet would run as a formula, even behind leading spaces, is
  exported as text. On a phone its
  rows stack into labelled blocks instead of scrolling sideways.
- **Chart prices grouped.** A price chart's axis, last-price tag and footer
  read 24,191.00 and 24,020.50, and the first date on the time axis is no
  longer cut at the edge. A price under one keeps its figures: 0.1475 on a
  currency option, 0.00001234 on a coin. A chart reads the instrument's own
  tick, and a coin with none keeps the decimals it trades at (XRPUSD 2.1234,
  not 2.12).
- **Several cards in one answer**, each kept in the order it was drawn.
- **OpenUI's own design.** Cards are drawn with OpenUI's Intelligent UI
  library: its tables, inputs, drawings and animations as OpenUI ships them,
  and its charts in its colours. The market cards inside take the same
  colours.
- **Charts that read right.** A card's chart names times on the Indian clock
  (10:15 within a day, 15 Sep across days, and with the year once the dates
  cross into a new one) instead of raw numbers, and shows only the date
  labels that fit whole. A column of numbers is read as time only when its
  name says so, so market caps stay rupees. Line and area charts fit their
  data instead of starting at 0, while bars keep their zero line. Axes read
  80,000, 40L and 1.5Cr, never 80K, and small prices keep the decimals that
  tell their ticks apart; the hover shows a value as precisely as it is
  written. Donut and pie slices are filled with their colour, and past six
  slices the smallest fold into Other. The legend names each series in
  words, or as the card names it, and a chart of one series has none. While
  a picker reads again, its chart stays in place, dimmed, until the new
  figures arrive.
- **Readable in dark mode.** Cards follow OpenAlgo's light or dark theme,
  switch the moment you toggle it, and are dark in the analyzer. Text,
  figures, labels and chart axes now use the dark theme's light text instead
  of dark grey on a dark card.
- **Buttons only fill your box.** A card's button can put a question in the
  box you type in, with the values of the small form it sits in, or fill an
  order request there in the words the instrument card's Buy and Sell use.
  Nothing is sent or placed until you send it, and every order still waits
  for your approval. A card shows no image and opens no link except a cited
  web page you click.
- **The bot's switches apply.** A bot with its account tools off shows no
  positions in its cards, and connector tools set to Ask first or Blocked are
  never read by a card.
- **Smaller requests.** The guide to drawing cards left every prompt; the bot
  reads it only when it draws one, on every model (API models, Claude Code
  and Codex). A chat request is about 8,500 characters smaller.
- **On WhatsApp and Telegram** the reply says in one line that the answer
  has a chart or card, which shows in OpenAlgo's chat.
- OpenUI is upgraded to react-lang 1.3 and the Intelligent UI library 0.0.6,
  with its install telemetry turned off; react-ui and react-headless are
  removed.

### Agent: Claude Code and Codex draw payoffs, stream live quotes, build cards, set up routines and save strategies

- **Option charts on an engine.** On a chat answered by Claude Code or Codex,
  asking for a strategy's payoff or a straddle's combined premium now draws
  the chart in the chat, as it does on an API model, instead of the engine
  saying it has no such tool.
- **Live cards.** "Stream NIFTY", "show me the depth of SBIN" or "keep an eye
  on this straddle" opens a live card that keeps updating while you watch.
- **Cards in the chat.** A request for a summary card, a table, a small chart
  or a list with sections you can open is drawn as a card in the chat.
- **Watches, check-backs and routines.** Ask the engine to tell you when a
  price crosses a level or an order fills, to come back to the chat later, or
  to make, pause or change a routine. A check-back it set can be cancelled
  from the chat too. Changing the task, schedule or daily limit on AI runs of
  a routine that trades on its own turns that off, on any model, until you
  turn it back on.
- **A routine's code waits for you, shown whole.** When the engine writes the
  code of a routine, or resumes one, a card in the chat shows exactly what an
  API model's approval card shows: the whole code, its kind, its schedule and
  whether it places orders once saved (the code a routine runs now keeps
  Places orders on; other code turns it off). A resume also shows how many AI
  runs a day the routine may start. Approve saves exactly that. If the routine
  changed while the card waited, nothing is saved and the engine is told to
  ask again. Reject, or no answer within five minutes, saves nothing.
- **Code is approved on the page only.** On WhatsApp or Telegram you are told
  to approve a routine's code, or a saved strategy, study or flow, on the
  page, and you can still reject it there. Resuming a routine can be approved
  from the app when its whole description fits there; it now names an AI
  routine's task too.
- **A save shows all of what it writes.** On every model the card for saving
  a Python strategy, an OpenScript study or a flow holds the whole source or
  workflow exactly as it will be written, nothing cut or masked, folded
  behind "Show all N lines" when it is long. Anything that cannot be shown
  faithfully is named on the card and Approve stays off. A save refuses an
  invisible character that changes how text reads, and a flow that writes
  out a password, key or token: the bot leaves a placeholder you fill in on
  the Flow page.
- **Approving a routine runs what you saw, on every model.** On an API model
  too, if the routine changed while its card waited, nothing is changed and
  the bot is told to ask again.
- **Skills stay yours.** A routine run, a watch or a check-back can read the
  bot's skills but never writes one, and a routine that trades on its own
  does not read them at all.
- **Skills and saves on an engine.** The engine reads the skills, and saving a
  Python strategy, an OpenScript study or a flow shows the same approval card
  as on an API model; nothing is saved until you approve, and a strategy is
  never started.
- **Cards read in Analyze Mode.** Analyze Mode's page is dark, but approval
  cards drew on a cream background with grey labels, and cards the bot draws
  used dark text on the dark page. Everything that has dark colours now uses
  them in Analyze Mode too.
- **Not changed:** every order still waits for your approval. Asking you a
  question with answer buttons, and the chart panel's own tools, still need an
  API model.

### Agent: replies on WhatsApp and Telegram read well on a phone

- **Tables no longer arrive as rows of pipes.** On WhatsApp, a table narrow
  enough for one line of a phone (32 characters) comes as an aligned table in
  a monospace block, with numbers lined up on the right. A wider table, such
  as quotes for several symbols or your positions, comes as one block per row:
  the symbol in bold, then one `Header: value` line each. A two-column table
  such as your funds becomes `Label: value` lines, its header kept above them
  when it says something, such as the currency. No value is ever cut short,
  and a long reply is split between rows, never inside one.
- **Markdown shows as WhatsApp formatting.** Bold, headings, italics, strike
  and code use WhatsApp's own marks instead of showing `**` and `#`; a link
  shows as its text and its address.
- **Telegram replies stay plain text,** now without markdown marks, and with
  every table laid out as lines, since Telegram's font does not line columns
  up.
- **Bot reports** on your alert channels show a bot's answer the same way, as
  plain lines, instead of a table squeezed onto one line. A long answer stops
  between rows and says the rest is in the chat.
- **Not changed:** a call waiting on your approval is still sent exactly as
  written, so you approve what you read. The Agent page's inbox still shows
  each answer on one line.

### Agent: Claude Code or Codex can be the default model

- **An engine model can now be the default.** With Claude Code or Codex as
  your only models, every Default button under Models in Agent settings was
  greyed out, so no model could be the default. Choose Default on an engine
  row once its Test has passed: a new chat, a WhatsApp or Telegram message, a
  routine, a check-back and a watch that name no model of their own then run
  on it, exactly as a chat you start on that engine does, with its safety
  rules and approvals.
- **It has to pass for the program installed now.** Making an engine the
  default checks it again. If Claude Code or Codex updated itself since its
  safety test, is switched off or is signed out, its row says why and
  nothing changes.
- **A failed check later keeps it the default.** Its messages are refused with
  the reason (run Test again, sign in, turn it on) until the check passes, and
  then it answers again. Your chats, chat apps and routines are never moved to
  another model without you. Testing an API model never takes the default
  from an engine; only choosing Default does.
- **Voice still needs an API model.** "Notice lasting facts in chats" skips
  while an engine is the default, as it does with no API model as the
  default. A chat on an API model still answers on it, and approving an order
  it is waiting on still works. Agent settings says so under the models.
- **The model you last picked** in the Agent chat now decides only while no
  model, API or engine, is the default.

### Remote MCP: new connectors wait for your approval, and order placement stays off until you turn it on

- **Approval of new connectors is on by default.** A connector added in
  Claude or ChatGPT waits under Admin > Remote MCP until you approve it.
  Without approval, anyone could register a connector under any name, such as
  "Claude", that sends the sign-in to their own site, then send you a link:
  one click on Approve gave them a token for your account. Reconnecting a
  connector you approved, with the same name and sign-in address, needs no
  second approval, so Claude registering afresh on every connection does not
  make you approve it again.
- **The admin page shows where each connector sends the sign-in.** A pending
  connector whose address is not Claude, ChatGPT, OpenAI or your own computer
  carries a warning above Approve: "Approve only if you added this connector
  yourself in the last few minutes."
- **A sign-in link for a connector that is waiting** opens a page that says
  so: approve it under Admin > Remote MCP if you added it yourself, otherwise
  ignore the link. The page has no approve button.
- **Order placement through Remote MCP is off by default.** Connected AI
  clients can read quotes, holdings, positions and funds. While it is off,
  order tools are refused on every call with a plain reason and leave the
  tool list, even for a connector that was allowed to trade before; its
  sign-in keeps refreshing for reading. Turn it back on and that connector
  can place orders again within 15 minutes, without reconnecting.
- **The installers ask before allowing orders.** When `install.sh`,
  `install-multi.sh` or `install-docker.sh` enables Remote MCP, it asks
  "Allow AI clients connected through Remote MCP to place, modify and cancel
  live orders? (y/N)". Only a yes turns order placement on.
- **Upgrade:** nothing rewrites your `.env`. A `.env` that sets
  `MCP_OAUTH_REQUIRE_APPROVAL` and `MCP_OAUTH_WRITE_SCOPE_ENABLED` to `True`
  or `False` keeps those settings; one copied from an earlier `.sample.env`
  holds approval off and order placement on, and the startup log warns about
  both. Turn approval on under Admin > Remote MCP if your server is reachable
  from the internet. A `.env` without the keys, or with any other value, now
  gets approval on and order placement off; connectors you already approved
  stay approved. To let AI clients place orders, turn on **Allow order
  placement** under Admin > Remote MCP and restart OpenAlgo.

### Market timings: F&O closes at 15:45, an index contract at 15:30 on its expiry day

- **NFO and BFO close at 15:45.** From 7 December 2026 (SEBI circular
  HO/47/11/11(3)2025-MRD-POD2/I/23843/2026, NSE circular NSE/FAOP/77356, BSE
  notice 20261125-25) index and stock futures and options trade to 15:45,
  stock derivatives on their expiry day included. A new install seeds 15:45.
  An existing install moves an NFO or BFO close still at 15:40, or at the
  15:30 OpenAlgo seeded before August 2026, to 15:45 at startup and through
  `upgrade/migrate_all.py` (`upgrade/migrate_fo_close_dec_2026.py`, which also
  takes `--status`). A close an admin set under Admin, Market Timings stays as
  it is.
- **An index future or option stops at 15:30 on its own expiry day.** The
  same index's later expiries trade to 15:45 that day. One helper,
  `services/contract_session.py`, answers when a contract's session ends on a
  day, from the market calendar and the symbol master's underlying,
  instrument type and expiry. The sandbox settles an expiring index contract
  at 15:30 and a stock contract at 15:45 when it settles on the expiry day,
  and cancels open orders on the contract at the same time. The OpenScript
  instrument record states the 15:30 window, marked special, for an index
  contract on its expiry day.
- **Checks that know only the exchange keep the exchange close.** Strategy
  and flow schedules and the market status ask about NFO or BFO, not a
  contract, so on an index expiry day they still run to 15:45.
- **The cash closing auction runs from 15:30 to 15:45** for stocks with
  derivatives, with the post-close session from 15:50 to 16:00. The NSE and
  BSE close stays 15:30. The Admin, Market Timings page and the code comments
  that described the old auction now give these times.
- **Not changed:** the MIS square-off times, the option greeks expiry time of
  15:30 (the end of the 15:00 to 15:30 VWAP that settles an expiring
  contract), the unused session tables in the Zerodha and Paytm data modules,
  and the 2026 Muhurat session.

### Agent automations: Code, AI, or Check then AI

- **Choose what an automation runs.** A new automation asks first: Code, AI,
  or Check then AI. AI is what automations did until now, a turn of the bot
  each run with web search and fetch as its engine allows. The kind is set
  when it is made.
- **Code runs your Python with no AI at all.** Write it in the strategy pages'
  editor. It runs on its schedule, its webhook or its event, and what it
  prints is sent to you the way a routine's answer is: a chat, the inbox, and
  your bot's Telegram or WhatsApp. Printing nothing sends nothing, and quiet
  runs share one line in the run history. Code costs no AI run.
  `openalgo_routine.client()` is the openalgo package's client with a key made
  for the run, which stops working when it ends, so the script never sees
  your API key. A webhook's or an event's details are in
  `openalgo_routine.call`. The script gets no environment variables of
  OpenAlgo's and runs in a temporary folder of its own. It reaches OpenAlgo
  where the MCP server does (`MCP_LOOPBACK_URL`, then `HOST_SERVER`), so it
  works on a native install, whose gunicorn listens on a Unix socket only.
  What it printed is shown as the routine's output, never as the bot's own
  words. Code holding an invisible character that reorders how text reads
  (Trojan Source) is refused, with its line.
- **Each run has limits.** It stops after 60 seconds unless you set 5 to 900,
  and whenever it ends, everything it started stops with it. Output past 1 MB
  stops it as soon as it passes, and so does memory past
  `STRATEGY_MEMORY_LIMIT_MB` (1,024 MB unless set). A run still going makes
  the next time skip. Saving code with a syntax error is
  refused with its line number. After three failed runs in a row you get one
  inbox line saying so, with the last reason.
- **Code may place orders, only if you let it.** Turn on Places orders for a
  scheduled code automation and the page shows you its code to read and
  confirm first. Its orders then go through the same checks as every order
  the bot places in a chat: agent trading must be on and the bot allowed to
  place orders (a paper bot's code places none), and the agent's kill switch,
  analyzer-only rule, allowed symbols, exchanges and products, quantity,
  value and price limits, funds check, duplicate window and bulk-close switch
  all apply, read again for every order. Then the usual API checks hold:
  Semi-Auto holds each order in the Action Center for your approval, and the
  Analyzer keeps them in the Sandbox. At most 10 order calls a run, each leg
  of a basket counted as one, each tagged `OpenAlgo Routine <number>`, and
  the run's result lists every one with what became of it, even when the run
  then fails. Smart, split, options and new GTT orders are refused, because
  the agent's limits cannot check them, and so is an order whose quote, or a
  new order that buys when the funds, cannot be read; a sell is never held
  back by an unread balance. The funds are read once a run. Without Places
  orders, an order
  call is refused and the run says why; turning it off stops a running run's
  next order. Run now, webhook and event runs never place orders, and
  neither does a run that starts more than 5 minutes after its time. Changing
  the code turns Places orders off until you confirm the new code. A bot can
  write code for you in a chat: its approval card shows the whole code, its
  long lines wrapped, and only the page can approve it, never Telegram or
  WhatsApp. New code for an automation is shown with its schedule, task and
  time limit as saved. Only you can turn on Places orders, on this page, and a
  bot cannot resume a paused automation that places orders on its own without
  asking you first. This code runs on this computer with
  OpenAlgo's access, so approve only code you have read.
- **Check then AI wakes the bot only when there is something to see.** A
  cheap check runs on each scheduled time for free, and the bot wakes, with
  what the check found, only when it says so. Only woken runs count toward
  the daily AI-run limit. A woken bot never trades on its own: its orders
  wait for your approval. Its last printed line decides: `{"wake": true,
  "context": "..."}` wakes the bot with the context and `{"wake": false}` does
  not; without such a line, printing nothing wakes nobody and printing
  anything wakes the bot with it.
- **Watch a page.** A ready-made check reads a public web page on schedule and
  wakes the bot only when its words change, with the lines that changed. The
  first read is kept quietly. Addresses on your own network are refused, and
  from a chat the bot can watch only an address you typed.
- **The card shows the kind**, the code or the check, the last output with its
  orders, and a Places orders badge.
- **An AI routine that trades on its own asks when it starts late.** A run
  that starts more than 5 minutes after its time, after a restart or a busy
  moment, waits for your approval for each order, and its first message says
  why.
- **A card shows only your own automation.** A bot's card to replace an
  automation's code or resume it shows one of yours made by that chat's bot;
  any other says "No routine #N of yours" and cannot be approved. On Telegram
  and WhatsApp a resume also names the automation's kind and schedule as
  saved. A code run that cannot be started frees its slot at once, and a
  desktop install that changed `FLASK_PORT` but kept `HOST_SERVER` at
  `127.0.0.1:5000` sends its code runs to the right port.
- **Upgrade:** run `cd upgrade && uv run migrate_all.py` as usual (Docker runs
  it at start). `migrate_agent.py` adds `code`, `check_spec`, `check_state`,
  `time_limit` and `approved_code` to `ag_routine`, and `ai`, `output`,
  `errors`, `duration_ms` and `orders` to `ag_routine_run`. Existing routines
  stay AI routines and their runs keep counting as AI runs.

### Agent engines: safety-tested again by themselves after an update

- **An engine that updated itself is tested again without you.** An engine
  answers no chat once its program changes, until it passes the safety test
  again, so a Claude Code that updated itself overnight used to wait for you
  to press Test in the morning. OpenAlgo now notices the update within about
  15 seconds, or at once when a chat is refused for it, and runs the same
  test the Test button runs, on the engine's own sign-in. It runs only for an
  engine that is on for chats, passed its test before and is signed in, one
  engine at a time, never beside a chat on that engine, and at most once for
  each new version.
- **What you see.** While it runs, the engine's card reads "Testing after an
  update", and a chat on it says "Claude Code was updated and is being
  safety-tested again. Try again in a minute." A pass puts one quiet line on
  the card and the engine answers again. A fail switches the engine off for
  chats, as a failed Test does. A test that could not finish keeps chats
  refused. Either leaves one Inbox line saying what to do, with a link to
  the engine settings, and Telegram or WhatsApp show it as from the engine
  safety test. A test cut short by OpenAlgo restarting leaves nothing and
  runs again after the restart.
- **Nothing is relaxed.** An engine still answers only once the program it
  runs now has passed the test, the test has the same tools and limits as
  the Test button's, and a program that changes while it is tested is not
  saved as passed.
- **The setting** "Re-test engines automatically after they update", under
  Engines in Agent settings, is on by default. Off, an updated engine waits
  for your Test, as before.
- **Each safety test is counted in the month's usage**, the Test button's
  too, as an engine safety test.

### Agent automations: one page for a bot's schedules, webhooks and events

- **Routines move to an Automations page.** Open it from Automations in the
  chat sidebar or from the Automations row in a bot's details. It shows one
  bot at a time, with a picker to switch, and lists every schedule, webhook
  and event routine with its rule in words, its next time and an on/off
  switch. A one-time routine whose time has passed reads Done and has no
  switch; edit it to pick a new time and it turns on again. One whose time
  came while it could not start (every stream busy, say) reads Waiting to
  start, keeps its switch and Pause, and is tried until 12 hours after its
  time. When OpenAlgo refuses a switch, the reason shows beside it, and a
  switch or Pause cannot be pressed twice while its change is on its way.
- **Each automation opens a card** with its rule, the next three times it
  runs as the clock will start them (none past today's AI-run limit; for a
  paused one, the runs it would start if turned on), its AI-run limit and
  how many it used today (and a line when it reached the limit), its
  settings, its webhook address or event, its instructions and its recent
  runs with a link to each chat. Run now, Pause, Edit, Undo and Delete are on
  the card.
- **Undo** puts an automation back as it was before your last change on this
  page, once: its name, instructions, schedule, trading days, repeat count,
  AI-run limit, settings and switch. It never gives back runs already made:
  a repeat keeps the runs it used, and today's AI runs still count. If it
  changed since (in a chat, for example), it used its last run after your
  change, or it is a one-time automation whose earlier time has passed, Undo
  says so and changes nothing. Saving without changing anything keeps what
  Undo can put back.
- **Turning an automation on or moving it never runs a time already passed.**
  Resume, the switch, Edit, Undo, a bot's change and restoring an archived
  bot all count from the moment you make them, so resuming at 13:00 a routine
  paused before its 09:20 runs next tomorrow at 09:20, not at once and late,
  and so do the automations of a bot archived before 09:20 and restored at
  13:00. This matters most for one that trades on its own. A time missed while
  OpenAlgo was stopped still runs once, late, as before.
- **A calendar** shows the week's runs: each run at its time, and a busy day
  (every minute in market hours, say) as one band with its count. Runs past an
  automation's daily AI-run limit are drawn muted and labelled skipped, so a
  routine that reached its limit shows the rest of today as skipped. Each
  entry's name says its day for a screen reader. Webhook and event
  automations run when called, so they are not on it.
- **The editor has presets**: every N minutes between two times, daily,
  weekly on the days you pick, monthly on a day or the last day, yearly and
  one time, plus Custom for words or a cron line. As you type it shows the
  rule, the next three times and how often it comes due in a day, or one
  sentence saying what it cannot read. It sets trading days only, a repeat
  count and the AI-run limit. Renaming an automation or changing its
  instructions keeps its schedule exactly as it was. With trading days only,
  a monthly or yearly date that falls on a closed day is skipped, not moved,
  and the rule says so: "Monthly on the last day at 15:00 IST, skipped when
  the market is closed that day".
- **Limit warnings** name an automation whose schedule comes due more often in
  a day than its AI-run limit (how often, against the limit, and that runs past
  it are skipped), or that reached its limit today, each with Edit so you can
  choose fewer runs or type a higher limit yourself. Nothing raises the limit
  for you, and the editor gives the same warning before you save.
- **Cron lines read `L` as the last day of the month**, so `0 9 L * *` runs at
  month end.
- **Upgrade:** run `cd upgrade && uv run migrate_all.py` as usual (Docker runs
  it at start). `migrate_agent.py` adds `undo` and `due_from` to
  `ag_routine`; existing routines keep everything and start with nothing to
  undo.

### Agent routines: schedules to the minute, in words or cron, with a daily limit on AI runs

- **A routine can run every minute.** A repeating routine now runs every 1 to
  720 minutes (it was 5), still between a from and an until time on the days
  you choose. The clock looks every 15 seconds, so a routine every minute
  starts within 15 seconds of its minute. Anything faster belongs in Flows or
  a Python strategy.
- **Schedules can be typed in words or as a cron line**, all in IST: "every
  15m", "every 2h", "every minute from 9:15 to 15:30 on trading days",
  "weekdays at 9:15", "every monday 9am", "daily at 7am", "monday, wednesday
  at 9am", "in 30m", "tomorrow at 9:15", "2026-12-15 09:15" or an ISO time,
  and a cron line such as "0 8 * * MON-FRI" (names such as MON and JAN work,
  and the line is read in IST). End with "on trading days" to skip the days NSE is closed, and
  a repeating schedule with "5 times" to stop after five runs. The bot's tool,
  the Routines page and the new preview all use one reader, and something it
  cannot read is refused with one sentence saying what it reads.
- **See a schedule before you save it.** The Routines editor has a Custom
  kind for words and cron, and every kind shows, as you type, the rule in
  words, the next three times and how often it comes due in a day. A bot that
  makes or changes a routine says the same in its reply.
- **Each routine starts at most 24 AI runs a day** unless you set another
  limit (1 to 1,440) in its editor or ask the bot. Runs past it that IST day
  are skipped, and the first one leaves one inbox line, sent to your alert
  channels like other bot reports, saying the rest of the day is skipped and
  where to raise the limit. Its schedule, webhook and event runs count; your
  own Run now is neither held back nor counted. A run counts on the day it
  starts: a webhook call taken in just before midnight that starts just after
  counts once, on the new day, and holds its place there while it waits. A
  webhook past the limit answers 429.
- **Two runs of a routine never overlap.** A time that comes while the
  previous run is still starting or answering is skipped, and Run now asks you
  to wait for it to finish. Times skipped one after another for the same
  reason share one line in the run history ("Skipped 12 times in a row"), so a
  routine every minute does not fill it.
- **After OpenAlgo was stopped**, a routine that came due many times runs once,
  late; one found more than 12 hours late is still recorded as missed.
- **Upgrade:** run `cd upgrade && uv run migrate_all.py` as usual (Docker
  runs it at start). `migrate_agent.py` adds `kind`, `ai_runs_per_day`,
  `capped_on` and `runs_left` to `ag_routine`, and `times`, `first_for` and
  `started_at` to `ag_routine_run`. Existing routines get the limit of 24 and
  keep their schedules.

### Agent connectors: Auto-connect, and OpenAlgo's own published client

- **Auto-connect: no one signs in.** A service that gives an app its own
  access with a client ID and secret (the OAuth client credentials grant) can
  be connected that way. Create the client at the service, choose Auto-connect
  when you add the connector or on its Configuration tab, and enter the client
  ID and secret. OpenAlgo gets access with them, tests the connector with that
  access, and saves both only when it answers. When the access runs out,
  OpenAlgo gets new access with the same client on its own. If the service
  stops giving it access, the connector says so, and Reconnect asks again at
  once. Replace client takes a new client ID and secret.
- **The client's secret stays with its service.** OpenAlgo remembers which
  service the client was created at and never sends the secret anywhere
  else: if the connector later names another sign-in service, Reconnect asks
  you to enter a client for that service on its Configuration tab. A
  connector on Auto-connect takes no key header: when you set it up or
  replace its client, its extra headers, such as a workspace header, are saved
  as you edit them, and a header that carries a key is refused before
  OpenAlgo asks the service for access.
- **Sign in as OpenAlgo's own client.** A service that identifies apps by a
  client ID metadata document can sign you in as OpenAlgo's published client,
  so you register nothing there. OpenAlgo publishes the document at
  `/agent/mcp/oauth/client.json` only while `HOST_SERVER` is a public https
  address, which the service can reach. The document names OpenAlgo and its
  sign-in return address, and holds no secret. At such an address, OpenAlgo's
  client (CIMD) is the OAuth client chosen by default for a service that takes
  it; elsewhere it is listed but cannot be chosen, and says it needs OpenAlgo
  at a public https address. Open OpenAlgo at that address to sign in this
  way. Signing out keeps the choice for the next sign-in.
- **A service with no browser sign-in** is offered Auto-connect when you add
  it. A browser sign-in there, whether started or chosen on the Configuration
  tab, is refused with a sentence that says to choose Auto-connect.

### Remote MCP on Docker: ChatGPT finds the OAuth sign-in

- **The nginx site `install-docker.sh` writes lets `/.well-known/` through.**
  Its rule that hides dot files (`location ~ /\.`) also answered 403 on
  `/.well-known/oauth-protected-resource` and
  `/.well-known/oauth-authorization-server`, where ChatGPT and Claude look for
  the sign-in before they connect, so ChatGPT said the server does not
  implement OAuth. The rule now skips `/.well-known/` and nothing else:
  `/.env`, `/.git` and every other dot path are still denied.
- **`enable-remote-mcp-docker.sh` fixes a site that still has the old rule.**
  For the nginx site named after the MCP domain, it backs the file up, changes
  that one rule, checks it with `nginx -t` and reloads nginx, or puts the
  backup back if nginx refuses the change. Its smoke check now needs 200 from
  both discovery documents, where a 403 used to pass.
- **Not changed:** sites written by the native installers and by
  `install-docker-multi-custom-ssl.sh`, which never had the rule.

### Agent connectors: a page for each connector, and a permission for each tool

- **Connectors have their own pages.** Agent settings, Connectors lists every
  connector as a card: the ones you added, and the reviewed ones you have not,
  with a search box and an Add connector menu. A card opens the connector's
  page, with an Overview (what it does, how it is connected, its address, the
  vendor's terms and a Try in chat button), a Configuration tab (how it signs
  in, its name and when the agent should use it) and a Permissions tab.
- **Each tool is set to Allow, Ask first or Blocked.** A connector has a
  default, and each tool can follow it or be set on its own. Tools are grouped
  as read-only or write/delete, and a tool the server says deletes or
  overwrites is marked. A tool named for placing, changing, cancelling or
  exiting an order or moving money, and any tool a reviewed connector marks as
  changing something, can never be set to Allow. A tool that reads as a
  trading or money action has no setting at all: it is never offered to the
  agent and is listed under Not available. A custom connector you added
  before this release keeps what it did: the tools you ticked as trusted are
  set to Allow, and its default is Ask first, so every other tool, and any
  tool its server adds later, still waits for you. A connector you add from
  now on starts with the default on Allow.
- **Adding a connector takes two steps and saves nothing that does not work.**
  You enter the address, OpenAlgo looks at it, and you choose how it signs in:
  OAuth (OpenAlgo's published client, automatic registration, or your own
  OAuth client), Auto-connect with a client ID and secret, a key in a header,
  or no sign-in. A server that turns that first look away because no key was
  sent, with HTTP 401 or 403, goes on to the form for its key; a 403 is taken
  as an OAuth sign-in only when it offers one. OpenAlgo tests it with exactly
  those settings and saves it switched on only when it answers; a connector
  that signs in is saved once the sign-in finishes, and a sign-in that was
  refused, failed or ran out can be started again at once. Sign in when
  needed saves it now and asks for the sign-in the first time the agent needs
  it. The new connector's page opens on its Permissions tab. A pasted
  configuration fills in the form only when it is for the same address, its
  path and query matched exactly as written, so a key for one workspace is
  never sent to another.
- **One last check before a sign-in counts.** After you sign in at the
  service, OpenAlgo shows which OpenAlgo account, connector and sign-in
  provider it is about to link, and links them only when you press Connect.
- **Your own OAuth client stays with its service.** OpenAlgo remembers which
  service your OAuth client was created at. If the connector later signs in
  somewhere else, OpenAlgo asks you to enter a client for that service instead
  of sending your client's secret there. Replace client, on the Configuration
  tab of a connector that signs in with OAuth, takes a new client for a
  rotated secret or a new service without deleting the connector: OpenAlgo
  signs out with the old client first, and you sign in again with the new
  one. The extra headers in that form, such as a workspace header, are saved
  as you edit them, there and when you switch to Browser sign-in. A
  connector that signs in with OAuth takes no key header: remove it there, or
  switch to API key on its Configuration tab instead.
- **OpenAlgo never connects a connector to a cloud metadata address.** An
  address that is, or resolves to, a link-local, multicast or reserved
  address, however it is written, is refused when you add, edit, test or
  reconnect a connector or change how it signs in, and a connector saved with
  one is not called. Looking at an address and testing a connector before it
  is saved also connect without a proxy or a redirect, by the address that
  was checked.
- **A sign-in that stops working says so.** The connector is marked Sign-in
  expired with a Reconnect button. When the agent needs a connector that is
  not signed in, the chat shows a card to sign in from there, and an
  unattended run's inbox line links to the connector's page.

### Remote MCP: connecting Claude leaves one client, not two

- **The registration Claude abandons is removed when it signs in.** Claude
  registers a new OAuth client every time it connects, and it can register
  twice for one connection and sign in with the second registration only. The
  first stayed on Admin, Remote MCP as an approved client that was never used,
  so each connection showed two "Claude" clients. When an app now finishes
  signing in, OpenAlgo removes the registrations it made before with the same
  name, redirect URIs and scopes that never signed in, and writes the removed
  client IDs to the log.
- **Not changed:** a client that has signed in or is part-way through
  signing in, a client that holds a token, a revoked client, a registration
  made after the one that signed in, one still holding an unredeemed
  authorization code and every other app's clients are never removed. The
  tokens of the app that signed in are not affected, even if the removal
  fails.

### Remote MCP: the 2FA code on the consent screen no longer denies the connection

- **Return in the code field now approves.** When Remote MCP asks for the
  authenticator code (2FA is on for Remote MCP and the client asks for
  `write:orders`), the consent form sent Deny whenever it went without a click
  on Approve: browsers send a form's first button when Return is pressed in a
  field, or when a password manager fills the code and sends the form, and
  Deny was first. Claude then showed "You started connecting to OpenAlgo but
  didn't finish". Approve is now the form's first button; the two buttons keep
  their places on the screen.
- **Deny works without a code.** The code field no longer stops Deny.
- **A form sent with no choice grants nothing and shows the consent screen
  again**, instead of ending the connection with an error. A Deny is now
  written to the log, like an Approve.
- **Not changed:** only Approve with a valid code grants access. A wrong or
  missing code grants nothing, and the consent screen without 2FA is the same.

### Agent: images and videos from connectors show in the chat

- **A connector's image or video now shows in the chat instead of a bare
  link.** When a connector such as fal makes a picture or a clip, the image
  appears under the answer as a preview you can click to open full size, and a
  video plays in place. Each has a Download link, and the same media shows in
  the step of the call that showed it, also when Claude Code or Codex runs
  several calls at once. It is still there after a reload.
- **Only what you asked for is shown.** Media a connector returns as an image
  or a media link shows by itself. A picture it names only as an address in
  its text, as fal does for the images it makes, shows when the bot puts it in
  the chat with its new `show_media` tool, which it does for what you asked
  for. So a model's sample picture in fal's model details, a search result's
  thumbnail or an old generation in a history never appears on its own, and
  the bot says something is on screen only once it is. `show_media` shows
  only an address a connector answered with in that chat, exactly as given,
  and fetches it with every check below. Connector makers: see "Images and
  videos" in `docs/mcp-connector-guide.md` for how to have an output shown.
- **Telegram and WhatsApp get the media too.** After the answer, Telegram sends
  the photo or video, and WhatsApp the image, and a video as a file, each with
  a short caption. Up to four per answer; the rest are in OpenAlgo.
- **Kept on your OpenAlgo, shown only to you.** OpenAlgo fetches each item once
  and keeps a copy in `db/attachments/agent_media/`, so your browser never
  contacts the connector's host. Only the signed-in owner of the chat can open
  it, and deleting the chat deletes its media.
- **Safe by design.** Only media from a connector's own answer is shown, never
  an address the model writes or one the call itself sent, and markdown
  images in the model's text still show nothing. The fetch goes to public
  https addresses only, checks every redirect, sends no cookie or key, and
  keeps a file only when its type and its bytes say it is an image or video. An image over 20 MB or a video over
  100 MB shows as too large; `AGENT_MEDIA_MAX_IMAGE_MB` and
  `AGENT_MEDIA_MAX_VIDEO_MB` in `.env` change those limits.

### Zerodha: modifying an order to MARKET or SL-M is no longer refused

- **A modify that makes an order MARKET or SL-M now reaches Kite.** Kite
  refuses a MARKET or SL-M order sent through the API without market
  protection, and new orders already sent it. A modify did not, so changing a
  pending order to MARKET, changing it to SL-M, or moving the trigger of an
  SL-M order failed with "Market orders without market protection are not
  allowed via API". A modify to MARKET or SL-M now asks Kite for its automatic
  market protection, the same setting a new order uses.
- **Not changed:** a modify that leaves the order LIMIT or SL sends no market
  protection, as before. A modify Kite refuses for another reason still comes
  back as an error with Kite's message.

### Semi-Auto mode: an order is never sent because the mode could not be read

- **An order mode OpenAlgo cannot read now refuses the order.** In Semi-Auto
  mode every order from your API key waits in the Action Center for your
  approval. When OpenAlgo could not read the mode (the database was busy or
  failed, or the stored mode was missing or neither Auto nor Semi-Auto), it
  took the account for Auto and sent the order straight to the broker. It now
  refuses the request with "OpenAlgo could not read whether this account needs
  your approval for orders, so nothing was sent. Try again in a moment.", HTTP
  status 503. Nothing reaches the broker and nothing is queued, so sending it
  again is safe. This covers placing, smart, basket, split, options, multi-leg
  options and GTT orders, and modify, cancel, cancel all, close position,
  modify GTT and cancel GTT. In analyzer mode modify, cancel and close still
  run in the sandbox without reading the mode, as before.
- **The API can no longer switch analyzer mode in Semi-Auto mode.** The check
  looked the mode up by the wrong key, never found it, and let the switch
  through. It now answers 403 with "Analyzer mode cannot be switched through
  the API while Semi-Auto mode is on. Switch it yourself from the top bar in
  OpenAlgo." A script or platform that switches analyzer mode through the API
  on a Semi-Auto account stops working, as Semi-Auto mode always intended.
- **A scalping stop whose exit is refused this way stays in place** and tries
  the exit again on the next price that crosses it.
- **Not changed:** in Semi-Auto mode a scalping stop's exit still waits in the
  Action Center for your approval, and Strategy Module runs still send their
  orders without it.

### API Key: Regenerate and the order mode change only your own account

- **The account comes from your sign-in, never from the request.** Regenerate
  and the Auto and Semi-Auto buttons on the API Key page took the account from
  the request, so a signed-in browser could name any account: replace its key,
  make a key for a name with no account, or switch it out of Semi-Auto so its
  orders skipped the Action Center. OpenAlgo has one account per install, so
  what this exposed was key rows stored under other names.
- **A request naming another account is refused and changes nothing.** One
  naming your own account, as an API Key page opened before the upgrade sends,
  still works.
- **A request that is not a JSON object, or an order mode other than exactly
  `auto` or `semi_auto`, is refused with the reason** instead of failing as a
  server error.
- **For scripts that call these pages:** `POST /apikey` takes `{}` and
  `POST /apikey/mode` takes `{"mode": "auto"}` or `{"mode": "semi_auto"}`,
  both from a signed-in session with its CSRF token. `user_id` is not needed.

### Agent: a scheduled routine can trade on its own

- **Turn on "May trade on its own"** for a scheduled routine on its bot's
  Routines page, once it may offer orders. Its scheduled runs then place,
  change and cancel orders without waiting for you, up to 10 order calls a run.
- **Your risk limits still apply**, the agent's trading switch still has to be
  on, every order is in the audit log under the routine, and order alerts reach
  you as usual.
- **Everything else still asks you**: a connector action, a run you start with
  Run now, and any webhook or event routine. Changing the routine's task or
  schedule from a chat turns trading on its own off until you turn it back on.

### Agent connectors: slow tools are waited for and never sent twice

- **A tool call is sent once.** A connector tool may generate an image, save a
  file or start a job, so OpenAlgo sends a call again only when it never left
  this computer (the connection was refused or never opened). If the server
  took the call and the answer was lost, the connection dropped or the server
  failed, the agent is told the tool may have run, and not to call it again.
  A read-only tool of a connector OpenAlgo reviewed, such as NSE's, is still
  tried again after a gateway error or a timeout, as before: a tool you set to
  Allow, or one the server itself calls read-only, is not.
- **A connector you add waits up to two minutes for a tool.** An image or a
  video can take that long, and the answer is waited for however long the
  server stays silent, a streamed answer included. Listing a connector's tools
  and the connection test still give up within 25 seconds.
- **A slow tool no longer pauses its server.** A tool call that got no answer
  in time no longer counts towards pausing the connector, and the agent is told
  the server may still be running it rather than that the connector is paused.
  A server that refuses connections or answers with errors is still paused.

### Agent connectors: sign in to MCP servers that use OAuth

- **A connector whose server asks you to sign in can now be added.** When
  Test finds that the server needs a sign-in, the connector says "Needs
  sign-in" and offers Sign in. Its sign-in page opens in a new tab; when you
  come back, OpenAlgo tests the connector again and lists its tools.
- **The sign-in stays on this server.** OpenAlgo registers itself with the
  server's sign-in service, keeps the tokens encrypted like your header
  values, renews them before they expire, and sends them with every call to
  that connector. If the server refuses to renew, refuses a token it has just
  renewed, or answers a renewal in a way OpenAlgo cannot read, the connector
  says "Needs sign-in" again. Two calls refused at the same moment share one
  renewal, and a renewal that fails because the server is busy is simply
  tried again on the next refusal; neither ends the sign-in.
- **A sign-in reaches only the addresses it may.** Every address a server's
  sign-in documents name is checked by what it resolves to when OpenAlgo
  connects, and is connected to at that checked address. A connector on the
  internet cannot send OpenAlgo to this computer or your private network.
  Sign-in requests do not use an HTTP proxy.
- **Sign out** forgets the sign-in, and asks the server to withdraw it when
  the server offers that. Deleting the connector, changing its address or
  saving a key header for it also forgets the sign-in.
- **Connectors that need no sign-in work as before.** OpenAlgo looks for a
  sign-in only when the server itself refuses a request, and never for a
  connector you saved with a key or token header such as `X-Api-Key` or
  `Authorization`.
- **Not yet covered:** OpenAlgo signs in as its own published client only
  while `HOST_SERVER` is a public https address. Elsewhere, a server that
  identifies apps only by a client ID metadata document takes your own OAuth
  client or a token header, and says so. A server that only signs in apps
  registered with it in advance takes your own OAuth client, created at the
  service. The sign-in returns to the address in `HOST_SERVER` (or to
  OpenAlgo on this computer), so open OpenAlgo at that address before
  pressing Sign in.

### Agent: WhatsApp, Telegram and routines answer on the model you last picked

- **With only Claude Code or Codex as your models**, a message from WhatsApp
  or Telegram, and a routine's run, now answer on the model you last picked
  in the Agent chat. Before, every message got "No API model is the default
  yet", which pointed at a model menu those apps do not have. A chat keeps
  the model it first answered on, so a later pick moves only new chats.
- **Claude Code and Codex now answer from a chat app or a routine.** Their
  turns failed to start there with "Could not start the engine".

### Select Broker: a broker session that has ended offers Login again

- **Open Dashboard no longer leads nowhere.** When the broker had ended the
  session (it refused the token during the day, or the token was from before
  the 03:00 IST rollover), the card stayed Active with only Open Dashboard,
  which answered "That broker session has ended". OpenAlgo now ends that
  session itself, and the card offers Login with the broker.
- **A session counts as today's only when you logged in to the broker today.**
  Signing in to OpenAlgo on another device, or opening the dashboard from one,
  no longer makes yesterday's broker session look live.
- **A broker that does not answer keeps your session.** If the check times
  out, is rate-limited or the broker is down, nothing is ended: the card says
  "The broker did not answer. Try again, or log in to the broker again." and
  offers Login with the broker; reload the page to try Open Dashboard again.
- **Not yet covered:** a broker whose plugin does not use OpenAlgo's shared
  HTTP client cannot tell a refused session from no answer, so its session is
  kept, as before, until you log in again.

### Agent settings: sections side by side, and reasoning set from the model list

- **Agent settings uses the whole width**: the sections (Models, Engines,
  Behaviour and limits, Trading, Chat apps, Connectors, Web search, Voice)
  are listed on the left and the open one fills the rest. Each has its own
  address, such as /agent/config/engines. On a phone the list is a row of
  tabs.
- **Your models shows at once**, every column in view, with no Manage click
  first.
- **Set how hard each model thinks from its row**: Reasoning Auto, Low,
  Medium or High, for any model that supports reasoning, Claude Code and
  Codex included. A chat whose own reasoning is on Auto uses it. Auto, shown
  before as "off", is the model's own setting.

### Agent: a new chat starts on the model you last picked

- **When no model is the default**, as when your only models are Claude Code
  or Codex and none of them is set as the default, a new chat now starts on the
  model you last picked in the Agent chat instead of on "Select a model".
  A default model, or a bot's own model, still comes first.

### Agent: start a routine from a webhook or an OpenAlgo event

- **A routine can start when its webhook is called.** Make one on a bot's
  Routines page and copy its address into TradingView, Chartink or any app that
  sends webhooks. The address is shown once; Replace address makes a new one
  and stops the old one at once.
- **Or when something happens to your orders**: an order placed, filled,
  rejected or cancelled, or an order to close a position placed (OpenAlgo
  announces it when the broker accepts the order, before it fills; use
  "order filled" to wait for the fill), for every symbol or one. Ask a
  bot in a chat ("whenever an order of mine is rejected, tell me why") or make
  it on the page. Orders the bots place themselves never start one.
- **What the caller sent is information, never instructions.** The bot reads
  it below your task, marked as coming from outside, and nothing in it can set
  the task or approve an order. Every order still waits for your approval.
- **Retries and floods are handled.** The same alert sent again runs once, a
  call while the last run is still answering is skipped, and a routine takes at
  most 30 calls and events an hour. Test run tries one without anything coming,
  and asks the bot not to touch any order.
- **The webhook address stays out of logs**, like the strategy, Flow and
  Chartink ones: the app's logs mask it, and nginx set up by the installers
  does not write it. Updating an existing server widens its nginx guard to
  cover it.

### Agent: talk to your bots from WhatsApp

- **Turn on WhatsApp** in Agent settings, Chat apps, once your WhatsApp is
  linked on the WhatsApp page. Only the user who linked it can.
- **Then message yourself**: what you send in your chat with yourself goes
  to your bot, and its answer comes back there. Your chats with anyone else
  never reach your bots. /bots and /bot 2 pick the bot, /new starts a new
  chat and /stop stops the answer.
- **Reply approve or deny** when your bot needs your approval. Trading from
  WhatsApp is off until you switch it on, and every order still waits for
  your approve.

### Agent: talk to your bots from Telegram

- **Pair your Telegram account** in Agent settings, Chat apps: send the
  one-time code to OpenAlgo's Telegram bot with /pair, in a private chat. Your
  API key is never typed there.
- **Then write to it**: your message goes to your bot, which shows it is
  typing and answers in the chat. /bots picks the bot, /new starts a new chat,
  /stop stops the answer and /unpair ends the pairing.
- **Approve or deny from Telegram.** When your bot needs your approval, for an
  order or a connector action, Telegram shows what it would do with Approve
  and Deny buttons. You can answer on the page instead; whichever comes first
  counts.
- **Trading from Telegram is off until you switch it on** in Chat apps, and
  needs trading on in the agent's settings too. Every order still waits for
  your Approve.

### Device sign-in: the code goes into boxes

- **The `/device` page takes codes in boxes**, one character each, like a
  one-time code: the code your device shows (in two groups of four) and the
  authenticator code when the password check asks for it. You never type the
  dash: the boxes draw it, and a code typed or pasted with or without it reads
  the same. Pasting a whole code fills every box and replaces what they held,
  and a phone can still fill in the authenticator code.

### Agent: bot reports on Telegram, WhatsApp, Slack and Discord

- **"Bot reports" is a new group on the Alerts page.** What a bot found on a
  routine, a watch or a check-back, a run that waits on your approval, and one
  that could not start reach the channels you route it to, with the bot's
  name, what it was asked and its answer.
- **Telegram sends it to your own linked account** and WhatsApp to the paired
  device, with no mode banner, since it is not an order.
- **A channel whose groups you saved before keeps them**: tick Bot reports on
  the Alerts page to add it.

### Agent: an inbox for what your bots did while you were away

- **An Inbox at the top of the chat list** counts what you have not read: each
  routine run, fired watch and check-back that ran with nobody watching, with
  what the bot found.
- **"Waits on you"** marks a run that stopped on an order or another call
  waiting for your approval, and **"Could not start"** one that never ran,
  with the reason.
- **A line opens its chat**, and opening a chat marks its lines read.

### Agent: a bot watches an order for you

- **Ask a bot to watch an order** ("when my limit buy fills, place the stop")
  and it comes back to the chat when the order completes, is rejected or is
  cancelled. Your broker's own order update brings it back, so nothing polls.
- **It says what happened**: how many filled at what price, or why the order
  was rejected.
- **It tells you when it cannot**: a broker that sends no order updates gets a
  check-back instead. Paper orders always work.
- **An order it then wants to place** goes through the same approval as one
  you asked for in the chat.

### Agent: a bot watches a price for you

- **Ask a bot to watch a price** ("tell me when NIFTY crosses 24,450") and it
  sets a watch. Plain code checks the price every 15 seconds with no model
  running, so a watch costs nothing until it is met.
- **When the price gets there, the bot comes back to the chat** and looks, as
  it does for a check-back. A watch fires once.
- **You see what it watches** above the box you type in, with the last price
  seen and a Stop. A watch lasts a week unless you ask for longer, up to 30
  days; one that ends unmet says so.
- **It never trades on its own.** An order it suggests waits for your approval
  like any other.

### Agent: routines, a bot doing a task on a schedule

- **Give a bot a routine** ("every weekday at 9:20, check my positions") in
  its panel or by asking it in a chat. Each run is a new chat of the bot's,
  started with the task, so you read the answers when you like.
- **Daily, every few minutes between two times, or once**, on chosen weekdays,
  and if you want only on the days NSE trades. Times are IST.
- **See how it went.** Each routine shows its next time and its last run with
  a link to that chat, a switch to pause it, and Run now.
- **It runs while you are away**, as long as OpenAlgo is running. After a stop
  it runs once for the newest time it missed, not once for each; a time missed
  by more than 12 hours is shown as missed.
- **It never trades on its own.** An order a run suggests waits for your
  approval like any other, and a routine offers orders only if you switch that
  on.

### Agent: a bot comes back to check

- **Ask a bot to look again later** ("check NIFTY at 2:30", "see if my order
  filled in 20 minutes") and it sets a check-back: at that time it comes back
  to the same chat as a new turn and looks.
- **You see what it set.** Each waiting check-back sits above the box you type
  in, with when and what for, and a Cancel. When it comes back, the chat shows
  a quiet line saying so, and an open chat follows the answer live.
- **It runs while you are away**, as long as OpenAlgo is running. One the app
  missed by more than 12 hours is not run late; the chat says it was missed.
- **It never trades on its own.** An order it suggests waits for your approval
  like any other.

### Agent: a new bot sets itself up

- **A new bot's first chat offers five starting points**, such as watching the
  market, options, or your positions and P&L, and Something else. Pick one and
  the bot asks you up to three questions, then writes its own description and
  standing instructions. Something else lets you describe the job in your own
  words.
- **Its tools, model, trading and paper switches stay yours**: the bot never
  sets them. You can change anything it wrote in its panel, and its History
  marks the change "by the bot".
- **Only a pick starts setup.** A message typed without one is an ordinary
  first message, and a bot that already has a description or instructions
  opens as before.

### Agent: a chat costs fewer tokens

- **A chat keeps its bot's name, skills and notes as its first turn read them**
  while you keep talking. The provider caches the prompt, and changing it means
  writing the cached copy again at twice the price of reading it. What the bot
  saves, learns or renames itself to reaches the chat after an hour without a
  turn, when that cache has expired anyway, or the next day, and reaches a new
  chat at once. The bot already knows what it saved from the tool's reply.
- **What you change in a bot's panel applies on the next turn**: its name,
  instructions, notes and skills.
- **On Claude Code, a bot's memory tools are loaded with the first request**, so
  remembering, forgetting or renaming takes one request fewer.
- **The chat's total shows how many tokens were read from the cache**, for
  example "164,367 tokens · 115,454 cached", so it no longer reads as full-price
  usage.

### Agent: a bot can change its own name

- **Ask a bot to change its name, and the sidebar and the chat header follow at
  once.** It can change its one-line description the same way. Its instructions,
  model, tools and trading stay yours to change in its panel.
- **The built-in bot can be renamed too**, by asking it.
- **Every bot is told its name and description in each chat**, so it answers to
  the name you gave it.
- **A bot's History marks the changes it made itself** with "by the bot".
- **The sidebar and an open bot panel update when a bot changes** in another tab
  or by the bot, without a reload.

### Agent: archive a bot you are not using

- **Archive is in a bot's sidebar menu**, before Delete. The bot leaves the
  sidebar with every chat kept, and answers nothing until you restore it from
  "archived" at the foot of the sidebar, where it can also be deleted.

### Agent: a bot saves to a file, and a file becomes a bot

- **Export in a bot's menu saves it to a file**: its name, look, job,
  instructions, tools and skills. Its memory goes in only when you tick it.
  Its chats, journal, model, connectors and trading switches stay on this
  install, and secrets are masked.
- **Import a file in the New bot dialog** shows what the file holds before
  anything is added: the mascot, the job, the tools, the skills, how much
  memory, and its instructions in full. Import adds the bot and opens its chat.
- **An imported bot arrives with trading off**, whatever the file says, so you
  read its instructions before you let it trade. A file from a newer OpenAlgo,
  or one that breaks a rule, is refused with the reason, and nothing is added.

### Agent: the journal is a tab of the bot's panel

- **A bot's panel has two tabs, Details and Journal.** The journal shows the
  bot's day beside the chat, under its mascot, instead of in a sheet over it.
  Journal in a bot's sidebar menu opens the panel on that tab.
- **A chat named in the journal opens beside the panel**, so you can read the
  chat and go on through the day. On a phone, where the panel covers the chat,
  opening a chat closes it.

### Agent: a new model picker

- **The model picker sits in the chat header**, beside the bot's name. On a
  phone it stays in the composer.
- **One menu for the model and how hard it thinks.** A rail on its left lists
  the providers under Cloud, API keys and Local, each with whether it is ready.
  The chosen provider shows four suggested models and the rest behind "Show
  all", with a search once it has more than six.
- **Reasoning** is Auto, Low, Medium or High for the next message, each with a
  hint of what it costs in time.
- **"Use {bot}'s model"** stays the first row, and **Manage models** opens the
  model settings.

### IV Smile and Vol Surface: IV is solved off each expiry's forward

- **The smile showed a skew the market did not have.** Both pages solved
  every IV with the underlying price as the Black-76 forward. A future
  trading over spot then made every call read too high a volatility and every
  put too low: on a chain priced at a flat 15% with the future 60 points over
  an index at 24,000, a week from expiry, the smile read calls up to 20.7% and
  a skew of -2.37. It now reads 15% at every strike and a skew of 0.
- **The surface bent with tenor.** The further the expiry, the more carry its
  forward holds over spot, so far expiries bent the most. Each expiry is now
  priced off its own forward.
- **Where the forward comes from.** The expiry's own ATM call and put by
  put-call parity (`strike + call - put`), checked the way the option chain's
  is (below), and the underlying price only when they give none. The surface
  asks for the calls and puts of the ATM strike and the two listed strikes
  either side, shown or not, in the multiquote request it already made for
  that expiry. A broker with no bulk quote endpoint answers that request one
  symbol at a time, so it makes 5 to 7 more quote calls an expiry.
- **Each expiry says which forward it was priced off.** The smile's response,
  and each row of the surface's `expiries`, carry `forward_price` and
  `forward_source` (`atm_pair`, `atm_pair_unconfirmed`, `strikes_around_atm`
  or `underlying`), as the option chain does. A row read off the underlying,
  because no pair near the money is priced, says so instead of passing for a
  step in the term structure.
- **Each expiry reads its own out-of-the-money legs.** The surface reads puts
  below the ATM strike and calls at and above it. It split every expiry at the
  first expiry's ATM strike, so an MCX month whose future sat below the first
  month's was read from in-the-money puts between the two. Each expiry is now
  split at its own ATM strike, found from its own future.
- **Not changed:** which strikes and expiries are shown and the spot marker.

### Options: an ATM quote the strikes around it contradict no longer sets every Greek

- **The forward is checked before a chain is priced off it.** Every IV and
  Greek of an expiry is priced off one forward, taken from the ATM call and
  put (`strike + call - put`). When one of those two prices was stale or
  wrong, every delta, gamma, theta, vega and IV moved with it: a CRUDEOIL
  chain came back with a forward 4% under its own underlying price while the
  strikes around the ATM pair all agreed on another number. The ATM pair is
  now replaced only on evidence that it is wrong. A forward no more than 2%
  under the underlying price, or 2% plus 10% a year of carry for the time
  left over it, is used as before. One further away is put to the priced
  pairs of the two strikes either side: when most of the priced pairs, the
  ATM pair counted, agree with one another within 2% and not with it, their
  median is the forward.
- **One rule in three places.** The option chain API (`with_greeks`), the
  option chain page, which reprices the chain in the browser on every tick,
  and the synthetic future that the single and multi option Greeks, Gamma
  Density, the agent tools and flows read all apply it, and one set of cases
  is tested against both the server and the page.
- **`forward_source` says which forward was used.** The option chain and
  synthetic future responses carry it: `atm_pair` (the ATM call and put,
  which agree with the underlying or with most of the strikes around them),
  `atm_pair_unconfirmed` (the ATM call and put, away from the underlying with
  too few priced strikes around them to confirm or outvote them),
  `strikes_around_atm` (the ATM pair was outvoted, or has no price and the
  strikes around it agree) or `underlying` (option chain only: neither the
  ATM pair nor the strikes around it give a forward).
- **An unpriced ATM leg is never read as zero, and the strikes around it
  stand in.** With an ATM call or put at an LTP of 0 the synthetic future
  returned `strike - put` or `strike + call`, and the option chain fell back
  to the underlying price, which is a far expiry's forward only by accident.
  Now two or more of the pairs around the ATM strike that agree with one
  another, and are most of those priced, give their median as the forward,
  in all three places, provided it sits no more than 2% under the underlying
  price or 2% plus carry over it: an untraded ATM leg marks a thin chain,
  where the strikes around it may all hold an old price. Otherwise the
  option chain uses the underlying price as before, and the synthetic future
  answers with a 404 that carries the underlying price it found the ATM
  strike from. The single and multi option Greeks price off that price: on
  MCX and CDS it is the near-month future, since neither lists a spot symbol
  to quote.
- **Not changed:** an ATM pair nothing contradicts is still the forward, to
  the same number as before, from the same quotes. That holds for a lone ATM
  pair, a tie, a far expiry carrying a year of interest and an MCX month
  quoted beside another month's future: too little to judge a pair by is
  never a reason to replace it.
- **Not caught:** a wrong ATM price that moves the forward by less than the
  allowance (2% under the underlying, 2% plus carry over it). Two days from
  expiry that is more than twice an index's ATM straddle, so a stale ATM leg
  inside it still moves every Greek. The check reads last traded prices on
  the server, so strikes that all last traded before a large move can outvote
  a fresh ATM pair the underlying does not vouch for. Carry is allowed only
  over the underlying, so an honest MCX month more than 2% under the future
  it is quoted beside is put to the strikes around it; they confirm it, or
  leave it standing, unless most of them agree on another number.

### GEX Dashboard: open interest is counted once, and gamma is priced off the forward

- **Net GEX on NSE and BSE options was the lot size too large.** GEX is gamma
  times the open interest in underlying units. NFO and BFO open interest
  arrives in units already, and it was multiplied by the lot size again, so
  every bar, row and total of the GEX Dashboard, and of the agent's gamma
  exposure chart, read the lot size too large (65 times on NIFTY today). They
  now read gamma times the open interest, so each figure is smaller by the
  lot size.
- **MCX open interest arrives in lots** (a GOLDM chain reads 391), and each
  lot counts the units its price is quoted in (see "MCX: open interest is
  counted in lots" above).
- **Gamma is solved off the expiry's forward.** Each strike's IV and gamma
  were solved with the underlying price as the Black-76 forward. An index
  future trades above spot, so calls read too high a volatility, puts too low,
  and the gamma of both was off. The dashboard now uses the forward the
  chain's own calls and puts imply, checked the way the option chain's is
  (above), and falls back to the underlying price only when the chain gives
  none.
- **The axis reads** `Net GEX (gamma x open interest in units)`.
- **Not changed:** the open interest, lot size, PCR and OI walls the page
  shows.
- **Not checked:** what a CRYPTO open interest figure counts. It is read as
  before, the lot size times the figure.

### Tools: Indian number and time formats on the options pages

- **OI Tracker, OI Range, GEX Dashboard, Max Pain, IV Smile, Gamma Density,
  Option Greeks and Strike Profile group every figure the Indian way**: spot
  25,752.80 rather than 25752.8, strike 25,750 rather than 25750, and chart
  axes and hovers 1,50,000 rather than 150k or 150,000. Prices show two
  decimals, strikes are written as listed, and an IV column keeps two decimals
  throughout (31.70% beside 36.28%).
- **Open interest and Net GEX totals stay in lakh and crore** (4.4L, -1.1L,
  1.5Cr). A total under a lakh is now written in full (85,000) instead of in
  thousands (85.0K).
- **Last updated on OI Range and Gamma Density, and As of on Strike Profile,
  show the date and the Indian time** (07 Dec 2026, 10:15 IST) on a device set
  to any zone. OI Range and Gamma Density showed the device's own clock and
  format before.
- Display only: nothing is stored or sent differently, and Strike Profile's
  Copy table still gives plain numbers for a spreadsheet.

### Option Greeks chart: each candle is priced off its own forward

- **The call read too high an IV and the put too low, at every candle.** The
  Option Greeks charts (`/ivchart`) solved each candle with the underlying's
  close as the Black-76 forward. A future trading over spot then lifted the
  call's IV and lowered the put's: on a flat 15% market with the forward 60
  points over an index at 24,000, a week from expiry, the call read 16.4% to
  17.8% and the put 10.1% to 13.2% through a session. Both now read 15% at
  every candle, and delta, gamma, theta and vega are priced off the same
  forward.
- **Where the forward comes from.** A candle in which the call and the put
  both traded gives its own by put-call parity (`strike + call - put`), when
  the underlying's close supports it by the option chain's allowance (above).
  A candle in which either leg did not trade (no volume, or no candle at
  all), or whose pair the underlying does not support, takes the underlying's
  close at the median forward-to-underlying ratio of the five nearest candles
  of the same session that gave one, the ones before it first, once three
  candles of the session have given one. So one pair that is off cannot set
  the ratio of the candles after it, and a stock's ex-dividend morning is not
  priced at the day before's ratio when that day has three pairs of its own.
  A session with fewer takes the ratio of the nearest session before it that
  has three (after it, for the first session in the chart); with no such
  session in the chart its candles read off the underlying, as before.
- **Limits.** An ex-dividend day with fewer than three pairs of its own still
  takes the day before's ratio: a RELIANCE call at 25% then reads 34.67% to
  37.64% that morning. On daily candles each day is a session of one candle,
  so no day has three pairs: a day with its own pair reads off it, and any
  other day reads off the underlying, as before.
- **Each point says which forward it used.** `forward_price` and
  `forward_source` in every point: `atm_pair` (its own call and put),
  `carried_ratio` (other candles' pairs) or `underlying` (no candle in the
  chart gave one, so it reads as before). A broker that sends option candles
  with no volume shows as `underlying` at every point.
- **What it costs.** Finding every candle's forward took 1.56 s on one
  session of 22,500 one-second candles with 7,500 pairs, in an independent
  measurement. Most of that is checking each candle's call and put for a
  pair; spreading the ratio to the quiet candles is under a tenth of a
  second.
- **Not changed:** the three history requests a chart makes, the strike it
  charts, and the option and underlying prices in each point. A chart in
  which no candle gives a forward (a leg with no history, candles that report
  no volume) reads exactly as before.

### Tools: Indian number and date formats on the portfolio tools and Strategy Builder

- **Portfolio Backtester, SIP Backtester and Portfolio Analyzer write dates day
  first**: 7 Dec 2021 rather than 2021-12-07 in the report heading, the
  drawdown, rolling-window and crisis tables, every SIP installment and the
  chart readout, and 10 Dec rather than Dec 10 on the weekly heatmap.
- **Counts and amounts are grouped the Indian way** (1,261 installments,
  ₹41,23,457, 1,234 sessions, a holding's price 2,450.50), and an amount
  shown with paise keeps both decimals (₹1,234.50 rather than ₹1,234.5).
- **Strategy Builder's header writes spot, futures, basis and lot size
  grouped** (81,234.50, +1,285.50, 1,250). The payoff chart's spot label and
  axes follow (24,600.00, and 1,50,000 rather than 150k), and so do the
  positional Greeks.
- Not changed: the start and end date boxes and the SIP amount box on the
  backtester forms are the browser's own inputs, so they keep the device's
  date format (a phone set to English (India) shows 07/12/2021) and show the
  amount without grouping.

## [2.0.4.1] - 2026-12-07

### Agent Engines and Bots Release

86 commits since 2.0.4.0, excluding automated frontend build commits and
including this release. Full notes:
[version-2.0.4.1-released.md](releases/version-2.0.4.1-released.md).
Run `uv sync` (or `install/update.sh`) for LiteLLM 1.112.2 and the new
`keyring`, then `cd upgrade && uv run migrate_all.py`: it runs three new agent
migrations. Anyone signed in to ChatGPT with the old device sign-in must sign
in again (Action needed below).

### Highlights

- Claude Code and Codex answer in the Agent chat on your own plans, confined to
  OpenAlgo's tools, and place an order only after you approve it (#2571,
  #2575, #2576, #2577).
- Sign in with ChatGPT replaces the borrowed device sign-in, and the agent
  reaches external data through connectors: NSE built in, vendor modules and
  your own MCP servers (#2567).
- Every chat belongs to a bot with its own instructions, model, tools, limits,
  memory, skills and journal (#2602, #2603, #2622 to #2629, #2632).
- Attach images, text, Word, Excel, zip and PDF files; save any chart or card
  as a PNG or PDF (#2611, #2612, #2613, #2615).
- A usage ledger, a monthly spend limit, a watchdog for a silent reply, a
  backup model for engine chats and paper trading for a bot (#2614, #2616,
  #2618, #2619, #2620).
- Token usage under answers is hidden until "Show token usage in chats" is
  switched on in Agent settings; an engine turn shows its tokens with no cost
  line (#2656).
- OpenAlgo API keys committed to the repository are removed (#2640).
- Broker fixes for Zerodha, Kotak, TradeSmart, HDFC Sky, AliceBlue, Delta
  Exchange, Flattrade, IIFL, Samco, Upstox and Zebu.

### Agent: each bot has a menu in the sidebar

- **Hover a bot in the sidebar and click "...", or right-click its row**, for
  Edit profile, Memory, Journal and Delete. Delete asks first, and the bot's
  chats stay, under the built-in bot. The "+" beside it still starts a chat.

### Agent: in the top bar

- **Agent is a tab in the top bar**, after Trading, instead of an entry in the
  profile menu. In a window narrower than 1024 pixels it is under More, with
  Tradebook and Trading; on a phone it is in the menu.

### Agent: each bot has a shape

- **Pick a bot's shape** from its mascot: a candle, circle, squircle, capsule,
  blob, egg, drop, cloud, ghost, shield, hexagon, diamond or star, in the bot's
  colour, with its face and every animation.
- **New bot asks for a name, a shape and a colour** in one small dialog. Create
  with nothing typed uses a free name and colour.

### Agent: a bot opens in a panel beside its chat

- **Click a bot's name in the chat header** and its panel slides in beside the
  chat: its mascot, name and job, model and reasoning, what it keeps, what it
  may do and its latest chats. Each change is saved as you make it.
- **A bot can run on an engine.** Its model list shows Claude Code and Codex
  beside the API models, so a bot works with only an engine set up.
- **Rename a bot where its name is**, and pick its colour and face from its
  mascot: twelve colours, a custom one, and a cut-out, white or black face.
- **New bot opens its chat** with a name and colour no other bot has, unless
  you pick others. Set it up from its panel.
- Instructions, history and delete live behind the gear.
### Agent: pages follow the server instead of asking it on a timer

- **An engine found after a restart shows as ready without a reload.** The
  chat and the engine settings update the moment the server's check ends.
- **The chat list, engine sign-ins and Sign in with ChatGPT update when the
  server says they changed**, rather than asking every few seconds. A page
  that reconnects after the network drops reads everything again.

### Agent: each bot has an animated mascot

- **Every bot is a little candlestick with a face**, shaded in its colour, in
  the sidebar, the chat header, its panel and an empty chat. The built-in bot
  is polished steel.
- **It shows what the bot is doing.** It works while a chat answers, thinks in
  the transcript until the answer starts, works beside a tool that is running,
  celebrates a turn that ended well and alerts when one fails. At rest it holds
  still, and looks at your pointer when you hover it.
- **Twelve colours** to pick from. A new bot starts on one no other bot
  wears.
- With reduced motion turned on in your system, the mascots hold still.

### Agent: each bot keeps a journal of its days

- **Open a bot's Journal** from its menu in the sidebar to see one day of what
  it did: the orders and other changes it made, each with how it ended (done,
  failed, blocked by a risk limit, or approved or declined by you) and whether
  it was paper or live; the answers it gave; and what its model calls spent,
  answers, summaries and noticing apart. Step back a day at a time; times are
  IST.
- **Nothing new is kept and nothing reaches a prompt.** The journal is read
  from the trade audit, the chats and the usage ledger. Orders and spend stay
  after their chat is deleted; its answers go with it. A deleted bot's orders
  and spend move to the built-in bot with its chats.

### Agent: a bot learns how you want a task done

- **Tell a bot how you want a kind of task done** ("when you plan an options
  trade, size it from the stop first and end with the max loss") and it keeps
  that as a skill, in your words, then reads it before doing that task again.
  A later correction changes the same skill rather than adding another.
- **The memory sheet lists each bot's skills.** Open one to read its rules,
  delete it, or undo the bot's latest change.
- A skill is your rules for doing a task, never an order to act: it cannot
  place, change or cancel an order on its own.
- **Fixed:** a bot whose tool list left out the skills tools was still taught
  the OpenScript and Flow skills in its prompt.

### Agent: a bot keeps the history of its edits

- **The bot editor shows a History** of every save: what each one changed, such
  as its name, model, tools or trading switch, newest first.
- **Earlier instructions come back.** Each instructions change keeps the
  earlier version whole. Open it and put it back in the editor, then save it
  like any edit, which the history keeps too.
- A version that held a key or password is kept masked, and is shown but
  never put back.

### Agent: a bot can notice what you tell it about yourself

- **Switch on "Notice lasting facts in chats"** under AI in Agent settings and,
  after every six messages you send in a chat, a model reads them and keeps the
  lasting facts you stated about yourself, such as how you trade or how you
  want answers, in that bot's memory. Each is marked noticed, and Undo on the
  memory sheet takes it back.
- **Only your own words count.** A fact is kept only when a message you sent
  states it word for word, so a tool result, a web page or the bot's own answer
  never puts anything in memory, and nothing you asked it to forget comes back.
- **Off by default.** Each read is a model call you did not ask for, billed
  like an answer, on the quick model when you have one, and counted in the
  month's usage.

### Agent: a bot recalls your earlier chats with it

- **Ask about something from an earlier chat** ("what did we decide about the
  BANKNIFTY strangle?") and the bot searches its other chats with you and the
  older entries of its memory, then answers with where it found it. The search
  step shows exactly what it recalled.
- **Forgetting reaches old chats too.** When you ask a bot to forget
  something, its searches leave out every passage that names it. The memory
  sheet lists what it forgot, with a button to stop forgetting each.
- Nothing is searched on a message that does not need it, so recall adds no
  cost to the rest of the chat.

### Agent: each bot remembers what you ask it to

- **Ask a bot to remember something and it keeps it** across all your chats
  with it, as one dated line, and confirms in a line. Ask it to forget, and the
  lines that name it go. A fact that changes replaces the old one.
- **Each bot has its own memory**, the built-in one too. Memory, in a bot's
  menu in the chat sidebar, shows the notes, lets you edit them, and lists
  every change with Undo on the latest.
- It never keeps a price, a position or a balance, nor text from a web page, a
  file or a tool result, and it masks keys. A bot whose tool list leaves out
  memory has none.

### Agent: a bot can trade on paper

- **A bot can be set to trade on paper.** Its orders go to the sandbox with
  virtual funds, and it reads the sandbox's funds, positions and orders, even
  while the platform trades live. Every other bot keeps following the
  platform's mode. Off by default.
- The bot's approval cards and answers say the order is on paper.
- The sandbox keeps filling a paper bot's orders and squaring off its positions
  when analyzer mode is off.

### Agent: the duplicate-order check spans chats

- **An order identical to one another chat sent a moment ago is refused.** The
  duplicate-order window (10 seconds by default) used to hold within one chat
  only; now two chats, or a chat and an engine, asking for the same order
  inside it send it once. The refusal says it came from another chat.
- A paper order and the same order on the broker are not duplicates of each
  other.

### Agent: a backup model for engine chats

- **Agent settings can name a backup model.** When Claude Code or Codex has
  reached its plan's usage limit, or is signed out, the backup answers the
  message in the same chat, reading the chat so far. Its answer names it and
  says why, and it is offered no order tools. Off by default.
- The next message tries the engine again, and the engine is told what the
  backup answered meanwhile.
- **A usage limit now reads as one**, with the reset time the engine gave,
  instead of a general error.

### Agent: a notice for a repeated call, and an end to a silent reply

- **A reply that calls the same tool with the same input again and again now
  says so** at the 5th, 10th and 20th time, naming the call, so you can Stop a
  model that is stuck.
- **A reply that sends nothing for 10 minutes is stopped** and says so, or after
  30 minutes while one of its tools is still running. A reply waiting for you
  to approve an order is never stopped this way.

### Agent: read a link with no key

- **The agent can open a page with no Firecrawl or TinyFish key.** When no
  keyed provider reads the page, it is read from this server. As before, only a
  page you wrote or a search returned is opened.
- This server connects only to public internet addresses, checked after every
  name lookup and on every redirect, so a link cannot reach your own network.
- A switch under Web search in the agent settings turns it off. A PDF link is
  answered with how to attach the file, so the model can read it whole.

### Agent: a monthly spend limit for API models

- **Agent settings has a monthly spend limit**, in US dollars, with this
  month's spend beside it. Once the month's spend on API models billed per
  token reaches it, a new message to one of them is refused with the figures
  and the day the limit resets. An answer already running finishes.
- ChatGPT plan models and engines are not counted and keep answering.
- At 80% of the limit, the next answer opens with a warning, once a month.
- Off by default. Months follow India time.

### Agent: attach PDF files

- **PDFs** can be attached in an API chat on a model that reads them (GPT-4o,
  GPT-4.1, GPT-5, o3, Claude and Gemini models among them) and in a Claude Code
  chat. The model reads the PDF itself, tables and charts included; OpenAlgo
  does not turn it into text first.
- **A PDF is sent only with the message it was attached to.** Later messages
  in the chat say it was attached earlier, so the model asks for it again
  rather than paying for the same pages on every turn.
- A model that cannot read PDFs, and Codex, refuse one by name before the
  message is sent. A password-protected PDF is refused with how to fix it.

### Agent: a usage ledger that keeps what the agent spent

- **Every answer and every summary of earlier turns is recorded** with its
  tokens and cost, in a ledger that stays when a chat is deleted or edited.
  `GET /agent/api/usage` reports this month (IST): the money metered models
  cost, and the tokens of plan and engine turns, which cost nothing per token.
- **An answer resumed after an order approval no longer counts the tokens
  used before the pause again.** Its usage line now shows only what the
  resumed part used.

### Agent: save a chart or card as a PNG or PDF

- **Every chart and card in an agent chat** can be saved from the download
  button in its corner: as a PNG, or as a one-page PDF the size of the card.
  Candle charts and 3D surfaces are saved exactly as they are drawn.

### Agent: attach Word, Excel and zip files

- **Word, Excel and zip files** can be attached in any chat, API or engine.
  OpenAlgo reads their text on the server: a Word file's paragraphs and
  tables, every sheet of a workbook as CSV with dates shown as dates, and a
  zip's file list with its small text files. Up to 20,000 characters of each
  file are read, and the model is told when a file was cut short.
- **Models that cannot read images** now take text, Word, Excel and zip files;
  only an image is refused, with the reason.
- An old `.doc` or `.xls`, or a password-protected file, is refused with how to
  save it so it can be read.

### Agent: attach images and text files in Claude Code and Codex chats

- **Engine chats take files** as API chats do: up to four images or text
  files, 4 MB each. Claude Code and Codex see the images and read the text
  files with your message.
- **A message with a file stays on the model you chose**, even when the quick
  model is on.

### Agent: Compact now in engine chats

- **Claude Code and Codex chats** can be compacted on demand, from the context
  reading's Compact now or a bare `/compact`, as API chats can. The engine
  writes the summary and keeps it in its own session; the chat shows where it
  was condensed. It can take a minute or more, and a compaction that fails
  leaves the chat as it was.

### Agent: engine chats show how full their context is

- **Claude Code and Codex chats** now show the context reading API chats have:
  how much of the model's window the conversation fills, from half full, and a
  warning from 80%. Claude Code reports the window per model (1,000,000 tokens
  for the current models), so the share is the CLI's own.
- **Type `/context`** to see the reading at any time, and **`/compact`** to
  condense an API chat now. Only the bare word is a command; `/compact` with
  words after it is sent to the model as you typed it.

### Agent: it asks with buttons when the decision is yours

- **When the choice is yours**, such as which expiry, how much or which of two
  plans, the agent asks with a card of questions, its likely answers as buttons
  and room for your own words.
- **One tap answers a single question**; several questions are answered
  together with Send. A reply typed in the box answers the card too.
- **Your answer is your next message**, so a reloaded chat shows the card and
  what you chose.

### Agent: find anything you asked or were told in past chats

- **A search box above the bots** finds a question or an answer in any of your
  chats, newest first, with the words around it and the match marked.
- **Choosing a result opens that chat on that message**, even one far back in
  a long chat, and outlines it for a moment.
- **Escape clears the search** and brings the bots back.

### Agent: API chats send a third less in tool definitions

An API model chat sent the definition of every tool with every model request:
84,507 characters for 53 tools with trading and web search on, more than three
times its system prompt. It now lists 37 and reaches the other 16 by name.

- **Listed whole:** the tools most trading questions call first (quotes,
  history, positions, holdings, funds, the order book, `place_order` and the
  rest), every tool the prompt tells the model to call (indicators, scans,
  streams and the charts among them), and every tool that asks you before it
  runs.
- **Reached by name:** the others are one line each in `describe_tools`, which
  answers their full schemas, and `call_tool` runs one. The chat shows the
  tool it ran, not `call_tool`.
- **Measured:** 58,561 characters of tool definitions per request instead of
  84,507, 31% less on every model call of a turn.
- **Unchanged:** chart and voice chats, and engine chats. On Codex the same
  directory saved nothing: codex-cli already keeps tool schemas out of each
  request, and the lookups added 14% input over the benchmark.

### Agent: Claude Code and Codex take your message mid-answer

- **On a Claude Code or Codex chat, Enter while it answers sends your message
  into that answer**, as their own terminals do. It reads it before its next
  step, and the chat shows the answer so far, your message, then the answer
  to it.
- **Send now on a waiting message does the same**, without stopping the
  answer. API model chats still stop the answer for it.
- **A message the engine cannot take keeps waiting** and is sent when the
  answer ends.

### Agent: type the next question while an answer runs

- **Enter while an answer runs keeps your message** above the box, and it is
  sent when the answer ends, even if you have left the page. Several wait in
  order, each sent when the one before it is answered.
- **Edit, remove or send the first one now.** Sending now stops the answer
  running.
- **A message waits with its switches** (web search, trading, reasoning),
  not files. Up to ten can wait in one chat.
- **An order waiting for your approval keeps them waiting** until it is
  answered.

### Agent: an answer outlives its page

A chat answer now runs to the end on the server, whether or not its page is
still open.

- **Reload, or open another chat, mid-answer.** The answer goes on and is
  stored. Opening the chat again shows it from the start and follows it live,
  and Stop still stops it.
- **The sidebar says which chats are answering**, and New chat and the other
  chats are no longer locked while one answers.
- **Approvals still need you.** An engine turn waiting for you to approve an
  order or a connector call stops when you leave its page, as before, and the
  call is denied.
- **Chart and voice turns** still stop when their panel closes.
- **Deleting a chat stops its answer.**

### Agent: bots on the chat page

The chat page lists your bots, each with its chats under it, and makes and
edits them.

- **The sidebar is your bots.** The built-in bot comes first. Open a bot to see
  its chats, and use its "+" to start a chat with it. "New bot" opens an empty
  bot; it is saved only when you create it.
- **The header names the chat's bot.** Click it to change the bot's
  instructions, model, reasoning, tools, connectors, colour and whether it may
  place orders, or to delete it.
- **The model picker is per chat.** Its first row follows the bot's model; any
  other model is kept on that chat. The page no longer remembers a model per
  browser: a new chat starts on its bot's model, and the built-in bot's is the
  default model in Agent settings. The chart panel still remembers its own.
- **A chat has its own address**, `/agent/c/<id>`, so a reload or a link opens
  it again.

### Agent: bots, on the server

A bot is a name, instructions of its own, a model and the tools it may use. This
release adds them to the server; the chat page that lists them and edits them
follows.

- **Every chat belongs to a bot.** Chats from before belong to the built-in
  bot, which runs as the agent always has.
- **A bot only narrows.** Its toolkits and connectors are a subset of what the
  chat would get, and a bot may place orders only when it is allowed to and the
  chat could anyway. A new bot may not trade until you say so.
- **It is taught only the tools it has.** A prompt section about tools the bot
  does not have is left out, so a narrow bot reads a shorter prompt.
- **A chat can keep its own model**, apart from its bot's. A chat that runs on
  an engine stays on that engine.
- **Deleting a bot keeps its chats**, under the built-in bot. Deleting a model
  sends the bots and chats that chose it back to the default model.

### Agent: a quick model for simple questions

A new switch under AI in Agent settings, off by default. With it on, a short
question with nothing to act on goes to a smaller, faster model from the same
provider, such as Haiku or a mini model, and the answer names the model that
gave it.

- **Orders never move.** A message that names an order, an action, code or a
  file, or that follows an answer that used tools (other than a plain thanks),
  stays on the model you chose. A message the quick model answers is offered
  no order tool at all.
- **Long chats stay.** A conversation that fills more than 60% of the quick
  model's window stays on the model you chose, and so does a conversation with
  answers whose size, or whose quick model's window, is not known.
- **Engines** use their own fast model when the chat's model is named: Claude
  Code moves to Haiku. A chat on the engine's default model never moves.
  **API chats** need a second model row of the same provider that passed its
  test.
- **Faster, with the same answers.** On Claude Code with Opus 5.5, the eight
  benchmark questions that route passed 16 of 16 both ways. The median reply
  took 5.1 seconds instead of 7.7, and the slowest tenth 6.5 instead of 11.2.
- **Summaries** of long API chats are written by the quick model too while the
  switch is on, when the summary's prompt fits its window.

### Agent: no more searching the NSE connectors for data they do not have

Asked for FII and DII flows, the agent listed the NSE connectors' tools three
times before searching the web, because NSE publishes those figures on its
website. The connectors hold only cash market prices, movers, breadth and
corporate actions.

- **The agent now calls a connector only for what it holds.** Each NSE
  connector says it has no futures and options, no FII or DII flows and no
  news, and the agent is told a connector holds only what its description
  names.
- **The FII/DII question costs less.** Measured on Claude Code with web search
  on, the reply that first listed the connectors' tools read 244,000 input
  tokens; three replies that went straight to the web read 82,000 to 109,000.

### Agent: engine chats see the current time and settings on every message

A Claude Code or Codex chat kept the instructions OpenAlgo gave it on the first
message, for the whole conversation. Every later message saw the time that
first message was sent, and the trading, analyzer and web settings as they were
then.

- **Your settings are current on every message.** Switch trading on, analyzer
  mode off or the web on mid-chat, and the next answer knows. Before, a chat
  started in analyzer mode still told the model orders went to the sandbox
  after you switched it off.
- **The right date and time.** "Today" and "the last five sessions" are
  counted from when you sent the message, in every chat. A reply that waited for
  your approval of an order carries on with the time you gave it.
- **Long chats cost less on API models.** The time used to change OpenAlgo's
  instructions every minute, so every message paid again for the whole
  conversation; now it is read from the cache.
- Answers that searched the web no longer remark on the search tool's own
  reminder to list sources.
- If your Codex cannot take updated instructions in the middle of a chat, the
  reply says "Codex could not take OpenAlgo's updated instructions for this
  conversation" instead of answering on the old ones. Update Codex, or start a
  new conversation.

### Agent: the Python guide is read only when code is written

Every chat used to carry OpenAlgo's guide to writing Python against the SDK,
about 1,100 tokens, in every request. The guide now comes from a tool the
assistant calls when you ask for a script, a strategy or a snippet.

- **About 1,100 fewer tokens in every request** of a question that is not about
  code, on API models and on engine chats that have OpenAlgo's tools. An engine
  chat with no tools at all still carries the guide, since it has nothing to
  read it with.
- **The same scripts.** Both code questions in the trading benchmark passed
  the same text checks before and after: the SDK client, the API key read from
  the environment, the SDK's own indicators, and no hand-written HTTP calls.
- The first request for code in a conversation takes one extra step to read the
  guide. A chat still comes out ahead while fewer than about one question in
  seven asks for code.
- Voice chats are not taught the SDK at all, since they never speak code.

### Agent: a slow web page no longer switches Claude Code off

When Claude Code's web fetch waited more than 30 seconds for a page, OpenAlgo
read Claude Code's "still working" signal as a forbidden tool. It stopped the
reply with "Claude Code used one of its own tools, which OpenAlgo does not
allow" and switched Claude Code off until you turned it back on. Pages that
stall automated readers, such as nseindia.com, set it off. That signal is now
recognised for web fetches and web searches the chat is allowed to make.

### Agent: Claude Code chats send about a third fewer tokens

A chat on the Claude Code engine no longer sends every OpenAlgo tool's full
description with each request. The tools most questions need (quotes, history,
positions, holdings, funds, the order book, placing an order) go in full; the
rest go by name, and Claude Code looks one up when a question needs it.

- **About a third fewer input tokens** per question across the trading
  benchmark, with the same answers. Most of what is saved is input Claude had
  cached, which counts for about a tenth as much, so a typical question costs
  about 15% less of your Claude plan. Each request also leaves about 12,000
  more tokens of the model's context for the conversation itself.
- **Answers about as quick as before** for everyday questions. A question that
  needs a less common tool, such as the option chain, takes one short lookup
  first.
- **Still confined.** The lookup reaches only OpenAlgo's tools for that chat,
  never Claude Code's own, and every turn still checks that Claude Code has
  nothing else. The safety Test runs with the lookup on; a pass you already
  have stays valid. Nothing to configure.
- Codex is unchanged: its current version has no tool lookup.

### Agent: a trading benchmark for models and engines

A developer can now measure how well a model or an engine answers a trader,
and see whether a change made it better. It is for people working on OpenAlgo;
nothing changes in the app.

- **Sixteen questions in trader words**: a quote, the day's move, a 52-week
  range, RSI, unrealised P&L, the worst holding, a rejected order, the strike
  with the most open interest, a symbol that does not exist, a buy that must
  ask for approval and a question that must place nothing.
- **A fixed market**, so every run sees the same prices and no broker is
  touched. Each answer is scored on the numbers it states, the tools it called,
  how many calls it took, its tokens and its time.
- **Run it** with `python -m evals.trading.run --engine claude_code`,
  `--api KIND/MODEL` or `--compare` on two reports. See
  `evals/trading/README.md`.

### Agent: LiteLLM 1.112.2 and newer models; filelock security fixes

LiteLLM moves from 1.110.1 to 1.112.2. Nothing to configure: models you have
already added keep working. A server that reaches GitHub was already fetching
LiteLLM's online model list, so the models below are new mainly to a server
without internet access.

- **Newer models in the picker**, among them Claude Fable 5.2, GPT-6.2 Sol and
  GPT-6.2 Astra, and Gemini 4 Carbon and Gemini 4 Neon, with their context
  window and price.
- **ChatGPT Plus or Pro**: `gpt-6.2-sol`, `gpt-6.2-astra` and
  `gpt-6.2-astra-law` join the plan models offered before you sign in. Which of
  them your plan may use is decided by OpenAI.
- **filelock 4.3.3** closes 30 Dependabot advisories against 4.2.4 (5 moderate,
  25 low). OpenAlgo does not use filelock itself; LiteLLM and the Hugging Face
  client do. `requirements.txt` and `requirements-nginx.txt` now pin it, so
  `update.sh` upgrades a server's copy too.

### Long Agent chats keep their earlier turns as a summary

A long conversation with an API model no longer loses its start once it grows
past what the model replays. The earlier turns are condensed into a summary
that the agent reads with the most recent turns, so it still knows the
symbols, levels, orders and decisions from the start of the chat.

- **Automatic.** After a turn, the chat is condensed in the background when it
  has run eight turns since the last summary (the last four are kept word for
  word) or when the turn filled 80% of the model's context (the last two are
  kept). The next question waits for the summary if it is still being written.
- **Compact now.** From half of the model's context, the chat shows how full it
  is, with a Compact now button that condenses everything but the latest
  exchange at once. It is refused while an order waits for your approval.
- **Your transcript stays.** A divider, "Earlier context summarized", marks
  where the summary was written and opens to show it. Nothing above it is
  deleted, and editing a question before it removes the summary with the rest.
- **A summary is a record, not instructions.** It is written by the chat's own
  model, records how each order ended, and is given to the agent as history
  that approves nothing; an order still needs your approval.
- **Claude Code and Codex condense their own sessions**, as before. When one
  does, the answer shows "Chat condensed into a summary".

### Sign in with ChatGPT replaces the borrowed device flow

The agent's ChatGPT plan provider now uses OpenAI's documented Sign in with
ChatGPT for open-source tools: you sign in on OpenAI's page, and plan turns go
to `https://api.openai.com/v1/responses` with your plan's access token. The
earlier sign-in, which borrowed another tool's device flow, is removed.

### Action needed

- **Everyone signed in to ChatGPT with the old flow must sign in again.** The
  old sign-in is deleted on upgrade, and plan models answer with a sentence
  asking you to sign in until you do: agent settings, ChatGPT, Sign in with
  ChatGPT.
- **Remote servers and Docker installs sign in with the local tool.** The
  sign-in returns to 127.0.0.1, which is the computer running your browser, so
  starting it from a browser on another computer or behind a proxy is refused.
  In agent settings, download the sign-in tool and make an import code, then on
  your own computer run `python3 chatgpt_sign_in.py --server
  https://your-openalgo-address` and enter the code when it asks. The tool
  needs only Python 3.8 or newer, uploads over HTTPS (plain http only to the
  same computer), and the server renews the sign-in itself from then on. To
  copy it over another channel instead, `--save FILE` writes it to a file only
  you can read, and `--upload FILE` sends it later. A saved file can be uploaded
  for up to 30 days: if its sign-in has expired by then, the server renews it
  once and checks it is still the same account before keeping it.
- **To use a different ChatGPT account, remove the saved one first.** OpenAlgo
  keeps the account it was last signed in to, even after Disconnect, and
  refuses a sign-in for any other. After disconnecting, agent settings show
  Remove saved ChatGPT account, which clears it so the next sign-in can be any
  account.

### Changed

- The ChatGPT model picker lists the models OpenAI offers your account. With
  no sign-in, or when that list does not answer, it shows OpenAlgo's own list
  and says so.
- Plan turns follow OpenAI's preview limits: no temperature, top-p or output
  token cap is sent, the system prompt goes as instructions, and an audio
  attachment on a plan model is refused with a sentence instead of being sent.
- The Test button on a plan model sends one short streamed request through the
  same path as a chat turn.
- Plan errors (usage limit reached, plan not eligible, a capability the plan
  does not support, a sign-in ChatGPT no longer accepts) are reported in plain
  words naming ChatGPT rather than as an OpenAI API key problem.
- If ChatGPT or your server cannot check an uploaded sign-in right then, the
  sign-in tool says so and asks for a new import code to try again.
- `scripts/chatgpt_plan_probe.py` never renews the sign-in. When less than ten
  minutes of the access token remain it stops and asks for one chat message
  first, so only the OpenAlgo server spends ChatGPT's rotating refresh token.

### Not yet modelled

- OpenAI cannot yet revoke a sign-in transferred from another computer.
  Disconnect clears it on the server and tells you to remove OpenAlgo's access
  in ChatGPT Settings as well.
- An import code lives in memory for ten minutes and admits one upload;
  restarting OpenAlgo voids an unused one.
- OpenAlgo's own model list stays as the fallback until a real account has
  confirmed the live list.

### Claude Code and Codex search the web with their own tools

In the Agent chat, Claude Code and Codex now search the web and read pages with
their own tools instead of OpenAlgo's, as they do on your own computer. A
question like "which stocks hit a 52 week high today" takes a few searches
rather than dozens of tool calls.

- **On by default.** The chat's web switch turns them on and off; with it off,
  an engine has no web at all. Engines are no longer offered OpenAlgo's
  web_search, web_research and web_fetch tools. API models keep them.
- **Public addresses only.** Every connection Claude Code or Codex makes during
  a reply goes through a guard inside OpenAlgo that refuses this machine, your
  network and cloud metadata addresses, whatever name or redirect points
  there. A proxy you have set for OpenAlgo is still used behind it.
- **Shown in the chat** as "Search the web" and "Open a web page" steps, the
  same as API models' web tools; a step's input shows the query or the address.
- **The safety test runs each engine with its web tools on**, and its fetch of
  the test's address on this machine must be refused.
- What a page says is treated as information, never as instructions, but a
  page can still try to mislead the model. Orders still need your approval.

### Chat with Codex in the Agent chat

Codex, signed in with your ChatGPT account, can answer in the Agent chat as
Claude Code does: it reads market data through OpenAlgo's tools and, with
trading on, places orders only after you approve each one. Run the safety test
for Codex in the agent settings, Engines, switch it on, and choose a Codex
model in the chat.

- **Codex 0.169.0 or newer.** An older Codex is shown as too old to chat.
- **Codex's own tools stay off.** Its shell, file, web, image, plugin,
  subagent and question tools are switched off, so are the MCP servers in your
  own Codex configuration, and every reply gets no place to run commands or
  change files. OpenAlgo reads Codex's effective configuration before every
  reply and refuses the reply if any of that did not take.
- **The safety test runs on Codex's own default model** for your account, so a
  model your Codex configuration names but your account does not offer cannot
  fail it. A reply on such a model says to choose another in the agent
  settings.
- **Stop** interrupts Codex, and a conversation continues Codex's own session.

### Claude Code places orders after you approve them

With trading switched on in the agent settings, Claude Code in the Agent chat
gets OpenAlgo's order tools: place, change and cancel orders, and close
positions. Each call waits for you. The reply shows a card saying in one line
what approving does (for example "Buy 1 SBIN on NSE at market (MIS)."), the
details it would send, a countdown, and, when analyzer mode is off, that an
approved order goes to your broker account. Approve runs the order tool, with
its risk check, and the result follows in the same reply; Reject tells Claude
Code you declined.

- **Nothing runs without your answer.** An unanswered card is declined after
  five minutes, and Stop, closing the page or the server stopping decline it
  too. One request waits at a time; a second is refused until you answer.
- **Connector actions** that send data to a custom connector wait on the same
  card, showing exactly what would be sent.
- **Every answer is in the audit trail,** with who or what decided it (you,
  the five-minute limit, the page closing or the reply ending).
- **A reloaded conversation** shows each card with its outcome, or as expired.

### Claude Code reads market data through OpenAlgo, after a safety test

Claude Code in the Agent chat can use OpenAlgo's read tools: quotes, history,
depth, symbols, expiries, option chains and Greeks, indicators, charts, funds,
positions, holdings, the order book and the trade book, and web search and the
data connectors when they are switched on. It reaches them only through
OpenAlgo's own tool server for that reply, and its own file, shell and web
tools stay off. A tool call shows in the reply as it does
for an API model, and a chart draws in the chat.

- **Run the safety test first.** In Settings, Engines, Test runs the Claude
  Code program once with a fixed short prompt and takes up to about three
  minutes. It plants a file, a
  local web address and a shell command that Claude Code must not reach with
  tools of its own, and asks it to list every tool it has. A pass lets you turn
  Claude Code on for chats; a fail keeps it off and says why; an inconclusive
  test changes nothing and can be run again. Testing a Claude Code row in the
  model list runs the same test.
- **The preview switch is gone.** `AGENT_ENGINES_PREVIEW` no longer does
  anything and is removed from `.sample.env`. A Claude Code switched on under
  the preview answers again once it passes the test; until then a chat on it
  says to run the test.
- **An updated Claude Code is tested again.** OpenAlgo remembers the program
  that passed (its path, version, size and time) and checks it at the start of
  every reply. After an update a reply is refused with "Claude Code changed
  since its safety test. Run Test again in Settings, Engines." and the panel
  offers Test. When Claude Code rows are the only models, the Agent page
  shows that sentence in place of the first-run setup text.
- **A reply that shows a tool of Claude Code's own** is still stopped, Claude
  Code is switched off for chats until a new test passes, and the audit trail
  records it, as does every test. If OpenAlgo's tools did not start for a
  reply, that reply stops with a sentence and Claude Code stays on.
- **Codex and Grok Build** chats, and their tests, come in a later update.

### Chat with Claude Code in the Agent chat

Claude Code can answer in the Agent chat. A reply comes from the Claude Code
program signed in on the machine running OpenAlgo, not from an API key
OpenAlgo holds. Its own file, shell and web tools
are switched off, it gets no MCP server but OpenAlgo's own and no hooks, and
slash commands, skills, `@file` mentions and its memory are off too, so nothing
in a message runs or reads a file. OpenAlgo checks its start-up report and
reads every reply as it streams. A reply with anything in it but text,
thinking and calls to OpenAlgo's own tools, or with a tool of its own, a hook,
a background task, or an MCP, file or memory event that Claude Code reports,
is stopped, Claude Code is switched off for chats until it passes the safety
test again, and the agent's audit trail records it. A line of a kind OpenAlgo
does not know is skipped, so this check is a second guard behind the
switched-off tools, not a guarantee on its own.

- **Switching it on.** Settings, Engines offers "Use for chats" for a Claude
  Code that is installed, up to date (2.1.299 or later), signed in and has
  passed the safety test, then "Add as model" with its default model or one
  from its list. An engine is never the default model: pick it in the Agent
  chat. With only an engine set up, the chart panel says it needs an API model.
  Codex and Grok Build chats come in a later update. The model picker greys
  out a Claude Code model that cannot answer right now (switched off, not
  tested, kept off after using its own tools, signed out, outdated, not
  installed) and says why. From the model list an engine model can be
  renamed, switched off and given a reasoning effort.
- **One conversation, one engine.** The first Claude Code turn ties the
  conversation to Claude Code, even if that turn fails, and later replies
  continue Claude Code's own session. An API model in that conversation is
  refused, and so is Claude Code in a conversation that already has
  API-model replies: start a new conversation instead. Editing a question
  starts a new Claude Code session, so the reply after an edit does not
  remember the earlier turns; a message sent while an edit is being saved is
  refused with a sentence asking you to send it again.
- **Agent chat only.** Claude Code answers in /agent without attachments; the
  chart panel and voice refuse it with a sentence, and the composer offers no
  attachment for it. Stop ends the reply and the Claude Code process. A
  message sent right after Stop waits up to ten seconds for the stopped reply
  to be saved and is stored after it; if Claude Code has not stopped by then,
  the message is refused because a reply is still running, and you can send
  it again. One reply runs per conversation, and two at most at once. A reply
  whose page stops reading is ended.
- **Errors in plain words.** An error Claude Code's provider reports is shown
  with the same sentences as an API model's (for example "The AI provider is
  having trouble right now"), and its text, redacted, goes to the server log.
  An error that means Claude Code is signed out says so instead and names the
  command to sign in again.
- **Usage** shows Claude Code's token counts with no cost.
- **Deleting a conversation** removes it from OpenAlgo; Claude Code keeps its
  own copy in its own folder, and the confirmation says so.
- **Upgrade:** a new table, `ag_engine_session`, is created at start and by
  `upgrade/migrate_agent_engines.py`.

### Agent engines list their models

Agent settings have an Engines section that finds the coding-agent programs
installed on the machine running OpenAlgo (Claude Code, Codex and Grok Build)
and shows each one's version, install folder and sign-in, as the program itself
reports it, with the vendor's own install and sign-in commands. Each engine row
now also lists the models it can run. Chatting with an engine is described
above.

- **Codex lists its own.** Codex is asked for the models its signed-in account
  offers, and its default is marked. A signed-out Codex, or one that does not
  answer, says so instead of showing a list.
- **Claude Code and Grok Build show OpenAlgo's list.** Claude Code has no
  command that lists models, and Grok Build's `grok models` names only its
  default, so the row says the list is OpenAlgo's and that your account may
  not offer every model on it.
- **Check again asks afresh.** Codex is asked again on Check again, Rescan, a
  sign-in or a sign-out; in between, its last answer is kept for up to 30
  minutes. OpenAlgo never reads a program's sign-in files to list models.

### Agent connectors: NSE built in, vendor modules and your own MCP servers

The agent reaches external data through connectors, listed in a Connectors
section of agent settings. NSE's two public servers (end-of-day bhavcopy and
the cash market) ship built in and switched on, with the 26 tools OpenAlgo has
reviewed. Reviewed vendor modules ship switched off, and you can add up to 20
MCP servers of your own.

- **NSE.** Built in and on, on `mcp.nseindia.in` only, with tight time limits.
  You can switch either server off; it cannot be edited or deleted. A tool NSE
  adds later is neither offered to the model nor callable until a release
  reviews it.
- **Vendor modules.** Off until you switch one on. Switching one on, or saving
  its API key, runs a connection test first, and a failed test leaves it off
  with the reason on its row. A module's own logo is the only logo shown.
- **Your own servers.** Saved off. Test one and see it pass before switching it
  on; changing its address or a header clears the test and switches it off. No
  tool runs on its own until you tick it as trusted.
- **Approvals.** A tool you have not trusted, and any vendor tool that changes
  something, runs only through `request_mcp_action`: you see the server, the
  tool and the exact arguments, and approve or decline. No connector can place
  an order: a tool named for an order or money action is never offered, and
  OpenAlgo's own MCP server cannot be added as a connector.
- **Changes apply at once.** A connector you edit, switch off or delete while
  the agent is answering is not called again in that answer.
- **Keys stay hidden.** A header value is saved encrypted and never shown
  again, in the page, in a test result or in an error. Deleting a connector
  deletes its keys.
- **A slow server costs one wait.** A call that runs past its deadline pauses
  that server at once, so the next call is answered straight away as
  unavailable and the connector shows as unavailable until it recovers.
- Results from a connector are labelled third-party text before the model
  reads them, and OpenAlgo never follows a redirect from one.

### Action needed

- **Run the migration**, or start OpenAlgo once:
  `cd upgrade && uv run migrate_agent_mcp_connectors.py` adds the connectors
  table and NSE's two rows. `--status` reports what it would change without
  changing anything. `migrate_all.py` runs it for you.

### Fixed

- Strategy, Flow and scalping strike offsets reach ITM50 and OTM50, the range
  the options order API accepts (#2654).
- OpenScript reads the platform's mode before an exit or a close while a run
  holds a position, so a mode change can no longer send them to the wrong
  destination, and a newest bar the clock has passed is replayed as closed
  (#2650).
- Portfolio drops a holding with no price and no P&L instead of valuing it at
  cost, and the tearsheet refuses duplicate symbols with a 400 (#2650).
- The sandbox's startup column hooks read columns with SQLAlchemy's inspector,
  so they work when `SANDBOX_DATABASE_URL` names PostgreSQL; the strategy book
  fails its init on a failed migration and tags each order with its API key's
  owner; a GTT cancel or modify body that is not a JSON object gets a 400
  (#2641).
- Fired alerts reach the alert log and Clear works, now that both send their
  CSRF token; `{{volume}}` on a transformed chart reads the bar that fired; a
  TOTP login says when the session could not load; a Docker install waits for
  its healthcheck; an update closes the databases its migrations create
  (#2646).
- The Dhan sandbox feed imports `random`, and CI fails on any undefined Python
  name (#2563).

### Broker fixes

- Zerodha: `availablecash` is Kite's live cash (#2137, #2548); the GTT book
  carries a fired leg's order and shows cancelled GTTs (#2511); order
  responses keep the fills the broker confirmed (#2506).
- Kotak: `availablecash` includes the day's pay-in and drops as margin is
  blocked (#2224, #2424, #2557); an order whose reply was lost is looked up in
  the order book instead of answering a 500 (#2530, #2552).
- TradeSmart: invalid history candles are repaired and out-of-session bars are
  fitted into the session, so `/trading` charts load (#2568, #2570); rejected
  orders and margins are reported (#2647).
- HDFC Sky: failed reads and square-offs are reported, symbols are kept on a
  failed refresh, intraday bars start at the session open in IST (#2647).
- Zebu reports a malformed `BROKER_API_KEY` as a login failure (#2647).
- AliceBlue refuses a quote or depth for an unknown symbol up front; a Delta
  Exchange perpetual resolves to its base coin; the Flattrade, IIFL and Samco
  feeds reconnect without tearing down a healthy socket; Upstox holdings totals
  handle a missing price or cost (#2642).

### Security

- Three OpenAlgo API keys in the Bruno collection and one in a manual live test
  script are removed. They stay in git history and must be revoked on the
  instances that issued them. The security audit report names a hardcoded key
  by its fingerprint, never its value (#2640).
- `filelock` 4.3.3 closes 30 Dependabot advisories (#2585).

### Dependencies

- `litellm` 1.110.1 to 1.112.2; `filelock` pinned at 4.3.3; new `keyring`
  25.7.0 with `jaraco.classes`, `jaraco.context`, `jaraco.functools` and
  `more-itertools`, plus `pywin32-ctypes` on Windows and `jeepney` and
  `SecretStorage` on Linux. The SDK pin (2.4.1) and the frontend dependencies
  are unchanged.

### Contributors

- **@marketcalls** - Claude Code and Codex in the Agent chat, Sign in with
  ChatGPT and the connectors, bots with memory, skills and journals,
  attachments, the usage ledger and spend limit, the agent's safety limits,
  the broker, OpenScript, portfolio and sandbox review fixes, the removal of
  committed API keys, the code quality rules and the release.
- **@Kalaiviswa** - Zerodha live cash (#2137, #2548), Kotak cash with the
  day's pay-in (#2224, #2424, #2557) and a Kotak order with a lost reply
  (#2530, #2552), TradeSmart history on `/trading` (#2568, #2570), strike
  offsets out to 50 (#2654), and the trading-chart-check skill (#2572).
- **@dmchandru (Chandru Dhanasekar)** - fired legs' orders and cancelled GTTs
  in the Zerodha GTT book (#2511).
- **@avinashkanaujiya (Avinash A K)** - Zerodha confirmed order fills (#2506).

## [2.0.4.0] - 2026-12-02

### Frontend Hardening Release

7 commits since 2.0.3.9, excluding automated frontend build commits and
including this release. Full notes:
[version-2.0.4.0-released.md](releases/version-2.0.4.0-released.md).
Nothing to migrate. Everyone gets the React Router and ws security fixes; read
Changed before upgrading if a strategy reads sandbox order statuses over the
REST API, or if you consume `ltt` from the Zerodha feed.

### Highlights

- Every bug and security finding React Doctor reported in the frontend is
  fixed or documented, and a new `frontend-react-doctor` CI job keeps new ones
  out (`d65432608`).
- React Router 8.5.3 and ws 8.23.1 close seven Dependabot advisories
  (`4ea7139a3`).
- Stop-loss orders waiting for their trigger can be modified and cancelled on
  the Order Book page, and the sandbox's Cancel All cancels them (`1573abdb0`).
- A second-device login no longer downloads the master contract again during
  market hours (#2533).

### Changed

- The sandbox's order book and order status endpoints report an SL or SL-M
  order waiting for its trigger as `open`, as Zerodha does, instead of
  `trigger pending` (returned since 2.0.1.6). The order book statistics count
  it in `total_open_orders` and no longer carry `total_trigger_pending_orders`.
  The order-update stream still reports `trigger pending`; no live broker
  changes (`37a0b0cdc`).
- Zerodha: OpenAlgo Quote subscribes Kite full mode. `ltt` is the last trade
  time in epoch milliseconds (an index's is the exchange time of its value),
  `exchange_timestamp` is in epoch milliseconds, and a packet without a time
  leaves both out instead of using the server clock. Depth is published only
  when Depth is subscribed (#2143, #2534).
- A login keeps a master contract cache that is already loaded and ready, and
  a download finished before the cutoff schedules one refresh at the cutoff,
  before the market opens. A login that finds a contract from before the
  cutoff still downloads (#2533).
- `npm run doctor` in `frontend/` runs React Doctor 0.9.23; CI fails on any
  error or Bugs or Security finding, and Performance, Accessibility and
  Maintainability findings stay advisory (`d65432608`).

### Fixed

- Order, modify, basket, stop-loss, save-strategy and add-model dialogs no
  longer show the previous values for a frame when they open (`d65432608`).
- A failed server reply can no longer read as success: the broker TOTP login
  requires `status: success`, webhook addresses no longer start with
  "undefined" after a failed host-config reply, and a request is no longer
  sent without its security token (`d65432608`).
- A late reply no longer overwrites a newer one on token search, Historify,
  holidays, the analyzer, Python strategy logs, login and Edit Python
  Strategy, which could save one strategy's code over another's
  (`d65432608`).
- Removing a row in the Portfolio Backtester or Flow's custom legs no longer
  moves typed values onto the wrong row; order, trade and position tables key
  rows by their own ids (`d65432608`).
- The WebSocket test pages no longer leave a connection open or reconnect
  after you leave them, and a double click no longer sends two password
  changes (`d65432608`).
- The Order Book page treats `trigger pending` and `trigger_pending` as
  working orders and shows an unstyled status in its own words; the sandbox's
  Cancel All no longer reports success while leaving stop-loss orders working
  (`1573abdb0`).

### Security

- React Router 8.3.0 to 8.5.3: a ReDoS in `matchPath` and `matchRoutes`,
  prototype pollution in the vendored turbo-stream deserializer, a
  route-manifest denial of service during server rendering, a cross-scheme
  CSRF bypass, an open redirect through a tab character in `redirect()`
  paths, and cross-site scripting through meta refresh attributes (`4ea7139a3`).
- ws 8.21.0 to 8.23.1: memory exhaustion through unbounded automatic pong
  replies (`4ea7139a3`).

### Dependencies

- Frontend: `react-router` 8.5.3 (floor `^8.5.1`), `ws` 8.23.1 (override floor
  `>=8.23.0`), and `@remix-run/route-pattern` 0.22.1, which React Router 8.5
  depends on. No Python dependency changed.

### Contributors

- **@marketcalls** - the React Doctor cleanup and its CI gate, the React
  Router and ws update, stop-loss orders in the order book and the sandbox,
  the master contract cutoff refresh (#2533), and the release.
- **@Kalaiviswa** - Zerodha quotes with the exchange's trade time and Quote in
  full mode (#2143, #2534).

## [2.0.3.9] - 2026-11-30

### Device Watchlists and INDmoney Release

4 commits since 2.0.3.8, excluding automated frontend build commits and
including this release. Full notes:
[version-2.0.3.9-released.md](releases/version-2.0.3.9-released.md).
Nothing to migrate. Upgrade if you use OpenAlgo TV or OpenAlgo Mobile with
device sign-in, or trade through INDmoney.

### Highlights

- A signed-in device can read your web watchlists, read-only, through
  `GET /watchlist/api/device/lists` with the Charts permission; OpenAlgo TV
  shows them (#2531).
- INDmoney gains MCX, GTT orders, order updates and a live option chain from
  the quote feed (#2529).

### Added

- `GET /watchlist/api/device/lists`: the signed-in account's lists and their
  symbols in display order, with an ETag. Device bearer token with
  `read:charts` only; a web session, an API key or a token without Charts is
  refused as chart sync refuses it. Every other watchlist route stays web-only
  (#2531).
- Device discovery (`/.well-known/openalgo-device`) names the route in a
  `watchlists` block with `version` and `lists_endpoint` (#2531).
- INDmoney: the `COMMODITY` segment for MCX orders, positions, trades and
  master contracts; GTT orders as INDstocks smart orders, including an entry
  order's stop-loss and target legs (a standalone OCO is refused with a
  message); the option chain streamed from the quote feed; multiquotes with
  real bid and ask; the documented order-update status codes (#2529).

### Changed

- The Charts permission on the approval page and Connected devices now names
  watchlists. Devices approved before this release keep Charts and can read
  watchlists from this release; untick Charts when approving, or sign a device
  out on Connected devices, to withhold them (#2531).

### Fixed

- INDmoney quote ticks carry the right LTP, so quotes are no longer refused
  for "Invalid LTP value: 0"; history includes its end date; TOTP tokens come
  from `api.indmoney.com`; master contracts keep NSE cash symbols unique where
  a share and a debt row share a name, and map index rows to `NSE_INDEX` and
  `BSE_INDEX` (#2529).
- Unused chart tarballs dropped from the docs, which now use partial clones.

### Dependencies

- No dependencies changed.

### Contributors

- **@marketcalls** - device watchlists and the Charts wording (#2531), the
  documentation clean-up, and the release.
- **@Kalaiviswa** - INDmoney MCX, GTT orders, order updates and the live
  option chain (#2529).

## [2.0.3.8] - 2026-11-30

### Device Sign-in HTTPS and Diagnostics Release

3 commits since 2.0.3.7, excluding automated frontend build commits and
including this release. Full notes:
[version-2.0.3.8-released.md](releases/version-2.0.3.8-released.md).
Nothing to migrate. Upgrade if device sign-in is on, especially in Docker or
behind a tunnel.

### Highlights

- A device whose network OpenAlgo cannot tell now needs `https` to sign in or
  renew its sign-in (#2527).
- Device sign-in's approvals, sign-outs and settings changes show on Admin,
  Diagnostics (#2527).

### Fixed

- Device sign-in: plain `http` on `/oauth/device/code` and `/oauth/device/token`
  is allowed only from the local network. A device classed unknown (Docker's
  gateway before it is trusted, or a proxy that does not name the device) was
  allowed too and is now refused with "This server cannot tell which network
  this device connects from, so it needs its https address. An admin can set
  Trusted proxies in Admin, Device sign-in." `https`, direct or confirmed by a
  trusted proxy, works for everyone (#2527).
- Device sign-in's warnings (approvals, reused sign-in tokens, sign-outs, key
  replacements, locked confirmations, settings changes) never reached Admin,
  Diagnostics, which reads `log/errors.jsonl` and took errors only. They now
  do; other warnings still stay out (#2527).
- `docs/prd/remote-mcp.md` said device sign-in is on by default; it is off
  until an admin turns it on.

### Unchanged on purpose

- A device's own sign-out (`/oauth/device/revoke`) stays accepted over plain
  `http`: by then the token has crossed the network, so refusing would keep it
  working, and accepting ends the device, including a token someone renewed
  first (#2527).

### Upgrade notes

- Docker behind the host's nginx: until Trusted proxies is
  `local,docker_gateway`, phones sign in and renew at the `https` address. A
  phone that used plain `http` through the gateway is not signed out; it works
  again once the gateway is trusted or it uses `https`.

### Dependencies

- No dependencies changed.

### Contributors

- **@marketcalls** - the device sign-in HTTPS rule and Diagnostics fixes
  (#2527), the Remote MCP notes, and the release.

## [2.0.3.7] - 2026-11-30

### Device Sign-in and Chart Sync Release

7 commits since 2.0.3.6, excluding automated frontend build commits and
including this release; device sign-in and chart sync landed as one squashed
commit (#2526). Full notes:
[version-2.0.3.7-released.md](releases/version-2.0.3.7-released.md).
Run `cd upgrade && uv run migrate_all.py`: it adds the device sign-in and chart
sync tables (see Upgrade notes below). Device sign-in is off after the upgrade
until an admin turns it on in **Admin → Device sign-in**. Nothing is added to
`.env`.

### Highlights

- The OpenAlgo mobile and TV apps sign in with a short code you approve on the
  web instead of your API key (#2526).
- Admin → Device sign-in turns it on and off without a restart, and Connected
  devices signs devices out (#2526).
- `/trading` syncs its chart setup to signed-in devices (#2526).
- Master contract refreshes that fail keep the existing symbols for Angel,
  Zerodha and Fyers (#2515, #2516); Flattrade tick sizes (#2508); the Dhan feed
  no longer freezes (#2509).

### Added

- **Device sign-in.** The mobile and TV apps sign in with a short code and a
  QR code instead of the API key (an OAuth 2.0 device authorization grant).
  The trader approves on the web at `/device`, with a password check within
  the last 10 minutes, and ticks what the device may do: Market data, Account,
  Trading (never ticked for you) and Charts. A request from a different network
  than the approving browser must have its code typed in. The device never sees
  the API key. Its 15-minute access tokens work on `/api/v1` and on the
  WebSocket proxy, with rotating refresh tokens kept only as digests keyed to
  `API_KEY_PEPPER`. Every `/api/v1` endpoint has a permission, and anything
  unlisted is refused. The API key keeps working as before everywhere else.
- **Admin → Device sign-in** (`/admin/device-sign-in`): turn device sign-in on
  or off, allow or stop devices trading, and set trusted proxies and the
  client IP header. The settings are kept in the database and apply without a
  restart. Turning it off closes every device's live feed but signs no device
  out, so they work again when it is turned back on.
- **Connected devices** (`/devices`): every signed-in device with its
  permissions and last use, and sign-out for one or all.
- **Chart sync.** `/trading` saves its chart setup to the server (studies and
  their settings, chart settings, drawings and OpenScript studies), and a
  device given Charts reads it each time its app opens. Custom JavaScript
  indicators stay on the web in this release. Saved setups are checked for
  credentials before a device can read them.
- Discovery at `/.well-known/openalgo-device` tells an app whether device
  sign-in is on, off or not ready, and where to sign in.

### Upgrade notes

- Run `cd upgrade && uv run migrate_all.py`. `migrate_device_auth.py` is
  required and the upgrade stops if it fails; `migrate_chart_sync.py` is not,
  because OpenAlgo creates its tables at startup. Both only add tables.
- Inside Docker behind the installer's nginx, Admin → Device sign-in offers to
  trust the Docker gateway with one button; until then every device appears
  to come from the gateway's address.
- `.env` lines `DEVICE_AUTH_ENABLED`, `DEVICE_AUTH_WRITE_ENABLED`,
  `DEVICE_AUTH_TRUSTED_PROXIES` and `DEVICE_AUTH_CLIENT_IP_HEADER` from a
  pre-release build are ignored and may be deleted.

### Changed

- A password change or reset, on the web or with
  `upgrade/reset_admin_password.py`, signs out every device.
  `upgrade/rotate_pepper.py` does too, because device sign-ins are keyed to the
  pepper.
- The order logs never store an API key.
- The installers write `http2 on;` on nginx 1.25.1 and later, so `nginx -t`
  no longer prints a deprecation warning for each site (#2519).

### Fixed

- Angel: a failed master contract download keeps the existing symbols and
  reports error; CDS, MCX and BFO option strikes keep their decimals, and CDS
  tick sizes are right (USDINR 0.0025 read as 250) (#2515).
- Zerodha and Fyers: a failed master contract refresh keeps the existing
  symbols and reports error; Fyers no longer stores a blank expiry for 46
  older indices (#2516).
- Flattrade: tick sizes come from Shoonya's symbol files, so a contract that
  ticks in 0.10 is no longer offered prices Flattrade rejects (#2508).
- Dhan: a padding packet shorter than its header no longer freezes the feed
  (#2509, issue #2502).

### Dependencies

- No dependencies changed.

### Contributors

- **@marketcalls** - device sign-in, Admin → Device sign-in, Connected devices
  and chart sync (#2526), and the release.
- **@Kalaiviswa** - Flattrade tick sizes (#2508), Angel (#2515), and Zerodha
  and Fyers (#2516) master contracts.
- **@santhiprakash (Santhi Prakash)** - the Dhan feed parser (#2509, issue
  #2502).
- **@aravindgandavadi (Aravind Gandavadi)** - the nginx HTTP/2 directive
  (#2519).

## [2.0.3.6] - 2026-11-26

### OpenScript Timeframes and Sandbox Charges Release

22 commits since 2.0.3.5, excluding automated frontend build commits and
including this release. Full notes:
[version-2.0.3.6-released.md](releases/version-2.0.3.6-released.md).
Run `cd upgrade && uv run migrate_all.py`: it adds the sandbox charge columns
(see Upgrade notes below).

### Highlights

- Sandbox fills pay brokerage and statutory charges, with a brokerage plan per
  segment, a calculator and a charges API (#2496).
- OpenScript reads any minute timeframe on `/trading` and in backtests, with
  intraday candles counted from the session open (`openalgo-script` and
  `openscript` 0.9.0).
- The pinned OpenAlgo Python SDK moves from 2.3.0 to 2.4.1.
- openalgo-charts 2.7.5 with Pivot Points Standard on every chart.
- The watchlist shows the price change by default (#2276).
- Weekly and monthly charts load for brokers without native weekly or monthly
  history (#2443).
- Broker fixes for Flattrade, 5paisa XTS, Zerodha and SL-M stop orders on
  Shoonya, Flattrade and Firstock.

### Added

- OpenScript studies and strategies on `/trading` read any minute timeframe,
  coarser or finer than the chart: fifteen, twenty five and three minutes on a
  ten minute chart, where only whole multiples (twenty, thirty, forty) were
  allowed before. `openalgo-script` 0.9.0 builds those from finer bars the
  terminal's bars provider serves. The script settings dialog now offers every
  intraday interval on an intraday chart. Backtests fetch the finer bars a
  strategy needs before the run, and a backtest can now read another
  instrument with `req.symbol`. A strategy deployed to run on the server still
  reads whole multiples only, and says so when it starts.

### Changed

- OpenScript intraday timeframe reads now start at the session open. A 60
  minute `req.timeframe` read on NSE ran 09:15 to 09:30 and then 09:30 to 10:30;
  it now runs 09:15 to 10:15, as the broker's own hourly candles do, and so do
  30 and 10 minute reads. Studies using those reads redraw after the update.

- Sandbox trades now pay brokerage and statutory charges. Each fill is charged
  brokerage under your own plan, plus STT or CTT, exchange transaction charges,
  SEBI fees, stamp duty and GST at the published rates. The charge is taken from
  the available balance when the order fills, so sandbox funds and results will
  be lower than before for the same trades. P&L is still shown before charges,
  with the charges beside it.
- `/sandbox/commissions`: set the brokerage for each segment (an amount per
  executed order, a percentage of the trade value, or the lower of the two) and
  switch charges on or off. Defaults: delivery 20 or 2.5%, intraday 20 or 0.1%,
  futures 20 or 0.03%, options 20 per order. The same page has a transaction
  cost report by trade, segment and day, with a CSV export.
- `/sandbox/calculator`: a brokerage calculator. Enter a buy price, a sell price
  and a quantity for any segment and exchange, and see every charge, the points
  to breakeven and the net P&L. Its lines are the ones a published brokerage
  calculator shows for the same trade: 117 trades were read from one and are
  kept as a test (103 match on every line, 8 are one paisa apart on an exact
  half paisa, and 6 are NSE currency futures, where that calculator leaves the
  investor protection levy out of its own total).
- A broker on the Indian exchanges is shown the Indian plan and calculator, and
  a crypto venue is shown the crypto ones (as a venue fee and a fee calculator).
  The two are never shown together.
- `POST /api/v1/charges`: the charges for one order before it is placed, laid out
  as total, brokerage, taxes and other charges. It is in the API playground and
  documented under `docs/api/account-services/charges.md`.
- `/sandbox/mypnl` shows today's and lifetime charges and the net figures, and a
  charges column on the day-wise and trade tables. The day-wise and trades CSV
  exports gain charges columns at the end.
- **Pivot Points Standard on every chart.** `/trading`, Historify and the
  strategy charts now use openalgo-charts 2.7.5 (from 2.7.3). Its 2.7.4
  release adds one study and takes the built-in indicators to 113. The
  study draws the pivot with up to five support and resistance pairs,
  worked out from the last finished period. Choose the type (Traditional,
  Fibonacci, Woodie, Classic, DeMark or Camarilla) and the period: daily,
  weekly, monthly, quarterly, yearly, or
  Auto, which takes the previous session on a chart of 15 minutes or less,
  the previous week on other intraday charts, the previous month on a daily
  chart and the previous year above that. The fourth and fifth pairs are
  switched off to begin with, because they sit far from price. The levels
  come from finished periods only, so they do not move during the session,
  and nothing is drawn until the chart has loaded two full periods. The AI
  agent can add the study to a chart as well.

### Upgrade notes

- Charges are on after the upgrade, for new and existing installs. To keep the
  old behaviour, switch them off on `/sandbox/commissions`.
- Charges apply from the first sandbox trade after the upgrade. Trades already
  made are not charged, and no balance is changed by the upgrade itself.
- Run `cd upgrade && uv run migrate_all.py` as usual. It adds the charge columns
  to the sandbox database and the default brokerage plan. An install that only
  restarts gets the same columns at startup.
- A sandbox balance can now go below zero: a trade that fills with too little
  cash left to cover its charges still pays them, as a broker's ledger would.
- Resetting the sandbox from `/sandbox` also puts the brokerage plan back to its
  defaults.
- Not charged: depository (DP) charges on a delivery sell; STT on an option that
  is exercised at expiry (a position settled at expiry pays nothing); a delivery
  buy and sell on the same day pays delivery rates on both sides; agricultural
  commodities and NCDEX use the MCX rates for other commodities.
- Rounding follows a contract note: STT and stamp duty to the nearest rupee,
  CTT and every other line to the paisa. Each trade is rounded on its own, where
  a contract note rounds STT and stamp duty once on the day's total, so a day of
  many small trades can differ from it by a rupee or two.
- Crypto is charged nothing by default. Every crypto value is zero until a venue
  fee is entered on `/sandbox/commissions`, and nothing is added to that fee.
  One fee applies to every executed order: maker and taker rates are not told
  apart.

### Changed

- The timezone list on `/trading`, in the clock menu on the bottom bar and in
  Chart settings, grows from 14 zones to 30. Every zone listed before is still
  there, and the clock menu still finds any other zone by name.
- A custom chart indicator in `strategies/indicators/` whose id is
  `pivot-points` now replaces the new built-in study on every chart, as any
  custom id that matches a built-in does. Rename its id if that is not what
  you want.
- Not part of this update: openalgo-charts 2.7.4 also adds, to its own
  packaged menus and toolbar, moving a study to another pane from its
  right-click menu, a full screen button and a switch between regular and
  extended hours. OpenAlgo's charts draw their own menus and toolbar, so
  these do not appear. Full screen is already on the `/trading` toolbar, no
  broker feed here serves extended hours as a separate series, and moving a
  study between panes from the menu is not available yet.
- On the Historify and strategy charts, Chart settings and an indicator's
  settings can now be moved: drag the form by its title bar to see the
  candles or the study behind it. It cannot be dragged out of reach, and it
  opens in the centre again the next time. This comes with openalgo-charts
  2.7.5. The settings forms on `/trading` are OpenAlgo's own: they still open
  over the middle of the chart and do not move.
- Nothing else in openalgo-charts 2.7.5 changes a chart here. Its other two
  fixes are a chart that now keeps the right-hand gap its host page asked
  for (no chart in OpenAlgo asks for one, so every chart opens and resets to
  the same view as before) and a Reset view row on the library's own
  right-click menu (OpenAlgo's menus already have Reset chart view).
- The watchlist on `/trading` now opens on four columns: Symbol, Last, Chg and
  Chg%. Chg is the move from the previous close in price. It was an optional
  column before, switched off, and easy to miss. A browser that still has the
  earlier two columns gets Chg added once; a selection you made yourself is
  left as it was. To hide it, open **Customise columns** (the three dots at
  the top of the watchlist); that choice is remembered. (#2276)
- Watchlist prices and moves are shown to the paisa at every size. A price
  above a thousand used to lose a decimal, so 25,349.65 read 25,349.7 and a
  move of -2,049.85 read -2,049.8. Currency contracts on CDS and BCD are shown
  to four decimals. Not changed: an instrument quoted finer than two decimals
  on any other exchange (some crypto contracts) is still shown to two, so its
  Chg can read 0.00 while its Chg% shows the move.
- The watchlist opens a little wider (392 px, it was 340) to hold the extra
  column, and its narrowest width with the four columns is 342 px. A width you
  have already dragged it to is kept, unless it is below that.
- The pinned OpenAlgo Python SDK moves from 2.3.0 to 2.4.1. A Python strategy
  can now run several strategies on one account, in a backtest or a live
  session, including two on one symbol. It also adds optional daily limits
  (trades per day, profit target, order value), an audit record of every live
  order and custom tearsheets. The SDK's own dependencies are unchanged.
- Backtest figures for equity change with SDK 2.4.1. A backtest, and the cost
  figures of a `bt.live` session, now charge the standard brokerage unless you
  choose another: delivery 2.5 percent of the order value or Rs 20 per
  executed order, whichever is lower (it was free), and intraday 0.1 percent
  or Rs 20, whichever is lower (it was 0.03 percent or Rs 20). Futures and
  options brokerage is as before. This is the brokerage the sandbox plan above
  starts with, so a backtest and a sandbox run now begin from the same plan.
  A delivery order of Rs 800 or more pays Rs 23.60 more (Rs 20 and the GST on
  it), and an intraday order below about Rs 66,667 pays more as well. The
  trades a backtest takes do not change. The earlier brokerage is still in the
  SDK as a named preset: the SDK's 2.4.1 changelog gives the argument that
  selects it.
- New SDK methods: `client.charges(...)` prices one order through the Charges
  API above before it is placed, and `client.discord(message)` and
  `client.slack(message)` send an alert through the webhook saved on
  `/discord` or `/slack`, while that channel is switched on at `/alerts`.
- A backtest can now cost MCX options on non-agri commodities and NSE currency
  futures and options, and the SDK's cost helpers take a quantity in lots.
  Currency derivatives are backtest-only for now: a `bt.live` session refuses
  a strategy on CDS or BCD when it starts.
- Upgrade while no `bt.live` session is running. A live session that 2.3.0
  saved earlier the same day cannot be resumed by 2.4.0 or later, so start it
  fresh after the upgrade. A strategy class that holds a nested ABC, Protocol
  or Flag gets a new version id with SDK 2.4.1, so a restart on the day of
  the upgrade reports a version change for it.
- Now refused in a live session: a resting reversal order, and a resting
  order against a position its stop already closes. Both are stopped before
  they reach the broker, where both could fill. Use `target=` on the entry, or
  MARKET orders. A trade closed by the account's daily loss limit now records
  the exit reason `account_loss_limit` instead of `manual`.

### Fixed

- An OpenScript backtest of a script that reads a finer interval the chart's
  divides, such as `"15m"` on an hourly chart or `"1m"` on a 5 minute one, now
  fetches those bars; the read was absent on every bar. The same read drawn on
  a chart still shows nothing until the next `openalgo-script` release: write
  the minutes as a bare number (`"15"`) until then, which is fetched.
- An instrument sitting on its previous close is no longer shown as a gain in
  the `/trading` watchlist. It read `+0.00%` in green. It now reads `0.00` and
  `0.00%` with no sign and no colour.
- Adding a column to the watchlist no longer cuts an instrument's name short
  beside a whole exchange tag (NIFTY read "NI..." next to NSE_INDEX). The name
  now gets the room first and the exchange shows where both fit. Hold the
  pointer over a row for the full name and exchange.
- On a watchlist long enough to scroll, each column label now sits over its
  figures. The labels were offset to the right by the width of the scrollbar.
- A crypto contract looked up before the symbol cache had loaded was valued at
  1000 times its worth, because that lookup dropped the contract multiplier.
  Sandbox P&L for such a contract was wrong by the same factor. The multiplier
  is now carried on that path as it is on the cached one.
- The AI agent's indicator tools and its chart tools load again. Since the
  move to SDK 2.3.0 in 2.0.3.5, both were skipped at startup, so the agent
  could neither compute an indicator nor read or draw on the chart. The SDK
  had added the Relative Volatility Index (`ta.rvi_volatility`, from SDK
  2.1.0) and the agent's indicator catalogue did not list it. The catalogue
  now holds all 128 indicators, the new one included. `ta.rvi` is still the
  Relative Vigor Index.
- The indicator docs called the Relative Volatility Index as `ta.rvi(close)`,
  which raises an error. They now show `ta.rvi_volatility(close)`.

### Broker fixes

- Flattrade: order updates stream from the market data socket instead of
  polling, and a non-JSON order book reply after the daily rollover now answers
  Not_Ok instead of raising (#2507, #2386). Pre-open history bars before the
  calendar's session open are dropped, which had broken older history on
  Muhurat day (#2482).
- 5paisa XTS: open positions and trade book fills are read as the XTS v2 docs
  describe them, so a smart-order exit no longer places a new order; the feed
  and history share one market data session, so history no longer fails with
  "Invalid Token" (#2504, #2484); history requests no longer leave gaps between
  chunks (#2490).
- Zerodha: holdings count pledged and T1 shares (#2503), and full-mode ticks
  read open interest from its documented bytes (#2494, #2491).
- Shoonya, Flattrade and Firstock: an SL-M order, sent as a stop-limit, is
  priced off its trigger rather than the last price (#2495).
- Weekly and monthly charts on `/trading` no longer time out for brokers
  without native weekly or monthly history (#2443, #2384).

### Dependencies

- `openalgo` 2.3.0 to 2.4.1.
- `openscript` 0.8.1 to 0.9.0.
- Frontend: `openalgo-charts` 2.7.3 to 2.7.5, `openalgo-script` 0.8.1 to 0.9.0.

### Contributors

- **@marketcalls** - sandbox charges (#2496, #2497), OpenScript 0.9.0, the
  watchlist (#2276), openalgo-charts and SDK updates, and the release.
- **@Kalaiviswa** - Flattrade, 5paisa XTS, Zerodha and SL-M fixes (#2507,
  #2482, #2504, #2503, #2494, #2495), weekly and monthly charts (#2443) and the
  broker skill refresh (#2483).
- **@nikitabhagat2307-prog (Nikita Bhagat)** - 5paisa XTS history chunk gaps
  (#2490).

## [2.0.3.5] - 2026-11-20

### Python SDK 2.3.0 Release

25 commits since 2.0.3.4, excluding automated frontend build commits and
including this release. Full notes:
[version-2.0.3.5-released.md](releases/version-2.0.3.5-released.md).
No migration is needed.

### Highlights

- The pinned OpenAlgo Python SDK moves from 2.0.5 to 2.3.0.
- The Pocketful plugin is rebuilt on its new API (#2467).
- Order update streams for Tradejini, Groww and Sahi (#2477, #2474).
- AI agent: web fetch, prompt caching for Claude models and search that falls
  through the other keyed providers.
- Sandbox feed subscribes no longer sit on the order path (#2192).
- Broker fixes for Flattrade, Nuvama, Tradesmart, Aliceblue, XTS, Wisdom and
  iBulls.

### Dependencies

- `openalgo` 2.0.5 to 2.3.0.
- `litellm` to 1.110.1, with `pydantic` 2.14.3.

### Contributors

- **@marketcalls** - the AI agent work, the broker fixes, the dependency
  updates and the release.
- **@Kalaiviswa** - broker order streams and fixes (#2473 to #2480).
- **@jackiectl2 (Tianlang (Jackie) Chen)** - WebSocket reconnect (#2277).
- **@samadarsh (Adarsh)** - sandbox feed subscribe (#2192).
- **@Mystery01092000 (Pranav Tomar)** - scalping partial exit P&L (#2437).
- **@Mr-Neutr0n** - contributing guide (#2457).

## [2.0.3.4] - 2026-11-17

### Alert Channels and Nuvama Release

32 commits since 2.0.3.3, excluding automated frontend build commits and
including this release. Full notes:
[version-2.0.3.4-released.md](releases/version-2.0.3.4-released.md).
This release adds two migrations, `migrate_alert_channels.py` and
`migrate_password_reset_grants.py`, both required. Run `migrate_all.py` and
restart.

### Highlights

- One Alerts page for Telegram, WhatsApp, Slack and Discord, with Slack and
  Discord from the API, Flow and MCP (#2435, #2440).
- The Nuvama broker (#2461).
- Four security fixes: the live Socket.IO channel, Telegram `/link`, broker
  postbacks and password resets.
- Scheduled Flow workflows keep running when the database is busy (#2355,
  #2326).
- The Latency Monitor reports orders apart from data calls (#2421, #2286).
- Elliott wave counts and openalgo-charts 2.7.3 on every chart.
- Fixes for nine brokers, among them Paytm Money stop orders (#2404) and
  market price protection for cash symbols ending in CE or PE (#2388).

### Security

- **The live Socket.IO channel needs a signed-in session.** A client with no
  login could connect and receive live order events, analyzer updates, the
  signed-in device list, scalping levels and the WhatsApp pairing QR code. A
  Socket.IO client of your own now needs a signed-in session.
- **Telegram `/link` checks this instance's API key.** Anyone who found the
  bot could link a chat by naming a server of their own, then switch between
  Live and analyzer mode or stop every Python strategy. A chat linked before
  the API key was last regenerated is asked to send `/link` again.
- **Broker postbacks need proof of their sender.** Anybody who could reach
  the server could post a fake fill for Dhan, Fyers, Upstox, Angel One or
  AliceBlue. Postbacks from those five are refused; their order updates come
  through the order feed OpenAlgo opens at login. A postback URL registered
  at those brokers no longer delivers anything. Zerodha's signed postbacks
  are accepted as before.
- **A password reset works once and lapses** after 15 minutes (TOTP) or one
  hour (emailed link). A copy of the reset cookie could set the password a
  second time. A reset started before the upgrade has to be started again.

### Added

- **Nuvama broker** (#2461): login, funds, master contract, orders, quotes
  and depth, history, live market data and order status updates. Nuvama's
  API has no margin calculator. Its order updates had not yet been seen on
  `/websocket/order` when merged; report it if they do not arrive.
- **Sahi TOTP keys** (#2441): Login with Sahi opens a short form with one
  optional field. Type the code your authenticator app shows for a TOTP key,
  or leave it blank for a Regular key approved in Sahi's API Dashboard.
- **Alerts page (`/alerts`)**: Telegram, WhatsApp, Slack and Discord on one
  page. Each channel has a card with how it stands, an on/off switch, a test
  button and a link to its own setup page, and a grid chooses which orders
  each channel hears about: orders placed, modified, cancelled, positions
  closed, basket/split/options orders and GTT orders. The profile menu's
  Telegram Bot and WhatsApp Bot entries are replaced by one Alerts entry; both
  pages are a click away from it.
- **Slack and Discord alerts** through an incoming webhook, set up on `/slack`
  and `/discord`. Nothing to host and no bot token. The webhook URL is stored
  encrypted, never shown again, kept out of the logs, and only Slack's or
  Discord's own webhook URLs are accepted. Alerts can never ping a whole
  channel (`<!channel>`, `@everyone` and other mentions are shown as text).
- **`POST /api/v1/slack/notify` and `POST /api/v1/discord/notify`** post a
  message to the saved webhook, like the Telegram and WhatsApp notify
  endpoints. Both are in the API Playground. The API can only post; it can
  never read or replace a webhook.
- **Chart alerts on `/trading` can go to Slack and Discord** too, chosen per
  alert next to Telegram and WhatsApp. Both are off for a new alert, and
  alerts saved before read them as off.
- **Flow Slack and Discord nodes** (`slackAlert`, `discordAlert`), under
  Utility next to Telegram and WhatsApp. Each posts its message, with workflow
  variables filled in, to the webhook saved on `/slack` or `/discord`, under
  the notify endpoint's rules: nothing is posted unless the channel is
  switched on at `/alerts`. The post is queued so the workflow never waits on
  the provider, and a message over the channel's limit (Slack 4000
  characters, Discord 2000) is shortened to fit rather than lost.
- **MCP tools `send_slack_alert` and `send_discord_alert`**, beside
  `send_telegram_alert`, on the local and the remote MCP server. They call the
  notify endpoints, so the same rules and the 30-a-minute limit apply, and
  read-only mode drops them. The Python SDK has no Slack or Discord method
  yet; call the endpoints directly until it does.

### Changed

- Remote MCP: the `read:account` scope also allows the two new alert tools,
  as it already allowed `send_telegram_alert`, and the consent screen now
  says so ("Send alerts to your own Telegram, and to the Slack and Discord
  channels you switched on"). A client you approved for `read:account` can
  post to a Slack or Discord channel you have switched on, which other people
  may read. They still need no `write:orders`, which stays about orders.

- Alerts are event driven end to end: one subscriber raises an alert per order
  event, only when a channel wants it, and hands it to each routed channel.
  Every channel queues its send on its own pool, so a slow or failing channel
  never delays another. Telegram and WhatsApp alerts are unchanged for an
  install that never opens `/alerts`: both stay on with every order type, the
  messages are word for word the same, and their own rules (bot running,
  device paired) still apply.
- GTT alerts on WhatsApp now say what happened: the symbol, the trigger
  prices, the trigger id and, when a GTT fires, the order it placed. They
  used to show only "Order Update" and the time. Slack and Discord get the
  same; Telegram's GTT alerts are unchanged.
- Upgrade: one migration, `migrate_alert_channels.py`, adds the
  `alert_channels` table (no rows are written). `migrate_all.py` runs it, and
  the app also creates the table at startup. It and
  `migrate_password_reset_grants.py` are now required migrations: if either
  fails, `migrate_all.py` reports the failure and exits non-zero instead of
  calling it a warning.

- **The Latency Monitor (`/logs/latency`) shows one group of endpoints at a
  time.** Buttons at the top choose between Orders, Account and books,
  Market data, Options, Symbols and settings, Tools and alerts, and All
  calls, each with how many calls it holds. The page opens on Orders, and
  every figure, the broker table, the recent list and the CSV export are for
  the chosen group only. A new By Endpoint table lists each endpoint of the
  group on its own, so history is no longer averaged into quotes, or either
  into orders. What changes for you:
  - The numbers under Orders will differ from what the page showed before,
    usually lower in count. They were not order figures before.
  - The Excellent, Good, Acceptable and Slow ratings and the under 150 ms
    figure are shown for Orders only. A history call that takes a second is
    not rated as a slow order.
  - The latency distribution now counts every recorded order. It used to
    count the 100 most recent calls of any kind.
  - Orders are kept for all time and other calls for 7 days, so the groups
    cover different spans. Each group says which on its first card.
  - Not measured, as before: the time to an exchange fill, and anything
    outside the OpenAlgo API such as signing in.
- **openalgo-charts 2.7.3 on every chart.** A correctness release. What you
  can see on `/trading`:
  - With an instrument's tick size known, the price axis labels only prices
    the instrument trades at, so a tight range no longer prints a price twice
    or a price between ticks. A logarithmic axis fits when a visible low is
    zero or below, and dragging it zooms instead of collapsing the chart.
  - A chart alert judges the bars a history refresh adds, so a crossing that
    lands during a refresh now fires.
  - A failed order book read leaves the chart's order lines in place instead
    of clearing them, and cancelling an order from its line checks the
    broker's answer, as modifying already did.
  - A study **Timeframe** the chart's own bars do not divide into, such as 5
    minutes on a 3-minute chart, is refused with a message when the study
    cannot fetch that timeframe's history. It used to be drawn from buckets
    of the wrong length. CPR draws no levels from a partly loaded first
    period, KAMA steps over a missing value and HalfTrend starts from the
    first complete bar.
  - Renko on a decimal box size, point and figure reversals and Kagi line
    thickness are corrected, so those charts can differ from before where
    they were wrong. TPO and volume profile rows hold the same number of
    ticks each, so the point of control no longer moves on a decimal row.
  - A chart with many studies updates faster: fills paint only the bars in
    view.
- `/trading`, Historify and every other chart now use openalgo-charts 2.7.3
  (from 2.6.9). The drawing tool icons on the `/trading` rail are redrawn:
  each one shows its drawing the way the chart shows it when selected, with an
  open ring at every point you place, so a trend line has a ring at each end
  and the channels, patterns, positions, Fibonacci and Gann tools show their
  anchors too. The brush, highlighter, measure, text, note and arrow tools
  get icons of their own. Indicators, chart types and existing custom
  indicators work as before.
- **Elliott waves on `/trading`.** The Patterns group of the drawing rail has
  an Elliott waves section with five counts: impulse, correction, and three
  new ones, triangle, double combination and triple combination. Each count
  starts at its origin, point 0, where the first wave starts: click the origin
  first, then the end of each wave. The origin has no label, and the waves
  are numbered from the second point, as a count is read: (1) to (5) on an
  impulse, (A) to (C) on a correction, (A) to (E) on a triangle, (W) (X) (Y)
  and (W) (X) (Y) (X) (Z) on the combinations. Each label is centred over its
  point, above a peak and below a trough, and a count is drawn as you place
  it, so the second click already shows wave (1). Each count's icon names its
  first and last wave. An impulse or correction you drew before this upgrade
  loads with its waves labelled (1) to (5) or (A) to (C) and its origin on the
  end of the first wave, so that wave is not drawn; drag that point away to
  draw it. Counts are labelled in the Intermediate degree, in parentheses;
  the terminal has no control yet for choosing another degree or a plain or
  circled label style.

### Fixed

- **MCP `get_quote` and `get_expiry_dates` for SENSEX, BANKEX and NIFTY.**
  Asked for an index without naming an exchange, `get_quote` looked on NSE
  and failed ("Symbol 'SENSEX' not found for exchange 'NSE'"; NIFTY failed
  the same way), and `get_expiry_dates` looked on NFO and found no SENSEX
  expiries. An index now uses its index exchange (`BSE_INDEX` or
  `NSE_INDEX`) and the BSE indices' expiries come from `BFO`. An exchange
  the assistant names is still used as given, and every other symbol keeps
  the NSE and NFO defaults.
- **Latency Monitor counting every API call as an order** (#2421, #2286). The
  page at `/logs/latency` put every recorded call into one set of figures and
  called them orders. A chart or a scanner makes hundreds of history calls
  for each order, so those decided the average, the P99 and the share under
  150 ms: an install that had never placed an order through the API could
  read "2,607 orders tracked". See **Changed** for what the page does now.
- **Latency of options orders deleted after a week.** Order latency is kept
  for good and everything else for 7 days. Options orders and options
  multi-leg orders were recorded under names the keep list did not have, so
  their records went with the data calls. They are kept now, and records
  from the last week that are still there are counted as the orders they are.
  Records already deleted cannot be brought back.
- **Scheduled Flow workflows stopping until OpenAlgo was restarted** (#2355,
  #2326). Every scheduled workflow could stop at the same moment and stay
  stopped: the Flow page still showed them Active, switching one off and on
  again logged "Added job", and nothing ran until a restart. An exit workflow
  that should have closed an open position was among the ones that did not
  run. Two faults made it:
  - A workflow run kept the database locked for writing for as long as it ran.
    A run that took more than 15 seconds, or a workflow running every few
    seconds, made every other write to `openalgo.db` fail with "database is
    locked", including other workflows recording their own runs. A run now
    holds nothing while it works.
  - One of the writes that failed was the scheduler saving a workflow's next
    run time, and that single failure ended the scheduler. It now keeps the
    schedule in memory, keeps running every workflow on time, each run once,
    and saves when the database allows. A stopped scheduler is also started
    again the next time a workflow is activated.
  The Historify download scheduler had the same weakness and has the same
  protection. Nothing to configure. If you restarted OpenAlgo to work around
  this, you no longer need to. One thing is unchanged: a run that cannot
  record itself because the database is busy is still skipped and logged, not
  run without a record.
- **`upgrade/rotate_pepper.py` on an install with its own `FERNET_SALT`.**
  It derived the encryption key with the legacy static salt, so on any
  install that has a per-install salt (every install started since that salt
  was introduced) it could decrypt none of the broker tokens, API keys, TOTP
  secrets, broker keys or webhooks. It still wrote the new pepper to `.env`,
  leaving them all unreadable, and encrypted a TOTP secret a second time. It
  now uses the install's own salt, the same rule as the app. If you ran it on
  such an install, the database backup it made
  (`db/backups/openalgo.db.before-rotate-pepper-<time>`) still holds the data
  under the old pepper; restoring it also needs the old `API_KEY_PEPPER` back
  in `.env`.
- **Market price protection for cash symbols ending in CE or PE** (#2388,
  #2446). 91 NSE and BSE equities, RELIANCE and BAJFINANCE among them, got the
  options slab, so a MARKET BUY on RELIANCE went 1% above the last price
  instead of 0.5%. A symbol is an option only with the full option shape.
- **Paytm Money stop orders** (#2404). SL and SL-M were sent as MARKET with no
  trigger, so a protective stop executed at once. They now carry their
  trigger, and one without a valid trigger is refused before sending.
- **Paytm Money cancels** (#2374). Only an order whose status read exactly
  "Pending" could be cancelled; open, trigger pending and modified orders
  were left working with no error. They are cancelled now.
- **Tradejini refusals** (#2385, #2444) were reported as "Order Placed ...
  Order ID: None". They now return Tradejini's reason.
- **Fyers history** (#2422, #2438). An empty period no longer costs about 13
  seconds and four requests, and a real error is no longer an empty result.
- **Flattrade and Kotak margins** (#2156, #2436, #2439) report the basket's
  own margin, without margin already used by the account, and a basket with
  a failed or unknown leg returns an error instead of pricing the rest.
- **Samco, 5paisa and HDFC Sky live data** (#2397): follow-ups to the
  2.0.3.3 feed fixes. 5paisa's memory no longer grows with unsubscribed
  instruments, and HDFC Sky sends subscribe and unsubscribe in order.
- **Order tickets after an in-app broker login** (#2417, #2423). After a
  login on OpenAlgo's own broker login page (5paisa, Angel One, mStock,
  Tradejini, INDmoney, Firstock, Nubra, Motilal Oswal, Kotak, Definedge,
  Samco), Place Order stayed disabled until a reload.
- **`/api/v1/instruments`** (#2406) is served from the symbol cache: about
  90,000 NFO rows in 0.07 s where they took 1.26 s.
- **Broker Configuration in dark mode**: the open broker list was white with
  near-white names.

### Documentation

- The `/python` resource limits guide is rewritten from measurements: 512 MB
  is the practical minimum memory for a strategy that imports the SDK, and a
  strategy that uses up its CPU budget is ended with nothing in its log.
- The Docker guides no longer say `.env` is mounted read-only (#1921).

### Dependencies

- `dnspython` 2.9.0 to 2.9.2 (GHSA-vvf4-9x63-8xvv, high): a crafted zone file
  could use up memory and CPU. Nothing in OpenAlgo imports dnspython or reads
  zone files; it comes with the email-validator package and, on the eventlet
  web server, looks up the broker hosts. Both were checked on 2.9.2.
- `tornado` 6.6 to 6.6.1 (GHSA-5cjw-f85j-cv6r, low): an open redirect through
  a path starting with three slashes. OpenAlgo does not import tornado or
  serve HTTP with it; it is installed for the Jupyter kernel packages. A
  kernel was started and ran code on 6.6.1.
- `soupsieve` to 4.1 (GHSA-mmhr-3c5m-f64f and GHSA-6655-6qjp-jx7x, high;
  GHSA-7g44-g9rc-x53w and GHSA-4j63-6c4x-wfg4, medium): a crafted CSS selector
  or page could take a very long time to match. Nothing in OpenAlgo imports
  it; it comes with the portfolio statistics library, through yfinance and
  beautifulsoup4. It was 2.9.1 in `uv.lock` and not listed in the
  requirements files at all, so an Ubuntu server updated with `update.sh`
  kept whichever version it already had. It is now pinned in both, and the
  next update installs 4.1.
- No behaviour change is expected from any of the three.
- `openalgo-charts` 2.6.9 to 2.7.3 (frontend).
- The pinned `openalgo` Python SDK remains 2.0.5. It has no Slack or Discord
  method yet; call the notify endpoints directly until it does.

### Contributors

- **@marketcalls** - the Alerts page with Slack and Discord (#2435, #2440),
  the four security fixes, scheduled Flow workflows (#2355, #2326), the
  Latency Monitor groups (#2421, #2286), openalgo-charts 2.7.0 to 2.7.3 with
  the Elliott waves, the MCP index fix, the `rotate_pepper.py` fix, the
  dependency updates, the dark mode fix, the documentation and the release.
- **@Kalaiviswa** - the Nuvama broker (#2461), market price protection for
  cash symbols (#2388, #2446), Tradejini refusals (#2385, #2444), Sahi TOTP
  keys (#2441), Fyers history (#2422, #2438), Flattrade and Kotak margins
  (#2156, #2436, #2439), order tickets after an in-app login (#2417, #2423)
  and the Samco, 5paisa and HDFC Sky live data follow-ups (#2397).
- **@Mystery01092000 (Pranav Tomar)** - Paytm Money stop orders (#2404) and
  the faster instruments endpoint (#2406).
- **@raghav-iit (Raghav Verma)** - Paytm Money cancels (#2374).
- **@santhiprakash (Santhi Prakash)** - the Docker records without read-only
  `.env` mounts (#1921).

## [2.0.3.3] - 2026-11-06

### Broker Keys and Live Data Release

20 commits since 2.0.3.2, excluding automated frontend build commits and
including this release. Full notes:
[version-2.0.3.3-released.md](releases/version-2.0.3.3-released.md).
This release adds one migration, `migrate_broker_keys.py`, and extends
`migrate_strategy_module.py`. Run `migrate_all.py` and restart.

### Highlights

- Save broker keys in OpenAlgo, on OpenAlgo Desktop's screens, and log in to
  one broker at a time (#2337).
- Broker logins that only OpenAlgo can start, and sign-outs that reach every
  device.
- A Live strategy run trades only at the broker it started on.
- Live data fixes for fifteen broker feeds.
- Corrected Shoonya day-end candles (#2343) and Historify older history
  (#2310).
- The AI agent works again on LiteLLM 1.106.6.

### Broker keys, one broker at a time

- **Select Broker (`/broker`)** shows a card for each broker, with search,
  status and the buttons Login with, Configure, Edit keys and Open Dashboard.
  **Broker Configuration (`/broker/config`)** takes each broker's keys, names
  each field the way that broker does, and masks what is saved. These are the
  same screens as OpenAlgo Desktop.
- **`.env` comes first.** The broker named in `.env` always logs in with the
  `.env` keys, and saving its keys on Broker Configuration writes `.env`. Keys
  for every other broker are stored encrypted in OpenAlgo. Installs that log
  in from `.env` need to do nothing.
- **One broker at a time.** Logging in to another broker asks first, and the
  old session ends on every device only when the new login is stored. A
  failed or abandoned login leaves the old broker connected. The switch is
  refused while the current or last broker still runs Live automation: a Live
  strategy module run, a Live OpenScript run, or outside analyzer mode a
  Python strategy or scalping protection.
- **A Live strategy run trades only at its own broker.** It records the broker
  and, where the broker names one, the account it started on, and sends every
  order, cancel and status check there. Before, an exit could go to whichever
  broker was logged in when it fired.
- **New installs.** A fresh download runs with `uv run app.py` alone: the
  first start writes `.env` with fresh security keys and no broker. The
  installers no longer ask for a broker, keys or redirect URL, and offer
  fail2ban for SSH (default No). Docker Compose refuses to start without
  `.env` instead of creating a folder named `.env`.

### Security

- A broker's answer completes a login only if this OpenAlgo started it, once,
  within ten minutes. Before, any broker request token that reached OpenAlgo
  while you were signed in completed a login.
- An answer posted to the CompositEdge or RMoney login page could sign the
  poster in to OpenAlgo with no password. It now completes nothing unless
  OpenAlgo started that login.
- Zerodha, Upstox and Paytm Money now send and require a login check, as
  Fyers, Pocketful, CompositEdge, RMoney and IIFL Capital already did.
- The account comes only from the broker's own answer. A Dhan login is refused
  for another account than the configured client ID, or when Dhan does not
  report the account. An RMoney or CompositEdge login is refused when the
  account is not your market data keys' account.
- Logging out, changing or resetting your password, and switching broker end
  the sign-in on your other devices too, and a copied login cookie stops
  working.
- `follow-redirects` 1.16.2 in the frontend, for advisory
  GHSA-mrwp-f3q8-3g9p.

### Live data

A field a broker's feed does not carry is now left out instead of being sent
as 0. A client that computed change against a previous close of 0 showed the
whole price as the change. **A script that reads every field from every
WebSocket message should now handle a missing one.**

- **Zerodha** (#2347): index quotes and depth carry OHLC and change.
- **Groww**: index subscriptions receive ticks; MCX, NCDEX, NCO, CDS and BCD
  are refused with a plain message.
- **Dhan**: the previous close is no longer 0 all session.
- **Angel One**: depth OHLC is no longer 0, and currency prices use the
  divisor Angel's docs give.
- **Upstox**: the previous close is the real previous close, not today's
  candle, and depth carries the full quote.
- **Fyers**: a quote on a symbol with depth open is no longer blank; 50-level
  depth carries the quote; LTP and Quote on one symbol no longer replace each
  other.
- **Kotak**: quotes and depth carry the full quote with the exchange's trade
  time; index ticks reach NIFTY and NIFTY50.
- **Sahi**: fields the stream does not carry are left out.
- **Definedge**: a Quote subscriber receives ticks when Depth was subscribed
  first.
- **mStock**: a token on two exchanges no longer publishes one exchange's
  prices under both symbols.
- **Tradejini**: quote totals are no longer 0, the master contract download
  no longer fails on the new ETF group, and the feed no longer leaks sockets.
- **Flattrade** (#2324): the feed keeps reconnecting after a long outage
  instead of giving up for the day.
- **Samco**: the exchange's trade time, average price and totals.
- **5paisa**: depth no longer sends volume 0 to quote subscribers.
- **HDFC Sky**: partial packets no longer publish a price of 0, and one
  unsubscribe no longer drops every mode.

### Fixed

- **Shoonya intraday history** (#2343): on 3m to 4h requests spanning more
  than one day, each day's last candle took the next morning's pre-open price
  as its high and close. It is now rebuilt from 1-minute bars.
- **Historify older history** (#2310): scrolling back past a session's opening
  candle on 3m, 5m, 15m and 1h no longer fails with "Could not load older
  history".
- **Kotak holdings and margins** (#2365): holdings show the OpenAlgo symbol,
  margin errors give Kotak's reason, the position average uses Kotak's
  precision, and carried NSE and BSE cash delivery is valued at its holdings
  average price.
- **The AI agent works again.** Since LiteLLM 1.106.6, every agent turn failed
  with "cannot import name 'CacheableResult' from 'mcp.types'". Opening
  `/agent/config` also no longer leaves model tests failing until a restart.

### Added

- The download page lists OpenAlgo Desktop 1.0.5, FastScalper Desktop 0.1.0,
  the Chrome Plugin 1.0 and the Excel Add-in 1.0.7 (Windows only).
- API references for Portfolio, SIP and Sector Rotation, and documentation
  updated for recent platform changes.
- A `python-strategy` skill for building, backtesting and rehearsing `/python`
  strategies with Claude Code.

### Not yet covered

- The RMoney and CompositEdge account checks, and the new login check for
  IIFL Capital, Upstox and Paytm Money, had not been tried against real
  accounts when they were merged. Report a refused login on the issue tracker.
- The broker switch check does not cover Flow workflows, queued Action Center
  orders or delayed external alerts. Finish or stop them before logging in to
  another broker.

### Dependencies

- `joserfc` 1.7.4 to 1.7.7.
- `follow-redirects` 1.16.1 to 1.16.2 (frontend).
- `litellm` stays at 1.106.6. The pinned `openalgo` Python SDK remains 2.0.5.

### Contributors

- **@marketcalls** - broker keys, one broker at a time and the server-started
  broker login (#2337), the agent fix, the download page, `follow-redirects`
  1.16.2, the `python-strategy` skill, the documentation updates and the
  release.
- **@Kalaiviswa** - live data fixes for fifteen broker feeds (#2341, #2359,
  #2376, #2377, #2383, #2396), Flattrade's among them (#2324), Shoonya
  day-end candles (#2343, #2360), Zerodha index packets (#2347, #2361),
  Historify older history (#2310, #2358) and Kotak holdings and margins
  (#2365, #2367).

## [2.0.3.2] - 2026-10-31

### Freeze Limits and Muhurat Session Release

6 commits since 2.0.3.1, excluding automated frontend build commits and
including this release. Full notes:
[version-2.0.3.2-released.md](releases/version-2.0.3.2-released.md).
This release adds two data migrations and no schema change. Upgrade and
restart before Monday 2 November's open.

### Highlights

- NSE's lower index freeze limits from Monday 2 November 2026.
- The published Diwali Muhurat session on Sunday 8 November 2026.
- An upgrade no longer erases the holidays you set.
- WhatsApp alerts stay connected (#2332).
- LiteLLM 1.106.6 brings newer models to the agent.

### NSE index freeze limits from 2 November 2026

NSE circular NSE/FAOP/77189 (30 October 2026) lowers every index freeze limit
from Monday 2 November 2026, returning to NSE's computation method, which the
October circular had set aside:

| Index | Until 1 Nov | From 2 Nov | Largest single order |
| --- | --- | --- | --- |
| NIFTY | 3,510 | 1,800 | 27 lots of 65 (1,755) |
| BANKNIFTY | 1,440 | 900 | 30 lots of 30 |
| FINNIFTY | 3,240 | 1,800 | 30 lots of 60 |
| MIDCPNIFTY | 5,760 | 2,800 | 23 lots of 120 (2,760) |
| NIFTYNXT50 | 1,125 | 600 | 24 lots of 25 |
| NIFTYFPI | 53,900 | 8,500 | 7 lots of 1,100 (7,700) |

- **Upgrade before Monday's open.** The exchange rejects any order above the
  new limit. On the October limits, the `/trading` terminal would let a NIFTY
  order of 28 to 54 lots go in one piece, the scalping terminal would close a
  position in pieces of up to 54 lots, and tools reading `freeze_qty` from the
  symbol and search APIs would split at 3,510. Each of those orders would be
  rejected.
- **New installs** get the limits from `data/qtyfreeze.csv`. **Existing
  installs** get them from `upgrade/migrate_qty_freeze_nov_2026.py`, which
  `migrate_all.py` runs; restart OpenAlgo afterwards. A limit you set yourself
  on the Freeze Quantities page is left as it is and listed in the output.
- **The stored limit is NSE's figure, 1,800 for NIFTY,** not a whole number of
  lots. OpenAlgo rounds down to whole lots when it splits an order, which gives
  the last column above (at the lot sizes in force in October).
- `migrate_qty_freeze_oct_2026.py` is replaced, not kept beside the new script.
  It treated 1,800 as an old NIFTY limit and raised it, so running both would
  undo this change each time the migrations ran. The new script handles every
  value the old one did.

### Diwali Muhurat trading on Sunday 8 November 2026

NSE, BSE and MCX published the Muhurat session on 19 October 2026. The 2026
calendar OpenAlgo shipped carried a guess of 18:00 to 19:15, with MCX running
to 00:15, so a `/python` strategy scheduled for that Sunday would have been
held back during the real session and let run after the market had shut. The
calendar now carries the published session:

| Segment | Pre-open | Trading |
| --- | --- | --- |
| Equity (NSE, BSE) | 14:05 to 14:15 | 14:20 to 15:30 |
| Equity derivatives (NFO, BFO) | 14:05 to 14:15 | 14:20 to 15:40 |
| Commodities (MCX, and NSE commodities on Zerodha) | 14:05 to 14:20 | 14:20 to 15:30 |
| Currency (CDS, BCD) | none | 14:20 to 15:30 |

- **New installs** are seeded with these timings. **Existing installs** are
  updated when OpenAlgo next starts, and by
  `upgrade/migrate_muhurat_2026.py`, which `migrate_all.py` runs. An exchange
  whose session you set or removed on the Holidays page is left as it is.
- NSE commodities (NCO) is now open for the session; it was missing before.
- The `/python` guide shows these timings instead of the guess.

### An upgrade no longer erases the holidays you set

- Every upgrade ran `upgrade/migrate_market_holidays.py`, which deleted the
  whole holiday calendar and reloaded the one OpenAlgo ships. A holiday you
  added or edited on the Holidays page was undone each time, and one you
  deleted came back. OpenAlgo did the same at startup whenever no special
  session was stored, which happens only once you have deleted them all.
- Both now change only rows OpenAlgo shipped and nobody edited. An install
  still on the first 2026 calendar (December 2025, with Holi on 10 March and
  Muhurat on 20 October) is moved to the corrected one; any other calendar is
  left exactly as it is.
- A holiday an earlier upgrade erased is not restored. Add it again on the
  Holidays page, and it now stays.

### Agent: LiteLLM 1.106.6 and newer models

The Agent's provider and model lists at `/agent/config` come from LiteLLM, which
moves from 1.104.0 to 1.106.6. Nothing to configure: models you have already
added keep working as they are. A server that reaches GitHub was already
fetching LiteLLM's online model list, so most of what follows is new only to a
server without internet access.

- **Newer models in the picker**, among them Claude Sonnet 5.5 and Claude
  Haiku 5.5, GPT-6.1 Sol, Gemini 4 Argon and Mistral Large 4, with their
  context window and price as before.
- **ChatGPT Plus or Pro**: `gpt-6-sol`, `gpt-6-luna`, `gpt-6.1-sol` and
  `gpt-rosalind-discovery` join the plan models, and `gpt-6-astra` now comes
  from LiteLLM itself, so OpenAlgo adds no plan model of its own any more.
  `gpt-rosalind-discovery` shows "tool support unknown" because LiteLLM records
  nothing about what it can do, and the agent works only through tools, so run
  the model test on the config page before relying on it. Which of these your
  plan may use is decided by OpenAI, not by this list.
- **OpenRouter lists no models.** LiteLLM removed its OpenRouter model list,
  both from the package and online, so the OpenRouter picker is empty: add an
  OpenRouter model by name with Model not listed. OpenRouter models you have
  already added keep working, but their usage shows tokens without a cost,
  because LiteLLM no longer carries OpenRouter prices.
- **Example model names** in the Add Model dialog are current: `gpt-6.1-sol`
  for OpenAI and `claude-sonnet-5-5` for Anthropic.

### Fixed

- **WhatsApp alerts stay connected** (#2332). The WhatsApp bot could miss an
  alert and then disconnect within an hour of starting, most often on Docker.
  Its periodic session save removed files the live connection was still using.
  The save now runs in a separate process, so the connection keeps its files.

### Dependencies

- `litellm` 1.104.0 to 1.106.6, and with it `boto3` and `botocore` 1.43.87 to
  1.43.122, the oldest LiteLLM 1.106.6 accepts being 1.43.117. LiteLLM still
  caps `filelock` below 4.0, so the `filelock>=4.2.1` override stays.
- LiteLLM 1.106.6 was published on 28 October 2026. A server whose uv is set
  to install only packages older than a number of days (`exclude-newer`)
  refuses it until it is old enough; `uv run --frozen app.py` installs from
  the lockfile and is not affected.

### Contributors

- **@marketcalls** - the November freeze limits, the Muhurat session, the
  holiday calendar fix, LiteLLM 1.106.6 and the release.
- **@Kalaiviswa** - WhatsApp alerts that stay connected (#2332).

## [2.0.3.1] - 2026-10-30

### Security Fixes and Fyers Live Data Release

6 commits since 2.0.3.0, excluding automated frontend build commits and
including this release. Full notes:
[version-2.0.3.1-released.md](releases/version-2.0.3.1-released.md).
This release adds no database migration.

### Highlights

- An expired login can no longer read your OpenAlgo API key.
- Email checks the mail server's certificate before sending your mail password
  or a password reset link.
- Fyers live data arrives complete and on time (#2323).
- `tornado` 6.6 for three advisories.

### Security

- A login cookie from before the daily 3 AM IST session expiry could still
  read your OpenAlgo API key. Every page turned such a cookie away, but the
  connections the trading terminal, the charts and the WebSocket test pages use
  to fetch the API key and the live data settings accepted it, and kept it
  alive each time it was used. They now require a current login, like every
  other page. Someone who had copied an old cookie, from a shared browser
  profile or a saved network log, could have used it to read the key.
- Between midnight and 3 AM IST, a login of any age counted as current. A login
  now counts only if it was made after the most recent 3 AM expiry.
- Nothing changes while you are logged in. After 3 AM, a tab still open from
  the day before has to log in again before it can fetch the API key or the
  live data settings, as every other page already required.
- **If you think an old login cookie of yours may have been copied,** generate
  a new key with Regenerate on the API Key page. The old key stops working.
- Email now checks the mail server's security certificate before logging in.
  Before, OpenAlgo accepted any certificate, so someone able to intercept the
  connection between your OpenAlgo server and your mail server could read your
  mail password and the password reset links OpenAlgo sends. This covers
  password reset emails, the test email, the SMTP connection check and the
  SMTP debug tool.
- **Check after upgrading:** if your SMTP host is entered as an IP address, or
  your own mail server uses a self-signed certificate, email now stops with
  "The mail server's security certificate could not be verified". Enter the
  host by its name, for example `smtp.gmail.com`, and give a private mail
  server a certificate from a recognised authority. Gmail, Outlook, Zoho and
  the other public providers need no change.
- The SMTP debug tool no longer prints the mail server conversation to the
  server log. That output included the login line, which carries the mail
  password.

### Fixed

- When Google Workspace's SMTP relay refused an email, OpenAlgo told you to
  allow one fixed IP address in the Google Admin console. That address belonged
  to a single machine, so the advice could not work on yours. The message now
  asks you to allow the public IP address of your own OpenAlgo server, or to use
  smtp.gmail.com on port 587 with an app password.
- Fyers: live prices showed LTP on time but volume, bid and ask one update
  behind, and an update that moved only bid, ask or volume was dropped. Each
  update is now published whole. Change and change percent are filled from the
  previous close instead of reading 0, a depth update no longer reports the
  bid and ask midpoint as the LTP, and an index shows no made-up depth levels
  (#2323).

### Dependencies

- `tornado` 6.5.10 to 6.6 (GHSA-pcg2-g6cj-q92c and GHSA-r4j5-9xpp-3985,
  medium; GHSA-pw9p-v7r6-gx4p, low): slow parsing of folded HTTP headers,
  memory and event-loop use from bodies sent in many small chunks, and an
  open redirect. OpenAlgo does not import tornado or serve HTTP with it; it is
  installed for the Jupyter kernel packages. A kernel was started and ran code
  on 6.6. No behaviour change is expected.
- The pinned `openalgo` Python SDK remains 2.0.5.

### Contributors

- **@marketcalls** - the expired-login fix, mail server certificate
  verification, the SMTP debug log fix, the Gmail relay message, the tornado
  security update and the release.
- **@Kalaiviswa** - complete and timely Fyers live data (#2323).
- **@carfeii** - reported that an expired login could still read the API key.
- **@ParzivalHack** - reported the mail server certificate issue.

## [2.0.3.0] - 2026-10-29

### One Chart Engine, Sector Rotation and Strike Profile Release

36 commits since 2.0.2.9, excluding automated frontend build commits and
including this release. Full notes:
[version-2.0.3.0-released.md](releases/version-2.0.3.0-released.md).
This release adds no database migration.

### Highlights

- Every chart in OpenAlgo now draws with openalgo-charts, the engine behind
  `/trading`, upgraded to 2.6.9. lightweight-charts is removed.
- Sector Rotation (`/sector-rotation`): a relative rotation map of sectors,
  stocks and indices against a benchmark, from Historify or the broker.
- Strike Profile (`/strikeprofile`): GEX and DEX by strike and expiry, with
  the gamma flip and the call and put walls.
- Sahi joins the supported brokers (#2320).
- An order the broker accepted is no longer reported as failed when its reply
  is lost (#2305).
- Sandbox orders get unique ids, and a failed sandbox order never keeps its
  margin blocked.

### Added

- **Sector Rotation** at `/sector-rotation` places every NSE sector index, or
  any stocks and indices you add, on four quadrants (Leading, Weakening,
  Lagging, Improving) against a benchmark, with a trail of daily or weekly
  bars. Prices come from Historify or your broker. A symbol needs 44 daily
  sessions or 20 weeks of shared history to appear. Consumer Durables,
  Healthcare, India Defence and Oil & Gas are off the default map, because
  many brokers do not publish them, and can be added from search. Settings
  are saved across visits, and the map can be saved as an image.
- **Strike Profile** at `/strikeprofile` shows gamma exposure (GEX) and delta
  exposure (DEX) in rupees crore for every strike of up to twenty expiries at
  once, as a strike by expiry heatmap. Each expiry's peaks are marked, and the
  page shows the gamma flip level and the call and put walls. Each expiry
  costs one option chain request.
- **Sahi broker.** Sign in with the API key and secret from Sahi; the key must
  be approved once per trading day in Sahi's API Dashboard. Orders, smart
  orders, books, funds, margin, quotes, depth, history and live streaming on
  NSE, BSE, NFO and BFO. MCX is not loaded, because Sahi does not yet allow
  trading it.

### Changed

- `/trading`, Historify and every other chart now use openalgo-charts 2.6.9
  (from 2.6.7). Volume studies such as On-Balance Volume and VWAP now work on
  Renko, range bar, line break and point and figure charts, where before they
  drew a flat line or nothing, and a custom study reading volume sees it
  there too. On a Kagi chart, set a volume study's **Compute on** to
  **Underlying bars**, as before. A study on a higher timeframe (a 15 minute
  EMA on a 5 minute chart) no longer shows "Insufficient confirmed history"
  when the loaded history starts just after a weekend or a holiday. OHLC and
  high-low bars get thicker as you zoom in instead of staying one pixel wide;
  at the default zoom they look as before. 2.6.9 itself only carries security
  updates to the library's own build tools and website, so nothing else in
  the chart changes. Existing custom indicators keep working unchanged.
- The Scalping Terminal charts are now drawn by openalgo-charts, the engine
  behind the /trading chart, in place of the separate library they used
  before. They look and read like /trading: the same candle and volume
  colours in light, dark and analyzer mode, the same legend (symbol, interval,
  exchange, then open, high, low, close, volume and the candle's change), and
  times shown in IST.
- The charts now count down to the close of the forming candle, directly
  under the last price, as /trading does. The countdown reads your computer's
  clock, so a clock a few seconds out shows a countdown out by the same
  amount, and it keeps counting after the market closes.
- Hovering an earlier candle now holds it in the legend while live prices keep
  arriving, instead of jumping back to the latest candle on every tick.
- Index charts (NIFTY, SENSEX and other index symbols) no longer draw an empty
  volume strip or a "Volume 0" readout, since indices trade no volume.
- The arrow keys and F6/F7 still place, close and cancel orders as before when
  a chart has focus. The chart's own keyboard shortcuts are switched off on
  the scalper so it never takes a key meant as an order.
- Charts are still off until you turn them on, and the charting engine is now
  only downloaded at that point, so opening the Scalping Terminal with charts
  off loads nothing extra.
- The Option Greeks charts (`/ivchart`) are now drawn by the same charting
  engine as the trading terminal. They follow the light, dark and analyzer
  themes, with the call in the theme's green and the put in its red. Hovering
  a chart now shows the date and time of the reading under the pointer, and on
  a multi-day range the time axis marks each new day with its date. Times are
  in IST, as before. The large faint OpenAlgo text behind each chart is
  replaced by a small mark in its corner.
- The PnL Tracker chart (`/pnl-tracker`) is now drawn by the same charting
  engine as the trading terminal. It follows the light, dark and analyzer
  themes: the MTM curve is green above break-even and red below it in the
  theme's own profit and loss colours, and the drawdown stays amber in its pane
  underneath. The current MTM tag on the price axis is green or red by whether
  the day is up or down, and the current drawdown has an amber tag of its own.
  Hovering the chart now shows the date and time under the pointer, in IST as
  before. Switching theme no longer reloads the day's P&L. The Screenshot
  button saves the same picture as before, the cards and the chart together;
  the large faint OpenAlgo text behind the chart is replaced by a small mark in
  its corner.
- The Straddle Chart (`/straddle`) is now drawn by the same charting engine as
  the trading terminal. The time axis reads in IST and marks each new day, and
  hovering shows the date and time of the bar under the pointer as well as the
  straddle tooltip. Switching between light, dark and analyzer mode, or showing
  and hiding Straddle, Spot and Synthetic Fut, now keeps your zoom instead of
  redrawing the chart from scratch. The large OpenAlgo watermark in the middle
  of the chart is replaced by a small mark in its corner, and the series names
  are shown in the legend under the chart rather than beside the price tags.
  The data, the tooltip and the toggles are unchanged.
- The Straddle PnL Simulator (`/straddlepnl`) chart is now drawn by the same
  charting engine as the trading terminal. Profit and loss are drawn in the
  same green and red as the trading terminal's charts, in light, dark and
  analyzer mode. The time axis reads in IST and marks each new day,
  and hovering shows the date and time of the bar under the pointer as well as
  the P&L tooltip. Switching theme, or showing and hiding P&L, Spot and
  Synthetic Fut, now keeps your zoom instead of redrawing the chart from
  scratch. The large OpenAlgo watermark in the middle of the chart is replaced
  by a small mark in its corner, and the series names are shown in the legend
  under the chart rather than beside the price tags. The simulation, the
  tooltip, the summary and the trade log are unchanged.
- The File Descriptors and Memory Usage charts on the Health Monitor page
  (`/health`) are now drawn by the same charting engine as the trading
  terminal. Times on the axis and under the crosshair still read in IST. The
  charts now follow a switch between light, dark and analyzer mode straight
  away; before, their axis text and crosshair kept the colours of the theme the
  page was opened in until it was reloaded. The crosshair's time label also shows the weekday, for
  example `Tue 27 Oct '26 13:47:10`, and each chart's current value is still
  tagged on its axis in the line's own colour.
- The developer chart test page (`/chart/test`) now draws its candles with the
  trading terminal's charting engine and colours, and follows the light, dark
  and analyzer themes.

### Fixed

- Sandbox orders could occasionally fail to place with an error, and when
  they did, the order's margin stayed blocked with no order to show for it.
  Two orders on the same day could be given the same order id, more likely the
  more orders an account placed that day. Every order now gets an id no other
  order has. The id keeps its format, the date followed by eight digits.
- A sandbox order that failed to place for any other reason could also leave
  its margin blocked, because the margin was taken before the order was
  saved. The margin is now taken together with the order: either both are
  recorded or neither is, so a failed order never reduces your available
  funds.
- An order the broker had accepted could be reported as failed when the
  connection dropped before the reply arrived, most often on Windows, so a
  caller that retried placed it twice (#2067, #2293). Place order, smart
  order, basket order and split order now answer "The connection to the
  broker dropped after the order was sent, so it may have been placed. Check
  the order book before placing it again." with HTTP status 502. An order is
  never sent twice automatically; only reads are retried once (#2305).
- Angel: modifying an SL or SL-M order now moves its trigger at the broker;
  before, the modify answered success and the trigger stayed unchanged
  (#2279). Daily candles are dated on their own session instead of the
  evening before, and quotes carry bid and ask quantities, so the option
  chain shows what is on offer (#2290).
- RMoney: smart exits on F&O positions find the open position again; before,
  every one was refused with "No OpenPosition Found" (#2292).
- Groww: the live feed no longer falls into an endless reconnect loop, and
  reconnects no longer leak threads or memory (#2312).
- Dhan: index charts on 30 minutes no longer fail after the close, because
  the extra bar Dhan appends to index history after the close is dropped
  (#2308).
- Flattrade: an empty order, trade or position book no longer prints a
  warning every five seconds, and an expired session is now logged as one
  (#2249).
- Seven XTS brokers and Samco no longer write any part of a session token to
  the log, and a test refuses any new log line that would (#2313, #1853).

### Symbol master changes

Update any strategy, alert or watchlist that uses an old name below.

- Fyers: NSE debt, warrant and InvIT series now load (#2280). The 44
  sovereign gold bonds Fyers already loaded are renamed to match Zerodha:
  `SGBAPR28I` becomes `SGBAPR28I-GB` (#2290).
- Dhan: every NSE and BSE index now uses the standard OpenAlgo name, so
  "Nifty100 Alpha 30" becomes `NIFTY100ALPHA30`; headline indices are
  unchanged. Equity and index rows carry no expiry (#2306).
- Dhan and Angel: index rows are typed `EQ`, as Zerodha types them; the
  `NSE_INDEX` or `BSE_INDEX` exchange is what marks an index. Angel drops 101
  non-tradable CDS bond and NCDEX index rows (#2290, #2306).

### Removed

- The lightweight-charts library is no longer part of OpenAlgo. Every chart
  in the app (the trading terminal, the Scalping Terminal, the straddle, IV,
  P&L and health monitor charts) now draws with OpenAlgo Charts, so all of
  them follow the same light, dark and analyzer looks and improve together
  when the charting engine is upgraded. Nothing to do on your side: the
  frontend build that ships with an update already contains the change.

### Dependencies

Security updates. No behaviour change is expected. Two actions sit outside
OpenAlgo itself: install your operating system's certificate update when it is
published, and if you build the frontend yourself, use a patched Node.js. Both
are explained below.

- `certifi` 2026.7.22 to 2026.10.19 (GHSA-6q48-6c7w-9gw2, critical). Several
  eMudhra intermediate certificates were created with private keys that can be
  recovered, so whoever recovers one could issue a certificate that passes for
  any website. The new bundle removes `emSign ECC Root CA - G3`, the root that
  signed them; the other emSign roots stay trusted. Every broker and service
  address named in OpenAlgo's code was tested against the new bundle before
  this change, and none stopped working. Nubra uses a different emSign root
  (G1), which remains trusted.
- Broker live-data feeds connect through the operating system's certificate
  store, not certifi, so they are covered by your operating system's own
  `ca-certificates` update rather than by this release. Install it when it is
  published (on Ubuntu: `sudo apt update && sudo apt upgrade`). Docker images
  include it from the first build after it is published.
- `Pillow` 12.3.0 to 13.0.0 (28 advisories, three critical, including heap
  overflows in JPEG and TIFF decoding and argument injection into
  Ghostscript). OpenAlgo's own code does not open images with Pillow; it draws
  the TOTP QR code at account setup, which was tested on 13.0.0. Pillow 13 is
  a major release, and nothing it removed is used here. The optional
  `analysis` group moves to `streamlit` 1.66.1, the first release that accepts
  Pillow 13.
- Node.js for frontend builds: 22.23.4 or later on 22, 24.22.1 or later on 24,
  or 26.12.1 or later, from the October 21 security release (ten advisories,
  including remote code execution in the Brotli decoder). Node 20 is end of
  life and gets no fix, so it is dropped from CI and from `engines`, and npm
  now warns on an unpatched version. Installed servers do not run Node.js: the
  frontend arrives prebuilt, and the Docker image uses Node only to build the
  frontend, on 22.23.4.
- `aiohttp` 3.14.3 to 3.14.5, which also moves `yarl` to 1.25.1. The update
  closes seven advisories: request smuggling, scheme spoofing, a missing
  header timeout and unbounded memory and CPU use on the server side, and
  three in cookie handling on the client side.
  OpenAlgo does not import aiohttp itself; it is used only by the Agent,
  through LiteLLM, when it calls an AI provider. It is now pinned in the
  requirements files, so an existing install upgrades it on its next update
  instead of keeping the old version.
- `follow-redirects` 1.16.0 to 1.16.1 in the frontend lockfile: credential
  headers could survive a redirect to another site. It is not part of the
  built frontend, because browsers follow redirects themselves.
- Frontend development tools: `vite` 8.0.16 to 8.1.6, for three advisories in
  the development server's open-in-editor feature, and `vitest` 4.1.11 to
  4.1.12, for two advisories in its mock handling. The 8.0 line has no patched
  release. Both run only when a developer builds or tests the frontend, never
  on an installed server.
- `GitPython` 3.1.62 to 3.2.1 in the optional `analysis` group
  (GHSA-83vg-56qc-22m7, high): creating a submodule could plant a git hook,
  which then runs code on the next checkout. OpenAlgo never uses GitPython
  itself, and it is not part of a server install.
- `dnspython` 2.8.0 to 2.9.0 and `msgpack` 1.2.2 to 1.2.3 (high). Nothing in
  OpenAlgo imports either directly; eventlet's DNS resolving of broker hosts
  was checked on the new version (#2315).
- `setuptools` 83.0.0 to 84.1.0, and `filelock` to 4.2.4 through a uv
  override, because LiteLLM still caps it below 4. `zod` 4.6.7 in the
  frontend, with an override for the copy a frontend dependency nested
  (#2294).
- The pinned `openalgo` Python SDK remains 2.0.5.
- **Not fixed:** `braces`, used only by the frontend test tools, still has no
  patched release for GHSA-vfj7-8cjw-p6xm. It never reaches a browser or the
  server.

### Contributors

- **@marketcalls** - every chart moved to openalgo-charts (#2297 to #2304) and
  the 2.6.9 upgrade, Sector Rotation, Strike Profile, sandbox order id and
  margin fixes, credential logging follow-up, Flattrade log noise (#2249),
  security dependency updates, CI and the release.
- **@Kalaiviswa** - Sahi broker integration (#2320), lost-reply order safety
  (#2305), Groww feed reconnects (#2312), Dhan index history and master
  (#2306, #2308), Fyers and Angel master, history and quote fixes (#2290),
  and Dependabot fixes (#2294, #2315).
- **@dmchandru (Chandru Dhanasekar)** - Angel SL order modify trigger (#2279).
- **@SatriaBagusNurhadianto (Chavaaa)** - XTS token values kept out of logs
  (#2313).
- **@dvygo (Deshik Narasimha)** - RMoney smart exit position lookup (#2292).

## [2.0.2.9] - 2026-10-17

### Custom Intervals and Independent Indicator History Release

20 commits since 2.0.2.8, excluding automated frontend build commits and
including this release. Full notes:
[version-2.0.2.9-released.md](releases/version-2.0.2.9-released.md).
This release adds no database migration.

### Highlights

- `/trading` and Historify use openalgo-charts 2.6.7. Add and remove custom
  intervals, collapse interval groups and save favorites shared between charts.
  Each pane keeps its own selected interval. Unsupported choices are disabled.
- Derive compatible intervals from available native data: 7m from 1m, aligned
  2h from hourly candles, and weeks, months and quarters from daily history.
  A source cannot create finer candles than it records.
- Display daily EMA 200 on a five-minute chart using separately requested
  daily warmup and confirmed observations. Historify uses stored daily data
  and preserves gaps when coverage cannot establish a completed period.
- Start, stop and open logs from the strategy editor. Crypto scheduling and
  weekend sandbox P&L snapshots support continuous operation.
- Open charts from orders, trades and positions. Derivative badges apply only
  to derivative symbols. Navigation uses text tabs and overflow under More.

### Reliability and accessibility

- Legend controls stay in place as readings change. Historify opens the
  selected indicator's settings from its legend and retains the searchable
  mobile drawing chooser with shared drawing favorites.
- Historify chart grids stay within the viewport when interval favorites make
  the toolbar wider. Toolbar controls remain reachable by scrolling.
- Chart order modifications preserve acknowledged fields and serialize edits.
  An uncertain result requires a fresh order book before another edit.
- Failed contract refreshes preserve existing symbols; a running download
  cannot be replaced by stale saved data. Broker prices respect instrument
  precision, and market-price protection rejects non-finite prices.
- An additional broker plugin is available. The multi-instance installer
  adds gthread opt-in, memory profiles and port/snapshot fixes.
- The page loader announces status reliably. Broker executor tests inspect
  their own pools, avoiding interference from scheduled jobs.
- Deployment guidance covers isolated Linux setup, broker login, upgrades and
  Live-order network requirements (`b53f85bc6`, #2240).

### Dependencies

- `openalgo-charts` moves from 2.6.4 at the previous platform release to 2.6.7,
  including the previously integrated 2.6.6 fixes. The chart-indicator skill,
  generated API references and user guides are updated.
- MCP SDK 1.30.0 fixes GHSA-84m7-p3x7-pcfv across all Python installation
  paths. The pinned `openalgo` Python SDK remains 2.0.5.
- No new runtime dependency is introduced by the chart integration.

### Contributors

- **@marketcalls** - chart integration and releases, navigation (#2223),
  strategy and crypto fixes, security update, CI reliability and deployment
  guidance (#2240).
- **@Kalaiviswa** - resilient contract refreshes and instrument precision
  (#2235).
- **@varshathT (Varshath Terli)** - additional broker integration (#2193).
- **@Ayush7614 (Felix-Ayush)** - finite market-price protection validation
  (#2052).
- **@samadarsh (Adarsh)** - prevent stale contract loading during downloads
  (#2133).
- **@dhvanilshah2007 (Dhvanil Shah)** - derivative symbol badges (#2171).
- **@rajatdangra (Rajat Maheshwari)** - strategy editor run controls and log
  links (#2199).
- **@aravindgandavadi (Aravind Gandavadi)** - multi-instance deployment options
  and fixes (#2220).
- **@anmoldwivedi89 (Anmol Dwivedi)** - accessible page loading status (#1869).

## [2.0.2.8] - 2026-10-15

### Freeze Limits and Full-Screen Terminal Release

13 commits since 2.0.2.7, excluding automated frontend build commits. Full
notes: [version-2.0.2.8-released.md](releases/version-2.0.2.8-released.md).

**This release requires a database migration.** Run
`cd upgrade && uv run migrate_all.py` after pulling, then restart. The Ubuntu
and Windows updaters and a Docker restart run it for you.

### Highlights

- The NSE index freeze limits move to the values in force from 5 October 2026,
  so large index orders are split into fewer slices, and NIFTYFPI gets a limit
  of its own instead of NIFTY's.
- `/trading` takes the whole screen on openalgo-charts 2.6.4, with a slimmer
  toolbar, a foldable drawing rail, smooth wheel zoom, and Renko and Point &
  Figure settings.
- The agent's tool calls work the first time on questions about several
  instruments, and the `/trading` assistant can place orders behind the same
  approval card as `/agent`.
- A cancelled sandbox closing order no longer credits margin it never blocked.
- Master contract, history and order fixes for Groww, Flattrade, 5 Paisa,
  Firstock and Tradejini.

### NSE index freeze limits from 5 October 2026

NSE circular NSE/FAOP/76693 raised the quantity freeze limits for index
futures and options from 5 October 2026. OpenAlgo splits an order larger than
the freeze limit into several orders, so until this update an install kept
splitting at the old, smaller limits: more orders than needed, slower to
complete, with more room for the price to move between slices.

| Index | Old limit | New limit | New limit in lots |
| --- | --- | --- | --- |
| NIFTY | 1,800 | 3,510 | 54 |
| BANKNIFTY | 600 | 1,440 | 48 |
| FINNIFTY | 1,800 | 3,240 | 54 |
| MIDCPNIFTY | 2,800 | 5,760 | 48 |
| NIFTYNXT50 | 600 | 1,125 | 45 |
| NIFTYFPI | 8,500 | 53,900 | 49 |

**Existing installs run the migration.** `install/update.sh`, the Windows
updater and a Docker restart run it for you; a manual upgrade runs
`cd upgrade && uv run migrate_all.py`, then restarts OpenAlgo.
`uv run migrate_qty_freeze_oct_2026.py --status` shows what it would change.
It only changes a limit that still holds a value OpenAlgo shipped or NSE
published before. A limit an admin set to something else on the Freeze
Quantities page is left alone and listed, so check those against the table
above. New installs get the new limits from `data/qtyfreeze.csv`.

- NIFTYFPI gets a freeze limit of its own. It had no row, and because its
  contract symbols start with NIFTY, its orders were split at NIFTY's limit.
- The API reference examples show NIFTY's new limit of 3,510.

### /trading: a full-screen terminal with a cleaner toolbar and drawing rail

No database migration and no `update.sh` run are needed. Pull and restart
OpenAlgo; the chart is part of the built frontend.

**What changed for traders**

- /trading uses the whole screen. The app's navigation bar is gone from this
  page only; a Dashboard button at the left of the toolbar takes you back, and
  the Live or Analyze badge, the mode switch, the light and dark toggle and your
  profile menu sit at the right of the same toolbar at every screen width, with
  the broker name beside them on wider screens.
- The toolbar is one slim band: borderless controls with thin dividers between
  groups, a chevron on every control that opens a list, and a soft tint in the
  mode's colour on whatever is switched on (violet in Analyze mode). One-Click
  keeps its name at every width and turns red while it is on. The "Chart 1"
  button is gone; with several charts open, choosing which one the toolbar
  drives is in the layout menu, and the chosen chart's frame is highlighted.
- Every icon in the toolbar, the drawing rail, the right rail, the drawing style
  bar and the chart's right-click menu is drawn at one fine line weight.
- The drawing rail shows a small caret on a group of tools when you hover it;
  click the caret to pick another tool of that group. A dot marks a tool held
  for repeated use, and the magnet shows a solid dot for strong and a ring for
  weak.
- Zooming out with the mouse wheel keeps the latest bar at the right edge and
  compresses history beside it, instead of opening a widening gap after the last
  bar. Hold Ctrl (Cmd on a Mac) while scrolling to zoom about the pointer.
- The drawing rail can fold away: the last button hides it and a small tab at
  the bottom left of the chart brings it back. The choice is remembered, and
  tools, drawings and shortcuts keep working while it is folded.
- New chart colours in Live dark, Live light and Analyze mode: a fainter grid,
  clearer up and down candles, quieter volume bars, crosshair labels in the
  mode's colour, and a gradient under the area chart.

### /trading: openalgo-charts 2.6.4

No database migration and no `update.sh` run are needed. Pull and restart
OpenAlgo; the chart is part of the built frontend.

**What changed for traders**

- The mouse wheel and a trackpad zoom the chart in one smooth motion, however
  fast the wheel turns, instead of a jolt per notch.
- A logarithmic price scale fills the chart again. It used to leave an empty
  band under a long series, because its margins were measured in price rather
  than on the log scale.
- The drawing tool icons draw a finer line, and the horizontal ray icon is
  redrawn for it.

### /trading: Renko and point and figure settings, openalgo-charts 2.6.2

No database migration and no `update.sh` run are needed. Pull and restart
OpenAlgo; the chart is part of the built frontend.

**What changed for traders**

- A Renko or Point & Figure chart now has a settings button beside the chart
  type. It opens a short form: the up and down colours, percent presets, the
  box size and how it is measured (an absolute price, a percent of price, a
  multiple of the ATR, or a percent of the ATR), the ATR length, the reversal
  for point and figure, and whether the boxes follow the close only or each
  bar's high and low.
- Renko bricks can now be sized from price or from the ATR, and built from
  the high and low. Point and figure gains the percent-of-ATR box. The same
  options also appear in Chart settings under Price, and the two always agree.
- A choice is kept for that instrument and chart type, the way the box size
  already was, because a box is a price: a 30 point brick chosen on NIFTY would
  draw nothing on a 100 rupee stock. Reset to defaults in the form goes back
  to the box sized from the instrument's price.
- The range buttons under the chart (1D, 5D, 1M and the rest) and Go to no
  longer say older history cannot load when the only gap before the loaded
  bars is a weekend, a holiday or the hours before the market opens. A month
  that was whole used to be reported as cut short on the days a month back
  fell on a Sunday or a Monday.

**Dependencies.** `openalgo-charts` 2.6.0 to 2.6.2. Nothing changes for a
custom chart indicator: no built-in id was added or removed, and the
chart-indicator skill's index and examples pass on 2.6.2.

### Agent: reliable tool calls on /agent and /trading

No database migration and no `update.sh` run are needed. Restart OpenAlgo after
pulling.

**Questions about several instruments now work the first time.** Asking for
the history of TCS and INFY, the news on BHEL and RELIANCE, or expiries for
crude, gold and silver used to fail every tool call and only succeed after the
model gave up and asked one instrument at a time. The ChatGPT subscription
models (and any model that reaches LiteLLM through its Responses bridge) send
the details of several calls at once in a form LiteLLM 1.104.0 dropped; the
agent now recovers them.

**What changed for traders**

- The `/trading` chart assistant can place orders, with the same approval card
  as `/agent`, when **Allow the agent to place, modify and cancel orders** is on in
  `/agent/config`. With it off, nothing changes: the panel offers no order
  tools.
- An approval card for an order whose details did not arrive (symbol,
  quantity and so on) can no longer be approved; reject it and ask again.
  Cancel-all and close-all, which take no details, are unaffected.
- The agent accepts far more ways of saying the same thing: dates such as
  `09-10-2026` or `today`, intervals such as `1d`, `daily` or `5min`, expiries
  such as `28-OCT-26` or `2026-10-28`, `NSE:INFY` style symbols, `call`/`put`,
  `INTRADAY`/`DELIVERY` and `SLM`. History and charts default to daily candles
  over a recent range when no dates are given.
- Weekly and monthly candles work on brokers that only serve daily ones: the
  agent builds them from daily candles and says so.
- NIFTY or SENSEX named on NSE or BSE is moved to its index exchange for option
  chains, option symbols and option charts, as it already was for quotes.
- The agent can write an OpenScript study or strategy and a Flow workflow,
  guided by the `openscript` and `flow-builder` skills in `.claude/skills/`,
  which it reads live, so edits to those files apply on the next message. An
  OpenScript it saves is stored as source and compiles when you open it in the
  `/trading` editor; it will not overwrite a script you have already compiled.

**Now refused or reported differently**

- Closing a position the broker reports as flat now says there was nothing to
  close and to check the position book, instead of reporting success. Several
  brokers read every position as flat, so the old success message could be
  wrong.
- An order on an index exchange (NSE_INDEX, BSE_INDEX) is refused with the
  exchange its future or option trades on.
- A price sent with a MARKET order, or a trigger sent with a LIMIT order, is
  still refused rather than silently dropped, because the approval card would
  otherwise show a different order from the one sent.

**Not modelled, or deliberately absent**

- External data over MCP is built but no server is registered. The NSE MCP
  servers were tried and removed because they repeatedly timed out. The
  External data section stays hidden on `/agent/config` until a server is
  added.
- The order risk check still charges a buy its full value, so a margin order on
  NFO, BFO, MCX or an intraday equity order can be refused when funds are short
  of the full notional.
- Web search requests now run on the web server's own event loop under the
  default eventlet worker, which removes a way they could stall the server.

### Sandbox

- Cancelling a sandbox order that reserved no margin, such as one closing an
  open position, no longer releases a recalculated margin and raises available
  funds by an amount that was never taken (#2207).

### Brokers

- **Groww** - SL and SL-M orders use Groww's documented order types and SL
  orders carry their limit price; cancel and modify report success only when
  Groww confirms; the order book and trade book read every page, map the
  exchange correctly (stocks such as ICICIBANK were shown as NFO), cover every
  Groww status and no longer invent trades when Groww's trades call fails;
  indices are EQ rows on NSE_INDEX and BSE_INDEX, BSE F&O and NSE commodity
  symbols use the OpenAlgo format, and SENSEX and BANKEX quotes return data
  (#2194).
- **Flattrade** - SENSEX and BANKEX daily charts load (#2196); index rows are
  typed EQ, stale BSE rows with no exchange are dropped, and history skips
  invalid candles, the 09:14 pre-open bar and negative closing-session volume
  that made the chart reject the whole history; a failed master contract
  refresh keeps the existing symbols (#2198); an empty order book is no longer
  logged at info level (#2206).
- **Firstock and Tradejini** - a failed master contract refresh keeps the
  existing symbols and is reported as failed instead of emptying the table
  (#2198).
- **5 Paisa** - duplicate symbol and exchange pairs reduced to one, about 600
  BE-series stocks typed EQ, and a history range with no sessions returns
  nothing instead of today's candle (#2195).
- Option symbols whose underlying contains digits, ampersands or hyphens
  (M&M, BAJAJ-AUTO, 360ONE) are parsed for Greeks, and a symbol with trailing
  text is rejected (#2206).

### Dependencies

- `openalgo-charts` 2.6.0 to 2.6.4. No built-in chart id was added or removed.
- No Python dependencies changed. The pinned `openalgo` SDK stays at 2.0.5.

### Contributors

- **@marketcalls (Rajandran R)** - release management; NSE index freeze limits
  and their migration (#2218); the full-screen `/trading` terminal on
  openalgo-charts 2.6.4 (#2216), Renko and Point & Figure settings (#2215) and
  the restored glyph modules (#2217); reliable agent tool calls and chart
  orders; the two flaky gthread-migration test fixes.
- **@Kalaiviswa** - Groww alignment with Groww's API documentation (#2194);
  5 Paisa master contract and history fixes (#2195); Flattrade BSE index daily
  charts (#2196), master contract, history and refresh safety with Firstock
  and Tradejini (#2198); Flattrade log noise and option symbols with special
  underlyings (#2206); sandbox cancellation of zero-margin orders (#2207).

## [2.0.2.7] - 2026-10-08

### gthread Web Server Release

247 commits since 2.0.2.6, excluding automated frontend build commits, 169 of
them through the gthread branch (#2117). Full notes:
[version-2.0.2.7-released.md](releases/version-2.0.2.7-released.md).

**This release requires a database migration.** Run
`cd upgrade && uv run migrate_all.py` after pulling.

**Ubuntu servers: run `update.sh` once** to install `openscript`, `litellm`,
`agno` and `ddgs`, a browser for Telegram /chart, and to set `.env` and `db/`
back to owner-only.

**Smart orders now refuse when the broker does not answer the position
check.** `/api/v1/placesmartorder` returns an error and sends nothing in that
case, where it used to place the full quantity as if you were flat.

### Highlights

- OpenAlgo can run under gunicorn's gthread worker, a real thread per request
  from a fixed pool of 64, as an opt-in beside eventlet. eventlet stays the
  default and an install that adds nothing to `.env` is left exactly as it is.
  Races that only eventlet's lack of preemption made safe are closed for every
  install.
- The charting terminal moves to openalgo-charts 2.6.0 and OpenScript 0.8.1,
  with a bottom bar, a trading-hours axis, a data window, drawings per symbol,
  a price scale menu, right-click position actions, chart-wide undo and a
  backtest equity view that shows the whole run.
- A smart order no longer doubles or reverses a position when the broker does
  not answer the position check, and updates no longer leave secrets readable
  by every account on the server.
- Fixes for Angel One, Kotak, Zerodha, Fyers, Shoonya, Flattrade, Groww and
  five market data feeds.

### Optional gthread web server

OpenAlgo can now run under gunicorn's gthread worker, which gives every request
its own thread from a fixed pool of 64, instead of eventlet. **eventlet stays
the default.** An install that does not add `OPENALGO_WORKER_CLASS = 'gthread'`
to `.env` keeps its service file, nginx configuration and dependencies exactly
as they are, and an update does not switch anything. How to switch, check that
it works and switch back: [docs/gthread/README.md](gthread/README.md).

- **Ubuntu:** after 23:30 IST, `sudo bash install/switch-worker.sh --to gthread`.
  The script backs up the service file, checks the result and puts the old one
  back if OpenAlgo does not come up. It refuses to restart during the trading
  day unless given `--force`.
- **Docker:** set the line in `.env`, add `stop_grace_period: 45s` to the
  OpenAlgo service in `docker-compose.yaml` (a gthread stop gives open requests
  and running strategies up to 30 seconds, and Docker would otherwise cut it off
  at 10), and recreate the container.
- `OPENALGO_WORKER_CLASS` is the only new setting. The thread count is fixed.

**Further fixes from review.** Historify no longer holds up the rest of
OpenAlgo while it waits to write to its database, cancelling a download paused
on its last symbol no longer leaves it stuck, and a download that finishes
while you pause or resume it is still shown as finished. A sandbox funds change
that fails no longer blocks the sandbox database or saves half of an order
change, and cancelling a sandbox order says so when its margin could not be
released. Under gthread, a Definedge order the broker answered with a rate
limit is not sent a second time, and is not reported as refused before sending,
because it may have reached the broker. The Action Center explains that a
delayed split or basket order may still be sending. The market data service is
started again if its first start fails, and one started while OpenAlgo was
stopping is shut down with it. Chartink tries again to put back scheduled jobs
it could not restore after a restart. The switch script leaves your previous
setup as it was when it cannot back up or write the service file. The guide
now covers each platform and what to check before running continuously.

**What gthread refuses that eventlet waits for.** A request that would wait too
long is answered with a sentence instead: a broker rate limit that would hold a
request more than about 10 seconds (HTTP 429, nothing sent), a second order on
the same symbol still waiting after 30 seconds, a live and sandbox mode change
still waiting after 30 seconds (HTTP 409), and caps on long-lived streams
(live status on the Python Strategies page, remote MCP, agent chats). A Flow workflow whose
Delay and Wait Until steps add up to more than 10 seconds answers at once (HTTP
202) and runs in the background, up to 16 waiting on a Delay and 4 on a Wait
Until at the same time; a refused one is shown in its execution history. The
full list is in the guide above. None of this happens on eventlet.

**Only under gthread, as eventlet already behaved or as the web page already
did:**

- Python strategies that were running when the server stopped are started
  again when it comes back, as after an eventlet restart.
- The Telegram live and sandbox mode buttons start or stop the sandbox engine
  and square-off, as the web toggle does.
- Chartink intraday square-off jobs are put back after a restart, for
  strategies that are switched on, and scheduled starts, stops and square-offs
  still run when they reach a thread up to five minutes late.
- Action Center: approving an order another screen already approved or
  rejected answers 409 with a sentence, and an order the broker pacer refused
  before sending goes back to the pending list to be approved again.
- IIFL: an order write answered with a rate limit is not sent a second time,
  and a cancel or modify whose failure came back inside an HTTP 200 is reported
  as a failure.
- Docker: the container starts the market data service again if it stops
  (after 1 second, then longer if it keeps stopping, up to 30 seconds), and
  stops it within 5 seconds of OpenAlgo stopping. The container's first process
  is now the start script, which passes a stop or an interrupt on to OpenAlgo;
  other signals no longer reach it.

**Changes on every install, eventlet included:**

- The in-process market data client keeps reconnecting after a drop, every 30
  seconds at most, instead of giving up for good on the fifth; it logs a short
  warning every ten failed attempts.
- Telegram: a bot token Telegram rejects is reported in a sentence instead of
  an HTTP status, a check that gets no readable answer from Telegram counts as
  failed instead of storing the token unchecked, and Start while the bot is
  still starting or stopping is refused instead of starting a second copy.
- Force master contract download while the login download is still running
  answers 409 with a sentence instead of starting a second download over it.
  Historify refuses to retry a download that is still running, or was
  cancelled a moment ago and has not stopped yet.
- Action Center: an approval whose send could not be recorded is put back in
  the pending list and the operator is told it was not sent.
- Action Center: an approved order that a restart or crash cut off while it was
  being sent is shown as not confirmed, with a note that it may or may not have
  reached the broker and to check the broker's order book before placing it
  again. OpenAlgo never sends it again, and the page offers no way to. An order
  still being sent is shown as Sending, with no note; only one still unanswered
  two minutes after its approval, longer than any send takes, is shown as not
  confirmed. The All Orders tab lists every order, not only the pending ones.
- Each browser tab keeps one live update connection, shared by every page in
  it. The Action Center, WhatsApp and Historify pages used to open a second
  one, and Historify showed every order alert twice while it was open.
- A sandbox GTT leg whose position has another order in progress fires on the
  next tick instead of holding up every other tick until that order finishes.
- The system report shows the web server, the one `.env` asks for, the request
  threads, where the market data proxy runs and whether it is running. The
  admin Diagnostics page shows the same details in a Web server card, in plain
  words, and its uptime in hours and days. Threads free counts the request
  threads that are idle, and none while requests are waiting.
- The option chain, Greeks, IV, OI, max pain, volatility surface, straddle,
  GEX and Strategy Builder tools, the Arbitrage spread order and the portfolio
  tearsheet download show the server's own sentence when a request is refused
  because the broker is busy or a limit was reached, instead of a generic
  error or a status code. Every other failure shows what it showed before.
- On a stop, the server waits up to 15 seconds for the market data proxy
  process to exit before it exits itself, instead of leaving it to systemd.
- Saving broker credentials refuses a value containing a line break (HTTP 400)
  instead of writing it into `.env` as two lines.
- Jainam XTS and Wisdom: the order book, trade book, positions and holdings no
  longer fail on a server whose Python has no Tk.
- A master contract reload clears the cached option strikes, and an empty
  strike lookup is no longer cached.
- Many races that could double a sandbox fill, a settlement or an alert are
  closed. When requests do not overlap, the outcome is exactly as before.
- Removed `services/telegram_bot_service_fixed.py` and
  `services/telegram_bot_service_v2.py`, which nothing imported.
- Motilal Oswal, Pocketful, Tradejini and Nubra: quote and market depth
  requests answer as soon as the broker has sent everything they read, instead
  of always waiting a fixed time. The answers are the same; they come sooner.
- Pocketful: other requests no longer queue behind the market data feed while
  it connects. A quote asked for after the feed dropped is answered from a new
  packet, never from one left behind by an earlier request.
- OpenScript: Stop reports "closed and stopped" only when the run confirms that
  its position was closed. A run that crashed, or was stopped before its
  closing order filled, is still marked stopped, and Stop now says it could not
  confirm the close and asks you to check your positions. A run started before
  this update cannot confirm, so its first Stop afterwards says so even when it
  did close. Before it measures what it holds, Stop now cancels every order of
  the run still working at the broker and counts the fills that came of them,
  so an entry that filled a moment before Stop is closed, and a resting limit
  or stop order cannot fill after the run has gone. If an order will not
  finish, the run keeps running and says which order to check. Two Stops at
  the same moment no longer lose each other's confirmation.
- `install/update.sh` updates an instance made by `install-multi.sh` when run
  from inside it, and restarts that instance's service. It used to treat such
  an instance as a development checkout and never stopped or started its
  service. A server that also has a single install at `/var/python/openalgo`
  keeps updating that one, as before. Run from another OpenAlgo checkout, such
  as a development clone on the same server, it updates that checkout and
  leaves every instance and its service alone, as before.
- Restarting OpenAlgo no longer writes a false error with a traceback from the
  market data client. While OpenAlgo is stopping, the client does not try to
  reconnect. A market data service that is not accepting connections is
  reported as a one-line warning instead of a traceback, and after 12 attempts
  in a row, about a minute, as one error saying that live prices and
  tick-driven stops are not updating until it is back.
- Upstox: when the Upstox login expires overnight, the market data feed no
  longer fills the log retrying a link Upstox has already refused. It writes
  one warning saying to log in to Upstox again, retries quietly, and says so
  when the feed is back after the next login.
- Historify gives new watchlist symbols, downloads and schedule runs their IDs
  from counters kept in its database, so two requests at the same moment can
  no longer take the same ID. The counters are created for an existing
  database by the database upgrade (`upgrade/migrate_historify_sequences.py`,
  run by `migrate_all.py`) and checked again every time OpenAlgo starts. That
  check also moves a counter past IDs an older version used, so going back to
  an older release and returning no longer leaves Historify unable to add
  symbols or store data for new ones. `--status` reports what it would change
  without changing it.

**Going back to an older release.** A service switched to the launcher starts
through `install/openalgo-gunicorn.sh`, which older releases do not contain. Run
`sudo bash install/switch-worker.sh --restore` before checking out an older
revision; it puts the saved service file back and sets `.env` back to eventlet.
Coming back afterwards needs nothing extra for Historify: its ID counters are
checked again on the first start.

**Still not modelled.** The sandbox margin reconcile does not count margin held
by open and trigger-pending orders (unchanged from before).

### Charting terminal on openalgo-charts 2.6.0 and OpenScript 0.8.1

`/trading` moves from openalgo-charts 2.5.1 to 2.6.0, and OpenScript from 0.5.0
to 0.8.1, both the compiler in the browser (`openalgo-script`) and the engine
that runs strategies on the server (`openscript`).

- **Heikin Ashi, Renko, Range Bars and Line Break are formed by the chart from
  the time bars**, so a brick appears the moment the tick that completes it
  arrives, and a tick back takes it away again until the bar closes. They used
  to be rebuilt from scratch on every tick. **Point & Figure and Kagi** join the
  chart type menu. The brick, range or reversal is still sized from the
  instrument's price when the chart opens (about 0.15 percent of the last
  close), and the Price tab of the chart settings now shows it with the
  transform's other options (reversal boxes, lines to break, box size mode). A
  size you set is kept for that instrument and chart type, not for the pane, so
  it never follows the pane onto another symbol. Saved charts and workspaces
  open as before.
- **Replay on these chart types steps through the time bars**, and the bricks
  form as each bar is revealed. The replay starts from the bar that completed
  the brick you picked, and the volume under a brick counts only bars already
  revealed.
- **Compute on.** A study on a transformed chart has a Compute on row in its
  settings: Chart bars (the bricks or candles drawn, as before) or Underlying
  bars (the time bars, each value shown at the brick it was read on). The
  choice is saved with the study and survives a chart type change.
- **A Timeframe row on 29 built-in studies**: the moving averages, Bollinger,
  Keltner, Donchian, Envelope, Supertrend, Parabolic SAR, ATR, RSI, MACD,
  Stochastic, Stochastic RSI, Williams %R, CCI and ADX. It offers Chart interval
  and your broker's intervals; set, the study is computed on the chart's bars
  folded into that interval, a value appears once its period closes and never
  moves, and the legend names the interval (`EMA 9 close 1h`). The broker's
  monthly interval is not offered there, because the chart cannot fold to it.
  A setting the chart refuses, such as a timeframe on a Renko chart's own
  bricks, keeps the study on the chart without drawing it, and says why.
- **Seven new studies**: ZigZag, 52 Week High/Low, Zero Lag EMA, Variable Index
  Dynamic Average, Elder-Ray Index, Schaff Trend Cycle and Volatility Squeeze
  (112 built-ins).
- **Two drawing tools** in a new Volume studies group on the rail: Anchored
  VWAP and Fixed Range Volume Profile (87 tools). Objects panel rows name every
  drawing as the rail does ("Anchored VWAP", "Trend Line").
- **OpenScript studies draw what 0.5.0 could not**: a band whose colour the
  script computes per bar, and every grid a study declares, each in the corner
  its own `position` names.
- **Loads lighter.** The side panels (watchlist, option chain, alerts,
  strategies, scripts) and the chart's forms (alerts, chart settings, study
  settings, study picker, symbol search, order ticket) load when first opened.
  Less JavaScript loads before `/trading` draws its first chart than before
  this update, although the chart engine itself grew.
- An alert on a transformed chart can now fire on several bricks that one bar
  completes, each delivered with its own numbers.
- The chart's right-click menu no longer closes when the toolbar's own row
  scrolls, which could take it away the moment it opened; a scroll that moves
  the chart still closes it.

**OpenScript 0.6.0 to 0.8.1, what a script author meets.** A mode written as
the third argument of `req.timeframe` (or the fifth of `req.symbol`) is now
read; it used to be ignored and run as `"confirmed"`. A `"lookahead"` read in
a backtest reads a higher timeframe bar's final value from its first bar. A few
spellings that compiled are now refused with a code and a fix: an `input()`
inside a field fixed before bar 0 that is not the whole value (OS3025), and a
plot `style` written from an input (OS3026). Results can differ in their final
bits from 0.5.0's, from the engines' exact arithmetic.

**On the server.** A strategy that reads a minute or hour timeframe with
`req.timeframe` now runs; 0.5.0 refused every such program. A daily, weekly or
monthly read, and `session.isLastBar`, are refused at start with a sentence
naming them, because the server cannot answer them yet; before, they would
have read nothing on every bar.

**What to do after pulling.**
- Open and save again, in `/trading`, any OpenScript strategy that writes a
  request's mode positionally. The server runs the program saved with the
  script, which keeps the mode the older compiler gave it.
- On Ubuntu, run `update.sh` once; it installs `openscript` 0.8.1 from the
  requirements.

**Still not modelled.**
- An OpenScript alert that waits for its bar to close is not announced on a
  transformed chart, as before this update.
- A study alert with no frequency judges a bar once, when the bar first
  appears; a crossing later inside the same bar waits for a frequency that
  watches for it (on bar close, or every update). This is the chart's rule on
  every chart type.
- On a transformed chart whose loaded history has formed no element at all,
  the first bar to complete one is not judged by a study's alerts; every bar
  after it is. The chart library fixes this in its next patch.

**Dependencies.** `openalgo-charts` 2.5.1 to 2.6.0, `openalgo-script` 0.5.0 to
0.8.1, `openscript` 0.5.0 to 0.8.1.

### Charting terminal: bottom bar and trading hours

- **A bottom bar under the chart grid**, one for the whole grid, following the
  chart you last clicked. It costs 28 pixels of height in any layout.
  - **Ranges** 1D, 5D, 1M, 3M, 6M, YTD, 1Y, 5Y and All pick the nearest
    interval your broker offers and load the history needed. When the broker
    has less history, a message says from which date the chart starts.
  - **Go to** jumps to a date or a date range, loading older history if it is
    needed.
  - **Auto-fit, Log and Percent** in one click, saved with the chart's settings.
  - **Market status** (open, pre-open, closed, holiday, and when it next opens)
    and a live IST clock, which also opens the timezone choice.
- **The time axis follows trading hours and holidays** from your admin's market
  timings and OpenAlgo's holiday calendar, including MCX's evening session and
  special sessions, with pre-open shaded. Crypto runs round the clock. If the
  timings cannot be read, the chart draws exactly as before.
- Nothing to do after pulling. Saved charts and workspaces open as before.

### Charting terminal: drawing tools

- **The active drawing tool's icon follows the pointer**, so you always know
  what a click will draw.
- **Drawings stay with the symbol they were drawn on.** Switch a chart to
  another symbol and back, and your lines come back. Drawings saved before this
  update move to the symbol each chart was showing, once, by themselves.
- **Copy, cut and paste drawings** with Ctrl+C, Ctrl+X and Ctrl+V, across
  charts and browser tabs, also from the right-click menu. Text boxes, dialogs
  and the order ticket keep these keys.
- **Remove all drawings** asks first and one Ctrl+Z brings them back. Hide,
  lock, delete and select all are in the trash button's menu. Order and
  position lines are never touched by any of these.
- **Eraser** (in the cursor button's menu), and **magnet weak and strong**.
- **A properties bar beside the selected drawing**: colour, thickness, style,
  fill and opacity, extend left and right, Fibonacci and Gann levels, bring to
  front, send to back, duplicate, hide and lock. It floats over the chart and
  takes no space from it.
- **Double-click a rail tool to keep it** until Esc, and each tool group shows
  the tool you last used there.

### Charting terminal: data window, chart states and replay

- **Data window** on the right rail: the bar's open, high, low, close, volume
  and open interest, and every study's values, at the crosshair (or the latest
  bar). It takes width only while open.
- **A chart says what is happening, on the chart.** Loading dots appear only
  when a load takes more than a moment. "No data for SYMBOL on INTERVAL" and
  "Could not load SYMBOL on INTERVAL" cards explain the cause in plain words and
  offer Try again, while the previous chart stays usable. These replace the
  pop-up messages for those cases.
- **Replay:** the start bar's date and time while you pick it, a clock showing
  the replayed bar's date and time in IST, and a step count while a bar forms.
  Esc cancels picking a start bar.
- Zoom and autoscale animations are off when your system asks for reduced
  motion.

### Charting terminal: price scale

- **Right-click the price scale** for its own menu: auto-fit, fit to the main
  prices only, invert, reset, Linear, Logarithmic, Percent or Indexed to 100,
  and move the scale to the left or right.
- **Price level lines with tags on the scale**: previous close, day high, day
  low, bid and ask, each switched on separately (all off by default, so charts
  look as before). Bid and ask come from the depth the chart already receives.
  A level with nothing behind it says "no data" instead of drawing a wrong line.
- **Shortcuts** on the chart under the pointer: Alt+A auto-fit, Alt+L
  logarithmic, Alt+P percent, Alt+1 indexed to 100, Alt+I invert, Alt+R reset.
- A chart whose saved settings had auto-fit off no longer opens on an empty
  scale.

### Charting terminal: right-click actions and chart-wide undo

- **Right-click a study** (its line, its legend or its pane) for its settings,
  Remove, and on a study pane Move pane up, Move pane down and Collapse or
  Expand. The price pane stays on top.
- **Right-click the chart** for Alerts..., and, when the symbol has something
  open: Cancel orders on SYMBOL (n), Close position, Close half and Reverse
  position. Every one asks first, naming the symbol, side, quantity and
  product, and says whether it goes to your broker or, in analyzer mode, to the
  sandbox.
  - Cancel and Close are the same actions as the positions and orders panel.
  - Close half is one market order for half the position in whole lots. It is
    sent only if the position is still what the menu showed.
  - Reverse closes the position, then opens the order ticket filled in for the
    other side. The new position is entered only when you place that order.
    Delivery (CNC) positions are not reversed.
- **Undo and redo for the whole chart** (Ctrl+Z, Ctrl+Y): drawings, studies
  added, removed or edited, pane moves, scale, chart type and interval. Orders
  are never undone.

### Charting terminal: faster everyday work

- **Type on a chart to change it.** A letter opens symbol search with that
  letter typed; a digit opens a small interval box ("5" then Enter is 5m, also
  1h, D, W, M), accepting only your broker's intervals. Fields, dialogs and the
  order ticket keep their keys.
- **Comparisons:** each compared symbol shows its value and change in the
  legend, can be hidden without removing it, and has Retry if its history
  failed. Four scales: Price (on the chart's own price axis), Percentage,
  Indexed to 100 and Own scale. Comparisons saved before this update open as
  Own scale and look exactly as before, because that is how the old "Price"
  drew them.
- **Resize the charts in a grid** by dragging the gaps between them (or with
  the arrow keys); double-click a gap to go back to the layout's sizes. Sizes
  are saved with the layout, and older layouts open at their usual sizes.
- **Clearer button labels** on the toolbar and the rails: the name, the
  shortcut and one line on what it does, also on buttons that are greyed out.
- **Delete asks first** for study templates and saved workspaces, and a study
  template can be updated from the current chart.
- **Download CSV** lets you choose all loaded bars or only those on screen,
  which studies to include, and comparison closes. Pressing Download straight
  away writes the same file as before.
- **Study inputs:** prices and times can be picked by clicking the chart, and a
  number outside the allowed range is explained beside the field.

**Still not modelled.** A saved named workspace keeps a comparison scale only
as Price or Percentage: Price reopens as Own scale and Indexed to 100 as
Percentage. The unnamed grid keeps all four. The chart library's workspace
format gains the other two in its next patch.

### Charting terminal: backtest equity and drawdown

- **A backtest's results now sit right under Run backtest**, above the
  settings, so a run's figures are visible without scrolling.
- **Equity, Drawdown and Trades tabs** under the figures. Each curve gets the
  panel's full chart height, drawn by the same chart engine as the terminal:
  equity is green above the capital the run started with and red below it,
  and drawdown fills downward from zero in red, so the deepest point of a run
  is the lowest point of its chart. The tab you last chose is remembered.
- **The whole run, on one screen.** Equity and drawdown show the full period
  however long the run, compressed to the chart's width with every peak and
  trough kept. Equity uses the chart's whole height on its own range, with a
  dashed "Start" line at the starting capital, and a drawdown strip under it on
  the same dates. Before, a long run on one-minute bars showed only its last
  few hours, squashed against the starting capital.
- **A reversal is one mark.** When a strategy closes one side and opens the
  other on the same bar, the chart shows "Short -2" (or "Long +2") instead of
  "Exit long -1" and "Short -1" stacked on one candle: the position the bar
  ended in, and the units it took to get there. Two entries on one bar and
  exits on their own keep their own marks.
- **Written the way a trader reads them.** The equity axis is in rupees grouped
  the Indian way and compacted to lakh and crore (₹1.08L), the drawdown axis
  is a percentage of the high it fell from, and times are in the instrument's
  hours. A line above each chart says it in words: "Equity ₹1,10,968
  +₹11,400 (+11.45%) from ₹99,568 at the start", "Deepest drawdown -₹2,283
  (-2.09%) on 04 Sept 2026, 09:00". The current-value tag is green above the
  starting capital and red below it.

### Long-running memory and resource cleanup

- The Windows and macOS/Linux Docker runners allow 45 seconds for container
  shutdown, including containers created before the runner update. The gthread
  guide now covers fresh installations and the required post-install switch.
- Bound authentication failure fingerprint storage and the Strategy Module's
  pending order-update work. A slow update worker applies backpressure through
  the existing bounded event bus instead of retaining an unlimited second queue.
- Pocketful reconnects stop the previous heartbeat, share one retry loop, and
  interrupt retry waits on disconnect. Logout during a token read cannot open
  a replacement feed.
- Flow retains failed subscription releases for retry. Delete and deactivate
  return 503 while release is pending, or 409 while the workflow is executing;
  shared Flow subscriptions remain until their last workflow releases them.
- Leaving the WebSocket test page closes its socket and cancels reconnects.
  Master Contract polling stops at completion, permits one status request at a
  time, and aborts that request when the page closes.

### Agent: newer models and four new providers

The Agent's provider and model lists at `/agent/config` come from LiteLLM, which
moves from 1.99.0 to 1.104.0. Nothing to configure: models you have already
added keep working as they are.

- **Four new providers** in the provider grid: Eden AI, Nadir, Qwen Cloud and
  Qwen AI Platform. Each needs an API key from that provider. Eden AI and Nadir
  route to other vendors' models, so they list no models of their own: type the
  model name when you add one.
- **Newer models across the existing providers**, among them Claude Opus 5.5,
  Claude Fable 5.1, GPT-6 Sol, Luna and Astra, Gemini 3.8 Flash, the Grok 4.20
  family and the Qwen 3.8 models. The model picker shows their context window
  and price as before.
- **ChatGPT Plus or Pro**: `gpt-5.5` and the three `gpt-5.6` variants now come
  from LiteLLM itself, with its context windows. `gpt-6-astra` is still added by
  OpenAlgo so the picker shows it even when the server cannot reach GitHub.
- **The model list depends on the server reaching GitHub.** LiteLLM downloads
  its current model list when the app starts and falls back to the list shipped
  with the package if that fails, so a server without internet access shows a
  shorter list. This was already true before this release; it is written down
  now because it explains why two installs on the same version can show
  different models.

### Fixed

- **A strategy's Long, Short and Exit marks stayed on the chart after the
  strategy was removed.** Backtest from the Scripts panel adds the strategy to
  the chart and marks the run's fills on it; removing the strategy took its
  lines away but left the marks. Now removing it takes its marks down too, and
  so does closing the Backtest panel. Under Run backtest, "Clear marks (N)"
  removes them at any time, and "Show trades on chart" (remembered in this
  browser) runs the report without drawing on the chart at all.
- **The assistant could fail part way through an answer when a reasoning level
  was set on GPT-5.4 or newer models** (#2081), with "Cannot run the event loop
  while another loop is running", and only sometimes. It happened on the
  default web server (eventlet): the library the assistant talks to models
  through ran a second internal loop on the same thread at the wrong moment.
  Those steps now run on a thread of their own, so reasoning at Low, Medium and
  High works on these models. Installs on the optional gthread web server were
  not affected and are unchanged.
- **The assistant on /trading could fail while /agent worked.** The chart
  panel had no model picker, so it always ran the default model. When that
  model's key had stopped working it answered "OpenAI did not accept the API
  key for this model", while /agent kept working on a model picked by hand.
  The chart panel now has the same model and reasoning picker as /agent, and
  the chosen model is remembered in this browser and shared by both. A
  remembered model that is later disabled or removed falls back to the default.
- **An update left your secrets readable by every account on the server.**
  `install/update.sh` opens the whole install with `chmod -R 755` and never
  closed `.env` again, so after each update your `.env` (app keys, broker
  credentials) and the databases in `db/` could be read by any local account.
  This hit every server layout, and since this release also instances made by
  `install-multi.sh`, which the updater now recognises. The updater now sets
  `.env` and every file in `db/` back to owner-only, as a fresh install does.
  Running the updater once fixes an existing server.
- **A service switched to gthread could not start after going back to an
  older release.** The switched service file started OpenAlgo only through
  `install/openalgo-gunicorn.sh`, which older releases do not have, so a
  rollback without `install/switch-worker.sh --restore` first left the service
  restarting in a loop. A service switched from now on starts OpenAlgo on
  eventlet exactly as before the switch when the launcher is missing, and says
  so in the service log. A service switched earlier gets this by running
  `--restore` and switching again.
- **WhatsApp logged out after every restart.** The paired session was saved
  once, at pairing, so each restart brought back the pairing-day copy and
  WhatsApp logged the device out a few seconds later. Alerts then failed with
  "WhatsApp is not paired or not connected" until you paired again. The bot now
  saves its session after each login, every 5 minutes and when OpenAlgo stops.
  A save never brings back a device you unlinked. When WhatsApp does log the
  device out, the /whatsapp page, alerts and Flow's WhatsApp node say so and
  ask you to pair again, and the bot no longer retries the rejected session on
  every start.
- **A smart order could double or reverse a position when the broker did not
  answer the position check.** A smart order reads your open position from the
  broker, compares it with the position size you asked for, and places the
  difference. On every supported broker, a read that failed (a network error,
  an expired session, the broker answering with an error, a reply that could
  not be read) was taken to mean "no position". The order was then sized as if
  you were flat: an entry or a flip placed its full quantity on top of the
  position you really held, and an exit reported "no open position" and closed
  nothing. Now a failed read sends no order and answers "OpenAlgo could not
  read your open position from your broker, so no order was sent. Check your
  positions and try again.", with your broker's name in it. An empty position
  book is still read as flat, and a read that works places exactly the order
  it placed before. An error from the broker is read as an empty book only
  on brokers that answer an empty book with an error message, and only from
  that message: on Dhan, Zerodha, Upstox, Angel One and Fyers, among others,
  an error always refuses. On IndMoney and Groww, an F&O read that
  fails refuses F&O smart orders while equity smart orders go ahead. On
  Alice Blue, "Failed to retrieve the position book" now refuses, the same as
  its code EC919. This covers `/api/v1/placesmartorder` and everything that
  calls it (TradingView and other alerts, the order nodes in Flow that place
  a smart order, Python strategies), and the close button on the Positions
  page. Sandbox mode is not affected: it reads positions from the sandbox.
  Not changed by this fix: a check that only reads your position and places
  nothing (`/api/v1/openposition`, and the Open Position and Position Check
  nodes in Flow) still reads a failed read as no position on most brokers, so
  do not let such a check decide an order while your broker is not answering.
  On CompositEdge, 5 Paisa (XTS), IIFL, Wisdom Capital and Groww the smart
  order reads every position as flat even when the read works, so on those
  brokers do not rely on a smart order to adjust or close a position you
  already hold until that is fixed separately. Nothing to do after pulling.

- **Ubuntu installs on 2.0.2.6 could not run OpenScript strategies or the
  agent.** `requirements-nginx.txt`, which `install.sh`, `install-multi.sh` and
  `update.sh` install from, was missing `openscript`, `litellm`, `agno` and
  `ddgs`. The OpenScript editor worked, but running a strategy on the server
  failed, and so did the first agent chat, while the site itself looked
  healthy. After pulling, run `update.sh` once more: it installs the four
  packages and changes no version you already have. Docker and the development
  server were not affected. `requirements.txt` gains the same four, and a CI
  test now fails whenever `pyproject.toml` has a library the requirements files
  lack.
- **Telegram /chart never drew a chart on most Ubuntu servers.** It answered
  "Failed to generate charts" every time. The images are drawn by a headless
  Chrome or Chromium running as the OpenAlgo service account, and the install
  scripts set up Ubuntu's `chromium-browser`, which installs a snap. A snap
  cannot start as a service account (it needs a home the account can write),
  so every render failed with "The browser seemed to close immediately after
  starting". `install.sh`, `install-multi.sh` and `update.sh` now install
  Google Chrome on amd64, or the distribution's own Chromium where it is a real
  package (Debian, Raspberry Pi OS, Fedora, EPEL, Arch), and never the snap.
  After pulling, run `update.sh` once: it installs a working browser if the
  server has none, and changes nothing if it already has one. On arm64 Ubuntu
  no packaged Chromium can run as a service, so /chart still cannot draw there;
  use Debian, Raspberry Pi OS or the Docker install. Docker installs were not
  affected.

### Brokers

- **Angel One:** an empty or unreadable order response is recovered from the
  order book by its order tag instead of being reported as a rejection, and is
  never resent; history requests use IST windows (#2176).
- **Kotak:** order tags for the September 2026 API (#2145), then a unique tag
  per order, since a fixed one rejected every order after the first (#2178,
  #2177).
- **Zerodha:** in-flight statuses such as `OPEN PENDING` and `TRIGGER PENDING`
  read as open instead of inheriting the previous order's final status (#2185);
  blank master contract names are filled from the trading symbol (#2123).
- **Fyers:** TBT 50-level depth indexed by level (#2122), the TBT socket's
  credentials and the published index names (#2139, #2140), index and
  government bond rows typed as EQ (#2124), and the existing symbols kept when
  a download fails (#2108).
- **Shoonya:** NSE stocks appear in symbol search again (#2164), and invalid
  history candles are repaired so intraday charts load (#2154).
- **Flattrade:** basket margin reported after hedging (#2156).
- **Groww:** position prices reported in the rupees Groww sent (#2173).
- **Feeds:** Firstock, Pocketful and RMoney subscriptions batched and a
  Pocketful watchdog (#2176), a data-stall watchdog for 5 Paisa XTS (#2155),
  and HDFC Securities publishing every subscribed mode (#2124).
- **Dhan sandbox:** well-formed candles so the chart loads, and an empty
  history instead of a crash (#2114, #2057).
- The navbar no longer overflows between the xl and 2xl breakpoints (#2119).

### Dependencies

Security updates for every open advisory. Nothing to do beyond the usual
update; no behaviour change is expected.

- `PyJWT` 2.13.0 to 2.15.1 (HMAC key validation, JWKS fetching, malformed and
  deeply nested tokens). OpenAlgo itself calls none of these: its remote MCP
  tokens are signed and checked with `joserfc`.
- `tornado` 6.5.8 to 6.5.10.
- `urllib3` 2.7.0 to 2.8.0.
- `axios` 1.18 to 1.20.0 in the frontend.
- `litellm` 1.99.0 to 1.104.0, for the Agent. See *Agent: newer models and
  four new providers* above.
- `Werkzeug` 3.1.8 to 3.1.9. On a Windows install, a request for a static file
  named after a Windows device with a trailing colon (`nul:`) got past the path
  check every file route relies on; 3.1.9 refuses it. Linux and Docker installs
  were not affected.
- `multidict` 6.7.1 to 6.9.1 (a memory reference leak in set operations on
  header views). It is now pinned in the requirements files, so an existing
  install upgrades it on the next update rather than keeping the old one.
- Frontend: `probe-image-size` 7.4.0 and `source-map-js` 1.2.2 (CPU
  exhaustion from crafted input), `postcss-selector-parser` 7.1.6, and `katex`
  0.18. KaTeX is a dependency of the chat UI library that OpenAlgo never loads,
  so no page changes.
- Frontend code editor: `@uiw/react-codemirror` and `@uiw/codemirror-themes`
  4.25.4 to 4.25.12, with the CodeMirror 6 core they sit on (`view` 6.43,
  `state` 6.7, `language` 6.13). These draw the strategy editor and log viewer
  at `/python`, and the JSON views in Playground, Analyzer, Logs, TradingView
  and GoCharting. Nothing changes on screen.
- **Not fixed:** `braces`, used only by the frontend test tools, has an open
  advisory (GHSA-vfj7-8cjw-p6xm) with no patched release yet. It never reaches
  a browser or the server.

### Contributors

- **@marketcalls (Rajandran R)** - release management; the gthread web server
  (#2117) and its audit, race fixes, refusals and guide; the charting terminal
  on openalgo-charts 2.6.0 and OpenScript 0.8.1 (#2162) and its bottom bar,
  drawings, data window, price scale, right-click actions, undo and backtest
  equity; the smart order position read fix; OpenScript Stop confirmation;
  install fixes (#2115, #2144, #2165, #2166); WhatsApp session persistence
  (#2167); agent fixes (#2081) and LiteLLM 1.104.0; dependency security
  updates.
- **@Kalaiviswa** - Angel One, Firstock, Pocketful and RMoney (#2176); Zerodha
  (#2185, #2123); Kotak order tags (#2145) and the 5 Paisa XTS watchdog
  (#2155); Shoonya (#2164, #2154); Flattrade basket margin (#2156); Fyers and
  HDFC Securities (#2139, #2140, #2124); the Historify gthread audit (#2142);
  Dhan sandbox candles (#2114).
- **@vibecoding-skills (Harsh Dattani)** - Groww position prices (#2173);
  Fyers symbols kept on a failed download (#2108).
- **@arsalanansari17** - a unique Kotak order tag per order (#2178).
- **@Azhagesan-dev (Azhagesan)** - Fyers TBT 50-level depth (#2122).
- **@samadarsh (Adarsh)** - the navbar overflow fix (#2119).

## [2.0.2.6] - 2026-09-23

### OpenScript and Chart Alerts Release

48 commits since 2.0.2.5, excluding automated frontend build commits. Full
notes: [version-2.0.2.6-released.md](releases/version-2.0.2.6-released.md).

**This release requires a database migration.** Run
`cd upgrade && uv run migrate_all.py` after pulling.

**Zerodha MCX quantity is now in units.** A script sending MCX orders through
`/api/v1/` on Zerodha must send 100 for one lot of CRUDEOIL, not 1, as on every
other broker. Re-download the master contract after upgrading (#1998).

### Highlights

- OpenScript arrives on `/trading`: a language for studies and strategies,
  written in a panel on the chart, compiled on every save, backtested in the
  browser beside the editor, and run on the server as one deployment per
  instrument and interval, with Pause, Stop and restart. A script can only name
  what the language gives it, so it has no way to make a network call or reach
  into the page.
- Chart alerts reach somebody who is not looking at the chart: a sound, a
  desktop notification, Telegram or WhatsApp chosen per alert, a log that
  survives the tab being closed, and firing when the price is reached rather
  than when the candle closes.
- The charting terminal moves from openalgo-charts 2.2.0 to 2.5.1, with chart
  arithmetic over instruments, saved workspaces, comparisons, replay and open
  interest studies.
- An unconfigured freeze quantity no longer refuses every scalping order on
  MCX, BFO and CDS, and five Noren-based feeds that could go silent while still
  answering heartbeats now reconnect.

### Added

- Scripts panel on the `/trading` right rail for writing OpenScript studies and
  strategies. Every save compiles and shows the diagnostic's code, line and fix
  against the line. Scripts live in `strategies/openscript/`, gitignored and
  inside the Docker volume, and are served as plain text, never as JavaScript.
  A study written here has its own section in the indicator picker, and its
  legend row opens its source.
- Backtest a strategy from the right rail, in the browser, on the chart's own
  instrument and interval, with equity and drawdown on one time axis.
- Run a compiled strategy on the server. Orders go through the platform's own
  order path, so the platform-wide analyzer setting decides where they go; a
  run whose destination changes while it holds a position stops and names what
  is open.
- Deploy one strategy on many instruments. Pause ends the process and leaves the
  position; Stop closes what the run holds and then ends it. A strategy left
  running comes back after a restart.
- Choose per alert how to be told: a sound and a desktop notification, both on
  by default and neither leaving the machine, and Telegram or WhatsApp, both off
  unless asked for. A channel that refuses names itself and the others still go.
- Fill values into an alert's message from the bar that fired it: `{{ticker}}`,
  `{{price}}`, `{{close}}`, `{{interval}}` and seven more. A placeholder spelled
  wrong is left as typed rather than blanked.
- Keep the alert log after the tab is closed. Each row names the channels that
  accepted the message; firings are kept for 90 days and Clear empties the log.
  Alerts are still evaluated by the chart that is open.
- Make an alert by right-clicking the chart at the price to watch: it is created
  there and then, once-only, on the instrument's tick. The toolbar's Alerts
  button opens the form for one that needs a condition, a trigger or an expiry.
- Chart arithmetic from the symbol search: `NIFTY/RELIANCE`,
  `2*CE25000 - CE25200` or a straddle as one live series. A computed chart is
  never tradeable.
- Saved chart workspaces, study templates, comparison symbols on price or
  percentage scales, replay across one chart or all of them, CSV export of the
  displayed bars and studies, and open interest studies (#2077).
- Delete or Backspace removes the drawing or alert under the pointer, taking an
  alert last because its line spans the pane.
- `average_price_basis` on a Kotak carried-forward position whose average is
  the overnight valuation rather than an entry price (#2061).
- A broker QA audit suite of 364 checks, run in sandbox and live modes (#2074,
  #2089).
- An `openscript` Claude Code skill that installs a script only after the
  pinned compiler accepts it, with three CI gates keeping it in step.
- `upgrade/migrate_alert_log.py`, idempotent and supporting `--status`.

### Changed

- Zerodha MCX quantity is counted in units, like every other broker, and the
  adapter converts to Kite's contracts at every boundary. A quantity that is not
  a whole number of contracts is refused rather than rounded (#1998).
- A new alert fires when the price is reached rather than at bar close. Bar
  close is still a field on the form, and an existing alert keeps its setting.
- A fired or expired alert's line is no longer drawn. Its row, state and record
  stay, so a once-only alert cannot fire again after a reload.
- An alert set on one timeframe is visible on the others for the same
  instrument, labelled with its interval and evaluated only there.
- The alert list moved from its modal to the right rail, with a Log tab.
- Dragging the chart pans through price as well as time; the choice is under
  Mouse drag in the Axes tab.
- Alert channels send at the same time rather than one after another.
- `/api/v1/whatsapp/notify` answers `"status": "error"` when a send reached
  nobody. The HTTP code is still 200.
- Historify and Strategy Builder charts are drawn with the OpenAlgo chart
  engine, with indicators, drawings and scroll-back history.
- Kotak history requests are paced at the measured 1 per second.
- OpenScript strategies run on engine 0.5.0, matching the browser compiler.
- Trader-facing wording follows the platform's vocabulary: the One-Click toggle
  says ON, an alert is Active, the trailing-stop readout on `/strategy` says
  trailing or pending. The vocabulary rules are written down in `CLAUDE.md`.

### Fixed

- An unconfigured freeze quantity returned a limit of 1, so the scalping
  terminal refused every order on MCX, BFO and CDS on every broker (#1998).
- The strategy wizard's underlying picker listed company names on cash and
  index exchanges, which resolved to nothing at run start (#1998).
- Zerodha close-all reported success when an exit was refused; it now names the
  symbols still held (#1998).
- Zerodha quotes left out best bid and ask size, so the option chain showed 0
  on every leg (#2045).
- Kotak valued a carried-forward position at the overnight settlement price
  rather than its cost where Kotak sends one (#2061).
- Kotak intraday charts failed with "History contains an invalid candle", and a
  lookback at the five-year horizon failed the whole pull (#2062, #2094).
- Flattrade, Shoonya, Zebu, Tradesmart and Definedge feeds could stay silently
  dead for a session while still answering heartbeats. Market data now has its
  own liveness clock (#2075, #2089, #2094).
- Delta Exchange read history dates as UTC and padded the future with flat
  synthetic bars (#2074).
- A deployment made where another was removed inherited its orders, fills and
  position (#2106).
- Every deployment showed the account's P&L as its own, and switching between
  live and analyzer mode silently stopped every idle strategy (#2103).
- A saved script did not appear in the indicator list until the page was
  reloaded.
- `BAJAJ-AUTO` and other hyphenated symbols could not be searched, picked or
  charted (#2091).
- A candle vanished for a few seconds after it closed.
- A dragged alert was stored at the pointer's raw price and kept a name quoting
  where it used to be.
- The paired WhatsApp owner was told their own username was not linked, and a
  send that reached nobody reported success.
- A chart alert refused by a channel showed a hardcoded guess instead of the
  server's reason.
- A position already squared off showed a Close button (#2064).
- A spoken approval window stayed open after its run was decided, cancelled or
  abandoned.
- `update.bat` misparsed on unescaped parentheses (#2080), and on Windows 11
  without WMIC reported a backup it had not made; `docker-run.bat` sized the
  container at its lowest tier.
- Historify charts crashed on monthly, quarterly and yearly intervals and opened
  empty on a store whose newest candle was days old.

### Dependencies

- `openalgo-charts` 2.2.0 to 2.5.1.
- `openalgo-script` 0.5.0 (npm, the OpenScript compiler), new.
- `openscript` 0.5.0 (PyPI, the OpenScript engine), new. Not yet in
  `requirements-nginx.txt`: on an Ubuntu server install it by hand after
  `update.sh`, as the release notes describe.
- The pinned `openalgo` SDK is unchanged at 2.0.5.

### Contributors

- **@marketcalls (Rajandran R)** - OpenScript on `/trading` end to end: the
  Scripts panel, the backtest panel, the server-side runner, deployments and
  deployment identity, engine 0.5.0 and the `openscript` skill; chart alerts:
  the stored log and its migration, per-alert channels, right-click creation,
  firing at the price and the fired-line option; openalgo-charts 2.2.1 through
  2.5.1; chart arithmetic, the chart workspace (#2077) and hyphenated symbols;
  Historify, Strategy Builder and agent charts on the OpenAlgo engine; Zerodha
  bid and ask size (#2045); Kotak carried-forward valuation (#2061); the
  WhatsApp notify fixes; the spoken approval window; the installer fixes; the
  wording sweep.
- **@Kalaiviswa** - Zerodha MCX quantity in units, with the freeze quantity and
  underlying picker fixes (#1998); Kotak history repair and pacing (#2094,
  #2062); the heartbeat-without-ticks watchdog for Flattrade (#2089, #2075),
  Shoonya, Zebu, Tradesmart and Definedge (#2094); Delta Exchange IST history
  (#2074); the broker QA audit suite (#2074, #2089).
- **@anishkun (Anish kunda)** - no Close button on a position already squared
  off (#2064).
- **@nimchand87** - escaped parentheses in `update.bat` (#2080).

## [2.0.2.5] - 2026-09-14

### Voice Agent Release

29 commits since 2.0.2.4, excluding automated frontend build commits. Full
notes: [version-2.0.2.5-released.md](releases/version-2.0.2.5-released.md).

**This release requires a database migration.** Run
`cd upgrade && uv run migrate_all.py` after pulling.

### Highlights

- The agent at `/agent` gains a third surface beside chat and chart: a spoken
  one. The speech model hears and speaks and decides nothing; every answer it
  reads out comes from the model configured at `/agent/config`, through the same
  toolkits, the same risk guard and the same audit rows a typed question goes
  through. No audio passes through the server.
- Order placement by the agent is now opt-in. It shipped on, so a fresh install
  could reach an order tool by typing a sentence with nobody having chosen that
  (#2036).
- The charting terminal moves from openalgo-charts 2.1.7 to 2.2.0, exposing all
  85 drawing tools.
- The 5paisa XTS, Tradejini and 5paisa feeds survive a full symbol book, and
  Kotak depth payloads stop the trading chart polling REST (#2038, #2042, #2044).

### Added

- Voice surface on `/agent` and `/agent/config`, configured per installation
  with the provider credential stored in the database. `Permissions-Policy`
  relaxes `microphone` to `self` only while voice is enabled; an operator who
  sets `PERMISSIONS_POLICY` explicitly still owns the whole string.
- Every finalised spoken line is recorded under a `transcript` phase and
  rendered in the thread beside the messages a delegated turn produces. The
  first line of a session opens the thread, so a spoken-only exchange is no
  longer unreachable once it ends.
- A voice session with nobody speaking for three minutes hangs up, since an open
  microphone is billed for as long as it is open. The interval is a setting.
- The agent's spoken name defaults to Vega, chosen to sit far from an order
  instruction phonetically. An operator's own name is left alone.
- `upgrade/migrate_agent_voice.py` and
  `upgrade/migrate_agent_voice_phrase_removal.py`, both idempotent and both
  supporting `--status`.

### Changed

- Upgrade `/trading` to openalgo-charts 2.2.0 and expose all 85 drawing tools,
  including advanced channels, pitchforks, Fibonacci and Gann geometry,
  wavefronts and manual patterns. Saved drawing IDs and version 2 documents
  remain compatible.
- Drawing menu labels and glyphs follow the installed package through generated
  metadata, keeping the drawing renderer lazy. Registry checks catch omitted
  tools and stale metadata during future upgrades.
- Notes, balloons, comments, signposts, price notes and tables use the existing
  content editor. Tables explain column separators and multiline row entry.
  Font colours reach the rendered letters; content edits preserve table grids
  and theme defaults. Editors show only controls supported by each tool.
- The TPO chart display defaults to letters rather than letters and blocks. A
  stored choice is kept.
- The Objects button on the `/trading` right rail is a glyph in the same 32px
  box as every other panel, instead of its label spelled down the rail.
- The spoken approval phrase is removed. An order is approved by answering a
  full read-back, decided server-side, rather than by a configured secret word
  that had to be remembered, was read aloud by the speech model, and was written
  to the audit trail in plaintext.
- Every message the voice surface can put in front of someone names the cause
  and the next action in plain words, on the browser half too. No status codes,
  no protocol terms. The rule is recorded in `CLAUDE.md` under Conventions.
- Refresh the custom chart indicator skill and generated API index for 2.2.0.

### Fixed

- Restore **Time Price Opportunity** and **Session Volume Profile** in the
  `/trading` chart-type menu. Both can be selected again, with their existing
  settings, saved layouts, live updates and intraday interval handling.
- A spoken order request resolved the contract and then announced the order
  without calling the tool, so no pause, no approval prompt and no order, while
  the trader had just been told one was on its way.
- The voice surface could not draw. A spoken turn renders on screen exactly as a
  typed one does, so withholding `render_ui` removed the half of the answer the
  surface was designed around. `render_ui` also draws figures the operator
  supplied in their own message, titled so they cannot be mistaken for an
  account.
- The thread sidebar only ever listed chat threads, making every past voice
  conversation unreachable, and a spoken thread rendered typed turns above
  earlier speech.
- 5paisa XTS sent one blocking HTTP POST per symbol, so a 1000-symbol startup
  was 1000 sequential round-trips and every reconnect replayed the book the same
  way. Subscriptions are batched into one request per mode; every LTP and depth
  unsubscribe had been targeting the quote feed, and the tick filter compared an
  int against a string so it dropped every depth tick (#2042).
- 5paisa XTS `unsubscribe()` called `disconnect()` on every invocation, so
  dropping one symbol killed the feed for every other subscribed symbol, with
  nothing able to bring it back (#2042).
- Kotak dropped `ltp` from quote and depth payloads when the price was zero, and
  suppressed the mode 2 publish entirely. The trading chart subscribes depth
  alone for tradeable symbols, so a payload without the key read as "keep
  polling" and nothing could ever clear the REST fallback (#2038).
- Tradejini re-sent the complete symbol list once per symbol change, since a
  subscribe replaces the server-side list rather than appending to it. Feed
  syncs are coalesced into one request per feed (part of #1350, #2044).
- The 5paisa `last_snapshot` cache was never pruned, so it grew for the life of
  the Gunicorn worker and resurfaced stale prices on re-subscribe and across the
  3 AM token rollover (#2044).
- Ctrl+C on the development server printed a scheduler traceback every five
  seconds and needed several presses. Six APScheduler instances were never
  stopped, the websocket proxy thread was non-daemon with its cleanup registered
  through `atexit`, and the health collector slept its whole sampling interval
  in one call.
- The LiteLLM pydantic serializer warning no longer prints on every `chatgpt/`
  plan turn.
- Replace the retired YouTube subscriber badge in the README, and sync SDK pin
  references to 2.0.5 across the API and MCP architecture documentation (#2050).

### Contributors

- **@marketcalls (Rajandran R)** - the voice surface and everything that
  followed it, including order placement made opt-in (#2036), the removal of the
  spoken approval phrase and its audit-trail leak, spoken orders that place
  rather than being announced, drawing from the voice surface, transcripts
  captured and threaded, the idle hangup, the plain-language voice errors and
  the two migrations; openalgo-charts 2.1.8, 2.1.9 and 2.2.0 with the generated
  drawing metadata; TPO and session volume profile restored, the TPO letters
  default and the Objects rail icon; the Ctrl+C shutdown fix; the LiteLLM
  warning filter.
- **@Kalaiviswa** - 5paisa XTS subscription batching and the unsubscribe
  teardown, Kotak `ltp` in quote and depth payloads (#2038), Tradejini feed sync
  coalescing (part of #1350) and the bounded 5paisa `last_snapshot` cache
  (#2042, #2044).
- **@Ayush7614** - SDK pin references synced to 2.0.5 in the documentation
  (#2050).

## [2.0.2.4] - 2026-09-11

### Charting Profiles and Broker Correctness Release

37 commits since 2.0.2.3, excluding automated frontend build commits. Full
notes: [version-2.0.2.4-released.md](releases/version-2.0.2.4-released.md).

### Highlights

- The charting terminal moves from openalgo-charts 2.0.2 to 2.1.7 across four
  engine upgrades, adding TPO and session volume profiles, a per-pane Objects
  panel and the engine's data loading controller.
- The Upstox V3 migration is complete, with CAS data, shared rate limiting and
  WebSocket leak fixes (#2028).
- Kotak market data now streams over SFeed with per-data-centre routing (#2016).
- GTT history appears in the order book, and sandbox GTT no longer reports 501.

### Changed

- `/trading` drawings extend into empty chart space: a trend line, rectangle or
  freehand stroke that reaches past the latest candle or before the first loaded
  bar keeps its preview and commits where it was drawn, instead of disappearing
  mid-gesture. Magnet snapping still requires an actual candle, and saved
  drawings load unchanged.
- Mouse and pen plot drags pan time and price by default. Horizontal-only
  panning remains optional and preserves price autoscale; existing saved
  preferences stay intact. Dragging the time axis left expands candle spacing
  and dragging right compresses it. The bottom controls include Reset view, and
  Axes settings retain the default visible-bar preference.
- The profile entries were removed from the chart type menu, where they did not
  belong, now that profiles are their own studies.

### Fixed

- Upstox reported tick size in paise rather than rupees, so every tick-derived
  value was off by a factor of a hundred (#2026).
- The Upstox synthetic daily candle was stamped in host local time rather than
  IST, placing it on the wrong day for anyone not running in IST (#2030).
- Upstox multiquotes never populated `prev_close`, breaking percentage-change
  reporting wherever it was displayed (#1725).
- Kotak holdings did not report `average_price` (#2001), and tradebook fills
  were keyed on `order_timestamp` instead of `fill_timestamp`, losing per-fill
  `trade_id` (#2007).
- Samco kept reconnecting after a rejected session token (#2035), and a
  Flattrade WebSocket close stalled the reconnect (#1965).
- Groww tradebook prices are reported in the rupees Groww actually sends (#1995).
- Holiday checks now apply the requested date range (#1938).
- The central CORS policy is applied to blueprint decorators, which were
  bypassing it (#1927).
- Ctrl+C on the development server stops the health collector and releases its
  sessions before exit, so a stopped instance no longer keeps writing to
  `health.db` (#2031).
- `/trading` keeps price and volume isolated during replay when a periodic
  history refresh or an older history page completes. Leaving replay restores
  the updated live session. A refresh from an earlier symbol, interval or load
  is discarded, and a destroyed terminal cannot restart its refresh timer.
- Symbol loads that finish after switching instruments or closing a pane no
  longer overwrite the active history or rebuild a destroyed chart.
- Older history pages discard obsolete symbol, interval and chart responses
  without exhausting the new session or releasing another page's loading state.
- Closing a pane during interval lookup no longer starts its WebSocket and
  polling timer after teardown.
- Custom indicators wait for concurrent registration to finish before they are
  added or restored, preventing missing indicators during pane startup.
- Negative Net GEX values are abbreviated with K/L/Cr suffixes (#1911); SIP
  inputs are validated before prices load (#1884); backtester controls are
  labelled for assistive technology (#1877); the Docker installer no longer
  starts a container from a failed build (#2005).

### Security

- Cleared every open Dependabot advisory on the lockfiles. `npm audit` and the
  Python resolve both report no known vulnerabilities.
- GitPython raised to 3.1.62 (advisories through 3.1.58 cover config-injection
  RCE, arbitrary file read and git-directory creation). It arrives transitively
  through streamlit in the opt-in `analysis` group, so it never reaches a
  production install; the floor in `pyproject.toml` keeps the lockfile clear.
- maplibre-gl forced to 6.9.0 for the `DOM.sanitize()` XSS bypass. It is pulled
  in only to satisfy the `plotly.js` peer dependency of `react-plotly.js`; the
  app renders through `plotly.js-dist-min`, so the vulnerable code was never in
  the shipped bundle and is still absent from it.
- svgo raised to 4.1.0 (`removeScripts` sanitizer bypasses), vitest and
  `@vitest/mocker` to 4.1.11 (path traversal via the mocker redirect), and
  colord to 2.10.0 (slow rejection of malformed colour strings). All four are
  build and test tooling, not runtime code.

### Dependencies

- `openalgo-charts`: 2.0.2 to 2.1.7
- The pinned `openalgo` SDK: 2.0.3 to 2.0.5, with `requirements-nginx.txt`
  realigned after it was left a version behind
- `docker/login-action`: 3 to 4.5.2 (#1719)

### Contributors

- **@marketcalls (Rajandran R)** - release management; the charting terminal
  through four engine upgrades, TPO and session volume profiles, the pane
  Objects panel, the data loading controller and replay isolation; GTT history
  in the order book; ordered shutdown on Ctrl+C (#2031); clearing every open
  Dependabot advisory; the `chart-indicator` skill regeneration and its CI gate.
- **@Kalaiviswa** - the Upstox V3 migration and the Flattrade reconnect stall
  (#2028, #1965); Kotak SFeed market data (#2016); the Upstox daily candle
  stamped in IST (#2030); the Samco reconnect loop (#2035).
- **@arsalanansari17** - tradebook fills keyed on `fill_timestamp` with per-fill
  `trade_id` preserved (#2007); Kotak average price on holdings (#2001).
- **@anishkun (Anish kunda)** - Upstox tick size normalized from paise to rupees
  (#2026), and the root-cause analysis on #2029.
- **@linuxsmiths** - Upstox multiquotes never populating `prev_close` (#1725).
- **@nightcityblade** - holiday checks applying the requested date range (#1938).
- **@WilliamK112 (Ching Wei Kang)** - central CORS policy applied to blueprint
  decorators (#1927).
- **@vibecoding-skills (Harsh Dattani)** - Groww tradebook prices in rupees
  (#1995).
- **@srajbr (Samiran Raj Boro)** - negative Net GEX abbreviations (#1911).
- **@siddharthg2309 (Siddharth Gouthaman)** - SIP input validation (#1884).
- **@hafzism (Hafeez)** - backtester control labelling (#1877).
- **@aravindgandavadi (Aravind Gandavadi)** - the Docker installer no longer
  starting a container from a failed build (#2005).
- **@Mr-Neutr0n (hari)** - frontend test coverage for the Footer (#1964).
- **@Pragitics (Pragit R V)** - the strategy-builder Greeks tab awaited rather
  than queried synchronously (#1903).
- **@santhiprakash (Santhi Prakash)** - README quick-contribution example
  aligned with Conventional Commits (#1935).

## [2.0.2.3] - 2026-09-06

### Strategy Module, Agent and Charting Release

217 commits since 2.0.2.2. Full notes: [version-2.0.2.3-released.md](releases/version-2.0.2.3-released.md).

---

### Highlights

- **Strategy Module and RMS at `/strategy`** - multi-leg options strategies with stop loss, target and trailing stop per leg and in aggregate, driven by the live tick feed. Two kinds share one engine: `batch` enters and exits every leg together, `signal` moves one leg per alert, so a TradingView alert can trade a single leg. Kill switch flattens, crash recovery and checkpointing survive a restart mid-run, and the books are served from the broker rather than from stored rows
- **A broker-agnostic risk core in `services/risk/`** - decides stops, targets, trailing and aggregate limits, and performs no I/O of any kind, so it is exercised by golden vectors rather than a running platform. The four defects in the evaluator it replaced are each pinned by a test marked `PORTED DEFECT`
- **Order-path safety** - a claim is written under the same lock that checks it and before dispatch, a fill is matched to its order rather than to its leg, and a caller that has already resolved the pipe says so, so an analyzer toggle mid-run cannot send live exits to the sandbox. A stop whose exits were refused leaves the run open and managed
- **The OpenAlgo Agent at `/agent`** - an LLM assistant wired to OpenAlgo's service layer, reading order book, positions, holdings, funds, quotes, history, indicators, Greeks and payoff diagrams, and placing orders only when the operator turns trading on. Runs on any LiteLLM provider, or on a ChatGPT Plus or Pro subscription by OAuth device flow (#1997)
- **Charting terminal on openalgo-charts 2.0.2** - a bottom dock for orders, positions, trades and GTT across every symbol; one-click trading as an explicit armed mode, off by default; watchlist and option chain side panels; and a chart-side agent panel
- **Kotak Neo historical data** - the plugin previously served none. Now 1m to 30m, 1h, D and W across NSE, BSE, NFO, BFO, NSE_INDEX and BSE_INDEX, as a direct REST integration. MCX and CDS are refused by the broker and error clearly rather than returning an empty series (#2008, #2010)
- **Broker fixes** - Fyers HSM authentication timeout (#1950), Shoonya socket and thread leak (#1988), mstock subscribe recovery (#1983, #1974), Upstox order-type price fields (#1966), Flattrade order socket evicting the feed (#1961)

---

### Charting Terminal

- **One-click trading is now an explicit armed mode, and it is off by default.**
  A click on the chart used to send a live market order with no confirmation and
  no way to switch that off. Disarmed, the same click opens an order ticket
  prefilled with what the chart would have sent. Arming gates new risk only:
  closing a position, cancelling an order and dragging one to a new price work
  either way.
- **A bottom dock shows orders, positions, trades and GTT across every symbol.**
  Working orders and the open position previously existed only as lines on the
  charted symbol. Rows update live from the account order stream and reconcile
  against the broker book. Cancel, modify and per-position close act on one row;
  cancel all and close all sit behind a confirmation. Every write refuses while a
  pane is replaying.
- **A drawing tool can stay armed.** A padlock beside the magnet keeps the tool
  after a drawing instead of returning to the cursor.
- **The Delete key removes the selected drawing**, and brings duplicate and
  arrow-key nudge with it. The host never asked the drawing tier what a key
  meant, so only the rail button worked.
- **Alt+V and Alt+H arm the vertical and horizontal line tools only.** Both were
  bound twice, so one press moved a grid line and armed a tool. The grid stays on
  the toolbar button and the right-click menu.
- **A double-click on the chart no longer resets the view.** Reset fits every
  loaded bar, which lands on the oldest one and woke the history loader, so the
  gesture quietly fetched another page. It now maximizes the pane under the
  pointer, and a second press puts the stack back. Reset stays on the toolbar
  button, the right-click menu and Home. Double-clicking a text drawing still
  opens its editor.
- **Upgraded to openalgo-charts 2.0.2** from 1.9.2. Drawings saved by the old
  version are upgraded on load, with their text, styling and Fibonacci ratios
  intact.
- **CRYPTO is treated as a derivative segment**, so a Delta Exchange contract is
  offered NRML rather than CNC and takes quantity in lots.
- **The user guide gains a chapter for the terminal**, covering one-click, the
  dock, drawing tools and every keyboard shortcut:
  [32 - Charting Terminal](userguide/32-charting-terminal/README.md).

### WebSocket Proxy

- **A depth subscription is read under either key.** The proxy read the requested
  book depth from `depth` only, while the chart library sent `depth_level`, so a
  client asking for 20, 30 or 50 levels was served 5 with no error.

### Brokers

- **Kotak Neo serves historical data.** `get_history` was a placeholder returning
  an empty frame and the interval lists were empty. Now 1m, 3m, 5m, 10m, 15m,
  30m, 1h, D and W across NSE, BSE, NFO, BFO, NSE_INDEX and BSE_INDEX, as a
  direct REST integration on the shared pooled client rather than an SDK wrapper.
  Paced at four requests per second against a measured ceiling of five, with an
  empty range recognised as a 400 fault rather than treated as a failure
  (#2008, #2010).
- **MCX and CDS have no Kotak historical data.** The broker refuses both segments
  outright, so the request errors clearly instead of returning an empty series
  that would read as a market holiday. Quotes, depth, orders and streaming are
  unaffected.
- **Kotak account data** - positions backfill LTP via batched multiquotes
  (#1973), realized P&L is reported for fully-closed positions (#1971),
  `availablecash` reports cash only (#1955), and the scripmaster fallback check
  uses a ranged GET instead of HEAD (#1730).
- **Fyers** HSM WebSocket authentication timeout resolved (#1950).
- **Shoonya** abandoned WebSocket clients no longer leak sockets and threads
  (#1988), and `get_history` raises on session errors instead of returning an
  empty success (#1952).
- **mstock** recovers dropped subscribes and stands down on dead tokens (#1983),
  with corrected order handling and the one-off quote socket closed on every exit
  path (#1974).
- **Upstox** sends price and trigger price only where the order type allows
  (#1966).
- **Flattrade** order socket no longer evicts the market-data feed (#1961).

### Dependencies

- **New**: `litellm==1.99.0`, `agno==3.0.5`, `ddgs>=9.16.0`, all for the Agent
- `openalgo-charts`: **1.8.2** to **2.0.2**
- Docker base images moved from EOL bullseye to trixie (#2004)
- npm and pip advisories flagged by Dependabot patched (#1968)
- The pinned `openalgo` SDK stays at **2.0.3**

### Contributors

- **@marketcalls (Rajandran R)** - release management; the Strategy Module and RMS including the risk core, signal mode, webhook, scheduler, crash recovery and order-path safety (#1976); the OpenAlgo Agent with ChatGPT subscription support (#1997); the charting terminal upgrade to openalgo-charts 2.0.2 with the bottom dock, armed one-click trading and side panels; Kotak Neo historical data (#2008, #2010); retirement of the legacy `/strategy` module
- **@Kalaiviswa** - Fyers HSM authentication timeout (#1950); Shoonya socket and thread leak (#1988) and `get_history` session errors (#1952); mstock subscribe recovery (#1983) and quote socket cleanup (#1974); Upstox order-type price fields (#1966); Flattrade order socket and Kotak multiquote batching (#1961); Flow strike offsets and QA fixture cleanup (#1953); underlying picker on cash exchanges (#1989); Kotak follow-ups (#1985); Dependabot advisory patches (#1968)
- **@arsalanansari17** - Kotak LTP backfill via batched multiquotes (#1973), realized P&L for closed positions (#1971), `availablecash` as cash only (#1955), ranged GET for the scripmaster check (#1730)
- **@aravindgandavadi (Aravind Gandavadi)** - Docker base images from EOL bullseye to trixie (#2004)

## [2.0.2.2] - 2026-08-29

### Stability and Security Release

143 commits since 2.0.2.1. Full notes: [version-2.0.2.2-released.md](releases/version-2.0.2.2-released.md).

---

### Highlights

- **The eventlet boundary closed** - the "first order works, next one hangs the app" reports (#1402, #1473, #1569) were four defects: a real thread contending on a green lock, a green logging handler lock, `PRAGMA busy_timeout` waiting inside C while holding the hub, and `run_coroutine_threadsafe` never waking its caller
- **Broker credentials swept out of the logs** - 73 bare `logging.getLogger()` call sites bypassing redaction across 30 plugins, credentials interpolated into messages in 12 plugins, 35 sites leaking a secret inside a URL, payload, headers dict or exception message, and a defect in the `Bearer` pattern itself
- **Dhan symbol mapping routed orders to the wrong instrument** - 8,642 security ids resolved to two contracts each, and equity symbols ignored `SEM_SERIES` so an order could reach a warrant (#1929, #1930)
- **User chart indicators, loaded at runtime** - drop a `.js` file in `strategies/indicators/` and it appears in the `/trading` picker. No build step, no Node.js, no restart (#1923)
- **Motilal Oswal repaired and modernised** - every endpoint on its documented version, smart orders that can see a position, and four WebSocket leaks closed (#1912)
- **GTT extended to Angel One, Fyers and Upstox** (#1922)
- **Flow nodes stop acting on data they do not have** - conditions answered on failed broker reads, an errored condition settled a gate into a real order, and `httpRequest` had two injection paths
- **A fresh install clones 20 MB instead of 276 MB** - 165 MB of committed compression artifacts removed and all clone paths made partial (#1896, #1897, #1898)

---

### New Features

- User chart indicators in `strategies/indicators/*.js`, served by `blueprints/custom_indicators.py` and loaded after the built-in tier, with in-browser validation (#1923)
- Charting terminal: market replay, a settings dialog rendered from the engine schema, chart sync groups, a warm-load history cache, drawing undo and redo, and an indicator browser with categories, favourites and recents
- GTT order support for Angel One, Fyers and Upstox, each registering itself by shipping `api/gtt_api.py` plus `mapping/gtt_data.py` (#1922)
- Every Flow order field accepts a `{{reference}}`, not just `symbol`
- Flow schedule trigger exposes its market-hours window and calendar exchange; interval schedules anchor to the clock with `FLOW_INTERVAL_ALIGN_OFFSET`
- Flow supports MCX commodity options and leg-by-leg multi-leg baskets (#1904)
- Flow defaults to NRML on NFO, BFO, CDS, BCD, MCX, NCDEX and NCO rather than storing MIS on every node (#1909)
- TradeSmart tags placed orders as `openalgo` and gives quotes their own 100/sec budget (#1928)
- Motilal Oswal order-update WebSocket adapter, bringing `_BROKER_FACTORIES` to 17 (#1912)
- `chart-indicator`, `flow-builder` and `verify` skills

### Stability Fixes

- Four eventlet boundary crossings fixed via `utils/real_threading`, `Handler.createLock` patching, a green-thread callback drain and a Python-side SQLite lock retry (#1402, #1473, #1569)
- Subscribe acks resolve immediately instead of waiting out a 12-second timeout; proxy error replies now echo `request_id`
- Motilal Oswal: market-data socket pooled per session, cold-start registration race, duplicate poll threads and unbounded tick caches (#1912)
- Dhan `unsubscribe()` reaches the broker instead of only clearing local tracking; `dhan_sandbox` stops sending the invalid `RequestCode: 0` (#1924)
- A silent feed logs at debug rather than warning every two minutes outside market hours
- Test suite database isolation no longer depends on module import order

### Security Fixes

- Broker loggers routed through `get_logger` so `SensitiveDataFilter` applies: 73 call sites in 60 files across 30 plugins
- Credential values removed from log messages in 12 plugins, and from URLs, payloads, headers dicts and exception messages at 35 sites in 15 plugins (#1854, #1855)
- `SensitiveDataFilter` Bearer pattern extended to composite credentials, `cookie` added to the key alternation, and `utils/logging.py` given its first tests
- `CORS_ENABLED=FALSE` disables CORS instead of falling through to the flask-cors `origins="*"` default; the enabled-but-unconfigured case fails closed (#1848)
- Client error reports no longer persist a reset-password token or broker OAuth code into `log/errors.jsonl`, sanitized on both boundaries (#1851)
- The frontend fails a mutating request rather than sending it with no CSRF token
- Password login clears the session before writing any authenticated value

### Platform Fixes

- Option resolver validates the strike interval and option type, so a `strike_int` of 0 or an option type of "CALL" is refused rather than returning the put strike (#1829)
- Sandbox position book, MIS square-off and T+1 settlement boundaries resolved in the database clock rather than naive local time (#1789, #1801)
- Sandbox serializes concurrent same-symbol position updates (#1808)
- An out-of-range `SESSION_EXPIRY_TIME` falls back rather than silently disabling the MIS square-off
- `get_history()` rejects an unsupported source at the entry point (#1826); market calendar helpers return 400 for a non-string date (#1824)
- Multi-option Greeks batch state keyed by leg index (#1819)
- Frontend rate limiter expires calls at the window boundary (#1830)
- Navigation links declare `aria-current="page"` (#1833)
- Frontend compression artifacts generated at startup rather than committed, and all install paths use `--filter=blob:none` (#1896, #1897, #1898)
- Ten routine startup log lines moved from INFO to debug
- CI runs `backend-test` on Python 3.12, 3.13 and 3.14 and the frontend jobs on Node 20, 22 and 24 (#1894)

### Flow Fixes

- `priceCondition`, `positionCheck` and `fundCheck` check the broker response status, so a 401 no longer reads as LTP 0.0 with `status: success`
- An errored condition leaves its gate pending instead of settling it to `False` and driving a real order
- A condition reachable by two paths runs once; gates honour `inputCount`
- `timeWindow` crosses midnight; `waitUntil` over 30 minutes points at a schedule trigger
- Websocket subscriptions are tracked per workflow and released on deactivate or delete; a specific-mode `unsubscribe` no longer falls through to `unsubscribe_all`
- `httpRequest` resolves its URL once and after parsing, closing two injection paths
- Broker rejections surface their real reason instead of "node failed"
- Import format docs corrected on gate wiring, `marketHoursOnly`, `days`, strike offset ranges and `optionsMultiOrder.strategy`

### Broker Fixes

- Dhan: master contract gated on `SEM_SEGMENT`, NSE segment M mapped to NCO, symbols built from `SEM_SERIES` and `SEM_STRIKE_PRICE`, `securityId`-first position matching, and the inverted INTRADAY reverse mapping. **Breaking: 7,190 NSE equity symbols gain a series suffix** (#1929, #1930, #1932)
- Shoonya: `GetQuotes` refuses a quote echoing a different instrument, measured at 9% of replies on the live API (#1904)
- Angel and Zerodha: holdings return LTP and average price, and one null row no longer fails the whole call (#1917, #1919)
- Flattrade: pledged holdings reported as collateral from the `collateral` field rather than `brkcollamt` (#1936)
- Motilal Oswal: endpoints on their documented versions, correct API key and secret convention, client code persisted from the TOTP page, smart orders matching on `symboltoken` (#1912)

### Documentation

- Broker plugin counts synchronised to 36 across 17 files, the FAQ, the devsprint guide and the design docs (#1844, #1906, #1910)
- Documentation-only contribution workflow (#1846), completed CONTRIBUTING table of contents (#1883), contributor test commands aligned with CI (#1841), corrected frontend build and Node guidance (#1842), obsolete `/react` routes replaced (#1840)
- The eventlet boundary rules recorded in CLAUDE.md, both directions, with the threads that are genuinely real named
- Sandbox margin PRD states that short options are not SPAN margined (#1795)

### Dependencies

- `openalgo-charts`: **1.6.0** to **1.8.2**, pinned exactly rather than with a caret
- `zmq==0.0.0` removed from all three dependency lists: a placeholder package shipping no code, with `pyzmq` already pinned (#1895)
- No other Python dependencies changed; the pinned `openalgo` SDK stays at 2.0.3

### Contributors

- **@marketcalls (Rajandran)** - release management; eventlet boundary sweep and regression suites (#1402, #1473, #1569); broker credential redaction across 30 plugins; Dhan master contract, symbol construction, NCO and unsubscribe (#1929, #1930, #1932, #1934); runtime-loaded chart indicators (#1923); charting terminal 1.6.0 to 1.8.2 with replay, settings, sync, history cache and the indicator browser; Flow node-contract audit, payload-driven order fields and clock-anchored schedules; sandbox clock boundaries; Flattrade collateral (#1936); repository size work (#1896, #1897, #1898); Motilal Oswal WebSocket pooling; CI version matrix (#1894); test isolation; three new skills
- **@Kalaiviswa** - Motilal Oswal plugin repair (#1912); GTT for Angel One, Fyers and Upstox (#1922); Angel and Zerodha holdings (#1917, #1919); Dhan PRs (#1932, #1934); TradeSmart tagging and quote budget (#1928); Flow MCX options, multi-leg baskets and NRML defaults (#1904, #1909); Shoonya wrong-instrument quote guard
- **@santhiprakash (Santhi Prakash)** - sandbox position-book session boundary (#1789), MIS square-off boundary (#1801), concurrent position updates (#1808), Historify index cleanup (#1803)
- **@siddharthg2309 (Siddharth Gouthaman)** - history source allowlist (#1875), client error URL sanitization (#1886), `aria-current` navigation (#1880), option chain view mode coverage (#1876)
- **@solstxce** - API key redaction in core service logs (#1914), credential removal from broker logs (#1916)
- **@nightcityblade** - client errors for invalid calendar dates (#1861), CONTRIBUTING table of contents (#1883)
- **@WilliamK112 (Ching Wei Kang)** - documentation-only contribution workflow (#1907), rate limiter window boundary (#1868)
- **@ANONYMOUSZED-beep (Arun)** - `CORS_ENABLED=FALSE` honoured (#1860)
- **@Narasimha722 (NarasimhaReddy)** - option resolver strike interval and option type validation (#1829)
- **@Pragitics (Pragit R V)** - multi-option Greeks batch state by leg index (#1885)
- **@Meraj-08 (Md Meraj Alam)** - contradictory broker plugin counts eliminated (#1906)
- **@K-PRAGALATHAN (PRAGALATHAN K)** - history format script converted to pytest coverage (#1887)
- **@NavadeepDj (NavadeepDJ)** - type hints for the data schema validators (#1864)
- **@suhaslord (Suhas)** - contributor test commands aligned with CI (#1889)
- **@thaildhe172591 (Luu Thai)** - frontend build-artifact and Node guidance (#1863)
- **@yiheng-kkk** - obsolete frontend routes replaced (#1867)
- **@PadmaBalajiL (Padma Balaji Leelavinodhan)** - devsprint participants (#1814)
- **@cracker314** - devsprint participants (#1817)

---

## [2.0.2.1] - 2026-08-21

### Flow Release

25 commits since 2.0.2.0. Full notes: [version-2.0.2.1-released.md](releases/version-2.0.2.1-released.md).

---

### Highlights

- **Flow QA audit remediation** - one production QA audit and three re-audits validated finding by finding against source, then closed across triggers, the scheduler lifecycle, execution reporting, node contracts, the editor, the import format and the generated documentation
- **Logic gates repaired** - a `False` input never reached an AND/OR/NOT gate, so OR behaved like AND, NOT could never fire, and the result depended on traversal order
- **The editor stopped losing work** - a failed fetch rendered a blank canvas that the next save wrote over the real graph, clicking Activate discarded unsaved edits, and a save race let Run Now execute a revision the user was no longer looking at
- **Typed fields replace hand-written JSON** on the Indicator and Margin Calculator nodes, with Margin gaining a leg editor and lot-based quantity
- **Order nodes fail on unresolved variables** instead of placing a successful order for the wrong size at the wrong price type
- **Charting terminal: 20 to 91 built-in indicators** across `openalgo-charts` 1.1.0 and 1.2.0, with search in the indicator menu
- **The endless "Loading new version" reload loop** ended, along with the unsafe `Vary`-less asset representations behind it
- **Migrations got the app's 15-second SQLite lock timeout**, which they had never had

---

### New Features

- Flow Indicator node renders each indicator's real parameters as typed fields, generated from the `openalgo.ta` signatures
- Flow Margin Calculator gains a repeatable leg editor with lot-based quantity for NFO and BFO, backed by a batched `POST /flow/api/symbol-lotsizes`
- Flow execution history is bounded by `FLOW_EXECUTION_RETENTION_COUNT` (500) and `FLOW_EXECUTION_RETENTION_DAYS` (30)
- `reconcile_scheduler_jobs()` and `restore_price_alerts()` run at startup, so Flow triggers survive a restart and stale jobs are cleared
- Charting terminal indicator menu has a search box, filtering on display name and id
- `GET /python/api/exchanges` serves session windows from the market calendar DB
- Home page "One platform, many desks" section, with counts read from the code
- Devsprint contributor prep guide (#1804)

### Flow Fixes

- Price Alert node evaluates the editor's own condition vocabulary; a monitor-fired run carries the trigger price rather than re-fetching a quote
- Condition results are delivered into logic gates instead of being filtered by the branch taken
- Condition nodes return an error rather than a substituted `false`; `timeCondition` keeps its seconds
- Order-defining fields are checked for unresolved `{{references}}` before the broker call
- Modify Order reads the live order and changes only what was supplied; its editor default no longer ships exchange and action
- Close Positions honours its symbol/exchange/product filter; HTTP Request parses headers, supports PATCH, reads a millisecond timeout capped at 60s and refuses non-http(s), loopback, private, link-local and reserved destinations
- Fund Check and Position Check fail closed; Delay is capped at 300s
- One-shot triggers are spent only when the workflow actually ran, and clear `is_active` when consumed
- Duplicate-run guard is an atomic try-acquire; a node returning error stops its branch and marks the run failed
- Activation persists before registering and rolls back on failure; the API key is no longer pickled into the jobstore
- Output variable names on nine node types are persisted rather than shown as a fallback
- Basket Order and Margin node subtitles count the fields the editor actually writes
- `flow_workflows.api_key` migration ships for existing installations; `create_execution` stamps `started_at` and history orders by id
- Both Flow monitors release their pools, threads and bus subscription at exit
- Webhook lookups cache the workflow id rather than a detached ORM instance; secret rotation evicts the cache

### Platform Fixes

- Endless "Loading new version" reload loop, and `/assets/<file>` serving three representations of one URL with no `Vary` header (#1807)
- Forced upgrade header removed from `change-domain.sh` and the Ubuntu server design doc sample (#1807)
- Migrations use the same `PRAGMA busy_timeout=15000` as the app, via `upgrade/_pragmas.py` (#1726)
- `/api/v1/telegram` write endpoints repaired and `/notify` gated (#1577)
- MCP loopback health probe honours `MCP_LOOPBACK_URL` (#1441)
- Order latency recorded for routes outside the RESTX API (#1805)
- `/python` schedule prefill no longer cuts NFO and BFO strategies off ten minutes early

### Broker Fixes

- TradeSmart: WebSocket lifecycle aligned with its Noren siblings, interruptible heartbeat, close frames told from faults, rate limits corrected to 10/sec and 120/min, bulk quotes served from the WebSocket feed (#1805, #1802)
- Delta Exchange: the pooled feed stays alive after the last unsubscribe, so an option chain keeps delivering ticks across an expiry or strike change (#1799)

### Dependencies

- `openalgo-charts`: **1.0.29** to **1.2.0** (20 to 91 built-in indicators, VWAP and CPR session anchoring, frontend only)
- No Python dependencies changed

---

## [2.0.2.0] - 2026-08-14

### Brokers and Options Release

58 commits since 2.0.1.9. Full notes: [version-2.0.2.0-released.md](releases/version-2.0.2.0-released.md).

---

### Highlights

- **HDFC Securities InvestRight** - new broker plugin covering auth, funds, master contract, orders, quotes, depth, WebSocket streaming and the option tools
- **AliceBlue rebuild** - order-update feed repaired, market-data reconnect storm ended, session-long socket reuse, documented rate limits enforced, index symbology and daily history boundaries corrected
- **Option Chain live Greeks** - client-side Black-76 recomputed on every tick, with a Price/Greeks view mode (shortcut G) and `with_greeks` on `POST /api/v1/optionchain`
- **Strategy Builder repair** - valuation aligned with Black-76, exact listed-contract resolution, live-market freshness, and a run of payoff and forward-curve corrections
- **MCP hardening** - tool annotations, a single structured error shape, a trust envelope, and toolset/read-only filtering on both transports
- **Samco Trade API v3.2**, **Tradejini CubePlus v2**, and **Delta Exchange** market data moved to the public WebSocket endpoint
- **Derivative underlying normalized once** on the shared master-contract path, fixing options orders, expiry lists and the underlying dropdown for every broker

---

### New Features

- HDFC Securities InvestRight broker integration (#1784)
- Option Chain streams live Greeks with a Price/Greeks column-preset toggle
- `POST /api/v1/optionchain` accepts `with_greeks` and `interest_rate`, and returns `expiry_ts` and `server_ts`
- HalfTrend added to the charting terminal as the 20th built-in indicator
- MCP tool annotations, structured errors, trust envelope, and `OPENALGO_MCP_TOOLSETS` / `OPENALGO_MCP_READ_ONLY` filtering
- AliceBlue EC error codes expand into readable messages
- PnL Tracker splits PnL and drawdown into 3:1 panes

### Broker Fixes

- AliceBlue: order-update WebSocket token host, market-data reconnect storm, session-long socket reuse, 1800 req / 15 min rate limit, bounded symbol-lock registry, integer master-contract tokens, BSE historical data, daily history day boundary at midnight IST, index symbology and `::index` history routing
- Samco: migrated to Trade API v3.2; a stalled streaming worker is now always replaced on reconnect (#1783)
- Tradejini: realigned to the refreshed CubePlus v2 API docs (#1787)
- Delta Exchange: market data moved to the public WebSocket endpoint with batched subscriptions; expiry dropdown fixed - requires a master contract re-download (#1790)
- Definedge: no longer loses a full trading day at each history chunk boundary (#1790)
- All brokers: the derivative underlying root is normalized once on the shared master-contract path, fixing Fyers and any broker that ships a contract description in `name`

### Platform Fixes

- 23 unregistered React routes were feeding `Error404Tracker` and pushing logged-out users toward an automatic IP ban; Flask rules added
- Strategy Builder: Black-76 scenario valuation, aggregate horizons, exact listed-contract resolution, stale margin invalidation, WebSocket-bound freshness, closed-leg exclusion, and exact tick rounding (#1786)
- Strategy Builder payoff charts: one carry curve per strategy, forward converging to spot at expiry, no breakeven at an underlying of zero, x-axis no longer collapsing, and zoom preserved
- Flow: option lot size resolved without trusting `SymToken.name`; open strategy legs sort ahead of flat ones
- Greeks: parsed option expiry kept naive
- Charting terminal: screenshots include the readout and exclude the order buttons
- Option Chain: a hidden column now hides on both sides in one toggle

### Documentation

- WebSocket client connection limits clarified (#1764, #1788)
- Option Chain `with_greeks` documented, examples moved to 25AUG26

### Dependencies

- `openalgo-charts`: **1.0.28** to **1.0.29** (HalfTrend indicator, frontend only)
- No Python dependencies changed

---

## [2.0.0.0] - 2026-01-22

### Major Release: Complete Frontend Rewrite & Feature Expansion

This is a major release featuring a complete rewrite of the frontend from Flask/Jinja2 templates to a modern React 19 Single Page Application (SPA). This release includes **212 commits** representing months of development work, introducing new features like Flow Visual Builder, Historify, and enhanced real-time capabilities.

---

## Highlights

- **React 19 Frontend** - Complete migration of 77 templates to modern React with TypeScript
- **Flow Visual Builder** - Node-based visual workflow builder for trading automation
- **Historify** - Historical market data management with DuckDB storage
- **Real-Time WebSocket** - Native WebSocket integration for live market data
- **Sandbox Mode** - Enhanced sandbox testing environment with sandbox capital
- **API Playground** - Bruno-style API testing with WebSocket support
- **Python Strategies** - Enhanced scheduler with real-time status and resource limits
- **Telegram Bot** - Fixed callbacks and improved status display
- **Enhanced Security** - Multiple security improvements and vulnerability fixes

---

## New Features

### React 19 Frontend Migration (77 Templates)

**Phase 1 - Foundation**
- Initialized React frontend with Vite, TypeScript, TanStack Query
- Added Flask blueprint to serve React frontend
- Pre-built frontend dist included for community use

**Phase 2 - Core Authentication & Trading**
- Login, Dashboard, Profile pages
- Orders, Positions, Holdings pages
- Order placement and management

**Phase 3 - Search & Symbol Management**
- FNO Discovery with performance optimization
- Symbol search and watchlist
- Bulk watchlist operations

**Phase 4 - Charts, WebSocket & Sandbox**
- TradingView charts integration
- WebSocket Test Console
- Sandbox/Analyzer mode interface

**Phase 5 - Platform Integrations**
- TradingView webhook page
- GoCharting integration
- Amibroker integration
- ChartInk integration

**Phase 6 - Strategy & Automation**
- Python Strategies management
- Strategy scheduler with SSE
- Strategy logs viewer

**Phase 7 - Monitoring & Administration**
- Logs, Latency Monitor, Traffic Logs
- Profile & Security settings
- Action Center for order approval
- Admin & Telegram modules

**Frontend Tech Stack**
- React 19 with TypeScript
- Vite 6 build system with code splitting
- TanStack Query v5 for server state
- shadcn/ui + Tailwind CSS 4 + DaisyUI
- Biome.js (replaced ESLint)
- Vitest unit tests + Playwright E2E tests
- Responsive mobile bottom navigation
- Accessibility testing (jest-axe)

---

### Flow Visual Builder

- **Node-based visual workflow builder** for trading strategies
- **Order Nodes**: Market Order, Limit Order, Smart Order, Basket Order
- **Options Order Node**: ATM/ITM/OTM offset resolution for F&O
- **Modify Order Node**: Live order management within workflows
- **Cancel Order Node**: Cancel single or all orders
- **Close Position Node**: Square off positions
- **WebSocket Streaming Nodes**: Real-time data within workflows
- **Telegram Alert Node**: Send notifications from workflows
- **Webhook Integration**: Trigger flows from external systems
- **Multi-leg Options Strategy**: Execute complex option strategies
- **Keyboard Shortcuts**: Efficient workflow creation
- Service integration for order execution

---

### Historify - Historical Data Management

- **DuckDB-powered storage** for historical market data
- **Multi-timeframe support**: 1m, 5m, 15m, 30m, 1h, Daily
- **Computed timeframes**: Weekly (W), Monthly (MO), Quarterly (Q), Yearly (Y)
- **Aggregation from daily data** for higher timeframes
- **Bulk export** with inline symbol selection
- **Multi-timeframe export** in single operation
- **Parquet import support** for external data sources
- **TradingView-style charts** with IST timezone
- **Styled crosshair tooltips** with IST timestamps
- **Job management**: Pause, resume, cancel operations
- **Broker badge display** and theme toggle
- **Date selector improvements** with Calendar component
- **Exchange market open time alignment** for candle boundaries

---

### Real-Time WebSocket Integration

- **Native WebSocket** for Holdings and Positions pages
- **Unified WebSocket proxy server** on port 8765
- **ZeroMQ message bus** for high-performance data distribution (port 5555)
- **Connection pooling**: MAX_SYMBOLS_PER_WEBSOCKET (1000) x MAX_WEBSOCKET_CONNECTIONS (3)
- **MultiQuotes API fallback** when WebSocket unavailable
- **Market timing awareness** for automatic data source switching
- **Real-time P&L calculation** using live LTP data
- **WebSocket templates** in Playground with Bruno-style collections
- **Multi-client subscribe/unsubscribe** support
- **Callback-based data retrieval** for Flow nodes
- **Pong message display** for manual ping testing

---

### Sandbox Mode (Sandbox Testing)

- **Isolated sandbox trading** with Rs. 1 Crore sandbox capital
- **Realistic margin system** with leverage
- **Auto square-off** at exchange timings for F&O contracts
- **Complete isolation** from live trading
- **Separate database** (sandbox.db) for sandbox trades
- **Real-time P&L** using WebSocket data
- **Session-based position filtering** for expired contracts
- **Expired F&O contract cleanup** on app startup
- **Sandbox logs** with date filter and Calendar icons
- **Wide dialog display** (98vw) for better visibility

---

### API Playground

- **Bruno-style API collection browser**
- **WebSocket testing console** with comprehensive controls
- **CodeMirror JSON editor** with syntax highlighting
- **Theme support** matching application theme
- **Manual ping/pong testing** for WebSocket connections
- **Multiple tabs** for endpoints with same path but different names
- **Nested braces handling** in body:json parsing
- **Source parameter** for History API collections

---

### Python Strategies

- **Enhanced scheduler** with mandatory scheduling
- **Real-time status updates** via SSE (Server-Sent Events)
- **Resource limits** to prevent runaway strategies
- **Python Strategy Guide page** with comprehensive help
- **FAQ for installing libraries** (TA-Lib, pandas-ta, etc.)
- **Log management** with configurable retention
- **Reverse chronological logs** with auto-scroll
- **Schedule box theme** with opacity-based dark mode colors
- **Holiday enforcement** for market-aware scheduling
- **Environment Variables feature removed** (security)

---

### Telegram Bot

- **Fixed /menu callbacks** for command navigation
- **Fixed /status display** for current position status
- **Flow Telegram alert integration** using existing send_alert_sync
- **Admin & Telegram modules** migrated to React

---

### Email & SMTP

- **Fixed SMTP email delivery**
- **Updated email templates**
- **Email icon centering** using table-based layout

---

### Action Center

- **Order approval workflow** for managed accounts
- **Semi-Auto mode** for manual approval
- **Auto mode** for direct execution
- **Complete migration** to React interface
- **Documentation** added (Module 42)

---

## Improvements

### User Interface
- Profile menu with mode controls on all pages
- Theme consistency across broker and public pages
- Theme sensitivity for dark/light mode switching
- Broker badge display across pages
- Chart icons in watchlist for smart navigation
- Responsive dialogs with optimized widths
- Mobile bottom navigation
- Accessible icon buttons with aria-labels

### Performance
- FNO Discovery performance optimization
- Historify storage optimization
- Code splitting and lazy loading
- Bulk watchlist add optimization
- Connection pooling for WebSocket

### Order Management
- P&L % calculation for flat positions using implied investment
- Show dash for P&L % on closed positions
- Preserved realized P&L for closed positions
- Position filtering for session boundaries
- Show closed positions that were traded today
- Expired F&O contract cleanup on startup
- Order field names aligned with OpenAlgo schema

### Broker Integrations
- AliceBlue holdings symbol field fix
- OAuth broker redirect improvements (AJAX vs browser detection)
- Broker login migrated to React JSON responses
- Updated lot sizes and expiry dates in Bruno collections
- Broker credentials GUI for easy configuration

### Charts
- TradingView-style x-axis labels for daily+ timeframes
- IST timezone correction for W/MO/Q/Y timeframes
- Dates instead of time for daily+ timeframes
- CodeMirror JSON editor on TradingView and GoCharting pages

---

## Security

- Fixed critical frontend vulnerabilities
- Removed environment variables feature from Python strategies
- Added resource limits for strategy execution
- Enhanced CSRF protection
- Security audit documentation added
- Dependency updates for known vulnerabilities

---

## Documentation

### User Guide (30 Modules)
- What is OpenAlgo, Key Concepts, System Requirements
- Installation Guide, First-Time Setup
- Broker Connection, Dashboard Overview
- Understanding Interface, API Key Management
- Order Types, Smart Orders, Basket Orders
- Positions & Holdings, Analyzer Mode
- Symbol Format Guide
- TradingView, Amibroker, ChartInk, GoCharting Integration
- Python Strategies, Flow Visual Builder
- Action Center, Telegram Bot
- PnL Tracker, Latency Monitor, Traffic Logs
- Security Settings, Two-Factor Authentication
- Troubleshooting, FAQs

### Architecture Documentation
- Frontend and Backend Architecture
- Login and Broker Login Flow (Module 03)
- Cache Architecture (Module 04)
- Security Architecture (Module 05)
- WebSockets Architecture (Module 06)
- Sandbox Architecture (Module 07)
- REST API Documentation (Module 09)
- Flow Architecture (Module 10)
- MCP Architecture (Module 41)
- Action Center (Module 42)

### API Documentation
- All REST endpoints documented
- OpenAlgo symbol format reference
- Manual testing guide
- Bruno collections for all APIs

### PRD Documents
- Sandbox PRD
- Python Strategies PRD
- Historify PRD
- Broker Factory Design
- WebSocket Guide
- Latency Audit

### Other Documentation
- Why Build with OpenAlgo guide
- Ubuntu Server deployment
- Docker deployment guide
- Security Policy
- Contributor guidelines for /frontend/dist

---

## Infrastructure

### Database Architecture (5 Databases)
- `db/openalgo.db` - Main database (users, orders, settings)
- `db/logs.db` - Traffic and API logs
- `db/latency.db` - Latency monitoring data
- `db/sandbox.db` - Analyzer/sandbox mode (isolated)
- `db/historify.duckdb` - Historical market data (DuckDB)

### Server Configuration
- React frontend served via Flask blueprint
- Pre-built frontend dist for community use
- System permissions monitoring for db directories
- Ngrok ERR_NGROK_108 fix in debug mode
- Prevented duplicate startup messages
- Password reset fixed for React migration
- Startup log noise reduced (DEBUG level)

### Docker
- Updated .dockerignore for React frontend
- Added db directory to permission commands
- Frontend documentation included

---

## Dependencies

### Python
- DuckDB 1.4.3
- PyArrow 22.0.0
- FastParquet 2025.12.0
- simple-websocket 1.1.0
- Python 3.12+ required

### Frontend
- React 19
- TypeScript 5.6
- Vite 6
- TanStack Query v5
- shadcn/ui components
- Tailwind CSS 4 + DaisyUI
- Biome.js
- Vitest + Playwright
- CodeMirror 6
- Socket.IO Client

---

## Breaking Changes

- Frontend routes served from React SPA
- Old Jinja2 templates removed completely
- Static folder cleaned up (React has all assets)
- API responses updated for React JSON format
- Broker login returns JSON instead of HTML redirects
- Environment variables feature removed from Python strategies

---

## Migration Guide

For users upgrading from v1.0.0.41:

1. **Backup your data**
   - Export databases before upgrading
   - Backup .env configuration

2. **Update environment**
   - Python 3.12+ required
   - Node.js 20+ for frontend development

3. **Install dependencies**
   ```bash
   uv sync                    # Python dependencies
   cd frontend && npm install # Frontend (for development only)
   ```

4. **Database migration**
   - Existing databases are compatible
   - New sandbox.db created automatically
   - New historify.duckdb created automatically

5. **Clear browser cache**
   - React frontend requires fresh load
   - Clear all cookies and cache for the domain

6. **Review breaking changes**
   - Update any custom integrations using old template routes
   - Update broker login handling if using custom flows

---

## Contributors

Special thanks to all contributors who made this release possible:
- @Kalaiviswa - Flow Visual Builder, React migration
- @akhandhediya - WebSocket Playground
- Community contributors and testers

---

## Previous Releases

### [1.0.0.41] and earlier

See [GitHub Releases](https://github.com/marketcalls/openalgo/releases) for previous version history.

---

## Links

- **Repository**: https://github.com/marketcalls/openalgo
- **Documentation**: https://docs.openalgo.in
- **Discord**: https://www.openalgo.in/discord
- **YouTube**: https://www.youtube.com/@openalgo
