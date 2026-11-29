"""No module that holds a credential the server keeps is ever listed for a device.

The custom indicators guide teaches ``fetch('/api/v1/...')`` from an
indicator, and ``/api/v1`` takes only an API key, so a working indicator of
that kind usually has the key written into its source; an input or a comment
can hold a bot token or a webhook address just as easily. Devices that read
charts download every listed module's bytes, so a file whose bytes hold any
credential the caller passes is left out (``contains_credential``, with the
kind of the credential) and never served.

The service reads no credential itself: the caller passes the ``(kind,
value)`` pairs (the deferred device route reads them with a reader that fails
closed), so the module cannot fall back to a reader that answers a failed read
as "no key". The check is cached by the file's hash and a fingerprint of the
whole set, so a regenerated key or a new broker token is checked again and an
unchanged file is not. No value ever reaches a log line, an exception, a
``repr`` or the manifest.
"""

from __future__ import annotations

import ast
import hashlib
import json
import logging
import re
from pathlib import Path

import pytest

import services.chart_sync_modules as modules
from utils.thread_safe_cache import LockedTTLCache

REPO = Path(__file__).resolve().parents[1]
SERVICE = REPO / "services" / "chart_sync_modules.py"

KEY = "9f2c4be1d0a8e7f6c5b4a39281706f5e4d3c2b1a09f8e7d6c5b4a3928170615f"
NEW_KEY = "1a2b3c4d5e6f708192a3b4c5d6e7f8091a2b3c4d5e6f708192a3b4c5d6e7f809"
BROKER_KEY = "brk-5f2e9a1c7d3b8e60"
BROKER_TOKEN = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiJ0cmFkZXIifQ.c2lnbmF0dXJlLXBhcnQ"
TELEGRAM = "7123456789:AAHdqTcvCH1vGWJxfSeofSAs0K5PALDsaw"
ALERT_CHANNEL = "https://hooks.example.invalid/services/T0000/B0000/abcdefghijklmnop"
SERVER_SECRET = "c0ffee" * 10 + "beef"
OTHER_HEX = "0" * 32 + "f" * 32

CREDS = (
    ("api_key", KEY),
    ("broker_key", BROKER_KEY),
    ("broker_token", BROKER_TOKEN),
    ("telegram", TELEGRAM),
    ("alert_channel", ALERT_CHANNEL),
    ("server_secret", SERVER_SECRET),
)
VALUES = tuple(value for _, value in CREDS)
NONE = ()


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
    monkeypatch.setattr(modules, "INDICATORS_DIR", indicators)
    monkeypatch.setattr(modules, "OPENSCRIPT_DIR", openscript)
    return indicators, openscript


@pytest.fixture
def searches(monkeypatch):
    """The SHA-256 of every byte string searched for credentials."""
    calls = []
    real = modules._first_match

    def counting(data, patterns):
        calls.append(hashlib.sha256(data).hexdigest())
        return real(data, patterns)

    monkeypatch.setattr(modules, "_first_match", counting)
    return calls


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _fingerprint(values) -> str:
    joined = "\0".join(sorted(set(values)))
    return hashlib.sha256(joined.encode("utf-8")).hexdigest()[:16]


def _indicator_with(secret: str) -> bytes:
    return (
        "export default function ({ registerIndicator, createTier2Indicator }) {\n"
        f"  const apikey = '{secret}'\n"
        "  registerIndicator(createTier2Indicator({ id: 'oi', async fetch() {\n"
        "    return fetch('/api/v1/history', { method: 'POST', body: JSON.stringify({ apikey }) })\n"
        "  } }))\n"
        "}\n"
    ).encode()


def _files(result):
    return [e.file for e in result.indicators], [e.file for e in result.openscript]


def _skip(name, kind):
    return {"file": name, "reason": "contains_credential", "credential": kind}


# --- Every credential, every kind of module --------------------------------------


def test_each_credential_the_review_named_is_skipped_with_its_kind(folders):
    """The four cases the second review pinned, side by side with a clean file."""
    indicators, openscript = folders
    files = {
        "oi_feed.js": _indicator_with(KEY),
        "orders.js": f"// session {BROKER_TOKEN}\nexport default () => {{}}\n".encode(),
        "notify.js": f"const bot = '{TELEGRAM}'\nexport default () => {{}}\n".encode(),
    }
    for name, data in files.items():
        (indicators / name).write_bytes(data)
    (indicators / "vwap.js").write_bytes(b"export default () => {}\n")
    alert = f"// alerts go to {ALERT_CHANNEL}\nstudy('x')\n".encode()
    (openscript / "alerting.oscript").write_bytes(alert)
    (openscript / "clean.oscript").write_bytes(b"study('clean')\n")

    result = modules.manifest("trader", credentials=CREDS)

    assert _files(result) == (["vwap.js"], ["clean.oscript"])
    assert result.skipped == (
        _skip("notify.js", "telegram"),
        _skip("oi_feed.js", "api_key"),
        _skip("orders.js", "broker_token"),
        _skip("alerting.oscript", "alert_channel"),
    )
    listed = json.dumps(result.as_json()["indicators"] + result.as_json()["openscript"])
    for name in (*files, "alerting.oscript"):
        assert name not in listed
    for data in (*files.values(), alert):
        assert _sha(data) not in json.dumps(result.as_json())
        assert modules.read_module("trader", _sha(data), credentials=CREDS) is None
        status, headers, body = modules.module_reply("trader", _sha(data), credentials=CREDS)
        assert status == 404 and headers["Content-Type"] == "application/json"
        assert json.loads(body)["status"] == "error"


@pytest.mark.parametrize(("kind", "value"), CREDS, ids=[kind for kind, _ in CREDS])
def test_every_kind_is_searched_for_in_indicators_and_scripts(folders, kind, value):
    indicators, openscript = folders
    (indicators / "leak.js").write_bytes(f"export default () => '{value}'\n".encode())
    (openscript / "leak.oscript").write_bytes(f"// {value}\nstudy('x')\n".encode())

    result = modules.manifest("trader", credentials=CREDS)

    assert _files(result) == ([], [])
    assert result.skipped == (_skip("leak.js", kind), _skip("leak.oscript", kind))


def test_the_credential_is_found_at_the_very_start_and_end_of_a_file(folders):
    indicators, _ = folders
    (indicators / "start.js").write_bytes(KEY.encode() + b"\n// rest")
    (indicators / "end.js").write_bytes(b"// head\n" + TELEGRAM.encode())
    (indicators / "only.js").write_bytes(ALERT_CHANNEL.encode())

    result = modules.manifest("trader", credentials=CREDS)

    assert result.indicators == ()
    assert result.skipped == (
        _skip("end.js", "telegram"),
        _skip("only.js", "alert_channel"),
        _skip("start.js", "api_key"),
    )


def test_the_kind_named_is_the_credential_found_first_in_the_file(folders):
    indicators, _ = folders
    (indicators / "a.js").write_bytes(f"// {TELEGRAM}\n// {KEY}\n".encode())
    (indicators / "b.js").write_bytes(f"// {KEY}\n// {TELEGRAM}\n".encode())

    result = modules.manifest("trader", credentials=CREDS)

    assert result.skipped == (_skip("a.js", "telegram"), _skip("b.js", "api_key"))


def test_the_order_the_pairs_come_in_changes_nothing(folders, searches):
    indicators, _ = folders
    (indicators / "two.js").write_bytes(f"// {TELEGRAM}\n// {KEY}\n".encode())
    (indicators / "fine.js").write_bytes(b"// fine\n")

    first = modules.manifest("trader", credentials=CREDS)
    again = modules.manifest("trader", credentials=tuple(reversed(CREDS)))

    assert again == first
    assert again.skipped == (_skip("two.js", "telegram"),)
    assert len(searches) == 2, "a reordered set is the same set, so it is not searched again"


def test_a_value_held_under_two_kinds_is_named_by_the_first_kind_of_the_design(folders):
    indicators, _ = folders
    (indicators / "leak.js").write_bytes(f"// {KEY}\n".encode())

    for pairs in (
        (("server_secret", KEY), ("api_key", KEY)),
        (("api_key", KEY), ("server_secret", KEY)),
    ):
        modules._CHECK_CACHE.clear()
        result = modules.manifest("trader", credentials=pairs)
        assert result.skipped == (_skip("leak.js", "api_key"),)


def test_a_file_holding_another_64_hex_string_is_listed(folders):
    indicators, _ = folders
    (indicators / "hashes.js").write_bytes(f"const known = '{OTHER_HEX}'\n".encode())
    (indicators / "half.js").write_bytes(f"const part = '{KEY[:32]}'\n".encode())
    (indicators / "bot.js").write_bytes(f"const bot = '{TELEGRAM[:-1]}'\n".encode())

    result = modules.manifest("trader", credentials=CREDS)

    assert _files(result) == (["bot.js", "half.js", "hashes.js"], [])
    assert result.skipped == ()


def test_lists_and_tuples_are_both_accepted(folders):
    indicators, _ = folders
    (indicators / "leak.js").write_bytes(_indicator_with(KEY))

    as_lists = [list(pair) for pair in CREDS]

    assert modules.manifest("trader", credentials=as_lists).skipped == (
        _skip("leak.js", "api_key"),
    )


# --- A changed set is checked again; an unchanged one is not ----------------------


def test_a_regenerated_key_is_checked_again(folders):
    indicators, _ = folders
    (indicators / "old_key.js").write_bytes(_indicator_with(KEY))
    (indicators / "new_key.js").write_bytes(_indicator_with(NEW_KEY))

    first = modules.manifest("trader", credentials=CREDS)
    assert _files(first) == (["new_key.js"], [])
    assert first.skipped == (_skip("old_key.js", "api_key"),)

    regenerated = (("api_key", NEW_KEY), *CREDS[1:])
    second = modules.manifest("trader", credentials=regenerated)

    assert _files(second) == (["old_key.js"], [])
    assert second.skipped == (_skip("new_key.js", "api_key"),)
    assert second.digest != first.digest


def test_a_new_broker_token_is_checked_again(folders):
    indicators, _ = folders
    later = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiJsYXRlciJ9.bmV4dC1kYXktdG9rZW4"
    (indicators / "orders.js").write_bytes(f"// {later}\n".encode())
    yesterday = modules.manifest("trader", credentials=CREDS)
    assert _files(yesterday) == (["orders.js"], [])

    today = modules.manifest(
        "trader", credentials=(*CREDS[:2], ("broker_token", later), *CREDS[3:])
    )

    assert today.skipped == (_skip("orders.js", "broker_token"),)


def test_an_unchanged_file_and_set_are_not_searched_twice(folders, searches):
    indicators, openscript = folders
    (indicators / "a.js").write_bytes(b"export default () => {}\n")
    (indicators / "leak.js").write_bytes(_indicator_with(KEY))
    (openscript / "s.oscript").write_bytes(f"// {ALERT_CHANNEL}\n".encode())
    (openscript / "t.oscript").write_bytes(b"study('t')\n")

    modules.manifest("trader", credentials=CREDS)
    assert len(searches) == 4

    again = modules.manifest("trader", credentials=CREDS)

    assert len(searches) == 4
    assert _files(again) == (["a.js"], ["t.oscript"])
    assert again.skipped == (_skip("leak.js", "api_key"), _skip("s.oscript", "alert_channel"))


def test_the_check_cache_is_keyed_by_file_hash_and_a_fingerprint_of_the_set(folders):
    indicators, _ = folders
    data = b"export default () => {}\n"
    (indicators / "a.js").write_bytes(data)

    modules.manifest("trader", credentials=CREDS)

    assert modules._CHECK_CACHE.keys() == [(_sha(data), _fingerprint(VALUES))]
    assert len(_fingerprint(VALUES)) == 16
    assert isinstance(modules._CHECK_CACHE, LockedTTLCache)
    assert modules._CHECK_CACHE.maxsize == 512
    assert modules._CHECK_CACHE.ttl == 24 * 60 * 60


def test_the_check_cache_holds_no_value_and_no_kind(folders):
    indicators, openscript = folders
    (indicators / "leak.js").write_bytes(_indicator_with(KEY))
    (openscript / "alerting.oscript").write_bytes(f"// {ALERT_CHANNEL}\n".encode())

    modules.manifest("trader", credentials=CREDS)

    shown = repr(modules._CHECK_CACHE.items())
    for value in VALUES:
        assert value not in shown
    for kind, _ in CREDS:
        assert kind not in shown


def test_an_empty_set_lists_everything_and_searches_nothing(folders, searches):
    indicators, openscript = folders
    (indicators / "leak.js").write_bytes(_indicator_with(KEY))
    (openscript / "s.oscript").write_bytes(b"study('s')\n")

    result = modules.manifest("trader", credentials=NONE)

    assert _files(result) == (["leak.js"], ["s.oscript"])
    assert result.skipped == ()
    assert searches == []
    assert modules._CHECK_CACHE.keys() == []


def test_a_file_edited_while_its_check_ran_is_left_out(folders, monkeypatch):
    """The cached hash said one thing and the bytes read for the check another."""
    indicators, _ = folders
    path = indicators / "racy.js"
    path.write_bytes(b"// before\n")
    modules.manifest("trader", credentials=NONE)  # caches the hash, checks nothing
    real_read = modules._read_bytes

    def edited_then_read(target):
        if target.name == "racy.js":
            return b"// after, edited\n"
        return real_read(target)

    monkeypatch.setattr(modules, "_read_bytes", edited_then_read)

    result = modules.manifest("trader", credentials=CREDS)

    # Listing it would name bytes nobody checked; it is not skipped either,
    # because nothing is known to be wrong with it. The next listing hashes it.
    assert result.indicators == ()
    assert result.skipped == ()
    assert modules._CHECK_CACHE.keys() == []


# --- A file name that holds a credential ------------------------------------------


def test_a_file_named_with_a_credential_is_left_out_without_its_name(folders, caplog):
    """Its name would carry the value into the manifest, so it is not even skipped by name."""
    indicators, openscript = folders
    (indicators / f"{KEY}.js").write_bytes(b"export default () => {}\n")
    (openscript / f"x{SERVER_SECRET[:60]}.oscript").write_bytes(b"study('x')\n")
    (indicators / "fine.js").write_bytes(b"// fine\n")
    caplog.set_level(logging.DEBUG)
    secret_part = (("server_secret", SERVER_SECRET[:60]),)

    result = modules.manifest("trader", credentials=CREDS + secret_part)

    assert _files(result) == (["fine.js"], [])
    assert result.skipped == ()
    text = json.dumps(result.as_json()) + repr(result) + caplog.text
    assert KEY not in text and SERVER_SECRET[:60] not in text
    assert "file name" in caplog.text


# --- What the caller must pass ----------------------------------------------------


@pytest.mark.parametrize(
    "credentials",
    [
        KEY,
        KEY.encode(),
        (KEY,),
        [("api_key", KEY, "extra")],
        [("api_key",)],
        [(KEY, "api_key")],
        [("apikey", KEY)],
        [("api_key", "")],
        [("api_key", 12345678)],
        [(None, KEY)],
        [("api_key", KEY.encode())],
        [("api_key", KEY[:20] + "\0" + KEY[20:])],
        {"api_key": KEY},
        None,
    ],
    ids=[
        "a-string",
        "bytes",
        "values-not-pairs",
        "three-items",
        "one-item",
        "swapped",
        "unknown-kind",
        "empty-value",
        "number-value",
        "no-kind",
        "bytes-value",
        "nul-in-value",
        "a-mapping",
        "none",
    ],
)
def test_credentials_that_are_not_kind_value_pairs_are_refused_without_a_value(
    folders, credentials, caplog
):
    """Refused rather than guessed at: a swapped pair would put a value in the manifest."""
    indicators, _ = folders
    (indicators / "leak.js").write_bytes(_indicator_with(KEY))
    caplog.set_level(logging.DEBUG)

    with pytest.raises(ValueError) as raised:
        modules.manifest("trader", credentials=credentials)

    for output in (str(raised.value), repr(raised.value), caplog.text):
        assert KEY not in output and KEY[:16] not in output and KEY[20:] not in output
    # Nothing chained to it either, whose message could hold the value.
    assert raised.value.__cause__ is None
    assert raised.value.__context__ is None or raised.value.__suppress_context__


def test_credentials_are_a_required_keyword(folders):
    with pytest.raises(TypeError):
        modules.manifest("trader")  # type: ignore[call-arg]
    with pytest.raises(TypeError):
        modules.manifest("trader", CREDS)  # type: ignore[misc]


@pytest.mark.parametrize("username", ["", None, 42])
def test_a_listing_needs_a_username(folders, username):
    indicators, _ = folders
    (indicators / "leak.js").write_bytes(_indicator_with(KEY))

    with pytest.raises(ValueError):
        modules.manifest(username, credentials=CREDS)


def test_the_kinds_are_the_designs():
    """The kinds of chart-sync.md "Credentials the server holds", in its order."""
    design = (REPO / "docs" / "prd" / "chart-sync.md").read_text(encoding="utf-8")
    section = design.split("### Credentials the server holds", 1)[1].split("\n### ", 1)[0]
    kinds = tuple(re.findall(r"^\| `([a-z_]+)` \|", section, flags=re.MULTILINE))

    assert modules.CREDENTIAL_KINDS == kinds
    assert len(kinds) == 6


def test_the_kinds_are_the_credential_readers_own():
    """Runs once the store track's reader is on the same branch (the deferred D1)."""
    reader = pytest.importorskip("utils.chart_sync.credentials")

    assert modules.CREDENTIAL_KINDS == tuple(reader.KINDS)


# --- No value anywhere, no reader to fall back on ---------------------------------


def test_no_value_reaches_a_log_line_an_exception_a_repr_or_the_output(
    folders, caplog, monkeypatch
):
    indicators, openscript = folders
    (indicators / "leak.js").write_bytes(_indicator_with(KEY))
    (indicators / "bot.js").write_bytes(f"// {TELEGRAM}\n".encode())
    (openscript / "leak.oscript").write_bytes(f"// {ALERT_CHANNEL}\n".encode())
    (indicators / "fine.js").write_bytes(b"// fine\n")
    (indicators / f"{KEY}.js").write_bytes(b"// named with the key\n")
    caplog.set_level(logging.DEBUG)

    result = modules.manifest("trader", credentials=CREDS)
    outputs = [json.dumps(result.as_json()), repr(result), str(result), result.digest]
    outputs.append(repr(modules._search_for(CREDS)))
    outputs.append(repr(modules._CHECK_CACHE) + repr(modules._HASH_CACHE))

    # The failure paths log too: an unreadable file, a reply that fails inside,
    # and credentials that are refused.
    modules._HASH_CACHE.clear()
    modules._CHECK_CACHE.clear()
    with monkeypatch.context() as patched:

        def unreadable(path, *args, **kwargs):
            raise PermissionError(13, "Permission denied", str(path))

        patched.setattr(modules, "open", unreadable, raising=False)
        modules.manifest("trader", credentials=CREDS)
        outputs.append(repr(modules.module_reply("trader", _sha(b"// fine\n"), credentials=CREDS)))

    with monkeypatch.context() as patched:

        def broken(*args, **kwargs):
            raise RuntimeError("the listing failed")

        patched.setattr(modules, "_build", broken)
        outputs.append(repr(modules.module_reply("trader", _sha(b"// fine\n"), credentials=CREDS)))

    with pytest.raises(ValueError) as raised:
        modules.manifest("trader", credentials=[(KEY, "api_key")])
    outputs.extend([str(raised.value), repr(raised.value)])
    outputs.append(repr(modules.module_reply("trader", _sha(b"// fine\n"), credentials=[(KEY,)])))
    outputs.append(caplog.text)

    for output in outputs:
        for value in VALUES:
            assert value not in output
            assert value[:16] not in output
    assert len(result.skipped) == 3


def test_the_module_imports_nothing_from_database_or_a_credential_reader():
    """So it cannot fall back to a reader that answers a failed read as "no key"."""
    tree = ast.parse(SERVICE.read_text(encoding="utf-8"), filename=str(SERVICE))
    imported = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            imported.append(node.module or "")
            imported.extend(f"{node.module}.{alias.name}" for alias in node.names)
    refused = ("database", "utils.chart_sync", "importlib")
    assert [
        name
        for name in imported
        if any(name == root or name.startswith(root + ".") for root in refused)
    ] == []
    source = SERVICE.read_text(encoding="utf-8")
    assert "__import__" not in source
    assert "auth_db" not in source


def test_the_guide_warns_beside_its_api_example():
    """The guide's /api/v1 example is where a trader learns to paste a key in."""
    docs = REPO / "docs"
    guide = (docs / "custom-indicators.md").read_text(encoding="utf-8").splitlines()
    example = next(n for n, line in enumerate(guide) if "fetch(`/api/v1/" in line)
    following = " ".join(line.removeprefix("> ") for line in guide[example : example + 15])
    assert (
        "Never write your API key, a broker token, a bot token or a webhook address "
        "into an indicator." in following
    )
    assert "(#on-a-phone-or-tv)" in following
    assert "## On a phone or TV" in guide

    openscript = (docs / "openscript.md").read_text(encoding="utf-8")
    assert "custom-indicators.md#on-a-phone-or-tv" in openscript


def test_the_guide_names_what_a_phone_does_with_indicators():
    """Every credential, settings named like one, the worker, and replaced built-ins."""
    guide = (REPO / "docs" / "custom-indicators.md").read_text(encoding="utf-8")
    section = " ".join(guide.split("## On a phone or TV", 1)[1].split("\n## ", 1)[0].split())

    for phrase in (
        "your API key",
        "broker",
        "bot token you saved for alerts",
        "webhook address",
        "`APP_KEY` and `API_KEY_PEPPER`",
        "with its default",
        "no network",
        "uses something this phone does not allow",
        "which this phone does not run",
    ):
        assert phrase in section, phrase
    # Written for traders: no status codes and no reason codes.
    for word in ("404", "503", "contains_credential", "too_many", "Worker(", "blob:"):
        assert word not in section, word
