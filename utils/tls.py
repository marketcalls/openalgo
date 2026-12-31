"""Certificate checks for connections that carry a login or a token."""

import functools
import ssl

import certifi

from utils.logging import get_logger

logger = get_logger(__name__)


def verified_tls_context() -> ssl.SSLContext:
    """A TLS context that verifies the server's certificate and host name.

    A certificate that does not check out ends the connection before anything
    is sent. Without the check, anyone on the network path between this server
    and the other one can present a certificate of their own and read the
    password or the token.

    The operating system's trusted roots are loaded, and certifi's on top, so a
    host with no usable store of its own (a slim container, a new Windows
    install, some Python builds) still verifies the public servers.
    """
    context = ssl.create_default_context()
    try:
        context.load_verify_locations(cafile=certifi.where())
    except OSError:
        logger.debug("certifi bundle unavailable; using the system store", exc_info=True)
    return context


@functools.lru_cache(maxsize=1)
def _feed_context() -> ssl.SSLContext:
    """One context for every broker feed: building it takes tens of milliseconds."""
    return verified_tls_context()


def verified_sslopt() -> dict:
    """The ``sslopt`` of a websocket-client connection to a broker.

    A broker feed carries the access token in its address, its headers or its
    first message. There is no setting that turns the check off.
    """
    return {"context": _feed_context()}
