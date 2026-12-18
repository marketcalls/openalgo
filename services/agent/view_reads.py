"""Reading a view: one registry read or connector tool, for the chat's bot.

``POST /agent/api/view-data`` (``blueprints/agent_views.py``) answers through
:func:`read`. The names it serves, their arguments and their outlines are the
registry's (:mod:`services.agent.views`); how a read's tool answer becomes the
view's JSON is :mod:`services.agent.view_shapes`.

Security invariants
-------------------

* **The bot's switches hold.** The tool runs in a context narrowed to the
  chat's bot (:func:`services.agent.bots.scoped`), built only when that bot
  may use the toolkit, and with trading and web search off.
* **A read that reaches the account needs the account switch.** The payoff
  card on the position book is refused when the bot's account tools are off,
  whatever its own toolkit allows.
* **A kept answer is never served across a mode.** The cache key carries the
  platform's mode, so a Live answer is never shown in Analyzer mode or the
  reverse, and a read whose mode cannot be read is neither served from the
  cache nor kept.
* **A connector tool runs only when the trader set it to Allow and it reads.**
  ``mcp:<connector>/<tool>`` passes the same name rules and permission the
  agent's own ``call_mcp_tool`` uses, and needs a reviewed ``read`` access, or
  for a custom connector the server's own ``readOnlyHint``.
* **A kept read of the account ends with the next order event.** Every order
  event drops the kept reads of positions, funds, holdings and the books, a
  read that was running when the event came is returned but not kept, and for
  :data:`ORDER_SETTLE_S` after an event no account read is kept. The bus
  delivers the event on its own thread, so a read in the moment between an
  order and its event can still be served the kept answer.
"""

from __future__ import annotations

import json
import re
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any

from sqlalchemy.exc import SQLAlchemyError

from services.agent.view_shapes import NoData
from services.agent.views import (
    ACCOUNT_TOOLKIT,
    SERVED_BROWSER,
    VIEWS,
    View,
    ViewRefused,
    checked_args,
    connector_tool,
    subject_of,
)
from utils.keyed_locks import KeyedLocks
from utils.logging import get_logger
from utils.thread_safe_cache import LockedTTLCache

if TYPE_CHECKING:  # pragma: no cover - typing only
    from services.agent.bots import Bot
    from services.agent.tools import ToolContext

logger = get_logger(__name__)

__all__ = [
    "MAX_ANSWER_CHARS",
    "ViewAnswer",
    "clear_cache",
    "forget_account",
    "plain_message",
    "read",
    "shaped",
    "unwrap",
]

#: A view's data travels to the browser on every rerun; a table of a few
#: hundred rows fits well inside this.
MAX_ANSWER_CHARS = 400_000
MAX_CACHE_ENTRIES = 512
#: How long a read waits for the same read already running before it runs on
#: its own.
FLIGHT_WAIT_S = 30.0
#: A broker reports an order before its fill reaches the position book and
#: funds, so for this long after an order event an account read is not kept.
ORDER_SETTLE_S = 10.0

_WRAPPED = re.compile(r"^<tool_result[^>]*>\n(.*)\n</tool_result>$", re.DOTALL)
_TAG = re.compile(r"</?[a-z_]+[^>]*>", re.IGNORECASE)


@dataclass(frozen=True)
class ViewAnswer:
    """What the route sends back for one read."""

    data: Any
    source: str
    as_of: float
    cached: bool = False


_cache: LockedTTLCache = LockedTTLCache(maxsize=MAX_CACHE_ENTRIES, ttl=600.0)
_account_cache: LockedTTLCache = LockedTTLCache(maxsize=MAX_CACHE_ENTRIES, ttl=600.0)
_flights = KeyedLocks(name="agent view reads")
_hearing_orders = threading.Event()
_hearing_lock = threading.Lock()
_last_order_at = 0.0


def clear_cache() -> None:
    """Forget every kept answer and the last order event."""
    global _last_order_at
    _last_order_at = 0.0
    _cache.clear()
    _account_cache.clear()


def forget_account() -> None:
    """Forget every kept read of the account, keep none that is running now, and
    keep none for :data:`ORDER_SETTLE_S`."""
    global _last_order_at
    _last_order_at = time.monotonic()
    _account_cache.invalidate()


def _keeps(cache: LockedTTLCache) -> bool:
    return cache is not _account_cache or time.monotonic() - _last_order_at >= ORDER_SETTLE_S


def _order_topics() -> set[str]:
    """Every order event's topic. An alert re-raises an order event already heard."""
    from events import AlertRaisedEvent, OrderEvent

    topics: set[str] = set()
    kinds: list[type[OrderEvent]] = [OrderEvent]
    while kinds:
        for kind in kinds.pop().__subclasses__():
            if kind is not AlertRaisedEvent:
                kinds.append(kind)
                topics.add(kind.topic)
    return topics


def _on_order(_event: Any) -> None:
    forget_account()


def hear_orders() -> None:
    """Hear every order event from now on, so no order goes unheard before the
    first account read. Called once at app start; later calls do nothing."""
    if _hearing_orders.is_set():
        return
    from utils.event_bus import bus

    with _hearing_lock:
        if not _hearing_orders.is_set():
            for topic in sorted(_order_topics()):
                bus.subscribe(topic, _on_order, name="AgentViewReads", critical=True)
            _hearing_orders.set()


def _account_reads() -> LockedTTLCache:
    """The account's cache, once every order event is heard."""
    hear_orders()
    return _account_cache


def _mode(context: ToolContext) -> str | None:
    """``analyzer`` or ``live``, as this read's account calls will be routed; None
    when the platform's mode cannot be read."""
    from database.settings_db import get_analyze_mode

    if context.paper:
        return "analyzer"
    try:
        return "analyzer" if get_analyze_mode() else "live"
    except SQLAlchemyError:
        logger.exception("A view read could not read the platform's mode; it is not cached")
        return None


def _cache_key(
    user: str, bot: Bot, name: str, args: Mapping[str, Any], mode: str | None
) -> str | None:
    if mode is None:
        return None
    canonical = json.dumps(args, sort_keys=True, separators=(",", ":"), default=str)
    return f"{user}\x1f{bot.id}\x1f{mode}\x1f{name}\x1f{canonical}"


def _kept(cache: LockedTTLCache, key: str, ttl_s: float) -> ViewAnswer | None:
    kept = cache.get(key)
    if kept is None or time.time() - kept.as_of > ttl_s:
        return None
    return replace(kept, cached=True)


def _read_once(
    cache: LockedTTLCache, key: str | None, ttl_s: float, load: Callable[[], ViewAnswer]
) -> ViewAnswer:
    """A kept answer, else one read per key at a time whose answer the reads
    waiting on it share. A read that waited :data:`FLIGHT_WAIT_S` runs on its own,
    and a read that will not be kept runs at once."""
    if key is None or not _keeps(cache):
        return load()
    kept = _kept(cache, key, ttl_s)
    if kept is not None:
        return kept
    with _flights.try_hold(key, timeout=FLIGHT_WAIT_S) as first:
        kept = _kept(cache, key, ttl_s) if first else None
        if kept is not None:
            return kept
        generation = cache.generation
        if not _keeps(cache):
            return load()
        answer = load()
        cache.fill(key, answer, generation)
        return answer


def read(context: ToolContext, bot: Bot, name: str, args: Any) -> ViewAnswer:
    """Read one view for the conversation ``context`` belongs to.

    Args:
        context: The chat's tool context, before the bot narrows it.
        bot: The chat's bot.
        name: A registry name, or ``mcp:<connector>/<tool>``.
        args: The arguments the view sent.

    Returns:
        The answer.

    Raises:
        ViewRefused: The view is not served, or the read failed.
    """
    from services.agent import bots

    scoped = replace(bots.scoped(context, bot), trading_enabled=False, web_search_enabled=False)
    user = str(context.user_id or "")
    connector = connector_tool(name)
    if connector is not None:
        from services.agent import view_connectors

        view_connectors.permitted(scoped, *connector)
        arguments = view_connectors.checked_arguments(args)
        return _read_once(
            _cache,
            _cache_key(user, bot, name, arguments, _mode(scoped)),
            view_connectors.CACHE_TTL_S,
            lambda: _answer(*view_connectors.read(scoped, *connector, arguments)),
        )

    view = VIEWS.get(name)
    if view is None:
        raise ViewRefused(404, f"{str(name)[:60]!r} is not something a view can read.")
    if view.served == SERVED_BROWSER:
        raise ViewRefused(400, f"{view.label} comes from the market data socket in the browser.")
    if view.toolkit is None or not bots.may_use(bot, view.toolkit):
        raise ViewRefused(
            403,
            f"{bot.name} has its {view.toolkit} tools off, so this view cannot read "
            f"{view.label.lower()}.",
            "off",
        )
    checked = checked_args(view, args)
    reaches = view.needs(checked) if view.needs is not None else frozenset()
    for reached in sorted(reaches):
        if not bots.may_use(bot, reached):
            raise ViewRefused(
                403,
                f"{bot.name} has its {reached} tools off, so this view cannot read "
                f"{view.label.lower()} from the account.",
                "off",
            )
    holds_account = ACCOUNT_TOOLKIT in {view.toolkit, *reaches}
    return _read_once(
        _account_reads() if holds_account else _cache,
        _cache_key(user, bot, name, checked, _mode(scoped)),
        view.ttl_s,
        lambda: _answer(_run(scoped, view, checked), subject_of(view, checked)),
    )


def _answer(data: Any, source: str) -> ViewAnswer:
    size = len(json.dumps(data, default=str))
    if size > MAX_ANSWER_CHARS:
        raise ViewRefused(
            413,
            "This answer is too large for a view. Ask for fewer rows or instruments.",
            "too_large",
        )
    return ViewAnswer(data=data, source=source, as_of=time.time())


def _run(context: ToolContext, view: View, args: dict[str, Any]) -> Any:
    from services.agent import tools as agent_tools
    from services.agent import viz_sink
    from services.agent.engines import bridge_tools
    from services.agent.tools import snapshot_cards

    assert view.toolkit is not None and view.tool is not None
    sink = viz_sink.new_sink()
    extras = {key: value for key, value in context.extras.items() if key != snapshot_cards.KEY}
    per_read = replace(context, extras={**extras, viz_sink.SINK_KEY: sink})
    toolkits = agent_tools.build_toolkits(per_read, only={view.toolkit})
    function = toolkits[0].get_functions().get(view.tool) if toolkits else None
    if function is None:
        raise ViewRefused(403, f"This chat has no {view.label.lower()} tool.", "off")
    outcome = bridge_tools.run_function(bridge_tools.prepare(function), dict(args))
    if outcome.is_error:
        raise ViewRefused(422, plain_message(outcome.text), "failed")
    payload = unwrap(outcome.text)
    if view.shape is None and not isinstance(payload, (dict, list)):
        raise ViewRefused(422, plain_message(outcome.text), "no_data")
    try:
        return shaped(view, payload, [entry.frame for entry in sink], toolkits[0])
    except NoData as exc:
        raise ViewRefused(422, str(exc), "no_data") from exc


def shaped(view: View, payload: Any, frames: Sequence[Any], toolkit: Any) -> Any:
    """What a read of ``view`` answers, given its tool's parsed answer.

    Args:
        view: The registry entry.
        payload: The tool's answer, from :func:`unwrap`.
        frames: The frames the tool emitted.
        toolkit: The toolkit whose tool answered.

    Raises:
        NoData: The tool answered with nothing the view can show.
    """
    if view.shape is not None:
        return view.shape(payload, frames)
    if view.finish is not None:
        return view.finish(toolkit, payload)
    return payload


def unwrap(text: str) -> Any:
    """The JSON inside a ``<tool_result>`` block, or the block's text when it is not JSON."""
    match = _WRAPPED.match(text.strip())
    body = match.group(1) if match else text
    try:
        return json.loads(body)
    except ValueError:
        return body


def plain_message(text: str) -> str:
    """A tool's failure text without its block tags, short enough for a card."""
    value = unwrap(text)
    if isinstance(value, Mapping):
        value = value.get("message") or value.get("error") or json.dumps(value)[:300]
    return _TAG.sub("", str(value)).strip()[:300] or "The read failed."
