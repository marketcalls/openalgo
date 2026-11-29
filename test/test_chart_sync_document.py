"""A chart setup save is read, checked and normalised before anything is stored.

The web saves its /trading setup with PUT /chart-sync/api/state. Everything a
device later reads comes out of what this parser lets through, so it is where
the limits, the private names, every credential the server holds and the web
chart's view are dealt with. Only the envelope can refuse a save; everything
inside it (the workspace, the preferences, the custom ids, every drawings
entry) is taken or skipped with a reason, and the rest of the save goes on.
The two PUT fixtures are the bodies the design fixes; the web track's tests
read the same files, and ``versions.json`` pins the accepted versions.
"""

from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path

import pytest

from utils.chart_sync import document
from utils.chart_sync.document import (
    ACCEPTED_VERSIONS,
    CUSTOM_FILE_RE,
    LIMITS,
    PRIVATE_CONTAINS,
    PRIVATE_EQUALS,
    PRIVATE_NAMES,
    SCRUB_VERSION,
    ChartSetupError,
    canonical_json,
    instrument_key,
    parse_save_request,
    scrub,
    sha256_hex,
    workspace_fingerprint,
)

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "test" / "fixtures" / "chart_sync"
API_KEY = "a1b2c3d4" * 8
BROKER_TOKEN = "eyJhbGciOiJIUzI1NiJ9.brokerBody.sig-part_42"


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


def _with_drawing(doc, instrument: str = "NSE:INFY") -> dict:
    body = _first_run()
    body["drawings"] = {"grid": {"p0": {instrument: doc}}}
    return body


def _skips(request) -> dict:
    return {(s["context"], s["pane"], s["instrument"]): s["reason"] for s in request.skipped}


def _keys(request) -> list:
    return sorted(e.key for e in request.entries)


def _count(value) -> int:
    """Every value of the tree, the root object included."""
    nodes = 1
    children = (
        value.values() if isinstance(value, dict) else value if isinstance(value, list) else ()
    )
    for child in children:
        nodes += _count(child)
    return nodes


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
    assert request.workspace_status == "present"
    assert request.workspace_panes == [
        {"id": "p0", "instrument": "NSE_INDEX:NIFTY"},
        {"id": "p1", "instrument": "NSE:M%26M"},
    ]
    assert _keys(request) == [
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
        assert entry.acked_at is None
    assert request.preferences_status == "present"
    assert json.loads(request.preferences) == {
        "timeframes": {"version": 1, "favorites": ["1m", "5m", "15m", "1h", "D"], "custom": []}
    }
    assert request.preferences_sha == sha256_hex(request.preferences)
    assert request.custom_ids_status == "absent"
    assert request.custom_ids is None and request.custom_ids_sha is None
    assert request.skipped == []
    assert request.present == {}
    assert request.delete_contexts == []
    assert request.removed_private == 0
    assert request.removed_credentials == 0


def test_the_replace_fixture_carries_a_delete_a_named_workspace_and_a_lone_surrogate():
    request = parse_save_request((FIXTURES / "put_replace.json").read_bytes())

    assert request.mode == "replace"
    assert request.store_id == "7f3a9c01b2d4e6f8"
    assert request.base_revision == 41
    assert request.workspace is None
    assert request.workspace_status == "absent"
    assert request.workspace_context is None
    assert request.preferences is None
    assert request.preferences_status == "absent"
    assert request.delete_contexts == ["ws:5b1d00e7c2aa9f13"]

    entries = {e.key: e for e in request.entries}
    delete = entries[("grid", "p0", "NSE:SBIN")]
    assert delete.text is None and delete.sha256 is None
    assert ("ws:0c4e7d21a9b3f655", "p0", "NSE:TCS") in entries

    infy = entries[("grid", "p0", "NSE:INFY")]
    # Stored escaped, so it hashes and round-trips instead of failing every
    # later save (first review, finding 6).
    assert infy.text.isascii()
    assert "\\ud83d" in infy.text
    assert sha256_hex(infy.text) == infy.sha256
    assert json.loads(infy.text)["drawings"][0]["text"]["value"] == "Breakout \ud83d"
    assert canonical_json(json.loads(infy.text)) == infy.text


def test_every_member_name_in_both_fixtures_survives_the_name_rule():
    for name in ("put_first_run.json", "put_replace.json"):
        body = _fixture(name)
        request = parse_save_request(_raw(body))
        assert request.removed_private == 0, name
        if request.workspace is not None:
            stored = json.loads(request.workspace)
            expected = body["workspace"]
            assert stored == expected
        for entry in request.entries:
            if entry.text is not None:
                assert (
                    json.loads(entry.text)
                    == body["drawings"][entry.context][entry.pane][entry.instrument]
                )


# ---------------------------------------------------------------------------
# The constants are pinned to versions.json and the design
# ---------------------------------------------------------------------------


def test_accepted_versions_and_the_scrub_version_equal_versions_json():
    pinned = _fixture("versions.json")

    assert ACCEPTED_VERSIONS == {
        "envelope": tuple(pinned["envelope"]),
        "chart_state": tuple(pinned["chart_state"]),
        "drawings": tuple(pinned["drawings"]),
        "timeframes": tuple(pinned["timeframes"]),
    }
    assert SCRUB_VERSION == pinned["scrub"]
    assert document.VERSION in ACCEPTED_VERSIONS["envelope"]
    assert document.LIBRARY == pinned["library"]


def test_the_limits_are_the_designs():
    assert LIMITS == {
        "request": 1_048_576,
        "entries": 1_000,
        "workspace": 524_288,
        "document": 524_288,
        "preferences": 65_536,
        "custom_ids": 512,
        "nodes": 250_000,
        "depth": 64,
        "contexts": 16,
        "panes": 16,
        "instruments": 2_000,
        "stored_drawings": 8_388_608,
    }


def test_the_custom_file_rule_is_the_custom_indicators_rule():
    source = (ROOT / "blueprints" / "custom_indicators.py").read_text(encoding="utf-8")
    match = re.search(r'_SAFE_NAME = re\.compile\(r"([^"]+)"\)', source)
    assert match, "blueprints/custom_indicators.py no longer defines _SAFE_NAME the same way"
    assert CUSTOM_FILE_RE.pattern == match.group(1)


# ---------------------------------------------------------------------------
# Size, entries, nodes and depth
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


def _many_entries(count: int) -> dict:
    body = _first_run()
    body["drawings"] = {"grid": {"p0": {f"NSE:S{i}": None for i in range(count)}}}
    return body


def test_a_thousand_entries_parse_and_one_more_is_too_large():
    assert len(parse_save_request(_raw(_many_entries(1_000))).entries) == 1_000
    _refused(_raw(_many_entries(1_001)), status=413, reason="request_too_large")


def test_the_entry_limit_counts_across_contexts_and_panes():
    body = _first_run()
    body["drawings"] = {
        "grid": {f"p{p}": {f"NSE:S{i}": None for i in range(100)} for p in range(6)},
        "draft": {f"p{p}": {f"NSE:S{i}": None for i in range(100)} for p in range(5)},
    }
    _refused(_raw(body), status=413, reason="request_too_large")


def test_the_node_limit_counts_every_value_and_refuses_one_more():
    def body_with(count: int) -> dict:
        return _with_drawing({"version": 2, "drawings": [{"id": "d1", "pad": [0] * count}]})

    nodes = _count(body_with(0))
    at_limit = body_with(LIMITS["nodes"] - nodes)
    assert _count(at_limit) == LIMITS["nodes"]
    assert parse_save_request(_raw(at_limit)).entries

    _refused(_raw(body_with(LIMITS["nodes"] - nodes + 1)), status=413, reason="request_too_large")


def _nested(levels: int):
    value: list = []
    for _ in range(levels - 1):
        value = [value]
    return value


def test_depth_is_counted_per_part_and_a_deeper_entry_is_skipped():
    # The document is level 1, its drawings list 2, a drawing 3, "props" 4.
    def doc(levels: int) -> dict:
        return {"version": 2, "drawings": [{"id": "d1", "props": _nested(levels)}]}

    body = _first_run()
    body["drawings"]["grid"]["p0"]["NSE:AT"] = doc(LIMITS["depth"] - 3)
    body["drawings"]["grid"]["p0"]["NSE:OVER"] = doc(LIMITS["depth"] - 2)
    request = parse_save_request(_raw(body))

    keys = _keys(request)
    assert ("grid", "p0", "NSE:AT") in keys
    assert ("grid", "p0", "NSE:OVER") not in keys
    assert _skips(request) == {("grid", "p0", "NSE:OVER"): "invalid"}
    assert len(keys) == 4
    assert request.workspace_status == "present"


def test_a_workspace_and_preferences_deeper_than_the_limit_are_skipped():
    body = _first_run()
    body["workspace"]["panes"][0]["settings"]["deep"] = _nested(LIMITS["depth"])
    body["preferences"]["timeframes"]["custom"] = _nested(LIMITS["depth"])
    request = parse_save_request(_raw(body))

    assert request.workspace_status == "invalid"
    assert request.workspace is None
    assert request.workspace_context == "grid"
    assert request.preferences_status == "invalid"
    assert len(request.entries) == 3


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
    assert request.workspace_status == "present"

    over = body_with_padding(LIMITS["workspace"] - base - len(',"note":""') + 1)
    request = parse_save_request(_raw(over))
    assert request.workspace is None
    assert request.workspace_sha is None
    assert request.workspace_panes == []
    assert request.workspace_status == "too_large"
    # The context still travels: it is stored even when its workspace is not.
    assert request.workspace_context == "grid"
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


def test_preferences_over_their_limit_are_skipped_not_refused():
    body = _first_run()
    body["preferences"]["timeframes"]["custom"] = ["x" * LIMITS["preferences"]]
    request = parse_save_request(_raw(body))

    assert request.preferences_status == "too_large"
    assert request.preferences is None
    assert request.workspace_status == "present"
    assert len(request.entries) == 3


# ---------------------------------------------------------------------------
# Only the envelope refuses a save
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


ENVELOPE_CASES = {
    "unknown mode": lambda b: b.update(mode="merge"),
    "no mode": lambda b: b.pop("mode"),
    "bad workspace context": lambda b: b.update(workspace_context="ws:XYZ"),
    "workspace context not a string": lambda b: b.update(workspace_context=["grid"]),
    "bad store id": lambda b: b.update(store_id="XYZ"),
    "negative base revision": lambda b: b.update(base_revision=-1),
    "boolean base revision": lambda b: b.update(base_revision=True),
    "short writer": lambda b: b.update(writer="abc"),
    "no writer": lambda b: b.pop("writer"),
    "bad library": lambda b: b.update(library="2.7"),
    "drawings not an object": lambda b: b.update(drawings=[1]),
    "a context not an object": lambda b: b["drawings"].update(grid=[1]),
    "a pane not an object": lambda b: b["drawings"]["grid"].update(p0=["NSE:INFY"]),
    "present outside mirror": lambda b: b.update(present={"grid": {"p0": ["NSE:INFY"]}}),
    "acked_at outside first run": lambda b: b.update(
        mode="replace", acked_at={"grid": {"p0": {"NSE:INFY": "2026-11-20T04:01:13Z"}}}
    ),
    "acked_at not an object of objects": lambda b: b.update(acked_at={"grid": ["NSE:INFY"]}),
    "delete_contexts not a list": lambda b: b.update(delete_contexts="ws:0c4e7d21a9b3f655"),
    "bad delete context": lambda b: b.update(delete_contexts=["nope"]),
}


@pytest.mark.parametrize("change", ENVELOPE_CASES.values(), ids=ENVELOPE_CASES.keys())
def test_a_malformed_envelope_is_a_400(change):
    _refused(_mutated(change))


def test_present_must_be_an_object_of_objects_of_lists():
    body = _first_run()
    body["mode"] = "mirror"
    body["present"] = {"grid": {"p0": "NSE:INFY"}}
    _refused(_raw(body))
    body["present"] = {"grid": ["p0"]}
    _refused(_raw(body))


def test_one_bad_entry_of_each_kind_is_skipped_while_the_rest_of_the_body_stores():
    body = _first_run()
    grid = body["drawings"]["grid"]
    grid["p0"]["NSE:V4"] = {"version": 4, "drawings": []}
    grid["p0"]["NSE:TATA MOTORS"] = {"version": 2, "drawings": []}
    grid["p 1"] = {"NSE:TCS": {"version": 2, "drawings": []}}
    body["drawings"]["ws:XYZ"] = {"p0": {"NSE:TCS": {"version": 2, "drawings": []}}}
    grid["p0"]["NSE:DEEP"] = {"version": 2, "drawings": [{"id": "d", "props": _nested(70)}]}
    grid["p0"]["NSE:V1"] = {"version": 1, "drawings": []}
    grid["p0"]["NSE:VBOOL"] = {"version": True, "drawings": []}
    grid["p0"]["NSE:LIST"] = [{"id": "d"}]
    grid["p0"]["NSE:NOLIST"] = {"version": 2, "drawings": {}}
    grid["p0"]["NSE:A:B"] = None
    grid["p0"]["N" * 100 + ":" + "S" * 100] = None

    request = parse_save_request(_raw(body))

    assert _keys(request) == [
        ("grid", "p0", "NSE:INFY"),
        ("grid", "p0", "NSE_INDEX:NIFTY"),
        ("grid", "p1", "NSE:M%26M"),
    ]
    assert _skips(request) == {
        ("grid", "p0", "NSE:V4"): "unsupported_version",
        ("grid", "p0", "NSE:V1"): "unsupported_version",
        ("grid", "p0", "NSE:TATA MOTORS"): "invalid",
        ("grid", "p 1", "NSE:TCS"): "invalid",
        ("ws:XYZ", "p0", "NSE:TCS"): "invalid",
        ("grid", "p0", "NSE:DEEP"): "invalid",
        ("grid", "p0", "NSE:VBOOL"): "invalid",
        ("grid", "p0", "NSE:LIST"): "invalid",
        ("grid", "p0", "NSE:NOLIST"): "invalid",
        ("grid", "p0", "NSE:A:B"): "invalid",
        ("grid", "p0", "N" * 100 + ":" + "S" * 100): "invalid",
    }
    assert request.workspace_status == "present"
    assert request.preferences_status == "present"


def test_version_three_drawings_are_accepted():
    request = parse_save_request(_raw(_with_drawing({"version": 3, "drawings": [], "groups": []})))
    assert _keys(request) == [("grid", "p0", "NSE:INFY")]


def test_the_seventeenth_context_and_pane_of_a_body_are_skipped():
    body = _first_run()
    body["drawings"] = {f"ws:{i:016x}": {"p0": {"NSE:A": None}} for i in range(17)}
    request = parse_save_request(_raw(body))
    assert len(request.entries) == 16
    assert _skips(request) == {(f"ws:{16:016x}", "p0", "NSE:A"): "invalid"}

    body["drawings"] = {"grid": {f"p{i}": {"NSE:A": None} for i in range(17)}}
    request = parse_save_request(_raw(body))
    assert len(request.entries) == 16
    assert _skips(request) == {("grid", "p16", "NSE:A"): "invalid"}


WORKSPACE_CASES = {
    "duplicate pane id": lambda b: b["workspace"]["panes"][1].update(id="p0"),
    "active pane names no pane": lambda b: b["workspace"].update(activePaneId="p9"),
    "pane id with a space": lambda b: b["workspace"]["panes"][1].update(id="p 1"),
    "no panes": lambda b: b["workspace"].update(panes=[]),
    "seventeen panes": lambda b: b["workspace"].update(
        panes=[dict(b["workspace"]["panes"][0], id=f"p{i}") for i in range(17)]
    ),
    "a pane not an object": lambda b: b["workspace"]["panes"].append("p2"),
    "layout not an object": lambda b: b["workspace"].update(layout=[]),
    "sync missing": lambda b: b["workspace"].pop("sync"),
    "workspace not an object": lambda b: b.update(workspace=[1]),
    "workspace without its context": lambda b: b.pop("workspace_context"),
}


@pytest.mark.parametrize("change", WORKSPACE_CASES.values(), ids=WORKSPACE_CASES.keys())
def test_a_workspace_of_the_wrong_shape_is_skipped_and_the_drawings_parse(change):
    request = parse_save_request(_mutated(change))

    assert request.workspace_status == "invalid"
    assert request.workspace is None
    assert request.workspace_sha is None
    assert request.workspace_panes == []
    assert len(request.entries) == 3
    assert request.preferences_status == "present"


PREFERENCE_CASES = {
    "unknown preference": lambda b: b["preferences"].update(theme="dark"),
    "preferences not an object": lambda b: b.update(preferences=["1m"]),
    "timeframes version 2": lambda b: b["preferences"]["timeframes"].update(version=2),
    "timeframes version true": lambda b: b["preferences"]["timeframes"].update(version=True),
    "favourites not a list": lambda b: b["preferences"]["timeframes"].update(favorites="1m"),
    "custom missing": lambda b: b["preferences"]["timeframes"].pop("custom"),
}


@pytest.mark.parametrize("change", PREFERENCE_CASES.values(), ids=PREFERENCE_CASES.keys())
def test_preferences_of_another_shape_are_skipped(change):
    request = parse_save_request(_mutated(change))

    assert request.preferences_status == "invalid"
    assert request.preferences is None
    assert request.workspace_status == "present"
    assert len(request.entries) == 3


def test_custom_ids_are_read_and_checked():
    body = _first_run()
    body["custom_ids"] = {"vwap_bands": "vwap_bands.js", "ema": "my_ema.js", "a.b:c-1": "x.js"}
    request = parse_save_request(_raw(body))
    assert request.custom_ids_status == "present"
    assert json.loads(request.custom_ids) == body["custom_ids"]
    assert request.custom_ids_sha == sha256_hex(request.custom_ids)

    for bad in (
        ["ema"],
        {"ema": "my_ema.py"},
        {"ema": ".hidden.js"},
        {"bad id": "x.js"},
        {"ema": 1},
        {f"id{i}": "x.js" for i in range(LIMITS["custom_ids"] + 1)},
    ):
        body["custom_ids"] = bad
        request = parse_save_request(_raw(body))
        assert request.custom_ids_status == "invalid", bad
        assert request.custom_ids is None
        assert len(request.entries) == 3

    body["custom_ids"] = {f"id{i}": "x.js" for i in range(LIMITS["custom_ids"])}
    assert parse_save_request(_raw(body)).custom_ids_status == "present"


def test_acked_at_is_read_for_a_first_run_and_a_bad_time_is_none():
    body = _first_run()
    body["acked_at"] = {
        "grid": {
            "p0": {"NSE_INDEX:NIFTY": "2026-11-20T04:01:13Z", "NSE:INFY": "yesterday"},
            "p1": {"NSE:M%26M": "2026-11-21T09:30:00.250+05:30"},
        }
    }
    request = parse_save_request(_raw(body))
    acked = {e.instrument: e.acked_at for e in request.entries}

    assert acked["NSE_INDEX:NIFTY"] == datetime(2026, 11, 20, 4, 1, 13)
    assert acked["NSE:INFY"] is None
    assert acked["NSE:M%26M"] == datetime(2026, 11, 21, 4, 0, 0, 250_000)


def test_present_is_read_for_a_mirror_save():
    body = _first_run()
    body["mode"] = "mirror"
    body["present"] = {"grid": {"p0": ["NSE:INFY", "NSE_INDEX:NIFTY", "NSE:INFY"], "p1": []}}
    request = parse_save_request(_raw(body))
    assert request.mode == "mirror"
    assert request.present == {"grid": {"p0": ["NSE:INFY", "NSE_INDEX:NIFTY"], "p1": []}}


def test_delete_contexts_naming_the_context_on_screen_is_left_to_the_merge():
    body = _first_run()
    body["delete_contexts"] = ["grid", "ws:0c4e7d21a9b3f655", "ws:0c4e7d21a9b3f655"]
    request = parse_save_request(_raw(body))
    assert request.delete_contexts == ["grid", "ws:0c4e7d21a9b3f655"]


def test_a_context_alone_is_accepted():
    body = {"mode": "replace", "writer": "q2Jx0bE1n9wYxk3a", "library": "2.7.5"}
    body["workspace_context"] = "ws:0c4e7d21a9b3f655"
    request = parse_save_request(_raw(body))
    assert request.workspace_context == "ws:0c4e7d21a9b3f655"
    assert request.workspace_status == "absent"
    assert request.entries == []


# ---------------------------------------------------------------------------
# Private names, every credential and the web chart's view
# ---------------------------------------------------------------------------


def test_the_private_names_are_the_librarys_list_plus_the_wider_rule():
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
    assert PRIVATE_CONTAINS == (
        "token",
        "secret",
        "password",
        "passwd",
        "passphrase",
        "apikey",
        "privatekey",
        "credential",
        "webhook",
    )
    assert PRIVATE_EQUALS == frozenset({"pin", "mpin", "totp", "otp", "jwt", "bearer"})


WIDER_NAMES = [
    "botToken",
    "apiToken",
    "brokerApiKey",
    "x-api-key",
    "telegram_bot_token",
    "apiKeyValue",
    "webhookUrl",
    "totp",
    "pin",
    # Pinned so that relaxing the contains rule is a deliberate change.
    "tokenCount",
    "MPIN",
    "client-secret-2",
    "privateKey",
    "user_passphrase",
]


@pytest.mark.parametrize("name", WIDER_NAMES)
def test_names_like_a_key_or_token_are_removed_at_every_depth(name):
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


@pytest.mark.parametrize("name", ["opinion", "spinner", "pinned", "otpLength", "tokenizer_x"])
def test_names_that_only_look_alike_are_decided_by_the_rule(name):
    body = _first_run()
    body["workspace"]["panes"][0]["settings"][name] = 1
    workspace = json.loads(parse_save_request(_raw(body)).workspace)
    kept = name in workspace["panes"][0]["settings"]
    # "pin", "otp" are exact matches only; "token" is contained.
    assert kept is (name != "tokenizer_x")


def test_instrument_keys_and_pane_ids_are_never_taken_for_private_names():
    body = _first_run()
    body["drawings"] = {"grid": {"auth": {"TOKEN": {"version": 2, "drawings": []}}}}
    request = parse_save_request(_raw(body))
    assert [(e.pane, e.instrument) for e in request.entries] == [("auth", "TOKEN")]
    assert request.removed_private == 0


def test_every_credential_is_removed_as_a_value_and_as_a_name():
    body = _first_run()
    body["workspace"]["panes"][0]["chart"]["indicators"][0]["settings"]["feed"] = API_KEY
    body["workspace"]["panes"][1]["settings"]["url"] = f"https://x/?k={API_KEY}&a=1"
    body["workspace"]["panes"][1]["settings"][f"cfg_{API_KEY}"] = 1
    drawing = body["drawings"]["grid"]["p0"]["NSE_INDEX:NIFTY"]["drawings"][0]
    drawing["text"] = {"value": f"key {BROKER_TOKEN}"}
    drawing["tags"] = ["ok", BROKER_TOKEN]
    drawing["meta"] = {BROKER_TOKEN: "x", "keep": "y"}
    body["preferences"]["timeframes"]["custom"] = [f"x{API_KEY}"]
    body["custom_ids"] = {"ok_id": "ok.js", f"id{API_KEY[:20]}": "bad.js"}

    request = parse_save_request(_raw(body), secrets=[API_KEY, BROKER_TOKEN, API_KEY[:20]])

    assert request.removed_credentials == 8
    assert request.removed_private == 0
    texts = [request.workspace, request.preferences, request.custom_ids] + [
        e.text for e in request.entries
    ]
    for text in texts:
        assert API_KEY not in text and BROKER_TOKEN not in text and API_KEY[:20] not in text
    workspace = json.loads(request.workspace)
    assert workspace["panes"][0]["chart"]["indicators"][0]["settings"]["feed"] == ""
    assert workspace["panes"][1]["settings"] == {"canvas.grid.vertLines": False, "url": ""}
    nifty = json.loads(next(e for e in request.entries if e.instrument == "NSE_INDEX:NIFTY").text)
    assert nifty["drawings"][0]["text"] == {"value": ""}
    assert nifty["drawings"][0]["tags"] == ["ok", ""]
    assert nifty["drawings"][0]["meta"] == {"keep": "y"}
    assert json.loads(request.preferences)["timeframes"]["custom"] == [""]
    assert json.loads(request.custom_ids) == {"ok_id": "ok.js"}


def test_a_credential_in_an_entrys_keys_removes_the_entry():
    body = _first_run()
    body["drawings"]["grid"]["p0"][f"NSE:{API_KEY[:30]}"] = {"version": 2, "drawings": []}
    body["drawings"]["grid"][f"p{API_KEY[:8]}"] = {"NSE:X": {"version": 2, "drawings": []}}

    request = parse_save_request(_raw(body), secrets=[API_KEY[:30], API_KEY[:8]])

    assert request.removed_credentials == 2
    assert len(request.entries) == 3
    assert all(API_KEY[:8] not in "".join(e.key) for e in request.entries)
    assert all(API_KEY[:8] not in json.dumps(s) for s in request.skipped)


def test_a_numeric_credential_is_removed_from_numbers_too():
    body = _with_drawing(
        {"version": 2, "drawings": [{"id": "d1", "price": 123456789, "time": 1764300600}]}
    )
    request = parse_save_request(_raw(body), secrets=["123456789"])
    doc = json.loads(request.entries[0].text)
    assert doc["drawings"][0] == {"id": "d1", "price": "", "time": 1764300600}
    assert request.removed_credentials == 1


@pytest.mark.parametrize(
    "written",
    # Each is read as 12345678.0 and stored as that text, but none spells the
    # key in the request: an exponent, a capital one, and a rounding.
    [b"1.2345678e7", b"1234567.8E1", b"12345677.99999999999"],
)
def test_a_numeric_credential_is_removed_however_the_number_is_written(written):
    body = _with_drawing({"version": 2, "drawings": [{"id": "d1", "price": 0}]})
    raw = _raw(body).replace(b'"price": 0', b'"price": ' + written, 1)
    assert b"12345678" not in raw

    request = parse_save_request(raw, secrets=["12345678"])

    assert request.removed_credentials == 1
    assert "12345678" not in request.entries[0].text
    assert json.loads(request.entries[0].text)["drawings"][0] == {"id": "d1", "price": ""}


def test_an_escaped_credential_is_found_too():
    secret = "Zq9wLm3Xc8Vb"
    raw = _raw(_first_run()).replace(
        b'"canvas.grid.vertLines": false',
        b'"note": "' + "".join(f"\\u{ord(c):04x}" for c in secret).encode() + b'"',
        1,
    )
    request = parse_save_request(raw, secrets=[secret])
    assert request.removed_credentials == 1
    assert secret not in request.workspace


def test_short_and_missing_credentials_match_nothing():
    request = parse_save_request(_raw(_first_run()), secrets=["", None, "short", "1234567"])
    assert request.removed_credentials == 0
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


def test_the_workspace_fingerprint_covers_the_context_and_not_the_selected_pane():
    first = parse_save_request(_raw(_first_run()))
    body = _first_run()
    body["workspace"]["activePaneId"] = "p1"
    second = parse_save_request(_raw(body))

    assert first.workspace != second.workspace
    assert first.workspace_sha == second.workspace_sha

    body["workspace_context"] = "draft"
    other_context = parse_save_request(_raw(body))
    assert other_context.workspace == second.workspace
    assert other_context.workspace_sha != first.workspace_sha

    workspace = json.loads(first.workspace)
    assert first.workspace_sha == workspace_fingerprint("grid", workspace)
    assert first.workspace_sha == sha256_hex(
        canonical_json(
            {
                "context": "grid",
                "workspace": {k: v for k, v in workspace.items() if k != "activePaneId"},
            }
        )
    )

    body["workspace"]["panes"][1]["interval"] = "1h"
    assert parse_save_request(_raw(body)).workspace_sha != other_context.workspace_sha


def test_scrub_applies_the_same_rule_to_a_stored_part():
    stored = {
        "version": 2,
        "drawings": [{"id": "d1", "botToken": "x", "text": {"value": f"k {API_KEY}"}}],
    }

    value, private, credentials = scrub(stored, [API_KEY])

    assert value == {"version": 2, "drawings": [{"id": "d1", "text": {"value": ""}}]}
    assert (private, credentials) == (1, 1)
    assert scrub(f"a {API_KEY}", [API_KEY]) == ("", 0, 1)
    assert scrub([1, "x"], []) == ([1, "x"], 0, 0)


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
    messages = {_refused(_mutated(change)) for change in ENVELOPE_CASES.values()}
    messages.add(_refused(b"[" * 100_000))
    messages.add(_refused(b"NaN"))
    messages.add(_refused(b" " * (LIMITS["request"] + 1), status=413, reason="request_too_large"))
    messages.add(_refused(_raw(_many_entries(1_001)), status=413, reason="request_too_large"))
    for message in messages:
        assert message.endswith(".")
        assert message[0].isupper()
        assert not re.search(r"\b[1-5]\d\d\b", message), message
        assert not re.search(r"Error|Exception|JSON|\bnull\b|[\[\]{}_]", message), message
        assert not re.search(r"\b[a-z]+\.[a-z]+\b", message), message
    assert messages == {document.MALFORMED_MESSAGE, document.TOO_LARGE_MESSAGE}
