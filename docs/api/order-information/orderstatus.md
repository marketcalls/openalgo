# OrderStatus

Get the current status of a specific order by its order ID.

## Endpoint URL

```http
Local Host   :  POST http://127.0.0.1:5000/api/v1/orderstatus
Ngrok Domain :  POST https://<your-ngrok-domain>.ngrok-free.app/api/v1/orderstatus
Custom Domain:  POST https://<your-custom-domain>/api/v1/orderstatus
```

## Sample API Request

```json
{
  "apikey": "<your_app_apikey>",
  "orderid": "250828000185002",
  "strategy": "Test Strategy"
}
```

## Sample cURL Request

```bash
curl -X POST http://127.0.0.1:5000/api/v1/orderstatus \
  -H 'Content-Type: application/json' \
  -d '{
  "apikey": "<your_app_apikey>",
  "orderid": "250828000185002",
  "strategy": "Test Strategy"
}'
```

## Sample API Response

```json
{
  "status": "success",
  "data": {
    "action": "BUY",
    "average_price": 18.95,
    "exchange": "NSE",
    "order_status": "complete",
    "orderid": "250828000185002",
    "price": 0,
    "pricetype": "MARKET",
    "product": "MIS",
    "quantity": "1",
    "symbol": "YESBANK",
    "timestamp": "28-Aug-2025 09:59:10",
    "trigger_price": 0
  }
}
```

## Request Body

| Parameter | Description | Mandatory/Optional | Default Value |
|-----------|-------------|-------------------|---------------|
| apikey | Your OpenAlgo API key | Mandatory | - |
| orderid | Order ID to query | Mandatory | - |
| strategy | Strategy identifier | Optional | - |

## Response Fields

| Field | Type | Description |
|-------|------|-------------|
| status | string | "success" or "error" |
| data | object | Order details object |

### Data Object Fields

| Field | Type | Description |
|-------|------|-------------|
| orderid | string | Order ID |
| symbol | string | Trading symbol |
| exchange | string | Exchange code |
| action | string | BUY or SELL |
| quantity | string or number | Original order quantity |
| filled_quantity | number | Executed quantity, when confirmed by the broker |
| cancelled_quantity | number | Cancelled quantity, when confirmed by the broker |
| price | number | Order price (0 for MARKET orders) |
| trigger_price | number | Trigger price for SL orders |
| pricetype | string | MARKET, LIMIT, SL, SL-M |
| product | string | MIS, CNC, NRML |
| order_status | string | Current order status |
| average_price | number or null | On Kite and Groww, the cumulative execution average, zero for a confirmed zero fill, or null when the price cannot be verified |
| timestamp | string | Order timestamp |

## Order Status Values

| Status | Description |
|--------|-------------|
| complete | Order fully executed |
| open | Order working at the exchange, not yet filled. An SL or SL-M order waiting for its trigger price is reported as `open` in analyzer mode and by brokers such as Zerodha, Upstox and Kotak |
| trigger pending | An SL or SL-M order waiting for its trigger price, as some brokers report it. Treat it as working, the same as `open`: it can be modified or cancelled |
| rejected | Order rejected by exchange |
| cancelled | Order cancelled by user |

A strategy that waits for an order to finish should treat both `open` and
`trigger pending` as still working. The order-update stream over WebSocket
reports an untriggered SL or SL-M order as `trigger pending`, in analyzer mode
as well.

## Notes

- Use this endpoint to track order execution status
- For Kite and Groww, **average_price** uses the broker’s cumulative execution average when available. Otherwise OpenAlgo weights distinct fills for the same order by quantity. Each fill needs a broker trade ID, and the quantities must add up to the confirmed filled quantity. Incomplete or ambiguous execution data yields `null`. A broker-confirmed zero fill yields `0`.
- Read **filled_quantity** alongside the requested **quantity**. A cancelled order can have fills. A broker’s remaining quantity alone does not establish a cancellation.
- Timestamps are in IST (Indian Standard Time)

---

**Back to**: [API Documentation](../README.md)
