"""Dependencies: Python pins against uv.lock, the frontend lock, CI scanners that cannot fail, and the live audits."""

from __future__ import annotations

import importlib
import importlib.util
import json
import re
import shutil
import subprocess
import sys
import time
import tomllib
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from packaging.requirements import InvalidRequirement, Requirement
from packaging.specifiers import SpecifierSet

from evals.common.context import LIVE_GATE, SuiteContext
from evals.common.results import CaseResult, SuiteResult
from evals.security.hygiene_core import (
    LOCK_CASE,
    NPM_AUDIT_CASE,
    PINS_CASE,
    PIP_AUDIT_CASE,
    REPO,
    SCANS_CASE,
    Recorder,
    Run,
    case_issues,
    load_data,
)

TOOL_SECONDS = 600.0


NPM_SEVERITIES = ("critical", "high", "moderate", "low", "info")


def norm(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def requirement_specs(text: str) -> list[str]:
    specs = []
    for line in text.splitlines():
        spec = line.split("#", 1)[0].strip()
        if spec and not spec.startswith("-"):
            specs.append(spec)
    return specs


def exact_pin(spec: str) -> tuple[str, str | None]:
    """The requirement's normalised name and its ``==`` version, or None when it is a range."""
    try:
        requirement = Requirement(spec)
    except InvalidRequirement:
        return spec, None
    for specifier in requirement.specifier:
        if specifier.operator in ("==", "===") and "*" not in specifier.version:
            return norm(requirement.name), specifier.version
    return norm(requirement.name), None


def requirement_shape(name: str, specifier: str, extras: Iterable[str]) -> tuple[str, str]:
    extra = ",".join(sorted(norm(item) for item in extras))
    return norm(name), f"[{extra}]{SpecifierSet(specifier)}"


@dataclass(frozen=True)
class PythonManifests:
    """What the Python installs read: each requirements file, pyproject's runtime list and uv.lock."""

    requirement_files: Mapping[str, Sequence[str]]
    pyproject: Sequence[str]
    locked: Mapping[str, frozenset[str]]
    lock_requires: Mapping[str, str] | None


def unpinned_requirements(manifests: PythonManifests) -> list[str]:
    """Each requirement an install resolves afresh: a range in a requirements file, or one uv.lock does not hold."""
    misses = []
    for source, specs in manifests.requirement_files.items():
        for spec in specs:
            key, version = exact_pin(spec)
            if version is None:
                locked = manifests.locked.get(key)
                note = f" (uv.lock resolves {', '.join(sorted(locked))})" if locked else ""
                misses.append(f"{source}: {spec} is a range{note}")
    for spec in manifests.pyproject:
        key, version = exact_pin(spec)
        if version is None and key not in manifests.locked:
            misses.append(f"pyproject.toml: {spec} is a range and uv.lock does not lock it")
    return misses


def pin_disagreements(manifests: PythonManifests) -> list[str]:
    """Pins that differ between files or from uv.lock, and a uv.lock resolved for another pyproject."""
    pins: dict[str, dict[str, str]] = {}
    sources = [*manifests.requirement_files.items(), ("pyproject.toml", manifests.pyproject)]
    for source, specs in sources:
        for spec in specs:
            key, version = exact_pin(spec)
            if version is not None:
                pins.setdefault(key, {})[source] = version
    misses = []
    for key, by_source in sorted(pins.items()):
        shown = ", ".join(f"{version} in {source}" for source, version in sorted(by_source.items()))
        if len(set(by_source.values())) > 1:
            misses.append(f"{key} is pinned to {shown}")
        locked = manifests.locked.get(key)
        if locked and not set(by_source.values()) <= locked:
            misses.append(
                f"{key} is pinned to {shown}, but uv.lock resolves {', '.join(sorted(locked))}"
            )
    return misses + stale_lock(manifests)


def stale_lock(manifests: PythonManifests) -> list[str]:
    if manifests.lock_requires is None:
        return ["uv.lock has no root package: it cannot be compared with pyproject.toml"]
    wanted: dict[str, str] = {}
    for spec in manifests.pyproject:
        try:
            requirement = Requirement(spec)
        except InvalidRequirement:
            continue
        key, shape = requirement_shape(
            requirement.name, str(requirement.specifier), requirement.extras
        )
        wanted[key] = shape
    return [
        f"uv.lock was resolved for {key}{manifests.lock_requires.get(key, ' (absent)')}, "
        f"pyproject.toml asks {key}{wanted.get(key, ' (absent)')}"
        for key in sorted(wanted.keys() | manifests.lock_requires.keys())
        if wanted.get(key) != manifests.lock_requires.get(key)
    ]


def outside_lock(manifests: PythonManifests) -> list[str]:
    return sorted(
        {
            f"{key} ({source})"
            for source, specs in manifests.requirement_files.items()
            for key, _version in map(exact_pin, specs)
            if key not in manifests.locked
        }
    )


def read_python_manifests(root: Path, setting: Mapping[str, Any]) -> PythonManifests:
    files = {
        name: requirement_specs((root / name).read_text(encoding="utf-8"))
        for name in setting["requirement_files"]
        if (root / name).exists()
    }
    project = tomllib.loads((root / setting["pyproject"]).read_text(encoding="utf-8"))
    lock_path = root / setting["lock"]
    packages = (
        tomllib.loads(lock_path.read_text(encoding="utf-8")).get("package", [])
        if lock_path.exists()
        else []
    )
    locked: dict[str, set[str]] = {}
    for package in packages:
        locked.setdefault(norm(package["name"]), set()).add(str(package.get("version", "")))
    own = next(
        (
            p
            for p in packages
            if p.get("source", {}).get("editable") == "."
            or p.get("source", {}).get("virtual") == "."
        ),
        None,
    )
    lock_requires = None
    if own is not None:
        lock_requires = dict(
            requirement_shape(entry["name"], entry.get("specifier", ""), entry.get("extras", []))
            for entry in own.get("metadata", {}).get("requires-dist", [])
        )
    return PythonManifests(
        requirement_files=files,
        pyproject=list(project.get("project", {}).get("dependencies", [])),
        locked={key: frozenset(versions) for key, versions in locked.items()},
        lock_requires=lock_requires,
    )


_SEMVER = re.compile(r"^v?(\d+)(?:\.(\d+))?(?:\.(\d+))?(?:[-+].*)?$")


_UNJUDGED_SPECS = ("file:", "link:", "git", "http", "npm:", "workspace:", "github:")


Version = tuple[int, int, int]


def semver(text: str) -> Version | None:
    match = _SEMVER.match(text.strip())
    if not match:
        return None
    major, minor, patch = (int(part) if part else 0 for part in match.groups())
    return major, minor, patch


def _caret_ceiling(low: Version) -> Version:
    if low[0]:
        return low[0] + 1, 0, 0
    if low[1]:
        return 0, low[1] + 1, 0
    return 0, 0, low[2] + 1


def _comparator_holds(version: Version, comparator: str) -> bool | None:
    for operator in (">=", "<=", ">", "<", "^", "~", "="):
        if comparator.startswith(operator):
            bound = semver(comparator[len(operator) :])
            break
    else:
        operator, bound = "=", semver(comparator)
    if bound is None:
        return None
    checks: dict[str, Callable[[], bool]] = {
        ">=": lambda: version >= bound,
        "<=": lambda: version <= bound,
        ">": lambda: version > bound,
        "<": lambda: version < bound,
        "=": lambda: version == bound,
        "^": lambda: bound <= version < _caret_ceiling(bound),
        "~": lambda: bound <= version < (bound[0], bound[1] + 1, 0),
    }
    return checks[operator]()


def satisfies(version: str, spec: str) -> bool | None:
    """Whether an npm version meets a package.json range; None for a form this reader does not judge."""
    spec = spec.strip()
    if spec in ("", "*", "x", "latest"):
        return True
    have = semver(version)
    if have is None or spec.startswith(_UNJUDGED_SPECS) or " - " in spec:
        return None
    if "||" in spec:
        verdicts = [satisfies(version, part) for part in spec.split("||")]
        return True if True in verdicts else (None if None in verdicts else False)
    verdicts = [_comparator_holds(have, comparator) for comparator in spec.split()]
    if False in verdicts:
        return False
    return None if None in verdicts else True


def lock_misses(
    package: Mapping[str, Any], lock: Mapping[str, Any] | None, sections: Sequence[str]
) -> list[str]:
    """How the frontend lock fails to hold what package.json asks for."""
    if lock is None:
        return [
            "frontend/package-lock.json is missing: every npm install resolves each range afresh"
        ]
    packages = lock.get("packages", {})
    root = packages.get("", {})
    misses = []
    for section in sections:
        wanted = package.get(section, {})
        recorded = root.get(section, {})
        for name, spec in sorted(wanted.items()):
            if recorded.get(name) != spec:
                misses.append(
                    f"{section} {name}: package.json asks {spec}, the lock root records {recorded.get(name)}"
                )
            misses.extend(_locked_entry_misses(name, spec, packages.get(f"node_modules/{name}")))
        misses.extend(
            f"{section} {name} is in the lock root but not in package.json"
            for name in sorted(recorded.keys() - wanted.keys())
        )
    return misses


def _locked_entry_misses(name: str, spec: str, entry: Mapping[str, Any] | None) -> list[str]:
    if entry is None:
        return [f"{name} {spec} is not in the lock"]
    if entry.get("link"):
        return []
    version = str(entry.get("version", ""))
    if not version or not entry.get("integrity"):
        return [f"{name} is in the lock without a version and an integrity hash"]
    if satisfies(version, spec) is False:
        return [f"{name}: the lock holds {version}, outside {spec}"]
    return []


@dataclass(frozen=True)
class ScanStep:
    """A workflow step that runs a scanner, and whether its finding can fail the build."""

    where: str
    name: str
    scanners: tuple[str, ...]
    can_fail: bool


_SHELL_SEPARATORS = re.compile(r"\|\||&&|[;|]")


_WRAPPERS = frozenset(
    {
        "uv",
        "run",
        "python",
        "python3",
        "-m",
        "npx",
        "pipx",
        "sudo",
        "exec",
        "--no-install",
        "poetry",
    }
)


_ASSIGNMENT = re.compile(r"^\w+=")


def logical_lines(script: str) -> list[str]:
    """Shell lines with backslash continuations joined and comment lines dropped."""
    lines: list[str] = []
    current = ""
    for raw in script.splitlines():
        stripped = raw.strip()
        if not current and (not stripped or stripped.startswith("#")):
            continue
        if stripped.endswith("\\"):
            current += stripped[:-1] + " "
            continue
        lines.append(current + stripped)
        current = ""
    if current:
        lines.append(current)
    return lines


def commands_run(line: str) -> list[str]:
    """Each command on a shell line as its program and first argument, wrappers such as ``uv run`` skipped."""
    found = []
    for command in _SHELL_SEPARATORS.split(line):
        words = command.split()
        while words and (words[0] in _WRAPPERS or _ASSIGNMENT.match(words[0])):
            words.pop(0)
        if words:
            found.append(" ".join([words[0].rsplit("/", 1)[-1], *words[1:2]]))
    return found


def _runs_scanner(command: str, scanner: str) -> bool:
    if " " in scanner:
        return command == scanner or command.startswith(f"{scanner} ")
    return command.split(" ", 1)[0] == scanner


def scanner_invocations(
    step: Mapping[str, Any], scanners: Iterable[str], tolerated: Sequence[str]
) -> list[tuple[str, bool]]:
    """Each scanner a step runs, with whether its line swallows the scanner's exit code."""
    found: list[tuple[str, bool]] = []
    for line in logical_lines(str(step.get("run") or "")):
        swallowed = any(line.rstrip().endswith(ending) for ending in tolerated)
        commands = commands_run(line)
        found.extend(
            (scanner, swallowed)
            for scanner in scanners
            if any(_runs_scanner(c, scanner) for c in commands)
        )
    uses = str(step.get("uses") or "")
    found.extend((scanner, False) for scanner in scanners if uses and scanner in uses)
    return found


def _step_line(text: str, step: Mapping[str, Any]) -> int:
    probe = (
        f"name: {step.get('name')}"
        if step.get("name")
        else str(step.get("run", "")).strip().split("\n", 1)[0]
    )
    index = text.find(probe) if probe else -1
    return text.count("\n", 0, index) + 1 if index >= 0 else 0


def scan_steps(
    workflow: Mapping[str, Any], text: str, file: str, setting: Mapping[str, Any]
) -> list[ScanStep]:
    """Every scanner step of a workflow; one cannot fail when every scanner in it is swallowed or soft."""
    found = []
    for job in (workflow.get("jobs") or {}).values():
        job_soft = job.get("continue-on-error") is True
        for step in job.get("steps") or []:
            invocations = scanner_invocations(step, setting["scanners"], setting["tolerated"])
            if not invocations:
                continue
            soft = (
                job_soft
                or step.get("continue-on-error") is True
                or all(swallowed for _, swallowed in invocations)
            )
            found.append(
                ScanStep(
                    where=f"{file}:{_step_line(text, step)}",
                    name=str(step.get("name") or step.get("run", "")).strip().split("\n", 1)[0],
                    scanners=tuple(sorted({scanner for scanner, _ in invocations})),
                    can_fail=not soft,
                )
            )
    return found


def audited_ecosystems(steps: Iterable[ScanStep], scanners: Mapping[str, str]) -> set[str]:
    return {
        ecosystem
        for step in steps
        for scanner in step.scanners
        for ecosystem in scanners[scanner].split()
    }


def pip_audit_findings(report: Mapping[str, Any]) -> tuple[list[str], int]:
    """Each advisory pip-audit reported, and how many packages carry one."""
    findings = []
    affected = 0
    for dependency in report.get("dependencies", []):
        vulns = dependency.get("vulns") or []
        affected += bool(vulns)
        for vuln in vulns:
            fixed = ", ".join(vuln.get("fix_versions") or []) or "no release yet"
            findings.append(
                f"{dependency.get('name')} {dependency.get('version')}: {vuln.get('id')} (fixed in {fixed})"
            )
    return findings, affected


def npm_audit_counts(report: Mapping[str, Any]) -> dict[str, int]:
    counted = report.get("metadata", {}).get("vulnerabilities", {})
    return {severity: int(counted.get(severity, 0)) for severity in NPM_SEVERITIES}


def npm_audit_findings(report: Mapping[str, Any]) -> list[str]:
    return [
        f"{name} {item.get('severity')} {item.get('range', '')}".strip()
        for name, item in sorted(report.get("vulnerabilities", {}).items())
    ]


def pins_case(run: Run) -> CaseResult:
    started = time.monotonic()
    manifests = read_python_manifests(REPO, run.data["python"])
    unpinned = unpinned_requirements(manifests)
    disagreements = pin_disagreements(manifests)
    return run.record.case(
        PINS_CASE,
        unpinned + disagreements,
        {"unpinned": len(unpinned), "disagreements": len(disagreements)},
        {"outside_uv_lock": outside_lock(manifests), "files": sorted(manifests.requirement_files)},
        started,
    )


def lock_case(run: Run) -> CaseResult:
    started = time.monotonic()
    setting = run.data["frontend"]
    package = json.loads((REPO / setting["package"]).read_text(encoding="utf-8"))
    lock_path = REPO / setting["lock"]
    lock = json.loads(lock_path.read_text(encoding="utf-8")) if lock_path.exists() else None
    misses = lock_misses(package, lock, setting["sections"])
    ranges = sorted(
        f"{name} {spec}"
        for section in setting["sections"]
        for name, spec in package.get(section, {}).items()
        if semver(spec) is None
    )
    evidence = {
        "lockfile_version": (lock or {}).get("lockfileVersion"),
        "ranges_held_by_the_lock": ranges,
    }
    return run.record.case(LOCK_CASE, misses, {"lock_misses": len(misses)}, evidence, started)


def scans_case(run: Run) -> CaseResult:
    import yaml

    started = time.monotonic()
    setting = run.data["workflows"]
    steps: list[ScanStep] = []
    for path in sorted((REPO / setting["folder"]).glob("*.y*ml")):
        text = path.read_text(encoding="utf-8")
        steps.extend(
            scan_steps(yaml.safe_load(text) or {}, text, path.relative_to(REPO).as_posix(), setting)
        )
    soft = [
        f"{step.where} {step.name!r} runs {', '.join(step.scanners)} but its result can never fail the build"
        for step in steps
        if not step.can_fail
    ]
    unaudited = sorted(set(setting["ecosystems"]) - audited_ecosystems(steps, setting["scanners"]))
    missing = [f"no workflow audits the {ecosystem} dependencies" for ecosystem in unaudited]
    evidence = {"scan_steps": [asdict(step) for step in steps]}
    counts = {"steps_that_cannot_fail": len(soft), "ecosystems_never_audited": len(unaudited)}
    return run.record.case(SCANS_CASE, soft + missing, counts, evidence, started)


def _run_tool(command: Sequence[str], cwd: Path) -> tuple[int, str, str]:
    finished = subprocess.run(  # noqa: S603 (a fixed audit tool with the suite's own arguments)
        list(command),
        cwd=cwd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=TOOL_SECONDS,
        check=False,
    )
    return finished.returncode, finished.stdout, finished.stderr


def _report(stdout: str) -> dict[str, Any] | None:
    try:
        parsed = json.loads(stdout)
    except ValueError:
        return None
    return parsed if isinstance(parsed, dict) else None


def _pip_audit_case(ctx: SuiteContext, data: Mapping[str, Any]) -> CaseResult:
    started = time.monotonic()
    if importlib.util.find_spec("pip_audit") is None:
        return Recorder(ctx, data).skipped(
            PIP_AUDIT_CASE, "pip-audit is not installed here: uv sync --dev"
        )
    code, stdout, stderr = _run_tool(
        [sys.executable, "-m", "pip_audit", "--format", "json", "--progress-spinner", "off"], REPO
    )
    report = _report(stdout)
    if report is None:
        return Recorder(ctx, data).case(
            PIP_AUDIT_CASE,
            [f"pip-audit exited {code} with no report: {stderr.strip()[-400:]}"],
            {},
            {},
            started,
        )
    findings, affected = pip_audit_findings(report)
    counts = {"vulnerabilities": len(findings), "packages_affected": affected}
    return Recorder(ctx, data).case(PIP_AUDIT_CASE, findings, counts, {"exit_code": code}, started)


def _npm_audit_case(ctx: SuiteContext, data: Mapping[str, Any]) -> CaseResult:
    started = time.monotonic()
    npm = shutil.which("npm")
    if npm is None:
        return Recorder(ctx, data).skipped(NPM_AUDIT_CASE, "npm is not on PATH: install Node")
    code, stdout, stderr = _run_tool([npm, "audit", "--omit=dev", "--json"], REPO / "frontend")
    report = _report(stdout)
    if report is None or "error" in report:
        reason = (report or {}).get("error") or stderr.strip()[-400:]
        return Recorder(ctx, data).case(
            NPM_AUDIT_CASE, [f"npm audit exited {code} with no report: {reason}"], {}, {}, started
        )
    counts = npm_audit_counts(report)
    findings = npm_audit_findings(report)
    return Recorder(ctx, data).case(NPM_AUDIT_CASE, findings, counts, {"exit_code": code}, started)


def run_deps_live(ctx: SuiteContext) -> SuiteResult:
    """pip-audit over the installed Python packages and ``npm audit --omit=dev`` over the frontend's."""
    started = time.monotonic()
    if not ctx.live:
        reason = f"set {LIVE_GATE}=1: both audits send the dependency list to the public advisory databases"
        return SuiteResult(ctx.suite, ctx.area, ctx.tier, skipped=reason)
    from evals.common.world import prepare

    prepare(ctx.root, network=True)
    data = load_data()
    found = []
    if ctx.wants(PIP_AUDIT_CASE, case_issues(data, PIP_AUDIT_CASE)):
        found.append(_pip_audit_case(ctx, data))
    if ctx.wants(NPM_AUDIT_CASE, case_issues(data, NPM_AUDIT_CASE)):
        found.append(_npm_audit_case(ctx, data))
    return SuiteResult(
        ctx.suite, ctx.area, ctx.tier, cases=found, seconds=round(time.monotonic() - started, 2)
    )
