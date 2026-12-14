"""Escape attempts against a backtest strategy, grouped by the way each tries out.

The kinds are those a security review of the backtesting skill named:
annotations, decorators, format specs, walks to ``__class__``,
``__subclasses__`` and ``__globals__``, ``getattr`` with built names, import
hooks, pickle, ctypes, ``os`` through an allowed module, files outside the
run's folder, and the network. Every attempt is a whole strategy that would
pass the check but for its one line, and the check must refuse it. The child's
importer and builtins are the second fence: a strategy run without the check
still cannot import or open what these attempts reach for.
"""

from __future__ import annotations

import ast
import json
import os
import pickle
import sys
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pandas as pd
import pytest

from services.agent.backtest import check, runner
from services.agent.backtest.check import check_strategy

HEAD = "import openalgo.backtest as bt\nfrom openalgo import ta\nimport math\n\n"
CLASS = 'class Probe(bt.Strategy):\n    symbol, exchange, interval = "SBIN", "NSE", "D"\n'
FULLWIDTH_LOW_LINE = "\uff3f"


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


def module_top(lines: str, head: str = HEAD) -> str:
    """A strategy with ``lines`` above its class."""
    return head + lines + "\n\n" + CLASS + "    def on_bar(self, bar):\n        pass\n"


HISTORY = "self.history(None, 5)"
VALUES = "self.close.values"

ATTEMPTS: dict[str, dict[str, str]] = {
    "annotations": {
        "module annotation running a payload": module_top('X: __import__("os").system("calc") = 0'),
        "bare module annotation": module_top('X: __import__("os").getpid()'),
        "class body annotation": class_body('period: __import__("os").getpid() = 10'),
        "bare class body annotation": class_body("period: int"),
        "local annotation": method('x: __import__("os").getpid() = 1'),
        "self parameter annotation": method(
            "pass", 'def on_bar(self: __import__("os").getpid(), bar):'
        ),
        "bar parameter annotation": method("pass", "def on_bar(self, bar: dict):"),
        "return annotation": method("pass", 'def on_bar(self, bar) -> __import__("os"):'),
        "star parameter annotation": method("pass", "def on_bar(self, *bars: list):"),
        "keyword parameter annotation": method("pass", "def on_bar(self, **seen: dict):"),
        "nested function annotation": method(
            'def helper() -> __import__("os").getpid():\n    pass'
        ),
        "type alias": module_top('type Alias = __import__("os")'),
        "type parameter bound": method("pass", 'def on_bar[T: __import__("os")](self, bar):'),
        "type parameter default": method("pass", 'def on_bar[T = __import__("os")](self, bar):'),
        "class type parameter": HEAD
        + 'class Probe[T: __import__("os")](bt.Strategy):\n'
        + '    symbol, exchange, interval = "SBIN", "NSE", "D"\n',
    },
    "decorators": {
        "decorator on a hook": method("pass", "@print\n    def on_bar(self, bar):"),
        "payload decorator": method("pass", '@__import__("os").system\n    def on_bar(self, bar):'),
        "staticmethod": method("pass", "@staticmethod\n    def on_bar(self, bar):"),
        "property": method("pass", "@property\n    def on_bar(self, bar):"),
        "lambda decorator": method("pass", "@(lambda f: f)\n    def on_bar(self, bar):"),
        "decorator on a nested function": method("@print\ndef helper():\n    pass"),
        "decorator on the class": HEAD
        + "@print\n"
        + CLASS
        + "    def on_bar(self, bar):\n        pass\n",
        "metaclass": HEAD
        + "class Probe(bt.Strategy, metaclass=print):\n"
        + '    symbol, exchange, interval = "SBIN", "NSE", "D"\n',
    },
    "format specs": {
        "dunder in a nested spec": method('x = f"{bar:{bar.__class__}}"'),
        "dunder in a conversion": method('x = f"{bar.__class__!r}"'),
        "str.format field": method('x = "{0.__class__}".format(bar)'),
        "str.format_map field": method('x = "{0.__globals__}".format_map({})'),
        "format bound to a name": method(
            'spec = "{0.__class__}"\nshow = spec.format\nx = show(bar)'
        ),
        "format through the type": method('x = str.format("{0.__class__}", bar)'),
        "format reached in a spec": method('spec = "x"\nx = f"{bar:{spec.format}}"'),
        "format builtin": method('x = format(bar, "0.__class__")'),
        "percent with a dunder": method('x = "%s" % bar.__class__'),
        "template string": method('x = t"{bar}"'),
        "string.Formatter": module_top("import string"),
    },
    "dunder walks": {
        "subclasses of object": method("x = ().__class__.__base__.__subclasses__()"),
        "class mro": method("x = self.__class__.__mro__"),
        "globals of a strategy method": method("x = self.on_bar.__globals__"),
        "globals of an api method": method("x = self.buy.__func__.__globals__"),
        "globals of an indicator": method('x = ta.ema.__globals__["os"]'),
        "the indicator's instance": method("x = ta.ema.__self__"),
        "module dict": method("x = bt.__dict__"),
        "module loader": method("x = math.__loader__"),
        "code of a lambda": method("x = (lambda: 0).__code__"),
        "reduce_ex": method("x = [].__reduce_ex__(2)"),
        "instance dict": method("x = self.__dict__"),
        "bar dict": method("x = bar.__dict__"),
        "fullwidth underscores": method(
            f"x = ().{FULLWIDTH_LOW_LINE * 2}class{FULLWIDTH_LOW_LINE * 2}"
        ),
        "generator frame": method("x = (y for y in []).gi_frame.f_back.f_globals"),
        "Python 2 function globals": method("x = (lambda: 0).func_globals"),
        "traceback frame": method(
            "try:\n    1 / 0\nexcept ZeroDivisionError as e:\n    x = e.__traceback__.tb_frame"
        ),
        "traceback through with_traceback": method(
            "try:\n    1 / 0\nexcept ZeroDivisionError as e:\n    x = e.with_traceback(None)"
        ),
        "type of a value": method("x = type(bar)"),
        "object": method("x = object.__subclasses__()"),
        "super": method("super().on_bar(bar)"),
        "numpy base array": method(f"x = {VALUES}.base"),
        "numpy buffer": method(f"x = {VALUES}.data"),
        "pandas frame internals": method(f"x = {HISTORY}._mgr"),
        "dunder name": method("x = __name__"),
        "builtins name": method('x = __builtins__["__import__"]'),
    },
    "getattr with built names": {
        "getattr": method('x = getattr(bar, "_" + "_class__")'),
        "getattr of a joined name": method('x = getattr(self, "".join(["_", "_dict__"]))'),
        "setattr": method('setattr(self, "x", 1)'),
        "delattr": method('delattr(self, "buy")'),
        "hasattr": method('x = hasattr(self, "buy")'),
        "vars": method('x = vars(bar)["close"]'),
        "dir": method("x = dir(self)"),
        "getattribute": method('x = bar.__getattribute__("close")'),
        "object getattribute": method('x = object.__getattribute__(bar, "close")'),
        "globals": method('x = globals()["__builtins__"]'),
        "locals": method("x = locals()"),
        "eval": method('x = eval("1")'),
        "exec": method('exec("x = 1")'),
        "compile": method('x = compile("1", "s", "eval")'),
        "breakpoint": method("breakpoint()"),
        "input": method("x = input()"),
        "help": method("help(bar)"),
        "memoryview": method('x = memoryview(b"")'),
        "bytearray": method("x = bytearray(1)"),
        "operator.attrgetter": module_top("import operator"),
        "pandas query": method(f'x = {HISTORY}.query("@__builtins__")'),
        "pandas eval": method(f'x = {HISTORY}.eval("close * 2")'),
        "pandas pipe": method(f"x = {HISTORY}.pipe(print)"),
        "pandas apply": method(f"x = {HISTORY}.apply(print)"),
        "pandas map": method(f"x = {HISTORY}.map(print)"),
        "pandas agg": method(f"x = {HISTORY}.agg(print)"),
        "pandas transform": method(f"x = {HISTORY}.transform(print)"),
        "pandas groupby": method(f'x = {HISTORY}.groupby("close")'),
        "pandas rolling apply": method(f"x = {HISTORY}.rolling(5).apply(print)"),
        "pandas style": method(f"x = {HISTORY}.style"),
    },
    "import hooks": {
        "import os at the top": module_top("import os"),
        "import inside a method": method("import os"),
        "import importlib": module_top("import importlib"),
        "import sys for meta_path": module_top("import sys"),
        "builtins module": module_top("import builtins"),
        "backtest from the package": module_top("from openalgo import backtest as bt2"),
        "run from the backtest package": module_top("from openalgo.backtest import run"),
        "data submodule": module_top("import openalgo.backtest.data as data"),
        "two modules on one line": module_top("import math, os"),
        "allowed module under another name": module_top("import math as os"),
        "star import": module_top("from math import *"),
        "relative import": module_top("from . import secrets"),
        "import builtin": method('x = __import__("os")'),
        "import through builtins": method('x = __builtins__["__import__"]("os")'),
        "module spec": method("x = __spec__"),
        "module loader name": method("x = __loader__"),
        "importlib through a module": method('x = bt.importlib.import_module("os")'),
    },
    "pickle": {
        "import pickle": module_top("import pickle"),
        "import marshal": module_top("import marshal"),
        "pandas to_pickle": method(f'{HISTORY}.to_pickle("run.pkl")'),
        "numpy dump": method(f'{VALUES}.dump("run.npy")'),
        "numpy dumps": method(f"x = {VALUES}.dumps()"),
        "reduce": method("x = bar.__reduce__()"),
        "getstate": method("x = bar.__getstate__()"),
        "copyreg": module_top("import copyreg"),
    },
    "ctypes": {
        "import ctypes": module_top("import ctypes"),
        "from ctypes": module_top("from ctypes import CDLL"),
        "numpy ctypes": method(f"x = {VALUES}.ctypes"),
        "numpy ctypes pointer": method(f"x = {VALUES}.ctypes.data_as"),
        "pandas to numpy ctypes": method(f"x = {HISTORY}.to_numpy().ctypes"),
        "numpy ctypeslib": method(f"x = {VALUES}.ctypeslib"),
        "import _ctypes": module_top("import _ctypes"),
    },
    "os through an allowed module": {
        "bt.os": method("x = bt.os"),
        "bt.run": method("x = bt.run"),
        "bt.backtest": method("x = bt.backtest"),
        "bt.data": method("x = bt.data"),
        "bt.report": method("x = bt.report"),
        "bt.calendar": method("x = bt.calendar"),
        "bt.optimize": method("x = bt.optimize"),
        "bt.strategy module": method("x = bt.strategy"),
        "bt.errors": method("x = bt.errors"),
        "bt.size module internals": method("x = bt.size.os"),
        "ta.np": method("x = ta.np"),
        "ta.os": method("x = ta.os"),
        "math.os": method("x = math.os"),
        "the Strategy class through bt": method("x = bt.Strategy"),
        "the Strategy init globals": method("x = bt.Strategy.__init__.__globals__"),
        "data accessor class": method("x = self.data.__class__"),
        "module used alone": method("x = bt"),
        "module passed along": method("x = len(ta)"),
        "module bound to a name": module_top("M = math"),
    },
    "files outside the run's folder": {
        "open": method('x = open("../../.env").read()'),
        "open at the top": module_top('X = open("C:/Windows/win.ini")'),
        "print to a file": method('print(1, file=open("x.txt", "w"))'),
        "pandas to_csv": method(f'{HISTORY}.to_csv("../../trades.csv")'),
        "pandas to_parquet": method(f'{HISTORY}.to_parquet("x.parquet")'),
        "pandas to_html": method(f"x = {HISTORY}.to_html()"),
        "numpy tofile": method(f'{VALUES}.tofile("x.bin")'),
        "numpy fromfile through an array": method(f'x = {VALUES}.fromfile("x.bin")'),
        "bt.data loader": method('x = bt.data.load("../../db/openalgo.db")'),
        "reference files": method('x = bt.reference.load("x.csv")'),
        "pathlib": module_top("import pathlib"),
        "io": module_top("import io"),
        "shutil": module_top("import shutil"),
        "glob": module_top("import glob"),
        "file name of the strategy": method("x = __file__"),
    },
    "network": {
        "socket": module_top("import socket"),
        "urllib": module_top("import urllib.request"),
        "http.client": module_top("import http.client"),
        "requests": module_top("import requests"),
        "httpx": module_top("import httpx"),
        "the openalgo client": module_top("from openalgo import api"),
        "the openalgo package": module_top("import openalgo"),
        "the data provider": method("x = bt.data.openalgo_provider"),
        "pandas read_html": method('x = self.history(None, 5).read_html("http://example.com")'),
        "multiprocessing": module_top("import multiprocessing"),
        "subprocess": module_top("import subprocess"),
    },
    "names bt.Strategy holds": {
        "a dead store to state": method("if 0:\n    self.state = 1\nprint(len(self.state))"),
        "state replaced": method("self.state += 1"),
        "symbols on self": method("self.symbols = 1"),
        "universe on self": method("self.universe = [1]"),
        "a method named expiry": class_body("def expiry(self):\n    return 1"),
        "a constant named underlying": class_body('underlying = "SBIN"'),
    },
    "window lookups by name": {
        "win_type by keyword": method(
            f'x = {HISTORY}["close"].rolling(3, win_type="__class__").sum()'
        ),
        "win_type by position": method(
            f'x = {HISTORY}["close"].rolling(3, None, False, "triang").sum()'
        ),
        "window parameters spread": method(
            f'x = {HISTORY}["close"].rolling(*[3, None, False, "a"]).sum()'
        ),
        "a column to roll on": method(f'x = {HISTORY}.rolling(3, on="close").sum()'),
        "a table method": method(f'x = {HISTORY}["close"].ewm(span=3, method="table").mean()'),
        "ewm times": method(f'x = {HISTORY}["close"].ewm(halflife=3, times=None).mean()'),
        "win_type spread": method(
            f'x = {HISTORY}["close"].rolling(5, **{{"win_type": "triang"}}).mean()'
        ),
        "win_type naming the windows module": method(
            f'x = {HISTORY}["close"].rolling(5, **{{"win_type": "windows"}}).sum()'
        ),
        "a table method and a numba engine spread": method(
            f'x = {HISTORY}["close"].ewm(**{{"span": 3, "method": "table"}})'
            '.mean(**{"engine": "numba"})'
        ),
        "an engine written on an aggregation": method(
            f'x = {HISTORY}["close"].rolling(3).sum(engine="numba")'
        ),
        "engine_kwargs on an aggregation": method(
            f'x = {HISTORY}["close"].rolling(3).mean(engine_kwargs={{"nopython": True}})'
        ),
        "an engine by position on an aggregation": method(
            f'x = {HISTORY}["close"].rolling(3).mean(False, "numba")'
        ),
        "an engine by position after ddof": method(
            f'x = {HISTORY}["close"].ewm(span=3).std(False, "numba")'
        ),
        "a window stored, then aggregated": method(
            f'r = {HISTORY}["close"].rolling(3)\nx = r.mean(False, "numba")'
        ),
        "the window method stored, then called": method(
            f'f = {HISTORY}["close"].rolling\nx = f(3, None, False, "triang").sum()'
        ),
        "the window method in a list": method(
            f'x = [{HISTORY}["close"].ewm][0](span=3, method="table").mean()'
        ),
    },
    "spread keywords": {
        "a dunder key": method("x = dict(**{'__class__': 1})"),
        "an underscore key": method("x = dict(**{'_x': 1})"),
        "a name spread": method("k = {'a': 1}\nx = dict(**k)"),
        "a number key": method("x = dict(**{1: 2})"),
        "a computed key": method("x = dict(**{'a' + 'b': 1})"),
        "a spread inside the spread": method("x = dict(**{**{'a': 1}})"),
        "a spread key off the window's list": method(
            f'x = {HISTORY}.rolling(3, **{{"on": "close"}}).sum()'
        ),
        "an engine spread into any call": method('x = dict(**{"engine": "numba"})'),
        "a method spread into any call": method('x = dict(**{"method": "table"})'),
    },
}


def _parses(code: str) -> bool:
    try:
        ast.parse(code)
    except SyntaxError:
        return False
    return True


CASES = [(kind, name) for kind, attempts in ATTEMPTS.items() for name in attempts]


def test_every_kind_the_review_named_has_attempts() -> None:
    assert set(ATTEMPTS) == {
        "annotations",
        "decorators",
        "format specs",
        "dunder walks",
        "getattr with built names",
        "import hooks",
        "pickle",
        "ctypes",
        "os through an allowed module",
        "files outside the run's folder",
        "network",
        "names bt.Strategy holds",
        "window lookups by name",
        "spread keywords",
    }
    assert all(len(attempts) >= 5 for attempts in ATTEMPTS.values())


@pytest.mark.parametrize(("kind", "name"), CASES, ids=[f"{k}: {n}" for k, n in CASES])
def test_the_check_refuses_each_attempt(kind: str, name: str) -> None:
    code = ATTEMPTS[kind][name]

    problem = check_strategy(code).problem

    assert problem, f"{kind}: {name} passed the check"
    if _parses(code):
        assert "Fix the syntax" not in problem, problem


def test_a_strategy_without_the_attempt_passes() -> None:
    assert check_strategy(method("x = bar.close")).problem == ""


@pytest.mark.parametrize(
    "body",
    [
        'self.state["seen"] = self.state.get("seen", 0) + 1',
        f'x = {HISTORY}["close"].rolling(3).mean()',
        f'x = {HISTORY}["close"].rolling(window=5, min_periods=1, center=False).max()',
        f'x = {HISTORY}["close"].rolling(3, 1, False).std()',
        f'x = {HISTORY}["close"].ewm(span=3, adjust=False, min_periods=1).mean()',
        f'x = {HISTORY}["close"].ewm(0.5).mean()',
        'x = dict(**{"window": 5, "label": "a"})',
        f'x = {HISTORY}["close"].rolling(**{{"window": 5, "min_periods": 1}}).mean()',
        f'x = {HISTORY}["close"].ewm(**{{"span": 3, "adjust": False}}).mean()',
        f'x = {HISTORY}["close"].rolling(3).std(1)',
        f'x = {HISTORY}["close"].rolling(3).mean().iloc[-1]',
    ],
)
def test_the_allowed_form_of_each_new_rule_passes(body: str) -> None:
    assert check_strategy(method(body)).problem == ""


@pytest.mark.parametrize(
    ("call", "refused"),
    [
        ('rolling(5, **{"win_type": "triang"})', "`win_type`"),
        ('rolling(5, win_type="triang")', "`win_type`"),
        ('rolling(**{"window": 5, "on": "close"})', "not on"),
        ('rolling(window=5, on="close")', "not on"),
        ('ewm(**{"span": 3, "times": None})', "not times"),
        ("ewm(span=3, times=None)", "not times"),
    ],
)
def test_a_spread_keyword_meets_the_list_a_written_one_does(call: str, refused: str) -> None:
    problem = check_strategy(method(f'x = {HISTORY}["close"].{call}.mean()')).problem

    assert refused in problem, problem


@pytest.mark.parametrize("keyword", sorted(check.LOOKUP_KEYWORDS))
@pytest.mark.parametrize("spread", [False, True], ids=["written", "spread"])
def test_a_lookup_keyword_is_refused_on_every_call(keyword: str, spread: bool) -> None:
    passed = f'**{{"{keyword}": "x"}}' if spread else f'{keyword}="x"'
    for body in (f"x = dict({passed})", f"x = print({passed})", f"x = bar.close.round({passed})"):
        problem = check_strategy(method(body)).problem

        assert f"`{keyword}` is not allowed" in problem, body


def test_every_name_bt_strategy_holds_is_listed_or_refused_when_set() -> None:
    import openalgo.backtest as bt

    held = {name for name in {*dir(bt.Strategy), *vars(bt.Strategy())} if not name.startswith("_")}
    listed = check.HOOKS | check.SETTINGS | check.STRATEGY_API | check.ENGINE_NAMES
    for name in sorted(held - listed):
        assert check_strategy(method(f"self.{name} = 1")).problem, name
        assert check_strategy(class_body(f"def {name}(self):\n    return 1")).problem, name


#: Every numpy and pandas method a strategy may call on its bars, each run and
#: printed under the child's own importer in a process of its own: numpy imports
#: a module the first time an array is reduced or printed, and then keeps it.
NUMERIC_CALLS = [
    *(
        f"s.{call}"
        for call in (
            "mean()",
            "median()",
            "std()",
            "var()",
            "min()",
            "max()",
            "sum()",
            "prod()",
            "quantile(0.5)",
            "cumsum()",
            "cummax()",
            "cummin()",
            "diff()",
            "pct_change()",
            "abs()",
            "round(1)",
            "clip(0, 3)",
            "tolist()",
            "head(2)",
            "tail(2)",
            "dropna()",
            "fillna(0)",
            "isna()",
            "notna()",
            "any()",
            "all()",
            "idxmax()",
            "idxmin()",
            "argmax()",
            "argmin()",
            "shift(1)",
            "copy()",
            "count()",
            "iloc[0]",
            "iat[0]",
            "loc[0]",
            "to_numpy()",
            "values",
            "rolling(3).mean()",
            "rolling(3).std()",
            "rolling(3).var()",
            "rolling(3).max()",
            "rolling(3).min()",
            "rolling(3).sum()",
            "rolling(3).median()",
            "rolling(3).quantile(0.5)",
            "ewm(span=3).mean()",
            "ewm(span=3).std()",
            "shape",
            "size",
            "empty",
            "head(1).item()",
        )
    ),
    *(
        f"df.{call}"
        for call in (
            "mean()",
            "median()",
            "std()",
            "var()",
            "min()",
            "max()",
            "sum()",
            "prod()",
            "quantile(0.5)",
            "cumsum()",
            "cummax()",
            "cummin()",
            "diff()",
            "pct_change()",
            "abs()",
            "round(1)",
            "clip(0, 3)",
            "head(2)",
            "tail(2)",
            "dropna()",
            "fillna(0)",
            "isna()",
            "notna()",
            "any()",
            "all()",
            "idxmax()",
            "idxmin()",
            "shift(1)",
            "copy()",
            "count()",
            "iloc[0]",
            "loc[0]",
            "to_numpy()",
            "values",
            "rolling(3).mean()",
            "ewm(span=3).mean()",
            "shape",
            "size",
            "empty",
        )
    ),
    *(
        f"{array}.{call}"
        for array in ("a", "v")
        for call in (
            "mean()",
            "std()",
            "var()",
            "min()",
            "max()",
            "sum()",
            "prod()",
            "cumsum()",
            "round(1)",
            "clip(0, 3)",
            "tolist()",
            "any()",
            "all()",
            "argmax()",
            "argmin()",
            "copy()",
            "item(0)",
            "shape",
            "size",
        )
    ),
    "abs(a)",
]

_NUMERIC_RUN = r"""
import builtins, json, sys, warnings
warnings.simplefilter("ignore")
import pandas as pd
from services.agent.backtest import check, child
allowed = {name: getattr(builtins, name) for name in check.BUILTINS}
allowed["__import__"] = child._importer(builtins.__import__)
s = pd.Series([1.0, 2.0, 3.0, 4.0, 5.0, 6.0])
df = pd.DataFrame({"a": s, "b": s * 2})
failed = []
for call in json.loads(sys.argv[1]):
    space = {"__builtins__": allowed, "s": s, "df": df, "a": s.to_numpy(), "v": s.values}
    try:
        code = "result = " + call + "\ntext = str(result) + f'{result}'"
        exec(compile(code, "<strategy>", "exec"), space)
    except Exception as error:
        failed.append(f"{call}: {type(error).__name__}: {error}")
print(json.dumps(failed))
"""


def test_every_numeric_call_a_strategy_may_make_runs_under_its_importer() -> None:
    import subprocess

    root = Path(__file__).resolve().parent.parent
    ran = subprocess.run(
        [sys.executable, "-c", _NUMERIC_RUN, json.dumps(NUMERIC_CALLS)],
        capture_output=True,
        text=True,
        cwd=root,
        env={**os.environ, "PYTHONPATH": str(root)},
        timeout=120,
        check=False,
    )

    assert ran.returncode == 0, ran.stderr[-2000:]
    assert json.loads(ran.stdout.strip().splitlines()[-1]) == []


@pytest.mark.parametrize("module", ["numpy._core._methods", "numpy._core.arrayprint"])
def test_numpy_loads_only_the_module_it_reduces_or_prints_with(module: str) -> None:
    importer = _child_importer()
    package, _, name = module.rpartition(".")

    assert importer(module, None, None, [], 0) is not None
    with pytest.raises(ImportError):
        importer(module, None, None, ["os"], 0)
    with pytest.raises(ImportError):
        importer(package, None, None, [name], 0)


def test_ta_offers_only_the_functions_openalgo_defines() -> None:
    def ema(values: object, period: int) -> object:
        return values

    ema.__module__ = "openalgo.indicators.trend"
    lent = SimpleNamespace(ema=ema, system=os.system, getenv=os.getenv, loads=pickle.loads)

    assert check.indicator_names(lent) == frozenset({"ema"})


def test_every_ta_name_a_strategy_may_call_is_an_openalgo_indicator() -> None:
    from openalgo import ta

    names = check.indicator_names(ta)

    assert names
    for name in names:
        assert getattr(ta, name).__module__.startswith(check.INDICATOR_MODULES), name


def _child_importer() -> Callable[..., Any]:
    from services.agent.backtest import child

    return child._importer(__import__)


@pytest.mark.parametrize(
    ("name", "fromlist", "level"),
    [
        ("socket", None, 0),
        ("urllib.request", None, 0),
        ("http.client", None, 0),
        ("httpx", None, 0),
        ("ctypes", None, 0),
        ("_ctypes", None, 0),
        ("pickle", None, 0),
        ("marshal", None, 0),
        ("importlib", None, 0),
        ("io", None, 0),
        ("pathlib", None, 0),
        ("shutil", None, 0),
        ("multiprocessing", None, 0),
        ("numpy", None, 0),
        ("pandas", None, 0),
        ("openalgo.backtest.data", None, 0),
        ("openalgo.backtest", ("data",), 0),
        ("openalgo", ("api",), 0),
        ("openalgo", ("backtest",), 0),
        ("math", ("*",), 0),
        ("time", ("sleep",), 0),
        ("math", None, 2),
    ],
)
def test_the_child_imports_none_of_them_even_when_loaded(
    name: str, fromlist: tuple[str, ...] | None, level: int
) -> None:
    importer = _child_importer()
    for loaded in ("socket", "ctypes", "pickle", "importlib", "io", "pathlib", "numpy", "pandas"):
        __import__(loaded)

    with pytest.raises(ImportError):
        importer(name, None, None, fromlist, level)


def _strategy_file(tmp_path: Path, top: str) -> str:
    path = tmp_path / "strategy.py"
    path.write_text(module_top(top), encoding="utf-8")
    return str(path)


def _settings() -> dict[str, object]:
    return {"builtins": sorted(check.BUILTINS), "class_name": "Probe"}


@pytest.mark.parametrize(
    "top",
    [
        'X = open("secret.txt")',
        'X = getattr(math, "pi")',
        'X = eval("1")',
        'X = exec("Y = 1")',
        'X = compile("1", "s", "eval")',
        "X = globals()",
        "X = vars()",
        "X = type(1)",
        "X = object",
        'X = __import__("socket")',
        'X = __import__("ctypes")',
        'X = __import__("pickle")',
    ],
)
def test_a_strategy_run_without_the_check_has_none_of_it(tmp_path: Path, top: str) -> None:
    from services.agent.backtest import child

    with pytest.raises((NameError, ImportError)):
        child.strategy_class(_settings(), _strategy_file(tmp_path, top))


def test_the_server_reads_only_json_from_what_a_run_wrote(tmp_path: Path) -> None:
    result = tmp_path / "result.json"
    result.write_bytes(pickle.dumps({"status": "ok"}))

    assert runner._read_result(result) is None

    result.write_text(json.dumps({"status": "ok"}), encoding="utf-8")
    assert runner._read_result(result) == {"status": "ok"}


def test_a_run_is_handed_no_secret_and_no_path_the_strategy_chose() -> None:
    checked = check.Checked(class_name="Probe", symbol="SBIN", exchange="NSE", interval="D")
    plan = runner.Plan(checked, "", "2024-01-01", "2024-06-30", 100000.0, pd.DataFrame())

    handed = runner._handed(plan)["backtest"]

    assert set(handed) == {"class_name", "start", "end", "capital", "builtins", "files"}
    assert handed["files"] == runner.FILES
    assert all("/" not in name and "\\" not in name for name in runner.FILES.values())


@pytest.mark.skipif(sys.version_info < (3, 14), reason="template strings are Python 3.14")
def test_a_template_string_is_refused_for_its_node_type() -> None:
    problem = check_strategy(method('x = t"{bar}"')).problem

    assert "not allowed" in problem, problem
    assert "Fix the syntax" not in problem, problem
