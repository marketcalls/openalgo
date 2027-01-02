# 23 - IP Security

## Request Boundary

`SecurityMiddleware` checks the resolved client IP against `logs.db` before Flask handles the request. An active ban returns plain-text HTTP 403 and removes the scoped logs session on both blocked and allowed paths.

Client-IP resolution is deliberately gated by `TRUST_PROXY_HEADERS`:

- Default `FALSE`: use only the immediate peer (`REMOTE_ADDR` / `request.remote_addr`).
- `TRUE`: use the address the reverse proxy names: `X-Real-IP`, which the installers' nginx overwrites, or else the last `X-Forwarded-For` entry. When that address is Cloudflare (its published ranges are listed in `utils/ip_helper.py`), the client is `CF-Connecting-IP`, which Cloudflare sets. When it is a tunnel on the same machine, the client is the `X-Forwarded-For` entry before it, which the tunnel appended. Anything else in these headers is the visitor's own text and is not read.

The proxy must set `X-Real-IP` itself, because most pass a visitor's own copy on. In Caddy that is `header_up X-Real-IP {remote_host}`.

Another proxy or load balancer in front of nginx, on another address than `127.0.0.1` (a `cloudflared` container, for example), must be named in nginx. Otherwise every visitor is seen as that proxy, so a webhook allowlist refuses them all and one ban stops them all:

```nginx
set_real_ip_from 172.17.0.2;   # the proxy's own address, as exact as you can
real_ip_header X-Forwarded-For;
```

Do this only for a proxy that itself adds the visitor to `X-Forwarded-For`, and name its address rather than a whole network: every machine named there can claim any address. A TCP load balancer adds nothing, so with these lines a visitor through it could name any address. Use the PROXY protocol there instead.

Known limits:

- Anyone can send a request from inside Cloudflare's network straight to the server's own address and name any client, also on a server that does not use Cloudflare. A server that does not use Cloudflare closes this with `proxy_set_header CF-Connecting-IP "";` in each nginx `location` that reaches OpenAlgo. A server behind Cloudflare closes it with Authenticated Origin Pulls and a certificate of its own (per zone or per hostname). The global option does not help: every Cloudflare account shares its certificate. The rate limits count such a sender as a new visitor for each address it names (each /64 for IPv6). Its failed sign-ins and reset codes still count for the account as a whole, unless it names an address that signed in during the last 30 days, and that address has limits of its own.
- A plain TCP forwarder on the same machine (`sslh`, `frp` in TCP mode, `ngrok tcp`) adds no entry of its own, so a visitor through it can name any address. Use an HTTP mode or the PROXY protocol.

Enable forwarded headers only when a controlled reverse proxy is the sole route to Gunicorn/Flask. Otherwise a direct client can spoof those headers and evade per-IP controls.

## Device Sign-in Has Its Own Resolver

Device sign-in does not use `get_real_ip()`: it must tell the trader's own network from the internet and answers `unknown` when it cannot. `utils/device_auth/client_ip.py` reads two settings from **Admin, Device sign-in, Advanced** instead (stored in the database, applied without a restart):

| Setting | Default | Meaning |
|---|---|---|
| Trusted proxies | `local` | Peers allowed to name the client: `local` (loopback or a Unix socket), `docker_gateway` (the container's default gateway), further IP addresses or CIDR ranges, or `none` |
| Client IP header | `X-Real-IP` | The one header such a proxy sets; for `X-Forwarded-For`, the right-most entry that is not itself a trusted proxy |

A trusted proxy that did not name the client in a way the feature can rely on yields `unknown`, with one WARNING naming the setting; any other peer is taken as is and every forwarded header is ignored. `X-Forwarded-Host` is never read. A junk device token (bad signature or unparseable) counts toward the invalid-key ban against this resolver's address, except an `unknown` one such as an untrusted Docker gateway, which would ban every client at once; an expired genuine token is not counted. See [62 Device Sign-in and Chart Sync](../62-device-sign-in-and-chart-sync/README.md).

## Stored Security State

`database/traffic_db.py` stores three IP-related domains in `logs.db`:

| Table | Purpose |
|---|---|
| `ip_bans` | Active temporary or permanent bans, reason, count, creator |
| `error_404_tracker` | Per-IP 404 count and up to 50 distinct attempted paths in a 24-hour window |
| `invalid_api_key_tracker` | Per-IP invalid-key count and up to 20 key hashes in a 24-hour window; junk device tokens are counted here too |

Raw API keys are not stored by the invalid-key tracker.

Ban lookups use a short TTL cache. Manual ban/unban and automatic changes invalidate the affected cache entry.

## Automatic Bans

Automatic bans are controlled by the persisted Security settings, not environment variables. Current defaults are:

| Setting | Default |
|---|---:|
| Automatic banning | Off |
| 404 threshold in 24 hours | 100 |
| 404 ban duration | 0 hours (permanent) |
| Invalid API-key threshold in 24 hours | 100 |
| Invalid API-key ban duration | 0 hours (permanent) |
| Repeat-offender limit | 2 bans |

The authenticated Security dashboard can change thresholds from 1 to 10,000, durations from 0 to 8,760 hours, and repeat limit from 1 to 10. A duration of zero means permanent.

When automatic banning is enabled and a tracker reaches its threshold, localhost addresses are never banned. The tracker resets after its 24-hour window. Existing ban records increment `ban_count`; reaching the configured repeat limit makes the ban permanent. Durations are not automatically doubled.

## Dashboard And Routes

The React Security page is `/logs/security`. Session-authenticated routes are registered under `/security`:

| Route | Purpose |
|---|---|
| `POST /security/ban` | Ban one validated IPv4/IPv6 address |
| `POST /security/unban` | Remove one ban |
| `POST /security/ban-host` | Resolve recent traffic for a validated host and ban matching IPs |
| `POST /security/clear-404` | Clear one 404 tracker |
| `GET /security/api/data` | Read ban/tracker/settings data |
| `GET /security/stats` | Read security totals |
| `POST /security/settings` | Update automatic-ban settings |
| `GET /security/api/login-activity` | Read login audit data |
| `POST /security/api/login-activity/clear` | Clear login audit data |
| `GET /security/api/active-sessions` | Read active application sessions |

There is no CIDR whitelist feature in the current middleware. Rate limiting and IP bans are separate controls.

## Key Files

| File | Responsibility |
|---|---|
| `utils/security_middleware.py` | Pre-Flask ban enforcement |
| `utils/ip_helper.py` | Trusted client-IP resolution |
| `utils/device_auth/client_ip.py` | Client address and network class for device sign-in |
| `database/traffic_db.py` | Ban and attempt persistence |
| `database/settings_db.py` | Persisted thresholds and defaults |
| `blueprints/security.py` | Authenticated controls and data routes |
| `frontend/src/pages/monitoring/SecurityDashboard.tsx` | Current dashboard |
