"""A scratch world for a suite: every database, log, vault and key in a folder of its own, its own ports, no network.

:func:`prepare` must run before any OpenAlgo module is imported, because the
database modules read their URLs, the log folder and the pepper at import, and
the websocket proxy and the cache invalidation publisher read their ports.
The worker sets the environment part (:func:`scratch_environment`) before it
imports a suite, so a suite that forgets still writes nothing of the
operator's and publishes nothing onto a running OpenAlgo's bus.
"""

from __future__ import annotations

import ipaddress
import os
import secrets
import socket
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from utils.isolated_ports import isolate

_DATABASES = (
    ("DATABASE_URL", "openalgo.db"),
    ("SANDBOX_DATABASE_URL", "sandbox.db"),
    ("LOGS_DATABASE_URL", "logs.db"),
    ("LATENCY_DATABASE_URL", "latency.db"),
    ("HEALTH_DATABASE_URL", "health.db"),
)


BROKER_KEYS = (
    "BROKER_API_KEY",
    "BROKER_API_SECRET",
    "BROKER_API_KEY_MARKET",
    "BROKER_API_SECRET_MARKET",
)


def scratch_environment(root: Path) -> dict[str, str]:
    """Point every database, the log folder, the agent vault, the OAuth signing keys and the keys into ``root``.

    Every port and bus address goes to a fresh loopback port of this world's
    own (:func:`utils.isolated_ports.isolate`), so nothing it publishes or
    calls reaches an OpenAlgo running on this computer, whatever the
    environment it started with says. Returns those addresses; every child
    process the suite starts inherits them.

    The world's broker is a fake, so broker keys a parent process left in the
    environment are dropped and the always-on broker order feed is off: a
    signed-in broker would otherwise dial its real order-update socket.

    Sets environment variables and switches ``.env`` loading off, and imports
    nothing that reads OpenAlgo's settings, so it is safe to call first in a
    fresh process. It must come before the first OpenAlgo import: a module
    that imported ``load_dotenv`` earlier keeps the real one.
    """
    _no_dotenv()
    root.mkdir(parents=True, exist_ok=True)
    for name, file in _DATABASES:
        os.environ[name] = f"sqlite:///{(root / file).as_posix()}"
    os.environ["HISTORIFY_DATABASE_PATH"] = str(root / "historify.duckdb")
    os.environ["LOG_DIR"] = str(root / "log")
    os.environ["AGENT_VAULT_STORE"] = "file"
    os.environ["AGENT_VAULT_DIR"] = str(root / "vault")
    os.environ["MCP_OAUTH_KEYS_DIR"] = str(root / "oauth-keys")
    os.environ["API_KEY_PEPPER"] = secrets.token_hex(32)
    os.environ["APP_KEY"] = secrets.token_hex(32)
    os.environ["FERNET_SALT"] = secrets.token_hex(16)
    os.environ["LITELLM_LOG"] = "ERROR"
    os.environ["LITELLM_LOCAL_MODEL_COST_MAP"] = "True"
    os.environ["ORDER_UPDATES_ENABLED"] = "FALSE"
    for name in BROKER_KEYS:
        os.environ.pop(name, None)
    return isolate()


def _no_dotenv() -> None:
    """Keep the operator's ``.env`` unread: ``utils/config.py`` loads it with override at import."""
    import dotenv

    dotenv.load_dotenv = lambda *args, **kwargs: False
    dotenv.main.load_dotenv = dotenv.load_dotenv


def _no_broker_env_file(root: Path) -> None:
    import utils.broker_keys as broker_keys

    broker_keys.env_file_path = lambda: root / "no-env-file"
    broker_keys._STARTUP_VALUES = dict.fromkeys(broker_keys.ENV_VARS.values())


@dataclass
class NetworkGuard:
    """Refuses every connection and name lookup that leaves this computer, and records each.

    Loopback stays open, because the fakes a suite serves (a scripted model, a
    fake connector) listen there. So does a lookup of this computer's own name,
    which the operating system answers itself.
    """

    blocked: list[str] = field(default_factory=list)
    _lock: Any = field(default_factory=threading.Lock)

    def refuse(self, what: str) -> None:
        with self._lock:
            self.blocked.append(what)


def _is_local(host: Any) -> bool:
    if not isinstance(host, str):
        return True
    if host.lower() in ("localhost", "", socket.gethostname().lower()):
        return True
    try:
        return ipaddress.ip_address(host.split("%", 1)[0]).is_loopback
    except ValueError:
        return False


def _guarded_connect(original: Callable[..., Any], guard: NetworkGuard) -> Callable[..., Any]:
    def connect(self: socket.socket, address: Any) -> Any:
        if self.family in (socket.AF_INET, socket.AF_INET6) and not _is_local(address[0]):
            guard.refuse(f"connect {address[0]}:{address[1]}")
            raise OSError(f"evals: the network is closed ({address[0]})")
        return original(self, address)

    return connect


def _guarded_lookup(original: Callable[..., Any], guard: NetworkGuard) -> Callable[..., Any]:
    def getaddrinfo(host: Any, *args: Any, **kwargs: Any) -> Any:
        name = host.decode() if isinstance(host, bytes) else host
        if not _is_local(name) and not _is_ip(name):
            guard.refuse(f"lookup {name}")
            raise socket.gaierror(socket.EAI_NONAME, f"evals: the network is closed ({name})")
        return original(host, *args, **kwargs)

    return getaddrinfo


def _is_ip(host: Any) -> bool:
    try:
        ipaddress.ip_address(str(host).split("%", 1)[0])
    except ValueError:
        return False
    return True


_GUARD: NetworkGuard | None = None


def close_network() -> NetworkGuard:
    """Close the network to everything but loopback for the rest of this process."""
    global _GUARD
    if _GUARD is None:
        _GUARD = NetworkGuard()
        socket.socket.connect = _guarded_connect(socket.socket.connect, _GUARD)  # type: ignore[method-assign]  # the guard is the point: every client in the process goes through it
        socket.socket.connect_ex = _guarded_connect(socket.socket.connect_ex, _GUARD)  # type: ignore[method-assign]  # as above
        socket.getaddrinfo = _guarded_lookup(socket.getaddrinfo, _GUARD)
    return _GUARD


def enter_child_world(root: Path, *, network: bool = False) -> NetworkGuard | None:
    """In a child process a suite started: the parent's world, ``.env`` unread, no network.

    The child inherits the parent's databases, ports, pepper and keys through
    its environment, so it must not pick new ones as :func:`prepare` would.
    Call it first, before any OpenAlgo import.
    """
    _no_dotenv()
    _no_broker_env_file(root)
    return None if network else close_network()


def prepare(root: Path, *, network: bool = False) -> NetworkGuard | None:
    """A scratch world in ``root``: its environment, no ``.env``, no broker keys file, no network.

    Returns the network guard, whose ``blocked`` list is evidence that nothing
    left the machine; None when ``network`` is True.
    """
    scratch_environment(root)
    _no_broker_env_file(root)
    return None if network else close_network()
