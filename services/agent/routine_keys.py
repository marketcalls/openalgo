"""The key a routine's code calls OpenAlgo's API with: one per run, ended with it.

A run's script is handed a run key (``openalgo_routine.api_key``), never the
account's API key. A run key works on ``/api/v1`` only, only while its run
lasts, and only for what its run may do: reading the market and the account
always; placing, changing and cancelling orders only when the routine may place
them, read again at each order call (``routine_kinds.fresh_refusal``), at most
:data:`routine_trading.CALLS_PER_RUN` order calls in a run with each leg of a
basket counted as one, each one checked by the agent's order guard
(``routine_orders``) first. Endpoints the
device gate keeps from devices (the analyzer switch, alerts, bot settings) are
refused, and so are the strategy module's start and stop.

The gate below reads the run key before the endpoint runs and puts the
account's own API key in its place server-side, as the device gate does
(``utils.device_auth.api_gate``), so the endpoint and its service run exactly
as for an API order: the order mode (Semi-Auto queues the order for the
trader's approval in the Action Center), the analyzer (a Sandbox order stays in
the Sandbox), the endpoint's checks and the order logs. An order call's
``strategy`` is replaced by the routine's own name, :func:`strategy_of`, so the
orderbook, the logs and the audit say which routine placed it, and its answer
is kept for the run's result.

Keys live in this process only, by their digest. OpenAlgo serves from one
process, so the process that runs a script answers its calls.

SECURITY: a run key never carries more than its run was given when it was
issued, an order call is counted and passes the agent's order guard before it
reaches the endpoint, and a key is refused once its run ends or its time
passes, whichever is first.
"""

from __future__ import annotations

import hashlib
import secrets
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from flask import Flask, after_this_request, current_app, request
from flask.wrappers import Response
from werkzeug.datastructures import ImmutableMultiDict

from services.agent import routine_orders, routine_trading
from utils.device_auth.api_scope_map import normalize_rule, required_scope
from utils.device_auth.scopes import WRITE_ORDERS
from utils.logging import get_logger

logger = get_logger(__name__)

PREFIX = "oarun_"
API_KEY_FIELD = "apikey"
API_KEY_HEADER = "X-API-KEY"
STRATEGY_PREFIX = "OpenAlgo Routine"
#: Seconds a key outlives its run's time limit, for a call sent as the run ends.
GRACE_SECONDS = 5
API_PREFIX = "/api/v1/"
ORDER_CALLS = frozenset(
    {
        "placeorder",
        "placesmartorder",
        "modifyorder",
        "cancelorder",
        "closeposition",
        "cancelallorder",
        "basketorder",
        "splitorder",
        "optionsorder",
        "optionsmultiorder",
        "placegttorder",
        "modifygttorder",
        "cancelgttorder",
    }
)
ORDER_FIELDS = ("symbol", "exchange", "action", "quantity", "pricetype", "product", "orderid")
#: Order calls a run's result lists, refused ones included.
ORDERS_KEPT = 20

ENDED = "This routine key has ended: it works only while its run lasts."
NOT_FOR_ROUTINES = "A routine's code cannot use this endpoint."
NO_STRATEGIES = "A routine's code places, changes and cancels orders; it does not run strategies."
IN_HEADER = "Send the routine's key as apikey in the body or the query, not in a header."
NOT_AN_OBJECT = "Send the request body as a JSON object."
NO_API_KEY = "Create your API key on the API Key page; a routine's code calls with it."
TOO_MANY = (
    f"A run makes at most {routine_trading.CALLS_PER_RUN} order calls, each leg of a basket "
    "counted as one, so this one was refused."
)

_keys: dict[str, RunKey] = {}
_lock = threading.Lock()


def _allowed() -> str:
    return ""


@dataclass
class RunKey:
    """What one run's key may do, and the order calls it made.

    Attributes:
        username: The trader the run belongs to.
        routine_id: Its routine.
        refusal: Why its order calls are refused; empty when :attr:`recheck` decides.
        expires: ``time.monotonic()`` after which it is refused.
        recheck: Why an order call is refused, read at the call; empty to allow it.
        calls_left: Order calls it may still make.
        orders: Each order call it made or was refused, oldest first.
        run: The name of its run's order guard.
    """

    username: str
    routine_id: int
    refusal: str
    expires: float
    recheck: Callable[[], str] = field(default=_allowed, repr=False)
    run: str = field(default_factory=lambda: secrets.token_hex(8))
    calls_left: int = routine_trading.CALLS_PER_RUN
    orders: list[dict[str, Any]] = field(default_factory=list)


def strategy_of(routine_id: int) -> str:
    """The strategy name a routine's orders carry."""
    return f"{STRATEGY_PREFIX} {routine_id}"


def is_routine_strategy(name: Any) -> bool:
    """Whether a strategy name is one a routine's orders carry."""
    return isinstance(name, str) and name.startswith(f"{STRATEGY_PREFIX} ")


def _digest(key: str) -> str:
    return hashlib.sha256(key.encode("utf-8")).hexdigest()


def issue(
    username: str,
    routine_id: int,
    *,
    seconds: float,
    refusal: str,
    recheck: Callable[[], str] | None = None,
) -> str:
    """A new run key for ``seconds`` and :data:`GRACE_SECONDS` more.

    Args:
        username: The trader.
        routine_id: The routine.
        seconds: The run's time limit.
        refusal: Why its order calls are refused; empty to let ``recheck`` decide.
        recheck: Why an order call is refused, asked at each one; None allows them.
    """
    key = f"{PREFIX}{secrets.token_urlsafe(32)}"
    held = RunKey(
        username,
        routine_id,
        refusal,
        time.monotonic() + seconds + GRACE_SECONDS,
        recheck=recheck or _allowed,
    )
    with _lock:
        _keys[_digest(key)] = held
    return key


def end(key: str) -> list[dict[str, Any]]:
    """End a run's key at once; the order calls it made."""
    with _lock:
        held = _keys.pop(_digest(key), None)
    if held is None:
        return []
    routine_orders.forget(held.run)
    return list(held.orders)


def holder(key: str) -> RunKey | None:
    """The run a key belongs to while it works; None once it has ended or expired."""
    digest = _digest(key)
    with _lock:
        held = _keys.get(digest)
        expired = held is not None and time.monotonic() > held.expires
        if expired:
            _keys.pop(digest, None)
    if held is not None and expired:
        routine_orders.forget(held.run)
        return None
    return held


def install(bp: Any, app: Flask) -> None:
    """Check run keys before every request to ``bp``, the ``/api/v1`` blueprint on ``app``."""
    hooks = app.before_request_funcs.setdefault(bp.name, [])
    if _gate not in hooks:
        hooks.insert(0, _gate)


def _refused(message: str, status: int = 403) -> tuple[dict[str, str], int]:
    return {"status": "error", "message": message}, status


def _body() -> Any:
    """The body parsed on its own, so Werkzeug's JSON cache is untouched until replaced."""
    raw = request.get_data(cache=True)
    if not raw or not raw.strip():
        return {}
    try:
        return current_app.json.loads(raw)
    except ValueError:
        return None


def _presented(body: Any) -> str | None:
    found = request.args.get(API_KEY_FIELD)
    if isinstance(body, dict) and isinstance(body.get(API_KEY_FIELD), str):
        found = body[API_KEY_FIELD]
    return found if isinstance(found, str) and found.startswith(PREFIX) else None


def _gate() -> Any:
    """The ``before_request`` hook. None lets the request run; a response refuses it."""
    if request.method == "OPTIONS":
        return None
    if str(request.headers.get(API_KEY_HEADER, "")).startswith(PREFIX):
        return _refused(IN_HEADER)
    body = _body()
    key = _presented(body)
    if key is None:
        return None
    held = holder(key)
    if held is None:
        return _refused(ENDED)
    rule = request.url_rule.rule if request.url_rule is not None else None
    scope = required_scope(rule, request.method)
    if scope is None:
        return _refused(NOT_FOR_ROUTINES)
    if request.method != "GET" and not isinstance(body, dict):
        return _refused(NOT_AN_OBJECT, 400)
    sent = body if isinstance(body, dict) else {}
    if scope == WRITE_ORDERS:
        return _order_call(held, normalize_rule(rule or "").removeprefix(API_PREFIX), sent)
    api_key = _account_api_key(held.username)
    if not api_key:
        return _refused(NO_API_KEY)
    _substitute(api_key, sent, None)
    return None


def _order_call(held: RunKey, call: str, sent: dict[str, Any]) -> Any:
    """An order call: counted, then checked by the agent's order guard, then sent on."""
    if call not in ORDER_CALLS:
        return _refused(NO_STRATEGIES)
    refusal = _take_order_call(held, call, sent)
    if refusal:
        return _refused(refusal)
    api_key = _account_api_key(held.username)
    if not api_key:
        return _refused(NO_API_KEY)
    guard = routine_orders.guard_of(held.run)
    verdict = routine_orders.checked(call, sent, guard, routine_orders.run_reads(held.run, api_key))
    if not verdict.allowed:
        _note_refused(held, call, sent, verdict.as_message())
        return _refused(verdict.as_message())
    _keep_answer(held, call, sent, lambda taken: routine_orders.settle(guard, verdict, taken=taken))
    _substitute(api_key, sent, strategy_of(held.routine_id))
    return None


def _order_of(call: str, sent: dict[str, Any]) -> dict[str, Any]:
    found: dict[str, Any] = {"call": call}
    for name in ORDER_FIELDS:
        if sent.get(name) not in (None, ""):
            found[name] = str(sent[name])[:40]
    return found


def _calls_in(call: str, sent: dict[str, Any]) -> int:
    legs = sent.get("orders") if call == "basketorder" else None
    return len(legs) if isinstance(legs, list) and legs else 1


def _take_order_call(held: RunKey, call: str, sent: dict[str, Any]) -> str:
    """Count an order call, each basket leg as one, against the run; why it is refused, or empty."""
    refusal = held.refusal or held.recheck()
    count = _calls_in(call, sent)
    with _lock:
        if not refusal and held.calls_left < count:
            refusal = TOO_MANY
        if not refusal:
            held.calls_left -= count
    if refusal:
        _note_refused(held, call, sent, refusal)
    return refusal


def _note_refused(held: RunKey, call: str, sent: dict[str, Any], message: str) -> None:
    with _lock:
        if len(held.orders) < ORDERS_KEPT:
            held.orders.append({**_order_of(call, sent), "result": "refused", "message": message})


def _keep_answer(
    held: RunKey, call: str, sent: dict[str, Any], settle: Callable[[bool], None]
) -> None:
    order = _order_of(call, sent)
    order["sandbox"] = _sandbox()

    @after_this_request
    def _kept(response: Response) -> Response:
        answer = response.get_json(silent=True)
        answer = answer if isinstance(answer, dict) else {}
        settle(answer.get("status") == "success")
        if answer.get("status") != "success":
            result = "failed"
        elif answer.get("mode") == "semi_auto" or answer.get("pending_order_id"):
            result = "queued for approval"
        else:
            result = "done"
        kept = {**order, "result": result}
        for name in ("orderid", "pending_order_id"):
            if answer.get(name) not in (None, ""):
                kept[name] = str(answer[name])[:60]
        if result != "done" and answer.get("message"):
            kept["message"] = str(answer["message"])[:200]
        with _lock:
            if len(held.orders) < ORDERS_KEPT:
                held.orders.append(kept)
        return response


def _sandbox() -> bool:
    try:
        from database.settings_db import get_analyze_mode

        return bool(get_analyze_mode())
    except Exception:
        logger.exception("Could not read whether OpenAlgo is in the Sandbox")
        return False


def _account_api_key(username: str) -> str | None:
    from database.auth_db import get_api_key_for_tradingview

    return get_api_key_for_tradingview(username)


def _substitute(api_key: str, sent: dict[str, Any], strategy: str | None) -> None:
    """Put the account's key, and an order call's strategy, where the endpoint reads them.

    Never into the WSGI environ, so the traffic logger and the security
    middleware never see the key; the Werkzeug contract this relies on is the
    device gate's, tested in ``test/test_device_auth_api_gate.py``.
    """
    if request.method == "GET":
        args = request.args.copy()
        args[API_KEY_FIELD] = api_key
        request.args = ImmutableMultiDict(args)
        return
    data = dict(sent)
    data[API_KEY_FIELD] = api_key
    if strategy is not None:
        data["strategy"] = strategy
    request._cached_json = (data, data)
