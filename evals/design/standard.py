"""The rules DESIGN.md states, read from the document so a failure quotes it.

DESIGN.md names each rule in bold brackets, such as ``**[radius.scale]**``,
before or after the sentence that states it. A case's failure message quotes
that sentence and the section it sits in, so the reviewer reads the rule where
the standard keeps it.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

DESIGN_MD = Path(__file__).resolve().parents[2] / "DESIGN.md"
MAX_CHARS = 260

_MARKER = re.compile(r"\*\*\[([a-z0-9]+(?:\.[a-z0-9-]+)+)\]\*\*")
_HEADING = re.compile(r"^(#{2,3})\s+(.*)$")
_SENTENCE_END = re.compile(r"(?<=[.:;])\s+(?=[A-Z*`])")


@dataclass(frozen=True)
class RuleText:
    section: str
    text: str

    def quote(self) -> str:
        return f"DESIGN.md, {self.section}: {self.text}"


def _paragraphs(lines: list[str]) -> list[tuple[str, str]]:
    """Each paragraph or list item outside tables, with the section heading above it."""
    found: list[tuple[str, str]] = []
    top = sub = ""
    current: list[str] = []

    def close() -> None:
        if current:
            section = f"{top} > {sub}" if sub else top
            found.append((section, " ".join(part.strip() for part in current)))
            current.clear()

    for line in lines:
        heading = _HEADING.match(line)
        if heading:
            close()
            if heading.group(1) == "##":
                top, sub = heading.group(2).strip(), ""
            else:
                sub = heading.group(2).strip()
        elif not line.strip() or line.lstrip().startswith("|"):
            close()
        elif line.lstrip().startswith("- "):
            close()
            current.append(line.lstrip()[2:])
        else:
            current.append(line)
    close()
    return found


def _clean(text: str) -> str:
    text = _MARKER.sub("", text).replace("**", "")
    text = re.sub(r"\s+", " ", text).strip(" .")
    return text if len(text) <= MAX_CHARS else text[: MAX_CHARS - 3].rstrip() + "..."


def _sentence_for(paragraph: str, start: int, end: int) -> str:
    """The sentence a marker belongs to: the one it opens, else the one it closes."""
    after = paragraph[end:]
    following = _SENTENCE_END.split(after.strip(), maxsplit=1)[0]
    if len(_clean(following)) >= 12:
        return following
    before = paragraph[:start]
    sentences = _SENTENCE_END.split(before.strip())
    return sentences[-1] if sentences else before


def rule_texts(markdown: str) -> dict[str, RuleText]:
    """Every bold-bracketed rule of DESIGN.md, with the sentence that states it.

    A rule that opens a paragraph or list item is its definition; a rule named
    inside a sentence is a reference to it, used only when no definition exists.
    """
    defined: dict[str, RuleText] = {}
    mentioned: dict[str, RuleText] = {}
    for section, paragraph in _paragraphs(markdown.splitlines()):
        for match in _MARKER.finditer(paragraph):
            name = match.group(1)
            text = RuleText(section, _clean(_sentence_for(paragraph, match.start(), match.end())))
            opens = not paragraph[: match.start()].strip()
            found = defined if opens else mentioned
            found.setdefault(name, text)
    return {**mentioned, **defined}


def load_rules(path: Path = DESIGN_MD) -> dict[str, RuleText]:
    return rule_texts(path.read_text(encoding="utf-8")) if path.exists() else {}
