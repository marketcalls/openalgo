"""RSI mean reversion: buy when RSI(14) closes below 30 above the 200-day SMA, sell when it closes above 55."""

import openalgo.backtest as bt
from openalgo import ta


class RsiMeanReversion(bt.Strategy):
    symbol, exchange, interval = "SBIN", "NSE", "D"
    period = 14
    oversold = 30
    exit_level = 55
    max_hold = 15  # bars: a trade that has not recovered by then is closed

    def init(self):
        self.rsi = self.I(ta.rsi, self.close, self.period)
        self.trend = self.I(ta.sma, self.close, 200)

    def on_bar(self, bar):
        if self.position.is_flat and self.rsi[-1] < self.oversold and bar.close > self.trend[-1]:
            self.buy(size=bt.size.percent(95), stop=bt.pct(6))
        elif self.position.is_long and self.rsi[-1] > self.exit_level:
            self.exit()
