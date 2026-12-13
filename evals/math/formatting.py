"""Numbers as an Indian reader writes them, for the frontend formatting case.

Each row is a formatter call with the string the Indian numbering system
gives: the last three digits, then groups of two (1,23,45,678), a minus sign
only on a value that is still negative once rounded, lakh (L) and crore (Cr)
with one decimal in compact form. The strings are written out by hand from
those rules, never produced by the formatter under test.
``python -m evals.math.vectors`` writes them to ``data/formatting.json``.
"""

from __future__ import annotations

from typing import Any

ROWS: tuple[tuple[str, tuple[Any, ...], str], ...] = (
    ("formatIndian", (25752.8, 2), "25,752.80"),
    ("formatIndian", (-110000, 0), "-1,10,000"),
    ("formatIndian", (999, 0), "999"),
    ("formatIndian", (1000, 0), "1,000"),
    ("formatIndian", (99999, 0), "99,999"),
    ("formatIndian", (100000, 0), "1,00,000"),
    ("formatIndian", (9999999, 0), "99,99,999"),
    ("formatIndian", (10000000, 0), "1,00,00,000"),
    ("formatIndian", (12345678.9, 2), "1,23,45,678.90"),
    ("formatIndian", (123456789012, 0), "1,23,45,67,89,012"),
    ("formatIndian", (-999.5, 0), "-1,000"),
    ("formatIndian", (0, 2), "0.00"),
    ("formatIndian", (-0.004, 2), "0.00"),
    ("formatIndian", (-0.4, 0), "0"),
    ("formatPercent", (31.7, 2), "31.70%"),
    ("formatPercent", (-0.001, 2), "0.00%"),
    ("formatStrike", (25750,), "25,750"),
    ("formatStrike", (292.5,), "292.5"),
    ("formatStrike", (100,), "100"),
    ("formatStrike", (100000,), "1,00,000"),
    ("compactIndian", (85000,), "85,000"),
    ("compactIndian", (99999.4,), "99,999"),
    ("compactIndian", (99999.5,), "1.0L"),
    ("compactIndian", (440000,), "4.4L"),
    ("compactIndian", (9940000,), "99.4L"),
    ("compactIndian", (9995000,), "1.0Cr"),
    ("compactIndian", (-15000000,), "-1.5Cr"),
    ("compactIndian", (-0.4,), "0"),
)


def table() -> dict[str, Any]:
    return {
        "about": "Formatter calls with the string Indian numbering gives, written out by hand. Written by python -m evals.math.vectors.",
        "rows": [
            {"function": function, "args": list(args), "expected": expected}
            for function, args, expected in ROWS
        ],
    }
