"""A turn that draws views: what is stored, what a chat app is told, what an API run reads.

Each ``render_ui`` call is a view of its own, stored in the order it was drawn
beside the charts, so a reload shows the same answer. A chat app cannot show a
view, so its answer says one is in OpenAlgo's chat. An API run reads the view
guide with ``read_ui_guide`` rather than carrying it in every request.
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
