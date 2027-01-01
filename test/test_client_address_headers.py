"""A visitor cannot choose the address OpenAlgo sees (GHSA-c33p-3pm9-m7pm).

The ban list, the webhook IP allowlist and the login records use this address.
nginx, as our installers set it up, writes X-Real-IP, appends to
X-Forwarded-For, and passes every other header of the visitor on.
"""

from __future__ import annotations

from unittest.mock import patch

import pytest
from flask import Flask
from werkzeug.test import Client, create_environ

from services.strategy_module.webhook import ip_allowed
from utils import ip_helper, security_middleware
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


def through_cloudflare(visitor: str, **sent: str) -> dict[str, str]:
    """What Cloudflare passes on when ``visitor`` sends ``sent``: it names them in two headers."""
    earlier = sent.pop("X_Forwarded_For", None)
    forwarded = f"{earlier}, {visitor}" if earlier else visitor
    return {**sent, "X_Forwarded_For": forwarded, "CF_Connecting_IP": visitor}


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
    assert seen(through_nginx(str(network[7]), **through_cloudflare(VISITOR))) == VISITOR


def test_a_claim_sent_through_cloudflare_is_not_read(behind_proxy):
    sent = through_cloudflare(VISITOR, X_Forwarded_For=CLAIMED, True_Client_IP=CLAIMED)

    assert seen(through_nginx(CLOUDFLARE, **sent)) == VISITOR


@pytest.mark.parametrize("tunnel", ["127.0.0.1", "::1"])
def test_a_claim_sent_through_a_tunnel_is_not_read(behind_proxy, tunnel):
    sent = {"X_Forwarded_For": f"{CLAIMED}, {VISITOR}", "CF_Connecting_IP": CLAIMED}

    assert seen(through_nginx(tunnel, **sent)) == VISITOR


def test_a_cloudflare_worker_is_a_visitor(behind_proxy):
    """Cloudflare names a Worker of another account by this one address."""
    sent = through_cloudflare(WORKER, X_Forwarded_For=CLAIMED)

    assert seen(through_nginx(CLOUDFLARE, **sent)) == WORKER
    assert seen(through_nginx("127.0.0.1", **sent)) == WORKER
    assert seen({name.replace("_", "-"): value for name, value in sent.items()}) == WORKER


def test_cloudflare_before_a_proxy_that_drops_earlier_entries(behind_proxy):
    """Caddy and Traefik replace X-Forwarded-For by default and pass the rest on."""
    assert seen({"X-Forwarded-For": CLOUDFLARE, "CF-Connecting-IP": VISITOR}) == VISITOR


@pytest.mark.parametrize("named", [None, "unknown", "", "1.2.3.4:5"])
def test_cloudflare_that_names_nobody_is_seen_as_cloudflare(behind_proxy, named):
    sent = {} if named is None else {"CF_Connecting_IP": named}

    assert seen(through_nginx(CLOUDFLARE, **sent)) == CLOUDFLARE


def test_a_long_list_of_claims_costs_nothing(behind_proxy):
    claims = ", ".join([CLAIMED] * 1000)

    with patch.object(ip_helper, "_parse_ip", wraps=ip_helper._parse_ip) as parse:
        assert seen(through_nginx("127.0.0.1", X_Forwarded_For=f"{claims}, {VISITOR}")) == VISITOR

    assert parse.call_count <= 4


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
    assert ip_allowed(seen(through_nginx(CLOUDFLARE, **through_cloudflare(CLAIMED))), allowlist)
