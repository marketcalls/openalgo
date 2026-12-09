"""The send paths both chat apps share: an order alert, a bot report and the notify routes."""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping
from concurrent.futures import Future, wait
from contextlib import contextmanager
from typing import Any

from evals.messaging.telegram import USER
from evals.messaging.world import MessagingWorld


def _waited(submit: Callable[..., Future[Any]]) -> Callable[..., Future[Any]]:
    def waited(fn: Callable[..., Any], /, *args: Any, **kwargs: Any) -> Future[Any]:
        future = submit(fn, *args, **kwargs)
        wait([future])
        return future

    return waited


@contextmanager
def sent_at_once(*executors: Any) -> Iterator[None]:
    """Make each alert pool's ``submit`` return only once the job is done, so a send is counted when it is made."""
    for executor in executors:
        executor.submit = _waited(executor.submit)
    try:
        yield
    finally:
        for executor in executors:
            del executor.submit


def _channel(name: str) -> Any:
    from services.alerts.registry import CHANNELS

    return next(channel for channel in CHANNELS if channel.name == name)


def order_event(api_key: str) -> Any:
    """An order placed through the API, as the order services publish it."""
    from events.order_events import OrderPlacedEvent

    order = {"symbol": "SBIN", "exchange": "NSE", "action": "BUY", "quantity": "1"}
    return OrderPlacedEvent(
        mode="live",
        api_type="placeorder",
        strategy="Eval",
        symbol="SBIN",
        exchange="NSE",
        action="BUY",
        quantity=1,
        pricetype="MARKET",
        product="MIS",
        orderid="EVAL1",
        request_data={**order, "pricetype": "MARKET", "product": "MIS", "strategy": "Eval"},
        response_data={"status": "success", "orderid": "EVAL1"},
        api_key=api_key,
    )


def bot_report() -> Any:
    """A bot's report of a routine it ran with nobody watching."""
    from events.agent_events import BotReportEvent

    return BotReportEvent(
        username=USER,
        bot="Desk",
        kind="result",
        origin="routine",
        subject="Check SBIN",
        text="SBIN is steady.",
    )


def deliver(channel: str, event: Any) -> None:
    """Raise the alert ``event`` raises and hand it to one channel, as the alert subscriber does."""
    from services.alerts import router

    alert = router.alert_for(event)
    if alert is None:
        raise RuntimeError(f"{type(event).__name__} raised no alert")
    router.deliver(_channel(channel), alert)


def _api_client(world: MessagingWorld) -> Any:
    if "api_client" not in world.shared:
        from evals.common.app import blueprint_app
        from restx_api import api_v1_bp

        world.shared["api_client"] = blueprint_app(api_v1_bp).test_client()
    return world.shared["api_client"]


def notify(world: MessagingWorld, path: str, body: Mapping[str, Any]) -> int:
    """POST ``body`` to an ``/api/v1`` notify route; the status."""
    response = _api_client(world).post(f"/api/v1/{path}", json={"apikey": world.api_key, **body})
    return int(response.status_code)
