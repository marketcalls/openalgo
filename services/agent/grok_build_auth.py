# Partly ported from OpenMausBot (server/drivers/grok-build/bridge.ts, server/drivers/grok-build/credentials.ts, server/drivers/grok-build/driver.ts), Copyright 2026 Milind Soni and OpenMausBot contributors, Apache License 2.0; changed: ported to Python, the key sealed in OpenAlgo's vault instead of a file, one sign-in at a time with Cancel.
"""Grok Build SDK's browser sign-in, and the key it mints, held in OpenAlgo's vault.

Grok Build's own SDK signs in from a browser: OpenAlgo starts the engine's
launcher in its sign-in mode, which sets up the same boundary as a turn, with
its own folder and ports 53 and 443 only, makes the same checks, and only then
runs the SDK's bundled Node.js on :data:`LOGIN_SCRIPT`. That calls
``Cursor.auth.login`` with no credential store, opens no browser and prints
one link. Where the boundary cannot be set up the sign-in is refused, in the
sentence a turn would get. Agent settings shows
the link; the trader signs in on any device, and the SDK mints a user API key
named "OpenAlgo", valid for 90 days. The script prints it once, as one JSON
line on its stdout pipe; OpenAlgo seals it at once in one ``ag_secret`` row,
:data:`SECRET_NAME`, as ``{"apiKey", "email"?, "expiresAtMs"}``.

One sign-in runs at a time, for :data:`LOGIN_LIFETIME_S` at most, and Cancel
kills its process tree. Sign out deletes the row; the key stays valid at Grok
Build until it expires or is deleted on :data:`DASHBOARD_KEYS_URL`. A key
within :data:`RENEW_WITHIN_S` of its end asks the trader to sign in again.

Security invariants: the key reaches only the vault and the ``authenticate``
request of the engine's own process (``acp/grok_build.py``), never a log, a
file, an environment or a reply, and neither does the link outside the flow
the panel reads. A row that does not open is unreadable, never "signed out".
The sign-in runs with the engine's own home and the one environment allowlist,
so ``CURSOR_WEBSITE_URL`` and ``CURSOR_BACKEND_URL`` can never send it to
another site.
"""

from __future__ import annotations

import json
import re
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy.exc import SQLAlchemyError

from database import agent_db
from database.agent_vault import SecretUnreadable, unreadable_sentence
from services.agent import events
from services.agent import grok_build_account as account
from services.agent.engines import discovery, procs, standalone
from services.agent.engines.device_login import (
    CANCELLED,
    LIVE_STATES,
    LoginStatus,
    SignInRefused,
    SignOutResult,
)
from services.agent.engines.spec import EngineSpec, get_spec
from utils import real_threading
from utils.logging import get_logger

logger = get_logger(__name__)

KIND = "grok_build"
SECRET_NAME = "oauth:grok_build"
LOGIN_SCRIPT = Path(__file__).resolve().parent / "engines" / "acp" / "grok_build_login.cjs"
#: The SDK polls for about 20 minutes, so the sign-in never outlives it.
LOGIN_LIFETIME_S = 20 * 60.0
RENEW_WITHIN_S = 7 * 24 * 60 * 60.0
DASHBOARD_KEYS_URL = "https://cursor.com/dashboard?tab=integrations"
KILL_GRACE_S = 5.0
CANCEL_WAIT_S = 30.0
READ_POLL_S = 0.05
HUB_CALL_TIMEOUT_S = 30.0
MAX_KEY_CHARS = 4096
MAX_OUTPUT_BYTES = 64 * 1024
MAX_SAID_BYTES = 2048
_KEY = re.compile(r"[\x21-\x7e]{8,4096}")
_EMAIL = re.compile(r"[^\s@]{1,128}@[^\s@]{1,125}\.[^\s@]{1,64}")

SIGNED_OUT = "Grok Build SDK is not signed in for OpenAlgo. Sign in from Agent settings."
EXPIRED = "OpenAlgo's Grok Build sign-in has ended. Sign in to Grok Build SDK again."
NOT_INSTALLED = (
    "Grok Build SDK is not installed for OpenAlgo. Choose Install on the Engines page, then "
    "sign in."
)
LINK_REFUSED = (
    "Grok Build's sign-in sent a link OpenAlgo does not open, so the sign-in was stopped. "
    "Try again."
)
DID_NOT_FINISH = "The Grok Build sign-in did not finish. Try again."
TIMED_OUT = "The Grok Build sign-in link expired. Start sign-in again for a new link."
NOT_SAVED = "OpenAlgo could not save the Grok Build sign-in. Try again."
NOT_REMOVED = "OpenAlgo could not remove the Grok Build sign-in. Try again."


def renew_sentence(expires_at_ms: int) -> str:
    """What the Engines page says once a key is close to its end."""
    day = datetime.fromtimestamp(expires_at_ms / 1000, UTC).strftime("%d %b %Y")
    return (
        f"OpenAlgo's Grok Build sign-in ends on {day}. Sign in to Grok Build SDK again to keep "
        "using it."
    )


def signed_out_sentence() -> str:
    """What Sign out tells the trader: the key itself lives on at Grok Build."""
    return (
        "Signed out. The key OpenAlgo held stays valid at Grok Build until it ends; delete the "
        f"key named OpenAlgo on {DASHBOARD_KEYS_URL} to end it now."
    )


class Unreadable(Exception):
    """The sign-in is saved but does not open here. ``sentence`` is for the trader."""

    def __init__(self, sentence: str) -> None:
        super().__init__(sentence)
        self.sentence = sentence


@dataclass(frozen=True)
class Held:
    """The key OpenAlgo holds. ``repr`` never shows it."""

    key: str = field(repr=False)
    expires_at_ms: int
    email: str | None = None

    def expired(self, now: float | None = None) -> bool:
        return self.expires_at_ms <= (time.time() if now is None else now) * 1000

    def renew_soon(self, now: float | None = None) -> bool:
        moment = time.time() if now is None else now
        return self.expires_at_ms - moment * 1000 <= RENEW_WITHIN_S * 1000


def _released(fn: Callable[..., Any], *args: Any) -> Any:
    try:
        return fn(*args)
    finally:
        agent_db.db_session.remove()


def _on_hub(fn: Callable[..., Any], *args: Any) -> Any:
    """Run a database call where it may run: inline on the hub or a plain thread."""
    if real_threading.on_hub_thread():
        return fn(*args)
    return real_threading.run_on_hub(_released, fn, *args, timeout=HUB_CALL_TIMEOUT_S)


def parse_record(value: object, *, now: float | None = None) -> Held | None:
    """The SDK's login answer, or the row it was saved as, read without trusting it."""
    if not isinstance(value, dict):
        return None
    key = value.get("apiKey")
    expires = value.get("apiKeyExpiresAtMs", value.get("expiresAtMs"))
    if not isinstance(key, str) or not _KEY.fullmatch(key):
        return None
    if isinstance(expires, bool) or not isinstance(expires, int) or expires <= 0:
        return None
    email = value.get("email")
    held = Held(key, expires, email if isinstance(email, str) and _EMAIL.fullmatch(email) else None)
    return None if held.expired(now) else held


def _stored() -> object:
    try:
        stored = _on_hub(agent_db.read_secret, SECRET_NAME)
    except SecretUnreadable:
        raise Unreadable(unreadable_sentence("The Grok Build sign-in")) from None
    if stored is None:
        return None
    try:
        return json.loads(stored)
    except ValueError:
        raise Unreadable(unreadable_sentence("The Grok Build sign-in")) from None


def held() -> Held | None:
    """The key OpenAlgo holds, None when it holds none or it has ended.

    Raises:
        Unreadable: when the row is there but does not open here.
    """
    return parse_record(_stored())


def ended() -> bool:
    """True when OpenAlgo holds a key whose 90 days are over.

    Raises:
        Unreadable: when the row is there but does not open here.
    """
    record = _stored()
    return parse_record(record) is None and parse_record(record, now=0.0) is not None


def _save(found: Held) -> bool:
    record = {"apiKey": found.key, "expiresAtMs": found.expires_at_ms}
    if found.email:
        record["email"] = found.email
    ok, _error = _on_hub(agent_db.set_secret, SECRET_NAME, json.dumps(record))
    return bool(ok)


def _remove() -> bool:
    if _on_hub(agent_db.delete_secret, SECRET_NAME):
        return True
    return _on_hub(agent_db.secret_state, SECRET_NAME) == "missing"


def found_node(kind: str) -> Path | None:
    """The SDK's Node.js as the last engine check found it, not checked again."""
    state = discovery.current_state(kind)
    if state is None or state.installed is not True or not state.path:
        return None
    return Path(state.path)


def verified_node(spec: EngineSpec, found: Path) -> bool:
    """Whether ``found`` is still the pinned Node.js. Real threads only: it can hash."""
    return standalone.verified_program(spec) == found


def login_command(node: Path) -> list[str]:
    """The sign-in: the engine's launcher, in sign-in mode, on the SDK this
    Node.js belongs to (``<sdk>/cursor_sdk/_vendor/bridge/bin/node``)."""
    from services.agent.engines.acp import grok_build

    return [*grok_build.adapter_argv(node.parents[4]), "--login"]


@dataclass(eq=False)
class _Flow:
    """One sign-in. ``status`` and ``proc`` are written under ``_lock``."""

    spec: EngineSpec
    node: Path
    argv: list[str]
    flow_id: str = field(default_factory=lambda: uuid.uuid4().hex)
    cancel: Any = field(default_factory=real_threading.Event)
    done: Any = field(default_factory=real_threading.Event)
    status: LoginStatus | None = None
    proc: Any = None
    deadline: float = 0.0
    said: bytearray = field(default_factory=bytearray)


_lock = real_threading.Lock()
_flow: _Flow | None = None


def can_sign_out(_kind: str = KIND) -> bool:
    return True


def holds(_kind: str = KIND) -> bool:
    """True while the vault holds a Grok Build key, usable, ended or unreadable."""
    try:
        return _stored() is not None
    except Unreadable:
        return True
    except (TimeoutError, SQLAlchemyError) as exc:
        logger.warning(
            f"The vault did not say whether it holds a Grok Build key: {type(exc).__name__}"
        )
        return False


def link_hosts(kind: str = KIND) -> list[str]:
    rule = get_spec(kind).sign_in.link
    return [] if rule is None else [*rule.hosts, *rule.host_suffixes]


def status(kind: str = KIND) -> LoginStatus:
    """The newest sign-in as it stands; ``idle`` when none has run."""
    with _lock:
        flow = _flow
        current = flow.status if flow is not None else None
    return current or LoginStatus(kind)


def start(kind: str = KIND, *, force: bool = False) -> LoginStatus:
    """Start the sign-in, or return the one already running.

    Without ``force`` a key OpenAlgo holds and that is not close to its end is
    kept and reported signed in; ``force`` signs in again and replaces a
    sign-in already running.

    Raises:
        SignInRefused: when the SDK is not installed, or a sign-in is stopping.
    """
    global _flow
    spec = get_spec(kind)
    never = discovery.never_runs_here(spec)
    if never is not None:
        raise SignInRefused("unavailable", never)
    if standalone.removing(kind):
        raise SignInRefused(
            "busy", "OpenAlgo is removing Grok Build SDK from this machine. Try again after."
        )
    with _lock:
        running = _flow if _flow is not None and not _flow.done.is_set() else None
    if running is not None and not force:
        return running.status or LoginStatus(kind)
    if running is not None:
        running.cancel.set()
        if not real_threading.wait_for(running.done, CANCEL_WAIT_S):
            raise SignInRefused(
                "busy",
                "The previous Grok Build sign-in is still stopping. Try again in a moment.",
            )
    if not force:
        try:
            kept = held()
        except Unreadable:
            kept = None
        if kept is not None and usable(kept):
            return LoginStatus(kind, "signed_in")
    node = found_node(kind)
    if node is None:
        raise SignInRefused("not_installed", NOT_INSTALLED)
    flow = _Flow(spec, node, login_command(node))
    flow.deadline = time.monotonic() + LOGIN_LIFETIME_S
    flow.status = LoginStatus(
        kind, "starting", flow.flow_id, expires_at=time.time() + LOGIN_LIFETIME_S
    )
    with _lock:
        if _flow is not None and not _flow.done.is_set():
            return _flow.status or LoginStatus(kind)
        _flow = flow
    logger.info("Starting the Grok Build sign-in")
    real_threading.Thread(target=_run, args=(flow,), name="grok-build-sign-in", daemon=True).start()
    events.sign_in_moved(kind)
    return status(kind)


def usable(kept: Held) -> bool:
    """Whether the kept key can stand for a new sign-in: the account last answered
    that it runs on a paid plan, and the key is not near its end."""
    found = account.held_verdict(kept.key)
    return found is not None and found.plan == "paid" and not kept.renew_soon()


def cancel(kind: str = KIND, *, wait: float = CANCEL_WAIT_S) -> LoginStatus:
    """Stop the sign-in in flight and its process tree. Idempotent."""
    with _lock:
        flow = _flow
    if flow is not None and not flow.done.is_set():
        flow.cancel.set()
        real_threading.wait_for(flow.done, wait)
    return status(kind)


def sign_out(kind: str = KIND, **_ignored: object) -> SignOutResult:
    """Stop any sign-in and delete the key's row; the key itself ends at Grok Build."""
    cancel(kind)
    if not _remove():
        return SignOutResult(False, NOT_REMOVED, signed_in=None)
    account.forget()
    logger.info("Signed Grok Build SDK out")
    events.sign_in_moved(kind)
    _refresh()
    return SignOutResult(True, signed_out_sentence(), signed_in=False)


def _end(flow: _Flow, state: str, message: str) -> None:
    with _lock:
        current = flow.status
        if current is not None and current.state not in LIVE_STATES:
            return
        flow.status = LoginStatus(flow.spec.kind, state, flow.flow_id, message=message)
    logger.info(f"The Grok Build sign-in ended: {state}")
    events.sign_in_moved(flow.spec.kind)


def _show(flow: _Flow, link: str) -> None:
    with _lock:
        current = flow.status
        if current is None or current.state not in LIVE_STATES:
            return
        flow.status = LoginStatus(
            flow.spec.kind,
            "pending",
            flow.flow_id,
            verification_url=link,
            expires_at=current.expires_at,
        )
    events.sign_in_moved(flow.spec.kind)


def _refresh() -> None:
    try:
        discovery.request_refresh(rescan=False)
    except Exception:
        logger.exception("Could not check Grok Build SDK again after its sign-in")


def _run(flow: _Flow) -> None:
    try:
        _sign_in(flow)
    except Exception:
        logger.exception("The Grok Build sign-in failed")
        _end(flow, "failed", DID_NOT_FINISH)
    finally:
        proc = flow.proc
        if proc is not None:
            try:
                if proc.poll() is None:
                    procs.kill_tree(proc, grace=KILL_GRACE_S)
            finally:
                procs.close_pipes(proc)
        _end(flow, "failed", DID_NOT_FINISH)
        _log_said(flow)
        flow.done.set()


def _log_said(flow: _Flow) -> None:
    """The launcher's last line, which names a class and never a key, for a
    sign-in that did not finish."""
    status = flow.status
    lines = bytes(flow.said).decode("utf-8", errors="replace").strip().splitlines()
    if lines and status is not None and status.state == "failed":
        logger.warning("The Grok Build sign-in's launcher said: %s", lines[-1][:300])


def _spawn(flow: _Flow) -> Any:
    if not verified_node(flow.spec, flow.node):
        _end(flow, "failed", NOT_INSTALLED)
        return None
    try:
        cwd, tmp = procs.engine_login_dirs(flow.spec)
    except procs.ScratchRootError as exc:
        logger.exception("Could not prepare the folder for the Grok Build sign-in")
        _end(flow, "failed", exc.sentence)
        return None
    from services.agent.engines.acp import grok_build

    env = discovery.env_for(flow.spec, "login", tmp_dir=tmp)
    env[grok_build.CHECKS_ENV] = json.dumps(grok_build.boundary_checks())
    try:
        proc = procs.spawn(
            flow.argv,
            env=env,
            cwd=cwd,
            purpose="login",
            stdio=procs.Stdio(stdin=procs.DEVNULL, stdout=procs.PIPE, stderr=procs.PIPE),
        )
    except (OSError, procs.ArgvRefused):
        logger.exception("Could not start the Grok Build sign-in")
        _end(flow, "failed", NOT_INSTALLED)
        return None
    with _lock:
        flow.proc = proc
    return proc


def _lines(buffer: bytearray) -> list[object]:
    """Each whole JSON line in ``buffer``, taken out of it; a line that is not
    JSON is dropped unread."""
    out: list[object] = []
    while b"\n" in buffer:
        line, _, rest = bytes(buffer).partition(b"\n")
        buffer[:] = rest
        try:
            out.append(json.loads(line.decode("utf-8")))
        except (UnicodeDecodeError, ValueError):
            continue
    return out


def _sign_in(flow: _Flow) -> None:
    proc = _spawn(flow)
    if proc is None:
        return
    reader = procs.PipeReader(proc.stdout)
    errors = procs.PipeReader(proc.stderr)
    buffer = bytearray()
    while True:
        flow.said += errors.read()
        del flow.said[:-MAX_SAID_BYTES]
        if flow.cancel.is_set():
            procs.kill_tree(proc, grace=KILL_GRACE_S)
            _end(flow, "cancelled", CANCELLED)
            return
        if time.monotonic() >= flow.deadline:
            procs.kill_tree(proc, grace=KILL_GRACE_S)
            _end(flow, "expired", TIMED_OUT)
            return
        chunk = reader.read()
        if chunk:
            buffer += chunk
            if len(buffer) > MAX_OUTPUT_BYTES:
                procs.kill_tree(proc, grace=KILL_GRACE_S)
                _end(flow, "failed", DID_NOT_FINISH)
                return
            for message in _lines(buffer):
                if _take(flow, proc, message):
                    return
            continue
        if proc.poll() is not None and reader.eof:
            _end(flow, "failed", DID_NOT_FINISH)
            return
        real_threading.sleep(READ_POLL_S)


def _take(flow: _Flow, proc: Any, message: object) -> bool:
    """Act on one line the login script printed. True when the sign-in is over."""
    if not isinstance(message, dict):
        return False
    if "link" in message:
        link = message.get("link")
        accepted = flow.spec.sign_in.accept_link(link) if isinstance(link, str) else None
        if accepted is None:
            procs.kill_tree(proc, grace=KILL_GRACE_S)
            _end(flow, "failed", LINK_REFUSED)
            return True
        _show(flow, accepted)
        return False
    if "signedIn" in message:
        found = parse_record(message.get("signedIn"))
        if found is None:
            _end(flow, "failed", DID_NOT_FINISH)
            return True
        _finish(flow, found)
        return True
    if "failed" in message:
        from services.agent.engines.acp import grok_build

        if message.get("failed") == "boundary":
            _end(flow, "failed", grok_build.boundary_sentence(message.get("check")))
        elif message.get("failed") == "lookup":
            _end(flow, "failed", grok_build.LOOKUP_FAILED)
        else:
            _end(flow, "failed", DID_NOT_FINISH)
        return True
    return False


def _finish(flow: _Flow, found: Held) -> None:
    """Seal the key, then ask the account whether its plan runs apps."""
    if flow.cancel.is_set():
        _end(flow, "cancelled", CANCELLED)
        return
    if not _save(found):
        _end(flow, "failed", NOT_SAVED)
        return
    account.forget()
    plan = account.verdict(found.key, fresh=True)
    _refresh()
    if plan.plan == "required":
        _end(flow, "failed", account.PAID_PLAN)
        return
    _end(flow, "signed_in", "")


def reset_for_tests() -> None:
    """Forget the flow, after its thread has ended."""
    global _flow
    with _lock:
        flow = _flow
        _flow = None
    if flow is not None:
        flow.cancel.set()
        real_threading.wait_for(flow.done, CANCEL_WAIT_S)
