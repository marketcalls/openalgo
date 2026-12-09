"""What a hermetic world stands in for past the network guard: native network clients and every broker.

The network guard (:func:`evals.common.world.close_network`) closes Python's
sockets. wars, the WhatsApp client, is written in Rust and opens its own, so
the guard cannot see it reach WhatsApp's servers once pairing or a bot thread
starts it. Here it is made unimportable, as on an install without it; a fake
served by :func:`evals.common.fake_wars.served_by` still takes its place
inside that block.

Every broker module calls out through ``utils.httpx_client``'s one shared
client. A call it makes to another host is answered here with a 503, so it
fails as on a broker outage and never looks a host up. A call to loopback,
where the fake connectors listen, still goes through the app's own transport.
"""

from __future__ import annotations

import ipaddress
import sys

import httpx

NATIVE_NETWORK_CLIENTS = ("wars",)
NO_BROKER_ANSWER = {"status": "error", "message": "No broker is reachable in a hermetic eval run"}
_SEALED_CLIENT = "httpx-client, loopback only"


def without_native_network_clients() -> None:
    """Make each native network client fail to import, so no route or thread can start one."""
    for name in NATIVE_NETWORK_CLIENTS:
        sys.modules[name] = None  # type: ignore[assignment]  # None in sys.modules makes import raise ImportError


def _on_loopback(host: str) -> bool:
    if host.lower() == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


class _LoopbackOnly(httpx.BaseTransport):
    """Sends a request for loopback through the app's transport and answers any other host with a 503."""

    def __init__(self, app_transport: httpx.BaseTransport) -> None:
        self._app_transport = app_transport

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        if _on_loopback(request.url.host):
            return self._app_transport.handle_request(request)
        return httpx.Response(503, json=NO_BROKER_ANSWER)

    def close(self) -> None:
        self._app_transport.close()


def _loopback_only(client: httpx.Client) -> httpx.Client:
    # httpx 0.28 picks a request's transport from Client._mounts, else Client._transport.
    client._transport = _LoopbackOnly(client._transport)  # noqa: SLF001  # see the comment above
    client._mounts = {  # noqa: SLF001  # as above
        pattern: None if transport is None else _LoopbackOnly(transport)
        for pattern, transport in client._mounts.items()  # noqa: SLF001  # as above
    }
    return client


def broker_calls_answered_here() -> None:
    """Rebuild the shared broker HTTP client so only loopback is reached and every other host answers 503.

    Raises:
        RuntimeError: ``utils.httpx_client`` no longer keeps its client where this replaces it.
    """
    from utils import httpx_client
    from utils.lazy import LazyInit

    current = getattr(httpx_client, "_client", None)
    if not isinstance(current, LazyInit):
        raise RuntimeError("utils.httpx_client no longer keeps its shared client in _client")
    if current.name == _SEALED_CLIENT:
        return
    httpx_client.cleanup_httpx_client()
    build = httpx_client._build_client  # noqa: SLF001  # the app's own client, with its transport, hooks and timeouts
    httpx_client._client = LazyInit(lambda: _loopback_only(build()), name=_SEALED_CLIENT)  # noqa: SLF001  # the one shared client every broker module calls


def seal() -> None:
    """Both: no native network client can start, and no broker call leaves this process."""
    without_native_network_clients()
    broker_calls_answered_here()
