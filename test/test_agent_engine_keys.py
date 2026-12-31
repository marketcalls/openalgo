"""The keys held for an engine never outlive a save or a removal that overlaps
their read from the vault."""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterator

import pytest

from database import agent_db
from services.agent.engines import keys as engine_keys
from services.agent.engines.spec import get_spec

SPEC = get_spec("opencode")
ENV = SPEC.keys[0].env
NAME = agent_db.engine_secret_name(SPEC.kind, ENV)
OLD = "sk-old-key-0001"
NEW = "sk-new-key-0002"


class HeldRead:
    """A vault whose next read of ``NAME`` takes its value, then waits until
    ``let_go`` before returning it."""

    def __init__(self) -> None:
        self.secrets = {NAME: OLD}
        self.reads = 0
        self.reading = threading.Event()
        self.let_go = threading.Event()
        self.hold = True

    def read_secret(self, name: str) -> str | None:
        value = self.secrets.get(name)
        if name == NAME:
            self.reads += 1
            if self.hold:
                self.hold = False
                self.reading.set()
                assert self.let_go.wait(10)
        return value


@pytest.fixture
def vault(monkeypatch: pytest.MonkeyPatch) -> Iterator[HeldRead]:
    held = HeldRead()
    monkeypatch.setattr(agent_db, "read_secret", held.read_secret)
    engine_keys.forget()
    yield held
    engine_keys.forget()


def read_while(vault: HeldRead, change: Callable[[], None]) -> dict[str, str]:
    """What the read returns when ``change`` runs while it is in the vault."""
    got: dict[str, str] = {}
    reader = threading.Thread(
        target=lambda: got.update(engine_keys.for_child(SPEC, "turn")), daemon=True
    )
    reader.start()
    assert vault.reading.wait(10)
    change()
    vault.let_go.set()
    reader.join(10)
    assert not reader.is_alive()
    return got


def test_a_key_saved_during_a_read_is_the_one_given_next(vault: HeldRead) -> None:
    def save() -> None:
        vault.secrets[NAME] = NEW
        engine_keys.forget(SPEC.kind)

    assert read_while(vault, save)[ENV] == OLD
    assert engine_keys.for_child(SPEC, "turn")[ENV] == NEW


def test_a_key_removed_during_a_read_is_not_given_again(vault: HeldRead) -> None:
    def remove() -> None:
        del vault.secrets[NAME]
        engine_keys.forget()

    assert read_while(vault, remove)[ENV] == OLD
    assert ENV not in engine_keys.for_child(SPEC, "turn")


def test_a_read_with_nothing_saved_meanwhile_is_held(vault: HeldRead) -> None:
    assert read_while(vault, lambda: None)[ENV] == OLD
    engine_keys.for_child(SPEC, "turn")
    engine_keys.signature(SPEC)

    assert vault.reads == 1
