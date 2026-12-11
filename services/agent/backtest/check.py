"""The check a backtest strategy passes before any of it runs.

A strategy is the imports ``import openalgo.backtest as bt``, ``from openalgo
import ta`` and ``import math``, module constants, and exactly one class that
subclasses ``bt.Strategy``. Inside the class, only names from allowlists are
read: on ``bt`` the strategy-authoring names (:data:`BT_NAMES`), on
``bt.size`` its sizers, on ``ta`` its public indicator functions, on ``math``
its public names, on ``self`` the strategy API, its settings and what the class
sets itself, and on any other value the attributes of :data:`VALUE_ATTRIBUTES`.
No name or attribute starts with an underscore, no builtin outside
:data:`BUILTINS` is named, and ``.format`` and ``.format_map`` are never
called, since their format strings reach attributes.

SECURITY: the strategy runs without the trader's approval, so this check and
the child process it runs in (:mod:`services.agent.backtest.runner`, on
:mod:`services.agent.routine_code`) are together the boundary. A way past the
allowlists would run with the OpenAlgo user's file access in a process with no
secret in its environment: the known open risk, the one Code routines document.
The check reads the code's syntax tree and never runs it.
"""

from __future__ import annotations

import ast
import builtins
import math
import re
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
REFUSED_STATEMENTS: dict[type, str] = {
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
    ast.ClassDef: "the code may hold only one class, the strategy",
}


def _indicator_names() -> frozenset[str]:
    from openalgo import ta

    return frozenset(
        name
        for name in dir(ta)
        if not name.startswith("_")
        and callable(getattr(ta, name))
        and not isinstance(getattr(ta, name), type)
    )


_INDICATORS: LazyInit[frozenset[str]] = LazyInit(_indicator_names, "backtest-indicator-names")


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
    return _Strategy(tree).checked()


@dataclass
class _Problems:
    found: list[str] = field(default_factory=list)

    def add(self, node: ast.AST | None, message: str) -> None:
        if len(self.found) >= MAX_PROBLEMS:
            return
        line = getattr(node, "lineno", None)
        self.found.append(f"Line {line}: {message}." if line else f"{message}.")

    def text(self) -> str:
        if not self.found:
            return ""
        return "\n".join(
            [
                "The strategy was not run:",
                *self.found,
                "Fix these and call run_backtest again with the whole strategy.",
            ]
        )


def _source(node: ast.AST) -> str:
    text = ast.unparse(node)
    return text if len(text) <= 60 else f"{text[:57]}..."


class _Strategy:
    """The module: its imports, constants and one class."""

    def __init__(self, tree: ast.Module) -> None:
        self.tree = tree
        self.problems = _Problems()
        self.constants: set[str] = set()
        self.classes: list[ast.ClassDef] = []

    def checked(self) -> Checked:
        for index, node in enumerate(self.tree.body):
            self._top(index, node)
        if len(self.classes) != 1:
            self.problems.add(
                self.classes[1] if len(self.classes) > 1 else None,
                "The code needs exactly one class, the strategy, such as "
                "`class MyStrategy(bt.Strategy):`",
            )
            return Checked(problem=self.problems.text())
        facts = _Class(self.classes[0], self.constants, self.problems).facts()
        problem = self.problems.text()
        return Checked(problem=problem) if problem else facts

    def _top(self, index: int, node: ast.stmt) -> None:
        if index == 0 and _is_docstring(node):
            return
        if isinstance(node, ast.Import | ast.ImportFrom):
            self._import(node)
        elif isinstance(node, ast.Assign | ast.AnnAssign):
            self._constant(node)
        elif isinstance(node, ast.ClassDef):
            self.classes.append(node)
        else:
            self.problems.add(
                node,
                "nothing may run at the top level except the imports, constants and the "
                f"strategy class; move `{_source(node)}` into a method of the class or remove it",
            )

    def _import(self, node: ast.Import | ast.ImportFrom) -> None:
        if _source(node) not in IMPORTS:
            self.problems.add(
                node,
                f"`{_source(node)}` is not allowed; the only imports are "
                + ", ".join(f"`{line}`" for line in IMPORTS),
            )

    def _constant(self, node: ast.Assign | ast.AnnAssign) -> None:
        targets = node.targets if isinstance(node, ast.Assign) else [node.target]
        for target in targets:
            if not isinstance(target, ast.Name) or not _plain_name(target.id):
                self.problems.add(node, f"`{_source(target)}` cannot be set at the top level")
                return
        if node.value is None or not _is_constant(node.value, self.constants):
            self.problems.add(
                node,
                "a module-level line may only set a constant, such as `PERIOD = 14`; "
                f"move `{_source(node)}` into the class",
            )
            return
        self.constants.update(target.id for target in targets if isinstance(target, ast.Name))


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
        self.own = _own_names(node)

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
                node, f"the class must subclass bt.Strategy: `class {node.name}(bt.Strategy):`"
            )
        if node.decorator_list:
            self.problems.add(node, "a decorator is not allowed on the class")
        if not _plain_name(node.name):
            self.problems.add(node, f"`{node.name}` cannot name the class; pick another name")

    def _member(self, statement: ast.stmt) -> None:
        if isinstance(statement, ast.FunctionDef):
            self._method(statement)
        elif isinstance(statement, ast.Assign | ast.AnnAssign):
            self._setting(statement)
        elif not isinstance(statement, ast.Pass):
            message = REFUSED_STATEMENTS.get(type(statement))
            self.problems.add(
                statement,
                message
                or f"the class body may hold settings and methods only; move `{_source(statement)}` into a method",
            )

    def _setting(self, statement: ast.Assign | ast.AnnAssign) -> None:
        targets = statement.targets if isinstance(statement, ast.Assign) else [statement.target]
        value = statement.value
        for target in targets:
            names = target.elts if isinstance(target, ast.Tuple) else [target]
            values = (
                value.elts
                if isinstance(value, ast.Tuple) and isinstance(target, ast.Tuple)
                else None
            )
            for position, name in enumerate(names):
                if not isinstance(name, ast.Name):
                    self.problems.add(
                        statement, f"`{_source(name)}` cannot be set in the class body"
                    )
                    continue
                self._named(statement, name.id)
                given = values[position] if values is not None and position < len(values) else value
                self.settings[name.id] = (
                    statement,
                    given.value if isinstance(given, ast.Constant) else given,
                )
        if value is not None:
            _Body(self, statement).visit(value)
        if isinstance(statement, ast.AnnAssign):
            _Body(self, statement).visit(statement.annotation)

    def _named(self, node: ast.AST, name: str) -> None:
        if name in SEVERAL_SYMBOLS:
            self.problems.add(
                node,
                f"this backtest runs one symbol of NSE or BSE: set `symbol`, not `{name}`",
            )
        elif name in STRATEGY_API or name in ENGINE_NAMES:
            self.problems.add(node, f"`{name}` is part of the strategy API; pick another name")
        elif not _plain_name(name):
            self.problems.add(node, _name_problem(name))

    def _method(self, method: ast.FunctionDef) -> None:
        if method.name not in HOOKS:
            self._named(method, method.name)
        if method.decorator_list:
            self.problems.add(method, "a decorator is not allowed on a method")
        positional = [*method.args.posonlyargs, *method.args.args]
        if not positional or positional[0].arg != "self":
            self.problems.add(method, f"`{method.name}` must take `self` as its first parameter")
        body = _Body(self, method)
        for argument in [
            *positional[1:],
            *method.args.kwonlyargs,
            method.args.vararg,
            method.args.kwarg,
        ]:
            if argument is not None:
                body.argument(argument)
        for default in [*method.args.defaults, *method.args.kw_defaults]:
            if default is not None:
                body.visit(default)
        for statement in method.body:
            body.visit(statement)

    def _text(self, name: str, example: str, *, required: bool) -> str:
        found = self.settings.get(name)
        if found is None:
            if required:
                self.problems.add(
                    self.node,
                    f'set `{name} = "{example}"` on the class: the bars are fetched for '
                    "symbol, exchange and interval before the strategy runs",
                )
            return ""
        node, value = found
        if not isinstance(value, str) or not value.strip():
            self.problems.add(
                node, f'`{name}` must be text written in the class, such as "{example}"'
            )
            return ""
        return self._valid(node, name, value.strip())

    def _valid(self, node: ast.AST, name: str, value: str) -> str:
        if name == "exchange" and value.upper() not in EXCHANGES:
            self.problems.add(node, f"this backtest runs shares of NSE or BSE, not {value}")
        if name == "interval" and not INTERVAL.match(value):
            self.problems.add(
                node, f'`interval` "{value}" is not one of D, 1h or a minute interval such as "5m"'
            )
        return value.upper() if name in ("symbol", "exchange") else value


def _own_names(node: ast.ClassDef) -> frozenset[str]:
    """What the class sets itself: its settings, its methods, and each ``self.X`` it assigns."""
    names: set[str] = set()
    for statement in node.body:
        if isinstance(statement, ast.FunctionDef):
            names.add(statement.name)
        for target in _targets(statement):
            names.update(item.id for item in ast.walk(target) if isinstance(item, ast.Name))
    for item in ast.walk(node):
        if (
            isinstance(item, ast.Attribute)
            and isinstance(item.ctx, ast.Store)
            and isinstance(item.value, ast.Name)
            and item.value.id == "self"
        ):
            names.add(item.attr)
    return frozenset(names)


def _targets(statement: ast.stmt) -> list[ast.expr]:
    if isinstance(statement, ast.Assign):
        return list(statement.targets)
    if isinstance(statement, ast.AnnAssign):
        return [statement.target]
    return []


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


class _Body(ast.NodeVisitor):
    """The code inside a method, or a setting's value: every name and attribute against the allowlists."""

    def __init__(self, owner: _Class, scope: ast.AST) -> None:
        self.owner = owner
        self.scope = scope
        self.problems = owner.problems

    def generic_visit(self, node: ast.AST) -> None:
        refused = REFUSED_STATEMENTS.get(type(node))
        if refused:
            self.problems.add(node, refused)
            return
        super().generic_visit(node)

    def visit_Import(self, node: ast.Import) -> None:
        self.problems.add(
            node, f"`{_source(node)}` is not allowed; imports go at the top: " + ", ".join(IMPORTS)
        )

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        self.problems.add(
            node, f"`{_source(node)}` is not allowed; imports go at the top: " + ", ".join(IMPORTS)
        )

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        if node.decorator_list:
            self.problems.add(node, "a decorator is not allowed")
        self._bound(node, node.name)
        self._arguments(node.args)
        for statement in node.body:
            self.visit(statement)

    def visit_Lambda(self, node: ast.Lambda) -> None:
        self._arguments(node.args)
        self.visit(node.body)

    def _arguments(self, arguments: ast.arguments) -> None:
        every = [
            *arguments.posonlyargs,
            *arguments.args,
            *arguments.kwonlyargs,
            arguments.vararg,
            arguments.kwarg,
        ]
        for argument in every:
            if argument is not None:
                self.argument(argument)
        for default in [*arguments.defaults, *arguments.kw_defaults]:
            if default is not None:
                self.visit(default)

    def argument(self, node: ast.arg) -> None:
        self._bound(node, node.arg)
        if node.annotation is not None:
            self.visit(node.annotation)

    def _bound(self, node: ast.AST, name: str) -> None:
        if name == "self":
            self.problems.add(
                node, "`self` is only the first parameter of a method; never rebind it"
            )
        elif name == self.owner.node.name:
            self.problems.add(node, f"`{name}` names the strategy class; pick another name")
        elif not _plain_name(name):
            self.problems.add(node, _name_problem(name))

    def visit_ExceptHandler(self, node: ast.ExceptHandler) -> None:
        if node.name:
            self._bound(node, node.name)
        self.generic_visit(node)

    def visit_keyword(self, node: ast.keyword) -> None:
        if node.arg and node.arg.startswith("_"):
            self.problems.add(node, _name_problem(node.arg))
        self.visit(node.value)

    def visit_Name(self, node: ast.Name) -> None:
        name = node.id
        if not isinstance(node.ctx, ast.Load):
            self._bound(node, name)
        elif name in MODULES:
            self.problems.add(node, f"`{name}` is used only as `{name}.<name>`, never alone")
        elif name == self.owner.node.name:
            self.problems.add(
                node, f"`{name}` is the strategy class; reach its methods through self"
            )
        elif name.startswith("_") or (name in EVERY_BUILTIN and name not in BUILTINS):
            self.problems.add(node, _name_problem(name))

    def visit_Attribute(self, node: ast.Attribute) -> None:
        name = node.attr
        if name.startswith("_"):
            self.problems.add(node, _name_problem(name))
            return
        if name in FORMAT_CALLS:
            self.problems.add(
                node,
                f"`.{name}` is not allowed in a strategy (its format string reaches attributes); "
                "use an f-string or % instead",
            )
            return
        base = node.value
        if isinstance(base, ast.Name) and base.id in MODULES:
            self._module_attribute(node, base.id, name)
            return
        if _is_size(base):
            if name not in SIZE_NAMES:
                self.problems.add(
                    node, f"`bt.size.{name}` is not a sizer; use one of " + _listed(SIZE_NAMES)
                )
            return
        if isinstance(base, ast.Name) and base.id == "self":
            self._self_attribute(node, name)
            return
        self.visit(base)
        if name not in VALUE_ATTRIBUTES:
            self.problems.add(
                node,
                f"`.{name}` is not on the list of attributes a strategy may read; "
                "compute it another way with the strategy API, ta and plain Python",
            )

    def _module_attribute(self, node: ast.Attribute, module: str, name: str) -> None:
        if module == "bt" and name == "Strategy":
            self.problems.add(node, "`bt.Strategy` is only the class's base")
        elif module == "bt" and name == "size":
            self.problems.add(
                node, "`bt.size` is used only as `bt.size.<sizer>`, such as `bt.size.percent(95)`"
            )
        elif module == "bt" and name not in BT_NAMES:
            self.problems.add(
                node,
                f"`bt.{name}` is not available in a strategy; on bt use only " + _listed(BT_NAMES),
            )
        elif module == "ta" and name not in _INDICATORS.get():
            self.problems.add(
                node,
                f"`ta.{name}` is not an indicator function of openalgo.ta; call indicator_help to find the right name",
            )
        elif module == "math" and name not in MATH_NAMES:
            self.problems.add(node, f"`math.{name}` is not in the math module")

    def _self_attribute(self, node: ast.Attribute, name: str) -> None:
        if isinstance(node.ctx, ast.Store | ast.Del) and (
            name in STRATEGY_API or name in SETTINGS or name in ENGINE_NAMES
        ):
            self.problems.add(
                node,
                f"`self.{name}` is part of the strategy API; store your value under another name",
            )
        elif name not in STRATEGY_API and name not in SETTINGS and name not in self.owner.own:
            self.problems.add(
                node,
                f"`self.{name}` is neither part of the strategy API nor set by this class; set it in init first",
            )


def _is_size(node: ast.expr) -> bool:
    return (
        isinstance(node, ast.Attribute)
        and node.attr == "size"
        and isinstance(node.value, ast.Name)
        and node.value.id == "bt"
    )


def _listed(names: frozenset[str]) -> str:
    return ", ".join(sorted(names))
