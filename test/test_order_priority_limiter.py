"""An order's reads pass the polling queue, and no window ever goes over its cap."""

from __future__ import annotations

import asyncio
import random
import threading
import time
from types import SimpleNamespace

import pytest
from broker_queue_clock import BrokerQueueClock, most_in_any

import utils.order_priority_limiter as limiter_module
from utils import runtime
from utils.broker_backpressure import BrokerBusyError
from utils.order_priority_limiter import OrderPriorityLimiter, in_order_read, order_read

PER_SECOND, PER_MINUTE = 9, 110


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> BrokerQueueClock:
    return BrokerQueueClock(monkeypatch)


@pytest.fixture
def limiter() -> OrderPriorityLimiter:
    return OrderPriorityLimiter("test", PER_SECOND, PER_MINUTE)


class Traffic:
    """Records when each kind of request was let through."""

    def __init__(self, clock: BrokerQueueClock, limiter: OrderPriorityLimiter) -> None:
        self.clock, self.limiter = clock, limiter
        self.polls: list[float] = []
        self.orders: list[float] = []
        self.order_waits: list[float] = []
        self.refused = 0

    def poll(self) -> None:
        try:
            self.limiter.acquire()
        except BrokerBusyError:
            self.refused += 1
        else:
            self.polls.append(self.clock.now)

    def order(self) -> None:
        asked = self.clock.now
        with order_read():
            self.limiter.acquire()
        self.orders.append(self.clock.now)
        self.order_waits.append(self.clock.now - asked)

    def start(self, work, times: list[float]) -> None:
        for when in times:
            self.clock.at(when, work)


def test_an_order_read_passes_a_queue_that_is_minutes_long(clock, limiter) -> None:
    traffic = Traffic(clock, limiter)
    traffic.start(traffic.poll, [0.0] * 300)
    traffic.start(traffic.order, [20.0])
    clock.run(50)

    assert traffic.order_waits == [0.0]
    assert len(traffic.polls) == 94


def test_two_order_reads_find_room_in_a_second_polling_has_filled(clock, limiter) -> None:
    traffic = Traffic(clock, limiter)
    traffic.start(traffic.poll, [0.0] * 50)
    traffic.start(traffic.order, [0.0, 0.0])
    clock.run(0.5)

    assert traffic.order_waits == [0.0, 0.0]
    assert len(traffic.polls) == 7


@pytest.mark.parametrize("seed", range(5))
def test_no_window_goes_over_its_cap_under_a_random_mix(clock, limiter, seed) -> None:
    chance = random.Random(seed)
    traffic = Traffic(clock, limiter)
    for burst in range(0, 300, 30):
        traffic.start(
            traffic.poll, [burst + chance.random() for _ in range(chance.randint(20, 90))]
        )
    traffic.start(traffic.order, [chance.uniform(0, 300) for _ in range(250)])
    clock.run(900)

    sent = traffic.polls + traffic.orders
    assert len(traffic.orders) == 250
    assert most_in_any(sent, 1.0) <= PER_SECOND
    assert most_in_any(sent, 60.0) <= PER_MINUTE


def test_a_flood_of_orders_slows_polling_and_does_not_stop_it(clock, limiter) -> None:
    traffic = Traffic(clock, limiter)
    traffic.start(traffic.order, [i * 0.1 for i in range(3000)])
    traffic.start(traffic.poll, [i * 1.0 for i in range(300)])
    clock.run(300)

    for minute in range(5):
        start = 1_800_000_000.0 + minute * 60
        assert sum(start <= t < start + 60 for t in traffic.polls) >= 30
    assert most_in_any(traffic.polls + traffic.orders, 60.0) <= PER_MINUTE


def test_polling_is_served_in_the_order_it_asked(clock, limiter) -> None:
    served: list[int] = []

    def poll(number: int) -> None:
        limiter.acquire()
        served.append(number)

    for number in range(150):
        clock.at(number * 0.001, lambda number=number: poll(number))
    clock.run(200)
    assert served == list(range(150))


def test_a_wait_over_the_gthread_ceiling_is_refused_and_not_counted(
    clock, limiter, monkeypatch
) -> None:
    monkeypatch.setattr(runtime, "gthread_active", lambda: True)
    traffic = Traffic(clock, limiter)
    traffic.start(traffic.poll, [0.0] * 300)
    traffic.start(traffic.order, [1.0])
    clock.run(59)
    assert traffic.refused > 0
    assert len(traffic.polls) + traffic.refused == 300
    assert traffic.order_waits == [0.0]

    clock.run(60)
    traffic.start(traffic.poll, [0.0])
    refused_before = traffic.refused
    clock.run(1)
    assert traffic.refused == refused_before


def test_without_gthread_a_long_wait_is_waited_out(clock, limiter, monkeypatch) -> None:
    monkeypatch.setattr(runtime, "gthread_active", lambda: False)
    traffic = Traffic(clock, limiter)
    traffic.start(traffic.poll, [0.0] * 300)
    clock.run(400)
    assert (len(traffic.polls), traffic.refused) == (300, 0)


@pytest.mark.parametrize("evenly", [True, False], ids=["evenly", "in bursts"])
@pytest.mark.parametrize(
    ("a_minute", "served", "longest_wait"),
    [(80, 80, 0), (94, 94, 0), (105, 105, 0), (110, 106, 150), (150, 106, 600)],
)
def test_half_an_hour_of_polling_does_not_queue_without_end(
    clock, limiter, monkeypatch, a_minute, served, longest_wait, evenly
) -> None:
    """In bursts everything is asked for at once, twice a minute, as pages do."""
    monkeypatch.setattr(runtime, "gthread_active", lambda: False)
    traffic = Traffic(clock, limiter)
    waits: list[tuple[float, float]] = []

    def poll() -> None:
        asked = clock.now
        traffic.poll()
        waits.append((asked, clock.now - asked))

    for i in range(a_minute * 30):
        clock.at(i * 60 / a_minute if evenly else i // (a_minute // 2) * 30, poll)
    clock.run(1800)
    later_half = [t for t in traffic.polls if t > clock.now - 900]
    clock.run(1200)

    assert len(waits) == a_minute * 30
    assert most_in_any(traffic.polls, 60.0) <= PER_MINUTE
    assert len(later_half) / 15 >= served - 2
    burst = 0 if evenly else 60
    assert waits[-1][1] <= longest_wait + burst
    assert (traffic.refused > 0) == (a_minute == 150)


@pytest.mark.parametrize("a_minute", [80, 94, 105, 110, 150])
@pytest.mark.parametrize("evenly", [True, False], ids=["evenly", "in bursts"])
def test_an_order_does_not_wait_for_what_polling_borrowed(clock, limiter, a_minute, evenly) -> None:
    """Four reads at once go at once; sixteen at once follow within a moment each."""
    traffic = Traffic(clock, limiter)
    for i in range(a_minute * 15):
        clock.at(i * 60 / a_minute if evenly else i // (a_minute // 2) * 30, traffic.poll)
    chance = random.Random(a_minute)
    clock.run(300)
    for _ in range(6):
        traffic.start(traffic.order, [0.0] * 4)
        clock.run(chance.uniform(61, 90))
    assert max(traffic.order_waits) <= 1.0

    traffic.order_waits.clear()
    traffic.start(traffic.order, [0.0] * 16)
    clock.run(60)
    assert max(traffic.order_waits) <= 12 * 0.6 + 1.0
    assert most_in_any(traffic.polls + traffic.orders, 60.0) <= PER_MINUTE


def test_a_thousand_quotes_asked_for_at_once_are_all_answered(clock, limiter) -> None:
    traffic = Traffic(clock, limiter)
    traffic.start(traffic.poll, [0.0] * 1000)
    clock.run(700)
    assert (len(traffic.polls), traffic.refused) == (1000, 0)


def test_a_lowered_cap_applies_to_requests_already_waiting(clock, limiter) -> None:
    traffic = Traffic(clock, limiter)
    traffic.start(traffic.poll, [0.0] * 60)
    clock.run(0.5)
    already = len(traffic.polls)

    assert limiter.clamp_per_second(4) is True
    assert limiter.clamp_per_second(6) is False
    assert limiter.clamp_per_second(0) is False
    clock.run(100)

    assert limiter.max_per_second == 4
    assert most_in_any(traffic.polls[already:], 1.0) <= 4


@pytest.mark.parametrize("caps", [(1, 1), (2, 2), (1, 40)])
def test_the_smallest_caps_still_serve_both_lanes(clock, caps) -> None:
    traffic = Traffic(clock, OrderPriorityLimiter("small", *caps))
    traffic.start(traffic.poll, [0.0] * 3)
    traffic.start(traffic.order, [0.0])
    clock.run(400)
    assert (len(traffic.polls), len(traffic.orders)) == (3, 1)
    assert most_in_any(traffic.polls + traffic.orders, 60.0) <= caps[1]


def test_the_dev_server_path_waits_its_turn_too(monkeypatch) -> None:
    now = 1000.0
    sent: list[float] = []

    async def sleep(seconds: float) -> None:
        nonlocal now
        now += seconds

    monkeypatch.setattr(limiter_module, "time", SimpleNamespace(monotonic=lambda: now))
    monkeypatch.setattr(limiter_module, "asyncio", SimpleNamespace(sleep=sleep))
    limiter = OrderPriorityLimiter("dev", PER_SECOND, PER_MINUTE)

    async def ask() -> None:
        for _ in range(200):
            await limiter.acquire_async()
            sent.append(now)

    asyncio.run(ask())
    assert most_in_any(sent, 1.0) <= PER_SECOND
    assert most_in_any(sent, 60.0) <= PER_MINUTE


def test_the_mark_ends_with_its_block_even_after_an_error() -> None:
    with pytest.raises(RuntimeError), order_read():
        assert in_order_read()
        raise RuntimeError
    assert not in_order_read()


def test_the_mark_does_not_reach_another_thread() -> None:
    seen: list[bool] = []
    with order_read():
        thread = threading.Thread(target=lambda: seen.append(in_order_read()))
        thread.start()
        thread.join(10)
    assert seen == [False]


def test_the_caps_hold_when_real_threads_race() -> None:
    limiter = OrderPriorityLimiter("threads", 8, 400)
    limiter_calls: list[tuple[float, bool]] = []
    barrier = threading.Barrier(40)

    def ask(for_order: bool) -> None:
        barrier.wait(10)
        if for_order:
            with order_read():
                limiter.acquire()
        else:
            limiter.acquire()
        limiter_calls.append((time.monotonic(), for_order))

    threads = [threading.Thread(target=ask, args=(i % 4 == 0,)) for i in range(40)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(60)

    assert len(limiter_calls) == 40
    assert most_in_any(limiter._sent.every, 1.0) <= 8
