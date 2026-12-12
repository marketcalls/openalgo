"""Device sign-in: the one resolver for the client's address and its network.

Design: docs/prd/device-auth.md, "Client address and network" (I-2). The
trusted proxies and the header are the admin's (Admin, Device sign-in,
Advanced), stored in the database: each test stores what it needs.
"""

from pathlib import Path

import pytest
from flask import Flask

from test.test_device_auth_db import bind_device_db, store_device_settings
from utils.device_auth import client_ip

ROOT = Path(__file__).resolve().parent.parent
GATEWAY = "172.17.0.1"


@pytest.fixture(autouse=True)
def _defaults(monkeypatch, tmp_path):
    """Nothing stored: trusted proxies ``local``, header ``X-Real-IP``."""
    engine, session = bind_device_db(monkeypatch, tmp_path)
    monkeypatch.setattr(client_ip, "_docker_gateway", lambda: None)
    monkeypatch.setattr(client_ip, "_warned", set())
    yield
    session.remove()
    engine.dispose()


def _in_docker(monkeypatch):
    monkeypatch.setattr(client_ip, "_docker_gateway", lambda: GATEWAY)


@pytest.mark.parametrize(
    "peer, headers, proxies, header, expected",
    [
        (
            "",
            {
                "X-Real-IP": "49.36.12.7",
                "CF-Connecting-IP": "192.168.1.23",
                "True-Client-IP": "10.0.0.5",
            },
            None,
            None,
            "49.36.12.7",
        ),
        (
            "127.0.0.1",
            {"X-Forwarded-For": "192.168.1.23, 49.36.12.7"},
            None,
            "X-Forwarded-For",
            "49.36.12.7",
        ),
        ("203.0.113.9", {"X-Real-IP": "192.168.1.23"}, None, None, "203.0.113.9"),
        ("127.0.0.1", {"CF-Connecting-IP": "192.168.1.23"}, None, None, "unknown"),
        ("127.0.0.1", {"CF-Connecting-IP": "1.2.3.4"}, None, "CF-Connecting-IP", "1.2.3.4"),
        ("::1", {"X-Real-IP": "49.36.12.7"}, None, None, "49.36.12.7"),
        ("127.0.0.1", {"X-Real-IP": "not-an-ip"}, None, None, "unknown"),
        ("127.0.0.1", {"X-Real-IP": "49.36.12.7"}, "none", None, "127.0.0.1"),
        ("10.0.0.2", {"X-Real-IP": "49.36.12.7"}, "local,10.0.0.0/24", None, "49.36.12.7"),
        ("10.0.1.2", {"X-Real-IP": "49.36.12.7"}, "local,10.0.0.0/24", None, "10.0.1.2"),
        ("10.0.0.9", {"X-Real-IP": "49.36.12.7"}, "10.0.0.9", None, "49.36.12.7"),
        ("127.0.0.1", {"x-real-ip": "49.36.12.7"}, None, None, "49.36.12.7"),
        ("::ffff:49.36.12.7", {}, None, None, "49.36.12.7"),
    ],
)
def test_resolver_table(peer, headers, proxies, header, expected):
    if proxies is not None:
        store_device_settings(trusted_proxies=proxies)
    if header is not None:
        store_device_settings(client_ip_header=header)
    assert client_ip.client_address_from_headers(peer, headers) == expected


def test_docker_gateway_trusted_reads_the_header(monkeypatch):
    _in_docker(monkeypatch)
    store_device_settings(trusted_proxies="local,docker_gateway")
    assert (
        client_ip.client_address_from_headers(GATEWAY, {"X-Real-IP": "49.36.12.7"}) == "49.36.12.7"
    )


def test_docker_gateway_untrusted_is_the_peer_and_unknown(monkeypatch):
    _in_docker(monkeypatch)
    got = client_ip.client_address_from_headers(GATEWAY, {"X-Real-IP": "192.168.1.23"})
    assert got == GATEWAY
    assert client_ip.network_class(got) == "unknown"
    assert client_ip.counts_toward_ban(got) is False


def test_docker_gateway_outside_a_container_is_ignored():
    store_device_settings(trusted_proxies="local,docker_gateway")
    assert client_ip.client_address_from_headers(GATEWAY, {"X-Real-IP": "49.36.12.7"}) == GATEWAY
    assert client_ip.network_class(GATEWAY) == "local network"


def test_x_forwarded_host_never_changes_anything():
    got = client_ip.client_address_from_headers(
        "", {"X-Real-IP": "49.36.12.7", "X-Forwarded-Host": "192.168.1.5"}
    )
    assert got == "49.36.12.7"


def _app():
    app = Flask(__name__)

    @app.route("/x")
    def x():
        return {
            "ip": client_ip.client_address(),
            "tls": client_ip.request_is_tls(),
        }

    return app


def test_client_address_in_a_request():
    client = _app().test_client()
    body = client.get(
        "/x", headers={"X-Real-IP": "49.36.12.7"}, environ_base={"REMOTE_ADDR": "127.0.0.1"}
    ).get_json()
    assert body["ip"] == "49.36.12.7"
    body = client.get(
        "/x", headers={"X-Real-IP": "49.36.12.7"}, environ_base={"REMOTE_ADDR": "203.0.113.9"}
    ).get_json()
    assert body["ip"] == "203.0.113.9"


def test_forwarded_proto_counts_only_from_a_trusted_peer():
    client = _app().test_client()
    trusted = client.get(
        "/x",
        headers={"X-Forwarded-Proto": "https"},
        environ_base={"REMOTE_ADDR": "127.0.0.1"},
    ).get_json()
    assert trusted["tls"] is True
    untrusted = client.get(
        "/x",
        headers={"X-Forwarded-Proto": "https"},
        environ_base={"REMOTE_ADDR": "203.0.113.9"},
    ).get_json()
    assert untrusted["tls"] is False
    plain = client.get("/x", environ_base={"REMOTE_ADDR": "127.0.0.1"}).get_json()
    assert plain["tls"] is False
    direct = client.get(
        "/x", base_url="https://localhost", environ_base={"REMOTE_ADDR": "203.0.113.9"}
    )
    assert direct.get_json()["tls"] is True


# --- a tunnel or proxy on this machine the install was not set up for -------------------
#
# OpenAlgo's own ngrok tunnel (NGROK_ALLOW, ngrok.connect(port)) and cloudflared,
# Caddy or Traefik on the same host reach the app from loopback, a trusted peer.
# ngrok appends the client to X-Forwarded-For and sets no X-Real-IP, so a
# client's own X-Real-IP passes through it. Read as the peer, every client of
# the tunnel was 127.0.0.1, "your local network".

NGROK = {"X-Forwarded-For": "49.36.12.7", "X-Forwarded-Proto": "https"}
NGROK_PASSING_X_REAL_IP = {"X-Real-IP": "192.168.1.23", "X-Forwarded-For": "49.36.12.7"}
CLOUDFLARED = {"CF-Connecting-IP": "49.36.12.7", "X-Forwarded-For": "49.36.12.7"}
# The official nginx sets both headers from $remote_addr.
NGINX = {"X-Real-IP": "49.36.12.7", "X-Forwarded-For": "10.0.0.5, 49.36.12.7"}
TUNNEL_IN_FRONT_OF_NGINX = {"X-Real-IP": "127.0.0.1", "X-Forwarded-For": "49.36.12.7, 127.0.0.1"}
BROWSER_ON_THE_SERVER_VIA_NGINX = {"X-Real-IP": "127.0.0.1", "X-Forwarded-For": "127.0.0.1"}


@pytest.mark.parametrize(
    "peer, headers, header, expected",
    [
        ("127.0.0.1", NGROK, None, "unknown"),
        ("127.0.0.1", NGROK, "X-Forwarded-For", "49.36.12.7"),
        ("127.0.0.1", NGROK_PASSING_X_REAL_IP, None, "unknown"),
        ("127.0.0.1", NGROK_PASSING_X_REAL_IP, "X-Forwarded-For", "49.36.12.7"),
        ("127.0.0.1", CLOUDFLARED, None, "unknown"),
        ("127.0.0.1", CLOUDFLARED, "X-Forwarded-For", "49.36.12.7"),
        ("127.0.0.1", {"Forwarded": "for=49.36.12.7;proto=https"}, None, "unknown"),
        ("127.0.0.1", {"True-Client-IP": "192.168.1.23"}, None, "unknown"),
        ("127.0.0.1", {"X-Forwarded-For": ""}, None, "unknown"),
        ("", NGINX, None, "49.36.12.7"),
        ("", NGINX, "X-Forwarded-For", "49.36.12.7"),
        ("", TUNNEL_IN_FRONT_OF_NGINX, None, "unknown"),
        ("", TUNNEL_IN_FRONT_OF_NGINX, "X-Forwarded-For", "49.36.12.7"),
        ("", BROWSER_ON_THE_SERVER_VIA_NGINX, None, "127.0.0.1"),
        ("127.0.0.1", {"X-Forwarded-For": "127.0.0.1, ::1"}, "X-Forwarded-For", "127.0.0.1"),
        ("127.0.0.1", {"X-Forwarded-For": "49.36.12.7, junk"}, "X-Forwarded-For", "unknown"),
        ("127.0.0.1", {"Forwarded": "for=49.36.12.7"}, "X-Forwarded-For", "unknown"),
        # No forwarding header at all: the peer is the client.
        ("127.0.0.1", {}, None, "127.0.0.1"),
        ("127.0.0.1", {"X-Forwarded-Proto": "https"}, None, "127.0.0.1"),
        # An untrusted peer is the client whatever it sends.
        ("203.0.113.9", NGROK, "X-Forwarded-For", "203.0.113.9"),
        ("203.0.113.9", NGROK, None, "203.0.113.9"),
    ],
)
def test_a_proxy_that_does_not_name_the_client_makes_it_unknown(peer, headers, header, expected):
    if header is not None:
        store_device_settings(client_ip_header=header)
    assert client_ip.client_address_from_headers(peer, headers) == expected


def test_a_client_through_a_tunnel_is_never_your_local_network():
    got = client_ip.client_address_from_headers("127.0.0.1", NGROK)
    assert client_ip.network_class(got) == "unknown"
    assert client_ip.same_network(got, "192.168.1.40") is False
    assert client_ip.same_network(got, got) is False
    assert client_ip.counts_toward_ban(got) is False


def test_an_unknown_client_warns_once_per_cause_naming_the_setting(monkeypatch):
    seen = []
    monkeypatch.setattr(client_ip.logger, "warning", lambda msg, *a, **k: seen.append(msg))
    for _ in range(3):
        client_ip.client_address_from_headers("127.0.0.1", NGROK)
        client_ip.client_address_from_headers("127.0.0.1", NGROK_PASSING_X_REAL_IP)
        client_ip.client_address_from_headers("", TUNNEL_IN_FRONT_OF_NGINX)
    assert len(seen) == 3
    for message in seen:
        assert "set Client IP header to X-Forwarded-For in Admin, Device sign-in, Advanced" in (
            message
        )
        assert ".env" not in message
        # Header values come from the client: never in the log.
        assert "49.36.12.7" not in message
        assert "192.168.1.23" not in message
    client_ip.client_address_from_headers("", NGINX)
    client_ip.client_address_from_headers("127.0.0.1", {})
    assert len(seen) == 3


def test_a_tunnel_in_a_flask_request():
    client = _app().test_client()
    body = client.get("/x", headers=NGROK, environ_base={"REMOTE_ADDR": "127.0.0.1"}).get_json()
    assert body == {"ip": "unknown", "tls": True}


def test_a_websocket_handshake_with_a_repeated_header():
    from websockets.datastructures import Headers

    headers = Headers()
    headers["X-Forwarded-For"] = "192.168.1.23"
    headers["X-Forwarded-For"] = "49.36.12.7"
    assert client_ip.client_address_from_headers("127.0.0.1", headers) == "unknown"
    headers["X-Real-IP"] = "49.36.12.7"
    assert client_ip.client_address_from_headers("127.0.0.1", headers) == "49.36.12.7"


@pytest.mark.parametrize(
    "ip, expected",
    [
        ("127.0.0.1", "local network"),
        ("::1", "local network"),
        ("10.1.2.3", "local network"),
        ("172.16.5.4", "local network"),
        ("172.31.255.1", "local network"),
        ("192.168.1.23", "local network"),
        ("100.64.0.1", "local network"),
        ("100.127.255.254", "local network"),
        ("169.254.1.1", "local network"),
        ("fd12:3456::1", "local network"),
        ("fe80::1", "local network"),
        ("49.36.12.7", "internet"),
        ("8.8.8.8", "internet"),
        ("172.32.0.1", "internet"),
        ("100.128.0.1", "internet"),
        ("203.0.113.9", "internet"),
        ("2001:4860::8888", "internet"),
        ("", "unknown"),
        ("garbage", "unknown"),
        ("0.0.0.0", "unknown"),
        ("224.0.0.1", "unknown"),
    ],
)
def test_network_class(ip, expected):
    assert client_ip.network_class(ip) == expected


@pytest.mark.parametrize(
    "a, b, expected",
    [
        ("49.36.12.7", "49.36.12.7", True),
        ("192.168.1.23", "10.0.0.5", True),
        ("127.0.0.1", "192.168.1.23", True),
        ("49.36.12.7", "49.36.12.200", True),
        ("49.36.12.7", "49.36.13.7", False),
        ("2001:db8:1:2::1", "2001:db8:1:2::ffff", True),
        ("2001:db8:1:2::1", "2001:db8:1:3::1", False),
        ("192.168.1.23", "49.36.12.7", False),
        ("", "", False),
        ("garbage", "garbage", False),
        ("49.36.12.7", "2001:db8::1", False),
    ],
)
def test_same_network(a, b, expected):
    assert client_ip.same_network(a, b) is expected
    assert client_ip.same_network(b, a) is expected


def test_the_untrusted_gateway_is_never_the_same_network(monkeypatch):
    _in_docker(monkeypatch)
    assert client_ip.same_network(GATEWAY, GATEWAY) is False
    assert client_ip.same_network(GATEWAY, "192.168.1.23") is False


def test_counts_toward_ban():
    assert client_ip.counts_toward_ban("49.36.12.7") is True
    assert client_ip.counts_toward_ban("192.168.1.23") is True
    assert client_ip.counts_toward_ban("") is False


def test_startup_check_warns_once_in_a_container_without_trust(monkeypatch):
    seen = []
    monkeypatch.setattr(client_ip.logger, "warning", lambda msg, *a, **k: seen.append(msg))
    _in_docker(monkeypatch)
    assert client_ip.check_docker_gateway_trust() is True
    assert len(seen) == 1
    assert (
        "set Trusted proxies to local,docker_gateway in Admin, Device sign-in, Advanced" in seen[0]
    )
    assert ".env" not in seen[0]
    assert client_ip.docker_gateway_untrusted() == GATEWAY
    store_device_settings(trusted_proxies="local,docker_gateway")
    assert client_ip.check_docker_gateway_trust() is False
    assert client_ip.docker_gateway_untrusted() is None
    assert len(seen) == 1


def test_startup_check_is_quiet_outside_a_container(monkeypatch):
    seen = []
    monkeypatch.setattr(client_ip.logger, "warning", lambda msg, *a, **k: seen.append(msg))
    assert client_ip.check_docker_gateway_trust() is False
    assert seen == []


def test_default_gateway_is_read_from_proc_net_route(tmp_path, monkeypatch):
    route = tmp_path / "route"
    route.write_text(
        "Iface\tDestination\tGateway \tFlags\tRefCnt\tUse\tMetric\tMask\t\tMTU\tWindow\tIRTT\n"
        "eth0\t00000000\t010011AC\t0003\t0\t0\t0\t00000000\t0\t0\t0\n"
        "eth0\t000011AC\t00000000\t0001\t0\t0\t0\t0000FFFF\t0\t0\t0\n",
        encoding="utf-8",
    )
    assert client_ip._read_default_gateway(route) == "172.17.0.1"
    assert client_ip._read_default_gateway(tmp_path / "missing") is None


def test_a_changed_setting_applies_to_the_next_request_without_a_restart():
    # A tunnel's client, read with the default header and then with the one saved.
    tunnel = {"X-Forwarded-For": "49.36.12.7"}
    assert client_ip.client_address_from_headers("127.0.0.1", tunnel) == "unknown"
    store_device_settings(client_ip_header="X-Forwarded-For")
    assert client_ip.client_address_from_headers("127.0.0.1", tunnel) == "49.36.12.7"
    store_device_settings(trusted_proxies="none")
    assert client_ip.client_address_from_headers("127.0.0.1", tunnel) == "127.0.0.1"


@pytest.mark.parametrize(
    "raw, parsed, bad",
    [
        ("local", (True, False, ()), []),
        ("local,docker_gateway", (True, True, ()), []),
        (" LOCAL , Docker_Gateway ", (True, True, ()), []),
        ("none", (False, False, ()), []),
        ("local,none,10.0.0.0/24", (False, False, ()), []),
        ("", (False, False, ()), []),
        ("local,nginx-box", (True, False, ()), ["nginx-box"]),
    ],
)
def test_trusted_proxies_parse_as_they_always_have(raw, parsed, bad):
    assert client_ip.parse_trusted_proxies(raw) == (parsed, bad)


def test_trusted_proxies_take_addresses_and_ranges():
    (local, docker, nets), bad = client_ip.parse_trusted_proxies("10.0.0.9, 10.0.1.0/24, ::1")
    assert (local, docker, bad) == (False, False, [])
    assert [str(n) for n in nets] == ["10.0.0.9/32", "10.0.1.0/24", "::1/128"]


@pytest.mark.parametrize("installer", ["install-docker.sh", "install-docker-multi-custom-ssl.sh"])
def test_docker_installers_write_no_device_sign_in_setting(installer):
    # The setting is the admin's now; .env carries none of it.
    text = (ROOT / "install" / installer).read_text(encoding="utf-8")
    assert "DEVICE_AUTH_" not in text
