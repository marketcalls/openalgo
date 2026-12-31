"""The address OpenAlgo's own clients on this machine reach its ``/api/v1`` at."""

from __future__ import annotations

import os
from urllib.parse import urlsplit

#: Read in this order; the first one set wins.
NAMED = ("MCP_LOOPBACK_URL", "HOST_SERVER")
DEFAULT_PORT = "5000"
THIS_MACHINE = ("127.0.0.1", "localhost")


def loopback_url() -> str:
    """Where a client on this machine reaches this OpenAlgo, without a trailing slash.

    ``MCP_LOOPBACK_URL`` names it for an unusual topology. Then ``HOST_SERVER``,
    which every install script sets: a native install (``install.sh``,
    ``install-multi.sh``) binds gunicorn to a Unix socket only, so the address
    nginx serves is the only one that answers. A ``HOST_SERVER`` on this
    machine at another port than a ``FLASK_PORT`` that is set is a desktop
    install that moved its port and kept the default address, so
    ``FLASK_PORT`` wins there. Last, the dev server or a Docker port mapping
    on ``127.0.0.1`` at ``FLASK_PORT``.
    """
    flask_port = (os.getenv("FLASK_PORT") or "").strip()
    for name in NAMED:
        named = (os.getenv(name) or "").strip().rstrip("/")
        if not named:
            continue
        if name == "HOST_SERVER" and _elsewhere_on_this_machine(named, flask_port):
            break
        return named
    port = flask_port or (os.getenv("PORT") or DEFAULT_PORT).strip()
    return f"http://127.0.0.1:{port}"


def _elsewhere_on_this_machine(url: str, port: str) -> bool:
    try:
        parts = urlsplit(url)
        named_port = parts.port or (443 if parts.scheme == "https" else 80)
    except ValueError:
        return False
    return parts.hostname in THIS_MACHINE and port.isdigit() and named_port != int(port)
