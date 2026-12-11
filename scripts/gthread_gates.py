"""Run both gthread gates on the files a change touches, before CI does.

The ``gthread-gates`` CI job runs ``gthread_check_then_act.py`` and
``gthread_sleep_gate.py`` over the whole tree. This runs the same two gates
over the files you name, which is what pre-commit and ``lint_changed.py`` do,
so a new site is found on your machine in a second instead of in CI.

Usage::

    uv run python scripts/gthread_gates.py FILE [FILE ...]   # the files you changed
    uv run python scripts/gthread_gates.py                    # the reviewed lists only
    uv run python scripts/gthread_gates.py --tree             # the whole tree, as CI does
    uv run python scripts/gthread_gates.py --reviewed DIR ... # the reviewed lists in DIR

With files, each gate scans the ones in its scope (the code request threads
run; tests, scripts, ``websocket_proxy/`` and broker streaming adapters are
not) and fails on a site nobody has reviewed, or on a reviewed entry for one
of those files that no longer matches anything. Every run then checks both
reviewed lists for entries that match nothing, which parses only the in-scope
files the lists name. A failure prints the gate's advice: the fix for its shape,
and the exact line to add to the reviewed list when the site is safe as written.

The reviewed lists are ``scripts/gthread_check_then_act_reviewed.txt`` and
``scripts/gthread_sleep_reviewed.txt``. ``--reviewed DIR`` reads the lists of
those names in DIR instead (a missing list is empty), so a repository other
than this one, or a test, is judged by its own lists.

Exit status 1 when either gate fails, 0 otherwise.
"""

from __future__ import annotations

import argparse
import importlib.util
import sys
from pathlib import Path
from types import ModuleType

HERE = Path(__file__).resolve().parent
GATES = ("gthread_check_then_act", "gthread_sleep_gate")


def _load(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(f"_{name}_gate", HERE / f"{name}.py")
    if spec is None or spec.loader is None:
        raise SystemExit(f"cannot load scripts/{name}.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # dataclasses look their module up while it loads
    spec.loader.exec_module(module)
    return module


def gate_arguments(paths: list[str], tree: bool) -> list[list[str]]:
    """The argument lists one gate runs with, in order.

    Args:
        paths: The files a change touches; anything but ``.py`` files is dropped.
        tree: Scan the whole tree instead, failing on stale entries too.

    Returns:
        ``[["--strict"]]`` for the tree; otherwise the scan of the Python files,
        when there are any, then the stale check of the reviewed list.
    """
    if tree:
        return [["--strict"]]
    python_files = [path for path in paths if path.endswith(".py")]
    runs = [[*python_files, "--strict", "--quiet"]] if python_files else []
    runs.append(["--stale"])
    return runs


def run(paths: list[str], tree: bool = False, reviewed: Path | None = None) -> int:
    """Run both gates; 1 when either fails, 0 otherwise.

    Args:
        paths: The files a change touches.
        tree: Scan the whole tree instead.
        reviewed: The folder holding the reviewed lists; ``scripts/`` when None.
    """
    failed = False
    for name in GATES:
        gate = _load(name)
        allowlist = [] if reviewed is None else ["--allowlist", str(reviewed / gate.ALLOWLIST.name)]
        for arguments in gate_arguments(paths, tree):
            failed = gate.main([*arguments, *allowlist]) != 0 or failed
    return 1 if failed else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("paths", nargs="*", help="files the change touches")
    parser.add_argument("--tree", action="store_true", help="scan the whole tree, as CI does")
    parser.add_argument(
        "--reviewed", type=Path, help="the folder holding the reviewed lists (default: scripts/)"
    )
    args = parser.parse_args(argv)
    return run(args.paths, tree=args.tree, reviewed=args.reviewed)


if __name__ == "__main__":
    sys.exit(main())
