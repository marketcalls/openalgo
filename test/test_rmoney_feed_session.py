"""RMoney allows one market-data session per key: REST and the stream share it."""

from unittest.mock import patch

import pytest

from broker.rmoney.api import auth_api


@pytest.fixture(autouse=True)
def _reset(tmp_path, monkeypatch):
    monkeypatch.setattr(auth_api, "_SESSION_FILE", str(tmp_path / "tmp" / "feed.json"))
    monkeypatch.setattr(auth_api, "encrypt_token", lambda t: "enc:" + t)
    monkeypatch.setattr(auth_api, "decrypt_token", lambda t: t[4:] if t.startswith("enc:") else "")
    yield


def test_first_caller_logs_in_and_later_callers_share_the_token():
    with patch.object(auth_api, "get_feed_token", return_value=("t1", "U", None)) as login:
        assert auth_api.shared_feed_token() == ("t1", "U", None)
        assert auth_api.shared_feed_token() == ("t1", "U", None)
    assert login.call_count == 1


def test_a_refused_token_logs_in_once_for_concurrent_callers():
    auth_api._write_session("old", "U")
    with patch.object(auth_api, "get_feed_token", return_value=("new", "U", None)) as login:
        first = auth_api.shared_feed_token(stale="old")
        second = auth_api.shared_feed_token(stale="old")  # also saw "old" fail
    assert first[0] == second[0] == "new"
    assert login.call_count == 1


def test_a_failed_login_keeps_the_error_and_no_token():
    with patch.object(auth_api, "get_feed_token", return_value=(None, None, "Data Not found")):
        assert auth_api.shared_feed_token() == (None, None, "Data Not found")
    assert auth_api.current_feed_token() is None


def test_the_login_at_connect_becomes_the_shared_session(monkeypatch):
    monkeypatch.setenv("BROKER_API_KEY", "k")
    monkeypatch.setenv("BROKER_API_SECRET", "s")
    from unittest.mock import MagicMock

    client = MagicMock()
    client.post.return_value.status_code = 200
    client.post.return_value.json.return_value = {
        "type": "success",
        "result": {"token": "tok", "userID": "AB1"},
    }
    with (
        patch.object(auth_api, "get_httpx_client", return_value=client),
        patch.object(auth_api, "get_feed_token", return_value=("feed1", "AB1", None)),
    ):
        assert auth_api.authenticate_broker()[1] == "feed1"
    assert auth_api.current_feed_token() == "feed1"


def test_the_stream_asks_the_shared_session_and_renews_a_refused_token():
    from broker.rmoney.streaming.rmoney_websocket import RMoneyWebSocketClient

    client = RMoneyWebSocketClient(api_key="k", api_secret="s", user_id="U")
    with patch(
        "broker.rmoney.streaming.rmoney_websocket.shared_feed_token",
        side_effect=[("t1", "AB1", None), ("t2", "AB1", None)],
    ) as shared:
        assert client.marketdata_login() and client.market_data_token == "t1"
        assert client.marketdata_login(force=True) and client.market_data_token == "t2"
    assert shared.call_args_list[0].kwargs == {"stale": None}
    assert shared.call_args_list[1].kwargs == {"stale": "t1"}


def test_the_other_process_sees_the_token_the_first_one_logged_in_with():
    """The WebSocket proxy and the REST server are two processes: the token is in a file."""
    with patch.object(auth_api, "get_feed_token", return_value=("t1", "U", None)):
        auth_api.shared_feed_token()
    # Another process: nothing in memory, only the file.
    with patch.object(auth_api, "get_feed_token", return_value=("t2", "U", None)) as login:
        assert auth_api.shared_feed_token() == ("t1", "U", None)
    assert login.call_count == 0


def test_the_saved_market_data_keys_are_used_before_the_environment(monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import MagicMock

    monkeypatch.setenv("BROKER_API_KEY_MARKET", "env-key")
    monkeypatch.setenv("BROKER_API_SECRET_MARKET", "env-secret")
    client = MagicMock()
    client.post.return_value.status_code = 200
    client.post.return_value.json.return_value = {
        "type": "success",
        "result": {"token": "t", "userID": "U"},
    }
    saved = SimpleNamespace(api_key_market="saved-key", api_secret_market="saved-secret")
    with (
        patch("utils.broker_keys.resolve", return_value=saved),
        patch.object(auth_api, "get_httpx_client", return_value=client),
    ):
        assert auth_api.get_feed_token()[0] == "t"
    assert client.post.call_args.kwargs["json"]["appKey"] == "saved-key"
    assert client.post.call_args.kwargs["json"]["secretKey"] == "saved-secret"


def test_the_stream_reconnects_when_another_caller_renews_the_token():
    from unittest.mock import MagicMock

    from broker.rmoney.streaming.rmoney_websocket import RMoneyWebSocketClient

    client = RMoneyWebSocketClient(api_key="k", api_secret="s", user_id="U")
    client.market_data_token = "old"  # type: ignore[assignment]
    sio = MagicMock(connected=True)
    client.sio = sio  # type: ignore[assignment]
    stop = MagicMock()
    stop.wait.side_effect = [False, True]  # one check, then stop
    with patch("broker.rmoney.streaming.rmoney_websocket.current_feed_token", return_value="new"):
        client._token_watch(stop)
    sio.disconnect.assert_called_once()
    # The reconnect reads the renewed token from the shared file: no new login.
    assert client._login_failed is False


def test_the_stream_leaves_a_current_token_alone():
    from unittest.mock import MagicMock

    from broker.rmoney.streaming.rmoney_websocket import RMoneyWebSocketClient

    client = RMoneyWebSocketClient(api_key="k", api_secret="s", user_id="U")
    client.market_data_token = "same"  # type: ignore[assignment]
    sio = MagicMock(connected=True)
    client.sio = sio  # type: ignore[assignment]
    stop = MagicMock()
    stop.wait.side_effect = [False, True]
    with patch("broker.rmoney.streaming.rmoney_websocket.current_feed_token", return_value="same"):
        client._token_watch(stop)
    sio.disconnect.assert_not_called()


def test_only_a_refused_token_forces_a_new_login():
    from broker.rmoney.streaming.rmoney_websocket import RMoneyWebSocketClient

    refused = RMoneyWebSocketClient._token_refused
    assert refused("e-session-0007 Invalid Token")
    assert refused("401 Unauthorized")
    assert not refused("Connection refused")
    assert not refused("packet queue is empty, aborting")
