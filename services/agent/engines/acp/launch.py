"""How an ACP engine is started for a turn and read: the data and hooks the ACP core takes.

An ACP spec sets ``EngineSpec.launch`` to one :class:`AcpLaunch`. The core
(``acp/core.py``) runs only a spec that has one, so an ACP engine whose
confinement has not been built never answers a turn. Like ``spec.py`` this
module holds data only and starts no process.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

#: ``(environment, bridge name or None, web on this turn, model or None) ->
#: variables``: what the turn's environment gets on top of ``environment``, the
#: one built for it so far (the spec's ``env_switches`` included).
TurnEnv = Callable[[Mapping[str, str], str | None, bool, str | None], Mapping[str, str]]

#: ``(error object, model or None) -> (kind, sentence) or None``: the trader's
#: sentence for an error the CLI answered ``session/prompt`` with. Only
#: classifies; the error's text is never repeated, since it can carry a key.
ErrorSentence = Callable[[Mapping[str, Any], str | None], tuple[str, str] | None]

#: ``text -> tools or None``: when a failed call's whole text is the CLI's own
#: answer that it has no such tool, so nothing ran, the tools that answer says
#: it does have; None for any other text.
Refusal = Callable[[str], tuple[str, ...] | None]


@dataclass(frozen=True)
class ModelFailure:
    """One model call that failed while the prompt is still open, as the engine
    logged it on stderr. The engine may be waiting to try again, saying nothing
    over ACP meanwhile.

    Attributes:
        words: The failure in the engine's words, which can carry a key or an
            account: the core masks them before they are logged or shown.
        final: ``(kind, sentence)`` when trying again cannot help (a usage
            limit, a plan, a key), so the turn ends at once; None for a failure
            the engine tries again on its own, such as a busy service.
        retrying: What the trader is told while the engine tries again, without
            the attempt: "OpenCode Go is busy, retrying".
        gave_up: ``(kind, sentence)`` for a turn whose tries went on too long.
        model: The model that failed, as the engine named it, else the turn's
            model; None when neither is known.
        reason: What a final failure says about that provider's sign-in, one
            of :data:`SIGN_IN_FAILURES`, or None.
        phrase: The failure in OpenAlgo's own few words, never the engine's,
            for a sentence the trader sees: "OpenCode Go was busy".
    """

    words: str
    final: tuple[str, str] | None
    retrying: str
    gave_up: tuple[str, str]
    model: str | None = None
    reason: str | None = None
    phrase: str = ""


#: What a failure says about the sign-in a model answers through.
SIGN_IN_FAILURES = ("key_expired", "key_refused", "plan", "free_limit", "limit")

#: ``(stderr line, model or None) -> failure or None``: a model call failure in
#: one line the engine wrote to stderr; None for any other line.
StderrFailure = Callable[[str, str | None], ModelFailure | None]

#: ``(session_info_update, model or None) -> failure or None``: a model call
#: failure the engine reports over ACP while it waits to try again; None for an
#: update that reports none.
InfoFailure = Callable[[Mapping[str, Any], str | None], ModelFailure | None]

#: ``(model or None, failure reason or None)``: how a turn on ``model`` ended for
#: its sign-in, one of :data:`SIGN_IN_FAILURES`, or None when it answered.
TurnOutcome = Callable[[str | None, str | None], None]


@dataclass(frozen=True)
class AcpLaunch:
    """How the ACP core starts and reads one engine.

    Attributes:
        args: The arguments after the program that start its ACP server.
        turn_env: Variables a turn's environment gets, built from that
            environment so far and the turn's bridge name and model. Security
            invariant: this is where an engine that holds
            its tools off by configuration (OpenCode's ``OPENCODE_PERMISSION``)
            gets that configuration, every turn.
        model_option: The ``configOptions`` id ``session/set_config_option``
            takes for the model, or None when the engine takes none.
        own_calls_end_first: The engine reports every tool call its model
            makes as ``in_progress`` before it knows whether it has that tool,
            so the tripwire judges a call of its own when the call ends: one
            that completed, or failed with anything but :attr:`refusal`, is
            a breach. Without it, ``in_progress`` is already a breach.
        refusal: Reads the engine's own answer for a tool it does not have. A
            call of a name that is not the bridge's, failed with exactly that
            answer, ran nothing, provided every tool the answer says the engine
            has is one of the turn's bridge tools; one that is not is a breach.
        error_sentence: The trader's sentence for an error the engine
            answered the prompt with, by its code and words.
        session_gone: Whether the error the engine answered a resume or a
            load with says it no longer has that session, where its words do
            not say so; the turn then starts a new session.
        stderr_failure: Reads a model call failure from one line the engine
            writes to stderr. Set for an engine that tries a failed call again
            without a word over ACP.
        info_failure: Reads a model call failure from a ``session_info_update``,
            for an engine that reports each try it schedules over ACP.
        keep_by_fork: Security invariant: a stopped turn's session is forked,
            to keep its history for the next turn, and then deleted, when the
            agent offers ``session/fork`` and ``session/delete``. Set for an
            engine whose sessions live where another of its processes may
            take up a stopped one's work later.
        failure_of: The failure an error the prompt was answered with says
            about the model's sign-in, as :attr:`ModelFailure.reason`.
        outcome: Told how each turn ended for the sign-in of its model.
    """

    args: tuple[str, ...]
    turn_env: TurnEnv | None = None
    model_option: str | None = None
    own_calls_end_first: bool = False
    refusal: Refusal | None = None
    error_sentence: ErrorSentence | None = None
    session_gone: Callable[[Mapping[str, Any]], bool] | None = None
    stderr_failure: StderrFailure | None = None
    info_failure: InfoFailure | None = None
    keep_by_fork: bool = False
    failure_of: Callable[[Mapping[str, Any], str | None], str | None] | None = None
    outcome: TurnOutcome | None = None
