# Version 2.0.4.2 Released

**Date: 13th December 2026**

**This release lets your bots work while you are away: routines on a schedule, a webhook or an order event, price and order watches and check-backs, all on a new Automations page and taking turns in a bounded queue. The Inbox now holds only what needs you, and what a routine found is reported into its bot's chat and to the chat apps you choose. You can talk to your bots from Telegram and WhatsApp. The options analytics price off the right forward and the right open interest. Cards in the chat read OpenAlgo's own data and tick with the market. Claude Code and Codex do what an API model does, with no dead ends, and the agent panel on /trading runs the default agent, engines included. Remote MCP is safe by default, F&O closes at 15:45, and Fyers, Zerodha and Semi-Auto mode issues are fixed.**

This is the first release after 2.0.4.1, with 78 commits since that release, excluding automated frontend build commits and including this release. Most of it is the Agent:
- **Automations:** a bot runs a task on a schedule to the minute, on a webhook or on an order event, as Code, AI, or Check then AI, and watches a price or an order for you.
- **Needs you:** the Inbox holds only what waits on you, and routine results report into the bot's chat and to Telegram, WhatsApp, Slack or Discord.
- **Live views:** cards the bot draws read real data, redraw from their own pickers and tick every second.
- **Engines:** Claude Code and Codex draw charts, stream quotes, build cards, set up routines and answer in the /trading panel.
- **Options analytics:** GEX, MCX options, the option chain, the IV smile, the vol surface and the IV chart price off a checked forward and count open interest once.

To upgrade:
- **Migrations:** run `cd upgrade && uv run migrate_all.py` (Docker runs it at start). It runs three new migrations: `migrate_agent_needs_you.py` for the Inbox and routine reports, `migrate_fo_close_dec_2026.py` for the 15:45 F&O close, and `migrate_agent_trading_chats.py` for the trading panel's chats. The existing agent, connector and broker key migrations add the routine, watch, check-back, Inbox and chat app tables, the connectors' per-tool permissions and the Fyers API plan.
- **Dependencies:** no Python dependency changed. The frontend's OpenUI packages are upgraded and ship already built.
- **Remote MCP:** a `.env` that sets `MCP_OAUTH_REQUIRE_APPROVAL` and `MCP_OAUTH_WRITE_SCOPE_ENABLED` keeps those settings. One copied from an earlier `.sample.env` keeps approval off and order placement on, and the startup log warns about both: if your server is reachable from the internet, turn approval on under Admin > Remote MCP. A `.env` without them now gets approval on and order placement off, so to let Claude or ChatGPT place orders, turn on Allow order placement there and restart OpenAlgo.
- **Fyers on Prime:** choose Prime under Broker Configuration. Until you do, OpenAlgo paces requests for the Standard plan and streams at most 100 symbols.
- **Scripts on a Semi-Auto account:** switching analyzer mode through the API now answers 403. Switch it from the top bar.

**Highlights**

- **The Inbox shows what needs you (`90936f2f1`, `0031d629c`, `1260b7f75`, #2676, #2677, #2748)**: an order or a call to approve, a save or a routine's code to confirm, a connector action, a bot's question, a sign-in a run waits on, a routine that could not run, and an engine its safety test switched off. Answer it right there; the next item opens after each answer, and an item answered in the chat, on Telegram or on WhatsApp leaves the Inbox by itself. What a routine, a watch or a check-back found is reported once into the bot's chat, with the routine's name, the time in IST and See run, and a run whose last line is NOTHING NEW posts nothing. Each routine can also send its results to Telegram, WhatsApp, Slack or Discord, with keys and tokens masked. The alert group "Bot reports" is now "Needs you", and an approval that was waiting when OpenAlgo stopped is closed as expired, so nothing is done.
- **Background runs wait their turn (`d52991419`, #2749)**: routines, check-backs, fired watches, webhook and event runs take turns, at most 2 AI runs at once, 1 per engine, and 2 routines running their code. Twenty routines due at 09:20 start a few seconds apart instead of all at once. Your own chats keep their own slots and never wait behind them. A waiting routine shows "Waiting for a free slot (N ahead)", a run that waits 10 minutes is skipped rather than run late on old prices, and waiting runs survive a restart.
- **Cards on real data and live ticks (`a832f71d9`, #2746)**: a card the bot draws now reads its figures from OpenAlgo: quotes, candles, option chains and Greeks, OI, positions, holdings, the order and trade books, funds, and connector tools set to Allow. A timeframe picker redraws it without a new answer, LTP, quote fields and depth tick every second, and every card ends with a Sources line. Ask for a quote, the depth, funds, positions, holdings or orders and the answer is a card, with a Go live button on quotes and depth. A bare underlying on MCX, NFO, BFO or CDS, such as CRUDEOIL, reads its near-month future and says so. Figures are grouped in lakhs and crores, a price line is green at or above the previous close and red below, tables have Copy and CSV, and cards follow the light, dark and Analyzer themes. A card's button only fills the box you type in; nothing is sent or placed until you send it.
- **No dead ends (`c4f0b2334`, #2754)**: options questions answer at once on Claude Code in the Agent chat, because the option chain, Greeks, payoff, straddle and OI tools are loaded up front; in the /trading panel an engine finds the options tools by name, which costs one lookup step. A tool called before its details were read shows a grey "Loaded the tool's details" step, not a failure. Asking for something that is switched off names the switch and shows a button to its settings page, in the chat, in the /trading panel and as a link on Telegram and WhatsApp; the agent never turns a switch on itself. Claude Code is no longer switched off for calling an OpenAlgo tool by its short name.
- **The /trading panel runs the default agent (`303d84780`, #2750)**: the agent panel beside the chart is the built-in OpenAlgo bot on its default model, Claude Code and Codex included, with the same skills, memory, connectors, settings and safety as its chat on /agent. Engines read the chart and draw levels, trend lines, zones and patterns on it. Every feature of the chat works in the panel, and a chat started there is one of the bot's chats, listed on /agent with a Trading tag. A chat that finishes loading late no longer replaces a turn you have just started in the panel. Orders wait for your approval as on /agent, and every drawing command is checked on the server.
- **Claude Code and Codex do what an API model does (`6d75ab61d`, `4be485e97`, `315bd7d62`, #2743, #2737, #2738)**: engines draw payoff and straddle charts, open live cards, build cards, set watches, check-backs and routines, read skills, and save strategies, studies and flows behind the same approval card as an API model. A routine's code is shown whole before you approve it. An engine can be the default model once its Test has passed. An engine that updated itself is safety-tested again within about 15 seconds, on by default under Engines in Agent settings; a fail switches it off for chats and leaves an Inbox line.
- **Routines and automations (`d78427d47`, `af9c5a9ad`, `1cb86752a`, `751bca29e`, `a4a9555fd`, `0a438f652`, `0f7e35cc4`, #2671, #2726, #2681, #2732, #2736, #2740, #2692)**:
  - A bot does a task on a schedule: every 1 to 720 minutes between two times, daily, weekly, monthly or once, typed in words or as a cron line, in IST, and only on trading days if you want.
  - A routine can start from a webhook, such as a TradingView or Chartink alert, or when an order is placed, filled, rejected or cancelled. What the caller sent is information, never instructions.
  - The Automations page lists each bot's routines with their next three runs, a calendar of the week, Undo and limit warnings.
  - Each routine starts at most 24 AI runs a day unless you set another limit.
  - A routine runs as Code (your Python, with no AI), AI, or Check then AI, which wakes the bot only when a cheap check finds something. Code places orders only after you read and confirm it, under every agent limit.
  - A scheduled routine can trade on its own once you turn that on; your risk limits still apply.
- **Watches and check-backs (`f34caceee`, `bfc8664c0`, `b57cc9a73`, #2670, #2674, #2675)**: ask a bot to look again later, to tell you when a price crosses a level, or to come back when an order fills, is rejected or is cancelled. A price watch checks every 15 seconds with no model running, so it costs nothing until it is met. Each one shows above the box you type in, with Stop or Cancel, and any order it suggests waits for your approval.
- **Talk to your bots from Telegram and WhatsApp (`3a2d7d845`, `7f6b4b382`, `06d94186d`, `6f59b01c3`, #2678, #2680, #2685, #2710)**: pair Telegram with a one-time code, or message yourself on WhatsApp, and your bot answers there. Approve or deny from the app; trading from an app stays off until you switch it on. Claude Code and Codex answer there too. Tables arrive as aligned blocks a phone can read, and markdown shows as the app's own formatting.
- **Bots (`4aea8bc6b`, `cb09df048`, `f9b012efd`, `cf4b29619`, `38d60cab9`, `ce2e4ffe2`, #2669, #2663, #2655, #2662, #2660, #2668)**:
  - A new bot sets itself up from a starting point you pick in its first chat.
  - A bot changes its own name when you ask.
  - Archive a bot you are not using, and restore it from the sidebar.
  - Export a bot to a file, and import a file as a bot, which arrives with trading off.
  - The journal is a tab of the bot's panel.
  - A chat keeps its bot's context steady, so it costs fewer tokens.
- **Model picker and settings (`b712c27fe`, `d0f45bc13`, `5b7513837`, #2657, #2683, #2684)**: the model picker sits in the chat header, with a rail of providers and Reasoning Auto, Low, Medium or High. A new chat starts on the model you last picked when no model is the default. Agent settings shows its sections side by side, and each model's reasoning is set from its row.
- **Connectors (`8aaaea4d0`, `d27c3b0e6`, `5109febda`, `f3d2a3de8`, `d307782b4`, `f2eede57b`, `23005b1fd`, #2698, #2691, #2718, #2693, #2709, #2733, #2716)**:
  - Each connector has a page with Overview, Configuration and Permissions, and each tool is set to Allow, Ask first or Blocked. A tool that places, changes or cancels an order or moves money can never be set to Allow.
  - Adding a connector takes two steps and saves only what works.
  - A connector can sign in with OAuth, with Auto-connect using a client ID and secret, or as OpenAlgo's own published client.
  - A tool call is sent once, and a connector you add waits up to two minutes for a slow tool.
  - Images and videos a connector makes show in the chat and on Telegram and WhatsApp. The bot shows only what you asked for, never a sample picture.
  - The vendor guide matches the connector pages.
- **Remote MCP is safe by default (`4218aff89`, `7d1d6971a`, `b8ad29eee`, `9aaa5bf0e`, #2734, #2711, #2712, #2713)**: a connector added in Claude or ChatGPT waits under Admin > Remote MCP until you approve it, and order placement through Remote MCP is off until you turn it on; the installers ask. Connecting Claude leaves one client, not two. Return in the 2FA code field now approves instead of denying. On Docker, nginx lets ChatGPT find the OAuth sign-in.
- **F&O closes at 15:45 (`94f38d88b`, #2727)**: from 7 December 2026 NFO and BFO trade to 15:45, and an index future or option stops at 15:30 on its own expiry day. A close still at 15:40, or at the 15:30 OpenAlgo seeded before August 2026, moves to 15:45; a close an admin set stays as it is.
- **Orders never skip Semi-Auto (`e65a8fcb9`, `65b0d1567`, #2520, #2702, #2699)**: when OpenAlgo cannot read the order mode, it refuses the order with a 503 instead of sending it, and the API can no longer switch analyzer mode on a Semi-Auto account. On the API Key page, Regenerate and the order mode change only your own account.
- **Options analytics price off the right forward and the right open interest (`83c959143`, `4a91347e0`, `5ccc893ec`, `4e3230a85`, `20fd07c06`, `436d7e1b7`, `6885bbb35`, `4159437fd`, `75d5d430f`, `1e92c5755`, #2765, #2766, #2767, #2768, #2769, #2770, #2772, #2773, #2774, #2775)**:
  - GEX for NIFTY and SENSEX read 75 and 20 times too large, because open interest the exchange already counts in units was multiplied by the lot size again. GEX now counts open interest once and prices gamma off the forward (#2768).
  - A later-month MCX option is priced against the future of its own contract month, not the nearest one, so the chain's spot and ATM strike and `optionsymbol`'s ATM offsets are right (#2767, closes #2255).
  - MCX open interest is read in lots and valued at each contract's price unit in Strike Profile, Gamma Density, Max Pain and GEX: GOLDM read 10 times too large, GOLD 100 times and ZINC 1,000 times too small. Currency, NCDEX and crypto chains read as before (#2775).
  - One stale ATM quote no longer sets every IV and Greek of an expiry: the forward is checked against the strikes around it, and the chain says which forward it used in `forward_source` (#2765).
  - The IV smile and the vol surface solve each expiry's IV off its own forward, and the IV chart prices each candle off the forward its own call and put imply (#2769, #2770, closes #677).
  - IV no longer reads low in the last hour before expiry. An NSE or BSE option stops having time value at 15:30, the settlement time SEBI fixes, and after it an in-the-money stock leg reads delta 1, not 0 (#2766, closes #2695). An expired leg in a basket has no time value, and MCX legs read the market calendar once a day (#2774).
  - An IV above 500 percent shows its real value, not 500. Inside the last day before expiry such an IV comes from a stale price: it reads empty with a note, and the leg keeps its intrinsic delta (#2773).
  - With no call open interest the put-call ratio reads as a dash, not 0, on the options pages and the /trading option chain (#2772).
- **Agent fixes (`2cd1df37f`, `f1a15a563`, `15c2dba5f`, #2762, #2763, #2764)**:
  - A tool name Claude Code does not have shows as a grey step, not a failure, and its prompt names tools in full (#2762).
  - Charts the bot draws have an IST time axis, a y axis fitted to the data, a filled donut and Indian axis numbers (#2763).
  - A routine's report no longer locks its chat out of Claude Code and Codex (#2764).
- **Broker fixes**:
  - Fyers: choose the Standard or Prime API plan under Broker Configuration. Requests are paced per category within the plan's limits, streaming is capped at 100 symbols on Standard and 5,000 on Prime with a message naming the plan, large subscriptions go out in frames of 100, and a MARKET GTT leg is sent as a Market order on every exchange but BFO (`745b24dd0`, #2735).
  - Zerodha: modifying an order to MARKET or SL-M sends market protection, so Kite no longer refuses it (`fe64a4dfb`, #2664, #2706).
  - Select Broker: a broker session that has ended offers Login again instead of a dead Open Dashboard (`5a6773b97`, #2564, #2682).
- **Platform fixes**:
  - The options pages, the portfolio tools and Strategy Builder group numbers the Indian way and show dates day first and times in IST (`e21b0976c`, `a087f5390`, #2658, #2666).
  - The `/device` page takes codes in one-time-code boxes (`e14bc0d24`, #2679).
- **For developers**:
  - Math eval suites check every financial formula against an independent reference: Greeks, IV, option analytics, indicators, orders, P&L and portfolio, run with `uv run python -m evals --area math` (`b0110e18f`, #2719).
  - A platform evals framework, `uv run python -m evals`, with areas, thresholds, baselines and a scorecard (`43ae47eab`, #2696).
  - `DESIGN.md`, the design standard every screen is held to, with the current design and a UI audit (`7ffab9866`, #2697).
  - The gthread gates run on changed files before CI, and a gthread skill covers server code (`9af87a46f`, `947209576`, #2747, #2752).
  - CI runs the slow test jobs in parallel parts, builds Docker beside the tests, runs the security scans weekly with npm audit, and runs 28 agent and alert test files no job listed (`0118f39f5`, `d3eb99b08`, `a040a68df`, `26a64ec96`, #2739, #2742, #2745, #2665).
  - Lint runs again right before every push (`aea41dd9e`, #2661).

**Dependencies**

- No Python dependency changed. The OpenAlgo Python SDK pin stays at 2.4.1.
- Frontend:
  - `@openuidev/react-lang` 0.2.15 to 1.3.0.
  - New: `@openuidev/intelligent-ui-library` 0.0.6 and `@openuidev/react-components` 0.0.6, which draw the cards.
  - Removed: `@openuidev/react-ui` and `@openuidev/react-headless`.
  - OpenUI's install telemetry is off in the Dockerfile and the update scripts (`OPENUI_TELEMETRY_DISABLED=1`).

**Contributors**

- **@marketcalls**: the Inbox and routine reports, the background run queue, cards on real data, no dead ends, the /trading panel as the default agent, routines, automations, watches and check-backs, Telegram and WhatsApp, bots, connectors, Remote MCP's safe defaults, the 15:45 F&O close, the Semi-Auto and API Key fixes, the options analytics fixes, the evals framework and math evals, CI and the release.
- **@Kalaiviswa**: Fyers API plans and streaming caps (#2735), Zerodha market protection on a modify (#2664, #2706), and Login again for a broker session that has ended (#2564, #2682).

**Links**

- [Repository](https://github.com/marketcalls/openalgo)
- [Documentation](https://docs.openalgo.in/)
- [Python SDK](https://pypi.org/project/openalgo/)
- [Community](https://www.openalgo.in/discord)
- [Videos](https://www.youtube.com/@openalgo)
- [Issue tracker](https://github.com/marketcalls/openalgo/issues)
