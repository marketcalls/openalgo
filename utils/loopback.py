"""The address OpenAlgo's own clients on this machine reach its ``/api/v1`` at."""

from __future__ import annotations

import os

#: Read in this order; the first one set wins.
NAMED = ("MCP_LOOPBACK_URL", "HOST_SERVER")
DEFAULT_PORT = "5000"


def loopback_url() -> str:
    """Where a client on this machine reaches this OpenAlgo, without a trailing slash.

    ``MCP_LOOPBACK_URL`` names it for an unusual topology. Then ``HOST_SERVER``,
    which every install script sets: a native install (``install.sh``,
    ``install-multi.sh``) binds gunicorn to a Unix socket only, so the address
    nginx serves is the only one that answers. Last, the dev server or a
    Docker port mapping on ``127.0.0.1`` at ``FLASK_PORT``.
    """
    for name in NAMED:
        named = (os.getenv(name) or "").strip()
        if named:
            return named.rstrip("/")
    port = (os.getenv("FLASK_PORT") or os.getenv("PORT") or DEFAULT_PORT).strip()
    return f"http://127.0.0.1:{port}"
