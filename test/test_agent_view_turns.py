"""A turn that draws views: what is stored, what a chat app is told, what an API run reads.

Each ``render_ui`` call is a view of its own, stored in the order it was drawn
beside the charts, so a reload shows the same answer, and so is a data tool's
card. A chat app cannot show a view, so its answer says one is in OpenAlgo's
chat, and its turn draws no data tool card. An API run reads the view guide
with ``read_ui_guide`` rather than carrying it in every request.
"""

from __future__ import annotations

from typing import Any

import pytest

from services.agent import chat_bridge, prompts
from services.agent.tools import (
    SURFACE_CHART,
    SURFACE_CHAT,
    ToolContext,
    agno_available,
    build_toolkits,
    snapshot_cards,
)
from services.agent.tools.mcp import CONNECTOR_CARD

requires_agno = pytest.mark.skipif(not agno_available(), reason="the agno package is not installed")


def _ui(view: str, markup: str = 'root = Col([Text("x")])') -> dict[str, Any]:
    return {"type": "ui", "delta": markup, "view": view}


def _viz(kind: str = "candles") -> dict[str, Any]:
    return {"type": "viz", "kind": kind, "spec": {"bars": []}, "title": "", "source": ""}


class TestTheTurnKeepsEachView:
    def _recorder(self):
        from blueprints.agent import _TurnRecorder

        return _TurnRecorder()

    def test_views_and_charts_are_kept_in_the_order_they_were_drawn(self):
        recorder = self._recorder()
        for frame in (_ui("aaaaaaaaaaaa", "root = Col([])"), _viz(), _ui("bbbbbbbbbbbb")):
            recorder.observe(frame)

        kept = [entry for entry in recorder.sidecar() if entry["type"] in ("ui", "viz")]

        assert [entry["type"] for entry in kept] == ["ui", "viz", "ui"]
        assert [entry.get("view") for entry in kept if entry["type"] == "ui"] == [
            "aaaaaaaaaaaa",
            "bbbbbbbbbbbb",
        ]
        assert kept[0]["content"] == "root = Col([])"

    def test_views_are_capped_on_their_own_and_do_not_use_up_the_charts(self):
        from blueprints.agent import MAX_STORED_VIEWS, MAX_STORED_VIZ

        recorder = self._recorder()
        for index in range(MAX_STORED_VIEWS + 3):
            recorder.observe(_ui(f"{index:012x}"))
        for _ in range(MAX_STORED_VIZ + 2):
            recorder.observe(_viz())

        kept = recorder.sidecar()
        assert sum(entry["type"] == "ui" for entry in kept) == MAX_STORED_VIEWS
        assert sum(entry["type"] == "viz" for entry in kept) == MAX_STORED_VIZ

    def test_the_pages_a_view_cites_are_kept_with_it(self):
        page = "https://www.rbi.org.in/Scripts/BS_PressReleaseDisplay.aspx?prid=61234"
        recorder = self._recorder()
        recorder.observe({**_ui("dddddddddddd"), "pages": [page, 7, None]})
        recorder.observe({**_ui("eeeeeeeeeeee"), "pages": []})
        recorder.observe({**_ui("ffffffffffff"), "pages": "not a list"})

        kept = [entry for entry in recorder.sidecar() if entry["type"] == "ui"]

        assert kept[0] == {
            "type": "ui",
            "content": 'root = Col([Text("x")])',
            "view": "dddddddddddd",
            "pages": [page],
        }
        assert "pages" not in kept[1] and "pages" not in kept[2]

    def test_a_turn_that_only_drew_a_view_is_worth_keeping(self):
        recorder = self._recorder()
        recorder.observe(_ui("cccccccccccc"))
        assert recorder.has_content()

    def test_the_answer_after_a_message_sent_mid_answer_keeps_only_its_own_views(self):
        recorder = self._recorder()
        recorder.observe(_ui("aaaaaaaaaaaa"))
        recorder.observe(_viz())

        recorder.restart()
        recorder.observe(_ui("bbbbbbbbbbbb"))

        kept = [entry for entry in recorder.sidecar() if entry["type"] in ("ui", "viz")]
        assert [entry.get("view") for entry in kept] == ["bbbbbbbbbbbb"]


class FakeMessenger:
    def __init__(self) -> None:
        self.said: list[str] = []

    def say(self, text: str) -> None:
        self.said.append(text)

    def working(self) -> None:
        pass

    def ask(self, text: str, token: str, can_approve: bool) -> None:
        self.said.append(text)

    def show(self, media: Any) -> bool:
        return False


TURN = chat_bridge.Turn("trader", 1, trading=False)


class TestAChatAppIsToldAViewIsInTheChat:
    def _answer(self, frames: list[dict[str, Any]]) -> str | None:
        return chat_bridge.read(
            [{"type": "token", "delta": "Here it is."}, *frames, {"type": "done"}],
            FakeMessenger(),
            TURN,
        ).answer()

    @pytest.mark.parametrize("frames", [[_ui("aaaaaaaaaaaa")], [_viz()], [_ui("a" * 12), _viz()]])
    def test_a_view_or_chart_adds_one_line_saying_where_it_is(self, frames):
        answer = self._answer(frames)
        assert answer is not None
        assert answer.count(chat_bridge.DRAWN) == 1
        assert answer.startswith("Here it is.")

    def test_a_connector_sign_in_card_is_not_a_view(self):
        assert chat_bridge.DRAWN not in (self._answer([_viz(CONNECTOR_CARD)]) or "")

    def test_an_answer_with_nothing_drawn_has_no_note(self):
        assert chat_bridge.DRAWN not in (self._answer([]) or "")


@requires_agno
class TestAnApiRunReadsTheGuide:
    def _guide(self, surface: str):
        from services.agent.engines.bridge_tools import guide_toolkit

        context = ToolContext(api_key="k", surface=surface)
        return guide_toolkit(context, build_toolkits(context))

    def test_a_run_offered_render_ui_gets_the_guide_tool(self):
        guide = self._guide(SURFACE_CHAT)
        assert guide is not None
        function = guide.functions[prompts.UI_GUIDE_TOOL]
        assert "openui" in function.description
        assert function.entrypoint(topic="openui") == prompts.UI_GUIDES["openui"]

    def test_the_live_guide_stays_in_the_api_prompt(self):
        from agno.exceptions import RetryAgentRun

        guide = self._guide(SURFACE_CHAT)
        with pytest.raises(RetryAgentRun):
            guide.functions[prompts.UI_GUIDE_TOOL].entrypoint(topic="live")
        assert prompts.UI_GUIDES["live"] in prompts.build_system_prompt(surface=SURFACE_CHAT)

    def test_the_chart_panel_draws_views_and_reads_the_guide_like_the_chat(self):
        guide = self._guide(SURFACE_CHART)
        assert guide is not None
        function = guide.functions[prompts.UI_GUIDE_TOOL]
        assert function.entrypoint(topic="openui") == prompts.UI_GUIDES["openui"]

    def test_the_api_prompt_points_at_the_guide(self):
        prompt = prompts.build_system_prompt(surface=SURFACE_CHAT)
        assert f"Call `{prompts.UI_GUIDE_TOOL}` with topic openui" in prompt
        assert "## Component Signatures" not in prompt


def _snapshot(read: str = "quotes") -> dict[str, Any]:
    return {
        "type": "viz",
        "kind": "snapshot",
        "spec": {"read": read, "args": {}, "data": {}, "as_of": 0.0, "mode": "live"},
        "title": "Quote INFY",
        "source": "Quote INFY",
    }


class TestADataToolsCardIsKept:
    def test_cards_are_capped_on_their_own_and_do_not_use_up_the_charts(self):
        from blueprints.agent import MAX_STORED_SNAPSHOTS, MAX_STORED_VIZ, _TurnRecorder

        recorder = _TurnRecorder()
        for _ in range(MAX_STORED_SNAPSHOTS + 2):
            recorder.observe(_snapshot())
        for _ in range(MAX_STORED_VIZ + 2):
            recorder.observe(_viz())

        kept = [entry for entry in recorder.sidecar() if entry["type"] == "viz"]
        assert sum(entry["kind"] == "snapshot" for entry in kept) == MAX_STORED_SNAPSHOTS
        assert sum(entry["kind"] == "candles" for entry in kept) == MAX_STORED_VIZ
        assert kept[0] == _snapshot()


class TestOnlyAPageTurnDrawsDataCards:
    def test_a_page_turn_carries_the_card_record_and_a_chat_app_turn_does_not(self):
        import blueprints.agent as bp
        from services.agent.tools import snapshot_cards

        page = bp._build_context("u", "key", {}, 1, "chat", operator_message="hi")
        app = bp._build_context(
            "u", "key", {bp.CHAT_APP_FIELD: True}, 1, "chat", operator_message="hi"
        )

        assert isinstance(page.extras[snapshot_cards.KEY], snapshot_cards.SnapshotCards)
        assert snapshot_cards.KEY not in app.extras

    def test_two_turns_do_not_share_a_record(self):
        import blueprints.agent as bp
        from services.agent.tools import snapshot_cards

        first = bp._build_context("u", "key", {}, 1, "chat", operator_message="hi")
        second = bp._build_context("u", "key", {}, 1, "chat", operator_message="hi")

        assert first.extras[snapshot_cards.KEY] is not second.extras[snapshot_cards.KEY]

    def test_a_chat_app_turn_and_its_resume_are_marked_as_a_chat_apps(self, monkeypatch):
        import blueprints.agent as bp
        from services.agent.unattended import ChannelResume

        bodies: list[dict[str, Any]] = []
        monkeypatch.setattr(bp, "_with_stream_slot", lambda start, **_kw: start(None))
        monkeypatch.setattr(bp, "_preconditions_for", lambda *_a, **_k: ("key", None))
        monkeypatch.setattr(
            bp, "_start_chat_turn", lambda _t, _u, _k, body, **_kw: bodies.append(body)
        )
        monkeypatch.setattr(bp, "_resume_paused_run", lambda _t, _u, _k, body: bodies.append(body))
        monkeypatch.setattr(bp, "_followed", lambda answer: answer)
        monkeypatch.setattr(bp, "_refused_turn", lambda answer: answer)

        bp.start_channel_turn("u", 1, "Is NIFTY up?", False)
        bp.start_channel_resume(
            "u", 1, ChannelResume("r", "s", (("c", "place_order"),), True), False
        )
        bp.start_unattended_turn("u", 1, "Check NIFTY", {}, "routine")

        assert [body.get(bp.CHAT_APP_FIELD) for body in bodies] == [True, True, False]


class TestTheModelIsToldACardShowsItsFigures:
    def test_every_prompt_with_the_data_tools_carries_the_rule(self):
        rule = prompts.DATA_CARDS_SECTION.body.strip()

        assert rule in prompts.build_system_prompt(surface="chat")
        assert rule in prompts.build_system_prompt(surface="chart")
        assert rule in prompts.build_engine_system_prompt(read_tools=True)

    def test_no_prompt_or_tool_answer_places_a_card_above_or_below_the_answer(self):
        prompts_seen = [
            prompts.build_system_prompt(surface="chat"),
            prompts.build_system_prompt(surface="chart"),
            prompts.build_engine_system_prompt(read_tools=True),
        ]
        told = [snapshot_cards.CARD_SHOWN, snapshot_cards.CHART_SHOWN]

        assert all("shown with your answer" in line for line in told)
        for text in prompts_seen + told:
            assert "above your answer" not in text and "below your answer" not in text

    def test_a_prompt_without_the_data_tools_leaves_it_out(self):
        title = prompts.DATA_CARDS_SECTION.title

        assert title not in prompts.build_engine_system_prompt(read_tools=False)
        assert title not in prompts.build_system_prompt(surface="chat", toolkits={"options"})
