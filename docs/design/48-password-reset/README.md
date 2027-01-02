# 48 - Password Reset

## Overview

OpenAlgo provides a secure multi-step password reset flow that supports both email-based reset tokens and TOTP verification for accounts with 2FA enabled.

For a trader: a reset you approve with your authenticator app stays open for 15 minutes, and an emailed reset link works for one hour, as the email says. Either one works once. Starting a new reset ends the previous one, and changing your password ends any reset still open. A completed reset logs out every browser and signs out every phone and TV app signed in to your account.

## Architecture Diagram

> **In short:** Password reset sequence: email step, TOTP or emailed-link verification kept as hashed tokens in the Flask session and in a server-side reset grant that lapses after 15 minutes or one hour, then password step that uses up the grant once, rehashes, clears every browser session and signs out every signed-in phone and TV app

## Database Schema

An approved reset is recorded on the server in one table of the main database, `password_reset_grants` (model `PasswordResetGrant` in `database/user_db.py`). There is no `password_reset_tokens` table and no `PasswordResetToken` model.

| Column | Type | Holds |
|---|---|---|
| `id` | Integer | Primary key |
| `token_hash` | String(64), unique | SHA-256 hex digest of the reset token, never the token itself |
| `user_id` | Integer, indexed | The account's `users.id` |
| `method` | String(10) | `totp` or `email` |
| `created_at` | DateTime | When the reset was approved (UTC) |
| `expires_at` | DateTime | When the approval lapses: 15 minutes after a TOTP approval, one hour after an emailed link (`RESET_GRANT_TTL`) |

The flow's state also lives in the signed Flask session cookie:

| Session key | Holds |
|---|---|
| `reset_email` | The email the flow is bound to |
| `reset_method` | `totp` or `email` |
| `reset_token` | `sha256()` of the token minted by the TOTP or email step |
| `email_reset_token` | `sha256()` of the token carried in the emailed link |

The last step needs both: the session holding the token's hash, and an open row for that hash. Before the table existed the approval lived only in the cookie, which is signed but is the browser's to keep and copy, so the server could not tell that a token had been used: a copy of the cookie and token kept from before a reset set the password again, and the token never lapsed on its own. Because only the digest is stored, a copy of the table completes nothing.

`init_db()` creates the table at startup, and `upgrade/migrate_password_reset_grants.py` adds it for installs that upgrade with `migrate_all.py`, which treats that migration as required. It is a new table, so nothing is backfilled: a reset started before the upgrade and not finished has to be started again.

The durable writes a completed reset performs are the new Argon2 hash on `users.password_hash`, the deletion of the account's `password_reset_grants` rows, the removal of that user's `active_sessions` rows, and the sign-out of its devices. See "Actual Token Handling" below.

## Actual Token Handling

### Secure Token Creation

Both reset paths mint the same kind of token, record its hash in `password_reset_grants`, and keep the same hash in the session. Neither place holds the raw token. Flask's session is a signed but unencrypted cookie, so storing the raw token there would let the caller who requested the reset read it straight back out of their own cookie without ever seeing the email it was sent to.

```python
# blueprints/auth.py
def _hash_reset_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


token = secrets.token_urlsafe(32)          # 256 bits of entropy, 43 chars
if not issue_password_reset_grant(user.id, _hash_reset_token(token), method):  # "totp" or "email"
    ...                                    # 500: the reset is not started
session["reset_token"] = _hash_reset_token(token)
session["reset_email"] = email
```

`issue_password_reset_grant()` first deletes the account's earlier open reset and every lapsed row of any account, so one account has one open reset at a time, then adds the new row with `expires_at` from `RESET_GRANT_TTL`. If the row cannot be written, the TOTP step answers 500 ("The password reset could not be started") and the email step sends no email and answers 500, because the link could not be used.

On the TOTP path the raw token is returned in the JSON response, because the caller has already proven possession of the authenticator. On the email path it is embedded in the link built by `build_external_url(url_for("auth.reset_password_email", token=token))`, which is derived from `HOST_SERVER` rather than `url_for(_external=True)` so a poisoned `Host` header cannot redirect the emailed token to an attacker-controlled origin.

Clicking the link hits `GET /auth/reset-password-email/<token>`, which checks the length (43 characters), constant-time compares the hash against `session["reset_token"]`, requires `session["reset_email"]`, and checks with `password_reset_grant_is_open()` that the row is still open: not used and not past its hour. Only then does it set `session["email_reset_token"]` and redirect to `/reset-password?token=...&email=...&verified=true`. A used or lapsed link redirects to `/reset-password?error=expired_link`.

### Token Validation

```python
# blueprints/auth.py, step == "password"
submitted = _hash_reset_token(token) if token else ""
valid_token = any(
    stored and secrets.compare_digest(submitted, stored)
    for stored in (session.get("reset_token"), session.get("email_reset_token"))
)
if not valid_token or email != session.get("reset_email"):
    return jsonify({"status": "error", "message": "Invalid or expired reset token."}), 400
```

A missing session entry never counts as a match, and the submitted email must equal the one recorded when the token was issued.

Passing the session check is not enough. After the password strength check, the server's record is used up in the same transaction that writes the password:

```python
# blueprints/auth.py, step == "password"
user = find_user_by_email(email)
if user is not None and not reset_password_with_grant(user.id, submitted, password):
    return jsonify({"status": "error", "message": "Invalid or expired reset token."}), 400


# database/user_db.py
def reset_password_with_grant(user_id, token_hash, new_password):
    claimed = db_session.execute(
        sql_delete(PasswordResetGrant).where(
            PasswordResetGrant.user_id == user_id,
            PasswordResetGrant.token_hash == token_hash,
            PasswordResetGrant.expires_at > datetime.utcnow(),
        )
    ).rowcount
    ...                                    # roll back and return False unless claimed == 1
    user.set_password(new_password)
    # every other open reset of the account ends too
    db_session.execute(sql_delete(PasswordResetGrant).where(PasswordResetGrant.user_id == user_id))
    db_session.commit()
    username_cache.invalidate(f"user-{username}")
    return True
```

The row is claimed by deleting it, so only one caller can win: of two requests arriving together with the same token, one sets the password and the other gets "Invalid or expired reset token." A used, lapsed or never-approved token gets the same 400 and nothing changes. There is no `used_at` column: a used row no longer exists. After the commit the cached login hash (`username_cache`, 30 seconds) is dropped, so the old password stops working at once.

## Password Security

### Argon2 Hashing with Pepper

Hashing is a method on the `User` model, and `PasswordHasher()` is constructed with the library defaults rather than explicit cost parameters.

```python
# database/user_db.py
ph = PasswordHasher()
PASSWORD_PEPPER = os.getenv("API_KEY_PEPPER")  # import fails if unset or shorter than 32 chars


class User(Base):
    def set_password(self, password):
        self.password_hash = ph.hash(password + PASSWORD_PEPPER)

    def check_password(self, password):
        try:
            ph.verify(self.password_hash, password + PASSWORD_PEPPER)
            if ph.check_needs_rehash(self.password_hash):
                self.set_password(password)
                db_session.commit()
            return True
        except VerifyMismatchError:
            return False
```

### Password Requirements

`utils/auth_utils.validate_password_strength` returns on the first failure and yields a single message, not a list. The accepted special characters are exactly `!@#$%^&*`.

```python
# utils/auth_utils.py
def validate_password_strength(password):
    """Returns (is_valid, error_message or None)"""
    if not password:
        return False, "Password is required"
    if len(password) < 8:
        return False, "Password must be at least 8 characters long"
    if not re.search(r"[A-Z]", password):
        return False, "Password must contain at least 1 uppercase letter (A-Z)"
    if not re.search(r"[a-z]", password):
        return False, "Password must contain at least 1 lowercase letter (a-z)"
    if not re.search(r"[0-9]", password):
        return False, "Password must contain at least 1 number (0-9)"
    if not re.search(r"[!@#$%^&*]", password):
        return False, "Password must contain at least 1 special character (!@#$%^&*)"
    return True, None
```

## TOTP Integration

### Reset with 2FA

TOTP is not an extra check bolted onto one shared path. It is one of two mutually exclusive methods the user picks at `step == "select_totp"` or `step == "select_email"`, and each mints its own token.

```python
# blueprints/auth.py, step == "totp"
user = find_user_by_email(email)
if user and user.verify_totp(totp_code):
    token = secrets.token_urlsafe(32)
    if not issue_password_reset_grant(user.id, _hash_reset_token(token), "totp"):
        return jsonify({"status": "error",
                        "message": "The password reset could not be started. Please try again."}), 500
    session["reset_token"] = _hash_reset_token(token)
    session["reset_email"] = email
    return jsonify({"status": "success", "message": "TOTP verified", "token": token})
return jsonify({"status": "error", "message": "Invalid TOTP code. Please try again."}), 400
```

The per-user flag `totp_required_for_password_reset` works as a gate on the other direction: at `step == "select_email"`, an account with `user.is_totp_required_for("password_reset")` is refused the email path with a 400 and told to use the authenticator instead. The check runs only for a known email, so an unknown address still falls through to the generic "sent if the account exists" response and account existence is not leaked.

`User.verify_totp()` decrypts the at-rest secret through `get_totp_secret()`. There is no separate `verify_totp(secret, code)` helper.

## API Endpoints

There are no `/api/auth/...` reset endpoints. The whole flow is one step-dispatched route on `auth_bp` (`url_prefix="/auth"`), plus the email-link handler.

| Method / path | Purpose |
|---|---|
| `GET /auth/reset-password` | Redirects to the React page at `/reset-password` |
| `POST /auth/reset-password` | Step-dispatched reset flow, JSON or form encoded |
| `GET /auth/reset-password-email/<token>` | Validates an emailed token and redirects to the React password step |

`POST /auth/reset-password` is rate limited by `RESET_RATE_LIMIT` (env var, code default `15 per hour`) and requires a CSRF token. The `step` field selects the behaviour.

### step: email

```json
{ "step": "email", "email": "user@example.com" }
```

Stores `reset_email` in the session when the account exists, and returns the same `{"status": "success", "message": "Email verified"}` either way so account existence is not disclosed.

### step: select_totp / select_email

```json
{ "step": "select_email", "email": "user@example.com" }
```

`select_totp` records the method and returns immediately. `select_email` refuses accounts that require TOTP for reset, refuses when no SMTP server is configured, and otherwise mints a token, records it in `password_reset_grants` with a one-hour expiry, stores its hash in the session, and sends the reset link.

### step: totp

```json
{ "step": "totp", "email": "user@example.com", "totp_code": "123456" }
```

**Response on success:**
```json
{
    "status": "success",
    "message": "TOTP verified",
    "token": "43-character-url-safe-token"
}
```

### step: password

```json
{
    "step": "password",
    "email": "user@example.com",
    "token": "43-character-url-safe-token",
    "password": "NewSecurePass123!"
}
```

The field is `password`, not `new_password`, and there is no `confirm_password`: the React page checks the confirmation client side.

**Response:**
```json
{
    "status": "success",
    "message": "Your password has been reset successfully."
}
```

## Reset Flow Implementation

### Full Reset Service

```python
# blueprints/auth.py, step == "email"
user = find_user_by_email(email)          # exact match on User.email, no .lower()
if user:
    session["reset_email"] = email
return jsonify({"status": "success", "message": "Email verified"})


# blueprints/auth.py, step == "password", after the token check above
is_valid, error_message = validate_password_strength(password)
if not is_valid:
    return jsonify({"status": "error", "message": error_message}), 400

user = find_user_by_email(email)
# Claims the reset row and writes the password in one transaction (see above).
if user is not None and not reset_password_with_grant(user.id, submitted, password):
    return jsonify({"status": "error", "message": "Invalid or expired reset token."}), 400
if user:
    # A reset means no other active session for this account can be trusted.
    clear_user_sessions(user.username)
    revoke_all_sessions(user.username)
    # The phone and TV apps too (device sign-in): every grant revoked as
    # password_changed, every pending or approved sign-in request denied.
    _sign_out_devices(user.username)
    socketio.emit("force_logout", {
        "message": "Your password was reset. Please log in again with the new password.",
    })

    session.pop("reset_token", None)
    session.pop("reset_email", None)
    session.pop("reset_method", None)
    session.pop("email_reset_token", None)

    return jsonify(
        {"status": "success", "message": "Your password has been reset successfully."}
    )
```

Behaviour the running code does **not** implement:

- No per-email count. Besides the route-level `RESET_RATE_LIMIT`, only wrong authenticator codes are counted for the account as a whole.
- The command-line reset, `upgrade/reset_admin_password.py`, does not end open resets: a reset approved on the web before the script ran stays usable until it lapses.
- A row that is never used is not deleted when it lapses. It stays, unusable, until the next reset approval of any account clears lapsed rows.
- No "must differ from the current password" check.
- No confirmation email after a successful reset.
- No `updated_at` column on `User`.
- Email lookup is an exact match, so the address must be entered with the same case it was registered with.

### A Password Change Ends Open Resets

`change_password()` and `change_password_api()` call `clear_password_reset_grants(user.id)` after committing the new password, so a reset approved before the change cannot set another password afterwards.

### Signed-In Devices Are Signed Out

Every path that stores a new password also signs out every device approved through device sign-in (the OpenAlgo mobile and TV apps), through `_sign_out_devices()` in `blueprints/auth.py`, which calls `services/device_auth_service.sign_out_all(username, reason="password_changed")`:

| Path | Where |
|---|---|
| Password reset, authenticator or email link | `reset_password()`, step `password` (the email link only opens the form) |
| Password change in the web | `change_password()` and `change_password_api()` |
| Command-line reset | `upgrade/reset_admin_password.py`, written straight to the database |

Each grant and its refresh tokens are revoked, every sign-in request not collected yet (pending or approved) is denied, and the WebSocket proxy closes each device's socket with 4403. It runs whether or not device sign-in is turned on, and a failure is logged without undoing the password change. The command-line script runs outside Flask, so a running server's sweep closes device sockets within 15 seconds and its 30-second grant cache refuses REST calls within 30 seconds. A logout, the daily logout and a new API key never sign devices out. See [62 Device Sign-in and Chart Sync](../62-device-sign-in-and-chart-sync/README.md).

## Security Measures

### Rate Limiting

```
┌─────────────────────────────────────────────────────────────────────────────┐
│                        Rate Limiting, as implemented                        │
│                                                                             │
│  @limiter.limit(RESET_RATE_LIMIT) on POST /auth/reset-password              │
│  RESET_RATE_LIMIT = os.getenv("RESET_RATE_LIMIT", "15 per hour")            │
│                                                                             │
│  Keyed by visitor address through utils.ip_helper rate_limit_address,       │
│  counted in process memory, moving window.                                  │
│                                                                             │
│  Step "totp" also has a limit for the account: RESET_RATE_LIMIT wrong       │
│  codes from all visitors together. A browser that signed in before has a    │
│  count of its own, and an address that signed in during the last 30 days    │
│  has none (_account_limit in blueprints/auth.py).                           │
└─────────────────────────────────────────────────────────────────────────────┘
```

While strangers use the account's limit up, a new browser at a new address gets 429 for the authenticator code. A browser that signed in before and a restart of OpenAlgo still work, and so does the emailed link, unless the account requires the code for a password reset or no mail server is set up.

The limit covers every step of the flow, because all five steps post to the same route. `RESET_RATE_LIMIT` is not in the list `utils/env_check.py` validates, so a malformed value is not caught at startup.

### Audit Logging

There is no `AuditLog` model and password-reset steps are not written to any audit table. `password_reset_grants` is not a history: a row exists only while a reset is open, and is deleted when it is used. The `login_attempts` table exists and is populated by `log_login_attempt()`, but only from the login and TOTP-login paths, not from the reset flow. What a reset leaves behind is:

- Application log lines, for example `Password reset email sent to {email}` and any send failure.
- A `traffic_logs` row per request, carrying the client IP, method, path, status, and duration.
- The removal of every `active_sessions` row for the user, visible on the security dashboard.
- Every signed-in device of the user signed out with reason `password_changed`, written to `log/device_auth.jsonl` and listed under the recently signed-out devices on Connected devices.

### Token Security

| Measure | Implementation |
|---------|---------------|
| Token entropy | 256 bits, `secrets.token_urlsafe(32)`, 43 characters |
| Token storage | SHA-256 hash only: in the signed Flask session, and in `password_reset_grants.token_hash` on the server. The raw token is never stored |
| Comparison | `secrets.compare_digest` against the session, and a missing session entry never matches. The server's row must match too |
| Binding | The submitted email must equal `session["reset_email"]`, and the row must belong to that account |
| Expiration | `expires_at`: 15 minutes after a TOTP approval, one hour after an emailed link (`RESET_GRANT_TTL`) |
| Single use | The row is deleted in the transaction that writes the password, so of two requests arriving together one wins. The session keys are popped after a successful reset |
| One open reset | Starting a reset ends the account's earlier open one, and a password change ends any open reset |
| Old password | The cached login hash is dropped after the commit, so the old password stops working at once |
| Link integrity | The emailed URL is built from `HOST_SERVER`, so a poisoned `Host` header cannot redirect it |
| IP logging | Not recorded against the token. Only the generic traffic log captures the IP |
| Throttling | `RESET_RATE_LIMIT`, code default `15 per hour`, per visitor address, and the same number of wrong authenticator codes for the account as a whole |

## Frontend Components

### Forgot Password Form

```typescript
function ForgotPasswordForm() {
  const [email, setEmail] = useState('');
  const [submitted, setSubmitted] = useState(false);

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault();
    const csrfToken = await fetchCSRFToken();
    await fetch('/auth/reset-password', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrfToken },
      body: JSON.stringify({ step: 'email', email }),
    });
    setSubmitted(true);
  };

  if (submitted) {
    return (
      <div className="text-center">
        <h2>Check Your Email</h2>
        <p>If an account exists with {email}, you'll receive a reset link.</p>
      </div>
    );
  }

  return (
    <form onSubmit={handleSubmit}>
      <input
        type="email"
        value={email}
        onChange={(e) => setEmail(e.target.value)}
        placeholder="Enter your email"
        required
      />
      <button type="submit">Send Reset Link</button>
    </form>
  );
}
```

### Reset Password Form

The real page is a single component, `frontend/src/pages/ResetPassword.tsx`, driving a local `Step` state machine of `'email' | 'method' | 'totp' | 'email_sent' | 'password'`. Arriving from an email link with `?token=...&email=...&verified=true` jumps straight to the password step.

```typescript
function ResetPasswordForm({ token, email }: { token: string; email: string }) {
  const [password, setPassword] = useState('');
  const [confirmPassword, setConfirmPassword] = useState('');

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault();

    // The confirmation match is checked client side only
    if (password !== confirmPassword) {
      toast.error('Passwords do not match');
      return;
    }

    const csrfToken = await fetchCSRFToken();
    await fetch('/auth/reset-password', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrfToken },
      body: JSON.stringify({ step: 'password', email, token, password }),
    });

    toast.success('Password reset successful');
    navigate('/login');
  };

  return (
    <form onSubmit={handleSubmit}>
      <PasswordInput
        value={password}
        onChange={setPassword}
        showRequirements
      />
      <PasswordInput
        value={confirmPassword}
        onChange={setConfirmPassword}
        label="Confirm Password"
      />
      <button type="submit">Reset Password</button>
    </form>
  );
}
```

## Key Files Reference

| File | Purpose |
|------|---------|
| `blueprints/auth.py` | Reset endpoints and core logic |
| `database/user_db.py` | User model with password hash; `PasswordResetGrant`, `RESET_GRANT_TTL` and the reset grant helpers |
| `upgrade/migrate_password_reset_grants.py` | Adds the `password_reset_grants` table; run by `migrate_all.py` |
| `upgrade/reset_admin_password.py` | Command-line password reset for an operator who cannot log in |
| `utils/email_utils.py` | Password reset email sending |
| `database/settings_db.py` | SMTP settings for email |
| `frontend/src/pages/ResetPassword.tsx` | Request, TOTP, email-link, and password steps |

> **Note**: Password reset logic is implemented in `blueprints/auth.py`, with the server's record of an approved reset in `database/user_db.py`. There are no separate `password_reset_db.py` or `password_reset_service.py` files, no `PasswordResetToken` model, and no `password_reset_tokens` table. Only the SHA-256 hash of the token is stored: in `password_reset_grants.token_hash`, and in the signed Flask session under `reset_token` for the freshly minted token and `email_reset_token` once an emailed link has been opened.
