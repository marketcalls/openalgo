"""The fake package's bridge process control: it starts no bridge process."""

from __future__ import annotations

from typing import Any


def _taskkill_tree(pid: int, *_args: object, **_kwargs: object) -> None:
    return None


class ToolCallbackServer:
    def __init__(self, **options: Any) -> None:
        self.options = options
