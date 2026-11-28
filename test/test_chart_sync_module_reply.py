"""A module's bytes by content hash, for devices that read charts.

The device asks for a module by the SHA-256 the manifest listed. The server
finds the current manifest entry with that hash, reads the file once, hashes
what it read and serves it only when the two still agree, so a file edited
between the listing and the download is never sent under the old name.
``module_reply`` turns that into the ``(status, headers, body)`` the route
returns: the bytes with immutable caching, or a JSON 404 the app can show. It
never raises for what a caller sends, and never calls ``abort()``, so a device's
404 never reaches the app's browser 404 handler.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os

import pytest

import services.chart_sync_modules as modules
from database import auth_db

KEY = "9f2c4be1d0a8e7f6c5b4a39281706f5e4d3c2b1a09f8e7d6c5b4a3928170615f"
CHANGED = "This indicator changed on OpenAlgo. Open the chart again to fetch it."
NOT_ON = "This indicator is not on OpenAlgo."
INDICATOR = b"export default function ({ registerIndicator }) { /* vwap */ }\n"
SCRIPT = b"study('RSI divergence')\nplot(rsi(close, 14))\n"


@pytest.fixture(autouse=True)
def _fresh_caches():
    modules._HASH_CACHE.clear()
    modules._KEY_CHECK_CACHE.clear()
    yield
    modules._HASH_CACHE.clear()
    modules._KEY_CHECK_CACHE.clear()


@pytest.fixture(autouse=True)
def account(monkeypatch):
    state = {"key": KEY, "has_key": True}
    monkeypatch.setattr(auth_db, "get_api_key_for_tradingview", lambda user_id: state["key"])
    monkeypatch.setattr(auth_db, "get_api_key", lambda user_id: state["has_key"])
    return state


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


def _assert_json_404(reply, sentence):
    status, headers, body = reply
    assert status == 404
    assert headers["Content-Type"] == "application/json"
    assert headers["X-Content-Type-Options"] == "nosniff"
    assert headers["Cache-Control"] == "no-store"
    assert json.loads(body) == {"status": "error", "message": sentence}


# --- Served -------------------------------------------------------------------


def test_a_listed_indicator_is_served_by_its_hash(folders):
    status, headers, body = modules.module_reply("trader", _sha(INDICATOR))

    assert status == 200
    assert body == INDICATOR
    assert headers == {
        "Content-Type": "text/javascript; charset=utf-8",
        "Cache-Control": "private, max-age=31536000, immutable",
        "ETag": f'"{_sha(INDICATOR)}"',
        "X-Content-Type-Options": "nosniff",
    }


def test_an_openscript_source_is_served_as_plain_text(folders):
    status, headers, body = modules.module_reply("trader", _sha(SCRIPT))

    assert status == 200
    assert body == SCRIPT
    assert headers["Content-Type"] == "text/plain; charset=utf-8"
    assert headers["Cache-Control"] == "private, max-age=31536000, immutable"
    assert headers["ETag"] == f'"{_sha(SCRIPT)}"'
    assert headers["X-Content-Type-Options"] == "nosniff"


def test_the_bytes_hash_to_the_name_asked_for(folders):
    for entry in (*modules.manifest("trader").indicators, *modules.manifest("trader").openscript):
        data, _ = modules.read_module("trader", entry.sha256)
        assert hashlib.sha256(data).hexdigest() == entry.sha256
        assert len(data) == entry.bytes


def test_read_module_returns_the_bytes_and_their_content_type(folders):
    assert modules.read_module("trader", _sha(INDICATOR)) == (
        INDICATOR,
        "text/javascript; charset=utf-8",
    )
    assert modules.read_module("trader", _sha(SCRIPT)) == (SCRIPT, "text/plain; charset=utf-8")


def test_a_module_at_the_size_limit_is_served_whole(folders):
    indicators, _ = folders
    data = b"/" * (256 * 1024)
    (indicators / "edge.js").write_bytes(data)

    status, _, body = modules.module_reply("trader", _sha(data))

    assert status == 200 and body == data


# --- The edit race ------------------------------------------------------------


def test_a_file_edited_after_the_listing_is_the_changed_sentence(folders):
    indicators, _ = folders
    listed = modules.manifest("trader").indicators[0].sha256
    (indicators / "vwap_bands.js").write_bytes(b"export default () => {} // edited\n")

    _assert_json_404(modules.module_reply("trader", listed), CHANGED)


def test_a_file_edited_between_the_lookup_and_the_read_is_never_served(folders, monkeypatch):
    """The competing write lands at the read itself, after every check before it."""
    indicators, _ = folders
    listed = modules.manifest("trader").indicators[0].sha256  # warms both caches
    edited = b"export default () => {} // new bytes, same name\n"
    real_read = modules._read_bytes
    reads = []

    def edit_then_read(path):
        reads.append(path.name)
        if path.name == "vwap_bands.js":
            path.write_bytes(edited)
        return real_read(path)

    monkeypatch.setattr(modules, "_read_bytes", edit_then_read)

    reply = modules.module_reply("trader", listed)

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
        fingerprint = hashlib.sha256(KEY.encode()).hexdigest()[:16]
        modules._KEY_CHECK_CACHE[(stale, fingerprint)] = False
    return stale


def test_a_stale_hash_the_read_disagrees_with_is_dropped(folders):
    indicators, _ = folders
    path = (indicators / "vwap_bands.js").resolve()
    modules.manifest("trader")
    stale = _plant_stale_hash(path, checked=True)
    assert modules.manifest("trader").indicators[0].sha256 == stale

    _assert_json_404(modules.module_reply("trader", stale), CHANGED)

    # The next listing names the bytes really there, instead of a hash no read
    # can satisfy for the rest of the day.
    assert modules.manifest("trader").indicators[0].sha256 == _sha(INDICATOR)
    assert modules.module_reply("trader", _sha(INDICATOR))[0] == 200


def test_a_stale_hash_the_key_check_disagrees_with_is_dropped(folders):
    indicators, _ = folders
    path = (indicators / "vwap_bands.js").resolve()
    modules.manifest("trader")
    modules._KEY_CHECK_CACHE.clear()
    _plant_stale_hash(path, checked=False)

    # The check reads the file, finds other bytes, and leaves it out this once.
    assert modules.manifest("trader").indicators == ()

    assert [e.sha256 for e in modules.manifest("trader").indicators] == [_sha(INDICATOR)]


def test_a_file_that_now_holds_the_key_is_not_served(folders, monkeypatch):
    indicators, _ = folders
    listed = modules.manifest("trader").indicators[0].sha256
    (indicators / "vwap_bands.js").write_bytes(f"const apikey = '{KEY}'\n".encode())

    reply = modules.module_reply("trader", listed)

    _assert_json_404(reply, CHANGED)
    assert KEY.encode() not in reply[2]


# --- Not found ----------------------------------------------------------------


def test_an_unknown_hash_is_the_changed_sentence(folders):
    _assert_json_404(modules.module_reply("trader", _sha(b"never listed")), CHANGED)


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
    reply = modules.module_reply("trader", bad)

    assert isinstance(reply, tuple) and len(reply) == 3
    _assert_json_404(reply, NOT_ON)
    assert modules.read_module("trader", bad) is None


def test_a_file_skipped_for_the_key_is_not_served(folders):
    indicators, openscript = folders
    leaky = f"export default () => fetch('/api/v1/funds', {{ body: '{KEY}' }})\n".encode()
    (indicators / "oi_feed.js").write_bytes(leaky)
    leaky_script = f"// {KEY}\n".encode()
    (openscript / "leaky.oscript").write_bytes(leaky_script)

    for data in (leaky, leaky_script):
        reply = modules.module_reply("trader", _sha(data))
        _assert_json_404(reply, CHANGED)
        assert KEY.encode() not in reply[2]


def test_a_file_skipped_as_too_large_is_not_served(folders):
    indicators, _ = folders
    big = b"x" * (256 * 1024 + 1)
    (indicators / "huge.js").write_bytes(big)

    _assert_json_404(modules.module_reply("trader", _sha(big)), CHANGED)


def test_a_file_past_the_count_is_not_served(folders):
    indicators, _ = folders
    for n in range(64):
        (indicators / f"a{n:02d}.js").write_bytes(f"// {n}\n".encode())
    late = b"// the 66th indicator, after vwap_bands.js\n"
    (indicators / "zz_late.js").write_bytes(late)

    _assert_json_404(modules.module_reply("trader", _sha(late)), CHANGED)


def test_a_compiled_program_is_never_returned(folders):
    _, openscript = folders
    program = b'{"version": 1, "code": []}'
    (openscript / "rsi_div.oscript.program.json").write_bytes(program)

    _assert_json_404(modules.module_reply("trader", _sha(program)), CHANGED)
    assert modules.read_module("trader", _sha(program)) is None


def test_a_link_is_never_followed(folders, tmp_path):
    indicators, _ = folders
    outside = tmp_path / "outside.js"
    outside.write_bytes(b"export default () => {} // outside the folder\n")
    try:
        (indicators / "linked.js").symlink_to(outside)
    except (OSError, NotImplementedError):
        pytest.skip("symbolic links are not available here")

    _assert_json_404(modules.module_reply("trader", _sha(outside.read_bytes())), CHANGED)


def test_a_file_swapped_for_a_link_after_the_listing_is_not_served(folders, tmp_path, monkeypatch):
    """Same bytes behind a link: the read refuses the link itself."""
    indicators, _ = folders
    listed = modules.manifest("trader").indicators[0].sha256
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

    _assert_json_404(modules.module_reply("trader", listed), CHANGED)


def test_a_missing_folder_serves_nothing(tmp_path, monkeypatch):
    monkeypatch.setattr(modules, "INDICATORS_DIR", tmp_path / "absent")
    monkeypatch.setattr(modules, "OPENSCRIPT_DIR", tmp_path / "absent-too")

    _assert_json_404(modules.module_reply("trader", _sha(INDICATOR)), CHANGED)


# --- Failures inside ----------------------------------------------------------


def test_a_key_that_cannot_be_read_is_a_json_500_that_holds_no_key(folders, account, caplog):
    account["key"] = None
    account["has_key"] = None
    caplog.set_level(logging.DEBUG)

    status, headers, body = modules.module_reply("trader", _sha(INDICATOR))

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

    status, headers, body = modules.module_reply("trader", _sha(INDICATOR))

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
    modules.manifest("trader")  # warm the caches: only the serving read opens a file
    opened = []
    real_open = open

    def tracking_open(*args, **kwargs):
        handle = real_open(*args, **kwargs)
        opened.append(handle)
        return handle

    monkeypatch.setattr(modules, "open", tracking_open, raising=False)

    status, _, body = modules.module_reply("trader", _sha(INDICATOR))

    assert status == 200 and body == INDICATOR
    assert len(opened) == 1
    assert opened[0].closed


def test_repeated_replies_leave_no_descriptor_open(folders):
    if not os.path.isdir("/dev/fd"):
        pytest.skip("no /dev/fd to count descriptors with")
    modules.module_reply("trader", _sha(INDICATOR))
    before = len(os.listdir("/dev/fd"))

    for _ in range(100):
        modules._HASH_CACHE.clear()
        modules._KEY_CHECK_CACHE.clear()
        modules.module_reply("trader", _sha(INDICATOR))
        modules.module_reply("trader", _sha(SCRIPT))
        modules.module_reply("trader", _sha(b"unknown"))

    assert len(os.listdir("/dev/fd")) == before
