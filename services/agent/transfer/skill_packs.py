"""Agent Skills packs in an import: found by their ``SKILL.md``, checked as an upload is.

A folder or zip may hold one skill or many. Each ``SKILL.md`` makes the folder
it sits in one pack, and a file belongs to the nearest such folder above it.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from pathlib import PurePosixPath

from services.agent.skills.loader import SKILL_FILE
from services.agent.skills.uploads import UploadRefused, checked_files, decoded
from services.agent.transfer.package import FileRefused, SkillPack, masked

MAX_PACKS = 100
_NAME_LINE = re.compile(r"(?m)^name:[^\n]*$")
_FRONTMATTER_END = re.compile(r"\n---\s*(\n|$)")


def _roots(paths: list[str]) -> list[str]:
    """The folders holding a ``SKILL.md``, deepest first; ``""`` is the top."""
    roots = {
        str(PurePosixPath(path).parent) for path in paths if PurePosixPath(path).name == SKILL_FILE
    }
    return sorted(("" if root == "." else root for root in roots), key=len, reverse=True)


def _owner(path: str, roots: list[str]) -> str | None:
    for root in roots:
        if not root or path.startswith(f"{root}/"):
            return root
    return None


def pack_of(files: Mapping[str, str], where: str) -> SkillPack:
    """One pack from its files, masked, checked as an upload is.

    Raises:
        FileRefused: It breaks an upload rule; the sentence names the pack.
    """
    try:
        pack = checked_files({path: masked(text) for path, text in files.items()})
    except UploadRefused as refusal:
        raise FileRefused(f"The skill in {where or 'the top folder'}: {refusal}") from None
    return SkillPack(pack.name, pack.description, dict(pack.files))


def packs_in(raw_files: Mapping[str, bytes]) -> list[SkillPack]:
    """Every pack in a folder's or zip's files, by the ``SKILL.md`` each holds.

    Raises:
        FileRefused: There is none, there are too many, two share a name, or one
            breaks an upload rule.
    """
    roots = _roots(list(raw_files))
    if not roots:
        raise FileRefused(
            f"There is no {SKILL_FILE} in it. Choose a skill folder, or a zip of one or more."
        )
    if len(roots) > MAX_PACKS:
        raise FileRefused(f"It holds {len(roots)} skills; an import holds at most {MAX_PACKS}.")
    grouped: dict[str, dict[str, str]] = {root: {} for root in roots}
    for path, raw in raw_files.items():
        root = _owner(path, roots)
        if root is None:
            continue
        inside = path[len(root) + 1 :] if root else path
        try:
            grouped[root][inside] = decoded(path, raw)
        except UploadRefused as refusal:
            raise FileRefused(str(refusal)) from None
    packs = [pack_of(files, root) for root, files in sorted(grouped.items())]
    names = [pack.name for pack in packs]
    doubled = sorted({name for name in names if names.count(name) > 1})
    if doubled:
        raise FileRefused(f"Two skills in it are named {', '.join(doubled)}. Keep one of each.")
    return packs


def renamed(pack: SkillPack, name: str) -> SkillPack:
    """``pack`` under ``name``: its ``SKILL.md`` frontmatter names it so too."""
    text = pack.files[SKILL_FILE]
    end = _FRONTMATTER_END.search(text, 3)
    head, tail = (text[: end.start()], text[end.start() :]) if end else (text, "")
    files = {**pack.files, SKILL_FILE: _NAME_LINE.sub(f"name: {name}", head, count=1) + tail}
    return SkillPack(name, pack.description, files)
