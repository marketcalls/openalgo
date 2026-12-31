# CLAUDE.md

This file holds what the code cannot show: invariants, runtime and broker
facts, and conventions. Read the code for structure; procedures live in
`.claude/skills/`.

## Rules at a glance

Each rule's reason and detail is in the section named in brackets.

Money and orders

1. An order path decides once, under the lock, and never on a global switch. [Invariants]
2. Risk rules (stops, targets, trailing, combined limits) live in `services/risk/` and are never reimplemented. [Invariants]
3. Sandbox charges come from `sandbox/charges.py` and land in the fill's own commit. [Invariants]
4. Broker keys: `.env` first, one broker at a time, read when called; a broker login is started by the server and its answer is checked. [Invariants]
5. A second device logging in never tears down the shared broker feed; on the ZeroMQ bus the SUB binds and every PUB connects. [Invariants]
6. Fail closed: a value that gates an order, an account or a permission and is missing, loading or unreadable refuses with a reason; a failed read is never a success, an empty list or a zero. [Code quality > Errors]

Runtime

7. Every change is correct under eventlet (the default), gthread and the dev server, and behaviour-neutral under eventlet; use the shared helpers and no `asyncio` in request code. [Runtime Constraints]
8. Nothing blocks, or is blocked, across the eventlet boundary. [Invariants]
9. Server code is written and reviewed with the `gthread` skill; the gthread gates pass on every changed file and the gthread suite passes on Linux or WSL before every commit and pull request. [Runtime Constraints]
10. Every session, file, socket, thread and subprocess is created the shared way, and `fd-audit` runs after touching one; SQLite uses `NullPool`. [Conventions, Invariants]

Data

11. Database access goes through the ORM, every schema change ships an idempotent migration in `upgrade/`, and nothing is deleted before its replacement is complete. [Conventions, Code quality > Errors]

Code

12. Always `uv`; log with `get_logger(__name__)` and `logger.exception()`, never `print` or `traceback`. [Conventions]
13. Run `uv run python scripts/lint_changed.py --base origin/main` before every commit and again before every push. [Code quality]
14. Comments say why, not what; every new function is typed; catch the narrowest exception; a fix ships with a test that fails without it. [Code quality]
15. A request body is a JSON object and each field has its exact type: never coerced with `bool()`, `int()` or `str()`, and an unknown value is refused, never mapped to a default. [Code quality > Errors]
16. A change to behaviour updates every description of it (docstrings, messages, prompts, skills, docs, changelog) in the same commit. [Code quality > Definition of done]
17. One concern per pull request; a change is done only when the definition of done holds, and every cubic and Codex review thread is answered before the merge. [Code quality]

What traders see

18. Every message names the cause and the next action, never a status code or a protocol term. [Conventions]
19. Sandbox and Live, never "paper trading"; never "arm" on any screen. [Conventions]
20. No icons or emoji anywhere, the PR attribution line included. [Conventions]
21. Nothing is published without its changelog stanza. [Conventions]
22. A new page needs its three registrations, and an architecture change updates the docs diagrams. [Pages and docs]

Evals and agent-written code

23. Before a pull request, run the eval suites of every area it touches; hard gates never fail, a threshold or baseline moves only with a written reason in the same commit, and an eval is never weakened to pass. [Evals]
24. Fix the root cause: a timer, sleep, retry, broad `try` or fallback value that hides a symptom is not a fix, because the code is the next agent's input and it copies what it finds. [Code quality]
25. A correction becomes a check (an API or type, else a lint rule, else a test or eval case; prose last), and the `production-grade` skill reviews the whole diff before a pull request. [Code quality]

## Security and Deployment Model

- Single user per deployment: no multi-user and no privilege escalation, one user and one broker session per instance. Every surface (`/api/v1/`, `/python`, `/flow`, `/strategy`, `/tools`, `/charts`, `/scalping`) shares that one broker session and WebSocket feed.
- Self-hosted on the user's own server, so server access equals full control; there is no SaaS component.
- All official install scripts (`install.sh`, `install-docker.sh`, `install-multi.sh`, `docker-run.sh`, `docker-run.bat`, `start.sh`) generate a unique `APP_KEY` and `API_KEY_PEPPER` with `secrets.token_hex(32)`.
- SEBI static IP mandate (from April 1, 2026): transactional API orders need broker-side static IP whitelisting, and Delta Exchange (crypto) enforces the same. Stolen broker credentials therefore fail from an attacker's machine, but attacks routed through the OpenAlgo server (which holds the registered IP) remain viable.
- External platforms (TradingView, GoCharting, Chartink) cannot set custom HTTP headers, so they send API keys in the JSON body or URL query; this is an accepted trade-off. API keys are generated at `/apikey` and stored hashed with the pepper.
- The stdio MCP server (`mcp/mcpserver.py`) is local-only; `blueprints/mcp_http.py` and `blueprints/mcp_oauth.py` are the remote-facing MCP surfaces.
- Indian broker tokens expire daily at about 3:00 AM IST, and session management is aligned to that schedule.
- Custom chart indicators (`strategies/indicators/*.js`) are not sandboxed: they run on the app origin with the logged-in session and can reach `/api/v1/`. That matches the trust model of the Python strategy host, but an indicator from an untrusted source is as dangerous as any script.

## Runtime Constraints

Production (Ubuntu direct and Docker) runs gunicorn with one worker process, and the `.env` key `OPENALGO_WORKER_CLASS` picks its class.

- eventlet is the default and stays the default. An install that has not set the key runs `gunicorn --worker-class eventlet -w 1` as before, and an update never rewrites its systemd unit, nginx configuration or dependencies. About 4,75,000 installs run this way, so every change must be behaviour-neutral under eventlet.
- gthread is opt-in: `OPENALGO_WORKER_CLASS = 'gthread'` plus `install/switch-worker.sh` (Ubuntu) or a container restart (Docker) starts gunicorn through `install/openalgo-gunicorn.sh` with a fixed pool of 64 threads. The thread count is not configurable. Never move or rename that launcher, because switched systemd units reference its path forever.
- A single worker (`-w 1`) is mandatory under both, because Flask-SocketIO state is in-process and cannot be shared across workers.
- A race fix (a lock, a compare-and-set claim, a single flight) may apply in every mode, but anything a trader could notice (refusing or timing out a request, capping streams, bounding a broker queue wait) is gated on `utils.runtime.gthread_active()`, so the eventlet path stays unchanged.
- Use the shared helpers rather than new ones, because a second copy drifts: `utils/runtime.py` (never test `"eventlet" in sys.modules`), `utils/real_threading.py`, `utils/thread_safe_cache.py` (`LockedTTLCache`, never a bare `cachetools.TTLCache`), `utils/lazy.py`, `utils/keyed_locks.py`, `utils/stream_registry.py` (every long-lived response is admitted and released through it), `utils/shutdown.py`, `utils/db_sessions.py`, `utils/broker_backpressure.py`, `utils/smart_order_guard.py`, `extensions.emit_from_any_thread`.
- No `asyncio` in request code while eventlet is the default, because eventlet monkey-patches the stdlib and breaks `asyncio.run()`, `async`/`await` and `asyncio.get_event_loop()`. Async work runs on a real OS thread with its own loop (`services/websocket_client.py` and `telegram_bot_service.py:_render_plotly_png` are the patterns); `async def` views wait until eventlet is removed.
- `threading.local()` is per green thread under eventlet and per real thread under gthread. `scoped_session` works in both, but a gthread pool thread outlives its request, so the session teardown layers are what stop state leaking into the next request.
- Keep the pin `gunicorn>=25.0,<26` while eventlet is the default, because gunicorn 26 removes the eventlet worker (its 25.3.0 deprecation notice says so).
- The dev server (`uv run app.py`) uses plain threading, neither eventlet nor gunicorn, and ignores `OPENALGO_WORKER_CLASS`. `asyncio` works there and breaks under eventlet, which is the most common way a change passes locally and fails on deploy. SQLite locking is stricter on Windows.
- Before every commit and pull request, run the gthread gates on changed files (`uv run python scripts/gthread_gates.py <files>`) and the `gthread-migration` suite on Linux or WSL (the `gthread` skill has the command), because most `test/test_gthread_*.py` files skip on Windows and a green Windows run says nothing about them. A flaky test is fixed, never re-run into green.
- Tests for a race land the competing writer between the last check and the write, not before the check (the `gthread` skill, "Tests for a race").

## Invariants

### ZeroMQ bus: SUB binds, PUBs connect

The market-data bus (`ZMQ_PORT`, default 5555) is fan-in: the proxy's SUB in `websocket_proxy/server.py` is the single binder, and every publisher connects to it (the broker adapters through `base_adapter._connect_to_zmq_bus` and `connection_manager.SharedZmqPublisher.connect`, and `database/cache_invalidation.py`).

- Never make a publisher `bind()`. Under gunicorn the proxy runs out of process (a subprocess picked by `resolve_proxy_mode()` in `websocket_proxy/app_integration.py`, or `python -m websocket_proxy.server` from Docker `start.sh`) while the cache-invalidation publisher runs inside gunicorn; a binding publisher races for the port, the loser slides to the next port while the SUB stays put, and `subscribe` succeeds with no ticks delivered. It works on the single-process dev server, so it is hard to spot.
- `ZMQ_PORT` is fixed by config and never drifts: no port scan, no 5555 to 5556 fallback, no runtime change to `os.environ["ZMQ_PORT"]`. `install-multi.sh` gives each instance its own port (`5555 + i-1`).

### Multi-session login must not tear down the shared broker feed

One user may be logged in from several devices at once (`active_sessions`, `MAX_SESSIONS_PER_USER = 5`), all sharing one broker feed pooled as `{broker}_{user_id}` in `websocket_proxy/broker_factory.py:_POOLED_ADAPTERS`. A second-device login resumes the broker session (`blueprints/auth._try_resume_broker_session`) and re-persists the same token through `database.auth_db.upsert_auth`, which is also what tears the feed down (a ZMQ `CACHE_INVALIDATE_ALL` plus `cleanup_pools_for_user`).

- Gate that teardown on a real change: `upsert_auth` compares token, feed token, broker and revoke flag with the stored row as decrypted plaintext (Fernet ciphertext is non-deterministic, so never compare encrypted blobs). If nothing changed it clears the in-process caches and returns with the feed up; only a genuine change or `revoke=True` tears it down.
- Why: without the gate a same-day second login kills the first device's stream (Shoonya), and on single-active-session Finvasia/Noren brokers the churn drops the broker token entirely (Flattrade "broker session expired"). The teardown itself is needed for a real login, the 3 AM rollover and logout, so keep it, gated.

### Broker keys: .env first, one broker at a time, read when called

A trader saves keys for several brokers (`database/broker_keys_db.py`) and logs in to one at a time; `utils/broker_keys.py` owns which keys a broker uses.

- The screens are OpenAlgo Desktop's and stay so (Select Broker at `/broker`, Broker Configuration at `/broker/config`, Profile's Broker tab): port a desktop change rather than inventing a web variant. The deliberate differences are the server-started login, the fixed error sentences, Open Dashboard joining a session from another device (`/auth/broker/resume`), a box for each value of a key the broker reads joined with `:::` (the field's `parts`), and a link to each broker's setup page on docs.openalgo.in. The pages keep no broker list (`GET /api/broker/list` serves it from `utils/broker_setup_guide.py`) and open before any broker login, because a new install adds its first broker there.
- Saved keys use the auth_db Fernet like broker tokens, so a new encrypted column goes into both rotation lists (`env_check._migrate_fernet_db` and `upgrade/rotate_pepper.py`) or a rotation strands it. Each value is bound to its broker and field inside the authenticated plaintext, so a ciphertext moved to another row reads as not saved. A read says only whether a secret is set, never a character or its length, and no page shows a character of a secret.
- `.env` comes first: the broker named in `REDIRECT_URL` with a `BROKER_API_KEY` always uses the `.env` keys even when keys are saved for it, and saved keys serve every other broker (all of them when `.env` sets none). About 4,75,000 installs log in from `.env` and nothing is written for them; `.env` is phased out by migration, never by breaking it. Broker Configuration writes the `.env` broker's keys to `.env` (read from the file at each login) and every other broker's to the database, where they apply at once.
- The `.env` broker is read from the file (`env_file_values()`), not `os.environ`, because after a switch the environment holds the saved broker's keys. Tests point `env_file_path` at their own file.
- Keys reach plugins through the environment, because about 140 broker files call `os.getenv("BROKER_API_KEY")`. A login's callback and a resume stage their broker's keys for their own request only (`stage_broker_keys`, a `ContextVar` read through an overlay on `os.environ`'s class, so it follows the greenlet under eventlet and the thread under gthread); the keys become the process's only when the login commits (`publish_broker_keys` in `handle_auth_success`, after the token is stored), because writing the process at the callback sends the logged-in broker's next request out with another broker's key. `begin_broker_login` and `end_broker_login` (`utils/auth_utils.py`) take and drop the slot and the staging, and the app teardown drops them again because a pooled thread or keep-alive greenlet reuses the context. Startup and the websocket proxy publish with `use_broker_keys`. Starting a login writes nothing (`keys_for_login`).
- A broker plugin reads its keys when called, never into a module constant, and never on a thread it starts inside a login, because a new thread does not inherit the staged keys.
- A login commits only if it still may, and the check is part of the write. `_commit_refusal` runs before anything is stored and again as the `fence` of `upsert_auth` under `database.auth_db.auth_commit_guard()`, immediately before the token write. Every sign-out (`_record_revocation`) and every key change on Broker Configuration takes the same guard, so it lands either before the check (which refuses) or after the commit; a check that is not repeated inside the write is not a fence. The checks: the request still holds the slot, the broker's keys match the digest taken when it started, no sign-out since it started and this browser's sign-in not ended, the switch rules allow it, and for a resume the process's keys are unchanged.
- Inside the fence the new keys are published first, so a request that reads the new token reads the new keys, and a write that fails puts them back (`restore_published`). The same commit signs out the old broker's other devices (`end_broker_session_for_switch`, which revokes no token) and stamps this browser's sign-in, so a later sign-out ends it, cookie-less XTS sessions included. The feed teardown (`defer`) and notices run after the guard is released, because nothing may wait on a broker or the network under it. A resume holds the slot alone from its first read to its commit, validates with staged keys, and re-reads the stored session before storing it.
- A token read pins its broker's keys and reads again if they moved. `get_auth_token`, `get_auth_token_broker` and `get_session_identity` go through `_read_coherently`: note the keys' publication generation and the session cache's generation, read the token, pin its broker's keys (`pin_keys_for`), and read again if either generation moved. A token whose keys cannot be pinned is not returned, so the request is refused rather than sending one broker's token with another's keys. A login's own staged keys are never replaced. A pin lasts to the end of the request (the auth blueprint's teardown drops it, app-wide), outside a request until that context's next token read, never on a timer; `use_broker_keys` drops its caller's pin. Tests reset staging and the published record per test (`test/conftest.py`).
- In a request from a browser logged in to a broker, the token must be that broker's, and that account's when both are known (`_browser_session_expects`); otherwise the request is refused, because about ten blueprints (orders, the dashboard, the option tools) pick their broker module from `session["broker"]` and would send the token to the wrong broker's endpoint. Code that needs the broker of the token it reads uses `get_auth_token_broker` and dispatches through the broker it is handed.
- One broker at a time. While the stored token is unrevoked and was signed in to during the current trading day (a device session from today, or a broker login since the rollover, which a password change does not clear), it is the logged-in broker. A login to another broker may start from any browser (the switch the trader confirmed on Select Broker), and the old session ends on every device only when that login commits, as in the desktop; a login that fails or is abandoned leaves it connected with its keys untouched.
- The switch is refused while the broker logged in now, or last if a logout ended its session (`broker_switch.previous_broker`), still runs Live automation (`switch_refusal`: Live strategy module runs, Live OpenScript runs, and outside analyzer mode Python strategies and scalping protection), checked when the login starts and again when it commits (`refusal_for_login`), because a logout does not stop that automation and so must not open the switch. New keys for the logged-in broker, or forgetting it, end its session only with `sign_out=true`, sent after the trader confirms. Whether a session outlives the rollover follows `logged_in_broker()` from the stored session, never the environment, which changes as soon as a login reaches its callback.

### A broker login is started by the server and its answer is checked

- The login page POSTs the broker to `/auth/broker/login` (CSRF-checked); the server builds the sign-in address (`utils/broker_login.login_url`) and records a pending login for that browser. The callback completes a login only for an answer that matches one, so a request token that arrives on its own never signs anyone in.
- A broker in `STATE_BROKERS` is matched by the state it echoes alone, because the browser's marker proves only that it started some login. Every broker that can echo a state belongs there (Zerodha through `redirect_params`, Upstox and Paytm through `state`, as OpenAlgo Desktop sends them). A broker whose answer arrives without the browser's cookie (a POST from its own site, as the two XTS brokers do) must be in `BROKER_SITE_POST_BROKERS` and `STATE_BROKERS` with the state on its return address, or its logins are refused; a broker that redirects back needs nothing, because the cookie carries the match.
- Dhan's redirect carries only a consent token, accepted for the consent this browser asked for; a ready access token comes only from OpenAlgo's own form. Either is refused for an account other than the configured client ID, or when Dhan does not report the account.
- An account is taken only from the broker's own answer, never from a label posted beside a token: RMoney's from its `/user/profile` reply, CompositEdge's from its token exchange, each refused when it is not the market data keys' account. Known open risk: that comparison is skipped when the market data login fails (the login then completes); which XTS brokers and versions should refuse instead is an open decision, to be made against real accounts.
- A strategy run bound to a known account reads its token and the current account in one read (`get_session_identity`) and refuses when the account is unknown, because a known binding is never reduced to the broker alone.
- Pending logins live in `broker_login_states` as SHA-256 digests, so a restart mid-login is harmless and a copy of the table completes nothing. Each is used once (a delete only one caller can win), lasts ten minutes, and at most 16 are open. A POST from OpenAlgo's own login form must carry its CSRF token, belong to a started login, and use it up like any answer (`_claim_login`).
- Every sign-out (`revoke_all_sessions`, `revoke_pre_broker_sessions`) cancels every started login, and the commit compares the login's start with the last sign-out, so a login started before a logout or password reset never signs anyone back in.
- Sessions are signed cookies, so ending one is recorded, not deleted. A logout of a broker-logged-in session, a password change, a reset, and a switch that ends another broker's session call `revoke_all_sessions`, and every sign-in from before that instant is cleared on its next request (`end_session_if_signed_out`, and `is_session_valid` for Socket.IO). A logout from a sign-in that never reached a broker login calls `revoke_pre_broker_sessions`, which ends every earlier sign-in with no broker login (so a copied cookie stops working) and leaves the devices on the broker session. A sign-in that never reached a broker login also ends at the daily rollover.

### Risk rules live in services/risk/ and are never reimplemented

- `services/risk/` performs no I/O (no database, broker, market data, clock or logging): every input is an argument and every decision a return value, which keeps it testable without a platform, identical across the scalping terminal, `/strategy`, Flow and the REST endpoint, and safe on green and real threads.
- Consumers translate, they do not decide: `services/strategy_module/risk_adapter.py` is the pattern. A new rule changes the core, never adds a second evaluator, because the evaluator `/strategy` was ported from carried four undetected defects (each pinned by a test marked `PORTED DEFECT`).
- `test/risk/vectors.json` is the contract between the Python core and the TypeScript copy in `frontend/src/hooks/useTrailingSL.ts`; add a case whenever a rule changes, or the two drift.

### Sandbox charges live in sandbox/charges.py and land in the fill's own commit

- `sandbox/charges.py` performs no I/O, by the same rule as `services/risk/`. The fill, the calculator, the report and `POST /api/v1/charges` all call it, and the frontend never works a charge out: it sends a trade and shows what comes back.
- A charge is staged inside the fill's transaction, after the claim: `_execute_order` claims the order, adds the trade with its charge columns, stages the debit (`FundManager.stage_charges`, a compare-and-set) and commits once. Before the claim, a thread that loses the order would still charge it; in a commit of its own, a fill that then fails would keep the charge.
- P&L stays gross: a charge comes out of the available balance into its own totals and never touches realized P&L (which must agree with the position book) or used margin (which margin reconciliation compares with positions).
- A new funds money column needs both upgrade paths (the `schema-migration` skill), because `_MONEY_COLUMNS` is compared on every balance write and a database missing one refuses every sandbox order.
- Statutory rates are code and the brokerage plan is the trader's data. An exchange charge announced for a later day is a `RateChange` with its first trade date, any other rate change edits `SEGMENTS`; both move `STATUTORY_SCHEDULE_AS_OF` and add a case to `test/sandbox/test_charges.py`, with no migration, so trades already made keep what they paid. The plan lives in `sandbox_config`, and a migration only ever inserts a missing key.
- Crypto is all zeros until the trader enters a fee, and nothing is added to it, because a crypto venue prices differently from an Indian exchange.
- One market per broker, decided by the server: `blueprints/sandbox._charge_market` reads the logged-in broker's `broker_type`, the settings endpoint sends that market's segments alone, and the estimate endpoint refuses the other market's. A page renders what it is sent and keeps no list of markets.
- Rounding follows a contract note: STT and stamp duty to the nearest rupee, CTT and every other line to the paisa, the exchange charge and its levy rounded apart and added, the total the sum of the lines. A fill is one note; the calculator prices a buy and a sell as one note. `test/sandbox/charges_reference.json` holds trades read from a published brokerage calculator, and `test_charges.py` names the ones that differ and why.
- A segment's exchanges are sent as a list, main exchange first, because the server sorts JSON object keys and a page reading codes off the rates would open every card on BSE and BFO.
- No broker is named in this feature's code, tests, pages or docs: the rates are "the published rates" and the comparison is with "a published brokerage calculator".
- The margin and race suites run with charges off (`prepare_databases()` in `test/test_gthread_sandbox_support.py`), because they assert balances to the paisa; a test that wants charges switches them on.

### An order path decides once, under the lock, and never on a global switch

Every place that can send an order for a position somebody already holds is where two decisions become two orders.

- Claim under the same lock that checks. `state.claim_leg_exit` does the duplicate check and writes the marker (`exit_kind`, written before the dispatch) in one hold. Never test `exit_order_id`, which is written only when the order comes back, so two rules firing on one leg would each send a covering order. A refused dispatch releases the claim, or that leg is skipped by its stop, target and every square-off while the broker still holds it.
- Match a fill to the order it belongs to, not to the leg, because a signal flip squares one side and opens the other at once, so one leg id names two positions until the closing order fills; matching by leg closes the new position and drops it from `open_legs` with nothing watching it.
- A caller that has already decided the pipe passes `force_live=True`, because `place_order_with_auth` reads the platform-wide analyzer toggle first, and an operator switching to analyze mode would send a live run's exits to the sandbox, which reports success. Anything executing a position it opened passes it.
- A position's orders go to the broker that holds it. A Live strategy run records its broker and account (`SmStrategyRun.broker`, `broker_account`), every order, cancel and status read carries that binding (`services/strategy_module/broker_binding.py`), and `order_dispatch` refuses a call whose session is on another broker or account before sending anything, because resolving the broker at exit time sends a cover to a newly logged-in broker and leaves the first position unmanaged. The run stays open until the trader logs back in to its broker, and a login to another broker is refused while it runs.
- An automated run pins Live or Sandbox when it starts, and an approval keeps the destination its request had: the agent, OpenScript, Flow and the scalping engine record it at start and check it before submitting, never after the broker accepted the order.
- An order is checked at the size and side it actually sends: a modify meets the same per-order limits as a new order, and a smart order is checked on the difference between the target and the position read just before it, refused when that position cannot be read.
- A stop whose exit orders were refused leaves the run open and managed, because the position is still there; reporting success and clearing state leaves a position with nothing watching it.

### SQLite uses NullPool, never StaticPool

All SQLite engines come from `database.engine_factory.create_db_engine()`, which applies `NullPool`, because one shared `StaticPool` connection has its cursor state corrupted by concurrent requests ("bad parameter or other API misuse", "cannot commit - SQL statements in progress") on every platform. Session cleanup rests on five layers: `app.py` `teardown_appcontext`, `traffic_logger.py`'s `logs_session.remove()` in a `finally`, `security_middleware.py` for the banned-IP WSGI path, and the teardown handlers in `blueprints/traffic.py` and `blueprints/security.py`.

### Nothing may block or be blocked across the eventlet boundary

Under the default eventlet worker the stdlib is patched before the app is imported, so `threading.Lock`, `RLock`, `Event`, `Condition`, `queue.Queue`, `threading.Thread`, `ThreadPoolExecutor` and APScheduler's workers are all green. The genuinely real threads are the asyncio loop in `services/websocket_client.py`, the Telegram bot thread and its Kaleido renderer, and the snapshot feed threads in `broker/hdfcsecurities|hdfcsky/api/data.py`; every crossing that has failed here involved one of them. Three failures, all invisible on the dev server:

- A real thread touching a green primitive raises `greenlet.error: Cannot switch to a different thread` inside `fire_timers` and that thread blocks forever.
- A greenlet blocking on a real primitive, or on a wait served by C code, stops the whole worker, because there is only one.
- A waiter is never woken and sits out its full timeout: a green `Event` set from a real thread, or `concurrent.futures.Future.result()` from `asyncio.run_coroutine_threadsafe` (an ack that arrived in 0.3 s cost the full 10 s). The trader's symptom is the first order working and the next one hanging the app.

The rules:

- Subscriber callbacks never run on a real thread: `websocket_client` marshals them onto a real `Queue` that a green thread drains, because they reach SocketIO, the event bus, the sandbox engine and the database. Never add a callback that is called inline.
- Anything both worlds touch uses `utils/real_threading` (`Lock`, `RLock`, `Event`, `Condition`, `Queue`, `Thread`, and `wait_for` and `join`, which poll and yield instead of blocking).
- A real lock's critical section holds in-memory bookkeeping only, because a greenlet waiting on it blocks the hub; do the database and network work after the release.
- Never wait on a C-served timeout such as `PRAGMA busy_timeout`, because the greenlet holding the write lock can never be scheduled to commit; SQLite waits briefly and retries from Python (`database/__init__.py`).
- Never hand a result across with `run_coroutine_threadsafe`; use `WebSocketClient._run_on_loop` (a real `Event` the loop thread sets, polled by the caller).
- A real thread reaches green code through `utils.real_threading.run_on_hub` or `submit_to_hub`, and emits over Socket.IO with `extensions.emit_from_any_thread`; both run inline when eventlet is not patched, so the same call is correct everywhere.
- Logging handlers need a real lock, because `logging.Handler` builds its lock after monkey-patching and every real thread logs; `utils/logging.py` patches `Handler.createLock` for that. `AttributeError: 'StreamHandler' object has no attribute 'lock'` on unrelated requests is the early sign it broke.
- Exempt: under gunicorn the websocket proxy is a child process, so `websocket_proxy/` and `broker/*/streaming/` run unpatched and their `threading.Lock` is already real. Do not "fix" those.
- Under gthread every primitive is real, so the above cannot happen, but a check-then-act or read-modify-write that eventlet made accidentally atomic now interleaves: claim under the lock that checks, publish caches as whole generations, and prove a race with a barrier-synchronised test that fails on the old code (`test/test_gthread_*.py`).
- None of this reproduces locally, so `test/test_eventlet_cross_thread_locks.py` and `test/test_sqlite_lock_cooperative.py` run eventlet in a subprocess (`monkey_patch()` cannot be undone) and assert elapsed time and hub liveness, with a first test that asserts the defect itself. Add to them rather than starting a third.

## Trading facts

- Symbols are standardised across brokers (mapped in `broker/*/mapping/`, stored in `SymToken`). Equity is the base symbol (`INFY`, `SBIN`); futures are `[Base][Expiry]FUT` (`BANKNIFTY24APR24FUT`, `CRUDEOILM20MAY24FUT`); options are `[Base][Expiry][Strike][CE/PE]` (`NIFTY28MAR2420800CE`, `VEDL25APR24292.5CE`).
- Exchanges: `NSE`, `BSE` (equity), `NFO`, `BFO` (F&O), `CDS`, `BCD` (currency), `MCX`, `NCDEX` (commodity), `NCO` (NSE commodities, Zerodha only), `NSE_INDEX`, `BSE_INDEX` (indices), `GLOBAL_INDEX` (Zerodha only, quote-only: US30, JAPAN225, HANGSENG plus `GIFTNIFTY` from NSE IFSC).
- Order constants: product `CNC` / `NRML` / `MIS`; price type `MARKET` / `LIMIT` / `SL` / `SL-M`; action `BUY` / `SELL`. The scalping terminal trades index options only, NRML or MIS, never CNC.
- Times: durations use `time.monotonic()`, and a timestamp is a timezone-aware IST `datetime` before it is compared or sorted. A trading date comes from the market calendar, never from server midnight or the weekday alone, because holidays and special sessions (Muhurat included) follow neither.
- A broker number is parsed through one helper that returns `None` for null, blank, `"-"`, NaN and infinity; a field the broker did not send is absent, not zero.

## Conventions

- Always `uv` (`uv run app.py`, `uv run python script.py`, `uv add`, `uv sync`), never global Python, a hand-managed venv or activation, so every run uses the locked dependencies. Python 3.12+.
- Every module logs through `logger = get_logger(__name__)` from `utils/logging.py`, errors with `logger.exception()`, because `print()` and `traceback.print_exc()`/`format_exc()` bypass the JSON error log.
- When debugging, read `log/errors.jsonl` first: one JSON object per line with `file:line`, full traceback and request context, truncated to the last 1000 entries at startup. To check a broker feed, use `/websocket/test` (with `/20`, `/30`, `/50` depth variants) and `/websocket/order` rather than a throwaway client.
- FD hygiene: production is one gunicorn worker that never restarts, so any leaked descriptor accumulates until "too many open files". SQLite engines come from `create_db_engine()`; every `scoped_session` is registered in the `app.py` teardown or used as `with db_session() as session:`; HTTP uses `utils/httpx_client.get_httpx_client()` with an explicit timeout; WebSocket adapters close before reconnecting; subprocesses write to a log file (not `PIPE`) and are `.wait()`-reaped; threads and executors are shared module-level singletons, never per call. Run `fd-audit` after touching any of these.
- Every message a user reads is written for a trader, because a status code or protocol term reads as a fault they caused and sends them searching their own settings. Name the cause and the next action ("Your OpenAI account has no credits left. Add credits under billing."), or say who is fixing it. Never show a status code, exception class, protocol term or endpoint (`logger.exception()` keeps the detail). Do not guess a cause: where a symptom has several, lead with the one the operator can check. A spoken error is a sentence too.
- Words: Sandbox mode and analyzer mode, never "paper trading" or "virtual trading", matching `sandbox.db`, `/api/v1/sandbox/*` and `RUN_MODES = ("live", "sandbox")`, because three words for two ideas is how somebody ships a strategy believing it is safe. Never "arm", "armed" or "arming" anywhere a trader reads (an alert is Active or Stopped, a toggle on or off, a destination Live or Sandbox); internal identifiers are exempt until they reach a screen. A hosted project's spec vocabulary stays in its spec: OpenScript's `stdlib.md` says "paper" and "arming", which on a screen here are Sandbox and Live.
- Database access goes through the SQLAlchemy ORM, not raw SQL. Every schema change, and every revised seed file such as `data/qtyfreeze.csv`, ships an idempotent script in `upgrade/` registered in `migrate_all.py`'s `MIGRATIONS`, because installs upgrade with `cd upgrade && uv run migrate_all.py` and `init_db()` seeding runs only on empty tables (the `schema-migration` skill has the rules).
- Docs live once under `docs/` (start at `docs/INDEX.md`); edit the source file rather than restating it elsewhere, so every reader sees one version.
- Never run a whole-tree `ruff --fix` or `ruff format .`, because it rewrites files you did not touch; formatting an old file is its own `style: format <file>` commit.
- Commits use Conventional Commits (`feat:`, `fix:`, `docs:`, `refactor:`, `chore:`).
- Nothing is published (a release, a version bump, a package) without its stanza in `docs/CHANGELOG.md` written before it leaves, because readers decide whether to upgrade at that moment, once. Say what changed, what it breaks, what is now refused, and what is still not modelled. The `version-bump` skill owns the procedure.
- No icons or emoji anywhere: source, comments, logs, commits, PR descriptions (keep the attribution line's text and link, drop its emoji), changelogs, release notes and Discord or Telegram drafts.

## Pages and docs

- A new page needs three registrations in the same change: the route in `frontend/src/App.tsx` (`Layout`, or `FullWidthLayout` for canvas pages); the same path, and each parameterised child, in `blueprints/react_app.py` as a view that only calls `serve_react_app()`, because an unregistered path still renders through the 404 fallback but counts toward an IP ban (`Error404Tracker`) for a logged-out visitor opening a bookmark; and the nav entry in `frontend/src/config/navigation.ts` with its place in `navGroups` (the side rail and the phone menu), because a menu item pointing at a path that does not resolve is worse than none. Nav entries are shown unfiltered: `useProfileMenuItems.ts` filters on broker capabilities only, and a feature that needs setup shows its own setup screen.
- A change that adds a feature or changes a component, flow, process, port, database, thread model or integration updates the affected diagrams on docs.openalgo.in in the same piece of work, because traders trust the picture. They live in the separate `openalgo-docs` repo (`diagrams/<slug>.html` rendered to `.gitbook/assets/diagram-<slug>.png`; rules in that repo's `CLAUDE.md`).
- Custom chart indicators are loaded at runtime from `strategies/indicators/` and never bundled, because `frontend/dist/` is built by CI from committed files and a bundled user indicator would be erased by the next `git pull`. They register after the built-ins, so a colliding id overrides a built-in.
- `/charts` is a full-screen terminal held to the bar of the best charting terminals: borrow their craft (density, crispness, one icon weight, quiet states), never their layout, grouping or wording, and no brand or product names anywhere in /charts code, comments, class names, tooltips or copy.
  - No app frame (no side rail, top bar or navbar): one toolbar band carries Dashboard at the left and the account controls at the right, rendered by the same `components/layout/AccountControls.tsx` as the app's top bar; never fork it, or mode switching and its warnings drift.
  - Dashboard, the mode switch, the theme toggle and the profile menu stay visible at every width, outside the scrolling part; everything else collapses first, and the row fits at 1366 px (`Trading.test.tsx` pins the four).
  - Every glyph comes from the chart engine (`chromeIcons.ts`, `drawingToolMetadata.ts`, `ChromeIcon` in `lib/trading/glyphs.tsx`) at its line weight. The toolbar never imports `openalgo-charts/draw` for an icon, because that loads the drawing renderer with the toolbar.
  - The drawing rail follows the engine's reference host rail (`examples/yfinance/src/rail.js` in openalgo-charts); change both together or they drift.
  - Live light, live dark and analyzer (cyan accent) all come from the theme tokens through `lib/trading/chartTheme.ts` and `index.css`, with no palette in a component; check a visual change in all three, and keep the theme toggle disabled in analyzer as in the app's top bar.
  - Keep the toolbar's `data-toolbar-pane` attribute, because the browser harness reads it.
- Bumping `openalgo-charts` or `openalgo-script` updates its skill in the same change (the `version-bump` skill has both procedures).

## Agent: ChatGPT plan models

A `chatgpt/<slug>` model runs on the trader's ChatGPT plan; its list is read live from OpenAI, with `SUPPLEMENTAL` in `services/agent/chatgpt_models.py` as the fallback (the `chatgpt-plan-models` skill has the detail and the update procedure).

- Never write cost keys for a plan model, because `estimate_cost` returning None is what keeps the usage badge from claiming a plan turn was free or API-priced.
- Never overwrite a LiteLLM entry, and match on `litellm_provider == "chatgpt"`, not the bare name, because several plan models share a name with an OpenAI API model.
- Add a fallback name only after a real plan listed it and answered, never because it appears upstream.
- A field the preview rejects goes into `UNSUPPORTED_FIELDS` in `chatgpt_plan.py`, never a workaround at a call site, because `chatgpt_plan.enforce` is the one place every plan request is held to OpenAI's preview limits.
- Tests never touch a real account; they use `test/chatgpt_siwc_fakes.py`.

## Evals

`evals/evals.md` defines production grade for OpenAlgo, the areas, the threshold kinds and the commands; read it before changing an area it covers. `uv run python -m evals` runs every hermetic suite (`--area`, `--suite`, `--list`); the `evals-loop` skill is the fix loop.

- A new or changed route is classified in the security suite's route inventory.
- A new or changed formula gets reference cases in the math suite.
- A change on an order, websocket, cache or database hot path runs that area's performance suite with `--profile local` and stays within its regression threshold.
- A bug a user reports gets a case in its area, linked to its issue.
- Hard gates (security, login, math, containment, order correctness) never fail. A threshold or baseline moves only with a written reason in the same commit, and an eval is never weakened (no looser threshold, dropped case, wider tolerance or move to `known_failures`) to make a run pass, because the evals are the proof the platform is production grade.

## Code quality

These rules keep the code readable for the next agent and safe for the trader whose orders run through it.

### Code is the next agent's input

Most code here is written by agents, and an agent copies what it finds, so main is kept as the example to copy.

- Fix the root cause. A `time.sleep`, `setTimeout`, extra retry, broad `try`, `or 0`, `?? []` or fallback value that hides a symptom moves the bug and teaches the next agent the same. When the root cause cannot be fixed in this pull request, the pull request says so and an issue is opened; the code does not carry the excuse.
- A correction becomes a check, in this order: make it impossible through the API or a type (one shared helper, a narrower signature, a dataclass or `TypedDict`, an enum); else a lint rule whose message names the fix (Ruff `banned-api` `TID251` in `ruff-strict.toml`, a Biome rule in `frontend/biome.json`, a gate script like `scripts/gthread_gates.py`); else a test or eval case; prose last, because it is the one layer nothing enforces.
- A ban lands with its cleanup: the rule forbids new uses, and old uses are removed in their own commits so no agent finds an example to copy.
- An API that needs nuance is wrapped once (as `readJsonReply` for server replies, and the shared thread, socket and subprocess helpers), and a lint rule bans the raw call elsewhere where one can.
- One correction is not a new absolute: apply a review comment where it applies, and do not rewrite working code to match a preference.
- Evidence over claims: a pull request shows the commands and results, a test that failed before the fix, screenshots of a screen in Live light, Live dark and Analyzer, and a run against an isolated fixture app for server behaviour, never the operator's live app or data.

### Lint and type checks

Run before every commit and again right before every push, because CI's `backend-lint-changed` checks the branch as pushed and blocks the merge:

```bash
uv run python scripts/lint_changed.py --base origin/main         # --fix formats and fixes new files first
uv run ruff check --config ruff-strict.toml <new files>          # the strict set new files must pass
```

- New files pass `ruff-strict.toml` and mypy in full; modified files pass the base rules on the lines they change. Old files are brought up to the strict set by cleaning them, never by loosening the rules.
- Never silence a correctness rule (`F`, `B`, `BLE`, `TID251`). A boundary `except Exception:` whose handler calls `logger.exception(...)` needs no `# noqa`, because Ruff (0.16) does not flag it. Any other `# noqa` names its code and reason on the same line.
- `Any` appears only where data crosses a JSON or broker boundary, narrowed to a dataclass or `TypedDict` once parsed; a `# type: ignore` names its error code and reason. A function changed in an old file is annotated by its author, because the tool does not check old files.
- TypeScript is `strict`: no new `any`, `as unknown as` or `@ts-ignore`; a `@ts-expect-error` carries its reason and is only for a library's own type bug.

### Comments say what the code cannot

Write a comment for why a non-obvious choice was made, a fact forced from outside the code (a broker or exchange API quirk, with the broker and the date seen), a security invariant or known open risk, a link to an upstream issue, or the Google-style docstring of a public module, class or function. Do not narrate the next line, restate a name, keep history ("used to", PR or issue numbers), leave commented-out code or draw banners, because git holds history and the rest goes stale. A past failure that explains the code belongs in the comment once, as the reason. When code needs a paragraph to explain a surprise, change the code; a comment never explains why the right fix was skipped.

### Size and shape

- A function does one thing; past the strict limits, split it.
- Routes stay thin (validate, call `services/`, shape the response), because business rules, broker calls and database writes in `services/` and `database/` can be tested without Flask.
- A file past about 1,000 lines is split by responsibility before more is added, and a new feature gets its own module rather than growing the largest files (`blueprints/agent.py`, `database/agent_db.py`).
- One definition of each thing: search `utils/` and the shared helpers before writing one, because a second copy drifts.
- Names use the trader's terms and this platform's words; no `data2`, `tmp`, `helper`, `mgr` or abbreviations a newcomer must decode.

### Errors

- Catch the narrowest exception you can act on. `except Exception` belongs only at a boundary (a route, a thread or job loop, a broker adapter's outermost call) and always logs with `logger.exception()`.
- Never swallow an error silently; if ignoring one is right, the comment says why and the code logs it at debug level.
- Validate input once, at the boundary (route, tool or API schema), and trust the validated type behind it. Read a body with `request.get_json(silent=True)` and answer 400 to anything that is not a JSON object before reading a field. A boolean is JSON `true` or `false`, a quantity a whole number, a price a finite positive number, an exchange or product one of its listed values: never `bool(value)`, `int(value)` or a default for an unknown value, because `bool("false")` is True and a defaulted unknown value acts on something the caller never sent.
- Fail closed. When a value that gates an order, an account, a permission or a capability is missing, loading, `None` or unreadable, refuse or keep the restrictive path and say why; never substitute a valid-looking value (a zero, a fallback lot size, the built-in bot, "enabled", a guessed window). In TypeScript, server state is loading, error or a value, and `null` is never read as `true` or `false` for a gate.
- A failure is never a success. A broker or service error goes back as an error, including one sent over HTTP 200. A failed read is never an empty list or a zero (`if value is None`, never `value or 0`). A bulk action (cancel all, close all, square-off) reports success only when every read and order it depends on succeeded, and lists the ones that did not. A page checks a helper's result before showing success or navigating.
- Nothing is deleted before its replacement is complete: build the new rows first and swap them in one transaction, so a master contract download that fails keeps the old symbol table and records the failure.

### Tests

```bash
uv run pytest test/ -v                                  # backend
cd frontend && npm run lint && npm run test:run && npm run build
```

- A bug fix ships with a test that fails without the fix: run it against the old code and watch it fail (the `verify` skill).
- A new service function, route or agent tool gets tests for the normal path, each refusal, and its boundaries (empty, at the limit, one past it).
- A test can fail: a fake never returns the end state the test asserts, an `all()` or `every()` runs over a list known to be non-empty, the expected value is written out rather than computed by the code under test, and a wait is on a condition, never a fixed sleep.
- New shared mutable state (a registry, a cache, a claim, a reconnect) ships a race test that lands the competing call between the check and the write.
- Tests never touch a live broker account, a real `.env` or the operator's databases; a test that needs the network is skipped unless explicitly enabled.
- A test's name states the behaviour it checks (`test_order_refused_when_market_closed`).
- A new test file goes into a pytest command in `.github/workflows/ci.yml`, because CI runs only the files its jobs name; `scripts/check_ci_test_files.py` fails otherwise.

### Dependencies

Adding a package is a decision the pull request explains: its licence is compatible with AGPL-3.0 (MIT, BSD, Apache-2.0, ISC, MPL-2.0 and LGPL are; proprietary, unlicensed, SSPL and non-commercial are not), it is maintained (a release within the last year) and duplicates nothing in `uv.lock` or `frontend/package-lock.json`, and it is added with `uv add` (or `npm install` in `frontend/`) with the lock file committed alongside.

### Pull requests

- One concern per pull request: a refactor, a dependency bump and a behaviour change go separately.
- Aim for under about 400 changed lines, not counting tests, lock files and generated files; a larger change is split into steps that each leave main working.
- The description says what changed, why, how it was verified (commands and results), and what is not covered.
- cubic and the ChatGPT Codex connector review every pull request, often after CI has started, so green CI is not enough: answer and resolve every thread before the merge (the `review-bots` skill).

### Definition of done

1. `uv run python scripts/lint_changed.py --base origin/main` passes (Ruff and mypy).
2. The change's tests pass, the gthread gates pass on the changed files, and the gthread suite passes on Linux or WSL.
3. If `frontend/` changed: `npm run lint`, `npm run test:run` and `npm run build` pass there, and the `react-audit` skill has run.
4. `fd-audit` has run for anything that opens a file descriptor or grows a cache or registry, and `verify` backs every claim that something is fixed or safe.
5. A schema change has its migration, and a change a user can see has its changelog stanza and docs.
6. Every description of the old behaviour is updated in the same commit: docstrings and module contracts, UI hints and error sentences, agent prompts, skills, README, install docs and this file. Search for the old wording. Prose names no counts, file paths or line numbers that will drift, and every command a doc or skill gives has been run from a clean checkout.
7. Every cubic and Codex review thread is answered and resolved.
8. The `production-grade` self-review has run on the final diff, and every correction made during review became a check where one can catch it.

## Frontend build

`frontend/dist/` is in `.gitignore` so contributors cannot commit half-built artifacts, but on `main` it is tracked: the `commit-dist` job in `.github/workflows/ci.yml` force-adds the freshly built dist to `main` after every successful push.

- Production servers and backend-only contributors need no Node.js, because a plain `git pull` from `main` brings the latest UI; this is the canonical upgrade path.
- React developers run `cd frontend && npm install && npm run build` (or `npm run dev`) locally, since the local `.gitignore` will not track their output.
- A feature branch CI has not built may carry a stale or missing `dist/`; build locally or rebase onto recent `main`.
- A local build on a branch cut from `main` rewrites tracked files under `frontend/dist/`, and the commit carries source only, so:
  - To check that a change builds, build outside the repository: `npm --prefix frontend run build -- --outDir <scratch folder> --emptyOutDir`. `frontend/dist/` is never touched.
  - To try a change in the app (`uv run app.py` serves only `frontend/dist/`), build in place, never stage it (`git add -A -- . ':!frontend/dist'`), and when done ask the person to run `git checkout -- frontend/dist`. Claude does not run it: the deny rules in `.claude/settings.json` leave commands that discard changes to a person.

## Configuration and first start

- Config lives in `.env`; `VALID_BROKERS` gates which broker plugins load, and plugins are discovered at startup only.
- A first start with no `.env` creates it from `.sample.env` (`utils/env_check.create_env_from_sample`) with fresh `APP_KEY`, `API_KEY_PEPPER` and `FERNET_SALT`, owner-only permissions and no broker, so a fresh download runs with `uv run app.py` alone. It never does so when `db/openalgo.db` exists, because new keys would make every stored secret unreadable.
- A `.env` copied from `.sample.env` unchanged starts too: the placeholder keys are replaced on first start (`_generate_keys_on_first_run`, `_ensure_fernet_salt`) and the `<broker>` placeholder means no broker. An existing `.env` keeps its real keys and broker values, because startup only ever replaces the public placeholders.
- A new placeholder secret in `.sample.env` belongs in `_NEW_ENV_SECRETS`, or a fresh install starts with the public placeholder as its secret.
