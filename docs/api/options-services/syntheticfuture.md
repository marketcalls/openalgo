# SyntheticFuture

Calculate the synthetic futures price using ATM options (Put-Call Parity).

## Endpoint URL

```http
Local Host   :  POST http://127.0.0.1:5000/api/v1/syntheticfuture
Ngrok Domain :  POST https://<your-ngrok-domain>.ngrok-free.app/api/v1/syntheticfuture
Custom Domain:  POST https://<your-custom-domain>/api/v1/syntheticfuture
```

## Sample API Request

```json
{
  "apikey": "<your_app_apikey>",
  "underlying": "NIFTY",
  "exchange": "NSE_INDEX",
  "expiry_date": "25AUG26"
}
```

## Sample cURL Request

```bash
curl -X POST http://127.0.0.1:5000/api/v1/syntheticfuture \
  -H 'Content-Type: application/json' \
  -d '{
  "apikey": "<your_app_apikey>",
  "underlying": "NIFTY",
  "exchange": "NSE_INDEX",
  "expiry_date": "25AUG26"
}'
```

## Sample API Response

```json
{
  "status": "success",
  "underlying": "NIFTY",
  "underlying_ltp": 25910.05,
  "expiry": "25AUG26",
  "atm_strike": 25900.0,
  "synthetic_future_price": 25980.05,
  "forward_source": "atm_pair"
}
```

## Request Body

| Parameter | Description | Mandatory/Optional | Default Value |
|-----------|-------------|-------------------|---------------|
| apikey | Your OpenAlgo API key | Mandatory | - |
| underlying | Underlying symbol (NIFTY, BANKNIFTY, SENSEX) | Mandatory | - |
| exchange | Exchange: NSE_INDEX, BSE_INDEX | Mandatory | - |
| expiry_date | Expiry date in DDMMMYY format | Mandatory | - |

## Response Fields

| Field | Type | Description |
|-------|------|-------------|
| status | string | "success" or "error" |
| underlying | string | Underlying symbol |
| underlying_ltp | number | Current spot price |
| expiry | string | Expiry date |
| atm_strike | number | ATM strike used for calculation |
| synthetic_future_price | number | Calculated synthetic futures price |
| forward_source | string | Where the price came from: `atm_pair` (the ATM call and put, which agree with the underlying or with most of the strikes around them), `atm_pair_unconfirmed` (the ATM call and put, away from the underlying with too few priced strikes around them to confirm or outvote them) or `strikes_around_atm` (most of the strikes around the ATM pair agree with one another and not with it, or it has no traded price, and their median is the price) |

## Formula

```
Synthetic Future Price = Strike Price + Call Premium - Put Premium
```

Where:
- Strike Price = ATM strike
- Call Premium = LTP of ATM Call
- Put Premium = LTP of ATM Put

### The ATM pair is checked before it is returned

Every Greek of the expiry is priced off this number, so one stale or wrong
price in the ATM pair moves all of them. The pair is replaced only on evidence
that it is wrong, by the same rule as the [option chain](optionchain.md):

- A price no more than 2% below the underlying LTP, or 2% plus 10% a year of
  carry for the time left to expiry above it, is returned as it is, from the
  same two quotes as before.
- One further away is a far expiry's carry, an MCX month quoted beside another
  month's future, or a bad quote, so the call and put of the two strikes either
  side are quoted as well (one more multiquote request). When most of the
  priced pairs, the ATM pair counted, agree with one another within 2% and not
  with the ATM pair, their median is returned and `forward_source` is
  `strikes_around_atm`.
- Anything short of that, a lone ATM pair, a tie or a failed quote of the
  strikes around it included, returns the ATM pair's own price: too little to
  judge it by is never a reason to replace it. `forward_source` is
  `atm_pair_unconfirmed` unless most of the priced pairs agree with it.
- An ATM call or put with no traded price (an LTP of 0) is never read as a
  price of zero. The two strikes either side are quoted, and when two or more
  of them agree with one another within 2% and are most of those priced, their
  median is returned and `forward_source` is `strikes_around_atm`, provided it
  sits no more than 2% below the underlying LTP or 2% plus carry above it: an
  untraded ATM leg marks a thin chain, where the strikes around it may all
  hold an old price. Otherwise the request is refused with a 404 whose body
  carries `underlying_ltp`, the price the ATM strike was found from (spot, or
  on MCX and CDS the future the expiry's options are written on).

## Understanding Synthetic Futures

### What is Basis?

```
Basis = Synthetic Future Price - Spot Price
```

| Basis | Interpretation |
|-------|----------------|
| Positive | Cost of carry (normal market) |
| Large positive | High demand for futures/options |
| Negative | Backwardation (rare) |

### Example Calculation

```
Spot Price (underlying_ltp): 25910.05
ATM Strike: 25900
ATM Call Premium: 500
ATM Put Premium: 420

Synthetic Future = 25900 + 500 - 420 = 25980
Basis = 25980 - 25910.05 = 69.95 points
```

## Notes

- Synthetic futures provide a **fair value reference** for actual futures
- Useful for **arbitrage detection** between futures and options
- The **basis** indicates the cost of carry
- Near expiry, synthetic future converges to spot price

## Use Cases

- **Arbitrage strategies**: Compare with actual futures price
- **Fair value calculation**: Determine if futures are overpriced/underpriced
- **Options pricing**: Use as underlying for options Greeks calculation

---

**Back to**: [API Documentation](../README.md)
