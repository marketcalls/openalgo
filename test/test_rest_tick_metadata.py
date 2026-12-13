"""Regression tests for REST tick metadata transport.

These tests assert that token-master tick metadata is added independently of,
and without changing, broker-supplied market prices.
"""
from types import SimpleNamespace

import pytest

from services import depth_service, quotes_service


class _QuoteBroker:
    def __init__(self, auth_token, feed_token=None):
        pass

    def get_quotes(self, symbol, exchange):
        return {
            "ltp": 123.456789,
            "bid": 123.456780,
            "ask": 123.456799,
            "volume": 10,
        }


class _DepthBroker:
    def __init__(self, auth_token, feed_token=None, user_id=None):
        pass

    def get_depth(self, symbol, exchange):
        return {
            "ltp": 123.456789,
            "bids": [{"price": 123.456780, "quantity": 5}],
            "asks": [{"price": 123.456799, "quantity": 7}],
        }


def test_quote_response_adds_tick_size_without_rounding_prices(monkeypatch):
    monkeypatch.setattr(quotes_service, "validate_symbol_exchange", lambda *_: (True, None))
    monkeypatch.setattr(
        quotes_service, "import_broker_module",
        lambda _: SimpleNamespace(BrokerData=_QuoteBroker),
    )
    monkeypatch.setattr(quotes_service, "_get_tick_size", lambda *_: 0.000001)

    ok, response, status = quotes_service.get_quotes_with_auth(
        "auth", None, "test", "ABC", "NSE"
    )

    assert ok and status == 200
    assert response["data"]["tick_size"] == 0.000001
    assert response["data"]["ltp"] == 123.456789
    assert response["data"]["bid"] == 123.456780
    assert response["data"]["ask"] == 123.456799


def test_depth_response_adds_tick_size_without_rounding_prices(monkeypatch):
    monkeypatch.setattr(depth_service, "validate_symbol_exchange", lambda *_: (True, None))
    monkeypatch.setattr(
        depth_service, "import_broker_module",
        lambda _: SimpleNamespace(BrokerData=_DepthBroker),
    )
    monkeypatch.setattr(depth_service, "_get_tick_size", lambda *_: 0.0001)

    ok, response, status = depth_service.get_depth_with_auth(
        "auth", None, "test", "ABC", "NSE"
    )

    assert ok and status == 200
    assert response["data"]["tick_size"] == 0.0001
    assert response["data"]["ltp"] == 123.456789
    assert response["data"]["bids"][0]["price"] == 123.456780
    assert response["data"]["asks"][0]["price"] == 123.456799


def test_missing_tick_metadata_does_not_change_quote_prices(monkeypatch):
    monkeypatch.setattr(quotes_service, "validate_symbol_exchange", lambda *_: (True, None))
    monkeypatch.setattr(
        quotes_service, "import_broker_module",
        lambda _: SimpleNamespace(BrokerData=_QuoteBroker),
    )
    monkeypatch.setattr(quotes_service, "_get_tick_size", lambda *_: None)

    ok, response, status = quotes_service.get_quotes_with_auth(
        "auth", None, "test", "ABC", "NSE"
    )

    assert ok and status == 200
    assert "tick_size" not in response["data"]
    assert response["data"]["ltp"] == 123.456789



class _MultiQuoteBroker(_QuoteBroker):
    def get_multiquotes(self, symbols):
        return [
            {
                "symbol": item["symbol"],
                "exchange": item["exchange"],
                "data": {"ltp": 456.123456, "bid": 456.123400, "ask": 456.123499},
            }
            for item in symbols
        ]


def test_multiquote_fallback_attaches_tick_metadata_inside_data(monkeypatch):
    monkeypatch.setattr(
        quotes_service, "validate_symbols_bulk",
        lambda symbols: (True, [{**item, "valid": True} for item in symbols], None),
    )
    monkeypatch.setattr(
        quotes_service, "import_broker_module",
        lambda _: SimpleNamespace(BrokerData=_MultiQuoteBroker),
    )
    monkeypatch.setattr(quotes_service, "_get_tick_size", lambda *_: 0.000001)

    ok, response, status = quotes_service.get_multiquotes_with_auth(
        "auth", None, "test", [{"symbol": "ABC", "exchange": "NSE"}]
    )

    assert ok and status == 200
    quote_data = response["results"][0]["data"]
    assert quote_data["tick_size"] == 0.000001
    assert quote_data["ltp"] == 456.123456
    assert quote_data["bid"] == 456.123400
    assert quote_data["ask"] == 456.123499
