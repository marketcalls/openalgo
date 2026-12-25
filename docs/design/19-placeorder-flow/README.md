# 19 - PlaceOrder Call Flow

## Overview

The PlaceOrder API is the core order execution endpoint in OpenAlgo. It handles order validation, authentication, broker routing, and response processing through multiple layers.

## Broker Transport Outcomes

The shared HTTP transport retries a broken read once for eligible network/protocol failures. It does not retry writes. A connect/pool refusal means the write did not leave OpenAlgo; a lost reply after a potentially sent write means the order may exist at the broker. `watch_for_unanswered_writes()` preserves that distinction even when a plugin catches the transport exception. PlaceOrder returns the check-the-order-book message with HTTP 502 for an unanswered write; clients must reconcile broker state before placing it again. A gthread-only broker-pacer refusal is returned before send with HTTP 429. Sources: `utils/httpx_client.py`, `utils/broker_backpressure.py`, `services/place_order_service.py`.

## Complete Flow Diagram

```
┌──────────────────────────────────────────────────────────────────────────────┐
│                        PlaceOrder Complete Flow                               │
└──────────────────────────────────────────────────────────────────────────────┘

  Client Request (JSON)
         │
         ▼
┌─────────────────────────────────────────────────────────────────────────────┐
│  Layer 1: REST API Endpoint                                                  │
│  POST /api/v1/placeorder                                                     │
│                                                                              │
│  ┌─────────────────┐                                                         │
│  │ Rate Limiting   │──> 10 per second (default)                             │
│  └────────┬────────┘                                                         │
│           │                                                                  │
│           ▼                                                                  │
│  ┌─────────────────┐                                                         │
│  │ Extract apikey  │                                                         │
│  │ from request    │                                                         │
│  └────────┬────────┘                                                         │
└───────────┼──────────────────────────────────────────────────────────────────┘
            │
            ▼
┌─────────────────────────────────────────────────────────────────────────────┐
│  Layer 2: Service Layer (place_order_service.py)                             │
│                                                                              │
│  ┌─────────────────────────────────────────────────────────────────────┐    │
│  │  Step 1: Order Routing Check                                         │    │
│  │                                                                      │    │
│  │  hold_for_approval(api_key, order_data, 'placeorder')                │    │
│  │         │                                                            │    │
│  │    ┌────┴─────────────┬──────────────┐                               │    │
│  │    │                  │              │                               │    │
│  │  semi_auto          auto          unknown                            │    │
│  │    │                  │              │                               │    │
│  │    ▼                  ▼              ▼                               │    │
│  │  Queue to           Continue      Refuse (503),                      │    │
│  │  Action             with flow     nothing sent                       │    │
│  │  Center                           or queued                          │    │
│  └─────────────────────────────────────────────────────────────────────┘    │
│                                                                              │
│  ┌─────────────────────────────────────────────────────────────────────┐    │
│  │  Step 2: Order Validation                                            │    │
│  │                                                                      │    │
│  │  validate_order_data(data)                                          │    │
│  │  - Check mandatory fields                                            │    │
│  │  - Validate exchange (NSE, NFO, MCX, etc.)                          │    │
│  │  - Validate action (BUY, SELL)                                      │    │
│  │  - Validate pricetype (MARKET, LIMIT, SL, SL-M)                     │    │
│  │  - Validate product (CNC, MIS, NRML)                                │    │
│  │  - Schema validation (quantity > 0, price >= 0)                     │    │
│  └─────────────────────────────────────────────────────────────────────┘    │
│                                                                              │
│  ┌─────────────────────────────────────────────────────────────────────┐    │
│  │  Step 3: Analyzer Mode Check                                         │    │
│  │                                                                      │    │
│  │  if get_analyze_mode() == True:                                     │    │
│  │      → Route to sandbox_place_order()                               │    │
│  │      → Sandbox trading with ₹1 Crore capital                        │    │
│  │  else:                                                              │    │
│  │      → Continue to live broker                                      │    │
│  └─────────────────────────────────────────────────────────────────────┘    │
└──────────────────────────────────────────────────────────────────────────────┘
            │
            ▼
┌──────────────────────────────────────────────────────────────────────────────┐
│  Layer 3: Authentication (auth_db.py)                                        │
│                                                                              │
│  get_auth_token_broker(api_key)                                              │
│                                                                              │
│  ┌─────────────────────────────────────────────────────────────────────┐    │
│  │  1. Check invalid key cache (5-min TTL)                              │    │
│  │     └─ Fast rejection of known bad keys                             │    │
│  │                                                                      │    │
│  │  2. Check verified key cache (10-hour TTL)                           │    │
│  │     └─ Fast path for legitimate requests                            │    │
│  │                                                                      │    │
│  │  3. Database lookup with Argon2 verification                         │    │
│  │     └─ api_key + API_KEY_PEPPER → hash compare                      │    │
│  │                                                                      │    │
│  │  4. Decrypt auth token (Fernet)                                      │    │
│  │     └─ Get broker name, verify not revoked                          │    │
│  │                                                                      │    │
│  │  Returns: (auth_token, broker_name) or (None, None)                  │    │
│  └─────────────────────────────────────────────────────────────────────┘    │
└──────────────────────────────────────────────────────────────────────────────┘
            │
            ▼
┌──────────────────────────────────────────────────────────────────────────────┐
│  Layer 4: Broker Module (Dynamic Import)                                     │
│                                                                              │
│  import_broker_module(broker_name)                                           │
│  → broker.{name}.api.order_api                                               │
│                                                                              │
│  ┌─────────────────────────────────────────────────────────────────────┐    │
│  │  broker_module.place_order_api(order_data, auth_token)               │    │
│  │                                                                      │    │
│  │  A. Transform Data                                                   │    │
│  │     OpenAlgo Format → Broker Format                                  │    │
│  │                                                                      │    │
│  │     Input:                          Output:                          │    │
│  │     {"symbol": "SBIN",              {"tradingsymbol": "SBIN-EQ",    │    │
│  │      "exchange": "NSE",              "exchange": "NSE",              │    │
│  │      "action": "BUY",                "transaction_type": "BUY",      │    │
│  │      "quantity": 100,                "quantity": 100,                │    │
│  │      "pricetype": "MARKET",          "order_type": "MARKET",         │    │
│  │      "product": "MIS"}               "product": "MIS"}               │    │
│  │                                                                      │    │
│  │  B. Symbol Mapping                                                   │    │
│  │     get_br_symbol(symbol, exchange)                                  │    │
│  │     "SBIN" → "SBIN-EQ" (Zerodha)                                    │    │
│  │     "NIFTY21JAN2521500CE" → broker-specific format                  │    │
│  │                                                                      │    │
│  │  C. HTTP Request to Broker API                                       │    │
│  │     POST https://api.broker.com/orders                              │    │
│  │     Headers: Authorization, API keys                                 │    │
│  │                                                                      │    │
│  │  D. Response Processing                                              │    │
│  │     Parse response, extract order_id                                 │    │
│  └─────────────────────────────────────────────────────────────────────┘    │
└──────────────────────────────────────────────────────────────────────────────┘
            │
            ▼
┌──────────────────────────────────────────────────────────────────────────────┐
│  Layer 5: Response Handling                                                  │
│                                                                              │
│  ┌────────────────────┐         ┌────────────────────┐                      │
│  │   Status 200       │         │   Status != 200    │                      │
│  │   (Success)        │         │   (Error)          │                      │
│  └─────────┬──────────┘         └─────────┬──────────┘                      │
│            │                              │                                  │
│            ▼                              ▼                                  │
│  ┌──────────────────┐          ┌──────────────────┐                         │
│  │ Extract order_id │          │ Extract error    │                         │
│  │ bus.publish(     │          │ message          │                         │
│  │  OrderPlacedEvent│          │ bus.publish(     │                         │
│  │ )                │          │  OrderFailedEvent│                         │
│  │ → log+socketio+  │          │ )                │                         │
│  │   alerts via     │          │ Return error     │                         │
│  │   subscribers    │          │                  │                         │
│  └──────────────────┘          └──────────────────┘                         │
│                                                                              │
│  Success Response:              Error Response:                              │
│  {                              {                                            │
│    "status": "success",           "status": "error",                         │
│    "orderid": "123456789"         "message": "Insufficient margin"           │
│  }                              }                                            │
└──────────────────────────────────────────────────────────────────────────────┘
```

## Request Format

### Basic Order Request

```json
{
    "apikey": "your_api_key",
    "strategy": "MyStrategy",
    "symbol": "SBIN",
    "exchange": "NSE",
    "action": "BUY",
    "quantity": 100,
    "product": "MIS",
    "pricetype": "MARKET"
}
```

### Limit Order

```json
{
    "apikey": "your_api_key",
    "strategy": "MyStrategy",
    "symbol": "INFY",
    "exchange": "NSE",
    "action": "BUY",
    "quantity": 50,
    "product": "CNC",
    "pricetype": "LIMIT",
    "price": 1650.00
}
```

### Stop-Loss Order

```json
{
    "apikey": "your_api_key",
    "strategy": "MyStrategy",
    "symbol": "NIFTY21JAN2521500CE",
    "exchange": "NFO",
    "action": "BUY",
    "quantity": 65,
    "product": "MIS",
    "pricetype": "SL",
    "price": 250.00,
    "trigger_price": 245.00
}
```

## Validation Rules

### Mandatory Fields

| Field | Type | Description |
|-------|------|-------------|
| apikey | string | OpenAlgo API key (a signed-in device sends `Authorization: Bearer` instead, and the device gate puts the account's key here before the schema runs) |
| strategy | string | Strategy identifier |
| symbol | string | Trading symbol |
| exchange | string | Exchange code |
| action | string | BUY or SELL |
| quantity | integer | Order quantity (≥1) |

### Valid Values

```
Exchanges: NSE, BSE, NFO, BFO, CDS, BCD, MCX, NCDEX, NSE_INDEX, BSE_INDEX

Actions: BUY, SELL (case-insensitive)

Price Types: MARKET, LIMIT, SL, SL-M

Products: CNC (delivery), MIS (intraday), NRML (F&O carryforward)
```

## Order Routing Modes

### Auto Mode (Default)

```
Request → Validate → Authenticate → Execute → Response
```

Orders are executed immediately without manual intervention.

### Semi-Auto Mode

```
Request → Validate → Queue to Action Center → Await Approval
                                                    │
                                              ┌─────┴─────┐
                                              │           │
                                          Approved    Rejected
                                              │           │
                                              ▼           ▼
                                          Execute     Discard
```

Orders require manual approval before execution.

### Order Mode Unknown

```
Request → Read order mode fails → Refuse (503) → nothing sent, nothing queued
```

The mode is unknown when the database read fails, when the account has no API
key row, or when the row holds neither `auto` nor `semi_auto`. The trader may
have asked to approve every order, so the request is refused with "OpenAlgo
could not read whether this account needs your approval for orders, so nothing
was sent. Try again in a moment." An unknown mode is never cached: the next
request reads it again. `hold_for_approval` also serves smart, basket, split,
options, multi-leg options and GTT placement; modify, cancel, cancel all, close
position, modify GTT, cancel GTT and the analyzer toggle use
`refuse_unless_auto`, which refuses them in Semi-Auto mode (403) and when the
mode is unknown (503). See the [Action Center design](../42-action-center/README.md).

## Analyzer Mode (Sandbox)

When `analyze_mode = True`:

```
┌─────────────────────────────────────────────────────────────────┐
│                    Sandbox Execution                             │
│                                                                  │
│  1. Initialize OrderManager(user_id)                            │
│  2. Check sandbox funds (₹1 Crore default)                      │
│  3. Calculate margin requirements                                │
│  4. Simulate order execution                                     │
│  5. Update sandbox positions                                     │
│  6. Log to analyzer_db                                          │
│  7. Return same response format as live                          │
└─────────────────────────────────────────────────────────────────┘
```

## Broker Integration

### Dynamic Module Loading

```python
def import_broker_module(broker_name):
    module_path = f'broker.{broker_name}.api.order_api'
    return importlib.import_module(module_path)
```

### Broker-Specific Implementation

Each broker implements:

```python
def place_order_api(data, auth):
    # 1. Transform data to broker format
    transformed = transform_data(data)

    # 2. Map symbol to broker format
    symbol = get_br_symbol(data['symbol'], data['exchange'])

    # 3. Make HTTP request to broker API
    response = client.post(BROKER_ORDER_URL, data=transformed)

    # 4. Parse response
    order_id = response.json()['data']['order_id']

    return (response, response_data, order_id)
```

## Error Handling

| Error | HTTP Code | Response |
|-------|-----------|----------|
| Missing field | 400 | `{"status": "error", "message": "Missing mandatory field(s): symbol"}` |
| Invalid exchange | 400 | `{"status": "error", "message": "Invalid exchange"}` |
| Invalid API key | 403 | `{"status": "error", "message": "Invalid openalgo apikey"}` |
| Signed-in device without Trading, or Allow devices to trade off | 403 `insufficient_scope` | The device gate, before the resource runs |
| Device token missing, invalid, expired or signed out | 401 | The device gate, before the resource runs |
| Order mode unknown | 503 | `{"status": "error", "message": "OpenAlgo could not read whether this account needs your approval for orders, so nothing was sent. Try again in a moment."}` |
| Broker not found | 404 | `{"status": "error", "message": "Broker module not found"}` |
| Broker API error | 500 | `{"status": "error", "message": "Failed to place order"}` |
| Rate limit | 429 | Rate limiter response |

## Event Bus Side-Effects

All post-order side-effects (logging, SocketIO, alerts) are dispatched through the Event Bus. The service publishes a single typed event; subscribers handle each concern independently.

### Publishing

```python
from events import OrderPlacedEvent
from utils.event_bus import bus

# After successful broker call — one line replaces three
bus.publish(OrderPlacedEvent(
    mode="live",
    api_type="placeorder",
    symbol=order_data["symbol"],
    action=order_data["action"],
    orderid=str(order_id),
    request_data=cleaned_request,
    response_data={"status": "success", "orderid": order_id},
    api_key=api_key,
))
```

### What Subscribers Do

| Subscriber | Action |
|------------|--------|
| `log_subscriber` | Writes to `order_logs` (live) or `analyzer_logs` (analyze) |
| `socketio_subscriber` | Emits `order_event` (live) or `analyzer_update` (analyze) |
| `alert_subscriber` | Raises an `alert.raised` event when a channel wants it, then hands it to each channel (Telegram, WhatsApp, Slack, Discord) the event group is routed to on `/alerts` |

See [53-event-bus](../53-event-bus/README.md) for full architecture details.

## Security Layers

### API Key Verification

```
┌─────────────────────────────────────────┐
│ 1. Add pepper to provided API key       │
│    peppered = api_key + API_KEY_PEPPER  │
├─────────────────────────────────────────┤
│ 2. Check invalid cache (5-min TTL)      │
│    Fast rejection of bad keys           │
├─────────────────────────────────────────┤
│ 3. Check verified cache (10-hour TTL)   │
│    Fast path for good keys              │
├─────────────────────────────────────────┤
│ 4. Argon2 hash comparison               │
│    Full verification if cache miss      │
├─────────────────────────────────────────┤
│ 5. Decrypt auth token with Fernet       │
│    AES-128 CBC encryption               │
└─────────────────────────────────────────┘
```

### Request Sanitization

- API keys removed from logs
- Sensitive data encrypted at rest
- Rate limiting per endpoint

## Performance Optimizations

| Optimization | Description |
|--------------|-------------|
| Connection pooling | HTTP clients reuse connections |
| API key caching | Reduce Argon2 hashing overhead |
| Async logging | Non-blocking order logs |
| Thread pool | 10 worker threads for async ops |

## Key Files Reference

| File | Purpose |
|------|---------|
| `restx_api/place_order.py` | REST endpoint |
| `services/place_order_service.py` | Core logic |
| `services/order_router_service.py` | Order mode: queue in Semi-Auto, refuse when unknown, send in Auto |
| `services/sandbox_service.py` | Analyzer mode |
| `database/auth_db.py` | Authentication |
| `broker/{name}/api/order_api.py` | Broker implementation |
| `broker/{name}/mapping/transform_data.py` | Data transformation |
| `utils/event_bus.py` | Event bus (side-effect dispatch) |
| `events/order_events.py` | Order event types |
| `subscribers/` | Log, SocketIO and alert subscribers |
