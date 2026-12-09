# Rate limiting — pick the strategy that matches the broker's limit shape

Getting this wrong fails in both directions: too loose and you get HTTP 429s
mid-option-chain; too tight and you serialize parallel work into something
unusably slow. Three plugins solve it three different ways, and each is the
right answer to a *different* limit shape. Read the broker's published limits
first, then pick.

## Three invariants that hold regardless of strategy

**1. Rate-limit state MUST be module-level, never on `self`.**

This is the non-obvious one, and it was a real production bug. Services create
a **fresh `BrokerData(auth_token)` per request** (see
`services/option_chain_service.py`, `services/oi_tracker_service.py`, ...), so
any pacing state kept on the instance is reset away on every call and paces
nothing at all against concurrent requests. That was the root cause of
option-chain and depth bursts blowing through Fyers' real 10 req/sec cap and
getting 429'd, despite "having a rate limiter".

Put the lock and the timestamps at module scope so every importer shares them.

**2. Reserve the slot inside the lock; sleep outside it.**

All three implementations do this:

```python
with _lock:
    ...compute sleep_time...
    _last_call_time = now + sleep_time     # reserve the slot NOW
if sleep_time > 0:
    time.sleep(sleep_time)                 # sleep outside the lock
```

Reserving inside the lock stops concurrent green threads from all computing the
same slot. Sleeping outside it stops waiters blocking each other — sleep inside
the lock and you have serialized everything.

**3. Pace below the documented cap.** Every plugin leaves headroom for clock
jitter and for other modules sharing the same quota: fyers paces at 8/s against
10/s, flattrade's data calls at 9/s and 110/min against the 10/s and 120/min
its servers actually enforce.

## Strategy A — single global quota (fyers)

Fyers enforces **one cap per API key across every REST endpoint** — orders,
data, quotes, depth, history, funds all draw on the same 10 req/sec, 200/min,
100000/day. There is nothing to split by category, so one process-wide pacer
covers everything.

`broker/fyers/api/rate_limiter.py`:

```python
_lock = threading.Lock()
_last_call_time = 0.0
MIN_INTERVAL = 0.125          # ~8 req/s against a documented 10 req/s
MAX_RETRIES  = 3
BASE_BACKOFF = 1.0            # 1, 2, 4 when no Retry-After header
```

Every call site invokes `apply_rate_limit()` before the request.

## Strategy B — independent per-category quotas (dhan)

Dhan publishes **different limits per endpoint class** — charts at 5 req/sec,
marketfeed (quotes) at 1 req/sec. A single pacer would either throttle history
to the quote limit or blow the quote limit. So the state is a dict keyed by
category, and the category is derived from the endpoint prefix:

```python
_last_api_call_time = {"data": 0.0, "quote": 0.0}
DHAN_DATA_INTERVAL  = 0.2     # 5 req/s  -> /v2/charts/*
DHAN_QUOTE_INTERVAL = 1.1     # 1 req/s  -> /v2/marketfeed/*

category = "quote" if endpoint.startswith("/v2/marketfeed") else "data"
```

Note the 5x asymmetry. Whenever a broker publishes a table with separate
order/data/quote columns, this is the shape you need.

## Strategy C — dual rolling windows, burst-friendly (flattrade)

Flattrade enforces **two simultaneous limits, per second AND per minute**, and
separately for orders. A fixed inter-request gap cannot satisfy both without
being badly pessimistic.

The original implementation used a flat 0.55s gap — the most conservative
reading of the per-minute cap (~1.8/sec, no bursting). The measured cost, from
the fix's own notes (issue #1663): **45 history symbols took ~25 seconds
regardless of worker count**, while the same code path on Shoonya took ~2s.

`broker/flattrade/api/rate_limit.py` has a `SlidingWindowLimiter` class:
a `deque` of reserved call timestamps, reserving the earliest slot that
satisfies *both* rolling windows, and two module-level instances:

```python
DATA_LIMITER = SlidingWindowLimiter(
    "data",
    max_per_second=_env_int("FLATTRADE_MAX_PER_SECOND", 9, ceiling=40),
    max_per_minute=_env_int("FLATTRADE_MAX_PER_MINUTE", 110, ceiling=200),
)
ORDER_LIMITER = SlidingWindowLimiter(
    "order",
    max_per_second=_env_int("FLATTRADE_ORDER_MAX_PER_SECOND", 9, ceiling=10),
    max_per_minute=_env_int("FLATTRADE_ORDER_MAX_PER_MINUTE", 38, ceiling=40),
    kind="order",
)
```

On each reservation it purges entries older than 60s (they can no longer
constrain any future slot), then takes the latest of the per-second and
per-minute constraints. This **permits bursting** up to the per-second cap
while still honouring the per-minute budget, which is exactly what parallel
history fetches need.

Three more lessons are in that file:

- **Default to what the broker enforces, not what it publishes.** Flattrade's
  docs say 40/s and 200/min for data, but a live account was refused at 10/s
  and 120/min (the rejection text named the limit), the same shape TradeSmart
  publishes on the same Noren backend. Defaulting to 38/190 made every restart
  pay a burst of refused quotes. The defaults sit just under the observed
  limits; the env variables raise them for an account on a higher tier, up to
  the published ceilings.
- **Orders get their own window** (10/s and 40/min published, paced at 9/38),
  so a quote burst cannot starve an order.
- **Learn from the refusal.** `note_rate_limit_rejection` reads the "exceeds
  Limit N" text and lowers that limiter's cap for the rest of the process; the
  clamp only ever ratchets down.

Use this whenever the broker states two windows. Do not collapse them into the
lower average.

## Reactive handling — always add it, whatever the strategy

Proactive pacing is an estimate; the broker's clock is the truth. Fyers pairs
its pacer with a 429 handler that prefers the server's own guidance:

```python
except httpx.HTTPStatusError as e:
    if e.response.status_code == 429 and _retry_count < MAX_RETRIES:
        delay = retry_delay_from_headers(e.response.headers, _retry_count)
        time.sleep(delay)
        return get_api_response(endpoint, auth, method, payload, _retry_count + 1)
```

`retry_delay_from_headers` reads the standard `Retry-After` header (both
casings) and falls back to exponential backoff when the broker does not send
one — which is common, since most Indian broker docs do not specify a
rate-limit response shape. `broker/iiflcapital/api/rate_limiter.py` carries the
same helper with a docstring recording exactly which doc pages were checked
before concluding the header was undocumented. Copy that habit.

Brokers signal rate limiting inconsistently: a 429, a 200 with an error body,
or a broker-specific code (Dhan's error 805). An `is_rate_limited(status_code,
message)` helper that checks both is worth having, for reads.

**Retry reads only.** Never resend an order write (place, modify, cancel) on a
429, a broker throttle code, a "try after some time" message or a dropped
connection: none of them proves the order did not land. Answer once, saying it
was not confirmed or resent and to check the order book. IIFL's message
fallback matched its generic EC003 error, so one order could go out four times;
Definedge and Rupeezy follow the same rule. Cap a server-sent `Retry-After`
(`utils.broker_backpressure.cap_server_delay`).

## Under gthread the pacer refuses instead of sleeping

Under gthread a sleeping pacer holds one of 64 request threads. Before booking
a slot, call `utils.broker_backpressure.check_queue_wait(wait, kind)`
(`"order"` for writes): it raises `BrokerBusyError` when the wait is too long,
and books nothing. That refusal must reach the caller as busy (429) through
every generic `except`, never as an empty book, a flat position or zero quotes.
Under eventlet and on the dev server the pacer sleeps as before. See Step 5b in
`SKILL.md`.

## Where the limiter must be applied

Eleven plugins have a dedicated `api/rate_limiter.py` (aliceblue, definedge,
deltaexchange, fyers, groww, iiflcapital, indmoney, rupeezy, sahi, tradesmart,
upstox), flattrade has `api/rate_limit.py`, and dhan keeps it inline.
Either is fine — what matters is that **every** call path goes through it,
including `api/order_api.py` and `api/funds.py` when the broker uses a single
global quota. A limiter that only guards `data.py` does not help when order
calls share the same budget.

## Checklist

- [ ] Broker's published limits read; shape identified (global / per-category / dual-window)
- [ ] State is module-level, not on `BrokerData` (services create a new instance per call)
- [ ] Slot reserved inside the lock, sleep outside it
- [ ] Paced below the documented cap for headroom
- [ ] Applied to every call path sharing the quota, not just `data.py`
- [ ] 429 on a read handled reactively with `Retry-After` when present, exponential backoff otherwise
- [ ] Order writes never retried on a 429, a throttle reply or a dropped connection
- [ ] Under gthread: `check_queue_wait` before booking a slot; `BrokerBusyError` passes through every handler as busy
- [ ] Broker-specific rate-limit codes recognised (e.g. an error body returned with HTTP 200)
- [ ] Verified with a realistic burst — a full option chain, or 45 parallel history fetches — not a single call
