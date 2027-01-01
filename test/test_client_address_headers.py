"""A visitor cannot choose the address OpenAlgo sees (GHSA-c33p-3pm9-m7pm).

The ban list, the webhook IP allowlist and the login records use this address.
nginx, as our installers set it up, writes X-Real-IP, appends to
X-Forwarded-For, and passes every other header of the visitor on.
"""

from __future__ import annotations

import pytest
from flask import Flask
from werkzeug.test import Client, create_environ

from services.strategy_module.webhook import ip_allowed
from utils import security_middleware
from utils.ip_helper import CLOUDFLARE_NETWORKS, get_real_ip, get_real_ip_from_environ

VISITOR = "203.0.113.66"
CLAIMED = "192.0.2.10"
CLOUDFLARE = "172.68.10.20"
WORKER = "2a06:98c0:3600::103"


def through_nginx(connected: str, **sent: str) -> dict[str, str]:
    """The headers OpenAlgo receives when ``connected`` sends ``sent`` to our nginx."""
    headers = {name.replace("_", "-"): value for name, value in sent.items()}
    earlier = headers.pop("X-Forwarded-For", None)
    return {
        **headers,
        "X-Real-IP": connected,
        "X-Forwarded-For": f"{earlier}, {connected}" if earlier else connected,
    }


def seen(headers: dict[str, str], peer: str = "") -> str:
    environ = create_environ("/", headers=headers)
    environ["REMOTE_ADDR"] = peer
    return get_real_ip_from_environ(environ)


@pytest.fixture
def behind_proxy(monkeypatch):
    monkeypatch.setenv("TRUST_PROXY_HEADERS", "TRUE")


FORGED = ["CF_Connecting_IP", "True_Client_IP", "X_Client_IP", "X_Real_IP", "X_Forwarded_For"]


@pytest.mark.parametrize("header", FORGED)
@pytest.mark.parametrize("peer", ["", "127.0.0.1", "172.17.0.1"])
def test_a_visitor_cannot_claim_another_address(behind_proxy, header, peer):
    assert seen(through_nginx(VISITOR, **{header: CLAIMED}), peer) == VISITOR


@pytest.mark.parametrize("network", CLOUDFLARE_NETWORKS, ids=str)
def test_a_visitor_through_cloudflare_is_seen_as_the_visitor(behind_proxy, network):
    edge = str(network[7])

    assert seen(through_nginx(edge, X_Forwarded_For=VISITOR)) == VISITOR


@pytest.mark.parametrize("through", [CLOUDFLARE, "127.0.0.1", "::1"])
def test_a_claim_sent_through_cloudflare_or_a_tunnel_is_not_read(behind_proxy, through):
    sent = {"X_Forwarded_For": f"{CLAIMED}, {VISITOR}", "CF_Connecting_IP": CLAIMED}

    assert seen(through_nginx(through, **sent)) == VISITOR


@pytest.mark.parametrize("through", [CLOUDFLARE, "127.0.0.1"])
def test_a_cloudflare_worker_is_a_visitor_and_not_one_more_proxy(behind_proxy, through):
    assert seen(through_nginx(through, X_Forwarded_For=f"{CLAIMED}, {WORKER}")) == WORKER


@pytest.mark.parametrize("earlier", [None, "unknown", "", "1.2.3.4:5"])
def test_cloudflare_without_a_usable_visitor_is_seen_as_cloudflare(behind_proxy, earlier):
    sent = {} if earlier is None else {"X_Forwarded_For": earlier}

    assert seen(through_nginx(CLOUDFLARE, **sent)) == CLOUDFLARE


def test_a_proxy_that_only_appends_to_forwarded_for(behind_proxy):
    assert seen({"X-Forwarded-For": f"{CLAIMED}, {VISITOR}"}, "127.0.0.1") == VISITOR


@pytest.mark.parametrize(
    "headers", [{}, {"X-Real-IP": "nonsense"}, {"X-Forwarded-For": " , "}, {"X-Real-IP": ""}]
)
def test_a_proxy_that_names_nobody_leaves_the_connecting_address(behind_proxy, headers):
    assert seen(headers, "10.0.0.5") == "10.0.0.5"


def test_an_ipv4_visitor_in_ipv6_form_is_the_same_address(behind_proxy):
    assert seen(through_nginx(f"::ffff:{VISITOR}")) == VISITOR


@pytest.mark.parametrize("header", FORGED)
def test_without_a_proxy_no_header_is_read(monkeypatch, header):
    monkeypatch.delenv("TRUST_PROXY_HEADERS", raising=False)

    assert seen({header.replace("_", "-"): CLAIMED}, VISITOR) == VISITOR


def test_a_request_and_its_environ_give_the_same_address(behind_proxy):
    with Flask(__name__).test_request_context(headers=through_nginx(VISITOR)):
        assert get_real_ip() == VISITOR


@pytest.mark.parametrize("header", FORGED)
def test_a_banned_visitor_stays_banned(behind_proxy, monkeypatch, header):
    monkeypatch.setattr(
        security_middleware.IPBan, "is_ip_banned", staticmethod(lambda ip: ip == VISITOR)
    )
    app = Flask(__name__)
    app.add_url_rule("/", view_func=lambda: "reached")
    client = Client(security_middleware.SecurityMiddleware(app.wsgi_app))

    answer = client.get("/", headers=through_nginx(VISITOR, **{header: CLAIMED}))

    assert answer.status_code == 403


@pytest.mark.parametrize("header", FORGED)
def test_the_webhook_allowlist_holds(behind_proxy, header):
    allowlist = [f"{CLAIMED}/32"]

    assert not ip_allowed(seen(through_nginx(VISITOR, **{header: CLAIMED})), allowlist)
    assert ip_allowed(seen(through_nginx(CLAIMED)), allowlist)
    assert ip_allowed(seen(through_nginx(CLOUDFLARE, X_Forwarded_For=CLAIMED)), allowlist)
