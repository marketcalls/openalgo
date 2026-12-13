"""A Codex turn's commands: its approval requests, their answers, and its command items.

codex-cli 0.174.0 asks ``item/commandExecution/requestApproval`` (``itemId``,
``command``, ``cwd``) before a command its policy does not run by itself,
takes ``{"decision": "accept" | "decline"}``, and reports each command as a
``commandExecution`` item (``command``, ``status``, ``exitCode``,
``aggregatedOutput``) with ``item/commandExecution/outputDelta`` while it
runs. An ``apply_patch`` a command runs is a ``fileChange`` item inside the
sandbox; its own approval request stays declined.
"""

from __future__ import annotations

import os
import re
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from services.agent.commands.engine import EngineCommands
from services.agent.commands.levels import CodexPolicy
from services.agent.commands.output import HeldLines
from services.agent.engines import bridge_calls
from services.agent.frames import Frame, ToolEnd, ToolOutput, ToolStart
from services.agent.safety.audit import redact, redact_secrets

COMMAND_ITEM = "commandExecution"
FILE_ITEM = "fileChange"
COMMAND_ITEMS = frozenset({COMMAND_ITEM, FILE_ITEM})
COMMAND_APPROVAL = "item/commandExecution/requestApproval"
COMMAND_OUTPUT = "item/commandExecution/outputDelta"
FILE_OUTPUT = "item/fileChange/outputDelta"
#: The shell feature a turn whose bot runs commands keeps on; the others stay off.
SHELL_FEATURE = "shell_tool"
#: SECURITY: Codex 0.174.0 leaves a variable named like *KEY*, *SECRET* or *TOKEN*
#: (the bridge's ``OA_BRIDGE_TOKEN``) out of a command's environment only while
#: its default excludes are on; a ``-c ...exclude`` list would replace them.
SHELL_ENV_EXCLUDES = "shell_environment_policy.ignore_default_excludes=false"
#: Launch overrides of a turn with commands: no project instructions read from
#: the folders it runs in, and the default environment excludes kept.
SHELL_ARGS = ("-c", "project_doc_max_bytes=0", "-c", SHELL_ENV_EXCLUDES)
SHOWN_FILES = "apply_patch"
#: ``config/read`` ``layers[].name.type`` of a ``.codex`` folder in or above the
#: work folder; codex-cli 0.174.0 gives it a ``disabledReason`` unless the
#: operator trusts the project, and loads its config, hooks and exec policies
#: when it does.
PROJECT_LAYER = "project"
#: SECURITY: codex-cli 0.174.0 loads every ``.rules`` file in ``$CODEX_HOME/rules``
#: (``~/.codex/rules``) when a thread starts, and runs a command an exec-policy
#: rule allows without asking, outside the sandbox too. It saves a "don't ask
#: again" answer there, a command can write one, and no setting leaves them out
#: for a session, so a turn with commands does not start while one allows.
RULES_FOLDER = "rules"
RULES_SUFFIX = ".rules"
#: The decisions of a rule that still asks or refuses; any other, and a
#: ``prefix_rule`` with none (codex-cli 0.174.0 reads it as ``allow``), allows.
ASKING_DECISIONS = frozenset({"prompt", "forbidden"})
_RULE_CALL = re.compile(r"\b(prefix_rule|network_rule)\s*\(")
_DECISION = re.compile(r"""\bdecision\s*=\s*(["'])([^"']*)\1""")
MAX_RULES_BYTES = 1024 * 1024
MAX_SHOWN_OUTPUT = 4000
OUTSIDE_FOLDER = "Commands run only in the bot's work folder."


def trusted_project(layers: object) -> str | None:
    """The ``.codex`` folder of the first project layer Codex loads, or None when it loads none.

    SECURITY: a command can write a ``.codex`` folder in the work folder, and
    Codex would then load its config, hooks and exec policy allow rules, so a
    turn with commands refuses to start while any project layer is loaded.
    """
    if not isinstance(layers, list):
        return None
    for layer in layers:
        name = layer.get("name") if isinstance(layer, dict) else None
        if not isinstance(name, dict) or name.get("type") != PROJECT_LAYER:
            continue
        if layer.get("disabledReason"):
            continue
        folder = name.get("dotCodexFolder")
        return folder if isinstance(folder, str) and folder else "a folder above the work folder"
    return None


def project_trusted(title: str, folder: str) -> str:
    """Why a turn with commands did not start: ``title`` loads project settings in ``folder``."""
    return (
        f"{title} trusts the project that holds this bot's work folder, so it would load the "
        f"settings, hooks and rules in {folder}, which a command can write. Take that "
        f"project's trust out of {title}'s config.toml, or choose a work folder outside it, "
        "then try again."
    )


def codex_home(env: Mapping[str, str]) -> Path:
    """The Codex home a child given ``env`` reads: ``CODEX_HOME``, else ``.codex`` in its home."""
    if env.get("CODEX_HOME"):
        return Path(env["CODEX_HOME"])
    if os.name == "nt":
        home = env.get("USERPROFILE") or env.get("HOME")
    else:
        home = env.get("HOME") or env.get("USERPROFILE")
    return (Path(home) if home else Path.home()) / ".codex"


def _code(text: str) -> str:
    """``text`` without its comments and with every string's contents kept."""
    kept: list[str] = []
    quote = ""
    index = 0
    while index < len(text):
        char = text[index]
        if quote:
            kept.append(char)
            if char == "\\" and index + 1 < len(text):
                kept.append(text[index + 1])
                index += 1
            elif char == quote:
                quote = ""
        elif char in "\"'":
            quote = char
            kept.append(char)
        elif char == "#":
            while index < len(text) and text[index] != "\n":
                index += 1
            continue
        else:
            kept.append(char)
        index += 1
    return "".join(kept)


def _call_arguments(code: str, start: int) -> str:
    """The text between the parenthesis at ``start`` and the one that closes it."""
    depth = 0
    quote = ""
    for index in range(start, len(code)):
        char = code[index]
        if quote:
            quote = "" if char == quote else quote
        elif char in "\"'":
            quote = char
        elif char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
            if depth == 0:
                return code[start + 1 : index]
    return code[start + 1 :]


def _allows(text: str) -> bool:
    code = _code(text)
    for call in _RULE_CALL.finditer(code):
        decision = _DECISION.search(_call_arguments(code, call.end() - 1))
        if decision is None or decision.group(2) not in ASKING_DECISIONS:
            return True
    return False


def allowing_rules(home: Path) -> Path | None:
    """The first rules file in ``home`` that lets a command run without asking, or None.

    A file that cannot be read, or is too large to read, counts as one that allows.
    """
    folder = home / RULES_FOLDER
    try:
        files = sorted(path for path in folder.rglob(f"*{RULES_SUFFIX}") if path.is_file())
    except OSError:
        return None
    for path in files:
        try:
            if path.stat().st_size > MAX_RULES_BYTES:
                return path
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return path
        if _allows(text):
            return path
    return None


def rules_allow(title: str, path: Path) -> str:
    """Why a turn with commands did not start: ``title`` has an allow rule in ``path``."""
    return (
        f"{title} has a rule in {path} that runs commands without asking, so a command could "
        "skip your approval. Codex saves one there when you choose not to be asked again. "
        "Take the allow rules out of that file, or delete it, then try again."
    )


def turn_settings(policy: CodexPolicy, folder: str) -> dict[str, Any]:
    """The ``turn/start`` fields of a turn with commands: the level's policy, in the work folder."""
    return {
        "approvalPolicy": policy.approval_policy,
        "approvalsReviewer": policy.reviewer,
        "sandboxPolicy": policy.turn_sandbox(folder),
        "cwd": folder,
    }


def thread_as_asked(policy: CodexPolicy, result: Mapping[str, Any]) -> bool:
    """Whether ``thread/start`` or ``thread/resume`` resolved to the level's policy."""
    sandbox = result.get("sandbox")
    return (
        isinstance(sandbox, dict)
        and sandbox.get("type") == policy.sandbox_policy
        and result.get("approvalPolicy") == policy.approval_policy
        and result.get("approvalsReviewer", "user") == policy.reviewer
    )


def _inside(folder: str, cwd: object) -> bool:
    if cwd is None:
        return True
    if not isinstance(cwd, str) or not cwd:
        return False
    try:
        root, path = os.path.realpath(folder), os.path.realpath(cwd)
        return os.path.commonpath([root, path]) == root
    except ValueError:
        return False


class CodexCommands:
    """The commands of one Codex turn. Used on the turn's ``-out`` thread."""

    def __init__(self, commands: EngineCommands) -> None:
        self.commands = commands
        self._asks: dict[str, object] = {}
        self._started: dict[str, tuple[str, float]] = {}
        self._held: dict[str, HeldLines] = {}

    def asked(self, request_id: object, params: Mapping[str, Any]) -> str | None:
        """The decision to send now, or None while the trader's card waits."""
        item_id, command = params.get("itemId"), params.get("command")
        if not isinstance(item_id, str) or not isinstance(command, str) or not command.strip():
            return "decline"
        if not _inside(self.commands.grant.folder, params.get("cwd")):
            self.commands.refused(command, item_id)
            return "decline"
        if self.commands.unfit(item_id, command) is not None:
            return "decline"
        if self.commands.ask(item_id, command):
            return "accept"
        self._asks[item_id] = request_id
        return None

    def answers(self) -> list[tuple[object, str]]:
        """``(request id, decision)`` for each card the trader answered since the last call."""
        answered: list[tuple[object, str]] = []
        for item_id, decision in self.commands.take_decided():
            request_id = self._asks.pop(item_id, None)
            if request_id is not None:
                answered.append((request_id, "accept" if decision.allow else "decline"))
        return answered

    def output(self, params: Mapping[str, Any]) -> list[Frame]:
        item_id, delta = params.get("itemId"), params.get("delta")
        if not isinstance(item_id, str) or item_id not in self._started:
            return []
        if not isinstance(delta, str) or not delta:
            return []
        shown = self._held.setdefault(item_id, HeldLines()).feed(delta)
        return [ToolOutput(id=item_id, text=shown)] if shown else []

    def started(self, item: Mapping[str, Any]) -> list[Frame] | None:
        """The step a command or patch item opens, or None for an item that breaks confinement."""
        item_id = item.get("id")
        if not isinstance(item_id, str) or not item_id:
            return None
        if item_id in self._started:
            return []
        if item.get("type") == FILE_ITEM:
            self._started[item_id] = (SHOWN_FILES, time.monotonic())
            return []
        command = item.get("command")
        shown = redact_secrets(command) if isinstance(command, str) else ""
        self._started[item_id] = (shown, time.monotonic())
        self.commands.started(item_id, shown)
        return [ToolStart(id=item_id, name=bridge_calls.RUN_COMMAND, args={"command": shown})]

    def completed(self, item: Mapping[str, Any]) -> list[Frame] | None:
        frames = self.started(item)
        if frames is None:
            return None
        item_id = str(item.get("id"))
        _shown, began = self._started.pop(item_id)
        if item.get("type") == FILE_ITEM:
            return frames
        rest = self._held.pop(item_id, HeldLines()).flush()
        if rest:
            frames.append(ToolOutput(id=item_id, text=rest))
        exit_code = item.get("exitCode")
        code = exit_code if isinstance(exit_code, int) and not isinstance(exit_code, bool) else None
        ok = item.get("status") == "completed" and code in (0, None)
        self.commands.finished(item_id, ok=ok, exit_code=code)
        output = item.get("aggregatedOutput")
        text = output[-MAX_SHOWN_OUTPUT:] if isinstance(output, str) else ""
        said = f"Exit code {code}.\n{text}" if code is not None else text
        frames.append(
            ToolEnd(
                id=item_id,
                name=bridge_calls.RUN_COMMAND,
                ok=ok,
                result=redact(said),
                duration=round(time.monotonic() - began, 3),
            )
        )
        return frames
