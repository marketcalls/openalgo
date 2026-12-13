# Multi Option Greeks

Calculate Black-76 Greeks and implied volatility for 1 to 50 option symbols. The service batches option quote retrieval, reuses underlying quotes, and uses a per-expiry synthetic forward when available, with spot as fallback.

## Endpoint

```http
POST /api/v1/multioptiongreeks
```

```bash
curl -X POST 'http://127.0.0.1:5000/api/v1/multioptiongreeks' \
  -H 'Content-Type: application/json' \
  -d '{
    "apikey": "<your_app_apikey>",
    "symbols": [
      {"symbol": "NIFTY25AUG2625000CE", "exchange": "NFO"},
      {"symbol": "NIFTY25AUG2625000PE", "exchange": "NFO"}
    ],
    "interest_rate": 7.0,
    "expiry_time": "15:30"
  }'
```

## Request

| Field | Required | Description |
|---|---:|---|
| `apikey` | Yes | OpenAlgo API key |
| `symbols` | Yes | Array containing 1 to 50 option requests |
| `interest_rate` | No | Common annualized rate from 0 to 100 percent |
| `expiry_time` | No | Common expiry time in `HH:MM` form |

Each `symbols` item requires `symbol` and `exchange`. Valid exchanges are `NFO`, `BFO`, `CDS`, `MCX`, and `CRYPTO`. Optional `underlying_symbol` and `underlying_exchange` override underlying resolution for that item.

## Response

```json
{
  "status": "success",
  "data": [
    {
      "status": "success",
      "symbol": "NIFTY25AUG2625000CE",
      "exchange": "NFO",
      "implied_volatility": 15.25,
      "greeks": {
        "delta": 0.52,
        "gamma": 0.0001,
        "theta": -4.97,
        "vega": 30.76,
        "rho": 0.001
      }
    }
  ],
  "summary": {"total": 2, "success": 1, "failed": 1}
}
```

Individual items can fail while the batch response remains successful; inspect every item and the summary. Three kinds of leg do not fail the request even though no volatility is solved for them. Each answers as [OptionGreeks](optiongreeks.md) does: a success with its intrinsic value, `implied_volatility` null and a `note` saying which case it is.

| Leg | `time_value` | `delta` | `gamma`, `theta`, `vega`, `rho` |
|---|---|---|---|
| Before its cut-off, with an IV that is not reported: its price needs more than 500 percent volatility with under a day to expiry (most likely a last trade from earlier), or no volatility gives it (a call at or above the forward, a put at or above the strike) | the price less its intrinsic value | 1 (call) or -1 (put) in the money, 0 out of it | 0 |
| Between its expiry cut-off and the close of that day's session | 0 | 1 or -1 only for an in-the-money leg that is settled by delivery, else 0 | 0 |
| Expired: its expiry session has closed | 0 | 0, since the option no longer exists | 0 |

So a deep in-the-money leg in the last minutes keeps its full delta in the basket, a basket's delta between 15:30 and 15:45 on a stock expiry day counts the legs that will be delivered, a settled index leg adds nothing, and an expired leg adds nothing.

**Back to**: [API documentation](../README.md)
