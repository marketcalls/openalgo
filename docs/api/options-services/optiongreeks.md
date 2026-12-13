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
| days_to_expiry | number | Days left to the expiry cut-off (fractional); 0 once it has passed |
| spot_price | number | Current spot/underlying price |
| option_price | number | Current option LTP |
| interest_rate | number | Risk-free rate used |
| implied_volatility | number or null | Calculated IV (%); null once the expiry cut-off has passed, and null when it is not reported (see the notes) |
| greeks | object | Greeks values; once the expiry cut-off has passed, the settled values described in the notes; when the IV is not reported, those of a leg worth its intrinsic value |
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
- **An IV above 500 percent with under a day to expiry is not reported.** It prices a move inside hours or seconds that no listed underlying is priced for, so the price behind it is a last trade from earlier: one second before the cut-off, a 24000 call at 140 with the forward at 24100 would read 4,699 percent and a theta of -3.07 million a day. The response is a success with `implied_volatility` null, `intrinsic_value`, `time_value`, a `note`, and the Greeks of a leg worth its intrinsic value: `delta` 1 (call) or -1 (put) in the money and 0 out of it, `gamma`, `theta`, `vega` and `rho` 0. A deep in-the-money leg therefore keeps its full delta: a 23000 call at 1002 with the forward at 24000, five minutes out, needs 618 percent and answers `delta` 1. With a day or more left the IV is reported however high it is. A stale price that needs a little under 500 percent is still reported; no IV line can tell it from a real one.
- **A price no volatility can give**, a call at or above the forward or a put at or above the strike, is answered the same way, with a `note` that says so.
- **days_to_expiry** includes fractional days for accuracy, and is the real time left on expiry day too: ten minutes before the cut-off the Greeks are priced with ten minutes.
- **Expiry cut-off**: 15:30 IST for NFO and BFO, 12:30 for CDS, the close of that day's session for MCX, 17:30 for CRYPTO (21:30 for XAUT), or `expiry_time`. For NFO and BFO this is when an expiring contract's settlement price is fixed (the VWAP of the last 30 minutes of continuous cash trading, SEBI circular HO/47/11/11(3)2025-MRD-POD2/I/23843/2026, para 4.9.1), for index and stock options alike. A stock option trades on to 15:45 on its expiry day with its exercise already decided. A currency contract stops at 12:30 on its expiry day and is settled on the RBI reference rate of that day. The CRYPTO times are the settlement times of Delta Exchange India.
- **MCX** (and NCO) options are settled on the daily settlement price of their underlying future on the option's expiry day, so they keep time value to the close of that day's session. The close is read from the market calendar for the expiry date, which holds 23:55 as shipped. MCX closes at 23:30 while the US is on daylight saving time (mid March to early November) and the calendar does not change with it yet: in those months set the MCX close to 23:30 under Admin, Market Timings. Left at 23:55, the Greeks count 25 minutes that are not there and implied volatility reads low, by 1.4 percent at 09:00 on expiry day, 11.5 at 22:00 and 47 at 23:20.
- **From the cut-off to the close of that day's session** the response is still a success, with `days_to_expiry` 0, `intrinsic_value`, `time_value` 0 and `implied_volatility` null, because the settlement price is fixed: the leg is worth its intrinsic value and no time value is left to solve a volatility from. `gamma`, `theta`, `vega` and `rho` are 0. `delta` is what the leg has become: 1 (call) or -1 (put) for an in-the-money leg that is settled by delivery, and 0 for an out-of-the-money leg and for every cash-settled contract. A stock option on NFO or BFO is settled by delivery of the shares, so between 15:30 and 15:45 on a stock expiry day the delta of an in-the-money leg is the position a trader will take delivery of. An index, currency or crypto option is a fixed amount of cash by then and no longer moves with its underlying. An MCX option has no such stretch unless `expiry_time` puts its cut-off before the close; then an option on a future is the future it becomes, and an option on a commodity index is cash.
- **After that session has closed** the contract has expired: the response is an error, HTTP 400, `Option has expired on DD-Mon-YYYY`.
- **Which price decides in or out of the money.** The exchange's settlement price is not available to the server, so the leg is judged against `spot_price`, the underlying price the answer used. A strike that lies between the two can land on the wrong side: for a strike close to `spot_price`, check the exchange's settlement price. The `note` in the response says this for the leg at hand.
- `forward_price` bypasses automatic forward resolution. `underlying_symbol` and `underlying_exchange` override automatic underlying lookup.

## Use Cases

- **Position sizing**: Use delta for hedge ratios
- **Risk management**: Monitor gamma exposure
- **Time decay analysis**: Track theta decay
- **Volatility trading**: Monitor vega exposure

---

**Back to**: [API Documentation](../README.md)
