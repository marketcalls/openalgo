"""The card a data tool draws of what it read, so its figures are never retyped.

``get_quote``, ``get_quotes``, ``get_depth``, ``get_funds``, ``get_positions``,
``get_holdings`` and ``get_orderbook`` each draw one ``snapshot`` card of what
they read, through the run's viz sink, on every kind of model. The card's data
is the registry read's answer taken from the tool's own result through the
shaping a view's read uses, so a card and a view of one read cannot differ, and
the browser refreshes the card with that read. ``get_history`` draws its range
as the ``candles`` chart ``plot_price_chart`` draws, and a range either tool
already charted in this answer is not charted again.

A card is drawn only when the run carries a viz sink and a
:class:`SnapshotCards` record, which a chat app's turn never has, and the tool's
answer says a card is on screen only when one is.
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from services.agent.tools import context_value
from services.agent.tools.near_month import NearMonth
from services.agent.view_reads import shaped, unwrap
from services.agent.view_shapes import NoData
from services.agent.views import VIEWS, ViewRefused, checked_args, subject_of
from services.agent.viz_sink import SNAPSHOT_KIND, chart_room, emit, left_out_message, sink_of
from utils import real_threading

if TYPE_CHECKING:
    from services.agent.tools.candles_card import ChartRange

__all__ = [
    "CARD_SHOWN",
    "Asked",
    "CHART_SHOWN",
    "HISTORY_READ",
    "KEY",
    "SNAPSHOT_KIND",
    "SnapshotCards",
    "mark_charted",
    "show",
    "show_chart",
]

#: Where a run keeps its :class:`SnapshotCards` in ``ToolContext.extras``.
KEY = "snapshot_cards"
#: The line a tool's answer ends with when its card is on the trader's screen.
CARD_SHOWN = (
    "The trader already sees these figures in a card shown with your answer. Do not retype them "
    "as a markdown table; summarise or interpret them instead."
)
#: The line ``get_history``'s answer ends with when its range is charted on screen.
CHART_SHOWN = (
    "The trader already sees these candles as a chart shown with your answer. Do not list the "
    "bars or retype them as a table; describe what the chart shows instead."
)
#: The registry read a range of candles is charted under.
HISTORY_READ = "history"
#: The field a read's answer must fill for its card to show any figure. A book
#: is drawn even when empty, because an empty book is an answer.
_FIGURES = {"quotes": "quote", "multi_quotes": "results", "depth": "depth", "funds": "funds"}


@dataclass(frozen=True)
class Asked:
    """What a data tool read: the tool, the registry read and its arguments, and
    each bare underlying it read as its near-month future."""

    tool: str
    read: str
    args: Mapping[str, Any]
    resolved: tuple[NearMonth, ...] = ()


class SnapshotCards:
    """The reads one answer drew a card of, by read and arguments. Safe across threads."""

    def __init__(self) -> None:
        self._drawn: set[str] = set()
        self._lock = real_threading.Lock()

    def claim(self, read: str, args: Mapping[str, Any]) -> bool:
        """True when this answer has no card of ``read`` with ``args`` yet; it has one now."""
        key = _key(read, args)
        with self._lock:
            if key in self._drawn:
                return False
            self._drawn.add(key)
            return True

    def holds(self, read: str, args: Mapping[str, Any]) -> bool:
        """True when this answer already has a card of ``read`` with ``args``."""
        key = _key(read, args)
        with self._lock:
            return key in self._drawn


def _key(read: str, args: Mapping[str, Any]) -> str:
    return json.dumps([read, args], sort_keys=True, separators=(",", ":"), default=str)


def _cards(toolkit: Any, display: bool) -> tuple[Any, SnapshotCards] | None:
    """The run's sink and record, when this answer draws cards and the model asked for one."""
    context = getattr(toolkit, "context", None)
    sink = sink_of(context)
    cards = context_value(context, KEY)
    if not display or sink is None or not isinstance(cards, SnapshotCards):
        return None
    return sink, cards


def mark_charted(toolkit: Any, span: ChartRange) -> None:
    """Record that ``plot_price_chart`` charted ``span``, so ``get_history`` does not again."""
    found = _cards(toolkit, True)
    if found is not None:
        found[1].claim(HISTORY_READ, span.args())


def _mode(toolkit: Any) -> str:
    from services.agent.tools.account import current_mode

    return current_mode(bool(getattr(toolkit, "analyzer_mode", False)))


def show(toolkit: Any, asked: Asked, *, text: str, display: bool) -> str:
    """A data tool's answer, after drawing its card when this answer shows one.

    Wire contract: one ``Viz`` frame of kind :data:`SNAPSHOT_KIND`, its source
    the registry read's own words (``Quote INFY``) and its title the same, or
    ``CRUDEOIL, near month: CRUDEOIL19DEC26FUT`` for one bare underlying read as
    its future. Its spec is ``{"read": <registry name>, "args": <its
    arguments>, "data": <what that read answers>, "as_of": <epoch seconds>,
    "mode": "live" | "analyze", "resolved": [{"from", "symbol", "exchange",
    "expiry"}, ...]}``, ``resolved`` holding one entry per name read as its
    near-month future. One card per read and arguments per answer.

    Args:
        toolkit: The toolkit whose tool read the figures.
        asked: What it read.
        text: The tool's answer.
        display: False when the model reads the figures only to reason with.

    Returns:
        ``text``, ending with :data:`CARD_SHOWN` when a card of this read is on
        screen.
    """
    found = _cards(toolkit, display)
    if found is None:
        return text
    sink, cards = found
    view = VIEWS[asked.read]
    try:
        checked = checked_args(view, dict(asked.args))
        data = shaped(view, unwrap(text), (), toolkit)
    except (ViewRefused, NoData):
        return text
    figures = _FIGURES.get(asked.read)
    if not isinstance(data, dict) or (figures is not None and not data.get(figures)):
        return text
    if cards.claim(asked.read, checked):
        label = subject_of(view, checked)
        one = len(asked.resolved) == 1 and "symbol" in checked
        spec = {
            "read": asked.read,
            "args": checked,
            "data": data,
            "as_of": time.time(),
            "mode": _mode(toolkit),
            "resolved": [near.wire() for near in asked.resolved],
        }
        title = asked.resolved[0].title if one else label
        emit(sink, tool=asked.tool, kind=SNAPSHOT_KIND, spec=spec, title=title, source=label)
    return f"{text}\n{CARD_SHOWN}"


def show_chart(
    toolkit: Any,
    *,
    tool: str,
    span: ChartRange,
    text: str,
    display: bool,
    build: Callable[[], dict[str, Any] | None],
) -> str:
    """``get_history``'s answer, after charting its range when this answer shows one.

    Wire contract: one ``Viz`` frame of kind ``candles`` with the spec
    ``plot_price_chart`` draws, its source ``history_service``. A range either
    tool already charted in this answer is not charted again, and a chart past
    the turn's :data:`~services.agent.viz_sink.MAX_TURN_CHARTS` is left out.

    Args:
        toolkit: The toolkit that read the candles.
        tool: The tool's name.
        span: The range.
        text: The tool's answer.
        display: False when the model reads the candles only to reason with.
        build: Builds the chart's spec, None when the range holds no bar. Called
            only when a chart is drawn, since it may read the previous close.

    Returns:
        ``text``, ending with :data:`CHART_SHOWN` when the range is charted on
        screen, or with the left-out line when the turn's charts are used up.
    """
    found = _cards(toolkit, display)
    if found is None:
        return text
    sink, cards = found
    args = span.args()
    if cards.holds(HISTORY_READ, args):
        return f"{text}\n{CHART_SHOWN}"
    left_out = f"{text}\n{left_out_message('chart', span.symbol)}"
    if not chart_room(sink):
        return left_out
    spec = build()
    if spec is None:
        return text
    if not cards.claim(HISTORY_READ, args):
        return f"{text}\n{CHART_SHOWN}"
    if not emit(
        sink, tool=tool, kind="candles", spec=spec, title=span.title, source="history_service"
    ):
        return left_out
    return f"{text}\n{CHART_SHOWN}"
