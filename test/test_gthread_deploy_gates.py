"""The check-then-act and sleep gates catch what they claim, on any set of files.

Each rule is driven with a small synthetic module written to tmp_path, both
the shape it must flag and the shape it must leave alone, and every run reads
a reviewed list the test wrote. Whether the real tree and the real reviewed
lists pass is the question of the ``gthread-gates`` job (and of
``backend-lint-changed``, for the files a branch changes), never of these
tests. The runner that pre-commit and ``lint_changed.py`` call,
``scripts/gthread_gates.py``, is driven the same way, as the command those
hooks run.
"""

from __future__ import annotations

import importlib.util
import re
import shlex
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]


def _load(name: str):
    spec = importlib.util.spec_from_file_location(
        f"{name}_under_test", ROOT / "scripts" / f"{name}.py"
    )
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # dataclasses look their module up while it loads
    spec.loader.exec_module(module)
    return module


cta = _load("gthread_check_then_act")
sleep_gate = _load("gthread_sleep_gate")
gates = _load("gthread_gates")

LAZY_GLOBAL = """
_client = None

def get_client():
    global _client
    if _client is None:
        _client = object()
    return _client
"""


def _module(tmp_path: Path, name: str, source: str) -> Path:
    path = tmp_path / name
    path.write_text(textwrap.dedent(source), encoding="utf-8")
    return path


def _run(gate, tmp_path, path, allowlist_lines=(), extra=()):
    allowlist = tmp_path / f"{path.stem}_reviewed.txt"
    allowlist.write_text("\n".join(allowlist_lines) + "\n", encoding="utf-8")
    return gate.main([str(path), "--allowlist", str(allowlist), *extra])


# ------------------------------------------------------------ check-then-act


def test_an_unlocked_lazy_global_is_flagged(tmp_path, capsys):
    path = _module(
        tmp_path,
        "lazy.py",
        """
        _client = None

        def get_client():
            global _client
            if _client is None:
                _client = object()
            return _client
        """,
    )
    assert _run(cta, tmp_path, path) == 1
    assert "lazy-global _client" in capsys.readouterr().out


def test_double_checked_locking_is_not_flagged(tmp_path):
    path = _module(
        tmp_path,
        "double.py",
        """
        import threading
        _client = None
        _lock = threading.Lock()

        def get_client():
            global _client
            if _client is None:
                with _lock:
                    if _client is None:
                        _client = object()
            return _client

        def get_client_locked():
            global _client
            with _lock:
                if _client is None:
                    _client = object()
            return _client
        """,
    )
    assert _run(cta, tmp_path, path) == 0


def test_a_module_dict_check_then_act_is_flagged(tmp_path, capsys):
    path = _module(
        tmp_path,
        "cache.py",
        """
        _cache = {}
        _seen = set()

        def load(key):
            if key not in _cache:
                _cache[key] = object()
            return _cache[key]

        def remember(key):
            if key not in _seen:
                _seen.add(key)
        """,
    )
    assert _run(cta, tmp_path, path) == 1
    out = capsys.readouterr().out
    assert "container _cache" in out and "container _seen" in out


def test_a_guarded_augmented_assignment_is_flagged_unless_locked(tmp_path, capsys):
    path = _module(
        tmp_path,
        "funds.py",
        """
        def debit(account, amount):
            if account.balance >= amount:
                account.balance -= amount

        def debit_spelled_out(account, amount):
            if account.balance >= amount:
                account.balance = account.balance - amount

        def debit_locked(account, amount, lock):
            with lock:
                if account.balance >= amount:
                    account.balance -= amount
        """,
    )
    assert _run(cta, tmp_path, path) == 1
    out = capsys.readouterr().out
    assert "debit  guard-augassign account.balance" in out
    assert "debit_spelled_out  guard-augassign account.balance" in out
    assert "debit_locked" not in out


def test_a_reviewed_site_passes_and_a_stale_entry_is_reported(tmp_path, capsys):
    path = _module(
        tmp_path,
        "lazy.py",
        """
        _client = None

        def get_client():
            global _client
            if _client is None:
                _client = object()
            return _client
        """,
    )
    key = f"{path.resolve().as_posix()}::get_client::_client"
    stale = f"{path.resolve().as_posix()}::gone::_client"
    lines = [f"{key}  # benign: test", f"{stale}  # benign: test"]
    assert _run(cta, tmp_path, path, lines) == 0
    out = capsys.readouterr().out
    assert "REVIEWED" in out and "STALE" in out
    assert _run(cta, tmp_path, path, lines, ["--strict"]) == 1


# ------------------------------------------------------------------ sleeps


def test_a_sleep_under_a_lock_is_flagged(tmp_path, capsys):
    path = _module(
        tmp_path,
        "held.py",
        """
        import time

        class Feed:
            def connect(self):
                with self._lock:
                    time.sleep(1)
        """,
    )
    assert _run(sleep_gate, tmp_path, path) == 1
    assert "under-lock" in capsys.readouterr().out


def test_eventlet_sleep_needs_an_eventlet_branch(tmp_path, capsys):
    path = _module(
        tmp_path,
        "green.py",
        """
        import eventlet
        from utils.runtime import is_monkey_patched

        def pause():
            eventlet.sleep(0)

        def pause_guarded():
            if is_monkey_patched():
                eventlet.sleep(0)
        """,
    )
    assert _run(sleep_gate, tmp_path, path) == 1
    out = capsys.readouterr().out
    assert "pause  eventlet-outside-branch" in out
    assert "pause_guarded" not in out


def test_long_and_endless_sleeps_are_flagged_until_reviewed(tmp_path, capsys):
    path = _module(
        tmp_path,
        "loops.py",
        """
        from time import sleep

        def cleanup():
            sleep(300)

        def poll():
            while True:
                sleep(0.25)

        def quick():
            sleep(0.1)
        """,
    )
    assert _run(sleep_gate, tmp_path, path) == 1
    out = capsys.readouterr().out
    assert "cleanup  long" in out and "poll  loop" in out and "quick" not in out
    display = path.resolve().as_posix()
    lines = [f"{display}::cleanup  # benign: test", f"{display}::poll  # benign: test"]
    assert _run(sleep_gate, tmp_path, path, lines) == 0


@pytest.mark.parametrize("gate", [cta, sleep_gate], ids=["check-then-act", "sleep"])
@pytest.mark.parametrize(
    ("rel", "scanned"),
    [
        ("app.py", True),
        ("blueprints/agent.py", True),
        ("services/agent/live_turns.py", True),
        ("broker/zerodha/api/order_api.py", True),
        ("broker/zerodha/streaming/zerodha_adapter.py", False),
        ("broker/zerodha/mapping/order_data.py", False),
        ("websocket_proxy/server.py", False),
        ("test/test_gthread_deploy_gates.py", False),
        ("scripts/gthread_gates.py", False),
        ("services/__pycache__/x.py", False),
        ("docs/gthread/README.md", False),
    ],
)
def test_a_named_file_is_scanned_only_when_the_tree_scan_covers_it(gate, rel, scanned):
    assert gate.in_scope(rel) is scanned


def test_named_repository_files_outside_the_scope_are_not_scanned(tmp_path, capsys):
    allowlist = tmp_path / "reviewed.txt"
    allowlist.write_text("", encoding="utf-8")
    this_file = str(ROOT / "test" / "test_gthread_deploy_gates.py")
    assert cta.main([this_file, "--quiet", "--allowlist", str(allowlist)]) == 0
    assert "check-then-act: 0 files" in capsys.readouterr().out


def test_with_paths_only_the_entries_for_scanned_or_missing_files_are_judged(tmp_path, capsys):
    path = _module(tmp_path, "lazy.py", LAZY_GLOBAL)
    display = path.resolve().as_posix()
    elsewhere = "utils/lazy.py::LazyInit.get::_value"
    gone = "services/this_file_does_not_exist.py::load::_cache"
    lines = [
        f"{display}::get_client::_client  # benign: test",
        f"{elsewhere}  # benign: test",
        f"{gone}  # benign: test",
    ]
    assert _run(cta, tmp_path, path, lines, ["--strict"]) == 1
    out = capsys.readouterr().out
    assert f"STALE {gone}" in out
    assert elsewhere not in out


def test_the_stale_check_reads_only_the_listed_files(tmp_path, capsys):
    path = _module(tmp_path, "lazy.py", LAZY_GLOBAL)
    display = path.resolve().as_posix()
    allowlist = tmp_path / "reviewed.txt"
    allowlist.write_text(f"{display}::get_client::_client  # benign: test\n", encoding="utf-8")
    assert cta.main(["--stale", "--allowlist", str(allowlist)]) == 0
    assert "1 entries, 0 stale" in capsys.readouterr().out

    allowlist.write_text(f"{display}::renamed::_client  # benign: test\n", encoding="utf-8")
    assert cta.main(["--stale", "--allowlist", str(allowlist)]) == 1
    out = capsys.readouterr().out
    assert f"STALE {display}::renamed::_client" in out


@pytest.mark.parametrize("gate", [cta, sleep_gate], ids=["check-then-act", "sleep"])
def test_the_stale_check_judges_an_entry_outside_the_scope_as_the_tree_scan_does(
    gate, tmp_path, monkeypatch, capsys
):
    monkeypatch.setattr(gate, "ROOT", tmp_path.resolve())
    source = """
        import time

        _client = None

        def get_client():
            global _client
            if _client is None:
                _client = object()
            return _client

        def poll():
            while True:
                time.sleep(0.25)
        """
    for folder in ("services", "test"):
        (tmp_path / folder).mkdir()
        _module(tmp_path / folder, "feed.py", source)
    site = "get_client::_client" if gate is cta else "poll"
    allowlist = tmp_path / "reviewed.txt"
    allowlist.write_text(
        f"services/feed.py::{site}  # benign: test\ntest/feed.py::{site}  # benign: test\n",
        encoding="utf-8",
    )

    assert gate.main(["--stale", "--allowlist", str(allowlist)]) == 1

    out = capsys.readouterr().out
    assert f"STALE test/feed.py::{site}" in out
    assert f"STALE services/feed.py::{site}" not in out


def test_a_sleep_entry_whose_site_moved_is_stale(tmp_path, capsys):
    path = _module(
        tmp_path,
        "loops.py",
        """
        from time import sleep

        def poll():
            while True:
                sleep(0.25)
        """,
    )
    display = path.resolve().as_posix()
    allowlist = tmp_path / "reviewed.txt"
    allowlist.write_text(f"{display}::old_poll  # benign: test\n", encoding="utf-8")
    assert sleep_gate.main(["--stale", "--allowlist", str(allowlist)]) == 1
    assert f"STALE {display}::old_poll" in capsys.readouterr().out


def test_a_failure_prints_the_fix_and_the_line_to_review_it_with(tmp_path, capsys):
    path = _module(tmp_path, "lazy.py", LAZY_GLOBAL)
    assert _run(cta, tmp_path, path, extra=["--quiet"]) == 1
    out = capsys.readouterr().out
    assert "utils.lazy.LazyInit" in out
    assert f"{path.resolve().as_posix()}::get_client::_client  # benign:" in out
    assert "REVIEWED" not in out


def test_a_sleep_under_a_lock_is_never_offered_a_review_line(tmp_path, capsys):
    path = _module(
        tmp_path,
        "held.py",
        """
        import time

        def connect(lock):
            with lock:
                time.sleep(1)
        """,
    )
    assert _run(sleep_gate, tmp_path, path, extra=["--quiet"]) == 1
    out = capsys.readouterr().out
    assert "release it, then wait" in out
    assert "# benign:" not in out


def _gates_command(reviewed: Path, *args):
    return subprocess.run(
        [
            sys.executable,
            str(ROOT / "scripts" / "gthread_gates.py"),
            "--reviewed",
            str(reviewed),
            *args,
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
        timeout=120,
    )


def test_the_runner_fails_on_a_finding_in_a_named_file(tmp_path):
    path = _module(tmp_path, "lazy.py", LAZY_GLOBAL)

    result = _gates_command(tmp_path, str(path))

    assert result.returncode == 1, result.stdout
    assert "lazy-global _client" in result.stdout
    assert "sleep gate: 1 files" in result.stdout


def test_the_runner_passes_clean_files_and_ignores_what_is_not_python(tmp_path):
    path = _module(
        tmp_path,
        "clean.py",
        """
        def add(a, b):
            return a + b
        """,
    )
    notes = tmp_path / "notes.md"
    notes.write_text("not python\n", encoding="utf-8")

    result = _gates_command(tmp_path, str(path), str(notes))

    assert result.returncode == 0, result.stdout
    assert "check-then-act: 1 files, 0 sites" in result.stdout
    assert "check-then-act reviewed list: 0 entries, 0 stale" in result.stdout


def test_the_runner_fails_on_a_stale_entry_in_the_lists_it_is_given(tmp_path):
    path = _module(
        tmp_path,
        "clean.py",
        """
        def add(a, b):
            return a + b
        """,
    )
    (tmp_path / sleep_gate.ALLOWLIST.name).write_text(
        "services/this_file_does_not_exist.py::poll  # benign: test\n", encoding="utf-8"
    )

    result = _gates_command(tmp_path, str(path))

    assert result.returncode == 1, result.stdout
    assert "sleep reviewed list: 1 entries, 1 stale" in result.stdout
    assert "STALE services/this_file_does_not_exist.py::poll" in result.stdout


@pytest.mark.parametrize(
    ("paths", "tree", "expected"),
    [
        (["a.py", "b.md"], False, [["a.py", "--strict", "--quiet"], ["--stale"]]),
        (["scripts/gthread_sleep_reviewed.txt"], False, [["--stale"]]),
        ([], False, [["--stale"]]),
        (["a.py"], True, [["--strict"]]),
    ],
)
def test_the_runner_scans_the_python_files_then_checks_the_reviewed_list(paths, tree, expected):
    assert gates.gate_arguments(paths, tree) == expected


def _pre_commit_hook() -> dict:
    config = yaml.safe_load((ROOT / ".pre-commit-config.yaml").read_text(encoding="utf-8"))
    hooks = [hook for repo in config["repos"] for hook in repo["hooks"]]
    return next(hook for hook in hooks if hook["id"] == "gthread-gates")


@pytest.mark.parametrize(
    ("path", "runs"),
    [
        ("blueprints/agent.py", True),
        ("test/test_gthread_deploy_gates.py", True),
        ("scripts/gthread_check_then_act_reviewed.txt", True),
        ("scripts/gthread_sleep_reviewed.txt", True),
        ("docs/gthread/README.md", False),
        ("frontend/src/main.tsx", False),
    ],
)
def test_pre_commit_runs_the_gates_on_python_files_and_the_reviewed_lists(path, runs):
    hook = _pre_commit_hook()
    assert bool(re.search(hook["files"], path)) is runs
    assert hook.get("pass_filenames", True) is True


def test_the_pre_commit_hook_command_fails_on_a_finding(tmp_path):
    hook = _pre_commit_hook()
    program, *arguments = shlex.split(hook["entry"])
    assert hook["language"] == "python" and program == "python"
    path = _module(tmp_path, "lazy.py", LAZY_GLOBAL)

    result = subprocess.run(
        [sys.executable, *arguments, "--reviewed", str(tmp_path), str(path)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
        timeout=120,
    )

    assert result.returncode == 1, result.stdout
    assert "lazy-global _client" in result.stdout
