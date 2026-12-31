# Which shared helper for which shape

Every helper below is correct under eventlet (the default), gthread and the dev
server, and costs nothing extra under eventlet. Read the module docstring of the
one you pick: it states the rules its callers must keep.

| Shape in your code | Helper | Not this |
| --- | --- | --- |
| Which worker is running | `utils.runtime.gthread_active()`, `is_monkey_patched()`, `worker_class()` | `"eventlet" in sys.modules`, importing eventlet to ask |
| A lock, event or queue a real OS thread also touches | `utils.real_threading.Lock`, `RLock`, `Event`, `Condition`, `Queue` | `threading.Lock()` shared with the websocket loop, the Telegram bot or an engine thread |
| Waiting for an event or a thread from a greenlet | `real_threading.wait_for(event, timeout)`, `real_threading.join(thread, timeout)` | `event.wait()` or `thread.join()` on a real primitive (stops the hub) |
| Calling service code from a real thread | `real_threading.run_on_hub(fn, *args, timeout=...)`, `submit_to_hub(fn, ...)`; `extensions.emit_from_any_thread` for Socket.IO | calling it inline, or `run_coroutine_threadsafe(...).result()` |
| A module-level client, pool or executor built on first use | `utils.lazy.LazyInit(factory, name=...)`: `.get()`, `.peek()`, `.reset(close=...)` | `global X; if X is None: X = make()` |
| Work serialised per key (one order per symbol, one save per file) | `utils.keyed_locks.KeyedLocks`: `with LOCKS.hold(key, timeout=...)` or `try_hold` | a module dict of locks that grows with every key ever seen |
| A cache read through to the database or a broker | `utils.thread_safe_cache.LockedTTLCache`: `get_or_load(key, loader)`, `invalidate(key)` after the writer's commit | a bare `cachetools.TTLCache` (a test fails on new ones), or `if k not in cache: cache[k] = load()` |
| One fetch shared by every caller that asks at once (single flight) | the leader/waiter pattern in `services/indicator_service.py` (`_history_inflight`): claim under a lock, the leader fetches and sets an `Event`, waiters read its result or its error | each waiter retrying on its own when the broker is already rate limiting |
| A decision two requests can race on (a claim, a debit, a slot) | compare-and-set: check and write under the same lock, or a conditional `UPDATE ... WHERE state = old` and check the row count | a check, then an unlocked write |
| A long-lived response (SSE, streaming download) | `utils.stream_registry.admit(kind, limit=enforced_limit(...))` or `track_stream(kind)`; release the ticket in `finally` and in `response.call_on_close`; check `should_stop()` or sleep through `wait_stop()` | an endless generator nobody counts or stops |
| A thread, scheduler or pool that must stop at shutdown | `utils.shutdown.register_shutdown_hook(fn, name=..., budget_s=...)` | relying on daemon threads dying with the process |
| Database work outside a request (thread, scheduler job, bus handler) | `utils.db_sessions.session_cleanup()` or `@releases_scoped_sessions`; a new module-level `scoped_session` is added to `SCOPED_SESSION_MODULES` | a scoped session left open on a pooled thread |
| A background loop | `utils.runtime.spawn_background(work, name)` | a request thread that polls |
| Broker queue waits, smart orders | `utils.broker_backpressure`, `utils.smart_order_guard` | a hand-rolled semaphore per broker |

## Patterns, with the helper in place

Lazy client:

```python
from utils.lazy import LazyInit

_client = LazyInit(lambda: httpx.Client(timeout=10), name="quotes client")


def fetch(url: str) -> dict:
    return _client.get().get(url).json()
```

The factory only constructs. It runs under a real lock, so it must not connect,
log in or wait on the network; do that on first use, outside the lock.

Per-key lock:

```python
from utils.keyed_locks import KeyedLocks, LockBusy

SYMBOL_LOCKS = KeyedLocks(name="smart order")


def place_smart_order(symbol: str) -> dict:
    with SYMBOL_LOCKS.hold(symbol, timeout=10):
        position = read_position(symbol)
        return send_order(symbol, position)
```

Never hold two keys of one registry at once. Under eventlet, a real OS thread
does not take these locks directly; it reaches the code through `run_on_hub`.

Read-through cache:

```python
from utils.thread_safe_cache import LockedTTLCache

_mode_cache = LockedTTLCache(maxsize=64, ttl=30)


def order_mode(user: str) -> str:
    return _mode_cache.get_or_load(user, lambda: load_mode(user))


def set_order_mode(user: str, mode: str) -> None:
    save_mode(user, mode)          # commit first
    _mode_cache.invalidate(user)   # then invalidate, so no stale fill survives
```

Compare-and-set on one object:

```python
@dataclass
class Allowance:
    left: int
    _lock: Any = field(default_factory=real_threading.Lock, init=False, repr=False, compare=False)

    def take(self, count: int) -> bool:
        with self._lock:
            if count < 1 or count > self.left:
                return False
            self.left -= count
            return True
```

Eventlet-only code:

```python
from utils.runtime import is_monkey_patched

if is_monkey_patched():
    eventlet.sleep(0)
```

## The quiet path stays unchanged

A race fix (a lock, a claim, a single flight) may apply in every mode. Anything
a trader could notice (refusing or timing out a request, capping streams,
bounding a broker queue wait) is gated on `utils.runtime.gthread_active()`, so
the eventlet default behaves exactly as before.

## No asyncio in request code

Eventlet patches the standard library and cannot run `asyncio.run()`,
`async`/`await` views or `asyncio.get_event_loop()`. Async work runs on a real OS
thread with its own loop (`services/websocket_client.py`,
`telegram_bot_service.py:_render_plotly_png`). The dev server runs asyncio fine,
which is why this passes locally and fails on deploy.
