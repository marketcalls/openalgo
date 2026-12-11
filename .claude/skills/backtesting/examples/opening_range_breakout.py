"""Opening range breakout, intraday: buy a 5-minute close above the 09:15 to 09:30 range, stop at its low, square off at 15:10."""

import openalgo.backtest as bt


class OpeningRangeBreakout(bt.Strategy):
    symbol, exchange, interval = "SBIN", "NSE", "5m"
    product = "MIS"
    square_off = "15:10"

    def init(self):
        self.traded_today = True
        self.range_high = 0.0
        self.range_low = 0.0

    def on_bar(self, bar):
        clock = bar.time.strftime("%H:%M")  # when this bar opened, IST
        if clock == "09:25":  # the third bar closes at 09:30: the range is complete
            self.range_high = max(self.high[-3:])
            self.range_low = min(self.low[-3:])
            self.traded_today = False
        elif (
            clock > "09:25" and clock < "14:30" and self.position.is_flat and not self.traded_today
        ):
            if bar.close > self.range_high:
                self.buy(size=bt.size.percent(95), stop=bt.points(bar.close - self.range_low))
                self.traded_today = True
