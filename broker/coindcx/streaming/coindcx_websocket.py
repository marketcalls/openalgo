"""
Minimal Socket.IO v2 (Engine.IO v3) client for stream.coindcx.com.

CoinDCX's feed speaks the old Socket.IO v2 protocol, which the current
python-socketio client cannot. The protocol is small, so it is spoken directly
over websocket-client:

    server -> "0{sid, pingInterval, pingTimeout}"   open
    server -> "40"                                  namespace connected
    client -> '42["join", {"channelName": ...}]'    join a channel
    server -> '42["<event>", {"event":..., "data": "<json string>"}]'
    client -> "2"   every pingInterval; server answers "3"

The client keeps a registry of joined channels and replays it on every
reconnect. Each connection is a generation: a callback or timer from a
replaced connection checks it is still current before doing anything.
"""

import json
import threading
import time

import websocket

from utils.logging import get_logger

logger = get_logger(__name__)

URL = "wss://stream.coindcx.com/socket.io/?EIO=3&transport=websocket"


class CoinDCXSocket:
    MAX_BACKOFF = 60.0

    def __init__(self, on_event, on_open=None, on_close=None, name="coindcx", url=URL, origin=None):
        self._on_event = on_event
        self._on_open = on_open
        self._on_close = on_close
        self.name = name
        self.url = url
        # The options host refuses a handshake that carries no Origin.
        self.origin = origin

        self._lock = threading.Lock()
        self._channels: set[str] = set()
        self._app = None  # current WebSocketApp; identity = generation
        self._ready = False
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._last_recv = 0.0
        self._ping_interval = 25.0
        self._ping_timeout = 20.0

    # -- public --------------------------------------------------------------

    @property
    def is_connected(self) -> bool:
        return self._ready

    def connect(self) -> None:
        """Start the reconnecting connection loop in a background thread."""
        with self._lock:
            if self._thread and self._thread.is_alive():
                return
            self._stop.clear()
            self._thread = threading.Thread(target=self._run, name=f"{self.name}-ws", daemon=True)
            self._thread.start()

    def close_connection(self) -> None:
        self._stop.set()
        with self._lock:
            app, self._app = self._app, None
            self._ready = False
            self._channels.clear()
            thread = self._thread
        if app is not None:
            try:
                app.close()
            except Exception:
                logger.debug("CoinDCX socket close error", exc_info=True)
        if thread and thread is not threading.current_thread():
            thread.join(timeout=5)

    def join(self, channel: str) -> None:
        with self._lock:
            self._channels.add(channel)
            ready = self._ready
        if ready:
            self._send_event("join", {"channelName": channel})

    def leave(self, channel: str) -> None:
        with self._lock:
            self._channels.discard(channel)
            ready = self._ready
        if ready:
            self._send_event("leave", {"channelName": channel})

    # -- connection loop -----------------------------------------------------

    def _run(self) -> None:
        backoff = 1.0
        while not self._stop.is_set():
            app = websocket.WebSocketApp(
                self.url,
                on_open=lambda ws: self._handle_open(ws),
                on_message=lambda ws, msg: self._handle_message(ws, msg),
                on_error=lambda ws, err: self._handle_error(ws, err),
                on_close=lambda ws, code, reason: self._handle_close(ws),
            )
            with self._lock:
                if self._stop.is_set():
                    return
                self._app = app
            started = time.monotonic()
            try:
                # Engine.IO v3 pings are the client's job; websocket-client's own
                # ping frames are not used.
                app.run_forever(ping_interval=0, origin=self.origin)
            except Exception:
                logger.exception("CoinDCX socket loop error")
            with self._lock:
                if self._app is app:
                    self._app = None
                    self._ready = False
            if self._stop.is_set():
                return
            # A connection that lived a while resets the backoff.
            backoff = 1.0 if time.monotonic() - started > 30 else min(backoff * 2, self.MAX_BACKOFF)
            logger.warning(f"CoinDCX socket closed; reconnecting in {backoff:.0f}s")
            self._stop.wait(backoff)

    def _current(self, ws) -> bool:
        return ws is self._app and not self._stop.is_set()

    def _handle_open(self, ws) -> None:
        if not self._current(ws):
            return
        self._last_recv = time.monotonic()
        threading.Thread(target=self._ping_loop, args=(ws,), daemon=True).start()

    def _handle_error(self, ws, err) -> None:
        if self._current(ws):
            logger.error(f"CoinDCX socket error: {err}")

    def _handle_close(self, ws) -> None:
        if not self._current(ws):
            return
        was_ready = self._ready
        self._ready = False
        if was_ready and self._on_close:
            try:
                self._on_close()
            except Exception:
                logger.exception("CoinDCX on_close callback failed")

    def _ping_loop(self, ws) -> None:
        """Send Engine.IO pings, and drop a connection that has gone silent."""
        while self._current(ws):
            if self._stop.wait(self._ping_interval):
                return
            if not self._current(ws):
                return
            silent = time.monotonic() - self._last_recv
            if silent > self._ping_interval + self._ping_timeout:
                logger.warning(f"CoinDCX socket silent for {silent:.0f}s; reconnecting")
                try:
                    ws.close()
                except Exception:
                    logger.debug("CoinDCX socket close error", exc_info=True)
                return
            try:
                ws.send("2")
            except Exception:
                return

    # -- protocol ------------------------------------------------------------

    def _handle_message(self, ws, message) -> None:
        if not self._current(ws) or not isinstance(message, str):
            return
        self._last_recv = time.monotonic()
        if message.startswith("0"):
            try:
                info = json.loads(message[1:])
                self._ping_interval = float(info.get("pingInterval", 25000)) / 1000.0
                self._ping_timeout = float(info.get("pingTimeout", 20000)) / 1000.0
            except (ValueError, TypeError):
                logger.warning("CoinDCX socket open packet not understood")
        elif message == "40":
            with self._lock:
                self._ready = True
                channels = sorted(self._channels)
            for channel in channels:  # replay after every (re)connect
                self._send_event("join", {"channelName": channel})
            if self._on_open:
                try:
                    self._on_open()
                except Exception:
                    logger.exception("CoinDCX on_open callback failed")
        elif message.startswith("42"):
            try:
                event, payload = json.loads(message[2:])
            except (ValueError, TypeError):
                return
            data = payload.get("data") if isinstance(payload, dict) else payload
            if isinstance(data, str):
                try:
                    data = json.loads(data)
                except ValueError:
                    return
            try:
                self._on_event(event, data)
            except Exception:
                logger.exception(f"CoinDCX handler failed for event {event}")
        # "3" (pong) and anything else only refresh _last_recv

    def _send_event(self, event: str, payload) -> None:
        app = self._app
        if app is None:
            return
        try:
            app.send("42" + json.dumps([event, payload]))
        except Exception as e:
            logger.warning(f"CoinDCX socket send failed: {e}")
