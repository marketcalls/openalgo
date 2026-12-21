# Partly ported from OpenMausBot (server/drivers/codex-catalog.ts, server/drivers/acp/opencode-probe.ts), Copyright 2026 Milind Soni and OpenMausBot contributors, Apache License 2.0; changed: ported to Python and adapted.
"""The models each engine can run, as Agent settings shows them.

A CLI that can list its models is asked: Codex's app-server answers
``model/list`` for the signed-in account, and an ACP engine opens a session of
its own whose ``configOptions`` offer them, read by the spec's
``ModelList.acp_models`` (the session deleted again when the agent offers that)
or, held and prepared as a turn's, by :func:`parse_session_models`. For
the others OpenAlgo shows the list in the engine's spec. Asking starts the CLI
and takes a second or two, so an answer is kept for :data:`MODELS_TTL_S` per
program and for the sign-ins and saved keys it was listed under, and a forced
refresh ("Check again", a sign-in, a sign-out) asks afresh. A program with a
catalog of its own (``ModelList.refresh``) answers from it, except when a
refetch reads it again. Nothing is read from a CLI's own files.

An ACP engine without ``acp_models`` starts as a turn starts it: the same
program, arguments and environment, in a working folder checked for project
markers as a turn's is, its home held and prepared as a turn's
(``AcpLaunch.prepare``) until the session opens. It is asked ``initialize``
and ``session/new`` with no MCP server. Where it offers thinking levels
(``AcpLaunch.effort_option``), the session is switched to each other model in
turn while time is left, and
the levels it then offers are kept. The session is closed when the engine
offers ``session/close``, and the program is stopped. No prompt is ever sent,
so no model runs and no tool can. The spec's ``forget_session`` hook then
removes what the engine kept of that session. A turn comes first: the
listing does not start while one holds or wants the home, and stops the
program when one wants it before the session opened. Its answer is kept until
the program, its version or its sign-in changes.
"""

from __future__ import annotations

import re
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass, replace
from functools import partial
from pathlib import Path
from typing import Any, Literal

from services.agent.engines import keys as engine_keys
from services.agent.engines import procs
from services.agent.engines.acp import sessions as acp_sessions
from services.agent.engines.acp.launch import AcpLaunch
from services.agent.engines.jsonrpc import Channel, ChannelClosed, RpcError
from services.agent.engines.procs import (
    DEVNULL,
    PIPE,
    ArgvRefused,
    ProbeCapture,
    ScratchRootError,
    Stdio,
    close_pipes,
    kill_tree,
    run_probe,
)
from services.agent.engines.spec import CatalogRefresh, EngineModel, EngineSpec, ModelParser
from services.agent.engines.status import bounded_text
from utils import real_threading
from utils.logging import get_logger

logger = get_logger(__name__)

MODELS_TIMEOUT_S = 15.0
MODELS_TTL_S = 30 * 60.0
MODELS_OUTPUT_CAP = 8 * 1024 * 1024
#: Pages of ``model/list`` read at most, against a CLI whose cursor never ends.
MAX_PAGES = 20
PAGE_SIZE = 100
MAX_LABEL_CHARS = 80
#: Models read from one ACP session at most, and the levels of one model.
MAX_SESSION_MODELS = 200
MAX_LEVELS = 16
#: Groups within groups an ACP select is read through.
MAX_GROUP_DEPTH = 4
#: Seconds the survey of each model's levels leaves for closing the session.
CLOSE_RESERVE_S = 2.0
_MODEL_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/+\[\]-]{0,127}")
_LEVEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,31}")

ModelSource = Literal["cli", "openalgo"]


@dataclass(frozen=True)
class EngineModels:
    """An engine's models for the panel.

    ``source`` is ``cli`` when the program listed them for its account,
    ``openalgo`` for the spec's own list, and None when there is no list, with
    ``note`` saying why. ``default`` is the model the program uses when none is
    chosen, when the program said which. ``answered`` is True when the program
    gave its list, even an empty one.
    """

    source: ModelSource | None
    options: tuple[EngineModel, ...] = ()
    default: str | None = None
    note: str | None = None
    answered: bool = False


def parse_codex_models(rows: Sequence[object]) -> tuple[tuple[EngineModel, ...], str | None]:
    """The visible models in ``model/list`` pages, in the CLI's order, and its default."""
    options: list[EngineModel] = []
    seen: set[str] = set()
    default = None
    for row in rows:
        if not isinstance(row, dict) or row.get("hidden") is True:
            continue
        model_id = row.get("id")
        if not isinstance(model_id, str) or not _MODEL_ID.fullmatch(model_id) or model_id in seen:
            continue
        seen.add(model_id)
        label = bounded_text(row.get("displayName"), MAX_LABEL_CHARS) or model_id
        options.append(EngineModel(model_id, label))
        if row.get("isDefault") is True and default is None:
            default = model_id
    return tuple(options), default


def _codex_models(channel: Channel, deadline: float) -> tuple[tuple[EngineModel, ...], str | None]:
    channel.request(
        "initialize", {"clientInfo": {"name": "openalgo", "version": "1"}}, deadline=deadline
    )
    channel.notify("initialized", {})
    rows: list[object] = []
    cursor: str | None = None
    cursors_seen: set[str] = set()
    for _ in range(MAX_PAGES):
        page = channel.request(
            "model/list", {"cursor": cursor, "limit": PAGE_SIZE}, deadline=deadline
        )
        if not isinstance(page, dict):
            break
        data = page.get("data")
        if isinstance(data, list):
            rows.extend(data)
        next_cursor = page.get("nextCursor")
        if not isinstance(next_cursor, str) or not next_cursor or next_cursor in cursors_seen:
            break
        cursors_seen.add(next_cursor)
        cursor = next_cursor
    return parse_codex_models(rows)


#: The most of an ACP agent's model option read.
MAX_ACP_OPTIONS = 2000
#: How long the session the ACP listing opened may take to be deleted.
DELETE_TIMEOUT_S = 5.0


def acp_model_option(options: object) -> Mapping[str, Any] | None:
    """The ``select`` config option with id ``model`` in ``configOptions``, or None."""
    for option in options if isinstance(options, list) else ():
        if (
            isinstance(option, dict)
            and option.get("id") == "model"
            and option.get("type") == "select"
        ):
            return option
    return None


def acp_model_pairs(option: Mapping[str, Any]) -> list[tuple[str, str]]:
    """``(value, name)`` of every choice in an ACP select option, groups walked
    in order, the first of a repeated value kept."""
    pairs: list[tuple[str, str]] = []
    seen: set[str] = set()
    pending: list[object] = list(reversed(option.get("options") or []))
    while pending and len(pairs) < MAX_ACP_OPTIONS:
        entry = pending.pop()
        if not isinstance(entry, dict):
            continue
        value, name = entry.get("value"), entry.get("name")
        if isinstance(value, str) and value not in seen:
            seen.add(value)
            pairs.append((value, name if isinstance(name, str) else value))
        elif isinstance(entry.get("options"), list):
            pending.extend(reversed(entry["options"]))
    return pairs


def _acp_models(
    spec: EngineSpec, channel: Channel, deadline: float, cwd: Path, settle_until: float | None
) -> tuple[tuple[EngineModel, ...], str | None]:
    """An ACP agent's models: the model option of a session it opens in ``cwd``
    with no MCP server, which is deleted again when the agent offers that. With
    ``settle_until``, the option of a second session opened then, when it
    offers any."""
    reader = spec.models.acp_models
    if reader is None:
        raise ValueError(f"{spec.kind} has no ACP model reader")
    started = channel.request(
        "initialize",
        {
            "protocolVersion": 1,
            "clientInfo": {"name": "openalgo", "title": "OpenAlgo", "version": "1"},
            "clientCapabilities": {
                "fs": {"readTextFile": False, "writeTextFile": False},
                "terminal": False,
            },
        },
        deadline=deadline,
    )
    capabilities = started.get("agentCapabilities") if isinstance(started, dict) else None
    sessions = capabilities.get("sessionCapabilities") if isinstance(capabilities, dict) else None
    deletes = isinstance(sessions, dict) and isinstance(sessions.get("delete"), dict)
    listed = _models_in_new_session(spec, channel, deadline, cwd, deletes=deletes)
    if settle_until is None:
        return listed
    procs.probe_worker.wait_serving_urgent(max(0.0, settle_until - time.monotonic()))
    later = _models_in_new_session(spec, channel, deadline, cwd, deletes=deletes)
    return later if later[0] else listed


def _models_in_new_session(
    spec: EngineSpec, channel: Channel, deadline: float, cwd: Path, *, deletes: bool
) -> tuple[tuple[EngineModel, ...], str | None]:
    reader = spec.models.acp_models
    assert reader is not None
    opened = channel.request("session/new", {"cwd": str(cwd), "mcpServers": []}, deadline=deadline)
    opened = opened if isinstance(opened, dict) else {}
    session_id = opened.get("sessionId")
    acp_sessions.record_made(spec, session_id)
    try:
        option = acp_model_option(opened.get("configOptions"))
        if option is None:
            return (), None
        current = option.get("currentValue")
        return reader(acp_model_pairs(option), current if isinstance(current, str) else None)
    finally:
        if deletes and isinstance(session_id, str):
            _delete_session(spec, channel, session_id)


def _delete_session(spec: EngineSpec, channel: Channel, session_id: str) -> None:
    try:
        channel.request(
            "session/delete",
            {"sessionId": session_id},
            deadline=time.monotonic() + DELETE_TIMEOUT_S,
        )
    except (TimeoutError, ChannelClosed, RpcError) as exc:
        logger.warning(f"{spec.title} kept the session OpenAlgo listed its models in: {exc}")
        return
    acp_sessions.forget_made(spec, session_id)


def _codex_reader(
    _spec: EngineSpec, channel: Channel, deadline: float, _cwd: Path, _settle_until: float | None
) -> tuple[tuple[EngineModel, ...], str | None]:
    return _codex_models(channel, deadline)


def _config_option(options: object, option_id: str | None) -> Mapping[str, Any] | None:
    for option in options if isinstance(options, list) else ():
        if isinstance(option, dict) and option_id and option.get("id") == option_id:
            return option
    return None


def _select_values(entries: object, depth: int = 0) -> Iterator[tuple[str, object]]:
    """Each ``(value, name)`` of a select's options, those of its groups included."""
    if depth > MAX_GROUP_DEPTH or not isinstance(entries, list):
        return
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        value = entry.get("value")
        if isinstance(value, str):
            yield value, entry.get("name")
        else:
            yield from _select_values(entry.get("options"), depth + 1)


def session_levels(options: object, effort_option: str | None) -> tuple[str, ...]:
    """The thinking levels a session's ``configOptions`` offer under ``effort_option``."""
    found = _config_option(options, effort_option)
    levels: list[str] = []
    for value, _name in _select_values(found.get("options") if found else None):
        if _LEVEL.fullmatch(value) and value not in levels and len(levels) < MAX_LEVELS:
            levels.append(value)
    return tuple(levels)


def parse_session_models(
    options: object, model_option: str | None, effort_option: str | None = None
) -> tuple[tuple[EngineModel, ...], str | None]:
    """The models an ACP session's ``configOptions`` offer under ``model_option``,
    flat or in groups, in its order, named by each option's name, and the current
    one, which carries the levels ``effort_option`` offers."""
    found = _config_option(options, model_option)
    if found is None:
        return (), None
    current = found.get("currentValue")
    levels = session_levels(options, effort_option)
    models: list[EngineModel] = []
    seen: set[str] = set()
    for value, name in _select_values(found.get("options")):
        if value in seen or not _MODEL_ID.fullmatch(value):
            continue
        seen.add(value)
        label = bounded_text(name, MAX_LABEL_CHARS) or value
        models.append(EngineModel(value, label, levels=levels if value == current else ()))
        if len(models) >= MAX_SESSION_MODELS:
            break
    return tuple(models), current if isinstance(current, str) and current in seen else None


def _surveyed(
    channel: Channel,
    launch: AcpLaunch,
    session_id: str,
    models: tuple[EngineModel, ...],
    current: str | None,
    until: float,
) -> tuple[EngineModel, ...]:
    """``models``, each the session switches to before ``until`` with the levels it
    then offers. A model the engine refuses, or does not echo, keeps none, as do
    those after the engine stopped answering."""
    if launch.effort_option is None:
        return models
    surveyed: list[EngineModel] = []
    for index, model in enumerate(models):
        if model.id == current or time.monotonic() >= until:
            surveyed.append(model)
            continue
        params = {"sessionId": session_id, "configId": launch.model_option, "value": model.id}
        try:
            answer = channel.request("session/set_config_option", params, deadline=until)
        except (RpcError, TimeoutError):
            answer = None
        except ChannelClosed:
            return (*surveyed, *models[index:])
        options = answer.get("configOptions") if isinstance(answer, dict) else None
        echoed = _config_option(options, launch.model_option)
        if echoed is not None and echoed.get("currentValue") == model.id:
            model = replace(model, levels=session_levels(options, launch.effort_option))
        surveyed.append(model)
    return tuple(surveyed)


def _closes(initialized: Mapping[str, Any]) -> bool:
    capabilities = initialized.get("agentCapabilities")
    sessions = capabilities.get("sessionCapabilities") if isinstance(capabilities, dict) else None
    return isinstance(sessions, dict) and isinstance(sessions.get("close"), dict)


class _Listing:
    """One ACP model listing: its hold on the engine's home, given up when a turn
    wants the home, and the session it opened."""

    def __init__(self) -> None:
        self.session_id: str | None = None
        self.gave_way = False
        self._lock = real_threading.Lock()
        self._proc: Any = None

    def give_way(self) -> None:
        """Stop the engine, or keep it from starting: a turn wants the home."""
        with self._lock:
            self.gave_way = True
            proc = self._proc
        if proc is not None:
            kill_tree(proc)

    def started(self, proc: Any) -> bool:
        """Whether the engine just started may run: no turn wanted the home first."""
        with self._lock:
            if not self.gave_way:
                self._proc = proc
            return not self.gave_way


class HomeWanted(Exception):
    """A turn wanted the engine's home, so the listing did not finish."""


def _session_models(
    launch: AcpLaunch,
    hello: Mapping[str, Any],
    cwd: str,
    opened: Callable[[], None],
    listing: _Listing,
    channel: Channel,
    deadline: float,
) -> tuple[tuple[EngineModel, ...], str | None]:
    """Open a session of the engine's own, after ``initialize`` with ``hello``, and
    read the models it offers; ``opened`` is called once ``session/new`` is
    answered, and ``listing`` keeps the session's id. Never a prompt."""
    try:
        initialized = channel.request("initialize", hello, deadline=deadline)
        if not isinstance(initialized, dict) or (
            initialized.get("protocolVersion") != hello["protocolVersion"]
        ):
            return (), None
        session = channel.request("session/new", {"cwd": cwd, "mcpServers": []}, deadline=deadline)
    finally:
        opened()
    if not isinstance(session, dict):
        return (), None
    models, current = parse_session_models(
        session.get("configOptions"), launch.model_option, launch.effort_option
    )
    session_id = session.get("sessionId")
    if not isinstance(session_id, str) or not session_id:
        return models, current
    listing.session_id = session_id
    models = _surveyed(channel, launch, session_id, models, current, deadline - CLOSE_RESERVE_S)
    if _closes(initialized):
        with suppress(RpcError, TimeoutError, ChannelClosed):
            channel.request("session/close", {"sessionId": session_id}, deadline=deadline)
    return models, current


#: Reads the models of a program started for the listing, over its channel, by a deadline.
ChannelReader = Callable[[Channel, float], tuple[tuple[EngineModel, ...], str | None]]
LiveReader = Callable[
    [EngineSpec, Channel, float, Path, float | None],
    tuple[tuple[EngineModel, ...], str | None],
]

#: How each protocol lists models, for a spec whose ``ModelList`` has ``live_args``.
LIVE_READERS: Mapping[str, LiveReader] = {
    "codex_app_server": _codex_reader,
    "acp": _acp_models,
}


def _not_listed(spec: EngineSpec) -> EngineModels:
    return EngineModels(
        None, note=f"{spec.title} did not list its models. Check again in a moment."
    )


def _too_slow(spec: EngineSpec) -> EngineModels:
    return EngineModels(
        None,
        note=(
            f"{spec.title} took longer than {MODELS_TIMEOUT_S:g} seconds to list its "
            "models. The machine may be busy; check again."
        ),
    )


def _found(spec: EngineSpec, options: tuple[EngineModel, ...], default: str | None) -> EngineModels:
    if not options:
        return EngineModels(
            None, note=f"{spec.title} listed no models for this account.", answered=True
        )
    return EngineModels("cli", options, default, answered=True)


def _read_printed(
    spec: EngineSpec,
    parse: ModelParser,
    argv: Sequence[str],
    *,
    env: Mapping[str, str],
    cwd: Path,
) -> EngineModels:
    """Run the spec's ``live_args`` and read the models it prints with ``parse``."""
    out = run_probe(
        [*argv, *spec.models.live_args],
        env=env,
        cwd=cwd,
        timeout=MODELS_TIMEOUT_S,
        purpose="models",
        capture=ProbeCapture(cap=MODELS_OUTPUT_CAP, stderr=False),
    )
    if out.timed_out:
        return _too_slow(spec)
    if out.error is not None or out.truncated or out.returncode != 0:
        logger.warning(f"{spec.title} did not list its models (exit code {out.returncode})")
        return _not_listed(spec)
    options, default = parse(out)
    return _found(spec, options, default)


def _read_live(
    spec: EngineSpec,
    argv: Sequence[str],
    *,
    env: Mapping[str, str],
    cwd: Path,
    settle_s: float = 0.0,
) -> EngineModels:
    """Start the CLI with the spec's ``live_args`` and ask it, after ``settle_s``
    again in a second session. Call from a real thread."""
    if spec.models.parse is not None:
        return _read_printed(spec, spec.models.parse, argv, env=env, cwd=cwd)
    started_at = time.monotonic()
    deadline = started_at + MODELS_TIMEOUT_S + settle_s
    settle_until = started_at + settle_s if settle_s else None
    if lists_from_session(spec) and isinstance(spec.launch, AcpLaunch):
        return _read_session(spec, spec.launch, argv, env=env, deadline=deadline)
    live = LIVE_READERS[spec.protocol]

    def reader(channel: Channel, until: float) -> tuple[tuple[EngineModel, ...], str | None]:
        return live(spec, channel, until, cwd, settle_until)

    return _ask(spec, reader, argv, env=env, cwd=cwd, deadline=deadline)


def _read_session(
    spec: EngineSpec,
    launch: AcpLaunch,
    argv: Sequence[str],
    *,
    env: Mapping[str, str],
    deadline: float,
) -> EngineModels:
    """Ask an ACP engine for a session of its own, in a working folder of a turn's
    kind, its home held and prepared as a turn's until that session opens.

    Raises:
        HomeWanted: A turn held or wanted the home first.
    """
    from services.agent.engines.acp import core as acp_core

    try:
        cwd = procs.conversation_dir(f"models-{spec.kind}")
    except ScratchRootError as exc:
        return EngineModels(None, note=exc.sentence)
    listing = _Listing()
    if launch.prepare is not None and not acp_core.hold_home(
        spec.kind, listing, lambda: False, gives_way=listing.give_way
    ):
        raise HomeWanted
    own_env = dict(env)
    try:
        if launch.prepare is not None:
            try:
                launch.prepare(own_env)
            except OSError:
                logger.exception(f"Could not prepare {spec.title}'s home to list its models")
                return _not_listed(spec)
        if launch.turn_env is not None:
            own_env.update(launch.turn_env(own_env, None, False, None))
        opened = partial(acp_core.free_home, spec.kind, listing)
        hello = acp_core.initialize_params()
        reader = partial(_session_models, launch, hello, str(cwd), opened, listing)
        found = _ask(
            spec, reader, argv, env=own_env, cwd=cwd, deadline=deadline, started=listing.started
        )
    finally:
        acp_core.free_home(spec.kind, listing)
    if listing.session_id is not None:
        _forget_session(spec, own_env, listing.session_id)
    if listing.gave_way:
        raise HomeWanted
    return found


#: The spec hook that removes what an engine kept of the session its model listing
#: opened, called with the child's environment and the session's id once the
#: engine has stopped.
FORGET_SESSION = "forget_session"


def _forget_session(spec: EngineSpec, env: Mapping[str, str], session_id: str) -> None:
    forget = spec.hooks.get(FORGET_SESSION)
    if forget is None:
        return
    try:
        forget(env, session_id)
    except OSError as exc:
        logger.warning(
            f"Could not remove the session {spec.title} kept of its model listing: {exc}"
        )


#: The spec hook that describes, without opening them, the files an engine keeps
#: its sign-in in, called with no arguments. A list is kept for one description,
#: so signing in again, even to another account, lists the models again.
SIGN_IN_STAMP = "sign_in_stamp"


def _sign_in_stamp(spec: EngineSpec) -> object:
    """What :data:`SIGN_IN_STAMP` says of ``spec``'s sign-in files; an object equal
    to no other when they cannot be looked at."""
    stamp = spec.hooks.get(SIGN_IN_STAMP)
    if stamp is None:
        return None
    try:
        return stamp()
    except (OSError, procs.ScratchRootError) as exc:
        logger.warning(f"Could not look at {spec.title}'s sign-in files: {exc}")
        return object()


def lists_from_session(spec: EngineSpec) -> bool:
    """Whether ``spec`` lists its models in a session of its own, held and prepared
    as a turn's (an ACP engine with ``live_args``, no printed list and no
    ``ModelList.acp_models``)."""
    return (
        isinstance(spec.launch, AcpLaunch)
        and bool(spec.models.live_args)
        and spec.models.parse is None
        and spec.models.acp_models is None
    )


def _busy(spec: EngineSpec) -> EngineModels:
    return EngineModels(
        None,
        note=f"{spec.title} is starting a chat. Choose Check again in a moment to see its models.",
    )


def _ask(
    spec: EngineSpec,
    reader: ChannelReader,
    argv: Sequence[str],
    *,
    env: Mapping[str, str],
    cwd: Path,
    deadline: float,
    started: Callable[[Any], bool] | None = None,
) -> EngineModels:
    try:
        proc = procs.spawn(
            [*argv, *spec.models.live_args],
            env=env,
            cwd=cwd,
            purpose="models",
            stdio=Stdio(stdin=PIPE, stdout=PIPE, stderr=DEVNULL),
        )
    except (ArgvRefused, OSError):
        logger.exception(f"Could not start {spec.title} to list its models")
        return _not_listed(spec)
    if started is not None and not started(proc):
        kill_tree(proc)
        close_pipes(proc)
        return _not_listed(spec)
    try:
        options, default = reader(Channel(proc, output_cap=MODELS_OUTPUT_CAP), deadline)
    except TimeoutError:
        return _too_slow(spec)
    except (ChannelClosed, RpcError) as exc:
        logger.warning(f"{spec.title} did not list its models: {exc}")
        return _not_listed(spec)
    finally:
        kill_tree(proc)
        close_pipes(proc)
    return _found(spec, options, default)


@dataclass(frozen=True)
class _Kept:
    spec: EngineSpec
    argv: tuple[str, ...]
    version: str | None
    sign_in: object
    listed_under: str
    models: EngineModels
    kept_at: float
    lasting: bool


_kept_lock = real_threading.Lock()
#: One answer per engine kind, for the spec and program that gave it: one
#: program can run as specs that keep their sign-ins apart.
_kept: dict[str, _Kept] = {}
#: The models of the last answer per engine kind that listed some, with its spec.
_listed_last: dict[str, tuple[EngineSpec, tuple[EngineModel, ...]]] = {}


def _listed_under(spec: EngineSpec) -> str:
    """The sign-ins and saved keys a listing of ``spec`` answers for, by
    provider, type and digest only."""
    signed = sorted(
        (str(row.get("provider")), str(row.get("type")))
        for row in (spec.sign_ins() if spec.sign_ins is not None else [])
        if row.get("type") is not None
    )
    return f"{signed}#{engine_keys.signature(spec)}"


def _kept_answer(
    spec: EngineSpec,
    argv: tuple[str, ...],
    version: str | None,
    sign_in: object,
    listed_under: str,
    *,
    any_age: bool = False,
) -> EngineModels | None:
    """The answer kept for this program at this version, sign-in and these saved
    keys; one older than :data:`MODELS_TTL_S` only when it lasts (a session
    listing's list) or for ``any_age``."""
    with _kept_lock:
        kept = _kept.get(spec.kind)
    if kept is None or kept.spec != spec or kept.listed_under != listed_under:
        return None
    if (kept.argv, kept.version, kept.sign_in) != (argv, version, sign_in):
        return None
    fresh = time.monotonic() - kept.kept_at <= MODELS_TTL_S
    return kept.models if fresh or kept.lasting or any_age else None


def _keep(
    spec: EngineSpec,
    argv: tuple[str, ...],
    version: str | None,
    sign_in: object,
    listed_under: str,
    models: EngineModels,
    lasting: bool,
) -> None:
    with _kept_lock:
        _kept[spec.kind] = _Kept(
            spec, argv, version, sign_in, listed_under, models, time.monotonic(), lasting
        )
        if models.source == "cli":
            _listed_last[spec.kind] = (spec, models.options)


def _forget_kind(kind: str) -> None:
    """Drop the answer and the last list kept for ``kind``."""
    with _kept_lock:
        _kept.pop(kind, None)
        _listed_last.pop(kind, None)


def _forget_other_sign_in(kind: str, sign_in: object) -> None:
    """Drop the answer and the last list kept for ``kind`` under another sign-in."""
    with _kept_lock:
        kept = _kept.get(kind)
        if kept is not None and kept.sign_in != sign_in:
            del _kept[kind]
            _listed_last.pop(kind, None)


def known_models(spec: EngineSpec) -> tuple[EngineModel, ...]:
    """The models already known for ``spec``, without starting its program.

    The spec's own list, or the last list its program gave, kept when a later
    listing fails; empty when the program has not given one yet.
    """
    if not spec.models.live_args and "models" not in spec.hooks:
        return spec.models.listed
    with _kept_lock:
        listed = _listed_last.get(spec.kind)
    return listed[1] if listed is not None and listed[0] == spec else ()


def keep_listed(spec: EngineSpec, options: tuple[EngineModel, ...]) -> None:
    """Keep the models a spec's own ``models`` hook listed, for :func:`known_models`."""
    with _kept_lock:
        _listed_last[spec.kind] = (spec, options)


def forget() -> None:
    """Drop every kept answer."""
    with _kept_lock:
        _kept.clear()
        _listed_last.clear()


def _listed(spec: EngineSpec) -> EngineModels:
    if not spec.models.listed:
        return EngineModels(None)
    return EngineModels("openalgo", spec.models.listed)


def outdated_models(spec: EngineSpec) -> EngineModels:
    """The models for a program older than the spec's floor, which is never asked."""
    if spec.models.live_args:
        return EngineModels(None, note=f"Update {spec.title} to see its models.")
    return _listed(spec)


def engine_models(
    spec: EngineSpec,
    argv: Sequence[str],
    *,
    signed_in: bool | None,
    env: Mapping[str, str],
    cwd: Path,
    fresh: bool = False,
    version: str | None = None,
    refetch: bool = False,
) -> EngineModels:
    """The models ``spec`` can run, for an installed program. Call from a real thread.

    Args:
        spec: The engine.
        argv: The resolved command for its program (discovery's argv).
        signed_in: The program's own answer about its sign-in; a program is
            asked for its models only once it says it is signed in.
        env: ``child_env(spec, "models", ...)``: what a turn would get.
        cwd: The probe folder.
        fresh: Ask the program even when an answer is kept.
        version: The program's version; an answer is kept for one version.
        refetch: Have a program with a catalog of its own read it again past
            its cache (``ModelList.refresh``) before it answers.
    """
    if not spec.models.live_args:
        return _listed(spec)
    if signed_in is False:
        _forget_kind(spec.kind)
        return EngineModels(None, note=f"Sign in to {spec.title} to see its models.")
    if signed_in is None:
        return EngineModels(
            None,
            note=f"OpenAlgo lists {spec.title}'s models once {spec.title} reports its sign-in.",
        )
    program = tuple(argv)
    sign_in = _sign_in_stamp(spec)
    _forget_other_sign_in(spec.kind, sign_in)
    listed_under = _listed_under(spec)
    if not (fresh or refetch):
        kept = _kept_answer(spec, program, version, sign_in, listed_under)
        if kept is not None:
            return kept
    refresh = spec.models.refresh
    try:
        if refresh is None:
            found = _read_live(spec, argv, env=env, cwd=cwd)
        elif refetch:
            found = _refetched(spec, refresh, argv, env=env, cwd=cwd)
        else:
            found = _read_live(spec, argv, env={**env, **refresh.cache_only}, cwd=cwd)
    except HomeWanted:
        kept = _kept_answer(spec, program, version, sign_in, listed_under, any_age=True)
        return kept or _busy(spec)
    lasting = lists_from_session(spec) and found.source == "cli"
    _keep(spec, program, version, sign_in, listed_under, found, lasting)
    return found


def _refetched(
    spec: EngineSpec,
    refresh: CatalogRefresh,
    argv: Sequence[str],
    *,
    env: Mapping[str, str],
    cwd: Path,
) -> EngineModels:
    if refresh.args:
        out = run_probe(
            [*argv, *refresh.args],
            env=env,
            cwd=cwd,
            timeout=refresh.args_timeout_s,
            purpose="models",
            capture=ProbeCapture(cap=MODELS_OUTPUT_CAP, stderr=False),
        )
        if out.timed_out or out.error is not None or out.returncode != 0:
            logger.warning(f"{spec.title} did not read its model catalog again")
    if not refresh.settle_s:
        return _read_live(spec, argv, env={**env, **refresh.cache_only}, cwd=cwd)
    return _read_live(spec, argv, env=env, cwd=cwd, settle_s=refresh.settle_s)
