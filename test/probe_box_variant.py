"""Probe branch only: the Grok Build launcher with one Windows box variant.

python probe_box_variant.py <grok_build_box.py> --sdk <folder> --runtime <folder> [--login]
with OA_PROBE_VARIANT set to {"lpac": bool, "desktop": bool, "ui": bool, "caps": [names]}.
"""

from __future__ import annotations

import dataclasses
import importlib.util
import json
import os
import sys
from pathlib import Path


def apply(win_box: object, variant: dict) -> None:
    if not variant.get("lpac", True):
        win_box._ALL_APPLICATION_PACKAGES_OPT_OUT = 0
    if not variant.get("ui", True):
        win_box._JOB_UILIMIT_ALL = 0
    if not variant.get("desktop", True):
        close = win_box.close_desktop
        win_box.own_desktop = lambda *_args: None
        win_box.close_desktop = lambda desktop: None if desktop is None else close(desktop)
    names = variant.get("caps") or []
    if names:
        start = win_box.start
        extra = tuple(win_box.capability_sid(name) for name in names)

        def with_more(argv, box, **kwargs):
            more = dataclasses.replace(box, capabilities=(*box.capabilities, *extra))
            return start(argv, more, **kwargs)

        win_box.start = with_more


def main() -> int:
    variant = json.loads(os.environ.pop("OA_PROBE_VARIANT"))
    box_path = Path(sys.argv[1])
    sys.argv = [str(box_path), *sys.argv[2:]]
    spec = importlib.util.spec_from_file_location("openalgo_grok_build_box_probe", box_path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    apply(module.win_box, variant)
    return int(module.main())


if __name__ == "__main__":
    sys.exit(main())
