# Partly ported from OpenMausBot (server/testing/fake-claude-cli.ts), Copyright 2026 Milind Soni and OpenMausBot contributors, Apache License 2.0; changed: ported to Python and adapted.
"""Offline stand-in for the ``claude`` CLI: ``--version``, ``auth status --json``
and a stream-json turn (``-p --input-format stream-json``).

``status`` knob, with the outputs Claude Code 2.1.296 prints:

- ``in`` (default): ``{"loggedIn": true, "authMethod": "claude.ai", ...}``, exit 0
- ``email``: signed in with an email and organization
- ``api-key``: signed in on the CLI's own API key (``authMethod: "api_key"``)
- ``out``: ``{"loggedIn": false, "authMethod": "none", ...}``, exit 1
- ``malformed``: ``not json``, exit 0
- ``unsupported``: an older CLI with no ``auth`` command, exit 1
- ``hang``: never answers

``turn`` knob, what a stream-json turn plays once its first stdin message
arrives (every mode exits on stdin EOF, as the real CLI does):

- ``happy`` (default): ``init``, two text deltas, the assistant message and a
  successful ``result`` with usage
- ``stream``: ``deltas`` text deltas (2000 by default), then the result
- ``reasoning``: two thinking deltas, then the happy answer
- ``hang``: ``init`` and one delta, then nothing until stdin closes
- ``exit-early``: ``init`` and one delta, then exit 3
- ``malformed``: two lines that are not JSON and one line over 1 MiB, then the
  happy answer
- ``not-logged-in``: 2.1.296's signed-out frames after ``init``
- ``error-result``: an ``is_error`` result naming an API error
- ``tool-calls``: an assistant message with a ``Bash`` ``tool_use`` block
- ``init-tools``: ``init`` lists ``Bash`` and ``Read``, then the happy answer
- ``init-mcp``: ``init`` lists an MCP server, then the happy answer
- ``spawns-grandchild``: starts a sleeping grandchild, writes its pid to
  ``$HOME/.oa-fake/claude-grandchild.pid``, then plays ``hang``
- ``resume-missing``: with ``--resume``, 2.1.295's "No conversation found"
  error result with no ``init``, then nothing until stdin closes; without it,
  the happy answer
- ``resume-exit``: with ``--resume``, "No conversation found" on stderr and
  exit 1 before ``init``; without it, the happy answer
- ``inject``: the ``line`` knob (a JSON object, or its JSON text) written
  before ``init`` when the ``at`` knob is ``before-init``, else just after it,
  then the happy answer
- ``exit-leaves-grandchild``: starts a sleeping grandchild that keeps stdout
  open, writes its pid to ``$HOME/.oa-fake/claude-grandchild.pid``, plays the
  happy answer and exits at once

Every turn appends a dump to ``$HOME/.oa-fake/claude-turns.jsonl``: argv, the
environment's variable names (never values), cwd, the run folder's file names
and modes, the contents of ``mcp.json`` and ``settings.json``, the system
prompt and the user message read from stdin.

A launcher may pass knobs first, as ``--oa-<knob>=<value>``
(``--oa-version=1.0.62``). They win over the knob file, so two copies on one
search path can answer differently.
"""

from __future__ import annotations

import json
import os
import stat
import subprocess
import sys

import _fake_common as fake

CLI = "claude"
LAUNCHER_KNOB = "--oa-"
DEFAULT_MODEL = "claude-sonnet-5-5"
ANSWER = ("Hello from ", "fake Claude.")
USAGE = {
    "input_tokens": 10,
    "cache_read_input_tokens": 2,
    "cache_creation_input_tokens": 3,
    "output_tokens": 5,
}


def launcher_knobs(argv: list[str]) -> tuple[dict, list[str]]:
    """The knobs a launcher passed first, and the CLI's own arguments after them."""
    pinned = {}
    while argv and argv[0].startswith(LAUNCHER_KNOB):
        name, _, value = argv[0][len(LAUNCHER_KNOB) :].partition("=")
        pinned[name] = value
        argv = argv[1:]
    return pinned, argv


def auth_status(settings: dict) -> int:
    mode = settings.get("status", "in")
    if mode == "hang":
        fake.hang()
    if mode == "malformed":
        fake.out("not json\n")
        return 0
    if mode == "unsupported":
        fake.err("error: unknown command 'auth'\n")
        return 1
    if mode == "out":
        fake.out(
            json.dumps({"loggedIn": False, "authMethod": "none", "apiProvider": "firstParty"})
            + "\n"
        )
        return 1
    payload = {"loggedIn": True, "authMethod": "claude.ai", "apiProvider": "firstParty"}
    if mode == "api-key":
        payload["authMethod"] = "api_key"
    if mode == "email":
        payload.update(email="alice@example.com", orgName="Example Trading")
    fake.out(json.dumps(payload) + "\n")
    return 0


def send(message: dict) -> None:
    fake.out(json.dumps(message) + "\n")


def delta(kind: str, text: str) -> None:
    field = "thinking" if kind == "thinking_delta" else "text"
    send(
        {
            "type": "stream_event",
            "event": {"type": "content_block_delta", "delta": {"type": kind, field: text}},
        }
    )


def arg_after(argv: list[str], flag: str) -> str | None:
    if flag in argv and argv.index(flag) + 1 < len(argv):
        return argv[argv.index(flag) + 1]
    return None


def read_text(path: str | None) -> str | None:
    if not path:
        return None
    try:
        with open(path, encoding="utf-8") as handle:
            return handle.read()
    except OSError:
        return None


def read_json(path: str | None) -> object:
    text = read_text(path)
    try:
        return json.loads(text) if text is not None else None
    except ValueError:
        return text


def run_folder_files(argv: list[str]) -> dict:
    config = arg_after(argv, "--mcp-config")
    if not config:
        return {}
    folder = os.path.dirname(config)
    files = {}
    for name in sorted(os.listdir(folder)):
        mode = stat.S_IMODE(os.stat(os.path.join(folder, name)).st_mode)
        files[name] = oct(mode)
    return files


def dump(argv: list[str], prompt: object) -> None:
    os.makedirs(fake.knob_dir(), exist_ok=True)
    line = {
        "argv": argv,
        "env_names": sorted(os.environ),
        "cwd": os.getcwd(),
        "pid": os.getpid(),
        "run_folder": os.path.dirname(arg_after(argv, "--mcp-config") or ""),
        "run_files": run_folder_files(argv),
        "mcp_config": read_json(arg_after(argv, "--mcp-config")),
        "settings": read_json(arg_after(argv, "--settings")),
        "system_prompt": read_text(arg_after(argv, "--append-system-prompt-file")),
        "prompt": prompt,
    }
    with open(os.path.join(fake.knob_dir(), "claude-turns.jsonl"), "a", encoding="utf-8") as handle:
        handle.write(json.dumps(line) + "\n")


def wait_for_eof() -> int:
    for _ in sys.stdin:
        pass
    return 0


def grandchild(*, holds_stdout: bool = False) -> None:
    child = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(600)"],
        stdin=subprocess.DEVNULL,
        stdout=None if holds_stdout else subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    path = os.path.join(fake.knob_dir(), "claude-grandchild.pid")
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(str(child.pid))


def init(session: str, model: str, mode: str) -> None:
    tools = ["Bash", "Read"] if mode == "init-tools" else []
    servers = [{"name": "github", "status": "connected"}] if mode == "init-mcp" else []
    send(
        {
            "type": "system",
            "subtype": "init",
            "session_id": session,
            "model": model,
            "permissionMode": "default",
            "tools": tools,
            "mcp_servers": servers,
        }
    )


def answer(session: str, parts: tuple[str, ...] = ANSWER) -> None:
    for part in parts:
        delta("text_delta", part)
    send(
        {
            "type": "assistant",
            "session_id": session,
            "message": {"content": [{"type": "text", "text": "".join(parts)}]},
        }
    )
    send(
        {
            "type": "result",
            "subtype": "success",
            "is_error": False,
            "stop_reason": "end_turn",
            "session_id": session,
            "total_cost_usd": 0.01,
            "usage": USAGE,
        }
    )


def not_logged_in() -> None:
    send({"type": "system", "subtype": "status", "status": "requesting"})
    send(
        {
            "type": "assistant",
            "message": {
                "model": "<synthetic>",
                "content": [{"type": "text", "text": "Not logged in · Please run /login"}],
            },
            "error": "authentication_failed",
            "is_api_error_message": True,
        }
    )
    send(
        {
            "type": "result",
            "is_error": True,
            "stop_reason": "stop_sequence",
            "terminal_reason": "api_error",
            "result": "Not logged in · Please run /login",
            "total_cost_usd": 0,
        }
    )


def no_conversation(session: str) -> None:
    send(
        {
            "type": "result",
            "subtype": "error_during_execution",
            "is_error": True,
            "num_turns": 0,
            "stop_reason": None,
            "session_id": session,
            "total_cost_usd": 0,
            "errors": [f"No conversation found with session ID: {session}"],
        }
    )


def play(mode: str, session: str, settings: dict) -> int | None:
    """Play ``mode`` after ``init``. Returns an exit code to exit with at once."""
    if mode == "stream":
        count = int(settings.get("deltas", 2000))
        answer(session, tuple(f"d{index} " for index in range(count)))
    elif mode == "reasoning":
        delta("thinking_delta", "Thinking it ")
        delta("thinking_delta", "through.")
        answer(session)
    elif mode in ("hang", "spawns-grandchild"):
        delta("text_delta", "Working")
    elif mode == "exit-early":
        delta("text_delta", "half an answer")
        fake.err("fake-claude: simulated crash before result\n")
        return 3
    elif mode == "malformed":
        fake.out("this is not json\n{broken\n")
        fake.out("x" * (1024 * 1024 + 16) + "\n")
        answer(session)
    elif mode == "not-logged-in":
        not_logged_in()
    elif mode == "error-result":
        send(
            {
                "type": "result",
                "subtype": "error_during_execution",
                "is_error": True,
                "session_id": session,
                "errors": ["API Error: 529 overloaded"],
            }
        )
    elif mode == "tool-calls":
        delta("text_delta", "Let me look.")
        send(
            {
                "type": "assistant",
                "session_id": session,
                "message": {
                    "content": [
                        {
                            "type": "tool_use",
                            "id": "toolu_1",
                            "name": "Bash",
                            "input": {"command": "pwd"},
                        }
                    ]
                },
            }
        )
    else:
        answer(session)
    return None


def injected_line(settings: dict) -> object:
    """The ``line`` knob: an object from the knob file, or JSON text from a variable or launcher."""
    line = settings.get("line")
    return json.loads(line) if isinstance(line, str) else line


def turn(argv: list[str], settings: dict) -> int:
    first = sys.stdin.readline()
    if not first:
        return 0
    try:
        prompt = json.loads(first)
    except ValueError:
        prompt = first
    dump(argv, prompt)
    fake.err("fake-claude: turn started\n")
    mode = settings.get("turn", "happy")
    session = arg_after(argv, "--resume") or arg_after(argv, "--session-id") or "no-session"
    if mode == "resume-missing" and "--resume" in argv:
        no_conversation(session)
        return wait_for_eof()
    if mode == "resume-exit" and "--resume" in argv:
        fake.err(f"No conversation found with session ID: {session}\n")
        return 1
    if mode == "spawns-grandchild":
        grandchild()
    if mode == "exit-leaves-grandchild":
        grandchild(holds_stdout=True)
        init(session, arg_after(argv, "--model") or DEFAULT_MODEL, mode)
        answer(session)
        return 0
    injected = injected_line(settings) if mode == "inject" else None
    if injected is not None and settings.get("at") == "before-init":
        send(injected)
    init(session, arg_after(argv, "--model") or DEFAULT_MODEL, mode)
    if injected is not None and settings.get("at") != "before-init":
        send(injected)
    code = play(mode, session, settings)
    if code is not None:
        return code
    return wait_for_eof()


def main(argv: list[str]) -> int:
    pinned, argv = launcher_knobs(argv)
    fake.record(CLI, argv)
    settings = {**fake.knobs(CLI), **pinned}
    if argv == ["--version"]:
        return fake.answer_version(settings, f"{settings.get('version', '2.1.300')} (Claude Code)")
    if argv[:3] == ["auth", "status", "--json"]:
        return auth_status(settings)
    if argv[:1] == ["-p"] and arg_after(argv, "--input-format") == "stream-json":
        return turn(argv, settings)
    return fake.unsupported()


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
