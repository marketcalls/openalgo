from unittest.mock import MagicMock

import pytest

from broker.rmoney.api import margin_api


class _Resp:
    def __init__(self, status, body):
        self.status_code = status
        self._body = body
        self.text = str(body)

    def json(self):
        return self._body


OK = {"type": "success", "result": {"brokerageDeatils": {"IsValid": True, "MarginRequired": 150}}}


@pytest.fixture(autouse=True)
def _fast(monkeypatch):
    monkeypatch.setattr(margin_api, "MARGIN_MIN_INTERVAL", 0.0)
    monkeypatch.setattr(margin_api, "transform_margin_positions", lambda p: [{"x": 1}])


def _run(responses, monkeypatch):
    client = MagicMock()
    client.post.side_effect = responses
    monkeypatch.setattr(margin_api, "get_httpx_client", lambda: client)
    return margin_api.calculate_margin_api([{"symbol": "A"}], "tok"), client


def test_a_429_is_retried_once_and_the_retry_wins(monkeypatch):
    (resp, data), client = _run([_Resp(429, {}), _Resp(200, OK)], monkeypatch)
    assert client.post.call_count == 2
    assert data["status"] == "success"
    assert data["data"]["total_margin_required"] == 150


def test_a_persistent_429_says_why(monkeypatch):
    (resp, data), client = _run([_Resp(429, {}), _Resp(429, {})], monkeypatch)
    assert client.post.call_count == 2
    assert data["status"] == "error"
    assert "rate limited" in data["message"]


def test_calls_are_spaced_by_the_minimum_interval(monkeypatch):
    monkeypatch.setattr(margin_api, "MARGIN_MIN_INTERVAL", 0.2)
    sleeps = []
    monkeypatch.setattr(margin_api.time, "sleep", lambda s: sleeps.append(s))
    margin_api._next_margin_slot[0] = margin_api.time.monotonic() + 0.2
    _run([_Resp(200, OK)], monkeypatch)
    assert sleeps and 0 < sleeps[0] <= 0.2
