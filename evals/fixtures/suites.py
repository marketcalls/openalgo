"""Suite entry points for the framework's own tests: ``evals.fixtures.suites:<name>``.

They live in the ``evals`` package rather than under ``test/``, because the
worker imports an entry by its module name, and on a Python that ships its
own ``test`` package ``test.<module>`` names the standard library's.
"""

from __future__ import annotations

import json
import logging
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any
from urllib.parse import quote

from evals.common.context import SuiteContext
from evals.common.results import CaseResult, Measurement, SuiteResult, Total
from utils.isolated_ports import CLEARED, DEFAULT_PORTS, HOST_VARIABLES

CASES = Path(__file__).resolve().parent / "cases.json"
ADDRESS_VARIABLES: tuple[str, ...] = (
    *DEFAULT_PORTS,
    *HOST_VARIABLES,
    "HOST_SERVER",
    "OPENALGO_HOST",
    "WEBSOCKET_URL",
    *CLEARED,
)
_HEARD_WITHIN_S = 5.0
#: A secret a suite registers mid-run: its quotes, slash and backslash differ in each encoding.
CANARY = 'cnry-Zx81+/kQ="mv"\\9w'
_PRINT_ADDRESSES = (
    "import json, os, sys; print(json.dumps({n: os.environ.get(n) for n in sys.argv[1:]}))"
)


def _result(ctx: SuiteContext, cases: list[CaseResult]) -> SuiteResult:
    return SuiteResult(ctx.suite, ctx.area, ctx.tier, cases=cases)


def raising_suite(ctx: SuiteContext) -> SuiteResult:
    raise RuntimeError("the fixture broke")


def exiting_suite(ctx: SuiteContext) -> SuiteResult:
    """Ends the worker with exit status 3 before it writes a result."""
    os._exit(3)


def selected_cases_suite(ctx: SuiteContext) -> SuiteResult:
    """Passes each case the worker handed it, as a suite with a case file should."""
    return _result(
        ctx, [CaseResult(str(c["id"]), True, issues=list(c.get("issues", []))) for c in ctx.cases]
    )


def _two_repetitions(ctx: SuiteContext) -> list[CaseResult]:
    return [
        CaseResult(str(c["id"]), True, measurements=[Measurement("tool_calls", calls, "calls")])
        for c in ctx.cases
        for calls in (4.0, 3.0)
    ]


def summed_repetitions_suite(ctx: SuiteContext) -> SuiteResult:
    """Runs each case twice and adds every repetition's calls into one metric, as an adapter must not."""
    cases = _two_repetitions(ctx)
    calls = sum(m.value for case in cases for m in case.measurements)
    result = _result(ctx, cases)
    result.metrics = [Measurement("tool_calls", calls, "calls")]
    return result


def totalled_repetitions_suite(ctx: SuiteContext) -> SuiteResult:
    """Runs each case twice and declares its calls a total, judged for each repetition."""
    result = _result(ctx, _two_repetitions(ctx))
    result.totals = [Total("tool_calls", "tool_calls", "sum", "calls")]
    return result


def _raise_canary() -> None:
    raise RuntimeError(f"thread refused {CANARY}")


def leaking_suite(ctx: SuiteContext) -> SuiteResult:
    """Registers a secret mid-run, then logs it in each of its forms and raises it, as a careless suite would."""
    ctx.secret("canary", CANARY)
    logger = logging.getLogger("evals.fixtures")
    logger.error("the broker answered %s", CANARY)
    logger.error("in a link %s", quote(CANARY, safe=""))
    logger.error("in a body %s", json.dumps({"note": CANARY}))
    leaky = threading.Thread(target=_raise_canary, name="leaky")
    leaky.start()
    leaky.join()
    raise RuntimeError(f"refused {CANARY}")


def every_case_suite(ctx: SuiteContext) -> SuiteResult:
    """Passes every case in its file whatever the run asked for, as an adapter that ignores the filter would."""
    cases: list[dict[str, Any]] = json.loads(CASES.read_text(encoding="utf-8"))
    return _result(
        ctx, [CaseResult(str(c["id"]), True, issues=list(c.get("issues", []))) for c in cases]
    )


def addresses_suite(ctx: SuiteContext) -> SuiteResult:
    """Reports every port and bus address its world set, as it and a child process it starts see them."""
    child = subprocess.run(
        [sys.executable, "-c", _PRINT_ADDRESSES, *ADDRESS_VARIABLES],
        capture_output=True,
        text=True,
        timeout=60,
        check=True,
    )
    seen = {
        "worker": {name: os.environ.get(name) for name in ADDRESS_VARIABLES},
        "child": json.loads(child.stdout),
    }
    return _result(ctx, [CaseResult("addresses", True, evidence=json.dumps(seen))])


def publishing_suite(ctx: SuiteContext) -> SuiteResult:
    """Publishes cache invalidations from its world, as storing a broker login does.

    It keeps publishing until a subscriber on the world's own bus hears one,
    so a test that hears nothing elsewhere knows the publishes went out.
    """
    import zmq

    from database.cache_invalidation import publish_auth_cache_invalidation

    port = int(os.environ["ZMQ_PORT"])
    context = zmq.Context()
    own_bus = context.socket(zmq.SUB)
    own_bus.setsockopt(zmq.LINGER, 0)
    own_bus.setsockopt(zmq.SUBSCRIBE, b"CACHE_INVALIDATE")
    heard, deadline = False, time.monotonic() + _HEARD_WITHIN_S
    try:
        own_bus.bind(f"tcp://127.0.0.1:{port}")
        bound = True
    except zmq.ZMQError:
        bound = False
    try:
        while not heard and time.monotonic() < deadline:
            publish_auth_cache_invalidation("eval-fixture-user")
            heard = own_bus.poll(100) != 0
    finally:
        own_bus.close()
        context.term()
    evidence = json.dumps({"zmq_port": port, "bound": bound})
    return _result(ctx, [CaseResult("heard-on-its-own-bus", heard, evidence=evidence)])
