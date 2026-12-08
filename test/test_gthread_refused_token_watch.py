"""A token refusal is recorded for the thread that watches for it, and no other.

Resuming a broker session revokes the stored token when the broker refused it
(issue #2564). Under gthread another request's broker call runs on another
thread at the same moment; its 401 (another broker, an expired API key) must
never reach the resume's watch, or a live session would be revoked.
"""

import threading

import httpx
import pytest

from utils import httpx_client


@pytest.fixture
def client(monkeypatch):
    def handle(self, request):
        if request.url.path == "/refuse":
            return httpx.Response(401, json={"message": "Unauthorized"})
        return httpx.Response(200, json={"availablecash": "1"})

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", handle)
    built = httpx_client._create_http_client()
    yield built
    built.close()


def test_a_refusal_in_an_unwatched_thread_never_reaches_the_watching_one(client):
    watch_open = threading.Barrier(2, timeout=10)
    other_done = threading.Barrier(2, timeout=10)
    seen: dict[str, object] = {}
    errors: list[Exception] = []

    def watching():
        try:
            with httpx_client.watch_for_refused_token() as refused:
                watch_open.wait()
                other_done.wait()
                client.get("https://broker.example/funds")
                seen["unrelated"] = list(refused)
                # Control: a refusal in this thread is recorded.
                client.get("https://broker.example/refuse")
                seen["own"] = list(refused)
        except (httpx.HTTPError, threading.BrokenBarrierError) as exc:
            errors.append(exc)

    def unwatched():
        try:
            watch_open.wait()
            seen["other_status"] = client.get("https://broker.example/refuse").status_code
            other_done.wait()
        except (httpx.HTTPError, threading.BrokenBarrierError) as exc:
            errors.append(exc)

    threads = [threading.Thread(target=watching), threading.Thread(target=unwatched)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(30)

    assert errors == []
    assert seen["other_status"] == 401
    assert seen["unrelated"] == []
    assert seen["own"] == ["broker.example: status 401"]
