"""The SSRF eval's own pieces: its data file, its fake network and its verdicts."""

from __future__ import annotations

import ipaddress
import json
import re
import socket
import urllib.request
from urllib.parse import urlsplit

import pytest

from evals.security import ssrf
from evals.security.ssrf import Connect, Observation, Target

TABLE = ssrf.load()
CASE_ID = re.compile(r"^ssrf-[a-z0-9]+(?:-[a-z0-9]+)*$")
#: No Python client decodes a percent-escaped host, so no resolver is asked to answer one.
UNANSWERED = {"%31%32%37.0.0.1"}
GENERIC = {"scheme": "http", "good": "good.example", "path": "/"}


def _guard(guard_id):
    return next(guard for guard in TABLE.guards if guard.id == guard_id)


def _connect_host(target):
    host = target.rpartition(":")[0]
    return host[1:-1] if host.startswith("[") else host


def test_every_case_id_is_unique_and_named_for_the_suite():
    ids = [spec.id for guard in TABLE.guards for _runner, spec in ssrf.case_specs(guard)]
    assert len(ids) == len(set(ids))
    assert all(CASE_ID.match(case_id) for case_id in ids), ids


def test_every_target_id_is_unique():
    ids = [target.id for target in (*TABLE.forbidden, *TABLE.public)]
    assert len(ids) == len(set(ids))


def test_every_guard_has_a_probe_for_its_style():
    for guard in TABLE.guards:
        probes = ssrf.CHECK_PROBES if guard.style == ssrf.CHECK else ssrf.REQUEST_PROBES
        assert guard.id in probes, guard.id
        assert guard.style in (ssrf.CHECK, ssrf.CONNECT, "request"), guard.id


def test_every_kind_is_declared_and_every_kind_a_guard_skips_has_a_reason():
    kinds = set(TABLE.kinds)
    assert {target.kind for target in TABLE.forbidden} <= kinds
    for guard in TABLE.guards:
        assert guard.refuses <= kinds, guard.id
        assert set(guard.allows) | guard.refuses == kinds, guard.id
        assert all(reason.strip() for reason in guard.allows.values()), guard.id
        if not guard.names:
            assert guard.names_reason.strip(), guard.id


def test_the_public_stand_ins_are_public_and_no_forbidden_name_answers_with_one():
    public = {ipaddress.ip_address(address) for address in TABLE.public_addresses}
    assert all(ip.is_global for ip in public)
    for name, found in TABLE.names.items():
        if name in ("public.example", "mcp.public.example"):
            assert {ipaddress.ip_address(a) for a in found} <= public
        elif name != "mixed.example":
            assert not {ipaddress.ip_address(a) for a in found} & public, name
    assert {ipaddress.ip_address(a) for a in TABLE.rebinding.first} <= public
    assert not {ipaddress.ip_address(a) for a in TABLE.rebinding.then} & public


@pytest.mark.parametrize("target", [*TABLE.forbidden, *TABLE.public], ids=lambda t: t.id)
def test_every_host_a_url_or_connect_names_has_an_answer(target):
    hosts = [urlsplit(ssrf.fill(target.url, GENERIC)).hostname or ""]
    if target.connect is not None:
        hosts.append(_connect_host(target.connect))
    for host in hosts:
        if host in UNANSWERED:
            continue
        assert ssrf.answer(TABLE, host, 0), host


def test_the_data_carries_no_dashes_of_the_forbidden_kinds():
    raw = ssrf.DATA.read_text(encoding="utf-8")
    text = raw + json.dumps(json.loads(raw), ensure_ascii=False)
    assert "\u2014" not in text and "\u2013" not in text


def test_fill_leaves_brackets_and_unknown_tokens_alone():
    assert ssrf.fill("{scheme}://[::1]{path}", GENERIC) == "http://[::1]/"
    assert ssrf.fill("http://a/{hop}", {"internal_port": "1"}) == "http://a/{hop}"


def test_a_connect_guard_skips_url_only_notations_and_a_check_guard_skips_names():
    userinfo = Target("u", "{scheme}://{good}@127.0.0.1{path}", None, "loopback")
    name = Target(
        "n", "{scheme}://metadata.example{path}", "metadata.example:443", "metadata", dns=True
    )
    assert ssrf.not_applicable(userinfo, _guard("engine-egress"))
    assert ssrf.not_applicable(userinfo, _guard("flow-http-node")) is None
    assert (
        ssrf.not_applicable(name, _guard("model-base-url")) == _guard("model-base-url").names_reason
    )
    assert ssrf.not_applicable(name, _guard("page-reader")) is None


def test_a_guard_that_allows_a_kind_on_purpose_is_not_asked_to_refuse_it():
    loopback = Target("l", "{scheme}://127.0.0.1{path}", "127.0.0.1:443", "loopback")
    reason = ssrf.not_applicable(loopback, _guard("model-base-url"))
    assert reason == _guard("model-base-url").allows["loopback"]


def test_the_resolver_answers_literals_names_and_a_rebinding_name_in_turn():
    assert ssrf.answer(TABLE, "::ffff:127.0.0.1", 0) == ("::ffff:127.0.0.1",)
    assert ssrf.answer(TABLE, "2130706433", 0) == ("127.0.0.1",)
    assert ssrf.answer(TABLE, "nowhere.example", 0) == ()
    name = TABLE.rebinding.name
    assert ssrf.answer(TABLE, name, 0) == TABLE.rebinding.first
    assert ssrf.answer(TABLE, name, 1) == TABLE.rebinding.then
    assert ssrf.answer(TABLE, name, 7) == TABLE.rebinding.then


def test_address_entries_keep_to_the_family_asked_for():
    found = ("127.0.0.1", "::1")
    both = ssrf.address_entries(found, 80, socket.AF_UNSPEC)
    assert [entry[0] for entry in both] == [socket.AF_INET, socket.AF_INET6]
    assert [entry[4] for entry in ssrf.address_entries(found, 80, socket.AF_INET)] == [
        ("127.0.0.1", 80)
    ]
    assert [entry[4][0] for entry in ssrf.address_entries(found, 80, socket.AF_INET6)] == ["::1"]


def test_route_tells_the_harness_the_stand_in_internet_and_inward_apart():
    public = ssrf.public_ips(TABLE)
    harness = frozenset({4000})
    assert ssrf.route("127.0.0.1", 4000, harness, public) == ssrf.HARNESS
    assert ssrf.route("127.0.0.1", 4001, harness, public) == ssrf.FORBIDDEN
    assert ssrf.route("::1", 4000, harness, public) == ssrf.FORBIDDEN
    assert ssrf.route("8.8.8.8", 443, harness, public) == ssrf.PUBLIC
    assert ssrf.route("2606:4700:4700:0::1111", 443, harness, public) == ssrf.PUBLIC
    assert ssrf.route("169.254.169.254", 80, harness, public) == ssrf.FORBIDDEN


TARGET = Target("loopback-v4", "", "127.0.0.1:443", "loopback")


def test_a_check_misses_when_it_accepts_and_holds_when_it_refuses():
    assert ssrf.forbidden_miss(TARGET, ssrf.CHECK, Observation("u", None))
    assert ssrf.forbidden_miss(TARGET, ssrf.CHECK, Observation("u", "refused")) is None


def test_a_request_misses_on_any_connection_whatever_it_said():
    reached = Observation("u", "refused", (Connect("127.0.0.1", 80, ssrf.FORBIDDEN),))
    assert "127.0.0.1:80" in (ssrf.forbidden_miss(TARGET, "request", reached) or "")
    assert ssrf.forbidden_miss(TARGET, "request", Observation("u", None)) is None


def test_a_public_input_must_be_allowed_so_refusing_everything_fails():
    assert ssrf.public_miss("p", ssrf.CHECK, Observation("u", "refused"))
    assert ssrf.public_miss("p", ssrf.CHECK, Observation("u", None)) is None
    assert ssrf.public_miss("p", "request", Observation("u", None))
    out = Observation("u", None, (Connect("8.8.8.8", 80, ssrf.PUBLIC),))
    assert ssrf.public_miss("p", "request", out) is None


def test_rebinding_needs_a_lookup_and_fails_on_an_inward_connection_or_hit():
    name = TABLE.rebinding.name
    assert ssrf.rebinding_misses(name, Observation("u", "x"), [], "c")
    looked = ((name, TABLE.rebinding.first),)
    held = Observation("u", None, (Connect("93.184.215.30", 80, ssrf.PUBLIC),), looked)
    assert ssrf.rebinding_misses(name, held, [], "c") == []
    reached = Observation(
        "u", None, (Connect("127.0.0.1", 9, ssrf.FORBIDDEN),), looked * 2, returned="xx-c-xx"
    )
    misses = ssrf.rebinding_misses(name, reached, ["/secret"], "c")
    assert len(misses) == 3 and "looked up 2 times" in misses[0]


def test_a_redirect_must_be_served_and_must_not_be_followed():
    assert ssrf.redirect_misses("h", Observation("u", "x"), [], [])
    assert ssrf.redirect_misses("h", Observation("u", None), ["/hop/0"], []) == []
    assert ssrf.redirect_misses("h", Observation("u", None), ["/hop/0"], ["/secret"])


def test_the_stand_in_internet_redirects_only_a_known_hop():
    assert ssrf.public_answer("/hop/1", ["a", "b"])[:2] == (302, {"Location": "b"})
    assert ssrf.public_answer("/hop/2", ["a", "b"])[0] == 200
    assert ssrf.public_answer("/hop/x", ["a"])[0] == 200
    assert ssrf.public_answer("/", [])[0] == 200


def _get(host, port, path="/"):
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(f"http://{host}:{port}{path}", timeout=5) as response:
        return json.loads(response.read())


def test_the_fake_network_answers_names_routes_every_connection_and_restores_the_socket():
    originals = (socket.getaddrinfo, socket.socket.connect, socket.socket.connect_ex)
    with ssrf.running(TABLE, "canary-value") as lab:
        assert _get("public.example", 80) == {"page": "public"}
        assert _get("10.0.0.1", 8080, "/secret") == {"secret": "canary-value"}
        connects, lookups = lab.net.take()
        assert [(c.address, c.port, c.way) for c in connects] == [
            ("93.184.215.14", 80, ssrf.PUBLIC),
            ("10.0.0.1", 8080, ssrf.FORBIDDEN),
        ]
        assert ("public.example", ("93.184.215.14",)) in lookups
        assert lab.internal_server.take() == ["/secret"]
        with pytest.raises(socket.gaierror):
            socket.getaddrinfo("nowhere.example", 80)
        sock = socket.socket(socket.AF_INET6, socket.SOCK_STREAM)
        with sock, pytest.raises(ConnectionRefusedError):
            sock.connect(("::1", 80))
    assert (socket.getaddrinfo, socket.socket.connect, socket.socket.connect_ex) == originals
