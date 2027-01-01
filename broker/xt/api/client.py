"""HTTP client for XT.com Spot v4: signed private calls and public reads."""

import json
from typing import Any

from broker.xt.api.baseurl import _query_string, get_url, sign_request
from utils.httpx_client import get_httpx_client
from utils.logging import get_logger

logger = get_logger(__name__)


class XTError(Exception):
    """The broker refused a request or returned something unusable."""

    def __init__(self, message: str, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


def error_message(data: Any, status_code: int | None = None, text: str = "") -> str:
    if isinstance(data, dict):
        for key in ("mc", "message", "error", "msg", "ma"):
            value = data.get(key)
            if value:
                if isinstance(value, list):
                    return " ".join(str(v) for v in value)
                return str(value)
        result = data.get("result")
        if isinstance(result, dict):
            for key in ("message", "error", "msg"):
                value = result.get(key)
                if value:
                    return str(value)
    if text:
        return text[:200]
    return f"HTTP {status_code}" if status_code else "Unknown XT.com error"


def _parse(response: Any) -> tuple[Any, str]:
    text = response.text or ""
    if not text.strip():
        return None, text
    try:
        return response.json(), text
    except ValueError:
        return None, text


def private_request(  # noqa: PLR0913 - XT signing needs method/path/key/secret plus request options
    method: str,
    path: str,
    api_key: str,
    api_secret: str,
    *,
    params: dict[str, Any] | None = None,
    body: dict[str, Any] | None = None,
    timeout: float = 30.0,
) -> tuple[int, Any, str]:
    """Signed call. Returns (status_code, parsed_json_or_None, raw_text)."""
    query = _query_string(params)
    url = get_url(path)
    full_url = f"{url}?{query}" if query else url
    body_text = json.dumps(body) if body is not None else None
    headers = sign_request(path, method, api_key, api_secret, params=params, body=body, body_text=body_text)
    headers["Accept"] = "application/json"
    headers["Content-Type"] = "application/json"

    client = get_httpx_client()
    m = method.upper()
    if m == "GET":
        response = client.get(full_url, headers=headers, timeout=timeout)
    elif m == "POST":
        response = client.post(full_url, headers=headers, content=body_text, timeout=timeout)
    elif m == "DELETE":
        response = client.request(
            "DELETE", full_url, headers=headers, content=body_text, timeout=timeout
        )
    else:
        response = client.request(
            m, full_url, headers=headers, content=body_text, timeout=timeout
        )

    data, text = _parse(response)
    if response.status_code != 200:
        logger.error(
            f"XT {m} {path} -> HTTP {response.status_code}: {error_message(data, response.status_code, text)}"
        )
    return response.status_code, data, text


def public_get(
    path: str, params: dict[str, Any] | None = None, timeout: float = 20.0
) -> tuple[int, Any, str]:
    """Unsigned GET. Returns (status_code, parsed_json_or_None, raw_text)."""
    query = _query_string(params)
    url = get_url(path)
    full_url = f"{url}?{query}" if query else url
    headers = {"Accept": "application/json"}
    response = get_httpx_client().get(full_url, headers=headers, timeout=timeout)
    data, text = _parse(response)
    if response.status_code != 200:
        logger.error(
            f"XT GET {path} -> HTTP {response.status_code}: {error_message(data, response.status_code, text)}"
        )
    return response.status_code, data, text
