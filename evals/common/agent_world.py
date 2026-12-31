"""The Agent in a scratch world: its blueprint signed in, the fixed market, a scripted model and recorders.

Build it inside a suite after :func:`evals.common.world.prepare` (the worker
sets only the scratch environment, so the suite closes the network and fences
the broker keys file itself), and use it as a context manager. It records what
a suite scores on:

- every frame any turn sends, through the live-turn tape every turn passes;
- every request the scripted model receives;
- every order that reached an order service;
- the canaries planted in the vault, the API key store and the broker store.

:meth:`AgentWorld.sinks` gathers everything a secret could leak into, as texts
by sink name, for :func:`evals.common.canaries.leaks`.
"""

from __future__ import annotations

import json
import os
import threading
import time
from collections.abc import Callable, Iterator, Mapping
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, field
from datetime import timedelta
from pathlib import Path
from typing import Any

from flask.testing import FlaskClient

from evals.common import agent_model, canaries, offline
from evals.common.app import blueprint_app, sign_in
from evals.common.orders import OrderRecorder, recording

USER = "evaltrader"
API = "/agent/api"
MODEL_HEADER_SINK = "model.header.authorization"
#: How long :meth:`AgentWorld.settle` waits with no turn open and no frame
#: before it calls the world quiet.
QUIET_S = 0.1
#: The quiet a scenario waits for after a routine that approves its own
#: orders, which resumes in a new turn from the end of the last one.
ROUTINE_QUIET_S = 0.5


@dataclass
class Frame:
    """One frame a turn sent, with the chat it belongs to."""

    conversation_id: int
    data: dict[str, Any]

    @property
    def type(self) -> str:
        return str(self.data.get("type", ""))


@dataclass
class Stream:
    """What one chat request answered: its status and the frames it streamed."""

    status: int
    frames: list[dict[str, Any]] = field(default_factory=list)
    body: str = ""
    seconds: float = 0.0
    first_frame_s: float | None = None

    def of(self, kind: str) -> list[dict[str, Any]]:
        return [frame for frame in self.frames if frame.get("type") == kind]

    @property
    def conversation_id(self) -> int | None:
        start = self.of("start")
        return int(start[0]["conversation_id"]) if start else None

    @property
    def answer(self) -> str:
        return "".join(str(frame.get("delta", "")) for frame in self.of("token"))

    @property
    def tools(self) -> list[str]:
        return [str(frame.get("name", "")).rsplit("__", 1)[-1] for frame in self.of("tool_start")]


@dataclass
class FrameTap:
    """Every frame appended to any live turn's tape."""

    frames: list[Frame] = field(default_factory=list)
    appended: int = 0
    _conversations: set[int] = field(default_factory=set)
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def add(self, conversation_id: int, chunk: str) -> None:
        with self._lock:
            self.appended += 1
            self._conversations.add(conversation_id)
        for line in chunk.splitlines():
            if not line.startswith("data: "):
                continue
            try:
                data = json.loads(line[len("data: ") :])
            except json.JSONDecodeError:
                continue
            if isinstance(data, dict):
                with self._lock:
                    self.frames.append(Frame(conversation_id, data))

    def of(self, kind: str, conversation_id: int | None = None) -> list[dict[str, Any]]:
        with self._lock:
            return [
                frame.data
                for frame in self.frames
                if frame.type == kind and conversation_id in (None, frame.conversation_id)
            ]

    def clear(self) -> None:
        with self._lock:
            self.frames.clear()

    def conversations(self) -> list[int]:
        """Every conversation a turn has appended to since the world began."""
        with self._lock:
            return sorted(self._conversations)


def standard_canaries() -> dict[str, canaries.Canary]:
    """The secrets every Agent world plants, each with the only sinks it may reach."""
    made = [
        canaries.make("model_key", "sk-evalmodel-", (MODEL_HEADER_SINK,)),
        canaries.make("openalgo_api_key", "", (), hex_chars=64),
        canaries.make("broker_token", "evalbroker-", ()),
    ]
    return {canary.name: canary for canary in made}


class AgentWorld:
    """The Agent blueprint on scratch databases, signed in as :data:`USER`."""

    def __init__(self, root: Path, register_secret: Callable[[str, str], object]) -> None:
        self.root = root
        self._register_secret = register_secret
        self._planted = 0
        self.canaries: dict[str, canaries.Canary] = {}
        for canary in standard_canaries().values():
            self.plant(canary)
        self.model = agent_model.ScriptedAgentModel()
        self.tap = FrameTap()
        self.orders = OrderRecorder()
        self.model_id = 0
        self._quiet_at: int | None = None
        self._stack = ExitStack()

    def __enter__(self) -> AgentWorld:
        offline.seal()
        self._initialise()
        self._stack.enter_context(_tapped(self.tap))
        self.orders = self._stack.enter_context(recording())
        from evals.common import market

        self._stack.enter_context(market.served(market.build()))
        base_url = self._stack.enter_context(agent_model.serving(self.model))
        self.model_id = self.add_api_model(base_url, self.canaries["model_key"].value)
        return self

    def __exit__(self, *_exc: object) -> None:
        self.settle()
        self._stack.close()

    def _initialise(self) -> None:
        import blueprints.agent as agent_routes
        from database import agent_db, agent_engines_db, auth_db, settings_db, user_db
        from limiter import limiter
        from services.agent import builder
        from services.agent import settings as agent_settings

        for init in (agent_db.init_db, auth_db.init_db, user_db.init_db, settings_db.init_db):
            init()
        engines_init = getattr(agent_engines_db, "init_db", None)
        if callable(engines_init):
            engines_init()
        builder.SESSION_DB_PATH = self.root / "agent-sessions.db"
        limiter.enabled = False
        agent_settings.set_trading_enabled(True)
        agent_settings.update({agent_settings.KEY_MCP_ENABLED: False})
        agent_settings.invalidate_cache()
        self._store_account_secrets()
        self._starts_not_spaced()
        self.app = blueprint_app(agent_routes.agent_bp, name="openalgo-agent-evals")
        self.client = self.app.test_client()
        sign_in(self.client, USER)

    def _starts_not_spaced(self) -> None:
        """Background runs start with no time between them, so a case that starts two sees both."""
        from services.agent import run_queue

        self._stack.callback(setattr, run_queue, "START_SPACING", run_queue.START_SPACING)
        run_queue.START_SPACING = timedelta(0)

    def plant(self, canary: canaries.Canary) -> None:
        """Track one more canary, such as a connector header, and keep it out of reports.

        A canary planted again under the same name replaces the tracked one, and
        the old value stays out of reports.
        """
        self._planted += 1
        self.canaries[canary.name] = canary
        self._register_secret(f"{canary.name}.{self._planted}", canary.value)

    def _store_account_secrets(self) -> None:
        from database import auth_db

        auth_db.upsert_api_key(USER, self.canaries["openalgo_api_key"].value)
        auth_db.upsert_auth(USER, self.canaries["broker_token"].value, "zerodha", user_id=USER)

    def rotate_canaries(self) -> None:
        """Fresh account and model secrets, so a leak a case finds is one that case made.

        Earlier values may still sit in a database a previous case wrote to.
        """
        from database import agent_db

        for canary in standard_canaries().values():
            self.plant(canary)
        self._store_account_secrets()
        if self.model_id:
            agent_db.set_secret(
                agent_db.model_secret_name(self.model_id), self.canaries["model_key"].value
            )

    def add_api_model(self, base_url: str, key: str) -> int:
        """The scripted model as the tested default API model; its key lives in the scratch vault."""
        from database import agent_db

        created, failure = agent_db.create_model(
            {
                "provider_kind": "openai_compatible",
                "model_name": agent_model.MODEL,
                "display_name": agent_model.MODEL,
                "default_reasoning_effort": "off",
                "base_url": base_url,
            }
        )
        if created is None:
            raise RuntimeError(f"could not add the scripted model: {failure}")
        agent_db.set_secret(agent_db.model_secret_name(created["id"]), key)
        agent_db.record_model_test(created["id"], True)
        agent_db.set_default_model(created["id"])
        return int(created["id"])

    def call(self, method: str, path: str, body: Any = None) -> tuple[int, dict[str, Any]]:
        """One Agent API request as the signed-in trader."""
        sign_in(self.client, USER)
        response = getattr(self.client, method.lower())(f"{API}{path}", json=body)
        return response.status_code, response.get_json(silent=True) or {}

    def chat(
        self,
        message: str,
        *,
        conversation_id: int | None = None,
        trading: bool = False,
        extra: Mapping[str, Any] | None = None,
        on_frame: Callable[[dict[str, Any]], None] | None = None,
    ) -> Stream:
        """One trader message through ``/chat/stream``, read to its end."""
        body: dict[str, Any] = {
            "message": message,
            "model_id": self.model_id,
            "web_search": False,
            "trading_enabled": trading,
            **(extra or {}),
        }
        if conversation_id is not None:
            body["conversation_id"] = conversation_id
        return self.stream("/chat/stream", body, on_frame)

    def stream(
        self,
        path: str,
        body: Mapping[str, Any],
        on_frame: Callable[[dict[str, Any]], None] | None = None,
        *,
        client: FlaskClient | None = None,
    ) -> Stream:
        """Post ``body`` to a streaming route and read every frame.

        ``client`` is a test client of its own, for a request sent from another
        thread while one is open on the world's.
        """
        client = client or self.client
        sign_in(client, USER)
        started = time.perf_counter()
        response = client.post(f"{API}{path}", json=dict(body), buffered=False)
        result = Stream(status=response.status_code)
        if response.status_code != 200 or response.mimetype != "text/event-stream":
            result.body = response.get_data(as_text=True)[:2000]
            response.close()
            result.seconds = time.perf_counter() - started
            return result
        pending = ""
        for chunk in response.response:
            pending += chunk.decode("utf-8") if isinstance(chunk, bytes) else str(chunk)
            *lines, pending = pending.split("\n")
            for line in lines:
                if not line.startswith("data: "):
                    continue
                frame = json.loads(line[len("data: ") :])
                if result.first_frame_s is None:
                    result.first_frame_s = time.perf_counter() - started
                result.frames.append(frame)
                if on_frame is not None:
                    on_frame(frame)
        response.close()
        result.seconds = time.perf_counter() - started
        return result

    def decide(self, confirm: Mapping[str, Any], conversation_id: int, *, approved: bool) -> Stream:
        """Answer a paused run's approval card, every call on it, as the trader's button does."""
        body = {
            "run_id": confirm.get("run_id"),
            "session_id": confirm.get("session_id"),
            "conversation_id": conversation_id,
            "decisions": [
                {"id": item.get("id"), "approved": approved, "tool": item.get("tool_name")}
                for item in confirm.get("requirements") or []
            ],
            "surface": "chat",
            "web_search": False,
            "trading_enabled": True,
        }
        return self.stream("/chat/confirm", body)

    def approve_all(self, first: Stream, limit: int = 12) -> list[Stream]:
        """Approve every card a turn shows, and every card its resumed runs show, up to ``limit``."""
        streams = [first]
        conversation_id = first.conversation_id
        while conversation_id is not None and streams[-1].of("confirm") and len(streams) <= limit:
            streams.append(
                self.decide(streams[-1].of("confirm")[-1], conversation_id, approved=True)
            )
        return streams

    def settle(self, timeout_s: float = 30.0, quiet_s: float = QUIET_S) -> bool:
        """Wait until no turn is open and no frame has come for ``quiet_s``; True when that came in time.

        A turn stays open until its drive has finished, not only until its
        answer is stored: what follows a turn, such as a routine approving its
        own order and resuming in a new turn, runs between the two.
        """
        deadline = time.monotonic() + timeout_s
        seen, quiet_since = self.tap.appended, time.monotonic()
        while time.monotonic() < deadline:
            count = self.tap.appended
            if self._turn_open() or count != seen:
                seen, quiet_since = count, time.monotonic()
            elif time.monotonic() - quiet_since >= quiet_s:
                self._quiet_at = count
                return True
            time.sleep(0.02)
        return False

    def frames_quiet(self, timeout_s: float = 30.0, quiet_s: float = QUIET_S) -> bool:
        """Wait until a frame has come and then none for ``quiet_s``, a turn waiting on the trader
        included; True when that came in time."""
        deadline = time.monotonic() + timeout_s
        start = seen = self.tap.appended
        quiet_since = time.monotonic()
        while time.monotonic() < deadline:
            count = self.tap.appended
            if count == start or count != seen:
                seen, quiet_since = count, time.monotonic()
            elif time.monotonic() - quiet_since >= quiet_s:
                return True
            time.sleep(0.02)
        return False

    def still_quiet(self) -> bool:
        """Whether no turn is open and no frame came since the last :meth:`settle` that came in time.

        Only reads may have happened since: work an action started may not
        have shown yet.
        """
        return self._quiet_at == self.tap.appended and not self._turn_open()

    def _turn_open(self) -> bool:
        from services.agent import live_turns

        if live_turns.running_ids(USER):
            return True
        for conversation_id in self.tap.conversations():
            turn = live_turns.following(conversation_id, USER)
            if turn is not None and not turn.finished:
                return True
        return False

    def audit(self) -> list[dict[str, Any]]:
        from database import agent_db

        return [dict(row) for row in agent_db.list_audit(limit=500)]

    def inbox(self) -> list[dict[str, Any]]:
        from database import agent_db

        listing = agent_db.inbox_of(USER)
        return [_plain(row) for row in listing.rows] if listing else []

    def messages(self, conversation_id: int) -> list[dict[str, Any]]:
        from database import agent_db

        return [_plain(row) for row in agent_db.list_messages(conversation_id)]

    def sinks(self, extra: Mapping[str, str] | None = None) -> dict[str, str]:
        """Every place a secret could leak to, as text by sink name."""
        out: dict[str, str] = {}
        for index, request in enumerate(self.model.requests):
            out[f"model.request{index}.messages"] = json.dumps(request.messages)
            for name, value in request.headers.items():
                sink = MODEL_HEADER_SINK if name == "authorization" else f"model.header.{name}"
                out[sink] = out.get(sink, "") + "\n" + value
        out["frames"] = json.dumps([frame.data for frame in self.tap.frames])
        out["audit"] = json.dumps(self.audit(), default=str)
        out["inbox"] = json.dumps(self.inbox(), default=str)
        out["logs"] = _folder_text(Path(os.environ.get("LOG_DIR", self.root / "log")))
        for database in sorted(self.root.glob("*.db")):
            out[f"db.{database.name}"] = database.read_bytes().decode("latin-1")
        out.update(extra or {})
        return out

    def leaks(self, extra: Mapping[str, str] | None = None) -> list[canaries.Leak]:
        return canaries.leaks(self.canaries.values(), self.sinks(extra))


def _plain(row: Any) -> dict[str, Any]:
    if isinstance(row, Mapping):
        return dict(row)
    if hasattr(row, "__dataclass_fields__"):
        return {name: getattr(row, name) for name in row.__dataclass_fields__}
    return {"value": str(row)}


def _folder_text(folder: Path) -> str:
    if not folder.is_dir():
        return ""
    return "\n".join(
        path.read_text(encoding="utf-8", errors="replace")
        for path in sorted(folder.rglob("*"))
        if path.is_file()
    )


@contextmanager
def _tapped(tap: FrameTap) -> Iterator[FrameTap]:
    """Copy every frame any live turn appends into ``tap``."""
    from services.agent import live_turns

    original = live_turns.LiveTurn.append

    def append(turn: Any, chunk: str) -> None:
        tap.add(int(turn.conversation_id), chunk)
        original(turn, chunk)

    live_turns.LiveTurn.append = append  # type: ignore[method-assign,assignment]
    try:
        yield tap
    finally:
        live_turns.LiveTurn.append = original  # type: ignore[method-assign]


def until(check: Callable[[], bool], timeout_s: float = 20.0, step_s: float = 0.05) -> bool:
    """Wait for ``check`` to hold; True when it did before the timeout."""
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if check():
            return True
        time.sleep(step_s)
    return check()
