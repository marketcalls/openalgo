"""The manifest of the trader's chart modules that devices download by hash.

A signed-in device reads the trader's custom indicators
(``strategies/indicators/*.js``) and OpenScript sources
(``strategies/openscript/*.oscript``) by content hash, so the listing has to
name every file it will serve by the SHA-256 of its bytes, follow the name
rules the web routes already use, refuse links, and stay within the limits a
device loads. These tests pin that listing; the credential check and the bytes
reply have their own files.
"""

from __future__ import annotations

import ast
import hashlib
import json
import os
import sys
from pathlib import Path

import pytest

import services.chart_sync_modules as modules
from utils.thread_safe_cache import LockedTTLCache

REPO = Path(__file__).resolve().parents[1]
SERVICE = REPO / "services" / "chart_sync_modules.py"

KIB = 1024

#: This file is about the listing; the credential check has its own file.
NONE = ()


@pytest.fixture(autouse=True)
def _fresh_caches():
    modules._HASH_CACHE.clear()
    yield
    modules._HASH_CACHE.clear()


@pytest.fixture
def folders(tmp_path, monkeypatch):
    indicators = tmp_path / "indicators"
    openscript = tmp_path / "openscript"
    indicators.mkdir()
    openscript.mkdir()
    monkeypatch.setattr(modules, "INDICATORS_DIR", indicators)
    monkeypatch.setattr(modules, "OPENSCRIPT_DIR", openscript)
    return indicators, openscript


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _write(folder: Path, name: str, data: bytes) -> bytes:
    (folder / name).write_bytes(data)
    return data


def _expected_digest(rows):
    text = json.dumps(sorted(rows), separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(text.encode("ascii")).hexdigest()


def _can_symlink(tmp_path: Path) -> bool:
    probe = tmp_path / "probe-link"
    try:
        probe.symlink_to(tmp_path)
    except (OSError, NotImplementedError):
        return False
    probe.unlink()
    return True


# --- What is listed -----------------------------------------------------------


def test_three_indicators_and_two_scripts_are_listed_with_their_hashes(folders):
    indicators, openscript = folders
    vwap = _write(indicators, "vwap_bands.js", b"export default function (api) { /* vwap */ }\n")
    ema = _write(indicators, "ema-ribbon.js", b"export default function (api) { /* ema */ }\n")
    oi = _write(indicators, "Oi.Feed.js", b"export default function (api) { /* oi */ }\n")
    rsi = _write(openscript, "rsi_div.oscript", b"study('RSI divergence')\n")
    trend = _write(openscript, "my.trend.oscript", b"study('Trend')\n")

    result = modules.manifest("trader", credentials=NONE)

    assert [e.file for e in result.indicators] == ["Oi.Feed.js", "ema-ribbon.js", "vwap_bands.js"]
    by_file = {e.file: e for e in result.indicators}
    for name, data in (("vwap_bands.js", vwap), ("ema-ribbon.js", ema), ("Oi.Feed.js", oi)):
        entry = by_file[name]
        assert entry.kind == "indicator"
        assert entry.sha256 == _sha(data)
        assert entry.bytes == len(data)
        assert entry.id is None

    assert [e.file for e in result.openscript] == ["my.trend.oscript", "rsi_div.oscript"]
    scripts = {e.file: e for e in result.openscript}
    assert scripts["rsi_div.oscript"].id == "openscript:rsi_div"
    assert scripts["my.trend.oscript"].id == "openscript:my.trend"
    assert scripts["rsi_div.oscript"].sha256 == _sha(rsi)
    assert scripts["my.trend.oscript"].bytes == len(trend)
    assert all(e.kind == "openscript" for e in result.openscript)
    assert result.skipped == ()


def test_as_json_is_the_shape_the_design_fixes(folders):
    indicators, openscript = folders
    vwap = _write(indicators, "vwap_bands.js", b"export default () => {}\n")
    rsi = _write(openscript, "rsi_div.oscript", b"study('x')\n")
    _write(indicators, "huge.js", b"x" * (256 * KIB + 1))

    assert modules.manifest("trader", credentials=NONE).as_json() == {
        "indicators": [{"file": "vwap_bands.js", "sha256": _sha(vwap), "bytes": len(vwap)}],
        "openscript": [
            {
                "file": "rsi_div.oscript",
                "id": "openscript:rsi_div",
                "sha256": _sha(rsi),
                "bytes": len(rsi),
            }
        ],
        "skipped": [{"file": "huge.js", "reason": "too_large"}],
    }
    # Plain JSON all the way down, so the state reply can embed it as is.
    json.dumps(modules.manifest("trader", credentials=NONE).as_json())


def test_names_the_rules_refuse_programs_backups_and_directories_are_not_listed(folders):
    indicators, openscript = folders
    _write(indicators, "good.js", b"export default () => {}\n")
    _write(indicators, "_hidden.js", b"x")
    _write(indicators, ".dot.js", b"x")
    _write(indicators, "space name.js", b"x")
    _write(indicators, "good.js.bak", b"x")
    _write(indicators, "module.mjs", b"x")
    _write(indicators, ("a" * 65) + ".js", b"x")
    (indicators / "folder.js").mkdir()
    _write(openscript, "rsi.oscript", b"study('x')\n")
    _write(openscript, "rsi.oscript.program.json", b'{"program": 1}')
    _write(openscript, "rsi.oscript.bak", b"x")
    (openscript / "nested.oscript").mkdir()

    result = modules.manifest("trader", credentials=NONE)

    assert [e.file for e in result.indicators] == ["good.js"]
    assert [e.file for e in result.openscript] == ["rsi.oscript"]
    assert result.skipped == ()


def test_a_name_with_a_trailing_newline_is_not_listed(folders):
    if sys.platform == "win32":
        pytest.skip("Windows file names cannot hold a newline")
    indicators, _ = folders
    _write(indicators, "trick.js\n", b"x")
    assert modules.manifest("trader", credentials=NONE).indicators == ()


def test_the_folders_resolve_against_the_working_directory(tmp_path, monkeypatch):
    assert modules.INDICATORS_DIR == Path("strategies") / "indicators"
    assert modules.OPENSCRIPT_DIR == Path("strategies") / "openscript"
    (tmp_path / "strategies" / "indicators").mkdir(parents=True)
    (tmp_path / "strategies" / "openscript").mkdir(parents=True)
    data = _write(tmp_path / "strategies" / "indicators", "cwd.js", b"export default () => {}\n")
    monkeypatch.chdir(tmp_path)

    result = modules.manifest("trader", credentials=NONE)

    assert [(e.file, e.sha256) for e in result.indicators] == [("cwd.js", _sha(data))]


def test_a_missing_folder_lists_nothing(tmp_path, monkeypatch):
    monkeypatch.setattr(modules, "INDICATORS_DIR", tmp_path / "absent-indicators")
    monkeypatch.setattr(modules, "OPENSCRIPT_DIR", tmp_path / "absent-openscript")

    result = modules.manifest("trader", credentials=NONE)

    assert result.indicators == () and result.openscript == () and result.skipped == ()
    assert result.digest == _expected_digest([])
    assert result.as_json() == {"indicators": [], "openscript": [], "skipped": []}


def test_a_folder_that_is_a_file_lists_nothing(tmp_path, monkeypatch):
    not_a_folder = tmp_path / "indicators"
    not_a_folder.write_bytes(b"x")
    monkeypatch.setattr(modules, "INDICATORS_DIR", not_a_folder)
    monkeypatch.setattr(modules, "OPENSCRIPT_DIR", tmp_path / "absent")

    assert modules.manifest("trader", credentials=NONE).indicators == ()


# --- Links --------------------------------------------------------------------


def test_a_link_inside_the_folder_pointing_outside_it_is_skipped(folders, tmp_path):
    if not _can_symlink(tmp_path):
        pytest.skip("symbolic links are not available here")
    indicators, openscript = folders
    outside = tmp_path / "elsewhere.js"
    outside.write_bytes(b"export default () => {} // outside\n")
    (indicators / "linked.js").symlink_to(outside)
    outside_script = tmp_path / "elsewhere.oscript"
    outside_script.write_bytes(b"study('outside')\n")
    (openscript / "linked.oscript").symlink_to(outside_script)

    result = modules.manifest("trader", credentials=NONE)

    assert result.indicators == () and result.openscript == ()
    assert result.skipped == (
        {"file": "linked.js", "reason": "outside_folder"},
        {"file": "linked.oscript", "reason": "outside_folder"},
    )


def test_a_link_to_a_file_in_the_same_folder_is_skipped_too(folders, tmp_path):
    if not _can_symlink(tmp_path):
        pytest.skip("symbolic links are not available here")
    indicators, _ = folders
    real = _write(indicators, "real.js", b"export default () => {}\n")
    (indicators / "alias.js").symlink_to(indicators / "real.js")

    result = modules.manifest("trader", credentials=NONE)

    assert [(e.file, e.sha256) for e in result.indicators] == [("real.js", _sha(real))]
    assert result.skipped == ({"file": "alias.js", "reason": "outside_folder"},)


def test_a_path_that_resolves_outside_the_folder_is_skipped(folders, monkeypatch):
    indicators, _ = folders
    _write(indicators, "inside.js", b"export default () => {}\n")
    _write(indicators, "moved.js", b"export default () => {}\n")
    real = os.path.realpath

    def resolves_elsewhere(path, *args, **kwargs):
        if os.path.basename(str(path)) == "moved.js":
            return os.path.join(os.path.dirname(real(str(path))), "..", "moved.js")
        return real(path, *args, **kwargs)

    monkeypatch.setattr(modules.os.path, "realpath", resolves_elsewhere)

    result = modules.manifest("trader", credentials=NONE)

    assert [e.file for e in result.indicators] == ["inside.js"]
    assert result.skipped == ({"file": "moved.js", "reason": "outside_folder"},)


# --- Limits -------------------------------------------------------------------


def test_a_file_over_256_kib_is_too_large_and_one_at_the_limit_is_listed(folders):
    indicators, openscript = folders
    _write(indicators, "big.js", b"x" * (256 * KIB + 1))
    edge = _write(indicators, "edge.js", b"y" * (256 * KIB))
    _write(openscript, "big.oscript", b"z" * (256 * KIB + 1))

    result = modules.manifest("trader", credentials=NONE)

    assert [(e.file, e.bytes, e.sha256) for e in result.indicators] == [
        ("edge.js", 256 * KIB, _sha(edge))
    ]
    assert result.openscript == ()
    assert result.skipped == (
        {"file": "big.js", "reason": "too_large"},
        {"file": "big.oscript", "reason": "too_large"},
    )


def test_the_65th_file_of_a_kind_is_too_many(folders):
    indicators, openscript = folders
    for n in range(65):
        _write(indicators, f"ind{n:03d}.js", f"// {n}\n".encode())
    for n in range(3):
        _write(openscript, f"s{n}.oscript", f"// {n}\n".encode())

    result = modules.manifest("trader", credentials=NONE)

    assert len(result.indicators) == 64
    assert [e.file for e in result.indicators] == [f"ind{n:03d}.js" for n in range(64)]
    assert result.skipped == ({"file": "ind064.js", "reason": "too_many"},)
    # The count is per kind: the scripts are not pushed out by the indicators.
    assert len(result.openscript) == 3


def test_four_mib_in_all_by_name_order(folders):
    indicators, openscript = folders
    # Sixteen indicators of 256 KiB fill the 4 MiB exactly.
    for n in range(16):
        _write(indicators, f"full{n:02d}.js", bytes([65 + n]) * (256 * KIB))
    _write(indicators, "zz_small.js", b"// one more\n")
    _write(openscript, "late.oscript", b"study('late')\n")

    result = modules.manifest("trader", credentials=NONE)

    assert [e.file for e in result.indicators] == [f"full{n:02d}.js" for n in range(16)]
    assert sum(e.bytes for e in result.indicators) == 4 * 1024 * KIB
    assert result.openscript == ()
    assert result.skipped == (
        {"file": "zz_small.js", "reason": "too_many"},
        {"file": "late.oscript", "reason": "too_many"},
    )


def test_skipped_files_do_not_use_up_the_allowance(folders):
    indicators, _ = folders
    _write(indicators, "a_big.js", b"x" * (300 * KIB))
    for n in range(64):
        _write(indicators, f"b{n:02d}.js", f"// {n}\n".encode())

    result = modules.manifest("trader", credentials=NONE)

    assert len(result.indicators) == 64
    assert result.skipped == ({"file": "a_big.js", "reason": "too_large"},)


def test_a_file_that_grows_past_the_limit_after_it_was_measured_is_too_large(folders, monkeypatch):
    indicators, _ = folders
    _write(indicators, "grows.js", b"x" * 10)
    real_read = modules._read_bytes

    def grows_then_reads(path):
        Path(path).write_bytes(b"x" * (256 * KIB + 5))
        return real_read(path)

    monkeypatch.setattr(modules, "_read_bytes", grows_then_reads)

    result = modules.manifest("trader", credentials=NONE)

    assert result.indicators == ()
    assert result.skipped == ({"file": "grows.js", "reason": "too_large"},)


# --- The hash cache -----------------------------------------------------------


def test_a_second_listing_with_nothing_changed_hashes_nothing(folders, monkeypatch):
    indicators, openscript = folders
    contents = {
        _write(indicators, "a.js", b"export default () => {} // a\n"),
        _write(indicators, "b.js", b"export default () => {} // b\n"),
        _write(openscript, "c.oscript", b"study('c')\n"),
    }
    modules.manifest("trader", credentials=NONE)

    hashed = []
    real_sha256 = hashlib.sha256

    def counting(data=b"", *args, **kwargs):
        hashed.append(bytes(data))
        return real_sha256(data, *args, **kwargs)

    monkeypatch.setattr(modules.hashlib, "sha256", counting)
    reads = []
    real_read = modules._read_bytes
    monkeypatch.setattr(modules, "_read_bytes", lambda path: reads.append(path) or real_read(path))

    again = modules.manifest("trader", credentials=NONE)

    assert [e.file for e in again.indicators] == ["a.js", "b.js"]
    assert not contents.intersection(hashed), "a file was hashed again although nothing changed"
    assert reads == []


def test_the_hash_cache_is_keyed_by_path_size_and_both_times(folders):
    indicators, _ = folders
    _write(indicators, "a.js", b"export default () => {}\n")
    modules.manifest("trader", credentials=NONE)

    path = (indicators / "a.js").resolve()
    st = os.lstat(path)
    assert modules._HASH_CACHE.keys() == [(str(path), st.st_size, st.st_mtime_ns, st.st_ctime_ns)]


def test_an_edit_that_keeps_the_size_changes_the_hash(folders):
    indicators, _ = folders
    path = indicators / "same_size.js"
    first = _write(indicators, "same_size.js", b"export default () => 1\n")
    before = modules.manifest("trader", credentials=NONE).indicators[0]
    st = os.stat(path)

    second = b"export default () => 2\n"
    assert len(second) == len(first)
    path.write_bytes(second)
    os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns + 2_000_000_000))

    after = modules.manifest("trader", credentials=NONE).indicators[0]

    assert before.sha256 == _sha(first)
    assert after.sha256 == _sha(second)
    assert after.bytes == before.bytes


def test_the_hash_caches_are_locked_ttl_caches():
    assert isinstance(modules._HASH_CACHE, LockedTTLCache)
    assert modules._HASH_CACHE.maxsize == 512
    assert modules._HASH_CACHE.ttl == 24 * 60 * 60


def test_the_service_builds_no_plain_ttlcache():
    tree = ast.parse(SERVICE.read_text(encoding="utf-8"), filename=str(SERVICE))
    plain = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            func = node.func
            name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", None)
            if name == "TTLCache":
                plain.append(node.lineno)
    assert plain == []


# --- The digest ---------------------------------------------------------------


def test_the_digest_is_the_hash_of_the_sorted_rows(folders):
    indicators, openscript = folders
    a = _write(indicators, "a.js", b"// a\n")
    s = _write(openscript, "s.oscript", b"study('s')\n")
    _write(indicators, "z_big.js", b"x" * (256 * KIB + 1))

    result = modules.manifest("trader", credentials=NONE)

    assert len(result.digest) == 64 and all(c in "0123456789abcdef" for c in result.digest)
    assert result.digest == _expected_digest(
        [
            ["indicator", "a.js", _sha(a)],
            ["openscript", "s.oscript", _sha(s)],
            ["indicator", "z_big.js", "skipped:too_large"],
        ]
    )


def test_the_digest_changes_with_content_and_not_with_listing_order(folders, monkeypatch):
    indicators, openscript = folders
    for name in ("c.js", "a.js", "b.js"):
        _write(indicators, name, f"// {name}\n".encode())
    _write(openscript, "s.oscript", b"study('s')\n")
    first = modules.manifest("trader", credentials=NONE).digest

    real_scandir = os.scandir

    class Reversed:
        def __init__(self, path):
            self._inner = real_scandir(path)

        def __enter__(self):
            return reversed(list(self._inner))

        def __exit__(self, *exc):
            self._inner.close()
            return False

    with monkeypatch.context() as patched:
        patched.setattr(modules.os, "scandir", Reversed)
        assert modules.manifest("trader", credentials=NONE).digest == first

    _write(indicators, "b.js", b"// b, edited\n")
    assert modules.manifest("trader", credentials=NONE).digest != first


def test_a_new_skipped_file_changes_the_digest(folders):
    indicators, _ = folders
    _write(indicators, "a.js", b"// a\n")
    first = modules.manifest("trader", credentials=NONE).digest

    _write(indicators, "huge.js", b"x" * (256 * KIB + 1))

    assert modules.manifest("trader", credentials=NONE).digest != first


# --- Name rules ---------------------------------------------------------------


def test_the_name_rules_are_the_web_routes_own():
    from blueprints.custom_indicators import _SAFE_NAME
    from services.openscript_store import SAFE_NAME

    assert modules.INDICATOR_NAME.pattern == _SAFE_NAME.pattern
    assert modules.INDICATOR_NAME.flags == _SAFE_NAME.flags
    assert modules.OPENSCRIPT_NAME.pattern == SAFE_NAME.pattern
    assert modules.OPENSCRIPT_NAME.flags == SAFE_NAME.flags


def test_the_service_imports_no_blueprint():
    tree = ast.parse(SERVICE.read_text(encoding="utf-8"), filename=str(SERVICE))
    imported = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.append(node.module)
    assert not [name for name in imported if name == "blueprints" or name.startswith("blueprints.")]


# --- File handles -------------------------------------------------------------


def test_every_file_it_opens_is_closed_before_it_returns(folders, monkeypatch):
    indicators, openscript = folders
    _write(indicators, "a.js", b"// a\n")
    _write(indicators, "b.js", b"// b\n")
    _write(openscript, "s.oscript", b"study('s')\n")
    opened = []
    real_open = open

    def tracking_open(*args, **kwargs):
        handle = real_open(*args, **kwargs)
        opened.append(handle)
        return handle

    monkeypatch.setattr(modules, "open", tracking_open, raising=False)

    modules.manifest("trader", credentials=NONE)

    assert len(opened) == 3
    assert all(handle.closed for handle in opened)


def _open_fd_count() -> int:
    return len(os.listdir("/dev/fd"))


def test_repeated_listings_leave_no_descriptor_open(folders):
    if not os.path.isdir("/dev/fd"):
        pytest.skip("no /dev/fd to count descriptors with")
    indicators, openscript = folders
    for n in range(5):
        _write(indicators, f"i{n}.js", f"// {n}\n".encode())
        _write(openscript, f"s{n}.oscript", f"// {n}\n".encode())
    modules.manifest("trader", credentials=NONE)
    before = _open_fd_count()

    for _ in range(100):
        modules._HASH_CACHE.clear()  # every listing reads every file again
        modules.manifest("trader", credentials=NONE)

    assert _open_fd_count() == before
