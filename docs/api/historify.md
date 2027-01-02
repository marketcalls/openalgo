# Historify automation

Send JSON with the administrator's OpenAlgo `apikey` to these POST endpoints.
Historify uses one watchlist, job store and scheduler per installation.
Device tokens and browser cookies cannot authorize these operations.
Use HTTPS for remote connections and keep keys out of URLs and logs.

| Path under /api/v1/historify/ | Additional request fields | Success response fields |
|---|---|---|
| watchlist/list | None | data, count |
| watchlist/add | symbol, exchange | message |
| watchlist/bulk | symbols, an array of 1–500 symbol/exchange objects | added, skipped, failed, renamed, total |
| watchlist/remove | symbol, exchange | message |
| download | from_date, to_date, optional data_interval and incremental | job_id, total_symbols, incremental |
| jobs/status | job_id from download | job with id, status, total_symbols, completed_symbols and failed_symbols |
| schedules/create | schedule_type and timing fields below, optional data_interval, name and lookback_days | schedule_id |

Use OpenAlgo symbols and upper-case exchange codes. Inspect the bulk response's
`failed` list even on success. Removing an entry leaves its stored candles intact.
Use ISO dates (YYYY-MM-DD) in chronological order and a JSON boolean for
`incremental` (default false). Both `daily` (default) and `D` select daily
candles. Use `1m` for one-minute candles. Downloads snapshot the watchlist
and run asynchronously. A successful request means the job was accepted.
Use the existing history endpoint with `source="db"` to read stored candles.

For `daily` schedules supply `run_time` in 24-hour HH:MM India time. For
`interval` supply `interval_value` (1–1440) and optionally `interval_unit`
(`minutes` by default or `hours`). The lookback is 1–365 days, default 1.
A schedule downloads the current watchlist using the existing Historify
scheduler and its runtime credentials. Keep the broker session active.
Each create request makes a new schedule. Manage it from Historify in the UI.
Check the UI before retrying a timed-out create or download.

## Python example

Use a version of the [Python SDK](https://github.com/marketcalls/openalgo-python-library)
that provides `client.historify`. The example creates a recurring schedule.

```python
import os
from openalgo import api

with api(api_key=os.environ["OPENALGO_API_KEY"]) as client:
    h = client.historify
    print(h.add_to_watchlist(symbol="NIFTY", exchange="NSE_INDEX"))
    print(h.bulk_to_watchlist(symbols=[
        {"symbol": "SBIN", "exchange": "NSE"},
        {"symbol": "INFY", "exchange": "NSE"},
    ]))
    print(h.list_watchlist())
    job = h.download(from_date="2026-03-22", to_date="2026-04-22",
                     data_interval="daily", incremental=False)
    if job["status"] == "success":
        print(h.job_status(job_id=job["job_id"]))
    print(h.create_schedule(schedule_type="daily", run_time="18:00",
                            data_interval="daily", lookback_days=1))
    print(h.remove_from_watchlist(symbol="INFY", exchange="NSE"))
```

Requests return `status` set to `success` or `error`. An invalid body returns
400, a rejected key returns 403, an unknown watchlist job returns 404, and
an unavailable scheduler returns 503.
