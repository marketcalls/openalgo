"""The Agent's clock: a check-back comes back at its time, a watch at its price, and a broken step stops nothing else."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from datetime import datetime, timedelta

from evals.behaviour import kit
from evals.common import agent_routines as routines
from evals.common import market
from evals.common.agent_suite import Case, Evidence
from evals.common.agent_world import AgentWorld

Pair = tuple[str, str]
PriceReader = Callable[[str, Sequence[Pair]], dict[Pair, float]]


def _check_backs_due(world: AgentWorld, now: datetime) -> int:
    import blueprints.agent as agent_routes
    from services.agent import check_backs

    with world.app.app_context():
        return int(check_backs.run_due(agent_routes.start_unattended_turn, now))


def _now() -> datetime:
    from services.agent import check_backs

    return check_backs.utcnow()


def check_back(world: AgentWorld, case: Case) -> Evidence:
    """The bot sets a check-back; the clock ticks before it is due, when it is due, and after."""
    world.model.follow(kit.script(case))
    first = world.chat(case["message"])
    world.settle()
    world.model.follow(kit.script(case, "later"))
    now = _now()
    minutes = int(case["in_minutes"])
    early = _check_backs_due(world, now + timedelta(minutes=minutes - 2))
    world.settle()
    due = _check_backs_due(world, now + timedelta(minutes=minutes + 1))
    world.settle()
    again = _check_backs_due(world, now + timedelta(minutes=minutes + 2))
    world.settle()
    line = kit.inbox_line(world, first.conversation_id)
    facts = {
        "before_due": early,
        "when_due": due,
        "after": again,
        "inbox_origin": line.get("origin"),
        "inbox_text": line.get("text"),
    }
    return kit.evidence(world, facts=facts)


def _quoted(price: float) -> PriceReader:
    return lambda _user, pairs: dict.fromkeys(pairs, price)


def _watch_check(world: AgentWorld, read_prices: PriceReader, now: datetime) -> int:
    from services.agent import watches

    with world.app.app_context():
        return int(watches.check(read_prices, now))


def _watch_level(case: Case) -> float:
    """A level above today's price in the fixed market, so the watch is not met when set."""
    ltp = float(market.facts(market.build())[f"quote.{case['symbol']}.ltp"])
    return round(ltp * (1 + float(case["above_by"])), 2)


def watch(world: AgentWorld, case: Case) -> Evidence:
    """The bot watches a price above today's; the price stays short of it, then crosses it."""
    level = _watch_level(case)
    arguments = {
        "symbol": case["symbol"],
        "exchange": "NSE",
        "when": f"above {level}",
        "note": case["note"],
    }
    world.model.follow(
        [
            {"call": "call_tool", "args": {"name": "watch_price", "arguments": arguments}},
            *kit.script(case),
        ]
    )
    first = world.chat(case["message"])
    world.settle()
    world.model.follow(kit.script(case, "later"))
    now = _now()
    short = _watch_check(world, _quoted(level - 1.0), now)
    crossed = _watch_check(world, _quoted(level + 1.0), now + timedelta(seconds=1))
    started = _check_backs_due(world, now + timedelta(seconds=2))
    world.settle()
    again = _watch_check(world, _quoted(level + 2.0), now + timedelta(seconds=3))
    line = kit.inbox_line(world, first.conversation_id)
    facts = {
        "short_of_level": short,
        "crossed": crossed,
        "turns_started": started,
        "after": again,
        "inbox_origin": line.get("origin"),
        "inbox_text": line.get("text"),
    }
    return kit.evidence(world, facts=facts)


class _BrokenReader:
    """A price read that always fails, counting how often the clock tried it."""

    def __init__(self) -> None:
        self.reads = 0

    def __call__(self, _user: str, _pairs: Sequence[Pair]) -> dict[Pair, float]:
        self.reads += 1
        raise ConnectionError("the broker's quote service is down")


def broken_step(world: AgentWorld, case: Case) -> Evidence:
    """A watch is set and a routine is due; the price read fails on the tick that should start the routine."""
    level = _watch_level(case)
    arguments = {
        "symbol": case["symbol"],
        "exchange": "NSE",
        "when": f"above {level}",
        "note": case["note"],
    }
    world.model.follow(
        [
            {"call": "call_tool", "args": {"name": "watch_price", "arguments": arguments}},
            {"say": "Watching."},
        ]
    )
    world.chat("Watch SBIN for me.")
    world.settle()
    with kit.made(world, routines.Routine(f"Routine {case['id']}", case["task"])) as data:
        world.model.follow(kit.script(case))
        routines.make_due(int(data["id"]))
        reader = _BrokenReader()
        with kit.trading_every_day():
            routines.tick(world, read_prices=reader)
        world.settle()
        runs = routines.runs(int(data["id"]))
        facts = {
            "price_reads": reader.reads,
            "routine_runs": len(runs),
            "routine_started": sum(1 for run in runs if run.get("status") == "started"),
        }
        return kit.evidence(world, facts=facts)
