"""Fresh loopback addresses for every port and bus address OpenAlgo binds or dials.

A test or eval run on a computer where OpenAlgo also runs must never meet it.
The running app's websocket proxy binds the ZeroMQ bus on ``ZMQ_PORT`` and
every publisher connects to it, so a publish from a run left on the default
port reaches the live proxy, and a ``CACHE_INVALIDATE_*`` message there drops
the cached session of the user it names. ``HOST_SERVER`` and ``FLASK_PORT``
name the running app itself, which some services call over HTTP.

:func:`isolate` points each of these at a port nothing else holds. It imports
nothing of OpenAlgo's, so it can run before the first app module is imported,
which is when most of them are read.
"""

from __future__ import annotations

import os
import socket
import threading
from collections.abc import MutableMapping

LOOPBACK = "127.0.0.1"

#: Each port OpenAlgo reads from the environment, with the value it falls back to.
DEFAULT_PORTS: dict[str, int] = {
    "ZMQ_PORT": 5555,
    "WEBSOCKET_PORT": 8765,
    "FLATTRADE_ORDER_RELAY_PORT": 5655,
    "FLASK_PORT": 5000,
}

#: The interfaces the proxy and the app bind, kept on loopback.
HOST_VARIABLES: tuple[str, ...] = ("ZMQ_HOST", "WEBSOCKET_HOST", "FLASK_HOST_IP")

#: Overrides that win over ``HOST_SERVER`` when set; a fresh install sets none.
CLEARED: tuple[str, ...] = ("MCP_LOOPBACK_URL",)

_handed_out: set[int] = set()
_handed_out_lock = threading.Lock()


def free_ports(count: int) -> list[int]:
    """``count`` distinct loopback ports nothing listens on.

    None is a default port, and none was handed out before in this process, so
    two runs in one process never share a bus.
    """
    with _handed_out_lock:
        held: list[socket.socket] = []
        ports: list[int] = []
        try:
            while len(ports) < count:
                probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                held.append(probe)
                probe.bind((LOOPBACK, 0))
                port = int(probe.getsockname()[1])
                if port not in _handed_out and port not in DEFAULT_PORTS.values():
                    ports.append(port)
        finally:
            for probe in held:
                probe.close()
        _handed_out.update(ports)
        return ports


def isolated_addresses() -> dict[str, str]:
    """Every port and bus address on fresh loopback ports, as environment values."""
    ports = dict(zip(DEFAULT_PORTS, free_ports(len(DEFAULT_PORTS)), strict=True))
    app = f"http://{LOOPBACK}:{ports['FLASK_PORT']}"
    return {
        **{name: str(port) for name, port in ports.items()},
        **dict.fromkeys(HOST_VARIABLES, LOOPBACK),
        "HOST_SERVER": app,
        "OPENALGO_HOST": app,
        "WEBSOCKET_URL": f"ws://{LOOPBACK}:{ports['WEBSOCKET_PORT']}",
    }


def isolate(environ: MutableMapping[str, str] | None = None) -> dict[str, str]:
    """Point ``environ`` (``os.environ`` by default) at fresh loopback addresses; returns them.

    Child processes started afterwards inherit them with the rest of the
    environment.
    """
    target = os.environ if environ is None else environ
    for name in CLEARED:
        target.pop(name, None)
    addresses = isolated_addresses()
    target.update(addresses)
    return addresses
