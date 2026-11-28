"""A chart setup save is read, checked and normalised before anything is stored.

The web saves its /trading setup with PUT /chart-sync/api/state. Everything a
device later reads comes out of what this parser lets through, so it is where
the limits, the private names, the API key and the web chart's view are dealt
with. The two fixtures are the bodies the design fixes; the web track's tests
read the same files.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from utils.chart_sync import document
from utils.chart_sync.document import (
    LIMITS,
    PRIVATE_NAMES,
    ChartSetupError,
    canonical_json,
    instrument_key,
    parse_save_request,
    sha256_hex,
)

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "chart_sync"
API_KEY = "a1b2c3d4" * 8


def _fixture(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def _raw(body) -> bytes:
    return json.dumps(body).encode("utf-8")


def _refused(raw: bytes, *, status: int = 400, reason: str = "malformed", **kwargs) -> str:
    with pytest.raises(ChartSetupError) as caught:
        parse_save_request(raw, **kwargs)
    assert caught.value.status == status
    assert caught.value.reason == reason
    return caught.value.message


def _first_run() -> dict:
    return _fixture("put_first_run.json")


def _with_drawing(doc: dict) -> dict:
    body = _first_run()
    body["drawings"] = {"grid": {"p0": {"NSE:INFY": doc}}}
    return body


def _count(value, depth: int = 1) -> tuple[int, int]:
    """(nodes, deepest level) the way the parser counts: the root is level 1."""
    nodes, deepest = 1, depth
    children = (
        value.values() if isinstance(value, dict) else value if isinstance(value, list) else ()
    )
    for child in children:
        n, d = _count(child, depth + 1)
        nodes += n
        deepest = max(deepest, d)
    return nodes, deepest


# ---------------------------------------------------------------------------
# The fixtures
# ---------------------------------------------------------------------------


def test_the_first_run_fixture_parses_into_three_entries_and_the_grid():
    request = parse_save_request((FIXTURES / "put_first_run.json").read_bytes())

    assert request.mode == "first_run"
    assert request.store_id is None
    assert request.base_revision is None
    assert request.writer == "q2Jx0bE1n9wYxk3a"
    assert request.library == "2.7.5"
    assert request.workspace_context == "grid"
    assert request.workspace_panes == [
        {"id": "p0", "instrument": "NSE_INDEX:NIFTY"},
        {"id": "p1", "instrument": "NSE:M%26M"},
    ]
    assert not request.workspace_too_large
    assert sorted((e.context, e.pane, e.instrument) for e in request.entries) == [
        ("grid", "p0", "NSE:INFY"),
        ("grid", "p0", "NSE_INDEX:NIFTY"),
        ("grid", "p1", "NSE:M%26M"),
    ]
    by_key = {e.instrument: e for e in request.entries}
    assert by_key["NSE:INFY"].empty is True
    assert by_key["NSE_INDEX:NIFTY"].empty is False
    for entry in request.entries:
        assert entry.text is not None
        assert entry.sha256 == sha256_hex(entry.text)
        assert entry.bytes == len(entry.text)
    assert request.preferences is not None
    assert json.loads(request.preferences) == {
        "timeframes": {"version": 1, "favorites": ["1m", "5m", "15m", "1h", "D"], "custom": []}
    }
    assert request.preferences_sha == sha256_hex(request.preferences)
    assert request.skipped == []
    assert request.present == {}
    assert request.delete_contexts == []
    assert request.removed_private == 0
    assert request.removed_api_key == 0


def test_the_replace_fixture_carries_a_delete_a_named_workspace_and_a_lone_surrogate():
    request = parse_save_request((FIXTURES / "put_replace.json").read_bytes())

    assert request.mode == "replace"
    assert request.store_id == "7f3a9c01b2d4e6f8"
    assert request.base_revision == 41
    assert request.workspace is None
    assert request.workspace_context is None
    assert request.preferences is None
    assert request.delete_contexts == ["ws:5b1d00e7c2aa9f13"]

    entries = {(e.context, e.pane, e.instrument): e for e in request.entries}
    delete = entries[("grid", "p0", "NSE:SBIN")]
    assert delete.text is None and delete.sha256 is None
    assert ("ws:0c4e7d21a9b3f655", "p0", "NSE:TCS") in entries

    infy = entries[("grid", "p0", "NSE:INFY")]
    # Stored escaped, so it hashes and round-trips instead of failing every
    # later save (finding 6).
    assert infy.text.isascii()
    assert "\\ud83d" in infy.text
    assert sha256_hex(infy.text) == infy.sha256
    assert json.loads(infy.text)["drawings"][0]["text"]["value"] == "Breakout \ud83d"
    assert canonical_json(json.loads(infy.text)) == infy.text


# ---------------------------------------------------------------------------
# Size, depth and nodes
# ---------------------------------------------------------------------------


def test_deep_nesting_is_a_400_not_a_500():
    _refused(b"[" * 100_000)
    _refused(b'{"mode": "replace", "workspace": ' + b"[" * 100_000 + b"]" * 100_000 + b"}")


def test_a_body_one_byte_over_a_mebibyte_is_refused_before_it_is_read():
    raw = _raw(_first_run())
    over = raw + b" " * (LIMITS["request"] + 1 - len(raw))
    assert len(over) == 1_048_577
    _refused(over, status=413, reason="request_too_large")

    exactly = raw + b" " * (LIMITS["request"] - len(raw))
    assert len(exactly) == 1_048_576
    assert parse_save_request(exactly).mode == "first_run"


def test_a_workspace_over_its_limit_is_skipped_and_the_drawings_still_go_through():
    def body_with_padding(size: int) -> dict:
        body = _first_run()
        body["workspace"]["panes"][0]["settings"]["note"] = "x" * size
        return body

    base = len(canonical_json(_first_run()["workspace"]))
    fits = body_with_padding(LIMITS["workspace"] - base - len(',"note":""'))
    assert len(canonical_json(fits["workspace"])) == LIMITS["workspace"]
    request = parse_save_request(_raw(fits))
    assert request.workspace is not None
    assert request.workspace_too_large is False

    over = body_with_padding(LIMITS["workspace"] - base - len(',"note":""') + 1)
    request = parse_save_request(_raw(over))
    assert request.workspace is None
    assert request.workspace_sha is None
    assert request.workspace_panes == []
    assert request.workspace_too_large is True
    assert len(request.entries) == 3


def test_a_drawings_document_over_its_limit_is_skipped_and_reported():
    def doc(size: int) -> dict:
        return {"version": 2, "drawings": [{"id": "d1", "label": "y" * size}]}

    shell = len(canonical_json(doc(0)))
    fits = _with_drawing(doc(LIMITS["document"] - shell))
    request = parse_save_request(_raw(fits))
    assert [e.bytes for e in request.entries] == [LIMITS["document"]]
    assert request.skipped == []

    over = _with_drawing(doc(LIMITS["document"] - shell + 1))
    request = parse_save_request(_raw(over))
    assert request.entries == []
    assert request.skipped == [
        {"context": "grid", "pane": "p0", "instrument": "NSE:INFY", "reason": "too_large"}
    ]
    assert request.workspace is not None


def test_the_node_limit_counts_every_value_and_refuses_one_more():
    def body_with(count: int) -> dict:
        body = _with_drawing({"version": 2, "drawings": [{"id": "d1", "pad": [0] * count}]})
        return body

    nodes, _ = _count(body_with(0))
    at_limit = body_with(LIMITS["nodes"] - nodes)
    assert _count(at_limit)[0] == LIMITS["nodes"]
    assert parse_save_request(_raw(at_limit)).entries

    _refused(_raw(body_with(LIMITS["nodes"] - nodes + 1)))


def test_the_depth_limit_allows_its_last_level_and_refuses_the_next():
    def body_with(levels: int) -> dict:
        nested: list = []
        for _ in range(levels):
            nested = [nested]
        body = _with_drawing({"version": 2, "drawings": [{"id": "d1", "props": nested}]})
        for name in ("workspace", "workspace_context", "preferences"):
            body.pop(name)
        return body

    _, base_depth = _count(body_with(0))
    at_limit = body_with(LIMITS["depth"] - base_depth)
    assert _count(at_limit)[1] == LIMITS["depth"]
    assert parse_save_request(_raw(at_limit)).entries

    _refused(_raw(body_with(LIMITS["depth"] - base_depth + 1)))


# ---------------------------------------------------------------------------
# Malformed bodies
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("literal", ["NaN", "Infinity", "-Infinity", "1e400", "-1e400"])
def test_non_finite_numbers_are_refused(literal):
    raw = _raw(_with_drawing({"version": 2, "drawings": [{"id": "d1", "price": 1}]}))
    _refused(raw.replace(b'"price": 1', b'"price": ' + literal.encode()))


@pytest.mark.parametrize(
    "raw",
    [b"[]", b'"replace"', b"null", b"12", b"{not json", b"\xff\xfe\x00", b""],
    ids=["array", "string", "null", "number", "broken", "not-utf8", "empty"],
)
def test_a_body_that_is_not_a_json_object_is_refused(raw):
    _refused(raw)


def _mutated(change) -> bytes:
    body = _first_run()
    change(body)
    return _raw(body)


MALFORMED_CASES = {
    "unknown mode": lambda b: b.update(mode="merge"),
    "no mode": lambda b: b.pop("mode"),
    "duplicate pane id": lambda b: b["workspace"]["panes"][1].update(id="p0"),
    "active pane names no pane": lambda b: b["workspace"].update(activePaneId="p9"),
    "pane id with a space": lambda b: b["workspace"]["panes"][1].update(id="p 1"),
    "no panes": lambda b: b["workspace"].update(panes=[]),
    "seventeen panes": lambda b: b["workspace"].update(
        panes=[dict(b["workspace"]["panes"][0], id=f"p{i}") for i in range(17)]
    ),
    "layout not an object": lambda b: b["workspace"].update(layout=[]),
    "sync missing": lambda b: b["workspace"].pop("sync"),
    "workspace not an object": lambda b: b.update(workspace=[1]),
    "workspace without its context": lambda b: b.pop("workspace_context"),
    "bad workspace context": lambda b: b.update(workspace_context="ws:XYZ"),
    "drawings version 1": lambda b: b["drawings"]["grid"]["p0"]["NSE:INFY"].update(version=1),
    "drawings version true": lambda b: b["drawings"]["grid"]["p0"]["NSE:INFY"].update(version=True),
    "drawings not a list": lambda b: b["drawings"]["grid"]["p0"]["NSE:INFY"].update(drawings={}),
    "document not an object": lambda b: b["drawings"]["grid"]["p0"].update({"NSE:INFY": [1]}),
    "context ws:XYZ": lambda b: b["drawings"].update({"ws:XYZ": {}}),
    "pane key with a space": lambda b: b["drawings"]["grid"].update({"p 0": {}}),
    "instrument with a space": lambda b: b["drawings"]["grid"]["p0"].update(
        {"NSE:TATA MOTORS": None}
    ),
    "instrument with two colons": lambda b: b["drawings"]["grid"]["p0"].update({"NSE:A:B": None}),
    "instrument too long": lambda b: b["drawings"]["grid"]["p0"].update(
        {"N" * 100 + ":" + "S" * 100: None}
    ),
    "seventeen contexts": lambda b: b["drawings"].update({f"ws:{i:016x}": {} for i in range(17)}),
    "present outside mirror": lambda b: b.update(present={"grid": {"p0": ["NSE:INFY"]}}),
    "delete the context on screen": lambda b: b.update(delete_contexts=["grid"]),
    "bad delete context": lambda b: b.update(delete_contexts=["nope"]),
    "bad store id": lambda b: b.update(store_id="XYZ"),
    "negative base revision": lambda b: b.update(base_revision=-1),
    "boolean base revision": lambda b: b.update(base_revision=True),
    "short writer": lambda b: b.update(writer="abc"),
    "no writer": lambda b: b.pop("writer"),
    "bad library": lambda b: b.update(library="2.7"),
    "unknown preference": lambda b: b["preferences"].update(theme="dark"),
    "timeframes version 2": lambda b: b["preferences"]["timeframes"].update(version=2),
    "timeframes favourites not a list": lambda b: b["preferences"]["timeframes"].update(
        favorites="1m"
    ),
    "preferences over the limit": lambda b: b["preferences"]["timeframes"].update(
        custom=["x" * LIMITS["preferences"]]
    ),
}


@pytest.mark.parametrize("change", MALFORMED_CASES.values(), ids=MALFORMED_CASES.keys())
def test_a_malformed_save_is_a_400(change):
    _refused(_mutated(change))


def test_present_is_read_for_a_mirror_save():
    body = _first_run()
    body["mode"] = "mirror"
    body["present"] = {"grid": {"p0": ["NSE:INFY", "NSE_INDEX:NIFTY"], "p1": []}}
    request = parse_save_request(_raw(body))
    assert request.mode == "mirror"
    assert request.present == {"grid": {"p0": ["NSE:INFY", "NSE_INDEX:NIFTY"], "p1": []}}

    body["present"] = {"grid": {"p0": ["NSE:A:B"]}}
    _refused(_raw(body))


# ---------------------------------------------------------------------------
# Private names, the API key and the web chart's view
# ---------------------------------------------------------------------------


def test_the_private_names_are_the_librarys_list():
    assert PRIVATE_NAMES == frozenset(
        {
            "__proto__",
            "prototype",
            "constructor",
            "apikey",
            "secret",
            "clientsecret",
            "apisecret",
            "password",
            "passwordhash",
            "token",
            "accesstoken",
            "refreshtoken",
            "authtoken",
            "authorization",
            "credentials",
            "credential",
            "auth",
            "armed",
            "oneclick",
            "orders",
            "positions",
            "balances",
            "balance",
            "accountbalance",
            "accountid",
            "account",
        }
    )


@pytest.mark.parametrize("name", ["apikey", "API_KEY", "access-token", "armed", "oneClick"])
def test_private_names_are_removed_at_every_depth(name):
    body = _first_run()
    body["workspace"][name] = "w"
    body["workspace"]["panes"][0]["chart"]["indicators"][0]["settings"][name] = 1
    body["workspace"]["panes"][0]["settings"]["list"] = [{name: True, "keep": 1}]
    body["drawings"]["grid"]["p0"]["NSE_INDEX:NIFTY"]["drawings"][0]["props"] = {name: "p"}
    body["preferences"][name] = "x"

    request = parse_save_request(_raw(body))

    assert request.removed_private == 5
    workspace = json.loads(request.workspace)
    assert name not in workspace
    assert name not in workspace["panes"][0]["chart"]["indicators"][0]["settings"]
    assert workspace["panes"][0]["settings"]["list"] == [{"keep": 1}]
    nifty = next(e for e in request.entries if e.instrument == "NSE_INDEX:NIFTY")
    assert json.loads(nifty.text)["drawings"][0]["props"] == {}
    assert json.loads(request.preferences) == _first_run()["preferences"]


def test_instrument_keys_and_pane_ids_are_never_taken_for_private_names():
    body = _first_run()
    body["drawings"] = {"grid": {"auth": {"TOKEN": {"version": 2, "drawings": []}}}}
    request = parse_save_request(_raw(body))
    assert [(e.pane, e.instrument) for e in request.entries] == [("auth", "TOKEN")]
    assert request.removed_private == 0


def test_the_api_key_is_removed_from_every_string_that_holds_it():
    body = _first_run()
    body["workspace"]["panes"][0]["chart"]["indicators"][0]["settings"]["feed"] = API_KEY
    body["workspace"]["panes"][1]["settings"]["url"] = f"https://x/?apikey={API_KEY}&a=1"
    drawing = body["drawings"]["grid"]["p0"]["NSE_INDEX:NIFTY"]["drawings"][0]
    drawing["text"] = {"value": f"key {API_KEY}"}
    drawing["tags"] = ["ok", API_KEY]

    request = parse_save_request(_raw(body), secrets=[API_KEY])

    assert request.removed_api_key == 4
    assert API_KEY not in request.workspace
    assert all(API_KEY not in e.text for e in request.entries)
    workspace = json.loads(request.workspace)
    assert workspace["panes"][0]["chart"]["indicators"][0]["settings"]["feed"] == ""
    assert workspace["panes"][1]["settings"]["url"] == ""
    nifty = json.loads(next(e for e in request.entries if e.instrument == "NSE_INDEX:NIFTY").text)
    assert nifty["drawings"][0]["text"] == {"value": ""}
    assert nifty["drawings"][0]["tags"] == ["ok", ""]


def test_without_a_key_nothing_is_counted_and_an_empty_secret_matches_nothing():
    request = parse_save_request(_raw(_first_run()), secrets=["", None])
    assert request.removed_api_key == 0
    assert json.loads(request.workspace)["panes"][0]["symbol"] == "NIFTY"


def test_alerts_drawings_and_the_view_are_removed_from_every_pane():
    body = _first_run()
    for pane in body["workspace"]["panes"]:
        pane["chart"]["alerts"] = {"version": 1, "alerts": [{"id": "a1"}]}
        pane["chart"]["drawings"] = {"version": 2, "drawings": []}
        pane["chart"]["viewport"] = {"from": 1, "to": 2}
        pane["chart"]["barSpacing"] = 7.5

    workspace = json.loads(parse_save_request(_raw(body)).workspace)

    for pane in workspace["panes"]:
        for name in ("alerts", "drawings", "viewport", "barSpacing"):
            assert name not in pane["chart"]
        assert pane["chart"]["indicators"]


def test_the_workspace_fingerprint_leaves_out_the_selected_pane():
    first = parse_save_request(_raw(_first_run()))
    body = _first_run()
    body["workspace"]["activePaneId"] = "p1"
    second = parse_save_request(_raw(body))

    assert first.workspace != second.workspace
    assert first.workspace_sha == second.workspace_sha

    body["workspace"]["panes"][1]["interval"] = "1h"
    assert parse_save_request(_raw(body)).workspace_sha != first.workspace_sha


# ---------------------------------------------------------------------------
# Canonical JSON and instrument keys
# ---------------------------------------------------------------------------


def test_canonical_json_is_ordered_compact_and_ascii():
    one = {"b": 1, "a": {"y": [1, 2], "x": "₹ \ud83d"}}
    two = {"a": {"x": "₹ \ud83d", "y": [1, 2]}, "b": 1}
    assert canonical_json(one) == canonical_json(two)
    assert canonical_json(one) == '{"a":{"x":"\\u20b9 \\ud83d","y":[1,2]},"b":1}'
    assert canonical_json(one).isascii()
    with pytest.raises(ValueError):
        canonical_json({"x": float("nan")})
    assert sha256_hex("abc") == "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"


@pytest.mark.parametrize(
    ("exchange", "symbol", "key"),
    [
        ("NSE", "M&M", "NSE:M%26M"),
        ("NSE_INDEX", "NIFTY", "NSE_INDEX:NIFTY"),
        ("NFO", "NIFTY28MAR2420800CE", "NFO:NIFTY28MAR2420800CE"),
        ("NSE", "BAJAJ-AUTO", "NSE:BAJAJ-AUTO"),
        ("BSE", "A B(1)!*'~.", "BSE:A%20B(1)!*'~."),
        ("", "NIFTY", "NIFTY"),
        (" NSE ", " INFY ", "NSE:INFY"),
        ("NSE", "₹", "NSE:%E2%82%B9"),
    ],
)
def test_instrument_key_follows_the_librarys_rule(exchange, symbol, key):
    assert instrument_key(exchange, symbol) == key


def test_a_pane_without_a_symbol_has_no_current_instrument():
    body = _first_run()
    body["workspace"]["panes"][1]["symbol"] = ""
    request = parse_save_request(_raw(body))
    assert request.workspace_panes[1] == {"id": "p1", "instrument": None}


# ---------------------------------------------------------------------------
# Every refusal is a sentence for a trader
# ---------------------------------------------------------------------------


def test_no_refusal_names_a_status_code_a_field_or_an_exception():
    messages = {_refused(_mutated(change)) for change in MALFORMED_CASES.values()}
    messages.add(_refused(b"[" * 100_000))
    messages.add(_refused(b"NaN"))
    messages.add(_refused(b" " * (LIMITS["request"] + 1), status=413, reason="request_too_large"))
    for message in messages:
        assert message.endswith(".")
        assert message[0].isupper()
        assert not re.search(r"\b[1-5]\d\d\b", message), message
        assert not re.search(r"Error|Exception|JSON|\bnull\b|[\[\]{}_]", message), message
        assert not re.search(r"\b[a-z]+\.[a-z]+\b", message), message
    assert messages == {document.MALFORMED_MESSAGE, document.TOO_LARGE_MESSAGE}
