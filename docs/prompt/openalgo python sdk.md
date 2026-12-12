# Python

To install the OpenAlgo Python library, use pip:

```bash
# Trading API + the Rust-powered `ta` indicator library, in one package
pip install openalgo
```

A single install ships everything: the trading API client and the `ta`
technical-indicator library (128 indicators). `ta` is a Rust-backed PyO3
extension compiled into the base package — there is no extra to install and no
optional dependencies. Indicators run at full speed on the first call, with no
JIT warmup and no compilation cache to manage.

### Version and client contracts

This application pins **`openalgo==2.4.1`** in `pyproject.toml`. The platform version and SDK version are independent. For a reproducible external client matching this checkout, install `pip install openalgo==2.4.1` (Python 3.12 or newer). The examples below describe that SDK; `pip install -U openalgo` can install a later version.

Use `price_type` on the regular order SDK methods; the SDK sends the REST field `pricetype`. REST request dictionaries and internal service arguments are separate contracts. Check the returned `status`; a method returning a dictionary does not imply it succeeded.

Quantities, prices, expiries and lot sizes in examples are illustrative. Resolve the actual contract's `lotsize`, `tick_size` and `freeze_qty` through `client.symbol(...)` or `client.search(...)` before trading. See the [lot-size snapshot caveat](LotSize.md).

A placement acknowledgement does not prove a fill. A client timeout or the server's `502` possible-placement message can leave an unknown order outcome; inspect the broker order/position books before retrying. Basket/split results must be checked per child. `strategy` on `cancelallorder()` and `closeposition()` is a tracking label, **not an account filter**. See [REST order outcomes](../api/README.md#order-outcomes-and-retries).

The registered portfolio, SIP and sector-rotation APIs have no named wrappers in the pinned SDK. Use their documented [REST endpoints](../api/README.md#portfolio-sip-and-sector-analysis) with an HTTP client.

### Get the OpenAlgo apikey

Make Sure that your OpenAlgo Application is running. Login to OpenAlgo Application with valid credentials and get the OpenAlgo apikey

For detailed function parameters refer to the [API Documentation](https://docs.openalgo.in/api-documentation/v1)

### Getting Started with OpenAlgo

First, import the `api` class from the OpenAlgo library and initialize it with your API key:

```python
from openalgo import api

# Replace 'your_api_key_here' with your actual API key
# Specify the host URL with your hosted domain or ngrok domain. 
# If running locally in windows then use the default host value. 
client = api(api_key='your_api_key_here', host='http://127.0.0.1:5000')

```

### Check OpenAlgo Version

```python
import openalgo 
openalgo.__version__
```

GTT orders and the strategy module methods need **openalgo 2.0.4 or newer**.
Upgrade with `pip install -U openalgo`.

### Examples

Please refer to the documentation on [order constants](https://docs.openalgo.in/api-documentation/v1/order-constants), and consult the API reference for details on optional parameters

### PlaceOrder example

To place a new market order:

```python
response = client.placeorder(
    strategy="Python",
    symbol="NHPC",
    action="BUY",
    exchange="NSE",
    price_type="MARKET",
    product="MIS",
    quantity=1
)
print(response)

```

Place Market Order Response

```json
{'orderid': '250408000989443', 'status': 'success'}
```

To place a new limit order:

```python
response = client.placeorder(
    strategy="Python",
    symbol="YESBANK",
    action="BUY",
    exchange="NSE",
    price_type="LIMIT",
    product="MIS",
    quantity="1",
    price="16",
    trigger_price="0",
    disclosed_quantity ="0",
)
print(response)
```

Place Limit Order Response

```json
{'orderid': '250408001003813', 'status': 'success'}
```

### PlaceSmartOrder Example

To place a smart order considering the current position size:

```python
response = client.placesmartorder(
    strategy="Python",
    symbol="TATAMOTORS",
    action="SELL",
    exchange="NSE",
    price_type="MARKET",
    product="MIS",
    quantity=1,
    position_size=5
)
print(response)

```

Place Smart Market Order Response

```json
{'orderid': '250408000997543', 'status': 'success'}
```

### OptionsOrder Example

To place ATM options order

```python
response = client.optionsorder(
      strategy="python",
      underlying="NIFTY",
      exchange="NSE_INDEX",
      expiry_date="25AUG26",
      offset="ATM",
      option_type="CE",
      action="BUY",
      quantity=65,
      pricetype="MARKET",
      product="NRML",
      splitsize = 0
  )

print(response)
```

Place Options Order Response

```json
{
  "exchange": "NFO",
  "offset": "ATM",
  "option_type": "CE",
  "orderid": "25102800000006",
  "status": "success",
  "symbol": "NIFTY25AUG2625950CE",
  "underlying": "NIFTY25AUG26FUT",
  "underlying_ltp": 25966.05
}
```

To place ITM options order

```python
response = client.optionsorder(
      strategy="python",
      underlying="NIFTY",
      exchange="NSE_INDEX",
      expiry_date="25AUG26",
      offset="ITM4",
      option_type="PE",
      action="BUY",
      quantity=65,
      pricetype="MARKET",
      product="NRML",
      splitsize = 0
  )

print(response)
```

Place Options Order Response

```json
{
  "exchange": "NFO",
  "offset": "ITM4",
  "option_type": "PE",
  "orderid": "25102800000007",
  "status": "success",
  "symbol": "NIFTY25AUG2626150PE",
  "underlying": "NIFTY25AUG26FUT",
  "underlying_ltp": 25966.05
}
```

To place OTM options order

```python
response = client.optionsorder(
      strategy="python",
      underlying="NIFTY",
      exchange="NSE_INDEX",
      expiry_date="25AUG26",
      offset="OTM5",
      option_type="CE",
      action="BUY",
      quantity=65,
      pricetype="MARKET",
      product="NRML",
      splitsize = 0
  )

print(response)
```

Place Options Order Response

```json
{
  "exchange": "NFO",
  "mode": "analyze",
  "offset": "OTM5",
  "option_type": "CE",
  "orderid": "25102800000008",
  "status": "success",
  "symbol": "NIFTY25AUG2626200CE",
  "underlying": "NIFTY25AUG26FUT",
  "underlying_ltp": 25966.05
}
```

### OptionsMultiOrder Example

To place Iron options order (Same Expiry)

```python
response = client.optionsmultiorder(
    strategy="Iron Condor Test",
    underlying="NIFTY",
    exchange="NSE_INDEX",
    expiry_date="25AUG26",
    legs=[
        {"offset": "OTM6", "option_type": "CE", "action": "BUY", "quantity": 65},
        {"offset": "OTM6", "option_type": "PE", "action": "BUY", "quantity": 65},
        {"offset": "OTM4", "option_type": "CE", "action": "SELL", "quantity": 65},
        {"offset": "OTM4", "option_type": "PE", "action": "SELL", "quantity": 65}
    ]
)

print(response)
```

Place OptionsMultiOrder Response

```json
{
    'status': 'success',
    'underlying': 'NIFTY',
    'underlying_ltp': 26050.45,
    'results': [
        {
            'action': 'BUY',
            'leg': 1,
            'mode': 'analyze',
            'offset': 'OTM6',
            'option_type': 'CE',
            'orderid': '25111996859688',
            'status': 'success',
            'symbol': 'NIFTY25AUG2626350CE'
        },
        {
            'action': 'BUY',
            'leg': 2,
            'mode': 'analyze',
            'offset': 'OTM6',
            'option_type': 'PE',
            'orderid': '25111996042210',
            'status': 'success',
            'symbol': 'NIFTY25AUG2625750PE'
        },
        {
            'action': 'SELL',
            'leg': 3,
            'mode': 'analyze',
            'offset': 'OTM4',
            'option_type': 'CE',
            'orderid': '25111922189638',
            'status': 'success',
            'symbol': 'NIFTY25AUG2626250CE'
        },
        {
            'action': 'SELL',
            'leg': 4,
            'mode': 'analyze',
            'offset': 'OTM4',
            'option_type': 'PE',
            'orderid': '25111919252668',
            'status': 'success',
            'symbol': 'NIFTY25AUG2625850PE'
        }
    ]
}

```

To place Diagonal Spread options order (Different Expiry)

```python
response = client.optionsmultiorder(
      strategy="Diagonal Spread Test",
      underlying="NIFTY",
      exchange="NSE_INDEX",
      legs=[
          {"offset": "ITM2", "option_type": "CE", "action": "BUY", "quantity": 65, "expiry_date": "29SEP26"},
          {"offset": "OTM2", "option_type": "CE", "action": "SELL", "quantity": 65, "expiry_date": "25AUG26"}
      ]
  )

print(response)

```

Place OptionsMultiOrder Response

```json
{
    "results": [
        {
            "action": "BUY",
            "leg": 1,
            "mode": "analyze",
            "offset": "ITM2",
            "option_type": "CE",
            "orderid": "25111933337854",
            "status": "success",
            "symbol": "NIFTY29SEP2625950CE"
        },
        {
            "action": "SELL",
            "leg": 2,
            "mode": "analyze",
            "offset": "OTM2",
            "option_type": "CE",
            "orderid": "25111957475473",
            "status": "success",
            "symbol": "NIFTY25AUG2626150CE"
        }
    ],
    "status": "success",
    "underlying": "NIFTY",
    "underlying_ltp": 26052.65
}

```

### BasketOrder example

To place a new basket order:

```python
basket_orders = [
        {
            "symbol": "BHEL",
            "exchange": "NSE",
            "action": "BUY",
            "quantity": 1,
            "pricetype": "MARKET",
            "product": "MIS"
        },
        {
            "symbol": "ZOMATO",
            "exchange": "NSE",
            "action": "SELL",
            "quantity": 1,
            "pricetype": "MARKET",
            "product": "MIS"
        }
    ]
response = client.basketorder(orders=basket_orders)
print(response)
```

**Basket Order Response**

```json
{
  "status": "success",
  "results": [
    {
      "symbol": "BHEL",
      "status": "success",
      "orderid": "250408000999544"
    },
    {
      "symbol": "ZOMATO",
      "status": "success",
      "orderid": "250408000997545"
    }
  ]
}

```

### SplitOrder example

To place a new split order:

```python
response = client.splitorder(
    symbol="YESBANK",
    exchange="NSE",
    action="SELL",
    quantity=105,
    splitsize=20,
    price_type="MARKET",
    product="MIS"
    )
print(response)

```

**SplitOrder Response**

```json
{
  "status": "success",
  "split_size": 20,
  "total_quantity": 105,
  "results": [
    {
      "order_num": 1,
      "orderid": "250408001021467",
      "quantity": 20,
      "status": "success"
    },
    {
      "order_num": 2,
      "orderid": "250408001021459",
      "quantity": 20,
      "status": "success"
    },
    {
      "order_num": 3,
      "orderid": "250408001021466",
      "quantity": 20,
      "status": "success"
    },
    {
      "order_num": 4,
      "orderid": "250408001021470",
      "quantity": 20,
      "status": "success"
    },
    {
      "order_num": 5,
      "orderid": "250408001021471",
      "quantity": 20,
      "status": "success"
    },
    {
      "order_num": 6,
      "orderid": "250408001021472",
      "quantity": 5,
      "status": "success"
    }
  ]
}

```

### ModifyOrder Example

To modify an existing order:

```python
response = client.modifyorder(
    order_id="250408001002736",
    strategy="Python",
    symbol="YESBANK",
    action="BUY",
    exchange="NSE",
    price_type="LIMIT",
    product="CNC",
    quantity=1,
    price=16.5
)
print(response)
```

**Modify Order Response**

```json
{'orderid': '250408001002736', 'status': 'success'}
```

### CancelOrder Example

To cancel an existing order:

```python
response = client.cancelorder(
    order_id="250408001002736",
    strategy="Python"
)
print(response)
```

**Cancelorder Response**

```json
{'orderid': '250408001002736', 'status': 'success'}
```

### CancelAllOrder Example

To cancel all open orders and trigger pending orders

```python
response = client.cancelallorder(
    strategy="Python"
)
print(response)
```

**Cancelallorder Response**

```json
{
  "status": "success",
  "message": "Canceled 5 orders. Failed to cancel 0 orders.",
  "canceled_orders": [
    "250408001042620",
    "250408001042667",
    "250408001042642",
    "250408001043015",
    "250408001043386"
  ],
  "failed_cancellations": []
}

```

### ClosePosition Example

To close all open positions across various exchanges

```python
response = client.closeposition(
    strategy="Python"
)
print(response)
```

**ClosePosition Response**

```json
{'message': 'All Open Positions Squared Off', 'status': 'success'}
```

### OrderStatus Example

To Get the Current OrderStatus

```python
response = client.orderstatus(
    order_id="250828000185002",
    strategy="Test Strategy"
    )
print(response)
```

**Orderstatus Response**

```json
{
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
  },
  "status": "success"
}
```

`order_status` is `open`, `complete`, `rejected` or `cancelled`. An SL or
SL-M order waiting for its trigger price is `open` in analyzer mode and with
brokers such as Zerodha; some brokers report it as `trigger pending`. Treat
both as still working:

```python
WORKING = ("open", "trigger pending")
status = response["data"]["order_status"]
if status in WORKING:
    print("Order still working")
```

### OpenPosition Example

To Get the Current OpenPosition

```python
response = client.openposition(
            strategy="Test Strategy",
            symbol="YESBANK",
            exchange="NSE",
            product="MIS"
        )
print(response)
```

OpenPosition Response

```json
{'quantity': '-10', 'status': 'success'}
```

### PlaceGTTOrder Example

A GTT (Good Till Triggered) order is a price trigger that sits with the broker until
LTP crosses your level, then places the underlying order automatically.

Live GTT modules exist for Angel, Dhan, Fyers, Rupeezy, Upstox and Zerodha in this checkout; sandbox uses its own engine. Angel OCO is two independent rules without native mutual cancellation. Upstox OCO adds an immediate entry position before its exits. Review the [broker-specific GTT behavior](../api/order-management/placegttorder.md#broker-specific-behaviour) before using OCO.

There are two shapes:

| Type | Use when | Triggers | Orders fired |
|------|----------|----------|--------------|
| `SINGLE` | One entry or exit at a level | 1 | 1 |
| `OCO` | Stoploss and target intent; broker-specific behavior applies | 2 | Native OCO cancels the other leg; not universal |

For a **SINGLE**, exactly one of `triggerprice_sl` / `triggerprice_tg` carries your
level and the other stays `0`. Pick by where the trigger sits relative to LTP:
`triggerprice_sl` for a level **below** LTP (sell stop-loss, buy the dip),
`triggerprice_tg` for one **above** (breakout buy, sell at target). A SINGLE has no
stoploss leg, so the suffix is only a directional hint.

For an **OCO**, the suffix is a real role and all four fields are required:
`triggerprice_sl` with its `stoploss` limit, and `triggerprice_tg` with its `target`
limit, where `triggerprice_sl < triggerprice_tg`.

GTT accepts `CNC` and `NRML` only. `MIS` is refused: a GTT can sit for days and MIS is
squared off the same session.

```python
# SINGLE - "Buy IDEA if it dips to 9.55, with a LIMIT order at 9.50"
# LTP is above 9.55, so the trigger sits below it -> triggerprice_sl
response = client.placegttorder(
    strategy="My GTT Strategy",
    symbol="IDEA",
    action="BUY",
    exchange="NSE",
    product="CNC",
    quantity=1,
    price_type="LIMIT",
    price=9.50,
    triggerprice_sl=9.55
)
print(response)
```

```python
# SINGLE - "Buy RELIANCE at MARKET if it breaks above 1450"
# LTP is below 1450, so the trigger sits above it -> triggerprice_tg
response = client.placegttorder(
    strategy="My GTT Strategy",
    symbol="RELIANCE",
    action="BUY",
    exchange="NSE",
    product="CNC",
    quantity=1,
    price_type="MARKET",
    price=0,
    triggerprice_tg=1450
)
```

```python
# OCO - "I hold 5 INFY. Stop me out at 1480, take profit at 1620"
# price is 0: OCO prices each leg separately through stoploss and target
response = client.placegttorder(
    strategy="Bracket OCO",
    trigger_type="OCO",
    symbol="INFY",
    action="SELL",
    exchange="NSE",
    product="CNC",
    quantity=5,
    price_type="LIMIT",
    price=0,
    triggerprice_sl=1480,
    stoploss=1478,
    triggerprice_tg=1620,
    target=1622
)
```

PlaceGTTOrder Response:

```json
{"status": "success", "trigger_id": "23132604291205"}
```

Save the `trigger_id`: modify and cancel both need it.

### ModifyGTTOrder Example

Modify is a **full replacement**, not a patch. Every field on the trigger is replaced
by what the call sends, so pass everything you want to keep rather than only the
values that changed.

```python
response = client.modifygttorder(
    trigger_id="23132604291205",
    strategy="My GTT Strategy",
    symbol="IDEA",
    action="BUY",
    exchange="NSE",
    product="CNC",
    quantity=1,
    price_type="LIMIT",
    price=9.60,           # was 9.50
    triggerprice_sl=9.65  # was 9.55
)
print(response)
```

ModifyGTTOrder Response:

```json
{"status": "success", "trigger_id": "23132604291205"}
```

Trigger prices, limit prices, quantity and pricetype are modifiable. `trigger_type`,
`symbol`, `exchange` and `action` are not - cancel and re-place instead. Only active
GTTs can be modified; triggered, cancelled and expired ones are immutable.

### CancelGTTOrder Example

```python
response = client.cancelgttorder(
    trigger_id="23132604291205",
    strategy="My GTT Strategy"
)
print(response)
```

CancelGTTOrder Response:

```json
{"status": "success", "trigger_id": "23132604291205"}
```

Cancellation targets the OCO legs, but is not atomic across every broker. Angel uses sequential cancellation of independent rules; a failure can leave one active. Inspect the broker book before retrying.

### GTTOrderBook Example

By default this lists **active** triggers only, the ones that can still fire. Pass
`status="all"` to include the history as well (triggered, cancelled, expired,
rejected), ordered active first; in analyzer mode a fired leg also carries the
`triggered_order_id` of the sandbox order it placed.

```python
# Active triggers only (default)
response = client.gttorderbook()
print(response)

# Active triggers first, then the triggered / cancelled / expired history
response = client.gttorderbook(status="all")
for gtt in response["data"]:
    print(gtt["trigger_id"], gtt["status"], gtt["symbol"], gtt["trigger_prices"])
```

GTTOrderBook Response:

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
    }
  ]
}
```

`trigger_prices` is sorted ascending: a SINGLE has one element and one leg, an OCO has
two of each with the stoploss first.

The SDK refuses an impossible trigger spec before anything leaves the machine, and
returns the refusal in the same shape as an API error:

```python
# SINGLE with no trigger price at all
client.placegttorder(symbol="IDEA", action="BUY", exchange="NSE",
                     product="CNC", quantity=1, price=9.50)
# {'status': 'error',
#  'message': 'SINGLE GTT requires a positive triggerprice_sl or triggerprice_tg.',
#  'error_type': 'validation_error'}
```

### Quotes Example

```python
response = client.quotes(symbol="RELIANCE", exchange="NSE")
print(response)
```

**Quotes response**

```json
{
  "status": "success",
  "data": {
    "open": 1172.0,
    "high": 1196.6,
    "low": 1163.3,
    "ltp": 1187.75,
    "ask": 1188.0,
    "bid": 1187.85,
    "prev_close": 1165.7,
    "volume": 14414545
  }
}
```

### MultiQuotes Example

```python
response = client.multiquotes(symbols=[
    {"symbol": "RELIANCE", "exchange": "NSE"},
    {"symbol": "TCS", "exchange": "NSE"},
    {"symbol": "INFY", "exchange": "NSE"}
])

print(response)
```

**Quotes response**

```json
{
  "status": "success",
  "results": [
    {
      "symbol": "RELIANCE",
      "exchange": "NSE",
      "data": {
        "open": 1542.3,
        "high": 1571.6,
        "low": 1540.5,
        "ltp": 1569.9,
        "prev_close": 1539.7,
        "ask": 1569.9,
        "bid": 0,
        "oi": 0,
        "volume": 14054299
      }
    },
    {
      "symbol": "TCS",
      "exchange": "NSE",
      "data": {
        "open": 3118.8,
        "high": 3178,
        "low": 3117,
        "ltp": 3162.9,
        "prev_close": 3119.2,
        "ask": 0,
        "bid": 3162.9,
        "oi": 0,
        "volume": 2508527
      }
    },
    {
      "symbol": "INFY",
      "exchange": "NSE",
      "data": {
        "open": 1532.1,
        "high": 1560.3,
        "low": 1532.1,
        "ltp": 1557.9,
        "prev_close": 1530.6,
        "ask": 0,
        "bid": 1557.9,
        "oi": 0,
        "volume": 7575038
      }
    }
  ]
}

```

### Depth Example

```python
response = client.depth(symbol="SBIN", exchange="NSE")
print(response)
```

**Depth Response**

```json
{
  "status": "success",
  "data": {
    "open": 760.0,
    "high": 774.0,
    "low": 758.15,
    "ltp": 769.6,
    "ltq": 205,
    "prev_close": 746.9,
    "volume": 9362799,
    "oi": 161265750,
    "totalbuyqty": 591351,
    "totalsellqty": 835701,
    "asks": [
      {
        "price": 769.6,
        "quantity": 767
      },
      {
        "price": 769.65,
        "quantity": 115
      },
      {
        "price": 769.7,
        "quantity": 162
      },
      {
        "price": 769.75,
        "quantity": 1121
      },
      {
        "price": 769.8,
        "quantity": 430
      }
    ],
    "bids": [
      {
        "price": 769.4,
        "quantity": 886
      },
      {
        "price": 769.35,
        "quantity": 212
      },
      {
        "price": 769.3,
        "quantity": 351
      },
      {
        "price": 769.25,
        "quantity": 343
      },
      {
        "price": 769.2,
        "quantity": 399
      }
    ]
  }
}

```

### History Example

Download Data Directly from Broker API

```python
response = client.history(symbol="SBIN", 
    exchange="NSE", 
    interval="5m", 
    start_date="2025-04-01", 
    end_date="2025-04-08",
    source = "api"
    )
print(response)
```

Download Data Directly from Historify DuckDB (Stored Data)

```python
response = client.history(symbol="SBIN", 
    exchange="NSE", 
    interval="5m", 
    start_date="2025-04-01", 
    end_date="2025-04-08",
    source = "db"
    )
print(response)
```

**History Response**

```json
                            close    high     low    open  volume
timestamp                                                        
2025-04-01 09:15:00+05:30  772.50  774.00  763.20  766.50  318625
2025-04-01 09:20:00+05:30  773.20  774.95  772.10  772.45  197189
2025-04-01 09:25:00+05:30  775.15  775.60  772.60  773.20  227544
2025-04-01 09:30:00+05:30  777.35  777.50  774.85  775.15  134596
2025-04-01 09:35:00+05:30  778.00  778.00  776.25  777.50  145385
...                           ...     ...     ...     ...     ...
2025-04-08 14:00:00+05:30  768.25  770.70  767.85  768.50  142478
2025-04-08 14:05:00+05:30  769.10  769.80  766.60  768.15  128283
2025-04-08 14:10:00+05:30  769.05  769.85  768.40  769.10  119084
2025-04-08 14:15:00+05:30  770.05  770.50  769.05  769.05  158299
2025-04-08 14:20:00+05:30  769.95  770.50  769.40  770.05  125485

[437 rows x 5 columns]
```

### Intervals Example

```python
response = client.intervals()
print(response)
```

**Intervals response**

```json
{
  "status": "success",
  "data": {
    "months": [],
    "weeks": [],
    "days": ["D"],
    "hours": ["1h"],
    "minutes": ["10m", "15m", "1m", "30m", "3m", "5m"],
    "seconds": []
  }
}
```

### OptionChain Example

Note : To fetch entire option chain for a expiry remove the strike\_count (optional) parameter

```python
chain = client.optionchain(
    underlying="NIFTY",
    exchange="NSE_INDEX",
    expiry_date="25AUG26",
    strike_count=10
)
```

Pass `with_greeks=True` for implied volatility and Greeks on every leg. They are
derived from the quotes the call already fetches, so this adds no extra broker
requests, and unlike `multioptiongreeks` it is not capped at 50 symbols.

```python
chain = client.optionchain(
    underlying="NIFTY",
    exchange="NSE_INDEX",
    expiry_date="25AUG26",
    strike_count=10,
    with_greeks=True,   # implied_volatility, delta, gamma, theta, vega per leg
    interest_rate=0     # annualized percentage, defaults to 0
)

for row in chain["chain"]:
    ce, pe = row.get("ce") or {}, row.get("pe") or {}
    print(row["strike"],
          ce.get("implied_volatility"), ce.get("delta"),
          pe.get("implied_volatility"), pe.get("delta"))
```

Greeks use Black-76 and are priced off the forward, which the service derives from
the ATM call and put via put-call parity and reports as `forward_price`. The ATM
pair is replaced only when most of the priced strikes around it agree with one
another and not with it; `forward_source` says which forward was used
(`atm_pair`, `atm_pair_unconfirmed`, `strikes_around_atm` or `underlying`). Vega is per
1% change in volatility and theta is per calendar day, matching `optiongreeks`. A leg
whose Greeks are not computable simply omits the fields.

**Symbols Response**

Trimmed to three strikes. The Greek fields appear only when `with_greeks` is set.

```json
{
    "status": "success",
    "underlying": "NIFTY",
    "underlying_ltp": 24560.15,
    "underlying_prev_close": 24570.65,
    "expiry_date": "25AUG26",
    "expiry_ts": 1787652000,
    "server_ts": 1786356402,
    "atm_strike": 24550.0,
    "quotes_included": true,
    "greeks_included": true,
    "forward_price": 24580.0,
    "forward_source": "atm_pair",
    "chain": [
        {
            "strike": 24450.0,
            "ce": {
                "symbol": "NIFTY25AUG2624450CE",
                "label": "ITM1",
                "ltp": 373.3,
                "bid": 372.8,
                "ask": 373.8,
                "bid_qty": 1500,
                "ask_qty": 2250,
                "open": 395.7,
                "high": 414.35,
                "low": 343.45,
                "prev_close": 388.25,
                "volume": 2841075,
                "oi": 4218300,
                "lotsize": 65,
                "tick_size": 0.05,
                "implied_volatility": 15.33,
                "delta": 0.5739,
                "gamma": 0.000513,
                "theta": -9.9854,
                "vega": 19.5342
            },
            "pe": {
                "symbol": "NIFTY25AUG2624450PE",
                "label": "OTM1",
                "ltp": 243.3,
                "bid": 242.8,
                "ask": 243.8,
                "bid_qty": 2100,
                "ask_qty": 1875,
                "open": 231.15,
                "high": 262.75,
                "low": 216.55,
                "prev_close": 236.0,
                "volume": 3162450,
                "oi": 5104275,
                "lotsize": 65,
                "tick_size": 0.05,
                "implied_volatility": 15.33,
                "delta": -0.4261,
                "gamma": 0.000513,
                "theta": -9.9854,
                "vega": 19.5342
            }
        },
        {
            "strike": 24550.0,
            "ce": {
                "symbol": "NIFTY25AUG2624550CE",
                "label": "ATM",
                "ltp": 311.6,
                "bid": 311.1,
                "ask": 312.1,
                "bid_qty": 1500,
                "ask_qty": 2250,
                "open": 330.3,
                "high": 345.9,
                "low": 286.65,
                "prev_close": 324.05,
                "volume": 2841075,
                "oi": 4218300,
                "lotsize": 65,
                "tick_size": 0.05,
                "implied_volatility": 14.92,
                "delta": 0.5221,
                "gamma": 0.000536,
                "theta": -9.8729,
                "vega": 19.8452
            },
            "pe": {
                "symbol": "NIFTY25AUG2624550PE",
                "label": "ATM",
                "ltp": 281.6,
                "bid": 281.1,
                "ask": 282.1,
                "bid_qty": 2100,
                "ask_qty": 1875,
                "open": 267.5,
                "high": 304.15,
                "low": 250.6,
                "prev_close": 273.15,
                "volume": 3162450,
                "oi": 5104275,
                "lotsize": 65,
                "tick_size": 0.05,
                "implied_volatility": 14.92,
                "delta": -0.4779,
                "gamma": 0.000536,
                "theta": -9.8729,
                "vega": 19.8452
            }
        },
        {
            "strike": 24650.0,
            "ce": {
                "symbol": "NIFTY25AUG2624650CE",
                "label": "OTM1",
                "ltp": 259.1,
                "bid": 258.6,
                "ask": 259.6,
                "bid_qty": 1500,
                "ask_qty": 2250,
                "open": 274.65,
                "high": 287.6,
                "low": 238.35,
                "prev_close": 269.45,
                "volume": 2841075,
                "oi": 4218300,
                "lotsize": 65,
                "tick_size": 0.05,
                "implied_volatility": 14.71,
                "delta": 0.4679,
                "gamma": 0.000543,
                "theta": -9.717,
                "vega": 19.8115
            },
            "pe": {
                "symbol": "NIFTY25AUG2624650PE",
                "label": "ITM1",
                "ltp": 329.1,
                "bid": 328.6,
                "ask": 329.6,
                "bid_qty": 2100,
                "ask_qty": 1875,
                "open": 312.65,
                "high": 355.45,
                "low": 292.9,
                "prev_close": 319.25,
                "volume": 3162450,
                "oi": 5104275,
                "lotsize": 65,
                "tick_size": 0.05,
                "implied_volatility": 14.71,
                "delta": -0.5321,
                "gamma": 0.000543,
                "theta": -9.717,
                "vega": 19.8115
            }
        }
    ]
}
```


### Symbol Example

```python
response = client.symbol(
            symbol="NIFTY25AUG26FUT",
            exchange="NFO"
            )
print(response)
```

**Symbols Response**

```json
{
  "data": {
    "brexchange": "NSE_FO",
    "brsymbol": "NIFTY FUT 25 AUG 26",
    "exchange": "NFO",
    "expiry": "25-AUG-26",
    "freeze_qty": 1800,
    "id": 57900,
    "instrumenttype": "FUT",
    "lotsize": 65,
    "name": "NIFTY",
    "strike": 0,
    "symbol": "NIFTY25AUG26FUT",
    "tick_size": 10,
    "token": "NSE_FO|49543"
  },
  "status": "success"
}
```

### Search Example

```python
response = client.search(query="NIFTY 26000 DEC CE",exchange="NFO")
print(response)
```

**Search Response**

```json
{
  "data": [
    {
      "brexchange": "NSE_FO",
      "brsymbol": "NIFTY 26000 CE 25 AUG 26",
      "exchange": "NFO",
      "expiry": "25-AUG-26",
      "freeze_qty": 1800,
      "instrumenttype": "CE",
      "lotsize": 65,
      "name": "NIFTY",
      "strike": 26000,
      "symbol": "NIFTY25AUG2626000CE",
      "tick_size": 5,
      "token": "NSE_FO|71399"
    },
    {
      "brexchange": "NSE_FO",
      "brsymbol": "NIFTY 26000 CE 29 DEC 26",
      "exchange": "NFO",
      "expiry": "29-DEC-26",
      "freeze_qty": 1800,
      "instrumenttype": "CE",
      "lotsize": 65,
      "name": "NIFTY",
      "strike": 26000,
      "symbol": "NIFTY29DEC2626000CE",
      "tick_size": 5,
      "token": "NSE_FO|71505"
    },
    {
      "brexchange": "NSE_FO",
      "brsymbol": "NIFTY 26000 CE 26 DEC 28",
      "exchange": "NFO",
      "expiry": "26-DEC-28",
      "freeze_qty": 1800,
      "instrumenttype": "CE",
      "lotsize": 65,
      "name": "NIFTY",
      "strike": 26000,
      "symbol": "NIFTY26DEC2826000CE",
      "tick_size": 5,
      "token": "NSE_FO|67786"
    },
    {
      "brexchange": "NSE_FO",
      "brsymbol": "NIFTY 26000 CE 28 DEC 27",
      "exchange": "NFO",
      "expiry": "28-DEC-27",
      "freeze_qty": 1800,
      "instrumenttype": "CE",
      "lotsize": 65,
      "name": "NIFTY",
      "strike": 26000,
      "symbol": "NIFTY28DEC2726000CE",
      "tick_size": 5,
      "token": "NSE_FO|53628"
    },
    {
      "brexchange": "NSE_FO",
      "brsymbol": "FINNIFTY 26000 CE 25 AUG 26",
      "exchange": "NFO",
      "expiry": "25-AUG-26",
      "freeze_qty": 1200,
      "instrumenttype": "CE",
      "lotsize": 65,
      "name": "FINNIFTY",
      "strike": 26000,
      "symbol": "FINNIFTY25AUG2626000CE",
      "tick_size": 5,
      "token": "NSE_FO|61709"
    },
    {
      "brexchange": "NSE_FO",
      "brsymbol": "NIFTY 26000 CE 24 DEC 29",
      "exchange": "NFO",
      "expiry": "24-DEC-29",
      "freeze_qty": 1800,
      "instrumenttype": "CE",
      "lotsize": 65,
      "name": "NIFTY",
      "strike": 26000,
      "symbol": "NIFTY24DEC2926000CE",
      "tick_size": 5,
      "token": "NSE_FO|61778"
    },
    {
      "brexchange": "NSE_FO",
      "brsymbol": "NIFTY 26000 CE 23 DEC 25",
      "exchange": "NFO",
      "expiry": "23-DEC-25",
      "freeze_qty": 1800,
      "instrumenttype": "CE",
      "lotsize": 65,
      "name": "NIFTY",
      "strike": 26000,
      "symbol": "NIFTY23DEC2526000CE",
      "tick_size": 5,
      "token": "NSE_FO|57005"
    }
  ],
  "message": "Found 7 matching symbols",
  "status": "success"
}
```

### OptionSymbol Example

ATM Option

```python
response = client.optionsymbol(
      underlying="NIFTY",
      exchange="NSE_INDEX",
      expiry_date="25AUG26",
      offset="ATM",
      option_type="CE"
  )

print(response)
```

**OptionSymbol Response**

```json
{
  "status": "success",
  "symbol": "NIFTY25AUG2625950CE",
  "exchange": "NFO",
  "lotsize": 65,
  "tick_size": 5,
  "freeze_qty": 1800,
  "underlying_ltp": 25966.4
}
```

ITM Option

```python
response = client.optionsymbol(
      underlying="NIFTY",
      exchange="NSE_INDEX",
      expiry_date="25AUG26",
      offset="ITM3",
      option_type="PE"
  )

print(response)
```

**OptionSymbol Response**

```json
{
  "status": "success",
  "symbol": "NIFTY25AUG2626100PE",
  "exchange": "NFO",
  "lotsize": 65,
  "tick_size": 5,
  "freeze_qty": 1800,
  "underlying_ltp": 25966.4
}
```

OTM Option

```python
response = client.optionsymbol(
      underlying="NIFTY",
      exchange="NSE_INDEX",
      expiry_date="25AUG26",
      offset="OTM4",
      option_type="CE"
  )

print(response)
```

**OptionSymbol Response**

```json
{
  "status": "success",
  "symbol": "NIFTY25AUG2626150CE",
  "exchange": "NFO",
  "lotsize": 65,
  "tick_size": 5,
  "freeze_qty": 1800,
  "underlying_ltp": 25966.4
}
```

### SyntheticFuture Example

```python
response = client.syntheticfuture(
      underlying="NIFTY",
      exchange="NSE_INDEX",
      expiry_date="25AUG26"
  )

print(response)
```

SyntheticFuture **Response**

```
{
 'atm_strike': 25900.0,
 'expiry': '25AUG26',
 'forward_source': 'atm_pair',
 'status': 'success',
 'synthetic_future_price': 25980.05,
 'underlying': 'NIFTY',
 'underlying_ltp': 25910.05
}
```

### OptionGreeks Example

```python
response = client.optiongreeks(
      symbol="NIFTY25AUG2626000CE",
      exchange="NFO",
      interest_rate=0.00,
      underlying_symbol="NIFTY",
      underlying_exchange="NSE_INDEX"
  )

print(response)
```

OptionGreeks  **Response**

```
{
'days_to_expiry': 28.5071,
 'exchange': 'NFO',
 'expiry_date': '25-Nov-2025',
 'greeks': {'delta': 0.4967,
  'gamma': 0.000352,
  'rho': 9.733994,
  'theta': -7.919,
  'vega': 28.9489},
 'implied_volatility': 15.6,
 'interest_rate': 0.0,
 'option_price': 435,
 'option_type': 'CE',
 'spot_price': 25966.05,
 'status': 'success',
 'strike': 26000.0,
 'symbol': 'NIFTY25AUG2626000CE',
 'underlying': 'NIFTY'
}
```

### Expiry Example

```python
response = client.expiry(
    symbol="NIFTY",
    exchange="NFO",
    instrumenttype="options"
)

response
```

**Expiry Response**

```
{'data': ['10-JUL-25',
  '17-JUL-25',
  '24-JUL-25',
  '31-JUL-25',
  '07-AUG-25',
  '28-AUG-25',
  '25-SEP-25',
  '24-DEC-25',
  '26-MAR-26',
  '25-JUN-26',
  '31-DEC-26',
  '24-JUN-27',
  '30-DEC-27',
  '29-JUN-28',
  '28-DEC-28',
  '28-JUN-29',
  '27-DEC-29',
  '25-JUN-30'],
 'message': 'Found 18 expiry dates for NIFTY options in NFO',
 'status': 'success'}
```

### Instruments Example

```python
response = client.instruments(exchange="NSE")

print(response.tail())
```

Instruments **Response**

```json
     brexchange           brsymbol exchange expiry instrumenttype  lotsize  \
3041        NSE      NSE:NEOGEN-EQ      NSE   None             EQ        1   
3042        NSE     NSE:ALANKIT-EQ      NSE   None             EQ        1   
3043        NSE  NSE:EVERESTIND-EQ      NSE   None             EQ        1   
3044        NSE   NSE:VIKASLIFE-EQ      NSE   None             EQ        1   
3045        NSE    NSE:ONEPOINT-EQ      NSE   None             EQ        1   

                          name  strike      symbol  tick_size           token  
3041  NEOGEN CHEMICALS LIMITED    -1.0      NEOGEN       0.10  10100000009917  
3042           ALANKIT LIMITED    -1.0     ALANKIT       0.01  10100000009921  
3043    EVEREST INDUSTRIES LTD    -1.0  EVERESTIND       0.05   1010000000993  
3044    VIKAS LIFECARE LIMITED    -1.0   VIKASLIFE       0.01  10100000009931  
3045     ONE POINT ONE SOL LTD    -1.0    ONEPOINT       0.01  10100000009939  
```

### Telegram Alert Example

```python
response = client.telegram(
      username="<openalgo_loginid>",
      message="NIFTY crossed 26000!"
  )

print(response)
```

**Telegram Alert Response**

```json
{
  "message": "Notification sent successfully",
  "status": "success"
}
```

### WhatsApp Alert Example

Prerequisites: open `/whatsapp` in the OpenAlgo web UI, click **Pair**, scan the QR with your phone. Pairing is admin-only on purpose — the REST API exposes only the send endpoint so a leaked API key cannot re-pair the device. Once paired, the bot auto-reconnects on every server boot from the encrypted session blob stored in `openalgo.db`.

One unified call handles every common case — text, image, document, self-send, single recipient, or small broadcast (max 5).

#### Send to yourself (simplest case)

```python
response = client.whatsapp("NIFTY crossed 26000!")
print(response)
```

**WhatsApp Alert Response (`wait_for_delivery=True`, the default):**

```json
{
  "status": "success",
  "message": "Delivered to 1, failed 0",
  "data": {
    "sent":    ["<self>"],
    "failed":  [],
    "skipped": 0
  }
}
```

#### Send to a single phone number

```python
response = client.whatsapp(
    "Order placed: BUY RELIANCE x 10 @ MARKET",
    to="919876543210",
)
```

#### Small broadcast (up to 5 recipients)

```python
response = client.whatsapp(
    "Server maintenance starting in 10 minutes",
    to=["919876543210", "919812345678", "919900112233"],
)
```

#### Send an image with caption

The path is read from the OpenAlgo server's filesystem. It must lie under `WHATSAPP_ATTACHMENT_ROOTS` (defaults to `<openalgo>/db/attachments/`).

```python
response = client.whatsapp(
    to="919876543210",
    image="/srv/charts/nifty_eod.png",
    caption="NIFTY end-of-day chart",
)
```

#### Send a document (PDF, CSV, ...)

```python
response = client.whatsapp(
    "Daily P&L report attached.",
    to="919876543210",
    document="/srv/reports/2026-05-17.pdf",
    filename="DailyPnL.pdf",
)
```

#### Fire-and-forget (skip the delivery report)

```python
response = client.whatsapp(
    "Stop-loss hit on BANKNIFTY!",
    wait_for_delivery=False,
)
```

#### Send to a linked OpenAlgo user (legacy multi-recipient path)

```python
response = client.whatsapp(
    "Position update: BANKNIFTY 48000 CE now at +21% P&L.",
    username="alice",
)
```

#### Receiving messages (bot commands)

Type slash-commands from your own phone in the **"Message yourself"** chat — the OpenAlgo linked device sees those as `is_from_me=True` and responds in the same chat. Random contacts who message your number cannot drive the bot.

```
/help                   List all commands
/status                 Bot connection + paired status
/orderbook              Today's orders
/tradebook              Today's trades
/positions              Open positions
/holdings               Holdings
/funds                  Available cash / margin
/pnl                    Net P&L
/quote RELIANCE NSE     Last traded price
/closeall               Square off all positions
/mode                   Live or analyze mode
```

### Funds Example

```python
response = client.funds()
print(response)
```

**Funds Response**

```json
{
  "status": "success",
  "data": {
    "availablecash": "320.66",
    "collateral": "0.00",
    "m2mrealized": "3.27",
    "m2munrealized": "-7.88",
    "utiliseddebits": "679.34"
  }
}

```

### Margin Example

```python
response = client.margin(positions=[
      {
          "symbol": "NIFTY25AUG2625000CE",
          "exchange": "NFO",
          "action": "BUY",
          "product": "NRML",
          "pricetype": "MARKET",
          "quantity": "65"
      },
      {
          "symbol": "NIFTY25AUG2625500CE",
          "exchange": "NFO",
          "action": "SELL",
          "product": "NRML",
          "pricetype": "MARKET",
          "quantity": "65"
      }
  ])
```

**Margin Response**

```json
{
    "status": "success",
    "data": {
      "total_margin_required": 91555.7625,
      "span_margin": 0.0,
      "exposure_margin": 91555.7625
    }
}
```

### OrderBook Example

```python
response = client.orderbook()
print(response)
```

```json
{
  "status": "success",
  "data": {
    "orders": [
      {
        "action": "BUY",
        "symbol": "RELIANCE",
        "exchange": "NSE",
        "orderid": "250408000989443",
        "product": "MIS",
        "quantity": "1",
        "price": 1186.0,
        "pricetype": "MARKET",
        "order_status": "complete",
        "trigger_price": 0.0,
        "timestamp": "08-Apr-2025 13:58:03"
      },
      {
        "action": "BUY",
        "symbol": "YESBANK",
        "exchange": "NSE",
        "orderid": "250408001002736",
        "product": "MIS",
        "quantity": "1",
        "price": 16.5,
        "pricetype": "LIMIT",
        "order_status": "cancelled",
        "trigger_price": 0.0,
        "timestamp": "08-Apr-2025 14:13:45"
      }
    ],
    "statistics": {
      "total_buy_orders": 2.0,
      "total_sell_orders": 0.0,
      "total_completed_orders": 1.0,
      "total_open_orders": 0.0,
      "total_rejected_orders": 0.0
    }
  }
}

```

### TradeBook Example

A trade row is a fill, so one order can have several rows. `tradeid` is available where the broker supplies a per-fill ID; Zerodha uses the fill timestamp with an order-time fallback. Timestamp representation and row order remain broker-dependent. See [TradeBook](../api/account-services/tradebook.md).

```python
response = client.tradebook()
print(response)
```

TradeBook Response

```python
{
  "status": "success",
  "data": [
    {
      "action": "BUY",
      "symbol": "RELIANCE",
      "exchange": "NSE",
      "orderid": "250408000989443",
      "product": "MIS",
      "quantity": 1.0,
      "average_price": 1180.1,
      "timestamp": "13:58:03",
      "trade_value": 1180.1
    },
    {
      "action": "SELL",
      "symbol": "NHPC",
      "exchange": "NSE",
      "orderid": "250408001086129",
      "product": "MIS",
      "quantity": 1.0,
      "average_price": 83.74,
      "timestamp": "14:28:49",
      "trade_value": 83.74
    }
  ]
}

```

### PositionBook Example

Inspect optional `average_price_basis` before interpreting P&L as return since entry. Kotak can mark carried positions as `carry_forward_valuation` when entry cost cannot be recovered; uploaded/cash Holdings cost is preferred when available. See [PositionBook](../api/account-services/positionbook.md).

```python
response = client.positionbook()
print(response)
```

**PositionBook Response**

```json
{
  "status": "success",
  "data": [
    {
      "symbol": "NHPC",
      "exchange": "NSE",
      "product": "MIS",
      "quantity": "-1",
      "average_price": "83.74",
      "ltp": "83.72",
      "pnl": "0.02"
    },
    {
      "symbol": "RELIANCE",
      "exchange": "NSE",
      "product": "MIS",
      "quantity": "0",
      "average_price": "0.0",
      "ltp": "1189.9",
      "pnl": "5.90"
    },
    {
      "symbol": "YESBANK",
      "exchange": "NSE",
      "product": "MIS",
      "quantity": "-104",
      "average_price": "17.2",
      "ltp": "17.31",
      "pnl": "-10.44"
    }
  ]
}

```

### Holdings Example

```python
response = client.holdings()
print(response)
```

Holdings Response

```json
{
  "status": "success",
  "data": {
    "holdings": [
      {
        "symbol": "RELIANCE",
        "exchange": "NSE",
        "product": "CNC",
        "quantity": 1,
        "pnl": -149.0,
        "pnlpercent": -11.1
      },
      {
        "symbol": "TATASTEEL",
        "exchange": "NSE",
        "product": "CNC",
        "quantity": 1,
        "pnl": -15.0,
        "pnlpercent": -10.41
      },
      {
        "symbol": "CANBK",
        "exchange": "NSE",
        "product": "CNC",
        "quantity": 5,
        "pnl": -69.0,
        "pnlpercent": -13.43
      }
    ],
    "statistics": {
      "totalholdingvalue": 1768.0,
      "totalinvvalue": 2001.0,
      "totalprofitandloss": -233.15,
      "totalpnlpercentage": -11.65
    }
  }
}

```

### Holidays Example

```python
response = client.holidays(year=2026)
print(response)
```

#### Holidays Response

```json
{'data': [
    {'closed_exchanges': ['NSE', 'BSE', 'NFO', 'BFO', 'CDS', 'BCD', 'MCX'
      ], 'date': '2026-01-26', 'description': 'Republic Day', 'holiday_type': 'TRADING_HOLIDAY', 'open_exchanges': []
    },
    {'closed_exchanges': [], 'date': '2026-02-19', 'description': 'Chhatrapati Shivaji Maharaj Jayanti', 'holiday_type': 'SETTLEMENT_HOLIDAY', 'open_exchanges': []
    },
    {'closed_exchanges': ['NSE', 'BSE', 'NFO', 'BFO', 'CDS', 'BCD'
      ], 'date': '2026-03-10', 'description': 'Holi', 'holiday_type': 'TRADING_HOLIDAY', 'open_exchanges': [
        {'end_time': 1741677900000, 'exchange': 'MCX', 'start_time': 1741624200000
        }
      ]
    },
    {'closed_exchanges': ['NSE', 'BSE', 'NFO', 'BFO', 'CDS', 'BCD'
      ], 'date': '2026-03-20', 'description': 'Id-Ul-Fitr (Ramadan)', 'holiday_type': 'TRADING_HOLIDAY', 'open_exchanges': [
        {'end_time': 1742541900000, 'exchange': 'MCX', 'start_time': 1742488200000
        }
      ]
    },
    {'closed_exchanges': ['NSE', 'BSE', 'NFO', 'BFO', 'CDS', 'BCD'
      ], 'date': '2026-03-25', 'description': 'Holi (Dhuleti)', 'holiday_type': 'TRADING_HOLIDAY', 'open_exchanges': [
        {'end_time': 1742973900000, 'exchange': 'MCX', 'start_time': 1742920200000
        }
      ]
    }
```

### Timings Example

```python
response = client.timings(date="2025-12-19")
print(response)
```

#### Timings Response

```json
{'data': [
    {'end_time': 1766138400000, 'exchange': 'NSE', 'start_time': 1766115900000
    },
    {'end_time': 1766138400000, 'exchange': 'BSE', 'start_time': 1766115900000
    },
    {'end_time': 1766138400000, 'exchange': 'NFO', 'start_time': 1766115900000
    },
    {'end_time': 1766138400000, 'exchange': 'BFO', 'start_time': 1766115900000
    },
    {'end_time': 1766168700000, 'exchange': 'MCX', 'start_time': 1766115000000
    },
    {'end_time': 1766143800000, 'exchange': 'BCD', 'start_time': 1766115000000
    },
    {'end_time': 1766143800000, 'exchange': 'CDS', 'start_time': 1766115000000
    }
  ], 'status': 'success'
}
```

### Analyzer Status Example

```python
response  = client.analyzerstatus()
print(response)
```

Analyzer Status Response

```json
{'data': {'analyze_mode': True, 'mode': 'analyze', 'total_logs': 2},
 'status': 'success'}
```

### Analyzer Toggle Example

```python
# Switch to analyze mode (simulated responses)
response = client.analyzertoggle(mode=True)
print(response)
```

Analyzer Toggle Response

```
{'data': {'analyze_mode': True,
  'message': 'Analyzer mode switched to analyze',
  'mode': 'analyze',
  'total_logs': 2},
 'status': 'success'}
```

### Strategy Module

OpenAlgo's `/strategy` module runs multi-leg options strategies with end-to-end risk
management, plus a signal-driven mode for TradingView alerts. Two surfaces reach it,
and they take different credentials:

| Surface | Credential | Use for |
|---------|-----------|---------|
| `api(api_key=...)` | Your OpenAlgo API key | Lifecycle and reads: list, status, start, stop, close_all, close_leg, runs, orders, events |
| `Strategy(...)` | The strategy's `oaws_` webhook token | The public webhook at `/strategy/webhook/<token>`, which is what TradingView posts to |

Building a strategy stays in the browser wizard at `/strategy`. The API-key surface is
lifecycle plus reads only: nothing on it can create a strategy, edit its
configuration, enable live trading, rotate a webhook token, or delete anything.

Two strategy kinds, and each refuses the other's vocabulary:

- **batch** - a multi-leg spread entered and exited as a unit. `start` / `stop`.
- **signal** - one alert moves one leg. `long_entry` / `long_exit` / `short_entry` /
  `short_exit`. There is no start and no mode: the first signal after the platform
  session boundary opens the run.

Four rules worth knowing before you call anything:

1. **`mode` on start is required and is never defaulted**, in the SDK or on the
   server. It is a keyword argument with no default, so omitting it is a `TypeError`
   rather than a live order.
2. **Live is opt-in per strategy.** A strategy is created sandbox-only, and
   `mode="live"` is refused with a 409 until the operator enables live trading on the
   strategy page.
3. **An accepted stop is not proof of flatness.** Read `stop_pending` and the per-leg
   outcomes; never infer flatness from the HTTP status.
4. **A strategy that is not yours answers 404**, identical to one that does not exist,
   so the id space cannot be probed.

### StrategyList Example

```python
response = client.strategylist()
print(response)

# Optional filters. An out-of-vocabulary status is a 400, not an empty list.
client.strategylist(status="running")
client.strategylist(q="NIFTY")
```

StrategyList Response:

```json
{
  "status": "success",
  "data": [
    {
      "id": 7,
      "name": "NIFTY Short Straddle",
      "strategy_kind": "batch",
      "direction": "both",
      "underlying": "NIFTY",
      "underlying_exchange": "NSE_INDEX",
      "strategy_type": "intraday",
      "entry_time": "09:20",
      "exit_time": "15:10",
      "product": "NRML",
      "pricetype": "MARKET",
      "overall_sl_mtm": -5000.0,
      "overall_target_mtm": 8000.0,
      "live_enabled": false,
      "status": "running",
      "current_run_id": 42,
      "last_finalized_run": {"id": 41, "pnl_realized": 1250.0, "stopped_at": "2026-08-29T09:40:11.482913+00:00"}
    }
  ]
}
```

The list form omits `legs`; call `strategystatus` for one strategy's legs. For a
stopped strategy, `last_finalized_run.pnl_realized` is the durable final P&L.

### StrategyStatus Example

```python
response = client.strategystatus(strategy_id=7)
print(response)
```

StrategyStatus Response:

```json
{
  "status": "success",
  "data": {
    "id": 7,
    "name": "NIFTY Short Straddle",
    "status": "running",
    "current_run_id": 42,
    "legs": [
      {"id": 1, "segment": "options", "position": "S", "lots": 1, "option_type": "CE",
       "strike_mode": "atm", "atm_offset": "ATM", "expiry": "weekly",
       "sl_pts": 30, "target_pts": 60, "trail": {"x": 10, "y": 5}}
    ]
  },
  "run": {
    "id": 42,
    "mode": "sandbox",
    "broker": "sandbox",
    "started_at": "2026-08-30T03:50:11.402118+00:00",
    "stopped_at": null,
    "stop_reason": null,
    "stop_requested_at": null,
    "stop_requested_reason": null,
    "pnl_realized": 0.0,
    "pnl_peak": 0.0,
    "pnl_trough": 0.0,
    "trigger_source": "manual",
    "resolved_expiries": {"1": "04-SEP-26", "2": "04-SEP-26"}
  }
}
```

`run` is `null` whenever the strategy has no current run, which is the normal state of
a stopped strategy. Prefer it over the strategy's own `status` when you need to know
whether anything is actually open. A populated `stop_requested_reason` means a stop is
durable but not yet confirmed flat: the run is still current and still managed.

### StrategyStart Example

Starts a **batch** strategy: every leg's entry order is placed.

```python
response = client.strategystart(strategy_id=7, mode="sandbox")
print(response)

# Partial success is a 200. Check each leg rather than assuming they all
# reached the market.
for leg in response.get("legs", []):
    if not leg["ok"]:
        print(f"leg {leg['leg_id']} rejected: {leg['error']}")
```

StrategyStart Response:

```json
{
  "status": "success",
  "run_id": 42,
  "mode": "sandbox",
  "legs": [
    {"leg_id": 1, "ok": true, "acknowledged": true,
     "symbol": "NIFTY04SEP2624500CE", "broker_order_id": "26083004118201", "error": null},
    {"leg_id": 2, "ok": true, "acknowledged": true,
     "symbol": "NIFTY04SEP2624500PE", "broker_order_id": "26083004118244", "error": null}
  ]
}
```

`ok: true` with `acknowledged: false` is a real broker order whose id could not be
written back, not a rejection - it reconciles itself. A second start against a running
strategy answers 409, so two triggers firing at once cannot both place a full set of
entries.

### StrategyStop Example

Exits every owned position at market.

```python
response = client.strategystop(strategy_id=7)
print(response)
```

StrategyStop Response:

```json
{
  "status": "success",
  "run_id": 42,
  "stop_pending": true,
  "exits": [
    {"leg_id": 1, "ok": true, "position_ref": "969bc536b1c14d15992f730c2c136d7a",
     "exit_owner": "live", "error": null}
  ]
}
```

`stop_pending: true` means the request is durable and its exits were accepted, but the
run stays open, subscribed and managed until fills prove every position is flat. A 409
can also carry `stop_pending: true` when an unfilled entry or a refused exit still
needs management - retry the stop in that case.

### StrategyCloseAll Example

Same stop mechanics as `strategystop`, different audit intent: a `close_all_manual`
event is written first, which proves an operator asked for a flatten.

```python
response = client.strategycloseall(strategy_id=7)
print(response)
```

### StrategyCloseLeg Example

Exits one leg at market; the run continues with the rest. `leg_id` is the id the
wizard assigned within the strategy, the same value that appears in `legs[].id` on
`strategystatus`. It is not an order id.

```python
response = client.strategycloseleg(strategy_id=7, leg_id=2)
print(response)
```

StrategyCloseLeg Response:

```json
{
  "status": "success",
  "run_id": 42,
  "leg_id": 2,
  "run_stopped": false,
  "exits": [
    {"leg_id": 2, "ok": true, "position_ref": "80bb5fc9333f4922a582229f06a0fe45",
     "exit_owner": "live", "error": null}
  ]
}
```

`run_stopped` reports only what this call could prove. A live broker normally
acknowledges before its fill, so even the last accepted exit returns `false` and the
fill finalises the run later. A `leg_id` that names no open leg is a 409, not a 404.

### StrategyRuns Example

Every activation of a strategy, newest first.

```python
response = client.strategyruns(strategy_id=7, limit=10)
print(response)
```

StrategyRuns Response:

```json
{
  "status": "success",
  "data": [
    {
      "id": 42,
      "strategy_id": 7,
      "mode": "sandbox",
      "broker": "sandbox",
      "started_at": "2026-08-30T03:50:11.402118+00:00",
      "stopped_at": "2026-08-30T09:40:02.771905+00:00",
      "stop_reason": "eod",
      "pnl_realized": 3140.5,
      "pnl_peak": 4880.0,
      "pnl_trough": -1220.25,
      "trigger_source": "manual",
      "resolved_expiries": {"1": "04-SEP-26", "2": "04-SEP-26"}
    }
  ]
}
```

`limit` is 1 to 500 and is bounded rather than clamped: a value outside the range is a
400, so you learn it was refused. An overall threshold triggers an exit, it does not
promise the result - market exits fill at the available bid/ask, so `pnl_realized` can
differ from the threshold that caused the stop.

### StrategyOrders Example

Every order the engine placed, oldest first, so an entry always precedes its exit.

```python
response = client.strategyorders(strategy_id=7)

# Narrow a long history to one run. A run belonging to another strategy matches
# nothing rather than leaking its orders.
response = client.strategyorders(strategy_id=7, run_id=42)
print(response)
```

StrategyOrders Response:

```json
{
  "status": "success",
  "data": [
    {
      "id": 318,
      "run_id": 42,
      "leg_id": 1,
      "kind": "entry",
      "position_ref": "969bc536b1c14d15992f730c2c136d7a",
      "broker_order_id": "26083004118201",
      "symbol": "NIFTY04SEP2624500CE",
      "exchange": "NFO",
      "action": "SELL",
      "qty": 65,
      "product": "NRML",
      "pricetype": "MARKET",
      "price": 0.0,
      "status": "complete",
      "placed_at": "2026-08-30T03:50:11.610224+00:00",
      "filled_at": "2026-08-30T03:50:12.004881+00:00",
      "avg_fill_price": 142.35,
      "filled_qty": 65,
      "reject_reason": null
    }
  ]
}
```

A row is written **before** the broker answers, so an order can appear with
`status: "pending"` and a null `broker_order_id`. That is deliberate: an order that
reached the broker but was never recorded would be invisible to crash recovery.

### StrategyEvents Example

The risk-event audit trail, newest first. The trail is append-only.

```python
response = client.strategyevents(strategy_id=7, limit=100)

# Filters. An out-of-vocabulary kind or severity is a 400, not an empty list.
client.strategyevents(strategy_id=7, run_id=42)
client.strategyevents(strategy_id=7, severity="critical")
client.strategyevents(strategy_id=7, kind="run_stop_failed")
```

StrategyEvents Response:

```json
{
  "status": "success",
  "data": [
    {
      "id": 2041,
      "run_id": 42,
      "strategy_id": 7,
      "ts": "2026-08-30T06:21:40.104112+00:00",
      "kind": "leg_sl_hit",
      "severity": "warn",
      "leg_id": 1,
      "message": "stop loss hit: last price 172.8 is at or above the stop 172.35 on a short position",
      "payload": null
    }
  ]
}
```

Events an operator should not ignore:

| Kind | Severity | Meaning |
|------|----------|---------|
| `run_stop_requested` | info | The stop is durable and new signal entries are gated. Not proof the broker is flat |
| `run_stop_failed` | critical | The broker refused a stop's exits and the run is **still holding** those positions |
| `order_ack_unrecorded` | critical | The broker accepted an order but its acknowledgement could not be written; it reconciles itself |
| `leg_expiry_fallback` | warn | The chain did not list the expiry rank the leg asked for, so a nearer one was used |
| `flip_outgoing_exit_rejected` | critical | The outgoing side of a signal flip is still held |

### Strategy Webhook Example

The public webhook is what TradingView and other alert senders post to. It is not
under `/api/v1` and takes no API key: the `oaws_` token in the URL is the whole
credential. It is shown exactly once, in the browser, when the strategy is created or
its token is rotated - no endpoint returns it. Treat it as a password.

```python
from openalgo import Strategy

strategy = Strategy(
    host_url="http://127.0.0.1:5000",
    webhook_token="oaws_your_webhook_token_here"
)

# Batch strategy: mode is required on start and never defaulted
print(strategy.start("sandbox"))
print(strategy.stop())
```

Webhook Start Response:

```json
{
  "status": "success",
  "result": "ok",
  "message": "Strategy start accepted",
  "strategy_id": 7,
  "run_id": 42
}
```

```python
# Signal strategy: one alert moves one leg. Name the leg by id, or by symbol
# and exchange. leg_id wins when both are given.
strategy.long_entry(leg_id=1)
strategy.long_exit(leg_id=1)
strategy.short_entry(symbol="RELIANCE", exchange="NSE")
strategy.short_exit(symbol="RELIANCE", exchange="NSE")
```

Every documented outcome is **returned, not raised**, because the `result` label is
the contract:

```python
response = strategy.start("sandbox")
result = response.get("result")

if result == "ok":
    print(f"accepted, run {response['run_id']}")
elif result == "rejected_dedupe":
    print("duplicate delivery within 60s, already handled")   # HTTP 200
elif result == "rejected_cooling_off":
    print("stopped within the last 30s, try again shortly")   # HTTP 409
elif result == "rejected_live_disabled":
    print("enable live trading on the strategy page first")   # HTTP 403
```

A signal that does nothing is a **success with a note**, not a failure:
`Signal accepted (already_long)`. The notes are `already_long`, `already_short`,
`no_matching_position`, `outside_entry_window` and `outside_trading_window`. Reporting
a no-op as a failure invites a retry, and a retry on an order path is how one alert
becomes two positions. Being *refused* is different: a signal blocked by the
strategy's direction, or naming a leg that does not exist, answers
`rejected_invalid_action` with the engine's own message.

### WebSocket connection, cache and field behavior

In SDK 2.0.5, `api(..., auto_reconnect=True)` is the default. After a drop the SDK reconnects with backoff, authenticates and replays desired market-data and order subscriptions. Explicit `disconnect()` stops that reconnect loop. The server itself does not restore sessions or replay missed ticks. Set `ws_url="wss://<domain>/ws"` explicitly for standard HTTPS installations; the SDK's default URL construction uses `ws://<host>:<ws_port>`.

`connect()` returns a boolean for connection/authentication, and `subscribe_ltp()`, `subscribe_quote()`, `subscribe_depth()` and `subscribe_orders()` return whether the request was sent. A sent request is not confirmation that every symbol was accepted or that fresh data arrived.

Callbacks receive an envelope with `symbol`, `exchange`, numeric `mode` and a nested `data` object. The pinned SDK normalizes this data rather than forwarding all raw fields:

- Quote callbacks/cache include a fixed field set, defaulting absent OHLC/volume/change fields to zero. A zero here may mean unavailable upstream, not a measured market value. Raw WebSocket frames can omit those fields.
- Depth callbacks/cache retain `ltp`, `timestamp` and `depth`; extra OHLC, OI or total buy/sell quantity fields on the raw server frame are not retained. Use a raw WebSocket client when those extra fields are needed.
- `get_ltp(exchange=None, symbol=None)`, `get_quotes(...)`, and `get_depth(...)` read SDK memory; they do not issue REST requests or create subscriptions. Results nest under `ltp`, `quote` and `depth`, then exchange and symbol. `client.quotes(...)` and `client.depth(...)` are separate REST snapshot methods.

For example, after subscribing and receiving a tick:

```python
quotes = client.get_quotes(exchange="NSE", symbol="RELIANCE")
latest = quotes.get("quote", {}).get("NSE", {}).get("RELIANCE")
```

Keep callbacks brief, check timestamp/freshness, and handle empty caches. See the [wire protocol](websockets-format.md) for the raw format and broker-dependent field availability.

### Account-level order updates

```python
def on_order_update(message):
    print(message.get("orderid"), message.get("order_status"))

client.connect()
client.subscribe_orders(on_order_update=on_order_update)
# Process events while your application runs, then release the subscription.
updates = client.get_orders()  # {"orders": [...]}, most recent first, capped
client.unsubscribe_orders()
client.disconnect()
```

No symbol list is required. These are account-level events, with `mode="live"` or `"analyze"`; deduplicate repeated broker/postback events and reconcile executions with the broker books. See [order-update streaming](../api/websocket-streaming/order-updates.md).

### LTP Data (Streaming Websocket)

```python
from openalgo import api
import time

# Initialize OpenAlgo client
client = api(
    api_key="your_api_key",                  # Replace with your actual OpenAlgo API key
    host="http://127.0.0.1:5000",            # REST API host
    ws_url="ws://127.0.0.1:8765"             # WebSocket host
)

# Define instruments to subscribe for LTP
instruments = [
    {"exchange": "NSE", "symbol": "RELIANCE"},
    {"exchange": "NSE", "symbol": "INFY"}
]

# Callback function for LTP updates
def on_ltp(data):
    print("LTP Update Received:")
    print(data)

# Connect and subscribe
client.connect()
client.subscribe_ltp(instruments, on_data_received=on_ltp)

# Run for a few seconds to receive data
try:
    time.sleep(10)
finally:
    client.unsubscribe_ltp(instruments)
    client.disconnect()

```

### Quotes (Streaming Websocket)

```python
from openalgo import api
import time

# Initialize OpenAlgo client
client = api(
    api_key="your_api_key",                  # Replace with your actual OpenAlgo API key
    host="http://127.0.0.1:5000",            # REST API host
    ws_url="ws://127.0.0.1:8765"             # WebSocket host
)

# Instruments list
instruments = [
    {"exchange": "NSE", "symbol": "RELIANCE"},
    {"exchange": "NSE", "symbol": "INFY"}
]

# Callback for Quote updates
def on_quote(data):
    print("Quote Update Received:")
    print(data)

# Connect and subscribe to quote stream
client.connect()
client.subscribe_quote(instruments, on_data_received=on_quote)

# Keep the script running to receive data
try:
    time.sleep(10)
finally:
    client.unsubscribe_quote(instruments)
    client.disconnect()

```

### Depth (Streaming Websocket)

```python
from openalgo import api
import time

# Initialize OpenAlgo client
client = api(
    api_key="your_api_key",                  # Replace with your actual OpenAlgo API key
    host="http://127.0.0.1:5000",            # REST API host
    ws_url="ws://127.0.0.1:8765"             # WebSocket host
)

# Instruments list for depth
instruments = [
    {"exchange": "NSE", "symbol": "RELIANCE"},
    {"exchange": "NSE", "symbol": "INFY"}
]

# Callback for market depth updates
def on_depth(data):
    print("Market Depth Update Received:")
    print(data)

# Connect and subscribe to depth stream
client.connect()
client.subscribe_depth(instruments, on_data_received=on_depth)

# Run for a few seconds to collect data
try:
    time.sleep(10)
finally:
    client.unsubscribe_depth(instruments)
    client.disconnect()

```


---

# Agent Instructions: Querying This Documentation

If you need additional information that is not directly available in this page, you can query the documentation dynamically by asking a question.

Perform an HTTP GET request on the current page URL with the `ask` query parameter:

```
GET https://docs.openalgo.in/trading-platform/python.md?ask=<question>
```

The question should be specific, self-contained, and written in natural language.
The response will contain a direct answer to the question and relevant excerpts and sources from the documentation.

Use this mechanism when the answer is not explicitly present in the current page, you need clarification or additional context, or you want to retrieve related documentation sections.
