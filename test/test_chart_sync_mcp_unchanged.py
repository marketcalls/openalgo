"""Remote MCP stays exactly as it is (device-auth owner decision 11).

Chart sync changes no file of Remote MCP, adds no scope to MCP's
authorization-server metadata and registers no route where MCP's live. With
Charts grantable to devices, a device token holding ``read:charts`` is still
refused on ``/mcp``; an MCP access token on the chart sync routes is refused
in ``test_chart_sync_read_routes.py`` and ``test_chart_sync_instrument_route.py``.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest
from flask import Flask

from test.test_device_auth_tokens import oauth_store  # noqa: F401

ROOT = Path(__file__).resolve().parents[1]

MCP_FILES = (
    "utils/oauth_codes.py",
    "utils/oauth_keys.py",
    "utils/oauth_tokens.py",
    "database/oauth_db.py",
    "blueprints/mcp_http.py",
    "blueprints/mcp_oauth.py",
)


def _git(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", "-C", str(ROOT), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=60,
    )


def _merge_base() -> str | None:
    for main in ("main", "origin/main"):
        found = _git("merge-base", "HEAD", main)
        if found.returncode == 0 and found.stdout.strip():
            return found.stdout.strip()
    return None


def test_no_remote_mcp_file_differs_from_the_merge_base_with_main():
    if shutil.which("git") is None or _git("rev-parse", "--git-dir").returncode != 0:
        pytest.skip("not a git checkout")
    base = _merge_base()
    if base is None:
        pytest.skip("no main branch to compare with (a shallow clone)")
    for name in MCP_FILES:
        assert (ROOT / name).is_file(), name

    changed = _git("diff", "--quiet", base, "--", *MCP_FILES)

    assert changed.returncode == 0, _git("diff", "--stat", base, "--", *MCP_FILES).stdout


def test_mcp_discovery_still_lists_exactly_its_own_scopes(monkeypatch):
    from blueprints.mcp_oauth import mcp_wellknown_bp

    monkeypatch.setenv("MCP_PUBLIC_URL", "https://mcp.example.invalid")
    monkeypatch.delenv("MCP_OAUTH_WRITE_SCOPE_ENABLED", raising=False)
    app = Flask(__name__)
    app.register_blueprint(mcp_wellknown_bp)

    metadata = app.test_client().get("/.well-known/oauth-authorization-server").get_json()

    assert metadata["scopes_supported"] == ["read:market", "read:account", "write:orders"]
    assert "read:charts" not in metadata["scopes_supported"]

    monkeypatch.setenv("MCP_OAUTH_WRITE_SCOPE_ENABLED", "False")
    metadata = app.test_client().get("/.well-known/oauth-authorization-server").get_json()
    assert metadata["scopes_supported"] == ["read:market", "read:account"]


def test_chart_sync_adds_no_route_where_mcp_lives():
    from blueprints.chart_sync import chart_sync_bp

    app = Flask(__name__)
    app.secret_key = "x"
    app.register_blueprint(chart_sync_bp)
    rules = [
        rule.rule
        for rule in app.url_map.iter_rules()
        if rule.endpoint.startswith(f"{chart_sync_bp.name}.")
    ]

    assert rules
    for rule in rules:
        assert rule.startswith("/chart-sync/api/"), rule
        assert not rule.startswith(("/mcp", "/.well-known", "/oauth")), rule


def test_chart_sync_never_imports_remote_mcp():
    sources = [
        ROOT / "blueprints" / "chart_sync.py",
        ROOT / "services" / "chart_sync_service.py",
        ROOT / "database" / "chart_sync_db.py",
        ROOT / "utils" / "chart_sync" / "document.py",
        ROOT / "utils" / "chart_sync" / "credentials.py",
    ]
    for path in sources:
        text = path.read_text(encoding="utf-8")
        for module in (
            "oauth_codes",
            "oauth_keys",
            "oauth_tokens",
            "oauth_db",
            "mcp_http",
            "mcp_oauth",
        ):
            assert module not in text, f"{path.name} names {module}"


def test_a_device_token_with_charts_is_refused_on_mcp(oauth_store, monkeypatch, tmp_path):  # noqa: F811
    import blueprints.mcp_http as mcp_http
    from limiter import limiter
    from utils import oauth_tokens
    from utils.device_auth import tokens

    monkeypatch.setattr(mcp_http, "init_http_transport", lambda: None)
    monkeypatch.setattr(mcp_http, "_AUDIT_PATH", tmp_path / "mcp.jsonl")
    app = Flask(__name__)
    app.config["TESTING"] = True
    app.config["RATELIMIT_ENABLED"] = False
    limiter.init_app(app)
    app.register_blueprint(mcp_http.mcp_http_bp)
    client = app.test_client()
    ping = {"jsonrpc": "2.0", "id": 1, "method": "ping"}

    device_token, _, _ = tokens.issue_device_access_token(
        username="trader",
        client_id="openalgo-mobile",
        grant_public_id="gid-charts",
        scope="read:market read:charts",
    )
    with pytest.raises(oauth_tokens.AccessTokenError):
        oauth_tokens.verify_access_token(device_token)
    refused = client.post("/mcp", json=ping, headers={"Authorization": f"Bearer {device_token}"})
    assert refused.status_code == 401

    mcp_token, _, _ = oauth_tokens.issue_access_token(
        user_id=1, client_id="claude", scope="read:market"
    )
    ok = client.post("/mcp", json=ping, headers={"Authorization": f"Bearer {mcp_token}"})
    assert ok.status_code == 200
