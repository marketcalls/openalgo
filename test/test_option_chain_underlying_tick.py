from types import SimpleNamespace

from services import option_chain_service as service


def test_option_chain_returns_tick_for_resolved_underlying_quote(monkeypatch):
    """The tick comes from token-master metadata for the quote identity."""
    monkeypatch.setattr(service, "parse_underlying_symbol", lambda value: ("TEST", None))
    monkeypatch.setattr(
        service, "get_auth_token_broker", lambda *args, **kwargs: ("auth", None, "test")
    )
    monkeypatch.setattr(
        service, "get_quotes",
        lambda **kwargs: (True, {"data": {"ltp": 123.4567, "prev_close": 123.4}}, 200),
    )
    monkeypatch.setattr(service, "get_symbol_info", lambda symbol, exchange: SimpleNamespace(tick_size=0.0001))
    monkeypatch.setattr(service, "get_available_strikes", lambda *args: [100.0])
    monkeypatch.setattr(service, "find_atm_strike_from_actual", lambda ltp, strikes: 100.0)
    monkeypatch.setattr(
        service, "get_strikes_with_labels",
        lambda *args: [{"strike": 100.0, "ce_label": "ATM", "pe_label": "ATM"}],
    )
    monkeypatch.setattr(
        service, "get_option_symbols_for_chain",
        lambda *args: [{
            "strike": 100.0,
            "ce": {"symbol": "TESTCE", "label": "ATM", "exists": True, "lotsize": 1, "tick_size": 0.000001},
            "pe": {"symbol": "TESTPE", "label": "ATM", "exists": True, "lotsize": 1, "tick_size": 0.000001},
        }],
    )
    monkeypatch.setattr(
        service, "get_multiquotes",
        lambda **kwargs: (True, {"results": [
            {"symbol": "TESTCE", "data": {"ltp": 0.1}},
            {"symbol": "TESTPE", "data": {"ltp": 0.2}},
        ]}, 200),
    )
    monkeypatch.setattr(service, "get_expiry_datetime", lambda *args, **kwargs: (_ for _ in ()).throw(ValueError()))

    ok, response, status = service.get_option_chain(
        underlying="TEST", exchange="NSE", expiry_date="30DEC26", strike_count=0,
        api_key="test-key", with_quotes=True,
    )

    assert ok is True
    assert status == 200
    assert response["underlying_symbol"] == "TEST"
    assert response["underlying_exchange"] == "NSE"
    assert response["underlying_tick_size"] == 0.0001
