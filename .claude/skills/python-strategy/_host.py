"""What /python gives a strategy, reproduced for the skill's tools.

Every value here is read from the host's own source rather than restated, so
the tools cannot drift from what /python actually does:

* the resource limit bootstrap and its limits (blueprints/python_strategy.py)
* how long a strategy gets after Stop before it is killed (same file)
* the exchanges a strategy can be scheduled on (database/market_calendar_db.py)
* the exchange, product, price type and action values the REST schemas accept
  (utils/constants.py)
* the API key the host injects: the strategy owner's key from the database
* the environment, with .env over the inherited one, as the app loads it
"""

from __future__ import annotations

import ast
import importlib.util
import os
import sys
from pathlib import Path

SKILL = Path(__file__).resolve().parent
REPO = SKILL.parents[2]
BLUEPRINT = REPO / "blueprints" / "python_strategy.py"
CALENDAR = REPO / "database" / "market_calendar_db.py"
CONSTANTS = REPO / "utils" / "constants.py"
KIT = SKILL / "kit.py"
WORKSPACE = REPO / "workspace" / "execution"


def _module_constants(path: Path) -> dict[str, object]:
    """Module level NAME = <literal> assignments of a source file."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    found: dict[str, object] = {}
    for node in tree.body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1:
            target = node.targets[0]
            if isinstance(target, ast.Name):
                try:
                    found[target.id] = ast.literal_eval(node.value)
                except (ValueError, SyntaxError):
                    pass
    return found


def host_facts(env: dict[str, str] | None = None) -> dict[str, object]:
    """The host's limits, bootstrap and stop timing, from its source.

    `env` is the app's environment (strategy_env()); STRATEGY_MEMORY_LIMIT_MB
    is read from it, so a value set in .env counts as it does in the host."""
    env = strategy_env() if env is None else env
    consts = _module_constants(BLUEPRINT)
    source = BLUEPRINT.read_text(encoding="utf-8")
    # stop_strategy_process calls terminate_popen_safely(..., terminate_timeout=N, ...)
    grace = 5.0
    tree = ast.parse(source)
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Call)
            and getattr(node.func, "id", None) == "terminate_popen_safely"
        ):
            for kw in node.keywords:
                if kw.arg == "terminate_timeout" and isinstance(kw.value, ast.Constant):
                    grace = float(kw.value.value)
    return {
        "bootstrap": consts["_RLIMIT_BOOTSTRAP"],
        "memory_mb": int(env.get("STRATEGY_MEMORY_LIMIT_MB") or "1024"),
        "cpu_seconds": consts.get("STRATEGY_CPU_TIME_LIMIT_SEC", 3600),
        "nofile": consts.get("STRATEGY_NOFILE_LIMIT", 256),
        "nproc": consts.get("STRATEGY_NPROC_LIMIT", 256),
        "stop_grace_seconds": grace,
        "scripts_dir": "strategies/scripts",
    }


def host_exchanges() -> list[str]:
    return list(_module_constants(CALENDAR)["SUPPORTED_EXCHANGES"])


def order_constants() -> dict[str, set[str]]:
    """The values the REST schemas validate against, from utils/constants.py.

    The file has no imports, so it is loaded on its own, without the utils
    package or the app's environment."""
    spec = importlib.util.spec_from_file_location("_openalgo_order_constants", CONSTANTS)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return {
        "exchanges": set(module.VALID_EXCHANGES),
        "products": set(module.VALID_PRODUCT_TYPES),
        "price_types": set(module.VALID_PRICE_TYPES),
        "actions": set(module.VALID_ACTIONS),
    }


def dotenv_values() -> dict[str, str]:
    from dotenv import dotenv_values as read

    path = REPO / ".env"
    return {k: v for k, v in read(path).items() if v is not None} if path.exists() else {}


def api_key(env: dict[str, str]) -> str | None:
    """The key /python would inject.

    start_strategy_process sets OPENALGO_API_KEY to
    get_api_key_for_tradingview(<the user who uploaded the strategy>), over any
    value inherited from the environment, and keeps the inherited one only when
    that user has no key. It does not depend on a broker session. A deployment
    has one user, so the uploader is the one user with a key; with none, or
    several, the inherited OPENALGO_API_KEY is used."""
    inherited = env.get("OPENALGO_API_KEY") or None
    cwd = os.getcwd()
    saved = {k: os.environ.get(k) for k in env}
    try:
        os.chdir(REPO)
        os.environ.update(env)
        if str(REPO) not in sys.path:
            sys.path.insert(0, str(REPO))
        import logging

        logging.disable(logging.CRITICAL)
        try:
            from database.auth_db import ApiKeys, get_api_key_for_tradingview

            owners = {row.user_id for row in ApiKeys.query.all() if row.api_key_encrypted}
            if len(owners) != 1:
                return inherited
            return get_api_key_for_tradingview(owners.pop()) or inherited
        finally:
            logging.disable(logging.NOTSET)
    except Exception:
        return inherited
    finally:
        os.chdir(cwd)
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def strategy_env(extra: dict[str, str] | None = None) -> dict[str, str]:
    """The environment a /python strategy starts with: the app's own
    environment and the injected variables. The app loads .env with
    override=True (utils/env_check.py), so .env wins over the inherited
    environment here too. `extra` overrides last."""
    env = {**os.environ, **dotenv_values()}
    key = api_key(env)
    if key:
        env["OPENALGO_API_KEY"] = key
    env.setdefault("OPENALGO_HOST", "http://127.0.0.1:5000")
    env.update(extra or {})
    return env


def rest_host(env: dict[str, str]) -> str:
    return (
        (env.get("HOST_SERVER") or env.get("OPENALGO_HOST") or "http://127.0.0.1:5000")
        .strip()
        .rstrip("/")
    )


def load_strategy(path: Path):
    """Import a strategy file as a module without running it."""
    if str(REPO) not in sys.path:
        sys.path.append(str(REPO))
    spec = importlib.util.spec_from_file_location(f"strategy_{path.stem}", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def workspace_folder(path: Path) -> Path:
    """Where a tool writes its output for this strategy: beside the file."""
    return path.resolve().parent
