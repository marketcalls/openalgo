"""Per-strategy REST credentials. Never infer execution mode from a strategy name."""

import hashlib
import hmac
import json
import secrets
from contextvars import ContextVar
from pathlib import Path

from flask import Blueprint

from utils.real_threading import carry_across_hub

CONFIG_FILE = Path("strategies") / "strategy_configs.json"
PREFIX = "oa-strategy."
MODES = ("default", "sandbox", "live")
execution_mode: ContextVar[str | None] = ContextVar("strategy_execution_mode", default=None)
carry_across_hub(execution_mode)

# Only synchronous trading paths that consult get_analyze_mode and data APIs.
# In particular, never unwrap a key for account toggles or deferred workflows.
_ALLOWED = frozenset(
    """
placeorder placesmartorder modifyorder cancelorder closeposition cancelallorder
basketorder splitorder optionsorder optionsmultiorder orderstatus openposition
funds orderbook tradebook positionbook holdings quotes multiquotes history depth
optionchain intervals ticker symbol search expiry optionsymbol optiongreeks
multioptiongreeks syntheticfuture ping margin charges instruments market/holidays
market/timings placegttorder modifygttorder cancelgttorder gttorderbook
""".split()
)


def mode_fields(mode: str) -> dict[str, str]:
    if mode not in MODES:
        raise ValueError("Invalid execution mode")
    return {"execution_mode": mode, "mode_revision": secrets.token_hex(16)}


def scoped_key(strategy_id: str, config: dict[str, str], key: str | None) -> str:
    mode = config["execution_mode"]
    if mode not in ("sandbox", "live") or not key or not config.get("mode_revision"):
        raise ValueError("Missing strategy credentials or invalid execution mode")
    payload = json.dumps(["hosted-v1", strategy_id, mode, config["mode_revision"]])
    signature = hmac.new(key.encode(), payload.encode(), hashlib.sha256).hexdigest()
    return f"{PREFIX}{strategy_id}.{signature}"


def resolve_key(value: str) -> tuple[str, str]:
    from database.auth_db import get_api_key_for_tradingview

    strategy_id, _ = value.removeprefix(PREFIX).rsplit(".", 1)
    # Read the atomic snapshot, including after worker restart. A stale token
    # cannot be reinterpreted as the new mode, even after switching back.
    config = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))[strategy_id]
    key = get_api_key_for_tradingview(config["user_id"])
    expected = scoped_key(strategy_id, config, key)
    if not hmac.compare_digest(value.encode(), expected.encode()):
        raise ValueError("Invalid strategy credential")
    return key, config["execution_mode"]


def sandbox_configured() -> bool:
    try:
        configs = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
        return any(c.get("execution_mode") == "sandbox" for c in configs.values())
    except FileNotFoundError:
        return False
    except (OSError, ValueError, AttributeError):
        # A transient read failure must not stop existing sandbox orders.
        return True


def ensure_sandbox() -> None:
    from sandbox.execution_thread import start_execution_engine
    from sandbox.squareoff_thread import start_squareoff_scheduler
    from services.analyzer_service import mode_transition

    with mode_transition():
        if not start_execution_engine()[0] or not start_squareoff_scheduler()[0]:
            raise RuntimeError("Sandbox unavailable")


def register_strategy_modes(blueprint: Blueprint) -> None:
    from flask import request
    from werkzeug.datastructures import ImmutableMultiDict

    @blueprint.before_request
    def bind_strategy_mode() -> tuple[dict[str, str], int] | None:
        data = request.args if request.method == "GET" else request.get_json(silent=True)
        if not isinstance(data, dict):
            return None
        value = data.get("apikey")
        if not isinstance(value, str) or not value.startswith(PREFIX):
            return None
        if request.path.removeprefix("/api/v1/").rstrip("/") not in _ALLOWED:
            return {"status": "error", "message": "Unsupported strategy API"}, 403
        try:
            key, mode = resolve_key(value)
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            return {"status": "error", "message": "Invalid strategy credential"}, 403
        if mode == "sandbox":
            try:
                ensure_sandbox()
            except (RuntimeError, OSError):
                return {"status": "error", "message": "Sandbox unavailable"}, 503
        request.environ["openalgo.mode_token"] = execution_mode.set(mode)
        if request.method == "GET":
            args = request.args.copy()
            args["apikey"] = key
            request.args = ImmutableMultiDict(args)
        else:
            data["apikey"] = key
        return None

    @blueprint.teardown_request
    def reset_strategy_mode(error: BaseException | None) -> None:
        token = request.environ.pop("openalgo.mode_token", None)
        if token is not None:
            execution_mode.reset(token)
