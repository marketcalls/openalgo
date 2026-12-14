# Partly ported from OpenMausBot (server/drivers/codex-catalog.ts), Copyright 2026 Milind Soni and OpenMausBot contributors, Apache License 2.0; changed: ported to Python and adapted.
"""The models each engine can run, as Agent settings shows them.

A CLI that can list its models is asked: Codex's app-server answers
``model/list`` for the signed-in account. For the others OpenAlgo shows the
list in the engine's spec. Asking starts the CLI and takes a second or two, so
an answer is kept for :data:`MODELS_TTL_S` per program, and a forced refresh
("Check again", a sign-in, a sign-out) asks afresh. Nothing is read from a
CLI's own files.
"""

from __future__ import annotations

import re
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from services.agent.engines import procs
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
from services.agent.engines.spec import EngineModel, EngineSpec, ModelParser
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
    chosen, when the program said which.
    """

    source: ModelSource | None
    options: tuple[EngineModel, ...] = ()
    default: str | None = None
    note: str | None = None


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


LiveReader = Callable[[Channel, float], tuple[tuple[EngineModel, ...], str | None]]

#: How each protocol lists models, for a spec whose ``ModelList`` has ``live_args``.
LIVE_READERS: Mapping[str, LiveReader] = {"codex_app_server": _codex_models}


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
        return EngineModels(None, note=f"{spec.title} listed no models for this account.")
    return EngineModels("cli", options, default)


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
    spec: EngineSpec, argv: Sequence[str], *, env: Mapping[str, str], cwd: Path
) -> EngineModels:
    """Start the CLI with the spec's ``live_args`` and ask it. Call from a real thread."""
    if spec.models.parse is not None:
        return _read_printed(spec, spec.models.parse, argv, env=env, cwd=cwd)
    reader = LIVE_READERS[spec.protocol]
    deadline = time.monotonic() + MODELS_TIMEOUT_S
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
    argv: tuple[str, ...]
    models: EngineModels
    kept_at: float


_kept_lock = real_threading.Lock()
#: One answer per engine kind, for the program that gave it.
_kept: dict[str, _Kept] = {}
#: The models of the last answer per engine kind that listed some.
_listed_last: dict[str, tuple[EngineModel, ...]] = {}


def _kept_answer(kind: str, argv: tuple[str, ...]) -> EngineModels | None:
    with _kept_lock:
        kept = _kept.get(kind)
    if kept is None or kept.argv != argv or time.monotonic() - kept.kept_at > MODELS_TTL_S:
        return None
    return kept.models


def _keep(kind: str, argv: tuple[str, ...], models: EngineModels) -> None:
    with _kept_lock:
        _kept[kind] = _Kept(argv, models, time.monotonic())
        if models.source == "cli":
            _listed_last[kind] = models.options


def known_models(spec: EngineSpec) -> tuple[EngineModel, ...]:
    """The models already known for ``spec``, without starting its program.

    The spec's own list, or the last list its program gave, kept when a later
    listing fails; empty when the program has not given one yet.
    """
    if not spec.models.live_args:
        return spec.models.listed
    with _kept_lock:
        return _listed_last.get(spec.kind, ())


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
    if not fresh:
        kept = _kept_answer(spec.kind, program)
        if kept is not None:
            return kept
    found = _read_live(spec, argv, env=env, cwd=cwd)
    _keep(spec.kind, program, found)
    return found
