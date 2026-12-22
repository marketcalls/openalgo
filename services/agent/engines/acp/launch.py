"""How an ACP engine is started for a turn and read: the data and hooks the ACP core takes.

An ACP spec sets ``EngineSpec.launch`` to one :class:`AcpLaunch`. The core
(``acp/core.py``) runs only a spec that has one, so an ACP engine whose
confinement has not been built never answers a turn. Like ``spec.py`` this
module holds data only and starts no process.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

#: ``(environment, bridge name or None, web on this turn, model or None) ->
#: variables``: what the turn's environment gets on top of ``environment``, the
#: one built for it so far (the spec's ``env_switches`` included).
TurnEnv = Callable[[Mapping[str, str], str | None, bool, str | None], Mapping[str, str]]

#: ``(error object, model or None) -> (kind, sentence) or None``: the trader's
#: sentence for an error the CLI answered ``session/prompt`` with. Only
#: classifies; the error's text is never repeated, since it can carry a key.
ErrorSentence = Callable[[Mapping[str, Any], str | None], tuple[str, str] | None]

#: ``(turn environment) -> None``: writes what the engine reads from its own
#: home before a turn starts. Raises ``OSError`` when it cannot.
Prepare = Callable[[Mapping[str, str]], None]

#: ``text -> tools or None``: when a failed call's whole text is the CLI's own
#: answer that it has no such tool, so nothing ran, the tools that answer says
#: it does have; None for any other text.
Refusal = Callable[[str], tuple[str, ...] | None]

#: ``(failed call's whole text, its tool's name, its raw input) -> bool``: whether
#: the text is exactly the CLI's answer that a deny rule of its own refused that
#: very call, for that very argument, before it ran.
Denied = Callable[[str, str, object], bool]


@dataclass(frozen=True)
class SessionSetup:
    """What a session is opened, resumed or loaded with beside its folder and MCP servers.

    Attributes:
        meta: Sent as the request's ``_meta``.
        carries_instructions: ``meta`` holds OpenAlgo's instructions, so the
            prompt carries the trader's message alone, unless the session is
            resumed or loaded and the instructions it was last given are not
            these: those are given again in the prompt.
    """

    meta: Mapping[str, Any]
    carries_instructions: bool


#: ``(initialize result, instructions, bridge name or None) -> setup or None``.
SessionSetupHook = Callable[[Mapping[str, Any], str, str | None], SessionSetup | None]
#: ``tool call update -> the tool's name``, as :attr:`AcpLaunch.call_name` reads it.
CallName = Callable[[Mapping[str, Any]], object]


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


@dataclass(frozen=True)
class Authentication:
    """What a turn signs the engine in with, read when the turn starts.

    Attributes:
        params: The ``authenticate`` request's params. Security invariant:
            the one place the engine's key travels; it is never logged,
            repeated or put in the environment, and ``repr`` never shows it.
        refusal: ``(kind, sentence)`` when there is nothing to sign in with,
            so the turn is refused before a session opens.
        secrets: The values in ``params`` the turn's stderr log must never
            hold, from the same read, so the key sent is the key hidden.
    """

    params: Mapping[str, Any] | None = field(default=None, repr=False)
    refusal: tuple[str, str] | None = None
    secrets: tuple[str, ...] = field(default=(), repr=False)


#: ``() -> authentication``: read once per turn, at launch. Real threads only.
Authenticate = Callable[[], Authentication]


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
        effort_option: The ``configOptions`` id ``session/set_config_option``
            takes for the model's thinking level, or None. A turn's effort is
            set there, after ``session_options``, when the session's model
            offers that very value, and must then be echoed; a model that
            does not offer it keeps its own level.
        option_value: The value of that option for a turn's model, where it
            differs from the id OpenAlgo keeps (``ModelList.typed``).
        own_calls_end_first: The engine reports every tool call its model
            makes as ``in_progress`` before it knows whether it has that tool
            or whether its own rules let it run, so the tripwire judges a call
            of its own when the call ends: one
            that completed, or failed with anything but :attr:`refusal`, is
            a breach. Without it, ``in_progress`` is already a breach.
        refusal: Reads the engine's own answer for a tool it does not have. A
            call of a name that is not the bridge's, failed with exactly that
            answer, ran nothing, provided every tool the answer says the engine
            has is one of the turn's bridge tools; one that is not is a breach.
        error_sentence: The trader's sentence for an error the engine
            answered the prompt with, by its code and words.
        fresh_session_error: Read before ``error_sentence`` for an error the
            engine answered the prompt with on a session this turn opened,
            for an error whose way on differs there; None from it reads
            ``error_sentence``.
        fresh_session_error_after_tools: Read before ``fresh_session_error``
            once a call of a tool the turn's bridge offers has reached the
            bridge and ended, for an error whose way on differs when the
            reply's own tool results are in that session; None from it reads
            ``fresh_session_error``.
        session_gone: Whether the error the engine answered a resume or a
            load with says it no longer has that session, where its words do
            not say so; the turn then starts a new session.
        stderr_failure: Reads a model call failure from one line the engine
            writes to stderr. Set for an engine that tries a failed call again
            without a word over ACP.
        info_failure: Reads a model call failure from a ``session_info_update``,
            for an engine that reports each try it schedules over ACP.
        settles_sessions: Security invariant: set for an engine that marks a
            session busy while its prompt runs, and whose background service,
            started on that database, takes up a busy session's work later
            with the service's own tools. A turn that ends any way but a
            finished prompt leaves no session busy: a clean Stop forks
            the session, saves the fork for the next turn and deletes the
            original; any other ending, and a Stop whose fork or delete failed,
            is settled by :mod:`services.agent.engines.acp.sessions` once the
            tree is gone, before the conversation is released. After a breach
            the session is deleted without a fork.
        failure_of: The failure an error the prompt was answered with says
            about the model's sign-in, as :attr:`ModelFailure.reason`.
        outcome: Told how each turn ended for the sign-in of its model.
        prepare: Called with the turn's environment before ``turn_env``.
            Security invariant: an engine held off by a settings file in its
            own home writes that file here, every turn. That home is shared
            by every turn of the engine, so from ``prepare`` until its session
            opens or it ends, a turn holds it and no other turn prepares.
        session_setup: What each session request carries for this engine.
        session_options: Each ``configOptions`` id with the value a session
            must hold before the prompt. A session that reports another value
            is switched and must echo it; one that does not report the
            option, or does not offer the value, is refused.
        call_name: Reads a tool call's name from its update, for an engine
            whose ``title`` is not the tool's name; None reads the title. The
            name is classified as the title would be: a bridge call only for
            a tool this turn's bridge offers, by its exact name, and still a
            breach if it never reaches the bridge. A call the hook names None
            is a call of the engine's own, shown by its title.
        denied: Reads the engine's answer for a call of its own that a deny
            rule of its configuration refused: a call that failed with exactly
            that answer ran nothing. Any other failure is a breach.
        agent_commands: The commands the engine offers whenever it runs the
            agent OpenAlgo gave it; None when it names none. Security
            invariant: a session runs that agent only if it offers each of
            them, nothing outside them and ``engine_commands``, no command
            twice and none of ``default_agent_commands`` but these
            (:meth:`offered_by_its_agent`). Any other list may come from
            another agent, with tools of its own, and a tool call before the
            engine has said which commands it offers comes from an agent
            OpenAlgo cannot name; either refuses the turn.
        engine_commands: Commands the engine adds to the list of every agent
            it runs and answers itself, with neither the model nor a tool; a
            session may offer them or not.
        default_agent_commands: The commands the engine's own default agent
            offers. One that ``agent_commands`` does not hold refuses the
            turn, even when ``engine_commands`` holds it.
        authenticate: For an engine that signs in over ACP: what each turn
            sends as ``authenticate`` after ``initialize``, before any session
            opens.
        lists_tools_in_run: The engine reaches its MCP servers only once a
            prompt runs, so the prompt goes before the bridge has been asked
            for its tools. Security invariant: the turn then stops at the
            first word or call that comes before that listing.
        bridge_tools_meta: The ``_meta`` key under which each session request
            carries the names of the tools the bridge offers this turn, for an
            engine whose own tool approval allows a call by its exact name.
        answers_under_bridge_name: The engine itself answers some calls under
            the bridge's MCP server name (cursor-sdk 1.6.1 adds a virtual
            ``mcp_auth`` tool to an MCP server). Security invariant: with it, a
            call under that name that ended without reaching the bridge is a
            breach even when the bridge does not offer that tool.
        bridge_url_env: The variable a turn's environment gives the bridge's
            HTTP address in, for a program that relays the engine's MCP
            requests to it and to no other address.
    """

    args: tuple[str, ...]
    turn_env: TurnEnv | None = None
    model_option: str | None = None
    effort_option: str | None = None
    option_value: Callable[[str], str] | None = None
    own_calls_end_first: bool = False
    refusal: Refusal | None = None
    error_sentence: ErrorSentence | None = None
    fresh_session_error: ErrorSentence | None = None
    fresh_session_error_after_tools: ErrorSentence | None = None
    session_gone: Callable[[Mapping[str, Any]], bool] | None = None
    stderr_failure: StderrFailure | None = None
    info_failure: InfoFailure | None = None
    settles_sessions: bool = False
    failure_of: Callable[[Mapping[str, Any], str | None], str | None] | None = None
    outcome: TurnOutcome | None = None
    prepare: Prepare | None = None
    session_setup: SessionSetupHook | None = None
    session_options: Mapping[str, str] = field(default_factory=dict)
    call_name: CallName | None = None
    denied: Denied | None = None
    agent_commands: frozenset[str] | None = None
    engine_commands: frozenset[str] = frozenset()
    default_agent_commands: frozenset[str] = frozenset()
    authenticate: Authenticate | None = None
    lists_tools_in_run: bool = False
    bridge_tools_meta: str | None = None
    answers_under_bridge_name: bool = False
    bridge_url_env: str | None = None

    def offered_by_its_agent(self, names: Sequence[str | None]) -> bool:
        """Whether a session that offers ``names`` runs the agent OpenAlgo gave the engine."""
        required = self.agent_commands or frozenset()
        offered = set(names)
        return (
            len(offered) == len(names)
            and required <= offered
            and offered <= required | self.engine_commands
            and not offered & (self.default_agent_commands - required)
        )
