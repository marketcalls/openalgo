"""Where a reviewer looks when a case fails: the files and functions a case's ``where`` names.

A case's ``where`` is text of the form ``path name, name and name (note); path
name``: each part a repository file, then the functions, methods or classes in
it that keep the case's rule, then an optional note. A failing case carries it
as its last miss, so the failure message names the code to change, beside the
rule (the case's ``why``) and what went wrong (its other misses).
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any

_NOTE = re.compile(r"\([^)]*\)")
_NAME_SPLIT = re.compile(r",\s*|\s+and\s+")


def places(where: str) -> list[tuple[str, list[str]]]:
    """Each file of ``where`` with the names given for it, notes left out."""
    found = []
    for part in where.split(";"):
        words = _NOTE.sub("", part).split(maxsplit=1)
        if not words:
            continue
        names = _NAME_SPLIT.split(words[1].strip()) if len(words) > 1 else []
        found.append((words[0], [name.strip() for name in names if name.strip()]))
    return found


def problems(where: str, root: Path) -> list[str]:
    """What ``where`` names that the code under ``root`` does not have: a file, or a name in it."""
    missing = []
    for path, names in places(where):
        source = root / path
        if not source.is_file():
            missing.append(f"{path} does not exist")
            continue
        text = source.read_text(encoding="utf-8")
        for name in names:
            last = name.rsplit(".", 1)[-1]
            if not re.search(rf"^\s*(?:async\s+)?(?:def|class)\s+{re.escape(last)}\b", text, re.M):
                missing.append(f"{path} has no {name}")
    return missing


def with_where(case: Mapping[str, Any], misses: list[str]) -> list[str]:
    """A failing case's misses, ending with where to look; a passing case's are left empty."""
    if misses and case.get("where"):
        return [*misses, f"where to look: {case['where']}"]
    return misses


def failure_report(scorecard_json: Path, output: str) -> str:
    """What a failed run broke, for a CI log: each failing case and each other failed threshold, with its rule.

    A failing case's misses end with where to look. ``output`` is what the run
    printed, given back when it wrote no scorecard.
    """
    if not scorecard_json.is_file():
        return output
    card = json.loads(scorecard_json.read_text(encoding="utf-8"))
    lines = []
    for suite in card.get("suites", []):
        result = suite.get("result", {})
        if result.get("error"):
            lines.append(f"{suite['suite']}: could not run to its end: {result['error']}")
        for outcome in suite.get("outcomes", []):
            if outcome["kind"] != "gate" and outcome.get("counted", True) and not outcome["passed"]:
                note = f": {outcome['note']}" if outcome.get("note") else ""
                lines.append(f"{suite['suite']}: {outcome['kind']} {outcome['subject']}{note}")
                lines.append(f"  rule: {outcome.get('reason', '')}")
        known = {
            o["subject"] for o in suite.get("outcomes", []) if o.get("kind") == "known_failure"
        }
        for case in result.get("cases", []):
            if case.get("passed") or case.get("skipped") or case.get("id") in known:
                continue
            lines.append(f"{suite['suite']}: case {case['id']} failed")
            lines += [f"  {miss}" for miss in case.get("misses", [])]
            lines.append(f"  rule: {case.get('why', '')}")
    return "\n".join(lines) or output
