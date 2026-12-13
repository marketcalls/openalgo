"""A command's live output, passed on a whole line at a time with its secrets hidden."""

from __future__ import annotations

from services.agent.safety.audit import redact_secrets

#: Most characters held back while no line ends; past it they go on as they are.
MAX_HELD_CHARS = 4096


class HeldLines:
    """Redacts output in whole lines.

    SECURITY: output arrives in pieces cut anywhere, so a secret split across
    two pieces matches no pattern in either; each piece is held until its line
    ends, and the line is redacted whole.
    """

    def __init__(self) -> None:
        self._held = ""

    def feed(self, text: str) -> str:
        """The lines ``text`` completes, redacted; the rest is held for the next piece."""
        held = self._held + text
        end = held.rfind("\n") + 1
        if end == 0 and len(held) <= MAX_HELD_CHARS:
            self._held = held
            return ""
        if end == 0:
            end = len(held)
        self._held = held[end:]
        return redact_secrets(held[:end])

    def flush(self) -> str:
        """What is still held, redacted, once the output has ended."""
        held, self._held = self._held, ""
        return redact_secrets(held) if held else ""
