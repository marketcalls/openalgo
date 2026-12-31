---
name: backtesting
description: Backtest a trading strategy a trader describes in plain words. Write it as an openalgo.backtest strategy class, run it with run_backtest on the trader's own bars in a sandbox, fix it when it fails, and explain the result in plain language. Use when asked to backtest, test or check a strategy, a set of entry and exit rules or an indicator idea on past data.
---

# Backtesting a strategy

A trader describes a strategy in plain words. You write it as one
`openalgo.backtest` strategy class, run it with `run_backtest`, fix your own
error when a run fails, and explain the result. `run_backtest` fetches the
bars from Historify or the broker, runs the code in a sandbox, keeps the run
and shows the trader a result card with the code, the equity curve, the
drawdown, the years, the best and worst trades, the tearsheet and the trades
file.

## Steps

1. **Work out the settings**: symbol, exchange (NSE if not given), timeframe,
   start and end dates, capital, position size, long only or long and short,
   and the indicator settings. "Last 5 years" means from the same date 5 years
   ago up to today. When something is not given, choose a sensible default
   (Supertrend 10, 3; EMA 20 and 50; RSI 14; 10 lakh capital; 95 percent of
   equity) and say so in the summary. Ask a question only when the strategy
   cannot be tested without the answer.
2. **Check the indicators.** When you are not sure how an indicator is called
   or what it returns, call `indicator_help` with its name. It reads the
   installed `openalgo.ta`, so its signature is exact.
3. **Write the strategy and call `run_backtest`** with the whole code, the
   dates (`YYYY-MM-DD`) and the capital in rupees. The benchmark is NIFTY
   unless the trader names another index.
4. **Fix and run again.** A result with `"status": "refused"` names the lines
   the check would not run; `"status": "error"` gives the error and the
   strategy's own lines in the traceback. Fix the code and call
   `run_backtest` again with the whole strategy. After 3 failed tries, tell
   the trader what went wrong instead.
5. **Write the summary** below, from the result's numbers only.

## Strategy code rules

- Exactly these imports, and nothing else imported:

  ```python
  import openalgo.backtest as bt
  from openalgo import ta
  import math  # only when you need it
  ```

- Exactly one class that subclasses `bt.Strategy`. Module constants such as
  `PERIOD = 14` may stand above it; nothing else runs at the top level.
- No client, no `bt.backtest(...)`, no orders to a broker, no files, no
  `print` of anything the trader needs (the result carries it). The pages in
  `reference/sdk` show whole scripts with a client and a `bt.backtest` call:
  send only the imports and the class.
- No name or attribute that starts with an underscore, no `getattr`,
  `type`, `open`, `eval` or `exec`, and no `.format(...)`: use an f-string.
- No type annotations (`period: int = 10`, `def f(self) -> float`), and no
  `with`, `match`, `global`, `yield`, `async`, `:=` or decorators. Set
  attributes only on `self`, never on `ta`, `math` or a value.
- Class settings: `symbol, exchange, interval = "SBIN", "NSE", "D"`.
  One symbol of NSE or BSE. Intervals: `"D"` daily, or intraday `"1m"`,
  `"5m"`, `"15m"`, `"30m"`, `"1h"`. Daily bars trade CNC (delivery).
  Intraday bars trade MIS and are squared off before the close
  automatically; `square_off = "15:10"` sets the time.
- Put the strategy's parameters on the class, such as `period = 10`.
- `init(self)`: make every indicator with `self.I(...)`, so each bar sees only
  past values:

  ```python
  self.fast = self.I(ta.ema, self.close, 20)
  self.line, self.direction = self.I(ta.supertrend, self.high, self.low, self.close, 10, 3)
  ```

  Price series: `self.open`, `self.high`, `self.low`, `self.close`,
  `self.volume`. Keep your own state on `self`, set first in `init`.
- `on_bar(self, bar)` runs at the close of every bar. `[-1]` is the latest
  value and `[-2]` the one before. Supertrend direction: -1 is an uptrend, 1 a
  downtrend. Crossovers: `self.fast.crossed_above(self.slow)`,
  `self.rsi.crossed_below(70)`. The bar: `bar.open`, `bar.high`, `bar.low`,
  `bar.close`, `bar.volume`, and `bar.time`, its open in IST
  (`bar.time.strftime("%H:%M")`).
- Position: `self.position.is_flat`, `.is_long`, `.is_short`, `.qty`,
  `.avg_price`.
- Orders fill at the next bar's open:

  ```python
  self.buy()                                    # all the equity, less a cash buffer
  self.buy(size=bt.size.percent(95))            # 95 percent of the equity
  self.buy(qty=100)                             # a fixed number of shares
  self.buy(stop=bt.pct(5), target=bt.pct(10))   # stop-loss and target
  self.buy(stop=bt.points(12.5))                # a stop 12.5 rupees away
  self.buy(trail=bt.trail_pct(10))              # trailing stop
  self.exit()                                   # close the whole position
  self.sell()                                   # when flat: open a short (intraday only)
  ```

- Shares cannot be shorted on daily bars (no delivery shorts). A long only
  strategy uses only `buy` and `exit`.

## Worked example: Supertrend long only, 95 percent of equity

```python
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
        uptrend = self.direction[-1] < 0
        if self.position.is_flat and uptrend:
            self.buy(size=bt.size.percent(95))
        elif self.position.is_long and not uptrend:
            self.exit()
```

Called as `run_backtest(strategy_code=<the code>, start_date="2021-01-01",
end_date="2025-12-31", capital=1000000)` for "2021 to 2025, 10 lakh".

More worked examples, each one known to pass the check and run:

| File | Strategy |
| --- | --- |
| `examples/supertrend_long.py` | Supertrend long only, 95 percent of equity |
| `examples/ema_crossover_stop.py` | EMA 20 and 50 crossover with a 3 percent stop |
| `examples/rsi_mean_reversion.py` | RSI 14 mean reversion above the 200-day SMA, with a stop and a time limit |
| `examples/opening_range_breakout.py` | Intraday 5-minute opening range breakout, stop at the range, square-off at 15:10 |
| `examples/donchian_percent_size.py` | Donchian breakout sized with `size = bt.size.percent(50)` on the class |

## Summary

Write for a trader, in short plain sentences, in this order:

1. What was tested: the rules in words, symbol, timeframe, period, capital,
   position size, and any defaults you chose.
2. Results: net profit and return, CAGR, max drawdown (percent and rupees),
   trades and win rate, profit factor, average win and average loss, Sharpe,
   time in the market (exposure) and total charges.
3. Year by year returns, one year per line.
4. Against the benchmark: its return over the same period and whether the
   strategy beat it.
5. What it means: 3 to 5 honest observations (a long drawdown, too few trades
   to trust, costs eating the profit) and one or two ideas to test next.

Use only numbers from the `run_backtest` result and never invent figures.
Fields ending in `_pct` are already in percent. Write rupees in Indian style,
such as Rs 1,06,069. The card already shows the tearsheet, the trades file and
the code, so do not paste them. End with one line saying past results do not
guarantee future returns.

## Reference pages

Read them with `get_skill_reference` when you need more than the rules above.

- `reference/sdk/writing-strategies.md`: the strategy class, `init`,
  `on_bar`, series views and indicators.
- `reference/sdk/orders-and-risk.md`: orders, stops, targets, trailing stops,
  sizing and the risk settings (`max_hold`, `cooldown`, `square_off`).
- `reference/sdk/data.md`, `reference/sdk/costs-slippage-and-margin.md`,
  `reference/sdk/metrics-explained.md`: what the engine assumes and what each
  figure means.
- `reference/sdk/examples/`: the SDK's own worked examples, as whole scripts.
- `reference/indicators/`: every `openalgo.ta` indicator by family (trend,
  momentum, volatility, volume, statistical, hybrid, utility).

The SDK pages are the openalgo 2.4.1 backtesting documentation; the indicator
pages are the same as `docs/prompt/indicators`.
