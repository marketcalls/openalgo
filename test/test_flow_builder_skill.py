"""The flow-builder skill's checker agrees with the importer and the executor.

validate.py warns on a `data` key the executor never reads, and the skill tells
an agent to treat those warnings as errors, so a key the executor does read
must never be reported.
"""

import importlib.util
import json
import sys
from collections.abc import Iterator
from pathlib import Path
from types import ModuleType

import pytest

SKILL = Path(__file__).resolve().parents[1] / ".claude" / "skills" / "flow-builder"


@pytest.fixture(scope="module")
def validate() -> Iterator[ModuleType]:
    sys.path.insert(0, str(SKILL))
    spec = importlib.util.spec_from_file_location("flow_builder_validate", SKILL / "validate.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    yield module
    sys.path.remove(str(SKILL))


def _node(node_id: str, node_type: str, **data: object) -> dict[str, object]:
    return {"id": node_id, "type": node_type, "position": {"x": 0, "y": 0}, "data": data}


def _warnings(validate: ModuleType, *nodes: dict[str, object]) -> list[str]:
    warnings: list[str] = validate.unknown_keys(list(nodes), validate.executor_keys())
    return warnings


def test_a_custom_options_strategy_with_an_explicit_expiry_draws_no_warning(
    validate: ModuleType,
) -> None:
    leg = {
        "strikeMode": "OFFSET",
        "offset": "ATM",
        "optionType": "CE",
        "action": "SELL",
        "quantity": 1,
    }
    node = _node(
        "m",
        "optionsMultiOrder",
        strategy="custom",
        underlying="NIFTY",
        quantity=1,
        expiryDate="28OCT25",
        legs=[leg],
    )

    assert _warnings(validate, node) == []


def test_a_single_option_order_with_an_explicit_expiry_draws_no_warning(
    validate: ModuleType,
) -> None:
    node = _node(
        "o", "optionsOrder", underlying="NIFTY", action="BUY", quantity=1, expiryDate="28OCT25"
    )

    assert _warnings(validate, node) == []


def test_basket_pricing_and_modify_aliases_draw_no_warning(validate: ModuleType) -> None:
    basket = _node(
        "b",
        "basketOrder",
        orders="SBIN,NSE,BUY,1",
        product="MIS",
        priceType="LIMIT",
        price=10,
        triggerPrice=0,
    )
    modify = _node(
        "x", "modifyOrder", orderId="1", quantity=2, price=11, triggerPrice=0, pricetype="LIMIT"
    )

    assert _warnings(validate, basket, modify) == []


def test_a_leg_key_written_on_the_node_is_still_reported(validate: ModuleType) -> None:
    node = _node(
        "m",
        "optionsMultiOrder",
        strategy="straddle",
        underlying="NIFTY",
        quantity=1,
        strikeMode="OFFSET",
    )

    warnings = _warnings(validate, node)

    assert len(warnings) == 1
    assert "'strikeMode' is read by nothing" in warnings[0]


def test_a_gate_reads_its_input_count_and_nothing_else(validate: ModuleType) -> None:
    assert _warnings(validate, _node("g", "andGate", inputCount=3)) == []
    assert len(_warnings(validate, _node("g", "notGate", inputCount=1, threshold=2))) == 1


def test_every_builtin_the_executor_resolves_counts_as_produced(validate: ModuleType) -> None:
    node = _node(
        "l",
        "log",
        message="{{session_date}} {{weekday_num}} {{quarter}} {{week_of_year}} {{day_of_year}}",
    )

    assert validate.dangling_references([node]) == []


def test_a_legacy_export_the_importer_migrates_passes(
    validate: ModuleType,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    workflow = {
        "name": "Legacy position exit",
        "nodes": [
            _node("t", "webhookTrigger", label="alert"),
            _node("p", "positionCheck", symbol="SBIN", exchange="NSE", operator="gt", threshold=5),
        ],
        "edges": [{"id": "e1", "source": "t", "target": "p"}],
    }
    path = tmp_path / "legacy.json"
    path.write_text(json.dumps(workflow), encoding="utf-8")
    monkeypatch.setattr(sys, "argv", ["validate.py", str(path)])

    assert validate.main() == 0
    assert "MIGRATED" in capsys.readouterr().out
