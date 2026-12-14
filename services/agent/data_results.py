"""The data results of one turn, kept so ``show_data`` draws them by name.

Every read tool's ``<tool_result>`` block is kept here as the model was shown
it, and labelled ``result="r3-kqd"``. ``show_data`` names a result by that
label, and the view is drawn from the kept JSON, so a model never types a
figure into a chart.

A tool never sees its own call id, and the engines number their calls in their
own ways, so the label is the platform's: ``r1``, ``r2`` and on, in the order
the turn's reads answered, then the turn's own three letters. A label from an
earlier turn or another chat names other letters, so it is refused rather than
read as this turn's result of the same number.

The store lives in ``ToolContext.extras`` under :data:`KEY`, created per
request beside the viz sink, so every toolkit an API model's run builds and an
engine turn's bridge session share one. No agno import, so the bridge can use it.
"""

from __future__ import annotations

import json
import re
import secrets
from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass, field
from typing import Any

from services.agent import prompts
from services.agent.tools import context_value
from utils import real_threading

__all__ = [
    "KEY",
    "MAX_RESULTS",
    "Kept",
    "TurnResults",
    "connector_shape",
    "left_out",
    "recorder",
    "results_of",
]

KEY = "data_results"
#: Results one turn keeps; a turn's reads are a few dozen at most.
MAX_RESULTS = 100
#: The attribute a kept result's block carries.
ATTRIBUTE = "result"
#: Tools whose results are never kept: their own answers name results already kept.
NEVER_KEPT = frozenset({"show_data"})
#: The tool a connector's read runs through; its ``server`` and ``tool`` name the read.
CONNECTOR_READ = "call_mcp_tool"

_OPENING = re.compile(rf"\A(?P<lead>\s*<{prompts.TAG_TOOL_RESULT})(?P<rest>\b[^>]*>)")
#: A result's block, and after it the line a read adds when it drew a card.
_LEADING_BLOCK = re.compile(
    rf"\A\s*<{prompts.TAG_TOOL_RESULT}\b[^>]*>\n?(?P<body>.*?)\n?</{prompts.TAG_TOOL_RESULT}>",
    re.DOTALL,
)
_LABEL = re.compile(r"\Ar[1-9][0-9]{0,3}-(?P<tag>[a-z]{3})\Z")
#: Letters a turn's tag is drawn from: no vowel, so a tag never spells a word.
_TAG_LETTERS = "bcdfghjkmnpqrstvwxz"


@dataclass(frozen=True)
class Kept:
    """One kept result: the tool that answered, its label, and the JSON the model was shown."""

    label: str
    tool: str
    payload: Any
    #: The call's plain arguments (text, figures, flags), which name what was read.
    arguments: Mapping[str, Any] = field(default_factory=dict)
    #: The shape a tool's maker says its result has, when one does (``connector.json``).
    hint: str | None = None
    #: What the read says it left out, in words, when its rows are not the whole answer.
    cut: str | None = None

    @property
    def name(self) -> str:
        """What the result is about, as a series or a row is named: its symbol, else its tool."""
        for key in ("symbol", "underlying", "name", "tool"):
            value = self.arguments.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()[:40]
        return self.tool


class TurnResults:
    """The data results of one turn, by label. Safe across threads."""

    def __init__(self, tag: str | None = None) -> None:
        """Start a turn's store.

        Args:
            tag: The turn's three letters; drawn at random when None.
        """
        if tag is None:
            tag = "".join(secrets.choice(_TAG_LETTERS) for _ in range(3))
        if not re.fullmatch(r"[a-z]{3}", tag):
            raise ValueError("a turn's tag is three lowercase letters")
        self.tag = tag
        self._kept: dict[str, Kept] = {}
        self._lock = real_threading.Lock()

    def keep(
        self,
        tool: str,
        payload: Any,
        arguments: Mapping[str, Any] | None = None,
        hint: str | None = None,
        cut: str | None = None,
    ) -> Kept | None:
        """Keep ``payload`` under the next label, or None when the turn holds its most."""
        plain = {
            str(key): value
            for key, value in (arguments or {}).items()
            if isinstance(value, int | float | bool)
            or (isinstance(value, str) and len(value) <= 200)
        }
        with self._lock:
            if len(self._kept) >= MAX_RESULTS:
                return None
            label = f"r{len(self._kept) + 1}-{self.tag}"
            kept = Kept(label, tool, payload, plain, hint, cut)
            self._kept[label] = kept
            return kept

    def get(self, label: str) -> Kept | None:
        """The result kept under ``label`` this turn."""
        if not isinstance(label, str) or not _LABEL.match(label):
            return None
        with self._lock:
            return self._kept.get(label)

    def from_elsewhere(self, label: Any) -> bool:
        """Whether ``label`` is a result label of an earlier turn or another chat."""
        found = _LABEL.match(label) if isinstance(label, str) else None
        return found is not None and found["tag"] != self.tag

    def labels(self) -> list[str]:
        """Every label kept this turn, oldest first."""
        with self._lock:
            return list(self._kept)

    def stamp(
        self,
        tool: str,
        result: Any,
        arguments: Mapping[str, Any] | None = None,
        hint: str | None = None,
    ) -> Any:
        """``result`` with its label, kept; unchanged when it is no read's answer.

        Every ``<tool_result>`` block the tool did not mark failed is kept, with
        its JSON when its body is JSON, so the model can name any read it was
        shown; ``show_data`` says which ones hold no table of figures. A line
        after the block, such as the one a read adds when it drew its card, is
        left as it is.
        """
        if tool in NEVER_KEPT or not isinstance(result, str) or prompts.reports_failure(result):
            return result
        block = _LEADING_BLOCK.match(result)
        if block is None:
            return result
        payload = _json(block["body"])
        kept = self.keep(tool, payload, arguments, hint, left_out(tool, payload))
        if kept is None:
            return result
        return _OPENING.sub(
            lambda found: f'{found["lead"]} {ATTRIBUTE}="{kept.label}"{found["rest"]}',
            result,
            count=1,
        )


#: The fields a read counts what it left out in, and what each counts.
_OMITTED = (
    ("rows_omitted", "rows"),
    ("results_omitted", "results"),
    ("strikes_omitted", "strikes"),
)


def _count(value: Any) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) else 0


def left_out(tool: str, payload: Any) -> str | None:
    """What a read says it left out of its answer, in words, or None when it sent all of it.

    A read says so by ``truncated``, by a count of the rows, results or
    strikes it omitted, or, for a connector, by a page of several or a query
    that matched more rows than it returned.
    """
    if not isinstance(payload, Mapping):
        return None
    if payload.get("truncated") is True:
        return "the tool cut its answer short"
    for key, things in _OMITTED:
        omitted = _count(payload.get(key))
        if omitted > 0:
            return f"the read left {omitted} {things} out"
    if tool != CONNECTOR_READ:
        return None
    pages = _count(payload.get("pages"))
    if pages > 1:
        return f"it is page {_count(payload.get('page'))} of {pages} of the connector's answer"
    if "query" in payload and payload.get("more") is True:
        return "more rows matched the query than it returned"
    return None


def _json(body: str) -> Any:
    try:
        return json.loads(body)
    except ValueError:
        return None


def results_of(context: Any) -> TurnResults | None:
    """The turn's kept results, or None when the surface made none."""
    found = context_value(context, KEY)
    return found if isinstance(found, TurnResults) else None


def connector_shape(tool: str, arguments: Mapping[str, Any]) -> str | None:
    """The shape a connector's manifest gives the read a call ran, or None when it gives none."""
    if tool != CONNECTOR_READ:
        return None
    server, name = arguments.get("server"), arguments.get("tool")
    if not isinstance(server, str) or not isinstance(name, str):
        return None
    from services.agent.mcp import modules

    found = modules.module_server(server.strip().lower())
    return found[1].shape_of(name.strip()) if found is not None else None


def recorder(results: TurnResults, changing: Collection[str] = ()) -> Callable[..., Any]:
    """A tool hook that labels and keeps each read's table of figures.

    It goes outermost, so it keeps what the model is shown, after the other
    hooks masked a saved key or rewrote a refusal. A connector read keeps the
    shape its manifest names (:func:`connector_shape`).

    Args:
        results: The turn's store.
        changing: Tools that change something (an order, a save), never kept.
            An API model's run also names them through its toolkits.
    """
    from services.agent import tool_directory, tool_guard

    skipped = frozenset(changing)

    def record_result(
        function_name: str,
        function_call: Callable[..., Any],
        arguments: dict[str, Any],
        run_context: Any = None,
    ) -> Any:
        result = function_call(**arguments)
        tool, asked = tool_directory.shown(function_name, arguments)
        toolkits = getattr(run_context, "tools", None) or ()
        if tool in skipped or tool_guard.changes_something(tool, toolkits):
            return result
        plain = asked if isinstance(asked, Mapping) else {}
        return results.stamp(tool, result, plain, connector_shape(tool, plain))

    return record_result
