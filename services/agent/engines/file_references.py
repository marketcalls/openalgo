"""The ``$file:`` references an engine's SDK replaces with a file's contents, and
the form a call's arguments are compared in.

cursor-sdk 1.6.1 (dist/esm/679.js) replaces every MCP argument value that is a
string starting with ``$file:`` followed by an absolute path with that file's
contents before the call leaves the engine, so the bridge receives the file
and the stream reports the reference. :func:`prefixed` is stricter than the SDK:
it also reads keys, leading whitespace, any letter case and compatibility forms.
"""

from __future__ import annotations

import math
import unicodedata
from collections.abc import Hashable, Iterator, Mapping
from fractions import Fraction

MARK = "$file:"
#: Deeper arguments are never matched, so a call that deep is refused.
MAX_DEPTH = 64


class Unmatchable(ValueError):
    """Arguments with a value JSON does not carry, or nested past :data:`MAX_DEPTH`."""


def _folded(text: str) -> str:
    return unicodedata.normalize("NFKC", text).casefold()


def _texts(value: object) -> Iterator[str]:
    """Every key and string value in ``value``, at any depth."""
    pending = [value]
    while pending:
        item = pending.pop()
        if isinstance(item, str):
            yield item
        elif isinstance(item, Mapping):
            for key, inner in item.items():
                if isinstance(key, str):
                    yield key
                pending.append(inner)
        elif isinstance(item, (list, tuple)):
            pending.extend(item)


def prefixed(value: object) -> bool:
    """Whether a key or string in ``value`` starts with ``$file:``: a reference
    the SDK may have replaced with a file's contents."""
    return any(_folded(text).lstrip().startswith(MARK) for text in _texts(value))


def mentioned(value: object) -> bool:
    """Whether a key or string in ``value`` holds ``$file:`` anywhere."""
    return any(MARK in _folded(text) for text in _texts(value))


def canonical(value: object, depth: int = 0) -> Hashable:
    """``value`` in the one form both sides of a call are compared in.

    Key order is dropped, a key whose value is null counts as missing, and a
    number is its exact value, so ``8`` and ``8.0`` agree and ``2**53 + 1``
    and its nearest double do not. A string is kept code point for code
    point: the SDK changes strings only, so no string is folded. A boolean is
    never a number.

    Raises:
        Unmatchable: A value JSON does not carry, NaN or an infinity among
            them, or nesting past :data:`MAX_DEPTH`.
    """
    if depth > MAX_DEPTH:
        raise Unmatchable("nested too deep")
    if value is None:
        return ("null",)
    if isinstance(value, bool):
        return ("bool", value)
    if isinstance(value, int):
        return ("number", Fraction(value))
    if isinstance(value, float):
        if not math.isfinite(value):
            raise Unmatchable("not a finite number")
        return ("number", Fraction(value))
    if isinstance(value, str):
        return ("text", value)
    if isinstance(value, Mapping):
        return ("object", _canonical_object(value, depth))
    if isinstance(value, (list, tuple)):
        return ("list", tuple(canonical(inner, depth + 1) for inner in value))
    raise Unmatchable(f"a {type(value).__name__}")


def _canonical_object(value: Mapping[object, object], depth: int) -> tuple[Hashable, ...]:
    items = []
    for key, inner in value.items():
        if not isinstance(key, str):
            raise Unmatchable("a key that is not text")
        if inner is not None:
            items.append((key, canonical(inner, depth + 1)))
    return tuple(sorted(items))
