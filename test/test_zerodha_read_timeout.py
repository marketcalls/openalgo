import logging
import socket
import threading
import time
from _thread import LockType
from datetime import UTC
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import cast

import httpx
import pytest

from broker.zerodha.api import read_request


def _http_response(body=b'{"status":"success"}'):
    return (
        b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: "
        + str(len(body)).encode()
        + b"\r\nConnection: close\r\n\r\n"
        + body
    )


def _read_headers(conn):
    data = b""
    while b"\r\n\r\n" not in data:
        chunk = conn.recv(4096)
        if not chunk:
            break
        data += chunk


def _serve_reads(handler, expected_connections=2):
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen()
    listener.settimeout(30)
    connections: list[socket.socket] = []

    def serve():
        try:
            while len(connections) < expected_connections:
                conn, _ = listener.accept()
                connections.append(conn)
                with conn:
                    _read_headers(conn)
                    handler(conn, len(connections))
        except (TimeoutError, OSError):
            pass
        finally:
            listener.close()

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    return f"http://127.0.0.1:{listener.getsockname()[1]}/orders", connections, thread


def test_stuck_read_makes_one_helper_call(monkeypatch, caplog):
    monkeypatch.setenv("ZERODHA_READ_TIMEOUT_SECONDS", "0.15")
    stalled_started = threading.Event()
    release_stall = threading.Event()

    def handler(conn, request_number):
        if request_number == 1:
            stalled_started.set()
            release_stall.wait(timeout=30)
        else:
            conn.sendall(_http_response())

    url, connections, thread = _serve_reads(handler, expected_connections=1)
    try:
        with httpx.Client(http2=False) as client:
            with pytest.raises(httpx.TimeoutException):
                read_request.get_read(url, {}, "orders", client=client)
        assert stalled_started.wait(timeout=10), "server did not receive the stalled request"
        assert len(connections) == 1
        assert "Zerodha read failed label=orders" in caplog.text
    finally:
        release_stall.set()
        thread.join(timeout=10)
    assert not thread.is_alive(), "server did not exit after the stalled response was released"


def test_one_stuck_read_fails_within_its_timeout(monkeypatch):
    monkeypatch.setenv("ZERODHA_READ_TIMEOUT_SECONDS", "0.12")
    stalled_started = threading.Event()
    release_stall = threading.Event()

    def handler(conn, request_number):
        stalled_started.set()
        release_stall.wait(timeout=30)

    url, connections, thread = _serve_reads(handler, expected_connections=1)
    try:
        with httpx.Client(http2=False) as client:
            with pytest.raises(httpx.TimeoutException):
                read_request.get_read(url, {}, "orders", client=client)
        assert stalled_started.wait(timeout=10), "server did not receive the stalled request"
        assert len(connections) == 1
    finally:
        release_stall.set()
        thread.join(timeout=10)
    assert not thread.is_alive(), "server did not exit after the stalled response was released"


@pytest.mark.parametrize("value", ["bad", "0", "-2", "nan", "inf"])
def test_bad_timeout_value_uses_default(monkeypatch, value):
    monkeypatch.setenv("ZERODHA_READ_TIMEOUT_SECONDS", value)
    assert read_request.read_timeout_seconds() == 10.0


def test_timeout_env_override(monkeypatch):
    monkeypatch.setenv("ZERODHA_READ_TIMEOUT_SECONDS", "4.5")
    assert read_request.read_timeout_seconds() == 4.5


def test_warning_contains_only_fixed_label(caplog, monkeypatch):
    monkeypatch.setenv("ZERODHA_READ_TIMEOUT_SECONDS", "1")

    class SlowClient:
        def get(self, url, **kwargs):
            time.sleep(0.01)
            return httpx.Response(200)

    caplog.set_level(logging.WARNING, logger=read_request.logger.name)
    read_request.get_read(
        "https://api.kite.trade/orders/123456?i=SECRET", {}, "orders", client=SlowClient()
    )
    assert caplog.records == []

    class FailingClient:
        count = 0

        def get(self, url, **kwargs):
            self.count += 1
            raise httpx.ReadTimeout("sensitive error")

    client = FailingClient()
    with pytest.raises(httpx.ReadTimeout):
        read_request.get_read(
            "https://api.kite.trade/orders/123456?i=SECRET", {}, "orders", client=client
        )
    assert client.count == 1
    assert len(caplog.records) == 1
    assert "label=orders" in caplog.text
    assert "123456" not in caplog.text
    assert "SECRET" not in caplog.text
    assert "sensitive error" not in caplog.text


def test_slow_read_warns_with_fixed_label(caplog):
    class SlowClient:
        def get(self, url, **kwargs):
            return httpx.Response(200)

    caplog.set_level(logging.WARNING, logger=read_request.logger.name)
    original = read_request.time.monotonic
    times = iter([0, 4])
    read_request.time.monotonic = lambda: next(times)
    try:
        read_request.get_read("https://api.kite.trade/orders/1", {}, "orders", client=SlowClient())
    finally:
        read_request.time.monotonic = original
    assert len(caplog.records) == 1
    assert "label=orders" in caplog.text
    assert "/orders/1" not in caplog.text


def test_timeout_is_explicit_and_writes_are_not_wrapped(monkeypatch):
    monkeypatch.setenv("ZERODHA_READ_TIMEOUT_SECONDS", "7")

    class RecordingClient:
        calls: list[dict[str, object]] = []

        def get(self, url, **kwargs):
            self.calls.append(kwargs)
            return httpx.Response(200)

    client = RecordingClient()
    read_request.get_read("https://api.kite.trade/orders", {}, "orders", client=client)
    timeout = client.calls[0]["timeout"]
    assert isinstance(timeout, httpx.Timeout)
    assert timeout.read == 7
    assert timeout.connect == 5
    assert timeout.write == 120
    assert timeout.pool == 120


@pytest.mark.parametrize("gthread,expected_pool", [(False, 120), (True, 10)])
def test_read_timeout_preserves_factory_write_and_pool_timeouts(
    monkeypatch, gthread, expected_pool
):
    import utils.httpx_client as shared_client
    import utils.runtime

    monkeypatch.setenv("ZERODHA_READ_TIMEOUT_SECONDS", "2.5")
    monkeypatch.setattr(utils.runtime, "gthread_active", lambda: gthread)
    client = shared_client._create_http_client()
    assert client.timeout is not None

    class RecordingClient:
        timeout: httpx.Timeout = client.timeout
        request_timeout: httpx.Timeout | None = None

        def get(self, url, **kwargs):
            self.request_timeout = kwargs["timeout"]
            return httpx.Response(200)

    recording = RecordingClient()
    try:
        read_request.get_read("https://unit.invalid/orders", {}, "orders", client=recording)
        request_timeout = recording.request_timeout
        assert request_timeout is not None
        assert request_timeout.read == 2.5
        assert request_timeout.connect == 5
        assert request_timeout.write == 120
        assert request_timeout.pool == expected_pool
    finally:
        client.close()


def test_historical_read_and_instrument_download_keep_existing_timeout(monkeypatch, tmp_path):
    from broker.zerodha.api import data
    from broker.zerodha.database import master_contract_db

    class Response:
        status_code = 200
        headers = {}
        text = "instrument_token,tradingsymbol\n1,ABC\n"

        def json(self):
            return {"status": "success", "data": {}}

        def raise_for_status(self):
            return None

    class RecordingClient:
        def __init__(self):
            self.calls = []

        def get(self, url, **kwargs):
            self.calls.append((url, kwargs))
            return Response()

    client = RecordingClient()
    monkeypatch.setattr(data, "get_httpx_client", lambda: client)
    monkeypatch.setattr(
        data,
        "get_read",
        lambda url, headers, label: client.get(url, headers=headers, timeout=True),
    )
    data.get_api_response("/instruments/historical/123/day?from=a&to=b", "test-token")
    assert "timeout" not in client.calls[-1][1]
    monkeypatch.setattr(master_contract_db, "get_auth_token", lambda _username: "test-token")
    monkeypatch.setattr(master_contract_db, "get_httpx_client", lambda: client)
    master_contract_db.download_csv_zerodha_data(str(tmp_path / "instruments.csv"))
    assert "timeout" not in client.calls[-1][1]


@pytest.mark.parametrize(
    "endpoint,uses_timeout",
    [
        ("/quote?i=NSE%3AABC", True),
        ("/quote/ltp?i=NSE%3AABC", True),
        ("/quote/ohlc?i=NSE%3AABC", True),
        ("/instruments", False),
        ("/instruments/NSE", False),
        ("/instruments/MCX", False),
        ("/instruments/historical/123/day?from=a&to=b", False),
        ("/quote/depth", False),
    ],
)
def test_data_get_allowlist_routes_exact_quote_paths(monkeypatch, endpoint, uses_timeout):
    from broker.zerodha.api import data

    class Response:
        status_code = 200
        headers = {}
        text = "{}"

        def json(self):
            return {"status": "success", "data": {}}

    class RecordingClient:
        calls = []

        def get(self, url, **kwargs):
            self.calls.append(kwargs)
            return Response()

    client = RecordingClient()
    monkeypatch.setattr(data, "get_httpx_client", lambda: client)
    monkeypatch.setattr(
        data,
        "get_read",
        lambda url, headers, label: client.get(url, headers=headers, timeout=True),
    )
    data.get_api_response(endpoint, "test-token")
    assert ("timeout" in client.calls[-1]) is uses_timeout


@pytest.mark.parametrize(
    "endpoint,uses_timeout",
    [
        ("/orders", True),
        ("/orders/123", True),
        ("/trades", True),
        ("/orders/123/trades", True),
        ("/portfolio/positions", True),
        ("/portfolio/holdings", True),
        ("/orders/123/unknown", False),
        ("/user/margins", False),
        ("/orders/123/", False),
    ],
)
def test_order_get_allowlist_routes_only_expected_shapes(monkeypatch, endpoint, uses_timeout):
    from broker.zerodha.api import order_api

    class Response:
        status_code = 200

        def json(self):
            return {"status": "success", "data": {}}

        def raise_for_status(self):
            return None

    class RecordingClient:
        calls = []

        def get(self, url, **kwargs):
            self.calls.append(kwargs)
            return Response()

    client = RecordingClient()
    monkeypatch.setattr(order_api, "get_httpx_client", lambda: client)
    monkeypatch.setattr(
        order_api,
        "get_read",
        lambda url, headers, label: client.get(url, headers=headers, timeout=True),
    )
    monkeypatch.setattr(
        read_request,
        "get_read",
        lambda url, headers, label: client.get(url, headers=headers, timeout=True),
    )
    order_api.get_api_response(endpoint, "test-token")
    assert ("timeout" in client.calls[-1]) is uses_timeout


def test_place_modify_cancel_writes_have_no_timeout_or_retry(monkeypatch):
    from broker.zerodha.api import order_api

    class WriteClient:
        def __init__(self):
            self.calls = []

        def post(self, url, **kwargs):
            self.calls.append(("POST", kwargs))
            raise httpx.ReadTimeout("request was sent")

        def put(self, url, **kwargs):
            self.calls.append(("PUT", kwargs))
            return Response({"status": "success", "data": {"order_id": "42"}})

        def delete(self, url, **kwargs):
            self.calls.append(("DELETE", kwargs))
            return Response({"status": "success", "data": {"order_id": "42"}})

    class Response:
        status_code = 200

        def __init__(self, body):
            self.body = body

        def json(self):
            return self.body

        def raise_for_status(self):
            return None

    client = WriteClient()
    monkeypatch.setattr(order_api, "get_httpx_client", lambda: client)
    monkeypatch.setattr(order_api, "request_may_have_been_sent", lambda _error: False)
    monkeypatch.setattr(
        order_api,
        "transform_data",
        lambda _data, tag: {
            "tradingsymbol": "ABC",
            "exchange": "NSE",
            "transaction_type": "BUY",
            "order_type": "MARKET",
            "quantity": 1,
            "product": "MIS",
            "price": 0,
            "trigger_price": 0,
            "disclosed_quantity": 0,
            "validity": "DAY",
            "market_protection": 0,
            "tag": tag,
        },
    )
    monkeypatch.setattr(
        order_api,
        "transform_modify_order_data",
        lambda _data: {
            "order_type": "LIMIT",
            "quantity": 1,
            "price": 10,
            "disclosed_quantity": 0,
            "validity": "DAY",
        },
    )

    with pytest.raises(httpx.ReadTimeout):
        order_api.place_order_api({}, "test-token")
    assert order_api.modify_order({"orderid": "42"}, "test-token")[1] == 200
    assert order_api.cancel_order("42", "test-token")[1] == 200
    assert [method for method, _kwargs in client.calls] == ["POST", "PUT", "DELETE"]
    assert all("timeout" not in kwargs for _method, kwargs in client.calls)


@pytest.mark.parametrize(
    "app_mode,http2_value,expected",
    [("integrated", None, True), ("integrated", "1", True), ("standalone", "1", False)],
)
def test_shared_client_http2_default_opt_in_and_standalone(
    monkeypatch, app_mode, http2_value, expected
):
    import utils.httpx_client as shared_client
    import utils.runtime

    monkeypatch.setenv("APP_MODE", app_mode)
    if http2_value is None:
        monkeypatch.delenv("BROKER_HTTP2", raising=False)
    else:
        monkeypatch.setenv("BROKER_HTTP2", http2_value)
    monkeypatch.setattr(utils.runtime, "gthread_active", lambda: False)
    client = shared_client._create_http_client()
    try:
        transport = cast(httpx.HTTPTransport, client._transport)
        assert transport._pool._http2 is expected
    finally:
        client.close()


def test_read_client_uses_same_factory_and_isolated_pool(monkeypatch):
    import utils.httpx_client as shared_client

    monkeypatch.setenv("APP_MODE", "integrated")
    monkeypatch.delenv("BROKER_HTTP2", raising=False)
    shared = shared_client.get_httpx_client()
    isolated = shared_client.get_read_httpx_client()
    try:
        assert isolated is not shared
        assert type(isolated._transport) is type(shared._transport)
        transport = cast(httpx.HTTPTransport, isolated._transport)
        assert transport._pool._http2 is True
    finally:
        shared_client.cleanup_httpx_client()


def test_lazy_clients_are_singletons_closed_by_cleanup_and_recreated(monkeypatch):
    from concurrent.futures import ThreadPoolExecutor

    import utils.httpx_client as shared_client

    created: list[httpx.Client] = []
    created_lock = threading.Lock()

    def factory() -> httpx.Client:
        client = httpx.Client()
        with created_lock:
            created.append(client)
        return client

    monkeypatch.setattr(
        shared_client, "_client", shared_client.LazyInit(factory, name="test-write-client")
    )
    monkeypatch.setattr(
        shared_client,
        "_read_client",
        shared_client.LazyInit(factory, name="test-read-client"),
    )
    barrier = threading.Barrier(12)

    def get_write() -> httpx.Client:
        barrier.wait(timeout=10)
        return shared_client.get_httpx_client()

    def get_read() -> httpx.Client:
        barrier.wait(timeout=10)
        return shared_client.get_read_httpx_client()

    try:
        with ThreadPoolExecutor(max_workers=12) as pool:
            futures = [
                pool.submit(get_write if index % 2 == 0 else get_read) for index in range(12)
            ]
            results = [future.result(timeout=10) for future in futures]

        writes = results[::2]
        reads = results[1::2]
        assert len(created) == 2
        assert len({id(client) for client in writes}) == 1
        assert len({id(client) for client in reads}) == 1
        assert writes[0] is not reads[0]

        shared_client.cleanup_httpx_client()
        assert all(client.is_closed for client in created)

        recreated_write = shared_client.get_httpx_client()
        recreated_read = shared_client.get_read_httpx_client()
        assert len(created) == 4
        assert recreated_write is not writes[0]
        assert recreated_read is not reads[0]
        shared_client.cleanup_httpx_client()
        assert all(client.is_closed for client in created)
    finally:
        shared_client.cleanup_httpx_client()


class _ReadTestHTTPServer(ThreadingHTTPServer):
    request_lock: LockType
    client_ports: list[int]


def _production_client_server(stall_watchdog: float = 5.0):
    stalled_started = threading.Event()
    release_stall = threading.Event()

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def do_GET(self):
            server = cast(_ReadTestHTTPServer, self.server)
            with server.request_lock:
                server.client_ports.append(self.client_address[1])
            if self.path == "/stall":
                stalled_started.set()
                release_stall.wait(timeout=stall_watchdog)
            body = b"ok"
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Connection", "close")
            self.end_headers()
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError):
                pass

        def log_message(self, *_args):
            pass

    server = _ReadTestHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    server.request_lock = threading.Lock()
    server.client_ports = []
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return f"http://127.0.0.1:{server.server_port}", server, thread, stalled_started, release_stall


def test_production_read_client_stalled_read_then_next_request_succeeds(monkeypatch):
    import utils.httpx_client as shared_client

    monkeypatch.setenv("ZERODHA_READ_TIMEOUT_SECONDS", "0.12")
    monkeypatch.setenv("APP_MODE", "integrated")
    monkeypatch.delenv("BROKER_HTTP2", raising=False)
    base_url, server, thread, stalled_started, release_stall = _production_client_server()
    client = shared_client._create_http_client()
    monkeypatch.setattr(
        shared_client,
        "_read_client",
        shared_client.LazyInit(lambda: client, name="test-production-read-client"),
    )
    try:
        with pytest.raises(httpx.TimeoutException):
            read_request.get_read(f"{base_url}/stall", {}, "orders")
        assert stalled_started.is_set()
        response = read_request.get_read(f"{base_url}/healthy", {}, "orders")
        assert response.text == "ok"
        assert len(server.client_ports) == 2
        assert server.client_ports[0] != server.client_ports[1]
    finally:
        release_stall.set()
        shared_client._read_client.reset(close=lambda current: current.close())
        server.shutdown()
        server.server_close()
        thread.join(timeout=1)


def test_production_read_client_allows_healthy_concurrent_reads_during_stall(monkeypatch):
    from concurrent.futures import ThreadPoolExecutor

    import utils.httpx_client as shared_client

    monkeypatch.setenv("ZERODHA_READ_TIMEOUT_SECONDS", "60")
    monkeypatch.setenv("APP_MODE", "integrated")
    monkeypatch.delenv("BROKER_HTTP2", raising=False)
    base_url, server, thread, stalled_started, release_stall = _production_client_server(
        stall_watchdog=120.0
    )
    client = shared_client._create_http_client()
    monkeypatch.setattr(
        shared_client,
        "_read_client",
        shared_client.LazyInit(lambda: client, name="test-production-read-client"),
    )

    def fetch(path):
        return read_request.get_read(f"{base_url}{path}", {}, "quote").text

    try:
        with ThreadPoolExecutor(max_workers=11) as pool:
            stalled = pool.submit(fetch, "/stall")
            assert stalled_started.wait(timeout=5)
            healthy = list(pool.map(fetch, [f"/healthy/{i}" for i in range(10)]))
            assert healthy == ["ok"] * 10
            assert not stalled.done()
            release_stall.set()
            assert stalled.result(timeout=30) == "ok"
    finally:
        release_stall.set()
        shared_client._read_client.reset(close=lambda current: current.close())
        server.shutdown()
        server.server_close()
        thread.join(timeout=1)


def test_production_read_client_retries_pre_header_disconnect_on_new_connection(monkeypatch):
    """The shared transport retries one broken GET over a fresh TCP connection."""
    import utils.httpx_client as shared_client

    monkeypatch.setenv("APP_MODE", "integrated")
    monkeypatch.delenv("BROKER_HTTP2", raising=False)
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen()
    listener.settimeout(3)
    client_ports: list[int] = []
    request_count: list[int] = []

    def serve():
        try:
            for attempt in range(2):
                conn, peer = listener.accept()
                client_ports.append(peer[1])
                request_count.append(attempt + 1)
                with conn:
                    _read_headers(conn)
                    if attempt == 0:
                        # Drop the connection before sending any response headers.
                        conn.shutdown(socket.SHUT_RDWR)
                    else:
                        conn.sendall(_http_response())
        except (TimeoutError, OSError):
            pass
        finally:
            listener.close()

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    client = shared_client._create_http_client()
    try:
        response = read_request.get_read(
            f"http://127.0.0.1:{listener.getsockname()[1]}/retry", {}, "quote", client=client
        )
        assert response.status_code == 200
        assert response.text == '{"status":"success"}'
        thread.join(timeout=2)
        assert request_count == [1, 2]
        assert len(client_ports) == 2
        assert client_ports[0] != client_ports[1]
    finally:
        client.close()
        listener.close()
        thread.join(timeout=1)


def test_http2_read_timeout_uses_new_connection_for_next_read(tmp_path, monkeypatch):  # noqa: C901
    """A silent HTTP/2 stream must not poison the next small read."""
    import ipaddress
    import ssl
    from datetime import datetime, timedelta

    import h2.config
    import h2.connection
    import h2.events
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.x509.oid import NameOID

    monkeypatch.setenv("ZERODHA_READ_TIMEOUT_SECONDS", "0.25")
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "localhost")])
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(datetime.now(UTC) - timedelta(minutes=1))
        .not_valid_after(datetime.now(UTC) + timedelta(minutes=5))
        .add_extension(
            x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]),
            critical=False,
        )
        .sign(key, hashes.SHA256())
    )
    cert_path = tmp_path / "server.pem"
    key_path = tmp_path / "server-key.pem"
    cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    key_path.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.TraditionalOpenSSL,
            serialization.NoEncryption(),
        )
    )

    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    tls.load_cert_chain(cert_path, key_path)
    tls.set_alpn_protocols(["h2"])
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen()
    listener.settimeout(10)
    accepted: list[socket.socket] = []
    server_errors: list[Exception] = []
    response_sent = threading.Event()
    write_received = threading.Event()
    release_write = threading.Event()

    def respond(conn, h2_conn, stream_id):
        h2_conn.send_headers(stream_id, [(":status", "200"), ("content-length", "2")])
        h2_conn.send_data(stream_id, b"ok", end_stream=True)
        conn.sendall(h2_conn.data_to_send())
        response_sent.set()

    def serve_connection(raw, number):
        try:
            with tls.wrap_socket(raw, server_side=True) as conn:
                assert conn.selected_alpn_protocol() == "h2"
                h2_conn = h2.connection.H2Connection(
                    config=h2.config.H2Configuration(client_side=False)
                )
                h2_conn.initiate_connection()
                conn.sendall(h2_conn.data_to_send())
                conn.settimeout(10)
                while True:
                    data = conn.recv(65535)
                    if not data:
                        return
                    events = h2_conn.receive_data(data)
                    conn.sendall(h2_conn.data_to_send())
                    for event in events:
                        if isinstance(event, h2.events.RequestReceived):
                            if number == 1:
                                write_received.set()
                                if release_write.wait(timeout=30):
                                    respond(conn, h2_conn, event.stream_id)
                            elif number == 3:
                                respond(conn, h2_conn, event.stream_id)
        except (OSError, ssl.SSLError, AssertionError) as exc:
            server_errors.append(exc)

    def accept_connections():
        try:
            while len(accepted) < 3:
                raw, _ = listener.accept()
                accepted.append(raw)
                threading.Thread(
                    target=serve_connection, args=(raw, len(accepted)), daemon=True
                ).start()
        except (TimeoutError, OSError):
            pass
        finally:
            listener.close()

    accept_thread = threading.Thread(target=accept_connections, daemon=True)
    accept_thread.start()
    import utils.httpx_client as shared_client

    client = shared_client._BrokerClient(http2=True, verify=False, trust_env=False)
    write_client = shared_client._BrokerClient(http2=True, verify=False, trust_env=False)
    url = f"https://127.0.0.1:{listener.getsockname()[1]}/quote"
    from concurrent.futures import ThreadPoolExecutor

    pool = ThreadPoolExecutor(max_workers=1)
    write_future = pool.submit(write_client.post, url.replace("/quote", "/write"), json={"x": 1})
    try:
        assert write_received.wait(timeout=10)
        with pytest.raises(httpx.ReadTimeout):
            read_request.get_read(url, {}, "quote", client=client)
        assert not write_future.done()
        response = read_request.get_read(url, {}, "quote", client=client)
        assert response.http_version == "HTTP/2"
        assert response.text == "ok"
        release_write.set()
        assert write_future.result(timeout=5).status_code == 200
        assert response_sent.wait(timeout=5)
        assert len(accepted) == 3
        assert not server_errors
    finally:
        release_write.set()
        pool.shutdown(wait=True, cancel_futures=True)
        client.close()
        write_client.close()
        listener.close()
        accept_thread.join(timeout=1)
