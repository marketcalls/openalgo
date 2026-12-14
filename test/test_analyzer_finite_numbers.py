"""Analyzer must reject NaN and ±infinity in numeric inputs.

These values pass ordinary range comparisons (``nan <= 0`` and ``inf < 0`` are
both False), so without an explicit finiteness check a request carrying them is
accepted by the analyzer and only fails later, further down the stack.

Credential-free and offline: no live server, no broker, no real database.
"""

import pytest

import utils.api_analyzer as analyzer

VALID_ORDER = {
    "apikey": "test-key",
    "strategy": "test-strategy",
    "symbol": "SBIN",
    "exchange": "NSE",
    "action": "BUY",
    "quantity": "1",
    "pricetype": "MARKET",
    "product": "MIS",
    "price": "0",
    "trigger_price": "0",
    "disclosed_quantity": "0",
}


class _EmptyQuery:
    def filter(self, *args, **kwargs):
        return self

    def count(self):
        return 0


class _AnalyzerLogStub:
    query = _EmptyQuery()


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    """Keep the analyzer away from the database."""
    monkeypatch.setattr(analyzer, "validate_symbol", lambda symbol, exchange: True)
    monkeypatch.setattr(analyzer, "AnalyzerLog", _AnalyzerLogStub)


def analyze(**overrides):
    order = dict(VALID_ORDER)
    order.update(overrides)
    return analyzer.analyze_api_request(order)


@pytest.mark.parametrize("value", ["nan", "NaN", "inf", "+inf", "-inf", "Infinity"])
def test_quantity_rejects_non_finite(value):
    result = analyze(quantity=value)
    assert result["status"] == "error"
    assert "Invalid quantity" in result["message"]


@pytest.mark.parametrize("value", ["nan", "inf", "-inf"])
def test_price_fields_reject_non_finite(value):
    result = analyze(pricetype="LIMIT", price=value)
    assert result["status"] == "error"
    assert "Invalid numeric value" in result["message"]


def test_finite_values_are_unchanged():
    result = analyze(quantity="10", price="100.5", trigger_price="0", disclosed_quantity="5")
    assert result["status"] == "success", result["message"]


def test_finite_boundaries_still_validated():
    assert "Quantity must be greater than 0" in analyze(quantity="0")["message"]
    assert "Price cannot be negative" in analyze(pricetype="LIMIT", price="-1")["message"]


# ---------------------------------------------------------------------------
# Remaining numeric fields and the other validator entrypoints.
# ---------------------------------------------------------------------------

SMART_ORDER = dict(VALID_ORDER, position_size="1")

MODIFY_ORDER = dict(
    VALID_ORDER,
    orderid="250101000000001",
    pricetype="LIMIT",
)


@pytest.mark.parametrize("field", ["trigger_price", "disclosed_quantity"])
@pytest.mark.parametrize("value", ["nan", "inf", "-inf"])
def test_secondary_price_fields_reject_non_finite(field, value):
    result = analyze(pricetype="SL", **{field: value})
    assert result["status"] == "error"
    assert "Invalid numeric value" in result["message"]


def test_huge_int_is_reported_not_raised():
    """float(10**400) raises OverflowError; it must surface as invalid input."""
    result = analyze(quantity=10**400)
    assert result["status"] == "error"
    assert "Invalid quantity" in result["message"]


def test_float_overflow_string_is_rejected():
    result = analyze(quantity="1e400")  # parses to inf
    assert result["status"] == "error"
    assert "Invalid quantity" in result["message"]


@pytest.mark.parametrize("value", ["nan", "inf", "-inf"])
def test_smart_order_quantity_and_position_size(value):
    for field in ("quantity", "position_size"):
        result = analyzer.analyze_smart_order_request(dict(SMART_ORDER, **{field: value}))
        assert result["status"] == "error", (field, value, result["message"])


def test_smart_order_finite_values_still_valid():
    result = analyzer.analyze_smart_order_request(
        dict(SMART_ORDER, quantity="5", position_size="0")
    )
    assert result["status"] == "success", result["message"]


@pytest.mark.parametrize("value", ["nan", "inf", "-inf"])
def test_modify_order_rejects_non_finite(value):
    for field in ("quantity", "price", "trigger_price", "disclosed_quantity"):
        result = analyzer.analyze_modify_order_request(dict(MODIFY_ORDER, **{field: value}))
        assert result["status"] == "error", (field, value, result["message"])


def test_modify_order_finite_values_still_valid():
    result = analyzer.analyze_modify_order_request(
        dict(MODIFY_ORDER, quantity="5", price="100", trigger_price="0", disclosed_quantity="0")
    )
    assert result["status"] == "success", result["message"]
