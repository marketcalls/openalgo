"""The MCP connectors the agent may reach: the connector modules plus the trader's rows.

Where a connector comes from
----------------------------

* **Modules** under ``mcp_connectors/`` (see ``docs/mcp-connector-guide.md``)
  give the title, address, limits and tools of every builtin and module
  connector. NSE's two servers are the builtin ones and start switched on.
* **Rows** in ``ag_mcp_server`` (``services.agent.mcp.store``) give each
  connector's switch, and the whole of a custom connector the trader added.

:func:`connectors` joins the two and caches the result for
:data:`CACHE_TTL_S`. Every store write drops the cache after its commit, so a
switch takes effect on the next message; the TTL only covers a write from
another process. Concurrent misses share one load.

Trust
-----

Each tool is allowed, asks first or is blocked (:mod:`.permissions`): the
trader's own setting for it, else the connector's default, which is allow
until they change it. :meth:`Connector.permission` gives the result. A tool
that asks first runs only through ``request_mcp_action`` and the trader's
approval; a blocked one is never listed or called (:meth:`McpServerSpec.offers`).
A module tool its reviewed manifest marks ``write``, and a tool named for an
order or money action, never runs without asking
(:meth:`Connector.locked_reason`). A server's own annotations are never read
for trust.

What a spec does not carry
--------------------------

No header value. A connector names the headers it sends; the client reads the
values from ``ag_secret`` for each operation.
"""

from __future__ import annotations

import ipaddress
import re
from collections.abc import Collection
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlsplit

from services.agent.mcp import permissions as perms
from services.agent.mcp import tool_names as tool_rules
from services.agent.tools import ALL_SURFACES
from utils import real_threading
from utils.logging import get_logger
from utils.thread_safe_cache import LockedTTLCache

logger = get_logger(__name__)

__all__ = [
    "CACHE_TTL_S",
    "CUSTOM_CALL_DEADLINE_S",
    "LIST_DEADLINE_S",
    "SOURCE_BUILTIN",
    "SOURCE_CUSTOM",
    "SOURCE_MODULE",
    "TRANSPORT_STREAMABLE_HTTP",
    "Connector",
    "McpServerSpec",
    "connector_by_key",
    "connectors",
    "connectors_for_surface",
    "invalidate",
    "is_credential_header",
    "is_loopback_host",
    "registered_servers",
    "server_by_key",
    "servers_for_surface",
]

#: The one transport implemented: JSON-RPC 2.0 over HTTP POST, answered with a
#: JSON body or a short ``text/event-stream``. The older HTTP+SSE transport and
#: stdio are deliberately absent: the first is deprecated by the spec, and the
#: second would start a subprocess per server inside a worker that never
#: restarts.
TRANSPORT_STREAMABLE_HTTP = "streamable-http"

_TRANSPORTS = frozenset({TRANSPORT_STREAMABLE_HTTP})

_KEY_PATTERN = re.compile(r"\A[a-z][a-z0-9_]{1,31}\Z")

SOURCE_BUILTIN = "builtin"
SOURCE_MODULE = "module"
SOURCE_CUSTOM = "custom"

_SOURCE_ORDER = {SOURCE_BUILTIN: 0, SOURCE_MODULE: 1, SOURCE_CUSTOM: 2}

#: Most tools one connector may offer; a longer listing is cut here.
MAX_TOOLS = 100

CACHE_TTL_S = 30.0

#: Seconds a caller waits for a load another caller started before loading
#: itself. The load is a short database read, so this only guards a stuck one.
FLIGHT_WAIT_S = 10.0

#: Seconds one tool call on a connector the trader added may take, its session
#: start included. A tool that renders an image or a video can take minutes.
CUSTOM_CALL_DEADLINE_S = 120.0

#: Most seconds a tool listing, a session start or a connection test may take,
#: however long a tool call may.
LIST_DEADLINE_S = 25.0


_CREDENTIAL_HEADER = re.compile(
    r"authorization|key|token|auth|secret|session|cookie|password|signature|credential",
    re.IGNORECASE,
)


def is_credential_header(name: str) -> bool:
    """Whether a header the trader saved is how they sign in to the server, such as ``X-Api-Key``.

    A connector that sends one is never switched to an OAuth sign-in.
    """
    return _CREDENTIAL_HEADER.search(str(name)) is not None


def is_loopback_host(host: str | None) -> bool:
    """Whether ``host`` names this computer: ``localhost`` or a loopback address."""
    name = str(host or "").strip().strip("[]").lower().rstrip(".")
    if name == "localhost":
        return True
    try:
        return ipaddress.ip_address(name).is_loopback
    except ValueError:
        return False


@dataclass(frozen=True)
class McpServerSpec:
    """One external MCP server.

    Attributes:
        key: Stable identifier the model passes as ``server``. Lower case,
            letters, digits and underscores.
        title: Short name a trader reads on the settings page and in an error.
        url: The server's streamable-HTTP endpoint. ``https``, or ``http`` to
            this computer when ``loopback_http`` is set.
        description: One or two sentences for the settings page.
        use_for: What the model should reach for this server for, written into
            the prompt section. One sentence; the prompt budget is shared.
        caveats: Data limits the model must state or respect, also written into
            the prompt section. Empty when there are none.
        provider: Who runs the server, named in a failure message so a trader
            knows the fault is not in their own setup. For example ``NSE``.
        transport: Only :data:`TRANSPORT_STREAMABLE_HTTP` today.
        connect_timeout_s: Seconds to wait for a connection.
        read_timeout_s: Seconds to wait for each read once connected.
        call_deadline_s: Wall-clock budget for one tool call, its session
            start included. The call waits for its answer until this runs out,
            however long the server is silent. Listing tools and starting a
            session get :attr:`list_deadline_s`.
        max_retries: Extra attempts after a timeout, a transport error or a
            5xx. One at most is sensible: a gateway that failed twice is not
            answering this minute. A tool call outside
            :attr:`reviewed_read_tools` is sent again only when it never left
            this computer, because the server may run it twice.
        breaker_threshold: Consecutive failed operations that pause the server.
            A listing, a session start or a reviewed read that times out
            pauses it at once. Any other tool call the server took and never
            answered does not count: a slow tool is not a server that is down.
        breaker_cooldown_s: Seconds a paused server is answered "unavailable"
            without being called.
        tools_cache_ttl_s: Seconds the server's tool list is cached.
        negative_cache_ttl_s: Seconds a failed tool-list fetch is remembered, so
            a model asking again straight away is answered at once.
        allow_tools: When non-empty, the only tools offered from this server.
        deny_tools: Tools never offered from this server.
        tool_permissions: The tools the trader set one by one, as sorted
            ``(tool, state)`` pairs of :data:`~.permissions.STATES`.
        default_permission: The state of every other tool.
        reviewed_read_tools: Tools a reviewed module manifest marks ``read``.
            Security invariant: only a manifest sets this, never a server's
            own hints or a trader's choice, because a call to one of these is
            sent again after a timeout, a lost connection or a 5xx, and reads
            with ``read_timeout_s`` like a listing.
        surfaces: Surfaces this server is offered on.
        pinned_host: When set, the only host ``url`` may name: a module's
            reviewed host.
        loopback_http: Allow ``http`` to this computer. Custom connectors only.
        header_names: Headers sent with every request, their values read from
            ``ag_secret`` per operation.
        revision: The row's ``config_rev``, so a changed header value builds a
            new client.
        max_tools: Most tools offered; a longer listing is cut.
        oauth: The connector may sign in with OAuth: a custom connector whose
            trader chose that, or, saved before the choice existed, sent no
            header that signs in (:func:`is_credential_header`). It still
            sends nothing new until its own server answers 401.
    """

    key: str
    title: str
    url: str
    description: str
    use_for: str
    caveats: str = ""
    provider: str = ""
    transport: str = TRANSPORT_STREAMABLE_HTTP
    connect_timeout_s: float = 5.0
    read_timeout_s: float = 10.0
    call_deadline_s: float = 25.0
    max_retries: int = 1
    breaker_threshold: int = 3
    breaker_cooldown_s: float = 60.0
    tools_cache_ttl_s: float = 3600.0
    negative_cache_ttl_s: float = 30.0
    allow_tools: frozenset[str] = frozenset()
    deny_tools: frozenset[str] = frozenset()
    reviewed_read_tools: frozenset[str] = frozenset()
    tool_permissions: tuple[tuple[str, str], ...] = ()
    default_permission: str = perms.DEFAULT
    surfaces: frozenset[str] = field(default=ALL_SURFACES)
    pinned_host: str = ""
    loopback_http: bool = False
    header_names: tuple[str, ...] = ()
    revision: int = 0
    max_tools: int = MAX_TOOLS
    oauth: bool = False

    def __post_init__(self) -> None:
        """Reject a spec that would fail at call time instead of at build time.

        Raises:
            ValueError: A malformed key, a URL that is not https (or loopback
                http where allowed), a host other than the pinned one, an
                unknown transport, a non-positive timeout, or a tool both
                allowed and denied.
        """
        if not _KEY_PATTERN.match(self.key or ""):
            raise ValueError(
                f"MCP server key {self.key!r} must be 2 to 32 lower-case letters, digits or "
                "underscores, starting with a letter"
            )
        try:
            parts = urlsplit(self.url or "")
            host = parts.hostname or ""
        except ValueError:
            raise ValueError(f"MCP server {self.key!r} has an unreadable URL") from None
        secure = parts.scheme == "https"
        local = parts.scheme == "http" and self.loopback_http and is_loopback_host(host)
        if not (secure or local) or not host or "@" in parts.netloc:
            raise ValueError(f"MCP server {self.key!r} needs an https URL, got {self.url!r}")
        if self.pinned_host and host != self.pinned_host.lower():
            raise ValueError(f"MCP server {self.key!r} must stay on {self.pinned_host}")
        if self.transport not in _TRANSPORTS:
            raise ValueError(f"MCP server {self.key!r} uses unknown transport {self.transport!r}")
        for name in (
            "connect_timeout_s",
            "read_timeout_s",
            "call_deadline_s",
            "breaker_cooldown_s",
            "tools_cache_ttl_s",
            "negative_cache_ttl_s",
        ):
            if not float(getattr(self, name)) > 0:
                raise ValueError(f"MCP server {self.key!r}: {name} must be positive")
        if self.max_retries < 0 or self.breaker_threshold < 1 or self.max_tools < 1:
            raise ValueError(
                f"MCP server {self.key!r}: max_retries must be >= 0, and breaker_threshold "
                "and max_tools >= 1"
            )
        object.__setattr__(self, "allow_tools", frozenset(self.allow_tools))
        object.__setattr__(self, "deny_tools", frozenset(self.deny_tools))
        object.__setattr__(self, "reviewed_read_tools", frozenset(self.reviewed_read_tools))
        object.__setattr__(
            self,
            "tool_permissions",
            tuple(sorted(perms.own_settings(dict(self.tool_permissions)).items())),
        )
        if self.default_permission not in perms.STATES:
            raise ValueError(
                f"MCP server {self.key!r}: default_permission must be one of "
                f"{', '.join(perms.STATES)}"
            )
        object.__setattr__(self, "surfaces", frozenset(self.surfaces))
        object.__setattr__(self, "header_names", tuple(self.header_names))
        overlap = self.allow_tools & self.deny_tools
        if overlap:
            raise ValueError(
                f"MCP server {self.key!r} both allows and denies: {', '.join(sorted(overlap))}"
            )
        if not self.surfaces:
            raise ValueError(f"MCP server {self.key!r} names no surface")

    @property
    def list_deadline_s(self) -> float:
        """Seconds a tool listing, a session start or a connection test may take."""
        return min(LIST_DEADLINE_S, self.call_deadline_s)

    def own_permission(self, tool: str) -> str | None:
        """The state the trader set for this one tool, or None when it takes the default."""
        return dict(self.tool_permissions).get(tool)

    def chosen_permission(self, tool: str) -> str:
        """The tool's own state, else the default, before any rule that makes it ask."""
        return perms.chosen(dict(self.tool_permissions), self.default_permission, tool)

    def could_offer(self, tool: str) -> bool:
        """Whether the server's allowlist, denylist and the name rules let a tool through.

        The trader's blocks aside, so the settings page can still show a
        blocked tool to unblock it.

        Security invariant: a name that is not a plain tool name, or that reads
        as a trading or money action, is never offered or called, whoever
        added the connector (:mod:`services.agent.mcp.tool_names`).
        """
        if not tool_rules.is_plain_tool_name(tool) or tool_rules.is_trading_action(tool):
            return False
        if tool in self.deny_tools:
            return False
        return not self.allow_tools or tool in self.allow_tools

    def offers(self, tool: str) -> bool:
        """Whether a tool may be listed to the model and called.

        Args:
            tool: The tool name as the server lists it.

        Returns:
            True when :meth:`could_offer` lets it through and the trader did
            not block it.
        """
        return self.could_offer(tool) and self.chosen_permission(tool) != perms.BLOCK


@dataclass(frozen=True)
class Connector:
    """One connector: its spec, where it came from, its switch and its trust.

    Attributes:
        spec: What the client needs to reach it, the trader's permissions included.
        source: ``builtin``, ``module`` or ``custom``.
        enabled: The trader's switch.
        read_tools: A module's reviewed ``read`` tools; empty for a custom connector.
        write_tools: A module's ``write`` tools, which always ask.
        module: The ``ConnectorModule`` of a builtin or module connector.
        row: The ``store.ConnectorRow``, or None when none has been written.
    """

    spec: McpServerSpec
    source: str
    enabled: bool = True
    read_tools: frozenset[str] = frozenset()
    write_tools: frozenset[str] = frozenset()
    module: Any = field(default=None, compare=False)
    row: Any = field(default=None, compare=False)

    @property
    def shows_views(self) -> bool:
        """Whether the chat shows the views its tools ship (MCP Apps): the trader's switch, on by default."""
        return self.row is None or getattr(self.row, "show_views", True) is not False

    @property
    def key(self) -> str:
        return self.spec.key

    @property
    def title(self) -> str:
        return self.spec.title

    @property
    def asks_approval(self) -> bool:
        """Whether any tool this connector may offer runs only after approval.

        Always for a custom connector, whose server may list a tool named for
        an action at any time.
        """
        if self.source == SOURCE_CUSTOM or self.write_tools:
            return True
        if self.spec.default_permission == perms.ASK:
            return True
        return any(state == perms.ASK for _tool, state in self.spec.tool_permissions)

    def locked_reason(self, tool: str) -> str | None:
        """Why ``tool`` always asks first and can never be allowed, or None when it may be.

        Security invariant: a module tool its reviewed manifest does not mark
        ``read``, and any tool named for placing, modifying, cancelling or
        exiting an order or moving money, never runs without the trader.
        """
        if tool_rules.is_named_for_action(tool):
            return (
                "Its name says it places, modifies, cancels, exits or transfers something, so "
                "it always asks you first."
            )
        if self.source != SOURCE_CUSTOM and tool not in self.read_tools:
            return (
                "OpenAlgo's review of this connector marks it as a tool that changes "
                "something, so it always asks you first."
            )
        return None

    def permission(self, tool: str, level: str = perms.ASK) -> str:
        """``allow``, ``ask`` or ``block``: what calling ``tool`` does now at approval ``level``.

        A tool the trader left on Allow that always asks below Full access
        (:meth:`locked_reason`) runs at Full access, unless its name says it
        places an order or moves money (:func:`services.agent.approval_levels.connector_verdict`).
        """
        from services.agent import approval_levels

        state = self.spec.chosen_permission(tool)
        if state == perms.ALLOW and self.locked_reason(tool) is not None:
            verdict = approval_levels.connector_verdict(level, self, tool)
            return perms.ALLOW if verdict is approval_levels.Verdict.RUN else perms.ASK
        return state

    def needs_approval(self, tool: str, level: str = perms.ASK) -> bool:
        """Whether ``tool`` runs only through ``request_mcp_action`` at approval ``level``."""
        return self.permission(tool, level) != perms.ALLOW

    def access_of(self, tool: str) -> str | None:
        """A module tool's reviewed access, ``read`` or ``write``; None otherwise."""
        if self.source == SOURCE_CUSTOM:
            return None
        if tool in self.read_tools:
            return "read"
        if tool in self.write_tools:
            return "write"
        return None


# ---------------------------------------------------------------------------
# Loading
# ---------------------------------------------------------------------------


def _module_connectors(
    modules: Any, by_key: dict[str, Any], rows_readable: bool
) -> tuple[list[Connector], set[str]]:
    from services.agent.mcp import modules as mcp_modules

    found: list[Connector] = []
    keys: set[str] = set()
    for module in modules:
        builtin = module.slug in mcp_modules.DEFAULT_ON_SLUGS
        for server in module.servers:
            row = by_key.get(server.key)
            if row is not None and row.source == SOURCE_CUSTOM:
                logger.warning(
                    "MCP connector %s is one the trader added, so the %s module's server of "
                    "that name is not offered",
                    server.key,
                    module.slug,
                )
                continue
            if not rows_readable:
                enabled = False
            elif row is None:
                enabled = builtin and module.default_enabled
            else:
                enabled = row.enabled
            headers = (
                (server.auth.header_name,) if server.auth.kind == mcp_modules.AUTH_HEADER else ()
            )
            try:
                spec = McpServerSpec(
                    **server.spec_kwargs(),
                    **_permissions_of(row),
                    pinned_host=server.host,
                    header_names=headers,
                    revision=row.config_rev if row is not None else 0,
                )
            except ValueError as exc:
                logger.warning("MCP module server %s was not loaded: %s", server.key, exc)
                continue
            found.append(
                Connector(
                    spec=spec,
                    source=SOURCE_BUILTIN if builtin else SOURCE_MODULE,
                    enabled=bool(enabled),
                    read_tools=server.read_tools,
                    write_tools=server.write_tools,
                    module=module,
                    row=row,
                )
            )
            keys.add(server.key)
    return found, keys


def _permissions_of(row: Any) -> dict[str, Any]:
    if row is None:
        return {}
    return {"tool_permissions": row.tool_permissions, "default_permission": row.default_permission}


def _hidden_at(modules: Any, url: str) -> frozenset[str]:
    """The tools the modules pinned to ``url``'s host never expose.

    A connector the trader adds at a reviewed module's host gets no tool the
    module's review kept hidden, such as a maintenance tool.
    """
    try:
        host = (urlsplit(url or "").hostname or "").lower()
    except ValueError:
        return frozenset()
    hidden: set[str] = set()
    for module in modules:
        for server in module.servers:
            if server.host == host:
                hidden.update(server.hidden_tools)
    return frozenset(hidden)


def _custom_connectors(rows: Any, taken: set[str], modules: Any) -> list[Connector]:
    found: list[Connector] = []
    for row in rows:
        if row.source != SOURCE_CUSTOM or row.key in taken:
            continue
        try:
            spec = McpServerSpec(
                key=row.key,
                title=row.title or row.key,
                url=row.url,
                description=row.description,
                use_for=row.use_for,
                deny_tools=_hidden_at(modules, row.url),
                call_deadline_s=CUSTOM_CALL_DEADLINE_S,
                loopback_http=True,
                header_names=row.header_names,
                revision=row.config_rev,
                oauth=row.signs_in,
                **_permissions_of(row),
            )
        except ValueError as exc:
            logger.warning("MCP connector %s was not loaded: %s", row.key, exc)
            continue
        found.append(
            Connector(
                spec=spec,
                source=SOURCE_CUSTOM,
                enabled=row.enabled,
                row=row,
            )
        )
    return found


def _load_connectors() -> tuple[tuple[Connector, ...], bool]:
    """Join the loaded modules and the rows.

    Returns:
        The connectors, builtin first, then module, then custom, and whether
        the rows were read. When they could not be, every connector is off: a
        connector may carry write tools, so an unreadable store fails closed.
    """
    from services.agent.mcp import modules as mcp_modules
    from services.agent.mcp import store

    modules = mcp_modules.loaded_modules()
    try:
        rows = store.read_rows()
        readable = True
    except Exception:
        logger.exception("Could not read the MCP connector rows; every connector is off")
        rows = []
        readable = False
    by_key = {row.key: row for row in rows}
    from_modules, taken = _module_connectors(modules, by_key, readable)
    found = from_modules + _custom_connectors(rows, taken, modules)
    found.sort(key=lambda item: _SOURCE_ORDER.get(item.source, 3))
    return tuple(found), readable


class _Flight:
    """One load in progress, whose result callers that missed with it share."""

    __slots__ = ("event", "generation", "result")

    def __init__(self, generation: int) -> None:
        self.event = real_threading.Event()
        self.generation = generation
        self.result: tuple[Connector, ...] | None = None


_CACHE_KEY = "connectors"
_cache: LockedTTLCache = LockedTTLCache(maxsize=1, ttl=CACHE_TTL_S)
_flight_lock = real_threading.Lock()
_flight: _Flight | None = None


def connectors() -> tuple[Connector, ...]:
    """Every connector, enabled or not, read through the cache.

    Callers that miss together share one load. A caller joins a load only if
    no invalidation happened since it started, so a write is never answered
    with what was read before it.

    Returns:
        The connectors, builtin first, then module, then custom.
    """
    global _flight
    cached = _cache.get(_CACHE_KEY)
    if cached is not None:
        return cached
    with _flight_lock:
        generation = _cache.generation
        flight = _flight
        leader = flight is None or flight.generation != generation
        if leader:
            flight = _Flight(generation)
            _flight = flight
    if not leader:
        if real_threading.wait_for(flight.event, FLIGHT_WAIT_S) and flight.result is not None:
            return flight.result
        result, _readable = _load_connectors()
        return result
    try:
        result, readable = _load_connectors()
        flight.result = result
        if readable:
            _cache.fill(_CACHE_KEY, result, generation)
        return result
    finally:
        flight.event.set()
        with _flight_lock:
            if _flight is flight:
                _flight = None


def invalidate() -> None:
    """Drop the cached connectors. Call after a commit that changed a row."""
    _cache.invalidate()


def connector_by_key(key: str) -> Connector | None:
    """Find a connector, enabled or not.

    Args:
        key: The key as the model or a route sent it, matched after trimming
            and lower-casing.

    Returns:
        The connector, or None.
    """
    wanted = str(key or "").strip().lower()
    for connector in connectors():
        if connector.key == wanted:
            return connector
    return None


def connectors_for_surface(
    surface: str, allowed: Collection[str] | None = None
) -> tuple[Connector, ...]:
    """The enabled connectors offered on one surface, in listing order.

    Args:
        surface: ``chat``, ``chart`` or ``voice``.
        allowed: The connector keys a run's bot may reach, None for every one.
    """
    name = str(surface or "").strip().lower()
    return tuple(
        connector
        for connector in connectors()
        if connector.enabled
        and name in connector.spec.surfaces
        and (allowed is None or connector.spec.key in allowed)
    )


def registered_servers() -> tuple[McpServerSpec, ...]:
    """Every enabled connector's spec, in listing order."""
    return tuple(connector.spec for connector in connectors() if connector.enabled)


def server_by_key(key: str) -> McpServerSpec | None:
    """An enabled connector's spec by key, matched case-insensitively, or None."""
    connector = connector_by_key(key)
    return connector.spec if connector is not None and connector.enabled else None


def servers_for_surface(surface: str) -> tuple[McpServerSpec, ...]:
    """The specs of the enabled connectors offered on one surface.

    Args:
        surface: ``chat``, ``chart`` or ``voice``.

    Returns:
        The matching specs. Empty for an unknown surface.
    """
    return tuple(connector.spec for connector in connectors_for_surface(surface))
