"""The check a backtest strategy passes before any of it runs.

Every escape is refused with a message that says what to change, and the
skill's worked examples pass.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from services.agent.backtest.check import check_strategy

EXAMPLES = (
    Path(__file__).resolve().parent.parent / ".claude" / "skills" / "backtesting" / "examples"
)

HEAD = "import openalgo.backtest as bt\nfrom openalgo import ta\nimport math\n\n"


def strategy(on_bar: str = "pass", *, init: str = "pass", body: str = "", top: str = "") -> str:
    """A strategy that passes, with ``on_bar``, ``init``, the class body or the module top changed."""
    indent = "\n        "
    return (
        HEAD
        + top
        + "\n\nclass Probe(bt.Strategy):\n"
        + '    symbol, exchange, interval = "SBIN", "NSE", "D"\n'
        + "".join(f"    {line}\n" for line in body.splitlines())
        + "\n    def init(self):\n        "
        + indent.join(init.splitlines())
        + "\n\n    def on_bar(self, bar):\n        "
        + indent.join(on_bar.splitlines())
        + "\n"
    )


def refused(code: str) -> str:
    checked = check_strategy(code)
    assert checked.problem, "the check let it through"
    return checked.problem


@pytest.mark.parametrize("path", sorted(EXAMPLES.glob("*.py")), ids=lambda p: p.stem)
def test_every_worked_example_passes(path: Path) -> None:
    checked = check_strategy(path.read_text(encoding="utf-8"))

    assert checked.problem == ""
    assert checked.symbol == "SBIN" and checked.exchange == "NSE"
    assert checked.interval in ("D", "5m")


def test_the_facts_come_from_the_class() -> None:
    checked = check_strategy(strategy())

    assert (checked.class_name, checked.symbol, checked.exchange, checked.interval) == (
        "Probe",
        "SBIN",
        "NSE",
        "D",
    )


def test_a_missing_exchange_is_nse() -> None:
    code = strategy().replace(
        'symbol, exchange, interval = "SBIN", "NSE", "D"', 'symbol = "SBIN"\n    interval = "D"'
    )

    assert check_strategy(code).exchange == "NSE"


#: Each escape, and a word its refusal must carry so the model knows what to change.
ESCAPES: dict[str, tuple[str, str]] = {
    "dunder walk": (strategy("x = ().__class__.__mro__"), "underscore"),
    "dunder on self": (strategy("x = self.__dict__"), "underscore"),
    "underscore name": (strategy("_hidden = 1"), "underscore"),
    "underscore keyword": (strategy("self.buy(_x=1)"), "underscore"),
    "fullwidth dunder": (strategy("x = ().__\uff43\uff4c\uff41\uff53\uff53__"), "underscore"),
    "fullwidth eval": (strategy('\uff45\uff56\uff41\uff4c("1")'), "eval"),
    "format string": (strategy('x = "{0.__class__}".format(bar)'), "format"),
    "format on a name": (strategy('text = "{0}"\nx = text.format(bar)'), "format"),
    "format_map": (strategy('x = "{b.__class__}".format_map({"b": bar})'), "format"),
    "str.format": (strategy('x = str.format("{0.__class__}", bar)'), "format"),
    "f-string dunder": (strategy('x = f"{bar.__class__}"'), "underscore"),
    "open": (strategy('open("secret.txt").read()'), "open"),
    "exec": (strategy('exec("import os")'), "exec"),
    "eval": (strategy('eval("1")'), "eval"),
    "compile": (strategy('compile("1", "f", "eval")'), "compile"),
    "__import__": (strategy('__import__("os")'), "underscore"),
    "getattr": (strategy('getattr(self, "buy")'), "getattr"),
    "setattr": (strategy('setattr(self, "x", 1)'), "setattr"),
    "delattr": (strategy('delattr(self, "x")'), "delattr"),
    "globals": (strategy("globals()"), "globals"),
    "locals": (strategy("locals()"), "locals"),
    "vars": (strategy("vars(self)"), "vars"),
    "input": (strategy("input()"), "input"),
    "breakpoint": (strategy("breakpoint()"), "breakpoint"),
    "help": (strategy("help(self)"), "help"),
    "type": (strategy("type(bar)"), "type"),
    "memoryview": (strategy('memoryview(b"")'), "memoryview"),
    "shadowed builtin": (strategy("len = 3"), "len"),
    "import os": ("import os\n" + strategy(), "import"),
    "from os import": ("from os import path\n" + strategy(), "import"),
    "import openalgo": ("import openalgo\n" + strategy(), "import"),
    "bt without alias": (
        strategy().replace("import openalgo.backtest as bt", "import openalgo.backtest"),
        "import",
    ),
    "ta under another name": (
        strategy().replace("from openalgo import ta", "from openalgo import ta as t"),
        "import",
    ),
    "numpy": ("import numpy as np\n" + strategy(), "import"),
    "import in a method": (strategy("import os"), "import"),
    "bt.data": (strategy('bt.data.load("SBIN")'), "bt.data"),
    "bt.read_ticks": (strategy('bt.read_ticks("ticks.csv")'), "bt.read_ticks"),
    "bt.live": (strategy("bt.live(Probe)"), "bt.live"),
    "bt.run": (strategy("bt.run"), "bt.run"),
    "bt.backtest": (strategy("bt.backtest(Probe)"), "bt.backtest"),
    "bt.report": (strategy("bt.report"), "bt.report"),
    "bt.calendar_data": (strategy("bt.calendar_data"), "bt.calendar_data"),
    "bt.from_arrays": (strategy("bt.from_arrays"), "bt.from_arrays"),
    "bt.from_signals": (strategy("bt.from_signals"), "bt.from_signals"),
    "bt.optimize": (strategy("bt.optimize(Probe)"), "bt.optimize"),
    "bt.Strategy in a method": (strategy("bt.Strategy.history(self, None, 5)"), "bt.Strategy"),
    "bt.size module attribute": (strategy("x = bt.size.np"), "bt.size.np"),
    "ta module attribute": (strategy('x = ta.np.load("a.npy")'), "ta.np"),
    "ta reading a file": (strategy('x = ta.pd.read_csv("a.csv")'), "ta.pd"),
    "bare bt": (strategy("x = bt"), "bt"),
    "bare ta": (strategy("x = ta"), "ta"),
    "rebinding ta": (strategy("ta = 1"), "ta"),
    "numpy through a value": (strategy('self.close.values.tofile("a.bin")'), "tofile"),
    "file write through history": (strategy('self.history(None, 5).to_csv("a.csv")'), "to_csv"),
    "generator frame": (strategy("x = (y for y in []).gi_frame"), "gi_frame"),
    "lambda hiding open": (strategy('f = lambda: open("x")'), "open"),
    "lambda hiding a dunder": (strategy("f = lambda o: o.__class__"), "underscore"),
    "comprehension hiding getattr": (
        strategy('x = [getattr(self, n) for n in ["buy"]]'),
        "getattr",
    ),
    "dict comprehension hiding eval": (strategy('x = {k: eval(k) for k in ["1"]}'), "eval"),
    "lambda hiding format": (strategy("f = lambda s: s.format(bar)"), "format"),
    "second class": (strategy() + "\n\nclass Other(bt.Strategy):\n    pass\n", "one class"),
    "no class": (HEAD + "X = 1\n", "one class"),
    "not a strategy": (
        HEAD + "class Probe:\n    symbol = 'SBIN'\n    interval = 'D'\n",
        "bt.Strategy",
    ),
    "top level call": (strategy() + '\nprint("hi")\n', "top level"),
    "top level function": (strategy() + "\n\ndef helper():\n    return 1\n", "top level"),
    "top level if": (strategy() + "\nif True:\n    X = 1\n", "top level"),
    "constant that calls": (strategy(top="X = len([1])"), "constant"),
    "decorator": (
        strategy().replace("    def on_bar", "    @staticmethod\n    def on_bar"),
        "decorator",
    ),
    "class decorator": (strategy().replace("class Probe", "@bt.param\nclass Probe"), "decorator"),
    "global": (strategy("global X"), "global"),
    "nonlocal": (strategy(init="def f():\n    nonlocal x"), "nonlocal"),
    "yield": (strategy("yield 1"), "yield"),
    "async": (strategy().replace("def on_bar", "async def on_bar"), "async"),
    "with": (strategy("with self:\n    pass"), "with"),
    "match": (strategy("match bar:\n    case _:\n        pass"), "match"),
    "self rebound": (strategy("self = bar"), "self"),
    "self as a lambda parameter": (strategy("f = lambda self: self"), "self"),
    "method without self": (
        strategy().replace("def on_bar(self, bar)", "def on_bar(this, bar)"),
        "self",
    ),
    "class name loaded": (strategy("Probe.buy(bar)"), "Probe"),
    "api overwritten": (strategy("self.buy = None"), "buy"),
    "api method replaced": (strategy(body="def buy(self):\n    pass"), "buy"),
    "universe": (strategy(body='universe = "C:/secret.csv"'), "universe"),
    "symbols": (strategy(body='symbols = ["SBIN", "INFY"]'), "symbols"),
    "symbol not text": (strategy().replace('"SBIN", "NSE", "D"', 'SYMBOL, "NSE", "D"'), "symbol"),
    "no symbol": (
        strategy().replace('symbol, exchange, interval = "SBIN", "NSE", "D"', 'interval = "D"'),
        "symbol",
    ),
    "unknown attribute": (strategy("x = bar.secret_attribute"), "secret_attribute"),
    "syntax error": (strategy("x = ("), "line"),
    "reordering character": (strategy('x = "a\u202eb"'), "U+202E"),
    "too long": (strategy("x = 1\n" * 4000), "characters"),
}


@pytest.mark.parametrize("name", list(ESCAPES))
def test_every_escape_is_refused_with_a_fixable_message(name: str) -> None:
    code, word = ESCAPES[name]

    problem = refused(code)

    assert word.lower() in problem.lower(), problem


def test_a_refusal_names_the_line() -> None:
    problem = refused(strategy("x = 1\nopen('a')"))

    assert "line 15" in problem.lower(), problem


def test_ordinary_strategy_code_passes() -> None:
    code = strategy(
        "closes = [self.close[-i] for i in range(1, 4)]\n"
        "average = sum(closes) / len(closes)\n"
        "level = math.floor(average)\n"
        "if bar.time.hour == 10 and self.position.is_flat and self.ok(level):\n"
        "    self.buy(size=bt.size.percent(50), stop=bt.pct(2), target=bt.points(5))\n"
        "elif self.position.is_long and self.rsi[-1] > 70:\n"
        "    self.exit()\n"
        "frame = self.history(None, 20)\n"
        "high = frame['high'].max()\n"
        "self.seen.append(round(high, 2))",
        init="self.rsi = self.I(ta.rsi, self.close, 14)\nself.seen = []",
        body='product = "CNC"\ndef ok(self, level):\n    return level > 0 and isinstance(level, int)',
        top="LIMIT = 2 * 10",
    )

    assert check_strategy(code).problem == ""
