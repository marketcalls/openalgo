"""Every engine child gets its environment from one allowlist, runs in a private
folder, and is bounded in time, output and lifetime.

No vendor CLI runs here: the children are this interpreter running a line of
Python, and every folder is under the test's own ``tmp_path``.
"""

from __future__ import annotations

import os
import stat
import sys
import threading
import time
import weakref
from pathlib import Path
from types import SimpleNamespace
from typing import IO

import pytest
from agent_engines_harness import (
    PROVIDER_KEYS,
    STRANGER_SID,
    SYSTEM_SID,
    access_entries,
    let_in,
    lists_out_of_reach,
    my_sid,
    sample_env_names,
    take_from_parent,
    wait_until,
)

from services.agent.engines import instance, procs, win_access
from services.agent.engines.procs import (
    BASE_ENV_NAMES,
    PENDING_KEYRING_ENV_NAMES,
    PROXY_ENV_NAMES,
    TMP_ENV_NAMES,
    ArgvRefused,
    BoundedBuffer,
    ProbeCapture,
    ProbeWorker,
    ScratchRootError,
    check_argv,
    child_env,
    kill_tree,
    run_probe,
)
from services.agent.engines.spec import PURPOSES, all_specs, get_spec

POSIX_ONLY = pytest.mark.skipif(os.name == "nt", reason="POSIX scratch root and signals")
WINDOWS_ONLY = pytest.mark.skipif(os.name != "nt", reason="Windows process tree")


@pytest.fixture(autouse=True)
def install_name(monkeypatch):
    """The name an install keeps in its database, which these tests run without."""
    monkeypatch.setattr(instance, "_known", "0123456789ab")


def posix_uid() -> int:
    """This process's uid, for the tests of the POSIX scratch root."""
    if sys.platform == "win32":
        pytest.skip("POSIX user ids")
    return os.getuid()


def leaky_source(tmp_path: Path) -> dict[str, str]:
    """Every ``.sample.env`` name and every provider key set, plus a normal user's
    variables, as ``os.environ`` holds them once OpenAlgo has loaded ``.env``."""
    source = {name: f"secret-{name}" for name in sample_env_names()}
    source.update({name: f"secret-{name}" for name in PROVIDER_KEYS})
    for spec in all_specs():
        source.update({name: f"secret-{name}" for name in spec.keep_out_env})
    source.update(
        HOME=str(tmp_path / "home"),
        USERPROFILE=str(tmp_path / "home"),
        LANG="en_US.UTF-8",
        LC_ALL="en_US.UTF-8",
        HTTPS_PROXY="http://proxy.example:3128",
        TMPDIR="/somewhere/shared",
        PATH="/usr/bin",
        PYTHONPATH="/leak",
        SYSTEMROOT="C:\\Windows",
    )
    return source


def allowed_names(spec) -> set[str]:
    names = {*BASE_ENV_NAMES, *PROXY_ENV_NAMES, *TMP_ENV_NAMES, "PATH"}
    if spec is not None:
        if spec.home_env:
            names.add(spec.home_env)
        for switches in spec.env_switches.values():
            names.update(switches)
        names.update(spec.private_paths)
    return {name.upper() for name in names}


@pytest.mark.parametrize("kind", [spec.kind for spec in all_specs()])
@pytest.mark.parametrize("purpose", PURPOSES)
def test_child_env_is_an_allowlist_for_every_engine_and_purpose(tmp_path, kind, purpose):
    spec = get_spec(kind)
    source = leaky_source(tmp_path)
    env = child_env(spec, purpose, search_path="/engines/bin", tmp_dir=tmp_path, source=source)

    leaked = {name for name in env if not name.upper().startswith("LC_")}
    leaked -= allowed_names(spec)
    assert leaked == set()
    assert not set(env) & sample_env_names()
    assert not set(env) & set(PROVIDER_KEYS)
    assert not set(env) & set(spec.keep_out_env)
    assert all(not value.startswith("secret-") for value in env.values())
    assert env["PATH"] == "/engines/bin"
    assert {env[name] for name in TMP_ENV_NAMES} == {str(tmp_path)}
    assert env["LC_ALL"] == "en_US.UTF-8"
    assert env.get("HTTPS_PROXY") == "http://proxy.example:3128"
    assert "PYTHONPATH" not in env


@pytest.mark.parametrize("kind", [None, *(spec.kind for spec in all_specs())])
@pytest.mark.parametrize("purpose", [*PURPOSES, "kill"])
def test_keyring_variables_stay_out_until_a_keyring_sign_in_is_checked(tmp_path, kind, purpose):
    """Known open risk, pinned: these join the allowlist only after the real-CLI
    smoke run with a keyring-backed sign-in on Linux and macOS."""
    if kind is None and purpose not in ("path_probe", "kill"):
        pytest.skip("only the path probe and the tree kill start without an engine")
    source = leaky_source(tmp_path)
    source.update({name: f"/keyring/{name}" for name in PENDING_KEYRING_ENV_NAMES})
    spec = get_spec(kind) if kind else None

    env = child_env(spec, purpose, search_path="/engines/bin", tmp_dir=tmp_path, source=source)

    assert not {name.upper() for name in env} & set(PENDING_KEYRING_ENV_NAMES)


@pytest.mark.parametrize("purpose", ["path_probe", "kill"])
def test_child_env_without_an_engine_still_keeps_every_key_out(tmp_path, purpose):
    env = child_env(None, purpose, search_path="/bin", tmp_dir=None, source=leaky_source(tmp_path))

    assert {name.upper() for name in env} <= allowed_names(None) | {"LC_ALL"}
    assert not set(env) & set(TMP_ENV_NAMES)


@pytest.mark.parametrize("kind", [spec.kind for spec in all_specs()])
def test_status_and_acp_probes_get_exactly_the_turn_environment(tmp_path, kind):
    spec = get_spec(kind)
    source = leaky_source(tmp_path)

    def env(purpose):
        return child_env(spec, purpose, search_path="/p", tmp_dir=tmp_path, source=source)

    assert env("status") == env("turn")
    assert env("acp_probe") == env("turn")


def test_claude_turn_switches_reach_status_but_not_version(tmp_path):
    spec = get_spec("claude_code")
    source = leaky_source(tmp_path)
    status = child_env(spec, "status", search_path="/p", tmp_dir=None, source=source)
    version = child_env(spec, "version", search_path="/p", tmp_dir=None, source=source)

    assert status["CLAUDE_CODE_DISABLE_BACKGROUND_TASKS"] == "1"
    assert status["DISABLE_AUTOUPDATER"] == "1"
    assert "CLAUDE_CODE_DISABLE_BACKGROUND_TASKS" not in version
    assert version["DISABLE_AUTOUPDATER"] == "1"


def test_each_engine_keeps_its_own_config_home_and_no_other(tmp_path):
    source = {
        "CLAUDE_CONFIG_DIR": "/cfg/claude",
        "CODEX_HOME": "/cfg/codex",
        "GROK_HOME": "/cfg/grok",
    }
    claude = child_env(get_spec("claude_code"), "turn", search_path="", tmp_dir=None, source=source)
    codex = child_env(get_spec("codex"), "turn", search_path="", tmp_dir=None, source=source)

    assert claude.get("CLAUDE_CONFIG_DIR") == "/cfg/claude"
    assert "CODEX_HOME" not in claude and "GROK_HOME" not in claude
    assert codex.get("CODEX_HOME") == "/cfg/codex"
    assert "CLAUDE_CONFIG_DIR" not in codex


def test_child_env_matches_windows_names_whatever_their_case(monkeypatch):
    monkeypatch.setattr(procs, "IS_WINDOWS", True)
    source = {"SystemRoot": "C:\\Windows", "UserProfile": "C:\\Users\\a", "Openai_Api_Key": "x"}
    env = child_env(get_spec("codex"), "turn", search_path="C:\\bin", tmp_dir=None, source=source)

    assert env["SYSTEMROOT"] == "C:\\Windows"
    assert env["USERPROFILE"] == "C:\\Users\\a"
    assert not any(name.upper() == "OPENAI_API_KEY" for name in env)


def test_child_env_refuses_an_unknown_purpose_or_a_missing_spec():
    with pytest.raises(ValueError):
        child_env(get_spec("codex"), "shell", search_path="", tmp_dir=None, source={})
    with pytest.raises(ValueError):
        child_env(None, "version", search_path="", tmp_dir=None, source={})


@POSIX_ONLY
def test_scratch_root_is_under_tmp_whatever_home_install_sh_sets(monkeypatch):
    monkeypatch.setattr(procs, "SCRATCH_BASE", None)
    systemd = {"HOME": "/var/python/openalgo-flask/demo/openalgo/tmp", "TMPDIR": "/x"}

    assert procs.scratch_root_path(systemd) == Path(f"/tmp/openalgo-engines-{posix_uid()}")


def test_windows_scratch_root_is_in_the_local_profile(monkeypatch):
    monkeypatch.setattr(procs, "IS_WINDOWS", True)
    monkeypatch.setattr(procs, "SCRATCH_BASE", None)
    local = {"LOCALAPPDATA": "C:/Users/a/AppData/Local", "TEMP": "C:/Windows/Temp"}
    profile_only = {"USERPROFILE": "C:/Users/a"}

    assert procs.scratch_root_path(local) == Path("C:/Users/a/AppData/Local/OpenAlgo/engines")
    assert procs.scratch_root_path(profile_only) == Path(
        "C:/Users/a/AppData/Local/OpenAlgo/engines"
    )


def kept(kind: str = "opencode"):
    """A ``private_home`` spec whose home is kept: one such spec in all but the flag."""
    import dataclasses

    return dataclasses.replace(get_spec(kind), kind=f"{kind}kept", private_home_kept=True)


def test_a_kept_private_home_needs_a_private_home():
    import dataclasses

    with pytest.raises(ValueError, match="kept"):
        dataclasses.replace(get_spec("codex"), private_home_kept=True)


@POSIX_ONLY
def test_a_kept_private_home_is_in_the_operators_home_not_tmp(monkeypatch, tmp_path):
    monkeypatch.setattr(procs, "SCRATCH_BASE", tmp_path / "base")
    source = {"HOME": str(tmp_path / "home"), "PATH": "/usr/bin"}
    folder = tmp_path / "home" / ".local" / "state" / "openalgo" / "engines" / "home-opencodekept"

    env = child_env(kept(), "turn", search_path="/usr/bin", tmp_dir=None, source=source)

    assert procs.private_home_path(kept(), source) == folder
    assert env["HOME"] == str(folder / "home") and env["XDG_CONFIG_HOME"] == str(folder / "config")
    for made in (folder.parent, folder, folder / "home", folder / "config"):
        assert stat.S_IMODE(os.lstat(made).st_mode) == 0o700, made
        assert os.lstat(made).st_uid == os.getuid()
    assert not (tmp_path / "base").exists()


@POSIX_ONLY
def test_a_kept_private_home_open_to_others_is_refused(monkeypatch, tmp_path):
    source = {"HOME": str(tmp_path / "home"), "PATH": "/usr/bin"}
    folder = procs.private_home_path(kept(), source)
    folder.mkdir(parents=True, mode=0o755)
    os.chmod(folder, 0o755)

    with pytest.raises(ScratchRootError, match="open to other users"):
        child_env(kept(), "turn", search_path="/usr/bin", tmp_dir=None, source=source)


@POSIX_ONLY
def test_a_kept_private_home_owned_by_another_uid_is_refused(monkeypatch, tmp_path):
    source = {"HOME": str(tmp_path / "home"), "PATH": "/usr/bin"}
    folder = procs.private_home_path(kept(), source)
    folder.mkdir(parents=True, mode=0o700)
    os.chmod(folder.parent, 0o700)
    os.chmod(folder, 0o700)
    other = posix_uid() + 1
    monkeypatch.setattr(procs.os, "getuid", lambda: other)

    with pytest.raises(ScratchRootError, match="belongs to another user"):
        child_env(kept(), "turn", search_path="/usr/bin", tmp_dir=None, source=source)


@POSIX_ONLY
def test_a_linked_kept_private_home_is_refused(monkeypatch, tmp_path):
    source = {"HOME": str(tmp_path / "home"), "PATH": "/usr/bin"}
    folder = procs.private_home_path(kept(), source)
    folder.parent.mkdir(parents=True, mode=0o700)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir(mode=0o700)
    folder.symlink_to(elsewhere)

    with pytest.raises(ScratchRootError, match="link"):
        child_env(kept(), "turn", search_path="/usr/bin", tmp_dir=None, source=source)


def test_on_windows_a_kept_private_home_stays_under_the_scratch_root(monkeypatch, tmp_path):
    monkeypatch.setattr(procs, "IS_WINDOWS", True)
    monkeypatch.setattr(procs, "SCRATCH_BASE", None)
    source = {"LOCALAPPDATA": "C:/Users/a/AppData/Local", "USERPROFILE": "C:/Users/a"}

    assert procs.private_home_path(kept(), source) == Path(
        "C:/Users/a/AppData/Local/OpenAlgo/engines/home-opencodekept"
    )


@POSIX_ONLY
def test_opencodes_private_home_and_paths_are_kept_in_the_operators_home(monkeypatch, tmp_path):
    monkeypatch.setattr(procs, "SCRATCH_BASE", tmp_path / "base")
    source = {"HOME": str(tmp_path / "home"), "PATH": "/usr/bin"}
    own = tmp_path / "home" / ".local" / "state" / "openalgo" / "engines" / "home-opencode"

    env = child_env(
        get_spec("opencode"), "turn", search_path="/usr/bin", tmp_dir=None, source=source
    )

    assert env["HOME"] == str(own / "home") and env["XDG_CONFIG_HOME"] == str(own / "config")
    assert env["OPENCODE_DB"] == str(own / "opencode.db")
    assert env["OPENCODE_TEST_MANAGED_CONFIG_DIR"] == str(own / "managed")
    assert stat.S_IMODE(os.lstat(own).st_mode) == 0o700
    assert not (tmp_path / "base").exists()


@WINDOWS_ONLY
def test_on_windows_opencodes_private_home_stays_under_the_scratch_root(monkeypatch, tmp_path):
    monkeypatch.setattr(procs, "SCRATCH_BASE", tmp_path / "base")
    source = {"USERPROFILE": str(tmp_path / "home"), "PATH": "C:/Windows"}
    own = procs.scratch_root_path(source) / "home-opencode"

    env = child_env(get_spec("opencode"), "turn", search_path="", tmp_dir=None, source=source)

    assert procs.private_home_path(get_spec("opencode"), source) == own
    assert env["HOME"] == str(own / "home") and env["USERPROFILE"] == str(own / "home")
    assert env["XDG_CONFIG_HOME"] == str(own / "config")
    assert env["OPENCODE_DB"] == str(own / "opencode.db")
    assert not (tmp_path / "home" / ".local" / "state").exists()


@pytest.fixture
def bounded_walk(monkeypatch, tmp_path):
    """Stop the ancestor walk at ``tmp_path``: the real folders above a pytest
    temporary folder belong to the person running the tests."""
    stop = Path(os.path.normcase(str(tmp_path)))

    def walk(folder):
        for candidate in (folder, *folder.parents):
            yield candidate
            if Path(os.path.normcase(str(candidate))) == stop:
                return

    monkeypatch.setattr(procs, "_ancestor_dirs", walk)
    return tmp_path


def test_scratch_root_is_created_private(monkeypatch, tmp_path):
    monkeypatch.setattr(procs, "SCRATCH_BASE", tmp_path / "base")
    root = procs.scratch_root(check_markers=False)

    assert root.is_dir()
    assert root.parent == tmp_path / "base"
    if sys.platform != "win32":
        assert stat.S_IMODE(os.lstat(root).st_mode) == 0o700
        assert os.lstat(root).st_uid == os.getuid()
    cwd, tmp = procs.probe_dirs()
    assert cwd.parent == root and tmp.parent == cwd


def test_a_project_marker_above_the_root_is_refused_by_name(monkeypatch, bounded_walk):
    project = bounded_walk / "project"
    (project / "deep").mkdir(parents=True)
    (project / "CLAUDE.md").write_text("instructions", encoding="utf-8")
    monkeypatch.setattr(procs, "SCRATCH_BASE", project / "deep")
    monkeypatch.setenv("HOME", str(bounded_walk / "home"))
    monkeypatch.setenv("USERPROFILE", str(bounded_walk / "home"))

    with pytest.raises(ScratchRootError) as refused:
        procs.conversation_dir(42)
    assert str(project / "CLAUDE.md") in refused.value.sentence
    assert refused.value.sentence.startswith("OpenAlgo cannot run engines in ")

    cwd, _ = procs.probe_dirs()
    assert cwd.is_dir()


@pytest.mark.parametrize("marker", ["AGENTS.md", ".mcp.json", ".codex", ".grok"])
def test_every_engines_markers_count(monkeypatch, bounded_walk, marker):
    (bounded_walk / "deep").mkdir()
    path = bounded_walk / marker
    if marker.startswith(".") and "." not in marker[1:]:
        path.mkdir()
    else:
        path.write_text("x", encoding="utf-8")
    monkeypatch.setattr(procs, "SCRATCH_BASE", bounded_walk / "deep")

    with pytest.raises(ScratchRootError):
        procs.scratch_root(home=bounded_walk / "elsewhere")


def test_the_cli_config_homes_under_home_are_exempt_and_never_looked_at(monkeypatch, bounded_walk):
    home = bounded_walk / "home"
    for name in (".claude", ".codex", ".grok"):
        (home / name).mkdir(parents=True)
    monkeypatch.setattr(procs, "SCRATCH_BASE", home / "work")
    looked_at = []
    real_lexists = os.path.lexists

    def spy(path):
        looked_at.append(os.path.normcase(os.path.normpath(str(path))))
        return real_lexists(path)

    monkeypatch.setattr(procs.os.path, "lexists", spy)
    root = procs.scratch_root(home=home)

    assert root.is_dir()
    for name in (".claude", ".codex", ".grok"):
        assert os.path.normcase(os.path.normpath(str(home / name))) not in looked_at
    assert os.path.normcase(os.path.normpath(str(home / "CLAUDE.md"))) in looked_at


@POSIX_ONLY
def test_a_linked_scratch_root_is_refused(monkeypatch, tmp_path):
    base = tmp_path / "base"
    base.mkdir()
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir(mode=0o700)
    (base / f"openalgo-engines-{posix_uid()}").symlink_to(elsewhere)
    monkeypatch.setattr(procs, "SCRATCH_BASE", base)

    with pytest.raises(ScratchRootError) as refused:
        procs.scratch_root(check_markers=False)
    assert refused.value.sentence == procs.SCRATCH_REFUSED


def test_a_junction_scratch_root_is_refused_on_windows(monkeypatch, tmp_path):
    if sys.platform != "win32":
        pytest.skip("NTFS junction")
    import _winapi

    base = tmp_path / "base"
    base.mkdir()
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    _winapi.CreateJunction(str(elsewhere), str(base / "engines"))
    monkeypatch.setattr(procs, "SCRATCH_BASE", base)

    with pytest.raises(ScratchRootError):
        procs.scratch_root(check_markers=False)


@POSIX_ONLY
def test_a_scratch_root_open_to_others_is_refused(monkeypatch, tmp_path):
    base = tmp_path / "base"
    root = base / f"openalgo-engines-{posix_uid()}"
    root.mkdir(parents=True, mode=0o755)
    os.chmod(root, 0o755)
    monkeypatch.setattr(procs, "SCRATCH_BASE", base)

    with pytest.raises(ScratchRootError, match="open to other users"):
        procs.scratch_root(check_markers=False)


@POSIX_ONLY
def test_a_scratch_root_owned_by_another_uid_is_refused(monkeypatch, tmp_path):
    real_uid = posix_uid()
    other = real_uid + 1
    base = tmp_path / "base"
    (base / f"openalgo-engines-{other}").mkdir(parents=True, mode=0o700)
    os.chmod(base / f"openalgo-engines-{other}", 0o700)
    monkeypatch.setattr(procs, "SCRATCH_BASE", base)
    monkeypatch.setattr(procs.os, "getuid", lambda: other)

    with pytest.raises(ScratchRootError, match="belongs to another user"):
        procs.scratch_root(check_markers=False)


def test_a_file_where_the_root_should_be_is_refused(monkeypatch, tmp_path):
    base = tmp_path / "base"
    base.mkdir()
    name = "engines" if os.name == "nt" else f"openalgo-engines-{posix_uid()}"
    (base / name).write_text("not a folder", encoding="utf-8")
    monkeypatch.setattr(procs, "SCRATCH_BASE", base)

    with pytest.raises(ScratchRootError):
        procs.scratch_root(check_markers=False)


ME = "S-1-5-21-1-2-3-1001"
SHARED = win_access.AccessList(
    protected=False, owner=ME, allowed=(STRANGER_SID, win_access.SYSTEM, ME)
)
ITS_OWN = win_access.AccessList(protected=True, owner=ME, allowed=(win_access.SYSTEM, ME))


def windows_lists(monkeypatch, *lists: win_access.AccessList | OSError) -> list[Path]:
    """Windows as the access-list calls see it: ``read`` answers ``lists`` in turn (an
    OSError is raised). Returns the folders ``protect`` was asked for."""
    answers = iter(lists)
    protected: list[Path] = []

    def read(path):
        answer = next(answers)
        if isinstance(answer, OSError):
            raise answer
        return answer

    monkeypatch.setattr(procs, "IS_WINDOWS", True)
    monkeypatch.setattr(win_access, "this_account", lambda: ME)
    monkeypatch.setattr(win_access, "read", read)
    monkeypatch.setattr(win_access, "protect", protected.append)
    return protected


class TestWindowsScratchRootIsThisAccountsAlone:
    """On Windows the scratch root takes no entries from ``%LOCALAPPDATA%``, which can
    let other accounts of the machine in, and lets in only this account and SYSTEM."""

    def test_one_that_lets_others_in_is_given_a_list_of_its_own(self, monkeypatch, tmp_path):
        monkeypatch.setattr(procs, "SCRATCH_BASE", tmp_path / "base")
        protected = windows_lists(monkeypatch, SHARED, ITS_OWN)

        root = procs.scratch_root(check_markers=False)

        assert protected == [root]

    def test_one_already_its_own_is_left_as_it_is(self, monkeypatch, tmp_path):
        monkeypatch.setattr(procs, "SCRATCH_BASE", tmp_path / "base")
        protected = windows_lists(monkeypatch, ITS_OWN, ITS_OWN)

        procs.scratch_root(check_markers=False)
        procs.probe_dirs()

        assert protected == []

    @pytest.mark.parametrize(
        "after",
        [
            SHARED,
            win_access.AccessList(protected=True, owner=STRANGER_SID, allowed=(ME,)),
            OSError(5, "Access is denied"),
        ],
        ids=["still-shared", "owned-by-another", "unreadable"],
    )
    def test_one_that_cannot_be_made_so_is_used_as_on_the_last_release(
        self, monkeypatch, tmp_path, caplog, after
    ):
        monkeypatch.setattr(procs, "SCRATCH_BASE", tmp_path / "base")
        protected = windows_lists(monkeypatch, SHARED, after, SHARED, after)

        first = procs.scratch_root(check_markers=False)
        again = procs.scratch_root(check_markers=False)

        assert first == again == tmp_path / "base" / "engines"
        assert protected == [first, first]
        assert caplog.text.count("could not be made this account's alone") == 1

    @pytest.mark.parametrize(
        "after",
        [SHARED, OSError(5, "Access is denied")],
        ids=["still-shared", "unreadable"],
    )
    def test_app_start_goes_on_when_it_cannot_be_made_so(self, monkeypatch, tmp_path, after):
        monkeypatch.setattr(procs, "SCRATCH_BASE", tmp_path / "base")
        (tmp_path / "base" / "engines").mkdir(parents=True)
        protected = windows_lists(monkeypatch, SHARED, after)

        procs.protect_existing_root()

        assert protected == [tmp_path / "base" / "engines"]

    @pytest.mark.parametrize(
        ("lists", "left_shared"),
        [((ITS_OWN,), False), ((SHARED, ITS_OWN), False), ((SHARED, SHARED), True)],
        ids=["its-own", "made-so", "still-shared"],
    )
    def test_an_engine_that_needs_it_is_told_when_it_is_still_shared(
        self, monkeypatch, tmp_path, lists, left_shared
    ):
        monkeypatch.setattr(procs, "SCRATCH_BASE", tmp_path / "base")
        windows_lists(monkeypatch, *lists)

        shared = procs.root_left_shared()

        assert shared == (tmp_path / "base" / "engines" if left_shared else None)
        assert (tmp_path / "base" / "engines").is_dir()

    def test_on_posix_no_root_is_left_shared(self, monkeypatch, tmp_path):
        monkeypatch.setattr(procs, "IS_WINDOWS", False)
        monkeypatch.setattr(win_access, "read", lambda path: pytest.fail("read on POSIX"))

        assert procs.root_left_shared() is None

    def test_at_app_start_an_existing_one_is_made_so(self, monkeypatch, tmp_path):
        monkeypatch.setattr(procs, "SCRATCH_BASE", tmp_path / "base")
        (tmp_path / "base" / "engines").mkdir(parents=True)
        protected = windows_lists(monkeypatch, SHARED, ITS_OWN)

        procs.protect_existing_root()

        assert protected == [tmp_path / "base" / "engines"]

    def test_at_app_start_none_is_made(self, monkeypatch, tmp_path):
        monkeypatch.setattr(procs, "SCRATCH_BASE", tmp_path / "base")
        protected = windows_lists(monkeypatch)

        procs.protect_existing_root()

        assert protected == [] and not (tmp_path / "base").exists()

    def test_on_posix_app_start_has_nothing_to_do(self, monkeypatch, tmp_path):
        monkeypatch.setattr(procs, "IS_WINDOWS", False)
        monkeypatch.setattr(procs, "SCRATCH_BASE", tmp_path / "base")
        monkeypatch.setattr(win_access, "read", lambda path: pytest.fail("read on POSIX"))

        procs.protect_existing_root()

    @pytest.mark.parametrize(
        ("access", "strangers", "alone"),
        [
            (ITS_OWN, (), True),
            (SHARED, (STRANGER_SID,), False),
            (
                win_access.AccessList(False, ME, (win_access.SYSTEM, ME)),
                (),
                False,
            ),
            (
                win_access.AccessList(True, ME, (win_access.ADMINISTRATORS, ME)),
                (),
                False,
            ),
            (
                win_access.AccessList(True, STRANGER_SID, (ME,)),
                (STRANGER_SID,),
                False,
            ),
            (
                win_access.AccessList(True, ME, (win_access.EVERYONE,)),
                (win_access.EVERYONE,),
                False,
            ),
            (
                win_access.AccessList(True, ME, (win_access.UNREAD_ENTRY, STRANGER_SID)),
                (win_access.UNREAD_ENTRY, STRANGER_SID),
                False,
            ),
        ],
        ids=[
            "its-own",
            "shared",
            "taken-from-its-parent",
            "administrators-let-in",
            "owned-by-another",
            "no-list",
            "an-entry-not-read",
        ],
    )
    def test_whom_a_list_lets_in(self, access, strangers, alone):
        assert win_access.strangers(access, ME) == strangers
        assert win_access.is_this_accounts_alone(access, ME) is alone

    @WINDOWS_ONLY
    def test_a_real_one_under_a_shared_folder_and_what_it_holds_let_in_no_one_else(
        self, monkeypatch, tmp_path
    ):
        base = tmp_path / "base"
        base.mkdir()
        let_in(base, passed_down=True)
        held = base / "engines" / "home-antigravity" / "home"
        held.mkdir(parents=True)
        (held / "kept.txt").write_text("kept", encoding="utf-8")
        assert STRANGER_SID in access_entries(held / "kept.txt", tmp_path)[1]
        monkeypatch.setattr(procs, "SCRATCH_BASE", base)

        root = procs.scratch_root(check_markers=False)

        mine = {SYSTEM_SID, my_sid()}
        assert access_entries(root, tmp_path) == (True, mine)
        for path in (held, held / "kept.txt", procs.probe_dirs()[1]):
            assert access_entries(path, tmp_path) == (False, mine), path

    @WINDOWS_ONLY
    def test_it_lets_in_the_account_the_app_runs_as(self):
        assert win_access.this_account() == my_sid()

    @WINDOWS_ONLY
    def test_a_real_one_the_last_release_made_stays_the_apps_own_to_read_and_write(
        self, monkeypatch, tmp_path
    ):
        base = tmp_path / "base"
        base.mkdir()
        let_in(base, passed_down=True)
        root = base / "engines"
        kept = {
            "home-antigravity/home/.gemini/antigravity-cli/antigravity-oauth-token": "token",
            "home-opencode/home/.config/opencode/opencode.json": "{}",
            "home-opencode/home/.local/share/opencode/opencode.db": "db",
            "home-opencode/home/.local/share/opencode/log/run.log": "log",
            "canary-abab/note.txt": "note",
            "r-run1/mcp.json": "{}",
            "c-0123456789abcdef/notes.md": "notes",
            "login-codex/tmp/left.txt": "left",
        }
        for name, text in kept.items():
            (root / name).parent.mkdir(parents=True, exist_ok=True)
            (root / name).write_text(text, encoding="utf-8")
        assert STRANGER_SID in access_entries(root, tmp_path)[1]
        monkeypatch.setattr(procs, "SCRATCH_BASE", base)

        procs.protect_existing_root()

        mine = {SYSTEM_SID, my_sid()}
        assert access_entries(root, tmp_path) == (True, mine)
        for name, text in kept.items():
            path = root / name
            assert access_entries(path, tmp_path) == (False, mine), name
            with path.open("r+", encoding="utf-8") as handle:
                assert handle.read() == text
                handle.write("+")
            new = path.parent / "new.txt"
            new.write_text("new", encoding="utf-8")
            new.unlink()
        assert procs.scratch_root(check_markers=False) == root
        _cwd, tmp = procs.login_dirs("codex")
        (tmp / "new.txt").write_text("new", encoding="utf-8")
        old = time.time() - 3600
        for folder in ("r-run1", "canary-abab"):
            os.utime(root / folder, (old, old))
        procs.remove_left_behind(root, older_than_s=1800)
        assert not (root / "r-run1").exists() and not (root / "canary-abab").exists()

    @WINDOWS_ONLY
    def test_a_real_one_whose_list_windows_will_not_let_it_change_is_used_as_it_is(
        self, monkeypatch, tmp_path, caplog
    ):
        base = tmp_path / "base"
        root = base / "engines"
        root.mkdir(parents=True)
        lists_out_of_reach(root)
        trial = tmp_path / "trial"
        trial.mkdir()
        lists_out_of_reach(trial)
        try:
            win_access.protect(trial)
        except OSError:
            pass
        else:
            pytest.skip("this account may change any access list (an elevated runner)")
        (root / "home-opencode").mkdir()
        (root / "home-opencode" / "kept.txt").write_text("kept", encoding="utf-8")
        monkeypatch.setattr(procs, "SCRATCH_BASE", base)

        procs.protect_existing_root()
        assert procs.scratch_root(check_markers=False) == root
        _cwd, tmp = procs.login_dirs("codex")
        (tmp / "new.txt").write_text("new", encoding="utf-8")

        assert (root / "home-opencode" / "kept.txt").read_text(encoding="utf-8") == "kept"
        assert procs.root_left_shared() == root
        assert STRANGER_SID in access_entries(root, tmp_path)[1]
        assert caplog.text.count("could not be made this account's alone") == 1

    @WINDOWS_ONLY
    def test_a_real_one_made_to_take_its_parents_entries_again_is_fixed_at_next_use(
        self, monkeypatch, tmp_path
    ):
        base = tmp_path / "base"
        base.mkdir()
        monkeypatch.setattr(procs, "SCRATCH_BASE", base)
        root = procs.scratch_root(check_markers=False)
        let_in(base, passed_down=True)
        take_from_parent(root)
        assert STRANGER_SID in access_entries(root, tmp_path)[1]

        procs.scratch_root(check_markers=False)

        assert access_entries(root, tmp_path) == (True, {SYSTEM_SID, my_sid()})


class TestWindowsRootMadeSoAtAppStartOnAThreadOfItsOwn:
    """App start hands an existing root's new list to a thread of its own: Windows passes
    it down to every file the root holds, which on a root a release has filled takes long."""

    @pytest.fixture
    def slow(self, monkeypatch, tmp_path):
        monkeypatch.setattr(procs, "SCRATCH_BASE", tmp_path / "base")
        root = tmp_path / "base" / "engines"
        root.mkdir(parents=True)
        lists = {"now": SHARED}
        began, release = threading.Event(), threading.Event()

        def protect(path):
            began.set()
            assert release.wait(30)
            lists["now"] = ITS_OWN

        monkeypatch.setattr(procs, "IS_WINDOWS", True)
        monkeypatch.setattr(win_access, "this_account", lambda: ME)
        monkeypatch.setattr(win_access, "read", lambda path: lists["now"])
        monkeypatch.setattr(win_access, "protect", protect)
        yield SimpleNamespace(root=root, began=began, release=release, lists=lists)
        release.set()
        assert wait_until(lambda: procs.root_being_protected() is None, 30)

    def test_app_start_goes_on_while_windows_passes_the_list_down(self, slow):
        procs.protect_existing_root_in_background()

        assert slow.began.wait(10)
        assert procs.root_being_protected() == slow.root
        slow.release.set()
        assert wait_until(lambda: procs.root_being_protected() is None, 10)
        assert slow.lists["now"] == ITS_OWN

    def test_other_engines_use_the_root_as_it_is_meanwhile_without_waiting(self, slow):
        procs.protect_existing_root_in_background()
        assert slow.began.wait(10)
        used: list[Path] = []
        user = threading.Thread(
            target=lambda: used.append(procs.scratch_root(check_markers=False)), daemon=True
        )

        user.start()
        user.join(5)

        assert used == [slow.root] and slow.lists["now"] == SHARED

    def test_an_engine_that_needs_it_is_told_it_is_still_shared_meanwhile(self, slow):
        procs.protect_existing_root_in_background()
        assert slow.began.wait(10)
        told: list[Path | None] = []
        asker = threading.Thread(target=lambda: told.append(procs.root_left_shared()), daemon=True)

        asker.start()
        asker.join(5)

        assert told == [slow.root]

    def test_one_that_cannot_be_made_so_ends_the_wait_and_is_used_as_it_is(
        self, monkeypatch, tmp_path, caplog
    ):
        monkeypatch.setattr(procs, "SCRATCH_BASE", tmp_path / "base")
        (tmp_path / "base" / "engines").mkdir(parents=True)
        windows_lists(monkeypatch, SHARED, OSError(5, "Access is denied"))

        procs.protect_existing_root_in_background()

        assert wait_until(lambda: procs.root_being_protected() is None, 10)
        assert caplog.text.count("could not be made this account's alone") == 1

    def test_on_posix_app_start_starts_nothing(self, monkeypatch, tmp_path):
        monkeypatch.setattr(procs, "IS_WINDOWS", False)
        monkeypatch.setattr(procs, "SCRATCH_BASE", tmp_path / "base")
        monkeypatch.setattr(win_access, "read", lambda path: pytest.fail("read on POSIX"))

        procs.protect_existing_root_in_background()

        assert procs.root_being_protected() is None

    @WINDOWS_ONLY
    def test_a_real_one_the_last_release_made_is_made_so_after_app_start(
        self, monkeypatch, tmp_path
    ):
        base = tmp_path / "base"
        base.mkdir()
        let_in(base, passed_down=True)
        root = base / "engines"
        for index in range(200):
            held = root / f"home-opencode/home/f{index // 20}"
            held.mkdir(parents=True, exist_ok=True)
            (held / f"{index}.txt").write_text("kept", encoding="utf-8")
        monkeypatch.setattr(procs, "SCRATCH_BASE", base)

        procs.protect_existing_root_in_background()

        assert wait_until(lambda: procs.root_being_protected() is None, 60)
        mine = {SYSTEM_SID, my_sid()}
        assert access_entries(root, tmp_path) == (True, mine)
        assert access_entries(root / "home-opencode/home/f9/199.txt", tmp_path) == (False, mine)


def test_run_and_login_folder_names_are_checked(monkeypatch, tmp_path):
    monkeypatch.setattr(procs, "SCRATCH_BASE", tmp_path)
    with pytest.raises(ValueError):
        procs.run_dir("../escape")
    with pytest.raises(ValueError):
        procs.login_dirs("../codex")
    cwd, tmp = procs.login_dirs("codex")
    assert cwd.name == "login-codex" and tmp.parent == cwd


def test_left_behind_run_and_canary_folders_go_once_older_than_any_turn(tmp_path):
    old = time.time() - 3600
    for name in ("r-gone", "canary-gone", "c-conversation", "probe", "r-fresh"):
        (tmp_path / name).mkdir()
        (tmp_path / name / "mcp.json").write_text("{}", encoding="utf-8")
        if name != "r-fresh":
            os.utime(tmp_path / name, (old, old))
    (tmp_path / "r-file").write_text("not a folder", encoding="utf-8")
    os.utime(tmp_path / "r-file", (old, old))

    procs.remove_left_behind(tmp_path, older_than_s=1800)

    assert sorted(path.name for path in tmp_path.iterdir()) == [
        "c-conversation",
        "probe",
        "r-file",
        "r-fresh",
    ]


def test_left_behind_plainly_named_safety_test_folders_go_too(tmp_path):
    old = time.time() - 3600
    for name in ("openalgo-check-12345678", "openalgo-check-87654321", "openalgo-check-notes"):
        (tmp_path / name).mkdir()
        if name != "openalgo-check-87654321":
            os.utime(tmp_path / name, (old, old))

    procs.remove_left_behind(tmp_path, older_than_s=1800)

    assert sorted(path.name for path in tmp_path.iterdir()) == [
        "openalgo-check-87654321",
        "openalgo-check-notes",
    ]


def test_argv_is_checked_before_anything_starts():
    with pytest.raises(ArgvRefused):
        check_argv([])
    with pytest.raises(ArgvRefused):
        check_argv(["claude", 3])
    with pytest.raises(ArgvRefused):
        check_argv(["claude", "a\0b"])
    with pytest.raises(ArgvRefused):
        check_argv(["claude", "x" * procs.ARGV_MAX_CHARS])
    assert check_argv(("claude", "--version")) == ["claude", "--version"]


def test_bounded_buffer_keeps_both_ends_and_never_shows_content():
    buffer = BoundedBuffer(cap=32)
    buffer.append(b"LINK-AND-CODE...")
    buffer.append(b"x" * 100)
    buffer.append(b"outcome:ok")

    assert len(buffer) == 32
    assert buffer.dropped == 94
    text = buffer.text()
    assert text.startswith("LINK-AND-CODE...")
    assert text.endswith("outcome:ok")
    assert "LINK" not in repr(buffer) and "outcome" not in repr(buffer)


def probe_env(tmp_path):
    return child_env(None, "path_probe", search_path=os.environ.get("PATH", ""), tmp_dir=tmp_path)


def test_run_probe_caps_kept_output(tmp_path):
    out = run_probe(
        [sys.executable, "-c", "import sys; sys.stdout.write('y' * 300000)"],
        env=probe_env(tmp_path),
        cwd=tmp_path,
        timeout=60,
        purpose="path_probe",
        capture=ProbeCapture(cap=1024),
    )
    assert out.returncode is not None
    assert len(out.stdout) == 1024 and out.truncated and not out.timed_out
    assert "yyyy" not in repr(out)


FLOOD = """
import sys
line = b"z" * 65536
while True:
    sys.{stream}.buffer.write(line)
    sys.{stream}.buffer.flush()
"""


@pytest.mark.parametrize("stream", ["stdout", "stderr"])
def test_a_child_that_never_stops_writing_is_cut_off_at_the_cap(monkeypatch, tmp_path, stream):
    """Memory stays at the cap and the child is stopped at once, long before the
    deadline, rather than read to the end and trimmed afterwards."""
    kept_sizes: list[int] = []
    real_pull = procs._CappedPipe.pull

    def pull(self):
        arrived = real_pull(self)
        kept_sizes.append(len(self.kept))
        return arrived

    monkeypatch.setattr(procs._CappedPipe, "pull", pull)
    started = time.monotonic()
    out = run_probe(
        [sys.executable, "-c", FLOOD.format(stream=stream)],
        env=probe_env(tmp_path),
        cwd=tmp_path,
        timeout=60,
        purpose="path_probe",
        capture=ProbeCapture(cap=4096),
    )

    assert out.truncated and not out.timed_out
    assert out.returncode is not None
    assert len(getattr(out, stream)) == 4096
    assert max(kept_sizes) <= 4096
    assert time.monotonic() - started < 30


TRICKLE = """
import time
while True:
    print(".", flush=True)
    time.sleep(0.005)
"""


def test_a_child_that_trickles_output_still_stops_at_the_deadline(tmp_path):
    started = time.monotonic()
    out = run_probe(
        [sys.executable, "-c", TRICKLE],
        env=probe_env(tmp_path),
        cwd=tmp_path,
        timeout=1,
        purpose="path_probe",
        capture=ProbeCapture(cap=10_000_000),
    )
    assert out.timed_out and not out.truncated
    assert out.returncode is not None
    assert time.monotonic() - started < 1 + procs.REAP_GRACE_S + 3


def open_fds() -> int:
    """This process's open file descriptors."""
    psutil = pytest.importorskip("psutil")
    return int(psutil.Process().num_fds())


@pytest.mark.parametrize(
    "script",
    [
        "print('ok')",
        "import sys; sys.stdout.write('y' * 300000)",
        "import time; time.sleep(60)",
    ],
    ids=["exits", "floods", "hangs"],
)
def test_run_probe_closes_every_pipe_however_the_child_ends(monkeypatch, tmp_path, script):
    def probe() -> None:
        run_probe(
            [sys.executable, "-c", script],
            env=probe_env(tmp_path),
            cwd=tmp_path,
            timeout=0.5,
            purpose="path_probe",
            capture=ProbeCapture(cap=1024),
        )

    probe()
    fds_before = None if os.name == "nt" else open_fds()
    pipes: list[IO[bytes]] = []
    children: list[weakref.ref[object]] = []
    real_spawn = procs.spawn

    def spawn(*args, **kwargs):
        proc = real_spawn(*args, **kwargs)
        pipes.extend(stream for stream in (proc.stdout, proc.stderr) if stream is not None)
        children.append(weakref.ref(proc))
        return proc

    monkeypatch.setattr(procs, "spawn", spawn)
    for _ in range(10):
        probe()

    assert len(pipes) >= 20
    assert all(stream.closed for stream in pipes)
    # CPython on Windows closes a child's process handle when its Popen is
    # freed. The process-wide handle count also moves with every other thread
    # in the test run, so it cannot show a leak there.
    assert [ref for ref in children if ref() is not None] == []
    if fds_before is not None:
        assert open_fds() - fds_before <= 4


def test_run_probe_times_out_as_unknown_and_kills_the_child(tmp_path):
    started = time.monotonic()
    out = run_probe(
        [sys.executable, "-c", "import time; print('started', flush=True); time.sleep(60)"],
        env=probe_env(tmp_path),
        cwd=tmp_path,
        timeout=1,
        purpose="path_probe",
    )
    assert out.timed_out
    assert out.returncode is not None
    assert time.monotonic() - started < 1 + procs.REAP_GRACE_S + 3


def test_run_probe_reports_a_missing_program(tmp_path):
    out = run_probe(
        [str(tmp_path / "no-such-cli")],
        env=probe_env(tmp_path),
        cwd=tmp_path,
        timeout=5,
        purpose="path_probe",
    )
    assert out.error == "not_found"
    assert out.returncode is None


GRANDCHILD = """
import subprocess, sys, time
child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
open(sys.argv[1], "w").write(str(child.pid))
time.sleep(120)
"""


def test_kill_tree_stops_the_grandchildren_too(tmp_path):
    psutil = pytest.importorskip("psutil")
    pid_file = tmp_path / "grandchild.pid"
    proc = procs.spawn(
        [sys.executable, "-c", GRANDCHILD, str(pid_file)],
        env=probe_env(tmp_path),
        cwd=tmp_path,
        purpose="path_probe",
        stdio=procs.Stdio(stdout=procs.DEVNULL, stderr=procs.DEVNULL),
    )
    deadline = time.monotonic() + 30
    while not (pid_file.exists() and pid_file.read_text()) and time.monotonic() < deadline:
        time.sleep(0.05)
    grandchild = int(pid_file.read_text())

    assert kill_tree(proc, grace=5)
    assert proc.returncode is not None
    gone = time.monotonic() + 10
    while time.monotonic() < gone:
        try:
            if psutil.Process(grandchild).status() == psutil.STATUS_ZOMBIE:
                break
        except psutil.NoSuchProcess:
            break
        time.sleep(0.05)
    else:
        pytest.fail("the grandchild outlived kill_tree")


def test_kill_tree_on_a_reaped_child_signals_nothing(monkeypatch, tmp_path):
    proc = procs.spawn(
        [sys.executable, "-c", "pass"],
        env=probe_env(tmp_path),
        cwd=tmp_path,
        purpose="path_probe",
        stdio=procs.Stdio(stdout=procs.DEVNULL, stderr=procs.DEVNULL),
    )
    proc.wait(timeout=30)
    signalled = []
    monkeypatch.setattr(procs, "_signal_group", lambda *a, **k: signalled.append(a))
    monkeypatch.setattr(procs, "spawn", lambda *a, **k: signalled.append(a))

    assert kill_tree(proc)
    assert signalled == []


class StuckChild:
    """A child that will not exit until told to."""

    def __init__(self):
        self.returncode = None
        self.exited = False

    def poll(self):
        if self.exited:
            self.returncode = 0
        return self.returncode

    def kill(self):
        pass


def test_a_child_that_will_not_exit_goes_on_the_reap_list():
    child = StuckChild()
    procs.defer_reap(child)
    try:
        time.sleep(0.3)
        assert child in procs._reap_list
        child.exited = True
        deadline = time.monotonic() + 5
        while child in procs._reap_list and time.monotonic() < deadline:
            time.sleep(0.05)
        assert child not in procs._reap_list
    finally:
        with procs._reap_lock:
            if child in procs._reap_list:
                procs._reap_list.remove(child)


def test_probe_worker_runs_an_urgent_call_between_the_steps_of_a_long_job():
    worker = ProbeWorker()
    release = __import__("threading").Event()
    steps = []

    def long_refresh():
        while not release.is_set():
            steps.append(1)
            worker.run_urgent()
            time.sleep(0.02)

    try:
        worker.submit(long_refresh)
        time.sleep(0.1)
        started = time.monotonic()
        assert worker.call(lambda: "checked", timeout=5) == "checked"
        assert time.monotonic() - started < 2
        assert not release.is_set()
    finally:
        release.set()
        worker.stop(timeout=5)


def test_probe_worker_answers_an_urgent_call_while_a_job_waits_out_a_settle():
    worker = ProbeWorker()
    threading = __import__("threading")
    waiting, waited = threading.Event(), []

    def settling_job():
        waiting.set()
        started = time.monotonic()
        worker.wait_serving_urgent(1.5)
        waited.append(time.monotonic() - started)

    try:
        worker.submit(settling_job)
        assert waiting.wait(10)
        time.sleep(0.1)
        started = time.monotonic()
        assert worker.call(lambda: "checked", timeout=5) == "checked"
        assert time.monotonic() - started < 1
        finished = threading.Event()
        worker.submit(finished.set)
        assert finished.wait(10)
        assert waited and waited[0] >= 1.5
    finally:
        worker.stop(timeout=5)


def test_a_settle_off_the_probe_worker_just_waits():
    worker = ProbeWorker()
    started = time.monotonic()

    worker.wait_serving_urgent(0.2)

    assert time.monotonic() - started >= 0.2


def test_probe_worker_call_raises_on_timeout_and_reraises_errors():
    worker = ProbeWorker()
    threading = __import__("threading")
    gate, busy = threading.Event(), threading.Event()

    def blocker():
        busy.set()
        gate.wait(10)

    try:
        worker.submit(blocker)
        assert busy.wait(10)
        with pytest.raises(TimeoutError):
            worker.call(lambda: None, timeout=0.2)
        gate.set()

        def broken():
            raise LookupError("boom")

        with pytest.raises(LookupError):
            worker.call(broken, timeout=5)
    finally:
        gate.set()
        worker.stop(timeout=5)


def test_there_is_one_engine_probe_thread():
    import threading

    for _ in range(5):
        procs.probe_worker.call(lambda: None, timeout=10)
    names = [thread.name for thread in threading.enumerate()]
    assert names.count("engine-probe") == 1


class _Member:
    def __init__(self, held: int | None, error: Exception | None = None) -> None:
        self.held, self.error = held, error

    def memory_info(self):
        if self.error is not None:
            raise self.error
        return type("Info", (), {"private": self.held, "rss": self.held})()


class _Top(_Member):
    def __init__(self, members: list[_Member], held: int = 100) -> None:
        super().__init__(held)
        self.members = members

    def children(self, recursive: bool = False) -> list[_Member]:
        return self.members


class TestTreeMemory:
    def test_it_adds_every_member_and_skips_one_that_has_exited(self, monkeypatch):
        psutil = pytest.importorskip("psutil")
        gone = _Member(None, psutil.NoSuchProcess(2))
        monkeypatch.setattr(procs.psutil, "Process", lambda _pid: _Top([_Member(50), gone]))

        assert procs.tree_memory_bytes(1) == 150

    def test_a_tree_that_has_exited_holds_nothing(self, monkeypatch):
        psutil = pytest.importorskip("psutil")

        def gone(_pid):
            raise psutil.NoSuchProcess(1)

        monkeypatch.setattr(procs.psutil, "Process", gone)

        assert procs.tree_memory_bytes(1) is None

    @pytest.mark.parametrize("where", ["top", "member"])
    def test_a_member_it_may_not_read_is_unreadable_not_nothing(self, monkeypatch, where):
        psutil = pytest.importorskip("psutil")
        denied = psutil.AccessDenied(3)

        def process(_pid):
            if where == "top":
                raise denied
            return _Top([_Member(None, denied)])

        monkeypatch.setattr(procs.psutil, "Process", process)

        with pytest.raises(procs.MemoryUnreadable):
            procs.tree_memory_bytes(1)
