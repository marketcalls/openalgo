# Version 2.0.3.9 Released

**Date: 30th November 2026**

**This release lets a signed-in device read your OpenAlgo web watchlists, so OpenAlgo TV can show the lists you already keep on the web, and brings MCX, GTT orders, order updates and a live option chain to the INDmoney broker.**

This is the first release after 2.0.3.8, with 4 commits since that bump, excluding automated frontend build commits and including this release. There is nothing to migrate: run `cd upgrade && uv run migrate_all.py` as usual and it reports nothing to do. Upgrade if you use OpenAlgo TV or OpenAlgo Mobile with device sign-in, or trade through INDmoney.

**Highlights**

- **Devices read your web watchlists (`66c9fb502`, #2531)** - a device signed in with device sign-in can now read your OpenAlgo web watchlists, read-only, through `GET /watchlist/api/device/lists`. It needs the **Charts** permission, which a device already holds for chart sync, so no new permission appears on the approval page. The reply is your lists and their symbols in the order the web shows them, with an ETag so an unchanged list costs nothing to read again. Every other watchlist route stays web-only: a device cannot create, rename, reorder or delete a list. Device discovery (`/.well-known/openalgo-device`) now names the route in a `watchlists` block, so an app knows this server has it. OpenAlgo TV shows these lists; on 2.0.3.8 and older it shows a default list.
- **The Charts permission says it covers watchlists (`66c9fb502`, #2531)** - the approval page and Connected devices now describe Charts as your chart layouts, indicators and their settings, drawings, OpenScript studies and watchlists. Devices you approved before this release keep Charts, and from this release Charts also lets them read your watchlists. OpenAlgo Mobile 0.2.0 does not read them; OpenAlgo TV does. To withhold watchlists from a device, untick Charts when you approve it, or sign it out on Connected devices.
- **INDmoney: MCX, GTT orders, order updates and a live option chain (`c4d0642e3`, #2529)** - MCX commodity orders, positions, trades and master contracts (the `COMMODITY` segment, OpenAlgo symbols, tick sizes in rupees); GTT orders placed, modified and cancelled as INDstocks smart orders, including the stop-loss and target legs of an entry order (a standalone OCO is refused with a message saying why); the option chain streamed from the quote feed, with Quote and Depth on one instrument sharing one broker subscription; multiquotes with real bid and ask; quote ticks with the right LTP, fixing quotes refused for "Invalid LTP value: 0"; the documented order-update status codes, with partial fills worked out from the lot fields; TOTP tokens from `api.indmoney.com`; history that includes its end date; and master-contract fixes for NSE cash symbols that share a name with a debt row, and for index rows.
- **Documentation clean-up (`a7c5969df`)** - unused chart tarballs dropped, and the remaining docs use partial clones.

**Dependencies**

- No dependencies changed.

**Contributors**

- **@marketcalls** - device watchlists and the Charts wording (#2531), the documentation clean-up, and the release.
- **@Kalaiviswa** - INDmoney MCX, GTT orders, order updates and the live option chain (#2529).

**Links**

- [Repository](https://github.com/marketcalls/openalgo)
- [Documentation](https://docs.openalgo.in/)
- [Python SDK](https://pypi.org/project/openalgo/)
- [Community](https://www.openalgo.in/discord)
- [Videos](https://www.youtube.com/@openalgo)
- [Issue tracker](https://github.com/marketcalls/openalgo/issues)
