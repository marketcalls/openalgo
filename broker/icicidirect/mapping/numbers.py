"""One parser for every number ICICI Direct sends.

A field the broker did not send, or sent blank or as a dash, is absent (``None``),
never zero. A caller that needs a value decides what the absence means.
"""

import math
from typing import Any


def parse_number(value: Any) -> float | None:
    """Return the value as a finite float, or ``None`` when it is missing or unusable."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        number = float(value)
    elif isinstance(value, str):
        text = value.strip().replace(",", "")
        if text in ("", "-", "NA", "N/A", "None", "null"):
            return None
        try:
            number = float(text)
        except ValueError:
            return None
    else:
        return None
    if not math.isfinite(number):
        return None
    return number
