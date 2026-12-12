"""The candles chart of one instrument's range, as ``plot_price_chart`` draws it.

``get_history`` shows its range with the same chart, so a chart of one range
cannot differ by which tool drew it.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from database.token_db import get_symbol_info
from services.agent.tools.base import as_number, json_safe
from services.agent.tools.market import chart_bars
from services.agent.tools.near_month import NearMonth
from services.agent.tools.price_reference import DailyReader, reference_close

__all__ = [
    "DEFAULT_CHART_TYPE",
    "MAX_CHART_BARS",
    "Candles",
    "ChartRange",
    "candles_spec",
]

DEFAULT_CHART_TYPE = "candlestick"

#: Most bars one chart carries. Well past what a reader can see on a screen, and
#: it costs the conversation nothing because the bars never enter the model's
#: context; the cap is here so a five-year minute range cannot build a frame
#: measured in megabytes.
MAX_CHART_BARS = 1500


@dataclass(frozen=True)
class ChartRange:
    """One instrument's range of candles, as both chart tools resolve it."""

    symbol: str
    exchange: str
    interval: str
    start: str
    end: str
    source: str
    sessions: int | None = None
    resolved: tuple[NearMonth, ...] = ()

    @property
    def title(self) -> str:
        named = self.resolved[0].title if self.resolved else self.symbol
        return f"{named} {self.exchange} {self.interval}"

    def args(self) -> dict[str, Any]:
        """The arguments the range is known by: a range charted once is not charted again."""
        return {
            "symbol": self.symbol,
            "exchange": self.exchange,
            "interval": self.interval,
            "start_date": self.start,
            "end_date": self.end,
            "source": self.source,
            "sessions": self.sessions,
        }


def master_tick(symbol: str, exchange: str) -> float | None:
    """The tick the master contract lists for an instrument, or None when it lists none."""
    tick = as_number(getattr(get_symbol_info(symbol, exchange), "tick_size", None))
    return tick if tick is not None and tick > 0 else None


@dataclass(frozen=True)
class Candles:
    """The range's candles, oldest first, their column names and the whole range's summary."""

    records: Sequence[Mapping[str, Any]]
    columns: Mapping[str, str]
    summary: Mapping[str, Any]


def candles_spec(
    span: ChartRange,
    candles: Candles,
    reader: DailyReader,
    notices: list[str],
    *,
    chart_type: str = DEFAULT_CHART_TYPE,
    indicators: Sequence[Any] = (),
) -> dict[str, Any] | None:
    """The ``candles`` frame's spec for a range, or None when it holds no bar.

    Args:
        span: The range.
        candles: Its candles.
        reader: Reads the daily close the chart's change is measured from.
        notices: The caveats so far; the chart's own are appended.
        chart_type: The shape to draw.
        indicators: The overlays, already normalised.
    """
    bars = chart_bars(list(candles.records), dict(candles.columns))
    if not bars:
        return None
    total = len(bars)
    omitted = max(0, total - MAX_CHART_BARS)
    if omitted:
        bars = bars[-MAX_CHART_BARS:]
        notices.append(
            f"{omitted} of {total} bars were older than the {MAX_CHART_BARS} the chart "
            "carries, so the chart starts later than the range asked for. The summary "
            "covers the whole range."
        )
    reference, reference_source = reference_close(reader, span.interval, bars, notices)
    spec: dict[str, Any] = {
        "symbol": span.symbol,
        "exchange": span.exchange,
        "interval": span.interval,
        "chart_type": chart_type,
        "start_date": span.start,
        "end_date": span.end,
        "source": span.source,
        "timezone": "Asia/Kolkata",
        "bar_count": len(bars),
        "bars": bars,
        "indicators": list(indicators),
        "summary": candles.summary,
        "reference_close": reference,
        "reference_source": reference_source,
        "tick_size": master_tick(span.symbol, span.exchange),
        "resolved": [near.wire() for near in span.resolved],
    }
    if notices:
        spec["notices"] = list(notices)
    return json_safe(spec)
