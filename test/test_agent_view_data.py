"""What a view drawn in chat may read, and who may read it.

``POST /agent/api/view-data`` is the only way a view reaches data on the
server. These tests pin it as a registry and not a proxy: the chat's owner
only, the chat bot's switches, the registry's names and argument types, a
connector tool only when it is set to Allow and reads, a rate limit and a
cache. ``PUT /agent/api/views/.../state`` keeps a picker's value on the
message that drew the view, and nothing else.
"""

from __future__ import annotations

import json
import threading
from types import SimpleNamespace
from typing import Any

import pytest
from agent_engines_harness import scratch_agent_db, signed_in, wait_until
from flask import Blueprint, Flask

from database import agent_db
from limiter import limiter
from services.agent import bots, view_connectors, view_reads, views
from services.agent.mcp import client as mcp_client
from services.agent.mcp.registry import Connector, McpServerSpec
from services.agent.tools import SURFACE_CHAT, ToolContext, agno_available

requires_agno = pytest.mark.skipif(not agno_available(), reason="the agno package is not installed")

ALICE = "alice-views"
BOB = "bob-views"
VIEW_ID = "0123456789ab"
QUOTE = {"ltp": 1520.5, "open": 1500.0, "high": 1530.0, "low": 1495.0, "prev_close": 1498.0}


def _app(*, rate_limited: bool = False) -> Flask:
    from blueprints.agent_views import agent_views_bp

    app = Flask(__name__)
    app.config.update(
        TESTING=True,
        SECRET_KEY="agent-views-tests",
        WTF_CSRF_ENABLED=False,
        RATELIMIT_ENABLED=rate_limited,
    )
    if rate_limited:
        limiter.init_app(app)
    app.register_blueprint(agent_views_bp)
    auth_stub = Blueprint("auth", __name__)
    auth_stub.add_url_rule("/login", "login", lambda: "login")
    app.register_blueprint(auth_stub)
    return app


@pytest.fixture
def chats(monkeypatch, tmp_path, rollover_half_a_day_away):
    import blueprints.agent_views as routes

    _session, cleanup = scratch_agent_db(monkeypatch, tmp_path)
    _platform_is_live(monkeypatch)
    enabled = limiter.enabled
    monkeypatch.setattr(limiter, "enabled", False)
    monkeypatch.setattr(routes, "get_api_key_for_tradingview", lambda user: f"key-{user}")
    view_reads.clear_cache()
    mine, _ = agent_db.create_conversation(ALICE, title="mine")
    theirs, _ = agent_db.create_conversation(BOB, title="theirs")
    quiet_bot, failure = agent_db.create_bot(
        ALICE, bots.checked({"name": "Notes only", "toolkits": ["memory"]}, creating=True)
    )
    assert quiet_bot is not None, failure
    quiet, _ = agent_db.create_conversation(ALICE, title="quiet", bot_id=quiet_bot["id"])
    assert mine and theirs and quiet
    yield SimpleNamespace(mine=int(mine["id"]), theirs=int(theirs["id"]), quiet=int(quiet["id"]))
    view_reads.clear_cache()
    limiter.enabled = enabled
    cleanup()


def _platform_is_live(monkeypatch) -> None:
    from database import settings_db

    monkeypatch.setattr(settings_db, "get_analyze_mode", lambda: False)


@pytest.fixture
def quotes(monkeypatch):
    from services import quotes_service

    seen: list[tuple[str, str, str]] = []

    def get_quotes(symbol, exchange, api_key=None):
        seen.append((symbol, exchange, api_key))
        return True, {"status": "success", "data": QUOTE}, 200

    monkeypatch.setattr(quotes_service, "get_quotes", get_quotes)
    return seen


def _read(client, chat: int, tool: str, args: Any = None):
    return client.post(
        "/agent/api/view-data", json={"conversation_id": chat, "tool": tool, "args": args}
    )


INFY = {"symbol": "INFY", "exchange": "NSE"}


@requires_agno
class TestARegistryRead:
    def test_a_quote_comes_back_as_data_with_its_source(self, chats, quotes):
        answer = _read(signed_in(_app(), ALICE), chats.mine, "quotes", INFY)

        assert answer.status_code == 200
        body = answer.get_json()
        assert body["status"] == "success"
        assert body["data"]["quote"]["ltp"] == 1520.5
        assert body["source"] == "Quote INFY"
        assert body["cached"] is False
        assert quotes == [("INFY", "NSE", f"key-{ALICE}")]

    def test_the_same_read_soon_after_is_answered_from_the_cache(self, chats, quotes):
        client = signed_in(_app(), ALICE)
        _read(client, chats.mine, "quotes", INFY)
        again = _read(client, chats.mine, "quotes", {"exchange": "NSE", "symbol": "INFY"})

        assert again.get_json()["cached"] is True
        assert len(quotes) == 1

    def test_another_users_cache_is_never_served(self, chats, quotes):
        _read(signed_in(_app(), ALICE), chats.mine, "quotes", INFY)
        _read(signed_in(_app(), BOB), chats.theirs, "quotes", INFY)
        assert [key for *_rest, key in quotes] == [f"key-{ALICE}", f"key-{BOB}"]

    def test_a_tool_failure_is_a_visible_state_and_not_a_number(self, chats, monkeypatch):
        from services import quotes_service

        monkeypatch.setattr(
            quotes_service,
            "get_quotes",
            lambda symbol, exchange, api_key=None: (
                False,
                {"status": "error", "message": "Symbol not found"},
                400,
            ),
        )
        answer = _read(
            signed_in(_app(), ALICE), chats.mine, "quotes", {"symbol": "NOPE", "exchange": "NSE"}
        )

        assert answer.status_code == 422
        body = answer.get_json()
        assert body["status"] == "error" and body["state"] == "failed"
        assert "<tool_result" not in body["message"]


@requires_agno
class TestWhatIsRefused:
    def test_somebody_elses_chat_is_not_there(self, chats, quotes):
        answer = _read(signed_in(_app(), ALICE), chats.theirs, "quotes", INFY)
        assert answer.status_code == 404
        assert quotes == []

    def test_a_signed_out_read_reaches_nothing(self, chats, quotes):
        answer = (
            _app()
            .test_client()
            .post(
                "/agent/api/view-data",
                json={"conversation_id": chats.mine, "tool": "quotes", "args": INFY},
            )
        )
        assert answer.status_code in (302, 401)
        assert quotes == []

    @pytest.mark.parametrize(
        ("tool", "status"),
        [
            ("place_order", 404),
            ("get_quote", 404),
            ("cancel_all_orders", 404),
            ("../quotes", 404),
            ("live_ltp", 400),
            ("", 400),
        ],
    )
    def test_a_name_outside_the_registry_runs_nothing(self, chats, quotes, tool, status):
        answer = _read(signed_in(_app(), ALICE), chats.mine, tool, INFY)
        assert answer.status_code == status
        assert answer.get_json()["status"] == "error"
        assert quotes == []

    @pytest.mark.parametrize(
        "args",
        [
            {"symbol": "INFY"},
            {"symbol": "INFY", "exchange": "NSE", "api_key": "stolen"},
            {"symbol": 5, "exchange": "NSE"},
            {"symbol": True, "exchange": "NSE"},
            {"symbol": "X" * 500, "exchange": "NSE"},
            ["INFY", "NSE"],
            "INFY",
        ],
    )
    def test_arguments_are_checked_before_anything_runs(self, chats, quotes, args):
        answer = _read(signed_in(_app(), ALICE), chats.mine, "quotes", args)
        assert answer.status_code == 422
        assert quotes == []

    def test_a_conversation_id_that_is_not_a_number_is_refused(self, chats, quotes):
        client = signed_in(_app(), ALICE)
        for value in ("1", True, None, 1.5):
            answer = client.post(
                "/agent/api/view-data",
                json={"conversation_id": value, "tool": "quotes", "args": INFY},
            )
            assert answer.status_code == 404
        assert quotes == []

    def test_a_bot_with_market_tools_off_cannot_read_a_quote(self, chats, quotes):
        answer = _read(signed_in(_app(), ALICE), chats.quiet, "quotes", INFY)
        assert answer.status_code == 403
        assert answer.get_json()["state"] == "off"
        assert "Notes only" in answer.get_json()["message"]
        assert quotes == []

    def test_a_switch_turned_off_stops_a_kept_answer_too(self, chats, quotes):
        from dataclasses import replace as replaced

        context = ToolContext(
            api_key="k", surface=SURFACE_CHAT, user_id=ALICE, trading_enabled=False
        )
        bot = bots.builtin()
        assert view_reads.read(context, bot, "quotes", INFY).cached is False

        notes_only = replaced(bot, toolkits=frozenset({"memory"}))
        with pytest.raises(views.ViewRefused) as refused:
            view_reads.read(context, notes_only, "quotes", INFY)

        assert refused.value.state == "off"
        assert len(quotes) == 1

    def test_no_api_key_says_where_to_make_one(self, chats, quotes, monkeypatch):
        import blueprints.agent_views as routes

        monkeypatch.setattr(routes, "get_api_key_for_tradingview", lambda user: None)
        answer = _read(signed_in(_app(), ALICE), chats.mine, "quotes", INFY)
        assert answer.status_code == 409
        assert "API Key page" in answer.get_json()["message"]

    def test_an_oversized_body_is_refused(self, chats, quotes):
        answer = _read(signed_in(_app(), ALICE), chats.mine, "quotes", {"symbol": "I" * 20000})
        assert answer.status_code == 400
        assert quotes == []


class TestTheRegistry:
    def test_every_view_names_a_toolkit_and_a_tool_or_is_served_by_the_browser(self):
        from services.agent.tools import TOOLKITS

        keys = {spec.key for spec in TOOLKITS}
        for view in views.VIEWS.values():
            if view.served == views.SERVED_BROWSER:
                assert view.toolkit is None and view.tool is None, view.name
            else:
                assert view.toolkit in keys, view.name
                assert view.tool, view.name

    def test_no_view_reads_through_a_tool_that_writes(self):
        writes = (
            "place",
            "modify",
            "cancel",
            "close",
            "exit",
            "transfer",
            "order_with",
            "smart_order",
        )
        for view in views.VIEWS.values():
            if view.tool is not None:
                assert not any(word in view.tool for word in writes), view.name

    @requires_agno
    def test_every_view_tool_exists_in_its_toolkit(self):
        from services.agent.tools import build_toolkits

        context = ToolContext(api_key="k", surface=SURFACE_CHAT, trading_enabled=False)
        for view in views.VIEWS.values():
            if view.toolkit is None:
                continue
            kits = build_toolkits(context, only={view.toolkit})
            assert kits, f"{view.name}: no {view.toolkit} toolkit on the chat surface"
            assert view.tool in kits[0].get_functions(), f"{view.name}: no {view.tool}"

    def test_the_greeks_view_says_implied_volatility_can_be_null(self):
        """An option past its expiry cut-off has none, and a view must not be told to expect a number."""
        greeks = views.VIEWS["option_greeks"]

        assert greeks.output["properties"]["implied_volatility"] == {"type": ["number", "null"]}
        assert "Implied volatility is null from the option's expiry cut-off" in greeks.description

    def test_the_committed_export_is_the_registry(self):
        from pathlib import Path

        committed = Path(__file__).resolve().parents[1] / views.EXPORT_PATH
        assert (
            committed.read_text(encoding="utf-8").replace("\r\n", "\n") == views.render_export()
        ), (
            "Regenerate it: python -m services.agent.views, then "
            "cd frontend && node scripts/generate-openui-prompt.mjs"
        )


# ---------------------------------------------------------------------------
# Connector tools
# ---------------------------------------------------------------------------


class FakeClient:
    def __init__(self, listed: list[dict[str, Any]], result: mcp_client.ToolResult) -> None:
        self.listed = listed
        self.result = result
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def list_tools(self) -> list[dict[str, Any]]:
        return self.listed

    def call_tool(self, name: str, arguments: dict[str, Any]) -> mcp_client.ToolResult:
        self.calls.append((name, dict(arguments)))
        return self.result


def _connector(source: str = "builtin", **spec: Any) -> Connector:
    values: dict[str, Any] = {
        "key": "screener",
        "title": "Screener",
        "url": "https://example.invalid/mcp",
        "description": "Test server.",
        "use_for": "tests",
        "default_permission": "allow",
    }
    values.update(spec)
    read_tools = frozenset() if source == "custom" else frozenset({"top_gainers", "breadth"})
    return Connector(spec=McpServerSpec(**values), source=source, read_tools=read_tools)


LISTED = [
    {"name": "top_gainers", "annotations": {"readOnlyHint": True}},
    {"name": "breadth", "annotations": {}},
    {"name": "set_alert", "annotations": {"readOnlyHint": False}},
    {"name": "place_basket", "annotations": {"readOnlyHint": True}},
]


@pytest.fixture
def screener(monkeypatch):
    _platform_is_live(monkeypatch)
    holder = SimpleNamespace(connector=_connector(), client=None, switch=True)
    holder.client = FakeClient(
        LISTED,
        mcp_client.ToolResult(
            text='{"rows": "from text"}', structured={"rows": [{"symbol": "INFY"}]}
        ),
    )
    monkeypatch.setattr(
        view_connectors, "connectors_for_surface", lambda surface, allowed: (holder.connector,)
    )
    monkeypatch.setattr(mcp_client, "client_for", lambda connector: holder.client)

    from services.agent import builder

    monkeypatch.setattr(
        builder,
        "effective_tool_switches",
        lambda context: SimpleNamespace(mcp=holder.switch and context.mcp_enabled, trading=False),
    )
    return holder


def _context(**values: Any) -> ToolContext:
    return ToolContext(api_key="k", surface=SURFACE_CHAT, trading_enabled=False, **values)


class TestAConnectorRead:
    def test_an_allowed_read_tool_answers_with_its_structured_content(self, screener):
        data, label = view_connectors.read(_context(), "screener", "top_gainers", {})
        assert data == {"rows": [{"symbol": "INFY"}]}
        assert label == "Screener (connector) top_gainers"
        assert screener.client.calls == [("top_gainers", {})]

    def test_text_is_parsed_when_there_is_no_structured_content(self, screener):
        screener.client.result = mcp_client.ToolResult(text='{"rows": [1, 2]}')
        data, _label = view_connectors.read(_context(), "screener", "top_gainers", {})
        assert data == {"rows": [1, 2]}

    @pytest.mark.parametrize(
        ("connector", "tool", "status"),
        [
            (_connector(default_permission="ask"), "top_gainers", 403),
            (_connector(tool_permissions=(("top_gainers", "block"),)), "top_gainers", 404),
            (_connector(), "set_alert", 403),
            (_connector(), "place_basket", 403),
            (_connector(), "not_listed", 403),
            (_connector(source="custom"), "not_listed", 404),
            (_connector(), "../top_gainers", 404),
            (_connector(source="custom"), "breadth", 403),
            (_connector(source="custom"), "set_alert", 403),
        ],
    )
    def test_only_allowed_tools_that_read_are_called(self, screener, connector, tool, status):
        screener.connector = connector
        with pytest.raises(views.ViewRefused) as refused:
            view_connectors.read(_context(), "screener", tool, {})
        assert refused.value.status == status
        assert screener.client.calls == []

    def test_a_tool_only_a_connectors_own_view_may_call_is_never_read(self, screener):
        screener.connector = _connector(source="custom")
        screener.client.listed = [
            *LISTED,
            {
                "name": "view_state",
                "annotations": {"readOnlyHint": True},
                "_meta": {"ui": {"visibility": ["app"]}},
            },
        ]

        with pytest.raises(views.ViewRefused) as refused:
            view_connectors.read(_context(), "screener", "view_state", {})

        assert refused.value.status == 403 and "own view" in refused.value.message
        assert screener.client.calls == []

    def test_a_custom_connectors_tool_marked_read_only_is_read(self, screener):
        screener.connector = _connector(source="custom")
        data, _label = view_connectors.read(_context(), "screener", "top_gainers", {})
        assert data == {"rows": [{"symbol": "INFY"}]}

    def test_connectors_off_for_the_chat_reads_nothing(self, screener):
        for context in (_context(mcp_enabled=False), _context()):
            screener.switch = context.mcp_enabled is False
            with pytest.raises(views.ViewRefused) as refused:
                view_connectors.read(context, "screener", "top_gainers", {})
            assert refused.value.status == 403
        assert screener.client.calls == []

    def test_a_connector_the_chat_does_not_reach_is_not_there(self, screener):
        with pytest.raises(views.ViewRefused) as refused:
            view_connectors.read(_context(), "other", "top_gainers", {})
        assert refused.value.status == 404

    def test_a_tool_error_is_shown_in_the_trader_words(self, screener):
        def failing(name, arguments):
            raise mcp_client.McpToolError("Screener could not answer that.")

        screener.client.call_tool = failing
        with pytest.raises(views.ViewRefused) as refused:
            view_connectors.read(_context(), "screener", "top_gainers", {})
        assert refused.value.status == 502
        assert refused.value.state == "failed"

    @pytest.mark.parametrize("args", ["not json", [1, 2], {"deep": "x" * 20000}])
    def test_arguments_go_through_the_agents_own_check(self, args):
        with pytest.raises(views.ViewRefused) as refused:
            view_connectors.checked_arguments(args)
        assert refused.value.status == 422

    def test_a_tool_set_to_ask_first_stops_a_kept_answer_too(self, screener):
        bot = bots.builtin()
        view_reads.read(_context(user_id=ALICE), bot, "mcp:screener/top_gainers", {})
        screener.connector = _connector(default_permission="ask")

        with pytest.raises(views.ViewRefused) as refused:
            view_reads.read(_context(user_id=ALICE), bot, "mcp:screener/top_gainers", {})

        assert refused.value.status == 403
        assert len(screener.client.calls) == 1
        view_reads.clear_cache()

    def test_a_connector_read_is_cached_per_user_and_bot(self, screener):
        bot = bots.builtin()
        first = view_reads.read(_context(user_id=ALICE), bot, "mcp:screener/top_gainers", {})
        second = view_reads.read(_context(user_id=ALICE), bot, "mcp:screener/top_gainers", None)
        other = view_reads.read(_context(user_id=BOB), bot, "mcp:screener/top_gainers", {})
        assert (first.cached, second.cached, other.cached) == (False, True, False)
        assert len(screener.client.calls) == 2
        view_reads.clear_cache()

    @pytest.mark.parametrize(
        "name", ["mcp:screener", "mcp:/top_gainers", "mcp:Screener/top_gainers", "mcp:a/b/c"]
    )
    def test_a_malformed_connector_name_is_not_a_connector_read(self, name):
        assert views.connector_tool(name) is None


# ---------------------------------------------------------------------------
# Rate limit
# ---------------------------------------------------------------------------


@requires_agno
def test_a_screen_of_views_is_rate_limited_per_user(chats, quotes, monkeypatch):
    import blueprints.agent_views as routes

    monkeypatch.setattr(routes, "VIEW_DATA_RATE_LIMIT", "3 per minute")
    app = _app(rate_limited=True)
    limiter.enabled = True
    try:
        alice = signed_in(app, ALICE)
        statuses = [_read(alice, chats.mine, "quotes", INFY).status_code for _ in range(4)]
        assert statuses == [200, 200, 200, 429]
        assert _read(signed_in(app, BOB), chats.theirs, "quotes", INFY).status_code == 200
    finally:
        limiter.reset()


# ---------------------------------------------------------------------------
# A picker's value, kept on the message that drew the view
# ---------------------------------------------------------------------------


def _put_state(client, chat: int, view: str, state: Any):
    return client.put(f"/agent/api/views/{chat}/{view}/state", json={"state": state})


def _drawn(chat: int, *views_drawn: str) -> int:
    row, failure = agent_db.add_message(
        chat,
        "assistant",
        "Here is the view.",
        notices=[
            {"type": "ui", "content": "root = Col([])", "view": view}
            for view in views_drawn or (VIEW_ID,)
        ],
    )
    assert row is not None, failure
    return int(row["id"])


OTHER_VIEW = "abcdefabcdef"


class TestAViewKeepsItsPickedValues:
    def test_the_values_are_kept_on_the_message_that_drew_the_view(self, chats):
        _drawn(chats.mine)
        answer = _put_state(signed_in(_app(), ALICE), chats.mine, VIEW_ID, {"$tf": "5m", "$n": 3})

        assert answer.status_code == 200
        notices = agent_db.turn_rows(chats.mine)[-1]["notices"]
        assert notices[0]["state"] == {"$tf": "5m", "$n": 3}

    def test_a_view_not_saved_yet_says_so(self, chats):
        answer = _put_state(signed_in(_app(), ALICE), chats.mine, VIEW_ID, {"$tf": "5m"})
        assert answer.status_code == 404

    def test_somebody_elses_view_is_not_there(self, chats):
        _drawn(chats.theirs)
        answer = _put_state(signed_in(_app(), ALICE), chats.theirs, VIEW_ID, {"$tf": "5m"})
        assert answer.status_code == 404
        assert "state" not in agent_db.turn_rows(chats.theirs)[-1]["notices"][0]

    @pytest.mark.parametrize(
        "state",
        [
            {"tf": "5m"},
            {"$tf": {"nested": 1}},
            {"$tf": ["5m"]},
            {"$tf": "x" * 201},
            "5m",
        ],
    )
    def test_only_short_scalar_values_under_dollar_names_are_kept(self, chats, state):
        _drawn(chats.mine)
        answer = _put_state(signed_in(_app(), ALICE), chats.mine, VIEW_ID, state)
        assert answer.status_code == 400

    def test_up_to_48_values_are_kept_and_more_are_refused_in_words(self, chats):
        _drawn(chats.mine)
        client = signed_in(_app(), ALICE)
        kept = _put_state(client, chats.mine, VIEW_ID, {f"$k{index}": 1 for index in range(48)})
        refused = _put_state(client, chats.mine, VIEW_ID, {f"$k{index}": 1 for index in range(49)})

        assert kept.status_code == 200
        assert refused.status_code == 400
        assert refused.get_json()["message"] == "A view keeps at most 48 picked values."
        assert len(agent_db.turn_rows(chats.mine)[-1]["notices"][0]["state"]) == 48

    def test_a_view_drawn_many_replies_ago_is_still_found(self, chats):
        _drawn(chats.mine)
        for index in range(201):
            row, failure = agent_db.add_message(chats.mine, "assistant", f"Reply {index}.")
            assert row is not None, failure

        answer = _put_state(signed_in(_app(), ALICE), chats.mine, VIEW_ID, {"$tf": "5m"})

        assert answer.status_code == 200

    def test_a_view_id_written_in_a_reply_is_not_a_drawn_view(self, chats):
        row, failure = agent_db.add_message(
            chats.mine, "assistant", "x", notices=[{"type": "viz", "title": VIEW_ID}]
        )
        assert row is not None, failure
        answer = _put_state(signed_in(_app(), ALICE), chats.mine, VIEW_ID, {"$tf": "5m"})
        assert answer.status_code == 404

    def test_two_views_of_one_message_saved_at_once_both_keep_their_values(
        self, chats, monkeypatch
    ):
        _drawn(chats.mine, VIEW_ID, OTHER_VIEW)
        writers = agent_db._view_state_writers
        main = threading.current_thread()
        real_commit = agent_db.db_session.commit
        rival = threading.Thread(
            target=lambda: _save_then_close(chats.mine, OTHER_VIEW, {"$tf": "15m"})
        )

        def commit_after_a_rival_save() -> None:
            if threading.current_thread() is main and rival.ident is None:
                rival.start()
                assert wait_until(
                    lambda: not rival.is_alive() or _writers_on(writers, chats.mine) == 2, 10
                )
            real_commit()

        monkeypatch.setattr(agent_db.db_session, "commit", commit_after_a_rival_save)
        assert agent_db.save_view_state(chats.mine, VIEW_ID, {"$tf": "5m"})
        rival.join(10)

        notices = agent_db.turn_rows(chats.mine)[-1]["notices"]
        assert [entry.get("state") for entry in notices] == [{"$tf": "5m"}, {"$tf": "15m"}]

    @pytest.mark.parametrize("view", ["ABCDEF012345", "0123", "0123456789abc", "../../x"])
    def test_a_view_id_is_twelve_hex_digits(self, chats, view):
        _drawn(chats.mine)
        answer = _put_state(signed_in(_app(), ALICE), chats.mine, view, {"$tf": "5m"})
        assert answer.status_code in (400, 404)
        assert "state" not in agent_db.turn_rows(chats.mine)[-1]["notices"][0]


def _save_then_close(chat: int, view: str, state: dict[str, Any]) -> None:
    try:
        assert agent_db.save_view_state(chat, view, state)
    finally:
        agent_db.db_session.remove()


def _writers_on(writers: Any, chat: int) -> int:
    entry = writers._entries.get(chat)
    return entry.refs if entry is not None else 0


def test_the_answer_size_is_capped():
    with pytest.raises(views.ViewRefused) as refused:
        view_reads._answer({"rows": ["x" * 1000] * 500}, "Quote")
    assert refused.value.status == 413
    assert json.dumps(view_reads._answer({"rows": [1]}, "Quote").data) == '{"rows": [1]}'
