"""The models Command Code's Provider API offers: its live list, enriched.

**The live list is the source.** ``GET https://api.commandcode.ai/provider/v1/models``
needs no key and answers every model the API serves, each with its id, display
name, context length and the endpoints that serve it (docs:
https://commandcode.ai/docs/provider). :func:`live_models` reads it, keeps it
for five minutes, and a list that does not answer is not asked for again for a
minute (``chatgpt_models`` is the shape this copies).

**Capabilities come from LiteLLM where it knows the model.** Context windows,
prices and tool/vision/reasoning support are read from the same registry the
catalogue is built from, by bare model name: most Command Code ids are the
vendors' own names (``claude-sonnet-4-6``, ``gpt-6.2-sol``,
``deepseek/deepseek-v4-flash``), so the priced entry usually exists. A model
LiteLLM has never heard of is offered with unknown capabilities (``None``)
rather than guessed values, and no price is ever invented here.

Nothing here reads or needs the operator's Command Code key: the list is
public, and the key is asked for only when a model is registered.
"""

import json
import re
from dataclasses import dataclass
from typing import Any

import httpx

from services.agent.providers import COMMAND_CODE_BASE_URL
from utils.logging import get_logger
from utils.thread_safe_cache import LockedTTLCache

logger = get_logger(__name__)

PROVIDER = "commandcode_goat"
SOURCE_LIVE = "live"
SOURCE_UNAVAILABLE = "unavailable"
LIVE_TTL_SECONDS = 300
UNAVAILABLE_TTL_SECONDS = 60
HTTP_TIMEOUT_SECONDS = 15.0
MAX_RESPONSE_BYTES = 1_048_576
MAX_MODELS = 500

_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/+\[\]-]{0,127}")
_UNREACHABLE = "Command Code's model list could not be fetched right now."
_UNEXPECTED = "Command Code answered its model list in an unexpected form."

_live: LockedTTLCache = LockedTTLCache(maxsize=4, ttl=LIVE_TTL_SECONDS)
_unavailable: LockedTTLCache = LockedTTLCache(maxsize=4, ttl=UNAVAILABLE_TTL_SECONDS)


class LiveListUnavailable(RuntimeError):
    """The live model list did not answer; ``str()`` is the trader's sentence."""


@dataclass(frozen=True, slots=True)
class CodeModel:
    """One model Command Code's Provider API offers.

    Attributes:
        model_id: The id a row stores, exactly as the API names it
            (``deepseek/deepseek-v4-flash``, ``claude-sonnet-4-6``).
        display_name: The API's name for it, or the id when there is none.
        context_length: The API's context window, or None when it did not say.
        endpoints: The routes that serve it (``/chat/completions``,
            ``/responses``, ``/messages``), in the API's order.
    """

    model_id: str
    display_name: str
    context_length: int | None = None
    endpoints: tuple[str, ...] = ()

    def as_dict(self) -> dict[str, Any]:
        """``{id, display_name, context_length, endpoints}``."""
        return {
            "id": self.model_id,
            "display_name": self.display_name,
            "context_length": self.context_length,
            "endpoints": list(self.endpoints),
        }


@dataclass(frozen=True, slots=True)
class CodeModels:
    """The models to offer, and where they came from.

    Attributes:
        source: :data:`SOURCE_LIVE` or :data:`SOURCE_UNAVAILABLE`.
        models: In the API's order.
        message: Why the list is unavailable, when it is; else empty.
    """

    source: str
    models: tuple[CodeModel, ...]
    message: str = ""


def _text(value: Any, limit: int) -> bool:
    return isinstance(value, str) and 0 < len(value) <= limit and value.isprintable()


def parse_live_models(body: Any) -> list[CodeModel]:
    """The listed models from a ``/v1/models`` answer, in the API's order.

    Args:
        body: The parsed JSON answer: a bare list of model objects, as the
            Provider API sends, or an object carrying one under ``data``.

    Returns:
        The entries with a usable id, without duplicates and at most
        :data:`MAX_MODELS`.

    Raises:
        LiveListUnavailable: When the answer has no model list at all.
    """
    rows = body.get("data") if isinstance(body, dict) else body
    if not isinstance(rows, list):
        raise LiveListUnavailable(_UNEXPECTED)
    seen: set[str] = set()
    models: list[CodeModel] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        slug = row.get("id")
        if not isinstance(slug, str) or not _ID.fullmatch(slug) or slug in seen:
            continue
        name = row.get("name")
        window = row.get("context_length")
        endpoints = row.get("supported_endpoints")
        models.append(
            CodeModel(
                model_id=slug,
                display_name=name if _text(name, 128) else slug,
                context_length=window if isinstance(window, int) and window > 0 else None,
                endpoints=tuple(str(item) for item in endpoints if isinstance(item, str))
                if isinstance(endpoints, list)
                else (),
            )
        )
        seen.add(slug)
        if len(models) >= MAX_MODELS:
            break
    return models


def _fetch() -> Any:
    url = f"{COMMAND_CODE_BASE_URL}/models"
    chunks: list[bytes] = []
    try:
        with (
            httpx.Client(timeout=HTTP_TIMEOUT_SECONDS, follow_redirects=False) as client,
            client.stream(
                "GET", url, headers={"Accept": "application/json", "User-Agent": "OpenAlgo"}
            ) as response,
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
        logger.error("Command Code's model list could not be fetched: %s", type(exc).__name__)
        raise LiveListUnavailable(_UNREACHABLE) from None
    if status != 200:
        logger.warning("Command Code answered the model list with HTTP %s", status)
        raise LiveListUnavailable(_UNREACHABLE)
    try:
        return json.loads(b"".join(chunks).decode("utf-8"))
    except ValueError:
        raise LiveListUnavailable(_UNEXPECTED) from None


def live_models() -> list[CodeModel]:
    """Command Code's models from its Provider API, cached for five minutes.

    A list that did not answer is not asked for again for a minute.

    Returns:
        The listed models, in the API's order.

    Raises:
        LiveListUnavailable: When the list did not answer.
    """
    from services.agent import providers as _providers  # noqa: F401  (keeps the import graph warm)

    cached = _live.get("models")
    if cached is not None:
        return list(cached)
    failed = _unavailable.get("models")
    if failed is not None:
        raise LiveListUnavailable(failed)
    try:
        models = parse_live_models(_fetch())
    except LiveListUnavailable as exc:
        _unavailable["models"] = str(exc)
        raise
    _live["models"] = tuple(models)
    logger.info("Command Code listed %d models", len(models))
    return models


def code_models() -> CodeModels:
    """The models to offer for Command Code: live when it answers, else empty
    with the reason. Never raises."""
    try:
        return CodeModels(SOURCE_LIVE, tuple(live_models()))
    except LiveListUnavailable as exc:
        return CodeModels(SOURCE_UNAVAILABLE, (), str(exc))


def catalog_rows() -> tuple[CodeModels, list[dict[str, Any]]]:
    """Command Code's models as catalogue rows, for the Add a model grid.

    A model LiteLLM prices under its bare name (or with the vendor's own
    prefix, which most carry) carries that entry's context window, prices and
    capabilities; one without carries the Provider API's own context length
    and ``None`` for the rest. The ``id`` stored on registration is the bare
    Command Code id either way, which is what the ``command_code`` kind takes.

    Returns:
        The listing and one ``ModelInfo.as_dict()`` row per model, with a
        ``display_name`` added.
    """
    from services.agent import catalog

    listing = code_models()
    rows: list[dict[str, Any]] = []
    for model in listing.models:
        info = catalog.get_model_meta(model.model_id)
        if info is None:
            rows.append(
                {
                    "id": model.model_id,
                    "provider": PROVIDER,
                    "qualified_id": model.model_id,
                    "catalog_key": None,
                    "mode": "chat",
                    "max_input_tokens": model.context_length,
                    "max_output_tokens": None,
                    "input_price_per_million": None,
                    "output_price_per_million": None,
                    "supports_function_calling": None,
                    "supports_vision": None,
                    "supports_reasoning": None,
                    "in_catalog": False,
                    "is_chat": True,
                    "display_name": model.display_name,
                }
            )
            continue
        rows.append(
            {
                **info.as_dict(),
                "id": model.model_id,
                "provider": PROVIDER,
                "qualified_id": model.model_id,
                "display_name": model.display_name or info.id,
                "max_input_tokens": info.max_input_tokens or model.context_length,
            }
        )
    return listing, rows
