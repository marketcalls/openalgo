# OpenAlgo Saved Strategies & Studies Export (Gemini-Ready)

> **Purpose:** Complete archive of all **8** saved `.oscript` files from `strategies/openscript/` formatted so **Google Gemini** (Gemini App / Gemini Gems) can read, compare, debug, and optimize every rule, parameter, and position-sizing formula without external context.

---

## OpenScript Language Quick Reference (For Gemini)

- `version 1`: Script header.
- `strategy(title, overlay, capital, pyramiding, commissionType, commission, slippage, fillOn)`: Declares a backtestable/live strategy. `fillOn = "nextOpen"` executes signals on the next bar's open.
- `study(title, overlay, precision)`: Declares a chart indicator/overlay (non-trading).
- `input(default, label, ...)`: Declares user-configurable & sweepable parameters grouped by `group`.
- `pos.isFlat`, `pos.isLong`, `pos.isShort`, `pos.avgPrice`: Built-in position state.
- `buy(qty, tag)`, `sell(qty, tag)`, `close()`, `order.reverse(qty, tag)`: Execution verbs (`buy`/`sell` reverse an opposite position unless guarded by `pos.isFlat`/`pos.isLong`/`pos.isShort`).
- `session.isIn("HHMM-HHMM", "Asia/Kolkata")`: Session window check returning boolean/none.
- `none` / `isNone(x)` / `orElse(x, fallback)`: OpenScript null/NA handling (similar to Pine Script `na`).

---

## Summary Index of Saved Scripts (8 Files)

| # | Filename | Type | Script Title | Capital | Sizing Model | Core Logic & Filters |
|---|---|---|---|---|---|---|
| 1 | `choduema.oscript` | `strategy` | `EMA50_EMA5_ADX` | `1,000,000` | `floor(100000 / close)` (min 1) | `ema(close, 50)` vs `ema(baseEma, 5)`, optional ADX(`14`) > `20`, IST session `0915-1514` |
| 2 | `choduemaaa.oscript` | `strategy` | `EMA of EMA + Stoch & ADX Filters` | `100,000` | Fixed `1` unit | `ema(close, 50)` vs `ema(baseEma, 5)`, Stoch RSI (`k > d` / `k < d`) + ADX(`14`) > `20` |
| 3 | `ChoduEMAOriginal.oscript` | `study` | `EMA_And_EMAofEMA_Cross` | — | Indicator only | `ema(close, 5)`, `ema(close, 100)`, EMA-of-EMA (`6`), trend fills + signals |
| 4 | `EMA50_EMA5_ADX.oscript` | `strategy` | `EMA50_EMA5_ADX` | `1,000,000` | `floor(100000 / close)` (min 1) | `ema(close, 50)` vs `ema(baseEma, 5)`, ADX(`37`/`37`) > `20`, delayed ADX catch-up (`15` bars), IST `0915-1514` |
| 5 | `MA_DualMode_ADX.oscript` | `strategy` | `MA_DualMode_ADX` | `900,000` | `floor(100000 / close)` (min 1) | Selectable MA (`ema`/`sma`/`wma`/`rma`/`hma`/`vwma`), Two MAs (`50` vs `75`) or MA-of-MA (`50` vs `5`), optional ADX (`false` default), IST `0915-1514` |
| 6 | `RSI-StochRS.oscript` | `strategy` | `EMA + Raw RSI + Stoch RSI Strategy` | `100,000` | Default `qty = 1` unit | Price EMA(`20`/`50`) + RSI SMA(`9`/`100`) trend filter + Stoch RSI(`14`, `K=3`, `D=3`) oversold `< 10` / overbought `> 90` |
| 7 | `rsistochplaywithemandrsifilter.oscript` | `strategy` | `EMA of EMA Strategy` | `100,000` | Default `qty = 1` unit | `ema(close, 24)` vs `ema(baseEma, 5)` + ATR(`14`) separation buffer (`0.15x`) + `6`-bar cooldown + ADX(`14` > `20`) + ATR/pts/% SL (`1.0x`) + Stoch K extreme exit (`>=90` / `<10`) + SL/Stoch re-entry block |
| 8 | `rsistochrsi.oscript` | `study` | `RSI + Stochastic RSI` | — | Indicator only | Raw RSI(`14`) + RSI MAs (`6`/`34`) + Stoch RSI(`14`, `3`, `3`) + cross signal |

> **Position Sizing Note (`400` vs `4/8/12` qty):** Notice that `choduema.oscript`, `EMA50_EMA5_ADX.oscript`, and `MA_DualMode_ADX.oscript` compute `rawQty = floor(tradeValue / close)` with `tradeValue = 100000`. When `close` is ~`250` (e.g., low-priced options/stocks), `orderQty = 400`; when `close` is `8,000–25,000` (e.g., higher-priced contracts/indices), `orderQty` drops to `12`, `8`, or `4`.

---

## 1. `choduema.oscript`

- **Kind:** `strategy` (`EMA50_EMA5_ADX`)
- **Capital / Sizing:** `capital = 1000000`, `tradeValue = 100000`, `orderQty = max(1, floor(tradeValue / close))`
- **Session:** `"0915-1514"` (`Asia/Kolkata`)
- **Key Inputs:** `baseLen = 50`, `refLen = 5`, `useAdxFilter = true`, `adxLen = 14`, `adxMin = 20`, `exitOnWeakCross = false`

```openscript
version 1
strategy("EMA50_EMA5_ADX", overlay = true, capital = input(1000000, "Capital", min = 1, group = "Backtest Settings"), pyramiding = 1, commissionType = "perTrade", commission = input(0, "Commission", min = 0, group = "Backtest Settings"), slippage = input(0, "Slippage (Ticks)", min = 0, group = "Backtest Settings"), fillOn = "nextOpen")

// =====================================================
// 1. INTRADAY SESSION SETTINGS (IST)
// =====================================================
// Trades stay active only inside this window; any open position is forced flat outside it.
tradeSession = input("0915-1514", "Active Session (HHMM-HHMM, IST)", group = "Intraday Session")

// =====================================================
// 2. POSITION, EMA & ADX SETTINGS
// =====================================================
tradeValue = input(100000, "Trade Size (Value)", min = 1, group = "Backtest Settings")

baseLen = input(50, "Base EMA Length", min = 1, group = "EMA Settings")
refLen = input(5, "EMA-of-EMA Length", min = 1, group = "EMA Settings")

useAdxFilter = input(true, "Use ADX Filter?", group = "ADX Filter")
adxLen = input(14, "ADX Length", min = 1, group = "ADX Filter")
adxMin = input(20, "Min ADX Level", min = 1, max = 100, group = "ADX Filter")
// OFF = hold the current trade if an opposite cross happens while ADX is weak (within session).
// ON  = close the open trade to flat on an opposite cross while ADX is weak.
exitOnWeakCross = input(false, "Close to Flat on Weak-ADX Cross?", group = "ADX Filter")

// =====================================================
// 3. INDICATORS & POSITION SIZING
// =====================================================
baseEma = ema(close, baseLen)
refEma = ema(baseEma, refLen)
adxVal = adx(adxLen, adxLen)[0]

plot(baseEma, "Base EMA (50)", aqua, width = 2)
plot(refEma, "Ref EMA (5 of 50)", orange, width = 2)

rawQty = close > 0 ? floor(tradeValue / close) : 1
orderQty = rawQty >= 1 ? rawQty : 1

// =====================================================
// 4. SESSION GUARD, SIGNALS & EXECUTION
// =====================================================
// Evaluates bar open time in IST; defaults to false if session time is unavailable.
inSession = orElse(session.isIn(tradeSession, "Asia/Kolkata"), false)

longCross = crossUp(baseEma, refEma)
shortCross = crossDown(baseEma, refEma)
adxOk = useAdxFilter ? (not isNone(adxVal) and (adxVal > adxMin)) : true

// Priority 1: Hard intraday square-off outside 09:15-15:14 IST (blocks all new entries too).
if not inSession
    if not pos.isFlat
        close()
else if longCross
    if adxOk
        if not pos.isLong
            buy(qty = orderQty, tag = "Long")
    else if exitOnWeakCross and pos.isShort
        close()
else if shortCross
    if adxOk
        if not pos.isShort
            sell(qty = orderQty, tag = "Short")
    else if exitOnWeakCross and pos.isLong
        close()
```

---

## 2. `choduemaaa.oscript`

- **Kind:** `strategy` (`EMA of EMA + Stoch & ADX Filters`)
- **Capital / Sizing:** `capital = 100000`, fixed `orderQty = 1` unit
- **Key Inputs:** `baseLen = 50`, `refLen = 5`, `useStochFilter = true` (`rsiLen = 14`, `stochLen = 14`, `smoothK = 3`, `smoothD = 3`), `useAdxFilter = true` (`adxLen = 14`, `adxMin = 20`)

```openscript
version 1
strategy("EMA of EMA + Stoch & ADX Filters", overlay = true, capital = input(100000, "Capital", min = 1, group = "Backtest Settings"), pyramiding = 1, commissionType = "perTrade", commission = input(0, "Commission", min = 0, group = "Backtest Settings"), slippage = input(0, "Slippage (Ticks)", min = 0, group = "Backtest Settings"), fillOn = "nextOpen")

// =====================================================
// 1. POSITION & EMA SETTINGS
// =====================================================
orderQty = input(1, "Order Size (Units)", min = 1, group = "Backtest Settings")

baseLen = input(50, "Base EMA Length", min = 1, group = "EMA Settings")
refLen = input(5, "EMA-of-EMA Length", min = 1, group = "EMA Settings")

// =====================================================
// 2. STOCHASTIC RSI FILTER
// =====================================================
useStochFilter = input(true, "Use Stoch RSI Filter?", group = "Stochastic RSI Filter")
rsiLen = input(14, "RSI Length", min = 1, group = "Stochastic RSI Filter")
stochLen = input(14, "Stoch Length", min = 1, group = "Stochastic RSI Filter")
smoothK = input(3, "Stoch K", min = 1, group = "Stochastic RSI Filter")
smoothD = input(3, "Stoch D", min = 1, group = "Stochastic RSI Filter")

// =====================================================
// 3. ADX FILTER
// =====================================================
useAdxFilter = input(true, "Use ADX Filter?", group = "ADX Filter")
adxLen = input(14, "ADX Length", min = 1, group = "ADX Filter")
adxMin = input(20, "Min ADX Level", min = 1, max = 100, group = "ADX Filter")

// =====================================================
// 4. INDICATOR CALCULATIONS (USES ACTIVE CHART TIMEFRAME)
// =====================================================
stochRsiVal = rsi(close, rsiLen)
stochLow = lowest(stochRsiVal, stochLen)
stochHigh = highest(stochRsiVal, stochLen)
stochRange = stochHigh - stochLow
stochRaw = isNone(stochRange) ? none : (stochRange > 0 ? 100 * (stochRsiVal - stochLow) / stochRange : 0)
k = sma(stochRaw, smoothK)
d = sma(k, smoothD)
adxVal = adx(adxLen, adxLen)[0]

baseEma = ema(close, baseLen)
refEma = ema(baseEma, refLen)

plot(baseEma, "Base EMA (50)", aqua, width = 2)
plot(refEma, "Ref EMA (5 of 50)", orange, width = 2)

// =====================================================
// 5. SIGNALS & FILTERS
// =====================================================
longCross = crossUp(baseEma, refEma)
shortCross = crossDown(baseEma, refEma)

stochLongOk = useStochFilter ? (not isNone(k) and not isNone(d) and (k > d)) : true
stochShortOk = useStochFilter ? (not isNone(k) and not isNone(d) and (k < d)) : true
adxOk = useAdxFilter ? (not isNone(adxVal) and (adxVal > adxMin)) : true

longSignal = longCross and stochLongOk and adxOk
shortSignal = shortCross and stochShortOk and adxOk

// =====================================================
// 6. EXECUTION (ALWAYS IN TRADE)
// =====================================================
if longSignal and not pos.isLong
    buy(qty = orderQty, tag = "Long")
else if shortSignal and not pos.isShort
    sell(qty = orderQty, tag = "Short")
```

---

## 3. `ChoduEMAOriginal.oscript`

- **Kind:** `study` (`EMA_And_EMAofEMA_Cross`)
- **Key Inputs:** `crossMode = "Both"`, `fastLen = 5`, `slowLen = 100`, `refLen = 6`, `emaOfEmaSource = "Slow EMA"`, `showSignals = true`, `showFill = true`

```openscript
version 1
study("EMA_And_EMAofEMA_Cross", overlay = true, precision = 2)

// =====================================================
// 1. STUDY MODE & VISUAL SETTINGS
// =====================================================
crossMode = input("Both", "Active Mode", options = ["Both", "Two EMAs", "EMA of EMA"], group = "Study Mode")
showSignals = input(true, "Show Crossover Signals?", group = "Study Mode")
showFill = input(true, "Shade Trend Band?", group = "Study Mode")

// =====================================================
// 2. EMA SETTINGS (DEFAULTS: 5, 100, 6)
// =====================================================
fastLen = input(5, "Fast EMA Length", min = 1, group = "EMA Settings")
slowLen = input(100, "Slow EMA Length", min = 1, group = "EMA Settings")
refLen = input(6, "EMA-of-EMA Length", min = 1, group = "EMA Settings")
emaOfEmaSource = input("Slow EMA", "Build EMA-of-EMA On", options = ["Slow EMA", "Fast EMA"], group = "EMA Settings")

// =====================================================
// 3. CALCULATIONS (CHART TIMEFRAME ONLY)
// =====================================================
fastEma = ema(close, fastLen)
slowEma = ema(close, slowLen)
refOfSlow = ema(slowEma, refLen)
refOfFast = ema(fastEma, refLen)

baseForRef = (emaOfEmaSource == "Slow EMA") ? slowEma : fastEma
refEma = (emaOfEmaSource == "Slow EMA") ? refOfSlow : refOfFast

// =====================================================
// 4. PLOTS & BAND SHADING
// =====================================================
showTwoEma = (crossMode == "Both") or (crossMode == "Two EMAs")
showEmaOfEma = (crossMode == "Both") or (crossMode == "EMA of EMA")

showFastLine = showTwoEma or (showEmaOfEma and (emaOfEmaSource == "Fast EMA"))
showSlowLine = showTwoEma or (showEmaOfEma and (emaOfEmaSource == "Slow EMA"))

pFast = plot(showFastLine ? fastEma : none, "Fast EMA (5)", aqua, width = 2)
pSlow = plot(showSlowLine ? slowEma : none, "Slow EMA (100)", orange, width = 2)
pRef = plot(showEmaOfEma ? refEma : none, "EMA of EMA (6)", yellow, width = 2)

twoEmaFill = (not showFill or not showTwoEma or isNone(fastEma) or isNone(slowEma)) ? none : (fastEma >= slowEma ? fade(lime, 91) : fade(red, 91))
slowRefFill = (not showFill or (crossMode != "EMA of EMA") or (emaOfEmaSource != "Slow EMA") or isNone(slowEma) or isNone(refEma)) ? none : (slowEma >= refEma ? fade(lime, 88) : fade(red, 88))
fastRefFill = (not showFill or (crossMode != "EMA of EMA") or (emaOfEmaSource != "Fast EMA") or isNone(fastEma) or isNone(refEma)) ? none : (fastEma >= refEma ? fade(lime, 88) : fade(red, 88))

fill(pFast, pSlow, twoEmaFill)
fill(pSlow, pRef, slowRefFill)
fill(pFast, pRef, fastRefFill)

// =====================================================
// 5. CROSSOVER DETECTION & CHART MARKERS
// =====================================================
var prevTwoDir = 0
twoLong = not isNone(fastEma) and not isNone(slowEma) and (fastEma > slowEma)
twoShort = not isNone(fastEma) and not isNone(slowEma) and (fastEma < slowEma)

twoCrossUp = twoLong and (prevTwoDir == -1)
twoCrossDown = twoShort and (prevTwoDir == 1)

if twoLong
    prevTwoDir = 1
else if twoShort
    prevTwoDir = -1

var prevRefDir = 0
refLong = not isNone(baseForRef) and not isNone(refEma) and (baseForRef > refEma)
refShort = not isNone(baseForRef) and not isNone(refEma) and (baseForRef < refEma)

refCrossUp = refLong and (prevRefDir == -1)
refCrossDown = refShort and (prevRefDir == 1)

if refLong
    prevRefDir = 1
else if refShort
    prevRefDir = -1

if showSignals and showTwoEma
    if twoCrossUp
        signal("EMA UP", color = lime, at = "below", shape = "arrowUp")
    else if twoCrossDown
        signal("EMA DN", color = red, at = "above", shape = "arrowDown")

if showSignals and showEmaOfEma
    if refCrossUp
        signal("REF UP", color = aqua, at = "below", shape = "diamond")
    else if refCrossDown
        signal("REF DN", color = orange, at = "above", shape = "diamond")
```

---

## 4. `EMA50_EMA5_ADX.oscript`

- **Kind:** `strategy` (`EMA50_EMA5_ADX`)
- **Capital / Sizing:** `capital = 1000000`, `tradeValue = 100000`, `orderQty = max(1, floor(tradeValue / close))`
- **Session:** `"0915-1514"` (`Asia/Kolkata`)
- **Key Inputs:** `baseLen = 50`, `refLen = 5`, `useAdxFilter = true`, `adxLen = 37`, `adxSmooth = 37`, `adxMin = 20`, `useAdxCatchup = true`, `adxCatchupBars = 15`, `exitOnWeakCross = false`

```openscript
version 1
strategy("EMA50_EMA5_ADX", overlay = true, capital = input(1000000, "Capital", min = 1, group = "Backtest Settings"), pyramiding = 1, commissionType = "perTrade", commission = input(0, "Commission", min = 0, group = "Backtest Settings"), slippage = input(0, "Slippage (Ticks)", min = 0, group = "Backtest Settings"), fillOn = "nextOpen")

// =====================================================
// 1. INTRADAY SESSION SETTINGS (IST)
// =====================================================
// Trades stay active only inside this window; any open position is forced flat outside it.
tradeSession = input("0915-1514", "Active Session (HHMM-HHMM, IST)", group = "Intraday Session")

// =====================================================
// 2. POSITION & EMA SETTINGS
// =====================================================
tradeValue = input(100000, "Trade Size (Value)", min = 1, group = "Backtest Settings")

baseLen = input(50, "Base EMA Length", min = 1, group = "EMA Settings")
refLen = input(5, "EMA-of-EMA Length", min = 1, group = "EMA Settings")

// =====================================================
// 3. ADX FILTER & DELAYED CATCH-UP SETTINGS
// =====================================================
useAdxFilter = input(true, "Use ADX Filter?", group = "ADX Filter")
adxLen = input(37, "ADX Length (DI)", min = 1, group = "ADX Filter")
adxSmooth = input(37, "ADX Smoothing", min = 1, group = "ADX Filter")
adxMin = input(20, "Min ADX Level", min = 1, max = 100, group = "ADX Filter")

// When a crossover is blocked by weak ADX, watch for ADX to rise above adxMin
// within this many candles and take the delayed entry if the EMA direction still holds.
useAdxCatchup = input(true, "Enter on Delayed ADX Rise?", group = "ADX Filter")
adxCatchupBars = input(15, "Pending Cross Lookback (Bars)", min = 1, group = "ADX Filter")

// OFF = hold current trade if an opposite cross happens while ADX is weak (within session).
// ON  = close open trade to flat on an opposite cross while ADX is weak.
exitOnWeakCross = input(false, "Close to Flat on Weak-ADX Cross?", group = "ADX Filter")

// =====================================================
// 4. INDICATORS & POSITION SIZING
// =====================================================
baseEma = ema(close, baseLen)
refEma = ema(baseEma, refLen)
adxVal = adx(adxLen, adxSmooth)[0]

plot(baseEma, "Base EMA (50)", aqua, width = 2)
plot(refEma, "Ref EMA (5 of 50)", orange, width = 2)

rawQty = close > 0 ? floor(tradeValue / close) : 1
orderQty = rawQty >= 1 ? rawQty : 1

// =====================================================
// 5. PENDING CROSSOVER STATE
// =====================================================
// 1 = waiting for ADX to confirm a recent Long cross
// -1 = waiting for ADX to confirm a recent Short cross
// 0 = no pending signal
var pendingDir = 0
var barsSinceCross = 0

if pendingDir != 0
    barsSinceCross = barsSinceCross + 1
    if barsSinceCross > adxCatchupBars
        pendingDir = 0
        barsSinceCross = 0

// =====================================================
// 6. SESSION GUARD, SIGNALS & EXECUTION
// =====================================================
inSession = orElse(session.isIn(tradeSession, "Asia/Kolkata"), false)

longCross = crossUp(baseEma, refEma)
shortCross = crossDown(baseEma, refEma)
adxOk = useAdxFilter ? (not isNone(adxVal) and (adxVal > adxMin)) : true

// Priority 1: Hard intraday square-off outside 09:15-15:14 IST.
// Clears pendingDir so yesterday's late crossovers cannot fire at 09:15 the next morning.
if not inSession
    pendingDir = 0
    barsSinceCross = 0
    if not pos.isFlat
        close()

// Priority 2: Fresh Bullish Crossover
else if longCross
    if adxOk
        pendingDir = 0
        barsSinceCross = 0
        if not pos.isLong
            buy(qty = orderQty, tag = "Long")
    else
        if exitOnWeakCross and pos.isShort
            close()
        if useAdxCatchup and not pos.isLong
            pendingDir = 1
            barsSinceCross = 0
        else
            pendingDir = 0
            barsSinceCross = 0

// Priority 3: Fresh Bearish Crossover
else if shortCross
    if adxOk
        pendingDir = 0
        barsSinceCross = 0
        if not pos.isShort
            sell(qty = orderQty, tag = "Short")
    else
        if exitOnWeakCross and pos.isLong
            close()
        if useAdxCatchup and not pos.isShort
            pendingDir = -1
            barsSinceCross = 0
        else
            pendingDir = 0
            barsSinceCross = 0

// Priority 4: Delayed Entry When ADX Finally Rises Above Threshold
else if useAdxCatchup and (pendingDir == 1) and (barsSinceCross <= adxCatchupBars) and adxOk and (baseEma > refEma)
    if not pos.isLong
        buy(qty = orderQty, tag = "Long_ADX")
    pendingDir = 0
    barsSinceCross = 0
else if useAdxCatchup and (pendingDir == -1) and (barsSinceCross <= adxCatchupBars) and adxOk and (baseEma < refEma)
    if not pos.isShort
        sell(qty = orderQty, tag = "Short_ADX")
    pendingDir = 0
    barsSinceCross = 0
```

---

## 5. `MA_DualMode_ADX.oscript`

- **Kind:** `strategy` (`MA_DualMode_ADX`)
- **Capital / Sizing:** `capital = 900000`, `tradeValue = 100000`, `orderQty = max(1, floor(tradeValue / close))`
- **Session:** `"0915-1514"` (`Asia/Kolkata`)
- **Key Inputs:** `maType = "ema"`, `crossMode = "Two MAs"`, `baseLen = 50`, `secondLen = 75`, `refLen = 5`, `useAdxFilter = false`, `adxLen = 37`, `adxSmooth = 14`, `adxMin = 20`, `exitOnWeakCross = false`

```openscript
version 1
strategy("MA_DualMode_ADX", overlay = true, capital = input(900000, "Capital", min = 1, group = "Backtest Settings"), pyramiding = 1, commissionType = "perTrade", commission = input(0, "Commission", min = 0, group = "Backtest Settings"), slippage = input(0, "Slippage (Ticks)", min = 0, group = "Backtest Settings"), fillOn = "nextOpen")

// =====================================================
// 1. INTRADAY SESSION SETTINGS (IST)
// =====================================================
tradeSession = input("0915-1514", "Active Session (HHMM-HHMM, IST)", group = "Intraday Session")

// =====================================================
// 2. POSITION & MOVING AVERAGE SETTINGS
// =====================================================
tradeValue = input(100000, "Trade Size (Value)", min = 1, group = "Backtest Settings")

maType = input("ema", "Moving Average Type", options = ["ema", "sma", "wma", "rma", "hma", "vwma"], group = "MA Settings")
crossMode = input("Two MAs", "Crossover Mode", options = ["Two MAs", "MA of MA"], group = "MA Settings")

baseLen = input(50, "Base MA Length", min = 1, group = "MA Settings")
secondLen = input(75, "Second MA Length (Two MAs)", min = 1, group = "MA Settings")
refLen = input(5, "MA-of-MA Length (MA of MA)", min = 1, group = "MA Settings")

// =====================================================
// 3. OPTIONAL ADX FILTER (OFF BY DEFAULT)
// =====================================================
useAdxFilter = input(false, "Use ADX Filter?", group = "ADX Filter")
adxLen = input(37, "ADX Length (DI)", min = 1, group = "ADX Filter")
adxSmooth = input(14, "ADX Smoothing", min = 1, group = "ADX Filter")
adxMin = input(20, "Min ADX Level", min = 1, max = 100, group = "ADX Filter")
exitOnWeakCross = input(false, "Close to Flat on Weak-ADX Cross?", group = "ADX Filter")

// =====================================================
// 4. INDICATOR & POSITION SIZE CALCULATIONS
// =====================================================
baseMa = ma(close, baseLen, type = maType)
secondMa = ma(close, secondLen, type = maType)
maOfMa = ma(baseMa, refLen, type = maType)

// In both modes, baseMa is the faster line and compareMa is the slower reference line.
compareMa = (crossMode == "Two MAs") ? secondMa : maOfMa

plot(baseMa, "Base MA", aqua, width = 2)
plot(compareMa, "Reference MA", orange, width = 2)

adxVal = adx(adxLen, adxSmooth)[0]

rawQty = close > 0 ? floor(tradeValue / close) : 1
orderQty = rawQty >= 1 ? rawQty : 1

// =====================================================
// 5. SESSION GUARD, CROSSOVERS & EXECUTION
// =====================================================
inSession = orElse(session.isIn(tradeSession, "Asia/Kolkata"), false)

// Tracks the last non-equal side so exact-touch bars never drop a crossover.
var prevDir = 0
longTrend = not isNone(baseMa) and not isNone(compareMa) and (baseMa > compareMa)
shortTrend = not isNone(baseMa) and not isNone(compareMa) and (baseMa < compareMa)

longCross = longTrend and (prevDir == -1)
shortCross = shortTrend and (prevDir == 1)

if longTrend
    prevDir = 1
else if shortTrend
    prevDir = -1

adxOk = useAdxFilter ? (not isNone(adxVal) and (adxVal > adxMin)) : true

// Hard square-off outside 09:15-15:14 IST; blocks all new entries outside the window.
if not inSession
    if not pos.isFlat
        close()
else if longCross
    if adxOk
        if pos.isFlat
            buy(qty = orderQty, tag = "Long")
        else if pos.isShort
            order.reverse(qty = orderQty, tag = "Long")
    else if exitOnWeakCross and pos.isShort
        close()
else if shortCross
    if adxOk
        if pos.isFlat
            sell(qty = orderQty, tag = "Short")
        else if pos.isLong
            order.reverse(qty = orderQty, tag = "Short")
    else if exitOnWeakCross and pos.isLong
        close()
```

---

## 6. `RSI-StochRS.oscript`

- **Kind:** `strategy` (`EMA + Raw RSI + Stoch RSI Strategy`)
- **Capital / Sizing:** `capital = 100000`, `qty = 1` unit, `commission = 20` per trade
- **Key Inputs:** `emaFastLen = 20`, `emaSlowLen = 50`, `rsiLen = 14`, `rsiFastLen = 9`, `rsiSlowLen = 100`, `stochLen = 14`, `smoothK = 3`, `smoothD = 3`, `oversoldD = 10`, `overboughtD = 90`

```openscript
version 1
strategy("EMA + Raw RSI + Stoch RSI Strategy", overlay = true, capital = input(100000, "Capital", min = 1, group = "Backtest Settings"), qty = input(1, "Order Size (Units)", min = 1, group = "Backtest Settings"), pyramiding = input(1, "Pyramiding", min = 1, group = "Backtest Settings"), commissionType = "perTrade", commission = input(20, "Commission", min = 0, group = "Backtest Settings"), slippage = input(0, "Slippage (Ticks)", min = 0, group = "Backtest Settings"), fillOn = "nextOpen")

// =====================================================
// 1. FILTER INPUTS
// =====================================================
emaFastLen = input(20, "Price Fast EMA", min = 1, group = "Trend Filter")
emaSlowLen = input(50, "Price Slow EMA", min = 1, group = "Trend Filter")

rsiLen = input(14, "Raw RSI Length", min = 1, group = "RSI Filter")
rsiFastLen = input(9, "RSI Fast SMA", min = 1, group = "RSI Filter")
rsiSlowLen = input(100, "RSI Slow SMA", min = 1, group = "RSI Filter")

// =====================================================
// 2. STOCHASTIC RSI INPUTS
// =====================================================
stochLen = input(14, "Stoch Length", min = 1, group = "Stochastic RSI")
smoothK = input(3, "Stoch K", min = 1, group = "Stochastic RSI")
smoothD = input(3, "Stoch D", min = 1, group = "Stochastic RSI")
oversoldD = input(10, "Long Entry Max D Level", min = 1, max = 50, group = "Stochastic RSI")
overboughtD = input(90, "Short Entry Min D Level", min = 50, max = 99, group = "Stochastic RSI")

// =====================================================
// 3. INDICATOR CALCULATIONS
// =====================================================
emaFast = ema(close, emaFastLen)
emaSlow = ema(close, emaSlowLen)

plot(emaFast, "EMA 20", aqua, width = 1)
plot(emaSlow, "EMA 50", orange, width = 1)

rsiVal = rsi(close, rsiLen)
rsiFast = sma(rsiVal, rsiFastLen)
rsiSlow = sma(rsiVal, rsiSlowLen)

rsiLow = lowest(rsiVal, stochLen)
rsiHigh = highest(rsiVal, stochLen)
rsiRange = rsiHigh - rsiLow
stochRaw = isNone(rsiRange) ? none : (rsiRange > 0 ? 100 * (rsiVal - rsiLow) / rsiRange : 0)

k = sma(stochRaw, smoothK)
d = sma(k, smoothD)

// =====================================================
// 4. DIRECTIONAL FILTERS
// =====================================================
longFilter = (emaFast > emaSlow) and (rsiFast > rsiSlow)
shortFilter = (emaFast < emaSlow) and (rsiFast < rsiSlow)

// =====================================================
// 5. ENTRY & EXIT CONDITIONS
// =====================================================
longEntry = longFilter and crossUp(k, d) and (d < oversoldD)
shortEntry = shortFilter and crossDown(k, d) and (d > overboughtD)

longExit = crossDown(k, d)
shortExit = crossUp(k, d)

// =====================================================
// 6. ORDER EXECUTION
// =====================================================
if pos.isLong and longExit
    close()
else if pos.isShort and shortExit
    close()
else if (pos.isFlat or pos.isLong) and longEntry
    buy(tag = "Long")
else if (pos.isFlat or pos.isShort) and shortEntry
    sell(tag = "Short")
```

---

## 7. `rsistochplaywithemandrsifilter.oscript`

- **Kind:** `strategy` (`EMA of EMA Strategy`)
- **Capital / Sizing:** `capital = 100000`, `qty = 1` unit
- **Key Inputs:** `baseLen = 24`, `refLen = 5`, `cooldownBars = 6`, `useSepBuffer = true` (`sepAtrMult = 0.15`, `atrLen = 14`), `useAdxFilter = true` (`adxLen = 14`, `adxMin = 20`), `useSl = true` (`slType = "atr"`, `slValue = 1.0`, `useWickSl = false`), `useStochKExit = true` (`longExitK = 90`, `shortExitK = 10`)

```openscript
version 1
strategy("EMA of EMA Strategy", overlay = true, capital = input(100000, "Capital", min = 1, group = "Backtest Settings"), qty = input(1, "Order Size (Units)", min = 1, group = "Backtest Settings"), pyramiding = 1, commissionType = "perTrade", commission = input(0, "Commission", min = 0, group = "Backtest Settings"), slippage = input(0, "Slippage (Ticks)", min = 0, group = "Backtest Settings"), fillOn = "nextOpen")

// =====================================================
// 1. EMA SETTINGS
// =====================================================
baseLen = input(24, "Base EMA Length", min = 1, group = "EMA Settings")
refLen = input(5, "Reference EMA Length", min = 1, group = "EMA Settings")

// =====================================================
// 2. WHIPSAW CONTROL (COOLDOWN, BUFFER & ADX)
// =====================================================
// Blocks new entries, EMA reversals, and Stoch exits for this many candles after an entry.
// Set to 0 to disable. Protective Stop Loss still triggers during cooldown.
cooldownBars = input(6, "Entry/Exit Cooldown (Bars)", min = 0, group = "Whipsaw Control")

// Deadband: Base EMA must separate from Reference EMA by at least this fraction of ATR
// before a trend flip counts. Ignores tight sideways tangles.
useSepBuffer = input(true, "Use Min Separation Buffer?", group = "Whipsaw Control")
sepAtrMult = input(0.15, "Min Separation (ATR Mult)", min = 0.01, step = 0.05, group = "Whipsaw Control")
atrLen = input(14, "ATR Length (Buffer & SL)", min = 1, group = "Whipsaw Control")

// Blocks new entries during choppy markets when ADX is at or below the threshold.
// If an open trade sees an opposite EMA flip while ADX is weak, it closes to flat without reversing.
useAdxFilter = input(true, "Use ADX Filter?", group = "ADX Filter")
adxLen = input(14, "ADX Length", min = 1, group = "ADX Filter")
adxMin = input(20, "Min ADX Level", min = 1, max = 100, group = "ADX Filter")

// =====================================================
// 3. BRIEF STOP LOSS SETTINGS
// =====================================================
useSl = input(true, "Use Stop Loss?", group = "Stop Loss")
slType = input("atr", "Stop Loss Type", options = ["atr", "points", "percent"], group = "Stop Loss")
slValue = input(1.0, "SL Value (ATR Mult / Pts / %)", min = 0.05, step = 0.05, group = "Stop Loss")
useWickSl = input(false, "Trigger SL on Candle Wick?", group = "Stop Loss")

// =====================================================
// 4. OPTIONAL STOCH K EXIT SETTINGS
// =====================================================
useStochKExit = input(true, "Use Stoch K Extreme Exit?", group = "Stoch K Exit")
rsiLen = input(14, "RSI Length", min = 1, group = "Stoch K Exit")
stochLen = input(14, "Stoch Length", min = 1, group = "Stoch K Exit")
smoothK = input(3, "Stoch K Smoothing", min = 1, group = "Stoch K Exit")
longExitK = input(90, "Long Exit K Level (>=)", min = 50, max = 100, group = "Stoch K Exit")
shortExitK = input(10, "Short Exit K Level (<)", min = 0, max = 50, group = "Stoch K Exit")

// =====================================================
// 5. INDICATOR CALCULATIONS
// =====================================================
baseEma = ema(close, baseLen)
refEma = ema(baseEma, refLen)
atrVal = atr(atrLen)
adxVal = adx(adxLen, adxLen)[0]

plot(baseEma, "Base EMA", aqua, width = 2)
plot(refEma, "Reference EMA", orange, width = 2)

rsiVal = rsi(close, rsiLen)
rsiLow = lowest(rsiVal, stochLen)
rsiHigh = highest(rsiVal, stochLen)
rsiRange = rsiHigh - rsiLow
stochRaw = isNone(rsiRange) ? none : (rsiRange > 0 ? 100 * (rsiVal - rsiLow) / rsiRange : 0)
k = sma(stochRaw, smoothK)

// =====================================================
// 6. COOLDOWN, STOP LOSS & RE-ENTRY STATE
// =====================================================
var barsSinceEntry = 999
var lockedAtr = none
var longBlocked = false
var shortBlocked = false

barsSinceEntry = barsSinceEntry + 1
cooldownReady = barsSinceEntry >= cooldownBars

if pos.isFlat
    lockedAtr = none
else if isNone(lockedAtr)
    lockedAtr = bar.isFirst ? atrVal : orElse(atrVal[1], atrVal)

slDist = slType == "atr" ? (isNone(lockedAtr) ? none : lockedAtr * slValue) : (slType == "percent" ? (pos.avgPrice * slValue / 100) : slValue)
activeStop = (pos.isFlat or isNone(slDist)) ? none : (pos.isLong ? (pos.avgPrice - slDist) : (pos.avgPrice + slDist))

plot(useSl ? activeStop : none, "Stop Loss", red, width = 1)

// =====================================================
// 7. CONDITIONS
// =====================================================
sepDist = useSepBuffer ? (isNone(atrVal) ? none : atrVal * sepAtrMult) : 0

longTrend = not isNone(baseEma) and not isNone(refEma) and not isNone(sepDist) and ((baseEma - refEma) > sepDist)
shortTrend = not isNone(baseEma) and not isNone(refEma) and not isNone(sepDist) and ((refEma - baseEma) > sepDist)

adxValid = useAdxFilter ? (not isNone(adxVal) and adxVal > adxMin) : true

if shortTrend
    longBlocked = false
if longTrend
    shortBlocked = false

longSlPrice = useWickSl ? low : close
shortSlPrice = useWickSl ? high : close

longSlHit = useSl and not isNone(activeStop) and (longSlPrice <= activeStop)
shortSlHit = useSl and not isNone(activeStop) and (shortSlPrice >= activeStop)

longStochExit = useStochKExit and not isNone(k) and (k >= longExitK)
shortStochExit = useStochKExit and not isNone(k) and (k < shortExitK)

// =====================================================
// 8. ORDER EXECUTION
// =====================================================
// Stop loss always takes priority, even during the 6-bar cooldown.
if pos.isLong and longSlHit
    close()
    longBlocked = true
    lockedAtr = none
else if pos.isShort and shortSlHit
    close()
    shortBlocked = true
    lockedAtr = none
// On an opposite EMA flip (past the buffer & cooldown): reverse if ADX is strong, otherwise just close to flat.
else if cooldownReady and pos.isLong and shortTrend
    if adxValid
        sell(tag = "Short")
        barsSinceEntry = 0
    else
        close()
    lockedAtr = none
else if cooldownReady and pos.isShort and longTrend
    if adxValid
        buy(tag = "Long")
        barsSinceEntry = 0
    else
        close()
    lockedAtr = none
else if cooldownReady and pos.isLong and longStochExit
    close()
    longBlocked = true
    lockedAtr = none
else if cooldownReady and pos.isShort and shortStochExit
    close()
    shortBlocked = true
    lockedAtr = none
else if cooldownReady and pos.isFlat and longTrend and adxValid and not longBlocked
    buy(tag = "Long")
    barsSinceEntry = 0
    lockedAtr = none
else if cooldownReady and pos.isFlat and shortTrend and adxValid and not shortBlocked
    sell(tag = "Short")
    barsSinceEntry = 0
    lockedAtr = none
```

---

## 8. `rsistochrsi.oscript`

- **Kind:** `study` (`RSI + Stochastic RSI`)
- **Key Inputs:** `rsiLength = 14`, `smoothK = 3`, `smoothD = 3`, `stochLength = 14`, `rsiMaFastLen = 6`, `rsiMaSlowLen = 34`

```openscript
version 1
study("RSI + Stochastic RSI", overlay = false, precision = 2)

// =====================================================
// RSI SETTINGS
// =====================================================
rsiLength = input(14, "RSI Length", min = 1, step = 1, group = "RSI")
rsiSource = input(close, "RSI Source", group = "RSI")

rsiVal = rsi(rsiSource, rsiLength)


// =====================================================
// STOCHASTIC RSI SETTINGS
// =====================================================
smoothK     = input(3,  "K", min = 1, step = 1, group = "Stochastic RSI")
smoothD     = input(3,  "D", min = 1, step = 1, group = "Stochastic RSI")
stochLength = input(14, "Stochastic Length", min = 1, step = 1, group = "Stochastic RSI")

rsiLow   = lowest(rsiVal, stochLength)
rsiHigh  = highest(rsiVal, stochLength)
stochRaw = rsiHigh == rsiLow ? 0.0 : 100.0 * (rsiVal - rsiLow) / (rsiHigh - rsiLow)
k        = sma(stochRaw, smoothK)
d        = sma(k, smoothD)


// =====================================================
// RSI MOVING AVERAGES (ON RAW RSI)
// =====================================================
rsiMaFastLen = input(6,  "RSI MA Fast Length", min = 1, step = 1, group = "RSI MAs")
rsiMaSlowLen = input(34, "RSI MA Slow Length", min = 1, step = 1, group = "RSI MAs")

rsiMaFast = sma(rsiVal, rsiMaFastLen)
rsiMaSlow = sma(rsiVal, rsiMaSlowLen)


// =====================================================
// CROSS CONDITION
// =====================================================
crossCond = cross(k, d)


// =====================================================
// REFERENCE LEVELS & BACKGROUND
// =====================================================
upper80 = plot(80, "80", lime, width = 1)
lower20 = plot(20, "20", lime, width = 1)
level(50, "50", fade(#787B86, 50))

fill(upper80, lower20, color = fade(blue, 95))


// =====================================================
// RSI & RSI MAs
// =====================================================
plot(rsiVal,    "RSI",              #D1C4E9, width = 2)
plot(rsiMaFast, "RSI MA Fast (6)",  #FFEB3B, width = 1)
plot(rsiMaSlow, "RSI MA Slow (34)", #FF00FF, width = 1)


// =====================================================
// STOCHASTIC RSI
// =====================================================
plot(k, "Stoch RSI K", #2962FF, width = 1)
plot(d, "Stoch RSI D", #FF9800, width = 1)


// =====================================================
// CROSS MARKER
// =====================================================
if crossCond
    signal("", color = blue, at = "above", shape = "circle")
```
