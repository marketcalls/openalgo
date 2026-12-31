"""The two first-party device clients, defined in code.

They are public clients (no secret): anybody can send
``client_id=openalgo-mobile``, so the approval page says "This request says it
is OpenAlgo Mobile". What protects the trader is the approval rules, not the
client id. There is no client registration.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from utils.device_auth.scopes import READ_ACCOUNT, READ_CHARTS, READ_MARKET, WRITE_ORDERS

#: Longest device name kept.
DEVICE_NAME_MAX = 40

# ASCII letters, digits, space and -_.()' only. Anything else (a lookalike
# letter from another script, an emoji, a control character) replaces the
# whole name with the client's display name.
_NAME_ALLOWED = re.compile(r"^[A-Za-z0-9 \-_.()']+$")


@dataclass(frozen=True)
class DeviceClient:
    """A first-party app that may sign in with a code."""

    client_id: str
    display_name: str
    default_scopes: tuple[str, ...]


FIRST_PARTY_CLIENTS: dict[str, DeviceClient] = {
    "openalgo-mobile": DeviceClient(
        "openalgo-mobile",
        "OpenAlgo Mobile",
        (READ_MARKET, READ_ACCOUNT, WRITE_ORDERS, READ_CHARTS),
    ),
    "openalgo-tv": DeviceClient(
        "openalgo-tv", "OpenAlgo TV", (READ_MARKET, READ_ACCOUNT, READ_CHARTS)
    ),
}


def get_client(client_id: str | None) -> DeviceClient | None:
    """The first-party client with this id, or None."""
    if not client_id or not isinstance(client_id, str):
        return None
    return FIRST_PARTY_CLIENTS.get(client_id)


def clean_device_name(raw: str | None, client: DeviceClient) -> str:
    """The device's own name for itself, made safe to show.

    Trimmed and capped at 40 characters; a name with any character outside
    ASCII letters, digits, space and ``-_.()'`` (or an empty one) becomes the
    client's display name. Always shown as the device's own words, never as a
    verified fact.
    """
    if not isinstance(raw, str):
        return client.display_name
    name = raw.strip(" ")
    if not name or not _NAME_ALLOWED.match(name):
        return client.display_name
    name = name[:DEVICE_NAME_MAX].rstrip(" ")
    return name or client.display_name


__all__ = [
    "DEVICE_NAME_MAX",
    "FIRST_PARTY_CLIENTS",
    "DeviceClient",
    "clean_device_name",
    "get_client",
]
