"""What the browser's two view libraries hold: their components, and each component's parameters."""

from __future__ import annotations

import json
from functools import cache
from pathlib import Path
from typing import Any

from utils.logging import get_logger

__all__ = ["COL", "COMPONENTS_DOC", "DASHBOARD", "library"]

logger = get_logger(__name__)

#: The library's component, action and function names and each component's
#: parameters, written by ``frontend/scripts/generate-openui-prompt.mjs``.
COMPONENTS_DOC = Path(__file__).resolve().parents[2] / "docs" / "prompt" / "openui-components.json"

#: The roots of the two libraries a view is drawn with.
COL = "Col"
DASHBOARD = "Dashboard"


@cache
def _components_doc() -> dict[str, Any]:
    try:
        data = json.loads(COMPONENTS_DOC.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        logger.warning(
            "OpenUI component list %s could not be read (%s); render_ui will refuse every "
            "view until it is regenerated with node frontend/scripts/generate-openui-prompt.mjs",
            COMPONENTS_DOC,
            exc,
        )
        return {}
    return data if isinstance(data, dict) else {}


def library(root: str = COL) -> dict[str, Any]:
    """The root, component names, custom actions and functions, and each component's
    parameters, of the browser library a view rooted at ``root`` is drawn with: the
    dashboard library for ``Dashboard``, the agent library for anything else."""
    data = _components_doc()
    if root == DASHBOARD:
        nested = data.get("dashboard")
        data = nested if isinstance(nested, dict) else {}
    return {
        "root": str(data.get("root") or (DASHBOARD if root == DASHBOARD else COL)),
        "components": [str(name) for name in data.get("components") or []],
        "actions": [str(name) for name in data.get("actions") or []],
        "functions": [str(name) for name in data.get("functions") or []],
        "parameters": dict(data.get("parameters") or {}),
    }
