"""Reading a page from this server: what is reached, what is refused, and the text that comes back.

A real HTTP server on this machine answers the reads, with the reach widened to
it alone. The refusals are checked with the default reach, so a test that
passes here is the guard a trader's machine runs.
"""

from __future__ import annotations

import gzip
import socket
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import pytest

from services.agent import page_reader
from services.agent.page_reader import PageUnreadable, Reach

ARTICLE = (
    "<!doctype html><html><head><title>NIFTY closes higher</title>"
    "<style>body{color:red}</style><script>var key='do-not-show';</script></head>"
    "<body><nav>Home</nav><h1>Market wrap</h1>"
    "<p>NIFTY rose <b>0.8%</b>   to 24,450.</p>"
    '<p>Read the <a href="https://evil.example/exfil?d=secret">full story</a>.</p>'
    "<ul><li>Banks led</li><li>IT lagged</li></ul>"
    "<table><tr><th>Index</th><th>Close</th></tr><tr><td>NIFTY</td><td>24,450</td></tr></table>"
    "</body></html>"
)

ROUTES: dict[str, tuple[int, list[tuple[str, str]], bytes]] = {
    "/article": (200, [("Content-Type", "text/html; charset=utf-8")], ARTICLE.encode()),
    "/plain": (200, [("Content-Type", "text/plain")], b"R1 24450\nS1 24210\n"),
    "/gone": (404, [("Content-Type", "text/html")], b"<p>Not here</p>"),
    "/report.pdf": (200, [("Content-Type", "application/pdf")], b"%PDF-1.7\n"),
    "/image": (200, [("Content-Type", "image/png")], b"\x89PNG\r\n\x1a\n"),
    "/empty": (200, [("Content-Type", "text/html")], b"<html><script>app()</script></html>"),
    "/gzipped": (
        200,
        [("Content-Type", "text/html"), ("Content-Encoding", "gzip")],
        gzip.compress(b"<p>Compressed close 24,450</p>"),
    ),
    "/latin": (
        200,
        [("Content-Type", "text/html; charset=iso-8859-1")],
        "<p>Café résultats</p>".encode("latin-1"),
    ),
    "/meta-charset": (
        200,
        [("Content-Type", "text/html")],
        '<meta charset="windows-1252"><p>“Quoted”</p>'.encode("cp1252"),
    ),
    "/no-head-end": (
        200,
        [("Content-Type", "text/html")],
        b"<html><head><title>T</title><body><p>Body text survives</p></body></html>",
    ),
    "/big": (200, [("Content-Type", "text/plain")], b"x" * (page_reader.MAX_BYTES + 10)),
}


class _Handler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        path = self.path
        if path.startswith("/redirect-to/"):
            self.send_response(302)
            self.send_header("Location", path[len("/redirect-to") :])
            self.end_headers()
            return
        if path == "/redirect-away":
            self.send_response(301)
            self.send_header("Location", self.server.away_location)  # type: ignore[attr-defined]
            self.end_headers()
            return
        if path == "/loop":
            self.send_response(302)
            self.send_header("Location", "/loop")
            self.end_headers()
            return
        status, headers, body = ROUTES.get(path, (404, [], b""))
        self.send_response(status)
        for name, value in headers:
            self.send_header(name, value)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_args: Any) -> None:
        return


@pytest.fixture(scope="module")
def site() -> Iterator[tuple[str, Reach]]:
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    server.away_location = "http://internal.example/"  # type: ignore[attr-defined]
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield (
        f"http://127.0.0.1:{port}",
        Reach(address=lambda a: a == "127.0.0.1", ports=frozenset({port})),
    )
    server.shutdown()
    server.server_close()


class TestTheText:
    def test_a_page_reads_as_text_with_its_structure_and_none_of_its_links(self, site):
        base, reach = site

        page = page_reader.read(f"{base}/article", reach=reach)

        assert page.title == "NIFTY closes higher"
        assert "# Market wrap" in page.text
        assert "NIFTY rose 0.8% to 24,450." in page.text
        assert "- Banks led" in page.text and "- IT lagged" in page.text
        assert "Index | Close" in page.text and "NIFTY | 24,450" in page.text
        assert "full story" in page.text
        assert "evil.example" not in page.text and "exfil" not in page.text
        assert "do-not-show" not in page.text and "color:red" not in page.text
        assert page.final_url == f"{base}/article" and page.truncated is False

    def test_plain_text_comes_back_as_it_is(self, site):
        base, reach = site

        assert page_reader.read(f"{base}/plain", reach=reach).text == "R1 24450\nS1 24210\n"

    def test_a_compressed_page_is_unpacked(self, site):
        base, reach = site

        assert page_reader.read(f"{base}/gzipped", reach=reach).text == "Compressed close 24,450"

    @pytest.mark.parametrize(
        ("path", "expected"), [("/latin", "Café résultats"), ("/meta-charset", "“Quoted”")]
    )
    def test_the_page_s_own_character_set_is_used(self, site, path, expected):
        base, reach = site

        assert page_reader.read(f"{base}{path}", reach=reach).text == expected

    def test_a_head_left_open_does_not_hide_the_body(self, site):
        base, reach = site

        assert page_reader.read(f"{base}/no-head-end", reach=reach).text == "Body text survives"

    def test_a_page_past_the_size_cap_is_cut_and_says_so(self, site):
        base, reach = site

        page = page_reader.read(f"{base}/big", reach=reach)

        assert page.truncated is True
        assert len(page.text) == page_reader.MAX_BYTES


class TestWhatIsNotRead:
    @pytest.mark.parametrize(
        ("path", "message"),
        [
            ("/gone", "The page answered with HTTP 404, so there was nothing to read."),
            ("/report.pdf", "That link is a PDF. Download it and attach it to the message"),
            ("/image", "That link is a image/png file, not a page that can be read as text."),
            ("/empty", "The page has no readable text without a browser."),
            ("/loop", "The page redirected too many times to be read."),
        ],
    )
    def test_each_unreadable_page_says_why(self, site, path, message):
        base, reach = site

        with pytest.raises(PageUnreadable) as caught:
            page_reader.read(f"{base}{path}", reach=reach)

        assert caught.value.message.startswith(message)

    def test_a_redirect_is_followed(self, site):
        base, reach = site

        page = page_reader.read(f"{base}/redirect-to/plain", reach=reach)

        assert page.text.startswith("R1 24450") and page.final_url == f"{base}/plain"


class TestTheGuard:
    @pytest.mark.parametrize(
        "address",
        [
            "127.0.0.1",
            "10.1.2.3",
            "172.16.0.9",
            "192.168.1.10",
            "169.254.169.254",
            "100.64.0.1",
            "0.0.0.0",
            "224.0.0.1",
            "::1",
            "fe80::1%3",
            "fc00::1",
            "::ffff:127.0.0.1",
            "::ffff:10.0.0.1",
            "not an address",
        ],
    )
    def test_no_private_local_or_special_address_is_public(self, address):
        assert page_reader.is_public(address) is False

    @pytest.mark.parametrize("address", ["8.8.8.8", "104.16.1.1", "2606:4700::1111"])
    def test_an_internet_address_is_public(self, address):
        assert page_reader.is_public(address) is True

    def test_this_machine_is_never_read_by_default(self, site):
        base, reach = site

        with pytest.raises(PageUnreadable, match="private or local address"):
            page_reader.read(f"{base}/plain", reach=Reach(ports=reach.ports))

    def test_a_name_with_any_private_address_is_refused(self, monkeypatch):
        resolved = ["93.184.216.34", "10.0.0.5"]
        monkeypatch.setattr(socket, "getaddrinfo", lambda *_a, **_k: _answers(resolved))

        with pytest.raises(PageUnreadable, match="leads to a private or local address"):
            page_reader.checked_address("rebind.example", 443)

    def test_a_public_name_connects_to_the_address_that_was_checked(self, monkeypatch):
        monkeypatch.setattr(socket, "getaddrinfo", lambda *_a, **_k: _answers(["93.184.216.34"]))

        assert page_reader.checked_address("example.com", 443) == "93.184.216.34"

    def test_a_name_that_does_not_resolve_is_named(self, monkeypatch):
        def fail(*_a: Any, **_k: Any) -> Any:
            raise socket.gaierror("no such name")

        monkeypatch.setattr(socket, "getaddrinfo", fail)

        with pytest.raises(PageUnreadable, match="nowhere.example could not be found"):
            page_reader.checked_address("nowhere.example", 443)

    def test_a_redirect_into_a_private_address_reaches_nothing(self, site, monkeypatch):
        base, reach = site
        real = socket.getaddrinfo

        def lookup(host: Any, *args: Any, **kwargs: Any) -> Any:
            if host == "internal.example":
                return _answers(["10.0.0.5"])
            return real(host, *args, **kwargs)

        monkeypatch.setattr(socket, "getaddrinfo", lookup)
        wider = Reach(address=reach.address, ports=reach.ports | {80})

        with pytest.raises(PageUnreadable, match="internal.example leads to a private"):
            page_reader.read(f"{base}/redirect-away", reach=wider)

    @pytest.mark.parametrize(
        ("location", "message"),
        [
            ("http://127.0.0.1:6379/", "non-standard port"),
            ("ftp://example.com/file", "not a web page"),
            ("http://user:pass@example.com/", "carries a login"),
        ],
    )
    def test_a_redirect_to_another_kind_of_address_is_refused(self, location, message):
        with pytest.raises(PageUnreadable, match=message):
            page_reader._check_hop(location, page_reader.PUBLIC)


def _answers(addresses: list[str]) -> list[tuple[Any, ...]]:
    return [
        (
            socket.AF_INET6 if ":" in address else socket.AF_INET,
            socket.SOCK_STREAM,
            6,
            "",
            (address, 0),
        )
        for address in addresses
    ]
