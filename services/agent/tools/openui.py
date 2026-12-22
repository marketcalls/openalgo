"""The rendering tool: views the model composes, on data OpenAlgo supplies.

The markup is OpenUI Lang 1.x. A view rooted at ``Col`` is drawn with OpenUI's
Intelligent UI library and OpenAlgo's market components; a view rooted at
``Dashboard`` is drawn with OpenUI's dashboard library, its KPIs, charts and
tables, and is checked against that library's names and parameters. The model
writes the *view*: cards, tables, charts, inputs and ``Query``
statements that name a read in :mod:`services.agent.views`. The browser runs each Query against
``/agent/api/view-data`` and binds the answer, so a view of positions, an
option chain or a connector's screener carries numbers OpenAlgo read, not
numbers the model typed. Market components (``Candlestick``, ``Payoff``,
``LiveQuote``, ``LiveDepth``, ``LiveTable``, ``LiveCombo``) take symbols and
fetch or stream their own data.

The component vocabulary and the guide the model reads both come from
``frontend/src/lib/agent/openuiLibrary.ts``, the library the browser renders
with: ``docs/prompt/openui-lang.md`` and ``docs/prompt/openui-dashboard.md`` are
generated from them and read through the ``read_ui_guide`` tool, and
``docs/prompt/openui-components.json`` lists each library's component, action
and function names, and each component's positional parameters, for the checks
below.

What this file refuses, so the model can fix it in one retry
-------------------------------------------------------------

* **No entry.** A program must begin ``root = Col(...)`` or
  ``root = Dashboard(...)``; without an entry it renders nothing at all.
* **A component written as an object literal**, ``{type: "element",
  typeName: ...}``. The renderer draws such a value as the component it names,
  so ``WebSources`` written that way would skip every check below.
* **A URL outside ``WebSources``.** Markdown in a card can carry a link or an
  image, and a fetched URL is how data leaves the machine. Tool output reaches
  the model, so it is exposed to exactly the injection that would aim one.
* **A ``WebSources`` page no web step of this turn returned or opened**
  (:mod:`services.agent.web_sources`), or one that is not a plain http or
  https address on the public web. A view never fetches a page; a cited one
  opens only when the trader clicks it, and only an address the ``ui`` frame's
  ``pages`` lists.
* **HTML, a script or data URL, a link or an event handler inside a
  string.** The library draws strings as text and its ``Svg`` shapes take no
  link, script or event, so a drawing holds shapes and words only.
* **An unknown component, function or action, a ``Mutation``, ``@OpenUrl``,
  or ``@Run`` on anything but a Query.** Nothing in a view writes, and nothing
  in a view opens a page. The library's ``HtmlView``, ``Image``, ``YouTube``
  and ``Link`` are not in the list, so they are unknown here.
* **A Query on anything but a view read**, or with defaults that hold data.
  OpenUI shows a Query's defaults until the first answer and keeps them when a
  read fails, so a non-empty default is a typed number in disguise.
* **A refresh the read cannot bear.** Live fields rerun every second from the
  browser's own socket; a server read reruns no faster than
  :data:`services.agent.views.MIN_REFRESH_SECONDS`.
* **A reference to a name that is never defined**, which draws as a hole.
* **A call the library's schema refuses**: more arguments than the component
  takes, a required one missing or written as ``null``, or a literal outside
  the words a parameter takes (``Chart("doughnut", ...)``). The browser would
  drop that part and draw the rest; the refusal names the parameter and its
  signature, and the words it takes.

* **A dashboard that breaks the chooser the trader agreed to.** In a view
  rooted at ``Dashboard``: a Column, Series, Kpi, KeyValue, Goal, Stat or Card
  named for a price, a candle, volume, open interest, a Greek or P&L that holds
  written numbers (those come from a Query); a TimeSeries of more than
  :data:`MAX_TIME_SERIES` series (SmallMultiples draws them); parts of a whole
  drawn as a line (a Donut, or stacked ``"percent"`` over time); a
  ``WebSources`` anywhere but among the Dashboard's own parts, where it is
  drawn; and a Column of kind ``"link"``.

* **A program nested deeper than the reader follows**
  (:data:`services.agent.openui_lang.MAX_DEPTH`).

Nothing here mutates anything, so the tool needs no confirmation and writes no
audit row. The program goes on the run's sink as one
:class:`~services.agent.frames.Ui` frame with its own view id and the pages it
cites; the model gets a line back.
"""

from __future__ import annotations

import json
import re
import secrets
from functools import cache
from pathlib import Path
from typing import TYPE_CHECKING, Any, NoReturn, TypeGuard

from services.agent import openui_lang, views, web_sources
from services.agent.frames import Ui
from services.agent.prompts import UI_GUIDE_TOOL, wrap_tool_result
from services.agent.tools.base import OpenAlgoToolkit, invalid_argument, strip_code_fence
from services.agent.viz_sink import emit_frame, sink_of
from utils.logging import get_logger

if TYPE_CHECKING:  # pragma: no cover - typing only
    from services.agent.tools import ToolContext

logger = get_logger(__name__)

__all__ = [
    "COMPONENTS_DOC",
    "MAX_MARKUP_CHARS",
    "OpenUiToolkit",
    "check_markup",
    "cited_pages",
    "library",
]

#: Longest markup one call may render. A card, a table and a couple of charts
#: come to a few thousand characters; well past this is a runaway string rather
#: than an answer, and it is about to be stored on the message row and sent
#: down the wire.
MAX_MARKUP_CHARS = 20_000

#: The library's component, action and function names and each component's
#: parameters, written by ``frontend/scripts/generate-openui-prompt.mjs``.
COMPONENTS_DOC = Path(__file__).resolve().parents[3] / "docs" / "prompt" / "openui-components.json"

#: A fetchable URL anywhere in the markup: ``http(s)://``, or a
#: protocol-relative ``//host.tld``. The host half needs a dot so ``50//50``
#: and ``a // b`` are left alone.
_URL = re.compile(r"https?://|//[^\s/]*\.[a-z]", re.IGNORECASE)
_OPEN_URL = re.compile(r"open_?url", re.IGNORECASE)
#: HTML tags, script schemes, data URLs, links and event handlers inside a
#: string. The library draws strings as text, so none would run there; they
#: are refused so that no stored view carries one to a renderer that might.
_MARKUP_IN_STRING = re.compile(
    r"</?(?:script|foreignobject|iframe|object|embed|img|image|use|svg|style|link|meta|a)\b"
    r"|\b(?:xlink:)?href\b|\bsrc\s*="
    r"|\bon(?:load|error|click|dblclick|mouse\w*|pointer\w*|key\w*|focus\w*|blur|begin|end"
    r"|repeat|animation\w*|transition\w*|toggle|input|change|submit|wheel|scroll)\s*="
    r"|\b(?:javascript|vbscript)\s*:|\bdata:[a-z]+/",
    re.IGNORECASE,
)

_TOOL = "render_ui"

_NO_SINK = (
    "This surface cannot render UI, so nothing was drawn. Answer in markdown "
    "instead, and do not tell the operator a card was rendered."
)

_ALLOWED_ACTIONS = frozenset({"Set", "Reset", "Run", "ToAssistant"})

#: The component a view cites web pages with, and how many pages one view cites.
WEB_SOURCES = "WebSources"
MAX_CITED_PAGES = 8

#: The roots of the two libraries a view is drawn with.
COL = "Col"
DASHBOARD = "Dashboard"

#: The most series one TimeSeries draws before its lines cannot be told apart.
MAX_TIME_SERIES = 8


@cache
def _components_doc() -> dict[str, Any]:
    try:
        data = json.loads(COMPONENTS_DOC.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        logger.warning(
            "OpenUI component list %s could not be read (%s); render_ui will refuse every "
            "view until it is regenerated with node frontend/scripts/generate-openui-prompt.mjs",
            COMPONENTS_DOC,
            exc,
        )
        return {}
    return data if isinstance(data, dict) else {}


def library(root: str = COL) -> dict[str, Any]:
    """The root, component names, custom actions and functions, and each component's
    parameters, of the browser library a view rooted at ``root`` is drawn with: the
    dashboard library for ``Dashboard``, the agent library for anything else."""
    data = _components_doc()
    if root == DASHBOARD:
        nested = data.get("dashboard")
        data = nested if isinstance(nested, dict) else {}
    return {
        "root": str(data.get("root") or (DASHBOARD if root == DASHBOARD else COL)),
        "components": [str(name) for name in data.get("components") or []],
        "actions": [str(name) for name in data.get("actions") or []],
        "functions": [str(name) for name in data.get("functions") or []],
        "parameters": dict(data.get("parameters") or {}),
    }


def _refuse(reason: str, fix: str) -> NoReturn:
    invalid_argument("markup", reason, fix)


def check_markup(text: str, pages: web_sources.WebPageLog | None = None) -> openui_lang.Program:
    """Parse a whole program and refuse what a view may not hold.

    Args:
        text: The program.
        pages: The pages this turn's web steps returned or opened, the only
            ones ``WebSources`` may cite; None when the turn has no record.

    Raises:
        RetryAgentRun: Through :func:`invalid_argument`, naming what to fix.
    """
    if _OPEN_URL.search(text):
        _refuse("it opens a page, and a view never does", "Remove the OpenUrl action.")

    known = library()
    program = _parse(text, known)
    if _entry_component(program) == DASHBOARD:
        known = library(DASHBOARD)
        program = _parse(text, known)
    codes = {code for code, _ in program.errors}
    if "too-deep" in codes:
        _refuse(
            f"it nests its parts, or chains names that read the next one, more than "
            f"{openui_lang.MAX_DEPTH} levels deep",
            "Write a flatter view: fewer layers inside each other, and each name read "
            "directly by the component that shows it.",
        )
    if "parse-failed" in codes or not program.statements:
        if _URL.search(text):
            _refuse_url()
        _refuse(
            "it is not an OpenUI Lang program",
            f"Call {UI_GUIDE_TOOL} with topic openui, or topic dashboard for a "
            "root = Dashboard( view, and write the program the way it shows.",
        )
    _check_element_literals(program)
    cited, cited_nodes = _web_citations(program)
    _check_urls(text, program, cited, cited_nodes)
    if "no-root" in codes:
        _refuse(
            "it binds no 'root' to a component, so it would render nothing at all",
            "Begin with a line binding root, such as root = Col([title, chart]).",
        )
    if any(_MARKUP_IN_STRING.search(text) for text in program.strings(cited_nodes)):
        _refuse(
            "a string in it holds HTML, a script, a link or an event handler, and a view "
            "draws strings only as text",
            "Write plain words. Draw shapes with Svg and its own shape components, which "
            "take no link, script or event.",
        )
    _check_cited(cited, pages)
    _check_calls(program, known)
    _check_arguments(program, known["parameters"])
    _check_queries(program)
    if known["root"] == DASHBOARD:
        _check_dashboard(program, known["parameters"])
    if program.unresolved:
        names = ", ".join(sorted(set(program.unresolved))[:6])
        _refuse(
            f"it uses {names} but never defines it, or defines it in a loop",
            "Define every name you use, once, outside any cycle.",
        )
    return program


def _parse(text: str, known: dict[str, Any]) -> openui_lang.Program:
    return openui_lang.parse(
        text,
        components=known["components"],
        root_component=known["root"],
        functions=known["functions"],
        actions=known["actions"],
    )


def _entry_component(program: openui_lang.Program) -> str | None:
    entry = program.statements.get(program.entry) if program.entry else None
    value = entry.value if entry is not None else None
    return value.name if isinstance(value, openui_lang.Call) and not value.at else None


def cited_pages(program: openui_lang.Program) -> list[str]:
    """The addresses a checked program's ``WebSources`` cite, as written, in order, once each."""
    urls, _nodes = _web_citations(program)
    return list(dict.fromkeys(urls))


def _check_element_literals(program: openui_lang.Program) -> None:
    for statement in program.statements.values():
        for node in openui_lang.walk(statement.value):
            if not isinstance(node, openui_lang.Obj):
                continue
            entries = dict(node.entries)
            if "typeName" in entries or _constant(entries.get("type")) == "element":
                _refuse(
                    'it writes a component as an object literal, {type: "element", '
                    "typeName: ...}, which would draw it past the checks a component gets",
                    'Call the component by its name instead, e.g. WebSources([{url: "...", '
                    'title: "..."}]) or Text("...").',
                )


def _refuse_url() -> NoReturn:
    _refuse(
        "it carries a URL outside WebSources, and a rendered card never fetches one",
        "Remove the link or image and state the fact in text. To name a page this turn's "
        "web search returned, cite it in WebSources.",
    )


def _is_text(node: openui_lang.Node | None) -> TypeGuard[openui_lang.Lit]:
    return isinstance(node, openui_lang.Lit) and isinstance(node.value, str)


def _web_citations(program: openui_lang.Program) -> tuple[list[str], frozenset[int]]:
    """The URLs the program's ``WebSources`` cite, and the literals that hold them."""
    urls: list[str] = []
    nodes: set[int] = set()
    for _statement, call in program.calls():
        if call.at or call.name != WEB_SOURCES:
            continue
        pages = call.args[0] if call.args else None
        if not isinstance(pages, openui_lang.Arr) or not pages.items:
            _refuse(
                "its WebSources does not list its pages in the call itself",
                'Write each page in place, e.g. WebSources([{url: "...", title: "..."}]).',
            )
        for page in pages.items:
            entries = dict(page.entries) if isinstance(page, openui_lang.Obj) else {}
            url, title = entries.get("url"), entries.get("title")
            if (
                not _is_text(url)
                or (title is not None and not _is_text(title))
                or set(entries) - {"url", "title"}
            ):
                _refuse(
                    "its WebSources names a page with something other than written-out text",
                    'Write each page out as {url: "...", title: "..."}, the URL exactly as '
                    "the web search returned it.",
                )
            urls.append(url.value)
            nodes.add(id(url))
    if len(urls) > MAX_CITED_PAGES:
        _refuse(
            f"it cites {len(urls)} pages, more than the {MAX_CITED_PAGES} a view may",
            "Cite the pages the figures came from.",
        )
    return urls, frozenset(nodes)


def _check_urls(
    text: str, program: openui_lang.Program, cited: list[str], cited_nodes: frozenset[int]
) -> None:
    rest = text
    for url in cited:
        rest = rest.replace(f'"{url}"', '""').replace(f"'{url}'", "''")
    if _URL.search(rest) or any(_URL.search(value) for value in program.strings(cited_nodes)):
        _refuse_url()


def _check_cited(cited: list[str], pages: web_sources.WebPageLog | None) -> None:
    for url in cited:
        shown = url[:200]
        reason = web_sources.citable(url)
        if reason is not None:
            _refuse(
                f"its WebSources cites {shown!r}, and {reason}",
                "Cite the http or https address exactly as this turn's web search or page "
                "read returned it.",
            )
        if pages is None or not pages.has(url):
            _refuse(
                f"its WebSources cites {shown!r}, which no web search or page read of this "
                "turn returned",
                "Open the page, then cite the address you opened, exactly as written. Or "
                "leave the page out.",
            )


def _check_calls(program: openui_lang.Program, known: dict[str, Any]) -> None:
    unknown: set[str] = set()
    functions = openui_lang.BUILTIN_FUNCTIONS | set(known["functions"]) | {"Action"}
    for _statement, call in program.calls():
        if call.at:
            if call.name in functions:
                continue
            if call.name == "Run":
                _check_run(program, call)
            elif call.name not in _ALLOWED_ACTIONS and call.name not in known["actions"]:
                _refuse(
                    f"@{call.name} is not an action or function a view has",
                    "Use @ToAssistant, @Set, @Reset, @Run, the listed @functions, or "
                    + ", ".join(f"@{name}" for name in known["actions"])
                    + ".",
                )
        elif call.name == "Mutation":
            _refuse("it holds a Mutation, and nothing in a view writes", "Remove the Mutation.")
        elif call.name not in openui_lang.RESERVED_CALLS and call.name not in known["components"]:
            unknown.add(call.name)
    if unknown:
        _refuse(
            f"it uses {', '.join(sorted(unknown)[:6])}, which this chat cannot draw",
            _unknown_fix(unknown, known["root"]),
        )
    if any(code == "inline-reserved" for code, _ in program.errors):
        _refuse(
            "it writes a Query inside another expression",
            "Give each Query its own line, e.g. q = Query(...), and read q in the component.",
        )


def _unknown_fix(unknown: set[str], root: str) -> str:
    other, topic = (COL, "openui") if root == DASHBOARD else (DASHBOARD, "dashboard")
    if unknown <= set(library(other)["components"]):
        return (
            f"Those are parts of the other library: write the view as root = {other}([...]), "
            f"as {UI_GUIDE_TOOL} topic {topic} shows, or use only the components "
            f"{UI_GUIDE_TOOL} lists for root = {root}(."
        )
    return f"Use only the components {UI_GUIDE_TOOL} lists."


def _signature(name: str, parameters: list[dict[str, Any]]) -> str:
    listed = ", ".join(
        parameter["name"] + ("" if parameter.get("required") else "?") for parameter in parameters
    )
    return f"{name}({listed})"


def _check_arguments(program: openui_lang.Program, signatures: dict[str, Any]) -> None:
    for statement, call in program.calls():
        parameters = signatures.get(call.name)
        if call.at or not isinstance(parameters, list):
            continue
        signature = _signature(call.name, parameters)
        where = f"{call.name} in statement {statement}"
        if len(call.args) > len(parameters):
            _refuse(
                f"the {where} takes {len(parameters)} arguments and it passes {len(call.args)}",
                f"Pass them in this order: {signature}.",
            )
        for position, parameter in enumerate(parameters):
            arg = call.args[position] if position < len(call.args) else None
            _check_argument(where, parameter, arg, signature)


def _check_argument(
    where: str, parameter: dict[str, Any], arg: openui_lang.Node | None, signature: str
) -> None:
    name = parameter["name"]
    missing = arg is None or (isinstance(arg, openui_lang.Lit) and arg.value is None)
    if missing:
        if parameter.get("required"):
            _refuse(
                f"the {where} has no {name}, which it needs",
                f"Pass every argument without a ?, in this order: {signature}.",
            )
        return
    words = parameter.get("enum")
    if not isinstance(words, list) or not isinstance(arg, openui_lang.Lit):
        return
    if not isinstance(arg.value, str) or arg.value not in words:
        allowed = ", ".join(f'"{word}"' for word in words)
        _refuse(
            f"the {where} sets {name} to {json.dumps(arg.value)}, which it does not draw",
            f"Write one of {allowed} for {name}.",
        )


def _check_run(program: openui_lang.Program, call: openui_lang.Call) -> None:
    for target in call.args:
        statement = (
            program.statements.get(target.name) if isinstance(target, openui_lang.Ref) else None
        )
        if statement is None or statement.kind != "query":
            _refuse(
                "@Run names something other than a Query, and a view runs nothing else",
                "Pass @Run the name of a Query statement, e.g. @Run(pos).",
            )


def _constant(node: openui_lang.Node | None, default: Any = None) -> Any:
    if node is None:
        return default
    try:
        return openui_lang.constant(node)
    except openui_lang.NotConstant:
        return openui_lang.NotConstant


def _check_queries(program: openui_lang.Program) -> None:
    readable = views.query_names()
    live = views.live_names()
    for statement in program.queries():
        call = statement.value
        assert isinstance(call, openui_lang.Call)
        args = (*call.args, None, None, None, None)
        tool = _constant(args[0])
        where = f"Query {statement.name}"
        if not isinstance(tool, str):
            _refuse(f"{where} names its read with an expression", "Name it with a plain string.")
        if tool not in readable and views.connector_tool(tool) is None:
            component = views.VIEWS.get(tool)
            hint = (
                "Draw that with its market component instead."
                if component is not None
                else f"Read one of: {', '.join(sorted(readable))}, or mcp:<connector>/<tool> "
                "for a connector tool set to Allow."
            )
            _refuse(f"{where} reads {tool!r}, which a view cannot read", hint)
        if args[1] is not None and not isinstance(args[1], openui_lang.Obj):
            _refuse(
                f"{where} passes its arguments as something other than {{...}}",
                'Pass them as an object, e.g. {symbol: "NIFTY", exchange: "NSE_INDEX"}.',
            )
        defaults = _constant(args[2])
        if defaults is openui_lang.NotConstant or not openui_lang.empty_shape(defaults):
            _refuse(
                f"{where} has defaults that hold data, which the card would show as if read",
                "Give the default its result's shape with empty lists and no figures, as "
                "Default values for Query results lists it: {positions: []} for positions, "
                "or {} or [].",
            )
        refresh = _constant(args[3], 0)
        if refresh is None:
            refresh = 0
        if refresh is openui_lang.NotConstant or not isinstance(refresh, (int, float)):
            _refuse(
                f"{where} sets its refresh with an expression", "Use a plain number of seconds."
            )
        if tool in live and refresh != 1:
            _refuse(
                f"{where} reads a live field without refresh 1",
                f"Pass 1 as the fourth argument: Query({tool!r}, {{...}}, {{}}, 1).",
            )
        if tool not in live and refresh and refresh < views.MIN_REFRESH_SECONDS:
            _refuse(
                f"{where} reruns every {refresh} seconds, faster than a server read may",
                f"Use 0, or {views.MIN_REFRESH_SECONDS} or more; for ticking prices read "
                "live_quote or live_ltp with refresh 1.",
            )


#: A label that names a figure only a read may supply: a price, a candle or a
#: figure worked out from them, volume, open interest, a Greek or P&L. The plain
#: words among them name that figure only when they are the whole label.
_MARKET_FIGURE = re.compile(
    r"\b(?:ltp|last (?:traded )?price|price(?!s? to\b)|prices(?! to\b)|ohlc|vwap|candles?"
    r"|open interest|implied volatility|greeks?|p&l|pnl|p/l|mtm|52[- ]?week|gainers?|losers?"
    r"|net change)\b"
    r"|%\s*change|change\s*%"
    r"|^\s*(?:(?:day'?s?|today'?s?|prev(?:ious)?|last|session|traded)\s+)?"
    r"(?:open|high|low|close|volume|oi|delta|gamma|theta|vega|rho|iv)\s*(?:\([^)]*\))?\s*$",
    re.IGNORECASE,
)
#: The parameters of a dashboard component that hold its figures, and those that name them.
_FIGURE_PARAMETERS = frozenset(
    {
        "values",
        "value",
        "previous",
        "target",
        "xs",
        "ys",
        "sizes",
        "before",
        "after",
        "estimates",
        "lows",
        "highs",
        "mins",
        "q1s",
        "medians",
        "q3s",
        "maxes",
    }
)
_LABEL_PARAMETERS = frozenset({"label", "name", "title"})
#: Parts whose title names every figure inside them.
_TITLED_PARTS = frozenset({"Card", "Section"})


def _check_dashboard(program: openui_lang.Program, signatures: dict[str, Any]) -> None:
    _check_dashboard_sources(program)
    for _statement, call in program.calls():
        if call.at:
            continue
        parameters = signatures.get(call.name)
        if not isinstance(parameters, list):
            continue
        args = dict(zip((parameter["name"] for parameter in parameters), call.args, strict=False))
        _check_market_figures(program, call, args, signatures)
        if call.name == "Column" and _constant(args.get("kind")) == "link":
            _refuse(
                "its Column draws links, and a view opens no page",
                'Use kind "text" and name the page in words, or cite it in WebSources.',
            )
        if call.name == "TimeSeries":
            _check_time_series(program, args)


def _check_dashboard_sources(program: openui_lang.Program) -> None:
    root = program.statements[program.entry].value if program.entry else None
    listed = (
        _resolved(program, root.args[0])
        if isinstance(root, openui_lang.Call) and root.args
        else None
    )
    drawn = {
        id(part)
        for item in (listed.items if isinstance(listed, openui_lang.Arr) else ())
        if isinstance(part := _resolved(program, item), openui_lang.Call)
    }
    for _statement, call in program.calls():
        if not call.at and call.name == WEB_SOURCES and id(call) not in drawn:
            _refuse(
                "its WebSources sits inside another part, and a dashboard draws it only "
                "among its own parts",
                "List it last among the dashboard's parts: root = Dashboard([lead, src]) "
                "with src = WebSources([...]).",
            )


def _resolved(program: openui_lang.Program, node: openui_lang.Node) -> openui_lang.Node:
    for _step in range(openui_lang.LITERAL_CHAIN):
        if not isinstance(node, openui_lang.Ref) or node.name not in program.statements:
            break
        node = program.statements[node.name].value
    return node


def _literal(program: openui_lang.Program, node: openui_lang.Node | None) -> Any:
    if node is None:
        return None
    try:
        return openui_lang.constant(node, program.statements)
    except openui_lang.NotConstant:
        return None


def _holds_numbers(value: Any) -> bool:
    if isinstance(value, bool):
        return False
    if isinstance(value, (int, float)):
        return True
    if isinstance(value, (list, tuple)):
        return any(_holds_numbers(item) for item in value)
    return False


def _typed_figures(
    program: openui_lang.Program, call: openui_lang.Call, signatures: dict[str, Any]
) -> bool:
    parameters = signatures.get(call.name)
    if not isinstance(parameters, list):
        return False
    return any(
        parameter["name"] in _FIGURE_PARAMETERS and _holds_numbers(_literal(program, arg))
        for parameter, arg in zip(parameters, call.args, strict=False)
    )


def _parts_hold_typed_figures(
    program: openui_lang.Program, call: openui_lang.Call, signatures: dict[str, Any]
) -> bool:
    seen: set[str] = set()
    pending: list[openui_lang.Node] = list(call.args[1:])
    while pending:
        for node in openui_lang.walk(pending.pop()):
            if isinstance(node, openui_lang.Call) and not node.at:
                if node.name == "Query":
                    continue
                if _typed_figures(program, node, signatures):
                    return True
            elif isinstance(node, openui_lang.Ref) and node.name not in seen:
                statement = program.statements.get(node.name)
                if statement is not None and statement.kind == "value":
                    seen.add(node.name)
                    pending.append(statement.value)
    return False


def _check_market_figures(
    program: openui_lang.Program,
    call: openui_lang.Call,
    args: dict[str, openui_lang.Node],
    signatures: dict[str, Any],
) -> None:
    for parameter in _LABEL_PARAMETERS & args.keys():
        label = _literal(program, args[parameter])
        if not isinstance(label, str) or not _MARKET_FIGURE.search(label):
            continue
        typed = (
            _parts_hold_typed_figures(program, call, signatures)
            if call.name in _TITLED_PARTS
            else _typed_figures(program, call, signatures)
        )
        if typed:
            _refuse(
                f"its {call.name} {label[:60]!r} holds typed figures, and a price, a candle or "
                "anything worked out from them, volume, open interest, a Greek or P&L is "
                "never typed",
                'Read it with a Query and pass what it read, e.g. q = Query("multi_quotes", '
                '{symbols: [...]}, {results: []}) and Column("LTP", q.results.ltp); or draw '
                "it with a market component in a root = Col( view.",
            )


def _series_values(program: openui_lang.Program, node: openui_lang.Node | None) -> list[Any]:
    listed = _resolved(program, node) if node is not None else None
    if not isinstance(listed, openui_lang.Arr):
        return []
    values = []
    for item in listed.items:
        series = _resolved(program, item)
        if isinstance(series, openui_lang.Call) and series.name == "Series" and series.args[1:]:
            values.append(_literal(program, series.args[1]))
        else:
            values.append(None)
    return values


def _shares(values: Any) -> list[float] | None:
    if not isinstance(values, list) or not values:
        return None
    if not all(
        isinstance(value, (int, float)) and not isinstance(value, bool) and 0 <= value <= 100
        for value in values
    ):
        return None
    return [float(value) for value in values]


def _whole(total: float) -> bool:
    return abs(total - 100) <= 1


_PERIOD = re.compile(
    r"\d|\b(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec|mon|tue|wed|thu|fri|sat"
    r"|sun|q[1-4]|h[12]|fy|ytd|mtd|today|yesterday|week|month|quarter|year)\b",
    re.IGNORECASE,
)


def _names_periods(labels: Any) -> bool:
    if not isinstance(labels, list):
        return True
    return any(isinstance(label, str) and _PERIOD.search(label) for label in labels)


def _check_time_series(program: openui_lang.Program, args: dict[str, openui_lang.Node]) -> None:
    listed = _resolved(program, args["series"]) if "series" in args else None
    count = len(listed.items) if isinstance(listed, openui_lang.Arr) else 0
    if count > MAX_TIME_SERIES:
        _refuse(
            f"its TimeSeries draws {count} series, more than the {MAX_TIME_SERIES} one chart "
            "can tell apart",
            "Many series of one measure -> SmallMultiples(labels, series), one small chart "
            f"each; or keep the {MAX_TIME_SERIES} that matter.",
        )
    kind = _literal(program, args.get("type")) or "line"
    if kind == "bar" or _literal(program, args.get("stacked")):
        return
    shares = [_shares(values) for values in _series_values(program, args.get("series"))]
    if not shares or any(share is None for share in shares):
        return
    columns = [share for share in shares if share is not None]
    if len(columns) == 1:
        (only,) = columns
        if (
            len(only) > 1
            and _literal(program, args.get("format")) == "percent"
            and _whole(sum(only))
            and not _names_periods(_literal(program, args.get("labels")))
        ):
            _refuse(
                "its TimeSeries draws the parts of a whole, adding up to 100 percent, as a line",
                "Part of a whole -> Donut when the total is the headline, SegmentedBar for a "
                'compact strip: Donut(labels, values, "percent").',
            )
        return
    if (
        _literal(program, args.get("format")) == "percent"
        and len({len(column) for column in columns}) == 1
        and all(_whole(sum(point)) for point in zip(*columns, strict=True))
    ):
        _refuse(
            "its TimeSeries draws shares that add up to 100 percent at every point as "
            "separate lines",
            'Share over time -> a TimeSeries stacked "percent": '
            'TimeSeries(labels, series, "area", "percent", "percent").',
        )


class OpenUiToolkit(OpenAlgoToolkit):
    """Render a view in the conversation."""

    def __init__(self, context: ToolContext) -> None:
        """Register the rendering tool.

        Args:
            context: The run's tool context. Its ``extras`` carry the sink the
                surface created for this run.
        """
        self._sink = sink_of(context)
        super().__init__(context, name="openui", tools=[self.render_ui])

    def render_ui(self, markup: str) -> str:
        """Render a view: cards, tables, charts and live market components.

        Bind what OpenAlgo or a connector set to Allow can read with Query;
        market components fetch their own prices. Never type a price, a
        candle or anything worked out from them, volume, open interest, a
        Greek, P&L or an account figure. Literal numbers, such as a
        shareholding from the web, come from a page this turn's web steps
        returned, cited in WebSources, or from the operator or your own
        working, labelled as typed. Read its guide first.

        Several calls draw several views, in order. Ordinary answers stay markdown.

        Args:
            markup: The whole OpenUI Lang program, starting with
                ``root = Dashboard([...])`` or ``root = Col([...])``. Query
                defaults hold no figures. Send it alone, unfenced.

        Returns:
            One line confirming what was rendered.
        """
        if not isinstance(markup, str) or not markup.strip():
            invalid_argument(
                "markup",
                "it is empty",
                "Send the whole OpenUI Lang program, starting with root = Dashboard([...]) or "
                "root = Col([...]).",
            )

        text = strip_code_fence(markup)
        if not text:
            invalid_argument(
                "markup",
                "it holds nothing but a code fence",
                "Send the program itself, unfenced.",
            )

        if len(text) > MAX_MARKUP_CHARS:
            invalid_argument(
                "markup",
                f"it is {len(text)} characters, more than the {MAX_MARKUP_CHARS} one "
                "rendering may carry",
                "Render fewer rows or fewer series, or answer in markdown instead.",
            )

        program = check_markup(text, web_sources.log_of(self.context))
        frame = Ui(delta=text, view=secrets.token_hex(6), pages=tuple(cited_pages(program)))

        drawn = emit_frame(self._sink, tool=_TOOL, frame=frame)
        if not drawn:
            return wrap_tool_result(_TOOL, _NO_SINK)

        logger.debug("Agent rendered %d characters of OpenUI markup", len(text))
        unused = (
            f" {', '.join(program.orphans[:6])} were defined but not reachable from root, so "
            "they are not shown."
            if program.orphans
            else ""
        )
        return wrap_tool_result(
            _TOOL,
            "Rendered the view in the conversation. The operator can see it, so "
            "describe what it shows rather than repeating its contents, and do "
            "not restate its numbers as a markdown table underneath it." + unused,
        )
