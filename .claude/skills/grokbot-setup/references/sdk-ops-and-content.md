# SDK gotchas, operations and content rules

## SDK gotchas

- Load the API key in the shell with `set -a; . ./.env; set +a` in the research
  project; `python-dotenv` may not be installed there. Then
  `api(api_key=os.environ["OPENALGO_API_KEY"], host=os.environ["OPENALGO_HOST"])`.
- `history(symbol=..., exchange=..., interval=..., start_date=..., end_date=...)`:
  the SDK takes keyword arguments only; dates as `YYYY-MM-DD`. Intraday
  intervals like `1m`, `5m`, `1h`; daily is `D`. `source="db"` reads Historify
  instead of the broker.
- NFO symbol formats:
  - Futures: `NIFTY27OCT26FUT` (underlying + DDMMMYY + FUT).
  - Options: `NIFTY19OCT26<strike>CE` / `PE`, for example `NIFTY19OCT2624000CE`.
  - Weekly and monthly expiries use the same DDMMMYY form; take the real
    expiry dates from `expiry()` or the master contract, never compute them.
- `optionchain(underlying=..., exchange=..., expiry_date=..., strike_count=...)`: `exchange` is
  the underlying's exchange (`NSE_INDEX` for NIFTY), `expiry_date` is `DDMMMYY`.
- Tickers get renamed (for example after a company rename); search with
  `search` or the master contract when a symbol returns nothing.

## Routines

- The broker login happens only in the daily login routine
  ([login-routines.md](login-routines.md)) unless the user asks; other routines
  (Historify verify, reports) report a disconnected broker, never log in.
- Never push, merge or open PRs on the user's repos without their go-ahead.

## Content rules for public posts

- Never name a broker in public content (articles, posts, screenshots) and
  never show funds, margins or account balances. Crop broker badges out of
  screenshots.
- Market posts: analysis, statistics and factual summary only; no
  recommendations or levels framing.
- Never post or send anything externally without the user's explicit ask.
