"""Discovery finds each engine's CLI where its installer puts it, starts it
directly (never through ``cmd.exe``), refuses a program that answers as
something else, and shows commands that work on the machine running OpenAlgo.

HOME, PATH and the scratch root are the test's own; the CLIs are the offline
fakes in ``test/fixtures/engines``.
"""

from __future__ import annotations

import os
import shlex
import shutil
import subprocess
import sys
import time
from dataclasses import replace
from pathlib import Path

import pytest
from agent_engines_harness import (
    IS_WINDOWS,
    PROVIDER_KEYS,
    SHIMS,
    calls,
    install_fakes,
    isolate,
    launcher,
    sample_env_names,
    set_knobs,
    wait_until,
    write_launcher,
)

from services.agent.engines import discovery, jsonrpc, procs
from services.agent.engines.discovery import (
    CommandContext,
    CommandRefused,
    EngineState,
    command_prompt_forms,
    install_command,
    resolve_command,
    sign_in_command,
    sign_out_command,
    update_command,
)
from services.agent.engines.spec import all_specs, get_spec

POSIX_ONLY = pytest.mark.skipif(IS_WINDOWS, reason="POSIX login shell and permissions")

ROW_KEYS = {
    "kind",
    "title",
    "installed",
    "path",
    "candidates",
    "cli_path",
    "version",
    "outdated",
    "signed_in",
    "sign_in_reported",
    "account",
    "confinement",
    "reason",
    "install_command",
    "install_note",
    "update_command",
    "sandbox_blocked",
    "sign_in_kind",
    "sign_in_command",
    "sign_out_command",
    "command_prompt_forms",
    "docs_url",
    "models",
    "checked_at",
}


@pytest.fixture
def engines(monkeypatch, tmp_path):
    return isolate(monkeypatch, tmp_path)


def norm(path) -> str:
    return os.path.normcase(os.path.normpath(str(path)))


def probe(kind, **kwargs):
    dirs = discovery.build_search_path(login_shell=False)
    return discovery.probe_engine(get_spec(kind), dirs=dirs, **kwargs)


def test_every_engine_is_found_versioned_and_asked_for_its_sign_in(engines):
    set_knobs(engines.home, "codex", status="out")
    states = {spec.kind: probe(spec.kind) for spec in all_specs()}
    assert states.pop("grok_build").installed is False

    assert states["claude_code"].installed is True
    assert states["claude_code"].version == "2.1.300"
    assert states["claude_code"].sign_in.signed_in is True
    assert states["codex"].version == "0.174.0"
    assert states["codex"].sign_in.signed_in is False
    assert states["grok"].version == "1.0.41"
    for kind, state in states.items():
        assert norm(state.path) == norm(launcher(engines.bin, state.path and Path(state.path).stem))
        assert state.argv and not state.outdated, kind


def test_no_env_key_and_no_provider_key_reaches_any_child(monkeypatch, engines):
    for name in sample_env_names() | set(PROVIDER_KEYS):
        monkeypatch.setenv(name, f"leak-{name}")
    for spec in all_specs():
        probe(spec.kind)

    forbidden = sample_env_names() | set(PROVIDER_KEYS)
    for spec in all_specs():
        forbidden |= set(spec.keep_out_env)
    seen = [call for cli in ("claude", "codex", "grok") for call in calls(engines.home, cli)]
    assert len(seen) >= 6
    for call in seen:
        assert not forbidden & {name.upper() for name in call["env_names"]}, call["argv"]


def test_the_harness_starts_only_the_tests_own_launchers(engines):
    """PATH holds only the test's folders, and a program from anywhere else
    (this interpreter included) is refused before it starts."""
    from services.agent.engines import procs

    assert os.environ["PATH"].split(os.pathsep) == [str(engines.bin)]
    with pytest.raises(FileNotFoundError):
        procs.spawn([sys.executable, "-c", "pass"], env={}, cwd=engines.root, purpose="version")
    out = procs.run_probe(
        [sys.executable, "--version"], env={}, cwd=engines.root, timeout=5, purpose="version"
    )

    assert out.error == "not_found"
    assert engines.foreign == [[sys.executable, "-c", "pass"], [sys.executable, "--version"]]
    assert probe("codex").installed is True


def test_a_cli_in_a_known_folder_is_found_off_path(monkeypatch, tmp_path):
    iso = isolate(monkeypatch, tmp_path, fakes=())
    install_fakes(iso.home / ".local" / "bin", ["claude"])

    state = probe("claude_code")

    assert state.installed is True
    assert norm(state.path) == norm(launcher(iso.home / ".local" / "bin", "claude"))


def test_every_copy_is_listed_and_the_first_on_the_path_is_used(monkeypatch, tmp_path):
    second = install_fakes(tmp_path / "second", ["claude"])
    iso = isolate(monkeypatch, tmp_path, fakes=("claude",), extra_path=(second,))

    state = probe("claude_code")

    assert [norm(p) for p in state.candidates] == [
        norm(launcher(iso.bin, "claude")),
        norm(launcher(second, "claude")),
    ]
    assert norm(state.path) == norm(launcher(iso.bin, "claude"))


def test_a_program_answering_as_another_is_refused(monkeypatch, tmp_path):
    iso = isolate(monkeypatch, tmp_path, fakes=())
    write_launcher(iso.bin, "claude", "fake_wrong_program.py")

    state = probe("claude_code")

    assert state.installed is False
    assert state.argv == ()
    assert state.sign_in is None
    assert state.reason.endswith("is not Claude Code: it answered --version as another program.")
    assert [c["argv"] for c in calls(iso.home, "wrong")] == [["--version"]]


def test_a_wrong_program_earlier_on_the_path_is_passed_over(monkeypatch, tmp_path):
    wrong = tmp_path / "wrong"
    write_launcher(wrong, "claude", "fake_wrong_program.py")
    good = install_fakes(tmp_path / "good", ["claude"])
    isolate(monkeypatch, tmp_path, fakes=(), extra_path=(wrong, good))

    state = probe("claude_code")

    assert state.installed is True
    assert norm(state.path) == norm(launcher(good, "claude"))
    assert len(state.candidates) == 2


@pytest.mark.parametrize(("knob", "blocked"), [("blocked", True), ("starts", False)])
def test_on_linux_codex_is_asked_whether_its_own_sandbox_starts(
    engines, monkeypatch, knob, blocked
):
    monkeypatch.setattr(discovery.procs, "IS_LINUX", True)
    set_knobs(engines.home, "codex", own_sandbox=knob)

    codex = probe("codex")

    assert codex.sandbox_blocked is blocked
    assert ["sandbox", "linux", "--", "true"] in [c["argv"] for c in calls(engines.home, "codex")]
    assert probe("claude_code").sandbox_blocked is False
    row = discovery._row(get_spec("codex"), codex, discovery.command_context(remote_client=False))
    assert row["sandbox_blocked"] is blocked


def test_a_codex_older_than_the_sandbox_check_is_not_asked(engines, monkeypatch):
    monkeypatch.setattr(discovery.procs, "IS_LINUX", True)
    set_knobs(engines.home, "codex", own_sandbox="blocked", version="0.173.0")

    codex = probe("codex")

    assert codex.installed is True and codex.version == "0.173.0"
    assert codex.sandbox_blocked is False
    assert all(c["argv"][:1] != ["sandbox"] for c in calls(engines.home, "codex"))


def test_off_linux_no_sandbox_is_asked_for(engines, monkeypatch):
    monkeypatch.setattr(discovery.procs, "IS_LINUX", False)
    set_knobs(engines.home, "codex", own_sandbox="blocked")

    assert probe("codex").sandbox_blocked is False
    assert all(c["argv"][:1] != ["sandbox"] for c in calls(engines.home, "codex"))


REAL_CODEX = os.environ.get("OA_REAL_CODEX")


@pytest.mark.skipif(not REAL_CODEX, reason="CI installs the real Codex in the image for this")
def test_the_real_codex_sandbox_reads_as_it_runs(tmp_path):
    spec = get_spec("codex")
    started = subprocess.run(
        [str(REAL_CODEX), *spec.linux_sandbox_probe], capture_output=True, timeout=60
    )
    env = discovery.procs.child_env(
        spec, "version", search_path=os.environ.get("PATH", ""), tmp_dir=tmp_path
    )
    read = discovery.probe_version(
        spec, [str(REAL_CODEX)], env=env, cwd=tmp_path, path=str(REAL_CODEX)
    )
    assert read.outcome == "ok", read.reason

    blocked = discovery.own_sandbox_blocked(
        spec, [str(REAL_CODEX)], version=read.version, env=env, cwd=tmp_path
    )

    assert blocked is (started.returncode != 0)
    expected = os.environ.get("OA_REAL_CODEX_SANDBOX")
    if expected:
        assert blocked is (expected == "blocked"), started.stderr
    print(f"real Codex sandbox blocked: {blocked}")


REAL_GROK = os.environ.get("OA_REAL_GROK")
#: grok serves ACP on stdin and stdout with `agent stdio`; --permission-mode is a
#: global flag, so it goes first (grok 1.0.x).
GROK_ACP = ("--permission-mode", "default", "agent", "stdio")
ACP_INITIALIZE = {
    "protocolVersion": 1,
    "clientCapabilities": {
        "fs": {"readTextFile": False, "writeTextFile": False},
        "terminal": False,
    },
}


@pytest.mark.skipif(not REAL_GROK, reason="CI installs the real Grok Build in the image for this")
def test_the_real_grok_is_found_where_its_installer_puts_it_and_answers_acp_initialize():
    spec = get_spec("grok")
    state = discovery.probe_engine(spec, dirs=discovery.build_search_path(login_shell=False))

    assert state.installed is True and not state.outdated, state.reason
    assert os.path.realpath(state.path or "") == os.path.realpath(str(REAL_GROK))
    assert state.sign_in is not None and state.sign_in.signed_in is False, state.sign_in

    cwd, tmp = procs.probe_dirs()
    env = procs.child_env(spec, "acp_probe", search_path=os.environ.get("PATH", ""), tmp_dir=tmp)
    piped = procs.Stdio(stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    proc = procs.spawn([*state.argv, *GROK_ACP], env=env, cwd=cwd, purpose="acp_probe", stdio=piped)
    answer: object
    try:
        answer = jsonrpc.Channel(proc, output_cap=1 << 20).request(
            "initialize", ACP_INITIALIZE, deadline=time.monotonic() + 60
        )
    except (jsonrpc.ChannelClosed, jsonrpc.RpcError, TimeoutError) as failed:
        answer = failed
    finally:
        reaped = procs.kill_tree(proc)
        procs.kill_leftover_group(proc)
    said = proc.stderr.read().decode("utf-8", "replace")[-2000:]

    assert reaped, said
    assert isinstance(answer, dict) and answer.get("protocolVersion") == 1, (answer, said)
    with pytest.raises(ProcessLookupError):
        os.killpg(proc.pid, 0)
    print(f"real Grok Build {state.version} answered ACP initialize in {sorted(answer)}")


def test_the_wrong_program_knob_is_refused_too(engines):
    set_knobs(engines.home, "codex", version_mode="wrong-program")
    assert probe("codex").installed is False


def test_a_slow_version_times_out_as_unknown_and_stops_the_search(monkeypatch, tmp_path):
    second = install_fakes(tmp_path / "second", ["claude"])
    iso = isolate(monkeypatch, tmp_path, fakes=("claude",), extra_path=(second,))
    set_knobs(iso.home, "claude", version_mode="slow", sleep=20)
    monkeypatch.setattr(discovery, "VERSION_TIMEOUT_S", 1.0)

    state = probe("claude_code")

    assert state.installed is None
    assert "took longer than 1 seconds" in state.reason
    assert len(calls(iso.home, "claude")) == 1


def test_a_version_that_cannot_be_read_is_not_installed_by_name_only(engines):
    set_knobs(engines.home, "grok", version_mode="crash")
    state = probe("grok")
    assert state.installed is None
    assert "could not report its version" in state.reason


def test_an_old_version_is_outdated_with_an_update_command(engines):
    set_knobs(engines.home, "claude", version="2.1.100")
    state = probe("claude_code")

    assert state.installed is True and state.outdated
    assert "older than 2.1.299" in state.reason


@pytest.mark.parametrize(("version", "outdated"), [("2.1.298", True), ("2.1.299", False)])
def test_claude_code_needs_the_version_that_turns_file_mentions_off(engines, version, outdated):
    set_knobs(engines.home, "claude", version=version)
    state = probe("claude_code")

    assert state.installed is True and state.outdated is outdated


def claude_at(folder: Path, version: str, **knobs: str) -> Path:
    """A Claude Code fake in ``folder`` that answers as ``version``, whatever another copy says."""
    flags = [f"--oa-{name}={value}" for name, value in {"version": version, **knobs}.items()]
    write_launcher(folder, "claude", "fake_claude.py", tuple(flags))
    return launcher(folder, "claude")


def test_a_current_copy_later_on_the_path_wins_over_an_outdated_earlier_one(monkeypatch, tmp_path):
    """An old global copy first on PATH and a current per-user copy after it:
    the current one is used, and the old one stays a candidate."""
    old = claude_at(tmp_path / "global", "1.0.62")
    current = claude_at(tmp_path / "per-user", "2.1.300")
    iso = isolate(monkeypatch, tmp_path, fakes=(), extra_path=(old.parent, current.parent))

    state = probe("claude_code")

    assert norm(state.path) == norm(current)
    assert state.version == "2.1.300" and not state.outdated
    assert state.reason is None
    assert state.sign_in.signed_in is True
    assert [norm(p) for p in state.candidates] == [norm(old), norm(current)]
    asked = [call["argv"] for call in calls(iso.home, "claude")]
    assert asked.count(["--version"]) == 2
    assert asked.count(["auth", "status", "--json"]) == 1


def test_a_copy_is_held_to_the_floor_of_its_own_version(monkeypatch, tmp_path):
    """OpenCode 2.x needs a later 2.x than 1.x needs of 1.x: an older 2.x first on
    the path gives way to a current 2.x after it."""
    older = launcher(install_fakes(tmp_path / "older", ["opencode"]), "opencode")
    current = launcher(install_fakes(tmp_path / "current", ["opencode"]), "opencode")
    iso = isolate(monkeypatch, tmp_path, fakes=(), extra_path=(older.parent, current.parent))
    set_knobs(iso.home, "opencode", version="2.5.1")
    versions = {norm(older): "2.4.0", norm(current): "2.5.1"}

    def answer(spec, argv, *, env, cwd, path):
        return discovery.VersionCheck("ok", version=versions[norm(path)])

    monkeypatch.setattr(discovery, "probe_version", answer)

    state = probe("opencode")

    assert norm(state.path) == norm(current)
    assert state.version == "2.5.1" and not state.outdated and state.reason is None


def test_a_copy_checked_after_a_later_major_reads_its_own_floor(monkeypatch, tmp_path):
    iso = isolate(monkeypatch, tmp_path, fakes=("opencode",))
    set_knobs(iso.home, "opencode", version="1.19.6")
    after_2x = get_spec("opencode").at_version("2.5.1")

    state = discovery.probe_engine(after_2x, dirs=discovery.build_search_path(login_shell=False))

    assert state.version == "1.19.6" and not state.outdated and state.reason is None


def test_when_every_copy_is_outdated_the_first_is_used(monkeypatch, tmp_path):
    first = claude_at(tmp_path / "first", "1.0.62")
    second = claude_at(tmp_path / "second", "2.1.100")
    isolate(monkeypatch, tmp_path, fakes=(), extra_path=(first.parent, second.parent))

    state = probe("claude_code")

    assert norm(state.path) == norm(first)
    assert state.version == "1.0.62" and state.outdated
    assert "older than 2.1.299" in state.reason
    assert len(state.candidates) == 2


def test_an_outdated_copy_before_a_slow_one_is_still_used(monkeypatch, tmp_path):
    """Which copy is used depends on what each answered, not on how long it took:
    the answers are given, so no runner is too slow for the outdated one."""
    old = claude_at(tmp_path / "old", "1.0.62")
    slow = claude_at(tmp_path / "slow", "2.1.300")
    isolate(monkeypatch, tmp_path, fakes=(), extra_path=(old.parent, slow.parent))
    answers = {
        norm(old): discovery.VersionCheck("ok", version="1.0.62"),
        norm(slow): discovery.VersionCheck("timeout", reason="took longer than allowed"),
    }
    asked = []

    def answer(spec, argv, *, env, cwd, path):
        asked.append(norm(path))
        return answers[norm(path)]

    monkeypatch.setattr(discovery, "probe_version", answer)

    state = probe("claude_code")

    assert asked == [norm(old), norm(slow)]
    assert norm(state.path) == norm(old)
    assert state.installed is True and state.outdated


def test_the_copy_in_use_is_updatable_where_this_account_can_write_it(engines):
    state = probe("claude_code")
    assert state.update_in_place is True
    assert discovery.can_update_in_place(Path(state.path)) is True


def _cannot_write_folders() -> bool:
    if sys.platform == "win32":
        return True
    return os.geteuid() == 0


@pytest.fixture
def read_only(tmp_path):
    """Folders made read-only by a test, given back their write bit afterwards."""
    folders: list[Path] = []

    def make(folder: Path) -> Path:
        folder.chmod(0o555)
        folders.append(folder)
        return folder

    yield make
    for folder in folders:
        folder.chmod(0o755)


@pytest.mark.skipif(_cannot_write_folders(), reason="POSIX permissions, not as root")
def test_a_link_into_a_folder_this_account_cannot_write_is_not_updatable(tmp_path, read_only):
    """The shape of a root-owned global npm install: ``bin/claude`` links into
    ``lib/node_modules``. Either folder being read-only is enough."""
    package = tmp_path / "lib" / "node_modules" / "claude-code"
    package.mkdir(parents=True)
    (package / "cli.js").write_text("#!/usr/bin/env node\n", encoding="utf-8")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "claude").symlink_to(package / "cli.js")

    assert discovery.can_update_in_place(bin_dir / "claude") is True
    read_only(package)
    assert discovery.can_update_in_place(bin_dir / "claude") is False


@pytest.mark.skipif(_cannot_write_folders(), reason="POSIX permissions, not as root")
def test_an_outdated_copy_this_account_cannot_write_shows_a_per_user_install(
    monkeypatch, tmp_path, read_only
):
    old = claude_at(tmp_path / "global", "1.0.62")
    iso = isolate(monkeypatch, tmp_path, fakes=(), extra_path=(old.parent,))
    read_only(old.parent)

    state = probe("claude_code")
    rows = {row["kind"]: row for row in refreshed_rows()["engines"]}

    assert norm(state.path) == norm(old) and state.outdated
    assert state.update_in_place is False
    assert f"cannot update the copy at {old}" in state.reason
    assert "install Claude Code for that account, or ask whoever" in state.reason
    saved = probe("claude_code", cli_path=str(old))
    assert "install Claude Code for that account and clear the path saved for it" in saved.reason
    claude = rows["claude_code"]
    ctx = discovery.command_context(remote_client=False)
    assert claude["update_command"] == update_command(
        get_spec("claude_code"), claude["path"], ctx, in_place=False
    )
    assert claude["update_command"].endswith(
        f"npm install -g --prefix {iso.home}/.local @anthropic-ai/claude-code@latest"
    )
    assert " update" not in claude["update_command"]


def test_a_saved_path_replaces_the_search(monkeypatch, tmp_path):
    other = install_fakes(tmp_path / "other", ["claude"])
    iso = isolate(monkeypatch, tmp_path, fakes=("claude",))
    saved = str(launcher(other, "claude"))

    state = probe("claude_code", cli_path=saved)

    assert state.path == saved and state.cli_path == saved
    assert [norm(p) for p in state.candidates] == [norm(launcher(iso.bin, "claude"))]


def test_a_saved_path_that_is_gone_says_so(engines):
    state = probe("claude_code", cli_path=str(engines.root / "gone" / "claude"))
    assert state.installed is False
    assert "no longer points at a program" in state.reason


def test_validate_cli_path_runs_the_version_probe(engines):
    check = discovery.validate_cli_path("claude_code", str(launcher(engines.bin, "claude")))
    assert check.ok and check.version == "2.1.300"
    assert check.message.startswith("Claude Code 2.1.300 found at ")


def test_validate_cli_path_refuses_another_engine_or_a_pasted_line(engines):
    codex = str(launcher(engines.bin, "codex"))
    wrong = discovery.validate_cli_path("claude_code", codex)
    assert not wrong.ok
    assert wrong.message.endswith("is not Claude Code: it answered --version as another program.")

    assert not discovery.validate_cli_path("codex", "npm install -g @openai/codex").ok
    assert "full path" in discovery.validate_cli_path("codex", "codex").message
    assert "is a folder" in discovery.validate_cli_path("codex", str(engines.bin)).message
    missing = discovery.validate_cli_path("codex", str(engines.root / "missing"))
    assert missing.message.startswith("No program was found at ")


def test_validate_cli_path_refuses_an_old_version_politely(engines):
    set_knobs(engines.home, "codex", version="0.100.0")
    check = discovery.validate_cli_path("codex", str(launcher(engines.bin, "codex")))
    assert check.ok
    assert "older than 0.169.0" in check.message


_FILE_EVENTS = {"open", "os.listdir", "os.scandir", "subprocess.Popen", "os.chmod"}
_touches: list[tuple[str, str]] | None = None


def _record_file_events(event, args):
    if _touches is not None and event in _FILE_EVENTS and args:
        _touches.append((event, str(args[0])))


sys.addaudithook(_record_file_events)


@pytest.fixture
def touched(monkeypatch):
    """Every path a file call was made on while the test ran: opens, listings and
    starts through the audit hook, stats through ``os`` and ``pathlib``."""
    global _touches
    seen: list[tuple[str, str]] = []

    def recorder(name, real):
        def call(target, *args, **kwargs):
            seen.append((name, str(target)))
            return real(target, *args, **kwargs)

        return call

    for name in ("exists", "is_file", "is_dir", "stat", "lstat", "resolve", "read_bytes"):
        monkeypatch.setattr(Path, name, recorder(f"Path.{name}", getattr(Path, name)))
    for name in ("stat", "lstat", "access"):
        monkeypatch.setattr(os, name, recorder(f"os.{name}", getattr(os, name)))
    for name in ("exists", "isfile", "isdir", "realpath"):
        monkeypatch.setattr(os.path, name, recorder(f"os.path.{name}", getattr(os.path, name)))
    _touches = seen
    yield seen
    _touches = None


def secret_paths(home: Path, root: Path) -> list[tuple[str, Path]]:
    return [
        ("codex", home / ".codex" / "auth.json"),
        ("codex", home / ".codex" / "codex"),
        ("claude_code", home / ".claude" / ".credentials.json"),
        ("claude_code", home / ".claude" / "claude"),
        ("codex", home / ".grok" / "auth.json"),
        ("codex", root / "custom-codex-home" / "codex"),
        ("claude_code", root / "openalgo" / ".env"),
        ("codex", root / "openalgo" / ".cred2"),
        ("codex", root / "keys" / "token.txt"),
        ("claude_code", home / ".local" / "bin" / ".." / ".." / ".claude" / "claude"),
    ]


def test_a_path_in_a_clis_settings_folder_or_a_secrets_file_is_never_touched(
    monkeypatch, engines, touched
):
    custom = engines.root / "custom-codex-home"
    monkeypatch.setenv("CODEX_HOME", str(custom))
    forbidden = [
        os.path.normcase(str(folder))
        for folder in (
            engines.home / ".codex",
            engines.home / ".claude",
            engines.home / ".grok",
            custom,
            engines.root / "openalgo",
            engines.root / "keys",
        )
    ]

    for kind, path in secret_paths(engines.home, engines.root):
        check = discovery.validate_cli_path(kind, str(path))
        assert not check.ok, path
        assert "not a program" in check.message or "settings folder" in check.message, check
        saved = probe(kind, cli_path=str(path))
        assert saved.installed is False and saved.reason == check.message, saved

    vendor_bin = os.path.normcase(str(engines.home / ".grok" / "bin"))

    def reaches_in(target: str) -> bool:
        where = os.path.normcase(os.path.normpath(target))
        if where == vendor_bin or where.startswith(vendor_bin + os.sep):
            return False
        return any(where == folder or where.startswith(folder + os.sep) for folder in forbidden)

    assert [(call, target) for call, target in touched if reaches_in(target)] == []
    assert engines.foreign == []


def test_a_program_in_its_own_vendor_folder_under_the_settings_folder_is_allowed():
    grok = get_spec("grok")
    home = Path("/home/trader")
    source = {"HOME": str(home), "USERPROFILE": str(home)}

    inside = home / ".grok" / "bin" / "grok"
    assert (
        discovery.program_path_refusal(grok, str(inside), source=source, platform="linux") is None
    )
    escaped = str(home / ".grok" / "bin" / ".." / "config.json")
    refusal = discovery.program_path_refusal(grok, escaped, source=source, platform="linux")
    assert refusal and "settings folder" in refusal
    codex = get_spec("codex")
    assert discovery.program_path_refusal(codex, str(inside), source=source, platform="linux")


def test_windows_takes_only_what_discovery_can_start(engines):
    codex = get_spec("codex")
    for name in ("codex.ps1", "codex.lnk", "codex.txt", "codex.json"):
        refusal = discovery.program_path_refusal(codex, str(engines.root / name), platform="win32")
        assert refusal and "starts only a program or a Node.js script" in refusal, name
    for name in ("codex", "codex.exe", "codex.cmd", "codex.bat", "codex.js", "codex.mjs"):
        assert (
            discovery.program_path_refusal(codex, str(engines.root / name), platform="win32")
            is None
        ), name


def test_search_path_order_drops_relative_and_duplicate_entries(monkeypatch, tmp_path):
    first, second = tmp_path / "first", tmp_path / "second"
    home = tmp_path / "home"
    folders = [home / ".local" / "bin"]
    folders.append(
        home / "AppData" / "Roaming" / "npm" if IS_WINDOWS else home / ".npm-global" / "bin"
    )
    for folder in (first, second, *folders):
        folder.mkdir(parents=True)
    monkeypatch.setattr(discovery, "SYSTEM_FOLDERS", ())
    source = {
        "PATH": os.pathsep.join([str(first), "relative", f'"{second}"', str(first)]),
        "HOME": str(home),
        "USERPROFILE": str(home),
        "APPDATA": str(home / "AppData" / "Roaming"),
    }

    built = discovery.build_search_path(source, login_shell=False)

    expected = [first, second, *(reversed(folders) if IS_WINDOWS else folders)]
    assert [norm(p) for p in built] == [norm(p) for p in expected]


def test_nvm_folders_are_searched_newest_first(monkeypatch, tmp_path):
    for version in ("v18.20.0", "v22.11.0", "v20.1.0"):
        (tmp_path / ".nvm" / "versions" / "node" / version / "bin").mkdir(parents=True)
    monkeypatch.setattr(discovery, "SYSTEM_FOLDERS", ())

    folders = discovery.known_folders(source={"HOME": str(tmp_path)}, platform="linux")
    nvm = [p.parent.name for p in folders if ".nvm" in p.parts]

    assert nvm == ["v22.11.0", "v20.1.0", "v18.20.0"]


def test_the_search_path_is_cached_until_a_rescan(engines, monkeypatch):
    built = discovery.search_path()
    assert discovery.search_path() is built
    extra = engines.root / "later"
    extra.mkdir()
    monkeypatch.setenv("PATH", os.pathsep.join([str(extra), os.environ["PATH"]]))
    assert norm(discovery.search_path(rebuild=True)[0]) == norm(extra)


@POSIX_ONLY
def test_the_login_shell_runs_in_its_own_session_with_the_allowlist(monkeypatch, tmp_path):
    iso = isolate(monkeypatch, tmp_path)
    shell = write_launcher(tmp_path / "shells", "fakesh", "fake_login_shell.py")
    monkeypatch.setenv("SHELL", str(shell))
    monkeypatch.setenv("OPENAI_API_KEY", "leak")
    known = iso.home / ".local" / "bin"
    known.mkdir(parents=True)

    built = discovery.build_search_path()

    assert [norm(p) for p in built] == [
        norm(iso.bin),
        "/opt/fake-login/bin",
        "/usr/bin",
        norm(known),
    ]
    [call] = calls(iso.home, "shell")
    assert call["session_leader"] is True
    assert call["argv"][:3] == ["-l", "-i", "-c"]
    assert "OPENAI_API_KEY" not in call["env_names"]


@POSIX_ONLY
@pytest.mark.parametrize("mode", ["fail", "hang"])
def test_a_failing_or_hanging_login_shell_adds_nothing(monkeypatch, tmp_path, mode):
    iso = isolate(monkeypatch, tmp_path)
    shell = write_launcher(tmp_path / "shells", "fakesh", "fake_login_shell.py")
    monkeypatch.setenv("SHELL", str(shell))
    monkeypatch.setattr(discovery, "LOGIN_SHELL_TIMEOUT_S", 1.0)
    set_knobs(iso.home, "shell", mode=mode)

    assert discovery.login_shell_path() == []


@POSIX_ONLY
def test_noise_around_the_marker_is_ignored(monkeypatch, tmp_path):
    iso = isolate(monkeypatch, tmp_path)
    shell = write_launcher(tmp_path / "shells", "fakesh", "fake_login_shell.py")
    monkeypatch.setenv("SHELL", str(shell))
    set_knobs(iso.home, "shell", mode="noisy", path="/a/bin:/b/bin")

    assert discovery.login_shell_path() == ["/a/bin", "/b/bin"]


@pytest.mark.parametrize("shell", [None, "/usr/sbin/nologin", "/bin/false", "bash"])
def test_the_login_shell_is_skipped_for_service_users(monkeypatch, tmp_path, shell):
    iso = isolate(monkeypatch, tmp_path)
    if shell:
        monkeypatch.setenv("SHELL", shell)

    assert discovery.login_shell_path() == []
    assert calls(iso.home, "shell") == []


def test_windows_skips_the_login_shell(monkeypatch, tmp_path):
    isolate(monkeypatch, tmp_path)
    monkeypatch.setattr(discovery.procs, "IS_WINDOWS", True)
    monkeypatch.setenv("SHELL", str(tmp_path / "anything"))
    assert discovery.login_shell_path() == []


@POSIX_ONLY
def test_a_file_without_the_execute_bit_is_not_a_candidate(tmp_path):
    folder = tmp_path / "bin"
    folder.mkdir()
    (folder / "claude").write_text("#!/bin/sh\n", encoding="utf-8")
    assert discovery.find_candidates(get_spec("claude_code"), [str(folder)]) == []


@POSIX_ONLY
def test_two_links_to_one_program_are_one_candidate(tmp_path):
    real = install_fakes(tmp_path / "real", ["claude"])
    linked = tmp_path / "linked"
    linked.mkdir()
    (linked / "claude").symlink_to(real / "claude")
    found = discovery.find_candidates(get_spec("claude_code"), [str(real), str(linked)])
    assert found == [real / "claude"]


def test_windows_lookup_prefers_pathext_order_over_a_bare_npm_script(tmp_path):
    folder = tmp_path / "npm"
    folder.mkdir()
    for name in ("claude", "claude.cmd", "claude.exe"):
        (folder / name).write_text("x", encoding="utf-8")
    spec = get_spec("claude_code")
    source = {"PATHEXT": ".COM;.EXE;.BAT;.CMD"}

    def found():
        return discovery.find_candidates(spec, [str(folder)], platform="win32", source=source)

    assert found() == [folder / "claude.exe"]
    (folder / "claude.exe").unlink()
    assert found() == [folder / "claude.cmd"]
    (folder / "claude.cmd").unlink()
    assert found() == [folder / "claude"]


def stage(sample: str, folder: Path, name: str | None = None) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / (name or sample)
    shutil.copyfile(SHIMS / sample, target)
    return target


def touch(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"")
    return path


def resolve(shim: Path, *, dirs=(), source=None):
    return resolve_command(shim, dirs=list(dirs), source=source or {}, platform="win32")


def test_an_npm_cmd_shim_runs_its_script_under_node(tmp_path):
    npm = tmp_path / "npm"
    shim = stage("claude.cmd", npm)
    script = touch(npm / "node_modules" / "@anthropic-ai" / "claude-code" / "cli.js")
    node = touch(npm / "node.exe")

    assert [Path(p) for p in resolve(shim)] == [node, script]


def test_an_npm_shim_uses_node_from_the_search_path_when_none_sits_beside_it(tmp_path):
    npm = tmp_path / "npm"
    shim = stage("codex.cmd", npm)
    script = touch(npm / "node_modules" / "@openai" / "codex" / "bin" / "codex.js")
    node = touch(tmp_path / "nodejs" / "node.exe")

    assert [Path(p) for p in resolve(shim, dirs=[str(node.parent)])] == [node, script]


def test_an_npm_shim_without_node_is_refused_with_a_sentence(tmp_path):
    npm = tmp_path / "npm"
    shim = stage("claude.cmd", npm)
    touch(npm / "node_modules" / "@anthropic-ai" / "claude-code" / "cli.js")

    with pytest.raises(CommandRefused) as refused:
        resolve(shim)
    assert "Node.js" in refused.value.sentence


def test_npms_own_entry_shim_form_is_understood(tmp_path):
    folder = tmp_path / "npm"
    shim = stage("npm-entry.cmd", folder)
    script = touch(folder / "node_modules" / "npm" / "bin" / "npm-cli.js")
    node = touch(folder / "node.exe")

    assert [Path(p) for p in resolve(shim)] == [node, script]


def test_a_cmd_wrapping_an_exe_runs_the_exe(tmp_path):
    shim = stage("wrapped-exe.cmd", tmp_path / "bin")
    exe = touch(tmp_path / "lib" / "tool" / "tool.exe")

    assert [Path(p) for p in resolve(shim)] == [exe]


def test_a_powershell_file_shim_is_followed_to_its_sibling_script(tmp_path):
    shim = stage("pwsh-file.cmd", tmp_path / "bin")
    script = stage("pwsh-file.ps1", tmp_path / "bin")
    windows = tmp_path / "Windows"
    powershell = touch(windows / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe")

    argv = resolve(shim, source={"SYSTEMROOT": str(windows)})

    assert norm(argv[0]) == norm(powershell)
    assert argv[1:-1] == ["-NoProfile", "-ExecutionPolicy", "Bypass", "-File"]
    assert norm(argv[-1]) == norm(script)


def test_the_committed_windows_launchers_resolve_the_same_way(tmp_path):
    bin_dir = tmp_path / "bin"
    shim = bin_dir / "claude.cmd"
    bin_dir.mkdir()
    shutil.copyfile(Path(SHIMS).parent / "bin" / "claude.cmd", shim)
    shutil.copyfile(Path(SHIMS).parent / "bin" / "claude.ps1", bin_dir / "claude.ps1")
    windows = tmp_path / "Windows"
    touch(windows / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe")

    argv = resolve(shim, source={"SYSTEMROOT": str(windows)})

    assert norm(argv[-1]) == norm(bin_dir / "claude.ps1")
    assert "-Command" not in argv


def test_a_powershell_shim_with_a_command_switch_is_refused(tmp_path):
    shim = stage("pwsh-command.cmd", tmp_path / "bin")
    stage("pwsh-file.ps1", tmp_path / "bin")
    windows = tmp_path / "Windows"
    touch(windows / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe")

    with pytest.raises(CommandRefused):
        resolve(shim, source={"SYSTEMROOT": str(windows)})


def test_a_powershell_shim_pointing_outside_its_folder_is_refused(tmp_path):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    elsewhere = touch(tmp_path / "elsewhere" / "x.ps1")
    shim = bin_dir / "claude.cmd"
    shim.write_text(
        '@echo off\r\npowershell.exe -NoProfile -File "' + str(elsewhere) + '" %*\r\n',
        encoding="utf-8",
    )
    touch(tmp_path / "ps" / "powershell.exe")

    with pytest.raises(CommandRefused):
        resolve(shim, dirs=[str(tmp_path / "ps")])


def test_an_unknown_shim_is_refused_with_the_sentence(tmp_path):
    shim = stage("unknown.cmd", tmp_path / "bin", "claude.cmd")

    with pytest.raises(CommandRefused) as refused:
        resolve(shim)
    assert refused.value.sentence == (
        "OpenAlgo cannot start this copy of `claude` safely; point it at the program itself."
    )


def test_a_node_shebang_script_runs_under_node_on_windows_and_as_itself_elsewhere(tmp_path):
    script = stage("node-script", tmp_path / "bin", "claude")
    node = touch(tmp_path / "nodejs" / "node.exe")

    assert [Path(p) for p in resolve(script, dirs=[str(node.parent)])] == [node, script]
    assert resolve_command(script, dirs=[], platform="linux") == [str(script)]


def test_an_exe_runs_as_itself(tmp_path):
    exe = touch(tmp_path / "bin" / "codex.exe")
    assert resolve(exe) == [str(exe)]


SERVER = CommandContext("linux", run_as="openalgo", home="/var/python/openalgo-flask/demo/tmp")
PREFIX = "sudo -u openalgo env HOME=/var/python/openalgo-flask/demo/tmp"


def test_server_commands_carry_the_prefix_and_absolute_paths():
    claude, codex, grok = (get_spec(k) for k in ("claude_code", "codex", "grok"))
    path = "/var/python/openalgo-flask/demo/tmp/.local/bin/claude"

    assert install_command(claude, SERVER) == (
        f"{PREFIX} npm install -g --prefix /var/python/openalgo-flask/demo/tmp/.local "
        "@anthropic-ai/claude-code",
        None,
    )
    assert install_command(grok, SERVER) == (
        f"curl -fsSL https://x.ai/cli/install.sh | {PREFIX} bash",
        None,
    )
    assert sign_in_command(claude, path, SERVER) == f"{PREFIX} {path} auth login"
    assert sign_out_command(claude, path, SERVER) == f"{PREFIX} {path} auth logout"
    assert update_command(claude, path, SERVER) == f"{PREFIX} {path} update"
    assert update_command(codex, "/x/codex", SERVER) == (
        f"{PREFIX} npm install -g --prefix /var/python/openalgo-flask/demo/tmp/.local "
        "@openai/codex@latest"
    )
    assert sign_in_command(codex, "/x/codex", SERVER) == f"{PREFIX} /x/codex login --device-auth"


DOCKER = CommandContext("linux", home="/home/appuser", container="openalgo-web")
IN_DOCKER = "docker exec -it openalgo-web"


def test_docker_commands_run_in_the_container_with_installers_that_need_no_node():
    claude, codex, grok = (get_spec(k) for k in ("claude_code", "codex", "grok"))
    claude_path, codex_path = "/home/appuser/.local/bin/claude", "/home/appuser/.local/bin/codex"
    native_codex = f"{IN_DOCKER} sh -c 'curl -fsSL https://chatgpt.com/codex/install.sh | sh'"

    assert install_command(claude, DOCKER) == (
        f"{IN_DOCKER} bash -c 'curl -fsSL https://claude.ai/install.sh | bash'",
        None,
    )
    assert install_command(codex, DOCKER) == (native_codex, None)
    assert install_command(grok, DOCKER) == (
        f"{IN_DOCKER} bash -c 'curl -fsSL https://x.ai/cli/install.sh | bash'",
        None,
    )
    assert sign_in_command(claude, claude_path, DOCKER) == f"{IN_DOCKER} {claude_path} auth login"
    assert sign_out_command(claude, claude_path, DOCKER) == f"{IN_DOCKER} {claude_path} auth logout"
    assert update_command(claude, claude_path, DOCKER) == f"{IN_DOCKER} {claude_path} update"
    assert update_command(codex, codex_path, DOCKER) == native_codex
    assert update_command(claude, claude_path, DOCKER, in_place=False) == (
        f"{IN_DOCKER} bash -c 'curl -fsSL https://claude.ai/install.sh | bash'"
    )
    assert sign_in_command(codex, codex_path, DOCKER) == (
        f"{IN_DOCKER} {codex_path} login --device-auth"
    )
    grok_path = "/home/appuser/.grok/bin/grok"
    assert (
        sign_in_command(grok, grok_path, DOCKER) == f"{IN_DOCKER} {grok_path} login --device-auth"
    )
    assert sign_out_command(grok, grok_path, DOCKER) == f"{IN_DOCKER} {grok_path} logout"


def test_an_engine_whose_vendor_ships_only_through_npm_says_so_in_docker():
    claude = get_spec("claude_code")
    npm_only = replace(claude, install=replace(claude.install, native=None))

    command, note = install_command(npm_only, DOCKER)

    assert command is None
    assert note == "Claude Code installs with Node.js, which OpenAlgo's Docker image does not have."


def test_inside_docker_commands_name_the_container_whoever_reads_them(monkeypatch):
    monkeypatch.setattr(discovery, "in_docker", lambda: True)

    for remote in (False, True):
        ctx = discovery.command_context(remote_client=remote, source={"HOME": "/home/appuser"})
        assert ctx == DOCKER


def test_inside_docker_commands_name_the_container_its_starter_named(monkeypatch):
    monkeypatch.setattr(discovery, "in_docker", lambda: True)
    named = {"HOME": "/home/appuser", discovery.CONTAINER_ENV: "desk-web"}

    ctx = discovery.command_context(remote_client=False, source=named)

    assert ctx == replace(DOCKER, container="desk-web")
    assert install_command(get_spec("codex"), ctx)[0] == (
        "docker exec -it desk-web sh -c 'curl -fsSL https://chatgpt.com/codex/install.sh | sh'"
    )


def test_local_commands_are_the_vendors_own_and_quote_paths():
    claude, grok = get_spec("claude_code"), get_spec("grok")
    local = CommandContext("darwin")

    assert install_command(claude, local) == ("npm install -g @anthropic-ai/claude-code", None)
    assert install_command(grok, local) == ("curl -fsSL https://x.ai/cli/install.sh | bash", None)
    assert sign_in_command(claude, "/Users/a b/.local/bin/claude", local) == (
        "'/Users/a b/.local/bin/claude' auth login"
    )
    assert sign_in_command(claude, None, local) is None


def test_a_copy_this_account_cannot_write_is_updated_by_a_per_user_install():
    """``claude update`` on a root-owned global copy fails for the web user, so
    the update shown is the per-user install at the latest release."""
    claude, codex, grok = (get_spec(k) for k in ("claude_code", "codex", "grok"))
    local = CommandContext("linux", home="/home/trader")
    per_user = "npm install -g --prefix /var/python/openalgo-flask/demo/tmp/.local"

    assert update_command(claude, "/usr/bin/claude", SERVER, in_place=False) == (
        f"{PREFIX} {per_user} @anthropic-ai/claude-code@latest"
    )
    assert update_command(codex, "/usr/bin/codex", SERVER, in_place=False) == (
        f"{PREFIX} {per_user} @openai/codex@latest"
    )
    assert update_command(claude, "/usr/bin/claude", local, in_place=False) == (
        "npm install -g --prefix /home/trader/.local @anthropic-ai/claude-code@latest"
    )
    assert update_command(grok, "/usr/local/bin/grok", local, in_place=False) == (
        "curl -fsSL https://x.ai/cli/install.sh | bash"
    )
    assert update_command(claude, "/usr/bin/claude", local) == "/usr/bin/claude update"
    assert update_command(codex, "/x/codex", local) == "npm install -g @openai/codex@latest"
    assert install_command(claude, local) == ("npm install -g @anthropic-ai/claude-code", None)


WINDOWS_GROK = (
    "OpenAlgo does not support Grok Build on Windows yet. "
    "On this system OpenAlgo offers Claude Code, Codex, OpenCode, Antigravity"
    " and Grok Build SDK."
)


def test_windows_commands_are_written_for_powershell_and_grok_has_none():
    claude, codex, grok = (get_spec(k) for k in ("claude_code", "codex", "grok"))
    windows = CommandContext("win32")

    assert windows.shell == "powershell" and CommandContext("linux").shell == "sh"
    assert install_command(grok, windows) == (None, WINDOWS_GROK)
    assert install_command(claude, windows) == ("npm install -g @anthropic-ai/claude-code", None)
    assert sign_in_command(claude, r"C:\Users\a b\AppData\Roaming\npm\claude.cmd", windows) == (
        r"& 'C:\Users\a b\AppData\Roaming\npm\claude.cmd' auth login"
    )
    assert sign_in_command(codex, r"C:\npm\codex.cmd", windows) == (
        r"& 'C:\npm\codex.cmd' login --device-auth"
    )
    assert sign_out_command(codex, r"C:\Users\O'Brien\npm\codex.cmd", windows) == (
        r"& 'C:\Users\O''Brien\npm\codex.cmd' logout"
    )
    assert sign_in_command(claude, "C:\\Users\\O\u2019Brien\\claude.cmd", windows) == (
        "& 'C:\\Users\\O\u2019\u2019Brien\\claude.cmd' auth login"
    )
    assert update_command(claude, r"C:\npm\claude.cmd", windows) == r"& 'C:\npm\claude.cmd' update"
    assert update_command(grok, None, windows) is None


def program(folder: Path, *names: str) -> Path:
    """Empty files named ``names`` in ``folder``; the first, as the program."""
    folder.mkdir(parents=True, exist_ok=True)
    for name in names:
        (folder / name).write_text("", encoding="utf-8")
    return folder / names[0]


def login_forms(spec, path: str, ctx: CommandContext) -> dict[str, str]:
    state = EngineState(spec.kind, installed=True, path=path)
    forms = command_prompt_forms(spec, state, ctx)
    return {shown: prompt for shown, prompt in forms.items() if shown.endswith(" login")}


def test_a_windows_program_both_shells_run_by_name_from_path_is_shown_by_name(tmp_path):
    claude = get_spec("claude_code")
    exe = program(tmp_path / "bin", "claude.exe")
    ctx = CommandContext("win32", path_env=f"{tmp_path / 'empty'};{exe.parent}")
    state = EngineState("claude_code", installed=True, path=str(exe), update_in_place=True)

    assert sign_in_command(claude, str(exe), ctx) == "claude auth login"
    assert sign_in_command(claude, str(exe), ctx, spoken=True) == "claude auth login"
    assert sign_out_command(claude, str(exe), ctx) == "claude auth logout"
    assert update_command(claude, str(exe), ctx) == "claude update"
    assert command_prompt_forms(claude, state, ctx) == {}


def test_an_npm_program_on_windows_is_shown_for_each_shell(tmp_path):
    """npm writes a .ps1 next to the .cmd, and PowerShell runs that one by the bare name."""
    opencode = get_spec("opencode")
    cmd = program(tmp_path / "npm", "opencode.cmd", "opencode.ps1", "opencode")
    ctx = CommandContext("win32", path_env=str(cmd.parent))
    state = EngineState("opencode", installed=True, path=str(cmd), update_in_place=True)
    powershell, prompt = f"& '{cmd}' auth login", f'"{cmd}" auth login'

    assert sign_in_command(opencode, str(cmd), ctx) == powershell
    assert sign_in_command(opencode, str(cmd), ctx, spoken=True) == (
        f"{powershell} (PowerShell) or {prompt} (Command Prompt)"
    )
    assert command_prompt_forms(opencode, state, ctx) == {
        powershell: prompt,
        f"& '{cmd}' auth logout": f'"{cmd}" auth logout',
        f"& '{cmd}' upgrade": f'"{cmd}" upgrade',
    }


def test_a_sentence_names_powershell_alone_for_a_command_only_it_runs(tmp_path):
    claude = get_spec("claude_code")
    named = program(tmp_path / "bin", "claude.exe")
    ctx = CommandContext("win32", path_env=str(named.parent))
    login = claude.sign_in.terminal_args

    assert discovery.shells_named(ctx, str(named), login) == "PowerShell or Command Prompt"
    assert discovery.shells_named(ctx, str(tmp_path / "x y" / "claude.exe"), login) == (
        "PowerShell or Command Prompt"
    )
    assert discovery.shells_named(ctx, r"C:\100%\claude.exe", login) == "PowerShell"
    assert discovery.shells_named(ctx, None, login) == "PowerShell or Command Prompt"
    assert discovery.shells_named(CommandContext("linux"), "/x/claude", login) == "a terminal"
    assert discovery.shells_named(ctx, str(named), login, own_home=True) == "PowerShell"
    assert discovery.shells_named(CommandContext("linux"), "/x/claude", login, own_home=True) == (
        "a terminal"
    )


def test_the_search_path_is_looked_in_once_per_check(tmp_path, monkeypatch):
    claude = get_spec("claude_code")
    exe = program(tmp_path / "bin", "claude.exe")
    ctx = CommandContext("win32", path_env=str(exe.parent))
    looked: list[str] = []
    real_isfile = discovery.os.path.isfile
    monkeypatch.setattr(
        discovery.os.path, "isfile", lambda path: looked.append(path) or real_isfile(path)
    )
    discovery.reset_state()

    first = sign_in_command(claude, str(exe), ctx)
    after_first = len(looked)
    again = sign_in_command(claude, str(exe), ctx), sign_out_command(claude, str(exe), ctx)

    assert first == "claude auth login" and again == ("claude auth login", "claude auth logout")
    assert after_first > 0 and len(looked) == after_first
    discovery.reset_state()
    sign_in_command(claude, str(exe), ctx)
    assert len(looked) > after_first


def test_a_check_learns_each_program_s_name_so_a_shown_command_looks_at_no_folder(
    tmp_path, monkeypatch
):
    claude = get_spec("claude_code")
    exe = program(tmp_path / "bin", "claude.exe")
    ctx = CommandContext("win32", path_env=str(exe.parent))
    monkeypatch.setattr(discovery, "current_platform", lambda: "win32")
    monkeypatch.setattr(discovery, "command_context", lambda **_: ctx)
    discovery.reset_state()
    discovery._learn_windows_names([EngineState("claude_code", installed=True, path=str(exe))])
    looked: list[str] = []
    monkeypatch.setattr(discovery.os.path, "isfile", lambda path: looked.append(path) or False)

    assert sign_in_command(claude, str(exe), ctx) == "claude auth login"
    assert looked == []


def test_a_network_folder_on_the_search_path_is_never_looked_in(tmp_path, monkeypatch):
    claude = get_spec("claude_code")
    exe = program(tmp_path / "bin", "claude.exe")
    share = r"\\fileserver\tools"
    ctx = CommandContext("win32", path_env=f"{share};{exe.parent}")
    looked: list[str] = []
    real_isfile = discovery.os.path.isfile
    monkeypatch.setattr(
        discovery.os.path, "isfile", lambda path: looked.append(path) or real_isfile(path)
    )
    discovery.reset_state()

    assert sign_in_command(claude, str(exe), ctx) == f"& '{exe}' auth login"
    assert not any(path.startswith(share) for path in looked)


@pytest.mark.parametrize("first", [("claude.exe",), ("claude.ps1",), ()])
def test_a_windows_program_path_does_not_run_by_name_is_shown_for_each_shell(tmp_path, first):
    claude = get_spec("claude_code")
    if first:
        program(tmp_path / "first", *first)
    ours = program(tmp_path / "ours", "claude.exe")
    ctx = CommandContext("win32", path_env=str(tmp_path / "first"))

    assert sign_in_command(claude, str(ours), ctx) == f"& '{ours}' auth login"
    assert login_forms(claude, str(ours), ctx) == {f"& '{ours}' auth login": f'"{ours}" auth login'}


@pytest.mark.parametrize(
    "path",
    [
        r"C:\Users\a b\npm\claude.cmd",
        r"C:\Users\O'Brien\npm\claude.cmd",
        "C:\\Users\\O\u2019Brien\\npm\\claude.cmd",
        r"C:\tools\a`b;c&d(e)@f^g\claude.cmd",
    ],
)
def test_a_command_prompt_form_double_quotes_the_path(path):
    claude = get_spec("claude_code")
    windows = CommandContext("win32")

    assert login_forms(claude, path, windows) == {
        sign_in_command(claude, path, windows): f'"{path}" auth login'
    }


@pytest.mark.parametrize("path", [r"C:\Users\%USERNAME%\npm\claude.cmd", r"C:\a!b\claude.cmd"])
def test_a_path_command_prompt_would_expand_gets_no_command_prompt_form(path):
    """Command Prompt expands %name%, and !name! with delayed expansion on, even
    inside double quotes."""
    claude = get_spec("claude_code")

    assert login_forms(claude, path, CommandContext("win32")) == {}
    assert sign_in_command(claude, path, CommandContext("win32"), spoken=True).startswith("& '")


@pytest.mark.skipif(not IS_WINDOWS, reason="Command Prompt's own parser")
def test_command_prompt_runs_each_form_as_the_program_and_its_arguments(tmp_path):
    """A .cmd of the test's own in each awkward folder writes the arguments it
    was given; no engine runs."""
    claude = get_spec("claude_code")
    root = os.environ.get("SYSTEMROOT", r"C:\Windows")
    cmd_exe = Path(root) / "System32" / "cmd.exe"
    env = {"SYSTEMROOT": root, "WINDIR": root, "PATH": str(Path(root) / "System32")}
    for name in ("a b", "O'Brien", "O\u2019Brien", "a`b;c&d(e)@f^g", "x & echo injected"):
        folder = tmp_path / name
        folder.mkdir()
        script = folder / "claude.cmd"
        script.write_text('@echo %*> "%~dp0args.txt"\r\n', encoding="ascii")
        (prompt,) = login_forms(claude, str(script), CommandContext("win32")).values()

        out = subprocess.run(
            f'"{cmd_exe}" /d /s /c "{prompt}"',
            env=env,
            capture_output=True,
            text=True,
            timeout=60,
        )

        assert out.returncode == 0, (name, out.stdout, out.stderr)
        assert "injected" not in out.stdout, name
        assert (folder / "args.txt").read_text(encoding="ascii").strip() == "auth login", name


def in_own_home(kind: str):
    """``kind``'s spec, its terminal sign-in run in its own home, with switches of its
    own for every child, for its sign-in alone and for its turns alone."""
    base = get_spec(kind)
    return replace(
        base,
        private_home=True,
        sign_in=replace(base.sign_in, terminal_in_own_home=True, logout_args=("logout",)),
        env_switches={
            "*": {"EVERY_CHILD": "1"},
            "login": {"SIGN_IN_ONLY": "a b"},
            "turn": {"TURN_ONLY": "1"},
        },
    )


TRADERS_DATA = "/data/trader"


def set_for(spec, *switches: tuple[str, str]) -> list[tuple[str, str]]:
    """``switches`` and the homes a child of ``spec`` is set, in the order its
    shown commands set them, with the trader's data folder at ``TRADERS_DATA``."""
    own = procs.private_home_path(spec)
    homes = [
        ("HOME", str(own / "home")),
        ("USERPROFILE", str(own / "home")),
        ("XDG_CONFIG_HOME", str(own / "config")),
        ("XDG_DATA_HOME", TRADERS_DATA),
    ]
    return sorted([*switches, *homes])


def test_a_command_shown_in_an_engines_own_home_sets_what_a_child_of_it_gets(monkeypatch):
    monkeypatch.setenv("XDG_DATA_HOME", TRADERS_DATA)
    spec = in_own_home("codex")
    login = set_for(spec, ("EVERY_CHILD", "1"), ("SIGN_IN_ONLY", "a b"))
    logout = set_for(spec, ("EVERY_CHILD", "1"))

    assert sign_in_command(spec, "/x/codex", SERVER) == shlex.join(
        [
            *("sudo", "-u", "openalgo", "env"),
            *(f"{name}={value}" for name, value in login),
            *("/x/codex", "login", "--device-auth"),
        ]
    )
    assert sign_out_command(spec, "/x/codex", DOCKER) == shlex.join(
        [
            *IN_DOCKER.split(),
            "env",
            *(f"{name}={value}" for name, value in logout),
            *("/x/codex", "logout"),
        ]
    )


def test_a_sign_in_in_an_engines_own_home_gets_no_command_prompt_form(tmp_path):
    spec = in_own_home("codex")
    cmd = program(tmp_path / "npm", "codex.cmd", "codex.ps1", "codex")
    ctx = CommandContext("win32", path_env=str(cmd.parent))
    state = EngineState("codex", installed=True, path=str(cmd), update_in_place=True)

    forms = command_prompt_forms(spec, state, ctx)

    assert not any(" login" in shown or " logout" in shown for shown in forms), forms
    assert sign_in_command(spec, str(cmd), ctx).startswith("& { $before0")


def powershell_block(names: list[tuple[str, str]], program: str) -> str:
    kept = "; ".join(f"$before{i} = $env:{name}" for i, (name, _) in enumerate(names))
    quoted = [(name, value.replace("'", "''")) for name, value in names]
    given = "; ".join(f"$env:{name} = '{value}'" for name, value in quoted)
    back = "; ".join(f"$env:{name} = $before{i}" for i, (name, _) in enumerate(names))
    return f"& {{ {kept}; try {{ {given}; {program} }} finally {{ {back} }} }}"


def test_on_windows_a_command_in_an_engines_own_home_sets_its_switches_for_it_alone(
    monkeypatch,
):
    monkeypatch.setenv("XDG_DATA_HOME", TRADERS_DATA)
    spec = in_own_home("codex")
    windows = CommandContext("win32")

    assert sign_in_command(spec, r"C:\npm\codex.cmd", windows) == powershell_block(
        set_for(spec, ("EVERY_CHILD", "1"), ("SIGN_IN_ONLY", "a b")),
        r"& 'C:\npm\codex.cmd' login --device-auth",
    )
    assert sign_out_command(spec, r"C:\npm\codex.cmd", windows) == powershell_block(
        set_for(spec, ("EVERY_CHILD", "1")), r"& 'C:\npm\codex.cmd' logout"
    )


AWKWARD_WINDOWS_PATHS = (
    r"C:\Users\a b\AppData\Roaming\npm\claude.cmd",
    r"C:\Users\O'Brien\npm\claude.cmd",
    "C:\\Users\\O\u2019Brien\\npm\\claude.cmd",
    r"C:\Users\$env:USERNAME\npm\claude.cmd",
    r"C:\tools\a`b;c&d(e)@f\claude.cmd",
    r"C:\Program Files\nodejs\claude.cmd",
)

# Windows PowerShell 5.1 finds a cmdlet that is not loaded yet by reading the
# modules on PSModulePath, Program Files first, and a CI image holds hundreds
# there; a module-qualified name loads only that module.
POWERSHELL_PARSE = r"""
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$commands = $env:OA_TEST_COMMANDS | Microsoft.PowerShell.Utility\ConvertFrom-Json
$out = foreach ($command in $commands) {
    $tokens = $null
    $errors = $null
    $ast = [System.Management.Automation.Language.Parser]::ParseInput(
        $command, [ref]$tokens, [ref]$errors)
    $element = $ast.EndBlock.Statements[0].PipelineElements[0]
    [pscustomobject]@{
        errors = @($errors).Count
        operator = [string]$element.InvocationOperator
        words = @($element.CommandElements | ForEach-Object { [string]$_.Value })
    }
}
Microsoft.PowerShell.Utility\ConvertTo-Json -InputObject @($out) -Depth 4 -Compress
"""


@pytest.mark.skipif(not IS_WINDOWS, reason="Windows PowerShell's own parser")
def test_powershell_reads_each_windows_command_as_the_program_and_its_arguments():
    """Only parsed by PowerShell, never run: each line is the call operator, the
    exact path and the arguments, however the path is spelled."""
    import json

    claude = get_spec("claude_code")
    windows = CommandContext("win32")
    commands = [sign_in_command(claude, path, windows) for path in AWKWARD_WINDOWS_PATHS]
    root = os.environ.get("SYSTEMROOT", r"C:\Windows")
    powershell = Path(root) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    env = {
        "SYSTEMROOT": root,
        "WINDIR": root,
        "TEMP": os.environ.get("TEMP", ""),
        "OA_TEST_COMMANDS": json.dumps(commands),
    }

    out = subprocess.run(
        [str(powershell), "-NoProfile", "-NonInteractive", "-Command", POWERSHELL_PARSE],
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=60,
    )

    assert out.returncode == 0, out.stderr
    parsed = json.loads(out.stdout)
    for path, line in zip(AWKWARD_WINDOWS_PATHS, parsed, strict=True):
        assert line["errors"] == 0, (path, line)
        assert line["operator"] == "Ampersand", (path, line)
        assert line["words"] == [path, "auth", "login"], (path, line)


def test_grok_is_not_looked_for_or_started_on_windows(monkeypatch, engines):
    monkeypatch.setattr(discovery, "current_platform", lambda: "win32")
    grok = get_spec("grok")

    refreshed_rows()
    state = discovery.current_state("grok")
    check = discovery.validate_cli_path("grok", str(launcher(engines.bin, "grok")))

    assert state is not None
    assert grok.folders_for("win32") == ()
    assert not any(".grok" in str(folder) for folder in discovery.known_folders(platform="win32"))
    assert state.available is False and state.installed is None
    assert state.reason == WINDOWS_GROK
    assert not check.ok and check.message == WINDOWS_GROK
    assert calls(engines.home, "grok") == []


def test_the_server_prefix_applies_off_the_keyboard():
    if sys.platform == "win32":
        pytest.skip("POSIX accounts")
    import pwd

    entry = pwd.getpwuid(os.getuid())
    at_desk = {"HOME": entry.pw_dir, "USER": entry.pw_name}

    local = discovery.command_context(remote_client=False, source=at_desk)
    assert (local.run_as, local.home) == (None, entry.pw_dir)
    remote = discovery.command_context(remote_client=True, source=at_desk)
    assert (remote.run_as, remote.home) == (entry.pw_name, entry.pw_dir)
    service = discovery.command_context(
        remote_client=False, source={**at_desk, "INVOCATION_ID": "1"}
    )
    assert service.run_as == entry.pw_name
    install_sh = discovery.command_context(
        remote_client=False, source={**at_desk, "HOME": "/var/python/openalgo-flask/x/tmp"}
    )
    assert install_sh.home == "/var/python/openalgo-flask/x/tmp"


@pytest.mark.skipif(not IS_WINDOWS, reason="Windows has no server prefix")
def test_windows_never_gets_the_server_prefix():
    assert discovery.command_context(remote_client=True).run_as is None


def refreshed_rows(**kwargs):
    discovery.request_refresh(kwargs.get("cli_paths"))
    assert wait_until(lambda: not discovery.engine_rows(**kwargs)["refreshing"], timeout=60)
    return discovery.engine_rows(**kwargs)


def test_engine_rows_shape_and_values(engines):
    set_knobs(engines.home, "codex", status="out")
    set_knobs(engines.home, "claude", version="2.1.100", status="email")

    data = refreshed_rows()

    assert "available" not in data and data["checked_at"].endswith("Z")
    rows = {row["kind"]: row for row in data["engines"]}
    assert [row["kind"] for row in data["engines"]] == [
        "claude_code",
        "codex",
        "grok",
        "opencode",
        "antigravity",
        "grok_build",
    ]
    for row in rows.values():
        assert set(row) == ROW_KEYS
        assert row["confinement"] == "untested"
    claude, codex = rows["claude_code"], rows["codex"]
    ctx = discovery.command_context(remote_client=False)
    assert claude["installed"] is True and claude["outdated"] is True
    assert claude["update_command"] == update_command(get_spec("claude_code"), claude["path"], ctx)
    assert claude["update_command"].endswith(" update")
    assert claude["signed_in"] is True and claude["account"]["email"] == "alice@example.com"
    assert claude["sign_in_kind"] == "terminal"
    assert claude["sign_in_command"].endswith(" auth login")
    assert claude["path"] in claude["sign_in_command"]
    assert codex["signed_in"] is False and codex["sign_in_kind"] == "device"
    assert codex["sign_out_command"].endswith(" logout")
    assert codex["install_command"] == install_command(get_spec("codex"), ctx)[0]


def test_engine_rows_never_wait_on_a_probe(engines):
    set_knobs(engines.home, "claude", version_mode="slow", sleep=3)
    import time

    started = time.monotonic()
    first = discovery.engine_rows()
    assert time.monotonic() - started < 1
    assert first["refreshing"] is True
    assert all(row["installed"] is None for row in first["engines"])
    assert wait_until(lambda: not discovery.engine_rows()["refreshing"], timeout=60)


def test_engine_rows_with_a_missing_cli(monkeypatch, tmp_path):
    isolate(monkeypatch, tmp_path, fakes=("claude",))
    rows = {row["kind"]: row for row in refreshed_rows()["engines"]}

    assert rows["codex"]["installed"] is False
    assert rows["codex"]["install_command"]
    assert rows["codex"]["sign_in_command"] is None


def test_inside_docker_the_engines_are_found_and_checked_as_anywhere(monkeypatch, engines):
    monkeypatch.setattr(discovery, "in_docker", lambda: True)
    data = refreshed_rows()

    rows = {row["kind"]: row for row in data["engines"]}
    for kind in ("claude_code", "codex"):
        assert rows[kind]["installed"] is True, rows[kind]
        assert rows[kind]["reason"] is None
        assert rows[kind]["install_command"].startswith(f"{IN_DOCKER} ")
        assert rows[kind]["sign_in_command"].startswith(f"{IN_DOCKER} ")
    assert calls(engines.home, "claude") and calls(engines.home, "codex")


def test_resolved_state_for_the_device_login(engines):
    refreshed_rows()
    state = discovery.current_state("codex")

    assert state is not None
    assert state.installed is True and state.argv
    out = subprocess.run(
        [*state.argv, "--version"],
        env=discovery.env_for(get_spec("codex"), "version", tmp_dir=None),
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert out.stdout.strip() == "codex-cli 0.174.0"
