"""What an upload is, read into a :class:`~services.agent.transfer.package.Package`.

One file is an OpenAlgo agent zip, a zip of Agent Skills, one ``SKILL.md``, an
older one-bot file, or another assistant's reply. Several files are a chosen
folder of Agent Skills, each with its path inside the folder.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from datetime import date, datetime
from pathlib import PurePosixPath

from services.agent import bot_file
from services.agent.skills.loader import SKILL_FILE
from services.agent.transfer import archive, assistant, package, reader, skill_packs
from services.agent.transfer.package import FileRefused

SKILLS_LABEL = "Agent Skills"


def _sha256(files: Sequence[tuple[str, bytes]]) -> str:
    if len(files) == 1:
        return hashlib.sha256(files[0][1]).hexdigest()
    digest = hashlib.sha256()
    for path, raw in sorted(files):
        digest.update(path.encode("utf-8") + b"\0" + hashlib.sha256(raw).digest())
    return digest.hexdigest()


def _skills(found: dict[str, bytes], sha256: str) -> package.Package:
    packs = tuple(skill_packs.packs_in(found))
    return package.Package(
        kind=package.KIND_SKILLS, label=SKILLS_LABEL, sha256=sha256, packs=packs
    )


def _zip(data: bytes, sha256: str, now: datetime) -> package.Package:
    names = archive.unpacked(data, lambda path: path == "manifest.json")
    if names:
        return reader.openalgo_file(data, sha256, now)
    return _skills(archive.unpacked(data, lambda _path: True), sha256)


def _is_bot_file(data: bytes) -> bool:
    try:
        document = json.loads(data.decode("utf-8-sig"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return False
    return isinstance(document, dict) and document.get("format") == bot_file.FORMAT


def _one(name: str, data: bytes, sha256: str, now: datetime, today: date) -> package.Package:
    if archive.is_zip(data):
        return _zip(data, sha256, now)
    if PurePosixPath(name.replace("\\", "/")).name.lower() == SKILL_FILE.lower():
        return _skills({SKILL_FILE: data}, sha256)
    if _is_bot_file(data):
        return reader.bot_file_v1(data, sha256)
    return assistant.assistant_file(data, sha256, now, today)


def package_of(
    files: Sequence[tuple[str, bytes]], *, now: datetime, today: date
) -> package.Package:
    """The upload read and checked: ``files`` are ``(path, bytes)``, a folder's paths relative.

    Raises:
        FileRefused: Nothing was sent, or what was sent cannot be imported; the
            message says why.
    """
    if not files:
        raise FileRefused("Choose a file to import.")
    sha256 = _sha256(files)
    if len(files) == 1:
        name, data = files[0]
        if len(data) > archive.MAX_UPLOAD_BYTES:
            raise FileRefused(
                f"The file is {len(data):,} bytes; an import is at most "
                f"{archive.MAX_UPLOAD_BYTES:,} bytes."
            )
        return _one(name, data, sha256, now, today)
    return _skills(archive.folder(dict(files)), sha256)
