"""The check a backtest strategy passes before any of it runs.

A strategy is the imports ``import openalgo.backtest as bt``, ``from openalgo
import ta`` and ``import math``, module constants, and exactly one class that
subclasses ``bt.Strategy``.

One walk visits every node of the syntax tree, every field of each, and
refuses any node type not on :data:`ALLOWED_NODES`: a type annotation, a type
parameter, ``with``, ``match``, ``async``, ``yield`` and ``:=`` among them, and
any node type a later Python adds. On each node it allows, it applies the name
and attribute rules: on ``bt`` only the strategy-authoring names
(:data:`BT_NAMES`), on ``bt.size`` its sizers, on ``ta`` its public indicator
functions, on ``math`` its public names, on ``self`` the strategy API, its
settings and what the class sets itself, and on any other value the attributes
of :data:`VALUE_ATTRIBUTES`. No name or attribute starts with an underscore, no
builtin outside :data:`BUILTINS` is named, ``.format`` and ``.format_map`` are
never called, since their format strings reach attributes, and only attributes
of ``self`` are set. Code nested past :data:`MAX_DEPTH` and whole numbers past
:data:`MAX_INT_BITS` bits are refused before anything recurses over them. The
shape of the module and the class is checked after the walk.

SECURITY: the strategy runs without the trader's approval, so this check and
the child process it runs in (:mod:`services.agent.backtest.runner`, on
:mod:`services.agent.routine_code`) are together the boundary. A way past the
allowlists would run with the OpenAlgo user's file access in a process with no
secret in its environment: the known open risk, the one Code routines document.
Annotations are refused because Python 3.12 and 3.13 run them as the module
and class bodies run. The check reads the code's syntax tree and never runs it.
"""

from __future__ import annotations

import ast
import builtins
import math
import re
import sys
from dataclasses import dataclass, field

from services.agent import reordering
from utils.lazy import LazyInit

CODE_CHARS = 20_000
MAX_PROBLEMS = 4

IMPORTS = (
    "import openalgo.backtest as bt",
    "from openalgo import ta",
    "import math",
)
MODULES = frozenset({"bt", "ta", "math"})

#: What a strategy may name on ``bt``: units, sizers, parameters and clock
#: conditions. Never what loads data, reads files, runs, reports or goes live.
BT_NAMES = frozenset(
    {
        "size",
        "points",
        "pct",
        "rupees",
        "ticks",
        "atr",
        "trail",
        "trail_points",
        "trail_pct",
        "trail_atr",
        "breakeven",
        "lock",
        "param",
        "time_between",
        "weekday",
    }
)
SIZE_NAMES = frozenset({"qty", "lots", "value", "percent", "fixed_risk", "atr_risk", "caps"})
MATH_NAMES = frozenset(name for name in dir(math) if not name.startswith("_"))
#: Where the functions of ``openalgo.ta`` are defined.
INDICATOR_MODULES = ("openalgo.indicators",)

BUILTINS = frozenset(
    {
        "abs",
        "all",
        "any",
        "bool",
        "dict",
        "divmod",
        "enumerate",
        "filter",
        "float",
        "frozenset",
        "int",
        "isinstance",
        "iter",
        "len",
        "list",
        "map",
        "max",
        "min",
        "next",
        "pow",
        "print",
        "range",
        "reversed",
        "round",
        "set",
        "slice",
        "sorted",
        "str",
        "sum",
        "tuple",
        "zip",
        "ArithmeticError",
        "Exception",
        "IndexError",
        "KeyError",
        "LookupError",
        "TypeError",
        "ValueError",
        "ZeroDivisionError",
    }
)
EVERY_BUILTIN = frozenset(dir(builtins))

HOOKS = frozenset(
    {"init", "on_bar", "on_fill", "on_order", "on_position", "on_risk_event", "on_stop"}
)
#: What ``self`` offers a strategy: orders, data, indicators, state and timers.
STRATEGY_API = frozenset(
    {
        "I",
        "at",
        "buy",
        "cancel",
        "cancel_all",
        "cash",
        "close",
        "cover_when",
        "data",
        "entry_when",
        "equity",
        "every",
        "exit",
        "exit_when",
        "high",
        "history",
        "instrument",
        "low",
        "now",
        "open",
        "orders",
        "pair_long",
        "pair_short",
        "position",
        "positions",
        "rebalance",
        "reduce",
        "sell",
        "short_when",
        "state",
        "target",
        "volume",
    }
)
#: Names the engine reads from the class, which a strategy never defines.
ENGINE_NAMES = frozenset({"parameters", "parameter_ranges", "traded_symbols", "wants_events"})
SETTINGS = frozenset(
    {
        "symbol",
        "exchange",
        "interval",
        "product",
        "leverage",
        "size",
        "reinvest",
        "size_caps",
        "pyramiding",
        "max_adds",
        "max_position",
        "min_spacing",
        "max_risk",
        "allow_averaging_down",
        "max_hold",
        "max_daily_loss",
        "entry_from",
        "entry_until",
        "square_off",
        "drawdown_halt",
        "cooldown",
        "max_trades_per_day",
        "daily_profit_target",
        "max_order_value",
    }
)
SEVERAL_SYMBOLS = frozenset({"symbols", "universe", "underlying", "expiry"})
EXCHANGES = frozenset({"NSE", "BSE"})
INTERVAL = re.compile(r"\A(?:[1-9]\d?m|[1-9]h|D)\Z")

#: What a strategy may read on a value that is not ``bt``, ``ta``, ``math`` or
#: ``self``: a bar, a position, an order, an indicator view, a time, a number,
#: text, a list or dict, and the arithmetic of a numpy or pandas value. Nothing
#: here writes, reads a file, evaluates text or reaches a frame.
VALUE_ATTRIBUTES = frozenset(
    {
        "symbol",
        "ts_open",
        "ts_close",
        "open",
        "high",
        "low",
        "close",
        "volume",
        "time",
        "close_time",
        "qty",
        "avg_price",
        "adds",
        "unrealized",
        "realized",
        "tranches",
        "is_long",
        "is_short",
        "is_flat",
        "id",
        "number",
        "status",
        "filled_qty",
        "reject_code",
        "cancel",
        "crossed_above",
        "crossed_below",
        "shift",
        "rolling_max",
        "rolling_min",
        "values",
        "label",
        "lot_size",
        "tick_size",
        "year",
        "month",
        "day",
        "hour",
        "minute",
        "second",
        "microsecond",
        "date",
        "weekday",
        "isoweekday",
        "strftime",
        "isoformat",
        "timestamp",
        "days",
        "seconds",
        "total_seconds",
        "is_integer",
        "get",
        "items",
        "keys",
        "update",
        "setdefault",
        "pop",
        "append",
        "extend",
        "insert",
        "remove",
        "clear",
        "copy",
        "count",
        "index",
        "sort",
        "reverse",
        "add",
        "discard",
        "union",
        "intersection",
        "difference",
        "lower",
        "upper",
        "strip",
        "split",
        "join",
        "replace",
        "startswith",
        "endswith",
        "mean",
        "median",
        "std",
        "var",
        "min",
        "max",
        "sum",
        "prod",
        "quantile",
        "cumsum",
        "cummax",
        "cummin",
        "diff",
        "pct_change",
        "abs",
        "round",
        "clip",
        "tolist",
        "item",
        "iloc",
        "iat",
        "loc",
        "head",
        "tail",
        "rolling",
        "ewm",
        "dropna",
        "fillna",
        "isna",
        "notna",
        "any",
        "all",
        "argmax",
        "argmin",
        "idxmax",
        "idxmin",
        "shape",
        "size",
        "empty",
        "to_numpy",
    }
)
FORMAT_CALLS = frozenset({"format", "format_map"})
MAX_DEPTH = 64
MAX_INT_BITS = 64
CONSTANT_TYPES = (str, int, float, complex, bool, type(None), type(Ellipsis))

#: Every node type a strategy may hold. Any other is refused wherever it
#: stands, a node type a later Python adds among them.
ALLOWED_NODES: frozenset[type[ast.AST]] = frozenset(
    {
        ast.Module,
        ast.FunctionDef,
        ast.ClassDef,
        ast.Return,
        ast.Delete,
        ast.Assign,
        ast.AugAssign,
        ast.For,
        ast.While,
        ast.If,
        ast.Raise,
        ast.Try,
        ast.Assert,
        ast.Import,
        ast.ImportFrom,
        ast.Expr,
        ast.Pass,
        ast.Break,
        ast.Continue,
        ast.BoolOp,
        ast.BinOp,
        ast.UnaryOp,
        ast.Lambda,
        ast.IfExp,
        ast.Dict,
        ast.Set,
        ast.ListComp,
        ast.SetComp,
        ast.DictComp,
        ast.GeneratorExp,
        ast.Compare,
        ast.Call,
        ast.FormattedValue,
        ast.JoinedStr,
        ast.Constant,
        ast.Attribute,
        ast.Subscript,
        ast.Starred,
        ast.Name,
        ast.List,
        ast.Tuple,
        ast.Slice,
        ast.Load,
        ast.Store,
        ast.Del,
        ast.And,
        ast.Or,
        ast.Add,
        ast.Sub,
        ast.Mult,
        ast.Div,
        ast.Mod,
        ast.Pow,
        ast.LShift,
        ast.RShift,
        ast.BitOr,
        ast.BitXor,
        ast.BitAnd,
        ast.FloorDiv,
        ast.Invert,
        ast.Not,
        ast.UAdd,
        ast.USub,
        ast.Eq,
        ast.NotEq,
        ast.Lt,
        ast.LtE,
        ast.Gt,
        ast.GtE,
        ast.Is,
        ast.IsNot,
        ast.In,
        ast.NotIn,
        ast.comprehension,
        ast.ExceptHandler,
        ast.arguments,
        ast.arg,
        ast.keyword,
        ast.alias,
    }
)
ANNOTATIONS = (
    "type annotations are not allowed in a strategy: write `period = 10` and "
    "`def on_bar(self, bar):`, without `: int` or `-> float`"
)
TYPE_PARAMETERS = "type parameters such as `def f[T]()` are not allowed in a strategy"
TOO_DEEP = (
    "The strategy nests too deeply to check; split long expressions and deep "
    "blocks into simpler lines and send the whole strategy again."
)
#: Why a node type off :data:`ALLOWED_NODES` is refused, where a reason helps the model.
REFUSED_NODES: dict[type[ast.AST], str] = {
    ast.AnnAssign: ANNOTATIONS,
    ast.TypeAlias: TYPE_PARAMETERS,
    ast.Global: "`global` is not allowed in a strategy: keep state on self, set in init",
    ast.Nonlocal: "`nonlocal` is not allowed in a strategy: keep state on self, set in init",
    ast.With: "`with` is not allowed in a strategy",
    ast.AsyncWith: "`async` code is not allowed in a strategy",
    ast.AsyncFor: "`async` code is not allowed in a strategy",
    ast.AsyncFunctionDef: "`async` code is not allowed in a strategy: write a plain def",
    ast.Await: "`async` code is not allowed in a strategy",
    ast.Yield: "`yield` is not allowed in a strategy: return a value instead",
    ast.YieldFrom: "`yield` is not allowed in a strategy: return a value instead",
    ast.Match: "`match` is not allowed in a strategy: use if and elif",
    ast.TryStar: "`except*` is not allowed in a strategy: use `except`",
    ast.NamedExpr: "`:=` is not allowed in a strategy: assign on a line of its own",
    ast.MatMult: "`@` is not allowed in a strategy",
}


def indicator_names(ta: object) -> frozenset[str]:
    """The names a strategy may call on ``ta``: its public functions that OpenAlgo defines.

    A callable another library lends the module, such as a function it imports
    from ``os``, is not one of them, whatever its name.
    """
    names = set()
    for name in dir(ta):
        value = getattr(ta, name, None)
        if (
            not name.startswith("_")
            and callable(value)
            and not isinstance(value, type)
            and str(getattr(value, "__module__", "") or "").startswith(INDICATOR_MODULES)
        ):
            names.add(name)
    return frozenset(names)


def _openalgo_indicator_names() -> frozenset[str]:
    from openalgo import ta

    return indicator_names(ta)


_INDICATORS: LazyInit[frozenset[str]] = LazyInit(
    _openalgo_indicator_names, "backtest-indicator-names"
)


def inherited_names(strategy: type) -> frozenset[str]:
    """The names ``strategy`` and a new instance of it already hold that a strategy may not reuse.

    Its hooks, settings and API are a strategy's to define or read; every other
    name it holds, such as the engine's ``state`` dict, is not, because a class
    that set its own would read the engine's value wherever the store did not run.
    """
    held = set(dir(strategy)) | set(vars(strategy()))
    return frozenset(held - HOOKS - SETTINGS - STRATEGY_API - ENGINE_NAMES)


def _strategy_inherited_names() -> frozenset[str]:
    import openalgo.backtest as bt

    return inherited_names(bt.Strategy)


_INHERITED: LazyInit[frozenset[str]] = LazyInit(
    _strategy_inherited_names, "backtest-inherited-names"
)

#: The pandas window calls a strategy may make: the keywords each takes, and
#: how many arguments it takes by position. Every other parameter is refused,
#: ``win_type`` above all, which pandas looks up by name on another module.
#: A keyword spread from a dict meets the same list as a written one.
WINDOW_CALLS: dict[str, tuple[frozenset[str], int]] = {
    "rolling": (frozenset({"window", "min_periods", "center"}), 3),
    "ewm": (
        frozenset({"com", "span", "halflife", "alpha", "min_periods", "adjust", "ignore_na"}),
        1,
    ),
}

#: Keywords refused on every call, written or spread. pandas 2.3 imports what
#: they name outside the child's importer: ``engine="numba"`` and
#: ``method="table"`` import numba, ``win_type`` looks a function up on
#: scipy.signal.windows.
LOOKUP_KEYWORDS = frozenset({"engine", "engine_kwargs", "method", "win_type"})

#: Arguments a window's aggregation takes by position. pandas 2.3 takes
#: ``engine`` by position right after ``numeric_only`` (``mean``, ``sum``) or
#: after ``ddof`` and ``numeric_only`` (``std``, ``var``).
WINDOW_AGGREGATION_POSITIONAL = 1


@dataclass(frozen=True)
class Checked:
    """What the check found.

    Attributes:
        problem: Why the strategy cannot run, line by line, written for the
            model to fix; empty when it passed.
        class_name: The strategy class.
        symbol: Its ``symbol``.
        exchange: Its ``exchange``, NSE when it sets none.
        interval: Its ``interval``.
    """

    problem: str = ""
    class_name: str = ""
    symbol: str = ""
    exchange: str = "NSE"
    interval: str = ""


def check_strategy(code: object) -> Checked:
    """Check a strategy without running it.

    Args:
        code: The strategy's source, as the model sent it.

    Returns:
        The class's name, symbol, exchange and interval, or the problems that
        stop it from running.
    """
    if not isinstance(code, str) or not code.strip():
        return Checked(problem="Send the strategy's Python source as text.")
    if len(code) > CODE_CHARS:
        return Checked(
            problem=f"The strategy is {len(code):,} characters; keep it under {CODE_CHARS:,} characters."
        )
    reordered = reordering.first_reordering(code)
    if reordered:
        return Checked(
            problem=f"The strategy holds a character that reorders text ({reordered}); remove it."
        )
    try:
        tree = ast.parse(code, filename="strategy.py")
    except SyntaxError as exc:
        return Checked(
            problem=f"Line {exc.lineno}: {exc.msg}. Fix the syntax and send the whole strategy again."
        )
    except (RecursionError, MemoryError):
        return Checked(problem=TOO_DEEP)
    try:
        return _Strategy(tree).checked()
    except RecursionError:
        return Checked(problem=TOO_DEEP)


def refused_in(tree: ast.AST) -> list[str]:
    """What the walk over every node of ``tree`` refuses, outside any strategy class.

    :func:`check_strategy` runs the same walk first, with the strategy class's
    own names known.
    """
    problems = _Problems()
    _Walk(tree, None, problems).run()
    return problems.lines()


@dataclass
class _Problems:
    found: dict[tuple[float, str], None] = field(default_factory=dict)

    def add(self, line: int | None, message: str) -> None:
        text = f"Line {line}: {message}." if line else f"{message}."
        self.found.setdefault((line or math.inf, text), None)

    def lines(self) -> list[str]:
        return [text for _line, text in sorted(self.found)][:MAX_PROBLEMS]

    def text(self) -> str:
        lines = self.lines()
        if not lines:
            return ""
        return "\n".join(
            [
                "The strategy was not run:",
                *lines,
                "Fix these and call run_backtest again with the whole strategy.",
            ]
        )


def _line(node: ast.AST | None) -> int | None:
    return getattr(node, "lineno", None)


def _keyword_names(node: ast.Call) -> list[str]:
    """The keywords a call passes: those written, and the string keys of a dict
    written in place after ``**``. Any other ``**`` is refused on its own."""
    names: list[str] = []
    for keyword in node.keywords:
        if keyword.arg is not None:
            names.append(keyword.arg)
        elif isinstance(keyword.value, ast.Dict):
            names.extend(
                key.value
                for key in keyword.value.keys
                if isinstance(key, ast.Constant) and isinstance(key.value, str)
            )
    return names


def _by_position(node: ast.Call) -> int:
    """How many arguments a call passes by position; a ``*`` spread counts past any limit."""
    if any(isinstance(argument, ast.Starred) for argument in node.args):
        return sys.maxsize
    return len(node.args)


def _window_name(node: ast.Call) -> str | None:
    """``rolling`` for ``s.rolling(5)``: the window call ``node`` makes, if it makes one."""
    func = node.func
    return func.attr if isinstance(func, ast.Attribute) and func.attr in WINDOW_CALLS else None


def _window_of(node: ast.Call) -> ast.Call | None:
    """The window call ``node`` aggregates in place: ``s.rolling(5)`` in ``s.rolling(5).mean()``."""
    func = node.func
    if (
        isinstance(func, ast.Attribute)
        and isinstance(func.value, ast.Call)
        and _window_name(func.value) is not None
    ):
        return func.value
    return None


def _source(node: ast.AST) -> str:
    try:
        text = ast.unparse(node)
    except (ValueError, RecursionError):
        return "this line"
    return text if len(text) <= 60 else f"{text[:57]}..."


class _Walk:
    """Every node of the tree, every field of each: its type against
    :data:`ALLOWED_NODES`, then the name and attribute rules for it."""

    def __init__(self, tree: ast.AST, strategy: ast.ClassDef | None, problems: _Problems) -> None:
        self.tree = tree
        self.strategy = strategy
        self.problems = problems
        self.class_name = strategy.name if strategy is not None else None
        self.own = _own_names(strategy) if strategy is not None else frozenset()
        self.selves = _method_selves(strategy) if strategy is not None else frozenset()
        self.bases = frozenset(map(id, strategy.bases)) if strategy is not None else frozenset()
        self.aggregated = frozenset(
            id(window)
            for node in ast.walk(tree)
            if isinstance(node, ast.Call) and (window := _window_of(node)) is not None
        )

    def run(self) -> bool:
        """Walk the tree; False when it nests past :data:`MAX_DEPTH`, the rest unwalked."""
        waiting: list[tuple[ast.AST, ast.AST | None, int, int | None]] = [
            (self.tree, None, 0, None)
        ]
        while waiting:
            node, parent, depth, line = waiting.pop()
            line = _line(node) or line
            if depth > MAX_DEPTH:
                self.problems.add(
                    line,
                    f"the code nests more than {MAX_DEPTH} levels deep; split it into simpler lines",
                )
                return False
            self._node(node, parent, line)
            children = list(ast.iter_child_nodes(node))
            waiting.extend((child, node, depth + 1, line) for child in reversed(children))
        return True

    def _node(self, node: ast.AST, parent: ast.AST | None, line: int | None) -> None:
        kind = type(node)
        if kind not in ALLOWED_NODES:
            self.problems.add(
                line,
                REFUSED_NODES.get(kind) or f"`{kind.__name__}` is not allowed in a strategy",
            )
        elif isinstance(node, ast.Name):
            self._name(node, parent, line)
        elif isinstance(node, ast.Attribute):
            self._attribute(node, parent, line)
        elif isinstance(node, ast.arg):
            self._argument(node, line)
        elif isinstance(node, ast.FunctionDef):
            self._function(node, line)
        elif isinstance(node, ast.ClassDef):
            self._class(node, line)
        elif isinstance(node, ast.Constant):
            self._constant(node, line)
        elif isinstance(node, ast.keyword):
            self._keyword(node, line)
        elif isinstance(node, ast.Call):
            self._call(node, line)
        elif isinstance(node, ast.ExceptHandler) and node.name:
            self._bound(line, node.name)
        elif isinstance(node, ast.Import | ast.ImportFrom) and parent is not self.tree:
            self.problems.add(
                line,
                f"`{_source(node)}` is not allowed; imports go at the top: " + ", ".join(IMPORTS),
            )

    def _keyword(self, node: ast.keyword, line: int | None) -> None:
        if node.arg is None:
            self._spread(node.value, line)
        elif node.arg.startswith("_"):
            self.problems.add(line, _name_problem(node.arg))

    def _spread(self, value: ast.expr, line: int | None) -> None:
        if not isinstance(value, ast.Dict) or not all(
            isinstance(key, ast.Constant)
            and isinstance(key.value, str)
            and key.value.isidentifier()
            and not key.value.startswith("_")
            for key in value.keys
        ):
            self.problems.add(
                line,
                "`**` takes only a dict written in place whose keys are plain names, "
                'such as `**{"window": 5}`',
            )

    def _call(self, node: ast.Call, line: int | None) -> None:
        passed = _keyword_names(node)
        for name in sorted(set(passed) & LOOKUP_KEYWORDS):
            self.problems.add(
                line,
                f"`{name}` is not allowed in a strategy: pandas imports what it names",
            )
        self._window_call(node, passed, line)
        self._window_aggregation(node, line)

    def _window_call(self, node: ast.Call, passed: list[str], line: int | None) -> None:
        name = _window_name(node)
        if name is None:
            return
        keywords, positional = WINDOW_CALLS[name]
        refused = sorted(
            {keyword for keyword in passed if keyword not in keywords} - LOOKUP_KEYWORDS
        )
        if _by_position(node) > positional:
            refused.append(f"more than {positional} argument(s) by position")
        if refused:
            self.problems.add(
                line,
                f"`{name}` here takes only {_listed(keywords)}; not {', '.join(refused)}",
            )
        if id(node) not in self.aggregated:
            self.problems.add(
                line,
                f"aggregate `.{name}(...)` in place, such as `.{name}(5).mean()`; "
                "its window cannot be stored or passed",
            )

    def _window_aggregation(self, node: ast.Call, line: int | None) -> None:
        window = _window_of(node)
        if window is not None and _by_position(node) > WINDOW_AGGREGATION_POSITIONAL:
            self.problems.add(
                line,
                f"an aggregation of `.{_window_name(window)}(...)` takes at most "
                f"{WINDOW_AGGREGATION_POSITIONAL} argument by position; name the rest",
            )

    def _function(self, node: ast.FunctionDef, line: int | None) -> None:
        if node.decorator_list:
            self.problems.add(line, "a decorator is not allowed")
        if node.returns is not None:
            self.problems.add(line, ANNOTATIONS)
        if node.type_params:
            self.problems.add(line, TYPE_PARAMETERS)
        self._bound(line, node.name)

    def _class(self, node: ast.ClassDef, line: int | None) -> None:
        if node is not self.strategy:
            self.problems.add(line, "the code may hold only one class, the strategy")
        if node.decorator_list:
            self.problems.add(line, "a decorator is not allowed on the class")
        if node.type_params:
            self.problems.add(line, TYPE_PARAMETERS)

    def _argument(self, node: ast.arg, line: int | None) -> None:
        if node.annotation is not None:
            self.problems.add(line, ANNOTATIONS)
        if id(node) not in self.selves:
            self._bound(line, node.arg)

    def _constant(self, node: ast.Constant, line: int | None) -> None:
        value = node.value
        if not isinstance(value, CONSTANT_TYPES):
            self.problems.add(line, f"a {type(value).__name__} value is not allowed in a strategy")
        elif isinstance(value, int) and value.bit_length() > MAX_INT_BITS:
            self.problems.add(
                line,
                f"a number is too large for a strategy; keep whole numbers under 2**{MAX_INT_BITS}",
            )

    def _bound(self, line: int | None, name: str) -> None:
        if name == "self":
            self.problems.add(
                line, "`self` is only the first parameter of a method; never rebind it"
            )
        elif name == self.class_name:
            self.problems.add(line, f"`{name}` names the strategy class; pick another name")
        elif not _plain_name(name):
            self.problems.add(line, _name_problem(name))

    def _name(self, node: ast.Name, parent: ast.AST | None, line: int | None) -> None:
        name = node.id
        if not isinstance(node.ctx, ast.Load):
            self._bound(line, name)
        elif name in MODULES:
            if not (isinstance(parent, ast.Attribute) and parent.value is node):
                self.problems.add(line, f"`{name}` is used only as `{name}.<name>`, never alone")
        elif name == self.class_name:
            self.problems.add(
                line, f"`{name}` is the strategy class; reach its methods through self"
            )
        elif name.startswith("_") or (name in EVERY_BUILTIN and name not in BUILTINS):
            self.problems.add(line, _name_problem(name))

    def _attribute(self, node: ast.Attribute, parent: ast.AST | None, line: int | None) -> None:
        name = node.attr
        base = node.value
        on_self = isinstance(base, ast.Name) and base.id == "self"
        if name.startswith("_"):
            self.problems.add(line, _name_problem(name))
        elif name in FORMAT_CALLS:
            self.problems.add(
                line,
                f"`.{name}` is not allowed in a strategy (its format string reaches attributes); "
                "use an f-string or % instead",
            )
        elif not isinstance(node.ctx, ast.Load) and not on_self:
            self.problems.add(
                line,
                f"`{_source(node)}` cannot be set: a strategy sets attributes on self only, "
                f"such as `self.{name}`",
            )
        elif isinstance(base, ast.Name) and base.id in MODULES:
            self._module_attribute(node, parent, line, base.id)
        elif _is_size(base):
            if name not in SIZE_NAMES:
                self.problems.add(
                    line, f"`bt.size.{name}` is not a sizer; use one of " + _listed(SIZE_NAMES)
                )
        elif on_self:
            self._self_attribute(node, line)
        elif name in WINDOW_CALLS and not (isinstance(parent, ast.Call) and parent.func is node):
            self.problems.add(
                line,
                f"call `.{name}(...)` where it is written, such as `.{name}(5).mean()`; "
                "it cannot be stored or passed",
            )
        elif name not in VALUE_ATTRIBUTES:
            self.problems.add(
                line,
                f"`.{name}` is not on the list of attributes a strategy may read; "
                "compute it another way with the strategy API, ta and plain Python",
            )

    def _module_attribute(
        self, node: ast.Attribute, parent: ast.AST | None, line: int | None, module: str
    ) -> None:
        name = node.attr
        if module == "bt" and name == "Strategy":
            if id(node) not in self.bases:
                self.problems.add(line, "`bt.Strategy` is only the class's base")
        elif module == "bt" and name == "size":
            if not (isinstance(parent, ast.Attribute) and parent.value is node):
                self.problems.add(
                    line,
                    "`bt.size` is used only as `bt.size.<sizer>`, such as `bt.size.percent(95)`",
                )
        elif module == "bt" and name not in BT_NAMES:
            self.problems.add(
                line,
                f"`bt.{name}` is not available in a strategy; on bt use only " + _listed(BT_NAMES),
            )
        elif module == "ta" and name not in _INDICATORS.get():
            self.problems.add(
                line,
                f"`ta.{name}` is not an indicator function of openalgo.ta; call indicator_help to find the right name",
            )
        elif module == "math" and name not in MATH_NAMES:
            self.problems.add(line, f"`math.{name}` is not in the math module")

    def _self_attribute(self, node: ast.Attribute, line: int | None) -> None:
        name = node.attr
        if not isinstance(node.ctx, ast.Load) and (
            name in STRATEGY_API or name in SETTINGS or name in ENGINE_NAMES
        ):
            self.problems.add(
                line,
                f"`self.{name}` is part of the strategy API; store your value under another name",
            )
        elif not isinstance(node.ctx, ast.Load) and name in _INHERITED.get():
            self.problems.add(
                line,
                f"`self.{name}` is a name bt.Strategy already uses; store your value under another name",
            )
        elif name not in STRATEGY_API and name not in SETTINGS and name not in self.own:
            self.problems.add(
                line,
                f"`self.{name}` is neither part of the strategy API nor set by this class; set it in init first",
            )


class _Strategy:
    """The module: its imports, constants and one class."""

    def __init__(self, tree: ast.Module) -> None:
        self.tree = tree
        self.problems = _Problems()
        self.constants: set[str] = set()

    def checked(self) -> Checked:
        classes = [node for node in self.tree.body if isinstance(node, ast.ClassDef)]
        strategy = classes[0] if len(classes) == 1 else None
        if not _Walk(self.tree, strategy, self.problems).run():
            return Checked(problem=self.problems.text())
        for index, node in enumerate(self.tree.body):
            self._top(index, node)
        if strategy is None:
            self.problems.add(
                _line(classes[1]) if len(classes) > 1 else None,
                "The code needs exactly one class, the strategy, such as "
                "`class MyStrategy(bt.Strategy):`",
            )
            return Checked(problem=self.problems.text())
        facts = _Class(strategy, self.constants, self.problems).facts()
        problem = self.problems.text()
        return Checked(problem=problem) if problem else facts

    def _top(self, index: int, node: ast.stmt) -> None:
        if (index == 0 and _is_docstring(node)) or isinstance(node, ast.ClassDef):
            return
        if isinstance(node, ast.Import | ast.ImportFrom):
            self._import(node)
        elif isinstance(node, ast.Assign):
            self._constant(node)
        else:
            self.problems.add(
                _line(node),
                REFUSED_NODES.get(type(node))
                or "nothing may run at the top level except the imports, constants and the "
                f"strategy class; move `{_source(node)}` into a method of the class or remove it",
            )

    def _import(self, node: ast.Import | ast.ImportFrom) -> None:
        if _source(node) not in IMPORTS:
            self.problems.add(
                _line(node),
                f"`{_source(node)}` is not allowed; the only imports are "
                + ", ".join(f"`{line}`" for line in IMPORTS),
            )

    def _constant(self, node: ast.Assign) -> None:
        for target in node.targets:
            if not isinstance(target, ast.Name):
                self.problems.add(
                    _line(node), f"`{_source(target)}` cannot be set at the top level"
                )
                return
        if not _is_constant(node.value, self.constants):
            self.problems.add(
                _line(node),
                "a module-level line may only set a constant, such as `PERIOD = 14`; "
                f"move `{_source(node)}` into the class",
            )
            return
        self.constants.update(target.id for target in node.targets if isinstance(target, ast.Name))


def _is_docstring(node: ast.stmt) -> bool:
    return (
        isinstance(node, ast.Expr)
        and isinstance(node.value, ast.Constant)
        and isinstance(node.value.value, str)
    )


def _plain_name(name: str) -> bool:
    return not name.startswith("_") and name not in MODULES and name not in EVERY_BUILTIN


def _is_constant(node: ast.expr, known: set[str]) -> bool:
    if isinstance(node, ast.Constant):
        return True
    if isinstance(node, ast.Name):
        return node.id in known
    if isinstance(node, ast.UnaryOp):
        return _is_constant(node.operand, known)
    if isinstance(node, ast.BinOp):
        return _is_constant(node.left, known) and _is_constant(node.right, known)
    if isinstance(node, ast.Tuple | ast.List | ast.Set):
        return all(_is_constant(item, known) for item in node.elts)
    if isinstance(node, ast.Attribute):
        return (
            isinstance(node.value, ast.Name) and node.value.id == "math" and node.attr in MATH_NAMES
        )
    return False


class _Class:
    """The strategy class: its base, settings and methods."""

    def __init__(self, node: ast.ClassDef, constants: set[str], problems: _Problems) -> None:
        self.node = node
        self.constants = constants
        self.problems = problems
        self.settings: dict[str, tuple[ast.AST, object]] = {}

    def facts(self) -> Checked:
        self._header()
        for index, statement in enumerate(self.node.body):
            if index == 0 and _is_docstring(statement):
                continue
            self._member(statement)
        return Checked(
            class_name=self.node.name,
            symbol=self._text("symbol", "SBIN", required=True),
            exchange=self._text("exchange", "NSE", required=False) or "NSE",
            interval=self._text("interval", "D", required=True),
        )

    def _header(self) -> None:
        node = self.node
        base = node.bases[0] if len(node.bases) == 1 else None
        is_strategy = (
            isinstance(base, ast.Attribute)
            and isinstance(base.value, ast.Name)
            and (base.value.id, base.attr) == ("bt", "Strategy")
        )
        if not is_strategy or node.keywords:
            self.problems.add(
                _line(node),
                f"the class must subclass bt.Strategy: `class {node.name}(bt.Strategy):`",
            )
        if not _plain_name(node.name):
            self.problems.add(
                _line(node), f"`{node.name}` cannot name the class; pick another name"
            )

    def _member(self, statement: ast.stmt) -> None:
        if isinstance(statement, ast.FunctionDef):
            self._method(statement)
        elif isinstance(statement, ast.Assign):
            self._setting(statement)
        elif not isinstance(statement, ast.Pass):
            self.problems.add(
                _line(statement),
                REFUSED_NODES.get(type(statement))
                or f"the class body may hold settings and methods only; move `{_source(statement)}` into a method",
            )

    def _setting(self, statement: ast.Assign) -> None:
        value = statement.value
        for target in statement.targets:
            names = target.elts if isinstance(target, ast.Tuple) else [target]
            values = (
                value.elts
                if isinstance(value, ast.Tuple) and isinstance(target, ast.Tuple)
                else None
            )
            for position, name in enumerate(names):
                if not isinstance(name, ast.Name):
                    self.problems.add(
                        _line(statement), f"`{_source(name)}` cannot be set in the class body"
                    )
                    continue
                self._named(statement, name.id)
                given = values[position] if values is not None and position < len(values) else value
                self.settings[name.id] = (
                    statement,
                    given.value if isinstance(given, ast.Constant) else given,
                )

    def _named(self, node: ast.AST, name: str) -> None:
        if name in SEVERAL_SYMBOLS:
            self.problems.add(
                _line(node),
                f"this backtest runs one symbol of NSE or BSE: set `symbol`, not `{name}`",
            )
        elif name in STRATEGY_API or name in ENGINE_NAMES:
            self.problems.add(
                _line(node), f"`{name}` is part of the strategy API; pick another name"
            )
        elif name in _INHERITED.get():
            self.problems.add(
                _line(node), f"`{name}` is a name bt.Strategy already uses; pick another name"
            )

    def _method(self, method: ast.FunctionDef) -> None:
        if method.name not in HOOKS:
            self._named(method, method.name)
        positional = [*method.args.posonlyargs, *method.args.args]
        if not positional or positional[0].arg != "self":
            self.problems.add(
                _line(method), f"`{method.name}` must take `self` as its first parameter"
            )

    def _text(self, name: str, example: str, *, required: bool) -> str:
        found = self.settings.get(name)
        if found is None:
            if required:
                self.problems.add(
                    _line(self.node),
                    f'set `{name} = "{example}"` on the class: the bars are fetched for '
                    "symbol, exchange and interval before the strategy runs",
                )
            return ""
        node, value = found
        if not isinstance(value, str) or not value.strip():
            self.problems.add(
                _line(node), f'`{name}` must be text written in the class, such as "{example}"'
            )
            return ""
        return self._valid(node, name, value.strip())

    def _valid(self, node: ast.AST, name: str, value: str) -> str:
        if name == "exchange" and value.upper() not in EXCHANGES:
            self.problems.add(_line(node), f"this backtest runs shares of NSE or BSE, not {value}")
        if name == "interval" and not INTERVAL.match(value):
            self.problems.add(
                _line(node),
                f'`interval` "{value}" is not one of D, 1h or a minute interval such as "5m"',
            )
        return value.upper() if name in ("symbol", "exchange") else value


def _own_names(node: ast.ClassDef) -> frozenset[str]:
    """What the class sets itself: its settings, its methods, and each ``self.X`` it assigns.

    A name bt.Strategy already holds is never one of them, so reading it is
    refused even where the class stores it.
    """
    names: set[str] = set()
    for statement in node.body:
        if isinstance(statement, ast.FunctionDef):
            names.add(statement.name)
        if isinstance(statement, ast.Assign):
            for target in statement.targets:
                names.update(item.id for item in ast.walk(target) if isinstance(item, ast.Name))
    for item in ast.walk(node):
        if (
            isinstance(item, ast.Attribute)
            and isinstance(item.ctx, ast.Store)
            and isinstance(item.value, ast.Name)
            and item.value.id == "self"
        ):
            names.add(item.attr)
    return frozenset(names - _INHERITED.get())


def _method_selves(node: ast.ClassDef) -> frozenset[int]:
    """The ``self`` parameter of each method of the class, the one place ``self`` is bound."""
    selves: set[int] = set()
    for statement in node.body:
        if isinstance(statement, ast.FunctionDef):
            positional = [*statement.args.posonlyargs, *statement.args.args]
            if positional and positional[0].arg == "self":
                selves.add(id(positional[0]))
    return frozenset(selves)


def _name_problem(name: str) -> str:
    if name.startswith("_"):
        return f"`{name}`: names that start with an underscore are not allowed in a strategy"
    if name in MODULES:
        return f"`{name}` names the module; pick another name"
    if name in EVERY_BUILTIN and name not in BUILTINS:
        return f"`{name}` is not available in a strategy"
    if name in EVERY_BUILTIN:
        return f"`{name}` is a builtin; pick another name"
    return f"`{name}` cannot be used here"


def _is_size(node: ast.expr) -> bool:
    return (
        isinstance(node, ast.Attribute)
        and node.attr == "size"
        and isinstance(node.value, ast.Name)
        and node.value.id == "bt"
    )


def _listed(names: frozenset[str]) -> str:
    return ", ".join(sorted(names))
