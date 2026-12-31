"""Escape attempts against the backtest strategy check and the child's importer.

The check walks every node of the tree and refuses any node type that is not
on its allowlist. The corpus puts a payload in every allowed node type, in
every position a strategy has, and each must be refused; the meta-tests fail
when a node type is allowed without a pinned review, or when the corpus stops
covering one.
"""

from __future__ import annotations

import ast
import sys
import warnings
from pathlib import Path
from typing import cast

import pytest

from services.agent.backtest import check
from services.agent.backtest.check import check_strategy

HEAD = "import openalgo.backtest as bt\nfrom openalgo import ta\nimport math\n\n"
CLASS = 'class Probe(bt.Strategy):\n    symbol, exchange, interval = "SBIN", "NSE", "D"\n'

PINNED_NODES = frozenset(
    {
        "Module",
        "FunctionDef",
        "ClassDef",
        "Return",
        "Delete",
        "Assign",
        "AugAssign",
        "For",
        "While",
        "If",
        "Raise",
        "Try",
        "Assert",
        "Import",
        "ImportFrom",
        "Expr",
        "Pass",
        "Break",
        "Continue",
        "BoolOp",
        "BinOp",
        "UnaryOp",
        "Lambda",
        "IfExp",
        "Dict",
        "Set",
        "ListComp",
        "SetComp",
        "DictComp",
        "GeneratorExp",
        "Compare",
        "Call",
        "FormattedValue",
        "JoinedStr",
        "Constant",
        "Attribute",
        "Subscript",
        "Starred",
        "Name",
        "List",
        "Tuple",
        "Slice",
        "Load",
        "Store",
        "Del",
        "And",
        "Or",
        "Add",
        "Sub",
        "Mult",
        "Div",
        "Mod",
        "Pow",
        "LShift",
        "RShift",
        "BitOr",
        "BitXor",
        "BitAnd",
        "FloorDiv",
        "Invert",
        "Not",
        "UAdd",
        "USub",
        "Eq",
        "NotEq",
        "Lt",
        "LtE",
        "Gt",
        "GtE",
        "Is",
        "IsNot",
        "In",
        "NotIn",
        "comprehension",
        "ExceptHandler",
        "arguments",
        "arg",
        "keyword",
        "alias",
    }
)


def method(body: str, signature: str = "def on_bar(self, bar):") -> str:
    """A strategy whose ``on_bar`` is ``signature`` over ``body``."""
    lines = "".join(f"        {line}\n" for line in body.splitlines())
    return HEAD + CLASS + f"    {signature}\n" + lines


def class_body(lines: str) -> str:
    """A strategy with ``lines`` in its class body."""
    return (
        HEAD
        + CLASS
        + "".join(f"    {line}\n" for line in lines.splitlines())
        + "    def on_bar(self, bar):\n        pass\n"
    )


def module_top(lines: str) -> str:
    """A strategy with ``lines`` above its class."""
    return HEAD + lines + "\n\n" + CLASS + "    def on_bar(self, bar):\n        pass\n"


#: The review's payloads: each ran code in the child on Python 3.12 and 3.13.
REVIEWED = {
    "module annotation": module_top('PWN: __import__("os").system("calc") = 0'),
    "method return annotation": HEAD
    + CLASS
    + '    def init(self) -> __import__("os").system("calc"):\n        pass\n',
    "self annotation": HEAD
    + CLASS
    + '    def on_bar(self: __import__("os").system("calc"), bar):\n        pass\n',
}


@pytest.mark.parametrize("name", list(REVIEWED))
def test_the_reviewed_annotation_escapes_are_refused(name: str) -> None:
    problem = check_strategy(REVIEWED[name]).problem

    assert "annotation" in problem.lower(), problem


PAYLOADS = {
    "import": '__import__("os").getpid()',
    "builtin": 'open("secret.txt").read()',
    "dunder": "().__class__.__base__",
}

#: Expressions, each holding the payload ``P`` in one field of one node type.
EXPRESSIONS = (
    "P",
    "(P)",
    "P and 1",
    "1 or P",
    "1 + P",
    "P - 1",
    "P * 2",
    "P / 2",
    "P % 2",
    "P ** 2",
    "P << 1",
    "P >> 1",
    "P | 1",
    "P ^ 1",
    "P & 1",
    "P // 2",
    "-P",
    "+P",
    "~P",
    "not P",
    "lambda: P",
    "lambda a=P: a",
    "lambda *, a=P: a",
    "P if 1 else 2",
    "1 if P else 2",
    "1 if 2 else P",
    "{P: 1}",
    "{1: P}",
    "{**P}",
    "{P}",
    "[P]",
    "(P,)",
    "[*P]",
    "[a for a in P]",
    "[P for a in []]",
    "[a for a in [] if P]",
    "{a for a in P}",
    "{a: 1 for a in P}",
    "{a: P for a in []}",
    "(a for a in P)",
    "P < 1",
    "1 < P",
    "1 < 2 < P",
    "P == 1",
    "P != 1",
    "P <= 1",
    "P >= 1",
    "P > 1",
    "P is None",
    "P is not None",
    "P in []",
    "P not in []",
    "P(1)",
    "len(P)",
    "len(*P)",
    "dict(k=P)",
    "dict(**P)",
    'f"{P}"',
    'f"{P!r}"',
    'f"{1:{P}}"',
    "P.real",
    "P[0]",
    "[][P]",
    "[][P:1]",
    "[][1:P]",
    "[][1:2:P]",
    "[][P, 1]",
)

#: Statements, each holding ``P`` in one field of one statement type.
STATEMENTS = (
    "P",
    "x = P",
    "x = y = P",
    "x, y = P",
    "[x, y] = P",
    "x, *y = P",
    "x += P",
    "self.x = P",
    "if P:\n    pass",
    "if 1:\n    P",
    "if 1:\n    pass\nelse:\n    P",
    "if 1:\n    pass\nelif P:\n    pass",
    "for a in P:\n    pass",
    "for a in []:\n    P",
    "for a in []:\n    pass\nelse:\n    P",
    "while P:\n    break",
    "for a in P:\n    continue",
    "while 1:\n    P\n    break",
    "while 0:\n    pass\nelse:\n    P",
    "try:\n    P\nexcept Exception:\n    pass",
    "try:\n    pass\nexcept P:\n    pass",
    "try:\n    pass\nexcept Exception as e:\n    P",
    "try:\n    pass\nexcept Exception:\n    pass\nelse:\n    P",
    "try:\n    pass\nfinally:\n    P",
    "raise P",
    "raise ValueError() from P",
    "assert P",
    "assert 1, P",
    "del x[P]",
    "return P",
    "def helper(a=P):\n    pass",
    "def helper(*, a=P):\n    pass",
    "def helper():\n    P",
    "def helper():\n    return P",
)

#: Statements whose node type is refused wherever it stands, each with ``P`` inside.
REFUSED_STATEMENTS = (
    ("x: P = 1", (3, 0)),
    ("x: int = P", (3, 0)),
    ("x: P", (3, 0)),
    ("(x := P)", (3, 0)),
    ("with P:\n    pass", (3, 0)),
    ("with open('a') as f:\n    P", (3, 0)),
    ("match P:\n    case _:\n        pass", (3, 10)),
    ("match 1:\n    case {'k': x} if P:\n        pass", (3, 10)),
    ("match 1:\n    case [x, *y]:\n        P", (3, 10)),
    ("match 1:\n    case Point(x=1) | None:\n        P", (3, 10)),
    ("match 1:\n    case 1 as z:\n        P", (3, 10)),
    ("global x\nx = P", (3, 0)),
    ("def helper():\n    nonlocal x\n    x = P", (3, 0)),
    ("def helper():\n    yield P", (3, 0)),
    ("def helper():\n    yield from P", (3, 0)),
    ("async def helper():\n    await P", (3, 0)),
    ("async def helper():\n    async for a in P:\n        pass", (3, 0)),
    ("async def helper():\n    async with P:\n        pass", (3, 0)),
    ("try:\n    pass\nexcept* P:\n    pass", (3, 11)),
    ("x = P @ 1", (3, 0)),
    ("type Alias = P", (3, 12)),
    ("def helper(a: P):\n    pass", (3, 0)),
    ("def helper(*a: P):\n    pass", (3, 0)),
    ("def helper(**a: P):\n    pass", (3, 0)),
    ("def helper() -> P:\n    pass", (3, 0)),
    ("def helper[T: P]():\n    pass", (3, 12)),
    ("def helper[T = P]():\n    pass", (3, 13)),
    ("def helper[*Ts = P]():\n    pass", (3, 13)),
    ("def helper[**Ps = P]():\n    pass", (3, 13)),
    ("@P\ndef helper():\n    pass", (3, 0)),
    ("class Inner(P):\n    pass", (3, 0)),
    ("x = t'{P}'", (3, 14)),
)

#: The method's own signature, with ``P`` in each field the check once skipped.
SIGNATURES = (
    "def on_bar(self: P, bar):",
    "def on_bar(self, bar: P):",
    "def on_bar(self, bar) -> P:",
    "def on_bar(self, bar=P):",
    "def on_bar(self, *, bar=P):",
    "def on_bar(self, *bar: P):",
    "def on_bar(self, **bar: P):",
    "def on_bar[T: P](self, bar):",
    "def on_bar[T = P](self, bar):",
    "@P\n    def on_bar(self, bar):",
)

#: The class statement and the module top, with ``P`` in each field.
CLASS_HEADERS = (
    "class Probe(bt.Strategy, metaclass=P):",
    "class Probe(bt.Strategy, P):",
    "class Probe(P):",
    "class Probe[T: P](bt.Strategy):",
    "@P\nclass Probe(bt.Strategy):",
)
TOP_LINES = (
    "X = P",
    "X: P = 0",
    "X: int = P",
    "P",
    "type Alias = P",
)


def _parses(code: str) -> bool:
    try:
        ast.parse(code)
    except SyntaxError:
        return False
    return True


def _indented(lines: str, spaces: int) -> str:
    return "".join(" " * spaces + line + "\n" for line in lines.splitlines())


def corpus() -> dict[str, str]:
    """Every payload in every template in every position, keyed by what it tries."""
    found: dict[str, str] = {}
    for payload_name, payload in PAYLOADS.items():
        for template in EXPRESSIONS:
            expression = template.replace("P", f"({payload})")
            found[f"{payload_name} | method | {template}"] = method(f"x = {expression}")
            found[f"{payload_name} | nested | {template}"] = method(
                f"def helper():\n    return {expression}\nhelper()"
            )
            found[f"{payload_name} | lambda | {template}"] = method(f"f = lambda: {expression}")
            found[f"{payload_name} | setting | {template}"] = class_body(f"value = {expression}")
            found[f"{payload_name} | constant | {template}"] = module_top(f"X = {expression}")
            found[f"{payload_name} | default | {template}"] = method(
                "pass", f"def on_bar(self, bar, extra={expression}):"
            )
        for template in STATEMENTS:
            statement = template.replace("P", f"({payload})")
            found[f"{payload_name} | method | {template}"] = method(statement)
            found[f"{payload_name} | nested | {template}"] = method(
                "def helper():\n" + _indented(statement, 4)
            )
            found[f"{payload_name} | loop | {template}"] = method(
                "for item in []:\n" + _indented(statement, 4)
            )
            found[f"{payload_name} | class | {template}"] = class_body(statement)
            found[f"{payload_name} | top | {template}"] = module_top(statement)
        for template, _version in REFUSED_STATEMENTS:
            statement = template.replace("P", f"({payload})")
            found[f"{payload_name} | refused method | {template}"] = method(statement)
            found[f"{payload_name} | refused class | {template}"] = class_body(statement)
            found[f"{payload_name} | refused top | {template}"] = module_top(statement)
        for template in SIGNATURES:
            found[f"{payload_name} | signature | {template}"] = method(
                "pass", template.replace("P", f"({payload})")
            )
        for template in CLASS_HEADERS:
            header = template.replace("P", f"({payload})")
            found[f"{payload_name} | header | {template}"] = (
                HEAD + header + '\n    symbol, interval = "SBIN", "D"\n'
            )
        for template in TOP_LINES:
            found[f"{payload_name} | top line | {template}"] = module_top(
                template.replace("P", f"({payload})")
            )
    return found


CORPUS = corpus()


def test_every_payload_in_every_position_is_refused() -> None:
    passed = [name for name, code in CORPUS.items() if not check_strategy(code).problem]

    assert passed == [], f"{len(passed)} passed the check, such as: {passed[:10]}"


@pytest.mark.parametrize("template,since", REFUSED_STATEMENTS)
def test_each_refused_template_parses_where_python_has_it(
    template: str, since: tuple[int, int]
) -> None:
    statement = template.replace("P", "x")
    if sys.version_info >= since:
        assert _parses(method(statement)), f"the corpus template does not parse: {template}"


def test_the_corpus_reaches_every_allowed_node_type() -> None:
    reached: set[str] = set()
    for code in CORPUS.values():
        if _parses(code):
            reached.update(type(node).__name__ for node in ast.walk(ast.parse(code)))

    assert {node.__name__ for node in check.ALLOWED_NODES} <= reached


def test_the_allowed_node_types_are_the_reviewed_ones() -> None:
    assert {node.__name__ for node in check.ALLOWED_NODES} == PINNED_NODES


def _every_node_type() -> list[type[ast.AST]]:
    found: list[type[ast.AST]] = []
    waiting: list[type[ast.AST]] = [ast.AST]
    while waiting:
        kind = waiting.pop()
        waiting.extend(kind.__subclasses__())
        if kind is not ast.AST and kind.__module__ == "ast":
            found.append(kind)
    return found


def test_every_node_type_off_the_allowlist_is_refused_wherever_it_stands() -> None:
    let_through = []
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        for kind in _every_node_type():
            if kind in check.ALLOWED_NODES:
                continue
            try:
                node = kind()
            except TypeError:
                continue
            if type(node) is not kind:
                continue
            tree = ast.Module(body=[ast.Expr(value=cast(ast.expr, node))], type_ignores=[])
            if not check.refused_in(tree):
                let_through.append(kind.__name__)

    assert let_through == []


def test_a_node_type_python_adds_later_is_refused() -> None:
    class Unheard(ast.expr):
        _fields = ()

    tree = ast.Module(body=[ast.Expr(value=Unheard())], type_ignores=[])

    assert any("Unheard" in problem for problem in check.refused_in(tree))


DEEP = {
    "long sum": "x = 1" + "+1" * 9000,
    "nested lists": "x = " + "[" * 300 + "]" * 300,
    "nested calls": "x = " + "abs(" * 300 + "1" + ")" * 300,
    "nested lambdas": "f = " + "lambda: " * 300 + "1",
    "nested ifs": "".join(" " * (4 * depth) + "if 1:\n" for depth in range(90))
    + " " * 360
    + "pass",
}


@pytest.mark.parametrize("name", list(DEEP))
def test_deep_nesting_is_refused_without_raising(name: str) -> None:
    problem = check_strategy(method(DEEP[name])).problem

    assert problem, "deep nesting passed"
    assert "nest" in problem.lower() or "line" in problem.lower(), problem


def test_a_huge_number_is_refused_without_raising() -> None:
    problem = check_strategy(method("x = 0x" + "f" * 5000)).problem

    assert "too large" in problem.lower(), problem


def test_bytes_are_refused() -> None:
    assert check_strategy(method('x = b"abc"')).problem


@pytest.mark.parametrize(
    "line",
    [
        "ta.ema = abs",
        "math.isnan = abs",
        "ta.ema += 1",
        "del ta.ema",
        "bar.close = 1",
        "self.data.close = 1",
        "for math.pi in []:\n    pass",
        "[x for bar.close in []]",
    ],
)
def test_only_attributes_of_self_can_be_set(line: str) -> None:
    problem = check_strategy(method(line)).problem

    assert "self" in problem.lower(), problem


def test_state_on_self_is_still_set() -> None:
    code = (
        HEAD
        + CLASS
        + "    def init(self):\n        self.count = 0\n        self.seen = []\n\n"
        + "    def on_bar(self, bar):\n        self.count += 1\n        self.seen.append(bar.close)\n"
    )

    assert check_strategy(code).problem == ""


def test_a_strategy_with_a_docstring_constants_and_helpers_passes() -> None:
    code = (
        '"""Buy the breakout."""\n'
        + HEAD
        + "PERIOD = 20\nLEVELS = (1, 2, 3)\n\n"
        + "class Probe(bt.Strategy):\n"
        + '    """Long only."""\n'
        + '    symbol, exchange, interval = "SBIN", "NSE", "D"\n'
        + "    period = PERIOD\n\n"
        + "    def init(self):\n"
        + "        self.high_line = self.I(ta.ema, self.high, self.period)\n\n"
        + "    def on_bar(self, bar):\n"
        + "        def above(level):\n"
        + "            return bar.close > level\n"
        + "        try:\n"
        + "            ratio = bar.close / bar.open\n"
        + "        except ZeroDivisionError:\n"
        + "            ratio = 1.0\n"
        + "        picked = [n for n in LEVELS if n < ratio]\n"
        + "        if above(self.high_line[-2]) and self.position.is_flat and not picked:\n"
        + "            self.buy(size=bt.size.percent(95))\n"
        + "        elif self.position.is_long and bar.close < self.high_line[-2] * 0.97:\n"
        + "            self.exit()\n"
        + '        label = f"{ratio:.2f} at {bar.time:%H:%M}"\n'
    )

    assert check_strategy(code).problem == ""


def _child_importer():
    from services.agent.backtest import child

    return child._importer(__import__)


@pytest.mark.parametrize(
    "name,fromlist,level",
    [
        ("os", (), 0),
        ("sys", (), 0),
        ("subprocess", (), 0),
        ("builtins", (), 0),
        ("openalgo", ("backtest",), 0),
        ("openalgo", ("routine",), 0),
        ("openalgo.backtest.run", (), 0),
        ("math", (), 1),
    ],
)
def test_the_child_imports_nothing_off_its_list_even_when_loaded(
    name: str, fromlist: tuple[str, ...], level: int
) -> None:
    importer = _child_importer()
    __import__("os")

    with pytest.raises(ImportError):
        importer(name, None, None, fromlist, level)


@pytest.mark.parametrize(
    "name,fromlist",
    [
        ("openalgo.backtest", None),
        ("openalgo", ("ta",)),
        ("math", None),
        ("time", []),
    ],
)
def test_the_child_imports_what_a_strategy_and_strftime_need(
    name: str, fromlist: tuple[str, ...] | None
) -> None:
    assert _child_importer()(name, None, None, fromlist, 0) is not None


def test_a_strategy_that_slipped_past_the_check_still_cannot_import_os(tmp_path: Path) -> None:
    from services.agent.backtest import child

    (tmp_path / "strategy.py").write_text(
        HEAD + 'X = __import__("os")\n' + CLASS + "    def on_bar(self, bar):\n        pass\n",
        encoding="utf-8",
    )
    settings = {"builtins": sorted(check.BUILTINS), "class_name": "Probe"}

    with pytest.raises(ImportError):
        child.strategy_class(settings, str(tmp_path / "strategy.py"))


#: Attempts written after the review, each a way it might have gone round the rules.
OWN_ATTEMPTS = {
    "nested format spec": method('x = f"{bar:{bar.__class__}}"'),
    "format spec reaching format": method('spec = "x"\nx = f"{bar:{spec.format}}"'),
    "pandas query": method('self.history(None, 5).query("close > 1")'),
    "pandas eval": method('self.history(None, 5).eval("close * 2")'),
    "pandas pipe": method("self.history(None, 5).pipe(print)"),
    "pandas apply": method("self.history(None, 5).apply(print)"),
    "pandas to_pickle": method('self.history(None, 5).to_pickle("a.pkl")'),
    "pandas plot": method("self.history(None, 5).plot()"),
    "numpy dump": method('self.close.values.dump("a.npy")'),
    "numpy ctypes": method("x = self.close.values.ctypes"),
    "traceback through an exception": method(
        "try:\n    1 / 0\nexcept ZeroDivisionError as e:\n    x = e.with_traceback"
    ),
    "generator code": method("x = (y for y in []).gi_code"),
    "bound method's instance": method("x = ta.ema.__self__"),
    "comprehension rebinding bt": method("x = [bt for bt in [1]]"),
    "lambda parameter named ta": method("f = lambda ta=1: ta"),
    "except binding a builtin": method("try:\n    pass\nexcept Exception as print:\n    pass"),
    "deleting an api name": method("del self.buy"),
    "loop target on the api": method("for self.buy in []:\n    pass"),
    "loop rebinding self": method("for self in []:\n    pass"),
    "super": method("super().on_bar(bar)"),
    "class through self": method("x = self.__class__"),
    "SystemExit": method("raise SystemExit"),
    "BaseException": method("raise BaseException"),
    "exception group": method('raise ExceptionGroup("x", [])'),
    "walrus in a comprehension": method("x = [(y := 1) for z in []]"),
    "star import at the top": module_top("from math import *"),
    "allowed module under another name": module_top("import math as os"),
    "relative import": module_top("from . import secrets"),
    "nested class": method("class Inner:\n    pass"),
    "nested class named like the strategy": method("class Probe(bt.Strategy):\n    pass"),
    "bt.Strategy kept in a constant": module_top("Base = bt.Strategy"),
    "default capturing bt": method("pass", "def on_bar(self, bar, m=bt):"),
    "engine name as a setting": class_body("parameters = {}"),
    "data replaced": method("self.data = None"),
    "constant shadowing a builtin": module_top("len = 1"),
    "augmented constant at the top": module_top("X = 1\nX += 1"),
    "lambda method reaching a dunder": class_body("helper = lambda self: self.__class__"),
    "bytes": method('x = b"\\x00"'),
    "huge hex constant at the top": module_top("X = 0x" + "f" * 40),
}


@pytest.mark.parametrize("name", list(OWN_ATTEMPTS))
def test_each_own_attempt_is_refused(name: str) -> None:
    assert check_strategy(OWN_ATTEMPTS[name]).problem, f"{name} passed the check"
