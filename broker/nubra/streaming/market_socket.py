"""The connection to Nubra's Market Data V2 WebSocket.

The owner says which items it wants on each channel. The socket sends Nubra the
difference from what it already asked for, and asks for everything again after a
reconnect.
"""

import json
import threading
from collections.abc import Callable, Mapping
from typing import Any
from urllib.parse import urlencode

import websocket
from google.protobuf.message import DecodeError

from broker.nubra.streaming.market_frames import Update, read_frame
from utils.logging import get_logger

logger = get_logger(__name__)

#: An instrument's ref id, or an index's name.
Item = int | str
#: The items wanted on each channel.
Wanted = Mapping[str, set[Item]]

#: Nubra's close codes for a session it will not serve: missing or invalid token,
#: expired token, account without market data, token not from an API login.
_LOGIN_NEEDED_CODES = {4001, 4002, 4004, 4006}
#: Wait before looking again for a new login, and before asking again for symbols
#: that Nubra could not look up because it was reloading its instruments.
_RETRY_SECONDS = 60.0
_FIRST_RECONNECT_SECONDS = 2.0


class MarketSocket:
    """Keeps one connection up and its subscriptions equal to what is wanted."""

    def __init__(
        self,
        read_token: Callable[[], str | None],
        read_url: Callable[[str], str | None],
        on_updates: Callable[[list[Update]], None],
    ) -> None:
        """Prepare a connection; nothing is opened before ``connect``.

        Args:
            read_token: Returns the session token stored now. Read before every
                connection, because the token changes with each daily login.
            read_url: Returns the address for a token. Nubra asks for it to be
                read before every connection.
            on_updates: Receives each frame's updates, on the socket's thread.
        """
        self._read_token = read_token
        self._read_url = read_url
        self._on_updates = on_updates
        self._stop = threading.Event()
        self._connected = threading.Event()
        self._thread: threading.Thread | None = None
        self._ws: websocket.WebSocketApp | None = None
        self._login_needed = False
        self._resend: threading.Timer | None = None
        #: Held while subscriptions are compared and sent, so that two callers
        #: cannot send the same difference or send it out of order.
        self._lock = threading.RLock()
        self._wanted: dict[str, set[Item]] = {}
        self._asked: dict[str, set[Item]] = {}

    def connect(self) -> None:
        """Start connecting in the background."""
        self._thread = threading.Thread(target=self._run, daemon=True, name="NubraMarketData")
        self._thread.start()

    def wait_until_connected(self, timeout: float) -> bool:
        """Wait for the connection, returning whether it is up."""
        return self._connected.wait(timeout)

    def close(self) -> None:
        """Close the connection and end its thread."""
        self._stop.set()
        with self._lock:
            ws = self._ws
            if self._resend is not None:
                self._resend.cancel()
        if ws is not None:
            ws.close()
        if self._thread is not None and self._thread is not threading.current_thread():
            self._thread.join(timeout=5)

    def want(self, wanted: Wanted) -> None:
        """Set the items wanted on each channel and send Nubra what changed."""
        with self._lock:
            self._wanted = {channel: set(items) for channel, items in wanted.items()}
            self._send_changes()

    def _send_changes(self) -> None:
        """Send the difference between wanted and asked for. The caller holds the lock."""
        if self._ws is None or not self._connected.is_set():
            return
        try:
            for channel in sorted(self._wanted.keys() | self._asked.keys()):
                wanted = self._wanted.get(channel, set())
                asked = self._asked.setdefault(channel, set())
                self._send("unsubscribe", channel, asked - wanted)
                self._send("subscribe", channel, wanted - asked)
                self._asked[channel] = set(wanted)
        except (websocket.WebSocketException, OSError) as error:
            # The connection is going down; everything is asked for again on the next one.
            logger.warning(f"Nubra subscriptions were not sent: {error}")

    def _send(self, command: str, channel: str, items: set[Item]) -> None:
        if not items or self._ws is None:
            return
        body: dict[str, Any] = {
            "refIds": sorted(i for i in items if isinstance(i, int)),
            "indexes": sorted(i for i in items if isinstance(i, str)),
        }
        body = {name: values for name, values in body.items() if values}
        if channel == "candle":
            body["bucket"] = "1d"
        self._ws.send(f"{command} {channel} {json.dumps(body, separators=(',', ':'))}")

    def _run(self) -> None:
        """Connect, and reconnect until closed."""
        refused_token: str | None = None
        attempts = 0
        while not self._stop.is_set():
            token = self._read_token()
            if not token or token == refused_token:
                self._stop.wait(_RETRY_SECONDS)
                continue
            was_connected = False
            try:
                url = self._read_url(token)
                if url:
                    was_connected = self._run_connection(f"{url}?{urlencode({'token': token})}")
            except Exception:
                logger.exception("The Nubra market data connection failed")
            if self._login_needed:
                self._login_needed = False
                refused_token = token
                logger.error(
                    "Nubra did not accept the session for live prices. "
                    "Log in to Nubra again to restart them."
                )
                continue
            attempts = 0 if was_connected else attempts + 1
            self._stop.wait(min(_FIRST_RECONNECT_SECONDS * 2 ** min(attempts, 5), _RETRY_SECONDS))

    def _run_connection(self, address: str) -> bool:
        """Hold one connection until it ends, returning whether it came up."""
        ws = websocket.WebSocketApp(
            address,
            on_open=self._opened,
            on_message=self._received,
            on_error=self._failed,
            on_close=self._closed,
        )
        with self._lock:
            if self._stop.is_set():
                return False
            self._ws = ws
        try:
            ws.run_forever(ping_interval=20, ping_timeout=10)
        finally:
            with self._lock:
                came_up = self._connected.is_set()
                self._connected.clear()
                self._ws = None
        return came_up

    def _opened(self, _ws: websocket.WebSocketApp) -> None:
        logger.info("Connected to Nubra market data")
        with self._lock:
            self._asked = {}
            self._connected.set()
            self._send_changes()

    def _received(self, _ws: websocket.WebSocketApp, message: bytes | str) -> None:
        if isinstance(message, str):
            self._refused(message)
            return
        try:
            self._on_updates(read_frame(message))
        except DecodeError:
            logger.warning(f"Nubra sent a frame of {len(message)} bytes that cannot be read")
        except Exception:
            logger.exception("A Nubra price update could not be handled")

    def _refused(self, text: str) -> None:
        """Handle a text reply: Nubra sends one only when it refused something."""
        logger.warning(f"Nubra market data: {text[:500]}")
        if "refreshing" not in text.lower():
            return
        with self._lock:
            if self._stop.is_set() or (self._resend is not None and self._resend.is_alive()):
                return
            self._resend = threading.Timer(_RETRY_SECONDS, self._ask_again)
            self._resend.daemon = True
            self._resend.start()

    def _ask_again(self) -> None:
        with self._lock:
            self._asked = {}
            self._send_changes()

    def _failed(self, _ws: websocket.WebSocketApp, error: Exception) -> None:
        if getattr(error, "status_code", None) in (401, 403, 440):
            self._login_needed = True
        # The address holds the session token, so only the error's kind is logged.
        logger.warning(f"Nubra market data connection error: {type(error).__name__}")

    def _closed(self, _ws: websocket.WebSocketApp, code: int | None, _reason: str | None) -> None:
        logger.info(f"Nubra market data connection closed (code {code})")
        if code in _LOGIN_NEEDED_CODES:
            self._login_needed = True
