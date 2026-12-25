# Partly ported from OpenMausBot (server/drivers/acp/opencode-go.ts, server/drivers/acp/opencode-unreached.ts, server/drivers/acp/opencode-typed-model.ts, server/drivers/acp/opencode-model-refresh.ts, shared/opencode-model-id.ts), Copyright 2026 Milind Soni and OpenMausBot contributors, Apache License 2.0; changed: ported to Python and adapted.
"""OpenCode: its spec. Its turn protocol is the ACP core (``acp/core.py``).

OpenCode runs its free models with no sign-in, and the models of every
provider ``opencode auth login`` has stored. Status comes from ``opencode auth
list`` alone: OpenAlgo never reads OpenCode's sign-in files, and no provider
key in OpenAlgo's environment reaches it. The one file of OpenCode's it reads
is the trader's list of recent models (:func:`recent_model`), for the model
OpenCode's default stands for.

Security invariant, the confinement lever: every turn sets
``OPENCODE_PERMISSION`` to deny every permission OpenCode has, by name and by
``*``, and to allow only the tools of that turn's bridge, ``<bridge>_*``.
opencode 1.19.0 merges that over its configuration's own rules, which keep
their place, and the last matching rule wins, so a rule of the operator's
own could allow a tool again. No configuration of the operator's loads: every
OpenCode child runs with a home and a configuration folder of OpenAlgo's own
(``EngineSpec.private_home``), project configuration is off, and
``OPENCODE_PURE`` keeps plugins from loading. Its database, which holds an
OpenCode console account whose organisation configuration would load, and
the folder it takes machine-wide configuration from are OpenAlgo's own too
(``EngineSpec.private_paths``); its sign-in stays in the operator's data
folder. opencode 1.19.0 then offers its model the bridge's tools alone: its
shell, file, web, task and todo tools are absent, no MCP server of the
operator's starts, and a call of any other tool is refused as a tool it does
not have (``REFUSAL``).

Two more sources would load over a turn's policy, so OpenCode does not run
while either is there: a ``wellknown`` sign-in, whose server's configuration
opencode 1.19.0 fetches into every session (``parse_providers``, asked again
at a turn's start, ``StatusCheck.gates_turns``), and configuration an
administrator manages for the machine, in the system's managed folder or in
macOS managed preferences (``managed_configuration``, at every status check
and turn start).

Known open risk: a ``wellknown`` sign-in made within
``discovery.TURN_STATUS_FRESH_S`` of a listing that let a turn start loads
into the turns that start in that time. The safety Test reports any tool a
source OpenAlgo does not know adds.

opencode 1.19.0 announces each tool call its model makes as ``in_progress``
before it looks the tool up, so the tripwire judges its own tools when the
call ends (``AcpLaunch.own_calls_end_first``).

Known open risk: opencode 1.19.0 on Windows held more than 2 GB, and once
6.5 GB, while it retried a free model's usage limit without answering the
prompt, so a turn is stopped at :data:`MEMORY_CAP_MB`.
"""

from __future__ import annotations

import json
import math
import os
import re
import shlex
import stat
import sys
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from services.agent.engines import discovery
from services.agent.engines import models as engine_models
from services.agent.engines.acp import opencode_signins as signins
from services.agent.engines.acp.launch import AcpLaunch, ModelFailure
from services.agent.engines.procs import ProbeOutput, user_home
from services.agent.engines.spec import (
    CatalogRefresh,
    Confinement,
    EngineKey,
    EngineModel,
    EngineSpec,
    Install,
    ModelList,
    Release,
    ReleaseAsset,
    SignIn,
    StatusCheck,
    TypedModels,
    npm,
    script,
    version_triple,
)
from services.agent.engines.status import SignInStatus, bounded_text
from services.agent.engines.turn import model_id_ok
from services.agent.frames import ErrorKind

TITLE = "OpenCode"
MEMORY_CAP_MB = 4096
#: The keys a trader may save for OpenCode, by the variable opencode reads each
#: from: OpenCode Zen's and Go's (opencode 2.5.1 reads ``OPENCODE_API_KEY``
#: for both), then each provider's, as models.dev names them.
KEYS: tuple[EngineKey, ...] = (
    EngineKey("OPENCODE_API_KEY", "OpenCode Zen and Go"),
    EngineKey("ANTHROPIC_API_KEY", "Anthropic"),
    EngineKey("OPENAI_API_KEY", "OpenAI"),
    EngineKey("GEMINI_API_KEY", "Google Gemini"),
    EngineKey("GOOGLE_API_KEY", "Google"),
    EngineKey("DEEPSEEK_API_KEY", "DeepSeek"),
    EngineKey("GROQ_API_KEY", "Groq"),
    EngineKey("KIMI_API_KEY", "Kimi"),
    EngineKey("MOONSHOT_API_KEY", "Moonshot AI"),
    EngineKey("MINIMAX_API_KEY", "MiniMax"),
    EngineKey("CLINE_API_KEY", "Cline"),
)
#: opencode 1.19.4 and 2.5.1 answer from their models.dev cache with
#: OPENCODE_DISABLE_MODELS_FETCH=1; without it each starts a refetch in the
#: background, which on 1.19.4 holds a lock across processes that one ended
#: mid-fetch leaves held for a minute. opencode 1.19.4 refetches with ``models
#: --refresh``; 2.5.1 refuses that flag and offers a refetched catalog to a
#: session opened after its own refetch ends.
_CACHE_ONLY = {"OPENCODE_DISABLE_MODELS_FETCH": "1"}
CATALOG_REFRESH = CatalogRefresh(cache_only=_CACHE_ONLY, args=("models", "--refresh"))
CATALOG_REFRESH_2 = CatalogRefresh(cache_only=_CACHE_ONLY, settle_s=10.0)
_PROGRAM_DATA = "C:\\ProgramData"
_MANAGED_PLIST = "ai.opencode.managed.plist"
MAX_MODELS = 500

#: Every permission opencode 1.19.0 asks about, denied by name as well as by
#: ``*``: a wildcard alone leaves OpenCode's more specific rules for
#: ``external_directory`` and ``read`` in place.
PERMISSIONS: tuple[str, ...] = (
    "*",
    "external_directory",
    "read",
    "edit",
    "bash",
    "glob",
    "grep",
    "list",
    "task",
    "lsp",
    "skill",
    "webfetch",
    "websearch",
    "codesearch",
    "todoread",
    "todowrite",
    "doom_loop",
    "question",
)

_ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
_CREDENTIALS = re.compile(r"^\W*(\d+)\s+credentials?\s*$", re.M)
# opencode 1.19.0 prints each credential after clack's bullet, U+25CF, or "•"
# on a terminal without unicode.
_ROW = re.compile(r"^[●•]\s+(?P<name>.+?)\s+(?P<type>api|oauth|wellknown)\s*$")
_MODEL_LINE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._+\[\]-]*/[A-Za-z0-9][A-Za-z0-9._:/+\[\]-]*")
REFUSAL = re.compile(
    r"Model tried to call unavailable tool '[^'\n]{0,128}'\. Available tools: (?P<tools>[^\n]{0,8192}?)\.?"
)
#: opencode 2.5.1's words for a tool it does not have; "none" when it has none.
REFUSAL_2 = re.compile(
    r"Tool '[^'\n]{0,128}' not found\. Available tools: (?P<tools>[^\n]{0,8192}?)\.?"
)
#: opencode 2.5.1's tool input repair runs a model's call of these as the tool
#: named here, so its refusal of the call quotes that name.
REPAIRED_2 = {"bash": "shell", "Bash": "shell"}
#: opencode 2.5.1's session runner's words for a call of a tool its permissions
#: keep out of the request, which name no tools.
UNOFFERED_2 = re.compile(
    r'No tool named "(?P<tool>[^"\n]{0,128})" is currently available\. '
    r"Please use a tool from the available tool list\."
)

_FUNDS = re.compile(
    r"insufficient (?:account )?(?:funds|balance|credits?)|out of credits?|"
    r"no credits? (?:left|remaining)|not enough credits?|payment required|"
    r"\bbalance is too low\b|\bused all (?:of )?(?:your |its |the )?(?:available )?credits?\b|"
    r"\b(?:status(?:\s*code)?|statusCode|http)[\"']?\s*[:=]?\s*402\b",
    re.I,
)
# opencode 2.5.1 names each failure by type, such as "provider.free-limit".
_FREE_LIMIT = re.compile(
    r"\bFreeUsageLimitError\b|\bprovider\.free-limit\b|\bfree\s+usage\s+(?:limit|exceeded)\b|"
    r"\bfree\s+(?:tier|quota|models?)\s+(?:limit\s+)?(?:reached|exceeded|exhausted|used up)\b",
    re.I,
)
# A quota for a day, a week or a month, which waiting a minute does not lift,
# whatever words a provider wraps it in: OpenRouter's "Rate limit exceeded:
# free-models-per-day", Groq's "Rate limit reached ... on tokens per day
# (TPD)", OpenAI's requests per day (RPD), Cerebras's "Tokens per day limit
# exceeded", xAI's "monthly spending limit", Anthropic's "API usage limits".
_LIMIT = re.compile(
    r"\bquota\b|usage limits?\b|\b(?:Free|Go)UsageLimitError\b|"
    r"\b(?:hourly|daily|weekly|monthly|5-hour)\s+(?:(?:token|request|usage|spend(?:ing)?|rate)\s+)?"
    r"limits?\b|\bper[ _-](?:day|week|month)\b|\b[TR]PD\b|"
    r"\bspend(?:ing)? limit\b|\bkey limit exceeded\b|"
    r"\bprovider\.(?:go-limit|quota|budget-limit|model-budget-limit|chatgpt-workspace-limit)\b",
    re.I,
)
_SUBSCRIPTION = re.compile(r"\bsubscription\b|\bprovider\.go-access\b", re.I)
_CONSOLE_REFUSAL = re.compile(
    r"\bsubscri(?:be|ption)\b|\bplan\b|\bforbidden\b|\b403\b|\bbalance\b|\bbilling\b",
    re.I,
)
# opencode 1.19.0: "This API key has expired. Create a new API key in OpenCode
# Console ... Signing in again will not renew this key."
_KEY_EXPIRED = re.compile(r"api key (?:has |is )?(?:been )?expired|expired api key", re.I)
_KEY = re.compile(
    r"invalid (?:x-)?api[ _-]?key|api key (?:is |has been )?(?:invalid|not valid|revoked)|"
    r"incorrect api key|unauthori[sz]ed|\b401\b|authentication failed|\bprovider\.auth\b",
    re.I,
)
_NO_SIGN_IN = re.compile(
    r"api key (?:is )?missing|authentication required|(?:^|internal error: )user not found\b",
    re.I,
)
_UNREACHED = re.compile(
    r"\bECONNREFUSED\b|\bConnectionRefused\b|\bCannot connect to API: Unable to connect\b|"
    r"\bprovider\.transport\b"
)
# opencode 2.5.1 compacts a session mid-turn once its prompt nears the model's
# window, and answers the prompt with one of these when the summary is empty,
# off its template, cut at the output limit or blocked, or its call failed.
_COMPACTION = re.compile(
    r"\bCompaction (?:produced no summary|summary did not match the required template|"
    r"summary reached the output token limit|summary was blocked by the provider|"
    r"generation failed)\b"
)
# opencode 1.19.6 answers with the provider's words once its own retries are
# spent: "The inference service is overloaded. Please try again later." from
# OpenCode Go.
_BUSY = re.compile(
    r"\boverloaded\b|\btry again later\b|\btoo many requests\b|\brate[ -]?limit(?:ed)?\b|"
    r"\bservice (?:is )?(?:temporarily )?unavailable\b|\bbad gateway\b|\bgateway time-?out\b|"
    r"\binternal server error\b|\bprovider\.internal\b|"
    r"\b(?:status(?:\s*code)?|statusCode|http)[\"']?\s*[:=]?\s*(?:429|5\d\d)\b",
    re.I,
)


def permission_policy(bridge_name: str | None) -> dict[str, str]:
    """``OPENCODE_PERMISSION`` for a turn: everything denied, the bridge's tools allowed.

    OpenCode's last matching rule wins, so the bridge's rule comes after ``*``.
    """
    policy = dict.fromkeys(PERMISSIONS, "deny")
    if bridge_name:
        policy[f"{bridge_name}_*"] = "allow"
    return policy


#: The keys of a turn's inline configuration that its launch keeps: which
#: providers and models it runs on. Security invariant: nothing that grants a
#: tool, a permission, an agent, an MCP server, a plugin or instructions passes,
#: since an agent's own ``permission`` outranks ``OPENCODE_PERMISSION``.
CARRIED_KEYS = frozenset(
    {"provider", "enabled_providers", "disabled_providers", "model", "small_model"}
)


TYPED_PREFIX = "typed::"
_TYPED_MODEL = re.compile(r"[A-Za-z0-9][\w.-]{0,63}/[A-Za-z0-9][\w.:@+/-]{0,199}", re.ASCII)


def typed_saved_id(text: str) -> str | None:
    """The id a row keeps for a ``provider/model`` id the trader typed by hand,
    or None when ``text`` cannot be an OpenCode model a turn takes."""
    model = text.strip()
    if not _TYPED_MODEL.fullmatch(model) or model.endswith("/"):
        return None
    saved = f"{TYPED_PREFIX}{model}"
    return saved if model_id_ok(saved) else None


def typed_model(saved: str | None) -> str | None:
    """The ``provider/model`` id inside a row's id typed by hand, or None."""
    if not saved or not saved.startswith(TYPED_PREFIX):
        return None
    model = saved.removeprefix(TYPED_PREFIX)
    return model if typed_saved_id(model) == saved else None


def runs_typed(saved: str, listed: Collection[str]) -> bool:
    """Whether OpenCode can run a model typed by hand: only under a provider it
    lists a model of now. opencode 2.2.5 offers a model declared under a
    provider it has no record of, then refuses every prompt to it
    (``provider.no-route``)."""
    model = typed_model(saved)
    if model is None:
        return False
    provider = model[: model.index("/") + 1]
    return any(listed_id.startswith(provider) for listed_id in listed)


def typed_label(saved: str) -> str:
    return f"{typed_model(saved) or saved} (typed by hand)"


def option_value(model: str) -> str:
    """The model option's value for a turn's model id."""
    return typed_model(model) or model


def _declared(model: str | None, spec: EngineSpec) -> dict[str, Any]:
    """The provider section that declares a model typed by hand to OpenCode for
    one child, when it can run it: opencode 1.19.4 and 2.5.1 add a model named
    under a provider's ``models`` to that provider's catalog."""
    typed = typed_model(model)
    listed = [known.id for known in engine_models.known_models(spec)]
    if typed is None or model is None or not runs_typed(model, listed):
        return {}
    provider, _, name = typed.partition("/")
    return {provider: {"models": {name: {}}}}


def missing_sign_in(model: str, listed: Collection[str]) -> str | None:
    """The sign-in ``model`` lacks, as :func:`signins.missing` reads it; a model
    typed by hand lacks none while ``listed`` offers its provider, which a
    sign-in or a key saved on the OpenCode card can both bring."""
    if runs_typed(model, listed):
        return None
    return signins.missing(option_value(model), listed)


def typed_row_name(model: str | None) -> str:
    typed = typed_model(model)
    return f"{signins.row_name(typed)} (typed by hand)" if typed else signins.row_name(model)


def launch_config(
    model: str | None, carried: str | None = None, declared: Mapping[str, Any] | None = None
) -> str:
    """``OPENCODE_CONFIG_CONTENT`` for a child: the :data:`CARRIED_KEYS` of
    ``carried``, the inline configuration its environment holds already, with
    the title agent off and, with ``model``, that model as both the session's
    and the small one, and the ``declared`` providers' models.

    opencode 1.19.6 titles each new session with a model call of its own, the
    hidden ``title`` agent's, on a small model of the session's provider that
    can be a paid one, and opens a session on its own default, an OpenCode Zen
    model under OpenAlgo's homes, until ``session/set_config_option`` arrives.
    """
    try:
        found = json.loads(carried) if carried else {}
    except (ValueError, RecursionError):
        found = {}
    config: dict[str, Any] = {
        key: value
        for key, value in (found.items() if isinstance(found, dict) else ())
        if key in CARRIED_KEYS
    }
    config["agent"] = {"title": {"disable": True}}
    if model:
        config |= {"model": model, "small_model": model}
    if declared:
        config["provider"] = _with_declared(config.get("provider"), declared)
    return json.dumps(config)


def _with_declared(carried: object, declared: Mapping[str, Any]) -> dict[str, Any]:
    providers = dict(carried) if isinstance(carried, dict) else {}
    for name, section in declared.items():
        own = providers.get(name)
        if not isinstance(own, dict):
            providers[name] = section
            continue
        own_models = own.get("models")
        models = {
            **section.get("models", {}),
            **(own_models if isinstance(own_models, dict) else {}),
        }
        providers[name] = {**own, "models": models}
    return providers


CONFIG_CONTENT = launch_config(None)


def turn_env(
    env: Mapping[str, str], bridge_name: str | None, _web: bool, model: str | None
) -> dict[str, str]:
    return {
        "OPENCODE_PERMISSION": json.dumps(permission_policy(bridge_name)),
        "OPENCODE_CONFIG_CONTENT": launch_config(
            option_value(model) if model else None,
            env.get("OPENCODE_CONFIG_CONTENT"),
            _declared(model, SPEC),
        ),
    }


def refusal_tools(text: str) -> tuple[str, ...] | None:
    """The tools OpenCode's refusal of a tool it does not have says it has, or None.

    opencode 1.19.0 answers a call of a tool it does not offer with "Model
    tried to call unavailable tool 'invalid'. Available tools: a, b.", and
    opencode 2.5.1 with "Tool 'invalid' not found. Available tools: a, b".
    """
    stripped = text.strip()
    match = REFUSAL.fullmatch(stripped)
    if match is None:
        match = REFUSAL_2.fullmatch(stripped)
        if match is not None and match.group("tools").strip() == "none":
            return ()
    if match is None:
        return None
    listed = match.group("tools").strip()
    return tuple(name.strip() for name in listed.split(",") if name.strip()) if listed else ()


def unoffered_refused_2(text: str, name: str, _arguments: object) -> bool:
    """Whether ``text`` is opencode 2.5.1's refusal of this very call, of a tool
    OpenAlgo does not offer: its permissions keep every other tool out of the
    request, and its session runner answers a call of one with words that name
    the tool asked for, or the tool its input repair runs that call as.
    ``name`` is the call's name as the turn shows it, cut to its length. The
    turn shows a call of a tool its bridge offers as ``mcp__<bridge>__<tool>``,
    never by OpenCode's name for it, so words that name that tool never match.
    The cut makes two names longer than 64 characters that share their first
    61 compare equal. That is harmless: a refused call ran nothing, and the
    only call it could hide is an unoffered tool that did run, the breach
    class the known open risk below names.

    Known open risk: a tool OpenCode did run, its shell or a tool of an
    operator's MCP server, can fail with these exact words as its whole output,
    and its call then reads as refused. CI's real-program check configures such
    a server and requires that OpenCode offers the model only the bridge's tools.
    """
    from services.agent.engines.acp import core

    match = UNOFFERED_2.fullmatch(text)
    if match is None:
        return False
    return core.bounded_text(match["tool"], core.MAX_NAME_CHARS) in (name, REPAIRED_2.get(name))


def _error_text(error: Mapping[str, Any]) -> str:
    data = error.get("data")
    data = data if isinstance(data, dict) else {}
    parts = (error.get("message"), data.get("message"), data.get("details"), data.get("errorName"))
    return " ".join(part for part in parts if isinstance(part, str))


@dataclass(frozen=True)
class _Account:
    """An OpenCode sign-in of OpenCode's own, whose keys OpenCode Console makes:
    ``product`` as OpenCode sells it, ``name`` as ``opencode auth list`` shows it."""

    product: str
    name: str

    @property
    def label(self) -> str:
        if self.product == self.name:
            return self.product
        return f'{self.product} (listed as "{self.name}")'


_ZEN = _Account("OpenCode Zen", "OpenCode")
_GO = _Account("OpenCode Go", "OpenCode Go")
_CONSOLE_ACCOUNTS = {"opencode": _ZEN, "opencode-go": _GO}
_NAMES_GO = re.compile(r"\bOpenCode Go\b|\bopencode-go\b", re.I)
_NAMES_CONSOLE = re.compile(r"\bOpenCode (?:Console|Zen)\b|\bopencode\.ai\b", re.I)
_ANOTHER = "choose a model from another sign-in for OpenCode in Agent settings"
COMPACTION_FAILED = (
    f"{TITLE} could not shorten this long chat to go on with it. Choose Start fresh in the "
    "context ring beside Send, or press Ctrl+Shift+K in the message box, then send your "
    "message again. Or start a new chat."
)
WINDOW_TOO_SMALL = (
    f"This model's context window is too small for {TITLE} 2 to answer in. Choose an "
    f"{TITLE} model with a larger context window and send your message again, or start a "
    "new chat on another model."
)
RESULTS_FILLED_WINDOW = (
    f"This reply's own tool results filled the model's context window, and {TITLE} 2 could "
    f"not make room to answer. Ask for less in one message, choose an {TITLE} model with a "
    "larger context window, or start a new chat on another model."
)


def _provider(model: str | None) -> str | None:
    return model.split("/", 1)[0] if model and "/" in model else None


def _console_account(model: str | None, text: str) -> _Account | None:
    """The sign-in of OpenCode's own that ``model`` answers through. OpenCode's
    own default model (None) is read from the error's words."""
    provider = _provider(model)
    if provider is not None:
        return _CONSOLE_ACCOUNTS.get(provider)
    if _NAMES_GO.search(text):
        return _GO
    return _ZEN if _NAMES_CONSOLE.search(text) else None


def _key_sentence(spec: EngineSpec, model: str | None, text: str, verb: str) -> str:
    login = discovery.own_sign_in(spec)
    account = _console_account(model, text)
    if account is not None:
        return (
            f"The key of {account.label} {verb}. To drop only that key, run "
            f"{discovery.own_sign_in(spec, out=True)} and choose {account.name}; your other "
            "sign-ins stay. "
            "Or create a new key in OpenCode Console (opencode.ai/console) and add it with "
            f"{login}. Or {_ANOTHER}."
        )
    provider = _provider(model)
    if provider is not None:
        return (
            f'The key of the "{bounded_text(provider, 64)}" sign-in {verb}. Make a new key with '
            f"that provider and add it with {login}, or {_ANOTHER}."
        )
    return (
        f"The key {TITLE}'s own default model uses {verb}. Add a working key with {login}, "
        f"or {_ANOTHER}."
    )


def _busy_sentence(model: str | None, text: str) -> str:
    account = _console_account(model, text)
    provider = _provider(model)
    if account is not None:
        service = f"{account.product}'s service"
    elif provider is not None:
        service = f'The "{bounded_text(provider, 64)}" service'
    else:
        service = f"The service behind {TITLE}'s own default model"
    return f"{service} is busy right now. Try again in a minute, or {_ANOTHER}."


def _console_sentence(account: _Account) -> str:
    check = (
        "It needs an active OpenCode Go plan and a working key: check both"
        if account is _GO
        else "Check its key and balance"
    )
    return (
        f"{account.label} did not answer. {check} in OpenCode Console (opencode.ai/console), "
        f"or {_ANOTHER}."
    )


_FIRST_MATCH = (
    ("free_limit", _FREE_LIMIT),
    ("funds", _FUNDS),
    ("limit", _LIMIT),
    ("key_expired", _KEY_EXPIRED),
    ("key_refused", _KEY),
)
#: What each failure says about the model's sign-in (``opencode_signins``).
_SIGN_IN_REASON = {
    "free_limit": "free_limit",
    "funds": "plan",
    "limit": "limit",
    "key_expired": "key_expired",
    "key_refused": "key_refused",
    "console": "plan",
    "subscription": "plan",
}
#: Failures opencode 1.19.6 tries again on its own; any other ends the turn.
_TRIED_AGAIN = frozenset({"busy", "unreached", None})


def _failure(text: str, code: object, model: str | None) -> str | None:
    """Which failure an error's words are, in the order their sentences are tried:
    a usage limit, a plan or a key before a busy service, whose words a limit
    can share ("try again later")."""
    for reason, pattern in _FIRST_MATCH:
        if pattern.search(text):
            return reason
    if _NO_SIGN_IN.search(text) or code == -32000:
        return "no_sign_in"
    if _console_account(model, text) is not None and _CONSOLE_REFUSAL.search(text):
        return "console"
    if _SUBSCRIPTION.search(text):
        return "subscription"
    if _BUSY.search(text):
        return "busy"
    if _UNREACHED.search(text):
        return "unreached"
    return None


def _spoken(names: list[str]) -> str:
    return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} or {names[-1]}"


def _reached(model: str | None, limit: str) -> tuple[str, str]:
    """That ``limit`` of the sign-in ``model`` answers through is reached, and
    where else the trader can turn: the other sign-ins, as a phrase."""
    provider = signins.provider_of(model)
    others = signins.others(provider)
    here = f" ({_spoken(others)} here)" if others else ""
    named = signins.name_of(provider) if provider else TITLE
    owner = (
        f"{named}'s {limit}"
        if named != provider
        else f'The {limit} of the "{bounded_text(provider, 64)}" sign-in'
    )
    subject = f" for {bounded_text(signins.short(model), 64)}" if model else ""
    return f"{owner} is reached{subject}.", here


def _free_limit_sentence(model: str | None) -> str:
    reached, here = _reached(model, "free usage limit")
    return (
        f"{reached} Choose a model from another sign-in for {TITLE} in Agent settings{here}, "
        "or try again after the limit resets."
    )


def _limit_sentence(model: str | None) -> str:
    reached, here = _reached(model, "usage limit")
    return (
        f"{reached} Wait for it to reset, or choose a model from another sign-in for {TITLE} "
        f"in Agent settings{here}."
    )


def error_sentence(error: Mapping[str, Any], model: str | None) -> tuple[str, str] | None:
    return _error_sentence(SPEC, error, model)


def error_sentence_2(error: Mapping[str, Any], model: str | None) -> tuple[str, str] | None:
    return _error_sentence(SPEC_2, error, model)


def fresh_session_error_2(error: Mapping[str, Any], model: str | None) -> tuple[str, str] | None:
    """A compaction opencode 2.5.1 cannot finish on a session the turn opened.

    It compacts before a step once its estimate of the prompt passes the
    model's window less the larger of 15 percent and 16000 tokens. On a new
    session that estimate is its own instructions and tools with the message,
    so a fresh session would meet the same failure.
    """
    return _compaction_said(error, model, WINDOW_TOO_SMALL)


def results_filled_error_2(error: Mapping[str, Any], model: str | None) -> tuple[str, str] | None:
    """A compaction opencode 2.5.1 cannot finish on a session the turn opened,
    once the reply's own tool results are in it: its estimate then counts the
    last step's measured tokens and those results."""
    return _compaction_said(error, model, RESULTS_FILLED_WINDOW)


def _compaction_said(
    error: Mapping[str, Any], model: str | None, sentence: str
) -> tuple[str, str] | None:
    failure, text = _cause(error, model)
    if failure is None and _COMPACTION.search(text):
        return ErrorKind.PROVIDER, sentence
    return None


def _cause(error: Mapping[str, Any], model: str | None) -> tuple[str | None, str]:
    text = _error_text(error)
    failure = _failure(text, error.get("code"), model)
    data = error.get("data")
    if failure is None and isinstance(data, dict) and data.get("errorName") == "provider.no-route":
        failure = "unreached"
    return failure, text


def _error_sentence(
    spec: EngineSpec, error: Mapping[str, Any], model: str | None
) -> tuple[str, str] | None:
    """The trader's sentence for an error OpenCode answered the prompt with.

    opencode 1.18 and 1.19 wrap a provider's refusal as ``-32603`` with
    ``data.errorName`` ``APIError``, and the provider's words in the message.
    A key or plan sentence names the sign-in the model answers through, and
    never repeats the provider's words, which can carry a key or an account.
    """
    failure, text = _cause(error, model)
    if failure is None and _COMPACTION.search(text):
        return ErrorKind.PROVIDER, COMPACTION_FAILED
    return _sentence(spec, failure, model, text)


def failure_of(error: Mapping[str, Any], model: str | None) -> str | None:
    """What an error the prompt was answered with says about the model's sign-in."""
    return _SIGN_IN_REASON.get(_failure(_error_text(error), error.get("code"), model) or "")


def _sentence(
    spec: EngineSpec, failure: str | None, model: str | None, text: str
) -> tuple[str, str] | None:
    if failure == "free_limit":
        return ErrorKind.LIMIT, _free_limit_sentence(model)
    if failure == "funds":
        return (
            ErrorKind.LIMIT,
            f"The {TITLE} account behind this model has run out of credit. Add credit there, "
            f"or choose one of {TITLE}'s free models.",
        )
    if failure == "limit":
        return ErrorKind.LIMIT, _limit_sentence(model)
    if failure == "key_expired":
        return ErrorKind.SIGNED_OUT, _key_sentence(spec, model, text, "has expired")
    if failure == "key_refused":
        return ErrorKind.SIGNED_OUT, _key_sentence(spec, model, text, "was refused")
    if failure == "no_sign_in":
        return (
            ErrorKind.SIGNED_OUT,
            f"{TITLE} has no working sign-in for {model or 'this model'}. Run "
            f"{discovery.own_sign_in(spec)} on the machine running OpenAlgo, or {_ANOTHER}.",
        )
    account = _console_account(model, text)
    if failure == "console" and account is not None:
        return ErrorKind.PROVIDER, _console_sentence(account)
    if failure == "subscription":
        return (
            ErrorKind.PROVIDER,
            f"This model needs an active subscription with its provider. Renew it, or {_ANOTHER}.",
        )
    if failure == "busy":
        return ErrorKind.PROVIDER, _busy_sentence(model, text)
    if failure == "unreached":
        return (
            ErrorKind.PROVIDER,
            f"{TITLE} could not reach the server of {model or 'its model'}. Check the "
            "machine's connection, or choose another model.",
        )
    return None


# opencode 1.19.6 with --print-logs writes one logfmt line to stderr for each
# failed model call, then may wait out the provider's retry-after (up to 2^31
# ms) before trying again, five times at most, with nothing sent over ACP:
# timestamp=... level=ERROR ... message="stream error" ... error.error="AI_APICallError: ..."
_STREAM_ERROR = re.compile(r'\bmessage="stream error"')
#: The attributes that hold a failed call's message, the first found kept:
#: opencode 1.19.6 writes it as ``error.error``. A value never spans lines,
#: since logfmt writes a line end in one as ``\n``.
_LOGGED_ERRORS = tuple(
    re.compile(rf'(?:^|\s){re.escape(name)}="((?:[^"\\\n]|\\.)*)"')
    for name in ("error.error", "error.message")
)
_LOGGED_MODEL = re.compile(r"\bproviderID=(\S+) modelID=(\S+)")


#: The fields of an opencode 1.19.6 log line the engines log keeps. Its line
#: for a failed call also holds the request it sent and the provider's whole
#: answer, which carry the conversation.
LOGGED_FIELDS = frozenset(
    {
        "timestamp",
        "level",
        "run",
        "message",
        "service",
        "providerID",
        "modelID",
        "session.id",
        "small",
        "agent",
        "mode",
        "error.name",
        "error.error",
        "error.message",
        "error.statusCode",
        "error.isRetryable",
    }
)
_LOGFMT_TOKEN = re.compile(r'\s*(?:([A-Za-z_][\w.]*)=)?("(?:[^"\\]|\\.)*"|[^\s"]*)(?=\s|$)')


def _logfmt_fields(line: str) -> tuple[list[tuple[str, str]], int]:
    """The fields of a logfmt line, read in order from its start, and how many
    other tokens it holds. A quoted value the line was cut inside ends the
    reading, so no text in it is ever read as a field."""
    fields: list[tuple[str, str]] = []
    others = 0
    at = 0
    while (found := _LOGFMT_TOKEN.match(line, at)) and found.end() > at:
        if found.group(1):
            fields.append((found.group(1), found.group(2)))
        else:
            others += 1
        at = found.end()
    return fields, others + bool(line[at:].strip())


def logged_stderr(line: str) -> str:
    """What the engines log keeps of one line opencode wrote to stderr: of one of
    its log lines, only the :data:`LOGGED_FIELDS`; any other line whole."""
    fields, others = _logfmt_fields(line)
    if not any(name == "level" for name, _ in fields):
        return line
    kept = [f"{name}={value}" for name, value in fields if name in LOGGED_FIELDS]
    dropped = len(fields) - len(kept) + others
    return " ".join(kept) + (f" ({dropped} other fields not kept)" if dropped else "")


def stderr_failure(line: str, model: str | None) -> ModelFailure | None:
    """A failed model call in one line opencode 1.19.6 wrote to stderr."""
    if not _STREAM_ERROR.search(line):
        return None
    logged = next((found for pattern in _LOGGED_ERRORS if (found := pattern.search(line))), None)
    words = re.sub(r"\\(.)", r"\1", logged.group(1)) if logged else ""
    named = _LOGGED_MODEL.search(line)
    return _model_failure(SPEC, words, f"{named.group(1)}/{named.group(2)}" if named else model)


def _model_failure(spec: EngineSpec, words: str, model: str | None) -> ModelFailure:
    """A failed model call on ``model`` that ``words`` describe."""
    failure = _failure(words, None, model)
    said = _sentence(spec, failure, model, words)
    provider = signins.provider_of(model)
    where = signins.name_of(provider) if provider else TITLE
    reason = _SIGN_IN_REASON.get(failure or "")
    if failure in _TRIED_AGAIN:
        reach = f"{TITLE} could not reach {where if provider else 'its model'}"
        answered = f"{where} answered with an error"
        phrase, retrying = {
            "busy": (f"{where} was busy", f"{where} is busy, retrying"),
            "unreached": (reach, f"{reach}, retrying"),
        }.get(failure or "", (answered, f"{answered}, retrying"))
        gave_up = said or (
            ErrorKind.PROVIDER,
            f"{where} kept answering with an error, so OpenAlgo stopped the reply. Try again "
            f"later, or {_ANOTHER}.",
        )
        return ModelFailure(words, None, retrying, gave_up, model, phrase=phrase)
    final = said or (ErrorKind.PROVIDER, f"{where} refused the reply. {_ANOTHER.capitalize()}.")
    phrase = f"{where}: {signins.FAILURE_WORDS.get(reason or '', 'refused')}"
    return ModelFailure(words, final, "", final, model, reason, phrase)


def managed_files() -> tuple[Path, ...]:
    """Where opencode 1.19.0 takes configuration an administrator manages, which
    loads over every other source (config/managed.ts). On Windows both the
    ``ProgramData`` OpenAlgo runs with and the default, since a child gets
    none and falls back to it."""
    if sys.platform == "win32":
        roots = dict.fromkeys((os.environ.get("ProgramData") or _PROGRAM_DATA, _PROGRAM_DATA))
        folders = [Path(root) / "opencode" for root in roots]
    elif sys.platform == "darwin":
        folders = [Path("/Library/Application Support/opencode")]
    else:
        folders = [Path("/etc/opencode")]
    files = [folder / name for folder in folders for name in ("opencode.json", "opencode.jsonc")]
    if sys.platform == "darwin":
        import pwd

        preferences = Path("/Library/Managed Preferences")
        account = pwd.getpwuid(os.getuid()).pw_name
        files += [preferences / account / _MANAGED_PLIST, preferences / _MANAGED_PLIST]
    return tuple(files)


def managed_configuration() -> str | None:
    """Why OpenCode cannot run while the machine holds configuration an
    administrator manages for it, or None. Existence checks alone: nothing is
    read."""
    found = next((path for path in managed_files() if os.path.exists(path)), None)
    if found is None:
        return None
    container = discovery.command_context(remote_client=True).container
    remove = (
        f"Remove it inside the container with docker exec -u root -it {container} rm "
        f"{shlex.quote(str(found))}"
        if container is not None
        else "Remove it, or ask whoever manages this machine to"
    )
    return (
        f"This machine has {TITLE} settings an administrator manages, in {found}. {TITLE} "
        "loads them over everything OpenAlgo sets, so they could give it tools OpenAlgo "
        f"does not allow, and OpenAlgo does not run {TITLE} while that file is there. "
        f"{remove}, then choose Check again in Agent settings."
    )


def _serves_configuration(spec: EngineSpec, names: list[str]) -> str:
    shown = [name for name in (bounded_text(name, 200) for name in names) if name]
    server = ", ".join(shown) if shown else "a server"
    return (
        f"{TITLE} has a sign-in for {server} that loads settings from that server into "
        f"every {TITLE} session, and they could give {TITLE} tools OpenAlgo does not allow. "
        f"Remove it with {discovery.own_sign_in(spec, out=True)} on the machine "
        "running OpenAlgo, then choose Check again in Agent settings."
    )


def session_gone(error: Mapping[str, Any]) -> bool:
    """opencode 1.19.0 answers a resume or load of a session it does not have
    with ``-32603`` "OpenCode service failure" from its ``session`` service."""
    data = error.get("data")
    return isinstance(data, dict) and data.get("service") == "session"


def parse_providers(out: ProbeOutput) -> SignInStatus:
    """``opencode auth list``, which exits 0 either way.

    opencode 1.19.0 prints a "Credentials" section with one row per stored
    sign-in, ``<provider> <api|oauth|wellknown>``, and a count, "4
    credentials". None stored still runs OpenCode's free models.

    Security invariant: OpenCode is usable only on a listing whose rows add up
    to its count and hold no ``wellknown`` sign-in, whose server's settings
    opencode 1.19.0 fetches and loads into every session (config.ts).
    """
    text = _ANSI.sub("", out.stdout or "").replace("\r", "")
    count = _CREDENTIALS.search(text)
    if out.returncode not in (0, None) or count is None:
        return SignInStatus(None)
    rows = [match for line in text.splitlines() if (match := _ROW.match(line.strip()))]
    if len(rows) != int(count.group(1)):
        return SignInStatus(None)
    signins.remember((row.group("name"), row.group("type")) for row in rows)
    if not rows:
        return SignInStatus(True, {"method": "free"})
    remote = [row.group("name") for row in rows if row.group("type") == "wellknown"]
    if remote:
        return SignInStatus(None, detail=_serves_configuration(SPEC, remote))
    types = {row.group("type") for row in rows}
    return SignInStatus(True, {"method": "subscription"} if "oauth" in types else {})


#: The most of the trader's recent-model list OpenAlgo reads.
RECENT_MAX_BYTES = 64 * 1024


def recent_file() -> Path:
    """Where opencode 1.19 keeps the trader's recent models: ``opencode/model.json``
    in ``XDG_STATE_HOME``, else in ``~/.local/state`` (on Windows too)."""
    state = os.environ.get("XDG_STATE_HOME") or str(user_home() / ".local" / "state")
    return Path(state) / "opencode" / "model.json"


def _read_regular(path: Path, limit: int) -> bytes | None:
    """Up to ``limit`` + 1 bytes of ``path``, or None when it is not a regular
    file. Opened without blocking, so a FIFO or a device there cannot hold the
    request thread that reads it."""
    if not stat.S_ISREG(os.stat(path).st_mode):
        return None
    flags = os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0)
    descriptor = os.open(path, flags)
    try:
        handle = os.fdopen(descriptor, "rb")
    except BaseException:
        os.close(descriptor)
        raise
    with handle:
        if not stat.S_ISREG(os.fstat(handle.fileno()).st_mode):
            return None
        return handle.read(limit + 1)


def recent_model(listed: Collection[str]) -> str | None:
    """The newest model of the trader's own OpenCode recent list that is in
    ``listed``, or None.

    opencode 1.19 takes its default model from that list, which it cannot see
    under OpenAlgo's homes; without it, it falls back to a model of its own
    (an OpenCode Zen model), which a stored Zen key that has expired fails.
    """
    try:
        raw = _read_regular(recent_file(), RECENT_MAX_BYTES)
        if raw is None or len(raw) > RECENT_MAX_BYTES:
            return None
        recent = json.loads(raw).get("recent")
    except (OSError, ValueError, AttributeError, RecursionError):
        return None
    for entry in recent if isinstance(recent, list) else ():
        if not isinstance(entry, dict):
            continue
        provider, model = entry.get("providerID"), entry.get("modelID")
        if isinstance(provider, str) and isinstance(model, str) and f"{provider}/{model}" in listed:
            return f"{provider}/{model}"
    return None


def parse_models(out: ProbeOutput) -> tuple[tuple[EngineModel, ...], str | None]:
    """``opencode models``: one ``provider/model`` id per line, in its order. The
    default is the trader's most recent of them (:func:`recent_model`)."""
    options: list[EngineModel] = []
    seen: set[str] = set()
    for line in _ANSI.sub("", out.stdout or "").splitlines():
        model = line.strip()
        if model in seen or not (model_id_ok(model) and _MODEL_LINE.fullmatch(model)):
            continue
        seen.add(model)
        provider = signins.provider_of(model)
        group = signins.name_of(provider) if provider else None
        options.append(EngineModel(model, signins.short(model), group))
        if len(options) >= MAX_MODELS:
            break
    return tuple(options), recent_model(seen)


#: The release of OpenCode 2 whose confinement was checked against the real program.
MIN_VERSION_2 = "2.5.1"
#: How long ``auth list --standalone`` may take: it starts OpenCode's server in
#: its own process first, 0.7 to 0.8 s on opencode 2.5.1.
STATUS_TIMEOUT_2_S = 20.0
#: The key under ``_meta`` of opencode 2.5.1's ``session_info_update`` for a
#: model call it will try again: ``{attempt, nextRetryAt, error: {type, message}}``,
#: or null once the next try starts.
RETRY_META = "opencode/retry"
_SIGN_IN_TYPES = {"key": "api", "oauth": "oauth", "external": "oauth"}


def permissions_2(bridge_name: str | None) -> list[dict[str, str]]:
    """opencode 2.5.1's ``permissions`` for a turn: every action on every
    resource denied, then the bridge's tools allowed. An MCP tool's action is
    ``<server>_<tool>``, the name the model calls it by. Its last matching rule
    wins, and it offers no tool whose action can only be denied."""
    rules = [{"action": "*", "resource": "*", "effect": "deny"}]
    if bridge_name:
        rules.append({"action": f"{bridge_name}_*", "resource": "*", "effect": "allow"})
    return rules


def policies_2(bridge_name: str | None) -> list[dict[str, str]]:
    """opencode 2.5.1's ``policies`` for a child: no MCP server is used but the
    bridge, whatever document names it, and no skill. Its last matching rule
    in a document wins."""
    rules = [{"action": "mcp.use", "resource": "*", "effect": "deny"}]
    if bridge_name:
        rules.append({"action": "mcp.use", "resource": bridge_name, "effect": "allow"})
    rules.append({"action": "skill.use", "resource": "*", "effect": "deny"})
    return rules


def launch_config_2(bridge_name: str | None, declared: Mapping[str, Any] | None = None) -> str:
    """``OPENCODE_CONFIG_CONTENT`` for an opencode 2.5.1 child.

    Security invariant: opencode 2.5.1 reads this document after the global,
    project, integration and remote ones and adds each document's agent rules
    after every global rule, so the ``build`` agent's rules here come last and
    win. Automations, which run sessions of their own, and the hidden
    ``title`` agent's model call are off. Its policies keep every MCP server
    but the bridge from starting, a Console workspace's remote ones included,
    unless an earlier document's policy allows one by name (opencode 2.5.1
    takes the earliest document's matching policy). ``declared``: the
    providers' models typed by hand that this child may run.
    """
    rules = permissions_2(bridge_name)
    config: dict[str, Any] = {
        "automations": False,
        "default_agent": "build",
        "permissions": rules,
        "agents": {"build": {"permissions": rules}, "title": {"disabled": True}},
        "policies": policies_2(bridge_name),
    }
    if declared:
        config["provider"] = dict(declared)
    return json.dumps(config)


def turn_env_2(
    _env: Mapping[str, str], bridge_name: str | None, _web: bool, model: str | None
) -> dict[str, str]:
    return {"OPENCODE_CONFIG_CONTENT": launch_config_2(bridge_name, _declared(model, SPEC_2))}


def system_folder() -> Path:
    """Where opencode 2.5.1 takes configuration for the whole machine, which it
    loads before every other source: ``ProgramData\\opencode`` on the drive
    Windows is on, ``/Library/Application Support/opencode`` on macOS and
    ``/etc/opencode`` elsewhere."""
    if sys.platform == "win32":
        import ctypes

        buffer = ctypes.create_unicode_buffer(260)
        length = ctypes.windll.kernel32.GetSystemWindowsDirectoryW(buffer, len(buffer))
        windows = buffer.value if 0 < length < len(buffer) else os.environ.get("SystemRoot", "C:\\")
        return Path(os.path.splitdrive(windows)[0] + "\\") / "ProgramData" / "opencode"
    if sys.platform == "darwin":
        return Path("/Library/Application Support/opencode")
    return Path("/etc/opencode")


def managed_configuration_2() -> str | None:
    """Why OpenCode 2 cannot run while the machine holds configuration for every
    OpenCode on it, or None. An existence check alone: nothing is read."""
    folder = system_folder()
    if not folder.is_dir():
        return None
    container = discovery.command_context(remote_client=True).container
    remove = (
        f"Remove it inside the container with docker exec -u root -it {container} rm -r "
        f"{shlex.quote(str(folder))}"
        if container is not None
        else "Remove it, or ask whoever manages this machine to"
    )
    return (
        f"This machine has {TITLE} settings for every account on it, in {folder}. {TITLE} "
        "loads them with everything OpenAlgo sets, so they could give it tools OpenAlgo "
        f"does not allow, and OpenAlgo does not run {TITLE} while that folder is there. "
        f"{remove}, then choose Check again in Agent settings."
    )


def parse_integrations(out: ProbeOutput) -> SignInStatus:
    """``opencode auth list --standalone --format json`` on opencode 2.5.1: each
    provider with a stored sign-in as ``{id, name, connections}``, a
    connection by type and method only, never its key.

    Security invariant: a sign-in to a server that serves configuration, whose
    id is that server's address, refuses OpenCode, as on opencode 1.19.
    """
    try:
        listed = json.loads(out.stdout or "null") if out.returncode in (0, None) else None
    except (ValueError, RecursionError):
        listed = None
    if not isinstance(listed, list):
        return SignInStatus(None)
    rows: list[tuple[str, str, str]] = []
    remote: list[str] = []
    for entry in listed:
        if not isinstance(entry, dict):
            return SignInStatus(None)
        provider, name = entry.get("id"), entry.get("name")
        connections = entry.get("connections")
        if not isinstance(provider, str) or not isinstance(connections, list):
            return SignInStatus(None)
        shown = name if isinstance(name, str) else provider
        if provider.startswith(("http://", "https://")):
            remote.append(shown)
            continue
        methods = {
            _SIGN_IN_TYPES.get(str(connection.get("method")), "api")
            for connection in connections
            if isinstance(connection, dict)
        }
        if methods:
            rows.append((provider, shown, "oauth" if "oauth" in methods else "api"))
    if remote:
        return SignInStatus(None, detail=_serves_configuration(SPEC_2, remote))
    signins.remember_providers(rows)
    if not rows:
        return SignInStatus(True, {"method": "free"})
    oauth = any(kind == "oauth" for _, _, kind in rows)
    return SignInStatus(True, {"method": "subscription"} if oauth else {})


def acp_models_2(
    pairs: Sequence[tuple[str, str]], current: str | None
) -> tuple[tuple[EngineModel, ...], str | None]:
    """opencode 2.5.1's models, as the model option of a new session offers them:
    ``provider/model`` values in its order, grouped by sign-in. The default is
    the trader's most recent of them (:func:`recent_model`), else the
    session's own."""
    options: list[EngineModel] = []
    for value, _name in pairs:
        if not (model_id_ok(value) and _MODEL_LINE.fullmatch(value)):
            continue
        provider = signins.provider_of(value)
        group = signins.name_of(provider) if provider else None
        options.append(EngineModel(value, signins.short(value), group))
        if len(options) >= MAX_MODELS:
            break
    listed = {option.id for option in options}
    default = recent_model(listed) or (current if current in listed else None)
    return tuple(options), default


def retry_failure(update: Mapping[str, Any], model: str | None) -> ModelFailure | None:
    """A model call opencode 2.5.1 will try again, from its ``session_info_update``."""
    meta = update.get("_meta")
    retry = meta.get(RETRY_META) if isinstance(meta, dict) else None
    error = retry.get("error") if isinstance(retry, dict) else None
    if not isinstance(error, dict):
        return None
    words = " ".join(
        part for part in (error.get("type"), error.get("message")) if isinstance(part, str)
    )
    return _model_failure(SPEC_2, words, model)


_RELEASE_URL = "https://github.com/anomalyco/opencode/releases/download/v2.5.1/"

#: The OpenCode OpenAlgo installs for itself where the machine has none: the
#: release whose confinement was checked (MIN_VERSION_2), each archive's sha256
#: as GitHub's release lists it and its program's as read from that archive.
RELEASE = Release(
    version="2.5.1",
    set_up_installs=True,
    # Anomaly Innovations signs opencode's macOS programs with its Developer ID,
    # team 5NZ4Q7NXJ4 (opencode 2.3.2 checked with codesign; 2.5.1 checked by
    # CI's macOS install of this release).
    mac_team_id="5NZ4Q7NXJ4",
    hosts=("github.com", "release-assets.githubusercontent.com", "objects.githubusercontent.com"),
    assets={
        "win32-x64": ReleaseAsset(
            url=_RELEASE_URL + "opencode-windows-x64-baseline.zip",
            sha256="7549fd91f1acc23178238ff41863ebfd9f6d749f970cba26344e85271d4fd4f9",
            size=135_743_753,
            program="opencode.exe",
            program_sha256="24aa113f2b7bee1f96480be8029c0ecdfd3d1752a1473c36df1fdd7d272df3b6",
        ),
        "win32-arm64": ReleaseAsset(
            url=_RELEASE_URL + "opencode-windows-arm64.zip",
            sha256="a541edc0d6fd12d8ce5c3c768edbbeb92810dc0bb7b56e44b7909a2f3b8f759c",
            size=128_420_133,
            program="opencode.exe",
            program_sha256="1ba6747bb9fbaf84e32c01be917f30dbbca9f237357cd9c16b761faad45313e2",
        ),
        "darwin-x64": ReleaseAsset(
            url=_RELEASE_URL + "opencode-darwin-x64-baseline.zip",
            sha256="7229c7d222331360dd647ec8adb158866a53f7ee8918dfecff12e72f1ca4b437",
            size=118_561_343,
            program="opencode",
            program_sha256="fc77aa812d3f5acaffce3a707b8ae0fe545b8bcf011fc608019d9b98fa36e882",
        ),
        "darwin-arm64": ReleaseAsset(
            url=_RELEASE_URL + "opencode-darwin-arm64.zip",
            sha256="f24bb17c7176a9064827b5098d953583aed4df89b01432ae99abfe3e6068e5ca",
            size=118_286_994,
            program="opencode",
            program_sha256="4f257ba99f62159f66a449b3142b094789a65b24cdfc6954aecb4d707dd3bd05",
        ),
        "linux-x64": ReleaseAsset(
            url=_RELEASE_URL + "opencode-linux-x64-baseline.tar.gz",
            sha256="44fb9fb3de611c98ea42a1f5b5fc016952044f69afafd392b86f867b64291def",
            size=134_247_627,
            program="opencode",
            program_sha256="68a16c6e3c1ee6d1872bfdc8d5f42aeedfed863cfff3fc4a69e895678d9e025b",
        ),
        "linux-arm64": ReleaseAsset(
            url=_RELEASE_URL + "opencode-linux-arm64.tar.gz",
            sha256="6afc1b953127381518082622e338aec53d4f11f4840d99c3123e3b8845f23372",
            size=132_082_464,
            program="opencode",
            program_sha256="4b96d3cd2390ee0479eb9214510a3885b144f7d61f25cbfe913afa12bb58efd3",
        ),
        "linux-x64-musl": ReleaseAsset(
            url=_RELEASE_URL + "opencode-linux-x64-baseline-musl.tar.gz",
            sha256="f63eb18f629813fa5a79585c054964bbb85d28423a70ca2602d1949b43c16ed2",
            size=133_692_939,
            program="opencode",
            program_sha256="4e77633e05b47a658ed288f84cdbc3d7ee42e6fd5a4069321d00837802be6f9b",
        ),
        "linux-arm64-musl": ReleaseAsset(
            url=_RELEASE_URL + "opencode-linux-arm64-musl.tar.gz",
            sha256="befa94dd732dbb13cfc10c01bb5c84cba25885ee82b4fa8edf656d6958ff96d7",
            size=130_989_675,
            program="opencode",
            program_sha256="750ab6d1e3b4dd9f1abe2bcd821fd45c972df17330779ec533cb04d9cbbd082f",
        ),
    },
)


def _for_version(version: str | None) -> EngineSpec:
    triple = version_triple(version)
    return SPEC_2 if triple is not None and triple[0] >= 2 else SPEC


TYPED = TypedModels(
    saved_id=typed_saved_id, model_of=typed_model, runs=runs_typed, label=typed_label
)

SPEC = EngineSpec(
    kind="opencode",
    title=TITLE,
    protocol="acp",
    cli_names=("opencode",),
    known_folders={
        "posix": ("~/.opencode/bin", "~/.local/bin"),
        "win32": ("%APPDATA%/npm",),
    },
    # `opencode --version` prints "1.19.0".
    version_pattern=re.compile(
        r"^\s*(?:opencode\s+)?v?(?P<version>\d+\.\d+\.\d+[0-9A-Za-z.+-]*)\s*$", re.M
    ),
    # The release whose confinement was checked against the real program.
    min_version="1.19.0",
    install=Install(
        steps={"posix": npm("@opencode/cli"), "win32": npm("@opencode/cli")},
        docs_url="https://opencode.ai/docs/",
        update_args=("upgrade",),
        native=script("https://opencode.ai/install"),
    ),
    sign_in=SignIn(
        kind="terminal",
        terminal_args=("auth", "login"),
        account_label=TITLE,
        logout_args=("auth", "logout"),
        per_provider=True,
    ),
    status=StatusCheck(
        args=("auth", "list"),
        parse=parse_providers,
        gates_turns=True,
        refuse=managed_configuration,
    ),
    project_markers=("AGENTS.md", "opencode.json", "opencode.jsonc", ".opencode"),
    user_config_dirs=(".opencode",),
    env_switches={
        "*": {
            "OPENCODE_DISABLE_AUTOUPDATE": "1",
            "OPENCODE_DISABLE_LSP_DOWNLOAD": "1",
            "OPENCODE_PURE": "1",
        },
        "turn": {
            "OPENCODE_DISABLE_PROJECT_CONFIG": "1",
            "OPENCODE_DISABLE_CLAUDE_CODE_PROMPT": "1",
            "OPENCODE_CONFIG_CONTENT": CONFIG_CONTENT,
        },
    },
    launch=AcpLaunch(
        args=("acp", "--print-logs", "--log-level", "ERROR"),
        turn_env=turn_env,
        model_option="model",
        option_value=option_value,
        own_calls_end_first=True,
        refusal=refusal_tools,
        error_sentence=error_sentence,
        session_gone=session_gone,
        stderr_failure=stderr_failure,
        failure_of=failure_of,
        outcome=signins.record,
    ),
    row_name=typed_row_name,
    hooks={"stderr_logged": logged_stderr},
    sign_ins=signins.snapshot,
    bridge_mount="acp_stdio",
    keys=KEYS,
    confinement=Confinement(
        lever=(
            "OPENCODE_PERMISSION denies every permission by name and by *, and allows only "
            "<bridge>_*; project configuration off; no file system or terminal on offer"
        ),
        confinable=True,
        tool_prefix="{server}_",
    ),
    models=ModelList(
        live_args=("models",),
        parse=parse_models,
        default_named=True,
        default_unlisted=recent_model,
        refresh=CATALOG_REFRESH,
        typed=TYPED,
    ),
    # opencode 1.19.0 calls an MCP tool with resetTimeoutOnProgress and no total
    # limit, and the bridge reports progress while a call waits for the trader.
    mcp_call_timeout=math.inf,
    memory_cap_mb=MEMORY_CAP_MB,
    private_home=True,
    # opencode 1.19.0 keeps the sessions a later turn resumes in OPENCODE_DB.
    private_home_kept=True,
    # opencode 1.19.0 loads an active console account's organisation
    # configuration from this database, and machine-wide configuration from
    # this folder in place of the system's (config/managed.ts).
    private_paths={
        "OPENCODE_DB": "opencode.db",
        "OPENCODE_TEST_MANAGED_CONFIG_DIR": "managed",
    },
    # opencode 2.5.1 makes <XDG_CACHE_HOME>/opencode/bin even for --version.
    version_keeps_out=("XDG_DATA_HOME", "XDG_CACHE_HOME", "XDG_STATE_HOME", "OPENCODE_DB"),
    by_version=_for_version,
    release=RELEASE,
)

# opencode 2.5.1 keeps its sign-ins, sessions and automations in one database
# in its data folder. Every child runs on the trader's own data folder and
# database, so it offers each plan and provider the trader's own `opencode auth
# login` signed in to, with a home and a configuration, cache and state folder
# of OpenAlgo's own, so the trader's own configuration files, plugins and
# agents never load. Its sign-in listing keeps `--standalone`: without it,
# opencode 2.5.1 starts the trader's background service.
#
# Known open risk: an OpenCode Console sign-in brings that workspace's
# configuration document, which loads before this one and no setting of a
# child's turns off. Its instructions reach every turn's prompt; its remote MCP
# servers start only where the workspace's own policy allows them by name, and
# their tools are never offered (``permissions_2``).
#
# Known open risk: every server opencode 2.5.1 starts, an acp child's own
# included, runs the automation scheduler on that database while no other live
# server holds its lease, which the trader's own service holds while it runs.
# A child that takes the lease postpones each automation then due by 60
# minutes ("automations": false); opencode 2.3.2 does the same. Upstream:
# https://github.com/anomalyco/opencode/issues/71484
#
# Known open risk: a background service that starts on that database takes up
# every busy session, and any with work waiting, with that service's own tools,
# so a service the trader starts while a turn's prompt runs can continue it.
SPEC_2 = replace(
    SPEC,
    min_version=MIN_VERSION_2,
    sign_in=replace(SPEC.sign_in, missing=missing_sign_in),
    status=StatusCheck(
        args=("auth", "list", "--standalone", "--format", "json"),
        parse=parse_integrations,
        gates_turns=True,
        refuse=managed_configuration_2,
        background_only=True,
        timeout_s=STATUS_TIMEOUT_2_S,
    ),
    env_switches={
        "*": {
            "OPENCODE_DISABLE_AUTOUPDATE": "1",
            "OPENCODE_DISABLE_PROJECT_CONFIG": "1",
            "OPENCODE_DISABLE_CLAUDE_CODE": "1",
            "OPENCODE_DISABLE_CLAUDE_CODE_PROMPT": "1",
            "OPENCODE_DISABLE_CLAUDE_CODE_SKILLS": "1",
        },
        "turn": {"OPENCODE_CONFIG_CONTENT": launch_config_2(None)},
    },
    launch=replace(
        SPEC.launch,
        args=("acp",),
        turn_env=turn_env_2,
        stderr_failure=None,
        info_failure=retry_failure,
        error_sentence=error_sentence_2,
        fresh_session_error=fresh_session_error_2,
        fresh_session_error_after_tools=results_filled_error_2,
        denied=unoffered_refused_2,
        # opencode 2.5.1 marks a session busy (time_suspended) while a prompt
        # runs in it, and a background service started on that database takes
        # up every busy session, and any with work waiting (wake_on_restart),
        # with that service's own tools.
        settles_sessions=True,
    ),
    confinement=replace(
        SPEC.confinement,
        lever=(
            "OPENCODE_CONFIG_CONTENT denies every action on every resource and allows only "
            "<bridge>_*, globally and for the build agent; project configuration, automations "
            "and Claude Code's files off; no file system or terminal on offer"
        ),
    ),
    models=ModelList(
        live_args=("acp",),
        acp_models=acp_models_2,
        signs_in=True,
        default_named=True,
        default_unlisted=recent_model,
        refresh=CATALOG_REFRESH_2,
        typed=TYPED,
    ),
    private_paths={
        "OPENCODE_CONFIG_DIR": "config",
        "XDG_CACHE_HOME": "cache",
        "XDG_STATE_HOME": "state",
    },
    version_keeps_out=("XDG_DATA_HOME", "OPENCODE_DB"),
)
