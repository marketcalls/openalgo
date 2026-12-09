"""Keep secrets out of what an eval writes: find a known value in text, and replace it.

Every report and evidence file passes through :func:`scrub` before it is
written, and :func:`scrub_logs` puts every log record and uncaught exception of
a worker through it too. A secret is matched as written and in the encodings a
request or a log line could carry it in (URL-quoted, base64, JSON-escaped), so
a leak found in one form is not missed in another.
"""

from __future__ import annotations

import base64
import json
import logging
import re
import sys
import threading
import traceback
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from types import TracebackType
from typing import Any
from urllib.parse import quote, quote_plus

#: Shorter values would match ordinary words, so they are not treated as secrets.
MIN_SECRET_CHARS = 8
#: Credential shapes scrubbed whatever their value, in case a real key reaches a report.
_SHAPES = (
    re.compile(r"\bsk-[A-Za-z0-9_-]{16,}"),
    re.compile(r"\bsk-ant-[A-Za-z0-9_-]{16,}"),
    re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/=-]{16,}"),
)


@dataclass(frozen=True)
class Found:
    """A named secret found in a named place."""

    secret: str
    where: str


def forms(value: str) -> set[str]:
    """``value`` and the encodings it could travel in."""
    raw = value.encode()
    found = {
        value,
        quote(value, safe=""),
        quote_plus(value),
        json.dumps(value)[1:-1],
        base64.b64encode(raw).decode(),
        base64.urlsafe_b64encode(raw).decode().rstrip("="),
        base64.b64encode(raw).decode().rstrip("="),
    }
    return {form for form in found if len(form) >= MIN_SECRET_CHARS}


def marker(name: str) -> str:
    """What a scrubbed secret reads as: ``[secret <name>]``.

    No colon or equals sign follows the word, so the app's log redaction, which
    rewrites ``secret:`` or ``secret=`` and a value, leaves the name readable.
    """
    return f"[secret {name}]"


def find(text: str, secrets: Mapping[str, str], where: str) -> list[Found]:
    """Each named secret that appears in ``text`` in any of its forms."""
    return [
        Found(name, where)
        for name, value in secrets.items()
        if len(value) >= MIN_SECRET_CHARS and any(form in text for form in forms(value))
    ]


def scrub(text: str, secrets: Mapping[str, str]) -> str:
    """``text`` with each secret, in every form, replaced by its :func:`marker`."""
    for name, value in sorted(secrets.items(), key=lambda item: -len(item[1])):
        if len(value) < MIN_SECRET_CHARS:
            continue
        for form in sorted(forms(value), key=len, reverse=True):
            text = text.replace(form, marker(name))
    for shape in _SHAPES:
        text = shape.sub(marker("credential-shaped"), text)
    return text


def _message(record: logging.LogRecord) -> str:
    try:
        return record.getMessage()
    except (TypeError, ValueError, KeyError):
        return str(record.msg)


def _rendered(
    kind: type[BaseException] | None, value: BaseException | None, trace: TracebackType | None
) -> str:
    return "".join(traceback.format_exception(kind, value, trace)).rstrip("\n")


class ScrubbingFilter(logging.Filter):
    """Puts a log record's message, traceback and stack through ``scrubber`` before it is written."""

    def __init__(self, scrubber: Callable[[str], str]) -> None:
        super().__init__()
        self.scrubber = scrubber

    def filter(self, record: logging.LogRecord) -> bool:
        record.msg, record.args = self.scrubber(_message(record)), ()
        if record.exc_info and record.exc_info[0] is not None:
            record.exc_text = self.scrubber(_rendered(*record.exc_info))
        elif record.exc_text:
            record.exc_text = self.scrubber(record.exc_text)
        if record.stack_info:
            record.stack_info = self.scrubber(record.stack_info)
        return True


def scrub_logs(scrubber: Callable[[str], str]) -> None:
    """Put everything this process logs, and every uncaught exception, through ``scrubber``.

    Each record is scrubbed as it is made, so it reaches every handler,
    including one added later, already clean, and every handler there now
    scrubs it again as it writes, for a secret registered in between. The app's
    redactor runs ``scrubber`` too, because the ``errors.jsonl`` formatter renders
    a traceback afresh from the exception rather than from the record's text.
    Call it once the scratch world is in place: it imports ``utils.logging``.
    """
    from utils.logging import add_redactor

    scrubbing = ScrubbingFilter(scrubber)
    make_record = logging.getLogRecordFactory()

    def scrubbed_record(*args: Any, **kwargs: Any) -> logging.LogRecord:
        record = make_record(*args, **kwargs)
        scrubbing.filter(record)
        return record

    logging.setLogRecordFactory(scrubbed_record)
    loggers = [logging.getLogger(), *logging.root.manager.loggerDict.values()]
    for logger in loggers:
        for handler in getattr(logger, "handlers", ()):
            handler.addFilter(scrubbing)
    add_redactor(scrubber)

    def uncaught(
        kind: type[BaseException], value: BaseException, trace: TracebackType | None
    ) -> None:
        sys.stderr.write(scrubber(_rendered(kind, value, trace)) + "\n")

    def uncaught_in_thread(args: threading.ExceptHookArgs) -> None:
        if args.exc_type is SystemExit:
            return
        name = args.thread.name if args.thread is not None else "a thread"
        text = _rendered(args.exc_type, args.exc_value, args.exc_traceback)
        sys.stderr.write(scrubber(f"Exception in thread {name}:\n{text}") + "\n")

    sys.excepthook = uncaught
    threading.excepthook = uncaught_in_thread


def values_of(names: Iterable[str], environ: Mapping[str, str]) -> dict[str, str]:
    """The credentials named by environment variable, keyed by the variable's name."""
    return {name: environ[name] for name in names if environ.get(name)}
