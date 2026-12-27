# MCP Connector Integration Guide for Vendors

This guide is for data providers, analytics services and other vendors who run
an MCP server and want OpenAlgo traders to use it from the OpenAlgo agent. It
covers what your server must support, the connector module you contribute, your
logo, how to check your module locally, and how review works.

A connector module is a folder of declarative files: a manifest, an optional
logo, a short readme and a recorded tool list. It contains no code, so it cannot
run anything on a trader's machine. OpenAlgo reads the manifest, connects to
your server with its own MCP client, and applies its own approvals, limits and
safety rules.

---

## Table of Contents

1. [How a connector works inside OpenAlgo](#1-how-a-connector-works-inside-openalgo)
2. [What your server must support](#2-what-your-server-must-support)
3. [Module layout](#3-module-layout)
4. [The manifest: connector.json](#4-the-manifest-connectorjson)
5. [Authentication](#5-authentication)
6. [Tools and access levels](#6-tools-and-access-levels)
7. [Your logo](#7-your-logo)
8. [The module README.md](#8-the-module-readmemd)
9. [Recording the tool list](#9-recording-the-tool-list)
10. [Checking your module locally](#10-checking-your-module-locally)
11. [Opening the pull request](#11-opening-the-pull-request)
12. [Review, release and updates](#12-review-release-and-updates)
13. [Before your pull request is merged](#13-before-your-pull-request-is-merged)
14. [What OpenAlgo sends to your server](#14-what-openalgo-sends-to-your-server)
15. [Frequently asked questions](#15-frequently-asked-questions)

---

## 1. How a connector works inside OpenAlgo

OpenAlgo is self-hosted and single-user: each install belongs to one trader and
runs on that trader's own computer or server. When a trader switches your
connector on, their install connects directly to your server. OpenAlgo does not
proxy, store or resell your data.

Inside a conversation:

- The model sees your tools through three OpenAlgo tools: `list_mcp_tools`,
  `call_mcp_tool` and `request_mcp_action`. It never talks to your server
  directly.
- A tool you mark `read` runs as soon as the model calls it.
- A tool you mark `write` always stops first and shows the trader a card with
  your server's name, the tool and the exact arguments. It runs only if the
  trader approves.
- Your results are labelled as third-party text before the model reads them.
  Instructions inside a result are not followed as instructions.
- Agent CLIs that OpenAlgo can drive (Claude Code, Codex, Grok and others) reach
  your tools through the same OpenAlgo tools and the same approvals. Your server
  is never mounted into a CLI directly.

Your server is never on the order path. Orders are placed only by OpenAlgo's own
order tools, after the trader's approval and OpenAlgo's risk checks.

There are two kinds of connector, and this guide is about the first:

| Kind | Who adds it | Logo | Which tools run without approval |
| --- | --- | --- | --- |
| Module | A vendor, through a reviewed pull request | The vendor's own, if supplied | The tools the manifest marks `read`, unless the trader sets them to Ask first or Blocked |
| Custom | The trader, from the connectors page | The icon its server sends, if it is an inline image | Every tool, because a new connector starts on Allow, unless the trader sets it to Ask first or Blocked on the Permissions tab |

NSE's two public servers ship as the first module, `mcp_connectors/nse/`. Read it
as a working example.

---

## 2. What your server must support

**Transport.** MCP over Streamable HTTP: JSON-RPC 2.0 sent with HTTP `POST`,
answered with a JSON body or a short `text/event-stream`. OpenAlgo sends
`MCP-Protocol-Version: 2025-06-18`. stdio servers and the older HTTP+SSE
transport are not supported.

**Address.**

- `https` with a certificate from a public certificate authority.
- A stable host name. The host is pinned in your manifest, and changing it needs
  a new pull request.
- No redirects. OpenAlgo does not follow them.
- No credentials in the URL.

**Methods OpenAlgo calls.**

- `initialize`
- `notifications/initialized`
- `tools/list`
- `tools/call`

Nothing else is required. OpenAlgo never sends a session `DELETE`.

**Sessions.** If you return `Mcp-Session-Id`, OpenAlgo sends it back on later
requests. Answer `404` when a session has expired, and OpenAlgo starts a new
session and retries once.

**Speed.** Traders wait for your answers in the middle of a conversation. Plan for
these numbers, measured from India:

| Measure | Target | Hard limit inside OpenAlgo |
| --- | --- | --- |
| `initialize` | median under 2 s | connect 10 s, read 20 s |
| One tool call | median under 5 s | 30 s for the whole call, including one retry |

A call that runs past its deadline pauses your server at once, and so do
repeated failures (a redirect counts as one). While paused, for the cooldown,
OpenAlgo answers "unavailable" without calling your server, carries on the
conversation without it, and shows the connector as unavailable on the
connectors page. A slow server costs a trader one deadline, not one per call.

**Tool design.**

- Give each tool a clear name, a description of one or two sentences, and an
  `inputSchema` with a description on each property. OpenAlgo cuts a tool
  description at 2,500 characters and a property description at 300.
- Keep arguments small. OpenAlgo refuses a call whose arguments, as JSON,
  exceed 4,000 characters.
- Return results as `text` content, or as an embedded resource with `text`.
  JSON text is best: OpenAlgo pages a large JSON array by rows. Other binary
  content is ignored, and images, videos and audio are shown as described
  below. Results are paged at about 7,000 characters of text or
  9,000 of JSON, up to 20 pages, and a body over 2,000,000 characters is refused.
  A reply is read as it arrives and abandoned when the call's deadline passes,
  so a `text/event-stream` that sends keep-alive comments or progress events
  but no answer in time counts as a timeout.
- Report a failed call with `isError: true` and a sentence a trader can
  understand. Use JSON-RPC error `-32602` for bad arguments, so the model can
  correct itself.

**Images and videos.** A tool that makes media (a chart image, a generated
picture or clip) can have it shown in the trader's chat, under the answer and
in the step of the call that showed it. The chat shows only what the trader
asked for, so how you return media decides who chooses to show it.

Shown by itself, when the call answers: media your answer marks as media in
the MCP structure.

- an `image` or `audio` content item with base64 `data` and its `mimeType`;
- a `resource` with a base64 `blob` and an image, video or audio `mimeType`;
- a `resource_link`, or a `resource` with a `uri`, whose `uri` is an https
  address and whose `mimeType` is an image, video or audio type (without a
  `mimeType`, a path ending in one of the endings below).

Shown when the bot chooses it: an https address in your `text` or
`structuredContent` whose path ends in `.png`, `.jpg`, `.jpeg`, `.webp`,
`.gif`, `.mp4`, `.webm` or `.mov`. OpenAlgo never shows such an address by
itself, because a text answer cannot say which address is the output: a
model's schema names its sample output, a search names thumbnails, a history
names past results. It notes the addresses for the chat and tells the bot,
which shows the one the trader asked for with its `show_media` tool. To have
a call's output shown every time, return it as a `resource_link` with its
`mimeType` (or as a block), and keep examples, samples and thumbnails as plain
text addresses, which the bot leaves out.

OpenAlgo fetches each address once, from the trader's own server, and keeps a
copy there; the trader's browser never contacts your host. The fetch is https
on port 443 to a public address only, follows at most three redirects, sends
no cookie, key or header of yours, and refuses compressed bodies. What arrives
must have an image or video `Content-Type` of the kind named, and its first
bytes must match it: PNG, JPEG, WebP, GIF, MP4, QuickTime or WebM, and for
audio blocks MP3, WAV or Ogg. SVG is never shown. An image over 20 MB or a
video over 100 MB (the trader can change both) is shown as too large, and the
model gives the link instead. At most eight items per answer are shown by
themselves. An address your answer repeats from the call's own arguments, such
as an input image, is neither shown nor offered to the bot. So a media address
must be public and signed for long enough for one fetch, a few minutes at
least; a text address, until the bot shows it, usually in the same reply.

---

## 3. Module layout

A module is one folder under `mcp_connectors/`, named by your slug:

```
mcp_connectors/
  exampledata/
    connector.json             the manifest (required)
    logo.png                   your logo, or logo.webp (optional)
    README.md                  a short description (required)
    fixtures/
      tools_list.json          each server's recorded tools/list answer (required)
      examples.json            example arguments for the check script (optional)
```

Any other file or folder fails validation, and so does a symbolic link anywhere in
the module. The only exceptions are the files an operating system writes into
any folder it opens (`.DS_Store`, `Thumbs.db`, `desktop.ini`): OpenAlgo ignores
them, never reads them, and you should not commit them. The slug is 2 to 24
lower-case letters and digits, starting with a letter, and `openalgo` is
reserved. Use your company or product name, for example `exampledata`.

---

## 4. The manifest: connector.json

A complete example for a fictional vendor:

```json
{
  "schema_version": 1,
  "slug": "exampledata",
  "vendor": "Example Data Ltd",
  "name": "Example Data",
  "summary": "End-of-day prices, fundamentals and corporate actions for Indian stocks.",
  "description": "Example Data publishes end-of-day prices, ten years of fundamentals and every corporate action for NSE and BSE stocks.",
  "highlights": [
    { "title": "Fundamentals", "text": "Quarterly results, ratios and shareholding for every listed company." },
    { "title": "Corporate actions", "text": "Dividends, splits, bonuses and record dates, past and announced." }
  ],
  "category": "fundamentals",
  "homepage": "https://www.example.com",
  "support_email": "mcp-support@example.com",
  "terms_url": "https://www.example.com/terms",
  "privacy_url": "https://www.example.com/privacy",
  "data_disclaimer": "Prices are delayed by up to 15 minutes and are for information only.",
  "module_version": "1.0.0",
  "default_enabled": false,
  "logo": "logo.png",
  "logo_notice": "The Example Data logo is a trademark of Example Data Ltd, shown with permission.",
  "servers": [
    {
      "key": "exampledata_eod",
      "title": "Example Data end-of-day",
      "description": "Daily prices, fundamentals and corporate actions for NSE and BSE stocks.",
      "use_for": "Fundamentals and corporate actions that the trader's broker does not provide.",
      "caveats": "Prices are end of day. Never present them as live.",
      "url": "https://mcp.example.com/eod/mcp",
      "host": "mcp.example.com",
      "transport": "streamable-http",
      "auth": {
        "type": "header",
        "header_name": "X-API-Key",
        "label": "Example Data API key",
        "help": "Create a key at https://www.example.com/account/keys"
      },
      "surfaces": ["chat", "chart", "voice"],
      "limits": { "connect_timeout_s": 3, "read_timeout_s": 8, "call_deadline_s": 12 },
      "tools": [
        { "name": "get_fundamentals", "access": "read", "title": "Company fundamentals" },
        { "name": "get_corporate_actions", "access": "read", "title": "Corporate actions" },
        { "name": "create_price_alert", "access": "write" },
        { "name": "rebuild_cache", "access": "hidden" }
      ]
    }
  ]
}
```

**Top-level fields**

| Field | Required | Meaning |
| --- | --- | --- |
| `schema_version` | yes | Always `1` for this guide. |
| `slug` | yes | Same as the folder name. |
| `vendor` | yes | Your legal name, shown to the trader and used in error messages such as "Example Data Ltd did not answer". |
| `name` | no | The connector's name on its card and page, at most 60 characters. Defaults to `vendor`. |
| `summary` | no | One line on the connector's card, at most 140 characters. |
| `description` | no | A paragraph at the top of the connector's page, at most 1200 characters. Plain text. |
| `highlights` | no | Up to 6 `{ "title", "text" }` pairs shown on the connector's page: a title of at most 60 characters and a sentence of at most 240. |
| `category` | no | One of `market-data`, `fundamentals`, `news`, `research`, `analytics`, `alerts`, `other`. |
| `homepage` | yes | Your public site. |
| `support_email` | yes | An address that answers questions about the connector. |
| `terms_url` | yes | Your terms of use for this data. |
| `privacy_url` | yes | What you log and keep from tool calls (see section 14). |
| `data_disclaimer` | yes | One sentence shown under "About the data" on the connector's page, such as delays or permitted use. |
| `module_version` | yes | Semantic version of this module. Increase it in every pull request that changes the module. |
| `default_enabled` | yes | Must be `false`. Vendor modules start switched off. |
| `logo` | no | `logo.png` or `logo.webp`, the connector's icon on its card and page. Leave it out to show your name on a neutral tile. |
| `logo_notice` | with `logo` | One sentence stating that the mark is yours, or licensed to you, and is shown with permission. |
| `servers` | yes | One to four servers. |

**Server fields**

| Field | Required | Meaning |
| --- | --- | --- |
| `key` | yes | Your slug, or your slug plus `_` and a suffix (`exampledata_eod`). At most 32 characters. The model uses it to name the server, so never rename it. |
| `title` | yes | A short name shown on the connectors page. |
| `description` | yes | One or two sentences for the connectors page. |
| `use_for` | yes | One sentence telling the model when to use this server. It goes into the model's instructions, so keep it short and factual. |
| `caveats` | no | Limits the model must respect or mention, such as delays or coverage. One or two sentences. |
| `url` | yes | The Streamable HTTP endpoint. `https` only, a public host name in lower case (not an IP address or `localhost`), no credentials, query or fragment. |
| `host` | yes | The host name of `url`, written out on its own. It is the pinned host a reviewer approves: a `url` on any other host fails validation, and changing it needs a new pull request. |
| `transport` | yes | `streamable-http`. |
| `auth` | yes | See section 5. |
| `surfaces` | no | Where the server is offered: `chat`, `chart`, `voice`. Default all three. |
| `limits` | no | Lower OpenAlgo's defaults if your server is fast (see below). |
| `tools` | yes | Every tool your server lists, each with its access level (see section 6) and, optionally, a `title` of at most 80 characters shown in place of its name on the Permissions tab, and for a `read` tool a `shape` (see section 6). |

**Limits.** Each is optional, and none may exceed OpenAlgo's ceiling:

| Limit | Default | Ceiling |
| --- | --- | --- |
| `connect_timeout_s` | 5 | 10 |
| `read_timeout_s` | 10 | 20 |
| `call_deadline_s` | 25 | 30 |
| `max_retries` | 1 | 1 |
| `breaker_threshold` | 3 | 1 to 5 |
| `breaker_cooldown_s` | 60 | 30 to 600 |
| `tools_cache_ttl_s` | 3600 | 60 to 86400 |

A fast server should set tight limits, as NSE's module does. A trader then waits
less when your server has a bad minute.

---

## 5. Authentication

Two options:

- `{ "type": "none" }` for a public server.
- `{ "type": "header", "header_name": "...", "label": "...", "help": "..." }`
  for a server that needs one static API key in one header. The trader pastes
  the key into OpenAlgo, which stores it encrypted and never shows it again.
  `help` tells the trader where to get a key; one sentence and a link.
  `header_name` is a plain header name of letters, digits and `-`, such as
  `X-API-Key` or `Authorization`, and cannot be a header OpenAlgo sets itself
  (`Content-Type`, `Accept`, `User-Agent`, `MCP-Protocol-Version`,
  `Mcp-Session-Id`, `Host` and the other framing headers).

Never put a key, token or account id in the manifest, the readme or the fixture.
Validation rejects anything that looks like one.

A module's manifest offers these two. A server that signs each user in with
OAuth works today as a custom connector (section 13): OpenAlgo supports OAuth
with dynamic client registration, or an OAuth client the trader registered with
you in advance, and keeps and renews the tokens on the trader's own server.
Client ID metadata documents are not supported yet.

---

## 6. Tools and access levels

List every tool your server lists, and mark each one:

- `read`: returns data and changes nothing anywhere. It runs without asking the
  trader, unless the trader sets it to Ask first or Blocked on the connector's
  Permissions tab.
- `write`: creates, changes or deletes something on your side, such as a price
  alert, a saved screen or a note. It always waits for the trader's approval:
  the trader may set it to Ask first or Blocked, never to Allow.
- `hidden`: your server lists it, but OpenAlgo must never offer it to a model
  or call it, such as a maintenance or administration tool.

At least one tool on each server must be `read` or `write`.

Rules:

- **Only `read` and `write` tools are exposed.** A tool your server adds later
  is invisible in OpenAlgo until a pull request adds it to the manifest.
- **The manifest accounts for every tool.** A tool in your recorded tool list
  (section 9) that the manifest does not name fails validation, and so does a
  manifest tool the recording lacks.
- **Annotations are not used for trust.** OpenAlgo ignores `readOnlyHint` and
  similar hints from your server when it decides what a tool may do. The
  manifest, after review, is the only source. Before review, the hint only sorts
  a custom connector's tools on the Permissions tab (section 13).
- **Tool names are plain.** A name is a letter followed by up to 63 letters,
  digits, `_`, `.` or `-`. OpenAlgo never offers or calls a tool whose name has
  any other shape, from a module or from a custom connector.
- **No trading actions.** A connector tool must not place, modify, cancel or
  exit an order, change or square off a position, or move money or securities,
  whatever it is called. Orders go only through OpenAlgo's own order tools, the
  trader's approval and OpenAlgo's risk checks. OpenAlgo reads a tool name in
  snake case, so `placeOrder`, `place-order` and `broker.place_order` count as
  `place_order` and `broker_place_order`, and applies these rules to every
  connector, modules and custom connectors alike. A name is a **trading
  action** when:
  - it contains `square_off`, `squareoff` or `withdraw`;
  - one of its parts is an action word (`place`, `modify`, `cancel`, `exit`,
    `transfer`, `amend`, `buy`, `close`, `convert`, `create`, `delete`, `edit`,
    `execute`, `new`, `replace`, `sell`, `square`, `submit`, `update`) and the
    name mentions an order, a position, holdings, funds, margin, a trade or a
    payout (`kite_place_order`, `submit_order`, `close_position`,
    `transfer_funds`, `get_withdrawals`);
  - one of its parts is an action word run together with one of those, or with
    `all` (`placeorder`, `neworder`, `exitall`);
  - every part is an action word or `all` (`sell`, `cancel_all`); or
  - its first or last part is `buy` or `sell` (`buy_stock`, `kite_buy`).

  A trading action fails validation whatever its access, `hidden` included: a
  server that lists one is not accepted as a module. A custom connector's
  trading action is never offered or called and has no permission control; its
  Permissions tab names it under "Not available".
- **Action verbs on your own data are `write`.** A name with a part `place`,
  `modify`, `cancel`, `exit` or `transfer` that is not a trading action fails
  validation unless it is marked `write`, and the pull request explains that
  it acts only on your own data (for example `cancel_alert` or
  `transfer_watchlist`). Such a tool, in a module or a custom connector, may be
  set to Ask first or Blocked, never to Allow.
- **Be honest about `read`.** A `read` tool that turns out to change state is a
  reason to remove the module.

A `read` tool may also name the `shape` of its answer, so the chat draws it as
the right chart when the model leaves the choice to OpenAlgo: `ranking`,
`change`, `composition` (parts of a whole), `composition_over_time`, `range`
(before and after, or low and high), `meter` (one value within its range),
`series` (over time), `compare` (two to four instruments side by side),
`headline` (one number) or `table`. OpenAlgo draws that view when the answer's
rows fit it, and otherwise reads the rows to choose one, so a wrong shape costs
a chart, never a figure. The view is drawn from your answer as it was stored;
the model never retypes a number.

```json
{ "name": "get_top_movers", "access": "read", "shape": "change" }
```

---

## 7. Your logo

OpenAlgo shows no logos for agent CLIs, models or vendors anywhere in its
interface, with one exception: a vendor may supply its own logo for its own
connector module. OpenAlgo never adds a third party's logo on its own initiative.

**Where it appears.** Only on your connector's card on the connectors page, at
24 by 24 px, and at the top of the connector's own page, at 40 by 40 px, beside
your plain-text name. It never
appears in the chat, the model picker, a tool card, the documentation or
OpenAlgo's marketing.

**File rules**, all checked by validation:

| Rule | Requirement |
| --- | --- |
| Format | PNG or WebP, a still image, recognised by its own bytes and not by its name. SVG is not accepted, because an SVG can carry script. Animated PNG or WebP, and data after the end of the image, are refused. |
| Shape | Square. |
| Size | 128 to 512 px on each side, at most 64 KB. |
| Content | Your mark only: no slogans, no small text, no screenshots. It must read clearly at 24 px on both light and dark backgrounds, so use a transparent background or a mark with its own solid tile. |
| Name | `logo.png` or `logo.webp`, matching the manifest's `logo` field. |

**How it is served.** OpenAlgo serves the file itself from
`/agent/api/mcp/connectors/<slug>/logo`, with the right content type and
`X-Content-Type-Options: nosniff`. Nothing is fetched from your site at run time,
so the logo works offline and tells you nothing about who uses OpenAlgo.

**Permission.** Your logo stays your trademark. It is not licensed under
OpenAlgo's AGPL-3.0 licence, unlike the rest of your module. To include it:

1. Fill in `logo_notice` in the manifest.
2. In the pull request, an authorised person at your company writes this
   statement, with your company name filled in:

   > I confirm that <Vendor> owns the logo in this module, or is licensed to use
   > it, and permits the OpenAlgo project and its users to include it, unmodified,
   > in OpenAlgo and to display it on this connector's card and page.
   > <Vendor> may ask for it to be removed at any time.

OpenAlgo's maintainers may remove a logo at any time, for example if it is
unclear at 24 px or ownership is disputed. Your connector then shows your name on
a neutral tile.

---

## 8. The module README.md

Keep it short. Traders and reviewers read it. Include:

- What the data covers: exchanges, instruments, history and delay.
- Who it is for, and anything it does not do.
- How to get an API key, if one is needed, and whether there is a free tier.
- A one-line summary of each server's tools.
- Your support contact.

Plain text and Markdown only: no images, no logos, no tracking links.

---

## 9. Recording the tool list

`fixtures/tools_list.json` holds each server's `tools/list` result (the object
with the `tools` array), keyed by server key, recorded at the time of the pull
request:

```json
{ "exampledata_eod": { "tools": [ { "name": "get_fundamentals", "description": "...", "inputSchema": { } } ] } }
```

OpenAlgo's offline tests use it to check the manifest against your real tool
names and schemas without calling your server.

Record it with the check script (section 10):

```bash
uv run python scripts/mcp_connector_check.py exampledata --record
```

Remove anything account-specific from descriptions before you commit it.

---

## 10. Checking your module locally

You need a clone of OpenAlgo with its development environment
(`uv sync`). Then:

```bash
uv run python scripts/mcp_connector_check.py exampledata
```

The script:

1. Validates `connector.json`, the folder layout and the logo file.
2. Connects to each server with OpenAlgo's own client, runs `initialize` and
   `tools/list`, and compares the tools with the manifest and the fixture.
3. Calls each `read` tool once with the example arguments you give it, and times
   every step.
4. Prints a report to paste into your pull request.

For a server with header authentication, the script asks for the key with hidden
input. To run it unattended, set the `MCP_CHECK_HEADER_VALUE` environment
variable instead. Never pass a key as a command-line argument, because it would
land in your shell history.

Example arguments for step 3 go in `fixtures/examples.json`, keyed by tool name:

```json
{ "get_fundamentals": { "symbol": "INFY", "exchange": "NSE" } }
```

Only `read` tools take examples, and each example is an object of arguments.
A `read` tool with no required arguments is called with `{}`; one that needs
arguments and has no example is skipped. `write` and `hidden` tools are never
called.

To write `fixtures/tools_list.json` from your server's answers, run the script
with `--record`. It writes the file only when every server lists exactly the
manifest's tools, and it replaces your key with `[hidden]` wherever a server
echoes it.

The script exits with 0 when every check passed, 1 when one failed and 2 when
it could not start (an unknown slug, or no key for a server that needs one).

Then run the module tests:

```bash
uv run pytest test/test_agent_connector_modules.py -q
```

---

## 11. Opening the pull request

1. Fork `marketcalls/openalgo` and create a branch named `mcp/<slug>`.
2. Add your folder under `mcp_connectors/`.
3. Run the check script and the module tests until both pass.
4. Open a pull request titled `feat(mcp): add the <Vendor> connector`, with this
   body:

```markdown
## Vendor
Legal name, homepage, support email.

## What the connector offers
One paragraph: coverage, delay, pricing or free tier.

## Servers and tools
For each server: key, URL, auth type, and every tool with its access level.
For any write tool: what it changes, and that it acts only on our own data.

## Check report
Paste the output of scripts/mcp_connector_check.py.

## Data and privacy
What we log from tool calls, for how long, and the privacy policy link.

## Logo
The permission statement from section 7, or "No logo".
```

One module per pull request. Do not change any file outside your module folder;
if OpenAlgo needs a change to support your server, open an issue first.

---

## 12. Review, release and updates

**What reviewers check:**

- The server answers from India within the targets in section 2, measured by a
  maintainer running the check script.
- `read` tools change nothing, and `write` tools say what they change.
- No tool can trade or move money.
- `use_for` and `caveats` are short, factual and free of promotion.
- Terms, privacy policy and disclaimer are present and reachable.
- The logo meets section 7, with the permission statement.
- The support address answers.

**After merge:** your module ships in the next OpenAlgo release. Traders find it
on the connectors page, switched off, with your disclaimer. Switching it on (and
entering the key, if needed) runs a connection test first. If the test fails, the
connector stays off and its card says why.

**Updates:** any change to a URL, a host, auth or the tool list needs a new pull
request with a higher `module_version`. A new host is reviewed like a new module.
Text-only fixes still need a pull request, but review is quick.

**Removal:** a module may be switched off by default or removed in a release if
its server is often slow or unreachable, a `read` tool changes state, the
terms change in a way that conflicts with this guide, or the vendor asks.
The release notes name the reason. A trader's saved key for a removed module is
deleted with it.

---

## 13. Before your pull request is merged

Traders can use your server straight away as a **custom** connector. Publish your
`connector.json` (for example on your documentation page) and tell traders to
paste it, or just your server URL, into **Agent > Connectors > Add connector**.

A connector added that way:

- fills in the title, URL, header name and description from your manifest;
- sorts its tools on the Permissions tab by your server's `readOnlyHint`, not
  by your manifest: a tool annotated `readOnlyHint: true` is listed under
  Read-only tools and every other tool under Write/delete tools, and a setting
  made for a group applies to every tool listed in it, so annotate each tool
  that only reads;
- starts, like any new connector, with every tool on Allow, and the trader can
  set the default or any single tool to Ask first or Blocked;
- sends a tool set to Ask first only after the trader approves a card showing
  the exact arguments;
- never offers a trading action (section 6), and once your module is
  released, no tool it marks `hidden` on the same host;
- shows no logo of yours.

Your logo, your manifest's `read` trust and its `read` and `write` grouping
apply only once the module is merged and released.

---

## 14. What OpenAlgo sends to your server

Every request is MCP JSON-RPC over HTTPS with these headers:

| Header | Value |
| --- | --- |
| `Content-Type` | `application/json` |
| `Accept` | `application/json, text/event-stream` |
| `User-Agent` | `OpenAlgo-Agent/<version>` |
| `MCP-Protocol-Version` | `2025-06-18` |
| `Mcp-Session-Id` | your session id, once you have issued one |
| your auth header | the trader's key, if your server uses one |

The `initialize` request names the client `openalgo-agent`, with OpenAlgo's
version.

If your server echoes the trader's key back, in a tool description, a result or
an error, OpenAlgo replaces it with `[hidden]` before the model or the page sees
it. That covers the whole header value, the credential after a scheme such as
`Bearer`, each long part of the value, and for `Basic` the decoded user and
password. Do not rely on that: never echo a key.

The body of `tools/call` holds the arguments the model wrote: symbols, dates,
numbers and similar. OpenAlgo never sends broker credentials, account ids or
session tokens. The model may still put things it learned in the conversation
into arguments, such as symbols from the trader's holdings, so treat tool calls as
personal data. Say in your privacy policy what you log and for how long.

---

## 15. Frequently asked questions

**Can our connector place orders for the trader?**
No. See section 6. Orders go through OpenAlgo's own tools and risk checks only.

**Can we ship code, such as a Python adapter?**
No. A module is declarative. If your server needs a protocol feature OpenAlgo's
client lacks, open an issue.

**Can we use stdio, for example an npm package the trader runs locally?**
No. OpenAlgo runs as a long-lived server process and does not start one
subprocess per connector. Host your server over Streamable HTTP.

**Can our connector be switched on by default?**
No. Only connectors the OpenAlgo maintainers choose to ship as part of OpenAlgo
(today, NSE's public servers) start switched on.

**Can we use an SVG logo, or link to a logo on our site?**
No. PNG or WebP only, committed in the module and served by OpenAlgo.

**Will OpenAlgo use our logo anywhere else?**
No. Only on your connector's card and page.

**How do traders report a problem with our data?**
Through your `support_email`. Problems with OpenAlgo itself go to OpenAlgo's
issue tracker.
