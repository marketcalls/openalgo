"""No module that holds the account's API key is ever listed for a device.

The custom indicators guide teaches ``fetch('/api/v1/...')`` from an
indicator, and ``/api/v1`` takes only an API key, so a working indicator of
that kind usually has the key written into its source. Devices that read charts
download every listed module's bytes, so a file whose bytes hold the key is
left out (``contains_api_key``) and never served. The check is cached by the
file's hash and a fingerprint of the key, so a regenerated key is checked again
and an unchanged file is not. The key itself never reaches a log line, an
exception message or the manifest.
"""

from __future__ import annotations

import hashlib
import json
import logging

import pytest

import services.chart_sync_modules as modules
from database import auth_db
from utils.thread_safe_cache import LockedTTLCache

KEY = "9f2c4be1d0a8e7f6c5b4a39281706f5e4d3c2b1a09f8e7d6c5b4a3928170615f"
NEW_KEY = "1a2b3c4d5e6f708192a3b4c5d6e7f8091a2b3c4d5e6f708192a3b4c5d6e7f809"
OTHER_HEX = "0" * 32 + "f" * 32


@pytest.fixture(autouse=True)
def _fresh_caches():
    modules._HASH_CACHE.clear()
    modules._KEY_CHECK_CACHE.clear()
    yield
    modules._HASH_CACHE.clear()
    modules._KEY_CHECK_CACHE.clear()


class Account:
    """The account's API key as auth_db reports it, switchable per test."""

    def __init__(self):
        self.key: str | None = KEY
        self.has_key: bool | None = True
        self.reads: list[str] = []

    def get_api_key_for_tradingview(self, user_id):
        self.reads.append(user_id)
        return self.key

    def get_api_key(self, user_id):
        return self.has_key


@pytest.fixture
def account(monkeypatch):
    holder = Account()
    monkeypatch.setattr(auth_db, "get_api_key_for_tradingview", holder.get_api_key_for_tradingview)
    monkeypatch.setattr(auth_db, "get_api_key", holder.get_api_key)
    return holder


@pytest.fixture
def folders(tmp_path, monkeypatch):
    indicators = tmp_path / "indicators"
    openscript = tmp_path / "openscript"
    indicators.mkdir()
    openscript.mkdir()
    monkeypatch.setattr(modules, "INDICATORS_DIR", indicators)
    monkeypatch.setattr(modules, "OPENSCRIPT_DIR", openscript)
    return indicators, openscript


@pytest.fixture
def searches(monkeypatch):
    calls = []
    real = modules._holds_key

    def counting(data, key):
        calls.append(hashlib.sha256(data).hexdigest())
        return real(data, key)

    monkeypatch.setattr(modules, "_holds_key", counting)
    return calls


def _indicator_with(key: str) -> bytes:
    return (
        "export default function ({ registerIndicator, createTier2Indicator }) {\n"
        f"  const apikey = '{key}'\n"
        "  registerIndicator(createTier2Indicator({ id: 'oi', async fetch() {\n"
        "    return fetch('/api/v1/history', { method: 'POST', body: JSON.stringify({ apikey }) })\n"
        "  } }))\n"
        "}\n"
    ).encode()


def _files(result):
    return [e.file for e in result.indicators], [e.file for e in result.openscript]


def test_an_indicator_holding_the_key_is_skipped(account, folders):
    indicators, _ = folders
    (indicators / "oi_feed.js").write_bytes(_indicator_with(KEY))
    (indicators / "vwap.js").write_bytes(b"export default () => {}\n")

    result = modules.manifest("trader")

    assert _files(result) == (["vwap.js"], [])
    assert result.skipped == ({"file": "oi_feed.js", "reason": "contains_api_key"},)
    assert "oi_feed.js" not in json.dumps(result.as_json()["indicators"])


def test_an_openscript_source_holding_the_key_is_skipped(account, folders):
    _, openscript = folders
    (openscript / "leaky.oscript").write_bytes(f"// key {KEY}\nstudy('x')\n".encode())
    (openscript / "clean.oscript").write_bytes(b"study('clean')\n")

    result = modules.manifest("trader")

    assert _files(result) == ([], ["clean.oscript"])
    assert result.skipped == ({"file": "leaky.oscript", "reason": "contains_api_key"},)


def test_the_key_is_found_at_the_very_start_and_end_of_a_file(account, folders):
    indicators, _ = folders
    (indicators / "start.js").write_bytes(KEY.encode() + b"\n// rest")
    (indicators / "end.js").write_bytes(b"// head\n" + KEY.encode())
    (indicators / "only.js").write_bytes(KEY.encode())

    result = modules.manifest("trader")

    assert result.indicators == ()
    assert {item["file"] for item in result.skipped} == {"start.js", "end.js", "only.js"}


def test_a_file_holding_another_64_hex_string_is_listed(account, folders):
    indicators, _ = folders
    (indicators / "hashes.js").write_bytes(f"const known = '{OTHER_HEX}'\n".encode())
    (indicators / "half.js").write_bytes(f"const part = '{KEY[:32]}'\n".encode())

    result = modules.manifest("trader")

    assert _files(result) == (["half.js", "hashes.js"], [])
    assert result.skipped == ()


def test_a_regenerated_key_is_checked_again(account, folders):
    indicators, _ = folders
    (indicators / "old_key.js").write_bytes(_indicator_with(KEY))
    (indicators / "new_key.js").write_bytes(_indicator_with(NEW_KEY))

    first = modules.manifest("trader")
    assert _files(first) == (["new_key.js"], [])
    assert first.skipped == ({"file": "old_key.js", "reason": "contains_api_key"},)

    account.key = NEW_KEY

    second = modules.manifest("trader")
    assert _files(second) == (["old_key.js"], [])
    assert second.skipped == ({"file": "new_key.js", "reason": "contains_api_key"},)
    assert second.digest != first.digest


def test_an_unchanged_file_and_key_are_not_searched_twice(account, folders, searches):
    indicators, openscript = folders
    (indicators / "a.js").write_bytes(b"export default () => {}\n")
    (indicators / "leak.js").write_bytes(_indicator_with(KEY))
    (openscript / "s.oscript").write_bytes(b"study('s')\n")

    modules.manifest("trader")
    assert len(searches) == 3

    again = modules.manifest("trader")

    assert len(searches) == 3
    assert _files(again) == (["a.js"], ["s.oscript"])
    assert again.skipped == ({"file": "leak.js", "reason": "contains_api_key"},)


def test_the_check_cache_is_keyed_by_file_hash_and_key_fingerprint(account, folders):
    indicators, _ = folders
    data = b"export default () => {}\n"
    (indicators / "a.js").write_bytes(data)

    modules.manifest("trader")

    fingerprint = hashlib.sha256(KEY.encode()).hexdigest()[:16]
    assert modules._KEY_CHECK_CACHE.keys() == [(hashlib.sha256(data).hexdigest(), fingerprint)]
    assert isinstance(modules._KEY_CHECK_CACHE, LockedTTLCache)
    assert modules._KEY_CHECK_CACHE.ttl == 24 * 60 * 60


def test_no_key_on_the_account_lists_everything_and_searches_nothing(account, folders, searches):
    account.key = None
    account.has_key = False
    indicators, openscript = folders
    (indicators / "leak.js").write_bytes(_indicator_with(KEY))
    (openscript / "s.oscript").write_bytes(b"study('s')\n")

    result = modules.manifest("trader")

    assert _files(result) == (["leak.js"], ["s.oscript"])
    assert result.skipped == ()
    assert searches == []


def test_empty_folders_do_not_read_the_key(account, folders):
    assert modules.manifest("trader").as_json() == {
        "indicators": [],
        "openscript": [],
        "skipped": [],
    }
    assert account.reads == []


def test_the_key_is_read_for_the_user_the_listing_is_for(account, folders):
    indicators, _ = folders
    (indicators / "a.js").write_bytes(b"// a\n")

    modules.manifest("trader-one")

    assert account.reads == ["trader-one"]


def test_an_empty_key_is_not_a_key_that_matches_everything(account, folders):
    account.key = ""
    account.has_key = False
    indicators, _ = folders
    (indicators / "a.js").write_bytes(b"// a\n")

    assert _files(modules.manifest("trader")) == (["a.js"], [])


@pytest.mark.parametrize(
    ("key", "has_key"),
    [(None, None), (None, True), ("", True), ("", None)],
    ids=["read-failed", "key-unreadable", "decrypt-empty", "empty-and-failed"],
)
def test_a_key_that_cannot_be_read_lists_no_module(account, folders, key, has_key):
    """A failed read is reported as "no key", so it is told apart and refused."""
    account.key = key
    account.has_key = has_key
    indicators, _ = folders
    (indicators / "leak.js").write_bytes(_indicator_with(KEY))

    with pytest.raises(modules.ModulesUnavailable) as raised:
        modules.manifest("trader")

    assert KEY not in str(raised.value)


@pytest.mark.parametrize("username", ["", None, 42])
def test_a_listing_needs_a_username(account, folders, username):
    indicators, _ = folders
    (indicators / "leak.js").write_bytes(_indicator_with(KEY))

    with pytest.raises(ValueError):
        modules.manifest(username)


def test_a_file_edited_while_its_check_ran_is_left_out(account, folders, monkeypatch):
    """The cached hash said one thing and the bytes read for the check another."""
    indicators, _ = folders
    path = indicators / "racy.js"
    path.write_bytes(b"// before\n")
    account.key = None
    account.has_key = False
    modules.manifest("trader")  # caches the hash, checks nothing
    account.key = KEY
    account.has_key = True
    real_read = modules._read_bytes

    def edited_then_read(target):
        if target.name == "racy.js":
            return b"// after, edited\n"
        return real_read(target)

    monkeypatch.setattr(modules, "_read_bytes", edited_then_read)

    result = modules.manifest("trader")

    # Listing it would name bytes nobody checked; it is not skipped either,
    # because nothing is known to be wrong with it. The next listing hashes it.
    assert result.indicators == ()
    assert result.skipped == ()
    assert modules._KEY_CHECK_CACHE.keys() == []


def test_the_key_never_reaches_a_log_line_or_the_output(account, folders, caplog, monkeypatch):
    indicators, openscript = folders
    (indicators / "leak.js").write_bytes(_indicator_with(KEY))
    (openscript / "leak.oscript").write_bytes(f"// {KEY}\n".encode())
    (indicators / "fine.js").write_bytes(b"// fine\n")
    caplog.set_level(logging.DEBUG)

    result = modules.manifest("trader")
    text = json.dumps(result.as_json())
    shown = repr(result) + str(result)

    # The failure paths log too: an unreadable file and a key that cannot be read.
    def unreadable(path):
        raise PermissionError(13, "Permission denied", str(path))

    modules._HASH_CACHE.clear()
    modules._KEY_CHECK_CACHE.clear()
    with monkeypatch.context() as patched:
        patched.setattr(modules, "open", lambda *a, **k: unreadable(a[0]), raising=False)
        modules.manifest("trader")

    account.key = None
    account.has_key = True
    with pytest.raises(modules.ModulesUnavailable) as raised:
        modules.manifest("trader")

    for output in (caplog.text, text, shown, str(raised.value), repr(raised.value)):
        assert KEY not in output
        assert KEY[:16] not in output
    assert len(result.skipped) == 2


def test_the_guide_warns_beside_its_api_example():
    """The guide's /api/v1 example is where a trader learns to paste a key in."""
    from pathlib import Path

    docs = Path(__file__).resolve().parents[1] / "docs"
    guide = (docs / "custom-indicators.md").read_text(encoding="utf-8").splitlines()
    example = next(n for n, line in enumerate(guide) if "fetch(`/api/v1/" in line)
    following = "\n".join(guide[example : example + 15])
    assert "Never write your API key into an indicator" in following
    assert "(#on-a-phone-or-tv)" in following
    assert "## On a phone or TV" in guide

    openscript = (docs / "openscript.md").read_text(encoding="utf-8")
    assert "custom-indicators.md#on-a-phone-or-tv" in openscript
