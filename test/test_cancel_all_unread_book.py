"""Cancel all must never report a false success after an unreadable order book.

The broker tests use the real plugin implementations with the shared HTTP
transport mocked. No broker account, credentials, order, or network is used.
Plugin exceptions remain ordinary service errors; the invariant here is only
that an unreadable book must not become HTTP 200 with two empty result lists.
"""

import importlib
import os
from types import SimpleNamespace

import httpx
import pytest
from scalping_desk import fake_sleep_here, use_network

import services.cancel_all_order_service as service
from events import OrderFailedEvent
from utils.httpx_client import get_httpx_client

BROKERS = sorted(
    name
    for name in os.listdir("broker")
    if os.path.exists(os.path.join("broker", name, "api", "order_api.py"))
)


def _failure(status: int | None, body: dict | None = None):
    def handle(request: httpx.Request) -> httpx.Response:
        if status is None:
            raise httpx.ReadTimeout("timed out", request=request)
        return httpx.Response(
            status,
            json=body
            or {
                "status": "error",
                "stat": "Not_Ok",
                "type": "error",
                "s": "error",
                "message": "Invalid Token",
                "emsg": "Session Expired",
            },
        )

    return handle


def _run(monkeypatch, broker: str, handle):
    fake_sleep_here(monkeypatch, lambda _seconds: None)
    use_network(monkeypatch, handle)
    monkeypatch.setenv("BROKER_API_KEY", "abc123" if broker == "tradejini" else "k:::k")
    monkeypatch.setenv("BROKER_API_SECRET", "secret")
    monkeypatch.setattr(service, "get_analyze_mode", lambda: False)
    monkeypatch.setattr(service.bus, "publish", lambda _event: None)
    module = importlib.import_module(f"broker.{broker}.api.order_api")
    monkeypatch.setattr(service, "import_broker_module", lambda _name: module)

    # A few plugins validate token shape before reaching their order-book call.
    parts = {"definedge": 3, "nuvama": 6}.get(broker, 4)
    auth = ":::".join(["tok"] * parts)
    return service.cancel_all_orders_with_auth({}, auth, broker, {"apikey": "k"})


@pytest.mark.parametrize("status", [401, 500, 200, None])
@pytest.mark.parametrize("broker", BROKERS)
def test_unread_order_book_is_never_reported_as_success(monkeypatch, broker, status):
    # Do not catch plugin exceptions: an implementation crash must fail this test.
    ok, response, code = _run(monkeypatch, broker, _failure(status))
    assert not (
        ok
        and code == 200
        and not response["canceled_orders"]
        and not response["failed_cancellations"]
    ), ("unreadable order book became a false success", broker, status, response)


def _run_fake_broker(monkeypatch, status: int, body: object, make_request: bool = True):
    events: list[object] = []
    calls: list[int] = []

    fake_sleep_here(monkeypatch, lambda _seconds: None)
    use_network(monkeypatch, lambda request: httpx.Response(status, json=body))
    monkeypatch.setattr(service, "get_analyze_mode", lambda: False)
    monkeypatch.setattr(service.bus, "publish", events.append)

    def cancel_all_orders_api(_data, _auth):
        if make_request:
            response = get_httpx_client().get("https://broker.test/orders")
            calls.append(response.status_code)
        return [], []

    monkeypatch.setattr(
        service,
        "import_broker_module",
        lambda _name: SimpleNamespace(cancel_all_orders_api=cancel_all_orders_api),
    )
    result = service.cancel_all_orders_with_auth({}, "token", "fake", {"apikey": "k"})
    return result, calls, events


def test_service_returns_exact_502_and_failure_event_for_unread_book(monkeypatch):
    (ok, response, code), calls, events = _run_fake_broker(
        monkeypatch,
        401,
        {"status": "error", "message": "Invalid Token"},
    )

    assert calls == [401]
    assert (ok, code) == (False, 502)
    assert response == {
        "status": "error",
        "message": (
            "OpenAlgo could not read your order book from fake, "
            "so open orders may not have been cancelled. Check your orders and try again."
        ),
    }
    assert sum(isinstance(event, OrderFailedEvent) for event in events) == 1


def test_service_keeps_success_for_a_real_empty_book(monkeypatch):
    (ok, response, code), calls, events = _run_fake_broker(monkeypatch, 200, [])

    assert calls == [200]
    assert (ok, code) == (True, 200)
    assert response["canceled_orders"] == []
    assert response["failed_cancellations"] == []
    assert not any(isinstance(event, OrderFailedEvent) for event in events)


def test_service_documents_shared_client_limitation(monkeypatch):
    (ok, response, code), calls, events = _run_fake_broker(
        monkeypatch,
        401,
        {"status": "error"},
        make_request=False,
    )

    assert calls == []
    assert (ok, code) == (True, 200)
    assert response["canceled_orders"] == []
    assert not any(isinstance(event, OrderFailedEvent) for event in events)


@pytest.mark.parametrize(
    "broker, body",
    [
        ("angel", {"status": True, "message": "SUCCESS", "data": []}),
        ("upstox", {"status": "success", "data": []}),
        ("zerodha", {"status": "success", "data": []}),
        ("dhan", []),
        ("fyers", {"s": "ok", "code": 200, "orderBook": []}),
    ],
)
def test_successful_empty_order_book_is_still_success(monkeypatch, broker, body):
    ok, response, code = _run(monkeypatch, broker, lambda _request: httpx.Response(200, json=body))

    assert (ok, code) == (True, 200), response
    assert response["canceled_orders"] == []


@pytest.mark.parametrize(
    "broker, status, body",
    [
        ("aliceblue", 200, {"status": "Not_Ok", "message": "EC916"}),
        ("aliceblue", 200, {"status": "Not_Ok", "message": "EC938"}),
        (
            "nuvama",
            222,
            {"error": {"errCd": "ETRD0007", "errMsg": "No order records found"}},
        ),
        ("tradejini", 200, {"s": "no-data"}),
    ],
)
def test_source_defined_empty_order_book_shape_is_still_success(monkeypatch, broker, status, body):

    ok, response, code = _run(
        monkeypatch, broker, lambda _request: httpx.Response(status, json=body)
    )

    assert (ok, code) == (True, 200), response
    assert response["canceled_orders"] == []


@pytest.mark.parametrize(
    "broker, status, body",
    [
        ("aliceblue", 200, {"status": "Not_Ok", "message": "EC915"}),
        ("aliceblue", 401, {"status": "Not_Ok", "message": "EC916"}),
        (
            "nuvama",
            222,
            {"error": {"errCd": "AUTH001", "errMsg": "Invalid session"}},
        ),
    ],
)
def test_unknown_order_book_error_shape_still_fails_closed(monkeypatch, broker, status, body):
    ok, response, code = _run(
        monkeypatch, broker, lambda _request: httpx.Response(status, json=body)
    )

    assert (ok, code) == (False, 502), response


def test_real_open_order_is_still_cancelled(monkeypatch):
    def handle(request: httpx.Request) -> httpx.Response:
        rows = [{"orderid": "1", "status": "open"}]
        return httpx.Response(200, json={"status": True, "data": rows})

    ok, response, code = _run(monkeypatch, "angel", handle)

    assert (ok, code) == (True, 200), response
    assert response["canceled_orders"] == ["1"]
