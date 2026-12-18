# Broker credentials and login types

Sources, checked Oct 17, 2026 (Nuvama and Sahi rows added Nov 20, 2026 from the plugin code and `utils/broker_setup_guide.py`):

- docs.openalgo.in broker pages, `https://docs.openalgo.in/connect-brokers/brokers/<page>.md`
  (index: `https://docs.openalgo.in/connect-brokers/brokers.md`); Delta Exchange
  at `https://docs.openalgo.in/crypto/exchanges/delta-exchange.md`
- `VALID_BROKERS` in `.sample.env` (39 codes)
- Login behaviour from the code: `utils/broker_login.py` (`login_url`, where
  **Login with <Broker name>** on `/broker` goes), `utils/broker_setup_guide.py`
  (`sign_in` per broker: `redirect`, `form` or `saved_keys`),
  `blueprints/brlogin.py` (`broker_callback`), `frontend/src/pages/BrokerTOTP.tsx`
  (fields on OpenAlgo's own login forms)

Re-check the broker page before every new setup: brokers change their portals.
Where the docs are silent the table says **not documented**; do not guess.

## Legend

- **Redirect**: `REDIRECT_URL = 'http://127.0.0.1:5000/<code>/callback'` unless the
  row says otherwise. Register the same URL in the broker's developer portal when
  it asks. `REDIRECT_URL` names the broker whose keys are in `.env`, so the code
  must match exactly. The `.env` broker lines are optional: leave
  `BROKER_API_KEY`, `BROKER_API_SECRET` and `REDIRECT_URL` empty and enter the
  keys at Broker Configuration (`/broker/config`) in the box browser instead,
  typed from the secure form values and never echoed. Keys saved there are stored
  encrypted (`database/broker_keys_db.py`) and can be kept for more than one
  broker; one broker is logged in at a time, and a broker set in `.env` is always
  used first.
- **Login in OpenAlgo** (what happens after **Login with <Broker name>** on
  `/broker`; the server picks the destination in `utils/broker_login.py`):
  - *OAuth redirect*: OpenAlgo sends the browser to the broker's own login page,
    which redirects back to the callback.
  - *OpenAlgo form*: OpenAlgo shows its own form at `/broker/<code>/totp`.
  - *Key and secret*: no login screen; OpenAlgo creates the session from the
    saved keys.
  - *OTP form*: OpenAlgo triggers an SMS or email OTP and shows a form for it.

  The broker step must finish within 10 minutes of the click; the callback
  refuses an answer to a login that OpenAlgo did not start or that took longer.
- **Daily login needed**: Indian sessions expire at about 3:00 AM IST, so every
  Indian broker needs a connect each day. Crypto does not (see Delta Exchange).
- **TOTP automation** (for the 7:00 AM routine):
  - *Yes*: the daily inputs are static values plus a TOTP the bot can generate
    from the TOTP secret with pyotp.
  - *Not needed*: **Login with <Broker name>** alone works; the routine only
    clicks it.
  - *No*: needs an OTP delivered to the user's phone or email.
  - *Unverified*: broker-hosted page; the docs do not describe its fields. Try it
    in manual mode first; automate only if the page is a plain user ID, password
    and TOTP form.
- **IP**: the page says the broker whitelists a static IP. See the IP section
  at the end for what that means on the box.

## Table

| Code | Broker | Market | `.env` fields | Login in OpenAlgo | Daily inputs | Daily login needed | TOTP automation | Notes |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `fivepaisa` | 5paisa | Indian | KEY `API_Key:::User_ID:::client_code`; SECRET Encryption Key | OpenAlgo form | Client ID / mobile, PIN, TOTP | Yes | Yes (TOTP secret source not documented) | Keys from Xstream API, Get API Keys |
| `fivepaisaxts` | 5paisa (XTS) | Indian | KEY, SECRET (Interactive app); `BROKER_API_KEY_MARKET`, `BROKER_API_SECRET_MARKET` (Market Data app) | Key and secret (from code; docs page silent) | None | Yes | Not needed | Redirect URL left empty in the XTS portal; `.env` still uses the code |
| `aliceblue` | AliceBlue | Indian | KEY App Code (not the login user ID); SECRET API Secret | OAuth redirect (`ant.aliceblueonline.com`) | Broker page, not documented | Yes | Unverified | IP asked at registration |
| `angel` | AngelOne | Indian | KEY SmartAPI key; SECRET unused (leave placeholder) | OpenAlgo form | Client ID, PIN, TOTP | Yes | Yes (TOTP enabled at smartapi.angelbroking.com/enable-totp, which shows a QR and a token) | |
| `arrow` | Arrow | Indian | KEY appID; SECRET appSecret | OAuth redirect (`app.arrow.trade`) | Broker page, not documented | Yes | Unverified | IP mandatory in app form |
| `compositedge` | Compositedge (XTS) | Indian | KEY, SECRET (Interactive); `_MARKET` pair (Market Data) | OAuth redirect (XTS hosted login) | Broker page; docs say enable TOTP | Yes | Unverified | Redirect URL required for the Interactive app |
| `definedge` | Definedge Securities | Indian | KEY API Token; SECRET API Secret | OTP form (OTP sent when the login starts) | OTP from phone / email | Yes | No | Manual mode only |
| `deltaexchange` | Delta Exchange | Crypto | KEY, SECRET | Key and secret | None | No | Not needed | No `.env` change needed: OpenAlgo skips the daily logout for a crypto broker by itself. No daily routine. IP whitelist. Symbols per `docs/prompt/crypto-symbol-format.md` |
| `dhan` | Dhan | Indian | KEY `client_id:::api_key`; SECRET API Secret | OAuth redirect (via `/dhan/initiate-oauth`) | Broker page; TOTP mandatory on the account | Yes | Unverified | IP (up to two); docs: daily login mandatory |
| `dhan_sandbox` | Dhan (Sandbox) | Indian (sandbox broker) | KEY client ID (or `client_id:::api_key`); SECRET sandbox access token | Key and secret | None | Yes (Indian plugin, same expiry; not documented separately) | Not needed | Separate plugin; switching to live Dhan changes `REDIRECT_URL` too. Simulated, not exchange orders |
| `firstock` | Firstock | Indian | KEY Vendor Code; SECRET API Key | OpenAlgo form | User ID, password, TOTP | Yes | Yes (TOTP secret source not documented) | |
| `flattrade` | Flattrade | Indian | KEY `client_id:::api_key`; SECRET API secret | OAuth redirect (`auth.flattrade.in`) | Broker page, not documented | Yes | Unverified | Primary IP required; key needs approval |
| `fyers` | Fyers | Indian | KEY App ID; SECRET Secret ID | OAuth redirect | Broker page, not documented | Yes | Unverified | |
| `groww` | Groww | Indian | KEY API key; SECRET API secret | Key and secret (checksum flow, from code) | None | Yes | Not needed | IP via Add/Update Static IP. Signs in with the saved keys; no TOTP |
| `hdfcsecurities` | HDFC Securities (InvestRight) | Indian | KEY API Key; SECRET API Secret | OAuth redirect (`developer.hdfcsec.com`) | Broker page, not documented | Yes | Unverified | Docs use `REDIRECT_URL = 'https://openalgo.local/hdfcsecurities/callback'`; how that reaches the box is not documented. IP mandatory |
| `hdfcsky` | HDFC Sky | Indian | KEY API Key; SECRET API Secret | OAuth redirect (`developer.hdfcsky.com`) | Broker page, not documented | Yes | Unverified | Docs use `https://openalgo.local/hdfcsky/callback`; same open question. IP mandatory |
| `ibulls` | IndiaBulls (XTS) | Indian | KEY, SECRET (Interactive); `_MARKET` pair | Key and secret (docs confirm no login screen) | None | Yes | Not needed | Code is `ibulls`, not `indiabulls` |
| `iifl` | IIFL (XTS) | Indian | KEY, SECRET (Interactive); `_MARKET` pair | Key and secret (docs confirm) | None | Yes | Not needed | Do not swap the two pairs: login works but quotes stay empty |
| `iiflcapital` | IIFL Capital | Indian | KEY App Key; SECRET App Secret | OAuth redirect | Broker page, not documented | Yes | Unverified | Docs: IIFL rejects all API calls from a non-whitelisted IP. Likely unusable from the box |
| `indmoney` | IndMoney (INDstocks) | Indian | KEY Client ID; SECRET blank for MPIN + TOTP (or a manual 24 h access token) | OpenAlgo form (when SECRET blank) | MPIN, TOTP | Yes | Yes (docs: setup key shown once at enrolment) | IP configured on INDstocks |
| `jainamxts` | JainamXTS | Indian | KEY, SECRET (Interactive); `_MARKET` pair | Key and secret (from code; docs silent) | None | Yes | Not needed | |
| `kotak` | Kotak Securities (Neo) | Indian | KEY 5-character UCC; SECRET Neo token | OpenAlgo form | Mobile number, MPIN, TOTP | Yes | Yes (TOTP registered by QR; extracting the secret is not documented) | |
| `motilal` | Motilal Oswal | Indian | KEY client code; SECRET generated API key | OpenAlgo form | User ID, password, TOTP, date of birth (DD/MM/YYYY) | Yes | Yes (docs: copy the 32-character secret key) | |
| `mstock` | mStock (Mirae Asset) | Indian | KEY client code; SECRET API key (Type B) | OpenAlgo form | Password, TOTP | Yes | Yes (docs: Generate TOTP; secret source not detailed) | |
| `nubra` | Nubra | Indian | KEY registered mobile number; SECRET 6-digit MPIN | OTP form (SMS sent when the login starts) | SMS OTP | Yes | No (docs: OpenAlgo forces the SMS path even with TOTP enrolled) | IP via Resources, Update Static IP |
| `nuvama` | Nuvama (API Connect) | Indian | KEY API Key; SECRET API Secret | OAuth redirect (`www.nuvamawealth.com/api-connect/login`) | Login id, password, OTP on Nuvama's page (from the setup guide; OTP delivery not documented) | Yes | Unverified | Register the exact redirect URL on the API key. The callback reads `request_id`; Nuvama also reports the account on login. IP whitelisting not documented |
| `paytm` | Paytm Money | Indian | KEY API Key; SECRET API Secret | OAuth redirect (`login.paytmmoney.com`) | Broker page, not documented | Yes | Unverified | |
| `pocketful` | Pocketful | Indian | KEY App ID; SECRET App Secret | OAuth redirect (`trade.pocketful.in/oauth2/auth`) | Broker page, not documented | Yes | Unverified | |
| `rmoney` | RMoney (XTS) | Indian | KEY, SECRET (Interactive); `_MARKET` pair | OAuth redirect (XTS hosted login, from code) | Broker page, not documented | Yes | Unverified | Docs say leave the portal redirect empty, yet the code redirects to the XTS login; unclear |
| `rupeezy` | Rupeezy (Vortex) | Indian | KEY Application ID; SECRET Vortex API Key | OAuth redirect (`flow.rupeezy.in`) | Broker page, not documented | Yes | Unverified | Only client codes whitelisted at app creation can log in. IP. Missing from the brokers index page list |
| `sahi` | Sahi | Indian | KEY API key id (starts `pk_`, Sahi web, Profile, API Dashboard, created with Full access); SECRET the secret shown once (starts `sahi_sk_`) | OpenAlgo form (one optional field) | TOTP key: the code from the authenticator app. Regular key: nothing, but the key must be approved in Sahi's API Dashboard once each trading day first | Yes | Yes with a TOTP key (secret source not documented); No with a Regular key (daily approval in Sahi's dashboard) | Static IP required: Sahi refuses orders from any other address |
| `samco` | Samco | Indian | KEY API Key (emailed); SECRET API Secret (shown once) | Key and secret (`/broker/samco/auth`) | None | Yes | Not needed | IP whitelist; the login also checks the IP |
| `shoonya` | Shoonya (Finvasia) | Indian | KEY `userid:::client_id`; SECRET secret code | OAuth redirect (`api.shoonya.com`) | Broker page, not documented | Yes | Unverified | Docs use `https://openalgo.local/shoonya/callback`. `BrokerTOTP.tsx` still has an unused form entry; the server redirects |
| `tradejini` | Tradejini (CubePlus) | Indian | KEY app API Key; SECRET blank | OpenAlgo form | CubePlus PIN, 2FA (`totp` or `otp`) | Yes | Yes with `totp` | Docs: individual apps accept requests only from the whitelisted IP; login fails with 401 otherwise. Likely unusable from the box |
| `tradesmart` | TradeSmart | Indian | KEY `client_id:::api_key` (api_key = App ID); SECRET Secret Key | OAuth redirect (`v2api.tradesmartonline.in`) | Broker page, not documented | Yes | Unverified | Docs: login IP must match the Primary Static IP. Likely unusable from the box. Manual token fallback via `?access_token=` in code |
| `upstox` | Upstox | Indian | KEY API Key; SECRET API Secret | OAuth redirect (`api.upstox.com`) | Broker page, not documented | Yes | Unverified | |
| `wisdom` | Wisdom Capital (XTS) | Indian | KEY, SECRET (Interactive); `_MARKET` pair | Key and secret (from code; docs silent) | None | Yes | Not needed | |
| `zebu` | Zebu (MYNT) | Indian | KEY `userid:::client_id` (quote once as a whole); SECRET secret code | OAuth redirect (`go.mynt.in`) | Broker page, not documented | Yes | Unverified | |
| `zerodha` | Zerodha (Kite) | Indian | KEY API Key; SECRET API Secret | OAuth redirect (`kite.zerodha.com/connect/login?v=3`; the return carries the state the callback checks) | Kite user ID, password, External TOTP | Yes | Yes, verified on the box Oct 17, 2026 | Kite page may not auto-submit; click Continue |

39 codes: 38 Indian (including the Dhan Sandbox plugin) and 1 crypto.

## Where the docs are unclear

- **HDFC Securities, HDFC Sky, Shoonya**: the pages give an `https://openalgo.local/...`
  redirect instead of `http://127.0.0.1:5000/...`. Not documented how that host
  reaches a local install. Ask the user what they registered and use exactly that.
- **RMoney**: page says leave the portal redirect empty; the code sends the user to
  the XTS hosted login with a return URL built from `HOST_SERVER`.
- **5paisa (XTS), JainamXTS, Wisdom Capital**: pages do not say whether there is a
  login screen; the code creates the session from key and secret (IIFL and
  IndiaBulls pages confirm this for the same XTS pattern).
- **Rupeezy**: present in the docs index and `VALID_BROKERS` but listed without a
  link or code on the brokers index page.
- **AliceBlue, Shoonya, Zebu**: `BrokerTOTP.tsx` still has form entries for them,
  but the server redirects them to the broker's site (`utils/broker_setup_guide.py`
  says `redirect`). Groww signs in with its saved keys. The table follows the
  server.
- **Every OAuth redirect broker except Zerodha**: the docs do not describe the
  broker-hosted login fields, so TOTP automation is unverified.
- **TOTP secret**: most pages describe scanning a QR code, not copying the base32
  key. Only IndMoney and Motilal Oswal say a key is shown to copy.
- **Dhan Sandbox**: daily expiry is not documented separately; treated as an
  Indian plugin.

## Static IP on the box

The box has no static IP (shared rotating Cloudflare egress). Under the SEBI
mandate effective April 1, 2026, Live API orders need the broker-registered IP,
so Live orders from the box will be rejected for every broker. Data, charts and
Sandbox mode still work for brokers that whitelist only orders. IIFL Capital,
Tradejini and TradeSmart docs say the whitelist applies to all API calls or the
login itself, so those may not work on the box at all. Delta Exchange also
whitelists IPs for its API key. For Live trading, run OpenAlgo on a VPS with a
static IP and register that IP with the broker.
