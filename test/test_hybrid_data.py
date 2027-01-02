"""Two independent plugin sessions. Never contact a broker or open a socket."""

import asyncio
import json
from unittest.mock import AsyncMock, Mock

import httpx
import pytest
from flask import Flask

from services import depth_service, history_service, hybrid_data, intervals_service, quotes_service


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    for name in hybrid_data._SETTINGS:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("FLASK_PORT", "5000")
    monkeypatch.setenv("WEBSOCKET_PORT", "8765")
    monkeypatch.setattr(httpx, "post", Mock(side_effect=AssertionError("unexpected network")))
    for service in (quotes_service, depth_service, history_service):
        monkeypatch.setattr(service, "get_token", lambda *_: "execution-contract-id")


@pytest.fixture
def feed(tmp_path, monkeypatch):
    key = tmp_path / "key"
    key.write_text("demo-data-key\n")
    monkeypatch.setenv("MARKET_DATA_BROKER", "dhan")
    monkeypatch.setenv("MARKET_DATA_HTTP_PORT", "5001")
    monkeypatch.setenv("MARKET_DATA_WS_PORT", "8766")
    monkeypatch.setenv("MARKET_DATA_KEY_FILE", str(key))
    return hybrid_data.provider()


def test_default_and_provider_identity():
    assert hybrid_data.module_path("kotak") == "broker.kotak.api.data"
    app = Flask(__name__)
    with app.test_request_context(headers={"X-OpenAlgo-Data-Broker": "dhan"}):
        assert hybrid_data.module_path("kotak") is None
        assert hybrid_data.module_path("dhan") == "broker.dhan.api.data"
        response = app.process_response(app.response_class())
        assert response.headers["X-OpenAlgo-Data-Broker"] == "dhan"


def test_no_chaining(feed):
    with Flask(__name__).test_request_context(headers={"X-OpenAlgo-Data-Broker": "dhan"}):
        assert hybrid_data.module_path("dhan") is None


@pytest.mark.parametrize(
    "setting,value",
    [
        ("MARKET_DATA_BROKER", ""),
        ("MARKET_DATA_HTTP_PORT", "5000"),
        ("MARKET_DATA_WS_PORT", "5001"),
        ("MARKET_DATA_WS_PORT", "8765"),
        ("MARKET_DATA_KEY_FILE", "relative"),
    ],
)
def test_incomplete_or_looping_settings_fail_closed(feed, monkeypatch, setting, value):
    monkeypatch.setenv(setting, value)
    assert hybrid_data.enabled()
    with pytest.raises(ValueError, match="Invalid market data"):
        hybrid_data.BrokerData("execution-secret")


def test_data_services_use_canonical_contract_and_independent_credentials(feed, monkeypatch):
    contract = {"symbol": "CRUDEOILM", "exchange": "MCX"}
    candles = [{"timestamp": 123, "close": 5720}]
    responses: dict[str, dict] = {
        "quotes": {"data": {"ltp": 5720}},
        "depth": {"data": {"bids": []}},
        "multiquotes": {"results": [{**contract, "data": {"ltp": 5720}}]},
        "intervals": {"data": {"minutes": ["1m"]}},
        "history": {"data": candles},
    }
    calls = {}

    def post(url, *, json, headers, trust_env, follow_redirects, timeout):
        endpoint = url.split("/")[-1]
        assert url == f"http://127.0.0.1:5001/api/v1/{endpoint}"
        assert headers == {"X-OpenAlgo-Data-Broker": "dhan"}
        assert not trust_env and not follow_redirects
        assert json.pop("apikey") == "demo-data-key"
        calls[endpoint] = json
        return httpx.Response(
            200,
            request=httpx.Request("POST", url),
            headers=headers,
            json={"status": "success", **responses[endpoint]},
        )

    monkeypatch.setattr(httpx, "post", post)
    auth = ("execution-secret", "execution-feed", "kotak")
    assert quotes_service.get_quotes_with_auth(*auth, **contract)[1]["data"]["ltp"] == 5720
    assert depth_service.get_depth_with_auth(*auth, **contract)[1]["data"] == {"bids": []}
    assert (
        quotes_service.get_multiquotes_with_auth(*auth, [contract])[1]["results"][0]["symbol"]
        == "CRUDEOILM"
    )
    assert intervals_service.get_intervals_with_auth(auth[0], auth[2])[1]["data"]["minutes"] == [
        "1m"
    ]
    period = {"interval": "1m", "start_date": "2026-11-02", "end_date": "2026-11-03"}
    result = history_service.get_history_with_auth(
        *auth,
        contract["symbol"],
        contract["exchange"],
        period["interval"],
        period["start_date"],
        period["end_date"],
    )
    assert result[1]["data"] == [{**candles[0], "oi": 0}]
    assert calls == {
        "quotes": contract,
        "depth": contract,
        "multiquotes": {"symbols": [contract]},
        "intervals": {},
        "history": {**contract, **period},
    }


@pytest.mark.parametrize("code,broker", [(200, "kotak"), (401, "dhan"), (302, "dhan")])
def test_provider_errors_never_fall_back(feed, monkeypatch, code, broker):
    post = Mock(
        return_value=httpx.Response(
            code,
            request=httpx.Request("POST", "http://localhost"),
            headers={"X-OpenAlgo-Data-Broker": broker},
            json={"status": "success", "data": {}},
        )
    )
    monkeypatch.setattr(httpx, "post", post)
    result = quotes_service.get_quotes_with_auth("execution-secret", None, "kotak", "ABC", "NSE")
    assert not result[0] and post.call_count == 1
    assert feed.key not in repr(result) + repr(feed)


def test_local_auth_required(feed, monkeypatch):
    monkeypatch.setattr(
        quotes_service, "get_auth_token_broker", lambda *a, **kw: (None, None, None)
    )
    assert not quotes_service.get_quotes("ABC", "NSE", api_key="bad")[0]
    assert isinstance(httpx.post, Mock)
    httpx.post.assert_not_called()


def test_feed_credentials_cannot_be_used_for_orders(feed):
    with pytest.raises(ValueError, match="Unsupported"):
        hybrid_data.BrokerData("execution")._fetch("placeorder")
    assert isinstance(httpx.post, Mock)
    httpx.post.assert_not_called()


def test_stream_rechecks_identity_on_reconnect(feed):
    from websocket_proxy.hybrid_adapter import _FeedClient

    client = _FeedClient(feed)
    client.ws = AsyncMock()
    asyncio.run(client._authenticate())
    frame = json.loads(client.ws.send.call_args.args[0])
    assert frame == {"action": "authenticate", "api_key": feed.key, "expected_data_broker": "dhan"}
    assert client.ws_url == "ws://127.0.0.1:8766"
    client.active_subscriptions["MCX:ABC"] = {"Quote"}
    asyncio.run(
        client._handle_message(json.dumps({"type": "auth", "status": "success", "broker": "dhan"}))
    )
    assert client.authenticated
    assert json.loads(client.ws.send.call_args.args[0])["action"] == "subscribe"
    asyncio.run(
        client._handle_message(json.dumps({"type": "auth", "status": "success", "broker": "kotak"}))
    )
    assert not client.authenticated
    client.ws.close.assert_awaited_once()
    assert client.ws.send.await_count == 2


def test_stream_only_for_acknowledged_contracts(feed, monkeypatch):
    from websocket_proxy.broker_factory import create_broker_adapter
    from websocket_proxy.hybrid_adapter import HybridAdapter

    monkeypatch.setattr(
        HybridAdapter, "__init__", lambda self: setattr(self, "_zmq_cleaned_up", True)
    )
    adapter = create_broker_adapter("kotak")
    assert isinstance(adapter, HybridAdapter)
    adapter.initialize("kotak", "user")
    adapter.connected = adapter.client.authenticated = True
    publish = Mock()
    monkeypatch.setattr(adapter, "publish_market_data", publish)
    frame = {"symbol": "ABC", "exchange": "MCX", "mode": 2, "data": {"ltp": 123}}
    adapter._publish(frame)
    publish.assert_not_called()
    adapter.client.active_subscriptions["MCX:ABC"] = {"Quote"}
    adapter._publish(frame)
    publish.assert_called_once_with("MCX_ABC_QUOTE", {"ltp": 123})
    monkeypatch.setattr(
        adapter.client, "subscribe", Mock(return_value={"status": "partial", "subscriptions": []})
    )
    assert adapter.subscribe("ABC", "MCX")["status"] == "error"
    assert adapter.subscribe("ABC", "MCX", 3, 20)["status"] == "error"


def test_execution_plugins_are_independent(feed, monkeypatch):
    from services import funds_service, positionbook_service

    plugins = Mock()
    monkeypatch.setattr(funds_service, "importlib", plugins)
    monkeypatch.setattr(positionbook_service, "importlib", plugins)
    assert funds_service.import_broker_module("kotak") is not None
    assert positionbook_service.import_broker_module("kotak") is not None
    assert [call.args[0] for call in plugins.import_module.call_args_list] == [
        "broker.kotak.api.funds",
        "broker.kotak.api.order_api",
        "broker.kotak.mapping.order_data",
    ]


def test_feed_timeout_is_sanitized(feed, monkeypatch):
    monkeypatch.setattr(httpx, "post", Mock(side_effect=httpx.ReadTimeout("demo-data-key")))
    with pytest.raises(RuntimeError, match="unavailable") as error:
        hybrid_data.BrokerData("execution").get_quotes("ABC", "NSE")
    assert feed.key not in str(error.value)
