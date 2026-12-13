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

Individual items can fail while the batch response remains successful; inspect every item and the summary. A leg between its expiry cut-off and the close of that day's session does not fail the request: it answers as [OptionGreeks](optiongreeks.md) does, with its intrinsic value, `time_value` 0, `implied_volatility` null, a `delta` of 1 or -1 only for an in-the-money leg that is settled by delivery, the other Greeks 0 and a `note`. A basket's delta between 15:30 and 15:45 on a stock expiry day therefore counts the legs that will be delivered, and a settled index leg adds nothing. Expired options, whose expiry session has closed, are normalized to an expired-option Greeks response instead of failing the entire request. A leg whose IV is not reported (above 500 percent with under a day to expiry, or a price no volatility gives) answers as [OptionGreeks](optiongreeks.md) does: a success with `implied_volatility` null, the Greeks of a leg worth its intrinsic value (delta 1 or -1 in the money, 0 out of it, the rest 0) and a `note`, so a deep in-the-money leg keeps its full delta in the basket.

**Back to**: [API documentation](../README.md)
