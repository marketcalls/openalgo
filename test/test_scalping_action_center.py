"""Scalping Terminal orders are sent to the pipe they were decided for, never queued.

With the API key in Semi-Auto (Action Center) order mode, place_order and
split_order queue an API-key order and answer success with a pending id. The
terminal sent everything that way, so a stop exit was queued, read as done,
and its stop cleared while the position stayed open. Every test here stages
Semi-Auto by making hold_for_approval queue and record every order, and
asserts the queue is never reached.

No live broker, no .env: the auth lookup, the pipes and the broker module are
fakes. Run: uv run pytest test/test_scalping_action_center.py -v
"""

from types import SimpleNamespace

import pytest
from flask import Flask

import database.auth_db as auth_db

# Loaded first: importing services.place_order_service on its own enters a
# circular import through restx_api.
import restx_api  # noqa: F401
import services.order_router_service as order_router
import services.place_order_service as place_order_service
import services.sandbox_service as sandbox_service
import services.scalping_order_service as sos
import services.split_order_service as split_order_service
import utils.latency_monitor as latency_monitor
import utils.session as session_utils

API_KEY = "test-api-key"


def _order(**over):
    order = {
        "strategy": "Scalping",
        "symbol": "SBIN",
        "exchange": "NSE",
        "action": "SELL",
        "pricetype": "MARKET",
        "product": "MIS",
        "quantity": 10,
    }
    order.update(over)
    return order


@pytest.fixture(autouse=True)
def semi_auto(monkeypatch):
    """Every API-key order would be queued; record any that are."""
    auth_db.auth_cache.clear()
    queued = []

    def fake_hold(api_key, data, api_type):
        queued.append((api_type, dict(data)))
        return (
            True,
            {
                "status": "success",
                "message": "Order queued for approval in Action Center",
                "mode": "semi_auto",
                "pending_order_id": 41,
            },
            200,
        )

    monkeypatch.setattr(order_router, "hold_for_approval", fake_hold)
    yield queued
    auth_db.auth_cache.clear()


@pytest.fixture
def published(monkeypatch):
    events: list[object] = []
    recorder = SimpleNamespace(publish=events.append)
    monkeypatch.setattr(sos, "bus", recorder)
    monkeypatch.setattr(place_order_service, "bus", recorder)
    return events


@pytest.fixture
def live_session(monkeypatch):
    monkeypatch.setattr(auth_db, "get_auth_token_broker", lambda *a, **k: ("tok", "fakebroker"))


@pytest.fixture
def live_pipe(monkeypatch, live_session):
    """Record place_order_with_auth calls; answers come from ``answers`` in order."""
    calls = []
    answers: list[tuple[bool, dict, int]] = []

    def fake(
        order_data,
        auth_token,
        broker,
        original_data,
        emit_event=True,
        prefetched_quote=None,
        force_live=False,
    ):
        calls.append(
            {
                "order": dict(order_data),
                "token": auth_token,
                "broker": broker,
                "original": dict(original_data),
                "force_live": force_live,
            }
        )
        if answers:
            return answers.pop(0)
        return True, {"status": "success", "orderid": f"B-{len(calls)}"}, 200

    monkeypatch.setattr(place_order_service, "place_order_with_auth", fake)
    return SimpleNamespace(calls=calls, answers=answers)


@pytest.fixture
def sandbox_pipe(monkeypatch):
    calls = []

    def fake(order_data, api_key, original_data, prefetched_quote=None):
        calls.append({"order": dict(order_data), "quote": prefetched_quote})
        return True, {"status": "success", "orderid": f"SB-{len(calls)}", "mode": "analyze"}, 200

    monkeypatch.setattr(sandbox_service, "sandbox_place_order", fake)
    return calls


# --------------------------------------------------------------------- send_order
def test_live_order_skips_the_queue_and_is_sent_with_force_live(semi_auto, live_pipe):
    ok, response, status = sos.send_order(_order(), API_KEY, "live")

    assert (ok, status) == (True, 200)
    assert response["orderid"] == "B-1"
    assert semi_auto == []
    assert len(live_pipe.calls) == 1
    call = live_pipe.calls[0]
    assert call["force_live"] is True
    assert call["token"] == "tok"
    assert call["broker"] == "fakebroker"
    assert call["original"]["apikey"] == API_KEY
    assert call["order"]["apikey"] == API_KEY


def test_live_exit_reaches_the_broker_with_the_analyzer_toggle_on(
    monkeypatch, semi_auto, live_session, published, sandbox_pipe
):
    # The real place_order_with_auth, with only the broker module faked. The
    # toggle says analyze; the argument says live, and the argument wins.
    from blueprints.scalping import _reducing_exit

    sent = []

    def place_order_api(order_data, auth_token):
        sent.append((dict(order_data), auth_token))
        return SimpleNamespace(status=200), {}, "BROKER-7"

    monkeypatch.setattr(place_order_service, "get_analyze_mode", lambda: True)
    monkeypatch.setattr(
        place_order_service,
        "import_broker_module",
        lambda name: SimpleNamespace(place_order_api=place_order_api),
    )

    ok, response, _status = _reducing_exit("SBIN", "NSE", "MIS", "SELL", 10, API_KEY, "live")

    assert ok is True
    assert response == {"status": "success", "orderid": "BROKER-7"}
    assert len(sent) == 1
    assert sent[0][0]["quantity"] == 10
    assert sent[0][1] == "tok"
    assert sandbox_pipe == []
    assert semi_auto == []


def test_sandbox_exit_stays_in_the_sandbox_with_the_analyzer_toggle_off(
    monkeypatch, semi_auto, live_pipe, sandbox_pipe, published
):
    from blueprints.scalping import _reducing_exit

    monkeypatch.setattr(place_order_service, "get_analyze_mode", lambda: False)

    ok, response, _status = _reducing_exit("SBIN", "NSE", "MIS", "SELL", 10, API_KEY, "analyze")

    assert ok is True
    assert response["orderid"] == "SB-1"
    assert len(sandbox_pipe) == 1
    assert live_pipe.calls == []
    assert semi_auto == []


def test_sandbox_order_publishes_the_analyzer_event(sandbox_pipe, published):
    ok, _response, _status = sos.send_order(_order(), API_KEY, "analyze", {"ltp": 812.5})

    assert ok is True
    assert sandbox_pipe[0]["quote"] == {"ltp": 812.5}
    assert len(published) == 1
    event = published[0]
    assert event.mode == "analyze"
    assert event.api_type == "placeorder"
    assert event.symbol == "SBIN"
    assert event.quantity == 10
    assert event.orderid == "SB-1"
    assert "apikey" not in event.request_data


def test_live_order_refused_without_a_broker_session(monkeypatch, live_pipe):
    monkeypatch.setattr(auth_db, "get_auth_token_broker", lambda *a, **k: (None, None))

    ok, response, status = sos.send_order(_order(), API_KEY, "live")

    assert ok is False
    assert status == 503
    assert response["message"] == (
        "Broker session is not available or has expired. Log in to your broker again."
    )
    assert live_pipe.calls == []


@pytest.mark.parametrize("mode", [None, "", "sandbox", "LIVE"])
def test_unknown_mode_is_refused_without_sending(mode, live_pipe, sandbox_pipe, semi_auto):
    ok, response, _status = sos.send_order(_order(), API_KEY, mode)

    assert ok is False
    assert response["status"] == "error"
    assert live_pipe.calls == []
    assert sandbox_pipe == []
    assert semi_auto == []


@pytest.mark.parametrize(
    ("ok", "response", "expected"),
    [
        (True, {"status": "success", "orderid": "B-1"}, True),
        (True, {"status": "success", "orderid": 12345}, True),
        (True, {"status": "success", "mode": "semi_auto", "pending_order_id": 41}, False),
        (True, {"status": "success", "orderid": "B-1", "mode": "semi_auto"}, False),
        (True, {"status": "success", "orderid": "B-1", "pending_order_id": 41}, False),
        (True, {"status": "success"}, False),
        (True, {"status": "success", "orderid": ""}, False),
        (True, {"status": "success", "orderid": None}, False),
        (True, {"status": "error", "orderid": "B-1"}, False),
        (False, {"status": "success", "orderid": "B-1"}, False),
        (True, "success", False),
    ],
)
def test_is_confirmed(ok, response, expected):
    assert sos.is_confirmed(ok, response) is expected


def test_unconfirmed_answer_is_reported_as_not_sent(live_pipe):
    live_pipe.answers.append((True, {"status": "success"}, 200))

    ok, response, status = sos.send_order(_order(), API_KEY, "live")

    assert ok is False
    assert status == 502
    assert response["status"] == "error"


# --------------------------------------------------------------------- send_exit
@pytest.fixture
def no_sleep(monkeypatch):
    sleeps: list[float] = []
    monkeypatch.setattr(sos, "time", SimpleNamespace(sleep=sleeps.append))
    monkeypatch.setattr(split_order_service, "get_order_rate_limit", lambda: 0.1)
    return sleeps


def test_large_exit_is_sent_in_freeze_sized_chunks(live_pipe, no_sleep, semi_auto):
    # NIFTY: lot 65, freeze 1800 -> whole-lot chunk 1755. 60 lots = 3900.
    ok, response, _status = sos.send_exit(
        _order(symbol="NIFTY30DEC2624000CE", exchange="NFO", product="NRML", quantity=3900),
        API_KEY,
        "live",
        1755,
    )

    assert ok is True
    assert [c["order"]["quantity"] for c in live_pipe.calls] == [1755, 1755, 390]
    assert response["orderids"] == ["B-1", "B-2", "B-3"]
    assert response["orderid"] == "B-1"
    assert no_sleep == [0.1, 0.1]
    assert semi_auto == []


def test_exit_within_one_chunk_is_one_order(live_pipe, no_sleep):
    ok, _response, _status = sos.send_exit(_order(quantity=1755), API_KEY, "live", 1755)

    assert ok is True
    assert [c["order"]["quantity"] for c in live_pipe.calls] == [1755]
    assert no_sleep == []


def test_partly_sent_exit_reports_failure_with_what_is_still_open(live_pipe, no_sleep):
    live_pipe.answers.extend(
        [
            (True, {"status": "success", "orderid": "B-1"}, 200),
            (False, {"status": "error", "message": "RMS: margin shortfall"}, 400),
        ]
    )

    ok, response, status = sos.send_exit(
        _order(symbol="NIFTY30DEC2624000CE", exchange="NFO", product="NRML", quantity=3900),
        API_KEY,
        "live",
        1755,
    )

    assert ok is False
    assert status == 400
    assert len(live_pipe.calls) == 2  # the third chunk is not sent
    assert response["sent_quantity"] == 1755
    assert response["unsent_quantity"] == 2145
    assert "sent 1755 of 3900; 2145 is still open" in response["message"]
    assert "RMS: margin shortfall" in response["message"]


def test_exit_needing_more_orders_than_allowed_is_refused(live_pipe, no_sleep):
    ok, _response, status = sos.send_exit(_order(quantity=101), API_KEY, "live", 1)

    assert ok is False
    assert status == 400
    assert live_pipe.calls == []


# --------------------------------------------------------------------- routes
@pytest.fixture
def app_client(monkeypatch):
    import blueprints.scalping as scalping

    app = Flask(__name__)
    app.config.update(TESTING=True, SECRET_KEY="test")
    app.register_blueprint(scalping.scalping_bp)
    monkeypatch.setattr(session_utils, "is_session_valid", lambda: True)
    monkeypatch.setattr(scalping, "get_api_key_for_tradingview", lambda user: API_KEY)
    monkeypatch.setattr(
        latency_monitor, "_latency_log_executor", SimpleNamespace(submit=lambda *a, **k: None)
    )
    client = app.test_client()
    with client.session_transaction() as sess:
        sess["user"] = "trader"
    return client


@pytest.fixture
def mode_state(monkeypatch):
    import blueprints.scalping as scalping

    state = {"analyze": False}
    monkeypatch.setattr(scalping, "get_analyze_mode", lambda: state["analyze"])
    monkeypatch.setattr(place_order_service, "get_analyze_mode", lambda: state["analyze"])
    return state


@pytest.fixture
def tracked(monkeypatch):
    import database.scalping_db as scalping_db

    calls = []

    def fake_track(*args, **kwargs):
        calls.append((args, kwargs))
        return True

    monkeypatch.setattr(scalping_db, "track_symbol", fake_track)
    return calls


def test_entry_in_semi_auto_is_sent_and_tracked(
    app_client, mode_state, live_pipe, semi_auto, tracked
):
    resp = app_client.post(
        "/scalping/api/order",
        json={
            "symbol": "SBIN",
            "exchange": "NSE",
            "action": "BUY",
            "quantity": 5,
            "product": "MIS",
        },
    )

    assert resp.status_code == 200
    assert resp.get_json()["orderid"] == "B-1"
    assert semi_auto == []
    assert len(live_pipe.calls) == 1
    assert live_pipe.calls[0]["force_live"] is True
    assert tracked == [(("SBIN", "NSE", "MIS"), {"mode": "live"})]


def test_unconfirmed_entry_is_not_tracked(app_client, mode_state, live_pipe, tracked):
    live_pipe.answers.append((True, {"status": "success"}, 200))

    resp = app_client.post(
        "/scalping/api/order",
        json={
            "symbol": "SBIN",
            "exchange": "NSE",
            "action": "BUY",
            "quantity": 5,
            "product": "MIS",
        },
    )

    assert resp.status_code == 502
    assert resp.get_json()["status"] == "error"
    assert tracked == []


def test_close_leg_in_semi_auto_is_not_queued(app_client, mode_state, live_pipe, semi_auto):
    resp = app_client.post(
        "/scalping/api/close_leg",
        json={
            "symbol": "SBIN",
            "exchange": "NSE",
            "action": "SELL",
            "quantity": 5,
            "product": "MIS",
        },
    )

    assert resp.status_code == 200
    assert semi_auto == []
    assert len(live_pipe.calls) == 1
    assert live_pipe.calls[0]["order"]["action"] == "SELL"
    assert live_pipe.calls[0]["force_live"] is True


def _two_positions(monkeypatch, on_read=None):
    import database.scalping_db as scalping_db
    import services.positionbook_service as positionbook_service

    monkeypatch.setattr(
        scalping_db,
        "get_tracked_symbols",
        lambda mode=None: [
            {"symbol": "SBIN", "exchange": "NSE", "product": "MIS"},
            {"symbol": "INFY", "exchange": "NSE", "product": "MIS"},
        ],
    )

    def fake_positionbook(api_key=None, auth_token=None, broker=None):
        if on_read:
            on_read()
        return (
            True,
            {
                "status": "success",
                "data": [
                    {"symbol": "SBIN", "exchange": "NSE", "product": "MIS", "quantity": "5"},
                    {"symbol": "INFY", "exchange": "NSE", "product": "MIS", "quantity": "-3"},
                ],
            },
            200,
        )

    monkeypatch.setattr(positionbook_service, "get_positionbook", fake_positionbook)


def test_close_all_reports_error_when_one_exit_is_refused(
    app_client, monkeypatch, mode_state, live_pipe, semi_auto
):
    _two_positions(monkeypatch)
    live_pipe.answers.extend(
        [
            (True, {"status": "success", "orderid": "B-1"}, 200),
            (False, {"status": "error", "message": "Order rejected by the broker"}, 400),
        ]
    )

    resp = app_client.post("/scalping/api/close_all", json={})
    body = resp.get_json()

    assert body["status"] == "error"
    assert body["message"] == "Closed 1 of 2. Still open: INFY"
    assert [r["status"] for r in body["results"]] == ["success", "error"]
    assert [c["order"]["action"] for c in live_pipe.calls] == ["SELL", "BUY"]
    assert semi_auto == []


def test_close_all_succeeds_when_every_exit_is_confirmed(
    app_client, monkeypatch, mode_state, live_pipe
):
    _two_positions(monkeypatch)

    body = app_client.post("/scalping/api/close_all", json={}).get_json()

    assert body["status"] == "success"
    assert body["message"] == "Closed 2 scalping position(s)"


def test_close_all_refused_when_mode_changes_during_position_read(
    app_client, monkeypatch, mode_state, live_pipe, sandbox_pipe
):
    _two_positions(monkeypatch, on_read=lambda: mode_state.update(analyze=True))

    resp = app_client.post("/scalping/api/close_all", json={})

    assert resp.status_code == 409
    assert resp.get_json()["status"] == "error"
    assert live_pipe.calls == []
    assert sandbox_pipe == []
