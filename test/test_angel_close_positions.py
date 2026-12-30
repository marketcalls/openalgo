"""Closing every Angel One position must not report success for positions it did not close (#2970)."""

from broker.angel.api import order_api


class FakeResponse:
    def __init__(self, status):
        self.status = status


def position(token, exchange, netqty, producttype="INTRADAY"):
    return {
        "symboltoken": token,
        "exchange": exchange,
        "netqty": str(netqty),
        "producttype": producttype,
    }


def run(monkeypatch, positions_response, symbols=None, results=None):
    """Run close_all_positions with the broker calls stubbed, and return its answer and the orders sent."""
    sent = []
    symbols = symbols or {}
    results = results or {}

    def fake_get_symbol(token, exchange):
        return symbols.get(token, f"SYM{token}")

    def fake_place_order(payload, _auth):
        sent.append(payload)
        status, orderid = results.get(payload["symbol"], (200, "oid-1"))
        message = "" if status == 200 else "rejected by the broker"
        return FakeResponse(status), {"status": status == 200, "message": message}, orderid

    monkeypatch.setattr(order_api, "get_positions", lambda _auth: positions_response)
    monkeypatch.setattr(order_api, "get_symbol", fake_get_symbol)
    monkeypatch.setattr(order_api, "place_order_api", fake_place_order)
    monkeypatch.setattr(order_api, "reverse_map_product_type", lambda product: "MIS")
    return order_api.close_all_positions("api-key", "auth-token"), sent


def test_a_book_that_cannot_be_read_closes_nothing(monkeypatch):
    response, sent = run(monkeypatch, {"status": "error", "message": "Invalid JSON response (HTTP 502)"})
    body, code = response
    assert code == 502
    assert body["status"] == "error"
    assert "Invalid JSON response" in body["message"]
    assert sent == []


def test_a_refused_book_read_closes_nothing(monkeypatch):
    response, sent = run(monkeypatch, {"status": False, "message": "Access denied", "data": []})
    assert response[1] == 502
    assert sent == []


def test_a_missing_book_closes_nothing(monkeypatch):
    response, sent = run(monkeypatch, {"status": True, "message": "ok", "data": None})
    assert response[1] == 502
    assert sent == []


def test_an_empty_book_is_a_success(monkeypatch):
    body, code = run(monkeypatch, {"status": True, "message": "ok", "data": []})[0]
    assert (body["message"], code) == ("No Open Positions Found", 200)


def test_every_accepted_exit_is_a_success(monkeypatch):
    book = {"status": True, "message": "ok", "data": [position("3045", "NSE", 10), position("1", "BSE", -5)]}
    response, sent = run(monkeypatch, book)
    body, code = response
    assert (body["message"], code) == ("All Open Positions SquaredOff", 200)
    assert [(order["symbol"], order["action"], order["quantity"]) for order in sent] == [
        ("SYM3045", "SELL", "10"),
        ("SYM1", "BUY", "5"),
    ]


def test_a_rejected_exit_fails_the_call_and_names_the_position(monkeypatch):
    book = {
        "status": True,
        "message": "ok",
        "data": [position("3045", "NSE", 10), position("1", "BSE", -5)],
    }
    response, sent = run(monkeypatch, book, results={"SYM3045": (500, None)})
    body, code = response
    assert code == 500
    assert body["status"] == "error"
    assert body["failed_positions"] == [
        {"symbol": "SYM3045", "exchange": "NSE", "reason": "rejected by the broker"}
    ]
    # The other position was still attempted rather than skipped.
    assert [order["symbol"] for order in sent] == ["SYM3045", "SYM1"]


def test_an_exit_without_an_order_id_is_not_confirmed(monkeypatch):
    book = {"status": True, "message": "ok", "data": [position("3045", "NSE", 10)]}
    response, _sent = run(monkeypatch, book, results={"SYM3045": (200, "")})
    body, code = response
    assert code == 500
    assert body["failed_positions"][0]["symbol"] == "SYM3045"


def test_a_position_without_an_openalgo_symbol_is_reported_and_not_sent(monkeypatch):
    book = {"status": True, "message": "ok", "data": [position("9999", "NSE", 10)]}
    response, sent = run(monkeypatch, book, symbols={"9999": None})
    body, code = response
    assert code == 500
    assert sent == []
    assert body["failed_positions"][0]["symboltoken"] == "9999"


def test_a_flat_position_is_skipped(monkeypatch):
    book = {"status": True, "message": "ok", "data": [position("3045", "NSE", 0)]}
    response, sent = run(monkeypatch, book)
    assert response[1] == 200
    assert sent == []
