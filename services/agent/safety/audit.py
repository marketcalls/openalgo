"""Append-only audit of every mutating agent tool call.

The `ag_audit` table answers one question after the fact: what did the agent try
to do, what was decided about it, and what came back. Every mutating tool writes
**two rows** - `attempt` before the service is called and `result` after it
returns - plus a `decision` row when a human approves or rejects a paused run.
Two rows rather than one because the interesting failure is the call that never
came back: an attempt with no matching result is a tool that hung or a worker
that died mid-order, and a single row written at the end cannot show that.

Two rules govern this module.

**Nothing secret is ever written.** Tool arguments carry an OpenAlgo API key on
several paths, and a conversation can put a provider key into an argument by
accident. :func:`redact` strips both shapes: argument names that look like
credentials, and values that look like keys regardless of their name. An audit
trail that leaks the key it is auditing is worse than no audit trail.

**A write failure never blocks a trade.** Every entry point swallows its
exception after `logger.exception`. This table is evidence, not a control: the
guard in `safety/risk.py` decides, and losing the paperwork must not stop an
order the operator approved, nor turn a successful order into an error the model
retries. The one thing that would be worse than a missing audit row is a second
unintended order caused by one.
"""

from __future__ import annotations

import base64
import bisect
import functools
import math
import os
import re
import string
from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from enum import Enum
from typing import Any

from utils.logging import get_logger

logger = get_logger(__name__)

PHASE_ATTEMPT = "attempt"
PHASE_RESULT = "result"
PHASE_DECISION = "decision"
#: One line of a spoken conversation, as the speech model transcribed it.
#:
#: Not a tool call, which is why it has its own phase. It is recorded because
#: what was actually said out loud in the room is the thing an operator needs
#: afterwards, and it is not recoverable from the message list: the speech model
#: paraphrases what it is given, so the words heard and the words the agent
#: wrote are different records of the same turn.
PHASE_TRANSCRIPT = "transcript"

REDACTED = "[redacted]"

# Argument names whose value is never written. Matched as substrings of the
# lower-cased key, so `openalgo_api_key`, `X-API-KEY` and `broker_secret` are all
# caught without enumerating them.
_SECRET_KEY_MARKERS: tuple[str, ...] = (
    "api_key",
    "apikey",
    "api-key",
    "secret",
    "token",
    "password",
    "passwd",
    "pwd",
    "credential",
    "authorization",
    "auth_token",
    "cookie",
    "pepper",
    "private",
    "passphrase",
    "totp",
    "jkey",
    "mpin",
)

# Names that contain a marker but are not secrets. Counting tokens and naming an
# instrument are both ordinary things for a tool argument to do, and redacting
# them costs real audit value.
_SAFE_KEY_NAMES: frozenset[str] = frozenset(
    {
        "max_tokens",
        "min_tokens",
        "num_tokens",
        "n_tokens",
        "token_count",
        "total_tokens",
        "input_tokens",
        "output_tokens",
        "prompt_tokens",
        "completion_tokens",
        "reasoning_tokens",
        "cached_tokens",
        "tokens_used",
        "token",
        "tokens",
        "symboltoken",
        "symbol_token",
        "instrument_token",
        "exchange_token",
        "brtoken",
    }
)

# Value shapes that are secrets whatever they are called: a provider key, a
# bearer token, a whole value of long pure hex, which is what every generated key
# in this project looks like (`secrets.token_hex(32)`), and the published
# prefixes of the common services' keys: a JWT, GitHub (`ghp_` and kin,
# `github_pat_`), AWS (`AKIA`, `ASIA`), Slack (`xox?-`), Google (`AIza`), GitLab
# (`glpat-`). Each starts only where a run of its characters starts and never
# gives back what it read, so a scan reads each character a bounded number of
# times, whatever the text; each runs only when the lower-cased text holds one of
# its first letters.
_SECRET_VALUE_PATTERNS: tuple[tuple[tuple[str, ...], re.Pattern[str]], ...] = (
    (("sk-",), re.compile(r"sk-(?<![A-Za-z0-9_-]sk-)[A-Za-z0-9_-]{16,}+")),
    (
        ("bearer",),
        re.compile(r"[Bb](?<![A-Za-z0-9_][Bb])[Ee][Aa][Rr][Ee][Rr][ \t]++[A-Za-z0-9._-]{16,}+"),
    ),
    ((), re.compile(r"\A[0-9a-f]{32,}+\Z", re.IGNORECASE)),
    (
        ("eyj",),
        re.compile(
            r"eyJ(?<![A-Za-z0-9_-]eyJ)[A-Za-z0-9_-]{8,}+\.[A-Za-z0-9_-]{8,}+\.[A-Za-z0-9_-]{8,}+"
        ),
    ),
    (("gh",), re.compile(r"gh(?<![A-Za-z0-9_]gh)[pousr]_[A-Za-z0-9]{20,}+")),
    (("github_pat_",), re.compile(r"github_pat_(?<![A-Za-z0-9_]github_pat_)[A-Za-z0-9_]{20,}+")),
    (("akia", "asia"), re.compile(r"A[KS]IA(?<![A-Za-z0-9]A[KS]IA)[0-9A-Z]{16}(?![0-9A-Za-z])")),
    (("xox",), re.compile(r"xox(?<![A-Za-z0-9_-]xox)[abposr]-[A-Za-z0-9-]{10,}+")),
    (("aiza",), re.compile(r"AIza(?<![A-Za-z0-9_-]AIza)[0-9A-Za-z_-]{35}")),
    (("glpat-",), re.compile(r"glpat-(?<![A-Za-z0-9_-]glpat-)[A-Za-z0-9_-]{20,}+")),
)
# The value of an ``Authorization`` or ``Cookie`` header, which may hold spaces
# (``Basic dXNlcjpwYXNz``, ``a=1; b=2``): to the end of its quotes or its line.
_HEADER_VALUE = re.compile(
    r"(?<![A-Za-z0-9_.-])(?P<lead>(?:proxy-|set-)?+(?:authorization|cookie)[\"']?+[ \t]*+[=:][ \t]*+)"
    r"(?:(?P<quote>[\"'])[^\"'\n]{6,4096}+(?P<close>(?P=quote)?+)|[^\s\"'][^\r\n]{5,4095}+)",
    re.IGNORECASE,
)
_HEADER_HINTS = ("authorization", "cookie")
# A value filled in from a placeholder (``Bearer {{api_token}}``) holds no secret.
_TEMPLATE = "{{"
# A password in an address, ``scheme://user:password@host``: the password goes.
_ADDRESS_PASSWORD = re.compile(r"(?<=://)([^/\s:@]{1,256}+:)[^/\s@]{1,256}+@")
# A run of 40 to 512 base64 or base64url characters; one that mixes upper case,
# lower case and several digits with high entropy is a random key. A shorter run
# is an id, a symbol or a hash; a longer one, or one repeating a character four
# times as encoded binary data does, is data such as an image.
_LONG_RUN = re.compile(r"(?<![A-Za-z0-9+_-])[A-Za-z0-9+_-]{40,512}+(?![A-Za-z0-9+_-])={0,2}")
_REPEATED = re.compile(r"(.)\1{3}")
_RANDOM_BITS_PER_CHAR = 4.2
_RANDOM_DIGITS = 3

# The words one of which a secret's name holds.
_NAME_WORDS: tuple[str, ...] = (
    "key",
    "token",
    "secret",
    "pass",
    "pepper",
    "bearer",
    "credential",
    "auth",
    "cookie",
    "totp",
    "mpin",
    "pwd",
)
# The name of ``name=value``, ``name: value`` or ``"name": "value"`` that holds one
# of those words, read in the lower-cased text. It starts only where a name
# starts, so every character is read a bounded number of times.
_NAME_JOINT = re.compile(
    r"(?<![a-z0-9_.-])"
    rf"(?=[a-z0-9_.-]{{0,63}}?(?:{'|'.join(_NAME_WORDS)}))"
    r"(?P<name>[a-z_][a-z0-9_.-]{0,63}+)[\"']?+[ \t]*+[=:][ \t]*+"
)
# How many names a text may hold before each of their places is checked on its own.
_MAX_NAMES = 64
_NAME_EDGE = r"(?![A-Za-z0-9_.-])[\"']?+[ \t]*+[=:][ \t]*+"
# A value long enough to hide, quoted or not.
_LONG_ENOUGH = r"(?=[\"'][^\"'\n]{6}|[^\s\"'&,;]{6})"
# Its value; a quoted one may run to the end of the line unclosed, as a piece of a
# longer output can.
_VALUE = re.compile(
    r"(?P<quote>[\"'])(?P<quoted>[^\"'\n]{1,4096}+)(?P<end>(?P=quote)?)"
    r"|(?P<bare>[^\s\"'&,;]{1,4096}+)"
)
_ASCII_LOWER = str.maketrans(string.ascii_uppercase, string.ascii_lowercase)
_SEGMENTS = re.compile(r"[_.\-\s]+")
_CAMEL = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")
# Name segments that are a secret wherever they stand in a name, or that a whole
# name run together is (``jKey``, ``apiKey``).
_SECRET_SEGMENTS: frozenset[str] = frozenset(
    {
        "password",
        "passwd",
        "passphrase",
        "pwd",
        "pepper",
        "bearer",
        "credential",
        "credentials",
        "authorization",
        "cookie",
        "totp",
        "mpin",
        "jkey",
        "apikey",
        "appkey",
        "secretkey",
        "privatekey",
        "accesskey",
        "apisecret",
        "apisecretkey",
        "clientsecret",
        "encrykey",
    }
)
# ``<kind>_key`` and ``<kind>_secret`` that are secrets; ``primary_key``,
# ``instrument_key`` and ``secret_sauce`` are not. An upper-case name ending in
# ``_KEY``, as an environment variable is named, is one too.
_KEY_KINDS: frozenset[str] = frozenset(
    {
        "api",
        "app",
        "secret",
        "private",
        "access",
        "encryption",
        "encry",
        "signing",
        "master",
        "client",
        "session",
        "auth",
        "consumer",
        "license",
        "subscription",
        "totp",
        "feed",
        "hsm",
        "socket",
        "fin",
        "id",
    }
)
_SECRET_KINDS: frozenset[str] = frozenset(
    {"api", "app", "client", "consumer", "shared", "webhook", "signing", "jwt", "oauth", "partner"}
)
# What ``<kind>_token`` or ``<kind>token`` names when it is data, not a credential:
# an instrument (``instrument_token``, ``symboltoken``, ``fytoken``), a page of
# results, a count. Every other token a name ends in is a credential
# (``access_token``, ``susertoken``, ``jwtToken``, ``enctoken``).
_DATA_TOKEN_KINDS: frozenset[str] = frozenset(
    {
        "instrument",
        "symbol",
        "sym",
        "exchange",
        "exc",
        "exch",
        "fy",
        "br",
        "source",
        "underlying",
        "scrip",
        "input",
        "page",
        "next",
        "prev",
        "previous",
        "cursor",
        "continuation",
        "pagination",
        "sync",
        "max",
        "min",
        "num",
        "total",
        "output",
        "prompt",
        "completion",
        "reasoning",
        "cached",
    }
)
_DATA_TOKEN_ENDS = tuple(sorted(_DATA_TOKEN_KINDS, key=len, reverse=True))
# The last segment of a name that describes a secret rather than holding it:
# ``SESSION_COOKIE_NAME``, ``API_KEY_FILE``, ``token_expiry``.
_ABOUT_A_SECRET: frozenset[str] = frozenset(
    {"name", "names", "file", "path", "dir", "url", "type", "expiry", "expires", "length"}
)
_SECRET_NAME = "secret"
_TOKEN_NAME = "token"
# An instrument's own value: its number, its symbol (``NIFTY24DEC24500CE``) or its
# exchange and id (``NSE_EQ|INE002A01018``), the last carrying its exchange with it.
_INSTRUMENT_ID = re.compile(r"\d++|[A-Z][A-Z0-9_]*+\|[A-Z0-9_-]++|[A-Z0-9][A-Z0-9&_:-]{0,29}+")
_EXCHANGE_AND_ID = re.compile(r"[A-Z][A-Z0-9_]*+\|[A-Z0-9_-]++")
# A field naming an instrument's symbol or exchange, beside which a bare ``token``
# is that instrument's number.
_INSTRUMENT_FIELD_NAME = r"(?:trading_?symbol|symbol|exchange(?:_?segment)?|exch(?:_seg)?|segment)"
_INSTRUMENT_FIELD = re.compile(
    rf"(?<![A-Za-z0-9_]){_INSTRUMENT_FIELD_NAME}(?![A-Za-z0-9_])[\"']?+[ \t]*+[=:]", re.IGNORECASE
)
_INSTRUMENT_KEY = re.compile(_INSTRUMENT_FIELD_NAME, re.IGNORECASE)
_LINE_END = re.compile(r"\n")
_OPENING = re.compile(r"\{")
_CLOSING = re.compile(r"\}")
_LINE_BREAK = re.compile(r"[\r\n]")
_DROP_LINE_BREAKS = str.maketrans("", "", "\r\n")
_NEVER = "(?!)"
# A value that stands for a secret rather than being one: ``YOUR_API_KEY``,
# ``$BROKER_API_KEY``, ``${APP_KEY}``, ``<your key>``.
_PLACEHOLDER = re.compile(r"[A-Z]++(?:_[A-Z]++)++|\$\{?[A-Za-z_][A-Za-z0-9_]*+\}?|<[^<>]*+>")
# The shortest named value hidden; a shorter one is a flag, a count or a word.
_MIN_NAMED_VALUE = 6
# The shortest value of OpenAlgo's environment that is hidden wherever it
# appears, with at least two kinds of character among lower case, upper case,
# digits and the rest; a shorter or plainer one is too likely to be an ordinary
# word or number (``password``, an eight-digit order number).
_MIN_ENVIRONMENT_SECRET = 12
_MIN_ENVIRONMENT_KINDS = 2
# How far past the length kept an audited string is redacted before it is cut,
# so a secret the cut would split is still whole when it is matched.
_REDACT_MARGIN = 8192

# Bounds. An audit row is a record, not a transcript: a tool that was handed a
# 200KB payload must not put 200KB into the database on every call.
_MAX_STRING = 2000
_MAX_ITEMS = 200
_MAX_DEPTH = 6
_MAX_ORDER_IDS = 100

# Compared against the lower-cased key, so `orderId`, `OrderID` and `orderid`
# all match the one entry.
_ORDER_ID_KEYS: frozenset[str] = frozenset(
    {"orderid", "order_id", "norenordno", "nestordernumber", "broker_orderid"}
)


def is_secret_key(key: str) -> bool:
    """Whether an argument name means the value must not be stored."""
    lowered = key.strip().lower()
    if lowered in _SAFE_KEY_NAMES:
        return False
    return any(marker in lowered for marker in _SECRET_KEY_MARKERS)


@functools.lru_cache(maxsize=4096)
def secret_name_kind(name: str) -> str | None:
    """``"secret"`` when a value called ``name`` is a secret, ``"token"`` for a bare
    ``token``, a secret unless it is an instrument's number beside its symbol or
    exchange, and None when the name holds no secret.

    Matched on whole segments of the name (``_``, ``-``, ``.`` and camelCase), so
    ``secret_sauce``, ``primary_key``, ``instrument_token``, ``next_page_token``
    and ``fytoken`` keep their values.
    """
    segments = [part.lower() for part in _SEGMENTS.split(_CAMEL.sub("_", name)) if part]
    if not segments or name == "PWD" or segments[-1] in _ABOUT_A_SECRET:
        return None
    if "".join(segments) in _SECRET_SEGMENTS or any(p in _SECRET_SEGMENTS for p in segments):
        return _SECRET_NAME
    pairs = list(zip(segments, segments[1:], strict=False))
    if any(part == "key" and kind in _KEY_KINDS for kind, part in pairs):
        return _SECRET_NAME
    if any(part == "secret" and kind in _SECRET_KINDS for kind, part in pairs):
        return _SECRET_NAME
    last = segments[-1]
    if last in ("secret", "pass") or (last == "key" and len(segments) > 1 and name.isupper()):
        return _SECRET_NAME
    if last == _TOKEN_NAME:
        if len(segments) == 1:
            return _TOKEN_NAME
        return None if segments[-2] in _DATA_TOKEN_KINDS else _SECRET_NAME
    if last.endswith(_TOKEN_NAME):
        return None if last[: -len(_TOKEN_NAME)].endswith(_DATA_TOKEN_ENDS) else _SECRET_NAME
    return None


def _holds_secret(value: str) -> bool:
    return (
        len(value) >= _MIN_NAMED_VALUE
        and not value.startswith(REDACTED)
        and _TEMPLATE not in value
        and _PLACEHOLDER.fullmatch(value) is None
    )


def _instrument_number(value: str, beside_its_fields: Callable[[], bool]) -> bool:
    """Whether a bare ``token``'s ``value`` is an instrument's: an exchange and id, or
    a number or symbol beside that instrument's symbol or exchange field."""
    if _EXCHANGE_AND_ID.fullmatch(value):
        return True
    return _INSTRUMENT_ID.fullmatch(value) is not None and beside_its_fields()


class _InstrumentFields:
    """Where a text's symbol and exchange fields stand, to tell whether a place shares
    a line or an object with one. Read once, then each question costs a few searches."""

    def __init__(self, text: str) -> None:
        self._length = len(text)
        self._fields = [found.start() for found in _INSTRUMENT_FIELD.finditer(text)]
        self._lines: list[int] = []
        self._openings: list[int] = []
        self._closings: list[int] = []
        if self._fields:
            self._lines = [found.start() for found in _LINE_END.finditer(text)]
            self._openings = [found.start() for found in _OPENING.finditer(text)]
            self._closings = [found.start() for found in _CLOSING.finditer(text)]

    def beside(self, at: int) -> bool:
        if not self._fields:
            return False
        if self._any_between(*self._around(self._lines, self._lines, at)):
            return True
        before = bisect.bisect_left(self._openings, at)
        after = bisect.bisect_left(self._closings, at)
        if before == 0 or after == len(self._closings):
            return False
        return self._any_between(self._openings[before - 1], self._closings[after])

    def _around(self, starts: list[int], ends: list[int], at: int) -> tuple[int, int]:
        before = bisect.bisect_left(starts, at)
        after = bisect.bisect_left(ends, at)
        start = starts[before - 1] if before else 0
        return start, ends[after] if after < len(ends) else self._length

    def _any_between(self, start: int, end: int) -> bool:
        first = bisect.bisect_left(self._fields, start)
        return first < len(self._fields) and self._fields[first] < end


def _alternation(names: Iterable[str]) -> str:
    ordered = sorted(names, key=len, reverse=True)
    return f"(?i:{'|'.join(re.escape(name) for name in ordered)})" if ordered else _NEVER


@functools.lru_cache(maxsize=256)
def _named_scan(names: frozenset[str]) -> re.Pattern[str]:
    """The places of the ``names``, in any case, whose values are long enough to hide."""
    return re.compile(
        rf"(?<![A-Za-z0-9_.-])(?P<name>{_alternation(names)}){_NAME_EDGE}{_LONG_ENOUGH}"
    )


def _scan_for(text: str, lowered: str) -> tuple[re.Pattern[str], str] | None:
    """The scan for the names in ``text`` that may hold a secret, and the text it reads,
    or None when none can. The names are gathered first, so a text of few names is
    scanned for those alone; one of many is checked at each place."""
    names = set(_NAME_JOINT.findall(lowered))
    if len(names) > _MAX_NAMES:
        return _NAME_JOINT, lowered
    named = {
        name
        for name in names
        if secret_name_kind(name) is not None or text.count(name) != lowered.count(name)
    }
    return (_named_scan(frozenset(named)), text) if named else None


def _hide_named_values(text: str, lowered: str) -> str:
    """``text`` with the value of every secret's name hidden; ``lowered`` is ``text``
    lower-cased, of the same length. A value that is kept is read again for names, so
    ``$env:APP_KEY = ...`` and ``url: api_key=...`` are both seen."""
    scan = _scan_for(text, lowered)
    if scan is None:
        return text
    pattern, read = scan
    fields: list[_InstrumentFields] = []

    def beside_its_fields(at: int) -> Callable[[], bool]:
        def beside() -> bool:
            if not fields:
                fields.append(_InstrumentFields(text))
            return fields[0].beside(at)

        return beside

    kept: list[str] = []
    copied = 0
    place = pattern.search(read)
    while place is not None:
        kind = secret_name_kind(text[place.start() : place.end("name")])
        value = _VALUE.match(text, place.end()) if kind is not None else None
        held = (value.group("quoted") or value.group("bare")) if value is not None else ""
        if (
            kind is None
            or value is None
            or not _holds_secret(held)
            or (kind == _TOKEN_NAME and _instrument_number(held, beside_its_fields(place.start())))
        ):
            place = pattern.search(read, place.end())
            continue
        start = place.end() + len(value.group("quote") or "")
        kept += [text[copied:start], REDACTED, value.group("end") or ""]
        copied = value.end()
        place = pattern.search(read, copied)
    kept.append(text[copied:])
    return "".join(kept)


def _hide_header(found: re.Match[str]) -> str:
    if _TEMPLATE in found.group(0):
        return found.group(0)
    quote, close = found.group("quote") or "", found.group("close") or ""
    return f"{found.group('lead')}{quote}{REDACTED}{close}"


def _random_run(match: re.Match[str]) -> str:
    run = match.group(0).rstrip("=")
    mixed = (
        run.lower() != run and run.upper() != run and sum(map(str.isdigit, run)) >= _RANDOM_DIGITS
    )
    if not mixed or _REPEATED.search(run):
        return match.group(0)
    size = len(run)
    bits = -sum(count / size * math.log2(count / size) for count in Counter(run).values())
    return REDACTED if bits >= _RANDOM_BITS_PER_CHAR else match.group(0)


def _hideable_everywhere(value: str) -> bool:
    kinds = (str.islower, str.isupper, str.isdigit, lambda char: not char.isalnum())
    present = sum(any(kind(char) for char in value) for kind in kinds)
    return len(value) >= _MIN_ENVIRONMENT_SECRET and present >= _MIN_ENVIRONMENT_KINDS


def _encoded_forms(value: str) -> set[str]:
    """``value`` and the ways a command shows it encoded: hex, and base64 and base64url
    whole or from each of the three places it can start inside a longer encoding."""
    raw = value.encode("utf-8")
    forms = {value, raw.hex(), raw.hex().upper()}
    for encode in (base64.b64encode, base64.urlsafe_b64encode):
        whole = encode(raw).decode("ascii")
        forms |= {whole, whole.rstrip("=")}
        for skip in range(3):
            body = raw[skip:]
            forms.add(encode(body[: len(body) - len(body) % 3]).decode("ascii"))
    return {form for form in forms if len(form) >= _MIN_ENVIRONMENT_SECRET}


@functools.lru_cache(maxsize=8)
def _environment_forms(loaded: tuple[tuple[str, str], ...]) -> tuple[str, ...]:
    plain = sorted(
        name
        for name, value in loaded
        if len(value) >= _MIN_NAMED_VALUE and not _hideable_everywhere(value)
    )
    if plain:
        logger.warning(
            "The values of %s are shorter than %d characters or of one kind of character, so "
            "the agent hides them only where they are named, not wherever they appear.",
            ", ".join(plain),
            _MIN_ENVIRONMENT_SECRET,
        )
    forms = {
        form
        for _name, value in loaded
        if _hideable_everywhere(value)
        for form in _encoded_forms(value)
    }
    return tuple(sorted(forms, key=len, reverse=True))


def environment_secrets() -> tuple[str, ...]:
    """The values of OpenAlgo's own environment whose names name a secret, and their
    hex, base64 and base64url forms, longest first.

    SECURITY: a command's output, a model's reply or a saved command can carry one of these
    (the pepper, the app key, the broker's key and secret from ``.env``) in any shape, so
    each is hidden wherever it appears, whatever surrounds it. A value too short or too
    plain to tell from ordinary text is hidden only where it is named, and the first
    look logs which.
    """
    loaded = tuple(
        sorted(
            (name, value)
            for name, value in os.environ.items()
            if value and secret_name_kind(name) is not None
        )
    )
    return _environment_forms(loaded)


def _unbroken(text: str) -> tuple[str, Callable[[int], int]]:
    """``text`` without its line breaks, and the place in ``text`` of each of its characters."""
    if "\n" not in text and "\r" not in text:
        return text, lambda at: at
    removed = [found.start() - number for number, found in enumerate(_LINE_BREAK.finditer(text))]
    return text.translate(_DROP_LINE_BREAKS), lambda at: at + bisect.bisect_right(removed, at)


def environment_spans(text: str) -> list[tuple[int, int]]:
    """Where in ``text`` each of :func:`environment_secrets` stands, merged; one that line
    breaks cut into pieces counts, and its span holds the breaks."""
    forms = environment_secrets()
    if not forms:
        return []
    flat = text.translate(_DROP_LINE_BREAKS) if "\n" in text or "\r" in text else text
    found = [form for form in forms if form in flat]
    if not found:
        return []
    flat, place = _unbroken(text)
    spans: list[tuple[int, int]] = []
    for form in found:
        at = flat.find(form)
        while at != -1:
            spans.append((place(at), place(at + len(form) - 1) + 1))
            at = flat.find(form, at + len(form))
    merged: list[tuple[int, int]] = []
    for start, end in sorted(spans):
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(end, merged[-1][1]))
        else:
            merged.append((start, end))
    return merged


def secret_may_start(text: str, end: int) -> int:
    """Where in ``text[:end]`` a value of :func:`environment_secrets` may begin that ``end``
    cuts off: the start of the longest end of ``text[:end]`` that begins one, line breaks
    aside, or ``end`` when none does. Output passed on in pieces stops there, so no piece
    shows part of a secret the next one finishes; a whole one it would cut, it holds whole."""
    forms = environment_secrets()
    if not forms or end <= 0:
        return end
    start = max(0, end - 3 * len(forms[0]))
    flat, place = _unbroken(text[start:end])
    earliest = len(flat)
    for form in forms:
        at = flat.find(form[0], max(0, len(flat) - len(form) + 1))
        while at != -1 and at < earliest:
            if form.startswith(flat[at:]):
                earliest = at
                break
            at = flat.find(form[0], at + 1)
    cut = end if earliest == len(flat) else start + place(earliest)
    for span_start, span_end in environment_spans(text[:end]):
        if span_start < cut < span_end:
            return span_start
    return cut


def _hide_environment_values(value: str) -> str:
    spans = environment_spans(value)
    if not spans:
        return value
    kept: list[str] = []
    copied = 0
    for start, end in spans:
        kept += [value[copied:start], REDACTED, "\n" * value.count("\n", start, end)]
        copied = end
    kept.append(value[copied:])
    return "".join(kept)


def redact_secrets(value: str) -> str:
    """``value`` with every secret in it replaced: OpenAlgo's own secret values, the common
    key shapes, an address's password, a header's credentials, a value named as a secret
    and a long random run. Linear in the length of ``value``."""
    value = _hide_environment_values(value)
    lowered = value.lower()
    for hints, pattern in _SECRET_VALUE_PATTERNS:
        if not hints or any(hint in lowered for hint in hints):
            value = pattern.sub(REDACTED, value)
    if "://" in value:
        value = _ADDRESS_PASSWORD.sub(lambda found: f"{found.group(1)}{REDACTED}@", value)
    lowered = value.lower()
    if any(hint in lowered for hint in _HEADER_HINTS):
        value = _HEADER_VALUE.sub(_hide_header, value)
        lowered = value.lower()
    if any(word in lowered for word in _NAME_WORDS):
        if len(lowered) != len(value):
            lowered = value.translate(_ASCII_LOWER)
        value = _hide_named_values(value, lowered)
    return _LONG_RUN.sub(_random_run, value)


def _hidden_token(key: str, item: Any, beside: bool) -> bool:
    """Whether a bare ``token`` field holds a credential: any text but an instrument's
    exchange and id, or its number or symbol beside its symbol or exchange field."""
    if key.strip().lower() != _TOKEN_NAME or not isinstance(item, str):
        return False
    return _holds_secret(item) and not _instrument_number(item, lambda: beside)


def _redact_text(value: str) -> str:
    """Redact secret-shaped substrings and cap the length, cutting first where the whole
    text is not kept."""
    if len(value) <= _MAX_STRING:
        return redact_secrets(value)
    shown = redact_secrets(value[: _MAX_STRING + _REDACT_MARGIN])[:_MAX_STRING]
    return f"{shown}... [truncated, {len(value)} characters]"


def redact(value: Any, *, _depth: int = 0) -> Any:
    """Return a JSON-safe copy of ``value`` with every secret removed.

    Walks mappings and sequences, dropping the value of any key whose name looks
    like a credential and rewriting any string that looks like a key. Also caps
    depth, list length and string length so one oversized argument cannot bloat
    the audit table.

    Args:
        value: Any tool argument or response payload.
        _depth: Recursion depth, used internally.

    Returns:
        A structure of plain JSON-safe types, safe to store and to display.
    """
    if _depth > _MAX_DEPTH:
        return "[nested too deeply]"

    if value is None or isinstance(value, bool | int | float):
        return value

    if isinstance(value, str):
        return _redact_text(value)

    if isinstance(value, Decimal):
        return str(value)

    if isinstance(value, datetime | date):
        return value.isoformat()

    if isinstance(value, Enum):
        return redact(value.value, _depth=_depth + 1)

    if isinstance(value, Mapping):
        beside = any(_INSTRUMENT_KEY.fullmatch(str(key).strip()) for key in value)
        redacted: dict[str, Any] = {}
        for raw_key, item in value.items():
            key = str(raw_key)
            hidden = is_secret_key(key) or _hidden_token(key, item, beside)
            redacted[key] = REDACTED if hidden else redact(item, _depth=_depth + 1)
        return redacted

    if isinstance(value, bytes | bytearray):
        return f"[{len(value)} bytes]"

    if isinstance(value, Sequence | set | frozenset):
        items = list(value)
        rendered = [redact(item, _depth=_depth + 1) for item in items[:_MAX_ITEMS]]
        if len(items) > _MAX_ITEMS:
            rendered.append(f"... [{len(items) - _MAX_ITEMS} more items]")
        return rendered

    return _redact_text(repr(value))


def extract_order_ids(payload: Any, *, _depth: int = 0) -> list[str]:
    """Pull every order id out of a broker or service response.

    The shape differs per call - one id at the top level, a list under
    `results`, one per leg of a basket - so the payload is walked rather than
    pattern-matched against one known layout.

    Args:
        payload: A service response, already unwrapped or not.
        _depth: Recursion depth, used internally.

    Returns:
        The order ids found, de-duplicated, in the order they appeared, capped
        at 100.
    """
    found: list[str] = []

    def walk(node: Any, depth: int) -> None:
        if depth > _MAX_DEPTH or len(found) >= _MAX_ORDER_IDS:
            return
        if isinstance(node, Mapping):
            for key, value in node.items():
                if str(key).strip().lower() in _ORDER_ID_KEYS and isinstance(value, str | int):
                    text = str(value).strip()
                    if text and text not in found:
                        found.append(text)
                else:
                    walk(value, depth + 1)
        elif isinstance(node, Sequence) and not isinstance(node, str | bytes | bytearray):
            for item in node:
                walk(item, depth + 1)

    walk(payload, _depth)
    return found[:_MAX_ORDER_IDS]


def _verdict_summary(risk_verdict: Any) -> str | None:
    """Render a risk verdict as one short, stable string for its column.

    Accepts a `Verdict` from `safety/risk.py`, a plain string, or None. The full
    verdict belongs in the `result` row's response, where its numbers survive;
    this column is what a human scans.
    """
    if risk_verdict is None:
        return None
    allowed = getattr(risk_verdict, "allowed", None)
    code = getattr(risk_verdict, "code", None)
    if allowed is not None and code is not None:
        summary = f"{'allow' if allowed else 'block'}:{code}"
    else:
        summary = str(risk_verdict)
    # ag_audit.risk_verdict is String(60). SQLite would store an over-long value
    # happily and PostgreSQL would refuse the whole row, taking the audit trail
    # down on the one deployment that enforces it.
    return summary[:60]


def append(
    phase: str,
    tool: str,
    args: Any = None,
    *,
    conversation_id: Any = None,
    run_id: str | None = None,
    risk_verdict: Any = None,
    ok: bool | None = None,
    response: Any = None,
    order_ids: Iterable[Any] | None = None,
) -> int | None:
    """Write one audit row.

    Never raises. A failure to record is logged and swallowed, because this
    table is evidence and the trade is the thing that matters.

    Args:
        phase: One of `attempt`, `result`, `decision`.
        tool: The tool name, as the model sees it.
        args: The tool arguments. Redacted before they are stored.
        conversation_id: The `ag_conversation` id this call belongs to.
        run_id: The agno run id, which ties the two rows of one call together.
        risk_verdict: A `Verdict`, or a short string.
        ok: Whether the call succeeded. Only meaningful on a `result` row.
        response: The service response. Redacted before it is stored.
        order_ids: Order ids the call produced. Derived from ``response`` when
            not given.

    Returns:
        The new row id, or None when the row could not be written.
    """
    try:
        safe_args = redact(args) if args is not None else None
        safe_response = redact(response) if response is not None else None

        if order_ids is None:
            ids = extract_order_ids(response) if response is not None else []
        else:
            ids = [str(order_id).strip() for order_id in order_ids if str(order_id).strip()]
            ids = ids[:_MAX_ORDER_IDS]

        from database import agent_db

        return agent_db.record_audit(
            phase=str(phase),
            tool=str(tool),
            conversation_id=conversation_id,
            run_id=run_id,
            args=safe_args,
            risk_verdict=_verdict_summary(risk_verdict),
            ok=ok,
            response=safe_response,
            order_ids=ids or None,
        )
    except Exception:
        logger.exception("Agent audit row could not be written: phase=%s tool=%s", phase, tool)
        return None


def record_attempt(
    tool: str,
    args: Any = None,
    *,
    conversation_id: Any = None,
    run_id: str | None = None,
    risk_verdict: Any = None,
) -> int | None:
    """Write the `attempt` row, before the service is called.

    Args:
        tool: The tool name.
        args: The tool arguments.
        conversation_id: The conversation this call belongs to.
        run_id: The agno run id.
        risk_verdict: The guard's verdict, when it has already run.

    Returns:
        The new row id, or None.
    """
    return append(
        PHASE_ATTEMPT,
        tool,
        args,
        conversation_id=conversation_id,
        run_id=run_id,
        risk_verdict=risk_verdict,
    )


def record_result(
    tool: str,
    *,
    ok: bool,
    response: Any = None,
    args: Any = None,
    conversation_id: Any = None,
    run_id: str | None = None,
    risk_verdict: Any = None,
    order_ids: Iterable[Any] | None = None,
) -> int | None:
    """Write the `result` row, after the service returns or raises.

    Args:
        tool: The tool name.
        ok: Whether the call succeeded.
        response: The service response, or the error payload.
        args: The tool arguments, when worth repeating on the result row.
        conversation_id: The conversation this call belongs to.
        run_id: The agno run id.
        risk_verdict: The guard's verdict.
        order_ids: Order ids the call produced. Derived from ``response`` when
            not given.

    Returns:
        The new row id, or None.
    """
    return append(
        PHASE_RESULT,
        tool,
        args,
        conversation_id=conversation_id,
        run_id=run_id,
        risk_verdict=risk_verdict,
        ok=ok,
        response=response,
        order_ids=order_ids,
    )


def record_decision(
    tool: str,
    *,
    approved: bool,
    args: Any = None,
    conversation_id: Any = None,
    run_id: str | None = None,
    actor: str | None = None,
    note: str | None = None,
) -> int | None:
    """Write the `decision` row for a human approval or rejection.

    Args:
        tool: The tool the confirmation was requested for.
        approved: True when the human approved the call.
        args: The arguments the human was shown.
        conversation_id: The conversation this call belongs to.
        run_id: The agno run id of the paused run.
        actor: Who decided, when the caller knows.
        note: Anything the human typed alongside the decision.

    Returns:
        The new row id, or None.
    """
    payload: dict[str, Any] = {"approved": bool(approved)}
    if actor:
        payload["actor"] = actor
    if note:
        payload["note"] = note
    return append(
        PHASE_DECISION,
        tool,
        args,
        conversation_id=conversation_id,
        run_id=run_id,
        risk_verdict=f"decision:{'approved' if approved else 'rejected'}",
        ok=bool(approved),
        response=payload,
    )


def record_block(
    tool: str,
    args: Any,
    risk_verdict: Any,
    *,
    conversation_id: Any = None,
    run_id: str | None = None,
) -> None:
    """Record an order the guard refused, as both rows.

    A refusal is still a mutating call that was made, so it gets the same
    attempt-then-result pair as one that reached the broker. Without the pair, a
    blocked order looks in the audit trail exactly like a call that vanished.

    Args:
        tool: The tool name.
        args: The tool arguments.
        risk_verdict: The refusing `Verdict`.
        conversation_id: The conversation this call belongs to.
        run_id: The agno run id.
    """
    record_attempt(
        tool, args, conversation_id=conversation_id, run_id=run_id, risk_verdict=risk_verdict
    )
    as_dict = getattr(risk_verdict, "as_dict", None)
    as_message = getattr(risk_verdict, "as_message", None)
    response = {
        "error": as_message() if callable(as_message) else str(risk_verdict),
        "risk": as_dict() if callable(as_dict) else None,
    }
    record_result(
        tool,
        ok=False,
        response=response,
        conversation_id=conversation_id,
        run_id=run_id,
        risk_verdict=risk_verdict,
    )


@dataclass
class AuditedCall:
    """The handle :func:`audited` yields, used to fill in the result row.

    Attributes:
        ok: Whether the call succeeded. Defaults to True and is set to False
            automatically when the body raises.
        response: The payload stored on the result row.
        order_ids: Order ids to store. Derived from ``response`` when left
            empty.
        attempt_id: The id of the attempt row, when it was written.
    """

    ok: bool = True
    response: Any = None
    order_ids: list[str] = field(default_factory=list)
    attempt_id: int | None = None

    def succeeded(self, response: Any = None, order_ids: Iterable[Any] | None = None) -> None:
        """Mark the call successful.

        Args:
            response: The service response.
            order_ids: Order ids, when the caller already knows them.
        """
        self.ok = True
        self.response = response
        if order_ids is not None:
            self.order_ids = [str(order_id) for order_id in order_ids]

    def failed(self, response: Any = None) -> None:
        """Mark the call failed.

        Args:
            response: The error payload.
        """
        self.ok = False
        self.response = response


@contextmanager
def audited(
    tool: str,
    args: Any = None,
    *,
    conversation_id: Any = None,
    run_id: str | None = None,
    risk_verdict: Any = None,
):
    """Write the attempt row, run the body, then write the result row.

    The result row is written from a `finally` block, so a tool that raises
    still leaves a matching pair rather than an attempt with no ending. The
    exception itself is re-raised untouched: this module records, it does not
    handle.

    Args:
        tool: The tool name.
        args: The tool arguments.
        conversation_id: The conversation this call belongs to.
        run_id: The agno run id.
        risk_verdict: The guard's verdict for this call.

    Yields:
        An :class:`AuditedCall` on which to record the response.
    """
    call = AuditedCall()
    call.attempt_id = record_attempt(
        tool, args, conversation_id=conversation_id, run_id=run_id, risk_verdict=risk_verdict
    )
    try:
        yield call
    except Exception as exc:
        call.ok = False
        if call.response is None:
            call.response = {"error": f"{type(exc).__name__}: {exc}"}
        raise
    finally:
        record_result(
            tool,
            ok=call.ok,
            response=call.response,
            conversation_id=conversation_id,
            run_id=run_id,
            risk_verdict=risk_verdict,
            order_ids=call.order_ids or None,
        )


def record_transcript(
    role: str,
    text: str,
    *,
    conversation_id: Any = None,
    run_id: str | None = None,
) -> int | None:
    """Record one finalised line of a spoken conversation.

    Args:
        role: ``trader`` for the microphone, ``agent`` for what was spoken back.
        text: The transcribed line.
        conversation_id: The conversation it belongs to.
        run_id: The run it belongs to, when it was part of one.

    Returns:
        The row id, or None when nothing could be written.
    """
    return append(
        PHASE_TRANSCRIPT,
        f"voice:{role}",
        {"text": text},
        conversation_id=conversation_id,
        run_id=run_id,
        ok=True,
    )
