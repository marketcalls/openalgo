"""Funds for the ICICI Direct account, from Breeze's funds call.

A funds read that fails is refused. It is never reported as zero cash, because
a zero would tell the trader the account is empty and would gate nothing on a
real figure.
"""

from typing import Any

from broker.icicidirect.api.baseurl import signed_request
from broker.icicidirect.api.errors import BreezeError
from broker.icicidirect.mapping.numbers import parse_number
from broker.icicidirect.mapping.order_data import reply_rows

FUNDS_UNREADABLE = "ICICI Direct did not return your funds. Try again shortly."


def get_margin_data(auth_token: str) -> dict[str, str]:
    """The cash available to trade and the cash blocked by trades, as the funds page reads them."""
    reply = signed_request("GET", "funds", auth_token, {})
    rows = reply_rows(reply.get("Success"))
    if not rows:
        raise BreezeError(FUNDS_UNREADABLE)
    row: dict[str, Any] = rows[0]
    available = parse_number(row.get("unallocated_balance"))
    blocked = parse_number(row.get("block_by_trade_balance"))
    if available is None or blocked is None:
        raise BreezeError(FUNDS_UNREADABLE)
    return {
        "availablecash": f"{available:.2f}",
        "utiliseddebits": f"{blocked:.2f}",
    }
