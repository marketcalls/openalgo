---
name: grokbot-setup
description: Understand, set up and run OpenAlgo inside Grok Bot, the desktop assistant that has its own Linux computer (the box). Use for any OpenAlgo question (start with references/openalgo-knowledge.md), and when a user wants OpenAlgo running on the box - cloning and installing with uv, writing .env with their broker credentials, starting the app headless, creating the OpenAlgo account, connecting the broker manually or through an automated daily TOTP login, scheduling the weekly upgrade, falling back to Historify when the history API fails, or explaining what works on the box versus what needs a static IP.
---

# Running OpenAlgo inside Grok Bot

Grok Bot works on the box: one persistent Linux machine shared by all of the
user's bots, with `/workspace` as scratch space, a browser driven through a
browser subagent, scheduled **routines**, and secure in-chat forms for secrets and
one-time codes. The Zerodha flow was proven end to end on the box on OpenAlgo
2.0.2.8 (Python 3.13, `.env` version 1.0.7). The broker login steps below are
written from the current code (`frontend/src/pages/BrokerSelect.tsx`,
`utils/broker_login.py`) and have not been re-run on the box on the current
version: run them once with the user before calling them proven.

## How to use this skill

Start every OpenAlgo task by reading
[references/openalgo-knowledge.md](references/openalgo-knowledge.md). It holds
the architecture, every product surface, the REST and SDK catalog, WebSocket
protocol, symbol and order formats, indicators, OpenScript, charts, Flow, the
other skills, and the known conflicts between docs and code. Then open the one
reference, doc or skill the table below names for the task.

| User wants to | Open |
| --- | --- |
| Understand OpenAlgo, a feature, a page or a term | `references/openalgo-knowledge.md`, then the doc it cites |
| Install or reinstall OpenAlgo on the box, start or restart it | Sections 2-4 below, [references/install-and-run.md](references/install-and-run.md) |
| Know which credentials a broker needs, or which login it uses | [references/brokers.md](references/brokers.md), then the broker's page on docs.openalgo.in (`.md` suffix) |
| Connect the broker now (manual login, TOTP via secure form) | Section 5, [references/login-routines.md](references/login-routines.md) "Manual mode" |
| Set up the daily 7:00 AM IST auto-login (Indian brokers) | [references/login-routines.md](references/login-routines.md) "Automated mode" and its routine template |
| Upgrade OpenAlgo, or set up the Sunday 6:00 AM IST upgrade | [references/weekly-upgrade.md](references/weekly-upgrade.md) |
| Pull quotes, history, option chains; place Sandbox orders from Python | Knowledge sections 6, 7, 9, 10; `docs/prompt/openalgo python sdk.md`; `docs/api/<group>/<endpoint>.md` |
| Daily bars when the history API fails | Knowledge section 3 "Historify as a fallback" |
| Write, backtest or host a Python strategy on `/python` | Skill `python-strategy` |
| Stream live ticks or order updates | Knowledge section 8; `docs/prompt/websockets-format.md` |
| Compute indicators in Python (`openalgo.ta`) | Knowledge section 11; `/workspace/reference/openalgo-indicators.md`; `docs/prompt/indicators/` |
| Write a study or strategy for the `/trading` chart in OpenScript | Skill `openscript`; https://openalgo.in/script/llms.txt |
| Write a JavaScript chart indicator for `/trading` | Skill `chart-indicator`; `docs/custom-indicators.md` |
| Build a no-code workflow, webhook-to-order flow | Skill `flow-builder`; `docs/prompt/flow-import-format.md` |
| Multi-leg options strategy with risk rules | `docs/prompt/strategy_rms_documentation.md`, `docs/api/strategy-services/` |
| TradingView, ChartInk, Amibroker, MCP, Telegram, WhatsApp | Knowledge section 15; `docs/userguide/` (16-23), `docs/mcp-tool-reference.md` |
| Crypto (Delta Exchange) symbols or setup | `docs/prompt/crypto-symbol-format.md`; brokers.md Delta row |
| Trade Live, or asks about static IP | Section 8 below; knowledge section 5 |
| Change OpenAlgo's own code | `CLAUDE.md`, then `broker-integration`, `fd-audit`, `react-audit` (any change under `frontend/src`), `verify`, `version-bump` as they apply |
| Historify bulk watchlist, daily schedule, backfill, verify | [references/historify.md](references/historify.md) |
| Returns, event studies, earnings drift, straddle, OI, VIX, charts, screenshots | [references/analytics-recipes.md](references/analytics-recipes.md) |
| SDK gotchas, NFO symbols, routines, public content rules | [references/sdk-ops-and-content.md](references/sdk-ops-and-content.md) |
| Anything not covered above | `docs/INDEX.md`, then https://docs.openalgo.in/llms.txt |

### Rules

1. **Knowledge file first.** Read `references/openalgo-knowledge.md` before
   answering or acting on any OpenAlgo question.
2. **Never guess.** For a parameter, field, limit or behaviour, open the repo
   `docs/` file (via `docs/INDEX.md`) or the docs.openalgo.in page (append
   `.md`). If neither says, say it is not documented.
3. **When docs conflict, test the package.** Check the installed SDK in
   `/workspace/pyenv` (`inspect.signature`, a small call) or the repo code, and
   follow what runs. Known conflicts are in knowledge section 18.
4. **uv only.** `uv sync`, `uv run`, `uv add`. No pip, no bare python.
5. **Never echo secrets.** Collect passwords, API keys, TOTP secrets and codes
   through secure in-chat forms; store them on the box with `chmod 600`; never
   repeat them in chat, logs, routines or reports; never commit them.
6. **Sandbox by default.** Run test orders in Sandbox (analyzer) mode; read the
   mode first with `analyzerstatus()`. Switch to Live or place a Live order
   only when the user explicitly asks for that order.
7. **Static IP.** The box has no static IP; Live API orders from it will be
   rejected under the SEBI rule. Say so before the user relies on Live orders
   from the box.
8. **Trader language.** Say Live and Sandbox, never "paper" or "armed"; no
   emojis; give the cause and the next step, not status codes.
9. **One instance, one port each.** The box is shared by the user's bots:
   check for an existing checkout and a running app (ports 5000, 8765, 5555)
   before installing or starting another. OpenAlgo holds those ports, so any
   other app on the box gets a different port (check `ss -ltn` first).
10. **Login only in the daily routine; restart only the app.** Never connect
    the broker after an upgrade, a restart or a code change; the next daily
    routine does it. Restart the OpenAlgo process, never the box itself.
11. **Analysis only, no broker names in public.** Market analysis is stats and
    facts, no recommendations. Public content never names a broker or shows
    funds or margins ([references/sdk-ops-and-content.md](references/sdk-ops-and-content.md)).

## 1. What the user must supply

Ask for these up front, each through a secure form:

1. **OpenAlgo account**: username, email, password. Created once at `/setup`.
2. **Broker**: the broker code from [references/brokers.md](references/brokers.md).
3. **Broker credentials**: exactly the fields that table lists for that broker
   (they differ broker to broker). They go into `.env`, or, once the account
   exists, into Broker Configuration (`/broker/config`) in the box browser, which
   stores them encrypted and can hold keys for several brokers; a broker set in
   `.env` is always used first. Send the user the broker's
   docs.openalgo.in page so they can create the app and register the redirect URL
   `http://127.0.0.1:5000/<broker>/callback` (the code must match exactly).
4. **Login mode**: manual, or automated daily login. Automated needs whatever the
   broker's login asks for every day (user ID, password or PIN, and the **TOTP
   secret**, the base32 setup key shown when TOTP was enrolled, not a 6-digit code).

If the broker's login uses an SMS or email OTP (Nubra, Definedge), automation is
not possible; say so before the user spends time on it.

## 2. Install

Full commands and the reasons behind them: [references/install-and-run.md](references/install-and-run.md).

```bash
mkdir -p /workspace/repos && cd /workspace/repos
git clone --filter=blob:none https://github.com/marketcalls/openalgo.git && cd openalgo
uv python pin 3.13                     # writes .python-version (git-ignored)
uv sync --locked                       # requires-python >=3.12
cp .sample.env .env && chmod 600 .env
```

Pin before the first sync. The repo ships no `.python-version`, so an unpinned
uv picks the newest Python on the box (3.15 at the time of writing), where some
dependencies have no wheel yet and must build from source; the box has a C
compiler but no C++ compiler, so those builds fail. The same applies to any
other uv project on the box (`uv init --python 3.13`).

Then, **before the first start and before any account exists**:

- Replace `APP_KEY`, `API_KEY_PEPPER` and `FERNET_SALT` placeholders with fresh
  random values (the app also rotates placeholders on first run, but set them
  explicitly so the values are known and backed up).
- Fill the broker fields and `REDIRECT_URL` from the brokers table, or leave
  `BROKER_API_KEY`, `BROKER_API_SECRET` and `REDIRECT_URL` empty and enter the
  keys at `/broker/config` after the account exists (brokers.md legend).
- Leave `HOST_SERVER`, `FLASK_HOST_IP` (127.0.0.1) and the ports alone.

`API_KEY_PEPPER` and `FERNET_SALT` must never change after the account is
created: they hash the password and encrypt broker tokens and the API key, and a
change locks the user out. `APP_KEY` can be rotated later; it only signs sessions,
so a rotation logs everyone out and needs a restart.

## 3. Start the app headless

```bash
cd /workspace/repos/openalgo
nohup setsid script -qfec "uv run app.py" app.log >/dev/null 2>&1 &
```

Plain `nohup uv run app.py &` crashes: flask_socketio refuses to run Werkzeug
when stdin is not a TTY. `script` gives it a pseudo-terminal and `setsid` detaches it from
the shell. The app listens on `127.0.0.1:5000` (web) and `127.0.0.1:8765`
(WebSocket). Check with `curl -s http://127.0.0.1:5000/auth/app-info`.

## 4. First-time setup in the browser

1. Open `http://127.0.0.1:5000/setup` in the box browser and create the account
   with the user's username, email and password.
2. Log in, go to `/broker` and click **Login with <Broker name>** on the
   broker's card (section 5).
3. Open `/apikey` to read the API key that `/setup` generated (regenerate only
   if the user asks), and save it to the research
   project's `.env` (`/workspace/pyenv/.env`, `chmod 600`) as `OPENALGO_API_KEY`
   with `OPENALGO_HOST=http://127.0.0.1:5000`. Never paste it into chat unless the
   user asks for it.

Optional research tooling (separate uv project, not inside the OpenAlgo repo):
the `openalgo` SDK, `yfinance`, `pyotp`, and the `openalgo-charts` npm package.
See [references/install-and-run.md](references/install-and-run.md).

## 5. Connecting the broker

**Indian brokers** expire their sessions daily at about 3:00 AM IST
(`SESSION_EXPIRY_TIME = '03:00'`), so they must be connected once every day and
the 7:00 AM IST routine below applies to them only. **Crypto brokers** (Delta
Exchange) run 24/7: OpenAlgo reads the broker type from the plugin
(`broker/deltaexchange/plugin.json`) and skips the daily logout by itself while a
crypto broker is logged in (`utils/session.py`). Leave `DISABLE_SESSION_EXPIRY`
at `'false'` and `CRYPTO_MASTER_CONTRACT_CUTOFF_TIME` at its default: forcing the
flag to `'true'` would also stop the 3:00 AM logout for an Indian broker logged
in later. Connect once and do not create a daily login routine. If the dashboard
later shows a crypto broker disconnected, tell the user and reconnect when they
ask. The "Market" and "Daily login needed" columns in
[references/brokers.md](references/brokers.md) say which case a broker is. Two
modes:

**Manual (any broker).** Whenever the user asks, open OpenAlgo in the box browser,
log in, go to `/broker`, find the broker's card (search box at the top) and click
**Login with <Broker name>**, then stop at the broker's own login. If the card
shows **Open Dashboard**, that broker's session is already live: click it
instead. If it shows **Configure**, the broker's keys are not saved yet. Either
hand the user the screen to type their credentials and TOTP, or ask for the
one-time code through a secure form and type it in. Codes last 30 seconds: fill
and submit immediately, and click the submit button yourself if the page does not
auto-submit. The broker step must finish within 10 minutes of the click, or the
callback refuses it with "This broker login was not started from OpenAlgo, or it
took longer than 10 minutes"; start again from `/broker`.

**Automated daily login (Indian TOTP brokers).** Store the TOTP secret on the box,
generate codes with `pyotp`, and create a routine at 7:00 AM IST every day,
weekends included, that: ensures the app is running, logs in to OpenAlgo,
connects the broker, fills the TOTP, verifies the dashboard, and reports one
line. If the user has other bots that use OpenAlgo data, the routine can also
tell them it is ready as a data source, or that the login failed. Full script,
browser steps and the routine prompt:
[references/login-routines.md](references/login-routines.md).

The Zerodha flow (proven on 2.0.2.8, named here as the current page labels it):
OpenAlgo login, `/broker`, **Login with Zerodha**, Kite user ID and password,
**External TOTP** field, then the redirect lands on `/dashboard` with the broker
shown in Live mode and the master contract downloading.

Which brokers fit which mode, from the docs and the plugin code, is in the
"Daily login needed" and "TOTP automation" columns of
[references/brokers.md](references/brokers.md). Brokers that log in with key and
secret alone (the XTS family, Groww, Samco, Dhan Sandbox) need no TOTP: the
daily routine only clicks **Login with <Broker name>**. Delta Exchange also logs
in with key and secret alone, and needs no daily routine at all.

## 6. Secrets handling

- Collect through secure in-chat forms or secret requests. Never repeat a secret,
  password, TOTP secret or API key back in chat, logs, commit messages or reports.
- Store broker login secrets, including the TOTP secret, in
  `/workspace/secrets/<broker>.env`, directory `chmod 700`, files `chmod 600`,
  so only the box account the bot runs as can read them. OpenAlgo's own `.env`
  stays in the repo root, `chmod 600`, and is git-ignored.
- The box is shared by every bot of this user. `chmod 600` keeps other OS users
  out, not other bots of the same user; tell the user that plainly.
- If the user pastes a secret into chat anyway, use it, then suggest rotating it
  at the broker.
- Before any upgrade or key change, copy `.env` to a dated backup with
  `chmod 600`.

## 7. Weekly upgrade

A routine every Sunday at 6:00 AM IST: re-read `CLAUDE.md` and `upgrade/README.md`
for changed procedure, stop the app, back up `.env`, the key folders (`keys/`,
`db/agent-vault/`), `strategies/` and all six stores in `db/`,
`git pull --ff-only`, `uv sync --locked`, `cd upgrade && uv run migrate_all.py`,
merge new `.sample.env` keys into `.env` without touching existing values,
restart the app (never the box), update the `openalgo` SDK and `openalgo-charts`,
verify, and report. Do not log in to the broker: the 7:00 AM daily routine does
that. On any failure roll back to the previous commit and backup and report the
exact error. Do not run `install/update.sh` on the box: it has a local mode, but
it stashes tracked changes, its backup skips `health.db`, and it cannot restart
the TTY-wrapped app. Steps and routine prompt:
[references/weekly-upgrade.md](references/weekly-upgrade.md).

## 8. Limits of the box

- **No static IP.** Box egress goes through a shared, rotating Cloudflare pool
  (seen as different `104.28.x.x` addresses minutes apart). It cannot be
  whitelisted with a broker.
- **SEBI static IP mandate (effective April 1, 2026).** Transactional API orders
  need the broker to see the registered static IP. Live orders placed from the box
  will be rejected. For Live trading, run OpenAlgo on a VPS with a static IP
  registered in the broker's developer console, and let Grok Bot drive that
  instance over its API.
- **What works on the box:** login, quotes, history, WebSocket data, `/trading`
  charts, indicators, scanners, backtests, Flow and Python strategies in Sandbox
  mode (1 Crore sandbox capital).
- **Brokers that whitelist all API calls, not only orders,** may fail even to log
  in or fetch data from the box. The docs say this for IIFL Capital, Tradejini and
  TradeSmart; see the notes column in the brokers table.

## 9. Verification checklist

Run all of these before telling the user setup is done:

- [ ] `git -C /workspace/repos/openalgo status` clean except the user's own work; `.env` is ignored
- [ ] `stat -c %a .env` is `600`; `/workspace/secrets` is `700` and its files `600`
- [ ] `APP_KEY`, `API_KEY_PEPPER`, `FERNET_SALT` are not placeholders: `grep -c OPENALGO_PLACEHOLDER .env` prints `0` (do not print values)
- [ ] Broker set in `.env`: the `REDIRECT_URL` broker code matches the broker in the table. Keys saved at `/broker/config`: the broker's card on `/broker` offers **Login with <Broker name>**, not **Configure**
- [ ] `curl -s http://127.0.0.1:5000/auth/app-info` returns `"status":"success"` and a version
- [ ] Ports 5000 and 8765 are listening on 127.0.0.1 (`ss -ltn`)
- [ ] `/dashboard` shows the broker connected and the master contract loaded
- [ ] `POST /api/v1/ping` with the API key returns `pong` and the broker name
- [ ] A read-only SDK call works, for example a RELIANCE NSE quote
- [ ] Indian broker: daily login routine (if chosen) created for 7:00 AM IST every day, tested once by logging out and running it. Crypto broker: no daily routine created
- [ ] Weekly upgrade routine created for Sunday 6:00 AM IST
- [ ] The user has been told about the static IP limit for Live orders

## Things that went wrong on the box, and the fix

| Symptom | Cause | Fix |
| --- | --- | --- |
| App exits right after `nohup uv run app.py &` | flask_socketio refuses Werkzeug when stdin is not a TTY | Start with `setsid script -qfec "uv run app.py" app.log` |
| TOTP typed but Kite does not move on | The page did not auto-submit | Click Continue; generate a fresh code if more than 25 s passed |
| "Invalid credentials" with the right password | `API_KEY_PEPPER` or `FERNET_SALT` changed after account creation | Restore them from the `.env` backup; see `upgrade/README.md` |
| Funds cards read 0.00 on a weekend | Not confirmed; seen on a Saturday right after a good login | Recheck on a trading day before treating it as a fault |
| Broker rejects a Live order (expected, not tested) | No static IP on the box | Use Sandbox here, Live from a static IP VPS |
| `uv sync` or `uv add` fails building a package from source | uv picked a very new Python with no wheel for it, and the box has no C++ compiler | `uv python pin 3.13` (or `uv init --python 3.13`), then sync again |
| `history` fails in a burst (broker error text, or `Expecting value`) | Broker history API unavailable for a while | Read daily bars from Historify instead (knowledge section 3) and say which source was used |
| A second app will not start, or OpenAlgo stops answering | Port clash with 5000, 8765 or 5555 | Give the other app its own port |
