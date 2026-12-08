"""IIFL market-data feed: only the adapter reconnects a dropped Socket.IO client.

python-socketio stops its own reconnect loop only in shutdown(), not in
disconnect(), so when the proxy released a dropped IIFL adapter the old client
kept reconnecting with the old token and held an extra XTS socket. The drop is
driven through the library's own disconnect handler; no socket is opened.
"""

from typing import Any

from broker.iifl.streaming.iifl_websocket import IiflWebSocketClient


def test_a_dropped_feed_starts_no_library_reconnect(monkeypatch):
    client = IiflWebSocketClient(api_key="key", api_secret="secret", user_id="user")
    closed: list[IiflWebSocketClient] = []
    monkeypatch.setattr(client, "on_close", closed.append)
    started: list[Any] = []
    sio: Any = client.sio
    monkeypatch.setattr(
        sio, "start_background_task", lambda target, *a, **k: started.append(target)
    )
    sio.connected = True
    sio.namespaces = {"/": "sid"}
    sio.eio.state = "connected"

    sio._handle_eio_disconnect("transport close")

    assert closed == [client], "the adapter's close callback must still hear about the drop"
    assert started == [], "python-socketio started its own reconnect beside the adapter's"
