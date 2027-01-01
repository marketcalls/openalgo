"""Strategy Builder derivative venues must survive the public expiry boundary."""

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import scoped_session, sessionmaker
from sqlalchemy.pool import StaticPool

from database.symbol import Base, SymToken
from restx_api.data_schemas import ExpirySchema
from services import expiry_service
from services.expiry_service import get_expiry_dates

_ROWS = [
    ("GUARSEED31DEC301000CE", "NCDEX", "OPTFUT", "31-DEC-30"),
    ("USDINR31DEC30100CE", "BCD", "OPTCUR", "31-DEC-30"),
    ("USDINR30NOV30FUT", "BCD", "FUTCUR", "30-NOV-30"),
]


@pytest.fixture(autouse=True)
def isolated_derivative_expiries(monkeypatch):
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    test_session = scoped_session(sessionmaker(bind=engine))
    monkeypatch.setattr(expiry_service, "db_session", test_session)
    for symbol, exchange, instrumenttype, expiry in _ROWS:
        test_session.add(
            SymToken(
                symbol=symbol,
                brsymbol=symbol,
                name=symbol,
                exchange=exchange,
                brexchange=exchange,
                token=f"test-{exchange}-{symbol}",
                expiry=expiry,
                strike=1000.0,
                lotsize=1,
                instrumenttype=instrumenttype,
                tick_size=0.05,
            )
        )
    test_session.commit()
    yield
    test_session.remove()
    engine.dispose()


@pytest.mark.parametrize(
    ("exchange", "symbol"),
    [("NCDEX", "GUARSEED"), ("BCD", "USDINR")],
)
def test_public_expiry_schema_accepts_strategy_builder_venue(exchange, symbol):
    loaded = ExpirySchema().load(
        {
            "apikey": "key",
            "symbol": symbol,
            "exchange": exchange,
            "instrumenttype": "options",
        }
    )
    assert loaded["exchange"] == exchange


@pytest.mark.parametrize(
    ("exchange", "symbol"),
    [("NCDEX", "GUARSEED"), ("BCD", "USDINR")],
)
def test_expiry_service_returns_options_for_strategy_builder_venue(exchange, symbol):
    success, response, status = get_expiry_dates(
        symbol=symbol,
        exchange=exchange,
        instrumenttype="options",
    )

    assert success is True
    assert status == 200
    assert response["data"] == ["31-DEC-30"]


def test_bcd_expiry_service_keeps_futures_and_options_separate():
    success, response, status = get_expiry_dates(
        symbol="USDINR",
        exchange="BCD",
        instrumenttype="futures",
    )

    assert success is True
    assert status == 200
    assert response["data"] == ["30-NOV-30"]


def test_nco_expiry_service_keeps_futures_and_options_separate():
    """NCO lists futures and options together; each list must hold only its own dates."""
    rows = [
        ("CRUDEOIL29JAN27FUT", "FUT", "29-JAN-27"),
        ("CRUDEOIL26FEB27FUT", "FUT", "26-FEB-27"),
        ("CRUDEOIL21JAN2720000CE", "CE", "21-JAN-27"),
        ("CRUDEOIL21JAN2720000PE", "PE", "21-JAN-27"),
    ]
    for symbol, instrumenttype, expiry in rows:
        expiry_service.db_session.add(
            SymToken(
                symbol=symbol,
                brsymbol=symbol,
                name=symbol,
                exchange="NCO",
                brexchange="NCO",
                token=f"test-NCO-{symbol}",
                expiry=expiry,
                strike=20000.0,
                lotsize=1,
                instrumenttype=instrumenttype,
                tick_size=0.05,
            )
        )
    expiry_service.db_session.commit()

    success, futures, status = get_expiry_dates(
        symbol="CRUDEOIL",
        exchange="NCO",
        instrumenttype="futures",
    )
    assert success is True
    assert status == 200
    assert futures["data"] == ["29-JAN-27", "26-FEB-27"]

    success, options, status = get_expiry_dates(
        symbol="CRUDEOIL",
        exchange="NCO",
        instrumenttype="options",
    )
    assert success is True
    assert status == 200
    assert options["data"] == ["21-JAN-27"]
