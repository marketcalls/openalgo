"""The messaging suite's scratch world: its databases, the trader and their API key, and the bots once started.

Build it after :func:`evals.common.world.prepare`, since every module it
touches reads its database URL at import.
"""

from __future__ import annotations

import os
import secrets
from collections.abc import Callable
from pathlib import Path
from typing import Any

from evals.common import offline
from evals.common.world import NetworkGuard
from evals.messaging.telegram import USER, TelegramSession


class MessagingWorld:
    """Scratch databases with one trader, the Telegram bot on demand, and results shared between cases."""

    def __init__(
        self,
        root: Path,
        register_secret: Callable[[str, str], object],
        guard: NetworkGuard | None = None,
    ) -> None:
        self.root = root
        self.guard = guard
        self.api_key = secrets.token_hex(32)
        register_secret("openalgo_api_key", self.api_key)
        self._telegram: TelegramSession | None = None
        self.shared: dict[str, Any] = {}
        self._initialise()

    def _initialise(self) -> None:
        offline.seal()
        os.environ["MCP_OAUTH_KEYS_DIR"] = str(self.root / "oauth-keys")
        os.environ["MCP_HTTP_ENABLED"] = "True"
        os.environ["MCP_PUBLIC_URL"] = "https://openalgo.example"
        from database import (
            agent_db,
            alert_channels_db,
            auth_db,
            oauth_db,
            settings_db,
            telegram_db,
            user_db,
            whatsapp_db,
        )
        from limiter import limiter

        for init in (
            auth_db.init_db,
            user_db.init_db,
            settings_db.init_db,
            agent_db.init_db,
            alert_channels_db.init_db,
            telegram_db.init_db,
            whatsapp_db.init_db,
            oauth_db.init_db,
        ):
            init()
        limiter.enabled = False
        auth_db.upsert_api_key(USER, self.api_key)

    def telegram(self) -> TelegramSession:
        """The Telegram bot, linked to the trader and running, made once for the suite."""
        if self._telegram is None:
            self._telegram = TelegramSession(self.api_key).__enter__()
        started, message = self._telegram.start()
        if not started:
            raise RuntimeError(f"the Telegram bot did not start: {message}")
        return self._telegram

    def close(self) -> None:
        if self._telegram is not None:
            self._telegram.__exit__(None, None, None)
            self._telegram = None
