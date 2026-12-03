"""A synthetic Sign in with ChatGPT issuer on 127.0.0.1, and an in-memory store.

The issuer speaks the parts of OpenAI's flow ``services.agent.chatgpt_oauth``
uses: the authorize page (as :meth:`SyntheticIssuer.approve`, which plays the
trader's browser), the token endpoint for the authorization code and refresh
grants with PKCE and rotating refresh tokens, the JWKS, the OpenID
configuration and revocation. Under ``/v1`` it also answers the model list and
streamed Responses requests, accepting only access tokens it issued, and keeps
every inference request it saw. It has its own signing keys and never talks to
OpenAI. Knobs on the instance shape the next answers.
"""

from __future__ import annotations

import base64
import hashlib
import json
import secrets
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, urlencode, urlsplit

import jwt
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from jwt.algorithms import ECAlgorithm, RSAAlgorithm

DIRECT = "chatgpt.tokens.use.direct"
ALL_SCOPES = ["openid", "profile", "email", "offline_access", "resource.invoke", DIRECT]
ISSUED_CLIENT_ID = "app_issued_openalgo_1"
LIVE_MODELS = [
    {"slug": "gpt-5.4", "display_name": "GPT-5.4", "visibility": "list"},
    {"slug": "gpt-internal-preview", "display_name": "Internal", "visibility": "hide"},
    {"slug": "gpt-6.2-sol", "display_name": "GPT-6.2 Sol", "visibility": "list"},
]


def text_reply(text: str = "ok") -> list[dict[str, Any]]:
    """One Responses output: an assistant message."""
    return [
        {
            "type": "message",
            "id": "msg_" + secrets.token_hex(4),
            "role": "assistant",
            "status": "completed",
            "content": [{"type": "output_text", "text": text, "annotations": []}],
        }
    ]


def tool_call_reply(name: str, arguments: dict[str, Any]) -> list[dict[str, Any]]:
    """One Responses output: a function call."""
    return [
        {
            "type": "function_call",
            "id": "fc_" + secrets.token_hex(4),
            "call_id": "call_" + secrets.token_hex(4),
            "name": name,
            "arguments": json.dumps(arguments),
            "status": "completed",
        }
    ]


def _stream_events(model: str, output: list[dict[str, Any]]) -> list[dict[str, Any]]:
    created = {
        "id": "resp_" + secrets.token_hex(6),
        "object": "response",
        "created_at": int(time.time()),
        "status": "in_progress",
        "model": model,
        "output": [],
        "usage": None,
    }
    events: list[dict[str, Any]] = [{"type": "response.created", "response": created}]
    for index, item in enumerate(output):
        if item["type"] == "message":
            text = item["content"][0]["text"]
            events += [
                {
                    "type": "response.output_item.added",
                    "output_index": index,
                    "item": {**item, "status": "in_progress", "content": []},
                },
                {
                    "type": "response.output_text.delta",
                    "item_id": item["id"],
                    "output_index": index,
                    "content_index": 0,
                    "delta": text,
                },
                {"type": "response.output_item.done", "output_index": index, "item": item},
            ]
        else:
            events += [
                {
                    "type": "response.output_item.added",
                    "output_index": index,
                    "item": {**item, "status": "in_progress", "arguments": ""},
                },
                {
                    "type": "response.function_call_arguments.delta",
                    "item_id": item["id"],
                    "output_index": index,
                    "delta": item["arguments"],
                },
                {
                    "type": "response.function_call_arguments.done",
                    "item_id": item["id"],
                    "output_index": index,
                    "arguments": item["arguments"],
                },
                {"type": "response.output_item.done", "output_index": index, "item": item},
            ]
    usage = {
        "input_tokens": 12,
        "output_tokens": 3,
        "total_tokens": 15,
        "input_tokens_details": {"cached_tokens": 0},
        "output_tokens_details": {"reasoning_tokens": 0},
    }
    done = {**created, "status": "completed", "output": output, "usage": usage}
    events.append({"type": "response.completed", "response": done})
    for number, event in enumerate(events):
        event["sequence_number"] = number
    return events


def no_proxy_opener() -> urllib.request.OpenerDirector:
    return urllib.request.build_opener(urllib.request.ProxyHandler({}))


def browser_get(url: str, *, timeout: float = 10.0) -> tuple[int, str]:
    """What the trader's browser does with the callback URL."""
    try:
        with no_proxy_opener().open(url, timeout=timeout) as response:
            return response.status, response.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode("utf-8")


class MemoryStore:
    """Stands in for ``chatgpt_oauth._AgentDbStore``: the secret and settings in a dict."""

    def __init__(self) -> None:
        self.secret: str | None = None
        self.legacy = False
        self.settings: dict[str, str] = {}
        self.save_ok = True
        self.delete_ok = True
        self.saves = 0
        self.lock = threading.Lock()

    def load(self) -> str | None:
        with self.lock:
            return self.secret

    def save(self, text: str) -> bool:
        with self.lock:
            self.saves += 1
            if not self.save_ok:
                return False
            self.secret = text
            return True

    def delete(self) -> bool:
        with self.lock:
            if not self.delete_ok:
                return False
            existed = self.secret is not None
            self.secret = None
            return existed

    def present(self) -> bool:
        with self.lock:
            return self.secret is not None

    def legacy_present(self) -> bool:
        return self.legacy

    def delete_legacy(self) -> bool:
        existed, self.legacy = self.legacy, False
        return existed

    def get_setting(self, key: str) -> str | None:
        return self.settings.get(key)

    def set_setting(self, key: str, value: str) -> bool:
        self.settings[key] = value
        return True

    def delete_setting(self, key: str) -> bool:
        return self.settings.pop(key, None) is not None

    def release(self) -> None:
        return None

    def record(self) -> dict[str, Any] | None:
        text = self.load()
        return None if text is None else json.loads(text)

    def put(self, record: dict[str, Any] | None) -> None:
        with self.lock:
            self.secret = None if record is None else json.dumps(record)


@dataclass
class _Code:
    client_id: str
    redirect_uri: str
    challenge: str
    nonce: str
    subject: str
    email: str | None
    scopes: list[str]
    resource: str


@dataclass
class _Grant:
    client_id: str
    subject: str
    email: str | None
    scopes: list[str]
    used: bool = False


@dataclass
class Knobs:
    exchange_status: int | None = None
    exchange_error: str = "invalid_grant"
    exchange_scope: str | None = None
    exchange_omit_scope: bool = False
    exchange_subject: str | None = None
    exchange_nonce: str | None = None
    exchange_key: str = "rsa"
    exchange_audience: str | None = None
    refresh_status: int | None = None
    refresh_error: str = "invalid_grant"
    refresh_delay: float = 0.0
    refresh_key: str = "rsa"
    refresh_subject: str | None = None
    refresh_omit_id_token: bool = False
    refresh_scope: str | None = None
    refresh_expires_in: int = 3600
    refresh_earliest_refresh_at: float | None = None
    revoke_statuses: list[int] = field(default_factory=list)
    revocation_endpoint: str | None = None
    jwks_status: int = 200
    models_status: int = 200
    models_delay: float = 0.0
    models_body: dict[str, Any] | None = None
    responses_status: int | None = None
    responses_error: dict[str, Any] | None = None
    replies: list[list[dict[str, Any]]] = field(default_factory=list)


class SyntheticIssuer:
    """OpenAI's auth server, as far as the sign-in is concerned, on 127.0.0.1."""

    def __init__(self) -> None:
        self.rsa_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        self.ec_key = ec.generate_private_key(ec.SECP256R1())
        self.rogue_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        self.knobs = Knobs()
        self.codes: dict[str, _Code] = {}
        self.grants: dict[str, _Grant] = {}
        self.requests: list[tuple[str, str, dict[str, str]]] = []
        self.refresh_presented: list[str] = []
        self.revoked: list[dict[str, str]] = []
        self.access_tokens: set[str] = set()
        self.inference: list[dict[str, Any]] = []
        self.lock = threading.Lock()
        issuer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_args: Any) -> None:
                return None

            def _send(self, status: int, body: Any = None) -> None:
                data = b"" if body is None else json.dumps(body).encode("utf-8")
                self.send_response(status)
                if body is not None:
                    self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def _bearer_known(self) -> bool:
                header = self.headers.get("Authorization") or ""
                token = header.removeprefix("Bearer ")
                with issuer.lock:
                    return header.startswith("Bearer ") and token in issuer.access_tokens

            def _record_inference(self, body: Any) -> None:
                with issuer.lock:
                    issuer.inference.append(
                        {
                            "method": self.command,
                            "path": self.path,
                            "authorization": self.headers.get("Authorization"),
                            "body": body,
                        }
                    )

            def _models(self) -> None:
                self._record_inference(None)
                if issuer.knobs.models_delay:
                    time.sleep(issuer.knobs.models_delay)
                if not self._bearer_known():
                    self._send(401, {"detail": "Unauthorized"})
                elif issuer.knobs.models_status != 200:
                    self._send(issuer.knobs.models_status, {"detail": "Unavailable"})
                else:
                    self._send(200, issuer.knobs.models_body or {"models": LIVE_MODELS})

            def _responses(self, raw: bytes) -> None:
                body = json.loads(raw.decode("utf-8"))
                self._record_inference(body)
                if not self._bearer_known():
                    self._send(401, {"detail": "Unauthorized"})
                    return
                if issuer.knobs.responses_status is not None:
                    self._send(issuer.knobs.responses_status, issuer.knobs.responses_error)
                    return
                with issuer.lock:
                    output = issuer.knobs.replies.pop(0) if issuer.knobs.replies else text_reply()
                data = "".join(
                    f"event: {event['type']}\ndata: {json.dumps(event)}\n\n"
                    for event in _stream_events(str(body.get("model")), output)
                ).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self) -> None:
                issuer._log("GET", self.path, {})
                if self.path == "/v1/models":
                    self._models()
                elif self.path == "/.well-known/jwks.json":
                    if issuer.knobs.jwks_status != 200:
                        self._send(issuer.knobs.jwks_status, {"error": "unavailable"})
                        return
                    self._send(200, issuer.jwks())
                elif self.path == "/.well-known/openid-configuration":
                    self._send(
                        200,
                        {
                            "issuer": issuer.origin,
                            "jwks_uri": f"{issuer.origin}/.well-known/jwks.json",
                            "revocation_endpoint": issuer.knobs.revocation_endpoint
                            or f"{issuer.origin}/oauth/revoke",
                        },
                    )
                else:
                    self._send(404, {"error": "not_found"})

            def do_POST(self) -> None:
                length = int(self.headers.get("Content-Length") or 0)
                if self.path == "/v1/responses":
                    issuer._log("POST", self.path, {})
                    self._responses(self.rfile.read(length))
                    return
                raw = self.rfile.read(length).decode("utf-8")
                form = {key: values[0] for key, values in parse_qs(raw).items()}
                issuer._log("POST", self.path, form)
                if self.path == "/api/accounts/oauth/token":
                    status, body = issuer._token(form)
                    self._send(status, body)
                elif self.path == "/oauth/revoke":
                    with issuer.lock:
                        issuer.revoked.append(form)
                        status = (
                            issuer.knobs.revoke_statuses.pop(0)
                            if issuer.knobs.revoke_statuses
                            else 200
                        )
                    self._send(status)
                else:
                    self._send(404, {"error": "not_found"})

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.port = self.server.server_address[1]
        self.origin = f"http://127.0.0.1:{self.port}"
        self.thread = threading.Thread(
            target=self.server.serve_forever, name="synthetic-issuer", daemon=True
        )
        self.thread.start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()

    def _log(self, method: str, path: str, form: dict[str, str]) -> None:
        with self.lock:
            self.requests.append((method, path, form))

    def posts(self, path: str) -> list[dict[str, str]]:
        with self.lock:
            return [
                form for method, seen, form in self.requests if method == "POST" and seen == path
            ]

    def token_posts(self, grant_type: str) -> list[dict[str, str]]:
        return [
            form
            for form in self.posts("/api/accounts/oauth/token")
            if form.get("grant_type") == grant_type
        ]

    def jwks(self) -> dict[str, Any]:
        rsa_jwk = RSAAlgorithm.to_jwk(self.rsa_key.public_key(), as_dict=True)
        rsa_jwk.update(kid="rsa-1", alg="RS256", use="sig")
        ec_jwk = ECAlgorithm.to_jwk(self.ec_key.public_key(), as_dict=True)
        ec_jwk.update(kid="ec-1", alg="ES256", use="sig")
        return {"keys": [rsa_jwk, ec_jwk]}

    def id_token(
        self,
        *,
        client_id: str,
        subject: str,
        nonce: str | None = None,
        email: str | None = None,
        key: str = "rsa",
        issuer: str | None = None,
        lifetime: int = 3600,
        issued_ago: int = 0,
    ) -> str:
        now = int(time.time()) - issued_ago
        claims: dict[str, Any] = {
            "iss": issuer or self.origin,
            "aud": client_id,
            "sub": subject,
            "iat": now,
            "exp": now + lifetime,
        }
        if nonce is not None:
            claims["nonce"] = nonce
        if email is not None:
            claims["email"] = email
        if key == "ec":
            return jwt.encode(claims, self.ec_key, algorithm="ES256", headers={"kid": "ec-1"})
        if key == "rogue":
            return jwt.encode(claims, self.rogue_key, algorithm="RS256", headers={"kid": "rsa-1"})
        if key == "none":
            return jwt.encode(claims, None, algorithm="none", headers={"kid": "rsa-1"})
        return jwt.encode(claims, self.rsa_key, algorithm="RS256", headers={"kid": "rsa-1"})

    def access_token(self) -> str:
        """A new access token this issuer's ``/v1`` endpoints accept."""
        token = "at_" + secrets.token_urlsafe(24)
        with self.lock:
            self.access_tokens.add(token)
        return token

    def inference_requests(self, path: str) -> list[dict[str, Any]]:
        with self.lock:
            return [dict(seen) for seen in self.inference if seen["path"] == path]

    def _new_grant(self, client_id: str, subject: str, email: str | None, scopes: list[str]) -> str:
        token = "rt_" + secrets.token_urlsafe(24)
        self.grants[token] = _Grant(
            client_id=client_id, subject=subject, email=email, scopes=list(scopes)
        )
        return token

    def grant(
        self,
        *,
        client_id: str = ISSUED_CLIENT_ID,
        subject: str = "user-1",
        email: str | None = "trader@example.com",
        scopes: list[str] | None = None,
    ) -> str:
        with self.lock:
            return self._new_grant(client_id, subject, email, scopes or ALL_SCOPES)

    def _token(self, form: dict[str, str]) -> tuple[int, dict[str, Any]]:
        if form.get("resource") != f"{self.origin}/v1":
            return 400, {"error": "invalid_target"}
        grant_type = form.get("grant_type")
        if grant_type == "authorization_code":
            return self._exchange(form)
        if grant_type == "refresh_token":
            return self._refresh(form)
        return 400, {"error": "unsupported_grant_type"}

    def _exchange(self, form: dict[str, str]) -> tuple[int, dict[str, Any]]:
        knobs = self.knobs
        if knobs.exchange_status is not None:
            return knobs.exchange_status, {"error": knobs.exchange_error}
        with self.lock:
            code = self.codes.pop(form.get("code", ""), None)
        if code is None:
            return 400, {"error": "invalid_grant"}
        verifier = form.get("code_verifier", "")
        challenge = (
            base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
            .decode()
            .rstrip("=")
        )
        if (
            form.get("client_id") != code.client_id
            or form.get("redirect_uri") != code.redirect_uri
            or challenge != code.challenge
        ):
            return 400, {"error": "invalid_grant"}
        subject = knobs.exchange_subject or code.subject
        with self.lock:
            refresh = self._new_grant(code.client_id, subject, code.email, code.scopes)
        body: dict[str, Any] = {
            "access_token": self.access_token(),
            "refresh_token": refresh,
            "id_token": self.id_token(
                client_id=knobs.exchange_audience or code.client_id,
                subject=subject,
                nonce=knobs.exchange_nonce or code.nonce,
                email=code.email,
                key=knobs.exchange_key,
            ),
            "token_type": "Bearer",
            "expires_in": 3600,
        }
        if not knobs.exchange_omit_scope:
            body["scope"] = (
                knobs.exchange_scope if knobs.exchange_scope is not None else " ".join(code.scopes)
            )
        return 200, body

    def _refresh(self, form: dict[str, str]) -> tuple[int, dict[str, Any]]:
        knobs = self.knobs
        presented = form.get("refresh_token", "")
        with self.lock:
            self.refresh_presented.append(presented)
        if knobs.refresh_delay:
            time.sleep(knobs.refresh_delay)
        if knobs.refresh_status is not None:
            return knobs.refresh_status, {"error": knobs.refresh_error}
        with self.lock:
            grant = self.grants.get(presented)
            if grant is None or grant.client_id != form.get("client_id"):
                return 400, {"error": "invalid_grant"}
            if grant.used:
                return 400, {"error": "refresh_token_reused"}
            grant.used = True
            successor = self._new_grant(grant.client_id, grant.subject, grant.email, grant.scopes)
        body: dict[str, Any] = {
            "access_token": self.access_token(),
            "refresh_token": successor,
            "token_type": "Bearer",
            "expires_in": knobs.refresh_expires_in,
            "scope": knobs.refresh_scope
            if knobs.refresh_scope is not None
            else " ".join(grant.scopes),
        }
        if not knobs.refresh_omit_id_token:
            body["id_token"] = self.id_token(
                client_id=grant.client_id,
                subject=knobs.refresh_subject or grant.subject,
                email=grant.email,
                key=knobs.refresh_key,
            )
        if knobs.refresh_earliest_refresh_at is not None:
            body["earliest_refresh_at"] = knobs.refresh_earliest_refresh_at
        return 200, body

    def approve(
        self,
        authorize_url: str,
        *,
        subject: str = "user-1",
        email: str | None = "trader@example.com",
        scopes: list[str] | None = None,
        issue_client_id: str = ISSUED_CLIENT_ID,
        callback_client_id: str | None = "issued",
        deny: bool = False,
        state: str | None = None,
    ) -> str:
        """Play the trader on OpenAI's page; return the callback URL the browser is sent to."""
        parts = urlsplit(authorize_url)
        assert f"{parts.scheme}://{parts.netloc}" == self.origin, authorize_url
        assert parts.path == "/api/accounts/authorize", parts.path
        params = {key: values[0] for key, values in parse_qs(parts.query).items()}
        requested = params["client_id"]
        client_id = issue_client_id if requested == "dynamic_agent_client" else requested
        granted = list(ALL_SCOPES if scopes is None else scopes)
        query: dict[str, str] = {"state": state if state is not None else params["state"]}
        if deny:
            query["error"] = "access_denied"
        else:
            code = "code_" + secrets.token_urlsafe(24)
            with self.lock:
                self.codes[code] = _Code(
                    client_id=client_id,
                    redirect_uri=params["redirect_uri"],
                    challenge=params["code_challenge"],
                    nonce=params["nonce"],
                    subject=subject,
                    email=email,
                    scopes=granted,
                    resource=params["resource"],
                )
            query["code"] = code
            query["scope"] = " ".join(granted)
        if callback_client_id == "issued":
            query["client_id"] = client_id
        elif callback_client_id is not None:
            query["client_id"] = callback_client_id
        return f"{params['redirect_uri']}?{urlencode(query)}"

    def stored_record(
        self,
        *,
        client_id: str = ISSUED_CLIENT_ID,
        subject: str = "user-1",
        email: str | None = "trader@example.com",
        host_id: str = "urn:uuid:00000000-0000-4000-8000-000000000001",
        expires_in: float = 3600,
        scopes: list[str] | None = None,
        transferred: bool = False,
    ) -> dict[str, Any]:
        """A record as chatgpt_oauth stores it, with a refresh token this issuer knows."""
        scopes = list(scopes or ALL_SCOPES)
        refresh = self.grant(client_id=client_id, subject=subject, email=email, scopes=scopes)
        record: dict[str, Any] = {
            "client_id": client_id,
            "subject": subject,
            "host_id": host_id,
            "tokens": {
                "access": self.access_token(),
                "refresh": refresh,
                "id": self.id_token(client_id=client_id, subject=subject, email=email),
                "scopes": scopes,
                "expires_at": time.time() + expires_in,
            },
        }
        if email is not None:
            record["email"] = email
        if transferred:
            record["transferred"] = True
        return record

    def credential_file(
        self,
        *,
        client_id: str = ISSUED_CLIENT_ID,
        subject: str = "user-1",
        email: str | None = "trader@example.com",
        scopes: list[str] | None = None,
        key: str = "rsa",
        audience: str | None = None,
        saved_ago: int = 0,
    ) -> dict[str, Any]:
        """A credential record as the sign-in tool on another computer writes it.

        ``saved_ago`` seconds back dates the ID token and the access token, as
        for a record kept with ``--save`` and uploaded later.
        """
        scopes = list(scopes or ALL_SCOPES)
        refresh = self.grant(client_id=client_id, subject=subject, email=email, scopes=scopes)
        return {
            "client_id": client_id,
            "issuer": self.origin,
            "subject": subject,
            "id_token": self.id_token(
                client_id=audience or client_id,
                subject=subject,
                email=email,
                key=key,
                issued_ago=saved_ago,
            ),
            "access_token": self.access_token(),
            "refresh_token": refresh,
            "token_type": "Bearer",
            "scopes": scopes,
            "expires_at": time.time() + 3600 - saved_ago,
        }
