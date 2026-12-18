"""GitHub issues as data: which cases guard which issue, and which bug classes have a guard and an eval.

``evals/issues/catalog.jsonl``, when present, holds one issue a line, classified
into a bug class. Its fields are read leniently, since the catalog is written
by its own analysis: the issue number from ``number`` or ``issue``, the class
from ``bug_class`` or ``class``, a structural guard from ``guard`` and a named
eval from ``eval``. An issue also counts as having an eval when a case in the
run is linked to it.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any

CATALOG = Path(__file__).resolve().parent.parent / "issues" / "catalog.jsonl"
ISSUE_URL = "https://github.com/marketcalls/openalgo/issues/{number}"


def link(number: int) -> str:
    return f"[#{number}]({ISSUE_URL.format(number=number)})"


def load_catalog(path: Path = CATALOG) -> list[dict[str, Any]] | None:
    """The catalog's records, or None when there is no catalog yet."""
    if not path.exists():
        return None
    records = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            record = json.loads(line)
            if isinstance(record, dict):
                records.append(record)
    return records


def _number(record: Mapping[str, Any]) -> int | None:
    raw = record.get("number", record.get("issue"))
    try:
        return int(raw)
    except (TypeError, ValueError):
        return None


def bug_classes(
    records: Sequence[Mapping[str, Any]], linked: Iterable[int]
) -> list[dict[str, Any]]:
    """Per bug class: its issues, how many have a guard, how many an eval, and how many neither."""
    with_case = set(linked)
    classes: dict[str, dict[str, Any]] = {}
    for record in records:
        number = _number(record)
        name = str(record.get("bug_class") or record.get("class") or "unclassified")
        row = classes.setdefault(
            name, {"bug_class": name, "issues": 0, "guarded": 0, "evaluated": 0, "neither": 0}
        )
        guarded = bool(record.get("guard"))
        evaluated = bool(record.get("eval")) or (number is not None and number in with_case)
        row["issues"] += 1
        row["guarded"] += int(guarded)
        row["evaluated"] += int(evaluated)
        row["neither"] += int(not guarded and not evaluated)
    return sorted(classes.values(), key=lambda row: (-row["neither"], row["bug_class"]))
