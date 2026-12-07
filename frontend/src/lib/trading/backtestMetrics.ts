/**
 * Comprehensive backtest & risk analytics computed from a run's summary,
 * closed trades, and equity curve.
 *
 * Works both on live `BacktestOutcome` objects (full-resolution equity) and
 * archived `ArchivedBacktestDetail` rows (falling back gracefully when older
 * runs lack precomputed `summary.analytics`).
 */

export interface SideMetrics {
  count: number
  wins: number
  losses: number
  scratches: number
  netProfit: number
  grossProfit: number
  grossLoss: number
  winRate: number | null
  profitFactor: number | null
  expectancy: number | null
  averageWin: number | null
  averageLoss: number | null
  payoffRatio: number | null
  largestWin: number
  largestLoss: number
  averageBarsHeld: number | null
  avgMfe: number | null
  avgMae: number | null
}

export interface BacktestMetrics {
  // Performance
  capital: number
  currency: string
  netProfit: number
  returnPercent: number
  grossProfit: number
  grossLoss: number
  charges: number
  cagrPercent: number | null
  profitFactor: number | null
  recoveryFactor: number | null

  // Trade statistics & averages
  tradeCount: number
  openTradeCount: number
  wins: number
  losses: number
  scratches: number
  winRate: number | null
  expectancy: number | null
  expectancyStandardError: number | null
  averageWin: number | null
  averageLoss: number | null
  payoffRatio: number | null
  largestWin: number
  largestLoss: number
  maxConsecutiveWins: number
  maxConsecutiveLosses: number
  averageBarsHeld: number | null
  avgBarsWin: number | null
  avgBarsLoss: number | null
  timeInMarketPercent: number | null
  avgMfe: number | null
  avgMae: number | null
  halfKellyPercent: number | null

  // Risk & return ratios
  sharpeRatio: number | null
  sortinoRatio: number | null
  calmarRatio: number | null
  annualizedVolatilityPercent: number | null
  maxDrawdown: number
  maxDrawdownPercent: number | null
  longestDrawdownBars: number | null
  maxRunUp: number | null
  maxRunUpPercent: number | null
  ulcerIndex: number | null
  var95Percent: number | null
  cvar95Percent: number | null
  bestDayPercent: number | null
  worstDayPercent: number | null
  sqn: number | null
  skewness: number | null

  // Directional breakdown
  long: SideMetrics
  short: SideMetrics
}

const TRADING_DAYS = 252
const MS_PER_DAY = 86_400_000

function num(value: unknown): number | null {
  if (value === null || value === undefined || value === '') return null
  const n = Number(value)
  return Number.isFinite(n) ? n : null
}

function mean(xs: readonly number[]): number {
  let sum = 0
  for (let i = 0; i < xs.length; i++) sum += xs[i]
  return sum / xs.length
}

function sampleStdev(xs: readonly number[]): number {
  if (xs.length < 2) return 0
  const m = mean(xs)
  let ss = 0
  for (let i = 0; i < xs.length; i++) {
    const d = xs[i] - m
    ss += d * d
  }
  return Math.sqrt(ss / (xs.length - 1))
}

function dateKeyInZone(ms: number, timeZone: string): string {
  try {
    return new Intl.DateTimeFormat('en-CA', {
      timeZone,
      year: 'numeric',
      month: '2-digit',
      day: '2-digit',
    }).format(new Date(ms))
  } catch {
    return new Date(ms).toISOString().slice(0, 10)
  }
}

function computeSideMetrics(
  closedTrades: readonly Record<string, unknown>[],
  side: 'long' | 'short'
): SideMetrics {
  const filtered = closedTrades.filter(
    (t) => String(t.side ?? '').toLowerCase() === side
  )
  let wins = 0
  let losses = 0
  let scratches = 0
  let netProfit = 0
  let grossProfit = 0
  let grossLoss = 0
  let sumWin = 0
  let sumLoss = 0
  let largestWin = 0
  let largestLoss = 0
  let barsSum = 0
  let barsCount = 0
  let mfeSum = 0
  let mfeCount = 0
  let maeSum = 0
  let maeCount = 0

  for (const t of filtered) {
    const net = num(t.netProfit) ?? 0
    const gross = num(t.grossProfit)
    netProfit += net
    if (net > 0) {
      wins++
      sumWin += net
      if (net > largestWin) largestWin = net
      grossProfit += gross !== null ? gross : net
    } else if (net < 0) {
      losses++
      const absNet = Math.abs(net)
      sumLoss += absNet
      if (absNet > largestLoss) largestLoss = absNet
      grossLoss += gross !== null ? Math.abs(gross) : absNet
    } else {
      scratches++
    }

    const bars = num(t.barsHeld)
    if (bars !== null) {
      barsSum += bars
      barsCount++
    }
    const mfe = num(t.maxFavourable)
    if (mfe !== null) {
      mfeSum += mfe
      mfeCount++
    }
    const mae = num(t.maxAdverse)
    if (mae !== null) {
      maeSum += mae
      maeCount++
    }
  }

  const count = filtered.length
  const decided = wins + losses
  const winRate = decided > 0 ? wins / decided : null
  const averageWin = wins > 0 ? sumWin / wins : null
  const averageLoss = losses > 0 ? sumLoss / losses : null
  const payoffRatio =
    averageWin !== null && averageLoss !== null && averageLoss > 0
      ? averageWin / averageLoss
      : null
  const profitFactor =
    grossLoss > 0 ? grossProfit / grossLoss : grossProfit > 0 ? null : 0
  const expectancy = count > 0 ? netProfit / count : null

  return {
    count,
    wins,
    losses,
    scratches,
    netProfit,
    grossProfit,
    grossLoss,
    winRate,
    profitFactor,
    expectancy,
    averageWin,
    averageLoss,
    payoffRatio,
    largestWin,
    largestLoss,
    averageBarsHeld: barsCount > 0 ? barsSum / barsCount : null,
    avgMfe: mfeCount > 0 ? mfeSum / mfeCount : null,
    avgMae: maeCount > 0 ? maeSum / maeCount : null,
  }
}

export function computeBacktestMetrics(input: {
  summary?: Record<string, unknown> | null
  analysis?: Record<string, unknown> | null
  trades?: readonly Record<string, unknown>[]
  equity?: readonly Record<string, unknown>[]
  timeZone?: string
}): BacktestMetrics {
  const s = input.summary ?? {}
  const precomputed =
    s.analytics && typeof s.analytics === 'object' && !Array.isArray(s.analytics)
      ? (s.analytics as Partial<BacktestMetrics>)
      : null

  const trades = input.trades ?? []
  const equity = input.equity ?? []
  const timeZone = input.timeZone ?? 'Asia/Kolkata'

  const closedTrades = trades.filter((t) => t.isOpen !== true)
  const closedNets: number[] = []
  let winBarsSum = 0
  let winBarsCount = 0
  let lossBarsSum = 0
  let lossBarsCount = 0
  let mfeSum = 0
  let mfeCount = 0
  let maeSum = 0
  let maeCount = 0

  for (const t of closedTrades) {
    const net = num(t.netProfit)
    if (net === null) continue
    closedNets.push(net)
    const bars = num(t.barsHeld)
    if (bars !== null) {
      if (net > 0) {
        winBarsSum += bars
        winBarsCount++
      } else if (net < 0) {
        lossBarsSum += bars
        lossBarsCount++
      }
    }
    const mfe = num(t.maxFavourable)
    if (mfe !== null) {
      mfeSum += mfe
      mfeCount++
    }
    const mae = num(t.maxAdverse)
    if (mae !== null) {
      maeSum += mae
      maeCount++
    }
  }

  // Consecutive streaks in closing order (fallback when analysis is absent)
  const orderedForStreaks = [...closedTrades].sort((a, b) => {
    const ca = num(a.closedOnBar) ?? num(a.closedAt) ?? num(a.index) ?? 0
    const cb = num(b.closedOnBar) ?? num(b.closedAt) ?? num(b.index) ?? 0
    return ca - cb
  })
  let curWinStreak = 0
  let curLossStreak = 0
  let calcMaxWinStreak = 0
  let calcMaxLossStreak = 0
  for (const t of orderedForStreaks) {
    const net = num(t.netProfit) ?? 0
    if (net > 0) {
      curWinStreak++
      curLossStreak = 0
      if (curWinStreak > calcMaxWinStreak) calcMaxWinStreak = curWinStreak
    } else if (net < 0) {
      curLossStreak++
      curWinStreak = 0
      if (curLossStreak > calcMaxLossStreak) calcMaxLossStreak = curLossStreak
    } else {
      curWinStreak = 0
      curLossStreak = 0
    }
  }

  const analysis = input.analysis ?? null
  const capital = num(s.capital) ?? 100000
  const currency = typeof s.currency === 'string' && s.currency ? s.currency : 'INR'
  const netProfit = num(s.netProfit) ?? 0
  const returnPercent = num(s.returnPercent) ?? (capital > 0 ? netProfit / capital : 0)
  const grossProfit = num(s.grossProfit) ?? 0
  const grossLoss = num(s.grossLoss) ?? 0
  const charges = num(s.charges) ?? 0
  const profitFactor = num(s.profitFactor)

  const tradeCount = num(s.tradeCount) ?? closedTrades.length
  const openTradeCount =
    num(s.openTradeCount) ?? trades.filter((t) => t.isOpen === true).length
  const wins = num(s.wins) ?? closedNets.filter((n) => n > 0).length
  const losses = num(s.losses) ?? closedNets.filter((n) => n < 0).length
  const scratches = num(s.scratches) ?? closedNets.filter((n) => n === 0).length
  const winRate =
    num(s.winRate) ?? (wins + losses > 0 ? wins / (wins + losses) : null)
  const expectancy =
    num(s.expectancy) ?? (closedNets.length > 0 ? mean(closedNets) : null)
  const expectancyStandardError =
    num(s.expectancyStandardError) ??
    (closedNets.length >= 2
      ? sampleStdev(closedNets) / Math.sqrt(closedNets.length)
      : null)

  const averageWin =
    num(s.averageWin) ??
    (wins > 0
      ? mean(closedNets.filter((n) => n > 0))
      : null)
  const averageLoss =
    num(s.averageLoss) ??
    (losses > 0
      ? mean(closedNets.filter((n) => n < 0).map((n) => Math.abs(n)))
      : null)
  const payoffRatio =
    averageWin !== null && averageLoss !== null && averageLoss > 0
      ? averageWin / averageLoss
      : null

  const largestWin =
    num(analysis?.largestWin) ??
    closedNets.reduce((best, n) => (n > best ? n : best), 0)
  const largestLoss =
    num(analysis?.largestLoss) ??
    closedNets.reduce((worst, n) => (n < 0 && Math.abs(n) > worst ? Math.abs(n) : worst), 0)

  const maxConsecutiveWins =
    num(analysis?.maxConsecutiveWins) ??
    precomputed?.maxConsecutiveWins ??
    calcMaxWinStreak
  const maxConsecutiveLosses =
    num(analysis?.maxConsecutiveLosses) ??
    precomputed?.maxConsecutiveLosses ??
    calcMaxLossStreak

  const maxDrawdown = num(s.maxDrawdown) ?? 0
  const maxDrawdownPercent = num(s.maxDrawdownPercent)
  const longestDrawdownBars = num(s.longestDrawdownBars)
  const maxRunUp = num(s.maxRunUp)
  const maxRunUpPercent = num(s.maxRunUpPercent)
  const recoveryFactor =
    maxDrawdown < 0 ? netProfit / Math.abs(maxDrawdown) : null

  const averageBarsHeld = num(s.averageBarsHeld)
  const barsInMarket = num(s.barsInMarket)
  const barCount = num(s.barCount)
  const timeInMarketPercent =
    barsInMarket !== null && barCount !== null && barCount > 0
      ? (barsInMarket / barCount) * 100
      : null

  const halfKellyPercent =
    winRate !== null && payoffRatio !== null && payoffRatio > 0
      ? ((winRate - (1 - winRate) / payoffRatio) / 2) * 100
      : null

  // Daily equity returns & Ulcer Index
  let cagrPercent: number | null = precomputed?.cagrPercent ?? null
  let sharpeRatio: number | null = precomputed?.sharpeRatio ?? null
  let sortinoRatio: number | null = precomputed?.sortinoRatio ?? null
  let calmarRatio: number | null = precomputed?.calmarRatio ?? null
  let annualizedVolatilityPercent: number | null =
    precomputed?.annualizedVolatilityPercent ?? null
  let ulcerIndex: number | null = precomputed?.ulcerIndex ?? null
  let var95Percent: number | null = precomputed?.var95Percent ?? null
  let cvar95Percent: number | null = precomputed?.cvar95Percent ?? null
  let bestDayPercent: number | null = precomputed?.bestDayPercent ?? null
  let worstDayPercent: number | null = precomputed?.worstDayPercent ?? null

  if (equity.length >= 2 && sharpeRatio === null) {
    const dailyCloses: number[] = []
    let prevDate = ''
    let firstTime: number | null = null
    let lastTime: number | null = null
    let firstEq: number | null = null
    let lastEq: number | null = null
    let ddSqSum = 0
    let ddCount = 0

    for (const pt of equity) {
      const t = num(pt.time)
      const eq = num(pt.equity)
      const ddPct = num(pt.drawdownPercent)
      if (ddPct !== null) {
        const pct = ddPct * 100
        ddSqSum += pct * pct
        ddCount++
      }
      if (t === null || eq === null) continue
      if (firstTime === null) {
        firstTime = t
        firstEq = eq
      }
      lastTime = t
      lastEq = eq
      const dKey = dateKeyInZone(t, timeZone)
      if (dKey !== prevDate) {
        dailyCloses.push(eq)
        prevDate = dKey
      } else {
        dailyCloses[dailyCloses.length - 1] = eq
      }
    }

    if (ddCount > 0) {
      ulcerIndex = Math.sqrt(ddSqSum / ddCount)
    }

    if (
      firstTime !== null &&
      lastTime !== null &&
      firstEq !== null &&
      lastEq !== null &&
      firstEq > 0 &&
      lastEq > 0
    ) {
      const spanDays = (lastTime - firstTime) / MS_PER_DAY
      if (spanDays >= 30) {
        cagrPercent = (Math.pow(lastEq / firstEq, 365.25 / spanDays) - 1) * 100
        if (maxDrawdownPercent !== null && maxDrawdownPercent < 0) {
          calmarRatio = cagrPercent / Math.abs(maxDrawdownPercent * 100)
        }
      }
    }

    if (dailyCloses.length >= 2) {
      const dailyReturns: number[] = []
      for (let i = 1; i < dailyCloses.length; i++) {
        const prev = dailyCloses[i - 1]
        const cur = dailyCloses[i]
        if (prev > 0) dailyReturns.push((cur - prev) / prev)
      }

      if (dailyReturns.length >= 1) {
        bestDayPercent = Math.max(...dailyReturns) * 100
        worstDayPercent = Math.min(...dailyReturns) * 100
      }

      if (dailyReturns.length >= 5) {
        const avg = mean(dailyReturns)
        const sd = sampleStdev(dailyReturns)
        annualizedVolatilityPercent = sd * Math.sqrt(TRADING_DAYS) * 100
        if (sd > 0) {
          sharpeRatio = (avg / sd) * Math.sqrt(TRADING_DAYS)
        }
        let downSqSum = 0
        for (const r of dailyReturns) {
          if (r < 0) downSqSum += r * r
        }
        const downsideDev = Math.sqrt(downSqSum / dailyReturns.length)
        if (downsideDev > 0) {
          sortinoRatio = (avg / downsideDev) * Math.sqrt(TRADING_DAYS)
        }
      }

      if (dailyReturns.length >= 10) {
        const sorted = [...dailyReturns].sort((a, b) => a - b)
        const idx = Math.max(0, Math.floor(0.05 * (sorted.length - 1)))
        const var5 = sorted[idx]
        var95Percent = var5 * 100
        const tail = sorted.slice(0, idx + 1)
        cvar95Percent = mean(tail) * 100
      }
    }
  }

  // SQN & Skewness over closed trades
  let sqn: number | null = precomputed?.sqn ?? null
  let skewness: number | null = precomputed?.skewness ?? null
  if (closedNets.length >= 10) {
    const m = mean(closedNets)
    const sd = sampleStdev(closedNets)
    if (sd > 0) {
      if (sqn === null) {
        sqn = (Math.sqrt(Math.min(closedNets.length, 100)) * m) / sd
      }
      if (skewness === null) {
        const n = closedNets.length
        let m3 = 0
        for (const x of closedNets) m3 += Math.pow((x - m) / sd, 3)
        skewness = (n / ((n - 1) * (n - 2))) * m3
      }
    }
  }

  return {
    capital,
    currency,
    netProfit,
    returnPercent,
    grossProfit,
    grossLoss,
    charges,
    cagrPercent,
    profitFactor,
    recoveryFactor,
    tradeCount,
    openTradeCount,
    wins,
    losses,
    scratches,
    winRate,
    expectancy,
    expectancyStandardError,
    averageWin,
    averageLoss,
    payoffRatio,
    largestWin,
    largestLoss,
    maxConsecutiveWins,
    maxConsecutiveLosses,
    averageBarsHeld,
    avgBarsWin: winBarsCount > 0 ? winBarsSum / winBarsCount : null,
    avgBarsLoss: lossBarsCount > 0 ? lossBarsSum / lossBarsCount : null,
    timeInMarketPercent,
    avgMfe: mfeCount > 0 ? mfeSum / mfeCount : null,
    avgMae: maeCount > 0 ? maeSum / maeCount : null,
    halfKellyPercent,
    sharpeRatio,
    sortinoRatio,
    calmarRatio,
    annualizedVolatilityPercent,
    maxDrawdown,
    maxDrawdownPercent,
    longestDrawdownBars,
    maxRunUp,
    maxRunUpPercent,
    ulcerIndex,
    var95Percent,
    cvar95Percent,
    bestDayPercent,
    worstDayPercent,
    sqn,
    skewness,
    long: computeSideMetrics(closedTrades, 'long'),
    short: computeSideMetrics(closedTrades, 'short'),
  }
}

/** Attach computed analytics onto `summary` so archived runs keep full-resolution risk ratios. */
export function attachAnalyticsToSummary(
  summary: Record<string, unknown>,
  metrics: BacktestMetrics
): Record<string, unknown> {
  return {
    ...summary,
    analytics: {
      cagrPercent: metrics.cagrPercent,
      sharpeRatio: metrics.sharpeRatio,
      sortinoRatio: metrics.sortinoRatio,
      calmarRatio: metrics.calmarRatio,
      annualizedVolatilityPercent: metrics.annualizedVolatilityPercent,
      ulcerIndex: metrics.ulcerIndex,
      var95Percent: metrics.var95Percent,
      cvar95Percent: metrics.cvar95Percent,
      bestDayPercent: metrics.bestDayPercent,
      worstDayPercent: metrics.worstDayPercent,
      sqn: metrics.sqn,
      skewness: metrics.skewness,
      maxConsecutiveWins: metrics.maxConsecutiveWins,
      maxConsecutiveLosses: metrics.maxConsecutiveLosses,
    },
  }
}
