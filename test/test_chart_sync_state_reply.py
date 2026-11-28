"""A device's view of the chart setup: chosen, addressed by content, checked, compressed.

``state_reply`` is the reply logic of ``GET /chart-sync/api/state``, built now
as a plain function so the deferred device route (D1) only wires it in. It
negotiates the envelope version, takes the panes on screen from the head
without parsing the workspace, chooses their drawings within the device's
budget in the design's order, scrubs again any row stored under an older
secrets rule before it computes the ETag (on the 304 path too), answers 304
from metadata alone, joins the stored texts without parsing them, searches
what it assembled for every credential (raw and JSON-escaped) with one
rescrub and then a 503, and gzips once per ETag.
"""

from __future__ import annotations

import gzip
import json
import re
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import update
from sqlalchemy.orm import scoped_session, sessionmaker

from database.engine_factory import create_db_engine
from utils.chart_sync.document import (
    SCRUB_VERSION,
    ChartSetupError,
    canonical_json,
    parse_save_request,
    sha256_hex,
)

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "chart_sync"
USER = "trader"
T0 = datetime(2026, 11, 28, 11, 12, 40)
WS_A = "ws:0c4e7d21a9b3f655"
MANIFEST = {
    "indicators": [{"file": "vwap_bands.js", "sha256": "4f" * 32, "bytes": 4120}],
    "openscript": [],
    "skipped": [],
}
DIGEST = "ab" * 32
API_KEY = "6f1c0d3e9b8a7f6e5d4c3b2a19081726354433221100ffeeddccbbaa99887766"


@pytest.fixture
def db(tmp_path, monkeypatch):
    from database import chart_sync_db
    from services import chart_sync_service

    engine = create_db_engine(f"sqlite:///{tmp_path / 'openalgo.db'}")
    session = scoped_session(sessionmaker(autocommit=False, autoflush=False, bind=engine))
    monkeypatch.setattr(chart_sync_db, "engine", engine)
    monkeypatch.setattr(chart_sync_db, "db_session", session)
    monkeypatch.setattr(chart_sync_service, "_unavailable_logged", False)
    chart_sync_service._gzip_cache.clear()
    chart_sync_db.init_db()
    yield chart_sync_db
    chart_sync_service._gzip_cache.clear()
    session.remove()
    engine.dispose()


@pytest.fixture
def service(db):
    from services import chart_sync_service

    return chart_sync_service


def _fixture(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def _doc(*ids: str) -> dict:
    return {"version": 2, "drawings": [{"id": i, "tool": "trendline"} for i in ids]}


def _save(service, body: dict, when=T0):
    request = parse_save_request(json.dumps(body).encode("utf-8"))
    return service.save(USER, request, openalgo_version="2.0.3.7", now=when)


def _body(**parts) -> dict:
    body = {"mode": "replace", "writer": "q2Jx0bE1n9wYxk3a", "library": "2.7.5"}
    body.update(parts)
    return body


def _first_run(service):
    body = _fixture("put_first_run.json")
    body["custom_ids"] = {"vwap_bands": "vwap_bands.js", "ema": "my_ema.js"}
    return _save(service, body)


def _reply(service, **overrides):
    arguments = {
        "manifest": MANIFEST,
        "manifest_digest": DIGEST,
        "credentials": (),
        "version": 1,
        "budget": None,
        "if_none_match": None,
        "accept_encoding": None,
    }
    arguments.update(overrides)
    return service.state_reply(USER, **arguments)


def _data(body: bytes) -> dict:
    payload = json.loads(body)
    assert payload["status"] == "success"
    return payload["data"]


def _chosen(data: dict) -> list[tuple[str, str, str]]:
    return [
        (context, pane, instrument)
        for context, panes in data["drawings"].items()
        for pane, instruments in panes.items()
        for instrument in instruments
    ]


def _set_row(db, instrument: str, document: str, *, scrub_version=SCRUB_VERSION, context="grid"):
    """Write a stored row directly, bypassing the save and its scrub."""
    with db.engine.begin() as conn:
        conn.execute(
            update(db.ChartSyncDrawing)
            .where(
                db.ChartSyncDrawing.username == USER,
                db.ChartSyncDrawing.context == context,
                db.ChartSyncDrawing.instrument == instrument,
            )
            .values(
                document=document,
                sha256=sha256_hex(document),
                bytes=len(document),
                empty=False,
                scrub_version=scrub_version,
            )
        )


# ---------------------------------------------------------------------------
# The document
# ---------------------------------------------------------------------------


def test_after_a_first_run_the_reply_carries_the_setup_and_the_manifest(db, service):
    saved = _first_run(service)

    status, headers, body = _reply(service)

    assert status == 200
    data = _data(body)
    assert data["format"] == "openalgo.chart-setup"
    assert data["version"] == 1
    assert data["store_id"] == saved.store_id
    assert data["revision"] == 1
    assert data["saved_at"] == "2026-11-28T11:12:40Z"
    assert data["writer"] == {"library": "2.7.5", "openalgo": "2.0.3.7"}
    assert data["workspace_context"] == "grid"
    assert data["workspace"] == _fixture("put_first_run.json")["workspace"]
    assert sorted(_chosen(data)) == [
        ("grid", "p0", "NSE:INFY"),
        ("grid", "p0", "NSE_INDEX:NIFTY"),
        ("grid", "p1", "NSE:M%26M"),
    ]
    assert data["drawings_changed"] == {
        "grid": {
            "p0": {"NSE_INDEX:NIFTY": "2026-11-28T11:12:40Z", "NSE:INFY": "2026-11-28T11:12:40Z"},
            "p1": {"NSE:M%26M": "2026-11-28T11:12:40Z"},
        }
    }
    assert data["drawings_omitted"] == 0
    assert data["preferences"] == _fixture("put_first_run.json")["preferences"]
    assert data["custom_ids"] == {"vwap_bands": "vwap_bands.js", "ema": "my_ema.js"}
    assert data["modules"] == MANIFEST
    assert re.fullmatch(r'"cs1-[0-9a-f]{32}"', headers["ETag"])


def test_the_stored_texts_are_joined_byte_for_byte_without_parsing(db, service, monkeypatch):
    _first_run(service)
    head = db.read_head(USER, with_texts=True)
    texts = db.read_entry_texts(USER, [m.key for m in db.read_entry_meta(USER)])
    stored = {head.workspace, head.preferences, head.custom_ids, *texts.values()}

    real_loads = json.loads

    def guarded(value, *args, **kwargs):
        if value in stored:
            raise AssertionError("a stored text was parsed")
        return real_loads(value, *args, **kwargs)

    monkeypatch.setattr(json, "loads", guarded)
    status, _headers, body = _reply(service)
    monkeypatch.setattr(json, "loads", real_loads)

    assert status == 200
    text = body.decode("ascii")
    for value in stored:
        assert value in text
    assert '"workspace":' + head.workspace in text


def test_nothing_saved_yet_still_carries_the_manifest(db, service):
    status, headers, body = _reply(service)

    assert status == 200
    data = _data(body)
    assert data["revision"] == 0
    assert data["store_id"] is None
    assert data["workspace"] is None
    assert data["drawings"] == {} and data["drawings_omitted"] == 0
    assert data["preferences"] == {} and data["custom_ids"] == {}
    assert data["modules"] == MANIFEST
    assert headers["ETag"].startswith('"cs1-')


def test_the_headers_keep_the_reply_private_and_typed(db, service):
    _first_run(service)
    status, headers, _body = _reply(service)

    assert status == 200
    assert headers["Content-Type"] == "application/json"
    assert headers["Cache-Control"] == "private, no-cache"
    assert headers["Vary"] == "Authorization, Cookie, Accept-Encoding"
    assert headers["X-Content-Type-Options"] == "nosniff"
    assert "Content-Encoding" not in headers


# ---------------------------------------------------------------------------
# Version
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(("value", "version"), [(None, 1), ("1", 1), ("7", 1), ("0001", 1)])
def test_the_reader_chooses_the_highest_version_the_server_writes(service, value, version):
    assert service.negotiate_version(value) == version


@pytest.mark.parametrize("value", ["x", "0", "-1", "1.0", "", " 1", "1e3"])
def test_a_version_that_is_not_a_positive_integer_is_a_400(service, value):
    with pytest.raises(ChartSetupError) as caught:
        service.negotiate_version(value)
    assert caught.value.status == 400
    assert caught.value.reason == "malformed"
    assert not re.search(r"\b[1-5]\d\d\b|Error|[{}_]", caught.value.message)


@pytest.mark.parametrize(
    ("value", "budget"), [(None, 1_200_000), ("0", 0), ("200", 200), ("8388608", 8_388_608)]
)
def test_the_budget_is_read_from_the_query(service, value, budget):
    assert service.parse_budget(value) == budget


@pytest.mark.parametrize("value", ["8388609", "-1", "x", "1.5"])
def test_a_budget_out_of_range_is_a_400(service, value):
    with pytest.raises(ChartSetupError) as caught:
        service.parse_budget(value)
    assert caught.value.status == 400


# ---------------------------------------------------------------------------
# ETag and 304
# ---------------------------------------------------------------------------


def test_the_same_etag_is_a_304_read_from_metadata_alone(db, service, monkeypatch):
    _first_run(service)
    _status, headers, _body = _reply(service)
    etag = headers["ETag"]

    def refuse(*args, **kwargs):
        if kwargs.get("with_texts"):
            raise AssertionError("the 304 path read a text column")
        return real_head(*args, **kwargs)

    real_head = db.read_head
    monkeypatch.setattr(db, "read_head", refuse)
    monkeypatch.setattr(
        db, "read_entry_texts", lambda *a, **k: pytest.fail("the 304 path read a document")
    )

    status, headers, body = _reply(service, if_none_match=etag)

    assert status == 304
    assert body == b""
    assert headers["ETag"] == etag
    assert headers["Cache-Control"] == "private, no-cache"
    assert "Content-Type" not in headers


@pytest.mark.parametrize(
    "header",
    [
        '"{etag}"',
        'W/"{etag}"',
        '"other", "{etag}"',
        '"a" ,  W/"{etag}" , "b"',
        "*",
    ],
)
def test_if_none_match_is_read_as_a_list_compared_weakly(service, header):
    etag = '"cs1-' + "0" * 32 + '"'
    assert service.etag_matches(header.format(etag=etag.strip('"')), etag)


@pytest.mark.parametrize("header", [None, "", '"cs1-other"', "cs1-" + "0" * 32, 'W/"x", "y"'])
def test_a_mismatch_or_no_header_does_not_match(service, header):
    assert not service.etag_matches(header, '"cs1-' + "0" * 32 + '"')


def test_the_etag_names_the_exact_content(db, service):
    _first_run(service)
    _s, first, _b = _reply(service)

    # The manifest digest changes it: an indicator file edited, no web save.
    _s, other_manifest, _b = _reply(service, manifest_digest="cd" * 32)
    assert other_manifest["ETag"] != first["ETag"]

    # So does the budget, and the version.
    _s, other_budget, _b = _reply(service, budget=100)
    assert other_budget["ETag"] != first["ETag"]

    # The same revision with different content (a restored store) changes it.
    with db.engine.begin() as conn:
        conn.execute(
            update(db.ChartSyncDrawing)
            .where(db.ChartSyncDrawing.instrument == "NSE_INDEX:NIFTY")
            .values(sha256="9" * 64)
        )
    _s, other_content, _b = _reply(service)
    assert other_content["ETag"] != first["ETag"]
    assert db.read_head(USER).revision == 1

    # A new store id at the same revision changes it too.
    with db.engine.begin() as conn:
        conn.execute(update(db.ChartSyncState).values(store_id="0123456789abcdef"))
    _s, other_store, _b = _reply(service)
    assert other_store["ETag"] not in (first["ETag"], other_content["ETag"])

    # And the same state gives the same ETag.
    _s, again, _b = _reply(service)
    assert again["ETag"] == other_store["ETag"]


# ---------------------------------------------------------------------------
# Choosing the drawings
# ---------------------------------------------------------------------------


def test_a_small_budget_keeps_each_panes_current_instrument_first(db, service):
    _first_run(service)
    nifty = len(
        canonical_json(_fixture("put_first_run.json")["drawings"]["grid"]["p0"]["NSE_INDEX:NIFTY"])
    )
    mm = len(canonical_json(_fixture("put_first_run.json")["drawings"]["grid"]["p1"]["NSE:M%26M"]))

    _s, _h, body = _reply(service, budget=nifty + mm)

    data = _data(body)
    assert sorted(_chosen(data)) == [("grid", "p0", "NSE_INDEX:NIFTY"), ("grid", "p1", "NSE:M%26M")]
    assert data["drawings_omitted"] == 1

    _s, _h, body = _reply(service, budget=nifty)
    data = _data(body)
    assert _chosen(data) == [("grid", "p0", "NSE_INDEX:NIFTY")]
    assert data["drawings_omitted"] == 2

    # An entry larger than what is left is passed over; smaller ones still fit.
    _s, _h, body = _reply(service, budget=nifty - 1)
    data = _data(body)
    assert ("grid", "p0", "NSE:INFY") in _chosen(data)
    assert ("grid", "p0", "NSE_INDEX:NIFTY") not in _chosen(data)


def test_panes_not_on_screen_and_other_contexts_are_never_sent(db, service):
    _first_run(service)
    _save(
        service,
        _body(
            drawings={
                "grid": {"p7": {"NSE:OFF": _doc("off")}},
                WS_A: {"p0": {"NSE_INDEX:NIFTY": _doc("ws")}},
                "draft": {"p0": {"NSE:D": _doc("d")}},
            }
        ),
        T0 + timedelta(minutes=1),
    )

    _s, _h, body = _reply(service, budget=8_388_608)

    chosen = _chosen(_data(body))
    assert ("grid", "p7", "NSE:OFF") not in chosen
    assert all(key[0] == "grid" for key in chosen)
    assert _data(body)["drawings_omitted"] == 0


def test_with_a_named_workspace_on_screen_its_entry_comes_before_the_grids(db, service):
    _first_run(service)
    ws_doc = _doc("ws")
    _save(
        service,
        _body(
            workspace_context=WS_A,
            drawings={WS_A: {"p0": {"NSE_INDEX:NIFTY": ws_doc, "NSE:OTHER": _doc("o")}}},
        ),
        T0 + timedelta(minutes=1),
    )
    ws_size = len(canonical_json(ws_doc))
    grid_size = len(
        canonical_json(_fixture("put_first_run.json")["drawings"]["grid"]["p0"]["NSE_INDEX:NIFTY"])
    )

    _s, _h, body = _reply(service, budget=ws_size)
    assert _chosen(_data(body)) == [(WS_A, "p0", "NSE_INDEX:NIFTY")]

    _s, _h, body = _reply(service, budget=ws_size + grid_size)
    chosen = _chosen(_data(body))
    assert chosen == [(WS_A, "p0", "NSE_INDEX:NIFTY"), ("grid", "p0", "NSE_INDEX:NIFTY")]

    _s, _h, body = _reply(service, budget=8_388_608)
    data = _data(body)
    assert data["workspace_context"] == WS_A
    assert (WS_A, "p0", "NSE:OTHER") in _chosen(data)
    assert ("grid", "p1", "NSE:M%26M") in _chosen(data)
    assert list(data["drawings"]) == [WS_A, "grid"]


def test_other_entries_come_newest_first(db, service):
    _first_run(service)
    for minute, name in enumerate(["NSE:OLDER", "NSE:NEWER"], start=1):
        _save(
            service,
            _body(drawings={"grid": {"p0": {name: _doc(name.lower())}}}),
            T0 + timedelta(minutes=minute),
        )
    nifty = len(
        canonical_json(_fixture("put_first_run.json")["drawings"]["grid"]["p0"]["NSE_INDEX:NIFTY"])
    )
    mm = len(canonical_json(_fixture("put_first_run.json")["drawings"]["grid"]["p1"]["NSE:M%26M"]))
    newer = len(canonical_json(_doc("nse:newer")))

    _s, _h, body = _reply(service, budget=nifty + mm + newer)

    assert ("grid", "p0", "NSE:NEWER") in _chosen(_data(body))
    assert ("grid", "p0", "NSE:OLDER") not in _chosen(_data(body))


# ---------------------------------------------------------------------------
# Rescrub and the outgoing check
# ---------------------------------------------------------------------------


def test_a_row_stored_under_the_old_rule_is_scrubbed_before_it_is_served(db, service, monkeypatch):
    _first_run(service)
    leaky = canonical_json(
        {"version": 2, "drawings": [{"id": "d1", "botToken": "123:abc", "x": 1}]}
    )
    _set_row(db, "NSE_INDEX:NIFTY", leaky, scrub_version=1)
    revision = db.read_head(USER).revision

    # The ETag a device holds from before the upgrade.
    monkeypatch.setattr(service, "SCRUB_VERSION", 1)
    _s, before, _b = _reply(service)
    monkeypatch.setattr(service, "SCRUB_VERSION", SCRUB_VERSION)

    status, headers, body = _reply(service, if_none_match=before["ETag"])

    assert status == 200
    assert headers["ETag"] != before["ETag"]
    data = _data(body)
    assert data["drawings"]["grid"]["p0"]["NSE_INDEX:NIFTY"] == {
        "version": 2,
        "drawings": [{"id": "d1", "x": 1}],
    }
    assert b"botToken" not in body
    meta = db.read_entry_meta(USER, keys=[("grid", "p0", "NSE_INDEX:NIFTY")])[0]
    assert meta.scrub_version == SCRUB_VERSION
    head = db.read_head(USER)
    assert head.revision == revision
    assert head.drawings_bytes == sum(m.bytes for m in db.read_entry_meta(USER) if not m.empty)


def test_the_rescrub_runs_on_the_304_path_too(db, service, monkeypatch):
    _first_run(service)
    leaky = canonical_json({"version": 2, "drawings": [{"id": "d1", "api_token": "zz"}]})
    _set_row(db, "NSE:M%26M", leaky, scrub_version=1)
    monkeypatch.setattr(service, "SCRUB_VERSION", 1)
    _s, before, _b = _reply(service)
    monkeypatch.setattr(service, "SCRUB_VERSION", SCRUB_VERSION)

    status, headers, _body = _reply(service, if_none_match=before["ETag"])
    assert status == 200

    # Once rewritten, the new ETag is a 304 and nothing is rewritten again.
    status, again, body = _reply(service, if_none_match=headers["ETag"])
    assert status == 304 and body == b""
    assert again["ETag"] == headers["ETag"]
    text = db.read_entry_texts(USER, [("grid", "p1", "NSE:M%26M")])[("grid", "p1", "NSE:M%26M")]
    assert "api_token" not in text


def test_a_head_stored_under_the_old_rule_is_scrubbed_too(db, service):
    _first_run(service)
    head = db.read_head(USER, with_texts=True)
    workspace = json.loads(head.workspace)
    workspace["panes"][0]["settings"]["webhookUrl"] = "https://example.invalid/x"
    text = canonical_json(workspace)
    with db.engine.begin() as conn:
        conn.execute(update(db.ChartSyncState).values(workspace=text, scrub_version=1))

    status, _headers, body = _reply(service)

    assert status == 200
    assert b"webhookUrl" not in body
    after = db.read_head(USER, with_texts=True)
    assert after.scrub_version == SCRUB_VERSION
    assert after.revision == head.revision
    assert "webhookUrl" not in after.workspace


def test_a_credential_that_reached_a_stored_row_is_removed_before_it_is_sent(db, service):
    _first_run(service)
    _set_row(
        db,
        "NSE_INDEX:NIFTY",
        canonical_json({"version": 2, "drawings": [{"id": "d1", "text": {"value": API_KEY}}]}),
    )

    status, _headers, body = _reply(service, credentials=(API_KEY, "short"))

    assert status == 200
    assert API_KEY.encode() not in body
    assert _data(body)["drawings"]["grid"]["p0"]["NSE_INDEX:NIFTY"]["drawings"][0]["text"] == {
        "value": ""
    }
    stored = db.read_entry_texts(USER, [("grid", "p0", "NSE_INDEX:NIFTY")])
    assert API_KEY not in stored[("grid", "p0", "NSE_INDEX:NIFTY")]


def test_an_escaped_credential_is_found_too(db, service):
    _first_run(service)
    secret = "clé-secrète-123"
    _set_row(
        db,
        "NSE_INDEX:NIFTY",
        canonical_json({"version": 2, "drawings": [{"id": "d1", "label": secret}]}),
    )

    status, _headers, body = _reply(service, credentials=(secret,))

    assert status == 200
    assert json.dumps(secret)[1:-1].encode() not in body


def test_a_credential_that_survives_the_rescrub_is_a_503(db, service, monkeypatch):
    _first_run(service)
    _set_row(
        db,
        "NSE_INDEX:NIFTY",
        canonical_json({"version": 2, "drawings": [{"id": "d1", "text": {"value": API_KEY}}]}),
    )
    monkeypatch.setattr(service, "scrub", lambda value, secrets: (value, 0, 0))
    monkeypatch.setattr(service, "_check_failure_logged_at", None)
    errors: list[str] = []
    monkeypatch.setattr(service.logger, "error", lambda message, *a: errors.append(message))

    for _ in range(2):
        status, headers, body = _reply(service, credentials=(API_KEY,))
        assert status == 503
        assert API_KEY.encode() not in body
        payload = json.loads(body)
        assert payload == {
            "status": "error",
            "reason": "check_unavailable",
            "message": (
                "Chart sync is paused: a saved key or token could not be read. "
                "Generate the API key again or log in to the broker again."
            ),
        }
        assert "ETag" not in headers

    assert len(errors) == 1
    assert API_KEY not in errors[0]


# ---------------------------------------------------------------------------
# Compression
# ---------------------------------------------------------------------------


def test_gzip_is_used_once_per_etag_when_the_device_accepts_it(db, service, monkeypatch):
    _first_run(service)
    _s, plain_headers, plain = _reply(service)
    assert len(plain) >= 1024

    calls: list[int] = []
    real = gzip.compress

    def counting(data, *args, **kwargs):
        calls.append(len(data))
        return real(data, *args, **kwargs)

    monkeypatch.setattr(gzip, "compress", counting)
    status, headers, body = _reply(service, accept_encoding="br, gzip;q=0.8")
    _s, headers_again, body_again = _reply(service, accept_encoding="gzip")

    assert status == 200
    assert headers["Content-Encoding"] == "gzip"
    assert headers["ETag"] == plain_headers["ETag"]
    assert gzip.decompress(body) == plain
    assert body_again == body
    assert calls == [len(plain)]

    _s, refused, body = _reply(service, accept_encoding="gzip;q=0, deflate")
    assert "Content-Encoding" not in refused
    assert body == plain


def test_a_small_reply_is_not_compressed(db, service):
    _s, headers, body = _reply(service, accept_encoding="gzip", manifest={})
    assert len(body) < 1024
    assert "Content-Encoding" not in headers


def test_missing_tables_are_unavailable(db, service):
    with db.engine.begin() as conn:
        conn.exec_driver_sql("DROP TABLE chart_sync_state")
    with pytest.raises(service.ChartSyncUnavailable):
        _reply(service)


def test_the_state_reply_imports_nothing_from_the_modules_service():
    source = (Path(__file__).resolve().parents[1] / "services" / "chart_sync_service.py").read_text(
        encoding="utf-8"
    )
    assert "chart_sync_modules" not in source
