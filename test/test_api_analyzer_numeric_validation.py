"""NaN and infinity are rejected by the analyzer's numeric checks.

NaN compares false against every range check, so without an explicit
finiteness check it passes validation as if it were in range, and infinity
passes those comparisons too. Both arrive easily from JSON payloads such as
``"quantity": "nan"`` or ``1e999``.
"""

import pytest

from utils import api_analyzer


class _EmptyQuery:
    """Stands in for the AnalyzerLog query chain: no recent requests."""

    def filter(self, *args, **kwargs):
        return self

    def order_by(self, *args, **kwargs):
        return self

    def count(self):
        return 0

    def first(self):
        return None


class _AnalyzerLogStub:
    query = _EmptyQuery()


@pytest.fixture(autouse=True)
def _no_database(monkeypatch):
    """Keep the analyzer's symbol and rate-limit lookups off the database."""
    monkeypatch.setattr(api_analyzer, "validate_symbol", lambda symbol, exchange: True)
    monkeypatch.setattr(api_analyzer, "AnalyzerLog", _AnalyzerLogStub)


def _order(**overrides):
    order = {
        "apikey": "test-api-key-not-real",
        "strategy": "test-strategy",
        "symbol": "INFY",
        "exchange": "NSE",
        "action": "BUY",
        "quantity": "1",
        "pricetype": "MARKET",
        "product": "MIS",
        "price": "0",
        "trigger_price": "0",
        "disclosed_quantity": "0",
        "position_size": "0",
        "orderid": "test-order-id-not-real",
    }
    order.update(overrides)
    return order


# Strings as a JSON client sends them, and the float values json.loads produces
# for NaN, Infinity and -Infinity.
NON_FINITE_VALUES = [
    "nan",
    "NaN",
    "inf",
    "Infinity",
    "-inf",
    "-Infinity",
    float("nan"),
    float("inf"),
    float("-inf"),
    10**400,  # a JSON integer too large for a float; float() raises OverflowError
]

PRICE_FIELDS = ["price", "trigger_price", "disclosed_quantity"]


class TestPlaceOrder:
    @pytest.mark.parametrize("value", NON_FINITE_VALUES)
    def test_non_finite_quantity_is_rejected(self, value):
        _, analysis = api_analyzer.analyze_request(_order(quantity=value))

        assert analysis["status"] == "error"
        assert "Invalid quantity value" in analysis["message"]

    @pytest.mark.parametrize("field", PRICE_FIELDS)
    @pytest.mark.parametrize("value", NON_FINITE_VALUES)
    def test_non_finite_price_fields_are_rejected(self, field, value):
        _, analysis = api_analyzer.analyze_request(_order(**{field: value}))

        assert analysis["status"] == "error"
        assert (
            "Invalid numeric value for price, trigger_price, or disclosed_quantity"
            in analysis["message"]
        )

    @pytest.mark.parametrize(
        ("quantity", "expected"),
        [
            ("0", "Quantity must be greater than 0"),
            ("0.0", "Quantity must be greater than 0"),
            ("-1", "Quantity must be greater than 0"),
            ("0.0001", None),
            ("1", None),
            (1, None),
            (1.5, None),
        ],
    )
    def test_finite_quantity_boundaries_are_unchanged(self, quantity, expected):
        _, analysis = api_analyzer.analyze_request(_order(quantity=quantity))

        if expected is None:
            assert analysis["status"] == "success"
        else:
            assert analysis["status"] == "error"
            assert expected in analysis["message"]

    @pytest.mark.parametrize(
        ("field", "value", "expected"),
        [
            ("price", "-1", "Price cannot be negative"),
            ("trigger_price", "-0.5", "Trigger price cannot be negative"),
            ("disclosed_quantity", "-1", "Disclosed quantity cannot be negative"),
            ("price", "0", None),
            ("price", "100.25", None),
        ],
    )
    def test_finite_price_boundaries_are_unchanged(self, field, value, expected):
        _, analysis = api_analyzer.analyze_request(_order(**{field: value}))

        if expected is None:
            assert analysis["status"] == "success"
        else:
            assert analysis["status"] == "error"
            assert expected in analysis["message"]

    def test_limit_order_still_requires_a_price(self):
        _, analysis = api_analyzer.analyze_request(_order(pricetype="LIMIT", price="0"))

        assert analysis["status"] == "error"
        assert "Price is required for LIMIT orders" in analysis["message"]


class TestSmartOrder:
    @pytest.mark.parametrize("value", NON_FINITE_VALUES)
    def test_non_finite_quantity_is_rejected(self, value):
        _, analysis = api_analyzer.analyze_request(
            _order(quantity=value), api_type="placesmartorder"
        )

        assert analysis["status"] == "error"
        assert "Invalid quantity value" in analysis["message"]

    @pytest.mark.parametrize("value", NON_FINITE_VALUES)
    def test_non_finite_position_size_is_rejected(self, value):
        _, analysis = api_analyzer.analyze_request(
            _order(position_size=value), api_type="placesmartorder"
        )

        assert analysis["status"] == "error"
        assert "Invalid position size value" in analysis["message"]

    @pytest.mark.parametrize(
        ("quantity", "expected"),
        [
            ("-1", "Quantity cannot be negative"),
            ("0", None),
            ("1", None),
        ],
    )
    def test_finite_quantity_boundaries_are_unchanged(self, quantity, expected):
        _, analysis = api_analyzer.analyze_request(
            _order(quantity=quantity), api_type="placesmartorder"
        )

        if expected is None:
            assert analysis["status"] == "success"
        else:
            assert analysis["status"] == "error"
            assert expected in analysis["message"]


class TestModifyOrder:
    @pytest.mark.parametrize(
        ("field", "value"),
        [
            ("quantity", "nan"),
            ("quantity", float("inf")),
            ("price", "nan"),
            ("trigger_price", float("-inf")),
            ("disclosed_quantity", "Infinity"),
        ],
    )
    def test_non_finite_numeric_fields_are_rejected(self, field, value):
        _, analysis = api_analyzer.analyze_request(_order(**{field: value}), api_type="modifyorder")

        assert analysis["status"] == "error"
        assert (
            "Invalid numeric value for price, trigger_price, quantity, or disclosed_quantity"
            in analysis["message"]
        )

    @pytest.mark.parametrize(
        ("overrides", "expected"),
        [
            ({"quantity": "0"}, "Quantity must be greater than 0"),
            ({"quantity": "1"}, None),
            ({"price": "-1"}, "Price cannot be negative"),
            ({"price": "10"}, None),
        ],
    )
    def test_finite_boundaries_are_unchanged(self, overrides, expected):
        _, analysis = api_analyzer.analyze_request(_order(**overrides), api_type="modifyorder")

        if expected is None:
            assert analysis["status"] == "success"
        else:
            assert analysis["status"] == "error"
            assert expected in analysis["message"]
