import asyncio
import json
import os
import threading
import time
from typing import Any

from database.token_db import get_br_symbol
from utils.logging import get_logger
from websocket_proxy.base_adapter import BaseBrokerWebSocketAdapter

logger = get_logger(__name__)

WS_URL = os.getenv("XT_WS_PUBLIC_URL", "wss://fstream.xt.com/ws/market")


def _f(value: Any, default: float = 0.0) -> float:
    try:
        if value is None or value == "":
            return default
        return float(value)
    except (TypeError, ValueError):
        return default


def _topic(exchange: str, symbol: str, mode: int) -> str:
    suffix = {1: "LTP", 2: "QUOTE", 3: "DEPTH"}.get(mode, "QUOTE")
    return f"{exchange}_{symbol}_{suffix}"


class XtWebSocketAdapter(BaseBrokerWebSocketAdapter):
    """Minimal XT.com public market-data adapter (USDT-M/spot public WS)."""

    def __init__(self, use_shared_zmq: bool = False, shared_publisher: Any = None) -> None:
        super().__init__(use_shared_zmq=use_shared_zmq, shared_publisher=shared_publisher)
        self.broker_name = "xt"
        self.user_id: str | None = None
        self.ws = None
        self._ws_thread: threading.Thread | None = None
        self._ping_thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self._running = False
        self._subs: dict[tuple[str, str, int], dict[str, Any]] = {}
        self._by_brsymbol: dict[str, list[dict[str, Any]]] = {}
        self.connected = False
        self._loop: asyncio.AbstractEventLoop | None = None
        self._send_queue: asyncio.Queue[str] | None = None

    def initialize(
        self, broker_name: str, user_id: str, auth_data: dict[str, Any] | None = None
    ) -> None:
        self.broker_name = broker_name
        self.user_id = user_id
        self.auth_data = auth_data or {}

    def connect(self) -> dict[str, Any]:
        with self._lock:
            if self._running and self.connected:
                return self._create_success_response("Already connected")
            self._running = True
        self._start_ws()
        return self._create_success_response("XT websocket connecting")

    def _start_ws(self) -> None:
        if self._ws_thread and self._ws_thread.is_alive():
            return
        self._ws_thread = threading.Thread(target=self._run_loop, daemon=True)
        self._ws_thread.start()

    def _run_loop(self) -> None:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        self._loop = loop
        self._send_queue = asyncio.Queue()
        try:
            loop.run_until_complete(self._run_ws())
        finally:
            try:
                loop.close()
            except Exception:
                pass
            self._loop = None
            self._send_queue = None

    async def _run_ws(self) -> None:
        try:
            import websockets
        except Exception as e:
            logger.error(f"websockets package is required for XT streaming: {e}")
            self._running = False
            return

        while self._running:
            try:
                # permessage-deflate required by XT (doc: required from 2026-12-10).
                async with websockets.connect(
                    WS_URL,
                    ping_interval=None,
                    compression="deflate",
                    max_size=2**20,
                ) as ws:
                    self.ws = ws
                    self.connected = True
                    logger.info("XT websocket connected")
                    await self._resubscribe_all()
                    sender = asyncio.create_task(self._sender(ws))
                    pinger = asyncio.create_task(self._pinger(ws))
                    try:
                        async for message in ws:
                            if not self._running:
                                break
                            if message == "pong":
                                continue
                            self._handle_message(message)
                    finally:
                        sender.cancel()
                        pinger.cancel()
                        self.connected = False
            except Exception as e:
                self.connected = False
                logger.error(f"XT websocket error: {e}")
            if self._running:
                await asyncio.sleep(2)

    async def _sender(self, ws: Any) -> None:
        assert self._send_queue is not None
        while self._running:
            msg = await self._send_queue.get()
            await ws.send(msg)

    async def _pinger(self, ws: Any) -> None:
        while self._running:
            await asyncio.sleep(20)
            try:
                await ws.send("ping")
            except Exception:
                return

    async def _resubscribe_all(self) -> None:
        with self._lock:
            items = list(self._subs.values())
        for item in items:
            await self._enqueue({"method": "SUBSCRIBE", "params": [item["stream"]], "id": item["id"]})

    async def _enqueue(self, payload: dict[str, Any]) -> None:
        if self._send_queue is None:
            raise RuntimeError("XT websocket is not connected")
        await self._send_queue.put(json.dumps(payload))

    def _send(self, payload: dict[str, Any]) -> None:
        loop = self._loop
        q = self._send_queue
        if not loop or not q or not self.connected:
            raise RuntimeError("XT websocket is not connected")
        fut = asyncio.run_coroutine_threadsafe(self._enqueue(payload), loop)
        fut.result(timeout=5)

    def _stream_name(self, brsymbol: str, mode: int) -> str:
        if mode == 3:
            return f"depth@{brsymbol},20,1000ms"
        return f"agg_ticker@{brsymbol}"

    def subscribe(
        self, symbol: str, exchange: str, mode: int = 2, depth_level: int = 5
    ) -> dict[str, Any]:
        brsymbol = get_br_symbol(symbol, exchange) or str(symbol).lower()
        stream = self._stream_name(brsymbol, mode)
        key = (exchange, symbol, mode)
        entry = {
            "symbol": symbol,
            "exchange": exchange,
            "brsymbol": brsymbol,
            "mode": mode,
            "stream": stream,
            "id": f"{symbol}_{mode}",
        }
        with self._lock:
            self._subs[key] = entry
            self._by_brsymbol.setdefault(brsymbol.lower(), []).append(entry)

        if not self.connected:
            if not self._running:
                self.connect()
            return self._create_success_response(
                f"Subscription queued for {symbol}.{exchange}", symbol=symbol, exchange=exchange, mode=mode
            )

        try:
            self._send({"method": "SUBSCRIBE", "params": [stream], "id": entry["id"]})
            return self._create_success_response(
                f"Subscribed {symbol}.{exchange}", symbol=symbol, exchange=exchange, mode=mode
            )
        except Exception as e:
            return self._create_error_response("SUBSCRIPTION_ERROR", str(e))

    def unsubscribe(self, symbol: str, exchange: str, mode: int = 2) -> dict[str, Any]:
        key = (exchange, symbol, mode)
        with self._lock:
            entry = self._subs.pop(key, None)
            if entry:
                br = entry["brsymbol"].lower()
                self._by_brsymbol[br] = [x for x in self._by_brsymbol.get(br, []) if x["id"] != entry["id"]]
                if not self._by_brsymbol[br]:
                    self._by_brsymbol.pop(br, None)
        if not entry:
            return self._create_success_response(f"No active subscription for {symbol}.{exchange}")
        try:
            if self.connected:
                self._send({"method": "UNSUBSCRIBE", "params": [entry["stream"]], "id": entry["id"]})
        except Exception as e:
            logger.warning(f"XT unsubscribe error: {e}")
        return self._create_success_response(
            f"Unsubscribed {symbol}.{exchange}", symbol=symbol, exchange=exchange, mode=mode
        )

    def _handle_message(self, message: str) -> None:
        try:
            data = json.loads(message)
        except Exception:
            return
        if not isinstance(data, dict):
            return
        if "code" in data and "event" not in data:
            return
        topic = str(data.get("topic") or "")
        event = str(data.get("event") or "")
        payload = data.get("data")
        if not isinstance(payload, dict):
            return

        brsymbol = ""
        if "@" in event:
            brsymbol = event.split("@", 1)[1].split(",", 1)[0].lower()
        if not brsymbol:
            brsymbol = str(payload.get("s") or "").lower()
        if not brsymbol:
            return

        with self._lock:
            subs = list(self._by_brsymbol.get(brsymbol, []))

        for sub in subs:
            mode = sub["mode"]
            if topic == "agg_ticker" and mode in (1, 2):
                self._publish_ticker(sub, payload)
            elif topic == "depth" and mode == 3:
                self._publish_depth(sub, payload)

    def _publish_ticker(self, sub: dict[str, Any], payload: dict[str, Any]) -> None:
        symbol = sub["symbol"]
        exchange = sub["exchange"]
        mode = sub["mode"]
        ltp = _f(payload.get("c"))
        market_data = {
            "symbol": symbol,
            "exchange": exchange,
            "mode": mode,
            "ltp": ltp,
            "last_price": ltp,
            "open": _f(payload.get("o")),
            "high": _f(payload.get("h")),
            "low": _f(payload.get("l")),
            "close": ltp,
            "volume": _f(payload.get("a")),
            "bid": _f(payload.get("bp")),
            "ask": _f(payload.get("ap")),
            "timestamp": int(_f(payload.get("t"), time.time() * 1000)),
        }
        self.publish_market_data(_topic(exchange, symbol, mode), market_data)

    def _publish_depth(self, sub: dict[str, Any], payload: dict[str, Any]) -> None:
        symbol = sub["symbol"]
        exchange = sub["exchange"]
        mode = sub["mode"]
        bids_raw = payload.get("b") or []
        asks_raw = payload.get("a") or []
        bids = [{"price": _f(r[0]), "quantity": _f(r[1])} for r in bids_raw if isinstance(r, (list, tuple)) and len(r) >= 2][:20]
        asks = [{"price": _f(r[0]), "quantity": _f(r[1])} for r in asks_raw if isinstance(r, (list, tuple)) and len(r) >= 2][:20]
        ltp = bids[0]["price"] if bids else (asks[0]["price"] if asks else 0.0)
        market_data = {
            "symbol": symbol,
            "exchange": exchange,
            "mode": mode,
            "ltp": ltp,
            "bids": bids,
            "asks": asks,
            "timestamp": int(time.time() * 1000),
        }
        self.publish_market_data(_topic(exchange, symbol, mode), market_data)

    def disconnect(self) -> None:
        self._running = False
        self.connected = False
        ws = self.ws
        self.ws = None
        if ws and self._loop:
            try:
                asyncio.run_coroutine_threadsafe(ws.close(), self._loop)
            except Exception:
                pass
        self.cleanup_zmq()
