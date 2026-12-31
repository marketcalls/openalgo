"""The multi-option Greeks batch keeps the same symbol on two exchanges apart (#1819)."""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from typing import Any

from evals.cache.accounts import patched
from evals.cache.runner import Verdict
from evals.common.context import SuiteContext


@contextmanager
def _quoted(
    option_ltp: Mapping[str, float], spot_ltp: Mapping[str, float], *, echo_exchange: bool
) -> Iterator[None]:
    """Quotes per exchange from a fake broker; ``echo_exchange`` False drops the exchange from batch results."""
    import services.option_greeks_service as greeks
    import services.quotes_service as quotes

    def get_quotes(symbol: str, exchange: str, api_key: Any = None) -> tuple[bool, dict, int]:
        return True, {"status": "success", "data": {"ltp": spot_ltp[exchange]}}, 200

    def get_multiquotes(symbols: list[dict], api_key: Any = None) -> tuple[bool, dict, int]:
        results = []
        for item in symbols:
            result: dict[str, Any] = {
                "symbol": item["symbol"],
                "data": {"ltp": option_ltp[item["exchange"]]},
            }
            if echo_exchange:
                result["exchange"] = item["exchange"]
            results.append(result)
        return True, {"status": "success", "results": results}, 200

    def calculate_greeks(**kwargs: Any) -> tuple[bool, dict, int]:
        return (
            True,
            {
                "status": "success",
                "symbol": kwargs["option_symbol"],
                "exchange": kwargs["exchange"],
                "spot_price": kwargs["spot_price"],
                "option_price": kwargs["option_price"],
            },
            200,
        )

    with patched(
        (quotes, "get_quotes", get_quotes),
        (quotes, "get_multiquotes", get_multiquotes),
        (greeks, "calculate_greeks", calculate_greeks),
        (greeks, "_resolve_forward_price", lambda *args, **kwargs: None),
    ):
        yield


def greeks_batch_keys_carry_exchange(ctx: SuiteContext, case: Mapping[str, Any]) -> Verdict:
    """Each leg is priced from its own exchange's quote, or left unpriced; never from the other's."""
    from services.option_greeks_service import get_multi_option_greeks

    verdict = Verdict()
    symbol = str(case["symbol"])
    option_ltp = {str(key): float(value) for key, value in case["option_ltp"].items()}
    spot_ltp = {str(key): float(value) for key, value in case["spot_ltp"].items()}
    legs = [{"symbol": symbol, "exchange": exchange} for exchange in option_ltp]
    seen: dict[str, list[Any]] = {}
    for echo in (True, False):
        with _quoted(option_ltp, spot_ltp, echo_exchange=echo):
            _ok, response, _status = get_multi_option_greeks(legs, api_key="evals")
        priced = [leg.get("option_price") for leg in response["data"]]
        seen["echoed" if echo else "not echoed"] = priced
        for leg, price in zip(legs, priced, strict=True):
            exchange = leg["exchange"]
            if echo:
                verdict.expect(
                    price == option_ltp[exchange],
                    f"{symbol} on {exchange} was priced {price}, its own quote is "
                    f"{option_ltp[exchange]}",
                )
            else:
                verdict.expect(
                    price in (None, option_ltp[exchange]),
                    f"with no exchange in the batch result, {symbol} on {exchange} took "
                    f"{price}, another exchange's quote",
                )
    verdict.evidence = f"option prices per leg {seen}"
    return verdict
