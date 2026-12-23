"""Two contracts whose stops fire while a trader does whatever they like, at random.

Each price reaches its stop before, during or after the trader closes. They press
once or twice, buy more at any moment, change the stop while something closes, and
close again, with slow, refused and unclear answers and a position book that is up
to a minute late. Only an order without a clear answer may be closed twice, or be
open without its stop, and whatever is open without one is told. The harness is in
``scalping_desk``.
"""

from __future__ import annotations

import random
from dataclasses import dataclass
from typing import NamedTuple

import pytest
from scalping_desk import FREEZE, LOT, Exchange, Presses

import blueprints.scalping as scalping
from database import scalping_db

pytest_plugins = ["scalping_desk"]

ANSWERS = ["fill"] * 5 + ["refused", "refused_200", "no_route"]
UNCLEAR = ["lost", "lost_resting", "gateway"]
WAITS = ["", "", "", "@1", "@5", "@15"]
#: How a message says that something is open and nothing protects it.
NO_STOP = ("no stop", "without a stop", "could not be read after that", "on the other side")
#: A trader whose stop is gone closes for this long whatever the book shows, and
#: later only what it shows rightly. That is the limit of every release.
CARELESS_SEC = 2.8


class Run(NamedTuple):
    """What one random run came to."""

    #: More at the exchange than was open.
    over: int
    #: The longest an open part stayed beyond its stop with nothing on its way for
    #: it, in seconds. Once the trader has removed the stop that is their choice.
    bare: float
    #: How many orders got no clear answer.
    unclear: int
    #: What is open at the end without the stop the trader has set for it, and unsaid.
    silent: int


@dataclass
class Contract:
    """One of the two, and what the trader sees of it."""

    exchange: Exchange
    falls_at: float
    row: int
    has_stop: bool = True
    heard: int = 0
    closed_at: float = 0.0
    was_closing: bool = False
    bare: float = 0.0
    longest: float = 0.0


class Trader:
    """Presses, buys more, changes stops and presses again."""

    def __init__(self, desk, chance: random.Random, contracts: list[Contract]) -> None:
        self.desk = desk
        self.chance = chance
        self.contracts = contracts
        self.presses = Presses(desk)

    def is_closing(self, contract: Contract) -> bool:
        symbol = contract.exchange.leg["symbol"]
        return any(symbol in str(key) for key in self.desk.monitor._exit_inflight)

    def is_watched(self, contract: Contract) -> bool:
        symbol = contract.exchange.leg["symbol"]
        return any(symbol in key for key in self.desk.monitor._states)

    def is_silent(self, contract: Contract) -> bool:
        """Whether the stop has gone since it was last seen, and no message said so."""
        said = self.desk.shown[contract.heard :]
        texts = [
            notice["message"] for notice in said if contract.exchange.leg["symbol"] in str(notice)
        ]
        is_told = any(words in text for text in texts for words in NO_STOP)
        return contract.has_stop and not self.is_watched(contract) and not is_told

    def would_press(self, contract: Contract) -> bool:
        exchange = contract.exchange
        is_careless = self.desk.clock.now - contract.closed_at < CARELESS_SEC
        is_right = exchange.shown() == exchange.left()
        is_pressed = contract.exchange.leg["symbol"] in str(self.desk.monitor._closing)
        return is_right or is_careless or is_pressed or self.is_watched(contract)

    def cause_trouble(self) -> None:
        """The book hangs or fails from now on, for a while."""
        clock, exchange = self.desk.clock, self.desk.exchange
        trouble = self.chance.choice(["", "", "hangs", "fails"])
        if trouble == "hangs":
            exchange.reads_hang_until = clock.now + self.chance.choice([3, 30, 240])
        elif trouble == "fails":
            exchange.position_answer = lambda: (False, {"status": "error", "message": "no"}, 500)
            clock.at(self.chance.random() * 20, lambda: setattr(exchange, "position_answer", None))

    def press(self) -> None:
        chance = self.chance
        contract = chance.choice(self.contracts)
        what = chance.choice(["row", "all", "remove"])
        closes = self.contracts if what == "all" or not contract.row else [contract]
        if not all(self.would_press(one) for one in closes):
            return
        self.cause_trouble()
        sent = [one.exchange.may_close() for one in closes]
        if what == "remove":
            contract.has_stop = False
            self.desk.request(scalping.delete_sl, dict(contract.exchange.leg))
        elif len(closes) > 1 or not contract.row:
            self.presses.close_all()
        else:
            self.presses.close_row(contract.row, contract.exchange.leg)
        for one, before in zip(closes, sent, strict=True):
            one.row = one.exchange.shown()
            if what != "remove" and one.exchange.may_close() > before:
                one.closed_at = self.desk.clock.now
        if chance.random() < 0.4:
            self.desk.clock.at(0.2 + chance.random() * 1.8, lambda: self.buy(contract))

    def buy(self, contract: Contract) -> None:
        """More of it with the Buy key, whatever is going on."""
        exchange = contract.exchange
        had_stop = self.is_watched(contract)
        quantity = scalping.MAX_LOTS * LOT
        order = {**exchange.leg, "action": "BUY", "quantity": quantity}
        knows = exchange.left() <= 0 or not self.is_silent(contract)
        row = contract.row
        body, _code = self.desk.request(scalping.order, order)
        assert body["status"] == "success", body
        if contract.row == row:
            contract.row += quantity
        if not had_stop and knows:
            contract.has_stop = False
            if self.chance.random() < 0.5:
                self.save_stop(contract)
        self.desk.clock.at(self.chance.random() * 0.8, self.press)

    def save_stop(self, contract: Contract) -> None:
        """Set a stop, or a new level. With a late book only while something closes, because a
        new stop goes by the book. That is the limit of every release."""
        exchange = contract.exchange
        is_pressed = exchange.leg["symbol"] in str(self.desk.monitor._closing)
        is_going = is_pressed or self.is_closing(contract)
        if exchange.left() > 0 and (exchange.position_lag == 0 or is_going):
            self.desk.save_stop(self.chance.choice([4.0, 5.0, 6.0]), exchange)
            contract.has_stop = True

    def change_stop(self) -> None:
        """Remove a stop or save one, mostly while something closes."""
        contract = self.chance.choice(self.contracts)
        if self.chance.random() < 0.5:
            contract.has_stop = False
            self.desk.request(scalping.delete_sl, dict(contract.exchange.leg))
        else:
            self.save_stop(contract)

    def look(self, now: float) -> None:
        """What the row shows, and how long nothing went out for what is open."""
        for contract in self.contracts:
            exchange = contract.exchange
            if self.is_watched(contract):
                contract.heard = len(self.desk.shown)
            is_closing = self.is_closing(contract)
            if contract.was_closing and not is_closing:
                contract.closed_at = self.desk.clock.now
            contract.was_closing = is_closing
            if not is_closing:
                contract.row = exchange.shown()
            is_open = exchange.may_close() < exchange.opened and not exchange.is_busy
            is_bare = is_open and contract.has_stop and now >= contract.falls_at
            contract.bare = contract.bare + 0.1 if is_bare else 0.0
            contract.longest = max(contract.longest, contract.bare)


def one_run(desk, seed: int, horizon: int = 90) -> Run:
    chance = random.Random(seed)
    answers = ANSWERS + (UNCLEAR if seed % 2 else [])
    lag = float(chance.choice([0, 0, 0.5, 2, 8, 60]))
    clock, start = desk.clock, desk.clock.now
    scripts = [[chance.choice(answers) + chance.choice(WAITS) for _ in range(20)] for _ in "12"]
    opened = [FREEZE * chance.choice([1, 2, 3, 5]) for _ in "12"]
    scalping_db.track_symbol(**desk.exchange.leg, mode="live")
    contracts = []
    for hold, quantity, script in zip((desk.open, desk.open_second), opened, scripts, strict=True):
        falls_at = chance.choice([0.0, chance.random() * 5, chance.random() * 25])
        contracts.append(Contract(hold(quantity, list(script)), falls_at, quantity))
    trader = Trader(desk, chance, contracts)
    for contract in contracts:
        contract.exchange.position_lag = lag
        contract.exchange.entry_takes = chance.choice([0, 0, 0, 0.5, 4])
        for _ in range(chance.choice([0, 0, 1, 2])):
            moment = chance.random() * chance.choice([2, contract.falls_at + 2, 25])
            clock.at(moment, lambda c=contract: trader.buy(c))
    for _ in range(chance.choice([1, 1, 2, 3])):
        moment = chance.random() * chance.choice([1, 4, 20])
        clock.at(moment, trader.press)
        if chance.random() < 0.4:
            clock.at(moment + chance.choice([0.05, 0.2, 0.5, 1, 2, 2.9]), trader.press)
        for _ in range(chance.choice([0, 0, 1, 2])):
            clock.at(moment + chance.random() * 3, trader.change_stop)
    for tenth in range(horizon * 10):
        now = tenth / 10
        for contract in contracts:
            price = 90.0 if now >= contract.falls_at else 99.0
            clock.at(now, lambda c=contract, p=price: desk.tick(p, c.exchange.leg))
        clock.at(now + 0.05, lambda: trader.look(clock.now - start))
    clock.run(horizon)
    # What was sent last is looked at once more when it had time to fill.
    clock.run(20)
    unclear = 0
    for contract, script in zip(contracts, scripts, strict=True):
        used = script[: len(script) - len(contract.exchange.script)]
        unclear += sum(answer.partition("@")[0] in UNCLEAR for answer in used)
        contract.exchange.faults.clear()
    over = max(max(0, c.exchange.may_close() - c.exchange.opened) for c in contracts)
    silent = sum(
        max(0, contract.exchange.opened - contract.exchange.may_close())
        for contract in contracts
        if trader.is_silent(contract)
    )
    bare = round(max(contract.longest for contract in contracts), 1)
    return Run(over, bare, unclear, silent)


@pytest.mark.parametrize("seed", range(300))
def test_whatever_the_trader_does_only_an_unclear_order_can_close_a_part_twice(desk, seed) -> None:
    run = one_run(desk, seed)
    assert run.over <= FREEZE * run.unclear
    assert run.silent == 0
    assert desk.monitor._closing == {}
