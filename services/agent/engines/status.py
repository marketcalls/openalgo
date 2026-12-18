# Partly ported from OpenMausBot (server/drivers/claude-auth-status.ts, server/drivers/codex-login.ts, server/drivers/acp/grok-sign-in.ts), Copyright 2026 Milind Soni and OpenMausBot contributors, Apache License 2.0; changed: ported to Python and adapted.
"""Sign-in status, asked of the CLI itself and never read from its files.

Each spec's :class:`~services.agent.engines.spec.StatusCheck` names a command
and one of the parsers below. :func:`check_sign_in` runs it with the
environment a turn would get, so the answer matches the turn, and with no
provider key in it, so an API key can never read as a subscription sign-in.

``signed_in`` is True, False, or None for unknown. A timeout, a crash or an
answer nobody can read is unknown: never "signed out", never "not installed".

The parsers take a :class:`~services.agent.engines.procs.ProbeOutput` and never
log it: a status answer can carry an email or a masked key.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from services.agent.engines.procs import ProbeOutput, run_probe
from services.agent.engines.spec import EngineSpec

#: Seconds one status command may take, the same for every CLI.
STATUS_TIMEOUT_S = 8.0

_EMAIL = re.compile(r"[^\s@]+@[^\s@]+\.[^\s@]+")
_CONTROL = re.compile("[\x00-\x1f\x7f\u200b-\u200f\u202a-\u202e\u2060-\u2069\ufeff]")


@dataclass(frozen=True)
class SignInStatus:
    """What the CLI said about its sign-in.

    ``account`` holds only ``email``, ``organization`` and ``method``
    (``subscription``, ``api_key``, or ``free`` for a CLI that runs free models
    with no sign-in stored) when the CLI reported them. ``reported``
    is False for a CLI that has no way to report. ``detail`` is a trader
    sentence for an unknown answer. ``refused``: the spec's ``StatusCheck.refuse``
    keeps the CLI off, and ``detail`` says why; the CLI was not asked.
    """

    signed_in: bool | None
    account: Mapping[str, str] = field(default_factory=dict)
    reported: bool = True
    detail: str | None = None
    refused: bool = False


def bounded_text(value: object, limit: int) -> str | None:
    """``value`` stripped, when it is text of at most ``limit`` characters with no
    control or direction character; else None. For what a CLI reports."""
    if not isinstance(value, str):
        return None
    value = value.strip()
    if not value or len(value) > limit or _CONTROL.search(value):
        return None
    return value


def parse_claude_auth_status(out: ProbeOutput) -> SignInStatus:
    """``claude auth status --json``: only ``loggedIn`` decides.

    The CLI exits non-zero when signed out, so the exit code is ignored and
    the JSON read either way. ``loggedIn: false`` is signed out; anything that
    is not JSON with a boolean ``loggedIn`` is unknown.
    """
    try:
        payload = json.loads(out.stdout)
    except (ValueError, TypeError):
        return SignInStatus(None)
    if not isinstance(payload, dict) or not isinstance(payload.get("loggedIn"), bool):
        return SignInStatus(None)
    if payload["loggedIn"] is False:
        return SignInStatus(False)
    account: dict[str, str] = {}
    email = bounded_text(payload.get("email"), 254)
    if email and _EMAIL.fullmatch(email):
        account["email"] = email
    organization = bounded_text(payload.get("orgName"), 160)
    if organization:
        account["organization"] = organization
    account["method"] = "api_key" if payload.get("authMethod") == "api_key" else "subscription"
    return SignInStatus(True, account)


_CODEX_SIGNED_IN = re.compile(r"^(?:logged in|api key configured)\b", re.I | re.M)
_CODEX_API_KEY = re.compile(r"^(?:api key configured|logged in using an api key)\b", re.I | re.M)
_CODEX_SIGNED_OUT = re.compile(r"^(?:not logged in|error checking login status)\b", re.I | re.M)


def parse_codex_login_status(out: ProbeOutput) -> SignInStatus:
    """``codex login status``.

    codex-cli 0.160.1 prints "Logged in using ChatGPT", "Logged in using an API
    key - ...", "Not logged in", or "Error checking login status: ..." for a
    login it cannot read; 0.165.0 prints "API key configured - ..." for a key.
    It writes to stderr and exits 1 when signed out.
    """
    said = out.text
    if out.returncode == 0 and _CODEX_SIGNED_IN.search(said):
        method = "api_key" if _CODEX_API_KEY.search(said) else "subscription"
        return SignInStatus(True, {"method": method})
    if out.returncode not in (0, None) and _CODEX_SIGNED_OUT.search(said):
        return SignInStatus(False)
    return SignInStatus(None)


_GROK_SIGNED_IN = re.compile(r"\bYou are (?:logged in|using XAI_API_KEY|authenticated via)\b", re.I)
_GROK_API_KEY = re.compile(r"\bYou are using XAI_API_KEY\b", re.I)
_GROK_SIGNED_OUT = re.compile(
    r"\bYou are not authenticated\b|\bnot logged in\b|\btoken (?:is invalid or )?expired\b",
    re.I,
)


def parse_grok_models(out: ProbeOutput) -> SignInStatus:
    """``grok models``, which exits 0 either way.

    grok 1.0.25 prints "You are logged in with ...", "You are using XAI_API_KEY.",
    "You are authenticated via deployment key." or "You are not authenticated.";
    its errors say "Not logged in. Run `grok login`.", "Token expired. ..." or
    "Your auth token is invalid or expired. ...".
    """
    said = out.text
    if _GROK_SIGNED_IN.search(said):
        method = "api_key" if _GROK_API_KEY.search(said) else "subscription"
        return SignInStatus(True, {"method": method})
    if _GROK_SIGNED_OUT.search(said):
        return SignInStatus(False)
    return SignInStatus(None)


def not_reported(spec: EngineSpec) -> SignInStatus:
    return SignInStatus(None, reported=False, detail="This CLI does not report its sign-in.")


def _unknown(spec: EngineSpec, out: ProbeOutput, limit: float) -> SignInStatus:
    if out.timed_out:
        detail = (
            f"{spec.title} took longer than {limit:g} seconds to report its "
            "sign-in. The machine may be busy; check again."
        )
    elif out.error is not None:
        detail = f"OpenAlgo could not ask {spec.title} about its sign-in. Check again."
    else:
        detail = (
            f"{spec.title} gave an answer about its sign-in that OpenAlgo could not read. "
            f"Update {spec.title}, then check again."
        )
    return SignInStatus(None, detail=detail)


def check_sign_in(
    spec: EngineSpec,
    argv_prefix: list[str],
    *,
    env: Mapping[str, str],
    cwd: Path,
    timeout: float | None = None,
) -> SignInStatus:
    """Ask the CLI whether it is signed in. Call from a real thread.

    Args:
        spec: The engine.
        argv_prefix: The resolved command for the CLI (discovery's argv).
        env: ``child_env(spec, "status", ...)``: what a turn would get.
        cwd: The probe folder.
        timeout: Seconds per command; :data:`STATUS_TIMEOUT_S` by default.
    """
    if spec.status is None:
        return not_reported(spec)
    refused = spec.status.refuse() if spec.status.refuse is not None else None
    if refused is not None:
        return SignInStatus(None, detail=refused, refused=True)
    limit = timeout if timeout is not None else spec.status.timeout_s or STATUS_TIMEOUT_S
    answer = SignInStatus(None)
    for _ in range(max(1, spec.status.confirm_signed_out)):
        out = run_probe(
            [*argv_prefix, *spec.status.args],
            env=env,
            cwd=cwd,
            timeout=limit,
            purpose="status",
        )
        if out.timed_out or out.error is not None or out.truncated:
            return _unknown(spec, out, limit)
        answer = spec.status.parse(out)
        if answer.signed_in is None:
            return answer if answer.detail else _unknown(spec, out, limit)
        if answer.signed_in is True:
            return answer
    return answer
