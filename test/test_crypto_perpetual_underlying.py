"""A crypto perpetual's underlying is its base coin.

Delta Exchange perpetuals are stored as [DeltaSymbol]FUT (BTCUSD becomes
BTCUSDFUT, docs/prompt/crypto-symbol-format.md). The extractor only stripped
the TradingView ".P" marker, so BTCUSDFUT kept itself as its underlying and an
FNO search for underlying BTC dropped every perpetual.
"""

import pytest

from database.token_db_enhanced import extract_underlying_from_symbol


@pytest.mark.parametrize(
    ("symbol", "underlying"),
    [
        ("BTCUSDFUT", "BTC"),
        ("ETHUSDFUT", "ETH"),
        ("BTCUSDTFUT", "BTC"),
        ("BTCUSD.P", "BTC"),
    ],
)
def test_a_perpetual_resolves_to_its_base_coin(symbol, underlying):
    assert extract_underlying_from_symbol(symbol, "CRYPTO") == underlying


@pytest.mark.parametrize(
    ("symbol", "underlying"),
    [
        ("BTC28FEB25FUT", "BTC"),
        ("1INCH28FEB25FUT", "1INCH"),
        ("BTC28FEB2580000CE", "BTC"),
        ("BTCINR", "BTC"),
    ],
)
def test_dated_contracts_and_spot_are_unchanged(symbol, underlying):
    assert extract_underlying_from_symbol(symbol, "CRYPTO") == underlying
