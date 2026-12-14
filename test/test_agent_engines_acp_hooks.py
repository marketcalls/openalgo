"""The ACP core's hooks for an engine with its own quirks, driven line by line.

Each test feeds the core the agent's JSON-RPC lines and reads what it sends
back, with no process started. The spec is OpenCode's with one hook changed,
so OpenCode's own behaviour is the control.
"""

from __future__ import annotations

import dataclasses
import json

import pytest

from services.agent.engines import procs
from services.agent.engines.acp.launch import AcpLaunch
from services.agent.engines.spec import SignIn, get_spec
from services.agent.frames import Error


def test_an_acp_browser_sign_in_is_started_by_openalgo_with_its_method():
    sign_in = SignIn(
        kind="acp_browser",
        terminal_args=("login",),
        account_label="Google",
        login_args=("acp",),
        acp_method="oauth-personal",
    )

    assert sign_in.started_by_openalgo is True
    assert sign_in.acp_method == "oauth-personal"


@pytest.mark.parametrize(
    "fields",
    [{"login_args": None, "acp_method": "oauth-personal"}, {"login_args": ("acp",)}],
    ids=["no command", "no method"],
)
def test_an_acp_browser_sign_in_missing_its_command_or_method_is_not_started(fields):
    sign_in = SignIn(kind="acp_browser", terminal_args=("login",), account_label="G", **fields)

    assert sign_in.started_by_openalgo is False


def test_a_terminal_sign_in_runs_in_the_operators_home_unless_the_spec_says():
    plain = SignIn(kind="terminal", terminal_args=("login",), account_label="G")
    own = SignIn(
        kind="terminal", terminal_args=("login",), account_label="G", terminal_in_own_home=True
    )

    assert plain.terminal_in_own_home is False and own.terminal_in_own_home is True


def test_a_spec_may_mount_the_bridge_over_http():
    spec = dataclasses.replace(get_spec("opencode"), bridge_mount="acp_http")

    assert spec.bridge_mount == "acp_http"


def test_an_unknown_bridge_mount_is_still_refused():
    with pytest.raises(ValueError, match="unknown bridge mount"):
        dataclasses.replace(get_spec("opencode"), bridge_mount="acp_websocket")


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


def spec_with(**launch_fields):
    return dataclasses.replace(
        OPENCODE, launch=dataclasses.replace(OPENCODE_LAUNCH, **launch_fields)
    )


def turn(spec, *, bridge=None, model=None, session_id=None):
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

    def test_a_hidden_value_never_reaches_the_log_even_split_across_reads(
        self, monkeypatch, tmp_path
    ):
        from services.agent.engines import run as engine_run

        monkeypatch.setenv("LOG_DIR", str(tmp_path))
        secret = b"tok_" + b"x" * 40
        log = engine_run._StderrLog("opencode", "run-1", hide=(secret,))

        log.write(b"mcp server headers: Authorization: Bearer " + secret[:10])
        log.write(secret[10:30])
        log.write(secret[30:] + b"\nstarted\n")
        log.write(secret + b" again\n")
        log.close()

        written = self.read_log(tmp_path)
        assert secret not in written and secret[:20] not in written
        assert b"Bearer [hidden]\nstarted\n[hidden] again\n" in written

    def test_without_hidden_values_every_byte_is_written_at_once(self, monkeypatch, tmp_path):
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
