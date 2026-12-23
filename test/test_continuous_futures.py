"""Offline continuous future resolution, with no broker or real order writes."""

from datetime import date
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from services import continuous_futures as futures


def listing(expiry, root="NIFTY", **fields):
    data = {
        "symbol": root + expiry.replace("-", "") + "FUT",
        "exchange": "NFO",
        "instrumenttype": "FUT",
        "expiry": expiry,
        "token": "demo",
    }
    return SimpleNamespace(**{**data, **fields})


@pytest.mark.parametrize("root", ["NIFTY", "BANKNIFTY"])
def test_roll_both_ranks_only_after_front_expiry(root):
    front = listing("29-DEC-26", root)
    second = listing("26-JAN-27", root, instrumenttype="FUTIDX")
    third = listing("23-FEB-27", root)
    rows = [third, listing("24-NOV-26", root), second, front]
    for day, first, following, end in [
        (date(2026, 12, 29), front, second, "2026-12-29"),
        (date(2026, 12, 30), second, third, "2027-01-26"),
    ]:
        assert futures.select_contract(root + "1!", rows, day) == (first, end)
        assert futures.select_contract(root + "2!", rows, day) == (following, end)


@pytest.mark.parametrize(
    "other",
    [
        listing("26-JAN-27", "NIFTYNXT50"),
        listing("26-JAN-27", exchange="BFO"),
        listing("26-JAN-27", instrumenttype="CE"),
        listing("26-JAN-27", symbol="NIFTY25JAN27FUT"),
        listing("23-FEB-27"),
        listing("29-DEC-26"),
        listing("invalid"),
    ],
)
def test_missing_or_ambiguous_next_month_is_not_substituted(other):
    rows = [listing("29-DEC-26"), other]
    assert futures.select_contract("NIFTY2!", rows, date(2026, 12, 1)) is None


def test_plain_symbols_bypass_resolution(monkeypatch):
    resolver = Mock(side_effect=AssertionError)
    monkeypatch.setattr(futures, "resolve_continuous", resolver)
    for symbol in ("NIFTY", "NIFTY3!", "NIFTY29DEC26FUT", "OTHER1!"):
        assert futures.market_symbol(symbol, "NFO") == symbol
    assert not futures.is_continuous("NIFTY1!", "NSE")


def test_search_and_metadata(monkeypatch):
    from services import search_service, symbol_service

    row = listing(
        "29-DEC-26",
        id=1,
        brsymbol="broker-future",
        name="NIFTY",
        brexchange="NFO",
        strike=0,
        lotsize=65,
        tick_size=0.05,
    )
    monkeypatch.setattr(symbol_service, "resolve_continuous", lambda alias: (row, "2026-12-29"))
    monkeypatch.setattr("database.qty_freeze_db.get_freeze_qty_for_option", lambda *args: 100)
    ok, result, _ = search_service.search_symbols("nifty1!")
    assert ok
    hit = result["data"][0]
    assert hit["symbol"] == "NIFTY1!"
    assert hit["resolved_symbol"] == row.symbol
    ok, result, _ = symbol_service.get_symbol_info(hit["symbol"], "NFO")
    assert ok
    assert result["data"]["symbol"] == row.symbol
    assert result["data"]["brsymbol"] == "broker-future"
    assert result["data"]["valid_through"] == "2026-12-29"


def test_approval_pins_contract_before_deferral(monkeypatch):
    import restx_api  # noqa: F401 - initialize route imports before the order service
    from services import order_router_service as router
    from services import place_order_service as orders

    request = {"symbol": "NIFTY1!", "exchange": "NFO"}
    hold = Mock(return_value=(True, {"status": "pending"}, 200))
    monkeypatch.setattr(router, "hold_for_approval", hold)
    monkeypatch.setattr(orders, "place_order_with_auth", Mock(side_effect=AssertionError))
    monkeypatch.setattr(futures, "resolve_continuous", lambda alias: None)
    assert orders.place_order(request, api_key="demo")[2] == 404
    assert orders.place_order({**request, "exchange": "NSE"}, api_key="demo")[2] == 400
    hold.assert_not_called()
    front = listing("29-DEC-26")
    monkeypatch.setattr(futures, "resolve_continuous", lambda alias: (front, "2026-12-29"))
    assert orders.place_order(request, api_key="demo")[0]
    assert hold.call_args.args[1]["symbol"] == front.symbol
    assert request["symbol"] == "NIFTY1!"


def test_market_data_uses_only_dated_contract(monkeypatch):
    import pandas as pd

    from services import history_service, quotes_service

    row = listing("29-DEC-26")
    monkeypatch.setattr(futures, "resolve_continuous", lambda alias: (row, "2026-12-29"))
    handler = Mock()
    handler.get_quotes.return_value = {"ltp": 100}
    handler.get_history.return_value = pd.DataFrame([{"close": 100}])
    broker = SimpleNamespace(BrokerData=lambda token: handler)
    for module in (history_service, quotes_service):
        monkeypatch.setattr(module, "import_broker_module", lambda name: broker)
        monkeypatch.setattr(
            module,
            "validate_symbol_exchange",
            lambda symbol, exchange: (symbol == row.symbol, None),
        )
    args = ("demo", None, "demo", "NIFTY1!", "NFO")
    assert quotes_service.get_quotes_with_auth(*args)[0]
    assert history_service.get_history_with_auth(*args, "1m", "2026-12-10", "2026-12-11")[0]
    handler.get_quotes.assert_called_once_with(row.symbol, "NFO")
    assert handler.get_history.call_args.args[0] == row.symbol
    monkeypatch.setattr(futures, "resolve_continuous", lambda alias: None)
    assert quotes_service.get_quotes_with_auth(*args)[2] == 404
    assert history_service.get_history_with_auth(*args, "1m", "2026-12-10", "2026-12-11")[2] == 404
    assert handler.get_quotes.call_count == handler.get_history.call_count == 1


def test_order_boundary_gets_dated_snapshot_and_no_stale_quote(monkeypatch):
    import restx_api  # noqa: F401 - initialize route imports before the order service
    from services import place_order_service as orders

    row = listing("26-JAN-27")
    monkeypatch.setattr(futures, "resolve_continuous", lambda alias: (row, "2026-12-29"))
    submit = Mock(return_value=(True, {}, 200))
    monkeypatch.setattr(orders, "place_order_with_auth", submit)
    monkeypatch.setattr(orders, "validate_order_data", lambda data: (True, data, None))
    assert orders.place_order(
        {"symbol": "NIFTY2!", "exchange": "NFO"},
        auth_token="demo",
        broker="demo",
        prefetched_quote={"ltp": 100},
    )[0]
    request, _, _, snapshot, _, quote = submit.call_args.args
    assert request["symbol"] == snapshot["symbol"] == row.symbol
    assert quote is None


def test_broker_master_query_uses_listed_tokens(monkeypatch):
    from datetime import datetime

    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session

    from database import symbol

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 12, 29, 15, 30, tzinfo=tz)

    engine = create_engine("sqlite://")
    symbol.SymToken.__table__.create(engine)
    with Session(engine) as session:
        monkeypatch.setattr(futures, "datetime", Clock)
        monkeypatch.setattr(symbol, "db_session", session)
        for expiry, token in [("26-JAN-27", "second"), ("29-DEC-26", "front")]:
            row = listing(expiry, token=token)
            session.add(symbol.SymToken(**vars(row), brsymbol="broker-" + token))
        session.flush()
        resolved = futures.resolve_continuous("nifty2!")
        assert resolved is not None
        contract, through = resolved
        assert contract.token == "second"
        assert contract.brsymbol == "broker-second"
        assert through == "2026-12-29"
        assert futures.resolve_continuous("BANKNIFTY1!") is None
