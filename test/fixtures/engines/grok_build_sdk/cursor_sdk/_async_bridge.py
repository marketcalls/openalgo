"""The fake package's bridge process control: it starts no bridge process."""

from __future__ import annotations


def _taskkill_tree(pid: int, *_args: object, **_kwargs: object) -> None:
    return None
