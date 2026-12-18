"""Connector modules: the validator, the loader, NSE's module and the two scripts.

Nothing here touches the network. The check script and the NSE probe run
against the fakes in ``test/fixtures/mcp`` on 127.0.0.1, through the transport
seam ``McpClient`` already has, so a module's real https address never leaves
the process.

What is pinned, and why:

* **The vendor contract** (``docs/mcp-connector-guide.md``). Every way a module
  can be wrong is refused with a reason: an unknown file, a URL that is not
  https or not on its pinned host, an SVG or a badly sized logo, anything that
  looks like a key, a vendor module switched on by default, a recorded tool the
  manifest does not account for, a tool named for a trading action, a bad slug
  or server key, an unusable header name and limits past OpenAlgo's ceilings.
* **Loading never stops the app.** A bad module is skipped with one logged
  sentence and the good ones load.
* **NSE's module** is the 26 tools of the plan, read-only, on
  ``mcp.nseindia.in``, with the tight limits; the 17 further tools NSE lists
  are hidden and never offered.
"""

from __future__ import annotations

import importlib.util
import io
import json
import logging
import shutil
import struct
import subprocess
import sys
import threading
import time
import zlib
from pathlib import Path
from typing import Any

import pytest

from services.agent.mcp import modules
from services.agent.mcp.client import McpClient, McpTimedOut, McpToolError
from services.agent.mcp.modules import ModuleInvalid, validate_module
from services.agent.mcp.registry import McpServerSpec

ROOT = Path(__file__).resolve().parents[1]


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None, f"{path} cannot be loaded"
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


fakes = _load("fake_nse_server", ROOT / "test" / "fixtures" / "mcp" / "fake_nse_server.py")
connector_check = _load("mcp_connector_check", ROOT / "scripts" / "mcp_connector_check.py")
nse_probe = _load("nse_mcp_probe", ROOT / "scripts" / "nse_mcp_probe.py")

SLUG = "exampledata"
SERVER_KEY = "exampledata_eod"
SERVER_URL = "https://mcp.example.com/eod/mcp"
SERVER_PATH = "/eod/mcp"
HEADER_VALUE = "k-Trader-Value-0042"

TOOL_SCHEMAS: dict[str, dict[str, Any]] = {
    "get_fundamentals": {
        "name": "get_fundamentals",
        "description": "Fundamentals for one NSE or BSE stock, in \u20b9.",
        "inputSchema": {
            "type": "object",
            "properties": {"symbol": {"type": "string", "description": "The symbol."}},
            "required": ["symbol"],
        },
    },
    "get_corporate_actions": {
        "name": "get_corporate_actions",
        "description": "Recent corporate actions.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    "create_price_alert": {
        "name": "create_price_alert",
        "description": "Creates a price alert on the vendor's side.",
        "inputSchema": {
            "type": "object",
            "properties": {"symbol": {"type": "string"}, "price": {"type": "number"}},
            "required": ["symbol", "price"],
        },
    },
}

NSE_BHAVCOPY_PINNED = [
    "get_stock_history",
    "get_ltp_by_date",
    "get_52_week_high_low",
    "moving_average",
    "get_volume_analysis",
    "compare_stocks",
    "get_bulk_quote",
    "get_top_movers",
    "get_top_by_volume",
    "get_market_breadth",
    "get_corporate_actions",
    "search_symbols",
    "nse_lookup_symbol",
]
NSE_CM_PINNED = [
    "nse_get_market_movers",
    "nse_get_gainers",
    "nse_get_losers",
    "cm_get_live_gainers",
    "cm_get_live_losers",
    "cm_get_stock_quote",
    "cm_get_live_market_data",
    "cm_get_equity_stocks",
    "cm_get_sme_stocks",
    "cm_get_call_auction_stocks",
    "cm_get_bond_stocks",
    "cm_get_data_status",
    "cm_get_allstocks_status",
]
NSE_BHAVCOPY_HIDDEN = {
    "compare_indices",
    "force_gc",
    "get_cache_status",
    "get_index_history",
    "get_index_movers",
    "get_index_performance",
    "get_index_snapshot",
    "get_index_valuation",
    "get_market_mood",
    "get_price_performance",
    "get_stock_vs_index",
    "get_volatility",
}
NSE_CM_HIDDEN = {
    "cm_get_closing_bell",
    "cm_get_index_quote",
    "cm_get_live_indices",
    "cm_get_market_wrap",
    "cm_get_open_bell",
}


# ---------------------------------------------------------------------------
# Images, built with the standard library
# ---------------------------------------------------------------------------

_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


def _png_chunk(kind: bytes, body: bytes) -> bytes:
    crc = zlib.crc32(kind + body) & 0xFFFFFFFF
    return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", crc)


def png(
    width: int, height: int, *, pad: int = 0, animated: bool = False, trailing: bytes = b""
) -> bytes:
    chunks = _png_chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0))
    if animated:
        chunks += _png_chunk(b"acTL", struct.pack(">II", 2, 0))
    if pad:
        chunks += _png_chunk(b"tEXt", b"Comment\x00" + b"x" * pad)
    chunks += _png_chunk(b"IDAT", zlib.compress(b"\x00")) + _png_chunk(b"IEND", b"")
    return _PNG_SIGNATURE + chunks + trailing


def webp(width: int, height: int, *, kind: str = "VP8L", animated: bool = False) -> bytes:
    if kind == "VP8L":
        bits = (width - 1) | ((height - 1) << 14)
        payload = b"\x2f" + bits.to_bytes(4, "little") + b"\x00" * 8
    elif kind == "VP8X":
        flags = 0x02 if animated else 0x10
        payload = (
            bytes([flags, 0, 0, 0])
            + (width - 1).to_bytes(3, "little")
            + (height - 1).to_bytes(3, "little")
        )
    else:
        payload = b"\x10\x02\x00\x9d\x01\x2a" + struct.pack("<HH", width, height) + b"\x00" * 6
    if len(payload) % 2:
        payload += b"\x00"
    body = b"WEBP" + kind.encode("ascii") + struct.pack("<I", len(payload)) + payload
    return b"RIFF" + struct.pack("<I", len(body)) + body


# ---------------------------------------------------------------------------
# A vendor module on disk
# ---------------------------------------------------------------------------


def server_entry(**overrides: Any) -> dict[str, Any]:
    entry: dict[str, Any] = {
        "key": SERVER_KEY,
        "title": "Example Data end-of-day",
        "description": "Daily prices, fundamentals and corporate actions for NSE and BSE stocks.",
        "use_for": "Fundamentals and corporate actions that the trader's broker does not provide",
        "caveats": "Prices are end of day. Never present them as live.",
        "url": SERVER_URL,
        "host": "mcp.example.com",
        "transport": "streamable-http",
        "auth": {"type": "none"},
        "tools": [
            {"name": "get_fundamentals", "access": "read"},
            {"name": "get_corporate_actions", "access": "read"},
            {"name": "create_price_alert", "access": "write"},
        ],
    }
    entry.update(overrides)
    return entry


def manifest(**overrides: Any) -> dict[str, Any]:
    data: dict[str, Any] = {
        "schema_version": 1,
        "slug": SLUG,
        "vendor": "Example Data Ltd",
        "homepage": "https://www.example.com",
        "support_email": "mcp-support@example.com",
        "terms_url": "https://www.example.com/terms",
        "privacy_url": "https://www.example.com/privacy",
        "data_disclaimer": "Prices are delayed by up to 15 minutes and are for information only.",
        "module_version": "1.0.0",
        "default_enabled": False,
        "servers": [server_entry()],
    }
    data.update(overrides)
    return data


HEADER_AUTH = {
    "type": "header",
    "header_name": "X-API-Key",
    "label": "Example Data API key",
    "help": "Create a key at https://www.example.com/account/keys",
}


def tool_schema(name: str) -> dict[str, Any]:
    return dict(
        TOOL_SCHEMAS.get(
            name,
            {
                "name": name,
                "description": f"{name} tool.",
                "inputSchema": {"type": "object", "properties": {}},
            },
        )
    )


def write_fixture(folder: Path, data: dict[str, Any]) -> None:
    fixtures = folder / "fixtures"
    fixtures.mkdir(exist_ok=True)
    document = {
        server["key"]: {"tools": [tool_schema(tool["name"]) for tool in server["tools"]]}
        for server in data["servers"]
        if isinstance(server, dict)
        and isinstance(server.get("tools"), list)
        and all(
            isinstance(tool, dict) and isinstance(tool.get("name"), str) for tool in server["tools"]
        )
    }
    (fixtures / "tools_list.json").write_text(json.dumps(document), encoding="utf-8")


def write_manifest(folder: Path, data: dict[str, Any]) -> None:
    (folder / "connector.json").write_text(json.dumps(data, indent=2), encoding="utf-8")


def write_module(
    root: Path,
    data: dict[str, Any] | None = None,
    *,
    folder_name: str | None = None,
    readme: str = "# Example Data\n\nDaily prices for NSE and BSE stocks. Support: mcp-support@example.com\n",
    examples: dict[str, Any] | None = None,
    fixture: bool = True,
) -> Path:
    data = manifest() if data is None else data
    folder = root / (folder_name or str(data.get("slug")))
    folder.mkdir(parents=True)
    write_manifest(folder, data)
    (folder / "README.md").write_text(readme, encoding="utf-8")
    if fixture:
        write_fixture(folder, data)
    if examples is not None:
        (folder / "fixtures").mkdir(exist_ok=True)
        (folder / "fixtures" / "examples.json").write_text(json.dumps(examples), encoding="utf-8")
    return folder


def with_logo(folder: Path, data: dict[str, Any], name: str, content: bytes) -> None:
    data["logo"] = name
    data["logo_notice"] = (
        "The Example Data logo is a trademark of Example Data Ltd, shown with permission."
    )
    (folder / name).write_bytes(content)


def _svg_logo(folder: Path, data: dict[str, Any]) -> None:
    with_logo(folder, data, "logo.png", b"")
    data.update(logo="logo.svg")
    (folder / "logo.png").rename(folder / "logo.svg")


def _logo_without_notice(folder: Path, data: dict[str, Any]) -> None:
    with_logo(folder, data, "logo.png", png(256, 256))
    data.pop("logo_notice")


@pytest.fixture(autouse=True)
def _fresh_modules():
    modules.reset_loaded_modules()
    yield
    modules.reset_loaded_modules()


# ---------------------------------------------------------------------------
# A valid module
# ---------------------------------------------------------------------------


class TestAValidModule:
    def test_it_loads_as_immutable_data(self, tmp_path):
        folder = write_module(tmp_path, examples={"get_fundamentals": {"symbol": "INFY"}})
        module = validate_module(folder)
        assert module.slug == SLUG and module.vendor == "Example Data Ltd"
        assert module.default_enabled is False and module.logo is None and module.logo_notice == ""
        (server,) = module.servers
        assert server.key == SERVER_KEY and server.host == "mcp.example.com"
        assert server.url == SERVER_URL and server.transport == "streamable-http"
        assert server.auth == modules.ModuleAuth(kind="none")
        assert server.read_tools == {"get_fundamentals", "get_corporate_actions"}
        assert server.write_tools == {"create_price_alert"}
        assert server.hidden_tools == frozenset()
        assert server.surfaces == {"chat", "chart", "voice"}
        assert dict(server.limits) == {}
        assert json.loads(module.examples["get_fundamentals"]) == {"symbol": "INFY"}
        with pytest.raises(TypeError):
            server.limits["call_deadline_s"] = 1  # type: ignore[index]
        with pytest.raises(AttributeError):
            module.slug = "other"  # type: ignore[misc]

    def test_a_read_tool_may_name_the_shape_of_its_answer(self, tmp_path):
        data = manifest()
        data["servers"][0]["tools"][1]["shape"] = "ranking"
        (server,) = validate_module(write_module(tmp_path, data)).servers

        assert server.shape_of("get_corporate_actions") == "ranking"
        assert server.shape_of("get_fundamentals") is None
        assert server.shape_of("not_listed") is None

    def test_the_page_fields_are_optional_and_the_vendor_names_it_without_them(self, tmp_path):
        module = validate_module(write_module(tmp_path))
        assert module.display_name == "Example Data Ltd"
        assert (module.name, module.summary, module.description) == ("", "", "")
        assert module.highlights == () and module.category == ""
        assert {tool.title for tool in module.servers[0].tools} == {""}

    def test_the_page_fields_are_read_as_plain_text(self, tmp_path):
        data = manifest(
            name="Example Data",
            summary="Fundamentals for Indian stocks.",
            description="Ratios and results.  Updated daily.",
            highlights=[{"title": "Ten years", "text": "Of quarterly results."}],
            category="fundamentals",
        )
        data["servers"][0]["tools"][0]["title"] = "Fundamentals"
        module = validate_module(write_module(tmp_path, data))
        assert module.display_name == "Example Data"
        assert module.summary == "Fundamentals for Indian stocks."
        assert module.highlights == (modules.ModuleHighlight("Ten years", "Of quarterly results."),)
        assert module.category == "fundamentals"
        (server,) = module.servers
        assert server.title_of(server.tools[0].name) == "Fundamentals"

    def test_its_spec_offers_exactly_the_exposed_tools_and_takes_its_limits(self, tmp_path):
        data = manifest(
            servers=[
                server_entry(
                    limits={"connect_timeout_s": 3, "read_timeout_s": 8, "call_deadline_s": 12},
                    tools=[
                        {"name": "get_fundamentals", "access": "read"},
                        {"name": "admin_refresh", "access": "hidden"},
                    ],
                )
            ]
        )
        server = validate_module(write_module(tmp_path, data)).servers[0]
        spec = McpServerSpec(**server.spec_kwargs())
        assert spec.offers("get_fundamentals")
        assert not spec.offers("admin_refresh") and not spec.offers("something_new")
        assert (spec.connect_timeout_s, spec.read_timeout_s, spec.call_deadline_s) == (3, 8, 12)
        assert spec.provider == "Example Data Ltd"
        assert server.manifest_tools == {"get_fundamentals", "admin_refresh"}

    def test_header_auth_is_named_and_carries_no_value(self, tmp_path):
        data = manifest(servers=[server_entry(auth=dict(HEADER_AUTH))])
        auth = validate_module(write_module(tmp_path, data)).servers[0].auth
        assert auth == modules.ModuleAuth(
            kind="header",
            header_name="X-API-Key",
            label="Example Data API key",
            help="Create a key at https://www.example.com/account/keys",
        )

    @pytest.mark.parametrize(
        ("name", "content", "media_type", "size"),
        [
            ("logo.png", png(128, 128), "image/png", 128),
            ("logo.png", png(512, 512), "image/png", 512),
            ("logo.webp", webp(256, 256, kind="VP8L"), "image/webp", 256),
            ("logo.webp", webp(256, 256, kind="VP8X"), "image/webp", 256),
            ("logo.webp", webp(300, 300, kind="VP8 "), "image/webp", 300),
        ],
    )
    def test_a_square_png_or_webp_logo_is_read_from_its_own_bytes(
        self, tmp_path, name, content, media_type, size
    ):
        data = manifest()
        folder = write_module(tmp_path, data)
        with_logo(folder, data, name, content)
        write_manifest(folder, data)
        logo = validate_module(folder).logo
        assert logo is not None
        assert (logo.filename, logo.media_type, logo.width, logo.height) == (
            name,
            media_type,
            size,
            size,
        )
        assert logo.data == content

    def test_limits_at_the_ceilings_and_floors_are_accepted(self, tmp_path):
        high = {
            "connect_timeout_s": 10,
            "read_timeout_s": 20,
            "call_deadline_s": 30,
            "max_retries": 1,
            "breaker_threshold": 5,
            "breaker_cooldown_s": 600,
            "tools_cache_ttl_s": 86400,
        }
        low = {
            "max_retries": 0,
            "breaker_threshold": 1,
            "breaker_cooldown_s": 30,
            "tools_cache_ttl_s": 60,
        }
        for index, limits in enumerate((high, low)):
            root = tmp_path / str(index)
            server = validate_module(
                write_module(root, manifest(servers=[server_entry(limits=limits)]))
            ).servers[0]
            assert dict(server.limits) == limits

    def test_a_write_tool_acting_on_the_vendors_own_data_may_use_an_action_verb(self, tmp_path):
        data = manifest(servers=[server_entry(tools=[{"name": "cancel_alert", "access": "write"}])])
        assert validate_module(write_module(tmp_path, data)).servers[0].write_tools == {
            "cancel_alert"
        }

    def test_operating_system_litter_is_ignored(self, tmp_path):
        folder = write_module(tmp_path)
        (folder / ".DS_Store").write_bytes(b"\x00\x00")
        (folder / "fixtures" / "Thumbs.db").write_bytes(b"\x00")
        assert validate_module(folder).slug == SLUG

    def test_the_defaults_of_a_server_spec_are_inside_the_ceilings(self):
        defaults = McpServerSpec(
            key="probe", title="t", url="https://example.com/mcp", description="d", use_for="u"
        )
        for name, rule in modules.LIMIT_RANGES.items():
            assert rule.admits(float(getattr(defaults, name))), name


# ---------------------------------------------------------------------------
# The vectors the validator refuses
# ---------------------------------------------------------------------------


def _servers(data: dict[str, Any], **overrides: Any) -> None:
    data["servers"][0].update(overrides)


def _fixture_text(folder: Path, text: str) -> None:
    (folder / "fixtures" / "tools_list.json").write_text(text, encoding="utf-8")


def _fixture_tools(folder: Path, names: list[str], key: str = SERVER_KEY) -> None:
    _fixture_text(folder, json.dumps({key: {"tools": [tool_schema(name) for name in names]}}))


def _tools(*pairs: tuple[str, str]) -> list[dict[str, str]]:
    return [{"name": name, "access": access} for name, access in pairs]


VECTORS: list[tuple[str, Any, str]] = [
    # Layout
    (
        "an unknown file",
        lambda f, d: (f / "install.sh").write_text("echo hi"),
        "install.sh is not part",
    ),
    (
        "code in the folder",
        lambda f, d: (f / "adapter.py").write_text("x = 1"),
        "adapter.py is not part",
    ),
    ("a subfolder", lambda f, d: (f / "src").mkdir(), "src is not part"),
    (
        "an unknown fixture",
        lambda f, d: (f / "fixtures" / "notes.txt").write_text("n"),
        "fixtures/notes.txt",
    ),
    ("no readme", lambda f, d: (f / "README.md").unlink(), "README.md is missing"),
    ("an empty readme", lambda f, d: (f / "README.md").write_text("  \n"), "README.md is empty"),
    (
        "an image in the readme",
        lambda f, d: (f / "README.md").write_text("![logo](logo.png)"),
        "no images",
    ),
    (
        "an img tag in the readme",
        lambda f, d: (f / "README.md").write_text("<img src=x>"),
        "no images",
    ),
    (
        "no fixture",
        lambda f, d: (f / "fixtures" / "tools_list.json").unlink(),
        "tools_list.json is missing",
    ),
    # URLs and hosts
    (
        "an http URL",
        lambda f, d: _servers(d, url="http://mcp.example.com/eod/mcp"),
        "must use https",
    ),
    (
        "a URL on another host",
        lambda f, d: _servers(d, url="https://api.other.com/eod/mcp"),
        "pinned host",
    ),
    (
        "a pinned host that is not the URL's",
        lambda f, d: _servers(d, host="mcp.other.com"),
        "pinned host",
    ),
    (
        "an upper-case host",
        lambda f, d: _servers(d, url="https://MCP.example.com/eod/mcp"),
        "lower case",
    ),
    (
        "an IP address",
        lambda f, d: _servers(d, url="https://203.0.113.5/mcp", host="203.0.113.5"),
        "IP address",
    ),
    (
        "an IPv6 address",
        lambda f, d: _servers(d, url="https://[2001:db8::1]/mcp", host="2001:db8::1"),
        "IP address",
    ),
    (
        "localhost",
        lambda f, d: _servers(d, url="https://localhost/mcp", host="localhost"),
        "public host",
    ),
    (
        "credentials in the URL",
        lambda f, d: _servers(d, url="https://user:pw@mcp.example.com/eod/mcp"),
        "credentials",
    ),
    (
        "a query in the URL",
        lambda f, d: _servers(d, url="https://mcp.example.com/eod/mcp?region=in"),
        "query",
    ),
    (
        "an http homepage",
        lambda f, d: d.update(homepage="http://www.example.com"),
        "homepage must use https",
    ),
    # Logos
    (
        "an SVG logo",
        _svg_logo,
        "logo must be logo.png or logo.webp",
    ),
    (
        "an SVG file beside the module",
        lambda f, d: (f / "logo.svg").write_text("<svg/>"),
        "logo.svg is not part",
    ),
    (
        "an SVG named logo.png",
        lambda f, d: with_logo(f, d, "logo.png", b"<svg xmlns='http://www.w3.org/2000/svg'/>"),
        "logo.png is not a PNG file",
    ),
    (
        "a PNG named logo.webp",
        lambda f, d: with_logo(f, d, "logo.webp", png(256, 256)),
        "not a WebP file",
    ),
    (
        "an oversized logo",
        lambda f, d: with_logo(f, d, "logo.png", png(256, 256, pad=70_000)),
        "larger than 64 KB",
    ),
    ("a non-square PNG", lambda f, d: with_logo(f, d, "logo.png", png(256, 200)), "must be square"),
    (
        "a non-square WebP",
        lambda f, d: with_logo(f, d, "logo.webp", webp(256, 300)),
        "must be square",
    ),
    ("a logo under 128 px", lambda f, d: with_logo(f, d, "logo.png", png(64, 64)), "128 to 512 px"),
    (
        "a logo over 512 px",
        lambda f, d: with_logo(f, d, "logo.png", png(1024, 1024)),
        "128 to 512 px",
    ),
    (
        "an animated PNG",
        lambda f, d: with_logo(f, d, "logo.png", png(256, 256, animated=True)),
        "animated",
    ),
    (
        "an animated WebP",
        lambda f, d: with_logo(f, d, "logo.webp", webp(256, 256, kind="VP8X", animated=True)),
        "animated",
    ),
    (
        "data after the PNG's end",
        lambda f, d: with_logo(f, d, "logo.png", png(256, 256, trailing=b"<html>")),
        "after its end",
    ),
    (
        "a damaged PNG",
        lambda f, d: with_logo(f, d, "logo.png", png(256, 256)[:-5] + b"\x00" * 5),
        "damaged",
    ),
    (
        "a logo without its notice",
        _logo_without_notice,
        "logo and logo_notice together",
    ),
    (
        "a logo file the manifest does not name",
        lambda f, d: (f / "logo.png").write_bytes(png(256, 256)),
        "names no such logo",
    ),
    (
        "a named logo that is missing",
        lambda f, d: d.update(logo="logo.png", logo_notice="Ours, shown with permission."),
        "logo.png is missing",
    ),
    # Secrets
    (
        "a key in the manifest",
        lambda f, d: _servers(d, auth=dict(HEADER_AUTH, help="Use sk-live-AbCdEfGh12345678IjKl")),
        "looks like a key",
    ),
    (
        "a key=value in a description",
        lambda f, d: _servers(d, description="Pass api_key=Ab12Cd34Ef56Gh78"),
        "looks like a key",
    ),
    (
        "a bearer token in the caveats",
        lambda f, d: _servers(d, caveats="Send Bearer abcDEF123456ghiJKL789"),
        "looks like a key",
    ),
    (
        "a hex key in the title",
        lambda f, d: _servers(d, title="EOD 0123456789abcdef0123456789abcdef"),
        "looks like a key",
    ),
    (
        "a token in the readme",
        lambda f, d: (f / "README.md").write_text(
            "Try eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.c2lnbmF0dXJlLXZhbHVl"
        ),
        "README.md carries",
    ),
    (
        "a key in the fixture",
        lambda f, d: _fixture_text(
            f,
            json.dumps(
                {
                    SERVER_KEY: {
                        "tools": [
                            dict(
                                tool_schema("get_fundamentals"),
                                description="Account key ghp_ABCDEFGHIJKLMNOPQRSTUVWXYZabcdef0123",
                            ),
                            tool_schema("get_corporate_actions"),
                            tool_schema("create_price_alert"),
                        ]
                    }
                }
            ),
        ),
        "fixtures/tools_list.json",
    ),
    (
        "a key in the examples",
        lambda f, d: (f / "fixtures" / "examples.json").write_text(
            json.dumps({"get_fundamentals": {"symbol": "INFY", "token": "AKIAABCDEFGHIJKLMNOP"}})
        ),
        "examples.json",
    ),
    # Default on
    (
        "default_enabled on a vendor module",
        lambda f, d: d.update(default_enabled=True),
        "default_enabled must be false",
    ),
    # Tools against the recording
    (
        "a recorded tool the manifest misses",
        lambda f, d: _fixture_tools(
            f, ["get_fundamentals", "get_corporate_actions", "create_price_alert", "admin_purge"]
        ),
        "admin_purge, which connector.json does not list",
    ),
    (
        "a manifest tool the recording misses",
        lambda f, d: _fixture_tools(f, ["get_fundamentals", "get_corporate_actions"]),
        "create_price_alert for exampledata_eod, which the recorded tool list does not show",
    ),
    (
        "a recording for another server",
        lambda f, d: _fixture_tools(
            f,
            ["get_fundamentals", "get_corporate_actions", "create_price_alert"],
            key="exampledata_live",
        ),
        "exactly the servers",
    ),
    ("a recording that is not JSON", lambda f, d: _fixture_text(f, "{tools"), "not valid JSON"),
    # Order verbs
    (
        "a read tool placing an order",
        lambda f, d: _servers(d, tools=_tools(("place_order", "read"))),
        "trading or money",
    ),
    (
        "a read tool named for an action on the vendor's own data",
        lambda f, d: _servers(d, tools=_tools(("cancel_alert", "read"))),
        "only be a write tool",
    ),
    (
        "a write tool placing an order",
        lambda f, d: _servers(d, tools=_tools(("place_order", "write"))),
        "trading or money",
    ),
    (
        "a write tool cancelling an order",
        lambda f, d: _servers(d, tools=_tools(("cancel_order", "write"))),
        "trading or money",
    ),
    (
        "a write tool modifying an order",
        lambda f, d: _servers(d, tools=_tools(("modify_order", "write"))),
        "trading or money",
    ),
    (
        "a write tool exiting a position",
        lambda f, d: _servers(d, tools=_tools(("exit_position", "write"))),
        "trading or money",
    ),
    (
        "a square off",
        lambda f, d: _servers(d, tools=_tools(("square_off_all", "write"))),
        "trading or money",
    ),
    (
        "a funds transfer",
        lambda f, d: _servers(d, tools=_tools(("transfer_funds", "write"))),
        "trading or money",
    ),
    (
        "a withdrawal",
        lambda f, d: _servers(d, tools=_tools(("withdraw", "write"))),
        "trading or money",
    ),
    (
        "a read tool about withdrawals",
        lambda f, d: _servers(d, tools=_tools(("get_withdrawals", "read"))),
        "trading or money",
    ),
    (
        "an order verb in camel case",
        lambda f, d: _servers(d, tools=_tools(("placeOrder", "read"))),
        "trading or money",
    ),
    (
        "an order verb with dashes",
        lambda f, d: _servers(d, tools=_tools(("square-off", "write"))),
        "trading or money",
    ),
    (
        "a hidden order tool",
        lambda f, d: _servers(d, tools=_tools(("get_quote", "read"), ("place_order", "hidden"))),
        "trading or money",
    ),
    *[
        (
            f"a {access} tool called {name}",
            lambda f, d, name=name, access=access: _servers(d, tools=_tools((name, access))),
            "trading or money",
        )
        for name, access in (
            ("kite_place_order", "read"),
            ("broker.place_order", "read"),
            ("vendor_cancel_order", "read"),
            ("submit_order", "read"),
            ("create_order", "read"),
            ("close_position", "read"),
            ("buy_stock", "read"),
            ("sell", "read"),
            ("placeorder", "read"),
            ("exitall", "read"),
            ("api_modify_order", "write"),
            ("gtt_place_order", "write"),
            ("place-order", "write"),
            ("cancel_all", "write"),
            ("execute_trade", "write"),
        )
    ],
    # Slug and keys
    ("a one-letter slug", lambda f, d: d.update(slug="a"), "slug must be 2 to 24"),
    ("a slug over 24 characters", lambda f, d: d.update(slug="a" * 25), "slug must be 2 to 24"),
    ("an upper-case slug", lambda f, d: d.update(slug="ExampleData"), "slug must be 2 to 24"),
    ("a slug starting with a digit", lambda f, d: d.update(slug="1data"), "slug must be 2 to 24"),
    (
        "a slug with an underscore",
        lambda f, d: d.update(slug="example_data"),
        "slug must be 2 to 24",
    ),
    (
        "a slug that is not the folder",
        lambda f, d: d.update(slug="otherdata"),
        "does not match the folder",
    ),
    (
        "a server key without the slug",
        lambda f, d: _servers(d, key="otherdata_eod"),
        "start with exampledata_",
    ),
    (
        "a server key glued to the slug",
        lambda f, d: _servers(d, key="exampledataeod"),
        "start with exampledata_",
    ),
    (
        "a malformed server key",
        lambda f, d: _servers(d, key="exampledata-eod"),
        "key must be 2 to 32",
    ),
    (
        "two servers with one key",
        lambda f, d: d.update(servers=[d["servers"][0], dict(d["servers"][0])]),
        "two servers the same key",
    ),
    # Headers
    (
        "a header with its value",
        lambda f, d: _servers(d, auth=dict(HEADER_AUTH, header_name="X-API-Key: abc")),
        "plain header name",
    ),
    (
        "a header OpenAlgo sets",
        lambda f, d: _servers(d, auth=dict(HEADER_AUTH, header_name="Content-Type")),
        "sets itself",
    ),
    (
        "the session header",
        lambda f, d: _servers(d, auth=dict(HEADER_AUTH, header_name="Mcp-Session-Id")),
        "sets itself",
    ),
    (
        "a header auth without its help",
        lambda f, d: _servers(d, auth={k: v for k, v in HEADER_AUTH.items() if k != "help"}),
        "missing: help",
    ),
    ("an OAuth auth", lambda f, d: _servers(d, auth={"type": "oauth"}), "none or header"),
    (
        "a none auth with a header",
        lambda f, d: _servers(d, auth={"type": "none", "header_name": "X-API-Key"}),
        "unknown fields: header_name",
    ),
    # Limits
    *[
        (
            f"{name} {value!r}",
            (lambda n, v: lambda f, d: _servers(d, limits={n: v}))(name, value),
            expected,
        )
        for name, value, expected in [
            ("connect_timeout_s", 11, "ceiling of 10"),
            ("connect_timeout_s", 0, "above 0"),
            ("read_timeout_s", 21, "ceiling of 20"),
            ("call_deadline_s", 31, "ceiling of 30"),
            ("call_deadline_s", -1, "above 0"),
            ("max_retries", 2, "ceiling of 1"),
            ("max_retries", 0.5, "whole number"),
            ("breaker_threshold", 6, "ceiling of 5"),
            ("breaker_threshold", 0, "at least 1"),
            ("breaker_cooldown_s", 20, "at least 30"),
            ("breaker_cooldown_s", 601, "ceiling of 600"),
            ("tools_cache_ttl_s", 59, "at least 60"),
            ("tools_cache_ttl_s", 86401, "ceiling of 86400"),
            ("read_timeout_s", True, "must be a number"),
            ("read_timeout_s", "5", "must be a number"),
            ("pool_size", 4, "unknown limits: pool_size"),
        ]
    ],
    # Shape
    (
        "an unknown top-level field",
        lambda f, d: d.update(api_key="none"),
        "unknown fields: api_key",
    ),
    (
        "an unknown server field",
        lambda f, d: _servers(d, headers={"X-API-Key": "x"}),
        "unknown fields: headers",
    ),
    ("a missing vendor", lambda f, d: d.pop("vendor"), "missing: vendor"),
    ("schema version 2", lambda f, d: d.update(schema_version=2), "schema_version must be 1"),
    (
        "schema version as text",
        lambda f, d: d.update(schema_version="1"),
        "schema_version must be 1",
    ),
    (
        "schema version as true",
        lambda f, d: d.update(schema_version=True),
        "schema_version must be 1",
    ),
    (
        "a module version that is not semver",
        lambda f, d: d.update(module_version="1.0"),
        "semantic version",
    ),
    ("no servers", lambda f, d: d.update(servers=[]), "1 to 4 servers"),
    (
        "five servers",
        lambda f, d: d.update(servers=[server_entry(key=f"{SLUG}_s{i}") for i in range(5)]),
        "1 to 4 servers",
    ),
    (
        "a tool listed twice",
        lambda f, d: _servers(d, tools=_tools(("get_quote", "read"), ("get_quote", "read"))),
        "lists get_quote twice",
    ),
    (
        "an unknown access level",
        lambda f, d: _servers(d, tools=_tools(("get_quote", "admin"))),
        "read, write or hidden",
    ),
    (
        "only hidden tools",
        lambda f, d: _servers(d, tools=_tools(("get_quote", "hidden"))),
        "at least one read or write",
    ),
    (
        "a tool name with a space",
        lambda f, d: _servers(d, tools=_tools(("get quote", "read"))),
        "name must be 1 to 64",
    ),
    (
        "an unknown surface",
        lambda f, d: _servers(d, surfaces=["chat", "email"]),
        "chat, chart and voice",
    ),
    ("no surface", lambda f, d: _servers(d, surfaces=[]), "at least one of chat"),
    (
        "a stdio transport",
        lambda f, d: _servers(d, transport="stdio"),
        "transport must be streamable-http",
    ),
    ("an empty title", lambda f, d: _servers(d, title=" "), "title must be non-empty"),
    ("a long title", lambda f, d: _servers(d, title="T" * 61), "longer than 60"),
    ("a control character", lambda f, d: _servers(d, title="Example\x07Data"), "control"),
    (
        "a direction override",
        lambda f, d: _servers(d, description="Prices \u202eevil\u202c here."),
        "direction-override",
    ),
    (
        "a bad support email",
        lambda f, d: d.update(support_email="support at example"),
        "email address",
    ),
    ("a reserved slug", lambda f, d: d.update(slug="openalgo"), "reserved"),
    # The connector page's fields
    ("an unknown top-level field", lambda f, d: d.update(icon="logo.png"), "unknown fields: icon"),
    ("an empty name", lambda f, d: d.update(name="  "), "name must be non-empty"),
    ("a long name", lambda f, d: d.update(name="N" * 61), "name is longer than 60"),
    ("a long summary", lambda f, d: d.update(summary="S" * 141), "summary is longer than 140"),
    (
        "a description with a control character",
        lambda f, d: d.update(description="Prices\x07 here."),
        "control or direction-override",
    ),
    ("a category outside the list", lambda f, d: d.update(category="crypto"), "category must be"),
    ("highlights that are not a list", lambda f, d: d.update(highlights="fast"), "highlights"),
    ("no highlight", lambda f, d: d.update(highlights=[]), "at least one highlight"),
    (
        "seven highlights",
        lambda f, d: d.update(highlights=[{"title": "T", "text": "X"}] * 7),
        "more than 6 highlights",
    ),
    (
        "a highlight with a link",
        lambda f, d: d.update(highlights=[{"title": "T", "text": "X", "url": "https://x.example"}]),
        "unknown fields: url",
    ),
    (
        "a highlight with no text",
        lambda f, d: d.update(highlights=[{"title": "T"}]),
        "is missing: text",
    ),
    (
        "a tool title that is too long",
        lambda f, d: d["servers"][0]["tools"][0].update(title="T" * 81),
        "title is longer than 80",
    ),
    (
        "a tool with an unknown field",
        lambda f, d: d["servers"][0]["tools"][0].update(icon="x.png"),
        "unknown fields: icon",
    ),
    (
        "a shape that is not a view's",
        lambda f, d: d["servers"][0]["tools"][0].update(shape="pie"),
        "shape must be one of",
    ),
    (
        "a shape on a write tool",
        lambda f, d: d["servers"][0]["tools"][2].update(shape="table"),
        "shape is for read tools only",
    ),
    # Examples
    (
        "an example for an unknown tool",
        lambda f, d: (f / "fixtures" / "examples.json").write_text(json.dumps({"get_quote": {}})),
        "not a read tool",
    ),
    (
        "an example for a write tool",
        lambda f, d: (f / "fixtures" / "examples.json").write_text(
            json.dumps({"create_price_alert": {"symbol": "INFY", "price": 1}})
        ),
        "not a read tool",
    ),
    (
        "an example that is not an object",
        lambda f, d: (f / "fixtures" / "examples.json").write_text(
            json.dumps({"get_fundamentals": ["INFY"]})
        ),
        "object of arguments",
    ),
]


def _rewrites_fixture(case_id: str) -> bool:
    return any(word in case_id for word in ("recording", "recorded", "fixture", "no fixture"))


@pytest.mark.parametrize(
    ("case_id", "mutate", "reason"), VECTORS, ids=[case[0] for case in VECTORS]
)
def test_the_validator_refuses(tmp_path, case_id, mutate, reason):
    data = manifest()
    folder = write_module(tmp_path, data)
    mutate(folder, data)
    write_manifest(folder, data)
    if not _rewrites_fixture(case_id):
        write_fixture(folder, data)
    with pytest.raises(ModuleInvalid) as caught:
        validate_module(folder)
    assert reason in str(caught.value)


def test_no_refusal_quotes_the_value_that_looked_like_a_secret(tmp_path):
    secret = "sk-live-AbCdEfGh12345678IjKl"
    data = manifest(servers=[server_entry(description=f"Use {secret} to sign in.")])
    with pytest.raises(ModuleInvalid) as caught:
        validate_module(write_module(tmp_path, data))
    assert secret not in str(caught.value)


@pytest.mark.parametrize("text", ['{"slug": "a", "slug": "b"}', "[1, 2]", '{"x": NaN}', "\ufeff{}"])
def test_a_manifest_that_is_not_one_plain_object_is_refused(tmp_path, text):
    folder = write_module(tmp_path)
    (folder / "connector.json").write_text(text, encoding="utf-8")
    with pytest.raises(ModuleInvalid, match="connector.json"):
        validate_module(folder)


def test_a_manifest_over_64_kb_is_refused(tmp_path):
    folder = write_module(tmp_path)
    (folder / "connector.json").write_text(json.dumps(manifest()) + " " * 70_000, encoding="utf-8")
    with pytest.raises(ModuleInvalid, match="larger than 64 KB"):
        validate_module(folder)


def _can_symlink(tmp_path: Path) -> bool:
    try:
        (tmp_path / "probe-link").symlink_to(tmp_path)
    except (OSError, NotImplementedError):
        return False
    (tmp_path / "probe-link").unlink()
    return True


def test_a_linked_file_is_refused(tmp_path):
    if not _can_symlink(tmp_path):
        pytest.skip("this account cannot create symbolic links")
    outside = tmp_path / "outside.png"
    outside.write_bytes(png(256, 256))
    data = manifest(logo="logo.png", logo_notice="Ours, shown with permission.")
    folder = write_module(tmp_path / "root", data)
    (folder / "logo.png").symlink_to(outside)
    with pytest.raises(ModuleInvalid, match="is a link"):
        validate_module(folder)


def test_a_linked_module_folder_is_refused(tmp_path):
    if not _can_symlink(tmp_path):
        pytest.skip("this account cannot create symbolic links")
    real = write_module(tmp_path / "elsewhere")
    root = tmp_path / "root"
    root.mkdir()
    (root / SLUG).symlink_to(real, target_is_directory=True)
    scan = modules.scan_modules(root)
    assert scan.modules == ()
    assert scan.skipped[0].reason == "a module must be a plain folder"


@pytest.mark.skipif(sys.platform != "win32", reason="directory junctions exist only on Windows")
def test_a_junctioned_module_folder_is_refused(tmp_path):
    real = write_module(tmp_path / "elsewhere")
    root = tmp_path / "root"
    root.mkdir()
    made = subprocess.run(
        ["cmd", "/c", "mklink", "/J", str(root / SLUG), str(real)], capture_output=True, check=False
    )
    assert made.returncode == 0, made.stderr
    scan = modules.scan_modules(root)
    assert scan.modules == ()
    assert scan.skipped[0].reason == "a module must be a plain folder"


# ---------------------------------------------------------------------------
# Loading every module
# ---------------------------------------------------------------------------


def _bad_module(root: Path) -> Path:
    data = manifest(
        slug="baddata",
        servers=[server_entry(key="baddata_eod", url="http://mcp.example.com/eod/mcp")],
    )
    return write_module(root, data)


class TestLoading:
    def test_a_bad_module_is_skipped_with_one_sentence_and_the_good_ones_load(
        self, tmp_path, caplog
    ):
        root = tmp_path / "mcp_connectors"
        write_module(root)
        _bad_module(root)
        (root / "NOTES.txt").write_text("not a module")
        caplog.set_level(logging.WARNING, logger=modules.logger.name)
        loaded = modules.load_modules(root)
        assert [module.slug for module in loaded] == [SLUG]
        skipped = [record for record in caplog.records if "was skipped" in record.getMessage()]
        assert len(skipped) == 1
        assert skipped[0].getMessage() == (
            "Connector module baddata was skipped: connector.json servers[0].url must use https."
        )

    def test_a_validator_that_raises_is_logged_and_the_rest_still_load(
        self, tmp_path, caplog, monkeypatch
    ):
        root = tmp_path / "mcp_connectors"
        write_module(root)
        write_module(root, manifest(slug="otherdata", servers=[server_entry(key="otherdata_eod")]))
        real = modules.validate_module

        def flaky(path: Path, **kwargs: Any):
            if path.name == "otherdata":
                raise RuntimeError("disk trouble")
            return real(path, **kwargs)

        monkeypatch.setattr(modules, "validate_module", flaky)
        caplog.set_level(logging.WARNING, logger=modules.logger.name)
        assert [module.slug for module in modules.load_modules(root)] == [SLUG]
        (record,) = [record for record in caplog.records if "was skipped" in record.getMessage()]
        assert record.levelno == logging.ERROR and record.exc_info is not None
        assert "otherdata was skipped: it could not be read" in record.getMessage()

    def test_a_missing_folder_loads_nothing(self, tmp_path):
        assert modules.load_modules(tmp_path / "absent") == ()

    def test_each_nse_server_says_it_holds_no_fii_or_dii_flows(self):
        (nse,) = [module for module in modules.load_modules() if module.slug == "nse"]

        for server in nse.servers:
            assert "no FII or DII flows" in server.caveats, server.key

    def test_maintainer_modules_come_first(self, tmp_path):
        root = tmp_path / "mcp_connectors"
        write_module(root, manifest(slug="aaadata", servers=[server_entry(key="aaadata_eod")]))
        shutil.copytree(modules.MODULES_DIR / "nse", root / "nse")
        assert [module.slug for module in modules.load_modules(root)] == ["nse", "aaadata"]

    def test_the_process_set_is_read_once_and_looked_up_by_slug_and_key(
        self, tmp_path, monkeypatch
    ):
        root = tmp_path / "mcp_connectors"
        write_module(root)
        monkeypatch.setattr(modules, "MODULES_DIR", root)
        first = modules.loaded_modules()
        write_module(root, manifest(slug="laterdata", servers=[server_entry(key="laterdata_eod")]))
        assert modules.loaded_modules() is first
        assert modules.module_by_slug(SLUG) is first[0]
        assert modules.module_by_slug("../exampledata") is None
        assert modules.module_by_slug("laterdata") is None
        found = modules.module_server(SERVER_KEY)
        assert found is not None and found[1].key == SERVER_KEY
        assert modules.module_server("missing") is None
        assert modules.module_server_keys() == {SERVER_KEY}
        modules.reset_loaded_modules()
        assert {module.slug for module in modules.loaded_modules()} == {SLUG, "laterdata"}

    def test_concurrent_first_reads_publish_one_set_and_log_each_skip_once(
        self, tmp_path, monkeypatch, caplog
    ):
        root = tmp_path / "mcp_connectors"
        write_module(root)
        _bad_module(root)
        monkeypatch.setattr(modules, "MODULES_DIR", root)
        callers = 8
        barrier = threading.Barrier(callers)
        real_scan = modules.scan_modules

        def gated_scan(*args: Any, **kwargs: Any):
            scan = real_scan(*args, **kwargs)
            barrier.wait(timeout=10)
            return scan

        monkeypatch.setattr(modules, "scan_modules", gated_scan)
        caplog.set_level(logging.WARNING, logger=modules.logger.name)
        results: list[Any] = []
        threads = [
            threading.Thread(target=lambda: results.append(modules.loaded_modules()))
            for _ in range(callers)
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=20)
        assert len(results) == callers
        assert all(result is results[0] for result in results)
        assert (
            len([record for record in caplog.records if "was skipped" in record.getMessage()]) == 1
        )


_EVENTLET_LOAD = """
import eventlet
eventlet.monkey_patch()

import logging
import sys
from pathlib import Path

sys.path.insert(0, sys.argv[1])
from services.agent.mcp import modules

modules.MODULES_DIR = Path(sys.argv[2])
skips = []
handler = logging.Handler()
handler.emit = lambda record: skips.append(record.getMessage())
modules.logger.addHandler(handler)
pool = eventlet.GreenPool(20)
results = list(pool.imap(lambda _i: modules.loaded_modules(), range(20)))
assert all(result is results[0] for result in results)
assert [module.slug for module in results[0]] == ["exampledata"], results[0]
assert len([text for text in skips if "was skipped" in text]) == 1, skips
print("ok")
"""


def test_greenlets_loading_at_once_share_one_set_under_eventlet(tmp_path):
    pytest.importorskip("eventlet", reason="eventlet is installed by the production installer")
    root = tmp_path / "mcp_connectors"
    write_module(root)
    _bad_module(root)
    script = tmp_path / "load_under_eventlet.py"
    script.write_text(_EVENTLET_LOAD, encoding="utf-8")
    done = subprocess.run(
        [sys.executable, str(script), str(ROOT), str(root)],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert done.returncode == 0 and done.stdout.strip().endswith("ok"), done.stderr[-2000:]


@pytest.mark.parametrize(
    "name", sorted(path.name for path in modules.MODULES_DIR.iterdir() if path.is_dir())
)
def test_every_module_in_the_repository_passes(name):
    module = validate_module(modules.MODULES_DIR / name)
    assert module.slug == name
    for server in module.servers:
        assert server.host == server.url.split("/")[2]
        if name not in modules.DEFAULT_ON_SLUGS:
            assert module.default_enabled is False


def test_the_repository_set_loads_without_a_skip():
    scan = modules.scan_modules()
    assert scan.skipped == ()
    assert modules.NSE_SLUG in {module.slug for module in scan.modules}


# ---------------------------------------------------------------------------
# NSE's module
# ---------------------------------------------------------------------------


class TestNseModule:
    @pytest.fixture
    def nse(self) -> modules.ConnectorModule:
        return validate_module(modules.MODULES_DIR / "nse")

    def test_it_is_on_by_default_with_no_logo_and_nses_terms(self, nse):
        assert nse.default_enabled is True
        assert nse.logo is None and nse.logo_notice == ""
        assert not any(
            path.name.startswith("logo") for path in (modules.MODULES_DIR / "nse").iterdir()
        )
        assert "informational and educational purposes" in nse.data_disclaimer
        assert (
            "not for real-time trading, commercial deployment, or training AI models"
            in nse.data_disclaimer
        )

    def test_its_two_servers_are_pinned_to_mcp_nseindia_in(self, nse):
        assert [(s.key, s.title, s.url) for s in nse.servers] == [
            ("nse_bhavcopy", "NSE bhavcopy", "https://mcp.nseindia.in/bhavcopy/cm/mcp"),
            ("nse_cm_market", "NSE cash market", "https://mcp.nseindia.in/cmmkt/mcp"),
        ]
        for server in nse.servers:
            assert server.host == "mcp.nseindia.in"
            assert server.transport == "streamable-http"
            assert server.auth == modules.ModuleAuth(kind="none")
            assert server.surfaces == {"chat", "chart", "voice"}

    def test_it_exposes_exactly_the_26_pinned_tools_all_read(self, nse):
        bhavcopy, cm_market = nse.servers
        assert [tool.name for tool in bhavcopy.tools] == NSE_BHAVCOPY_PINNED
        assert [tool.name for tool in cm_market.tools] == NSE_CM_PINNED
        assert all(tool.access == "read" for server in nse.servers for tool in server.tools)
        assert sum(len(server.tools) for server in nse.servers) == 26
        assert bhavcopy.write_tools == cm_market.write_tools == frozenset()

    def test_the_tools_nse_lists_beyond_the_26_are_hidden(self, nse):
        bhavcopy, cm_market = nse.servers
        assert bhavcopy.hidden_tools == NSE_BHAVCOPY_HIDDEN
        assert cm_market.hidden_tools == NSE_CM_HIDDEN
        for server in nse.servers:
            spec = McpServerSpec(**server.spec_kwargs())
            assert all(spec.offers(name) for name in server.tool_names)
            assert not any(spec.offers(name) for name in server.hidden_tools)
            assert not spec.offers(fakes.EXTRA_TOOL)

    def test_it_has_the_tight_limits(self, nse):
        for server in nse.servers:
            assert dict(server.limits) == {
                "connect_timeout_s": 3.0,
                "read_timeout_s": 8.0,
                "call_deadline_s": 12.0,
                "breaker_threshold": 2,
            }
            spec = McpServerSpec(**server.spec_kwargs())
            assert (spec.connect_timeout_s, spec.read_timeout_s, spec.call_deadline_s) == (3, 8, 12)
            assert spec.breaker_threshold == 2 and spec.max_retries == 1

    def test_every_example_gives_each_required_argument_nse_recorded(self, nse):
        recorded = {
            tool["name"]: tool
            for tools in modules.read_tools_fixture(modules.MODULES_DIR / "nse").values()
            for tool in tools
        }
        read_tools = set().union(*(server.read_tools for server in nse.servers))
        needing = {
            name for name in read_tools if connector_check.required_arguments(recorded[name])
        }
        assert needing <= set(nse.examples)
        for name, text in nse.examples.items():
            arguments = json.loads(text)
            assert set(connector_check.required_arguments(recorded[name])) <= set(arguments), name
            assert set(arguments) <= set(recorded[name]["inputSchema"]["properties"]), name

    def test_the_recorded_fixture_is_ascii(self):
        raw = (modules.MODULES_DIR / "nse" / "fixtures" / "tools_list.json").read_bytes()
        assert max(raw) < 128

    def test_the_27th_tool_and_the_hidden_ones_never_reach_the_server(self, nse):
        with fakes.FakeNseServer(listing="recorded", extra_tool=True, annotations="both") as fake:
            cm_market = nse.servers[1]
            client = McpClient(McpServerSpec(**cm_market.spec_kwargs()), post=fake.post)
            listed = [tool["name"] for tool in client.list_tools(refresh=True)]
            assert listed and set(listed) == cm_market.tool_names
            for name in (fakes.EXTRA_TOOL, "cm_get_market_wrap"):
                with pytest.raises(McpToolError):
                    client.call_tool(name, {})
            assert fake.calls() == []


# ---------------------------------------------------------------------------
# The vendor's check script, against fakes
# ---------------------------------------------------------------------------


@pytest.fixture
def vendor_root(tmp_path):
    root = tmp_path / "mcp_connectors"
    write_module(root, examples={"get_fundamentals": {"symbol": "INFY"}})
    return root


def run_check(root: Path, fake, **kwargs: Any) -> tuple[bool, str]:
    out = io.StringIO()
    ok = connector_check.check_module(
        kwargs.pop("slug", SLUG), root=root, post=fake.post, out=out, **kwargs
    )
    return ok, out.getvalue()


def vendor_server(**knobs: Any):
    tools = [
        TOOL_SCHEMAS[name]
        for name in ("get_fundamentals", "get_corporate_actions", "create_price_alert")
    ]
    return fakes.FakeMcpServer({SERVER_PATH: tools}, **knobs)


class TestCheckScript:
    def test_it_passes_a_good_module_and_calls_each_read_tool_once(self, vendor_root):
        with vendor_server() as fake:
            ok, report = run_check(vendor_root, fake)
        assert ok, report
        assert "Result: PASS" in report
        assert "PASS  initialize" in report and "3 tools" in report
        assert "PASS  manifest" in report and "PASS  fixture" in report
        assert "SKIP  create_price_alert" in report
        assert fake.calls() == ["get_fundamentals", "get_corporate_actions"]
        calls = [r["params"] for r in fake.requests if r["method"] == "tools/call"]
        assert calls[0]["arguments"] == {"symbol": "INFY"} and calls[1]["arguments"] == {}
        assert {r["path"] for r in fake.requests} == {SERVER_PATH}

    def test_it_fails_when_the_server_lists_a_tool_the_manifest_does_not(self, vendor_root):
        tools = [TOOL_SCHEMAS[name] for name in TOOL_SCHEMAS] + [tool_schema("admin_purge")]
        with fakes.FakeMcpServer({SERVER_PATH: tools}) as fake:
            ok, report = run_check(vendor_root, fake)
        assert not ok
        assert "FAIL  manifest" in report and "admin_purge" in report
        assert report.rstrip().endswith("Result: FAIL")

    def test_it_fails_with_a_sentence_when_the_server_is_down(self, vendor_root):
        with vendor_server(mode="http_500") as fake:
            ok, report = run_check(vendor_root, fake)
        assert not ok
        assert (
            "FAIL  initialize and tools/list" in report and "is not answering right now" in report
        )
        assert "HTTP" not in report and "500" not in report

    def test_a_tool_error_fails_that_call_and_shows_what_the_server_said(self, vendor_root):
        with vendor_server(mode="tool_error") as fake:
            ok, report = run_check(vendor_root, fake)
        assert not ok
        assert "FAIL  get_fundamentals" in report and "No data for that symbol." in report

    def test_a_hanging_tool_costs_at_most_one_call_deadline(self, tmp_path):
        root = tmp_path / "mcp_connectors"
        limits = {
            "connect_timeout_s": 1,
            "read_timeout_s": 1,
            "call_deadline_s": 2,
            "max_retries": 0,
        }
        write_module(
            root,
            manifest(servers=[server_entry(limits=limits)]),
            examples={"get_fundamentals": {"symbol": "INFY"}},
        )
        with vendor_server(mode="hang", hang_s=20) as fake:
            started = time.monotonic()
            ok, report = run_check(root, fake)
            elapsed = time.monotonic() - started
        assert not ok
        assert "FAIL  get_fundamentals" in report and "took too long" in report
        assert elapsed < 2 * limits["call_deadline_s"] + 3

    def test_a_redirect_is_not_followed(self, vendor_root):
        with vendor_server(mode="redirect") as fake:
            ok, report = run_check(vendor_root, fake)
        assert not ok and "FAIL  initialize and tools/list" in report

    def test_an_invalid_module_fails_before_any_request(self, tmp_path):
        root = tmp_path / "mcp_connectors"
        write_module(root, manifest(default_enabled=True))
        with vendor_server() as fake:
            ok, report = run_check(root, fake)
        assert not ok and "FAIL  validation" in report and "default_enabled must be false" in report
        assert fake.requests == []

    def test_record_writes_the_fixture_then_the_module_passes(self, tmp_path):
        root = tmp_path / "mcp_connectors"
        folder = write_module(root, fixture=False)
        with vendor_server() as fake:
            ok, report = run_check(root, fake, record=True)
        assert ok, report
        assert "PASS  record" in report and "the module passes with the recorded fixture" in report
        recorded = json.loads((folder / "fixtures" / "tools_list.json").read_text(encoding="utf-8"))
        assert [tool["name"] for tool in recorded[SERVER_KEY]["tools"]] == list(TOOL_SCHEMAS)
        assert (
            recorded[SERVER_KEY]["tools"][0]["description"]
            == TOOL_SCHEMAS["get_fundamentals"]["description"]
        )
        assert validate_module(folder).slug == SLUG

    def test_record_writes_nothing_when_the_server_lists_an_unknown_tool(self, tmp_path):
        root = tmp_path / "mcp_connectors"
        folder = write_module(root, fixture=False)
        tools = list(TOOL_SCHEMAS.values()) + [tool_schema("admin_purge")]
        with fakes.FakeMcpServer({SERVER_PATH: tools}) as fake:
            ok, _report = run_check(root, fake, record=True)
        assert not ok
        assert not (folder / "fixtures" / "tools_list.json").exists()

    def test_the_header_value_is_sent_and_never_printed_or_recorded(self, tmp_path, monkeypatch):
        root = tmp_path / "mcp_connectors"
        folder = write_module(
            root, manifest(servers=[server_entry(auth=dict(HEADER_AUTH))]), fixture=False
        )
        monkeypatch.setenv(connector_check.HEADER_ENV, HEADER_VALUE)
        out = io.StringIO()
        with vendor_server(require_header=("X-API-Key", HEADER_VALUE), echo_header=True) as fake:
            status = connector_check.main([SLUG, "--record"], root=root, post=fake.post, out=out)
            sent = [r["headers"].get("X-API-Key") for r in fake.requests]
        assert status == connector_check.EXIT_PASS, out.getvalue()
        assert sent and set(sent) == {HEADER_VALUE}
        assert HEADER_VALUE not in out.getvalue()
        assert "the key appeared in a tool description and was replaced" in out.getvalue()
        recorded = (folder / "fixtures" / "tools_list.json").read_text(encoding="utf-8")
        assert HEADER_VALUE not in recorded and "[hidden]" in recorded

    def test_a_missing_key_stops_before_connecting(self, tmp_path, monkeypatch):
        root = tmp_path / "mcp_connectors"
        write_module(root, manifest(servers=[server_entry(auth=dict(HEADER_AUTH))]))
        monkeypatch.delenv(connector_check.HEADER_ENV, raising=False)
        out = io.StringIO()
        with vendor_server() as fake:
            status = connector_check.main(
                [SLUG], root=root, post=fake.post, out=out, ask=lambda _prompt: ""
            )
        assert status == connector_check.EXIT_USAGE
        assert fake.requests == []

    def test_the_key_can_be_typed_with_hidden_input(self, tmp_path, monkeypatch):
        root = tmp_path / "mcp_connectors"
        write_module(root, manifest(servers=[server_entry(auth=dict(HEADER_AUTH))]))
        monkeypatch.delenv(connector_check.HEADER_ENV, raising=False)
        out = io.StringIO()
        with vendor_server(require_header=("X-API-Key", HEADER_VALUE)) as fake:
            status = connector_check.main(
                [SLUG], root=root, post=fake.post, out=out, ask=lambda _prompt: HEADER_VALUE
            )
        assert status == connector_check.EXIT_PASS, out.getvalue()

    @pytest.mark.parametrize("slug", ["missing", "../exampledata", "."])
    def test_an_unknown_slug_is_a_usage_error(self, vendor_root, slug):
        out = io.StringIO()
        assert connector_check.main([slug], root=vendor_root, out=out) == connector_check.EXIT_USAGE

    def test_nse_passes_against_the_fake_nse_server(self):
        with fakes.FakeNseServer(listing="recorded") as fake:
            ok, report = run_check(modules.MODULES_DIR, fake, slug="nse")
            called = fake.calls()
        assert ok, report
        assert "25 tools, 12 of them hidden" in report and "18 tools, 5 of them hidden" in report
        assert sorted(called) == sorted(NSE_BHAVCOPY_PINNED + NSE_CM_PINNED)
        assert not set(called) & (NSE_BHAVCOPY_HIDDEN | NSE_CM_HIDDEN)

    def test_nse_fails_when_the_server_adds_a_27th_tool(self):
        with fakes.FakeNseServer(listing="recorded", extra_tool=True) as fake:
            ok, report = run_check(modules.MODULES_DIR, fake, slug="nse")
        assert not ok and fakes.EXTRA_TOOL in report

    def test_server_annotations_change_nothing(self):
        with fakes.FakeNseServer(listing="recorded", annotations="both") as fake:
            ok, report = run_check(modules.MODULES_DIR, fake, slug="nse")
        assert ok, report
        nse = validate_module(modules.MODULES_DIR / "nse")
        assert all(tool.access == "read" for server in nse.servers for tool in server.tools)


# ---------------------------------------------------------------------------
# The NSE probe, against the fake
# ---------------------------------------------------------------------------


class TestNseProbe:
    def test_it_prints_names_and_timings_and_never_the_data(self):
        out = io.StringIO()
        with fakes.FakeNseServer(
            listing="recorded", result_text='{"secret_data": "PRICE-ROWS"}'
        ) as fake:
            ok = nse_probe.probe(post=fake.post, out=out)
        report = out.getvalue()
        assert ok, report
        assert "PRICE-ROWS" not in report and "secret_data" not in report
        assert "get_52_week_high_low  pinned" in report and "force_gc  hidden" in report
        assert (
            "read call get_stock_history" in report and "read call nse_get_market_movers" in report
        )
        assert report.rstrip().endswith("result: PASS")

    def test_it_fails_on_a_tool_the_manifest_does_not_know(self):
        out = io.StringIO()
        with fakes.FakeNseServer(listing="recorded", extra_tool=True) as fake:
            ok = nse_probe.probe(post=fake.post, out=out)
        assert not ok
        assert f"{fakes.EXTRA_TOOL}  NOT IN THE MANIFEST" in out.getvalue()

    def test_it_fails_when_a_pinned_tool_is_gone(self):
        out = io.StringIO()
        with fakes.FakeNseServer(listing="pinned") as fake:
            ok = nse_probe.probe(post=fake.post, out=out)
        assert not ok and "force_gc  IN THE MANIFEST BUT NOT LISTED" in out.getvalue()

    def test_record_writes_a_fixture_the_module_accepts(self, tmp_path):
        root = tmp_path / "mcp_connectors"
        shutil.copytree(modules.MODULES_DIR / "nse", root / "nse")
        (root / "nse" / "fixtures" / "tools_list.json").unlink()
        with fakes.FakeNseServer(listing="recorded") as fake:
            assert nse_probe.probe(root=root, post=fake.post, record=True, out=io.StringIO())
        assert validate_module(root / "nse").slug == "nse"
        assert max((root / "nse" / "fixtures" / "tools_list.json").read_bytes()) < 128


def test_the_fake_server_lists_27_tools_when_asked():
    with fakes.FakeNseServer(extra_tool=True) as fake:
        total = sum(len(fake.listed_tools(path)) for path in fake.routes)
    assert total == 27


def test_the_fake_server_closes_its_threads():
    before = {thread.ident for thread in threading.enumerate()}
    with fakes.FakeNseServer(mode="hang", hang_s=30) as fake:
        nse = validate_module(modules.MODULES_DIR / "nse")
        spec = McpServerSpec(
            **dict(
                nse.servers[0].spec_kwargs(), read_timeout_s=0.5, call_deadline_s=1, max_retries=0
            )
        )
        with pytest.raises(McpTimedOut):
            McpClient(spec, post=fake.post).call_tool("get_52_week_high_low", {"symbol": "INFY"})
    left = [
        t for t in threading.enumerate() if t.ident not in before and t.name == "fake-mcp-server"
    ]
    assert not left
