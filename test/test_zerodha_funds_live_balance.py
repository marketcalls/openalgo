"""
Zerodha availablecash is Kite's live cash balance (#2137).

Kite's /user/margins carries available.live_balance, documented as "Current
available balance" and shown on the Kite Funds page as "Available cash". The
adapter derived availablecash as net + debits - collateral (#1582). Kite's net
is cash + collateral - debits, so that always returned available.cash, the
start-of-day balance plus same-day pay-in, and never moved as margin was
blocked.

Each case is a real /user/margins equity segment:

- an equity account with 11.40 blocked: Kite showed 583.50 available cash
  while OpenAlgo reported 594.90;
- the account in #1582, whose F&O margin all came from collateral, so its live
  balance equals its cash and the reporter expected 349513.70;
- the two same-day snapshots in the #1582 discussion, with an F&O position
  open (live cash 21984.56) and after the exit (411415.40), where OpenAlgo
  reported the opening balance 408451.40 both times.
"""

from types import SimpleNamespace

import pytest

import broker.zerodha.api.funds as funds
from broker.zerodha.api import read_request

EMPTY_SEGMENT = {
    "enabled": True,
    "net": 0,
    "available": {
        "adhoc_margin": 0,
        "cash": 0,
        "opening_balance": 0,
        "live_balance": 0,
        "collateral": 0,
        "intraday_payin": 0,
    },
    "utilised": {"debits": 0},
}

EQUITY_MARGIN_IN_USE = {
    "enabled": True,
    "net": 593.14145,
    "available": {
        "adhoc_margin": 0,
        "cash": 594.9,
        "opening_balance": 594.9,
        "live_balance": 583.5,
        "collateral": 9.64145,
        "intraday_payin": 0,
    },
    "utilised": {"debits": 11.4, "stock_collateral": 9.64145},
}

ISSUE_1582 = {
    "enabled": True,
    "net": 3155235,
    "available": {
        "adhoc_margin": 0,
        "cash": 349513.7,
        "opening_balance": 349513.7,
        "live_balance": 349513.7,
        "collateral": 3136436.5,
        "intraday_payin": 0,
    },
    "utilised": {"debits": 330715.2, "span": 205624, "exposure": 125091.2},
}

FNO_OPEN = {
    "enabled": True,
    "net": 117047.04,
    "available": {
        "opening_balance": 408451.4,
        "live_balance": 21984.56,
        "collateral": 485273.32,
    },
    "utilised": {"debits": 776677.68},
}

FNO_EXITED = {
    "enabled": True,
    "net": 896688.72,
    "available": {
        "opening_balance": 408451.4,
        "live_balance": 411415.4,
        "collateral": 485273.32,
    },
    "utilised": {"debits": -2964},
}


def _funds(monkeypatch, equity, commodity=EMPTY_SEGMENT):
    """get_margin_data against one /user/margins reply and an empty position book."""

    class Resp:
        def __init__(self, payload):
            self._payload = payload

        def raise_for_status(self):
            return None

        def json(self):
            return self._payload

    def get(url, headers=None, **kw):
        if "user/margins" in url:
            return Resp({"status": "success", "data": {"equity": equity, "commodity": commodity}})
        if "portfolio/positions" in url:
            return Resp({"status": "success", "data": {"net": [], "day": []}})
        raise AssertionError(f"unexpected url {url}")

    client = SimpleNamespace(get=get, timeout=None)
    monkeypatch.setattr(funds, "get_httpx_client", lambda: client)
    monkeypatch.setattr(read_request, "get_read_httpx_client", lambda: client)
    return funds.get_margin_data("k:t")


@pytest.mark.parametrize(
    ("equity", "expected"),
    [
        (EQUITY_MARGIN_IN_USE, "583.50"),
        (ISSUE_1582, "349513.70"),
        (FNO_OPEN, "21984.56"),
        (FNO_EXITED, "411415.40"),
    ],
    ids=["equity_margin_in_use", "issue_1582", "fno_position_open", "fno_position_exited"],
)
def test_availablecash_is_kite_live_balance(monkeypatch, equity, expected):
    assert _funds(monkeypatch, equity)["availablecash"] == expected


def test_availablecash_moves_with_margin_use(monkeypatch):
    # The opening balance is the same in both snapshots; the cash is not.
    opened = _funds(monkeypatch, FNO_OPEN)["availablecash"]
    exited = _funds(monkeypatch, FNO_EXITED)["availablecash"]

    assert opened != exited
    assert "408451.40" not in (opened, exited)


def test_collateral_and_used_margin_unchanged(monkeypatch):
    data = _funds(monkeypatch, EQUITY_MARGIN_IN_USE)

    assert data["collateral"] == "9.64"
    assert data["utiliseddebits"] == "11.40"


def test_commodity_live_balance_is_added(monkeypatch):
    commodity = {
        **EMPTY_SEGMENT,
        "available": {**EMPTY_SEGMENT["available"], "live_balance": 1000.25},
    }

    assert _funds(monkeypatch, EQUITY_MARGIN_IN_USE, commodity)["availablecash"] == "1583.75"
