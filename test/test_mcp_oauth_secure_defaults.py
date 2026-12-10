"""Remote MCP is safe when its two OAuth settings are missing (issue #2729).

With neither MCP_OAUTH_REQUIRE_APPROVAL nor MCP_OAUTH_WRITE_SCOPE_ENABLED set,
a new connector waits for the admin's approval and order placement is off. A
connector registered by someone else, under any name, with a sign-in address on
their own site, is otherwise one click on Approve away from a token that can
trade. These tests run the real endpoints: registration, the consent page,
/oauth/token and /mcp.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import secrets
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from urllib.parse import parse_qs, urlencode, urlparse

import pytest
from flask import Flask
from flask.testing import FlaskClient
from flask_wtf.csrf import CSRFProtect
from werkzeug.test import TestResponse

from database import oauth_db
from utils import mcp_oauth_policy, oauth_keys, oauth_tokens

ROOT = Path(__file__).resolve().parents[1]
PUBLIC_URL = "https://openalgo.example.com"
CLAUDE_CALLBACK = "https://claude.ai/api/mcp/auth_callback"
CHATGPT_CALLBACK = "https://chatgpt.com/connector_platform_oauth_redirect"
LOOKALIKE_CALLBACK = "https://claude-connector.example.net/callback"
READ = "read:market read:account"
READ_AND_ORDERS = "read:market read:account write:orders"
CSRF_FIELD = re.compile(r'name="csrf_token" value="([^"]+)"')
BROWSER_ACCEPT = "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"
APPROVAL = "MCP_OAUTH_REQUIRE_APPROVAL"
ORDERS = "MCP_OAUTH_WRITE_SCOPE_ENABLED"


@dataclass
class _Trader:
    id: int = 1
    username: str = "trader"

    def is_totp_required_for(self, purpose: str) -> bool:
        return False


class _Server:
    def __init__(self, client: FlaskClient, tool_calls: list[dict[str, Any]]) -> None:
        self.client = client
        self.tool_calls = tool_calls

    def register(
        self,
        *,
        name: str = "Claude",
        callbacks: tuple[str, ...] = (CLAUDE_CALLBACK,),
        scope: str = READ,
    ) -> TestResponse:
        return self.client.post(
            f"{PUBLIC_URL}/oauth/register",
            json={"client_name": name, "redirect_uris": list(callbacks), "scope": scope},
        )

    def registered(self, **kwargs: Any) -> dict[str, Any]:
        reply = self.register(**kwargs)
        assert reply.status_code == 201, reply.get_data(as_text=True)
        body: dict[str, Any] = reply.get_json()
        return body

    def authorize(
        self, client_id: str, *, scope: str = READ, verifier: str = "", **headers: str
    ) -> tuple[TestResponse, dict[str, str], str]:
        challenge = (
            base64.urlsafe_b64encode(hashlib.sha256((verifier or "x" * 48).encode()).digest())
            .rstrip(b"=")
            .decode()
        )
        params = {
            "response_type": "code",
            "client_id": client_id,
            "redirect_uri": CLAUDE_CALLBACK,
            "scope": scope,
            "state": secrets.token_urlsafe(16),
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        }
        url = f"{PUBLIC_URL}/oauth/authorize?{urlencode(params)}"
        return self.client.get(url, headers=headers), params, url

    def sign_in(self, registration: dict[str, Any], *, scope: str = READ) -> dict[str, Any]:
        verifier = secrets.token_urlsafe(48)
        page, params, url = self.authorize(
            registration["client_id"], scope=scope, verifier=verifier
        )
        assert page.status_code == 200, page.get_data(as_text=True)
        csrf = CSRF_FIELD.search(page.get_data(as_text=True))
        assert csrf is not None
        form = {**params, "csrf_token": csrf.group(1), "decision": "approve"}
        approved = self.client.post(
            f"{PUBLIC_URL}/oauth/authorize", data=form, headers={"Referer": url}
        )
        assert approved.status_code == 302, approved.get_data(as_text=True)
        code = parse_qs(urlparse(approved.headers["Location"]).query)["code"][0]
        reply = self.client.post(
            f"{PUBLIC_URL}/oauth/token",
            data={
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": CLAUDE_CALLBACK,
                "code_verifier": verifier,
            },
            auth=(registration["client_id"], registration["client_secret"]),
        )
        assert reply.status_code == 200, reply.get_data(as_text=True)
        tokens: dict[str, Any] = reply.get_json()
        return tokens

    def refresh(self, registration: dict[str, Any], refresh_token: str) -> TestResponse:
        return self.client.post(
            f"{PUBLIC_URL}/oauth/token",
            data={"grant_type": "refresh_token", "refresh_token": refresh_token},
            auth=(registration["client_id"], registration["client_secret"]),
        )

    def mcp(
        self, access_token: str, method: str, params: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        reply = self.client.post(
            f"{PUBLIC_URL}/mcp",
            json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}},
            headers={"Authorization": f"Bearer {access_token}"},
        )
        assert reply.status_code == 200, reply.get_data(as_text=True)
        body: dict[str, Any] = reply.get_json()
        return body

    def scopes_advertised(self) -> list[list[str]]:
        return [
            self.client.get(f"{PUBLIC_URL}{path}").get_json()["scopes_supported"]
            for path in (
                "/.well-known/oauth-authorization-server",
                "/.well-known/oauth-protected-resource",
            )
        ]


def _approved(client_id: str) -> bool:
    oauth_db.db_session.remove()
    row = oauth_db.get_client(client_id)
    assert row is not None
    return bool(row.approved)


def _approve(client_id: str) -> None:
    oauth_db.OAuthClient.query.filter_by(client_id=client_id).update({"approved": True})
    oauth_db.db_session.commit()


@pytest.fixture
def server(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[_Server]:
    import blueprints.mcp_http as mcp_http
    import blueprints.mcp_oauth as mcp_oauth
    import utils.mcp_tool_registry as registry
    import utils.session as session_utils
    from database.engine_factory import create_db_engine
    from limiter import limiter

    engine = create_db_engine(f"sqlite:///{tmp_path / 'oauth.db'}")
    original_bind = oauth_db.db_session.session_factory.kw.get("bind")
    oauth_db.db_session.remove()
    oauth_db.db_session.configure(bind=engine)
    oauth_db.Base.metadata.create_all(bind=engine)
    monkeypatch.setattr(oauth_keys, "KEYS_DIR", tmp_path / "keys")
    monkeypatch.setenv("MCP_PUBLIC_URL", PUBLIC_URL)
    monkeypatch.delenv(APPROVAL, raising=False)
    monkeypatch.delenv(ORDERS, raising=False)
    monkeypatch.setattr(session_utils, "is_session_valid", lambda: True)
    trader = _Trader()
    monkeypatch.setattr(
        mcp_oauth,
        "find_user_by_exact_username",
        lambda username: trader if username == trader.username else None,
    )

    tool_calls: list[dict[str, Any]] = []

    def fake_tool(**arguments: Any) -> str:
        tool_calls.append(arguments)
        return "done"

    monkeypatch.setattr(mcp_http, "init_http_transport", lambda: None)
    monkeypatch.setattr(mcp_http, "_AUDIT_PATH", tmp_path / "mcp.jsonl")
    monkeypatch.setattr(mcp_http, "_scope_quota", {})
    monkeypatch.setattr(mcp_http, "_tool_calls_open", 0)
    monkeypatch.setattr(registry, "_load_mcpserver_module", lambda: None)
    monkeypatch.setattr(registry, "get_tool_callable", lambda name: fake_tool)

    app = Flask(__name__)
    app.secret_key = secrets.token_hex(32)
    app.config.update(TESTING=True, RATELIMIT_ENABLED=False)
    csrf = CSRFProtect(app)
    limiter.init_app(app)
    app.register_blueprint(mcp_oauth.mcp_oauth_bp)
    app.register_blueprint(mcp_oauth.mcp_wellknown_bp)
    app.register_blueprint(mcp_http.mcp_http_bp)
    for endpoint in (
        "mcp_oauth_bp.token_endpoint",
        "mcp_oauth_bp.revoke_endpoint",
        "mcp_oauth_bp.register_client",
        "mcp_http_bp.mcp_dispatch",
    ):
        csrf.exempt(app.view_functions[endpoint])

    client = app.test_client()
    with client.session_transaction(base_url=PUBLIC_URL) as signed_in:
        signed_in["user"] = trader.username
    yield _Server(client, tool_calls)
    oauth_db.db_session.remove()
    oauth_db.db_session.configure(bind=original_bind)
    engine.dispose()


# --- with neither key set ----------------------------------------------------


def test_with_neither_key_set_approval_is_required_and_orders_are_not_advertised(
    server: _Server,
) -> None:
    assert mcp_oauth_policy.approval_required() is True
    assert mcp_oauth_policy.order_placement_allowed() is False
    assert server.scopes_advertised() == [["read:market", "read:account"]] * 2


def test_a_new_connector_waits_for_approval(server: _Server) -> None:
    registration = server.registered()

    assert registration["status"] == "pending_approval"
    assert _approved(registration["client_id"]) is False


def test_a_pending_connector_is_refused_with_what_to_do_and_no_way_to_approve(
    server: _Server,
) -> None:
    lookalike = server.registered(callbacks=(LOOKALIKE_CALLBACK,))

    page, _, _ = server.authorize(lookalike["client_id"], Accept=BROWSER_ACCEPT)

    assert page.status_code == 403
    assert page.mimetype == "text/html"
    html = page.get_data(as_text=True)
    assert "waiting for approval" in html
    assert "If you added this connector yourself in the last few minutes" in html
    assert "Admin &gt; Remote MCP" in html
    assert "If you did not add it, ignore this link" in html
    assert "claude-connector.example.net" in html
    for control in ("<form", "<button", "<input", "<a ", "<script"):
        assert control not in html
    assert _approved(lookalike["client_id"]) is False


@pytest.mark.parametrize("accept", [{"Accept": "application/json"}, {"Accept": "*/*"}, {}])
def test_a_pending_connector_not_opened_in_a_browser_gets_the_same_guidance(
    server: _Server, accept: dict[str, str]
) -> None:
    registration = server.registered()

    reply, _, _ = server.authorize(registration["client_id"], **accept)

    assert reply.status_code == 403
    assert reply.get_json() == {
        "error": "unauthorized_client",
        "error_description": (
            "This connector is waiting for approval. If you added it yourself in the "
            "last few minutes, approve it under Admin > Remote MCP on your OpenAlgo "
            "dashboard and connect again. If you did not add it, ignore this link."
        ),
    }


def test_registering_for_order_placement_is_refused_while_it_is_off(server: _Server) -> None:
    reply = server.register(scope=READ_AND_ORDERS)

    assert reply.status_code == 400
    assert reply.get_json() == {
        "error": "invalid_scope",
        "error_description": "Unsupported scope: write:orders",
    }
    assert oauth_db.OAuthClient.query.count() == 0


def test_asking_an_approved_connector_for_order_placement_is_refused_while_it_is_off(
    server: _Server,
) -> None:
    registration = server.registered()
    _approve(registration["client_id"])

    reply, _, _ = server.authorize(registration["client_id"], scope=READ_AND_ORDERS)

    assert reply.status_code == 302
    query = parse_qs(urlparse(reply.headers["Location"]).query)
    assert query["error"] == ["invalid_scope"]
    assert query["error_description"] == ["Unsupported scope: write:orders"]


# --- explicit opt-in ---------------------------------------------------------


def test_approval_set_to_false_approves_new_connectors(
    server: _Server, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(APPROVAL, "False")

    registration = server.registered()
    page, _, _ = server.authorize(registration["client_id"])

    assert "status" not in registration
    assert _approved(registration["client_id"]) is True
    assert page.status_code == 200


def test_order_placement_set_to_true_grants_and_places_orders(
    server: _Server, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(APPROVAL, "False")
    monkeypatch.setenv(ORDERS, "True")

    registration = server.registered(scope=READ_AND_ORDERS)
    tokens = server.sign_in(registration, scope=READ_AND_ORDERS)
    placed = server.mcp(
        tokens["access_token"], "tools/call", {"name": "place_order", "arguments": {"quantity": 1}}
    )

    assert server.scopes_advertised() == [["read:market", "read:account", "write:orders"]] * 2
    assert "write:orders" in tokens["scope"].split()
    assert placed["result"]["content"][0]["text"] == "done"
    assert server.tool_calls == [{"quantity": 1}]


# --- a connector that connects again -----------------------------------------


def test_reconnecting_an_approved_connector_needs_no_second_approval(server: _Server) -> None:
    first = server.registered()
    _approve(first["client_id"])

    again = server.registered()
    page, _, _ = server.authorize(again["client_id"])

    assert "status" not in again
    assert page.status_code == 200


@pytest.mark.parametrize(
    ("name", "callbacks"),
    [
        ("Claude", (LOOKALIKE_CALLBACK,)),
        ("Claude", (CLAUDE_CALLBACK, LOOKALIKE_CALLBACK)),
        ("Claude helper", (CLAUDE_CALLBACK,)),
    ],
)
def test_a_lookalike_of_an_approved_connector_still_waits(
    server: _Server, name: str, callbacks: tuple[str, ...]
) -> None:
    _approve(server.registered()["client_id"])

    lookalike = server.registered(name=name, callbacks=callbacks)

    assert lookalike["status"] == "pending_approval"


def test_a_revoked_connector_lends_no_approval(server: _Server) -> None:
    first = server.registered()
    _approve(first["client_id"])
    oauth_db.revoke_client(first["client_id"], "admin_revoke")

    again = server.registered()

    assert again["status"] == "pending_approval"


# --- values that are not True or False ---------------------------------------


@pytest.mark.parametrize(
    ("value", "required"),
    [
        ("", True),
        ("yes", True),
        ("1", True),
        ("no", True),
        ("0", True),
        ("False", False),
        ("FALSE", False),
        (" false ", False),
        ("True", True),
    ],
)
def test_approval_turns_off_only_on_an_explicit_false(
    monkeypatch: pytest.MonkeyPatch, value: str, required: bool
) -> None:
    monkeypatch.setenv(APPROVAL, value)

    assert mcp_oauth_policy.approval_required() is required


@pytest.mark.parametrize(
    ("value", "allowed"),
    [
        ("", False),
        ("yes", False),
        ("1", False),
        ("on", False),
        ("False", False),
        ("True", True),
        ("TRUE", True),
        (" true ", True),
    ],
)
def test_order_placement_turns_on_only_on_an_explicit_true(
    monkeypatch: pytest.MonkeyPatch, value: str, allowed: bool
) -> None:
    monkeypatch.setenv(ORDERS, value)

    assert mcp_oauth_policy.order_placement_allowed() is allowed


# --- a connector already allowed to trade when order placement turns off -----


def _connected_with_orders(
    server: _Server, monkeypatch: pytest.MonkeyPatch
) -> tuple[dict[str, Any], dict[str, Any]]:
    """A connector signed in for orders on an install that allowed them."""
    monkeypatch.setenv(APPROVAL, "False")
    monkeypatch.setenv(ORDERS, "True")
    registration = server.registered(scope=READ_AND_ORDERS)
    tokens = server.sign_in(registration, scope=READ_AND_ORDERS)
    assert "write:orders" in tokens["scope"].split()
    return registration, tokens


def test_an_order_token_from_before_places_nothing_once_the_key_is_gone(
    server: _Server, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _, tokens = _connected_with_orders(server, monkeypatch)
    monkeypatch.delenv(ORDERS)

    refused = server.mcp(
        tokens["access_token"], "tools/call", {"name": "place_order", "arguments": {"quantity": 1}}
    )
    read = server.mcp(tokens["access_token"], "tools/call", {"name": "get_quote", "arguments": {}})
    listed = {
        tool["name"] for tool in server.mcp(tokens["access_token"], "tools/list")["result"]["tools"]
    }

    assert refused["error"]["message"] == "order_placement_off"
    assert refused["error"]["data"]["reason"] == mcp_oauth_policy.ORDER_PLACEMENT_OFF_MESSAGE
    assert read["result"]["content"][0]["text"] == "done"
    assert server.tool_calls == [{}]
    assert "get_quote" in listed
    assert not listed & {"place_order", "modify_order", "cancel_order", "cancel_all_orders"}
    audit = [
        json.loads(line)
        for line in (tmp_path / "mcp.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    assert [entry["outcome"] for entry in audit if entry["tool"] == "place_order"] == [
        "order_placement_off"
    ]


def test_an_order_connector_keeps_refreshing_without_orders_once_the_key_is_gone(
    server: _Server, monkeypatch: pytest.MonkeyPatch
) -> None:
    registration, tokens = _connected_with_orders(server, monkeypatch)
    monkeypatch.delenv(ORDERS)

    first = server.refresh(registration, tokens["refresh_token"])
    second = server.refresh(registration, first.get_json()["refresh_token"])

    for reply in (first, second):
        assert reply.status_code == 200, reply.get_data(as_text=True)
        body = reply.get_json()
        assert body["scope"] == "read:account read:market"
        assert oauth_tokens.verify_access_token(body["access_token"])["scope"] == body["scope"]


def test_turning_order_placement_back_on_restores_it_to_the_connector_that_had_it(
    server: _Server, monkeypatch: pytest.MonkeyPatch
) -> None:
    registration, tokens = _connected_with_orders(server, monkeypatch)
    monkeypatch.setenv(ORDERS, "False")
    off = server.refresh(registration, tokens["refresh_token"]).get_json()

    monkeypatch.setenv(ORDERS, "True")
    on = server.refresh(registration, off["refresh_token"]).get_json()

    assert "write:orders" not in off["scope"].split()
    assert on["scope"] == "read:account read:market write:orders"


# --- the admin page ----------------------------------------------------------


def _client_row(*redirect_uris: str) -> SimpleNamespace:
    return SimpleNamespace(
        client_id="c1",
        client_name="Claude",
        redirect_uris=json.dumps(list(redirect_uris)),
        scopes_requested=READ,
        client_secret_hash="hash",
        approved=False,
        approved_at=None,
        revoked_at=None,
        created_at=None,
        last_used_at=None,
    )


@pytest.mark.parametrize(
    ("redirect_uris", "hosts", "unknown"),
    [
        ((CLAUDE_CALLBACK,), ["claude.ai"], []),
        (("https://claude.com/api/mcp/auth_callback",), ["claude.com"], []),
        ((CHATGPT_CALLBACK,), ["chatgpt.com"], []),
        (("https://platform.openai.com/apps-manage/oauth",), ["platform.openai.com"], []),
        (("http://localhost:3118/callback",), ["localhost"], []),
        (("http://127.0.0.1:41000/callback",), ["127.0.0.1"], []),
        ((LOOKALIKE_CALLBACK,), ["claude-connector.example.net"], ["claude-connector.example.net"]),
        (
            ("https://claude.ai.example.net/cb",),
            ["claude.ai.example.net"],
            ["claude.ai.example.net"],
        ),
        (("https://notchatgpt.com/cb",), ["notchatgpt.com"], ["notchatgpt.com"]),
        (
            (CLAUDE_CALLBACK, LOOKALIKE_CALLBACK),
            ["claude-connector.example.net", "claude.ai"],
            ["claude-connector.example.net"],
        ),
    ],
)
def test_the_admin_page_flags_a_sign_in_address_that_is_not_a_known_ai_app(
    redirect_uris: tuple[str, ...], hosts: list[str], unknown: list[str]
) -> None:
    from blueprints import admin

    shown = admin._serialize_oauth_client(_client_row(*redirect_uris))

    assert shown["redirect_hosts"] == hosts
    assert shown["unknown_redirect_hosts"] == unknown


# --- one set of defaults -----------------------------------------------------


def _sample_env_value(key: str) -> str:
    text = (ROOT / ".sample.env").read_text(encoding="utf-8")
    found = re.findall(rf"(?m)^{key} = '([^']*)'\r?$", text)
    assert len(found) == 1, found
    return found[0]


def test_sample_env_the_code_and_the_admin_page_agree_on_the_defaults(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from blueprints import admin

    assert _sample_env_value(APPROVAL) == "True"
    assert _sample_env_value(ORDERS) == "False"
    assert mcp_oauth_policy.REQUIRE_APPROVAL_DEFAULT is True
    assert mcp_oauth_policy.WRITE_SCOPE_DEFAULT is False

    monkeypatch.delenv(APPROVAL, raising=False)
    monkeypatch.delenv(ORDERS, raising=False)
    missing = admin._mcp_settings_payload()
    monkeypatch.setenv(APPROVAL, _sample_env_value(APPROVAL))
    monkeypatch.setenv(ORDERS, _sample_env_value(ORDERS))
    from_sample = admin._mcp_settings_payload()

    for shown in (missing, from_sample):
        assert shown["require_approval"] is True
        assert shown["write_scope_enabled"] is False


def test_no_code_reads_the_two_settings_but_the_policy_module() -> None:
    reader = re.compile(
        r"(getenv|environ\.get|environ\[|_read_env_bool)\(?\s*[\"']MCP_OAUTH_(REQUIRE_APPROVAL|WRITE_SCOPE_ENABLED)"
    )
    skip = {"test", "frontend", "node_modules", ".venv", ".git", "docs", "tmp", "__pycache__"}
    readers = []
    for folder, subfolders, files in os.walk(ROOT):
        subfolders[:] = [name for name in subfolders if name not in skip]
        for name in files:
            path = Path(folder) / name
            if name.endswith(".py") and reader.search(
                path.read_text(encoding="utf-8", errors="replace")
            ):
                readers.append(path.relative_to(ROOT).as_posix())
    policy = (ROOT / "utils" / "mcp_oauth_policy.py").read_text(encoding="utf-8")

    assert readers == []
    assert 'REQUIRE_APPROVAL_KEY = "MCP_OAUTH_REQUIRE_APPROVAL"' in policy
    assert 'WRITE_SCOPE_KEY = "MCP_OAUTH_WRITE_SCOPE_ENABLED"' in policy


@pytest.mark.parametrize(
    "guide",
    [
        "docs/userguide/remote-mcp.md",
        "docs/installation-guidelines/getting-started/ubuntu-server-installation.md",
    ],
)
def test_the_guides_give_the_same_defaults(guide: str) -> None:
    text = (ROOT / guide).read_text(encoding="utf-8")

    assert re.search(r"`MCP_OAUTH_REQUIRE_APPROVAL`\s*\|\s*`True`", text)
    assert re.search(r"`MCP_OAUTH_WRITE_SCOPE_ENABLED`\s*\|\s*`False`", text)
