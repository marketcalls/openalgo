"""CI boots both web servers and runs the migration suite on supported hosts.

Before this, CI never started gunicorn at all: pytest only, and the one
container check overrode the entrypoint. These assertions keep the runtime and
platform jobs from being dropped or quietly softened.
"""

from __future__ import annotations

import ast
import importlib.util
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
CI = ROOT / ".github" / "workflows" / "ci.yml"


def _jobs() -> dict:
    return yaml.safe_load(CI.read_text(encoding="utf-8"))["jobs"]


def _script(job: dict) -> str:
    return "\n".join(str(step.get("run", "")) for step in job["steps"])


def test_the_boot_job_runs_the_real_launcher_under_both_web_servers():
    job = _jobs()["gunicorn-boot"]
    cells = job["strategy"]["matrix"]["include"]
    assert {cell["worker"] for cell in cells} == {"eventlet", "gthread"}
    assert any(cell["mode"] == "docker" and cell["stop-within"] <= 10 for cell in cells)
    script = _script(job)
    assert "bash install/openalgo-gunicorn.sh" in script
    assert "scripts/gthread_smoke.py" in script
    assert "--stop-within" in script and "--log gunicorn.log" in script
    assert "continue-on-error" not in job
    assert not any(step.get("continue-on-error") for step in job["steps"])


def test_the_eventlet_job_runs_every_eventlet_file_and_refuses_skips():
    job = _jobs()["eventlet-fallback"]
    script = _script(job)
    for name in (
        "test_eventlet_cross_thread_locks.py",
        "test_sqlite_lock_cooperative.py",
        "test_agent_stream_eventlet.py",
        "test_telegram_startup.py",
        "test_telegram_startup_isolation.py",
        "test_gthread_deploy_eventlet.py",
    ):
        assert f"test/{name}" in script
        assert (ROOT / "test" / name).is_file(), name
    assert "import eventlet, gunicorn" in script
    assert "--junitxml=eventlet.xml" in script
    assert "tests == 0 or skipped" in script


def test_the_gates_job_runs_both_static_gates_failing_on_stale_entries():
    script = _script(_jobs()["gthread-gates"])
    assert "scripts/gthread_check_then_act.py --strict" in script
    assert "scripts/gthread_sleep_gate.py --strict" in script


GATE_NAMES = ("gthread_check_then_act", "gthread_sleep_gate", "gthread_gates")
SUBPROCESS_CALLS = ("run", "Popen", "call", "check_call", "check_output")


def _runs_a_gate_over_the_tree(tree: ast.AST) -> list[int]:
    """Lines that call a gate's ``main`` with no paths, which scans the whole tree."""
    lines = []
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)):
            continue
        if node.func.attr not in ("main", "run"):
            continue
        first = node.args[0] if node.args else None
        if first is None or (isinstance(first, ast.List) and not first.elts):
            lines.append(node.lineno)
    return lines


def _words(node: ast.AST) -> set[str]:
    return {
        child.value
        for child in ast.walk(node)
        if isinstance(child, ast.Constant) and isinstance(child.value, str)
    }


def _reads_the_real_reviewed_lists(tree: ast.AST) -> list[int]:
    """Lines that run the gate runner without ``--reviewed``, or call a gate's
    ``main`` to judge stale entries without ``--allowlist``: both read the lists
    in ``scripts/``, so a stale entry there would fail the test."""
    lines = []
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Call) and node.args and isinstance(node.args[0], ast.List)):
            continue
        name = (
            node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", "")
        )
        words = _words(node.args[0])
        runs_the_runner = name in SUBPROCESS_CALLS and any(
            word.endswith("gthread_gates.py") for word in words
        )
        if runs_the_runner and "--reviewed" not in words:
            lines.append(node.lineno)
        if name == "main" and words & {"--stale", "--strict"} and "--allowlist" not in words:
            lines.append(node.lineno)
    return sorted(lines)


def test_a_gate_finding_fails_only_the_gates_job_and_lint_changed():
    """gthread-gates judges the tree and its reviewed lists; backend-lint-changed
    judges the files a branch changes. No test reads the real reviewed lists or
    scans the tree, so a finding or a stale entry fails no test job."""
    offenders = {}
    for path in sorted((ROOT / "test").glob("test_*.py")):
        source = path.read_text(encoding="utf-8")
        if not any(name in source for name in GATE_NAMES):
            continue
        tree = ast.parse(source)
        lines = _runs_a_gate_over_the_tree(tree) + _reads_the_real_reviewed_lists(tree)
        if lines:
            offenders[path.name] = lines
    assert offenders == {}
    for job_name, job in _jobs().items():
        if job_name != "gthread-gates":
            assert "scripts/gthread_check_then_act.py" not in _script(job), job_name
            assert "scripts/gthread_sleep_gate.py" not in _script(job), job_name
            assert "scripts/gthread_gates.py" not in _script(job), job_name
    assert "scripts/lint_changed.py" in _script(_jobs()["backend-lint-changed"])


@pytest.mark.parametrize(
    ("source", "flagged"),
    [
        ("gate.main([])", [1]),
        ("gate.main()", [1]),
        ('gate.main(["--stale"])', [1]),
        ('gate.main(["a.py", "--strict"])', [1]),
        ('gate.main(["--stale", "--allowlist", str(listed)])', []),
        ('run([sys.executable, "scripts/gthread_gates.py", "a.py"])', [1]),
        ('run([sys.executable, "scripts/gthread_gates.py", "--reviewed", str(d), "a.py"])', []),
        ('gate.main(["a.py", "--quiet"])', []),
        ('parametrize("rel", ["scripts/gthread_gates.py"])', []),
    ],
)
def test_the_layout_check_finds_a_test_that_reads_the_real_lists(source, flagged):
    tree = ast.parse(source)
    assert _runs_a_gate_over_the_tree(tree) + _reads_the_real_reviewed_lists(tree) == flagged


def test_lint_changed_judges_the_reviewed_lists_of_the_repository_it_lints(tmp_path, monkeypatch):
    from scripts import lint_changed

    reviewed = tmp_path / "scripts"
    reviewed.mkdir()
    monkeypatch.setattr(lint_changed, "REPO_ROOT", tmp_path)
    assert lint_changed.check_gthread([]) is True

    (reviewed / "gthread_sleep_reviewed.txt").write_text(
        "services/this_file_does_not_exist.py::poll  # benign: test\n", encoding="utf-8"
    )
    assert lint_changed.check_gthread([]) is False


def test_the_full_migration_suite_runs_on_linux_with_eventlet_installed():
    job = _jobs()["gthread-migration"]
    script = _script(job)
    assert job["runs-on"] == "ubuntu-latest"
    assert job["timeout-minutes"] <= 30
    assert '"eventlet==0.41.2"' in script
    assert "test/test_gthread_*.py" in script
    assert "--timeout=120" in script
    assert "--ignore" not in script and "-k " not in script
    assert not any(step.get("continue-on-error") for step in job["steps"])


def test_cross_platform_runtime_suite_covers_windows_mac_and_arm64():
    job = _jobs()["gthread-platforms"]
    assert {cell["runner"] for cell in job["strategy"]["matrix"]["include"]} == {
        "windows-latest",
        "macos-latest",
        "ubuntu-24.04-arm",
    }
    script = _script(job)
    for name in (
        "test_gthread_foundation_runtime.py",
        "test_gthread_foundation_lifecycle.py",
        "test_gthread_core_db_sessions.py",
        "test_gthread_core_shutdown.py",
        "test_gthread_core_proxy_mode.py",
        "test_gthread_hosts_chartink.py",
        "test_gthread_historify_lifecycle.py",
        "test_gthread_sandbox_funds.py",
        "test_gthread_sandbox_orders.py",
        "test_gthread_review_funds_cas_cleanup.py",
        "test_gthread_memory_auth_decrypt.py",
        "test_gthread_memory_order_updates.py",
        "test_gthread_memory_streaming.py",
        "test_gthread_memory_flow.py",
    ):
        assert f"test/{name}" in script
        assert (ROOT / "test" / name).is_file(), name
    assert job["timeout-minutes"] <= 30
    assert "uv run --no-sync python -m pytest" in script
    assert '"eventlet==0.41.2"' in script
    assert not any(step.get("continue-on-error") for step in job["steps"])


def test_every_agent_engine_test_runs_in_the_backend_job_and_on_every_platform():
    names = sorted(path.name for path in (ROOT / "test").glob("test_agent_engines_*.py"))
    names.append("test_gthread_agent_engine_pins.py")
    jobs = _jobs()
    for job_name in ("backend-test", "gthread-platforms"):
        script = _script(jobs[job_name])
        missing = [name for name in names if f"test/{name}" not in script]
        assert not missing, (job_name, missing)


def test_images_are_tagged_only_after_the_test_jobs_pass():
    jobs = _jobs()
    manifest = jobs["docker-manifest"]
    assert {
        "docker-build",
        "backend-lint",
        "backend-lint-changed",
        "backend-test",
        "frontend-build",
        "gunicorn-boot",
        "eventlet-fallback",
        "gthread-gates",
        "gthread-migration",
        "gthread-platforms",
    } <= set(manifest["needs"])
    assert not any(check in manifest["if"] for check in ("always()", "failure()", "cancelled()"))

    pushes = []
    for step in jobs["docker-build"]["steps"]:
        options = step.get("with", {})
        if "push=true" in str(options.get("outputs", "")) or options.get("push"):
            pushes.append(options)
    assert pushes
    for options in pushes:
        assert "push-by-digest=true" in options["outputs"]
        assert "tags" not in options


def _portable():
    path = ROOT / "scripts" / "gthread_portable.py"
    spec = importlib.util.spec_from_file_location("gthread_portable_under_test", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_local_portable_run_is_the_platform_jobs_own_command():
    files, options = _portable().job_command()
    script = _script(_jobs()["gthread-platforms"])
    assert len(files) > 100
    assert all(f"{name} " in script for name in files)
    assert all((ROOT / name).is_file() for name in files)
    assert "test/test_gthread_core_shutdown.py" in files
    assert options == ["-o", "addopts=", "--timeout=120", "-rs"]


@pytest.mark.parametrize("parts", [1, 3])
def test_the_local_parts_cover_every_portable_file_once(parts, capsys):
    portable = _portable()
    files, _ = portable.job_command()
    listed = []
    for part in range(1, parts + 1):
        assert portable.main(["--part", f"{part}/{parts}", "--list"]) == 0
        listed.extend(capsys.readouterr().out.split())
    assert sorted(listed) == sorted(files)
