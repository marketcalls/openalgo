"""State shared with the websocket client's OS thread needs a real lock.

`services/websocket_client.py` runs its asyncio loop on a real OS thread,
because asyncio cannot run on a green one, and it invokes every registered
market-data, auth and error callback from that thread. Under gunicorn+eventlet
`threading.Lock` is a green semaphore owned by the hub, so a lock those
callbacks share with the request path spans two worlds. Contended, the hub
tries to resume a waiter belonging to another thread and raises

    greenlet.error: Cannot switch to a different thread

inside `fire_timers`, leaving the loop thread blocked on that lock forever. The
websocket feed then stops answering pings and resolving subscribe acks, so
every later subscribe waits out its full timeout -- which is what a user sees
as "the first order works and the second one hangs the app".

Only production hits it: `uv run app.py` never patches anything, so every one
of these cases passes locally whatever the lock is made of. That is why the
proof runs under a real eventlet hub rather than being asserted about the
source.

Each case runs in a subprocess. `eventlet.monkey_patch()` is global and cannot
be undone, so importing it into the pytest process would change the meaning of
every test that ran afterwards.
"""

import subprocess
import sys
import textwrap

import pytest

pytest.importorskip(
    "eventlet",
    reason="eventlet is installed by the production installer, not by pyproject",
)

PREAMBLE = """
import eventlet
eventlet.monkey_patch()

import threading, time
import eventlet.patcher

_orig = eventlet.patcher.original("threading")


def contend(lock, hold=0.3, wait=5.0):
    '''A greenlet holds `lock` and yields; a real OS thread then wants it.

    Returns True if the real thread ever got it. The wait is cooperative:
    Thread.join() from a greenlet is itself a blocking call that would freeze
    the hub and make a starved thread look like a deadlocked one.
    '''
    got = []

    def real_thread_side():
        with lock:
            got.append(1)

    def greenlet_side():
        with lock:
            eventlet.sleep(hold)

    g = eventlet.spawn(greenlet_side)
    eventlet.sleep(0.05)
    t = _orig.Thread(target=real_thread_side, daemon=True)
    t.start()
    deadline = time.monotonic() + wait
    while t.is_alive() and time.monotonic() < deadline:
        eventlet.sleep(0.02)
    g.wait()
    return bool(got)
"""


def run(body: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-c", PREAMBLE + textwrap.dedent(body)],
        capture_output=True,
        text=True,
        timeout=120,
    )


def test_a_green_lock_deadlocks_the_loop_thread():
    """The defect itself, so the rest of this file cannot pass vacuously."""
    result = run(
        """
        assert contend(threading.Lock()) is False, (
            "a green lock let a real OS thread through; eventlet may no longer "
            "patch threading.Lock, which would make this whole file moot"
        )
        print("OK")
        """
    )
    assert "OK" in result.stdout, result.stderr


def test_the_shared_primitives_let_the_loop_thread_through():
    result = run(
        """
        import utils.real_threading as rt

        assert contend(rt.Lock()), "real lock still blocked the OS thread"
        assert contend(rt.RLock()), "real RLock still blocked the OS thread"
        print("OK")
        """
    )
    assert "OK" in result.stdout, result.stderr


def test_waiting_on_a_tick_wakes_on_time_without_freezing_the_hub():
    """`flow_executor_service` waits for a tick its callback delivers from the
    loop thread. Both obvious primitives fail, in opposite directions: a green
    Event never wakes at all, and a real Event's blocking wait() stops every
    other request on the worker until it returns. Only the polled form does
    both jobs, so this measures both properties rather than just the return
    value -- an Event set before the timeout returns True either way.
    """
    result = run(
        """
        import utils.real_threading as rt

        SET_AT, TIMEOUT = 0.3, 3.0

        def measure(wait_call):
            ticks = []

            def hub_alive():
                while True:
                    ticks.append(1)
                    eventlet.sleep(0.02)

            g = eventlet.spawn(hub_alive)
            event = rt.Event() if wait_call is not None else threading.Event()
            _orig.Thread(target=lambda: (time.sleep(SET_AT), event.set()),
                         daemon=True).start()
            t0 = time.monotonic()
            before = len(ticks)
            woke = wait_call(event) if wait_call else event.wait(timeout=TIMEOUT)
            g.kill()
            return woke, time.monotonic() - t0, len(ticks) - before

        woke, took, ticks = measure(None)
        assert not woke and took >= TIMEOUT - 0.2, (
            f"green Event: expected it to sit out the timeout, got "
            f"woke={woke} after {took:.2f}s"
        )

        woke, took, ticks = measure(lambda e: e.wait(timeout=TIMEOUT))
        assert woke and ticks == 0, (
            f"real Event.wait(): expected the hub to be frozen, got {ticks} ticks"
        )

        woke, took, ticks = measure(lambda e: rt.wait_for(e, TIMEOUT))
        assert woke, "wait_for did not see the set"
        assert took < SET_AT + 0.3, f"wait_for woke late, after {took:.2f}s"
        assert ticks > 5, f"wait_for froze the hub: only {ticks} ticks"
        print("OK")
        """
    )
    assert "OK" in result.stdout, result.stderr


def test_a_real_thread_that_waits_leaves_no_hub_of_its_own():
    """Eventlet makes a hub for each OS thread that calls the patched time.sleep, and keeps
    it, with its epoll descriptor on Linux, after the thread has ended. Only a wait without
    the patched sleep leaves none, so the hub is looked for on the thread itself."""
    result = run(
        """
        import utils.real_threading as rt
        from eventlet.hubs import _threadlocal

        assert rt.start_hub_worker() is True
        eventlet.sleep(0.05)

        def on_a_real_thread(wait):
            seen = []

            def waits():
                t0 = time.monotonic()
                woke = wait()
                seen.extend([woke, time.monotonic() - t0, hasattr(_threadlocal, "hub")])

            t = rt.Thread(target=waits, daemon=True)
            t.start()
            assert rt.join(t, timeout=10), "the real thread never finished"
            return seen

        _woke, _took, has_hub = on_a_real_thread(lambda: time.sleep(0.05))
        assert has_hub, "expected the patched sleep to make a hub for the thread"

        event = rt.Event()
        eventlet.spawn_after(0.3, event.set)
        woke, took, has_hub = on_a_real_thread(lambda: rt.wait_for(event, 5))
        assert woke and took < 2, f"woke={woke} after {took:.2f}s"
        assert not has_hub, "waiting made a second hub that stays"

        woke, took, has_hub = on_a_real_thread(lambda: rt.wait_for(rt.Event(), 0.2))
        assert not woke and took < 2 and not has_hub, (woke, took, has_hub)
        print("OK")
        """
    )
    assert "OK" in result.stdout, result.stderr


def test_the_locks_that_cross_the_boundary_are_real():
    """Guards the specific attributes, so a later edit back to threading.Lock
    fails here rather than in production."""
    result = run(
        """
        import utils.real_threading as rt
        from services.websocket_client import WebSocketClient
        from sandbox.websocket_execution_engine import WebSocketExecutionEngine

        green = type(threading.Lock())

        client = WebSocketClient("test-key")
        assert not isinstance(client.lock, green), (
            "WebSocketClient.lock is green; _handle_message takes it on the "
            "asyncio loop's OS thread"
        )

        engine = WebSocketExecutionEngine()
        assert not isinstance(engine._lock, green), (
            "sandbox engine _lock is green; _on_market_data takes it on the "
            "asyncio loop's OS thread"
        )
        print("OK")
        """
    )
    assert "OK" in result.stdout, result.stderr


def test_joining_a_real_thread_does_not_freeze_the_hub():
    """`Thread.join()` on a real OS thread blocks, and a greenlet blocking stops
    every other request on the worker. Reached from the /telegram stop route and
    from websocket client teardown, both greenlet contexts."""
    result = run(
        """
        import utils.real_threading as rt

        RUNS_FOR = 0.4

        def measure(joiner):
            ticks = []

            def hub_alive():
                while True:
                    ticks.append(1)
                    eventlet.sleep(0.02)

            g = eventlet.spawn(hub_alive)
            t = rt._threading.Thread(target=lambda: time.sleep(RUNS_FOR), daemon=True)
            t.start()
            eventlet.sleep(0.05)
            before, t0 = len(ticks), time.monotonic()
            finished = joiner(t)
            took, during = time.monotonic() - t0, len(ticks) - before
            g.kill()
            return finished, took, during

        _, took, ticks = measure(lambda t: t.join(timeout=5) or not t.is_alive())
        assert ticks <= 1, f"expected a blocking join to freeze the hub, got {ticks} ticks"

        finished, took, ticks = measure(lambda t: rt.join(t, timeout=5))
        assert finished, "cooperative join did not see the thread finish"
        assert took < RUNS_FOR + 0.3, f"woke late, after {took:.2f}s"
        assert ticks > 5, f"cooperative join froze the hub: only {ticks} ticks"

        # A timeout must still be honoured, and reported.
        slow = rt._threading.Thread(target=lambda: time.sleep(5), daemon=True)
        slow.start()
        t0 = time.monotonic()
        assert rt.join(slow, timeout=0.3) is False, "expected False on timeout"
        assert time.monotonic() - t0 < 1.0, "timeout not honoured"
        print("OK")
        """
    )
    assert "OK" in result.stdout, result.stderr


def test_subscriber_callbacks_never_run_on_the_websocket_loop_thread():
    """The loop thread must only enqueue.

    Its callbacks reach SocketIO, the event bus and the sandbox engine, all of
    which use eventlet primitives, so calling them from the asyncio OS thread
    is the crossing reported in #1402, #1473 and #1569. The loop thread hands
    the payload over and a green thread does the calling.
    """
    result = run(
        """
        import threading as _t
        from services.websocket_client import WebSocketClient

        client = WebSocketClient("test-key")
        client.running = True

        seen = {}

        def on_tick(data):
            seen["thread"] = _t.current_thread().name
            seen["data"] = data

        client.register_callback("market_data", on_tick)

        # The dispatcher is a plain Thread, i.e. green under eventlet.
        dispatcher = _t.Thread(target=client._run_dispatch_loop, daemon=True)
        dispatcher.start()

        loop_thread_name = {}

        def loop_thread_side():
            loop_thread_name["name"] = _t.current_thread().name
            client._dispatch("market_data", {"symbol": "RELIANCE"})

        t = _orig.Thread(target=loop_thread_side, name="fake-asyncio-loop", daemon=True)
        t.start()

        deadline = time.monotonic() + 5
        while "data" not in seen and time.monotonic() < deadline:
            eventlet.sleep(0.02)
        client.running = False

        assert seen.get("data") == {"symbol": "RELIANCE"}, f"callback never ran: {seen}"
        assert seen["thread"] != loop_thread_name["name"], (
            f"callback ran on the loop thread ({seen['thread']}), which is the defect"
        )
        print("OK")
        """
    )
    assert "OK" in result.stdout, result.stderr


def test_the_dispatch_queue_is_bounded():
    """The feed never blocks, so an unbounded queue grows until the worker is
    OOM-killed if a subscriber stalls."""
    result = run(
        """
        from services.websocket_client import WebSocketClient

        client = WebSocketClient("test-key")
        assert client.DISPATCH_QUEUE_MAX > 0
        for _ in range(client.DISPATCH_QUEUE_MAX + 500):
            client._dispatch("market_data", {"x": 1})

        assert client._dispatch_queue.qsize() <= client.DISPATCH_QUEUE_MAX, (
            "queue grew past its bound"
        )
        assert client._dispatch_dropped >= 500, (
            f"expected drops to be counted, got {client._dispatch_dropped}"
        )
        print("OK")
        """
    )
    assert "OK" in result.stdout, result.stderr


def test_a_result_from_the_loop_thread_wakes_its_caller_promptly():
    """`concurrent.futures.Future.result()` cannot be woken across the boundary.

    The future resolves correctly, but the waiting greenlet is never notified,
    so it sleeps until its own timeout expires and only then reads the value
    that was ready all along. That is why a subscribe took its full 12 seconds
    whenever it had to wait at all. This asserts on the elapsed time, not the
    value, because the value was always right.
    """
    result = run(
        """
        import asyncio
        from services.websocket_client import WebSocketClient

        client = WebSocketClient("test-key")
        ready = _orig.Event()

        def run_loop():
            client.loop = asyncio.new_event_loop()
            asyncio.set_event_loop(client.loop)
            ready.set()
            client.loop.run_forever()

        _orig.Thread(target=run_loop, daemon=True).start()
        ready.wait()

        ticks = []

        def hub_alive():
            while True:
                ticks.append(1)
                eventlet.sleep(0.02)

        g = eventlet.spawn(hub_alive)
        eventlet.sleep(0.1)

        ARRIVES_AT, TIMEOUT = 0.3, 10.0

        async def ack():
            await asyncio.sleep(ARRIVES_AT)
            return {"status": "success"}

        before, t0 = len(ticks), time.monotonic()
        value = client._run_on_loop(ack(), timeout=TIMEOUT)
        took, during = time.monotonic() - t0, len(ticks) - before
        g.kill()

        assert value == {"status": "success"}, value
        assert took < ARRIVES_AT + 0.5, (
            f"took {took:.2f}s for a result ready at {ARRIVES_AT}s; the caller "
            f"is waiting out its timeout instead of being woken"
        )
        assert during > 5, f"hub was frozen: only {during} ticks"

        # The timeout must still be real, and errors must still propagate.
        async def slow():
            await asyncio.sleep(30)

        t0 = time.monotonic()
        try:
            client._run_on_loop(slow(), timeout=0.4)
            raise AssertionError("expected TimeoutError")
        except TimeoutError:
            pass
        assert time.monotonic() - t0 < 2, "timeout not honoured"

        async def boom():
            raise ValueError("propagated")

        try:
            client._run_on_loop(boom(), timeout=5)
            raise AssertionError("expected ValueError")
        except ValueError as exc:
            assert "propagated" in str(exc)
        print("OK")
        """
    )
    assert "OK" in result.stdout, result.stderr


def test_run_on_hub_carries_a_real_threads_call_onto_the_hub_promptly():
    """A real OS thread (the agent, the Telegram bot) calling green-guarded code.

    Called directly, the real thread would take a green lock a greenlet holds,
    which is the crossing this file opens with. Through run_on_hub the call runs
    on the hub, where that lock is an ordinary green one, and only a result
    crosses back. Measured on elapsed time and hub liveness, not just on the
    value, which a direct call might also have produced.
    """
    result = run(
        """
        import utils.real_threading as rt

        assert rt.start_hub_worker() is True
        assert rt.start_hub_worker() is True  # idempotent
        eventlet.sleep(0.05)
        hub_ident = rt._real_get_ident()
        assert rt.on_hub_thread() is True

        green_lock = threading.Lock()  # green: patched before this ran
        ticks = []

        def hub_alive():
            while True:
                ticks.append(1)
                eventlet.sleep(0.02)

        def holder():
            with green_lock:
                eventlet.sleep(0.3)

        def guarded(value):
            with green_lock:
                return (value * 2, rt._real_get_ident())

        g = eventlet.spawn(hub_alive)
        h = eventlet.spawn(holder)
        eventlet.sleep(0.05)

        out = {}

        def real_thread_side():
            assert rt.on_hub_thread() is False
            t0 = time.monotonic()
            out["value"], out["ran_on"] = rt.run_on_hub(guarded, 21, timeout=5)
            out["took"] = time.monotonic() - t0
            try:
                rt.run_on_hub(lambda: 1 / 0, timeout=5)
            except ZeroDivisionError:
                out["raised"] = True
            t0 = time.monotonic()
            try:
                rt.run_on_hub(eventlet.sleep, 5, timeout=0.3)
            except TimeoutError:
                out["timed_out"] = time.monotonic() - t0

        t = _orig.Thread(target=real_thread_side, daemon=True)
        before = len(ticks)
        t.start()
        assert rt.join(t, timeout=10), "the real thread never finished"
        during = len(ticks) - before
        g.kill()
        h.wait()

        assert out["value"] == 42, out
        assert out["ran_on"] == hub_ident, "the call did not run on the hub"
        assert out["took"] < 1.5, f"took {out['took']:.2f}s; the hub never picked it up"
        assert out.get("raised") is True, "an exception did not cross back"
        assert out.get("timed_out", 99) < 2, "the timeout was not honoured"
        assert during > 5, f"the hub froze: only {during} ticks"
        print("OK")
        """
    )
    assert "OK" in result.stdout, result.stdout + result.stderr


def test_an_idle_hub_drainer_leaves_the_hub_alone():
    """The drainer sleeps until a real thread wakes it, never on a timer.

    start_hub_worker runs at import on every eventlet worker, including the
    default installs that have no caller for it yet. Polling the queue every
    20 ms woke the worker's only hub fifty times a second, forever, raising
    and catching Empty each time. Measured on how often the queue is read
    while nothing is queued, then on how fast a real thread's call still runs.
    """
    result = run(
        """
        import utils.real_threading as rt

        reads = []
        real_get_nowait = rt._hub_queue.get_nowait

        def counting_get_nowait():
            reads.append(1)
            return real_get_nowait()

        rt._hub_queue.get_nowait = counting_get_nowait
        assert rt.start_hub_worker() is True
        eventlet.sleep(1.0)
        idle_reads = len(reads)

        out = {}

        def real_thread_side():
            t0 = time.monotonic()
            out["value"] = rt.run_on_hub(lambda: 7, timeout=5)
            out["took"] = time.monotonic() - t0
            t0 = time.monotonic()
            out["second"] = rt.run_on_hub(lambda: 8, timeout=5)
            out["took_second"] = time.monotonic() - t0

        t = _orig.Thread(target=real_thread_side, daemon=True)
        t.start()
        assert rt.join(t, timeout=10), "the real thread never finished"

        assert idle_reads <= 1, f"the idle drainer read the queue {idle_reads} times in 1s"
        assert out["value"] == 7 and out["second"] == 8, out
        assert out["took"] < 0.5 and out["took_second"] < 0.5, out
        assert rt.hub_worker_running() is True
        print("OK")
        """
    )
    assert "OK" in result.stdout, result.stdout + result.stderr


def test_submit_to_hub_and_emit_from_any_thread_leave_the_real_thread_at_once():
    """Fire-and-forget from a real thread, including a Socket.IO emit.

    SerializedSocketIO takes no lock under eventlet (green emitters cannot
    interleave, and a green lock is exactly what a real thread must not take),
    so a real thread's emit has to reach the hub instead: emit_from_any_thread.
    """
    result = run(
        """
        import utils.real_threading as rt
        import extensions
        from flask_socketio import SocketIO

        assert rt.start_hub_worker() is True
        hub_ident = rt._real_get_ident()
        seen = []

        def fake_emit(self, event, *args, **kwargs):
            seen.append((event, args, kwargs, rt._real_get_ident()))

        SocketIO.emit = fake_emit

        # A green emit takes no lock under eventlet and still reaches the server.
        extensions.socketio.emit("green", {"n": 1})
        assert seen and seen[0][0] == "green"
        seen.clear()

        done = _orig.Event()

        def real_thread_side():
            rt.submit_to_hub(seen.append, ("submitted", (), {}, rt._real_get_ident()))
            extensions.emit_from_any_thread("bot_status", {"running": True}, to="room")
            done.set()

        _orig.Thread(target=real_thread_side, daemon=True).start()
        assert rt.wait_for(done, 5), "the real thread was held up"
        deadline = time.monotonic() + 5
        while len(seen) < 2 and time.monotonic() < deadline:
            eventlet.sleep(0.02)

        assert [item[0] for item in seen] == ["submitted", "bot_status"], seen
        assert seen[1][1] == ({"running": True},) and seen[1][2] == {"to": "room"}
        assert seen[1][3] == hub_ident, "the emit ran on the real thread, not the hub"
        print("OK")
        """
    )
    assert "OK" in result.stdout, result.stdout + result.stderr


def test_real_threading_sleep_is_the_unpatched_one():
    """For real threads only: it must block the thread, not schedule on the hub."""
    result = run(
        """
        import utils.real_threading as rt
        from utils import runtime

        assert runtime.is_monkey_patched() is True
        assert rt.sleep is eventlet.patcher.original("time").sleep
        assert rt.sleep is not time.sleep
        assert rt.Lock is _orig.Lock
        print("OK")
        """
    )
    assert "OK" in result.stdout, result.stderr


def test_staged_broker_keys_stay_with_their_own_greenlet():
    """A login's callback stages its broker's keys for its own request
    (utils.broker_keys.stage_broker_keys); under eventlet every request is a
    greenlet on one OS thread, so the staging must follow the greenlet, not
    the thread. Another greenlet that runs while the callback waits on the
    broker, a greenlet started afterwards, and a real OS thread all keep
    reading the process's keys."""
    result = run(
        """
        import os
        import utils.broker_keys as bk
        from types import SimpleNamespace

        os.environ["BROKER_API_KEY"] = "process-key"
        os.environ.pop("BROKER_API_KEY_MARKET", None)
        keys = SimpleNamespace(
            broker="fyers", api_key="staged-key", api_secret="s", api_key_market="",
            api_secret_market="", redirect_url="", source="saved",
        )
        bk._resolve_or_refuse = lambda broker: keys
        seen = {}

        def login():
            _keys, token = bk.stage_broker_keys("fyers")
            try:
                seen["login_before"] = os.getenv("BROKER_API_KEY")
                eventlet.sleep(0.1)  # the exchange with the broker
                seen["login_after"] = os.environ["BROKER_API_KEY"]
                seen["market"] = "BROKER_API_KEY_MARKET" in os.environ
                seen["later"] = eventlet.spawn(lambda: os.getenv("BROKER_API_KEY")).wait()
            finally:
                bk.unstage_broker_keys(token)
            seen["login_done"] = os.getenv("BROKER_API_KEY")

        def other_request():
            eventlet.sleep(0.05)
            seen["other"] = os.getenv("BROKER_API_KEY")
            got = []
            t = _orig.Thread(target=lambda: got.append(os.getenv("BROKER_API_KEY")))
            t.start()
            while t.is_alive():
                eventlet.sleep(0.01)
            seen["thread"] = got[0]

        a, b = eventlet.spawn(login), eventlet.spawn(other_request)
        a.wait(); b.wait()
        assert seen == {
            "login_before": "staged-key",
            "login_after": "staged-key",
            "market": False,
            "later": "process-key",
            "login_done": "process-key",
            "other": "process-key",
            "thread": "process-key",
        }, seen
        print("OK")
        """
    )
    assert "OK" in result.stdout, result.stderr


def test_the_auth_commit_guard_lets_the_hub_run_while_a_holder_waits():
    """database.auth_db.auth_commit_guard is taken by request greenlets around a
    login's token write and every sign-out, and the holder yields on the
    database. Under eventlet it must be green: a real lock would block the
    whole worker while a second greenlet waited for it."""
    result = run(
        """
        import database.auth_db as auth_db

        guard = auth_db.auth_commit_guard()
        order = []

        def holder():
            with guard:
                order.append("held")
                eventlet.sleep(0.2)  # the token write yields on the database
                order.append("released")

        def waiter():
            eventlet.sleep(0.05)
            with guard:
                order.append("waiter")

        ticks = []

        def ticker():
            for _ in range(5):
                ticks.append(time.monotonic())
                eventlet.sleep(0.03)

        a, b, c = eventlet.spawn(holder), eventlet.spawn(waiter), eventlet.spawn(ticker)
        a.wait(); b.wait(); c.wait()
        assert order == ["held", "released", "waiter"], order
        assert len(ticks) == 5, ticks  # the hub kept running while the waiter waited
        print("OK")
        """
    )
    assert "OK" in result.stdout, result.stderr


def test_alert_delivery_runs_on_the_hub_without_stalling_it():
    """Alerts travel order event -> alert subscriber -> one bus callback per
    channel -> the shared webhook pool (services/alerts/channels/webhook.py),
    which takes a stdlib lock and posts through httpx. Under eventlet every one
    of those is green; nothing in the path may block the hub or cross into a
    real thread. Fifty order events must reach Slack and Discord fifty times
    each while a ticker on the hub keeps its 10 ms rhythm."""
    result = run(
        """
        import os, tempfile
        tmp = tempfile.mkdtemp()
        os.environ["DATABASE_URL"] = "sqlite:///" + os.path.join(tmp, "alerts.db")
        import httpx
        import utils.httpx_client as hc
        import database.alert_channels_db as db
        from events import OrderPlacedEvent
        from services.alerts import settings
        from services.alerts.channels.discord import DiscordChannel
        from services.alerts.channels.slack import SlackChannel
        from subscribers import alert_subscriber
        from utils.event_bus import EventBus

        posts = []

        def provider(request):
            eventlet.sleep(0.05)  # a network round trip yields to the hub
            posts.append(request.url.host)
            return httpx.Response(200 if request.url.host == "hooks.slack.com" else 204)

        client = httpx.Client(transport=httpx.MockTransport(provider))
        hc.get_httpx_client = lambda: client
        db.Base.metadata.create_all(db.engine)
        slack, discord = SlackChannel(), DiscordChannel()
        settings.save_webhook(slack, "https://hooks.slack.com/services/TFAKE/BFAKE/notarealslacktoken")
        settings.save_webhook(discord, "https://discord.com/api/webhooks/1234/not-a-real-discord-token")

        bus = EventBus(workers=10)
        alert_subscriber.bus = bus
        alert_subscriber.CHANNELS = (slack, discord)
        alert_subscriber.register()

        gaps = []

        def ticker():
            last = time.monotonic()
            while len(posts) < 100:
                eventlet.sleep(0.01)
                now = time.monotonic()
                gaps.append(now - last)
                last = now

        tick = eventlet.spawn(ticker)
        for i in range(50):
            bus.publish(OrderPlacedEvent(
                api_type="placeorder",
                request_data={"symbol": "SBIN"},
                response_data={"status": "success", "orderid": str(i)},
            ))
        deadline = time.monotonic() + 20
        while len(posts) < 100 and time.monotonic() < deadline:
            eventlet.sleep(0.02)
        tick.kill()

        assert posts.count("hooks.slack.com") == 50, posts.count("hooks.slack.com")
        assert posts.count("discord.com") == 50, posts.count("discord.com")
        assert bus.stats()["dropped"] == 0, bus.stats()
        assert max(gaps) < 0.5, max(gaps)  # the hub was never held
        print("OK")
        """
    )
    assert "OK" in result.stdout, result.stderr
