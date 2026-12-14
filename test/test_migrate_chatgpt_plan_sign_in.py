"""The migration that removes the retired ChatGPT sign-in.

Each case runs against its own sqlite file and its own token folder, never the
installation's ``db/``.
"""

import os
import stat
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

from sqlalchemy import text

from database.engine_factory import create_db_engine

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "upgrade"))

import migrate_chatgpt_plan_sign_in as migration  # noqa: E402

UPGRADE_DIR = Path(__file__).resolve().parents[1] / "upgrade"


def _engine(tmp_path, tables=True):
    engine = create_db_engine(f"sqlite:///{(tmp_path / 'openalgo.db').as_posix()}")
    if tables:
        with engine.begin() as connection:
            connection.exec_driver_sql(
                "CREATE TABLE ag_secret (id INTEGER PRIMARY KEY, name VARCHAR(200) UNIQUE NOT NULL,"
                " ciphertext TEXT NOT NULL, fingerprint VARCHAR(80) NOT NULL DEFAULT '',"
                " last_used_at DATETIME)"
            )
            connection.exec_driver_sql(
                "CREATE TABLE ag_setting (key VARCHAR(120) PRIMARY KEY, value TEXT)"
            )
    return engine


def _put_secret(engine, name):
    with engine.begin() as connection:
        connection.execute(
            text("INSERT INTO ag_secret (name, ciphertext, fingerprint) VALUES (:name, 'x', '')"),
            {"name": name},
        )


def _secrets(engine):
    with engine.connect() as connection:
        return sorted(row[0] for row in connection.exec_driver_sql("SELECT name FROM ag_secret"))


def _settings(engine):
    with engine.connect() as connection:
        return dict(connection.exec_driver_sql("SELECT key, value FROM ag_setting").all())


def _token_folder(tmp_path):
    folder = tmp_path / "chatgpt_oauth"
    folder.mkdir()
    (folder / "auth.json").write_text('{"refresh_token": "not-real"}', encoding="utf-8")
    (folder / ".gitignore").write_text("*\n", encoding="utf-8")
    os.chmod(folder / "auth.json", stat.S_IREAD)
    return folder


def test_it_removes_the_old_secret_and_folder_and_asks_for_a_new_sign_in(tmp_path):
    engine = _engine(tmp_path)
    _put_secret(engine, "oauth:chatgpt")
    _put_secret(engine, "oauth:chatgpt_plan")
    _put_secret(engine, "provider:openai")
    folder = _token_folder(tmp_path)

    assert migration.status(engine, "postgresql://x", folder=str(folder)) is False
    assert migration.apply(engine, folder=str(folder)) is True

    assert _secrets(engine) == ["oauth:chatgpt_plan", "provider:openai"]
    assert not folder.exists()
    assert _settings(engine) == {"chatgpt_reconnect_required": "true"}
    assert migration.status(engine, "postgresql://x", folder=str(folder)) is True
    engine.dispose()


def test_a_second_run_changes_nothing(tmp_path):
    engine = _engine(tmp_path)
    _put_secret(engine, "oauth:chatgpt")
    folder = _token_folder(tmp_path)
    assert migration.apply(engine, folder=str(folder)) is True
    with engine.begin() as connection:
        connection.exec_driver_sql("DELETE FROM ag_setting")

    assert migration.apply(engine, folder=str(folder)) is True

    assert _settings(engine) == {}
    engine.dispose()


def test_nothing_to_remove_sets_no_flag(tmp_path):
    engine = _engine(tmp_path)

    assert migration.apply(engine, folder=str(tmp_path / "absent")) is True

    assert _settings(engine) == {}
    engine.dispose()


def test_an_existing_flag_is_left_as_it_is(tmp_path):
    engine = _engine(tmp_path)
    _put_secret(engine, "oauth:chatgpt")
    with engine.begin() as connection:
        connection.exec_driver_sql(
            "INSERT INTO ag_setting (key, value) VALUES ('chatgpt_reconnect_required', 'true')"
        )

    assert migration.apply(engine, folder=str(tmp_path / "absent")) is True

    assert _settings(engine) == {"chatgpt_reconnect_required": "true"}
    engine.dispose()


def test_missing_agent_tables_are_left_for_the_agent_migration(tmp_path):
    engine = _engine(tmp_path, tables=False)
    folder = _token_folder(tmp_path)

    assert migration.apply(engine, folder=str(folder)) is True

    assert not folder.exists()
    with engine.connect() as connection:
        tables = connection.exec_driver_sql("SELECT name FROM sqlite_master").all()
    assert tables == []
    engine.dispose()


def test_a_database_file_that_does_not_exist_is_not_created(tmp_path):
    path = tmp_path / "missing.db"
    engine = create_db_engine(f"sqlite:///{path.as_posix()}")
    folder = _token_folder(tmp_path)

    assert migration.status(engine, f"sqlite:///{path.as_posix()}", folder=str(folder)) is False
    assert migration.apply(engine, folder=str(folder), database_exists=False) is True

    assert not path.exists()
    assert not folder.exists()
    engine.dispose()


def test_a_link_by_the_folders_name_is_removed_without_touching_its_target(tmp_path):
    target = tmp_path / "elsewhere"
    target.mkdir()
    (target / "keep.txt").write_text("keep", encoding="utf-8")
    link = tmp_path / "chatgpt_oauth"
    try:
        os.symlink(target, link, target_is_directory=True)
    except OSError:
        subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)], check=True)

    assert migration.remove_legacy_folder(str(link)) is True

    assert not os.path.lexists(link)
    assert (target / "keep.txt").read_text(encoding="utf-8") == "keep"


def test_status_changes_nothing(tmp_path):
    engine = _engine(tmp_path)
    _put_secret(engine, "oauth:chatgpt")
    folder = _token_folder(tmp_path)

    assert migration.status(engine, "postgresql://x", folder=str(folder)) is False

    assert _secrets(engine) == ["oauth:chatgpt"]
    assert folder.exists()
    assert _settings(engine) == {}
    engine.dispose()


def test_it_is_registered_with_the_upgrade_runner():
    # On win32 the runner replaces sys.stdout at import, which breaks pytest's capture.
    with patch.object(sys, "platform", "test"):
        from upgrade import migrate_all

    names = [name for name, _description in migrate_all.MIGRATIONS]
    assert names.count("migrate_chatgpt_plan_sign_in.py") == 1
    assert names.index("migrate_chatgpt_plan_sign_in.py") > names.index("migrate_agent.py")


def test_the_status_flag_runs_as_a_script(tmp_path):
    env = dict(os.environ)
    env["DATABASE_URL"] = f"sqlite:///{(tmp_path / 'fresh.db').as_posix()}"
    result = subprocess.run(
        [sys.executable, str(UPGRADE_DIR / "migrate_chatgpt_plan_sign_in.py"), "--status"],
        capture_output=True,
        text=True,
        timeout=120,
        env=env,
        cwd=str(tmp_path),
    )

    assert result.returncode == 0, result.stdout + result.stderr
    assert "Retired ChatGPT sign-in status" in result.stdout
    assert not (tmp_path / "fresh.db").exists()
