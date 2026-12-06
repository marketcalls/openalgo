"""ChatGPT plan turns: LiteLLM's Responses bridge, held to the plan preview's rules.

A plan row ``chatgpt/<slug>`` runs as LiteLLM ``openai/responses/<slug>`` against
:func:`chatgpt_oauth.inference_base` (``https://api.openai.com/v1``) with the
signed-in access token as the bearer. The model reads the token again for every
request, so a turn that outlives its token carries a renewed one.

OpenAI's preview limitations for plan usage
(https://developers.openai.com/siwc/token-sharing-open-source/preview-limitations,
read 4 Dec 2026) refuse parts of what LiteLLM sends, so every request body goes
through :func:`enforce` in :class:`PlanHTTPHandler`, the last step before the
bytes leave:

* ``store`` false and ``stream`` true;
* the system prompt as ``instructions``, never a system-role input item;
* no ``previous_response_id`` and none of the unsupported fields;
* function tools only (custom and namespace tools are allowed too);
* no audio input.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, override

import httpx

from services.agent import chatgpt_oauth
from services.agent.error_messages import plan_error_sentence
from utils.lazy import LazyInit
from utils.logging import get_logger

logger = get_logger(__name__)

MODEL_ID_PREFIX = "openai/responses/"

UNSUPPORTED_FIELDS = frozenset(
    {
        "background",
        "conversation",
        "max_output_tokens",
        "max_tool_calls",
        "metadata",
        "moderation",
        "multi_agent",
        "previous_response_id",
        "prompt",
        "prompt_cache_retention",
        "safety_identifier",
        "service_tier",
        "temperature",
        "top_logprobs",
        "top_p",
        "truncation",
        "user",
    }
)
TOOL_TYPES = frozenset({"function", "custom", "namespace"})
AUDIO_TYPES = frozenset({"input_audio", "audio"})
_TEXT_TYPES = frozenset({"input_text", "text"})

AUDIO_SENTENCE = (
    "A ChatGPT plan cannot take audio. Remove the audio, or choose a model with an API key in "
    "agent settings."
)
STREAM_ONLY_SENTENCE = "A ChatGPT plan answers only streamed turns. Try again from the chat."
_WRONG_ADDRESS = "OpenAlgo stopped a ChatGPT plan request to an unexpected address. Try again."
_UNREADABLE = "OpenAlgo could not prepare this ChatGPT plan request. Try again."


class ChatGptPlanRequestError(ValueError):
    """A plan request OpenAlgo will not send; ``str()`` is the trader's sentence."""


class _Bearer(str):
    """An access token whose repr hides it.

    Security invariant: agno logs its request parameters with ``repr`` at debug
    level, and an exception can carry them, so the token never shows there.
    """

    __slots__ = ()

    def __repr__(self) -> str:
        return "'<ChatGPT access token>'"


def plan_slug(model_id: str) -> str:
    """The model's slug at OpenAI, without the ``chatgpt/`` prefix.

    Args:
        model_id: A plan model id such as ``chatgpt/gpt-5.4``.

    Returns:
        ``gpt-5.4``.
    """
    name = (model_id or "").strip()
    return name.removeprefix(chatgpt_oauth.MODEL_PREFIX)


def plan_model_id(model_id: str) -> str:
    """The id LiteLLM is addressed with for a plan model.

    Args:
        model_id: A plan model id such as ``chatgpt/gpt-5.4``.

    Returns:
        ``openai/responses/gpt-5.4``, which LiteLLM sends to the Responses API.
    """
    return f"{MODEL_ID_PREFIX}{plan_slug(model_id)}"


def _system_text(item: Mapping[str, Any]) -> str:
    content = item.get("content")
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        raise ChatGptPlanRequestError(_UNREADABLE)
    texts = []
    for part in content:
        if (
            not isinstance(part, Mapping)
            or part.get("type") not in _TEXT_TYPES
            or not isinstance(part.get("text"), str)
        ):
            raise ChatGptPlanRequestError(_UNREADABLE)
        texts.append(part["text"])
    return "\n\n".join(texts)


def _is_system(item: Mapping[str, Any]) -> bool:
    return item.get("role") == "system" and item.get("type", "message") == "message"


def _has_audio(item: Mapping[str, Any]) -> bool:
    if item.get("type") in AUDIO_TYPES:
        return True
    content = item.get("content")
    return isinstance(content, list) and any(
        isinstance(part, Mapping) and part.get("type") in AUDIO_TYPES for part in content
    )


def _input_items(raw: Any) -> list[dict[str, Any]]:
    if isinstance(raw, str):
        return [{"type": "message", "role": "user", "content": raw}]
    if not isinstance(raw, list) or not all(isinstance(item, Mapping) for item in raw):
        raise ChatGptPlanRequestError(_UNREADABLE)
    return [dict(item) for item in raw]


def _function_tools(raw: Any) -> list[dict[str, Any]]:
    if not isinstance(raw, list):
        raise ChatGptPlanRequestError(_UNREADABLE)
    kept = []
    for tool in raw:
        if not isinstance(tool, Mapping):
            raise ChatGptPlanRequestError(_UNREADABLE)
        nested = tool.get("function")
        if tool.get("type") == "function" and isinstance(nested, Mapping):
            tool = {"type": "function", **nested}
        if tool.get("type") in TOOL_TYPES:
            kept.append(dict(tool))
        else:
            logger.warning(
                "A ChatGPT plan request dropped a %s tool, which plan usage does not support",
                tool.get("type"),
            )
    return kept


def enforce(body: Mapping[str, Any]) -> dict[str, Any]:
    """Hold one Responses request body to the plan preview's rules.

    Leading system-role items become ``instructions`` (after any already
    there); a later one becomes a developer message. Unsupported fields and
    ``previous_response_id`` are dropped, tools are kept only when they are
    function, custom or namespace tools, and ``store`` and ``stream`` are set.

    Args:
        body: The body LiteLLM built for ``POST /v1/responses``.

    Returns:
        A new body; ``body`` is not changed.

    Raises:
        ChatGptPlanRequestError: The input carries audio, or the body is not a
            Responses request this module understands.
    """
    if not isinstance(body, Mapping):
        raise ChatGptPlanRequestError(_UNREADABLE)
    shaped = {key: value for key, value in body.items() if key not in UNSUPPORTED_FIELDS}

    items = _input_items(shaped.get("input", []))
    if any(_has_audio(item) for item in items):
        raise ChatGptPlanRequestError(AUDIO_SENTENCE)

    existing = shaped.get("instructions")
    if existing is not None and not isinstance(existing, str):
        raise ChatGptPlanRequestError(_UNREADABLE)
    instructions = [existing] if existing else []
    leading = 0
    while leading < len(items) and _is_system(items[leading]):
        instructions.append(_system_text(items[leading]))
        leading += 1
    rest = [{**item, "role": "developer"} if _is_system(item) else item for item in items[leading:]]
    shaped["input"] = rest
    if instructions:
        shaped["instructions"] = "\n\n".join(text for text in instructions if text)

    if "tools" in shaped:
        tools = _function_tools(shaped["tools"])
        if tools:
            shaped["tools"] = tools
        else:
            for key in ("tools", "tool_choice", "parallel_tool_calls"):
                shaped.pop(key, None)

    shaped["store"] = False
    shaped["stream"] = True
    return shaped


def _parsed_body(json_body: Any, data: Any) -> Any:
    if json_body is not None:
        return json_body
    try:
        return json.loads(data)
    except (TypeError, ValueError):
        raise ChatGptPlanRequestError(_UNREADABLE) from None


def _build_handler_class() -> type:
    from litellm.llms.custom_httpx.http_handler import HTTPHandler

    class PlanHTTPHandler(HTTPHandler):
        """LiteLLM's HTTP handler for plan turns: one endpoint, rules enforced."""

        @override
        def post(
            self,
            url: str,
            data: Any = None,
            json: Any = None,
            params: Any = None,
            headers: Any = None,
            stream: bool = False,
            timeout: Any = None,
            files: Any = None,
            content: Any = None,
            logging_obj: Any = None,
        ) -> Any:
            # Security invariant: the plan's bearer goes to the Responses
            # endpoint and nowhere else.
            if (
                url != f"{chatgpt_oauth.inference_base()}/responses"
                or params
                or files
                or content is not None
            ):
                raise ChatGptPlanRequestError(_WRONG_ADDRESS)
            if not stream:
                raise ChatGptPlanRequestError(STREAM_ONLY_SENTENCE)
            body = enforce(_parsed_body(json, data))
            try:
                return super().post(
                    url,
                    json=body,
                    headers=headers,
                    stream=True,
                    timeout=timeout,
                    logging_obj=logging_obj,
                )
            except httpx.HTTPStatusError as exc:
                keep_plan_code(exc)
                raise

    return PlanHTTPHandler


def keep_plan_code(exc: Any) -> None:
    """Copy OpenAI's plan error code into the error's own message, in place.

    LiteLLM 1.112 reports a failed call with the error body's ``message`` alone,
    and only the ``code`` names a plan usage error
    (:func:`services.agent.error_messages.plan_error_sentence`).
    """
    raw = getattr(exc, "text", None)
    if not isinstance(raw, str | bytes):
        return
    try:
        body = json.loads(raw)
    except ValueError:
        return
    error = body.get("error") if isinstance(body, dict) else None
    if not isinstance(error, dict):
        return
    code = error.get("code")
    message = str(error.get("message") or "")
    if not isinstance(code, str) or plan_error_sentence(code) is None or code in message:
        return
    error["message"] = f"{message} ({code})" if message else code
    patched = json.dumps(body)
    exc.text = exc.message = patched.encode() if isinstance(raw, bytes) else patched
    response = getattr(exc, "response", None)
    if isinstance(response, httpx.Response):
        headers = {
            name: value
            for name, value in response.headers.items()
            if name.lower() not in ("content-encoding", "content-length")
        }
        exc.response = httpx.Response(
            response.status_code,
            headers=headers,
            content=patched.encode(),
            request=response.request,
        )


def _build_model_class() -> type:
    from services.agent import litellm_model

    class ChatGptPlanModel(litellm_model.model_class()):  # type: ignore[misc]
        """agno's LiteLLM model for a ChatGPT plan row."""

        @property
        def api_key(self) -> str:
            if not self.__dict__.get("_plan_ready"):
                return _Bearer("chatgpt-plan")
            return _Bearer(chatgpt_oauth.access_token())

        @api_key.setter
        def api_key(self, _value: Any) -> None:
            return None

        def __post_init__(self) -> None:
            super().__post_init__()
            self._plan_ready = True

        def get_request_params(self, tools: Any = None, response_format: Any = None) -> Any:
            params = super().get_request_params(tools=tools, response_format=response_format)
            params["client"] = http_handler()
            return params

        def _format_messages(self, messages: Any, compress_tool_results: bool = False) -> Any:
            if any(getattr(message, "audio", None) for message in messages):
                raise ChatGptPlanRequestError(AUDIO_SENTENCE)
            return super()._format_messages(messages, compress_tool_results)

        # Only the synchronous streaming path goes through PlanHTTPHandler.
        def invoke(self, *_args: Any, **_kwargs: Any) -> Any:
            raise ChatGptPlanRequestError(STREAM_ONLY_SENTENCE)

        def ainvoke(self, *_args: Any, **_kwargs: Any) -> Any:
            raise ChatGptPlanRequestError(STREAM_ONLY_SENTENCE)

        def ainvoke_stream(self, *_args: Any, **_kwargs: Any) -> Any:
            raise ChatGptPlanRequestError(STREAM_ONLY_SENTENCE)

    return ChatGptPlanModel


@dataclass(frozen=True, slots=True)
class _Classes:
    handler: type
    model: type


_classes = LazyInit(
    lambda: _Classes(handler=_build_handler_class(), model=_build_model_class()),
    "chatgpt-plan-classes",
)
_handler = LazyInit(lambda: _classes.get().handler(follow_redirects=False), "chatgpt-plan-http")


def http_handler() -> Any:
    """The one :class:`PlanHTTPHandler` every plan request goes through.

    Returns:
        LiteLLM's ``HTTPHandler`` subclass instance, passed as ``client``.
    """
    return _handler.get()


def build_model(model_id: str, *, name: str, request_params: dict[str, Any] | None = None) -> Any:
    """agno's model for a plan row. Does no network work and reads no token.

    Args:
        model_id: The row's model id, ``chatgpt/<slug>``.
        name: The row's display name.
        request_params: Extra LiteLLM parameters, such as ``reasoning_effort``.

    Returns:
        A ``ChatGptPlanModel``, an ``agno.models.litellm.LiteLLM``.
    """
    return _classes.get().model(
        id=plan_model_id(model_id),
        api_base=chatgpt_oauth.inference_base(),
        name=name,
        temperature=None,
        top_p=None,
        request_params=request_params or None,
    )


def completion_kwargs(model_id: str) -> dict[str, Any]:
    """What ``litellm.completion`` needs for one plan request outside a turn.

    Args:
        model_id: The row's model id, ``chatgpt/<slug>``.

    Returns:
        ``model``, ``api_base``, ``api_key`` and ``client``.

    Raises:
        ChatGptOAuthError: With the trader's sentence when there is no usable
            sign-in.
    """
    return {
        "model": plan_model_id(model_id),
        "api_base": chatgpt_oauth.inference_base(),
        "api_key": _Bearer(chatgpt_oauth.access_token()),
        "client": http_handler(),
    }
