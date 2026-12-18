"""Supertrend long only: hold SBIN while Supertrend(10, 3) says uptrend, with 95 percent of equity."""

import openalgo.backtest as bt
from openalgo import ta


class SupertrendLong(bt.Strategy):
    symbol, exchange, interval = "SBIN", "NSE", "D"
    period = 10
    multiplier = 3

    def init(self):
        self.line, self.direction = self.I(
            ta.supertrend, self.high, self.low, self.close, self.period, self.multiplier
        )

    def on_bar(self, bar):
        uptrend = self.direction[-1] < 0  # ta.supertrend: -1 is an uptrend, 1 a downtrend
        if self.position.is_flat and uptrend:
            self.buy(size=bt.size.percent(95))
        elif self.position.is_long and not uptrend:
            self.exit()
