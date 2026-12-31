"""Regression tests ensuring XTS Socket.IO clients disable built-in auto-reconnect."""

import importlib
from unittest.mock import MagicMock, patch

import pytest


@pytest.mark.parametrize(
    ("module_path", "class_name"),
    [
        ("broker.jainamxts.streaming.jainamxts_websocket", "JainamXTSWebSocketClient"),
        ("broker.compositedge.streaming.compositedge_websocket", "CompositedgeWebSocketClient"),
        ("broker.ibulls.streaming.ibulls_websocket", "IbullsWebSocketClient"),
    ],
)
def test_xts_socketio_client_disables_autoreconnect(module_path: str, class_name: str) -> None:
    """Each XTS adapter owns reconnection, so socketio.Client must set reconnection=False."""
    mod = importlib.import_module(module_path)
    ws_cls = getattr(mod, class_name)

    with patch.object(mod.socketio, "Client", return_value=MagicMock()) as client_ctor:
        ws_cls(
            api_key="test-key",
            api_secret="test-secret",
            user_id="test-user",
            base_url="https://example.invalid",
        )

    assert client_ctor.called
    assert client_ctor.call_args.kwargs.get("reconnection") is False
