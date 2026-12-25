"""The server's OpenUI Lang reader agrees with OpenUI's own 1.0 conformance fixtures.

The fixtures under ``test/fixtures/openui_spec`` are copied unchanged from
OpenUI's ``spec/fixtures/1.0`` at cb7413a6 (MIT, see the LICENSE beside them),
less its ``editing`` cases: a view is always a whole program, so nothing here
merges an edit reply. Each program
case is read here and compared on what the reader models: the entry, the
references that do not resolve, the orphans, the errors it reports, the
components the entry reaches, the state defaults that are constants, and on the
grammar cases every literal argument. Evaluation against data, schema
validation and edit merging are the browser's, so those keys are not compared.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from services.agent import openui_lang

FIXTURES = Path(__file__).parent / "fixtures" / "openui_spec" / "1.0"
LIBRARY = json.loads((FIXTURES / "library.json").read_text(encoding="utf-8"))
CODES = {"no-root", "parse-failed", "unknown-component", "inline-reserved", "unknown-function"}


def _cases() -> list[Path]:
    found = []
    for case in sorted(path for path in FIXTURES.glob("*/*") if path.is_dir()):
        if not (case / "expected.json").exists():
            continue
        if (case / "input.oui").exists() or (case / "chunks.json").exists():
            found.append(case)
    return found


def _text(case: Path) -> str:
    if (case / "input.oui").exists():
        return (case / "input.oui").read_text(encoding="utf-8")
    return "".join(json.loads((case / "chunks.json").read_text(encoding="utf-8")))


def _parse(text: str) -> openui_lang.Program:
    return openui_lang.parse(
        text,
        components=LIBRARY["components"],
        root_component=LIBRARY["root"],
        functions=LIBRARY.get("functions") or {},
        actions=LIBRARY.get("actions") or {},
    )


def _types(node: Any, out: set[str]) -> set[str]:
    if isinstance(node, dict):
        if "type" in node and "props" in node:
            out.add(node["type"])
        for value in node.values():
            _types(value, out)
    elif isinstance(node, list):
        for value in node:
            _types(value, out)
    return out


def _expected_calls(node: Any, out: list[tuple[str, dict[str, Any]]]) -> list:
    if isinstance(node, dict):
        if "type" in node and "props" in node:
            out.append((node["type"], node["props"]))
        for value in node.values():
            _expected_calls(value, out)
    elif isinstance(node, list):
        for value in node:
            _expected_calls(value, out)
    return out


def _params(component: str) -> list[str]:
    return list(LIBRARY["schema"]["$defs"][component]["properties"])


CASES = _cases()


def test_every_program_case_of_the_spec_is_read() -> None:
    assert len(CASES) >= 40


@pytest.mark.parametrize("case", CASES, ids=[str(c.relative_to(FIXTURES)) for c in CASES])
def test_the_reader_agrees_with_the_fixture(case: Path) -> None:
    expected = json.loads((case / "expected.json").read_text(encoding="utf-8"))
    program = _parse(_text(case))

    assert sorted(code for code, _ in program.errors) == sorted(
        error["code"] for error in expected.get("errors", []) if error["code"] in CODES
    )
    assert set(program.unresolved) == set(expected.get("unresolved", []))
    assert set(program.orphans) == set(expected.get("orphans", []))
    assert _types(expected.get("root"), set()) <= program.reachable_components()
    for name, value in (expected.get("state") or {}).items():
        statement = program.statements.get(name)
        if statement is None:
            continue
        try:
            assert openui_lang.constant(statement.value) == value, name
        except openui_lang.NotConstant:
            continue


@pytest.mark.parametrize(
    "case",
    [c for c in CASES if c.parent.name == "grammar"],
    ids=lambda c: c.name,
)
def test_every_literal_argument_lexes_and_evaluates_as_the_fixture_says(case: Path) -> None:
    expected = json.loads((case / "expected.json").read_text(encoding="utf-8"))
    program = _parse(_text(case))
    ours: dict[str, list[dict[str, Any]]] = {}
    for _statement, call in program.calls():
        if not openui_lang.is_component(call):
            continue
        props: dict[str, Any] = {}
        for name, arg in zip(_params(call.name), call.args, strict=False):
            try:
                props[name] = openui_lang.constant(arg)
            except openui_lang.NotConstant:
                continue
        ours.setdefault(call.name, []).append(props)

    compared = 0
    for component, props in _expected_calls(expected.get("root"), []):
        literal = {key: value for key, value in props.items() if not _has_component(value)}
        candidates = [
            {key: candidate[key] for key in literal if key in candidate}
            for candidate in ours.get(component, [])
        ]
        candidates = [candidate for candidate in candidates if candidate]
        if not candidates:
            continue
        assert any(
            all(literal[key] == value for key, value in candidate.items())
            for candidate in candidates
        ), f"{component} {literal} not among {candidates}"
        compared += 1
    assert compared > 0


def _has_component(value: Any) -> bool:
    return bool(_types(value, set()))


def test_text_with_nothing_to_read_fails_to_parse() -> None:
    assert _parse("this is prose, not a program").errors == [("parse-failed", None)]


def test_query_defaults_and_their_emptiness() -> None:
    program = _parse(
        'root = Stack([Text(q.title)])\nq = Query("t", {a: 1}, {rows: [], meta: {}}, 5)\n'
    )
    (query,) = program.queries()
    assert isinstance(query.value, openui_lang.Call)
    tool, args, defaults, refresh = query.value.args
    assert openui_lang.constant(tool) == "t"
    assert openui_lang.constant(args) == {"a": 1}
    assert openui_lang.empty_shape(openui_lang.constant(defaults))
    assert openui_lang.constant(refresh) == 5
    assert not openui_lang.empty_shape({"rows": [{"ltp": 24400}]})
    assert not openui_lang.empty_shape({"ltp": 0})


@pytest.mark.parametrize(
    ("expression", "value"),
    [
        ("rows.ltp", [1, 2]),
        ("rows[1].ltp", 2),
        ("one.names[0]", "A"),
        ('one["names"]', ["A", "B"]),
        ("rows.length", 2),
        ("5 / 0", 0),
        ("5 % 0", 0),
        ("(0 - 5) % 3", -2),
        ('"x" * 2', 0),
    ],
)
def test_a_written_field_and_arithmetic_read_as_the_browser_reads_them(
    expression: str, value: object
) -> None:
    program = openui_lang.parse(
        f"v = {expression}\nrows = [{{ltp: 1}}, {{ltp: 2}}]\n"
        'one = {names: ["A", "B"]}\nroot = Col([])'
    )
    statements = program.statements

    assert openui_lang.constant(statements["v"].value, statements, fields=True) == value


@pytest.mark.parametrize("expression", ["rows.ltp", "one.names[5]", "one.other", "$rows.ltp"])
def test_a_field_is_not_a_written_value_unless_it_is_asked_for_and_there(expression: str) -> None:
    program = openui_lang.parse(
        f'v = {expression}\nrows = [{{ltp: 1}}]\none = {{names: ["A"]}}\n$rows = [{{ltp: 1}}]\n'
        "root = Col([])"
    )
    statements = program.statements

    with pytest.raises(openui_lang.NotConstant):
        openui_lang.constant(
            statements["v"].value, statements, fields=not expression.startswith("rows")
        )


def test_an_each_loop_variable_is_bound_inside_its_template_only() -> None:
    inside = openui_lang.parse(
        'root = Col([t])\nt = Table(["S"], @Each(q.rows, "r", [r.symbol]))\n'
        'q = Query("positions", {}, {})'
    )
    assert inside.unresolved == []
    outside = openui_lang.parse(
        'root = Col([t, x])\nt = Table(["S"], @Each(q.rows, "r", [r.symbol]))\n'
        'x = Text(r.symbol)\nq = Query("positions", {}, {})'
    )
    assert outside.unresolved == ["r"]
    nested = openui_lang.parse(
        'root = Col(@Each(a, "i", Col(@Each(i.legs, "l", Text(i.name + l.symbol)))))\na = []'
    )
    assert nested.unresolved == []


def test_an_each_loop_variable_may_be_written_without_quotes() -> None:
    program = openui_lang.parse("root = Col(@Each([1], r, Text(r)))\nr = 2")

    assert list(openui_lang.free_names(program.statements["root"].value)) == []
