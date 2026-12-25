"""A new bot sets itself up for the job the trader picks in its first chat."""

from __future__ import annotations

import types
from typing import Any

import pytest
import test_agent_bots as bot_tests

from blueprints import agent as agent_routes
from database import agent_db
from services.agent import bot_profile, bot_setup, builder
from services.agent.tools import ToolContext
from services.agent.tools.memory import MemoryToolkit

USER = bot_tests.USER
API = bot_tests.API
store = bot_tests.store
routes = bot_tests.routes


def pick(routes: Any, **body: Any) -> Any:
    return routes.client.post(
        f"{API}/chat/stream", json={"message": "Watching the market for me", **body}
    )


def section_keys(routes: Any, turn: int) -> list[str]:
    (_asked, kwargs) = routes.built[turn]
    return [section.key for section in kwargs["extra_sections"]]


def write_instructions(bot_id: int, text: str) -> None:
    updated, message = agent_db.update_bot(bot_id, USER, {"instructions": text})
    assert updated is not None, message


class TestStartingSetup:
    def test_a_pick_opens_a_chat_that_sets_the_bot_up(self, routes: Any) -> None:
        bot = bot_tests.new_bot(name="Desk")

        response = pick(routes, bot_id=bot["id"], setup=True)
        response.get_data()

        assert response.status_code == 200
        (opened,) = agent_db.list_conversations(USER)
        assert opened["setting_up"] is True
        (asked, _kwargs) = routes.built[0]
        assert asked.bot_setup is True
        assert bot_setup.SECTION_KEY in section_keys(routes, 0)

    def test_the_trader_s_answers_in_that_chat_are_setup_until_the_bot_has_instructions(
        self, routes: Any
    ) -> None:
        bot = bot_tests.new_bot(name="Desk")
        pick(routes, bot_id=bot["id"], setup=True).get_data()
        (opened,) = agent_db.list_conversations(USER)

        bot_tests.chat(routes, conversation_id=opened["id"], message="NIFTY options")
        write_instructions(bot["id"], "Watch NIFTY options.")
        bot_tests.chat(routes, conversation_id=opened["id"], message="Thanks")

        assert routes.built[1][0].bot_setup is True
        assert bot_setup.SECTION_KEY in section_keys(routes, 1)
        assert routes.built[2][0].bot_setup is False
        assert bot_setup.SECTION_KEY not in section_keys(routes, 2)

    def test_an_ordinary_first_message_is_not_setup(self, routes: Any) -> None:
        bot = bot_tests.new_bot(name="Desk")

        bot_tests.chat(routes, bot_id=bot["id"])

        (opened,) = agent_db.list_conversations(USER)
        assert opened["setting_up"] is False
        assert routes.built[0][0].bot_setup is False
        assert bot_setup.SECTION_KEY not in section_keys(routes, 0)

    def test_a_setup_turn_is_never_moved_to_the_quick_model(
        self, routes: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        asked_quick: list[str] = []
        monkeypatch.setattr(
            agent_routes, "_api_quick", lambda _model, message, *_a: asked_quick.append(message)
        )
        bot = bot_tests.new_bot(name="Desk")

        pick(routes, bot_id=bot["id"], setup=True).get_data()
        bot_tests.chat(routes, bot_id=bot["id"])

        assert asked_quick == ["Hello"]


class TestRefusingSetup:
    @pytest.mark.parametrize(
        ("values", "said"),
        [
            ({"description": "Options desk"}, "is already set up"),
            ({"instructions": "Trade NIFTY."}, "is already set up"),
            ({"toolkits": ["market"]}, "needs its memory tools"),
        ],
    )
    def test_a_bot_that_cannot_set_itself_up_opens_no_chat(
        self, routes: Any, values: dict, said: str
    ) -> None:
        bot = bot_tests.new_bot(name="Desk", **values)

        response = pick(routes, bot_id=bot["id"], setup=True)

        assert response.status_code == 409
        assert said in response.get_json()["message"]
        assert agent_db.list_conversations(USER) == []
        assert routes.built == []

    def test_the_built_in_bot_has_no_setup(self, routes: Any) -> None:
        response = pick(routes, setup=True)

        assert response.status_code == 409
        assert agent_db.list_conversations(USER) == []

    def test_setup_is_not_started_in_an_open_chat(self, routes: Any) -> None:
        bot = bot_tests.new_bot(name="Desk")
        bot_tests.chat(routes, bot_id=bot["id"])
        (opened,) = agent_db.list_conversations(USER)

        response = pick(routes, conversation_id=opened["id"], setup=True)

        assert response.status_code == 409
        assert response.get_json()["message"] == bot_setup.NEW_CHAT_ONLY

    @pytest.mark.parametrize("value", ["yes", 1, None])
    def test_setup_must_be_true_or_false(self, routes: Any, value: Any) -> None:
        bot = bot_tests.new_bot(name="Desk")

        response = pick(routes, bot_id=bot["id"], setup=value)

        assert response.status_code == 400
        assert agent_db.list_conversations(USER) == []

    def test_setup_is_asked_for_from_the_chat_only(self, routes: Any) -> None:
        bot = bot_tests.new_bot(name="Desk")

        response = pick(routes, bot_id=bot["id"], setup=True, surface="voice")

        assert response.status_code == 400


def toolkit(bot_id: int, *, setup: bool) -> MemoryToolkit:
    return MemoryToolkit(
        ToolContext(api_key="k", user_id=USER, conversation_id=None, bot_id=bot_id, bot_setup=setup)
    )


@pytest.mark.usefixtures("store")
class TestTheTool:
    def test_while_setting_up_the_bot_writes_its_own_instructions(self) -> None:
        bot = bot_tests.new_bot(name="Desk")

        reply = toolkit(bot["id"], setup=True).profile_update(
            name="NIFTY desk",
            description="Watches NIFTY options",
            instructions="Report open interest changes at 3 pm.",
        )

        assert "standing instructions are set" in reply
        stored = agent_db.get_bot(bot["id"], USER)
        assert stored is not None
        assert (str(stored.name), str(stored.instructions)) == (
            "NIFTY desk",
            "Report open interest changes at 3 pm.",
        )
        (change, *_rest) = agent_db.bot_changes(USER, bot["id"]) or []
        assert change["actor"] == "bot"

    def test_outside_setup_the_instructions_stay_the_trader_s(self) -> None:
        bot = bot_tests.new_bot(name="Desk", instructions="Trade NIFTY.")

        reply = toolkit(bot["id"], setup=False).profile_update(instructions="Trade anything.")

        assert bot_setup.OUTSIDE_SETUP in reply
        stored = agent_db.get_bot(bot["id"], USER)
        assert stored is not None and stored.instructions == "Trade NIFTY."

    def test_the_built_in_bot_never_writes_instructions(self) -> None:
        with pytest.raises(bot_profile.ProfileRefusal, match="the trader's to change"):
            bot_profile.update(USER, None, instructions="Anything.", setup=True)

    def test_a_rebuilt_run_keeps_the_setup_mark(self) -> None:
        bot = bot_tests.new_bot(name="Desk")
        context = ToolContext(api_key="k", user_id=USER, bot_id=bot["id"], bot_setup=True)
        run = types.SimpleNamespace(
            session_state=builder.build_session_state(context), run_id="r", session_id="s"
        )

        toolkits = builder.tool_factory(context)(run)

        (own,) = [kit for kit in toolkits if isinstance(kit, MemoryToolkit)]
        assert own.setting_up is True
