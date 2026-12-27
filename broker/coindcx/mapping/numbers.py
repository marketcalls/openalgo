import math
from decimal import Decimal, InvalidOperation


def to_number(value):
    """Parse a number from the broker. Returns None for null, blank, "-", NaN
    and infinity, so a field the broker did not send stays absent and is never
    read as 0."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, str):
        value = value.strip()
        if value in ("", "-"):
            return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if math.isnan(number) or math.isinf(number):
        return None
    return number


def to_plain_string(value) -> str:
    """A decimal string with no exponent and no trailing zeros ("0.0001", "5")."""
    try:
        text = format(Decimal(str(value)), "f")
    except (InvalidOperation, ValueError):
        raise ValueError(f"Not a number: {value!r}") from None
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text or "0"
