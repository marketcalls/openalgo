"""Exercise the real leg sequencing with offline quotes, orders and event delivery."""

from unittest.mock import Mock

import pytest


@pytest.fixture(params=[False, True], ids=["live", "analyze"])
def execute(request, monkeypatch):
    import restx_api  # noqa: F401
    from services import options_multiorder_service as service
    from services import quotes_service

    monkeypatch.setattr(service, "get_analyze_mode", lambda: request.param)
    monkeypatch.setattr(service, "get_order_rate_limit", lambda: 0)
    monkeypatch.setattr(service, "get_underlying_ltp", lambda *_: (True, 100, None))
    monkeypatch.setattr(quotes_service, "get_multiquotes", lambda **_: (True, {"results": []}, 200))

    def resolve(leg, *_):
        if leg.get("offset") == "missing":
            return False, {"message": "unknown symbol"}, 400
        return True, {"symbol": "TEST", "exchange": "NFO", "underlying_ltp": 100}, 200

    monkeypatch.setattr(service, "resolve_leg_symbol", resolve)
    events = Mock()
    monkeypatch.setattr(service, "bus", events)

    def run(legs, outcomes):
        actions = []
        replies = iter(outcomes)

        def place(order_data, **_):
            actions.append(order_data["action"])
            accepted = next(replies)
            if accepted is None:
                return True, {"status": "success", "orderid": None}, 200
            if accepted:
                return True, {"status": "success", "orderid": "accepted"}, 200
            return False, {"status": "error", "message": "rejected"}, 429

        monkeypatch.setattr(service, "place_order", place)
        data = {"underlying": "NIFTY", "exchange": "NFO", "legs": legs}
        ok, body, code = service.process_multiorder_with_auth(data, "token", "mock", "key", data)
        events.publish.assert_called_once()
        event = events.publish.call_args.args[0]
        assert event.response_data == body
        assert event.total == len(legs)
        assert event.mode == ("analyze" if request.param else "live")
        assert (body.get("mode") == "analyze") == request.param
        return ok, body, code, actions, event

    return run


BUY = {"action": "BUY", "quantity": 3, "option_type": "CE"}
SELL = {**BUY, "action": "SELL"}


def test_unresolved_buy_skips_every_sell(execute):
    ok, body, code, actions, event = execute([SELL, {**BUY, "offset": "missing"}, SELL], [])
    assert not ok and code == 422 and body["status"] == "error"
    assert actions == []
    assert event.failed_legs == 3
    assert [r["leg"] for r in body["results"]] == [1, 2, 3]
    for result in body["results"][::2]:
        assert result["status"] == "skipped"
        assert "BUY" in result["message"]


def test_one_rejected_buy_blocks_sell_even_if_other_buy_succeeded(execute):
    ok, body, code, actions, event = execute([BUY, SELL, BUY], [True, False])
    assert actions == ["BUY", "BUY"]
    assert not ok and code == 207 and body["status"] == "partial"
    assert event.successful_legs == 1 and event.failed_legs == 2
    assert [r["status"] for r in body["results"]] == ["success", "skipped", "error"]


def test_partial_split_keeps_accepted_order_and_blocks_sell(execute):
    ok, body, code, actions, event = execute([SELL, {**BUY, "splitsize": 2}], [True, False])
    assert actions == ["BUY", "BUY"]
    assert not ok and code == 207 and body["status"] == "partial"
    assert event.successful_legs == 0 and event.failed_legs == 2
    sell, buy = body["results"]
    assert sell["status"] == "skipped" and buy["status"] == "partial"
    assert buy["split_results"][0]["orderid"] == "accepted"


@pytest.mark.parametrize(
    "legs, outcomes, expected, status, code",
    [
        (
            [SELL, {**BUY, "splitsize": 2}],
            [True, True, True],
            ["BUY", "BUY", "SELL"],
            "success",
            200,
        ),
        ([SELL, BUY], [True, False], ["BUY", "SELL"], "partial", 207),
        ([SELL], [True], ["SELL"], "success", 200),
        ([BUY], [False], ["BUY"], "error", 422),
        ([BUY, SELL], [None], ["BUY"], "error", 422),
        ([{**BUY, "splitsize": 2}, SELL], [None, True], ["BUY", "BUY"], "partial", 207),
        ([SELL, SELL], [False, True], ["SELL", "SELL"], "partial", 207),
        ([{**BUY, "splitsize": 2}, SELL], [False, False], ["BUY", "BUY"], "error", 422),
    ],
)
def test_order_outcomes(execute, legs, outcomes, expected, status, code):
    ok, body, http, actions, _ = execute(legs, outcomes)
    assert actions == expected
    assert ok == (code == 200)
    assert (body["status"], http) == (status, code)
