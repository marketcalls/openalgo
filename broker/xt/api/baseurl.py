"""XT.com Spot/Futures (v4) API base URLs and request signing.

Signing follows XT v4 (per the official pyxt SDK): HMAC-SHA256 over the sorted
validate headers joined by "&", then "#" + method + "#" + path (+ query/body
segments when present). The signature is uppercase hex.
"""

import hashlib
import hmac
import json
import os
import time
from typing import Any

BASE_URL = os.getenv("XT_BASE_URL", "https://sapi.xt.com")
FUTURES_BASE_URL = os.getenv("XT_FUTURES_BASE_URL", "https://fapi.xt.com")


def get_url(path: str) -> str:
    if not path.startswith("/"):
        path = "/" + path
    if path.startswith("/future/"):
        return FUTURES_BASE_URL + path
    return BASE_URL + path


def _query_string(params: dict[str, Any] | None) -> str:
    if not params:
        return ""
    parts = []
    for key in sorted(params):
        value = params[key]
        if isinstance(value, (dict, list)):
            parts.append(f"{key}={json.dumps(value)}")
        else:
            parts.append(f"{key}={value}")
    return "&".join(parts)


def _body_string(body: dict[str, Any] | None) -> str:
    if body is None:
        return ""
    return json.dumps(body)


def sign_request(
    path: str,
    method: str,
    api_key: str,
    api_secret: str,
    params: dict[str, Any] | None = None,
    body: dict[str, Any] | None = None,
    body_text: str | None = None,
) -> dict[str, str]:
    """Return XT v4 auth headers for a signed request."""
    ts = str(int((time.time() - 1) * 1000))
    headers = {
        "validate-algorithms": "HmacSHA256",
        "validate-appkey": api_key,
        "validate-recvwindow": "60000",
        "validate-timestamp": ts,
    }
    query = _query_string(params)
    if body_text is None:
        body_text = _body_string(body)

    if path.startswith("/future/"):
        # Futures docs: fixed_header is appkey+timestamp only; no method segment.
        # QueryString: fixed_header#endpoint#query_string
        # RequestBody: fixed_header#endpoint#request_body
        x = f"validate-appkey={api_key}&validate-timestamp={ts}"
        payload_part = body_text if body_text else query
        y = f"#{path}"
        if payload_part:
            y = f"{y}#{payload_part}"
        sign = f"{x}{y}"
    else:
        # Spot: pyxt-compatible format (includes algorithms/recvwindow and method).
        x = "&".join(f"{key}={headers[key]}" for key in sorted(headers))
        y = "#" + "#".join(part for part in (method.upper(), path, query, body_text) if part)
        sign = f"{x}{y}"

    digest = hmac.new(api_secret.encode("utf-8"), sign.encode("utf-8"), hashlib.sha256).hexdigest()
    # Futures doc example produces lowercase hex; keep spot uppercase (pyxt-compatible).
    headers["validate-signature"] = digest if path.startswith("/future/") else digest.upper()
    return headers
