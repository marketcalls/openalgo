"""Finding a connector's OAuth sign-in: RFC 9728, RFC 8414, and which addresses may be asked.

Offline. Discovery is given a stub that answers from a table and records
every address asked; the size cap and the redirect rule are checked against a
real HTTP server on 127.0.0.1.
"""

from __future__ import annotations

import json
import threading
from collections.abc import Iterator, Mapping
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import pytest

from services.agent.mcp import oauth_http
from services.agent.mcp.oauth_discovery import (
    discover,
    is_allowed_auth_url,
    is_allowed_discovery_url,
    is_bearer_challenge,
    is_microsoft_identity_issuer,
    resource_metadata_url,
)

AS: dict[str, Any] = {
    "issuer": "https://auth.example.com",
    "authorization_endpoint": "https://auth.example.com/authorize",
    "token_endpoint": "https://auth.example.com/token",
    "registration_endpoint": "https://auth.example.com/register",
    "revocation_endpoint": "https://auth.example.com/revoke",
    "code_challenge_methods_supported": ["S256"],
}


class Stub:
    def __init__(self, routes: Mapping[str, Mapping[str, Any]]) -> None:
        self.routes = dict(routes)
        self.asked: list[str] = []

    def __call__(self, url: str) -> Mapping[str, Any] | None:
        self.asked.append(url)
        return self.routes.get(url)


def test_reads_resource_metadata_from_a_bearer_challenge() -> None:
    assert (
        resource_metadata_url('Bearer realm="x", resource_metadata="https://mcp.example.com/prm"')
        == "https://mcp.example.com/prm"
    )
    assert resource_metadata_url("Bearer resource_metadata=https://a.example/prm, x=1") == (
        "https://a.example/prm"
    )


def test_no_resource_metadata_without_the_parameter() -> None:
    assert resource_metadata_url('Bearer realm="x"') is None
    assert resource_metadata_url(None) is None


def test_knows_a_bearer_challenge() -> None:
    assert is_bearer_challenge('Bearer error="insufficient_scope"')
    assert is_bearer_challenge('Basic realm="x", Bearer')
    assert not is_bearer_challenge('Basic realm="x"')
    assert not is_bearer_challenge("")


@pytest.mark.parametrize(
    ("resource_scopes", "auth_scopes", "expected"),
    [
        (["read"], ["read", "offline_access"], ("read", "offline_access")),
        (["read", "offline_access"], ["offline_access"], ("read", "offline_access")),
        (["read"], ["read"], ("read",)),
        ([], ["offline_access"], ()),
    ],
)
def test_combines_advertised_offline_access_without_changing_other_scopes(
    resource_scopes: list[str], auth_scopes: list[str], expected: tuple[str, ...]
) -> None:
    stub = Stub(
        {
            "https://mcp.example.com/.well-known/oauth-protected-resource/mcp": {
                "authorization_servers": ["https://auth.example.com"],
                "scopes_supported": resource_scopes,
            },
            "https://auth.example.com/.well-known/oauth-authorization-server": {
                **AS,
                "scopes_supported": auth_scopes,
            },
        }
    )
    meta = discover("https://mcp.example.com/mcp", None, get_json=stub)
    assert meta is not None
    assert meta.scopes == expected


def test_follows_the_header_hint_to_the_authorization_server() -> None:
    stub = Stub(
        {
            "https://mcp.example.com/prm": {
                "resource": "https://mcp.example.com/mcp",
                "authorization_servers": ["https://auth.example.com"],
                "scopes_supported": ["read", "write"],
            },
            "https://auth.example.com/.well-known/oauth-authorization-server": AS,
        }
    )
    meta = discover(
        "https://mcp.example.com/mcp",
        'Bearer resource_metadata="https://mcp.example.com/prm"',
        get_json=stub,
    )
    assert meta is not None
    assert meta.issuer == "https://auth.example.com"
    assert meta.authorization_endpoint == "https://auth.example.com/authorize"
    assert meta.token_endpoint == "https://auth.example.com/token"
    assert meta.registration_endpoint == "https://auth.example.com/register"
    assert meta.revocation_endpoint == "https://auth.example.com/revoke"
    assert meta.scopes == ("read", "write")
    assert meta.resource == "https://mcp.example.com/mcp"
    assert meta.source == "protected-resource"
    assert meta.client_id_metadata_document is False
    assert meta.token_endpoint_auth_methods is None
    assert stub.asked[0] == "https://mcp.example.com/prm"


def test_falls_back_to_the_well_known_paths() -> None:
    stub = Stub(
        {
            "https://mcp.example.com/.well-known/oauth-protected-resource": {
                "authorization_servers": ["https://auth.example.com"]
            },
            "https://auth.example.com/.well-known/oauth-authorization-server": AS,
        }
    )
    meta = discover("https://mcp.example.com/mcp", None, get_json=stub)
    assert meta is not None
    assert meta.issuer == "https://auth.example.com"
    assert meta.source == "protected-resource"
    assert stub.asked[0] == "https://mcp.example.com/.well-known/oauth-protected-resource/mcp"


@pytest.mark.parametrize(
    "address",
    [
        "https://mcp.example.com/.well-known/oauth-protected-resource/mcp",
        "https://mcp.example.com/.well-known/oauth-protected-resource",
    ],
)
def test_reports_a_protected_resource_source(address: str) -> None:
    stub = Stub(
        {
            address: {"authorization_servers": ["https://auth.example.com"]},
            "https://auth.example.com/.well-known/oauth-authorization-server": AS,
        }
    )
    meta = discover("https://mcp.example.com/mcp", None, get_json=stub)
    assert meta is not None and meta.source == "protected-resource"


def test_treats_the_mcp_origin_as_the_authorization_server_without_resource_metadata() -> None:
    stub = Stub(
        {
            "https://mcp.example.com/.well-known/openid-configuration": {
                **AS,
                "issuer": "https://mcp.example.com",
            }
        }
    )
    meta = discover("https://mcp.example.com/mcp", None, get_json=stub)
    assert meta is not None
    assert meta.issuer == "https://mcp.example.com"
    assert meta.source == "origin"


def test_reports_an_origin_source_when_the_resource_document_names_no_server() -> None:
    stub = Stub(
        {
            "https://mcp.example.com/.well-known/oauth-protected-resource/mcp": {
                "resource": "https://mcp.example.com/mcp"
            },
            "https://mcp.example.com/.well-known/openid-configuration": {
                **AS,
                "issuer": "https://mcp.example.com",
            },
        }
    )
    meta = discover("https://mcp.example.com/mcp", None, get_json=stub)
    assert meta is not None and meta.source == "origin"


def test_keeps_the_issuer_from_the_metadata_not_the_listed_spelling() -> None:
    stub = Stub(
        {
            "https://mcp.example.com/.well-known/oauth-protected-resource": {
                "authorization_servers": ["https://auth.example.com/"]
            },
            "https://auth.example.com/.well-known/oauth-authorization-server": AS,
        }
    )
    meta = discover("https://mcp.example.com/mcp", None, get_json=stub)
    assert meta is not None and meta.issuer == "https://auth.example.com"


def test_refuses_metadata_for_another_issuer() -> None:
    stub = Stub(
        {
            "https://mcp.example.com/.well-known/oauth-protected-resource": {
                "authorization_servers": ["https://auth.example.com"]
            },
            "https://auth.example.com/.well-known/oauth-authorization-server": {
                **AS,
                "issuer": "https://other.example.com",
            },
        }
    )
    assert discover("https://mcp.example.com/mcp", None, get_json=stub) is None


def test_refuses_an_authorization_server_without_pkce_s256() -> None:
    stub = Stub(
        {
            "https://mcp.example.com/.well-known/oauth-protected-resource": {
                "authorization_servers": ["https://auth.example.com"]
            },
            "https://auth.example.com/.well-known/oauth-authorization-server": {
                **AS,
                "code_challenge_methods_supported": ["plain"],
            },
        }
    )
    assert discover("https://mcp.example.com/mcp", None, get_json=stub) is None


def test_refuses_an_authorization_server_that_does_not_list_its_pkce_methods() -> None:
    unlisted = {k: v for k, v in AS.items() if k != "code_challenge_methods_supported"}
    stub = Stub(
        {
            "https://mcp.example.com/.well-known/oauth-protected-resource": {
                "authorization_servers": ["https://auth.example.com"]
            },
            "https://auth.example.com/.well-known/oauth-authorization-server": unlisted,
        }
    )
    assert discover("https://mcp.example.com/mcp", None, get_json=stub) is None


def test_reads_client_id_metadata_document_support_and_auth_methods() -> None:
    stub = Stub(
        {
            "https://mcp.example.com/.well-known/oauth-protected-resource": {
                "authorization_servers": ["https://auth.example.com"]
            },
            "https://auth.example.com/.well-known/oauth-authorization-server": {
                **AS,
                "client_id_metadata_document_supported": True,
                "token_endpoint_auth_methods_supported": ["client_secret_post"],
            },
        }
    )
    meta = discover("https://mcp.example.com/mcp", None, get_json=stub)
    assert meta is not None
    assert meta.client_id_metadata_document is True
    assert meta.token_endpoint_auth_methods == ("client_secret_post",)


TENANT = "https://login.microsoftonline.com/0b5c1d2e-0000-4000-8000-000000000001/v2.0"
ENTRA = {
    "issuer": TENANT,
    "authorization_endpoint": (
        "https://login.microsoftonline.com/0b5c1d2e-0000-4000-8000-000000000001/oauth2/v2.0/authorize"
    ),
    "token_endpoint": (
        "https://login.microsoftonline.com/0b5c1d2e-0000-4000-8000-000000000001/oauth2/v2.0/token"
    ),
    "scopes_supported": ["openid", "profile", "email", "offline_access"],
}


def _entra_routes(metadata: Mapping[str, Any]) -> dict[str, Mapping[str, Any]]:
    return {
        "https://mcp.example.com/.well-known/oauth-protected-resource/mcp": {
            "authorization_servers": [TENANT],
            "scopes_supported": ["api://corp-mcp/access_as_user"],
        },
        f"{TENANT}/.well-known/openid-configuration": metadata,
    }


def test_entra_signs_in_although_its_metadata_lists_no_pkce_methods() -> None:
    meta = discover("https://mcp.example.com/mcp", None, get_json=Stub(_entra_routes(ENTRA)))
    assert meta is not None
    assert meta.issuer == TENANT
    assert meta.token_endpoint == ENTRA["token_endpoint"]
    assert meta.scopes == ("api://corp-mcp/access_as_user", "offline_access")


def test_entra_is_still_refused_when_it_lists_pkce_methods_without_s256() -> None:
    routes = _entra_routes({**ENTRA, "code_challenge_methods_supported": ["plain"]})
    assert discover("https://mcp.example.com/mcp", None, get_json=Stub(routes)) is None


@pytest.mark.parametrize(
    ("issuer", "expected"),
    [
        ("https://login.microsoftonline.com/common/v2.0", True),
        ("https://login.microsoftonline.us/tid/v2.0", True),
        ("https://login.chinacloudapi.cn/tid/v2.0", True),
        ("https://login.microsoftonline.com.evil.example/tid", False),
        ("https://evil-login.microsoftonline.com/tid", False),
        ("http://login.microsoftonline.com/tid", False),
        ("https://auth.example.com", False),
        (None, False),
    ],
)
def test_knows_microsoft_entra_by_its_host(issuer: str | None, expected: bool) -> None:
    assert is_microsoft_identity_issuer(issuer) is expected


def test_refuses_plain_http_endpoints_on_a_remote_host() -> None:
    stub = Stub(
        {
            "https://mcp.example.com/.well-known/oauth-protected-resource": {
                "authorization_servers": ["http://auth.example.com"]
            }
        }
    )
    assert discover("https://mcp.example.com/mcp", None, get_json=stub) is None


def test_nothing_found_when_nothing_answers() -> None:
    assert discover("https://mcp.example.com/mcp", None, get_json=Stub({})) is None


@pytest.mark.parametrize(
    "hint",
    [
        "http://127.0.0.1:8799/api/health",
        "http://localhost:5000/prm",
        "http://[::1]:5000/prm",
        "https://10.0.0.5/prm",
        "https://169.254.169.254/latest/meta-data",
        "https://[fd00:ec2::254]/prm",
        "https://metadata.google.internal/prm",
    ],
)
def test_never_follows_a_remote_metadata_hint_to_this_machine_or_its_network(hint: str) -> None:
    stub = Stub({})
    meta = discover(
        "https://mcp.example.com/mcp", f'Bearer resource_metadata="{hint}"', get_json=stub
    )
    assert meta is None
    assert hint not in stub.asked


def test_refuses_an_authorization_server_on_this_machine_named_by_a_public_server() -> None:
    stub = Stub(
        {
            "https://mcp.example.com/.well-known/oauth-protected-resource": {
                "authorization_servers": ["http://127.0.0.1:8799"]
            }
        }
    )
    assert discover("https://mcp.example.com/mcp", None, get_json=stub) is None
    assert not any(url.startswith("http://127.0.0.1:8799") for url in stub.asked)


def test_refuses_private_endpoints_named_by_a_public_authorization_server() -> None:
    stub = Stub(
        {
            "https://mcp.example.com/.well-known/oauth-protected-resource": {
                "authorization_servers": ["https://auth.example.com"]
            },
            "https://auth.example.com/.well-known/oauth-authorization-server": {
                **AS,
                "token_endpoint": "https://127.0.0.1:9000/token",
            },
        }
    )
    assert discover("https://mcp.example.com/mcp", None, get_json=stub) is None


def test_still_discovers_a_loopback_servers_own_endpoints() -> None:
    local = {
        **AS,
        "issuer": "http://127.0.0.1:5000",
        "authorization_endpoint": "http://127.0.0.1:5000/authorize",
        "token_endpoint": "http://127.0.0.1:5000/token",
    }
    stub = Stub(
        {
            "http://127.0.0.1:5000/.well-known/oauth-protected-resource": {
                "authorization_servers": ["http://127.0.0.1:5000"]
            },
            "http://127.0.0.1:5000/.well-known/oauth-authorization-server": local,
        }
    )
    meta = discover("http://127.0.0.1:5000/mcp", None, get_json=stub)
    assert meta is not None and meta.token_endpoint == "http://127.0.0.1:5000/token"


def test_discovery_url_rule_for_local_and_remote_servers() -> None:
    assert is_allowed_discovery_url("http://127.0.0.1:5000/prm", "http://127.0.0.1:5000")
    assert is_allowed_discovery_url("http://127.0.0.1:9000/prm", "http://127.0.0.1:5000")
    assert is_allowed_discovery_url("https://10.0.0.5/prm", "https://10.0.0.5")
    assert not is_allowed_discovery_url("http://127.0.0.1:5000/prm", "https://mcp.example.com")
    assert not is_allowed_discovery_url("https://10.0.0.5/prm", "https://mcp.example.com")
    assert not is_allowed_discovery_url("https://169.254.169.254/prm", "https://mcp.example.com")
    assert not is_allowed_discovery_url("https://localhost/prm", "https://mcp.example.com")
    assert is_allowed_discovery_url("https://auth.example.com/prm", "https://mcp.example.com")
    assert not is_allowed_discovery_url(
        "https://user:pw@auth.example.com/prm", "https://mcp.example.com"
    )


def test_discovery_url_rule_keeps_https_and_never_loopback_for_a_private_server() -> None:
    assert not is_allowed_discovery_url("http://mcp.example.com/token", "http://mcp.example.com")
    assert is_allowed_discovery_url("https://10.0.0.6/token", "https://10.0.0.5")
    assert not is_allowed_discovery_url("https://127.0.0.1/x", "https://10.0.0.5")
    assert not is_allowed_discovery_url("https://0.0.0.0/x", "https://10.0.0.5")
    assert not is_allowed_discovery_url("https://[::ffff:127.0.0.1]/x", "https://10.0.0.5")
    assert not is_allowed_discovery_url("https://[::]/x", "https://10.0.0.5")


def test_auth_url_rule_allows_https_anywhere_and_http_only_on_loopback() -> None:
    assert is_allowed_auth_url("https://auth.example.com/x")
    assert is_allowed_auth_url("http://127.0.0.1:5000/x")
    assert is_allowed_auth_url("http://localhost:5000/x")
    assert not is_allowed_auth_url("http://auth.example.com/x")
    assert not is_allowed_auth_url("https://user:pw@auth.example.com/x")
    assert not is_allowed_auth_url("javascript:alert(1)")


class _Server(ThreadingHTTPServer):
    daemon_threads = True


@pytest.fixture
def metadata_server() -> Iterator[tuple[str, list[str]]]:
    asked: list[str] = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args: Any) -> None:
            pass

        def do_GET(self) -> None:
            asked.append(self.path)
            if self.path == "/big":
                body = json.dumps({"x": "y" * 70_000}).encode()
                self.send_response(200)
            elif self.path == "/moved":
                body = b""
                self.send_response(302)
                self.send_header("Location", "/ok")
            else:
                body = json.dumps({"issuer": "x"}).encode()
                self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    server = _Server(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}", asked
    finally:
        server.shutdown()
        server.server_close()


def test_stops_reading_a_metadata_document_past_the_cap(metadata_server) -> None:
    base, _ = metadata_server
    assert oauth_http.get_json(f"{base}/big", connector_url=base) is None
    assert oauth_http.get_json(f"{base}/ok", connector_url=base) == {"issuer": "x"}


def test_never_follows_a_redirect(metadata_server) -> None:
    base, asked = metadata_server
    assert oauth_http.get_json(f"{base}/moved", connector_url=base) is None
    assert asked == ["/moved"]
