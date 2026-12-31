"""Paper bots: a bot that trades on paper reaches the sandbox, whatever the platform's mode.

Every agent table lives in a scratch SQLite file. No test reaches a broker: the
services a tool calls are stubs that record the mode they were called in, and
the sandbox's engine and scheduler are stubs that record being started or stopped.
"""

from __future__ import annotations

import json
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from agent_engines_harness import agent_app, scratch_agent_db, signed_in

import blueprints.agent as agent_routes
import services.analyzer_service as analyzer_service
import services.funds_service as funds_service
from database import agent_db, settings_db
from limiter import limiter
from services.agent import bots, builder, prompts
from services.agent.engines.approvals import RequestKind
from services.agent.engines.bridge_tools import ask_for, prepared_functions
from services.agent.frames import EngineRequest
from services.agent.tools import ToolContext
from services.agent.tools.account import AccountToolkit
from utils import real_threading

pytestmark = pytest.mark.usefixtures("rollover_half_a_day_away")

USER = "paper-tests"
API = "/agent/api"


class _LiveSetting:
    """The stored analyzer setting, off: the platform trades live."""

    generation = 0

    def get(self, _key: str, _default: Any = None) -> bool:
        return False


@pytest.fixture(autouse=True)
def live_platform(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings_db, "_settings_cache", _LiveSetting())


@pytest.fixture
def store(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[None]:
    _session, cleanup = scratch_agent_db(monkeypatch, tmp_path)
    yield
    cleanup()


@pytest.fixture
def sandbox(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """The sandbox's engine and scheduler, recording each start and stop."""
    import sandbox.execution_thread as execution_thread
    import sandbox.squareoff_thread as squareoff_thread

    seen: list[str] = []

    def record(name: str, answer: Any) -> Any:
        def call(*_args: Any, **_kwargs: Any) -> Any:
            seen.append(name)
            return answer

        return call

    monkeypatch.setattr(
        execution_thread, "start_execution_engine", record("start engine", (True, ""))
    )
    monkeypatch.setattr(
        execution_thread, "stop_execution_engine", record("stop engine", (True, ""))
    )
    monkeypatch.setattr(
        squareoff_thread, "start_squareoff_scheduler", record("start scheduler", None)
    )
    monkeypatch.setattr(
        squareoff_thread, "stop_squareoff_scheduler", record("stop scheduler", None)
    )
    return seen


class TestTheOverride:
    def test_only_the_block_reads_analyzer_mode_on(self) -> None:
        elsewhere: list[bool] = []

        with settings_db.paper_trading():
            inside = settings_db.get_analyze_mode()
            other = threading.Thread(
                target=lambda: elsewhere.append(settings_db.get_analyze_mode())
            )
            other.start()
            other.join()

        assert inside is True
        assert elsewhere == [False]
        assert settings_db.get_analyze_mode() is False

    def test_a_call_handed_to_the_hub_keeps_the_override(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(real_threading, "_needs_marshal", lambda: True)

        def hub() -> None:
            real_threading._hub_queue.get(timeout=5)()

        def through_hub() -> bool:
            worker = threading.Thread(target=hub)
            worker.start()
            try:
                return real_threading.run_on_hub(settings_db.get_analyze_mode, timeout=5)
            finally:
                worker.join()

        with settings_db.paper_trading():
            assert through_hub() is True
        assert through_hub() is False


def _account(paper: bool) -> AccountToolkit:
    return AccountToolkit(ToolContext(api_key="k", conversation_id=1, paper=paper))


def _answer(text: str) -> dict[str, Any]:
    body = text.split("\n", 1)[1].rsplit("\n", 1)[0]
    return json.loads(body)


def _funds(*, paper: bool) -> dict[str, Any]:
    entrypoint = _account(paper=paper).get_functions()["get_funds"].entrypoint
    assert entrypoint is not None
    return _answer(entrypoint())


@pytest.fixture
def funds(monkeypatch: pytest.MonkeyPatch) -> list[bool]:
    """The funds service, recording whether it was called in analyzer mode."""
    modes: list[bool] = []

    def get_funds(api_key: str | None = None) -> tuple[bool, dict, int]:
        modes.append(settings_db.get_analyze_mode())
        return True, {"status": "success", "data": {"availablecash": "100000"}}, 200

    monkeypatch.setattr(funds_service, "get_funds", get_funds)
    return modes


class TestTheTools:
    def test_a_paper_bot_s_account_reads_come_from_the_sandbox(self, funds: list[bool]) -> None:
        answer = _funds(paper=True)

        assert funds == [True]
        assert answer["mode"] == "analyze"
        assert answer["mode_note"].startswith("This bot trades on paper")

    def test_other_bots_read_the_platform_s_own_account(self, funds: list[bool]) -> None:
        answer = _funds(paper=False)

        assert funds == [False]
        assert answer["mode"] == "live" and "mode_note" not in answer

    def test_a_paper_bot_s_model_is_offered_the_same_tools(self) -> None:
        def schemas(paper: bool) -> dict[str, Any]:
            functions, _gated = prepared_functions([_account(paper)])
            return {name: function.to_dict() for name, function in functions.items()}

        assert schemas(paper=True) == schemas(paper=False)

    def test_every_tool_of_a_paper_run_is_wrapped(self) -> None:
        context = ToolContext(api_key="k", conversation_id=1, trading_enabled=True, paper=True)

        for toolkit in builder.run_toolkits(context):
            for name, function in toolkit.get_functions().items():
                assert hasattr(function.entrypoint, "__wrapped__"), name


@pytest.mark.usefixtures("store")
class TestTheBot:
    def test_a_bot_trades_live_until_it_is_set_to_paper(self) -> None:
        assert bots.checked({"name": "Desk"}, creating=True)["paper"] is False
        assert bots.checked({"paper": True}, creating=False) == {"paper": True}

    def test_paper_must_be_true_or_false(self) -> None:
        with pytest.raises(ValueError, match="paper must be true or false"):
            bots.checked({"paper": "false"}, creating=False)

    def test_a_paper_bot_s_run_is_a_paper_run(self) -> None:
        live = ToolContext(api_key="k")

        assert bots.scoped(live, bots.Bot(id=3, name="Desk", paper=True)).paper is True
        assert bots.scoped(live, bots.Bot(id=4, name="Live desk")).paper is False
        assert bots.scoped(live, bots.Bot(id=None, name="OpenAlgo")).paper is False
        assert bots.scoped(live, bots.Bot(id=None, name="OpenAlgo", paper=True)).paper is True

    def test_a_resumed_run_reads_paper_back_from_its_session(self) -> None:
        state = builder.build_session_state(ToolContext(api_key="k", paper=True))

        assert state["paper"] is True
        assert ToolContext.from_session_state(state, api_key="k").paper is True

    def test_the_store_says_whether_any_bot_trades_on_paper(self) -> None:
        assert agent_db.any_paper_bot() is False
        created, _ = agent_db.create_bot(
            USER, bots.checked({"name": "Desk", "paper": True}, creating=True)
        )
        assert created is not None and created["paper"] is True

        assert agent_db.any_paper_bot() is True


class TestThePrompt:
    def test_a_paper_run_is_told_its_orders_and_figures_are_the_sandbox_s(self) -> None:
        text = prompts.build_system_prompt(trading_enabled=True, paper=True)

        assert prompts.PAPER_LINE in text
        assert "Analyzer mode is" not in text

    def test_an_engine_on_paper_is_told_the_same(self) -> None:
        text = prompts.build_engine_system_prompt(read_tools=True, order_tools=True, paper=True)

        assert prompts.PAPER_LINE in text
        assert "Analyzer mode is off" not in text

    def test_a_live_run_still_hears_that_orders_reach_the_broker(self) -> None:
        text = prompts.build_system_prompt(trading_enabled=True)

        assert "Analyzer mode is off" in text and prompts.PAPER_LINE not in text


class TestTheApprovalCard:
    def test_an_engine_order_of_a_paper_bot_says_so(self) -> None:
        args = {"symbol": "SBIN", "exchange": "NSE", "action": "BUY", "quantity": 1}

        assert ask_for("place_order", RequestKind.ORDER, args, paper=True).paper is True
        assert ask_for("place_order", RequestKind.ORDER, args).paper is False

    def test_the_request_frame_carries_it(self) -> None:
        frame = EngineRequest(
            run_id="r",
            request_id="q",
            kind="order",
            tool="place_order",
            server=None,
            args={},
            summary="Buy 1 SBIN.",
            missing=[],
            expires_at=1.0,
            paper=True,
        )

        assert frame.to_dict()["paper"] is True


@pytest.mark.usefixtures("store")
class TestTheSandbox:
    def test_switching_analyzer_off_keeps_the_sandbox_for_paper_bots(
        self, sandbox: list[str]
    ) -> None:
        agent_db.create_bot(USER, bots.checked({"name": "Desk", "paper": True}, creating=True))

        analyzer_service._reconcile_sandbox(False, with_scheduler=True, catchup=False)

        assert sandbox == []

    def test_with_no_paper_bot_switching_analyzer_off_stops_it(self, sandbox: list[str]) -> None:
        analyzer_service._reconcile_sandbox(False, with_scheduler=True, catchup=False)

        assert sandbox == ["stop engine", "stop scheduler"]

    @pytest.fixture
    def client(self, monkeypatch: pytest.MonkeyPatch) -> Any:
        monkeypatch.setattr(limiter, "enabled", False)
        monkeypatch.setattr(agent_routes, "_openalgo_api_key", lambda _username: "oa-test-key")
        return signed_in(agent_app(), USER)

    def test_saving_a_paper_bot_starts_the_sandbox(self, client: Any, sandbox: list[str]) -> None:
        response = client.post(f"{API}/bots", json={"name": "Live desk"})
        assert response.status_code == 201
        assert sandbox == []
        bot_id = response.get_json()["data"]["id"]

        response = client.patch(f"{API}/bots/{bot_id}", json={"paper": True})

        assert response.status_code == 200 and response.get_json()["data"]["paper"] is True
        assert sandbox == ["start engine", "start scheduler"]
