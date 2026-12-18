"""Finding a connector's OAuth sign-in: which server signs in, and where.

Security invariants
-------------------

* Discovery starts only from a 401 (or a 403 with a Bearer challenge) that the
  connector's own server sent. A server that never refuses is never asked for
  metadata.
* Only the connector's own origin (the address the trader saved) may be
  loopback, private or plain http. Every address a remote document names must
  be public https, so a server cannot aim OpenAlgo at this machine or its
  network. A loopback server may name another loopback port, and a private one
  another private host. A host written as a number in any form other than a
  plain address, such as ``127.1``, is refused. The names allowed here are
  checked again by the addresses they resolve to when each request connects
  (:mod:`services.agent.mcp.oauth_http`).
* Redirects are never followed, every document is capped at
  :data:`~services.agent.mcp.oauth_http.MAX_BODY_BYTES`, and metadata must be
  for the issuer it was fetched for.
"""

from __future__ import annotations

import ipaddress
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from functools import partial
from typing import Any
from urllib.parse import SplitResult, urlsplit, urlunsplit

from services.agent.mcp import oauth_http

__all__ = [
    "CLIENT_CREDENTIALS",
    "AuthMetadata",
    "GetJson",
    "discover",
    "is_allowed_auth_url",
    "is_allowed_discovery_url",
    "is_bearer_challenge",
    "is_microsoft_identity_issuer",
    "origin_of",
    "public_https_origin",
    "resource_metadata_url",
]

#: RFC 6749 section 4.4: an app gets its own access with its client ID and secret.
CLIENT_CREDENTIALS = "client_credentials"

#: ``get_json(url) -> dict | None``. Injected in tests.
GetJson = Callable[[str], Mapping[str, Any] | None]

SOURCE_PROTECTED_RESOURCE = "protected-resource"
SOURCE_ORIGIN = "origin"

_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
_DEFAULT_PORTS = {"http": 80, "https": 443}
_LOCAL_SUFFIX = re.compile(
    r"(?:^|\.)(?:localhost|local|internal|lan|home|ts\.net|invalid)$", re.IGNORECASE
)
_RESOURCE_METADATA = re.compile(
    r"resource_metadata\s*=\s*(?:\"([^\"]*)\"|([^\s,]+))", re.IGNORECASE
)
_BAD_HOST_CHARS = re.compile(r"[\s\x00-\x1f\x7f/\\?#@]")
_NUMBER_LABELS = re.compile(r"(?:0x[0-9a-f]*|[0-9]+)(?:\.(?:0x[0-9a-f]*|[0-9]+))*", re.IGNORECASE)
_MICROSOFT_IDENTITY_HOSTS = frozenset(
    {"login.microsoftonline.com", "login.microsoftonline.us", "login.chinacloudapi.cn"}
)


@dataclass(frozen=True)
class AuthMetadata:
    """How a connector's server signs in.

    Attributes:
        issuer: The authorization server, as its metadata names it. A
            callback's ``iss`` is compared with this (RFC 9207).
        authorization_endpoint: Where the browser signs in; empty when the
            server offers no browser sign-in OpenAlgo can use.
        token_endpoint: Where a code or a refresh token is exchanged.
        registration_endpoint: RFC 7591 dynamic registration, if offered.
        revocation_endpoint: RFC 7009 revocation, if offered.
        scopes: Scopes to ask for; empty to ask for none.
        client_id_metadata_document: The server signs in apps by a published
            client ID metadata document instead of registering them.
        token_endpoint_auth_methods: RFC 8414 ``token_endpoint_auth_methods_supported``;
            None when absent, which means ``client_secret_basic``.
        grant_types: RFC 8414 ``grant_types_supported``; None when absent,
            which means ``authorization_code`` and ``implicit``.
        resource: The connector URL, sent as the RFC 8707 ``resource``.
        source: ``protected-resource`` when an RFC 9728 document named the
            authorization server, ``origin`` when the server's own origin was
            assumed to be it.
    """

    issuer: str
    authorization_endpoint: str
    token_endpoint: str
    resource: str
    source: str
    registration_endpoint: str | None = None
    revocation_endpoint: str | None = None
    scopes: tuple[str, ...] = ()
    client_id_metadata_document: bool = False
    token_endpoint_auth_methods: tuple[str, ...] | None = None
    grant_types: tuple[str, ...] | None = None

    @property
    def browser(self) -> bool:
        """The server signs a person in in the browser, with PKCE."""
        return bool(self.authorization_endpoint)

    @property
    def client_credentials(self) -> bool:
        """The server says it gives an app its own access with a client ID and secret."""
        return self.grant_types is not None and CLIENT_CREDENTIALS in self.grant_types


def _split(value: Any) -> SplitResult | None:
    if not isinstance(value, str) or not value or len(value) > 2048:
        return None
    try:
        parts = urlsplit(value)
        _ = parts.port
    except ValueError:
        return None
    host = parts.hostname or ""
    if parts.scheme not in _DEFAULT_PORTS or not host or _BAD_HOST_CHARS.search(host):
        return None
    if "@" in parts.netloc:
        return None
    return parts


def _host(parts: SplitResult) -> str:
    return (parts.hostname or "").rstrip(".").lower()


def origin_of(value: Any) -> str | None:
    """``scheme://host[:port]`` of an http or https URL, the default port left out."""
    parts = _split(value)
    if parts is None:
        return None
    host = _host(parts)
    shown = f"[{host}]" if ":" in host else host
    port = parts.port
    if port is not None and port != _DEFAULT_PORTS[parts.scheme]:
        shown = f"{shown}:{port}"
    return f"{parts.scheme}://{shown}"


def is_allowed_auth_url(value: Any) -> bool:
    """https, or http to this computer, with no user name or password."""
    parts = _split(value)
    if parts is None:
        return False
    return parts.scheme == "https" or _host(parts) in _LOOPBACK_HOSTS


def _is_loopback_name(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return False
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped is not None:
        address = address.ipv4_mapped
    return address.is_loopback or address.is_unspecified


def _is_public_host(host: str) -> bool:
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return "." in host and _LOCAL_SUFFIX.search(host) is None
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped is not None:
        address = address.ipv4_mapped
    return address.is_global


def _is_odd_number(host: str) -> bool:
    """A host such as ``127.1`` or ``0x7f.0.0.1``: a number, but not a plain address."""
    if not _NUMBER_LABELS.fullmatch(host):
        return False
    try:
        ipaddress.ip_address(host)
    except ValueError:
        return True
    return False


def public_https_origin(value: Any) -> str | None:
    """``value``'s origin when it is https at a public name or address, else None.

    A server on the internet can fetch a document from there; it cannot from
    this computer, a private network or a name that only resolves locally.
    """
    parts = _split(value)
    if parts is None or parts.scheme != "https":
        return None
    host = _host(parts)
    if _is_odd_number(host) or _is_loopback_name(host) or not _is_public_host(host):
        return None
    return origin_of(value)


def is_allowed_discovery_url(value: Any, trusted_origin: str) -> bool:
    """Whether discovery may fetch ``value``, found while signing in to ``trusted_origin``.

    Security invariant: an address a remote document names is public https,
    except that a loopback server may name another loopback port and a server
    on a private network may name another private host.
    """
    parts = _split(value)
    if parts is None:
        return False
    if origin_of(value) == trusted_origin:
        return is_allowed_auth_url(value)
    trusted = _split(trusted_origin)
    if trusted is None:
        return False
    host = _host(parts)
    trusted_host = _host(trusted)
    if _is_odd_number(host):
        return False
    if _is_loopback_name(trusted_host) and _is_loopback_name(host):
        return True
    if parts.scheme != "https" or _is_loopback_name(host):
        return False
    return _is_public_host(host) if _is_public_host(trusted_host) else True


def resource_metadata_url(www_authenticate: str | None) -> str | None:
    """The RFC 9728 ``resource_metadata`` a 401's ``WWW-Authenticate`` names, if any."""
    if not www_authenticate:
        return None
    match = _RESOURCE_METADATA.search(www_authenticate)
    if match is None:
        return None
    return match.group(1) or match.group(2) or None


def is_bearer_challenge(www_authenticate: str | None) -> bool:
    """Whether a ``WWW-Authenticate`` header offers the Bearer scheme (RFC 6750)."""
    return (
        bool(www_authenticate)
        and re.search(r"(?:^|,)\s*bearer\b", www_authenticate or "", re.IGNORECASE) is not None
    )


def is_microsoft_identity_issuer(issuer: str | None) -> bool:
    """Microsoft Entra ID.

    Its metadata leaves out ``code_challenge_methods_supported`` although it
    takes S256, and it refuses an RFC 8707 ``resource`` that is not the API its
    scopes name, so neither rule applies to it.
    """
    parts = _split(issuer)
    return (
        parts is not None and parts.scheme == "https" and _host(parts) in _MICROSOFT_IDENTITY_HOSTS
    )


def _strings(value: Any) -> tuple[str, ...] | None:
    if isinstance(value, list) and all(isinstance(item, str) for item in value):
        return tuple(value)
    return None


def _path(parts: SplitResult) -> str:
    return "" if parts.path in ("", "/") else parts.path


def _protected_resource(
    target: SplitResult, origin: str, hint: str | None, get_json: GetJson
) -> Mapping[str, Any] | None:
    candidates = [
        *([hint] if hint else []),
        f"{origin}/.well-known/oauth-protected-resource{_path(target)}",
        f"{origin}/.well-known/oauth-protected-resource",
    ]
    for candidate in dict.fromkeys(candidates):
        if not is_allowed_discovery_url(candidate, origin):
            continue
        document = get_json(candidate)
        if document is not None:
            return document
    return None


def _authorization_server(issuer: str, origin: str, get_json: GetJson) -> Mapping[str, Any] | None:
    base = issuer.rstrip("/")
    parts = _split(base)
    issuer_origin = origin_of(base)
    if parts is None or issuer_origin is None:
        return None
    suffix = _path(parts)
    candidates = [
        f"{issuer_origin}/.well-known/oauth-authorization-server{suffix}",
        f"{issuer_origin}/.well-known/openid-configuration{suffix}",
        *([f"{base}/.well-known/openid-configuration"] if suffix else []),
    ]
    for candidate in candidates:
        if not is_allowed_discovery_url(candidate, origin):
            continue
        document = get_json(candidate)
        if document is not None:
            return document
    return None


def discover(
    mcp_url: str, www_authenticate: str | None, *, get_json: GetJson | None = None
) -> AuthMetadata | None:
    """Find how the server at ``mcp_url`` signs in.

    Args:
        mcp_url: The connector URL the trader saved.
        www_authenticate: The ``WWW-Authenticate`` header of its 401, if any.
        get_json: Fetches one document. Defaults to
            :func:`~services.agent.mcp.oauth_http.get_json`.

    Returns:
        The metadata, or None when the server offers no usable OAuth sign-in.
    """
    fetch = get_json or partial(oauth_http.get_json, connector_url=mcp_url)
    target = _split(mcp_url)
    origin = origin_of(mcp_url)
    if target is None or origin is None:
        return None
    resource = _protected_resource(target, origin, resource_metadata_url(www_authenticate), fetch)
    servers = _strings((resource or {}).get("authorization_servers"))
    named = servers[0] if servers else None
    issuer = named if named is not None else origin
    if not is_allowed_discovery_url(issuer, origin):
        return None
    metadata = _authorization_server(issuer, origin, fetch)
    if metadata is None:
        return None

    authorization_endpoint = metadata.get("authorization_endpoint")
    token_endpoint = metadata.get("token_endpoint")
    if not isinstance(token_endpoint, str) or not is_allowed_discovery_url(token_endpoint, origin):
        return None
    challenge_methods = _strings(metadata.get("code_challenge_methods_supported"))
    pkce = (challenge_methods is not None and "S256" in challenge_methods) or (
        challenge_methods is None and is_microsoft_identity_issuer(issuer)
    )
    browser = (
        isinstance(authorization_endpoint, str)
        and is_allowed_discovery_url(authorization_endpoint, origin)
        and pkce
    )
    grant_types = _strings(metadata.get("grant_types_supported"))
    if not browser and (grant_types is None or CLIENT_CREDENTIALS not in grant_types):
        return None
    listed_issuer = metadata.get("issuer")
    # RFC 8414 section 3.3: the metadata must be for the issuer it was fetched for.
    if isinstance(listed_issuer, str) and listed_issuer.rstrip("/") != issuer.rstrip("/"):
        return None

    def optional_endpoint(value: Any) -> str | None:
        return value if isinstance(value, str) and is_allowed_discovery_url(value, origin) else None

    resource_scopes = _strings((resource or {}).get("scopes_supported")) or ()
    authorization_scopes = _strings(metadata.get("scopes_supported")) or ()
    scopes = resource_scopes
    if (
        resource_scopes
        and "offline_access" in authorization_scopes
        and "offline_access" not in resource_scopes
    ):
        scopes = (*resource_scopes, "offline_access")
    auth_methods = _strings(metadata.get("token_endpoint_auth_methods_supported"))
    return AuthMetadata(
        # RFC 9207: a callback's iss is compared with this, which may differ
        # from the listed issuer by a trailing slash.
        issuer=listed_issuer if isinstance(listed_issuer, str) else issuer,
        authorization_endpoint=str(authorization_endpoint) if browser else "",
        token_endpoint=token_endpoint,
        registration_endpoint=optional_endpoint(metadata.get("registration_endpoint")),
        revocation_endpoint=optional_endpoint(metadata.get("revocation_endpoint")),
        scopes=scopes,
        client_id_metadata_document=metadata.get("client_id_metadata_document_supported") is True,
        token_endpoint_auth_methods=auth_methods or None,
        grant_types=grant_types,
        resource=urlunsplit(target._replace(fragment="")),
        source=SOURCE_ORIGIN if named is None else SOURCE_PROTECTED_RESOURCE,
    )
