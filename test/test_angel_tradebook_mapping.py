"""Angel One trade book mapping.

Angel's trade book carries a fill's quantity as ``fillsize`` and sends no
``quantity`` field, so reading ``quantity`` reported every Angel fill as 0.
"""

from broker.angel.mapping.order_data import transform_tradebook_data


def _angel_fill(**fields):
    # The shape of one getTradeBook row as Angel sent it on 2026-12-21.
    row = {
        "tradingsymbol": "NIFTY22DEC2625600CE",
        "exchange": "NFO",
        "producttype": "MIS",
        "transactiontype": "BUY",
        "fillsize": "65",
        "fillprice": 93.25,
        "tradevalue": 6061.25,
        "orderid": "261221000000001",
        "filltime": "10:55:41",
    }
    row.update(fields)
    return row


def test_a_fill_reports_its_fillsize_as_the_quantity():
    [trade] = transform_tradebook_data([_angel_fill()])
    assert trade["quantity"] == 65
    assert trade["average_price"] == 93.25
    assert trade["orderid"] == "261221000000001"


def test_a_numeric_fillsize_is_kept_as_a_whole_number():
    [trade] = transform_tradebook_data([_angel_fill(fillsize=130)])
    assert trade["quantity"] == 130


def test_a_row_with_only_quantity_still_reads_it():
    row = _angel_fill(quantity="30")
    del row["fillsize"]
    [trade] = transform_tradebook_data([row])
    assert trade["quantity"] == 30
