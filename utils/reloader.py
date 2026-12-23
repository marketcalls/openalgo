"""Which process of the development server's reloader does the work."""

from __future__ import annotations

import os


def is_reloader_parent(run_as_script: bool) -> bool:
    """Whether this process only watches files and starts the one that serves.

    Args:
        run_as_script: The caller is ``__main__``. Under a production server
            nothing reloads, whatever ``FLASK_DEBUG`` says.
    """
    debug = os.getenv("FLASK_DEBUG", "False").lower() in ("true", "1", "t")
    return run_as_script and debug and os.environ.get("WERKZEUG_RUN_MAIN") != "true"
