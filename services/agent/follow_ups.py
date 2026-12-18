"""What happens to a message the trader sends while their bot's turn runs.

Three choices, the same for every model and every surface:

- ``steer`` sends it into the running turn, which takes it in at its next
  step and changes what it does;
- ``queue`` keeps it for a turn of its own once this one ends;
- ``restart`` stops the turn, and the work it started, and sends it then.

Steering is the default unless the trader set queue (``follow_up_default``
in the agent settings). :func:`admit` is the one decision, made on the server
from what the running turn can take, so a second tab or an old page gets the
same answer as the composer.
"""

from __future__ import annotations

from dataclasses import dataclass

STEER = "steer"
QUEUE = "queue"
RESTART = "restart"
FOLLOW_UPS = (STEER, QUEUE, RESTART)

HELD_FILES = "files"
HELD_PERSON = "person"
HELD_RESTART = "restart"


@dataclass(frozen=True)
class Admission:
    """What to do with one message.

    Attributes:
        action: ``steer`` or ``queue``.
        chose: The trader's own ``queue`` or ``restart``, when that decided it.
        held: Why a message sent to steer waits instead: ``files`` (the turn
            cannot take what it carries) or ``person`` (the turn waits on the
            trader's own answer, which a message must never give for them).
    """

    action: str
    chose: str | None = None
    held: str | None = None


def admit(
    follow_up: str,
    *,
    can_steer: bool,
    steers_files: bool,
    carries_files: bool,
    waits_on_person: bool,
) -> Admission:
    """Decide a message sent while a turn runs.

    Args:
        follow_up: The trader's choice, one of :data:`FOLLOW_UPS`.
        can_steer: The running turn takes messages now.
        steers_files: It takes the message's files with it.
        carries_files: The message carries files.
        waits_on_person: The turn waits on the trader to approve a call or
            answer a request.
    """
    if follow_up == RESTART:
        return Admission(QUEUE, chose=RESTART)
    if can_steer and follow_up == QUEUE:
        return Admission(QUEUE, chose=QUEUE)
    if not can_steer:
        return Admission(QUEUE)
    if waits_on_person:
        return Admission(QUEUE, held=HELD_PERSON)
    if carries_files and not steers_files:
        return Admission(QUEUE, held=HELD_FILES)
    return Admission(STEER)


def parse(raw: object, default: str) -> str | None:
    """The follow-up a request names, ``default`` when it names none, None when it is unknown."""
    if raw is None or raw == "":
        return default
    return raw if isinstance(raw, str) and raw in FOLLOW_UPS else None
