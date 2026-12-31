"""A child target for the framework's own tests: ``evals.fixtures.child_world:world_facts``."""

from __future__ import annotations

import json
from pathlib import Path


def world_facts(out: str, port: str) -> None:
    """A child's target: what it sees of the world, then a port held until it is stopped."""
    import os
    import socket
    import time

    try:
        socket.create_connection(("203.0.113.9", 80), timeout=1).close()
        outside = "open"
    except OSError as exc:
        outside = str(exc)
    import dotenv

    facts = {
        "database": os.environ.get("DATABASE_URL"),
        "pepper": os.environ.get("API_KEY_PEPPER"),
        "outside": outside,
        "dotenv_loads": bool(dotenv.load_dotenv()),
    }
    Path(out).write_text(json.dumps(facts), encoding="utf-8")
    listener = socket.socket()
    listener.bind(("127.0.0.1", int(port)))
    listener.listen()
    while True:
        time.sleep(0.2)
