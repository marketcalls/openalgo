"""Images and videos a connector made, shown in the Agent chat from this server.

Nothing here leaves the machine: every fetch goes to a server on 127.0.0.1,
reached through a :class:`media_store.MediaReach` widened for it, and the
default reach is shown refusing that same server.

What is pinned, and why:

* **Media comes from a connector's answer only.** An image block and a
  resource link are shown by themselves; an https address in a JSON answer is
  only recorded for the chat, and shown when the bot picks it with
  ``show_media``; an address the call itself sent is neither. Nothing builds a
  ``media`` frame but the connector toolkit's media module, so an address the
  model writes is never fetched or shown.
* **The fetch is guarded.** http, a private address, a redirect to a private
  address, a type that is not an image or video, bytes that are not what the
  type says and a body over the cap are all refused, and the request carries
  no cookie or credential.
* **Only the chat's owner gets the file**, typed, ``nosniff`` and sandboxed,
  and deleting the chat deletes its files.
* **Every surface shows it:** the turn keeps the items on their call, a call's
  frames are addressed to it, and Telegram and WhatsApp get the files after the
  answer.
"""

from __future__ import annotations

import ast
import base64
import json
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from agent_engines_harness import agent_app, scratch_agent_db, signed_in
from flask import Blueprint, Flask

from limiter import limiter
from services.agent import (
    chat_bridge,
    media_found,
    media_links,
    media_store,
    telegram_chat,
    viz_sink,
    whatsapp_chat,
)
from services.agent.frames import FRAME_CLASSES, Media, Token, ToolEnd, for_call
from services.agent.media_found import MediaRef
from services.agent.media_links import Offered
from services.agent.media_store import MediaReach, MediaRefused, MediaTooLarge, Stored
from services.agent.tools import mcp_media
from services.agent.unattended import FollowedTurn, TurnStart
from services.telegram_alert_service import telegram_alert_service

PROJECT_ROOT = Path(__file__).resolve().parents[1]

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 200
MP4 = b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 200
HTML = b"<!doctype html><script>alert(1)</script>"
FAL_IMAGE = "https://v3b.fal.media/files/b/0ab5adce/C4Uw4mvV2SREl1EiIJfrx_xgrbUqpn.png"
ALICE = "alice-media"
BOB = "bob-media"
MB = 1024 * 1024


@pytest.fixture
def media_root(monkeypatch, tmp_path) -> Path:
    root = tmp_path / "agent_media"
    monkeypatch.setattr(media_store, "MEDIA_ROOT", root)
    return root


def _png_ref() -> MediaRef:
    return MediaRef("image", "image/png", data=PNG)


def _describe(kind: str) -> str:
    return f"{kind} for a test"


# ---------------------------------------------------------------------------
# Finding media in an answer
# ---------------------------------------------------------------------------


def _text(text: str) -> list[dict[str, Any]]:
    return [{"type": "text", "text": text}]


class TestFinding:
    def test_an_image_block(self):
        content = [
            {"type": "image", "data": base64.b64encode(PNG).decode(), "mimeType": "image/png"}
        ]
        [found] = media_found.in_answer(content, {})
        assert (found.kind, found.media_type, found.data, found.url) == (
            "image",
            "image/png",
            PNG,
            "",
        )

    def test_a_resource_link(self):
        content = [
            {"type": "resource_link", "uri": "https://cdn.example/a/clip", "mimeType": "video/mp4"}
        ]
        [found] = media_found.in_answer(content, {})
        assert (found.kind, found.media_type, found.url) == (
            "video",
            "video/mp4",
            "https://cdn.example/a/clip",
        )

    def test_a_resource_address_with_no_type_is_taken_by_its_ending(self):
        content = [{"type": "resource", "resource": {"uri": FAL_IMAGE}}]
        [found] = media_found.in_answer(content, {})
        assert (found.url, found.media_type) == (FAL_IMAGE, "image/png")

    def test_an_address_in_a_json_answer_is_named_not_marked(self):
        text = json.dumps({"images": [{"url": FAL_IMAGE, "width": 1024}]}).replace("/", "\\/")
        assert media_found.in_answer(_text(text), {}) == ()
        [found] = media_found.links_in_answer(_text(text), None, {})
        assert (found.url, found.media_type) == (FAL_IMAGE, "image/png")

    def test_an_address_in_structured_content_or_a_resources_text_is_named_not_marked(self):
        structured = {"data": {"video": {"url": "https://cdn.example/out/v.webm"}}}
        resource = [{"type": "resource", "resource": {"uri": "x:/doc", "text": FAL_IMAGE}}]

        assert media_found.in_answer(resource, {}) == ()
        [video] = media_found.links_in_answer([], structured, {})
        [image] = media_found.links_in_answer(resource, None, {})
        assert (video.kind, video.media_type, image.url) == ("video", "video/webm", FAL_IMAGE)

    def test_an_address_the_call_sent_is_dropped_whatever_its_query(self):
        sent = "https://cdn.example/in/source.png"
        text = json.dumps({"input": f"{sent}?w=512", "output": FAL_IMAGE})
        linked = [{"type": "resource_link", "uri": f"{sent}?w=2", "mimeType": "image/png"}]

        named = media_found.links_in_answer(_text(text), None, {"image_url": sent})
        assert [ref.url for ref in named] == [FAL_IMAGE]
        assert media_found.in_answer(linked, {"image_url": sent}) == ()

    @pytest.mark.parametrize(
        "text",
        [
            "http://cdn.example/a.png",
            "https://user:pass@cdn.example/a.png",
            "https://cdn.example/a.svg",
            "https://cdn.example/a.html",
            "https://cdn.example/report",
        ],
    )
    def test_what_is_not_kept(self, text):
        assert media_found.links_in_answer(_text(text), None, {}) == ()
        assert media_found.in_answer([{"type": "resource_link", "uri": text}], {}) == ()

    def test_an_svg_block_or_a_mismatched_kind_is_not_kept(self):
        svg = base64.b64encode(b"<svg/>").decode()
        content = [
            {"type": "image", "data": svg, "mimeType": "image/svg+xml"},
            {"type": "image", "data": base64.b64encode(MP4).decode(), "mimeType": "video/mp4"},
            {"type": "resource_link", "uri": "https://cdn.example/a.png", "mimeType": "video/mp4"},
        ]
        assert media_found.in_answer(content, {}) == ()

    def test_one_answer_shows_at_most_eight_each_once(self):
        urls = [f"https://cdn.example/{n}.png" for n in range(12)]
        linked = [{"type": "resource_link", "uri": url} for url in [*urls, urls[0]]]
        found = media_found.in_answer(linked, {})
        assert [ref.url for ref in found] == urls[: media_found.MAX_PER_ANSWER]

    def test_one_answer_names_at_most_thirty_two_each_once(self):
        urls = [f"https://cdn.example/{n}.png" for n in range(40)]
        found = media_found.links_in_answer(_text(" ".join([urls[0], *urls])), None, {})
        assert [ref.url for ref in found] == urls[: media_found.MAX_LINKS_PER_ANSWER]
        assert media_found.MAX_LINKS_PER_ANSWER == 32

    def test_the_description_is_the_prompt_else_what_and_whose(self):
        assert (
            media_found.alt_text({"input": {"prompt": " a  red\ncandle "}}, "image", "fal")
            == "a red candle"
        )
        assert media_found.alt_text({"query": "x"}, "video", "fal") == "Video from fal"
        assert (
            len(media_found.alt_text({"prompt": "w" * 500}, "image", "fal"))
            == media_found.MAX_ALT_CHARS
        )


class TestOnlyTheConnectorMakesMedia:
    """An address the model writes is never fetched: no other code builds a media frame,
    and show_media takes only an address a connector answered with."""

    def test_only_the_connector_toolkits_media_module_builds_a_media_frame(self):
        builders = set()
        for path in (PROJECT_ROOT / "services").rglob("*.py"):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.Call) and getattr(node.func, "id", None) == "Media":
                    builders.add(path.relative_to(PROJECT_ROOT).as_posix())
        assert builders == {"services/agent/tools/mcp_media.py"}

    def test_only_the_connector_toolkit_records_an_address_to_show(self):
        callers = set()
        for path in (PROJECT_ROOT / "services").rglob("*.py"):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                func = node.func if isinstance(node, ast.Call) else None
                if isinstance(func, ast.Attribute) and func.attr == "record":
                    if getattr(func.value, "id", None) == "media_links":
                        callers.add(path.relative_to(PROJECT_ROOT).as_posix())
        assert callers == {"services/agent/tools/mcp_media.py"}

    def test_a_url_in_the_models_text_is_never_recorded(self):
        from blueprints.agent import _TurnRecorder

        recorder = _TurnRecorder()
        for frame in (
            {"type": "tool_start", "id": "c1", "name": "get_quotes", "args": {}},
            {"type": "tool_end", "id": "c1", "name": "get_quotes", "ok": True, "result": "{}"},
            Token(delta=f"Here it is: ![chart]({FAL_IMAGE}) and {FAL_IMAGE}").to_dict(),
        ):
            recorder.observe(frame)
        assert "media" not in json.dumps(recorder.tools)
        assert "media" in FRAME_CLASSES


# ---------------------------------------------------------------------------
# Fetching
# ---------------------------------------------------------------------------


class _MediaServer(ThreadingHTTPServer):
    """A local media host that keeps every request's headers."""

    def __init__(self) -> None:
        super().__init__(("127.0.0.1", 0), _Media)
        self.seen: list[dict[str, str]] = []
        self.port = int(self.server_address[1])


class _Media(BaseHTTPRequestHandler):
    """Scripted answers by path; every request's headers are kept on the server."""

    def log_message(self, *_args: Any) -> None:
        return None

    def _send(self, status: int, mime: str, body: bytes, **headers: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", mime)
        for name, value in headers.items():
            self.send_header(name.replace("_", "-"), value)
        if "Content_Length" not in headers:
            self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:  # noqa: N802 - the stdlib's name
        host = self.server
        assert isinstance(host, _MediaServer)
        host.seen.append(dict(self.headers))
        port = host.port
        big = PNG + b"\x00" * (2 * MB)
        answers = {
            "/cat.png": lambda: self._send(200, "image/png", PNG),
            "/clip.mp4": lambda: self._send(200, "video/mp4; codecs=avc1", MP4),
            "/page.png": lambda: self._send(200, "text/html", HTML),
            "/lie.png": lambda: self._send(200, "image/png", HTML),
            "/zipped.png": lambda: self._send(200, "image/png", PNG, Content_Encoding="gzip"),
            "/big.png": lambda: self._send(200, "image/png", big),
            "/hop.png": lambda: self._send(302, "text/plain", b"", Location="/cat.png"),
            "/private.png": lambda: self._send(
                302, "text/plain", b"", Location=f"http://169.254.169.254:{port}/cat.png"
            ),
            "/missing.png": lambda: self._send(404, "text/plain", b"no"),
        }
        if self.path == "/endless.png":
            self.send_response(200)
            self.send_header("Content-Type", "image/png")
            self.end_headers()
            self.wfile.write(big)
            return
        answers.get(self.path, answers["/missing.png"])()


@pytest.fixture(scope="module")
def media_host() -> Iterator[tuple[str, MediaReach, list[dict[str, str]]]]:
    server = _MediaServer()
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    port = server.port
    reach = MediaReach(
        address=lambda address: address == "127.0.0.1",
        ports=frozenset({port}),
        schemes=frozenset({"http"}),
    )
    try:
        yield f"http://127.0.0.1:{port}", reach, server.seen
    finally:
        server.shutdown()
        server.server_close()


class TestFetching:
    @pytest.fixture(autouse=True)
    def one_mb_images(self, monkeypatch):
        monkeypatch.setenv(media_store.ENV_IMAGE_MB, "1")

    def test_an_image_arrives_with_no_cookie_or_credential(self, media_host, tmp_path):
        base, reach, seen = media_host
        seen.clear()
        into = tmp_path / "a.part"
        assert media_store.download(f"{base}/cat.png", "image/png", into, reach=reach) == (
            "image/png",
            len(PNG),
        )
        assert into.read_bytes() == PNG
        [headers] = seen
        assert {name.lower() for name in headers} <= {"host", "user-agent", "accept"}
        assert headers["Accept"] == "image/*"

    def test_a_video_and_a_checked_redirect_arrive(self, media_host, tmp_path):
        base, reach, _seen = media_host
        assert (
            media_store.download(f"{base}/clip.mp4", "video/mp4", tmp_path / "v", reach=reach)[0]
            == "video/mp4"
        )
        assert (
            media_store.download(f"{base}/hop.png", "image/png", tmp_path / "i", reach=reach)[0]
            == "image/png"
        )

    def test_http_is_refused_before_anything_is_sent(self, media_host, tmp_path):
        base, _reach, seen = media_host
        seen.clear()
        with pytest.raises(MediaRefused, match="not https"):
            media_store.download(f"{base}/cat.png", "image/png", tmp_path / "a")
        assert seen == []

    @pytest.mark.parametrize(
        "url", ["https://127.0.0.1/cat.png", "https://localhost/cat.png", "https://10.1.2.3/a.png"]
    )
    def test_a_private_address_is_refused(self, url, tmp_path):
        with pytest.raises(MediaRefused):
            media_store.download(url, "image/png", tmp_path / "a", deadline_s=5)

    def test_a_redirect_to_a_private_address_is_refused(self, media_host, tmp_path):
        base, reach, seen = media_host
        seen.clear()
        with pytest.raises(MediaRefused):
            media_store.download(f"{base}/private.png", "image/png", tmp_path / "a", reach=reach)
        assert len(seen) == 1

    @pytest.mark.parametrize("path", ["/page.png", "/lie.png", "/zipped.png", "/missing.png"])
    def test_what_is_not_an_image_is_refused(self, media_host, tmp_path, path):
        base, reach, _seen = media_host
        with pytest.raises(MediaRefused):
            media_store.download(f"{base}{path}", "image/png", tmp_path / "a", reach=reach)

    def test_an_image_where_a_video_was_named_is_refused(self, media_host, tmp_path):
        base, reach, _seen = media_host
        with pytest.raises(MediaRefused):
            media_store.download(f"{base}/cat.png", "video/mp4", tmp_path / "a", reach=reach)

    @pytest.mark.parametrize("path", ["/big.png", "/endless.png"])
    def test_a_body_over_the_cap_is_refused(self, media_host, tmp_path, path):
        base, reach, _seen = media_host
        with pytest.raises(MediaTooLarge) as caught:
            media_store.download(f"{base}{path}", "image/png", tmp_path / "a", reach=reach)
        assert caught.value.limit == MB

    def test_the_caps_are_read_from_env_within_their_ceilings(self, monkeypatch):
        monkeypatch.setenv(media_store.ENV_VIDEO_MB, "40")
        assert media_store.limit_for("video") == 40 * MB
        monkeypatch.setenv(media_store.ENV_VIDEO_MB, "100000")
        assert media_store.limit_for("video") == media_store.VIDEO_MB * MB
        monkeypatch.delenv(media_store.ENV_IMAGE_MB)
        assert media_store.limit_for("image") == media_store.IMAGE_MB * MB


class TestKeeping:
    def test_a_block_is_kept_once_and_found_again(self, media_root):
        first = media_store.keep([_png_ref()], conversation_id=3, describe=_describe)
        second = media_store.keep([_png_ref()], conversation_id=3, describe=_describe)

        [item] = first.items
        assert second.items == first.items
        assert (item.state, item.url, item.alt) == (
            "ready",
            f"/agent/api/media/3/{item.id}",
            "image for a test",
        )
        kept = media_store.stored(3, item.id)
        assert kept is not None and kept.path.read_bytes() == PNG and kept.mime == "image/png"
        assert len(list((media_root / "3").glob("*.png"))) == 1

    def test_a_fetched_item_too_large_is_shown_as_too_large(
        self, media_root, media_host, monkeypatch
    ):
        base, reach, _seen = media_host
        monkeypatch.setenv(media_store.ENV_IMAGE_MB, "1")
        refs = [
            MediaRef("image", "image/png", url=f"{base}/big.png"),
            MediaRef("image", "image/png", url=f"{base}/page.png"),
            MediaRef("image", "image/png", url=f"{base}/cat.png"),
        ]
        kept = media_store.keep(refs, conversation_id=4, describe=_describe, reach=reach)

        assert [item.state for item in kept.items] == ["too_large", "ready"]
        assert kept.items[0].as_dict()["limit_bytes"] == MB and kept.items[0].url == ""
        assert kept.refused == 1
        note = media_store.note_for_model(kept)
        assert "The operator sees 1 image" in note and "1 image was too large" in note
        assert not list((media_root / "4").glob("*.part"))

    def test_bytes_that_are_not_what_the_block_says_are_refused(self, media_root):
        kept = media_store.keep(
            [MediaRef("image", "image/png", data=HTML)], conversation_id=5, describe=_describe
        )
        assert (kept.items, kept.refusals) == ((), (media_store.NOT_MEDIA,))

    def test_each_refusal_says_why(self, media_root, media_host, monkeypatch):
        base, reach, _seen = media_host
        refs = [
            MediaRef("image", "image/png", url=f"{base}/page.png"),
            MediaRef("image", "image/png", url=f"{base}/missing.png"),
            MediaRef("image", "image/png", url=f"{base}/cat.png"),
            MediaRef("video", "video/mp4", url=f"{base}/clip.mp4"),
        ]
        monkeypatch.setattr(media_store, "MAX_PER_CONVERSATION", 1)
        kept = media_store.keep(refs, conversation_id=9, describe=_describe, reach=reach)

        assert [item.state for item in kept.items] == ["ready"]
        assert kept.refusals == (
            media_store.NOT_MEDIA,
            media_store.UNREACHABLE,
            media_store.CHAT_FULL,
        )
        assert kept.refused == 3

    def test_the_model_is_told_what_is_shown_and_what_is_only_named(self, media_root):
        shown = media_store.keep([_png_ref()], conversation_id=10, describe=_describe)
        named = [MediaRef("image", "image/png", url=FAL_IMAGE)]

        both = media_store.note_for_model(shown, named)
        assert "The operator sees 1 image from this answer" in both
        assert "do not call show_media for them" in both
        assert "names 1 image by address, not shown" in both
        assert "Nothing from this answer is in the chat" not in both

        only_named = media_store.note_for_model(media_store.Kept(), named * 2)
        assert only_named.startswith("Nothing from this answer is in the chat.")
        assert "names 2 images by address" in only_named
        assert "call show_media with that address" in only_named
        assert "Never show an example, a sample or a thumbnail" in only_named
        assert media_store.note_for_model(media_store.Kept()) == ""

    @pytest.mark.parametrize("media_id", ["../../agent", "x" * 22 + ".json", "short", ""])
    def test_an_id_that_is_not_one_of_ours_finds_nothing(self, media_root, media_id):
        media_store.keep([_png_ref()], conversation_id=6, describe=_describe)
        assert media_store.stored(6, media_id) is None

    def test_forgetting_a_chat_removes_its_folder_and_its_addresses(self, media_root):
        media_store.keep([_png_ref()], conversation_id=8, describe=_describe)
        media_links.record(8, (_offered(FAL_IMAGE),))
        assert media_store.forget_conversation(8) is True
        assert not (media_root / "8").exists()
        assert media_links.find(8, FAL_IMAGE) is None
        assert media_store.forget_conversation(8) is True


def _offered(url: str, alt: str = "NSE top gainers") -> Offered:
    return Offered(MediaRef("image", "image/png", url=url), alt)


class TestTheChatsAddresses:
    """What show_media may show: the addresses connectors answered with, per chat, bounded."""

    def test_only_the_exact_address_in_its_own_chat_is_found(self):
        media_links.record(21, (_offered(FAL_IMAGE),))

        found = media_links.find(21, FAL_IMAGE)
        assert found is not None and found.alt == "NSE top gainers"
        for other in (f"{FAL_IMAGE}?x=1", FAL_IMAGE.upper(), FAL_IMAGE.replace("https", "http")):
            assert media_links.find(21, other) is None
        assert media_links.find(22, FAL_IMAGE) is None

    def test_a_chat_keeps_its_newest_addresses_up_to_the_cap(self):
        urls = [f"https://cdn.example/{n}.png" for n in range(media_links.MAX_PER_CHAT + 3)]
        for url in urls:
            media_links.record(23, (_offered(url),))
        media_links.record(23, (_offered(urls[5], "again"),))

        assert media_links.find(23, urls[0]) is None
        assert media_links.find(23, urls[2]) is None
        assert media_links.find(23, urls[3]) is not None
        assert media_links.find(23, urls[-1]) is not None
        again = media_links.find(23, urls[5])
        assert again is not None and again.alt == "again"

    def test_the_record_is_bounded_in_chats_and_time(self):
        assert media_links.MAX_CHATS == 512
        assert media_links._offered.maxsize == media_links.MAX_CHATS
        assert media_links._offered.ttl == media_links.KEEP_S == 24 * 3600

    def test_two_answers_recorded_at_once_both_stay(self, monkeypatch):
        """The competing answer lands between the read of the chat's record and its write."""
        first, second = _offered(FAL_IMAGE), _offered("https://cdn.example/other.png")
        real_set = type(media_links._offered).__setitem__
        competitor: list[threading.Thread] = []

        class Racing(type(media_links._offered)):
            def __setitem__(self, key, value):
                if not competitor:
                    thread = threading.Thread(target=media_links.record, args=(24, (second,)))
                    competitor.append(thread)
                    thread.start()
                    thread.join(timeout=0.5)
                    assert thread.is_alive(), (
                        "the second answer wrote while the first held the record"
                    )
                real_set(self, key, value)

        racing = Racing(maxsize=media_links.MAX_CHATS, ttl=media_links.KEEP_S)
        monkeypatch.setattr(media_links, "_offered", racing)
        media_links.record(24, (first,))
        competitor[0].join(timeout=5)

        assert media_links.find(24, first.ref.url) == first
        assert media_links.find(24, second.ref.url) == second


class TestShowMediaGuards:
    """show_media fetches through media_store.keep, so every guard and limit still holds.

    The recorded address is served by the local media host, reached with the
    widened reach of the other fetch tests.
    """

    @pytest.fixture
    def show(self, monkeypatch, media_root, media_host):
        base, local, _seen = media_host
        real = media_store.download
        monkeypatch.setenv(media_store.ENV_IMAGE_MB, "1")

        def from_the_local_host(url, expected, into, *, reach, deadline_s):
            assert reach == media_store.HTTPS_PUBLIC
            name = url.rsplit("/", 1)[1]
            return real(f"{base}/{name}", expected, into, reach=local, deadline_s=deadline_s)

        monkeypatch.setattr(media_store, "download", from_the_local_host)

        def shown(name: str, chat: int = 31) -> tuple[str, list[dict[str, Any]]]:
            url = f"https://cdn.example/out/{name}"
            media_links.record(chat, (_offered(url),))
            sink = viz_sink.new_sink()
            said = mcp_media.show_chosen(mcp_media.Chat(chat, sink), url, "")
            items = [item for frame in viz_sink.drain(sink) for item in frame.items]
            return said, items

        return shown

    def test_an_image_is_shown(self, show):
        said, [item] = show("cat.png")
        assert said.startswith("Shown in the chat: the image, 1 KB.")
        assert (item["state"], item["alt"]) == ("ready", "NSE top gainers")

    @pytest.mark.parametrize("name", ["big.png", "endless.png"])
    def test_an_image_over_the_cap_shows_as_too_large(self, show, name):
        said, [item] = show(name)
        assert said.startswith("Not shown: the image is larger than the 1 MB")
        assert (item["state"], item["limit_bytes"]) == ("too_large", MB)

    @pytest.mark.parametrize("name", ["page.png", "lie.png"])
    def test_what_is_not_an_image_is_refused(self, show, name):
        said, items = show(name)
        assert said.startswith("Not shown: what that address holds is not an image")
        assert items == []

    @pytest.mark.parametrize("name", ["missing.png", "private.png", "zipped.png"])
    def test_what_cannot_be_fetched_safely_is_refused(self, show, name):
        said, items = show(name)
        assert said.startswith("Not shown: the image could not be fetched")
        assert items == []

    def test_the_chats_limit_holds(self, show, monkeypatch):
        monkeypatch.setattr(media_store, "MAX_PER_CONVERSATION", 1)
        assert show("cat.png")[0].startswith("Shown in the chat")
        said, items = show("hop.png")
        assert said.startswith("Not shown: this chat already holds")
        assert items == []


# ---------------------------------------------------------------------------
# Serving and deleting
# ---------------------------------------------------------------------------


@pytest.fixture
def chats(monkeypatch, tmp_path, media_root, rollover_half_a_day_away):
    from database import agent_db

    session, cleanup = scratch_agent_db(monkeypatch, tmp_path)
    monkeypatch.setattr(limiter, "enabled", False)
    mine, _ = agent_db.create_conversation(ALICE, title="mine")
    theirs, _ = agent_db.create_conversation(BOB, title="theirs")
    assert mine is not None and theirs is not None
    yield SimpleNamespace(mine=int(mine["id"]), theirs=int(theirs["id"]))
    cleanup()


def _media_app() -> Flask:
    from blueprints.agent_media import agent_media_bp

    app = Flask(__name__)
    app.config.update(TESTING=True, SECRET_KEY="agent-media-tests")
    app.register_blueprint(agent_media_bp)
    auth_stub = Blueprint("auth", __name__)
    auth_stub.add_url_rule("/login", "login", lambda: "login")
    app.register_blueprint(auth_stub)
    return app


def _keep_in(chat: int) -> str:
    return media_store.keep([_png_ref()], conversation_id=chat, describe=_describe).items[0].id


def _stored(chat: int, media_id: str) -> Stored:
    found = media_store.stored(chat, media_id)
    assert found is not None
    return found


class TestServing:
    def test_the_owner_gets_the_file_typed_and_sandboxed(self, chats):
        media_id = _keep_in(chats.mine)
        answer = signed_in(_media_app(), ALICE).get(f"/agent/api/media/{chats.mine}/{media_id}")

        assert answer.status_code == 200 and answer.data == PNG
        assert answer.headers["Content-Type"] == "image/png"
        assert answer.headers["X-Content-Type-Options"] == "nosniff"
        assert answer.headers["Content-Security-Policy"] == "default-src 'none'; sandbox"
        assert answer.headers["Cross-Origin-Resource-Policy"] == "same-origin"
        assert answer.headers["Cache-Control"].startswith("private")

    def test_no_other_origin_may_load_the_file_inline_or_as_a_download(self, chats):
        media_id = _keep_in(chats.mine)
        client = signed_in(_media_app(), ALICE)
        path = f"/agent/api/media/{chats.mine}/{media_id}"

        for answer in (client.get(path), client.get(f"{path}?download=1")):
            assert answer.status_code == 200
            assert answer.headers["Cross-Origin-Resource-Policy"] == "same-origin"

    def test_another_users_chat_is_not_found(self, chats):
        theirs = _keep_in(chats.theirs)
        client = signed_in(_media_app(), ALICE)

        for path in (f"{chats.theirs}/{theirs}", f"{chats.mine}/{theirs}"):
            answer = client.get(f"/agent/api/media/{path}")
            assert answer.status_code == 404 and PNG not in answer.data

    def test_a_video_seeks_and_a_file_downloads(self, chats):
        media_id = _keep_in(chats.mine)
        client = signed_in(_media_app(), ALICE)
        path = f"/agent/api/media/{chats.mine}/{media_id}"

        part = client.get(path, headers={"Range": "bytes=0-7"})
        assert part.status_code == 206 and part.data == PNG[:8]
        saved = client.get(f"{path}?download=1")
        assert saved.headers["Content-Disposition"].startswith("attachment;")
        assert saved.headers["Content-Disposition"].endswith(".png")

    def test_without_a_sign_in_nothing_is_sent(self, chats):
        media_id = _keep_in(chats.mine)
        answer = _media_app().test_client().get(f"/agent/api/media/{chats.mine}/{media_id}")
        assert answer.status_code in (302, 401) and PNG not in answer.data

    def test_deleting_the_chat_deletes_its_files(self, chats, media_root):
        _keep_in(chats.mine)
        _keep_in(chats.theirs)
        answer = signed_in(agent_app(), ALICE).delete(f"/agent/api/conversations/{chats.mine}")

        assert answer.status_code == 200
        assert not (media_root / str(chats.mine)).exists()
        assert (media_root / str(chats.theirs)).exists()


# ---------------------------------------------------------------------------
# The turn and its frames
# ---------------------------------------------------------------------------


ITEM = {
    "id": "a" * 22,
    "kind": "image",
    "mime": "image/png",
    "alt": "x",
    "state": "ready",
    "url": "/u",
    "bytes": 1,
}


class TestTheTurn:
    def test_a_media_frame_is_addressed_to_its_call(self):
        frames = for_call(
            [ToolEnd(id="c1", name="x", ok=True), Media(items=(ITEM,)), Media(tool_id="c0")], "c1"
        )
        assert [getattr(frame, "tool_id", None) for frame in frames] == [None, "c1", "c0"]

    def test_the_stream_addresses_the_hook_frames_to_the_call(self):
        from services.agent.stream import EVENT_TOOL_CALL_COMPLETED, EventTranslator

        translator = EventTranslator(1, tool_frames=lambda _name, _result: [Media(items=(ITEM,))])
        execution = SimpleNamespace(
            tool_name="call_mcp_tool", tool_call_id="call-9", tool_args={}, result="{}"
        )
        frames = translator.translate(
            SimpleNamespace(event=EVENT_TOOL_CALL_COMPLETED, tool=execution)
        )

        [media] = [frame for frame in frames if isinstance(frame, Media)]
        assert media.tool_id == "call-9"

    def test_the_turn_keeps_the_items_on_their_call(self):
        from blueprints.agent import MAX_STORED_MEDIA, _TurnRecorder

        recorder = _TurnRecorder()
        recorder.observe({"type": "tool_start", "id": "c1", "name": "call_mcp_tool", "args": {}})
        recorder.observe({"type": "tool_end", "id": "c1", "name": "call_mcp_tool", "ok": True})
        recorder.observe(Media(tool_id="c1", items=(ITEM,)).to_dict())
        recorder.observe(Media(tool_id="nobody", items=(ITEM,)).to_dict())
        recorder.observe(Media(tool_id="c1", items=(ITEM,) * MAX_STORED_MEDIA).to_dict())

        assert len(recorder.tools[0]["media"]) == MAX_STORED_MEDIA
        assert recorder.tools[0]["media"][0] == ITEM


# ---------------------------------------------------------------------------
# Chat apps
# ---------------------------------------------------------------------------


class _Messenger:
    def __init__(self) -> None:
        self.log: list[str] = []

    def say(self, text: str) -> None:
        self.log.append(f"say: {text}")

    def working(self) -> None:
        return None

    def ask(self, text: str, token: str, can_approve: bool, can_save: bool = False) -> None:
        self.log.append("ask")

    def show(self, media: media_store.Stored) -> bool:
        self.log.append(f"show: {media.kind} {media.alt}")
        return True


class TestChatApps:
    def test_the_answer_comes_first_then_the_kept_media_of_its_own_chat(self, media_root):
        mine = _keep_in(11)
        elsewhere = _keep_in(12)
        frames = [
            Token(delta="Here is your chart.").to_dict(),
            Media(
                tool_id="c1",
                items=({**ITEM, "id": mine}, {**ITEM, "id": "b" * 22, "state": "too_large"}),
            ).to_dict(),
            Media(tool_id="c2", items=({**ITEM, "id": elsewhere},)).to_dict(),
            {"type": "done"},
        ]
        turn = chat_bridge.Turn("alice", 11, trading=False)
        messenger = _Messenger()
        followed = FollowedTurn(
            TurnStart(started=True), [f"data: {json.dumps(frame)}\n\n" for frame in frames]
        )
        chat_bridge.follow(followed, messenger, turn)

        assert messenger.log == [
            "say: Here is your chart.",
            "show: image image for a test",
            f"say: {chat_bridge.MEDIA_NOT_SENT}",
        ]

    @staticmethod
    def _telegram(monkeypatch) -> tuple[telegram_chat.TelegramMessenger, list[httpx.Request]]:
        posted: list[httpx.Request] = []

        def answer(request: httpx.Request) -> httpx.Response:
            posted.append(request)
            return httpx.Response(200, json={"ok": True})

        monkeypatch.setattr(telegram_chat, "_bot_token", lambda: "123:abc")
        monkeypatch.setattr(telegram_alert_service, "is_bot_active", lambda: True)
        client = httpx.Client(transport=httpx.MockTransport(answer))
        return telegram_chat.TelegramMessenger("42", client), posted

    def test_telegram_sends_a_photo_and_a_video(self, monkeypatch, media_root):
        messenger, posted = self._telegram(monkeypatch)
        photo = _stored(13, _keep_in(13))
        clip = media_store.keep(
            [MediaRef("video", "video/mp4", data=MP4)], conversation_id=13, describe=_describe
        )
        video = _stored(13, clip.items[0].id)

        assert messenger.show(photo) and messenger.show(video)
        assert [request.url.path for request in posted] == [
            "/bot123:abc/sendPhoto",
            "/bot123:abc/sendVideo",
        ]
        body = posted[0].read()
        assert PNG in body and b"image for a test" in body and b'name="chat_id"' in body

    def test_telegram_sends_a_large_image_as_a_file(self, monkeypatch, media_root):
        messenger, posted = self._telegram(monkeypatch)
        monkeypatch.setattr(telegram_chat, "PHOTO_BYTES", 10)
        assert messenger.show(_stored(14, _keep_in(14)))
        assert [request.url.path for request in posted] == ["/bot123:abc/sendDocument"]

    def test_whatsapp_sends_an_image_and_a_video_as_a_document(self, monkeypatch, media_root):
        from services import whatsapp_bot_service as wbs

        sent: list[dict[str, Any]] = []

        def send_sync(to: Any, **kw: Any) -> dict[str, Any]:
            assert to is None
            sent.append(kw)
            return {"sent": ["me"]}

        monkeypatch.setattr(wbs.whatsapp_bot_service, "send_sync", send_sync)
        photo = _stored(15, _keep_in(15))
        clip = media_store.keep(
            [MediaRef("video", "video/mp4", data=MP4)], conversation_id=15, describe=_describe
        )
        video = _stored(15, clip.items[0].id)

        assert whatsapp_chat._send_file_to_self(photo) and whatsapp_chat._send_file_to_self(video)
        assert sent[0] == {"image": str(photo.path), "caption": "image for a test"}
        assert sent[1]["document"] == str(video.path) and sent[1]["filename"].endswith(".mp4")

    @staticmethod
    def _shown_with_show_media(monkeypatch, chat: int) -> FollowedTurn:
        """A turn whose bot showed a connector's image by its address with show_media."""

        def download(url, expected, into, *, reach, deadline_s):
            del reach, deadline_s
            assert (url, expected) == (FAL_IMAGE, "image/png")
            into.write_bytes(PNG)
            return expected, len(PNG)

        monkeypatch.setattr(media_store, "download", download)
        media_links.record(chat, (_offered(FAL_IMAGE),))
        sink = viz_sink.new_sink()
        said = mcp_media.show_chosen(mcp_media.Chat(chat, sink), FAL_IMAGE, "")
        assert said.startswith("Shown in the chat: the image")
        frames = [
            Token(delta="Here is the table.").to_dict(),
            *(frame.to_dict() for frame in viz_sink.drain(sink)),
            {"type": "done"},
        ]
        return FollowedTurn(
            TurnStart(started=True), [f"data: {json.dumps(frame)}\n\n" for frame in frames]
        )

    def test_telegram_sends_what_show_media_showed(self, monkeypatch, media_root):
        messenger, posted = self._telegram(monkeypatch)
        followed = self._shown_with_show_media(monkeypatch, 17)
        chat_bridge.follow(followed, messenger, chat_bridge.Turn("alice", 17, trading=False))

        [photo] = [request for request in posted if request.url.path.endswith("/sendPhoto")]
        body = photo.read()
        assert PNG in body and b"NSE top gainers" in body

    def test_whatsapp_sends_what_show_media_showed(self, monkeypatch, media_root):
        shown: list[Stored] = []

        def send_file(media: Stored) -> bool:
            shown.append(media)
            return True

        monkeypatch.setattr(whatsapp_chat, "_pairing", lambda: (ALICE, "first"))
        messenger = whatsapp_chat.WhatsAppMessenger(
            ALICE, send=lambda _t: True, send_file=send_file
        )
        followed = self._shown_with_show_media(monkeypatch, 18)
        chat_bridge.follow(followed, messenger, chat_bridge.Turn(ALICE, 18, trading=False))

        [image] = shown
        assert (image.kind, image.alt, image.path.read_bytes()) == ("image", "NSE top gainers", PNG)

    def test_whatsapp_sends_nothing_once_linked_again(self, monkeypatch, media_root):
        shown: list[Stored] = []

        def send_file(media: Stored) -> bool:
            shown.append(media)
            return True

        monkeypatch.setattr(whatsapp_chat, "_pairing", lambda: (ALICE, "first"))
        messenger = whatsapp_chat.WhatsAppMessenger(
            ALICE, send=lambda _t: True, send_file=send_file
        )
        photo = _stored(16, _keep_in(16))

        assert messenger.show(photo) is True
        monkeypatch.setattr(whatsapp_chat, "_pairing", lambda: (ALICE, "second"))
        assert messenger.show(photo) is False
        assert shown == [photo]
