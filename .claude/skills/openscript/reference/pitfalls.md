# What goes wrong, and what the compiler says about it

Every entry here was hit while writing the files in `examples/` or arrived
with a compiler upgrade. None is hypothetical, and each names the diagnostic
code you will actually see, because a code is a promise and the wording around
it is allowed to improve.

`check-pitfalls.mjs` compiles both halves of every entry below: the wrong
spelling must still produce the code named, and the fix offered must still
compile clean. Two of the claims on the first draft of this page were wrong, and
that is what caught them.

The ones that cost money are at the top. They share a shape: **the script
compiles, runs, produces a report, and the report is of a different strategy
than the one that was meant.** A compile error costs a minute. These cost a
position.

---

## The ones that compile

### `buy` and `sell` move a position by an amount; they do not set it to a side

This is the single most expensive mistake in the language, because nothing
anywhere refuses it.

```
// Long one lot. The signal turns down.
sell(qty = lots)        // now FLAT, not short
```

`sell` sold one lot. There was one lot. The position is zero. A strategy
written this way takes its long trades correctly, never takes a short, and
reports a perfectly plausible equity curve for a strategy nobody designed.

Two correct spellings, and they are **not the same call**:

```
buy(qty = lots + abs(pos.size), tag = "Up")   // one order; new size is `lots`
order.reverse()                               // two orders; new size is the old size
```

They agree only while the open size is already `lots`. After a pyramided entry,
or after somebody changes the quantity input mid-run, they part. Pick the one
whose sentence is the sentence you mean. `examples/stop-and-reverse.oscript`
uses the first and says why.

### A value that is absent is not zero, and warmup is when it happens

`sma(close, 20)` answers nothing on bars 0 to 18. Arithmetic on an absent value
is absent, and a comparison against one is absent rather than false. That
propagation is what makes warmup safe by default: a signal built on an absent
average cannot fire.

It stops being safe the moment a script supplies a number instead:

```
trend = orElse(sma(close, 200), close)    // now "above the average" on bar 0
```

That line is a 200-bar strategy that trades from bar 1, and it will look like it
works. The warmup column in [`library.md`](./library.md) is generated from the
compiler for exactly this reason: every stateful call has a bar before which it
answers nothing, and the number is stated rather than guessed.

### `highest(high, 20)` includes this bar

```
broke = close > highest(high, 20)         // almost never true
broke = close > highest(high, 20)[1]      // the high BEFORE this bar
```

The first line asks whether the close exceeded a window that already contains
this bar's high. The bug is quiet in the other direction too: a breakout that
fires on roughly the right bars for the wrong reason.

### A crossing is a bar, not a state

```
if fastLine > slowLine              // true on every bar of the move
if crossUp(fastLine, slowLine)      // true on the bar the crossing completes
```

Written the first way, an entry guarded by `pos.isFlat` still enters, once, on
whichever bar the position happened to be flat. The report is of a strategy that
enters at a random point inside the trend.

### The first bar has no previous bar

```
turnedUp = isLong and not isLong[1]                      // fires on bar 0
turnedUp = not bar.isFirst and isLong and not isLong[1]  // does not
```

On bar 0 there is no `[1]`, so a flip test can read as true whichever way the
trend happened to start, and the run opens a position on the first bar of every
backtest. It is invisible in a long test and dominant in a short one.

### A malformed `session.isIn` window compiles and never holds

```
canEnter = session.isIn("925-1500")    // compiles, and is absent on every bar
canEnter = session.isIn("0925-1500")   // HHMM-HHMM, then an optional :12345
```

Nothing checks the spelling of a window, whether it is written as a literal or
read from an input. A spec that is not `HHMM-HHMM` with an optional `:` and day
digits 1 to 7, or that names a time not on a clock (an end of `2400` is
allowed), is absent on every bar, so a strategy gated on it never enters and
nothing says why. Read the spec by eye, then backtest it and check that the
trade list has entries.

---

### Any minute timeframe reads on a chart; a deployed strategy still needs a multiple

```
quarter = req.timeframe("15", close)   // on a 10 minute chart: built from 5 minute bars
three   = req.timeframe("3", close)    // the last 3 minute bar closed by each chart bar
```

From openalgo-script 0.9.0 an intraday read is not limited to whole multiples
of the chart's interval. On `/trading` charts and in backtests, fifteen and
twenty five minutes on a ten minute chart, and three, are built from finer bars
the terminal fetches. A strategy **deployed to run on the server** still reads
whole multiples only: the runner serves no extra bars, so a fifteen minute read
on a ten minute deployment, or a three minute one, is refused when it starts.
The run log names only the engine's code (`strategies.md` lists them under "What
the server runner will not start"), not the read or the interval, and its advice
to save the script again does not help. Write a whole multiple of the interval
the strategy will be deployed on if it is going to run live.

The runner serves no other instrument either. A `req.symbol` read draws on a
`/trading` chart and in a backtest, and a deployed strategy that makes one is
refused when it starts.

Since 0.9.0 an intraday read starts at the session open, 09:15 on NSE: a sixty
minute read runs 09:15 to 10:15, as the broker's candles do. Before 0.9.0 it ran
09:15 to 09:30 and then 09:30 to 10:30, so a study written earlier that reads
10, 20, 30 or 60 minutes draws different values after the upgrade, and the new
ones are the ones that match the chart.

### The average goes inside the read

```
hourEma  = req.timeframe("1h", ema(close, 20))   // an EMA of 20 hourly closes
notThat  = ema(req.timeframe("1h", close), 20)   // an EMA of 20 CHART bars
```

Inside the read, `close` is the hourly bar's and `ema` runs on hourly bars. The
second line reads the hourly close first and then averages it over the chart's
own bars: on a 5 minute chart, twenty bars of a value that changes once an
hour. Both compile and both draw a smooth line near the price; only the first is
the line an hourly chart shows. `examples/mtf-ema-crossover.oscript` is the
shape.

### A coarse bar counts from the chart bar after it closes

The default mode is `"confirmed"`: a read holds the last coarse bar that has
closed. On NSE the 09:15 to 10:15 hourly bar enters an hourly read on the
10:15 chart bar, and from 09:15 to 10:15 the read holds the previous session's
last hourly bar. That is the read refusing to show a bar that has not
finished, which is what keeps it from repainting; the 09:15 bar is not skipped.
`mode = "developing"` follows the forming bar instead, and repaints inside it.

### On a 0.9.0 chart, a finer read whose interval the chart's divides draws nothing

```
lastMinute = req.timeframe("1m", close)   // on a 5 minute chart: absent on every bar
lastMinute = req.timeframe("1", close)    // the same read, fetched and drawn
```

A read finer than the chart whose interval divides the chart's (`"1m"` on 5
minutes, `"5m"` on 15, `"15m"` on an hour) is its own base. openalgo-script
0.9.0's chart adapter decides whether to fold the chart's own bars by comparing
the read's spelling with its base, so with the unit written out the two match,
nothing is fetched, and the read is absent while `req.error` names the
interval. A bare count of minutes is spelled differently and is fetched. A
timeframe setting (`kind = "interval"`) stores the spelled form, so a trader who
picks such an interval in the settings dialog meets this too. Backtests on
`/trading` fetch these reads. The chart fix is in the openscript repository for
its next release; delete this entry when the pin moves past 0.9.0.

### A crossing level kept in `var` can be weeks old

```
var crossLevel: number = none
if crossUp(fast, slow)
    crossLevel = slow
plot(crossLevel, "Level", lime, style = "step")   // holds the last crossing for ever
```

A `var` keeps its value until something replaces it, so on a trending
instrument the last crossing can be weeks back and far from the price. The
chart scales to show every plotted value, so one old level squashes the
candles into a strip. Count the bars since the crossing and plot `none` past a
limit, as `examples/mtf-ema-crossover.oscript` does with `sinceCross`.

## The warnings, which do not stop a thing

A warning compiles, emits a program, and installs. Nobody is stopped. These are
the ones to read rather than clear.

### `OS8001`: a stateful call inside a branch

```
if close > open
    trendLine = sma(close, 20)    // warning, and the script still runs
```

> `sma` advances only on the bars where this branch runs, and is absent on the
> rest.

A stateful call has to see every bar to be correct. One that runs on some bars
holds a different history than its length says, so the number it answers is the
20-bar average of a series that skipped bars: not the average of anything a
reader would name. Compute it at the top level and branch on the result:

```
trendLine = sma(close, 20)
plot(close > open ? trendLine : none, "Trend", red)
```

### `OS8005`: a `"lookahead"` read, and a mode written third is a mode

```
dayHigh = req.timeframe("1D", high, "lookahead")   // OS8005
dayHigh = req.timeframe("1D", high)                // the last finished day
```

A lookahead read answers a higher timeframe bar's **final** value from that
bar's first chart bar: the day's high is known at the open. Since 0.6.0 a
backtest reads it that way too (it used to answer the day so far, so such a
report changes on upgrade), and a strategy that trades on one reports trades
nobody could have taken. Drop the mode unless the study is a picture of what the
higher bar went on to do, and never trade from one.

The mode is the third argument of `req.timeframe` and the fifth of
`req.symbol`, written positionally or as `mode =`. Before 0.8.1 a positional
mode was accepted and ignored, so the first line above ran confirmed and said
nothing; it now runs as written. A positional mode that is not one of the three
words written out, one taken from an input for instance, is `OS3003`.

A program compiled before 0.8.1 keeps the mode it was compiled with. The chart
compiles the source afresh and the runner reads the stored program, so until a
script that writes its mode positionally is reinstalled with
`validate.mjs --install`, the two run different modes.

### `OS8019`: a deleted drawing is still held

```
var zones: array<box> = []
push(zones, draw.box(time, low, time, high))
if size(zones) > 20
    draw.delete(element(zones, 0))   // OS8019: zones still holds it
    shift(zones)                     // and now it does not
```

`draw.delete` removes the object and touches neither the name nor the array
element that refers to it, which is left stale rather than `none`. The next call
that reaches the stale one stops the bar, usually many bars later. Take the element out of the array with the
delete, or assign `none` to the name on the same path.

### `OS8010` and `OS8018`: assigned and never read, declared and never read

An input declared and never read still appears in the settings dialog, so a
trader changes it and nothing happens. Usually it means a line was renamed and
its use was not.

---

## The ones the compiler refuses

### `OS2020`: the name is real and the call is not

Ninety five of the 350 described names are **planned and not implemented in this
version**, and they are marked in [`library.md`](./library.md). The library
describes a name whether or not a version implements it, so the name resolving
is not a promise that it compiles.

The one most likely to be reached for by accident:

```
buy(qty = order.qtyForRisk(risk, entry, stop))   // OS2020
```

It reads exactly like the call you want. What it would compute is one division,
so write that:

```
units = max(1, floor(risk / stopDistance))
```

Whole families are planned: all of `leg.*`, all of `book.*`, all of `pos.*`
except `pos.size`, `pos.avgPrice`, `pos.isFlat`, `pos.isLong` and `pos.isShort`
(so `pos.equity`, `pos.netProfit`, `pos.winRate` and `pos.barsHeld` are
planned), and most of `order.*` beyond `place`, `bracket` and `reverse`.
A strategy that wants to read its own equity mid-run cannot, in this version.

**Do not reach for the nearest name that compiles.** A neighbour computes
something else, and a report that quietly changes meaning is worse than one that
refuses to build.

### `OS3002`: `order.bracket` has no `stop` or `target`

```
order.bracket("Break", stop = stopAt, target = targetAt)      // OS3002, twice
order.bracket("Break", loss = stopDistance, profit = target)  // correct
```

`profit` and `loss` are **distances from the entry**, in the instrument's own
price units, not prices. The distance spelling is the whole of this call; the
absolute spelling lives on `exit`. Giving both for the same side is `OS3010`.

### `OS2010`: a value is not a function

```
if session.isLastBar()    // OS2010: series bool, not a function
if session.isLastBar      // correct
```

Read a signature from [`library.md`](./library.md) rather than from a habit of
adding parentheses. `bar.isFirst`, `pos.isFlat`, `pos.isLong`, `pos.isShort`,
`session.isLastBar` and `session.isFirstBar` are all values.

### `OS2002`: the library already has that name

```
avg = sma(close, 20)      // OS2002: avg is already declared at line built-in
trendLine = sma(close, 20)
```

350 names are taken, and the short obvious ones are the taken ones. `avg`,
`log`, `max`, `min`, `cross`, `sum`, `median`, `change`, `signal`, `size`,
`count` and `level` are all library names, and every one of those is a word
somebody reaches for when naming a variable. The message names the collision,
and the second error that usually follows it (`OS2014`) is the shadowed name
being used where a value was expected.

`range`, `trend`, `mid`, `upper`, `lower`, `width`, `spread`, `slope`, `gap`
and `body` are free, if a name that reads like the thing is wanted.

### `OS7016`: a `close` tag must name a tag an order was placed with

```
close(tag = "Square off")   // OS7016: no order in this file uses that tag
close()                     // flattens the whole leg
```

`close(tag)` closes **the part of the position that tag entered**. A tag no
order was placed with can never name a part of one, so the call would send
nothing on every bar and say nothing. A square off wants the whole leg.

### `OS3023`: do not write `leg` in a file that declares none

Leg declarations are planned, so **every** `leg` argument meets `OS3023` in this
version. The fix is to take the argument out, not to change its value.

### `OS3006` and `OS3007`: `plot`, `fill` and `input` are top level only

```
if show
    fill(upper, lower, blue)    // OS3006
```

Nothing may make a plot or a fill conditional on a branch, because the chart
needs the same columns on every bar. Make the **value** conditional instead, and
`none` is how a bar carries nothing:

```
upper = plot(show ? high : none, "Upper", blue)
lower = plot(show ? low : none, "Lower", blue)
fill(upper, lower, blue)
```

`input` is `OS3007` for the same reason and a stronger one: the settings dialog
is built from the inputs a file declares, so an input inside a branch is an
input that exists on some bars.

### `OS3025`: a declaration option cannot be an expression over an input

This one is worth knowing before it happens, because the boundary is not
guessable from the call:

```
plot(close, "c", aqua, width = n)        // fine: one input, carried as a reference
plot(close, "c", aqua, width = n + 1)    // OS3025
plot(close, "c", close > open ? lime : red)   // fine: colour varies per bar
fill(u, l, blue, opacity = show ? 0.3 : 0)    // OS3025
fill(u, l, show ? blue : none, opacity = 0.3) // fine: the colour switches it off
```

A **colour** may vary bar by bar, which is how a line or a band is coloured by
condition. A declaration option such as `width`, `opacity`, `precision` or a
grid's `position` may not: it is fixed before bar 0, the compiled program holds
a value or a reference to one input, and an expression is neither. Compute it
before the call, or declare the input to hold the final number. An input's own
default, `min` and `max` may not read another input at all.

The same line also reports `OS6018`, whose message calls it a compiler defect
when nothing else was reported. Beside `OS3025` it is not one: fix the `OS3025`
and both go.

`style` is stricter: it is `OS3026` even as the whole of an input, because the
compiled program holds it as a plain string. Write it out.

```
plot(close, "c", aqua, style = st)       // OS3026, st = input("line", ...)
plot(close, "c", aqua, style = "step")   // correct
```

### `OS3020`: `fill` takes plot handles, not titles

```
fill("Upper", "Lower", blue)      // OS3020
upper = plot(u, "Upper", blue)
lower = plot(l, "Lower", blue)
fill(upper, lower, blue)          // correct
```

### `OS1018`: `:=` is not an operator; a `var` is reassigned with `=`

```
var held = 0.0
if close > open
    held := close         // OS1018: Unexpected : after the end of this statement
    held = close          // correct
```

`var` makes the name keep its value from bar to bar, and every later `=` writes
it. There is no second assignment operator. A file full of these also warns
that the plot is absent on every bar, because none of the assignments parsed:
fix the `OS1018` lines and the warning goes with them.

### `OS3008`: a `signal` shape is one of ten words

```
signal("BUY", color = lime, at = "below", shape = "labelUp")   // OS3008
signal("BUY", color = lime, at = "below", shape = "label")     // correct
```

The shapes are `label`, `arrowUp`, `arrowDown`, `triangleUp`, `triangleDown`,
`circle`, `square`, `diamond`, `cross` and `flag`. The side is `at`, never part
of the shape's name, which is why `labelUp` and `labelDown` do not exist.

### `OS7001`: `pos`, `buy`, `sell`, `close(tag)` and `order.*` need a strategy

A `study()` file has no position, so none of these exist in it. If the file is
meant to trade, it declares `strategy()`; if it is meant to draw, it does not
get to place orders. There is no third thing.

---

## The three that are not about the language

### `log` is the natural logarithm

```
log("entered long")     // OS3011: log's x is number; string was given
print("entered long")   // writes to the script's log
```

The logging call is `print(value)`, which writes a value to the script's log
with the bar's time. `alert(message, id, title, frequency)` is for telling
somebody something: it goes to the platform's alert delivery, not to a log.

### There are nineteen colours, and `transparent` is not one of them

`aqua black blue brown fuchsia gray green lime maroon navy olive orange pink
purple red silver teal white yellow`. Anything else is `OS2001`. To make
something disappear on a bar, give it `none` rather than looking for a colour
that is not there.

### The source and the compiled program are one change

`strategies/openscript/` holds `<name>.oscript` and `<name>.oscript.program.json`
beside it, and **the runner reads only the program.** A source with no program is
a strategy that cannot start; a program built from different text is a run
executing one script while a trader reads another. `validate.mjs --install`
writes both from one compile, or neither. Never write either file by hand.
