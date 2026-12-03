"""Tell the WebSocket proxy when devices lose the live feed, so their sockets close at once.

Two messages on one topic: a device signed out (``device_revoked``), and the
admin turning device sign-in off (``device_sign_in_off``), which closes every
device's socket and signs nobody out.

Published through the shared ``SharedZmqPublisher`` exactly as
``database/cache_invalidation.py`` does: it connects to the proxy's SUB, which
stays the single binder (CLAUDE.md, "ZeroMQ bus: SUB binds, PUBs connect").
PUB/SUB can drop a message (a publisher that has just connected, a proxy
restarting), so the proxy's sweep also reads the revocation state of every
connected device, and the switch: this is the fast path, not the only one.
"""

from __future__ import annotations

from utils.logging import get_logger

logger = get_logger(__name__)

DEVICE_REVOKE_TOPIC = "DEVICE_REVOKE"
#: The ``action`` of each message on the topic.
DEVICE_REVOKED = "device_revoked"
DEVICE_SIGN_IN_OFF = "device_sign_in_off"


def _publish(message: dict) -> None:
    # Lazy import, as cache_invalidation does: keeps this module usable
    # when the websocket subsystem is off and avoids an import cycle.
    from websocket_proxy.connection_manager import SharedZmqPublisher

    publisher = SharedZmqPublisher.instance()
    publisher.connect()  # idempotent; connects, never binds
    publisher.publish(DEVICE_REVOKE_TOPIC, message)


def publish_device_revoked(grant_public_id: str, username: str) -> bool:
    """Tell the proxy that this device was signed out.

    Returns:
        True when the message was handed to the publisher. Never raises.
    """
    if not grant_public_id:
        return False
    try:
        _publish({"action": DEVICE_REVOKED, "grant_id": grant_public_id, "user_id": username})
        logger.info(f"[device sign-in] announced sign-out of device {grant_public_id}")
        return True
    except Exception:
        logger.exception(f"Could not announce the sign-out of device {grant_public_id}")
        return False


def publish_device_sign_in_off() -> bool:
    """Tell the proxy that the admin turned device sign-in off: close every device's socket.

    Returns:
        True when the message was handed to the publisher. Never raises.
    """
    try:
        _publish({"action": DEVICE_SIGN_IN_OFF})
        logger.info("[device sign-in] announced that device sign-in was turned off")
        return True
    except Exception:
        logger.exception("Could not announce that device sign-in was turned off")
        return False


__all__ = [
    "DEVICE_REVOKED",
    "DEVICE_REVOKE_TOPIC",
    "DEVICE_SIGN_IN_OFF",
    "publish_device_revoked",
    "publish_device_sign_in_off",
]
