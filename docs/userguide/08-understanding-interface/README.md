# 08 - Understanding the Interface

## Navigation

On desktop and tablet, a side rail lists every page in groups: Home, Books, Terminals, Tools, Automate, Data and System. It shows names from 1280 px wide and icons only below that. The icon at its top, beside the OpenAlgo name, folds it to icons; folded, click the logo to open it again (on a touch screen, tap the icon in its place). It stays as you left it on every page and after a reload. The bar above the page shows where you are, the broker, the Live or Analyze mode, the mode and theme switches and the profile menu. A thin strip at the bottom shows the broker, how many devices are signed in and the version.

Prefer tabs across the top? Choose **Top bar** under **Profile, Theme, Navigation**. **Tradebook**, **Trading** and **Agent** then move into **More** on smaller desktops, as do **Platforms**, **Strategies**, **Logs** and **Tools** when space is limited. The choice is kept in this browser and stays available in Analyze mode.

Scroll bars stay out of the way: one shows while you scroll and hides again after a moment. Moving the mouse to its place at the edge shows it too, so you can drag it.

On phones, the bottom bar opens Dashboard, Orderbook, Positions and Trading. **Menu** opens every other page, with the Live and Analyze switch and the theme switch at the top.

The charting terminal at `/trading` fills the viewport and has its own toolbar with **Dashboard**, mode control, theme toggle and profile menu. See [Charting Terminal](../32-charting-terminal/README.md). The agent and the Historify chart view start with the rail folded to icons, to give the page the width, until you fold or open it yourself.

## Main Destinations

| Destination | Route | Purpose |
|---|---|---|
| Dashboard | `/dashboard` | Funds and master-contract status |
| Orderbook | `/orderbook` | Orders and GTT triggers/history |
| Tradebook | `/tradebook` | Executed trades |
| Positions | `/positions` | Current positions and exits |
| Trading | `/trading` | Charting terminal, chart orders, scripts, backtests and deployments |
| Platforms | `/platforms` | TradingView, GoCharting and other integration entry points |
| Strategies | `/strategy` | Batch and signal strategies with RMS; see the [strategy guide](../../prompt/strategy_rms_documentation.md) |
| Logs | `/logs` | Live/sandbox logs, security, traffic and latency views |
| Tools | `/tools` | [Options and portfolio analytics](../31-tools/README.md) |

## Profile Menu and Quick Access

With the side rail, and on a phone, the profile menu holds only what belongs to your account: **Profile**, **API Key**, **Connected devices** and **Logout**. The side rail and the phone menu list every other page.

With the **Top bar** style, and in the charting terminal, nothing else on the screen leads to those pages, so the profile menu lists them too, under the side rail's headings: **PnL Tracker**, **Holdings** and **Action Center** under Books, **Scalping** under Terminals, **Python Strategies**, **Flow Editor** and **Alerts** under Automate, **Historify**, **Search** and **Master Contract** under Data, and **Sandbox**, **Leverage**, **Admin** and **Docs** under System. Where this guide says to open a page from the side rail, look there.

The Flow editor, Historify and the Playground fill the screen and have a profile menu of their own, which lists all of these pages.

The Telegram and WhatsApp pages open from **Alerts**.

Entries follow broker capabilities: Holdings is hidden for a crypto broker, and Leverage appears only when the broker supports leverage configuration.

| Workflow | Route | Guide |
|---|---|---|
| Save or edit broker keys | `/broker/config` | [Broker Connection](../06-broker-connection/README.md); also available from Profile's Broker tab |
| API key and Auto/Semi-Auto order mode | `/apikey` | [API Key Management](../09-api-key-management/README.md) |
| Approve queued orders | `/action-center` | [Action Center](../22-action-center/README.md) |
| Host Python scripts | `/python` | [Python Strategies](../20-python-strategies/README.md) |
| Build no-code workflows | `/flow` | [Flow Visual Builder](../21-flow-visual-builder/README.md) |
| Security events and IP bans | `/logs/security` | [Security Settings](../27-security-settings/README.md) |
| API request metadata | `/logs/traffic` | [Traffic Logs](../26-traffic-logs/README.md) |
| Order latency | `/logs/latency` | [Latency Monitor](../25-latency-monitor/README.md) |
| Agent settings and Remote MCP administration | `/admin` | Agent Configuration card and [Remote MCP](../remote-mcp.md) |

Historify (`/historify`) downloads local market history and opens its chart view at `/historify/charts`. Scalping (`/scalping`) is a separate terminal for index options using NRML or MIS; see the [Scalping guide](../../scalping/PRD.md). WhatsApp setup is described in [WhatsApp alerts](../../whatsapp.md).

## Mode and Theme Controls

**Live** sends supported orders to your broker; **Analyze** uses the sandbox. This setting applies across the instance, including external API clients. The theme toggle switches light/dark appearance in Live and is disabled in Analyze, which uses the analyzer theme.

Auto/Semi-Auto order mode is a separate control on **API Key**. Semi-Auto queues supported placements for approval; it does not turn live orders into sandbox orders. Read [Action Center](../22-action-center/README.md) before using it for automated entries or exits.

## Orders and Charts

Orderbook, Tradebook and Positions offer a chart action for an instrument. It opens `/trading` with that symbol and exchange. Placement success means acceptance, not a completed fill: check the order's status and trades before treating it as a position.

Use the shortcuts documented for each surface. The charting terminal and Flow editor have their own shortcut sets; there is no application-wide command palette documented by the current interface.

---

**Previous**: [07 - Dashboard Overview](../07-dashboard-overview/README.md)

**Next**: [09 - API Key Management](../09-api-key-management/README.md)
