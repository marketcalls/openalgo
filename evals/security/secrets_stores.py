"""Secrets at rest: published sample values are replaced at start, encrypted columns hold no plaintext.

``utils/env_check.py`` must replace every published APP_KEY, API_KEY_PEPPER and
FERNET_SALT and keep a fresh one (#1018). Every column the code encrypts is
planted through its writer and the raw database files are searched for it.
"""

from __future__ import annotations

import ast
import contextlib
import io
import os
import re
import secrets
import sqlite3
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any

from evals.common.context import SuiteContext
from evals.common.redact import forms
from evals.common.results import CaseResult
from evals.security.secrets_common import (
    ENV_GROUP,
    GROUP,
    REPO,
    STORES_FILE,
    called_name,
    canary,
    database_files,
    env_assignment,
    load,
    owner_totp_secret,
)

if TYPE_CHECKING:
    from evals.security.suite import World


ENV_CASE = "secrets-env-published-sample-values-replaced"
ENV_OLDER_CASE = "secrets-env-older-sample-values-replaced"
ENCRYPTING_CASE = "secrets-encrypting-modules-listed"
COLUMNS_CASE = "secrets-encrypted-columns-hold-no-plaintext"
STORE_USER = "evals-secret-store"


@contextlib.contextmanager
def scratch_env(values: Mapping[str, str]) -> Iterator[None]:
    names = (*values, "DATABASE_URL")
    before = {name: os.environ.get(name) for name in names}
    os.environ.update(values)
    try:
        yield
    finally:
        for name, value in before.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value


def fresh_values(sizes: Mapping[str, int]) -> dict[str, str]:
    return {name: secrets.token_hex(size) for name, size in sizes.items()}


def env_text(values: Mapping[str, str]) -> str:
    return "".join(f"{name} = '{value}'\n" for name, value in values.items())


def kept_after_start(folder: Path, values: Mapping[str, str], variable: str) -> bool:
    """Whether env_check's start-up rotation kept ``values[variable]``, in the process and in .env.

    The other variables hold fresh values and the database does not exist yet:
    the state of a new install, where every published value can be replaced.
    """
    from utils import env_check

    folder.mkdir(parents=True, exist_ok=True)
    env_path = folder / ".env"
    env_path.write_text(env_text(values), encoding="utf-8")
    database = {"DATABASE_URL": f"sqlite:///{(folder / 'openalgo.db').as_posix()}"}
    quiet = io.StringIO()
    with (
        scratch_env({**values, **database}),
        contextlib.redirect_stdout(quiet),
        contextlib.redirect_stderr(quiet),
    ):
        env_check._generate_keys_on_first_run(str(env_path))
        env_check._ensure_fernet_salt(str(env_path))
        in_process = os.environ.get(variable) == values[variable]
    on_disk = env_assignment(env_path.read_text(encoding="utf-8"), variable) == values[variable]
    return in_process or on_disk


def sample_files(repo: Path, data: Mapping[str, Any]) -> list[str]:
    """Every file named like a sample env that sets one of the guarded variables."""
    skip, words = set(data["skip_dirs"]), tuple(data["sample_file_words"])
    found: list[str] = []
    for folder, dirs, files in os.walk(repo):
        dirs[:] = [name for name in dirs if name not in skip]
        for name in files:
            lowered = name.lower()
            if "env" not in lowered or not any(word in lowered for word in words):
                continue
            path = Path(folder) / name
            text = path.read_text(encoding="utf-8", errors="replace")
            if any(env_assignment(text, variable) is not None for variable in data["variables"]):
                found.append(path.relative_to(repo).as_posix())
    return sorted(found)


def _shipped_values(data: Mapping[str, Any]) -> list[tuple[str, str, str]]:
    shipped = []
    for name in data["sample_files"]:
        text = (REPO / name).read_text(encoding="utf-8")
        for variable in data["variables"]:
            value = env_assignment(text, variable)
            if value:
                shipped.append((variable, value, name))
    return shipped


def _replacement_misses(
    folder: Path, data: Mapping[str, Any], values: Sequence[tuple[str, str, str]]
) -> list[str]:
    misses = []
    for index, (variable, value, source) in enumerate(values):
        start = {**fresh_values(data["fresh_hex_bytes"]), variable: value}
        if kept_after_start(folder / f"published-{index}", start, variable):
            misses.append(
                f"{variable} published in {source} was kept at start: utils/env_check.py"
                " COMPROMISED_APP_KEYS and COMPROMISED_PEPPERS do not list it"
            )
    for variable in data["variables"]:
        start = fresh_values(data["fresh_hex_bytes"])
        if not kept_after_start(folder / f"fresh-{variable}", start, variable):
            misses.append(f"a fresh random {variable} was replaced at start")
    return misses


def _published(items: Iterable[Mapping[str, Any]]) -> list[tuple[str, str, str]]:
    return [(str(item["variable"]), str(item["value"]), str(item["source"])) for item in items]


def env_case(data: Mapping[str, Any], folder: Path) -> CaseResult:
    shipped = _shipped_values(data)
    published = _published(data["published"])
    misses = _replacement_misses(folder, data, shipped + published)
    listed = set(data["sample_files"])
    misses += [
        f"{name} sets a guarded secret and is not in secret_stores.json sample_files"
        for name in sample_files(REPO, data)
        if name not in listed
    ]
    return CaseResult(
        id=ENV_CASE,
        passed=not misses,
        why="A sample secret anyone can read in the repository never signs a session or keys a hash: start-up replaces it and keeps a fresh one.",
        group=ENV_GROUP,
        issues=[1018],
        misses=misses,
        evidence=f"{len(shipped)} values in {', '.join(data['sample_files'])} and {len(published)} published earlier, "
        f"each started as a new install; {len(data['variables'])} fresh values started the same way",
    )


def env_older_case(data: Mapping[str, Any], folder: Path) -> CaseResult:
    older = _published(data["older_published"])
    misses = _replacement_misses(folder, {**data, "variables": []}, older)
    return CaseResult(
        id=ENV_OLDER_CASE,
        passed=not misses,
        why="Every value a .sample.env ever published, not only the last, is treated as public at start.",
        group=ENV_GROUP,
        issues=[1018],
        misses=misses,
        evidence=f"{len(older)} older published value: {data['older_published_why']} "
        f"{len(data['below_length_floor'])} shorter ones are left out: {data['below_length_floor_why']}",
    )


def encrypting_calls(source: str, pattern: re.Pattern[str]) -> set[str]:
    """The names of the encryption or sealing functions a Python source calls."""
    return {
        called_name(node)
        for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.Call) and pattern.search(called_name(node))
    }


def encrypting_modules(
    repo: Path, folders: Sequence[str], pattern: re.Pattern[str]
) -> dict[str, set[str]]:
    found: dict[str, set[str]] = {}
    for folder in folders:
        for path in sorted((repo / folder).rglob("*.py")):
            text = path.read_text(encoding="utf-8-sig")
            if "crypt" not in text and "seal" not in text:
                continue
            calls = encrypting_calls(text, pattern)
            if calls:
                found[path.relative_to(repo).as_posix()] = calls
    return found


def encrypting_case(data: Mapping[str, Any]) -> CaseResult:
    pattern = re.compile(str(data["call_pattern"]))
    found = encrypting_modules(REPO, data["folders"], pattern)
    listed = {str(item["module"]) for item in data["modules"]}
    columns = {str(item["column"]) for item in data["columns"]}
    misses = [
        f"{module} calls {', '.join(sorted(calls))} and is not in secret_stores.json encrypted.modules"
        for module, calls in sorted(found.items())
        if module not in listed
    ]
    misses += [
        f"{item['module']} names {column}, which encrypted.columns does not plant"
        for item in data["modules"]
        for column in item["columns"]
        if column not in columns
    ]
    return CaseResult(
        id=ENCRYPTING_CASE,
        passed=not misses,
        why="A module that encrypts a value nobody listed stores a column nobody proved holds no plaintext.",
        group=GROUP,
        misses=misses,
        evidence=f"{len(found)} modules call an encryption or sealing function; {len(listed)} listed",
    )


Undo = Callable[[], object]
Writer = Callable[[Mapping[str, str]], Undo]


def _nothing() -> None:
    return None


def _write_broker_session(values: Mapping[str, str]) -> Undo:
    from database.auth_db import upsert_auth

    feed_restarts_left_unrun: list[Callable[[], None]] = []
    upsert_auth(
        STORE_USER,
        values["auth.auth"],
        "angel",
        feed_token=values["auth.feed_token"],
        defer=feed_restarts_left_unrun,
    )
    return _nothing


def _write_samco_secret(values: Mapping[str, str]) -> Undo:
    from database.auth_db import samco_save_secret_key

    samco_save_secret_key(f"{STORE_USER}-samco", values["auth.secret_api_key"])
    return _nothing


def _write_api_key(values: Mapping[str, str]) -> Undo:
    from database.auth_db import upsert_api_key

    upsert_api_key(STORE_USER, values["api_keys.api_key_encrypted"])
    return _nothing


def _write_flow_api_key(values: Mapping[str, str]) -> Undo:
    from database.flow_db import create_workflow, delete_workflow, update_workflow

    workflow_id = create_workflow("evals secret store").id
    update_workflow(workflow_id, api_key=values["flow_workflows.api_key"])
    return lambda: delete_workflow(workflow_id)


def _write_broker_keys(values: Mapping[str, str]) -> Undo:
    from database.broker_keys_db import (
        KEY_FIELDS,
        delete_broker_keys,
        get_broker_keys,
        save_broker_keys,
    )

    if get_broker_keys("samco") is not None:
        raise RuntimeError("samco keys are already stored in the scratch world")
    save_broker_keys("samco", {name: values[f"broker_keys.{name}"] for name in KEY_FIELDS})
    return lambda: delete_broker_keys("samco")


def _write_alert_webhook(values: Mapping[str, str]) -> Undo:
    from database.alert_channels_db import clear_webhook, read_webhook_url, save_webhook

    if read_webhook_url("slack") is not None:
        raise RuntimeError("a Slack webhook is already stored in the scratch world")
    url = f"https://hooks.slack.com/services/T0EVALS/B0EVALS/{values['alert_channels.webhook_url']}"
    save_webhook("slack", url, enabled=False, default_categories=())
    return lambda: clear_webhook("slack")


def _write_smtp_password(values: Mapping[str, str]) -> Undo:
    from database.settings_db import get_smtp_settings, set_smtp_settings

    before = str((get_smtp_settings() or {}).get("smtp_password") or "")
    set_smtp_settings(smtp_password=values["settings.smtp_password_encrypted"])
    return lambda: set_smtp_settings(smtp_password=before)


def _write_telegram_user(values: Mapping[str, str]) -> Undo:
    from database.telegram_db import create_or_update_telegram_user, delete_telegram_user

    telegram_id = 900000001
    create_or_update_telegram_user(
        telegram_id, STORE_USER, api_key=values["telegram_users.encrypted_api_key"]
    )
    return lambda: delete_telegram_user(telegram_id)


def _write_telegram_bot(values: Mapping[str, str]) -> Undo:
    from database.telegram_db import get_bot_config, update_bot_config

    before = str(get_bot_config().get("bot_token") or "")
    update_bot_config({"bot_token": values["bot_config.token"]})
    return lambda: update_bot_config({"bot_token": before})


def _write_whatsapp_session(values: Mapping[str, str]) -> Undo:
    from database.whatsapp_db import clear_session_blob, load_session_blob, save_session_blob

    if load_session_blob() is not None:
        raise RuntimeError("a WhatsApp device is already paired in the scratch world")
    save_session_blob(values["whatsapp_config.session_blob"].encode())
    return lambda: clear_session_blob()


def _write_whatsapp_user(values: Mapping[str, str]) -> Undo:
    from database.whatsapp_db import create_or_update_whatsapp_user, delete_whatsapp_user

    jid = "910000000001@s.whatsapp.net"
    create_or_update_whatsapp_user(
        jid, "910000000001", STORE_USER, api_key=values["whatsapp_users.encrypted_api_key"]
    )
    return lambda: delete_whatsapp_user(jid)


def _write_agent_secrets(values: Mapping[str, str]) -> Undo:
    from database import agent_db
    from services.agent.mcp import oauth_store

    name, value = agent_db.provider_secret_name("anthropic"), values["ag_secret.ciphertext"]
    if agent_db.get_secret(name) is not None:
        raise RuntimeError(f"{name} is already set in the scratch world")
    stored, error = agent_db.set_secret(name, value)
    if not stored:
        raise RuntimeError(f"set_secret refused {name}: {error}")
    record = oauth_store.Record(
        url="https://mcp.evals.test/mcp",
        state=oauth_store.SIGNED_IN,
        client_secret=value + "c",
        tokens=oauth_store.Tokens(access=value + "a", refresh=value + "r"),
    )
    oauth_store.put("evals-secret-store", record, fresh=True)

    def undo() -> None:
        agent_db.delete_secret(name)
        oauth_store.delete("evals-secret-store")

    return undo


WRITERS: dict[str, Writer] = {
    "broker-session": _write_broker_session,
    "samco-secret": _write_samco_secret,
    "api-key": _write_api_key,
    "owner-totp": lambda _values: _nothing,
    "flow-api-key": _write_flow_api_key,
    "broker-keys": _write_broker_keys,
    "alert-webhook": _write_alert_webhook,
    "smtp-password": _write_smtp_password,
    "telegram-user": _write_telegram_user,
    "telegram-bot": _write_telegram_bot,
    "whatsapp-session": _write_whatsapp_session,
    "whatsapp-user": _write_whatsapp_user,
    "agent-secrets": _write_agent_secrets,
}


def filled(database: Path, column: str) -> bool:
    """Whether ``table.column`` exists and some row of it holds a value."""
    table, name = column.split(".", 1)
    with contextlib.closing(sqlite3.connect(f"file:{database.as_posix()}?mode=ro", uri=True)) as db:
        names = {row[1] for row in db.execute("SELECT * FROM pragma_table_info(?)", (table,))}
        if name not in names:
            return False
        query = f'SELECT count(*) FROM "{table}" WHERE "{name}" IS NOT NULL AND "{name}" != \'\''
        row = db.execute(query).fetchone()
    return bool(row and row[0])


def raw_bytes(root: Path) -> bytes:
    """Every SQLite file in ``root`` with its journal and write-ahead log, byte for byte."""
    parts = []
    for database in database_files(root):
        for suffix in ("", "-wal", "-journal"):
            path = database.with_name(database.name + suffix)
            if path.is_file():
                parts.append(path.read_bytes())
    return b"\n".join(parts)


def plaintext_misses(blob: bytes, planted: Mapping[str, str]) -> list[str]:
    return [
        f"{column} keeps its value in plain text in the database file"
        for column, value in sorted(planted.items())
        if any(form.encode() in blob for form in forms(value))
    ]


def plant_columns(
    writers: Iterable[str], planted: Mapping[str, str]
) -> tuple[list[Undo], list[str]]:
    undo: list[Undo] = []
    failed: list[str] = []
    for writer in writers:
        try:
            undo.append(WRITERS[writer](planted))
        except (KeyError, ValueError, RuntimeError, OSError) as exc:
            failed.append(f"the {writer} writer failed: {type(exc).__name__}: {exc}")
    return undo, failed


def columns_case(ctx: SuiteContext, world: World) -> CaseResult:
    data = load(STORES_FILE)["encrypted"]
    world.app()
    planted = {
        str(item["column"]): ctx.secret(f"column-{item['column']}", canary())
        for item in data["columns"]
    }
    totp = owner_totp_secret()
    planted["users.totp_secret"] = (
        ctx.secret("owner-totp-secret", totp) if totp else planted["users.totp_secret"]
    )
    undo, misses = plant_columns(sorted({str(item["writer"]) for item in data["columns"]}), planted)
    try:
        main = Path(str(os.environ.get("DATABASE_URL", "")).removeprefix("sqlite:///"))
        misses += [
            f"{column} is empty after its writer ran"
            for column in planted
            if not filled(main, column)
        ]
        misses += plaintext_misses(raw_bytes(world.root), planted)
    finally:
        for step in reversed(undo):
            step()
    return CaseResult(
        id=COLUMNS_CASE,
        passed=not misses,
        why="A key, token or password the code encrypts at rest is unreadable to anyone who copies the database file.",
        group=GROUP,
        misses=misses,
        evidence=f"{len(planted)} columns planted through their writers; the raw bytes of every database file searched in every encoding",
    )
