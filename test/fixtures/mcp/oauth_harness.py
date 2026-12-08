"""Shared set-up for the MCP OAuth tests: a scratch agent database and a custom connector.

Import it by path, as ``fake_oauth_server`` is imported.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

from sqlalchemy import create_engine
from sqlalchemy.orm import scoped_session, sessionmaker
from sqlalchemy.pool import NullPool

from database import agent_db
from services.agent import settings as agent_settings
from services.agent.mcp import client as mcp_client
from services.agent.mcp import oauth, registry, store

#: Where the Flask test client's browser is: its default host.
ORIGIN = "http://localhost"
KEY = "fal"


@contextmanager
def scratch_db(monkeypatch: Any, folder: Path) -> Iterator[Any]:
    """``agent_db`` on a scratch SQLite file, and no sign-in or client left in memory."""
    engine = create_engine(f"sqlite:///{(folder / 'agent.db').as_posix()}", poolclass=NullPool)
    agent_db.Base.metadata.create_all(engine)
    session = scoped_session(sessionmaker(autocommit=False, autoflush=False, bind=engine))
    monkeypatch.setattr(agent_db, "db_session", session)
    monkeypatch.setattr(agent_db, "engine", engine)
    agent_settings.invalidate_cache()
    _forget()
    try:
        yield engine
    finally:
        _forget()
        agent_settings.invalidate_cache()
        session.remove()
        engine.dispose()


def _forget() -> None:
    registry.invalidate()
    mcp_client.reset_clients()
    oauth.reset()


def add_connector(url: str, *, key: str = KEY, headers: dict[str, str] | None = None) -> str:
    """A custom connector at ``url``, saved off and untested."""
    store.create_custom(
        key=key, title="Fal", url=url, description="", use_for="", headers=headers or {}
    )
    registry.invalidate()
    return key


def query_of(location: str) -> dict[str, list[str]]:
    """The query of a redirect, every value of each parameter."""
    return parse_qs(urlsplit(location).query, keep_blank_values=True)


def sign_in_rows(key: str = KEY) -> list[str]:
    """Names of the ``ag_secret`` rows that hold connector ``key``'s sign-in."""
    prefix = f"{agent_db.SECRET_MCP_PREFIX}{key}:oauth"
    return sorted(
        name
        for (name,) in agent_db.db_session.query(agent_db.AgSecret.name).all()
        if name.startswith(prefix)
    )
