"""The shaped reads: how a registry read turns its tool's answer into a view's JSON.

Most reads answer with the tool's own JSON. The ones below reshape it, or read
the card the tool drew, or add what the view needs beside it. Each takes the
tool's parsed answer and the frames the tool emitted, and raises
:class:`NoData` when there is nothing to show.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from typing import Any

__all__ = ["NoData", "card", "history_reference", "oi_rows", "plain_rows", "premium_rows"]


class NoData(LookupError):
    """The tool answered, but with nothing a view can show; the message says so."""


def plain_rows(rows: Any) -> list[Any]:
    """The mapping rows of a list, or none when it is not a list."""
    return [row for row in rows if isinstance(row, Mapping)] if isinstance(rows, list) else []


def oi_rows(payload: Any, _frames: Sequence[Any]) -> dict[str, Any]:
    """An option chain as call and put open interest by strike."""
    chain = plain_rows(payload.get("chain") if isinstance(payload, Mapping) else None)
    rows = [
        {
            "strike": row.get("strike"),
            "call_oi": (row.get("ce") or {}).get("oi"),
            "put_oi": (row.get("pe") or {}).get("oi"),
        }
        for row in chain
    ]
    return {
        "underlying": payload.get("underlying") if isinstance(payload, Mapping) else None,
        "expiry_date": payload.get("expiry_date") if isinstance(payload, Mapping) else None,
        "atm_strike": payload.get("atm_strike") if isinstance(payload, Mapping) else None,
        "spot": payload.get("underlying_ltp") if isinstance(payload, Mapping) else None,
        "rows": rows,
    }


def premium_rows(_payload: Any, frames: Sequence[Any]) -> dict[str, Any]:
    """The combined premium chart the tool drew, as rows of ``{time, value}``."""
    spec = _frame_spec(frames, "candles")
    bars = plain_rows(spec.get("bars"))
    rows = [{"time": bar.get("time"), "value": bar.get("close")} for bar in bars]
    return {
        "title": spec.get("symbol"),
        "subtitle": spec.get("subtitle"),
        "interval": spec.get("interval"),
        "value_label": spec.get("value_label"),
        "rows": rows,
        "last": rows[-1]["value"] if rows else None,
        "notices": spec.get("notices") or [],
    }


def card(kind: str) -> Callable[[Any, Sequence[Any]], Any]:
    """The first card of ``kind`` the tool drew, as a market component reads it."""

    def shape(_payload: Any, frames: Sequence[Any]) -> dict[str, Any]:
        for frame in frames:
            if getattr(frame, "kind", None) == kind:
                return {
                    "kind": frame.kind,
                    "spec": frame.spec,
                    "title": frame.title,
                    "source": frame.source,
                }
        raise NoData("No card came back for these instruments.")

    return shape


def _frame_spec(frames: Sequence[Any], kind: str) -> Mapping[str, Any]:
    for frame in frames:
        if getattr(frame, "kind", None) == kind and isinstance(frame.spec, Mapping):
            return frame.spec
    raise NoData("No data came back for this view.")


def history_reference(toolkit: Any, payload: Any) -> Any:
    """The ``history`` answer with the price its line is coloured against.

    The same rule and the same kept previous close as ``plot_price_chart``, so
    a view's own chart and the candlestick card agree on the day's return.
    """
    from services.agent.tools.market import epoch_seconds
    from services.agent.tools.price_reference import DailyReader, reference_close

    if not isinstance(payload, dict):
        return payload
    bars = [
        {"time": moment, "close": candle["close"]}
        for candle in plain_rows(payload.get("candles"))
        if (moment := epoch_seconds(candle.get("timestamp"))) is not None
        and isinstance(candle.get("close"), (int, float))
        and not isinstance(candle.get("close"), bool)
    ]
    if not bars:
        return {**payload, "reference_close": None, "reference_source": None}
    reader = DailyReader(
        toolkit.service_call,
        str(payload.get("symbol") or ""),
        str(payload.get("exchange") or ""),
        str(payload.get("source") or "api"),
        toolkit.daily_spelling(),
    )
    notices = list(payload.get("notices") or [])
    reference, source = reference_close(reader, str(payload.get("interval") or ""), bars, notices)
    out = {**payload, "reference_close": reference, "reference_source": source}
    if notices:
        out["notices"] = notices
    return out
