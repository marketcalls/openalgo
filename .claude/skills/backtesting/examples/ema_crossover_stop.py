"""EMA crossover with a stop: buy when EMA 20 crosses above EMA 50, exit on the cross back or a 3 percent stop."""

import openalgo.backtest as bt
from openalgo import ta


class EmaCrossoverStop(bt.Strategy):
    symbol, exchange, interval = "SBIN", "NSE", "D"
    fast = 20
    slow = 50
    stop_pct = 3

    def init(self):
        self.fast_ema = self.I(ta.ema, self.close, self.fast)
        self.slow_ema = self.I(ta.ema, self.close, self.slow)

    def on_bar(self, bar):
        if self.position.is_flat and self.fast_ema.crossed_above(self.slow_ema):
            self.buy(size=bt.size.percent(95), stop=bt.pct(self.stop_pct))
        elif self.position.is_long and self.fast_ema.crossed_below(self.slow_ema):
            self.exit()
