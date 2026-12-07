from broker.upstox.mapping.order_data import (
    calculate_portfolio_statistics,
    transform_holdings_data,
)


def test_transform_holdings_uses_standard_ltp_contract():
    out = transform_holdings_data(
        [
            {
                "tradingsymbol": "INFY",
                "exchange": "NSE",
                "quantity": 2,
                "product": "D",
                "average_price": 100,
                "last_price": 120,
                "pnl": 40,
            }
        ]
    )

    assert out == [
        {
            "symbol": "INFY",
            "exchange": "NSE",
            "quantity": 2,
            "product": "D",
            "average_price": 100.0,
            "ltp": 120.0,
            "pnl": 40.0,
            "pnlpercent": 20.0,
        }
    ]


def test_transform_holdings_handles_zero_average_price():
    out = transform_holdings_data(
        [
            {
                "tradingsymbol": "BONUS",
                "exchange": "NSE",
                "quantity": 1,
                "product": "D",
                "average_price": None,
                "last_price": 50,
                "pnl": 5,
            }
        ]
    )

    assert out[0]["average_price"] == 0.0
    assert out[0]["ltp"] == 50.0
    assert out[0]["pnlpercent"] == 0.0


def test_portfolio_statistics_survive_a_null_average_price():
    """The statistics run on the raw holdings before transform_holdings_data,
    so a null average_price must not fail the whole holdings response."""
    stats = calculate_portfolio_statistics(
        [
            {"quantity": 2, "average_price": 100, "last_price": 120, "pnl": 40},
            {"quantity": 1, "average_price": None, "last_price": 50, "pnl": None},
        ]
    )

    assert stats["totalholdingvalue"] == 290.0
    assert stats["totalinvvalue"] == 200.0
    assert stats["totalprofitandloss"] == 40.0
    assert stats["totalpnlpercentage"] == 20.0


def test_portfolio_statistics_measure_pnl_only_where_the_cost_is_known():
    stats = calculate_portfolio_statistics(
        [
            {"quantity": 2, "average_price": 100, "last_price": 120, "pnl": 40},
            {"quantity": 1, "average_price": None, "last_price": 50, "pnl": 50},
        ]
    )

    assert stats["totalholdingvalue"] == 290.0
    assert stats["totalinvvalue"] == 200.0
    assert stats["totalprofitandloss"] == 40.0
    assert stats["totalpnlpercentage"] == 20.0
