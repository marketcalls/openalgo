# Partly ported from OpenMausBot (server/drivers/device-auth.ts, server/drivers/codex-device-auth.ts, server/drivers/acp/grok.ts, shared/device-sign-in.ts, server/drivers/antigravity-native-login.ts), Copyright 2026 Milind Soni and OpenMausBot contributors, Apache License 2.0; changed: ported to Python and adapted.
# Parts adapted from pingdotgg/t3code (apps/server/src/provider/AntigravityAuth.ts: the Google sign-in's fixed failure lines), MIT License, Copyright (c) 2026 T3 Tools Inc. (full text in third_party/t3-code/LICENSE).
"""A vendor CLI's own device sign-in and sign-out, started from Agent settings.

Only for a spec whose ``sign_in.started_by_openalgo`` is True: Codex
(``codex login --device-auth``) and Grok Build (``grok login --device-auth``).
OpenAlgo starts the unmodified CLI and shows the page and the code it prints,
once both pass the spec's rules (:meth:`SignIn.accept_link`,
:meth:`SignIn.accept_code`). The vendor's page and the CLI do the rest.
Claude Code is signed in only in a terminal, so nothing here starts it.

A ``pasted_code`` sign-in (Antigravity, ``agy acp --login``) prints the
vendor's authorization link and then reads one line from its stdin. The link
is shown once it passes the spec's :class:`~services.agent.engines.spec.PastedCode`
rule; the trader opens it in their own browser, signs in, and pastes the code
the vendor shows, or the address of the page it ends on, which
:func:`send_code` checks with that rule before the sign-in's thread writes it
as the CLI's one line. The CLI opens no browser and needs no listener, so a
desktop, a remote server and a container all sign in the same way. Of what the
CLI prints after its link, only the last few bytes after the line are kept, to
find the words it prints when it refuses the line (``PastedCode.rejected``);
the sign-in then fails at once rather than wait for the CLI to give up.

**For the routes.** All of these are safe from a request: none waits on a
child, and every wait polls a real Event with ``real_threading.wait_for``.

- :func:`start` -> :class:`LoginStatus`. Returns at once with ``starting``;
  the panel polls :func:`status` every 2 s while the state is live.
- :func:`status` -> :class:`LoginStatus`, the engine's newest sign-in.
- :func:`cancel` -> :class:`LoginStatus`, after the login's process tree is
  gone (bounded by ``wait``).
- :func:`send_code` -> :class:`LoginStatus` (``verifying``): a pasted-code
  sign-in's code or page address, checked and handed to its thread.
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

Security invariants: the code, the page, what the trader pastes and the
CLI's output are never logged, never written to a file and never put in an
error sentence; sign-in state only ever comes from the CLI's own status
command; nothing here reads, stats or deletes a CLI's credential files.
"""

from __future__ import annotations

import re
import time
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, cast

from services.agent import clock_bell, events
from services.agent.engines import discovery, procs
from services.agent.engines.spec import (
    ENGINE_KINDS,
    EngineSpec,
    PastedCode,
    PasteRefused,
    SignIn,
    get_spec,
)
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
#: How long a pasted-code CLI has to print its link after it starts.
PASTED_LINK_TIMEOUT_S = 90.0
#: How long a pasted-code sign-in's link stays usable once shown.
PASTED_LIFETIME_S = 10 * 60.0
#: How long a pasted-code CLI has to finish once its line is written.
PASTED_SUBMIT_S = 60.0
LOGOUT_TIMEOUT_S = 30.0
KILL_GRACE_S = 5.0
ENDED_SIGN_IN_WAIT_S = 2 * KILL_GRACE_S
READ_POLL_S = 0.05
CANCEL_WAIT_S = 30.0
SIGN_OUT_WAIT_S = 90.0

STATES = (
    "idle",
    "starting",
    "pending",
    "verifying",
    "signed_in",
    "failed",
    "expired",
    "cancelled",
)
LIVE_STATES = frozenset({"starting", "pending", "verifying"})

CANCELLED = "Sign-in cancelled."
NOT_WAITING = "This sign-in is no longer waiting for a code. Start sign-in again."
ALREADY_SENT = "The code was already sent. Wait for the sign-in to finish."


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
    ``state`` is ``pending``; ``repr`` never shows either. ``ended_at`` is when it
    reached a final state, in Unix seconds, and None when the CLI never ran, so that
    no check follows it."""

    kind: str
    state: str = "idle"
    flow_id: str | None = None
    verification_url: str | None = None
    user_code: str | None = None
    expires_at: float | None = None
    message: str = ""
    ended_at: float | None = None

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
    link: str | None = field(default=None, repr=False)
    link_state: str | None = field(default=None, repr=False)
    answer: str | None = field(default=None, repr=False)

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
    sign_in = get_spec(kind).sign_in
    if sign_in.pasted is not None:
        return [sign_in.pasted.authorize_host]
    rule = sign_in.link
    return [] if rule is None else [*rule.hosts, *rule.host_suffixes]


def can_sign_out(kind: str) -> bool:
    """True when OpenAlgo runs this engine's own sign-out command."""
    sign_in = get_spec(kind).sign_in
    if sign_in.browser is not None:
        return True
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
    if spec.sign_in.browser is not None:
        return cast(LoginStatus, spec.sign_in.browser.start(kind, force=force))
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


def _waiting_for_code_locked(kind: str, flow_id: object) -> _Op:
    op = _sign_ins.get(kind)
    current = op.status if op is not None else None
    if op is None or current is None or op.done.is_set() or current.flow_id != flow_id:
        raise SignInRefused("not_waiting", NOT_WAITING)
    if current.state == "verifying":
        raise SignInRefused("already_sent", ALREADY_SENT)
    if current.state != "pending" or op.link is None or time.monotonic() >= op.expires_mono:
        raise SignInRefused("not_waiting", NOT_WAITING)
    return op


def send_code(kind: str, flow_id: object, pasted: object) -> LoginStatus:
    """Hand what the trader pasted to ``kind``'s pasted-code sign-in ``flow_id``.

    The spec's rule turns it into the CLI's one line, which the sign-in's own
    thread writes; this returns at once with ``verifying``. What was pasted is
    never logged, kept past that write or repeated in a sentence.

    Raises:
        UnknownEngine: for a kind this release does not define.
        SignInRefused: 400 with the rule's sentence when ``pasted`` is neither a
            code nor the sign-in's page; 409 when that sign-in is not waiting for
            a code, or already has one.
    """
    spec = get_spec(kind)
    rule = spec.sign_in.pasted
    if spec.sign_in.kind != "pasted_code" or rule is None:
        raise SignInRefused(
            "not_supported", f"{spec.title} takes no pasted sign-in code.", status_code=400
        )
    with _lock:
        state = _waiting_for_code_locked(kind, flow_id).link_state
    try:
        line = rule.line_for(pasted, state, _account(spec))
    except PasteRefused as exc:
        raise SignInRefused("not_a_code", exc.sentence, status_code=400) from None
    with _lock:
        op = _waiting_for_code_locked(kind, flow_id)
        op.answer = line
        if op.status is not None:
            op.status = replace(op.status, state="verifying", verification_url=None, message="")
    logger.info(f"{spec.title}'s sign-in code was handed over")
    events.sign_in_moved(kind)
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
    browser = get_spec(kind).sign_in.browser
    if browser is not None:
        return cast(LoginStatus, browser.status(kind))
    with _lock:
        op = _sign_ins.get(kind)
        return (op.status if op is not None else None) or LoginStatus(kind)


def cancel(kind: str, *, wait: float = CANCEL_WAIT_S) -> LoginStatus:
    """Stop ``kind``'s running sign-in and kill its process tree.

    Returns once the tree is gone, or after ``wait`` seconds with the state
    as it then is. A sign-in that already ended is left as it is.
    """
    browser = get_spec(kind).sign_in.browser
    if browser is not None:
        return cast(LoginStatus, browser.cancel(kind))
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
    if spec.sign_in.browser is not None:
        return cast(SignOutResult, spec.sign_in.browser.sign_out(kind))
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
    """Move a sign-in to a final state; the first one wins. A pasted line not yet
    written and the link it answers are dropped either way. It ended before the check that
    follows it began, which is how :func:`discovery.checked_since` tells the two apart."""
    ended_at = time.time() if op.cli_ran else None
    _refresh_discovery(op)
    with _lock:
        op.answer = op.link = op.link_state = None
        current = op.status
        if current is not None and current.state not in LIVE_STATES:
            return False
        op.status = LoginStatus(op.kind, state, op.flow_id, message=message, ended_at=ended_at)
    op.shown.set()
    logger.info(f"{op.spec.title}'s sign-in ended: {state}")
    events.sign_in_moved(op.kind)
    clock_bell.ring_from_any_thread()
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
    op: _Op,
    args: tuple[str, ...],
    purpose: str,
    cwd: Path,
    tmp: Path,
    *,
    pasted: PastedCode | None = None,
) -> Any:
    """Start the CLI. A pasted-code login gets a stdin for its one line, its rule's
    ``env``, and no stderr: its link is on stdout."""
    spec = op.spec
    env = discovery.env_for(spec, purpose, tmp_dir=tmp)
    if pasted is not None:
        env.update(pasted.env)
    try:
        proc = procs.spawn(
            [*op.argv, *args],
            env=env,
            cwd=cwd,
            purpose=purpose,
            stdio=procs.Stdio(
                stdin=procs.DEVNULL if pasted is None else procs.PIPE,
                stdout=procs.PIPE,
                stderr=procs.STDOUT if pasted is None else procs.DEVNULL,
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


def _watch(op: _Op, proc: Any, *, deadline: float, prompt_deadline: float | None) -> str:
    """Read the child's output until it exits or something ends it.

    Returns ``exited``, or after killing the tree one of ``cancelled``,
    ``deadline``, ``no_prompt``, ``refused`` and ``overflow``; ``stuck`` when
    the tree could not be stopped.
    """
    output = procs.PipeReader(proc.stdout)
    exited_at: float | None = None
    while True:
        chunk = output.read()
        if chunk:
            ended = _take_output(op, proc, chunk, scan=prompt_deadline is not None)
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
    found = scan_output(op.spec.sign_in, op.buffer.text())
    if found.refused:
        return _stop(proc, "refused")
    if found.prompt is not None and found.prompt != op.prompt:
        _show(op, found.prompt)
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
    if spec.sign_in.pasted is not None:
        _run_pasted_sign_in(op, spec.sign_in.pasted, cwd, tmp)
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


_LINK = re.compile(r"https?://\S+(?=\s)", re.I)


def _run_pasted_sign_in(op: _Op, rule: PastedCode, cwd: Path, tmp: Path) -> None:
    spec = op.spec
    proc = _spawn(op, spec.sign_in.login_args or (), "login", cwd, tmp, pasted=rule)
    if proc is None:
        return
    outcome = _watch_pasted(op, proc, rule)
    if outcome == "late":
        after = _ask(op, cwd, tmp)
        if _stop(proc, "late") == "stuck":
            _end(op, "failed", _could_not_stop(spec, "sign-in"))
            return
        _end_after_code(op, after.signed_in is True)
        return
    if outcome != "exited":
        _end(op, *_pasted_outcome(spec, outcome))
        return
    if op.link is None:
        _end(op, *_pasted_outcome(spec, "gone"))
        return
    if op.answer is not None or op.status is None or op.status.state != "verifying":
        _end(op, "failed", _pasted_failed(spec))
        return
    if proc.returncode != 0:
        _end(op, "failed", _pasted_failed(spec))
        return
    after = _ask(op, cwd, tmp)
    _end_after_code(op, after.signed_in is True)


def _end_after_code(op: _Op, signed_in: bool) -> None:
    spec = op.spec
    if signed_in:
        _end(op, "signed_in", f"{spec.title} is signed in.")
        return
    _end(
        op,
        "failed",
        f"{spec.title} finished its sign-in but does not report a {_account(spec)} "
        "account yet. Choose Check again in a moment.",
    )


def _watch_pasted(op: _Op, proc: Any, rule: PastedCode) -> str:
    """Read a pasted-code login until it exits or something ends it.

    Before its link, at most :data:`procs.LOGIN_OUTPUT_CAP` bytes are kept to find
    it; after it, every chunk is dropped, but for the last few bytes after its line,
    kept to find the rule's refusal (:func:`_refused`). Returns ``exited`` or
    ``late`` (its line written and no exit within :data:`PASTED_SUBMIT_S`, tree
    still running), or after killing the tree one of ``cancelled``, ``deadline``,
    ``no_link``, ``refused``, ``rejected`` (the CLI refused the line) and
    ``overflow``; ``stuck`` when it could not be stopped.
    """
    output = procs.PipeReader(proc.stdout)
    head = bytearray()
    since_line = bytearray()
    link_by = time.monotonic() + PASTED_LINK_TIMEOUT_S
    sent_by: float | None = None
    exited_at: float | None = None
    while True:
        chunk = output.read()
        if chunk and op.link is None:
            head += chunk
            ended = _find_link(op, proc, rule, head)
            if ended is not None:
                return ended
        elif chunk and sent_by is not None and _refused(rule, since_line, chunk):
            return _stop(proc, "rejected")
        now = time.monotonic()
        if op.cancel.is_set():
            return _stop(proc, "cancelled")
        if sent_by is None and _write_answer(op, proc):
            sent_by = now + PASTED_SUBMIT_S
        if proc.poll() is not None:
            if output.eof:
                return "exited"
            exited_at = exited_at if exited_at is not None else now
            if now - exited_at >= procs.EXIT_DRAIN_S:
                return "exited"
        if op.link is None and now >= link_by:
            return _stop(proc, "no_link")
        if op.link is not None and sent_by is None and now >= op.expires_mono:
            return _stop(proc, "deadline")
        if sent_by is not None and now >= sent_by:
            return "late"
        if not chunk:
            real_threading.sleep(READ_POLL_S)


def _find_link(op: _Op, proc: Any, rule: PastedCode, head: bytearray) -> str | None:
    """Show the first whole address the CLI printed when it is the rule's link.
    Returns the outcome when the output ends the login."""
    text = terminal_text(bytes(head).decode("utf-8", "replace"))
    found = _LINK.search(text)
    if found is None:
        return _stop(proc, "overflow") if len(head) > procs.LOGIN_OUTPUT_CAP else None
    head.clear()
    link = rule.accept_link(found.group(0))
    if link is None:
        return _stop(proc, "refused")
    now = time.monotonic()
    with _lock:
        current = op.status
        if current is None or current.state not in LIVE_STATES:
            return None
        op.link, op.link_state = link, rule.state_of(link)
        op.expires_mono = now + PASTED_LIFETIME_S
        op.status = replace(
            current,
            state="pending",
            verification_url=link,
            user_code=None,
            expires_at=time.time() + PASTED_LIFETIME_S,
            message="",
        )
    op.shown.set()
    events.sign_in_moved(op.kind)
    return None


def _refused(rule: PastedCode, since_line: bytearray, chunk: bytes) -> bool:
    """Whether what the CLI wrote after the line refuses it. Only as many bytes are
    kept in ``since_line`` as the rule's longest refusal needs to span two reads."""
    if not rule.rejected:
        return False
    since_line += chunk
    found = rule.rejected_in(terminal_text(bytes(since_line).decode("utf-8", "replace")))
    keep = max(len(words.encode("utf-8")) for words in rule.rejected)
    del since_line[:-keep]
    return found


def _write_answer(op: _Op, proc: Any) -> bool:
    """Write the line :func:`send_code` left, once, from a thread of its own: a pipe
    write blocks until the CLI reads. True once it is on its way."""
    with _lock:
        line, op.answer = op.answer, None
    if line is None:
        return False
    data = (line + "\n").encode("utf-8")
    writer = real_threading.Thread(
        target=_write_line, args=(proc, data), name=f"engine-login-{op.kind}-code", daemon=True
    )
    writer.start()
    return True


def _write_line(proc: Any, data: bytes) -> None:
    try:
        proc.stdin.write(data)
        proc.stdin.flush()
    except (OSError, ValueError):
        return


def _pasted_failed(spec: EngineSpec) -> str:
    return f"The {_account(spec)} sign-in failed. Start sign-in again."


def _pasted_outcome(spec: EngineSpec, outcome: str) -> tuple[str, str]:
    title, account = spec.title, _account(spec)
    if outcome == "deadline":
        return "expired", f"The {account} sign-in expired. Start sign-in again."
    if outcome == "rejected":
        return "failed", _pasted_failed(spec)
    if outcome == "no_link":
        return "failed", (
            f"{title} did not show a {account} sign-in link within "
            f"{int(PASTED_LINK_TIMEOUT_S)} seconds. Check that the machine running OpenAlgo can "
            f"reach {account}, update {title}, then try again."
        )
    if outcome == "gone":
        return "failed", (
            f"{title} stopped before it showed a {account} sign-in link. Check that the machine "
            f"running OpenAlgo can reach {account}, update {title}, then try again."
        )
    if outcome == "refused":
        return "failed", (
            f"{title} showed a sign-in link that is not {account}'s own, so OpenAlgo did not "
            f"show it. Update {title} on the machine running OpenAlgo, then try again."
        )
    return _sign_in_outcome(spec, outcome)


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
