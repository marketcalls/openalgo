# Partly ported from OpenMausBot (server/drivers/chatgpt-plan-auth.ts), Copyright 2026 Milind Soni and OpenMausBot contributors, Apache License 2.0; changed: ported to Python and adapted.
"""The models a ChatGPT plan offers: OpenAI's live list first, ours as the fallback.

**The live list is the source.** ``GET https://api.openai.com/v1/models`` with
the plan's access token answers ``{"models": [{"slug", "display_name",
"visibility", ...}]}``. The entries whose ``visibility`` is ``list`` are the
ones to offer, in the server's order
(https://developers.openai.com/siwc/token-sharing-open-source/models-and-inference,
read 4 Dec 2026). :func:`live_models` reads it with the signed-in token and
keeps it for five minutes; a new sign-in brings a new token and so a new list.

**The fallback is ours to maintain.** With no sign-in, or when the live list
does not answer or has another shape, :func:`plan_models` offers LiteLLM's
``chatgpt/*`` registry entries plus :data:`SUPPLEMENTAL`, and says so with
``source: "fallback"``. It stays until a real account has proved the live
list; :data:`SUPPLEMENTAL` gains a name only after a real plan answered with
it, never because it appears upstream.

**Registry entries still matter for a live model.** The capability lookups
(``supports_reasoning``, ``supports_vision``) and the context window come from
LiteLLM's ``chatgpt/<slug>`` entry. A live slug without one is offered with
unknown capabilities rather than borrowing the priced ``openai/`` entry of the
same name.

**No prices, deliberately.** The entries carry capability and context metadata
and no cost keys, so ``catalog.estimate_cost`` keeps returning None and a plan
turn is reported as subscription usage rather than as costing zero. See
``chatgpt_oauth.apply_billing``.
"""

import hashlib
import json
import re
import warnings
from dataclasses import dataclass
from typing import Any

import httpx

from services.agent import chatgpt_oauth
from utils.logging import get_logger
from utils.thread_safe_cache import LockedTTLCache

logger = get_logger(__name__)

PROVIDER = "chatgpt"
SOURCE_LIVE = "live"
SOURCE_FALLBACK = "fallback"
LIVE_TTL_SECONDS = 300
UNAVAILABLE_TTL_SECONDS = 60
HTTP_TIMEOUT_SECONDS = 15.0
MAX_RESPONSE_BYTES = 1_048_576
MAX_MODELS = 200

_SLUG = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}")
_UNREACHABLE = "OpenAlgo could not fetch the models of your ChatGPT plan, so it shows its own list."
_REFUSED = (
    "ChatGPT did not allow OpenAlgo to list your plan's models, so it shows its own list. "
    "Check plan usage in ChatGPT Settings."
)
_UNEXPECTED = (
    "ChatGPT answered the model list in an unexpected form, so OpenAlgo shows its own list."
)

_live: LockedTTLCache = LockedTTLCache(maxsize=4, ttl=LIVE_TTL_SECONDS)
_unavailable: LockedTTLCache = LockedTTLCache(maxsize=4, ttl=UNAVAILABLE_TTL_SECONDS)


class LiveListUnavailable(RuntimeError):
    """The live model list did not answer; ``str()`` is the trader's sentence."""


@dataclass(frozen=True, slots=True)
class PlanModel:
    """One model a ChatGPT plan offers.

    Attributes:
        slug: OpenAI's name for it, such as ``gpt-5.4``.
        display_name: The name OpenAI shows, or the slug when there is none.
    """

    slug: str
    display_name: str

    @property
    def model_id(self) -> str:
        """The id a plan row stores, ``chatgpt/<slug>``."""
        return f"{PROVIDER}/{self.slug}"

    def as_dict(self) -> dict[str, str]:
        """``{id, slug, display_name}``."""
        return {"id": self.model_id, "slug": self.slug, "display_name": self.display_name}


@dataclass(frozen=True, slots=True)
class PlanModels:
    """The models to offer, and where they came from.

    Attributes:
        source: :data:`SOURCE_LIVE` or :data:`SOURCE_FALLBACK`.
        models: In the order to show them.
        message: Why the fallback is shown, when the live list failed; else empty.
    """

    source: str
    models: tuple[PlanModel, ...]
    message: str = ""


def _text(value: Any, limit: int) -> bool:
    return isinstance(value, str) and 0 < len(value) <= limit and value.isprintable()


def parse_live_models(body: Any) -> list[PlanModel]:
    """The listed models from a ``/v1/models`` answer, in the server's order.

    Args:
        body: The parsed JSON answer.

    Returns:
        The entries with ``visibility`` ``list`` and a usable slug, without
        duplicates and at most :data:`MAX_MODELS`.

    Raises:
        LiveListUnavailable: When the answer has no ``models`` list.
    """
    rows = body.get("models") if isinstance(body, dict) else None
    if not isinstance(rows, list):
        raise LiveListUnavailable(_UNEXPECTED)
    seen: set[str] = set()
    models: list[PlanModel] = []
    for row in rows:
        if not isinstance(row, dict) or row.get("visibility") != "list":
            continue
        slug = row.get("slug")
        if not isinstance(slug, str) or not _SLUG.fullmatch(slug) or slug in seen:
            continue
        name = row.get("display_name")
        models.append(PlanModel(slug=slug, display_name=name if _text(name, 128) else slug))
        seen.add(slug)
        if len(models) >= MAX_MODELS:
            break
    return models


def _fetch(token: str) -> Any:
    url = f"{chatgpt_oauth.inference_base()}/models"
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/json",
        "User-Agent": "OpenAlgo",
    }
    chunks: list[bytes] = []
    try:
        with (
            httpx.Client(timeout=HTTP_TIMEOUT_SECONDS, follow_redirects=False) as client,
            client.stream("GET", url, headers=headers) as response,
        ):
            declared = response.headers.get("content-length", "")
            if declared.isdigit() and int(declared) > MAX_RESPONSE_BYTES:
                raise ValueError("oversized response")
            size = 0
            for chunk in response.iter_bytes():
                size += len(chunk)
                if size > MAX_RESPONSE_BYTES:
                    raise ValueError("oversized response")
                chunks.append(chunk)
            status = response.status_code
    except Exception as exc:
        logger.error("The ChatGPT model list could not be fetched: %s", type(exc).__name__)
        raise LiveListUnavailable(_UNREACHABLE) from None
    if status in (401, 403):
        logger.warning("ChatGPT refused the model list with HTTP %s", status)
        raise LiveListUnavailable(_REFUSED)
    if status != 200:
        logger.warning("ChatGPT answered the model list with HTTP %s", status)
        raise LiveListUnavailable(_UNREACHABLE)
    try:
        return json.loads(b"".join(chunks).decode("utf-8"))
    except ValueError:
        raise LiveListUnavailable(_UNEXPECTED) from None


def live_models() -> list[PlanModel]:
    """The signed-in plan's models from OpenAI, cached for five minutes.

    A list that did not answer is not asked for again for a minute.

    Returns:
        The listed models, in the server's order.

    Raises:
        ChatGptOAuthError: With the trader's sentence when there is no usable
            sign-in.
        LiveListUnavailable: When the list did not answer.
    """
    token = chatgpt_oauth.access_token()
    key = hashlib.sha256(token.encode("utf-8")).hexdigest()
    cached = _live.get(key)
    if cached is not None:
        return list(cached)
    failed = _unavailable.get(key)
    if failed is not None:
        raise LiveListUnavailable(failed)
    try:
        models = parse_live_models(_fetch(token))
    except LiveListUnavailable as exc:
        _unavailable[key] = str(exc)
        raise
    _live[key] = tuple(models)
    logger.info("ChatGPT listed %d models for this plan", len(models))
    return models


def fallback_models() -> list[PlanModel]:
    """OpenAlgo's own list: LiteLLM's ``chatgpt/*`` entries and the supplement.

    Returns:
        The models, in LiteLLM's order.
    """
    from services.agent import catalog

    prefix = f"{PROVIDER}/"
    models: list[PlanModel] = []
    for info in catalog.list_models(PROVIDER):
        slug = info.id.removeprefix(prefix)
        if _SLUG.fullmatch(slug):
            models.append(PlanModel(slug=slug, display_name=slug))
    return models


def plan_models() -> PlanModels:
    """The models to offer for a ChatGPT plan: live when it answers, else the fallback.

    Returns:
        The list and its source. Never raises.
    """
    if not chatgpt_oauth.is_authorised():
        return PlanModels(SOURCE_FALLBACK, tuple(fallback_models()))
    try:
        return PlanModels(SOURCE_LIVE, tuple(live_models()))
    except (chatgpt_oauth.ChatGptOAuthError, LiveListUnavailable) as exc:
        return PlanModels(SOURCE_FALLBACK, tuple(fallback_models()), str(exc))


def catalog_rows() -> tuple[PlanModels, list[dict[str, Any]]]:
    """The plan's models as provider catalogue rows, for the model picker.

    A model with a LiteLLM ``chatgpt/`` entry carries its capabilities and
    context window; one without carries None for each.

    Returns:
        The listing and one ``ModelInfo.as_dict()`` row per model, with a
        ``display_name`` added.
    """
    from services.agent import catalog

    listing = plan_models()
    known = {info.id: info for info in catalog.list_models(PROVIDER, chat_only=False)}
    rows = []
    for model in listing.models:
        info = known.get(model.model_id) or catalog.ModelInfo(
            id=model.model_id,
            provider=PROVIDER,
            qualified_id=model.model_id,
            catalog_key=None,
            mode=None,
            max_input_tokens=None,
            max_output_tokens=None,
            input_price_per_million=None,
            output_price_per_million=None,
            supports_function_calling=None,
            supports_vision=None,
            supports_reasoning=None,
        )
        rows.append({**info.as_dict(), "display_name": model.display_name})
    return listing, rows


#: Shared by every supplemental registry entry.
_BASE: dict[str, Any] = {
    "litellm_provider": PROVIDER,
    "mode": "responses",
    "supported_endpoints": ["/v1/chat/completions", "/v1/responses"],
    "supports_function_calling": True,
    "supports_parallel_function_calling": True,
    "supports_response_schema": True,
    "supports_reasoning": True,
    "supports_vision": True,
    "max_output_tokens": 128000,
}

#: Bare model name -> the fields that differ from `_BASE`, for a model a real
#: plan answered with that LiteLLM's registry does not list. Context windows
#: are the ones LiteLLM records for the same model on the API path.
SUPPLEMENTAL: dict[str, dict[str, Any]] = {}


def entry(name: str) -> dict[str, Any]:
    """Build the registry entry for one supplemental model.

    Args:
        name: The bare model name, for example `gpt-5.6-sol`.

    Returns:
        A fresh dict, so a caller mutating it cannot reach this module's state.
    """
    return {**_BASE, **SUPPLEMENTAL.get(name, {})}


def _has_chatgpt_entry(cost: Any, key: str) -> bool:
    """Whether LiteLLM already prices this key *as a ChatGPT model*.

    Args:
        cost: LiteLLM's `model_cost` mapping.
        key: A prefixed id or a bare model name.

    Returns:
        True only when the entry exists and names this provider. A bare name
        matching OpenAI's own model is not this provider's entry.
    """
    existing = cost.get(key)
    return isinstance(existing, dict) and existing.get("litellm_provider") == PROVIDER


def quieten_usage_warning() -> None:
    """Stop one LiteLLM papercut from printing on every single turn.

    The `chatgpt/` provider runs through `/v1/responses`, so LiteLLM serialises
    the reply's `usage` as a `ResponseAPIUsage`, which wants `input_tokens` and
    `output_tokens`. What comes back carries the chat-completions shape,
    `prompt_tokens` and `completion_tokens`, so pydantic warns that the value
    "may not be as expected" - once per model call, several times per turn::

        UserWarning: Pydantic serializer warnings:
          PydanticSerializationUnexpectedValue(Expected `ResponseAPIUsage` ...)

    **The numbers are not wrong.** Verified against a real turn on this
    provider: the usage frame reported input 23761, output 5, total 23766, with
    no cost, which is correct for a plan. Nothing downstream reads the
    serialised object; the token counts are taken from the fields that are
    present.

    So it is noise, and noise on every turn is worse than it sounds: a warning
    nobody can act on is a warning everybody learns to scroll past, including
    the next one that matters. The filter is written as narrowly as the warning
    allows - this category, this message - so anything else pydantic has to say
    still gets through.

    Delete this when LiteLLM returns the right shape for this provider. Nothing
    breaks if it is called and the warning no longer exists.
    """
    # `(?s)` is load-bearing. The warnings module compiles this with a bare
    # `re.compile(message)` and matches from the start, and the real message
    # carries a newline before the interesting part:
    #
    #     "Pydantic serializer warnings:\n  PydanticSerializationUnexpected..."
    #
    # Without DOTALL the leading `.*` stops at that newline and the filter
    # silently matches nothing, which is exactly how it was written first: the
    # warning kept printing and a truncated assertion said it had gone.
    warnings.filterwarnings(
        "ignore",
        message=r"(?s).*ResponseAPIUsage.*",
        category=UserWarning,
        module=r"pydantic\.main",
    )


def register(litellm: Any) -> tuple[str, ...]:
    """Add the missing models to LiteLLM's registry, in place.

    Idempotent, and safe to call on every catalogue build and before every run.

    **An entry LiteLLM already has is never touched.** When a future release
    ships these names, its metadata and its prices win, and this module quietly
    stops contributing. Overwriting would replace a priced, maintained entry
    with an unpriced guess.

    Both maps are written because they answer different questions and neither
    derives the other: `model_cost` is what `mode` and the capability
    predicates are read from, and `models_by_provider` is what enumerates a
    provider for the config page.

    Args:
        litellm: The imported LiteLLM module. Passed in rather than imported so
            this module stays importable without it, and so a caller that has
            already paid the multi-second import does not pay it twice.

    Returns:
        The prefixed ids this call added, empty when there was nothing to do.
    """
    added: list[str] = []
    try:
        cost = litellm.model_cost
        by_provider = litellm.models_by_provider
        if not isinstance(cost, dict) or not isinstance(by_provider, dict):
            return ()

        known = by_provider.get(PROVIDER)
        listed = list(known) if isinstance(known, (list, tuple, set)) else []

        for name in SUPPLEMENTAL:
            model_id = f"{PROVIDER}/{name}"
            # LiteLLM's own entry wins, but only a *chatgpt* one counts. The
            # bare name is already in the map as OpenAI's API model: eight of
            # these names exist on both paths, which is the whole reason this
            # provider is confusing, and testing for the bare key alone made
            # this function skip every model it exists to add.
            if _has_chatgpt_entry(cost, model_id) or _has_chatgpt_entry(cost, name):
                continue
            cost[model_id] = entry(name)
            if model_id not in listed:
                listed.append(model_id)
            added.append(model_id)

        if added:
            by_provider[PROVIDER] = listed
            logger.info(
                "Registered %d ChatGPT subscription models LiteLLM does not list: %s",
                len(added),
                ", ".join(added),
            )
    except Exception:
        # Advisory, never fatal. A LiteLLM whose registry has a different shape
        # costs the operator these few models, not a working agent.
        logger.exception("Could not register the supplemental ChatGPT models")
        return ()

    return tuple(added)
