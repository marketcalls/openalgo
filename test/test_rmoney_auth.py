"""RMoney signs in with the Interactive app key and secret (no OAuth redirect)."""

from unittest.mock import MagicMock, patch

from broker.rmoney.api import auth_api
from broker.rmoney.baseurl import HOSTLOOKUP_URL, INTERACTIVE_URL


def _resp(status, body):
    r = MagicMock()
    r.status_code = status
    r.json.return_value = body
    return r


def test_urls_have_no_port():
    assert HOSTLOOKUP_URL == "https://xts.rmoneyindia.co.in/hostlookup"
    assert INTERACTIVE_URL == "https://xts.rmoneyindia.co.in/interactive"


def test_login_posts_key_and_secret(monkeypatch):
    monkeypatch.setenv("BROKER_API_KEY", "appkey")
    monkeypatch.setenv("BROKER_API_SECRET", "secret")
    client = MagicMock()
    client.post.return_value = _resp(
        200, {"type": "success", "result": {"token": "tok", "userID": "AB123"}}
    )
    with (
        patch.object(auth_api, "get_httpx_client", return_value=client),
        patch.object(auth_api, "get_feed_token", return_value=("feed", "AB123", None)),
    ):
        assert auth_api.authenticate_broker() == ("tok", "feed", "AB123", None)
    url = client.post.call_args.args[0]
    assert url == f"{INTERACTIVE_URL}/user/session"
    assert client.post.call_args.kwargs["json"] == {
        "appKey": "appkey",
        "secretKey": "secret",
        "source": "WebAPI",
    }


def test_missing_market_keys_do_not_fail_login(monkeypatch):
    monkeypatch.setenv("BROKER_API_KEY", "k")
    monkeypatch.setenv("BROKER_API_SECRET", "s")
    client = MagicMock()
    client.post.return_value = _resp(
        200, {"type": "success", "result": {"token": "t", "userID": "U"}}
    )
    with (
        patch.object(auth_api, "get_httpx_client", return_value=client),
        patch.object(auth_api, "get_feed_token", return_value=(None, None, "no keys")),
    ):
        assert auth_api.authenticate_broker() == ("t", None, "U", None)


def test_refused_login_reports_description(monkeypatch):
    monkeypatch.setenv("BROKER_API_KEY", "k")
    monkeypatch.setenv("BROKER_API_SECRET", "s")
    client = MagicMock()
    client.post.return_value = _resp(400, {"type": "error", "description": "Invalid appKey"})
    with patch.object(auth_api, "get_httpx_client", return_value=client):
        token, feed, user, err = auth_api.authenticate_broker()
    assert token is None and feed is None and user is None
    assert "Invalid appKey" in err


def test_missing_credentials(monkeypatch):
    monkeypatch.delenv("BROKER_API_KEY", raising=False)
    monkeypatch.delenv("BROKER_API_SECRET", raising=False)
    assert auth_api.authenticate_broker()[3]


def test_market_data_keys_of_another_account_are_refused(monkeypatch):
    monkeypatch.setenv("BROKER_API_KEY", "k")
    monkeypatch.setenv("BROKER_API_SECRET", "s")
    client = MagicMock()
    client.post.return_value = _resp(
        200, {"type": "success", "result": {"token": "t", "userID": "A"}}
    )
    with (
        patch.object(auth_api, "get_httpx_client", return_value=client),
        patch.object(auth_api, "get_feed_token", return_value=("feed", "B", None)),
    ):
        token, feed, user, err = auth_api.authenticate_broker()
    assert (token, feed, user) == (None, None, None)
    assert "different RMoney account" in err
