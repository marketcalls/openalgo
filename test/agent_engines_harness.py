"""Shared set-up for the agent engine tests: an isolated HOME, PATH and scratch root,
and the offline CLI fakes from ``test/fixtures/engines`` installed under their
real names.

No test here runs a real vendor CLI or touches the real profile: HOME,
USERPROFILE, APPDATA and LOCALAPPDATA all point into the test's own folder,
``PATH`` holds only the fakes and the Python that runs them, and the system
install folders are switched off.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import stat
import sys
from dataclasses import dataclass
from pathlib import Path

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "engines"
BIN = FIXTURES / "bin"
SHIMS = FIXTURES / "shims"
FAKE_NAMES = ("claude", "codex", "grok")
IS_WINDOWS = os.name == "nt"

_FAKE_SCRIPTS = {
    "claude": ("fake_claude.py", ()),
    "codex": ("fake_codex_app_server.py", ()),
    "grok": ("fake_acp_agent.py", ("--oa-profile=grok",)),
}


def write_launcher(bin_dir: Path, name: str, script: str, args: tuple[str, ...] = ()) -> Path:
    """A launcher called ``name`` in ``bin_dir`` that runs a fixture script with this
    interpreter: an ``sh`` script on POSIX, a ``.cmd`` and ``.ps1`` pair on Windows,
    in the same shape as the committed ``bin/`` launchers."""
    bin_dir.mkdir(parents=True, exist_ok=True)
    target = FIXTURES / script
    if IS_WINDOWS:
        cmd = (BIN / "claude.cmd").read_bytes().replace(b"claude.ps1", f"{name}.ps1".encode())
        (bin_dir / f"{name}.cmd").write_bytes(cmd)
        quoted = " ".join([f"'{sys.executable}'", f"'{target}'", *(f"'{a}'" for a in args)])
        (bin_dir / f"{name}.ps1").write_text(
            f"& {quoted} @args\r\nexit $LASTEXITCODE\r\n", encoding="utf-8"
        )
        return bin_dir / f"{name}.cmd"
    words = shlex.join([sys.executable, str(target), *args])
    path = bin_dir / name
    path.write_text(f'#!/bin/sh\nexec {words} "$@"\n', encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return path


def install_fakes(bin_dir: Path, names=FAKE_NAMES) -> Path:
    """Launchers for the engine fakes in ``names``, so a test controls which CLIs exist."""
    for name in names:
        script, args = _FAKE_SCRIPTS[name]
        write_launcher(bin_dir, name, script, args)
    return bin_dir


def launcher(bin_dir: Path, name: str) -> Path:
    """The file discovery should find for ``name`` in ``bin_dir``."""
    return bin_dir / (f"{name}.cmd" if IS_WINDOWS else name)


def set_knobs(home: Path, cli: str, **knobs) -> None:
    folder = home / ".oa-fake"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{cli}.json").write_text(json.dumps(knobs), encoding="utf-8")


def calls(home: Path, cli: str) -> list[dict]:
    path = home / ".oa-fake" / f"{cli}-calls.jsonl"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


def sample_env_names() -> set[str]:
    """Every key name ``.sample.env`` defines. Names only; no value is read."""
    sample = Path(__file__).resolve().parent.parent / ".sample.env"
    names = set()
    for line in sample.read_text(encoding="utf-8").splitlines():
        match = re.match(r"\s*([A-Za-z_][A-Za-z0-9_]*)\s*=", line)
        if match:
            names.add(match.group(1))
    return names


#: Provider keys and switches no child may see, whatever the engine.
PROVIDER_KEYS = (
    "ANTHROPIC_API_KEY",
    "ANTHROPIC_AUTH_TOKEN",
    "CLAUDE_CODE_OAUTH_TOKEN",
    "CLAUDE_CODE_USE_BEDROCK",
    "OPENAI_API_KEY",
    "CODEX_API_KEY",
    "OPENAI_BASE_URL",
    "XAI_API_KEY",
    "AWS_SECRET_ACCESS_KEY",
)


@dataclass
class Isolated:
    root: Path
    home: Path
    bin: Path
    scratch: Path


def isolate(
    monkeypatch, tmp_path: Path, *, fakes=FAKE_NAMES, extra_path: tuple[Path, ...] = ()
) -> Isolated:
    """Point every home and search variable into ``tmp_path`` and reset discovery."""
    from services.agent.engines import discovery, procs

    home = tmp_path / "home"
    home.mkdir()
    bin_dir = install_fakes(tmp_path / "bin", fakes)
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    for name in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(name, str(home))
    monkeypatch.setenv("APPDATA", str(home / "AppData" / "Roaming"))
    monkeypatch.setenv("LOCALAPPDATA", str(home / "AppData" / "Local"))
    for name in ("SHELL", "CLAUDE_CONFIG_DIR", "CODEX_HOME", "GROK_HOME", "INVOCATION_ID"):
        monkeypatch.delenv(name, raising=False)
    path = [str(bin_dir), *(str(p) for p in extra_path), str(Path(sys.executable).parent)]
    monkeypatch.setenv("PATH", os.pathsep.join(path))
    monkeypatch.setattr(discovery, "SYSTEM_FOLDERS", ())
    monkeypatch.setattr(procs, "SCRATCH_BASE", scratch)
    discovery.reset_state()
    return Isolated(root=tmp_path, home=home, bin=bin_dir, scratch=scratch)


def wait_until(predicate, timeout: float = 30.0, poll: float = 0.05) -> bool:
    import time

    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(poll)
    return bool(predicate())
