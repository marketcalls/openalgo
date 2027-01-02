# CoinDCX Futures protected entry

`POST /api/v1/placeorder/protected` takes a market signal and attaches CoinDCX
full-position take-profit and stop-loss market triggers to its actual fill.
Use the account API key in Live and Auto mode. This route refuses Sandbox,
Semi-Auto, device tokens, spot and other brokers. It does not change `/placeorder`.

**Entry and protection are separate broker calls.** A fill can remain unprotected
during latency, rejection, outage or a process crash. The caller must monitor
the response, reconcile after reconnecting and have a manual intervention plan.
Do not use this endpoint if the entry must be atomic with its exits.

## Request

Illustrative signal only. The prices below are synthetic. Never reuse this ID for
a different signal. Persist the signal and its ID before submitting it.

```json
{
  "operation": "submit",
  "request_id": "demo-42",
  "apikey": "<OpenAlgo API key>",
  "strategy": "NinjaTrader",
  "symbol": "XAUUSDFUT",
  "exchange": "CRYPTO",
  "product": "NRML",
  "pricetype": "MARKET",
  "action": "BUY",
  "quantity": 0.01,
  "stop_loss": 90,
  "take_profit": 110
}
```

All fields are required. Use a unique ID of 1–64 ASCII letters, digits,
underscores or hyphens. The two triggers are absolute, tick-aligned prices.
For BUY the stop must be below and target above the reference price.
For SELL reverse the inequalities. The server checks the last price before
entry and the average fill before attaching protection. Execution can slip.

Dedicate the USDT perpetual pair to this workflow. Begin flat with no working
orders. Do not trade the pair concurrently from another app, manual order,
strategy or API key. CoinDCX applies the triggers to the **whole position**.
An OpenAlgo journal in the main database reserves a signal and pair across
workers. It cannot lock other clients at the exchange.

## Client lifecycle

1. Submit once. Save the returned order ID when available. An entry acknowledgement
   alone never means protection succeeded.
2. For further calls send the same JSON with only `operation` changed to
   `reconcile`. This cannot enter a new trade. It can attach the pair on a
   confirmed fill, cancel a partial entry remainder or cancel a surviving
   sibling after a confirmed exit. Use it after a restart or dropped response.
3. On HTTP 202, keep reconciling with backoff within broker rate limits.
   Protection is unconfirmed. Alert immediately if the position is exposed.
4. On HTTP 200 with `state: protected`, both native exits and active triggers
   were observed. Continue reconciling through exit, including after reconnects.
   There is no background polling worker. Broker-side triggers survive a client
   disconnect, but further OpenAlgo reconciliation requires another call.
5. Only HTTP 200 with `state: flat` confirms the workflow ended with zero
   exposure and no working orders or triggers. A replay returns the recorded
   outcome for that signal. Use a new ID for a new signal.

Example confirmed response

```json
{
  "status": "success",
  "state": "protected",
  "orderid": "entry-id",
  "filled_quantity": "0.004",
  "average_price": "100",
  "exits": {"stop_loss": "stop-id", "take_profit": "target-id"}
}
```

Fill quantity excludes remaining and cancelled units. On a partial fill the
server requests native protection and cancels any working entry remainder.
No independent opposite-side order is sent. The [CoinDCX API](https://docs.coindcx.com/)
uses `positions/create_tpsl` with a position ID and two market triggers.
There is no separate reduce-only flag in this request. OpenAlgo checks for a
remaining untriggered sibling once an exit fills and the position is flat.
This is not a guarantee of atomic OCO execution.

## Errors and recovery

Treat any timeout, partial acceptance or error as requiring inspection in
CoinDCX. Do not send a replacement entry or fall back to ordinary placeorder.
HTTP 400 means invalid input, 403 means denied, 404 means an unknown signal
on reconciliation and 409 means a conflict, refusal or unconfirmed protection.
HTTP 502 or 503 may mean an unknown write outcome. Reconcile the original ID.
If CoinDCX never returned an entry ID, the server cannot safely infer ownership
from a position alone. The journal keeps the pair reserved for manual review.
Do not clear the journal or rotate credentials to bypass a reservation.
