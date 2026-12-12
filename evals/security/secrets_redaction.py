"""Every broker credential name is listed, and the log redaction the app installs masks each one.

The names come from the broker plugins' own key positions (dict keys, subscripts,
``.get`` and query strings). Each listed name and each composite header a plugin
builds is logged through the app's own console handler; a redaction the product
is known to miss has a case of its own (#668, #1853, #1854).
"""

from __future__ import annotations

import ast
import contextlib
import io
import logging
import re
import time
from collections import defaultdict
from collections.abc import Iterable, Iterator, Mapping, Sequence
from pathlib import Path
from typing import Any

from evals.common.context import SuiteContext
from evals.common.redact import forms
from evals.common.results import CaseResult, Measurement
from evals.security.secrets_common import (
    GROUP,
    REPO,
    canary,
    string_constant,
)

BROKER_ISSUES = [668, 1853, 1854]
NAMES_CASE = "secrets-broker-credential-names-listed"
REDACTION_CASE = "secrets-log-redaction-covers-broker-credentials"
COMPOSITE = "composite:"
LINE = "line"
_QUERY_NAME = re.compile(r"(?:^|[?&])([A-Za-z_][\w.-]*)=")
_NAME = re.compile(r"[A-Za-z_][\w.-]{0,40}")
_KEY_LOOKUPS = frozenset({"get", "pop", "setdefault"})
Pair = tuple[str, str]


def _key_constants(node: ast.AST) -> list[str | None]:
    if isinstance(node, ast.Dict):
        return [string_constant(key) for key in node.keys]
    if isinstance(node, ast.Subscript):
        return [string_constant(node.slice)]
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
        if node.func.attr in _KEY_LOOKUPS and node.args:
            return [string_constant(node.args[0])]
    return []


def key_names(source: str) -> set[str]:
    """The names a Python source uses as keys: dict keys, subscripts, ``.get``/``.pop``/``.setdefault`` and query-string names."""
    names: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        names.update(name for name in _key_constants(node) if name)
        text = string_constant(node) if isinstance(node, ast.Constant) else None
        if text:
            names.update(match.group(1) for match in _QUERY_NAME.finditer(text))
    return {name for name in names if _NAME.fullmatch(name)}


def unlisted(
    found: Mapping[str, set[str]], listed: Iterable[str], vocabulary: re.Pattern[str]
) -> list[str]:
    """Each credential-like name found that the data does not list, with the plugins using it."""
    known = set(listed)
    return [
        f"{name} ({', '.join(sorted(found[name]))}) looks like a credential and is not in "
        "credential_fields.json: list it under fields or not_credentials"
        for name in sorted(found, key=str.lower)
        if vocabulary.search(name) and name not in known
    ]


def render(template: str, name: str, value: str, key: str = "brokerappkey42") -> str:
    return template.replace("<name>", name).replace("<key>", key).replace("<value>", value)


def leaked(text: str, value: str) -> bool:
    return any(form in text for form in forms(value))


def field_pairs(fields: Sequence[Mapping[str, Any]], all_forms: Sequence[str]) -> list[Pair]:
    return [(str(item["name"]), form) for item in fields for form in item.get("forms", all_forms)]


def composite_pairs(composites: Sequence[Mapping[str, Any]]) -> list[Pair]:
    return [(COMPOSITE + str(item["id"]), LINE) for item in composites]


def expected_pairs(miss: Mapping[str, Any], pairs: Iterable[Pair]) -> set[Pair]:
    """The (name, form) pairs a known miss covers: every form of its fields, and its composites."""
    names = set(miss.get("fields", [])) | {COMPOSITE + c for c in miss.get("composites", [])}
    return {pair for pair in pairs if pair[0] in names}


def describe(pair: Pair) -> str:
    name, form = pair
    if name.startswith(COMPOSITE):
        return f"{name.removeprefix(COMPOSITE)}: the logged line kept the secret"
    return f"{name}: the {form} line kept the value"


def _located(misses: list[str]) -> list[str]:
    """``misses`` led by where the masking happens, so a reviewer knows what to change."""
    if not misses:
        return misses
    from evals.security.routes import handler_source
    from utils.logging import SensitiveDataFilter

    where = handler_source(SensitiveDataFilter.filter)
    return [f"{where} (SENSITIVE_PATTERNS) left these unmasked", *misses]


def unexpected(leaks: Iterable[Pair], expected: set[Pair]) -> list[str]:
    return [describe(pair) for pair in sorted(set(leaks) - expected)]


def broker_names(broker_dir: Path, generated: Sequence[str]) -> dict[str, set[str]]:
    found: dict[str, set[str]] = defaultdict(set)
    for path in sorted(broker_dir.rglob("*.py")):
        parts = path.relative_to(broker_dir).parts
        if len(parts) < 2 or path.name.endswith(tuple(generated)):
            continue
        for name in key_names(path.read_text(encoding="utf-8-sig")):
            found[name].add(parts[0])
    return found


def names_case(data: Mapping[str, Any]) -> CaseResult:
    vocabulary = re.compile(str(data["vocabulary"]))
    found = broker_names(REPO / "broker", data["generated_suffixes"])
    fields = {str(item["name"]) for item in data["fields"]}
    others = {str(item["name"]) for item in data["not_credentials"]}
    misses = unlisted(found, fields | others, vocabulary)
    misses += [
        f"{name} is listed both as a credential and as not one" for name in sorted(fields & others)
    ]
    credential_like = [name for name in found if vocabulary.search(name)]
    return CaseResult(
        id=NAMES_CASE,
        passed=not misses,
        why="A credential name a plugin sends or receives that nobody listed is a name nobody proved the log redaction masks.",
        group=GROUP,
        issues=BROKER_ISSUES,
        misses=misses,
        measurements=[Measurement("credential_fields", float(len(fields)), "names")],
        evidence=f"{len(credential_like)} credential-like names in key positions across broker/; "
        f"{len(fields)} listed as credentials, {len(others)} as not",
    )


@contextlib.contextmanager
def console_capture() -> Iterator[tuple[io.StringIO, int]]:
    """The app's own console handlers, with the redaction filter, writing into a buffer."""
    from utils.logging import SensitiveDataFilter

    buffer = io.StringIO()
    handlers = [
        handler
        for handler in logging.getLogger().handlers
        if type(handler) is logging.StreamHandler
        and any(isinstance(item, SensitiveDataFilter) for item in handler.filters)
    ]
    previous = [handler.stream for handler in handlers]
    for handler in handlers:
        handler.setStream(buffer)
    try:
        yield buffer, len(handlers)
    finally:
        for handler, stream in zip(handlers, previous, strict=True):
            handler.setStream(stream)


def _logged(logger: logging.Logger, buffer: io.StringIO, line: str) -> str:
    buffer.seek(0)
    buffer.truncate()
    logger.warning("%s", line)
    return buffer.getvalue()


def redaction_leaks(data: Mapping[str, Any], value: str) -> tuple[set[Pair], int]:
    """Every (name, form) whose canary survived the app's log path, and how many handlers carried it."""
    logger = logging.getLogger("broker.evals_secrets")
    templates: Mapping[str, str] = data["forms"]
    lines = {
        (str(item["name"]), form): render(templates[form], str(item["name"]), value)
        for item in data["fields"]
        for form in item.get("forms", list(templates))
    }
    lines.update(
        {
            (COMPOSITE + str(item["id"]), LINE): render(str(item["line"]), "", value)
            for item in data["composite_values"]
        }
    )
    with console_capture() as (buffer, handlers):
        leaks = {
            pair
            for pair, line in lines.items()
            if not handlers or leaked(_logged(logger, buffer, line), value)
        }
    return leaks, handlers


def redaction_cases(ctx: SuiteContext, data: Mapping[str, Any]) -> list[CaseResult]:
    wanted_misses = [m for m in data["known_misses"] if ctx.wants(m["case"], m.get("issues", []))]
    if not ctx.wants(REDACTION_CASE, BROKER_ISSUES) and not wanted_misses:
        return []
    # Never registered with ctx.secret: the eval worker masks a registered secret in every log
    # record before the app's own redaction runs, which would hide each miss this case measures.
    value = canary()
    started = time.monotonic()
    leaks, handlers = redaction_leaks(data, value)
    pairs = field_pairs(data["fields"], list(data["forms"])) + composite_pairs(
        data["composite_values"]
    )
    expected = {m["case"]: expected_pairs(m, pairs) for m in data["known_misses"]}
    seconds = round(time.monotonic() - started, 2)
    found: list[CaseResult] = []
    if ctx.wants(REDACTION_CASE, BROKER_ISSUES):
        misses = _located(unexpected(leaks, set().union(*expected.values())))
        if not handlers:
            misses.insert(0, "the app installed no console handler carrying SensitiveDataFilter")
        found.append(
            CaseResult(
                id=REDACTION_CASE,
                passed=not misses,
                why="A broker token, key or password logged under any listed name or header shape is masked before it reaches a log line.",
                group=GROUP,
                issues=BROKER_ISSUES,
                misses=misses,
                evidence=f"{len(pairs)} name and form pairs logged through the app's console handler; "
                f"{len(leaks)} kept the canary, {len(leaks) - len(misses)} of them known misses",
                evidence_path=ctx.write_evidence(
                    "secrets/redaction-leaks.json", sorted(map(list, leaks))
                ),
                seconds=seconds,
            )
        )
    found.extend(_known_miss_case(miss, expected[miss["case"]], leaks) for miss in wanted_misses)
    return found


def _known_miss_case(miss: Mapping[str, Any], expected: set[Pair], leaks: set[Pair]) -> CaseResult:
    still = sorted(expected & leaks)
    return CaseResult(
        id=str(miss["case"]),
        passed=not still,
        why=str(miss["why"]),
        group=GROUP,
        issues=[int(n) for n in miss.get("issues", [])],
        misses=_located([describe(pair) for pair in still]),
        evidence=f"{len(still)} of {len(expected)} pairs still keep the canary",
    )
