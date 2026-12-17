"""Expiry dates in the three forms this plugin meets.

- The instrument master and SymToken store ``DD-MMM-YY`` in capitals, for
  example ``27-FEB-25`` (the form the master-contract reference requires).
- ICICI Direct order and position replies send ``27-Feb-2025``.
- Requests carry an ISO 8601 timestamp at 06:00 UTC, for example
  ``2025-02-27T06:00:00.000Z``, the form the Breeze documentation uses.
"""

from datetime import datetime

from broker.icicidirect.api.errors import BreezeError

_PARSE_FORMATS = ("%d-%b-%Y", "%d-%b-%y")
_MASTER_FORMAT = "%d-%b-%y"
_ISO_TIME = "T06:00:00.000Z"


def _parse(value: str) -> datetime:
    text = (value or "").strip()
    for pattern in _PARSE_FORMATS:
        try:
            return datetime.strptime(text, pattern)
        except ValueError:
            continue
    raise BreezeError(f"The expiry date '{value}' is not in a form this server understands.")


def to_master(value: str) -> str:
    """Return ``DD-MMM-YY`` in capitals for any of the accepted forms."""
    return _parse(value).strftime(_MASTER_FORMAT).upper()


def to_breeze_iso(value: str) -> str:
    """Return the ISO 8601 expiry ICICI Direct expects for a contract."""
    return _parse(value).strftime("%Y-%m-%d") + _ISO_TIME


def suffix(value: str) -> str:
    """Return the ``DDMMMYY`` piece of an OpenAlgo derivative symbol, for example ``27FEB25``."""
    return _parse(value).strftime("%d%b%y").upper()
