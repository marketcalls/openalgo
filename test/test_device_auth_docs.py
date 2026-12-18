"""Device sign-in's documentation says what the code does.

Plan task 27. Each changed page is read with ``encoding="utf-8"`` and checked
for the facts that must not drift from the code: the discovery path and the
endpoint paths, the 77 /api/v1 pairs and the five counts of the scope map, the
close codes, the admin page that holds the switches (and that no .env key does
any more), the 10-minute password check and the 90-day Trading period. Every link in docs/INDEX.md and on the changed pages
resolves, anchors included.
"""

import re
from datetime import timedelta
from pathlib import Path

import pytest
from flask import Flask

from blueprints import device_oauth
from services import device_auth_service as svc
from utils.device_auth import api_scope_map, client_ip, freshness, tokens
from utils.device_auth.scopes import READ_ACCOUNT, READ_MARKET, WRITE_ORDERS
from websocket_proxy import device_auth as ws_device_auth

ROOT = Path(__file__).resolve().parent.parent
DOCS = ROOT / "docs"
API = DOCS / "api" / "README.md"
WS_FORMAT = DOCS / "prompt" / "websockets-format.md"
WS_PRD = DOCS / "prd" / "websocket-proxy.md"
MCP_PRD = DOCS / "prd" / "remote-mcp.md"
GUIDE = DOCS / "userguide" / "device-sign-in.md"
INDEX = DOCS / "INDEX.md"
GUIDE_INDEX = DOCS / "userguide" / "README.md"
SAMPLE_ENV = ROOT / ".sample.env"
#: The .env keys of the first builds, gone since the admin page holds the settings.
RETIRED_KEYS = (
    "DEVICE_AUTH_ENABLED",
    "DEVICE_AUTH_WRITE_ENABLED",
    "DEVICE_AUTH_TRUSTED_PROXIES",
    "DEVICE_AUTH_CLIENT_IP_HEADER",
)
ADMIN_PAGE = "Admin → Device sign-in"
CHANGED = (API, WS_FORMAT, WS_PRD, MCP_PRD, GUIDE, INDEX, GUIDE_INDEX)


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _flat(text: str) -> str:
    """The text with line breaks and runs of spaces as single spaces."""
    return re.sub(r"\s+", " ", text)


def _device_routes() -> set[str]:
    app = Flask(__name__)
    app.register_blueprint(device_oauth.device_oauth_bp)
    app.register_blueprint(device_oauth.device_wellknown_bp)
    return {rule.rule for rule in app.url_map.iter_rules() if rule.endpoint != "static"}


def _scope_counts() -> dict[str, int]:
    values = list(api_scope_map.API_SCOPES.values())
    not_for_devices = api_scope_map.NOT_FOR_DEVICES - api_scope_map.RESTX_OWN_ROUTES
    return {
        "write": values.count(WRITE_ORDERS),
        "account": values.count(READ_ACCOUNT),
        "market": values.count(READ_MARKET),
        "any": values.count(api_scope_map.ANY_SCOPE),
        "not_for_devices": len(not_for_devices),
    }


# --- paths --------------------------------------------------------------------


def test_the_api_page_names_discovery_and_every_device_endpoint():
    text = _read(API)
    routes = _device_routes()
    assert routes == {
        "/.well-known/openalgo-device",
        "/oauth/device/code",
        "/oauth/device/token",
        "/oauth/device/revoke",
    }
    for route in routes:
        assert f"`{route}`" in text, route


# --- the scope map ------------------------------------------------------------


def test_the_api_page_states_the_scope_map_totals():
    counts = _scope_counts()
    total = sum(counts.values())
    assert total == 77
    assert counts == {"write": 17, "account": 17, "market": 25, "any": 1, "not_for_devices": 17}
    text = _flat(_read(API))
    assert f"**{total} method/path pairs**" in text
    assert (
        f"Trading (`write:orders`) {counts['write']}, Account (`read:account`) "
        f"{counts['account']}, Market data (`read:market`) {counts['market']}, any granted "
        f"permission {counts['any']} (`POST /api/v1/ping`), and {counts['not_for_devices']} "
        "not for devices"
    ) in text
    assert ("/api/v1/ping", "POST") in api_scope_map.API_SCOPES


def test_the_design_scope_map_sums_to_the_same_total():
    text = _flat(_read(DOCS / "prd" / "device-auth.md"))
    counts = _scope_counts()
    assert (
        f"{counts['write']} + {counts['account']} + {counts['market']} + {counts['any']} + "
        f"{counts['not_for_devices']} = {sum(counts.values())}"
    ) in text


# --- the live feed ------------------------------------------------------------


def test_the_close_codes_are_documented_with_their_reasons():
    codes = {
        ws_device_auth.CLOSE_EXPIRED,
        ws_device_auth.CLOSE_FAILED,
        ws_device_auth.CLOSE_SIGNED_OUT,
        ws_device_auth.CLOSE_TURNED_OFF,
    }
    assert {code for code, _ in codes} == {4401, 4403}
    server = _read(ROOT / "websocket_proxy" / "server.py")
    assert 'close(code=1012, reason="Broker credentials changed")' in server
    for path in (WS_FORMAT, WS_PRD):
        text = _read(path)
        for code, reason in codes:
            assert str(code) in text, (path.name, code)
            assert f"`{reason}`" in text, (path.name, reason)
    format_text = _read(WS_FORMAT)
    assert "| 1012 |" in format_text
    assert "| 4401 |" in format_text
    assert "| 4403 |" in format_text


def test_the_action_table_matches_the_proxy():
    text = _read(WS_FORMAT)
    for action in ws_device_auth.ACTION_SCOPES:
        if action == "auth":
            continue  # the alias of authenticate, named in the API-key section
        assert f"`{action}`" in text, action
    for line in text.splitlines():
        if line.startswith("| `subscribe`, `unsubscribe`, `unsubscribe_all` |"):
            assert "`read:market`" in line
        if line.startswith("| `subscribe_orders`, `unsubscribe_orders` |"):
            assert "`read:account`" in line
    assert "NOT_PERMITTED" in text
    assert ws_device_auth.OTHER_WAY in _flat(text)
    assert "reauthenticated" in text
    assert f"every {ws_device_auth.SWEEP_SECONDS} seconds" in _flat(_read(WS_PRD)).lower()


# --- switches and figures -----------------------------------------------------


def test_the_switches_are_on_the_admin_page_and_in_no_env_file():
    assert "DEVICE_AUTH_" not in _read(SAMPLE_ENV)
    guide = _flat(_read(GUIDE))
    assert "### Turning it on and off" in _read(GUIDE)
    assert f"**{ADMIN_PAGE}** (`/admin/device-sign-in`)" in guide
    for label in ("**Device sign-in**", "**Allow devices to trade**", "**Trusted proxies**"):
        assert label in guide, label
    assert "**Client IP header**" in guide
    assert "nothing needs a restart" in guide
    # The retired keys appear once, in the sentence that says they are ignored.
    assert "OpenAlgo ignores them and copies nothing from them; you may delete them." in guide
    for name in RETIRED_KEYS:
        assert guide.count(f"`{name}`") == 1, name
    design = _flat(_read(DOCS / "prd" / "device-auth.md"))
    assert "an old `.env` that still has them is ignored (nothing is imported from it)" in design
    assert "Devices get no API-key fallback" in design
    assert "offer the API key" not in design


def test_a_tunnel_is_set_up_with_the_header_the_warning_names():
    # The resolver's warning and the guide give the same setting for ngrok and cloudflared.
    assert "set Client IP header to X-Forwarded-For in Admin, Device sign-in, Advanced" in (
        client_ip._FIX
    )
    guide = _flat(_read(GUIDE))
    assert "**A tunnel: ngrok or cloudflared.**" in guide
    assert f"Set **Client IP header** to `X-Forwarded-For` in **{ADMIN_PAGE}**" in guide
    assert "NGROK_ALLOW" in guide


def test_the_ten_minute_check_and_the_ninety_day_trading_period():
    assert freshness.FRESH_SECONDS == 10 * 60
    assert svc.TRADING_GRANT_LIFETIME == timedelta(days=90)
    assert svc.REFRESH_TTL == timedelta(days=30)
    assert tokens.ACCESS_TTL == 900
    guide = _flat(_read(GUIDE))
    assert "within the last 10 minutes" in guide
    assert "**Trading lasts 90 days.**" in guide
    assert "After 30 days without use" in guide
    assert "The daily 03:00 logout never signs a device out" in guide
    api = _flat(_read(API))
    assert "15 minutes (900 s)" in api
    assert "90 days after its approval" in api
    assert "The daily 03:00 logout never signs a device out" in api


def test_remote_mcp_page_says_the_key_is_shared_and_the_tokens_are_not():
    text = _flat(_read(MCP_PRD))
    assert f"`iss` `{tokens.DEVICE_ISSUER}`" in text
    assert f"`aud` `{tokens.DEVICE_AUDIENCE}`" in text
    assert "signs device access tokens too" in text
    assert "ends MCP access tokens too" in text


# --- links --------------------------------------------------------------------

_LINK = re.compile(r"\]\((<[^>]+>|[^)\s]+)\)")


def _slug(heading: str) -> str:
    """GitHub's anchor for a heading."""
    text = heading.strip().lower()
    text = re.sub(r"[^\w\- ]", "", text)
    return text.replace(" ", "-")


def _anchors(path: Path) -> set[str]:
    found = set()
    in_code = False
    for line in _read(path).splitlines():
        if line.startswith("```"):
            in_code = not in_code
            continue
        if not in_code and line.startswith("#"):
            found.add(_slug(line.lstrip("#")))
    return found


def _links(path: Path):
    for raw in _LINK.findall(_read(path)):
        target = raw[1:-1] if raw.startswith("<") else raw
        if target.startswith(("http://", "https://", "mailto:")):
            continue
        yield target


@pytest.mark.parametrize("page", CHANGED, ids=lambda p: str(p.relative_to(ROOT)))
def test_every_link_on_the_changed_pages_resolves(page):
    for target in _links(page):
        file_part, _, anchor = target.partition("#")
        destination = (page.parent / file_part).resolve() if file_part else page
        assert destination.exists(), (page.name, target)
        if anchor and destination.suffix == ".md":
            assert anchor in _anchors(destination), (page.name, target)


def test_the_index_and_the_guide_list_the_device_page():
    assert "(userguide/device-sign-in.md)" in _read(INDEX)
    assert "(./device-sign-in.md)" in _read(GUIDE_INDEX)
