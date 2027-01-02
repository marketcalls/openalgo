# 36 - Rate Limiting Guide

## Overview

OpenAlgo uses Flask-Limiter with a moving-window strategy to protect endpoints from abuse. Different rate limits apply to different endpoint categories based on their sensitivity and resource usage.

## Architecture Diagram

```
┌──────────────────────────────────────────────────────────────────────────────┐
│                        Rate Limiting Architecture                            │
└──────────────────────────────────────────────────────────────────────────────┘

                           Incoming Request
                                  │
                                  ▼
┌──────────────────────────────────────────────────────────────────────────────┐
│                         Flask-Limiter                                         │
│                                                                               │
│  ┌─────────────────────────────────────────────────────────────────────────┐ │
│  │                      Configuration                                       │ │
│  │  key_func = rate_limit_address   (Rate limit by visitor)                │ │
│  │  storage_uri = "memory://"       (In-memory storage)                    │ │
│  │  strategy = "moving-window"      (Sliding window algorithm)             │ │
│  └─────────────────────────────────────────────────────────────────────────┘ │
└──────────────────────────────────────────────────────────────────────────────┘
                                  │
                                  ▼
┌──────────────────────────────────────────────────────────────────────────────┐
│                    Endpoint Category Detection                               │
│                                                                               │
│  ┌─────────────┐ ┌─────────────┐ ┌─────────────┐ ┌─────────────┐           │
│  │   Login     │ │   API       │ │   Order     │ │  Webhook    │           │
│  │ Endpoints   │ │ Endpoints   │ │ Endpoints   │ │ Endpoints   │           │
│  └──────┬──────┘ └──────┬──────┘ └──────┬──────┘ └──────┬──────┘           │
│         │               │               │               │                   │
│         ▼               ▼               ▼               ▼                   │
│  ┌─────────────┐ ┌─────────────┐ ┌─────────────┐ ┌─────────────┐           │
│  │ 5/min       │ │ 50/sec      │ │ 10/sec      │ │ 100/min     │           │
│  │ 25/hour     │ │             │ │             │ │             │           │
│  └─────────────┘ └─────────────┘ └─────────────┘ └─────────────┘           │
└──────────────────────────────────────────────────────────────────────────────┘
                                  │
                    ┌─────────────┴─────────────┐
                    │                           │
              Under Limit                  Over Limit
                    │                           │
                    ▼                           ▼
           ┌───────────────┐          ┌───────────────┐
           │   Process     │          │   429 Error   │
           │   Request     │          │ Too Many Reqs │
           └───────────────┘          └───────────────┘
```

## Rate Limit Categories

### Environment Variables

```bash
# Login endpoints (authentication security)
LOGIN_RATE_LIMIT_MIN=5 per minute
LOGIN_RATE_LIMIT_HOUR=25 per hour

# General API endpoints (data queries)
API_RATE_LIMIT=50 per second

# Order endpoints (trading operations)
ORDER_RATE_LIMIT=10 per second

# Smart order endpoints (AI/automated trading)
SMART_ORDER_RATE_LIMIT=10 per second

# Webhook endpoints (external integrations)
WEBHOOK_RATE_LIMIT=100 per minute

# Strategy endpoints
STRATEGY_RATE_LIMIT=200 per minute
```

### Limit Breakdown

| Category | Rate Limit | Endpoints | Purpose |
|----------|------------|-----------|---------|
| **Login** | 5/min, 25/hr | `/auth/login`, `/auth/reset-password` | Prevent brute force |
| **API** | 50/sec | `/api/v1/quotes`, `/api/v1/positionbook`, etc. | General data access |
| **Order** | 10/sec | `/api/v1/placeorder`, `/api/v1/modifyorder`, `/api/v1/cancelorder` | Trading rate control |
| **Smart Order** | 10/sec | `/api/v1/placesmartorder` | Automated order rate control |
| **Webhook** | 100/min | `/chartink/webhook` | External integrations |
| **Strategy** | 200/min | Chartink strategy CRUD operations | Strategy management |

## Implementation

### Limiter Initialization

**Location:** `limiter.py`

```python
from flask_limiter import Limiter

from utils.ip_helper import rate_limit_address

limiter = Limiter(
    key_func=rate_limit_address,  # By visitor. Behind a proxy: TRUST_PROXY_HEADERS
    storage_uri="memory://",       # In-memory storage
    strategy="moving-window"       # Sliding window algorithm
)
```

### Applying Rate Limits

**Login Endpoint Example:**

```python
# blueprints/auth.py
from limiter import limiter

LOGIN_RATE_LIMIT_MIN = os.getenv('LOGIN_RATE_LIMIT_MIN', '5 per minute')
LOGIN_RATE_LIMIT_HOUR = os.getenv('LOGIN_RATE_LIMIT_HOUR', '25 per hour')

@auth_bp.route('/login', methods=['GET', 'POST'])
@limiter.limit(LOGIN_RATE_LIMIT_MIN)
@limiter.limit(LOGIN_RATE_LIMIT_HOUR)
def login():
    # Multiple limits can stack (both must pass)
    ...
```

**Order Endpoint Example:**

```python
# restx_api/place_order.py
from limiter import limiter

ORDER_RATE_LIMIT = os.getenv('ORDER_RATE_LIMIT', '10 per second')

@api.route('/', strict_slashes=False)
class PlaceOrder(Resource):
    @limiter.limit(ORDER_RATE_LIMIT)
    def post(self):
        """Place an order with the broker"""
        ...
```

**API Endpoint Example:**

```python
# restx_api/quotes.py
from limiter import limiter

API_RATE_LIMIT = os.getenv('API_RATE_LIMIT', '50 per second')

@api.route('/', strict_slashes=False)
class Quotes(Resource):
    @limiter.limit(API_RATE_LIMIT)
    def post(self):
        """Get real-time quotes"""
        ...
```

## Rate Limit Format

```
<number> per <timeunit>
```

### Valid Timeunits

| Timeunit | Alias |
|----------|-------|
| `second` | `s` |
| `minute` | `m` |
| `hour` | `h` |
| `day` | `d` |

### Examples

```bash
# Valid formats
5 per minute
10 per second
100 per hour
1000 per day

# Invalid formats (will fail validation)
5/minute        # Wrong separator
5 per minutes   # Wrong timeunit
five per minute # Must be number
```

## Error Handling

### 429 Response Handler

**Location:** `app.py`

```python
@app.errorhandler(429)
def rate_limit_exceeded(e):
    """Custom handler for 429 Too Many Requests"""
    from flask import redirect, request

    from utils.ip_helper import get_real_ip

    # Log rate limit hit
    logger.warning(f"Rate limit exceeded for {get_real_ip()}: {request.path}")

    # For API requests, return JSON response
    if request.path.startswith('/api/'):
        return {
            'status': 'error',
            'message': 'Rate limit exceeded. Please slow down your requests.',
            'retry_after': 60
        }, 429

    # For web requests, redirect to React rate-limited page
    return redirect('/rate-limited')
```

### Client-Side Handling

```python
# Python client example
import requests
import time

def place_order_with_retry(order_data, max_retries=3):
    # The API key goes in the JSON body. An Authorization: Bearer header is
    # read only from a signed-in device, never as an API key.
    body = {**order_data, 'apikey': api_key}
    for attempt in range(max_retries):
        response = requests.post(
            'http://localhost:5000/api/v1/placeorder',
            json=body,
        )

        if response.status_code == 429:
            retry_after = response.json().get('retry_after', 60)
            print(f"Rate limited. Waiting {retry_after}s...")
            time.sleep(retry_after)
            continue

        return response

    raise Exception("Max retries exceeded")
```

## Endpoint Limits Map

### REST API Endpoints

| Endpoint | Rate Limit Variable | Default |
|----------|---------------------|---------|
| `/api/v1/placeorder` | ORDER_RATE_LIMIT | 10/sec |
| `/api/v1/modifyorder` | ORDER_RATE_LIMIT | 10/sec |
| `/api/v1/cancelorder` | ORDER_RATE_LIMIT | 10/sec |
| `/api/v1/cancelallorder` | API_RATE_LIMIT | 50/sec |
| `/api/v1/placesmartorder` | SMART_ORDER_RATE_LIMIT | 10/sec |
| `/api/v1/quotes` | API_RATE_LIMIT | 50/sec |
| `/api/v1/multiquotes` | API_RATE_LIMIT | 50/sec |
| `/api/v1/positionbook` | API_RATE_LIMIT | 50/sec |
| `/api/v1/orderbook` | API_RATE_LIMIT | 50/sec |
| `/api/v1/tradebook` | API_RATE_LIMIT | 50/sec |
| `/api/v1/holdings` | API_RATE_LIMIT | 50/sec |
| `/api/v1/funds` | API_RATE_LIMIT | 50/sec |
| `/api/v1/history` | API_RATE_LIMIT | 50/sec |
| `/api/v1/depth` | API_RATE_LIMIT | 50/sec |
| `/api/v1/ping` | API_RATE_LIMIT | 50/sec |
| `/api/v1/intervals` | API_RATE_LIMIT | 50/sec |
| `/api/v1/optionsmultiorder` | ORDER_RATE_LIMIT | 10/sec |

### Authentication Endpoints

| Endpoint | Rate Limit Variable | Default |
|----------|---------------------|---------|
| `/auth/login` | LOGIN_RATE_LIMIT_MIN + HOUR | 5/min, 25/hr |
| `/auth/reset-password` | LOGIN_RATE_LIMIT_HOUR | 25/hr |
| `/<broker>/callback` | LOGIN_RATE_LIMIT_MIN + HOUR | 5/min, 25/hr |

### Webhook Endpoints

| Endpoint | Rate Limit Variable | Default |
|----------|---------------------|---------|
| `/chartink/webhook` | WEBHOOK_RATE_LIMIT | 100/min |
| `/chartink` CRUD routes | STRATEGY_RATE_LIMIT | 200/min |
| `/flow/trigger/*` | WEBHOOK_RATE_LIMIT | 100/min |


### Device Sign-in And Chart Sync Endpoints

These limits are fixed in code, not environment variables. They do not key on `rate_limit_address`, which names the proxy's address when it cannot tell who the client is: they use the device sign-in client-address resolver, a digest of the device code or refresh token, the signed-in user, or the device grant.

| Endpoint | Key | Limit |
|----------|-----|-------|
| `GET /.well-known/openalgo-device` | Client address | 30/min |
| `POST /oauth/device/code` | Client address; whole install | 10/min and 30/hr per address; 120/hr per install |
| `POST /oauth/device/token`, device-code grant | Device-code digest; client address | 20/min; 120/min per address |
| `POST /oauth/device/token`, refresh grant | Refresh-token digest | 10/min |
| `POST /oauth/device/revoke` | Client address | 20/min |
| `POST /devices/api/request/lookup` | Session user | 10/min, 50/hr |
| `POST /devices/api/confirm-password` | Session user | 5/min |
| `POST /devices/api/request/approve`, `deny` | Session user | 10/min |
| `/devices/api/list`, sign-out routes | Session user | 30/min |
| `GET /chart-sync/api/state` | Device grant, or session user | 60/min |
| `PUT /chart-sync/api/state` (the web's save) | Session user | 60/min |
| `GET /chart-sync/api/modules/<sha256>` | Device grant, or session user | 300/min |
| `GET /chart-sync/api/instrument` | Device grant | 120/min |
| `GET /chart-sync/api/summary` | Session user | 30/min |

A signed-in device's `/api/v1` calls keep each endpoint's own limit. The refresh grant has no address or install-wide limit, so anonymous traffic can never cause a 429 for a valid refresh. See [62 Device Sign-in and Chart Sync](../62-device-sign-in-and-chart-sync/README.md).
## Moving Window Strategy

```
┌─────────────────────────────────────────────────────────────────┐
│                    Moving Window Strategy                        │
└─────────────────────────────────────────────────────────────────┘

Time →  |-------- 1 minute window --------|
        ↓                                  ↓
        [==============================]
                                       ↑
                                   Current time

As time advances, the window slides:
        |-------- 1 minute window --------|
                 ↓                         ↓
             [==============================]

Old requests fall out, new ones enter.
More accurate than fixed-window approach.
```

### Algorithm Benefits

| Aspect | Moving Window | Fixed Window |
|--------|---------------|--------------|
| Accuracy | Higher | Lower |
| Burst protection | Better | Prone to bursts at boundaries |
| Memory | Slightly higher | Lower |
| Implementation | More complex | Simpler |

## Configuration Validation

**Location:** `utils/env_check.py`

```python
import re

rate_limit_vars = [
    'LOGIN_RATE_LIMIT_MIN',
    'LOGIN_RATE_LIMIT_HOUR',
    'API_RATE_LIMIT',
    'ORDER_RATE_LIMIT',
    'SMART_ORDER_RATE_LIMIT',
    'WEBHOOK_RATE_LIMIT',
    'STRATEGY_RATE_LIMIT'
]

rate_limit_pattern = re.compile(r'^\d+\s+per\s+(second|minute|hour|day)$')

for var in rate_limit_vars:
    value = os.getenv(var, '')
    if not rate_limit_pattern.match(value):
        print(f"Error: Invalid {var} format.")
        print("Format should be: 'number per timeunit'")
        print("Example: '5 per minute', '10 per second'")
        sys.exit(1)
```

## Tuning Recommendations

### For High-Frequency Trading

```bash
# Increase order limits for HFT
ORDER_RATE_LIMIT=50 per second
SMART_ORDER_RATE_LIMIT=10 per second
API_RATE_LIMIT=200 per second
```

### For Webhook-Heavy Usage

```bash
# Increase webhook limits for multiple signal sources
WEBHOOK_RATE_LIMIT=500 per minute
STRATEGY_RATE_LIMIT=1000 per minute
```

### For Multi-User Deployments

Consider using Redis for distributed rate limiting:

```python
# limiter.py (with Redis)
limiter = Limiter(
    key_func=rate_limit_address,
    storage_uri="redis://localhost:6379",
    strategy="moving-window"
)
```

## Key Files Reference

| File | Purpose |
|------|---------|
| `limiter.py` | Flask-Limiter initialization |
| `utils/env_check.py` | Rate limit validation |
| `restx_api/*.py` | API endpoint rate limits |
| `blueprints/auth.py` | Login rate limits |
| `blueprints/chartink.py` | Webhook and strategy rate limits |
| `app.py` | 429 error handler |
