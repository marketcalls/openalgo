"""What the bot is doing now, for the line under a running answer and for the sidebar.

One :class:`TurnStatus` reads a turn's frames as they pass and says, in plain
words, what the bot is doing. The phrase comes from, in this order:

1. the model's own words for its reasoning: a reasoning summary's heading, or
   the first clause of its thinking;
2. the sentence it wrote just before calling the tool that runs now;
3. a wait the server knows of: the trader's approval, or their answer;
4. the running tool, in the trader's words (:mod:`services.agent.tool_phrases`);
5. nothing, for the page to fill with its own words for the step.

Each source is dropped once what it describes has passed: a tool's end clears
the reasoning and the sentence that led to it. Every phrase is masked like any
text the trader sees. One that names a tool (any tool OpenAlgo has, and any the
turn has called, written with its underscores, without them or with spaces for
them) or reads as code (braces, brackets, backticks, a call, a JSON key, an
assignment, ``key: value`` arguments) is no phrase at all, and the page shows
its own words for the step instead.

A turn starts thinking, which the page shows without being told. Status
frames are live only. A frame that a reasoning or text delta changes
waits at least :data:`FRAME_GAP_S` after the one before; a step that starts or
ends goes out at once. The sidebar hears only the kind of step: a tool or a
wait at once, since it can last minutes with no frame after it, and a return
to thinking or writing at most once a :data:`SIDEBAR_GAP_S`.
"""

from __future__ import annotations

import math
import re
import time
from collections.abc import Callable, Mapping
from typing import Any

from database.agent_vault import mask
from services.agent import events as agent_events
from services.agent.frames import STATUS_PHRASE_MAX, Status, sse
from services.agent.safety.audit import REDACTED, redact_secrets
from services.agent.tool_phrases import PHRASES, tool_phrase

#: Fewest seconds between two status frames that a delta changed.
FRAME_GAP_S = 0.4
#: Fewest seconds between two sidebar pushes for one turn.
SIDEBAR_GAP_S = 1.0
#: Reasoning kept to read a title from, newest last.
REASONING_KEPT = 4000
#: Answer text kept to read the sentence before a tool call from.
NARRATION_KEPT = 600

WAITING_APPROVAL = "Waiting for your approval"
WAITING_ANSWER = "Waiting for your answer"

THINKING, WRITING, WAITING, ASKING = "thinking", "writing", "waiting", "asking"

_STRUCTURAL = frozenset(
    {
        "start",
        "tool_start",
        "tool_end",
        "confirm",
        "engine_request",
        "engine_request_resolved",
        "question",
    }
)
_BOLD_HEADING = re.compile(r"\*\*([^*\n]{2,120})\*\*")
_MARKUP = re.compile(r"[*#>]+")
_CODE = re.compile(r"[{}\[\]`\\]|\w\(|\"\s*:|\w\s*=\s*\S|=>|->|://|</?[A-Za-z]")
_KEY_VALUE = re.compile(
    r"\b[a-z_]+\s*:\s*-?\d|\b\w+\s*:\s*[^\s,;]+\s*[,;]\s*\w+\s*:\s*\S"
)
_SNAKE = re.compile(r"\b(?=\w*_)(?=\w*[a-z])\w+\b")
_CAMEL = re.compile(r"\b[a-z]+[A-Z]\w*\b")
_TOKEN = re.compile(r"[\w.\-]+")
_WORD = re.compile(r"[a-z0-9]+")
#: The most words a tool's name runs to when a phrase spells it out with spaces.
NAME_WORDS_MAX = 5
_SEPARATED = re.compile(r"[_.\-]|[a-z][A-Z]")
_PARAGRAPHS = re.compile(r"\n\s*\n")
_CLAUSE_END = re.compile(r"[.!?;:\n]")
_SENTENCES = re.compile(r"(?<=[.!?])\s+|\n+")


def squashed(name: str) -> str:
    """``name`` in lower case with everything but letters and digits taken out."""
    return re.sub(r"[^a-z0-9]", "", name.lower())


def tool_name_forms(name: str) -> frozenset[str]:
    """How a phrase may write ``name``: squashed, for a name built of several words.

    A one-word name is a word a phrase may use in its own sense.
    """
    return frozenset({squashed(name)}) if _SEPARATED.search(name) else frozenset()


#: Every tool OpenAlgo has, as :func:`squashed` writes it.
REGISTERED_TOOLS: frozenset[str] = frozenset().union(*(tool_name_forms(name) for name in PHRASES))


def unsafe(text: str, tools: frozenset[str] = REGISTERED_TOOLS) -> bool:
    """Whether ``text`` names one of ``tools`` or any identifier, or reads as code."""
    if _CODE.search(text) or _KEY_VALUE.search(text):
        return True
    if _SNAKE.search(text) or _CAMEL.search(text):
        return True
    if any(squashed(token) in tools for token in _TOKEN.findall(text)):
        return True
    return _spells_a_tool(_WORD.findall(text.lower()), tools)


def _spells_a_tool(said: list[str], tools: frozenset[str]) -> bool:
    """Whether some run of words in ``said`` is a tool's name with spaces for its parts."""
    return any(
        "".join(said[start : start + length]) in tools
        for length in range(2, NAME_WORDS_MAX + 1)
        for start in range(len(said) - length + 1)
    )


def words(text: str, tools: frozenset[str] = REGISTERED_TOOLS) -> str:
    """``text`` as a status phrase: masked, no markdown, one line, sentence case, short.

    Empty when it names a tool or reads as code (:func:`unsafe`).
    """
    masked = redact_secrets(mask(text)).replace(REDACTED, "redacted")
    if unsafe(masked, tools):
        return ""
    plain = _MARKUP.sub("", masked)
    plain = " ".join(plain.split()).strip(" .,;:")
    if not plain:
        return ""
    plain = plain[0].upper() + plain[1:]
    if len(plain) > STATUS_PHRASE_MAX:
        cut = plain[: STATUS_PHRASE_MAX - 1].rsplit(" ", 1)[0].rstrip(" ,;:")
        plain = cut + "…"
    return plain


def reasoning_title(text: str, tools: frozenset[str] = REGISTERED_TOOLS) -> str:
    """The model's own heading for what it reasons about now, or ``""``.

    A reasoning summary (Codex, OpenAI) opens each part with a bold heading,
    and the newest one wins. Thinking with no heading (Claude) gives the first
    clause of its newest paragraph that has finished one.
    """
    headings = _BOLD_HEADING.findall(text)
    if headings:
        return words(headings[-1], tools)
    for paragraph in reversed([part.strip() for part in _PARAGRAPHS.split(text)]):
        end = _CLAUSE_END.search(paragraph)
        if end is not None:
            clause = paragraph[: end.start()]
            if unsafe(paragraph, tools):
                return ""
            phrase = words(clause, tools)
            if len(phrase) >= 3:
                return phrase
    return ""


def narration(text: str, tools: frozenset[str] = REGISTERED_TOOLS) -> str:
    """The last sentence the model wrote before a tool call, or ``""``."""
    sentences = [part for part in _SENTENCES.split(text.strip()) if part.strip()]
    return words(sentences[-1], tools) if sentences else ""


class TurnStatus:
    """The live status of one turn, read from its frames as they pass."""

    def __init__(
        self,
        conversation_id: int,
        *,
        clock: Callable[[], float] = time.monotonic,
        publish: Callable[[int, str], None] | None = None,
    ) -> None:
        self._conversation_id = conversation_id
        self._clock = clock
        self._publish = publish
        self._named: frozenset[str] = REGISTERED_TOOLS
        self._reasoning = ""
        self._title = ""
        self._text = ""
        self._narration = ""
        self._waiting: tuple[str, str] | None = None
        self._tools: dict[str, tuple[str, str]] = {}
        self._writing = False
        self._ended = False
        self._sent: tuple[str, str] = ("", THINKING)
        self._sent_at = -math.inf
        self._pushed: str | None = None
        self._pushed_at = -math.inf

    def observe(self, frame: Mapping[str, Any]) -> str | None:
        """Fold one frame in; the status frame to send after it, if one is due."""
        kind = str(frame.get("type") or "")
        self._fold(kind, frame)
        return self._flush(structural=kind in _STRUCTURAL)

    def tick(self) -> str | None:
        """The status frame held back by the gap, once it has passed."""
        return self._flush(structural=False)

    def _fold(self, kind: str, frame: Mapping[str, Any]) -> None:
        if kind in ("done", "error"):
            self._ended = True
        elif kind == "start":
            self._reset()
        elif kind == "reasoning":
            self._reasoning = (self._reasoning + str(frame.get("delta") or ""))[-REASONING_KEPT:]
            self._title = reasoning_title(self._reasoning, self._named)
            self._writing = False
        elif kind == "token":
            self._text = (self._text + str(frame.get("delta") or ""))[-NARRATION_KEPT:]
            self._title = ""
            self._writing = not self._tools
        elif kind == "tool_start":
            name, args = str(frame.get("name") or ""), frame.get("args")
            self._name_tools(name, args)
            self._narration = narration(self._text, self._named)
            self._text = ""
            self._writing = False
            phrase, step = tool_phrase(name, args)
            self._tools[str(frame.get("id") or "")] = (
                "" if unsafe(phrase, self._named) else phrase,
                step,
            )
        elif kind == "tool_end":
            self._tools.pop(str(frame.get("id") or ""), None)
            if not self._tools:
                self._reasoning = self._title = self._narration = ""
        elif kind in ("confirm", "engine_request"):
            self._wait(WAITING_APPROVAL, WAITING)
        elif kind == "question":
            self._wait(WAITING_ANSWER, ASKING)
        elif kind == "engine_request_resolved":
            self._waiting = None

    def _name_tools(self, name: str, args: Any) -> None:
        """Add the tool called, and a connector's own tool it calls, to the names never said."""
        named = [name]
        if isinstance(args, Mapping) and isinstance(args.get("tool"), str):
            named.append(args["tool"])
        self._named = self._named.union(*(tool_name_forms(each) for each in named))

    def _reset(self) -> None:
        self._reasoning = self._title = self._text = self._narration = ""
        self._waiting = None
        self._tools.clear()
        self._writing = False

    def _wait(self, phrase: str, step: str) -> None:
        self._waiting = (phrase, step)
        self._title = self._narration = ""

    def current(self) -> tuple[str, str]:
        """``(phrase, step)`` now; an empty phrase leaves the words to the page."""
        running = next(reversed(self._tools.values()), None)
        step = self._waiting[1] if self._waiting else running[1] if running else THINKING
        if self._title:
            return self._title, step
        if self._narration and running is not None:
            return self._narration, step
        if self._waiting is not None:
            return self._waiting
        if running is not None:
            return running
        return "", WRITING if self._writing else THINKING

    def _flush(self, *, structural: bool) -> str | None:
        if self._ended:
            return None
        now = self._clock()
        status = self.current()
        frame = None
        if status != self._sent and (structural or now - self._sent_at >= FRAME_GAP_S):
            self._sent, self._sent_at = status, now
            frame = sse(Status(phrase=status[0], step=status[1]))
        self._push(now, at_once=structural)
        return frame

    def _push(self, now: float, *, at_once: bool) -> None:
        step = self._sent[1]
        if step == self._pushed:
            return
        if (not at_once or step in (THINKING, WRITING)) and now - self._pushed_at < SIDEBAR_GAP_S:
            return
        self._pushed, self._pushed_at = step, now
        (self._publish or agent_events.status_changed)(self._conversation_id, step)
