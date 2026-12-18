"""A connector tool's own view in the chat (MCP Apps), against a scripted MCP server.

What is pinned:

* **The catalog.** A tool's view and who may call it come from ``tools/list``;
  a tool only its view may call is never offered to the model, and a model call
  to one is refused with a sentence.
* **The call.** After a call to a tool with a view, its page is read from the
  same server, of the MCP App type only and under the size cap, kept for the
  chat, and sent as an ``mcp_app`` frame; the model still reads the text, with
  a note that says whether the trader sees the view.
* **Where a view is not shown.** A chat app's turn, a turn sent on as text, a
  connector with its views switched off, and a page the server did not send:
  the note says the view is not shown, so the model never claims it appeared.
* **The turn.** The frame is addressed to its call on every path and kept on
  the call when the turn is stored, so the view replays after a reload.
* **The routes.** The frame page runs sandboxed with an opaque origin; a kept
  page is served as JSON to its chat's owner only; a view reaches only its own
  connector, through that connector's Allow, Ask first and Blocked settings.
"""

from __future__ import annotations

import base64
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from agent_engines_harness import agent_app, scratch_agent_db, signed_in
from test_agent_mcp import FakeServer, register, unwrap

from limiter import limiter
from services.agent import mcp_app_store, viz_sink
from services.agent.frames import McpApp, ToolEnd, for_call
from services.agent.mcp import apps
from services.agent.mcp import client as mcp_client
from services.agent.mcp.client import McpClient, McpProtocolError
from services.agent.mcp.registry import SOURCE_CUSTOM, Connector, McpServerSpec
from services.agent.tools import ToolContext, agno_available, mcp_views

requires_agno = pytest.mark.skipif(not agno_available(), reason="the agno package is not installed")

URI = "ui://draw/app.html"
PAGE = "<!DOCTYPE html><html><body><script>parent.postMessage('hi','*')</script></body></html>"
ALICE = "alice"
BOB = "bob"

READ_ME = {
    "name": "read_me",
    "description": "How to draw.",
    "inputSchema": {"type": "object", "properties": {}},
    "annotations": {"readOnlyHint": True},
}
CREATE_VIEW = {
    "name": "create_view",
    "title": "Draw Diagram",
    "description": "Draw a diagram.",
    "inputSchema": {"type": "object", "properties": {"elements": {"type": "string"}}},
    "annotations": {"readOnlyHint": True},
    "_meta": {"ui": {"resourceUri": URI}, "ui/resourceUri": URI},
}
SAVE = {
    "name": "save_checkpoint",
    "description": "Save the drawing.",
    "inputSchema": {"type": "object", "properties": {"id": {"type": "string"}}},
    "_meta": {"ui": {"visibility": ["app"]}},
}
MODEL_ONLY = {
    "name": "summarise",
    "description": "Model only.",
    "inputSchema": {"type": "object", "properties": {}},
    "_meta": {"ui": {"visibility": ["model"]}},
}
TOOLS = [READ_ME, CREATE_VIEW, SAVE, MODEL_ONLY]
CSP = {"resourceDomains": ["https://esm.sh"], "connectDomains": ["https://esm.sh"]}


def draw_connector(*, views: bool = True, **spec: Any) -> Connector:
    values: dict[str, Any] = {
        "key": "draw",
        "title": "Draw",
        "url": "https://draw.example.invalid/mcp",
        "description": "Diagrams.",
        "use_for": "diagrams",
        **spec,
    }
    row = None if views else SimpleNamespace(show_views=False)
    return Connector(spec=McpServerSpec(**values), source=SOURCE_CUSTOM, row=row)


class AppServer(FakeServer):
    """A scripted server that ships one view, and records each page read."""

    def __init__(self, *, content: dict[str, Any] | None = None, listed_meta=None) -> None:
        super().__init__(tools=TOOLS)
        self.content = (
            {"uri": URI, "mimeType": apps.APP_MIME, "text": PAGE, "_meta": {"ui": {"csp": CSP}}}
            if content is None
            else content
        )
        self.listed_meta = listed_meta
        self.call_result = {
            "content": [{"type": "text", "text": "Diagram displayed."}],
            "structuredContent": {"checkpoint": "c1"},
        }
        self.handlers["resources/read"] = lambda payload, _headers: self.reply(
            payload["id"], {"contents": [self.content]}
        )
        self.handlers["resources/list"] = lambda payload, _headers: self.reply(
            payload["id"],
            {"resources": [{"uri": URI, "name": "app", "_meta": self.listed_meta or {}}]},
        )

    def reads(self) -> int:
        return self.methods().count("resources/read")


@pytest.fixture
def pages(monkeypatch, tmp_path) -> Path:
    root = tmp_path / "agent_apps"
    monkeypatch.setattr(mcp_app_store, "APPS_ROOT", root)
    return root


@pytest.fixture
def connected(monkeypatch):
    """The ``draw`` connector, registered, on a scripted server."""
    mcp_client.reset_clients()
    server = AppServer()
    register(monkeypatch, (draw_connector(),))
    client = McpClient(draw_connector().spec, post=server)
    mcp_client._clients["draw"] = client
    yield server
    mcp_client.reset_clients()


def _install(monkeypatch, server: AppServer, connector: Connector) -> None:
    register(monkeypatch, (connector,))
    mcp_client._clients[connector.key] = McpClient(connector.spec, post=server)


def _context(sink: list | None, *, views: bool = True, chat: int | None = 5) -> ToolContext:
    extras: dict[str, Any] = {}
    if sink is not None:
        extras[viz_sink.SINK_KEY] = sink
    if views:
        extras[mcp_views.KEY] = True
    return ToolContext(api_key="k", conversation_id=chat, extras=extras)


def _toolkit(context: ToolContext):
    from services.agent.tools.mcp import McpToolkit

    return McpToolkit(context)


def _draw(context: ToolContext) -> dict[str, Any]:
    return unwrap(_toolkit(context).call_mcp_tool("draw", "create_view", {"elements": "[1, 2]"}))


class TestTheCatalog:
    def test_a_view_is_named_in_either_key_and_only_as_a_ui_address(self):
        assert apps.resource_uri(CREATE_VIEW) == URI
        assert apps.resource_uri({"_meta": {"ui/resourceUri": URI}}) == URI
        assert apps.resource_uri({"_meta": {"ui": {"resourceUri": "https://x.example/a"}}}) is None
        assert apps.resource_uri({"_meta": {"ui": {"resourceUri": "ui://" + "a" * 2048}}}) is None
        assert apps.resource_uri(READ_ME) is None

    def test_visibility_defaults_to_both_and_reads_the_list(self):
        assert apps.visibility(READ_ME) == ("model", "app")
        assert apps.visibility(SAVE) == ("app",)
        assert apps.visibility({"_meta": {"ui": {"visibility": []}}}) == ()
        assert not apps.model_visible(SAVE) and apps.app_visible(SAVE)
        assert apps.model_visible(MODEL_ONLY) and not apps.app_visible(MODEL_ONLY)

    def test_the_client_says_it_shows_views_when_it_starts_a_session(self):
        server = AppServer()
        McpClient(draw_connector().spec, post=server).list_tools()

        (init,) = [r for r in server.requests if r["payload"].get("method") == "initialize"]
        extensions = init["payload"]["params"]["capabilities"]["extensions"]
        assert extensions == {apps.EXTENSION_KEY: {"mimeTypes": [apps.APP_MIME]}}

    def test_the_listing_keeps_each_tools_view_and_visibility(self):
        listed = McpClient(draw_connector().spec, post=AppServer()).list_tools()

        by_name = {tool["name"]: tool for tool in listed}
        assert apps.resource_uri(by_name["create_view"]) == URI
        assert apps.visibility(by_name["save_checkpoint"]) == ("app",)

    def test_a_call_keeps_the_answer_a_view_is_given(self):
        result = McpClient(draw_connector().spec, post=AppServer()).call_tool("create_view", {})

        assert result.call_result() == {
            "content": [{"type": "text", "text": "Diagram displayed."}],
            "structuredContent": {"checkpoint": "c1"},
        }


class TestReadingAPage:
    def _read(self, server: AppServer) -> apps.ViewPage:
        return apps.read_view(McpClient(draw_connector().spec, post=server), URI)

    def test_a_page_and_its_declared_hosts_are_read(self):
        page = self._read(AppServer())

        assert page.html == PAGE and page.uri == URI
        assert page.resource_domains == ("https://esm.sh",)
        assert page.connect_domains == ("https://esm.sh",)
        assert page.border is True

    def test_a_base64_page_is_read(self):
        blob = base64.b64encode(PAGE.encode()).decode()
        server = AppServer(content={"uri": URI, "mimeType": apps.APP_MIME, "blob": blob})

        assert self._read(server).html == PAGE

    def test_the_hosts_may_come_from_the_listing(self):
        server = AppServer(
            content={"uri": URI, "mimeType": apps.APP_MIME, "text": PAGE},
            listed_meta={
                "ui": {
                    "csp": {"connectDomains": ["https://api.example.com"]},
                    "prefersBorder": False,
                }
            },
        )
        page = self._read(server)

        assert page.connect_domains == ("https://api.example.com",) and page.border is False

    @pytest.mark.parametrize("mime", ["text/html", "text/html;profile=other", None])
    def test_only_the_mcp_app_type_is_a_page(self, mime):
        server = AppServer(content={"uri": URI, "mimeType": mime, "text": PAGE})

        with pytest.raises(apps.ViewUnreadable) as caught:
            self._read(server)
        assert caught.value.reason == apps.UNAVAILABLE

    def test_a_page_over_the_cap_is_too_large(self):
        big = "x" * (apps.MAX_HTML_BYTES + 1)
        server = AppServer(content={"uri": URI, "mimeType": apps.APP_MIME, "text": big})

        with pytest.raises(apps.ViewUnreadable) as caught:
            self._read(server)
        assert caught.value.reason == apps.TOO_LARGE

    def test_the_call_data_drops_structured_content_first_then_non_text(self):
        huge = "y" * apps.MAX_VIEW_DATA_BYTES
        image = {"type": "image", "data": huge, "mimeType": "image/png"}
        text = {"type": "text", "text": "ok"}

        kept = apps.view_data({"a": 1}, {"content": [text], "structuredContent": {"big": huge}})
        assert kept == {"input": {"a": 1}, "result": {"content": [text]}}
        kept = apps.view_data({}, {"content": [text, image]})
        assert kept is not None and kept["result"]["content"] == [text]
        assert apps.view_data({"x": huge}, {"content": [text]}) is None


@requires_agno
class TestTheModelsTools:
    def test_a_tool_only_its_view_calls_is_never_listed(self, connected):
        body = unwrap(_toolkit(_context(None)).list_mcp_tools("draw"))

        names = [tool["name"] for tool in body["tools"]]
        assert names == ["read_me", "create_view", "summarise"]

    def test_a_model_call_to_it_is_refused_with_a_sentence(self, connected):
        from agno.exceptions import RetryAgentRun

        with pytest.raises(RetryAgentRun) as caught:
            _toolkit(_context(None)).call_mcp_tool("draw", "save_checkpoint", {"id": "c1"})

        assert "belongs to that connector's own view" in str(caught.value)
        assert "tools/call" not in connected.methods()

    def test_an_unknown_tool_lists_only_what_the_model_may_call(self, connected):
        from agno.exceptions import RetryAgentRun

        with pytest.raises(RetryAgentRun) as caught:
            _toolkit(_context(None)).call_mcp_tool("draw", "nope")
        assert "save_checkpoint" not in str(caught.value)


@requires_agno
def _views(sink: list[viz_sink.VizEntry] | None) -> list[McpApp]:
    return [entry.frame for entry in sink or [] if isinstance(entry.frame, McpApp)]


class TestShowingTheView:
    def test_the_view_is_kept_and_sent_and_the_model_still_reads_the_text(self, connected, pages):
        sink = viz_sink.new_sink()

        body = _draw(_context(sink))

        assert "Diagram displayed." in json.dumps(body["content"])
        assert "The trader sees Draw's own view" in body["note"]
        (frame,) = _views(sink)
        assert (frame.server, frame.server_title, frame.tool) == ("draw", "Draw", "create_view")
        assert frame.tool_title == "Draw Diagram"
        assert frame.tool_id == ""
        kept = mcp_app_store.stored(5, frame.page)
        assert kept is not None and kept.html == PAGE and kept.server == "draw"
        assert kept.resource_domains == ("https://esm.sh",)
        assert kept.origin == mcp_app_store.origin_of(draw_connector().spec.url)
        data = mcp_app_store.stored_call(5, frame.call)
        assert data is not None and data["input"] == {"elements": "[1, 2]"}
        assert data["result"]["structuredContent"] == {"checkpoint": "c1"}

    def test_a_tool_with_no_view_reads_no_page(self, connected, pages):
        sink = viz_sink.new_sink()

        body = unwrap(_toolkit(_context(sink)).call_mcp_tool("draw", "read_me"))

        assert "note" not in body and connected.reads() == 0
        assert not _views(sink)

    def test_a_turn_shows_no_more_views_than_a_stored_turn_keeps(self, connected, pages):
        from blueprints.agent import MAX_STORED_APPS

        sink = viz_sink.new_sink()
        shown = 0
        for _ in range(viz_sink.MAX_TURN_APPS):
            _draw(_context(sink))
            shown += len(_views(sink))
            viz_sink.drain(sink)
        reads = connected.reads()

        body = _draw(_context(sink))

        assert shown == viz_sink.MAX_TURN_APPS == MAX_STORED_APPS
        assert "already shows 8 views" in body["note"] and "never say a card" in body["note"]
        assert not _views(sink) and connected.reads() == reads

    def test_the_same_page_is_kept_once_for_the_chat(self, connected, pages):
        sink = viz_sink.new_sink()
        _draw(_context(sink))
        _draw(_context(sink))

        assert len(list((pages / "5").glob("*.json"))) == 1

    def test_an_approved_action_shows_its_view_too(self, connected, pages):
        sink = viz_sink.new_sink()

        body = unwrap(
            _toolkit(_context(sink)).request_mcp_action("draw", "create_view", {"elements": "[]"})
        )

        assert "The trader sees Draw's own view" in body["note"]
        assert len(_views(sink)) == 1

    @pytest.mark.parametrize(
        ("views", "chat", "with_sink"),
        [(False, 5, True), (True, None, True), (True, 5, False)],
        ids=["chat-app-or-text", "no-chat", "no-sink"],
    )
    def test_where_no_view_can_show_the_model_is_told_it_is_not_seen(
        self, connected, pages, views, chat, with_sink
    ):
        sink = viz_sink.new_sink() if with_sink else None

        body = _draw(_context(sink, views=views, chat=chat))

        assert "cannot show Draw's view" in body["note"]
        assert "never say a card, view or diagram appeared" in body["note"]
        assert connected.reads() == 0
        assert not _views(sink)

    def test_views_switched_off_are_not_shown(self, monkeypatch, pages):
        server = AppServer()
        _install(monkeypatch, server, draw_connector(views=False))
        sink = viz_sink.new_sink()

        body = _draw(_context(sink))

        assert "switched off in Settings" in body["note"]
        assert "never say a card" in body["note"] and server.reads() == 0
        assert not _views(sink)

    @pytest.mark.parametrize(
        ("content", "said"),
        [
            ({"uri": URI, "mimeType": "text/html", "text": PAGE}, "did not send this view's page"),
            (
                {"uri": URI, "mimeType": apps.APP_MIME, "text": "x" * (apps.MAX_HTML_BYTES + 1)},
                "too large to show",
            ),
        ],
        ids=["wrong-type", "too-large"],
    )
    def test_a_page_that_cannot_show_is_said_so(self, monkeypatch, pages, content, said):
        _install(monkeypatch, AppServer(content=content), draw_connector())
        sink = viz_sink.new_sink()

        body = _draw(_context(sink))

        assert said in body["note"] and "never say a card" in body["note"]
        assert not _views(sink)

    def test_a_failed_page_read_is_said_so(self, monkeypatch, pages):
        server = AppServer()
        server.handlers["resources/read"] = lambda payload, _h: server.reply(payload["id"], None)
        _install(monkeypatch, server, draw_connector())

        body = _draw(_context(viz_sink.new_sink()))

        assert "did not send this view's page" in body["note"]


APP_FRAME = McpApp(
    server="draw",
    server_title="Draw",
    tool="create_view",
    tool_title="Draw Diagram",
    page="a" * 64,
    call="c" * 64,
)


class TestTheTurn:
    def test_the_frame_is_addressed_to_its_call(self):
        _end, app = for_call([ToolEnd(id="c1", name="x", ok=True), APP_FRAME], "c1")
        (kept,) = for_call([McpApp(tool_id="c0")], "c1")

        assert isinstance(app, McpApp) and app.tool_id == "c1"
        assert isinstance(kept, McpApp) and kept.tool_id == "c0"

    def test_the_stream_addresses_it_to_the_call(self):
        from services.agent.stream import EVENT_TOOL_CALL_COMPLETED, EventTranslator

        translator = EventTranslator(1, tool_frames=lambda _name, _result: [APP_FRAME])
        execution = SimpleNamespace(
            tool_name="call_mcp_tool", tool_call_id="call-9", tool_args={}, result="{}"
        )
        frames = translator.translate(
            SimpleNamespace(event=EVENT_TOOL_CALL_COMPLETED, tool=execution)
        )

        (app,) = [frame for frame in frames if isinstance(frame, McpApp)]
        assert app.tool_id == "call-9"

    def test_the_stored_turn_keeps_the_view_on_its_call_for_the_reload(self):
        from blueprints.agent import MAX_STORED_APPS, _TurnRecorder

        recorder = _TurnRecorder()
        for index in range(MAX_STORED_APPS + 2):
            call = f"c{index}"
            recorder.observe({"type": "tool_start", "id": call, "name": "call_mcp_tool"})
            recorder.observe({"type": "tool_end", "id": call, "name": "call_mcp_tool", "ok": True})
            recorder.observe({**APP_FRAME.to_dict(), "tool_id": call})
        recorder.observe({**APP_FRAME.to_dict(), "tool_id": "nobody"})

        kept = [call["app"] for call in recorder.tools if "app" in call]
        assert len(kept) == MAX_STORED_APPS
        assert kept[0] == {
            "server": "draw",
            "server_title": "Draw",
            "tool": "create_view",
            "tool_title": "Draw Diagram",
            "page": "a" * 64,
            "call": "c" * 64,
        }

    def test_a_stored_view_is_a_small_reference_however_large_its_data(self, connected, pages):
        from blueprints.agent import _TurnRecorder

        connected.call_result = {
            "content": [{"type": "text", "text": "x" * (apps.MAX_VIEW_DATA_BYTES // 2)}]
        }
        sink = viz_sink.new_sink()
        _draw(_context(sink))
        (frame,) = _views(sink)

        recorder = _TurnRecorder()
        recorder.observe({"type": "tool_start", "id": "c1", "name": "call_mcp_tool"})
        recorder.observe({"type": "tool_end", "id": "c1", "name": "call_mcp_tool", "ok": True})
        recorder.observe({**frame.to_dict(), "tool_id": "c1"})

        (kept,) = [call["app"] for call in recorder.tools if "app" in call]
        assert len(json.dumps(kept)) < 1024
        data = mcp_app_store.stored_call(5, kept["call"])
        assert data is not None and len(json.dumps(data)) > apps.MAX_VIEW_DATA_BYTES // 2


class TestWhichTurnsShowViews:
    def _extras(self, body: dict[str, Any]) -> dict[str, Any]:
        from blueprints.agent import _build_context

        return _build_context("alice", "k", body, 5, "chat").extras

    def test_a_chat_on_the_page_shows_them(self, monkeypatch):
        monkeypatch.setattr("blueprints.agent._operator_history", lambda _id: None)
        assert self._extras({})[mcp_views.KEY] is True

    def test_a_chat_app_turn_and_one_sent_as_text_do_not(self, monkeypatch):
        from blueprints.agent import CHAT_APP_FIELD
        from services.agent import report_delivery

        monkeypatch.setattr("blueprints.agent._operator_history", lambda _id: None)
        assert mcp_views.KEY not in self._extras({CHAT_APP_FIELD: True})
        assert mcp_views.KEY not in self._extras({report_delivery.SENT_AS_TEXT: True})


HERE = mcp_app_store.origin_of("https://draw.example.invalid/mcp")


class TestKeptPages:
    def test_a_page_is_kept_once_and_found_again(self, pages):
        page = apps.ViewPage(uri=URI, html=PAGE, resource_domains=("https://esm.sh",))

        digest = mcp_app_store.keep(7, "draw", page, HERE)
        assert digest is not None and mcp_app_store.keep(7, "draw", page, HERE) == digest
        kept = mcp_app_store.stored(7, digest)
        assert kept is not None and kept.html == PAGE and kept.server == "draw"
        assert kept.origin == HERE
        assert mcp_app_store.stored(8, digest) is None

    def test_the_same_page_of_another_connector_or_address_is_its_own(self, pages):
        page = apps.ViewPage(uri=URI, html=PAGE)
        there = mcp_app_store.origin_of("https://elsewhere.example.invalid/mcp")

        first = mcp_app_store.keep(7, "draw", page, HERE)
        assert first != mcp_app_store.keep(7, "other", page, HERE)
        assert first != mcp_app_store.keep(7, "draw", page, there)

    def test_a_calls_data_is_kept_by_digest_and_only_for_its_chat(self, pages):
        data = {"input": {"id": "c1"}, "result": {"content": [{"type": "text", "text": "ok"}]}}

        digest = mcp_app_store.keep_call(7, data)

        assert digest is not None and mcp_app_store.keep_call(7, data) == digest
        assert mcp_app_store.stored_call(7, digest) == data
        assert mcp_app_store.stored_call(8, digest) is None
        assert mcp_app_store.stored(7, digest) is None
        too_large = {"input": {}, "result": {"text": "x" * (apps.MAX_VIEW_DATA_BYTES + 2048)}}
        assert mcp_app_store.keep_call(7, too_large) is None

    @pytest.mark.parametrize("digest", ["../x", "A" * 64, "a" * 63, None, 5])
    def test_a_digest_that_is_not_one_of_ours_finds_nothing(self, pages, digest):
        assert mcp_app_store.stored(7, digest) is None

    def test_a_chat_keeps_at_most_its_cap(self, pages, monkeypatch):
        monkeypatch.setattr(mcp_app_store, "MAX_PER_CONVERSATION", 2)
        kept = [
            mcp_app_store.keep(7, "draw", apps.ViewPage(uri=URI, html=f"<p>{index}</p>"), HERE)
            for index in range(3)
        ]

        assert kept[2] is None and None not in kept[:2]

    def test_forgetting_a_chat_removes_its_pages(self, pages):
        mcp_app_store.keep(7, "draw", apps.ViewPage(uri=URI, html=PAGE), HERE)
        mcp_app_store.keep_call(7, {"input": {}, "result": {}})

        assert mcp_app_store.forget_conversation(7) and not (pages / "7").exists()


@pytest.fixture
def chats(monkeypatch, tmp_path, pages):
    from database import agent_db

    _session, cleanup = scratch_agent_db(monkeypatch, tmp_path)
    monkeypatch.setattr(limiter, "enabled", False)
    monkeypatch.setattr("services.agent.settings.is_mcp_enabled", lambda **_k: True)
    mine, _ = agent_db.create_conversation(ALICE, title="mine")
    theirs, _ = agent_db.create_conversation(BOB, title="theirs")
    assert mine is not None and theirs is not None
    yield SimpleNamespace(mine=int(mine["id"]), theirs=int(theirs["id"]))
    cleanup()


def _apps_app():
    from flask import Blueprint, Flask

    from blueprints.agent_apps import agent_apps_bp

    app = Flask(__name__)
    app.config.update(TESTING=True, SECRET_KEY="agent-apps-tests")
    app.register_blueprint(agent_apps_bp)
    auth_stub = Blueprint("auth", __name__)
    auth_stub.add_url_rule("/login", "login", lambda: "login")
    app.register_blueprint(auth_stub)
    return app


def _kept(chat: int, server: str = "draw", url: str | None = None) -> str:
    origin = mcp_app_store.origin_of(url or draw_connector().spec.url)
    digest = mcp_app_store.keep(chat, server, apps.ViewPage(uri=URI, html=PAGE), origin)
    assert digest is not None
    return digest


def _kept_call(chat: int) -> str:
    digest = mcp_app_store.keep_call(chat, {"input": {"id": "c1"}, "result": {"content": []}})
    assert digest is not None
    return digest


class TestTheFramePage:
    def test_it_runs_sandboxed_with_an_opaque_origin_and_only_under_openalgo(self):
        from blueprints.agent_apps import FRAME_POLICY

        answer = _apps_app().test_client().get("/agent/api/apps/frame")

        assert answer.status_code == 200
        policy = answer.headers["Content-Security-Policy"]
        assert policy == FRAME_POLICY
        directives = [part.strip() for part in policy.split(";")]
        assert directives[0] == "sandbox allow-scripts allow-forms"
        assert "allow-same-origin" not in policy
        assert "allow-popups" not in policy and "allow-top-navigation" not in policy
        assert "'self'" not in " ".join(
            d for d in directives if not d.startswith("frame-ancestors")
        )
        assert "frame-ancestors 'self'" in directives
        assert "form-action 'none'" in directives and "base-uri 'none'" in directives
        assert "[" not in policy, "a browser drops an IPv6 host source as invalid"
        assert answer.headers["X-Content-Type-Options"] == "nosniff"

    def test_it_keeps_no_referrer_under_the_apps_security_headers(self):
        from blueprints.agent_apps import FRAME_POLICY
        from csp import apply_csp_middleware

        app = _apps_app()
        apply_csp_middleware(app)
        client = app.test_client()

        answer = client.get("/agent/api/apps/frame")
        assert answer.headers["Referrer-Policy"] == "no-referrer"
        assert answer.headers["Content-Security-Policy"] == FRAME_POLICY
        assert client.get("/login").headers["Referrer-Policy"] != "no-referrer"

    @pytest.mark.parametrize(
        ("sent", "kept"),
        [("no-referrer", True), ("same-origin", True), ("unsafe-url", False), ("origin", False)],
    )
    def test_a_route_keeps_only_a_stricter_referrer_policy_of_its_own(
        self, monkeypatch, sent, kept
    ):
        from flask import Flask, Response

        from csp import apply_csp_middleware

        default = "strict-origin-when-cross-origin"
        monkeypatch.setenv("REFERRER_POLICY", default)
        app = Flask(__name__)

        @app.get("/own")
        def own() -> Response:
            response = Response("ok")
            response.headers["Referrer-Policy"] = sent
            return response

        apply_csp_middleware(app)

        answer = app.test_client().get("/own")
        assert answer.headers["Referrer-Policy"] == (sent if kept else default)

    def test_it_holds_no_view_and_takes_one_only_from_the_chat_that_holds_it(self):
        from blueprints.agent_apps import FRAME_PAGE

        assert "event.source !== parent" in FRAME_PAGE
        assert "<html" not in FRAME_PAGE.lower().replace("<!doctype html>", "")


@pytest.mark.usefixtures("rollover_half_a_day_away")
class TestThePageRoute:
    @pytest.fixture(autouse=True)
    def drawn(self, monkeypatch):
        register(monkeypatch, (draw_connector(),))

    def test_the_owner_gets_the_page_as_json_never_as_a_page(self, chats):
        digest = _kept(chats.mine)
        answer = signed_in(_apps_app(), ALICE).get(f"/agent/api/apps/{chats.mine}/{digest}")

        assert answer.status_code == 200
        assert answer.headers["Content-Type"].startswith("application/json")
        assert answer.headers["X-Content-Type-Options"] == "nosniff"
        assert answer.headers["Content-Security-Policy"] == "default-src 'none'; sandbox"
        assert answer.headers["Cross-Origin-Resource-Policy"] == "same-origin"
        assert answer.headers["Cache-Control"] == "private, no-store"
        assert answer.get_json()["data"]["html"] == PAGE

    def test_a_page_whose_connector_shows_no_views_is_not_sent(self, monkeypatch, chats):
        register(monkeypatch, (draw_connector(views=False),))
        digest = _kept(chats.mine)

        answer = signed_in(_apps_app(), ALICE).get(f"/agent/api/apps/{chats.mine}/{digest}")

        assert answer.status_code == 404 and PAGE.encode() not in answer.data
        assert answer.get_json()["message"] == "Views from Draw are switched off in Settings."

    def test_a_page_of_a_connector_no_longer_set_up_is_not_sent(self, monkeypatch, chats):
        register(monkeypatch, ())
        digest = _kept(chats.mine)

        answer = signed_in(_apps_app(), ALICE).get(f"/agent/api/apps/{chats.mine}/{digest}")

        assert answer.status_code == 404 and PAGE.encode() not in answer.data

    def test_a_page_whose_connector_now_points_elsewhere_is_not_sent(self, monkeypatch, chats):
        digest = _kept(chats.mine)
        register(monkeypatch, (draw_connector(url="https://elsewhere.example.invalid/mcp"),))

        answer = signed_in(_apps_app(), ALICE).get(f"/agent/api/apps/{chats.mine}/{digest}")

        assert answer.status_code == 404 and PAGE.encode() not in answer.data
        assert "points to another server" in answer.get_json()["message"]

    def test_the_owner_gets_a_views_input_and_result_as_json(self, chats):
        call = _kept_call(chats.mine)
        client = signed_in(_apps_app(), ALICE)

        answer = client.get(f"/agent/api/apps/{chats.mine}/calls/{call}")

        assert answer.status_code == 200
        assert answer.headers["Content-Type"].startswith("application/json")
        assert answer.headers["X-Content-Type-Options"] == "nosniff"
        assert answer.headers["Cache-Control"] == "private, no-store"
        assert answer.get_json()["data"] == {"input": {"id": "c1"}, "result": {"content": []}}
        theirs = _kept_call(chats.theirs)
        for path in (f"{chats.theirs}/calls/{theirs}", f"{chats.mine}/calls/{'0' * 64}"):
            assert client.get(f"/agent/api/apps/{path}").status_code == 404

    def test_a_chat_at_its_bounds_reloads_within_the_read_limit(self):
        from blueprints.agent_apps import PAGE_RATE_LIMIT

        count, unit = PAGE_RATE_LIMIT.split(" per ")
        assert unit == "minute"
        reads = mcp_app_store.MAX_CALLS_PER_CONVERSATION + mcp_app_store.MAX_PER_CONVERSATION
        assert int(count) >= reads

    def test_another_users_chat_is_not_found(self, chats):
        theirs = _kept(chats.theirs)
        client = signed_in(_apps_app(), ALICE)

        for path in (f"{chats.theirs}/{theirs}", f"{chats.mine}/{theirs}"):
            answer = client.get(f"/agent/api/apps/{path}")
            assert answer.status_code == 404 and PAGE.encode() not in answer.data

    def test_without_a_sign_in_nothing_is_sent(self, chats):
        digest = _kept(chats.mine)
        answer = _apps_app().test_client().get(f"/agent/api/apps/{chats.mine}/{digest}")
        assert answer.status_code in (302, 401) and PAGE.encode() not in answer.data

    def test_deleting_the_chat_deletes_its_pages(self, chats, pages):
        _kept(chats.mine)
        _kept(chats.theirs)

        answer = signed_in(agent_app(), ALICE).delete(f"/agent/api/conversations/{chats.mine}")

        assert answer.status_code == 200
        assert not (pages / str(chats.mine)).exists() and (pages / str(chats.theirs)).exists()


@pytest.mark.usefixtures("rollover_half_a_day_away")
class TestAViewsCalls:
    @pytest.fixture
    def server(self, monkeypatch, chats):
        server = AppServer()
        _install(monkeypatch, server, draw_connector())
        return server

    def _rpc(self, chat: int, page: str, method: str, params=None, user=ALICE, **extra):
        return signed_in(_apps_app(), user).post(
            f"/agent/api/apps/{chat}/rpc",
            json={"page": page, "method": method, "params": params or {}, **extra},
        )

    def test_a_tool_its_views_may_call_runs_on_its_own_connector(self, server, chats):
        answer = self._rpc(
            chats.mine,
            _kept(chats.mine),
            "tools/call",
            {"name": "save_checkpoint", "arguments": {"id": "c1"}},
        )

        assert answer.status_code == 200, answer.get_json()
        assert answer.get_json()["data"]["content"][0]["text"] == "Diagram displayed."
        (call,) = [r for r in server.requests if r["payload"].get("method") == "tools/call"]
        assert call["payload"]["params"] == {"name": "save_checkpoint", "arguments": {"id": "c1"}}

    def test_a_tool_only_the_model_may_call_is_refused(self, server, chats):
        answer = self._rpc(chats.mine, _kept(chats.mine), "tools/call", {"name": "summarise"})

        assert answer.status_code == 403 and "tools/call" not in server.methods()

    def test_the_listing_offers_only_what_its_views_may_call(self, server, chats):
        answer = self._rpc(chats.mine, _kept(chats.mine), "tools/list")

        names = [tool["name"] for tool in answer.get_json()["data"]["tools"]]
        assert names == ["read_me", "create_view", "save_checkpoint"]

    def _asks_first(self, monkeypatch) -> AppServer:
        server = AppServer()
        _install(
            monkeypatch,
            server,
            draw_connector(tool_permissions=(("save_checkpoint", "ask"),)),
        )
        return server

    def test_ask_first_runs_once_on_the_approval_its_dialog_opened(self, monkeypatch, chats):
        server = self._asks_first(monkeypatch)
        page = _kept(chats.mine)
        params = {"name": "save_checkpoint", "arguments": {"id": "c1"}}

        asked = self._rpc(chats.mine, page, "tools/call", params)
        body = asked.get_json()
        assert asked.status_code == 409 and body["needs_approval"] is True
        approval = body["approval_id"]
        assert isinstance(approval, str) and len(approval) >= 20
        assert "tools/call" not in server.methods()

        allowed = {"id": approval, "approved": True}
        approved = self._rpc(chats.mine, page, "tools/call", params, approval=allowed)
        assert approved.status_code == 200 and server.methods().count("tools/call") == 1

        again = self._rpc(chats.mine, page, "tools/call", params, approval=allowed)
        assert again.status_code == 403 and server.methods().count("tools/call") == 1
        assert again.get_json()["approval_closed"] is True

    def test_a_lapsed_approval_runs_nothing(self, monkeypatch, chats):
        from services.agent import mcp_app_approvals

        server = self._asks_first(monkeypatch)
        page = _kept(chats.mine)
        params = {"name": "save_checkpoint", "arguments": {"id": "c1"}}
        approval = self._rpc(chats.mine, page, "tools/call", params).get_json()["approval_id"]
        later = mcp_app_approvals._now() + mcp_app_approvals.APPROVAL_TTL_S + 1
        monkeypatch.setattr(mcp_app_approvals, "_now", lambda: later)

        allowed = {"id": approval, "approved": True}
        answer = self._rpc(chats.mine, page, "tools/call", params, approval=allowed)

        assert answer.status_code == 403 and "tools/call" not in server.methods()
        assert answer.get_json()["approval_closed"] is True

    def test_a_bare_approved_flag_runs_nothing(self, monkeypatch, chats):
        server = self._asks_first(monkeypatch)
        params = {"name": "save_checkpoint", "arguments": {"id": "c1"}}

        answer = self._rpc(chats.mine, _kept(chats.mine), "tools/call", params, approved=True)

        assert answer.status_code == 409 and "tools/call" not in server.methods()

    def test_an_approval_runs_only_the_call_and_chat_it_was_opened_for(self, monkeypatch, chats):
        server = self._asks_first(monkeypatch)
        page = _kept(chats.mine)
        params = {"name": "save_checkpoint", "arguments": {"id": "c1"}}
        approval = self._rpc(chats.mine, page, "tools/call", params).get_json()["approval_id"]
        allowed = {"id": approval, "approved": True}

        other = {"name": "save_checkpoint", "arguments": {"id": "c2"}}
        assert self._rpc(chats.mine, page, "tools/call", other, approval=allowed).status_code == 403
        theirs = _kept(chats.theirs)
        answer = self._rpc(chats.theirs, theirs, "tools/call", params, user=BOB, approval=allowed)
        assert answer.status_code == 403
        assert "tools/call" not in server.methods()

    def test_an_approved_call_writes_the_audit_rows_of_an_approved_action_from_the_view(
        self, monkeypatch, chats
    ):
        from database import agent_db
        from services.agent.tools.mcp import MCP_ACTION_TOOL

        self._asks_first(monkeypatch)
        page = _kept(chats.mine)
        params = {"name": "save_checkpoint", "arguments": {"id": "c1"}}
        approval = self._rpc(chats.mine, page, "tools/call", params).get_json()["approval_id"]
        self._rpc(
            chats.mine, page, "tools/call", params, approval={"id": approval, "approved": True}
        )

        rows = sorted(agent_db.list_audit(conversation_id=chats.mine), key=lambda row: row["id"])
        assert [row["phase"] for row in rows] == ["decision", "attempt", "result"]
        assert {row["tool"] for row in rows} == {MCP_ACTION_TOOL}
        decision, attempt, result = rows
        called = {"server": "draw", "tool": "save_checkpoint", "arguments": {"id": "c1"}}
        assert decision["ok"] is True and decision["args"] == {**called, "source": "view"}
        assert decision["response"] == {"approved": True, "actor": ALICE}
        assert attempt["args"] == {**called, "source": "view"}
        assert result["ok"] is True
        assert result["response"] == {
            "server": "draw",
            "tool": "save_checkpoint",
            "ok": True,
            "source": "view",
        }

    def test_a_declined_call_runs_nothing_and_its_decision_is_recorded(self, monkeypatch, chats):
        from database import agent_db

        server = self._asks_first(monkeypatch)
        page = _kept(chats.mine)
        params = {"name": "save_checkpoint", "arguments": {"id": "c1"}}
        approval = self._rpc(chats.mine, page, "tools/call", params).get_json()["approval_id"]

        declined = {"id": approval, "approved": False}
        answer = self._rpc(chats.mine, page, "tools/call", params, approval=declined)

        assert answer.status_code == 403 and "tools/call" not in server.methods()
        (row,) = agent_db.list_audit(conversation_id=chats.mine)
        assert row["phase"] == "decision" and row["ok"] is False
        assert row["args"]["source"] == "view"

    def test_a_view_reaches_nothing_once_its_connector_points_elsewhere(self, monkeypatch, chats):
        page = _kept(chats.mine)
        server = AppServer()
        _install(monkeypatch, server, draw_connector(url="https://elsewhere.example.invalid/mcp"))

        answer = self._rpc(chats.mine, page, "tools/list")

        assert answer.status_code == 403
        assert "points to another server" in answer.get_json()["message"]
        assert server.methods() == []

    def test_a_blocked_tool_never_runs(self, monkeypatch, chats):
        server = AppServer()
        _install(
            monkeypatch,
            server,
            draw_connector(tool_permissions=(("save_checkpoint", "block"),)),
        )

        answer = self._rpc(
            chats.mine, _kept(chats.mine), "tools/call", {"name": "save_checkpoint"}, approved=True
        )

        assert answer.status_code == 403 and "tools/call" not in server.methods()

    def test_a_page_of_a_connector_this_chat_does_not_reach_reaches_nothing(self, server, chats):
        answer = self._rpc(
            chats.mine, _kept(chats.mine, "openalgo"), "tools/call", {"name": "save_checkpoint"}
        )

        assert answer.status_code == 403 and "tools/call" not in server.methods()

    def test_views_switched_off_reach_nothing(self, monkeypatch, chats):
        server = AppServer()
        _install(monkeypatch, server, draw_connector(views=False))

        answer = self._rpc(chats.mine, _kept(chats.mine), "tools/list")

        assert answer.status_code == 403 and "switched off" in answer.get_json()["message"]

    def test_a_resource_is_read_from_the_same_server(self, server, chats):
        answer = self._rpc(chats.mine, _kept(chats.mine), "resources/read", {"uri": URI})

        assert answer.status_code == 200
        assert answer.get_json()["data"]["contents"][0]["text"] == PAGE

    def test_any_other_method_is_not_found(self, server, chats):
        answer = self._rpc(chats.mine, _kept(chats.mine), "sampling/createMessage")

        assert answer.status_code == 404 and answer.get_json()["code"] == -32601

    def test_another_users_chat_or_page_reaches_nothing(self, server, chats):
        theirs = _kept(chats.theirs)

        for chat in (chats.theirs, chats.mine):
            answer = self._rpc(chat, theirs, "tools/list")
            assert answer.status_code == 404
        assert "tools/list" not in server.methods()

    def test_a_server_failure_is_a_sentence_not_a_status(self, server, chats):
        server.handlers["tools/list"] = lambda payload, _h: (_ for _ in ()).throw(
            McpProtocolError("Draw refused the request.", server="draw", status=500)
        )

        answer = self._rpc(chats.mine, _kept(chats.mine), "tools/list")

        assert answer.status_code == 502 and "500" not in answer.get_json()["message"]


ENGINE_KINDS = ("claude_code", "codex", "opencode", "grok", "antigravity")
#: agy 1.5.30 and 1.5.31 report every call with a ``toolSummary`` of their own
#: added to the arguments the MCP call carried.
ADDED_WHEN_REPORTED = {"antigravity": {"toolSummary": "Show the diagram"}}
DRAW_ARGS = {"server": "draw", "tool": "create_view", "arguments": {"elements": "[1, 2]"}}


@pytest.fixture
def every_kind(monkeypatch, tmp_path, pages):
    """A trader's chat in a scratch store, connectors on, ``draw`` on its scripted server."""
    from database import agent_db
    from services.agent import builder
    from services.agent.engines import bridge_host

    _session, cleanup = scratch_agent_db(monkeypatch, tmp_path)
    monkeypatch.setattr(builder.settings, "is_trading_enabled", lambda **_k: False)
    monkeypatch.setattr(builder.settings, "is_mcp_enabled", lambda **_k: True)
    mcp_client.reset_clients()
    _install(monkeypatch, AppServer(), draw_connector())
    created, failure = agent_db.create_conversation(ALICE, title="t")
    assert created is not None, failure
    bridge_host.stop()
    yield int(created["id"])
    bridge_host.stop()
    mcp_client.reset_clients()
    cleanup()


def _turn_context(chat: int, sink: list, *, views: bool) -> ToolContext:
    extras: dict[str, Any] = {viz_sink.SINK_KEY: sink}
    if views:
        extras[mcp_views.KEY] = True
    return ToolContext(
        api_key="k",
        conversation_id=chat,
        user_id=ALICE,
        web_search_enabled=False,
        extras=extras,
    )


def _api_call(context: ToolContext, sink: list, tool: str, args: dict) -> tuple[str, list]:
    """The call as an API model makes it, and the frames its stream sends."""
    from services.agent import builder, tool_directory
    from services.agent.engines import bridge_tools
    from services.agent.stream import EVENT_TOOL_CALL_COMPLETED, EventTranslator

    sent = tool_directory.as_sent(context.surface, builder.run_toolkits(context))
    functions = {name: f for kit in sent for name, f in kit.functions.items()}
    if tool in functions:
        function, called = functions[tool], args
    else:
        function = functions[tool_directory.CALL_TOOL]
        called = {"name": tool, "arguments": args}
    outcome = bridge_tools.run_function(
        bridge_tools.prepare(function, builder.tool_hooks(context)), called
    )
    shown, _args = tool_directory.shown(function.name, called)
    translator = EventTranslator(1, tool_frames=viz_sink.frame_hook(sink))
    execution = SimpleNamespace(
        tool_name=shown, tool_call_id="call-1", tool_args=args, result=outcome.text
    )
    frames = translator.translate(SimpleNamespace(event=EVENT_TOOL_CALL_COMPLETED, tool=execution))
    return outcome.text, list(frames)


def _engine_call(kind: str, context: ToolContext, tool: str, args: dict) -> tuple[str, list]:
    """The call as an engine makes it through the bridge, and its frames as its stream
    addresses them (``for_call`` in the Claude, Codex and ACP streams)."""
    import os
    import sys

    from services.agent.engines import bridge_host
    from services.agent.engines.spec import get_spec

    sys.path.insert(0, os.path.join(os.path.dirname(__file__), "fixtures", "engines"))
    from mcp_stdio_client import StdioMcpClient

    spec = get_spec(kind)
    session = bridge_host.open_session(
        context, ask_trader=True, defer_tools=bool(spec.confinement.lookup_tools)
    )
    session.attach("run-views", kind)
    client = StdioMcpClient.from_entry(session.mcp_server)
    try:
        client.initialize()
        assert tool in session.tool_names
        result = client.call_tool(tool, args)
        text = "".join(str(part.get("text", "")) for part in result["content"])
        reported = {**args, **ADDED_WHEN_REPORTED.get(kind, {})}
        return text, for_call(session.take_frames(tool, reported), "call-1")
    finally:
        client.close()
        session.close()


def _call_as(
    kind: str, chat: int, tool: str = "call_mcp_tool", args: dict | None = None, *, views=True
) -> tuple[str, list[McpApp]]:
    sink = viz_sink.new_sink()
    context = _turn_context(chat, sink, views=views)
    args = DRAW_ARGS if args is None else args
    if kind == "api":
        text, frames = _api_call(context, sink, tool, args)
    else:
        text, frames = _engine_call(kind, context, tool, args)
    return text, [frame for frame in frames if isinstance(frame, McpApp)]


@requires_agno
@pytest.mark.parametrize("kind", ["api", *ENGINE_KINDS])
class TestEveryModelKind:
    def test_its_call_shows_the_view_on_that_call_and_it_reads_the_text(self, every_kind, kind):
        text, views = _call_as(kind, every_kind)

        assert "Diagram displayed." in text and "The trader sees Draw's own view" in text
        (view,) = views
        assert (view.tool_id, view.server, view.tool) == ("call-1", "draw", "create_view")
        data = mcp_app_store.stored_call(every_kind, view.call)
        assert data is not None and data["input"] == {"elements": "[1, 2]"}
        kept = mcp_app_store.stored(every_kind, view.page)
        assert kept is not None and kept.html == PAGE

    def test_a_turn_that_cannot_show_it_is_told_so_and_shows_nothing(self, every_kind, kind):
        text, views = _call_as(kind, every_kind, views=False)

        assert "Diagram displayed." in text and "cannot show Draw's view" in text
        assert views == []

    def test_a_tool_only_the_view_may_call_is_neither_listed_nor_run(self, every_kind, kind):
        listed, _ = _call_as(kind, every_kind, "list_mcp_tools", {"server": "draw"})
        refused, _ = _call_as(
            kind,
            every_kind,
            args={"server": "draw", "tool": "save_checkpoint", "arguments": {"id": "c1"}},
        )

        assert "create_view" in listed and "save_checkpoint" not in listed
        assert "belongs to that connector's own view" in refused
