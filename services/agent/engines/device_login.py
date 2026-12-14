# Partly ported from OpenMausBot (server/drivers/device-auth.ts, server/drivers/codex-device-auth.ts, server/drivers/acp/grok.ts, shared/device-sign-in.ts, server/drivers/antigravity-acp.ts), Copyright 2026 Milind Soni and OpenMausBot contributors, Apache License 2.0; changed: ported to Python and adapted.
"""A vendor CLI's own device sign-in and sign-out, started from Agent settings.

Only for a spec whose ``sign_in.started_by_openalgo`` is True: Codex
(``codex login --device-auth``) and Grok Build (``grok login --device-auth``).
OpenAlgo starts the unmodified CLI and shows the page and the code it prints,
once both pass the spec's rules (:meth:`SignIn.accept_link`,
:meth:`SignIn.accept_code`). The vendor's page and the CLI do the rest.
Claude Code is signed in only in a terminal, so nothing here starts it.

An ``acp_browser`` sign-in (Antigravity) starts the CLI's ACP server and
sends ``initialize``, then ``authenticate`` with the spec's method. The CLI
opens the vendor's page in the browser of the machine running OpenAlgo and
takes the answer on a listener of its own, so the sign-in shows neither a
page nor a code; the routes offer it only to a browser on that machine. It
waits at most :data:`BROWSER_SIGN_IN_S` for the answer.

**For the routes.** All of these are safe from a request: none waits on a
child, and every wait polls a real Event with ``real_threading.wait_for``.

- :func:`start` -> :class:`LoginStatus`. Returns at once with ``starting``;
  the panel polls :func:`status` every 2 s while the state is live.
- :func:`status` -> :class:`LoginStatus`, the engine's newest sign-in.
- :func:`cancel` -> :class:`LoginStatus`, after the login's process tree is
  gone (bounded by ``wait``).
- :func:`sign_out` -> :class:`SignOutResult`: the CLI's own sign-out, then its
  status again. Waits for the outcome (bounded by ``wait``).
- :func:`can_sign_out` and :func:`link_hosts`, for the engine rows.

:meth:`LoginStatus.as_dict` is the ``EngineSignInFlow`` wire shape of
``frontend/src/api/agentEngines.ts``::

    {"kind", "flow_id", "state", "verification_url", "user_code",
     "expires_at" (unix seconds or None), "message" ("" while live)}

with ``state`` one of :data:`STATES`. :class:`SignInRefused` carries the
trader's sentence and an HTTP status (400 for an engine that is never signed
in from here, 409 otherwise); :class:`~services.agent.engines.spec.UnknownEngine`
is a 404.

**How a sign-in runs**, on its own ``engine-login-<kind>`` real thread:

1. Unless ``force``, ask the CLI's status; a working sign-in is kept.
2. Start the login in ``procs.login_dirs(kind)`` with ``discovery.env_for``
   (the one allowlist), stdout and stderr merged into one pipe, read without
   blocking into a :class:`~services.agent.engines.procs.BoundedBuffer`.
3. Show the page and code only once both pass the spec's rules. A page off
   the rules, more output than the buffer holds, no code within
   :data:`PROMPT_TIMEOUT_S`, the 15-minute expiry or a cancel kills the tree.
4. When the CLI exits by itself, ask its status again.
5. Once the CLI has run at all (its status included), discovery is asked to
   check it again before the outcome is published, so the engine rows never
   keep the answer from before a sign-in or sign-out.

Security invariants: the code, the page and the CLI's output are never
logged, never written to a file and never put in an error sentence; sign-in
state only ever comes from the CLI's own status command; nothing here reads,
stats or deletes a CLI's credential files.
"""

from __future__ import annotations

import json
import re
import time
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from services.agent import events
from services.agent.engines import discovery, procs
from services.agent.engines.lines import decode_object
from services.agent.engines.spec import ENGINE_KINDS, EngineSpec, SignIn, get_spec
from services.agent.engines.status import SignInStatus, check_sign_in
from utils import real_threading
from utils.logging import get_logger

logger = get_logger(__name__)

#: Sign-ins and sign-outs running at once, across every engine.
MAX_LOGIN_FLOWS = 2
#: How long one sign-in may wait for the person to enter the code.
LOGIN_LIFETIME_S = 15 * 60.0
#: How long the CLI has to print its page and code after it starts.
PROMPT_TIMEOUT_S = 30.0
#: How long an ``acp_browser`` sign-in waits for ``authenticate`` to answer:
#: 300 s for the person in the browser, as agy 1.5.14 waited (1.5.30 names its
#: own wait only when it ends), plus time to start.
BROWSER_SIGN_IN_S = 300.0 + PROMPT_TIMEOUT_S
LOGOUT_TIMEOUT_S = 30.0
KILL_GRACE_S = 5.0
ENDED_SIGN_IN_WAIT_S = 2 * KILL_GRACE_S
READ_POLL_S = 0.05
CANCEL_WAIT_S = 30.0
SIGN_OUT_WAIT_S = 90.0

STATES = ("idle", "starting", "pending", "signed_in", "failed", "expired", "cancelled")
LIVE_STATES = frozenset({"starting", "pending"})

CANCELLED = "Sign-in cancelled."


class SignInRefused(Exception):
    """A sign-in or sign-out that was not started. ``sentence`` is for the trader."""

    def __init__(self, reason: str, sentence: str, *, status_code: int = 409) -> None:
        super().__init__(sentence)
        self.reason = reason
        self.sentence = sentence
        self.status_code = status_code


@dataclass(frozen=True)
class LoginStatus:
    """One engine's newest device sign-in. The code and page are only set while
    ``state`` is ``pending``; ``repr`` never shows either."""

    kind: str
    state: str = "idle"
    flow_id: str | None = None
    verification_url: str | None = None
    user_code: str | None = None
    expires_at: float | None = None
    message: str = ""

    @property
    def live(self) -> bool:
        return self.state in LIVE_STATES

    def as_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "flow_id": self.flow_id,
            "state": self.state,
            "verification_url": self.verification_url,
            "user_code": self.user_code,
            "expires_at": int(self.expires_at) if self.expires_at is not None else None,
            "message": self.message,
        }

    def __repr__(self) -> str:
        return (
            f"LoginStatus(kind={self.kind!r}, state={self.state!r}, flow_id={self.flow_id!r}, "
            f"link={'set' if self.verification_url else 'none'}, "
            f"code={'set' if self.user_code else 'none'})"
        )


@dataclass(frozen=True)
class SignOutResult:
    """The outcome of :func:`sign_out`. ``finished`` is False when the wait ran
    out and the sign-out is still running."""

    ok: bool
    message: str
    signed_in: bool | None = None
    finished: bool = True


_ESCAPES = re.compile(
    r"\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)"
    r"|\x1b\[[0-?]*[ -/]*[@-~]"
    r"|\x9b[0-?]*[ -/]*[@-~]"
    r"|\x1b[ -/]*[0-~]"
)
_CONTROLS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_LINE_BREAK = re.compile(r"\r\n|\r|\n")
_URL_LINE = re.compile(r"https?://\S+", re.I)
_CODE_LABEL = re.compile(r"^code:\s*", re.I)


def terminal_text(raw: str) -> str:
    """``raw`` without terminal styling or control characters other than line breaks and tabs."""
    return _CONTROLS.sub("", _ESCAPES.sub("", raw))


@dataclass(frozen=True)
class Prompt:
    link: str
    code: str

    def __repr__(self) -> str:
        return "Prompt(<hidden>)"


@dataclass(frozen=True)
class Scan:
    """What a login's output offers so far. ``refused`` is True when the CLI
    offered a page with a code and the page failed the spec's rules."""

    prompt: Prompt | None
    refused: bool


def scan_output(sign_in: SignIn, text: str) -> Scan:
    """The newest page and code in a login's output, read from whole lines only.

    Output arrives in chunks that can stop halfway through a code, so the
    last, unfinished line is never read. A page counts only when a line after
    it holds a code in the spec's format; a code carried in the page's query
    must be that same code. A CLI can print a new pair when a code expires,
    so the newest pair wins.
    """
    lines = [line.strip() for line in _LINE_BREAK.split(terminal_text(text))][:-1]
    prompt: Prompt | None = None
    refused = False
    for at, line in enumerate(lines):
        if not _URL_LINE.fullmatch(line):
            continue
        code = next(
            (
                candidate
                for candidate in (_CODE_LABEL.sub("", following) for following in lines[at + 1 :])
                if sign_in.accept_code(candidate)
            ),
            None,
        )
        if code is None:
            continue
        link = sign_in.accept_link(line, code)
        if link is None:
            refused = True
            continue
        prompt = Prompt(link, code)
    return Scan(prompt, refused)


@dataclass(eq=False)
class _Op:
    """One sign-in or sign-out. ``status`` and ``proc`` are written under ``_lock``.

    ``cli_ran`` is set once any command of the CLI has run, its status included:
    from then on discovery's snapshot may be stale and is refreshed when the
    operation ends.
    """

    spec: EngineSpec
    operation: str
    argv: tuple[str, ...]
    force: bool
    cli_paths: Mapping[str, str]
    flow_id: str = field(default_factory=lambda: uuid.uuid4().hex)
    cancel: Any = field(default_factory=real_threading.Event)
    done: Any = field(default_factory=real_threading.Event)
    shown: Any = field(default_factory=real_threading.Event)
    buffer: procs.BoundedBuffer = field(default_factory=procs.BoundedBuffer)
    status: LoginStatus | None = None
    result: SignOutResult | None = None
    prompt: Prompt | None = None
    proc: Any = None
    cli_ran: bool = False
    refreshed: bool = False
    expires_mono: float = 0.0
    authenticating: bool = False
    authenticated: bool | None = None
    refusal: str = ""

    @property
    def kind(self) -> str:
        return self.spec.kind

    def child_running(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def busy(self) -> bool:
        return not self.done.is_set() or self.child_running()


_lock = real_threading.Lock()
_sign_ins: dict[str, _Op] = {}
_sign_outs: dict[str, _Op] = {}


def _account(spec: EngineSpec) -> str:
    return spec.sign_in.account_label


def link_hosts(kind: str) -> list[str]:
    """The hosts a sign-in page for ``kind`` may be on (each also covers its subdomains
    where the spec says so)."""
    rule = get_spec(kind).sign_in.link
    return [] if rule is None else [*rule.hosts, *rule.host_suffixes]


def can_sign_out(kind: str) -> bool:
    """True when OpenAlgo runs this engine's own sign-out command."""
    sign_in = get_spec(kind).sign_in
    return sign_in.started_by_openalgo and bool(sign_in.logout_args)


def _saved_paths() -> dict[str, str]:
    paths = {}
    for kind in ENGINE_KINDS:
        state = discovery.current_state(kind)
        if state is not None and state.cli_path:
            paths[kind] = state.cli_path
    return paths


def _ready_argv(spec: EngineSpec, *, signing_in: bool) -> tuple[str, ...]:
    state = discovery.current_state(spec.kind)
    title = spec.title
    if state is None:
        raise SignInRefused(
            "not_checked",
            f"OpenAlgo has not checked {title} yet. Choose Check again, then try once more.",
        )
    if not state.available:
        raise SignInRefused(
            "unavailable", state.reason or f"{title} is not available on this server."
        )
    if state.installed is not True or not state.argv:
        if state.installed is False:
            sentence = (
                f"{title} is not installed on the machine running OpenAlgo. Install it, "
                "choose Check again, then try once more."
            )
        else:
            sentence = state.reason or (
                f"OpenAlgo could not check {title}. Choose Check again, then try once more."
            )
        raise SignInRefused("not_installed", sentence)
    if signing_in and state.outdated:
        raise SignInRefused(
            "outdated",
            f"{title} {state.version} is older than {spec.min_version}, the version OpenAlgo "
            f"needs. Update {title} on the machine running OpenAlgo, then try again.",
        )
    return tuple(state.argv)


def _check_room_locked(spec: EngineSpec) -> None:
    title = spec.title
    if spec.kind in _sign_outs and _sign_outs[spec.kind].busy():
        raise SignInRefused(
            "busy", f"{title} is signing out. Wait for it to finish, then try again."
        )
    for previous in (_sign_ins.get(spec.kind), _sign_outs.get(spec.kind)):
        if previous is not None and previous.done.is_set() and previous.child_running():
            raise SignInRefused(
                "busy",
                f"{title}'s previous sign-in is still stopping on the machine running OpenAlgo. "
                "Try again in a moment.",
            )
    running = sum(op.busy() for op in (*_sign_ins.values(), *_sign_outs.values()))
    if running >= MAX_LOGIN_FLOWS:
        raise SignInRefused(
            "too_many", "Two sign-ins are already running. Finish or cancel one, then try again."
        )


def _launch(op: _Op, body: Callable[[_Op], None]) -> None:
    thread = real_threading.Thread(
        target=_thread_main, args=(op, body), name=f"engine-login-{op.kind}", daemon=True
    )
    try:
        thread.start()
    except RuntimeError:
        logger.exception(f"Could not start the {op.spec.title} {op.operation} thread")
        _fail(op, f"OpenAlgo could not start {op.spec.title}'s {_verb(op)}. Try again.")
        op.shown.set()
        op.done.set()


def _verb(op: _Op) -> str:
    return "sign-in" if op.operation == "sign_in" else "sign-out"


def start(
    kind: str,
    *,
    force: bool = False,
    cli_paths: Mapping[str, str] | None = None,
    wait: float = 0.0,
) -> LoginStatus:
    """Start ``kind``'s own device sign-in, or return the one already running.

    Args:
        kind: An engine kind.
        force: Sign in again even when the CLI reports a working sign-in, and
            replace a sign-in already running.
        cli_paths: ``{kind: ag_engine.cli_path}``, for the refresh that
            follows; the last refresh's paths when None.
        wait: Seconds to wait for the page and code before returning.

    Raises:
        UnknownEngine: for a kind this release does not define.
        SignInRefused: when this engine cannot be signed in from here now.
    """
    spec = get_spec(kind)
    if not spec.sign_in.started_by_openalgo:
        raise SignInRefused(
            "not_supported",
            f"{spec.title} is signed in only in a terminal on the machine running OpenAlgo. "
            "Run the sign-in command shown for it there.",
            status_code=400,
        )
    paths = dict(cli_paths) if cli_paths is not None else _saved_paths()
    op: _Op | None = None
    for _ in range(2):
        argv = _ready_argv(spec, signing_in=True)
        with _lock:
            current = _sign_ins.get(kind)
            if current is not None and not current.done.is_set():
                if not force:
                    return current.status or LoginStatus(kind)
                previous = current
            else:
                previous = None
                _check_room_locked(spec)
                op = _Op(spec, "sign_in", argv, force, paths)
                op.expires_mono = time.monotonic() + LOGIN_LIFETIME_S
                op.status = LoginStatus(
                    kind,
                    "starting",
                    op.flow_id,
                    expires_at=time.time() + LOGIN_LIFETIME_S,
                )
                _sign_ins[kind] = op
        if previous is None:
            break
        previous.cancel.set()
        real_threading.wait_for(previous.done, CANCEL_WAIT_S)
    if op is None:
        raise SignInRefused(
            "busy",
            f"{spec.title}'s previous sign-in is still stopping on the machine running OpenAlgo. "
            "Try again in a moment.",
        )
    logger.info(f"Starting {spec.title}'s own sign-in")
    _launch(op, _run_sign_in)
    if wait > 0:
        real_threading.wait_for(op.shown, wait)
    return status(kind)


def _wait_for_an_ended_sign_in(kind: str) -> None:
    """Give a sign-in that has ended, but is still stopping its process, time to finish.

    Its state reads as ended before its process is stopped, so a sign-out
    chosen right after it would otherwise be refused as if it were running.
    """
    with _lock:
        op = _sign_ins.get(kind)
    if op is None or op.done.is_set() or op.status is None or op.status.live:
        return
    real_threading.wait_for(op.done, ENDED_SIGN_IN_WAIT_S)


def status(kind: str) -> LoginStatus:
    """``kind``'s newest sign-in, ``idle`` when none has run since the server started."""
    get_spec(kind)
    with _lock:
        op = _sign_ins.get(kind)
        return (op.status if op is not None else None) or LoginStatus(kind)


def cancel(kind: str, *, wait: float = CANCEL_WAIT_S) -> LoginStatus:
    """Stop ``kind``'s running sign-in and kill its process tree.

    Returns once the tree is gone, or after ``wait`` seconds with the state
    as it then is. A sign-in that already ended is left as it is.
    """
    get_spec(kind)
    with _lock:
        op = _sign_ins.get(kind)
    if op is not None and not op.done.is_set():
        op.cancel.set()
        real_threading.wait_for(op.done, wait)
    return status(kind)


def sign_out(
    kind: str,
    *,
    cli_paths: Mapping[str, str] | None = None,
    wait: float = SIGN_OUT_WAIT_S,
) -> SignOutResult:
    """Run ``kind``'s own sign-out, then ask its status again.

    Raises:
        UnknownEngine: for a kind this release does not define.
        SignInRefused: when this engine cannot be signed out from here now.
    """
    spec = get_spec(kind)
    title = spec.title
    if not spec.sign_in.started_by_openalgo or not spec.sign_in.logout_args:
        raise SignInRefused(
            "not_supported",
            f"OpenAlgo cannot sign {title} out. Sign out in a terminal on the machine "
            "running OpenAlgo.",
            status_code=400,
        )
    paths = dict(cli_paths) if cli_paths is not None else _saved_paths()
    argv = _ready_argv(spec, signing_in=False)
    _wait_for_an_ended_sign_in(kind)
    with _lock:
        signing_in = _sign_ins.get(kind)
        if signing_in is not None and not signing_in.done.is_set():
            raise SignInRefused(
                "busy", f"Finish or cancel {title}'s sign-in before signing it out."
            )
        current = _sign_outs.get(kind)
        if current is not None and not current.done.is_set():
            op, new = current, False
        else:
            _check_room_locked(spec)
            op, new = _Op(spec, "sign_out", argv, False, paths), True
            _sign_outs[kind] = op
    if new:
        logger.info(f"Signing {title} out")
        _launch(op, _run_sign_out)
    if not real_threading.wait_for(op.done, wait):
        return SignOutResult(
            False, f"{title} is still signing out. Choose Check again in a moment.", finished=False
        )
    return op.result or SignOutResult(False, f"{title} could not be signed out. Try again.")


def _thread_main(op: _Op, body: Callable[[_Op], None]) -> None:
    try:
        body(op)
    except Exception:
        logger.exception(f"{op.spec.title}'s {_verb(op)} failed")
        _fail(op, f"{op.spec.title}'s {_verb(op)} did not finish. Try again.")
    finally:
        proc = op.proc
        if proc is not None:
            try:
                if proc.poll() is None:
                    procs.kill_tree(proc, grace=KILL_GRACE_S)
            finally:
                procs.close_pipes(proc)
        _refresh_discovery(op)
        if op.operation == "sign_in":
            _end(op, "failed", f"{op.spec.title}'s sign-in did not finish. Try again.")
        elif op.result is None:
            _end_sign_out(op, False, f"{op.spec.title} could not be signed out. Try again.")
        op.shown.set()
        op.done.set()


def _refresh_discovery(op: _Op) -> None:
    """Ask discovery to check the CLI again, once, if this operation ran it.

    Called before a final state is published, so a listing read after it
    either shows the refresh running or its answer, never the snapshot from
    before the sign-in or sign-out.
    """
    if not op.cli_ran or op.refreshed:
        return
    op.refreshed = True
    try:
        discovery.request_refresh(op.cli_paths, rescan=False)
    except Exception:
        logger.exception(f"Could not check {op.spec.title} again after its {_verb(op)}")


def _end(op: _Op, state: str, message: str) -> bool:
    """Move a sign-in to a final state; the first one wins."""
    _refresh_discovery(op)
    with _lock:
        current = op.status
        if current is not None and current.state not in LIVE_STATES:
            return False
        op.status = LoginStatus(op.kind, state, op.flow_id, message=message)
    op.shown.set()
    logger.info(f"{op.spec.title}'s sign-in ended: {state}")
    events.sign_in_moved(op.kind)
    return True


def _end_sign_out(op: _Op, ok: bool, message: str, signed_in: bool | None = None) -> None:
    _refresh_discovery(op)
    with _lock:
        if op.result is not None:
            return
        op.result = SignOutResult(ok, message, signed_in)
    logger.info(f"{op.spec.title}'s sign-out ended: {'done' if ok else 'not done'}")


def _fail(op: _Op, message: str) -> None:
    if op.operation == "sign_in":
        _end(op, "failed", message)
    else:
        _end_sign_out(op, False, message)


def _show(op: _Op, prompt: Prompt) -> None:
    with _lock:
        current = op.status
        if current is None or current.state not in LIVE_STATES:
            return
        op.prompt = prompt
        op.status = replace(
            current,
            state="pending",
            verification_url=prompt.link,
            user_code=prompt.code,
            message="",
        )
    op.shown.set()
    events.sign_in_moved(op.kind)


def _dirs(op: _Op) -> tuple[Path, Path] | None:
    try:
        return procs.login_dirs(op.kind)
    except procs.ScratchRootError as exc:
        logger.exception(f"Could not prepare the folder for {op.spec.title}'s {_verb(op)}")
        _fail(op, exc.sentence)
        return None


def _ask(op: _Op, cwd: Path, tmp: Path) -> SignInStatus:
    env = discovery.env_for(op.spec, "status", tmp_dir=tmp)
    op.cli_ran = True
    return check_sign_in(op.spec, list(op.argv), env=env, cwd=cwd)


def _spawn(
    op: _Op, args: tuple[str, ...], purpose: str, cwd: Path, tmp: Path, *, stdin: bool = False
) -> Any:
    spec = op.spec
    env = discovery.env_for(spec, purpose, tmp_dir=tmp)
    try:
        proc = procs.spawn(
            [*op.argv, *args],
            env=env,
            cwd=cwd,
            purpose=purpose,
            stdio=procs.Stdio(
                stdin=procs.PIPE if stdin else procs.DEVNULL,
                stdout=procs.PIPE,
                stderr=procs.STDOUT,
            ),
        )
    except FileNotFoundError:
        _fail(op, f"{spec.title} was not found. Choose Check again, then try once more.")
        return None
    except PermissionError:
        _fail(
            op,
            f"OpenAlgo is not allowed to run {spec.title}. Check that program's permissions, "
            "then try again.",
        )
        return None
    except (OSError, procs.ArgvRefused):
        logger.exception(f"Could not start {spec.title}'s {_verb(op)}")
        _fail(
            op,
            f"OpenAlgo could not start {spec.title}. Check that it starts in a terminal on "
            "the machine running OpenAlgo, then try again.",
        )
        return None
    with _lock:
        op.proc = proc
    op.cli_ran = True
    return proc


def _watch(
    op: _Op,
    proc: Any,
    *,
    deadline: float,
    prompt_deadline: float | None,
    scan: bool | None = None,
) -> str:
    """Read the child's output until it exits or something ends it.

    Returns ``exited``, or after killing the tree one of ``cancelled``,
    ``deadline``, ``no_prompt``, ``refused``, ``overflow`` and ``answered``;
    ``stuck`` when the tree could not be stopped. ``scan`` reads the output as
    it comes, by default only while a page and code are awaited.
    """
    scanning = prompt_deadline is not None if scan is None else scan
    output = procs.PipeReader(proc.stdout)
    exited_at: float | None = None
    while True:
        chunk = output.read()
        if chunk:
            ended = _take_output(op, proc, chunk, scan=scanning)
            if ended is not None:
                return ended
            continue
        now = time.monotonic()
        if op.cancel.is_set():
            return _stop(proc, "cancelled")
        if proc.poll() is not None:
            if output.eof:
                return "exited"
            exited_at = exited_at if exited_at is not None else now
            if now - exited_at >= procs.EXIT_DRAIN_S:
                return "exited"
        if now >= deadline:
            return _stop(proc, "deadline")
        if prompt_deadline is not None and op.prompt is None and now >= prompt_deadline:
            return _stop(proc, "no_prompt")
        real_threading.sleep(READ_POLL_S)


def _take_output(op: _Op, proc: Any, chunk: bytes, *, scan: bool) -> str | None:
    """Keep a chunk of the child's output and, with ``scan``, show the page and
    code once they pass. Returns the outcome when the chunk ends the login."""
    op.buffer.append(chunk)
    if op.buffer.dropped:
        return _stop(proc, "overflow")
    if not scan:
        return None
    if op.spec.sign_in.kind == "acp_browser":
        return _take_answer(op, proc)
    found = scan_output(op.spec.sign_in, op.buffer.text())
    if found.refused:
        return _stop(proc, "refused")
    if found.prompt is not None and found.prompt != op.prompt:
        _show(op, found.prompt)
    return None


def _rpc(request_id: int, method: str, params: Mapping[str, Any]) -> bytes:
    message = {"jsonrpc": "2.0", "id": request_id, "method": method, "params": params}
    return (json.dumps(message) + "\n").encode("utf-8")


def _initialize() -> bytes:
    from services.agent.engines.acp.core import PROTOCOL_VERSION

    return _rpc(
        1,
        "initialize",
        {
            "protocolVersion": PROTOCOL_VERSION,
            "clientInfo": {"name": "openalgo", "title": "OpenAlgo", "version": "1"},
            "clientCapabilities": {
                "fs": {"readTextFile": False, "writeTextFile": False},
                "terminal": False,
            },
        },
    )


def _send(proc: Any, line: bytes) -> bool:
    try:
        proc.stdin.write(line)
        proc.stdin.flush()
    except (OSError, ValueError):
        return False
    return True


def _error_text(message: Mapping[str, Any]) -> str:
    error = message.get("error")
    text = error.get("message") if isinstance(error, dict) else None
    return text if isinstance(text, str) else ""


def _take_answer(op: _Op, proc: Any) -> str | None:
    """Read the ACP answers so far: after ``initialize``, send ``authenticate``;
    its answer ends the sign-in. The CLI's other lines are never kept."""
    for line in op.buffer.text().splitlines():
        message = decode_object(line.encode("utf-8"))
        if message is None or "method" in message:
            continue
        if message.get("id") == 1 and not op.authenticating:
            if "result" not in message:
                op.authenticated, op.refusal = False, _error_text(message)
                return _stop(proc, "answered")
            op.authenticating = True
            method = op.spec.sign_in.acp_method or ""
            if not _send(proc, _rpc(2, "authenticate", {"methodId": method})):
                op.authenticated = False
                return _stop(proc, "answered")
        elif message.get("id") == 2:
            op.authenticated, op.refusal = "result" in message, _error_text(message)
            return _stop(proc, "answered")
    return None


def _stop(proc: Any, outcome: str) -> str:
    return outcome if procs.kill_tree(proc, grace=KILL_GRACE_S) else "stuck"


def _could_not_stop(spec: EngineSpec, what: str) -> str:
    return (
        f"OpenAlgo could not stop {spec.title}'s {what} on the machine running OpenAlgo. "
        "Stop it there, then try again."
    )


def _sign_in_outcome(spec: EngineSpec, outcome: str) -> tuple[str, str]:
    title, account = spec.title, _account(spec)
    if outcome == "cancelled":
        return "cancelled", CANCELLED
    if outcome == "deadline":
        return "expired", f"The {account} sign-in code expired. Start sign-in again for a new code."
    if outcome == "no_prompt":
        return "failed", (
            f"{title} did not show a sign-in code within {int(PROMPT_TIMEOUT_S)} seconds. Check "
            f"that the machine running OpenAlgo can reach {account}, update {title}, then try "
            "again."
        )
    if outcome == "refused":
        return "failed", (
            f"{title} showed a sign-in page that is not one of {account}'s own, so OpenAlgo did "
            f"not show it. Update {title} on the machine running OpenAlgo, then try again."
        )
    if outcome == "overflow":
        return "failed", (
            f"{title} answered its sign-in with more output than expected. Update {title} on "
            "the machine running OpenAlgo, then try again."
        )
    return "failed", _could_not_stop(spec, "sign-in")


def _login_failure(spec: EngineSpec, output: str) -> str:
    hook = spec.hooks.get("login_failure")
    if hook is not None:
        try:
            sentence = hook(terminal_text(output))
            if isinstance(sentence, str) and sentence:
                return sentence
        except Exception:
            logger.exception(f"Reading {spec.title}'s sign-in failure failed")
    return (
        f"{spec.title}'s sign-in did not finish. Check that the machine running OpenAlgo can "
        f"reach {_account(spec)}, then try again."
    )


def _run_sign_in(op: _Op) -> None:
    spec = op.spec
    check = spec.status
    refused = check.refuse() if check is not None and check.refuse is not None else None
    if refused is not None:
        _end(op, "failed", refused)
        return
    dirs = _dirs(op)
    if dirs is None:
        return
    cwd, tmp = dirs
    if not op.force:
        before = _ask(op, cwd, tmp)
        if op.cancel.is_set():
            _end(op, "cancelled", CANCELLED)
            return
        if before.signed_in is True:
            if before.account.get("method") == "api_key":
                message = (
                    f"{spec.title} is already signed in with an API key. Choose Sign in again "
                    f"to replace it with a {_account(spec)} sign-in."
                )
            else:
                message = f"{spec.title} is already signed in."
            _end(op, "signed_in", message)
            return
    if spec.sign_in.kind == "acp_browser":
        _run_browser_sign_in(op, cwd, tmp)
        return
    proc = _spawn(op, spec.sign_in.login_args or (), "login", cwd, tmp)
    if proc is None:
        return
    outcome = _watch(
        op,
        proc,
        deadline=op.expires_mono,
        prompt_deadline=time.monotonic() + PROMPT_TIMEOUT_S,
    )
    if outcome != "exited":
        _end(op, *_sign_in_outcome(spec, outcome))
        return
    if proc.returncode == 0 and op.prompt is not None:
        after = _ask(op, cwd, tmp)
        if after.signed_in is True:
            _end(op, "signed_in", f"{spec.title} is signed in.")
        else:
            _end(
                op,
                "failed",
                f"{spec.title} finished its sign-in but does not report a {_account(spec)} "
                "account yet. Choose Check again in a moment.",
            )
        return
    _end(op, "failed", _login_failure(spec, op.buffer.text()))


def _run_browser_sign_in(op: _Op, cwd: Path, tmp: Path) -> None:
    spec = op.spec
    proc = _spawn(op, spec.sign_in.login_args or (), "login", cwd, tmp, stdin=True)
    if proc is None:
        return
    _show_waiting(op)
    if _send(proc, _initialize()):
        outcome = _watch(
            op,
            proc,
            deadline=min(op.expires_mono, time.monotonic() + BROWSER_SIGN_IN_S),
            prompt_deadline=None,
            scan=True,
        )
    else:
        outcome = _stop(proc, "exited")
    if outcome == "deadline":
        _end(
            op,
            "expired",
            f"The {_account(spec)} sign-in was not finished in time. Start sign-in again.",
        )
        return
    if outcome not in ("answered", "exited"):
        _end(op, *_sign_in_outcome(spec, outcome))
        return
    if op.authenticated is not True:
        _end(op, "failed", _login_failure(spec, op.refusal))
        return
    after = _ask(op, cwd, tmp)
    if after.signed_in is True:
        _end(op, "signed_in", f"{spec.title} is signed in.")
    else:
        _end(
            op,
            "failed",
            f"{spec.title} finished its sign-in but does not report a {_account(spec)} "
            "account yet. Choose Check again in a moment.",
        )


def _show_waiting(op: _Op) -> None:
    """A browser sign-in is waiting for the trader on the vendor's page."""
    with _lock:
        current = op.status
        if current is None or current.state not in LIVE_STATES:
            return
        op.status = replace(current, state="pending", message="")
    op.shown.set()
    events.sign_in_moved(op.kind)


def _run_sign_out(op: _Op) -> None:
    spec = op.spec
    title = spec.title
    dirs = _dirs(op)
    if dirs is None:
        return
    cwd, tmp = dirs
    before = _ask(op, cwd, tmp)
    if before.signed_in is False:
        _end_sign_out(op, True, f"{title} was already signed out.", False)
        return
    if before.signed_in is None:
        _end_sign_out(
            op,
            False,
            f"OpenAlgo could not confirm {title}'s sign-in, so it did not sign it out. Choose "
            "Check again, then try once more.",
        )
        return
    proc = _spawn(op, spec.sign_in.logout_args or (), "logout", cwd, tmp)
    if proc is None:
        return
    outcome = _watch(op, proc, deadline=time.monotonic() + LOGOUT_TIMEOUT_S, prompt_deadline=None)
    if outcome == "stuck":
        _end_sign_out(op, False, _could_not_stop(spec, "sign-out"))
        return
    if outcome == "deadline":
        _end_sign_out(
            op,
            False,
            f"{title} did not finish signing out within {int(LOGOUT_TIMEOUT_S)} seconds. Choose "
            "Check again to see whether it is still signed in.",
        )
        return
    if outcome != "exited":
        _end_sign_out(
            op,
            False,
            f"Signing {title} out was stopped. Choose Check again to see whether it is still "
            "signed in.",
        )
        return
    if proc.returncode != 0:
        _end_sign_out(
            op,
            False,
            f"{title} could not remove its sign-in on the machine running OpenAlgo. Check "
            f"{title} there, then try again.",
            True,
        )
        return
    after = _ask(op, cwd, tmp)
    if after.signed_in is False:
        _end_sign_out(op, True, f"{title} is signed out.", False)
    elif after.signed_in is True:
        _end_sign_out(
            op,
            False,
            f"{title} still reports a sign-in after signing out. Update {title} on the machine "
            "running OpenAlgo, then try again.",
            True,
        )
    else:
        _end_sign_out(
            op,
            False,
            f"{title} ran its sign-out, but OpenAlgo could not confirm it. Choose Check again.",
        )


def _live_ops() -> list[_Op]:
    with _lock:
        return [op for op in (*_sign_ins.values(), *_sign_outs.values()) if not op.done.is_set()]


def stop_all(timeout: float = CANCEL_WAIT_S) -> None:
    """Cancel every sign-in and sign-out and wait for their trees to be gone."""
    ops = _live_ops()
    for op in ops:
        op.cancel.set()
    deadline = time.monotonic() + timeout
    for op in ops:
        real_threading.wait_for(op.done, max(0.0, deadline - time.monotonic()))


def reset_state() -> None:
    """Stop everything and forget every flow. For tests."""
    stop_all()
    with _lock:
        _sign_ins.clear()
        _sign_outs.clear()


def _register_shutdown() -> None:
    from utils.shutdown import register_shutdown_hook

    register_shutdown_hook(
        lambda: stop_all(timeout=KILL_GRACE_S * 3),
        name="engine-login",
        budget_s=KILL_GRACE_S * 3 + 1,
    )


_register_shutdown()
