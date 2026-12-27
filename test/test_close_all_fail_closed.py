"""Close all must not report success when the book or a square-off failed.

close_position_service treats any plugin HTTP 200 as every position closed.
A failed position read used to look like an empty book, and a refused exit
order used to be ignored, so emergency square-off and EOD scripts saw green
success while live positions stayed open.
"""

from __future__ import annotations

import importlib
from collections.abc import Callable
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any

import pytest

from utils.position_read import (
    PositionReadError,
    close_all_outcome,
    close_all_unread,
    read_close_all_book,
    square_off_failure,
    unresolved_square_off,
)


class _Ok:
    status = 200
    status_code = 200


class _Refused:
    status = 400
    status_code = 400


def _accepted(payload, auth):
    return _Ok(), {"status": "success"}, "OID1"


def _rejected(payload, auth):
    return _Refused(), {"status": "error", "message": "RMS refused the order"}, None


@dataclass
class Case:
    broker: str
    held: Any
    empty: Any
    failed: Any
    fetch: str = "get_positions"
    patches: dict[str, Callable] = field(default_factory=dict)
    resolves_symbol: bool = True


def _xts(qty):
    rows = []
    if qty is not None:
        rows = [
            {
                "Quantity": str(qty),
                "ExchangeSegment": "NSECM",
                "ExchangeInstrumentId": 3045,
                "ExchangeInstrumentID": 3045,
                "ProductType": "MIS",
            }
        ]
    return {"type": "success", "result": {"positionList": rows}}


XTS_ERROR = {"type": "error", "description": "Invalid Token", "result": {}}


def _noren(qty):
    if qty is None:
        return {"stat": "Not_Ok", "emsg": "no data"}
    return [
        {
            "stat": "Ok",
            "tsym": "SBIN-EQ",
            "exch": "NSE",
            "prd": "I",
            "netqty": str(qty),
            "token": "3045",
        }
    ]


NOREN_ERROR = {"stat": "Not_Ok", "emsg": "Session Expired"}


CASES = [
    Case(
        "dhan",
        held=[
            {
                "securityId": "3045",
                "exchangeSegment": "NSE_EQ",
                "productType": "INTRADAY",
                "netQty": 10,
            }
        ],
        empty=[],
        failed=None,
        patches={"get_symbol": lambda token, exchange: "SBIN"},
    ),
    Case(
        "dhan_sandbox",
        held=[
            {
                "securityId": "3045",
                "exchangeSegment": "NSE_EQ",
                "productType": "INTRADAY",
                "netQty": 10,
            }
        ],
        empty=[],
        failed=None,
        patches={"get_symbol": lambda token, exchange: "SBIN"},
    ),
    Case(
        "angel",
        held={
            "status": True,
            "data": [
                {
                    "symboltoken": "3045",
                    "exchange": "NSE",
                    "producttype": "INTRADAY",
                    "netqty": "10",
                }
            ],
        },
        empty={"status": True, "data": []},
        failed={"status": False, "message": "Invalid Token"},
        patches={"get_symbol": lambda token, exchange: "SBIN"},
    ),
    Case(
        "zerodha",
        held={
            "status": "success",
            "data": {
                "net": [
                    {
                        "tradingsymbol": "SBIN",
                        "exchange": "NSE",
                        "product": "MIS",
                        "quantity": 10,
                    }
                ]
            },
        },
        empty={"status": "success", "data": {"net": []}},
        failed={"status": "error", "message": "TokenException"},
        patches={"get_oa_symbol": lambda symbol, exchange: "SBIN"},
    ),
    Case(
        "aliceblue",
        held=[{"Netqty": "10", "Tsym": "SBIN-EQ", "Exchange": "NSE", "Pcode": "MIS"}],
        empty=[],
        failed={"stat": "Not_Ok", "emsg": "Session Expired"},
        patches={"get_oa_symbol": lambda symbol, exchange: "SBIN"},
    ),
    Case(
        "upstox",
        held={
            "status": "success",
            "data": [
                {
                    "quantity": 10,
                    "instrument_token": "NSE_EQ|3045",
                    "exchange": "NSE",
                    "product": "I",
                }
            ],
        },
        empty={"status": "success", "data": []},
        failed={"status": "error", "message": "Invalid token"},
        patches={"get_symbol": lambda token, exchange: "SBIN"},
    ),
    Case(
        "fivepaisa",
        held={
            "head": {"statusDescription": "Success"},
            "body": {
                "Status": 0,
                "NetPositionDetail": [
                    {
                        "ScripCode": 3045,
                        "Exch": "N",
                        "ExchType": "C",
                        "OrderFor": "I",
                        "NetQty": 10,
                    }
                ],
            },
        },
        empty={
            "head": {"statusDescription": "Success"},
            "body": {"Status": 0, "NetPositionDetail": []},
        },
        failed={"head": {"statusDescription": "Invalid Session"}, "body": None},
        fetch="_request_positions",
        patches={"get_symbol": lambda token, exchange: "SBIN"},
    ),
    Case(
        "flattrade",
        held=_noren(10),
        empty=_noren(None),
        failed=NOREN_ERROR,
        patches={"get_symbol": lambda token, exchange: "SBIN"},
    ),
    Case(
        "shoonya",
        held=_noren(10),
        empty=_noren(None),
        failed=NOREN_ERROR,
        patches={"get_symbol": lambda token, exchange: "SBIN"},
    ),
    Case(
        "zebu",
        held=_noren(10),
        empty=_noren(None),
        failed=NOREN_ERROR,
        patches={"get_symbol": lambda token, exchange: "SBIN"},
    ),
    Case(
        "tradesmart",
        held=_noren(10),
        empty=_noren(None),
        failed=NOREN_ERROR,
        patches={"get_symbol": lambda token, exchange: "SBIN"},
    ),
    Case(
        "kotak",
        held={
            "stat": "Ok",
            "data": [
                {
                    "tok": "3045",
                    "exSeg": "nse_cm",
                    "prod": "MIS",
                    "flBuyQty": "10",
                    "flSellQty": "0",
                    "cfBuyQty": "0",
                    "cfSellQty": "0",
                }
            ],
        },
        empty={"stat": "Ok", "data": []},
        failed={"stat": "Not_Ok", "emsg": "Invalid session"},
        patches={"get_symbol": lambda token, exchange: "SBIN"},
    ),
    Case(
        "mstock",
        held={
            "status": True,
            "data": [
                {
                    "symboltoken": "3045",
                    "exchange": "NSE",
                    "producttype": "INTRADAY",
                    "netqty": "10",
                }
            ],
        },
        empty={"status": True, "data": []},
        failed={"status": False, "message": "Invalid token"},
        patches={"get_symbol": lambda token, exchange: "SBIN"},
    ),
    Case(
        "motilal",
        held={
            "status": "SUCCESS",
            "data": [
                {
                    "symboltoken": 3045,
                    "exchange": "NSE",
                    "productname": "VALUEPLUS",
                    "buyquantity": 10,
                    "sellquantity": 0,
                }
            ],
        },
        empty={"status": "SUCCESS", "data": []},
        failed={"status": "FAILURE", "message": "Invalid Auth Token"},
        patches={"get_symbol": lambda token, exchange: "SBIN"},
    ),
    Case(
        "arrow",
        held={
            "status": "success",
            "data": [{"symbol": "SBIN-EQ", "exchange": "NSE", "product": "I", "qty": 10}],
        },
        empty={"status": "success", "data": []},
        failed={"status": "error", "message": "Invalid session"},
        patches={"get_oa_symbol": lambda symbol, exchange: "SBIN"},
    ),
    Case(
        "deltaexchange",
        held=[{"product_symbol": "BTCUSD", "product_id": "1", "size": 10}],
        empty=[],
        failed={"success": False},
        patches={"get_symbol": lambda token, exchange: "BTCUSD"},
    ),
    Case("iifl", held=_xts(10), empty=_xts(None), failed=XTS_ERROR, resolves_symbol=False),
    Case("compositedge", held=_xts(10), empty=_xts(None), failed=XTS_ERROR, resolves_symbol=False),
    Case("jainamxts", held=_xts(10), empty=_xts(None), failed=XTS_ERROR, resolves_symbol=False),
    Case("wisdom", held=_xts(10), empty=_xts(None), failed=XTS_ERROR, resolves_symbol=False),
    Case("fivepaisaxts", held=_xts(10), empty=_xts(None), failed=XTS_ERROR, resolves_symbol=False),
    Case("rmoney", held=_xts(10), empty=_xts(None), failed=XTS_ERROR, resolves_symbol=False),
    Case(
        "ibulls",
        held=_xts(10),
        empty=_xts(None),
        failed=XTS_ERROR,
        resolves_symbol=False,
        patches={"get_symbol": lambda token, exchange: None},
    ),
    Case(
        "indmoney",
        held=[{"security_id": "3045", "net_qty": 10, "exchange": "NSE", "product": "INTRADAY"}],
        empty=[],
        failed={"status": "error"},
        patches={
            "get_symbol": lambda token, exchange: "SBIN",
            "_position_exchange": lambda position: "NSE",
            "map_product_to_openalgo": lambda product, exchange: "MIS",
        },
    ),
    Case(
        "definedge",
        held={
            "status": "SUCCESS",
            "positions": [
                {
                    "tradingsymbol": "SBIN-EQ",
                    "exchange": "NSE",
                    "product_type": "INTRADAY",
                    "net_quantity": "10",
                }
            ],
        },
        empty={"status": "SUCCESS", "positions": []},
        failed={"status": "ERROR", "message": "Session expired"},
        patches={"get_oa_symbol": lambda symbol, exchange: "SBIN"},
    ),
    Case(
        "firstock",
        held={
            "status": "success",
            "data": [
                {
                    "token": "3045",
                    "exchange": "NSE",
                    "product": "I",
                    "netQuantity": "10",
                }
            ],
        },
        empty={"status": "success", "data": []},
        failed={"status": "failed", "error": {"message": "Invalid jKey"}},
        patches={"get_symbol": lambda token, exchange: "SBIN"},
    ),
    Case(
        "hdfcsecurities",
        held={
            "status": "success",
            "data": {
                "net": [
                    {
                        "security_id": "SBIN",
                        "exchange": "NSE",
                        "product": "INTRADAY",
                        "net_qty": 10,
                    }
                ]
            },
        },
        empty={"status": "success", "data": {"net": []}},
        failed={"status": "error", "message": "Session expired"},
        patches={"_position_symbol": lambda position: ("NSE", "SBIN")},
    ),
    Case(
        "tradejini",
        held={
            "status": "success",
            "data": [
                {
                    "token": "3045",
                    "exchange": "NSE",
                    "product": "MIS",
                    "netqty": 10,
                }
            ],
        },
        patches={"get_oa_symbol": lambda token, exchange: "SBIN"},
        empty={"status": "success", "data": []},
        failed={"status": "error", "message": "Invalid session"},
    ),
    Case(
        "samco",
        held=[
            {
                "tradingSymbol": "SBIN-EQ",
                "exchange": "NSE",
                "productCode": "MIS",
                "netQuantity": "10",
                "transactionType": "BUY",
            }
        ],
        empty=[],
        failed=None,
        fetch="_collect_open_positions",
        patches={"get_oa_symbol": lambda symbol, exchange: "SBIN"},
    ),
]


def _module(broker: str):
    return importlib.import_module(f"broker.{broker}.api.order_api")


def _install(monkeypatch, case: Case, book, place=_accepted, symbol="SBIN"):
    module = _module(case.broker)
    sent = []

    def fetch(*args, **kwargs):
        if case.broker == "samco":
            if book is None:
                return [], ["NET"]
            return book, []
        if case.broker == "groww":
            return book
        return book

    monkeypatch.setattr(module, case.fetch, fetch)
    for name, value in case.patches.items():
        monkeypatch.setattr(module, name, value)
    if case.resolves_symbol:
        if hasattr(module, "get_symbol") and "get_symbol" not in case.patches:
            monkeypatch.setattr(module, "get_symbol", lambda *a, **k: symbol)
        if hasattr(module, "get_oa_symbol") and "get_oa_symbol" not in case.patches:
            monkeypatch.setattr(module, "get_oa_symbol", lambda *a, **k: symbol)

    def record(payload, auth):
        sent.append(payload)
        return place(payload, auth)

    if hasattr(module, "place_order_api"):
        monkeypatch.setattr(module, "place_order_api", record)
    return module, sent


LOOPING = [case.broker for case in CASES]


def test_helpers_fail_closed_and_keep_a_clean_square_off():
    unread = close_all_unread(PositionReadError("dhan"))
    assert unread[1] == 502
    assert unread[0]["status"] == "error"

    book, error = read_close_all_book(
        "dhan", lambda: {"status": "error"}, lambda r: isinstance(r, list)
    )
    assert book is None
    assert error is not None
    assert error[1] == 502

    assert square_off_failure(_Ok(), {"status": "success"}, "OID1") is None
    assert square_off_failure(_Refused(), {"message": "RMS refused the order"}, None) == (
        "RMS refused the order"
    )
    assert "3045" in unresolved_square_off("3045", "NSE")

    assert close_all_outcome([]) == (
        {"status": "success", "message": "All Open Positions SquaredOff"},
        200,
    )
    body, status = close_all_outcome(["SBIN (NSE): RMS refused the order"])
    assert status == 500
    assert body["status"] == "error"
    assert "SBIN" in body["message"]
    assert "still" in body["message"]


@pytest.mark.parametrize("broker", LOOPING)
def test_a_failed_position_read_is_not_reported_as_flat(monkeypatch, broker):
    case = next(item for item in CASES if item.broker == broker)
    module, sent = _install(monkeypatch, case, case.failed)

    body, status = module.close_all_positions("key", "token")

    assert sent == []
    assert status != 200
    assert status >= 400
    message = (body.get("message") or "").lower()
    assert "no open positions" not in message
    assert body.get("status") == "error" or "could not" in message or "failed" in message


@pytest.mark.parametrize("broker", LOOPING)
def test_an_empty_book_is_still_success(monkeypatch, broker):
    case = next(item for item in CASES if item.broker == broker)
    module, sent = _install(monkeypatch, case, case.empty)

    body, status = module.close_all_positions("key", "token")

    assert sent == []
    assert status == 200
    text = (body.get("message") or "").lower()
    assert "no open position" in text or "no positions" in text


@pytest.mark.parametrize("broker", LOOPING)
def test_a_rejected_exit_is_not_reported_as_squared_off(monkeypatch, broker):
    case = next(item for item in CASES if item.broker == broker)
    module, sent = _install(monkeypatch, case, case.held, place=_rejected)

    body, status = module.close_all_positions("key", "token")

    assert sent, "the square-off order should still be attempted"
    assert status != 200
    assert body["status"] == "error"
    assert (
        "still" in body["message"].lower()
        or "failed" in body["message"].lower()
        or "not" in body["message"].lower()
    )


@pytest.mark.parametrize("broker", LOOPING)
def test_a_clean_square_off_still_reports_success(monkeypatch, broker):
    case = next(item for item in CASES if item.broker == broker)
    module, sent = _install(monkeypatch, case, case.held, place=_accepted)

    body, status = module.close_all_positions("key", "token")

    assert sent
    assert status == 200
    assert body.get("status") in (None, "success")
    assert (
        "squared" in (body.get("message") or "").lower()
        or "closed" in (body.get("message") or "").lower()
    )


SYMBOL_BROKERS = [
    case.broker
    for case in CASES
    if case.resolves_symbol and case.broker not in {"hdfcsecurities", "deltaexchange"}
]


@pytest.mark.parametrize("broker", SYMBOL_BROKERS)
def test_an_unresolved_symbol_is_not_reported_as_squared_off(monkeypatch, broker):
    case = next(item for item in CASES if item.broker == broker)
    module, sent = _install(monkeypatch, case, case.held, place=_accepted, symbol=None)
    if hasattr(module, "get_symbol"):
        monkeypatch.setattr(module, "get_symbol", lambda *a, **k: None)
    if hasattr(module, "get_oa_symbol"):
        monkeypatch.setattr(module, "get_oa_symbol", lambda *a, **k: None)

    body, status = module.close_all_positions("key", "token")

    assert sent == []
    assert status != 200
    assert body["status"] == "error"


def test_groww_failed_and_partial_reads_are_not_flat(monkeypatch):
    import broker.groww.api.order_api as groww

    sent = []

    def accept(payload, auth):
        sent.append(payload)
        return _accepted(payload, auth)

    monkeypatch.setattr(groww, "place_order_api", accept)

    monkeypatch.setattr(
        groww,
        "get_positions",
        lambda *a, **k: ({"status": "error", "message": "Invalid token", "data": []}, 502),
    )
    body, status = groww.close_all_positions("key", "token")
    assert sent == []
    assert status == 502
    assert body["status"] == "error"

    monkeypatch.setattr(
        groww,
        "get_positions",
        lambda *a, **k: (
            {"status": "success", "data": [], "failed_segments": ["FNO"]},
            200,
        ),
    )
    body, status = groww.close_all_positions("key", "token")
    assert sent == []
    assert status == 502

    monkeypatch.setattr(
        groww,
        "get_positions",
        lambda *a, **k: ({"status": "success", "data": []}, 200),
    )
    body, status = groww.close_all_positions("key", "token")
    assert status == 200

    held = {
        "status": "success",
        "data": [
            {
                "symbol": "SBIN",
                "exchange": "NSE",
                "product": "MIS",
                "net_quantity": 10,
            }
        ],
    }
    monkeypatch.setattr(groww, "get_positions", lambda *a, **k: (held, 200))
    monkeypatch.setattr(groww, "place_order_api", lambda payload, auth: _rejected(payload, auth))
    body, status = groww.close_all_positions("key", "token")
    assert status == 500
    assert body["status"] == "error"

    monkeypatch.setattr(groww, "place_order_api", lambda payload, auth: _accepted(payload, auth))
    body, status = groww.close_all_positions("key", "token")
    assert status == 200


def test_fyers_error_under_http_200_is_not_success(monkeypatch):
    import broker.fyers.api.order_api as fyers

    class Reply:
        status_code = 200

        def json(self):
            return {"s": "error", "message": "Could not authenticate the user"}

    monkeypatch.setattr(
        fyers,
        "get_httpx_client",
        lambda: SimpleNamespace(request=lambda *a, **k: Reply()),
    )
    monkeypatch.setenv("BROKER_API_KEY", "key")

    body, status = fyers.close_all_positions("key", "token")
    assert status != 200
    assert body["status"] == "error"

    class OkReply:
        status_code = 200

        def json(self):
            return {"s": "ok"}

    monkeypatch.setattr(
        fyers,
        "get_httpx_client",
        lambda: SimpleNamespace(request=lambda *a, **k: OkReply()),
    )
    body, status = fyers.close_all_positions("key", "token")
    assert status == 200
    assert body["status"] == "success"
