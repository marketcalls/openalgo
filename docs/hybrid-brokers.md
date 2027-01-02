# Separate market data and execution brokers

Use two independent OpenAlgo installations on one trusted machine. For example,
sign in to Kotak on the execution instance and Dhan on the data instance.
Each keeps its own credentials, login, callback and master contracts. The
execution instance's normal broker selector still chooses the account that
handles orders, fills, positions, funds and margins. Existing strategies and
charts continue to use the execution instance's API key and endpoints.

## Setup

1. Run the same version of OpenAlgo in two separate directories. Give each
   its own environment, database files, application secrets, broker credentials
   and callback registration. Bind both to loopback. Keep the default ports on
   the execution instance. Example overrides on the data instance:

   ```dotenv
   FLASK_PORT=5001
   HOST_SERVER=http://127.0.0.1:5001
   WEBSOCKET_PORT=8766
   WEBSOCKET_URL=ws://127.0.0.1:8766
   ZMQ_PORT=5556
   SESSION_COOKIE_NAME=data_session
   CSRF_COOKIE_NAME=data_csrf
   ```

   Use the data instance's callback URL with its broker. Separate browser
   profiles also prevent collisions in local storage. Leave all MARKET_DATA_*
   settings unset on this instance. Sign in and refresh both contract masters.

2. Put the data instance's OpenAlgo API key alone in a private file outside
   both checkouts. Restrict it to the execution service account. The bridge
   calls only market data endpoints, but the key itself is a normal OpenAlgo
   key with broader permissions. Keep the data account in Analyze mode and
   use a data-only broker entitlement where available. Only use this setup
   on a trusted single-user host with both services under your control.
   Loopback traffic is unencrypted. Do not share feeds across users.

3. On the execution instance, set all four values in its environment and
   restart the app and WebSocket proxy. Use the broker plugin name from the
   data installation and an absolute key file path.

   ```dotenv
   MARKET_DATA_BROKER=dhan
   MARKET_DATA_HTTP_PORT=5001
   MARKET_DATA_WS_PORT=8766
   MARKET_DATA_KEY_FILE=/run/secrets/openalgo-data-key
   ```

4. With execution still in Analyze mode, compare quotes and one-minute history
   for a contract present on both instances and check that its chart receives
   ticks. Check the execution account separately. No order is needed.
   Remove all four settings and restart to restore single-broker operation.

## Behavior and limits

- The setting applies to the entire execution installation. There is no hot
  switching or automatic failover. After changing a login or rotating the
  data key, restart the execution proxy and reconnect clients.
- Quotes, multiquotes, five-level depth, supported intervals, broker history
  (including intraday candles), ticker history and live LTP/Quote/Depth use
  the data installation. Explicit Historify database reads stay local.
- The bridge passes OpenAlgo exchange and symbol names. Each installation
  resolves its own broker tokens. Check expiry, strike and lot conventions
  before using a contract. There is no fuzzy matching or token translation.
- Both sessions must be valid. Missing contracts, mismatched provider names,
  invalid settings and outages can prevent data from loading. A data outage
  does **not** disable execution. Pause automated strategies that depend on
  fresh prices. Both instances' rate limits apply.
- Broker-specific order internals, account valuations and private order
  streams stay with the execution broker. The bridge does not forward account
  events or alter permissions. Confirm your data subscription allows this use.
