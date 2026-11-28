"""Announce a device sign-out to the WebSocket proxy, so its sockets close at once.

Published through the shared ``SharedZmqPublisher`` exactly as
``database/cache_invalidation.py`` does: it connects to the proxy's SUB, which
stays the single binder (CLAUDE.md, "ZeroMQ bus: SUB binds, PUBs connect").
PUB/SUB can drop a message (a publisher that has just connected, a proxy
restarting), so the proxy's sweep also reads the revocation state of every
connected device: this is the fast path, not the only one.
"""

from __future__ import annotations

from utils.logging import get_logger

logger = get_logger(__name__)

DEVICE_REVOKE_TOPIC = "DEVICE_REVOKE"


def publish_device_revoked(grant_public_id: str, username: str) -> bool:
    """Tell the proxy that this device was signed out.

    Returns:
        True when the message was handed to the publisher. Never raises.
    """
    if not grant_public_id:
        return False
    try:
        # Lazy import, as cache_invalidation does: keeps this module usable
        # when the websocket subsystem is off and avoids an import cycle.
        from websocket_proxy.connection_manager import SharedZmqPublisher

        publisher = SharedZmqPublisher.instance()
        publisher.connect()  # idempotent; connects, never binds
        publisher.publish(
            DEVICE_REVOKE_TOPIC,
            {"action": "device_revoked", "grant_id": grant_public_id, "user_id": username},
        )
        logger.info(f"[device sign-in] announced sign-out of device {grant_public_id}")
        return True
    except Exception:
        logger.exception(f"Could not announce the sign-out of device {grant_public_id}")
        return False


__all__ = ["DEVICE_REVOKE_TOPIC", "publish_device_revoked"]
