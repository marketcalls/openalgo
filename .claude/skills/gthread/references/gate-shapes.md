# The gate shapes, with the real findings

Two static gates read the code request threads run (`app.py`, `extensions.py`,
`blueprints/`, `restx_api/`, `services/`, `database/`, `sandbox/`, `utils/`,
`subscribers/`, `events/`, `portfolio/`, `sip/`, `openscript_host/`, `mcp/`,
`broker/*/api/`; the check-then-act gate also reads `limiter.py` and `upgrade/`).
They skip `websocket_proxy/` and `broker/*/streaming/` (their own process or
thread, unpatched), `test/` and `scripts/`.

Both key a reviewed site by file and function, not line, so an edit above a site
keeps its entry. Rename the function, or move the site to another one, and the
old entry goes stale while the new site is unreviewed: move the entry with it.

Run them on what you changed (a second or two):

```bash
uv run python scripts/gthread_gates.py blueprints/agent.py services/agent/live_turns.py
```

`scripts/lint_changed.py` and the pre-commit hook run exactly this on your changed
files. A failure prints the reason for the shape, the fix, and the line to add
to the reviewed list if the site is safe as written.

## Check-then-act (`scripts/gthread_check_then_act.py`)

Under eventlet a check and the write after it could not be split by another
request unless something in between yielded. Under gthread every request is a
real thread and the interpreter can switch threads between any two bytecodes, so
the check and the write interleave. The GIL does not make them atomic.

A `with` whose expression mentions `lock` counts as a lock
(`with _lock:`, `with self._lock:`, `with SYMBOL_LOCKS.hold(key):`).

### lazy-global

Flagged: a function that declares `global X`, tests `X is None` (or `not X`) and
assigns `X` in that branch, outside a lock.

Wrong:

```python
_client = None

def get_client():
    global _client
    if _client is None:
        _client = build_client()   # two threads, two clients; one is orphaned
    return _client
```

Right: `_client = LazyInit(build_client, name="...")` and `_client.get()`, or
check again inside `with _lock:` before assigning (double-checked locking).

### container

Flagged: `if key not in D:` or `if D.get(key) is None:` followed by `D[key] = ...`,
`D.add(...)` or `D.setdefault(...)` on a dict or set made at module scope,
outside a lock.

Wrong:

```python
_cache = {}

def load(key):
    if key not in _cache:
        _cache[key] = fetch(key)   # two loads; the slower one wins, stale
    return _cache[key]
```

Right: `LockedTTLCache.get_or_load(key, loader)` for a cache;
`D.setdefault(key, value)` for insert-if-absent with a cheap value;
`KeyedLocks` when the work per key must not run twice; or one lock across the
check and the write.

### guard-augassign

Flagged: an `if` that reads an attribute, then `attr -= x` (or
`attr = attr - x`) on the same attribute, without both inside one lock.

Real finding, 2026-12-08, `services/agent/routine_trading.py`, `Allowance.take`:
one run of a trading routine may approve at most `CALLS_PER_RUN` orders, and two
tool calls at once could both pass the check and both spend.

Wrong:

```python
def take(self, count: int) -> bool:
    if count < 1 or count > self.left:
        return False
    self.left -= count
    return True
```

Right (what merged): a real lock on the object, check and write under it.

```python
_lock: Any = field(default_factory=real_threading.Lock, init=False, repr=False, compare=False)

def take(self, count: int) -> bool:
    with self._lock:
        if count < 1 or count > self.left:
            return False
        self.left -= count
        return True
```

Real finding, 2026-12-11, `blueprints/agent.py`, `_TurnRecorder.observe`,
`self._views`: a cap on stored interactive views, incremented after a check.
The recorder is built for one turn. Whether this is benign depends on one
question only: does every call to `observe` run on the thread that built the
recorder? If yes, record it with that thread named. If anything else (a
background persist, a second stream following the same turn) can call it, take
a lock.

## Sleeps (`scripts/gthread_sleep_gate.py`)

Under gthread every request runs on one of 64 real threads. A sleep on the
request path holds that thread for its whole length, and a sleep under a lock
holds every thread that wants the lock too. Under eventlet the same sleep only
parked a greenlet.

### under-lock

Never benign. Copy what you need under the lock, release, then wait.

Real finding, 2026-12-05, `database/agent_vault.py`, `_folder_lock`: the vault
polls a cross-process file lock every 50 ms. The poll sat inside
`with open(folder / LOCK_FILE, "a+b") as handle:`, and the gate reads any `with`
that mentions a lock as a lock.

Wrong:

```python
with open(folder / LOCK_FILE, "a+b") as handle:
    while not _try_lock(handle):
        time.sleep(0.05)
    ...
```

Right (what merged): the poll moved into `_take_lock(handle)`, a function that
holds nothing else, and `_folder_lock` opens and closes the handle with
`try`/`finally`. The code now says what is held while it waits: nothing in this
process.

### eventlet-outside-branch

`eventlet.sleep` is a plain blocking sleep under gthread at best and imports
eventlet into a process nothing patched at worst. Put it inside
`if is_monkey_patched():` from `utils.runtime`.

### long and loop

In `blueprints/`, `restx_api/` and `services/`: a constant sleep of 5 s or more,
or any sleep inside `while True`. Background loops legitimately do this; a
request thread must not.

Real finding, 2026-12-06, `services/agent/live_turns.py`, `LiveTurn.frames_from`:
a page rejoining a running agent turn follows the turn's tape, sleeping 20 ms
while it is quiet. It holds a request thread for the life of the turn. It was
reviewed as benign, and the reason names every bound:

```text
services/agent/live_turns.py::LiveTurn.frames_from  # benign: a page following a turn's tape; under gthread at most 6 are admitted for the pages that asked and 6 for pages that came back, it sleeps holding no lock (20 ms while the turn is quiet), and it ends with the turn (at most 15 minutes) or when a heartbeat finds its page gone
```

Prefer, where you can, a wait that something wakes:
`utils.real_threading.wait_for(event, timeout)` or `stream_registry.wait_stop()`.

## Reviewing a site honestly

A reviewed entry is a claim that two threads cannot interleave there, or that
the interleaving costs nothing. Write it so the next reviewer can check it:

```text
path::qualname::target  # benign: <the reason, naming the thread, lock or bound>
path::qualname  # pending <owner>: <the real cost, and who fixes it>
```

Benign is acceptable when the reason is one of these, stated for this site:

- **Idempotent initialisation** that orphans nothing: both racers build the same
  thing and neither holds a resource (`logging.getLogger`, binding a class).
- **Warn-once or log-once flags**: a race repeats one log line.
- **Objects local to one call**: built inside the call and never shared
  (a parser, a DataFrame, a log record).
- **Serialised by something named**: the import lock (called only at import), or
  a lock every caller already holds (say which and where).
- **A background thread or a bounded wait**, for a sleep: name the thread, the
  poll interval and the upper bound.

Not acceptable:

- "The GIL makes it atomic." It does not: threads switch between bytecodes.
- "It is rarely called" or "there is one user". One user has many threads:
  browser tabs, the agent, bots, schedulers, the market data callbacks.
- Anything that gates money, an order, a slot, a claim or a count: fix it.
- A sleep under a lock: only ever `pending <owner>`, never benign.

Re-review an entry whenever the function it names changes. When a fix lands,
remove its entry: the gates report it as stale, and stale entries fail both
`lint_changed.py` and the `gthread-gates` CI job.
