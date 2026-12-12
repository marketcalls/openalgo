# OptionGreeks

Calculate Option Greeks (Delta, Gamma, Theta, Vega, Rho) and Implied Volatility for an option.

## Endpoint URL

```http
Local Host   :  POST http://127.0.0.1:5000/api/v1/optiongreeks
Ngrok Domain :  POST https://<your-ngrok-domain>.ngrok-free.app/api/v1/optiongreeks
Custom Domain:  POST https://<your-custom-domain>/api/v1/optiongreeks
```

## Sample API Request

```json
{
  "apikey": "<your_app_apikey>",
  "symbol": "NIFTY25AUG2626000CE",
  "exchange": "NFO",
  "interest_rate": 0.00,
  "underlying_symbol": "NIFTY",
  "underlying_exchange": "NSE_INDEX"
}
```

## Sample cURL Request

```bash
curl -X POST http://127.0.0.1:5000/api/v1/optiongreeks \
  -H 'Content-Type: application/json' \
  -d '{
  "apikey": "<your_app_apikey>",
  "symbol": "NIFTY25AUG2626000CE",
  "exchange": "NFO",
  "interest_rate": 0.00,
  "underlying_symbol": "NIFTY",
  "underlying_exchange": "NSE_INDEX"
}'
```

## Sample API Response

```json
{
  "status": "success",
  "symbol": "NIFTY25AUG2626000CE",
  "exchange": "NFO",
  "underlying": "NIFTY",
  "strike": 26000.0,
  "option_type": "CE",
  "expiry_date": "25-Aug-2026",
  "days_to_expiry": 28.5071,
  "spot_price": 25966.05,
  "option_price": 435,
  "interest_rate": 0.0,
  "implied_volatility": 15.6,
  "greeks": {
    "delta": 0.4967,
    "gamma": 0.000352,
    "theta": -7.919,
    "vega": 28.9489,
    "rho": -0.339742
  }
}
```

## Request Body

| Parameter | Description | Mandatory/Optional | Default Value |
|-----------|-------------|-------------------|---------------|
| apikey | Your OpenAlgo API key | Mandatory | - |
| symbol | Option symbol | Mandatory | - |
| exchange | Exchange: NFO, BFO, CDS, MCX, CRYPTO | Mandatory | - |
| interest_rate | Risk-free interest rate (annualized %) | Optional | Exchange default |
| underlying_symbol | Underlying symbol for spot price | Optional | Derived from option |
| underlying_exchange | Underlying exchange | Optional | NSE_INDEX |
| forward_price | Custom forward/synthetic futures price | Optional | - |
| expiry_time | Custom expiry time in "HH:MM" format | Optional | - |

## Response Fields

| Field | Type | Description |
|-------|------|-------------|
| status | string | "success" or "error" |
| symbol | string | Option symbol |
| exchange | string | Exchange |
| underlying | string | Underlying symbol |
| strike | number | Strike price |
| option_type | string | CE or PE |
| expiry_date | string | Expiry date |
| days_to_expiry | number | Days left to the expiry cut-off (fractional); 0 at and after it |
| spot_price | number | Current spot/underlying price |
| option_price | number | Current option LTP |
| interest_rate | number | Risk-free rate used |
| implied_volatility | number or null | Calculated IV (%); null at and after the expiry cut-off |
| greeks | object | Greeks values; each is null at and after the expiry cut-off |
| note | string | Present when the answer is not a solved one, and says why |

### Greeks Object Fields

| Field | Type | Description |
|-------|------|-------------|
| delta | number | Price sensitivity to underlying movement |
| gamma | number | Delta sensitivity to underlying movement |
| theta | number | Time decay per day (negative) |
| vega | number | Price sensitivity to 1% IV change |
| rho | number | Price sensitivity to 1% interest rate change |

## Understanding Option Greeks

| Greek | Description | Typical Range |
|-------|-------------|---------------|
| **Delta** | How much option price moves for ₹1 underlying move | CE: 0 to 1, PE: -1 to 0 |
| **Gamma** | Rate of change of delta | Higher near ATM |
| **Theta** | Daily time decay (negative for buyers) | Increases near expiry |
| **Vega** | Price change for 1% IV move | Higher for longer expiry |
| **Rho** | Price change for 1% interest rate move | Usually small |

## Notes

- Uses the **Black-76 model**. For F&O contracts the service attempts to resolve a per-expiry synthetic future as the forward and falls back to the underlying quote when a synthetic forward cannot be computed.
- **Implied Volatility** is calculated using Newton-Raphson method
- For **deep ITM** options with no time value, returns theoretical Greeks (delta = ±1)
- **days_to_expiry** includes fractional days for accuracy, and is the real time left on expiry day too: ten minutes before the cut-off the Greeks are priced with ten minutes.
- **Expiry cut-off**: 15:30 IST for NFO and BFO, 12:30 for CDS, 23:30 for MCX, or `expiry_time`. For NFO and BFO this is when an expiring contract's settlement price is fixed (the VWAP of the last 30 minutes of continuous cash trading, SEBI circular HO/47/11/11(3)2025-MRD-POD2/I/23843/2026, para 4.9.1), for index and stock options alike. A stock option trades on to 15:45 on its expiry day with its exercise already decided.
- **At and after the cut-off** the response is still a success, with `days_to_expiry` 0, `intrinsic_value`, `time_value` (the premium over intrinsic value), `implied_volatility` null, every Greek null, and a `note`: "Settlement price fixed at 15:30 IST on 29-Dec-2026: no time value is left to price, so implied volatility and Greeks are not available". A null is not a zero: do not add it into a position total.
- `forward_price` bypasses automatic forward resolution. `underlying_symbol` and `underlying_exchange` override automatic underlying lookup.

## Use Cases

- **Position sizing**: Use delta for hedge ratios
- **Risk management**: Monitor gamma exposure
- **Time decay analysis**: Track theta decay
- **Volatility trading**: Monitor vega exposure

---

**Back to**: [API Documentation](../README.md)
