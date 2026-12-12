"""Regenerate reference/nodes.md from the code that actually runs.

Every fact in the node reference is read out of the validator and the executor
rather than typed, so the reference cannot drift from the contract the way a
hand-maintained table does. Run this after changing a node's fields.

    uv run python .claude/skills/flow-builder/generate_reference.py
"""

import re
import sys
from pathlib import Path

# Run from anywhere: the repo root has to be importable for `services.*`.
ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))

from dotenv import load_dotenv  # noqa: E402

load_dotenv(ROOT / ".env")

from services.flow_node_contracts import (  # noqa: E402
    VALID_EXPIRY_TYPES,
    VALID_LEG_STRIKE_MODES,
)
from services.flow_workflow_validator import (  # noqa: E402
    BRANCHING_NODE_TYPES,
    CONDITIONAL_REQUIRED_FIELDS,
    EITHER_REQUIRED_FIELDS,
    REQUIRED_NODE_FIELDS,
    TRIGGER_NODE_TYPES,
    VALID_ACTIONS,
    VALID_EXCHANGES,
    VALID_NODE_TYPES,
    VALID_OPTION_TYPES,
    VALID_PRICE_TYPES,
    VALID_PRODUCTS,
)

EXECUTOR = ROOT / "services" / "flow_executor_service.py"
OUT = Path(__file__).resolve().parent / "reference" / "nodes.md"

KEY = r'"([a-zA-Z_]+)"'


def executor_names(name: str) -> set[str]:
    """The strings in a module-level tuple or set literal of the executor."""
    src = EXECUTOR.read_text(encoding="utf-8")
    match = re.search(rf"^{name} = [^\n(]*\(\s*\{{?([^)}}]*)", src, re.M)
    if match is None:
        raise SystemExit(f"{name} is not defined in {EXECUTOR.name}; update this script")
    return set(re.findall(KEY, match.group(1)))


TRIGGERS = set(TRIGGER_NODE_TYPES)
GATES = executor_names("GATE_NODE_TYPES")
CONDITIONS = set(BRANCHING_NODE_TYPES) - GATES - TRIGGERS
ORDER_NODES = executor_names("ORDER_NODE_TYPES")
ORDER_CRITICAL_FIELDS = executor_names("ORDER_CRITICAL_FIELDS")


def keys_in(body: str) -> set[str]:
    """The node `data` keys a block of executor code reads, aliases included."""
    keys = set(
        re.findall(rf"get_(?:str|int|float|bool)\(\s*node_data,\s*{KEY}", body)
        + re.findall(rf"node_data\.get\(\s*{KEY}", body)
        # `\b` keeps a leg's own resolver (`leg_values.`) out: its keys belong
        # to each leg, not to the node.
        + re.findall(rf"\bvalues\.(?:text|enum|integer|number|value)\(\s*{KEY}", body)
        + re.findall(rf"_optional_leg_text\(\s*values,\s*{KEY}", body)
        + re.findall(rf"\bcommon_value\(\s*{KEY}", body)
        # A key handed to a helper as an argument rather than read inline:
        # `self._operand(node_data, "leftValue")`.
        + re.findall(rf"self\.\w+\(\s*node_data,\s*{KEY}", body)
    )
    for args in re.findall(r"self\._supplied\(\s*node_data,([^)]*)\)", body):
        keys.update(re.findall(KEY, args))
    for aliases in re.findall(r"\bvalues\.\w+\([^)]*?aliases=\(([^)]*)\)", body):
        keys.update(re.findall(KEY, aliases))
    return keys


def executor_keys() -> dict[str, list[str]]:
    """Which `data` keys each node's executor actually reads."""
    src = EXECUTOR.read_text(encoding="utf-8")
    dispatch = dict(
        re.findall(r'node_type == "([a-zA-Z]+)":\s*\n\s*result = executor\.(\w+)\(', src)
    )
    lines = src.split("\n")
    starts = [
        (i, m.group(1))
        for i, line in enumerate(lines)
        if (m := re.match(r"    def (\w+)\(", line))
    ]
    bodies: dict[str, str] = {}
    for idx, (i, name) in enumerate(starts):
        end = starts[idx + 1][0] if idx + 1 < len(starts) else len(lines)
        bodies[name] = "\n".join(lines[i:end])

    out: dict[str, list[str]] = {}
    for node, method in dispatch.items():
        body = bodies.get(method, "")
        keys = keys_in(body)
        # Follow the helpers the method delegates to. Several order nodes read
        # almost nothing directly: placeOrder, smartOrder and splitOrder all
        # hand `node_data` to `resolve_standard_order`, so scanning only the
        # method body reported action, quantity, product and priceType as read
        # by nothing -- which is the exact warning this reference exists to make
        # trustworthy. One level is enough for every node here.
        for helper in set(re.findall(r'self\.(\w+)\(\s*node_data', body)):
            keys |= keys_in(bodies.get(helper, ""))
        out[node] = sorted(keys)

    # Gates are dispatched as a group, and the group's block reads `inputCount`.
    gate_block = re.search(r"elif node_type in GATE_NODE_TYPES:(.*?)\n    else:", src, re.S)
    gate_keys = keys_in(gate_block.group(1)) if gate_block else set()
    for gate in GATES:
        out[gate] = sorted(set(out.get(gate, ())) | gate_keys)
    return out


def leg_keys() -> list[str]:
    """The keys each entry of an optionsMultiOrder `legs` list is read for."""
    src = EXECUTOR.read_text(encoding="utf-8")
    body = re.search(r"def execute_options_multi_order\(.*?\n    def ", src, re.S)
    if body is None:
        raise SystemExit(f"execute_options_multi_order is not in {EXECUTOR.name}; update this script")
    text = body.group(0)
    keys = set(
        re.findall(rf"\bleg_values\.(?:text|enum|integer|number|value)\(\s*{KEY}", text)
        + re.findall(rf"_optional_leg_text\(\s*leg_values,\s*{KEY}", text)
    )
    for aliases in re.findall(r"\bleg_values\.\w+\([^)]*?aliases=\(([^)]*)\)", text):
        keys.update(re.findall(KEY, aliases))
    return sorted(keys)


def builtin_variables() -> set[str]:
    """The `{{name}}` roots the executor resolves without any node producing them."""
    src = EXECUTOR.read_text(encoding="utf-8")
    body = re.search(r"def _get_builtin_variable\(.*?\n        return builtins", src, re.S)
    if body is None:
        raise SystemExit(f"_get_builtin_variable is not in {EXECUTOR.name}; update this script")
    return set(re.findall(rf"^\s*{KEY}:", body.group(0), re.M))


def kind(node: str) -> str:
    if node in TRIGGERS:
        return "trigger"
    if node in GATES:
        return "gate"
    if node in CONDITIONS:
        return "condition"
    if node in ORDER_NODES:
        return "order"
    return "action"


def main() -> None:
    keys = executor_keys()
    missing_from_executor = sorted(VALID_NODE_TYPES - set(keys) - TRIGGERS - GATES)

    rows = []
    for node in sorted(VALID_NODE_TYPES):
        required = ", ".join(f"`{f}`" for f in REQUIRED_NODE_FIELDS.get(node, ())) or "none"
        read = keys.get(node, [])
        optional = [k for k in read if k not in REQUIRED_NODE_FIELDS.get(node, ())]
        rows.append(
            f"| `{node}` | {kind(node)} | {required} | "
            f"{', '.join(f'`{k}`' for k in optional) or '-'} |"
        )

    conditional = [
        f"- `{node}`: one of {', '.join(f'`{f}`' for f in group)}."
        for node, groups in sorted(EITHER_REQUIRED_FIELDS.items())
        for group in groups
    ]
    for node, selectors in sorted(CONDITIONAL_REQUIRED_FIELDS.items()):
        for selector, options in selectors.items():
            by_fields: dict[tuple[str, ...], list[str]] = {}
            for value, fields in options.items():
                if fields:
                    by_fields.setdefault(fields, []).append(value)
            for fields, values in by_fields.items():
                conditional.append(
                    f"- `{node}`: {', '.join(f'`{f}`' for f in fields)} when `{selector}` "
                    f"is {', '.join(f'`{v}`' for v in values)}."
                )

    body = f"""# Flow node reference

Generated from `services/flow_workflow_validator.py` and
`services/flow_executor_service.py` by `generate_reference.py`. Do not hand-edit:
regenerate it instead, so the table cannot drift from the contract.

**{len(VALID_NODE_TYPES)} node types.** `Required` is what strict validation
always demands at import and activation; some nodes need more in some cases,
listed under **Conditionally required**. `Also read` is every other `data` key
the executor looks at, so it is the complete set of what a node responds to.

## Every node

| Type | Kind | Required | Also read |
|---|---|---|---|
{chr(10).join(rows)}

## Enumerated values

Matching is case-insensitive: a payload sending `buy` is accepted for `BUY`.

| Field | Accepted |
|---|---|
| `action` | {', '.join(f'`{v}`' for v in sorted(VALID_ACTIONS))} |
| `exchange` | {', '.join(f'`{v}`' for v in sorted(VALID_EXCHANGES))} |
| `product` | {', '.join(f'`{v}`' for v in sorted(VALID_PRODUCTS))} |
| `priceType` | {', '.join(f'`{v}`' for v in sorted(VALID_PRICE_TYPES))} |
| `optionType` | {', '.join(f'`{v}`' for v in sorted(VALID_OPTION_TYPES))} |
| `expiryType` | {', '.join(f'`{v}`' for v in sorted(VALID_EXPIRY_TYPES))}, or a `DDMMMYY` date |
| leg `strikeMode` | {', '.join(f'`{v}`' for v in sorted(VALID_LEG_STRIKE_MODES))} |
| `offset` | `ATM`, `ITM1`-`ITM50`, `OTM1`-`OTM50` |

## Leg keys

Each entry of an `optionsMultiOrder` `legs` list is read for
{', '.join(f'`{k}`' for k in leg_keys())}. A leg's `expiry` and `expiryType`
override the node's.

## Conditionally required

{chr(10).join(conditional)}

These rules live in code rather than in a table, so `validate.py` is the check:

- `indicator`: `symbol` and `exchange`, unless `sourceSeries` is set.
- `optionSymbol`, `optionChain`: `expiryDate`, unless `underlying` names an
  expiry or is a `{{{{reference}}}}`.
- `syntheticFuture`: `expiryDate`.
- `variable`: `sourceVariable` for `get` and `stringify`; `value` for `add`,
  `subtract`, `multiply`, `divide` and `parse_json`.
- `orderUpdateTrigger`: `orderId` (a literal, not a reference) or `symbol`.
- `optionsMultiOrder`: a non-empty `legs` when `strategy` is `custom`. Set
  `strategy` explicitly: the importer reads a missing one as `straddle`, the
  executor as `custom`.

## Kinds

- **trigger** ({', '.join(f'`{t}`' for t in sorted(TRIGGERS))}) - a workflow needs
  exactly one, and it is the single execution root. Of these,
  {', '.join(f'`{n}`' for n in sorted(set(BRANCHING_NODE_TYPES) & TRIGGERS))}
  also branches like a condition.
- **condition** - fans out into TRUE and FALSE branches. An edge leaving one
  sets `sourceHandle` to `true` or `false` (`yes` and `no` also work); an edge
  without one runs whatever the result.
- **gate** - waits for every wired input, and for `inputCount` inputs, before
  firing once, then branches like a condition. Edges into `andGate` and
  `orGate` may name a slot as `targetHandle` `input-0`, `input-1` and so on.
- **order** - reaches a broker. An unresolved `{{{{reference}}}}` in an
  order-defining field ({', '.join(f'`{f}`' for f in sorted(ORDER_CRITICAL_FIELDS))})
  fails the node instead of becoming a default. Label fields such as
  `strategyTag` and `outputVariable` are not checked.
- **action** - everything else: data, utility, streaming.

## Nodes with no executor branch

{', '.join(f'`{n}`' for n in missing_from_executor) or 'None.'}

These are handled inline or by the graph walk rather than by a node method.
"""
    OUT.write_text(body, encoding="utf-8")
    print(f"wrote {OUT.relative_to(ROOT)} covering {len(VALID_NODE_TYPES)} node types")


if __name__ == "__main__":
    main()
