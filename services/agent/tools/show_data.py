"""``show_data``: draw a result this turn already read, as the view its shape calls for.

The model names a kept result (``r1-kqd``, from the ``result`` attribute of a
read's ``<tool_result>`` block) and the shape it wants. The view is chosen in code
(:mod:`services.agent.data_shapes`) from the stored JSON, so no figure passes
through the model's arguments. A result that does not fit the shape asked for is
drawn as a table, with a line saying why.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import replace
from typing import TYPE_CHECKING, Any

from services.agent import data_results, data_shapes
from services.agent.data_table import Named, Table, currency_of, exchange_of, read_table
from services.agent.prompts import NEVER_TYPED, TOOL_PREFIX_KEY, tools_in_full, wrap_tool_result
from services.agent.tools.base import OpenAlgoToolkit, invalid_argument
from services.agent.viz_sink import emit, sink_of, view_not_drawn

if TYPE_CHECKING:  # pragma: no cover - typing only
    from services.agent.tools import ToolContext

SHOW_TOOL = "show_data"
KIND = data_shapes.VIEW_KIND
MAX_TITLE_CHARS = 100
MAX_KEY_CHARS = 80
SORTS = ("desc", "asc")
OPTION_KEYS = ("value", "values", "limit", "sort")
#: Where figures that are not a stored result are drawn instead.
TO_RENDER_UI = (
    "Figures from a web page, the operator or your own working are drawn with read_ui_guide "
    f"then render_ui, citing the page in WebSources. Never type {NEVER_TYPED}: read it with "
    "a tool."
)

SHOW_DESCRIPTION = (
    "Draw a result this turn already read, as a chart or card. Every read's tool_result "
    'carries a label such as result="r1-kqd": pass it as source, or a list of up to 5 for '
    "lines or a comparison. Figures from a web page, the operator or your own working go "
    "to render_ui, cited with WebSources. shape: ranking (top or bottom "
    "by one figure), values (one figure across categories in the order read, such as PE "
    "by sector, when the order matters more than who leads), change (up and down), composition (parts of a whole, such as "
    "shareholding), composition_over_time, range (before and after, or low and high), meter "
    "(one value within its range), series (lines over time: one instrument in its own "
    "units, two to five indexed to 100), compare (two to four instruments side by side), headline (one "
    "number), table, or auto. A result that does not fit, or a read that left rows out, is "
    "drawn as a table that says why. options name columns, "
    "never figures: value, values, limit, sort (desc or asc). After it, say what the view "
    "shows in a line or two; do not repeat its figures."
)
SHOW_SCHEMA: Mapping[str, Any] = {
    "type": "object",
    "properties": {
        "shape": {"type": "string", "enum": [*data_shapes.SHAPES, data_shapes.AUTO]},
        "source": {
            "anyOf": [
                {"type": "string"},
                {"type": "array", "items": {"type": "string"}, "minItems": 1, "maxItems": 5},
            ]
        },
        "options": {
            "type": "object",
            "properties": {
                "value": {"type": "string"},
                "values": {"type": "array", "items": {"type": "string"}, "maxItems": 8},
                "limit": {"type": "integer", "minimum": 1, "maximum": 25},
                "sort": {"type": "string", "enum": list(SORTS)},
            },
            "additionalProperties": False,
        },
        "title": {"type": "string", "maxLength": MAX_TITLE_CHARS},
    },
    "required": ["shape", "source"],
    "additionalProperties": False,
}


class ShowDataToolkit(OpenAlgoToolkit):
    """Draw a kept result of this turn as the view its shape calls for."""

    def __init__(self, context: ToolContext) -> None:
        """Register ``show_data`` with its schema set whole.

        Args:
            context: The run's tool context, whose ``extras`` carry the sink and
                the turn's kept results.
        """
        self._sink = sink_of(context)
        self._results = data_results.results_of(context)
        prefix = context.extras.get(TOOL_PREFIX_KEY) or ""
        self._to_render_ui = tools_in_full(TO_RENDER_UI, prefix)
        super().__init__(context, name="show_data", tools=[self.show_data])
        function = self.functions[SHOW_TOOL]
        function.description = tools_in_full(SHOW_DESCRIPTION, prefix)
        function.parameters = json.loads(json.dumps(SHOW_SCHEMA))

    def show_data(
        self,
        shape: str,
        source: str | list[str],
        options: dict[str, Any] | None = None,
        title: str = "",
    ) -> str:
        """Draw kept results as the view for ``shape``.

        Args:
            shape: One of the shapes, or ``auto``.
            source: A kept result's label, or a list of up to 5.
            options: Column names the shape reads, ``limit`` and ``sort``.
            title: The view's heading.

        Returns:
            What was drawn and why, for the model; never the figures.
        """
        if shape not in (*data_shapes.SHAPES, data_shapes.AUTO):
            invalid_argument(
                "shape",
                f"{str(shape)[:40]!r} is not a shape.",
                "Use one of: " + ", ".join((*data_shapes.SHAPES, data_shapes.AUTO)) + ".",
            )
        kept = self._kept(source)
        asked = _options(options)
        drawn = data_shapes.choose(
            shape,
            [_named(one, _named_columns(asked), self._to_render_ui) for one in kept],
            asked,
            hint=_shared_hint(kept),
        )
        heading = " ".join(str(title or "").split())[:MAX_TITLE_CHARS]
        spec = {
            "view": drawn.view,
            "shape": drawn.shape,
            "asked": shape,
            "reason": drawn.reason,
            "chart": drawn.spec["chart"],
            "table": drawn.spec["table"],
            "sources": [{"label": one.label, "tool": one.tool, "name": one.name} for one in kept],
        }
        named = ", ".join(f"{one.label} ({one.tool} {one.name})" for one in kept)
        if not emit(
            self._sink,
            tool=SHOW_TOOL,
            kind=KIND,
            spec=spec,
            title=heading,
            source=f"Data: {named}",
        ):
            return wrap_tool_result(SHOW_TOOL, view_not_drawn(self._sink, named))
        answer: dict[str, Any] = {"drawn": drawn.view, "shape": drawn.shape, "from": named}
        if drawn.reason:
            answer["table_because"] = drawn.reason
        answer["next"] = "Say what it shows in a line or two; the view carries the figures."
        return wrap_tool_result(SHOW_TOOL, self.to_json(answer))

    def _kept(self, source: str | list[str]) -> list[data_results.Kept]:
        labels = _labels(source)
        if not isinstance(labels, list) or not 1 <= len(labels) <= data_shapes.MAX_SOURCES:
            invalid_argument("source", "it takes one result label or a list of 1 to 5.")
        known = self._results.labels() if self._results is not None else []
        found: list[data_results.Kept] = []
        for label in labels:
            kept = self._results.get(label) if self._results is not None else None
            if kept is None:
                invalid_argument(
                    "source",
                    _not_kept(label, self._results, self._to_render_ui),
                    _known(known, self._results),
                )
            if kept not in found:
                found.append(kept)
        return found


def _labels(source: Any) -> Any:
    """The labels ``source`` names: one label, a list, or a list some models send as JSON text."""
    if isinstance(source, str) and source.lstrip().startswith("["):
        try:
            source = json.loads(source)
        except ValueError:
            return [source]
    return [source] if isinstance(source, str) else source


def _not_kept(label: Any, results: data_results.TurnResults | None, elsewhere: str) -> str:
    if results is not None and results.from_elsewhere(label):
        return (
            f"{label} is a result of an earlier turn or another chat, and only what this "
            "turn read is drawn."
        )
    return f"{str(label)[:24]!r} is not a result a tool read in this turn. {elsewhere}"


def _known(labels: Sequence[str], results: data_results.TurnResults | None) -> str:
    if results is None or not labels:
        return (
            "Nothing was read this turn yet: read the figures with a data tool first, then "
            "pass the result label its answer carries."
        )
    named = [
        f"{label} ({kept.tool} {kept.name})"
        for label in labels[-12:]
        if (kept := results.get(label)) is not None
    ]
    return "This turn's results: " + ", ".join(named) + "."


def _shared_hint(kept: Sequence[data_results.Kept]) -> str | None:
    """The shape every result's maker names, when they all name the same one."""
    hints = {one.hint for one in kept}
    return hints.pop() if len(hints) == 1 else None


def _named_columns(asked: Mapping[str, Any]) -> list[str]:
    """The columns the options name, which a table reads however wide the result is."""
    return [*([asked["value"]] if "value" in asked else []), *asked.get("values", [])]


def _named(kept: data_results.Kept, columns: Sequence[str], elsewhere: str) -> Named:
    """The kept read as a named table, with the currency its money is in and its exchange."""
    table = _table(kept, columns, elsewhere)
    currency = currency_of(table, _answer(kept), kept.tool, kept.arguments)
    return Named(kept.name, table, currency, exchange_of(table, kept.arguments))


def _table(kept: data_results.Kept, named: Sequence[str], elsewhere: str) -> Table:
    """The kept read as a table, marked with what the read left out when it says it did.
    ``elsewhere`` says where figures no read holds are drawn instead."""
    table = read_table(_answer(kept), keep=named)
    if table is None:
        invalid_argument(
            "source",
            f"{kept.label} ({kept.tool}) holds no rows to draw.",
            f"Draw a result whose answer lists rows. {elsewhere}",
        )
    return replace(table, cut=kept.cut) if kept.cut else table


def _answer(kept: data_results.Kept) -> Any:
    """What the read answered: a connector's page without the server around it, or its query's rows."""
    payload = kept.payload
    if (
        kept.tool == data_results.CONNECTOR_READ
        and isinstance(payload, Mapping)
        and "content" in payload
    ):
        return payload["content"]
    return payload


def _options(options: Any) -> dict[str, Any]:
    """The options a shape reads: column names, a row limit and a sort. Never a figure."""
    if options is None:
        return {}
    if not isinstance(options, Mapping):
        invalid_argument("options", "it must be an object.", 'Example: {"value": "ltp"}.')
    unknown = sorted(str(key)[:20] for key in options if key not in OPTION_KEYS)
    if unknown:
        invalid_argument(
            "options",
            f"{', '.join(unknown)} is not an option.",
            "Options name columns, never figures: " + ", ".join(OPTION_KEYS) + ".",
        )
    asked: dict[str, Any] = {}
    value = options.get("value")
    if value is not None:
        if not isinstance(value, str) or not value.strip():
            invalid_argument("options.value", "it must name one column of the result.")
        asked["value"] = value.strip()[:MAX_KEY_CHARS]
    values = options.get("values")
    if values is not None:
        if not isinstance(values, list) or not all(isinstance(one, str) for one in values):
            invalid_argument("options.values", "it must be a list of column names.")
        asked["values"] = [one.strip()[:MAX_KEY_CHARS] for one in values[:8]]
    limit = options.get("limit")
    if limit is not None:
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 25:
            invalid_argument("options.limit", "it must be a whole number from 1 to 25.")
        asked["limit"] = limit
    sort = options.get("sort")
    if sort is not None:
        if sort not in SORTS:
            invalid_argument("options.sort", "it must be desc or asc.")
        asked["sort"] = sort
    return asked
