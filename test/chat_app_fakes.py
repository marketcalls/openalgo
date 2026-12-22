"""Fake Slack and Discord for the chat-app tests: every Web API call is recorded and answered here.

Nothing reaches the network: each messenger's client runs on an
``httpx.MockTransport`` whose answers are written below, as the platforms
document them.
"""

from __future__ import annotations

import json
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl

import httpx

SLACK_APP_TOKEN = "xapp-not-a-real-app-level-token-for-tests"
SLACK_BOT_TOKEN = "xoxb-not-a-real-bot-token-for-tests"
DISCORD_TOKEN = "test-not-a-real-discord-id.fakefk.not-a-real-discord-bot-token-x"


@dataclass
class Call:
    """One request the app made: its method, address and what it sent."""

    method: str
    url: str
    body: Any
    headers: dict[str, str]

    @property
    def path(self) -> str:
        return httpx.URL(self.url).path


@dataclass
class Platform:
    """Everything sent to the fake platform, and answers a test may change."""

    calls: list[Call] = field(default_factory=list)
    refuse: set[str] = field(default_factory=set)
    rate_limited: int = 0
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def add(self, call: Call) -> None:
        with self._lock:
            self.calls.append(call)

    def made(self, ending: str) -> list[Call]:
        with self._lock:
            return [call for call in self.calls if call.path.endswith(ending)]

    def texts(self, ending: str, key: str) -> list[str]:
        return [
            str(call.body.get(key, "")) for call in self.made(ending) if isinstance(call.body, dict)
        ]


#: Slack methods that read only a form: Slack answers a JSON body as if nothing was sent.
SLACK_FORM_ONLY = {"files.getUploadURLExternal": "filename", "users.info": "user"}


def _body(request: httpx.Request) -> Any:
    content = request.content or b""
    kind = request.headers.get("content-type", "")
    if kind.startswith("application/json") and content:
        return json.loads(content)
    if kind.startswith("application/x-www-form-urlencoded"):
        return dict(parse_qsl(content.decode()))
    return content


def slack(platform: Platform) -> httpx.Client:
    """A client whose Slack calls answer as Slack's Web API does."""

    def handle(request: httpx.Request) -> httpx.Response:
        call = Call(request.method, str(request.url), _body(request), dict(request.headers))
        platform.add(call)
        method = call.path.rsplit("/", 1)[-1]
        if request.url.host == "hooks.slack.com" or request.url.host == "files.slack.com":
            return httpx.Response(200, text="ok")
        if method in platform.refuse:
            return httpx.Response(200, json={"ok": False, "error": "invalid_auth"})
        needed = SLACK_FORM_ONLY.get(method)
        form = call.headers.get("content-type", "").startswith("application/x-www-form-urlencoded")
        if needed and not (form and call.body.get(needed)):
            return httpx.Response(200, json={"ok": False, "error": "invalid_arguments"})
        answers: dict[str, dict[str, Any]] = {
            "auth.test": {"ok": True, "user_id": "UBOT", "user": "openalgo", "team": "Desk"},
            "apps.connections.open": {"ok": True, "url": "wss://wss.slack.test/link"},
            "users.info": {
                "ok": True,
                "user": {"name": "trader", "profile": {"display_name": "trader"}},
            },
            "files.getUploadURLExternal": {
                "ok": True,
                "upload_url": "https://files.slack.com/upload/v1/abc",
                "file_id": "F1",
            },
        }
        return httpx.Response(
            200, json=answers.get(method, {"ok": True, "ts": "1700000000.000100"})
        )

    return httpx.Client(transport=httpx.MockTransport(handle))


def discord(platform: Platform) -> httpx.Client:
    """A client whose Discord calls answer as Discord's API does."""

    def handle(request: httpx.Request) -> httpx.Response:
        call = Call(request.method, str(request.url), _body(request), dict(request.headers))
        platform.add(call)
        path = call.path
        if any(path.endswith(ending) for ending in platform.refuse):
            return httpx.Response(401, json={"message": "401: Unauthorized", "code": 0})
        if platform.rate_limited:
            platform.rate_limited -= 1
            return httpx.Response(
                429, json={"message": "You are being rate limited.", "retry_after": 0.25}
            )
        if path.endswith("/users/@me"):
            return httpx.Response(200, json={"id": "900", "username": "openalgo", "bot": True})
        if path.endswith("/applications/@me"):
            return httpx.Response(200, json={"id": "800", "name": "OpenAlgo"})
        if path.endswith("/typing") or "/webhooks/" in path and request.method == "PATCH":
            return httpx.Response(204)
        return httpx.Response(200, json={"id": "1", "channel_id": "x"})

    return httpx.Client(transport=httpx.MockTransport(handle))


def kept_in(queued: list[dict[str, Any]]) -> Any:
    """A chat queue that keeps each waiting message's channel in ``queued``."""

    def keep(_user: str, _chat: int, _words: str, channel: Any) -> bool:
        queued.append(dict(channel))
        return True

    return keep


def own_vault(monkeypatch: Any, folder: Path) -> None:
    """Seal the test's secrets with a key of its own, in ``folder``."""
    from database import agent_db
    from database.agent_vault import Vault

    monkeypatch.setattr(agent_db._VaultHolder, "vault", Vault(folder, None))
