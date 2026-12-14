"""Donchian breakout sized with bt.size.percent: half the equity on a close above the 20-day high, out below the 10-day low."""

import openalgo.backtest as bt
from openalgo import ta

ENTRY_DAYS = 20
EXIT_DAYS = 10


class DonchianPercentSize(bt.Strategy):
    symbol, exchange, interval = "SBIN", "NSE", "D"
    size = bt.size.percent(50)  # every buy without its own size uses 50 percent of equity

    def init(self):
        self.upper, self.middle, self.lower = self.I(ta.donchian, self.high, self.low, ENTRY_DAYS)
        self.exit_upper, self.exit_middle, self.exit_lower = self.I(
            ta.donchian, self.high, self.low, EXIT_DAYS
        )

    def on_bar(self, bar):
        if self.position.is_flat and bar.close > self.upper[-2]:
            self.buy()
        elif self.position.is_long and bar.close < self.exit_lower[-2]:
            self.exit()
