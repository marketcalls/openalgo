# 42 - Action Center

## Overview

The Action Center is a centralized order approval system for semi-automated trading. When enabled, orders are queued for manual approval before execution, essential for managed accounts and regulatory compliance (RA - Relationship Advisor mode).

## Architecture Diagram

```
┌──────────────────────────────────────────────────────────────────────────────┐
│                        Action Center Architecture                            │
└──────────────────────────────────────────────────────────────────────────────┘

                           External Order Request
                           (TradingView, API, etc.)
                                    │
                                    ▼
┌─────────────────────────────────────────────────────────────────────────────┐
│                          Order Router Service                                │
│                                                                              │
│  ┌─────────────────────────────────────────────────────────────────────┐   │
│  │  hold_for_approval(api_key, order_data, api_type)                    │   │
│  │                                                                      │   │
│  │  Reads the order mode once: auto, semi_auto or unknown              │   │
│  │  (unknown: the read failed, no key row, or neither mode stored)     │   │
│  └─────────────────────────────────────────────────────────────────────┘   │
│                                    │                                         │
│        ┌───────────────────────────┼───────────────────────────┐            │
│        │                           │                           │            │
│    Auto Mode                  Unknown Mode               Semi-Auto Mode     │
│        │                           │                           │            │
│        ▼                           ▼                           ▼            │
│  Execute Immediately       Refuse with a reason       Create Pending Order  │
│  with Broker               (nothing is sent)          in Action Center      │
└─────────────────────────────────────────────────────────────────────────────┘
                                                           │
                                                           ▼
┌─────────────────────────────────────────────────────────────────────────────┐
│                          Action Center UI                                    │
│                          /action-center                                      │
│                                                                              │
│  ┌─────────────────────────────────────────────────────────────────────┐   │
│  │  [Pending (3)]  [Approved]  [Rejected]  [All Orders]                │   │
│  └─────────────────────────────────────────────────────────────────────┘   │
│                                                                              │
│  ┌─────────────────────────────────────────────────────────────────────┐   │
│  │  Statistics                                                          │   │
│  │  Pending: 3  │  Buy: 2  │  Sell: 1  │  Approved: 15  │  Rejected: 2 │   │
│  └─────────────────────────────────────────────────────────────────────┘   │
│                                                                              │
│  ┌─────────────────────────────────────────────────────────────────────┐   │
│  │  Strategy │ Symbol │ Exchange │ Action │ Qty │ Price │ Actions      │   │
│  ├─────────────────────────────────────────────────────────────────────┤   │
│  │  MyStrat  │ SBIN   │ NSE      │ BUY    │ 100 │ MKT   │ Approve    │   │
│  │           │        │          │        │     │       │ Reject     │   │
│  └─────────────────────────────────────────────────────────────────────┘   │
│                                                                              │
│                         [Approve All Pending]                               │
└─────────────────────────────────────────────────────────────────────────────┘
                                    │
                          User clicks Approve
                                    │
                                    ▼
┌─────────────────────────────────────────────────────────────────────────────┐
│                    Pending Order Execution Service                           │
│                                                                              │
│  1. Mark order status = 'approved'                                          │
│  2. Execute order with broker API                                           │
│  3. Get broker order status                                                 │
│  4. Update broker_order_id and broker_status                                │
│  5. Emit SocketIO event                                                     │
└─────────────────────────────────────────────────────────────────────────────┘
```

## Order Mode Configuration

### Setting Order Mode

```python
# Via API Key settings page
order_mode = 'auto'       # Direct execution (default)
order_mode = 'semi_auto'  # Queue for approval
```

### Mode Toggle API

```
POST /apikey/mode
Content-Type: application/json

{"mode": "semi_auto"}
```

## Semi-Auto Workflow

```
┌────────────────────────────────────────────────────────────────────────────┐
│                        Semi-Auto Order Flow                                 │
│                                                                             │
│  1. Order Received ────────────────────────────────────────────────────►   │
│           │                                                                 │
│           ▼                                                                 │
│  2. Check Order Mode ──────────────────────────────────────────────────►   │
│           │                                                                 │
│           │ semi_auto = True                                               │
│           ▼                                                                 │
│  3. Create Pending Order ──────────────────────────────────────────────►   │
│           │                                                                 │
│           ├──► Store in pending_orders table                               │
│           │                                                                 │
│           ├──► Emit 'pending_order_created' SocketIO event                 │
│           │                                                                 │
│           └──► Return pending_order_id to caller                           │
│                       │                                                     │
│                       ▼                                                     │
│  4. User Reviews in Action Center ─────────────────────────────────────►   │
│           │                                                                 │
│           ├──────────────────┬──────────────────┐                          │
│           │                  │                  │                           │
│        Approve            Reject             Ignore                         │
│           │                  │                  │                           │
│           ▼                  ▼                  ▼                           │
│  5a. Execute Order    5b. Mark Rejected    5c. Stays Pending               │
│      with Broker          Store reason                                      │
│           │                  │                                              │
│           ▼                  ▼                                              │
│  6. Update Broker      Emit SocketIO                                        │
│     Status                Event                                             │
│                                                                             │
└────────────────────────────────────────────────────────────────────────────┘
```

## Database Schema

### pending_orders Table

```
┌────────────────────────────────────────────────────────────────┐
│                    pending_orders table                         │
├──────────────────┬──────────────┬──────────────────────────────┤
│ Column           │ Type         │ Description                  │
├──────────────────┼──────────────┼──────────────────────────────┤
│ id               │ INTEGER PK   │ Unique order identifier      │
│ user_id          │ VARCHAR(255) │ User who placed order        │
│ api_type         │ VARCHAR(50)  │ Order type                   │
│ order_data       │ TEXT         │ JSON order details           │
│ created_at       │ DATETIME     │ Creation time (UTC)          │
│ created_at_ist   │ VARCHAR(50)  │ Creation time (IST)          │
│ status           │ VARCHAR(20)  │ pending/approved/rejected    │
│ approved_at      │ DATETIME     │ Approval time (UTC)          │
│ approved_at_ist  │ VARCHAR(50)  │ Approval time (IST)          │
│ approved_by      │ VARCHAR(255) │ Approver username            │
│ rejected_at      │ DATETIME     │ Rejection time (UTC)         │
│ rejected_at_ist  │ VARCHAR(50)  │ Rejection time (IST)         │
│ rejected_by      │ VARCHAR(255) │ Rejector username            │
│ rejected_reason  │ TEXT         │ Reason for rejection         │
│ broker_order_id  │ VARCHAR(255) │ Broker's order ID            │
│ broker_status    │ VARCHAR(20)  │ complete/open/rejected       │
└──────────────────┴──────────────┴──────────────────────────────┘
```

### Indexes

```sql
CREATE INDEX idx_user_status ON pending_orders(user_id, status);
CREATE INDEX idx_created_at ON pending_orders(created_at);
```

## Executor-Supported Queued Types

| API Type | Description |
|----------|-------------|
| placeorder | Standard order |
| smartorder | Position-aware order |
| basketorder | Multiple orders |
| splitorder | Split large orders |
| optionsorder | Options contracts |
| optionsmultiorder | Multi-leg options orders |
| placegttorder | GTT placement for brokers with a GTT module |

Approval dispatch in `services/pending_order_execution_service.py` handles all seven queued API types. Single orders retain their broker order ID, batch and multi-leg orders retain child order IDs with `open` or `partial` execution state, and GTT placement retains the broker trigger ID. The GTT service capability gate returns HTTP 501 for unsupported brokers; Angel One, Dhan, Fyers, Rupeezy, Upstox and Zerodha currently provide GTT modules.

The committed `pending_orders` row is the authoritative queue result. Socket.IO notification is best-effort: if background notification startup fails, the error is logged and the already-created order still returns a successful queue response.

## Restricted Operations

These operations are never queued. Read-only operations execute immediately; destructive operations apply their own service policy and are blocked in semi-auto mode unless analyzer behavior explicitly permits them.

| Operation | Reason |
|-----------|--------|
| closeposition | Blocked by close-position service in semi-auto live mode |
| cancelorder | Blocked by cancel-order service in semi-auto live mode |
| cancelallorder | Blocked by cancel-all service in semi-auto live mode |
| modifyorder | Blocked by modify-order service in semi-auto live mode |
| modifygttorder / cancelgttorder | Blocked because a delayed change may target a stale trigger |
| orderstatus | Status query |
| orderbook | Data retrieval |
| tradebook | Data retrieval |
| positionbook / openposition | Data retrieval |
| holdings | Data retrieval |
| funds | Data retrieval |

## Execution Claims And Interrupted Sends

`approve_pending_order` is a compare-and-set state transition. Before contacting the broker, the executor also atomically claims the row's `broker_status` as `submitting`; concurrent approvals cannot send it twice. A row left `submitting` by a restart is never automatically resent. The UI uses server-computed `approved_age_seconds` to distinguish a recent send from an old unconfirmed one; check the broker order book before placing another order.

A failed database claim sends nothing. If it can restore the row to pending, the trader can approve again. Under gthread, a proven pre-send broker-pacer refusal for an eligible single-order type can likewise return it to pending. That rule does not authorize retrying a partially executed batch. Lost broker replies are a separate uncertainty; see [PlaceOrder Call Flow](../19-placeorder-flow/) and [known conflicts](../../prd/CONFLICTS.md).

## API Endpoints

### Get Orders

```
GET /action-center/api/data?status=pending
```

**Response:** The route returns `{"status": "success", "data": {"orders": [...], "statistics": {...}}}`. Rows include `api_type`, `product_type`, `broker_order_id`, `broker_status`, IST timestamps and `approved_age_seconds`; `raw_order_data` excludes API keys. `services/action_center_service.py:parse_pending_order` defines type-specific display fields.

### Approve Order

```
POST /action-center/approve/{order_id}
```

**Response:**
```json
{
    "status": "success",
    "message": "Order approved and executed",
    "broker_order_id": "123456789"
}
```

### Reject Order

```
POST /action-center/reject/{order_id}
Content-Type: application/json

{"reason": "Invalid price level"}
```

### Approve All

```
POST /action-center/approve-all
```

**Response:**
```json
{
    "status": "success",
    "approved_count": 5,
    "executed_count": 5,
    "failed_executions": []
}
```

### Delete Order

```
DELETE /action-center/delete/{order_id}
```

Note: Only approved or rejected orders can be deleted.

### Get Pending Count

```
GET /action-center/count
```

**Response:**
```json
{
    "count": 3
}
```

## Real-Time Updates

### SocketIO Events

| Event | Trigger | Data |
|-------|---------|------|
| pending_order_created | New order queued | order_id, user_id |
| pending_order_updated | Approve/Reject | order_id, status |

### Frontend Handling

```typescript
// Listen for new orders
socket.on('pending_order_created', () => {
    playAlertSound();
    showToast('New order pending approval');
    refreshOrders();
});

// Listen for status changes
socket.on('pending_order_updated', () => {
    refreshOrders();
});
```

## React Component Features

### Tabbed Interface

```
[Pending 3]  [Approved 15]  [Rejected]  [All Orders]
     ↓
  (a warning count pill when pending > 0; Approved and Rejected
   show a neutral count when above zero; nothing pulses)
```

### Statistics Dashboard

Every record, whatever the tab:

```
Pending Approval: 3 | Buy Orders: 2 | Sell Orders: 1 | Approved: 15 | Rejected: 0
```

Pending Approval takes the warning tone when it is above zero; the other
figures stay neutral.

### Order Table Columns

| Column | Content |
|--------|---------|
| Strategy | Strategy name, with the API call (placeorder, smartorder, etc.) under it |
| Symbol | Trading symbol |
| Exchange | NSE/NFO/MCX tag (neutral) |
| Action | BUY in the buy tone (blue) / SELL in the sell tone (orange) |
| Quantity | Order quantity |
| Price | Price or "MARKET" |
| Order Type | MARKET/LIMIT/SL/SL-M tag (neutral) |
| Product | CNC/MIS/NRML tag (neutral) |
| Created | Relative time ("5 min ago") |
| Actions | Approve/Reject/Delete buttons |

### Expandable Details

Click chevron to view raw order data:

```
┌─────────────────────────────────────────────────────────────────┐
│  ▼ Order Details                                                │
│                                                                 │
│  apikey: ****                                                   │
│  strategy: MyStrategy                                           │
│  symbol: SBIN                                                   │
│  exchange: NSE                                                  │
│  action: BUY                                                    │
│  quantity: 100                                                  │
│  pricetype: MARKET                                              │
│  product: MIS                                                   │
└─────────────────────────────────────────────────────────────────┘
```

## Service Implementation

### Order Router

```python
def hold_for_approval(api_key, order_data, api_type):
    """Queue in semi-auto mode, refuse when the mode cannot be read, None to send now."""
    mode = order_mode_for_api_key(api_key)  # None when the key belongs to no account
    if mode is OrderMode.AUTO:
        return None
    if mode is OrderMode.SEMI_AUTO:
        return queue_order(api_key, order_data, api_type)
    if mode is None:
        return False, {"status": "error", "message": "Invalid openalgo apikey"}, 403
    return False, {"status": "error", "message": ORDER_MODE_UNREADABLE_MESSAGE}, 503
```

Place, smart, basket, split, options, options multi-leg and place GTT call
`hold_for_approval`. Modify, cancel, cancel all, close, modify GTT, cancel GTT
and the analyzer toggle call `refuse_unless_auto`, which refuses in semi-auto
mode (403) and when the mode cannot be read (503). Every order path reads the
mode through these two helpers, keyed by the user the API key belongs to, and
a test fails if another module reads it (the API Key page reads it only to
show it). The mode cannot be read when the database read fails, when the
account has no API key row, or when the row holds neither `auto` nor
`semi_auto`. Such a mode is never queued (the queue needs the same database)
and never cached, so the next request reads it again. In analyzer mode the
blocked actions run in the sandbox without reading the mode; the queueable
orders still read it.

The analyzer toggle is refused in semi-auto mode because SEBI's Research
Analyst rules make switching between Live and analyzer mode the client's
decision, taken in the UI.

### Queue Order

```python
def queue_order(api_key, order_data, api_type):
    """Queue order for approval"""
    user_id = get_user_id_from_api_key(api_key)

    pending_order_id = create_pending_order(
        user_id=user_id,
        api_type=api_type,
        order_data=order_data
    )

    # Emit best-effort UI notification after persistence.
    socketio.emit('pending_order_created', {'order_id': pending_order_id, 'user_id': user_id})

    return True, {
        'status': 'success',
        'message': 'Order queued for approval',
        'mode': 'semi_auto',
        'pending_order_id': pending_order_id
    }, 200
```

### Execute Approved Order

```python
def execute_approved_order(pending_order_id):
    """Execute approved order with broker"""
    order = get_pending_order_by_id(pending_order_id)

    # Route to appropriate service
    if order.api_type == 'placeorder':
        result = place_order(order.order_data, api_key)
    elif order.api_type == 'smartorder':
        result = place_smart_order(order.order_data, api_key)
    # ... other types

    # Update broker status
    update_broker_status(
        pending_order_id,
        result['orderid'],
        result['broker_status']
    )

    return result
```

## Security & Compliance

### Audit Trail

All actions are logged with:
- Timestamp (IST)
- Username
- Action taken
- Reason (for rejections)

### API Key Security

- API keys never stored in pending_orders
- Only user_id reference maintained
- Keys retrieved at execution time

### Analyzer Mode Restriction

When in semi_auto mode, analyzer toggle is blocked to ensure RA compliance.

## Key Files Reference

| File | Purpose |
|------|---------|
| `database/action_center_db.py` | PendingOrder model |
| `services/action_center_service.py` | Order parsing, stats |
| `services/order_router_service.py` | Reads the order mode for every order path: queue, refuse or send |
| `services/pending_order_execution_service.py` | Execute approved |
| `blueprints/orders.py` | Action center routes |
| `blueprints/apikey.py` | Mode toggle |
| `frontend/src/pages/ActionCenter.tsx` | React UI |
