"""The benchmark's reports: one run as markdown, and several runs side by side."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any


def _cell(value: Any) -> str:
    if value is None:
        return "-"
    if isinstance(value, float):
        return f"{value:g}"
    return str(value).replace("|", "/").replace("\n", " ")


def markdown(report: Mapping[str, Any]) -> str:
    """One run: the summary, then a row per case with what it missed."""
    summary = report["summary"]
    lines = [
        f"# Trading benchmark: {report['label']}",
        "",
        f"Session {report['session']}, run {report['started']}.",
        "",
        "| passed | tool calls (mean) | input tokens | output tokens | cost USD | median s | p90 s "
        "| quick model turns |",
        "|---|---|---|---|---|---|---|---|",
        f"| {summary['passed']}/{summary['cases']} | {summary['tool_calls']} ({summary['tool_calls_mean']}) "
        f"| {summary['input_tokens']} | {summary['output_tokens']} | {_cell(summary['cost_usd'])} "
        f"| {summary['seconds_median']} | {summary['seconds_p90']} | {_cell(summary.get('quick_turns'))} |",
        "",
        "| case | result | quick model | tools | in | out | s | missed |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for row in report["rows"]:
        lines.append(
            f"| {row['id']} | {'pass' if row['passed'] else 'MISS'} | {_cell(row.get('quick_model'))} "
            f"| {_cell(', '.join(row['tools']))} "
            f"| {row['input_tokens']} | {row['output_tokens']} | {row['seconds']} | {_cell('; '.join(row['misses']))} |"
        )
    return "\n".join(lines) + "\n"


def compare(reports: Sequence[Mapping[str, Any]]) -> str:
    """Several runs, one column each: the summary, then each case's result and tool calls."""
    labels = [report["label"] for report in reports]
    header = "| | " + " | ".join(labels) + " |"
    rule = "|---" * (len(labels) + 1) + "|"
    keys = (
        ("passed", "passed"),
        ("tool calls", "tool_calls"),
        ("input tokens", "input_tokens"),
        ("output tokens", "output_tokens"),
        ("cost USD", "cost_usd"),
        ("median s", "seconds_median"),
        ("p90 s", "seconds_p90"),
        ("quick model turns", "quick_turns"),
    )
    lines = ["# Trading benchmark comparison", "", header, rule]
    for title, key in keys:
        cells = []
        for report in reports:
            value = report["summary"].get(key)
            cells.append(
                f"{value}/{report['summary']['cases']}" if key == "passed" else _cell(value)
            )
        lines.append(f"| {title} | " + " | ".join(cells) + " |")
    lines += ["", header, rule]
    ids = list(dict.fromkeys(row["id"] for report in reports for row in report["rows"]))
    for case_id in ids:
        cells = []
        for report in reports:
            rows = [row for row in report["rows"] if row["id"] == case_id]
            if not rows:
                cells.append("-")
                continue
            passed = sum(1 for row in rows if row["passed"])
            calls = sum(len(row["tools"]) for row in rows) / len(rows)
            cells.append(f"{passed}/{len(rows)} ({calls:g} calls)")
        lines.append(f"| {case_id} | " + " | ".join(cells) + " |")
    return "\n".join(lines) + "\n"
