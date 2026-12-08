"""A token the broker refused is told apart from a check that failed (issue #2564).

The broker plugins turn a refused token, a timeout and an outage into the same
empty or error result, so resuming a session could not tell a session that
had ended from a broker that did not answer. The shared client's response hook
records the broker's own refusal, inside a watch only.
"""

import httpx
import pytest

from utils import httpx_client


@pytest.fixture
def broker(monkeypatch):
    """The broker's side of every request the shared client sends."""
    answers: list[httpx.Response | Exception] = []

    def handle(self, request):
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", handle)
    return answers


@pytest.fixture
def client():
    built = httpx_client._create_http_client()
    yield built
    built.close()


def test_a_401_is_recorded_inside_a_watch(broker, client):
    broker.append(httpx.Response(401, json={"message": "Unauthorized"}))

    with httpx_client.watch_for_refused_token() as refused:
        response = client.get("https://broker.example/funds")

    assert response.status_code == 401
    assert refused == ["broker.example: status 401"]


def test_a_session_expired_body_on_a_200_is_recorded_and_still_readable(broker, client):
    body = '{"stat":"Not_Ok","emsg":"Session Expired :  Invalid Session Key"}'
    broker.append(httpx.Response(200, text=body))

    with httpx_client.watch_for_refused_token() as refused:
        response = client.get("https://broker.example/limits")

    assert refused == ["broker.example: session expired"]
    # The hook read the body; the plugin still reads all of it.
    assert response.json()["emsg"] == "Session Expired :  Invalid Session Key"


@pytest.mark.parametrize("status", [429, 503])
def test_a_rate_limit_or_an_outage_is_never_a_refusal(broker, client, status):
    broker.append(httpx.Response(status, text="token expired? try again later"))

    with httpx_client.watch_for_refused_token() as refused:
        client.get("https://broker.example/funds")

    assert refused == []


def test_a_timeout_is_never_a_refusal(broker, client):
    broker.append(httpx.ReadTimeout("timed out"))

    with httpx_client.watch_for_refused_token() as refused:
        with pytest.raises(httpx.ReadTimeout):
            client.get("https://broker.example/funds")

    assert refused == []


def test_a_valid_answer_is_not_a_refusal(broker, client):
    broker.append(httpx.Response(200, json={"availablecash": "100.00"}))

    with httpx_client.watch_for_refused_token() as refused:
        client.get("https://broker.example/funds")

    assert refused == []


class _Body(httpx.SyncByteStream):
    """A response body that records whether anything read it."""

    def __init__(self, text):
        self.text = text
        self.read = False

    def __iter__(self):
        self.read = True
        yield self.text.encode()


def test_outside_a_watch_the_body_is_not_read(broker, client):
    """Every other request, under eventlet above all, is left as it was: a
    streamed body stays unread until its caller reads it."""
    outside, inside = _Body("Session Expired"), _Body("Session Expired")
    size = {"content-length": str(len("Session Expired"))}
    broker.append(httpx.Response(200, headers=size, stream=outside))
    broker.append(httpx.Response(200, headers=size, stream=inside))

    with client.stream("GET", "https://broker.example/a"):
        assert outside.read is False
    with httpx_client.watch_for_refused_token() as refused:
        with client.stream("GET", "https://broker.example/b") as watched:
            assert inside.read is True
            assert watched.read() == b"Session Expired"

    assert refused == ["broker.example: session expired"]


class _Chunks(httpx.SyncByteStream):
    """A chunked body of many 1 KiB chunks that counts how many were taken."""

    def __init__(self, chunks, tail=b""):
        self.total = chunks
        self.tail = tail
        self.taken = 0
        self.closed = False

    def __iter__(self):
        for _ in range(self.total):
            self.taken += 1
            yield b"x" * 1024
        if self.tail:
            self.taken += 1
            yield self.tail

    def close(self):
        self.closed = True


def test_a_chunked_body_is_scanned_up_to_the_limit_only_and_stays_whole(broker, client):
    """No Content-Length (chunked or HTTP/2): the watch takes at most the limit
    from the wire, and the caller still gets every byte."""
    body = _Chunks(1000)
    broker.append(httpx.Response(200, stream=body))

    with httpx_client.watch_for_refused_token() as refused:
        with client.stream("GET", "https://broker.example/big") as watched:
            assert body.taken == 64
            assert len(watched.read()) == 1000 * 1024

    assert refused == []
    assert body.closed is True


def test_a_session_ended_message_in_a_chunked_reply_is_recorded(broker, client):
    body = _Chunks(2, tail=b'{"emsg": "Session Expired"}')
    broker.append(httpx.Response(200, stream=body))

    with httpx_client.watch_for_refused_token() as refused:
        response = client.get("https://broker.example/chunked")

    assert refused == ["broker.example: session expired"]
    assert response.content.endswith(b'"Session Expired"}')
    assert len(response.content) == 2 * 1024 + len(b'{"emsg": "Session Expired"}')


def test_an_encoded_body_over_the_declared_limit_is_left_unread(broker, client):
    body = _Body("Session Expired")
    headers = {"content-encoding": "gzip", "content-length": str(64 * 1024 + 1)}
    broker.append(httpx.Response(200, headers=headers, stream=body))

    with httpx_client.watch_for_refused_token() as refused:
        with client.stream("GET", "https://broker.example/gz"):
            assert body.read is False

    assert refused == []


def test_a_body_at_the_limit_is_still_scanned(broker, client):
    body = "Session Expired".ljust(64 * 1024)
    broker.append(httpx.Response(200, text=body))

    with httpx_client.watch_for_refused_token() as refused:
        client.get("https://broker.example/edge")

    assert refused == ["broker.example: session expired"]


def test_a_watch_ends_with_its_block(broker, client):
    broker.append(httpx.Response(401))
    with httpx_client.watch_for_refused_token() as refused:
        pass

    client.get("https://broker.example/funds")

    assert refused == []
