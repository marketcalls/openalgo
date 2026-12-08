"""Unit coverage for services/intervals_service.py.

The service takes a broker's ``timeframe_map``, keeps only the intervals the
history API actually accepts, and groups them into second/minute/hour/day/week/
month buckets with numeric (not lexicographic) ordering.

Credential-free and offline: the broker module and the API-key lookup are
stubbed, so no broker session and no database row is required.
"""

from types import SimpleNamespace

import pytest

import services.intervals_service as intervals_service


def make_broker_module(timeframe_map, seen=None):
    """Build a fake broker module exposing BrokerData(auth_token).

    ``seen`` records the token the service hands over, so a test can assert the
    credential is forwarded rather than silently dropped.
    """

    class BrokerData:
        def __init__(self, auth_token):
            if seen is not None:
                seen["auth_token"] = auth_token
            self.auth_token = auth_token
            self.timeframe_map = timeframe_map

    return SimpleNamespace(BrokerData=BrokerData)


@pytest.fixture
def stub_broker(monkeypatch):
    def _install(timeframe_map, seen=None):
        monkeypatch.setattr(
            intervals_service,
            "import_broker_module",
            lambda broker: make_broker_module(timeframe_map, seen),
        )

    return _install


def test_unknown_broker_returns_documented_404(monkeypatch):
    """A broker whose data module cannot be imported is a 404-style result."""
    monkeypatch.setattr(intervals_service, "import_broker_module", lambda broker: None)

    ok, payload, status = intervals_service.get_intervals_with_auth("token", "no_such_broker")

    assert ok is False
    assert status == 404
    assert payload["status"] == "error"
    assert payload["message"] == "Broker-specific module not found"


def test_intervals_sort_numerically_within_each_bucket(stub_broker):
    """'10m' must not sort before '2m', and '10s' must not sort before '5s'."""
    stub_broker(
        {
            "10m": "10minute",
            "2m": "2minute",
            "1m": "1minute",
            "30s": "30second",
            "5s": "5second",
            "1s": "1second",
            "4h": "240minute",
            "1h": "60minute",
            "D": "day",
            "W": "week",
            "M": "month",
        }
    )

    ok, payload, status = intervals_service.get_intervals_with_auth("token", "fake")

    assert ok is True
    assert status == 200
    data = payload["data"]
    assert data["seconds"] == ["1s", "5s", "30s"]
    assert data["minutes"] == ["1m", "2m", "10m"]
    assert data["hours"] == ["1h", "4h"]
    assert data["days"] == ["D"]
    assert data["weeks"] == ["W"]
    assert data["months"] == ["M"]


def test_buckets_are_empty_when_broker_offers_none_of_them(stub_broker):
    stub_broker({"5m": "5minute"})

    ok, payload, _ = intervals_service.get_intervals_with_auth("token", "fake")

    assert ok is True
    assert payload["data"]["minutes"] == ["5m"]
    for empty in ("seconds", "hours", "days", "weeks", "months"):
        assert payload["data"][empty] == []


def test_alias_resolutions_are_not_advertised_twice(stub_broker):
    """Zerodha maps both '60m' and '1h' to 60minute; only the accepted key is offered.

    '60m' is not in SUPPORTED_INTERVALS, so advertising it would hand the caller a
    timeframe the history API rejects. The canonical key survives exactly once.
    """
    stub_broker({"60m": "60minute", "1h": "60minute"})

    ok, payload, _ = intervals_service.get_intervals_with_auth("token", "fake")

    assert ok is True
    data = payload["data"]
    assert data["hours"] == ["1h"]
    assert "60m" not in data["minutes"] + data["hours"]
    assert sum(len(v) for v in data.values()) == 1


def test_broker_plugin_failure_is_reported(stub_broker):
    """An exception inside the broker's data handler must not escape the service."""

    class ExplodingBrokerData:
        def __init__(self, auth_token):
            raise RuntimeError("broker session expired")

    stub_broker({})
    monkey = pytest.MonkeyPatch()
    monkey.setattr(
        intervals_service,
        "import_broker_module",
        lambda broker: SimpleNamespace(BrokerData=ExplodingBrokerData),
    )
    try:
        ok, payload, status = intervals_service.get_intervals_with_auth("token", "fake")
    finally:
        monkey.undo()

    assert ok is False
    assert status == 500
    assert payload["status"] == "error"
    assert "broker session expired" in payload["message"]


def test_get_intervals_requires_credentials():
    ok, payload, status = intervals_service.get_intervals()

    assert ok is False
    assert status == 400
    assert "Either api_key or both auth_token and broker" in payload["message"]


def test_get_intervals_rejects_unknown_api_key(monkeypatch):
    monkeypatch.setattr(intervals_service, "get_auth_token_broker", lambda api_key: (None, None))

    ok, payload, status = intervals_service.get_intervals(api_key="bad-key")

    assert ok is False
    assert status == 403
    assert payload["message"] == "Invalid openalgo apikey"


def test_get_intervals_routes_api_key_to_broker_lookup(monkeypatch):
    seen = {}

    def fake_lookup(api_key):
        seen["api_key"] = api_key
        return "auth-token", "zerodha"

    def fake_with_auth(auth_token, broker):
        seen["auth_token"] = auth_token
        seen["broker"] = broker
        return True, {"status": "success", "data": {}}, 200

    monkeypatch.setattr(intervals_service, "get_auth_token_broker", fake_lookup)
    monkeypatch.setattr(intervals_service, "get_intervals_with_auth", fake_with_auth)

    ok, _, status = intervals_service.get_intervals(api_key="good-key")

    assert ok is True and status == 200
    assert seen == {"api_key": "good-key", "auth_token": "auth-token", "broker": "zerodha"}


def test_get_intervals_passes_direct_credentials_through(monkeypatch):
    monkeypatch.setattr(
        intervals_service,
        "get_intervals_with_auth",
        lambda auth_token, broker: (True, {"status": "success", "data": {"broker": broker}}, 200),
    )

    ok, payload, status = intervals_service.get_intervals(auth_token="t", broker="upstox")

    assert ok is True and status == 200
    assert payload["data"]["broker"] == "upstox"


def test_auth_token_reaches_the_broker(stub_broker):
    """The service must hand the caller's auth token to the broker module."""
    seen: dict[str, str] = {}
    stub_broker({"5m": "5minute"}, seen)

    ok, _, _ = intervals_service.get_intervals_with_auth("t", "fake")

    assert ok is True
    assert seen["auth_token"] == "t"
