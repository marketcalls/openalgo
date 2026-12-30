# 21 - Admin Section

## Overview

The Admin section provides system configuration and management capabilities including freeze quantity management, market holidays, market timings, diagnostics, Remote MCP, device sign-in for the mobile and TV apps, and security monitoring.

## Architecture Diagram

```
┌──────────────────────────────────────────────────────────────────────────────┐
│                          Admin Section Architecture                           │
└──────────────────────────────────────────────────────────────────────────────┘

┌─────────────────────────────────────────────────────────────────────────────┐
│                              Admin Dashboard                                 │
│                              /admin                                          │
│                                                                              │
│  ┌─────────────────┐  ┌─────────────────┐  ┌─────────────────┐             │
│  │  Freeze Qty     │  │   Holidays      │  │  Market Timings │             │
│  │  Management     │  │   Calendar      │  │  Configuration  │             │
│  │  /admin/freeze  │  │  /admin/holidays│  │  /admin/timings │             │
│  └────────┬────────┘  └────────┬────────┘  └────────┬────────┘             │
│           │                    │                    │                       │
│           └────────────────────┼────────────────────┘                       │
│                                │                                             │
│                                ▼                                             │
│  ┌─────────────────────────────────────────────────────────────────────┐   │
│  │                     Admin API Endpoints                              │   │
│  │                     /admin/api/*                                     │   │
│  └─────────────────────────────────────────────────────────────────────┘   │
└─────────────────────────────────────────────────────────────────────────────┘

┌─────────────────────────────────────────────────────────────────────────────┐
│                          Monitoring Dashboards                               │
│                                                                              │
│  ┌─────────────────┐  ┌─────────────────┐  ┌─────────────────┐             │
│  │    Security     │  │    Traffic      │  │    Latency      │             │
│  │   Dashboard     │  │   Dashboard     │  │   Dashboard     │             │
│  │ /logs/security  │  │  /logs/traffic  │  │  /logs/latency  │             │
│  │                 │  │                 │  │                 │             │
│  │  - IP bans      │  │  - HTTP logs    │  │  - Order RTT    │             │
│  │  - 404 tracking │  │  - Request/sec  │  │  - Percentiles  │             │
│  │  - API abuse    │  │  - Error rates  │  │  - SLA metrics  │             │
│  └─────────────────┘  └─────────────────┘  └─────────────────┘             │
└─────────────────────────────────────────────────────────────────────────────┘
```

## Freeze Quantity Management

### Purpose
Manage F&O freeze quantity limits for automatic order splitting.

### API Endpoints

| Method | Endpoint | Description |
|--------|----------|-------------|
| GET | `/admin/api/freeze` | List all freeze quantities |
| POST | `/admin/api/freeze` | Add new entry |
| PUT | `/admin/api/freeze/<id>` | Update entry |
| DELETE | `/admin/api/freeze/<id>` | Delete entry |
| POST | `/admin/api/freeze/upload` | Bulk CSV upload |

### Database Schema

```
┌────────────────────────────────────────────────────┐
│                 qty_freeze table                    │
├──────────────┬──────────────┬──────────────────────┤
│ Column       │ Type         │ Description          │
├──────────────┼──────────────┼──────────────────────┤
│ id           │ INTEGER PK   │ Auto-increment       │
│ exchange     │ VARCHAR(10)  │ NFO, BFO, CDS, MCX   │
│ symbol       │ VARCHAR(50)  │ Trading symbol       │
│ freeze_qty   │ INTEGER      │ Max order quantity   │
└──────────────┴──────────────┴──────────────────────┘
```

### Example Request

```json
// POST /admin/api/freeze
{
    "exchange": "NFO",
    "symbol": "NIFTY",
    "freeze_qty": 1800
}
```

A second table, `qty_freeze_shipped`, holds the limit OpenAlgo last gave this
install for each underlying. An upgrade changes a limit only while it is still that
one, so a limit set or deleted here stays as it is.

### Common Freeze Quantities

NSE revises its limits every month. The NFO ones here are in force since
1 December 2026.

| Symbol | Exchange | Freeze Qty |
|--------|----------|------------|
| NIFTY | NFO | 1800 |
| BANKNIFTY | NFO | 600 |
| FINNIFTY | NFO | 1200 |
| SENSEX | BFO | 1000 |

## Market Holidays Management

### Purpose
Maintain trading holidays calendar for all exchanges.

### API Endpoints

| Method | Endpoint | Description |
|--------|----------|-------------|
| GET | `/admin/api/holidays?year=2024` | Get holidays for year |
| POST | `/admin/api/holidays` | Add new holiday |
| DELETE | `/admin/api/holidays/<id>` | Delete holiday |

### Database Schema

```
┌────────────────────────────────────────────────────┐
│               market_holidays table                 │
├──────────────────┬──────────────┬──────────────────┤
│ Column           │ Type         │ Description      │
├──────────────────┼──────────────┼──────────────────┤
│ id               │ INTEGER PK   │ Auto-increment   │
│ holiday_date     │ DATE         │ Holiday date     │
│ description      │ VARCHAR(255) │ Holiday name     │
│ holiday_type     │ VARCHAR(50)  │ Type of holiday  │
│ year             │ INTEGER      │ Year             │
└──────────────────┴──────────────┴──────────────────┘

┌────────────────────────────────────────────────────┐
│           market_holiday_exchanges table            │
├──────────────────┬──────────────┬──────────────────┤
│ Column           │ Type         │ Description      │
├──────────────────┼──────────────┼──────────────────┤
│ holiday_id       │ INTEGER FK   │ Holiday reference│
│ exchange_code    │ VARCHAR(10)  │ Exchange code    │
│ is_open          │ BOOLEAN      │ Exchange open?   │
└──────────────────┴──────────────┴──────────────────┘
```

### Holiday Types

| Type | Description |
|------|-------------|
| TRADING_HOLIDAY | Full market closure |
| SETTLEMENT_HOLIDAY | Settlement closed |
| SPECIAL_SESSION | Muhurat trading |

### Supported Exchanges

- NSE (National Stock Exchange)
- BSE (Bombay Stock Exchange)
- NFO (NSE F&O)
- BFO (BSE F&O)
- MCX (Multi Commodity Exchange)
- CDS (Currency Derivatives)
- BCD (BSE Currency Derivatives)

### Example Request

```json
// POST /admin/api/holidays
{
    "holiday_date": "2024-01-26",
    "description": "Republic Day",
    "holiday_type": "TRADING_HOLIDAY",
    "exchanges": ["NSE", "BSE", "NFO", "BFO", "MCX", "CDS"]
}
```

## Market Timings Configuration

### Purpose
Configure trading session timings for each exchange.

### API Endpoints

| Method | Endpoint | Description |
|--------|----------|-------------|
| GET | `/admin/api/timings` | Get all timings |
| PUT | `/admin/api/timings/<exchange>` | Update timing |
| POST | `/admin/api/timings/check` | Check for date |

### Default Timings

| Exchange | Market Open | Market Close |
|----------|-------------|--------------|
| NSE | 09:15 | 15:30 |
| BSE | 09:15 | 15:30 |
| NFO | 09:15 | 15:45 |
| BFO | 09:15 | 15:45 |
| CDS | 09:00 | 17:00 |
| BCD | 09:00 | 17:00 |
| MCX | 09:00 | 23:55 |

### Example Request

```json
// PUT /admin/api/timings/NSE
{
    "start_time": "09:15",
    "end_time": "15:30"
}
```

## System Settings

### Analyzer Mode Toggle

```
GET  /settings/analyze-mode          → Get current mode
POST /settings/analyze-mode/live     → Switch to live
POST /settings/analyze-mode/analyze  → Switch to analyzer
```

### Settings Schema

```
┌────────────────────────────────────────────────────┐
│                  settings table                     │
├────────────────────┬──────────┬────────────────────┤
│ Column             │ Type     │ Description        │
├────────────────────┼──────────┼────────────────────┤
│ id                 │ INT PK   │ Single row (id=1)  │
│ analyze_mode       │ BOOLEAN  │ Live/Analyzer mode │
│ smtp_server        │ VARCHAR  │ SMTP server        │
│ smtp_port          │ INTEGER  │ SMTP port          │
│ smtp_password_enc  │ TEXT     │ Encrypted password │
│ security_404_threshold    │ INT │ 404 ban limit   │
│ security_api_threshold    │ INT │ API ban limit   │
│ security_ban_duration     │ INT │ Ban hours       │
└────────────────────┴──────────┴────────────────────┘
```

## Device Sign-in

### Purpose
Turn sign-in with a code for the OpenAlgo mobile and TV apps on or off, allow or stop devices trading, and set who may tell OpenAlgo a device's real address. React page: `/admin/device-sign-in` (`frontend/src/pages/admin/DeviceSignIn.tsx`).

### API Endpoints

| Method | Endpoint | Description |
|--------|----------|-------------|
| GET | `/admin/api/device-sign-in` | The stored settings, the defaults, and the state: on and ready, `turned_off`, or not ready and why (`pepper_ok`, `preparation_failed`), the number of signed-in devices, and an untrusted Docker gateway |
| PUT | `/admin/api/device-sign-in` | Save any of `enabled`, `write_enabled`, `trusted_proxies`, `client_ip_header`; CSRF-checked |

The values are stored in the one-row `device_auth_settings` table in `openalgo.db`, never in `.env`, and apply at once, in this process and in the WebSocket proxy: nothing needs a restart. Defaults: `enabled` false (off on a fresh install and after an upgrade), `write_enabled` true, `trusted_proxies` `local`, `client_ip_header` `X-Real-IP`. A value the page cannot accept is refused with 400 and the `field` it concerns. Turning device sign-in on first prepares it (signing key, retention, Docker gateway check) and refuses the save when that fails or `API_KEY_PEPPER` is shorter than 32 characters. Turning it off closes every device's live feed and signs nobody out. Every change is written to `log/device_auth.jsonl` as `settings.changed`, with a WARNING line for Diagnostics. See [62 Device Sign-in and Chart Sync](../62-device-sign-in-and-chart-sync/README.md).

## Security Dashboard

### Access
```
/logs/security
```

### Features

```
┌─────────────────────────────────────────────────────────────────┐
│                    Security Dashboard                            │
│                                                                  │
│  ┌───────────────────────────────────────────────────────────┐  │
│  │  IP Bans                                                   │  │
│  │                                                            │  │
│  │  IP Address      │ Reason        │ Expires     │ Actions  │  │
│  │  192.168.1.100   │ 404 abuse     │ 24h         │ Unban    │  │
│  │  10.0.0.50       │ API brute     │ Permanent   │ Unban    │  │
│  └───────────────────────────────────────────────────────────┘  │
│                                                                  │
│  ┌───────────────────────────────────────────────────────────┐  │
│  │  Security Thresholds                                       │  │
│  │                                                            │  │
│  │  Automatic bans: Off by default                            │  │
│  │  404 Errors: 100/day → 0h (permanent) when enabled        │  │
│  │  API Abuse:  100/day → 0h (permanent) when enabled        │  │
│  │  Repeat Offender: 2 bans → Permanent                       │  │
│  └───────────────────────────────────────────────────────────┘  │
└─────────────────────────────────────────────────────────────────┘
```

### Security Tables

#### ip_bans
Stores banned IP addresses with expiry.

#### error_404_tracker
Tracks 404 errors per IP. The persisted default threshold is 100 per 24 hours.

#### invalid_api_key_tracker
Tracks invalid API attempts per IP. The persisted default threshold is 100 per 24 hours.

## Traffic Dashboard

### Access
```
/logs/traffic
```

### Features

- HTTP request logging
- Request/response metrics
- Error rate monitoring
- API endpoint statistics

## Latency Dashboard

### Access
```
/logs/latency
```

### Features

- Order execution latency
- Round-trip time (RTT)
- Percentile metrics (P50, P90, P95, P99)
- SLA compliance tracking

### SLA Thresholds

| Metric | Target |
|--------|--------|
| P50 | < 100ms |
| P90 | < 150ms |
| P99 | < 200ms |

## Access Control

### Session Validation

```python
@admin_bp.route('/api/freeze')
@check_session_validity
def get_freeze_quantities():
    # Only authenticated users can access
    pass
```

### Rate Limiting

| Endpoint | Limit |
|----------|-------|
| Default API | 50/second |
| CSV Upload | 10/minute |
| `GET /admin/api/device-sign-in` | `API_RATE_LIMIT` |
| `PUT /admin/api/device-sign-in` | 30/minute |

## React Components

### File Structure

```
frontend/src/pages/admin/
├── AdminIndex.tsx      # Main dashboard
├── DeviceSignIn.tsx    # Device sign-in switch, trading, trusted proxies
├── FreezeQty.tsx       # Freeze quantity UI
├── Holidays.tsx        # Holiday calendar
└── MarketTimings.tsx   # Market timings
```

### API Client

```typescript
// frontend/src/api/admin.ts

export const adminApi = {
  getFreezeQuantities: () => api.get('/admin/api/freeze'),
  addFreezeQty: (data) => api.post('/admin/api/freeze', data),
  updateFreezeQty: (id, data) => api.put(`/admin/api/freeze/${id}`, data),
  deleteFreezeQty: (id) => api.delete(`/admin/api/freeze/${id}`),
  uploadFreezeCSV: (file) => api.post('/admin/api/freeze/upload', file),

  getHolidays: (year) => api.get(`/admin/api/holidays?year=${year}`),
  addHoliday: (data) => api.post('/admin/api/holidays', data),
  deleteHoliday: (id) => api.delete(`/admin/api/holidays/${id}`),

  getTimings: () => api.get('/admin/api/timings'),
  updateTiming: (exchange, data) => api.put(`/admin/api/timings/${exchange}`, data),

  getDeviceSignIn: () => api.get('/admin/api/device-sign-in'),
  updateDeviceSignIn: (payload) => api.put('/admin/api/device-sign-in', payload)
};
```

## System Permissions

### Endpoint
```
GET /api/system
```

### Checks

| Path | Required Permission |
|------|---------------------|
| .env | 0o600 (rw-------) |
| encryption_keys/ | 0o700 (rwx------) |
| db/*.db | 0o600 (rw-------) |
| logs/ | 0o755 (rwxr-xr-x) |

## Key Files Reference

| File | Purpose |
|------|---------|
| `blueprints/admin.py` | Admin routes |
| `database/qty_freeze_db.py` | Freeze quantities |
| `database/market_calendar_db.py` | Holidays/timings |
| `database/settings_db.py` | Settings table |
| `database/device_auth_db.py` | `device_auth_settings` and the device sign-in tables |
| `utils/device_auth/settings.py` | Reading and saving the device sign-in settings |
| `database/traffic_db.py` | Security tables |
| `utils/security_middleware.py` | Request-time IP enforcement |
| `frontend/src/pages/admin/` | React components |
| `frontend/src/api/admin.ts` | API client |
