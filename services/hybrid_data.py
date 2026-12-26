"""Read-only market data bridge between two isolated OpenAlgo installations."""

import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    import pandas as pd

import httpx
from flask import Response, after_this_request, has_request_context, request

_HEADER = "X-OpenAlgo-Data-Broker"
_SETTINGS = (
    "MARKET_DATA_BROKER",
    "MARKET_DATA_HTTP_PORT",
    "MARKET_DATA_WS_PORT",
    "MARKET_DATA_KEY_FILE",
)


def enabled() -> bool:
    # An incomplete setting must not silently switch feeds.
    return any(os.getenv(name) for name in _SETTINGS)


@dataclass(frozen=True)
class Provider:
    broker: str
    http_port: int
    ws_port: int
    key: str = field(repr=False)


def provider() -> Provider:
    try:
        broker, http, ws, filename = (os.environ[name].strip() for name in _SETTINGS)
        ports = {int(http), int(ws)}
        local = {int(os.getenv("FLASK_PORT", "5000")), int(os.getenv("WEBSOCKET_PORT", "8765"))}
        if (
            not re.fullmatch(r"[a-z0-9_]+", broker)
            or len(ports) != 2
            or ports & local
            or min(ports) < 1
            or max(ports) > 65535
            or not Path(filename).is_absolute()
        ):
            raise ValueError
        key = Path(filename).read_text(encoding="utf-8").strip()
        if not key or len(key) > 256 or any(c.isspace() for c in key):
            raise ValueError
        return Provider(broker, int(http), int(ws), key)
    except (KeyError, ValueError, OSError):
        raise ValueError("Invalid market data provider configuration") from None


def module_path(broker: str) -> str | None:
    """Pin the authenticated provider, and reject forwarding loops before dispatch."""
    expected = request.headers.get(_HEADER) if has_request_context() else None
    if expected is not None:
        if expected != broker or enabled():
            return None

        @after_this_request
        def confirm_provider(response: Response) -> Response:
            response.headers[_HEADER] = broker
            return response

    return __name__ if enabled() else f"broker.{broker}.api.data"


class BrokerData:
    """Match the plugin API without retaining or forwarding execution credentials."""

    def __init__(self, auth_token: str) -> None:
        self.feed = provider()

    def _fetch(self, endpoint: str, **params: Any) -> Any:
        if endpoint not in {"quotes", "depth", "multiquotes", "history", "intervals"}:
            raise ValueError("Unsupported data endpoint")
        try:
            response = httpx.post(
                f"http://127.0.0.1:{self.feed.http_port}/api/v1/{endpoint}",
                json={**params, "apikey": self.feed.key},
                headers={_HEADER: self.feed.broker},
                trust_env=False,
                follow_redirects=False,
                timeout=30 if endpoint == "history" else 8,
            )
            response.raise_for_status()
            if response.headers.get(_HEADER) != self.feed.broker:
                raise ValueError
            payload = response.json()
            if payload["status"] != "success":
                raise ValueError
            result = payload["results" if endpoint == "multiquotes" else "data"]
            expected = list if endpoint in {"history", "multiquotes"} else dict
            if not isinstance(result, expected):
                raise ValueError
            return result
        except (httpx.HTTPError, ValueError, KeyError, TypeError):
            raise RuntimeError("Market data provider unavailable or broker mismatch") from None

    def get_quotes(self, symbol: str, exchange: str) -> dict:
        return self._fetch("quotes", symbol=symbol, exchange=exchange)

    def get_depth(self, symbol: str, exchange: str) -> dict:
        return self._fetch("depth", symbol=symbol, exchange=exchange)

    def get_multiquotes(self, symbols: list[dict]) -> list[dict]:
        return self._fetch("multiquotes", symbols=symbols)

    def get_history(
        self, symbol: str, exchange: str, interval: str, start_date: str, end_date: str
    ) -> "pd.DataFrame":
        import pandas as pd

        return pd.DataFrame(
            self._fetch(
                "history",
                symbol=symbol,
                exchange=exchange,
                interval=interval,
                start_date=start_date,
                end_date=end_date,
            )
        )

    @property
    def timeframe_map(self) -> dict[str, None]:
        return dict.fromkeys(
            interval for group in self._fetch("intervals").values() for interval in group
        )
