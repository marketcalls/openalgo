"""A failed BUY hedge must not leave naked SELL legs, or report success.

Multi-leg structures buy protection first, then sell. If a BUY hedge fails
(symbol resolution, freeze quantity, margin, broker 429/500, or a partial
split), the SELL legs must not be sent. The overall reply is success only
when every leg completed, in both Live and Sandbox.
"""

from __future__ import annotations

import importlib
from typing import Any

import pytest

# The app loads restx_api before the order services, and importing an order
# service first meets their import cycle half initialised.
import restx_api  # noqa: F401, I001

IRON_CONDOR = {
    "underlying": "NIFTY",
    "exchange": "NSE_INDEX",
    "expiry_date": "25NOV26",
    "strategy": "Iron Condor",
    "legs": [
        {"offset": "OTM10", "option_type": "CE", "action": "BUY", "quantity": 75},
        {"offset": "OTM10", "option_type": "PE", "action": "BUY", "quantity": 75},
        {"offset": "OTM5", "option_type": "CE", "action": "SELL", "quantity": 75},
        {"offset": "OTM5", "option_type": "PE", "action": "SELL", "quantity": 75},
    ],
}

BUY_ONLY = {
    "underlying": "NIFTY",
    "exchange": "NSE_INDEX",
    "expiry_date": "25NOV26",
    "strategy": "Long Strangle",
    "legs": [
        {"offset": "OTM10", "option_type": "CE", "action": "BUY", "quantity": 75},
        {"offset": "OTM10", "option_type": "PE", "action": "BUY", "quantity": 75},
        {"offset": "OTM6", "option_type": "CE", "action": "BUY", "quantity": 75},
    ],
}

SELL_ONLY = {
    "underlying": "NIFTY",
    "exchange": "NSE_INDEX",
    "expiry_date": "25NOV26",
    "strategy": "Short Strangle",
    "legs": [
        {"offset": "OTM5", "option_type": "CE", "action": "SELL", "quantity": 75},
        {"offset": "OTM5", "option_type": "PE", "action": "SELL", "quantity": 75},
    ],
}


@pytest.fixture
def multiorder() -> Any:
    return importlib.import_module("services.options_multiorder_service")


def _install_fakes(
    monkeypatch: pytest.MonkeyPatch,
    multiorder: Any,
    module_sleep: Any,
    *,
    analyze: bool,
    fail_when: Any,
    split_fail_after: int | None = None,
) -> list[tuple[str, str]]:
    """Place every leg except those ``fail_when(leg)`` names.

    Returns the (action, offset) pairs that reached ``place_order``.
    """
    placed: list[tuple[str, str]] = []
    split_seen = {"n": 0}

    def resolve_leg_symbol(
        leg_data: dict[str, Any],
        common_data: dict[str, Any],
        api_key: str,
        underlying_ltp: float | None = None,
    ) -> tuple[bool, dict[str, Any], int]:
        failure = fail_when(leg_data)
        if failure == "resolve":
            return False, {"status": "error", "message": "Failed to resolve option symbol"}, 404
        offset = str(leg_data.get("offset", "ATM"))
        option_type = str(leg_data.get("option_type", "CE")).upper()
        return (
            True,
            {
                "status": "success",
                "symbol": f"NIFTY25NOV26{offset}{option_type}",
                "exchange": "NFO",
                "underlying_ltp": 24000.0,
            },
            200,
        )

    def place_order(
        order_data: dict[str, Any], **_session: Any
    ) -> tuple[bool, dict[str, Any], int]:
        action = str(order_data.get("action", "")).upper()
        symbol = str(order_data.get("symbol", ""))
        placed.append((action, symbol))
        if split_fail_after is not None and action == "BUY" and "OTM10CE" in symbol:
            split_seen["n"] += 1
            if split_seen["n"] > split_fail_after:
                return False, {"status": "error", "message": "Margin exceeded"}, 400
        failure = fail_when(
            {
                "action": action,
                "offset": _offset_from_symbol(symbol),
                "option_type": "CE" if symbol.endswith("CE") else "PE",
            }
        )
        if failure in {"place", "429", "500", "freeze", "margin"}:
            messages = {
                "place": "Order placement failed",
                "429": "Broker rate limit exceeded",
                "500": "Broker unavailable",
                "freeze": "Quantity exceeds freeze limit",
                "margin": "Insufficient margin",
            }
            codes = {"429": 429, "500": 500}
            return False, {"status": "error", "message": messages[failure]}, codes.get(failure, 400)
        return (
            True,
            {
                "status": "success",
                "orderid": str(len(placed)),
                "mode": "analyze" if analyze else "live",
            },
            200,
        )

    monkeypatch.setattr(multiorder, "resolve_leg_symbol", resolve_leg_symbol)
    monkeypatch.setattr(multiorder, "place_order", place_order)
    monkeypatch.setattr(multiorder, "get_analyze_mode", lambda: analyze)
    monkeypatch.setattr(multiorder, "get_underlying_ltp", lambda *_a, **_k: (True, 24000.0, ""))
    monkeypatch.setattr(
        multiorder, "bus", type("Bus", (), {"publish": staticmethod(lambda _e: None)})()
    )
    module_sleep(multiorder, lambda _s: None)
    quotes = importlib.import_module("services.quotes_service")
    monkeypatch.setattr(
        quotes,
        "get_multiquotes",
        lambda **_k: (False, {"status": "error", "message": "quotes unused in this test"}, 500),
    )
    return placed


def _offset_from_symbol(symbol: str) -> str:
    for offset in ("OTM10", "OTM6", "OTM5"):
        if offset in symbol:
            return offset
    return ""


def _run(multiorder: Any, payload: dict[str, Any]) -> tuple[bool, dict[str, Any], int]:
    return multiorder.process_multiorder_with_auth(payload, "token", "broker", "key", dict(payload))


def _sell_results(response: dict[str, Any]) -> list[dict[str, Any]]:
    return [row for row in response["results"] if row.get("action") == "SELL"]


@pytest.mark.parametrize("analyze", [False, True], ids=["live", "analyze"])
def test_failed_buy_hedge_skips_sell_legs(monkeypatch, multiorder, module_sleep, analyze):
    placed = _install_fakes(
        monkeypatch,
        multiorder,
        module_sleep,
        analyze=analyze,
        fail_when=lambda leg: "resolve" if str(leg.get("action", "")).upper() == "BUY" else None,
    )

    ok, response, status = _run(multiorder, IRON_CONDOR)

    assert placed == []
    assert ok is False
    assert status != 200
    assert response["status"] != "success"
    sells = _sell_results(response)
    assert len(sells) == 2
    assert all(row["status"] == "error" for row in sells)
    assert all("protective BUY hedge" in row["message"] for row in sells)
    if analyze:
        assert response["mode"] == "analyze"


@pytest.mark.parametrize("analyze", [False, True], ids=["live", "analyze"])
@pytest.mark.parametrize(
    "failure",
    ["place", "429", "500", "freeze", "margin"],
)
def test_buy_broker_failure_does_not_send_sell_legs(
    monkeypatch, multiorder, module_sleep, analyze, failure
):
    placed = _install_fakes(
        monkeypatch,
        multiorder,
        module_sleep,
        analyze=analyze,
        fail_when=lambda leg: failure if str(leg.get("action", "")).upper() == "BUY" else None,
    )

    ok, response, status = _run(multiorder, IRON_CONDOR)

    assert [action for action, _symbol in placed] == ["BUY", "BUY"]
    assert "SELL" not in [action for action, _symbol in placed]
    assert ok is False
    assert status == 502
    assert response["status"] == "error"
    assert all(row["status"] == "error" for row in _sell_results(response))
    if analyze:
        assert response["mode"] == "analyze"


@pytest.mark.parametrize("analyze", [False, True], ids=["live", "analyze"])
def test_one_failed_buy_hedge_skips_sell_even_if_the_other_buy_succeeds(
    monkeypatch, multiorder, module_sleep, analyze
):
    placed = _install_fakes(
        monkeypatch,
        multiorder,
        module_sleep,
        analyze=analyze,
        fail_when=lambda leg: (
            "place"
            if str(leg.get("action", "")).upper() == "BUY"
            and str(leg.get("option_type", "")).upper() == "PE"
            else None
        ),
    )

    ok, response, status = _run(multiorder, IRON_CONDOR)

    assert [action for action, _symbol in placed] == ["BUY", "BUY"]
    assert "SELL" not in [action for action, _symbol in placed]
    assert ok is False
    assert status == 207
    assert response["status"] == "partial"
    buy_ce = next(
        row for row in response["results"] if row["action"] == "BUY" and row["option_type"] == "CE"
    )
    buy_pe = next(
        row for row in response["results"] if row["action"] == "BUY" and row["option_type"] == "PE"
    )
    assert buy_ce["status"] == "success"
    assert buy_pe["status"] == "error"
    sells = _sell_results(response)
    assert len(sells) == 2
    assert all(row["status"] == "error" for row in sells)
    assert all("protective BUY hedge" in row["message"] for row in sells)


@pytest.mark.parametrize("analyze", [False, True], ids=["live", "analyze"])
def test_sell_leg_failure_returns_non_success(monkeypatch, multiorder, module_sleep, analyze):
    placed = _install_fakes(
        monkeypatch,
        multiorder,
        module_sleep,
        analyze=analyze,
        fail_when=lambda leg: (
            "place"
            if str(leg.get("action", "")).upper() == "SELL"
            and str(leg.get("option_type", "")).upper() == "PE"
            else None
        ),
    )

    ok, response, status = _run(multiorder, IRON_CONDOR)

    assert [action for action, _symbol in placed] == ["BUY", "BUY", "SELL", "SELL"]
    assert ok is False
    assert status == 207
    assert response["status"] == "partial"
    sell_pe = next(
        row for row in response["results"] if row["action"] == "SELL" and row["option_type"] == "PE"
    )
    assert sell_pe["status"] == "error"


@pytest.mark.parametrize("analyze", [False, True], ids=["live", "analyze"])
def test_all_legs_succeed_returns_http_200_success(monkeypatch, multiorder, module_sleep, analyze):
    placed = _install_fakes(
        monkeypatch,
        multiorder,
        module_sleep,
        analyze=analyze,
        fail_when=lambda _leg: None,
    )

    ok, response, status = _run(multiorder, IRON_CONDOR)

    assert [action for action, _symbol in placed] == ["BUY", "BUY", "SELL", "SELL"]
    assert (ok, status, response["status"]) == (True, 200, "success")
    assert all(row["status"] == "success" for row in response["results"])
    assert "message" not in response


def test_buy_only_failure_still_attempts_remaining_buy_legs(monkeypatch, multiorder, module_sleep):
    placed = _install_fakes(
        monkeypatch,
        multiorder,
        module_sleep,
        analyze=False,
        fail_when=lambda leg: (
            "resolve" if leg.get("offset") == "OTM10" and leg.get("option_type") == "PE" else None
        ),
    )

    ok, response, status = _run(multiorder, BUY_ONLY)

    assert [action for action, _symbol in placed] == ["BUY", "BUY"]
    assert ok is False
    assert status == 207
    assert response["status"] == "partial"
    failed = [row for row in response["results"] if row["status"] != "success"]
    succeeded = [row for row in response["results"] if row["status"] == "success"]
    assert len(failed) == 1
    assert len(succeeded) == 2


def test_sell_only_failure_still_attempts_remaining_sell_legs(
    monkeypatch, multiorder, module_sleep
):
    placed = _install_fakes(
        monkeypatch,
        multiorder,
        module_sleep,
        analyze=False,
        fail_when=lambda leg: "place" if str(leg.get("option_type", "")).upper() == "CE" else None,
    )

    ok, response, status = _run(multiorder, SELL_ONLY)

    assert [action for action, _symbol in placed] == ["SELL", "SELL"]
    assert ok is False
    assert status == 207
    assert response["status"] == "partial"
    assert response["results"][0]["status"] == "error"
    assert response["results"][1]["status"] == "success"


def test_all_legs_fail_returns_error(monkeypatch, multiorder, module_sleep):
    placed = _install_fakes(
        monkeypatch,
        multiorder,
        module_sleep,
        analyze=False,
        fail_when=lambda _leg: "resolve",
    )

    ok, response, status = _run(multiorder, SELL_ONLY)

    assert placed == []
    assert ok is False
    assert status == 502
    assert response["status"] == "error"
    assert all(row["status"] == "error" for row in response["results"])


@pytest.mark.parametrize("analyze", [False, True], ids=["live", "analyze"])
def test_partial_split_buy_skips_sell_legs(monkeypatch, multiorder, module_sleep, analyze):
    payload = {
        "underlying": "NIFTY",
        "exchange": "NSE_INDEX",
        "expiry_date": "25NOV26",
        "strategy": "Iron Condor",
        "legs": [
            {
                "offset": "OTM10",
                "option_type": "CE",
                "action": "BUY",
                "quantity": 150,
                "splitsize": 75,
            },
            {"offset": "OTM10", "option_type": "PE", "action": "BUY", "quantity": 75},
            {"offset": "OTM5", "option_type": "CE", "action": "SELL", "quantity": 75},
            {"offset": "OTM5", "option_type": "PE", "action": "SELL", "quantity": 75},
        ],
    }
    placed = _install_fakes(
        monkeypatch,
        multiorder,
        module_sleep,
        analyze=analyze,
        fail_when=lambda _leg: None,
        split_fail_after=1,
    )

    ok, response, status = _run(multiorder, payload)

    sell_placed = [action for action, _symbol in placed if action == "SELL"]
    assert sell_placed == []
    assert ok is False
    assert status != 200
    assert response["status"] != "success"
    buy_ce = next(
        row for row in response["results"] if row["action"] == "BUY" and row["option_type"] == "CE"
    )
    assert buy_ce["status"] == "error"
    assert all("protective BUY hedge" in row["message"] for row in _sell_results(response))
