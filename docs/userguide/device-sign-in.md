# Device sign-in: the mobile and TV apps

The OpenAlgo mobile app and the OpenAlgo TV app sign in to your OpenAlgo with a
short code instead of your API key. The app shows a code; you approve it on the
OpenAlgo web while signed in, and tick what the device may do. The device never
learns your API key, you can see every device on **Connected devices**, and you
can sign any of them out at once.

Your API key keeps working exactly as today for TradingView, Amibroker,
ChartInk, Excel, Python and everything else. Device sign-in is an extra way in,
not a replacement.

***

### What you need

1. **Device sign-in turned on.** It is off on a new install and after an
   upgrade, until you turn it on in **Admin → Device sign-in**
   (`/admin/device-sign-in`, below). It applies at once: no restart, and
   nothing to change in `.env`. An app that finds it off says so.
2. **An API key on your account.** Create it on **API Key**. Devices use it on
   the server and never see it; without one, Approve is disabled and the page
   says so.
3. **An address the device can reach** (below). The device and the browser you
   approve from do not have to be the same machine.

After upgrading an existing install, run `cd upgrade && uv run migrate_all.py`
as for every release; it adds the device tables, among them the one that keeps
the Admin page's settings (OpenAlgo also creates them when it starts). Device
sign-in stays off until you turn it on.

If your `.env` still has `DEVICE_AUTH_ENABLED`, `DEVICE_AUTH_WRITE_ENABLED`,
`DEVICE_AUTH_TRUSTED_PROXIES` or `DEVICE_AUTH_CLIENT_IP_HEADER` lines from a
pre-release build, OpenAlgo ignores them and copies nothing from them; you may
delete them.

***

### Signing in a device

1. In the app, enter your OpenAlgo address and start the sign-in. The app
   shows a code such as `BDKF-QRTW` and a QR code.
2. On the phone, tap **Approve in browser**; on a TV, scan the QR code with your
   phone or open the address it shows on any browser. The link opens the
   approval page, `/device`, with the code filled in.
3. Sign in to OpenAlgo if the page asks (your password, and your authenticator
   code only if you turned it on for login). No broker login is needed: a
   device is linked to your OpenAlgo account, not to today's broker session.
4. Check the page. It names the app ("This request says it is OpenAlgo Mobile,
   and the device calls itself ..."), when and from which address the request
   came, and the permissions the device asked for:

   | Permission | What the device may do |
   |---|---|
   | Market data | Quotes, depth, history, option chains and Greeks, symbol search, the live feed's market data |
   | Account | Orders, trades, positions, holdings, funds, margin, strategy runs, the live feed's order updates |
   | Trading | Place, modify and cancel orders, close positions, GTT orders, start and stop strategies |
   | Charts | Read the chart setup you save on `/trading` (studies and their settings, chart settings, drawings and OpenScript studies) and your watchlists each time the app opens; custom JavaScript indicators stay on the web for now |

   **Trading is never ticked for you.** Tick it only if this device should
   place orders. Charts is ticked; untick it and the device reads no chart
   setup and no watchlist. At least one permission must stay ticked.

   **Charts now covers your watchlists** (OpenAlgo 2.0.3.9 and later):
   OpenAlgo TV shows the watchlists you keep on the OpenAlgo web, read only.
5. Press **Approve**. The device signs in within a few seconds.

**The password check.** Approving needs a password check within the last 10
minutes. A login is one, so a sign-in you start right after logging in
approves at once. Otherwise the page asks you to **Confirm your password**
first (the same as the login form asks, nothing more). Five wrong passwords in
15 minutes lock approvals for 15 minutes.

**On another network, type the code.** When the device's request came from a
different network than the browser you are approving from, the page does not
show the code, warns you in red, and asks you to **type the code your device
shows**. A link someone sent you is then a dead end, because you do not have
the code in front of you. Three wrong codes deny that request. If you did not
start the sign-in yourself on a device in front of you, press **Deny**.

Only approve a sign-in you started yourself, just now. Never approve a code
someone sent you.

***

### Addresses: local network and domain

The app uses the address you give it for everything: the approval link, the
API and the live feed are all built from it.

| Install | Web and API | Live feed |
|---|---|---|
| On your computer, phone on the same Wi-Fi | `http://<computer's LAN address>:5000`, for example `http://192.168.1.20:5000` | `ws://192.168.1.20:8765` |
| On your own domain | `https://yourdomain.com` | `wss://yourdomain.com/ws` |

- **Local network:** OpenAlgo must listen on the network, not only on the
  computer itself: `FLASK_HOST_IP = '0.0.0.0'` (or the LAN address) for the web
  and the API, and `WEBSOCKET_HOST = '0.0.0.0'` for the live feed. When the live
  feed listens only on `127.0.0.1`, OpenAlgo tells the app, so it can ask you
  to set `WEBSOCKET_HOST` to `0.0.0.0` and restart. Plain `http` and `ws` are
  accepted from your local network.
- **Domain:** from the internet, sign-in is accepted over `https` only ("Use
  this server's https address to sign in."). A token the device received
  through one address also works through the other, so a phone signed in at
  home keeps working on the domain.
- **When OpenAlgo cannot tell where a device is.** Behind a proxy it does not
  trust (Docker's gateway before you trust it on Admin, Device sign-in, or a
  proxy that does not name the device), OpenAlgo cannot tell your local network
  from the internet, so it asks for `https` there too: "This server cannot tell
  which network this device connects from, so it needs its https address. An
  admin can set Trusted proxies in Admin, Device sign-in." Set Trusted proxies
  (below), or sign in at the `https` address.
- **The HTTPS cookie trap.** When your `HOST_SERVER` is an `https` address,
  OpenAlgo keeps your web sign-in only over `https`. Opening the approval page
  at `http://<LAN address>:5000` then cannot keep you signed in, and the page
  says to open OpenAlgo at its `https` domain address instead. Sign the device
  in with the domain address too.

***

### Behind nginx, Docker or another proxy

The approval page decides "same network or not" from the device's real
address, so OpenAlgo must know which proxy may tell it that address. Both
settings are under **Advanced** on **Admin → Device sign-in**, and apply at
once:

| Setting | Default | Meaning |
|---|---|---|
| **Trusted proxies** | `local` | Who may tell OpenAlgo a device's real address. `local` is a proxy on the same machine (the official nginx setup). `local,docker_gateway` is for Docker behind the host's nginx. Further IP addresses or CIDR ranges may follow, separated by commas. `none` trusts nobody. Anything else is refused when you save |
| **Client IP header** | `X-Real-IP` | The one header that proxy sets with the device's address. The official nginx blocks set `X-Real-IP`. `X-Forwarded-For` for a tunnel or proxy that appends to it (ngrok, cloudflared, Caddy), and `CF-Connecting-IP` or `True-Client-IP` only when every request reaches your nginx through that CDN |

**Docker behind the host's nginx.** Inside the container every connection
comes from the Docker gateway. Until you set **Trusted proxies** to
`local,docker_gateway`, OpenAlgo cannot tell your network from the internet:
every approval counts as coming from a different network (type the code), and
a device must sign in at the `https` address. When
OpenAlgo runs in a container that does not trust its gateway, the Admin page
says so and offers the value with one button, and OpenAlgo logs a warning
naming it when device sign-in is turned on.

**A tunnel: ngrok or cloudflared.** OpenAlgo's own ngrok tunnel (`NGROK_ALLOW`)
and cloudflared reach OpenAlgo from the same machine and name the device in
`X-Forwarded-For`, not `X-Real-IP`. Set **Client IP header** to
`X-Forwarded-For` in **Admin → Device sign-in**, **Advanced**, and save.

Until then OpenAlgo cannot tell where a request through the tunnel comes from:
every approval through it counts as coming from a different network (type the
code), every device using the tunnel shares one set of sign-in limits, and
OpenAlgo logs a warning naming the setting. The same applies to Caddy or
another reverse proxy on the same machine that does not set `X-Real-IP`, and
to a tunnel in front of your nginx.

***

### Connected devices

**Profile menu, Connected devices** (`/devices`) lists every signed-in device:
its name in quotes (the device's own words), the app, its permissions, **New**
for a day after you approved it, when and from where it was approved and asked
from, when and how it was last used (the API, the live feed or a sign-in
refresh), the date it signs out if unused, and for Trading the date the
Trading period ends.

- **Sign out** ends that device at once: the API refuses it on its next request
  and its live feed closes within a second.
- **Sign out all devices** does the same for every device. Its option **Also
  replace the signing key** is for when you think a device's sign-in was
  stolen: every access token stops at once, including Remote MCP clients',
  which sign in again by themselves.
- Devices signed out in the last 30 days are listed below, with why.

**Regenerating your API key** on **API Key** does not sign devices out: the
next request uses the new key. The confirmation lists the devices that can
trade and offers **Also sign out all devices**.

***

### How long a device stays signed in

- A device used at least once in 30 days stays signed in. After 30 days without
  use it lapses and must be approved again.
- **Trading lasts 90 days.** A device given Trading must be approved again 90
  days after its approval, even if it is used every day. Connected devices shows
  the date. Devices without Trading have no such limit.
- **The daily 03:00 logout never signs a device out.** At 03:00 your broker
  session ends as usual; the device stays signed in to OpenAlgo. Until you log
  in to your broker again on the OpenAlgo web, the app's requests are answered
  exactly as an API-key client's are (the broker is logged out), and its live
  feed reconnects and waits. After your broker login it works again, with no
  new approval.

| Signs every device out | Does not sign devices out |
|---|---|
| A password change or reset (also `upgrade/reset_admin_password.py`) | Logging out of OpenAlgo or of your broker |
| **Sign out all devices** | The daily 03:00 logout |
| Rotating `API_KEY_PEPPER` (`upgrade/rotate_pepper.py`) | Regenerating your API key |
| | The Remote MCP kill switch |

A single device is also signed out by **Sign out**, by its own Sign out in the
app, after 30 days unused, at the end of its Trading period, and when its
sign-in is used from two places at once (a copied refresh token).

***

### Turning it on and off

**Admin → Device sign-in** (`/admin/device-sign-in`) holds the switches. They
are kept in OpenAlgo's database, never in `.env`, and a change applies at once,
on the web and on the live feed: nothing needs a restart. Each change is
written to the device sign-in audit log, `log/device_auth.jsonl`, and shows on
Diagnostics.

| Switch | New install and after an upgrade | Effect |
|---|---|---|
| **Device sign-in** | Off | On lets the apps sign in with a code. Off stops new sign-ins, makes the API and the live feed refuse device tokens, and closes every device's live feed at once. No device is signed out: devices already signed in work again when you turn it back on, if they have not lapsed |
| **Allow devices to trade** | On | Each device still needs **Trading** ticked when you approve it. Off allows read-only devices only: Trading is not offered on the approval page, and no device can place orders |

While device sign-in is off, **Connected devices** still lists your devices,
and **Sign out** and **Sign out all devices** still work. A device can also
still sign itself out from the app.

Device sign-in is independent of Remote MCP (`MCP_HTTP_ENABLED`). It also
needs an `API_KEY_PEPPER` of at least 32 characters, which every official
installer generates; with a shorter one the Admin page says device sign-in is
not ready and why, and refuses to turn it on.

***

### Troubleshooting

| What you see | What to do |
|---|---|
| The app says device sign-in is turned off | Turn it on in **Admin → Device sign-in**; no restart is needed |
| The app says this server has no device sign-in | Update OpenAlgo |
| The Admin page says device sign-in is not ready | It names the cause: an `API_KEY_PEPPER` shorter than 32 characters, or a signing key that could not be made (the OpenAlgo log has the details). Fix it, then turn device sign-in on again |
| The approval page says it cannot sign you in at this address | You opened it over `http` on an install whose `HOST_SERVER` is `https`. Open OpenAlgo at its `https` domain address, and sign the device in with that address too |
| "This code has expired or was already used." | Codes last 10 minutes and work once. Start the sign-in again on the device |
| Approve is disabled: "Create your API key on the API Key page first." | Create the API key, then approve |
| Every approval asks you to type the code, even at home | In **Admin → Device sign-in**, **Advanced**: on Docker, set **Trusted proxies** to `local,docker_gateway`; through ngrok or cloudflared, set **Client IP header** to `X-Forwarded-For`; behind another proxy, add its address to **Trusted proxies** |
| The live feed does not connect on your local network | Set `WEBSOCKET_HOST = '0.0.0.0'` in `.env` and restart |
| After 03:00 the app shows its broker message | Log in to your broker on the OpenAlgo web, as every morning |

The technical design is [prd/device-auth.md](../prd/device-auth.md); the API
side is in [api/README.md](../api/README.md#signed-in-devices-bearer-token) and
the live feed side in
[prompt/websockets-format.md](../prompt/websockets-format.md#signed-in-devices).
