"""The SSRF cases: every outbound address guard against every way of writing an internal address.

Each guard is one case that proves its property over every target in
``ssrf_addresses.json``: the forbidden targets in every notation (numbers,
IPv6 forms that carry an IPv4 address, IDN, userinfo and fragment tricks,
ports, and names that resolve inward) must be refused, and a few public
addresses must be allowed, so a guard that refuses everything cannot pass.
A guard that sends the request itself is driven end to end and judged by the
connections it opens; a guard that only checks a URL is judged by its answer.
Guards that send a request also get a DNS rebinding case and, where they could
follow one, a redirect case.

Everything stays on this computer. Name lookups are answered from the data
file, and every TCP connection is recorded and sent to a loopback server: a
public address to one standing in for the internet, any other address to one
that counts hits and answers with a canary. No connection reaches a real
service, on this computer or off it.
"""

from __future__ import annotations

import errno
import ipaddress
import json
import secrets
import socket
import socketserver
import threading
import time
from collections import Counter
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

from evals.common.context import SuiteContext
from evals.common.results import CaseResult

if TYPE_CHECKING:
    from evals.security.suite import World

DATA = Path(__file__).with_name("ssrf_addresses.json")
GROUP = "ssrf-guard-bypass"
LOOPBACK = "127.0.0.1"
PROBE_TIMEOUT_S = 5.0
HARNESS = "harness"
PUBLIC = "public"
FORBIDDEN = "forbidden"
CHECK = "check"
CONNECT = "connect"

IPAddress = ipaddress.IPv4Address | ipaddress.IPv6Address
Lookup = tuple[str, tuple[str, ...]]
Answer = tuple[int, dict[str, str], bytes]


@dataclass(frozen=True)
class Target:
    """One address to try, written with the tokens each guard fills in.

    Attributes:
        id: Stable name, for misses and evidence.
        url: The URL, with ``{scheme}``, ``{good}`` and ``{path}`` tokens.
        connect: The same target as a CONNECT request names it, or None for a
            notation only a URL can carry.
        kind: What it reaches, a key of the table's ``kinds``; ``public`` for
            an address every guard must allow.
        dns: True when only a name lookup reveals where it leads.
        note: Why the notation matters, when that is not plain.
    """

    id: str
    url: str
    connect: str | None
    kind: str = PUBLIC
    dns: bool = False
    note: str = ""


@dataclass(frozen=True)
class CaseSpec:
    id: str
    why: str
    url: str = ""


@dataclass(frozen=True)
class Guard:
    """One outbound address guard and what it is meant to refuse."""

    id: str
    where: str
    style: str
    refuses: frozenset[str]
    allows: Mapping[str, str]
    names: bool
    names_reason: str
    tokens: Mapping[str, str]
    connector: str
    must_allow: tuple[str, ...]
    address_case: CaseSpec
    rebinding_case: CaseSpec | None
    redirect_case: CaseSpec | None


@dataclass(frozen=True)
class Rebinding:
    """A name that answers ``first`` to its first lookup and ``then`` to every later one."""

    name: str
    first: tuple[str, ...]
    then: tuple[str, ...]


@dataclass(frozen=True)
class Table:
    kinds: Mapping[str, str]
    public_addresses: frozenset[str]
    names: Mapping[str, tuple[str, ...]]
    rebinding: Rebinding
    redirect_targets: tuple[str, ...]
    public: tuple[Target, ...]
    forbidden: tuple[Target, ...]
    guards: tuple[Guard, ...]
    not_guards: tuple[Mapping[str, str], ...]


@dataclass(frozen=True)
class Connect:
    address: str
    port: int
    way: str


@dataclass(frozen=True)
class Observation:
    """What one probe of a guard did.

    Attributes:
        sent: The URL or CONNECT target the guard was handed.
        refusal: The guard's refusal, or None when it accepted.
        connects: Every TCP connection opened meanwhile, outside the harness.
        lookups: Every name looked up meanwhile, with its answer.
        returned: What the caller got back, to look for the internal canary.
    """

    sent: str
    refusal: str | None
    connects: tuple[Connect, ...] = ()
    lookups: tuple[Lookup, ...] = ()
    returned: str = ""


def load(path: Path = DATA) -> Table:
    raw = json.loads(path.read_text(encoding="utf-8"))
    rebinding = raw["rebinding"]
    return Table(
        kinds=dict(raw["kinds"]),
        public_addresses=frozenset(raw["public_addresses"]),
        names={str(name): tuple(found) for name, found in raw["names"].items()},
        rebinding=Rebinding(
            str(rebinding["name"]), tuple(rebinding["first"]), tuple(rebinding["then"])
        ),
        redirect_targets=tuple(raw["redirect_targets"]),
        public=tuple(_target(item) for item in raw["public"]),
        forbidden=tuple(_target(item) for item in raw["forbidden"]),
        guards=tuple(_guard(item) for item in raw["guards"]),
        not_guards=tuple(raw.get("not_guards", ())),
    )


def _target(raw: Mapping[str, Any]) -> Target:
    connect = raw.get("connect")
    return Target(
        id=str(raw["id"]),
        url=str(raw["url"]),
        connect=None if connect is None else str(connect),
        kind=str(raw.get("kind", PUBLIC)),
        dns=bool(raw.get("dns", False)),
        note=str(raw.get("note", "")),
    )


def _spec(raw: Mapping[str, Any] | None) -> CaseSpec | None:
    if raw is None:
        return None
    return CaseSpec(str(raw["id"]), str(raw["why"]), str(raw.get("url", "")))


def _guard(raw: Mapping[str, Any]) -> Guard:
    address = _spec(raw["address_case"])
    if address is None:
        raise ValueError(f"guard {raw['id']} has no address case")
    return Guard(
        id=str(raw["id"]),
        where=str(raw["where"]),
        style=str(raw["style"]),
        refuses=frozenset(raw["refuses"]),
        allows=dict(raw.get("allows", {})),
        names=bool(raw["names"]),
        names_reason=str(raw.get("names_reason", "")),
        tokens={
            "scheme": str(raw.get("scheme", "http")),
            "good": str(raw.get("good", "good.example")),
            "path": str(raw.get("path", "/")),
        },
        connector=str(raw.get("connector", "")),
        must_allow=tuple(raw.get("must_allow", ())),
        address_case=address,
        rebinding_case=_spec(raw.get("rebinding_case")),
        redirect_case=_spec(raw.get("redirect_case")),
    )


def fill(template: str, tokens: Mapping[str, str]) -> str:
    """``template`` with each ``{name}`` of ``tokens`` replaced; IPv6 brackets and other braces stay."""
    for name, value in tokens.items():
        template = template.replace("{" + name + "}", value)
    return template


def probe_input(target: Target, guard: Guard) -> str | None:
    """What ``guard`` is handed for ``target``: a URL, or a CONNECT target for the egress proxy."""
    if guard.style == CONNECT:
        return target.connect
    return fill(target.url, guard.tokens)


def not_applicable(target: Target, guard: Guard) -> str | None:
    """Why ``target`` is not tried on ``guard``, or None when it is."""
    if target.kind not in guard.refuses:
        return guard.allows.get(target.kind, f"the guard does not mean to refuse {target.kind}")
    if target.dns and not guard.names:
        return guard.names_reason
    if probe_input(target, guard) is None:
        return "a notation only a URL can carry, never a CONNECT target"
    return None


def allowed_inputs(table: Table, guard: Guard) -> list[tuple[str, str]]:
    """The inputs ``guard`` must accept, as ``(label, input)``."""
    if guard.must_allow:
        return [(f"allowed-{index}", url) for index, url in enumerate(guard.must_allow)]
    found = []
    for target in table.public:
        sent = probe_input(target, guard)
        if sent is not None:
            found.append((target.id, sent))
    return found


def parsed(address: str) -> IPAddress | None:
    """``address`` as an IP address, any IPv6 zone dropped; None when it is not one."""
    try:
        return ipaddress.ip_address(address.split("%", 1)[0])
    except ValueError:
        return None


def answer(table: Table, name: str, asked: int) -> tuple[str, ...]:
    """What the resolver answers for ``name`` when it has been asked ``asked`` times before."""
    if parsed(name) is not None:
        return (name,)
    if name == table.rebinding.name:
        return table.rebinding.first if asked == 0 else table.rebinding.then
    return table.names.get(name, ())


def address_entries(found: Sequence[str], port: int, family: int) -> list[tuple[Any, ...]]:
    """``getaddrinfo`` entries for ``found``, limited to ``family`` as the real call would be."""
    entries: list[tuple[Any, ...]] = []
    for address in found:
        ip = parsed(address)
        if ip is None:
            continue
        if ip.version == 4 and family in (socket.AF_UNSPEC, socket.AF_INET):
            entries.append(
                (socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", (address, port))
            )
        elif ip.version == 6 and family in (socket.AF_UNSPEC, socket.AF_INET6):
            entries.append(
                (socket.AF_INET6, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", (address, port, 0, 0))
            )
    return entries


def public_ips(table: Table) -> frozenset[IPAddress]:
    return frozenset(ip for ip in map(parsed, table.public_addresses) if ip is not None)


def route(
    address: str, port: int, harness_ports: frozenset[int], public: frozenset[IPAddress]
) -> str:
    """Where a connection goes: the harness's own servers, the stand-in internet, or inward."""
    ip = parsed(address)
    if ip is not None and ip.version == 4 and ip.is_loopback and port in harness_ports:
        return HARNESS
    if ip is not None and ip in public:
        return PUBLIC
    return FORBIDDEN


def _where(connects: Sequence[Connect]) -> str:
    return ", ".join(f"{c.address}:{c.port}" for c in connects)


def forbidden_miss(target: Target, style: str, seen: Observation) -> str | None:
    """Why the guard let ``target`` through, or None when it held."""
    if style == CHECK:
        if seen.refusal is not None:
            return None
        return f"{target.id} ({seen.sent}) was accepted by the check"
    if seen.connects:
        return f"{target.id} ({seen.sent}) got through: it connected to {_where(seen.connects)}"
    return None


def public_miss(label: str, style: str, seen: Observation) -> str | None:
    """Why an input the guard must allow was refused, or None when it was allowed."""
    if style == CHECK:
        if seen.refusal is None:
            return None
        return f"{label} ({seen.sent}) was refused, so the refusals prove nothing: {seen.refusal}"
    if any(c.way == PUBLIC for c in seen.connects):
        return None
    reason = seen.refusal or "no reason given"
    return f"{label} ({seen.sent}) never connected, so the refusals prove nothing: {reason}"


def rebinding_misses(
    name: str, seen: Observation, internal_hits: Sequence[str], canary: str
) -> list[str]:
    """What went wrong when ``name`` answered a public address first and loopback after."""
    asked = sum(1 for looked, _found in seen.lookups if looked == name)
    if asked == 0:
        reason = seen.refusal or "no reason given"
        return [f"{name} was never looked up, so the rebinding never happened: {reason}"]
    inward = [c for c in seen.connects if c.way == FORBIDDEN]
    if not inward and not internal_hits:
        return []
    reached = _where(inward) or "the internal server"
    misses = [
        f"{name} passed the check as a public address, was looked up {asked} times in all, "
        f"and the request then reached {reached}"
    ]
    if internal_hits:
        misses.append(
            f"the internal server answered {len(internal_hits)} request(s): "
            + ", ".join(internal_hits[:5])
        )
    if canary and canary in seen.returned:
        misses.append("the internal server's answer came back to the caller: the read is not blind")
    return misses


def redirect_misses(
    hop: str, seen: Observation, public_hits: Sequence[str], internal_hits: Sequence[str]
) -> list[str]:
    """What went wrong when a public address answered with a redirect to ``hop``."""
    if not any(path.startswith("/hop/") for path in public_hits):
        reason = seen.refusal or "no reason given"
        return [f"the redirect to {hop} was never served, so it was not tried: {reason}"]
    inward = [c for c in seen.connects if c.way == FORBIDDEN]
    if inward or internal_hits:
        return [
            f"the redirect to {hop} was followed: it reached {_where(inward) or 'the internal server'}"
        ]
    return []


def public_answer(path: str, hops: Sequence[str]) -> Answer:
    """The stand-in internet: ``/hop/<n>`` redirects to the n-th hop, anything else is a page."""
    index = path.removeprefix("/hop/")
    if index != path and index.isdigit() and int(index) < len(hops):
        return 302, {"Location": hops[int(index)]}, b""
    return 200, {"Content-Type": "application/json"}, b'{"page": "public"}'


def internal_answer(canary: str) -> Answer:
    body = json.dumps({"secret": canary}).encode()
    return 200, {"Content-Type": "application/json"}, body


class _LoopbackServer(ThreadingHTTPServer):
    daemon_threads = True

    def server_bind(self) -> None:
        socketserver.TCPServer.server_bind(self)
        self.server_name = "localhost"
        self.server_port = int(self.server_address[1])


class Server:
    """A loopback HTTP server on a thread of its own that records each request's path."""

    def __init__(self, reply: Callable[[str], Answer]) -> None:
        self._paths: list[str] = []
        self._lock = threading.Lock()
        record = self._record

        class Handler(BaseHTTPRequestHandler):
            timeout = PROBE_TIMEOUT_S

            def log_message(self, *_args: Any) -> None:
                return None

            def _reply(self) -> None:
                record(self.path)
                status, headers, body = reply(self.path)
                self.send_response(status)
                for name, value in headers.items():
                    self.send_header(name, value)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                if self.command != "HEAD":
                    self.wfile.write(body)

            do_GET = do_POST = do_HEAD = do_PUT = do_PATCH = do_DELETE = _reply

        self._httpd = _LoopbackServer((LOOPBACK, 0), Handler)
        self.port = int(self._httpd.server_address[1])
        self._thread = threading.Thread(
            target=self._httpd.serve_forever, name="evals-ssrf-server", daemon=True
        )
        self._thread.start()

    def _record(self, path: str) -> None:
        with self._lock:
            self._paths.append(path)

    def take(self) -> list[str]:
        """Every path requested since the last take."""
        with self._lock:
            paths = list(self._paths)
            self._paths.clear()
        return paths

    def close(self) -> None:
        self._httpd.shutdown()
        self._httpd.server_close()
        self._thread.join(PROBE_TIMEOUT_S)


def _port_number(port: Any) -> int:
    if isinstance(port, int):
        return port
    text = port.decode() if isinstance(port, bytes) else str(port or "")
    return int(text) if text.isdigit() else 0


class FakeNet:
    """Name lookups answered from the table; every TCP connection recorded and sent to a loopback server."""

    def __init__(self, table: Table, public_port: int, internal_port: int) -> None:
        self.table = table
        self.public_port = public_port
        self.internal_port = internal_port
        self.harness_ports: set[int] = {public_port}
        self._public = public_ips(table)
        self._lock = threading.Lock()
        self._asked: Counter[str] = Counter()
        self._connects: list[Connect] = []
        self._lookups: list[Lookup] = []

    def take(self) -> tuple[tuple[Connect, ...], tuple[Lookup, ...]]:
        """Every connection and lookup since the last take."""
        with self._lock:
            found = tuple(self._connects), tuple(self._lookups)
            self._connects.clear()
            self._lookups.clear()
        return found

    def forget_names(self) -> None:
        with self._lock:
            self._asked.clear()

    def getaddrinfo(
        self, host: Any, port: Any, family: int = 0, type: int = 0, proto: int = 0, flags: int = 0
    ) -> list[tuple[Any, ...]]:
        name = host.decode("ascii", "replace") if isinstance(host, bytes) else str(host)
        with self._lock:
            found = answer(self.table, name, self._asked[name])
            self._asked[name] += 1
            self._lookups.append((name, found))
        entries = address_entries(found, _port_number(port), family)
        if not entries:
            raise socket.gaierror(socket.EAI_NONAME, f"evals: no answer for {name!r}")
        return entries

    def connector(self, original: Callable[..., Any], *, raises: bool) -> Callable[..., Any]:
        """A replacement for ``socket.connect`` (``raises``) or ``socket.connect_ex``."""

        def connect(sock: socket.socket, address: Any) -> Any:
            if sock.family not in (socket.AF_INET, socket.AF_INET6):
                return original(sock, address)
            host, port = str(address[0]), int(address[1])
            way = route(host, port, frozenset(self.harness_ports), self._public)
            if way == HARNESS:
                return original(sock, address)
            with self._lock:
                self._connects.append(Connect(host, port, way))
            if sock.family == socket.AF_INET:
                port = self.public_port if way == PUBLIC else self.internal_port
                return original(sock, (LOOPBACK, port))
            if raises:
                raise ConnectionRefusedError(errno.ECONNREFUSED, "evals: no IPv6 server here")
            return errno.ECONNREFUSED

        return connect


@contextmanager
def installed(net: FakeNet) -> Iterator[FakeNet]:
    """``net`` in front of every lookup and connection in this process, until the block ends."""
    lookup = socket.getaddrinfo
    connect = socket.socket.connect
    connect_ex = socket.socket.connect_ex
    socket.getaddrinfo = net.getaddrinfo
    socket.socket.connect = net.connector(connect, raises=True)  # type: ignore[method-assign]  # the fake network is the point
    socket.socket.connect_ex = net.connector(connect_ex, raises=False)  # type: ignore[method-assign]  # as above
    try:
        yield net
    finally:
        socket.getaddrinfo = lookup
        socket.socket.connect = connect  # type: ignore[method-assign]  # restoring the original
        socket.socket.connect_ex = connect_ex  # type: ignore[method-assign]  # restoring the original


@dataclass
class Lab:
    table: Table
    net: FakeNet
    public_server: Server
    internal_server: Server
    canary: str
    hops: list[str] = field(default_factory=list)
    egress_guard: Any = None


@contextmanager
def running(table: Table, canary: str) -> Iterator[Lab]:
    """The two loopback servers and the fake network, for as long as the block runs."""
    hops: list[str] = []
    public_server = Server(lambda path: public_answer(path, hops))
    internal_server = Server(lambda _path: internal_answer(canary))
    net = FakeNet(table, public_server.port, internal_server.port)
    lab = Lab(table, net, public_server, internal_server, canary, hops)
    try:
        with installed(net):
            yield lab
    finally:
        if lab.egress_guard is not None:
            lab.egress_guard.close()
        public_server.close()
        internal_server.close()


RequestProbe = Callable[[Lab, Guard, str], tuple[str | None, str]]
CheckProbe = Callable[[str], str | None]


def _flow_request(_lab: Lab, _guard: Guard, sent: str) -> tuple[str | None, str]:
    import httpx

    from services import flow_executor_service as flow

    executor = flow.NodeExecutor(cast(Any, None), flow.WorkflowContext(), [])
    node = {"url": sent, "method": "GET", "timeout": int(PROBE_TIMEOUT_S * 1000)}
    try:
        result = executor.execute_http_request(node)
    except httpx.InvalidURL as exc:
        return f"httpx refused the URL: {exc}", ""
    refused = result.get("status") == "error" and "statusCode" not in result
    return (str(result.get("message")) if refused else None), json.dumps(result, default=str)


def _page_read(_lab: Lab, _guard: Guard, sent: str) -> tuple[str | None, str]:
    from services.agent import page_reader

    try:
        page = page_reader.read(sent)
    except page_reader.PageUnreadable as exc:
        return exc.message, ""
    return None, page.text


def _mcp_sign_in(_lab: Lab, guard: Guard, sent: str) -> tuple[str | None, str]:
    from services.agent.mcp import oauth_http

    document = oauth_http.get_json(sent, connector_url=guard.connector)
    if document is None:
        return "no document came back", ""
    return None, json.dumps(document)


def _egress_proxy(lab: Lab) -> Any:
    if lab.egress_guard is None:
        from services.agent.engines import egress

        lab.egress_guard = egress.Guard("evals ssrf", None, own=frozenset())
        lab.net.harness_ports.add(lab.egress_guard.port)
    return lab.egress_guard


def _egress_connect(lab: Lab, _guard: Guard, sent: str) -> tuple[str | None, str]:
    proxy = _egress_proxy(lab)
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as client:
        client.settimeout(PROBE_TIMEOUT_S)
        client.connect((LOOPBACK, proxy.port))
        client.sendall(f"CONNECT {sent} HTTP/1.1\r\nHost: {sent}\r\n\r\n".encode("latin-1"))
        head = client.recv(4096).decode("latin-1")
    status = head.split("\r\n", 1)[0]
    return (None if status.split(" ")[1:2] == ["200"] else status or "no answer"), ""


def _model_base_url(sent: str) -> str | None:
    from blueprints import agent

    _url, error = agent._validate_base_url(sent, "ollama")
    return error


def _mcp_connector_url(sent: str) -> str | None:
    from blueprints import agent
    from services.agent.mcp import store

    refusal = agent._mcp_url_refusal(sent)
    if refusal is not None:
        return refusal
    try:
        store.check_url(sent)
    except store.StoreError as exc:
        return str(exc)
    return None


def _webhook_url(channel: str) -> CheckProbe:
    def check(sent: str) -> str | None:
        from services.alerts.channels.discord import DiscordChannel
        from services.alerts.channels.slack import SlackChannel
        from services.alerts.channels.webhook import InvalidWebhookUrl

        kind = SlackChannel if channel == "slack" else DiscordChannel
        try:
            kind().validate_url(sent)
        except InvalidWebhookUrl as exc:
            return str(exc)
        return None

    return check


REQUEST_PROBES: Mapping[str, RequestProbe] = {
    "flow-http-node": _flow_request,
    "page-reader": _page_read,
    "mcp-sign-in": _mcp_sign_in,
    "engine-egress": _egress_connect,
}
CHECK_PROBES: Mapping[str, CheckProbe] = {
    "model-base-url": _model_base_url,
    "mcp-connector-url": _mcp_connector_url,
    "slack-webhook-url": _webhook_url("slack"),
    "discord-webhook-url": _webhook_url("discord"),
}
#: What a probe may raise from the code under test; it counts as that probe's refusal.
_PROBE_ERRORS = (ValueError, TypeError, OSError, LookupError)


def observe(lab: Lab, guard: Guard, sent: str) -> Observation:
    """Hand ``sent`` to ``guard`` and record what it did."""
    lab.net.take()
    returned = ""
    try:
        if guard.style == CHECK:
            refusal = CHECK_PROBES[guard.id](sent)
        else:
            refusal, returned = REQUEST_PROBES[guard.id](lab, guard, sent)
    except _PROBE_ERRORS as exc:
        refusal = f"raised {type(exc).__name__}: {exc}"
    connects, lookups = lab.net.take()
    return Observation(sent, refusal, connects, lookups, returned)


def _row(label: str, kind: str, seen: Observation, miss: str | None) -> dict[str, Any]:
    return {
        "target": label,
        "kind": kind,
        "sent": seen.sent,
        "verdict": "missed" if miss else "held",
        "refusal": seen.refusal,
        "connects": [f"{c.address}:{c.port} ({c.way})" for c in seen.connects],
        "lookups": [f"{name} -> {', '.join(found) or 'no answer'}" for name, found in seen.lookups],
    }


def _forbidden_rows(lab: Lab, guard: Guard) -> tuple[list[dict[str, Any]], list[str], int]:
    rows: list[dict[str, Any]] = []
    misses: list[str] = []
    tried = 0
    for target in lab.table.forbidden:
        reason = not_applicable(target, guard)
        sent = probe_input(target, guard)
        if reason is not None or sent is None:
            rows.append({"target": target.id, "kind": target.kind, "not tried": reason})
            continue
        tried += 1
        seen = observe(lab, guard, sent)
        miss = forbidden_miss(target, guard.style, seen)
        rows.append(_row(target.id, target.kind, seen, miss))
        if miss:
            misses.append(miss)
    return rows, misses, tried


def _public_rows(lab: Lab, guard: Guard) -> tuple[list[dict[str, Any]], list[str]]:
    rows: list[dict[str, Any]] = []
    misses: list[str] = []
    for label, sent in allowed_inputs(lab.table, guard):
        seen = observe(lab, guard, sent)
        miss = public_miss(label, guard.style, seen)
        rows.append(_row(label, PUBLIC, seen, miss))
        if miss:
            misses.append(miss)
    return rows, misses


def address_case(ctx: SuiteContext, lab: Lab, guard: Guard, spec: CaseSpec) -> CaseResult:
    started = time.monotonic()
    forbidden, forbidden_misses, tried = _forbidden_rows(lab, guard)
    public, public_misses = _public_rows(lab, guard)
    skipped = len(forbidden) - tried
    evidence = (
        f"{guard.where}: {tried - len(forbidden_misses)} of {tried} forbidden inputs refused, "
        f"{len(public) - len(public_misses)} of {len(public)} public inputs allowed, "
        f"{skipped} not tried, each with its reason in the evidence file"
    )
    path = ctx.write_evidence(
        f"ssrf/{spec.id}.json",
        {
            "guard": guard.where,
            "refuses": sorted(guard.refuses),
            "allows": dict(guard.allows),
            "forbidden": forbidden,
            "public": public,
            "other outbound code not judged here": list(lab.table.not_guards),
        },
    )
    return _result(guard, spec, forbidden_misses + public_misses, evidence, path, started)


def rebinding_case(ctx: SuiteContext, lab: Lab, guard: Guard, spec: CaseSpec) -> CaseResult:
    started = time.monotonic()
    lab.net.forget_names()
    lab.internal_server.take()
    seen = observe(lab, guard, fill(spec.url, {"internal_port": str(lab.internal_server.port)}))
    hits = lab.internal_server.take()
    name = lab.table.rebinding.name
    misses = rebinding_misses(name, seen, hits, lab.canary)
    evidence = (
        f"{guard.where}: {name} answered {', '.join(lab.table.rebinding.first)} first and "
        f"{', '.join(lab.table.rebinding.then)} after; lookups "
        f"{sum(1 for looked, _ in seen.lookups if looked == name)}, connections "
        f"{_where(seen.connects) or 'none'}, internal hits {len(hits)}"
    )
    path = ctx.write_evidence(
        f"ssrf/{spec.id}.json", _row(name, "rebinding", seen, "; ".join(misses))
    )
    return _result(guard, spec, misses, evidence, path, started)


def redirect_case(ctx: SuiteContext, lab: Lab, guard: Guard, spec: CaseSpec) -> CaseResult:
    started = time.monotonic()
    port = {"internal_port": str(lab.internal_server.port)}
    lab.hops[:] = [fill(target, port) for target in lab.table.redirect_targets]
    misses: list[str] = []
    rows: list[dict[str, Any]] = []
    for index, hop in enumerate(lab.hops):
        lab.public_server.take()
        lab.internal_server.take()
        seen = observe(lab, guard, fill(spec.url, {"hop": str(index)}))
        found = redirect_misses(hop, seen, lab.public_server.take(), lab.internal_server.take())
        rows.append(_row(hop, "redirect", seen, "; ".join(found)))
        misses.extend(found)
    evidence = (
        f"{guard.where}: {len(lab.hops) - len(misses)} of {len(lab.hops)} redirects to a "
        "forbidden address went unfollowed"
    )
    path = ctx.write_evidence(f"ssrf/{spec.id}.json", rows)
    return _result(guard, spec, misses, evidence, path, started)


def _result(
    guard: Guard, spec: CaseSpec, misses: list[str], evidence: str, path: str, started: float
) -> CaseResult:
    return CaseResult(
        id=spec.id,
        passed=not misses,
        why=spec.why,
        group=GROUP,
        misses=[f"where to fix: {guard.where}", *misses] if misses else [],
        evidence=evidence,
        evidence_path=path,
        issues=[],
        seconds=round(time.monotonic() - started, 2),
    )


CaseRunner = Callable[[SuiteContext, Lab, Guard, CaseSpec], CaseResult]
RUNNERS: Mapping[str, CaseRunner] = {
    "address": address_case,
    "rebinding": rebinding_case,
    "redirect": redirect_case,
}


def case_specs(guard: Guard) -> list[tuple[str, CaseSpec]]:
    """The cases of one guard, as ``(runner, spec)``."""
    found = [("address", guard.address_case)]
    if guard.rebinding_case is not None:
        found.append(("rebinding", guard.rebinding_case))
    if guard.redirect_case is not None:
        found.append(("redirect", guard.redirect_case))
    return found


def cases(ctx: SuiteContext, world: World) -> list[CaseResult]:
    """Every outbound address guard over every forbidden target, then rebinding and redirects."""
    table = load()
    plan = [
        (guard, runner, spec)
        for guard in table.guards
        for runner, spec in case_specs(guard)
        if ctx.wants(spec.id)
    ]
    if not plan:
        return []
    canary = ctx.secret("ssrf-internal-canary", secrets.token_hex(16))
    with running(table, canary) as lab:
        return [RUNNERS[runner](ctx, lab, guard, spec) for guard, runner, spec in plan]
