"""A command's live output, passed on a whole line at a time with its secrets hidden."""

from __future__ import annotations

from services.agent.safety.audit import redact_secrets, secret_may_start

#: Most characters held back while no line ends; past it they go on as they are.
MAX_HELD_CHARS = 4096
#: Most of an unfinished line passed on that the next piece is redacted with.
CARRIED_CHARS = 256


class HeldLines:
    """Redacts output in whole lines.

    SECURITY: output arrives in pieces cut anywhere, so a secret split across
    two pieces matches no pattern in either; each piece is held until its line
    ends, and the lines are redacted together. Where the lines passed on end in
    what begins one of OpenAlgo's own secret values, even across line breaks or
    past the length held, that end is held too, until the value ends or the
    output does, so no piece shows part of it. A line passed on unfinished is
    carried into the next piece's redaction, so a name it ends with still hides
    the value the next piece begins with.
    """

    def __init__(self) -> None:
        self._held = ""
        self._carried = ""

    def feed(self, text: str) -> str:
        """The lines ``text`` completes, redacted; the rest is held for the next piece."""
        held = self._held + text
        end = held.rfind("\n") + 1
        if end == 0 and len(held) <= MAX_HELD_CHARS:
            self._held = held
            return ""
        end = secret_may_start(held, end or len(held))
        self._held = held[end:]
        return self._pass_on(held[:end])

    def flush(self) -> str:
        """What is still held, redacted, once the output has ended."""
        held, self._held = self._held, ""
        return self._pass_on(held)

    def _pass_on(self, text: str) -> str:
        if not text:
            return ""
        carried = self._carried
        self._carried = "" if text.endswith("\n") else (carried + text)[-CARRIED_CHARS:]
        if not carried:
            return redact_secrets(text)
        return _past(redact_secrets(carried + text), redact_secrets(carried))


def _past(shown: str, before: str) -> str:
    """``shown`` after the part of it that ``before`` already passed on."""
    same = 0
    for mine, theirs in zip(shown, before, strict=False):
        if mine != theirs:
            break
        same += 1
    return shown[same:]
