# Version 2.0.4.1 Released

**Date: 7th December 2026**

**This release brings Claude Code and Codex into the Agent chat, signed in with your own plans, reading market data through OpenAlgo and placing an order only after you approve it. It turns the agent into bots, each with its own memory, skills, journal and limits. It adds file attachments, a usage ledger and a monthly spend limit, removes OpenAlgo API keys that had been committed to the repository, and fixes broker issues on Zerodha, Kotak, TradeSmart, HDFC Sky, AliceBlue, Delta Exchange, Flattrade, IIFL, Samco, Upstox and Zebu.**

This is the first release after 2.0.4.0, with 86 commits since that bump, excluding automated frontend build commits and including this release. Most of it is the Agent:
- **Engines:** the coding-agent programs installed on the machine running OpenAlgo can answer in `/agent`, confined to OpenAlgo's own tools.
- **Bots:** every chat now belongs to a bot with its own instructions, model, tools and limits, and a bot can remember, recall, learn a task and keep a journal.
- **Attachments:** a chat takes images, text, Word, Excel, zip and PDF files.
- **Cost and safety:** a ledger records what every answer cost, a monthly limit stops API spend, and a watchdog ends a reply that went silent.

To upgrade:
- **Dependencies:** run `uv sync`, or `install/update.sh`, which does it for you. This installs LiteLLM 1.112.2 and the new `keyring` package.
- **Migrations:** run `cd upgrade && uv run migrate_all.py`. It runs three new agent migrations; OpenAlgo also creates the same tables when it starts.
- **ChatGPT plan:** anyone signed in with the old device sign-in must sign in again (see the first highlight).

**Highlights**

- **Sign in with ChatGPT (`1bd41268d`, #2567)** - the ChatGPT plan provider now uses OpenAI's documented Sign in with ChatGPT, and the borrowed device sign-in is removed on upgrade, so sign in again in agent settings. Remote and Docker installs sign in with a small local tool and an import code, because the sign-in returns to 127.0.0.1. The same change adds the Engines panel and the connectors: NSE's two public servers are built in, reviewed vendor modules ship switched off, and you can add up to 20 MCP servers of your own. A connector tool can never place an order, and an untrusted tool runs only after you approve its exact arguments.
- **Claude Code in the Agent chat (`309237bca`, `89afebc73`, `d2b50e458`, #2571, #2575, #2576)** - a reply comes from the Claude Code program signed in on the server. Its own file, shell and web tools are switched off, and it reaches OpenAlgo's read tools only through OpenAlgo's tool server for that reply. A safety test must pass first; it is run again after Claude Code updates, and a reply that shows a tool of Claude Code's own stops and switches it off. With trading on, each order waits on an approval card, and an unanswered card is declined after five minutes. Every decision is in the audit trail.
- **Codex in the Agent chat (`f2e049922`, #2577)** - Codex 0.169.0 or newer, signed in with your ChatGPT account, answers the same way. Its shell, file, web, image, plugin and subagent tools, and the MCP servers in your own Codex configuration, are switched off. OpenAlgo reads Codex's effective configuration before every reply and refuses the reply if any of that did not take. Each engine lists the models it can run (`6e444c009`, #2569).
- **Engines search the web with their own tools, behind a guard (`17525b122`, #2584, `140b6e7ed`, #2645)** - every connection an engine makes during a reply goes through a guard inside OpenAlgo. The guard refuses this machine, your network and cloud metadata addresses, however the address is spelt or redirected.
- **Bots (`e44f7b1fa`, `20d88fbe1`, `2f3edeb88`, `6062f7358`, `77d110ef3`, `f690c2e5f`, #2602, #2603, #2632, #2637, #2631, #2651)** - a bot is a name, its own instructions, a model and the tools it may use. A bot only narrows what a chat would get, and a new bot may not trade until you say so. The chat sidebar lists your bots with their chats. Each bot has a panel beside its chat, an animated mascot in its colour and shape, and a menu with Edit profile, Memory, Journal and Delete. A bot can run on an engine. Agent is now a tab in the top bar (`793dd0fe1`, #2638).
- **Memory, recall, skills and a journal (`7fb7e53bb`, `7ee86f0d0`, `efb2c29c6`, `3907c9be7`, `df582cc9b`, `fb1347529`, #2622, #2623, #2624, #2627, #2626, #2629)**:
  - A bot remembers what you ask it to and forgets on request.
  - It searches its earlier chats with you when a question needs them.
  - It can notice lasting facts you state about yourself. This is off by default and counts only your own words.
  - It keeps your way of doing a task as a skill, which can never place an order on its own.
  - It keeps a history of its edits.
  - Its Journal shows one day of the orders it made, the answers it gave and what it spent.
- **Chats that keep going (`5ca689a0b`, `087ef92aa`, `9b5513d38`, `4a56b72d2`, #2604, #2605, #2606, #2633)**:
  - An answer runs to the end on the server even if you leave the page.
  - Up to ten messages can wait while one runs.
  - Claude Code and Codex take a message in the middle of an answer.
  - The pages follow server events instead of polling.
  - Past chats are searchable from the sidebar (`590e52d37`, #2607).
  - When the choice is yours, the agent asks with buttons (`9b3df6f0f`, #2608).
- **Token usage is hidden until you turn it on (#USAGEPR)** - the tokens and cost under each answer, and the conversation's total in the chat header, show only while "Show token usage in chats" is on under AI in Agent settings. It is off by default, and the usage ledger and spend limit work either way. An engine turn shows its tokens with no cost line.
- **Attachments and exports (`23dba170e`, `38c2f7068`, `8d636b762`, `023df2427`, #2611, #2612, #2615, #2613)** - images and text files in engine chats; Word, Excel and zip files in any chat, read on the server; PDFs read by the model itself; and every chart or card saved as a PNG or PDF.
- **Long chats and fewer tokens (`192a2f06a`, `e36881c5d`, `d4eba3ccf`, `39a79ab93`, `32dc5846f`, `ef1aedce0`, #2586, #2609, #2610, #2590, #2591, #2598)**:
  - API chats condense their earlier turns into a summary automatically.
  - Engine chats show how full their context is and compact on demand.
  - Claude Code chats send about a third fewer input tokens.
  - The SDK guide is read only when code is written.
  - API chats send 31% less in tool definitions.
- **A quick model for simple questions (`bd29b9bc7`, #2596)** - off by default. A short question with nothing to act on goes to a smaller model from the same provider. An order, an action, code, a file or a long conversation stays on the model you chose.
- **Spend and safety limits (`0f8c0645c`, `df8227234`, `14308052a`, `ffa568456`, `be2c16ff2`, `93def43f6`, `7cfd8c613`, `7f36684c1`, #2614, #2616, #2618, #2619, #2621, #2620, #2643, #2644)**:
  - A usage ledger keeps what every answer cost.
  - A monthly US dollar limit refuses new messages to API models once reached.
  - A notice appears for a repeated tool call, and a reply silent for 10 minutes is stopped.
  - A backup model can answer an engine chat while the engine is at its plan limit.
  - The duplicate-order check spans chats.
  - A bot can trade on paper.
  - A bot's limits hold on every path into its chat.
  - A modify or smart order meets the per-order limits.
- **Committed API keys removed (`c3fcb78d3`, #2640)** - three OpenAlgo API keys in the Bruno collection and one in a manual live test script are gone. They stay in git history and must be revoked on the instances that issued them. The security audit report no longer writes a hardcoded key value in full.
- **Broker fixes**:
  - Zerodha reports Kite's live cash as `availablecash` (`dfe685ecb`, #2137, #2548).
  - The Zerodha GTT book carries a fired leg's order and shows cancelled GTTs (`c60b2f21b`, #2511).
  - Zerodha order responses keep the fills the broker confirmed (`c97b60188`, #2506).
  - Kotak's `availablecash` includes the day's pay-in and drops as margin is blocked (`81ca004a3`, #2224, #2424, #2557).
  - A Kotak order whose reply was lost is looked up instead of answering a 500 (`1c88438ec`, #2530, #2552).
  - TradeSmart history loads on `/trading` (`e3488c2a2`, `acc859d1e`, #2568, #2570).
  - HDFC Sky and TradeSmart report failed reads, rejected orders and failed square-offs, and keep their symbols when a refresh fails; Zebu reports a malformed `BROKER_API_KEY` as a login failure (`a9f38e441`, #2647).
  - AliceBlue refuses an unknown symbol up front, a Delta Exchange perpetual resolves to its base coin, the Flattrade, IIFL and Samco feeds reconnect cleanly, and Upstox holdings totals handle missing prices and costs (`7ee505db0`, #2642).
- **Platform fixes**:
  - Strategy, Flow and scalping strike offsets reach ITM50 and OTM50 (`3024f59b6`, #2654).
  - OpenScript checks the platform's mode before an exit or a close, and replays a closed newest bar (`acd6691fd`, #2650).
  - Portfolio drops an unpriced holding and refuses duplicate tearsheet symbols (`acd6691fd`, #2650).
  - Sandbox column hooks work on PostgreSQL, the strategy book tags each order's owner, and a GTT body that is not a JSON object gets a 400 (`7ef0b911e`, #2641).
  - Fired alerts reach the alert log, and Clear works, now that both send their security token (`504d150bc`, #2646). The same change fixes `{{volume}}` on transformed charts, makes a TOTP login say when the session could not load, makes a Docker install wait for its healthcheck, and closes the databases an update's migrations create.
  - CI now fails on an undefined Python name (`af2df0275`, #2563).
- **For developers**:
  - A trading benchmark for models and engines (`4e69e3cc6`, #2589).
  - Code quality rules, with lint and type checks on what a branch changes (`a2ce786ba`, #2562).
  - Coding standards drawn from the review bots' findings (`c123b93db`, #2649).
  - Every Claude Code skill checked against the code (`d87f0df15`, `8cc45926d`, `636daa536`, #2653, #2652, #2572).

**Dependencies**

- Python:
  - `litellm` 1.110.1 to 1.112.2, which brings newer models.
  - `filelock` pinned at 4.3.3, which closes 30 Dependabot advisories.
  - New: `keyring` 25.7.0, which seals the agent's saved keys in Windows Credential Manager or the macOS Keychain. Its dependencies come with it: `jaraco.classes`, `jaraco.context`, `jaraco.functools` and `more-itertools`, plus `pywin32-ctypes` on Windows and `jeepney` and `SecretStorage` on Linux.
  - `pyproject.toml`, `requirements.txt` and `requirements-nginx.txt` all carry these changes.
- The OpenAlgo Python SDK pin (2.4.1) and the frontend dependencies are unchanged.

**Contributors**

- **@marketcalls** - Claude Code and Codex in the Agent chat, Sign in with ChatGPT and the connectors, bots with memory, skills and journals, attachments, the usage ledger and spend limit, the agent's safety limits, the broker, OpenScript, portfolio and sandbox review fixes, the removal of committed API keys, the code quality rules and the release.
- **@Kalaiviswa** - Zerodha live cash (#2137, #2548), Kotak cash with the day's pay-in (#2224, #2424, #2557) and a Kotak order with a lost reply (#2530, #2552), TradeSmart history on `/trading` (#2568, #2570), strike offsets out to 50 (#2654), and the trading-chart-check skill (#2572).
- **@dmchandru (Chandru Dhanasekar)** - fired legs' orders and cancelled GTTs in the Zerodha GTT book (#2511).
- **@avinashkanaujiya (Avinash A K)** - Zerodha confirmed order fills (#2506).

**Links**

- [Repository](https://github.com/marketcalls/openalgo)
- [Documentation](https://docs.openalgo.in/)
- [Python SDK](https://pypi.org/project/openalgo/)
- [Community](https://www.openalgo.in/discord)
- [Videos](https://www.youtube.com/@openalgo)
- [Issue tracker](https://github.com/marketcalls/openalgo/issues)
