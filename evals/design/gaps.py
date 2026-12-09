"""The design gaps main already has: a rule, a page and the component breaking it there.

The rule cases fail on main while any gap is open, so they are known failures
and cannot see a new gap. The ``new-gaps`` case can: it fails when a run finds
a component breaking a rule on a page where ``gaps.json`` does not already
list it, and names the component, its file and the rule. The list is recorded
from a full run and shrinks as gaps close:

    python -m evals.design.gaps <report>/design/violations.jsonl --reason "..."
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Iterable, Mapping, Sequence
from datetime import date
from pathlib import Path
from typing import Any

GAPS = Path(__file__).resolve().with_name("gaps.json")
MIN_REASON_CHARS = 12

Gap = tuple[str, str, str]


def owner(item: Mapping[str, Any]) -> str:
    """What a violation is charged to: its axe rule, else the nearest app component, else its element."""
    if item.get("charge"):
        return str(item["charge"])
    owners = item.get("owners") or []
    return str(owners[0]) if owners else f"<{item.get('sel', '?')}>"


def gap(item: Mapping[str, Any]) -> Gap:
    return (str(item["rule"]), str(item["route"]), owner(item))


def gaps_in(flat: Iterable[Mapping[str, Any]]) -> set[Gap]:
    return {gap(item) for item in flat}


def ledger(found: Iterable[Gap], *, reason: str, today: date) -> dict[str, Any]:
    """The gaps file: by rule, then page, the components breaking the rule there."""
    nested: dict[str, dict[str, list[str]]] = {}
    for rule, route, component in sorted(found):
        nested.setdefault(rule, {}).setdefault(route, []).append(component)
    return {"recorded": today.isoformat(), "reason": reason, "gaps": nested}


def parse(raw: Mapping[str, Any]) -> set[Gap]:
    return {
        (rule, route, component)
        for rule, pages in raw.get("gaps", {}).items()
        for route, components in pages.items()
        for component in components
    }


def load(path: Path = GAPS) -> set[Gap] | None:
    """The recorded gaps, or None when none were recorded yet."""
    if not path.exists():
        return None
    return parse(json.loads(path.read_text(encoding="utf-8")))


def read_flat(path: Path) -> list[dict[str, Any]]:
    """The violations a run wrote, one JSON object per line."""
    text = path.read_text(encoding="utf-8") if path.exists() else ""
    return [json.loads(line) for line in text.splitlines() if line.strip()]


def axe_flat(results: Mapping[str, Any]) -> list[dict[str, Any]]:
    """The axe findings as violations, charged to the axe rule that found them."""
    return [
        {
            "rule": "a11y.axe",
            "key": True,
            "route": page["route"],
            "theme": page["theme"],
            "state": "loaded",
            "sel": ", ".join(finding["targets"][:3]),
            "charge": f"axe {finding['id']}",
            "owners": [],
            "files": [],
            "detail": (
                f"{finding['id']} ({finding['impact']}) on {finding['nodes']} elements: "
                f"{finding['help']}"
            ),
            "widths": [1440],
        }
        for page in results.get("axe", [])
        for finding in page["findings"]
    ]


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m evals.design.gaps", description=__doc__)
    parser.add_argument("violations", type=Path, help="violations.jsonl of a full design run")
    parser.add_argument("--results", type=Path, help="its results.json, for the axe findings")
    parser.add_argument("--reason", required=True, help="why the list changes")
    args = parser.parse_args(argv)
    if len(args.reason.strip()) < MIN_REASON_CHARS:
        parser.error("--reason needs a written reason")
    flat = read_flat(args.violations)
    if not flat:
        parser.error(f"{args.violations} holds no violations: run the full design suite first")
    if args.results:
        flat += axe_flat(json.loads(args.results.read_text(encoding="utf-8")))
    found = gaps_in(flat)
    GAPS.write_text(
        json.dumps(ledger(found, reason=args.reason, today=date.today()), indent=1) + "\n",
        encoding="utf-8",
    )
    sys.stdout.write(f"{len(found)} gaps written to {GAPS.name}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
