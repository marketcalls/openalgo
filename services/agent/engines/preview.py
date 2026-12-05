"""The switch that lets engine turns run at all while they are a preview."""

from __future__ import annotations

import os

PREVIEW_ENV = "AGENT_ENGINES_PREVIEW"


def preview_enabled() -> bool:
    """True only when ``AGENT_ENGINES_PREVIEW`` is ``1`` or ``true`` in any case.

    Read on every call, never cached. Off when the variable is missing.
    """
    return os.environ.get(PREVIEW_ENV, "").strip().lower() in ("1", "true")
