# Partly ported from OpenMausBot (server/testing/fake-claude-cli.ts, fake-codex-login-cli.ts, fake-grok-login-cli.ts), Copyright 2026 Milind Soni and OpenMausBot contributors, Apache License 2.0; changed: ported to Python and adapted.
"""What every engine CLI fake shares. Stdlib only, offline, and never a credential.

Knobs come from ``$HOME/.oa-fake/<cli>.json`` (``USERPROFILE`` on Windows),
because OpenAlgo's child environment is an allowlist and no test variable
reaches a fake through it. ``OA_FAKE_<KNOB>`` variables override the file for
a fake started by hand.

Knobs, all optional:

- ``version``: the version printed by ``--version``.
- ``version_mode``: ``happy`` (default), ``slow`` (sleeps ``sleep`` seconds
  first, 5 by default), ``hang``, ``wrong-program`` (answers as curl),
  ``silent`` (prints nothing) or ``crash`` (exits 3).
- ``status``: what the status command says; per fake.
- ``sleep``: seconds for the slow modes.
- ``login``, ``login_delay``, ``login_grandchild``, ``logout``: the device
  login and sign-out, described in ``fake_device_login.py``.
- ``models``: what ``codex app-server`` answers to ``model/list``; see
  ``fake_codex_app_server.py``.
- ``turn``, ``deltas``, ``tool``, ``args``, ``calls``, ``line``, ``at``: what a
  Claude Code stream-json turn plays; see ``fake_claude.py``. ``turn``,
  ``config``, ``ambient``, ``sandbox`` and ``bridge_start`` also play a Codex
  app-server turn; see ``fake_codex_app_server.py``.

Every call appends one JSON line to ``$HOME/.oa-fake/<cli>-calls.jsonl``: argv,
the environment's variable **names** (never values; the one value kept is
OpenCode's inline configuration, ``config_content``, which OpenAlgo writes and
which holds no secret), cwd, pid, and whether the process leads its own session.

A login or sign-out the fake plays writes ``in`` or ``out`` to
``$HOME/.oa-fake/<cli>-session``; while that file exists it decides what the
status command says, whatever the ``status`` knob holds.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import sys
import time
from collections.abc import Iterator

KNOBS = (
    "own_sandbox",
    "version",
    "version_mode",
    "status",
    "sleep",
    "login",
    "login_delay",
    "login_grandchild",
    "logout",
    "models",
    "turn",
    "deltas",
    "tool",
    "args",
    "calls",
    "line",
    "at",
    "config",
    "ambient",
    "sandbox",
    "bridge_start",
)


def home() -> str:
    """The test's home, where ``.oa-fake`` is. OpenAlgo starts OpenCode 1.x with a
    home of its own and the operator's data folder, ``<home>/.local/share``, as
    ``XDG_DATA_HOME``, and OpenCode 2.x the same; the
    tests set no ``XDG_DATA_HOME`` of their own, and ``APPDATA`` to
    ``<home>/AppData/Roaming``."""
    data, roaming = os.environ.get("XDG_DATA_HOME"), os.environ.get("APPDATA")
    for value in (data, roaming):
        if value:
            found = os.path.dirname(os.path.dirname(value))
            if os.path.isdir(os.path.join(found, ".oa-fake")):
                return found
    if data and os.path.normcase(data).endswith(os.path.normcase(os.path.join(".local", "share"))):
        return os.path.dirname(os.path.dirname(data))
    return os.environ.get("HOME") or os.environ.get("USERPROFILE") or ""


def knob_dir() -> str:
    return os.path.join(home(), ".oa-fake")


def knobs(cli: str) -> dict:
    data: dict = {}
    try:
        with open(os.path.join(knob_dir(), f"{cli}.json"), encoding="utf-8") as handle:
            loaded = json.load(handle)
        if isinstance(loaded, dict):
            data.update(loaded)
    except (OSError, ValueError):
        pass
    for key in KNOBS:
        value = os.environ.get(f"OA_FAKE_{key.upper()}")
        if value is not None:
            data[key] = value
    return data


def record(cli: str, argv: list[str]) -> None:
    folder = knob_dir()
    if not home():
        return
    os.makedirs(folder, exist_ok=True)
    leader = None
    if hasattr(os, "getsid"):
        leader = os.getsid(0) == os.getpid()
    line = {
        "argv": argv,
        "env_names": sorted(os.environ),
        "key_digests": {
            name: hashlib.sha256(value.encode()).hexdigest()
            for name, value in os.environ.items()
            if name.endswith("_API_KEY")
        },
        "config_content": os.environ.get("OPENCODE_CONFIG_CONTENT"),
        "cwd": os.getcwd(),
        "pid": os.getpid(),
        "session_leader": leader,
    }
    append_line(os.path.join(folder, f"{cli}-calls.jsonl"), line)


def append_line(path: str, value: object) -> None:
    """Append one JSON line, whole, even while another fake appends to the same file."""
    with _locked(path + ".lock"), open(path, "a", encoding="utf-8") as handle:
        handle.write(json.dumps(value) + "\n")


@contextlib.contextmanager
def _locked(path: str) -> Iterator[None]:
    # Windows emulates O_APPEND with a seek to the end and then a write, so two
    # processes appending at once can write at the same offset and leave the
    # tail of one line behind the other.
    with open(path, "a+b") as handle:
        if os.name == "nt":
            import msvcrt

            deadline = time.monotonic() + 10
            while True:
                handle.seek(0)
                try:
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                    break
                except OSError:
                    if time.monotonic() > deadline:
                        raise
                    time.sleep(0.005)
            try:
                yield
            finally:
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            fcntl.flock(handle, fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(handle, fcntl.LOCK_UN)


def count(cli: str, name: str) -> int:
    """Increment and return a per-HOME counter, for answers that change by call."""
    os.makedirs(knob_dir(), exist_ok=True)
    path = os.path.join(knob_dir(), f"{cli}-{name}.count")
    try:
        with open(path, encoding="utf-8") as handle:
            current = int(handle.read().strip() or "0")
    except (OSError, ValueError):
        current = 0
    current += 1
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(str(current))
    return current


def session(cli: str) -> str | None:
    """``in`` or ``out`` after a login or sign-out this fake played, else None."""
    try:
        with open(os.path.join(knob_dir(), f"{cli}-session"), encoding="utf-8") as handle:
            value = handle.read().strip()
    except OSError:
        return None
    return value if value in ("in", "out") else None


def set_session(cli: str, value: str) -> None:
    os.makedirs(knob_dir(), exist_ok=True)
    with open(os.path.join(knob_dir(), f"{cli}-session"), "w", encoding="utf-8") as handle:
        handle.write(value)


def out(text: str) -> None:
    sys.stdout.write(text)
    sys.stdout.flush()


def err(text: str) -> None:
    sys.stderr.write(text)
    sys.stderr.flush()


def hang() -> None:
    while True:
        time.sleep(3600)


def script_of(settings: dict) -> list[dict]:
    """The ``script`` knob: each ``{"tool", "args"}`` call a ``bridge-script`` turn makes."""
    script = settings.get("script") or []
    if isinstance(script, str):
        script = json.loads(script)
    return [call for call in script if isinstance(call, dict)]


def report_of(content: list, paths: list[str]) -> str:
    """What a model writes from a tool's last result: each dotted path of its JSON, named.

    ``content`` is the MCP result's content; its first text block holds the JSON.
    """
    text = next((block.get("text", "") for block in content if block.get("type") == "text"), "")
    try:
        found: object = json.loads(text)
    except ValueError:
        return "The tool answered no JSON."
    said = []
    for path in paths:
        value = found
        for key in path.split("."):
            value = value.get(key) if isinstance(value, dict) else None
        said.append(f"{path} {value}")
    return "From the result: " + "; ".join(said) + "."


def answer_version(settings: dict, line: str) -> int:
    """Play the ``--version`` knob. Returns the exit code."""
    mode = settings.get("version_mode", "happy")
    if mode == "slow":
        time.sleep(float(settings.get("sleep", 5)))
    elif mode == "hang":
        hang()
    elif mode == "wrong-program":
        out("curl 8.4.0 (x86_64-pc-linux-gnu) libcurl/8.4.0 OpenSSL/3.0.13\n")
        return 0
    elif mode == "silent":
        return 0
    elif mode == "crash":
        err("fatal: something went wrong\n")
        return 3
    out(line + "\n")
    return 0


def unsupported() -> int:
    err("Unsupported offline fixture command.\n")
    return 2
