# NSE

NSE (National Stock Exchange of India) runs two public MCP servers. OpenAlgo
ships both as built-in connectors: they are on from the first start, need no
login and no API key, and can be switched off on the connectors page of
**Agent > Configuration**. They cannot be edited, deleted or pointed at another
address.

NSE provides this data for informational and educational purposes, not for
real-time trading, commercial deployment, or training AI models. Your broker
remains the source for live quotes, orders and your account.

## NSE bhavcopy

End-of-day prices and volumes for NSE cash market stocks, with about five years
of history. Address: `https://mcp.nseindia.in/bhavcopy/cm/mcp`.

- `get_stock_history`: daily price and volume history for one stock.
- `get_ltp_by_date`: a stock's closing price on a date.
- `get_52_week_high_low`: the 52-week high and low, with their dates.
- `moving_average`: a simple moving average of closing prices.
- `get_volume_analysis`: the volume trend over a number of trading days.
- `compare_stocks`: returns and drawdown compared across several stocks.
- `get_bulk_quote`: the latest end-of-day snapshot for many stocks at once.
- `get_top_movers`: the top gaining and losing stocks on a date.
- `get_top_by_volume`: the most traded stocks on a date.
- `get_market_breadth`: advancing and declining counts for a date.
- `get_corporate_actions`: dividends, splits, bonuses and other actions.
- `search_symbols`: finds a symbol from a company name or part of a symbol.
- `nse_lookup_symbol`: looks up symbols by keyword, without prices.

## NSE cash market

A live snapshot of the cash market, delayed by 1 to 3 minutes. Address:
`https://mcp.nseindia.in/cmmkt/mcp`.

- `nse_get_market_movers`: live top gainers and losers.
- `nse_get_gainers` and `nse_get_losers`: the top gainers or losers across
  all indices.
- `cm_get_live_gainers` and `cm_get_live_losers`: gainers or losers grouped
  by index.
- `cm_get_stock_quote`: the live quote for one stock by its exact symbol.
- `cm_get_live_market_data`: live data for one index or variation.
- `cm_get_equity_stocks`, `cm_get_sme_stocks`, `cm_get_call_auction_stocks`
  and `cm_get_bond_stocks`: live data for each segment.
- `cm_get_data_status` and `cm_get_allstocks_status`: how fresh the live data
  is.

## What OpenAlgo does with it

Every tool here only reads data. OpenAlgo exposes exactly these 26 tools. NSE's
servers list 17 more, among them a maintenance tool that clears NSE's own
cache; `connector.json` marks those `hidden`, and OpenAlgo never offers or
calls them. A tool NSE adds later stays hidden until an OpenAlgo release adds
it. Results are treated as third-party text. When NSE's servers are slow or down, OpenAlgo
answers that the source is unavailable within a few seconds and the
conversation carries on without it.

## Support

NSE did not contribute this module; OpenAlgo's maintainers keep it. Report a
problem with the connector to the OpenAlgo issue tracker or the support address
in `connector.json`. NSE's terms of use apply to the data.
