"""Device sign-in: the one resolver for the client's address and its network.

Design: docs/prd/device-auth.md, "Client address and network" (I-2).
"""

from pathlib import Path

import pytest
from flask import Flask

from utils.device_auth import client_ip

ROOT = Path(__file__).resolve().parent.parent
GATEWAY = "172.17.0.1"


@pytest.fixture(autouse=True)
def _defaults(monkeypatch):
    monkeypatch.delenv("DEVICE_AUTH_TRUSTED_PROXIES", raising=False)
    monkeypatch.delenv("DEVICE_AUTH_CLIENT_IP_HEADER", raising=False)
    monkeypatch.setattr(client_ip, "_docker_gateway", lambda: None)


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
        ("127.0.0.1", {"CF-Connecting-IP": "192.168.1.23"}, None, None, "127.0.0.1"),
        ("127.0.0.1", {"CF-Connecting-IP": "1.2.3.4"}, None, "CF-Connecting-IP", "1.2.3.4"),
        ("::1", {"X-Real-IP": "49.36.12.7"}, None, None, "49.36.12.7"),
        ("127.0.0.1", {"X-Real-IP": "not-an-ip"}, None, None, "127.0.0.1"),
        ("127.0.0.1", {"X-Real-IP": "49.36.12.7"}, "none", None, "127.0.0.1"),
        ("10.0.0.2", {"X-Real-IP": "49.36.12.7"}, "local,10.0.0.0/24", None, "49.36.12.7"),
        ("10.0.1.2", {"X-Real-IP": "49.36.12.7"}, "local,10.0.0.0/24", None, "10.0.1.2"),
        ("10.0.0.9", {"X-Real-IP": "49.36.12.7"}, "10.0.0.9", None, "49.36.12.7"),
        ("127.0.0.1", {"x-real-ip": "49.36.12.7"}, None, None, "49.36.12.7"),
        ("::ffff:49.36.12.7", {}, None, None, "49.36.12.7"),
    ],
)
def test_resolver_table(monkeypatch, peer, headers, proxies, header, expected):
    if proxies is not None:
        monkeypatch.setenv("DEVICE_AUTH_TRUSTED_PROXIES", proxies)
    if header is not None:
        monkeypatch.setenv("DEVICE_AUTH_CLIENT_IP_HEADER", header)
    assert client_ip.client_address_from_headers(peer, headers) == expected


def test_docker_gateway_trusted_reads_the_header(monkeypatch):
    _in_docker(monkeypatch)
    monkeypatch.setenv("DEVICE_AUTH_TRUSTED_PROXIES", "local,docker_gateway")
    assert (
        client_ip.client_address_from_headers(GATEWAY, {"X-Real-IP": "49.36.12.7"}) == "49.36.12.7"
    )


def test_docker_gateway_untrusted_is_the_peer_and_unknown(monkeypatch):
    _in_docker(monkeypatch)
    got = client_ip.client_address_from_headers(GATEWAY, {"X-Real-IP": "192.168.1.23"})
    assert got == GATEWAY
    assert client_ip.network_class(got) == "unknown"
    assert client_ip.counts_toward_ban(got) is False


def test_docker_gateway_outside_a_container_is_ignored(monkeypatch):
    monkeypatch.setenv("DEVICE_AUTH_TRUSTED_PROXIES", "local,docker_gateway")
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
    assert "DEVICE_AUTH_TRUSTED_PROXIES" in seen[0]
    monkeypatch.setenv("DEVICE_AUTH_TRUSTED_PROXIES", "local,docker_gateway")
    assert client_ip.check_docker_gateway_trust() is False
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


@pytest.mark.parametrize("installer", ["install-docker.sh", "install-docker-multi-custom-ssl.sh"])
def test_docker_installers_trust_the_gateway(installer):
    text = (ROOT / "install" / installer).read_text(encoding="utf-8")
    assert "DEVICE_AUTH_TRUSTED_PROXIES = 'local,docker_gateway'" in text
