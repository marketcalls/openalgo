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
