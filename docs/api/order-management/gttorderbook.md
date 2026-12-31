# GTTOrderBook

List the authenticated user's GTT triggers. By default only **active** triggers are returned, the ones that can still fire. Send `"status": "all"` to include the history as well (triggered, cancelled, expired, rejected), so a caller can see what fired and, in analyzer mode, the order it produced.

## Endpoint URL

```http
Local Host   :  POST http://127.0.0.1:5000/api/v1/gttorderbook
Ngrok Domain :  POST https://<your-ngrok-domain>.ngrok-free.app/api/v1/gttorderbook
Custom Domain:  POST https://<your-custom-domain>/api/v1/gttorderbook
```

## Sample API Request

```json
{
  "apikey": "<your_app_apikey>"
}
```

## Sample API Request (With History)

```json
{
  "apikey": "<your_app_apikey>",
  "status": "all"
}
```

## Sample cURL Request

```bash
curl -X POST http://127.0.0.1:5000/api/v1/gttorderbook \
  -H 'Content-Type: application/json' \
  -d '{
  "apikey": "<your_app_apikey>"
}'
```

## Sample API Response

```json
{
  "status": "success",
  "data": [
    {
      "trigger_id": "23132604291205",
      "trigger_type": "single",
      "status": "active",
      "symbol": "IDEA",
      "exchange": "NSE",
      "trigger_prices": [9.55],
      "last_price": 9.50,
      "legs": [
        {
          "action": "BUY",
          "quantity": 1,
          "price": 9.50,
          "pricetype": "LIMIT",
          "product": "CNC"
        }
      ],
      "created_at": "2026-04-29 12:18:42",
      "updated_at": "",
      "expires_at": ""
    },
    {
      "trigger_id": "23132604291213",
      "trigger_type": "two-leg",
      "status": "active",
      "symbol": "INFY",
      "exchange": "NSE",
      "trigger_prices": [1480, 1620],
      "last_price": 1550,
      "legs": [
        {
          "action": "SELL",
          "quantity": 5,
          "price": 1478,
          "pricetype": "LIMIT",
          "product": "CNC"
        },
        {
          "action": "SELL",
          "quantity": 5,
          "price": 1622,
          "pricetype": "LIMIT",
          "product": "CNC"
        }
      ],
      "created_at": "2026-04-29 12:25:11",
      "updated_at": "",
      "expires_at": ""
    }
  ]
}
```

## Request Body

| Parameter | Description | Mandatory/Optional | Default Value |
|-----------|-------------|--------------------|---------------|
| apikey | Your OpenAlgo API key | Mandatory | - |
| status | `active` returns triggers that can still fire. `all` adds the history: triggered, cancelled, expired and rejected. Anything else is a 400. | Optional | `active` |

## Response Fields

| Field | Type | Description |
|-------|------|-------------|
| status | string | `"success"` or `"error"` |
| data | array | List of active GTT entries (see below) |
| message | string | Error message (on failure) |

### GTT Entry

| Field | Type | Description |
|-------|------|-------------|
| trigger_id | string | Unique trigger ID assigned by the broker |
| trigger_type | string | `"single"` (one trigger) or `"two-leg"` (OCO) |
| status | string | `"active"` by default. With `"status": "all"` also `"triggered"`, `"cancelled"`, `"expired"`, `"rejected"`, plus broker-specific values such as `"disabled"` or `"deleted"` passed through as-is |
| symbol | string | Symbol in OpenAlgo format |
| exchange | string | Exchange code |
| trigger_prices | array of numbers | Trigger prices, sorted ascending. Single → `[trigger]`. OCO → `[stoploss_trigger, target_trigger]`. |
| last_price | number | LTP captured at place/last-modify time. `0` for brokers that don't expose it. |
| legs | array | Per-leg child order details (see below) |
| created_at | string | ISO/locale timestamp from broker |
| updated_at | string | Last-update timestamp (empty if never modified) |
| expires_at | string | Expiry timestamp (empty for brokers that don't expose an explicit expiry) |

### Leg Object

| Field | Type | Description |
|-------|------|-------------|
| action | string | `"BUY"` or `"SELL"` |
| quantity | integer | Order quantity |
| price | number | Child order limit price (`0` for MARKET-style legs) |
| pricetype | string | `"LIMIT"` or `"MARKET"` |
| product | string | `"CNC"` or `"NRML"` |
| triggered_order_id | string or null | The order this leg placed when it fired; `null` until then. Analyzer mode (the sandbox order) and Zerodha (from Kite's `result.order_result.order_id`). Other live brokers do not expose the link, so the field is absent there |
| rejection_reason | string | **Zerodha only**, and only on a leg that fired but whose order the broker could not place: the broker's reason. The GTT itself still shows `"triggered"`, and the position it protected is no longer protected |

## Notes

- **Active-only by default.** Without `status`, or with `"status": "active"`, triggered, cancelled, expired, rejected, disabled and deleted GTTs never appear in `data`, the shape every existing consumer relies on.
- **`"status": "all"` returns the history too.** Rows are ordered active first, then the rest, each group newest first. The sandbox, Zerodha and Rupeezy mappers support history; the other current broker mappers still return active triggers only. Broker-retained history can be shorter than the full lifetime of a trigger.
- **Zerodha cancels.** Kite keeps a cancelled GTT (status `"deleted"`) but leaves it out of its GTT list. The history adds the GTTs cancelled through this OpenAlgo instance in the last 18 hours, read back from Kite once, with Kite's status `"deleted"`. A GTT cancelled in Kite itself does not appear; one cancelled before an OpenAlgo restart appears again when its cancel is repeated (Kite refuses the repeat, and the refusal is returned unchanged).
- **Analyzer (sandbox) mode** reads the sandbox book and answers with `"mode": "analyze"`. Sandbox entries also carry `strategy` (the identifier sent at placement) and `margin_blocked` (the reservation held while the trigger is active, `0` once it fires or is cancelled).
- A fired GTT's child order is an ordinary order: it appears in the regular [OrderBook](../account-services/orderbook.md) in both modes, as it does at the broker. The GTT row with `"status": "triggered"` (and `triggered_order_id` in analyzer mode and on Zerodha) is how the two are tied together.
- **Field semantics by trigger type**:
  - SINGLE → `trigger_prices` has one element; `legs` has one entry.
  - OCO → `trigger_prices` has two elements (sl first, tg second); `legs` has two entries in matching order.
- Firstock has no endpoint that lists OCO orders, so its book returns `501` with a message in live mode. See [broker-specific behaviour](./placegttorder.md#broker-specific-behaviour)
- Angel OCO placement returns a composite ID, but its book shows two independent SINGLE rules. The book does not reconstruct a native OCO pair or establish mutual cancellation
- Some fields (`last_price`, `created_at`, `updated_at`, `expires_at`) depend on what the broker exposes — they may be `0` or empty for brokers that don't return them.

## Error Scenarios

| Error | Cause |
|-------|-------|
| `Invalid openalgo apikey` (403) | Bad / unrecognised API key |
| `GTT orders are not supported for broker 'X' yet` (501) | Broker doesn't ship a `gtt_api` module |
| `{"status": ["Must be one of: active, all."]}` (400) | `status` is not `active` or `all` |

## Related Endpoints

- [PlaceGTTOrder](./placegttorder.md) — Place a new GTT trigger
- [ModifyGTTOrder](./modifygttorder.md) — Modify an active GTT
- [CancelGTTOrder](./cancelgttorder.md) — Cancel an active GTT

---

**Back to**: [API Documentation](../README.md)
