"""An MCP server with its own OAuth authorization server, on 127.0.0.1. Offline.

One real HTTP server answers both roles on one origin:

* ``POST /mcp``: streamable-HTTP MCP (``initialize``,
  ``notifications/initialized``, ``tools/list``, ``tools/call``). With
  ``oauth`` on, a request without a live bearer token gets a 401 whose
  ``WWW-Authenticate`` names the protected resource metadata. With
  ``api_key`` set, a request without ``X-Api-Key: <api_key>`` gets a 401.
* ``GET /.well-known/oauth-protected-resource[/mcp]`` (RFC 9728) and
  ``GET /.well-known/oauth-authorization-server`` (RFC 8414), only while
  ``metadata`` is on.
* ``GET /authorize``: checks the client, redirect URI and S256 challenge,
  then redirects to the redirect URI with a code (or ``access_denied``).
* ``POST /register`` (RFC 7591), ``POST /token`` and ``POST /revoke``.

With ``sdk_server`` on it is shaped like an authorization server built on the
MCP Python SDK (``mcp.server.auth``, 1.x): MCP at the origin's root, its
documents only at the root, the issuer and the resource listed with a
trailing slash, no scopes, ``client_secret_post`` and
``client_secret_basic`` but not ``none``, and a token endpoint that refuses a
request without ``client_id`` in the form and proves a client only by the
method it registered with.

Import it by path, since ``test/fixtures`` is not a package. Every request
is kept in ``requests`` as ``{"method", "path", "headers"}``. Knobs are
attributes that may be changed while it runs; see :class:`FakeOAuthServer`.
"""

from __future__ import annotations

import base64
import hashlib
import itertools
import json
import secrets
import threading
from collections.abc import Mapping
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, urlencode, urlsplit

TOOLS = [
    {
        "name": "generate_image",
        "description": "Make a picture.",
        "inputSchema": {"type": "object", "properties": {"prompt": {"type": "string"}}},
        "annotations": {"readOnlyHint": False},
    },
    {
        "name": "list_models",
        "description": "List the models.",
        "inputSchema": {"type": "object", "properties": {}},
        "annotations": {"readOnlyHint": True},
    },
]


Reply = tuple[int, Any, dict[str, str]]


def _reply(status: int, body: Any = None, headers: Mapping[str, str] | None = None) -> Reply:
    return status, body, dict(headers or {})


class _Server(ThreadingHTTPServer):
    daemon_threads = True

    def handle_error(self, request: Any, client_address: Any) -> None:
        pass


class FakeOAuthServer:
    """Knobs (attributes):

    - ``oauth``: the MCP endpoint wants a bearer token (default True).
    - ``metadata``: serve the well-known documents (default: ``oauth``).
    - ``api_key``: the MCP endpoint wants ``X-Api-Key`` with this value.
    - ``key_challenge``: the scheme its refusal of a missing key names
      (default ``ApiKey``), or empty to send no ``WWW-Authenticate``.
    - ``challenge``: the 401 names the resource metadata (default True).
    - ``refuse_status``: the status of a refusal at the MCP endpoint (401).
    - ``expires_in``: access token lifetime in seconds, or None for none.
    - ``issue_refresh``: hand out refresh tokens (default True).
    - ``rotate_refresh``: a refresh answers with a new refresh token.
    - ``no_registration``: advertise no registration endpoint.
    - ``client_id_metadata_document``: advertise CIMD support.
    - ``authorization_server``: the issuer its resource metadata names, for a
      server whose sign-in moved to another service (default: its own).
    - ``register_refusal``: ``(status, description or None, retry_after or None)``.
    - ``register_confidential``: registration issues a client secret.
    - ``token_auth_methods``: the advertised list, or None to leave it out.
    - ``deny``: the authorize page answers ``access_denied``.
    - ``return_iss``: add ``iss`` to the redirect; ``claim_issuer`` overrides it.
    - ``list_issuer_with_slash``: the metadata lists the issuer with a slash.
    - ``refresh_status``: answer every refresh with this status and
      ``refresh_error``.
    - ``before_token``: an Event the token endpoint waits for before answering.
    - ``offline_access``: the authorization server lists ``offline_access``.
    - ``client_credentials``: list the client credentials grant and issue
      access for it to a client with a secret.
    - ``browser``: offer a browser sign-in (default True); False leaves the
      authorize endpoint and PKCE out of the metadata.
    - ``client_credentials_status``: refuse every client credentials request
      with this status and ``invalid_client``.
    - ``sdk_server``: shaped like an MCP Python SDK authorization server; see
      the module docstring.
    - ``jwt_tokens``: issue access tokens shaped like a JWT.
    - ``token_status``: answer every code exchange with this status and
      ``token_error``.
    - ``token_body``: answer every code exchange with 200 and this body.
    - ``registration_names_method``: the registration answer names the
      client's ``token_endpoint_auth_method`` (default True).
    """

    def __init__(self, **knobs: Any) -> None:
        self.oauth: bool = knobs.pop("oauth", True)
        self.metadata: bool = knobs.pop("metadata", self.oauth)
        self.api_key: str | None = knobs.pop("api_key", None)
        self.key_challenge: str = knobs.pop("key_challenge", "ApiKey")
        self.challenge: bool = knobs.pop("challenge", True)
        self.refuse_status: int = knobs.pop("refuse_status", 401)
        self.expires_in: int | None = knobs.pop("expires_in", 3600)
        self.issue_refresh: bool = knobs.pop("issue_refresh", True)
        self.rotate_refresh: bool = knobs.pop("rotate_refresh", True)
        self.no_registration: bool = knobs.pop("no_registration", False)
        self.client_id_metadata_document: bool = knobs.pop("client_id_metadata_document", False)
        self.authorization_server: str | None = knobs.pop("authorization_server", None)
        self.register_refusal: tuple[int, str | None, str | None] | None = knobs.pop(
            "register_refusal", None
        )
        self.register_confidential: bool = knobs.pop("register_confidential", False)
        self.token_auth_methods: list[str] | None = knobs.pop("token_auth_methods", None)
        self.deny: bool = knobs.pop("deny", False)
        self.return_iss: bool = knobs.pop("return_iss", False)
        self.claim_issuer: str | None = knobs.pop("claim_issuer", None)
        self.list_issuer_with_slash: bool = knobs.pop("list_issuer_with_slash", False)
        self.refresh_status: int | None = knobs.pop("refresh_status", None)
        self.refresh_error: str = knobs.pop("refresh_error", "temporarily_unavailable")
        self.before_token: threading.Event | None = knobs.pop("before_token", None)
        self.offline_access: bool = knobs.pop("offline_access", True)
        self.client_credentials: bool = knobs.pop("client_credentials", False)
        self.browser: bool = knobs.pop("browser", True)
        self.client_credentials_status: int | None = knobs.pop("client_credentials_status", None)
        self.sdk_server: bool = knobs.pop("sdk_server", False)
        self.jwt_tokens: bool = knobs.pop("jwt_tokens", False)
        self.token_status: int | None = knobs.pop("token_status", None)
        self.token_error: dict[str, Any] = knobs.pop("token_error", {"error": "invalid_grant"})
        self.token_body: dict[str, Any] | None = knobs.pop("token_body", None)
        self.registration_names_method: bool = knobs.pop("registration_names_method", True)
        if self.sdk_server and self.token_auth_methods is None:
            self.token_auth_methods = ["client_secret_post", "client_secret_basic"]
        if knobs:
            raise TypeError(f"unknown knobs: {sorted(knobs)}")

        self.requests: list[dict[str, Any]] = []
        self.counts = {
            "register": 0,
            "token": 0,
            "refresh": 0,
            "revoke": 0,
            "tools": 0,
            "client_credentials": 0,
        }
        self.client_auths: list[str] = []
        self.registrations: list[dict[str, Any]] = []
        self.last_authorize: dict[str, str] = {}
        self.token_forms: list[dict[str, str]] = []
        self.revoked: list[str] = []
        self.bearers_seen: list[str] = []

        self._lock = threading.Lock()
        self._ids = itertools.count(1)
        self._clients: dict[str, dict[str, Any]] = {}
        self._codes: dict[str, dict[str, str]] = {}
        self._access: set[str] = set()
        self._refresh: dict[str, str] = {}
        self._spent_refresh: set[str] = set()

        self._server = _Server(("127.0.0.1", 0), self._handler())
        self.port = self._server.server_address[1]
        self.base = f"http://127.0.0.1:{self.port}"
        self.url = self.base if self.sdk_server else f"{self.base}/mcp"
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()

    def close(self) -> None:
        if self.before_token is not None:
            self.before_token.set()
        self._server.shutdown()
        self._server.server_close()

    def __enter__(self) -> FakeOAuthServer:
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()

    @property
    def issuer(self) -> str:
        return f"{self.base}/" if self.sdk_server else self.base

    def paths(self, method: str | None = None) -> list[str]:
        return [r["path"] for r in self.requests if method is None or r["method"] == method]

    def well_known_requests(self) -> list[str]:
        return [path for path in self.paths() if "/.well-known/" in path]

    def authorization_headers(self) -> list[str]:
        return [
            value
            for r in self.requests
            for name, value in r["headers"].items()
            if name.lower() == "authorization"
        ]

    def live_access_tokens(self) -> set[str]:
        with self._lock:
            return set(self._access)

    def expire_access_tokens(self) -> None:
        with self._lock:
            self._access.clear()

    def authorize(self, authorization_url: str) -> str:
        """Act as the browser on the authorize page; return the redirect it sends back to."""
        import httpx

        response = httpx.get(authorization_url, follow_redirects=False, timeout=5)
        assert response.status_code == 302, response.text
        return response.headers["location"]

    def _handler(self) -> type[BaseHTTPRequestHandler]:
        fake = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *_args: Any) -> None:
                pass

            def _body(self) -> bytes:
                length = int(self.headers.get("Content-Length") or 0)
                return self.rfile.read(length) if length else b""

            def _send(
                self, status: int, body: Any = None, headers: Mapping[str, str] | None = None
            ) -> None:
                data = b"" if body is None else json.dumps(body).encode("utf-8")
                self.send_response(status)
                for name, value in (headers or {}).items():
                    self.send_header(name, value)
                if body is not None:
                    self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def _record(self) -> None:
                with fake._lock:
                    fake.requests.append(
                        {
                            "method": self.command,
                            "path": urlsplit(self.path).path,
                            "headers": dict(self.headers.items()),
                        }
                    )

            def do_GET(self) -> None:
                self._record()
                self._send(*fake._get(urlsplit(self.path)))

            def do_POST(self) -> None:
                self._record()
                self._send(*fake._post(urlsplit(self.path).path, self.headers, self._body()))

        return Handler

    def _get(self, parts: Any) -> Reply:
        if self.sdk_server and parts.path == "/.well-known/oauth-protected-resource/mcp":
            return _reply(404)
        if parts.path.startswith("/.well-known/oauth-protected-resource"):
            return _reply(200, self._protected_resource()) if self.metadata else _reply(404)
        if parts.path == "/.well-known/oauth-authorization-server":
            return _reply(200, self._authorization_server()) if self.metadata else _reply(404)
        if parts.path == "/authorize":
            return self._authorize(parse_qs(parts.query))
        return _reply(404)

    def _post(self, path: str, headers: Any, body: bytes) -> Reply:
        if path == ("/" if self.sdk_server else "/mcp"):
            return self._mcp(headers, body)
        form = {k: v[0] for k, v in parse_qs(body.decode("utf-8")).items()}
        if path == "/register":
            return self._register(json.loads(body or b"{}"))
        if path == "/token":
            return self._token(headers, form)
        if path == "/revoke":
            self._client_of(headers, form)
            with self._lock:
                self.counts["revoke"] += 1
                self.revoked.append(form.get("token", ""))
            return _reply(200, {})
        return _reply(404)

    def _protected_resource(self) -> dict[str, Any]:
        if self.sdk_server:
            return {
                "resource": f"{self.base}/",
                "authorization_servers": [self.authorization_server or self.issuer],
                "scopes_supported": [],
                "bearer_methods_supported": ["header"],
            }
        return {
            "resource": self.url,
            "authorization_servers": [self.authorization_server or self.issuer],
            "scopes_supported": ["mcp:tools"],
        }

    def _authorization_server(self) -> dict[str, Any]:
        document: dict[str, Any] = {
            "issuer": self.issuer + ("/" if self.list_issuer_with_slash else ""),
            "authorization_endpoint": f"{self.base}/authorize",
            "token_endpoint": f"{self.base}/token",
            "revocation_endpoint": f"{self.base}/revoke",
            "code_challenge_methods_supported": ["S256"],
            "response_types_supported": ["code"],
            "scopes_supported": ["mcp:tools", *(["offline_access"] if self.offline_access else [])],
        }
        if not self.no_registration:
            document["registration_endpoint"] = f"{self.base}/register"
        if self.client_id_metadata_document:
            document["client_id_metadata_document_supported"] = True
        if self.token_auth_methods is not None:
            document["token_endpoint_auth_methods_supported"] = self.token_auth_methods
        if self.sdk_server:
            document["scopes_supported"] = []
            document["grant_types_supported"] = ["authorization_code", "refresh_token"]
            document.pop("revocation_endpoint")
        if self.client_credentials:
            grants = ["authorization_code", "refresh_token"] if self.browser else []
            document["grant_types_supported"] = [*grants, "client_credentials"]
        if not self.browser:
            document.pop("authorization_endpoint")
            document.pop("code_challenge_methods_supported")
        return document

    def _unauthorized(self, scheme: str = "Bearer") -> Reply:
        challenge = scheme
        if self.challenge and scheme == "Bearer":
            suffix = "" if self.sdk_server else "/mcp"
            metadata = f"{self.base}/.well-known/oauth-protected-resource{suffix}"
            challenge = f'Bearer resource_metadata="{metadata}"'
        return _reply(
            self.refuse_status,
            {"error": "unauthorized"},
            {"WWW-Authenticate": challenge} if challenge else {},
        )

    def _mcp(self, headers: Any, body: bytes) -> Reply:
        if self.api_key is not None and headers.get("X-Api-Key") != self.api_key:
            return self._unauthorized("Bearer" if self.metadata else self.key_challenge)
        if self.oauth:
            value = headers.get("Authorization") or ""
            token = value[7:] if value.startswith("Bearer ") else ""
            with self._lock:
                self.bearers_seen.append(token)
                live = token in self._access
            if not live:
                return self._unauthorized()
        message = json.loads(body or b"{}")
        method = message.get("method")
        request_id = message.get("id")
        if method == "initialize":
            return _reply(
                200,
                {
                    "jsonrpc": "2.0",
                    "id": request_id,
                    "result": {
                        "protocolVersion": "2025-06-18",
                        "capabilities": {"tools": {}},
                        "serverInfo": {"name": "fake-oauth-mcp", "version": "1"},
                    },
                },
                {"Mcp-Session-Id": "session-1"},
            )
        if method == "notifications/initialized":
            return _reply(202)
        if method == "tools/list":
            with self._lock:
                self.counts["tools"] += 1
            return _reply(200, {"jsonrpc": "2.0", "id": request_id, "result": {"tools": TOOLS}})
        if method == "tools/call":
            return _reply(
                200,
                {
                    "jsonrpc": "2.0",
                    "id": request_id,
                    "result": {"content": [{"type": "text", "text": "done"}]},
                },
            )
        return _reply(
            200, {"jsonrpc": "2.0", "id": request_id, "error": {"code": -32601, "message": "no"}}
        )

    def add_client(self, client_id: str, redirect_uri: str, secret: str | None = None) -> None:
        """A client the trader created at the service, as its console does."""
        client: dict[str, Any] = {"client_id": client_id, "redirect_uris": [redirect_uri]}
        if secret is not None:
            client["client_secret"] = secret
        with self._lock:
            self._clients[client_id] = client

    def _register(self, body: dict[str, Any]) -> Reply:
        with self._lock:
            self.counts["register"] += 1
            self.registrations.append(body)
        if self.register_refusal is not None:
            status, description, retry_after = self.register_refusal
            headers = {"Retry-After": retry_after} if retry_after else {}
            answer = {"error": "invalid_client_metadata"}
            if description is not None:
                answer["error_description"] = description
            return _reply(status, answer, headers)
        client_id = f"client-{next(self._ids)}"
        default_method = "client_secret_post" if self.sdk_server else "none"
        client: dict[str, Any] = {
            "client_id": client_id,
            "redirect_uris": body.get("redirect_uris") or [],
            "token_endpoint_auth_method": body.get("token_endpoint_auth_method") or default_method,
        }
        if self.register_confidential or client["token_endpoint_auth_method"] != "none":
            client["client_secret"] = secrets.token_urlsafe(24)
        with self._lock:
            self._clients[client_id] = client
        answer = dict(client)
        if not self.registration_names_method:
            answer.pop("token_endpoint_auth_method")
        return _reply(201, answer)

    def _authorize(self, query: dict[str, list[str]]) -> Reply:
        params = {k: v[0] for k, v in query.items()}
        with self._lock:
            self.last_authorize = params
            client = self._clients.get(params.get("client_id", ""))
        redirect = params.get("redirect_uri", "")
        if client is None or redirect not in client["redirect_uris"]:
            return _reply(400, {"error": "invalid_request"})
        if params.get("code_challenge_method") != "S256" or not params.get("code_challenge"):
            return _reply(400, {"error": "invalid_request"})
        answer: dict[str, str] = {"state": params.get("state", "")}
        if self.deny:
            answer["error"] = "access_denied"
        else:
            code = secrets.token_urlsafe(24)
            with self._lock:
                self._codes[code] = {
                    "client_id": client["client_id"],
                    "redirect_uri": redirect,
                    "challenge": params["code_challenge"],
                    "resource": params.get("resource", ""),
                }
            answer["code"] = code
        if self.claim_issuer is not None:
            answer["iss"] = self.claim_issuer
        elif self.return_iss:
            answer["iss"] = self.issuer + ("/" if self.list_issuer_with_slash else "")
        return _reply(302, None, {"Location": f"{redirect}?{urlencode(answer)}"})

    def _sdk_client_of(self, headers: Any, form: dict[str, str]) -> dict | None:
        """The MCP Python SDK's ``ClientAuthenticator``: ``client_id`` from the form, always."""
        with self._lock:
            client = self._clients.get(form.get("client_id", ""))
        if client is None:
            return None
        method = client["token_endpoint_auth_method"]
        value = headers.get("Authorization") or ""
        secret = None
        if method == "client_secret_basic":
            if not value.startswith("Basic "):
                return None
            from urllib.parse import unquote

            basic_id, _, secret = base64.b64decode(value[6:]).decode("utf-8").partition(":")
            if unquote(basic_id) != client["client_id"]:
                return None
            secret = unquote(secret)
        elif method == "client_secret_post":
            secret = form.get("client_secret")
        with self._lock:
            self.client_auths.append(method)
        if client.get("client_secret") and client["client_secret"] != secret:
            return None
        return client

    def _client_of(self, headers: Any, form: dict[str, str]) -> dict | None:
        if self.sdk_server:
            return self._sdk_client_of(headers, form)
        value = headers.get("Authorization") or ""
        if value.startswith("Basic "):
            raw = base64.b64decode(value[6:]).decode("utf-8")
            client_id, _, secret = raw.partition(":")
            from urllib.parse import unquote_plus

            client_id, secret = unquote_plus(client_id), unquote_plus(secret)
            method = "client_secret_basic"
        else:
            client_id = form.get("client_id", "")
            secret = form.get("client_secret", "")
            method = "client_secret_post" if secret else "none"
        with self._lock:
            self.client_auths.append(method)
            client = self._clients.get(client_id)
        if client is None:
            return None
        if client.get("client_secret") and client["client_secret"] != secret:
            return None
        return client

    def _access_token(self) -> str:
        if not self.jwt_tokens:
            return f"at-{secrets.token_urlsafe(24)}"
        parts = [
            {"alg": "RS256", "typ": "JWT"},
            {"sub": "trader", "aud": f"{self.base}/", "jti": secrets.token_hex(8)},
        ]
        encoded = [
            base64.urlsafe_b64encode(json.dumps(part).encode()).decode().rstrip("=")
            for part in parts
        ]
        signature = base64.urlsafe_b64encode(secrets.token_bytes(64)).decode().rstrip("=")
        return ".".join([*encoded, signature])

    def _issue(self, client_id: str) -> dict[str, Any]:
        access = self._access_token()
        answer: dict[str, Any] = {"access_token": access, "token_type": "Bearer"}
        with self._lock:
            self._access.add(access)
            if self.issue_refresh:
                refresh = f"rt-{secrets.token_urlsafe(24)}"
                self._refresh[refresh] = client_id
                answer["refresh_token"] = refresh
        if self.expires_in is not None:
            answer["expires_in"] = self.expires_in
        return answer

    def _token(self, headers: Any, form: dict[str, str]) -> Reply:
        with self._lock:
            self.token_forms.append(dict(form))
        if self.before_token is not None:
            self.before_token.wait(10)
        client = self._client_of(headers, form)
        if client is None:
            if self.sdk_server:
                refusal = {"error": "unauthorized_client", "error_description": "Missing client_id"}
                return _reply(401, refusal)
            return _reply(401, {"error": "invalid_client"})
        grant = form.get("grant_type")
        if grant == "authorization_code":
            with self._lock:
                self.counts["token"] += 1
                code = self._codes.pop(form.get("code", ""), None)
            if self.token_status is not None:
                return _reply(self.token_status, self.token_error)
            if self.token_body is not None:
                return _reply(200, self.token_body)
            verifier = form.get("code_verifier", "")
            digest = hashlib.sha256(verifier.encode("ascii")).digest()
            expected = base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")
            if (
                code is None
                or code["client_id"] != client["client_id"]
                or code["redirect_uri"] != form.get("redirect_uri")
                or code["challenge"] != expected
            ):
                return _reply(400, {"error": "invalid_grant"})
            return _reply(200, self._issue(client["client_id"]))
        if grant == "refresh_token":
            with self._lock:
                self.counts["refresh"] += 1
            if self.refresh_status is not None:
                return _reply(self.refresh_status, {"error": self.refresh_error})
            sent = form.get("refresh_token", "")
            with self._lock:
                owner = self._refresh.get(sent)
                replayed = sent in self._spent_refresh
            if owner != client["client_id"] or replayed:
                return _reply(400, {"error": "invalid_grant"})
            answer = self._issue(client["client_id"])
            with self._lock:
                if self.rotate_refresh:
                    self._spent_refresh.add(sent)
                    self._refresh.pop(sent, None)
                else:
                    self._refresh.pop(answer.get("refresh_token", ""), None)
                    answer["refresh_token"] = sent
            return _reply(200, answer)
        if grant == "client_credentials" and self.client_credentials:
            with self._lock:
                self.counts["client_credentials"] += 1
            if self.client_credentials_status is not None or not client.get("client_secret"):
                return _reply(
                    self.client_credentials_status or 401,
                    {"error": "invalid_client", "error_description": "Unknown client."},
                )
            answer = self._issue(client["client_id"])
            refresh = answer.pop("refresh_token", None)
            with self._lock:
                self._refresh.pop(refresh or "", None)
            return _reply(200, answer)
        return _reply(400, {"error": "unsupported_grant_type"})
