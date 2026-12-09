/**
 * Modular stress testing engine for OpenScript backtests.
 *
 * Combines two complementary layers:
 * 1. Instant trade-level robustness analysis (`analyzeTradeRobustness`):
 *    Monte Carlo permutation & bootstrap resampling plus top-winner outlier drop
 *    computed directly from an already-completed backtest's closed trades.
 * 2. Scenario re-simulation (`runStressSuite` / `runPreparedStressScenarios`):
 *    Re-runs the compiled strategy through the engine worker under adverse
 *    slippage/commission shocks, chronological regime splits, and OHLC tick jitter,
 *    then summarizes resilience into a scored verdict.
 */

import { unwrapConstant } from './backtestInputs'
import {
  type BacktestRequest,
  type Contract,
  type EngineBar,
  prepareBacktestInputs,
  runPreparedBacktest,
  type RunInstrument,
} from './backtestRun'
import {
  createBacktestWorkerPool,
  defaultPoolConcurrency,
  workersAvailable,
} from './backtestWorker'
import type { BacktestMessage, BacktestReply } from './backtestWorkerProtocol'

export interface TradeRobustnessReport {
  closedTradeCount: number
  winningTradeCount: number
  losingTradeCount: number
  baselineNetProfit: number
  baselineMaxDrawdown: number
  baselineMaxDrawdownPct: number
  baselineProfitFactor: number | null
  baselineWinRate: number | null
  longestLosingStreak: number
  monteCarlo: MonteCarloStats
  outlierDrop: OutlierDropCase[]
}

export interface MonteCarloStats {
  iterations: number
  seed: number
  /** Chronological shuffling preserves exact final P&L and isolates sequence drawdown risk. */
  sequenceMedianDrawdown: number
  sequenceP95Drawdown: number
  sequenceP99Drawdown: number
  sequenceP95DrawdownPct: number
  sequenceWorstLosingStreak: number
  /** Bootstrap resampling draws N trades with replacement to estimate P&L uncertainty. */
  bootstrapP5NetProfit: number
  bootstrapMedianNetProfit: number
  bootstrapP95NetProfit: number
  bootstrapLossProbabilityPct: number
  bootstrapSevereDrawdownPct: number
  /** Sampled terminal P&L histogram buckets (low to high) for compact visual bars. */
  histogram: HistogramBucket[]
}

export interface HistogramBucket {
  from: number
  to: number
  count: number
}

export interface OutlierDropCase {
  id: 'drop_top_1' | 'drop_top_3' | 'drop_top_5_pct'
  label: string
  removedCount: number
  removedProfit: number
  remainingNetProfit: number
  retainedProfitPct: number | null
  remainingProfitFactor: number | null
  survivesProfitable: boolean
}

export type ScenarioCategory = 'baseline' | 'friction' | 'regime' | 'noise'

export interface StressScenarioConfig {
  includeFriction?: boolean
  includeRegimeSplit?: boolean
  includeTickJitter?: boolean
  seed?: number
}

export interface StressScenarioResult {
  id: string
  category: ScenarioCategory
  label: string
  description: string
  ok: boolean
  error?: string
  barCount: number
  tradeCount: number
  netProfit: number
  returnPercent: number | null
  maxDrawdown: number
  profitFactor: number | null
  winRate: number | null
  deltaNetProfit: number
  ranMs: number
}

export interface RobustnessCheck {
  id: string
  label: string
  status: 'pass' | 'warn' | 'fail'
  detail: string
}

export interface StressScorecard {
  grade: 'Robust' | 'Moderate' | 'Fragile'
  score: number
  checks: RobustnessCheck[]
}

export interface StressSuiteProgress {
  completed: number
  total: number
  currentLabel: string
}

export interface StressSuiteResult {
  ok: boolean
  problem?: string
  symbol: string
  exchange: string
  interval: string
  currency: string
  capital: number
  tickSize: number
  barCount: number
  tradeRobustness: TradeRobustnessReport
  scenarios: StressScenarioResult[]
  breakEvenSlippageTicks: number | null
  scorecard: StressScorecard
}

export interface PreparedStressInput {
  program: unknown
  bars: EngineBar[]
  contract: Contract
  priced: BacktestMessage['contract']
  instrument: RunInstrument
  inputs: Record<string, unknown>
}

export interface CostOverrideOptions {
  extraSlippageTicks?: number
  commissionMultiplier?: number
  fallbackPerTradeCommission?: number
}

const DEFAULT_SEED = 1337
const DEFAULT_ITERATIONS = 1000

/** Deterministic Mulberry32 PRNG so Monte Carlo and tick noise stay repeatable. */
export function createSeededRng(seed: number): () => number {
  let state = seed >>> 0 || 1
  return () => {
    state = (state + 0x6d2b79f5) | 0
    let t = Math.imul(state ^ (state >>> 15), 1 | state)
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296
  }
}

function asFinite(value: unknown, fallback = 0): number {
  const num = Number(value)
  return Number.isFinite(num) ? num : fallback
}

function asNullableFinite(value: unknown): number | null {
  if (value === null || value === undefined || value === '') return null
  const num = Number(value)
  return Number.isFinite(num) ? num : null
}

/** Extract closed-trade net profits, excluding open/unrealized entries. */
export function closedTradeProfits(trades: readonly Record<string, unknown>[]): number[] {
  const profits: number[] = []
  for (const trade of trades) {
    if (trade.isOpen === true) continue
    const net = asNullableFinite(trade.netProfit)
    if (net !== null) profits.push(net)
  }
  return profits
}

/** Compute max drawdown, max losing streak, and profit factor for an ordered P&L sequence. */
function pathStats(
  pnls: readonly number[],
  capital: number
): {
  netProfit: number
  maxDrawdown: number
  maxDrawdownPct: number
  longestLosingStreak: number
  profitFactor: number | null
} {
  let equity = 0
  let peak = 0
  let maxDrawdown = 0
  let streak = 0
  let longestLosingStreak = 0
  let grossProfit = 0
  let grossLoss = 0

  for (let i = 0; i < pnls.length; i++) {
    const p = pnls[i]
    equity += p
    if (equity > peak) peak = equity
    const dd = peak - equity
    if (dd > maxDrawdown) maxDrawdown = dd

    if (p < 0) {
      streak++
      if (streak > longestLosingStreak) longestLosingStreak = streak
      grossLoss += Math.abs(p)
    } else {
      streak = 0
      if (p > 0) grossProfit += p
    }
  }

  const baseCapital = capital > 0 ? capital : 100000
  const maxDrawdownPct = (maxDrawdown / baseCapital) * 100
  const profitFactor = grossLoss > 0 ? grossProfit / grossLoss : grossProfit > 0 ? null : 0

  return {
    netProfit: equity,
    maxDrawdown,
    maxDrawdownPct,
    longestLosingStreak,
    profitFactor,
  }
}

function sortedPercentile(sorted: readonly number[], q: number): number {
  if (sorted.length === 0) return 0
  const clamped = Math.max(0, Math.min(1, q))
  const idx = Math.min(sorted.length - 1, Math.floor(clamped * (sorted.length - 1)))
  return sorted[idx]
}

function buildHistogram(values: readonly number[], buckets = 10): HistogramBucket[] {
  if (values.length === 0) return []
  let min = values[0]
  let max = values[0]
  for (let i = 1; i < values.length; i++) {
    if (values[i] < min) min = values[i]
    if (values[i] > max) max = values[i]
  }
  if (min === max) {
    return [{ from: min, to: max, count: values.length }]
  }
  const width = (max - min) / buckets
  const out: HistogramBucket[] = Array.from({ length: buckets }, (_, i) => ({
    from: min + i * width,
    to: min + (i + 1) * width,
    count: 0,
  }))
  for (const v of values) {
    const rawIdx = Math.floor((v - min) / width)
    const idx = Math.max(0, Math.min(buckets - 1, rawIdx))
    out[idx].count++
  }
  return out
}

/**
 * Run Fisher-Yates order permutations and bootstrap resampling over closed trades.
 */
export function runMonteCarloStress(
  pnls: readonly number[],
  capital: number,
  iterations = DEFAULT_ITERATIONS,
  seed = DEFAULT_SEED
): MonteCarloStats {
  const safeIterations = Math.max(10, Math.min(10000, Math.round(iterations)))
  const baseCapital = capital > 0 ? capital : 100000

  if (pnls.length === 0) {
    return {
      iterations: safeIterations,
      seed,
      sequenceMedianDrawdown: 0,
      sequenceP95Drawdown: 0,
      sequenceP99Drawdown: 0,
      sequenceP95DrawdownPct: 0,
      sequenceWorstLosingStreak: 0,
      bootstrapP5NetProfit: 0,
      bootstrapMedianNetProfit: 0,
      bootstrapP95NetProfit: 0,
      bootstrapLossProbabilityPct: 0,
      bootstrapSevereDrawdownPct: 0,
      histogram: [],
    }
  }

  const rng = createSeededRng(seed)
  const seqDrawdowns = new Array<number>(safeIterations)
  const bootNetProfits = new Array<number>(safeIterations)
  const working = pnls.slice()
  const n = pnls.length

  let worstStreak = 0
  let lossCount = 0
  let severeDdCount = 0

  for (let iter = 0; iter < safeIterations; iter++) {
    // Permutation: Fisher-Yates shuffle on working array
    for (let i = n - 1; i > 0; i--) {
      const j = Math.floor(rng() * (i + 1))
      const tmp = working[i]
      working[i] = working[j]
      working[j] = tmp
    }
    let eq = 0
    let peak = 0
    let dd = 0
    let streak = 0
    for (let i = 0; i < n; i++) {
      const val = working[i]
      eq += val
      if (eq > peak) peak = eq
      const curDd = peak - eq
      if (curDd > dd) dd = curDd
      if (val < 0) {
        streak++
        if (streak > worstStreak) worstStreak = streak
      } else {
        streak = 0
      }
    }
    seqDrawdowns[iter] = dd

    // Bootstrap: sample N trades with replacement
    let bEq = 0
    let bPeak = 0
    let bDd = 0
    for (let i = 0; i < n; i++) {
      const sample = pnls[Math.floor(rng() * n)]
      bEq += sample
      if (bEq > bPeak) bPeak = bEq
      const curDd = bPeak - bEq
      if (curDd > bDd) bDd = curDd
    }
    bootNetProfits[iter] = bEq
    if (bEq <= 0) lossCount++
    if (bDd / baseCapital >= 0.2) severeDdCount++
  }

  seqDrawdowns.sort((a, b) => a - b)
  bootNetProfits.sort((a, b) => a - b)
  const p95Dd = sortedPercentile(seqDrawdowns, 0.95)

  return {
    iterations: safeIterations,
    seed,
    sequenceMedianDrawdown: sortedPercentile(seqDrawdowns, 0.5),
    sequenceP95Drawdown: p95Dd,
    sequenceP99Drawdown: sortedPercentile(seqDrawdowns, 0.99),
    sequenceP95DrawdownPct: (p95Dd / baseCapital) * 100,
    sequenceWorstLosingStreak: worstStreak,
    bootstrapP5NetProfit: sortedPercentile(bootNetProfits, 0.05),
    bootstrapMedianNetProfit: sortedPercentile(bootNetProfits, 0.5),
    bootstrapP95NetProfit: sortedPercentile(bootNetProfits, 0.95),
    bootstrapLossProbabilityPct: (lossCount / safeIterations) * 100,
    bootstrapSevereDrawdownPct: (severeDdCount / safeIterations) * 100,
    histogram: buildHistogram(bootNetProfits, 10),
  }
}

/** Measure dependence on top luckiest winning trades by removing best K winners. */
export function analyzeOutlierDrop(
  pnls: readonly number[],
  baselineNetProfit: number
): OutlierDropCase[] {
  const indexedWinners = pnls
    .map((pnl, index) => ({ pnl, index }))
    .filter((entry) => entry.pnl > 0)
    .sort((a, b) => b.pnl - a.pnl)

  const fivePctCount =
    indexedWinners.length === 0 ? 0 : Math.max(1, Math.ceil(indexedWinners.length * 0.05))

  const specs: Array<{ id: OutlierDropCase['id']; label: string; count: number }> = [
    { id: 'drop_top_1', label: 'Drop Best 1 Trade', count: Math.min(1, indexedWinners.length) },
    { id: 'drop_top_3', label: 'Drop Best 3 Trades', count: Math.min(3, indexedWinners.length) },
    { id: 'drop_top_5_pct', label: 'Drop Top 5% Winners', count: fivePctCount },
  ]

  return specs.map((spec) => {
    const removedSet = new Set(indexedWinners.slice(0, spec.count).map((w) => w.index))
    let removedProfit = 0
    for (const entry of indexedWinners.slice(0, spec.count)) {
      removedProfit += entry.pnl
    }
    const kept = pnls.filter((_, idx) => !removedSet.has(idx))
    let grossProfit = 0
    let grossLoss = 0
    let remainingNetProfit = 0
    for (const p of kept) {
      remainingNetProfit += p
      if (p > 0) grossProfit += p
      else if (p < 0) grossLoss += Math.abs(p)
    }
    const remainingProfitFactor =
      grossLoss > 0 ? grossProfit / grossLoss : grossProfit > 0 ? null : 0
    const retainedProfitPct =
      baselineNetProfit > 0 ? (remainingNetProfit / baselineNetProfit) * 100 : null

    return {
      id: spec.id,
      label: spec.label,
      removedCount: removedSet.size,
      removedProfit,
      remainingNetProfit,
      retainedProfitPct,
      remainingProfitFactor,
      survivesProfitable: remainingNetProfit > 0,
    }
  })
}

/** Synchronous client-side stress report directly from completed run trades. */
export function analyzeTradeRobustness(
  trades: readonly Record<string, unknown>[],
  capital: number,
  iterations = DEFAULT_ITERATIONS,
  seed = DEFAULT_SEED
): TradeRobustnessReport {
  const pnls = closedTradeProfits(trades)
  const wins = pnls.filter((p) => p > 0)
  const losses = pnls.filter((p) => p < 0)
  const stats = pathStats(pnls, capital)
  const winRate = pnls.length > 0 ? (wins.length / pnls.length) * 100 : null

  return {
    closedTradeCount: pnls.length,
    winningTradeCount: wins.length,
    losingTradeCount: losses.length,
    baselineNetProfit: stats.netProfit,
    baselineMaxDrawdown: stats.maxDrawdown,
    baselineMaxDrawdownPct: stats.maxDrawdownPct,
    baselineProfitFactor: stats.profitFactor,
    baselineWinRate: winRate,
    longestLosingStreak: stats.longestLosingStreak,
    monteCarlo: runMonteCarloStress(pnls, capital, iterations, seed),
    outlierDrop: analyzeOutlierDrop(pnls, stats.netProfit),
  }
}

function resolveStrategyFieldNumber(
  program: Record<string, unknown>,
  field: unknown,
  inputs: Readonly<Record<string, unknown>>
): number {
  if (typeof field === 'number' && Number.isFinite(field)) return field
  if (field && typeof field === 'object' && 'input' in field) {
    const key = String((field as { input: unknown }).input)
    if (key in inputs) {
      const n = Number(inputs[key])
      if (Number.isFinite(n)) return n
    }
    const declaredInputs = Array.isArray(program.inputs)
      ? (program.inputs as Array<{ key?: unknown; default?: unknown }>)
      : []
    const found = declaredInputs.find((item) => item.key === key)
    if (found) {
      const def = unwrapConstant(found.default)
      if (typeof def === 'number' && Number.isFinite(def)) return def
    }
  }
  return 0
}

/** Read effective slippage ticks and commission values from a compiled program + active inputs. */
export function readProgramCosts(
  program: unknown,
  inputs: Readonly<Record<string, unknown>> = {}
): { slippageTicks: number; commission: number; commissionType: string; capital: number } {
  const progObj = (program && typeof program === 'object' ? program : {}) as Record<string, unknown>
  const meta = (progObj.meta && typeof progObj.meta === 'object' ? progObj.meta : {}) as Record<
    string,
    unknown
  >
  const strategy = (
    meta.strategy && typeof meta.strategy === 'object' ? meta.strategy : {}
  ) as Record<string, unknown>

  return {
    slippageTicks: resolveStrategyFieldNumber(progObj, strategy.slippage, inputs),
    commission: resolveStrategyFieldNumber(progObj, strategy.commission, inputs),
    commissionType: typeof strategy.commissionType === 'string' ? strategy.commissionType : 'perTrade',
    capital: resolveStrategyFieldNumber(progObj, strategy.capital, inputs) || 100000,
  }
}

/**
 * Shallow-clone a compiled program with adjusted declared slippage and commission.
 * Updates `meta.strategy` directly instead of `BacktestSettings.costs` so OS6023
 * ("two cost models at once") is never triggered even when the script declared costs.
 */
export function withStrategyCostOverride(
  program: unknown,
  inputs: Readonly<Record<string, unknown>>,
  options: CostOverrideOptions
): unknown {
  if (!program || typeof program !== 'object') return program
  const progObj = program as Record<string, unknown>
  const meta = (progObj.meta && typeof progObj.meta === 'object' ? progObj.meta : null) as Record<
    string,
    unknown
  > | null
  const strategy = (
    meta?.strategy && typeof meta.strategy === 'object' ? meta.strategy : null
  ) as Record<string, unknown> | null
  if (!meta || !strategy) return program

  const base = readProgramCosts(program, inputs)
  const extraTicks = options.extraSlippageTicks ?? 0
  const mult = options.commissionMultiplier ?? 1

  const nextSlippage = Math.max(0, Number((base.slippageTicks + extraTicks).toFixed(4)))
  let nextCommission = base.commission
  let nextCommissionType = base.commissionType

  if (base.commission > 0) {
    nextCommission = Math.max(0, Number((base.commission * mult).toFixed(4)))
  } else if (options.fallbackPerTradeCommission && options.fallbackPerTradeCommission > 0) {
    nextCommission = options.fallbackPerTradeCommission
    nextCommissionType = 'perTrade'
  }

  return {
    ...progObj,
    meta: {
      ...meta,
      strategy: {
        ...strategy,
        slippage: nextSlippage,
        commission: nextCommission,
        commissionType: nextCommissionType,
      },
    },
  }
}

function roundToTick(price: number, tickSize: number): number {
  if (!Number.isFinite(tickSize) || tickSize <= 0) return price
  const steps = Math.round(price / tickSize)
  return Number((steps * tickSize).toFixed(6))
}

/** Perturb bar OHLC values within ±maxTicks while preserving bar high/low envelope consistency. */
export function jitterBars(
  bars: readonly EngineBar[],
  tickSize: number,
  maxTicks: number,
  seed: number
): EngineBar[] {
  const safeTick = tickSize > 0 ? tickSize : 0.05
  const rng = createSeededRng(seed)

  return bars.map((bar) => {
    const jitter = () => (Math.floor(rng() * (maxTicks * 2 + 1)) - maxTicks) * safeTick
    const open = bar.open === null ? null : roundToTick(bar.open + jitter(), safeTick)
    const close = bar.close === null ? null : roundToTick(bar.close + jitter(), safeTick)
    const rawHigh = bar.high === null ? null : roundToTick(bar.high + jitter(), safeTick)
    const rawLow = bar.low === null ? null : roundToTick(bar.low + jitter(), safeTick)

    const candidates = [open, close, rawHigh, rawLow].filter(
      (v): v is number => v !== null && Number.isFinite(v)
    )
    if (candidates.length === 0) return { ...bar }

    const maxPrice = Math.max(...candidates)
    const minPrice = Math.min(...candidates)

    return {
      ...bar,
      open,
      close,
      high: rawHigh === null ? null : Math.max(rawHigh, maxPrice),
      low: rawLow === null ? null : Math.min(rawLow, minPrice),
    }
  })
}

/** Split bars chronologically into equal First Half (H1) and Second Half (H2) regimes. */
export function splitBarsChronologically(bars: readonly EngineBar[]): {
  firstHalf: EngineBar[]
  secondHalf: EngineBar[]
} {
  const mid = Math.floor(bars.length / 2)
  return {
    firstHalf: bars.slice(0, mid),
    secondHalf: bars.slice(mid),
  }
}

interface ScenarioSpec {
  id: string
  category: ScenarioCategory
  label: string
  description: string
  program: unknown
  bars: EngineBar[]
}

function resultFromReply(
  spec: ScenarioSpec,
  reply: BacktestReply | null,
  baselineNetProfit: number
): StressScenarioResult {
  if (!reply) {
    return {
      id: spec.id,
      category: spec.category,
      label: spec.label,
      description: spec.description,
      ok: false,
      error: 'Stopped',
      barCount: spec.bars.length,
      tradeCount: 0,
      netProfit: 0,
      returnPercent: null,
      maxDrawdown: 0,
      profitFactor: null,
      winRate: null,
      deltaNetProfit: -baselineNetProfit,
      ranMs: 0,
    }
  }
  if (!reply.ok) {
    return {
      id: spec.id,
      category: spec.category,
      label: spec.label,
      description: spec.description,
      ok: false,
      error: reply.code ? `${reply.code}: ${reply.message}` : reply.message,
      barCount: spec.bars.length,
      tradeCount: 0,
      netProfit: 0,
      returnPercent: null,
      maxDrawdown: 0,
      profitFactor: null,
      winRate: null,
      deltaNetProfit: -baselineNetProfit,
      ranMs: 0,
    }
  }

  const s = reply.report.summary
  const netProfit = asFinite(s.netProfit, 0)
  const rawReturn = asNullableFinite(s.returnPercent)
  const rawWinRate = asNullableFinite(s.winRate)
  return {
    id: spec.id,
    category: spec.category,
    label: spec.label,
    description: spec.description,
    ok: true,
    barCount: spec.bars.length,
    tradeCount: asFinite(s.tradeCount, 0),
    netProfit,
    returnPercent: rawReturn === null ? null : rawReturn * 100,
    maxDrawdown: asFinite(s.maxDrawdown, 0),
    profitFactor: asNullableFinite(s.profitFactor),
    winRate: rawWinRate === null ? null : rawWinRate * 100,
    deltaNetProfit: netProfit - baselineNetProfit,
    ranMs: reply.ranMs,
  }
}

/** Estimate extra slippage ticks where strategy net profit reaches zero, by linear interpolation. */
export function estimateBreakEvenSlippageTicks(
  baselineNetProfit: number,
  scenarios: readonly StressScenarioResult[]
): number | null {
  if (baselineNetProfit <= 0) return 0
  const points: Array<{ extraTicks: number; net: number }> = [{ extraTicks: 0, net: baselineNetProfit }]
  const tickMap: Record<string, number> = {
    slip_1: 1,
    slip_2: 2,
    slip_5: 5,
    slip_10: 10,
  }
  for (const s of scenarios) {
    if (s.ok && s.id in tickMap) {
      points.push({ extraTicks: tickMap[s.id], net: s.netProfit })
    }
  }
  points.sort((a, b) => a.extraTicks - b.extraTicks)

  for (let i = 1; i < points.length; i++) {
    const prev = points[i - 1]
    const curr = points[i]
    if (prev.net > 0 && curr.net <= 0) {
      const slope = prev.net - curr.net
      if (slope <= 0) return curr.extraTicks
      const fraction = prev.net / slope
      return Number((prev.extraTicks + fraction * (curr.extraTicks - prev.extraTicks)).toFixed(1))
    }
  }
  return null
}

/** Grade overall strategy resilience from trade statistics and stress scenarios. */
export function computeStressScorecard(
  robustness: TradeRobustnessReport,
  scenarios: readonly StressScenarioResult[]
): StressScorecard {
  const checks: RobustnessCheck[] = []
  let points = 0

  // 1. Sample size check (max 20)
  if (robustness.closedTradeCount >= 30) {
    points += 20
    checks.push({
      id: 'sample_size',
      label: 'Trade sample size',
      status: 'pass',
      detail: `${robustness.closedTradeCount} closed trades (>= 30)`,
    })
  } else if (robustness.closedTradeCount >= 15) {
    points += 10
    checks.push({
      id: 'sample_size',
      label: 'Trade sample size',
      status: 'warn',
      detail: `${robustness.closedTradeCount} closed trades (aim for 30+)`,
    })
  } else {
    checks.push({
      id: 'sample_size',
      label: 'Trade sample size',
      status: 'fail',
      detail: `Only ${robustness.closedTradeCount} closed trades (high statistical noise)`,
    })
  }

  // 2. Outlier concentration check (max 20)
  const drop5 = robustness.outlierDrop.find((d) => d.id === 'drop_top_5_pct')
  if (!drop5 || robustness.baselineNetProfit <= 0) {
    checks.push({
      id: 'outlier_resilience',
      label: 'Outlier dependence',
      status: 'fail',
      detail: 'Baseline run is not profitable',
    })
  } else if (drop5.survivesProfitable && (drop5.retainedProfitPct ?? 0) >= 35) {
    points += 20
    checks.push({
      id: 'outlier_resilience',
      label: 'Outlier dependence',
      status: 'pass',
      detail: `Retains ${Math.round(drop5.retainedProfitPct ?? 0)}% P&L without top 5% winners`,
    })
  } else if (drop5.survivesProfitable) {
    points += 10
    checks.push({
      id: 'outlier_resilience',
      label: 'Outlier dependence',
      status: 'warn',
      detail: 'Stays net positive, though heavy profit sits in top 5% trades',
    })
  } else {
    checks.push({
      id: 'outlier_resilience',
      label: 'Outlier dependence',
      status: 'fail',
      detail: 'Turns unprofitable when best 5% trades are removed',
    })
  }

  // 3. Friction survival check (max 20)
  const slip2 = scenarios.find((s) => s.id === 'slip_2' && s.ok)
  const slip5 = scenarios.find((s) => s.id === 'slip_5' && s.ok)
  if (!slip2 && !slip5) {
    points += 10
    checks.push({
      id: 'friction',
      label: 'Friction tolerance',
      status: 'warn',
      detail: 'Friction shock scenarios not included',
    })
  } else if ((slip5 && slip5.netProfit > 0) || (slip2 && slip2.netProfit > 0 && !slip5)) {
    points += 20
    checks.push({
      id: 'friction',
      label: 'Friction tolerance',
      status: 'pass',
      detail: slip5 ? 'Remains profitable under +5 ticks slippage' : 'Profitable under +2 ticks slippage',
    })
  } else if (slip2 && slip2.netProfit > 0) {
    points += 12
    checks.push({
      id: 'friction',
      label: 'Friction tolerance',
      status: 'warn',
      detail: 'Survives +2 ticks slippage, breaks under +5 ticks',
    })
  } else {
    checks.push({
      id: 'friction',
      label: 'Friction tolerance',
      status: 'fail',
      detail: 'Eroded below zero by +2 ticks slippage',
    })
  }

  // 4. Monte Carlo tail risk check (max 20)
  const lossProb = robustness.monteCarlo.bootstrapLossProbabilityPct
  if (robustness.closedTradeCount === 0) {
    checks.push({
      id: 'monte_carlo',
      label: 'Monte Carlo tail risk',
      status: 'fail',
      detail: 'No closed trades to resample',
    })
  } else if (lossProb <= 15 && robustness.monteCarlo.sequenceP95DrawdownPct <= 25) {
    points += 20
    checks.push({
      id: 'monte_carlo',
      label: 'Monte Carlo tail risk',
      status: 'pass',
      detail: `${lossProb.toFixed(1)}% loss risk, P95 DD ${robustness.monteCarlo.sequenceP95DrawdownPct.toFixed(1)}%`,
    })
  } else if (lossProb <= 35) {
    points += 10
    checks.push({
      id: 'monte_carlo',
      label: 'Monte Carlo tail risk',
      status: 'warn',
      detail: `${lossProb.toFixed(1)}% loss probability across bootstrap resamples`,
    })
  } else {
    checks.push({
      id: 'monte_carlo',
      label: 'Monte Carlo tail risk',
      status: 'fail',
      detail: `High loss risk (${lossProb.toFixed(1)}%) under trade resampling`,
    })
  }

  // 5. Regime split consistency (max 20)
  const h1 = scenarios.find((s) => s.id === 'regime_h1' && s.ok)
  const h2 = scenarios.find((s) => s.id === 'regime_h2' && s.ok)
  if (!h1 || !h2) {
    points += 10
    checks.push({
      id: 'regime_split',
      label: 'Period consistency',
      status: 'warn',
      detail: 'Chronological regime split not included',
    })
  } else if (h1.netProfit > 0 && h2.netProfit > 0) {
    points += 20
    checks.push({
      id: 'regime_split',
      label: 'Period consistency',
      status: 'pass',
      detail: 'Both first half and second half closed profitable',
    })
  } else if (h1.netProfit > 0 || h2.netProfit > 0) {
    points += 8
    checks.push({
      id: 'regime_split',
      label: 'Period consistency',
      status: 'warn',
      detail: 'Profitable in only one chronological half of the period',
    })
  } else {
    checks.push({
      id: 'regime_split',
      label: 'Period consistency',
      status: 'fail',
      detail: 'Unprofitable in both period halves',
    })
  }

  const grade: StressScorecard['grade'] =
    points >= 75 ? 'Robust' : points >= 45 ? 'Moderate' : 'Fragile'

  return { grade, score: points, checks }
}

/** Build ordered scenario specs cleanly so worker dispatch is uniform and concise. */
function buildScenarioSpecs(
  prepared: PreparedStressInput,
  config: StressScenarioConfig
): ScenarioSpec[] {
  const specs: ScenarioSpec[] = [
    {
      id: 'baseline',
      category: 'baseline',
      label: 'Baseline Run',
      description: 'Current settings with zero synthetic stress',
      program: prepared.program,
      bars: prepared.bars,
    },
  ]

  const baseCosts = readProgramCosts(prepared.program, prepared.inputs)
  const seed = config.seed ?? DEFAULT_SEED

  if (config.includeFriction !== false) {
    specs.push(
      {
        id: 'slip_1',
        category: 'friction',
        label: '+1 Tick Slippage',
        description: `Declared slippage + 1 tick (${prepared.contract.tickSize} pt)`,
        program: withStrategyCostOverride(prepared.program, prepared.inputs, {
          extraSlippageTicks: 1,
        }),
        bars: prepared.bars,
      },
      {
        id: 'slip_2',
        category: 'friction',
        label: '+2 Ticks Slippage',
        description: 'Moderate fill degradation (+2 ticks per fill)',
        program: withStrategyCostOverride(prepared.program, prepared.inputs, {
          extraSlippageTicks: 2,
        }),
        bars: prepared.bars,
      },
      {
        id: 'slip_5',
        category: 'friction',
        label: '+5 Ticks Slippage',
        description: 'Heavy execution shock (+5 ticks per fill)',
        program: withStrategyCostOverride(prepared.program, prepared.inputs, {
          extraSlippageTicks: 5,
        }),
        bars: prepared.bars,
      },
      {
        id: 'slip_10',
        category: 'friction',
        label: '+10 Ticks Slippage',
        description: 'Extreme illiquidity stress (+10 ticks per fill)',
        program: withStrategyCostOverride(prepared.program, prepared.inputs, {
          extraSlippageTicks: 10,
        }),
        bars: prepared.bars,
      },
      {
        id: 'comm_2x',
        category: 'friction',
        label: baseCosts.commission > 0 ? '2x Brokerage + 2t Slip' : '₹20/Order + 2t Slip',
        description:
          baseCosts.commission > 0
            ? 'Doubles declared brokerage alongside +2 ticks slippage'
            : 'Simulates ₹20/order brokerage with +2 ticks slippage',
        program: withStrategyCostOverride(prepared.program, prepared.inputs, {
          extraSlippageTicks: 2,
          commissionMultiplier: 2,
          fallbackPerTradeCommission: 20,
        }),
        bars: prepared.bars,
      }
    )
  }

  if (config.includeRegimeSplit !== false && prepared.bars.length >= 40) {
    const { firstHalf, secondHalf } = splitBarsChronologically(prepared.bars)
    specs.push(
      {
        id: 'regime_h1',
        category: 'regime',
        label: 'First Half (H1)',
        description: `Earlier chronological 50% (${firstHalf.length.toLocaleString()} bars)`,
        program: prepared.program,
        bars: firstHalf,
      },
      {
        id: 'regime_h2',
        category: 'regime',
        label: 'Second Half (H2)',
        description: `Recent chronological 50% (${secondHalf.length.toLocaleString()} bars)`,
        program: prepared.program,
        bars: secondHalf,
      }
    )
  }

  if (config.includeTickJitter !== false && prepared.bars.length >= 20) {
    specs.push(
      {
        id: 'noise_1t',
        category: 'noise',
        label: '±1 Tick OHLC Jitter',
        description: 'Perturbs bar prices by up to ±1 tick (tests fill boundary fragility)',
        program: prepared.program,
        bars: jitterBars(prepared.bars, prepared.contract.tickSize, 1, seed + 11),
      },
      {
        id: 'noise_2t',
        category: 'noise',
        label: '±2 Ticks OHLC Jitter',
        description: 'Perturbs bar prices by up to ±2 ticks across open/high/low/close',
        program: prepared.program,
        bars: jitterBars(prepared.bars, prepared.contract.tickSize, 2, seed + 29),
      }
    )
  }

  return specs
}

/**
 * Execute all stress scenarios over an already-prepared backtest dataset.
 * Uses an injectable `execute` runner so tests can pass `foldBacktest` directly.
 */
export async function runPreparedStressScenarios(
  prepared: PreparedStressInput,
  options: StressScenarioConfig & {
    monteCarloIterations?: number
    concurrency?: number
    signal?: AbortSignal
    onProgress?: (progress: StressSuiteProgress) => void
    execute?: (message: BacktestMessage, signal?: AbortSignal) => Promise<BacktestReply | null>
  } = {}
): Promise<StressSuiteResult> {
  const execute = options.execute ?? runPreparedBacktest
  const specs = buildScenarioSpecs(prepared, options)
  const results: StressScenarioResult[] = []
  const costs = readProgramCosts(prepared.program, prepared.inputs)

  let baselineNetProfit = 0
  let baselineTrades: readonly Record<string, unknown>[] = []

  const stoppedResult = (partialResults: StressScenarioResult[]): StressSuiteResult => {
    const partialRobustness = analyzeTradeRobustness(
      baselineTrades,
      costs.capital,
      options.monteCarloIterations,
      options.seed
    )
    return {
      ok: false,
      problem: 'Stress test was stopped.',
      symbol: prepared.contract.symbol,
      exchange: prepared.contract.exchange,
      interval: String(prepared.instrument.interval ?? ''),
      currency: prepared.contract.currency,
      capital: costs.capital,
      tickSize: prepared.contract.tickSize,
      barCount: prepared.bars.length,
      tradeRobustness: partialRobustness,
      scenarios: partialResults,
      breakEvenSlippageTicks: null,
      scorecard: computeStressScorecard(partialRobustness, partialResults),
    }
  }

  const useWorkerPool = !options.execute && workersAvailable() && specs.length > 0

  if (useWorkerPool) {
    if (options.signal?.aborted) {
      return stoppedResult([])
    }
    const poolSize = Math.min(
      specs.length,
      Math.max(1, Math.floor(options.concurrency ?? defaultPoolConcurrency()))
    )
    const pool = createBacktestWorkerPool(
      {
        program: prepared.program,
        bars: prepared.bars,
        contract: prepared.priced,
        instrument: prepared.instrument,
      },
      {
        concurrency: poolSize,
        fallbackExecute: execute,
      }
    )
    const replies: Array<BacktestReply | null> = new Array(specs.length).fill(null)
    let completedCount = 0

    options.onProgress?.({
      completed: 0,
      total: specs.length,
      currentLabel: `Running ${specs.length} scenarios (${pool.size} workers)`,
    })

    try {
      await Promise.all(
        specs.map(async (spec, index) => {
          if (options.signal?.aborted) return
          const reply = await pool.runJob(
            {
              inputs: prepared.inputs,
              program: spec.program,
              bars: spec.bars,
            },
            options.signal
          )
          replies[index] = reply
          completedCount += 1
          options.onProgress?.({
            completed: completedCount,
            total: specs.length,
            currentLabel: spec.label,
          })
        })
      )
    } finally {
      pool.dispose()
    }

    for (let i = 0; i < specs.length; i++) {
      const spec = specs[i]
      const reply = replies[i]
      if (!reply) continue
      if (spec.id === 'baseline' && reply.ok) {
        baselineNetProfit = asFinite(reply.report.summary.netProfit, 0)
        baselineTrades = reply.report.trades as readonly Record<string, unknown>[]
      }
      results.push(resultFromReply(spec, reply, baselineNetProfit))
    }

    if (options.signal?.aborted) {
      return stoppedResult(results)
    }
  } else {
    for (let i = 0; i < specs.length; i++) {
      const spec = specs[i]
      if (options.signal?.aborted) {
        return stoppedResult(results)
      }

      options.onProgress?.({
        completed: i,
        total: specs.length,
        currentLabel: spec.label,
      })

      const reply = await execute(
        {
          program: spec.program,
          bars: spec.bars,
          contract: prepared.priced,
          inputs: prepared.inputs,
          instrument: prepared.instrument,
        },
        options.signal
      )

      if (spec.id === 'baseline' && reply?.ok) {
        baselineNetProfit = asFinite(reply.report.summary.netProfit, 0)
        baselineTrades = reply.report.trades as readonly Record<string, unknown>[]
      }

      results.push(resultFromReply(spec, reply, baselineNetProfit))
    }
  }

  options.onProgress?.({
    completed: specs.length,
    total: specs.length,
    currentLabel: 'Complete',
  })

  const tradeRobustness = analyzeTradeRobustness(
    baselineTrades,
    costs.capital,
    options.monteCarloIterations,
    options.seed
  )

  return {
    ok: true,
    symbol: prepared.contract.symbol,
    exchange: prepared.contract.exchange,
    interval: String(prepared.instrument.interval ?? ''),
    currency: prepared.contract.currency,
    capital: costs.capital,
    tickSize: prepared.contract.tickSize,
    barCount: prepared.bars.length,
    tradeRobustness,
    scenarios: results,
    breakEvenSlippageTicks: estimateBreakEvenSlippageTicks(baselineNetProfit, results),
    scorecard: computeStressScorecard(tradeRobustness, results),
  }
}

/**
 * Fetch history once for a strategy + target and execute the complete stress test suite.
 */
export async function runStressSuite(
  request: BacktestRequest,
  options: StressScenarioConfig & {
    monteCarloIterations?: number
    concurrency?: number
    onProgress?: (progress: StressSuiteProgress) => void
  } = {}
): Promise<StressSuiteResult> {
  const prepared = await prepareBacktestInputs(request)
  if (!prepared.ok) {
    const emptyRobustness = analyzeTradeRobustness([], 100000, options.monteCarloIterations)
    return {
      ok: false,
      problem:
        prepared.problem ??
        prepared.diagnostics?.[0]?.message ??
        'Could not prepare strategy inputs for stress testing.',
      symbol: request.symbol,
      exchange: request.exchange,
      interval: request.interval,
      currency: 'INR',
      capital: 100000,
      tickSize: 0.05,
      barCount: 0,
      tradeRobustness: emptyRobustness,
      scenarios: [],
      breakEvenSlippageTicks: null,
      scorecard: computeStressScorecard(emptyRobustness, []),
    }
  }

  const suite = await runPreparedStressScenarios(prepared, {
    ...options,
    signal: request.signal,
  })
  return {
    ...suite,
    interval: request.interval,
  }
}
