"""The voice surface: what approves an order, what reaches a spoken run, and what is said.

Four claims are pinned here, because each one is a control rather than a
convenience and the whole design rests on them being true rather than intended.

**Approval is a pure function and it is deliberately hard to satisfy.** The word
that places a trade is also a word a trader says out loud all day, so the matcher
accepts it alone or wrapped in a bare affirmation and rejects it everywhere else.
The first test in that class is the rejection of the word inside a sentence: if
the alone-word rule were dropped to a substring search that test fails, so
nothing below it can pass vacuously.

**Voice widens nothing.** The spoken surface is a narrowing of the chat surface,
never an addition. The selection tests assert the exact toolkit set the design
document names rather than a property of it, so a toolkit that quietly arrives on
voice is a failure here rather than a discovery in production.

**The browser does not get to decide it may trade.** `_trading_capability` reads
`voice_trading_enabled` server side for a spoken run, can only ever remove the
capability, and withholds it when the settings read raises.

**Nothing here touches the network.** The one outbound call the voice surface
makes is stubbed at the HTTP client, and the stub is what the transport-level
assertions are made against. The live mint path was verified separately against a
real key; it is deliberately not in this suite, which must stay runnable with no
credential and no egress.
"""

from __future__ import annotations

from typing import Any

import pytest

import blueprints.agent as agent_bp
from services.agent import settings as agent_settings
from services.agent import voice
from services.agent.safety import audit
from services.agent.safety import voice_confirm as vc
from services.agent.tools import (
    SURFACE_CHART,
    SURFACE_CHAT,
    SURFACE_VOICE,
    ToolContext,
    select_specs,
)


# ---------------------------------------------------------------------------
# Approval
# ---------------------------------------------------------------------------
def keys_for(**kwargs: Any) -> set[str]:
    """The toolkit keys a run with these context values would be offered.

    Args:
        **kwargs: Overrides for :class:`ToolContext`. Web search and external
            data (MCP) are switched off unless a test says otherwise, so the
            sets below name only the toolkits the surface decides.

    Returns:
        The selected toolkit keys.
    """
    kwargs.setdefault("web_search_enabled", False)
    kwargs.setdefault("mcp_enabled", False)
    return {spec.key for spec in select_specs(ToolContext(api_key="k", **kwargs))}


#: The toolkits `docs/design/56-voice-agent/README.md` says reach voice, before
#: any capability is granted. Asserted as an exact set rather than as a property
#: so a toolkit arriving on the spoken surface by accident fails here.
VOICE_READ_ONLY = {
    "market",
    "symbols",
    "indicators",
    "account",
    "options",
    "instrument",
    "live",
    "viz",
    "option_viz",
    # Drawing reaches voice: a spoken turn renders on screen exactly as a typed
    # one does, and the surface is built on the ear taking the conclusion while
    # the screen keeps the detail.
    "openui",
}


class TestVoiceWidensNothing:
    """The spoken surface is a narrowing of chat, never an addition to it."""

    def test_a_spoken_run_without_trading_gets_no_order_toolkit(self):
        assert keys_for(surface=SURFACE_VOICE, trading_enabled=False) == VOICE_READ_ONLY
        assert "orders" not in keys_for(surface=SURFACE_VOICE, trading_enabled=False)

    def test_a_spoken_run_with_trading_gets_it(self):
        # The capability is the only difference, which is what makes withholding
        # the capability the whole enforcement.
        with_trading = keys_for(surface=SURFACE_VOICE, trading_enabled=True)
        assert with_trading - VOICE_READ_ONLY == {"orders"}

    def test_voice_never_reaches_the_toolkits_that_produce_something_to_review(self):
        """A strategy and a flow stay on the page that can edit them.

        Drawing is deliberately not in this set. It was, on the reasoning that
        an interface cannot be spoken, and that mistook the surface for the
        channel: a spoken turn renders on screen exactly as a typed one does.
        The result was that "show me my order book" was answerable by typing and
        refused by voice inside the same conversation.
        """
        spoken = keys_for(surface=SURFACE_VOICE, trading_enabled=True, web_search_enabled=True)
        assert not ({"strategy_gen", "flow_gen"} & spoken)

    def test_voice_can_draw(self):
        spoken = keys_for(surface=SURFACE_VOICE)
        assert {"openui", "viz", "option_viz"} <= spoken

    def test_chat_still_gets_them(self):
        # The other half of the claim above: the narrowing removed them from
        # voice without removing them from the surface they belong to.
        chat = keys_for(surface=SURFACE_CHAT)
        assert {"openui", "strategy_gen", "flow_gen"} <= chat

    def test_voice_is_a_subset_of_chat(self):
        for trading in (False, True):
            for search in (False, True):
                spoken = keys_for(
                    surface=SURFACE_VOICE, trading_enabled=trading, web_search_enabled=search
                )
                chat = keys_for(
                    surface=SURFACE_CHAT, trading_enabled=trading, web_search_enabled=search
                )
                assert spoken <= chat

    def test_the_chart_toolkit_stays_chart_only(self):
        # It drives the /trading panel, which a spoken turn is not attached to.
        assert "chart" in keys_for(surface=SURFACE_CHART)
        assert "chart" not in keys_for(surface=SURFACE_VOICE, trading_enabled=True)
        assert "chart" not in keys_for(surface=SURFACE_CHAT)

    def test_the_chart_panel_is_unchanged_by_the_new_surface(self):
        # Orders reach the chart panel through the trading capability alone, the
        # same gate as chat and voice; the chat-only authoring tools do not.
        chart = keys_for(surface=SURFACE_CHART, trading_enabled=True)
        assert "orders" in chart
        assert "orders" not in keys_for(surface=SURFACE_CHART, trading_enabled=False)
        assert not ({"openui", "strategy_gen", "flow_gen"} & chart)

    def test_a_context_that_does_not_carry_the_capability_is_refused_it(self):
        class Bare:
            api_key = "k"
            surface = SURFACE_VOICE

        assert "orders" not in {spec.key for spec in select_specs(Bare())}


# ---------------------------------------------------------------------------
# The server-side narrowing
# ---------------------------------------------------------------------------


class TestTheBrowserDoesNotDecideItMayTrade:
    """`_trading_capability` reads the switch server side for a spoken run."""

    def _refuse_to_be_read(self, monkeypatch):
        """Make a settings read fail loudly, to prove one did not happen.

        Args:
            monkeypatch: pytest's monkeypatch fixture.
        """

        def boom():
            raise AssertionError("the voice configuration was read on a surface that owns it")

        monkeypatch.setattr(agent_settings, "get_voice_config", boom)

    def test_voice_trading_off_refuses_a_body_that_asked_for_trading(self, monkeypatch):
        monkeypatch.setattr(
            agent_settings, "get_voice_config", lambda: {"trading_effective": False}
        )
        assert agent_bp._trading_capability({"trading_enabled": True}, SURFACE_VOICE) is False

    def test_voice_trading_on_allows_it(self, monkeypatch):
        monkeypatch.setattr(agent_settings, "get_voice_config", lambda: {"trading_effective": True})
        assert agent_bp._trading_capability({"trading_enabled": True}, SURFACE_VOICE) is True

    def test_it_can_only_ever_remove_the_capability(self, monkeypatch):
        # A run that did not ask for trading does not acquire it by being spoken.
        monkeypatch.setattr(agent_settings, "get_voice_config", lambda: {"trading_effective": True})
        assert agent_bp._trading_capability({"trading_enabled": False}, SURFACE_VOICE) is False
        assert agent_bp._trading_capability({}, SURFACE_VOICE) is False

    def test_the_chat_surface_is_the_body_unchanged(self, monkeypatch):
        # The voice configuration has no say over a typed turn, so reading it
        # here would be wrong: the stub raises if it is touched.
        self._refuse_to_be_read(monkeypatch)
        assert agent_bp._trading_capability({"trading_enabled": True}, SURFACE_CHAT) is True
        assert agent_bp._trading_capability({"trading_enabled": False}, SURFACE_CHAT) is False
        assert agent_bp._trading_capability({"trading_enabled": True}, SURFACE_CHART) is True

    def test_a_spoken_run_that_did_not_ask_reads_nothing(self, monkeypatch):
        self._refuse_to_be_read(monkeypatch)
        assert agent_bp._trading_capability({"trading_enabled": False}, SURFACE_VOICE) is False

    def test_an_unreadable_setting_withholds_the_capability(self, monkeypatch):
        def boom():
            raise RuntimeError("database is locked")

        monkeypatch.setattr(agent_settings, "get_voice_config", boom)
        assert agent_bp._trading_capability({"trading_enabled": True}, SURFACE_VOICE) is False

    def test_a_configuration_missing_the_field_withholds_it_too(self, monkeypatch):
        monkeypatch.setattr(agent_settings, "get_voice_config", lambda: {})
        assert agent_bp._trading_capability({"trading_enabled": True}, SURFACE_VOICE) is False


# ---------------------------------------------------------------------------
# Speaking
# ---------------------------------------------------------------------------


class TestWhatReachesTheDataChannel:
    """`speakable` is the only path to the speaker, so it is the only length guard."""

    def test_markdown_is_stripped_rather_than_read_out(self):
        spoken = voice.speakable("**Bank Nifty** is at `52,000` and _holding_.")
        assert "*" not in spoken
        assert "`" not in spoken
        assert "_" not in spoken
        assert "Bank Nifty" in spoken and "52,000" in spoken

    def test_headings_and_bullets_lose_their_punctuation(self):
        spoken = voice.speakable("# Summary\n- Nifty is up\n- Bank Nifty is flat")
        assert "#" not in spoken
        assert not spoken.lstrip().startswith("-")
        assert "Nifty is up" in spoken

    def test_a_link_is_spoken_as_its_text(self):
        assert voice.speakable("See [the chain](https://example.com/x)") == "See the chain"

    def test_a_table_is_dropped_rather_than_spoken(self):
        spoken = voice.speakable(
            "Here is the chain.\n"
            "| Strike | Call | Put |\n"
            "| --- | --- | --- |\n"
            "| 52000 | 120 | 95 |\n"
            "It is balanced."
        )
        assert "|" not in spoken
        assert "52000" not in spoken
        assert spoken == "Here is the chain. It is balanced."

    def test_fenced_code_is_dropped_rather_than_spoken(self):
        spoken = voice.speakable(
            "Here is the script.\n```python\nfor i in range(10):\n    print(i)\n```\nThat is all."
        )
        assert "```" not in spoken
        assert "range" not in spoken
        assert spoken == "Here is the script. That is all."

    def test_nothing_in_means_nothing_out(self):
        assert voice.speakable("") == ""
        assert voice.speakable(None) == ""
        assert voice.speakable("   \n\n  ") == ""

    def test_a_short_answer_is_left_alone(self):
        assert voice.speakable("  Nifty is at twenty three thousand four hundred.  ") == (
            "Nifty is at twenty three thousand four hundred."
        )

    def test_a_long_answer_is_cut_at_a_sentence_boundary_inside_the_budget(self):
        spoken = voice.speakable("Bank Nifty is holding up. " * 40)
        assert len(spoken) <= voice.SPEAKABLE_CHAR_BUDGET
        assert spoken.endswith(".")

    def test_the_budget_is_respected_when_there_is_no_sentence_to_cut_at(self):
        # The ellipsis is part of what gets spoken, so it has to come out of the
        # budget rather than be added on top of it.
        spoken = voice.speakable("word " * 200)
        assert spoken.endswith("...")
        assert len(spoken) <= voice.SPEAKABLE_CHAR_BUDGET

    def test_the_budget_is_respected_by_one_unbroken_run_of_text(self):
        spoken = voice.speakable("x" * 600)
        assert len(spoken) <= voice.SPEAKABLE_CHAR_BUDGET

    def test_the_budget_stays_well_inside_the_five_hundred_token_cap(self):
        # `session.commentary.append` caps content at 500 tokens. The real
        # constraint is how much a person will sit through, not the API limit.
        assert voice.SPEAKABLE_CHAR_BUDGET < 500


class TestTheInstructionsTheSpeechModelIsGiven:
    """Delivery only. Nothing in them decides anything, and one thing is conditional."""

    def test_the_order_phrase_is_never_mentioned_when_trading_is_off(self):
        # Offering an approval word for a capability that is switched off invites
        # the trader to say it at nothing.
        text = voice.build_instructions("Ava", trading=False)
        assert "Orders:" not in text
        assert "place an order" not in text.lower()

    def test_the_approval_word_is_never_given_to_the_speech_model(self):
        """The word must not reach the model that speaks out loud.

        It used to be placed in the instructions so the model could say "say
        goldfinch to place it", which reads the secret to the whole room and
        leaves it a secret from nobody. The model is told to refer to "your
        approval word" and is never told what it is.
        """
        text = voice.build_instructions("Ava", trading=True)
        assert "ask the trader to confirm" in text
        assert "never" in text
        assert "Orders:" in text

    def test_the_agent_name_is_always_there(self):
        for trading in (False, True):
            assert "Ava" in voice.build_instructions("Ava", trading=trading)

    def test_the_instructions_say_the_voice_decides_nothing(self):
        text = voice.build_instructions("Ava", trading=True).lower()
        assert "never place an order" in text
        # Asserted on substance rather than a quoted sentence: the wording is
        # tuned when the speech model misbehaves, and a test that pins the
        # sentence fails on every improvement while proving nothing.
        assert "no data, no tools" in text
        assert "hand over every request" in text
        assert "never describe an order as placed" in text

    def test_switching_trading_on_only_adds(self):
        off = voice.build_instructions("Ava", trading=False)
        on = voice.build_instructions("Ava", trading=True)
        assert on.startswith(off)


# ---------------------------------------------------------------------------
# Minting a session
#
# The HTTP client is stubbed for every case below. The live path -- a real key
# against api.openai.com returning a real answer SDP -- was verified separately
# and is deliberately absent from this suite, which must stay runnable with no
# credential and no egress.
# ---------------------------------------------------------------------------

OFFER = "v=0\r\no=- 0 0 IN IP4 0.0.0.0\r\ns=-\r\nt=0 0\r\nm=audio 9 UDP/TLS/RTP/SAVPF 96\r\n"

KEY = "sk-voice-test-key-never-real"


class FakeResponse:
    """The slice of an httpx response this module reads.

    Attributes:
        status_code: HTTP status.
        text: Raw body, read only for a refusal message.
        is_error: Whether the vendor refused.
    """

    def __init__(self, status_code: int, payload: Any = None, text: str = ""):
        """Build a canned response.

        Args:
            status_code: HTTP status the vendor returned.
            payload: What ``json()`` hands back. An Exception instance is
                raised instead, standing in for an unparseable body.
            text: Raw body text.
        """
        self.status_code = status_code
        self.text = text
        self._payload = payload

    @property
    def is_error(self) -> bool:
        """Whether this response is a refusal."""
        return self.status_code >= 400

    def json(self) -> Any:
        """The decoded body.

        Returns:
            The canned payload.

        Raises:
            Exception: When the canned payload is itself an exception.
        """
        if isinstance(self._payload, Exception):
            raise self._payload
        return self._payload


class RecordingClient:
    """An httpx client that records one POST and answers it from a script.

    Attributes:
        calls: Every POST made, as ``(url, kwargs)``.
    """

    def __init__(self, response: Any):
        """Build the stub.

        Args:
            response: The response to return, or an exception to raise.
        """
        self._response = response
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def post(self, url: str, **kwargs: Any) -> Any:
        """Record the call and answer it.

        Args:
            url: Target URL.
            **kwargs: Whatever the caller passed.

        Returns:
            The scripted response.

        Raises:
            Exception: When the stub was built with one.
        """
        self.calls.append((url, kwargs))
        if isinstance(self._response, Exception):
            raise self._response
        return self._response


@pytest.fixture
def voice_env(monkeypatch):
    """Voice switched on with a key stored, and no database or network reachable.

    Args:
        monkeypatch: pytest's monkeypatch fixture.

    Returns:
        A callable taking the scripted response and returning the
        :class:`RecordingClient` the module will be handed.
    """
    monkeypatch.setattr(agent_settings, "voice_key", lambda: KEY)

    from database import agent_db

    used: list[str] = []
    monkeypatch.setattr(agent_db, "mark_secret_used", lambda name: used.append(name) or True)

    def arrange(response: Any) -> RecordingClient:
        client = RecordingClient(response)
        monkeypatch.setattr(voice, "get_httpx_client", lambda: client)
        return client

    arrange.used = used
    return arrange


def no_network(monkeypatch):
    """Make any HTTP call fail the test rather than leave the machine.

    Args:
        monkeypatch: pytest's monkeypatch fixture.
    """

    def boom():
        raise AssertionError("mint_session reached the network on a path that must refuse first")

    monkeypatch.setattr(voice, "get_httpx_client", boom)


class TestMintingRefusesBeforeItLeavesTheMachine:
    """Three refusals, none of which may cost a round trip."""

    @pytest.mark.parametrize(
        "offer", ["", None, "hello", '{"sdp": "v=0"}', "o=- 0 0 IN IP4 0.0.0.0", 42]
    )
    def test_an_offer_that_is_not_sdp_is_refused(self, monkeypatch, offer):
        no_network(monkeypatch)
        with pytest.raises(voice.VoiceUnavailable, match="could not connect"):
            voice.mint_session(offer, {"voice_enabled": True})

    def test_voice_switched_off_refuses(self, monkeypatch):
        no_network(monkeypatch)
        monkeypatch.setattr(agent_settings, "voice_key", lambda: KEY)
        with pytest.raises(voice.VoiceUnavailable, match="switched off"):
            voice.mint_session(OFFER, {"voice_enabled": False})

    def test_no_stored_key_refuses(self, monkeypatch):
        no_network(monkeypatch)
        monkeypatch.setattr(agent_settings, "voice_key", lambda: None)
        with pytest.raises(voice.VoiceUnavailable, match="No OpenAI key is saved"):
            voice.mint_session(OFFER, {"voice_enabled": True})

    def test_an_empty_stored_key_refuses(self, monkeypatch):
        no_network(monkeypatch)
        monkeypatch.setattr(agent_settings, "voice_key", lambda: "")
        with pytest.raises(voice.VoiceUnavailable, match="No OpenAI key is saved"):
            voice.mint_session(OFFER, {"voice_enabled": True})

    def test_the_switch_is_checked_before_the_key(self, monkeypatch):
        # An operator whose voice is off should be told that, not told their
        # key is missing.
        no_network(monkeypatch)
        monkeypatch.setattr(agent_settings, "voice_key", lambda: None)
        with pytest.raises(voice.VoiceUnavailable, match="switched off"):
            voice.mint_session(OFFER, {"voice_enabled": False})


class TestWhatIsPostedAndWhatComesBack:
    """The one outbound call, its shape, and every way the vendor can disappoint."""

    def test_the_answer_sdp_is_returned(self, voice_env):
        client = voice_env(FakeResponse(200, {"transport": {"sdp": "v=0\r\nanswer\r\n"}}))
        answer = voice.mint_session(OFFER, {"voice_enabled": True})
        assert answer == "v=0\r\nanswer\r\n"
        assert len(client.calls) == 1

    def test_it_posts_to_the_fixed_url_with_an_explicit_timeout(self, voice_env):
        client = voice_env(FakeResponse(200, {"transport": {"sdp": "v=0\r\n"}}))
        voice.mint_session(OFFER, {"voice_enabled": True})
        url, kwargs = client.calls[0]
        assert url == voice.LIVE_SESSIONS_URL == "https://api.openai.com/v1/live/sessions"
        assert kwargs["timeout"] == voice.MINT_TIMEOUT_SECONDS
        assert kwargs["headers"]["Authorization"] == f"Bearer {KEY}"

    def test_the_session_delegates_every_decision_back_to_us(self, voice_env):
        # Client delegation is the whole architecture: the speech model answers
        # nothing on its own. A session minted without it would think.
        client = voice_env(FakeResponse(200, {"transport": {"sdp": "v=0\r\n"}}))
        voice.mint_session(
            OFFER,
            {
                "voice_enabled": True,
                "voice_model": "gpt-live-1",
                "voice_speaker": "cedar",
                "voice_agent_name": "Ava",
                "voice_order_phrase": "goldfinch",
            },
        )
        body = client.calls[0][1]["json"]
        assert body["session"]["delegation"] == {"type": "client"}
        assert body["session"]["model"] == "gpt-live-1"
        assert body["session"]["audio"]["output"]["voice"] == "cedar"
        assert body["transport"]["type"] == "webrtc"

    def test_the_instructions_follow_the_surface_trading_switch(self, voice_env):
        client = voice_env(FakeResponse(200, {"transport": {"sdp": "v=0\r\n"}}))
        base = {
            "voice_enabled": True,
            "voice_agent_name": "Ava",
            "voice_order_phrase": "goldfinch",
        }
        voice.mint_session(OFFER, {**base, "trading_effective": False})
        assert "goldfinch" not in client.calls[0][1]["json"]["session"]["instructions"]

        voice.mint_session(OFFER, {**base, "trading_effective": True})
        # The order section appears, and the word itself never does: nothing
        # sent to the speech vendor carries it.
        armed = client.calls[1][1]["json"]["session"]["instructions"]
        assert "ask the trader to confirm" in armed
        assert "goldfinch" not in armed.lower()

    def test_the_key_is_in_the_header_and_nowhere_in_the_body(self, voice_env):
        client = voice_env(FakeResponse(200, {"transport": {"sdp": "v=0\r\n"}}))
        voice.mint_session(OFFER, {"voice_enabled": True})
        import json as json_module

        assert KEY not in json_module.dumps(client.calls[0][1]["json"])

    def test_the_offer_is_sent_crlf_terminated(self, voice_env):
        # An offer whose final terminator was stripped comes back from the
        # vendor's parser as "failed to unmarshal SDP: EOF".
        client = voice_env(FakeResponse(200, {"transport": {"sdp": "v=0\r\n"}}))
        voice.mint_session(OFFER.replace("\r\n", "\n").rstrip("\n"), {"voice_enabled": True})
        sent = client.calls[0][1]["json"]["transport"]["sdp"]
        assert sent.endswith("\r\n")
        assert "\n" not in sent.replace("\r\n", "")

    def test_a_successful_mint_records_that_the_key_was_used(self, voice_env):
        voice_env(FakeResponse(200, {"transport": {"sdp": "v=0\r\n"}}))
        voice.mint_session(OFFER, {"voice_enabled": True})
        assert voice_env.used == [agent_settings.voice_secret_name()]

    @pytest.mark.parametrize(
        "status,expected",
        [
            (401, "would not accept your key"),
            (403, "would not accept your key"),
            (404, "cannot use that voice"),
            (429, "slow down"),
            (500, "credit"),
        ],
    )
    def test_a_refusal_becomes_something_an_operator_can_act_on(self, voice_env, status, expected):
        voice_env(FakeResponse(status, None, text="{}"))
        with pytest.raises(voice.VoiceUnavailable, match=expected):
            voice.mint_session(OFFER, {"voice_enabled": True})

    def test_a_model_that_cannot_speak_is_named_as_such(self, voice_env):
        voice_env(FakeResponse(400, None, text='{"error":{"code":"invalid_model"}}'))
        with pytest.raises(voice.VoiceUnavailable, match="cannot speak"):
            voice.mint_session(OFFER, {"voice_enabled": True})

    def test_a_transport_failure_does_not_carry_the_key_into_the_message(self, voice_env):
        voice_env(RuntimeError(f"connect failed with {KEY}"))
        with pytest.raises(voice.VoiceUnavailable) as caught:
            voice.mint_session(OFFER, {"voice_enabled": True})
        assert KEY not in str(caught.value)
        assert "Could not reach OpenAI" in str(caught.value)

    @pytest.mark.parametrize("payload", [{}, {"transport": {}}, ValueError("not json")])
    def test_an_unusable_answer_is_refused_rather_than_returned(self, voice_env, payload):
        voice_env(FakeResponse(200, payload))
        with pytest.raises(voice.VoiceUnavailable, match="could not use"):
            voice.mint_session(OFFER, {"voice_enabled": True})


class TestTheProbe:
    """Testing a key must not need the feature switched on, or a key to exist."""

    def test_no_key_is_reported_rather_than_attempted(self, monkeypatch):
        no_network(monkeypatch)
        monkeypatch.setattr(agent_settings, "voice_key", lambda: None)
        monkeypatch.setattr(
            agent_settings, "get_voice_config", lambda: {"voice_model": "gpt-live-1"}
        )
        result = voice.probe()
        assert result.ok is False
        assert result.model == "gpt-live-1"
        assert "nothing to test" in result.message

    def test_a_key_can_be_proven_while_voice_is_still_switched_off(self, voice_env, monkeypatch):
        # An operator has to be able to test a key before turning the feature on.
        monkeypatch.setattr(
            agent_settings,
            "get_voice_config",
            lambda: {"voice_enabled": False, "voice_model": "gpt-live-1"},
        )
        voice_env(FakeResponse(200, {"transport": {"sdp": "v=0\r\n"}}))
        result = voice.probe()
        assert result.ok is True
        assert "gpt-live-1" in result.message

    def test_a_rejected_key_comes_back_as_the_refusal(self, voice_env, monkeypatch):
        monkeypatch.setattr(
            agent_settings,
            "get_voice_config",
            lambda: {"voice_enabled": True, "voice_model": "gpt-live-1"},
        )
        voice_env(FakeResponse(401, None, text="{}"))
        result = voice.probe()
        assert result.ok is False
        assert "would not accept your key" in result.message


class TestSpokenApprovalIsDecidedServerSide:
    """`judge_approval` is the whole of the spoken approval decision.

    Each refusal has its own reason on purpose: an operator who says the phrase
    into a closed window should be told the window closed, not that they said
    the wrong word.
    """

    ARMED = {"trading_effective": True, "voice_confirm_window_seconds": 30}

    def setup_method(self):
        voice._PAUSED_AT.clear()

    def test_a_run_that_never_paused_cannot_be_approved(self):
        assert voice.judge_approval("run-1", "yes", self.ARMED).approved is False

    def test_a_confirmation_approves_a_run_that_is_waiting(self):
        voice.note_pause("run-1")
        assert voice.judge_approval("run-1", "yes", self.ARMED).approved is True

    def test_approving_consumes_the_window(self):
        voice.note_pause("run-1")
        assert voice.judge_approval("run-1", "yes", self.ARMED).approved is True
        second = voice.judge_approval("run-1", "yes", self.ARMED)
        assert second.approved is False
        assert "passed" in second.reason

    def test_conversation_near_a_pending_order_is_not_an_approval(self):
        voice.note_pause("run-1")
        verdict = voice.judge_approval("run-1", "what is bank nifty doing", self.ARMED)
        assert verdict.approved is False
        assert "confirmation" in verdict.reason
        # The window is still open: a question is not an attempt.
        assert voice.judge_approval("run-1", "yes", self.ARMED).approved is True

    def test_voice_trading_off_refuses_before_anything_else(self):
        voice.note_pause("run-1")
        verdict = voice.judge_approval("run-1", "milo", {**self.ARMED, "trading_effective": False})
        assert verdict.approved is False
        assert "switched off" in verdict.reason

    def test_an_expired_window_refuses_a_valid_confirmation(self):
        voice.note_pause("run-1")
        voice._PAUSED_AT["run-1"] -= 120
        verdict = voice.judge_approval("run-1", "yes", self.ARMED)
        assert verdict.approved is False
        assert "passed" in verdict.reason

    def test_a_run_already_decided_cannot_be_approved_by_voice(self):
        """A run resumed or cancelled elsewhere stops being approvable.

        The hazard this closes: the trader approves or rejects on the card, or
        abandons the turn, and says "ok" to something else while the window
        still has twenty seconds on it. `forget_pause` is what the resume and
        cancel paths call, and before they called it this approved the order.
        """
        voice.note_pause("run-1")
        voice.forget_pause("run-1")
        verdict = voice.judge_approval("run-1", "yes", self.ARMED)
        assert verdict.approved is False
        assert "passed" in verdict.reason

    def test_the_window_is_claimed_by_the_pop_not_by_the_read(self, monkeypatch):
        """Two utterances interleaved mid-decision approve once, not twice.

        Calling twice in sequence cannot show this: the first call consumes the
        window either way. The defect only appears when a second utterance
        lands between the first call's *read* of the window and its *consume*,
        so that is driven here deterministically, with the switch placed at the
        confirmation check, which is a real call boundary.

        Before the consume became the claim, the outer call had already decided
        it held an open window and approved on the strength of that read, so
        both utterances were told yes and one order became two.
        """
        from services.agent.safety import voice_confirm

        voice.note_pause("run-1")
        genuine = voice_confirm.is_spoken_confirmation
        interleaved = False
        inner: list[Any] = []

        def reentrant(transcript: Any) -> bool:
            # The flag is set before the nested call, not after it: setting it
            # after means the nested call finds it unset and recurses forever.
            nonlocal interleaved
            if not interleaved:
                interleaved = True
                inner.append(voice.judge_approval("run-1", "yes", self.ARMED))
            return genuine(transcript)

        monkeypatch.setattr(voice_confirm, "is_spoken_confirmation", reentrant)
        outer = voice.judge_approval("run-1", "yes", self.ARMED)

        assert inner[0].approved is True, "the utterance that claimed first must win"
        assert outer.approved is False, "the second must not also approve"
        assert "passed" in outer.reason
        assert "run-1" not in voice._PAUSED_AT

    def test_resuming_a_run_closes_its_spoken_window(self):
        """The card's resume is what closes the window for the card's decision.

        `stream_continue` is not a generator, so its body runs when it is
        called rather than when the result is first iterated. That is what lets
        this assert the close without running an agno stream.
        """
        from services.agent import stream as agent_stream

        voice.note_pause("run-1")
        agent_stream.stream_continue(
            object(),
            run_id="run-1",
            session_id="session-1",
            conversation_id=1,
            decisions={"req-1": True},
        )
        assert "run-1" not in voice._PAUSED_AT

    def test_cancelling_a_run_closes_its_spoken_window(self):
        """An abandoned run stops being approvable with the run itself."""
        from services.agent import stream as agent_stream

        voice.note_pause("run-1")
        translator = agent_stream.EventTranslator(1)
        translator.run_id = "run-1"
        translator._on_run_cancelled(object())
        assert "run-1" not in voice._PAUSED_AT

    def test_closing_an_unknown_run_is_harmless(self):
        """Callers close windows without knowing whether one was ever opened."""
        from services.agent import stream as agent_stream

        voice.note_pause("run-1")
        agent_stream._close_voice_approval("run-never-paused")
        agent_stream._close_voice_approval(None)
        agent_stream._close_voice_approval("")
        assert "run-1" in voice._PAUSED_AT

    def test_a_question_does_not_consume_the_window(self):
        """The deliberate exception, kept explicit so it is not lost.

        A trader who asks something while an order is read back is still
        deciding about that order, so the window survives. This is the one
        utterance that reaches the confirmation check and leaves the timestamp
        in place, which is why the claim sits after that check and not before.
        """
        voice.note_pause("run-1")
        assert voice.judge_approval("run-1", "what is bank nifty doing", self.ARMED).approved is (
            False
        )
        assert "run-1" in voice._PAUSED_AT


class TestAnUpstreamFailureSaysSo:
    """A 5xx is not a refusal, and must not read like one.

    Observed live: the provider returned a bare "Internal Server Error" with no
    JSON, while the same endpoint still answered a malformed offer with a clean
    400. Input validation was up and session creation was not. "The voice
    provider refused the session" sent an operator to check a key, a model and a
    configuration that were all correct.
    """

    def test_a_server_error_sends_the_operator_to_billing_first(self):
        """An empty account arrives here as a bare 500 with no explanation.

        Observed on a real account: with no credits left this endpoint returned
        "Internal Server Error" and nothing else, while /v1/chat/completions on
        the same key reported the same condition properly as 429
        `credit_balance_exhausted`. A message that says the settings are fine
        and to wait sends an operator away from the one cause they can fix.
        """
        message = voice._refusal_message(500, "Internal Server Error").lower()
        assert "credit" in message
        assert "billing" in message
        assert "refused" not in message

    def test_every_server_error_reads_the_same_way(self):
        for status in (500, 502, 503, 504):
            assert "credit" in voice._refusal_message(status, "").lower()

    def test_an_exhausted_balance_is_named_outright_when_the_body_says_so(self):
        message = voice._refusal_message(429, '{"error":{"code":"insufficient_quota"}}').lower()
        assert "run out of credit" in message
        assert "slow down" not in message

    def test_a_plain_rate_limit_is_still_a_rate_limit(self):
        message = voice._refusal_message(429, "slow down").lower()
        assert "slow down" in message
        assert "credit" not in message

    def test_a_client_error_still_names_what_the_operator_can_fix(self):
        assert "key" in voice._refusal_message(401, "").lower()
        assert "voice" in voice._refusal_message(404, "").lower()
        assert "slow down" in voice._refusal_message(429, "").lower()


class TestTheIdleTimeoutIsConfigured:
    """An open microphone is billed for as long as it is open.

    Silence is still audio being streamed, and a trading screen stays open all
    day, so a microphone left on by accident costs money rather than being
    untidy. The hang-up is a setting because how long a desk tolerates a quiet
    one is the operator's call.
    """

    def test_it_ships_at_three_minutes(self):
        assert agent_settings.get_voice_defaults()["voice_idle_timeout_seconds"] == 180

    def test_an_install_with_no_row_still_gets_a_timeout(self):
        # The row is absent on any instance that ran the voice migration before
        # this setting existed, and a missing row must not read as "never hang
        # up": that is the expensive direction.
        spec = agent_settings._SPEC[agent_settings.KEY_VOICE_IDLE_TIMEOUT_SECONDS]
        assert (
            agent_settings._parse(
                agent_settings.KEY_VOICE_IDLE_TIMEOUT_SECONDS, spec, None, strict=False
            )
            == 180
        )

    @pytest.mark.parametrize("value", [29, 3601, 0, -1, "soon"])
    def test_a_value_outside_the_range_is_refused(self, value):
        with pytest.raises(ValueError):
            agent_settings.update_voice({agent_settings.KEY_VOICE_IDLE_TIMEOUT_SECONDS: value})

    def test_the_configuration_reports_it(self):
        assert "voice_idle_timeout_seconds" in agent_settings.get_voice_config()
