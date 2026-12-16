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

import ast
import ctypes
import os
import sys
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
#: SECURITY: codex-cli 0.174.0 on Windows runs a command with no sandbox at all,
#: whatever the turn's ``sandboxPolicy`` says, unless ``windows.sandbox`` is set.
#: ``unelevated`` holds a command's writes to its policy, not its reads;
#: ``elevated`` uses Codex's own sandbox accounts, which an administrator sets up.
WINDOWS_SANDBOX = "windows.sandbox"
UNELEVATED = "unelevated"
ELEVATED = "elevated"
#: ``config/read`` ``layers[].name.type`` of the launch's ``-c`` overrides.
SESSION_LAYER = "sessionFlags"
#: The feature codex-cli 0.174.0 still reads as ``windows.sandbox = "elevated"``
#: when no layer sets ``windows.sandbox``.
LEGACY_ELEVATED = "elevated_windows_sandbox"
ON_WINDOWS = os.name == "nt"
#: SECURITY: the ``reason`` codex-cli 0.174.0 gives when it asks to run a command
#: again outside its sandbox after the sandbox blocked it.
RETRY_UNSANDBOXED = "command failed; retry without sandbox?"
LEFT_SANDBOX = (
    "OpenAlgo declined this command: Codex asked to run it outside its sandbox, or with "
    "more than its sandbox allows. Below Full access a command stays in the sandbox."
)
OUTSIDE_FOLDER = "OpenAlgo declined this command: Codex asked to run it outside the bot's folder."
_LONGEST_PATH = 32_768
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
#: The calls a rules file is made of. SECURITY: a ``.rules`` file is Starlark, a
#: program: codex-cli 0.174.0 ``execpolicy check`` allows for a decision built by
#: an expression, an alias of ``prefix_rule`` or a decision written only in a
#: justification, so a file counts as asking only when OpenAlgo can read every
#: line of it as one of these calls, of literals alone, deciding ``prompt`` or
#: ``forbidden``; anything else counts as a file that allows.
RULE_CALLS = frozenset({"prefix_rule", "network_rule"})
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


def windows_sandbox(policy: CodexPolicy | None, trader: str | None) -> str | None:
    """The ``windows.sandbox`` a turn starts Codex with: on Windows, for a turn whose commands
    run in Codex's sandbox, ``elevated`` when the trader's own configuration chooses it and
    ``unelevated`` otherwise; None elsewhere, at Full access and without commands."""
    if not ON_WINDOWS or policy is None or not policy.sandboxed:
        return None
    return ELEVATED if trader == ELEVATED else UNELEVATED


def _table(value: object) -> Mapping[str, Any]:
    return value if isinstance(value, dict) else {}


def trader_windows_sandbox(layers: object) -> str | None:
    """The ``windows.sandbox`` the trader's own configuration chooses, from ``config/read``
    layers in Codex's order: the first loaded layer, the launch's overrides left out, that
    sets it, else ``elevated`` when the first that sets the legacy feature turns it on."""
    if not isinstance(layers, list):
        return None
    own = [
        _table(layer.get("config"))
        for layer in layers
        if isinstance(layer, dict)
        and not layer.get("disabledReason")
        and _table(layer.get("name")).get("type") != SESSION_LAYER
    ]
    for config in own:
        mode = _table(config.get("windows")).get("sandbox")
        if isinstance(mode, str):
            return mode
    for config in own:
        legacy = _table(config.get("features")).get(LEGACY_ELEVATED)
        if isinstance(legacy, bool):
            return ELEVATED if legacy else None
    return None


LEVELS_BELOW_FULL = "commands at Ask for approval and Approve for me cannot run"
CHOOSE_INSTEAD = "choose Full access for this bot's commands, or turn its commands off"


def sandbox_off(title: str) -> str:
    """Why a turn with commands below Full access did not start: ``title`` did not run, or
    did not report, its own sandbox."""
    return (
        f"{title}'s sandbox is not on for this computer, so {LEVELS_BELOW_FULL}. Update "
        f"{title}, then send the message again; or {CHOOSE_INSTEAD}."
    )


def sandbox_escaped(title: str) -> str:
    """Why a turn with commands below Full access did not start: OpenAlgo's check command
    wrote outside its folder under ``title``'s sandbox."""
    return (
        f"{title}'s sandbox did not hold on this computer: OpenAlgo's check command wrote "
        f"outside its folder, so {LEVELS_BELOW_FULL}. OpenAlgo checks again after each "
        f"{title} update or change of its Windows sandbox; until then {CHOOSE_INSTEAD}."
    )


def sandbox_unproved(title: str) -> str:
    """Why a turn with commands below Full access did not start on Windows: OpenAlgo's check
    of ``title``'s sandbox did not run, and Windows' report of it cannot be trusted."""
    return (
        f"OpenAlgo could not check {title}'s sandbox on this computer, so {LEVELS_BELOW_FULL}. "
        f"Send the message again; if this repeats, update {title}, or {CHOOSE_INSTEAD}."
    )


def leaves_sandbox(params: Mapping[str, Any]) -> bool:
    """Whether a command approval asks to run outside Codex's sandbox, or with more than it
    allows: Codex's retry after its sandbox blocked the command, or more permissions."""
    return (
        params.get("reason") == RETRY_UNSANDBOXED or params.get("additionalPermissions") is not None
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


def _literal(node: ast.expr) -> bool:
    if isinstance(node, ast.Constant):
        return node.value is None or isinstance(node.value, str | int | float | bool)
    if isinstance(node, ast.List | ast.Tuple):
        return all(_literal(item) for item in node.elts)
    if isinstance(node, ast.Dict):
        return all(key is not None and _literal(key) for key in node.keys) and all(
            _literal(item) for item in node.values
        )
    return False


def _asking_rule(statement: ast.stmt) -> bool:
    if not isinstance(statement, ast.Expr) or not isinstance(statement.value, ast.Call):
        return False
    call = statement.value
    if not isinstance(call.func, ast.Name) or call.func.id not in RULE_CALLS or call.args:
        return False
    given = {keyword.arg: keyword.value for keyword in call.keywords}
    if None in given or not all(_literal(value) for value in given.values()):
        return False
    decision = given.get("decision")
    return isinstance(decision, ast.Constant) and decision.value in ASKING_DECISIONS


def asks_only(text: str) -> bool:
    """Whether every statement of a rules file is a rule, of literals alone, that asks or
    refuses. Read, never run; a file that does not parse counts as one that allows."""
    try:
        module = ast.parse(text)
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return False
    return all(_asking_rule(statement) for statement in module.body)


def allowing_rules(home: Path) -> Path | None:
    """The first rules file in ``home`` that may let a command run without asking, or None.

    A file that cannot be read as UTF-8, or is too large to read, counts as one that allows.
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
            text = path.read_bytes().decode("utf-8")
        except (OSError, UnicodeDecodeError):
            return path
        if not asks_only(text):
            return path
    return None


def rules_allow(title: str, path: Path) -> str:
    """Why a turn with commands did not start: ``title`` may run commands unasked by ``path``."""
    return (
        f"{title} has rules in {path} that may run commands without asking, so a command could "
        "skip your approval. Codex saves one there when you choose not to be asked again. "
        'Leave only prefix_rule or network_rule lines with decision="prompt" or '
        'decision="forbidden" in that file, or delete it, then try again.'
    )


def long_path(folder: str) -> str:
    """``folder`` with each 8.3 short name in it spelled out; links are kept.

    codex-cli 0.174.0's Windows sandbox refuses every command whose folder is
    spelled with a short name, such as the ``RUNNER~1`` in the temporary
    folder of an account whose name is longer than 8 characters: it compares
    the folders it is given with its own long spelling of them and stops with
    "cannot enforce split writable root sets directly".
    """
    if sys.platform != "win32":
        return folder
    buffer = ctypes.create_unicode_buffer(_LONGEST_PATH)
    length = ctypes.windll.kernel32.GetLongPathNameW(folder, buffer, len(buffer))
    return buffer.value if 0 < length < len(buffer) else folder


def turn_settings(policy: CodexPolicy, folder: str) -> dict[str, Any]:
    """The ``turn/start`` fields of a turn with commands: the level's policy, in the work
    folder spelled as Codex's sandbox spells it (:func:`long_path`)."""
    folder = long_path(folder)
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


def shown_output(output: object) -> str:
    """The end of a finished command's output that its step and the model get, secrets hidden
    before the cut, so a secret the cut splits shows none of itself."""
    return redact_secrets(output)[-MAX_SHOWN_OUTPUT:] if isinstance(output, str) else ""


class CodexCommands:
    """The commands of one Codex turn. Used on the turn's ``-out`` thread."""

    def __init__(self, commands: EngineCommands) -> None:
        self.commands = commands
        self._asks: dict[str, object] = {}
        self._started: dict[str, tuple[str, float]] = {}
        self._held: dict[str, HeldLines] = {}
        #: The sentence each declined command's step ends with: Codex's reply to an
        #: approval request holds only the decision.
        self._refusals: dict[str, str] = {}

    def asked(self, request_id: object, params: Mapping[str, Any]) -> str | None:
        """The decision to send now, or None while the trader's card waits."""
        item_id, command = params.get("itemId"), params.get("command")
        if not isinstance(item_id, str) or not isinstance(command, str) or not command.strip():
            return "decline"
        declined = None
        if not _inside(self.commands.grant.folder, params.get("cwd")):
            declined = OUTSIDE_FOLDER
        elif leaves_sandbox(params):
            declined = LEFT_SANDBOX
        if declined is not None:
            self.commands.refused(command, item_id)
            self._refusals[item_id] = declined
            return "decline"
        folder = params.get("cwd")
        refusal = self.commands.unfit(item_id, command, folder if isinstance(folder, str) else None)
        if refusal is not None:
            self._refusals[item_id] = refusal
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
        text = shown_output(item.get("aggregatedOutput"))
        said = f"Exit code {code}.\n{text}" if code is not None else text
        refusal = self._refusals.pop(item_id, None)
        if refusal is not None:
            ok, said = False, refusal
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
