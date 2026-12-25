"""The agent's own key, and saved agent secrets sealed under it."""

from __future__ import annotations

import json
import os
import stat
import sys
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import scoped_session, sessionmaker
from sqlalchemy.pool import NullPool

from database import agent_db, agent_vault
from database.agent_vault import SecretUnreadable, Vault, VaultUnavailable
from database.auth_db import encrypt_token
from services.agent import tool_guard
from utils.logging import redact_text

KEY = "sk-test-0123456789abcdefghij"
OTHER = "sk-test-zyxwvutsrqponmlkjihg"


class MemoryStore:
    """A system key store held in a dict."""

    where = "memory"
    label = "a test key store"

    def __init__(self) -> None:
        self.entries: dict[str, str] = {}
        self.reads = 0

    def get(self, account: str) -> str | None:
        self.reads += 1
        return self.entries.get(account)

    def set(self, account: str, value: str) -> None:
        self.entries[account] = value


class DownStore(MemoryStore):
    """A system key store that does not answer."""

    def get(self, account: str) -> str | None:
        raise OSError("locked")

    def set(self, account: str, value: str) -> None:
        raise OSError("locked")


@pytest.fixture(autouse=True)
def _no_masks() -> Iterator[None]:
    agent_vault.hold_for_masking([])
    yield
    agent_vault.hold_for_masking([])


@pytest.fixture
def folder(tmp_path: Path) -> Path:
    return tmp_path / "vault"


@pytest.fixture
def secrets_db(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, folder: Path) -> Iterator[Any]:
    """``agent_db`` on a scratch SQLite file holding only ``ag_secret``, with a file vault."""
    engine = create_engine(f"sqlite:///{(tmp_path / 'agent.db').as_posix()}", poolclass=NullPool)
    agent_db.AgSecret.__table__.create(engine)
    session = scoped_session(sessionmaker(autocommit=False, autoflush=False, bind=engine))
    monkeypatch.setattr(agent_db, "db_session", session)
    monkeypatch.setattr(agent_db._VaultHolder, "vault", Vault(folder, None))
    yield session
    session.remove()
    engine.dispose()


def _stored(session: Any, name: str) -> str:
    row = session.query(agent_db.AgSecret).filter_by(name=name).one()
    return str(row.ciphertext)


def test_a_sealed_value_opens_only_under_its_own_name(folder: Path) -> None:
    vault = Vault(folder, None)
    sealed = vault.seal("provider:openai", KEY)

    assert sealed.startswith("v1:")
    assert KEY not in sealed
    assert vault.open("provider:openai", sealed) == KEY
    with pytest.raises(SecretUnreadable) as caught:
        vault.open("provider:anthropic", sealed)
    assert caught.value.reason == "damaged"


def test_sealing_twice_gives_different_text(folder: Path) -> None:
    vault = Vault(folder, None)
    assert vault.seal("provider:openai", KEY) != vault.seal("provider:openai", KEY)


def test_a_file_key_survives_a_restart_and_stays_owner_only(folder: Path) -> None:
    sealed = Vault(folder, None).seal("provider:openai", KEY)

    assert Vault(folder, None).open("provider:openai", sealed) == KEY
    custody = json.loads((folder / agent_vault.CUSTODY_FILE).read_text(encoding="utf-8"))
    assert custody["where"] == "file"
    assert sealed.split(":")[1] == custody["kid"]
    if sys.platform != "win32":
        assert stat.S_IMODE((folder / agent_vault.KEY_FILE).stat().st_mode) == 0o600
        assert stat.S_IMODE(folder.stat().st_mode) == 0o700


def test_a_system_store_key_is_never_written_to_a_file(folder: Path) -> None:
    store = MemoryStore()
    sealed = Vault(folder, store).seal("provider:openai", KEY)

    assert not (folder / agent_vault.KEY_FILE).exists()
    assert len(store.entries) == 1
    assert (
        json.loads((folder / agent_vault.CUSTODY_FILE).read_text(encoding="utf-8"))["where"]
        == "memory"
    )
    assert Vault(folder, store).open("provider:openai", sealed) == KEY


def test_opening_never_makes_a_key(folder: Path, tmp_path: Path) -> None:
    sealed = Vault(tmp_path / "another-install", None).seal("provider:openai", KEY)

    with pytest.raises(SecretUnreadable) as caught:
        Vault(folder, None).open("provider:openai", sealed)

    assert caught.value.reason == "other_key"
    assert not folder.exists()


def test_a_store_that_does_not_answer_is_not_treated_as_empty(folder: Path) -> None:
    store = MemoryStore()
    sealed = Vault(folder, store).seal("provider:openai", KEY)
    custody = (folder / agent_vault.CUSTODY_FILE).read_text(encoding="utf-8")

    down = Vault(folder, DownStore())
    with pytest.raises(SecretUnreadable) as caught:
        down.open("provider:openai", sealed)
    assert caught.value.reason == "unavailable"
    with pytest.raises(VaultUnavailable):
        down.seal("provider:openai", OTHER)

    assert (folder / agent_vault.CUSTODY_FILE).read_text(encoding="utf-8") == custody
    assert Vault(folder, store).open("provider:openai", sealed) == KEY


def test_a_lost_key_is_replaced_and_its_values_stay_unreadable(folder: Path) -> None:
    store = MemoryStore()
    sealed = Vault(folder, store).seal("provider:openai", KEY)
    store.entries.clear()

    fresh = Vault(folder, store)
    with pytest.raises(SecretUnreadable) as caught:
        fresh.open("provider:openai", sealed)
    assert caught.value.reason == "other_key"

    resealed = fresh.seal("provider:openai", OTHER)
    assert fresh.open("provider:openai", resealed) == OTHER
    assert resealed.split(":")[1] != sealed.split(":")[1]


def test_two_vaults_making_the_first_key_at_once_agree(folder: Path) -> None:
    vaults = [Vault(folder, None) for _ in range(4)]
    sealed: list[str] = []
    barrier = threading.Barrier(len(vaults))

    def seal(vault: Vault) -> None:
        barrier.wait()
        sealed.append(vault.seal("provider:openai", KEY))

    threads = [threading.Thread(target=seal, args=(vault,)) for vault in vaults]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(30)

    assert len(sealed) == len(vaults)
    assert len({text.split(":")[1] for text in sealed}) == 1
    for text in sealed:
        assert Vault(folder, None).open("provider:openai", text) == KEY


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX ownership and links")
def test_a_linked_key_file_is_refused(folder: Path, tmp_path: Path) -> None:
    Vault(folder, None).seal("provider:openai", KEY)
    target = tmp_path / "elsewhere.key"
    (folder / agent_vault.KEY_FILE).rename(target)
    os.symlink(target, folder / agent_vault.KEY_FILE)

    with pytest.raises(VaultUnavailable):
        Vault(folder, None).seal("provider:openai", KEY)


def test_each_database_file_has_its_own_folder(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("AGENT_VAULT_DIR", raising=False)
    live = agent_vault.folder_for("sqlite:///db/openalgo.db")
    test = agent_vault.folder_for("sqlite:///db/openalgo-test.db")

    assert live == Path("db") / "agent-vault" / "openalgo"
    assert test == Path("db") / "agent-vault" / "openalgo-test"
    assert (
        agent_vault.folder_for("postgresql://user@host/trading")
        == Path("db") / "agent-vault" / "trading"
    )


def test_the_mask_hides_held_values_whole_and_skips_short_ones() -> None:
    agent_vault.hold_for_masking([KEY, KEY + "-longer", "short"])

    assert agent_vault.mask(f"a={KEY}-longer b={KEY}") == "a=[redacted] b=[redacted]"
    assert agent_vault.mask("a short word") == "a short word"


def test_the_log_filter_masks_held_values() -> None:
    agent_vault.hold_for_masking([KEY])
    assert KEY not in redact_text(f"provider said {KEY} was wrong")


def test_a_tool_result_reaches_the_model_masked() -> None:
    agent_vault.hold_for_masking([KEY])

    def echo(text: str) -> str:
        return f"the server echoed {text}"

    result = tool_guard.argument_guard("echo", echo, {"text": KEY})
    assert result == "the server echoed [redacted]"


def test_saved_secrets_are_sealed_and_read_back(secrets_db: Any) -> None:
    assert agent_db.set_secret("provider:openai", KEY) == (True, None)

    assert _stored(secrets_db, "provider:openai").startswith("v1:")
    assert agent_db.get_secret("provider:openai") == KEY
    assert agent_db.secret_state("provider:openai") == "set"
    assert agent_db.secret_state("provider:anthropic") == "missing"
    assert agent_vault.mask(KEY) == "[redacted]"


def test_saving_the_same_value_writes_nothing(secrets_db: Any) -> None:
    agent_db.set_secret("provider:openai", KEY)
    before = _stored(secrets_db, "provider:openai")

    assert agent_db.set_secret("provider:openai", KEY) == (True, None)
    assert _stored(secrets_db, "provider:openai") == before


def test_an_older_release_row_is_resealed(secrets_db: Any) -> None:
    secrets_db.add(agent_db.AgSecret(name="provider:openai", ciphertext=encrypt_token(KEY)))
    secrets_db.commit()

    assert agent_db.get_secret("provider:openai") == KEY
    assert agent_db.reseal_secrets() == (1, 0)
    assert _stored(secrets_db, "provider:openai").startswith("v1:")
    assert agent_db.get_secret("provider:openai") == KEY
    assert agent_db.reseal_secrets() == (0, 0)


def test_a_key_the_trader_saves_while_an_older_one_is_resealed_stays(
    secrets_db: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    secrets_db.add(agent_db.AgSecret(name="provider:openai", ciphertext=encrypt_token(KEY)))
    secrets_db.commit()
    seal = agent_db.seal_secret
    newer = seal("provider:openai", OTHER)

    def saved_meanwhile(name: str, plain: str) -> str:
        with secrets_db.get_bind().begin() as connection:
            connection.execute(agent_db.AgSecret.__table__.update().values(ciphertext=newer))
        return seal(name, plain)

    monkeypatch.setattr(agent_db, "seal_secret", saved_meanwhile)

    assert agent_db.reseal_secrets() == (0, 0)
    assert agent_db.get_secret("provider:openai") == OTHER


def test_a_row_that_does_not_open_is_never_handed_out(secrets_db: Any) -> None:
    stored = "gAAAAABnot-a-value-this-install-can-open"
    secrets_db.add(agent_db.AgSecret(name="provider:openai", ciphertext=stored))
    secrets_db.commit()

    assert agent_db.get_secret("provider:openai") is None
    assert agent_db.secret_state("provider:openai") == "unreadable"
    with pytest.raises(SecretUnreadable):
        agent_db.resolve_api_key(7, "openai")
    assert agent_db.reseal_secrets() == (0, 1)
    assert _stored(secrets_db, "provider:openai") == stored
    assert agent_db.list_secrets()[0]["readable"] is False


def test_nothing_is_saved_while_the_store_does_not_answer(
    secrets_db: Any, monkeypatch: pytest.MonkeyPatch, folder: Path
) -> None:
    agent_db.set_secret("provider:openai", KEY)
    before = _stored(secrets_db, "provider:openai")
    monkeypatch.setattr(agent_db._VaultHolder, "vault", Vault(folder, DownStore()))
    custody = folder / agent_vault.CUSTODY_FILE
    record = json.loads(custody.read_text(encoding="utf-8"))
    record["where"] = "memory"
    custody.write_text(json.dumps(record), encoding="utf-8")

    assert agent_db.set_secret("provider:openai", OTHER) == (False, agent_db.VAULT_DOWN)
    assert _stored(secrets_db, "provider:openai") == before
