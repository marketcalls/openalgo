# Device Sign-in Implementation Plan

The design is [device-auth.md](device-auth.md); read it first. This plan
builds it in 24 small tasks, each one reviewable on its own and each ending in
its own commit. Earlier tasks are pure modules with no wiring, so nothing
reaches a running server until task 17.

## Before starting

- Work on branch `feat/device-auth` in its own worktree. Never touch another
  checkout that serves a live OpenAlgo, never stop or call that server, and
  never run a second instance on its ports: a scratch instance for manual
  checks (task 24) uses its own `.env` with `FLASK_PORT=5100`,
  `WEBSOCKET_PORT=8865`, `ZMQ_PORT=5655` and its own `DATABASE_URL`, because
  two instances on one `ZMQ_PORT` race for the proxy's bind.
- `gh run list --workflow CI --branch main`: main must be green before the
  first commit (CLAUDE.md).
- `uv sync`. Always `uv run ...`.

## Test conventions used throughout

- Python tests live flat in `test/` as `test_*.py`; pytest config is in
  `pyproject.toml` (`pythonpath = ["."]`, `testpaths = ["test"]`, `addopts =
  "-v --timeout=60"`). `test/conftest.py` already points `DATABASE_URL` at
  `db/openalgo-test.db`, `LOG_DIR` at `log/test`, disables dotenv and resets
  broker-key staging per test. Run one file with `uv run pytest
  test/<file>.py -v`.
- Flask tests build a minimal `Flask(__name__)` app and register only the
  blueprint under test, as `test/test_alerts_api.py` does. Session-protected
  routes get a session through `client.session_transaction()`.
- Database tests point the module's engine at a `tmp_path` SQLite file
  (monkeypatch the module's `engine` and `db_session`), never at a shared file,
  and clear every module-level cache the code under test owns (the grant cache,
  the key-set cache) in an autouse fixture.
- Races are staged at the write, not before the last check (CLAUDE.md "Tests
  for a race land the competing writer at the write"): patch the function that
  performs the `UPDATE` to run the competitor first, or use a
  `threading.Barrier` in a `test/test_gthread_*.py` file. The gthread suite runs
  on Linux or WSL with `uv pip install "gunicorn>=25.0,<26" "eventlet==0.41.2"`
  then `.venv/bin/python -m pytest test/test_gthread_*.py -o addopts=""
  --timeout=120 -rfs`.
- WebSocket proxy tests build `WebSocketProxy.__new__(WebSocketProxy)`, set the
  attributes the code reads, and drive coroutines with `asyncio.run`, as
  `test/test_websocket_cache_invalidation.py` does. No port is bound.
- Migration tests copy a populated database, force it back to the old schema
  and run the script twice, as the `test/test_migrate_*.py` files do.
- Repository files are read with `encoding="utf-8"`.
- Frontend tests are Vitest files next to the page (`src/pages/X.test.tsx`),
  run with `cd frontend && npx vitest run <file>`; lint with `npx biome check
  <files>`. A local build rewrites tracked `frontend/dist/`; never stage it
  (`git add -A -- . ':!frontend/dist'`).
- Python lint: `uv run ruff check <files>` and `uv run ruff format <files>`.
- Commits: Conventional Commits, no emojis.

---

## Task 1: Switch, clients and scope catalogue

**Files:** `utils/device_auth/__init__.py`, `utils/device_auth/scopes.py`,
`utils/device_auth/clients.py`, `.sample.env`,
`test/test_device_auth_catalogue.py`.

**Interface:**

```python
# utils/device_auth/__init__.py
def device_auth_enabled() -> bool          # DEVICE_AUTH_ENABLED, True when absent
def device_auth_ready() -> tuple[bool, str | None]  # (ok, "turned_off" | "server_not_ready")

# utils/device_auth/scopes.py
@dataclass(frozen=True)
class Scope:
    name: str; label: str; description: str; grantable: bool; requires_totp: bool
SCOPES: tuple[Scope, ...]                  # read:market, read:account, write:orders, read:charts, write:charts
def grantable_names() -> list[str]
def reserved_names() -> list[str]
def parse_requested(raw: str | None, default: list[str]) -> list[str]  # raises InvalidScope

# utils/device_auth/clients.py
@dataclass(frozen=True)
class DeviceClient:
    client_id: str; display_name: str; default_scopes: tuple[str, ...]
FIRST_PARTY_CLIENTS: dict[str, DeviceClient]
def get_client(client_id: str) -> DeviceClient | None
def clean_device_name(raw: str | None, client: DeviceClient) -> str
```

**Tests that prove it:** the switch reads `True`, `true`, absent as on and
`False` as off; a pepper under 32 characters gives `server_not_ready`; the
three grantable scope names equal `utils.mcp_tool_registry`'s constants;
`read:charts` and `write:charts` exist, are not grantable and are refused by
`parse_requested`; an unknown scope is refused; an empty request gets the
client's defaults; `clean_device_name` trims, caps at 40, drops control
characters and falls back to the display name; `.sample.env` carries
`DEVICE_AUTH_ENABLED = 'True'` (read with `encoding="utf-8"`).

**Commit:** `feat(device-auth): switch, first-party clients and scope catalogue`

## Task 2: User codes, device codes and digests

**Files:** `utils/device_auth/codes.py`, `test/test_device_auth_codes.py`.

**Interface:**

```python
USER_CODE_ALPHABET = "BCDFGHJKLMNPQRSTVWXZ"
def new_user_code() -> str                 # "BDKF-QRTW", from secrets.choice
def normalize_user_code(raw: str) -> str | None   # 8 alphabet chars or None
def new_device_code() -> str               # secrets.token_urlsafe(32)
def new_refresh_token() -> str             # "oadr_" + secrets.token_urlsafe(32)
def digest(value: str) -> str              # SHA-256 hex
```

**Tests that prove it:** every generated user code matches
`^[BCDFGHJKLMNPQRSTVWXZ]{4}-[BCDFGHJKLMNPQRSTVWXZ]{4}$` over 10,000 draws;
`normalize_user_code` accepts `bdkf qrtw`, `BDKF-QRTW`, `bdkfqrtw` and refuses
vowels, digits and wrong lengths; generation uses `secrets` (patch
`secrets.choice` and see it called); device codes are 43 characters; refresh
tokens start `oadr_`; `digest` is stable and 64 hex characters.

**Commit:** `feat(device-auth): user codes, device codes and their digests`

## Task 3: Bounded JSONL audit helper

**Files:** `utils/jsonl_audit.py`, `utils/device_auth/audit.py`,
`test/test_device_auth_audit.py`.

**Interface:**

```python
# utils/jsonl_audit.py
class BoundedJsonlLog:
    def __init__(self, path: Path, *, max_lines: int = 5000, trim_bytes: int = 2_000_000) -> None
    def append(self, entry: dict) -> None   # best effort, never raises; one threading.Lock per instance

# utils/device_auth/audit.py
FORBIDDEN_KEYS = {"access_token", "refresh_token", "device_code", "user_code", "totp_code", "apikey", "api_key", "token"}
def audit(event: str, **fields) -> None    # adds ts and ip (get_real_ip when in a request); drops FORBIDDEN_KEYS
```

The trim is the one in `blueprints/mcp_http.py` (`_trim_audit_log_locked`):
keep the last `max_lines` once the file passes `trim_bytes`, written through a
temporary file and `os.replace`, rewriting in place on Windows'
`PermissionError`. `mcp_http.py` is not changed.

**Tests that prove it:** lines are valid JSON with `ts` and `event`; a file
past the threshold is cut to exactly `max_lines` complete lines; a failing
write is logged with `logger.exception` and does not raise; forbidden keys
never reach the file even when passed; 8 threads appending 500 lines each
leave 4000 complete lines (the lock holds).

**Commit:** `feat(device-auth): bounded JSONL audit log`

## Task 4: Database module

**Files:** `database/device_auth_db.py`, `utils/db_sessions.py` (add
`("database.device_auth_db", "db_session")`), `test/test_device_auth_db.py`.

**Interface:** ORM models `DeviceAuthorization`, `DeviceGrant`,
`DeviceRefreshToken` with the columns and indexes of the design's data model;
`engine = create_db_engine()`; `db_session = scoped_session(...)`;
`init_db()` (`create_all` for these three tables only), plus:

```python
def claim(model, row_id: int, *, where: dict, values: dict) -> bool
    # UPDATE model SET values WHERE id=row_id AND <where>; commit; True when one row changed
```

**Tests that prove it:** `init_db()` creates the three tables and the partial
unique index on `user_code_digest WHERE status = 'pending'` (two pending rows
with one digest fail; a pending and a consumed row with it succeed); `claim`
returns True once and False for the second caller; the engine is NullPool
(`isinstance(engine.pool, NullPool)`); `database.device_auth_db` is in the
`utils.db_sessions` registry, so `remove_all_scoped_sessions()` releases it.

**Commit:** `feat(device-auth): tables for sign-in requests, devices and refresh tokens`

## Task 5: Migration

**Files:** `upgrade/migrate_device_auth.py`, `upgrade/migrate_all.py` (append
to `MIGRATIONS`, add to `REQUIRED_MIGRATIONS`),
`test/test_migrate_device_auth.py`.

**Behaviour:** follows `upgrade/migrate_password_reset_grants.py`: resolves the
SQLite path against the project root, imports `_pragmas`, creates the three
tables, their indexes and `oauth_signing_keys` when it is missing (from the
`database.oauth_db` model, so the schema matches what Remote MCP creates),
prints what it did, `--status` reports without changing anything, a second run
changes nothing. It never generates a key.

**Tests that prove it:** on a copy of a populated database without the tables
(with and without the MCP tables present), the script creates them and leaves
every other table's row count unchanged; a second run is a no-op; `--status`
on the old schema reports the missing tables and changes nothing; on a
database that already has `oauth_signing_keys` with a row, the row is kept;
`migrate_all.py` lists the script and marks it required; the existing
`test/test_migrate_all.py` still passes.

**Commit:** `feat(device-auth): migration for the device sign-in tables`

## Task 6: Device access tokens

**Files:** `utils/device_auth/tokens.py`, `test/test_device_auth_tokens.py`.

**Interface:**

```python
DEVICE_ISSUER = "urn:openalgo:device-auth"
DEVICE_AUDIENCE = "urn:openalgo:api"
ACCESS_TTL = 900
class DeviceTokenError(Exception):
    kind: str   # "malformed" | "bad_signature" | "expired" | "wrong_token"
def issue_device_access_token(*, username: str, client_id: str, grant_public_id: str, scope: str) -> tuple[str, int, str]
def verify_device_access_token(token: str) -> dict
def _reset_key_cache_for_tests() -> None
```

Signs with `utils.oauth_keys.ensure_signing_key()` and `load_private_pem()`;
verifies against the keys `utils.oauth_keys.public_jwks()` returns, cached 60 s
in a `LockedTTLCache`, reloaded at most every 10 s on an unknown `kid`. Header
`typ` is `at+jwt`; RS256 only; 30 s leeway. `utils/oauth_tokens.py` is not
changed.

**Tests that prove it:** an issued token verifies and carries every claim in
the design; a token with `aud` set to the MCP audience, a real MCP token from
`utils.oauth_tokens.issue_access_token`, a token with `typ=JWT`, an `alg=none`
token and an HS256 token signed with the public key are all refused with
`wrong_token` or `bad_signature`; `utils.oauth_tokens.verify_access_token`
refuses a device token (MCP audience check); an expired token is `expired`,
one 20 s past `exp` still verifies; garbage is `malformed`; tokens naming an
unknown `kid` reload the key set once per 10 s, not per call (count
`public_jwks` calls); a key generated after the first verification is picked
up within the cache window.

**Commit:** `feat(device-auth): device access tokens with their own audience`

## Task 7: Device-facing addresses

**Files:** `utils/device_auth/public_base.py`,
`test/test_device_auth_public_base.py`.

**Interface:**

```python
class InvalidHost(ValueError): ...
def device_facing_base() -> str            # from the current request
def websocket_hint(base: str) -> dict      # {"url", "auth_field", "reachable_from_network"}
```

**Tests that prove it** (with `app.test_request_context`, setting
`environ_base` and headers):

| Case | Expected base | Expected WebSocket |
|---|---|---|
| `Host: 192.168.1.20:5000`, peer 192.168.1.23, `HOST_SERVER=http://127.0.0.1:5000` | `http://192.168.1.20:5000` | `ws://192.168.1.20:8765`, reachable when `WEBSOCKET_HOST=0.0.0.0`, not when `127.0.0.1` |
| `Host: demo.openalgo.in`, peer empty (Unix socket), `X-Forwarded-Proto: https`, `WEBSOCKET_URL=wss://demo.openalgo.in/ws` | `https://demo.openalgo.in` | `wss://demo.openalgo.in/ws` |
| Same headers from a public peer, `TRUST_PROXY_HEADERS` unset | `http://demo.openalgo.in` (forwarded header ignored) unless `HOST_SERVER` is `https://demo.openalgo.in` | |
| `TRUST_PROXY_HEADERS=TRUE`, `X-Forwarded-Host` | the forwarded host | |
| `Host: [fe80::1]:5000` | accepted | |
| `Host` with userinfo, a path, spaces, 300 characters | `InvalidHost` | |

**Commit:** `feat(device-auth): links and feed address from the address the device used`

## Task 8: Sign-in requests (service, part 1)

**Files:** `services/device_auth_service.py`,
`test/test_device_auth_requests.py`.

**Interface:**

```python
class DeviceFlowError(Exception):
    error: str; description: str; status: int; retry_after: int | None; interval: int | None
@dataclass(frozen=True)
class AuthorizationStart: device_code: str; user_code: str; expires_in: int; interval: int
def start_authorization(*, client_id, scope, device_name, ip, host, user_agent) -> AuthorizationStart
def lookup_request(user_code: str) -> dict | None   # what the approval page shows; None when not pending
def approve_request(*, user_code, scopes, totp_code, user, ip) -> dict  # {"ok": True} | {"ok": False, "reason": ...}
def deny_request(*, user_code, username, ip) -> bool
def poll(*, device_code, client_id, ip) -> dict      # token response, or raises DeviceFlowError
```

`poll` here answers every state except success. Task 10 adds the success
branch: an approved request is claimed (`claim(... where={"status":
"approved"}, values={"status": "consumed", ...})`) and the device is created
in the same transaction.

**Tests that prove it:** a new request is pending with digests only (no
plaintext code in any column); the 21st pending request and the 4th from one
IP get 429 `temporarily_unavailable` with `retry_after`; `lookup_request`
returns client, device name, scopes, IP, network class, host and age, and None
for unknown, expired or decided codes; approving with a scope outside the
request, with no scope, or with a reserved scope is refused; approving with
`write:orders` needs `user.verify_totp` to pass even when every Profile 2FA
switch is off; the fifth wrong code denies the request; approval is refused
when the account has no API key; polling before approval is
`authorization_pending`, polling twice within the interval is `slow_down`
with the interval raised by 5 (capped at 60), polling after expiry is
`expired_token`, after Deny is `access_denied`, with another client or
an unknown device code is `invalid_grant`; audit
entries `request.created`, `request.approved`, `request.denied` are written.

**Commit:** `feat(device-auth): sign-in requests, approval and polling`

## Task 9: Revocation over the bus

**Files:** `utils/device_auth/revocation_bus.py`,
`test/test_device_auth_revocation_bus.py`.

**Interface:**

```python
DEVICE_REVOKE_TOPIC = "DEVICE_REVOKE"
def publish_device_revoked(grant_public_id: str, username: str) -> bool
```

Publishes through `websocket_proxy.connection_manager.SharedZmqPublisher`
(`instance()`, `connect()`, `publish(topic, message)`), exactly as
`database/cache_invalidation.py` does. Never binds.

**Tests that prove it:** with a stub publisher, the topic and payload are
`DEVICE_REVOKE` and `{"action": "device_revoked", "grant_id": ..., "user_id":
...}`; a publisher failure is logged with `logger.exception` and returns
False without raising; a static check asserts the module contains no `bind(`.

**Commit:** `feat(device-auth): announce a device sign-out on the ZeroMQ bus`

## Task 10: Devices, refresh rotation and sign-out (service, part 2)

**Files:** `services/device_auth_service.py`,
`test/test_device_auth_grants.py`.

**Interface:**

```python
def _create_grant(session, request_row) -> dict       # grant + first refresh token + access token
# poll(): gains the success branch (claim the approved request, then _create_grant)
def refresh(*, refresh_token, client_id, scope, ip) -> dict
def sign_out(public_id: str, *, reason: str) -> bool
def sign_out_all(username: str, *, reason: str) -> int
def sign_out_by_refresh(refresh_token: str, client_id: str) -> None
def list_devices(username: str) -> dict                # {"active": [...], "recent": [...]}
def live_grant(public_id: str) -> GrantSnapshot | None # LockedTTLCache, 30 s
def touch(public_id: str, *, ip: str, via: str) -> None # at most once a minute per grant
def purge_expired(now: datetime | None = None) -> dict
```

Every sign-out drops the `live_grant` cache entry in-process and calls task
9's `publish_device_revoked`.

**Tests that prove it:** polling an approved request returns the token
response of the design, creates exactly one grant and one refresh token, and a
second poll is `invalid_grant`; a refresh returns a new refresh token, marks the old
one `rotated` and moves `expires_at` to 30 days after now; the old token
presented 30 s later with its successor unused gets a fresh token and marks
the successor `superseded`; the old token presented after the successor was
used, or after 61 s, revokes the grant with `reuse_detected` and returns
`invalid_grant`, and the successor stops working; a refresh may narrow scopes
and may not widen them; an expired refresh token, a revoked grant and a
client mismatch are `invalid_grant`; `sign_out` revokes the grant and its
tokens and `live_grant` returns None at once without waiting for the cache;
`list_devices` splits active and recently signed-out devices with their
reasons; `touch` writes once per minute (patched clock); `purge_expired`
removes exactly the rows the design's retention rules name.

**Commit:** `feat(device-auth): device grants, refresh rotation and sign-out`

## Task 11: Race tests under real threads

**Files:** `test/test_gthread_device_auth_races.py`.

**Tests that prove it:** each test fails on a version without the
compare-and-set (show that first, then the real code), using a
`threading.Barrier` between two threads, or patching `claim` so the competitor
runs between the read and the `UPDATE`:

- two polls of one approved device code: exactly one gets tokens, the other
  `invalid_grant`, and exactly one grant exists;
- two refreshes of one current token: one rotation and one retry-grace
  answer, never two successors left both unrevoked;
- a sign-out landing between a refresh's lookup and its claim: the refresh
  fails and no live token remains for the grant;
- an approval and a Deny of one request at once: the request ends in exactly
  one of the two states.

Thread-leak checks, if any, name only threads this file starts.

**Commit:** `test(device-auth): races on code claim, refresh and sign-out`

## Task 12: Machine endpoints and discovery

**Files:** `blueprints/device_oauth.py`, `test/test_device_oauth_endpoints.py`.

**Interface:** `device_oauth_bp` (`/oauth/device`: `code`, `token`, `revoke`)
and `device_wellknown_bp` (`/.well-known/openalgo-device`), mapping
`DeviceFlowError` to RFC 6749 JSON with `Cache-Control: no-store`; the rate
limits of the design's table through `limiter.limit`.

**Tests that prove it:** discovery with the switch on returns every field of
the design with URLs built from the request's host, and with it off
`{"device_sign_in": false, "reason": "turned_off"}`; `code` returns the RFC
8628 fields and `verification_uri_complete` with the code; `token` maps every
error in the design's table to its status and body; a full happy path (code,
approve through the service, token, refresh, revoke) returns tokens that
`verify_device_access_token` accepts; a JSON body instead of a form is
`invalid_request`; the 11th `code` request in a minute from one IP is 429;
no response contains a `Set-Cookie`; a revoke with an unknown token is 200.

**Commit:** `feat(device-auth): device authorization, token and revoke endpoints`

## Task 13: Bearer check and the opt-in decorator

**Files:** `utils/device_auth/guard.py`, `test/test_device_auth_guard.py`.

**Interface:**

```python
@dataclass(frozen=True)
class DeviceIdentity:
    username: str; client_id: str; grant_id: str; scopes: frozenset[str]; jti: str; exp: int
class DeviceAuthError(Exception):
    status: int; error: str; message: str; scope: str | None; count_toward_ban: bool
def bearer_token() -> str | None
def authenticate_device_request(required_scope: str | None) -> DeviceIdentity
def device_auth_error_response(err: DeviceAuthError):   # JSON body + WWW-Authenticate
def session_or_device(scope: str): ...                  # decorator
def current_username() -> str | None
```

**Tests that prove it:** with a throwaway blueprint whose view is decorated
`@session_or_device("read:market")`: a browser session with no Bearer header
goes through `check_session_validity` unchanged (patch it and see it called);
a valid token with the scope passes and `current_username()` returns its
`sub`; a Bearer request with a session cookie but a bad token is 401 (the
cookie is not a fallback); a missing scope is 403 `insufficient_scope` with
`scope=` in `WWW-Authenticate`; a signed-out grant is 401; the switch off is
401 with the "turned off" sentence; a bad signature sets `count_toward_ban`,
an expired genuine token does not; no message contains a status code, an
exception name or the word "JWT".

**Commit:** `feat(device-auth): one Bearer check, usable by any blueprint`

## Task 14: The /api/v1 scope map

**Files:** `utils/device_auth/api_scope_map.py`,
`test/test_device_auth_api_scope_map.py`.

**Interface:**

```python
ANY_SCOPE = "any"
API_SCOPES: dict[tuple[str, str], str]       # (rule without trailing slash, method) -> scope or ANY_SCOPE
NOT_FOR_DEVICES: frozenset[tuple[str, str]]
def required_scope(rule: str, method: str) -> str | None   # None = refuse
```

The 77 pairs exactly as the design's tables list them.

**Tests that prove it:** build a Flask app, register `restx_api.api_v1_bp`,
walk `app.url_map` for every rule under `/api/v1` and every method except
`HEAD` and `OPTIONS`: each pair is in exactly one of `API_SCOPES` and
`NOT_FOR_DEVICES` (restx's own spec and root routes, if present, are in
`NOT_FOR_DEVICES`), so a new endpoint fails this test until it is classified;
the counts are 18, 17, 25, 1 and 16; every `write:orders` tool of
`utils.mcp_tool_registry.TOOL_SCOPES` that has a REST endpoint maps to
`write:orders` here; an unknown pair returns None.

**Commit:** `feat(device-auth): scope for every /api/v1 endpoint, deny by default`

## Task 15: The /api/v1 gate

**Files:** `utils/device_auth/api_gate.py`, `test/test_device_auth_api_gate.py`.

**Interface:**

```python
def install_api_v1_gate(bp) -> None          # bp.before_request(_gate)
def request_carries_api_key() -> bool         # JSON "apikey", query "apikey", X-API-KEY
def substitute_api_key(api_key: str) -> None  # _cached_json for bodies, args for GET
```

**Tests that prove it:**

- *Compatibility:* for a sample of endpoints (placeorder, quotes, funds,
  ticker GET, instruments GET, telegram/config GET with `X-API-KEY`), a request
  with an API key returns the same status and body with and without an added
  `Authorization: Bearer junk` header, and the gate never calls the verifier
  (patched to fail the test if called).
- *Substitution:* a Bearer request to `/api/v1/placeorder` with no `apikey`
  reaches `services.place_order_service.place_order` (patched) with the
  account's API key; a GET to `/api/v1/ticker/SBIN` reaches its service with
  `apikey` in `request.args`; the WSGI environ's body and `QUERY_STRING` are
  unchanged; regenerating the API key (`upsert_api_key`) between two requests
  makes the second use the new key.
- *Refusals:* unmapped, missing scope, signed-out grant, no API key, a body
  that is a JSON list, the switch off: each gives the design's status, body
  and `WWW-Authenticate`.
- *Ban accounting:* a junk token calls
  `InvalidAPIKeyTracker.track_invalid_api_key`; an expired genuine one does not.
- *Audit:* a `write:orders` request writes one `api.write` line with
  `params_hash` and no body; a read writes none and calls `touch`.
- *Werkzeug contract:* after `substitute_api_key`, `request.json`,
  `request.get_json()` and `request.get_json(silent=True)` return the
  substituted body for a request whose `Content-Type` is missing, and
  `request.args` holds the key; this test names the Werkzeug version it was
  written against so an upgrade that breaks it says why.
- *The key never leaves:* every mapped endpoint driven through the gate with
  `get_auth_token_broker` returning no session: the API key's value appears in
  no response body.

**Commit:** `feat(device-auth): accept device tokens on /api/v1 next to the API key`

## Task 16: Session API for the pages

**Files:** `blueprints/devices.py`, `test/test_devices_api.py`.

**Interface:** the seven routes of the design's session API table, every one
`@check_signed_in`, POSTs CSRF-checked, responses
`{"status": "success", ...}` or `{"status": "error", "message": <sentence>}`.

**Tests that prove it:** without a sign-in every route answers as
`check_signed_in` refuses; with a pre-broker sign-in (no broker login) the
lookup and approve work; approve passes the session's user to the service and
returns the trader sentences for each refusal; list returns only this user's
devices; sign-out of an unknown id is 404 and of a known one revokes it and
publishes (stub); sign-out-all signs out every device; the catalogue route
returns the grantable and reserved scopes with labels, the switch state and
`has_api_key`; the limits of the design's table apply.

**Commit:** `feat(device-auth): session API for approval and connected devices`

## Task 17: Startup wiring

**Files:** `utils/device_auth/startup.py`, `app.py`,
`test/test_device_auth_startup.py`.

**Interface:**

```python
def init_device_auth(app, csrf) -> bool
    # always: register device_wellknown_bp and install the /api/v1 gate
    # when ready: init_db(), oauth_db.init_db(), ensure_signing_key(), purge_expired(),
    #             register device_oauth_bp and devices_bp, csrf.exempt the three machine views
    # logs one INFO line saying on or off and why
```

`app.py` calls it right after `csrf.exempt(api_v1_bp)`, before the Remote MCP
block, in two lines.

**Tests that prove it:** on a minimal app with `CSRFProtect`: with the switch
on, the routes exist, the machine views are CSRF-exempt and the session views
are not, and a signing key exists afterwards even with `MCP_HTTP_ENABLED`
unset; with the switch off, only discovery and the gate exist; with a short
pepper, the feature reports `server_not_ready` and registers nothing else;
calling it with Remote MCP's blueprints also registered leaves `/oauth/token`
and the rest of MCP's routes resolving to MCP's views (no collision).

**Commit:** `feat(device-auth): register device sign-in at startup, on by default`

## Task 18: A password change signs every device out

**Files:** `blueprints/auth.py` (the four views `reset_password`,
`reset_password_email`, `change_password`, `change_password_api`),
`test/test_device_auth_password_signout.py`.

**Behaviour:** after the password is stored, each view calls
`sign_out_all(username, reason="password_changed")`, best effort (a failure is
logged and does not undo the password change). Logout paths do not.

**Tests that prove it:** each of the four views, driven with a valid request,
leaves no live grant; `/auth/logout` and a broker logout leave grants live; a
`sign_out_all` that raises still completes the password change.

**Commit:** `feat(device-auth): a password change or reset signs out every device`

## Task 19: WebSocket proxy accepts device tokens

**Files:** `websocket_proxy/device_auth.py`, `websocket_proxy/server.py`,
`database/auth_db.py` (add `get_broker_name_for_user`),
`test/test_websocket_device_auth.py`.

**Interface:**

```python
# websocket_proxy/device_auth.py
@dataclass
class DeviceSocket:
    grant_id: str; username: str; scopes: frozenset[str]; exp: int
class DeviceSocketError(Exception):
    message: str
ACTION_SCOPES: dict[str, str | None]   # None = any valid token
def verify_for_socket(token: str) -> DeviceSocket   # verifier + live grant, inside session_cleanup()
def allowed(sock: DeviceSocket, action: str) -> bool

# websocket_proxy/server.py
self.device_sockets: dict[int, DeviceSocket]
async def _attach_adapter(self, client_id, user_id, broker_name) -> bool   # extracted, both paths call it
```

`authenticate_client` takes the API-key path whenever `api_key` or `apikey` is
present; otherwise `access_token` goes through `verify_for_socket`. The
extraction of `_attach_adapter` moves code without changing it: every existing
proxy test passes unchanged.

**Tests that prove it:** an `api_key` message behaves as before (existing
tests plus one asserting the device verifier is never called); an
`access_token` message authenticates, maps the user from `sub`, the broker
from `get_broker_name_for_user`, attaches the adapter once and answers with
`auth_method`, `scopes` and `expires_at`; a message with both uses the API
key; a bad, expired or signed-out token answers `AUTHENTICATION_ERROR` with the
design's sentences; the third failure closes the socket; a device socket
without `read:market` gets `NOT_PERMITTED` on `subscribe`, and without
`read:account` on `subscribe_orders`; `cleanup_client` removes the
`device_sockets` entry; the switch off refuses tokens with the "turned off"
sentence.

**Commit:** `feat(device-auth): device tokens on the WebSocket proxy`

## Task 20: WebSocket lifetime and revocation

**Files:** `websocket_proxy/server.py`, `websocket_proxy/device_auth.py`,
`test/test_websocket_device_lifetime.py`.

**Interface:**

```python
def revoked_among(grant_ids: set[str]) -> set[str]   # one query, inside session_cleanup()
async def _device_sweep(self) -> None                # every 15 s while running; started in start()
def _handle_device_revoke(self, data_str: str) -> None
```

`zmq_listener` routes `DEVICE_REVOKE` before market-data parsing, next to
`CACHE_INVALIDATE`.

**Tests that prove it:** re-authenticating on an open device socket with a new
token of the same grant updates `exp` and scopes, keeps the adapter and the
subscriptions, and answers `reauthenticated: true`; a new token of another
grant on that socket is refused; a sweep at `exp + 31 s` closes the socket
with 4401 and leaves API-key sockets alone; a `DEVICE_REVOKE` message closes
every socket of that grant with 4403 and no other; with the message dropped,
the sweep closes a revoked grant's socket from `revoked_among`; the sweep
makes one query however many sockets are open; a `DEVICE_REVOKE` topic never
reaches the market-data parser (no "Invalid topic format" warning).

**Commit:** `feat(device-auth): feed sessions end with the token or the sign-out`

## Task 21: Approval page

**Files:** `frontend/src/api/devices.ts`, `frontend/src/lib/deviceReturn.ts`,
`frontend/src/pages/DeviceApprove.tsx`, `frontend/src/pages/Login.tsx`,
`frontend/src/App.tsx` (public route `/device`), `blueprints/react_app.py`
(`/device`), tests `frontend/src/lib/deviceReturn.test.ts`,
`frontend/src/pages/DeviceApprove.test.tsx`, `test/test_react_app_device_routes.py`.

**Interface:**

```ts
// lib/deviceReturn.ts
export function rememberDeviceCode(code: string): void   // sessionStorage, try/catch
export function takeDeviceReturn(): string | null        // "/device?user_code=..." or null; only /device
```

Login navigates to `takeDeviceReturn()` when it returns a path, in place of
`data.redirect || '/broker'`, after the password and after the login TOTP.

**Tests that prove it:** a signed-out visit remembers the code and goes to
`/login`; after login the browser returns to `/device?user_code=...` and to
nothing else (a stored `//evil.example` or `/dashboard` is ignored); the page
shows the code, the "says it is" client sentence, the device name, origin and
age; boxes come from the catalogue response, at least one must stay ticked,
the authenticator field appears only with Trading ticked; Approve posts the
ticked scopes and the code; each refusal shows its sentence; with no API key
Approve is disabled with the link to `/apikey`; an `http` page on an
`https` install shows the use-the-domain sentence; the page has no Biome
errors and passes the project's accessibility helper
(`src/test/a11y-utils.ts`); `blueprints/react_app.py` serves `/device` to a
signed-out client with 200, not a counted 404.

**Commit:** `feat(device-auth): approval page with the code filled in`

## Task 22: Connected devices page

**Files:** `frontend/src/pages/ConnectedDevices.tsx`,
`frontend/src/App.tsx` (inside `Layout`), `frontend/src/config/navigation.ts`
(`profileMenuItems`, after API Key), `frontend/src/lib/brokerProfiles.ts`
(`PRE_BROKER_PATHS` gets `/devices`), `frontend/src/pages/ApiKey.tsx` (the
one line), `blueprints/react_app.py` (`/devices`), test
`frontend/src/pages/ConnectedDevices.test.tsx`.

**Tests that prove it:** rows show name, app, permission labels from the
catalogue, signed in, last used with network class, and the lapse date; Sign
out asks to confirm and then calls the API and removes the row; Sign out all
does the same for every row; recently signed-out devices show their reason in
words; the banners for the switch off and for no API key; the menu entry
exists and points to a route that resolves (the three registrations of
CLAUDE.md); the page opens before a broker login.

**Commit:** `feat(device-auth): connected devices page with sign-out`

## Task 23: Documentation

**Files:** `docs/api/README.md` (Authentication: the Bearer header for
signed-in devices, the precedence rule, the error fields, a pointer to the
scope map), `docs/prompt/websockets-format.md` (the `access_token`
authentication, re-authentication, close codes 4401 and 4403,
`NOT_PERMITTED`), `docs/prd/websocket-proxy.md` (the action table and the
sweep), `docs/prd/remote-mcp.md` (the signing key is shared with device
sign-in, whose tokens have their own audience), a user-guide page
`docs/userguide/` for signing in the mobile and TV apps and the Connected
devices page (LAN and domain addresses, the HTTPS cookie trap,
`WEBSOCKET_HOST`), `docs/INDEX.md` entries for the user guide,
`.sample.env` comment wording.

**Also, outside this repository:** the architecture and flow diagrams in
`openalgo-docs` that show authentication to `/api/v1` and the WebSocket proxy
(find them with `grep -rl "diagram-" --include=*.md` there) gain the device
path; edit each HTML source, re-render, check the PNG (CLAUDE.md
"Architecture changes also update the docs diagrams").

**Tests that prove it:** `test/test_device_auth_docs.py` reads each changed
file with `encoding="utf-8"` and asserts the facts that must not drift: the
discovery path, the endpoint paths, the 77 total and the five counts, the two
close codes, the switch name; links in `docs/INDEX.md` resolve.

**Commit:** `docs(device-auth): API, WebSocket, user guide and index`

## Task 24: Verification before review

No new code. Each step's output is kept for the pull request.

1. `uv run pytest test/ -v` passes; the device files pass alone too.
2. The gthread suite on Linux or WSL (command above) passes, with `-rfs` so
   failures are named.
3. `uv run ruff check .` on the changed files, `cd frontend && npx biome
   check` on the changed files, `npm run build` succeeds (and `frontend/dist`
   is not staged).
4. Run the **`fd-audit`** skill on the change (database sessions in the
   proxy, the new engine, the caches and their bounds, the sweep task).
5. Manual end to end on a scratch instance from this worktree with its own
   `.env` (ports 5100, 8865, ZeroMQ 5655, its own database): a code flow with
   `curl` (code, approve in a browser, token, `/api/v1/quotes` with Bearer,
   `/api/v1/placeorder` in analyzer mode, refresh), the WebSocket with
   `access_token` (authenticate, subscribe, re-authenticate, sign out from the
   page and see 4403), and the same with a token minted over the LAN address
   used on `127.0.0.1` to show the host-independent audience.
6. A request with an API key and a junk Bearer header to `/api/v1/quotes`
   gives the identical response as without the header.
7. `/security-review` on the branch.
8. The changelog stanza is written at release time through the
   **`version-bump`** skill: what changed, that it is on by default, the
   switch, `cd upgrade && uv run migrate_all.py` adds the tables, that
   regenerating the API key no longer signs out a device (it never held it),
   and that a password change signs every device out.

**Commit:** none, unless a step finds something; then a `fix(device-auth):`
commit per finding.

---

## Order and dependencies

```
1 -> 2 -> 3 -> 4 -> 5
6 (needs 1)            7 (needs 1)
8 (needs 2, 3, 4, 6)   9 (needs nothing earlier)
10 (needs 8, 9) -> 11 (races on 8 and 10)
12 (needs 7, 8, 10)
13 (needs 6, 10) -> 14 -> 15
16 (needs 8, 10)
17 (needs 12, 13, 15, 16)
18 (needs 10)
19 (needs 6, 10, 13) -> 20 (needs 9, 19)
21, 22 (need 16, 17)
23, 24 last
```

Tasks 6 and 7, 8 and 9, and 19 and 21 can be built in parallel by different
people once their inputs exist.
