# blueprints/agent.py
"""HTTP surface for the /agent module: the LLM agent's setup, chat and streams.

Everything here is session-authenticated and CSRF-protected. There is no
webhook and no unauthenticated entry point, which is deliberate: this blueprint
can reach a model provider with the operator's key and, once trading is
enabled, the broker.

Five rules the routes hold to, each of them load-bearing rather than stylistic:

* **409, never a silent stream, while nothing is configured.** Every chat route
  checks the setup gate before it opens a response. The React gate is a
  convenience; this is the enforcement.
* **404, never 403, for a conversation that is not yours.** A 403 confirms the
  row exists and lets the id space be walked. Every ``<int:conversation_id>``
  route resolves through the owner-scoped store read first.
* **A secret is never returned, not even masked.** The model list carries a
  presence boolean and a fingerprint. The key input starts empty even when a
  key is stored, and a blank ``api_key`` on a PATCH means "keep the existing
  one" rather than "clear it".
* **A traceback must not carry a key.** Every function a decrypted credential
  passes through logs with ``logger.error`` and no traceback; every other
  handler here uses ``logger.exception`` as CLAUDE.md requires. The vector is
  the exception's own message rather than the frame locals: a stdlib traceback
  never prints a local, but it does print ``str(exc)``, and a provider that
  quotes the key it rejected puts it there unlabelled, where
  ``utils.logging``'s redaction patterns -- which all key off a ``token=`` or
  ``secret:`` style label -- do not match it.
* **Nothing is read from the environment.** Provider, model, credential and
  policy all come from the database through ``services/agent/settings.py``. The
  rate-limit budgets below are module constants for the same reason.

The streaming routes hand off to ``services/agent/stream.py``, which owns the
eventlet crossing: the agent runs on a real OS thread and this greenlet only
drains a real queue. Nothing in this file may block on that thread.
"""

from __future__ import annotations

import functools
import ipaddress
import json
import math
import os
import re
import secrets
import time
import uuid
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from flask import (
    Blueprint,
    Flask,
    Response,
    copy_current_request_context,
    current_app,
    has_request_context,
    jsonify,
    redirect,
    request,
    session,
)
from flask.typing import ResponseReturnValue
from sqlalchemy.exc import SQLAlchemyError
from werkzeug.exceptions import RequestEntityTooLarge

from database import agent_db, agent_engine_tests_db, agent_engines_db
from database.agent_vault import SecretUnreadable, unreadable_sentence
from database.auth_db import get_api_key_for_tradingview
from database.settings_db import get_analyze_mode
from limiter import limiter
from services.agent import (
    approval_levels,
    automation_switches,
    backup_model,
    bot_history,
    bot_setup,
    bots,
    builder,
    catalog,
    chat_app_service,
    chat_app_store,
    chat_bridge,
    chatgpt_models,
    chatgpt_oauth,
    command_code_models,
    chatgpt_plan,
    chatgpt_transfer,
    check_backs,
    compaction,
    data_results,
    data_text,
    follow_ups,
    inbox,
    journal,
    learned_skills,
    live_frames,
    live_status,
    live_turns,
    mcp_app_store,
    media_store,
    memory,
    memory_notice,
    model_catalog,
    prompts,
    providers,
    quick_model,
    report_delivery,
    reports,
    routine_calendar,
    routine_calls,
    routine_limits,
    routine_trading,
    routine_triggers,
    routine_undo,
    routines,
    run_queue,
    spend_cap,
    turn_context,
    usage_ledger,
    watches,
    whatsapp_chat,
)
from services.agent import attachments as agent_attachments
from services.agent import channels as agent_channels
from services.agent import events as agent_events
from services.agent import settings as agent_settings
from services.agent import steering as agent_steering
from services.agent import stream as agent_stream
from services.agent import tools as tools_module
from services.agent import viz_sink as viz_sink_module
from services.agent import voice as agent_voice
from services.agent import web_sources as web_sources_module
from services.agent.commands import asking as command_asking
from services.agent.commands import settings as command_settings
from services.agent.engines import chat as engine_chat
from services.agent.engines import confinement as engine_confinement
from services.agent.engines import discovery as engine_discovery
from services.agent.engines import keys as engine_keys
from services.agent.engines import leftovers as engine_leftovers
from services.agent.engines import retest as engine_retest
from services.agent.engines import run as engine_run
from services.agent.engines import set_up as engine_set_up
from services.agent.engines import standalone as engine_standalone
from services.agent.engines.acp import sessions as engine_sessions
from services.agent.engines.chat import ENGINE_MODEL_REFUSED, ENGINE_PROVIDER_KIND
from services.agent.engines.spec import (
    EngineSpec,
    UnknownEngine,
    current_platform,
    get_spec,
    known_engines,
)
from services.agent.frames import (
    SSE_HEADERS,
    BackupModel,
    Compaction,
    Confirm,
    ErrorKind,
    McpApp,
    Media,
    Notice,
    NoticeLevel,
    Question,
    QuickModel,
    Steered,
    prose_after_step,
    sse,
)
from services.agent.providers import litellm_model_id, pdf_capable, reasoning_capable
from services.agent.safety import audit
from services.agent.skills import offer as skills_offer
from services.agent.skills import switches as skill_switches
from services.agent.skills import uploads as skill_uploads
from services.agent.switches import Switch
from services.agent.tools import ToolContext, mcp_views, snapshot_cards
from services.agent.unattended import ChannelResume, FollowedTurn, TurnStart
from utils import stream_registry
from utils.logging import get_logger
from utils.session import check_session_validity

logger = get_logger(__name__)

agent_bp = Blueprint("agent_bp", __name__, url_prefix="/agent")

# Budgets are constants, not environment variables. This module takes no
# configuration from `.env` at all, and a rate limit read from there would be
# the one exception that makes the rule untrue.
#
# One shared scope across the ordinary routes, so a client cannot draw a fresh
# budget per endpoint by alternating between them.
AGENT_RATE_LIMIT = "240 per minute"

# Tighter, and on their own scopes: a stream holds a connection and bills a
# provider per token, and a credential test makes a real upstream call. Neither
# should be reachable at the browsing rate of a settings page.
AGENT_STREAM_RATE_LIMIT = "30 per minute"
AGENT_TEST_RATE_LIMIT = "12 per minute"

#: Answers streaming at once. Every chat and confirm stream is counted in
#: ``utils.stream_registry`` under :data:`AGENT_STREAM_KIND`, and under the
#: gthread worker, where each one holds a pool thread for the whole turn, a
#: stream over this many is refused with :data:`STREAMS_BUSY_MESSAGE`. Under
#: eventlet and on the development server nothing is refused. A constant, like
#: the budgets above. A turn the server starts on its own is counted under
#: :data:`AGENT_BACKGROUND_KIND` instead and capped by ``run_queue``: it holds
#: no request thread, and it never takes a slot of the trader's chats.
MAX_CONCURRENT_STREAMS = 6
AGENT_STREAM_KIND = "agent_stream"
AGENT_BACKGROUND_KIND = "agent_background"
#: A page following a turn it did not start, after a reload or a return to the chat.
AGENT_FOLLOW_KIND = "agent_follow"
STREAMS_BUSY_MESSAGE = (
    "Several answers are already being written. Wait for one to finish, then send this again."
)

_api_limit = limiter.shared_limit(AGENT_RATE_LIMIT, scope="agent_api")
_stream_limit = limiter.shared_limit(AGENT_STREAM_RATE_LIMIT, scope="agent_stream")
_test_limit = limiter.shared_limit(AGENT_TEST_RATE_LIMIT, scope="agent_test")

CHATGPT_IMPORT_RATE_LIMIT = "10 per minute"
_import_limit = limiter.shared_limit(CHATGPT_IMPORT_RATE_LIMIT, scope="agent_chatgpt_import")

#: Views app.py exempts from CSRF. The ChatGPT sign-in tool runs on the
#: trader's own computer with no OpenAlgo session; the single-use import code
#: is its credential.
CSRF_EXEMPT_VIEWS = ("agent_bp.chatgpt_import", "agent_bp.routine_webhook")

#: Calls to routine webhooks, per caller. The same variable and default the
#: strategy and Flow webhooks read, so one tuned budget covers all three.
WEBHOOK_RATE_LIMIT = os.getenv("WEBHOOK_RATE_LIMIT", "100 per minute")
#: Calls to one routine's address, whoever makes them: each one can start a
#: model turn.
ROUTINE_ADDRESS_RATE_LIMIT = "10 per minute"


def _routine_address_key() -> str:
    """Rate-limit key naming the address, hashed so the limiter never holds a token."""
    token = (request.view_args or {}).get("token") or ""
    return "agent-routine-webhook:" + routine_triggers.digest(str(token))


_webhook_caller_limit = limiter.shared_limit(WEBHOOK_RATE_LIMIT, scope="agent_webhook_caller")
_routine_address_limit = limiter.shared_limit(
    ROUTINE_ADDRESS_RATE_LIMIT, scope="agent_routine_address", key_func=_routine_address_key
)

#: The largest ChatGPT sign-in upload. A credential record is a few kilobytes.
MAX_CHATGPT_IMPORT_BYTES = 65_536

CHATGPT_SIGN_IN_TOOL = Path(__file__).resolve().parents[1] / "scripts" / "chatgpt_sign_in.py"
CHATGPT_SIGN_IN_TOOL_NAME = "chatgpt_sign_in.py"
CHATGPT_IMPORT_CODE_REFUSED = (
    "This import code is wrong, already used or expired. Make a new code in OpenAlgo's agent "
    "settings and enter it in the sign-in tool."
)
CHATGPT_IMPORT_STORED = "ChatGPT is connected. OpenAlgo renews access on its own from now on."

#: The longest prompt one turn may carry. A model's own context window is the
#: real limit; this only stops a single request pinning memory before the run
#: starts.
MAX_MESSAGE_CHARS = 32000

#: The largest request body any route here will read. Attachments arrive as
#: base64 inside the JSON body, which inflates them by about a third, so this is
#: ``attachments.MAX_TOTAL_BYTES`` plus that inflation plus room for the message
#: and the rest of the envelope. Without it a single POST could ask this process
#: to buffer an unbounded string before a single validation runs; Flask sets no
#: ``MAX_CONTENT_LENGTH`` by default and the production worker never restarts.
MAX_REQUEST_BYTES = 12_000_000

#: Sidecar entry recording which files a turn carried. Metadata only, never the
#: bytes: see ``services/agent/attachments.py`` for the size comparison that
#: decided that. The client's hydrator ignores a notice type it does not know,
#: so a stored row renders exactly as it did before this existed.
ATTACHMENTS_NOTICE = "attachments"

#: Seconds a credential test waits on the provider. Long enough for a cold
#: local Ollama to load a model, short enough that an unreachable endpoint is
#: reported rather than left hanging.
TEST_TIMEOUT_SECONDS = 30

#: How much of a provider's failure message is stored and returned. The message
#: is kept verbatim because "invalid API key" and "model not found" need
#: different fixes; the cap only stops a stack-shaped error filling the column.
MAX_TEST_ERROR_CHARS = 2000

NOT_FOUND = "Conversation not found"
REPORT_KEPT = (
    "A routine's report was written into this chat after that message, and reports are "
    "never removed. Reload the chat, then try again from a message after the report."
)
BUILTIN_BOT_PARAM = bots.BUILTIN_REF
#: The agent panel on /charts is the built-in bot, and asks only in its chats.
TRADING_PANEL_BOT = (
    "The agent panel on the Charts page is the OpenAlgo bot. Open this chat on the Agent "
    "page to ask its own bot."
)
NOT_A_PANEL_CHAT = (
    "This chat was opened on the Agent page. Continue it there; the agent panel on the "
    "Charts page continues only the chats opened beside the chart."
)
REQUEST_NOT_FOUND = "Request not found"

#: Sidecar entry the stream route writes on the user's own message so the resume
#: route can rebuild the agent the way the original turn built it. The client's
#: hydrator ignores a notice type it does not recognise, so this renders nothing.
RUN_OPTIONS_NOTICE = "run_options"
_SWITCH_VALUES = frozenset(switch.value for switch in Switch)

#: How many of the operator's earlier messages in a conversation, and how many
#: characters of them, the web tools may take words from. A follow-up such as "get
#: the marketcap of it" names its company only in an earlier message, and without
#: this the search query lost it and the page for it was refused. Small on purpose:
#: it bounds what an old message can contribute, not what the model can read.
MAX_OPERATOR_HISTORY_MESSAGES = 8
MAX_OPERATOR_HISTORY_CHARS = 4000

#: How many ``viz`` charts one stored turn keeps: as many as the turn draws live.
MAX_STORED_VIZ = viz_sink_module.MAX_TURN_CHARTS

#: How many ``render_ui`` views one stored turn keeps, each up to
#: ``openui.MAX_MARKUP_CHARS``.
MAX_STORED_VIEWS = 8

#: How many data tool cards one stored turn keeps, each one capped tool answer.
MAX_STORED_SNAPSHOTS = 8

#: Set in the body of a turn a chat app started: its data tools draw no card,
#: because the app cannot show one.
CHAT_APP_FIELD = "chat_app"

#: How many connector views one stored turn keeps: as many as a turn shows. Each
#: holds the digests of its page and of its call's input and result, kept in the
#: chat's folder.
MAX_STORED_APPS = viz_sink_module.MAX_TURN_APPS

#: How many media items one stored turn keeps across its calls. Each is a short
#: description and a path on this server; the bytes are in the chat's folder.
MAX_STORED_MEDIA = 24

#: Refused outright as a base URL host. The cloud metadata address is the one
#: destination an operator never means to type, and reaching it from this
#: process would hand the instance's own credentials to whatever is on the
#: other end of the "provider". A private or loopback host is deliberately
#: allowed: a local Ollama is the point of that provider kind.
BLOCKED_BASE_URL_HOSTS = frozenset(
    {
        "169.254.169.254",
        "fd00:ec2::254",
        "metadata.google.internal",
        "metadata",
    }
)

#: What a POST or PATCH may set on a model row, beyond the identity fields the
#: store owns. An allowlist rather than a denylist: `is_default`, `last_test_ok`
#: and the rest each have their own transaction in the store, and a
#: mass-assignment here would be a way to reach them.
MODEL_FLAG_FIELDS = (
    "enabled",
    "supports_reasoning",
    "supports_vision",
    "tools_unreliable",
)

#: Where a submitted key is stored. `provider` is the default and is what lets
#: one pasted OpenAI key serve every GPT model the operator adds; `model` writes
#: a per-model override, which covers two accounts with the same provider.
SECRET_SCOPES = ("provider", "model")

RUN_BEING_RESUMED = "This approval is already being answered"
ENGINE_RUN_HAS_NO_APPROVALS = (
    "An engine reply's requests are answered on their own card, through its requests route."
)

#: What a PATCH may change on an engine row. Its engine signs in on its own, so
#: an address or a key would never be used, and its name says which engine runs.
ENGINE_ROW_FIELDS = frozenset({"enabled", "display_name", "default_reasoning_effort"})
ENGINE_ROW_REFUSED = (
    "An engine model can be switched on or off, renamed or given a reasoning effort here. "
    "Its engine signs in on its own, in Agent settings."
)


@agent_bp.errorhandler(bots.BotUnreadable)
def _bot_unreadable(_error_raised: bots.BotUnreadable):
    """Refuse a turn or a bot route whose bot could not be read; never run it as the built-in bot."""
    return _error("Could not read this chat's bot. Try again.", 503)


@agent_bp.errorhandler(429)
def _rate_limited(error):
    """Answer an over-limit caller with JSON rather than the app-wide redirect.

    ``app.py``'s handler returns JSON only for paths under ``/api/`` and
    redirects everything else to the React rate-limited page. These routes live
    under ``/agent/api/``, so without this a throttled ``fetch`` would receive
    200 and an HTML document and the client would parse a page as a payload.
    """
    retry_after = 60
    breached = getattr(error, "limit", None)
    try:
        retry_after = int(breached.limit.get_expiry())
    except (AttributeError, TypeError, ValueError):
        pass

    response = jsonify(
        {
            "status": "error",
            "message": "Rate limit exceeded. Please slow down your requests.",
            "retry_after": retry_after,
        }
    )
    response.status_code = 429
    response.headers["Retry-After"] = str(retry_after)
    return response


# ---------------------------------------------------------------------------
# Envelope and request helpers
# ---------------------------------------------------------------------------


def _current_user() -> str | None:
    """The session username, the way every other session blueprint reads it."""
    return session.get("user")


def _ok(payload: dict | None = None, code: int = 200):
    """A success envelope, matching the other session blueprints."""
    body: dict[str, Any] = {"status": "success"}
    if payload:
        body.update(payload)
    return jsonify(body), code


def _error(message: str, code: int, payload: dict | None = None):
    """An error envelope, matching the other session blueprints."""
    body: dict[str, Any] = {"status": "error", "message": message}
    if payload:
        body.update(payload)
    return jsonify(body), code


def _json_body(*, optional: bool = False):
    """The request body as a dict, or ``(None, error_response)``; with
    ``optional``, an empty body reads as ``{}``.

    The size limit is a fact about these routes, not about the application, so
    it is applied per request rather than as ``MAX_CONTENT_LENGTH``, which would
    change every other blueprint's behaviour.

    It is applied **twice**, and the declared-length check is the one that does
    the work. ``request.max_content_length`` alone was not enough here, measured
    against the running app: CSRF protection looks for a token in
    ``request.form`` before the view runs, which resolves the cached ``stream``
    property while the limit is still unset, so a 13 MB body sailed through to
    be refused later by a per-file cap. Reading ``content_length`` off the header
    does not depend on who touched the stream first. The assignment is kept for
    the case the header does not cover, a chunked body with no declared length.
    """
    declared = request.content_length
    if declared is not None and declared > MAX_REQUEST_BYTES:
        return None, _error(
            f"The request body may be at most {MAX_REQUEST_BYTES // 1_000_000} MB", 413
        )
    request.max_content_length = MAX_REQUEST_BYTES
    try:
        payload = request.get_json(silent=True)
    except RequestEntityTooLarge:
        return None, _error(
            f"The request body may be at most {MAX_REQUEST_BYTES // 1_000_000} MB", 413
        )
    if payload is None and optional and not request.get_data(cache=True):
        return {}, None
    if payload is None:
        return None, _error("A JSON body is required", 400)
    if not isinstance(payload, dict):
        return None, _error("The request body must be a JSON object", 400)
    return payload, None


def _build_error(exc: builder.AgentBuildError):
    """Render a typed build failure with the status and kind it carries."""
    return _error(exc.message, exc.status, {"kind": exc.kind})


def _openalgo_api_key(username: str) -> str | None:
    """The OpenAlgo API key the agent's tools call the service layer with.

    Not the provider key. This is the platform's own key, which the internal
    service layer resolves the user, broker and auth token from, and without it
    no tool can read a quote or a position.

    Args:
        username: The session username.

    Returns:
        The decrypted key, or None when the operator has never generated one.
    """
    try:
        return get_api_key_for_tradingview(username)
    except Exception as exc:
        # logger.error and no traceback, for the same reason as test_model
        # below: the decrypted key passes through this frame, and str(exc) from
        # a decryption or storage failure can quote the material it choked on.
        # utils.logging redacts a labelled "key=..." but not a bare credential.
        logger.error("Could not read the OpenAlgo API key for %s: %s", username, type(exc).__name__)
        return None


def _resolve_conversation(conversation_id: int):
    """``(username, row, error_response)`` for an owner-scoped conversation route.

    A conversation belonging to somebody else is indistinguishable from one that
    does not exist: both answer 404. Returning 403 would confirm the id is real.
    """
    username = _current_user()
    if not username:
        return None, None, _error("Not authenticated", 401)
    row = agent_db.get_conversation(conversation_id, username)
    if row is None:
        return username, None, _error(NOT_FOUND, 404)
    return username, row, None


def _redact_secret(text: str, secret: str | None) -> str:
    """Remove a decrypted key from text that is about to be stored or returned.

    A provider is entitled to echo whatever it likes in an error, and some of
    them quote the credential they rejected. The message is otherwise kept
    verbatim, because replacing it with a generic failure is what makes an
    invalid key and an unknown model look like the same problem.

    Args:
        text: The message to clean.
        secret: The plaintext key used for the call, when there was one.

    Returns:
        The message with any occurrence of the key replaced.
    """
    if not secret or len(secret) < 8:
        return text
    return text.replace(secret, "[redacted]")


def _validate_base_url(raw: Any, provider_kind: str) -> tuple[str | None, str | None]:
    """Check an operator-supplied provider endpoint before it is saved.

    The server makes requests to this address, so it is an SSRF surface even in
    a single-user product: the goal is preventing an accident, not defending
    against the operator, who already has server access.

    Implemented, and only this: the scheme must be ``http`` or ``https``;
    credentials embedded in the URL are refused; the cloud metadata addresses
    are refused; an unparseable URL is refused rather than passed through. A
    private or loopback host is **allowed**, because a local Ollama is the
    entire point of that provider kind.

    Not implemented: the host is not resolved, so a hostname that resolves to a
    metadata address is not caught here. Resolving would put a DNS lookup in the
    save path and would refuse a container hostname that is simply not up yet.

    Args:
        raw: The submitted value, possibly absent or blank.
        provider_kind: The provider kind, which decides whether one is required.

    Returns:
        ``(normalized_url, error)``. The URL is None when none was given and the
        provider does not need one; exactly one of the two is not None
        otherwise.
    """
    url = providers.normalize_base_url(raw if isinstance(raw, str) else None)
    if not url:
        try:
            if providers.requires_base_url(provider_kind):
                spec = providers.provider_spec(provider_kind)
                return None, f"{spec.label} requires a base URL"
        except ValueError as exc:
            return None, str(exc)
        return None, None

    try:
        parts = urlsplit(url)
    except ValueError:
        # Fail closed. An address that cannot be parsed is not a safe address.
        return None, "The base URL could not be parsed"

    if parts.scheme not in ("http", "https"):
        return None, "The base URL must start with http:// or https://"
    if "@" in parts.netloc:
        return None, "The base URL must not carry a username or password"

    try:
        host = parts.hostname
    except ValueError:
        return None, "The base URL could not be parsed"
    if not host:
        return None, "The base URL must name a host"

    if _is_metadata_host(host):
        return None, METADATA_HOST_REFUSAL

    return url, None


METADATA_HOST_REFUSAL = "That address is the cloud metadata endpoint and cannot be used"


def _is_metadata_host(raw_host: str | None) -> bool:
    """Whether a URL's host is one of :data:`BLOCKED_BASE_URL_HOSTS`, however it is written."""
    host = str(raw_host or "").strip().strip("[]").lower().rstrip(".")
    if host in BLOCKED_BASE_URL_HOSTS:
        return True
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return False
    # An IPv4-mapped IPv6 literal is the same address written differently,
    # and `str()` renders it as `::ffff:a9fe:a9fe`, which matches nothing in
    # the set. `http://[::ffff:169.254.169.254]/` reached the metadata
    # endpoint before this line existed.
    mapped = getattr(address, "ipv4_mapped", None)
    if mapped is not None:
        address = mapped
    return str(address) in BLOCKED_BASE_URL_HOSTS


def _secret_scope(body: dict) -> tuple[str, str | None]:
    """Read where a submitted key should be stored.

    Args:
        body: The request body.

    Returns:
        ``(scope, error)``, where scope is ``provider`` or ``model``.
    """
    scope = str(body.get("api_key_scope") or "provider").strip().lower()
    if scope not in SECRET_SCOPES:
        return "provider", f"api_key_scope must be one of: {', '.join(SECRET_SCOPES)}"
    return scope, None


def _model_or_404(model_id: int):
    """``(row, error_response)`` for a route addressing one configured model."""
    row = agent_db.get_model(model_id)
    if row is None:
        return None, _error("Model not found", 404)
    return row, None


def _websearch_spec_or_400(provider: str):
    """``(spec, error_response)`` for a route addressing one web search provider.

    Resolved before anything else happens, so an unknown id is refused at the
    edge and every later line, including every log line, carries a vocabulary
    member rather than whatever was typed into the path.

    Args:
        provider: The path segment naming the provider.

    Returns:
        The resolved spec, or a 400 naming the providers that exist.
    """
    try:
        return agent_settings.websearch_provider_spec(provider), None
    except ValueError as exc:
        return None, _error(str(exc), 400)


# ---------------------------------------------------------------------------
# Status and catalog
# ---------------------------------------------------------------------------


@agent_bp.route("/api/status", methods=["GET"])
@check_session_validity
@_api_limit
def agent_status():
    """The setup gate: whether ``/agent`` has a usable model yet.

    ``configured`` is true for an enabled API-model default whose credential
    test passed, or an enabled engine row whose check passed, which is what
    the chat route accepts. ``default_model_id`` is the model a request that
    names none runs on, null when there is none; ``default_is_engine`` says it
    is an engine row, which a surface engines do not answer on cannot use.
    """
    username = _current_user()
    if not username:
        return _error("Not authenticated", 401)

    default_row = agent_db.get_default_model()
    try:
        trading_enabled = bool(agent_settings.is_trading_enabled(fresh=True))
    except Exception:
        logger.exception("Could not read the agent trading setting")
        trading_enabled = False

    try:
        # Does no network work and starts no device login, so it is safe to read
        # on the gate. It is here rather than behind a second request because a
        # `chatgpt/` model that is registered but not signed in looks configured
        # and is not, and the setup page has to render that on first paint.
        chatgpt_authorised = bool(chatgpt_oauth.is_authorised())
    except Exception:
        # logger.error and no traceback: this reads a credential.
        logger.error("Could not read the ChatGPT subscription authorisation")
        chatgpt_authorised = False

    return _ok(
        {
            "configured": agent_db.is_configured() or _engine_chat_ready(),
            "model_count": len(agent_db.list_models(enabled_only=True)),
            "default_model_id": default_row.id if default_row is not None else None,
            "default_is_engine": default_row is not None and engine_chat.is_engine_row(default_row),
            "trading_enabled": trading_enabled,
            # Two facts the setup screen needs to explain why chat is refused
            # even after a model has been added.
            "agent_available": _agno_available(),
            "has_openalgo_api_key": bool(_openalgo_api_key(username)),
            "chatgpt_authorised": chatgpt_authorised,
        }
    )


def _agno_available() -> bool:
    """Whether the optional agno dependency is installed.

    Reported rather than assumed: the catalogue, the model registry and the
    settings all work without it, and an operator who can see the setup screen
    but not run a turn deserves to be told which of the two is missing.
    """
    try:
        import agno  # noqa: F401
    except Exception:
        return False
    return True


@agent_bp.route("/api/catalog/providers", methods=["GET"])
@check_session_validity
@_api_limit
def catalog_providers():
    """Every chat-capable provider LiteLLM knows about.

    Read from LiteLLM's own in-package data at request time, so bumping the
    package is the entire maintenance story: no catalog table, no generated
    frontend constant, no network call.
    """
    return _ok(
        {
            "available": catalog.is_available(),
            "data": [info.as_dict() for info in catalog.list_providers()],
        }
    )


@agent_bp.route("/api/catalog/models", methods=["GET"])
@check_session_validity
@_api_limit
def catalog_models():
    """One provider's models, enriched with context window, price and tool support.

    ``supports_function_calling`` is load-bearing rather than decoration: this
    agent is entirely tool-driven, so a model without it cannot drive it.
    """
    provider = (request.args.get("provider") or "").strip()
    if not provider:
        return _error("A provider is required", 400)

    chat_only = (request.args.get("chat_only") or "true").strip().lower() != "false"
    info = catalog.get_provider(provider)
    if provider.lower() == chatgpt_oauth.PROVIDER_ID:
        listing, rows = chatgpt_models.catalog_rows()
        return _ok(
            {
                "available": catalog.is_available(),
                "provider": info.as_dict() if info is not None else None,
                "source": listing.source,
                "message": listing.message,
                "data": rows,
            }
        )
    if provider.lower() == catalog.COMMAND_CODE_PROVIDER_ID:
        listing, rows = command_code_models.catalog_rows()
        return _ok(
            {
                "available": catalog.is_available(),
                "provider": info.as_dict() if info is not None else None,
                "source": listing.source,
                "message": listing.message,
                "data": rows,
            }
        )
    models = catalog.list_models(provider, chat_only=chat_only)
    return _ok(
        {
            "available": catalog.is_available(),
            "provider": info.as_dict() if info is not None else None,
            "data": [model.as_dict() for model in models],
        }
    )


# ---------------------------------------------------------------------------
# Model registry
# ---------------------------------------------------------------------------


@agent_bp.route("/api/models", methods=["GET"])
@check_session_validity
@_api_limit
def list_models():
    """Every configured model, with its key described and never shown.

    Each row carries ``has_api_key``, ``api_key_fingerprint`` and
    ``api_key_source`` plus its last test result. No endpoint in this module
    returns a key value, masked or otherwise.
    """
    return _ok({"data": _with_resolved_capabilities(agent_db.list_models())})


@agent_bp.route("/api/model-catalog", methods=["GET"])
@check_session_validity
@_api_limit
def list_model_catalog():
    """Every AI the trader can pick from, each with all its models and the rows already added."""
    return _ok({"data": [ai.as_dict() for ai in model_catalog.connected_ais()]})


@agent_bp.route("/api/model-catalog/pick", methods=["POST"])
@check_session_validity
@_api_limit
def pick_catalog_model():
    """The model row for a model an AI lists, added when it has none yet.

    The body is ``{ai, model}``: an AI key and a model name from
    ``GET /model-catalog``.

    Returns:
        200 ``{data: model row as GET /models lists it}``; 400 for an AI that
        is not connected or a model it does not list; 409 when the row was
        added meanwhile under another pick.
    """
    body, error = _json_body()
    if error:
        return error
    ai, model = body.get("ai"), body.get("model")
    if set(body) != {"ai", "model"} or not isinstance(ai, str) or not isinstance(model, str):
        return _error("Name the AI and the model to pick.", 400)
    try:
        row_id = model_catalog.pick(ai, model)
    except model_catalog.CatalogRefusal as exc:
        return _error(exc.sentence, exc.status)
    return _ok(
        {
            "data": _with_resolved_capabilities(
                agent_db.provider_model_to_dict(agent_db.get_model(row_id))
            )
        }
    )


@agent_bp.route("/api/models", methods=["POST"])
@check_session_validity
@_api_limit
def create_model():
    """Register a model, optionally storing the key it will use.

    The key defaults to the shared ``provider:{kind}`` secret, which is what
    lets an operator paste one OpenAI key and tick five GPT models. It is
    written **before** the row when it is a provider key, so a failed row
    creation cannot leave a model configured with no credential; a per-model
    override needs the row's id and is therefore written after it.

    A new model is never the default. The store promotes it on its first
    passing test, or the operator does it explicitly.
    """
    body, error = _json_body()
    if error:
        return error

    provider_kind = str(body.get("provider_kind") or "").strip()
    if provider_kind == ENGINE_PROVIDER_KIND:
        return _error(ENGINE_MODEL_REFUSED, 400)
    if provider_kind not in agent_db.PROVIDER_KINDS:
        api_kinds = [kind for kind in agent_db.PROVIDER_KINDS if kind != ENGINE_PROVIDER_KIND]
        return _error(f"provider_kind must be one of: {', '.join(api_kinds)}", 400)

    model_name = str(body.get("model_name") or "").strip()
    if not model_name:
        return _error("A model name is required", 400)
    display_name = str(body.get("display_name") or "").strip() or model_name

    base_url, url_error = _validate_base_url(body.get("base_url"), provider_kind)
    if url_error:
        return _error(url_error, 400)

    effort = str(body.get("default_reasoning_effort") or "off").strip().lower()
    if effort not in agent_db.REASONING_EFFORTS:
        return _error(
            f"default_reasoning_effort must be one of: {', '.join(agent_db.REASONING_EFFORTS)}",
            400,
        )

    scope, scope_error = _secret_scope(body)
    if scope_error:
        return _error(scope_error, 400)
    api_key = str(body.get("api_key") or "").strip()

    if api_key and scope == "provider":
        stored, message = agent_db.set_secret(agent_db.provider_secret_name(provider_kind), api_key)
        if not stored:
            return _error(message or "Could not store the API key", 500)

    config = {
        "provider_kind": provider_kind,
        "model_name": model_name,
        "display_name": display_name,
        "base_url": base_url,
        "default_reasoning_effort": effort,
    }
    for field in MODEL_FLAG_FIELDS:
        if field in body:
            config[field] = bool(body[field])

    created, message = agent_db.create_model(config)
    if created is None:
        code = 409 if message and "already registered" in message else 400
        return _error(message or "Could not register the model", code)

    if api_key and scope == "model":
        stored, secret_message = agent_db.set_secret(
            agent_db.model_secret_name(created["id"]), api_key
        )
        if not stored:
            # The row stands. Saying so is better than deleting a model the
            # operator asked for: the key can be set with a PATCH, and without
            # this message they would discover the gap at test time.
            return _error(
                f"{display_name} was registered but its API key could not be stored: "
                f"{secret_message or 'unknown error'}",
                500,
                {"data": created},
            )

    logger.info("Agent model registered: %s (%s)", display_name, provider_kind)
    return _ok(
        {
            "data": _with_resolved_capabilities(
                agent_db.provider_model_to_dict(agent_db.get_model(created["id"]))
            )
        },
        201,
    )


@agent_bp.route("/api/models/<int:model_id>", methods=["PATCH"])
@check_session_validity
@_api_limit
def update_model(model_id: int):
    """Update a registered model, and replace its key only when one is supplied.

    A blank ``api_key`` means "keep the existing one", matching the SMTP
    precedent in ``blueprints/auth.py``: the input starts empty even when a key
    is configured, so a save that treated blank as "clear it" would silently
    unconfigure the provider on every unrelated edit.
    """
    row, error = _model_or_404(model_id)
    if error:
        return error

    body, error = _json_body()
    if error:
        return error

    if engine_chat.is_engine_row(row):
        if set(body) - ENGINE_ROW_FIELDS:
            return _error(ENGINE_ROW_REFUSED, 400)
    elif body.get("provider_kind") == ENGINE_PROVIDER_KIND:
        return _error(ENGINE_MODEL_REFUSED, 400)

    changes: dict[str, Any] = {}
    if "display_name" in body:
        changes["display_name"] = str(body.get("display_name") or "").strip()
    if "base_url" in body:
        base_url, url_error = _validate_base_url(body.get("base_url"), row.provider_kind)
        if url_error:
            return _error(url_error, 400)
        changes["base_url"] = base_url
    if "default_reasoning_effort" in body:
        effort = str(body.get("default_reasoning_effort") or "").strip().lower()
        if effort not in agent_db.REASONING_EFFORTS:
            return _error(
                f"default_reasoning_effort must be one of: {', '.join(agent_db.REASONING_EFFORTS)}",
                400,
            )
        changes["default_reasoning_effort"] = effort
    for field in MODEL_FLAG_FIELDS:
        if field in body:
            changes[field] = bool(body[field])

    # Forwarded rather than dropped so the store's own refusal reaches the
    # operator. Silently ignoring them would answer 200 to a request that
    # changed nothing, which reads as success.
    for guarded in ("is_default", "provider_kind", "model_name"):
        if guarded in body:
            changes[guarded] = body[guarded]

    scope, scope_error = _secret_scope(body)
    if scope_error:
        return _error(scope_error, 400)
    api_key = str(body.get("api_key") or "").strip()

    if not changes and not api_key:
        return _error("Nothing to update", 400)

    if changes:
        updated, message = agent_db.update_model(model_id, changes)
        if updated is None:
            code = 409 if message and "already registered" in message else 400
            return _error(message or "Could not update the model", code)

    if api_key:
        name = (
            agent_db.model_secret_name(model_id)
            if scope == "model"
            else agent_db.provider_secret_name(row.provider_kind)
        )
        stored, message = agent_db.set_secret(name, api_key)
        if not stored:
            return _error(message or "Could not store the API key", 500)

    return _ok(
        {
            "data": _with_resolved_capabilities(
                agent_db.provider_model_to_dict(agent_db.get_model(model_id))
            )
        }
    )


@agent_bp.route("/api/models/<int:model_id>", methods=["DELETE"])
@check_session_validity
@_api_limit
def delete_model(model_id: int):
    """Remove a model, its per-model key override and its default status.

    The store hands the default to another tested, enabled model in the same
    transaction when the deleted one held it.
    """
    removed, message = agent_db.delete_model(model_id)
    if not removed:
        code = 404 if message == "Model not found" else 500
        return _error(message or "Could not delete the model", code)
    logger.info("Agent model %s deleted", model_id)
    return _ok({"message": "Model deleted"})


@agent_bp.route("/api/models/<int:model_id>/test", methods=["POST"])
@check_session_validity
@_test_limit
def test_model(model_id: int):
    """Validate a model's credentials with the cheapest possible real call.

    A completion capped at one token, with retries off. Anything less is not a
    test: only a real request tells an operator whether the key is accepted, the
    model name exists and the endpoint answers.

    On success the result is recorded and the stored error cleared. On failure
    the provider's own message is stored **verbatim**, because "invalid API key"
    and "model not found" need different fixes and a generic failure message
    helps nobody. The only thing removed from it is the key itself, in case the
    provider quoted the credential it rejected.

    **This function's locals hold a decrypted API key**, so its failure paths log
    with ``logger.error`` and ``str(exc)`` rather than ``logger.exception``:
    ``exc_info`` captures local variables, and a traceback raised from this frame
    would write the operator's provider key into ``log/errors.jsonl`` in
    plaintext.

    Returns:
        ``{ok, message, latency_ms}`` alongside the refreshed model row.
    """
    row, error = _model_or_404(model_id)
    if error:
        return error
    if engine_chat.is_engine_row(row):
        return _test_engine_model(row, _current_user())

    provider_kind = row.provider_kind
    try:
        api_key, secret_name = agent_db.resolve_api_key(model_id, provider_kind)
        config_error = providers.validate_provider_config(
            provider_kind, row.model_name, row.base_url, has_key=bool(api_key)
        )
    except SecretUnreadable:
        api_key, secret_name = None, None
        config_error = unreadable_sentence("The API key for this model")
    if config_error:
        agent_db.record_model_test(model_id, False, config_error)
        return _ok(
            {
                "ok": False,
                "message": config_error,
                "latency_ms": 0,
                "data": _with_resolved_capabilities(
                    agent_db.provider_model_to_dict(agent_db.get_model(model_id))
                ),
            }
        )

    try:
        call_kwargs = providers.litellm_kwargs(row, api_key)
    except ValueError as exc:
        message = str(exc)
        agent_db.record_model_test(model_id, False, message)
        return _ok({"ok": False, "message": message, "latency_ms": 0})

    target: dict[str, Any] = {}
    started = time.perf_counter()
    try:
        # Imported here rather than at module scope: importing litellm costs
        # seconds of process start-up, and every other route in this blueprint
        # works without it. Through the loader, so this first import cannot
        # race the catalogue's and deadlock (services/agent/litellm_loader.py).
        from services.agent import litellm_loader

        litellm = litellm_loader.load()

        # Streamed, because streaming is the only way the agent ever runs a
        # model: `stream.py` calls `agent.run(stream=True)` and nothing else.
        # A test that takes a path the product never takes can fail on a defect
        # no operator would ever meet, and can pass over one they would. A
        # ChatGPT plan answers only streamed requests.
        if chatgpt_oauth.is_subscription_model(call_kwargs["id"]):
            target = chatgpt_plan.completion_kwargs(call_kwargs["id"])
        else:
            target = {
                "model": call_kwargs["id"],
                "api_key": call_kwargs.get("api_key"),
                "api_base": call_kwargs.get("api_base"),
            }
            # A kind whose transport needs more than the endpoint (Command
            # Code's session header and bearer form) carries it in the same
            # kwargs the agent turn sends, so the test exercises that path.
            if call_kwargs.get("extra_headers"):
                target["extra_headers"] = call_kwargs["extra_headers"]
            if call_kwargs.get("use_bearer_for_custom_base"):
                target["use_bearer_for_custom_base"] = True
        stream = litellm.completion(
            messages=[{"role": "user", "content": "ping"}],
            max_tokens=1,
            timeout=TEST_TIMEOUT_SECONDS,
            num_retries=0,
            stream=True,
            **target,
        )
        # Draining is the test. An iterator left unread would report success
        # on a credential the provider goes on to reject, which is the one
        # thing this route exists to catch.
        for _ in stream:
            pass
    except Exception as exc:
        latency_ms = int((time.perf_counter() - started) * 1000)
        message = _redact_secret(str(exc), api_key)
        message = _redact_secret(message, target.get("api_key"))[:MAX_TEST_ERROR_CHARS]
        # logger.error, not logger.exception: this frame's locals hold the
        # decrypted provider key and exc_info would write it to errors.jsonl.
        logger.error(
            "Agent model %s failed its credential test: %s",
            agent_db.shown_name(row),
            message,
        )
        agent_db.record_model_test(model_id, False, message)
        return _ok(
            {
                "ok": False,
                "message": message,
                "latency_ms": latency_ms,
                "data": _with_resolved_capabilities(
                    agent_db.provider_model_to_dict(agent_db.get_model(model_id))
                ),
            }
        )
    finally:
        # The plaintext lives no longer than the call it was needed for.
        api_key = None
        call_kwargs = None
        target = None

    latency_ms = int((time.perf_counter() - started) * 1000)
    agent_db.record_model_test(model_id, True, None)
    if secret_name:
        agent_db.mark_secret_used(secret_name)
    logger.info(
        "Agent model %s passed its credential test in %sms", agent_db.shown_name(row), latency_ms
    )

    return _ok(
        {
            "ok": True,
            "message": "The provider accepted the request",
            "latency_ms": latency_ms,
            "data": _with_resolved_capabilities(
                agent_db.provider_model_to_dict(agent_db.get_model(model_id))
            ),
        }
    )


def _test_engine_model(row: agent_db.AgProviderModel, username: str | None) -> tuple[Response, int]:
    """The test of an engine row: its engine's safety Test, then whether the row can answer.

    A Test of the same engine already running answers 409, and full engine
    slots 429; any other refusal is recorded as the row's failed test.
    """
    api_key = _openalgo_api_key(username) if username else None
    if not api_key:
        return _no_api_key()
    target = engine_chat.parse_model_name(str(row.model_name or ""))
    try:
        ok, message = engine_chat.test_engine_model(
            row,
            api_key=api_key,
            sign_in_command=_engine_sign_in_command(target.engine_kind) if target else None,
        )
    except engine_chat.EngineRefusal as exc:
        if exc.status in (409, 429):
            return _engine_refusal(exc)
        agent_db.record_model_test(row.id, False, exc.sentence)
        ok, message = False, exc.sentence
    except Exception:
        logger.exception("Could not test engine model %s", row.id)
        return _error("OpenAlgo could not check this engine model. Try again.", 500)
    return _ok(
        {
            "ok": ok,
            "message": message,
            "latency_ms": 0,
            "data": _with_resolved_capabilities(
                agent_db.provider_model_to_dict(agent_db.get_model(row.id))
            ),
        }
    )


@agent_bp.route("/api/models/<int:model_id>/default", methods=["POST"])
@check_session_validity
@_api_limit
def set_default_model(model_id: int):
    """Make one model the default.

    Refused for an untested model. A model may be saved untested; it may not be
    the thing an unqualified request resolves to, because a failure there
    surfaces mid-stream instead of at setup. An enabled engine row's check runs
    again first and is recorded, so an engine is made the default only while
    the program installed now is the one that passed its safety Test.
    """
    row, error = _model_or_404(model_id)
    if error:
        return error
    if row.enabled and engine_chat.is_engine_row(row):
        try:
            ready, sentence = engine_chat.check_engine_model(row)
        except Exception:
            logger.exception("Could not check engine model %s before making it the default", row.id)
            return _error("Could not set the default model", 500)
        if not ready:
            return _error(sentence, 409)
    ok, message = agent_db.set_default_model(model_id)
    if not ok:
        code = 404 if message == "Model not found" else 409
        return _error(message or "Could not set the default model", code)
    return _ok(
        {
            "data": _with_resolved_capabilities(
                agent_db.provider_model_to_dict(agent_db.get_model(model_id))
            )
        }
    )


# ---------------------------------------------------------------------------
# Settings
# ---------------------------------------------------------------------------


def _json_safe_settings(values: dict[str, Any]) -> dict[str, Any]:
    """Render typed setting values the way ``settings.get_all`` renders them.

    The defaults come back in their parsed form, which carries a ``frozenset``
    for every list-valued limit and a ``Decimal`` for every money and percentage
    one. Neither is JSON serialisable, and the two halves of the settings
    response have to agree on a shape or the screen compares a list against a
    set and shows every field as changed.

    Args:
        values: The typed values, as ``settings.get_setting_defaults`` returns
            them.

    Returns:
        The same mapping with sets sorted into lists and decimals as strings.
    """
    payload: dict[str, Any] = {}
    for key, value in values.items():
        if isinstance(value, frozenset | set):
            payload[key] = sorted(value)
        elif isinstance(value, Decimal):
            payload[key] = str(value)
        else:
            payload[key] = value
    return payload


@agent_bp.route("/api/settings", methods=["GET"])
@check_session_validity
@_api_limit
def get_settings():
    """Every agent setting, with the shipped defaults alongside.

    The defaults travel with the payload so the settings screen can show what a
    field reverts to without a second endpoint or a duplicated table.
    """
    try:
        return _ok(
            {
                "data": agent_settings.get_all(fresh=True),
                "defaults": _json_safe_settings(agent_settings.get_setting_defaults()),
            }
        )
    except Exception:
        logger.exception("Could not read the agent settings")
        return _error("Could not read the agent settings", 500)


@agent_bp.route("/api/usage", methods=["GET"])
@check_session_validity
@_api_limit
def get_usage():
    """This IST month's agent usage: the money metered models cost, and every billing kind's tokens."""
    month = usage_ledger.this_month()
    if month is None:
        return _error("Could not read the agent usage", 500)
    return _ok({"data": month.to_dict()})


def _backup_choice_refusal(chosen: Any) -> str | None:
    """Why ``chosen`` cannot be the backup model, or None. 0, or no value, is off."""
    if chosen is None or chosen == 0 or isinstance(chosen, bool) or not isinstance(chosen, int):
        return None
    row = agent_db.get_model(chosen)
    if row is None or not row.enabled:
        return "That model is not in your models, or is switched off."
    if engine_chat.is_engine_row(row):
        return "An engine cannot be the backup: choose an API model or a ChatGPT plan model."
    return None


@agent_bp.route("/api/settings", methods=["PUT"])
@check_session_validity
@_api_limit
def put_settings():
    """Persist a partial settings update.

    Every value is parsed and validated before anything is written, so a request
    carrying one bad field changes nothing at all. An unknown key is rejected
    rather than ignored: a typo that silently does nothing is indistinguishable
    from a limit that was never applied.
    """
    body, error = _json_body()
    if error:
        return error
    if not body:
        return _error("Nothing to update", 400)
    refusal = _backup_choice_refusal(body.get(agent_settings.KEY_BACKUP_MODEL_ID))
    if refusal:
        return _error(refusal, 400)

    try:
        return _ok({"data": agent_settings.update(body)})
    except ValueError as exc:
        return _error(str(exc), 400)
    except Exception:
        logger.exception("Could not write the agent settings")
        return _error("Could not save the agent settings", 500)


# ---------------------------------------------------------------------------
# Web search
#
# Separate from `/api/settings` on purpose. A credential must not travel in the
# same payload as a display setting: the settings PUT accepts a partial body and
# echoes it back, and a key added to that shape would be one careless `data`
# render away from the screen. These routes follow the model registry instead,
# which is the pattern for the same problem: a boolean and a fingerprint on the
# way out, a write-only key on the way in, and a separate explicit test.
# ---------------------------------------------------------------------------


@agent_bp.route("/api/websearch", methods=["GET"])
@check_session_validity
@_api_limit
def get_websearch():
    """The web search configuration, with every key described and none shown.

    Carries the selected provider, the tunables, today's usage against the daily
    cap, and one entry per selectable provider saying whether it needs a key,
    whether one is stored and what its fingerprint is. The shipped defaults
    travel alongside, as they do on ``/api/settings``.
    """
    try:
        return _ok(
            {
                "data": agent_settings.get_websearch_config(),
                "defaults": agent_settings.get_websearch_defaults(),
            }
        )
    except Exception:
        logger.exception("Could not read the web search configuration")
        return _error("Could not read the web search configuration", 500)


@agent_bp.route("/api/websearch", methods=["PUT"])
@check_session_validity
@_api_limit
def put_websearch():
    """Select the provider, and set the tunables around it.

    Every value is validated before anything is written, so a request carrying
    one bad field changes nothing. An unknown key is rejected rather than
    ignored, and so is an unknown provider: writing one would leave the tool
    module quietly falling back to DuckDuckGo while the screen claimed
    otherwise.

    This route never accepts a key. Keys have their own route below.
    """
    body, error = _json_body()
    if error:
        return error
    if not body:
        return _error("Nothing to update", 400)

    try:
        return _ok({"data": agent_settings.update_websearch(body)})
    except ValueError as exc:
        return _error(str(exc), 400)
    except Exception:
        logger.exception("Could not write the web search configuration")
        return _error("Could not save the web search configuration", 500)


@agent_bp.route("/api/websearch/providers/<provider>/key", methods=["PUT"])
@check_session_validity
@_api_limit
def put_websearch_key(provider: str):
    """Store one provider's key.

    Refused for DuckDuckGo, which takes no key. The value is encrypted with the
    platform's existing Fernet and the store compares the **decrypted
    plaintext** before it writes, so re-saving an unchanged key touches no row.
    That comparison is not an optimisation: Fernet is non-deterministic, a
    ciphertext comparison never matches, and rewriting the row on every save is
    how real "database is locked" failures were produced elsewhere here.

    Blank is refused rather than read as "clear it", because this route takes
    only a key. Clearing one is the DELETE below, which says so.

    Returns:
        The refreshed configuration. The key is not in it.
    """
    spec, error = _websearch_spec_or_400(provider)
    if error:
        return error

    body, error = _json_body()
    if error:
        return error

    api_key = body.get("api_key")
    try:
        data = agent_settings.set_websearch_key(spec.id, api_key)
    except ValueError as exc:
        return _error(str(exc), 400)
    except Exception:
        # logger.error and no traceback: the submitted key is a local in this
        # frame, and str(exc) from a storage or encryption failure can quote the
        # material it choked on, where utils.logging's redaction patterns -- all
        # of which key off a "token=" or "secret:" style label -- do not match it.
        logger.error("Could not store the %s web search key", spec.id)
        return _error(f"Could not store the {spec.label} key", 500)
    finally:
        # The plaintext lives no longer than the call it was needed for.
        api_key = None

    logger.info("Web search key stored for %s", spec.id)
    return _ok({"data": data, "message": f"{spec.label} key stored"})


@agent_bp.route("/api/websearch/providers/<provider>/key", methods=["DELETE"])
@check_session_validity
@_api_limit
def delete_websearch_key(provider: str):
    """Remove one provider's key.

    Idempotent: clearing a key that is not there succeeds, because the operator
    asked for that provider to hold no key and it holds none. A paid provider
    left selected with no key degrades to DuckDuckGo and says so in the tool
    result rather than failing silently.
    """
    spec, error = _websearch_spec_or_400(provider)
    if error:
        return error

    try:
        data = agent_settings.clear_websearch_key(spec.id)
    except ValueError as exc:
        return _error(str(exc), 400)
    except Exception:
        logger.exception("Could not clear the %s web search key", spec.id)
        return _error(f"Could not clear the {spec.label} key", 500)

    return _ok({"data": data, "message": f"{spec.label} key cleared"})


@agent_bp.route("/api/websearch/providers/<provider>/test", methods=["POST"])
@check_session_validity
@_test_limit
def test_websearch_provider(provider: str):
    """Validate one web search provider with a single real query.

    The same shape as ``/api/models/<id>/test`` and the same rule: a real call,
    or it is not a test. The query runs through the very functions the two tools
    dispatch to, which is why Perplexity is exercised on the research path and
    not the link path. Perplexity answers questions and returns no links, so
    testing it as a link provider would report a working key as broken.

    An ``api_key`` in the body is used in place of the stored one, so a key the
    operator has just typed can be tested before it is saved. It is never
    logged, never stored by this route, and never returned.

    **This function's locals hold a provider key**, so its failure paths log with
    ``logger.error`` and no traceback, exactly as ``test_model`` does.

    Returns:
        ``{ok, provider, message, latency_ms, result_count}`` alongside the
        refreshed configuration, since a passing test updates the key's last
        use.
    """
    spec, error = _websearch_spec_or_400(provider)
    if error:
        return error

    # A body is optional here: testing the stored key is the common case, and
    # requiring an empty object for it would be noise.
    body = request.get_json(silent=True)
    if body is not None and not isinstance(body, dict):
        return _error("The request body must be a JSON object", 400)

    api_key = (body or {}).get("api_key")
    if api_key is not None and not isinstance(api_key, str):
        return _error("api_key must be a string", 400)

    try:
        probe = agent_settings.probe_websearch_provider(spec.id, api_key)
        # Belt and braces. The probe builds its message from provider labels,
        # HTTP statuses and exception class names rather than response bodies,
        # but a message that ever did quote the key must not become a log line.
        message = _redact_secret(probe.message, api_key)[:MAX_TEST_ERROR_CHARS]
    except ValueError as exc:
        return _error(str(exc), 400)
    except Exception:
        logger.error("The %s web search test could not be run", spec.id)
        return _error("Could not run the web search test", 500)
    finally:
        api_key = None

    if probe.ok:
        logger.info("Web search provider %s passed its test in %sms", spec.id, probe.latency_ms)
    else:
        logger.error("Web search provider %s failed its test: %s", spec.id, message)

    return _ok(
        {
            "ok": probe.ok,
            "provider": spec.id,
            "message": message,
            "latency_ms": probe.latency_ms,
            "result_count": probe.result_count,
            "data": agent_settings.get_websearch_config(),
        }
    )


# ---------------------------------------------------------------------------
# MCP connectors
#
# The global switch is the `mcp_enabled` row and travels through
# `/api/settings` like the trading switch. Security invariant: no answer from
# these routes carries a header value, only its name, whether one is saved and
# its fingerprint.
# ---------------------------------------------------------------------------

MCP_MODULE_SLUG = re.compile(r"\A[a-z][a-z0-9]{1,23}\Z")
MCP_KEY = re.compile(r"\A[a-z][a-z0-9_]{1,31}\Z")

#: A module logo is part of the release, so it may be cached for a day.
MCP_LOGO_CACHE_SECONDS = 86400


def _mcp_refused(exc: Exception):
    """A refused connector change, with the store's sentence and status."""
    return _error(str(exc), int(getattr(exc, "status", 400) or 400))


def _mcp_url_refusal(raw: Any) -> str | None:
    """The metadata-host refusal for a connector address, else None."""
    if not isinstance(raw, str) or not raw.strip():
        return None
    try:
        host = urlsplit(raw.strip()).hostname
    except ValueError:
        return None
    return METADATA_HOST_REFUSAL if _is_metadata_host(host) else None


@agent_bp.route("/api/mcp", methods=["GET"])
@check_session_validity
@_api_limit
def get_mcp_servers():
    """Every connector and whether the global switch is on. No server is contacted.

    Returns:
        ``{enabled, servers: [McpConnector], max_custom}``.
    """
    from services.agent.mcp import manage

    try:
        enabled = agent_settings.is_mcp_enabled(fresh=True)
        listing = manage.listing()
    except Exception:
        logger.exception("Could not list the MCP connectors")
        return _error("OpenAlgo could not list the connectors. Try again in a moment.", 500)
    return _ok({"enabled": enabled, **listing})


@agent_bp.route("/api/mcp/servers", methods=["POST"])
@check_session_validity
@_api_limit
def create_mcp_server():
    """Add a custom connector.

    With ``auth_method`` it is tested with exactly those settings first and
    saved switched on only when it answered (``oauth`` only with
    ``sign_in_later``; otherwise through ``/api/mcp/sign-ins``). Without it,
    it is saved off and untested.

    Returns:
        201 ``{data: McpConnector}``; 422 with the reason when the server did
        not answer, and nothing saved.
    """
    from services.agent.mcp import manage, oauth

    body, error = _json_body()
    if error is not None:
        return error
    refusal = _mcp_url_refusal(body.get("url"))
    if refusal is not None:
        return _error(refusal, 400)
    try:
        data = manage.add(body) if "auth_method" in body else manage.create(body)
    except manage.StoreError as exc:
        return _mcp_refused(exc)
    except oauth.SignInError as exc:
        return _sign_in_refused(exc)
    except Exception:
        logger.exception("Could not add an MCP connector")
        return _error("OpenAlgo could not save the connector. Try again.", 500)
    return _ok({"data": data}, 201)


@agent_bp.route("/api/mcp/servers/<key>", methods=["PUT"])
@check_session_validity
@_api_limit
def update_mcp_server(key: str):
    """Edit a custom connector. It is switched off and has to pass a test again.

    Returns:
        ``{data: McpConnector}``; 409 for a builtin or module connector.
    """
    from services.agent.mcp import manage

    body, error = _json_body()
    if error is not None:
        return error
    refusal = _mcp_url_refusal(body.get("url"))
    if refusal is not None:
        return _error(refusal, 400)
    try:
        data = manage.update(key, body)
    except manage.StoreError as exc:
        return _mcp_refused(exc)
    except Exception:
        logger.exception("Could not edit MCP connector %s", key)
        return _error("OpenAlgo could not save the connector. Try again.", 500)
    return _ok({"data": data})


@agent_bp.route("/api/mcp/servers/<key>", methods=["PATCH"])
@check_session_validity
@_api_limit
def patch_mcp_server(key: str):
    """Switch a connector, set a custom connector's trusted tools, or save a module's key.

    Switching a custom connector on is refused without a current passing test;
    switching a module connector on, or saving its key, runs the test first.

    Returns:
        ``{data: McpConnector}``.
    """
    from services.agent.mcp import manage

    body, error = _json_body()
    if error is not None:
        return error
    try:
        data = manage.patch(key, body)
    except manage.StoreError as exc:
        return _mcp_refused(exc)
    except Exception:
        logger.exception("Could not change MCP connector %s", key)
        return _error("OpenAlgo could not change the connector. Try again.", 500)
    return _ok({"data": data})


@agent_bp.route("/api/mcp/servers/<key>", methods=["DELETE"])
@check_session_validity
@_api_limit
def delete_mcp_server(key: str):
    """Delete a custom connector and every secret saved for it.

    Returns:
        ``{}``; 409 for a builtin or module connector.
    """
    from services.agent.mcp import manage

    try:
        manage.delete(key)
    except manage.StoreError as exc:
        return _mcp_refused(exc)
    except Exception:
        logger.exception("Could not delete MCP connector %s", key)
        return _error("OpenAlgo could not delete the connector. Try again.", 500)
    return _ok()


@agent_bp.route("/api/mcp/test", methods=["POST"])
@check_session_validity
@_test_limit
def test_mcp_servers():
    """Test one connector, or every enabled one, and record each result on its row.

    A server that fails is a 200 carrying ``ok: false`` and a sentence for the
    trader, not an HTTP error, as for the model and web search tests.

    Returns:
        ``{results: [McpConnectorCheck]}``.
    """
    from services.agent.mcp import manage

    body = request.get_json(silent=True)
    if body is not None and not isinstance(body, dict):
        return _error("The request body must be a JSON object", 400)
    server = (body or {}).get("server")
    if server is not None and not isinstance(server, str):
        return _error("Unknown connector", 400)
    try:
        results = manage.test(server or None)
    except manage.StoreError as exc:
        return _mcp_refused(exc)
    except Exception:
        logger.exception("The MCP connection test could not be run")
        return _error("OpenAlgo could not run the test. Try again.", 500)
    return _ok({"results": results})


#: The Flask session key of this browser's MCP sign-in owner token. A sign-in
#: and its callback belong to the session that started it.
MCP_SIGN_IN_OWNER = "mcp_sign_in_owner"


def _mcp_sign_in_owner(*, create: bool = False) -> str | None:
    owner = session.get(MCP_SIGN_IN_OWNER)
    if isinstance(owner, str) and owner:
        return owner
    if not create:
        return None
    owner = secrets.token_urlsafe(32)
    session[MCP_SIGN_IN_OWNER] = owner
    return owner


def _browser_origin() -> str | None:
    """The ``Origin`` the browser sent, when it names the host this request reached."""
    origin = request.headers.get("Origin")
    if not origin:
        return None
    try:
        netloc = urlsplit(origin).netloc
    except ValueError:
        return None
    return origin if netloc and netloc.lower() == (request.host or "").lower() else None


def _sign_in_refused(exc: Exception) -> ResponseReturnValue:
    return _error(str(exc), int(getattr(exc, "status", 409) or 409))


@agent_bp.route("/api/mcp/servers/<key>/sign-in", methods=["POST"])
@check_session_validity
@_test_limit
def start_mcp_sign_in(key: str) -> ResponseReturnValue:
    """Start an OAuth sign-in for a custom connector.

    Returns:
        ``{data: McpSignInStatus}``, whose ``authorization_url`` the page opens.
    """
    from services.agent.mcp import manage, oauth

    owner = _mcp_sign_in_owner(create=True) or ""
    try:
        data = manage.start_sign_in(key, owner=owner, browser_origin=_browser_origin())
    except manage.StoreError as exc:
        return _mcp_refused(exc)
    except oauth.SignInError as exc:
        return _sign_in_refused(exc)
    except Exception:
        logger.exception("Could not start the sign-in of MCP connector %s", key)
        return _error("OpenAlgo could not start the sign-in. Try again.", 500)
    return _ok({"data": data})


@agent_bp.route("/api/mcp/servers/<key>/sign-in/<flow_id>", methods=["GET", "DELETE"])
@check_session_validity
@_api_limit
def mcp_sign_in_flow(key: str, flow_id: str) -> ResponseReturnValue:
    """A sign-in's status (GET), or cancel it (DELETE). Only for the session that started it.

    Returns:
        ``{data: McpSignInStatus}``; 404 when this session has no such sign-in.
    """
    from services.agent.mcp import manage, oauth

    owner = _mcp_sign_in_owner() or ""
    try:
        if request.method == "DELETE":
            data = manage.cancel_sign_in(key, flow_id, owner)
        else:
            data = manage.sign_in_status(key, flow_id, owner)
    except oauth.SignInError as exc:
        return _sign_in_refused(exc)
    return _ok({"data": data})


@agent_bp.route("/api/mcp/probe", methods=["POST"])
@check_session_validity
@_test_limit
def probe_mcp_server() -> ResponseReturnValue:
    """What an address offers, before anything is saved: ``{url}`` in.

    Returns:
        ``{data: {url, host, detected, registration,
        client_id_metadata_document, client_credentials, client_document_ready,
        name, server_info}}``; 422 when it did not answer as an MCP server.
    """
    from services.agent.mcp import manage

    body, error = _json_body()
    if error is not None:
        return error
    refusal = _mcp_url_refusal(body.get("url"))
    if refusal is not None:
        return _error(refusal, 400)
    try:
        data = manage.probe(body.get("url"))
    except manage.StoreError as exc:
        return _mcp_refused(exc)
    except Exception:
        logger.exception("Could not look at a new MCP connector's address")
        return _error("OpenAlgo could not reach that address. Try again.", 500)
    return _ok({"data": data})


@agent_bp.route("/api/mcp/sign-ins", methods=["POST"])
@check_session_validity
@_test_limit
def start_new_mcp_sign_in() -> ResponseReturnValue:
    """Sign a new OAuth connector in before it is saved. The body is the connector to add.

    Returns:
        ``{data: {key, sign_in: McpSignInStatus}}``. Its status is read at
        ``/api/mcp/servers/<key>/sign-in/<flow_id>``.
    """
    from services.agent.mcp import manage, oauth

    body, error = _json_body()
    if error is not None:
        return error
    refusal = _mcp_url_refusal(body.get("url"))
    if refusal is not None:
        return _error(refusal, 400)
    owner = _mcp_sign_in_owner(create=True) or ""
    try:
        data = manage.start_new_sign_in(body, owner=owner, browser_origin=_browser_origin())
    except manage.StoreError as exc:
        return _mcp_refused(exc)
    except oauth.SignInError as exc:
        return _sign_in_refused(exc)
    except Exception:
        logger.exception("Could not start the sign-in of a new MCP connector")
        return _error("OpenAlgo could not start the sign-in. Try again.", 500)
    return _ok({"data": data})


@agent_bp.route("/api/mcp/sign-ins/<flow_id>", methods=["POST", "DELETE"])
@check_session_validity
@_test_limit
def finish_new_mcp_sign_in(flow_id: str) -> ResponseReturnValue:
    """Save a new connector once its sign-in finished and it answered (POST), or cancel (DELETE).

    Returns:
        201 ``{data: McpConnector}`` when saved; ``{}`` when cancelled; 404
        when this browser has no such sign-in; 422 with nothing saved when
        the server did not answer.
    """
    from services.agent.mcp import manage

    owner = _mcp_sign_in_owner() or ""
    try:
        if request.method == "DELETE":
            manage.cancel_new_sign_in(flow_id, owner=owner)
            return _ok({})
        data = manage.finish_new_sign_in(flow_id, owner=owner)
    except manage.StoreError as exc:
        return _mcp_refused(exc)
    except Exception:
        logger.exception("Could not save a new MCP connector after its sign-in")
        return _error("OpenAlgo could not save the connector. Try again.", 500)
    return _ok({"data": data}, 201)


@agent_bp.route("/api/mcp/servers/<key>/auth", methods=["PUT"])
@check_session_validity
@_test_limit
def change_mcp_sign_in_method(key: str) -> ResponseReturnValue:
    """Switch how a custom connector signs in, once the new way works.

    The body is ``{auth_method, headers?, client?}``.

    Returns:
        ``{data: McpConnector}``; 422 with the reason, and nothing changed,
        when the server did not answer the new way.
    """
    from services.agent.mcp import manage, oauth

    body, error = _json_body()
    if error is not None:
        return error
    try:
        data = manage.change_auth(key, body)
    except manage.StoreError as exc:
        return _mcp_refused(exc)
    except oauth.SignInError as exc:
        return _sign_in_refused(exc)
    except Exception:
        logger.exception("Could not change how MCP connector %s signs in", key)
        return _error("OpenAlgo could not change the sign-in method. Try again.", 500)
    return _ok({"data": data})


@agent_bp.route("/api/mcp/servers/<key>/sign-out", methods=["POST"])
@check_session_validity
@_test_limit
def mcp_sign_out(key: str) -> ResponseReturnValue:
    """Forget a custom connector's OAuth tokens, revoking them where its server offers that.

    Returns:
        ``{data: McpConnector}``.
    """
    from services.agent.mcp import manage

    try:
        data = manage.sign_out(key)
    except manage.StoreError as exc:
        return _mcp_refused(exc)
    except Exception:
        logger.exception("Could not sign MCP connector %s out", key)
        return _error("OpenAlgo could not sign out just now. Try again.", 500)
    return _ok({"data": data})


def _sign_in_page(
    body: str, status: int, *, html: bool = True, referrer: str = "no-referrer"
) -> Response:
    response = Response(body, status=status, mimetype="text/html" if html else "text/plain")
    response.headers["Cache-Control"] = "no-store"
    response.headers["Referrer-Policy"] = referrer
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    return response


@agent_bp.route("/mcp/oauth/client.json", methods=["GET"])
@_api_limit
def mcp_client_document() -> Response:
    """OpenAlgo's client ID metadata document, which an authorization server reads.

    Public: the service fetches it without a session. It names OpenAlgo, its
    callback and no secret, and exists only while ``HOST_SERVER`` is a public
    https address.
    """
    from services.agent.mcp import manage

    document = manage.client_document()
    if document is None:
        return Response("Not Found", status=404, mimetype="text/plain")
    response = Response(json.dumps(document), status=200, mimetype="application/json")
    response.headers["Cache-Control"] = "public, max-age=3600"
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


@agent_bp.route("/mcp/oauth/callback", methods=["GET"])
@check_session_validity
@_api_limit
def mcp_sign_in_callback() -> ResponseReturnValue:
    """Where the browser comes back from a connector's sign-in page.

    The code is kept with the sign-in and the browser goes on to the check
    page, at an address that carries only the sign-in's id. A plain page
    otherwise: never the code, a token or the server's own words.

    Known open risk: a reverse proxy's access log records this query, the
    code included. OpenAlgo's own log masks it, and the code is single-use,
    bound to the flow's PKCE verifier, and spent only after the trader
    confirms on the check page.
    """
    from services.agent.mcp import oauth, sign_in_page

    try:
        returned = oauth.callback(
            _mcp_sign_in_owner(), {name: request.args.getlist(name) for name in request.args}
        )
    except Exception as exc:
        logger.error("The MCP sign-in callback failed: %s", type(exc).__name__)
        returned = oauth.Returned(500, oauth.NOT_COMPLETED)
    if returned.flow_id:
        response = redirect(f"{oauth.CHECK_PATH}/{returned.flow_id}", code=303)
        response.headers["Cache-Control"] = "no-store"
        response.headers["Referrer-Policy"] = "no-referrer"
        return response
    page = sign_in_page.outcome_page(heading="Sign-in not completed", text=returned.text)
    return _sign_in_page(page, returned.status)


@agent_bp.route("/mcp/oauth/check/<flow_id>", methods=["GET", "POST"])
@check_session_validity
@_api_limit
def mcp_sign_in_check(flow_id: str) -> Response:
    """One last check before a connector's sign-in is spent (GET), and Connect (POST).

    The POST is CSRF checked like every form, and checks the session and the
    sign-in again before the code is exchanged.
    """
    from services.agent.mcp import oauth, sign_in_page

    owner = _mcp_sign_in_owner()
    try:
        if request.method == "GET":
            found = oauth.pending(owner, flow_id)
            page = sign_in_page.check_page(
                user=session.get("user"),
                connector=found.title,
                provider=found.provider,
                action=f"{oauth.CHECK_PATH}/{flow_id}",
                csrf_token=_csrf_token_value(),
            )
            return _sign_in_page(page, 200, referrer=sign_in_page.CHECK_REFERRER_POLICY)
        status, text = oauth.confirm(owner, flow_id)
    except oauth.SignInError:
        page = sign_in_page.outcome_page(
            heading="This sign-in has ended",
            text="It expired or was already used. Return to OpenAlgo and start the sign-in again.",
        )
        return _sign_in_page(page, 404)
    except Exception as exc:
        logger.error("The MCP sign-in check failed: %s", type(exc).__name__)
        status, text = 500, oauth.NOT_COMPLETED
    succeeded = status == 200
    page = sign_in_page.outcome_page(
        heading="Connected" if succeeded else "Sign-in not completed",
        text=text,
        flow_id=flow_id if succeeded else "",
        succeeded=succeeded,
    )
    return _sign_in_page(page, status)


@agent_bp.route("/mcp/oauth/told.js", methods=["GET"])
def mcp_sign_in_told_script() -> Response:
    """The script a finished sign-in's page runs to tell OpenAlgo's other tabs. No data in it."""
    from services.agent.mcp import sign_in_page

    response = Response(sign_in_page.TOLD_SCRIPT, mimetype="text/javascript")
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Cache-Control"] = "private, max-age=3600"
    return response


def _csrf_token_value() -> str:
    from flask_wtf.csrf import generate_csrf

    return generate_csrf()


@agent_bp.route("/api/mcp/connectors/<slug>/logo", methods=["GET"])
@check_session_validity
@_api_limit
def get_mcp_connector_logo(slug: str):
    """A loaded module's own logo, PNG or WebP, exactly as validated.

    The slug is matched against the loaded modules and never used as a path.
    """
    from services.agent.mcp.modules import module_by_slug

    module = module_by_slug(slug) if MCP_MODULE_SLUG.match(slug or "") else None
    logo = module.logo if module is not None else None
    if logo is None:
        return _error("That connector has no logo.", 404)
    response = Response(logo.data, status=200)
    response.headers["Content-Type"] = logo.media_type
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Content-Security-Policy"] = "default-src 'none'; sandbox"
    response.headers["Cache-Control"] = f"private, max-age={MCP_LOGO_CACHE_SECONDS}"
    return response


@agent_bp.route("/api/mcp/servers/<key>/icon", methods=["GET"])
@check_session_validity
@_api_limit
def get_mcp_connector_icon(key: str) -> ResponseReturnValue:
    """The icon a custom connector's server sent in its last passing test, checked again.

    Only a PNG, JPEG or WebP the server sent inline; an icon address is never
    fetched.
    """
    from services.agent.mcp import manage

    found = manage.icon(key) if MCP_KEY.match(key or "") else None
    if found is None:
        return _error("That connector has no icon.", 404)
    media_type, data = found
    response = Response(data, status=200)
    response.headers["Content-Type"] = media_type
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Content-Security-Policy"] = "default-src 'none'; sandbox"
    response.headers["Cache-Control"] = "private, no-cache"
    return response


# ---------------------------------------------------------------------------
# ChatGPT subscription
# ---------------------------------------------------------------------------


@agent_bp.route("/api/chatgpt/status", methods=["GET"])
@check_session_validity
@_api_limit
def chatgpt_status():
    """Whether a ChatGPT plan is signed in, and what any sign-in in flight is doing.

    Carries a fingerprint of the issued client id and never a token, a code or
    a state.

    Returns:
        ``{data: {provider, authorised, signed_in, account_saved,
        plan_usage_allowed, email, fingerprint, transferred, access_token_expires_at,
        access_token_expired, reconnect_required, message, direct_sign_in,
        old_sign_in_removed, login: {state, flow_id, started_at, expires_at,
        message}}}``. ``direct_sign_in`` is whether this request may start the
        direct sign-in.
    """
    try:
        data = chatgpt_oauth.status()
    except Exception:
        # logger.error and no traceback: this reads a credential, and a decrypt
        # failure can put the material it choked on into str(exc), which
        # utils.logging's redaction patterns do not match because they all key
        # off a "token=" or "secret:" style label.
        logger.error("Could not read the ChatGPT subscription status")
        return _error("Could not read the ChatGPT subscription status", 500)

    data["direct_sign_in"] = (
        chatgpt_oauth.direct_sign_in_refusal(request.remote_addr, request.headers) is None
    )
    data["old_sign_in_removed"] = bool(data.get("reconnect_required"))
    return _ok({"data": data})


@agent_bp.route("/api/chatgpt/login", methods=["POST"])
@check_session_validity
@_test_limit
def chatgpt_login():
    """Start Sign in with ChatGPT and return OpenAI's page for this browser to open.

    No upstream call: it opens the loopback listener and builds the
    authorization URL. A sign-in already pending is returned as it stands;
    ``{"force": true}`` cancels it and starts again.

    Security invariant: the callback goes to 127.0.0.1 on this machine, so only
    a loopback request with no forwarding header may start it.

    Returns:
        ``{data: {state, flow_id, started_at, expires_at, message},
        authorization_url, flow_id, expires_at, reused: bool}``. ``403`` with
        the sentence pointing at the transfer for a remote or proxied request,
        ``500`` with the trader's sentence when it could not start.
    """
    refusal = chatgpt_oauth.direct_sign_in_refusal(request.remote_addr, request.headers)
    if refusal is not None:
        return _error(refusal, 403)

    body = request.get_json(silent=True)
    if body is not None and not isinstance(body, dict):
        return _error("The request body must be a JSON object", 400)
    force = bool((body or {}).get("force"))

    before = chatgpt_oauth.login_status()
    try:
        snapshot = chatgpt_oauth.start_login(force=force)
    except chatgpt_oauth.ChatGptOAuthError as exc:
        logger.error("Sign in with ChatGPT could not start: %s", exc)
        return _error(str(exc), 500, {"data": chatgpt_oauth.login_status().as_dict()})
    except Exception as exc:
        logger.error("Could not start Sign in with ChatGPT: %s", type(exc).__name__)
        return _error("Could not start the ChatGPT sign-in", 500)

    reused = before.pending and bool(before.flow_id) and snapshot.flow_id == before.flow_id
    return _ok(
        {
            "data": snapshot.as_dict(),
            "authorization_url": snapshot.authorization_url,
            "flow_id": snapshot.flow_id,
            "expires_at": snapshot.expires_at,
            "reused": reused,
        }
    )


@agent_bp.route("/api/chatgpt/cancel", methods=["POST"])
@check_session_validity
@_api_limit
def chatgpt_cancel():
    """Stop a sign-in in flight and close its listener. Idempotent.

    Returns:
        ``{data: {state, flow_id, started_at, expires_at, message},
        stopped: bool}``.
    """
    try:
        stopped = chatgpt_oauth.cancel_login()
    except Exception:
        logger.exception("Could not cancel the ChatGPT subscription login")
        return _error("Could not cancel the ChatGPT sign-in", 500)

    return _ok({"data": chatgpt_oauth.login_status().as_dict(), "stopped": stopped})


@agent_bp.route("/api/chatgpt/session", methods=["DELETE"])
@check_session_validity
@_api_limit
def chatgpt_forget():
    """Disconnect ChatGPT: revoke the refresh token, then clear it either way.

    Idempotent, and it cancels a sign-in in flight first. ``{"forget_account":
    true}`` also removes the saved registration and account.

    Returns:
        ``{removed: bool, revoked: bool, transferred: bool, message}``.
        ``revoked`` is false when ChatGPT did not confirm, and ``message`` then
        tells the trader to remove the access in ChatGPT Settings.
    """
    body = request.get_json(silent=True)
    if body is not None and not isinstance(body, dict):
        return _error("The request body must be a JSON object", 400)
    forget_account = bool((body or {}).get("forget_account"))
    try:
        result = chatgpt_oauth.forget(forget_account=forget_account)
    except chatgpt_oauth.ChatGptOAuthError as exc:
        logger.error("Could not disconnect ChatGPT: %s", exc)
        return _error(str(exc), 500)
    except Exception as exc:
        logger.error("Could not disconnect ChatGPT: %s", type(exc).__name__)
        return _error("Could not disconnect ChatGPT", 500)

    return _ok(result.as_dict())


@agent_bp.route("/api/chatgpt/models", methods=["GET"])
@check_session_validity
@_api_limit
def chatgpt_model_list():
    """The models the signed-in ChatGPT plan offers.

    Returns:
        ``{source: "live" | "fallback", message, data: [{id, slug,
        display_name}]}``. ``live`` is OpenAI's list for this account;
        ``fallback`` is OpenAlgo's own, with ``message`` saying why when the
        live list failed.
    """
    listing = chatgpt_models.plan_models()
    return _ok(
        {
            "source": listing.source,
            "message": listing.message,
            "data": [model.as_dict() for model in listing.models],
        }
    )


@agent_bp.route("/api/chatgpt/import-code", methods=["POST"])
@check_session_validity
@_api_limit
def chatgpt_import_code():
    """Make the single-use code the sign-in tool uploads a ChatGPT sign-in with.

    Behind the admin login and CSRF. A new code replaces the previous one.

    Returns:
        ``{data: {code, expires_at}}``; the code is valid for ten minutes and
        one upload, and appears in no other response or log.
    """
    code, expires_at = chatgpt_transfer.new_import_code()
    logger.info("A ChatGPT sign-in import code was made")
    response, status = _ok({"data": {"code": code, "expires_at": int(expires_at)}})
    response.headers["Cache-Control"] = "no-store"
    return response, status


@agent_bp.route("/api/chatgpt/import", methods=["POST"])
@_import_limit
def chatgpt_import():
    """Store a ChatGPT sign-in the sign-in tool made on the trader's computer.

    No session and no CSRF token: the tool has neither. The import code is the
    credential, spent by the first upload that presents it. The record is
    verified by ``chatgpt_oauth.verify_and_store_record`` and kept with this
    server's own host id.

    Security invariant: neither the code nor the record is logged or returned.

    Returns:
        ``{message, data: {plan_usage_allowed}}``. ``403`` for a wrong, used or
        expired code; ``400`` with the trader's sentence for a record that
        does not verify; ``503`` with the trader's sentence when ChatGPT or
        this server could not check or keep it right now, so the tool may try
        again with a new code; ``413`` for an oversized upload.
    """
    declared = request.content_length
    if declared is None or declared > MAX_CHATGPT_IMPORT_BYTES:
        return _error("The ChatGPT sign-in upload is too large or has no length.", 413)
    request.max_content_length = MAX_CHATGPT_IMPORT_BYTES
    try:
        body = request.get_json(silent=True)
    except RequestEntityTooLarge:
        return _error("The ChatGPT sign-in upload is too large or has no length.", 413)
    if not isinstance(body, dict):
        return _error("The ChatGPT sign-in upload must be a JSON object.", 400)

    if not chatgpt_transfer.claim_import_code(body.get("code")):
        logger.warning("A ChatGPT sign-in upload was refused: the import code did not match")
        return _error(CHATGPT_IMPORT_CODE_REFUSED, 403)
    try:
        result = chatgpt_oauth.verify_and_store_record(body.get("record"))
    except chatgpt_oauth.ChatGptOAuthError as exc:
        logger.warning("A ChatGPT sign-in upload was refused: %s", exc)
        return _error(str(exc), 503 if exc.transient else 400)
    except Exception as exc:
        logger.error("A ChatGPT sign-in upload failed: %s", type(exc).__name__)
        return _error("OpenAlgo could not store the ChatGPT sign-in. Try again.", 500)

    agent_events.sign_in_moved(agent_events.CHATGPT)
    return _ok(
        {
            "message": CHATGPT_IMPORT_STORED,
            "data": {"plan_usage_allowed": bool(result.get("plan_usage_allowed"))},
        }
    )


@agent_bp.route("/api/chatgpt/sign-in-tool", methods=["GET"])
@check_session_validity
@_api_limit
def chatgpt_sign_in_tool():
    """Serve the ChatGPT sign-in tool from this server, as a file to save.

    Returns:
        ``chatgpt_sign_in.py``, or ``404`` when this install does not carry it.
    """
    try:
        data = CHATGPT_SIGN_IN_TOOL.read_bytes()
    except OSError as exc:
        logger.error("The ChatGPT sign-in tool could not be read: %s", type(exc).__name__)
        return _error("This OpenAlgo install does not include the ChatGPT sign-in tool.", 404)
    return Response(
        data,
        mimetype="text/x-python",
        headers={
            "Content-Disposition": f'attachment; filename="{CHATGPT_SIGN_IN_TOOL_NAME}"',
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


# ---------------------------------------------------------------------------
# Engines
#
# Coding-agent CLIs on the machine running OpenAlgo. The wire shapes are
# `frontend/src/api/agentEngines.ts`. Discovery keeps what it found in memory
# and never makes a request wait on a probe; `ag_engine` holds what the
# operator saved. Sign-in state only ever comes from asking the CLI, and a
# device sign-in is the vendor CLI's own, run by `services/agent/engines/
# device_login.py`, whose refusals carry the trader's sentence in `.sentence`.
# Every flow it reports is checked again here before it is sent.
# ---------------------------------------------------------------------------

ENGINE_SETTINGS_UNREADABLE = "OpenAlgo could not read the engine settings. Try again."
MAX_SIGN_IN_FLOW_ID_CHARS = 128
MAX_SIGN_IN_MESSAGE_CHARS = 500

#: Headers a reverse proxy adds. A request carrying one came through a proxy,
#: so the browser may be on another machine whatever the peer address says.
_FORWARDING_HEADERS = ("Forwarded", "X-Forwarded-For", "X-Real-IP")


def _engine_spec_or_404(kind: str) -> tuple[EngineSpec | None, Any]:
    try:
        return get_spec(kind), None
    except UnknownEngine:
        return None, _error("Unknown engine.", 404)


def _browser_is_remote() -> bool:
    """False only for a request straight from this machine, with no proxy between.

    A turn no request started, from a chat app or a routine, is read on another
    device, so it counts as remote.
    """
    if not has_request_context():
        return True
    if any(request.headers.get(name) for name in _FORWARDING_HEADERS):
        return True
    try:
        peer = ipaddress.ip_address(request.remote_addr or "")
    except ValueError:
        return True
    mapped = getattr(peer, "ipv4_mapped", None)
    return not (mapped or peer).is_loopback


def _engine_unavailable(spec: EngineSpec) -> str | None:
    """Why the engine cannot run on this server at all, or None."""
    return engine_discovery.never_runs_here(spec, current_platform())


def _saved_engines() -> tuple[dict[str, dict[str, Any]] | None, Any]:
    settings = agent_db.engine_settings()
    if settings is None:
        return None, _error(ENGINE_SETTINGS_UNREADABLE, 500)
    return settings, None


def _account_label(account: Mapping[str, Any] | None) -> str | None:
    for key in ("email", "organization"):
        value = (account or {}).get(key)
        if isinstance(value, str) and value:
            return value
    return None


def _sign_in_method(row: Mapping[str, Any]) -> str | None:
    """``subscription``, ``api_key`` or ``free`` as the CLI reported it, only while it is
    signed in."""
    method = (row.get("account") or {}).get("method")
    if row.get("signed_in") is True and method in ("subscription", "api_key", "free"):
        return method
    return None


def _where_to_run(shells: str) -> str:
    """Where a shown command is typed, in the words of a trader's sentence, for the
    shells ``discovery.shells_named`` names."""
    return f"in {shells} on the machine running OpenAlgo"


def _engine_models(models: Mapping[str, Any] | None) -> dict[str, Any] | None:
    """``EngineModelList`` when discovery has a list for the engine, else None."""
    if not models or models.get("source") is None:
        return None
    return {
        "source": models["source"],
        "default": models["default"],
        "options": list(models["options"]),
    }


def _unix_seconds(stamp: str | None) -> int | None:
    if not stamp:
        return None
    return int(datetime.fromisoformat(stamp).timestamp())


def _engine_snapshot(
    spec: EngineSpec, row: Mapping[str, Any], saved: Mapping[str, Any] | None
) -> dict[str, Any]:
    """One discovery row in the shape of ``EngineSnapshot``.

    ``installed`` is False only when discovery found no program: an engine it
    could not ask (a timeout, a permission) is installed with no version, so
    the panel asks for attention instead of offering an install.
    """
    saved = saved or {}
    unavailable = _engine_unavailable(spec)
    sign_in = spec.sign_in
    confinement, changed = _engine_confinement(spec, saved)
    device_login = _device_login()
    outdated = bool(row["outdated"])
    install = (
        row["update_command"] if outdated and row["update_command"] else row["install_command"]
    )
    started = sign_in.started_by_openalgo
    test_model = engine_chat.safety_test_model(spec.kind)
    return {
        "kind": spec.kind,
        "title": spec.title,
        "available": unavailable is None,
        "unavailable_reason": unavailable,
        "installed": row["installed"] is True or (row["installed"] is None and unavailable is None),
        "path": row["path"],
        "candidates": list(row["candidates"]),
        "cli_path": saved.get("cli_path"),
        "version": row["version"],
        "needs_update": outdated,
        "signed_in": row["signed_in"],
        "account": _account_label(row["account"]),
        "sign_in_method": _sign_in_method(row),
        "confinement": confinement,
        "changed_since_test": changed,
        "retesting": changed and engine_retest.running(spec.kind),
        "testing": engine_confinement.testing(spec.kind) or engine_retest.running(spec.kind),
        "test_waiting": engine_retest.waiting(spec.kind),
        "last_test": engine_retest.last_test(spec.kind),
        "test_refusal": (
            engine_set_up.under_way(spec)
            or engine_chat.test_unready(spec)
            or engine_retest.no_api_key()
        ),
        "tests_after_sign_in": engine_set_up.test_follows(spec),
        "test_paid_with": engine_set_up.paid_with(spec, _sign_in_method(row)),
        "set_up_step": engine_set_up.next_step(spec),
        "signing_in": engine_set_up.signing_in(spec),
        "checking": engine_set_up.checking(spec),
        "confinement_reason": (
            saved.get("confinement_reason") if confinement == "cannot_confine" else None
        ),
        "loads_personal_instructions": spec.confinement.loads_personal_instructions,
        "tripped_by": list(spec.confinement.tripped_by),
        "sandbox_blocked": bool(row["sandbox_blocked"]),
        "enabled": bool(saved.get("enabled")),
        "switched_off": engine_chat.switched_off(spec),
        "reason": row["reason"] or engine_set_up.does_not_start(spec),
        "install_command": install,
        "sign_in_kind": sign_in.kind,
        "sign_in_account": sign_in.account_label,
        "sign_in_command": row["sign_in_command"],
        "sign_out_command": row["sign_out_command"],
        "command_prompt_forms": row["command_prompt_forms"],
        "sign_in_per_provider": sign_in.per_provider,
        "sign_ins": spec.sign_ins() if spec.sign_ins is not None else [],
        "can_sign_out": device_login.can_sign_out(spec.kind) and unavailable is None,
        "holds_sign_in": sign_in.browser is not None and sign_in.browser.holds(spec.kind),
        "signs_in_own_home": sign_in.terminal_in_own_home,
        "link_hosts": device_login.link_hosts(spec.kind) if started else [],
        "docs_url": row["docs_url"],
        "own_copy": engine_standalone.state_of(spec),
        "keys": engine_keys.states(spec),
        "models": _engine_models(row["models"]),
        "models_note": (row["models"] or {}).get("note"),
        "test_model": test_model,
        "test_note": engine_chat.safety_test_note(spec.kind, test_model),
        "command_sandbox": engine_chat.command_sandbox_view(
            spec, saved.get("confined_fingerprint"), row["version"]
        ),
        "checked_at": _unix_seconds(row["checked_at"]),
    }


def _engine_confinement(spec: EngineSpec, saved: Mapping[str, Any]) -> tuple[str, bool]:
    """The saved confinement and whether the program changed since its Test.

    A ``confined`` engine whose program changed reads as ``untested``; nothing
    is written, so a turn still refuses it as changed before it is tested.
    """
    confinement = saved.get("confinement") or "untested"
    if confinement == "confined" and engine_confinement.program_changed(
        spec.kind, saved.get("confined_fingerprint")
    ):
        return "untested", True
    return confinement, False


def _engine_listing(settings: Mapping[str, Mapping[str, Any]]) -> dict[str, Any]:
    """``EnginesListing``: every engine, whether a refresh runs, and who runs commands."""
    remote = _browser_is_remote()
    data = engine_discovery.engine_rows(
        engine_discovery.saved_cli_paths(settings), remote_client=remote
    )
    ctx = engine_discovery.command_context(remote_client=remote)
    engines = [
        _engine_snapshot(get_spec(row["kind"]), row, settings.get(row["kind"]))
        for row in data["engines"]
    ]
    run_as = {"user": ctx.run_as, "home": ctx.home} if ctx.run_as else None
    docker = (
        {"container": ctx.container, "volume": engine_discovery.DOCKER_HOME_VOLUME}
        if ctx.container
        else None
    )
    return {
        "engines": engines,
        "refreshing": bool(data["refreshing"]),
        "run_as": run_as,
        "docker": docker,
        "command_shell": ctx.shell,
    }


def _one_engine(settings: Mapping[str, Mapping[str, Any]], kind: str) -> dict[str, Any]:
    return next(row for row in _engine_listing(settings)["engines"] if row["kind"] == kind)


def _refusal_response(exc: BaseException):
    """The trader's sentence a device-login refusal carries, as a 400 or 409; else None."""
    sentence = getattr(exc, "sentence", None)
    if not isinstance(sentence, str) or not sentence.strip():
        return None
    code = getattr(exc, "status_code", 400)
    return _error(sentence, code if code in (400, 409) else 400)


def _flow_fields(raw: Any) -> dict[str, Any]:
    if raw is None:
        return {}
    if isinstance(raw, Mapping):
        return dict(raw)
    as_dict = getattr(raw, "as_dict", None)
    return dict(as_dict()) if callable(as_dict) else {}


def _sign_in_flow(spec: EngineSpec, raw: Any) -> dict[str, Any]:
    """The device login's flow as ``EngineSignInFlow``, checked again here.

    The code and the link leave only together, only while the flow is live,
    and only when the code matches the spec's pattern and the link passes its
    allowlist. A message that quotes either is replaced, so no reply carries
    a code once the flow has ended.
    """
    device_login = _device_login()
    fields = _flow_fields(raw)
    state = fields.get("state")
    if state not in device_login.STATES:
        state = "failed" if fields else "idle"
    live = state in device_login.LIVE_STATES

    raw_code = fields.get("user_code")
    raw_url = fields.get("verification_url")
    pasted = spec.sign_in.pasted
    if pasted is not None:
        code = None
        url = pasted.accept_link(raw_url) if state == "pending" else None
    elif spec.sign_in.kind == "browser":
        code = None
        url = (
            spec.sign_in.accept_link(raw_url)
            if state == "pending" and isinstance(raw_url, str)
            else None
        )
    else:
        code = (
            raw_code
            if live and isinstance(raw_code, str) and spec.sign_in.accept_code(raw_code)
            else None
        )
        url = spec.sign_in.accept_link(raw_url, code) if code and isinstance(raw_url, str) else None
        if url is None:
            code = None

    expires = fields.get("expires_at")
    if (
        isinstance(expires, bool)
        or not isinstance(expires, (int, float))
        or not math.isfinite(expires)
    ):
        expires = None
    else:
        expires = int(expires)

    flow_id = fields.get("flow_id")
    if not isinstance(flow_id, str) or not flow_id or len(flow_id) > MAX_SIGN_IN_FLOW_ID_CHARS:
        flow_id = None

    message = fields.get("message")
    message = message.strip() if isinstance(message, str) and not live else ""
    quoted = [value for value in (raw_code, raw_url) if isinstance(value, str) and len(value) >= 4]
    if len(message) > MAX_SIGN_IN_MESSAGE_CHARS or any(value in message for value in quoted):
        message = f"{spec.title}'s sign-in ended. Check the engine's status, then try again."

    return {
        "kind": spec.kind,
        "flow_id": flow_id,
        "state": state,
        "verification_url": url,
        "user_code": code,
        "expires_at": expires,
        "message": message,
    }


def _device_login():
    from services.agent.engines import device_login

    return device_login


@agent_bp.route("/api/engines", methods=["GET"])
@check_session_validity
@_api_limit
def list_engines():
    """Every engine as discovery last saw it. Never waits on a probe.

    A stale snapshot starts one refresh in the background and the reply says
    ``refreshing: true``; the panel polls every 2 s until it is false.

    Returns:
        ``{data: {engines: [EngineSnapshot], refreshing, run_as}}``.
    """
    settings, refusal = _saved_engines()
    if refusal:
        return refusal
    try:
        listing = _engine_listing(settings)
    except Exception:
        logger.exception("Could not list the agent engines")
        return _error("OpenAlgo could not list the engines. Try again.", 500)
    return _ok({"data": listing})


@agent_bp.route("/api/engines/refresh", methods=["POST"])
@check_session_validity
@_api_limit
def refresh_engines():
    """Look for every engine again, the search path and login shell included.

    Returns at once. While a refresh runs, one more is queued behind it
    however many times this is called. The body may name the engine
    (``{signed_in: kind}``) the trader just installed or signed in to in a
    terminal: found missing or signed out before, it then has its first safety
    Test once the check finds it signed in.

    Returns:
        202 ``{data: {refreshing: true}}``; 404 for an unknown engine.
    """
    body, refusal = _json_body(optional=True)
    if refusal:
        return refusal
    signed_in = body.get("signed_in")
    spec = None
    if signed_in is not None:
        if not isinstance(signed_in, str):
            return _error("Name the engine you installed or signed in to.", 400)
        spec, refusal = _engine_spec_or_404(signed_in)
        if refusal:
            return refusal
    settings, refusal = _saved_engines()
    if refusal:
        return refusal
    try:
        if spec is not None and _waited_for_the_trader(spec):
            engine_retest.ask_for_test(spec)
        engine_discovery.request_refresh(engine_discovery.saved_cli_paths(settings))
    except Exception:
        logger.exception("Could not start an engine refresh")
        return _error("OpenAlgo could not start a new check. Try again.", 500)
    return _ok({"data": {"refreshing": True}}, 202)


@agent_bp.route("/api/engines/<kind>/set-up", methods=["POST"])
@check_session_validity
@_test_limit
def set_up_engine(kind: str):
    """The trader pressed Set up on the engine's row. The body is ``{step, test}``, the
    snapshot's ``set_up_step`` and ``tests_after_sign_in`` that row showed: ``install`` its
    own copy, start its ``sign_in``, or run its ``test``, which spends one short request.
    ``test`` false lets no safety Test follow the first two. A step that is no longer the
    next one is not taken, and the answer shows how the engine stands. Returns at once.

    Returns:
        202 ``{data: EngineSnapshot}``; 404 for an unknown engine; 400 or 409 with the
        trader's sentence for a body that lacks either or a sign-in that cannot start.
    """
    spec, refusal = _engine_spec_or_404(kind)
    if refusal:
        return refusal
    body, refusal = _json_body(optional=True)
    if refusal:
        return refusal
    shown, test = body.get("step"), body.get("test")
    if (
        not isinstance(shown, str)
        or shown not in list(engine_set_up.Step)
        or not isinstance(test, bool)
    ):
        return _error("Load this page again, then press Set up.", 400)
    settings, refusal = _saved_engines()
    if refusal:
        return refusal
    try:
        engine_set_up.take(
            spec,
            engine_set_up.Step(shown),
            engine_discovery.saved_cli_paths(settings),
            test=test,
        )
        return _ok({"data": _one_engine(settings, spec.kind)}, 202)
    except Exception as exc:
        refused = _refusal_response(exc)
        if refused:
            return refused
        logger.exception("Could not set up engine %s", spec.kind)
        return _error(f"OpenAlgo could not set up {spec.title}. Try again.", 500)


def _waited_for_the_trader(spec: EngineSpec) -> bool:
    """Whether the engine was last found missing or signed out, for the trader to see to."""
    state = engine_discovery.current_state(spec.kind)
    if state is None:
        return False
    return state.installed is False or (
        state.sign_in is not None and state.sign_in.signed_in is False
    )


@agent_bp.route("/api/engines/<kind>/install", methods=["POST"])
@check_session_validity
@_test_limit
def install_engine(kind: str):
    """Install the engine's pinned release for OpenAlgo's own use, for a machine
    with no copy of its own. Returns at once: the download and its checks run
    in the background, the snapshot's ``own_copy`` shows them, and a check
    follows when they end.

    Returns:
        202 ``{data: {own_copy}}``; 404 for an engine with no release for this
        machine; 409 while one installs.
    """
    spec, refusal = _engine_spec_or_404(kind)
    if refusal:
        return refusal
    if engine_standalone.offered(spec) is None:
        return _error(f"OpenAlgo has no {spec.title} of its own for this system.", 404)
    never = engine_discovery.never_runs_here(spec)
    if never is not None:
        return _error(never, 409)
    if not engine_set_up.install(spec):
        return _error(f"OpenAlgo is installing {spec.title} already.", 409)
    return _ok({"data": {"own_copy": engine_standalone.state_of(spec)}}, 202)


@agent_bp.route("/api/engines/<kind>/install", methods=["DELETE"])
@check_session_validity
@_test_limit
def remove_engine(kind: str):
    """Remove the engine's own copy and what it left on this machine: its chats'
    working folders and homes, and on Windows their app containers and every
    grant it made. Its sign-in stays. Returns at once, like Install.

    Returns:
        202 ``{data: {own_copy}}``; 404 for an engine with no copy of its own;
        409 while it installs or removes, or while one of its chats answers.
    """
    spec, refusal = _engine_spec_or_404(kind)
    if refusal:
        return refusal
    if engine_standalone.offered(spec) is None:
        return _error(f"OpenAlgo has no {spec.title} of its own for this system.", 404)
    settings, refusal = _saved_engines()
    if refusal:
        return refusal
    paths = engine_discovery.saved_cli_paths(settings)

    def busy() -> str | None:
        if any(run.spec.kind == spec.kind for run in engine_run.running()):
            return (
                f"A {spec.title} chat is answering. Stop it or let it finish, "
                "then choose Remove again."
            )
        if _device_login().status(spec.kind).live:
            return (
                f"A {spec.title} sign-in is running. Finish or cancel it, then choose Remove again."
            )
        return None

    refused = engine_standalone.start_remove(
        spec,
        lambda: engine_leftovers.everything(spec),
        lambda: engine_discovery.request_refresh(paths),
        busy=busy,
        shared=lambda: engine_leftovers.shared(spec),
    )
    if refused is not None:
        return _error(refused, 409)
    return _ok({"data": {"own_copy": engine_standalone.state_of(spec)}}, 202)


@agent_bp.route("/api/engines/<kind>/keys/<env>", methods=["PUT"])
@check_session_validity
@_api_limit
def save_engine_key(kind: str, env: str):
    """Seal an API key for the engine in OpenAlgo's vault. Its children get it
    in their environment, never written to a file, and a check follows.

    Body: ``{key}``.

    Returns:
        ``{data: {keys: [EngineKeyState]}, message}``; 404 for a key the engine
        does not take; 400 for a value that is not one key; 500 when the vault
        saved nothing.
    """
    spec, refusal = _engine_spec_or_404(kind)
    if refusal:
        return refusal
    body, refusal = _json_body()
    if refusal:
        return refusal
    settings, refusal = _saved_engines()
    if refusal:
        return refusal
    try:
        key = engine_keys.save(spec, env, body.get("key"))
    except engine_keys.KeyRefused as exc:
        return _error(exc.sentence, exc.status)
    logger.info("Engine %s key %s saved", kind, env)
    try:
        engine_retest.ask_for_test(spec)
    except SQLAlchemyError:
        logger.exception("Could not ask for the safety test of engine %s", kind)
    _check_engines_keeping_model_lists_their_keys_match(settings)
    return _ok(
        {
            "data": {"keys": engine_keys.states(spec)},
            "message": f"The {key.provider} key is saved for {spec.title}. OpenAlgo is checking "
            f"{spec.title} again.",
        }
    )


def _check_engines_keeping_model_lists_their_keys_match(settings: dict) -> None:
    engine_discovery.request_refresh(
        engine_discovery.saved_cli_paths(settings), rescan=False, forced=False
    )


@agent_bp.route("/api/engines/<kind>/keys/<env>", methods=["DELETE"])
@check_session_validity
@_api_limit
def remove_engine_key(kind: str, env: str):
    """Remove an API key saved for the engine, and check it again.

    Returns:
        ``{data: {keys: [EngineKeyState]}, message}``; 404 for a key the engine
        does not take; 500 when it stays.
    """
    spec, refusal = _engine_spec_or_404(kind)
    if refusal:
        return refusal
    settings, refusal = _saved_engines()
    if refusal:
        return refusal
    try:
        key = engine_keys.remove(spec, env)
    except engine_keys.KeyRefused as exc:
        return _error(exc.sentence, exc.status)
    logger.info("Engine %s key %s removed", kind, env)
    agent_engine_tests_db.withdraw_request(kind)
    _check_engines_keeping_model_lists_their_keys_match(settings)
    return _ok(
        {
            "data": {"keys": engine_keys.states(spec)},
            "message": f"The {key.provider} key is removed from {spec.title}.",
        }
    )


@agent_bp.route("/api/engines/<kind>", methods=["PUT"])
@check_session_validity
@_test_limit
def update_engine(kind: str):
    """Save or clear an engine's program path, or switch the engine on or off for chats.

    The body is ``{enabled}`` alone or ``{cli_path}`` alone. An engine is on
    once it passes the safety Test, so no page sends ``enabled``; it is kept
    for clients that do. Turning an engine on needs an engine that answers
    chats in this release, whose program passed the safety Test and has not
    changed since, and is installed, current and not signed out. Turning it
    off leaves its model rows; a chat on one is refused until it is turned on
    or passes the Test again.

    A path is saved only when the program there answers ``--version`` as this
    engine, which refuses another program and a pasted install line. ``null``
    or an empty path goes back to the automatic search. On ``_test_limit``
    because the check starts the program.

    Returns:
        ``{data: EngineSnapshot, message}``; 400 with the trader's sentence
        for a change that is refused.
    """
    spec, refusal = _engine_spec_or_404(kind)
    if refusal:
        return refusal
    body, refusal = _json_body()
    if refusal:
        return refusal
    if set(body) - {"cli_path", "enabled"} or {"cli_path", "enabled"} <= set(body):
        return _error("Send either the chat switch or the program path for an engine.", 400)
    if "enabled" in body:
        return _switch_engine(spec, body["enabled"])
    if "cli_path" not in body:
        return _error("Nothing to update", 400)
    raw = body["cli_path"]
    if raw is not None and not isinstance(raw, str):
        return _error(f"Enter the full path to {spec.title}'s program on this machine.", 400)

    settings, refusal = _saved_engines()
    if refusal:
        return refusal

    message = f"{spec.title} goes back to the automatic search."
    new_path = None
    if raw is not None and raw.strip():
        unavailable = _engine_unavailable(spec)
        if unavailable:
            return _error(unavailable, 400)
        check = engine_discovery.validate_cli_path(kind, raw)
        if not check.ok:
            return _error(check.message, 400)
        new_path, message = check.path, check.message

    saved, failure = agent_db.set_engine_cli_path(kind, new_path)
    if not saved:
        return _error(failure or "OpenAlgo could not save the program path. Try again.", 500)
    logger.info("Engine %s program path %s", kind, "saved" if new_path else "cleared")

    settings[kind] = {**settings.get(kind, {}), "cli_path": new_path}
    try:
        engine_discovery.request_refresh(engine_discovery.saved_cli_paths(settings), rescan=False)
        snapshot = _one_engine(settings, kind)
    except Exception:
        logger.exception("Could not refresh the engines after a program path change")
        return _error(
            "The program path was saved, but OpenAlgo could not check it again. Check again.",
            500,
        )
    return _ok({"data": snapshot, "message": message})


def _switch_engine(spec: EngineSpec, enabled: Any) -> tuple[Response, int]:
    """The ``{enabled}`` half of :func:`update_engine`."""
    if not isinstance(enabled, bool):
        return _error(f"Say whether {spec.title} is on for chats with true or false.", 400)
    try:
        refusal = engine_chat.enable_refusal(spec) if enabled else None
    except Exception:
        logger.exception("Could not read the switch of engine %s", spec.kind)
        return _error(ENGINE_SETTINGS_UNREADABLE, 500)
    if refusal:
        return _error(refusal, 400)
    saved = agent_engines_db.set_enabled(spec.kind, enabled)
    if not enabled:
        agent_engine_tests_db.withdraw_request(spec.kind)
    if saved is agent_engines_db.SwitchSaved.KEPT_OFF:
        return _error(engine_run.kept_off_sentence(spec.title), 400)
    if saved is agent_engines_db.SwitchSaved.UNTESTED:
        return _error(engine_confinement.test_first_sentence(spec.title), 400)
    if saved is not agent_engines_db.SwitchSaved.SAVED:
        return _error(f"OpenAlgo could not switch {spec.title}. Try again.", 500)
    logger.info("Engine %s %s for chats", spec.kind, "on" if enabled else "off")
    try:
        engine_chat.record_engine_rows(spec, by_trader=True)
    except Exception:
        logger.exception("Could not record engine %s on its model rows", spec.kind)

    settings, refusal_response = _saved_engines()
    if refusal_response:
        return refusal_response
    try:
        snapshot = _one_engine(settings, spec.kind)
    except Exception:
        logger.exception("Could not read engine %s after switching it", spec.kind)
        return _error(ENGINE_SETTINGS_UNREADABLE, 500)
    message = f"{spec.title} is on for chats." if enabled else f"{spec.title} is off for chats."
    return _ok({"data": snapshot, "message": message})


@agent_bp.route("/api/engines/<kind>/test", methods=["POST"])
@check_session_validity
@_test_limit
def test_engine(kind: str):
    """Run an engine's safety Test: its real program, once, with a fixed short prompt.

    The program runs on the account it is signed in to, which the request
    costs, through the same runner as a chat turn with OpenAlgo's read tools,
    and the request answers when the Test has finished. The body may name the
    ``model`` to test on, one the engine lists or null for its own default,
    which later Tests keep once this one starts; an empty body or one without
    ``model`` tests on the model kept. A pass saves the
    engine as confined for the program installed now and turns it on for chats; a fail switches it off
    with the reason; an inconclusive Test changes nothing.

    Returns:
        ``{data: {result, message, model, reached, snapshot}, message}`` with
        ``result`` one of ``pass``, ``inconclusive`` or ``fail``, ``model`` the
        model the Test asked for, null for the one the program picks itself,
        and ``reached`` false when the Test stopped before the engine started
        its session, so it ran on no model; 400 for an
        engine that cannot be tested now or a model it does not list, 409 while a Test of it runs or with no OpenAlgo
        API key, 429 when every engine slot is taken.
    """
    spec, refusal = _engine_spec_or_404(kind)
    if refusal:
        return refusal
    username = _current_user()
    if not username:
        return _error("Not authenticated", 401)
    api_key = _openalgo_api_key(username)
    if not api_key:
        return _no_api_key()
    body, refusal = _json_body(optional=True)
    if refusal:
        return refusal
    model = body.get("model", engine_chat.UNPICKED)
    if not (model is None or model is engine_chat.UNPICKED or isinstance(model, str)):
        return _error(f"Name the {spec.title} model to test on, or null for its default.", 400)
    try:
        result = engine_chat.run_engine_test(
            spec.kind,
            api_key=api_key,
            sign_in_command=_engine_sign_in_command(spec.kind),
            model=model,
        )
    except engine_chat.EngineRefusal as exc:
        return _engine_refusal(exc)
    except Exception:
        logger.exception("Could not run the safety test of engine %s", spec.kind)
        return _error(f"OpenAlgo could not run the safety test of {spec.title}. Try again.", 500)

    snapshot = None
    settings, refusal_response = _saved_engines()
    if refusal_response is None:
        try:
            snapshot = _one_engine(settings, spec.kind)
        except Exception:
            logger.exception("Could not read engine %s after its safety test", spec.kind)
    data = {
        "result": result.result,
        "message": result.message,
        "model": result.model,
        "reached": result.reached,
        "snapshot": snapshot,
    }
    return _ok({"data": data, "message": result.message})


def _engine_sign_in_command(kind: str) -> str | None:
    """The sign-in command Agent settings shows for ``kind``, for an error sentence."""
    try:
        spec = get_spec(kind)
    except UnknownEngine:
        return None
    state = engine_discovery.current_state(kind)
    return engine_discovery.sign_in_command(
        spec,
        state.path if state is not None else None,
        engine_discovery.command_context(remote_client=_browser_is_remote()),
        spoken=True,
    )


@agent_bp.route("/api/engines/<kind>/models", methods=["POST"])
@check_session_validity
@_api_limit
def add_engine_model(kind: str):
    """Add an engine that is on for chats as a model, with one of its models or its default.

    The body is ``{model}``: a model id the engine lists, or null for the
    engine's own default.

    Returns:
        201 ``{data: model row as GET /models lists it, message}``; 400 for an
        engine that is off or a model it does not list; 409 when that model
        is already in the list.
    """
    spec, refusal = _engine_spec_or_404(kind)
    if refusal:
        return refusal
    body, refusal = _json_body()
    if refusal:
        return refusal
    if set(body) != {"model"}:
        return _error(f"Name the {spec.title} model to add, or null for its default.", 400)
    try:
        row, message = engine_chat.add_engine_model(spec.kind, body["model"])
    except engine_chat.EngineRefusal as exc:
        return _error(exc.sentence, exc.status)
    except Exception:
        logger.exception("Could not add engine %s as a model", spec.kind)
        return _error(f"OpenAlgo could not add {spec.title} as a model. Try again.", 500)
    return _ok({"data": _with_resolved_capabilities(row), "message": message}, 201)


@agent_bp.route("/api/engines/<kind>/sign-in", methods=["POST"])
@check_session_validity
@_test_limit
def start_engine_sign_in(kind: str):
    """Start the vendor CLI's own device login and return its link and code.

    Only for an engine whose CLI has one (Codex, Grok Build, and Antigravity,
    whose link takes a pasted code); Claude Code is signed in only in a
    terminal. A login already in flight is returned as it
    stands unless ``{"force": true}`` asks to start over, which is also what
    replaces a working sign-in.

    Returns:
        ``{data: EngineSignInFlow}``; 400 or 409 with the trader's sentence
        when the login cannot start.
    """
    spec, refusal = _engine_spec_or_404(kind)
    if refusal:
        return refusal
    body = request.get_json(silent=True)
    if body is not None and not isinstance(body, dict):
        return _error("The request body must be a JSON object", 400)
    force = (body or {}).get("force") is True

    if not spec.sign_in.started_by_openalgo:
        return _error(
            f"Sign in to {spec.title} yourself, in a terminal on the machine running OpenAlgo, "
            f"then check again. OpenAlgo never signs in to {spec.title} for you.",
            400,
        )
    unavailable = _engine_unavailable(spec)
    if unavailable:
        return _error(unavailable, 400)
    settings, refusal = _saved_engines()
    if refusal:
        return refusal

    try:
        flow = _device_login().start(
            kind, force=force, cli_paths=engine_discovery.saved_cli_paths(settings)
        )
    except Exception as exc:
        refused = _refusal_response(exc)
        if refused:
            return refused
        logger.exception("Could not start the %s sign-in", spec.title)
        return _error(f"{spec.title}'s sign-in could not be started. Try again.", 500)
    return _ok({"data": _sign_in_flow(spec, flow)})


@agent_bp.route("/api/engines/<kind>/sign-in", methods=["GET"])
@check_session_validity
@_api_limit
def engine_sign_in_status(kind: str):
    """The engine's device login as it stands; ``idle`` when none has run.

    Polled every 2 s while the flow is live. The code is in the reply only
    while it is, and in no log line.

    Returns:
        ``{data: EngineSignInFlow}``.
    """
    spec, refusal = _engine_spec_or_404(kind)
    if refusal:
        return refusal
    if not spec.sign_in.started_by_openalgo:
        return _ok({"data": _sign_in_flow(spec, None)})
    try:
        flow = _device_login().status(kind)
    except Exception:
        logger.exception("Could not read the %s sign-in", spec.title)
        return _error(f"OpenAlgo could not read {spec.title}'s sign-in. Try again.", 500)
    return _ok({"data": _sign_in_flow(spec, flow)})


@agent_bp.route("/api/engines/<kind>/sign-in/code", methods=["POST"])
@check_session_validity
@_api_limit
def send_engine_sign_in_code(kind: str):
    """Give a pasted-code sign-in what the trader pasted: the code the vendor's page
    showed, or the full address of the page it ended on.

    The body is ``{flow_id, code}``. Security invariant: the pasted value is
    checked by the spec's rule, written once to the CLI by the sign-in's own
    thread, and never logged, kept or sent back.

    Returns:
        ``{data: EngineSignInFlow}`` (``verifying``); 400 with the trader's
        sentence for anything but a code or the page's address; 409 when the
        sign-in is not waiting for a code.
    """
    spec, refusal = _engine_spec_or_404(kind)
    if refusal:
        return refusal
    body, refusal = _json_body()
    if refusal:
        return refusal
    if set(body) != {"flow_id", "code"} or not isinstance(body["flow_id"], str):
        return _error("Send the sign-in's flow_id and the code you pasted.", 400)
    try:
        flow = _device_login().send_code(spec.kind, body["flow_id"], body["code"])
    except Exception as exc:
        refused = _refusal_response(exc)
        if refused:
            return refused
        logger.error("Could not hand over the %s sign-in code: %s", spec.title, type(exc).__name__)
        return _error(f"{spec.title}'s sign-in code could not be sent. Try again.", 500)
    return _ok({"data": _sign_in_flow(spec, flow)})


@agent_bp.route("/api/engines/<kind>/sign-in", methods=["DELETE"])
@check_session_validity
@_api_limit
def cancel_engine_sign_in(kind: str):
    """Stop a device login in flight and its process tree. Idempotent.

    Returns:
        ``{data: EngineSignInFlow}``.
    """
    spec, refusal = _engine_spec_or_404(kind)
    if refusal:
        return refusal
    if not spec.sign_in.started_by_openalgo:
        return _ok({"data": _sign_in_flow(spec, None)})
    try:
        flow = _device_login().cancel(kind)
    except Exception as exc:
        refused = _refusal_response(exc)
        if refused:
            return refused
        logger.exception("Could not cancel the %s sign-in", spec.title)
        return _error(f"{spec.title}'s sign-in could not be cancelled. Try again.", 500)
    return _ok({"data": _sign_in_flow(spec, flow)})


@agent_bp.route("/api/engines/<kind>/sign-out", methods=["POST"])
@check_session_validity
@_test_limit
def sign_out_engine(kind: str):
    """Run the CLI's own sign-out, then ask it for its status again.

    Only where OpenAlgo starts the CLI's sign-in too (Codex, Grok Build). For
    Claude Code the refusal names the command to run in a terminal.

    Returns:
        ``{data: EngineSnapshot}``, refreshing until the CLI has answered;
        409 with the trader's sentence when the sign-out did not happen.
    """
    spec, refusal = _engine_spec_or_404(kind)
    if refusal:
        return refusal
    if not _device_login().can_sign_out(kind):
        state = engine_discovery.current_state(kind)
        ctx = engine_discovery.command_context(remote_client=_browser_is_remote())
        command = path = None
        if state is not None and state.installed:
            path = state.path
            command = engine_discovery.sign_out_command(spec, path, ctx, spoken=True)
        where = _where_to_run(
            engine_discovery.shells_named(
                ctx,
                path,
                spec.sign_in.logout_args or (),
                own_home=spec.sign_in.terminal_in_own_home,
            )
        )
        return _error(
            f"Sign {spec.title} out yourself, {where}: {command}"
            if command
            else f"Sign {spec.title} out yourself, {where}.",
            400,
        )
    unavailable = _engine_unavailable(spec)
    if unavailable:
        return _error(unavailable, 400)
    settings, refusal = _saved_engines()
    if refusal:
        return refusal

    agent_engine_tests_db.withdraw_request(kind)
    try:
        result = _device_login().sign_out(
            kind, cli_paths=engine_discovery.saved_cli_paths(settings)
        )
    except Exception as exc:
        refused = _refusal_response(exc)
        if refused:
            return refused
        logger.exception("Could not sign %s out", spec.title)
        return _error(f"{spec.title} could not be signed out. Try again.", 500)
    if getattr(result, "ok", None) is False:
        message = getattr(result, "message", None)
        return _error(
            message
            if isinstance(message, str) and message.strip()
            else f"{spec.title} could not be signed out. Try again.",
            409,
        )
    try:
        snapshot = _one_engine(settings, kind)
    except Exception:
        logger.exception("Could not list the agent engines after a sign-out")
        return _error("OpenAlgo could not list the engines. Try again.", 500)
    return _ok({"data": snapshot})


# ---------------------------------------------------------------------------
# Voice
#
# Shaped like the web search block above, for the same reason: one credential,
# a handful of tunables, a write-only key and a separate explicit test.
#
# The mint route is the one egress surface this module adds, and it is
# deliberately the narrowest one in the blueprint. It takes an SDP offer and
# nothing else: the model, the voice, the instructions and the vendor URL all
# come from stored settings and module constants, so no request can point the
# server at an endpoint of its choosing or reshape what the speech model is
# told. That is what keeps voice off the SSRF surface described in
# `docs/design/55-agent/README.md`.
# ---------------------------------------------------------------------------

#: The largest SDP offer this blueprint will read. A WebRTC audio offer with a
#: data channel is a couple of kilobytes; this leaves generous room for ICE
#: candidates and still refuses a body that is plainly not an offer before it is
#: buffered, which `MAX_REQUEST_BYTES` alone would not do for a text body.
MAX_SDP_BYTES = 256_000


@agent_bp.route("/api/voice", methods=["GET"])
@check_session_validity
@_api_limit
def get_voice():
    """The voice configuration, with the key described and never shown.

    Carries the tunables, the selectable speakers, whether a key is stored with
    its fingerprint, and ``trading_effective`` - whether a spoken order could
    actually reach a mutating tool once the master trading switch is taken into
    account. The shipped defaults travel inside the same payload.
    """
    try:
        return _ok({"data": agent_settings.get_voice_config()})
    except Exception:
        logger.exception("Could not read the voice configuration")
        return _error("Could not read the voice configuration", 500)


@agent_bp.route("/api/voice", methods=["PUT"])
@check_session_validity
@_api_limit
def put_voice():
    """Update the voice configuration.

    Every value is validated before anything is written, so a request carrying
    one bad field changes nothing. The agent name and the order phrase are
    validated together against the same rules the approval matcher uses, which
    is why a phrase that would be unreachable next to a given name is refused
    here rather than accepted and then never matched.

    This route never accepts a key. The key has its own route below.
    """
    body, error = _json_body()
    if error:
        return error
    if not body:
        return _error("Nothing to update", 400)

    try:
        return _ok({"data": agent_settings.update_voice(body)})
    except ValueError as exc:
        return _error(str(exc), 400)
    except Exception:
        logger.exception("Could not write the voice configuration")
        return _error("Could not save the voice configuration", 500)


@agent_bp.route("/api/voice/key", methods=["PUT"])
@check_session_validity
@_api_limit
def put_voice_key():
    """Store the OpenAI key the voice session is minted with.

    Separate from any ``openai`` provider key in the model registry on purpose:
    an operator may run their intelligence on Claude or a local model and still
    want OpenAI's ears, and revoking one must not disturb the other.

    Blank is refused rather than read as "clear it", because this route takes
    only a key. Clearing one is the DELETE below, which says so.

    Returns:
        The refreshed configuration. The key is not in it.
    """
    body, error = _json_body()
    if error:
        return error

    api_key = body.get("api_key")
    try:
        data = agent_settings.set_voice_key(api_key)
    except ValueError as exc:
        return _error(str(exc), 400)
    except Exception:
        # logger.error and no traceback: the submitted key is a local in this
        # frame, and str(exc) from a storage or encryption failure can quote the
        # material it choked on, where utils.logging's redaction patterns -- all
        # of which key off a "token=" or "secret:" style label -- do not match it.
        logger.error("Could not store the voice key")
        return _error("Could not store the voice key", 500)
    finally:
        # The plaintext lives no longer than the call it was needed for.
        api_key = None

    logger.info("Voice key stored")
    return _ok({"data": data, "message": "Voice key stored"})


@agent_bp.route("/api/voice/key", methods=["DELETE"])
@check_session_validity
@_api_limit
def delete_voice_key():
    """Remove the stored OpenAI voice key.

    Idempotent: clearing a key that is not there succeeds, because the operator
    asked for no key to be stored and none is. The microphone stops working and
    the rest of the agent is untouched.
    """
    try:
        data = agent_settings.clear_voice_key()
    except Exception:
        logger.exception("Could not clear the voice key")
        return _error("Could not clear the voice key", 500)

    return _ok({"data": data, "message": "Voice key cleared"})


@agent_bp.route("/api/voice/test", methods=["POST"])
@check_session_validity
@_test_limit
def test_voice():
    """Prove the stored key and the configured model can open a session.

    The same rule as every other test route here: a real call, or it is not a
    test. A throwaway session is minted against a placeholder offer and then
    abandoned, which is enough to exercise the credential **and** the model,
    because the vendor validates the key before the offer and the model after
    it.

    Unlike the mint route this does not require ``voice_enabled``: an operator
    has to be able to prove a key works before switching the feature on.

    Returns:
        ``{ok, message, latency_ms, model}`` alongside the refreshed
        configuration, since a passing test updates the key's last use.
    """
    try:
        result = agent_voice.probe()
    except Exception:
        # logger.error and no traceback: the probe path holds the key.
        logger.error("The voice test could not be run")
        return _error("Could not run the voice test", 500)

    message = result.message[:MAX_TEST_ERROR_CHARS]
    if result.ok:
        logger.info("Voice provider passed its test in %sms", result.latency_ms)
    else:
        logger.error("Voice provider failed its test: %s", message)

    return _ok(
        {
            "ok": result.ok,
            "message": message,
            "latency_ms": result.latency_ms,
            "model": result.model,
            "data": agent_settings.get_voice_config(),
        }
    )


@agent_bp.route("/api/voice/transcript", methods=["POST"])
@check_session_validity
@_api_limit
def post_voice_transcript():
    """Record one finalised line of a spoken conversation.

    Every line is kept, including the ones that never became an agent turn.
    A speech model handles plenty of an exchange itself - acknowledgements,
    asking which expiry was meant - and none of that reaches the message list,
    so without this the record of a spoken session would be the subset of it
    that happened to need a tool.

    The row goes to `ag_audit` rather than `ag_message` because it is evidence
    rather than conversation: the speech model paraphrases what it is given, so
    what was said out loud and what the agent wrote are two different records of
    one turn, and flattening them into the same table would lose that.

    Never fails a caller. A line that cannot be recorded is logged; refusing the
    page would stop a conversation over a failed write.
    """
    username = _current_user()
    if not username:
        return _error("Not authenticated", 401)

    body, error = _json_body()
    if error:
        return error

    role = "agent" if str(body.get("role") or "") == "agent" else "trader"
    text = str(body.get("text") or "").strip()
    if not text:
        return _ok({"data": {"recorded": False}})

    conversation_id = body.get("conversation_id")
    try:
        conversation_id = int(conversation_id) if conversation_id is not None else None
    except (TypeError, ValueError):
        conversation_id = None

    # A spoken session that never needs the agent still happened, and until now
    # it left no thread: a conversation was only created when a question
    # delegated, so an exchange the speech model handled itself lived in
    # `ag_audit` and nowhere an operator could find it. The first line of a
    # session opens the thread, so every spoken session has somewhere to be.
    if conversation_id is None:
        created, error = agent_db.create_conversation(
            username, title=text[:60], surface=tools_module.SURFACE_VOICE
        )
        if created:
            conversation_id = created.get("id")
        else:
            logger.warning("Could not open a conversation for a spoken line: %s", error)

    audit.record_transcript(
        role,
        text,
        conversation_id=conversation_id,
        run_id=str(body.get("run_id") or "") or None,
    )
    return _ok({"data": {"recorded": True, "conversation_id": conversation_id}})


@agent_bp.route("/api/voice/approve", methods=["POST"])
@check_session_validity
@_api_limit
def post_voice_approve():
    """Decide whether one spoken utterance approves one paused run.

    **The decision is made here, not in the browser.** The page reports what it
    heard and which run it heard it against; everything that decides - that
    order tools are reachable on the voice surface, that a run really is
    waiting, that the window is still open, and whether the words are the
    configured phrase - is read from stored settings and from a registry the
    page cannot write.

    This is not what stands between a sentence and a broker. The risk guard
    inside the tool body runs after any approval and reads no prompt, and it is
    still the control. This narrows a different hazard: a word said out loud in
    a room that contains other people, and a page that could otherwise decide
    for itself what counted as that word.

    An approval consumes the window, so the same utterance cannot approve the
    same run twice. Approving the run itself remains `/chat/confirm`, which is
    the same route the on-screen card uses.

    Returns:
        ``{"approved": bool, "reason": str}``. A refusal is a 200 carrying
        `approved: false` and a reason, because "that was not the phrase" is an
        ordinary outcome of a trader talking near a pending order, not an error.
    """
    body, error = _json_body()
    if error:
        return error

    run_id = str(body.get("run_id") or "").strip()
    if not run_id:
        return _error("A run_id is required", 400)

    verdict = agent_voice.judge_approval(run_id, body.get("transcript"))
    return _ok({"data": {"approved": verdict.approved, "reason": verdict.reason}})


@agent_bp.route("/api/voice/session", methods=["POST"])
@check_session_validity
@_stream_limit
def post_voice_session():
    """Exchange the browser's SDP offer for the vendor's answer.

    **The request body is the offer and nothing else.** This route accepts no
    model, no voice, no instructions, no base URL and no other provider
    parameter, by request or by header. The model, the speaker, the persona, the
    order phrase and the endpoint are read from stored settings and module
    constants inside :mod:`services.agent.voice`. A caller can therefore start a
    session or fail to; it can never steer one, and it cannot name the host the
    server posts to.

    The body arrives as ``application/sdp`` text and the answer goes back the
    same way, so the browser can hand it straight to
    ``setRemoteDescription``. Nothing about the audio itself passes through this
    process: the WebRTC connection, once answered, is between the browser and
    the vendor.

    It carries the stream rate limit rather than the settings one. A mint is one
    real upstream call against a billed credential, in the same cost class as
    opening a turn, and a settings-page budget would let a reconnect loop spend
    against the key far faster than a person could.

    Returns:
        The answer SDP with an ``application/sdp`` mimetype, or a JSON error.
    """
    declared = request.content_length
    if declared is not None and declared > MAX_SDP_BYTES:
        return _error("That connection offer is too large", 413)
    request.max_content_length = MAX_SDP_BYTES
    try:
        offer = request.get_data(as_text=True)
    except RequestEntityTooLarge:
        return _error("That connection offer is too large", 413)
    if not offer.strip():
        return _error("A connection offer is required", 400)

    try:
        answer = agent_voice.mint_session(offer)
    except agent_voice.VoiceUnavailable as exc:
        # The message is written for an operator by the voice module and never
        # carries the key or the vendor's raw body, so it is safe to return.
        return _error(str(exc), 400)
    except Exception:
        logger.exception("Could not mint a voice session")
        return _error("Could not start the voice session", 500)

    return Response(answer, mimetype="application/sdp")


# ---------------------------------------------------------------------------
# Conversations
# ---------------------------------------------------------------------------


def _surfaces_arg():
    """The ``surface`` query argument: ``(surfaces or None, None)``, or ``(None, error)``.

    A page that serves more than one surface asks for them together. `/agent`
    answers both typed and spoken questions into the same thread list, and
    listing only one of them hid every spoken session an operator had had.
    """
    requested = [part.strip() for part in (request.args.get("surface") or "").split(",")]
    surfaces = [part for part in requested if part]
    unknown = [part for part in surfaces if part not in agent_db.SURFACES]
    if unknown:
        return None, _error(f"surface must be one of: {', '.join(agent_db.SURFACES)}", 400)
    return surfaces or None, None


@agent_bp.route("/api/conversations/search", methods=["GET"])
@check_session_validity
@_api_limit
def search_conversations():
    """Questions and answers in the signed-in user's chats that contain ``q``, newest first."""
    username = _current_user()
    if not username:
        return _error("Not authenticated", 401)
    surface, error = _surfaces_arg()
    if error:
        return error
    try:
        limit = int(request.args.get("limit", agent_db.SEARCH_LIMIT))
    except (TypeError, ValueError):
        return _error("limit must be a whole number", 400)
    limit = min(max(limit, 1), agent_db.SEARCH_MAX_LIMIT)
    query = request.args.get("q") or ""
    return _ok({"data": agent_db.search_messages(username, query, surface=surface, limit=limit)})


@agent_bp.route("/api/conversations", methods=["GET"])
@check_session_validity
@_api_limit
def list_conversations():
    """The signed-in user's conversations, most recently updated first."""
    username = _current_user()
    if not username:
        return _error("Not authenticated", 401)
    surface, error = _surfaces_arg()
    if error:
        return error

    try:
        limit = min(max(int(request.args.get("limit", 100)), 1), 200)
    except (TypeError, ValueError):
        return _error("limit must be a whole number", 400)

    raw_bot = (request.args.get("bot_id") or "").strip()
    of_bot = None
    if raw_bot == BUILTIN_BOT_PARAM:
        of_bot = agent_db.OfBot(None)
    elif raw_bot:
        if not raw_bot.isdigit():
            return _error(f"bot_id must be a bot's id or {BUILTIN_BOT_PARAM}", 400)
        of_bot = agent_db.OfBot(int(raw_bot))
    opened_on = request.args.get("opened_on")
    if opened_on is not None and opened_on not in agent_db.OPENED_ON:
        return _error(f"opened_on must be one of: {', '.join(agent_db.OPENED_ON)}", 400)

    rows = agent_db.list_conversations(
        username, surface=surface, limit=limit, of_bot=of_bot, opened_on=opened_on
    )
    running = live_turns.running_ids(username)
    queued = agent_db.queued_counts(row["id"] for row in rows)
    return _ok(
        {
            "data": [
                {**row, "running": row["id"] in running, "queued": queued.get(row["id"], 0)}
                for row in rows
            ]
        }
    )


@agent_bp.route("/api/conversations/<int:conversation_id>/model", methods=["PUT"])
@check_session_validity
@_api_limit
def set_conversation_model(conversation_id: int):
    """Move a chat to another model, or back to its bot's with ``model_id`` null.

    409 when the move would leave the engine, or the API models, the
    conversation already runs on.
    """
    username, row, error = _resolve_conversation(conversation_id)
    if error:
        return error
    if row.surface != "chat":
        return _error("Only a chat conversation has a model of its own", 400)
    body, error = _json_body()
    if error:
        return error
    try:
        model_id = bots.checked_model(body.get("model_id"))
    except ValueError as exc:
        return _error(str(exc), 400)
    bot = bots.of_conversation(agent_db.conversation_to_dict(row), username)
    try:
        refusal = engine_chat.move_refusal(
            conversation_id, model_id if model_id is not None else bot.model_id
        )
    except engine_chat.EngineRefusal as exc:
        return _engine_refusal(exc)
    except Exception:
        logger.exception("Could not read the engine of conversation %s", conversation_id)
        return _error("Could not change the conversation's model", 500)
    if refusal is not None:
        return _engine_refusal(refusal)
    updated, message = agent_db.set_conversation_model(conversation_id, username, model_id)
    if updated is None:
        return _error(message or "Could not change the conversation's model", 500)
    _remember_pick(model_id)
    return _ok({"data": updated})


@agent_bp.route("/api/bots", methods=["GET"])
@check_session_validity
@_api_limit
def list_bots():
    """The signed-in user's bots, the built-in one, and the toolkits a bot can be given."""
    username = _current_user()
    if not username:
        return _error("Not authenticated", 401)
    return _ok(
        {
            "data": agent_db.list_bots(username),
            "builtin": bots.payload(None, username),
            "toolkits": [
                {"key": key, "description": description}
                for key, description in bots.toolkit_choices().items()
            ],
        }
    )


@agent_bp.route("/api/bots", methods=["POST"])
@check_session_validity
@_api_limit
def create_bot():
    """Add a bot. A new bot may not trade unless ``may_trade`` says so."""
    username = _current_user()
    if not username:
        return _error("Not authenticated", 401)
    body, error = _json_body()
    if error:
        return error
    if len(agent_db.list_bots(username)) >= bots.MAX_BOTS:
        return _error(f"A user may have at most {bots.MAX_BOTS} bots", 400)
    try:
        values = bots.checked(body, creating=True)
    except ValueError as exc:
        return _error(str(exc), 400)
    created, message = agent_db.create_bot(username, values)
    if created is None:
        return _error(message or "Could not create the bot", 500)
    if created.get("paper"):
        bots.run_the_sandbox()
    agent_events.bots_changed()
    return _ok({"data": created}, 201)


#: The status of each refusal a bot's write can give.
_BOT_WRITE_STATUS = {agent_db.BOT_NOT_FOUND: 404, agent_db.BUILTIN_BOT_STAYS: 409}


@agent_bp.route("/api/bots/<bot_ref>", methods=["PATCH"])
@check_session_validity
@_api_limit
def update_bot(bot_ref: str) -> ResponseReturnValue:
    """Change the fields of a bot the body names: an id, or ``builtin``."""
    username = _current_user()
    if not username:
        return _error("Not authenticated", 401)
    bot_id, error = _bot_of_ref(username, bot_ref)
    if error:
        return error
    body, error = _json_body()
    if error:
        return error
    try:
        values = bots.checked(body, creating=False)
    except ValueError as exc:
        return _error(str(exc), 400)
    updated, message = agent_db.update_bot(bot_id, username, values, journal=bot_history.changes)
    if updated is None:
        return _error(
            message or "Could not update the bot", _BOT_WRITE_STATUS.get(message or "", 500)
        )
    if updated.get("paper"):
        bots.run_the_sandbox()
    turn_context.release(username, memory.owner_bot(bot_id))
    agent_events.bots_changed()
    return _ok({"data": updated})


@agent_bp.route("/api/bots/<bot_ref>/changes", methods=["GET"])
@check_session_validity
@_api_limit
def bot_changes(bot_ref: str) -> ResponseReturnValue:
    """The bot's latest changes, newest first, with earlier instructions to put back."""
    username = _current_user()
    if not username:
        return _error("Not authenticated", 401)
    bot_id, error = _bot_of_ref(username, bot_ref)
    if error:
        return error
    changes = agent_db.bot_changes(username, memory.owner_bot(bot_id))
    if changes is None:
        return _error("Could not read the bot's history", 500)
    return _ok({"data": changes})


@agent_bp.route("/api/bots/<bot_ref>", methods=["DELETE"])
@check_session_validity
@_api_limit
def delete_bot(bot_ref: str) -> ResponseReturnValue:
    """Delete a bot. Its conversations stay, under the built-in bot, which stays."""
    username = _current_user()
    if not username:
        return _error("Not authenticated", 401)
    bot_id, error = _bot_of_ref(username, bot_ref)
    if error:
        return error
    if bot_id is None:
        return _error(agent_db.BUILTIN_BOT_STAYS, 409)
    removed, message = agent_db.delete_bot(bot_id, username)
    if not removed:
        return _error(
            message or "Could not delete the bot", _BOT_WRITE_STATUS.get(message or "", 500)
        )
    agent_events.bots_changed()
    agent_events.inbox_changed()
    return _ok({"message": "Bot deleted"})


def _bot_of_ref(username: str, bot_ref: str) -> tuple[int | None, ResponseReturnValue | None]:
    """``(bot_id, error_response)`` for the bot a route names: an id, or ``builtin`` (None).

    Raises:
        bots.BotUnreadable: The bot could not be read; the blueprint answers 503.
    """
    try:
        bot_id = bots.of_ref(bot_ref)
    except ValueError:
        return None, _error(agent_db.BOT_NOT_FOUND, 404)
    if bots.by_id(bot_id, username) is None:
        return None, _error(agent_db.BOT_NOT_FOUND, 404)
    return bot_id, None


def _memory_owner(username: str, bot_ref: str):
    """``(bot_key, error_response)`` for a bot named in a memory route: an id, or ``builtin``."""
    bot_id, error = _bot_of_ref(username, bot_ref)
    return (None, error) if error else (memory.owner_bot(bot_id), None)


def _memory_payload(state: agent_db.MemoryState) -> dict:
    return {
        "notes": state.notes,
        "revision": state.revision,
        "lines": len([line for line in state.notes.splitlines() if line.strip()]),
        "bytes": memory.byte_size(state.notes),
        "archived": len([line for line in state.archive.splitlines() if line.strip()]),
        "forgotten": memory.forgotten(state),
        "max_lines": memory.MAX_LINES,
        "max_bytes": memory.MAX_BYTES,
    }


def _expected_revision(body: dict):
    revision = body.get("revision")
    if isinstance(revision, bool) or not isinstance(revision, int) or revision < 0:
        return None, _error("revision must be the revision the memory was read at", 400)
    return revision, None


def _memory_write_error(message: str | None):
    if message in (agent_db.MEMORY_CHANGED, agent_db.MEMORY_NOT_LATEST):
        return _error(message, 409)
    if message == agent_db.MEMORY_CHANGE_NOT_FOUND:
        return _error(message, 404)
    return _error(message or "Could not save the memory", 500)


@agent_bp.route("/api/bots/<bot_ref>/journal", methods=["GET"])
@check_session_validity
@_api_limit
def get_bot_journal(bot_ref: str):
    """What a bot did on one IST day (``?day=YYYY-MM-DD``, today by default)."""
    username = _current_user()
    if not username:
        return _error("Not authenticated", 401)
    bot_id, error = _bot_of_ref(username, bot_ref)
    if error:
        return error
    day = journal.parse_day(request.args.get("day"))
    if day is None:
        return _error("day must be a date no later than today, as YYYY-MM-DD", 400)
    found = journal.read(username, bot_id, day)
    if found is None:
        return _error("Could not read the journal", 500)
    return _ok({"data": journal.to_dict(found)})


@agent_bp.route("/api/bots/<bot_ref>/memory", methods=["GET"])
@check_session_validity
@_api_limit
def get_bot_memory(bot_ref: str):
    """A bot's memory, ``builtin`` for the built-in bot's."""
    username = _current_user()
    if not username:
        return _error("Not authenticated", 401)
    bot_key, error = _memory_owner(username, bot_ref)
    if error:
        return error
    state = agent_db.read_memory(username, bot_key)
    if state is None:
        return _error("Could not read the memory", 500)
    return _ok({"data": _memory_payload(state)})


@agent_bp.route("/api/bots/<bot_ref>/memory", methods=["PUT"])
@check_session_validity
@_api_limit
def put_bot_memory(bot_ref: str):
    """Replace a bot's notes with the trader's own text, if nothing changed them since it was read.

    An optional ``forgotten`` list drops phrases the bot was told to forget, so
    searches of past chats find them again.
    """
    username = _current_user()
    if not username:
        return _error("Not authenticated", 401)
    bot_key, error = _memory_owner(username, bot_ref)
    if error:
        return error
    body, error = _json_body()
    if error:
        return error
    revision, error = _expected_revision(body)
    if error:
        return error
    if not isinstance(body.get("notes"), str):
        return _error("notes must be text", 400)
    try:
        notes = memory.person_edit(body["notes"])
    except memory.MemoryRefusal as refusal:
        return _error(str(refusal), 400)
    current = agent_db.read_memory(username, bot_key)
    if current is None:
        return _error("Could not read the memory", 500)
    forgotten, dropped = current.forgotten, []
    if "forgotten" in body:
        try:
            forgotten, dropped = memory.person_forgotten(current, body["forgotten"])
        except memory.MemoryRefusal as refusal:
            return _error(str(refusal), 400)
    only_unforgot = dropped and notes == current.notes
    stored, message = agent_db.write_memory(
        username,
        bot_key,
        replace(current, notes=notes, forgotten=forgotten),
        expected_revision=revision,
        actor="person",
        summary=(
            "Stopped forgetting " + ", ".join(repr(phrase) for phrase in dropped)
            if only_unforgot
            else "Edited by you"
        ),
    )
    if stored is None:
        return _memory_write_error(message)
    turn_context.release(username, bot_key)
    return _ok({"data": _memory_payload(stored)})


@agent_bp.route("/api/bots/<bot_ref>/memory/changes", methods=["GET"])
@check_session_validity
@_api_limit
def get_bot_memory_changes(bot_ref: str):
    """A bot's memory writes, newest first."""
    username = _current_user()
    if not username:
        return _error("Not authenticated", 401)
    bot_key, error = _memory_owner(username, bot_ref)
    if error:
        return error
    changes = agent_db.memory_changes(username, bot_key)
    if changes is None:
        return _error("Could not read the memory's history", 500)
    return _ok({"data": changes})


@agent_bp.route("/api/bots/<bot_ref>/memory/changes/<int:change_id>/undo", methods=["POST"])
@check_session_validity
@_api_limit
def undo_bot_memory_change(bot_ref: str, change_id: int):
    """Put a bot's memory back as it was before its latest change."""
    username = _current_user()
    if not username:
        return _error("Not authenticated", 401)
    bot_key, error = _memory_owner(username, bot_ref)
    if error:
        return error
    body, error = _json_body()
    if error:
        return error
    revision, error = _expected_revision(body)
    if error:
        return error
    stored, message = agent_db.undo_memory_change(
        username, bot_key, change_id, expected_revision=revision
    )
    if stored is None:
        return _memory_write_error(message)
    turn_context.release(username, bot_key)
    return _ok({"data": _memory_payload(stored)})


def _skills_payload(username: str, bot_key: int):
    skills = agent_db.list_learned_skills(username, bot_key)
    if skills is None:
        return _error("Could not read the skills", 500)
    return _ok(
        {
            "data": [
                {
                    "name": skill.name,
                    "description": skill.description,
                    "body": skill.body,
                    "revision": skill.revision,
                    "enabled": skill.enabled,
                }
                for skill in skills
            ]
        }
    )


def _skill_write_error(message: str | None):
    if message in (agent_db.SKILL_CHANGED, agent_db.SKILL_NOT_LATEST):
        return _error(message, 409)
    if message == agent_db.SKILL_CHANGE_NOT_FOUND:
        return _error(message, 404)
    return _error(message or "Could not save the skill", 500)


@agent_bp.route("/api/bots/<bot_ref>/skills", methods=["GET"])
@check_session_validity
@_api_limit
def get_bot_skills(bot_ref: str):
    """The skills a bot learned, ``builtin`` for the built-in bot's."""
    username = _current_user()
    if not username:
        return _error("Not authenticated", 401)
    bot_key, error = _memory_owner(username, bot_ref)
    if error:
        return error
    return _skills_payload(username, bot_key)


@agent_bp.route("/api/bots/<bot_ref>/skills/<name>", methods=["DELETE"])
@check_session_validity
@_api_limit
def delete_bot_skill(bot_ref: str, name: str):
    """Delete one of a bot's skills, at the ``revision`` the trader saw."""
    username = _current_user()
    if not username:
        return _error("Not authenticated", 401)
    bot_key, error = _memory_owner(username, bot_ref)
    if error:
        return error
    body, error = _json_body()
    if error:
        return error
    revision = body.get("revision")
    if isinstance(revision, bool) or not isinstance(revision, int) or revision < 1:
        return _error("revision must be the revision the skill was read at", 400)
    stored, message = agent_db.write_learned_skill(
        username,
        bot_key,
        name,
        None,
        expected_revision=revision,
        actor="person",
        summary=f"Deleted {name}",
    )
    if not stored:
        return _skill_write_error(message)
    turn_context.release(username, bot_key)
    return _skills_payload(username, bot_key)


@agent_bp.route("/api/bots/<bot_ref>/skills/changes", methods=["GET"])
@check_session_validity
@_api_limit
def bot_skill_changes(bot_ref: str):
    """A bot's latest 50 skill writes, newest first."""
    username = _current_user()
    if not username:
        return _error("Not authenticated", 401)
    bot_key, error = _memory_owner(username, bot_ref)
    if error:
        return error
    changes = agent_db.skill_changes(username, bot_key)
    if changes is None:
        return _error("Could not read the skills' history", 500)
    return _ok({"data": changes})


@agent_bp.route("/api/bots/<bot_ref>/skills/changes/<int:change_id>/undo", methods=["POST"])
@check_session_validity
@_api_limit
def undo_bot_skill_change(bot_ref: str, change_id: int):
    """Put back the skill a bot's latest skill write changed."""
    username = _current_user()
    if not username:
        return _error("Not authenticated", 401)
    bot_key, error = _memory_owner(username, bot_ref)
    if error:
        return error
    undone, message = agent_db.undo_skill_change(username, bot_key, change_id)
    if not undone:
        return _skill_write_error(message)
    turn_context.release(username, bot_key)
    return _skills_payload(username, bot_key)


@agent_bp.route("/api/bots/<bot_ref>/skills/<name>", methods=["PATCH"])
@check_session_validity
@_api_limit
def switch_bot_skill(bot_ref: str, name: str) -> ResponseReturnValue:
    """Turn one of a bot's learned skills on or off: ``{"enabled": bool}``."""
    username = _current_user()
    if not username:
        return _error("Not authenticated", 401)
    bot_key, error = _memory_owner(username, bot_ref)
    if error:
        return error
    body, error = _json_body()
    if error:
        return error
    enabled = body.get("enabled")
    if not isinstance(enabled, bool):
        return _error("enabled must be true or false", 400)
    switched = agent_db.set_learned_skill_enabled(username, bot_key, name, enabled)
    if switched is None:
        return _error("Could not switch the skill", 500)
    if not switched:
        return _error("This bot has no skill with that name", 404)
    turn_context.release(username, bot_key)
    return _skills_payload(username, bot_key)


def _skills_bot(username: str, bot_ref: str) -> tuple[bots.Bot | None, Any]:
    """``(bot, error_response)`` for a bot named in a skills route: an id, or ``builtin``."""
    try:
        found = bots.by_id(bots.of_ref(bot_ref), username)
    except ValueError:
        found = None
    except bots.BotUnreadable:
        return None, _error("Could not read the bot", 500)
    if found is None:
        return None, _error(agent_db.BOT_NOT_FOUND, 404)
    return found, None


def _skill_listing(bot: bots.Bot) -> ResponseReturnValue:
    try:
        return _ok({"data": skill_switches.listing(bot)})
    except RuntimeError:
        logger.exception("Could not list the skills of bot %s", bot.id)
        return _error("Could not read the skills", 500)


@agent_bp.route("/api/bots/<bot_ref>/skills-on", methods=["GET"])
@check_session_validity
@_api_limit
def bot_skill_switches(bot_ref: str) -> ResponseReturnValue:
    """Every skill, whether it is on for the bot, and what each costs a message."""
    username = _current_user()
    if not username:
        return _error("Not authenticated", 401)
    bot, error = _skills_bot(username, bot_ref)
    if bot is None:
        return error
    return _skill_listing(bot)


@agent_bp.route("/api/bots/<bot_ref>/skills-on", methods=["PUT"])
@check_session_validity
@_api_limit
def set_bot_skill_switches(bot_ref: str) -> ResponseReturnValue:
    """Turn on exactly the skills ``{"skills": [names]}`` names for the bot."""
    username = _current_user()
    if not username:
        return _error("Not authenticated", 401)
    bot, error = _skills_bot(username, bot_ref)
    if bot is None:
        return error
    body, error = _json_body()
    if error:
        return error
    if "skills" not in body:
        return _error("skills is required: the names to turn on", 400)
    try:
        bots.set_skills(bot.id, username, body["skills"])
    except ValueError as exc:
        return _error(str(exc), 400)
    turn_context.release(username, memory.owner_bot(bot.id))
    agent_events.bots_changed()
    refreshed, error = _skills_bot(username, bot_ref)
    if refreshed is None:
        return error
    return _skill_listing(refreshed)


#: Largest upload body: a pack unpacks to at most 1 MB, so its zip is smaller.
MAX_SKILL_UPLOAD_BYTES = 2_000_000


def _uploaded_pack() -> tuple[str, bytes, ResponseReturnValue | None]:
    """``(file_name, data, error_response)`` for the pack in the request body."""
    file_name = request.args.get("file", "")
    declared = request.content_length
    too_large = _error(f"A skill file is at most {MAX_SKILL_UPLOAD_BYTES // 1_000_000} MB", 413)
    if declared is not None and declared > MAX_SKILL_UPLOAD_BYTES:
        return "", b"", too_large
    request.max_content_length = MAX_SKILL_UPLOAD_BYTES
    try:
        data = request.get_data(cache=False)
    except RequestEntityTooLarge:
        return "", b"", too_large
    if not data:
        return "", b"", _error("Choose a .zip of the skill folder, or its SKILL.md.", 400)
    return file_name, data, None


def _stored_upload(replacing: str | None) -> ResponseReturnValue:
    file_name, data, error = _uploaded_pack()
    if error:
        return error
    try:
        stored = skill_switches.upload(file_name, data, replacing=replacing)
    except skill_uploads.UploadRefused as refusal:
        return _error(str(refusal), 400, {"kind": "input"})
    except RuntimeError:
        logger.exception("Could not store an uploaded skill")
        return _error("Could not save the skill. Try again.", 500)
    agent_events.bots_changed()
    return _ok({"data": stored}, 200 if replacing else 201)


@agent_bp.route("/api/skills/uploaded", methods=["POST"])
@check_session_validity
@_api_limit
def upload_skill() -> ResponseReturnValue:
    """Add a skill pack: the body is a .zip or a SKILL.md, ``?file=`` its name. Off for every bot."""
    if not _current_user():
        return _error("Not authenticated", 401)
    return _stored_upload(None)


@agent_bp.route("/api/skills/uploaded/<name>", methods=["PUT"])
@check_session_validity
@_api_limit
def replace_skill(name: str) -> ResponseReturnValue:
    """Replace an uploaded skill with the pack in the body; every bot's switch stays."""
    if not _current_user():
        return _error("Not authenticated", 401)
    return _stored_upload(name)


@agent_bp.route("/api/skills/uploaded/<name>", methods=["GET"])
@check_session_validity
@_api_limit
def uploaded_skill_files(name: str) -> ResponseReturnValue:
    """An uploaded skill with the text of each of its files."""
    if not _current_user():
        return _error("Not authenticated", 401)
    try:
        stored = agent_db.get_uploaded_skill(name)
    except Exception:
        logger.exception("Could not read the uploaded skill %s", name)
        return _error("Could not read the skill", 500)
    if stored is None:
        return _error(agent_db.UPLOADED_SKILL_NOT_FOUND, 404)
    return _ok({"data": stored})


@agent_bp.route("/api/skills/uploaded/<name>/download", methods=["GET"])
@check_session_validity
@_api_limit
def download_skill(name: str) -> ResponseReturnValue:
    """An uploaded skill as a zip, one folder named after it."""
    if not _current_user():
        return _error("Not authenticated", 401)
    try:
        stored = agent_db.get_uploaded_skill(name)
    except Exception:
        logger.exception("Could not read the uploaded skill %s", name)
        return _error("Could not read the skill", 500)
    if stored is None:
        return _error(agent_db.UPLOADED_SKILL_NOT_FOUND, 404)
    response = Response(
        skill_uploads.zipped(stored["files"], stored["name"]), mimetype="application/zip"
    )
    response.headers["Content-Disposition"] = f'attachment; filename="{stored["name"]}.zip"'
    response.headers["Cache-Control"] = "no-store"
    return response


@agent_bp.route("/api/skills/uploaded/<name>", methods=["DELETE"])
@check_session_validity
@_api_limit
def delete_skill(name: str) -> ResponseReturnValue:
    """Delete an uploaded skill; it goes off for every bot in the same write."""
    if not _current_user():
        return _error("Not authenticated", 401)
    deleted = agent_db.delete_uploaded_skill(name)
    if deleted is None:
        return _error("Could not delete the skill", 500)
    if not deleted:
        return _error(agent_db.UPLOADED_SKILL_NOT_FOUND, 404)
    agent_events.bots_changed()
    return _ok()


@agent_bp.route("/api/conversations", methods=["POST"])
@check_session_validity
@_api_limit
def create_conversation():
    """Open a conversation on one surface, under the bot ``bot_id`` names on chat.

    A conversation opened on the chart surface is the built-in bot's chat, opened
    on trading. Optional: ``/chat/stream`` creates one when the request names
    none, so the first message of a new conversation is a single round trip.
    """
    username = _current_user()
    if not username:
        return _error("Not authenticated", 401)

    body, error = _json_body()
    if error:
        return error

    surface = str(body.get("surface") or "chat").strip().lower()
    if surface not in agent_db.SURFACES:
        return _error(f"surface must be one of: {', '.join(agent_db.SURFACES)}", 400)
    title = str(body.get("title") or "").strip()[:300] or None
    bot, error = _named_bot(username, body.get("bot_id"))
    if error:
        return error
    if bot.id is not None and surface == tools_module.SURFACE_CHART:
        return _error(TRADING_PANEL_BOT, 400)
    if bot.id is not None and surface != "chat":
        return _error("Only a chat conversation belongs to a bot", 400)

    created, message = agent_db.create_conversation(
        username, title=title, surface=surface, bot_id=bot.id
    )
    if created is None:
        return _error(message or "Could not create the conversation", 500)
    return _ok({"data": created}, 201)


@agent_bp.route("/api/conversations/<int:conversation_id>", methods=["GET"])
@check_session_validity
@_api_limit
def get_conversation(conversation_id: int):
    """One conversation and its messages, oldest first.

    ``through`` names an older message to reach back to, as a search result
    opens the chat on it. ``has_turns`` tells whether a model was asked or
    answered in it at all, past the newest messages sent.
    """
    username, row, error = _resolve_conversation(conversation_id)
    if error:
        return error
    raw_through = (request.args.get("through") or "").strip()
    if raw_through and not raw_through.isdigit():
        return _error("through must be a message id", 400)
    through = int(raw_through) if raw_through else None

    engine_kind = agent_db.conversation_engine_kinds([conversation_id]).get(conversation_id)
    messages, running = live_turns.read_settled(
        conversation_id,
        username,
        lambda: agent_db.list_messages(conversation_id, through=through),
    )
    return _ok(
        {
            "data": {
                **agent_db.conversation_to_dict(row, engine_kind),
                "running": running,
                "has_turns": agent_engines_db.has_turns(conversation_id),
            },
            "messages": messages,
            "open_requests": agent_db.open_items_in(conversation_id, username),
        }
    )


ALL_BOTS = "all"


def _listed_routines(username: str, bot_ref: str):
    """``(routines, error_response)`` for a listing route: one bot's, or every bot's for ``all``."""
    if bot_ref == ALL_BOTS:
        found = agent_db.list_user_routines(username)
    else:
        bot_id, error = _bot_of_ref(username, bot_ref)
        if error:
            return None, error
        found = agent_db.list_routines(username, bot_id)
    if found is None:
        return None, _error("Could not read the routines. Reload the page to try again.", 500)
    return found, None


def _utc_iso(moment: datetime) -> str:
    return moment.replace(tzinfo=UTC).isoformat()


def _routine_view(routine: dict, username: str) -> dict:
    """A routine with its trigger in words, its next runs, its AI runs today and its newest run.

    ``next_runs`` are the runs the clock will start, or for a routine that is
    off the runs it would start if turned on now; ``next_at`` is the first
    while it is on. ``done`` marks a one-time routine that is off after its
    time, ``waiting`` one still on after its time whose run has yet to start,
    and ``runs_per_day`` is how often a scheduled one comes due on a day it runs.
    ``queued`` is what its run waits for: a free background slot, with how
    many wait ahead of it, or the trader's answer to a request its running
    turn made (``ahead`` null); null when it waits for neither.
    ``reports_apart`` marks one whose results go to its own results chat
    whatever it chose: a webhook or event routine, or one that runs more often
    than every 15 minutes.
    """
    now = routines.utcnow()
    used = routine_limits.runs_today(routine["id"], now)
    upcoming = routines.next_times(
        routine, now, routines.PREVIEW_TIMES, as_if_on=True, used_today=lambda: used or 0
    )
    newest = agent_db.routine_runs(routine["id"], username, limit=1) or []
    return {
        **routine,
        "described": routines.described(routine),
        "next_at": _utc_iso(upcoming[0]) if routine["enabled"] and upcoming else None,
        "next_runs": [_utc_iso(moment) for moment in upcoming],
        "done": routines.done(routine, now),
        "waiting": routines.waiting(routine, now),
        "runs_per_day": routines.runs_per_day(routine),
        "reports_apart": reports.reports_apart(routine),
        "ai_runs_today": used,
        "last_run": newest[0] if newest else None,
        "queued": routines.waiting_line(routine["id"], username),
    }


def _routine_body() -> dict:
    body = request.get_json(silent=True)
    return body if isinstance(body, dict) else {}


@agent_bp.route("/api/routines/preview", methods=["POST"])
@check_session_validity
@_api_limit
def preview_routine_schedule():
    """A schedule before it is saved: ``{schedule}``, in words or as fields.

    Answers the stored form, the rule in words, the next three times and the
    most times it comes due on one day, or 400 with what is accepted.
    """
    username = _current_user()
    if not username:
        return _error("Not authenticated", 401)
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return _error("Send the schedule as a JSON object: {schedule}.", 400)
    try:
        found = routines.preview(body.get("schedule"))
    except routines.RoutineRefusal as refusal:
        return _error(str(refusal), 400)
    return _ok(
        {
            "data": {
                "schedule": found.schedule.to_dict(),
                "described": found.described,
                "next": [_utc_iso(moment) for moment in found.upcoming],
                "runs_per_day": found.runs_per_day,
            }
        }
    )


@agent_bp.route("/api/bots/<bot_ref>/routines", methods=["GET"])
@check_session_validity
@_api_limit
def list_bot_routines(bot_ref: str):
    """A bot's routines, ``builtin`` for the built-in bot's and ``all`` for every bot's."""
    username = _current_user()
    if not username:
        return _error("Not authenticated", 401)
    found, error = _listed_routines(username, bot_ref)
    if error:
        return error
    every_bot = bot_ref == ALL_BOTS
    bot_id = None if every_bot else bots.of_ref(bot_ref)
    return _ok(
        {
            "data": [_routine_view(routine, username) for routine in found or []],
            "automations": automation_switches.switches(username, bot_id, every_bot=every_bot),
        }
    )


SWITCH_MUST_BE_BOOL = "{field} must be true or false"


def _switch_body(field: str) -> tuple[bool, ResponseReturnValue | None]:
    """``(value, error_response)`` for a body that sets one switch, true or false only."""
    body, error = _json_body()
    if error:
        return False, error
    value = body.get(field)
    if not isinstance(value, bool):
        return False, _error(SWITCH_MUST_BE_BOOL.format(field=field), 400)
    return value, None


def _bot_scope(username: str, bot_ref: str) -> tuple[int | None, bool, ResponseReturnValue | None]:
    """``(bot_id, every_bot, error_response)`` for a bot named in a route, or ``all``."""
    if bot_ref == ALL_BOTS:
        return None, True, None
    bot_id, error = _bot_of_ref(username, bot_ref)
    return bot_id, False, error


@agent_bp.route("/api/bots/<bot_ref>/automations", methods=["GET"])
@check_session_validity
@_api_limit
def bot_automations(bot_ref: str) -> ResponseReturnValue:
    """Pause all, and "Automations on" for a bot, or for every bot with ``all``."""
    username = _current_user()
    if not username:
        return _error("Not authenticated", 401)
    bot_id, every_bot, error = _bot_scope(username, bot_ref)
    if error:
        return error
    found = automation_switches.switches(username, bot_id, every_bot=every_bot)
    if found is None:
        return _error("Could not read the automation switches. Reload the page to try again.", 500)
    return _ok({"data": found})


@agent_bp.route("/api/bots/<bot_ref>/automations", methods=["PATCH"])
@check_session_validity
@_api_limit
def switch_bot_automations(bot_ref: str) -> ResponseReturnValue:
    """Turn a bot's automations on or off: ``{"on": bool}``; each routine keeps its own switch."""
    username = _current_user()
    if not username:
        return _error("Not authenticated", 401)
    on, error = _switch_body("on")
    if error:
        return error
    bot_id, error = _bot_of_ref(username, bot_ref)
    if error:
        return error
    refusal = automation_switches.set_bot(username, bot_id, on)
    if refusal:
        return _error(refusal, 404 if refusal == agent_db.BOT_NOT_FOUND else 500)
    return _ok({"data": {"on": on}})


@agent_bp.route("/api/automations/pause", methods=["GET"])
@check_session_validity
@_api_limit
def automations_pause() -> ResponseReturnValue:
    """Whether Pause all holds every bot's automations."""
    if not _current_user():
        return _error("Not authenticated", 401)
    return _ok({"data": {"paused": agent_db.automations_paused()}})


@agent_bp.route("/api/automations/pause", methods=["PUT"])
@check_session_validity
@_api_limit
def set_automations_pause() -> ResponseReturnValue:
    """Pause every bot's automations, or resume them: ``{"paused": bool}``."""
    if not _current_user():
        return _error("Not authenticated", 401)
    paused, error = _switch_body("paused")
    if error:
        return error
    refusal = automation_switches.set_paused_all(paused)
    if refusal:
        return _error(refusal, 500)
    return _ok({"data": {"paused": paused}})


@agent_bp.route("/api/bots/<bot_ref>/watches", methods=["GET"])
@check_session_validity
@_api_limit
def list_bot_watches(bot_ref: str) -> ResponseReturnValue:
    """A bot's watches still on, watching or paused; every bot's with ``all``."""
    username = _current_user()
    if not username:
        return _error("Not authenticated", 401)
    bot_id, every_bot, error = _bot_scope(username, bot_ref)
    if error:
        return error
    found = agent_db.active_watches_of(username, bot_id, every_bot=every_bot)
    if found is None:
        return _error("Could not read the watches. Reload the page to try again.", 500)
    return _ok({"data": found})


@agent_bp.route("/api/bots/<bot_ref>/check-backs", methods=["GET"])
@check_session_validity
@_api_limit
def list_bot_check_backs(bot_ref: str) -> ResponseReturnValue:
    """A bot's check-backs still to come, waiting or paused; every bot's with ``all``."""
    username = _current_user()
    if not username:
        return _error("Not authenticated", 401)
    bot_id, every_bot, error = _bot_scope(username, bot_ref)
    if error:
        return error
    found = agent_db.active_check_backs(username, bot_id, every_bot=every_bot)
    if found is None:
        return _error("Could not read the check-backs. Reload the page to try again.", 500)
    return _ok({"data": found})


def _pause_answer(
    row: dict | None, refusal: str | None, not_found: str, ended: str
) -> ResponseReturnValue:
    if row is not None:
        return _ok({"data": row})
    status = 404 if refusal == not_found else 409 if refusal == ended else 500
    return _error(refusal or "Could not change it. Try again.", status)


@agent_bp.route("/api/watches/<int:watch_id>", methods=["PATCH"])
@check_session_validity
@_api_limit
def pause_watch(watch_id: int) -> ResponseReturnValue:
    """Pause a watch, which is then not checked, or resume it: ``{"paused": bool}``."""
    username = _current_user()
    if not username:
        return _error("Not authenticated", 401)
    paused, error = _switch_body("paused")
    if error:
        return error
    row, refusal = automation_switches.set_watch_paused(watch_id, username, paused)
    return _pause_answer(row, refusal, agent_db.WATCH_NOT_FOUND, agent_db.WATCH_ENDED)


@agent_bp.route("/api/check-backs/<int:check_back_id>", methods=["PATCH"])
@check_session_validity
@_api_limit
def pause_check_back(check_back_id: int) -> ResponseReturnValue:
    """Pause a check-back, which then does not start, or resume it: ``{"paused": bool}``."""
    username = _current_user()
    if not username:
        return _error("Not authenticated", 401)
    paused, error = _switch_body("paused")
    if error:
        return error
    row, refusal = automation_switches.set_check_back_paused(check_back_id, username, paused)
    return _pause_answer(row, refusal, agent_db.CHECK_BACK_NOT_FOUND, agent_db.CHECK_BACK_ENDED)


@agent_bp.route("/api/routines/send-to", methods=["GET"])
@check_session_validity
@_api_limit
def routine_channels():
    """The channels set up now, which a routine's "Also send to" may choose."""
    if not _current_user():
        return _error("Not authenticated", 401)
    return _ok({"data": report_delivery.channels_set_up(_current_user())})


@agent_bp.route("/api/bots/<bot_ref>/routines", methods=["POST"])
@check_session_validity
@_api_limit
def create_bot_routine(bot_ref: str):
    """Make a routine for a bot: ``{name, task, trigger?, schedule or event, enabled?, options?}``.

    ``kind`` is ``ai``, ``code`` or ``check``, with its ``code``, ``check`` and
    ``time_limit``; ``confirm_code``, the code as the trader read it, lets a code
    routine place orders. A webhook routine's answer carries its ``address``, the
    one time it is shown.
    """
    username = _current_user()
    if not username:
        return _error("Not authenticated", 401)
    bot_id, error = _bot_of_ref(username, bot_ref)
    if error:
        return error
    try:
        values = routines.checked(_routine_body(), creating=True, user_id=username)
        routines.check_report_chat(values.get("options") or {}, username, bot_id, {})
    except routines.RoutineRefusal as refusal:
        return _error(str(refusal), 400)
    token = routine_triggers.new_token() if values["trigger"] == "webhook" else None
    if token is not None:
        values["webhook_hash"] = routine_triggers.digest(token)
    made, message = agent_db.create_routine(username, bot_id, _typed_task(values))
    if made is None:
        return _error(message or "Could not store the routine", 400)
    agent_events.routines_changed()
    view = _routine_view(made, username)
    if token is not None:
        view["address"] = routine_triggers.address(token)
    return _ok({"data": view}, 201)


@agent_bp.route("/api/routines/<int:routine_id>", methods=["PATCH"])
@check_session_validity
@_api_limit
def change_routine(routine_id: int):
    """Change a routine's name, task, schedule or event, switch, options, code, check or time limit.

    New code turns Places orders off unless ``confirm_code`` is that code.
    """
    username = _current_user()
    if not username:
        return _error("Not authenticated", 401)
    stored = agent_db.get_routine(routine_id, username)
    if stored is None:
        return _error(agent_db.ROUTINE_NOT_FOUND, 404)
    try:
        values = routines.checked(_routine_body(), creating=False, stored=stored, user_id=username)
        routines.check_report_chat(
            values.get("options") or {},
            username,
            stored.get("bot_id"),
            stored.get("options") or {},
        )
    except routines.RoutineRefusal as refusal:
        return _error(str(refusal), 400)
    changed, message = agent_db.update_routine(
        routine_id, username, _typed_task(values), undoable=True
    )
    if changed is None:
        missing = message == agent_db.ROUTINE_NOT_FOUND
        return _error(message or "Could not change the routine", 404 if missing else 500)
    agent_events.routines_changed()
    return _ok({"data": _routine_view(changed, username)})


@agent_bp.route("/api/routines/<int:routine_id>/undo", methods=["POST"])
@check_session_validity
@_api_limit
def undo_routine_change(routine_id: int):
    """Put a routine back as it was before the Automations page's last change to it."""
    username = _current_user()
    if not username:
        return _error("Not authenticated", 401)
    try:
        restored = routine_undo.undo(routine_id, username)
    except routine_undo.UndoRefusal as refusal:
        return _error(str(refusal), refusal.status)
    agent_events.routines_changed()
    return _ok({"data": _routine_view(restored, username)})


@agent_bp.route("/api/bots/<bot_ref>/routines/calendar", methods=["GET"])
@check_session_validity
@_api_limit
def bot_routines_calendar(bot_ref: str):
    """Where a bot's scheduled routines, or every bot's for ``all``, fall on up to seven IST
    days: ``?start=YYYY-MM-DD&days=7``."""
    username = _current_user()
    if not username:
        return _error("Not authenticated", 401)
    found, error = _listed_routines(username, bot_ref)
    if error:
        return error
    now = routines.utcnow()
    try:
        start, days = routine_calendar.span(
            request.args.get("start"), request.args.get("days", "7"), now
        )
    except routine_calendar.CalendarRefusal as refusal:
        return _error(str(refusal), 400)
    days_found = routine_calendar.days_ahead(found or [], start, days, now)
    return _ok({"data": [day.to_dict() for day in days_found]})


@agent_bp.route("/api/routines/<int:routine_id>", methods=["DELETE"])
@check_session_validity
@_api_limit
def remove_routine(routine_id: int):
    username = _current_user()
    if not username:
        return _error("Not authenticated", 401)
    done, message = agent_db.delete_routine(routine_id, username)
    if not done:
        missing = message == agent_db.ROUTINE_NOT_FOUND
        return _error(message or "Could not delete the routine", 404 if missing else 500)
    inbox.routine_removed(routine_id)
    agent_events.routines_changed()
    return _ok()


@agent_bp.route("/api/routines/<int:routine_id>/address", methods=["POST"])
@check_session_validity
@_api_limit
def replace_routine_address(routine_id: int):
    """Give a webhook routine a new address, shown this once; the old one stops at once."""
    username = _current_user()
    if not username:
        return _error("Not authenticated", 401)
    token = routine_triggers.new_token()
    done, message = agent_db.set_routine_webhook(
        routine_id, username, routine_triggers.digest(token)
    )
    if not done:
        missing = message == agent_db.ROUTINE_NOT_FOUND
        return _error(message or "Could not replace the address", 404 if missing else 400)
    agent_events.routines_changed()
    return _ok({"data": {"address": routine_triggers.address(token)}})


@agent_bp.route("/webhook/<token>", methods=["POST"])
@_webhook_caller_limit
@_routine_address_limit
def routine_webhook(token: str):
    """Start a webhook routine's run. Public and CSRF exempt: the token in the address is the credential.

    An oversized body is refused from its declared length before it is read.
    The answer never waits for the run: 202 when it will start, 200 for a
    delivery already taken, 409 when it was skipped or the routine is paused,
    429 past a limit.
    """
    declared = request.content_length
    if declared is not None and declared > routine_triggers.MAX_BODY_BYTES:
        return jsonify(
            {
                "status": "error",
                "message": f"The body is larger than {routine_triggers.MAX_BODY_BYTES} bytes.",
            }
        ), 413
    body, status = routine_calls.handle_webhook(
        token,
        request.get_data(cache=False),
        request.content_type or "",
        request.headers,
    )
    return jsonify(body), status


@agent_bp.route("/api/routines/<int:routine_id>/run", methods=["POST"])
@check_session_validity
@_stream_limit
def run_routine_now(routine_id: int):
    """Start a routine's run now, outside its schedule: the run, with its chat."""
    username = _current_user()
    if not username:
        return _error("Not authenticated", 401)
    outcome, message = routines.run_now(routine_id, username, start_unattended_turn)
    if outcome is None:
        missing = message == agent_db.ROUTINE_NOT_FOUND
        return _error(message or "Could not start the run", 404 if missing else 409)
    if outcome.busy:
        return _error(outcome.reason or STREAMS_BUSY_MESSAGE, 429, {"kind": "busy"})
    if not outcome.started:
        return _error(outcome.reason, 409)
    newest = agent_db.routine_runs(routine_id, username, limit=1) or []
    return _ok({"data": newest[0] if newest else None})


@agent_bp.route("/api/routines/<int:routine_id>/runs", methods=["GET"])
@check_session_validity
@_api_limit
def list_routine_runs(routine_id: int):
    """A routine's newest runs, newest first."""
    username = _current_user()
    if not username:
        return _error("Not authenticated", 401)
    if agent_db.get_routine(routine_id, username) is None:
        return _error(agent_db.ROUTINE_NOT_FOUND, 404)
    runs = agent_db.routine_runs(routine_id, username)
    if runs is None:
        return _error("Could not read the runs", 500)
    return _ok({"data": runs})


@agent_bp.route("/api/conversations/<int:conversation_id>/check-backs", methods=["GET"])
@check_session_validity
@_api_limit
def list_check_backs(conversation_id: int):
    """The chat's check-backs still waiting, and the ones that failed."""
    username = _current_user()
    if not username:
        return _error("Not authenticated", 401)
    if agent_db.get_conversation(conversation_id, username) is None:
        return _error(NOT_FOUND, 404)
    rows = agent_db.check_backs_of(conversation_id, username)
    if rows is None:
        return _error("Could not read the check-backs", 500)
    return _ok({"data": rows})


@agent_bp.route(
    "/api/conversations/<int:conversation_id>/check-backs/<int:check_back_id>",
    methods=["DELETE"],
)
@check_session_validity
@_api_limit
def cancel_check_back(conversation_id: int, check_back_id: int):
    """Cancel a waiting check-back, or clear a failed one."""
    username = _current_user()
    if not username:
        return _error("Not authenticated", 401)
    done, message = agent_db.cancel_check_back(check_back_id, conversation_id, username)
    if not done:
        missing = message == agent_db.CHECK_BACK_NOT_FOUND
        return _error(message or "Could not cancel the check-back", 404 if missing else 500)
    agent_events.check_backs_changed(conversation_id)
    return _ok()


def _change_send_to(
    model: type[agent_db.AgCheckBack] | type[agent_db.AgWatch], conversation_id: int, row_id: int
):
    """Set where a waiting check-back's or watch's answer is also sent, from the body's
    ``send_to``."""
    username = _current_user()
    if not username:
        return _error("Not authenticated", 401)
    body, error = _json_body()
    if error:
        return error
    if "send_to" not in body:
        return _error(
            "send_to is required: the channels to also send to, or [] for none.",
            400,
            {"kind": "input"},
        )
    try:
        chosen = report_delivery.checked(
            body.get("send_to"), agent_db.send_to_stored(model, row_id, username), username
        )
        places = report_delivery.places_for(chosen, username)
    except report_delivery.SendToRefused as refusal:
        return _error(str(refusal), 400, {"kind": "input"})
    done, message = agent_db.change_send_to(
        model, row_id, conversation_id, username, chosen, places
    )
    if not done:
        missing = message in (agent_db.CHECK_BACK_NOT_FOUND, agent_db.WATCH_NOT_FOUND)
        return _error(message or "Could not change it", 404 if missing else 500)
    if model is agent_db.AgCheckBack:
        agent_events.check_backs_changed(conversation_id)
    else:
        agent_events.watches_changed(conversation_id)
    return _ok({"data": {"send_to": chosen}})


@agent_bp.route(
    "/api/conversations/<int:conversation_id>/check-backs/<int:check_back_id>",
    methods=["PATCH"],
)
@check_session_validity
@_api_limit
def change_check_back(conversation_id: int, check_back_id: int):
    """Change where a waiting check-back's answer is also sent: ``{send_to: [...]}``."""
    return _change_send_to(agent_db.AgCheckBack, conversation_id, check_back_id)


@agent_bp.route(
    "/api/conversations/<int:conversation_id>/watches/<int:watch_id>",
    methods=["PATCH"],
)
@check_session_validity
@_api_limit
def change_watch(conversation_id: int, watch_id: int):
    """Change where a watch's answer is also sent: ``{send_to: [...]}``."""
    return _change_send_to(agent_db.AgWatch, conversation_id, watch_id)


@agent_bp.route("/api/conversations/<int:conversation_id>/watches", methods=["GET"])
@check_session_validity
@_api_limit
def list_watches(conversation_id: int):
    """The chat's watches still watching, and the ones that ended unmet."""
    username = _current_user()
    if not username:
        return _error("Not authenticated", 401)
    if agent_db.get_conversation(conversation_id, username) is None:
        return _error(NOT_FOUND, 404)
    rows = agent_db.watches_of(conversation_id, username)
    if rows is None:
        return _error("Could not read the watches", 500)
    return _ok({"data": rows})


@agent_bp.route(
    "/api/conversations/<int:conversation_id>/watches/<int:watch_id>",
    methods=["DELETE"],
)
@check_session_validity
@_api_limit
def cancel_watch(conversation_id: int, watch_id: int):
    """Stop a watch, or clear one that ended unmet."""
    username = _current_user()
    if not username:
        return _error("Not authenticated", 401)
    done, message = agent_db.cancel_watch(watch_id, conversation_id, username)
    if not done:
        missing = message == agent_db.WATCH_NOT_FOUND
        return _error(message or "Could not cancel the watch", 404 if missing else 500)
    agent_events.watches_changed(conversation_id)
    return _ok()


@agent_bp.route("/api/inbox", methods=["GET"])
@check_session_validity
@_api_limit
def inbox_list():
    """What waits on the trader now, newest first, and how many items are open."""
    username = _current_user()
    if not username:
        return _error("Not authenticated", 401)
    listed = agent_db.inbox_of(username)
    if listed is None:
        return _error("Could not read the inbox", 500)
    return _ok({"data": {"rows": listed.rows, "count": listed.count}})


@agent_bp.route("/api/inbox/<int:item_id>/answer", methods=["POST"])
@check_session_validity
@_api_limit
def inbox_answer(item_id: int):
    """Answer an item in place, through the same gate and path as the chat.

    Body: ``{"decision": "approve" | "reject", "note"?: str}`` for an approval;
    ``{"text": str, "trading_enabled"?: bool}`` for a question, the trader's
    answer as the chat's question card writes it. The answer trades only when
    the turn that asked the question did, as its card says: ``trading_enabled``
    may turn trading off, never on. ``{"turn_on": bool, "bot_id"?: int | None}``
    for the skills offer. 404 for an item not the trader's, 409 for one already
    settled or an approval that lacks an argument, 503 when the items could not
    be read.
    """
    username = _current_user()
    if not username:
        return _error("Not authenticated", 401)
    body, error = _json_body()
    if error:
        return error
    note = body.get("note")
    if note is not None and not isinstance(note, str):
        return _error("note must be text", 400, {"kind": "input"})
    trading = body.get("trading_enabled", False)
    if not isinstance(trading, bool):
        return _error("trading_enabled must be true or false", 400, {"kind": "input"})
    try:
        item = inbox.check(username, item_id)
        if item["kind"] == "approval":
            decision = body.get("decision")
            if decision not in ("approve", "reject"):
                return _error('decision must be "approve" or "reject"', 400, {"kind": "input"})
            inbox.check(username, item_id, approve=decision == "approve")
            return _answer_approval(username, item, decision == "approve", note)
        if item["kind"] == "question":
            text = body.get("text")
            if not isinstance(text, str) or not text.strip():
                return _error("text is the answer, and it is required", 400, {"kind": "input"})
            if len(text) > MAX_MESSAGE_CHARS:
                return _error(f"An answer may be at most {MAX_MESSAGE_CHARS} characters", 400)
            asked_trading = (item.get("card") or {}).get("trading") is True
            return _answer_question(username, item, text.strip(), trading and asked_trading)
        if item["kind"] == skills_offer.KIND:
            return _answer_offer(username, item, body)
    except inbox.Refused as refused:
        return _error(refused.message, refused.status, {"kind": "input"})
    return _error(inbox.NOT_ANSWERED_HERE, 409, {"kind": "input"})


def _answer_offer(username: str, item: dict, body: dict) -> ResponseReturnValue:
    """Turn the offered skills on for the bot the trader chose, or not now; settled either way."""
    turn_on = body.get("turn_on")
    if not isinstance(turn_on, bool):
        return _error("turn_on must be true or false", 400, {"kind": "input"})
    try:
        answer = skills_offer.planned(username, item, turn_on, body.get("bot_id"))
    except ValueError as exc:
        return _error(str(exc), 400, {"kind": "input"})
    except bots.BotUnreadable:
        return _error("Could not read the bot", 500)
    by = "trader" if turn_on else "dismissed"
    if not agent_db.settle_inbox_item(int(item["id"]), by, answer.outcome):
        return _error(inbox.NOT_OPEN, 409, {"kind": "input"})
    try:
        skills_offer.carry_out(username, answer)
    except ValueError as exc:
        inbox.release(int(item["id"]))
        return _error(str(exc), 500)
    agent_events.inbox_changed()
    if answer.skills:
        turn_context.release(username, memory.owner_bot(answer.bot_id))
        agent_events.bots_changed()
    return _ok({"data": {"settled": True, "outcome": answer.outcome}})


def _answer_approval(username: str, item: dict, approve: bool, note: str | None):
    card = item.get("card") or {}
    if card.get("source") == "engine":
        inbox.answer_engine(
            username, str(item["run_id"]), str(item["request_id"]), allow=approve, note=note
        )
        return _ok({"data": {"settled": True}})
    body = {
        "run_id": item["run_id"],
        "session_id": card.get("session_id"),
        "conversation_id": item["conversation_id"],
        "surface": _asked_surface(item["conversation_id"], username, inbox.kept_question_id(card)),
        "decisions": [
            {
                "id": requirement.get("tool_call_id") or requirement.get("id"),
                "approved": approve,
                "tool": requirement.get("tool_name"),
            }
            for requirement in card.get("requirements") or ()
        ],
        "note": note,
        "web_search": True,
        "trading_enabled": bool(card.get("trading")),
    }

    def start(ticket: stream_registry.StreamTicket):
        api_key, error = _preconditions_for(username, api_model=False)
        if error:
            return error
        return _resume_paused_run(ticket, username, api_key, body)

    answer = _with_stream_slot(start)
    if isinstance(answer, Response) and answer.is_streamed:
        live_turns.go_on_unfollowed(item["conversation_id"], username)
        answer.close()
        return _ok({"data": {"settled": True, "conversation_id": item["conversation_id"]}})
    return answer


def _surface_of_chat(conversation_id: Any, username: str) -> str:
    """The surface a stored conversation is answered on."""
    try:
        row = agent_db.get_conversation(int(conversation_id), username)
    except (TypeError, ValueError):
        return "chat"
    return "chat" if row is None else agent_db.answered_surface(row)


def _asked_surface(conversation_id: Any, username: str, question_id: int | None) -> str:
    """The surface the turn of an Inbox item was asked on, which its run resumes on.

    A row written before turns recorded their surface falls back to where the
    conversation is answered.
    """
    try:
        asked = _question_row(int(conversation_id), question_id)
    except (TypeError, ValueError):
        asked = {}
    return _run_options_of(asked).surface or _surface_of_chat(conversation_id, username)


def _question_row(conversation_id: int, question_id: int | None) -> dict[str, Any]:
    """The message a paused turn was asked with, by the id its Inbox item kept when the
    turn paused; the chat's newest question for an item that kept none.

    SECURITY: only a question of this chat that started a turn is taken, so the
    resumed run gets that turn's run options and no other row's.
    """
    if question_id is not None:
        for row in agent_db.list_messages(conversation_id, through=question_id):
            if row.get("id") == question_id:
                if row.get("role") == "user" and not row.get("sent_mid_turn"):
                    return dict(row)
                break
    return _turn_question_row(conversation_id)


def _queue_refusal_code(queue_error: str | None) -> int:
    return {agent_db.QUEUE_FULL: 409, agent_db.CONVERSATION_GONE: 404}.get(queue_error or "", 500)


def _answer_question(username: str, item: dict, text: str, trading: bool):
    conversation_id = item.get("conversation_id")
    if conversation_id is None:
        return _error(inbox.NOT_ANSWERED_HERE, 409, {"kind": "input"})
    if not inbox.claim_question(item):
        return _error(inbox.NOT_OPEN, 409, {"kind": "input"})
    queued, queue_error = agent_db.queue_message(
        conversation_id,
        username,
        text,
        {
            "trading_enabled": trading,
            "surface": _asked_surface(
                conversation_id, username, inbox.kept_question_id(item.get("card") or {})
            ),
        },
    )
    if queued is None:
        inbox.release(int(item["id"]))
        return _error(queue_error or "Could not send the answer", _queue_refusal_code(queue_error))
    started = not live_turns.busy(conversation_id, username) and _drain_queue(
        conversation_id, username
    )
    return _ok({"data": {"settled": True, "conversation_id": conversation_id, "started": started}})


@agent_bp.route("/api/inbox/<int:item_id>", methods=["DELETE"])
@check_session_validity
@_api_limit
def inbox_dismiss(item_id: int):
    """Dismiss an item that asks no decision on a call: a question, a failure, an engine, a sign-in."""
    username = _current_user()
    if not username:
        return _error("Not authenticated", 401)
    try:
        inbox.dismiss(username, item_id)
    except inbox.Refused as refused:
        return _error(refused.message, refused.status, {"kind": "input"})
    return _ok()


def _telegram_bot() -> dict[str, Any]:
    """Whether OpenAlgo's Telegram bot is running, and its @name, for pairing."""
    from database.telegram_db import get_bot_config

    config = get_bot_config() or {}
    return {
        "running": bool(config.get("bot_token") and config.get("is_active")),
        "bot_username": config.get("bot_username") or None,
    }


def _chat_app_bot(kind: str) -> dict[str, Any]:
    """Whether a Slack or Discord connection is on, and its bot's name, for pairing."""
    who = chat_app_store.identity(kind) if kind in chat_app_store.KINDS else None
    return {
        "running": who is not None and chat_app_service.active(kind),
        "bot_username": who.bot_name if who else None,
    }


def _whatsapp_config() -> dict[str, Any]:
    from database.whatsapp_db import get_bot_config

    return get_bot_config() or {}


def _whatsapp_device(username: str, config: dict[str, Any]) -> dict[str, Any]:
    """Whether WhatsApp is linked to OpenAlgo, whether by this trader, and whether its bot runs."""
    linked = bool(config.get("is_paired"))
    return {
        "linked": linked,
        "yours": linked and config.get("owner_username") == username,
        "running": bool(config.get("is_active")),
    }


@agent_bp.route("/api/channels", methods=["GET"])
@check_session_validity
@_api_limit
def channels_list():
    """The chat apps the trader paired, and whether each app's bot can reach them."""
    username = _current_user()
    if not username:
        return _error("Not authenticated", 401)
    paired = agent_db.channels_of(username)
    if paired is None:
        return _error("Could not read the chat apps", 500)
    return _ok(
        {
            "data": {
                "channels": paired,
                "telegram": _telegram_bot(),
                "whatsapp": _whatsapp_device(username, _whatsapp_config()),
                "slack": chat_app_service.status(chat_app_store.SLACK),
                "discord": chat_app_service.status(chat_app_store.DISCORD),
            }
        }
    )


@agent_bp.route("/api/channels/<kind>", methods=["POST"])
@check_session_validity
@_api_limit
def channel_turn_on(kind: str):
    """Turn on WhatsApp for the trader who linked it to OpenAlgo; it needs no code."""
    username = _current_user()
    if not username:
        return _error("Not authenticated", 401)
    if kind != whatsapp_chat.KIND:
        known = kind in agent_db.CHANNEL_KINDS
        return _error("That chat app pairs with a code" if known else "Unknown chat app", 404)
    config = _whatsapp_config()
    device = _whatsapp_device(username, config)
    if not device["yours"]:
        return _error(
            "WhatsApp is linked to OpenAlgo by another user."
            if device["linked"]
            else "Link WhatsApp on the WhatsApp page first.",
            409,
            {"kind": "config"},
        )
    account = agent_db.ChannelAccount(
        whatsapp_chat.KIND,
        username,
        whatsapp_chat.SELF_CHAT,
        whatsapp_chat.label_of(config.get("own_phone")),
    )
    row = agent_channels.turn_on(username, account)
    if row is None:
        return _error("Could not turn on WhatsApp", 500)
    return _ok({"data": row})


@agent_bp.route("/api/channels/<kind>/code", methods=["POST"])
@check_session_validity
@_api_limit
def channel_code(kind: str):
    """A one-time code that pairs the trader's account in ``kind``, for ten minutes."""
    username = _current_user()
    if not username:
        return _error("Not authenticated", 401)
    if kind not in agent_db.CHANNEL_KINDS:
        return _error("Unknown chat app", 404)
    bot = _telegram_bot() if kind == "telegram" else _chat_app_bot(kind)
    if not bot["running"]:
        return _error(
            "Start OpenAlgo's Telegram bot on the Telegram page first: the code is sent to it."
            if kind == "telegram"
            else f"Connect {chat_bridge.APP_NAMES[kind]} above first: the code is sent to its bot.",
            409,
            {"kind": "config"},
        )
    code = agent_channels.new_code(username, kind)
    return _ok(
        {
            "data": {
                "code": code.text,
                "expires_at": code.expires_at.replace(tzinfo=UTC).isoformat(),
                "bot_username": bot["bot_username"],
            }
        }
    )


CHANNEL_SWITCHES = ("trading", "enabled")


@agent_bp.route("/api/channels/<kind>", methods=["PATCH"])
@check_session_validity
@_api_limit
def channel_update(kind: str):
    """Change the trader's pairing in ``kind``. Body: ``{"trading": bool}``, ``{"enabled": bool}``
    or both; ``enabled`` false pauses the pairing without unpairing it."""
    username = _current_user()
    if not username:
        return _error("Not authenticated", 401)
    if kind not in agent_db.CHANNEL_KINDS:
        return _error("Unknown chat app", 404)
    body, error = _json_body()
    if error:
        return error
    asked = {field: body[field] for field in CHANNEL_SWITCHES if field in body}
    if not asked:
        return _error("Send trading or enabled, true or false", 400, {"kind": "input"})
    for field, value in asked.items():
        if not isinstance(value, bool):
            return _error(f"{field} must be true or false", 400, {"kind": "input"})
    for field, value in asked.items():
        switch = agent_channels.set_trading if field == "trading" else agent_channels.set_enabled
        changed = switch(username, kind, value)
        if changed is None:
            return _error("Could not change the chat app", 500)
        if not changed:
            return _error("That chat app is not paired", 404)
    return _ok(asked)


@agent_bp.route("/api/channels/<kind>", methods=["DELETE"])
@check_session_validity
@_api_limit
def channel_unpair(kind: str):
    """Unpair the trader's account in ``kind``."""
    username = _current_user()
    if not username:
        return _error("Not authenticated", 401)
    if kind not in agent_db.CHANNEL_KINDS:
        return _error("Unknown chat app", 404)
    removed = agent_channels.unpair(username, kind)
    if removed is None:
        return _error("Could not unpair the chat app", 500)
    if not removed:
        return _error("That chat app is not paired", 404)
    return _ok()


@agent_bp.route("/api/conversations/<int:conversation_id>/queue", methods=["GET", "POST"])
@check_session_validity
@_api_limit
def conversation_queue(conversation_id: int):
    """The messages sent while a chat answered and not yet taken in, or send one.

    ``follow_up`` is what the trader chose for it: ``steer`` it into the
    running turn, ``queue`` it for a turn of its own, or ``restart`` the turn
    with it. Absent means ``queue``, as an older page asks. The server decides
    from what the turn can take (:func:`follow_ups.admit`): ``action`` says
    whether it was steered or waits, and ``held`` why a message sent to steer
    waits. A message sent while nothing runs there starts at once, which
    ``started`` says, so one that arrives just as the answer ended is not left
    waiting for a turn that will not come.
    """
    username, _row, error = _resolve_conversation(conversation_id)
    if error:
        return error
    if request.method == "GET":
        return _ok({"data": agent_db.list_queued(conversation_id)})

    body, error = _json_body()
    if error:
        return error
    follow_up = follow_ups.parse(body.get("follow_up"), follow_ups.QUEUE)
    if follow_up is None:
        return _error(f"follow_up must be one of: {', '.join(follow_ups.FOLLOW_UPS)}", 400)
    item, refusal = _queue_from_body(conversation_id, username, body)
    if refusal is not None:
        return refusal
    outcome = _follow_up(conversation_id, username, [item], follow_up)
    return _ok(
        {
            "data": next((row for row in outcome.queue if row["id"] == item["id"]), item),
            "queue": outcome.queue,
            "action": outcome.action,
            "held": outcome.held,
            "started": outcome.started,
        },
        201,
    )


def _queue_from_body(
    conversation_id: int, username: str, body: Mapping[str, Any], channel: Mapping | None = None
) -> tuple[dict, Response | None]:
    """Store a message from a send body to wait in the chat: its row, or the refusal."""
    message = str(body.get("message") or "").strip()
    if not message:
        return {}, _error("A message is required", 400)
    if len(message) > MAX_MESSAGE_CHARS:
        return {}, _error(f"A message may be at most {MAX_MESSAGE_CHARS} characters", 400)
    effort, effort_error = _reasoning_effort_of(dict(body))
    if effort_error:
        return {}, _error(effort_error, 400)
    try:
        files = agent_attachments.parse_attachments(body.get("attachments"))
    except agent_attachments.AttachmentError as exc:
        return {}, _error(exc.message, 400, {"kind": "input"})
    surface = body.get("surface")
    options: dict[str, Any] = {
        "trading_enabled": bool(body.get("trading_enabled")),
        "surface": surface if surface in tools_module.CHAT_SURFACES else tools_module.SURFACE_CHAT,
    }
    if body.get("web_search") is False:
        options["web_search"] = False
    if effort is not None:
        options["reasoning_effort"] = effort
    if files:
        options["attachments"] = list(body.get("attachments") or [])
    chart = body.get("chart_context")
    if options["surface"] == tools_module.SURFACE_CHART and isinstance(chart, Mapping):
        options[agent_db.QUEUED_CHART_FIELD] = dict(chart)
    if channel is not None:
        options["channel"] = dict(channel)
    item, queue_error = agent_db.queue_message(conversation_id, username, message, options)
    if item is None:
        return {}, _error(
            queue_error or "Could not save the message", _queue_refusal_code(queue_error)
        )
    agent_events.queue_changed(conversation_id)
    return item, None


@dataclass(frozen=True)
class _FollowedUp:
    """What became of messages sent while a turn ran."""

    action: str
    held: str | None
    started: bool
    queue: list[dict]


def _steer_target(
    conversation_id: int, username: str
) -> tuple[live_turns.LiveTurn | None, bool, bool]:
    """The turn running in a chat that a message could join: ``(turn, can_steer, steers_images)``.

    A turn the server started, a routine's run or a check-back, never takes
    the trader's words: a trading routine's run approves orders from its own
    allowance, so words steered into it would place orders with no approval.
    """
    turn = live_turns.running(conversation_id, username)
    if turn is None or turn.stopping:
        return None, False, False
    if turn.background:
        return turn, False, False
    run_id = turn.run_id or ""
    if run_id and engine_run.is_engine_run(run_id):
        return turn, True, engine_run.steers_images(run_id)
    return turn, agent_steering.accepts(conversation_id), False


def _steering_for(conversation_id: int, *, background: bool) -> agent_steering.Steering | None:
    """What carries the trader's messages into an API turn as it runs; none for the server's own
    turns (:func:`_steer_target`)."""
    return None if background else agent_steering.open_turn(conversation_id)


def _steer_into(turn: live_turns.LiveTurn, text: str, files: list[Any]) -> bool:
    """Send ``text`` into the running turn through its driver; whether it was taken."""
    run_id = turn.run_id or ""
    if run_id and engine_run.is_engine_run(run_id):
        return engine_run.steer_run(run_id, text, engine_chat.images_of(files))
    return agent_steering.steer(turn.conversation_id, text)


def _files_of(conversation_id: int, ids: Sequence[int]) -> list[Any]:
    """The files a group of queued messages carries, measured again; none when one is refused."""
    raw = agent_db.queued_attachments(conversation_id, ids)
    try:
        return agent_attachments.parse_attachments(raw) if raw else []
    except agent_attachments.AttachmentError:
        logger.warning("Files of a queued message could not be read again")
        return []


def _follow_up(
    conversation_id: int, username: str, items: Sequence[Mapping[str, Any]], follow_up: str
) -> _FollowedUp:
    """Steer, keep or restart with messages already waiting in the chat, as admission decides.

    The one path every send takes while a turn runs: the composer, a queued
    message's Steer, a second tab, a chat app. A message that cannot be
    steered keeps its place, and starts at once when the turn ended meanwhile.
    Messages that stopped the turn are sent by its end, so no turn runs beside
    the one still stopping.
    """
    turn, can_steer, steers_images = _steer_target(conversation_id, username)
    action, held, stopped = follow_ups.QUEUE, None, None
    if turn is not None:
        ids = [int(item["id"]) for item in items]
        sent = agent_db.queued_options(conversation_id, ids)
        typed = _typed_on_the_page(ids, sent)
        files = _files_of(conversation_id, typed)
        admission = follow_ups.admit(
            follow_up,
            can_steer=can_steer and bool(typed),
            steers_files=steers_images and all(item.kind == "image" for item in files),
            carries_files=bool(files),
            waits_on_person=turn.waits_on_person,
        )
        held = admission.held or (
            follow_ups.HELD_RESTART if admission.chose == follow_ups.RESTART else None
        )
        chart = _newest_chart([(sent or {}).get(queued_id, {}) for queued_id in typed])
        if admission.action == follow_ups.STEER and _steer_group(
            conversation_id, turn, typed, files, chart
        ):
            action, held = follow_ups.STEER, None
        elif held is not None:
            agent_db.hold_queued(
                conversation_id, ids if held == follow_ups.HELD_RESTART else typed, held
            )
        if admission.chose == follow_ups.RESTART:
            _stop_for_restart(turn)
            stopped = turn
    started = (
        action == follow_ups.QUEUE
        and (stopped is None or stopped.answered)
        and not live_turns.busy(conversation_id, username)
        and not _answer_awaited(conversation_id, username)
        and _drain_queue(conversation_id, username)
    )
    agent_events.queue_changed(conversation_id)
    return _FollowedUp(action, held, started, agent_db.list_queued(conversation_id))


def _typed_on_the_page(ids: list[int], sent: Mapping[int, Mapping[str, Any]] | None) -> list[int]:
    """The ones of ``ids`` typed on a page, which alone may steer; none when unread.

    A chat app's message is answered in the app, with that pairing's own
    switches, so it never joins the page's turn.
    """
    if sent is None:
        return []
    return [
        queued_id for queued_id in ids if queued_id in sent and "channel" not in sent[queued_id]
    ]


def _newest_chart(sent: Sequence[Mapping[str, Any]]) -> Mapping[str, Any] | None:
    """The chart the newest of a group of panel messages was sent beside."""
    for options in reversed(sent):
        chart = options.get(agent_db.QUEUED_CHART_FIELD)
        if isinstance(chart, Mapping):
            return chart
    return None


def _answer_awaited(conversation_id: int, username: str) -> bool:
    """Whether the turn that just ended waits on the trader: it paused for approval or asked.

    Their next message answers it, so a waiting one is not sent as that answer.
    """
    turn = live_turns.following(conversation_id, username)
    return turn is not None and (turn.paused or turn.asked)


def _steer_group(
    conversation_id: int,
    turn: live_turns.LiveTurn,
    ids: list[int],
    files: list[Any],
    chart: Mapping[str, Any] | None = None,
) -> bool:
    """Mark ``ids`` as steering and send them into ``turn`` as one message; whether it took them.

    They stay in the queue until the turn's ``steered`` frame says it took them
    in, and go back to wait when it refuses them or ends first. The bot reads
    the ``chart`` a panel message was sent beside after it, as a new turn's
    message carries it.
    """
    group = uuid.uuid4().hex
    marked = agent_db.steer_queued(conversation_id, ids, group)
    if marked is None:
        return False
    text = agent_db.steer_text(item["content"] for item in marked)
    told = prompts.with_turn_context(text, extra_lines=prompts.chart_context_lines(chart))
    if _steer_into(turn, told, files):
        return True
    agent_db.unsteer_queued(conversation_id, group)
    return False


def _stop_for_restart(turn: live_turns.LiveTurn) -> None:
    """Stop the running turn and the work it started; the queue then sends the held messages."""
    run_id = turn.run_id
    if run_id:
        live_turns.mark_stopping(run_id)
        _cancel_run_by_id(run_id)
    else:
        turn.abandon()


@agent_bp.route(
    "/api/conversations/<int:conversation_id>/queue/<int:queued_id>", methods=["DELETE"]
)
@check_session_validity
@_api_limit
def delete_queued_message(conversation_id: int, queued_id: int):
    """Remove a waiting message; 404 when it is gone, was just sent or is being steered."""
    _username, _row, error = _resolve_conversation(conversation_id)
    if error:
        return error
    if not agent_db.delete_queued(conversation_id, queued_id):
        return _error("That message is no longer waiting", 404)
    agent_events.queue_changed(conversation_id)
    return _ok({"data": agent_db.list_queued(conversation_id)})


def _queued_items(conversation_id: int, queued_id: int, every: bool) -> list[dict] | None:
    """The waiting message ``queued_id``, or every waiting one from it on when ``every``."""
    waiting = [row for row in agent_db.list_queued(conversation_id) if not row["steering"]]
    ids = [row["id"] for row in waiting]
    if queued_id not in ids:
        return None
    return waiting[ids.index(queued_id) :] if every else [waiting[ids.index(queued_id)]]


@agent_bp.route(
    "/api/conversations/<int:conversation_id>/queue/<int:queued_id>/steer", methods=["POST"]
)
@check_session_validity
@_api_limit
def steer_queued_message(conversation_id: int, queued_id: int):
    """Send a waiting message into the answer running now, with the ones after it when ``all``.

    Steered together they are one message. ``steered`` false leaves them
    waiting: no answer runs, the answer cannot take a message now, or it waits
    on the trader's own answer. Once steered they show as steering until the
    answer's stream says it took them in. ``started`` says the answer ended
    meanwhile and the oldest waiting messages were sent as the next turn, as
    they would have been at the end.
    """
    username, _row, error = _resolve_conversation(conversation_id)
    if error:
        return error
    body = request.get_json(silent=True) if request.data else {}
    items = _queued_items(conversation_id, queued_id, bool((body or {}).get("all")))
    if items is None:
        return _error("That message is no longer waiting", 404)
    outcome = _follow_up(conversation_id, username, items, follow_ups.STEER)
    return _ok(
        {
            "steered": outcome.action == follow_ups.STEER,
            "held": outcome.held,
            "started": outcome.started,
            "data": outcome.queue,
        }
    )


@agent_bp.route(
    "/api/conversations/<int:conversation_id>/queue/<int:queued_id>/restart", methods=["POST"]
)
@check_session_validity
@_api_limit
def restart_with_queued_message(conversation_id: int, queued_id: int) -> ResponseReturnValue:
    """Stop the running answer and the work it started, then send a waiting message, or every
    waiting one when ``all``, as the next turn."""
    username, _row, error = _resolve_conversation(conversation_id)
    if error:
        return error
    body = request.get_json(silent=True) if request.data else {}
    items = _queued_items(conversation_id, queued_id, bool((body or {}).get("all")))
    if items is None:
        return _error("That message is no longer waiting", 404)
    outcome = _follow_up(conversation_id, username, items, follow_ups.RESTART)
    return _ok({"started": outcome.started, "data": outcome.queue})


@agent_bp.route("/api/conversations/<int:conversation_id>/live", methods=["POST"])
@check_session_validity
@_api_limit
def follow_conversation(conversation_id: int):
    """Follow the answer running in a conversation, from frame ``after`` on.

    For a page that reloaded, or came back to a chat, while its answer ran:
    the frames it missed are replayed and the live ones follow. 204 when no
    answer is running there or has just ended, so the stored messages are the
    whole conversation.
    """
    username, _row, error = _resolve_conversation(conversation_id)
    if error:
        return error
    after = (request.get_json(silent=True) or {}).get("after", 0)
    if isinstance(after, bool) or not isinstance(after, int) or after < 0:
        return _error("after must be a whole number", 400)

    turn = live_turns.following(conversation_id, username)
    if turn is None:
        return Response(status=204)
    ticket = stream_registry.admit(
        AGENT_FOLLOW_KIND, stream_registry.enforced_limit(MAX_CONCURRENT_STREAMS)
    )
    if ticket is None:
        return _error(STREAMS_BUSY_MESSAGE, 429, {"kind": "busy"})
    response = Response(turn.follow(after), mimetype="text/event-stream")
    response.call_on_close(ticket.release)
    for header, value in SSE_HEADERS.items():
        response.headers[header] = value
    return response


@agent_bp.route(
    "/api/conversations/<int:conversation_id>/messages/<int:message_id>", methods=["DELETE"]
)
@check_session_validity
@_api_limit
def truncate_conversation(conversation_id: int, message_id: int):
    """Remove a message and everything after it, from BOTH stores.

    This is what editing a question does before it is asked again. The answer
    that followed it, and everything after that, has to go: an edited question
    sitting above its old answer is incoherent.

    Two stores, and truncating only the first is the failure this route exists
    to avoid. ``ag_message`` is the transcript the sidebar renders. Agno's own
    session store is what gets replayed into the model's context through
    ``add_history_to_context``, so a purely visual truncation would leave the
    model still answering the question the operator has just rewritten. The
    edit would look right and silently not be.

    The agno runs are found through the ``run`` entry each assistant row carries
    in its sidecar. A row stored before that entry existed simply has none, and
    its run stays in the session store: the transcript is still correct, and the
    model may carry one superseded exchange it will age out of its history
    window anyway. That is the honest degradation, and it is better than
    refusing to truncate at all.

    An engine keeps the whole chat in its own session, which OpenAlgo cannot
    cut, so a conversation that runs on an engine forgets that session instead
    and its next turn starts a new one.

    A routine's report written into the chat is never removed: a truncate that
    would reach one is refused whole, as when it arrived after the page loaded.

    Ownership is checked first. A conversation id is a small integer and the
    route is authenticated but not authorised by anything else, so without this
    an operator could truncate somebody else's thread by guessing.
    """
    username = session.get("user")
    conversation = agent_db.get_conversation(conversation_id, username)
    if conversation is None:
        return _error(NOT_FOUND, 404)

    engine = engine_chat.pinned_kind(conversation_id)
    try:
        removed = agent_db.truncate_messages_from(
            conversation_id, message_id, kept_notice=reports.NOTICE
        )
    except agent_db.KeptMessage:
        return _error(REPORT_KEPT, 409)
    except Exception:
        logger.exception("Could not truncate conversation %s", conversation_id)
        return _error("Could not truncate the conversation", 500)

    run_ids = [
        str(entry.get("run_id"))
        for row in removed
        for entry in (row.get("notices") or [])
        if isinstance(entry, dict) and entry.get("type") == "run" and entry.get("run_id")
    ]

    forgotten = _forget_agno_runs(run_ids)
    if removed:
        engine_sessions.tidy(engine, conversation_id)

    logger.info(
        "Truncated conversation %s from message %s: %d messages, %d runs forgotten",
        conversation_id,
        message_id,
        len(removed),
        forgotten,
    )
    return _ok({"removed": len(removed), "runs_forgotten": forgotten})


@agent_bp.route("/api/conversations/<int:conversation_id>/compact", methods=["POST"])
@check_session_validity
@_api_limit
def compact_conversation(conversation_id: int):
    """Condense the conversation's earlier turns into a summary now, and answer it.

    The chat's model writes the summary, so this waits for one model call. The
    latest exchange stays word for word. An engine conversation's engine
    condenses its own session instead (:func:`engine_chat.compact_now`), which
    can take a minute.
    """
    username, row, error = _resolve_conversation(conversation_id)
    if error:
        return error
    body, error = _json_body()
    if error:
        return error
    model_id = body.get("model_id")
    if model_id in (None, "") and row.surface == "chat":
        conversation = agent_db.conversation_to_dict(row)
        model_id = bots.model_for(bots.of_conversation(conversation, username), conversation)
    engine_kind = agent_db.conversation_engine_kinds([conversation_id]).get(conversation_id)
    if engine_kind:
        return _compact_engine_chat(conversation_id, engine_kind, model_id)
    try:
        builder.resolve_model(model_id)
    except builder.EngineOnlyInChat:
        return _error(
            f"This chat runs on {engine_chat.API_MODELS}. Pick one of them, then compact.",
            409,
            {"kind": "input"},
        )
    except builder.AgentBuildError as exc:
        return _build_error(exc)
    refusal = compaction.refusal_by_hand(conversation_id)
    if refusal == compaction.REFUSED_AWAITING_APPROVAL:
        return _error(
            "Answer the order waiting for your approval first, then summarize.",
            409,
            {"kind": "input"},
        )
    if refusal is not None:
        return _error(
            "There is nothing to summarize yet: this chat is still short.", 409, {"kind": "input"}
        )
    folded, reason = compaction.fold_now(conversation_id, model_id)
    if folded is not None:
        return _ok({"data": folded})
    if reason == "busy":
        return _error(COMPACT_BUSY, 409, {"kind": "busy"})
    return _error(
        "OpenAlgo could not summarize this chat. Try again, or start a new chat.",
        502,
        {"kind": "provider"},
    )


FRESH_REFUSALS = {
    compaction.REFUSED_EMPTY: "There is nothing to start fresh from: this chat is still empty.",
    compaction.REFUSED_FRESH_ALREADY: "This chat already starts fresh here.",
    compaction.REFUSED_AWAITING_APPROVAL: (
        "Answer the order waiting for your approval first, then start fresh."
    ),
}
COMPACT_BUSY = "A summary of this chat is already being written. Try again in a moment."
STOP_BEFORE_FRESH = "Stop the answer first, then start fresh."
STOPPED_STILL_SAVING = "The answer you stopped is still being saved. Start fresh in a moment."
FRESH_SUMMARY_BUSY = "A summary of this chat is being written. Start fresh once it is done."
UNDO_FRESH_GONE = "This fresh start can no longer be undone: a message came after it."
UNDO_FRESH_BUSY = "Stop the answer first, then undo the fresh start."
UNDO_SUMMARY_BUSY = "A summary of this chat is being written. Undo once it is done."
#: How long an undo waits for a turn that is just registering.
FRESH_CLAIM_WAIT_S = 2.0
#: How long a fresh start waits for a turn the trader stopped to store its answer.
FRESH_SETTLE_WAIT_S = 10.0


@agent_bp.route("/api/conversations/<int:conversation_id>/fresh-start", methods=["POST"])
@check_session_validity
@_api_limit
def start_fresh(conversation_id: int) -> ResponseReturnValue:
    """Start the chat on new sessions for its model, and answer the divider.

    The model no longer reads anything above the divider: an API model replays
    no run from before it and carries no summary written before it, an engine
    starts a new session, and no report written before it is read. A turn the
    trader stopped is waited for until it has stored its answer, so every turn
    that began before the divider is written above it. Every message stays,
    and so do the bot's memory and learned skills. Refused while a turn runs,
    while an order waits for approval and while a summary is being written.
    """
    username, _row, error = _resolve_conversation(conversation_id)
    if error:
        return error
    with live_turns.while_settled(
        conversation_id, username, timeout=FRESH_SETTLE_WAIT_S
    ) as settled:
        if not settled:
            busy = live_turns.busy(conversation_id, username) or live_turns.starting(
                conversation_id
            )
            return _error(
                STOP_BEFORE_FRESH if busy else STOPPED_STILL_SAVING, 409, {"kind": "busy"}
            )
        try:
            row, reason = compaction.start_fresh(conversation_id)
        except SQLAlchemyError:
            logger.exception("Could not start conversation %s fresh", conversation_id)
            return _error("Could not start fresh. Try again.", 500)
    if row is not None:
        return _ok({"data": row})
    if reason == compaction.REFUSED_BUSY:
        return _error(FRESH_SUMMARY_BUSY, 409, {"kind": "busy"})
    refusal = FRESH_REFUSALS.get(reason)
    if refusal is not None:
        return _error(refusal, 409, {"kind": "input"})
    return _error("Could not start fresh. Try again.", 500)


@agent_bp.route("/api/conversations/<int:conversation_id>/fresh-start/undo", methods=["POST"])
@check_session_validity
@_api_limit
def undo_fresh_start(conversation_id: int) -> ResponseReturnValue:
    """Remove the chat's fresh start and give it back the sessions it had.

    Body: ``{"message_id": <the divider>}``. Only while no message follows the
    divider; refused while a turn runs or is starting, and while a summary is
    written (an engine's compaction included).
    """
    username, _row, error = _resolve_conversation(conversation_id)
    if error:
        return error
    body = request.get_json(silent=True) or {}
    message_id = body.get("message_id")
    if not isinstance(message_id, int) or isinstance(message_id, bool):
        return _error("message_id must be a message id", 400)
    with live_turns.while_idle(conversation_id, username, timeout=FRESH_CLAIM_WAIT_S) as idle:
        if not idle or live_turns.starting(conversation_id):
            return _error(UNDO_FRESH_BUSY, 409, {"kind": "busy"})
        try:
            reason = compaction.undo_fresh_start(conversation_id, message_id)
        except SQLAlchemyError:
            logger.exception("Could not undo the fresh start of conversation %s", conversation_id)
            return _error("Could not undo the fresh start. Try again.", 500)
    if not reason:
        return _ok({"data": {"message_id": message_id}})
    if reason == compaction.REFUSED_BUSY:
        return _error(UNDO_SUMMARY_BUSY, 409, {"kind": "busy"})
    return _error(UNDO_FRESH_GONE, 409, {"kind": "input"})


def _compact_engine_chat(conversation_id: int, engine_kind: str, model_id: Any):
    """Compact now for a chat on an engine: the engine condenses its own session."""
    row = engine_chat.engine_row(model_id)
    if row is None:
        return _error(
            f"This chat runs on {engine_chat.runs_on(engine_kind)}. Pick its model, then compact.",
            409,
            {"kind": "input"},
        )
    with compaction.holding_fold(conversation_id) as held:
        if not held:
            return _error(COMPACT_BUSY, 409, {"kind": "busy"})
        try:
            compacted = engine_chat.compact_now(
                row, conversation_id, sign_in_command=_engine_sign_in_command(engine_kind)
            )
        except engine_chat.EngineRefusal as exc:
            return _engine_refusal(exc)
        except Exception:
            logger.exception("Could not compact engine conversation %s", conversation_id)
            return _error("Could not start the engine", 500)
    if compacted.row is not None:
        return _ok({"data": compacted.row})
    return _error(compacted.sentence, 502, {"kind": "provider"})


def _forget_agno_runs(run_ids: list[str]) -> int:
    """Delete runs from agno's own session store.

    Never raises. A transcript that was truncated and a model history that was
    not is a worse outcome than either alone, but it is still better than an
    error after the rows are already gone: the caller has committed, and the
    operator is waiting to re-ask their question.

    Args:
        run_ids: The runs to remove.

    Returns:
        How many were removed.
    """
    if not run_ids:
        return 0
    try:
        store = builder.session_db()
    except Exception:
        logger.exception("Could not open the agno session store to forget runs")
        return 0
    if store is None:
        return 0

    forgotten = 0
    for run_id in run_ids:
        try:
            # delete_run takes the run id alone and answers whether it removed
            # anything, so a run already gone is not counted as forgotten.
            if store.delete_run(run_id=run_id):
                forgotten += 1
        except Exception:
            # One run that will not delete should not strand the rest. It ages
            # out of num_history_runs on its own.
            logger.exception("Could not forget agno run %s", run_id)
    return forgotten


@agent_bp.route("/api/conversations/<int:conversation_id>", methods=["DELETE"])
@check_session_validity
@_api_limit
def delete_conversation(conversation_id: int):
    """Delete a conversation, its messages and the media its connectors made.

    Its audit rows stay. They are a trade record and they outlive the
    conversation the trade was typed into.
    """
    username, _row, error = _resolve_conversation(conversation_id)
    if error:
        return error
    # An answer still running there would go on, and bill, for a chat that is gone.
    live_turns.stop(conversation_id, username)

    engine = engine_chat.pinned_kind(conversation_id)
    removed, message = agent_db.delete_conversation(conversation_id, username)
    if not removed:
        code = 404 if message == NOT_FOUND else 500
        return _error(message or "Could not delete the conversation", code)
    engine_chat.forget_conversation(conversation_id)
    engine_sessions.tidy(engine, conversation_id)
    engine_leftovers.after_delete(engine, conversation_id)
    media_store.forget_conversation(conversation_id)
    mcp_app_store.forget_conversation(conversation_id)
    agent_events.inbox_changed()
    return _ok({"message": "Conversation deleted"})


# ---------------------------------------------------------------------------
# The turn recorder
#
# `stream.py` yields SSE text, which is what the client needs and what the route
# must not reshape. The recorder reads a copy of each frame on its way past so
# the finished turn can be persisted: without it a reloaded conversation would
# show the questions and none of the answers.
# ---------------------------------------------------------------------------


def _stored_view(payload: dict[str, Any]) -> dict[str, Any]:
    """A ``ui`` frame as the turn's row keeps it: the program, its id, and the
    pages ``render_ui`` accepted as its citations when it cites any."""
    entry: dict[str, Any] = {
        "type": "ui",
        "content": str(payload.get("delta") or ""),
        "view": str(payload.get("view") or ""),
    }
    cited = payload.get("pages")
    pages = [page for page in cited if isinstance(page, str)] if isinstance(cited, list) else []
    if pages:
        entry["pages"] = pages
    return entry


def _stored_kind(entry: dict[str, Any]) -> str:
    """The kind for a ``viz`` frame the chart cap does not count, else the frame's type."""
    kind = entry.get("kind")
    if entry.get("type") == "viz" and kind in viz_sink_module.UNCAPPED_KINDS:
        return str(kind)
    return str(entry.get("type"))


def _utf16_length(text: str) -> int:
    """``text``'s length as a browser counts it, in UTF-16 code units."""
    return len(text.encode("utf-16-le")) // 2


class _TurnRecorder:
    """Accumulates one turn's frames so it can be written to ``ag_message``.

    Attributes:
        text: The assistant's prose, concatenated from ``token`` deltas.
        tools: One entry per tool call, keyed by call id while it is open. A
            call whose answer carried media keeps its items under ``media``,
            from the ``media`` frame addressed to it, a call whose tool showed
            its own view keeps it under ``app``, and ``at`` is how much
            of the prose came before it, where a reloaded answer splits.
        notices: The turn's non-prose frames, each keeping its own ``type``
            discriminator: ``notice``, ``usage``, ``error``, ``confirm``,
            ``engine_request``, ``engine_request_resolved``, and each ``viz``
            chart and ``ui`` view in the order they were drawn. The column is
            free-form JSON, and one ordered list of what happened beside the
            answer is what the client re-renders from.
        run_id: Agno's run id, learned from the ``start`` frame.
        session_id: Agno's session id, learned from the same frame. Bound back
            onto the conversation so a paused confirmation can be resumed.
        paused: True when the run ended on a ``confirm`` frame, which
            deliberately carries no ``done`` after it.
        spent: The stream's last usage frame. Unlike the stored answer's, it
            survives a message sent mid-answer: an engine's frame counts the
            whole stream.
    """

    __slots__ = (
        "_calls",
        "_open",
        "_step_since_text",
        "_usage",
        "_viz",
        "confirm",
        "fresh_start",
        "notices",
        "paused",
        "run_id",
        "session_id",
        "spent",
        "text",
        "tools",
    )

    def __init__(self, fresh_start: int | None = None) -> None:
        #: The chat's newest fresh start when the turn began reading it, or None
        #: for a turn that resumes one (:func:`_persist_turn`).
        self.fresh_start = fresh_start
        self.text: list[str] = []
        self.tools: list[dict[str, Any]] = []
        self.notices: list[dict[str, Any]] = []
        self._viz: list[dict[str, Any]] = []
        self.run_id: str = ""
        self.session_id: str = ""
        self.paused: bool = False
        self.confirm: dict[str, Any] | None = None
        self._open: dict[str, dict[str, Any]] = {}
        self._calls: dict[str, dict[str, Any]] = {}
        self._step_since_text = False
        self._usage: dict[str, Any] | None = None
        self.spent: dict[str, Any] | None = None

    def observe(self, payload: dict[str, Any]) -> None:
        """Fold one decoded frame into the turn.

        Args:
            payload: The frame as it went out on the wire, already decoded.
        """
        kind = payload.get("type")
        if kind == "token":
            delta = str(payload.get("delta") or "")
            if delta and self._step_since_text:
                delta = prose_after_step(self.content(), delta)
                self._step_since_text = False
            self.text.append(delta)
        elif kind == "ui":
            if self._drawn("ui") < MAX_STORED_VIEWS:
                self._viz.append(_stored_view(payload))
        elif kind == "start":
            self.run_id = str(payload.get("run_id") or "")
            self.session_id = str(payload.get("session_id") or "")
        elif kind == "tool_start":
            entry = {
                "id": payload.get("id"),
                "name": payload.get("name"),
                "args": payload.get("args"),
                "at": _utf16_length(self.content()),
            }
            if payload.get("writes") is True:
                entry["writes"] = True
            self.tools.append(entry)
            self._step_since_text = True
            self._open[str(payload.get("id"))] = entry
            self._calls[str(payload.get("id"))] = entry
        elif kind == "tool_end":
            entry = self._open.pop(str(payload.get("id")), None)
            if entry is None:
                entry = {"id": payload.get("id"), "name": payload.get("name")}
                self.tools.append(entry)
                self._calls[str(payload.get("id"))] = entry
            entry["ok"] = payload.get("ok")
            entry["result"] = payload.get("result")
            entry["duration"] = payload.get("duration")
            for neutral in ("loaded", "misnamed", "declined"):
                if payload.get(neutral) is True:
                    entry[neutral] = True
            if payload.get("failed") is True:
                entry["failed"] = True
                if isinstance(payload.get("reason"), str):
                    entry["reason"] = payload["reason"]
        elif kind == Media.FRAME_TYPE:
            self._keep_media(payload)
        elif kind == McpApp.FRAME_TYPE:
            self._keep_app(payload)
        elif kind == "viz":
            # Kept so a reloaded conversation still shows its charts. Capped
            # because a chart spec is a data series rather than a sentence, and
            # this row is stored JSON: a turn that drew a dozen of them would
            # otherwise put a megabyte in one column.
            stored = _stored_kind(payload)
            cap = MAX_STORED_SNAPSHOTS if stored == snapshot_cards.SNAPSHOT_KIND else MAX_STORED_VIZ
            if self._drawn(stored) < cap:
                self._viz.append(payload)
        elif kind == "usage":
            # Every usage frame carries the running total for the turn, so the
            # last one is the only one worth keeping.
            self._usage = payload
            self.spent = payload
        elif kind in ("notice", "error"):
            self.notices.append(payload)
        elif kind == "confirm":
            self.paused = True
            self.confirm = payload
            self.notices.append(payload)
        elif kind in ("engine_request", "engine_request_resolved", Question.FRAME_TYPE):
            self.notices.append(payload)
        elif kind == "compaction" and not payload.get("message_id"):
            self.notices.append(payload)
        elif kind in (QuickModel.FRAME_TYPE, BackupModel.FRAME_TYPE):
            self.notices.append(payload)

    def _drawn(self, kind: str) -> int:
        """How many ``ui`` views, ``viz`` charts or data tool cards the turn keeps so far."""
        return sum(1 for entry in self._viz if _stored_kind(entry) == kind)

    def _keep_media(self, payload: dict[str, Any]) -> None:
        """Put a ``media`` frame's items on the call it names, up to the turn's cap."""
        entry = self._calls.get(str(payload.get("tool_id")))
        items = payload.get("items")
        if entry is None or not isinstance(items, (list, tuple)):
            return
        stored = sum(len(call.get("media", ())) for call in self._calls.values())
        room = max(MAX_STORED_MEDIA - stored, 0)
        new = [item for item in items if isinstance(item, dict)][:room]
        if new:
            entry.setdefault("media", []).extend(new)

    def _keep_app(self, payload: dict[str, Any]) -> None:
        """Put an ``mcp_app`` frame's view on the call it names, up to the turn's cap."""
        entry = self._calls.get(str(payload.get("tool_id")))
        if entry is None or "app" in entry:
            return
        if sum(1 for call in self._calls.values() if "app" in call) >= MAX_STORED_APPS:
            return
        entry["app"] = {
            name: payload.get(name)
            for name in ("server", "server_title", "tool", "tool_title", "page", "call")
        }

    def content(self) -> str:
        """The assistant's prose for this turn."""
        return "".join(self.text)

    def data_tables(self) -> list[str]:
        """The Markdown tables of the views and cards this turn drew, for a report sent as text."""
        return data_text.tables_drawn(self._viz)

    def questions(self) -> list[dict[str, Any]]:
        """The question cards this turn showed."""
        return [entry for entry in self.notices if entry.get("type") == Question.FRAME_TYPE]

    def waits_on_trader(self) -> bool:
        """Whether the turn ended on a card the trader answers: a confirm or a question.

        A routine run's turn that does reports from the turn their answer starts.
        """
        return self.paused or bool(self.questions())

    def errors(self) -> tuple[str, ...]:
        """The error messages this turn ended with."""
        return tuple(
            str(entry.get("message") or "")
            for entry in self.notices
            if entry.get("type") == "error"
        )

    def connector_page(self) -> str | None:
        """The page of the first connector this turn asked the trader to sign in to, if any."""
        from services.agent.tools.mcp import CONNECTOR_CARD

        for payload in self._viz:
            spec = payload.get("spec")
            if payload.get("kind") == CONNECTOR_CARD and isinstance(spec, dict):
                page = spec.get("page")
                return page if isinstance(page, str) else None
        return None

    def restart(self) -> None:
        """Begin the answer again, for what follows a message sent mid-answer."""
        self.text = []
        self.tools = []
        self.notices = []
        self._viz = []
        self._usage = None
        self._open = {}
        self._calls = {}

    def sidecar(self) -> list[dict[str, Any]]:
        """Everything that belongs beside the prose, in the order it happened."""
        entries = list(self.notices)
        entries.extend(self._viz)
        if self._usage is not None:
            entries.append(self._usage)
        if self.run_id:
            # The agno run that produced this answer, carried so an edit can
            # truncate the model's OWN history and not merely the transcript
            # the operator sees. Those are two different stores: ag_message is
            # what the sidebar renders, and agno's session store is what gets
            # replayed into context. Dropping only the first would leave the
            # model still seeing a question the operator has since rewritten,
            # so the edit would look right and silently not be.
            #
            # It rides in the existing JSON sidecar rather than a new column,
            # which is what keeps this off the migration path entirely.
            # `hydrate.ts` ignores a notice type it does not know, so a stored
            # row still renders as before.
            entries.append({"type": "run", "run_id": self.run_id})
        return entries

    def has_content(self) -> bool:
        """Whether the turn produced anything worth persisting."""
        return bool(self.text or self.tools or self.notices or self._viz or self._usage)


def _record_stream(
    chunks,
    recorder: _TurnRecorder,
    conversation_id: int,
    username: str,
    ticket: stream_registry.StreamTicket | None = None,
    on_recorded: Callable[[], None] | None = None,
    *,
    source: str | usage_ledger.Follow | None,
):
    """Pass SSE text through untouched while recording what it carried.

    The persist happens in a ``finally``, so a client that hangs up mid-answer
    still leaves the partial turn in the conversation rather than losing it. The
    generator that produced the chunks cancels the run server-side on the same
    unwind.

    A ``confirm`` frame, and everything after it, goes out only once the turn
    is stored and ``on_recorded`` has run, which opens its Inbox item: a card a
    chat app or the page shows can be approved the moment it appears. Held
    frames go out even when the stream or the store fails after them.

    Args:
        chunks: The SSE text iterator from ``services/agent/stream.py``.
        recorder: The recorder to fold each frame into.
        conversation_id: The conversation being appended to.
        username: The owner, for the owner-scoped session binding.
        ticket: The stream's slot, released once the turn is persisted.
        on_recorded: Called once the turn is persisted (an engine turn frees
            its conversation then).
        source: Who started the turn, as the usage ledger books it
            (:func:`usage_ledger.book`).

    Yields:
        Each chunk exactly as it arrived.
    """
    status = live_status.TurnStatus(conversation_id)
    holding = False
    held: list[str] = []
    try:
        for chunk in chunks:
            said = None
            if chunk.startswith("data: "):
                try:
                    payload = json.loads(chunk[6:])
                    if payload.get("type") == Steered.FRAME_TYPE:
                        chunk = _store_steer(recorder, conversation_id, payload)
                    else:
                        recorder.observe(payload)
                    holding = holding or payload.get("type") == Confirm.FRAME_TYPE
                    said = status.observe(payload)
                except (ValueError, TypeError):
                    # A frame the recorder cannot read still reaches the client.
                    # The transcript is worth less than the answer.
                    logger.exception("Could not record an agent frame")
            else:
                said = status.tick()
            if holding:
                held.extend(part for part in (chunk, said) if part is not None)
                continue
            yield chunk
            if said is not None:
                yield said
    finally:
        try:
            _persist_turn(recorder, conversation_id, username)
            usage_ledger.book(
                recorder.spent,
                kind=usage_ledger.TURN,
                conversation_id=conversation_id,
                source=source,
                run_id=recorder.run_id,
            )
        finally:
            try:
                if on_recorded is not None:
                    on_recorded()
                if ticket is not None:
                    ticket.release()
            finally:
                yield from held


def _with_stream_slot(
    body: Callable[[stream_registry.StreamTicket], Any], *, background: bool = False
):
    """Run a streaming route's body holding one of the agent's stream slots.

    The slot is taken before anything else, so a refused turn builds no agent
    and writes no conversation. Every answer that is not the stream itself
    (a validation error, a missing conversation, a build failure) gives the
    slot back here; the turn gives it back once its answer is stored, through
    :func:`_record_stream`, whether or not a page is still following it.

    Args:
        body: The route's work, given the slot it holds.
        background: A turn the server started on its own, counted under
            :data:`AGENT_BACKGROUND_KIND`, whose cap is ``run_queue``'s.

    Returns:
        The route's response, or 429 with :data:`STREAMS_BUSY_MESSAGE` under
        the gthread worker when :data:`MAX_CONCURRENT_STREAMS` are open.
    """
    ticket = (
        stream_registry.admit(AGENT_BACKGROUND_KIND)
        if background
        else stream_registry.admit(
            AGENT_STREAM_KIND, stream_registry.enforced_limit(MAX_CONCURRENT_STREAMS)
        )
    )
    if ticket is None:
        return _error(STREAMS_BUSY_MESSAGE, 429, {"kind": "busy"})
    try:
        result = body(ticket)
    except BaseException:
        ticket.release()
        raise
    if not (isinstance(result, Response) and result.is_streamed):
        ticket.release()
    return result


def _cancel_api_run(run_id: str | None) -> None:
    """Stop an API-model run by its id, once the ``start`` frame has named it."""
    if not run_id:
        return
    try:
        from agno.agent import Agent
    except ImportError:
        return
    agent_stream.request_cancel(Agent, run_id)


@dataclass(frozen=True)
class _Unattended:
    """A turn the server started: where it came from and the message it opened with.

    ``allowance`` is a scheduled routine's run that trades on its own: the
    order calls it may still approve itself. ``also`` is a check-back's turn
    whose answer also goes to the channels it chose.
    """

    origin: str
    opening: str
    allowance: routine_trading.Allowance | None = None
    also: report_delivery.AlsoSend | None = None


def _usage_source(origin: str | None, body: Mapping[str, Any]) -> str | None:
    """Who started a turn, for the usage ledger: the server for a turn with an ``origin``,
    else a chat app or the trader, on the Agent page or the trading panel. None, booked as
    not recorded, for an origin with no source."""
    return usage_ledger.source_of(origin, chat_app=body.get(CHAT_APP_FIELD) is True)


def _stream_response(
    chunks,
    recorder,
    conversation_id,
    username,
    ticket,
    on_recorded=None,
    *,
    surface: str,
    source: str | usage_ledger.Follow | None,
    cancel: Callable[[str | None], None] = _cancel_api_run,
    unattended: _Unattended | None = None,
    trading: bool = False,
    read_mark: object | None = None,
) -> Response:
    """The SSE response for one turn, which the server drives to its end.

    ``source`` is who started the turn, booked with its usage
    (:func:`_usage_source`); :data:`usage_ledger.FOLLOW` for a resumed run, which
    follows its first part.

    The turn holds ``ticket`` until its answer is stored, and the response only
    follows it. A chat turn, on the Agent page or the trading panel, goes on
    when the page leaves, unless it is waiting on the trader to approve a call
    and was asked from a page or a chat app; one the server started waits for an
    answer from the Inbox until the request expires. Any other surface's turn is
    stopped once nobody follows it, unless it was started for an answer given in
    the Inbox (:func:`live_turns.go_on_unfollowed`).

    Once its answer is stored, and before the turn reads as answered, what it
    leaves waiting on the trader opens in the Inbox (:func:`inbox.turn_ended`). When it ends, a routine run's turn
    reports (:func:`reports.turn_ended`), the reports held for this chat are
    written, and then the oldest question waiting in the conversation is sent.
    ``trading`` is the switch the turn was asked with, which an approval
    answered from the Inbox resumes with. An ``unattended`` turn is the
    server's own: its background slot (``run_queue``) is held until it ends.
    """
    allowance = unattended.allowance if unattended is not None else None
    if unattended is not None:
        chunks = _pinged_requests(chunks, username)
    turn = live_turns.begin(
        conversation_id,
        username,
        keep_unwatched=surface in tools_module.CHAT_SURFACES,
        waits_unwatched=unattended is not None,
        cancel=cancel,
        background=unattended is not None,
        read_mark=read_mark,
    )
    if allowance is not None:
        routine_trading.answer_in(conversation_id, username, allowance)
    approved: list[tuple[tuple[str, str], ...]] = []

    def leave_items() -> None:
        confirm = recorder.confirm if recorder.paused and not recorder.questions() else None
        inbox.turn_ended(
            username,
            conversation_id,
            unattended.origin if unattended is not None else None,
            inbox.subject_of(unattended.opening) if unattended is not None else "",
            inbox.TurnLeft(
                confirm=None if confirm is None else {**confirm, "trading": trading},
                questions=recorder.questions(),
                link=recorder.connector_page() if unattended is not None else None,
                trading=trading,
                run_id=recorder.run_id,
            ),
        )

    def recorded() -> None:
        calls = _approved_alone(recorder, unattended)
        if calls is None:
            leave_items()
        else:
            approved.append(calls)
        turn.mark_answered(paused=recorder.paused, asked=bool(recorder.questions()))
        if on_recorded is not None:
            on_recorded()

    def then(ended: live_turns.LiveTurn) -> None:
        if allowance is not None:
            routine_trading.stop_answering(conversation_id, allowance)
        if approved and (
            unattended is None
            or not _resume_alone(username, conversation_id, recorder, unattended, approved[0])
        ):
            leave_items()
        if not recorder.waits_on_trader():
            tables = recorder.data_tables()
            reports.turn_ended(
                conversation_id,
                username,
                recorder.content(),
                errors=recorder.errors(),
                tables=tables,
            )
            if unattended is not None and unattended.also is not None:
                answer = "\n\n".join(part for part in (recorder.content(), *tables) if part)
                _send_answer(username, unattended, unattended.also, answer)
        reports.flush(conversation_id)
        if not approved:
            _send_next_queued(ended)

    try:
        follower = turn.drive(
            _record_stream(
                chunks, recorder, conversation_id, username, ticket, recorded, source=source
            ),
            wrap=_carried,
            then=then,
        )
    except BaseException:
        if allowance is not None:
            routine_trading.stop_answering(conversation_id, allowance)
        raise
    response = Response(follower, mimetype="text/event-stream")
    for header, value in SSE_HEADERS.items():
        response.headers[header] = value
    return response


def _send_answer(
    username: str, unattended: _Unattended, also: report_delivery.AlsoSend, answer: str
) -> None:
    """Send a check-back's answer to the channels it chose. Never raises."""
    if not answer.strip():
        return
    try:
        report_delivery.deliver_answer(
            also.check_back_id,
            username,
            also.send_to,
            inbox.subject_of(unattended.opening),
            answer,
            places=also.places,
        )
    except Exception:
        logger.exception("Could not send check-back %s's answer on", also.check_back_id)


def _pinged_requests(chunks: Iterable[str], username: str) -> Iterator[str]:
    """``chunks``, each engine request still waiting on the trader pinged to their phone.

    A request a trading routine allowed is passed on marked as answered, and
    pings nobody.
    """
    try:
        for chunk in chunks:
            if chunk.startswith("data: ") and '"engine_request"' in chunk:
                _ping_request(chunk, username)
            yield chunk
    finally:
        close = getattr(chunks, "close", None)
        if close is not None:
            close()


def _ping_request(chunk: str, username: str) -> None:
    try:
        frame = json.loads(chunk[6:])
    except ValueError:
        return
    if (
        isinstance(frame, dict)
        and frame.get("type") == "engine_request"
        and frame.get("answered_by") is None
    ):
        inbox.ping_request(username, str(frame.get("request_id") or ""))


def _approved_alone(
    recorder: _TurnRecorder, unattended: _Unattended | None
) -> tuple[tuple[str, str], ...] | None:
    """The calls a trading routine's run paused on and approves itself, if it may.

    Never calls sent beside ``ask_trader``: the trader's answer may change them.
    """
    if unattended is None or unattended.allowance is None or recorder.confirm is None:
        return None
    if recorder.questions():
        return None
    calls = routine_trading.order_calls(recorder.confirm)
    if calls is None or not unattended.allowance.take(len(calls)):
        return None
    return calls


def _resume_alone(
    username: str,
    conversation_id: int,
    recorder: _TurnRecorder,
    unattended: _Unattended,
    calls: tuple[tuple[str, str], ...],
) -> bool:
    """Resume a trading routine's run on the order calls it approved; False when it cannot,
    as when the routine was deleted, paused or stopped trading on its own since."""
    allowance = unattended.allowance
    if allowance is None:
        return False
    confirm = recorder.confirm or {}
    body = {
        "run_id": str(confirm.get("run_id") or ""),
        "session_id": str(confirm.get("session_id") or ""),
        "conversation_id": conversation_id,
        "decisions": [{"id": call_id, "approved": True, "tool": tool} for call_id, tool in calls],
        "surface": "chat",
        "web_search": True,
        "trading_enabled": True,
    }

    def start(ticket: stream_registry.StreamTicket):
        if not routine_trading.still_trades(allowance.routine_id, allowance.user_id):
            return None
        api_key, error = _preconditions_for(username, api_model=False)
        if error:
            return error
        return _resume_paused_run(ticket, username, api_key, body, unattended=unattended)

    try:
        answer = _with_stream_slot(start, background=True)
    except Exception:
        logger.exception("Could not resume a routine's run in conversation %s", conversation_id)
        return False
    if isinstance(answer, Response) and answer.is_streamed:
        answer.close()
        return True
    return False


def _carried[**P, R](work: Callable[P, R]) -> Callable[P, R]:
    """``work`` with the request's context where there is one, else the app's.

    A turn the clock starts has no request; its driver still needs the app.
    """
    if has_request_context():
        return copy_current_request_context(work)
    app: Flask = current_app._get_current_object()  # type: ignore[attr-defined]

    @functools.wraps(work)
    def in_app(*args: P.args, **kwargs: P.kwargs) -> R:
        with app.app_context():
            return work(*args, **kwargs)

    return in_app


def _send_next_queued(turn: live_turns.LiveTurn) -> None:
    """Send the messages waiting in a conversation whose answer just ended.

    Messages steered into it that it never took in wait again, first. A newer
    turn already running there sends them when it ends instead. A run
    paused for the trader's approval has not ended for them: its messages wait
    for the run it resumes into. Nor has one that asked the trader questions:
    their next message answers those, so a waiting one is never sent as the
    answer for them.
    """
    conversation_id = turn.conversation_id
    if agent_db.unsteer_queued(conversation_id):
        agent_events.queue_changed(conversation_id)
    if turn.paused or turn.asked or live_turns.busy(conversation_id, turn.user_id):
        return
    _drain_queue(conversation_id, turn.user_id)


def _drain_queue(conversation_id: int, username: str) -> bool:
    """Start the waiting messages as the chat's next turn, with no page following it.

    The messages that go together (:func:`agent_db.take_queued_group`) are one
    message to the bot. Ones that came from a chat app are followed there, so
    the answer reaches the trader where they asked. Messages that cannot start
    go back in their place, for the trader to send or remove.

    Returns:
        Whether a turn started.
    """
    items = agent_db.take_queued_group(conversation_id)
    if not items:
        return False
    options = dict(items[0]["options"])
    channel = options.pop("channel", None)
    chart = _newest_chart([item["options"] for item in items])
    if chart is not None:
        options[agent_db.QUEUED_CHART_FIELD] = chart
    queued_on = options.get("surface")
    body = {
        **options,
        "message": agent_db.steer_text(item["content"] for item in items),
        "conversation_id": conversation_id,
        "surface": (
            queued_on
            if queued_on in tools_module.CHAT_SURFACES
            else _surface_of_chat(conversation_id, username)
        ),
    }
    switches_off: frozenset[str] = frozenset()
    if isinstance(channel, Mapping):
        body[CHAT_APP_FIELD] = True
        switches_off = _chat_app_switches_off(bool(channel.get("trading")))

    def start(ticket: stream_registry.StreamTicket):
        api_key, error = _preconditions_for(username, api_model=False)
        if error:
            return error
        return _start_chat_turn(ticket, username, api_key, body, switches_off=switches_off)

    try:
        response = _with_stream_slot(start)
    except Exception:
        logger.exception("Could not send a waiting question in conversation %s", conversation_id)
        response = None
    agent_events.queue_changed(conversation_id)
    if isinstance(response, Response) and response.is_streamed:
        if not isinstance(channel, Mapping) or not chat_bridge.deliver(
            channel, username, conversation_id, _followed(response)
        ):
            live_turns.go_on_unfollowed(conversation_id, username)
            response.close()
        return True
    agent_db.restore_queued_group(items)
    logger.warning("A waiting question in conversation %s could not start", conversation_id)
    return False


def _refused_turn(answer: Any) -> TurnStart:
    response, status = answer if isinstance(answer, tuple) else (answer, answer.status_code)
    payload = response.get_json(silent=True) or {}
    return TurnStart(
        busy=payload.get("kind") == engine_chat.ERROR_KIND_BUSY,
        reason=str(payload.get("message") or f"The turn could not start ({status})."),
    )


def _allowance_of(
    options: Mapping[str, Any], origin: str | None, user_id: str
) -> routine_trading.Allowance | None:
    routine_id = options.get(routine_trading.OPTION)
    if origin != routines.ORIGIN or type(routine_id) is not int:
        return None
    return routine_trading.Allowance(routine_id, user_id)


def _start_server_turn(
    user_id: str,
    conversation_id: int,
    message: str,
    options: Mapping[str, Any],
    origin: str | None,
    switches_off: frozenset[str] = frozenset(),
) -> Any:
    """Start a turn no request asked for: the streamed response, or the refusal.

    A turn with an ``origin`` is the server's own, counted as background; one
    without carries the trader's words from a chat app. ``switches_off`` names
    the switches the starter knows keep an ability off.
    """
    search_words = str(options.get("search_words") or "")
    allowance = _allowance_of(options, origin, user_id)
    also = report_delivery.also_send_of(options) if origin is not None else None
    body = {
        "message": message,
        "conversation_id": conversation_id,
        "surface": "chat",
        "web_search": options.get("web_search", True) is not False,
        "trading_enabled": bool(options.get("trading_enabled", False)),
        CHAT_APP_FIELD: options.get(CHAT_APP_FIELD) is True,
        report_delivery.SENT_AS_TEXT: (
            also is not None or options.get(report_delivery.SENT_AS_TEXT) is True
        ),
    }

    def start(ticket: stream_registry.StreamTicket):
        api_key, error = _preconditions_for(user_id, api_model=False)
        if error:
            return error
        return _start_chat_turn(
            ticket,
            user_id,
            api_key,
            body,
            origin=origin,
            search_words=search_words,
            allowance=allowance,
            switches_off=switches_off,
            also=also,
        )

    return _with_stream_slot(start, background=origin is not None)


def start_unattended_turn(
    user_id: str,
    conversation_id: int,
    message: str,
    options: Mapping[str, Any],
    origin: str,
) -> TurnStart:
    """Start a turn in ``user_id``'s chat with no page following it, as a check-back or a
    routine does.

    ``options`` are the switches the turn asks for, and its ``search_words``,
    words the trader typed that its web searches are built from. Its message is
    stored with ``origin``.
    """
    answer = _start_server_turn(user_id, conversation_id, message, options, origin)
    if isinstance(answer, Response) and answer.is_streamed:
        answer.close()
        return TurnStart(started=True)
    return _refused_turn(answer)


def start_channel_turn(
    user_id: str, conversation_id: int, message: str, trading: bool
) -> FollowedTurn:
    """Start a turn of words the trader sent from a paired chat app, and keep following it.

    The words are stored as the trader's own, as if typed on the page. The
    frames come back still followed, so a call that waits on the trader keeps
    the turn going until the app answers it or closes them.
    """
    return _followed(
        _start_server_turn(
            user_id,
            conversation_id,
            message,
            {"trading_enabled": trading, CHAT_APP_FIELD: True},
            None,
            _chat_app_switches_off(trading),
        )
    )


def _chat_app_switches_off(trading: bool) -> frozenset[str]:
    """The switch that keeps orders off in a chat app's turn, when it does."""
    return frozenset() if trading else frozenset({Switch.CHAT_APP_TRADING.value})


def queue_channel_message(
    user_id: str, conversation_id: int, words: str, channel: Mapping[str, Any]
) -> bool:
    """Keep words a chat app sent while the chat's turn ran, for the chat's next turn.

    They are answered in the app they came from (:func:`chat_bridge.deliver`),
    and start at once when the turn ended meanwhile. Whether they were kept.
    """
    body = {"message": words, "trading_enabled": bool(channel.get("trading"))}
    item, refusal = _queue_from_body(conversation_id, user_id, body, channel=channel)
    if refusal is not None:
        return False
    _follow_up(conversation_id, user_id, [item], follow_ups.QUEUE)
    return True


def start_channel_resume(
    user_id: str, conversation_id: int, resume: ChannelResume, trading: bool
) -> FollowedTurn:
    """Resume a paused run with the decision the trader pressed in a chat app, and follow it."""
    body = {
        "run_id": resume.run_id,
        "session_id": resume.session_id,
        "conversation_id": conversation_id,
        "decisions": [
            {"id": call_id, "approved": resume.approved, "tool": tool}
            for call_id, tool in resume.calls
        ],
        "surface": "chat",
        "web_search": True,
        "trading_enabled": trading,
        CHAT_APP_FIELD: True,
    }

    def start(ticket: stream_registry.StreamTicket):
        api_key, error = _preconditions_for(user_id, api_model=False)
        if error:
            return error
        return _resume_paused_run(ticket, user_id, api_key, body)

    return _followed(_with_stream_slot(start))


def background_engine(owner: run_queue.Owner) -> str | None:
    """The engine kind a background turn of ``owner`` runs on; None for an API model.

    Chosen as :func:`_turn_bot` chooses for the turn itself: the chat's own
    model, else its bot's, else the default or the last pick. A model that
    cannot be read answers None; the engine's own claim still holds an engine
    turn to the background caps.
    """
    body: dict[str, Any] = (
        {"bot_id": owner.bot_id}
        if owner.conversation_id is None
        else {"conversation_id": owner.conversation_id}
    )
    turn_bot, error = _turn_bot(owner.user_id, body, "chat")
    if error is not None or turn_bot is None:
        return None
    row = engine_chat.engine_row(turn_bot.model_id)
    named = engine_chat.parse_model_name(str(row.model_name or "")) if row is not None else None
    return named.engine_kind if named is not None else None


def _followed(answer: Any) -> FollowedTurn:
    if isinstance(answer, Response) and answer.is_streamed:
        return FollowedTurn(TurnStart(started=True), answer.response)
    return FollowedTurn(_refused_turn(answer), None)


def _store_answer(recorder: _TurnRecorder, conversation_id: int) -> dict | None:
    """Write the answer the recorder holds, when it has anything; its row, or None."""
    if not recorder.has_content():
        return None
    row, _error = agent_db.add_message(
        conversation_id,
        "assistant",
        recorder.content(),
        tools=recorder.tools or None,
        notices=recorder.sidecar() or None,
    )
    return row


def _store_steer(recorder: _TurnRecorder, conversation_id: int, payload: dict[str, Any]) -> str:
    """Store the answer so far, then the message sent mid-answer; the frame, with both rows.

    What the engine writes next is a new answer, so the chat reads the same
    whether it was followed live or opened later.
    """
    content = prompts.without_turn_context(str(payload.get("content") or ""))
    answer = _store_answer(recorder, conversation_id)
    recorder.restart()
    question, _error = agent_db.add_message(conversation_id, "user", content, sent_mid_turn=True)
    if agent_db.settle_steered(conversation_id, content):
        agent_events.queue_changed(conversation_id)
    return sse(
        Steered(
            content=content,
            message_id=question["id"] if question else "",
            answer_id=answer["id"] if answer else "",
        )
    )


def _crossed_fresh_start(recorder: _TurnRecorder, conversation_id: int) -> bool:
    """Whether the chat was started fresh after the turn began reading it."""
    return (
        recorder.fresh_start is not None
        and compaction.fresh_start_id(conversation_id) != recorder.fresh_start
    )


def _persist_turn(recorder: _TurnRecorder, conversation_id: int, username: str) -> None:
    """Write the finished turn, and bind the conversation to its agno session.

    Nothing of the chat above a fresh start reaches a turn below it: a turn
    that began reading the chat before a fresh start stores neither its answer
    nor its session, and no turn binds the chat to a session a fresh start left
    (an approval resumed from the Inbox included).

    Never raises. A conversation that could not be written is a lost transcript;
    failing the response the operator already received would be worse.
    """
    try:
        if _crossed_fresh_start(recorder, conversation_id):
            logger.warning(
                "A fresh start of conversation %s landed while its turn read the chat; "
                "the turn's answer and session are not kept",
                conversation_id,
            )
            return
        if recorder.session_id and not compaction.retired(conversation_id, recorder.session_id):
            row = agent_db.get_conversation(conversation_id, username)
            if row is not None and row.agno_session_id != recorder.session_id:
                agent_db.update_conversation(
                    conversation_id, username, agno_session_id=recorder.session_id
                )
        _store_answer(recorder, conversation_id)
    except Exception:
        logger.exception("Could not persist the agent turn for conversation %s", conversation_id)


# ---------------------------------------------------------------------------
# Chat
# ---------------------------------------------------------------------------


def _engine_chat_ready() -> bool:
    """Whether a ready engine row lets the Agent chat answer with no API default.

    Its engine must run on this server, and its program must still be the one
    that passed the safety Test, or be in its Test after an update, which the
    turn is then told to wait for.
    """
    return any(
        engine_discovery.never_runs_here(get_spec(kind)) is None
        and (
            not engine_confinement.program_changed(kind, fingerprint) or engine_retest.running(kind)
        )
        for kind, fingerprint in known_engines(agent_db.ready_engine_fingerprints()).items()
    )


def _not_configured():
    return _error(
        "No model is configured for the agent. Add a model, test its credentials and set it "
        "as the default before chatting, or switch your model back on in Agent settings > "
        "Models.",
        409,
        {"kind": "config", "configured": False},
    )


def _api_model_gate(surface: str, model_id: Any):
    """The 409 for an API-model turn with no API-model default, or None.

    A turn that names its model while an engine row is the default goes on:
    the build resolves the model it names.
    """
    if agent_db.is_configured():
        return None
    if model_id not in (None, "") and agent_db.get_default_model() is not None:
        return None
    if not _engine_chat_ready():
        return _not_configured()
    if surface in tools_module.CHAT_SURFACES:
        sentence = (
            "No model is picked yet. Make a model the default in Agent settings, and chats "
            "from your chat apps and routines run on it. Or pick an engine in the Agent "
            "chat's model menu, and they run on the one you picked last."
        )
    else:
        sentence = (
            "Engines answer in the Agent chat and the trading panel. To ask here, add an API "
            "model and make it the default."
        )
    return _error(sentence, 409, {"kind": "config"})


def _chat_preconditions(*, api_model: bool = True):
    """``(username, api_key, error_response)`` shared by every chat route.

    The setup gate is enforced here rather than in the browser: a request that
    arrives with nothing configured is answered 409 before a response is opened,
    so a client that skipped the gate gets an error it can read instead of an
    empty stream. A route that may serve an engine turn passes ``api_model``
    False and holds its API-model turns to :func:`_api_model_gate` itself,
    because an engine turn, on the default or on a picked row, has checks of
    its own.
    """
    username = _current_user()
    if not username:
        return None, None, _error("Not authenticated", 401)
    api_key, error = _preconditions_for(username, api_model=api_model)
    return (None, None, error) if error else (username, api_key, None)


def _preconditions_for(username: str, *, api_model: bool = True):
    """``(api_key, error_response)`` for a turn of ``username``'s, with or without a request."""
    if not agent_db.saved_keys_hidden():
        return None, _error(
            "OpenAlgo could not read its saved keys yet, so chats wait until it can. "
            "Try again in a moment.",
            503,
        )
    if api_model and not agent_db.is_configured():
        return None, _not_configured()
    api_key = _openalgo_api_key(username)
    if not api_key:
        return None, _no_api_key()
    return api_key, None


def _no_api_key():
    return _error(
        "This deployment has no OpenAlgo API key. Generate one at /apikey "
        "so the agent's tools can reach the platform.",
        409,
        {"kind": "config"},
    )


def _surface_of(body: dict) -> tuple[str, str | None]:
    """Read and validate the requested surface."""
    surface = str(body.get("surface") or "chat").strip().lower()
    if surface not in agent_db.SURFACES:
        return "chat", f"surface must be one of: {', '.join(agent_db.SURFACES)}"
    return surface, None


def _reasoning_effort_of(body: dict) -> tuple[str | None, str | None]:
    """Read and validate an optional per-run reasoning effort."""
    raw = body.get("reasoning_effort")
    if raw is None or raw == "":
        return None, None
    effort = str(raw).strip().lower()
    if effort not in agent_db.REASONING_EFFORTS:
        return None, (f"reasoning_effort must be one of: {', '.join(agent_db.REASONING_EFFORTS)}")
    return effort, None


def _model_id_of(agent: Any) -> str | None:
    """The LiteLLM model id the built agent will bill against.

    Read off the constructed model rather than resolved a second time: a second
    resolution is another database read and another chance for the two to
    disagree, and the translator only needs this to price the turn from
    LiteLLM's own table.

    Args:
        agent: The agno agent that was just built.

    Returns:
        The model id, or None when the agent does not expose one.
    """
    model_id = getattr(getattr(agent, "model", None), "id", None)
    return str(model_id) if model_id else None


def _operator_history(conversation_id: int) -> str:
    """The operator's own earlier messages in a conversation, newest last.

    Only ``user`` rows the operator typed, which hold exactly what they typed:
    the route stores the typed text and never the composed input, so an attached
    file's contents are not in them, and an assistant reply, which can quote a web
    page, is not either. That is what makes these words safe to treat as the
    operator's own.

    **Each message is redacted whole, before anything is cut.** Redaction
    recognises a credential by its prefix, its length and the words around it, so
    a cut made first can leave the tail of a key that no pattern recognises, and
    that tail would then be a word the operator "typed". The text is therefore
    only ever shortened by dropping whole oldest messages, and a single message
    longer than the budget is cut at whitespace, never inside a token.

    Args:
        conversation_id: The conversation to read.

    Returns:
        The redacted messages joined by newlines, at most
        :data:`MAX_OPERATOR_HISTORY_MESSAGES` of them and
        :data:`MAX_OPERATOR_HISTORY_CHARS` characters, keeping the newest. Empty
        when there is none, when the store cannot be read, or when the redactor is
        unavailable, because this runs where nothing may raise and an unredacted
        history is never the fallback.
    """
    try:
        # The redactor lives with the web tools, which need the optional agno
        # package; without it there are no web tools to feed.
        from services.agent.tools.websearch import redact

        rows = agent_db.list_messages(conversation_id, limit=64)
    except Exception:
        logger.exception("Could not read the earlier messages of conversation %s", conversation_id)
        return ""

    typed = [str(row.get("content") or "") for row in rows if isinstance(row, dict) and _typed(row)]
    cleaned: list[str] = []
    for text in typed[-MAX_OPERATOR_HISTORY_MESSAGES:]:
        try:
            whole = redact(text).strip()
        except Exception:
            logger.exception("Could not redact an earlier message; leaving it out")
            continue
        if whole:
            cleaned.append(whole)

    # Whole oldest messages go first, so no token is ever cut.
    while len(cleaned) > 1 and len("\n".join(cleaned)) > MAX_OPERATOR_HISTORY_CHARS:
        cleaned.pop(0)
    joined = "\n".join(cleaned)
    if len(joined) <= MAX_OPERATOR_HISTORY_CHARS:
        return joined

    # One message alone is over the budget: keep its end, and drop the partial
    # word the cut landed in. It was redacted whole above, so what is left is
    # complete tokens only.
    tail = joined[-MAX_OPERATOR_HISTORY_CHARS:]
    if not joined[-MAX_OPERATOR_HISTORY_CHARS - 1].isspace():
        parts = tail.split(None, 1)
        tail = parts[1] if len(parts) > 1 else ""
    return tail


def _build_context(
    username: str,
    api_key: str,
    body: dict,
    conversation_id: int,
    surface: str,
    operator_message: str = "",
    viz_sink: list | None = None,
    web_search: bool = True,
) -> ToolContext:
    """Build the run's tool context.

    ``trading_enabled`` here is only the session asking. The builder ANDs it with
    the operator's database setting, so a session that asks for order tools while
    trading is off in settings still does not get them.

    ``web_search`` is the composer's own switch for this turn, and off means the
    web search toolkit is not built, so its two tools are not in the request the
    provider receives. That is the only reading of the switch that is true: a
    tool the model can still see is a tool it can still call, and an instruction
    not to would be a preference rather than a control.

    A turn whose body sets :data:`CHAT_APP_FIELD` gets no data tool cards: its
    answer goes to a chat app, which cannot show one, so the data tools neither
    draw a card nor tell the model one is on screen. Neither that turn nor one
    whose body sets ``report_delivery.SENT_AS_TEXT`` shows a connector's view,
    and the latter is told which of its figures must be written out.

    ``operator_message`` is the turn's own message from the person, and it is
    the surface's job to supply it. The web search taint boundary builds every
    outbound query from it and refuses outright when it is missing, so a route
    that forgets it does not degrade search, it disables it. It is passed
    explicitly rather than read out of ``body`` because the resume route has no
    new message and has to recover the one that opened the run.

    ``viz_sink`` is the list a chart tool leaves its payload on. It is created
    per request and passed here rather than made by this function, because the
    route also has to hand the *same* list to the streaming call, which is what
    turns a queued payload into a frame. ``ToolContext.from_session_state``
    copies ``extras`` shallowly, so every toolkit the run builds shares this one
    list rather than a copy of it.

    This runs after the conversation row exists and outside the caller's
    ``try``, so nothing in it may raise: an exception here answers a JSON client
    with a 500 HTML page and leaves behind the empty conversation
    ``_discard_empty_conversation`` exists to clean up.
    """
    chart_context = body.get("chart_context")
    extras: dict = {"user_message": operator_message} if operator_message else {}
    history = _operator_history(conversation_id)
    if history:
        extras["operator_history"] = history
    if isinstance(chart_context, dict):
        extras["chart_context"] = chart_context
    if viz_sink is not None:
        extras[viz_sink_module.SINK_KEY] = viz_sink
    extras[live_frames.LIVE_KEY] = live_frames.LiveFrames()
    extras[web_sources_module.KEY] = web_sources_module.WebPageLog()
    extras[data_results.KEY] = data_results.TurnResults()
    sent_as_text = body.get(report_delivery.SENT_AS_TEXT) is True
    if sent_as_text:
        extras[tools_module.SENT_AS_TEXT_KEY] = True
    if body.get(CHAT_APP_FIELD) is True:
        extras[tools_module.CHAT_APP_KEY] = True
    else:
        extras[snapshot_cards.KEY] = snapshot_cards.SnapshotCards()
        if not sent_as_text:
            extras[mcp_views.KEY] = True
    return ToolContext(
        api_key=api_key,
        conversation_id=conversation_id,
        surface=surface,
        user_id=username,
        trading_enabled=_trading_capability(body, surface),
        web_search_enabled=bool(web_search),
        analyzer_mode=_analyzer_mode(),
        extras=extras,
        switches_off=(
            frozenset({Switch.VOICE_TRADING.value})
            if _voice_trading_off(body, surface)
            else frozenset()
        ),
    )


def _voice_trading_off(body: dict, surface: str) -> bool:
    """Whether a spoken run asked for orders and its own voice switch keeps them off."""
    if surface != tools_module.SURFACE_VOICE or not body.get("trading_enabled"):
        return False
    try:
        return not agent_settings.get_voice_config().get("voice_trading_enabled")
    except Exception:
        logger.exception("Could not read the voice trading switch to name it")
        return False


def _trading_capability(body: dict, surface: str) -> bool:
    """Whether this run may build a mutating toolkit.

    The request asks, and on the chat surface the request is the whole answer:
    the switch narrows which toolkits are built, and the risk guard inside the
    tool body is what actually stands between a sentence and a broker.

    The spoken surface adds a second, server-side narrowing. `voice_trading_enabled`
    is read here rather than trusted from the body, because the body is written
    by a browser and this is the only place that can refuse to widen. It can
    only ever remove the capability: a run that did not ask for trading does not
    acquire it by being spoken.

    Args:
        body: The request body.
        surface: The run's surface.

    Returns:
        True when mutating toolkits may be built for this run.
    """
    asked = bool(body.get("trading_enabled", False))
    if not asked or surface != tools_module.SURFACE_VOICE:
        return asked
    try:
        from services.agent import settings as agent_settings

        config = agent_settings.get_voice_config()
        return bool(config.get("trading_effective"))
    except Exception:
        # Fail closed: an unreadable setting withholds the capability rather
        # than handing a spoken run an order toolkit by accident.
        logger.exception("Could not read voice trading configuration; withholding order tools")
        return False


def _web_search_of(body: dict) -> bool:
    """Whether this turn may reach the public web.

    Absent means on, which is the behaviour every caller had before the switch
    existed and what the module's own acceptance criteria ask for: search works
    out of the box with nothing configured. Only an explicit false withholds the
    tools.

    A string is read as well as a boolean. A switch that only understood JSON
    ``false`` would be silently on for a client that sent ``"false"``, and the
    direction of that mistake is the wrong one.

    Args:
        body: The request body.

    Returns:
        True when the web search toolkit should be built for this turn.
    """
    raw = body.get("web_search")
    if raw is None:
        return True
    if isinstance(raw, str):
        return raw.strip().lower() not in ("false", "0", "off", "no", "")
    return bool(raw)


def _turn_question_row(conversation_id: int) -> dict[str, Any]:
    """The message that started the conversation's newest turn.

    A resumed run carries only the approval decisions, so everything the
    original turn was started with has to come back out of the store. That is
    the operator's own message, which the web search boundary builds every
    outbound query from, and the run options the turn was built with, which
    :func:`_run_options_of` reads off the same row.

    SECURITY: a message the answer took in mid-turn joined that turn and
    carries no run options of its own. Read as the question, it would resume
    a Sandbox run with Live orders and give back a web search the question
    had off, so it is passed over.

    A read failure degrades to an empty row rather than raising: the resumed run
    then loses the message and the options, which is a worse answer, not a
    failed one.

    Args:
        conversation_id: The conversation being resumed.

    Returns:
        The last user message row, or an empty mapping when there is none.
    """
    try:
        rows = agent_db.list_messages(conversation_id)
    except Exception:
        logger.exception("Could not read the last user turn for conversation %s", conversation_id)
        return {}
    for row in reversed(rows):
        if row.get("role") == "user" and not row.get("sent_mid_turn"):
            return dict(row)
    return {}


def _typed(row: Mapping[str, Any]) -> bool:
    """Whether a stored row holds words the operator typed.

    SECURITY: a ``user`` row the server wrote, such as a check-back's opening,
    holds words the model chose. Counting them as typed would let the model
    put any words it read into an outbound search query.
    """
    return row.get("role") == "user" and not row.get("origin")


def _last_typed_message(conversation_id: int) -> str:
    """The newest message the operator typed in a conversation; empty when there is none."""
    try:
        rows = agent_db.list_messages(conversation_id)
    except Exception:
        logger.exception("Could not read the messages of conversation %s", conversation_id)
        return ""
    return next((_operator_message_of(row) for row in reversed(rows) if _typed(row)), "")


def _operator_words(
    message: str, origin: str | None, conversation_id: int, search_words: str = ""
) -> str:
    """The operator's message for a turn's web search boundary: its own, or for a turn
    the server opened, the words it was started with, else the last one they typed."""
    if origin is None:
        return message
    return search_words or _last_typed_message(conversation_id)


def _typed_task(values: Mapping[str, Any]) -> dict[str, Any]:
    """A routine's checked fields from the page, where the trader typed its task."""
    return routines.with_search_words(values, str(values.get("task") or ""))


def _operator_message_of(row: dict[str, Any]) -> str:
    """The operator's own text from a stored user row.

    Args:
        row: A row from :func:`_turn_question_row`.

    Returns:
        The message, or an empty string. Empty refuses web search rather than
        searching on something unverified.
    """
    content = row.get("content")
    return content if isinstance(content, str) and content.strip() else ""


def _run_options_notice(
    effort: str | None,
    runtime_lines: list[str],
    web_search: bool,
    files: list[dict[str, Any]] | None = None,
    *,
    paper: bool = False,
    search_words: str = "",
    switches_off: frozenset[str] = frozenset(),
    surface: str | None = None,
) -> list[dict[str, Any]] | None:
    """Store what a turn was built with, beside the message that opened it.

    The resume route receives neither the reasoning effort, nor the chart
    context, nor the web search switch: the client posts only the decisions.
    Recording them on the user row is what lets a resumed run be built the same
    way the original was, rather than silently dropping to the platform default
    and to no chart awareness at all.

    **The web search switch is the one that matters for safety here.** A turn
    sent with search off that pauses on a confirmation would otherwise come back
    with the search tools in its schema, because the resume route builds a fresh
    agent and would have nothing telling it the switch was off. The operator
    approving an order is not asking to lift a switch they set on the question.
    It is stored as an explicit false, so a stored ``off`` and a row written
    before this existed stay distinguishable. A paper turn is stored the same
    way: an order approved after its bot was switched to live still goes to the
    sandbox, where the question sent it.

    The chart context is stored **already rendered** into the same bounded lines
    the prompt would carry, so what comes back is exactly what goes into the
    prompt and no second, unbounded shape is persisted.

    Args:
        effort: The reasoning effort the request asked for, if any.
        runtime_lines: The rendered chart-context lines, if any.
        web_search: Whether this turn was allowed to reach the web.
        files: Attachment metadata, if the turn carried any.
        paper: Whether this turn's orders go to the sandbox.
        search_words: The trader's words a server-opened turn searches with.
        switches_off: The switches the turn's starter knew keep an ability off,
            such as a chat app's, so a resumed run names the same ones.
        surface: The surface the turn was asked on, which a run resumed from
            the Inbox runs on again.

    Returns:
        The notices list, or None when the turn carried nothing worth
        recording. Each entry's ``type`` is unknown to the client's hydrator,
        which ignores what it does not recognise, so a user row still renders as
        plain text.
    """
    entry: dict[str, Any] = {"type": RUN_OPTIONS_NOTICE}
    if effort:
        entry["reasoning_effort"] = effort
    if runtime_lines:
        entry["runtime_lines"] = list(runtime_lines)
    if not web_search:
        entry["web_search"] = False
    if paper:
        entry["paper"] = True
    if search_words:
        entry["search_words"] = search_words
    if switches_off:
        entry["switches_off"] = sorted(switches_off)
    if surface:
        entry["surface"] = surface

    notices: list[dict[str, Any]] = [entry] if len(entry) > 1 else []
    if files:
        notices.append({"type": ATTACHMENTS_NOTICE, "items": files})
    return notices or None


@dataclass(frozen=True)
class _RunOptions:
    """What a stored turn was built with; see :func:`_run_options_notice`."""

    effort: str | None = None
    runtime_lines: tuple[str, ...] = ()
    web_search: bool = True
    paper: bool = False
    search_words: str = ""
    switches_off: frozenset[str] = frozenset()
    surface: str | None = None


def _run_options_of(row: dict[str, Any]) -> _RunOptions:
    """Recover the run options a stored turn was built with.

    Every value is re-validated on the way out. The row is our own write, but a
    stored value reaching ``build_agent`` unchecked is exactly the shape of
    mistake that outlives the code that wrote it.

    Args:
        row: A row from :func:`_turn_question_row`.

    Returns:
        The options. Web search defaults to on, matching a row written before
        the switch existed and the behaviour of a client that sends no switch.
    """
    notices = row.get("notices")
    if not isinstance(notices, list):
        return _RunOptions()

    for entry in notices:
        if not isinstance(entry, dict) or entry.get("type") != RUN_OPTIONS_NOTICE:
            continue
        effort = str(entry.get("reasoning_effort") or "").strip().lower()
        if effort not in agent_db.REASONING_EFFORTS:
            effort = ""
        raw_lines = entry.get("runtime_lines")
        lines = (
            [
                str(line)[:200]
                for line in raw_lines[: prompts.MAX_CHART_CONTEXT_LINES]
                if isinstance(line, str)
            ]
            if isinstance(raw_lines, list)
            else []
        )
        words = entry.get("search_words")
        off = entry.get("switches_off")
        asked_on = entry.get("surface")
        return _RunOptions(
            effort or None,
            tuple(lines),
            entry.get("web_search") is not False,
            entry.get("paper") is True,
            words[: routines.SEARCH_WORDS_CHARS] if isinstance(words, str) else "",
            frozenset(value for value in off if isinstance(value, str) and value in _SWITCH_VALUES)
            if isinstance(off, list)
            else frozenset(),
            asked_on if asked_on in agent_db.SURFACES else None,
        )
    return _RunOptions()


def _with_resolved_capabilities(payload: Any) -> Any:
    """Overlay the capabilities LiteLLM knows onto a serialised model row.

    ``supports_reasoning`` is an operator checkbox in the database, and the
    builder does not trust it on its own: LiteLLM decides for any model it
    knows, and the checkbox only fills in for one it has never heard of. If the
    API handed the raw column to the client, the picker would offer a reasoning
    control the run would ignore, or hide one the run would honour, and the two
    would disagree without either being wrong on its own terms.

    So the resolved answer is computed once and used both places. This is a
    presentation overlay rather than a write: the operator's own choice stays in
    the column exactly as they set it.

    Args:
        payload: One serialised model dict, or a list of them.

    Returns:
        The same shape, with ``supports_reasoning`` resolved, and
        ``supports_pdf`` and ``context_window`` (the catalogue's input window,
        or None), which have no column, added. An engine row instead gets
        ``sign_in_needed``: the sentence a turn on it is refused with while
        OpenAlgo's own sign-ins lack its model's provider, else None.
    """
    if isinstance(payload, list):
        return [_with_resolved_capabilities(item) for item in payload]
    if not isinstance(payload, dict):
        return payload

    kind = str(payload.get("provider_kind") or "")
    name = str(payload.get("model_name") or "")
    if kind == ENGINE_PROVIDER_KIND:
        return {**payload, "sign_in_needed": engine_chat.row_sign_in(name)}
    if not kind or not name:
        return payload

    try:
        litellm_id = litellm_model_id(kind, name)
        resolved = reasoning_capable(litellm_id, bool(payload.get("supports_reasoning")))
        reads_pdf = pdf_capable(litellm_id)
    except Exception:
        logger.exception("Could not resolve reasoning support for %s/%s", kind, name)
        return payload

    return {
        **payload,
        "supports_reasoning": resolved,
        "supports_pdf": reads_pdf,
        "context_window": catalog.input_window(litellm_id),
    }


def _analyzer_mode() -> bool:
    """Whether the platform analyzer toggle is on, defaulting to live.

    ``get_analyze_mode`` reads ``openalgo.db`` on a cold cache, so the first
    chat request a worker serves can fail here on a database that is busy or
    not yet migrated.

    **False, not True, is the safe default.** This flag feeds the risk guard's
    "analyzer mode if required" check, so claiming analyzer mode when it cannot
    be read would satisfy that gate on an unverified assumption and let a live
    order through. Reporting live means an operator who requires analyzer mode
    has their order refused, which is the failure worth having.
    """
    try:
        return bool(get_analyze_mode())
    except Exception:
        logger.exception("Could not read the analyzer mode; treating the run as live")
        return False


def _discard_empty_conversation(opened_here: bool, conversation_id: int, username: str) -> None:
    """Remove a conversation this request opened and never wrote a message to.

    Only ever called on a build failure, and only for a conversation created in
    the same request, so an existing conversation is never touched. Failure is
    swallowed: an orphan row is untidy, and turning it into a second error would
    replace a useful message about the model with a useless one about cleanup.

    Args:
        opened_here: Whether this request created the conversation.
        conversation_id: The conversation to remove.
        username: The owner, for the owner-scoped delete.
    """
    if not opened_here:
        return
    try:
        agent_db.delete_conversation(conversation_id, username)
    except Exception:
        logger.exception("Could not discard the empty conversation %s", conversation_id)


@agent_bp.route("/api/chat/stream", methods=["POST"])
@check_session_validity
@_stream_limit
def chat_stream():
    """Stream one turn of a conversation as Server-Sent Events.

    Everything that can fail happens before the response is opened: the setup
    gate, the conversation lookup, model resolution and agent construction. A
    bad model id is therefore a clean HTTP error rather than an answer that dies
    halfway through.

    The frames are ``data: {json}`` with no ``event:`` line, discriminated on a
    ``type`` field. A run that pauses for a confirmation ends on a ``confirm``
    frame with **no** ``done`` after it, and the client resumes it at
    ``/chat/confirm``.
    """
    return _with_stream_slot(_chat_stream_body)


def _chat_stream_body(ticket: stream_registry.StreamTicket):
    """The work of :func:`chat_stream`, holding a stream slot."""
    username, api_key, error = _chat_preconditions(api_model=False)
    if error:
        return error

    body, error = _json_body()
    if error:
        return error
    busy = _busy_conversation(username, body.get("conversation_id"))
    if (
        busy is not None
        and _asked_on_a_chat_surface(body)
        and _joins_running_turn(busy, username, body.get("model_id"))
    ):
        return _admit_busy_send(busy, username, body)
    return _start_chat_turn(ticket, username, api_key, body)


def _busy_conversation(username: str, raw_id: Any) -> int | None:
    """The trader's conversation ``raw_id`` when a turn runs there, else None."""
    if raw_id in (None, "") or isinstance(raw_id, bool):
        return None
    try:
        conversation_id = int(raw_id)
    except (TypeError, ValueError):
        return None
    return conversation_id if live_turns.busy(conversation_id, username) else None


def _asked_on_a_chat_surface(body: dict) -> bool:
    """Whether a send was typed in a chat, the Agent page's or the trading panel's.

    Only those may join or wait for a running turn. A spoken one would run as a
    chat's, past the switch that keeps orders off by voice, so it is refused
    as a new turn in a busy chat is.
    """
    surface, error = _surface_of(body)
    return error is None and surface in tools_module.CHAT_SURFACES


def _joins_running_turn(conversation_id: int, username: str, model_id: Any) -> bool:
    """Whether a send into a chat whose turn runs may join that turn.

    One that names a model joins only an answer still running on the same
    engine, or an API-model answer when it names an API model. Any other goes
    the way a new turn does: refused, or for an engine answer that has ended and
    is being stored, waiting for it.
    """
    if model_id in (None, ""):
        return True
    turn = live_turns.running(conversation_id, username)
    running_on = engine_run.answering_on(turn.run_id or "") if turn is not None else None
    row = engine_chat.engine_row(model_id)
    named = engine_chat.parse_model_name(str(row.model_name or "")) if row is not None else None
    return (named.engine_kind if named is not None else None) == running_on


def _admit_busy_send(conversation_id: int, username: str, body: dict) -> Response:
    """A message a page sent as a new turn while one runs there: steered or queued, 202.

    A second tab, or a page that missed the turn starting, gets what the
    composer would have done with ``follow_up`` (the trader's default, when it
    names none), never a second turn beside the first.
    """
    follow_up = follow_ups.parse(body.get("follow_up"), agent_settings.get_follow_up_default())
    if follow_up is None:
        return _error(f"follow_up must be one of: {', '.join(follow_ups.FOLLOW_UPS)}", 400)
    item, refusal = _queue_from_body(conversation_id, username, body)
    if refusal is not None:
        return refusal
    outcome = _follow_up(conversation_id, username, [item], follow_up)
    return _ok(
        {
            "follow_up": {
                "conversation_id": conversation_id,
                "action": outcome.action,
                "held": outcome.held,
                "started": outcome.started,
            },
            "queue": outcome.queue,
        },
        202,
    )


def _start_chat_turn(
    ticket: stream_registry.StreamTicket,
    username: str,
    api_key: str,
    body: dict,
    *,
    origin: str | None = None,
    search_words: str = "",
    allowance: routine_trading.Allowance | None = None,
    switches_off: frozenset[str] = frozenset(),
    also: report_delivery.AlsoSend | None = None,
) -> ResponseReturnValue:
    """Start one turn from a ``/chat/stream`` body: its SSE response, or an error response.

    ``origin`` marks a message the server wrote, such as a check-back's, and
    ``search_words`` are what the trader typed that such a turn searches with.
    ``allowance`` is a run of a routine that trades on its own; ``also``, a
    check-back's turn whose answer also goes to other channels. ``switches_off``
    names the switches a server turn's starter knows keep an ability off.
    A fresh start of the chat is refused from when the turn begins reading it
    until it is running or refused.
    """
    with live_turns.readings() as readings:
        return _open_chat_turn(
            ticket,
            username,
            api_key,
            body,
            readings,
            origin=origin,
            search_words=search_words,
            allowance=allowance,
            switches_off=switches_off,
            also=also,
        )


def _open_chat_turn(
    ticket: stream_registry.StreamTicket,
    username: str,
    api_key: str,
    body: dict,
    readings: live_turns.Readings,
    *,
    origin: str | None,
    search_words: str,
    allowance: routine_trading.Allowance | None,
    switches_off: frozenset[str],
    also: report_delivery.AlsoSend | None,
) -> ResponseReturnValue:
    message = str(body.get("message") or "").strip()
    if not message:
        return _error("A message is required", 400)
    if len(message) > MAX_MESSAGE_CHARS:
        return _error(f"A message may be at most {MAX_MESSAGE_CHARS} characters", 400)

    surface, surface_error = _surface_of(body)
    if surface_error:
        return _error(surface_error, 400)
    effort, effort_error = _reasoning_effort_of(body)
    if effort_error:
        return _error(effort_error, 400)

    # Before the conversation row exists, so a refused file leaves nothing
    # behind. Every cap, the content sniff and the declared-type check all run
    # here; what survives is bytes this process has already measured.
    try:
        files = agent_attachments.parse_attachments(body.get("attachments"))
    except agent_attachments.AttachmentError as exc:
        return _error(exc.message, 400, {"kind": "input"})

    web_search = _web_search_of(body)

    turn_bot, error = _turn_bot(username, body, surface)
    if error:
        return error
    body = {**body, "model_id": turn_bot.model_id}
    if effort is None:
        effort = turn_bot.bot.reasoning_effort

    engine_model = engine_chat.engine_row(body.get("model_id"))
    if engine_model is not None:
        return _engine_chat_turn(
            ticket,
            username,
            api_key,
            body,
            engine_model,
            readings,
            _EngineAsk(
                message=message,
                surface=surface,
                effort=effort,
                files=files,
                web_search=web_search,
                turn_bot=turn_bot,
                origin=origin,
                allowance=allowance,
                switches_off=switches_off,
                also=also,
            ),
        )
    gate = _api_model_gate(surface, body.get("model_id"))
    if gate is not None:
        return gate
    spend = _spend_verdict(body.get("model_id"))
    if spend.refusal is not None:
        return _error(spend.refusal, 409, {"kind": "config"})

    conversation, opened_here, error = _open_conversation(
        username, body.get("conversation_id"), message, surface, turn_bot
    )
    if error:
        return error

    conversation_id = conversation.id
    if not opened_here:
        try:
            pinned = engine_chat.api_turn_refusal(conversation_id, body.get("model_id"))
        except Exception:
            logger.exception("Could not read the engine of conversation %s", conversation_id)
            return _error("Could not start the agent", 500)
        if pinned is not None:
            return _engine_refusal(pinned)
        if live_turns.busy(conversation_id, username):
            return _error(engine_run.BUSY, 409, {"kind": engine_chat.ERROR_KIND_BUSY})
    read_mark = readings.take(conversation_id)
    try:
        fresh_start = compaction.fresh_start_id(conversation_id)
        session_id = agent_db.agno_session_of(conversation_id)
    except Exception:
        logger.exception("Could not read the sessions of conversation %s", conversation_id)
        return _error("Could not start the agent", 500)
    if not conversation.title:
        agent_db.update_conversation(conversation_id, username, title=message[:80])
    history = compaction.History() if opened_here else _history_of(conversation_id, wait=True)

    runtime_lines = prompts.chart_context_lines(body.get("chart_context"))
    viz_sink = viz_sink_module.new_sink()
    context = turn_bot.scoped(
        _build_context(
            username,
            api_key,
            body,
            conversation_id,
            surface,
            _operator_words(message, origin, conversation_id, search_words),
            viz_sink=viz_sink,
            web_search=web_search,
        ),
        trades_alone=allowance is not None,
    )
    context = replace(context, turn_origin=origin, switches_off=context.switches_off | switches_off)
    quick = (
        None
        if turn_bot.setup
        else _api_quick(
            body.get("model_id"), message, len(files), None if opened_here else conversation_id
        )
    )
    if quick is not None:
        context = replace(context, trading_enabled=False)
    try:
        agent = builder.build_agent(
            context,
            model_id=quick.row_id if quick is not None else body.get("model_id"),
            session_id=session_id,
            reasoning_effort="off" if quick is not None else effort,
            extra_sections=(
                *history.sections(),
                *turn_bot.sections(conversation_id, trades_alone=allowance is not None),
            ),
            require_vision=agent_attachments.has_image(files),
            require_pdf=agent_attachments.has_pdf(files),
            num_history_runs=history.runs,
        )
    except builder.AgentBuildError as exc:
        # A conversation opened by this request has nothing in it, and leaving
        # one behind per failed attempt fills the sidebar with empty rows for a
        # problem that is about the model rather than the conversation.
        _discard_empty_conversation(opened_here, conversation_id, username)
        return _build_error(exc)
    except Exception:
        _discard_empty_conversation(opened_here, conversation_id, username)
        logger.exception("Could not build the agent for conversation %s", conversation_id)
        return _error("Could not start the agent", 500)

    # The stored content is the operator's own typed text, never the composed
    # input below. Two reasons, and the second is a control rather than a
    # preference: the transcript should show the question that was asked, and
    # `_operator_message_of` reads this row back to build the web search taint
    # boundary. Folding a file's contents in here would make every word of an
    # attached document a token the model is allowed to send to a search
    # provider, which is exactly the exfiltration path that boundary exists for.
    try:
        stored_user, store_error = engine_chat.admit_api_turn(
            conversation_id,
            body.get("model_id"),
            lambda: agent_db.add_message(
                conversation_id,
                "user",
                message,
                origin=origin,
                notices=_run_options_notice(
                    effort,
                    runtime_lines,
                    web_search,
                    agent_attachments.stored_metadata(files),
                    paper=context.paper,
                    search_words=search_words if origin is not None else "",
                    switches_off=switches_off,
                    surface=surface,
                ),
            ),
        )
    except engine_chat.EngineRefusal as exc:
        _discard_empty_conversation(opened_here, conversation_id, username)
        return _engine_refusal(exc)
    except Exception:
        _discard_empty_conversation(opened_here, conversation_id, username)
        logger.exception("Could not read the engine of conversation %s", conversation_id)
        return _error("Could not start the agent", 500)
    if store_error == agent_db.CONVERSATION_GONE:
        return _unsaved_question(store_error)
    # The client addresses a truncation by database id, and its own message ids
    # are local counters, so the row it just created has to travel back in the
    # start frame. Without it an edit has nothing to name and fails silently.
    user_message_id = (stored_user or {}).get("id") or ""
    if stored_user is not None and not opened_here:
        _keep_own_model(turn_bot, conversation_id, username)
    if stored_user is not None and origin is None:
        inbox.trader_wrote(username, conversation_id)

    # A text attachment is prompt text and travels inside the message; an image
    # is a media part and travels beside it. Both are what the model sees this
    # turn and what agno replays into every later turn of the conversation.
    model_input = prompts.with_turn_context(
        agent_attachments.with_text_files(message, files),
        now=datetime.now(builder.IST),
        extra_lines=runtime_lines,
    )

    recorder = _TurnRecorder(fresh_start)
    chunks = agent_stream.stream_run(
        agent,
        model_input,
        images=agent_attachments.images_for_run(files) or None,
        files=agent_attachments.files_for_run(files) or None,
        conversation_id=conversation_id,
        session_id=session_id,
        user_id=username,
        model=_model_id_of(agent),
        tool_frames=viz_sink_module.frame_hook(viz_sink),
        user_message_id=user_message_id,
        live=live_frames.live_of(context),
        approval_level=approval_levels.label_now(context),
        steering=_steering_for(conversation_id, background=origin is not None),
    )

    return _stream_response(
        _announced(history, chunks, quick, warning=spend.notice),
        recorder,
        conversation_id,
        username,
        ticket,
        on_recorded=_after_api_turn(
            conversation_id,
            body.get("model_id"),
            _noticed_chat(conversation_id, username, turn_bot, body.get("model_id")),
        ),
        surface=surface,
        source=_usage_source(origin, body),
        unattended=None if origin is None else _Unattended(origin, message, allowance, also),
        trading=context.trading_enabled,
        read_mark=read_mark,
    )


def _unsaved_question(store_error: str | None) -> ResponseReturnValue:
    if store_error == agent_db.CONVERSATION_GONE:
        return _error(store_error, 404)
    return _error("OpenAlgo could not save your message. Try again.", 500)


def _api_quick(
    model_id: Any, message: str, attachments: int, conversation_id: int | None
) -> quick_model.Quick | None:
    """The quick model row for this message, or None to run on the model asked for."""
    if not agent_settings.is_quick_model_enabled():
        return None
    try:
        current = builder.resolve_model(model_id)
    except builder.AgentBuildError:
        return None
    try:
        return quick_model.for_api(
            current, message, attachments=attachments, conversation_id=conversation_id
        )
    except Exception:
        logger.exception("Could not choose the quick model; the model asked for answers")
        return None


def _history_of(conversation_id: int, *, wait: bool) -> compaction.History:
    """The summary and replay window of a turn; the full window when they cannot be read.

    With ``wait``, a fold of the conversation still running is waited for first,
    so the turn neither replays nor misses the runs it folds.
    """
    try:
        if wait and not compaction.wait_for(conversation_id):
            logger.warning(
                "The summary of conversation %s was still being written; the turn goes on",
                conversation_id,
            )
        return compaction.history_for(conversation_id)
    except Exception:
        logger.exception("Could not read the summary of conversation %s", conversation_id)
        return compaction.History()


def _announced(
    history: compaction.History | None,
    chunks: Iterable[str],
    quick: quick_model.Quick | None = None,
    *,
    warning: str | None = None,
) -> Iterator[str]:
    """The turn's frames, after a ``compaction`` frame for a summary the chat has not
    shown, a ``quick_model`` frame when the quick model answers and a warning notice."""
    if history is not None and history.unseen and history.fold_id is not None:
        yield sse(
            Compaction(by=history.by, message_id=history.fold_id, summary=history.summary or "")
        )
    if quick is not None:
        yield sse(QuickModel(model=quick.label))
    if warning is not None:
        yield sse(Notice(level=NoticeLevel.WARNING, message=warning))
    yield from chunks


def _spend_verdict(model_id: Any) -> spend_cap.Verdict:
    """What the monthly spend limit says about an API turn on ``model_id``.

    A model that does not resolve is let through, to be refused by the build
    with the reason it does not resolve.
    """
    if not spend_cap.limited():
        return spend_cap.Verdict()
    try:
        resolved = builder.resolve_model(model_id)
    except builder.AgentBuildError:
        return spend_cap.Verdict()
    return spend_cap.check(resolved.litellm_id)


def _noticed_chat(
    conversation_id: Any, username: str, turn_bot: _TurnBot | None, model_id: Any = None
) -> memory_notice.Chat | None:
    if (
        not isinstance(conversation_id, int)
        or turn_bot is None
        or not bots.may_use(turn_bot.bot, memory.TOOLKIT)
    ):
        return None
    return memory_notice.Chat(conversation_id, username, turn_bot.bot.id, model_id)


def _after_api_turn(
    conversation_id: int, model_id: Any, noticed: memory_notice.Chat | None
) -> Callable[[], None]:
    def after() -> None:
        compaction.after_turn(conversation_id, model_id)
        memory_notice.after_turn(noticed)

    return after


def _then_notice(
    first: Callable[[], None], noticed: memory_notice.Chat | None
) -> Callable[[], None]:
    def after() -> None:
        first()
        memory_notice.after_turn(noticed)

    return after


@dataclass(frozen=True)
class _TurnBot:
    """The bot a chat turn runs as, and the model it runs on (None: the default).

    ``own_model`` is the model the chat keeps as its own: the one its first
    request named, when that is not its bot's. A new chat opens with it, and a
    stored chat keeps it once the turn is admitted (:func:`_keep_own_model`).
    """

    bot: bots.Bot
    model_id: Any
    own_model: int | None = None
    #: Whose memory of the bot the turn reads; None on a surface with no bots.
    username: str | None = None
    #: The turn is the bot setting itself up (:mod:`services.agent.bot_setup`).
    setup: bool = False
    #: A chat turn on the Agent page in a chat opened beside the chart, which has
    #: no chart here.
    chart_away: bool = False

    def scoped(self, context: ToolContext, *, trades_alone: bool) -> ToolContext:
        """``context`` narrowed to the bot, with the commands it may run, and marked when the
        bot is setting itself up.

        SECURITY: a run that places orders without asking (``trades_alone``) is
        offered no uploaded skill and runs no command.
        """
        narrowed = replace(
            bots.scoped(context, self.bot, trades_alone=trades_alone), bot_setup=self.setup
        )
        return command_settings.granted(
            narrowed, self.bot.id, self.bot.name, trades_alone=trades_alone
        )

    def sections(
        self, conversation_id: int | None, *, trades_alone: bool
    ) -> tuple[prompts.PromptSection, ...]:
        """The bot's sections of this turn's prompt, held steady while the chat is active.

        SECURITY: a run that places orders without asking (``trades_alone``) is
        not given the index of the skills the bot wrote, which tells a run to
        follow them exactly.
        """
        username = self.username
        if username is None:
            return (bots.section(self.bot),)
        context = (
            self._context(username)
            if conversation_id is None
            else turn_context.held(
                username,
                conversation_id,
                memory.owner_bot(self.bot.id),
                lambda: self._context(username),
            )
        )
        found: list[prompts.PromptSection | None] = [
            bots.section(replace(self.bot, name=context.name))
        ]
        if self.setup:
            found.append(bot_setup.SECTION)
        if bots.may_use(self.bot, memory.TOOLKIT):
            found.extend((memory.RULES, None if trades_alone else context.skills, context.notes))
        if bots.may_use(self.bot, check_backs.TOOLKIT):
            found.append(check_backs.section(conversation_id, username))
        if bots.may_use(self.bot, watches.TOOLKIT):
            found.append(watches.section(conversation_id, username))
        if self.chart_away:
            found.append(prompts.CHART_AWAY_SECTION)
        found.append(reports.section(conversation_id, username))
        found.append(reports.code_output_section(conversation_id))
        return tuple(section for section in found if section is not None)

    def _context(self, username: str) -> turn_context.BotContext:
        if not bots.may_use(self.bot, memory.TOOLKIT):
            return turn_context.BotContext(name=self.bot.name, skills=None, notes=None)
        return turn_context.BotContext(
            name=self.bot.name,
            skills=learned_skills.index_section(username, self.bot.id),
            notes=memory.notes_section(username, self.bot.id),
        )


def _named_bot(username: str, raw: Any):
    """``(bot, error_response)`` for the ``bot_id`` a request names; null is the built-in bot."""
    if raw is not None and (isinstance(raw, bool) or not isinstance(raw, int)):
        return None, _error("bot_id must be a bot's id, or null for the built-in bot", 400)
    found = bots.by_id(raw, username)
    if found is None:
        return None, _error(agent_db.BOT_NOT_FOUND, 404)
    if found.archived:
        return None, _archived(found)
    return found, None


def _archived(bot: bots.Bot):
    return _error(bots.archived_refusal(bot), 409, {"kind": "config"})


def _remember_pick(model_id: Any) -> None:
    """Keep the engine row the trader opened a chat on or moved one to as the last pick."""
    row = engine_chat.engine_row(model_id) if model_id not in (None, "") else None
    if row is None:
        return
    if agent_db.get_setting(agent_db.SETTING_LAST_PICKED_MODEL) != str(row.id):
        agent_db.set_setting(agent_db.SETTING_LAST_PICKED_MODEL, str(row.id))


def _last_pick(username: str, conversation: Mapping[str, Any] | None) -> int | None:
    """The engine row a chat turn with no model of its own runs on while no model is
    the default: the last pick in the Agent chat (:func:`_remember_pick`), and
    before any is kept, the model of the newest conversation opened on one.

    A chat app's chat and a routine's run follow the last pick this way, and the
    conversation keeps it, so a later pick of another engine does not move a
    conversation the first engine has already answered in. A default, an API
    model or an engine row, comes first.

    Raises:
        engine_chat.EngineRefusal: 409 for a conversation that runs on API models
            or on another engine than the pick's.
    """
    if agent_db.get_default_model() is not None:
        return None
    kept = agent_db.get_setting(agent_db.SETTING_LAST_PICKED_MODEL)
    picked = next(
        (
            row.id
            for model_id in [kept, *agent_db.chat_models_newest_first(username)]
            if model_id is not None and (row := engine_chat.engine_row(model_id)) is not None
        ),
        None,
    )
    if picked is None or conversation is None:
        return picked
    conversation_id = int(conversation["id"])
    try:
        refusal = engine_chat.move_refusal(conversation_id, picked)
    except engine_chat.EngineRefusal:
        raise
    except Exception:
        logger.exception("Could not read the engine of conversation %s", conversation_id)
        return None
    if refusal is not None:
        raise refusal
    agent_db.set_conversation_model(conversation_id, username, picked)
    return picked


def _turn_bot(username: str, body: dict, surface: str):
    """``(turn_bot, error_response)``: whose turn this is and which model it runs on.

    A ``model_id`` in the request wins, then the conversation's own model, then
    its bot's, then :func:`_last_pick`. The model a chat's first turn names
    becomes its own. A new conversation names its bot with
    ``bot_id``; only the chat surface opens one under a bot. The chart surface
    is the built-in bot's: it opens and continues only that bot's chats, and
    resolves its model as a chat turn does. A turn on the voice surface in a
    bot's chat still runs as that bot and within its limits.
    """
    conversation = None
    raw_id = body.get("conversation_id")
    if raw_id not in (None, ""):
        try:
            row = agent_db.get_conversation(int(raw_id), username)
        except (TypeError, ValueError):
            return None, _error("conversation_id must be a whole number", 400)
        conversation = agent_db.conversation_to_dict(row) if row is not None else None
    asked_setup = body.get("setup", False)
    if not isinstance(asked_setup, bool):
        return None, _error("setup must be true or false", 400)
    if asked_setup and surface != "chat":
        return None, _error("setup is asked for from the chat", 400)
    if conversation is not None or surface != "chat":
        bot = bots.of_conversation(conversation, username)
    else:
        named, error = _named_bot(username, body.get("bot_id"))
        if error:
            return None, error
        bot = named
    if surface == tools_module.SURFACE_CHART and bot.id is not None:
        return None, _error(TRADING_PANEL_BOT, 400)
    if (
        surface == tools_module.SURFACE_CHART
        and conversation is not None
        and conversation.get("opened_on") != agent_db.OPENED_ON_TRADING
    ):
        return None, _error(NOT_A_PANEL_CHAT, 400)
    if bot.archived:
        return None, _archived(bot)
    if surface not in tools_module.CHAT_SURFACES:
        return _TurnBot(bot, body.get("model_id")), None
    setup, error = _setup_of(bot, conversation, asked_setup)
    if error:
        return None, error
    away = (
        surface == "chat"
        and conversation is not None
        and conversation.get("opened_on") == agent_db.OPENED_ON_TRADING
    )
    asked = body.get("model_id")
    if asked in (None, ""):
        model = bots.model_for(bot, conversation)
        if model is not None:
            return _TurnBot(bot, model, username=username, setup=setup, chart_away=away), None
        try:
            picked = _last_pick(username, conversation)
        except engine_chat.EngineRefusal as exc:
            return None, _engine_refusal(exc)
        own = picked if conversation is None else None
        return (
            _TurnBot(bot, picked, own, username=username, setup=setup, chart_away=away),
            None,
        )
    own = _whole(asked) if conversation is None or _first_turn(conversation) else None
    if own is not None:
        _remember_pick(own)
    own_model = own if own != bot.model_id else None
    return (
        _TurnBot(bot, asked, own_model, username=username, setup=setup, chart_away=away),
        None,
    )


def _first_turn(conversation: Mapping[str, Any]) -> bool:
    """Whether a stored chat with no model of its own has had no turn, so the model its
    next request names becomes its own, as a new chat's first request does."""
    if conversation.get("model_id") is not None:
        return False
    conversation_id = int(conversation["id"])
    try:
        return not agent_engines_db.has_turns(conversation_id)
    except Exception:
        logger.exception("Could not read the turns of conversation %s", conversation_id)
        return False


def _keep_own_model(turn_bot: _TurnBot, conversation_id: int, username: str) -> None:
    """Keep the model an admitted first turn of a stored chat named as the chat's own.

    Only once admitted: a refused turn, an engine failing its safety Test, for
    one, leaves the chat on no model, so a later turn naming none does not
    fail on it again.
    """
    if turn_bot.own_model is not None:
        agent_db.set_conversation_model(conversation_id, username, turn_bot.own_model)


def _setup_of(bot: bots.Bot, conversation: dict | None, asked: bool):
    """``(setup, error_response)``: whether this chat turn is the bot setting itself up.

    A new chat is setup when its first message asks for it and the bot may set
    itself up; an open chat is setup while it was opened that way and the bot
    still has no instructions.
    """
    if conversation is None:
        refusal = bot_setup.refusal(bot) if asked else None
        if refusal is not None:
            return False, _error(refusal, 409, {"kind": "config"})
        return asked, None
    opened_for_setup = bool(conversation.get("setting_up"))
    if asked and not opened_for_setup:
        return False, _error(bot_setup.NEW_CHAT_ONLY, 409, {"kind": "config"})
    return opened_for_setup and bot_setup.unfinished(bot), None


def _whole(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    text = str(value).strip()
    return int(text) if text.isdigit() else None


def _open_conversation(
    username: str, raw_id: Any, message: str, surface: str, turn_bot: _TurnBot | None = None
):
    """``(conversation, opened_here, error_response)`` for a chat turn.

    No ``conversation_id`` opens a new conversation titled from the message,
    under ``turn_bot``'s bot and with its own model.
    """
    if raw_id in (None, ""):
        created, store_message = agent_db.create_conversation(
            username,
            title=message[:80],
            surface=surface,
            bot_id=turn_bot.bot.id if turn_bot is not None else None,
            model_id=turn_bot.own_model if turn_bot is not None else None,
            setting_up=turn_bot.setup if turn_bot is not None else False,
        )
        if created is None:
            return None, True, _error(store_message or "Could not create the conversation", 500)
        conversation = agent_db.get_conversation(created["id"], username)
        if conversation is None:
            return None, True, _error("Could not create the conversation", 500)
        return conversation, True, None
    try:
        conversation_id = int(raw_id)
    except (TypeError, ValueError):
        return None, False, _error("conversation_id must be a whole number", 400)
    conversation = agent_db.get_conversation(conversation_id, username)
    if conversation is None:
        return None, False, _error(NOT_FOUND, 404)
    return conversation, False, None


@dataclass(frozen=True)
class _EngineAsk:
    """What an engine chat request asked, as the chat route validated it."""

    message: str
    surface: str
    effort: str | None
    files: list[agent_attachments.Attachment]
    web_search: bool
    turn_bot: _TurnBot
    origin: str | None = None
    allowance: routine_trading.Allowance | None = None
    switches_off: frozenset[str] = frozenset()
    also: report_delivery.AlsoSend | None = None


def _engine_refusal(exc: engine_chat.EngineRefusal):
    return _error(exc.sentence, exc.status, {"kind": exc.kind})


#: The backup run answering each engine run, by the engine run's id: the one the page holds.
_backup_runs: dict[str, str] = {}


class _TurnCancel:
    """Stops whichever run answers an engine chat's turn: the engine's, or the backup's once
    it has begun."""

    def __init__(self, run: engine_run.EngineRun | None = None) -> None:
        self.run = run
        self.backup_run_id: str | None = None

    def backup_started(self, run_id: str | None) -> None:
        """Note the backup's run, so Stop on the engine's run id reaches it."""
        self.backup_run_id = run_id
        if self.run is not None and run_id:
            _backup_runs[self.run.run_id] = run_id

    def backup_ended(self) -> None:
        if self.run is not None:
            _backup_runs.pop(self.run.run_id, None)

    def __call__(self, run_id: str | None) -> None:
        if self.backup_run_id is not None:
            _cancel_api_run(self.backup_run_id)
        elif self.run is not None:
            self.run.cancel(page_left=True)
        else:
            _cancel_api_run(run_id)


_WIRE_TYPE = re.compile(r'data: \{"type": ?"([a-z_]+)"')
#: Frames that show the engine began answering: past them a failure is the engine's to report.
_ANSWERING = frozenset({"token", "reasoning", "tool_start", "viz", "ui", "engine_request"})


def _wire_type(chunk: str) -> str | None:
    found = _WIRE_TYPE.match(chunk)
    return found.group(1) if found else None


def _backup_failure(chunk: str) -> str | None:
    """The engine's sentence when ``chunk`` is an error the backup answers, else None."""
    try:
        frame = json.loads(chunk[len("data: ") :])
    except ValueError:
        return None
    if not isinstance(frame, dict) or frame.get("kind") not in backup_model.CAUSES:
        return None
    return str(frame.get("message") or "")


def _engine_or_backup(
    chunks: Iterable[str], answer_instead: Callable[[str, list[str]], Iterator[str]]
) -> Iterator[str]:
    """The engine's frames, until it fails with a usage limit or a sign-out before it
    answered anything; then the backup's answer instead of that failure."""
    answered = False
    held: list[str] = []
    reason: str | None = None
    for chunk in chunks:
        if not answered:
            kind = _wire_type(chunk)
            if kind in _ANSWERING:
                answered = True
            elif kind == "error" and reason is None:
                reason = _backup_failure(chunk)
                if reason is not None:
                    held.append(chunk)
                    continue
            elif kind == "done" and reason is not None:
                held.append(chunk)
                continue
        yield chunk
    if reason is not None:
        yield from answer_instead(reason, held)


def _backup_chunks(
    backup: backup_model.Backup,
    reason: str,
    held: list[str],
    start: Callable[[], Iterator[str]],
    cancel: _TurnCancel,
) -> Iterator[str]:
    """The backup's answer, under a frame saying why; the engine's own failure when the
    backup cannot start. The backup's ``start`` frame is kept back: the turn already has one."""
    try:
        chunks = start()
    except builder.AgentBuildError as exc:
        logger.info("The backup model could not answer: %s", exc)
        yield from held
        return
    except Exception:
        logger.exception("The backup model could not start")
        yield from held
        return
    yield sse(backup.frame(reason))
    try:
        for chunk in chunks:
            if _wire_type(chunk) == "start":
                started = json.loads(chunk[len("data: ") :])
                cancel.backup_started(str(started.get("run_id") or "") or None)
                continue
            yield chunk
    finally:
        cancel.backup_ended()


def _backup_run(
    username: str,
    api_key: str,
    body: dict,
    ask: _EngineAsk,
    conversation_id: int,
    backup: backup_model.Backup,
    *,
    before: int | str | None,
) -> Callable[[int | str], Iterator[str]]:
    """Build the backup's run for this message; the result streams it for the stored question.

    Args:
        before: The stored question, when it is already stored, left out of the
            history the backup reads.

    Raises:
        builder.AgentBuildError: The backup cannot take this message: a PDF or an
            image it does not read, a model that no longer resolves, or the monthly
            spend limit.
    """
    if _spend_verdict(backup.row_id).refusal is not None:
        raise builder.AgentBuildError("The monthly spend limit is reached")
    viz_sink = viz_sink_module.new_sink()
    context = ask.turn_bot.scoped(
        _build_context(
            username,
            api_key,
            {**body, "model_id": backup.row_id},
            conversation_id,
            ask.surface,
            _operator_words(ask.message, ask.origin, conversation_id),
            viz_sink=viz_sink,
            web_search=ask.web_search,
        ),
        trades_alone=ask.allowance is not None,
    )
    context = replace(
        context, turn_origin=ask.origin, switches_off=context.switches_off | ask.switches_off
    )
    history = backup_model.history_section(conversation_id, before=before)
    session_id = f"backup-{uuid.uuid4().hex}"
    agent = builder.build_agent(
        replace(context, trading_enabled=False),
        model_id=backup.row_id,
        session_id=session_id,
        extra_sections=(
            *((history,) if history else ()),
            *ask.turn_bot.sections(conversation_id, trades_alone=ask.allowance is not None),
        ),
        require_vision=agent_attachments.has_image(ask.files),
        require_pdf=agent_attachments.has_pdf(ask.files),
    )
    model_input = prompts.with_turn_context(
        agent_attachments.with_text_files(ask.message, ask.files),
        now=datetime.now(builder.IST),
        extra_lines=prompts.chart_context_lines(body.get("chart_context")),
    )

    def stream(user_message_id: int | str) -> Iterator[str]:
        return agent_stream.stream_run(
            agent,
            model_input,
            images=agent_attachments.images_for_run(ask.files) or None,
            files=agent_attachments.files_for_run(ask.files) or None,
            conversation_id=conversation_id,
            session_id=session_id,
            user_id=username,
            model=_model_id_of(agent),
            tool_frames=viz_sink_module.frame_hook(viz_sink),
            user_message_id=user_message_id,
            live=live_frames.live_of(context),
            approval_level=approval_levels.label_now(context),
            steering=_steering_for(conversation_id, background=ask.origin is not None),
        )

    return stream


def _signed_out_backup(
    ticket: stream_registry.StreamTicket,
    username: str,
    api_key: str,
    body: dict,
    row: agent_db.AgProviderModel,
    ask: _EngineAsk,
    conversation: Any,
    reason: str,
    readings: live_turns.Readings,
):
    """Answer with the backup when the engine is known to be signed out before the turn.

    None when no backup is chosen or it cannot take this message: the route then
    refuses as the engine did.
    """
    backup = backup_model.chosen()
    if backup is None:
        return None
    opened_here = conversation is None
    if conversation is None:
        conversation, _opened, error = _open_conversation(
            username, None, ask.message, ask.surface, ask.turn_bot
        )
        if error:
            return error
    conversation_id = conversation.id
    if live_turns.busy(conversation_id, username):
        return _error(engine_run.BUSY, 409, {"kind": engine_chat.ERROR_KIND_BUSY})
    read_mark = readings.take(conversation_id)
    fresh_start = compaction.fresh_start_id(conversation_id)
    try:
        stream = _backup_run(username, api_key, body, ask, conversation_id, backup, before=None)
    except builder.AgentBuildError as exc:
        logger.info("The backup model could not answer: %s", exc)
        _discard_empty_conversation(opened_here, conversation_id, username)
        return None
    store_error: str | None = None
    try:
        stored_user, store_error = engine_chat.admit_backup_turn(
            row,
            conversation_id,
            lambda: agent_db.add_message(
                conversation_id,
                "user",
                ask.message,
                origin=ask.origin,
                notices=_run_options_notice(
                    ask.effort,
                    [],
                    ask.web_search,
                    agent_attachments.stored_metadata(ask.files),
                    switches_off=ask.switches_off,
                    surface=ask.surface,
                ),
            ),
        )
    except engine_chat.EngineRefusal as exc:
        _discard_empty_conversation(opened_here, conversation_id, username)
        return _engine_refusal(exc)
    except Exception:
        logger.exception("Could not pin conversation %s for the backup model", conversation_id)
        stored_user = None
    if stored_user is None:
        _discard_empty_conversation(opened_here, conversation_id, username)
        return _unsaved_question(store_error)
    if ask.origin is None:
        inbox.trader_wrote(username, conversation_id)
    if not conversation.title:
        agent_db.update_conversation(conversation_id, username, title=ask.message[:80])
    chunks = stream(stored_user.get("id") or "")
    cancel = _TurnCancel()

    def announced() -> Iterator[str]:
        for chunk in chunks:
            yield chunk
            if _wire_type(chunk) == "start":
                cancel.backup_started(json.loads(chunk[len("data: ") :]).get("run_id") or None)
                yield sse(backup.frame(reason))

    return _stream_response(
        announced(),
        _TurnRecorder(fresh_start),
        conversation_id,
        username,
        ticket,
        surface=ask.surface,
        source=_usage_source(ask.origin, body),
        cancel=cancel,
        unattended=None
        if ask.origin is None
        else _Unattended(ask.origin, ask.message, also=ask.also),
        read_mark=read_mark,
    )


def _other_turn_runs(conversation_id: int, username: str) -> bool:
    """Whether a turn no engine runs, an API model's answer, still runs in the chat.

    The chat's own engine turn is the claim's to wait for or refuse, so a
    message sent as that turn ends still waits for it.
    """
    return live_turns.busy(conversation_id, username) and not engine_run.holds(conversation_id)


def _engine_chat_turn(
    ticket: stream_registry.StreamTicket,
    username: str,
    api_key: str,
    body: dict,
    row: agent_db.AgProviderModel,
    readings: live_turns.Readings,
    ask: _EngineAsk,
):
    """A chat or chart turn on an engine row: every refusal, the bridge, the claim, then
    the stream.

    Refused before the response opens: the voice surface (400 ``input``), an
    engine that is off, untested, changed since its safety
    Test, missing, outdated or signed out (400 ``config``), a conversation
    that runs on something else (409), a turn already running in it, an API
    model's answer among them (409), and full engine slots (429). The turn's bridge is opened here with the chat's
    read tools, and the run closes it when the turn ends. The question is
    stored once the claim holds, which waits for the previous turn's answer to
    be stored, so the transcript stays in order.
    """
    conversation = None
    raw_id = body.get("conversation_id")
    if raw_id not in (None, ""):
        conversation, _opened, error = _open_conversation(
            username, raw_id, ask.message, ask.surface, ask.turn_bot
        )
        if error:
            return error
    try:
        turn = engine_chat.check_turn(
            row,
            surface=ask.surface,
            conversation_id=conversation.id if conversation is not None else None,
            files=ask.files,
        )
    except engine_chat.EngineRefusal as exc:
        if exc.kind == ErrorKind.SIGNED_OUT:
            backed = _signed_out_backup(
                ticket, username, api_key, body, row, ask, conversation, exc.sentence, readings
            )
            if backed is not None:
                return backed
        return _engine_refusal(exc)
    except Exception:
        logger.exception("Could not check the engine turn for model %s", row.id)
        return _error("Could not start the engine", 500)
    if conversation is not None and _other_turn_runs(conversation.id, username):
        return _error(engine_run.BUSY, 409, {"kind": engine_chat.ERROR_KIND_BUSY})

    opened_here = conversation is None
    if conversation is None:
        conversation, _opened, error = _open_conversation(
            username, None, ask.message, ask.surface, ask.turn_bot
        )
        if error:
            return error
    conversation_id = conversation.id
    if not conversation.title:
        agent_db.update_conversation(conversation_id, username, title=ask.message[:80])

    context = ask.turn_bot.scoped(
        _build_context(
            username,
            api_key,
            body,
            conversation_id,
            ask.surface,
            _operator_words(ask.message, ask.origin, conversation_id),
            web_search=ask.web_search,
        ),
        trades_alone=ask.allowance is not None,
    )
    context = replace(
        context, turn_origin=ask.origin, switches_off=context.switches_off | ask.switches_off
    )
    quick = (
        None
        if ask.turn_bot.setup
        else quick_model.for_engine(
            turn.spec,
            turn.target.model,
            ask.message,
            None if opened_here else conversation_id,
            attachments=len(ask.files),
        )
    )
    try:
        read_mark = readings.take(conversation_id)
        fresh_start = compaction.fresh_start_id(conversation_id)
        effort = None if quick is not None else engine_chat.effort_for(turn, ask.effort, row)
        sign_in_command = _engine_sign_in_command(turn.spec.kind)
        tools = engine_chat.open_tools(context, turn.spec, orders=quick is None)
        tools = replace(
            tools,
            sections=(
                *tools.sections,
                *ask.turn_bot.sections(conversation_id, trades_alone=ask.allowance is not None),
            ),
        )
        handed_over = (
            "" if opened_here else backup_model.carryover(conversation_id, turn.spec.title)
        )
        run = engine_chat.claim(
            turn,
            conversation_id=conversation_id,
            message=handed_over + ask.message,
            effort=effort,
            sign_in_command=sign_in_command,
            tools=tools,
            model=quick.model if quick is not None else None,
            files=ask.files,
            context_lines=prompts.chart_context_lines(body.get("chart_context")),
            background=ask.origin is not None,
        )
    except engine_chat.EngineRefusal as exc:
        _discard_empty_conversation(opened_here, conversation_id, username)
        return _engine_refusal(exc)
    except Exception:
        _discard_empty_conversation(opened_here, conversation_id, username)
        logger.exception("Could not claim the engine turn for conversation %s", conversation_id)
        return _error("Could not start the engine", 500)

    try:
        stored_user, store_error = agent_db.add_message(
            conversation_id,
            "user",
            ask.message,
            origin=ask.origin,
            notices=_run_options_notice(
                ask.effort,
                [],
                True,
                agent_attachments.stored_metadata(ask.files),
                switches_off=ask.switches_off,
                surface=ask.surface,
            ),
        )
        if stored_user is None:
            run.abandon()
            _discard_empty_conversation(opened_here, conversation_id, username)
            return _unsaved_question(store_error)
        if not opened_here:
            _keep_own_model(ask.turn_bot, conversation_id, username)
        if ask.origin is None:
            inbox.trader_wrote(username, conversation_id)
        user_message_id = stored_user.get("id") or ""
        run.set_question(user_message_id)
        cancel = _TurnCancel(run)
        chunks: Iterable[str] = agent_stream.stream_engine_turn(run)
        backup = backup_model.chosen()
        if backup is not None:
            chunks = _engine_or_backup(
                chunks,
                lambda reason, held: _backup_chunks(
                    backup,
                    reason,
                    held,
                    lambda: _backup_run(
                        username,
                        api_key,
                        body,
                        ask,
                        conversation_id,
                        backup,
                        before=user_message_id,
                    )(user_message_id),
                    cancel,
                ),
            )
        response = _stream_response(
            _announced(None, chunks, quick),
            _TurnRecorder(fresh_start),
            conversation_id,
            username,
            ticket,
            on_recorded=_then_notice(
                run.recorded, _noticed_chat(conversation_id, username, ask.turn_bot)
            ),
            surface=ask.surface,
            source=_usage_source(ask.origin, body),
            cancel=cancel,
            unattended=(
                None
                if ask.origin is None
                else _Unattended(ask.origin, ask.message, ask.allowance, ask.also)
            ),
            trading=context.trading_enabled,
            read_mark=read_mark,
        )
    except BaseException:
        run.abandon()
        raise
    return response


@agent_bp.route("/api/chat/confirm", methods=["POST"])
@check_session_validity
@_stream_limit
def chat_confirm():
    """Resume a paused run once the operator has approved or rejected its tools.

    The paused run is the one whose stream ended on a ``confirm`` frame. This
    continues it in place: same run id, same agno session, same conversation.

    Decisions arrive either as a mapping of tool-call id to boolean, or as a
    list of ``{id, approved, tool}`` objects. A requirement no decision mentions
    is left undecided and agno pauses on it again, which is the right outcome
    for a partial answer rather than a silent approval.
    """
    return _with_stream_slot(_chat_confirm_body)


def _chat_confirm_body(ticket: stream_registry.StreamTicket):
    """The work of :func:`chat_confirm`, holding a stream slot."""
    username, api_key, error = _chat_preconditions(api_model=False)
    if error:
        return error

    body, error = _json_body()
    if error:
        return error
    return _resume_paused_run(ticket, username, api_key, body)


def _resume_paused_run(
    ticket: stream_registry.StreamTicket,
    username: str,
    api_key: str,
    body: dict,
    *,
    unattended: _Unattended | None = None,
):
    """Resume ``username``'s paused run with the decisions in ``body``, from any surface.

    ``unattended`` is a routine's run resumed on the calls it approved itself:
    its approvals go in the audit trail under the routine.

    409 while another resume of the same run is going, so the page and a chat
    app answering at once cannot both confirm its calls.
    """
    run_id = str(body.get("run_id") or "").strip()
    if not run_id:
        return _error("A run_id is required", 400)
    if engine_run.is_engine_run(run_id):
        return _error(ENGINE_RUN_HAS_NO_APPROVALS, 409, {"kind": "input"})
    if agent_db.get_default_model() is None:
        return _not_configured()

    try:
        conversation_id = int(body.get("conversation_id"))
    except (TypeError, ValueError):
        return _error("conversation_id must be a whole number", 400)

    conversation = agent_db.get_conversation(conversation_id, username)
    if conversation is None:
        return _error(NOT_FOUND, 404)

    session_id = str(body.get("session_id") or conversation.agno_session_id or "").strip()
    if not session_id:
        return _error("A session_id is required to resume a paused run", 400)

    decisions, tool_names, decision_error = _read_decisions(body.get("decisions"))
    if decision_error:
        return _error(decision_error, 400)
    if not decisions:
        return _error("At least one decision is required", 400)

    note = str(body.get("note") or "").strip()[:500] or None
    surface, surface_error = _surface_of(body)
    if surface_error:
        return _error(surface_error, 400)
    effort, effort_error = _reasoning_effort_of(body)
    if effort_error:
        return _error(effort_error, 400)

    # A resumed run has to be built the way the run it resumes was built. The
    # client posts only the decisions, so the reasoning effort comes back off
    # the user row the way the operator's message does; a value the client did
    # send still wins, because it is the fresher one. The chart context needs
    # no such recovery: it rode the operator's message, which the run replays.
    last_user = _question_row(conversation_id, inbox.question_of_run(username, run_id))
    stored = _run_options_of(last_user)
    effort = effort or stored.effort
    # Both have to agree. The stored value is the switch the operator set on the
    # question; the body's is whatever this client sent. Approving a pending
    # order is not an occasion to hand the run a tool the original turn withheld,
    # so the resumed run gets the narrower of the two.
    web_search = stored.web_search and _web_search_of(body)
    history = _history_of(conversation_id, wait=False)

    turn_bot, error = _turn_bot(username, {**body, "conversation_id": conversation_id}, surface)
    if error:
        return error
    viz_sink = viz_sink_module.new_sink()
    context = turn_bot.scoped(
        _build_context(
            username,
            api_key,
            body,
            conversation_id,
            surface,
            (
                _operator_message_of(last_user)
                if _typed(last_user)
                else stored.search_words or _last_typed_message(conversation_id)
            ),
            viz_sink=viz_sink,
            web_search=web_search,
        ),
        trades_alone=unattended is not None and unattended.allowance is not None,
    )
    context = replace(
        context,
        paper=context.paper or stored.paper,
        turn_origin=last_user.get("origin"),
        switches_off=context.switches_off | stored.switches_off,
    )
    try:
        agent = builder.build_agent(
            context,
            model_id=turn_bot.model_id,
            session_id=session_id,
            reasoning_effort=effort,
            extra_sections=[
                *history.sections(),
                *turn_bot.sections(
                    conversation_id,
                    trades_alone=unattended is not None and unattended.allowance is not None,
                ),
                prompts.approval_section(datetime.now(builder.IST)),
            ],
            num_history_runs=history.runs,
        )
    except builder.AgentBuildError as exc:
        return _build_error(exc)
    except Exception:
        logger.exception("Could not build the agent to resume run %s", run_id)
        return _error("Could not resume the run", 500)

    if not agent_stream.claim_resume(run_id):
        return _error(RUN_BEING_RESUMED, 409, {"kind": "input"})
    item_id = None
    if unattended is None or unattended.allowance is None:
        try:
            item_id = inbox.claim_api(username, run_id, conversation_id, decisions)
        except inbox.Refused as refused:
            agent_stream.release_resume(run_id)
            return _error(refused.message, refused.status, {"kind": "input"})
    try:
        # The human decision is recorded before the run is resumed, so an
        # approval is in the trail even if the resumed run then fails. The audit
        # writer swallows its own failures; it never blocks a trade.
        decider = unattended.allowance if unattended is not None else None
        for call_id, approved in decisions.items():
            audit.record_decision(
                tool_names.get(call_id) or "pending_tool",
                approved=approved,
                args={"tool_call_id": call_id},
                conversation_id=conversation_id,
                run_id=run_id,
                actor=decider.actor if decider else username,
                note=routine_trading.NOTE if decider else note,
            )

        recorder = _TurnRecorder()
        chunks = agent_stream.resuming(
            run_id,
            agent_stream.stream_continue(
                agent,
                run_id=run_id,
                session_id=session_id,
                conversation_id=conversation_id,
                decisions=decisions,
                note=note,
                user_id=username,
                model=_model_id_of(agent),
                tool_frames=viz_sink_module.frame_hook(viz_sink),
                shown_cards=_shown_cards(conversation_id, run_id, decisions),
                live=live_frames.live_of(context),
                approval_level=approval_levels.label_now(context),
                steering=_steering_for(conversation_id, background=unattended is not None),
            ),
        )

        return _stream_response(
            chunks,
            recorder,
            conversation_id,
            username,
            ticket,
            on_recorded=_after_api_turn(
                conversation_id,
                turn_bot.model_id,
                _noticed_chat(conversation_id, username, turn_bot, turn_bot.model_id),
            ),
            surface=surface,
            source=usage_ledger.FOLLOW,
            unattended=unattended,
            trading=context.trading_enabled,
        )
    except BaseException:
        agent_stream.release_resume(run_id)
        inbox.release(item_id)
        raise


def _shown_cards(
    conversation_id: int, run_id: str, decisions: Mapping[str, bool]
) -> list[tuple[str, dict[str, Any]]]:
    """The card of each approved call of ``run_id`` whose tool checks its card, as the
    run's last ``confirm`` frame, stored with the answer that paused, showed it.

    SECURITY: the server wrote these cards; the client sends only decisions. A
    card that was not shown whole, or a pause not found, gives no card, and
    such a tool then refuses to run (``routines.approved_cards``).
    """
    from services.agent.tools.routines import APPROVAL_VIEWS

    for row in reversed(agent_db.list_messages(conversation_id, limit=50)):
        for entry in row.get("notices") or ():
            if not (
                isinstance(entry, dict)
                and entry.get("type") == "confirm"
                and entry.get("run_id") == run_id
            ):
                continue
            return [
                (str(item["tool_name"]), item["args"])
                for item in entry.get("requirements") or ()
                if isinstance(item, dict)
                and item.get("tool_name") in APPROVAL_VIEWS
                and isinstance(item.get("args"), dict)
                and not item.get("missing")
                and any(
                    decisions.get(str(key)) is True
                    for key in (item.get("tool_call_id"), item.get("id"))
                    if key
                )
            ]
    return []


def _read_decisions(raw: Any) -> tuple[dict[str, bool], dict[str, str], str | None]:
    """Normalise the two accepted shapes of a confirmation payload.

    Args:
        raw: Either ``{call_id: bool}`` or a list of ``{id, approved, tool}``.

    Returns:
        ``(decisions, tool_names, error)``. ``tool_names`` is only used for the
        audit row and is empty for the mapping form.
    """
    decisions: dict[str, bool] = {}
    tool_names: dict[str, str] = {}

    if isinstance(raw, dict):
        for key, value in raw.items():
            call_id = str(key).strip()
            if not call_id:
                return {}, {}, "A decision must name a tool call id"
            if not isinstance(value, bool):
                return {}, {}, "A decision must be true or false"
            decisions[call_id] = value
        return decisions, tool_names, None

    if isinstance(raw, list):
        for entry in raw:
            if not isinstance(entry, dict):
                return {}, {}, "Each decision must be an object"
            call_id = str(entry.get("id") or "").strip()
            approved = entry.get("approved")
            if not call_id:
                return {}, {}, "A decision must name a tool call id"
            if not isinstance(approved, bool):
                return {}, {}, "A decision's approved field must be true or false"
            decisions[call_id] = approved
            name = str(entry.get("tool") or "").strip()
            if name:
                tool_names[call_id] = name[:120]
        return decisions, tool_names, None

    return {}, {}, "decisions must be an object or a list"


@agent_bp.route("/api/chat/<run_id>/requests/<request_id>", methods=["POST"])
@check_session_validity
@_api_limit
def answer_engine_request(run_id: str, request_id: str):
    """Allow or deny a request an engine turn made of the trader.

    Body: ``{"decision": "allow" | "deny", "note"?: str, "remember"?: bool}``;
    ``remember`` allows a command and saves it for the bot. Returns at once:
    the parked call runs on the bridge, and the turn's own stream carries the
    ``engine_request_resolved`` frame and then the tool's result. The audit
    decision row is written before the call runs. 404 for a request that is
    not this trader's, the same as for one that never existed; 409 once it has
    been answered, has expired, or its turn has ended.
    """
    username = _current_user()
    if not username:
        return _error("Not authenticated", 401)
    body, error = _json_body()
    if error:
        return error
    decision = body.get("decision")
    if decision not in ("allow", "deny"):
        return _error('decision must be "allow" or "deny"', 400, {"kind": "input"})
    note = body.get("note")
    if note is not None and not isinstance(note, str):
        return _error("note must be text", 400, {"kind": "input"})
    remember = body.get("remember", False)
    if not isinstance(remember, bool) or (remember and decision != "allow"):
        return _error(
            "remember must be true or false, and true only to allow", 400, {"kind": "input"}
        )
    try:
        command_asking.answer(
            (run_id or "").strip(),
            (request_id or "").strip(),
            user_id=username,
            allow=decision == "allow",
            note=note,
            remember_it=remember,
        )
    except command_asking.SaveRefused as exc:
        return _error(str(exc), 400, {"kind": "input"})
    except inbox.Refused as refused:
        message = REQUEST_NOT_FOUND if refused.status == 404 else refused.message
        return _error(message, refused.status)
    logger.info(f"Engine request {request_id} on reply {run_id}: {decision} by {username}")
    return _ok({"decision": decision, "run_id": run_id, "request_id": request_id})


@agent_bp.route("/api/chat/<run_id>/cancel", methods=["POST"])
@check_session_validity
@_api_limit
def cancel_run(run_id: str):
    """Stop a running turn server-side.

    No agent is built and no credential is decrypted: agno's cancellation
    registry is process-global and ``Agent.cancel_run`` is a static method, so
    the class itself is all that is needed. The call is still handed to
    ``request_cancel``, which runs it on a real OS thread, because that registry
    is guarded by a lock created after eventlet monkey-patched the stdlib and a
    greenlet contending on it can wedge the worker.

    Cancellation is best effort. A run that has already finished, or that never
    existed, answers success: the caller's intent, that the run not continue, is
    satisfied either way, and reporting a 404 would let the run id space be
    probed for what is live.

    An engine turn is looked up first. Its cancel sets a real Event that the
    turn's own thread acts on, so this never waits for the process to go.
    """
    username = _current_user()
    if not username:
        return _error("Not authenticated", 401)

    run_id = (run_id or "").strip()
    if not run_id:
        return _error("A run_id is required", 400)
    live_turns.mark_stopping(run_id)
    if not _cancel_run_by_id(run_id):
        return _error("The agent module requires the 'agno' package", 503)
    logger.info("Run %s cancelled by %s", run_id, username)
    return _ok({"message": "Cancellation requested", "run_id": run_id})


def _cancel_run_by_id(run_id: str) -> bool:
    """Stop a backup, engine or API run by the id its ``start`` frame gave; False without agno."""
    backup_run_id = _backup_runs.get(run_id)
    if backup_run_id is not None:
        _cancel_api_run(backup_run_id)
        return True
    if engine_run.cancel_run(run_id):
        return True
    try:
        from agno.agent import Agent
    except ImportError:
        return False
    agent_stream.request_cancel(Agent, run_id)
    return True
