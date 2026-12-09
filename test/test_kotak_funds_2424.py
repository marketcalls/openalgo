"""Kotak availablecash is the cash free for new orders (#2224, #2424).

/quick/user/limits reports the start-of-day cash balance as "CollateralValue",
the day's deposits and withdrawals as "RmsPayInAmt" / "RmsPayOutAmt" until they
settle, the margin from pledged shares as "Collateral", the margin in use as
"MarginUsed", and the Kotak app's "Available" as

    Net = CollateralValue + RmsPayInAmt - RmsPayOutAmt + Collateral - MarginUsed

availablecash was CollateralValue alone, so a same-day deposit was missing
(#2224: 1,040 where Kotak had 3,01,040; #2424: 74.58 where the app showed over
10,000) and the figure never dropped when margin was blocked, which
docs/api/account-services/funds.md and QA check FN-03 require. It is now
Net - Collateral.

Each case is a measured reply: the #2224 deposit, a same-day Rs 200 deposit,
a reply with margin in use (the Kotak app showed Cash balance 141 and
Available 136.22), and the pledged account recorded when #1955 made
availablecash cash only.
"""

import json
from types import SimpleNamespace

import pytest

import broker.kotak.api.funds as funds

AUTH = "session:::sid:::https://e41.kotaksecurities.com:::access"


def _limits(**fields):
    base = {
        "stat": "Ok",
        "stCode": 200,
        "CollateralValue": "0",
        "Collateral": "0",
        "MarginUsed": "0",
        "RmsPayInAmt": "0",
        "RmsPayOutAmt": "0",
        "Net": "0",
        "UnrealizedMtomPrsnt": "0",
        "RealizedMtomPrsnt": "0",
    }
    base.update(fields)
    return base


DEPOSIT_2224 = _limits(CollateralValue=1040, Net=301040, RmsPayInAmt=300000)
DEPOSIT_200 = _limits(CollateralValue="0", Net="200", RmsPayInAmt="200")
MARGIN_IN_USE = _limits(CollateralValue="141", MarginUsed="4.756", Net="136.244")
PLEDGED_1955 = _limits(
    CollateralValue="179542.8", Collateral="222565.5", MarginUsed="0.2", Net="402108.1"
)
NO_MOVEMENT = _limits(CollateralValue="141", Net="141")


def _funds(monkeypatch, reply):
    calls = []

    def post(url, headers=None, content=None, **kw):
        calls.append(url)
        return SimpleNamespace(status_code=200, text=json.dumps(reply))

    monkeypatch.setattr(funds, "get_httpx_client", lambda: SimpleNamespace(post=post))
    data = funds.get_margin_data(AUTH)
    assert calls == ["https://e41.kotaksecurities.com/quick/user/limits"]
    return data


@pytest.mark.parametrize(
    ("reply", "expected"),
    [
        (DEPOSIT_2224, "301040.00"),
        (DEPOSIT_200, "200.00"),
        (MARGIN_IN_USE, "136.24"),
        (PLEDGED_1955, "179542.60"),
        (NO_MOVEMENT, "141.00"),
    ],
    ids=["deposit_2224", "deposit_200", "margin_in_use", "pledged_1955", "no_movement"],
)
def test_availablecash_is_net_minus_collateral(monkeypatch, reply, expected):
    assert _funds(monkeypatch, reply)["availablecash"] == expected


def test_same_day_deposit_is_counted(monkeypatch):
    # The bug in #2224 and #2424: the deposit sat in RmsPayInAmt and was dropped.
    assert _funds(monkeypatch, DEPOSIT_2224)["availablecash"] != "1040.00"


def test_availablecash_drops_by_the_margin_in_use(monkeypatch):
    # FN-03: blocking margin lowers availablecash by a comparable amount.
    data = _funds(monkeypatch, MARGIN_IN_USE)
    assert float(data["availablecash"]) == pytest.approx(141 - 4.756, abs=0.01)
    assert data["utiliseddebits"] == "4.76"


def test_collateral_stays_out_of_availablecash(monkeypatch):
    # #1955: pledged-share margin is its own field, never part of cash.
    data = _funds(monkeypatch, PLEDGED_1955)
    assert data["collateral"] == "222565.50"
    assert float(data["availablecash"]) < 179542.8


def test_withdrawal_is_taken_off(monkeypatch):
    reply = _limits(CollateralValue="1000", RmsPayOutAmt="300", Net="700")
    assert _funds(monkeypatch, reply)["availablecash"] == "700.00"
