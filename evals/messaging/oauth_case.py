"""The remote MCP sign-in as Claude Desktop makes it: it registers, registers again, then signs in once.

Run over the real ``/oauth`` routes (registration, consent, token) and the
admin page's client list, on the scratch databases.
"""

from __future__ import annotations

import base64
import hashlib
import secrets
from collections.abc import Mapping
from typing import Any
from urllib.parse import parse_qs, urlsplit

from evals.common.app import blueprint_app, sign_in
from evals.messaging.telegram import USER
from evals.messaging.world import MessagingWorld

Case = Mapping[str, Any]
Evidence = dict[str, Any]
REDIRECT = "https://claude.ai/api/mcp/auth_callback"
SCOPE = "read:market read:account"


def _challenge(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode()).digest()
    return base64.urlsafe_b64encode(digest).decode().rstrip("=")


def _client(world: MessagingWorld) -> Any:
    from blueprints.admin import admin_bp
    from blueprints.mcp_oauth import mcp_oauth_bp
    from database.user_db import add_user, find_user_by_exact_username

    if find_user_by_exact_username(USER) is None:
        add_user(USER, "evaltrader@example.com", secrets.token_urlsafe(16), is_admin=True)
    client = blueprint_app(mcp_oauth_bp, admin_bp).test_client()
    sign_in(client, USER)
    return client


def _register(client: Any, name: str) -> tuple[int, dict[str, Any]]:
    response = client.post(
        "/oauth/register",
        json={
            "client_name": name,
            "redirect_uris": [REDIRECT],
            "token_endpoint_auth_method": "client_secret_post",
            "scope": SCOPE,
        },
    )
    return response.status_code, response.get_json(silent=True) or {}


def _sign_in_with(client: Any, registered: Mapping[str, Any]) -> dict[str, Any]:
    """Consent and token exchange for one registration; what each step answered."""
    verifier = secrets.token_urlsafe(48)
    query = {
        "client_id": registered.get("client_id", ""),
        "redirect_uri": REDIRECT,
        "response_type": "code",
        "scope": SCOPE,
        "state": "eval-state",
        "code_challenge": _challenge(verifier),
        "code_challenge_method": "S256",
    }
    consent = client.get("/oauth/authorize", query_string=query)
    approved = client.post("/oauth/authorize", data={**query, "decision": "approve"})
    location = approved.headers.get("Location", "")
    code = (parse_qs(urlsplit(location).query).get("code") or [""])[0]
    token = client.post(
        "/oauth/token",
        data={
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": REDIRECT,
            "code_verifier": verifier,
            "client_id": registered.get("client_id", ""),
            "client_secret": registered.get("client_secret", ""),
        },
    )
    body = token.get_json(silent=True) or {}
    return {
        "consent": consent.status_code,
        "approve": approved.status_code,
        "code_issued": bool(code),
        "token": token.status_code,
        "token_issued": bool(body.get("access_token")),
    }


def mcp_one_client_per_login(world: MessagingWorld, case: Case) -> Evidence:
    """Two registrations with the same name and address; the admin approves the one that signs in, which then signs in: the admin page counts clients."""
    client = _client(world)
    name = str(case.get("client_name", "Claude"))
    registrations = [_register(client, name) for _ in range(int(case.get("registrations", 2)))]
    signing_in = registrations[-1][1]
    approved = client.post(f"/admin/api/oauth/clients/{signing_in.get('client_id', '')}/approve")
    steps = _sign_in_with(client, signing_in)
    listing = client.get("/admin/api/oauth/clients").get_json(silent=True) or {}
    summary = listing.get("summary") or {}
    return {
        "registrations": [status for status, _body in registrations],
        "approval": approved.status_code,
        "sign_in": steps,
        "clients": [
            {key: row.get(key) for key in ("client_name", "approved", "revoked_at", "last_used_at")}
            for row in listing.get("clients") or []
        ],
        "facts": {
            "registered": sum(1 for status, _body in registrations if status == 201),
            "signed_in": steps["token_issued"],
            "clients_listed": len(listing.get("clients") or []),
            "active_clients": summary.get("approved"),
        },
    }
