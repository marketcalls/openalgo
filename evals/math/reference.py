"""Independent references for the math suites, written from the textbook definitions.

Nothing here imports OpenAlgo or the libraries it wraps (opengreeks,
openalgo.ta, openstatz): an expected value must not come from the code under
test. Option prices and the normal distribution are worked in ``Decimal`` at
60 significant digits, so the reference is exact to far below any tolerance a
case sets; the rest is plain arithmetic that is short enough to read against
its formula.

Conventions match what the trader sees: time in years of 365 calendar days,
rates as decimals, theta per calendar day, vega and rho per one percentage
point.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime, time
from decimal import Decimal, localcontext
from zoneinfo import ZoneInfo

PRECISION = 60
_PI = Decimal("3.14159265358979323846264338327950288419716939937510582097494459230781640628620899")
_SERIES_LIMIT = Decimal(7)
_FRACTION_TERMS = 400


def dec(value: float | int | str | Decimal) -> Decimal:
    """A Decimal holding exactly the binary value of a float, or the text of a string."""
    if isinstance(value, Decimal):
        return value
    if isinstance(value, float):
        return Decimal(repr(value))
    return Decimal(value)


def _pdf(x: Decimal) -> Decimal:
    return (-(x * x) / 2).exp() / (2 * _PI).sqrt()


def _upper_tail(z: Decimal) -> Decimal:
    """1 - Phi(z) for z > 0 by Laplace's continued fraction, evaluated from the far end."""
    tail = Decimal(0)
    for k in range(_FRACTION_TERMS, 0, -1):
        tail = Decimal(k) / (z + tail)
    return _pdf(z) / (z + tail)


def _cdf_series(x: Decimal) -> Decimal:
    """Phi(x) = 1/2 + pdf(x) * sum x^(2n+1) / (2n+1)!!, every term the sign of x."""
    term = x
    total = x
    squared = x * x
    n = 0
    threshold = Decimal(10) ** -(PRECISION - 5)
    while abs(term) > threshold * abs(total):
        n += 1
        term = term * squared / (2 * n + 1)
        total += term
    return Decimal("0.5") + _pdf(x) * total


def norm_cdf_dec(x: Decimal) -> Decimal:
    """The standard normal distribution function, to about 50 significant digits."""
    with localcontext() as ctx:
        ctx.prec = PRECISION
        if abs(x) <= _SERIES_LIMIT:
            return _cdf_series(x)
        if x > 0:
            return 1 - _upper_tail(x)
        return _upper_tail(-x)


def norm_cdf(x: float) -> float:
    return float(norm_cdf_dec(dec(x)))


def norm_pdf(x: float) -> float:
    with localcontext() as ctx:
        ctx.prec = PRECISION
        return float(_pdf(dec(x)))


@dataclass(frozen=True)
class Option:
    """One European option for Black-76: on a forward, rates as decimals, time in years."""

    flag: str
    forward: float
    strike: float
    years: float
    rate: float
    sigma: float

    @property
    def is_call(self) -> bool:
        return self.flag.lower() in ("c", "ce", "call")


def _d1_d2(
    forward: Decimal, strike: Decimal, years: Decimal, sigma: Decimal
) -> tuple[Decimal, Decimal]:
    spread = sigma * years.sqrt()
    d1 = ((forward / strike).ln() + sigma * sigma * years / 2) / spread
    return d1, d1 - spread


def _black76_dec(option: Option) -> dict[str, Decimal]:
    forward, strike = dec(option.forward), dec(option.strike)
    years, rate, sigma = dec(option.years), dec(option.rate), dec(option.sigma)
    d1, d2 = _d1_d2(forward, strike, years, sigma)
    discount = (-rate * years).exp()
    density = _pdf(d1)
    if option.is_call:
        price = discount * (forward * norm_cdf_dec(d1) - strike * norm_cdf_dec(d2))
        delta = discount * norm_cdf_dec(d1)
    else:
        price = discount * (strike * norm_cdf_dec(-d2) - forward * norm_cdf_dec(-d1))
        delta = -discount * norm_cdf_dec(-d1)
    root = years.sqrt()
    theta_year = rate * price - discount * forward * density * sigma / (2 * root)
    return {
        "price": price,
        "delta": delta,
        "gamma": discount * density / (forward * sigma * root),
        "theta": theta_year / 365,
        "vega": discount * forward * density * root / 100,
        "rho": -years * price / 100,
    }


def black76(option: Option) -> dict[str, float]:
    """Black-76 price and Greeks: theta per calendar day, vega and rho per percentage point.

    Rho is the change for a one point rise in the rate with the forward held,
    ``-T * price / 100``, the convention of Black's model on a futures price.
    """
    with localcontext() as ctx:
        ctx.prec = PRECISION
        return {name: float(value) for name, value in _black76_dec(option).items()}


def nearest_tick(price: float, tick: float) -> tuple[Decimal, ...]:
    """The tick multiples nearest to ``price``: one, or the two either side of an exact tie."""
    value, step = dec(price), dec(tick)
    below = (value / step).to_integral_value(rounding="ROUND_FLOOR") * step
    above = below + step
    if value - below < above - value:
        return (below,)
    if value - below > above - value:
        return (above,)
    return (below, above)


def is_tick_multiple(price: float, tick: float) -> bool:
    """Whether the decimal a price prints as is a whole number of ticks."""
    return dec(str(price)) % dec(str(tick)) == 0


def xirr(flows: Sequence[tuple[date, float]]) -> float:
    """The rate r with sum(amount / (1 + r) ** (days / 365)) = 0, by bisection in Decimal."""
    with localcontext() as ctx:
        ctx.prec = PRECISION
        start = min(when for when, _ in flows)
        terms = [(Decimal((when - start).days) / 365, dec(amount)) for when, amount in flows]

        def npv(rate: Decimal) -> Decimal:
            base = 1 + rate
            return sum((amount / base**years for years, amount in terms), Decimal(0))

        low, high = Decimal("-0.99"), Decimal(10)
        low_value = npv(low)
        for _ in range(200):
            middle = (low + high) / 2
            value = npv(middle)
            if (value > 0) == (low_value > 0):
                low, low_value = middle, value
            else:
                high = middle
        return float((low + high) / 2)


def mean(values: Sequence[float]) -> float:
    return math.fsum(values) / len(values)


def sample_std(values: Sequence[float]) -> float:
    centre = mean(values)
    return math.sqrt(math.fsum((v - centre) ** 2 for v in values) / (len(values) - 1))


def pearson(left: Sequence[float], right: Sequence[float]) -> float:
    lm, rm = mean(left), mean(right)
    cov = math.fsum((a - lm) * (b - rm) for a, b in zip(left, right, strict=True))
    lv = math.fsum((a - lm) ** 2 for a in left)
    rv = math.fsum((b - rm) ** 2 for b in right)
    return cov / math.sqrt(lv * rv)


def max_drawdown(returns: Sequence[float]) -> float:
    """The worst fall from a running peak of the equity curve that starts at 1.0."""
    equity, peak, worst = 1.0, 1.0, 0.0
    for change in returns:
        equity *= 1.0 + change
        peak = max(peak, equity)
        worst = min(worst, equity / peak - 1.0)
    return worst


def sma(values: Sequence[float], length: int) -> list[float | None]:
    return [
        None if i + 1 < length else math.fsum(values[i + 1 - length : i + 1]) / length
        for i in range(len(values))
    ]


def ema(values: Sequence[float], length: int) -> list[float | None]:
    """Exponential average with alpha 2/(n+1), seeded with the first value, as TradingView's ``ta.ema`` is."""
    alpha = 2.0 / (length + 1)
    out: list[float | None] = []
    level: float | None = None
    for value in values:
        level = value if level is None else alpha * value + (1 - alpha) * level
        out.append(level)
    return out


def wilder(values: Sequence[float], length: int, start: int = 0) -> list[float | None]:
    """Wilder's running average (alpha 1/n) seeded with the simple average of n values from ``start``."""
    out: list[float | None] = [None] * len(values)
    if len(values) < start + length:
        return out
    level = math.fsum(values[start : start + length]) / length
    out[start + length - 1] = level
    for i in range(start + length, len(values)):
        level = (level * (length - 1) + values[i]) / length
        out[i] = level
    return out


def rsi(closes: Sequence[float], length: int) -> list[float | None]:
    """Wilder's RSI: averages of gains and losses from the first change, seeded with simple means."""
    changes = [0.0] + [closes[i] - closes[i - 1] for i in range(1, len(closes))]
    gains = wilder([max(c, 0.0) for c in changes], length, start=1)
    losses = wilder([max(-c, 0.0) for c in changes], length, start=1)
    out: list[float | None] = []
    for gain, loss in zip(gains, losses, strict=True):
        if gain is None or loss is None:
            out.append(None)
        elif loss == 0:
            out.append(100.0)
        else:
            out.append(100.0 - 100.0 / (1.0 + gain / loss))
    return out


def true_range(high: Sequence[float], low: Sequence[float], close: Sequence[float]) -> list[float]:
    ranges = [high[0] - low[0]]
    for i in range(1, len(close)):
        ranges.append(
            max(high[i] - low[i], abs(high[i] - close[i - 1]), abs(low[i] - close[i - 1]))
        )
    return ranges


def atr(
    high: Sequence[float], low: Sequence[float], close: Sequence[float], length: int
) -> list[float | None]:
    """Average true range: Wilder's average of the true range, the first bar's range high minus low."""
    return wilder(true_range(high, low, close), length)


def vwap(
    high: Sequence[float], low: Sequence[float], close: Sequence[float], volume: Sequence[float]
) -> list[float]:
    """Volume-weighted average of the typical price (high + low + close) / 3, one session."""
    weighted, total = 0.0, 0.0
    out = []
    for h, lo, c, v in zip(high, low, close, volume, strict=True):
        weighted += (h + lo + c) / 3.0 * v
        total += v
        out.append(weighted / total)
    return out


def session_vwap(
    high: Sequence[float],
    low: Sequence[float],
    close: Sequence[float],
    volume: Sequence[float],
    sessions: Sequence[str],
) -> list[float]:
    """:func:`vwap` restarted at the first bar of every session label."""
    out: list[float] = []
    start = 0
    for index in range(1, len(sessions) + 1):
        if index == len(sessions) or sessions[index] != sessions[start]:
            out += vwap(
                high[start:index], low[start:index], close[start:index], volume[start:index]
            )
            start = index
    return out


def supertrend(
    high: Sequence[float],
    low: Sequence[float],
    close: Sequence[float],
    length: int,
    factor: float,
) -> tuple[list[float | None], list[int | None]]:
    """Supertrend as TradingView defines it: bands of hl2 -/+ factor * ATR, the line and its direction.

    Direction is -1 while the trend is up (the line is the lower band) and +1
    while it is down, the sign TradingView's ``ta.supertrend`` returns.
    """
    ranges = atr(high, low, close, length)
    line: list[float | None] = [None] * len(close)
    direction: list[int | None] = [None] * len(close)
    upper_prev = lower_prev = None
    trend_prev: int | None = None
    for i, band in enumerate(ranges):
        if band is None:
            continue
        middle = (high[i] + low[i]) / 2.0
        upper, lower = middle + factor * band, middle - factor * band
        if lower_prev is not None and not (lower > lower_prev or close[i - 1] < lower_prev):
            lower = lower_prev
        if upper_prev is not None and not (upper < upper_prev or close[i - 1] > upper_prev):
            upper = upper_prev
        if trend_prev is None:
            trend = 1
        elif line[i - 1] == upper_prev:
            trend = -1 if close[i] > upper else 1
        else:
            trend = 1 if close[i] < lower else -1
        line[i] = lower if trend == -1 else upper
        direction[i] = trend
        upper_prev, lower_prev, trend_prev = upper, lower, trend
    return line, direction


def wma(values: Sequence[float], length: int) -> list[float | None]:
    """Linearly weighted average, weights 1..n with the newest heaviest."""
    weights = list(range(1, length + 1))
    total = sum(weights)
    return [
        None
        if i + 1 < length
        else math.fsum(w * v for w, v in zip(weights, values[i + 1 - length : i + 1], strict=True))
        / total
        for i in range(len(values))
    ]


def max_pain(
    strikes: Sequence[float], ce_oi: Sequence[float], pe_oi: Sequence[float]
) -> dict[str, object]:
    """The strike where option writers lose least at expiry, with the pain at every strike.

    Pain at a settlement price ``s`` is what every in-the-money contract pays:
    calls ``(s - K) * call OI`` for each strike below ``s``, puts
    ``(K - s) * put OI`` for each strike above. A tie goes to the lower strike.
    """
    pains = []
    for settle in strikes:
        call_pain = math.fsum(
            (settle - k) * oi for k, oi in zip(strikes, ce_oi, strict=True) if k < settle
        )
        put_pain = math.fsum(
            (k - settle) * oi for k, oi in zip(strikes, pe_oi, strict=True) if k > settle
        )
        pains.append(call_pain + put_pain)
    least = min(pains)
    return {"strike": strikes[pains.index(least)], "pains": pains}


def dashboard_gex(gamma: float, oi_units: float) -> float:
    """Gamma exposure as the GEX Dashboard defines it: gamma times the open position in units.

    The page labels its axis "Net GEX (gamma x open interest in units)". NFO and
    BFO open interest arrives in units already, so there the open position in
    units is the OI as it arrives. MCX open interest arrives in lots (a GOLDM
    chain, lot 10, reads 391), so there it is the OI times the lot size; the
    caller hands over units either way. This is not the rupee figure for a
    1 percent move, gamma x OI x spot squared x 0.01, which the Strike Profile
    page states and uses; a GEX Dashboard that moves to that definition changes
    this function and its own axis label together.
    """
    return gamma * oi_units


def put_call_ratio(put_total: float, call_total: float) -> float | None:
    """Put total over call total; undefined, not zero, when there is nothing on the call side."""
    if call_total <= 0:
        return None
    return put_total / call_total


@dataclass(frozen=True)
class Fill:
    """One execution: BUY or SELL, a positive quantity in units, at a price per unit."""

    side: str
    quantity: float
    price: float

    @property
    def signed(self) -> float:
        return self.quantity if self.side == "BUY" else -self.quantity


def cash_flow_pnl(fills: Sequence[Fill], mark: float, multiplier: float = 1.0) -> float:
    """Total P&L of a fill sequence marked at ``mark``: cash received less cash paid, plus the open quantity's value.

    It needs no cost basis convention: average cost, FIFO and any other rule
    split the same total differently between realized and unrealized, so every
    surface that shows a total for these fills must show this number.
    """
    cash = math.fsum(-fill.signed * fill.price for fill in fills)
    open_quantity = math.fsum(fill.signed for fill in fills)
    return (cash + open_quantity * mark) * multiplier


def average_cost(fills: Sequence[Fill]) -> tuple[float, float, float]:
    """Open quantity, average price and realized P&L by weighted average cost.

    A fill that crosses zero realizes the closed part and opens the rest at its
    own price.
    """
    quantity = average = realized = 0.0
    for fill in fills:
        signed = fill.signed
        if quantity == 0 or (quantity > 0) == (signed > 0):
            total = abs(quantity) + abs(signed)
            average = (average * abs(quantity) + fill.price * abs(signed)) / total
            quantity += signed
            continue
        closing = min(abs(signed), abs(quantity))
        realized += closing * (fill.price - average) * (1.0 if quantity > 0 else -1.0)
        quantity += signed
        if abs(quantity) < 1e-9:
            quantity, average = 0.0, 0.0
        elif abs(signed) > closing:
            average = fill.price
    return quantity, average, realized


def drawdown_from_start(returns: Sequence[float]) -> list[float]:
    """The fall below the running peak at each step, the curve starting at 1.0 before the first return."""
    equity, peak, out = 1.0, 1.0, []
    for change in returns:
        equity *= 1.0 + change
        peak = max(peak, equity)
        out.append(equity / peak - 1.0)
    return out


def annual_volatility(returns: Sequence[float], periods: int = 252) -> float:
    return sample_std(returns) * math.sqrt(periods)


def sharpe(returns: Sequence[float], periods: int = 252) -> float:
    """Mean over sample standard deviation, scaled by the square root of periods per year, at a zero rate."""
    return mean(returns) / sample_std(returns) * math.sqrt(periods)


def cagr(returns: Sequence[float], periods: int = 252) -> float:
    """Compound growth per year, counting ``periods`` returns to the year."""
    growth = math.prod(1.0 + change for change in returns)
    return growth ** (periods / len(returns)) - 1.0


IST = ZoneInfo("Asia/Kolkata")
MONTHS = ("JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC")
#: When the settlement price of an expiring NSE or BSE index or stock contract is fixed, and so
#: when its option has no time value left: 15:30 IST on the expiry day, in every period, though
#: the trading hours moved twice in 2026. The settlement price was never fixed later:
#:
#: - to 2 Aug 2026, the VWAP of the last 30 minutes of the cash segment's continuous session
#:   (SEBI circular HO/47/11/11(3)2025-MRD-POD2/I/2765/2026 of 16 January 2026, para 1);
#: - 3 Aug to 6 Dec 2026, the closing auction's price, with order entry closed at a random
#:   moment from 15:28 to 15:30 (the same circular, paras 4.2.1, 4.2.2 and 4.9.1), while
#:   derivatives traded to 15:40 (para 4.2.3);
#: - from 7 Dec 2026, the VWAP of the last 30 minutes of the continuous session, which ends
#:   at 15:30 (SEBI circular HO/47/11/11(3)2025-MRD-POD2/I/23843/2026 of 15 October 2026,
#:   paras 4.2.1 and 4.9.1), while a stock contract trades to 15:45 on its expiry day (para
#:   4.2.5) and an expiring index contract stops at 15:30 (para 4.2.4).
SETTLEMENT_CUTOFF = time(15, 30)


def expiry_instant(code: str) -> datetime:
    """The IST moment the settlement price of an expiry such as ``30DEC26`` is fixed."""
    day = date(2000 + int(code[5:7]), MONTHS.index(code[2:5]) + 1, int(code[:2]))
    return datetime.combine(day, SETTLEMENT_CUTOFF, tzinfo=IST)
