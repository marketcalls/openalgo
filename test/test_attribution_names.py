"""Ported code names its source only where the license requires it.

Each folder under ``third_party/`` holds a ported project's LICENSE and
NOTICE, and the NOTICE's first line is that project's name. The name belongs
in the one-line attribution header of each ported file and in that folder,
and nowhere else: not in other comments, docs, tests or user-facing text.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
HEADER = "Partly ported from "


def _ported_names() -> list[str]:
    names = []
    for notice in sorted((ROOT / "third_party").glob("*/NOTICE")):
        first = notice.read_text(encoding="utf-8").strip().splitlines()[0].strip()
        if first:
            names.append(first)
    return names


def _files_naming(name: str) -> list[str]:
    found = subprocess.run(
        [
            "git",
            "grep",
            "-l",
            "-i",
            "-I",
            "-F",
            name,
            "--",
            ".",
            ":!frontend/dist",
            ":!third_party",
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    return found.stdout.split()


@pytest.mark.skipif(
    shutil.which("git") is None or not (ROOT / ".git").exists(),
    reason="needs a git checkout",
)
@pytest.mark.parametrize("name", _ported_names())
def test_a_ported_project_is_named_only_in_attribution_headers(name):
    stray = []
    for relative in _files_naming(name):
        lines = (ROOT / relative).read_text(encoding="utf-8").splitlines()
        for number, line in enumerate(lines, start=1):
            if name.lower() not in line.lower():
                continue
            if number <= 2 and HEADER + name in line:
                continue
            stray.append(f"{relative}:{number}")
    assert not stray, "named outside an attribution header: " + ", ".join(stray)


def test_every_third_party_folder_names_its_project():
    assert _ported_names(), "third_party/ holds no NOTICE"
