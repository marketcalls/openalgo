"""The quote cache every backend consumer reads: services/market_data_service.MarketDataService.

The websocket proxy feeds it every tick it relays, and the sandbox engine,
position MTM and trade management read LTPs from it. Each case drives the one
process-wide service with ticks of its own, on a clock of its own, and puts
the service back as it found it.
"""

from __future__ import annotations

import time as real_time
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from typing import Any
from unittest import mock

from evals.cache.runner import Verdict
from evals.common.context import SuiteContext

START = 1_800_000_000.0
LEVELS: dict[str, int] = {"ltp": 1, "quote": 2, "depth": 3, "all": 4}


class ServiceClock:
    """``time`` as the quote service sees it: ``time()`` is set by the case, the rest is real."""

    def __init__(self, now: float) -> None:
        self.now = now

    def time(self) -> float:
        return self.now

    def __getattr__(self, name: str) -> Any:
        return getattr(real_time, name)


def _subscriber_ids(service: Any) -> set[int]:
    ids: set[int] = set()
    for registry in (service.priority_subscribers, service.subscribers):
        for subscribers in list(registry.values()):
            ids.update(subscribers)
    return ids


@contextmanager
def quote_service(start: float = START) -> Iterator[tuple[Any, ServiceClock]]:
    """The process's quote service on a clock of the case's own, emptied before and after.

    Every subscriber the case added is removed afterwards.
    """
    from services import market_data_service as module

    service = module.get_market_data_service()
    clock = ServiceClock(start)
    before = _subscriber_ids(service)
    with mock.patch.object(module, "time", clock):
        service.clear_cache()
        try:
            yield service, clock
        finally:
            for subscriber in sorted(_subscriber_ids(service) - before):
                service.unsubscribe_from_updates(subscriber)
            service.clear_cache()


def tick(symbol: str, exchange: str, mode: int, ltp: float) -> dict[str, Any]:
    """A packet as the websocket proxy hands it to the service; no broker timestamp, so the service stamps it."""
    data: dict[str, Any] = {"ltp": ltp}
    if mode >= 2:
        data.update(open=ltp - 2, high=ltp + 1, low=ltp - 3, close=ltp - 1, volume=1000)
    if mode == 3:
        data["depth"] = {
            "buy": [{"price": ltp - 0.05, "quantity": 10, "orders": 1}],
            "sell": [{"price": ltp + 0.05, "quantity": 12, "orders": 1}],
        }
    return {"symbol": symbol, "exchange": exchange, "mode": mode, "data": data}


def ltp_age_limit(ctx: SuiteContext, case: Mapping[str, Any]) -> Verdict:
    """get_ltp answers an LTP only while it is younger than the service's own staleness limit."""
    verdict = Verdict()
    limit = float(case["max_age_s"])
    served: dict[str, bool] = {}
    with quote_service() as (service, clock):
        service.process_market_data(tick("SBIN", "NSE", 1, 812.35))
        for age in case["ages_s"]:
            clock.now = START + float(age)
            answered = service.get_ltp_value("SBIN", "NSE") is not None
            served[str(age)] = answered
            if float(age) <= limit:
                verdict.expect(
                    answered, f"an LTP {age} s old, within the {limit:g} s limit, is not served"
                )
            else:
                verdict.expect(not answered, f"an LTP {age} s old is served as the current price")
    oldest = max((float(age) for age, answered in served.items() if answered), default=0.0)
    verdict.measure("oldest_served_s", oldest, "s")
    verdict.payload = {"limit_s": limit, "served_by_age_s": served}
    verdict.evidence = f"served by age: {served}"
    return verdict


def cache_bounded_after_unsubscribe(ctx: SuiteContext, case: Mapping[str, Any]) -> Verdict:
    """Ticks for symbols nobody follows any more leave the cache once they pass the staleness limit."""
    verdict = Verdict()
    rounds, per_round = int(case["rounds"]), int(case["symbols_per_round"])
    limit = float(case["max_age_s"])
    keys: list[str] = []
    with quote_service() as (service, clock):
        for number in range(rounds):
            names = [f"EVQ{number:03d}X{index:04d}" for index in range(per_round)]
            followed = {f"NSE:{name}" for name in names}
            subscriber = service.subscribe_critical(lambda packet: None, followed, "evals-churn")
            for name in names:
                service.process_market_data(tick(name, "NSE", 1, 100.0 + number))
            service.unsubscribe_from_updates(subscriber)
            keys.extend(sorted(followed))
            clock.now += 1.0
        peak = len(service.market_data_cache)
        clock.now += limit + 1.0
        service.get_ltp_value("SBIN", "NSE")
        kept = sum(1 for key in keys if key in service.market_data_cache)
        prices = len(service.validator.last_known_prices)
    allowed = int(case["max_entries_kept"])
    verdict.expect(
        kept <= allowed,
        f"{kept} of {len(keys)} symbols nobody follows are still cached {limit + 1:g} s after their last tick",
    )
    verdict.measure("entries_kept", kept, "entries")
    verdict.measure("entries_peak", peak, "entries")
    verdict.measure("price_history_kept", prices, "entries")
    verdict.evidence = (
        f"peak {peak} entries, {kept} kept after the limit, {prices} prices in the validator"
    )
    return verdict


def _deliveries(service: Any, packet_mode: int) -> dict[str, set[str]]:
    """Which subscriber kinds, priority and legacy, one packet of ``packet_mode`` reaches."""
    from services.market_data_service import SubscriberPriority

    reached: dict[str, set[str]] = {"priority": set(), "legacy": set()}
    for kind in LEVELS:
        service.subscribe_with_priority(
            SubscriberPriority.HIGH,
            kind,
            lambda packet, kind=kind: reached["priority"].add(kind),
            {"NSE:SBIN"},
            f"evals-{kind}",
        )
        service.subscribe_to_updates(
            kind, lambda packet, kind=kind: reached["legacy"].add(kind), {"NSE:SBIN"}
        )
    service.process_market_data(tick("SBIN", "NSE", packet_mode, 812.35))
    return reached


def mode_superset_fan_out(ctx: SuiteContext, case: Mapping[str, Any]) -> Verdict:
    """A packet of a mode reaches every subscriber of that mode and of every lower one: depth includes quote includes LTP."""
    verdict = Verdict()
    seen: dict[str, dict[str, list[str]]] = {}
    for mode_text, expected in case["expected"].items():
        with quote_service() as (service, _clock):
            reached = _deliveries(service, int(mode_text))
        seen[mode_text] = {kind: sorted(kinds) for kind, kinds in reached.items()}
        for registration, kinds in reached.items():
            for missing in sorted(set(expected) - kinds):
                verdict.miss(
                    f"a mode {mode_text} packet does not reach a {registration} {missing} subscriber"
                )
            for extra in sorted(kinds - set(expected)):
                verdict.miss(
                    f"a mode {mode_text} packet reaches a {registration} {extra} subscriber"
                )
    verdict.payload = seen
    verdict.evidence = f"reached: {seen}"
    return verdict


def depth_tick_feeds_ltp_consumers(ctx: SuiteContext, case: Mapping[str, Any]) -> Verdict:
    """A depth tick moves the cached LTP and reaches LTP consumers, as #1453 asked."""
    verdict = Verdict()
    critical: list[float] = []
    legacy: list[float] = []
    depth: list[float] = []
    with quote_service() as (service, _clock):
        service.subscribe_critical(
            lambda p: critical.append(p["data"]["ltp"]), {"NSE:SBIN"}, "evals-sl"
        )
        service.subscribe_to_updates("ltp", lambda p: legacy.append(p["data"]["ltp"]), {"NSE:SBIN"})
        service.subscribe_to_updates(
            "depth", lambda p: depth.append(p["data"]["ltp"]), {"NSE:SBIN"}
        )
        service.process_market_data(tick("SBIN", "NSE", 1, float(case["ltp_tick"])))
        service.process_market_data(tick("SBIN", "NSE", 3, float(case["depth_tick"])))
        cached = service.get_ltp_value("SBIN", "NSE")
    want = float(case["depth_tick"])
    verdict.expect(
        cached == want, f"the cached LTP after the depth tick is {cached}, want {want:g}"
    )
    verdict.expect(
        critical[-1:] == [want], f"the trade management subscriber last saw {critical[-1:]}"
    )
    verdict.expect(legacy[-1:] == [want], f"the LTP subscriber last saw {legacy[-1:]}")
    verdict.expect(depth == [want], f"the depth subscriber saw {depth}")
    verdict.evidence = f"cached {cached}; critical {critical}; ltp {legacy}; depth {depth}"
    return verdict
