# Device Sign-in Implementation Plan

> **Superseded in part (29 November 2026).** The four `.env` switches this plan
> names (`DEVICE_AUTH_ENABLED`, `DEVICE_AUTH_WRITE_ENABLED`,
> `DEVICE_AUTH_TRUSTED_PROXIES`, `DEVICE_AUTH_CLIENT_IP_HEADER`) no longer
> exist. The settings live on Admin, Device sign-in, stored in the database,
> off until the admin turns them on, and applied without a restart; the Docker
> installers write nothing for them. The design's
> [Configuration](device-auth.md#configuration) is current; this plan is kept
> as it was built.

The design is [device-auth.md](device-auth.md); read it first, including its
[Review resolution](device-auth.md#review-resolution) and the
[03:00 section](device-auth.md#independence-from-the-daily-0300-logout). This
plan builds it in 28 small tasks, each one reviewable on its own and each ending
in its own commit. Earlier tasks are pure modules with no wiring, so nothing
reaches a running server until task 20.

## Before starting

- Work on branch `feat/device-auth` in its own worktree. Never touch another
  checkout that serves a live OpenAlgo, never stop or call that server, and
  never run a second instance on its ports: a scratch instance for manual
  checks (task 28) uses its own `.env` with `FLASK_PORT=5100`,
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
  routes get a session through `client.session_transaction()`. CSRF tests turn
  `WTF_CSRF_ENABLED` on and wrap the app in `CSRFProtect`.
- Database tests point the module's engine at a `tmp_path` SQLite file
  (monkeypatch the module's `engine` and `db_session`), never at a shared file,
  and clear every module-level cache the code under test owns (the grant cache,
  the trusted-key cache, the confirmation budget) in an autouse fixture.
- Clock-dependent tests patch the module's clock as
  `test/test_websocket_session_expiry.py` does (an `ist()` helper and a
  patched `datetime`), never the global `time` module (use the `module_sleep`
  fixture for sleeps).
- Races are staged at the write, not before the last check (CLAUDE.md "Tests
  for a race land the competing writer at the write"): patch the function that
  performs the `UPDATE` or the cache fill to run the competitor first, or use a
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

## Task 1: Switches, clients and scope catalogue

**Files:** `utils/device_auth/__init__.py`, `utils/device_auth/scopes.py`,
`utils/device_auth/clients.py`, `.sample.env`,
`test/test_device_auth_catalogue.py`.

**Interface:**

```python
# utils/device_auth/__init__.py
def device_auth_enabled() -> bool          # DEVICE_AUTH_ENABLED, True when absent
def device_write_enabled() -> bool         # DEVICE_AUTH_WRITE_ENABLED, True when absent
def device_auth_ready() -> tuple[bool, str | None]  # (ok, "turned_off" | "server_not_ready")

# utils/device_auth/scopes.py
@dataclass(frozen=True)
class Scope:
    name: str; label: str; description: str; grantable: bool; default_ticked: bool
SCOPES: tuple[Scope, ...]                  # read:market, read:account, write:orders, read:charts, write:charts
def grantable_names() -> list[str]         # write:orders left out when device_write_enabled() is False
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

**Tests that prove it:** both switches read absent and `True` as on and
`False` as off; a pepper under 32 characters gives `server_not_ready`; the
three grantable names equal `utils.mcp_tool_registry`'s constants;
`write:orders` has `default_ticked=False` and the other two `True`; with
`DEVICE_AUTH_WRITE_ENABLED=False`, `write:orders` is not grantable and
`parse_requested` refuses it; `read:charts` and `write:charts` exist, are not
grantable and are refused; an unknown scope is refused; an empty request gets
the client's defaults; `clean_device_name` keeps `Pixel 8 (2)`, caps at 40,
and falls back to the display name for a Cyrillic lookalike, an emoji, a
control character or a name of only spaces (M-11); `.sample.env` carries the
four `DEVICE_AUTH_*` keys with their defaults.

**Commit:** `feat(device-auth): switches, first-party clients and scope catalogue`

## Task 2: Codes and pepper-keyed digests

**Files:** `utils/device_auth/codes.py`, `test/test_device_auth_codes.py`.

**Interface:**

```python
USER_CODE_ALPHABET = "BCDFGHJKLMNPQRSTVWXZ"
def new_user_code() -> str                 # "BDKF-QRTW", from secrets.choice
def normalize_user_code(raw: str) -> str | None   # 8 alphabet chars or None
def new_device_code() -> str               # secrets.token_urlsafe(32)
def new_refresh_token() -> str             # "oadr_" + secrets.token_urlsafe(32)
def digest(value: str) -> str              # HMAC-SHA256 hex under HKDF(API_KEY_PEPPER, info="openalgo device-auth v1")
```

The derived key is computed once per process from the pepper in the
environment (both the app and the proxy load `.env`).

**Tests that prove it:** every generated user code matches
`^[BCDFGHJKLMNPQRSTVWXZ]{4}-[BCDFGHJKLMNPQRSTVWXZ]{4}$` over 10,000 draws;
`normalize_user_code` accepts `bdkf qrtw`, `BDKF-QRTW`, `bdkfqrtw` and refuses
vowels, digits and wrong lengths; generation uses `secrets`; device codes are
43 characters; refresh tokens start `oadr_`; `digest` is stable for one pepper,
differs under another pepper, and is not the plain SHA-256 of the value (I-7).

**Commit:** `feat(device-auth): codes and pepper-keyed digests`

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
FORBIDDEN_KEYS = {"access_token", "refresh_token", "device_code", "user_code", "typed_code",
                  "password", "totp_code", "apikey", "api_key", "token"}
def audit(event: str, **fields) -> None    # adds ts and ip (task 7's resolver in a request); drops FORBIDDEN_KEYS
def warn(event: str, **fields) -> None     # audit plus one WARNING log line
```

The trim is the one in `blueprints/mcp_http.py` (`_trim_audit_log_locked`):
keep the last `max_lines` once the file passes `trim_bytes`, written through a
temporary file and `os.replace`, rewriting in place on Windows'
`PermissionError`. `mcp_http.py` is not changed. Until task 7 lands, `ip` comes
from a parameter the caller passes.

**Tests that prove it:** lines are valid JSON with `ts` and `event`; a file
past the threshold is cut to exactly `max_lines` complete lines; a failing
write is logged with `logger.exception` and does not raise; forbidden keys
never reach the file even when passed; 8 threads appending 500 lines each
leave 4000 complete lines; `warn` writes the line and logs at WARNING.

**Commit:** `feat(device-auth): bounded JSONL audit log`

## Task 4: Database module

**Files:** `database/device_auth_db.py`, `utils/db_sessions.py` (add
`("database.device_auth_db", "db_session")`), `test/test_device_auth_db.py`.

**Interface:** ORM models `DeviceAuthorization`, `DeviceGrant`,
`DeviceRefreshToken` with the columns and indexes of the design's data model
(including `request_network`, `code_mismatches`, `approver_network`,
`absolute_expires_at`, `requested_ip`, `grace_used_at`);
`engine = create_db_engine()`; `db_session = scoped_session(...)`;
`init_db()` (`create_all` for these three tables only), plus:

```python
def claim(model, row_id: int, *, where: dict, values: dict) -> bool
    # UPDATE model SET values WHERE id=row_id AND <where>; commit; True when one row changed
```

**Tests that prove it:** `init_db()` creates the three tables and the partial
unique index on `user_code_digest WHERE status = 'pending'`; `claim` returns
True once and False for the second caller; the engine is NullPool; the module
is in the `utils.db_sessions` registry, so `remove_all_scoped_sessions()`
releases it.

**Commit:** `feat(device-auth): tables for sign-in requests, devices and refresh tokens`

## Task 5: Migration

**Files:** `upgrade/migrate_device_auth.py`, `upgrade/migrate_all.py` (append
to `MIGRATIONS`, add to `REQUIRED_MIGRATIONS`),
`test/test_migrate_device_auth.py`.

**Behaviour:** follows `upgrade/migrate_password_reset_grants.py`: resolves the
SQLite path against the project root, imports `_pragmas`, creates the three
tables, their indexes and `oauth_signing_keys` when it is missing (from the
`database.oauth_db` model), prints what it did; `--status` reports without
changing anything; a second run changes nothing; it never generates a key.

**Tests that prove it:** on a copy of a populated database without the tables
(with and without the MCP tables present), the script creates them and leaves
every other table's row count unchanged; a second run is a no-op; `--status`
on the old schema reports the missing tables and changes nothing; an existing
`oauth_signing_keys` row is kept; `migrate_all.py` lists the script and marks
it required; `test/test_migrate_all.py` still passes.

**Commit:** `feat(device-auth): migration for the device sign-in tables`

## Task 6: Device access tokens and key trust

**Files:** `utils/device_auth/tokens.py`, `test/test_device_auth_tokens.py`.

**Interface:**

```python
DEVICE_ISSUER = "urn:openalgo:device-auth"
DEVICE_AUDIENCE = "urn:openalgo:api"
ACCESS_TTL = 900
class DeviceTokenError(Exception):
    kind: str   # "malformed" | "bad_signature" | "expired" | "wrong_token"
def trusted_public_keys() -> KeySet        # rows whose PEM inside the keys dir matches public_jwk; cached
def issue_device_access_token(*, username, client_id, grant_public_id, scope, not_after: int | None) -> tuple[str, int, str]
def verify_device_access_token(token: str) -> dict
def replace_signing_key_now() -> str       # generate_keypair(), demote every other row with rotated_at past the overlap window; returns kid
def _reset_key_cache_for_tests() -> None
```

Signs with `utils.oauth_keys.ensure_signing_key()` and `load_private_pem()`.
Trusts a row only when its `private_path` resolves inside the keys directory
and the PEM's public half equals `public_jwk`; caches the derived keys per
`(kid, path, mtime)` for 60 s and reloads at most every 10 s on an unknown
`kid`. `utils/oauth_tokens.py` is not changed.

**Tests that prove it:** an issued token verifies and carries every claim of
the design, and `exp` never passes `not_after`; a token with the MCP audience,
a real MCP token from `utils.oauth_tokens.issue_access_token`, a token with
`typ=JWT`, an `alg=none` token and an HS256 token signed with the public key
are refused; `utils.oauth_tokens.verify_access_token` refuses a device token;
expired and leeway cases; a row planted in `oauth_signing_keys` with an
attacker's JWK and a token signed by the attacker's key is refused, both with
`private_path` outside the keys dir and pointing at a file whose key differs
(I-7); unknown-`kid` reload throttling (count loader calls); after
`replace_signing_key_now()` a token signed by the previous key is refused at
once while MCP's `public_jwks()` no longer lists the old key.

**Commit:** `feat(device-auth): device access tokens and trusted signing keys`

## Task 7: Client address and network

**Files:** `utils/device_auth/client_ip.py`, `install/install-docker.sh`,
`install/install-docker-multi-custom-ssl.sh`,
`test/test_device_auth_client_ip.py`.

**Interface:**

```python
def client_address() -> str                # resolved per the design, for the current request
def client_address_from_headers(peer: str | None, headers: Mapping[str, str]) -> str  # also used by the proxy
def network_class(ip: str) -> str          # "local network" | "internet" | "unknown"
def same_network(a: str, b: str) -> bool
def request_is_tls() -> bool               # direct TLS, or X-Forwarded-Proto https from a trusted proxy
```

The Docker installers append `DEVICE_AUTH_TRUSTED_PROXIES =
'local,docker_gateway'` to `.env` beside their existing `TRUST_PROXY_HEADERS`
line. `docker_gateway` is read from `/proc/net/route` once.

**Tests that prove it (I-2):**

| Peer | Headers | Settings | Client address |
|---|---|---|---|
| empty (Unix socket) | `X-Real-IP: 49.36.12.7`, `CF-Connecting-IP: 192.168.1.23`, `True-Client-IP: 10.0.0.5` | defaults | `49.36.12.7` |
| `127.0.0.1` | `X-Forwarded-For: 192.168.1.23, 49.36.12.7` | header `X-Forwarded-For` | `49.36.12.7` (right-most) |
| `203.0.113.9` (not trusted) | `X-Real-IP: 192.168.1.23` | defaults | `203.0.113.9` |
| `127.0.0.1` | `CF-Connecting-IP: 192.168.1.23` only | defaults | `127.0.0.1` (no `X-Real-IP`, so the peer) |
| `127.0.0.1` | `CF-Connecting-IP: 1.2.3.4` | header `CF-Connecting-IP` | `1.2.3.4` |
| `172.17.0.1` = gateway | `X-Real-IP: 49.36.12.7` | `local,docker_gateway` | `49.36.12.7` |
| `172.17.0.1` = gateway | `X-Real-IP: 192.168.1.23` | `local` | `172.17.0.1`, class `unknown` |

Also: `X-Forwarded-Host` never changes anything; `X-Forwarded-Proto: https`
counts only from a trusted peer; the classes of loopback, RFC 1918, CGNAT,
link-local, ULA and public addresses; `same_network` for equal addresses, two
local ones, one /24, two different /24s, one /64, and anything `unknown`
(never same); a startup check logs one WARNING in a container whose peers are
the untrusted gateway; both Docker installers contain the `.env` line (read
with `encoding="utf-8"`).

**Commit:** `feat(device-auth): one trusted way to read the client's address`

## Task 8: Device-facing links

**Files:** `utils/device_auth/public_base.py`,
`test/test_device_auth_public_base.py`.

**Interface:**

```python
class InvalidHost(ValueError): ...
def device_facing_base() -> str            # from the current request's Host and request_is_tls()
def websocket_hint(base: str) -> dict      # {"url", "auth_field", "reachable_from_network"}
def host_is_recognised(host: str) -> bool  # HOST_SERVER's, WEBSOCKET_URL's, or this machine's addresses
```

**Tests that prove it:**

| Case | Expected base | Expected WebSocket |
|---|---|---|
| `Host: 192.168.1.20:5000`, LAN peer, `HOST_SERVER=http://127.0.0.1:5000` | `http://192.168.1.20:5000` | `ws://192.168.1.20:8765`, reachable with `WEBSOCKET_HOST=0.0.0.0`, not with `127.0.0.1` |
| `Host: demo.openalgo.in`, Unix-socket peer, `X-Forwarded-Proto: https`, `WEBSOCKET_URL=wss://demo.openalgo.in/ws` | `https://demo.openalgo.in` | `wss://demo.openalgo.in/ws` |
| Same headers from an untrusted public peer | `http://demo.openalgo.in` unless `HOST_SERVER` is `https://demo.openalgo.in` | |
| `X-Forwarded-Host: evil.example` from a trusted peer | built from `Host`, not the forwarded host | |
| `Host: [fe80::1]:5000` | accepted | |
| `Host` with userinfo, a path, spaces, 300 characters | `InvalidHost` | |

`host_is_recognised` is true for `HOST_SERVER`'s and `WEBSOCKET_URL`'s hosts
and a patched `psutil.net_if_addrs()` address, false otherwise.

**Commit:** `feat(device-auth): links and feed address from the address the device used`

## Task 9: Sign-in requests (service, part 1)

**Files:** `services/device_auth_service.py`,
`test/test_device_auth_requests.py`.

**Interface:**

```python
class DeviceFlowError(Exception):
    error: str; description: str; status: int; retry_after: int | None; interval: int | None
@dataclass(frozen=True)
class AuthorizationStart: device_code: str; user_code: str; expires_in: int; interval: int
def start_authorization(*, client_id, scope, device_name, ip, host, user_agent) -> AuthorizationStart
def lookup_request(*, user_code, viewer, viewer_ip) -> dict | None
    # page data: client, device name, scopes with default ticks, request ip/network/host (or "not recognised"),
    # age, same_network, show_code (False on a different network); audits request.viewed
def approve_request(*, user_code, scopes, typed_code, user, ip, password_fresh: bool) -> dict
    # {"ok": True} | {"ok": False, "reason": "not_fresh"|"code_required"|"code_mismatch"|"denied"|"no_api_key"|"invalid_scope"|"gone"}
def deny_request(*, user_code, username, ip) -> bool
def poll(*, device_code, client_id, ip) -> dict      # every state but success; task 11 adds success
```

**Tests that prove it:** a new request is pending with keyed digests only (no
plaintext code in any column); the 21st pending request and the 4th from one
resolved address get 429 `temporarily_unavailable` with `retry_after`, and
forged `CF-Connecting-IP` values from one real client do not dodge the per-address
cap (I-2); `lookup_request` returns the page data, `show_code=False` and
`same_network=False` when the viewer is on another network, and None for
unknown, expired or decided codes; approval is refused with `not_fresh` when
the password check is stale; on a different network it is refused without a
typed code (`code_required`) and with a wrong one (`code_mismatch`), the third
mismatch denies the request; on the same network no typed code is needed;
approval needs no authenticator code even with `write:orders` (owner decision
9, so `User.verify_totp` is never called: patch it to fail the test);
`write:orders` is granted only when it is in the posted scopes, never by
default; a scope outside the request, an empty set, a reserved scope, or
`write:orders` with writes switched off is refused; no API key is refused;
polling before approval is `authorization_pending`, twice within the interval
`slow_down` with the interval raised by 5 (capped at 60), after expiry
`expired_token`, after Deny `access_denied`, with another client or an unknown
device code `invalid_grant`; audit entries `request.created`,
`request.viewed`, `request.code_mismatch`, `request.approved` (with
`same_network` and `code_typed`) and `request.denied`.

**Commit:** `feat(device-auth): sign-in requests, approval rules and polling`

## Task 10: Revocation over the bus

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
...}`; a publisher failure is logged with `logger.exception` and returns False
without raising; a static check asserts the module contains no `bind(`.

**Commit:** `feat(device-auth): announce a device sign-out on the ZeroMQ bus`

## Task 11: Devices, refresh rotation and sign-out (service, part 2)

**Files:** `services/device_auth_service.py`,
`test/test_device_auth_grants.py`.

**Interface:**

```python
def _create_grant(session, request_row) -> dict       # grant + first refresh token + access token
# poll(): gains the success branch (claim the approved request, then _create_grant)
def refresh(*, refresh_token, client_id, scope, ip) -> dict
def sign_out(public_id: str, *, reason: str) -> bool
def sign_out_all(username: str, *, reason: str, replace_signing_key: bool = False) -> int
def sign_out_by_refresh(refresh_token: str, client_id: str) -> None
def list_devices(username: str) -> dict                # {"active": [...], "recent": [...]}
def live_grant(public_id: str) -> GrantSnapshot | None # LockedTTLCache.get_or_load, 30 s
def touch(public_id: str, *, ip: str, via: str) -> None # at most once a minute per grant
def purge_expired(now: datetime | None = None) -> dict
```

Every sign-out commits, then calls `grant_cache.invalidate(public_id)`, then
`publish_device_revoked` (I-5). A grant with `write:orders` gets
`absolute_expires_at = approved + 90 days` (M-5).

**Tests that prove it:** polling an approved request returns the design's
token response, creates exactly one grant and one refresh token, and a second
poll is `invalid_grant`; a refresh returns a new refresh token, marks the old
one `rotated` and moves `expires_at` to 30 days after now; the old token
presented 30 s later with the same client and its successor unused gets a
fresh token, marks the successor `superseded` and sets `grace_used_at`; the
same old token presented a second time within the 60 s is reuse and revokes
the grant (M-4); the old token presented with another `client_id` is refused
without using the grace; the old token after the successor was used, or after
61 s, revokes the grant with `reuse_detected`; a refresh may narrow scopes and
may not widen them; an expired refresh token, a revoked grant and a client
mismatch are `invalid_grant`; a Trading grant refreshed past 90 days is
`invalid_grant` and listed as `trading_period_ended`, while a read-only grant
keeps rolling (patched clock); access tokens never outlive
`absolute_expires_at`; `sign_out` revokes the grant and its tokens, and
`live_grant` returns None at once; `sign_out_all(replace_signing_key=True)`
calls `replace_signing_key_now` and writes `signing_key.replaced`;
`list_devices` gives the approved-from and requested-from addresses, the
"New" flag for 24 hours, both dates, and recent sign-outs with their reasons;
`touch` writes once per minute; `purge_expired` removes exactly the rows the
retention rules name.

**Commit:** `feat(device-auth): device grants, refresh rotation and sign-out`

## Task 12: Race tests under real threads

**Files:** `test/test_gthread_device_auth_races.py`.

**Tests that prove it:** each test first shows the defect on a version without
the guard, then passes on the real code:

- two polls of one approved device code: exactly one gets tokens and exactly
  one grant exists;
- two refreshes of one current token: one rotation and at most one grace
  answer, never two live successors;
- **the cache fill (I-5):** patch the grant loader so that, after it has read
  the live row and before `get_or_load` stores it, `sign_out` runs and commits;
  the next `live_grant` must return None. A version that drops the entry with
  `pop()` before the commit, or fills with a plain assignment, fails this test;
- a sign-out landing between a refresh's lookup and its claim: the refresh
  fails and no live token remains;
- an approval and a Deny of one request at once: it ends in exactly one state.

Thread-leak checks, if any, name only threads this file starts.

**Commit:** `test(device-auth): races on code claim, refresh, cache fill and sign-out`

## Task 13: Machine endpoints and discovery

**Files:** `blueprints/device_oauth.py`, `test/test_device_oauth_endpoints.py`.

**Interface:** `device_oauth_bp` (`/oauth/device`: `code`, `token`, `revoke`)
and `device_wellknown_bp` (`/.well-known/openalgo-device`), mapping
`DeviceFlowError` to RFC 6749 JSON with `Cache-Control: no-store`; the
design's limits with these key functions:

```python
def key_client() -> str            # client_address()
def key_token_request() -> str     # "dc:" + digest(device_code) or "rt:" + digest(refresh_token), by grant_type
```

**Tests that prove it:** discovery with the switch on returns every field of
the design with URLs from the request's host, `openalgo_version` as major and
minor only, `Cache-Control: no-store` and `Vary: Host` (M-8); with the switch
off `{"device_sign_in": false, "reason": "turned_off"}`; with writes off,
`write:orders` is missing from `scopes_supported`; `code` returns the RFC 8628
fields; `token` maps every error of the design's table to its status and body;
a full happy path (code, approve through the service, token, refresh, revoke);
a JSON body is `invalid_request`; `code` and `token` over plain HTTP from an
internet address are `invalid_request` with the https sentence, from a LAN
address they work, and behind a trusted proxy with `X-Forwarded-Proto: https`
they work (M-7); **flood (I-8):** 500 junk refresh requests and 100 junk
device-code polls from one address, then a valid refresh from another address
and from the same address both succeed, and no valid refresh ever receives
429; the 11th `code` request in a minute from one resolved address is 429 while
another address still gets codes; no response sets a cookie; a revoke with an
unknown token is 200; no view reads the session (patch `flask.session` access
to fail the test).

**Commit:** `feat(device-auth): device authorization, token and revoke endpoints`

## Task 14: Bearer check and the opt-in decorator

**Files:** `utils/device_auth/guard.py`, `test/test_device_auth_guard.py`.

**Interface:**

```python
@dataclass(frozen=True)
class DeviceIdentity:
    username: str; client_id: str; grant_id: str; scopes: frozenset[str]; jti: str; exp: int
class DeviceAuthError(Exception):
    status: int; error: str; message: str; scope: str | None; count_toward_ban: bool
def bearer_token() -> str | None           # Authorization header only
def authenticate_device_request(required_scope: str | None) -> DeviceIdentity
def device_auth_error_response(err: DeviceAuthError):   # JSON body + WWW-Authenticate
def session_or_device(scope: str): ...                  # decorator
def current_username() -> str | None
```

**Tests that prove it:** with a throwaway blueprint whose view is decorated
`@session_or_device("read:market")`: a browser session with no Bearer header
goes through `check_session_validity` unchanged (patched and seen called); a
valid token passes and `current_username()` returns its `sub`, with
`check_session_validity`, `is_session_valid` and every `flask.session` read
patched to fail the test (the token path never touches the web session); a
Bearer request with a session cookie but a bad token is 401; a missing scope is
403 with `scope=` in `WWW-Authenticate`; `write:orders` with writes off is 403;
a signed-out grant is 401; the switch off is 401 with the sentence; a bad
signature sets `count_toward_ban`, an expired genuine token does not; a token in
`?access_token=` or in a JSON field is not read; no message contains a status
code, an exception name or the word "JWT".

**Commit:** `feat(device-auth): one Bearer check, usable by any blueprint`

## Task 15: The /api/v1 scope map

**Files:** `utils/device_auth/api_scope_map.py`,
`test/test_device_auth_api_scope_map.py`.

**Interface:**

```python
ANY_SCOPE = "any"
API_SCOPES: dict[tuple[str, str], str]       # (rule without trailing slash, method) -> scope or ANY_SCOPE
NOT_FOR_DEVICES: frozenset[tuple[str, str]]  # the 17 endpoints plus restx's own routes
RESTX_OWN_ROUTES: frozenset[tuple[str, str]] # expected: ("/api/v1/swagger.json", "GET"), ("/api/v1", "GET")
def required_scope(rule: str, method: str) -> str | None   # None = refuse
```

**Tests that prove it:** build a Flask app, register `restx_api.api_v1_bp`,
walk `app.url_map` for every rule under `/api/v1` and every method except
`OPTIONS`: each pair is in exactly one of `API_SCOPES` and `NOT_FOR_DEVICES`;
the counts are 17, 17, 25 and 1 in `API_SCOPES` and 17 in `NOT_FOR_DEVICES`
besides `RESTX_OWN_ROUTES`, which are named one by one and must equal the set
of rules whose endpoint is restx's own (`specs`, `root`), so the walk cannot
skip them (M-14); `HEAD` is never mapped, so `required_scope(rule, "HEAD")`
is None for every rule, including the GET-mapped `/api/v1/ticker/<symbol>`
and `/api/v1/instruments`; `analyzer/toggle` is in `NOT_FOR_DEVICES` (M-3);
every MCP write tool with a REST endpoint other than `analyzer_toggle` maps to
`write:orders`.

**Commit:** `feat(device-auth): scope for every /api/v1 endpoint, deny by default`

## Task 16: The API key never reaches the order logs

**Files:** `database/apilog_db.py`, `test/test_apilog_strips_api_key.py`.

**Behaviour (M-2):** `async_log_order` copies the request data and drops
`apikey` and `api_key` before queuing it, for every caller.

**Tests that prove it:** a call with either key stores a row without it; the
caller's dict is unchanged; the four endpoints that log raw bodies on errors
(`analyzer`, `openposition`, `orderstatus`, `margin`), driven with a malformed
body that includes `apikey`, write rows without it.

**Commit:** `fix(apilog): never store an API key in the order logs`

## Task 17: The /api/v1 gate

**Files:** `utils/device_auth/api_gate.py`, `test/test_device_auth_api_gate.py`.

**Interface:**

```python
def install_api_v1_gate(bp) -> None          # bp.before_request(_gate)
def request_carries_api_key() -> bool         # JSON "apikey", query "apikey", X-API-KEY
def substitute_api_key(api_key: str) -> None  # _cached_json for bodies, args for GET
```

**Tests that prove it:**

- *Compatibility:* for placeorder, quotes, funds, ticker GET, instruments GET
  and telegram/config GET with `X-API-KEY`, a request with an API key returns
  the same status and body with and without `Authorization: Bearer junk`, and
  the verifier is never called.
- *Substitution:* a Bearer request to `/api/v1/placeorder` without `apikey`
  reaches `services.place_order_service.place_order` (patched) with the
  account's key; a GET to `/api/v1/ticker/SBIN` reaches its service with
  `apikey` in `request.args`; the WSGI environ is unchanged; after
  `upsert_api_key` the next request uses the new key.
- *Refusals:* unmapped, `HEAD` on `/api/v1/ticker/SBIN` and
  `/api/v1/instruments`, missing scope, `analyzer/toggle`, signed-out grant,
  no API key, a JSON list body, the switch off, writes off for `placeorder`:
  each gives the design's status, body and `WWW-Authenticate`.
- *Tokens only in the header:* `?access_token=<valid>` and `{"access_token":
  <valid>}` without an `Authorization` header take today's path and fail as
  today.
- *Ban accounting:* a junk token calls `InvalidAPIKeyTracker` with the
  resolved client address; an expired genuine one does not; an untrusted Docker
  gateway address is never counted.
- *Audit:* a `write:orders` request writes one `api.write` line with
  `params_hash` and no body; a read writes none and calls `touch`.
- *Werkzeug contract:* after `substitute_api_key`, `request.json`,
  `request.get_json()` and `request.get_json(silent=True)` return the
  substituted body for a request with no `Content-Type`, and `request.args`
  holds the key; the test names the Werkzeug version it was written against.
- *The key never leaves:* every mapped endpoint driven through the gate with
  `get_auth_token_broker` returning no session, and again with a malformed
  body that triggers its validation error: the key's value appears in no
  response body and no `order_logs` row.
- *No web session:* `check_session_validity`, `is_session_valid` and
  `flask.session` reads patched to fail the test for every device request.

**Commit:** `feat(device-auth): accept device tokens on /api/v1 next to the API key`

## Task 18: Fresh password for approvals

**Files:** `blueprints/auth.py` (stamp `session["password_verified_at"]` where
`login` and `login_totp` establish `session["user"]`),
`utils/device_auth/freshness.py`, `test/test_device_auth_freshness.py`.

**Interface:**

```python
FRESH_SECONDS = 600
def password_is_fresh() -> bool
def confirm_password(user, password: str, totp_code: str | None) -> tuple[bool, str | None]
    # asks what the login form asks: the password, plus TOTP only when user.is_totp_required_for("login");
    # on success stamps password_verified_at; on failure counts toward the account budget
def approvals_locked(username: str) -> bool  # 5 failures in 15 minutes lock for 15 minutes
```

**Tests that prove it:** a password login (and a login completed through
`/auth/login/totp`) stamps the session; a session older than 10 minutes, or
from before the upgrade (no stamp), is not fresh; `confirm_password` with the
right password stamps it, and asks for the authenticator code only when 2FA is
on for login; the fifth failure in 15 minutes locks approvals for 15 minutes
even with a correct password, writes `reauth.failed` with the count and a
WARNING, and the lock lifts after 15 minutes (patched clock); a lock is per
account, not per request, so creating new device requests does not reset it
(I-4); no stamp or confirmation ever changes `totp_verified_at`, so Remote
MCP's freshness rule is untouched.

**Commit:** `feat(device-auth): approvals need a password check within 10 minutes`

## Task 19: Session API for the pages

**Files:** `blueprints/devices.py`, `test/test_devices_api.py`.

**Interface:** the eight routes of the design's session API table, every one
`@check_signed_in`, POSTs CSRF-checked, limits keyed on the session's user,
responses `{"status": "success", ...}` or `{"status": "error", "message":
<sentence>}`.

**Tests that prove it:** without a sign-in every route answers as
`check_signed_in` refuses; with a pre-broker sign-in (no broker login) lookup,
confirm and approve work; **CSRF (I-9):** with `WTF_CSRF_ENABLED` on, approve,
deny, confirm-password, one sign-out and sign-out-all without a token each get
400 and change nothing; lookup is a POST and a GET with `?user_code=` is 405
(M-13); approve returns the sentence for each refusal of task 9 and task 18;
list returns only this user's devices; sign-out of an unknown id is 404, of a
known one revokes it and publishes (stub); sign-out-all with
`replace_signing_key` replaces the key; the catalogue route returns scopes with
labels and default ticks, both switch states, `has_api_key` and
`password_fresh`; limits are keyed on the user, so two sessions of the same
user share them.

**Commit:** `feat(device-auth): session API for approval and connected devices`

## Task 20: Startup wiring

**Files:** `utils/device_auth/startup.py`, `app.py`,
`test/test_device_auth_startup.py`.

**Interface:**

```python
def init_device_auth(app, csrf) -> bool
    # always: register device_wellknown_bp and install the /api/v1 gate
    # when ready: init_db(), oauth_db.init_db(), ensure_signing_key(), purge_expired(),
    #             register device_oauth_bp and devices_bp, csrf.exempt the three machine views,
    #             run the Docker gateway check of task 7
    # logs one INFO line saying on or off and why
```

`app.py` calls it right after `csrf.exempt(api_v1_bp)`, before the Remote MCP
block, in two lines.

**Tests that prove it:** with the switch on, the routes exist, the machine
views are CSRF-exempt and the session views are not, and a signing key exists
afterwards even with `MCP_HTTP_ENABLED` unset; with the switch off, only
discovery and the gate exist; with a short pepper, `server_not_ready` and
nothing else registered; with Remote MCP's blueprints also registered,
`/oauth/token` and the rest of MCP's routes resolve to MCP's views.

**Commit:** `feat(device-auth): register device sign-in at startup, on by default`

## Task 21: Password changes and the admin reset sign devices out

**Files:** `blueprints/auth.py` (`reset_password`, `reset_password_email`,
`change_password`, `change_password_api`), `upgrade/reset_admin_password.py`,
`upgrade/rotate_pepper.py` (docstring and output: rotating the pepper signs
every device out), `test/test_device_auth_password_signout.py`.

**Behaviour:** after the password is stored, each view calls
`sign_out_all(username, reason="password_changed")`, best effort (a failure is
logged and does not undo the password change). `reset_admin_password.py`
revokes every grant and refresh token in the database directly (it runs
outside Flask, so no cache or bus) (M-6). Logout paths do not sign devices out.

**Tests that prove it:** each of the four views leaves no live grant; the
admin script on a test database revokes every grant with `password_changed`
and the gate refuses the device within the cache's 30 s; `/auth/logout` and a
broker logout leave grants live; a `sign_out_all` that raises still completes
the password change; `rotate_pepper.py` mentions device sign-out in its
`--help` text.

**Commit:** `feat(device-auth): a password change or reset signs out every device`

## Task 22: WebSocket proxy accepts device tokens, failing closed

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
def allowed(proxy, client_id: int, action: str) -> bool  # refuses a mapped socket with no auth kind

# websocket_proxy/server.py
self.auth_kind: dict[int, str]          # "api_key" | "device", written with user_mapping
self.device_sockets: dict[int, DeviceSocket]
async def _attach_adapter(self, client_id, user_id, broker_name) -> bool   # extracted, both paths call it
```

The extraction of `_attach_adapter` moves code without changing it: every
existing proxy test passes unchanged. The check runs once in
`process_client_message` on the derived action.

**Tests that prove it (I-6):** an `api_key` message behaves as before and the
device verifier is never called; an `access_token` message authenticates, maps
the user from `sub`, the broker from `get_broker_name_for_user`, attaches the
adapter once and answers with `auth_method`, `scopes` and `expires_at`; a
message with both uses the API key; bad, expired and signed-out tokens answer
the design's sentences and leave nothing recorded; the third failure closes the
socket; **broker failure:** with `create_broker_adapter` failing, the socket
answers `BROKER_INIT_ERROR` as the API-key path does and still has its device
state, so `subscribe_orders` with only `read:market` is `NOT_PERMITTED`, the
sweep still closes it at expiry and `DEVICE_REVOKE` still closes it; an
exception that is not a broker answer leaves no entry in `user_mapping`,
`auth_kind` or `device_sockets`; **`type` alias:** `{"type": "subscribe_orders"}`
from a device socket without `read:account` is refused; **unknown kind:** a
socket in `user_mapping` with no `auth_kind` is refused every action;
**switching:** a device socket sending `api_key` and an API-key socket sending
`access_token` both get the "already signed in another way" answer and keep
their state; `cleanup_client` removes all three entries; the switch off refuses
tokens; INFO lines carry the grant id and the resolved client address from the
handshake headers (M-12).

**Commit:** `feat(device-auth): device tokens on the WebSocket proxy, failing closed`

## Task 23: WebSocket lifetime and revocation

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
subscriptions, and answers `reauthenticated: true`; a token of another grant on
that socket is refused; the sweep at `exp + 31 s` closes the socket with 4401
and leaves API-key sockets alone; a `DEVICE_REVOKE` message closes every socket
of that grant with 4403 and no other; with the message dropped, the sweep
closes a revoked grant's socket from `revoked_among`; one query however many
sockets are open; a `DEVICE_REVOKE` topic never reaches the market-data parser.

**Commit:** `feat(device-auth): feed sessions end with the token or the sign-out`

## Task 24: Devices across the daily 03:00 logout

**Files:** `test/test_device_auth_daily_logout.py` (and any glue the tests
expose; the design expects none).

**Tests that prove it**, with the clock patched as in
`test/test_websocket_session_expiry.py`:

- **The grant survives the logout job:** a browser session from 02:50 IST
  makes a request at 03:05 IST through an app with `check_session_expiry`
  registered; `revoke_user_tokens(revoke_db_tokens=True)` runs and the broker
  row is revoked; afterwards the device's grant is live, its access token still
  verifies, its refresh still rotates, and no row of the three device tables
  changed except by that refresh.
- **Same reply as the API key:** with the broker row revoked, a Bearer request
  and an API-key request to `/api/v1/quotes`, `/api/v1/funds`,
  `/api/v1/orderbook` and `/api/v1/placeorder` return the same status code and
  the same body (`403 {"status": "error", "message": "Invalid openalgo
  apikey"}` today), compared byte for byte.
- **The WebSocket matches the API key:** a device socket and an API-key socket
  of the user both close with 1012 on the logout's `CACHE_INVALIDATE_ALL`; on
  reconnect while the row is revoked both get `BROKER_ERROR` "No broker
  configuration found for user" and stay open, and the device socket keeps its
  device state; after the broker logs in (row live again, invalidation
  published) both close with 1012, and on reconnect both authenticate and the
  adapter attaches.
- **Crypto install unaffected:** with `DISABLE_SESSION_EXPIRY=true`, and
  separately with the logged-in broker's `plugin.json` type `crypto`, the
  03:05 request revokes nothing, and device REST and WebSocket calls keep
  working across the boundary.
- **No dependency on the web session:** `check_session_validity` and
  `is_session_valid` are never called by any device request in this file
  (patched to record calls).

**Commit:** `test(device-auth): devices stay signed in across the daily logout`

## Task 25: Approval page

**Files:** `frontend/src/api/devices.ts`, `frontend/src/lib/deviceReturn.ts`,
`frontend/src/pages/DeviceApprove.tsx`, `frontend/src/pages/Login.tsx`,
`frontend/src/App.tsx` (public route `/device`), `blueprints/react_app.py`
(`/device`, with the page's own CSP and `X-Frame-Options`), tests
`frontend/src/lib/deviceReturn.test.ts`,
`frontend/src/pages/DeviceApprove.test.tsx`,
`test/test_react_app_device_routes.py`.

**Interface:**

```ts
// lib/deviceReturn.ts
export function rememberDeviceCode(raw: string): boolean   // normalises and validates first; try/catch on storage
export function takeDeviceReturn(): string | null          // "/device?user_code=..." or null; only /device
```

Login navigates to `takeDeviceReturn()` when it returns a path, in place of
`data.redirect || '/broker'`, after the password and after the login TOTP.

**Tests that prove it:** a signed-out visit remembers a valid code and goes to
`/login`, and refuses to store an invalid one (M-13); after login the browser
returns to `/device?user_code=...` and to nothing else (`//evil.example` and
`/dashboard` are ignored); the page lookup is a POST; **same network:** the
code is shown for comparison and Approve needs no typed code; **different
network:** the code is not shown anywhere in the DOM, the warning is shown in
the error colour with the address and network, and Approve stays disabled
until a code is typed; three wrong codes show the denied sentence; the
"says it is" sentence and the quoted device name; boxes come from the
catalogue, **Trading is unticked on load even when the device asked for it**,
at least one box must stay ticked; no authenticator field appears for Trading;
a stale password check shows "Confirm your password to approve" and Approve
stays disabled until it succeeds; the locked state shows its sentence; no API
key disables Approve with the link to `/apikey`; an `http` page on an `https`
install shows the use-the-domain sentence; Biome and the accessibility helper
(`src/test/a11y-utils.ts`) pass; `blueprints/react_app.py` serves `/device` to
a signed-out client with 200 (not a counted 404), and its response carries
`frame-ancestors 'none'` and `X-Frame-Options: DENY` even with
`CSP_FRAME_ANCESTORS='self'` set (M-1), while other pages keep the global CSP.

**Commit:** `feat(device-auth): approval page with the code filled in`

## Task 26: Connected devices page and the API key page

**Files:** `frontend/src/pages/ConnectedDevices.tsx`,
`frontend/src/App.tsx` (inside `Layout`), `frontend/src/config/navigation.ts`
(`profileMenuItems`, after API Key), `frontend/src/lib/brokerProfiles.ts`
(`PRE_BROKER_PATHS` gets `/devices`), `frontend/src/pages/ApiKey.tsx`,
`blueprints/react_app.py` (`/devices`, same headers as `/device`), tests
`frontend/src/pages/ConnectedDevices.test.tsx`,
`frontend/src/pages/ApiKey.test.tsx`.

**Tests that prove it:** rows show the quoted name, the app, permission labels
from the catalogue, "New" for a device approved within 24 hours, approved-from
and requested-from addresses with their networks, last used, the lapse date,
and for Trading grants the "Trading ends on" date; Sign out asks to confirm,
calls the API and removes the row; Sign out all does the same, and its
"Also replace the signing key" option sends `replace_signing_key` and explains
that MCP clients sign in again; recently signed-out devices show their reasons
in words, including "Trading period ended"; the banners for the switch off,
writes off and no API key; the menu entry exists and resolves (the three
registrations of CLAUDE.md); the page opens before a broker login; on the API
Key page, the regenerate confirmation lists devices with Trading and offers
"Also sign out all devices", which calls sign-out-all only when ticked (M-6);
`/devices` carries the same framing headers as `/device`.

**Commit:** `feat(device-auth): connected devices page with sign-out`

## Task 27: Documentation

**Files:** `docs/api/README.md` (Authentication: the Bearer header for
signed-in devices, the precedence rule, the error fields, the scope map
pointer, the daily-logout behaviour), `docs/prompt/websockets-format.md` (the
`access_token` authentication, re-authentication, close codes 4401, 4403 and
1012, `NOT_PERMITTED`, no method switch), `docs/prd/websocket-proxy.md` (the
action table, `auth_kind`, the sweep), `docs/prd/remote-mcp.md` (the signing
key is shared; device tokens have their own audience; the emergency key
replacement ends MCP access tokens too), a user-guide page in `docs/userguide/`
for signing in the mobile and TV apps and the Connected devices page (LAN and
domain addresses, the HTTPS cookie trap, `WEBSOCKET_HOST`,
`DEVICE_AUTH_TRUSTED_PROXIES` for Docker and other proxies, the typed code on
another network, the 10-minute password check, what happens at 03:00, the
90-day Trading period), `docs/INDEX.md` entries for the user guide,
`.sample.env` comment wording.

**Also, outside this repository:** the architecture and flow diagrams in
`openalgo-docs` that show authentication to `/api/v1` and the WebSocket proxy
gain the device path; edit each HTML source, re-render, check the PNG
(CLAUDE.md "Architecture changes also update the docs diagrams").

**Tests that prove it:** `test/test_device_auth_docs.py` reads each changed
file with `encoding="utf-8"` and asserts the facts that must not drift: the
discovery path, the endpoint paths, the 77 total and the five counts, the three
close codes, the four switch names, the 10-minute and 90-day figures; links in
`docs/INDEX.md` resolve.

**Commit:** `docs(device-auth): API, WebSocket, user guide and index`

## Task 28: Verification before review

No new code. Each step's output is kept for the pull request.

1. `uv run pytest test/ -v` passes; the device files pass alone too.
2. The gthread suite on Linux or WSL (command above) passes, with `-rfs`.
3. `uv run ruff check .` on the changed files, `cd frontend && npx biome
   check` on the changed files, `npm run build` succeeds (and `frontend/dist`
   is not staged).
4. Run the **`fd-audit`** skill on the change (database sessions in the
   proxy, the new engine, key files read in the proxy, the caches and their
   bounds, the confirmation budget, the sweep task).
5. Manual end to end on a scratch instance from this worktree with its own
   `.env` (ports 5100, 8865, ZeroMQ 5655, its own database): a code flow with
   `curl` (code, approve in a browser on the same network, token,
   `/api/v1/quotes` with Bearer, `/api/v1/placeorder` in analyzer mode,
   refresh); an approval from a different network (a second address) that
   demands the typed code; the WebSocket with `access_token` (authenticate,
   subscribe, re-authenticate, sign out from the page and see 4403); a token
   minted over the LAN address used on `127.0.0.1`; a simulated 03:00 logout
   (patched `SESSION_EXPIRY_TIME` a minute ahead) with the device still signed
   in and answering as an API-key client does.
6. A request with an API key and a junk Bearer header to `/api/v1/quotes`
   gives the identical response as without the header.
7. `/security-review` on the branch, and a re-check of every row of the
   design's review-resolution table against the code.
8. The changelog stanza is written at release time through the
   **`version-bump`** skill: what changed, that it is on by default, the four
   switches, `cd upgrade && uv run migrate_all.py` adds the tables, that
   Docker installs should set `DEVICE_AUTH_TRUSTED_PROXIES`, that a password
   change or a pepper rotation signs every device out, that the daily logout
   does not, that Trading grants last 90 days, and that API keys no longer
   reach `order_logs`.

**Commit:** none, unless a step finds something; then a `fix(device-auth):`
commit per finding.

---

## Order and dependencies

```
1 -> 2 -> 3 -> 4 -> 5
6 (needs 1)        7 (needs 1)        8 (needs 7)
9 (needs 2, 3, 4, 6, 7)    10 (needs nothing earlier)
11 (needs 6, 9, 10) -> 12 (races on 9 and 11)
13 (needs 8, 9, 11)
14 (needs 6, 7, 11) -> 15 -> 16 -> 17
18 (needs 3)
19 (needs 9, 11, 18)
20 (needs 13, 14, 17, 19)
21 (needs 11)
22 (needs 6, 7, 11, 14) -> 23 (needs 10, 22) -> 24 (needs 17, 22, 23)
25, 26 (need 19, 20)
27, 28 last
```

Tasks 6 and 7, 9 and 10, 16 and 18, and 22 and 25 can be built in parallel by
different people once their inputs exist.
