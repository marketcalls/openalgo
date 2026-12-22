"""Contracts that keep interactive diagnostics out of pytest collection."""

from __future__ import annotations

import ast
import re
import runpy
from pathlib import Path

import dotenv
import pytest
import requests

ROOT = Path(__file__).resolve().parents[1]
LIVE_SCRIPTS = (
    "test_all_order_types_execution.py",
    "test_analyzer_toggle_restriction.py",
    "test_broker.py",
    "test_greeks_live.py",
    "test_options_multiorder_api.py",
    "test_telegram_charts.py",
)
SCRIPTS_THAT_CHANGE_THE_INSTANCE = (
    "test_all_order_types_execution.py",
    "test_analyzer_toggle_restriction.py",
    "test_options_multiorder_api.py",
    "test_telegram_charts.py",
)


def _assigned_string_list(tree: ast.Module, name: str) -> list[str]:
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(
            isinstance(target, ast.Name) and target.id == name
            for target in node.targets
        ):
            value = ast.literal_eval(node.value)
            assert isinstance(value, list)
            return value
    raise AssertionError(f"{name} assignment not found")


def test_interactive_websocket_service_is_ignored_but_keeps_its_cli_entrypoint(
    monkeypatch,
) -> None:
    conftest_tree = ast.parse((ROOT / "test" / "conftest.py").read_text())
    ignored = _assigned_string_list(conftest_tree, "collect_ignore")
    assert "test_websocket_service.py" in ignored

    script_path = ROOT / "test" / "test_websocket_service.py"
    source = script_path.read_text()
    assert re.search(r"[0-9a-fA-F]{64}", source) is None
    assert 'os.getenv("OPENALGO_API_KEY", "")' in source
    script_tree = ast.parse(source)
    functions = {
        node.name: node
        for node in script_tree.body
        if isinstance(node, ast.FunctionDef)
    }
    assert "main" in functions
    assert [argument.arg for argument in functions["test_ltp"].args.args] == [
        "client",
        "symbols",
    ]
    assert any(
        isinstance(node, ast.If)
        and ast.unparse(node.test) == "__name__ == '__main__'"
        and any(
            isinstance(statement, ast.Expr)
            and isinstance(statement.value, ast.Call)
            and isinstance(statement.value.func, ast.Name)
            and statement.value.func.id == "main"
            for statement in node.body
        )
        for node in script_tree.body
    )

    monkeypatch.delenv("OPENALGO_API_KEY", raising=False)
    namespace = runpy.run_path(str(script_path), run_name="manual_websocket_service")
    messages: list[str] = []
    main_globals = namespace["main"].__globals__
    main_globals["print"] = lambda message="": messages.append(str(message))
    main_globals["WebSocketClient"] = lambda _api_key: (_ for _ in ()).throw(
        AssertionError("manual script constructed a client without an API key")
    )
    main_globals["test_service_layer_functions"] = lambda: (_ for _ in ()).throw(
        AssertionError("manual script ran service calls without an API key")
    )
    namespace["main"]()

    assert any("OPENALGO_API_KEY is required" in message for message in messages)


def test_live_websocket_script_is_ignored_and_has_no_embedded_api_key(
    monkeypatch,
) -> None:
    conftest_tree = ast.parse((ROOT / "test" / "conftest.py").read_text())
    ignored = _assigned_string_list(conftest_tree, "collect_ignore")
    assert "test_websocket.py" in ignored

    script_path = ROOT / "test" / "test_websocket.py"
    source = script_path.read_text()
    assert re.search(r"[0-9a-fA-F]{64}", source) is None
    assert 'os.environ.get("OPENALGO_API_KEY", "")' in source

    monkeypatch.delenv("OPENALGO_API_KEY", raising=False)
    namespace = runpy.run_path(str(script_path), run_name="manual_websocket_test")
    messages: list[str] = []
    main_globals = namespace["main"].__globals__
    main_globals["print"] = lambda message="": messages.append(str(message))
    monkeypatch.setattr(main_globals["sys"], "argv", [str(script_path)])

    def unexpected_run(_coroutine) -> None:
        raise AssertionError("manual script attempted a connection without an API key")

    monkeypatch.setattr(main_globals["asyncio"], "run", unexpected_run)
    namespace["main"]()

    assert any("OPENALGO_API_KEY is required" in message for message in messages)


@pytest.mark.parametrize("script", LIVE_SCRIPTS)
def test_live_script_has_no_embedded_api_key_and_stops_without_one(
    monkeypatch, script
) -> None:
    script_path = ROOT / "test" / script
    source = script_path.read_text(encoding="utf-8")
    assert re.search(r"[0-9a-fA-F]{64}", source) is None
    assert 'os.environ.get("OPENALGO_API_KEY", "")' in source

    def unexpected_request(*_args, **_kwargs):
        raise AssertionError("manual script called the API without an API key")

    monkeypatch.delenv("OPENALGO_API_KEY", raising=False)
    monkeypatch.setattr(requests, "post", unexpected_request)
    with pytest.raises(SystemExit) as stopped:
        runpy.run_path(str(script_path), run_name="__main__")

    assert "OPENALGO_API_KEY is required" in str(stopped.value.code)


@pytest.mark.parametrize("script", SCRIPTS_THAT_CHANGE_THE_INSTANCE)
def test_a_script_that_changes_the_instance_is_never_collected(script) -> None:
    conftest_tree = ast.parse((ROOT / "test" / "conftest.py").read_text())
    assert script in _assigned_string_list(conftest_tree, "collect_ignore")


def test_live_mstock_tests_skip_without_an_api_key(monkeypatch) -> None:
    script_path = ROOT / "test" / "test_mstock.py"
    assert re.search(r"[0-9a-fA-F]{64}", script_path.read_text(encoding="utf-8")) is None

    monkeypatch.delenv("OPENALGO_API_KEY", raising=False)
    monkeypatch.setattr(dotenv, "load_dotenv", lambda *_args, **_kwargs: False)
    namespace = runpy.run_path(str(script_path), run_name="manual_mstock")

    assert namespace["TestMstockBroker"].__unittest_skip__ is True


@pytest.mark.parametrize(
    "script",
    ["test_rate_limits_mock.py", "test_telegram_bot.py", "test_telegram_charts.py"],
)
def test_a_manual_script_is_not_collected_even_when_named(script) -> None:
    conftest_tree = ast.parse((ROOT / "test" / "conftest.py").read_text())
    assert script in _assigned_string_list(conftest_tree, "collect_ignore")

    # collect_ignore does not apply to a file named on the command line.
    script_tree = ast.parse((ROOT / "test" / script).read_text(encoding="utf-8"))
    assert any(
        isinstance(node, ast.Assign)
        and [ast.unparse(target) for target in node.targets] == ["__test__"]
        and ast.unparse(node.value) == "False"
        for node in script_tree.body
    )
    assert any(
        isinstance(node, ast.If) and ast.unparse(node.test) == "__name__ == '__main__'"
        for node in script_tree.body
    )
