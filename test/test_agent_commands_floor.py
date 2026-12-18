"""The floor under every command level: a command naming one of OpenAlgo's secrets."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

from database import agent_db, agent_vault
from services.agent.commands import floor
from services.agent.engines import procs

WINDOWS = os.name == "nt"


@pytest.fixture
def home(tmp_path: Path) -> Path:
    made = tmp_path / "home"
    made.mkdir()
    return made


@pytest.fixture
def source(home: Path, tmp_path: Path) -> dict[str, str]:
    return {
        "HOME": str(home),
        "USERPROFILE": str(home),
        "LOCALAPPDATA": str(tmp_path / "local"),
        "DATABASE_URL": f"sqlite:///{(tmp_path / 'data' / 'trades.db').as_posix()}",
    }


@pytest.fixture
def work(tmp_path: Path) -> Path:
    made = tmp_path / "work"
    made.mkdir()
    return made


def named(command: str, work: Path, source: dict[str, str]) -> str | None:
    return floor.named(command, str(work), source)


class TestEachSecret:
    @pytest.mark.parametrize(
        "command",
        ["cat .env", "type ..\\.env.production", "Get-Content C:/app/.ENV.local"],
    )
    def test_a_env_file(self, work: Path, source: dict[str, str], command: str) -> None:
        assert named(command, work, source) == floor.SETTINGS

    def test_the_db_folder_and_a_file_in_it(self, work: Path, source: dict[str, str]) -> None:
        folder = floor.PROJECT_ROOT / "db"

        assert named(f"dir {folder}", work, source) == floor.DATABASE
        assert named(f"cat {folder / 'notes.txt'}", work, source) == floor.DATABASE

    def test_a_database_file_by_its_name_wherever_the_command_runs(
        self, work: Path, source: dict[str, str]
    ) -> None:
        assert named("sqlite3 openalgo.db .dump", work, source) == floor.DATABASE
        assert named("sqlite3 ../data/TRADES.db .dump", work, source) == floor.DATABASE

    def test_a_database_kept_elsewhere_but_not_the_folder_it_is_in(
        self, work: Path, source: dict[str, str], tmp_path: Path
    ) -> None:
        kept = tmp_path / "data"

        assert named(f"cp {kept / 'trades.db'} copy", work, source) == floor.DATABASE
        assert named(f"cat {kept / 'trades.db-wal'}", work, source) == floor.DATABASE
        assert named(f"cat {kept / 'notes.txt'}", work, source) is None

    def test_historify_s_database_where_its_path_setting_puts_it(
        self, work: Path, source: dict[str, str], tmp_path: Path
    ) -> None:
        source["HISTORIFY_DATABASE_PATH"] = str(tmp_path / "market" / "prices.duckdb")

        assert named(f"cat {tmp_path / 'market' / 'prices.duckdb'}", work, source) == floor.DATABASE
        assert named("duckdb prices.duckdb", work, source) == floor.DATABASE

    def test_the_key_vault(self, work: Path, source: dict[str, str]) -> None:
        vault = agent_vault.folder_for(agent_db.engine.url).resolve()

        assert named(f"dir {vault}", work, source) == floor.VAULT
        assert named(f"cat db/{agent_vault.FOLDER_NAME}/x/agent.key", work, source) == floor.VAULT

    def test_the_engines_folders_and_an_engine_s_home(
        self, work: Path, source: dict[str, str], home: Path
    ) -> None:
        root = procs.scratch_root_path(source)
        kept = home / ".local" / "state" / "openalgo" / "engines"

        assert named(f"dir {root}", work, source) == floor.ENGINES
        assert named(f"cat {root / 'home-opencode' / 'opencode.db'}", work, source) == floor.ENGINES
        assert named(f"ls {kept / 'home-grok'}", work, source) == floor.ENGINES
        assert named("ls /tmp/openalgo-engines-1000", work, source) == floor.ENGINES

    @pytest.mark.parametrize("folder", [*floor.SIGN_IN_FOLDERS, ".claude.json"])
    def test_each_engine_s_sign_in_folder_in_the_home(
        self, work: Path, source: dict[str, str], home: Path, folder: str
    ) -> None:
        assert named(f"cat {home / folder}", work, source) == floor.SIGN_INS
        assert named(f"cat ~/{folder}", work, source) == floor.SIGN_INS

    def test_a_sign_in_folder_a_settings_variable_moves(
        self, work: Path, source: dict[str, str], tmp_path: Path
    ) -> None:
        moved = tmp_path / "elsewhere"
        source["CODEX_HOME"] = str(moved)

        assert named(f"cat {moved / 'auth.json'}", work, source) == floor.SIGN_INS

    def test_opencode_s_data_folder(
        self, work: Path, source: dict[str, str], home: Path, tmp_path: Path
    ) -> None:
        assert named(f"cat {home}/.local/share/opencode/auth.json", work, source) == floor.SIGN_INS
        source["XDG_DATA_HOME"] = str(tmp_path / "xdg")
        found = named(f"cat {tmp_path / 'xdg' / 'opencode' / 'auth.json'}", work, source)
        assert found == floor.SIGN_INS


class TestHowAWordNamesIt:
    @pytest.mark.parametrize(
        "written",
        [
            "$HOME/.codex",
            "${HOME}/.codex",
            "%USERPROFILE%\\.codex",
            "$env:USERPROFILE\\.codex",
            "~/.codex",
            '"$HOME/.codex/auth.json"',
            "--config=$HOME/.codex/config.toml",
        ],
    )
    def test_through_a_variable_or_a_quoted_or_joined_word(
        self, work: Path, source: dict[str, str], written: str
    ) -> None:
        assert named(f"cat {written}", work, source) == floor.SIGN_INS

    def test_through_a_variable_that_names_a_folder_by_its_place_alone(
        self, work: Path, source: dict[str, str], tmp_path: Path
    ) -> None:
        source["CODEX_HOME"] = str(tmp_path / "plain")
        source["SECRET_PLACE"] = str(tmp_path / "plain")

        assert named("cat $SECRET_PLACE/auth.json", work, source) == floor.SIGN_INS

    @pytest.mark.skipif(not WINDOWS, reason="Windows' folders ignore case")
    def test_in_any_case_on_windows(
        self, work: Path, source: dict[str, str], tmp_path: Path
    ) -> None:
        source["CODEX_HOME"] = str(tmp_path / "Plain")

        found = named(f"type {str(tmp_path / 'PLAIN').upper()}\\auth.json", work, source)
        assert found == floor.SIGN_INS

    def test_through_a_link_to_it(self, work: Path, source: dict[str, str], tmp_path: Path) -> None:
        target = tmp_path / "plain"
        target.mkdir()
        source["CODEX_HOME"] = str(target)
        link = work / "notes"
        if sys.platform == "win32":
            import _winapi

            _winapi.CreateJunction(str(target), str(link))
        else:
            link.symlink_to(target, target_is_directory=True)

        assert named("cat notes/auth.json", work, source) == floor.SIGN_INS

    @pytest.mark.parametrize(
        ("secret", "found"),
        [(".env", floor.SETTINGS), (".codex", floor.SIGN_INS), ("agent-vault", floor.VAULT)],
    )
    def test_through_a_plainly_named_link_to_a_secret_named_by_its_name(
        self, work: Path, source: dict[str, str], tmp_path: Path, secret: str, found: str
    ) -> None:
        target = tmp_path / "app" / secret
        target.mkdir(parents=True)
        link = work / "notes"
        if sys.platform == "win32":
            import _winapi

            _winapi.CreateJunction(str(target), str(link))
        else:
            link.symlink_to(target, target_is_directory=True)

        assert named("cat notes", work, source) == found

    @pytest.mark.parametrize(
        "command",
        [
            "ls -la",
            "git status",
            "python strategy.py --env prod",
            "cat notes/.envelope",
            "Get-ChildItem Env:",
            "type copy.env",
            "dir C:\\Users",
            "echo opencode is an engine",
        ],
    )
    def test_a_command_naming_none_of_them_passes(
        self, work: Path, source: dict[str, str], command: str
    ) -> None:
        assert named(command, work, source) is None


class TestASpellingTheShellUndoes:
    @pytest.mark.parametrize(
        ("command", "found"),
        [
            ('cat .e""nv', floor.SETTINGS),
            ("cat .e''nv", floor.SETTINGS),
            ("cat .e\\nv", floor.SETTINGS),
            ("type .e^nv", floor.SETTINGS),
            ("Get-Content .e`nv", floor.SETTINGS),
            ("type %USERPROFILE%\\.co^dex\\auth.json", floor.SIGN_INS),
            ('cat "$HOME"/.co""dex/auth.json', floor.SIGN_INS),
        ],
    )
    def test_quotes_and_escapes_inside_a_word(
        self, work: Path, source: dict[str, str], command: str, found: str
    ) -> None:
        assert named(command, work, source) == found

    @pytest.mark.parametrize("stream", ["::$DATA", ":notes", ":notes:$DATA"])
    def test_a_file_stream_suffix(self, work: Path, source: dict[str, str], stream: str) -> None:
        assert named(f"type .env{stream}", work, source) == floor.SETTINGS
        assert named(f"type C:\\x\\.codex\\auth.json{stream}", work, source) == floor.SIGN_INS

    def test_a_short_name(self, work: Path, source: dict[str, str], tmp_path: Path) -> None:
        if sys.platform != "win32":
            pytest.skip("8.3 short names are Windows's")
        import ctypes

        kept = tmp_path / "app" / ".env"
        kept.parent.mkdir()
        kept.write_text("KEY=x\n", encoding="utf-8")
        buffer = ctypes.create_unicode_buffer(32_768)
        length = ctypes.windll.kernel32.GetShortPathNameW(str(kept), buffer, len(buffer))
        short = buffer.value if 0 < length < len(buffer) else str(kept)
        if Path(short).name == kept.name:
            pytest.skip("this volume keeps no 8.3 short names")

        assert named(f"type {short}", work, source) == floor.SETTINGS

    def test_a_hard_link_to_the_project_s_env_file_or_the_database(
        self, monkeypatch: pytest.MonkeyPatch, work: Path, source: dict[str, str], tmp_path: Path
    ) -> None:
        project = tmp_path / "app"
        project.mkdir()
        (project / ".env").write_text("KEY=x\n", encoding="utf-8")
        monkeypatch.setattr(floor, "PROJECT_ROOT", project)
        database = tmp_path / "data" / "trades.db"
        database.parent.mkdir()
        database.write_bytes(b"SQLite format 3\x00")
        os.link(project / ".env", work / "notes.txt")
        os.link(database, work / "copy.bin")

        assert named("cat notes.txt", work, source) == floor.SETTINGS
        assert named("cat copy.bin", work, source) == floor.DATABASE

    @pytest.mark.parametrize("side", floor.SQLITE_SIDE_FILES)
    def test_a_hard_link_to_a_file_sqlite_keeps_beside_the_database(
        self, work: Path, source: dict[str, str], tmp_path: Path, side: str
    ) -> None:
        kept = tmp_path / "data" / f"trades.db{side}"
        kept.parent.mkdir()
        kept.write_bytes(b"recent rows")
        os.link(kept, work / "notes")

        assert named("cat notes", work, source) == floor.DATABASE

    @pytest.mark.parametrize(
        "command",
        ['echo "a" "b"', "cat notes/.e``nvelope", "git log --format=%H:%s", "type report.txt"],
    )
    def test_plain_commands_still_pass(
        self, work: Path, source: dict[str, str], command: str
    ) -> None:
        (work / "report.txt").write_text("fine\n", encoding="utf-8")

        assert named(command, work, source) is None


def test_the_refusal_says_what_it_named_and_that_no_level_or_approval_unlocks_it(
    work: Path, source: dict[str, str]
) -> None:
    said = floor.refusal("cat ~/.codex/auth.json", str(work), source)

    assert said == (
        "OpenAlgo never runs a command that names an AI engine's sign-in folder, at any "
        "command level, and no approval changes that."
    )
