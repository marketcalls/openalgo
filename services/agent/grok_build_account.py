# Partly ported from OpenMausBot (server/drivers/grok-build/account.ts, server/drivers/grok-build/plan.ts), Copyright 2026 Milind Soni and OpenMausBot contributors, Apache License 2.0; changed: ported to Python, read through OpenAlgo's shared HTTP client, plan answers kept per key digest.
"""What a Grok Build key's account says: its email, its models, and whether its plan runs apps.

Both reads go to ``api.cursor.com`` with the key in the ``Authorization``
header alone, follow no redirect, and never log or repeat the key or the
answer's words. Grok Build's servers refuse every app on a Free account
(the one a SuperGrok subscription brings included): ``/v1/me`` and
``/v1/models`` answer 403 ``plan_required``, and a run ends with
``plan_required``, ``PRO_USER_ONLY`` or ``FREE_TIER_UPGRADE_REQUIRED``. That
answer is held for :data:`VERDICT_S` per key, by its digest, so the Engines
page does not ask on every check.
"""

from __future__ import annotations

import hashlib
import json
import re
import time
from collections.abc import Callable
from dataclasses import dataclass

import httpx

from services.agent.engines.spec import EngineModel
from utils import real_threading
from utils.httpx_client import get_httpx_client
from utils.logging import get_logger

logger = get_logger(__name__)

API_URL = "https://api.cursor.com"
PRICING_URL = "https://grok.com/pricing"
TIMEOUT_S = 10.0
#: How long a plan answer stands; a plan bought or changed shows on the next read after it.
VERDICT_S = 5 * 60.0
MAX_MODELS = 200
MAX_LABEL_CHARS = 120
PLAN_REFUSALS = frozenset({"plan_required", "PRO_USER_ONLY", "FREE_TIER_UPGRADE_REQUIRED"})
_PLAN_WORDS = re.compile(r"\[plan_required\]|not available for free users", re.I)
_MODEL_ID = re.compile(r"[a-z0-9][a-z0-9._:+-]{0,159}", re.I)
_EMAIL = re.compile(r"[^\s@]{1,128}@[^\s@]{1,125}\.[^\s@]{1,64}")

PAID_PLAN = (
    "Grok Build SDK needs a paid Grok Build plan. Upgrade the account at grok.com/pricing, "
    "or sign in with another account."
)
UNREACHABLE = (
    "OpenAlgo could not reach Grok Build to check the account. Check the server's internet "
    "connection, then check again."
)
REFUSED_KEY = "Grok Build refused OpenAlgo's sign-in. Sign in to Grok Build SDK again."

Fetch = Callable[[str, str], httpx.Response]


def refuses_plan(code: object, message: object = None) -> bool:
    """Whether an error code, or the words of an error that carries none, says the
    account's plan cannot run apps."""
    if isinstance(code, str) and code in PLAN_REFUSALS:
        return True
    return isinstance(message, str) and _PLAN_WORDS.search(message) is not None


class AccountError(Exception):
    """A read that did not answer. ``status`` is 0 when Grok Build was not reached."""

    def __init__(self, status: int, code: str | None = None) -> None:
        super().__init__(f"Grok Build answered {status}")
        self.status = status
        self.code = code

    @property
    def signed_out(self) -> bool:
        return self.status == 401

    @property
    def plan_required(self) -> bool:
        return refuses_plan(self.code)


def _get(url: str, key: str) -> httpx.Response:
    return get_httpx_client().get(
        url,
        headers={"Authorization": f"Bearer {key}", "Accept": "application/json"},
        timeout=TIMEOUT_S,
        follow_redirects=False,
    )


_fetch: Fetch = _get


def use_fetch(fetch: Fetch | None) -> None:
    """Send the reads through ``fetch`` (tests); None goes back to the network."""
    global _fetch
    _fetch = fetch or _get


def _error_code(text: str) -> str | None:
    try:
        body = json.loads(text)
    except ValueError:
        return None
    if not isinstance(body, dict):
        return None
    inner = body.get("error")
    code = inner.get("code") if isinstance(inner, dict) else body.get("code")
    return code if isinstance(code, str) and len(code) <= 80 else None


def _read(path: str, key: str) -> object:
    try:
        response = _fetch(f"{API_URL}{path}", key)
    except httpx.HTTPError as exc:
        logger.warning(f"Grok Build could not be reached for {path}: {type(exc).__name__}")
        raise AccountError(0) from None
    if response.status_code != 200:
        raise AccountError(response.status_code, _error_code(response.text))
    try:
        return json.loads(response.text)
    except ValueError:
        raise AccountError(response.status_code) from None


def read_email(key: str) -> str | None:
    """The account's email, when the key belongs to a person.

    Raises:
        AccountError: when Grok Build did not answer with the account.
    """
    body = _read("/v1/me", key)
    email = body.get("userEmail") if isinstance(body, dict) else None
    return email if isinstance(email, str) and _EMAIL.fullmatch(email) else None


def read_models(key: str) -> tuple[EngineModel, ...]:
    """The account's models in the order it lists them; a model it also offers at
    Fast speed is listed again as ``<id>-fast``.

    Raises:
        AccountError: when Grok Build did not answer with the list.
    """
    body = _read("/v1/models", key)
    items = body.get("items") if isinstance(body, dict) else None
    models: list[EngineModel] = []
    seen: set[str] = set()
    for item in items if isinstance(items, list) else []:
        if not isinstance(item, dict) or len(models) >= MAX_MODELS:
            continue
        model_id = item.get("id")
        if not isinstance(model_id, str) or not _MODEL_ID.fullmatch(model_id.strip()):
            continue
        model_id = model_id.strip()
        if model_id in seen:
            continue
        seen.add(model_id)
        name = item.get("displayName")
        label = (
            name.strip()[:MAX_LABEL_CHARS] if isinstance(name, str) and name.strip() else model_id
        )
        models.append(EngineModel(model_id, label))
        if _has_fast(item.get("variants")) and f"{model_id}-fast" not in seen:
            seen.add(f"{model_id}-fast")
            models.append(EngineModel(f"{model_id}-fast", f"{label} Fast"))
    return tuple(models)


def _has_fast(variants: object) -> bool:
    """Whether a model is offered both at standard speed and Fast."""
    speeds: set[str] = set()
    for variant in variants if isinstance(variants, list) else []:
        params = variant.get("params") if isinstance(variant, dict) else None
        for param in params if isinstance(params, list) else []:
            if isinstance(param, dict) and param.get("id") == "fast":
                value = param.get("value")
                if isinstance(value, str):
                    speeds.add(value)
    return {"true", "false"} <= speeds


@dataclass(frozen=True)
class Verdict:
    """What the account said of its plan: ``paid``, ``required``, ``rejected``
    (the key was refused) or ``unknown`` (not reached), and its email."""

    plan: str
    email: str | None = None


_verdicts: dict[str, tuple[Verdict, float]] = {}
_verdicts_lock = real_threading.Lock()


def _digest(key: str) -> str:
    return hashlib.sha256(key.encode("utf-8")).hexdigest()


def verdict(key: str, *, fresh: bool = False) -> Verdict:
    """The account's plan, asked of ``/v1/me`` once the last answer for this key is
    older than :data:`VERDICT_S` or ``fresh`` asks. Real threads only."""
    digest = _digest(key)
    with _verdicts_lock:
        held = _verdicts.get(digest)
    if not fresh and held is not None and time.monotonic() - held[1] < VERDICT_S:
        return held[0]
    try:
        found = Verdict("paid", read_email(key))
    except AccountError as exc:
        if exc.plan_required:
            found = Verdict("required")
        elif exc.signed_out:
            found = Verdict("rejected")
        else:
            return Verdict("unknown")
    with _verdicts_lock:
        _verdicts.clear()
        _verdicts[digest] = (found, time.monotonic())
    return found


def held_verdict(key: str) -> Verdict | None:
    """The answer held for this key while it is younger than :data:`VERDICT_S`,
    without asking again."""
    with _verdicts_lock:
        held = _verdicts.get(_digest(key))
    if held is None or time.monotonic() - held[1] >= VERDICT_S:
        return None
    return held[0]


def note(key: str, plan: str) -> None:
    """A model list or a turn said what the plan is: held without asking again."""
    with _verdicts_lock:
        held = _verdicts.get(_digest(key))
        email = held[0].email if held is not None else None
        _verdicts.clear()
        _verdicts[_digest(key)] = (Verdict(plan, email), time.monotonic())


def forget() -> None:
    """Drop every held answer, as a sign-in or sign-out does."""
    with _verdicts_lock:
        _verdicts.clear()
