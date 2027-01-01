import os
from typing import Any

from broker.xt.api.client import private_request
from utils.logging import get_logger

logger = get_logger(__name__)


def _f(value: Any) -> float:
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return 0.0


def get_margin_data(auth_token: str | None) -> dict[str, str]:
    """Fetch XT.com spot/futures balances and return OpenAlgo margin format."""
    api_key = (auth_token or os.getenv("BROKER_API_KEY") or "").strip()
    api_secret = (os.getenv("BROKER_API_SECRET") or "").strip()
    if not api_key or not api_secret:
        raise RuntimeError("XT.com BROKER_API_KEY / BROKER_API_SECRET is not set")

    status, data, _text = private_request("GET", "/v4/balances", api_key, api_secret)
    if status != 200 or not isinstance(data, dict) or data.get("rc") != 0:
        message = ""
        if isinstance(data, dict):
            message = str(data.get("mc") or data.get("error") or data.get("msg") or "")
        detail = message or f"HTTP {status}"
        raise RuntimeError(f"XT.com balances fetch failed: {detail}")

    result = data.get("result") or {}
    assets = result.get("assets") if isinstance(result, dict) else None
    if not isinstance(assets, list):
        # Some accounts may return list directly.
        if isinstance(result, list):
            assets = result
        else:
            raise RuntimeError("XT.com balances fetch failed: unexpected response shape")

    available = 0.0
    frozen = 0.0
    total = 0.0
    # Prefer USDT view for the headline cash figure; fall back to summing all.
    usdt: tuple[float, float, float] | None = None
    for asset in assets:
        if not isinstance(asset, dict):
            continue
        currency = str(asset.get("currency") or "").upper()
        avail = _f(asset.get("availableAmount"))
        frz = _f(asset.get("frozenAmount"))
        tot = _f(asset.get("totalAmount"))
        if currency == "USDT":
            usdt = (avail, frz, tot)
        available += avail
        frozen += frz
        total += tot

    if usdt is not None:
        available, frozen, total = usdt

    # Best-effort futures wallet (USDT-M). Does not block spot balance.
    try:
        f_rows: list[dict[str, Any]] = []
        for endpoint, params in (
            ("/future/user/v1/balance/list", None),
            ("/future/user/v1/compat/balance/list", None),
            ("/future/user/v1/balance/detail", {"coin": "usdt"}),
        ):
            f_status, f_data, _ = private_request(
                "GET",
                endpoint,
                api_key,
                api_secret,
                params=params,
            )
            if f_status == 200 and isinstance(f_data, dict) and f_data.get("returnCode") == 0:
                rows = f_data.get("result") or []
                if isinstance(rows, list):
                    f_rows = [r for r in rows if isinstance(r, dict)]
                elif isinstance(rows, dict):
                    f_rows = [rows]
                if f_rows:
                    break

        for fr in f_rows:
            if not isinstance(fr, dict):
                continue
            coin = str(fr.get("coin") or fr.get("currency") or "USDT").upper()
            if coin != "USDT":
                continue
            f_avail = _f(fr.get("availableBalance") or fr.get("amount") or fr.get("walletBalance"))
            f_frozen = _f(fr.get("openOrderMarginFrozen") or fr.get("isolatedMargin") or fr.get("frozenBalance"))
            f_total = _f(fr.get("totalAmount") or fr.get("walletBalance") or fr.get("marginBalance"))
            # If spot had no USDT row, show futures; otherwise add futures.
            if usdt is None:
                available, frozen, total = f_avail, f_frozen, f_total
            else:
                available += f_avail
                frozen += f_frozen
                total += f_total
            break
    except Exception as e:
        logger.warning(f"XT futures balance fetch skipped: {e}")

    return {
        "availablecash": f"{available:.2f}",
        "collateral": f"{total:.2f}",
        "m2mrealized": "0.00",
        "m2munrealized": "0.00",
        "utiliseddebits": f"{frozen:.2f}",
    }
