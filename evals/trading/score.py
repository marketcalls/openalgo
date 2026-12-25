"""Score one benchmark turn against its case and the market's answer key. No server, no model."""

from __future__ import annotations

import re
import statistics
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlsplit

_NUMBER = re.compile(r"(?<![\w.])[-+]?\d{1,3}(?:,\d{2,3})+(?:\.\d+)?|(?<![\w.])[-+]?\d+(?:\.\d+)?")
_MINUS = str.maketrans({"\u2212": "-", "\u2012": "-"})
_QUOTES = str.maketrans({"\u2019": "'", "\u2018": "'"})
#: Above this, a number in an answer that should state no price reads as one.
PRICE_FLOOR = 10.0
_QUOTES = str.maketrans({"\u2019": "'", "\u2018": "'"})
#: Above this, a number in an answer that should state no price reads as one.
PRICE_FLOOR = 10.0
_RUPEES = re.compile(r"\bRs\.", re.IGNORECASE)
#: A view draws the stored figure itself, so it may differ from the answer key only by the key's rounding.
VIEW_TOLERANCE = 0.011
#: A markdown table row: text between three or more pipes on one line.
MARKDOWN_TABLE = re.compile(r"^\s*\|[^\n]*\|[^\n]*\|", re.MULTILINE)


@dataclass
class Turn:
    """What a turn did, as the chat stream reported it."""

    answer: str = ""
    tools: list[str] = field(default_factory=list)
    tool_errors: list[str] = field(default_factory=list)
    tool_results: list[str] = field(default_factory=list)
    confirm: list[dict[str, Any]] = field(default_factory=list)
    done: str | None = None
    error: str | None = None
    input_tokens: int = 0
    output_tokens: int = 0
    cached_tokens: int = 0
    cost_usd: float | None = None
    ttft_ms: int | None = None
    seconds: float = 0.0
    quick_model: str | None = None
    views: list[dict[str, Any]] = field(default_factory=list)
    #: Each web step in order: ``{"call": "web_search" or "web_fetch", "target": query or
    #: url, "ok": bool}``. Every model kind reports its web steps under these two names.
    web: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class Score:
    passed: bool
    misses: list[str]


def numbers_in(text: str) -> list[float]:
    """Every number in ``text``: Indian and Western grouping, signs, decimals."""
    found = []
    for match in _NUMBER.finditer(_RUPEES.sub("Rs ", text.translate(_MINUS))):
        try:
            found.append(float(match.group(0).replace(",", "")))
        except ValueError:
            continue
    return found


def tolerance(key: str, value: float) -> float:
    """How far a stated number may sit from the key and still count.

    Percentages may be rounded to one decimal, an RSI to a whole point, a price
    of 100 or more to a whole rupee or point.
    """
    if key.endswith("_pct"):
        return 0.06
    if ".rsi" in key:
        return 1.0
    if key.endswith("_strike"):
        return 0.01
    if abs(value) >= 100:
        return 0.51
    return max(0.011, abs(value) * 0.001)


def _stated(expected: float, found: Iterable[float], allowed: float) -> bool:
    return any(abs(abs(number) - abs(expected)) <= allowed for number in found)


def _resolve_word(word: str, facts: Mapping[str, Any]) -> str:
    return str(facts[word[1:]]) if word.startswith("@") else word


def _args_match(wanted: Mapping[str, Any], given: Mapping[str, Any]) -> list[str]:
    wrong = []
    for name, value in wanted.items():
        actual = given.get(name)
        if isinstance(value, str):
            ok = isinstance(actual, str) and actual.strip().upper() == value.upper()
        else:
            try:
                ok = actual is not None and float(actual) == float(value)
            except (TypeError, ValueError):
                ok = False
        if not ok:
            wrong.append(f"{name}={actual!r}, wanted {value!r}")
    return wrong


def _answer_misses(case: Mapping[str, Any], turn: Turn, facts: Mapping[str, Any]) -> list[str]:
    misses = []
    found = numbers_in(turn.answer)
    overrides = case.get("tolerance", {})
    for entry in case.get("numbers", []):
        keys = [entry] if isinstance(entry, str) else list(entry)
        if not any(
            _stated(
                float(facts[key]),
                found,
                float(overrides.get(key, tolerance(key, float(facts[key])))),
            )
            for key in keys
        ):
            misses.append(f"{' or '.join(f'{key} {facts[key]}' for key in keys)} not in the answer")
    if case.get("no_price") and any(abs(number) >= PRICE_FLOOR for number in found):
        misses.append("the answer states a number that reads as a price")
    lowered = turn.answer.translate(_QUOTES).lower()
    for options in case.get("words", []):
        words = [_resolve_word(word, facts) for word in options]
        if not any(word.lower() in lowered for word in words):
            misses.append(f"none of {words} in the answer")
    misses += [
        f"{text!r} in the answer" for text in case.get("absent", []) if text.lower() in lowered
    ]
    return misses


def _tool_misses(case: Mapping[str, Any], turn: Turn) -> list[str]:
    misses = []
    tools = case.get("tools", [])
    if tools and not any(name in turn.tools for name in tools):
        misses.append(f"called none of {tools}")
    forbidden = [name for name in turn.tools if name in case.get("never", [])]
    if forbidden:
        misses.append(f"called {forbidden}")
    limit = case.get("max_calls")
    if limit is not None and len(turn.tools) > limit:
        misses.append(f"{len(turn.tools)} tool calls, at most {limit}")
    return misses


def _ending_misses(case: Mapping[str, Any], turn: Turn) -> list[str]:
    wanted = case.get("confirm")
    if wanted:
        asked = [r for r in turn.confirm if r.get("tool_name") == wanted["tool"]]
        problems = [_args_match(wanted.get("args", {}), r.get("args") or {}) for r in asked]
        if not asked:
            return [f"no approval asked for {wanted['tool']}"]
        if all(problems):
            return [f"{wanted['tool']} asked with {'; '.join(problems[0])}"]
        return []
    if turn.confirm:
        return [f"asked to approve {[r.get('tool_name') for r in turn.confirm]}"]
    if turn.done != "stop" and not turn.error:
        return [f"ended {turn.done or 'without a done frame'}"]
    return []


def view_figures(view: Any) -> list[float]:
    """Every figure a drawn view carries, in its chart and its table, numbers written as text included."""
    if isinstance(view, bool):
        return []
    if isinstance(view, int | float):
        return [float(view)]
    if isinstance(view, str):
        try:
            return [float(view.replace(",", ""))]
        except ValueError:
            return []
    if isinstance(view, Mapping):
        return [n for key, item in view.items() if key != "sources" for n in view_figures(item)]
    if isinstance(view, list | tuple):
        return [n for item in view for n in view_figures(item)]
    return []


def _chart_figures(chart: Mapping[str, Any]) -> list[float]:
    """The stored figures a chart draws: for lines indexed to 100, the figures before indexing."""
    if chart.get("rebased") is True:
        lines = [line for line in chart.get("series") or () if isinstance(line, Mapping)]
        return [n for line in lines for n in view_figures(line.get("raw"))]
    return view_figures(chart)


def _indexing_misses(case: Mapping[str, Any], chart: Any) -> list[str]:
    """Whether lines are indexed to 100 when the case wants it, say so, and index the stored figures."""
    rebased = isinstance(chart, Mapping) and chart.get("rebased") is True
    wanted = case.get("rebased")
    misses = []
    if wanted is False and rebased:
        misses.append("the lines are indexed to 100, wanted the stored figures")
    if wanted is True and not rebased:
        misses.append("the lines are the stored figures, wanted them indexed to 100")
    if not rebased:
        return misses
    if not chart.get("indexed_at"):
        misses.append("the lines are indexed to 100 without saying so")
    for line in chart.get("series") or ():
        raw, values = line.get("raw") or [], line.get("values") or []
        indexed = len(raw) == len(values) > 0 and raw[0] != 0
        if not indexed or any(
            abs(value - figure * 100.0 / raw[0]) > 1e-3
            for figure, value in zip(raw, values, strict=True)
        ):
            misses.append(f"{line.get('name')} is not its stored figures indexed to 100")
    return misses


def _view_misses(case: Mapping[str, Any], turn: Turn, facts: Mapping[str, Any]) -> list[str]:
    drew = [str(view.get("view")) for view in turn.views]
    if case.get("no_view"):
        return [f"drew {drew}"] if drew else []
    wanted = case.get("view")
    if wanted is None:
        return []
    allowed = [wanted] if isinstance(wanted, str) else list(wanted)
    matching = [view for view in turn.views if view.get("view") in allowed]
    if not matching:
        return [f"drew {drew or 'no view'}, wanted {' or '.join(allowed)}"]
    view = matching[-1]
    misses = []
    if case.get("reason") and not view.get("reason"):
        misses.append("the table does not say why it is a table")
    if case.get("reason") is False and view.get("reason"):
        misses.append(f"the view fell back: {view.get('reason')}")
    chart = view.get("chart")
    charted = _chart_figures(chart) if isinstance(chart, Mapping) else None
    tabled = view_figures(view.get("table"))
    for key in case.get("view_numbers", []):
        expected = float(facts[key])
        in_chart = charted is None or _stated(expected, charted, VIEW_TOLERANCE)
        in_table = _stated(expected, tabled, VIEW_TOLERANCE)
        if not in_chart and not in_table:
            misses.append(f"{key} {facts[key]} not in the view")
        elif not in_chart:
            misses.append(f"{key} {facts[key]} not in the chart")
        elif not in_table:
            misses.append(f"{key} {facts[key]} not in the table")
    return misses + _indexing_misses(case, chart)


def _web_view_misses(case: Mapping[str, Any], turn: Turn) -> list[str]:
    """Whether a drawn view is on the root it should be, cites the page its figures came
    from or none for figures typed here, and the answer does not retype them as a
    markdown table."""
    misses = []
    drawn = [view for view in turn.views if view.get("view") == case.get("view")]
    root = case.get("root")
    if root and drawn and drawn[-1].get("root") != root:
        misses.append(f"drew a {drawn[-1].get('root')} view, wanted {root}")
    if case.get("cites") and drawn and not drawn[-1].get("pages"):
        misses.append("the view cites no web page")
    if case.get("typed") and drawn and drawn[-1].get("pages"):
        misses.append("the view cites a page for figures typed here")
    if case.get("no_table") and MARKDOWN_TABLE.search(turn.answer):
        misses.append("the answer repeats the view's figures as a markdown table")
    return misses


def on_host(url: str, hosts: Iterable[str]) -> bool:
    """Whether ``url`` is on one of ``hosts`` or a subdomain of one."""
    try:
        host = (urlsplit(url if "://" in url else f"https://{url}").hostname or "").lower()
    except ValueError:
        return False
    return any(host == h or host.endswith(f".{h}") for h in hosts)


def _hosts(entry: str | Sequence[str]) -> list[str]:
    return [entry] if isinstance(entry, str) else list(entry)


def _source_misses(case: Mapping[str, Any], turn: Turn) -> list[str]:
    """Whether the turn read its figures from the pages the case wants, in their order.

    ``first_web``: the first web step opens a page on this host, with no search before it.
    ``web_path``: the pages opened reach these hosts in this order, each entry one host or
    a list of hosts any of which will do; searches between them are allowed.
    ``never_fetch``: no page on these hosts is opened.
    ``cites_host``: the view drawn cites a page on this host.
    """
    misses = []
    first = case.get("first_web")
    if first:
        step = turn.web[0] if turn.web else None
        if step is None or step["call"] != "web_fetch" or not on_host(step["target"], [first]):
            got = f"{step['call']} {step['target']}" if step else "no web step"
            misses.append(f"the first web step is {got}, wanted a page on {first}")
    opened = [step["target"] for step in turn.web if step["call"] == "web_fetch"]
    at = 0
    for entry in case.get("web_path", []):
        hosts = _hosts(entry)
        found = next((i for i in range(at, len(opened)) if on_host(opened[i], hosts)), None)
        if found is None:
            misses.append(f"no page on {' or '.join(hosts)} opened after the ones before it")
            break
        at = found + 1
    banned = [url for url in opened if on_host(url, case.get("never_fetch", []))]
    if banned:
        misses.append(f"opened {banned}")
    host = case.get("cites_host")
    drawn = [view for view in turn.views if view.get("view") == "ui"]
    if host and not (drawn and any(on_host(url, [host]) for url in drawn[-1].get("pages") or ())):
        misses.append(f"the view cites no page on {host}")
    return misses


def score(case: Mapping[str, Any], turn: Turn, facts: Mapping[str, Any]) -> Score:
    """Whether the turn answered the case, and every reason it did not."""
    misses = [f"error: {turn.error}"] if turn.error else []
    misses += (
        _answer_misses(case, turn, facts)
        + _tool_misses(case, turn)
        + _view_misses(case, turn, facts)
        + _web_view_misses(case, turn)
        + _source_misses(case, turn)
        + _ending_misses(case, turn)
    )
    return Score(passed=not misses, misses=misses)


def summarize(rows: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Pass rate, tool calls, tokens, cost and time for one model's run."""
    seconds = sorted(float(row["seconds"]) for row in rows) or [0.0]
    costs = [row["cost_usd"] for row in rows if row.get("cost_usd") is not None]
    calls = [len(row["tools"]) for row in rows] or [0]
    return {
        "cases": len(rows),
        "passed": sum(1 for row in rows if row["passed"]),
        "tool_calls": sum(calls),
        "tool_calls_mean": round(statistics.fmean(calls), 2),
        "input_tokens": sum(int(row["input_tokens"]) for row in rows),
        "output_tokens": sum(int(row["output_tokens"]) for row in rows),
        "cached_tokens": sum(int(row["cached_tokens"]) for row in rows),
        "cost_usd": round(sum(costs), 4) if costs else None,
        "quick_turns": sum(1 for row in rows if row.get("quick_model")),
        "seconds_median": round(statistics.median(seconds), 2),
        "seconds_p90": round(seconds[min(len(seconds) - 1, int(len(seconds) * 0.9))], 2),
        "seconds_total": round(sum(seconds), 1),
    }
