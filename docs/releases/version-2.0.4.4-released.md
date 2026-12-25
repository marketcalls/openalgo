# Version 2.0.4.4 Released

**Date: 20th December 2026**

**This release gives every screen of OpenAlgo a new look, the v3 look: one frame for the signed-in pages with a side rail or a top bar, three looks (Live light, Live dark and Analyzer, which no one can mistake for a live screen), its own typefaces, and buy and sell colours that never mean profit and loss. Broker Configuration now asks for each part of a joined broker key in its own box and links to each broker's setup page, and three security advisories in the frontend's development tools are cleared.**

This is the first release after 2.0.4.3, with 15 commits since that release, excluding automated frontend build commits and including this release. One of them is the v3 look (#2864), squashed from 188 commits. The v3 look is skin only: no route, socket event or server behaviour changed with it, apart from each new page now opening at its top. The one server change is Broker Configuration's, which now joins a key's parts for you and checks Shoonya, TradeSmart and Zebu keys on save.

To upgrade:
- **Migrations:** none. `cd upgrade && uv run migrate_all.py` has nothing new to run.
- **Dependencies:** no Python dependency changed. The frontend ships already built; three of its development tools moved for security advisories, which a production install never runs.
- **Your settings:** a saved accent is mapped to the three on offer (violet stays Violet, the greys become Ink, any other becomes Magenta). The navigation style (side rail or top bar) is a new setting under Profile, Theme.
- **Broker keys:** keys saved before keep working. Keys in `.env` keep the joined form.
- **Node.js, only if you installed Agent engines with npm on your own server:** update that server's Node.js to 22.24.0, 24.24.0 or 26.15.1 or later: Claude Code installed through `npm install -g` runs on it, and Codex and OpenCode installed that way start from it. Node.js 26 before 26.15.1 can be made to crash or run code by malformed JSON (CVE-2026-143945, critical); 22 and 24 do not have that one. On Ubuntu with NodeSource, `sudo apt update && sudo apt install nodejs`; with nvm, `nvm install 22` (or your line) and reinstall the engines. OpenAlgo itself needs no Node.js, and the Docker image has none: there, engines use their makers' own installers.

**Highlights**

- **The v3 look (#2864, `701f3032f`)**: one frame for the signed-in pages. A side rail lists the pages in groups (Home, Books, Terminals, Tools, Automate, Data and System), folds to icons and stays as you left it; choose **Top bar** under Profile, Theme, Navigation if you prefer the menu across the top. A thin status strip under the page shows the broker, the signed-in sessions and the version. On a phone the bottom bar holds Dashboard, Orderbook, Positions, Trading and Menu. The /trading terminal, the Flow editor's canvas, Historify and the Playground keep full-screen layouts of their own.
  - **Three looks:** Live light, Live dark and Analyzer, a petrol blueprint with a cyan accent, dashed hairlines and a hatched strip along the top edge of every page, so a sandbox screen never passes for a live one.
  - **Accents:** Magenta (the default), Violet or Ink.
  - **Colour means one thing:** buy is blue and sell is orange everywhere; green and red mean profit and loss only.
  - **Type:** Mona Sans for words and Geist Mono for figures, symbols and IDs, served by your install (SIL Open Font License, about 380 KB).
  - **A value the server did not send reads `--`**, and destructive actions on a page use the outline style, with the solid button kept for the dialog that confirms them.
  - **Words follow the market:** on a crypto broker the order ticket names the coin a fractional lot counts in, and the OI Profile's axes read in lakh and crore on Indian exchanges.
  - **/trading on a phone and a tablet:** below 768 px a tab bar for Chart, Watchlist, Orders, Positions and More, and the order ticket as a bottom sheet with 44 px rows; from 768 to 1279 px side panels open as a drawer over the chart.
  - **Pages before the app opens:** the home, download, sign-in and FAQ pages get new wording, the download page offers the latest apps (OpenAlgo Desktop 1.0.13, FastScalper 0.1.1 and the Chrome Plugin 2.0.1) and gains the public header, and every page before the app opens ends with the same footer, version included.
- **Setup and Select Broker in their familiar layout (`aa42fcee4`, `93e2b1fb2`, `eeb62c7a5`)**: the setup page keeps its welcome and form side by side, and Select Broker keeps its broker cards apart in a centred column, three across on a wide screen, in the v3 look.
- **A box for each part of a joined broker key (`c58e6bde7`)**: 5paisa, Dhan, Flattrade, Shoonya, TradeSmart and Zebu read one key made of two or three values joined by `:::`, which Broker Configuration asked you to type that way. It now has a box for each value, named as the broker names it (for 5paisa: User Key, User ID and Client Code), and joins them for you. A new key is saved only with every box filled; leave them all blank to keep the saved one. Shoonya, TradeSmart and Zebu keys are now checked on save, as the other three were.
- **Each broker's setup page (`c58e6bde7`)**: under the broker's note, "How to get your {broker} keys" opens the broker's page on docs.openalgo.in, which shows where the broker lists each key. CoinDCX and Delta Exchange have no page there yet, so they show no link.
- **Select Broker after your sign-in ends (`123499819`)**: it takes you to sign in. It showed "Cannot read properties of null (reading 'data')" instead, because the page did not ask for a JSON answer and could not read the login page the server sent. Broker Configuration is fixed with it, and an answer the broker pages cannot read now asks you to reload.
- **Security advisories cleared (`170d6abc9`)**: vite to 8.1.7 (GHSA-p4f5-76q4-ffq7, critical: the development server, when reachable from the network, let a caller run code), css-what to 8.1.0 (GHSA-4x64-245j-54h4) and semver to 7.8.6 (GHSA-rfgr-cjwv-66j6). All three are development tools a production install never runs. `npm audit` reports no known vulnerabilities.
- **The December Node.js security releases (`71e8b2cbd`)**: Node.js 22.24.0, 24.24.0 and 26.15.0 fix 17 issues, four of them high, and 26.15.1 fixes a critical memory corruption in JSON.parse. Building the frontend now needs one of them (`engines` and `.nvmrc`); CI and the Docker build already use 22.24.0. Owners who run npm-installed Agent engines on their own server should update that server's Node.js (above).
- **How OpenAlgo is built (#2858 `485aba2b2`, #2859 `166c16afe`, `fd39b55a7`, `9a02aa7ab`)**: the quick check and its Stop hook run on macOS and Windows, the building-with-Claude-Code page covers Docker and what protects main, the login eval names the cases it failed, and the CoinDCX tests fake the rate limiter's clock for their module alone.

**Still not done**

- On a phone, /trading shows no symbol with its last price and change in its first band, and no trade bar with bid and ask: each needs a new data path to the page.
- The /trading toolbar's layout and link buttons keep the app's own icons rather than the chart engine's glyphs.
- **Jump to**, a field in the top bar that opens a list of pages, waits to be approved as a feature.
- A connection entry in the status strip: nothing in the app keeps the live feed's state where the strip can read it.
- On a crypto broker the /trading toolbar's quantity box counts lots and says Lots, as before; the order ticket already names the coin.

**Dependencies**

- No Python dependency changed, and no package is added.
- Frontend development tools: vite **8.1.6 to 8.1.7**, css-what **7.0.0 to 8.1.0** (an npm override, because svgo 4.1.0, the newest, still asks for 7), semver **7.7.3 to 7.8.6**.
- Building the frontend needs Node.js **22.24.0, 24.24.0 or 26.15.1** or later (was 22.23.4, 24.22.1 or 26.12.1); `.nvmrc` 24.22.1 to 24.24.0.
- Known and not yet fixable: orjson 3.12.0 carries four advisories published on 8 to 10 December (PYSEC-2026-4403 to 4406), and no release fixes them yet; 3.13.0, the newest, is affected too. OpenAlgo's own code does not call orjson; kaleido needs it and plotly uses it to serialise OpenAlgo's own chart data. It moves when a fixed release appears.
- Mona Sans and Geist Mono are bundled with the frontend, each under the SIL Open Font License 1.1 with its licence file beside it.

**Contributors**

- **@marketcalls**: the v3 look, Setup and Select Broker in their familiar layout, the broker key boxes and setup links, the Select Broker fix, the security updates, the Node.js floor, the Claude Code check and the release.

**Links**

- Repository: https://github.com/marketcalls/openalgo
- Documentation: https://docs.openalgo.in
- Python SDK: https://pypi.org/project/openalgo/
- Discord: https://www.openalgo.in/discord
- YouTube: https://www.youtube.com/@openalgo
- Issues: https://github.com/marketcalls/openalgo/issues

The full list of changes is in [CHANGELOG.md](../CHANGELOG.md).
