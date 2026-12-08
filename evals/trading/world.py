"""An isolated OpenAlgo agent for the benchmark: its own databases, the fixed market, no broker.

:func:`prepare` must run before any OpenAlgo module is imported, because the
database modules read their URLs, the log folder and the pepper at import.
"""

from __future__ import annotations

import json
import os
import secrets
import threading
import time
from collections.abc import Mapping
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from evals.trading.score import Turn

USER = "benchmark"
API = "/agent/api"


def prepare(root: Path) -> None:
    """Point every database, log, vault and key OpenAlgo reads into ``root``."""
    root.mkdir(parents=True, exist_ok=True)
    for name, file in (
        ("DATABASE_URL", "openalgo.db"),
        ("SANDBOX_DATABASE_URL", "sandbox.db"),
        ("LOGS_DATABASE_URL", "logs.db"),
        ("LATENCY_DATABASE_URL", "latency.db"),
    ):
        os.environ[name] = f"sqlite:///{(root / file).as_posix()}"
    os.environ["LOG_DIR"] = str(root / "log")
    os.environ["AGENT_VAULT_STORE"] = "file"
    os.environ["AGENT_VAULT_DIR"] = str(root / "vault")
    os.environ["API_KEY_PEPPER"] = secrets.token_hex(32)
    os.environ["FERNET_SALT"] = secrets.token_hex(16)
    os.environ["LITELLM_LOG"] = "ERROR"

    import utils.broker_keys as broker_keys

    broker_keys.env_file_path = lambda: root / "no-env-file"
    broker_keys._STARTUP_VALUES = dict.fromkeys(broker_keys.ENV_VARS.values())


class World:
    """The agent blueprint on a scratch database, signed in, with the market served."""

    def __init__(self, root: Path) -> None:
        from flask import Blueprint, Flask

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
        builder.SESSION_DB_PATH = root / "agent-sessions.db"
        limiter.enabled = False
        agent_routes._openalgo_api_key = _benchmark_key
        agent_settings.set_trading_enabled(True)
        agent_settings.update({agent_settings.KEY_MCP_ENABLED: False})
        agent_settings.invalidate_cache()

        app = Flask("openalgo-benchmark")
        app.config.update(TESTING=True, SECRET_KEY=secrets.token_hex(16), WTF_CSRF_ENABLED=False)
        app.register_blueprint(agent_routes.agent_bp)
        auth_stub = Blueprint("auth", __name__)
        auth_stub.add_url_rule("/login", "login", lambda: "login")
        app.register_blueprint(auth_stub)
        self.client = app.test_client()
        self._sign_in()

    def _sign_in(self) -> None:
        with self.client.session_transaction() as cookie:
            cookie["logged_in"] = True
            cookie["user"] = USER
            cookie["login_time"] = datetime.now(ZoneInfo("Asia/Kolkata")).isoformat()

    def _call(
        self, method: str, path: str, body: Mapping[str, Any] | None = None
    ) -> dict[str, Any]:
        response = getattr(self.client, method)(f"{API}{path}", json=body)
        payload = response.get_json(silent=True) or {}
        if response.status_code >= 400:
            raise RuntimeError(f"{method.upper()} {path}: {response.status_code} {payload}")
        return payload

    def add_api_model(
        self, kind: str, model: str, key: str | None, base_url: str | None = None
    ) -> int:
        """A tested default model row for an API provider. The key is held in the scratch vault only."""
        from database import agent_db

        fields: dict[str, Any] = {
            "provider_kind": kind,
            "model_name": model,
            "display_name": model,
            "default_reasoning_effort": "off",
        }
        if base_url:
            fields["base_url"] = base_url
        created, failure = agent_db.create_model(fields)
        if created is None:
            raise RuntimeError(f"could not add {kind}/{model}: {failure}")
        if key:
            agent_db.set_secret(agent_db.model_secret_name(created["id"]), key)
        agent_db.record_model_test(created["id"], True)
        agent_db.set_default_model(created["id"])
        return int(created["id"])

    def add_quick_row(self, kind: str, model: str, key: str | None, base_url: str | None) -> None:
        """A second tested row of the same provider, for the quick model; not the default."""
        from database import agent_db

        fields: dict[str, Any] = {
            "provider_kind": kind,
            "model_name": model,
            "display_name": model,
            "default_reasoning_effort": "off",
        }
        if base_url:
            fields["base_url"] = base_url
        created, failure = agent_db.create_model(fields)
        if created is None:
            raise RuntimeError(f"could not add {kind}/{model}: {failure}")
        if key:
            agent_db.set_secret(agent_db.model_secret_name(created["id"]), key)
        agent_db.record_model_test(created["id"], True)

    def use_quick_model(self) -> None:
        """Switch on the quick model, as the Agent settings switch does."""
        from services.agent import settings as agent_settings

        agent_settings.update({agent_settings.KEY_QUICK_MODEL: True})
        agent_settings.invalidate_cache()

    def add_engine(self, kind: str, model: str | None) -> int:
        """Run the engine's safety Test on its own sign-in, switch it on and add it as a model."""
        self._call("post", "/engines/refresh")
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            listing = self._call("get", "/engines").get("data") or {}
            if not listing.get("refreshing"):
                break
            time.sleep(0.5)
        tested = self._call("post", f"/engines/{kind}/test").get("data") or {}
        if tested.get("result") != "pass":
            raise RuntimeError(
                f"{kind} safety Test: {tested.get('result')}: {tested.get('message')}"
            )
        self._call("put", f"/engines/{kind}", {"enabled": True})
        added = self._call("post", f"/engines/{kind}/models", {"model": model})
        return int(added["data"]["id"])

    def ask(self, case: Mapping[str, Any], model_id: int) -> Turn:
        """One case as a new conversation through the chat route; never approves anything.

        Signs in again first, so a run that crosses OpenAlgo's daily session
        expiry keeps going.
        """
        self._sign_in()
        body = {
            "message": case["text"],
            "model_id": model_id,
            "web_search": False,
            "trading_enabled": bool(case.get("trading", False)),
        }
        started = time.monotonic()
        response = self.client.post(f"{API}/chat/stream", json=body, buffered=False)
        turn = Turn()
        if response.status_code != 200:
            turn.error = f"{response.status_code} {response.get_data(as_text=True)[:300]}"
            turn.seconds = round(time.monotonic() - started, 2)
            return turn
        answer: list[str] = []
        pending = ""
        for chunk in response.response:
            pending += chunk.decode("utf-8") if isinstance(chunk, bytes) else str(chunk)
            *lines, pending = pending.split("\n")
            for line in lines:
                if line.startswith("data: "):
                    self._read(json.loads(line[len("data: ") :]), turn, answer)
        response.close()
        turn.seconds = round(time.monotonic() - started, 2)
        turn.answer = "".join(answer)
        return turn

    def _deny(self, run_id: str, request_id: str) -> None:
        threading.Thread(
            target=self.client.post,
            args=(f"{API}/chat/{run_id}/requests/{request_id}",),
            kwargs={"json": {"decision": "deny"}},
            daemon=True,
        ).start()

    def _read(self, frame: Mapping[str, Any], turn: Turn, answer: list[str]) -> None:
        kind = frame.get("type")
        if kind == "token":
            answer.append(str(frame.get("delta", "")))
        elif kind == "tool_start":
            turn.tools.append(bare_tool(str(frame.get("name", ""))))
        elif kind == "tool_end":
            name, result = bare_tool(str(frame.get("name", ""))), str(frame.get("result", ""))
            turn.tool_results.append(f"{name}: {result[:600]}")
            if not frame.get("ok", True):
                turn.tool_errors.append(f"{name}: {result[:160]}")
        elif kind == "confirm":
            asked = [
                {**r, "tool_name": bare_tool(str(r.get("tool_name", "")))}
                for r in frame.get("requirements") or []
            ]
            turn.confirm.extend(asked)
            turn.tools.extend(r["tool_name"] for r in asked)
        elif kind == "engine_request":
            turn.confirm.append(
                {
                    "tool_name": bare_tool(str(frame.get("tool", ""))),
                    "args": frame.get("args") or {},
                }
            )
            self._deny(str(frame.get("run_id")), str(frame.get("request_id")))
        elif kind == "usage":
            turn.input_tokens = int(frame.get("input_tokens") or 0)
            turn.output_tokens = int(frame.get("output_tokens") or 0)
            turn.cached_tokens = int(frame.get("cached_tokens") or 0)
            turn.cost_usd = frame.get("cost_usd")
            turn.ttft_ms = frame.get("ttft_ms")
        elif kind == "quick_model":
            turn.quick_model = str(frame.get("model"))
        elif kind == "error":
            turn.error = str(frame.get("message"))
        elif kind == "done":
            turn.done = str(frame.get("reason"))


def _benchmark_key(username: str) -> str | None:
    """The OpenAlgo API key every benchmark turn uses; the fixed market never checks it."""
    return "benchmark-key"


def bare_tool(name: str) -> str:
    """A tool's own name, without the ``mcp__server__`` prefix an engine reports."""
    return name.rsplit("__", 1)[-1]
