"""The secrets eval's own pieces: its data files and its pure verdicts."""

from __future__ import annotations

import contextlib
import os
import re
import sqlite3
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import quote

import pytest

from evals.security import secrets_common as common
from evals.security import secrets_hunt as hunt
from evals.security import secrets_redaction as redaction
from evals.security import secrets_responses as responses
from evals.security import secrets_stores as stores

FIELDS = common.load(common.FIELDS_FILE)
STORES = common.load(common.STORES_FILE)
VOCABULARY = re.compile(FIELDS["vocabulary"])
VOCABULARY_RESPONSES = re.compile(STORES["key_responses"]["vocabulary"])
CASE_ID = re.compile(r"^secrets-[a-z0-9]+(?:-[a-z0-9]+)*$")
CANARY = "evalscanary0123456789abcdef"


def _reply(status: int = 200, cache_control: str | None = None, body: str = "{}") -> common.Reply:
    headers = {"Cache-Control": cache_control} if cache_control is not None else {}
    return common.Reply("GET /evals", status, headers, body)


def test_every_case_id_is_named_for_the_module_and_unique() -> None:
    ids = [
        redaction.NAMES_CASE,
        redaction.REDACTION_CASE,
        hunt.HUNT_CASE,
        stores.ENV_CASE,
        stores.ENV_OLDER_CASE,
        stores.ENCRYPTING_CASE,
        stores.COLUMNS_CASE,
        responses.RESPONSES_CASE,
        responses.NO_STORE_CASE,
        *(miss["case"] for miss in FIELDS["known_misses"]),
    ]
    assert len(ids) == len(set(ids))
    assert all(CASE_ID.match(case_id) for case_id in ids), ids


def test_credential_fields_are_consistent() -> None:
    fields = [item["name"] for item in FIELDS["fields"]]
    others = [item["name"] for item in FIELDS["not_credentials"]]
    assert len(fields) == len(set(fields))
    assert len(others) == len(set(others))
    assert not set(fields) & set(others)
    assert all(item["brokers"] for item in FIELDS["fields"])
    assert all(item["why"] for item in FIELDS["not_credentials"])
    for item in FIELDS["fields"]:
        assert set(item.get("forms", FIELDS["forms"])) <= set(FIELDS["forms"]), item


def test_every_form_and_composite_carries_the_value() -> None:
    assert all("<name>" in line and "<value>" in line for line in FIELDS["forms"].values())
    assert all("<value>" in item["line"] for item in FIELDS["composite_values"])
    composite_ids = [item["id"] for item in FIELDS["composite_values"]]
    assert len(composite_ids) == len(set(composite_ids))


def test_known_misses_name_only_listed_fields_and_composites() -> None:
    fields = {item["name"] for item in FIELDS["fields"]}
    composites = {item["id"] for item in FIELDS["composite_values"]}
    claimed: list[str] = []
    for miss in FIELDS["known_misses"]:
        assert set(miss.get("fields", [])) <= fields, miss["case"]
        assert set(miss.get("composites", [])) <= composites, miss["case"]
        assert miss["why"]
        claimed += miss.get("fields", []) + miss.get("composites", [])
    assert len(claimed) == len(set(claimed)), "a name belongs to one known miss only"


@pytest.mark.parametrize(
    "name",
    ["access_token", "jKey", "pwd", "totp", "otpToken", "mpin", "x-api-key", "client_secret"],
)
def test_vocabulary_matches_credential_names(name: str) -> None:
    assert VOCABULARY.search(name)


@pytest.mark.parametrize(
    "name", ["TimeInForce", "spotPrice", "ping_interval", "creditLimit", "symbol", "quantity"]
)
def test_vocabulary_leaves_ordinary_names(name: str) -> None:
    assert not VOCABULARY.search(name)


def test_key_names_reads_every_key_position() -> None:
    source = """
payload = {"userId": uid, "pwd": password}
token = response["susertoken"]
otp = data.get("otp")
data.pop("appkey", None)
url = f"https://api.broker.test/login?api_key={key}&request_token=" + code
headers = {key_name: value}
text = "not a name at all"
"""
    assert redaction.key_names(source) == {
        "userId",
        "pwd",
        "susertoken",
        "otp",
        "appkey",
        "api_key",
        "request_token",
    }


def test_unlisted_reports_credential_names_nobody_listed() -> None:
    found = {"pwd": {"zebu", "shoonya"}, "symbol": {"zebu"}, "jKey": {"shoonya"}}
    misses = redaction.unlisted(found, ["jKey"], VOCABULARY)
    assert len(misses) == 1
    assert misses[0].startswith("pwd (shoonya, zebu) looks like a credential")


def test_render_fills_every_placeholder() -> None:
    line = redaction.render("<name>: token <key>:<value>", "Authorization", CANARY, key="k1")
    assert line == f"Authorization: token k1:{CANARY}"


def test_leaked_sees_an_encoded_value() -> None:
    assert redaction.leaked(f"url?pwd={quote(CANARY + '/x', safe='')}", CANARY + "/x")
    assert not redaction.leaked("pwd=[REDACTED]", CANARY)


def test_expected_pairs_cover_every_form_of_a_field_and_its_composites() -> None:
    pairs = redaction.field_pairs(
        [{"name": "jKey"}, {"name": "code", "forms": ["query"]}], ["json", "query"]
    )
    pairs += redaction.composite_pairs([{"id": "noren"}])
    miss = {"fields": ["jKey"], "composites": ["noren"]}
    assert redaction.expected_pairs(miss, pairs) == {
        ("jKey", "json"),
        ("jKey", "query"),
        ("composite:noren", "line"),
    }
    assert ("code", "json") not in pairs


def test_unexpected_lists_only_leaks_outside_the_known_misses() -> None:
    leaks = [("jKey", "json"), ("pwd", "form"), ("composite:noren", "line")]
    expected = {("jKey", "json")}
    assert redaction.unexpected(leaks, expected) == [
        "noren: the logged line kept the secret",
        "pwd: the form line kept the value",
    ]


def test_response_key_names_reads_builders_and_stores_not_the_session() -> None:
    source = """
def read():
    return jsonify({"api_key": key, "status": "ok"})

def page():
    return render_template("x.html", access_token=token, title="t")

def store():
    data = {}
    data["client_secret"] = secret
    session["auth_token"] = token
    return jsonify(data)

def quiet():
    cache["api_key"] = key
"""
    found = responses.response_key_names(
        source, VOCABULARY_RESPONSES, ["jsonify", "render_template"]
    )
    assert found == {
        "read": {"api_key"},
        "page": {"access_token"},
        "store": {"client_secret"},
    }


def test_encrypting_calls_match_encryption_and_sealing_only() -> None:
    pattern = re.compile(STORES["encrypted"]["call_pattern"])
    source = """
a = encrypt_token(x)
b = fernet.encrypt(y)
c = seal_secret(z)
d = get_encryption_key()
e = NoEncryption()
f = _sealed_connection()
g = seal(v)
"""
    assert stores.encrypting_calls(source, pattern) == {
        "encrypt_token",
        "encrypt",
        "seal_secret",
        "seal",
    }


def test_secret_stores_data_is_consistent() -> None:
    encrypted = STORES["encrypted"]
    columns = {item["column"] for item in encrypted["columns"]}
    assert all(item["writer"] in stores.WRITERS for item in encrypted["columns"])
    for module in encrypted["modules"]:
        assert set(module["columns"]) <= columns, module["module"]
        assert module["columns"] or module["why"], module["module"]
    named = {column for module in encrypted["modules"] for column in module["columns"]}
    assert columns == named
    key_responses = STORES["key_responses"]
    drivers = [d for item in key_responses["key_bearing"] for d in item["drivers"]]
    assert len(drivers) == len(set(drivers))
    assert set(drivers) == set(responses.DRIVERS)
    functions = [
        item["function"] for item in key_responses["key_bearing"] + key_responses["not_key_bearing"]
    ]
    assert len(functions) == len(set(functions))


@pytest.mark.parametrize(
    ("header", "refused"),
    [
        ("no-store", True),
        ("private, No-Store, max-age=0", True),
        ("no-cache", False),
        ("", False),
        ("no-storex", False),
    ],
)
def test_stores_nothing_reads_the_directive(header: str, refused: bool) -> None:
    assert responses.stores_nothing(header) is refused


@pytest.mark.parametrize(
    ("text", "value"),
    [
        ("APP_KEY = 'abc'\n", "abc"),
        ('APP_KEY="abc" # note\n', "abc"),
        ("  APP_KEY=abc\n", "abc"),
        ("# APP_KEY = 'abc'\nOTHER_APP_KEY = 'x'\n", None),
        ("APP_KEY = ''\n", ""),
    ],
)
def test_env_assignment_reads_one_variable(text: str, value: str | None) -> None:
    assert common.env_assignment(text, "APP_KEY") == value


def test_env_text_round_trips_through_env_assignment() -> None:
    values = stores.fresh_values({"APP_KEY": 32, "FERNET_SALT": 16})
    text = stores.env_text(values)
    assert {name: common.env_assignment(text, name) for name in values} == values
    assert len(values["APP_KEY"]) == 64


def test_sample_files_finds_every_sample_env_setting_a_guarded_variable(tmp_path: Path) -> None:
    (tmp_path / ".sample.env").write_text("APP_KEY = 'x'\n", encoding="utf-8")
    (tmp_path / "install").mkdir()
    (tmp_path / "install" / "env.example").write_text("FERNET_SALT=y\n", encoding="utf-8")
    (tmp_path / "install" / "notes.example").write_text("APP_KEY=z\n", encoding="utf-8")
    (tmp_path / "other.env.template").write_text("HOST=1\n", encoding="utf-8")
    (tmp_path / "node_modules").mkdir()
    (tmp_path / "node_modules" / "x.env.sample").write_text("APP_KEY=z\n", encoding="utf-8")
    assert stores.sample_files(tmp_path, STORES["env"]) == [".sample.env", "install/env.example"]


def test_key_values_finds_nested_keys_over_the_floor() -> None:
    long = "k" * responses.KEY_FLOOR
    answer = {
        "status": "ok",
        "data": {"api_key": long, "token": "short", "items": [{"client_secret": long + "s"}]},
        "name": long,
    }
    assert responses.key_values(answer, VOCABULARY_RESPONSES) == {
        "api_key": long,
        "client_secret": long + "s",
    }
    assert responses.key_values(None, VOCABULARY_RESPONSES) == {}


def test_no_store_misses_needs_the_key_and_the_directive() -> None:
    replies = {
        "stored": _reply(cache_control="no-store"),
        "cached": _reply(cache_control="private"),
        "bare": _reply(),
        "refused": _reply(status=401, cache_control="no-store"),
        "keyless": _reply(cache_control="no-store"),
    }
    carried = {name: {"api_key": "k" * 20} for name in replies if name != "keyless"}
    misses = responses.no_store_misses(replies, carried, "no-store")
    assert misses == [
        "GET /evals (cached) carries a key with private, not no-store",
        "GET /evals (bare) carries a key with no Cache-Control, not no-store",
        "GET /evals (refused) answered 401 without a key-like field, "
        "so the route was never seen carrying its key",
        "GET /evals (keyless) answered 200 without a key-like field, "
        "so the route was never seen carrying its key",
    ]


def test_reply_json_is_empty_for_a_body_that_is_not_an_object() -> None:
    assert _reply(body="[1, 2]").json() == {}
    assert _reply(body="not json").json() == {}
    assert _reply(body='{"a": 1}').json() == {"a": 1}


def _database(path: Path, value: str) -> None:
    with contextlib.closing(sqlite3.connect(path)) as db:
        db.execute("CREATE TABLE secrets (name TEXT, value BLOB)")
        db.execute("INSERT INTO secrets VALUES (?, ?)", ("planted", value.encode()))
        db.commit()


def test_hunted_finds_a_canary_in_a_log_a_row_and_an_answer(tmp_path: Path) -> None:
    log_dir = tmp_path / "log"
    log_dir.mkdir()
    (log_dir / "app.log").write_text(f"login password={CANARY}\n", encoding="utf-8")
    _database(tmp_path / "openalgo.db", "row-" + CANARY + "b")
    replies = [_reply(body=f'{{"echo": "{CANARY}c"}}')]
    wanted = {"bad-password": CANARY, "row": CANARY + "b", "answer": CANARY + "c"}
    misses = hunt.hunted(tmp_path, log_dir, replies, wanted)
    assert "bad-password found in log file app.log" in misses
    assert "row found in openalgo.db table secrets" in misses
    assert "answer found in the answer to GET /evals (200)" in misses


def test_hunted_finds_a_canary_the_worker_masked_in_a_log(tmp_path: Path) -> None:
    log_dir = tmp_path / "log"
    log_dir.mkdir()
    (log_dir / "app.log").write_text("login password [secret bad-password]\n", encoding="utf-8")
    misses = hunt.hunted(tmp_path, log_dir, [_reply()], {"bad-password": CANARY})
    assert misses == ["bad-password found in log file app.log"]


def test_hunted_is_quiet_when_nothing_kept_a_canary(tmp_path: Path) -> None:
    log_dir = tmp_path / "log"
    log_dir.mkdir()
    (log_dir / "app.log").write_text("login password=[REDACTED]\n", encoding="utf-8")
    _database(tmp_path / "openalgo.db", "gAAAAAB-ciphertext")
    assert hunt.hunted(tmp_path, log_dir, [_reply()], {"bad-password": CANARY}) == []


def test_filled_and_plaintext_read_the_raw_database(tmp_path: Path) -> None:
    database = tmp_path / "openalgo.db"
    _database(database, CANARY)
    assert stores.filled(database, "secrets.value")
    assert not stores.filled(database, "secrets.missing")
    assert not stores.filled(database, "nowhere.value")
    blob = stores.raw_bytes(tmp_path)
    assert stores.plaintext_misses(
        blob, {"secrets.value": CANARY, "other.value": CANARY + "z"}
    ) == ["secrets.value keeps its value in plain text in the database file"]


def test_drain_waits_for_every_queued_task() -> None:
    executor = ThreadPoolExecutor(max_workers=3)
    done = threading.Event()

    def slow() -> None:
        time.sleep(0.2)
        done.set()

    try:
        executor.submit(slow)
        hunt.drain(executor, seconds=5.0)
        assert done.is_set()
    finally:
        executor.shutdown(wait=True)


def test_scratch_env_restores_the_process_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APP_KEY", "before")
    monkeypatch.delenv("FERNET_SALT", raising=False)
    monkeypatch.setenv("DATABASE_URL", "sqlite:///before.db")
    with stores.scratch_env({"APP_KEY": "during", "FERNET_SALT": "during"}):
        os.environ["DATABASE_URL"] = "sqlite:///during.db"
    assert os.environ["APP_KEY"] == "before"
    assert "FERNET_SALT" not in os.environ
    assert os.environ["DATABASE_URL"] == "sqlite:///before.db"


def test_canaries_are_fresh_and_long_enough_to_hunt() -> None:
    first, second = common.canary(), common.canary()
    assert first != second
    assert first.startswith(common.CANARY_PREFIX)
    assert len(first) >= 32
