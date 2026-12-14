"""Device sign-in: a sign-out is announced to the WebSocket proxy over ZeroMQ.

Design: docs/prd/device-auth.md, "Revocation reaches the socket". CLAUDE.md:
the proxy's SUB is the single binder, every publisher connects.
"""

from pathlib import Path

import pytest

from utils.device_auth import revocation_bus

ROOT = Path(__file__).resolve().parents[1]


class StubPublisher:
    def __init__(self, fail=False):
        self.fail = fail
        self.connected = 0
        self.sent = []

    def connect(self):
        self.connected += 1
        return 5555

    def publish(self, topic, message):
        if self.fail:
            raise RuntimeError("zmq down")
        self.sent.append((topic, message))


@pytest.fixture
def stub(monkeypatch):
    from websocket_proxy import connection_manager

    publisher = StubPublisher()
    monkeypatch.setattr(
        connection_manager.SharedZmqPublisher, "instance", classmethod(lambda cls: publisher)
    )
    return publisher


def test_topic_and_payload(stub):
    assert revocation_bus.DEVICE_REVOKE_TOPIC == "DEVICE_REVOKE"
    assert revocation_bus.publish_device_revoked("gid-1", "trader") is True
    assert stub.connected == 1
    assert stub.sent == [
        ("DEVICE_REVOKE", {"action": "device_revoked", "grant_id": "gid-1", "user_id": "trader"})
    ]


def test_a_publisher_failure_is_logged_and_returns_false(stub, monkeypatch):
    stub.fail = True
    seen = []
    monkeypatch.setattr(revocation_bus.logger, "exception", lambda *a, **k: seen.append(a))
    assert revocation_bus.publish_device_revoked("gid-1", "trader") is False
    assert seen


def test_nothing_to_announce_without_a_grant(stub):
    assert revocation_bus.publish_device_revoked("", "trader") is False
    assert stub.sent == []


def test_the_module_never_binds():
    text = (ROOT / "utils" / "device_auth" / "revocation_bus.py").read_text(encoding="utf-8")
    assert "bind(" not in text
    assert "SharedZmqPublisher" in text
