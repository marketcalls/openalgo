"""Engine model rows, and the chat turns that run on them: the Agent chat's and the
trading panel's.

An engine's model becomes a row when the trader first picks it in the model
menu (``services.agent.model_catalog``): an
``ag_provider_model`` row whose ``provider_kind`` is ``engine`` and whose
``model_name`` is ``<engine kind>/<model id>`` or ``<engine kind>/default``. It
has no base URL and no key. A turn on it runs the trader's own signed-in CLI
through :func:`services.agent.engines.run.claim_turn`, billed to the trader's
own account with that engine's vendor.

A conversation runs on one engine, or on API models, for its whole life: the
first engine turn pins it in ``ag_engine_session``.

An engine answers only after it passed the safety Test
(``services.agent.engines.confinement``) for the program installed now: every
turn start compares the program against the fingerprint the Test saved.

Every sentence here is shown to the trader, and names an engine by its plain
title only.
"""

from __future__ import annotations

import base64
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Any

from sqlalchemy.exc import SQLAlchemyError

from database import agent_db, agent_engines_db
from database.agent_db import AgProviderModel
from services.agent import builder, prompts, switches
from services.agent import settings as agent_settings
from services.agent import stream as agent_stream
from services.agent.attachments import Attachment, with_text_files
from services.agent.commands import codex_canary, codex_turn
from services.agent.commands import engine as command_engine
from services.agent.commands import prompt as command_prompt
from services.agent.commands.engine import EngineCommands
from services.agent.commands.levels import CLAUDE_CODE, CODEX, CODEX_POLICIES
from services.agent.engines import bridge_host, confinement, discovery, retest
from services.agent.engines import keys as engine_keys
from services.agent.engines import run as engine_run
from services.agent.engines.acp import sessions as engine_sessions
from services.agent.engines.acp.launch import AcpLaunch
from services.agent.engines.approvals import RequestKind
from services.agent.engines.codex_stream import MAX_MODEL_CHARS, bounded_text
from services.agent.engines.spec import (
    EngineSpec,
    TypedModels,
    UnknownEngine,
    get_spec,
    tool_prefix_of,
)
from services.agent.engines.turn import TurnDocument, TurnImage, TurnRequest
from services.agent.frames import COMPACTED_BY_ENGINE, ErrorKind
from services.agent.safety import audit
from services.agent.tools import CHAT_SURFACES, SURFACE_CHAT, ToolContext
from utils import real_threading
from utils.keyed_locks import KeyedLocks
from utils.logging import get_logger

logger = get_logger(__name__)

ENGINE_PROVIDER_KIND = agent_db.ENGINE_PROVIDER_KIND
DEFAULT_MODEL = agent_db.DEFAULT_MODEL
API_MODELS = "API models"
ENGINE_MODEL_REFUSED = "Set an engine up on the Engines page, then pick it in a chat's model menu."
CHAT_ONLY = builder.ENGINE_CHAT_ONLY
ERROR_KIND_BUSY = "busy"
#: The engines whose own shell the bot's command level governs.
COMMAND_ENGINES = frozenset({CLAUDE_CODE, CODEX})

#: Seconds a turn sent right after Stop waits for the previous turn's reap, which
#: may include a cleanup child that runs up to its own limit.
CLAIM_WAIT_S = engine_sessions.SETTLE_TIMEOUT_S + 10.0

#: The engines that may answer chats in this release.
CHAT_ENGINES = frozenset({"claude_code", "codex", "opencode", "antigravity", "grok_build"})
#: The engines that read a PDF sent with the message. Codex's input takes text
#: and images only.
PDF_ENGINES = frozenset({"claude_code"})

#: The engines whose CLI takes the composer's reasoning effort.
TAKES_EFFORT = frozenset({"claude_code", "codex"})
#: The efforts that name a thinking level.
EFFORT_LEVELS = frozenset(agent_db.REASONING_EFFORTS) - {"off"}

TRIPWIRE_TOOL_PREFIX = "engine:"

CHANGED_MEANWHILE = (
    "This conversation changed while your message was on its way. Send your message again."
)

#: Seconds a compaction may take before it is stopped. Claude Code condensed a
#: short session in 4 s (2.1.337); a long one takes about a minute.
# Below the 300 s proxy_read_timeout install/install.sh gives nginx, so the reply
# beats a 504.
COMPACT_LIMIT_S = 240.0
NOTHING_TO_COMPACT = "There is nothing to compact yet: {title} has not answered in this chat."
COMPACT_TOO_LONG = "{title} took too long to compact this chat. Try again in a moment."
NOT_COMPACTED = "{title} did not compact this chat. Try again, or start a new chat."
COMPACT_NOT_SAVED = (
    "{title} compacted this chat, but OpenAlgo could not save the divider. Your next "
    "message continues from the summary."
)

#: Held while a turn decides what the conversation runs on and writes it: an
#: API-model turn's check and its question, an engine turn's pin. Green under
#: eventlet; only request handlers take it.
_admission = KeyedLocks(name="agent-conversation-admission")

_unsaved_lock = real_threading.Lock()
#: Sessions an engine reported that could not be written, by conversation:
#: ``(generation, session_id)``. The next turn of that generation resumes from
#: it and writes it again.
_unsaved: dict[int, tuple[int, str]] = {}
#: Conversations deleted lately, by the monotonic time of the delete. A turn
#: claimed before the delete may still fail to write its session; it must not
#: keep it, because SQLite can give the deleted conversation's id to a new one.
_deleted: dict[int, float] = {}


class EngineRefusal(Exception):
    """A request about an engine, refused before anything ran.

    Attributes:
        sentence: What the trader reads.
        status: The HTTP status the route answers with.
        kind: The error ``kind`` the route answers with.
    """

    def __init__(self, sentence: str, *, status: int = 400, kind: str = ErrorKind.CONFIG) -> None:
        super().__init__(sentence)
        self.sentence = sentence
        self.status = status
        self.kind = str(kind)


@dataclass(frozen=True)
class EngineModelName:
    """What an engine row's ``model_name`` names.

    Attributes:
        engine_kind: The engine's spec kind.
        model: The engine's model id, or None for the engine's own default.
    """

    engine_kind: str
    model: str | None

    @property
    def model_name(self) -> str:
        """The row's ``model_name``: ``<engine kind>/<model id or default>``."""
        return f"{self.engine_kind}/{self.model or DEFAULT_MODEL}"


def parse_model_name(model_name: str | None) -> EngineModelName | None:
    """Read an engine row's ``model_name``; None when it is not one."""
    kind, slash, model = str(model_name or "").partition("/")
    if not slash or not kind or not model:
        return None
    return EngineModelName(engine_kind=kind, model=None if model == DEFAULT_MODEL else model)


def is_engine_row(row: AgProviderModel) -> bool:
    """Whether a model row runs on an engine."""
    return bool(row.provider_kind == ENGINE_PROVIDER_KIND)


def _requested_row(model_id: Any) -> AgProviderModel | None:
    if isinstance(model_id, bool):
        return None
    text = "" if model_id is None else str(model_id).strip()
    if not text:
        return agent_db.get_default_model()
    try:
        return agent_db.get_model(int(text))
    except ValueError:
        return None


def engine_row(model_id: Any) -> AgProviderModel | None:
    """The enabled engine row a chat request names, or resolves to by default.

    None for an API model, and for anything ``builder.resolve_model`` refuses
    (an unknown id, a disabled row), so its own answer is the one given.
    """
    row = _requested_row(model_id)
    if row is None or not row.enabled or not is_engine_row(row):
        return None
    return row


def runs_on(engine_kind: str | None) -> str:
    """The plain-text name of what a conversation or a model runs on."""
    if engine_kind is None:
        return API_MODELS
    try:
        return get_spec(engine_kind).title
    except UnknownEngine:
        return "an engine"


def pin_sentence(current: str | None, wanted: str | None) -> str:
    """The 409 for a model from outside the engine (or API models) a conversation runs on."""
    return (
        f"This conversation runs on {runs_on(current)}. "
        f"Start a new conversation to use {runs_on(wanted)}."
    )


def signed_out(spec: EngineSpec) -> str | None:
    """What to do about ``spec`` when its last check found it signed out, or None."""
    state = discovery.current_state(spec.kind)
    sign_in = state.sign_in if state is not None else None
    if sign_in is None or sign_in.signed_in is not False:
        return None
    if spec.sign_in.browser is not None and sign_in.detail:
        return sign_in.detail
    then = "Sign in to it as Agent settings shows, then choose Check again."
    if spec.sign_in.terminal_in_own_home:
        return spec.sign_in.signed_out(spec.title, then)
    return f"{spec.title} is signed out on the machine running OpenAlgo. {then}"


def program_refusal(spec: EngineSpec) -> str | None:
    """Why ``spec``'s program cannot answer now: not checked, unavailable, not
    installed, outdated, or signed out. None when it can."""
    return engine_run.unavailable_sentence(spec) or signed_out(spec)


def model_sign_in(spec: EngineSpec, model: str | None) -> str | None:
    """Why ``model`` cannot answer until the engine's sign-ins include its
    provider (``SignIn.missing``), or None. Read from the engine's last check,
    and only once that check found the engine signed in and listed its models."""
    missing = spec.sign_in.missing
    state = discovery.current_state(spec.kind)
    if missing is None or model is None or state is None or state.models is None:
        return None
    if state.sign_in is None or state.sign_in.signed_in is not True or not state.models.answered:
        return None
    provider = missing(model, {option.id for option in state.models.options})
    return None if provider is None else spec.sign_in.missing_sentence(provider)


def row_sign_in(model_name: str) -> str | None:
    """:func:`model_sign_in` for an engine row's ``model_name``."""
    target = parse_model_name(model_name)
    if target is None:
        return None
    try:
        spec = get_spec(target.engine_kind)
    except UnknownEngine:
        return None
    return model_sign_in(spec, target.model)


def save_breach(kind: str, sentence: str) -> bool:
    """Switch ``kind`` off as unconfined; once saved, the in-process trip is cleared.

    Returns:
        True once saved.
    """
    return confinement.switch_off(kind, sentence)


def _unconfined(spec: EngineSpec, switch: agent_engines_db.EngineSwitch) -> bool:
    """Whether a breach or a failed Test keeps ``spec`` off; one not saved yet is saved again."""
    reason = engine_run.trip_reason(spec.kind)
    if reason is not None:
        save_breach(spec.kind, reason)
        return True
    return switch.confinement == "cannot_confine"


def _changed(spec: EngineSpec, switch: agent_engines_db.EngineSwitch) -> str | None:
    """The refusal for a program that is not the one that passed the Test, or None.

    While the Test runs again by itself after the update, or waits for an
    engine to be free, the turn is told to wait for it. Otherwise a mismatch
    sets the engine back to ``untested``, so the panel offers the Test, and
    records that on its model rows.
    """
    if confinement.fingerprint_matches(spec.kind, switch.confined_fingerprint):
        return None
    waiting = retest.after_change(spec, switch)
    if waiting is not None:
        return waiting
    if agent_engines_db.mark_untested(spec.kind):
        record_engine_rows(spec)
    return confinement.changed_sentence(spec.title)


def switched_off(spec: EngineSpec) -> bool:
    """Whether ``spec`` was on or passed its safety Test, and is off with no breach keeping
    it off. Only a Test the trader starts, or a client's switch, turns it on again; one
    never set up is not off.

    Raises:
        SQLAlchemyError: The tables could not be read.
    """
    switch = agent_engines_db.engine_switch(spec.kind)
    if switch.enabled or switch.confinement == "cannot_confine":
        return False
    return switch.confinement == "confined" or agent_engines_db.was_on(spec.kind)


def enable_refusal(spec: EngineSpec) -> str | None:
    """Why ``spec`` may not be switched on for chats now, or None.

    Only an engine whose program passed the safety Test, and is still that
    program, can be switched on.

    Raises:
        SQLAlchemyError: The engine's saved switch could not be read.
    """
    if spec.kind not in CHAT_ENGINES:
        return later_update(spec)
    never = discovery.never_runs_here(spec)
    if never is not None:
        return never
    switch = agent_engines_db.engine_switch(spec.kind)
    if _unconfined(spec, switch):
        return engine_run.kept_off_sentence(spec.title)
    if switch.confinement != "confined":
        return confinement.test_first_sentence(spec.title)
    return program_refusal(spec) or _changed(spec, switch)


def turn_refusal(spec: EngineSpec) -> str | None:
    """Why a chat turn on ``spec`` cannot run now, or None. Also the engine row's check.

    Raises:
        SQLAlchemyError: The engine's saved switch could not be read.
    """
    refusal = _standing_refusal(spec)
    if refusal is None:
        return None
    switch = agent_engines_db.engine_switch(spec.kind)
    if switch.confinement == "untested" and retest.checking(spec.kind):
        return confinement.checking_sentence(spec.title)
    return refusal


def _standing_refusal(spec: EngineSpec) -> str | None:
    """:func:`turn_refusal` whether or not a first safety Test runs now, for a record
    that outlives that Test."""
    if spec.kind not in CHAT_ENGINES:
        return later_update(spec)
    never = discovery.never_runs_here(spec)
    if never is not None:
        return never
    switch = agent_engines_db.engine_switch(spec.kind)
    if _unconfined(spec, switch):
        return engine_run.kept_off_sentence(spec.title)
    if switched_off(spec):
        return confinement.off_sentence(spec.title)
    if switch.confinement != "confined":
        return confinement.untested_turn_sentence(spec.title)
    return engine_keys.refusal(spec) or program_refusal(spec) or _changed(spec, switch)


def later_update(spec: EngineSpec) -> str:
    """The refusal for an engine whose chats are not in this release."""
    return f"{spec.title} chats come in a later update."


def test_refusal(spec: EngineSpec) -> str | None:
    """Why the safety Test of ``spec`` cannot run now, or None.

    A breach not saved yet is saved first, so a passing Test is what clears it.

    Raises:
        SQLAlchemyError: The engine's saved switch could not be read.
    """
    if spec.kind not in CHAT_ENGINES:
        return later_update(spec)
    _unconfined(spec, agent_engines_db.engine_switch(spec.kind))
    return program_refusal(spec)


def test_unready(spec: EngineSpec) -> str | None:
    """:func:`test_refusal` from what is known now, changing nothing, for the engine's card."""
    if spec.kind not in CHAT_ENGINES:
        return later_update(spec)
    return discovery.never_runs_here(spec) or program_refusal(spec)


def record_engine_rows(spec: EngineSpec, *, by_trader: bool = False) -> None:
    """Record the engine's state now as the last test of each of its model rows.

    Called after its safety Test and after it is switched on or off, so the
    setup gate follows both.

    Args:
        spec: The engine.
        by_trader: The trader switched it on, ran its Test or signed it in. A ready engine
            with no model row then gets its default model's row, so an install
            with only that engine can open the chat; what OpenAlgo does by
            itself, such as the Test after an update, adds none.

    Raises:
        SQLAlchemyError: The engine's saved switch could not be read.
    """
    refusal = _standing_refusal(spec)
    if refusal is None and by_trader:
        _keep_a_row(spec)
    _record_rows(spec, refusal)


def _keep_a_row(spec: EngineSpec) -> None:
    if any(_runs_on(row, spec) for row in agent_db.list_models()):
        return
    try:
        add_engine_model(spec.kind, None)
    except EngineRefusal as refusal:
        if refusal.status != 409:
            logger.warning(
                "Could not add the default model of %s: %s", spec.title, refusal.sentence
            )


def _runs_on(row: Mapping[str, Any], spec: EngineSpec) -> bool:
    if row.get("provider_kind") != ENGINE_PROVIDER_KIND:
        return False
    target = parse_model_name(str(row.get("model_name") or ""))
    return target is not None and target.engine_kind == spec.kind


def _record_rows(spec: EngineSpec, refusal: str | None) -> None:
    for row in agent_db.list_models():
        if _runs_on(row, spec):
            agent_db.record_model_test(int(row["id"]), refusal is None, refusal)


def _refusal_kind(status: int) -> str:
    if status in (409, 429):
        return ERROR_KIND_BUSY
    return str(ErrorKind.INTERNAL if status >= 500 else ErrorKind.CONFIG)


class _Unpicked:
    """No model named in a safety Test request."""


UNPICKED = _Unpicked()
#: The model the trader last chose for each engine's safety Test; None is the
#: engine's own default.
_test_models: dict[str, str | None] = {}


@dataclass(frozen=True)
class _DefaultRefused:
    """Why the last Test on an engine's own default did not answer, and the
    model that default resolved to (None when the program picked it)."""

    sentence: str
    model: str | None


_default_refused: dict[str, _DefaultRefused] = {}
_test_choice_lock = real_threading.Lock()


def first_added_model(kind: str) -> str | None:
    """The model of the earliest switched-on model row added for ``kind`` that names one."""
    for name in agent_db.enabled_model_names(ENGINE_PROVIDER_KIND):
        target = parse_model_name(name)
        if target is not None and target.engine_kind == kind and target.model is not None:
            return target.model
    return None


def safety_test_model(kind: str) -> str | None:
    """The model the safety Test of ``kind`` runs on: the one the trader chose for
    it last, else the earliest model added for the engine, else None, the
    engine's own default."""
    with _test_choice_lock:
        if kind in _test_models:
            return _test_models[kind]
    return first_added_model(kind)


def safety_test_note(kind: str, test_model: str | None) -> str | None:
    """Why the next Test should run on another model: it would run on the
    engine's own default (``test_model``, from :func:`safety_test_model`, is
    None), on which the last Test did not answer."""
    if test_model is not None:
        return None
    with _test_choice_lock:
        refused = _default_refused.get(kind)
    if refused is None:
        return None
    title = get_spec(kind).title
    ran_on = f"{title}'s own default model"
    if refused.model is not None:
        label = _model_options(kind).get(refused.model, refused.model)
        ran_on = f'{ran_on}, "{bounded_text(label, MAX_MODEL_CHARS)}",'
    return (
        f"The last safety test ran on {ran_on} which did not answer. {refused.sentence} "
        "Choose a model from another sign-in below, then test again."
    )


def run_engine_test(
    kind: str,
    *,
    api_key: str,
    sign_in_command: str | None,
    started_by: confinement.StartedBy = confinement.StartedBy.TRADER,
    model: str | None | _Unpicked = UNPICKED,
) -> confinement.SafetyTestResult:
    """Run the safety Test of ``kind`` and record what it means for its model rows.

    The Test button and the Tests OpenAlgo starts by itself all run it here.

    Args:
        kind: The engine kind.
        api_key: The trader's OpenAlgo API key, for the bridge's read tools.
        sign_in_command: The sign-in command Agent settings shows.
        started_by: What started it.
        model: The model the trader chose for the Test, one the engine lists,
            or None for its own default; kept for later Tests. Unpicked runs
            on :func:`safety_test_model`.

    Raises:
        UnknownEngine: ``kind`` names no engine.
        EngineRefusal: 400 for an engine whose chats are not in this release,
            whose program cannot answer now or that does not list ``model``,
            409 while a Test of it runs,
            429 when every engine slot is taken, 500 when it could not be
            prepared.
        SQLAlchemyError: The engine's saved switch could not be read.
    """
    spec = get_spec(kind)
    refusal = test_refusal(spec)
    if refusal is not None:
        raise EngineRefusal(refusal)
    picked = not isinstance(model, _Unpicked)
    if picked and model is not None and model not in _model_options(kind):
        raise EngineRefusal(f"Choose one of the models {spec.title} lists, or its default model.")
    chosen = model if not isinstance(model, _Unpicked) else safety_test_model(kind)
    switch = agent_engines_db.engine_switch(kind)
    try:
        result = confinement.run_test(
            spec,
            api_key=api_key,
            sign_in_command=sign_in_command,
            confinement=switch.confinement,
            started_by=started_by,
            model=chosen,
        )
    except confinement.SafetyTestRefused as exc:
        raise EngineRefusal(
            exc.sentence, status=exc.status, kind=_refusal_kind(exc.status)
        ) from None
    with _test_choice_lock:
        if picked:
            _test_models[kind] = chosen
        if chosen is None and result.reached and result.engine_error is not None:
            _default_refused[kind] = _DefaultRefused(result.engine_error, result.model)
        elif chosen is None and result.reached:
            _default_refused.pop(kind, None)
    record_engine_rows(spec, by_trader=started_by is not confinement.StartedBy.UPDATE)
    return result


def _spec_of(row: AgProviderModel) -> tuple[EngineSpec, EngineModelName]:
    target = parse_model_name(str(row.model_name or ""))
    try:
        if target is None:
            raise UnknownEngine(str(row.model_name))
        return get_spec(target.engine_kind), target
    except UnknownEngine:
        raise EngineRefusal(
            f"{agent_db.shown_name(row)} does not name an engine OpenAlgo knows. Remove it from the "
            "model list, then pick the engine again in a chat's model menu."
        ) from None


def turn_model(spec: EngineSpec, chosen: str | None) -> str | None:
    """The model a chat turn of ``spec`` names: ``chosen``; on the default of an
    engine that would not choose that default itself (``ModelList.default_named``),
    the Test's order: the earliest model added for it, else the trader's own
    default; else None, the program's own default."""
    if chosen is not None or not spec.models.default_named:
        return chosen
    return first_added_model(spec.kind) or confinement.account_default_model(spec.kind)


def levels_by_model(spec: EngineSpec) -> bool:
    """Whether ``spec`` takes the effort as its model's thinking level, which only
    some of its models offer (``AcpLaunch.effort_option``)."""
    launch = spec.launch
    return isinstance(launch, AcpLaunch) and launch.effort_option is not None


def _thinks(spec: EngineSpec, model: str | None) -> bool:
    """Whether ``model``, or for None the default the engine listed, offers a level
    an effort names."""
    if not levels_by_model(spec):
        return False
    state = discovery.current_state(spec.kind)
    models = state.models if state is not None else None
    if models is None:
        return False
    wanted = model if model is not None else models.default
    listed = next((option for option in models.options if option.id == wanted), None)
    return listed is not None and not EFFORT_LEVELS.isdisjoint(listed.levels)


def _model_options(kind: str) -> dict[str, str]:
    state = discovery.current_state(kind)
    models = state.models if state is not None else None
    return {
        option.id: f"{option.group}: {option.label}" if option.group else option.label
        for option in (models.options if models else ())
    }


def takes_effort(spec: EngineSpec, model: str | None) -> bool:
    """Whether a row of ``spec`` on ``model``, or None for the engine's default,
    takes a thinking effort: the model menu and :func:`add_engine_model` both ask."""
    return spec.kind in TAKES_EFFORT or _thinks(spec, model)


def typed_refusal(spec: EngineSpec, model: str) -> str:
    provider = model.partition("/")[0]
    return (
        f"{spec.title} lists no model of {provider} on this machine, so it cannot run {model}. "
        f"Type a model of a provider {spec.title} lists, as provider/model."
    )


def _typed_label(spec: EngineSpec, typed: TypedModels, model: str) -> str | None:
    """The menu label of a model id typed by hand, or None when ``model`` is
    not one. Raises :class:`EngineRefusal` for one the program cannot run."""
    typed_id = typed.model_of(model)
    if typed_id is None:
        return None
    if not typed.runs(model, _model_options(spec.kind)):
        raise EngineRefusal(typed_refusal(spec, typed_id))
    return typed.label(model)


def _row_config(spec: EngineSpec, model: str | None, label: str | None) -> dict[str, Any]:
    if spec.row_name is not None:
        display_name = spec.row_name(model)
    elif model is None:
        display_name = f"{spec.title}: its default model"
    else:
        display_name = f"{spec.title}: {label}"
    return {
        "provider_kind": ENGINE_PROVIDER_KIND,
        "model_name": EngineModelName(spec.kind, model).model_name,
        "display_name": display_name,
        "base_url": None,
        "default_reasoning_effort": "off",
        "supports_reasoning": takes_effort(spec, model),
        "supports_vision": False,
        "tools_unreliable": False,
        "enabled": True,
    }


def turn_on_passed_engines() -> list[str]:
    """Once per install, turn on every engine that passed its safety Test but was never on.

    An engine is on once it passes; an earlier release also asked for a switch. One the
    trader switched off stays off until its next Test (:func:`switched_off`). Each engine
    turned on gets its default model's row, so an install with only that engine opens the
    chat. Default, bot and routine models are not touched, and a chat still checks the
    engine before it answers.

    Returns:
        The kinds turned on.

    Raises:
        SQLAlchemyError: The tables could not be read or written; the next start tries again.
    """

    def default_model(kind: str) -> dict[str, Any] | None:
        try:
            return _row_config(get_spec(kind), None, None)
        except UnknownEngine:
            return None

    return agent_engines_db.turn_on_never_used(default_model)


def add_engine_model(kind: str, model: Any) -> tuple[dict[str, Any], str]:
    """Add ``kind`` as a model, with ``model`` or with the engine's own default.

    The row is checked as the engine row test checks it, and the result is
    recorded, so a ready engine counts as a configured model at once.

    Args:
        kind: The engine kind.
        model: A model id from the engine's listed models, one typed by hand
            for an engine that takes those (``ModelList.typed``), or None.

    Returns:
        ``(row, message)``: the row as ``GET /models`` lists it, and a sentence.

    Raises:
        UnknownEngine: ``kind`` names no engine.
        EngineRefusal: 400 for an engine that is off or has not passed its
            safety Test, or a model it does not list; 409 for a model already
            added; 500 when the row could not be written.
        SQLAlchemyError: The engine's saved switch could not be read.
    """
    spec = get_spec(kind)
    not_listed = EngineRefusal(
        f"Choose one of the models {spec.title} lists, or its default model."
    )
    if model is not None and not isinstance(model, str):
        raise not_listed
    never = discovery.never_runs_here(spec)
    if never is not None:
        raise EngineRefusal(never)
    switch = agent_engines_db.engine_switch(kind)
    if switch.confinement != "confined":
        raise EngineRefusal(confinement.test_first_sentence(spec.title))
    if not switch.enabled:
        raise EngineRefusal(confinement.off_sentence(spec.title))

    label = None if model is None else _model_options(kind).get(model)
    typed = spec.models.typed
    if model is not None and label is None and typed is not None:
        label = _typed_label(spec, typed, model)
    if model is not None and label is None:
        raise not_listed
    config = _row_config(spec, model, label)
    display_name = config["display_name"]

    created, failure = agent_db.create_model(config)
    if created is None:
        if failure and "already registered" in failure:
            raise EngineRefusal(f"{display_name} is already in the model list.", status=409)
        raise EngineRefusal(
            f"OpenAlgo could not add {display_name}. Try again.",
            status=500,
            kind=ErrorKind.INTERNAL,
        )

    row_id = int(created["id"])
    refusal = turn_refusal(spec)
    agent_db.record_model_test(row_id, refusal is None, refusal)
    logger.info("Engine model added: %s", display_name)
    row = agent_db.get_model(row_id)
    data = agent_db.provider_model_to_dict(row) if row is not None else created
    message = f"{display_name} is added. Pick it in the Agent chat."
    return data, message if refusal is None else f"{message} {refusal}"


def check_engine_model(row: AgProviderModel) -> tuple[bool, str]:
    """The engine row's check: is its engine tested, on, installed, current and signed in.

    The result is recorded as the row's last test, so the setup gate counts a
    ready engine row like a tested API model.

    Returns:
        ``(ok, message)``.
    """
    try:
        spec, target = _spec_of(row)
    except EngineRefusal as exc:
        ok, message = False, exc.sentence
    else:
        refusal = turn_refusal(spec) or model_sign_in(spec, target.model)
        ok = refusal is None
        message = refusal or f"{spec.title} is ready to answer in the Agent chat."
    agent_db.record_model_test(int(row.id), ok, None if ok else message)
    return ok, message


def test_engine_model(
    row: AgProviderModel, *, api_key: str, sign_in_command: str | None
) -> tuple[bool, str]:
    """The engine row's test: the engine's safety Test, then the row's check.

    Returns:
        ``(ok, message)``; ``ok`` when the row can answer now.

    Raises:
        EngineRefusal: The row names no engine, or the Test could not run.
        SQLAlchemyError: The engine's saved switch could not be read.
    """
    spec, _target = _spec_of(row)
    result = run_engine_test(spec.kind, api_key=api_key, sign_in_command=sign_in_command)
    ok, message = check_engine_model(row)
    if result.result != confinement.PASS or not ok:
        return False, result.message if result.result != confinement.PASS else message
    return True, f"{result.message} {message}"


def api_turn_refusal(conversation_id: int, model_id: Any) -> EngineRefusal | None:
    """The 409 for an API-model turn in a conversation that runs on an engine, or None.

    None for a request naming an engine row too: one that reaches the API-model
    path is disabled, and ``builder.resolve_model`` says so.

    Raises:
        SQLAlchemyError: The pin could not be read.
    """
    requested = _requested_row(model_id)
    if requested is not None and is_engine_row(requested):
        return None
    pinned = agent_engines_db.conversation_engine(conversation_id)
    if pinned is None:
        return None
    return EngineRefusal(pin_sentence(pinned.engine_kind, None), status=409, kind=ErrorKind.INPUT)


def move_refusal(conversation_id: int, model_id: Any) -> EngineRefusal | None:
    """The 409 for moving a conversation to ``model_id`` (None: the default model), or None.

    A conversation that has had an engine turn stays on that engine, and one
    with API-model turns stays on the API models: neither can read the
    other's session. A routine's report or a Code routine run's output is no turn.

    Raises:
        EngineRefusal: ``model_id`` names an engine OpenAlgo does not know.
        SQLAlchemyError: The pin could not be read.
    """
    row = _requested_row(model_id)
    wanted = _spec_of(row)[0].kind if row is not None and is_engine_row(row) else None
    pinned = agent_engines_db.conversation_engine(conversation_id)
    current = pinned.engine_kind if pinned is not None else None
    if current == wanted or (pinned is None and not agent_engines_db.has_turns(conversation_id)):
        return None
    return EngineRefusal(pin_sentence(current, wanted), status=409, kind=ErrorKind.INPUT)


def admit_api_turn[Stored](
    conversation_id: int, model_id: Any, store_question: Callable[[], Stored]
) -> Stored:
    """Store an API-model turn's question unless the conversation runs on an engine.

    The check and the store hold the conversation's admission, which an
    engine's first turn holds to pin it, so the two cannot both land.

    Raises:
        EngineRefusal: 409 for a conversation that runs on an engine.
        SQLAlchemyError: The pin could not be read.
    """
    with _admission.hold(conversation_id):
        refusal = api_turn_refusal(conversation_id, model_id)
        if refusal is not None:
            raise refusal
        return store_question()


def admit_backup_turn[Stored](
    row: AgProviderModel, conversation_id: int, store_question: Callable[[], Stored]
) -> Stored:
    """Pin the conversation to ``row``'s engine and store a question its backup answers.

    The engine cannot take the turn, so no claim of its own pins the chat; the
    pin keeps the chat the engine's, and its next message tries the engine again.

    Raises:
        EngineRefusal: 409 for a conversation that runs on something else.
        SQLAlchemyError: The pin could not be read or written.
    """
    spec, _target = _spec_of(row)
    with _admission.hold(conversation_id):
        pinned = agent_engines_db.pin_conversation(conversation_id, spec.kind)
        if pinned is None or pinned.engine_kind != spec.kind:
            current = None if pinned is None else pinned.engine_kind
            raise EngineRefusal(pin_sentence(current, spec.kind), status=409, kind=ErrorKind.INPUT)
        return store_question()


@dataclass(frozen=True)
class EngineTurn:
    """An engine turn that passed every check that needs no claim.

    Attributes:
        spec: The engine.
        target: The engine and model the row names.
        session_id: The engine session to resume, or None for a new one.
        confinement: The engine's saved confinement state.
        generation: The pin's generation ``session_id`` was read in, or None
            for a conversation not pinned yet.
    """

    spec: EngineSpec
    target: EngineModelName
    session_id: str | None
    confinement: str = "untested"
    generation: int | None = None


def file_refusal(spec: EngineSpec, files: Sequence[Attachment]) -> str | None:
    """Why ``spec`` cannot take the message's files, or None."""
    if spec.kind not in PDF_ENGINES and any(item.kind == "pdf" for item in files):
        return (
            f"{spec.title} cannot read PDF files. Ask in a Claude Code chat, or with an "
            "API model that reads them."
        )
    return None


#: How long a chat on the default row of an engine that names its default
#: waits for discovery's first check, which reads that default.
FIRST_CHECK_WAIT_S = 30.0


def _await_first_check(spec: EngineSpec, target: EngineModelName) -> None:
    if target.model is not None or not spec.models.default_named:
        return
    if discovery.current_state(spec.kind) is not None:
        return
    discovery.snapshot(discovery.saved_cli_paths(agent_db.engine_settings() or {}))
    if not discovery.wait_for_refresh(FIRST_CHECK_WAIT_S):
        logger.warning(f"The engine check was still running when a {spec.title} chat began")


def check_turn(
    row: AgProviderModel,
    *,
    surface: str,
    conversation_id: int | None,
    files: Sequence[Attachment] = (),
) -> EngineTurn:
    """Every refusal of an engine chat turn that comes before its claim.

    On the default row of an engine that names its default, waits up to
    :data:`FIRST_CHECK_WAIT_S` for discovery's first check, which reads it.

    Args:
        row: The engine row the request resolved to.
        surface: The request's surface: an engine answers ``chat`` and ``chart``.
        conversation_id: The existing conversation, or None for a new one.
        files: The message's accepted attachments.

    Raises:
        EngineRefusal: 400 ``input`` for the voice surface or an attachment;
            400 ``config`` for an engine that is off, missing or outdated;
            400 ``signed_out`` for one signed out, or for a model whose
            provider OpenAlgo's own sign-ins lack; 409 for a conversation that
            runs on something else.
        SQLAlchemyError: A saved switch or pin could not be read.
    """
    if surface not in CHAT_SURFACES:
        raise EngineRefusal(CHAT_ONLY, kind=ErrorKind.INPUT)
    spec, target = _spec_of(row)
    _await_first_check(spec, target)
    refusal = turn_refusal(spec)
    if refusal is not None:
        out = refusal == signed_out(spec)
        raise EngineRefusal(refusal, kind=ErrorKind.SIGNED_OUT if out else ErrorKind.CONFIG)
    missing = model_sign_in(spec, target.model)
    if missing is not None:
        raise EngineRefusal(missing, kind=ErrorKind.SIGNED_OUT)
    unreadable = file_refusal(spec, files)
    if unreadable is not None:
        raise EngineRefusal(unreadable, kind=ErrorKind.INPUT)

    pinned = None
    if conversation_id is not None:
        pinned = agent_engines_db.conversation_engine(conversation_id)
        if pinned is None and agent_engines_db.has_turns(conversation_id):
            raise EngineRefusal(pin_sentence(None, spec.kind), status=409, kind=ErrorKind.INPUT)
        if pinned is not None and pinned.engine_kind != spec.kind:
            raise EngineRefusal(
                pin_sentence(pinned.engine_kind, spec.kind), status=409, kind=ErrorKind.INPUT
            )
    return EngineTurn(
        spec=spec,
        target=target,
        session_id=_session_to_resume(conversation_id, pinned),
        confinement=agent_engines_db.engine_switch(spec.kind).confinement,
        generation=pinned.generation if pinned is not None else None,
    )


def _session_to_resume(
    conversation_id: int | None, pinned: agent_engines_db.EngineSession | None
) -> str | None:
    if conversation_id is None or pinned is None:
        return None
    if pinned.session_id is not None:
        return pinned.session_id
    return _unsaved_for(conversation_id, pinned.generation)


def _unsaved_for(conversation_id: int, generation: int) -> str | None:
    """The session kept in memory for this generation; one kept for an earlier generation is dropped."""
    with _unsaved_lock:
        unsaved = _unsaved.get(conversation_id)
        if unsaved is None:
            return None
        if unsaved[0] < generation:
            del _unsaved[conversation_id]
            return None
        return unsaved[1] if unsaved[0] == generation else None


def unsaved_sessions() -> set[str]:
    """The engine sessions kept in this process because their write failed."""
    with _unsaved_lock:
        return {session for _generation, session in _unsaved.values() if session}


def replace_unsaved_session(original: str, fork: str) -> None:
    """Have a conversation whose session is kept in memory go on with ``fork``."""
    with _unsaved_lock:
        for conversation_id, (generation, session) in list(_unsaved.items()):
            if session == original:
                _unsaved[conversation_id] = (generation, fork)


def pinned_kind(conversation_id: int) -> str | None:
    """The engine ``conversation_id`` runs on, or None; None too when it cannot be read."""
    try:
        pinned = agent_engines_db.conversation_engine(conversation_id)
    except SQLAlchemyError:
        logger.exception("Could not read the engine of conversation %s", conversation_id)
        return None
    return pinned.engine_kind if pinned is not None else None


def forget_conversation(conversation_id: int) -> None:
    """Drop the session this process keeps for a deleted conversation, and keep none
    that a turn still running in it reports afterwards."""
    now = time.monotonic()
    with _unsaved_lock:
        _unsaved.pop(conversation_id, None)
        _deleted[conversation_id] = now
        _prune_deleted(now)


def reset_state() -> None:
    """Forget every kept session, every delete, the chosen Test models and the sandbox
    checks in flight. For tests."""
    with _unsaved_lock:
        _unsaved.clear()
        _deleted.clear()
    with _test_choice_lock:
        _test_models.clear()
        _default_refused.clear()
    codex_canary.reset()


def _prune_deleted(now: float) -> None:
    """Forget deletes older than any turn claimed before them can run. Call under ``_unsaved_lock``."""
    horizon = now - 2 * engine_run.MAX_ENGINE_TURN_SECONDS
    for conversation_id in [c for c, at in _deleted.items() if at < horizon]:
        del _deleted[conversation_id]


def system_prompt(*, tools: TurnTools | None = None) -> str:
    """The engine turn's system prompt, under the same budget as an agno chat turn.

    Args:
        tools: The turn's bridge and the sections that teach its tools; None
            for a turn with no tools at all, which is a chat turn.
    """
    return prompts.build_engine_system_prompt(
        surface=tools.surface if tools is not None else SURFACE_CHAT,
        override=agent_settings.get_system_prompt_override(),
        max_chars=builder.DEFAULT_MAX_PROMPT_CHARS,
        read_tools=tools is not None,
        order_tools=tools is not None and tools.order_tools,
        analyzer_mode=tools is not None and tools.analyzer_mode,
        paper=tools is not None and tools.paper,
        web=tools is not None and tools.web,
        extra_sections=tools.sections if tools is not None else (),
        toolkits=tools.toolkits if tools is not None else None,
        switch_lines=tools.switches.lines if tools is not None else (),
        orders_named=tools is not None and tools.switches.orders_named,
        tool_prefix=tools.tool_prefix if tools is not None else "",
    )


@dataclass(frozen=True)
class TurnTools:
    """The bridge a turn mounts and what its prompt says about its tools.

    Attributes:
        bridge: The turn's bridge session.
        sections: The connector and web source sections of its tools.
        order_tools: The bridge offers order tools, each gated by the trader.
        analyzer_mode: The platform routed orders to the sandbox when the turn
            opened.
        paper: The turn's bot trades on paper.
        web: The engine's own web tools are on this turn.
        toolkits: The toolkits the turn's bot may use, None for every one.
        switches: What the prompt says about the switches that keep an
            ability off.
        surface: The turn's surface, ``chat`` or ``chart``.
        tool_prefix: What the engine's tool list puts before each bridge
            tool's name (``MissingTools.prefix``), empty when its spec does not say.
        commands: The commands the engine's own shell may run this turn, and
            their cards; None keeps the shell off.
    """

    bridge: bridge_host.BridgeSession
    sections: tuple[prompts.PromptSection, ...]
    order_tools: bool = False
    analyzer_mode: bool = False
    paper: bool = False
    web: bool = False
    toolkits: frozenset[str] | None = None
    switches: builder.SwitchesTold = builder.SwitchesTold(lines=(), orders_named=False)
    surface: str = SURFACE_CHAT
    tool_prefix: str = ""
    commands: EngineCommands | None = None


def open_tools(context: ToolContext, spec: EngineSpec, *, orders: bool = True) -> TurnTools:
    """Open the turn's bridge and build the prompt sections for its tools.

    Call it on the request, before the claim: the toolkits and the sections
    read the database. The bridge is named after the conversation, so a
    resumed session sees the same tool names. The gated tools, order tools
    while trading is on and connector actions, are offered only when the
    engine's CLI waits on one MCP call long enough for the trader to answer.
    An engine with web tools of its own uses them while the chat allows the
    web, and is never offered OpenAlgo's.

    With ``orders`` false the bridge offers no order tool, while the prompt
    reads as it would with them: Codex keeps a thread's first instructions and
    is given changed ones as a new message, so one quick message must not
    change them.

    Raises:
        EngineRefusal: 500 when the bridge could not be opened; 400 on Windows when a
            Codex turn below Full access runs on a program never tested.
        SQLAlchemyError: The engine's saved switch could not be read.
    """
    proving = sandbox_to_prove(context, spec)
    ask_trader = bridge_host.can_ask_trader(spec.mcp_call_timeout)
    prefix = tool_prefix_of(spec)
    context = switches_named(context, spec.kind)
    own_web = bool(spec.confinement.web_tools)
    web = own_web and bool(context.web_search_enabled)
    if own_web:
        context = replace(context, web_search_enabled=False)
    try:
        bridge = bridge_host.open_session(
            context if orders else replace(context, trading_enabled=False),
            ask_trader=ask_trader,
            defer_tools=bool(spec.confinement.lookup_tools),
            engine_defers=spec.confinement.defers_mcp_tools,
            tool_prefix=prefix,
            needs_progress=bridge_host.waits_only_with_progress(spec.mcp_call_timeout),
            http=spec.bridge_mount == "acp_http",
            announced_only=spec.confinement.calls_announced,
            answer_bytes=spec.confinement.answer_bytes,
            connection_limit=spec.confinement.connections_per_chat,
        )
    except bridge_host.BridgeUnavailable as exc:
        raise EngineRefusal(exc.sentence, status=500, kind=ErrorKind.INTERNAL) from None
    try:
        sections = tuple(builder.tool_prompt_sections(context, approvals=ask_trader, own_web=web))
        told = builder.switches_told(context)
    except BaseException:
        bridge.close()
        raise
    commands = engine_commands(context, spec.kind, sandbox_fingerprint=proving)
    taught = command_prompt.section(context.commands, spec.kind) if commands else None
    if taught is not None:
        sections = (*sections, taught)
    order_tools = (
        any(bridge.gate(name) is RequestKind.ORDER for name in bridge.tool_names)
        if orders
        else ask_trader and builder.effective_tool_switches(context).trading
    )
    return TurnTools(
        bridge=bridge,
        sections=sections,
        order_tools=order_tools,
        analyzer_mode=bool(context.analyzer_mode),
        paper=context.paper,
        web=web,
        toolkits=context.offered_toolkits,
        switches=told,
        surface=context.surface,
        tool_prefix=prefix.format(server=bridge.name),
        commands=commands,
    )


def switches_named(context: ToolContext, kind: str) -> ToolContext:
    """``context`` without the command switches on an engine they would not turn on."""
    if kind in COMMAND_ENGINES:
        return context
    return replace(
        context,
        switches_off=context.switches_off - {switch.value for switch in switches.COMMAND_SWITCHES},
    )


def engine_commands(
    context: ToolContext, kind: str, *, sandbox_fingerprint: str | None = None
) -> EngineCommands | None:
    """The turn's commands on an engine that runs them with its own shell, or None.

    SECURITY: Grok and the other ACP engines get none: their shell is not mapped
    to a command level, so it stays off whatever the bot's level.
    """
    grant = context.commands
    if grant is None or kind not in COMMAND_ENGINES or not context.user_id:
        return None
    return EngineCommands(
        grant=command_engine.engine_grant(grant, kind),
        user_id=context.user_id,
        conversation_id=context.conversation_id,
        engine_kind=kind,
        sandbox_fingerprint=sandbox_fingerprint,
    )


def sandbox_to_prove(context: ToolContext, spec: EngineSpec) -> str | None:
    """The Codex program whose own sandbox this turn proves, or finds proved, before its
    thread starts (:mod:`~services.agent.commands.codex_canary`): one with commands below
    Full access; None otherwise, and for a program never tested off Windows.

    Raises:
        EngineRefusal: On Windows, the program was never tested, so nothing can be proved.
        SQLAlchemyError: The engine's saved switch could not be read.
    """
    grant = context.commands
    if grant is None or spec.kind != CODEX or not context.user_id:
        return None
    if not CODEX_POLICIES[grant.level].sandboxed:
        return None
    fingerprint = agent_engines_db.engine_switch(spec.kind).confined_fingerprint
    if fingerprint is None and codex_turn.ON_WINDOWS:
        raise EngineRefusal(codex_turn.sandbox_unproved(spec.title), kind=ErrorKind.CONFIG)
    return fingerprint


def command_sandbox_view(
    spec: EngineSpec, fingerprint: str | None, version: str | None
) -> dict[str, Any] | None:
    """What the saved check of ``spec``'s own command sandbox showed for the program
    tested as ``fingerprint`` (:func:`sandbox_to_prove`), as the Engines page says it:
    ``{"held": bool, "message": str}``; None before a check of the program installed now.
    """
    if spec.kind != CODEX or not fingerprint or confinement.program_changed(spec.kind, fingerprint):
        return None
    found = codex_canary.recorded(spec.kind)
    policies = {codex_canary.policy_key(p) for p in CODEX_POLICIES.values() if p.sandboxed}
    if found is None or found.fingerprint != fingerprint or found.policy not in policies:
        return None
    if found.result == codex_canary.ESCAPED:
        return {"held": False, "message": codex_turn.sandbox_escaped(spec.title)}
    installed = (
        f"version {bounded_text(version, MAX_MODEL_CHARS)}" if version else "the version installed"
    )
    sandbox = f"{found.windows_sandbox} sandbox" if found.windows_sandbox else "sandbox"
    return {
        "held": True,
        "message": f"{spec.title}'s {sandbox} held on this computer for {installed}: OpenAlgo's "
        "check command could not write outside its folder.",
    }


def effort_for(turn: EngineTurn, requested: str | None, row: AgProviderModel) -> str | None:
    """The composer's effort, else the row's default; None for an engine that takes
    none, and for a row whose model offers no level of an engine whose models each
    offer their own (:func:`levels_by_model`)."""
    spec = turn.spec
    by_model = levels_by_model(spec) and bool(row.supports_reasoning)
    if spec.kind not in TAKES_EFFORT and not by_model:
        return None
    effort = requested or str(row.default_reasoning_effort or "")
    return effort if effort in agent_db.REASONING_EFFORTS and effort != "off" else None


class _SessionStore:
    """A turn's ``on_session`` hook: stores the session its engine reports in the
    pin's generation the turn was claimed in, set by :func:`claim` before the
    turn starts.

    A write that fails is kept in this process, so the next turn still resumes
    the conversation, and written again by that turn's claim.
    """

    def __init__(self) -> None:
        self.generation: int | None = None

    def __call__(self, report: engine_run.SessionReport) -> None:
        generation = self.generation
        if generation is None:
            logger.error("Engine reply %s reported a session before its pin", report.run_id)
            return
        _store_session(int(report.conversation_id), generation, report.session_id)


def _store_session(conversation_id: int, generation: int, session_id: str) -> None:
    try:
        stored = agent_engines_db.store_session_id(conversation_id, generation, session_id)
    except SQLAlchemyError:
        logger.exception(
            "Could not store the engine session of conversation %s; the next turn stores it again",
            conversation_id,
        )
        with _unsaved_lock:
            _prune_deleted(time.monotonic())
            if conversation_id not in _deleted:
                _unsaved[conversation_id] = (generation, session_id)
        return
    with _unsaved_lock:
        if _unsaved.get(conversation_id, (None, None))[0] == generation:
            del _unsaved[conversation_id]
    if not stored:
        logger.info(
            "The engine session of conversation %s was not stored: it was edited or deleted",
            conversation_id,
        )


def _store_unsaved(conversation_id: int, generation: int) -> None:
    session_id = _unsaved_for(conversation_id, generation)
    if session_id is not None:
        _store_session(conversation_id, generation, session_id)


def on_breach(breach: engine_run.Breach) -> None:
    """The tripwire fired: switch the engine off, mark it unconfined, and audit it.

    A switch that cannot be saved now is kept in this process
    (``engine_run.tripped``) and saved again by the next refusal.
    """
    title = runs_on(breach.engine_kind)
    saved = save_breach(breach.engine_kind, breach.sentence)
    if not saved:
        logger.error(
            "The %s tripwire fired but its switch could not be saved; it stays off in this "
            "process and is saved again on the next request",
            title,
        )
    audit.append(
        audit.PHASE_DECISION,
        f"{TRIPWIRE_TOOL_PREFIX}{breach.engine_kind}",
        {"reason": breach.reason, "names": list(breach.names)},
        conversation_id=int(breach.conversation_id),
        run_id=breach.run_id,
        risk_verdict=f"tripwire:{breach.reason}",
        ok=False,
        response={"engine": title, "message": breach.sentence, "switched_off": saved},
    )


def claim(
    turn: EngineTurn,
    *,
    conversation_id: int,
    message: str,
    effort: str | None,
    sign_in_command: str | None,
    tools: TurnTools | None = None,
    model: str | None = None,
    files: Sequence[Attachment] = (),
    context_lines: Sequence[str] = (),
    background: bool = False,
) -> engine_run.EngineRun:
    """Claim the turn, then pin the conversation to its engine under the claim.

    ``model`` runs the turn on another model of the engine than the row's,
    the quick one. ``files`` are the message's accepted attachments: a text
    file's block joins the message and an image goes beside it.
    ``context_lines`` join the message's RIGHT NOW block, as an API turn's do.
    ``background`` is a turn the server started on its own, which takes a
    background engine slot.

    The run owns ``tools.bridge`` once claimed; on any refusal here the bridge
    is closed.

    The claim waits for the conversation's previous turn to be reaped and
    stored, and holds the conversation until this turn is stored too
    (``run.recorded``), so the caller stores the question after this returns
    and the transcript keeps its order. The caller gives the stored
    question's id to ``run.set_question``.

    Raises:
        EngineRefusal: 400 ``config`` for an engine that cannot start a turn;
            409 for a busy conversation, or one another turn pinned to a
            different engine meanwhile; 429 when every engine slot is taken.
        SQLAlchemyError: The pin could not be written; the claim is released.
    """
    bridge = tools.bridge if tools is not None else None
    try:
        run, store = _claim(
            turn,
            conversation_id,
            message,
            effort,
            sign_in_command,
            tools,
            model,
            files=files,
            context_lines=context_lines,
            background=background,
        )
    except BaseException:
        if bridge is not None:
            bridge.close()
        raise

    try:
        store.generation = _pin(turn, conversation_id)
    except BaseException:
        run.abandon()
        raise
    _store_unsaved(conversation_id, store.generation)
    return run


def _claim(
    turn: EngineTurn,
    conversation_id: int,
    message: str,
    effort: str | None,
    sign_in_command: str | None,
    tools: TurnTools | None,
    model: str | None = None,
    *,
    compact: bool = False,
    files: Sequence[Attachment] = (),
    context_lines: Sequence[str] = (),
    background: bool = False,
) -> tuple[engine_run.EngineRun, _SessionStore]:
    title = turn.spec.title
    try:
        request = TurnRequest(
            engine_kind=turn.spec.kind,
            conversation_id=conversation_id,
            message=""
            if compact
            else prompts.with_turn_context(
                with_text_files(message, files),
                now=datetime.now(builder.IST),
                extra_lines=context_lines,
            ),
            images=images_of(files),
            documents=_documents(files),
            system_prompt=system_prompt(tools=tools),
            model=model or turn_model(turn.spec, turn.target.model),
            effort=effort,
            session_id=turn.session_id,
            sign_in_command=sign_in_command,
            confinement=turn.confinement,
            bridge=tools.bridge if tools is not None else None,
            web=tools is not None and tools.web,
            compact=compact,
            background=background,
            commands=None if compact or tools is None else tools.commands,
        )
    except ValueError:
        raise EngineRefusal(
            f"OpenAlgo cannot pass this model or conversation to {title}. Start a new "
            f"conversation, or pick {title} again in a chat's model menu."
        ) from None
    store = _SessionStore()
    hooks = engine_run.TurnHooks(on_session=store, on_breach=on_breach)
    try:
        run = engine_run.claim_turn(request, hooks, wait=CLAIM_WAIT_S, until_recorded=True)
    except engine_run.EngineUnavailable as exc:
        raise EngineRefusal(exc.sentence) from None
    except engine_run.TurnRefused as exc:
        raise EngineRefusal(exc.sentence, status=exc.status_code, kind=ERROR_KIND_BUSY) from None
    return run, store


@dataclass(frozen=True)
class Compacted:
    """How a compaction the trader asked for ended.

    Attributes:
        row: The ``compaction`` row stored for the divider, or None.
        sentence: Why there is no row, for the trader; empty with one.
    """

    row: dict | None
    sentence: str = ""


def compact_now(
    row: AgProviderModel, conversation_id: int, *, sign_in_command: str | None
) -> Compacted:
    """Have the conversation's engine condense its session now, and store the divider.

    Claude Code writes the summary into a fork of the session, which the chat
    resumes from once the run ends cleanly after the fork's ``compact_boundary``;
    Codex condenses its thread in place (``thread/compact/start``). The run is claimed like a
    chat turn, so no answer runs beside it, and holds the conversation until the
    divider is stored, so it lands before the next question.

    Runs on the request's greenlet or thread for up to :data:`COMPACT_LIMIT_S`.

    Raises:
        EngineRefusal: As :func:`check_turn`; 409 for a chat the engine has not
            answered yet, a busy one, or one edited meanwhile; 429 when every
            engine slot is taken.
        SQLAlchemyError: The pin could not be read or written.
    """
    turn = check_turn(row, surface=SURFACE_CHAT, conversation_id=conversation_id)
    title = turn.spec.title
    if turn.session_id is None:
        raise EngineRefusal(
            NOTHING_TO_COMPACT.format(title=title), status=409, kind=ErrorKind.INPUT
        )
    run, store = _claim(turn, conversation_id, "", None, sign_in_command, None, compact=True)
    try:
        store.generation = _pin(turn, conversation_id)
    except BaseException:
        run.abandon()
        raise
    _store_unsaved(conversation_id, store.generation)
    frames, timed_out = agent_stream.drain_engine_turn(run, COMPACT_LIMIT_S)
    try:
        return _compacted(conversation_id, title, frames, timed_out)
    finally:
        run.recorded()
        reap_wait = engine_run.REAP_LIMIT_S + engine_run.DELIVER_LIMIT_S
        if not real_threading.wait_for(run.released, reap_wait):
            logger.warning("The compaction %s was not reaped in time", run.run_id)


def _compacted(
    conversation_id: int, title: str, frames: list[dict[str, Any]], timed_out: bool
) -> Compacted:
    if timed_out:
        return Compacted(None, COMPACT_TOO_LONG.format(title=title))
    for frame in frames:
        message = frame.get("message")
        if frame.get("type") == "error" and isinstance(message, str) and message.strip():
            return Compacted(None, message)
    if not any(frame.get("type") == "compaction" for frame in frames):
        return Compacted(None, NOT_COMPACTED.format(title=title))
    stored, error = agent_db.add_message(
        conversation_id,
        "compaction",
        "",
        notices=[{"type": "compaction", "by": COMPACTED_BY_ENGINE}],
    )
    if stored is None:
        logger.warning(
            "Could not store the compaction of conversation %s: %s", conversation_id, error
        )
        return Compacted(None, COMPACT_NOT_SAVED.format(title=title))
    return Compacted(stored)


def images_of(files: Sequence[Attachment]) -> tuple[TurnImage, ...]:
    """The pictures among ``files``, as an engine takes them."""
    return tuple(
        TurnImage(item.mime, base64.b64encode(item.data).decode("ascii"))
        for item in files
        if item.kind == "image"
    )


def _documents(files: Sequence[Attachment]) -> tuple[TurnDocument, ...]:
    return tuple(
        TurnDocument(item.name, item.mime, base64.b64encode(item.data).decode("ascii"))
        for item in files
        if item.kind == "pdf"
    )


def _pin(turn: EngineTurn, conversation_id: int) -> int:
    """Pin the conversation to ``turn``'s engine under its admission; the pin's generation.

    Raises:
        EngineRefusal: 409 for a conversation that runs on something else, or
            whose pin or session changed since ``turn`` read them (an edit, or
            the session of the turn this one waited for).
        SQLAlchemyError: The pin could not be read or written.
    """
    kind = turn.spec.kind
    with _admission.hold(conversation_id):
        pinned = agent_engines_db.pin_conversation(conversation_id, kind)
    if pinned is None or pinned.engine_kind != kind:
        current = None if pinned is None else pinned.engine_kind
        raise EngineRefusal(pin_sentence(current, kind), status=409, kind=ErrorKind.INPUT)
    edited = turn.generation is not None and pinned.generation != turn.generation
    if edited or _session_to_resume(conversation_id, pinned) != turn.session_id:
        raise EngineRefusal(CHANGED_MEANWHILE, status=409, kind=ErrorKind.INPUT)
    return pinned.generation
