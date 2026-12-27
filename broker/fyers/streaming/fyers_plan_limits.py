"""Fyers market data WebSocket limits per API plan, and the per-user budget.

Fyers caps how many symbols one user may stream on the Data Socket, across
all of that user's connections together: 100 on Standard and 5,000 on Prime
(Fyers Plans & Limits). The numbers live in ``broker/fyers/fyers_ws_limits.toml``
and the profile is chosen from the plan the trader saved on Broker
Configuration (``rate_limiter.current_plan``, Standard when unset or unknown).

The budget is checked when a symbol is subscribed, before anything is queued
for the wire, so a symbol past the total gets an error answer instead of a
success for a symbol that never streams. Symbols are kept first come, first
kept; nothing already subscribed is ever evicted, a plan downgrade included.

Fyers has no unsubscribe frame in this feed, so an unsubscribed symbol stays
counted at Fyers until its socket closes. The budget counts it too
("lingering") until the adapter drops that socket.

The shared websocket ConnectionPool has a capacity check of its own that runs
before the adapter is called. It is sized above anything the budget can admit
(``FyersWebSocketAdapter.pool_limits``), so the budget's refusal, naming the
plan and the counts, is the one a trader sees; ``per_connection_cap`` stays
the plan's own limit.
"""

from __future__ import annotations

import math
import threading
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from broker.fyers.api import rate_limiter
from utils.logging import get_logger

logger = get_logger(__name__)

CONFIG_PATH = Path(__file__).resolve().parent.parent / "fyers_ws_limits.toml"
SCHEMA_VERSION = 1

_PLAN_KEYS = frozenset({"total_symbols", "max_connections", "tbt"})
_TBT_KEYS = frozenset({"max_connections", "symbols_per_connection"})
_TOP_KEYS = frozenset({"schema_version"})

# How many refused symbols the burst summary names before "(+N more)".
_SUMMARY_NAMES = 20


class FyersLimitsConfigError(ValueError):
    """The limits file is missing or does not pass validation."""


@dataclass(frozen=True)
class TbtLimits:
    """Limits of the 50-level depth (TBT) socket."""

    max_connections: int
    symbols_per_connection: int


@dataclass(frozen=True)
class PlanProfile:
    """The Data Socket limits of one Fyers plan."""

    plan: str
    total_symbols: int
    max_connections: int
    tbt: TbtLimits | None

    @property
    def per_connection_cap(self) -> int:
        """The most symbols one connection carries: the total spread evenly, rounded up."""
        return math.ceil(self.total_symbols / self.max_connections)

    def per_connection_caps(self) -> list[int]:
        """Each connection's share of the total; the first ones take the remainder."""
        base, remainder = divmod(self.total_symbols, self.max_connections)
        return [base + 1 if index < remainder else base for index in range(self.max_connections)]

    @property
    def display_name(self) -> str:
        """The plan as the trader sees it on Broker Configuration."""
        return self.plan.capitalize()


def _whole_number(value: object, where: str, path: Path) -> int:
    # bool is an int in Python; a TOML true is not a count.
    if isinstance(value, bool) or not isinstance(value, int):
        raise FyersLimitsConfigError(f"{path}: {where} must be a whole number, found {value!r}")
    if value < 1:
        raise FyersLimitsConfigError(f"{path}: {where} must be 1 or more, found {value}")
    return value


def _unknown_keys(
    table: dict[str, object], allowed: frozenset[str], where: str, path: Path
) -> None:
    unknown = sorted(set(table) - allowed)
    if unknown:
        raise FyersLimitsConfigError(f"{path}: unknown key {where}{unknown[0]}")


def _parse_tbt(raw: object, plan: str, path: Path) -> TbtLimits | None:
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise FyersLimitsConfigError(f"{path}: [{plan}.tbt] must be a table")
    _unknown_keys(raw, _TBT_KEYS, f"{plan}.tbt.", path)
    for key in sorted(_TBT_KEYS):
        if key not in raw:
            raise FyersLimitsConfigError(f"{path}: {plan}.tbt.{key} is missing")
    return TbtLimits(
        max_connections=_whole_number(raw["max_connections"], f"{plan}.tbt.max_connections", path),
        symbols_per_connection=_whole_number(
            raw["symbols_per_connection"], f"{plan}.tbt.symbols_per_connection", path
        ),
    )


def _parse_plan(plan: str, raw: object, path: Path) -> PlanProfile:
    if not isinstance(raw, dict):
        raise FyersLimitsConfigError(f"{path}: [{plan}] must be a table")
    _unknown_keys(raw, _PLAN_KEYS, f"{plan}.", path)
    for key in ("total_symbols", "max_connections"):
        if key not in raw:
            raise FyersLimitsConfigError(f"{path}: {plan}.{key} is missing")
    total = _whole_number(raw["total_symbols"], f"{plan}.total_symbols", path)
    connections = _whole_number(raw["max_connections"], f"{plan}.max_connections", path)
    if connections > total:
        raise FyersLimitsConfigError(
            f"{path}: {plan}.max_connections ({connections}) is more than "
            f"{plan}.total_symbols ({total})"
        )
    return PlanProfile(
        plan=plan,
        total_symbols=total,
        max_connections=connections,
        tbt=_parse_tbt(raw.get("tbt"), plan, path),
    )


def parse_profiles(document: dict[str, object], path: Path) -> dict[str, PlanProfile]:
    """Validate a parsed limits document and build one profile per plan.

    Raises:
        FyersLimitsConfigError: Naming the file and the key at fault.
    """
    version = document.get("schema_version")
    if isinstance(version, bool) or version != SCHEMA_VERSION:
        raise FyersLimitsConfigError(
            f"{path}: schema_version must be {SCHEMA_VERSION}, found {version!r}"
        )
    plans = set(rate_limiter.LIMITS)
    _unknown_keys(document, _TOP_KEYS | plans, "", path)
    for plan in sorted(plans):
        if plan not in document:
            raise FyersLimitsConfigError(f"{path}: the [{plan}] table is missing")
    return {plan: _parse_plan(plan, document[plan], path) for plan in sorted(plans)}


_profiles_lock = threading.Lock()
_profiles_cache: dict[str, PlanProfile] | None = None


def load_profiles(path: Path | None = None) -> dict[str, PlanProfile]:
    """Read and validate the limits file; the shipped file is read once per process.

    Args:
        path: Another file to read (tests). It is never cached.

    Raises:
        FyersLimitsConfigError: The file is missing, unreadable or invalid.
    """
    global _profiles_cache
    if path is None:
        with _profiles_lock:
            if _profiles_cache is not None:
                return _profiles_cache
    target = path or CONFIG_PATH
    try:
        with target.open("rb") as handle:
            document = tomllib.load(handle)
    except FileNotFoundError as exc:
        raise FyersLimitsConfigError(f"{target}: the Fyers limits file is missing") from exc
    except OSError as exc:
        raise FyersLimitsConfigError(f"{target}: the Fyers limits file cannot be read") from exc
    except tomllib.TOMLDecodeError as exc:
        raise FyersLimitsConfigError(f"{target}: not valid TOML ({exc})") from exc
    profiles = parse_profiles(document, target)
    if path is None:
        with _profiles_lock:
            _profiles_cache = profiles
    return profiles


def forget_profiles() -> None:
    """Drop the cached file, so the next read loads it again (tests)."""
    global _profiles_cache
    with _profiles_lock:
        _profiles_cache = None


def profile_for(plan: str | None) -> PlanProfile:
    """The profile of a plan id; an unset or unknown plan gets Standard."""
    profiles = load_profiles()
    if plan in profiles:
        return profiles[plan]
    return profiles[rate_limiter.STANDARD]


def current_profile() -> PlanProfile:
    """The profile of the plan saved on Broker Configuration (re-read every 30 s)."""
    return profile_for(rate_limiter.current_plan())


@dataclass(frozen=True)
class Refusal:
    """Why a symbol was not admitted, with the counts the trader needs."""

    key: str
    profile: PlanProfile
    used: int
    active: int
    lingering: int
    connection_number: int | None = None
    first_in_burst: bool = False

    @property
    def message(self) -> str:
        """The sentence the client receives for this symbol."""
        plan = self.profile.display_name
        upgrade = (
            " or choose Prime on Broker Configuration if your Fyers API subscription is Prime"
            if self.profile.plan == rate_limiter.STANDARD
            else ""
        )
        if self.connection_number is not None:
            return (
                f"Fyers {plan} plan feed may use at most {self.profile.max_connections} "
                f"connection(s) (max_connections in fyers_ws_limits.toml) and this symbol "
                f"needed connection {self.connection_number}, so {self.key} was not "
                f"subscribed. Unsubscribe other symbols{upgrade}."
            )
        held = (
            f" ({self.active} subscribed, {self.lingering} unsubscribed but still held by "
            f"Fyers until the feed reconnects)"
            if self.lingering
            else ""
        )
        return (
            f"Fyers {plan} plan streams at most {self.profile.total_symbols} symbols per user, "
            f"all connections together. {self.used} are in use{held}, so {self.key} was not "
            f"subscribed. Unsubscribe other symbols{upgrade}."
        )

    def response(self) -> dict[str, object]:
        """The adapter's error answer for this symbol."""
        return {
            "status": "error",
            "code": "FYERS_PLAN_LIMIT",
            "message": self.message,
            "plan": self.profile.plan,
            "total_symbols": self.profile.total_symbols,
            "in_use": self.used,
            "subscribed": self.active,
            "lingering": self.lingering,
        }


@dataclass
class _BurstLog:
    refused: list[str] = field(default_factory=list)
    profile: PlanProfile | None = None


class SymbolBudget:
    """One user's Data Socket symbol count across all of their connections.

    ``held`` maps an instrument to the sockets whose consumers subscribe it;
    ``wire`` maps an instrument to the sockets that sent it since they last
    connected. An unsubscribed instrument leaves ``held`` but stays in
    ``wire``, because Fyers still counts it. The count is the union.
    """

    def __init__(self, user_id: str) -> None:
        self.user_id = user_id
        self._lock = threading.Lock()
        self._held: dict[str, set[int]] = {}
        self._wire: dict[str, set[int]] = {}
        self._sockets: list[int] = []
        self._burst = _BurstLog()
        self._last_plan: str | None = None

    def _used(self) -> int:
        return len(self._held.keys() | self._wire.keys())

    def _lingering(self) -> int:
        return len(self._wire.keys() - self._held.keys())

    def attach(self, socket_id: int) -> None:
        """Register a connection; its order decides which may carry symbols."""
        with self._lock:
            if socket_id not in self._sockets:
                self._sockets.append(socket_id)

    def counts(self) -> tuple[int, int, int]:
        """(used, subscribed, lingering) right now."""
        with self._lock:
            return self._used(), len(self._held), self._lingering()

    def admit(self, socket_id: int, key: str, profile: PlanProfile | None = None) -> Refusal | None:
        """Admit ``key`` on ``socket_id``, or say why not.

        Free when the instrument is already held or still on the wire. The
        profile is read on every call (from the saved plan unless given), so
        a plan change applies to the next subscribe.

        Returns:
            None when admitted, else the refusal with its counts.
        """
        profile = profile or current_profile()
        with self._lock:
            self._note_plan_change(profile)
            if socket_id not in self._sockets:
                self._sockets.append(socket_id)
            ordinal = self._sockets.index(socket_id)
            if key in self._held or key in self._wire:
                self._held.setdefault(key, set()).add(socket_id)
                self._wire.setdefault(key, set()).add(socket_id)
                return None
            used = self._used()
            connection_number = ordinal + 1 if ordinal >= profile.max_connections else None
            if connection_number is not None or used >= profile.total_symbols:
                refusal = Refusal(
                    key,
                    profile,
                    used,
                    len(self._held),
                    self._lingering(),
                    connection_number,
                    first_in_burst=not self._burst.refused,
                )
                self._burst.refused.append(key)
                self._burst.profile = profile
                return refusal
            self._held[key] = {socket_id}
            self._wire[key] = {socket_id}
            return None

    def _note_plan_change(self, profile: PlanProfile) -> None:
        # Called under the lock. A downgrade evicts nothing: say so once.
        previous, self._last_plan = self._last_plan, profile.plan
        used = self._used()
        if previous is not None and previous != profile.plan and used > profile.total_symbols:
            logger.warning(
                f"Fyers plan changed to {profile.display_name}, which streams at most "
                f"{profile.total_symbols} symbols per user. {used} are already in use and "
                f"keep streaming; new symbols are refused until the count is below the limit."
            )

    def let_go(self, socket_id: int, key: str) -> None:
        """No consumer on ``socket_id`` wants ``key`` any more; Fyers still counts it."""
        with self._lock:
            sockets = self._held.get(key)
            if sockets is None:
                return
            sockets.discard(socket_id)
            if not sockets:
                del self._held[key]

    def release_unsent(self, socket_id: int, key: str) -> None:
        """Undo an admit whose subscribe failed before reaching the wire."""
        with self._lock:
            for table in (self._held, self._wire):
                sockets = table.get(key)
                if sockets is None:
                    continue
                sockets.discard(socket_id)
                if not sockets:
                    del table[key]

    def socket_reset(self, socket_id: int) -> None:
        """The socket closed: Fyers forgets what it sent."""
        with self._lock:
            self._drop_socket(self._wire, socket_id)

    def socket_closed(self, socket_id: int) -> None:
        """The adapter is gone: forget its holds, its wire and its place."""
        with self._lock:
            self._drop_socket(self._wire, socket_id)
            self._drop_socket(self._held, socket_id)
            if socket_id in self._sockets:
                self._sockets.remove(socket_id)

    @staticmethod
    def _drop_socket(table: dict[str, set[int]], socket_id: int) -> None:
        for key in [k for k, sockets in table.items() if socket_id in sockets]:
            table[key].discard(socket_id)
            if not table[key]:
                del table[key]

    def has_refusals(self) -> bool:
        """Whether the current burst refused anything not yet summarised."""
        with self._lock:
            return bool(self._burst.refused)

    def drain_refused(self) -> str | None:
        """The burst's one-line summary, or None when nothing was refused."""
        with self._lock:
            burst, self._burst = self._burst, _BurstLog()
            used = self._used()
        if not burst.refused or burst.profile is None:
            return None
        names = ", ".join(burst.refused[:_SUMMARY_NAMES])
        more = len(burst.refused) - _SUMMARY_NAMES
        if more > 0:
            names += f", ... (+{more} more)"
        profile = burst.profile
        return (
            f"Fyers {profile.display_name} plan: {profile.total_symbols} symbols per user. "
            f"Kept {used} (the first requested), refused {len(burst.refused)}: {names}"
        )


_budgets_lock = threading.Lock()
_budgets: dict[str, SymbolBudget] = {}


def budget_for(user_id: str) -> SymbolBudget:
    """The one budget of ``user_id``, shared by every adapter in this process."""
    with _budgets_lock:
        budget = _budgets.get(user_id)
        if budget is None:
            budget = SymbolBudget(user_id)
            _budgets[user_id] = budget
        return budget


def forget_budgets() -> None:
    """Drop every budget (tests)."""
    with _budgets_lock:
        _budgets.clear()
