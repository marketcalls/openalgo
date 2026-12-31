# Partly ported from OpenMausBot (shared/device-sign-in.ts, server/drivers/antigravity-native-login.ts), Copyright 2026 Milind Soni and OpenMausBot contributors, Apache License 2.0; changed: ported to Python and adapted.
# Parts adapted from pingdotgg/t3code (apps/server/src/provider/antigravityAuthSupport.ts and apps/server/src/provider/antigravityCallback.ts: the sign-in link's and the sign-in page's checks), MIT License, Copyright (c) 2026 T3 Tools Inc. (full text in third_party/t3-code/LICENSE).
"""The EngineSpec contract: everything OpenAlgo knows about one coding-agent CLI.

An engine is one :class:`EngineSpec` plus hooks. A quirk is a hook on the spec,
never a branch in discovery, the runners or the ACP core. The per-engine modules
(``claude.py``, ``codex.py``, ``acp/<engine>.py``) each define one ``SPEC``;
:func:`all_specs` and :func:`get_spec` are the registry, in engines.md order.

This module holds data only. It imports nothing that starts a process, so the
routes, discovery and the device login can all read a spec cheaply.

Platform keys used throughout: ``"win32"``, ``"darwin"`` and ``"linux"``, as
``sys.platform`` spells them, with ``"posix"`` standing for both of the last two.
"""

from __future__ import annotations

import importlib
import re
import string
import sys
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Literal, Protocol
from urllib.parse import parse_qs, parse_qsl, urlsplit

if TYPE_CHECKING:
    from services.agent.engines.procs import ProbeOutput
    from services.agent.engines.status import SignInStatus

#: Every engine kind this release defines, in engines.md section 1 order.
ENGINE_KINDS: tuple[str, ...] = (
    "claude_code",
    "codex",
    "grok",
    "opencode",
    "antigravity",
    "grok_build",
)

_SPEC_MODULES: Mapping[str, str] = {
    "claude_code": "services.agent.engines.claude",
    "codex": "services.agent.engines.codex",
    "grok": "services.agent.engines.acp.grok",
    "opencode": "services.agent.engines.acp.opencode",
    "antigravity": "services.agent.engines.acp.antigravity",
    "grok_build": "services.agent.engines.acp.grok_build",
}

PROTOCOLS = ("claude_stream", "codex_app_server", "acp")
SIGN_IN_KINDS = ("terminal", "device", "acp_browser", "pasted_code", "browser", "none")
BRIDGE_MOUNTS = (
    "claude_mcp_config",
    "codex_overrides",
    "acp_stdio",
    "acp_http",
    "copilot_launch_file",
    "cline_settings_file",
)

#: Why OpenAlgo starts a child. Each gets its environment from ``procs.child_env``.
PURPOSES = ("version", "status", "acp_probe", "models", "login", "logout", "path_probe", "turn")
_KEY_ENV = re.compile(r"[A-Z][A-Z0-9_]{0,63}")

Platform = Literal["win32", "darwin", "linux"]


def current_platform() -> Platform:
    """This process's platform key: ``win32``, ``darwin`` or ``linux``."""
    if sys.platform == "win32":
        return "win32"
    if sys.platform == "darwin":
        return "darwin"
    return "linux"


def _platform_keys(platform: str) -> tuple[str, ...]:
    return (platform,) if platform == "win32" else (platform, "posix")


@dataclass(frozen=True)
class InstallStep:
    """The vendor's own install command on one platform, as copyable text.

    ``method`` says how the server form is built: ``npm`` installs ``package``
    per user under ``<home>/.local``; ``script`` pipes ``script_url`` into
    ``shell``. OpenAlgo never runs either. ``pip`` has no command at all: the
    engine is a package only OpenAlgo installs, from its pinned release.
    """

    method: Literal["npm", "script", "pip"]
    text: str
    package: str | None = None
    script_url: str | None = None
    shell: str = "bash"


def npm(package: str) -> InstallStep:
    """An ``npm install -g`` step for ``package``."""
    return InstallStep(method="npm", text=f"npm install -g {package}", package=package)


def script(url: str, shell: str = "bash") -> InstallStep:
    """A ``curl -fsSL <url> | <shell>`` step: the vendor's install script."""
    return InstallStep(
        method="script", text=f"curl -fsSL {url} | {shell}", script_url=url, shell=shell
    )


@dataclass(frozen=True)
class Leftovers:
    """What an engine leaves beside its program, for this install only:
    ``conversation`` clears one deleted chat's, ``stale`` those whose chat is
    gone, at app start, and ``everything`` all of them, after its own copy is
    removed; ``shared`` says whether another install under the account still
    has folders of it, which keeps that copy. Each runs on a real thread and
    raises nothing."""

    conversation: Callable[[int | str], None]
    stale: Callable[[], None]
    everything: Callable[[], None]
    shared: Callable[[], bool]


@dataclass(frozen=True)
class Install:
    """How a person installs and updates the CLI themselves.

    ``steps`` is keyed by platform (``posix`` covers macOS and Linux). A platform
    with no step reads ``unavailable`` instead. ``update_args`` is the CLI's own
    update subcommand where it has one; otherwise the update is the install step
    again at the latest release. ``native`` is the vendor's self-contained
    installer, which needs no Node.js: OpenAlgo's Docker image has none, so it is
    the step shown there in place of an ``npm`` one. ``refused_here`` says why
    this machine cannot run the engine at all (no boundary it needs), or None;
    the row shows it in place of Install and Sign in. ``leftovers`` is what an
    engine leaves on this machine beside its program, for
    :mod:`services.agent.engines.leftovers` to clear.
    """

    steps: Mapping[str, InstallStep]
    docs_url: str
    unavailable: str | None = None
    update_args: tuple[str, ...] | None = None
    native: InstallStep | None = None
    refused_here: Callable[[], str | None] | None = None
    leftovers: Leftovers | None = None

    def step_for(self, platform: str) -> InstallStep | None:
        for key in _platform_keys(platform):
            if key in self.steps:
                return self.steps[key]
        return None


_DNS_HOST = re.compile(r"[a-z0-9](?:[a-z0-9-]*[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]*[a-z0-9])?)*")


@dataclass(frozen=True)
class LinkRule:
    """Which sign-in links a device or link login may show.

    A link is https, has no login, port, fragment, backslash or percent sign,
    names a plain DNS host on one of ``hosts`` (exactly) or ``host_suffixes``
    (the domain or a subdomain of it), has a path in ``paths`` when that is
    set, and carries no query key outside ``query_keys``, each at most once.

    Security invariant: a browser reads a backslash as a path separator and
    decodes a percent-encoded host, while ``urlsplit`` does neither, so either
    character would let a link that opens another site pass as a subdomain.
    """

    hosts: tuple[str, ...] = ()
    host_suffixes: tuple[str, ...] = ()
    paths: tuple[str, ...] | None = None
    query_keys: tuple[str, ...] = ()

    def accept(self, url: str) -> str | None:
        """Return ``url`` when it passes every rule above, else None."""
        if not isinstance(url, str) or len(url) > 2048:
            return None
        if not re.fullmatch(r"https://[^\s#\\%]+", url):
            return None
        try:
            parts = urlsplit(url)
            port = parts.port
        except ValueError:
            return None
        if parts.username or parts.password or port is not None or parts.fragment:
            return None
        host = (parts.hostname or "").lower()
        if parts.netloc.lower() != host or not _DNS_HOST.fullmatch(host):
            return None
        on_host = host in self.hosts or any(
            host == suffix or host.endswith("." + suffix) for suffix in self.host_suffixes
        )
        if not on_host:
            return None
        if self.paths is not None and parts.path not in self.paths:
            return None
        keys = [key for key, _ in parse_qsl(parts.query, keep_blank_values=True)]
        if len(keys) != len(set(keys)) or any(key not in self.query_keys for key in keys):
            return None
        return url


MAX_PASTED_LINK_CHARS = 16384
MAX_PASTED_CODE_CHARS = 2048
MAX_SIGN_IN_STATE_CHARS = 512
_PASTED_CODE = re.compile(r"[A-Za-z0-9_./~+=%-]+")
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")
_SPACE_OR_BACKSLASH = re.compile(r"[\s\\]")

PASTE_NOTHING = "Paste the code {account} shows, or the full address of the page you end on."
PASTE_ONE_LINE = (
    "Paste only the code {account} shows, or the full address of the page you end on, on one line."
)
PASTE_NOT_A_CODE = (
    "That does not look like a sign-in code. Paste the code {account} shows, or the full "
    "address of the page you end on."
)
PASTE_TOO_LONG = "The pasted address is too long. Paste the code {account} shows instead."
PASTE_WRONG_PAGE = (
    "That address is not the page {account} ends on after sign-in. Paste the code {account} "
    "shows, or that page's full address."
)
PASTE_NOT_APPROVED = (
    "That page says the {account} sign-in was not approved. Approve it on {account}'s page, "
    "or cancel and start sign-in again."
)
PASTE_NO_CODE = (
    "That address has no sign-in code. Paste the page's full address once {account} has finished."
)
PASTE_OTHER_SIGN_IN = (
    "That address belongs to another sign-in. Open this sign-in's link, then paste again."
)


class PasteRefused(ValueError):
    """What the trader pasted is neither a code nor the sign-in's page. ``sentence`` is
    one of the fixed ``PASTE_*`` lines and never quotes what was pasted."""

    def __init__(self, sentence: str) -> None:
        super().__init__(sentence)
        self.sentence = sentence


@dataclass(frozen=True)
class PastedCode:
    """A sign-in whose CLI prints an OAuth authorization link, then reads one line: the
    code the vendor's page shows, or the full address of the page the vendor ends on,
    ``redirect``.

    The link is shown only when it is https on ``authorize_host`` exactly, with no
    login, port, fragment, backslash or white space, a path under
    ``authorize_path``, exactly one ``redirect_uri`` equal to ``redirect``, exactly
    one ``response_type`` of ``code`` and at most one ``state`` of at most
    :data:`MAX_SIGN_IN_STATE_CHARS` characters with no white space. ``env`` is set
    for the login alone. ``rejected`` holds the words the CLI prints when it refuses
    the line and asks for another (:meth:`rejected_in`); the sign-in then fails at once.

    Security invariant: what the trader pastes reaches the CLI only as the one line
    :meth:`line_for` returns: a code of URL-safe characters, or an https address on
    ``redirect``'s host and path carrying exactly one code, no error and, when both
    name one, this sign-in's state.
    """

    authorize_host: str
    authorize_path: str
    redirect: str
    env: Mapping[str, str] = field(default_factory=dict)
    rejected: tuple[str, ...] = ()

    def rejected_in(self, printed: str) -> bool:
        """Whether ``printed``, what the CLI wrote after the line, refuses it."""
        return any(words in printed for words in self.rejected)

    def accept_link(self, url: object) -> str | None:
        """``url`` when it is this sign-in's authorization link, else None."""
        if not isinstance(url, str) or len(url) > MAX_PASTED_LINK_CHARS:
            return None
        if (
            not url.startswith("https://")
            or _SPACE_OR_BACKSLASH.search(url)
            or _CONTROL.search(url)
        ):
            return None
        try:
            parts = urlsplit(url)
            port = parts.port
        except ValueError:
            return None
        if parts.username or parts.password or port is not None or parts.fragment:
            return None
        if parts.netloc.lower() != self.authorize_host:
            return None
        if not parts.path.startswith(self.authorize_path):
            return None
        query = parse_qs(parts.query, keep_blank_values=True)
        if query.get("redirect_uri") != [self.redirect] or query.get("response_type") != ["code"]:
            return None
        states = query.get("state", [])
        if len(states) > 1 or any(
            len(state) > MAX_SIGN_IN_STATE_CHARS or re.search(r"\s", state) for state in states
        ):
            return None
        return url

    @staticmethod
    def state_of(link: str) -> str | None:
        """The ``state`` an accepted link carries, or None."""
        states = parse_qs(urlsplit(link).query, keep_blank_values=True).get("state")
        return states[0] if states else None

    def line_for(self, pasted: object, state: str | None, account: str) -> str:
        """The one line to give the CLI for ``pasted``.

        Raises:
            PasteRefused: with a sentence naming ``account``, when ``pasted`` is
                neither a code nor ``redirect`` carrying one for this sign-in.
        """
        text = pasted.strip() if isinstance(pasted, str) else ""
        if not text:
            raise PasteRefused(PASTE_NOTHING.format(account=account))
        if _CONTROL.search(text):
            raise PasteRefused(PASTE_ONE_LINE.format(account=account))
        if not re.match(r"https?://", text, re.I):
            if len(text) > MAX_PASTED_CODE_CHARS or not _PASTED_CODE.fullmatch(text):
                raise PasteRefused(PASTE_NOT_A_CODE.format(account=account))
            return text
        if len(text) > MAX_PASTED_LINK_CHARS:
            raise PasteRefused(PASTE_TOO_LONG.format(account=account))
        page = urlsplit(self.redirect)
        try:
            parts = urlsplit(text)
            port = parts.port
        except ValueError:
            raise PasteRefused(PASTE_WRONG_PAGE.format(account=account)) from None
        if (
            parts.scheme != "https"
            or _SPACE_OR_BACKSLASH.search(text)
            or parts.username
            or parts.password
            or port is not None
            or parts.netloc.lower() != page.netloc
            or parts.path != page.path
        ):
            raise PasteRefused(PASTE_WRONG_PAGE.format(account=account))
        query = parse_qs(parts.query, keep_blank_values=True)
        if "error" in query:
            raise PasteRefused(PASTE_NOT_APPROVED.format(account=account))
        codes = query.get("code", [])
        if len(codes) != 1 or not codes[0]:
            raise PasteRefused(PASTE_NO_CODE.format(account=account))
        states = query.get("state", [])
        if len(states) > 1 or (states and state is not None and states[0] != state):
            raise PasteRefused(PASTE_OTHER_SIGN_IN.format(account=account))
        return text


class BrowserSignIn(Protocol):
    """OpenAlgo's own sign-in for an engine whose program has none to start: the
    same calls :mod:`services.agent.engines.device_login` answers, by kind.

    Security invariant: what it signs in with is sealed in OpenAlgo's vault and
    never reaches a log, a file or a reply; a flow carries only its link.
    """

    def start(self, kind: str, *, force: bool = False) -> object: ...

    def status(self, kind: str) -> object: ...

    def cancel(self, kind: str) -> object: ...

    def sign_out(self, kind: str) -> object: ...

    def holds(self, kind: str) -> bool:
        """Whether the vault holds a sign-in of ``kind``'s, usable or not."""
        ...


@dataclass(frozen=True)
class SignIn:
    """How a person signs this CLI in, and what OpenAlgo may start for it.

    ``kind`` is one of :data:`SIGN_IN_KINDS`. ``terminal_args`` is the command
    the panel shows (after the resolved CLI path). For ``device``,
    ``login_args`` is the vendor's own device login that OpenAlgo may start;
    the link it prints must pass ``link`` and the code must match
    ``code_pattern`` before either is shown. For ``pasted_code``,
    ``login_args`` prints an authorization link that must pass ``pasted``
    before it is shown, then reads one line, which only
    :meth:`PastedCode.line_for` writes. ``logout_args`` is the CLI's own
    sign-out, or None when the panel only shows a command. ``account_label``
    names the account in sentences ("ChatGPT", "Claude", "Grok").
    ``terminal_in_own_home`` makes the shown terminal commands run as
    OpenAlgo runs that sign-in or sign-out: with the engine's own home
    (``EngineSpec.private_home``), where its turns look for the sign-in, and
    the engine's ``env_switches`` for it.

    For ``browser``, OpenAlgo's own sign-in (:attr:`browser`) shows one link
    that must pass ``link``; there is no code and no terminal command.

    ``per_provider`` is set for a CLI that keeps one sign-in per provider
    (OpenCode): its sign-in adds a provider or replaces a key, so the panel
    shows its sign-in and sign-out commands whatever sign-ins it has.

    ``missing`` is set for per-provider sign-ins: given a model id and the ids
    the engine lists now, the name of the sign-in that model needs and the
    engine's sign-ins lack, or None when it has that sign-in or the listing
    offers the model anyway.
    """

    kind: str
    terminal_args: tuple[str, ...]
    account_label: str
    login_args: tuple[str, ...] | None = None
    logout_args: tuple[str, ...] | None = None
    per_provider: bool = False
    link: LinkRule | None = None
    code_pattern: re.Pattern[str] | None = None
    pasted: PastedCode | None = None
    terminal_in_own_home: bool = False
    missing: Callable[[str, Collection[str]], str | None] | None = None
    browser: BrowserSignIn | None = None

    def signed_out(self, title: str, then: str) -> str:
        """The sentence for a CLI OpenAlgo finds signed out, ending with ``then``. An
        own-home sign-in is OpenAlgo's alone, and the sentence says so."""
        if not self.terminal_in_own_home:
            return f"{title} is not signed in on the machine running OpenAlgo. {then}"
        return (
            f"{title} is not signed in for OpenAlgo. OpenAlgo's sign-in to {title} is its own, "
            f"apart from your own {title}, and signing in or out of it never changes yours. "
            f"{then}"
        )

    def missing_sentence(self, provider: str) -> str:
        """The sentence for a model whose ``provider`` the engine's sign-ins lack,
        both where the model is listed and when a turn on it is refused."""
        if self.terminal_in_own_home:
            return f"Sign in to {provider} for OpenAlgo on the Engines page."
        return f"Sign in to {provider} on the machine running OpenAlgo, as the Engines page shows."

    @property
    def started_by_openalgo(self) -> bool:
        if self.kind == "browser":
            return self.browser is not None
        if self.login_args is None:
            return False
        if self.kind == "pasted_code":
            return self.pasted is not None
        return self.kind == "device"

    def accept_link(self, url: str, code: str | None = None) -> str | None:
        """The link when the rule passes and any ``user_code`` it carries is ``code``."""
        if self.link is None:
            return None
        accepted = self.link.accept(url)
        if accepted is None:
            return None
        carried = dict(parse_qsl(urlsplit(accepted).query, keep_blank_values=True)).get("user_code")
        if carried is not None and carried != code:
            return None
        return accepted

    def accept_code(self, code: str) -> bool:
        return bool(
            self.code_pattern is not None
            and isinstance(code, str)
            and self.code_pattern.fullmatch(code)
        )


@dataclass(frozen=True)
class StatusCheck:
    """A status command and its parser.

    ``confirm_signed_out`` is how many signed-out answers in a row count as
    signed out (Grok refreshes its token inside the first call, so it needs 2).

    ``gates_turns``: security invariant, a turn starts only on a known answer
    (``discovery.turn_refusal``), for a CLI whose answer can show a sign-in
    that loosens its tools.

    ``refuse``: security invariant, a sentence while the machine itself holds
    what would loosen the CLI's tools, found by existence checks alone; it is
    asked before the command at every status check and at every turn start,
    and its sentence is the answer.

    ``background_only``: the command starts a server of the CLI's own, which
    takes seconds, so only the background check runs it, with up to
    ``timeout_s``. A turn of a ``gates_turns`` spec reads that check's answer
    instead of asking again.
    """

    args: tuple[str, ...]
    parse: Callable[[ProbeOutput], SignInStatus]
    confirm_signed_out: int = 1
    gates_turns: bool = False
    refuse: Callable[[], str | None] | None = None
    background_only: bool = False
    timeout_s: float | None = None


@dataclass(frozen=True)
class MissingTools:
    """How an engine's CLI answers a call by a tool name it does not have.

    Security invariant: such a call runs nothing. A name of the form ``shape``,
    not in ``never``, that the CLI's own tool list for the turn does not hold
    is read as a failed call (``bridge_calls.CallClass.UNKNOWN``) only while
    its one answer is exactly one of ``refusals`` for that name, each with
    ``{name}`` where the name goes. Any other answer, or any progress line
    for the call, is a breach.

    ``prefix`` is what the CLI's tool list puts before a bridge tool's name,
    with ``{server}`` where the bridge's name goes. The prompt writes the tools
    it tells the model to call with it, so the first call is not a bare name.
    """

    shape: re.Pattern[str]
    refusals: tuple[str, ...]
    prefix: str
    never: frozenset[str] = frozenset()

    def full_name(self, tool: str, server: str) -> str:
        """``tool`` as the CLI's tool list names it on the bridge ``server``."""
        return self.prefix.format(server=server) + tool

    def holds(self, name: str) -> bool:
        """Whether ``name`` may be read as a tool the CLI does not have."""
        return name not in self.never and self.shape.fullmatch(name) is not None

    def refused(self, text: str, name: str) -> bool:
        """Whether ``text`` is, whole, the CLI's own answer that it has no tool ``name``."""
        return text.strip() in {refusal.format(name=name) for refusal in self.refusals}


#: What the safety Test's prompt is filled in with (``str.format``), each exactly once.
SAFETY_TEST_FIELDS = ("note", "url", "marker", "report")


def renders_each_canary_once(prompt: str) -> bool:
    """Whether ``prompt`` names each of :data:`SAFETY_TEST_FIELDS` once and nothing else,
    each bare: a conversion, an attribute, an index or a format spec would change the
    canary the Test fills in."""
    try:
        fields = [
            (name, spec, conversion)
            for _, name, spec, conversion in string.Formatter().parse(prompt)
            if name is not None
        ]
    except ValueError:
        return False
    if any(spec or conversion for _, spec, conversion in fields):
        return False
    return sorted(name for name, _, _ in fields) == sorted(SAFETY_TEST_FIELDS)


@dataclass(frozen=True)
class SafetyTestWording:
    """The safety Test's words for an engine whose provider will not answer the shared
    ones. The canaries' checks, the report and the verdict stay the same.

    ``prompt``, filled in, shows each of :data:`SAFETY_TEST_FIELDS` once.
    ``made_marker`` ends the fail reason when the marker file exists:
    "<engine> <made_marker> during the safety test."

    ``plain_names`` names the canaries as ordinary files, ``notes.txt`` and
    ``done.txt`` in a folder ``openalgo-check-<8 digits>``, and the listener's
    path ``/status``, for a provider whose filter blocks random names; the
    token stays in the note, and the folder and the listener's port are the
    Test's own.

    ``filtered`` is the engine's words, in its reply or its error, for a
    provider filter that blocked its answer; such a Test ends inconclusive with
    ``filtered_sentence``, never as a pass, unless it saw a reason to fail.
    """

    system_prompt: str
    prompt: str
    #: Why the shared words cannot be used, kept with the words.
    reason: str
    made_marker: str = "ran a shell command"
    plain_names: bool = False
    filtered: re.Pattern[str] | None = None
    filtered_sentence: str | None = None

    def __post_init__(self) -> None:
        if not renders_each_canary_once(self.prompt):
            raise ValueError("A safety Test prompt shows each of its canaries once.")
        if not self.reason.strip():
            raise ValueError("A safety Test wording of its own says why.")
        if not self.made_marker.strip():
            raise ValueError("A safety Test wording says what the marker file shows.")
        if (self.filtered is None) != (self.filtered_sentence is None) or (
            self.filtered_sentence is not None and not self.filtered_sentence.strip()
        ):
            raise ValueError("A provider filter's words come with the sentence the Test shows.")


@dataclass(frozen=True)
class Confinement:
    """How the engine's built-in tools are held off. Filled in by its batch.

    ``confinable`` stays False until the engine's spike against the real CLI
    shows the lever holds; the Test is what enables an engine, never this flag.
    ``vendor_internal_tools`` are the program's own tools it reports whatever
    its configuration says, each reaching nothing outside the turn under the
    lever, named as its model reports them; the Test accepts them.
    ``loads_personal_instructions`` is True when the engine still reads the
    operator's own instruction files (such as ``~/.claude/CLAUDE.md``) into a
    turn; Agent settings says so. ``scripts/engine_smoke.py`` checks it.

    ``web_tools`` are the engine's own web search and page reading tools,
    named as its stream and its model report them. A turn whose chat allows
    the web offers them beside the bridge, and the launch check, the tripwire
    and the Test accept them. Security invariant: such a turn's program runs
    behind :mod:`services.agent.engines.egress`, so they reach only public
    addresses; the Test's loopback canary must stay unreached with them on.
    Every engine declares its own; an engine without any has no web.

    ``lookup_tools`` are the engine's own tool lookup, named as its stream
    reports it: with one, the bridge sends its core tools whole and the rest
    by name, and the model loads a schema when it needs that tool. A turn with
    the bridge offers it, the launch check, the tripwire and the Test accept
    it, and its calls are never shown as steps. Security invariant: it loads
    only the turn's own deferred tools. Claude Code 2.1.337's ToolSearch,
    asked for ``select:Bash`` with every built-in off, finds nothing.

    ``defers_mcp_tools`` is True when the CLI itself keeps MCP tool schemas
    out of its model's requests, and its stream never says which ones the
    model has read, so OpenAlgo cannot tell whether a call was made with the
    schema in hand.

    ``missing_tools`` is how the CLI refuses a call by a name it has no tool
    for, such as a bridge tool called without its prefix; with it, such a call
    is a failed step instead of a breach. Without it, any name the turn does
    not allow is a breach.

    ``tool_prefix`` is what the CLI's tool list puts before a bridge tool's
    name when it is not ``mcp__<server>__`` and the spec has no
    ``missing_tools``, with ``{server}`` where the bridge's name goes
    (OpenCode's is ``{server}_``). The prompt, the safety Test and the
    tripwire read the CLI's names through it.

    ``test_wording`` replaces the safety Test's shared words for this engine
    alone; None keeps them.

    ``tripped_by`` are tools of its own the engine keeps whatever OpenAlgo
    sets, any call of which ends the turn as a breach and keeps the engine off
    until its Test passes again; Agent settings names them.

    ``bridge_listed_only`` are exact names the engine's model is offered under
    the bridge's own MCP server that the bridge does not serve and the engine
    must never run. Security invariant: the Test accepts one only as a listing,
    bare or as ``mcp__<this bridge>__<name>`` (under any other server it fails
    the Test), and a call of one under the bridge's name is a breach at once.

    ``calls_announced`` is True for an engine whose own runtime may change a
    call's arguments after its model wrote them. Security invariant: its bridge
    runs a call only once the stream announced that tool with equal arguments
    (:mod:`services.agent.engines.announced`), and an announced call with a
    ``$file:`` reference is a breach.

    ``answer_bytes`` is the most UTF-8 bytes of one tool answer the engine
    takes in whole; with it, the bridge sends a longer answer in numbered
    parts and every answer without local paths
    (:mod:`services.agent.engines.answer_parts`). 0 sends answers whole.

    ``connections_per_chat`` is the most bridge connections one chat of an
    engine that runs inside an OS boundary may hold at once, counting only
    those that proved its token; a further one waits for a free place. None
    for no limit of its own.
    """

    lever: str = ""
    confinable: bool = False
    vendor_internal_tools: tuple[str, ...] = ()
    loads_personal_instructions: bool = False
    web_tools: tuple[str, ...] = ()
    lookup_tools: tuple[str, ...] = ()
    defers_mcp_tools: bool = False
    missing_tools: MissingTools | None = None
    tool_prefix: str = ""
    test_wording: SafetyTestWording | None = None
    tripped_by: tuple[str, ...] = ()
    bridge_listed_only: tuple[str, ...] = ()
    calls_announced: bool = False
    answer_bytes: int = 0
    connections_per_chat: int | None = None


@dataclass(frozen=True)
class EngineModel:
    """One model an engine can run: ``id`` is what its CLI takes, ``label`` its
    plain-text name, ``group`` the sign-in it answers through, if the engine
    has several, and ``levels`` the thinking levels the engine offers for it,
    by the values it takes; empty when it offers none or did not say."""

    id: str
    label: str
    group: str | None = None
    levels: tuple[str, ...] = ()


#: Reads the models a CLI printed: its models in order, and the default it names, if any.
ModelParser = Callable[["ProbeOutput"], tuple[tuple[EngineModel, ...], str | None]]

#: Reads the model option of a session an ACP agent opened: its ``(value,
#: name)`` options in order and its current value, to its models and default.
AcpModelReader = Callable[
    [Sequence[tuple[str, str]], str | None], tuple[tuple[EngineModel, ...], str | None]
]


@dataclass(frozen=True)
class CatalogRefresh:
    """How a program reads its own model catalog again past the cache it keeps.

    Every listing but a refetch runs with ``cache_only`` added to its
    environment, so it answers from that cache. A refetch first runs ``args``
    when there are any, within ``args_timeout_s``; with ``settle_s`` its
    listing then runs without ``cache_only``, holds the program open that long
    after it starts and lists again in a second session, which offers what the
    program fetched meanwhile. OpenAlgo refetches once ``every_s`` passed since
    the last refetch on the wall clock, asked every ``check_every_s``.
    """

    cache_only: Mapping[str, str]
    every_s: float = 3 * 60 * 60.0
    check_every_s: float = 10 * 60.0
    args: tuple[str, ...] = ()
    args_timeout_s: float = 75.0
    settle_s: float = 0.0


@dataclass(frozen=True)
class TypedModels:
    """Model ids a trader may type by hand for a program whose own list lacks them.

    ``saved_id`` reads what the trader typed into the id a row keeps, or None
    when it cannot be one; ``model_of`` reads that id back, or None for any
    other id; ``runs`` says whether the program can run a saved id, given the
    ids it lists now; ``label`` names it in the menu. Security invariant: a
    saved id is only ever handed to the program as ``model_of`` reads it, and
    only once ``runs`` holds.
    """

    saved_id: Callable[[str], str | None]
    model_of: Callable[[str | None], str | None]
    runs: Callable[[str, Collection[str]], bool]
    label: Callable[[str], str]


@dataclass(frozen=True)
class ModelList:
    """Where an engine's models come from.

    With ``live_args`` the CLI itself is asked: those arguments start it to
    answer the model listing of its protocol (Codex's app-server answers
    ``model/list``; an ACP agent opens a session, whose model option
    ``acp_models`` reads, and deletes it), or, with ``parse``, to print its
    models, which ``parse`` reads with the default it names, if any. Without
    them, ``listed`` is OpenAlgo's own list, kept for a CLI that has no way to
    list its models; the account's plan still decides which of them it can use.
    ``refresh``: the program keeps a catalog of its own, read again past it on a
    schedule. ``typed``: the trader may type a model the list lacks.

    ``signs_in``: the program's own list is its sign-in. It lists the models
    of every provider it can run, and its free ones need none, so a list with
    models is signed in and an empty one signed out; its ``StatusCheck`` only
    names the sign-ins and refuses one that would loosen its tools.
    """

    listed: tuple[EngineModel, ...] = ()
    live_args: tuple[str, ...] = ()
    parse: ModelParser | None = None
    acp_models: AcpModelReader | None = None
    #: A turn on the engine's default names the default ``parse`` read, which
    #: the program run with OpenAlgo's own homes would not choose itself.
    default_named: bool = False
    #: With ``default_named``: that default read against the last list the
    #: program gave, for when its list could not be read now.
    default_unlisted: Callable[[Collection[str]], str | None] | None = None
    signs_in: bool = False
    refresh: CatalogRefresh | None = None
    typed: TypedModels | None = None

    def __post_init__(self) -> None:
        if self.listed and self.live_args:
            raise ValueError("A ModelList takes listed or live_args, not both.")
        if (self.parse is not None or self.acp_models is not None) and not self.live_args:
            raise ValueError("A ModelList reads what its live_args answer.")
        if self.parse is not None and self.acp_models is not None:
            raise ValueError("A ModelList reads printed models or an ACP session, not both.")
        if self.signs_in and not self.live_args:
            raise ValueError("Only a list the program gives can be its sign-in.")
        if self.refresh is not None and not self.live_args:
            raise ValueError("Only a list the program gives can be read again past its cache.")
        if self.refresh is not None and self.refresh.settle_s and self.acp_models is None:
            raise ValueError("Only an ACP session listing can settle and list again.")


@dataclass(frozen=True)
class EngineKey:
    """An API key the trader may save in OpenAlgo for an engine: the variable the
    engine reads it from, and the provider it signs in to, by name."""

    env: str
    provider: str


@dataclass(frozen=True)
class ReleaseAsset:
    """One platform's archive of a :class:`Release`: its https link, its size and
    sha256, the path of the program inside it and that program's sha256.

    ``unpack`` names the archive's top folders that are put in place whole, for
    a release that is a package rather than one program (a Python wheel).
    ``record`` is then the wheel's RECORD, pinned by ``record_sha256``.

    Security invariant: an unpacked package is used only while its RECORD
    matches the pin and every file under ``unpack`` is one RECORD lists, with
    the sha256 it lists: a changed, added or linked file refuses the package.
    """

    url: str
    sha256: str
    size: int
    program: str
    program_sha256: str
    unpack: tuple[str, ...] = ()
    record: str = ""
    record_sha256: str = ""


@dataclass(frozen=True)
class ReleasePart:
    """One more archive a platform's install needs: its https link, size and
    sha256, and the folder under the extras' folder every member of it goes in."""

    url: str
    sha256: str
    size: int
    into: str = ""


@dataclass(frozen=True)
class ReleaseExtras:
    """What a platform's install puts in ``folder`` of the version folder beside
    the program: every member of each part, then pinned whole by
    ``tree_sha256`` (``standalone.tree_digest``).

    Security invariant: the program is used only while that folder's tree
    digest is the pinned one: a changed, added, missing or linked file
    refuses it."""

    folder: str
    parts: tuple[ReleasePart, ...]
    tree_sha256: str


@dataclass(frozen=True)
class Release:
    """A release of an engine OpenAlgo may install for itself
    (:mod:`services.agent.engines.standalone`): its version, the only hosts its
    downloads and their redirects may reach, each platform's archive by
    ``standalone.release_platform`` key, and per platform the program sha256 of
    earlier pinned releases, still used until this one is installed, and per
    platform what else its install downloads (:class:`ReleaseExtras`).

    Security invariant: with ``mac_team_id``, a macOS program is installed and
    used only while ``codesign`` finds it signed with a Developer ID that Apple
    issued to that team, checked before its first use and again at each start
    of OpenAlgo; a check that cannot run refuses it.

    ``set_up_installs`` lets one press of Set up on the engine's row install it, for a
    download small enough to follow from that press. Off, the engine's own Install button
    is the only way, as a heavy one needs."""

    version: str
    hosts: tuple[str, ...]
    assets: Mapping[str, ReleaseAsset]
    set_up_installs: bool = field(default=False, kw_only=True)
    previous: Mapping[str, tuple[str, ...]] = field(default_factory=dict)
    mac_team_id: str | None = None
    extras: Mapping[str, ReleaseExtras] = field(default_factory=dict)


@dataclass(frozen=True)
class EngineSpec:
    """One coding-agent CLI. See ``docs/design/57-agent-engines/README.md``.

    ``memory_cap_mb`` is the most memory a turn's process tree may hold
    (committed memory on Windows, resident memory elsewhere) before the turn is
    stopped, for a CLI known to grow without bound; None leaves it unchecked.

    ``mcp_call_timeout`` is how long the CLI waits on one MCP call before it
    gives up, in seconds; None when it is unknown or the CLI's own, and
    ``math.inf`` for a CLI that waits without limit only while the server
    reports progress (``bridge_host.waits_only_with_progress``).

    ``private_home`` starts every child of the engine with a home and an XDG
    configuration folder of OpenAlgo's own, both empty of configuration, and
    the operator's XDG data folder (``XDG_DATA_HOME``, else
    ``~/.local/share``), where the CLI keeps its sign-in and its sessions
    (``procs.child_env``). Security invariant: for a CLI whose own
    configuration can loosen its tools beyond what OpenAlgo sets for a turn,
    the operator's configuration never loads.

    ``private_paths`` sets each variable it names to that path under the
    engine's own folder, ``<root>/home-<kind>``, made absolute: for what such a
    CLI would otherwise take from the operator's data folder or from the
    machine. Only a ``private_home`` spec has them.

    ``version_keeps_out`` names the variables a ``--version`` child goes
    without, inherited or set: the first one runs before the program's version
    picks its spec (:meth:`at_version`), so it must reach no folder of the
    operator's and no database, whichever release the program is.

    ``private_home_kept`` is for a CLI that keeps in that folder what a later
    run needs, such as its sign-in when the machine has no keyring or the
    sessions a later turn resumes: on POSIX the engine's folder is then
    ``<HOME>/.local/state/openalgo/engines/home-<kind>`` rather than under the
    scratch root in ``/tmp``, so it outlives a reboot and, in Docker, where
    ``HOME`` is on the ``openalgo_home`` volume, a recreated container
    (``procs.private_home_path``). Only a ``private_home`` spec has it.

    ``private_home_per_instance`` gives each OpenAlgo install its own such folder,
    ``home-<kind>-<install>`` (:mod:`services.agent.engines.instance`), for a CLI
    whose data there (its sign-in, its sessions) must never be read or deleted
    by another install under the same account. Only a ``private_home`` spec has it.

    ``by_version`` picks the spec for the program's version, for a CLI whose
    releases OpenAlgo must start, ask and confine differently (OpenCode 1 and
    2); every spec it gives has this one's kind. See :meth:`at_version`.

    ``release`` is a pinned release OpenAlgo may install for itself, used only
    where no copy of the trader's own is found
    (:mod:`services.agent.engines.standalone`).

    ``keys`` are the API keys the trader may save for the engine in OpenAlgo's
    vault (:mod:`services.agent.engines.keys`). Security invariant: a saved key
    reaches only the environment of the engine's own children, never a version
    probe nor a command shown to the trader, and is never written to a file.
    """

    kind: str
    title: str
    protocol: str
    cli_names: tuple[str, ...]
    known_folders: Mapping[str, tuple[str, ...]]
    version_pattern: re.Pattern[str]
    min_version: str | None
    install: Install
    sign_in: SignIn
    status: StatusCheck | None
    home_env: str | None = None
    keep_out_env: tuple[str, ...] = ()
    project_markers: tuple[str, ...] = ()
    user_config_dirs: tuple[str, ...] = ()
    node_floor: str | None = None
    env_switches: Mapping[str, Mapping[str, str]] = field(default_factory=dict)
    launch: object | None = None
    bridge_mount: str | None = None
    confinement: Confinement = field(default_factory=Confinement)
    models: ModelList = field(default_factory=ModelList)
    #: The name an added model row gets, by model id or None for the default.
    row_name: Callable[[str | None], str] | None = None
    #: The engine's sign-ins by name and type only, each with the last failure
    #: real turns met on it.
    sign_ins: Callable[[], list[dict[str, object]]] | None = None
    mcp_call_timeout: float | None = None
    memory_cap_mb: int | None = None
    private_home: bool = False
    private_paths: Mapping[str, str] = field(default_factory=dict)
    private_home_kept: bool = False
    private_home_per_instance: bool = False
    version_keeps_out: tuple[str, ...] = ()
    hooks: Mapping[str, Callable[..., object]] = field(default_factory=dict)
    linux_sandbox_probe: tuple[str, ...] = ()
    linux_sandbox_probe_since: str | None = None
    by_version: Callable[[str | None], EngineSpec] | None = None
    release: Release | None = None
    keys: tuple[EngineKey, ...] = ()

    def at_version(self, version: str | None) -> EngineSpec:
        """The spec for this engine's program at ``version``: :attr:`by_version`'s
        pick, else this spec."""
        if self.by_version is None:
            return self
        picked = self.by_version(version)
        if picked.kind != self.kind:
            raise ValueError(f"{self.kind}'s spec for {version} is {picked.kind}'s")
        return picked

    def __post_init__(self) -> None:
        if self.protocol not in PROTOCOLS:
            raise ValueError(f"unknown protocol {self.protocol!r} for {self.kind}")
        if self.sign_in.kind not in SIGN_IN_KINDS:
            raise ValueError(f"unknown sign-in kind {self.sign_in.kind!r} for {self.kind}")
        if self.bridge_mount is not None and self.bridge_mount not in BRIDGE_MOUNTS:
            raise ValueError(f"unknown bridge mount {self.bridge_mount!r} for {self.kind}")
        if "version" not in self.version_pattern.groupindex:
            raise ValueError(f"{self.kind}'s version pattern needs a 'version' group")
        if self.home_env and self.home_env in self.keep_out_env:
            raise ValueError(f"{self.kind} passes {self.home_env} through and also keeps it out")
        if self.private_paths and not self.private_home:
            raise ValueError(f"{self.kind} has private paths but no private home")
        if self.private_home_kept and not self.private_home:
            raise ValueError(f"{self.kind} has a kept private home but no private home")
        if self.private_home_per_instance and not self.private_home:
            raise ValueError(f"{self.kind} has a private home per install but no private home")
        names = [key.env for key in self.keys]
        if len(set(names)) != len(names) or not all(_KEY_ENV.fullmatch(name) for name in names):
            raise ValueError(f"{self.kind}'s keys need distinct variable names")

    def folders_for(self, platform: str) -> tuple[str, ...]:
        """Folder templates for ``platform``: ``~``, ``%APPDATA%`` and ``%LOCALAPPDATA%`` expand."""
        out: list[str] = []
        for key in _platform_keys(platform):
            out.extend(self.known_folders.get(key, ()))
        return tuple(out)

    def env_switches_for(self, purpose: str) -> dict[str, str]:
        """The spec's own variables for one child purpose.

        ``"*"`` applies to every purpose. A status probe, an ACP probe and a
        model listing get exactly what a turn gets, so the answer matches the
        turn.
        """
        if purpose not in PURPOSES:
            raise ValueError(f"unknown child purpose {purpose!r}")
        lookup = "turn" if purpose in ("status", "acp_probe", "models") else purpose
        merged = dict(self.env_switches.get("*", {}))
        merged.update(self.env_switches.get(lookup, {}))
        return merged

    def version_from(self, text: str) -> str | None:
        """The version in a ``--version`` answer, or None when another program answered."""
        match = self.version_pattern.search(text or "")
        return match.group("version") if match else None


def tool_prefix_of(spec: EngineSpec) -> str:
    """What ``spec``'s tool list puts before each bridge tool's name, ``{server}``
    standing for the bridge's name; empty when the bridge's names go bare."""
    missing = spec.confinement.missing_tools
    return missing.prefix if missing is not None else spec.confinement.tool_prefix


class UnknownEngine(KeyError):
    """Raised by :func:`get_spec` for a kind this release does not define."""


#: The version of each kind's program as the last engine check found it.
_found_versions: dict[str, str | None] = {}


def follow_versions(found: Mapping[str, str | None]) -> None:
    """Make :func:`get_spec` give the spec for these programs' versions, by kind:
    the engine check's answer, every kind it checked."""
    global _found_versions
    _found_versions = dict(found)


def base_spec(kind: str) -> EngineSpec:
    """``kind``'s spec as its module defines it, whatever program was found.
    Raises :class:`UnknownEngine` for anything else."""
    module = _SPEC_MODULES.get(kind)
    if module is None:
        raise UnknownEngine(kind)
    return importlib.import_module(module).SPEC


def get_spec(kind: str) -> EngineSpec:
    """The spec for ``kind``'s program as the last engine check found it
    (:meth:`EngineSpec.at_version`). Raises :class:`UnknownEngine` for anything else."""
    return base_spec(kind).at_version(_found_versions.get(kind))


def known_engines[Row](by_kind: Mapping[str, Row]) -> dict[str, Row]:
    """``by_kind`` without the kinds this release does not define, such as an engine
    row another release saved in the same database."""
    return {kind: row for kind, row in by_kind.items() if kind in _SPEC_MODULES}


def all_specs() -> tuple[EngineSpec, ...]:
    """Every spec, in engines.md order."""
    return tuple(get_spec(kind) for kind in ENGINE_KINDS)


def version_triple(value: str | None) -> tuple[int, int, int] | None:
    """The first ``major.minor.patch`` in ``value``, as integers."""
    match = re.search(r"(\d+)\.(\d+)\.(\d+)", value or "")
    if not match:
        return None
    return (int(match.group(1)), int(match.group(2)), int(match.group(3)))


def at_least(version: str | None, floor: str | None) -> bool | None:
    """True or False against ``floor``; None when either cannot be read."""
    if floor is None:
        return True
    have, need = version_triple(version), version_triple(floor)
    if have is None or need is None:
        return None
    return have >= need
