# Version 2.0.4.3 Released

**Date: 18th December 2026**

**This release adds two engines, OpenCode and Google Antigravity, beside Claude Code and Codex, and one model menu over every AI you have connected. Bots become easier to control: skills, automations, alerts and chat links switch per bot, the built-in bot is a bot like any other, bots can run commands once you allow it, and you can send messages while a bot works. Figures a tool read are drawn as the chart their shape calls for, and a connector can show its own view in the chat. A newer OpenAlgo release now shows in the header, your whole agent can be exported and imported, and the engines install in Docker too. CoinDCX joins as a crypto broker, RMoney logs in with one click, and Nubra streams NIFTY and SENSEX again.**

This is the first release after 2.0.4.2, with 69 commits since that release, excluding automated frontend build commits and including this release. Most of it is the Agent:
- **Engines:** OpenCode (1.x and 2.x, on your own OpenCode sign-ins and any plan) and Google Antigravity answer chats, bots, routines and the /trading panel, and every engine installs in Docker.
- **Bots:** skills, automations, alerts and chat links switch per bot; the built-in bot is a bot like any other; bots run commands when you turn it on; you can steer, queue and stop while a bot works.
- **Charts and views:** figures a tool read show as the chart their shape calls for, drawn exactly as OpenUI draws them in lakh, crore and IST, company figures from the web are charted with their source, and a connector's own view shows in the chat, once per drawing.
- **Connectors:** servers built on the MCP Python SDK sign in, and a failed sign-in names its step.
- **Updates:** a newer OpenAlgo release shows in the header and on the chat apps, with the steps for this install.
- **Brokers:** CoinDCX for crypto spot and perpetual futures; RMoney, Nubra, Zerodha and Flattrade fixes.

To upgrade:
- **Migrations:** run `cd upgrade && uv run migrate_all.py` (Docker runs it at start). It runs four new migrations: `migrate_agent_skills_per_bot.py` for skills per bot, `migrate_agent_builtin_bot.py` for the built-in bot's settings, `migrate_agent_commands.py` for bot commands, and `migrate_alert_openalgo_updates.py` for the OpenAlgo updates alert group. `migrate_agent.py` adds one table, and `migrate_agent_mcp_connectors.py` one column. Each is additive and safe to run twice.
- **Dependencies:** no Python dependency changed. The frontend adds `@openuidev/dashboard-library` 1.1.1 and ships already built.
- **Skills:** every skill now starts off, for every bot. An install that was in use gets one Inbox item offering to turn on OpenScript and Flow for a bot.
- **Docker:** pull the new `docker-compose.yaml` (or the new `install/docker-run.sh` or `.bat`). It adds the `openalgo_home` volume for `/home/appuser`, so the engines you install in the container and their sign-ins survive an image update.
- **Update check:** on by default. Set `OPENALGO_UPDATE_CHECK = 'False'` in `.env` to turn it off; then no request is made.
- **CoinDCX:** to log in to CoinDCX on an existing install, add `coindcx` to `VALID_BROKERS` in `.env`. An install that leaves the list as it is works as before.
- **RMoney:** the login now uses your Interactive API secret, which RMoney did not need before. Save it as the Interactive Secret Key on the broker page, or set `BROKER_API_SECRET` in `.env`, before you log in. The redirect URL is no longer used.

**Highlights**

- **OpenCode as an engine (#2794, #2803, #2812, #2819, #2822, #2823)**: OpenCode 1.x and 2.x answer chats on your own OpenCode sign-ins, with any plan (Zen, Go, OpenRouter, provider keys, local models). OpenAlgo can install its own checked copy of OpenCode 2.5.1 where none is installed, keeps a key in its vault, reads the model list again every 3 hours and takes a model typed by hand. A turn never waits silently: a free limit or a busy provider is named.
- **Antigravity as an engine (#2800, #2811, #2815)**: install Google's `agy`, sign in with Google by pasting the code it shows, run the safety test and pick it in a chat. Its models are listed with their thinking levels. It has no order tools.
- **One model menu (#2814)**: the menu asks the AI, then the model, then Thinking, over every connected AI's models. Engines are installed, signed in and tested on the Engines page.
- **Figures drawn as their chart (#2786)**: ask which positions made the most, who holds a stock, or to compare two instruments over a year, and the answer carries a chart drawn from the stored result, with a Table side. The bot never types a figure into it.
- **A connector's own view in the chat (#2816, #2835)**: a connector that draws, such as Excalidraw, shows its drawing in the chat, once per drawing, with the earlier steps on one line above it. A view runs in a sandboxed frame and reaches only its own connector. One connector call may send up to 200,000 characters.
- **Connectors built on the MCP Python SDK sign in (#2834)**: OpenAlgo sends its client secret in the form where the server offers that, and always its client id. A failed sign-in names the step, on the page and in the log, never with a token or secret.
- **Send messages while the bot works (#2759)**: steer it, queue a message, or stop and send, on every model.
- **Per-bot switches (#2756, #2755)**: skills, automations, alerts and chat links switch on and off per bot, and every skill starts off. Upload your own text-only skills. A backtesting skill writes a strategy you describe, backtests it on your data in a sandbox and explains the result.
- **The built-in bot is a bot like any other (#2757)**: edit its name, look, model, tools and switches in its panel. It wears the green hexagon.
- **Bots run commands, when you turn it on (#2760, #2820)**: off for every bot until you allow it, each command asking first unless you trust it, with a record of every command. Codex runs commands in its sandbox, which OpenAlgo checks, and a command naming one of OpenAlgo's secrets is refused.
- **See what the bot is doing (#2779, #2783, #2795)**: a live line says what it is doing, tool calls hide by default, chats show the time, the composer has a context ring, Start fresh and dictation, and Search, Inbox, Automations and New chat sit in one row of icons.
- **Move your agent (#2758)**: export everything to one file and import it on another install.
- **A newer release shows in the header (#2778)**: with the steps to update this install, and one message per release on Telegram and WhatsApp. The check sends nothing about your install and never downloads anything.
- **Engines in Docker (#2787, #2799, #2817)**: Claude Code, Codex, Grok Build, Antigravity and OpenCode install in the container and keep their sign-ins across image updates.
- **Charts drawn exactly as OpenUI draws them (#2825, #2826, #2827, #2828)**: OpenUI's own Chart and the dashboard library's Card, Stat and sortable Table; up to 8 slices with the rest as Other, small charts for more than 8 series, axes from 0, the rupee sign with lakh and crore, and IST dates. Company figures from the web (shareholding, market cap) are charted again with a Sources line, screener.in first, on every model and in the /trading panel.
- **Agent fixes from testing (#2844, #2845, #2846, #2848)**: account cards show an order made a moment ago; an approval card reaches Telegram and WhatsApp only once it is kept; Stop on the Telegram page silences the agent at once; and an engine key you save or remove is never undone by a read in flight.
- **Straddle PnL Simulator (#2852)**: Simulate shows the chart again.
- **Fixes (#2789, #2792, #2781, #2821)**: the Telegram bot comes back after a restart when Telegram was unreachable at boot; market timings on India's clock on any server; a WhatsApp logout is announced on your other channels; a chat deleted mid-answer stays deleted.
- **CoinDCX, a new crypto broker (#2843)**: spot and USDT perpetual futures on the CRYPTO exchange, logged in with an API key and secret. Market, limit and stop orders, quotes, depth, history and streaming. Perpetuals are named `{base}USDFUT` (for example `BTCUSDFUT`) and options use the Indian option format, so the option chain and Greeks tools work on CoinDCX underlyings. Funds show in rupees, with USDT valued at the live rate. Option orders are refused, because CoinDCX has no API for them, and option candles carry no volume.
- **Nubra (#2798, #2810)**: the master contract keeps its symbols on a failed refresh, history and quotes are fixed, NIFTY and SENSEX stream again, and margin is in rupees.
- **RMoney (#2849)**: logs in with one click from the saved Interactive key and secret, in place of the XTS redirect. The REST calls and the live feed share one market-data session, so they no longer log each other out; history fetches a long range in one request; margin calls are spaced and retried once on HTTP 429; and order updates stream from RMoney's Interactive socket.
- **Zerodha currency prices (#2829)**: currency ticks on the live feed show the right price (a USDINR tick at 83.2575 used to show as 8325750). Other segments are unchanged.
- **Flattrade (#2250)**: a real order-book failure is no longer logged out of sight as an empty book.
- **How OpenAlgo is built (#2856)**: the repository now carries its Claude Code setup: a shorter `CLAUDE.md`, deny rules for what cannot be undone, a fast check run before Claude stops, review guidance in `REVIEW.md`, and a page on how OpenAlgo is built with Claude Code.

**Contributors**

- **@marketcalls**: the engines, the model menu, charts and data cards, connector views and sign-in, the bot features, the update check, Docker, CI and the release.
- **@Kalaiviswa**: the CoinDCX broker (#2843), the RMoney login and feed (#2849), and Nubra fixes (#2798, #2810).
- **@Abhinav25625**: Zerodha currency prices on the live feed (#2829).

The full list of changes is in [CHANGELOG.md](../CHANGELOG.md).
