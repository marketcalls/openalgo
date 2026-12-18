"""What every hygiene case shares: the data, the recorder, the run, the child builds and the source reader.

``hygiene.json`` holds what is expected; :class:`Recorder` turns a case's
findings into a result whose counts the suite's ratchets let only fall.
"""

from __future__ import annotations

import ast
import json
import os
import subprocess
import sys
import time
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from evals.common.context import SuiteContext
from evals.common.results import CaseResult, Measurement

if TYPE_CHECKING:
    from evals.security.suite import World


REPO = Path(__file__).resolve().parents[2]


DATA_FILE = Path(__file__).with_name("hygiene.json")


CHILD_MODULE = "evals.security.hygiene"


CHILD_SECONDS = 300.0


MAX_MISSES = 40


HEADERS_CASE = "hygiene-security-headers"


COOKIES_CASE = "hygiene-cookie-flags"


CORS_CASE = "hygiene-cors-disabled-honoured"


SOCKETIO_CASE = "hygiene-socketio-foreign-origin"


PINS_CASE = "hygiene-python-pins"


LOCK_CASE = "hygiene-frontend-lock"


SCANS_CASE = "hygiene-security-scans-can-fail"


PERSIST_CASE = "secrets-browser-storage-holds-no-key"


CSRF_CASE = "hygiene-csrf-switch-warns"


BINDS_CASE = "hygiene-socket-binds"


PIP_AUDIT_CASE = "hygiene-pip-audit"


NPM_AUDIT_CASE = "hygiene-npm-audit"


HTTPS_CHILD = "https"


CSRF_CHILD = "csrf-off"


_SOURCE_NEEDLES = (
    ".bind(",
    "bind_to_random_port",
    "serve(",
    "start_server(",
    ".run(",
    "make_server(",
    "run_simple(",
    "cross_origin",
    "CORS(",
    "set_cookie(",
    "emit",
)


def load_data(path: Path = DATA_FILE) -> dict[str, Any]:
    data: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return data


def case_issues(data: Mapping[str, Any], case_id: str) -> tuple[int, ...]:
    return tuple(int(number) for number in data["cases"][case_id].get("issues", []))


def lower_keys(headers: Mapping[str, str]) -> dict[str, str]:
    return {name.lower(): value for name, value in headers.items()}


def _capped(misses: Sequence[str]) -> list[str]:
    if len(misses) <= MAX_MISSES:
        return list(misses)
    return [
        *misses[:MAX_MISSES],
        f"and {len(misses) - MAX_MISSES} more, listed in the evidence file",
    ]


@dataclass(frozen=True)
class Recorder:
    """Turns what a case found into its result, with the case's why, group and issues from the data."""

    ctx: SuiteContext
    data: Mapping[str, Any]

    def case(
        self,
        case_id: str,
        misses: Sequence[str],
        counts: Mapping[str, int],
        evidence: Mapping[str, Any],
        started: float,
    ) -> CaseResult:
        """Passed when nothing was missed; each count a measurement; the full record as evidence."""
        meta = self.data["cases"][case_id]
        return CaseResult(
            id=case_id,
            passed=not misses,
            why=str(meta["why"]),
            group=str(meta["group"]),
            misses=_capped([f"where to fix: {meta['where']}", *misses] if misses else []),
            measurements=[
                Measurement(name, float(value), "count") for name, value in counts.items()
            ],
            evidence=", ".join(f"{name} {value}" for name, value in counts.items()),
            evidence_path=self.ctx.write_evidence(
                f"{case_id}.json", {"misses": list(misses), **evidence}
            ),
            issues=list(case_issues(self.data, case_id)),
            seconds=round(time.monotonic() - started, 2),
        )

    def skipped(self, case_id: str, reason: str) -> CaseResult:
        meta = self.data["cases"][case_id]
        return CaseResult(
            id=case_id,
            passed=False,
            why=str(meta["why"]),
            group=str(meta["group"]),
            skipped=reason,
            issues=list(case_issues(self.data, case_id)),
        )


@dataclass(frozen=True)
class SourceFile:
    where: str
    text: str


def product_sources(
    root: Path, skip_dirs: Collection[str], needles: Sequence[str] = _SOURCE_NEEDLES
) -> list[SourceFile]:
    """Every Python file of the product that mentions one of ``needles``, with its repo-relative path."""
    found: list[SourceFile] = []
    for folder, dirs, files in os.walk(root):
        dirs[:] = sorted(name for name in dirs if name not in skip_dirs)
        for name in sorted(files):
            if not name.endswith(".py"):
                continue
            path = Path(folder) / name
            text = path.read_text(encoding="utf-8", errors="replace")
            if any(needle in text for needle in needles):
                found.append(SourceFile(path.relative_to(root).as_posix(), text))
    return found


def parse_source(source: SourceFile) -> ast.Module | None:
    try:
        return ast.parse(source.text)
    except SyntaxError:
        return None


def dotted_name(node: ast.expr) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        base = dotted_name(node.value)
        return f"{base}.{node.attr}" if base else node.attr
    return ""


def last_name(node: ast.expr) -> str:
    return dotted_name(node).rpartition(".")[2]


@dataclass
class Child:
    """A second app build running in a process of its own."""

    mode: str
    process: subprocess.Popen[bytes]
    out: Path
    log: Path
    result: dict[str, Any] | None = field(default=None)

    def wait(self, seconds: float = CHILD_SECONDS) -> dict[str, Any]:
        if self.result is not None:
            return self.result
        try:
            self.process.wait(timeout=seconds)
        except subprocess.TimeoutExpired:
            self.stop()
            self.result = {
                "error": f"the {self.mode} app did not finish within {seconds:g}s; see {self.log}"
            }
            return self.result
        if self.out.exists():
            self.result = json.loads(self.out.read_text(encoding="utf-8"))
        else:
            tail = self.log.read_text(encoding="utf-8", errors="replace").strip().splitlines()[-5:]
            self.result = {
                "error": f"the {self.mode} app exited {self.process.returncode}: {' | '.join(tail)}"
            }
        return self.result

    def stop(self) -> None:
        if self.process.poll() is None:
            self.process.kill()
            self.process.wait(timeout=30)


def start_child(root: Path, mode: str) -> Child:
    where = root / f"hygiene-{mode}"
    where.mkdir(parents=True, exist_ok=True)
    out = where / "result.json"
    log = where / "child.log"
    with log.open("wb") as sink:
        process = subprocess.Popen(  # noqa: S603 (this interpreter running this module, with paths the suite chose)
            [sys.executable, "-m", CHILD_MODULE, mode, str(where), str(out)],
            cwd=REPO,
            stdout=sink,
            stderr=subprocess.STDOUT,
        )
    return Child(mode, process, out, log)


class ChildQueue:
    """The second builds, run one at a time so a run never holds more than two built apps in memory."""

    def __init__(self, root: Path, modes: Sequence[str]) -> None:
        self.root = root
        self.modes = frozenset(modes)
        self.waiting = list(modes)
        self.started: dict[str, Child] = {}
        self.advance()

    def advance(self) -> None:
        """Start the next build once the one running has exited."""
        if self.waiting and all(
            child.process.poll() is not None for child in self.started.values()
        ):
            mode = self.waiting.pop(0)
            self.started[mode] = start_child(self.root, mode)

    def result(self, mode: str) -> dict[str, Any]:
        if mode not in self.modes:
            return {}
        while mode not in self.started:
            for child in self.started.values():
                child.wait()
            self.advance()
        return self.started[mode].wait()

    def stop(self) -> None:
        self.waiting.clear()
        for child in self.started.values():
            child.stop()


@dataclass
class Run:
    """One pass of the hygiene cases: the data, the wanted cases, and the inputs they share."""

    ctx: SuiteContext
    world: World
    data: dict[str, Any]
    wanted: set[str]
    children: ChildQueue
    _trees: list[tuple[SourceFile, ast.Module]] | None = None

    @property
    def record(self) -> Recorder:
        return Recorder(self.ctx, self.data)

    def trees(self) -> list[tuple[SourceFile, ast.Module]]:
        """Every product module that mentions a listener, a CORS call, a cookie or an emit, parsed once."""
        if self._trees is None:
            sources = product_sources(REPO, set(self.data["source_scan"]["skip_dirs"]))
            self._trees = [
                (source, tree) for source in sources if (tree := parse_source(source)) is not None
            ]
        return self._trees
