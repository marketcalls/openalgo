#!/usr/bin/env python3
"""
Migration: Sign in with ChatGPT (removes the retired ChatGPT device sign-in)

OpenAlgo now signs in to a ChatGPT plan through OpenAI's documented Sign in
with ChatGPT flow and keeps it in the ``ag_secret`` row ``oauth:chatgpt_plan``.
The sign-in it replaces left two things behind, and this removes both:

1. The ``ag_secret`` row ``oauth:chatgpt``.
2. The folder ``db/chatgpt_oauth/`` and the token file in it.

Nothing is converted: the old tokens were issued to another program's client
and cannot be carried over. When either was removed, the setting
``chatgpt_reconnect_required`` is set to ``true`` so the agent settings page
asks the trader to sign in with ChatGPT again; a new sign-in clears it.

Safe to run any number of times and in any order with the other agent
migrations: with nothing left to remove it changes nothing. Missing agent
tables are left for migrate_agent.py to create.

Usage:
    cd upgrade
    uv run migrate_chatgpt_plan_sign_in.py           # Apply migration
    uv run migrate_chatgpt_plan_sign_in.py --status  # Check status without changing anything
"""

import argparse
import os
import shutil
import stat
import sys
from collections.abc import Callable
from typing import NamedTuple

UPGRADE_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, UPGRADE_DIR)

import migrate_agent
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.pool import NullPool

LEGACY_SECRET = "oauth:chatgpt"
RECONNECT_SETTING = "chatgpt_reconnect_required"
LEGACY_TOKEN_DIR = os.path.join(migrate_agent.PROJECT_ROOT, "db", "chatgpt_oauth")
LEGACY_ENV_VARIABLE = "CHATGPT_TOKEN_DIR"


class _Removal(NamedTuple):
    removed: bool
    ok: bool


_NOTHING_REMOVED = _Removal(removed=False, ok=True)


def _tables(engine: Engine) -> set[str]:
    return set(inspect(engine).get_table_names())


def legacy_secret_present(engine: Engine) -> bool:
    """Whether the retired sign-in's ``ag_secret`` row is still there."""
    if "ag_secret" not in _tables(engine):
        return False
    with engine.connect() as connection:
        row = connection.execute(
            text("SELECT 1 FROM ag_secret WHERE name = :name"), {"name": LEGACY_SECRET}
        ).first()
    return row is not None


def legacy_folder_present(folder: str) -> bool:
    """Whether the retired sign-in's token folder (or a link by its name) is there."""
    return os.path.lexists(folder)


def _make_writable_and_retry(
    function: Callable[[str], object], path: str, _error: BaseException
) -> None:
    os.chmod(path, stat.S_IWRITE | stat.S_IREAD)
    function(path)


def remove_legacy_folder(folder: str) -> bool:
    """Delete the token folder. A link is removed without touching its target.

    Returns:
        True when something was removed.
    """
    if not os.path.lexists(folder):
        return False
    if os.path.islink(folder) or os.path.isjunction(folder):
        try:
            os.unlink(folder)
        except OSError:
            os.rmdir(folder)
    elif os.path.isdir(folder):
        shutil.rmtree(folder, onexc=_make_writable_and_retry)
    else:
        os.remove(folder)
    return True


def _environment_note() -> None:
    if os.environ.get(LEGACY_ENV_VARIABLE):
        print(
            f"  Note: {LEGACY_ENV_VARIABLE} is set. OpenAlgo no longer uses it: remove it from"
            " .env and delete the folder it names."
        )


def status(engine: Engine, db_url: str, folder: str = LEGACY_TOKEN_DIR) -> bool:
    """Report what would change, without changing anything.

    Returns:
        True when nothing is left to remove, False when work is pending.
    """
    print("\nRetired ChatGPT sign-in status")
    print("-" * 46)

    path = migrate_agent.sqlite_file(db_url)
    if path is not None and not os.path.exists(path):
        secret = False
        print("  Database file does not exist yet. Not created: --status changes nothing.")
    else:
        try:
            secret = legacy_secret_present(engine)
        except SQLAlchemyError as exc:
            print(f"  Could not read the agent tables: {type(exc).__name__}")
            print("  Nothing was changed. Fix the installation and run --status again.")
            return False
    folder_there = legacy_folder_present(folder)

    print(f"  {'ag_secret ' + LEGACY_SECRET:<34} {'PRESENT' if secret else 'absent'}")
    print(f"  {'db/chatgpt_oauth/':<34} {'PRESENT' if folder_there else 'absent'}")
    print("-" * 46)
    _environment_note()
    if not secret and not folder_there:
        print("Up to date. Nothing to do.")
        return True
    print("Migration needed. Would remove the retired ChatGPT sign-in and ask for a new one.")
    return False


def _agent_tables(engine: Engine, database_exists: bool) -> set[str] | None:
    """The tables there are, or None when they could not be read."""
    if not database_exists:
        return set()
    try:
        return _tables(engine)
    except SQLAlchemyError as exc:
        print(f"  [FAIL] Could not read the agent tables: {type(exc).__name__}")
        return None


def _remove_legacy_secret(engine: Engine) -> _Removal:
    try:
        with engine.begin() as connection:
            result = connection.execute(
                text("DELETE FROM ag_secret WHERE name = :name"), {"name": LEGACY_SECRET}
            )
    except SQLAlchemyError as exc:
        print(f"  [FAIL] Could not remove the ag_secret row {LEGACY_SECRET}: {type(exc).__name__}")
        return _Removal(removed=False, ok=False)
    if not result.rowcount:
        return _NOTHING_REMOVED
    print(f"  [OK] Removed the ag_secret row {LEGACY_SECRET}")
    return _Removal(removed=True, ok=True)


def _remove_legacy_token_folder(folder: str) -> _Removal:
    try:
        removed = remove_legacy_folder(folder)
    except OSError as exc:
        print(f"  [FAIL] Could not remove db/chatgpt_oauth/: {type(exc).__name__}")
        return _Removal(removed=False, ok=False)
    if removed:
        print("  [OK] Removed db/chatgpt_oauth/")
    return _Removal(removed=removed, ok=True)


def _ask_for_new_sign_in(engine: Engine) -> bool:
    """Set the reconnect flag unless it is already there; False when it could not be saved."""
    try:
        with engine.begin() as connection:
            present = connection.execute(
                text("SELECT 1 FROM ag_setting WHERE key = :key"),
                {"key": RECONNECT_SETTING},
            ).first()
            if present is None:
                connection.execute(
                    text("INSERT INTO ag_setting (key, value) VALUES (:key, 'true')"),
                    {"key": RECONNECT_SETTING},
                )
    except SQLAlchemyError as exc:
        print(f"  [FAIL] Could not save {RECONNECT_SETTING}: {type(exc).__name__}")
        return False
    print("  [OK] Agent settings will ask for a new Sign in with ChatGPT")
    return True


def apply(engine: Engine, folder: str = LEGACY_TOKEN_DIR, database_exists: bool = True) -> bool:
    """Remove the retired sign-in and flag that ChatGPT needs a new sign-in.

    Args:
        engine: The database engine.
        folder: The retired token folder.
        database_exists: False when the sqlite file is not there yet; it is
            then left uncreated.

    Returns:
        True on success, False when something could not be removed.
    """
    tables = _agent_tables(engine, database_exists)
    if tables is None:
        return False

    secret = _remove_legacy_secret(engine) if "ag_secret" in tables else _NOTHING_REMOVED
    token_folder = _remove_legacy_token_folder(folder)
    ok = secret.ok and token_folder.ok

    if secret.removed or token_folder.removed:
        if "ag_setting" in tables and not _ask_for_new_sign_in(engine):
            ok = False
    elif ok:
        print("  Nothing left from the retired ChatGPT sign-in. Nothing to do.")

    _environment_note()
    return ok


def main() -> int:
    """Entry point.

    Returns:
        0 on success, 1 when something could not be removed.
    """
    parser = argparse.ArgumentParser(description="Sign in with ChatGPT migration")
    parser.add_argument(
        "--status",
        action="store_true",
        help="Report what would change without changing anything",
    )
    args = parser.parse_args()

    db_url = migrate_agent.get_database_url()
    shown = db_url if not db_url.startswith("sqlite") else "sqlite://..."
    print("\nSign in with ChatGPT Migration")
    print("-" * 46)
    print(f"Database: {shown}")

    engine = create_engine(db_url, poolclass=NullPool)
    try:
        if args.status:
            status(engine, db_url)
            return 0

        print("\nApplying migration...")
        path = migrate_agent.sqlite_file(db_url)
        ok = apply(engine, database_exists=path is None or os.path.exists(path))
        print("-" * 46)
        if ok:
            print("Migration complete.")
            return 0
        print("Migration failed. See the messages above.")
        return 1
    finally:
        engine.dispose()


if __name__ == "__main__":
    sys.exit(main())
