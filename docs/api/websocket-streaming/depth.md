# Depth (WebSocket)

Subscribe to real-time market depth (Level 2) updates via WebSocket.

## WebSocket URL

```
Local Host   :  ws://127.0.0.1:8765
Custom Host  :  ws://<your-host>:8765
```

## WebSocket Request

```json
{
  "action": "subscribe",
  "mode": "Depth",
  "depth": 5,
  "symbols": [
    {"exchange": "NSE", "symbol": "RELIANCE"},
    {"exchange": "NSE", "symbol": "INFY"}
  ]
}
```

## Sample Response

```json
{
  "type": "market_data",
  "symbol": "RELIANCE",
  "exchange": "NSE",
  "mode": 3,
  "broker": "zerodha",
  "data": {
    "ltp": 1187.75,
    "ltq": 100,
    "open": 1172.0,
    "high": 1196.6,
    "low": 1163.3,
    "close": 1165.7,
    "volume": 14414545,
    "totalbuyqty": 591351,
    "totalsellqty": 835701,
    "depth": {
      "buy": [
        {"price": 1187.70, "quantity": 886, "orders": 4},
        {"price": 1187.65, "quantity": 212, "orders": 2},
        {"price": 1187.60, "quantity": 351, "orders": 3},
        {"price": 1187.55, "quantity": 343, "orders": 5},
        {"price": 1187.50, "quantity": 399, "orders": 2}
      ],
      "sell": [
        {"price": 1187.80, "quantity": 767, "orders": 3},
        {"price": 1187.85, "quantity": 115, "orders": 1},
        {"price": 1187.90, "quantity": 162, "orders": 2},
        {"price": 1187.95, "quantity": 1121, "orders": 6},
        {"price": 1188.00, "quantity": 430, "orders": 2}
      ]
    },
    "timestamp": 1712572800000
  }
}
```

## Unsubscribe from Depth

```json
{
  "action": "unsubscribe",
  "mode": "Depth",
  "symbols": [
    {"exchange": "NSE", "symbol": "RELIANCE"}
  ]
}
```

The unsubscribe acknowledgement lists exact outcomes in `successful` and
`failed`. Mode-valid acknowledgement items carry the canonical `mode` value
`"Depth"`; when mode validation itself fails, `mode` is `null`. A broker
refusal leaves the final local owner registered so the request can be retried.
Disconnect cleanup does not retain a dead client owner; any unresolved feed is
reclaimed by the user's last-client adapter teardown.

## Depth levels: 5, 20, 30, 50 and 200

Five levels are the default. More levels need a broker, and often a plan, that
streams them. The 30 and 200-level feeds came after 2.0.4.4.

| Levels | Broker and plan | Exchanges | Symbols at once | How to ask |
|---|---|---|---|---|
| 5 | Every broker that streams depth | As the broker allows | The broker's streaming limit | The default |
| 20 | Dhan, Data APIs plan | NSE, NFO | 50 | `"depth": 20`, or `TCS:20` |
| 30 | Upstox, Upstox Plus account | NSE, NFO | 50 per connection | `"depth": 30` |
| 50 | Fyers | NSE, NFO | Standard: 1. Prime: 5 per connection, 15 in all | `TCS:50` |
| 200 | Dhan, Data APIs Pro plan | NSE, NFO | 3 | `"depth": 200`, or `TCS:200` |

A 200-level request on Dhan:

```json
{
  "action": "subscribe",
  "mode": "Depth",
  "depth": 200,
  "symbols": [
    {"exchange": "NSE", "symbol": "TCS:200"}
  ]
}
```

- **When the level is not available**, these three brokers usually send fewer
  levels, not an error. Dhan sends 20 in place of 200 when three symbols
  already have it, the plan does not include it, or nothing arrives for 30
  seconds. It sends 5 in place of 20 when nothing arrives for 30 seconds, but
  refuses a 51st 20-level symbol with an error. Upstox sends 5 past the 50th
  symbol, and is meant to do the same on an account without Plus, which has not
  been checked on a real account. Fyers sends 5 past the plan's limit. On other
  exchanges all three send 5. Another broker may refuse a level it does not
  have, with an error for that symbol.
- **Check what you got.** `depth` in the subscribe reply is the level granted
  at that moment. A later fallback on Dhan or Upstox sends no new reply, so
  count the levels in `depth.buy` and `depth.sell`.
- **On Fyers, use the `:50` suffix.** `"depth": 50` on a plain symbol streams 5
  levels, although the reply repeats 50.
- **A suffixed symbol is a subscription of its own.** Ticks arrive under
  `TCS:200`, and you unsubscribe with `TCS:200`. Upstox takes no suffix.
- **Last price.** Dhan's 20 and 200-level ticks carry no `ltp`. Subscribe the
  plain symbol in LTP or Quote mode beside them. Upstox 30-level and Fyers
  50-level ticks can carry it.

To see a feed in the browser, open `/websocket/test/20`, `/30`, `/50` or `/200` on
your OpenAlgo server.

## Python SDK Example

```python
from openalgo import api
import time

# Initialize client with WebSocket
client = api(
    api_key="your_api_key",
    host="http://127.0.0.1:5000",
    ws_url="ws://127.0.0.1:8765"
)

# Instruments to subscribe
instruments = [
    {"exchange": "NSE", "symbol": "RELIANCE"},
    {"exchange": "NSE", "symbol": "INFY"}
]

# Callback for depth updates
def on_depth(data):
    print(f"Depth: {data['symbol']}")
    market = data['data']
    print(f"  LTP: {market.get('ltp')}")
    book = market.get("depth", {})
    bids, asks = book.get("buy", []), book.get("sell", [])
    if bids:
        print("  Best Bid:", bids[0].get("price"), bids[0].get("quantity"))
    if asks:
        print("  Best Ask:", asks[0].get("price"), asks[0].get("quantity"))

# Connect and subscribe
client.connect()
client.subscribe_depth(instruments, on_data_received=on_depth)

# Keep running
try:
    time.sleep(60)
finally:
    client.unsubscribe_depth(instruments)
    client.disconnect()
```

### More than 5 levels from the Python SDK

`subscribe_depth()` has no depth argument, so put the level in the symbol:

```python
instruments = [{"exchange": "NSE", "symbol": "TCS:200"}]   # Dhan: ":20" or ":200". Fyers: ":50"
client.subscribe_depth(instruments, on_data_received=on_depth)
```

Upstox takes no suffix, so its 30 levels need a raw WebSocket client that sends
`"depth": 30`. See also `examples/python/depth_20_example.py` and
`depth_50_example.py`.

## Message Fields

### Subscribe/Unsubscribe Message

| Field | Type | Description |
|-------|------|-------------|
| action | string | "subscribe" or "unsubscribe" |
| mode | integer or string | `3` or case-insensitive `Depth` |
| depth | integer | Requested levels, default `5`; see [Depth levels](#depth-levels-5-20-30-50-and-200) |
| symbols | array | Array of symbol/exchange objects. Singular `symbol` plus `exchange` is a compatibility alias |

### Market Data Update Message

| Field | Type | Description |
|-------|------|-------------|
| type | string | Always `market_data` |
| symbol | string | Trading symbol |
| exchange | string | Exchange code |
| mode | integer | Numeric subscribed mode (`3`) |
| broker | string | Broker that supplied the frame |
| data | object | Depth data object |

### Data Object

| Field | Type | Description |
|-------|------|-------------|
| ltp | number | Last traded price |
| ltq | number | Last traded quantity |
| open | number | Day's open price |
| high | number | Day's high price |
| low | number | Day's low price |
| close | number | Previous close price |
| volume | number | Total traded volume |
| totalbuyqty | number | Total buy quantity in order book |
| totalsellqty | number | Total sell quantity in order book |
| depth | object | Order book with `buy` and `sell` arrays |
| timestamp | number | Update time (epoch ms) |

### Depth Object

| Field | Type | Description |
|-------|------|-------------|
| buy | array | Bid levels, best price first |
| sell | array | Ask levels, best price first |

### Buy/Sell Level Object

| Field | Type | Description |
|-------|------|-------------|
| price | number | Price level |
| quantity | number | Quantity at this level |
| orders | number | Order count at this level when supplied by the broker |

## Notes

- Depth mode provides the requested number of order-book levels when the
  broker supports it; `5` is the default
- A symbol can carry the level as a suffix, such as `TCS:200`. This is how the
  Python SDK asks for more than 5 levels, and it is a subscription of its own, so
  it streams beside LTP or Quote of the plain `TCS`. Dhan takes `:20` and `:200`,
  Fyers `:50`. Unsubscribe with the same suffix
- 200 levels need Dhan's Data APIs Pro plan: NSE and NFO only, 3 symbols at a
  time. A symbol that cannot get 200 is sent 20, or 5 on other exchanges. Dhan's
  20 and 200-level frames carry no `ltp`
- Highest bandwidth consumption among streaming modes
- Cadence and field availability depend on the broker and instrument; updates are not a guarantee of every exchange order-book change
- Quote fields, OI, total buy/sell quantities and order counts can be absent in raw Depth frames. Some brokers publish a book before a positive LTP is available
- Python SDK 2.0.5 retains only `ltp`, `timestamp` and `depth` in Depth callbacks/cache, dropping extra quote fields present on raw server frames
- Use for:
  - Scalping strategies
  - Order flow analysis
  - Liquidity monitoring
  - Smart order routing

## Related Endpoints

- [LTP WebSocket](./ltp.md) - Minimal data, lowest latency
- [Quote WebSocket](./quote.md) - OHLCV data

---

**Back to**: [API Documentation](../README.md)
