"""A module's bytes by content hash, for devices that read charts.

The device asks for a module by the SHA-256 the manifest listed. The server
finds the current manifest entry with that hash, reads the file once, hashes
what it read, searches those bytes for every credential the caller passed, and
serves them only when the hash still agrees and no credential is in them. So a
file edited between the listing and the download is never sent under the old
name, and bytes holding a credential are never sent whatever the check cache
said. ``module_reply`` turns that into the ``(status, headers, body)`` the
route returns: the bytes with immutable caching, or a JSON 404 the app can
show ("changed on OpenAlgo" for a file edited since it was listed, "not on
OpenAlgo" for a malformed hash, a file left out, or a credential found while
serving). It never raises for what a caller sends, and never calls
``abort()``, so a device's 404 never reaches the app's browser 404 handler.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os

import pytest

import services.chart_sync_modules as modules

KEY = "9f2c4be1d0a8e7f6c5b4a39281706f5e4d3c2b1a09f8e7d6c5b4a3928170615f"
TELEGRAM = "7123456789:AAHdqTcvCH1vGWJxfSeofSAs0K5PALDsaw"
CREDS = (("api_key", KEY), ("telegram", TELEGRAM))
CHANGED = "This indicator changed on OpenAlgo. Open the chart again to fetch it."
NOT_ON = "This indicator is not on OpenAlgo."
INDICATOR = b"export default function ({ registerIndicator }) { /* vwap */ }\n"
SCRIPT = b"study('RSI divergence')\nplot(rsi(close, 14))\n"


@pytest.fixture(autouse=True)
def _fresh_caches():
    modules._HASH_CACHE.clear()
    modules._CHECK_CACHE.clear()
    yield
    modules._HASH_CACHE.clear()
    modules._CHECK_CACHE.clear()


@pytest.fixture
def folders(tmp_path, monkeypatch):
    indicators = tmp_path / "indicators"
    openscript = tmp_path / "openscript"
    indicators.mkdir()
    openscript.mkdir()
    (indicators / "vwap_bands.js").write_bytes(INDICATOR)
    (openscript / "rsi_div.oscript").write_bytes(SCRIPT)
    monkeypatch.setattr(modules, "INDICATORS_DIR", indicators)
    monkeypatch.setattr(modules, "OPENSCRIPT_DIR", openscript)
    return indicators, openscript


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _fingerprint(pairs) -> str:
    joined = "\0".join(sorted({value for _, value in pairs}))
    return hashlib.sha256(joined.encode("utf-8")).hexdigest()[:16]


def _assert_json_404(reply, sentence):
    status, headers, body = reply
    assert status == 404
    assert headers["Content-Type"] == "application/json"
    assert headers["X-Content-Type-Options"] == "nosniff"
    assert headers["Cache-Control"] == "no-store"
    assert json.loads(body) == {"status": "error", "message": sentence}


# --- Served -------------------------------------------------------------------


def test_a_listed_indicator_is_served_by_its_hash(folders):
    status, headers, body = modules.module_reply("trader", _sha(INDICATOR), credentials=CREDS)

    assert status == 200
    assert body == INDICATOR
    assert headers == {
        "Content-Type": "text/javascript; charset=utf-8",
        "Cache-Control": "private, max-age=31536000, immutable",
        "ETag": f'"{_sha(INDICATOR)}"',
        "X-Content-Type-Options": "nosniff",
    }


def test_an_openscript_source_is_served_as_plain_text(folders):
    status, headers, body = modules.module_reply("trader", _sha(SCRIPT), credentials=CREDS)

    assert status == 200
    assert body == SCRIPT
    assert headers["Content-Type"] == "text/plain; charset=utf-8"
    assert headers["Cache-Control"] == "private, max-age=31536000, immutable"
    assert headers["ETag"] == f'"{_sha(SCRIPT)}"'
    assert headers["X-Content-Type-Options"] == "nosniff"


def test_the_bytes_hash_to_the_name_asked_for(folders):
    for entry in (
        *modules.manifest("trader", credentials=CREDS).indicators,
        *modules.manifest("trader", credentials=CREDS).openscript,
    ):
        data, _ = modules.read_module("trader", entry.sha256, credentials=CREDS)
        assert hashlib.sha256(data).hexdigest() == entry.sha256
        assert len(data) == entry.bytes


def test_read_module_returns_the_bytes_and_their_content_type(folders):
    assert modules.read_module("trader", _sha(INDICATOR), credentials=CREDS) == (
        INDICATOR,
        "text/javascript; charset=utf-8",
    )
    assert modules.read_module("trader", _sha(SCRIPT), credentials=CREDS) == (
        SCRIPT,
        "text/plain; charset=utf-8",
    )


def test_a_module_at_the_size_limit_is_served_whole(folders):
    indicators, _ = folders
    data = b"/" * (256 * 1024)
    (indicators / "edge.js").write_bytes(data)

    status, _, body = modules.module_reply("trader", _sha(data), credentials=CREDS)

    assert status == 200 and body == data


# --- The edit race ------------------------------------------------------------


def test_a_file_edited_after_the_listing_is_the_changed_sentence(folders):
    indicators, _ = folders
    listed = modules.manifest("trader", credentials=CREDS).indicators[0].sha256
    (indicators / "vwap_bands.js").write_bytes(b"export default () => {} // edited\n")

    _assert_json_404(modules.module_reply("trader", listed, credentials=CREDS), CHANGED)


def test_a_file_edited_between_the_lookup_and_the_read_is_never_served(folders, monkeypatch):
    """The competing write lands at the read itself, after every check before it."""
    indicators, _ = folders
    listed = modules.manifest("trader", credentials=CREDS).indicators[0].sha256  # warms both caches
    edited = b"export default () => {} // new bytes, same name\n"
    real_read = modules._read_bytes
    reads = []

    def edit_then_read(path):
        reads.append(path.name)
        if path.name == "vwap_bands.js":
            path.write_bytes(edited)
        return real_read(path)

    monkeypatch.setattr(modules, "_read_bytes", edit_then_read)

    reply = modules.module_reply("trader", listed, credentials=CREDS)

    assert reads == ["vwap_bands.js"], "the file is read exactly once"
    _assert_json_404(reply, CHANGED)
    assert edited not in reply[2]


def _plant_stale_hash(path, *, checked):
    """What the hash cache holds after an edit the file's times did not show.

    A filesystem that keeps coarse times can leave size and times unchanged
    across an edit, so the cache goes on naming bytes the file no longer holds.
    """
    st = os.lstat(path)
    stale = _sha(b"what the file held before an edit its times did not show")
    modules._HASH_CACHE[(str(path), st.st_size, st.st_mtime_ns, st.st_ctime_ns)] = (
        stale,
        st.st_size,
    )
    if checked:
        modules._CHECK_CACHE[(stale, _fingerprint(CREDS))] = modules._CLEAN
    return stale


def test_a_stale_hash_the_read_disagrees_with_is_dropped(folders):
    indicators, _ = folders
    path = (indicators / "vwap_bands.js").resolve()
    modules.manifest("trader", credentials=CREDS)
    stale = _plant_stale_hash(path, checked=True)
    assert modules.manifest("trader", credentials=CREDS).indicators[0].sha256 == stale

    _assert_json_404(modules.module_reply("trader", stale, credentials=CREDS), CHANGED)

    # The next listing names the bytes really there, instead of a hash no read
    # can satisfy for the rest of the day.
    assert modules.manifest("trader", credentials=CREDS).indicators[0].sha256 == _sha(INDICATOR)
    assert modules.module_reply("trader", _sha(INDICATOR), credentials=CREDS)[0] == 200


def test_a_stale_hash_the_key_check_disagrees_with_is_dropped(folders):
    indicators, _ = folders
    path = (indicators / "vwap_bands.js").resolve()
    modules.manifest("trader", credentials=CREDS)
    modules._CHECK_CACHE.clear()
    _plant_stale_hash(path, checked=False)

    # The check reads the file, finds other bytes, and leaves it out this once.
    assert modules.manifest("trader", credentials=CREDS).indicators == ()

    assert [e.sha256 for e in modules.manifest("trader", credentials=CREDS).indicators] == [
        _sha(INDICATOR)
    ]


def test_a_file_that_now_holds_the_key_is_not_served(folders, monkeypatch):
    indicators, _ = folders
    listed = modules.manifest("trader", credentials=CREDS).indicators[0].sha256
    leaky = f"const apikey = '{KEY}'\n".encode()
    (indicators / "vwap_bands.js").write_bytes(leaky)

    reply = modules.module_reply("trader", listed, credentials=CREDS)

    # The old bytes are gone: that hash names nothing now.
    _assert_json_404(reply, CHANGED)
    assert KEY.encode() not in reply[2]
    # The new bytes are known, and held back.
    again = modules.module_reply("trader", _sha(leaky), credentials=CREDS)
    _assert_json_404(again, NOT_ON)
    assert KEY.encode() not in again[2]


# --- Credentials at serving time ----------------------------------------------


def test_bytes_listed_under_one_set_and_served_under_a_set_they_match_are_not_sent(folders):
    """A token that arrived between the listing and the download."""
    indicators, _ = folders
    fresh = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiJ0b2RheSJ9.YnJva2VyLXNlc3Npb24"
    data = f"// session {fresh}\nexport default () => {{}}\n".encode()
    (indicators / "orders.js").write_bytes(data)
    listed = modules.manifest("trader", credentials=CREDS)
    assert _sha(data) in [e.sha256 for e in listed.indicators]

    later = (*CREDS, ("broker_token", fresh))
    reply = modules.module_reply("trader", _sha(data), credentials=later)

    _assert_json_404(reply, NOT_ON)
    assert data not in reply[2] and fresh.encode() not in reply[2]
    assert modules.read_module("trader", _sha(data), credentials=later) is None


def test_bytes_holding_a_credential_are_never_served_whatever_the_check_cache_said(folders, caplog):
    """The serving read searches the bytes it is about to send, not the cache."""
    indicators, _ = folders
    leaky = f"export default () => '{TELEGRAM}'\n".encode()
    (indicators / "notify.js").write_bytes(leaky)
    # A check cache that wrongly says these bytes are clean.
    modules._CHECK_CACHE[(_sha(leaky), _fingerprint(CREDS))] = modules._CLEAN
    assert _sha(leaky) in [
        e.sha256 for e in modules.manifest("trader", credentials=CREDS).indicators
    ]
    caplog.set_level(logging.DEBUG)

    reply = modules.module_reply("trader", _sha(leaky), credentials=CREDS)

    _assert_json_404(reply, NOT_ON)
    assert TELEGRAM.encode() not in reply[2]
    assert modules.read_module("trader", _sha(leaky), credentials=CREDS) is None
    assert TELEGRAM not in caplog.text
    # The wrong answer is dropped, so the next listing leaves the file out.
    after = modules.manifest("trader", credentials=CREDS)
    assert after.indicators[0].file == "vwap_bands.js" and len(after.indicators) == 1
    assert after.skipped == (
        {"file": "notify.js", "reason": "contains_credential", "credential": "telegram"},
    )


def test_the_serving_read_searches_the_bytes_once_more(folders, monkeypatch):
    modules.manifest("trader", credentials=CREDS)  # warm both caches
    searched = []
    real = modules._first_match

    def counting(data, patterns):
        searched.append(data)
        return real(data, patterns)

    monkeypatch.setattr(modules, "_first_match", counting)

    status, _, body = modules.module_reply("trader", _sha(INDICATOR), credentials=CREDS)

    assert status == 200 and body == INDICATOR
    assert searched == [INDICATOR]


def test_an_empty_set_serves_and_searches_nothing(folders, monkeypatch):
    indicators, _ = folders
    leaky = f"// {KEY}\n".encode()
    (indicators / "leak.js").write_bytes(leaky)
    monkeypatch.setattr(modules, "_first_match", lambda *a: pytest.fail("searched"))

    status, _, body = modules.module_reply("trader", _sha(leaky), credentials=())

    assert status == 200 and body == leaky


# --- Not found ----------------------------------------------------------------


def test_an_unknown_hash_is_the_changed_sentence(folders):
    _assert_json_404(
        modules.module_reply("trader", _sha(b"never listed"), credentials=CREDS), CHANGED
    )


@pytest.mark.parametrize(
    "bad",
    [
        hashlib.sha256(INDICATOR).hexdigest().upper(),
        hashlib.sha256(INDICATOR).hexdigest()[:63],
        hashlib.sha256(INDICATOR).hexdigest() + "0",
        "g" * 64,
        "",
        " " + hashlib.sha256(INDICATOR).hexdigest()[1:],
        hashlib.sha256(INDICATOR).hexdigest()[:63] + "\n",
        hashlib.sha256(INDICATOR).hexdigest() + "\n",
        "../" + "a" * 61,
        "vwap_bands.js",
        "١" * 64,  # Arabic-Indic digits are digits, not hex
        "a" * 100_000,
        None,
        42,
        b"a" * 64,
        ["a" * 64],
    ],
    ids=lambda value: type(value).__name__ + ":" + repr(value)[:20],
)
def test_a_malformed_hash_is_not_on_openalgo_and_never_raises(folders, bad):
    reply = modules.module_reply("trader", bad, credentials=CREDS)

    assert isinstance(reply, tuple) and len(reply) == 3
    _assert_json_404(reply, NOT_ON)
    assert modules.read_module("trader", bad, credentials=CREDS) is None


def test_a_file_skipped_for_a_credential_is_not_on_openalgo(folders):
    indicators, openscript = folders
    leaky = f"export default () => fetch('/api/v1/funds', {{ body: '{KEY}' }})\n".encode()
    (indicators / "oi_feed.js").write_bytes(leaky)
    leaky_script = f"// {TELEGRAM}\n".encode()
    (openscript / "leaky.oscript").write_bytes(leaky_script)

    for data, value in ((leaky, KEY), (leaky_script, TELEGRAM)):
        reply = modules.module_reply("trader", _sha(data), credentials=CREDS)
        _assert_json_404(reply, NOT_ON)
        assert value.encode() not in reply[2]
        assert modules.read_module("trader", _sha(data), credentials=CREDS) is None


def test_a_file_skipped_as_too_large_is_not_served(folders):
    """Its bytes are never read, so a hash of them names nothing the server knows."""
    indicators, _ = folders
    big = b"x" * (256 * 1024 + 1)
    (indicators / "huge.js").write_bytes(big)

    _assert_json_404(modules.module_reply("trader", _sha(big), credentials=CREDS), CHANGED)


def test_a_file_past_the_count_that_was_never_listed_is_not_served(folders):
    indicators, _ = folders
    for n in range(64):
        (indicators / f"a{n:02d}.js").write_bytes(f"// {n}\n".encode())
    late = b"// the 66th indicator, after vwap_bands.js\n"
    (indicators / "zz_late.js").write_bytes(late)

    _assert_json_404(modules.module_reply("trader", _sha(late), credentials=CREDS), CHANGED)


def test_a_listed_file_pushed_past_the_count_is_not_on_openalgo(folders, monkeypatch):
    """Its bytes did not change; it is left out now, and no file is read to say so."""
    indicators, _ = folders
    listed = modules.manifest("trader", credentials=CREDS).indicators[0].sha256
    assert listed == _sha(INDICATOR)
    for n in range(64):
        (indicators / f"a{n:02d}.js").write_bytes(f"// {n}\n".encode())
    modules.manifest("trader", credentials=CREDS)  # hashes the newcomers
    reads = []
    real_read = modules._read_bytes
    monkeypatch.setattr(
        modules, "_read_bytes", lambda path: reads.append(path.name) or real_read(path)
    )

    reply = modules.module_reply("trader", listed, credentials=CREDS)

    _assert_json_404(reply, NOT_ON)
    assert INDICATOR not in reply[2]
    assert reads == []


def test_bytes_shared_by_a_listed_file_and_a_left_out_one_are_served(folders):
    """A copy pushed past the count does not hold back the listed file with its bytes."""
    indicators, _ = folders
    (indicators / "zz_copy.js").write_bytes(INDICATOR)
    modules.manifest("trader", credentials=CREDS)  # both listed, both hashed
    for n in range(63):
        (indicators / f"a{n:02d}.js").write_bytes(f"// {n}\n".encode())
    now = modules.manifest("trader", credentials=CREDS)
    assert {"file": "zz_copy.js", "reason": "too_many"} in now.skipped
    assert _sha(INDICATOR) in [e.sha256 for e in now.indicators]

    status, _, body = modules.module_reply("trader", _sha(INDICATOR), credentials=CREDS)

    assert status == 200 and body == INDICATOR


def test_a_compiled_program_is_never_returned(folders):
    _, openscript = folders
    program = b'{"version": 1, "code": []}'
    (openscript / "rsi_div.oscript.program.json").write_bytes(program)

    _assert_json_404(modules.module_reply("trader", _sha(program), credentials=CREDS), CHANGED)
    assert modules.read_module("trader", _sha(program), credentials=CREDS) is None


def test_a_link_is_never_followed(folders, tmp_path):
    indicators, _ = folders
    outside = tmp_path / "outside.js"
    outside.write_bytes(b"export default () => {} // outside the folder\n")
    try:
        (indicators / "linked.js").symlink_to(outside)
    except (OSError, NotImplementedError):
        pytest.skip("symbolic links are not available here")

    _assert_json_404(
        modules.module_reply("trader", _sha(outside.read_bytes()), credentials=CREDS), CHANGED
    )


def test_a_file_swapped_for_a_link_after_the_listing_is_not_served(folders, tmp_path, monkeypatch):
    """Same bytes behind a link: the read refuses the link itself."""
    indicators, _ = folders
    listed = modules.manifest("trader", credentials=CREDS).indicators[0].sha256
    copy = tmp_path / "copy.js"
    copy.write_bytes(INDICATOR)
    real_read = modules._read_bytes

    def swap_then_read(path):
        if path.name == "vwap_bands.js":
            path.unlink()
            try:
                path.symlink_to(copy)
            except (OSError, NotImplementedError):
                pytest.skip("symbolic links are not available here")
        return real_read(path)

    monkeypatch.setattr(modules, "_read_bytes", swap_then_read)

    _assert_json_404(modules.module_reply("trader", listed, credentials=CREDS), CHANGED)


def test_a_missing_folder_serves_nothing(tmp_path, monkeypatch):
    monkeypatch.setattr(modules, "INDICATORS_DIR", tmp_path / "absent")
    monkeypatch.setattr(modules, "OPENSCRIPT_DIR", tmp_path / "absent-too")

    _assert_json_404(modules.module_reply("trader", _sha(INDICATOR), credentials=CREDS), CHANGED)


# --- Failures inside ----------------------------------------------------------


@pytest.mark.parametrize(
    "credentials",
    [KEY, [(KEY, "api_key")], [("api_key", "")], None],
    ids=["a-string", "swapped", "empty-value", "none"],
)
def test_credentials_that_are_not_pairs_are_a_json_500_that_holds_no_value(
    folders, caplog, credentials
):
    caplog.set_level(logging.DEBUG)

    status, headers, body = modules.module_reply("trader", _sha(INDICATOR), credentials=credentials)

    assert status == 500
    assert headers["Content-Type"] == "application/json"
    assert headers["Cache-Control"] == "no-store"
    assert json.loads(body) == {
        "status": "error",
        "message": "The chart setup could not be saved or read. Try again in a minute.",
    }
    assert KEY not in caplog.text and KEY.encode() not in body


def test_an_unexpected_failure_is_a_json_500(folders, monkeypatch):
    def broken(*args, **kwargs):
        raise RuntimeError("disk on fire")

    monkeypatch.setattr(modules, "_build", broken)

    status, headers, body = modules.module_reply("trader", _sha(INDICATOR), credentials=CREDS)

    assert status == 500
    assert headers["Content-Type"] == "application/json"
    assert b"disk on fire" not in body


def test_the_service_source_never_calls_abort():
    import ast
    from pathlib import Path

    source = Path(modules.__file__).read_text(encoding="utf-8")
    tree = ast.parse(source)
    names = {
        node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", None)
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
    }
    assert "abort" not in names


# --- File handles -------------------------------------------------------------


def test_the_file_handle_is_closed_before_it_returns(folders, monkeypatch):
    modules.manifest(
        "trader", credentials=CREDS
    )  # warm the caches: only the serving read opens a file
    opened = []
    real_open = open

    def tracking_open(*args, **kwargs):
        handle = real_open(*args, **kwargs)
        opened.append(handle)
        return handle

    monkeypatch.setattr(modules, "open", tracking_open, raising=False)

    status, _, body = modules.module_reply("trader", _sha(INDICATOR), credentials=CREDS)

    assert status == 200 and body == INDICATOR
    assert len(opened) == 1
    assert opened[0].closed


def test_repeated_replies_leave_no_descriptor_open(folders):
    if not os.path.isdir("/dev/fd"):
        pytest.skip("no /dev/fd to count descriptors with")
    modules.module_reply("trader", _sha(INDICATOR), credentials=CREDS)
    before = len(os.listdir("/dev/fd"))

    for _ in range(100):
        modules._HASH_CACHE.clear()
        modules._CHECK_CACHE.clear()
        modules.module_reply("trader", _sha(INDICATOR), credentials=CREDS)
        modules.module_reply("trader", _sha(SCRIPT), credentials=CREDS)
        modules.module_reply("trader", _sha(b"unknown"), credentials=CREDS)

    assert len(os.listdir("/dev/fd")) == before
