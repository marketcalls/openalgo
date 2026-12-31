"""Scripts that call a running OpenAlgo or a broker's real API are run by hand, never collected.

Collected, such a script reaches whatever answers on 127.0.0.1:5000 on the
machine running the tests, often the trader's own app, where its placeholder
key can trip the invalid-key IP ban; or a broker's API, which CI's runners
reach unreliably.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

TEST_DIR = Path(__file__).resolve().parent

LIVE_TARGET = re.compile(
    r"(127\.0\.0\.1|localhost):5000|https://(api|piconnect|ant|dataservice|apiconnect)\.[a-z]"
)
REAL_CALL = re.compile(
    r"\b(requests|httpx)\.(get|post|head|put|delete|Client|Session)\(|OAClient\("
)
FAKED = re.compile(r"monkeypatch|mock|Mock|respx|@pytest\.fixture|create_app\(|test_client\(")


def _collect_ignore() -> list[str]:
    tree = ast.parse((TEST_DIR / "conftest.py").read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(
            isinstance(target, ast.Name) and target.id == "collect_ignore"
            for target in node.targets
        ):
            return list(ast.literal_eval(node.value))
    raise AssertionError("test/conftest.py has no collect_ignore")


def _calls_a_live_server(source: str) -> bool:
    return bool(LIVE_TARGET.search(source) and REAL_CALL.search(source)) and not FAKED.search(
        source
    )


def test_a_script_that_calls_a_running_app_or_a_broker_is_not_collected() -> None:
    live = sorted(
        path.name
        for path in TEST_DIR.glob("test_*.py")
        if _calls_a_live_server(path.read_text(encoding="utf-8", errors="replace"))
    )
    assert "test_option_greeks_api.py" in live

    ignored = set(_collect_ignore())

    assert [name for name in live if name not in ignored] == []


def test_a_test_that_fakes_its_server_is_still_collected() -> None:
    faked = (
        'import requests\n\ndef test_x(monkeypatch):\n    requests.get("http://127.0.0.1:5000/")\n'
    )
    real = 'import requests\n\ndef test_x():\n    requests.get("http://127.0.0.1:5000/")\n'

    assert not _calls_a_live_server(faked)
    assert _calls_a_live_server(real)
