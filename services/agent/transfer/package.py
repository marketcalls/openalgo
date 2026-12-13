"""What an agent file holds once read and checked: the one shape every kind of file becomes.

An OpenAlgo export, an older one-bot file, another assistant's export and a
folder of Agent Skills are each read into a :class:`Package`, so the review and
the import see one shape whatever came in. Every text in it is already masked
and every field already passed the rule the same thing made here keeps.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any
from urllib.parse import unquote_plus, urlsplit, urlunsplit

from database import agent_vault
from services.agent import bots, memory

FORMAT = "openalgo.agent"
VERSION = 1
BUILTIN_KEY = "builtin"

#: The most of each thing a file may hold; an export never writes more. A file
#: holds the built-in bot beside the most bots a trader may make.
MAX_BOTS = bots.MAX_BOTS + 1
MAX_HISTORY = 200
MAX_CALLS = 20_000
MAX_CHATS = 2_000
MAX_MESSAGES = 100_000
MAX_MESSAGE_CHARS = 200_000
MAX_WATCHES = 50
MAX_ARCHIVE_LINES = 5_000
MAX_CONNECTORS = 100

KIND_OPENALGO = "openalgo"
KIND_BOT_FILE = "bot_file"
KIND_ASSISTANT = "assistant"
KIND_SKILLS = "skills"
KINDS = (KIND_OPENALGO, KIND_BOT_FILE, KIND_ASSISTANT, KIND_SKILLS)


class FileRefused(ValueError):
    """The file cannot be imported. ``str()`` is the sentence the trader reads."""


def masked(text: str) -> str:
    """``text`` with credential shapes, long hex keys and every saved key's value hidden."""
    return agent_vault.mask(memory.mask(text))


#: What a file holds in place of a value taken out of an address.
HIDDEN = "HIDDEN"
_KEY_NAME = re.compile(r"(?i)key|token|secret|pass|auth|sig|session|credential")


@dataclass(frozen=True)
class Address:
    """An address as a file holds it.

    Attributes:
        url: Empty when even what is left of it looks like a key.
        hidden: Whether anything was taken out, so it needs its real address again.
    """

    url: str
    hidden: bool


def portable_address(url: str) -> Address:
    """``url`` as a file holds it: no login, ``#`` part or key-named parameter, and every
    other parameter's value and every key-like part of its path as :data:`HIDDEN`.

    Security invariant: a value in an address may be the credential (a token
    in a watched page's address, say), and nothing tells which, so none leaves.
    """
    try:
        parts = urlsplit(url.strip())
        port = parts.port
    except ValueError:
        return Address("", bool(url.strip()))
    host = parts.hostname or ""
    if ":" in host:
        host = f"[{host}]"
    path = parts.path.split("/")
    kept_path = [HIDDEN if part and masked(part) != part else part for part in path]
    pairs = [item.split("=", 1) for item in parts.query.split("&") if item]
    query = "&".join(
        f"{pair[0]}={HIDDEN}"
        for pair in pairs
        if len(pair) == 2 and pair[0] and not _KEY_NAME.search(unquote_plus(pair[0]))
    )
    netloc = f"{host}:{port}" if port else host
    cleaned = urlunsplit((parts.scheme, netloc, "/".join(kept_path), query, ""))
    if masked(cleaned) != cleaned:
        return Address("", True)
    hidden = bool(parts.username or parts.password or pairs) or kept_path != path
    return Address(cleaned, hidden)


@dataclass(frozen=True)
class SkillChange:
    """One row of a learned skill's history, as the bot or the trader made it."""

    at: datetime
    actor: str
    summary: str
    before: str | None
    after: str | None


@dataclass(frozen=True)
class LearnedSkill:
    """A learned skill and its history, oldest change first."""

    name: str
    description: str
    body: str
    history: tuple[SkillChange, ...] = ()


@dataclass(frozen=True)
class Routine:
    """A routine's fields, checked by ``routines.checked`` and switched off."""

    name: str
    values: dict[str, Any]


@dataclass(frozen=True)
class Watch:
    """A price watch: a level above or below which the bot comes back to its chat."""

    symbol: str
    exchange: str
    condition: str
    level: float
    note: str
    expires_at: datetime


@dataclass(frozen=True)
class Message:
    role: str
    content: str
    origin: str | None
    created_at: datetime
    tools: list[Any] | None = None


@dataclass(frozen=True)
class Chat:
    title: str | None
    surface: str
    created_at: datetime
    messages: tuple[Message, ...]


@dataclass(frozen=True)
class Call:
    """One line of a bot's journal: a call that changed something, and how it ended."""

    at: datetime
    tool: str
    line: str
    outcome: str
    paper: bool | None
    order_ids: tuple[str, ...]
    chat: str | None


@dataclass(frozen=True)
class Bot:
    """One bot in a file.

    Attributes:
        key: Its name in the file: :data:`BUILTIN_KEY` or ``bot-<n>``.
        builtin: Whether it is the built-in bot, which only merges into the built-in bot.
        profile: name, description, instructions, color, face_color, shape,
            toolkits and connectors, checked as a new bot's are.
        switches: may_trade, paper, skills, automations_on and archived as the
            file has them. Data for the review only; an import never applies them.
        notes: Memory lines for its notes.
        archive: Memory lines for its archive, which only a memory search reads.
        left_out: What of it could not come, each in a sentence.
    """

    key: str
    builtin: bool
    profile: dict[str, Any]
    switches: dict[str, Any] = field(default_factory=dict)
    notes: tuple[str, ...] = ()
    archive: tuple[str, ...] = ()
    skills: tuple[LearnedSkill, ...] = ()
    calls: tuple[Call, ...] = ()
    routines: tuple[Routine, ...] = ()
    watches: tuple[Watch, ...] = ()
    chats: tuple[Chat, ...] = ()
    left_out: tuple[str, ...] = ()

    @property
    def name(self) -> str:
        return str(self.profile.get("name") or "")


@dataclass(frozen=True)
class SkillPack:
    """An uploaded skill: its ``SKILL.md`` and text pages, checked as an upload is."""

    name: str
    description: str
    files: dict[str, str]


@dataclass(frozen=True)
class Connector:
    """A connector as the file lists it: never a key, a token or a test result.
    ``address_hidden`` says its address came with values taken out."""

    key: str
    source: str
    module_slug: str | None
    title: str
    url: str
    description: str
    use_for: str
    header_names: tuple[str, ...]
    auth_method: str | None
    address_hidden: bool = False


@dataclass(frozen=True)
class Package:
    """Everything a file brings, checked.

    Attributes:
        kind: One of :data:`KINDS`.
        label: What the review calls where it came from.
        sha256: The digest of the upload, which finds an earlier import of it.
        settings: Agent settings by key, as data the review offers.
        left_out: What of the file could not come, each in a sentence.
    """

    kind: str
    label: str
    sha256: str
    bots: tuple[Bot, ...] = ()
    packs: tuple[SkillPack, ...] = ()
    connectors: tuple[Connector, ...] = ()
    settings: dict[str, Any] = field(default_factory=dict)
    exported_at: str | None = None
    openalgo_version: str | None = None
    left_out: tuple[str, ...] = ()
