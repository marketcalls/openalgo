# 03 - Login And Broker Flow

## Two Authentication Layers

OpenAlgo separates the local application session from the broker session.

1. The user authenticates to the self-hosted app with username/password and optional TOTP.
2. The user selects a broker and completes that broker's auth flow, or resumes an existing valid broker token.
3. External `/api/v1` clients use the OpenAlgo API key, which resolves the active broker token server-side. A phone or TV app signed in through device sign-in sends a Bearer token instead, and the server substitutes the account's API key, so it resolves the same broker token. A device is linked to the OpenAlgo account, not to a browser or broker session.

A broker token can expire while the app cookie remains valid. In that state the UI must offer broker reconnect rather than hard-logging the user out.

## App Login

`blueprints/auth.py` owns setup, password login, TOTP promotion, session status, password changes, and logout. Successful login can resume an existing broker session through `_try_resume_broker_session`; otherwise it sends the user to broker selection.

When login TOTP is required, the password step stores a short-lived `pending_totp_user` rather than establishing `session["user"]`. A correct `/auth/login/totp` request promotes it to an authenticated session and records `totp_verified_at` for sensitive downstream authorization such as Remote MCP write consent.

A completed login also stamps `password_verified_at`, which the device approval page (`/device`) needs within the last 10 minutes. When that page sent a signed-out browser to `/login`, the login returns to `/device` with the code kept in `sessionStorage` (`frontend/src/lib/deviceReturn.ts`) instead of going to broker selection; `/device` is the only such return target, so it is not an open redirect. Approving a device needs an OpenAlgo sign-in, not a broker login.

## Broker Discovery And Auth

`utils/plugin_loader.py` reads `broker/*/plugin.json` and lazy-loads `broker.<key>.api.auth_api`. Generic callbacks are handled by `blueprints/brlogin.py`; specialized routes support brokers that need extra OTP, TOTP, or credential steps.

The current plugin inventory is 40. Authentication shape varies by broker. `GET /api/broker/list` supplies enabled brokers, their required fields, setup hints, sign-in method, masked saved values, and active/configured status. The list comes from `VALID_BROKERS`; the pages do not maintain a separate broker list.

`/broker` and `/broker/config` are available after app sign-in, before any broker login. A CSRF-protected `POST /auth/broker/login` starts the chosen broker's flow on the server and records pending login state; callbacks must match that started login. `POST /auth/broker/resume` lets another device join the active broker session after token validation. See [Broker And System Configuration](../51-broker-system-config/) for key storage and precedence.

Only one broker is active for the installation. A switch ends the old broker session when the new login commits, rather than when selection begins. Running Live strategy-module runs, Live OpenScript runs, and (outside analyzer mode) running Python strategies or positions under scalping protection block switching until stopped. The checks also apply when replacing the active broker's keys or forgetting it.

## Token Storage

| Data | Storage behavior |
|---|---|
| Password | Argon2 hash in the user database |
| OpenAlgo API key | Argon2+pepper verification hash and encrypted retrievable value |
| Broker auth/feed tokens | Fernet ciphertext derived from installation secrets |
| Saved broker application keys | Fernet ciphertext in `broker_keys`, bound to broker and field |
| TOTP secret | Encrypted at rest |
| Browser session | Signed Flask session cookie with host-dependent secure flags |

`upsert_auth()` compares decrypted old and new broker/feed tokens. Fernet encryption is nondeterministic, so ciphertext comparison would be wrong. If the token, feed token, broker, and revoke state are unchanged, a resumed login does not tear down the shared broker WebSocket feed.

## Multi-Session Model

OpenAlgo allows up to five active app sessions for the single configured user. A new row replaces an existing row for the same username and IP; at the cap, the oldest row is removed. Every browser session shares the installation's one active broker session and server-side market-data feed.

The SPA polls `/auth/session-status`. That route refreshes the current `active_sessions.last_seen` at most once every 30 seconds and reports the current active-session count.

## Broker Expiry And Reconnect

If session status finds a valid app session but no active broker token, it returns:

```json
{
  "status": "success",
  "authenticated": true,
  "logged_in": true,
  "broker_session_expired": true
}
```

It intentionally preserves the app session. Protected dashboard APIs can then return the broker-expired state and the frontend can route the user through `/auth/broker` again.

## Revocation Events

- Explicit logout removes the device session and clears the browser session.
- Daily session-expiry handling revokes broker access according to configuration.
- Password change clears every active app session, emits `force_logout`, clears the current cookie, and signs out every signed-in device (the mobile and TV apps).
- Unchanged multi-session broker resume preserves the shared feed.
- None of the logout, broker logout or daily expiry paths sign out a signed-in device; see [62 Device Sign-in and Chart Sync](../62-device-sign-in-and-chart-sync/README.md).

See [40 Logout And Session Lifecycle](../40-logout-session/) for the expiry and heartbeat state machine.

## Key Files

| File | Purpose |
|---|---|
| `blueprints/auth.py` | App login, TOTP, session APIs, logout |
| `blueprints/brlogin.py` | Broker callbacks and special login helpers |
| `blueprints/broker_config.py` | Broker list, saved keys, forget operation |
| `blueprints/broker_credentials.py` | Server settings and active-broker capability APIs |
| `utils/broker_keys.py`, `utils/auth_utils.py` | Key resolution, request staging, login slot and commit fence |
| `utils/broker_login.py`, `utils/broker_switch.py` | Server-started login and switch safety |
| `database/auth_db.py` | Broker tokens, API keys, active sessions, login audit |
| `utils/plugin_loader.py` | Plugin discovery and lazy auth loading |
| `utils/session.py` | Protected-route session validity |
| `frontend/src/components/auth/AuthSync.tsx` | Backend-to-Zustand session synchronization |
