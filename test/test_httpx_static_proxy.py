from unittest.mock import MagicMock, patch

import httpx
import pytest

from utils.httpx_client import (
    StaticProxyUnreachableError,
    _SelectiveProxyTransport,
    log_static_proxy_egress_ip,
    request_may_have_been_sent,
)


def _make_request(url: str) -> httpx.Request:
    return httpx.Request("POST", url)


def test_static_proxy_unreachable_error_is_not_sent_error():
    err = StaticProxyUnreachableError("proxy down")
    assert isinstance(err, httpx.ProxyError)
    assert request_may_have_been_sent(err) is False


@pytest.mark.parametrize(
    "exc",
    [
        httpx.ProxyError("bad gateway"),
        httpx.ConnectError("connection refused"),
        httpx.ConnectTimeout("timed out"),
    ],
)
def test_selective_proxy_fails_closed_without_direct_fallback(monkeypatch, exc):
    monkeypatch.setenv("OPENALGO_STATIC_PROXY", "http://127.0.0.1:8899")
    direct = MagicMock()
    proxied = MagicMock()
    proxied.handle_request.side_effect = exc

    transport = _SelectiveProxyTransport(direct, proxied)
    req = _make_request("https://trade.shoonya.com/NorenWClientAPI/PlaceOrder")

    with pytest.raises(StaticProxyUnreachableError, match="OPENALGO_STATIC_PROXY"):
        transport.handle_request(req)

    proxied.handle_request.assert_called_once_with(req)
    direct.handle_request.assert_not_called()


def test_selective_proxy_routes_non_matching_url_direct(monkeypatch):
    monkeypatch.setenv("OPENALGO_STATIC_PROXY", "http://127.0.0.1:8899")
    direct = MagicMock()
    proxied = MagicMock()
    expected = httpx.Response(200, text="ok")
    direct.handle_request.return_value = expected

    transport = _SelectiveProxyTransport(direct, proxied)
    req = _make_request("https://trade.shoonya.com/NorenWClientAPI/OrderBook")

    resp = transport.handle_request(req)

    assert resp is expected
    direct.handle_request.assert_called_once_with(req)
    proxied.handle_request.assert_not_called()


def test_log_static_proxy_egress_ip_noop_when_unset(monkeypatch):
    monkeypatch.delenv("OPENALGO_STATIC_PROXY", raising=False)
    with patch("utils.httpx_client.httpx.Client") as client_cls:
        assert log_static_proxy_egress_ip() is None
        client_cls.assert_not_called()


def test_log_static_proxy_egress_ip_success(monkeypatch):
    monkeypatch.setenv("OPENALGO_STATIC_PROXY", "http://127.0.0.1:8899")
    mock_resp = MagicMock()
    mock_resp.text = "203.0.113.10\n"
    mock_client = MagicMock()
    mock_client.get.return_value = mock_resp

    with patch("utils.httpx_client.httpx.Client") as client_cls:
        client_cls.return_value.__enter__.return_value = mock_client
        assert log_static_proxy_egress_ip(timeout=2.5) == "203.0.113.10"

    client_cls.assert_called_once_with(
        proxy="http://127.0.0.1:8899",
        trust_env=False,
        timeout=2.5,
        verify=True,
    )


def test_log_static_proxy_egress_ip_swallows_errors(monkeypatch):
    monkeypatch.setenv("OPENALGO_STATIC_PROXY", "http://127.0.0.1:8899")
    mock_client = MagicMock()
    mock_client.get.side_effect = httpx.ConnectTimeout("timeout")

    with patch("utils.httpx_client.httpx.Client") as client_cls:
        client_cls.return_value.__enter__.return_value = mock_client
        assert log_static_proxy_egress_ip() is None
