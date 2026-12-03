"""Device sign-in: every link a device receives is built from the address it used.

Design: docs/prd/device-auth.md, "Device-facing links: LAN and domain installs".
"""

import types

import pytest
from flask import Flask, jsonify

from test.test_device_auth_db import bind_device_db
from utils.device_auth import client_ip, public_base


@pytest.fixture(autouse=True)
def _env(monkeypatch, tmp_path):
    for key in ("WEBSOCKET_URL", "WEBSOCKET_HOST", "WEBSOCKET_PORT"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("HOST_SERVER", "http://127.0.0.1:5000")
    monkeypatch.setattr(client_ip, "_docker_gateway", lambda: None)
    # The default proxy settings, as nothing is stored.
    engine, session = bind_device_db(monkeypatch, tmp_path)
    public_base._reset_for_tests()
    yield
    public_base._reset_for_tests()
    session.remove()
    engine.dispose()


def _app():
    app = Flask(__name__)

    @app.route("/d")
    def d():
        try:
            base = public_base.device_facing_base()
        except public_base.InvalidHost:
            return jsonify({"invalid": True}), 400
        return jsonify({"base": base, "ws": public_base.websocket_hint(base)})

    return app


def _get(host, peer="192.168.1.23", headers=None, **kw):
    hdrs = {"Host": host}
    hdrs.update(headers or {})
    return _app().test_client().get("/d", headers=hdrs, environ_base={"REMOTE_ADDR": peer}, **kw)


def test_lan_address(monkeypatch):
    monkeypatch.setenv("WEBSOCKET_HOST", "0.0.0.0")
    monkeypatch.setenv("WEBSOCKET_URL", "ws://127.0.0.1:8765")
    body = _get("192.168.1.20:5000").get_json()
    assert body["base"] == "http://192.168.1.20:5000"
    assert body["ws"] == {
        "url": "ws://192.168.1.20:8765",
        "auth_field": "access_token",
        "reachable_from_network": True,
    }


def test_lan_address_with_a_loopback_feed_is_not_reachable(monkeypatch):
    monkeypatch.setenv("WEBSOCKET_HOST", "127.0.0.1")
    body = _get("192.168.1.20:5000").get_json()
    assert body["ws"]["url"] == "ws://192.168.1.20:8765"
    assert body["ws"]["reachable_from_network"] is False


def test_custom_websocket_port(monkeypatch):
    monkeypatch.setenv("WEBSOCKET_PORT", "8865")
    assert _get("192.168.1.20:5100").get_json()["ws"]["url"] == "ws://192.168.1.20:8865"


def test_domain_behind_a_trusted_proxy(monkeypatch):
    monkeypatch.setenv("WEBSOCKET_URL", "wss://demo.openalgo.in/ws")
    monkeypatch.setenv("WEBSOCKET_HOST", "127.0.0.1")
    body = _get("demo.openalgo.in", peer="", headers={"X-Forwarded-Proto": "https"}).get_json()
    assert body["base"] == "https://demo.openalgo.in"
    assert body["ws"]["url"] == "wss://demo.openalgo.in/ws"
    assert body["ws"]["reachable_from_network"] is True


def test_forwarded_proto_from_an_untrusted_peer_is_ignored():
    body = _get("demo.openalgo.in", peer="49.36.12.7", headers={"X-Forwarded-Proto": "https"})
    assert body.get_json()["base"] == "http://demo.openalgo.in"


def test_host_server_https_makes_its_own_host_https(monkeypatch):
    monkeypatch.setenv("HOST_SERVER", "https://demo.openalgo.in")
    body = _get("demo.openalgo.in", peer="49.36.12.7", headers={"X-Forwarded-Proto": "https"})
    assert body.get_json()["base"] == "https://demo.openalgo.in"
    # The https of HOST_SERVER applies to its own host only.
    other = _get("192.168.1.20:5000", peer="192.168.1.23").get_json()
    assert other["base"] == "http://192.168.1.20:5000"


def test_https_base_gives_wss_on_another_host(monkeypatch):
    monkeypatch.setenv("WEBSOCKET_URL", "wss://demo.openalgo.in/ws")
    body = _get("other.example", peer="", headers={"X-Forwarded-Proto": "https"}).get_json()
    assert body["base"] == "https://other.example"
    assert body["ws"]["url"] == "wss://other.example:8765"


def test_x_forwarded_host_is_never_used():
    body = _get(
        "192.168.1.20:5000", peer="127.0.0.1", headers={"X-Forwarded-Host": "evil.example"}
    ).get_json()
    assert body["base"] == "http://192.168.1.20:5000"
    assert "evil" not in str(body)


def test_bracketed_ipv6_host(monkeypatch):
    body = _get("[fe80::1]:5000").get_json()
    assert body["base"] == "http://[fe80::1]:5000"
    assert body["ws"]["url"] == "ws://[fe80::1]:8765"


@pytest.mark.parametrize(
    "host",
    [
        "user@192.168.1.20:5000",
        "192.168.1.20:5000/path",
        "192.168.1.20 :5000",
        "a" * 300,
        "fe80::1",
        "host:notaport",
        "host:99999",
        "",
        "-bad.example",
        "bad..example",
        "host?x=1",
        "host#frag",
    ],
)
def test_bad_host_is_refused(host):
    assert public_base.parse_host(host) is None
    with Flask(__name__).test_request_context("/", headers={"Host": host}):
        with pytest.raises(public_base.InvalidHost):
            public_base.device_facing_base()


@pytest.mark.parametrize(
    "host",
    ["demo.openalgo.in", "DEMO.openalgo.in:443", "192.168.1.20", "localhost:5000", "[::1]:5000"],
)
def test_good_hosts(host):
    assert public_base.parse_host(host) is not None


def test_host_is_lowercased():
    assert _get("DEMO.OpenAlgo.in").get_json()["base"] == "http://demo.openalgo.in"


def test_host_is_recognised(monkeypatch):
    monkeypatch.setenv("HOST_SERVER", "https://demo.openalgo.in")
    monkeypatch.setenv("WEBSOCKET_URL", "wss://feed.openalgo.in/ws")
    fake = types.SimpleNamespace(address="192.168.1.20")
    fake6 = types.SimpleNamespace(address="fe80::1%en0")
    monkeypatch.setattr(public_base.psutil, "net_if_addrs", lambda: {"en0": [fake, fake6]})
    public_base._reset_for_tests()
    assert public_base.host_is_recognised("demo.openalgo.in")
    assert public_base.host_is_recognised("demo.openalgo.in:443")
    assert public_base.host_is_recognised("feed.openalgo.in")
    assert public_base.host_is_recognised("192.168.1.20:5000")
    assert public_base.host_is_recognised("[fe80::1]:5000")
    assert not public_base.host_is_recognised("evil.example")
    assert not public_base.host_is_recognised("192.168.1.21:5000")
    assert not public_base.host_is_recognised("user@demo.openalgo.in")


def test_machine_addresses_are_read_once(monkeypatch):
    calls = []

    def net_if_addrs():
        calls.append(1)
        return {"en0": [types.SimpleNamespace(address="192.168.1.20")]}

    monkeypatch.setattr(public_base.psutil, "net_if_addrs", net_if_addrs)
    public_base._reset_for_tests()
    public_base.host_is_recognised("192.168.1.20")
    public_base.host_is_recognised("192.168.1.21")
    assert len(calls) == 1
