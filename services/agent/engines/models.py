# Partly ported from OpenMausBot (server/drivers/codex-catalog.ts, server/drivers/acp/opencode-probe.ts), Copyright 2026 Milind Soni and OpenMausBot contributors, Apache License 2.0; changed: ported to Python and adapted.
"""The models each engine can run, as Agent settings shows them.

A CLI that can list its models is asked: Codex's app-server answers
``model/list`` for the signed-in account. For the others OpenAlgo shows the
list in the engine's spec. Asking starts the CLI and takes a second or two, so
an answer is kept for :data:`MODELS_TTL_S` per program and for the sign-ins and
saved keys it was listed under, and a forced refresh ("Check again", a sign-in,
a sign-out) asks afresh. A program with a catalog of its own
(``ModelList.refresh``) answers from it, except when a refetch reads it again.
Nothing is read from a CLI's own files.
"""

from __future__ import annotations

import re
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from services.agent.engines import keys as engine_keys
from services.agent.engines import procs
from services.agent.engines.acp import sessions as acp_sessions
from services.agent.engines.jsonrpc import Channel, ChannelClosed, RpcError
from services.agent.engines.procs import (
    DEVNULL,
    PIPE,
    ArgvRefused,
    ProbeCapture,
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
_MODEL_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/+\[\]-]{0,127}")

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
    reader = LIVE_READERS[spec.protocol]
    started = time.monotonic()
    deadline = started + MODELS_TIMEOUT_S + settle_s
    settle_until = started + settle_s if settle_s else None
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
    try:
        options, default = reader(
            spec, Channel(proc, output_cap=MODELS_OUTPUT_CAP), deadline, cwd, settle_until
        )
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
    listed_under: str
    models: EngineModels
    kept_at: float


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


def _kept_answer(spec: EngineSpec, argv: tuple[str, ...], listed_under: str) -> EngineModels | None:
    with _kept_lock:
        kept = _kept.get(spec.kind)
    if kept is None or kept.spec != spec or kept.argv != argv or kept.listed_under != listed_under:
        return None
    if time.monotonic() - kept.kept_at > MODELS_TTL_S:
        return None
    return kept.models


def _keep(spec: EngineSpec, argv: tuple[str, ...], listed_under: str, models: EngineModels) -> None:
    with _kept_lock:
        _kept[spec.kind] = _Kept(spec, argv, listed_under, models, time.monotonic())
        if models.source == "cli":
            _listed_last[spec.kind] = (spec, models.options)


def known_models(spec: EngineSpec) -> tuple[EngineModel, ...]:
    """The models already known for ``spec``, without starting its program.

    The spec's own list, or the last list its program gave, kept when a later
    listing fails; empty when the program has not given one yet.
    """
    if not spec.models.live_args:
        return spec.models.listed
    with _kept_lock:
        listed = _listed_last.get(spec.kind)
    return listed[1] if listed is not None and listed[0] == spec else ()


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
        refetch: Have a program with a catalog of its own read it again past
            its cache (``ModelList.refresh``) before it answers.
    """
    if not spec.models.live_args:
        return _listed(spec)
    if signed_in is False:
        return EngineModels(None, note=f"Sign in to {spec.title} to see its models.")
    if signed_in is None:
        return EngineModels(
            None,
            note=f"OpenAlgo lists {spec.title}'s models once {spec.title} reports its sign-in.",
        )
    program = tuple(argv)
    listed_under = _listed_under(spec)
    if not (fresh or refetch):
        kept = _kept_answer(spec, program, listed_under)
        if kept is not None:
            return kept
    refresh = spec.models.refresh
    if refresh is None:
        found = _read_live(spec, argv, env=env, cwd=cwd)
    elif refetch:
        found = _refetched(spec, refresh, argv, env=env, cwd=cwd)
    else:
        found = _read_live(spec, argv, env={**env, **refresh.cache_only}, cwd=cwd)
    _keep(spec, program, listed_under, found)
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
