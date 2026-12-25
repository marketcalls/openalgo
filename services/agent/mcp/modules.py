"""Vendor connector modules: declarative MCP servers under ``mcp_connectors/``.

A module is a folder ``mcp_connectors/<slug>/`` holding a manifest, an optional
logo, a readme and the recorded tool list, and no code. The vendor contract is
``docs/mcp-connector-guide.md``; this module is its validator and loader. A
module that fails validation is skipped with one logged sentence, never loaded
in part, and never stops the app.

Public functions
----------------

``loaded_modules() -> tuple[ConnectorModule, ...]``
    Every valid module under :data:`MODULES_DIR`, read from disk on the first
    call in the process and kept for its life. Maintainer modules
    (:data:`DEFAULT_ON_SLUGS`, so NSE) come first, then the rest by slug.
``module_by_slug(slug) -> ConnectorModule | None``
    A loaded module by slug. The slug is matched against the loaded set and is
    never used as a path, so it is safe to call with a value from a URL.
``module_server(key) -> tuple[ConnectorModule, ModuleServer] | None``
    The loaded module server with that key, and its module.
``module_server_keys() -> frozenset[str]``
    Every loaded module server key, which custom connectors may not take.
``load_modules(root=None) -> tuple[ConnectorModule, ...]``
    Read and validate every folder under ``root`` now, logging each skip. Not
    cached.
``scan_modules(root=None) -> ModuleScan``
    The same without logging the skips: the valid modules and the skipped
    folders with their reasons.
``validate_module(path, *, require_fixture=True) -> ConnectorModule``
    Validate one folder. Raises :class:`ModuleInvalid` with the reason. The
    check script passes ``require_fixture=False`` while it records the fixture.
``read_tools_fixture(path)`` and ``write_tools_fixture(path, tools_by_key)``
    Read and write ``fixtures/tools_list.json``: ``{"<server key>": {"tools":
    [<tool as tools/list returned it>, ...]}, ...}``.
``reset_loaded_modules()``
    Forget the loaded set, for tests.

Data shapes (frozen dataclasses)
--------------------------------

:class:`ConnectorModule`: ``slug``, ``vendor``, ``homepage``,
``support_email``, ``terms_url``, ``privacy_url``, ``data_disclaimer``,
``module_version``, ``default_enabled``, ``logo`` (a :class:`ModuleLogo` or
None), ``logo_notice`` ("" without a logo), ``servers`` (a tuple of
:class:`ModuleServer`), ``examples`` (tool name to the JSON text of its example
arguments) and ``path``. The connector page's own fields, each "" or empty
when the manifest leaves it out: ``name`` (the display name; the vendor's when
unset), ``summary`` (one line for the card), ``description`` (the Overview
text), ``highlights`` (a tuple of :class:`ModuleHighlight`) and ``category``
(one of :data:`CATEGORIES`). Every one is plain text, shown as is.

:class:`ModuleServer`: ``slug``, ``vendor``, ``key``, ``title``,
``description``, ``use_for``, ``caveats``, ``url``, ``host`` (the pinned host,
equal to the URL's), ``transport`` (``streamable-http``), ``auth`` (a
:class:`ModuleAuth`), ``surfaces``, ``limits`` (only the limits the manifest
sets, each inside :data:`LIMIT_RANGES`; an unset limit takes the
``McpServerSpec`` default), ``tools`` (a tuple of :class:`ModuleTool`, the
tools OpenAlgo may expose) and ``hidden_tools`` (tools the server lists that
OpenAlgo never exposes or calls). ``tool_names``, ``read_tools``,
``write_tools`` and ``manifest_tools`` (exposed plus hidden) are frozensets;
``spec_kwargs()`` gives the keyword arguments of an ``McpServerSpec`` that
offers exactly the exposed tools.

:class:`ModuleTool`: ``name``, ``access`` (``read`` or ``write``),
``title`` (the name the Permissions tab shows; "" to show ``name``) and
``shape`` (for a ``read`` tool, the view ``show_data`` tries first for its
answer, one of ``data_shapes.SHAPES``; "" to leave it to the detector). A
``read`` tool runs without approval until the trader sets it otherwise; a
``write`` tool always asks first or is blocked, and runs only through
``request_mcp_action`` and the trader's confirmation. A manifest tool marked
``hidden`` is not a :class:`ModuleTool` at all. A server's own annotations
are never read.

:class:`ModuleHighlight`: ``title`` and ``text``, one point the Overview
lists.

:class:`ModuleAuth`: ``kind`` (``none`` or ``header``), and for ``header``
the ``header_name``, ``label`` and ``help`` the trader is shown. A manifest
never carries a header value.

:class:`ModuleLogo`: ``filename``, ``media_type`` (``image/png`` or
``image/webp``), ``data`` (the file's bytes), ``width`` and ``height``.
"""

from __future__ import annotations

import ipaddress
import json
import os
import re
import stat
import struct
import zlib
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from types import MappingProxyType
from typing import Any
from urllib.parse import urlsplit

from services.agent import data_shapes
from services.agent.mcp import tool_names as tool_rules
from services.agent.tools import ALL_SURFACES
from utils import real_threading
from utils.logging import get_logger

logger = get_logger(__name__)

__all__ = [
    "ACCESS_HIDDEN",
    "ACCESS_READ",
    "ACCESS_WRITE",
    "AUTH_HEADER",
    "AUTH_NONE",
    "DEFAULT_ON_SLUGS",
    "LIMIT_CEILINGS",
    "LIMIT_RANGES",
    "MODULES_DIR",
    "NSE_SLUG",
    "ConnectorModule",
    "CATEGORIES",
    "ModuleAuth",
    "ModuleHighlight",
    "ModuleInvalid",
    "ModuleLogo",
    "ModuleScan",
    "ModuleServer",
    "ModuleTool",
    "SkippedModule",
    "is_plain_header_name",
    "is_reserved_header",
    "load_modules",
    "loaded_modules",
    "module_by_slug",
    "module_server",
    "module_server_keys",
    "read_tools_fixture",
    "reset_loaded_modules",
    "scan_modules",
    "validate_module",
    "write_tools_fixture",
]

MODULES_DIR = Path(__file__).resolve().parents[3] / "mcp_connectors"

SCHEMA_VERSION = 1
NSE_SLUG = "nse"

#: The only modules that may set ``default_enabled``: those OpenAlgo's
#: maintainers ship as part of OpenAlgo.
DEFAULT_ON_SLUGS: frozenset[str] = frozenset({NSE_SLUG})

ACCESS_READ = "read"
ACCESS_WRITE = "write"
ACCESS_HIDDEN = "hidden"
_ACCESS_LEVELS = (ACCESS_READ, ACCESS_WRITE, ACCESS_HIDDEN)
AUTH_NONE = "none"
AUTH_HEADER = "header"
TRANSPORT = "streamable-http"

MANIFEST = "connector.json"
README = "README.md"
FIXTURES = "fixtures"
TOOLS_FIXTURE = "tools_list.json"
EXAMPLES_FIXTURE = "examples.json"
LOGO_TYPES: Mapping[str, str] = MappingProxyType(
    {"logo.png": "image/png", "logo.webp": "image/webp"}
)

#: Written by an operating system into any folder a file manager opens. Never
#: read or served; ignored so a trader who browsed the folder keeps NSE.
_OS_LITTER = frozenset({".DS_Store", "Thumbs.db", "desktop.ini"})

MAX_SERVERS = 4
MAX_TOOLS_PER_SERVER = 100
MAX_LOGO_BYTES = 64 * 1024
LOGO_MIN_PX = 128
LOGO_MAX_PX = 512
_MAX_MANIFEST_BYTES = 64 * 1024
_MAX_README_BYTES = 32 * 1024
_MAX_TOOLS_FIXTURE_BYTES = 1024 * 1024
_MAX_EXAMPLES_BYTES = 64 * 1024

_SLUG = re.compile(r"\A[a-z][a-z0-9]{1,23}\Z")
_SERVER_KEY = re.compile(r"\A[a-z][a-z0-9_]{1,31}\Z")
_HEADER_NAME = re.compile(r"\A[A-Za-z][A-Za-z0-9-]{0,63}\Z")
_HOST_LABEL = re.compile(r"\A(?!-)[a-z0-9-]{1,63}(?<!-)\Z")
_SEMVER = re.compile(
    r"\A(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)"
    r"(?:-[0-9A-Za-z.-]+)?(?:\+[0-9A-Za-z.-]+)?\Z"
)
_EMAIL = re.compile(r"\A[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+\Z")
_CONTROL = re.compile(r"[\x00-\x1f\x7f\u202a-\u202e\u2066-\u2069]")

_RESERVED_SERVER_KEYS = frozenset({"openalgo"})
_RESERVED_SLUGS = frozenset({"openalgo"})

#: Headers OpenAlgo's client sets itself, or that change how a request is
#: framed or routed. A module's auth header may not be one of them.
_RESERVED_HEADERS = frozenset(
    {
        "accept",
        "accept-encoding",
        "connection",
        "content-length",
        "content-type",
        "cookie",
        "host",
        "keep-alive",
        "last-event-id",
        "mcp-protocol-version",
        "mcp-session-id",
        "origin",
        "proxy-authorization",
        "referer",
        "te",
        "trailer",
        "transfer-encoding",
        "upgrade",
        "user-agent",
    }
)


def is_plain_header_name(name: str) -> bool:
    """Whether ``name`` is a header name of letters, digits and '-', starting with a letter."""
    return isinstance(name, str) and _HEADER_NAME.match(name) is not None


def is_reserved_header(name: str) -> bool:
    """Whether ``name`` is a header OpenAlgo's client sets itself or that frames the request."""
    return str(name).strip().lower() in _RESERVED_HEADERS


#: Shapes of keys, tokens and passwords. Matched against every string in the
#: manifest, the readme and the fixtures; the matched text is never logged.
_SECRET_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}"),
    re.compile(r"\b(?:sk|pk|rk)[-_](?:[A-Za-z]{2,8}[-_])?[A-Za-z0-9]{16,}"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,}"),
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{30,}"),
    re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"\bAIza[0-9A-Za-z_-]{35}"),
    re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/=-]{16,}"),
    re.compile(
        r"(?i)\b(?:api[_-]?key|access[_-]?token|auth[_-]?token|client[_-]?secret|secret|"
        r"password|passwd|token)\b\s*[:=]\s*['\"]?(?=[A-Za-z._~+/=-]*\d)[A-Za-z0-9._~+/=-]{8,}"
    ),
    re.compile(r"(?i)[?&](?:api[_-]?key|key|token|access_token|secret|password)=[^&\s]{6,}"),
    re.compile(r"\b[A-Fa-f0-9]{32,}\b"),
    re.compile(
        r"\b(?=[A-Za-z0-9_-]*\d)(?=[A-Za-z0-9_-]*[A-Z])(?=[A-Za-z0-9_-]*[a-z])[A-Za-z0-9_-]{32,}\b"
    ),
)


@dataclass(frozen=True)
class LimitRange:
    """The values one limit may take.

    Attributes:
        low: The lowest value, or the exclusive floor when ``low_open``.
        high: OpenAlgo's ceiling.
        integer: True when the value must be a whole number.
        low_open: True when ``low`` itself is refused.
    """

    low: float
    high: float
    integer: bool = False
    low_open: bool = False

    def admits(self, value: float) -> bool:
        """Whether ``value`` lies inside this range."""
        above = value > self.low if self.low_open else value >= self.low
        return above and value <= self.high


#: Every limit a module may set, and its range. The ceilings are the vendor
#: contract in ``docs/mcp-connector-guide.md``.
LIMIT_RANGES: Mapping[str, LimitRange] = MappingProxyType(
    {
        "connect_timeout_s": LimitRange(0, 10, low_open=True),
        "read_timeout_s": LimitRange(0, 20, low_open=True),
        "call_deadline_s": LimitRange(0, 30, low_open=True),
        "max_retries": LimitRange(0, 1, integer=True),
        "breaker_threshold": LimitRange(1, 5, integer=True),
        "breaker_cooldown_s": LimitRange(30, 600),
        "tools_cache_ttl_s": LimitRange(60, 86400),
    }
)

LIMIT_CEILINGS: Mapping[str, float] = MappingProxyType(
    {name: rule.high for name, rule in LIMIT_RANGES.items()}
)

_TOP_REQUIRED = (
    "schema_version",
    "slug",
    "vendor",
    "homepage",
    "support_email",
    "terms_url",
    "privacy_url",
    "data_disclaimer",
    "module_version",
    "default_enabled",
    "servers",
)
_TOP_OPTIONAL = (
    "logo",
    "logo_notice",
    "name",
    "summary",
    "description",
    "highlights",
    "category",
)

#: The categories a manifest may name, for grouping on the connectors page.
CATEGORIES: frozenset[str] = frozenset(
    {"market-data", "fundamentals", "news", "research", "analytics", "alerts", "other"}
)
MAX_HIGHLIGHTS = 6
_SERVER_REQUIRED = (
    "key",
    "title",
    "description",
    "use_for",
    "url",
    "host",
    "transport",
    "auth",
    "tools",
)
_SERVER_OPTIONAL = ("caveats", "surfaces", "limits")


class ModuleInvalid(ValueError):
    """A connector module failed validation.

    ``str(exc)`` is the reason, one sentence naming the file and field. It
    never quotes a value that looked like a secret.
    """


@dataclass(frozen=True)
class ModuleTool:
    """One tool a module server exposes.

    Attributes:
        name: The tool name as the server lists it.
        access: ``read`` (runs without approval until the trader says
            otherwise) or ``write`` (always asks first, or is blocked).
        title: The name the settings page shows; "" to show ``name``.
    """

    name: str
    access: str
    title: str = ""
    #: The view ``show_data`` tries first for the tool's answer (a ``data_shapes``
    #: shape); "" leaves it to the shape detector.
    shape: str = ""


@dataclass(frozen=True)
class ModuleHighlight:
    """One point the connector's Overview lists. Plain text."""

    title: str
    text: str


@dataclass(frozen=True)
class ModuleAuth:
    """How a module server authenticates.

    Attributes:
        kind: ``none`` or ``header``.
        header_name: The header the trader's key travels in; "" for ``none``.
        label: What the key is called, for the field the trader types into.
        help: One sentence on where to get a key.
    """

    kind: str
    header_name: str = ""
    label: str = ""
    help: str = ""


@dataclass(frozen=True)
class ModuleLogo:
    """A vendor's own logo, checked by its magic bytes and dimensions.

    Attributes:
        filename: ``logo.png`` or ``logo.webp``.
        media_type: ``image/png`` or ``image/webp``, from the bytes.
        data: The file's bytes, at most :data:`MAX_LOGO_BYTES`.
        width: Pixels, equal to ``height``.
        height: Pixels.
    """

    filename: str
    media_type: str
    data: bytes = field(repr=False)
    width: int
    height: int


@dataclass(frozen=True)
class ModuleServer:
    """One MCP server a module declares. See the module docstring."""

    slug: str
    vendor: str
    key: str
    title: str
    description: str
    use_for: str
    caveats: str
    url: str
    host: str
    transport: str
    auth: ModuleAuth
    surfaces: frozenset[str]
    limits: Mapping[str, float | int] = field(hash=False)
    tools: tuple[ModuleTool, ...]
    hidden_tools: frozenset[str]

    @property
    def tool_names(self) -> frozenset[str]:
        """Every tool OpenAlgo may expose from this server."""
        return frozenset(tool.name for tool in self.tools)

    @property
    def manifest_tools(self) -> frozenset[str]:
        """Every tool the manifest accounts for: exposed and hidden."""
        return self.tool_names | self.hidden_tools

    @property
    def read_tools(self) -> frozenset[str]:
        """The tools that run without the trader's approval."""
        return frozenset(tool.name for tool in self.tools if tool.access == ACCESS_READ)

    @property
    def write_tools(self) -> frozenset[str]:
        """The tools that run only after the trader confirms."""
        return frozenset(tool.name for tool in self.tools if tool.access == ACCESS_WRITE)

    def title_of(self, tool: str) -> str:
        """The manifest's title for one tool; "" when it gives none."""
        for item in self.tools:
            if item.name == tool:
                return item.title
        return ""

    def access_of(self, tool: str) -> str | None:
        """The manifest's access for one tool, or None when it is not listed."""
        for item in self.tools:
            if item.name == tool:
                return item.access
        return None

    def shape_of(self, tool: str) -> str | None:
        """The shape the manifest gives one read tool's answer, or None when it gives none."""
        for item in self.tools:
            if item.name == tool and item.shape:
                return item.shape
        return None

    def spec_kwargs(self) -> dict[str, Any]:
        """Keyword arguments for ``McpServerSpec`` offering exactly these tools.

        Returns:
            The fields an ``McpServerSpec`` takes, with ``allow_tools`` set to
            the exposed tools, ``deny_tools`` to the hidden ones,
            ``reviewed_read_tools`` to the ``read`` ones, and the manifest's
            limits applied.
        """
        return {
            "key": self.key,
            "title": self.title,
            "url": self.url,
            "description": self.description,
            "use_for": self.use_for,
            "caveats": self.caveats,
            "provider": self.vendor,
            "transport": self.transport,
            "allow_tools": self.tool_names,
            "deny_tools": self.hidden_tools,
            "reviewed_read_tools": self.read_tools,
            "surfaces": self.surfaces,
            **dict(self.limits),
        }


@dataclass(frozen=True)
class ConnectorModule:
    """One validated connector module. See the module docstring."""

    slug: str
    vendor: str
    homepage: str
    support_email: str
    terms_url: str
    privacy_url: str
    data_disclaimer: str
    module_version: str
    default_enabled: bool
    logo: ModuleLogo | None
    logo_notice: str
    servers: tuple[ModuleServer, ...]
    examples: Mapping[str, str] = field(hash=False, repr=False)
    path: Path = field(compare=False, repr=False)
    name: str = ""
    summary: str = ""
    description: str = ""
    highlights: tuple[ModuleHighlight, ...] = ()
    category: str = ""

    @property
    def display_name(self) -> str:
        """The name the connectors page shows: the manifest's ``name``, else the vendor."""
        return self.name or self.vendor

    def server(self, key: str) -> ModuleServer | None:
        """This module's server with ``key``, or None."""
        for server in self.servers:
            if server.key == key:
                return server
        return None


@dataclass(frozen=True)
class SkippedModule:
    """A folder under ``mcp_connectors/`` that was not loaded.

    Attributes:
        name: The folder name.
        reason: Why, in one sentence.
        error: The unexpected exception when validation itself failed, else
            None.
    """

    name: str
    reason: str
    error: BaseException | None = None


@dataclass(frozen=True)
class ModuleScan:
    """The outcome of reading every folder under one root."""

    modules: tuple[ConnectorModule, ...]
    skipped: tuple[SkippedModule, ...]


# ---------------------------------------------------------------------------
# Reading files
# ---------------------------------------------------------------------------


def _regular_file(path: Path, label: str) -> None:
    try:
        info = os.lstat(path)
    except OSError:
        raise ModuleInvalid(f"{label} is missing") from None
    if not stat.S_ISREG(info.st_mode):
        raise ModuleInvalid(f"{label} must be a regular file, not a link or a folder")


def _read_bytes(path: Path, label: str, limit: int) -> bytes:
    _regular_file(path, label)
    with path.open("rb") as handle:
        data = handle.read(limit + 1)
    if len(data) > limit:
        raise ModuleInvalid(f"{label} is larger than {limit // 1024} KB")
    return data


def _reject_constant(name: str) -> Any:
    raise ValueError(f"{name} is not a JSON number")


def _unique_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"the key {key!r} appears twice")
        result[key] = value
    return result


def _read_json(path: Path, label: str, limit: int) -> Any:
    data = _read_bytes(path, label, limit)
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        raise ModuleInvalid(f"{label} is not UTF-8 text") from None
    try:
        return json.loads(text, object_pairs_hook=_unique_pairs, parse_constant=_reject_constant)
    except ValueError as exc:
        raise ModuleInvalid(f"{label} is not valid JSON ({exc})") from None


def _strings(value: Any, where: str) -> list[tuple[str, str]]:
    found: list[tuple[str, str]] = []
    if isinstance(value, str):
        found.append((where, value))
    elif isinstance(value, Mapping):
        for key, item in value.items():
            found.extend(_strings(item, f"{where}.{key}"))
    elif isinstance(value, list):
        for index, item in enumerate(value):
            found.extend(_strings(item, f"{where}[{index}]"))
    return found


def _refuse_secrets(value: Any, where: str) -> None:
    for place, text in _strings(value, where):
        if any(pattern.search(text) for pattern in _SECRET_PATTERNS):
            raise ModuleInvalid(
                f"{place} carries what looks like a key, token or password; a module never "
                "ships one"
            )


# ---------------------------------------------------------------------------
# Field checks
# ---------------------------------------------------------------------------


def _fields(obj: Any, where: str, required: Sequence[str], optional: Sequence[str]) -> None:
    if not isinstance(obj, Mapping):
        raise ModuleInvalid(f"{where} must be a JSON object")
    unknown = sorted(set(obj) - set(required) - set(optional))
    if unknown:
        raise ModuleInvalid(f"{where} has unknown fields: {', '.join(unknown)}")
    missing = [name for name in required if name not in obj]
    if missing:
        raise ModuleInvalid(f"{where} is missing: {', '.join(missing)}")


def _text(value: Any, where: str, max_len: int) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ModuleInvalid(f"{where} must be non-empty text")
    text = value.strip()
    if len(text) > max_len:
        raise ModuleInvalid(f"{where} is longer than {max_len} characters")
    if _CONTROL.search(text):
        raise ModuleInvalid(f"{where} contains control or direction-override characters")
    return text


def _hostname(value: str, where: str) -> str:
    host = value.lower()
    if host != value:
        raise ModuleInvalid(f"{where} host must be lower case")
    if host == "localhost" or host.endswith((".localhost", ".local", ".internal")):
        raise ModuleInvalid(f"{where} must name a public host")
    try:
        ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        pass
    else:
        raise ModuleInvalid(f"{where} must use a host name, not an IP address")
    labels = host.split(".")
    if len(labels) < 2 or not all(_HOST_LABEL.match(label) for label in labels):
        raise ModuleInvalid(f"{where} host is not a valid public host name")
    return host


def _https_url(value: Any, where: str, *, endpoint: bool = False) -> tuple[str, str]:
    url = _text(value, where, 300)
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        raise ModuleInvalid(f"{where} is not a valid URL") from None
    if parts.scheme != "https":
        raise ModuleInvalid(f"{where} must use https")
    if parts.username is not None or parts.password is not None or "@" in parts.netloc:
        raise ModuleInvalid(f"{where} must not carry credentials")
    if not parts.hostname:
        raise ModuleInvalid(f"{where} has no host")
    if parts.netloc.startswith("["):
        raise ModuleInvalid(f"{where} must use a host name, not an IP address")
    host = _hostname(parts.netloc.rsplit(":", 1)[0] if port is not None else parts.netloc, where)
    if endpoint and (parts.query or parts.fragment):
        raise ModuleInvalid(f"{where} must not carry a query or fragment")
    return url, host


def _limits(value: Any, where: str) -> Mapping[str, float | int]:
    if not isinstance(value, Mapping):
        raise ModuleInvalid(f"{where} must be a JSON object")
    unknown = sorted(set(value) - set(LIMIT_RANGES))
    if unknown:
        raise ModuleInvalid(f"{where} has unknown limits: {', '.join(unknown)}")
    limits: dict[str, float | int] = {}
    for name, raw in value.items():
        rule = LIMIT_RANGES[name]
        if isinstance(raw, bool) or not isinstance(raw, (int, float)):
            raise ModuleInvalid(f"{where}.{name} must be a number")
        if rule.integer and not (isinstance(raw, int) or float(raw).is_integer()):
            raise ModuleInvalid(f"{where}.{name} must be a whole number")
        if not rule.admits(float(raw)):
            low = f"above {rule.low:g}" if rule.low_open else f"at least {rule.low:g}"
            raise ModuleInvalid(
                f"{where}.{name} must be {low} and at most OpenAlgo's ceiling of {rule.high:g}"
            )
        limits[name] = int(raw) if rule.integer else float(raw)
    return MappingProxyType(limits)


def _check_order_verbs(name: str, access: str, where: str) -> None:
    if tool_rules.is_trading_action(name):
        raise ModuleInvalid(
            f"{where} {name} looks like a trading or money action; orders go only through "
            "OpenAlgo's own order tools"
        )
    if tool_rules.is_named_for_action(name) and access != ACCESS_WRITE:
        raise ModuleInvalid(
            f"{where} {name} is named for an action, so it can only be a write tool"
        )


def _tools(value: Any, where: str) -> tuple[tuple[ModuleTool, ...], frozenset[str]]:
    if not isinstance(value, list) or not value:
        raise ModuleInvalid(f"{where} must list at least one tool")
    if len(value) > MAX_TOOLS_PER_SERVER:
        raise ModuleInvalid(f"{where} lists more than {MAX_TOOLS_PER_SERVER} tools")
    tools: list[ModuleTool] = []
    hidden: set[str] = set()
    seen: set[str] = set()
    for index, item in enumerate(value):
        place = f"{where}[{index}]"
        _fields(item, place, ("name", "access"), ("title", "shape"))
        name = item["name"]
        if not tool_rules.is_plain_tool_name(name):
            raise ModuleInvalid(
                f"{place}.name must be 1 to 64 letters, digits, '_', '.' or '-', starting "
                "with a letter"
            )
        if name in seen:
            raise ModuleInvalid(f"{where} lists {name} twice")
        seen.add(name)
        access = item["access"]
        if access not in _ACCESS_LEVELS:
            raise ModuleInvalid(f"{place}.access must be read, write or hidden")
        _check_order_verbs(name, access, f"{place}:")
        title = _text(item["title"], f"{place}.title", 80) if "title" in item else ""
        shape = _shape(item["shape"], access, place) if "shape" in item else ""
        if access == ACCESS_HIDDEN:
            hidden.add(name)
        else:
            tools.append(ModuleTool(name=name, access=access, title=title, shape=shape))
    if not tools:
        raise ModuleInvalid(f"{where} must expose at least one read or write tool")
    return tuple(tools), frozenset(hidden)


def _shape(value: Any, access: str, place: str) -> str:
    if access != ACCESS_READ:
        raise ModuleInvalid(f"{place}.shape is for read tools only: only a read is drawn")
    if value not in data_shapes.SHAPES:
        raise ModuleInvalid(f"{place}.shape must be one of {', '.join(data_shapes.SHAPES)}")
    return str(value)


def _highlights(value: Any, where: str) -> tuple[ModuleHighlight, ...]:
    if not isinstance(value, list) or not value:
        raise ModuleInvalid(f"{where} must list at least one highlight")
    if len(value) > MAX_HIGHLIGHTS:
        raise ModuleInvalid(f"{where} lists more than {MAX_HIGHLIGHTS} highlights")
    highlights: list[ModuleHighlight] = []
    for index, item in enumerate(value):
        place = f"{where}[{index}]"
        _fields(item, place, ("title", "text"), ())
        highlights.append(
            ModuleHighlight(
                title=_text(item["title"], f"{place}.title", 60),
                text=_text(item["text"], f"{place}.text", 240),
            )
        )
    return tuple(highlights)


def _page_fields(manifest: Mapping[str, Any]) -> dict[str, Any]:
    """The connector page's optional fields, each checked."""
    where = MANIFEST
    category = manifest.get("category")
    if category is not None and category not in CATEGORIES:
        raise ModuleInvalid(f"{where} category must be one of {', '.join(sorted(CATEGORIES))}")
    return {
        "name": _text(manifest["name"], f"{where} name", 60) if "name" in manifest else "",
        "summary": (
            _text(manifest["summary"], f"{where} summary", 140) if "summary" in manifest else ""
        ),
        "description": (
            _text(manifest["description"], f"{where} description", 1200)
            if "description" in manifest
            else ""
        ),
        "highlights": (
            _highlights(manifest["highlights"], f"{where} highlights")
            if "highlights" in manifest
            else ()
        ),
        "category": category or "",
    }


def _auth(value: Any, where: str) -> ModuleAuth:
    if not isinstance(value, Mapping):
        raise ModuleInvalid(f"{where} must be a JSON object")
    kind = value.get("type")
    if kind == AUTH_NONE:
        _fields(value, where, ("type",), ())
        return ModuleAuth(kind=AUTH_NONE)
    if kind != AUTH_HEADER:
        raise ModuleInvalid(f"{where}.type must be none or header")
    _fields(value, where, ("type", "header_name", "label", "help"), ())
    header = value["header_name"]
    if not isinstance(header, str) or not _HEADER_NAME.match(header):
        raise ModuleInvalid(
            f"{where}.header_name must be a plain header name of letters, digits and '-'"
        )
    if is_reserved_header(header):
        raise ModuleInvalid(f"{where}.header_name {header} is a header OpenAlgo sets itself")
    return ModuleAuth(
        kind=AUTH_HEADER,
        header_name=header,
        label=_text(value["label"], f"{where}.label", 80),
        help=_text(value["help"], f"{where}.help", 300),
    )


def _surfaces(value: Any, where: str) -> frozenset[str]:
    if not isinstance(value, list) or not value:
        raise ModuleInvalid(f"{where} must list at least one of chat, chart and voice")
    if len(set(value)) != len(value) or not all(
        isinstance(item, str) and item in ALL_SURFACES for item in value
    ):
        raise ModuleInvalid(f"{where} may list only chat, chart and voice, each once")
    return frozenset(value)


def _server(value: Any, index: int, slug: str, vendor: str) -> ModuleServer:
    where = f"{MANIFEST} servers[{index}]"
    _fields(value, where, _SERVER_REQUIRED, _SERVER_OPTIONAL)
    key = value["key"]
    if not isinstance(key, str) or not _SERVER_KEY.match(key):
        raise ModuleInvalid(
            f"{where}.key must be 2 to 32 lower-case letters, digits or '_', starting with a letter"
        )
    if key in _RESERVED_SERVER_KEYS or not (key == slug or key.startswith(f"{slug}_")):
        raise ModuleInvalid(f"{where}.key must be the slug {slug} or start with {slug}_")
    url, url_host = _https_url(value["url"], f"{where}.url", endpoint=True)
    pinned = value["host"]
    if not isinstance(pinned, str) or not pinned:
        raise ModuleInvalid(f"{where}.host must name the server's host")
    if url_host != pinned:
        raise ModuleInvalid(f"{where}.url points at a host other than its pinned host {pinned}")
    if value["transport"] != TRANSPORT:
        raise ModuleInvalid(f"{where}.transport must be {TRANSPORT}")
    caveats = value.get("caveats")
    tools, hidden = _tools(value["tools"], f"{where}.tools")
    return ModuleServer(
        slug=slug,
        vendor=vendor,
        key=key,
        title=_text(value["title"], f"{where}.title", 60),
        description=_text(value["description"], f"{where}.description", 400),
        use_for=_text(value["use_for"], f"{where}.use_for", 300),
        caveats="" if caveats is None else _text(caveats, f"{where}.caveats", 400),
        url=url,
        host=url_host,
        transport=TRANSPORT,
        auth=_auth(value["auth"], f"{where}.auth"),
        surfaces=(
            frozenset(ALL_SURFACES)
            if "surfaces" not in value
            else _surfaces(value["surfaces"], f"{where}.surfaces")
        ),
        limits=_limits(value.get("limits", {}), f"{where}.limits"),
        tools=tools,
        hidden_tools=hidden,
    )


# ---------------------------------------------------------------------------
# Logo
# ---------------------------------------------------------------------------

_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


def _png_size(data: bytes) -> tuple[int, int]:
    if not data.startswith(_PNG_SIGNATURE):
        raise ModuleInvalid("logo.png is not a PNG file")
    position = len(_PNG_SIGNATURE)
    size: tuple[int, int] | None = None
    while position + 12 <= len(data):
        (length,) = struct.unpack(">I", data[position : position + 4])
        kind = data[position + 4 : position + 8]
        end = position + 12 + length
        if end > len(data) or not kind.isalpha():
            break
        body = data[position + 8 : position + 8 + length]
        (crc,) = struct.unpack(">I", data[end - 4 : end])
        if zlib.crc32(kind + body) & 0xFFFFFFFF != crc:
            raise ModuleInvalid("logo.png is damaged")
        if size is None:
            if kind != b"IHDR" or length != 13:
                break
            size = struct.unpack(">II", body[:8])
        if kind == b"acTL":
            raise ModuleInvalid("logo.png is animated; a logo must be a still image")
        if kind == b"IEND":
            if end != len(data):
                raise ModuleInvalid("logo.png carries data after its end")
            return size
        position = end
    raise ModuleInvalid("logo.png is damaged")


def _webp_size(data: bytes) -> tuple[int, int]:
    if len(data) < 30 or data[:4] != b"RIFF" or data[8:12] != b"WEBP":
        raise ModuleInvalid("logo.webp is not a WebP file")
    (riff_size,) = struct.unpack("<I", data[4:8])
    (chunk_size,) = struct.unpack("<I", data[16:20])
    if riff_size + 8 != len(data) or chunk_size + 20 > len(data):
        raise ModuleInvalid("logo.webp is damaged")
    chunk = data[12:16]
    if chunk == b"VP8 ":
        if data[23:26] != b"\x9d\x01\x2a":
            raise ModuleInvalid("logo.webp is damaged")
        width = struct.unpack("<H", data[26:28])[0] & 0x3FFF
        height = struct.unpack("<H", data[28:30])[0] & 0x3FFF
        return width, height
    if chunk == b"VP8L":
        if data[20] != 0x2F:
            raise ModuleInvalid("logo.webp is damaged")
        bits = int.from_bytes(data[21:25], "little")
        return (bits & 0x3FFF) + 1, ((bits >> 14) & 0x3FFF) + 1
    if chunk == b"VP8X":
        if data[20] & 0x02:
            raise ModuleInvalid("logo.webp is animated; a logo must be a still image")
        width = int.from_bytes(data[24:27], "little") + 1
        height = int.from_bytes(data[27:30], "little") + 1
        return width, height
    raise ModuleInvalid("logo.webp is not a WebP image")


def _logo(folder: Path, filename: str) -> ModuleLogo:
    data = _read_bytes(folder / filename, filename, MAX_LOGO_BYTES)
    if filename == "logo.png":
        width, height = _png_size(data)
    else:
        width, height = _webp_size(data)
    if width != height:
        raise ModuleInvalid(f"{filename} must be square, not {width} by {height} px")
    if not LOGO_MIN_PX <= width <= LOGO_MAX_PX:
        raise ModuleInvalid(
            f"{filename} must be {LOGO_MIN_PX} to {LOGO_MAX_PX} px on each side, not {width}"
        )
    return ModuleLogo(
        filename=filename,
        media_type=LOGO_TYPES[filename],
        data=data,
        width=width,
        height=height,
    )


# ---------------------------------------------------------------------------
# Layout, readme and fixtures
# ---------------------------------------------------------------------------


def _is_link(entry: os.DirEntry[str]) -> bool:
    return entry.is_symlink() or entry.is_junction()


def _check_layout(folder: Path, logo: str | None) -> None:
    allowed_files = {MANIFEST, README} | ({logo} if logo else set())
    with os.scandir(folder) as entries:
        listing = list(entries)
    for entry in listing:
        if entry.name in _OS_LITTER and not _is_link(entry):
            continue
        if _is_link(entry):
            raise ModuleInvalid(f"{entry.name} is a link; a module holds only plain files")
        if entry.name == FIXTURES and entry.is_dir(follow_symlinks=False):
            continue
        if entry.name in allowed_files and entry.is_file(follow_symlinks=False):
            continue
        if entry.name in LOGO_TYPES:
            raise ModuleInvalid(
                f"{entry.name} is in the folder but the manifest names no such logo"
            )
        raise ModuleInvalid(f"{entry.name} is not part of a connector module")
    fixtures = folder / FIXTURES
    if not fixtures.is_dir():
        return
    with os.scandir(fixtures) as entries:
        listing = list(entries)
    for entry in listing:
        if entry.name in _OS_LITTER and not _is_link(entry):
            continue
        if _is_link(entry):
            raise ModuleInvalid(
                f"{FIXTURES}/{entry.name} is a link; a module holds only plain files"
            )
        if entry.name in (TOOLS_FIXTURE, EXAMPLES_FIXTURE) and entry.is_file(follow_symlinks=False):
            continue
        raise ModuleInvalid(f"{FIXTURES}/{entry.name} is not part of a connector module")


def _check_readme(folder: Path) -> None:
    data = _read_bytes(folder / README, README, _MAX_README_BYTES)
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        raise ModuleInvalid(f"{README} is not UTF-8 text") from None
    if not text.strip():
        raise ModuleInvalid(f"{README} is empty")
    lowered = text.lower()
    if "![" in text or any(
        tag in lowered for tag in ("<img", "<svg", "<script", "<iframe", "data:image")
    ):
        raise ModuleInvalid(f"{README} may hold text and links only, no images or scripts")
    _refuse_secrets(text, README)


def read_tools_fixture(folder: Path) -> dict[str, list[dict[str, Any]]]:
    """Read and check the shape of ``fixtures/tools_list.json``.

    Args:
        folder: The module folder.

    Returns:
        Server key to the recorded tools, each a dict with at least ``name``.

    Raises:
        ModuleInvalid: The file is missing, unreadable or the wrong shape.
    """
    label = f"{FIXTURES}/{TOOLS_FIXTURE}"
    document = _read_json(folder / FIXTURES / TOOLS_FIXTURE, label, _MAX_TOOLS_FIXTURE_BYTES)
    if not isinstance(document, Mapping):
        raise ModuleInvalid(f"{label} must be an object keyed by server key")
    recorded: dict[str, list[dict[str, Any]]] = {}
    for key, result in document.items():
        where = f"{label} {key}"
        _fields(result, where, ("tools",), ())
        tools = result["tools"]
        if not isinstance(tools, list):
            raise ModuleInvalid(f"{where}.tools must be a list")
        names: set[str] = set()
        for index, tool in enumerate(tools):
            if not isinstance(tool, Mapping) or not isinstance(tool.get("name"), str):
                raise ModuleInvalid(f"{where}.tools[{index}] must be an object with a name")
            if tool["name"] in names:
                raise ModuleInvalid(f"{where} lists {tool['name']} twice")
            names.add(tool["name"])
        recorded[key] = [dict(tool) for tool in tools]
    _refuse_secrets(document, label)
    return recorded


def write_tools_fixture(
    folder: Path, tools_by_key: Mapping[str, Sequence[Mapping[str, Any]]]
) -> Path:
    """Write ``fixtures/tools_list.json`` in the shape :func:`read_tools_fixture` reads.

    Args:
        folder: The module folder.
        tools_by_key: Server key to the tools its ``tools/list`` returned, in
            server order.

    Returns:
        The path written.
    """
    target = folder / FIXTURES / TOOLS_FIXTURE
    target.parent.mkdir(exist_ok=True)
    document = {
        key: {"tools": [dict(tool) for tool in tools]} for key, tools in tools_by_key.items()
    }
    text = json.dumps(document, indent=2, ensure_ascii=True) + "\n"
    target.write_text(text, encoding="utf-8", newline="\n")
    return target


def _compare_fixture(folder: Path, servers: Sequence[ModuleServer]) -> None:
    recorded = read_tools_fixture(folder)
    label = f"{FIXTURES}/{TOOLS_FIXTURE}"
    keys = [server.key for server in servers]
    if sorted(recorded) != sorted(keys):
        raise ModuleInvalid(f"{label} must hold exactly the servers {', '.join(keys)}")
    for server in servers:
        listed = {tool["name"] for tool in recorded[server.key]}
        unlisted = sorted(listed - server.manifest_tools)
        if unlisted:
            raise ModuleInvalid(
                f"{label} shows {server.key} offering {', '.join(unlisted)}, which "
                f"{MANIFEST} does not list"
            )
        absent = sorted(server.manifest_tools - listed)
        if absent:
            raise ModuleInvalid(
                f"{MANIFEST} lists {', '.join(absent)} for {server.key}, which the recorded "
                "tool list does not show"
            )


def _examples(folder: Path, servers: Sequence[ModuleServer]) -> Mapping[str, str]:
    path = folder / FIXTURES / EXAMPLES_FIXTURE
    if not os.path.lexists(path):
        return MappingProxyType({})
    label = f"{FIXTURES}/{EXAMPLES_FIXTURE}"
    document = _read_json(path, label, _MAX_EXAMPLES_BYTES)
    if not isinstance(document, Mapping):
        raise ModuleInvalid(f"{label} must be an object keyed by tool name")
    readable = set().union(*(server.read_tools for server in servers))
    examples: dict[str, str] = {}
    for name, arguments in document.items():
        if name not in readable:
            raise ModuleInvalid(f"{label} gives arguments for {name}, which is not a read tool")
        if not isinstance(arguments, Mapping):
            raise ModuleInvalid(f"{label} {name} must be an object of arguments")
        examples[name] = json.dumps(arguments, ensure_ascii=False, sort_keys=True)
    _refuse_secrets(document, label)
    return MappingProxyType(examples)


# ---------------------------------------------------------------------------
# One module
# ---------------------------------------------------------------------------


def _module_folder(path: Path) -> Path:
    folder = Path(path)
    if folder.is_symlink() or folder.is_junction() or not folder.is_dir():
        raise ModuleInvalid("a module must be a plain folder")
    if not _SLUG.match(folder.name):
        raise ModuleInvalid(
            "the folder name must be a slug of 2 to 24 lower-case letters and digits, "
            "starting with a letter"
        )
    return folder


def _manifest_slug(manifest: Mapping[str, Any], folder: Path) -> str:
    version = manifest["schema_version"]
    if isinstance(version, bool) or version != SCHEMA_VERSION or not isinstance(version, int):
        raise ModuleInvalid(f"{MANIFEST} schema_version must be {SCHEMA_VERSION}")
    slug = manifest["slug"]
    if not isinstance(slug, str) or not _SLUG.match(slug):
        raise ModuleInvalid(
            f"{MANIFEST} slug must be 2 to 24 lower-case letters and digits, starting with a letter"
        )
    if slug in _RESERVED_SLUGS:
        raise ModuleInvalid(f"{MANIFEST} slug {slug} is reserved for OpenAlgo itself")
    if slug != folder.name:
        raise ModuleInvalid(f"{MANIFEST} slug {slug} does not match the folder name")
    return slug


def _support_email(value: Any) -> str:
    if not isinstance(value, str) or len(value) > 254 or not _EMAIL.match(value):
        raise ModuleInvalid(f"{MANIFEST} support_email must be an email address")
    return value


def _module_version(value: Any) -> str:
    if not isinstance(value, str) or not _SEMVER.match(value):
        raise ModuleInvalid(f"{MANIFEST} module_version must be a semantic version such as 1.0.0")
    return value


def _default_enabled(value: Any, slug: str) -> bool:
    if not isinstance(value, bool):
        raise ModuleInvalid(f"{MANIFEST} default_enabled must be true or false")
    if value and slug not in DEFAULT_ON_SLUGS:
        raise ModuleInvalid(
            f"{MANIFEST} default_enabled must be false; vendor modules start switched off"
        )
    return value


def _logo_fields(manifest: Mapping[str, Any]) -> tuple[str | None, str]:
    """The logo's file name, or None without one, and its notice ("" without one)."""
    has_logo = "logo" in manifest
    if has_logo != ("logo_notice" in manifest):
        raise ModuleInvalid(f"{MANIFEST} must give logo and logo_notice together, or neither")
    if not has_logo:
        return None, ""
    logo_name = manifest["logo"]
    if logo_name not in LOGO_TYPES:
        raise ModuleInvalid(f"{MANIFEST} logo must be logo.png or logo.webp")
    return logo_name, _text(manifest["logo_notice"], f"{MANIFEST} logo_notice", 300)


def _module_servers(raw_servers: Any, slug: str, vendor: str) -> tuple[ModuleServer, ...]:
    if not isinstance(raw_servers, list) or not 1 <= len(raw_servers) <= MAX_SERVERS:
        raise ModuleInvalid(f"{MANIFEST} servers must list 1 to {MAX_SERVERS} servers")
    servers = tuple(_server(raw, index, slug, vendor) for index, raw in enumerate(raw_servers))
    keys = [server.key for server in servers]
    if len(set(keys)) != len(keys):
        raise ModuleInvalid(f"{MANIFEST} gives two servers the same key")
    return servers


def validate_module(path: Path, *, require_fixture: bool = True) -> ConnectorModule:
    """Validate one module folder and return it as immutable data.

    Args:
        path: ``mcp_connectors/<slug>``.
        require_fixture: False only while the check script records the
            fixture: the tool list is then neither required nor compared.

    Returns:
        The :class:`ConnectorModule`.

    Raises:
        ModuleInvalid: The first rule the folder breaks.
    """
    folder = _module_folder(path)
    manifest = _read_json(folder / MANIFEST, MANIFEST, _MAX_MANIFEST_BYTES)
    _fields(manifest, MANIFEST, _TOP_REQUIRED, _TOP_OPTIONAL)
    _refuse_secrets(manifest, MANIFEST)

    slug = _manifest_slug(manifest, folder)
    vendor = _text(manifest["vendor"], f"{MANIFEST} vendor", 100)
    homepage, _ = _https_url(manifest["homepage"], f"{MANIFEST} homepage")
    terms_url, _ = _https_url(manifest["terms_url"], f"{MANIFEST} terms_url")
    privacy_url, _ = _https_url(manifest["privacy_url"], f"{MANIFEST} privacy_url")
    email = _support_email(manifest["support_email"])
    disclaimer = _text(manifest["data_disclaimer"], f"{MANIFEST} data_disclaimer", 400)
    module_version = _module_version(manifest["module_version"])
    default_enabled = _default_enabled(manifest["default_enabled"], slug)
    logo_name, logo_notice = _logo_fields(manifest)
    page = _page_fields(manifest)
    servers = _module_servers(manifest["servers"], slug, vendor)

    _check_layout(folder, logo_name)
    _check_readme(folder)
    logo = _logo(folder, logo_name) if logo_name else None
    if require_fixture:
        _compare_fixture(folder, servers)
    examples = _examples(folder, servers)

    return ConnectorModule(
        slug=slug,
        vendor=vendor,
        homepage=homepage,
        support_email=email,
        terms_url=terms_url,
        privacy_url=privacy_url,
        data_disclaimer=disclaimer,
        module_version=module_version,
        default_enabled=default_enabled,
        logo=logo,
        logo_notice=logo_notice,
        servers=servers,
        examples=examples,
        path=folder,
        **page,
    )


# ---------------------------------------------------------------------------
# Every module
# ---------------------------------------------------------------------------


def _order(module: ConnectorModule) -> tuple[bool, str]:
    return (module.slug not in DEFAULT_ON_SLUGS, module.slug)


def scan_modules(
    root: Path | None = None,
    *,
    validate: Callable[[Path], ConnectorModule] | None = None,
) -> ModuleScan:
    """Read every folder under ``root`` without logging the skips.

    Args:
        root: The modules folder. Defaults to :data:`MODULES_DIR`.
        validate: The validator. Defaults to :func:`validate_module`.

    Returns:
        A :class:`ModuleScan`. A missing root gives an empty scan.
    """
    validate = validate or validate_module
    base = MODULES_DIR if root is None else Path(root)
    if not base.is_dir():
        return ModuleScan(modules=(), skipped=())
    with os.scandir(base) as entries:
        folders = sorted(entry.name for entry in entries if entry.is_dir() or entry.is_symlink())
    modules: list[ConnectorModule] = []
    skipped: list[SkippedModule] = []
    keys: set[str] = set()
    for name in folders:
        try:
            module = validate(base / name)
        except ModuleInvalid as exc:
            skipped.append(SkippedModule(name=name, reason=str(exc)))
            continue
        except Exception as exc:
            # One vendor folder must never cost the others. The error is kept, and
            # logged at error level by the caller that publishes this scan.
            logger.debug("Connector module %s could not be read", name, exc_info=True)
            skipped.append(SkippedModule(name=name, reason="it could not be read", error=exc))
            continue
        clash = sorted(keys & {server.key for server in module.servers})
        if clash:
            skipped.append(
                SkippedModule(name=name, reason=f"another module already uses {', '.join(clash)}")
            )
            continue
        keys.update(server.key for server in module.servers)
        modules.append(module)
    return ModuleScan(modules=tuple(sorted(modules, key=_order)), skipped=tuple(skipped))


def _log_skipped(skipped: Sequence[SkippedModule]) -> None:
    for item in skipped:
        if item.error is not None:
            logger.exception(
                "Connector module %s was skipped: %s.", item.name, item.reason, exc_info=item.error
            )
        else:
            logger.warning("Connector module %s was skipped: %s.", item.name, item.reason)


def load_modules(root: Path | None = None) -> tuple[ConnectorModule, ...]:
    """Read and validate every module under ``root`` now, logging each skip.

    Args:
        root: The modules folder. Defaults to :data:`MODULES_DIR`.

    Returns:
        The valid modules, maintainer modules first, then by slug.
    """
    scan = scan_modules(root)
    _log_skipped(scan.skipped)
    return scan.modules


_loaded_lock = real_threading.Lock()
_loaded: tuple[ConnectorModule, ...] | None = None
_unreadable_logged = False


def loaded_modules() -> tuple[ConnectorModule, ...]:
    """Every valid module, read on the first call and kept for the process.

    The folders are read with no lock held; the result is published under the
    lock only if no other caller published first, and only the caller that
    published logs the skips, so each is logged once. A modules folder that
    cannot be listed gives no modules, logged once and not kept, so the next
    call reads it again.

    Returns:
        The loaded modules, maintainer modules first, then by slug.
    """
    global _loaded, _unreadable_logged
    current = _loaded
    if current is not None:
        return current
    try:
        scan = scan_modules()
    except Exception:
        with _loaded_lock:
            first = not _unreadable_logged
            _unreadable_logged = True
        if first:
            logger.exception("The connector modules folder could not be read; none is loaded")
        return ()
    with _loaded_lock:
        if _loaded is None:
            _loaded = scan.modules
            published = True
        else:
            published = False
        result = _loaded
    if published:
        _log_skipped(scan.skipped)
    return result


def reset_loaded_modules() -> None:
    """Forget the loaded modules so the next call reads the folders again. For tests."""
    global _loaded, _unreadable_logged
    with _loaded_lock:
        _loaded = None
        _unreadable_logged = False


def module_by_slug(slug: str) -> ConnectorModule | None:
    """A loaded module by slug, matched against the loaded set only.

    Args:
        slug: The slug, for example from a route. Never used as a path.

    Returns:
        The module, or None.
    """
    for module in loaded_modules():
        if module.slug == slug:
            return module
    return None


def module_server(key: str) -> tuple[ConnectorModule, ModuleServer] | None:
    """The loaded module server with ``key``, and its module.

    Args:
        key: A server key, matched exactly.

    Returns:
        ``(module, server)``, or None.
    """
    for module in loaded_modules():
        server = module.server(key)
        if server is not None:
            return module, server
    return None


def module_server_keys() -> frozenset[str]:
    """Every loaded module server key."""
    return frozenset(server.key for module in loaded_modules() for server in module.servers)
