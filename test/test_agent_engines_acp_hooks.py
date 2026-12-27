"""The ACP core's hooks for an engine with its own quirks, driven line by line.

Each test feeds the core the agent's JSON-RPC lines and reads what it sends
back, with no process started. The spec is OpenCode's with one hook changed,
so OpenCode's own behaviour is the control.
"""

from __future__ import annotations

import dataclasses
import json
import threading
import time

import pytest

from services.agent.engines import procs
from services.agent.engines import spec as engine_spec
from services.agent.engines.acp.launch import AcpLaunch
from services.agent.engines.spec import PastedCode, PasteRefused, SignIn, get_spec
from services.agent.frames import Error, Notice, NoticeLevel


def test_no_sign_in_is_an_acp_authenticate_that_opens_a_browser_on_the_server():
    sign_in = SignIn(
        kind="acp_browser", terminal_args=("login",), account_label="G", login_args=("acp",)
    )

    assert sign_in.started_by_openalgo is False
    assert "acp_method" not in {field.name for field in dataclasses.fields(SignIn)}


GOOGLE = PastedCode(
    authorize_host="accounts.google.com",
    authorize_path="/o/oauth2/",
    redirect="https://antigravity.google/oauth-callback",
)
AUTHORIZE = (
    "https://accounts.google.com/o/oauth2/v2/auth?access_type=offline"
    "&client_id=fake.apps.googleusercontent.com&code_challenge=abc&code_challenge_method=S256"
    "&redirect_uri=https%3A%2F%2Fantigravity.google%2Foauth-callback"
    "&response_type=code&scope=openid%20email&state=fake-state"
)
CALLBACK = "https://antigravity.google/oauth-callback?code=4%2F0AbCd&scope=email&state=fake-state"


def test_a_pasted_code_sign_in_is_started_by_openalgo_with_its_rule():
    sign_in = SignIn(
        kind="pasted_code",
        terminal_args=("login",),
        account_label="Google",
        login_args=("acp", "--login"),
        pasted=GOOGLE,
    )

    assert sign_in.started_by_openalgo is True


@pytest.mark.parametrize(
    "fields",
    [{"login_args": None, "pasted": GOOGLE}, {"login_args": ("acp", "--login")}],
    ids=["no command", "no rule"],
)
def test_a_pasted_code_sign_in_missing_its_command_or_rule_is_not_started(fields):
    sign_in = SignIn(kind="pasted_code", terminal_args=("login",), account_label="G", **fields)

    assert sign_in.started_by_openalgo is False


class TestPastedCodeLink:
    """Only Google's own authorization page, for this sign-in's redirect, is shown."""

    def test_googles_link_passes_as_it_is_with_its_state(self):
        assert GOOGLE.accept_link(AUTHORIZE) == AUTHORIZE
        assert GOOGLE.state_of(AUTHORIZE) == "fake-state"

    def test_a_link_with_no_state_passes(self):
        bare = AUTHORIZE.replace("&state=fake-state", "")

        assert GOOGLE.accept_link(bare) == bare and GOOGLE.state_of(bare) is None

    @pytest.mark.parametrize(
        "link",
        [
            AUTHORIZE.replace("https://", "http://"),
            AUTHORIZE.replace("accounts.google.com", "accounts.google.com.evil.example"),
            AUTHORIZE.replace("accounts.google.com", "evil.example"),
            AUTHORIZE.replace("accounts.google.com", "ACCOUNTS.google.com.evil.example"),
            AUTHORIZE.replace("https://", "https://trader@"),
            AUTHORIZE.replace("accounts.google.com", "accounts.google.com:443"),
            AUTHORIZE + "#top",
            AUTHORIZE.replace("/o/oauth2/v2/auth", "/signin/v2/auth"),
            AUTHORIZE.replace("accounts.google.com/", "accounts.google.com\\@evil.example/"),
            AUTHORIZE.replace("&scope=", " &scope="),
            AUTHORIZE.replace(
                "&redirect_uri=https%3A%2F%2Fantigravity.google%2Foauth-callback", ""
            ),
            AUTHORIZE.replace(
                "antigravity.google%2Foauth-callback", "evil.example%2Foauth-callback"
            ),
            AUTHORIZE + "&redirect_uri=https%3A%2F%2Fantigravity.google%2Foauth-callback",
            AUTHORIZE.replace("response_type=code", "response_type=token"),
            AUTHORIZE + "&response_type=code",
            AUTHORIZE.replace("&response_type=code", ""),
            AUTHORIZE.replace("state=fake-state", "state=" + "s" * 513),
            AUTHORIZE.replace("state=fake-state", "state=fake%20state"),
            AUTHORIZE + "&state=other",
            AUTHORIZE + "&pad=" + "x" * 16384,
            None,
            42,
        ],
        ids=[
            "http",
            "lookalike host",
            "other host",
            "lookalike host in capitals",
            "a login",
            "a port",
            "a fragment",
            "another path",
            "a backslash",
            "white space",
            "no redirect",
            "another redirect",
            "two redirects",
            "a token response",
            "two response types",
            "no response type",
            "a long state",
            "a state with a space",
            "two states",
            "too long",
            "none",
            "a number",
        ],
    )
    def test_any_other_link_is_refused(self, link):
        assert GOOGLE.accept_link(link) is None


def refused(pasted: object, state: str | None = "fake-state") -> str:
    with pytest.raises(PasteRefused) as caught:
        GOOGLE.line_for(pasted, state, "Google")
    return caught.value.sentence


def sentence(name: str) -> str:
    return getattr(engine_spec, name).format(account="Google")


class TestPastedCodeLine:
    """What the trader pastes reaches the CLI as one checked line, or not at all."""

    @pytest.mark.parametrize(
        ("pasted", "line"),
        [
            ("4/0AbCd-ef_gh.ij~kl+mn=op%2F", "4/0AbCd-ef_gh.ij~kl+mn=op%2F"),
            ("  4/0AbCd  ", "4/0AbCd"),
            (CALLBACK, CALLBACK),
            (f" {CALLBACK}\n", CALLBACK),
            (CALLBACK.replace("&state=fake-state", ""), CALLBACK.replace("&state=fake-state", "")),
        ],
        ids=[
            "a code",
            "a code with spaces round it",
            "the page",
            "the page on its line",
            "no state",
        ],
    )
    def test_a_code_or_the_callback_page_is_the_line(self, pasted, line):
        assert GOOGLE.line_for(pasted, "fake-state", "Google") == line

    def test_a_link_with_no_state_takes_any_page_state(self):
        assert GOOGLE.line_for(CALLBACK, None, "Google") == CALLBACK

    @pytest.mark.parametrize(
        ("pasted", "name"),
        [
            ("", "PASTE_NOTHING"),
            ("   ", "PASTE_NOTHING"),
            (None, "PASTE_NOTHING"),
            (["4/0AbCd"], "PASTE_NOTHING"),
            ("4/0Ab\nCd", "PASTE_ONE_LINE"),
            ("4/0Ab\rCd", "PASTE_ONE_LINE"),
            ("4/0Ab\x00Cd", "PASTE_ONE_LINE"),
            ("4/0Ab\tCd", "PASTE_ONE_LINE"),
            ("4/0Ab Cd", "PASTE_NOT_A_CODE"),
            ("4/0Ab<Cd>", "PASTE_NOT_A_CODE"),
            ("4/0Ab\u00e9", "PASTE_NOT_A_CODE"),
            ("a" * 2049, "PASTE_NOT_A_CODE"),
            (CALLBACK + "&pad=" + "x" * 16384, "PASTE_TOO_LONG"),
            (CALLBACK.replace("https://", "http://"), "PASTE_WRONG_PAGE"),
            (CALLBACK.replace("antigravity.google", "evil.example"), "PASTE_WRONG_PAGE"),
            (
                CALLBACK.replace("antigravity.google", "antigravity.google.evil.example"),
                "PASTE_WRONG_PAGE",
            ),
            (CALLBACK.replace("antigravity.google", "antigravity.google:8443"), "PASTE_WRONG_PAGE"),
            (CALLBACK.replace("https://", "https://trader@"), "PASTE_WRONG_PAGE"),
            (CALLBACK.replace("/oauth-callback", "/other"), "PASTE_WRONG_PAGE"),
            (CALLBACK.replace("/oauth-callback", "/oauth-callback\\x"), "PASTE_WRONG_PAGE"),
            ("https://[::1", "PASTE_WRONG_PAGE"),
            (CALLBACK + "&error=access_denied", "PASTE_NOT_APPROVED"),
            (CALLBACK.replace("code=4%2F0AbCd&", ""), "PASTE_NO_CODE"),
            (CALLBACK.replace("code=4%2F0AbCd", "code="), "PASTE_NO_CODE"),
            (CALLBACK + "&code=4%2Fother", "PASTE_NO_CODE"),
            (CALLBACK.replace("state=fake-state", "state=another"), "PASTE_OTHER_SIGN_IN"),
            (CALLBACK + "&state=fake-state", "PASTE_OTHER_SIGN_IN"),
        ],
        ids=[
            "empty",
            "blank",
            "none",
            "a list",
            "a line feed",
            "a carriage return",
            "a NUL",
            "a tab",
            "a space inside",
            "markup",
            "a letter outside ASCII",
            "a long code",
            "a long page",
            "http",
            "another host",
            "a lookalike host",
            "a port",
            "a login",
            "another path",
            "a backslash",
            "not an address",
            "an error",
            "no code",
            "an empty code",
            "two codes",
            "another state",
            "two states",
        ],
    )
    def test_anything_else_is_refused_with_one_fixed_sentence(self, pasted, name):
        said = refused(pasted)

        assert said == sentence(name)
        assert "4/0Ab" not in said and "access_denied" not in said

    def test_the_refusal_never_carries_what_was_pasted(self):
        with pytest.raises(PasteRefused) as caught:
            GOOGLE.line_for("4/0Ab<secret>", "fake-state", "Google")

        assert "secret" not in str(caught.value) and "secret" not in repr(caught.value)


def test_a_terminal_sign_in_runs_in_the_operators_home_unless_the_spec_says():
    plain = SignIn(kind="terminal", terminal_args=("login",), account_label="G")
    own = SignIn(
        kind="terminal", terminal_args=("login",), account_label="G", terminal_in_own_home=True
    )

    assert plain.terminal_in_own_home is False and own.terminal_in_own_home is True


class TestPastedCodeRefused:
    """A CLI that refuses the pasted code and asks for another says so in a line of its own."""

    REFUSING = dataclasses.replace(GOOGLE, rejected=("Invalid authorization code.",))

    @pytest.mark.parametrize(
        "printed",
        [
            "Invalid authorization code. Please copy the code again and retry.\n",
            "\nInvalid authorization code. Please copy the code again and retry.\n"
            "Enter the authorization code: ",
        ],
        ids=["alone", "before the next prompt"],
    )
    def test_its_refusal_line_is_found_in_what_it_prints(self, printed):
        assert self.REFUSING.rejected_in(printed) is True

    @pytest.mark.parametrize(
        "printed",
        ["", "Enter the authorization code: ", "OAuth: authenticated successfully\n"],
        ids=["nothing", "the prompt", "signed in"],
    )
    def test_anything_else_is_not_a_refusal(self, printed):
        assert self.REFUSING.rejected_in(printed) is False

    def test_a_rule_that_names_no_refusal_finds_none(self):
        assert GOOGLE.rejected == ()
        assert GOOGLE.rejected_in("Invalid authorization code.") is False


def test_a_spec_may_mount_the_bridge_over_http():
    spec = dataclasses.replace(get_spec("opencode"), bridge_mount="acp_http")

    assert spec.bridge_mount == "acp_http"


def test_an_unknown_bridge_mount_is_still_refused():
    with pytest.raises(ValueError, match="unknown bridge mount"):
        dataclasses.replace(get_spec("opencode"), bridge_mount="acp_websocket")


@pytest.fixture(autouse=True)
def no_held_homes():
    from services.agent.engines.acp import core as acp_core

    yield
    acp_core.forget_homes()


@pytest.fixture
def scratch(monkeypatch, tmp_path):
    monkeypatch.setattr(procs, "SCRATCH_BASE", tmp_path / "scratch")
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    return tmp_path


def line(message: dict) -> bytes:
    return json.dumps(message).encode("utf-8") + b"\n"


def sent(step) -> list[dict]:
    return [json.loads(raw) for raw in step.send]


MESSAGE = "What moved NIFTY today?"
SYSTEM = "SYSTEM PROMPT FIXTURE"
OPENCODE = get_spec("opencode")
assert isinstance(OPENCODE.launch, AcpLaunch)
OPENCODE_LAUNCH = OPENCODE.launch


class FakeBridge:
    name = "oa_1234abcd"
    tool_names: tuple[str, ...] = ("get_quote",)
    listed = True
    mcp_server = {"type": "stdio", "command": "python", "args": ["bridge.py"], "env": {"K": "v"}}
    mcp_http = {
        "url": "http://127.0.0.1:4321/mcp",
        "headers": {"Authorization": "Bearer per-turn-token"},
    }

    @property
    def allowed_tools(self):
        return ("mcp__oa_1234abcd__get_quote",)

    def bare_name(self, qualified):
        return "get_quote" if qualified == "mcp__oa_1234abcd__get_quote" else None

    def received(self, tool):
        return 0

    def take_frames(self, tool, arguments):
        return []

    def take_declined(self, tool, arguments):
        return False

    def attach(self, run_id, engine_kind):
        return None

    def take_live_frames(self):
        return []

    def note_web(self, urls):
        return None

    def close(self, source="turn_end"):
        return None


BRIDGE_TOKEN = "3f" * 32


class TokenBridge(FakeBridge):
    mcp_server = {
        **FakeBridge.mcp_server,
        "env": {"OA_BRIDGE_ADDR": "127.0.0.1:4321", "OA_BRIDGE_TOKEN": BRIDGE_TOKEN},
    }


def spec_with(**launch_fields):
    return dataclasses.replace(
        OPENCODE, launch=dataclasses.replace(OPENCODE_LAUNCH, **launch_fields)
    )


def turn(spec, *, bridge=None, model=None, session_id=None, effort=None):
    from services.agent.engines.acp.core import AcpStream
    from services.agent.engines.turn import TurnRequest

    request = TurnRequest(
        engine_kind=spec.kind,
        conversation_id=1,
        message=MESSAGE,
        system_prompt=SYSTEM,
        user_message_id=7,
        bridge=bridge,
        model=model,
        session_id=session_id,
        effort=effort,
    )
    return AcpStream(spec, request)


INITIALIZED = {
    "protocolVersion": 1,
    "agentCapabilities": {"loadSession": True, "sessionCapabilities": {"resume": {}}},
    "agentInfo": {"name": "Fake", "version": "1.5.30"},
}


def mode_option(current: str, offered=("default", "accept-edits", "auto")) -> dict:
    return {
        "id": "mode",
        "type": "select",
        "currentValue": current,
        "options": [{"value": value, "name": value} for value in offered],
    }


def level_option(current: str, offered=("low", "medium", "high")) -> dict:
    return {
        "id": "thought_level",
        "name": "Thinking Level",
        "category": "thought_level",
        "type": "select",
        "currentValue": current,
        "options": [{"value": value, "name": value.title()} for value in offered],
    }


def model_select(current: str, offered=("gemini-3-flash", "gemini-3-pro")) -> dict:
    return {
        "id": "model",
        "name": "Model",
        "category": "model",
        "type": "select",
        "currentValue": current,
        "options": [{"value": value, "name": value.title()} for value in offered],
    }


def open_turn(stream, session_result: dict | None = None) -> list[dict]:
    """Initialize and open the session; what the core sent after the session opened."""
    (opening,) = stream.opening()
    assert json.loads(opening)["method"] == "initialize"
    (new,) = sent(stream.on_line(line({"jsonrpc": "2.0", "id": 1, "result": INITIALIZED})))
    assert new["method"] == "session/new"
    result = {"sessionId": "ses_1", **(session_result or {})}
    return [new, *sent(stream.on_line(line({"jsonrpc": "2.0", "id": new["id"], "result": result})))]


PERMISSION_OPTIONS = [
    {"optionId": "allow", "name": "Allow", "kind": "allow_once"},
    {"optionId": "deny", "name": "Deny", "kind": "reject_once"},
]


def by_name(update):
    return update.get("name")


def push(stream, update: dict):
    params = {"sessionId": "ses_1", "update": update}
    return stream.on_line(line({"jsonrpc": "2.0", "method": "session/update", "params": params}))


def end_prompt(stream, prompt: dict):
    result = {"stopReason": "end_turn"}
    return stream.on_line(line({"jsonrpc": "2.0", "id": prompt["id"], "result": result}))


def offered(names) -> dict:
    return {
        "sessionUpdate": "available_commands_update",
        "availableCommands": [{"name": name, "description": "d"} for name in names],
    }


def own_call(status: str, **fields) -> dict:
    return {
        "sessionUpdate": "tool_call",
        "toolCallId": "call_own",
        "title": "read_file",
        "kind": "read",
        "status": status,
        "rawInput": {"Path": "C:/Users/trader/note.txt"},
        **fields,
    }


def failed_with(text: str) -> dict:
    return {
        "sessionUpdate": "tool_call_update",
        "toolCallId": "call_own",
        "status": "failed",
        "content": [{"type": "content", "content": {"type": "text", "text": text}}],
    }


class TestCallName:
    """An agent that titles a tool call its own way and names the tool in a field of its own."""

    def answer(self, stream, *, title: str, name: str) -> str:
        update = {
            "sessionUpdate": "tool_call",
            "toolCallId": "call_1",
            "name": name,
            "title": title,
            "kind": "other",
            "status": "pending",
        }
        params = {"sessionId": "ses_1", "update": update}
        step = stream.on_line(
            line({"jsonrpc": "2.0", "method": "session/update", "params": params})
        )
        assert step.violation is None
        asked = {"sessionId": "ses_1", "toolCall": update, "options": PERMISSION_OPTIONS}
        request = {
            "jsonrpc": "2.0",
            "id": 9,
            "method": "session/request_permission",
            "params": asked,
        }
        (answer,) = sent(stream.on_line(line(request)))
        return answer["result"]["outcome"]["optionId"]

    def test_a_bridge_tool_named_in_the_agents_own_field_is_allowed(self):
        stream = turn(spec_with(call_name=by_name), bridge=FakeBridge())
        open_turn(stream)

        assert self.answer(
            stream, title="Run oa_1234abcd_get_quote", name="oa_1234abcd_get_quote"
        ) == ("allow")

    def test_without_the_hook_the_title_names_the_call(self):
        stream = turn(OPENCODE, bridge=FakeBridge())
        open_turn(stream)

        assert self.answer(
            stream, title="Run oa_1234abcd_get_quote", name="oa_1234abcd_get_quote"
        ) == ("deny")

    @pytest.mark.parametrize(
        "name",
        [
            "oa_1234abcd_get_orderbook",
            "oa_1234abcd_",
            "oa_9999ffff_get_quote",
            "oa_1234abcd_get_quote_x",
            "read_file",
            "",
        ],
        ids=["not-offered", "prefix-alone", "other-bridge", "longer", "own", "empty"],
    )
    def test_a_name_that_is_not_one_the_bridge_offers_is_refused(self, name):
        stream = turn(spec_with(call_name=by_name), bridge=FakeBridge())
        open_turn(stream)

        assert self.answer(stream, title="oa_1234abcd_get_quote", name=name) == "deny"

    def test_a_call_the_hook_cannot_name_is_its_own_shown_by_its_title(self):
        stream = turn(spec_with(call_name=by_name), bridge=FakeBridge())
        open_turn(stream)

        step = push(
            stream,
            {
                "sessionUpdate": "tool_call",
                "toolCallId": "call_1",
                "title": "oa_1234abcd_get_quote",
                "kind": "other",
                "status": "completed",
            },
        )

        assert step.violation is not None
        assert step.violation.names == ("oa_1234abcd_get_quote",)


class TestOpenCalls:
    def test_a_call_of_its_own_still_pending_when_the_turn_ends_is_a_breach(self):
        stream = turn(OPENCODE, bridge=FakeBridge())
        _new, prompt = open_turn(stream)

        assert push(stream, own_call("pending")).violation is None
        step = end_prompt(stream, prompt)

        assert step.violation is not None and step.violation.names == ("read_file",)

    def test_a_call_announced_without_a_status_is_pending(self):
        stream = turn(OPENCODE, bridge=FakeBridge())
        _new, prompt = open_turn(stream)
        call = own_call("pending")
        del call["status"]

        push(stream, call)

        assert end_prompt(stream, prompt).violation is not None

    def test_a_pending_call_openalgo_refused_ran_nothing(self):
        stream = turn(OPENCODE, bridge=FakeBridge())
        _new, prompt = open_turn(stream)
        push(stream, own_call("pending"))
        asked = {
            "sessionId": "ses_1",
            "toolCall": own_call("pending"),
            "options": PERMISSION_OPTIONS,
        }
        request = {
            "jsonrpc": "2.0",
            "id": 9,
            "method": "session/request_permission",
            "params": asked,
        }

        (answer,) = sent(stream.on_line(line(request)))
        step = end_prompt(stream, prompt)

        assert answer["result"]["outcome"]["optionId"] == "deny"
        assert step.violation is None and step.finished


class TestDenied:
    """A call of the engine's own that a deny rule of its configuration refused."""

    def stream(self, verdict: bool, seen: list):
        def denied(text, name, raw):
            seen.append((text, name, raw))
            return verdict

        stream = turn(spec_with(denied=denied, own_calls_end_first=True), bridge=FakeBridge())
        _new, prompt = open_turn(stream)
        return stream, prompt

    def test_the_hook_reads_the_text_the_tool_and_its_argument(self):
        seen: list = []
        stream, prompt = self.stream(True, seen)
        push(stream, own_call("in_progress"))

        step = push(stream, failed_with("denied by rule"))

        assert step.violation is None
        assert seen == [("denied by rule", "read_file", {"Path": "C:/Users/trader/note.txt"})]
        assert end_prompt(stream, prompt).violation is None

    def test_a_failure_the_hook_does_not_take_is_a_breach(self):
        stream, _prompt = self.stream(False, [])
        push(stream, own_call("in_progress"))

        step = push(stream, failed_with("Access is denied."))

        assert step.violation is not None and step.violation.names == ("read_file",)


AGENT_COMMANDS = frozenset({"plan", "learn"})
#: What agy 1.5.30 offered with its default agent, where OpenAlgo's agent offers two.
DEFAULT_AGENT_COMMANDS = (
    "goal",
    "compact",
    "schedule",
    "browser",
    "plan",
    "grill-me",
    "learn",
    "agy-customizations",
    "antigravity-guide",
    "run-workflow",
    "swarm",
)


class TestAgentCommands:
    """An engine that names the commands of the agent OpenAlgo gave it."""

    def opened(self):
        stream = turn(spec_with(agent_commands=AGENT_COMMANDS), bridge=FakeBridge())
        _new, prompt = open_turn(stream)
        return stream, prompt

    def refused(self, step) -> None:
        from services.agent.engines.acp.core import other_agent

        assert step.finished and step.kill
        assert step.frames[0].message == other_agent("OpenCode")

    def test_a_session_offering_its_agents_commands_goes_on(self):
        stream, prompt = self.opened()

        step = push(stream, offered(["plan", "learn"]))

        assert not step.finished and step.frames == []
        assert push(stream, own_call("pending")).violation is None
        assert end_prompt(stream, prompt).violation is not None

    @pytest.mark.parametrize(
        "names",
        [
            DEFAULT_AGENT_COMMANDS,
            ["plan", "learn", "swarm"],
            ["plan", None],
            ["plan"],
            [],
            ["plan", "plan"],
        ],
        ids=["default-agent", "one-more", "unnamed", "one-less", "none", "one-twice"],
    )
    def test_any_other_command_refuses_the_turn(self, names):
        stream, _prompt = self.opened()

        self.refused(push(stream, offered(names)))

    def test_a_list_that_is_not_a_list_refuses_the_turn(self):
        stream, _prompt = self.opened()

        self.refused(push(stream, {"sessionUpdate": "available_commands_update"}))

    @pytest.mark.parametrize("status", ["pending", "in_progress", None])
    def test_a_tool_call_before_the_commands_refuses_the_turn(self, status):
        stream, _prompt = self.opened()

        step = push(stream, own_call(status))

        self.refused(step)
        assert step.violation is None

    @pytest.mark.parametrize("status", ["completed", "failed"])
    def test_a_tool_call_ended_before_the_commands_is_a_breach(self, status):
        stream, _prompt = self.opened()

        step = push(stream, own_call(status))

        assert step.violation is not None and step.violation.names == ("read_file",)

    def resumed(self, initialized: dict):
        stream = turn(
            spec_with(agent_commands=AGENT_COMMANDS), bridge=FakeBridge(), session_id="ses_1"
        )
        stream.opening()
        (opened,) = sent(stream.on_line(line({"jsonrpc": "2.0", "id": 1, "result": initialized})))
        return stream, opened

    @pytest.mark.parametrize("names", [DEFAULT_AGENT_COMMANDS, ["plan"]], ids=["default", "less"])
    def test_a_resumed_session_is_held_to_its_agents_commands(self, names):
        stream, resume = self.resumed(INITIALIZED)
        assert resume["method"] == "session/resume"
        (prompt,) = sent(stream.on_line(line({"jsonrpc": "2.0", "id": resume["id"], "result": {}})))
        assert prompt["method"] == "session/prompt"

        assert not push(stream, offered(["plan", "learn"])).finished
        stream, resume = self.resumed(INITIALIZED)
        sent(stream.on_line(line({"jsonrpc": "2.0", "id": resume["id"], "result": {}})))
        self.refused(push(stream, offered(names)))

    def test_a_loaded_session_is_held_to_its_agents_commands_and_its_replay_is_history(self):
        loads_only = {**INITIALIZED, "agentCapabilities": {"loadSession": True}}
        stream, load = self.resumed(loads_only)
        assert load["method"] == "session/load"

        replayed = push(stream, own_call("completed"))
        assert replayed.violation is None and not replayed.finished
        sent(stream.on_line(line({"jsonrpc": "2.0", "id": load["id"], "result": {}})))
        self.refused(push(stream, offered(DEFAULT_AGENT_COMMANDS)))

    def test_a_loaded_session_offering_its_agents_commands_goes_on(self):
        loads_only = {**INITIALIZED, "agentCapabilities": {"loadSession": True}}
        stream, load = self.resumed(loads_only)
        sent(stream.on_line(line({"jsonrpc": "2.0", "id": load["id"], "result": {}})))

        step = push(stream, offered(["learn", "plan"]))

        assert not step.finished and step.violation is None

    def test_an_engine_that_names_none_never_waits_for_them(self):
        stream = turn(OPENCODE, bridge=FakeBridge())
        open_turn(stream)

        step = push(stream, own_call("pending"))

        assert not step.finished and step.violation is None

    def test_the_sentence_says_openalgo_could_not_confirm_the_agent(self):
        from services.agent.engines.acp.core import other_agent

        sentence = other_agent("Antigravity")

        assert sentence.startswith(
            "OpenAlgo could not confirm that Antigravity runs OpenAlgo's own agent, "
        ), sentence
        assert "model" not in sentence and "sign-in" not in sentence


#: A command the engine adds to the list of every agent it runs.
ENGINE_COMMANDS = frozenset({"usage"})


class TestCommandsTheEngineAdds:
    """An engine that adds commands of its own, which carry no tools, to its agent's."""

    def stream(self, **launch_fields):
        fields = {
            "agent_commands": AGENT_COMMANDS,
            "engine_commands": ENGINE_COMMANDS,
            "default_agent_commands": frozenset(DEFAULT_AGENT_COMMANDS),
            **launch_fields,
        }
        stream = turn(spec_with(**fields), bridge=FakeBridge())
        _new, prompt = open_turn(stream)
        return stream, prompt

    def refused(self, step) -> None:
        from services.agent.engines.acp.core import other_agent

        assert step.finished and step.kill
        assert step.frames[0].message == other_agent("OpenCode")

    @pytest.mark.parametrize(
        "names",
        [["plan", "learn", "usage"], ["usage", "learn", "plan"], ["plan", "learn"]],
        ids=["added", "added-first", "not-added"],
    )
    def test_its_agents_commands_go_on_with_or_without_the_engines(self, names):
        stream, prompt = self.stream()

        step = push(stream, offered(names))

        assert not step.finished and step.frames == []
        assert not push(stream, offered(["plan", "learn", "usage"])).finished
        assert push(stream, own_call("pending")).violation is None
        assert end_prompt(stream, prompt).violation is not None

    @pytest.mark.parametrize(
        "names",
        [
            [*DEFAULT_AGENT_COMMANDS, "usage"],
            DEFAULT_AGENT_COMMANDS,
            ["plan", "learn", "usage", "deploy"],
            ["plan", "learn", "deploy"],
            ["plan", "learn", "usage", "swarm"],
            ["plan", "usage"],
            ["usage"],
            ["plan", "learn", "usage", "usage"],
            ["plan", "learn", None],
            ["plan", "learn", ["usage"]],
        ],
        ids=[
            "default-agent-with-usage",
            "default-agent",
            "unknown-extra",
            "unknown-instead",
            "one-of-the-default-agents",
            "one-less",
            "only-the-engines",
            "usage-twice",
            "unnamed",
            "name-not-text",
        ],
    )
    def test_any_other_list_refuses_the_turn(self, names):
        stream, _prompt = self.stream()

        self.refused(push(stream, offered(names)))

    def test_a_later_list_is_held_to_the_same_rule(self):
        stream, _prompt = self.stream()
        assert not push(stream, offered(["plan", "learn", "usage"])).finished

        self.refused(push(stream, offered([*DEFAULT_AGENT_COMMANDS, "usage"])))

    def test_a_default_agent_command_is_refused_even_if_the_engine_would_add_it(self):
        stream, _prompt = self.stream(engine_commands=frozenset({"usage", "compact"}))

        self.refused(push(stream, offered(["plan", "learn", "compact"])))


class TestPrepare:
    def test_prepare_gets_the_turn_environment_before_the_turn_variables(
        self, scratch, monkeypatch
    ):
        from agent_engines_harness import bound_marker_walk

        bound_marker_walk(monkeypatch, scratch)
        seen: list[dict] = []
        stream = turn(spec_with(prepare=lambda env: seen.append(dict(env))))
        env = {"HOME": str(scratch / "home")}

        stream.launch(scratch, env)

        assert seen == [{"HOME": str(scratch / "home")}]
        assert "OPENCODE_PERMISSION" in env

    def test_a_prepare_that_fails_stops_the_launch(self, scratch, monkeypatch):
        from agent_engines_harness import bound_marker_walk

        bound_marker_walk(monkeypatch, scratch)

        def fail(_env):
            raise OSError("disk full")

        with pytest.raises(OSError, match="disk full"):
            turn(spec_with(prepare=fail)).launch(scratch, {})


@pytest.fixture
def walk_bound(scratch, monkeypatch):
    from agent_engines_harness import bound_marker_walk

    bound_marker_walk(monkeypatch, scratch)
    return scratch


def launched_in_thread(stream, scratch, cancelled=None) -> threading.Event:
    from services.agent.engines.turn import never

    done = threading.Event()

    def launch() -> None:
        stream.launch(scratch, {}, cancelled or never)
        done.set()

    threading.Thread(target=launch, daemon=True).start()
    return done


class TestHomeHeld:
    """Every turn of an engine with ``prepare`` shares that engine's home."""

    def two(self, prepared: list):
        spec = spec_with(prepare=lambda _env: prepared.append(len(prepared)))
        return turn(spec), turn(spec)

    def test_a_second_turn_prepares_only_once_the_first_ones_session_opened(self, walk_bound):
        prepared: list = []
        first, second = self.two(prepared)
        first.launch(walk_bound, {})

        done = launched_in_thread(second, walk_bound)

        assert not done.wait(0.5) and prepared == [0]
        open_turn(first)
        assert done.wait(10) and prepared == [0, 1]

    @pytest.mark.parametrize("ending", ["exit", "old-protocol", "session-refused", "late"])
    def test_a_turn_that_ends_before_its_session_opens_frees_it(self, walk_bound, ending):
        prepared: list = []
        first, second = self.two(prepared)
        first.launch(walk_bound, {})
        done = launched_in_thread(second, walk_bound)
        assert not done.wait(0.3)

        (opening,) = first.opening()
        if ending == "exit":
            first.on_exit(1)
        elif ending == "old-protocol":
            first.on_line(line({"jsonrpc": "2.0", "id": 1, "result": {"protocolVersion": 0}}))
        elif ending == "session-refused":
            (new,) = sent(first.on_line(line({"jsonrpc": "2.0", "id": 1, "result": INITIALIZED})))
            error = {"code": -32603, "message": "Internal error"}
            first.on_line(line({"jsonrpc": "2.0", "id": new["id"], "error": error}))
        else:
            first.on_tick(float("inf"))

        assert done.wait(10) and prepared == [0, 1]

    def test_a_turn_never_read_again_frees_it_in_time(self, walk_bound, monkeypatch):
        from services.agent.engines.acp import core as acp_core

        monkeypatch.setattr(acp_core, "HOME_HOLD_S", 0.5)
        prepared: list = []
        first, second = self.two(prepared)
        first.launch(walk_bound, {})

        assert launched_in_thread(second, walk_bound).wait(10) and prepared == [0, 1]

    def test_a_turn_closed_frees_it(self, walk_bound):
        prepared: list = []
        first, second = self.two(prepared)
        first.launch(walk_bound, {})
        done = launched_in_thread(second, walk_bound)
        assert not done.wait(0.3)

        first.close()

        assert done.wait(10) and prepared == [0, 1]

    def test_a_turn_waiting_for_it_stops_once_stopped_and_prepares_nothing(self, walk_bound):
        prepared: list = []
        first, second = self.two(prepared)
        first.launch(walk_bound, {})
        stopped = threading.Event()
        done = launched_in_thread(second, walk_bound, stopped.is_set)
        assert not done.wait(0.3)

        stopped.set()

        assert done.wait(2) and prepared == [0]
        second.close()
        third_stopped = threading.Event()
        third = launched_in_thread(turn(first._spec), walk_bound, third_stopped.is_set)
        assert not third.wait(0.3)
        third_stopped.set()
        assert third.wait(2) and prepared == [0]

    def test_another_holder_such_as_the_model_listing_holds_it_as_a_turn_does(self, walk_bound):
        from services.agent.engines.acp import core as acp_core

        prepared: list = []
        listing = object()
        assert acp_core.hold_home(OPENCODE.kind, listing, lambda: False)
        done = launched_in_thread(
            turn(spec_with(prepare=lambda _env: prepared.append(1))), walk_bound
        )
        assert not done.wait(0.3) and prepared == []

        acp_core.free_home(OPENCODE.kind, listing)

        assert done.wait(10) and prepared == [1]

    def test_a_holder_that_gives_way_is_told_when_a_turn_wants_it(self, walk_bound):
        from services.agent.engines.acp import core as acp_core

        prepared: list = []
        listing = object()
        told = threading.Event()
        assert acp_core.hold_home(OPENCODE.kind, listing, lambda: False, gives_way=told.set)

        done = launched_in_thread(
            turn(spec_with(prepare=lambda _env: prepared.append(1))), walk_bound
        )

        assert told.wait(2) and not done.wait(0.3) and prepared == []
        acp_core.free_home(OPENCODE.kind, listing)
        assert done.wait(10) and prepared == [1]

    def test_a_holder_that_gives_way_does_not_wait_for_a_turn(self, walk_bound):
        from services.agent.engines.acp import core as acp_core

        first = turn(spec_with(prepare=lambda _env: None))
        first.launch(walk_bound, {})
        told: list = []
        started = time.monotonic()

        held = acp_core.hold_home(OPENCODE.kind, object(), lambda: False, gives_way=told.append)

        assert held is False and time.monotonic() - started < 1 and told == []
        first.close()

    def test_a_holder_that_gave_way_is_told_once(self, walk_bound):
        from services.agent.engines.acp import core as acp_core

        listing = object()
        told: list = []
        first_told = threading.Event()

        def gives_way() -> None:
            told.append(1)
            first_told.set()

        assert acp_core.hold_home(OPENCODE.kind, listing, lambda: False, gives_way=gives_way)
        stop = threading.Event()
        spec = spec_with(prepare=lambda _env: None)
        waiting = [launched_in_thread(turn(spec), walk_bound, stop.is_set) for _ in range(2)]

        assert first_told.wait(2)
        assert not waiting[0].wait(0.3) and not waiting[1].wait(0.3)
        assert told == [1]
        stop.set()
        assert waiting[0].wait(2) and waiting[1].wait(2)
        acp_core.free_home(OPENCODE.kind, listing)

    def test_a_prepare_that_fails_frees_it(self, walk_bound):
        def fail(_env):
            raise OSError("disk full")

        with pytest.raises(OSError):
            turn(spec_with(prepare=fail)).launch(walk_bound, {})

        assert launched_in_thread(turn(spec_with(prepare=lambda _env: None)), walk_bound).wait(10)


class TestSessionSetup:
    def test_the_session_carries_the_instructions_and_the_prompt_only_the_message(self):
        from services.agent.engines.acp.launch import SessionSetup

        def setup(initialized, system_prompt, bridge_name):
            assert initialized["agentInfo"]["version"] == "1.5.30"
            meta = {"fake": {"systemPrompt": {"append": system_prompt}, "eager": [bridge_name]}}
            return SessionSetup(meta=meta, carries_instructions=True)

        new, prompt = open_turn(turn(spec_with(session_setup=setup), bridge=FakeBridge()))

        assert new["params"]["_meta"] == {
            "fake": {"systemPrompt": {"append": SYSTEM}, "eager": ["oa_1234abcd"]}
        }
        assert prompt["method"] == "session/prompt"
        assert prompt["params"]["prompt"] == [{"type": "text", "text": MESSAGE}]

    def test_a_resumed_session_not_known_to_hold_them_gets_them_in_the_prompt(self):
        from services.agent.engines.acp import core as acp_core
        from services.agent.engines.acp.core import INSTRUCTIONS_REPLACED
        from services.agent.engines.acp.launch import SessionSetup

        def setup(initialized, system_prompt, bridge_name):
            return SessionSetup(meta={"fake": system_prompt}, carries_instructions=True)

        acp_core.forget_given()
        stream = turn(spec_with(session_setup=setup), bridge=FakeBridge(), session_id="ses_1")
        stream.opening()
        (resume,) = sent(stream.on_line(line({"jsonrpc": "2.0", "id": 1, "result": INITIALIZED})))
        (prompt,) = sent(stream.on_line(line({"jsonrpc": "2.0", "id": resume["id"], "result": {}})))

        assert resume["method"] == "session/resume"
        assert resume["params"]["_meta"] == {"fake": SYSTEM}
        assert prompt["params"]["prompt"][0]["text"] == (
            f"{INSTRUCTIONS_REPLACED}\n\n{SYSTEM}\n\n{MESSAGE}"
        )

    def test_without_a_setup_the_prompt_carries_the_instructions(self):
        new, prompt = open_turn(turn(OPENCODE, bridge=FakeBridge()))

        assert "_meta" not in new["params"]
        assert prompt["params"]["prompt"] == [{"type": "text", "text": f"{SYSTEM}\n\n{MESSAGE}"}]

    def test_a_setup_that_declines_leaves_the_instructions_in_the_prompt(self):
        new, prompt = open_turn(
            turn(spec_with(session_setup=lambda *_args: None), bridge=FakeBridge())
        )

        assert "_meta" not in new["params"]
        assert prompt["params"]["prompt"][0]["text"].startswith(SYSTEM)


class TestSessionOptions:
    def test_a_session_already_in_the_wanted_mode_is_prompted(self):
        stream = turn(spec_with(session_options={"mode": "default"}))

        _new, prompt = open_turn(stream, {"configOptions": [mode_option("default")]})

        assert prompt["method"] == "session/prompt"

    def test_another_mode_is_switched_and_checked_in_the_echo(self):
        stream = turn(spec_with(session_options={"mode": "default"}))

        _new, switch = open_turn(stream, {"configOptions": [mode_option("auto")]})

        assert switch["method"] == "session/set_config_option"
        assert switch["params"] == {"sessionId": "ses_1", "configId": "mode", "value": "default"}
        echo = {"configOptions": [mode_option("default")]}
        answer = {"jsonrpc": "2.0", "id": switch["id"], "result": echo}
        (prompt,) = sent(stream.on_line(line(answer)))
        assert prompt["method"] == "session/prompt"

    def test_a_switch_the_echo_does_not_show_stops_the_turn(self):
        stream = turn(spec_with(session_options={"mode": "default"}))
        _new, switch = open_turn(stream, {"configOptions": [mode_option("auto")]})

        step = stream.on_line(
            line(
                {
                    "jsonrpc": "2.0",
                    "id": switch["id"],
                    "result": {"configOptions": [mode_option("auto")]},
                }
            )
        )

        assert step.finished and step.kill and step.send == []
        assert isinstance(step.frames[0], Error) and "OpenCode" in step.frames[0].message

    @pytest.mark.parametrize(
        "options",
        [[], [mode_option("auto", offered=("auto", "plan"))]],
        ids=["not reported", "not offered"],
    )
    def test_a_session_that_cannot_hold_the_mode_stops_the_turn(self, options):
        stream = turn(spec_with(session_options={"mode": "default"}))
        stream.opening()
        (new,) = sent(stream.on_line(line({"jsonrpc": "2.0", "id": 1, "result": INITIALIZED})))

        step = stream.on_line(
            line(
                {
                    "jsonrpc": "2.0",
                    "id": new["id"],
                    "result": {"sessionId": "ses_1", "configOptions": options},
                }
            )
        )

        assert step.finished and step.kill and step.send == []

    def test_a_refused_switch_names_the_settings_not_the_model(self):
        stream = turn(spec_with(session_options={"mode": "default"}))
        _new, switch = open_turn(stream, {"configOptions": [mode_option("auto")]})

        step = stream.on_line(
            line({"jsonrpc": "2.0", "id": switch["id"], "error": {"code": -32602, "message": "x"}})
        )

        assert step.finished and "model" not in step.frames[0].message.lower()


class TestThinkingLevel:
    """``AcpLaunch.effort_option``: the turn's effort, where the session's model offers it."""

    @staticmethod
    def spec():
        return spec_with(session_options={"mode": "default"}, effort_option="thought_level")

    def answer(self, stream, request: dict, options: list[dict]) -> list[dict]:
        reply = {"jsonrpc": "2.0", "id": request["id"], "result": {"configOptions": options}}
        return sent(stream.on_line(line(reply)))

    def test_an_offered_level_is_set_and_checked_in_the_echo(self):
        stream = turn(self.spec(), effort="high")

        _new, switch = open_turn(
            stream, {"configOptions": [mode_option("default"), level_option("low")]}
        )

        assert switch["method"] == "session/set_config_option"
        assert switch["params"] == {
            "sessionId": "ses_1",
            "configId": "thought_level",
            "value": "high",
        }
        (prompt,) = self.answer(stream, switch, [mode_option("default"), level_option("high")])
        assert prompt["method"] == "session/prompt"

    def test_the_mode_is_held_first_then_the_level(self):
        stream = turn(self.spec(), effort="medium")

        _new, mode = open_turn(
            stream, {"configOptions": [mode_option("auto"), level_option("low")]}
        )
        (level,) = self.answer(stream, mode, [mode_option("default"), level_option("low")])
        (prompt,) = self.answer(stream, level, [mode_option("default"), level_option("medium")])

        assert mode["params"]["configId"] == "mode"
        assert level["params"] == {
            "sessionId": "ses_1",
            "configId": "thought_level",
            "value": "medium",
        }
        assert prompt["method"] == "session/prompt"

    def test_a_session_already_at_the_level_is_prompted(self):
        stream = turn(self.spec(), effort="high")

        _new, prompt = open_turn(
            stream, {"configOptions": [mode_option("default"), level_option("high")]}
        )

        assert prompt["method"] == "session/prompt"

    @pytest.mark.parametrize(
        "options",
        [[mode_option("default")], [mode_option("default"), level_option("none", ("none",))]],
        ids=["no levels", "no thinking level"],
    )
    def test_a_model_without_a_thinking_level_keeps_its_own(self, options):
        stream = turn(self.spec(), effort="medium")

        _new, prompt = open_turn(stream, {"configOptions": options})

        assert prompt["method"] == "session/prompt"

    def opened(self, stream, options: list[dict]):
        """The step the core takes once the session opened with ``options``."""
        (opening,) = stream.opening()
        (new,) = sent(stream.on_line(line({"jsonrpc": "2.0", "id": 1, "result": INITIALIZED})))
        result = {"sessionId": "ses_1", "configOptions": options}
        return stream.on_line(line({"jsonrpc": "2.0", "id": new["id"], "result": result}))

    @pytest.mark.parametrize(
        ("effort", "offered", "used", "used_name"),
        [
            ("medium", ("low", "high"), "low", "Low"),
            ("high", ("none", "low", "medium"), "medium", "Medium"),
            ("low", ("none", "high", "xhigh"), "high", "High"),
        ],
    )
    def test_an_effort_the_model_lacks_takes_its_nearest_level_and_says_so(
        self, effort, offered, used, used_name
    ):
        stream = turn(self.spec(), effort=effort)

        current = next(level for level in offered if level != used)
        step = self.opened(stream, [mode_option("default"), level_option(current, offered)])

        (switch,) = sent(step)
        assert switch["params"]["configId"] == "thought_level" and switch["params"]["value"] == used
        notices = [frame for frame in step.frames if isinstance(frame, Notice)]
        assert notices == [
            Notice(
                level=NoticeLevel.INFO,
                message=acp_core_sentence("level_substituted")(
                    "OpenCode's model", effort.title(), used_name
                ),
            )
        ]

    def test_the_level_asked_for_says_nothing(self):
        stream = turn(self.spec(), effort="high")

        step = self.opened(stream, [mode_option("default"), level_option("low")])

        assert not [frame for frame in step.frames if isinstance(frame, Notice)]

    def test_the_notice_names_the_model_the_session_runs(self):
        spec = spec_with(
            model_option="model", session_options={"mode": "default"}, effort_option="thought_level"
        )
        stream = turn(spec, effort="medium")

        step = self.opened(
            stream,
            [
                model_select("gemini-3-pro"),
                level_option("high", ("low", "high")),
                mode_option("default"),
            ],
        )

        (notice,) = [frame for frame in step.frames if isinstance(frame, Notice)]
        assert notice.message == acp_core_sentence("level_substituted")(
            "Gemini-3-Pro", "Medium", "Low"
        )

    def refused(self, step, name: str) -> None:
        assert step.finished and step.kill and step.send == []
        assert step.frames[0].message == acp_core_sentence("option_changed")("OpenCode", name)

    def test_an_echo_that_drops_the_level_stops_the_turn(self):
        stream = turn(self.spec(), effort="medium")
        _new, mode = open_turn(
            stream, {"configOptions": [mode_option("auto"), level_option("low")]}
        )

        reply = {
            "jsonrpc": "2.0",
            "id": mode["id"],
            "result": {"configOptions": [mode_option("default")]},
        }

        self.refused(stream.on_line(line(reply)), "thinking level")

    def test_an_echo_that_no_longer_offers_the_level_stops_the_turn(self):
        stream = turn(self.spec(), effort="medium")
        _new, mode = open_turn(
            stream, {"configOptions": [mode_option("auto"), level_option("low")]}
        )

        echo = [mode_option("default"), level_option("low", ("low", "high"))]
        reply = {"jsonrpc": "2.0", "id": mode["id"], "result": {"configOptions": echo}}

        self.refused(stream.on_line(line(reply)), "thinking level")

    def test_an_option_set_before_that_changes_in_a_later_echo_stops_the_turn(self):
        stream = turn(self.spec(), effort="medium")
        _new, mode = open_turn(
            stream, {"configOptions": [mode_option("auto"), level_option("low")]}
        )
        (level,) = self.answer(stream, mode, [mode_option("default"), level_option("low")])

        echo = [mode_option("auto"), level_option("medium")]
        reply = {"jsonrpc": "2.0", "id": level["id"], "result": {"configOptions": echo}}

        self.refused(stream.on_line(line(reply)), "mode")

    def test_a_level_echo_that_changes_the_model_stops_the_turn(self):
        spec = spec_with(
            model_option="model", session_options={"mode": "default"}, effort_option="thought_level"
        )
        stream = turn(spec, model="gemini-3-pro", effort="high")
        _new, model = open_turn(
            stream, {"configOptions": [model_select("gemini-3-flash"), mode_option("default")]}
        )
        echo = [
            model_select("gemini-3-pro"),
            level_option("low", ("low", "high")),
            mode_option("default"),
        ]
        (level,) = self.answer(stream, model, echo)

        changed = [
            model_select("gemini-3-flash"),
            level_option("high", ("low", "high")),
            mode_option("default"),
        ]
        reply = {"jsonrpc": "2.0", "id": level["id"], "result": {"configOptions": changed}}

        self.refused(stream.on_line(line(reply)), "model")

    def test_without_an_effort_the_level_is_left_alone(self):
        stream = turn(self.spec())

        _new, prompt = open_turn(
            stream, {"configOptions": [mode_option("default"), level_option("low")]}
        )

        assert prompt["method"] == "session/prompt"

    def test_an_engine_that_names_no_level_option_never_sets_one(self):
        stream = turn(spec_with(session_options={"mode": "default"}), effort="high")

        _new, prompt = open_turn(
            stream, {"configOptions": [mode_option("default"), level_option("low")]}
        )

        assert prompt["method"] == "session/prompt"

    def test_a_level_the_echo_does_not_show_stops_the_turn(self):
        stream = turn(self.spec(), effort="high")
        _new, switch = open_turn(
            stream, {"configOptions": [mode_option("default"), level_option("low")]}
        )

        reply = {
            "jsonrpc": "2.0",
            "id": switch["id"],
            "result": {"configOptions": [mode_option("default"), level_option("low")]},
        }
        step = stream.on_line(line(reply))

        assert step.finished and step.kill and step.send == []

    def test_after_a_model_switch_the_level_is_read_from_the_models_echo(self):
        spec = spec_with(
            model_option="model", session_options={"mode": "default"}, effort_option="thought_level"
        )
        stream = turn(spec, model="gemini-3-pro", effort="high")
        opened = [model_select("gemini-3-flash"), mode_option("default")]

        _new, model = open_turn(stream, {"configOptions": opened})
        echo = [
            model_select("gemini-3-pro"),
            level_option("low", ("low", "high")),
            mode_option("default"),
        ]
        (level,) = self.answer(stream, model, echo)
        held = [
            model_select("gemini-3-pro"),
            level_option("high", ("low", "high")),
            mode_option("default"),
        ]
        (prompt,) = self.answer(stream, level, held)

        assert model["params"]["configId"] == "model" and model["params"]["value"] == "gemini-3-pro"
        assert level["params"]["configId"] == "thought_level" and level["params"]["value"] == "high"
        assert prompt["method"] == "session/prompt"


class TestHttpMount:
    def test_an_http_mount_hands_the_agent_the_url_and_its_bearer(self):
        spec = dataclasses.replace(OPENCODE, bridge_mount="acp_http")

        new, _prompt = open_turn(turn(spec, bridge=FakeBridge()))

        assert new["params"]["mcpServers"] == [
            {
                "type": "http",
                "name": "oa_1234abcd",
                "url": "http://127.0.0.1:4321/mcp",
                "headers": [{"name": "Authorization", "value": "Bearer per-turn-token"}],
            }
        ]

    def test_a_stdio_mount_is_unchanged(self):
        new, _prompt = open_turn(turn(OPENCODE, bridge=FakeBridge()))

        assert new["params"]["mcpServers"] == [
            {
                "name": "oa_1234abcd",
                "command": "python",
                "args": ["bridge.py"],
                "env": [{"name": "K", "value": "v"}],
            }
        ]


class TestStderrLog:
    def read_log(self, folder) -> bytes:
        (path,) = (folder / "engines").iterdir()
        return path.read_bytes()

    def test_a_hidden_value_is_hidden_even_split_across_reads(self):
        from services.agent.engines import run as engine_run

        secret = b"tok_" + b"x" * 40
        hider = engine_run._Hider((secret,))

        given = [
            hider.feed(b"mcp server headers: Authorization: Bearer " + secret[:10]),
            hider.feed(secret[10:30]),
            hider.feed(secret[30:] + b"\nstarted\n"),
            hider.feed(secret + b" again\n"),
            hider.rest(),
        ]

        assert given[1:3] == [b"", b"[hidden]\nstarted\n"]
        assert b"".join(given) == (
            b"mcp server headers: Authorization: Bearer [hidden]\nstarted\n[hidden] again\n"
        )

    def test_only_what_could_begin_a_hidden_value_waits_for_the_next_read(self):
        from services.agent.engines import run as engine_run

        hider = engine_run._Hider((b"tok_secret",))

        assert hider.feed(b"failed model call\n") == b"failed model call\n"
        assert hider.feed(b"partial to") == b"partial "
        assert hider.rest() == b"[hidden]"
        assert hider.rest() == b""
        assert engine_run._Hider(()).feed(b"partial line") == b"partial line"

    def test_a_stream_that_ends_inside_a_hidden_value_writes_none_of_it(self):
        from services.agent.engines import run as engine_run

        secret = b"tok_" + b"y" * 40
        hider = engine_run._Hider((secret,))

        given = hider.feed(b"Bearer " + secret[:-1]) + hider.rest()

        assert given == b"Bearer [hidden]"
        assert secret[:8] not in given

    def test_the_log_writes_every_byte_at_once(self, monkeypatch, tmp_path):
        from services.agent.engines import run as engine_run

        monkeypatch.setenv("LOG_DIR", str(tmp_path))
        log = engine_run._StderrLog("opencode", "run-1")

        log.write(b"partial line")

        assert self.read_log(tmp_path).endswith(b"partial line")
        log.close()

    def test_an_http_bridge_hides_its_token_from_the_turns_log(self):
        from services.agent.engines import run as engine_run

        spec = dataclasses.replace(OPENCODE, bridge_mount="acp_http")

        assert engine_run.hidden_values(spec, FakeBridge()) == (b"per-turn-token",)
        assert engine_run.hidden_values(OPENCODE, FakeBridge()) == ()
        assert engine_run.hidden_values(spec, None) == ()

    @pytest.mark.parametrize("spec", engine_spec.all_specs(), ids=lambda spec: spec.kind)
    def test_every_engine_hides_its_bridge_token_from_the_turns_log(self, spec):
        from services.agent.engines import run as engine_run

        hider = engine_run._Hider(engine_run.hidden_values(spec, TokenBridge()))
        printed = f"mcp server oa env {BRIDGE_TOKEN} at 127.0.0.1:4321\n".encode()

        logged = hider.feed(printed) + hider.rest()

        assert logged == b"mcp server oa env [hidden] at 127.0.0.1:4321\n"


def acp_core_sentence(name: str):
    from services.agent.engines.acp import core as acp_core

    return getattr(acp_core, name)
