/**
 * Multi-parameter sweep & 2D heatmap analysis for OpenScript strategies.
 *
 * Designed to stay lightweight on CPU:
 * - Compiles the strategy and fetches `/history` once via `prepareBacktestInputs`.
 * - Re-folds combinations sequentially on a single worker thread with cancellation.
 * - Enforces a configurable combination cap (`MAX_SWEEP_RUNS = 200`) with optional
 *   deterministic seeded subsampling when a grid exceeds the ceiling.
 */

import {
  defaultValueOf,
  type InputDeclaration,
  type InputValue,
  unwrapConstant,
} from './backtestInputs'
import {
  type BacktestRequest,
  prepareBacktestInputs,
  runPreparedBacktest,
} from './backtestRun'
import {
  createBacktestWorkerPool,
  defaultPoolConcurrency,
  workersAvailable,
} from './backtestWorker'
import type { BacktestMessage, BacktestReply } from './backtestWorkerProtocol'
import { createSeededRng, type PreparedStressInput } from './backtestStress'

export const MAX_SWEEP_RUNS = 200
export const ALL_SLICE_VALUE = '__ALL__'

export type SweepMetric =
  | 'netProfit'
  | 'profitFactor'
  | 'winRatePct'
  | 'returnToDrawdown'
  | 'maxDrawdown'

export type SweepAxisConfig =
  | {
      key: string
      label: string
      group: string
      kind: 'number'
      min: number
      max: number
      step: number
      declaredMin: number | null
      declaredMax: number | null
      integerOnly: boolean
    }
  | {
      key: string
      label: string
      group: string
      kind: 'select' | 'bool'
      values: InputValue[]
      allOptions: InputValue[]
    }

export interface SweepCombination {
  id: string
  values: Record<string, InputValue>
}

export interface SweepGridResult {
  totalCount: number
  truncated: boolean
  combinations: SweepCombination[]
}

export interface SweepRunResult {
  id: string
  comboKey?: string
  values: Record<string, InputValue>
  ok: boolean
  error?: string
  tradeCount: number
  netProfit: number
  returnPercentPct: number | null
  maxDrawdown: number
  profitFactor: number | null
  winRatePct: number | null
  returnToDrawdown: number | null
  maxCapitalUsed?: number | null
  avgCapitalUsed?: number | null
  totalLotsTraded?: number | null
  avgWin?: number | null
  avgLoss?: number | null
  ranMs: number
}

export interface SweepProgress {
  completed: number
  total: number
  currentLabel: string
}

export interface AxisRangeBound {
  min?: number | null
  max?: number | null
}

export interface SweepSavedSettings {
  selectedKeys?: string[]
  axisConfigs?: Record<string, SweepAxisConfig>
  batchLimit?: number
  concurrency?: number
  showHostSettings?: boolean
  sampleIfExceeded?: boolean
  sampleUnseen?: boolean
  collateAndSave?: boolean
  viewMode?: '2d' | 'cube' | 'surface'
  metric?: SweepMetric
  xKey?: string
  yKey?: string | null
  zKey?: string | null
  pinnedSlices?: Record<string, InputValue>
  axisBounds?: Record<string, AxisRangeBound>
  filterState?: SweepFilterState
  totalGridCount?: number
  showRunsTable?: boolean
}

export interface SweepSuiteResult {
  ok: boolean
  problem?: string
  strategyFile?: string
  contextKey?: string
  strategyHash?: string
  cachedCount?: number
  newRunCount?: number
  totalGridCount?: number
  exhaustedUnseen?: boolean
  restoredSettings?: SweepSavedSettings
  symbol: string
  exchange: string
  interval: string
  currency: string
  barCount: number
  axes: Array<{ key: string; label: string; values: InputValue[] }>
  runs: SweepRunResult[]
}

export interface SweepFilterState {
  metric: SweepMetric
  profitableOnly: boolean
  keepPercent: number
  hollowMiddle: boolean
  minTrades: number
  maxDrawdownCap: number | null
  opacity: number
  pointSize: number
}

export interface SweepFilterResult {
  filteredRuns: SweepRunResult[]
  totalInSlice: number
  maxTradesObserved: number
  maxDrawdownObserved: number
}

export interface CubeAxisMapping {
  label: string
  isNumeric: boolean
  range?: [number, number]
  tickvals?: number[]
  ticktext?: string[]
  toCoord: (val: InputValue) => number
}

export interface Cube3DModel {
  xAxis: CubeAxisMapping
  yAxis: CubeAxisMapping
  zAxis: CubeAxisMapping
  x: number[]
  y: number[]
  z: number[]
  colors: number[]
  sizes: number[]
  opacities: number[]
  hoverTexts: string[]
  customData: string[]
  bestIndex: number
  bestPlateauIndex: number
}

export interface Surface3DModel {
  xAxis: CubeAxisMapping
  yAxis: CubeAxisMapping
  x: number[]
  y: number[]
  z: Array<Array<number | null>>
}

export interface HeatmapCell {
  key: string
  xValue: InputValue
  yValue: InputValue | null
  run: SweepRunResult | null
  metricValue: number | null
  neighborAvg: number | null
  plateauScore: number | null
}

export interface HeatmapMatrix {
  xKey: string
  yKey: string | null
  metric: SweepMetric
  xValues: InputValue[]
  yValues: Array<InputValue | null>
  rows: HeatmapCell[][]
  minMetric: number | null
  maxMetric: number | null
  bestCellKey: string | null
  bestPlateauCellKey: string | null
}

function asFinite(value: unknown, fallback = 0): number {
  const n = Number(value)
  return Number.isFinite(n) ? n : fallback
}

function asNullableFinite(value: unknown): number | null {
  if (value === null || value === undefined || value === '') return null
  const n = Number(value)
  return Number.isFinite(n) ? n : null
}

function isNumericKind(kind: string): boolean {
  return kind === 'number' || kind === 'int' || kind === 'float'
}

/**
 * Build a sensible default sweep axis config from a strategy's InputDeclaration.
 * Returns null for freetext string inputs that have no discrete options.
 */
export function defaultAxisConfig(
  decl: InputDeclaration,
  currentEdited?: string
): SweepAxisConfig | null {
  if (decl.kind === 'bool') {
    return {
      key: decl.key,
      label: decl.label,
      group: decl.group,
      kind: 'bool',
      values: [true, false],
      allOptions: [true, false],
    }
  }

  if (decl.kind === 'select' || (decl.options && decl.options.length > 0)) {
    const opts = (decl.options ?? [])
      .map((opt) => unwrapConstant(opt))
      .filter((opt): opt is InputValue => opt !== null)
    if (opts.length === 0) return null
    return {
      key: decl.key,
      label: decl.label,
      group: decl.group,
      kind: 'select',
      values: opts,
      allOptions: opts,
    }
  }

  if (!isNumericKind(decl.kind)) return null

  const rawEdited = currentEdited !== undefined && currentEdited !== '' ? Number(currentEdited) : NaN
  const defVal = defaultValueOf(decl)
  const base = Number.isFinite(rawEdited)
    ? rawEdited
    : typeof defVal === 'number' && Number.isFinite(defVal)
      ? defVal
      : 10

  const integerOnly =
    decl.kind === 'int' ||
    (Number.isInteger(base) &&
      (decl.step === null || Number.isInteger(decl.step)) &&
      (decl.min === null || Number.isInteger(decl.min)) &&
      (decl.max === null || Number.isInteger(decl.max)))

  let step =
    decl.step !== null && decl.step > 0
      ? decl.step
      : integerOnly
        ? Math.max(1, Math.round(Math.abs(base) * 0.2) || 1)
        : Number(Math.max(0.1, Math.abs(base) * 0.2).toFixed(4))

  if (integerOnly) step = Math.max(1, Math.round(step))

  let min = base - 2 * step
  let max = base + 2 * step

  if (decl.min !== null) min = Math.max(decl.min, min)
  else if (base >= 0) min = Math.max(0, min)

  if (decl.max !== null) max = Math.min(decl.max, max)

  if (min > max) {
    min = base
    max = base
  }
  if (integerOnly) {
    min = Math.round(min)
    max = Math.round(max)
  } else {
    min = Number(min.toFixed(6))
    max = Number(max.toFixed(6))
  }

  return {
    key: decl.key,
    label: decl.label,
    group: decl.group,
    kind: 'number',
    min,
    max,
    step,
    declaredMin: decl.min,
    declaredMax: decl.max,
    integerOnly,
  }
}

/** Expand an axis into an ordered, deduplicated list of clamped values. */
export function expandAxisValues(axis: SweepAxisConfig): InputValue[] {
  if (axis.kind !== 'number') {
    const seen = new Set<string>()
    const out: InputValue[] = []
    for (const v of axis.values) {
      const k = String(v)
      if (!seen.has(k)) {
        seen.add(k)
        out.push(v)
      }
    }
    return out
  }

  const safeStep = Number.isFinite(axis.step) && axis.step > 0 ? axis.step : 1
  let lo = Number.isFinite(axis.min) ? axis.min : 0
  let hi = Number.isFinite(axis.max) ? axis.max : lo
  if (axis.declaredMin !== null) lo = Math.max(axis.declaredMin, lo)
  if (axis.declaredMax !== null) hi = Math.min(axis.declaredMax, hi)
  if (lo > hi) return []

  const values: InputValue[] = []
  const maxSteps = 500
  const count = Math.min(maxSteps, Math.floor((hi - lo) / safeStep + 1e-9))

  for (let i = 0; i <= count; i++) {
    const raw = lo + i * safeStep
    const val = axis.integerOnly ? Math.round(raw) : Number(raw.toFixed(6))
    if (axis.declaredMin !== null && val < axis.declaredMin) continue
    if (axis.declaredMax !== null && val > axis.declaredMax) continue
    if (val > hi + 1e-9) break
    if (values.length === 0 || values[values.length - 1] !== val) {
      values.push(val)
    }
  }
  return values
}

/** Build the Cartesian combination grid, honoring `maxRuns` or seeded/unseen sampling. */
export function buildSweepCombinations(
  axes: readonly SweepAxisConfig[],
  options: {
    maxRuns?: number
    sampleIfExceeded?: boolean
    seed?: number
    excludeComboKeys?: { readonly size: number; has(key: string): boolean }
    baseInputs?: Readonly<Record<string, unknown>>
  } = {}
): SweepGridResult {
  const maxRuns = options.maxRuns ?? MAX_SWEEP_RUNS
  const expanded = axes.map((axis) => ({
    key: axis.key,
    values: expandAxisValues(axis),
  }))

  if (expanded.length === 0 || expanded.some((a) => a.values.length === 0)) {
    return { totalCount: 0, truncated: false, combinations: [] }
  }

  let totalCount = 1
  for (const axis of expanded) {
    totalCount *= axis.values.length
  }

  if (totalCount > maxRuns && !options.sampleIfExceeded) {
    return { totalCount, truncated: true, combinations: [] }
  }

  const toCombo = (values: Record<string, InputValue>): SweepCombination => ({
    id: expanded.map((a) => `${a.key}=${String(values[a.key])}`).join('|'),
    values,
  })

  if (totalCount <= maxRuns) {
    let acc: Record<string, InputValue>[] = [{}]
    for (const axis of expanded) {
      const next: Record<string, InputValue>[] = []
      for (const prefix of acc) {
        for (const val of axis.values) {
          next.push({ ...prefix, [axis.key]: val })
        }
      }
      acc = next
    }
    return {
      totalCount,
      truncated: false,
      combinations: acc.map(toCombo),
    }
  }

  const excludeKeys = options.excludeComboKeys
  const baseInputs = options.baseInputs
  const isExcluded = (values: Record<string, InputValue>): boolean => {
    if (!excludeKeys || excludeKeys.size === 0) return false
    const key = computeComboKey(baseInputs ? { ...baseInputs, ...values } : values)
    return excludeKeys.has(key)
  }

  // Uniform seeded index sampling without materializing huge Cartesian grids.
  const rng = createSeededRng(options.seed ?? 1337)
  const seen = new Set<string>()
  const sampled: SweepCombination[] = []
  let attempts = 0
  const maxAttempts = maxRuns * 25

  while (sampled.length < maxRuns && attempts < maxAttempts) {
    attempts++
    const values: Record<string, InputValue> = {}
    for (const axis of expanded) {
      const idx = Math.floor(rng() * axis.values.length)
      values[axis.key] = axis.values[idx]
    }
    const combo = toCombo(values)
    if (!seen.has(combo.id) && !isExcluded(values)) {
      seen.add(combo.id)
      sampled.push(combo)
    }
  }

  // Deterministic full-grid fallback when most combinations are already cached,
  // ensuring the remaining unseen tail up to `totalCount <= 100_000` can still be explored.
  if (sampled.length < maxRuns && excludeKeys && excludeKeys.size > 0 && totalCount <= 100_000) {
    const startIdx = Math.floor(rng() * totalCount)
    for (let offset = 0; offset < totalCount && sampled.length < maxRuns; offset++) {
      let rem = (startIdx + offset) % totalCount
      const values: Record<string, InputValue> = {}
      for (let a = expanded.length - 1; a >= 0; a--) {
        const axis = expanded[a]
        const len = axis.values.length
        values[axis.key] = axis.values[rem % len]
        rem = Math.floor(rem / len)
      }
      const combo = toCombo(values)
      if (!seen.has(combo.id) && !isExcluded(values)) {
        seen.add(combo.id)
        sampled.push(combo)
      }
    }
  }

  return {
    totalCount,
    truncated: true,
    combinations: sampled,
  }
}

/**
 * Deterministic 64-bit FNV-1a hex digest (runs synchronously in Browser + Node).
 */
export function stableHash(text: string): string {
  let h1 = 0x811c9dc5
  let h2 = 0x811c9dc5
  for (let i = 0; i < text.length; i++) {
    const ch = text.charCodeAt(i)
    h1 ^= ch
    h1 = Math.imul(h1, 0x01000193)
    h2 ^= ch ^ (i & 0xff)
    h2 = Math.imul(h2, 0x01000193)
  }
  const p1 = (h1 >>> 0).toString(16).padStart(8, '0')
  const p2 = (h2 >>> 0).toString(16).padStart(8, '0')
  return `${p1}${p2}`
}

export function extractProgramSourceHash(program: unknown, sourceFallback = ''): string {
  const srcHash = (program as { source?: { hash?: unknown } })?.source?.hash
  if (typeof srcHash === 'string' && srcHash.trim()) return srcHash.trim()
  return `fnv:${stableHash(sourceFallback)}`
}

function canonicalStringify(obj: Record<string, unknown>): string {
  const sorted: Record<string, unknown> = {}
  for (const key of Object.keys(obj).sort()) {
    sorted[key] = obj[key]
  }
  return JSON.stringify(sorted)
}

export function computeComboKey(values: Readonly<Record<string, unknown>>): string {
  return stableHash(canonicalStringify(values as Record<string, unknown>))
}

export function computeSweepContextKey(params: {
  strategyFile: string
  strategyHash: string
  symbol: string
  exchange: string
  interval: string
  startDate: string
  endDate: string
  fixedInputs: Readonly<Record<string, unknown>>
}): string {
  return stableHash(
    canonicalStringify({
      strategyFile: params.strategyFile,
      strategyHash: params.strategyHash,
      symbol: params.symbol.toUpperCase(),
      exchange: params.exchange.toUpperCase(),
      interval: params.interval,
      startDate: params.startDate,
      endDate: params.endDate,
      fixedInputs: canonicalStringify(params.fixedInputs as Record<string, unknown>),
    })
  )
}

function computeTradeMetrics(
  trades: readonly Record<string, unknown>[],
  pointValue: number,
  lotSize: number
): {
  maxCapitalUsed: number
  avgCapitalUsed: number
  totalLotsTraded: number
  avgWin: number | null
  avgLoss: number | null
} {
  if (!Array.isArray(trades) || trades.length === 0) {
    return {
      maxCapitalUsed: 0,
      avgCapitalUsed: 0,
      totalLotsTraded: 0,
      avgWin: null,
      avgLoss: null,
    }
  }
  const pv = Number.isFinite(pointValue) && pointValue > 0 ? pointValue : 1
  const ls = Number.isFinite(lotSize) && lotSize > 0 ? lotSize : 1
  let maxUsed = 0
  let sumUsed = 0
  let counted = 0
  let totalLots = 0
  let winSum = 0
  let winCount = 0
  let lossSum = 0
  let lossCount = 0

  for (const t of trades) {
    const qty = Math.abs(asFinite(t.units ?? t.quantity ?? t.qty, 0))
    const explicitLots = asNullableFinite(t.lots)
    totalLots += explicitLots !== null ? Math.abs(explicitLots) : qty / ls

    const entryPrice = asFinite(t.entryPrice, 0)
    if (qty > 0 && entryPrice > 0) {
      const used = qty * entryPrice * pv
      if (used > maxUsed) maxUsed = used
      sumUsed += used
      counted += 1
    }

    if (!t.isOpen) {
      const pnl = asNullableFinite(t.netProfit)
      if (pnl !== null) {
        if (pnl > 0) {
          winSum += pnl
          winCount += 1
        } else if (pnl < 0) {
          lossSum += pnl
          lossCount += 1
        }
      }
    }
  }
  return {
    maxCapitalUsed: maxUsed,
    avgCapitalUsed: counted > 0 ? sumUsed / counted : 0,
    totalLotsTraded: totalLots,
    avgWin: winCount > 0 ? winSum / winCount : null,
    avgLoss: lossCount > 0 ? lossSum / lossCount : null,
  }
}

function summarizeReply(
  combo: SweepCombination,
  comboKey: string,
  reply: BacktestReply | null,
  pointValue = 1,
  lotSize = 1
): SweepRunResult {
  if (!reply) {
    return {
      id: combo.id,
      comboKey,
      values: combo.values,
      ok: false,
      error: 'Stopped',
      tradeCount: 0,
      netProfit: 0,
      returnPercentPct: null,
      maxDrawdown: 0,
      profitFactor: null,
      winRatePct: null,
      returnToDrawdown: null,
      ranMs: 0,
    }
  }
  if (!reply.ok) {
    return {
      id: combo.id,
      comboKey,
      values: combo.values,
      ok: false,
      error: reply.code ? `${reply.code}: ${reply.message}` : reply.message,
      tradeCount: 0,
      netProfit: 0,
      returnPercentPct: null,
      maxDrawdown: 0,
      profitFactor: null,
      winRatePct: null,
      returnToDrawdown: null,
      ranMs: 0,
    }
  }

  const s = reply.report.summary
  const netProfit = asFinite(s.netProfit, 0)
  const maxDrawdown = asFinite(s.maxDrawdown, 0)
  const rawReturn = asNullableFinite(s.returnPercent)
  const rawWinRate = asNullableFinite(s.winRate)
  const { maxCapitalUsed, avgCapitalUsed, totalLotsTraded, avgWin, avgLoss } = computeTradeMetrics(
    reply.report.trades,
    pointValue,
    lotSize
  )

  return {
    id: combo.id,
    comboKey,
    values: combo.values,
    ok: true,
    tradeCount: asFinite(s.tradeCount, 0),
    netProfit,
    returnPercentPct: rawReturn === null ? null : rawReturn * 100,
    maxDrawdown,
    profitFactor: asNullableFinite(s.profitFactor),
    winRatePct: rawWinRate === null ? null : rawWinRate * 100,
    returnToDrawdown: maxDrawdown > 0 ? netProfit / maxDrawdown : null,
    maxCapitalUsed,
    avgCapitalUsed,
    totalLotsTraded,
    avgWin,
    avgLoss,
    ranMs: reply.ranMs,
  }
}

function mergeCollatedAxes(
  runs: readonly SweepRunResult[],
  baseAxes: Array<{ key: string; label: string; values: InputValue[] }>
): Array<{ key: string; label: string; values: InputValue[] }> {
  if (runs.length === 0) return baseAxes
  const labelMap = new Map<string, string>()
  const order: string[] = []
  for (const ax of baseAxes) {
    if (!labelMap.has(ax.key)) order.push(ax.key)
    labelMap.set(ax.key, ax.label)
  }
  for (const r of runs) {
    for (const k of Object.keys(r.values)) {
      if (!labelMap.has(k)) {
        order.push(k)
        labelMap.set(k, k)
      }
    }
  }

  return order
    .map((key) => {
      const seen = new Set<string>()
      const vals: InputValue[] = []
      for (const r of runs) {
        if (key in r.values) {
          const v = r.values[key]
          const sv = String(v)
          if (!seen.has(sv)) {
            seen.add(sv)
            vals.push(v)
          }
        }
      }
      vals.sort((a, b) => {
        if (typeof a === 'number' && typeof b === 'number') return a - b
        return String(a).localeCompare(String(b))
      })
      return { key, label: labelMap.get(key) ?? key, values: vals }
    })
    .filter((a) => a.values.length > 0)
}

/**
 * Run a parameter sweep over an already-prepared backtest dataset (injectable `execute` for tests).
 * Supports incremental collation via `existingCells`: skips combinations already cached and merges
 * cached + newly executed cells into the unified output.
 */
export async function runPreparedParameterSweep(
  prepared: PreparedStressInput,
  axes: readonly SweepAxisConfig[],
  options: {
    maxRuns?: number
    sampleIfExceeded?: boolean
    sampleUnseen?: boolean
    seed?: number
    concurrency?: number
    contextKey?: string
    strategyHash?: string
    existingCells?: readonly SweepRunResult[]
    checkpointInterval?: number
    onCheckpoint?: (partialSuite: SweepSuiteResult) => void
    signal?: AbortSignal
    onProgress?: (progress: SweepProgress) => void
    execute?: (message: BacktestMessage, signal?: AbortSignal) => Promise<BacktestReply | null>
  } = {}
): Promise<SweepSuiteResult> {
  const execute = options.execute ?? runPreparedBacktest

  const cachedByKey = new Map<string, SweepRunResult>()
  for (const cell of options.existingCells ?? []) {
    const key = cell.comboKey || computeComboKey({ ...prepared.inputs, ...cell.values })
    cachedByKey.set(key, { ...cell, comboKey: key })
  }
  const priorCachedCount = cachedByKey.size

  const sampleUnseen = options.sampleUnseen ?? options.seed === undefined
  const samplingSeed =
    options.seed !== undefined
      ? options.seed
      : sampleUnseen
        ? (Date.now() ^ (priorCachedCount * 2654435761)) >>> 0
        : 1337

  const grid = buildSweepCombinations(axes, {
    maxRuns: options.maxRuns,
    sampleIfExceeded: options.sampleIfExceeded,
    seed: samplingSeed,
    excludeComboKeys: sampleUnseen && priorCachedCount > 0 ? cachedByKey : undefined,
    baseInputs: prepared.inputs,
  })

  const axisMeta = axes.map((a) => ({
    key: a.key,
    label: a.label,
    values: expandAxisValues(a),
  }))

  if (grid.totalCount === 0) {
    return {
      ok: false,
      problem: 'Select at least one parameter with a valid range or option.',
      symbol: prepared.contract.symbol,
      exchange: prepared.contract.exchange,
      interval: String(prepared.instrument.interval ?? ''),
      currency: prepared.contract.currency,
      barCount: prepared.bars.length,
      axes: axisMeta,
      runs: [],
    }
  }

  if (grid.combinations.length === 0 && grid.truncated && !options.sampleIfExceeded) {
    return {
      ok: false,
      problem: `Grid has ${grid.totalCount.toLocaleString()} combinations, exceeding the ${options.maxRuns ?? MAX_SWEEP_RUNS} run limit. Widen step sizes or enable sampling.`,
      symbol: prepared.contract.symbol,
      exchange: prepared.contract.exchange,
      interval: String(prepared.instrument.interval ?? ''),
      currency: prepared.contract.currency,
      barCount: prepared.bars.length,
      axes: axisMeta,
      runs: [],
    }
  }

  const pending: Array<{ combo: SweepCombination; comboKey: string; mergedInputs: Record<string, unknown> }> = []
  let cacheHits = 0
  for (const combo of grid.combinations) {
    const mergedInputs = { ...prepared.inputs, ...combo.values }
    const comboKey = computeComboKey(mergedInputs)
    if (cachedByKey.has(comboKey)) {
      cacheHits++
    } else {
      pending.push({ combo, comboKey, mergedInputs })
    }
  }

  const exhaustedUnseen =
    Boolean(grid.truncated && options.sampleIfExceeded && sampleUnseen && pending.length === 0 && priorCachedCount > 0)

  const checkpointStep = Math.max(1, options.checkpointInterval ?? 100)
  const orderedResults: Array<SweepRunResult | undefined> = new Array(pending.length)
  const collectCompleted = () => orderedResults.filter((r): r is SweepRunResult => r !== undefined)

  const buildSuiteSnapshot = (
    runsList: SweepRunResult[],
    ok: boolean,
    problem?: string,
    exhausted = false,
    newCount = runsList.length
  ): SweepSuiteResult => ({
    ok,
    ...(problem ? { problem } : {}),
    contextKey: options.contextKey,
    strategyHash: options.strategyHash,
    cachedCount: grid.truncated && sampleUnseen ? priorCachedCount : cacheHits,
    newRunCount: newCount,
    totalGridCount: grid.totalCount,
    ...(exhausted ? { exhaustedUnseen: true } : {}),
    symbol: prepared.contract.symbol,
    exchange: prepared.contract.exchange,
    interval: String(prepared.instrument.interval ?? ''),
    currency: prepared.contract.currency,
    barCount: prepared.bars.length,
    axes: mergeCollatedAxes(runsList, axisMeta),
    runs: runsList,
  })

  const useWorkerPool =
    !options.execute && workersAvailable() && pending.length > 0
  const poolSize = useWorkerPool
    ? Math.max(
        1,
        Math.min(
          pending.length,
          options.concurrency && options.concurrency > 0
            ? Math.round(options.concurrency)
            : defaultPoolConcurrency()
        )
      )
    : 1

  const pool = useWorkerPool
    ? createBacktestWorkerPool(
        {
          program: prepared.program,
          bars: prepared.bars,
          contract: prepared.priced,
          instrument: prepared.instrument,
        },
        { concurrency: poolSize, fallbackExecute: runPreparedBacktest }
      )
    : null

  let nextIdx = 0
  let completedCount = 0

  const emitProgress = (label: string, completedNow: number) => {
    options.onProgress?.({
      completed: completedNow,
      total: Math.max(1, pending.length),
      currentLabel:
        priorCachedCount > 0
          ? `${label} (${priorCachedCount} cached · ${poolSize}x)`
          : poolSize > 1
            ? `${label} (${poolSize} workers)`
            : cacheHits > 0
              ? `${label} (${cacheHits} cached)`
              : label,
    })
  }

  try {
    const workerLoop = async () => {
      while (true) {
        if (options.signal?.aborted) return
        const i = nextIdx++
        if (i >= pending.length) return

        const { combo, comboKey, mergedInputs } = pending[i]
        const label = axes.map((a) => `${a.key}=${String(combo.values[a.key])}`).join(', ')
        emitProgress(label, completedCount)

        const reply = pool
          ? await pool.runJob({ inputs: mergedInputs }, options.signal)
          : await execute(
              {
                program: prepared.program,
                bars: prepared.bars,
                contract: prepared.priced,
                inputs: mergedInputs,
                instrument: prepared.instrument,
              },
              options.signal
            )

        if (options.signal?.aborted && reply === null) return

        orderedResults[i] = summarizeReply(
          combo,
          comboKey,
          reply,
          prepared.priced.pointValue,
          prepared.priced.lotSize
        )
        completedCount++
        emitProgress(label, completedCount)

        if (
          options.onCheckpoint &&
          completedCount > 0 &&
          completedCount % checkpointStep === 0 &&
          completedCount < pending.length
        ) {
          const partialNew = collectCompleted()
          options.onCheckpoint(
            buildSuiteSnapshot(
              [...cachedByKey.values(), ...partialNew],
              true,
              undefined,
              false,
              partialNew.length
            )
          )
        }
      }
    }

    await Promise.all(Array.from({ length: poolSize }, () => workerLoop()))
  } finally {
    pool?.dispose()
  }

  const newRuns = collectCompleted()
  if (options.signal?.aborted) {
    return buildSuiteSnapshot(
      [...cachedByKey.values(), ...newRuns],
      false,
      'Parameter sweep was stopped.',
      false,
      newRuns.length
    )
  }

  options.onProgress?.({
    completed: pending.length,
    total: Math.max(1, pending.length),
    currentLabel: 'Complete',
  })

  for (const run of newRuns) {
    if (run.comboKey) cachedByKey.set(run.comboKey, run)
  }
  const collatedRuns = [...cachedByKey.values()]

  return buildSuiteSnapshot(
    collatedRuns,
    true,
    undefined,
    exhaustedUnseen,
    newRuns.length
  )
}

/**
 * Compile script & fetch history once, optionally hydrate prior collated cells,
 * and sweep uncached parameter combinations in parallel across worker pool threads.
 */
export async function runParameterSweep(
  request: BacktestRequest,
  axes: readonly SweepAxisConfig[],
  options: {
    maxRuns?: number
    sampleIfExceeded?: boolean
    sampleUnseen?: boolean
    seed?: number
    concurrency?: number
    existingCells?: readonly SweepRunResult[]
    fetchCollatedCells?: (contextKey: string) => Promise<SweepRunResult[]>
    checkpointInterval?: number
    onCheckpoint?: (partialSuite: SweepSuiteResult) => void
    onProgress?: (progress: SweepProgress) => void
  } = {}
): Promise<SweepSuiteResult> {
  const prepared = await prepareBacktestInputs(request)
  if (!prepared.ok) {
    return {
      ok: false,
      problem:
        prepared.problem ??
        prepared.diagnostics?.[0]?.message ??
        'Could not prepare strategy inputs for parameter sweep.',
      symbol: request.symbol,
      exchange: request.exchange,
      interval: request.interval,
      currency: 'INR',
      barCount: 0,
      axes: [],
      runs: [],
    }
  }

  const sweptKeys = new Set(axes.map((a) => a.key))
  const fixedInputs: Record<string, unknown> = {}
  for (const [k, v] of Object.entries(prepared.inputs)) {
    if (!sweptKeys.has(k)) fixedInputs[k] = v
  }
  const strategyHash = extractProgramSourceHash(prepared.program, request.source)
  const contextKey = computeSweepContextKey({
    strategyFile: request.file,
    strategyHash,
    symbol: request.symbol,
    exchange: request.exchange,
    interval: request.interval,
    startDate: request.startDate,
    endDate: request.endDate,
    fixedInputs,
  })

  let existingCells = options.existingCells
  if (!existingCells && options.fetchCollatedCells) {
    try {
      existingCells = await options.fetchCollatedCells(contextKey)
    } catch {
      existingCells = []
    }
  }

  const res = await runPreparedParameterSweep(prepared, axes, {
    ...options,
    contextKey,
    strategyHash,
    existingCells,
    onCheckpoint: options.onCheckpoint
      ? (partial) => options.onCheckpoint!({ ...partial, interval: request.interval })
      : undefined,
    signal: request.signal,
  })
  return { ...res, interval: request.interval }
}

export function metricValueOf(run: SweepRunResult | null, metric: SweepMetric): number | null {
  if (!run || !run.ok) return null
  const val = run[metric]
  return val !== null && Number.isFinite(val) ? val : null
}

/**
 * Build a 2D heatmap matrix (or 1D single-row matrix when `yKey` is null)
 * along with 8-neighbor plateau scores to distinguish stable zones from overfit spikes.
 */
function normalizeBound(bound?: AxisRangeBound): { min: number | null; max: number | null } {
  const rawMin = typeof bound?.min === 'number' && Number.isFinite(bound.min) ? bound.min : null
  const rawMax = typeof bound?.max === 'number' && Number.isFinite(bound.max) ? bound.max : null
  if (rawMin !== null && rawMax !== null && rawMin > rawMax) {
    return { min: rawMax, max: rawMin }
  }
  return { min: rawMin, max: rawMax }
}

function valueWithinBound(value: InputValue | undefined, bound?: AxisRangeBound): boolean {
  if (!bound) return true
  const { min, max } = normalizeBound(bound)
  if (min === null && max === null) return true
  const n = typeof value === 'number' ? value : Number(value)
  if (!Number.isFinite(n)) return false
  if (min !== null && n < min) return false
  if (max !== null && n > max) return false
  return true
}

export function buildHeatmapMatrix(
  suite: Pick<SweepSuiteResult, 'axes' | 'runs'>,
  xKey: string,
  yKey: string | null,
  metric: SweepMetric,
  pinnedSlices: Readonly<Record<string, InputValue>> = {},
  axisBounds: Readonly<Record<string, AxisRangeBound>> = {}
): HeatmapMatrix {
  const xAxis = suite.axes.find((a) => a.key === xKey)
  const yAxis = yKey ? suite.axes.find((a) => a.key === yKey) : undefined
  const xBound = axisBounds[xKey]
  const yBound = yKey ? axisBounds[yKey] : undefined
  const xValues = xAxis ? xAxis.values.filter((v) => valueWithinBound(v, xBound)) : []
  const yFiltered = yAxis ? yAxis.values.filter((v) => valueWithinBound(v, yBound)) : []
  const yValues: Array<InputValue | null> = yFiltered.length > 0 ? yFiltered : [null]

  const extraKeys = suite.axes
    .map((a) => a.key)
    .filter((k) => k !== xKey && k !== yKey)

  const matchingRuns = suite.runs.filter((run) =>
    extraKeys.every((k) => {
      if (!(k in pinnedSlices) || pinnedSlices[k] === ALL_SLICE_VALUE) return true
      return String(run.values[k]) === String(pinnedSlices[k])
    })
  )

  const higherIsBetter = metric !== 'maxDrawdown'
  const lookup = new Map<string, SweepRunResult>()
  for (const run of matchingRuns) {
    const xv = run.values[xKey]
    const yv = yKey ? run.values[yKey] : undefined
    if (xv === undefined || (yKey && yv === undefined)) continue
    const k = `${String(xv)}|${yKey ? String(yv) : ''}`
    const prev = lookup.get(k)
    if (!prev) {
      lookup.set(k, run)
    } else {
      const curVal = metricValueOf(run, metric)
      const prevVal = metricValueOf(prev, metric)
      if (
        curVal !== null &&
        (prevVal === null || (higherIsBetter ? curVal > prevVal : curVal < prevVal))
      ) {
        lookup.set(k, run)
      }
    }
  }

  const rows: HeatmapCell[][] = yValues.map((yv) =>
    xValues.map((xv) => {
      const key = `${String(xv)}|${yv === null ? '' : String(yv)}`
      const run = lookup.get(key) ?? null
      return {
        key,
        xValue: xv,
        yValue: yv,
        run,
        metricValue: metricValueOf(run, metric),
        neighborAvg: null,
        plateauScore: null,
      }
    })
  )

  let minMetric: number | null = null
  let maxMetric: number | null = null
  let bestCellKey: string | null = null
  let bestMetricVal: number | null = null
  let bestPlateauCellKey: string | null = null
  let bestPlateauVal: number | null = null

  for (let r = 0; r < rows.length; r++) {
    for (let c = 0; c < rows[r].length; c++) {
      const cell = rows[r][c]
      const val = cell.metricValue
      if (val === null) continue

      if (minMetric === null || val < minMetric) minMetric = val
      if (maxMetric === null || val > maxMetric) maxMetric = val

      const isBetterSingle =
        bestMetricVal === null ||
        (higherIsBetter ? val > bestMetricVal : val < bestMetricVal)
      if (isBetterSingle) {
        bestMetricVal = val
        bestCellKey = cell.key
      }

      // Compute 8-neighbor average (including valid adjacent cells)
      let nSum = 0
      let nCount = 0
      for (let dr = -1; dr <= 1; dr++) {
        for (let dc = -1; dc <= 1; dc++) {
          if (dr === 0 && dc === 0) continue
          const nr = r + dr
          const nc = c + dc
          if (nr < 0 || nr >= rows.length || nc < 0 || nc >= rows[nr].length) continue
          const nv = rows[nr][nc].metricValue
          if (nv !== null) {
            nSum += nv
            nCount++
          }
        }
      }

      cell.neighborAvg = nCount > 0 ? nSum / nCount : val
      cell.plateauScore = 0.55 * val + 0.45 * cell.neighborAvg

      const isBetterPlateau =
        bestPlateauVal === null ||
        (higherIsBetter ? cell.plateauScore > bestPlateauVal : cell.plateauScore < bestPlateauVal)
      if (isBetterPlateau) {
        bestPlateauVal = cell.plateauScore
        bestPlateauCellKey = cell.key
      }
    }
  }

  return {
    xKey,
    yKey,
    metric,
    xValues,
    yValues,
    rows,
    minMetric,
    maxMetric,
    bestCellKey,
    bestPlateauCellKey,
  }
}

/**
 * Filter swept runs using multi-slider constraints (profitable only, min trades,
 * drawdown cap, top N% keep threshold, and hollow-middle extreme shell filter).
 */
export function filterSweepPoints(
  runs: readonly SweepRunResult[],
  filter: SweepFilterState,
  pinnedSlices: Readonly<Record<string, InputValue>> = {},
  axisBounds: Readonly<Record<string, AxisRangeBound>> = {}
): SweepFilterResult {
  const sliceEntries = Object.entries(pinnedSlices).filter(
    ([, v]) => v !== ALL_SLICE_VALUE && v !== undefined && v !== null
  )
  const boundEntries = Object.entries(axisBounds).filter(([, b]) => {
    const { min, max } = normalizeBound(b)
    return min !== null || max !== null
  })
  const keysDefinedInRuns = new Set<string>()
  if (sliceEntries.length > 0) {
    for (const r of runs) {
      for (const [k] of sliceEntries) {
        if (k in r.values) keysDefinedInRuns.add(k)
      }
    }
  }
  const inSlice = runs.filter(
    (r) =>
      r.ok &&
      sliceEntries.every(([k, v]) =>
        k in r.values ? String(r.values[k]) === String(v) : !keysDefinedInRuns.has(k)
      ) &&
      boundEntries.every(([k, b]) => r.values[k] === undefined || valueWithinBound(r.values[k], b))
  )

  let maxTradesObserved = 0
  let maxDrawdownObserved = 0
  for (const r of inSlice) {
    if (r.tradeCount > maxTradesObserved) maxTradesObserved = r.tradeCount
    if (r.maxDrawdown > maxDrawdownObserved) maxDrawdownObserved = r.maxDrawdown
  }

  let candidates = inSlice.filter((r) => {
    if (filter.profitableOnly && r.netProfit <= 0) return false
    if (r.tradeCount < filter.minTrades) return false
    if (filter.maxDrawdownCap !== null && r.maxDrawdown > filter.maxDrawdownCap) return false
    return metricValueOf(r, filter.metric) !== null
  })

  if (candidates.length === 0) {
    return {
      filteredRuns: [],
      totalInSlice: inSlice.length,
      maxTradesObserved,
      maxDrawdownObserved,
    }
  }

  const higherIsBetter = filter.metric !== 'maxDrawdown'
  const sorted = [...candidates].sort((a, b) => {
    const va = metricValueOf(a, filter.metric) ?? 0
    const vb = metricValueOf(b, filter.metric) ?? 0
    return higherIsBetter ? vb - va : va - vb
  })

  if (filter.hollowMiddle && sorted.length >= 6) {
    const topEnd = Math.max(1, Math.ceil(sorted.length * 0.25))
    const bottomStart = Math.max(topEnd, Math.floor(sorted.length * 0.85))
    candidates = [...sorted.slice(0, topEnd), ...sorted.slice(bottomStart)]
  } else if (filter.keepPercent < 100) {
    const keepCount = Math.max(1, Math.ceil((sorted.length * filter.keepPercent) / 100))
    candidates = sorted.slice(0, keepCount)
  } else {
    candidates = sorted
  }

  return {
    filteredRuns: candidates,
    totalInSlice: inSlice.length,
    maxTradesObserved,
    maxDrawdownObserved,
  }
}

function buildCubeAxisMapping(
  label: string,
  rawValues: readonly InputValue[],
  bound?: AxisRangeBound
): CubeAxisMapping {
  const unique: InputValue[] = []
  const seen = new Set<string>()
  for (const v of rawValues) {
    const s = String(v)
    if (!seen.has(s)) {
      seen.add(s)
      unique.push(v)
    }
  }
  const allNumeric =
    unique.length > 0 && unique.every((v) => typeof v === 'number' && Number.isFinite(v))
  if (allNumeric) {
    const nums = [...new Set(unique as number[])].sort((a, b) => a - b)
    const dataMin = nums[0]
    const dataMax = nums[nums.length - 1]
    const { min: bMin, max: bMax } = normalizeBound(bound)
    const minVal = bMin !== null ? bMin : dataMin
    const maxVal = bMax !== null ? bMax : dataMax
    const boundedNums = nums.filter((n) => n >= minVal && n <= maxVal)
    const tickSource = boundedNums.length > 0 ? boundedNums : [minVal, maxVal]
    const pad = minVal === maxVal ? 1 : (maxVal - minVal) * 0.06
    let tickvals: number[]
    if (tickSource.length <= 14) {
      tickvals = tickSource
    } else {
      const targetTicks = 12
      const indices = new Set<number>()
      for (let i = 0; i < targetTicks; i++) {
        indices.add(Math.round((i * (tickSource.length - 1)) / (targetTicks - 1)))
      }
      tickvals = [...indices].sort((a, b) => a - b).map((idx) => tickSource[idx])
    }
    return {
      label,
      isNumeric: true,
      range: [minVal - pad, maxVal + pad],
      tickvals,
      toCoord: (val) => (typeof val === 'number' ? val : Number(val) || 0),
    }
  }

  const indexMap = new Map<string, number>()
  const tickvals: number[] = []
  const ticktext: string[] = []
  unique.forEach((v, idx) => {
    indexMap.set(String(v), idx)
    tickvals.push(idx)
    ticktext.push(String(v))
  })
  return {
    label,
    isNumeric: false,
    range: tickvals.length > 0 ? [-0.4, tickvals.length - 1 + 0.4] : [-0.5, 0.5],
    tickvals,
    ticktext,
    toCoord: (val) => indexMap.get(String(val)) ?? 0,
  }
}

/**
 * Resolve `pinnedSlices` for extra dimensions so that if the current slice yields
 * 0 valid runs possessing all required display axes (`xKey`, `yKey`, `zKey`),
 * it automatically snaps to `ALL_SLICE_VALUE` (in 3D Cube mode) or the densest valid run's slice.
 */
export function resolvePopulatedSlices(
  runs: readonly SweepRunResult[],
  extraAxes: readonly { key: string; label: string; values: InputValue[] }[],
  requiredAxisKeys: readonly string[],
  preferredSlices: Readonly<Record<string, InputValue>>,
  preferAllForMulti = false
): Record<string, InputValue> {
  const validRuns = runs.filter(
    (r) => r.ok && requiredAxisKeys.every((k) => r.values[k] !== undefined)
  )
  const keysDefinedInValid = new Set<string>()
  for (const r of validRuns) {
    for (const ax of extraAxes) {
      if (ax.key in r.values) keysDefinedInValid.add(ax.key)
    }
  }

  const candidate: Record<string, InputValue> = {}
  for (const ax of extraAxes) {
    if (ax.values.length === 0) continue
    const pref = preferredSlices[ax.key]
    if (
      pref === ALL_SLICE_VALUE ||
      (pref !== undefined && ax.values.some((v) => String(v) === String(pref)))
    ) {
      candidate[ax.key] = pref
    } else if (preferAllForMulti && ax.values.length > 1) {
      candidate[ax.key] = ALL_SLICE_VALUE
    } else {
      candidate[ax.key] = ax.values[0]
    }
  }

  const matches = (slices: Record<string, InputValue>) =>
    validRuns.filter((r) =>
      extraAxes.every((ax) => {
        const v = slices[ax.key]
        if (v === undefined || v === ALL_SLICE_VALUE) return true
        return ax.key in r.values
          ? String(r.values[ax.key]) === String(v)
          : !keysDefinedInValid.has(ax.key)
      })
    )

  if (validRuns.length === 0 || matches(candidate).length > 0) {
    return candidate
  }

  // First try relaxing multi-value extra axes to ALL_SLICE_VALUE in Cube mode
  if (preferAllForMulti) {
    const allCand: Record<string, InputValue> = {}
    for (const ax of extraAxes) {
      if (ax.values.length > 1) allCand[ax.key] = ALL_SLICE_VALUE
      else if (ax.values.length === 1) allCand[ax.key] = ax.values[0]
    }
    if (matches(allCand).length > 0) return allCand
  }

  // Otherwise snap to the extra-axis values from the best / latest populated valid run
  const fallbackRun =
    [...validRuns].sort((a, b) => b.netProfit - a.netProfit)[0] ?? validRuns[validRuns.length - 1]
  const snapped: Record<string, InputValue> = {}
  for (const ax of extraAxes) {
    if (ax.values.length === 0) continue
    if (preferAllForMulti && ax.values.length > 1) {
      snapped[ax.key] = ALL_SLICE_VALUE
    } else if (ax.key in fallbackRun.values) {
      snapped[ax.key] = fallbackRun.values[ax.key]
    } else {
      snapped[ax.key] = ax.values[0]
    }
  }
  return snapped
}

export function build3DCubeModel(
  runs: readonly SweepRunResult[],
  axes: readonly { key: string; label: string; values: InputValue[] }[],
  xKey: string,
  yKey: string,
  zKey: string,
  metric: SweepMetric,
  opacity: number,
  pointSize: number,
  bestRunId?: string | null,
  bestPlateauRunId?: string | null,
  axisBounds: Readonly<Record<string, AxisRangeBound>> = {}
): Cube3DModel {
  const axisVals = (key: string) => {
    const found = axes.find((a) => a.key === key)
    if (found && found.values.length > 0) return found.values
    return runs.map((r) => r.values[key]).filter((v): v is InputValue => v !== undefined)
  }
  const axisLabel = (key: string) => axes.find((a) => a.key === key)?.label ?? key

  const xBound = axisBounds[xKey]
  const yBound = axisBounds[yKey]
  const zBound = axisBounds[zKey]

  const xAxis = buildCubeAxisMapping(axisLabel(xKey), axisVals(xKey), xBound)
  const yAxis = buildCubeAxisMapping(axisLabel(yKey), axisVals(yKey), yBound)
  const zAxis = buildCubeAxisMapping(axisLabel(zKey), axisVals(zKey), zBound)

  const x: number[] = []
  const y: number[] = []
  const z: number[] = []
  const colors: number[] = []
  const sizes: number[] = []
  const opacities: number[] = []
  const hoverTexts: string[] = []
  const customData: string[] = []

  let bestIndex = -1
  let bestPlateauIndex = -1

  for (const run of runs) {
    const xv = run.values[xKey]
    const yv = run.values[yKey]
    const zv = run.values[zKey]
    if (xv === undefined || yv === undefined || zv === undefined) continue
    if (
      !valueWithinBound(xv, xBound) ||
      !valueWithinBound(yv, yBound) ||
      !valueWithinBound(zv, zBound)
    ) {
      continue
    }
    const val = metricValueOf(run, metric)
    if (val === null) continue
    const idx = x.length
    x.push(xAxis.toCoord(xv))
    y.push(yAxis.toCoord(yv))
    z.push(zAxis.toCoord(zv))
    colors.push(val)

    const isPlateau = bestPlateauRunId && run.id === bestPlateauRunId
    const isBest = bestRunId && run.id === bestRunId
    if (isPlateau) bestPlateauIndex = idx
    if (isBest) bestIndex = idx

    sizes.push(isPlateau || isBest ? Math.min(18, pointSize + 4) : pointSize)
    opacities.push(isPlateau || isBest ? 1 : opacity)

    const paramSummary = Object.entries(run.values)
      .map(([k, v]) => `${k}: ${String(v)}`)
      .join('<br>')
    hoverTexts.push(
      `${paramSummary}<br><b>Net:</b> ${run.netProfit.toFixed(0)} | <b>PF:</b> ${run.profitFactor !== null ? run.profitFactor.toFixed(2) : '-'}<br><b>Win:</b> ${run.winRatePct !== null ? `${run.winRatePct.toFixed(1)}%` : '-'} | <b>Trades:</b> ${run.tradeCount} | <b>DD:</b> ${run.maxDrawdown.toFixed(0)}`
    )
    customData.push(run.id)
  }

  return {
    xAxis,
    yAxis,
    zAxis,
    x,
    y,
    z,
    colors,
    sizes,
    opacities,
    hoverTexts,
    customData,
    bestIndex,
    bestPlateauIndex,
  }
}

export function build3DSurfaceModel(
  matrix: HeatmapMatrix,
  axes: readonly { key: string; label: string; values: InputValue[] }[],
  axisBounds: Readonly<Record<string, AxisRangeBound>> = {}
): Surface3DModel {
  const labelOf = (key: string) => axes.find((a) => a.key === key)?.label ?? key
  const xAxis = buildCubeAxisMapping(labelOf(matrix.xKey), matrix.xValues, axisBounds[matrix.xKey])
  const yRaw = matrix.yValues.filter((v): v is InputValue => v !== null)
  const yAxis = buildCubeAxisMapping(
    matrix.yKey ? labelOf(matrix.yKey) : 'Row',
    yRaw.length > 0 ? yRaw : [0],
    matrix.yKey ? axisBounds[matrix.yKey] : undefined
  )

  return {
    xAxis,
    yAxis,
    x: matrix.xValues.map((v) => xAxis.toCoord(v)),
    y: (yRaw.length > 0 ? yRaw : [0]).map((v) => yAxis.toCoord(v)),
    z: matrix.rows.map((row) => row.map((cell) => cell.metricValue)),
  }
}

/**
 * Reconstruct axis checklist configs (Min/Max/Step or selected option values) from
 * an archived sweep's `axes` list when explicit `axisConfigs` were not stored.
 */
export function inferAxisConfigsFromSuiteAxes(
  suiteAxes: readonly { key: string; label: string; values: InputValue[] }[],
  baseConfigs: Readonly<Record<string, SweepAxisConfig>>
): Record<string, SweepAxisConfig> {
  const inferred: Record<string, SweepAxisConfig> = {}
  for (const axis of suiteAxes) {
    const base = baseConfigs[axis.key]
    if (!base || axis.values.length === 0) continue

    if (base.kind === 'number') {
      const nums = axis.values
        .map((v) => Number(v))
        .filter((n) => Number.isFinite(n))
        .sort((a, b) => a - b)
      if (nums.length === 0) continue

      let min = nums[0]
      let max = nums[nums.length - 1]
      if (base.declaredMin !== null) min = Math.max(base.declaredMin, min)
      if (base.declaredMax !== null) max = Math.min(base.declaredMax, max)
      if (max < min) max = min

      let step = base.step
      let smallestDiff = Number.POSITIVE_INFINITY
      for (let i = 1; i < nums.length; i++) {
        const diff = Number((nums[i] - nums[i - 1]).toFixed(6))
        if (diff > 0 && diff < smallestDiff) {
          smallestDiff = diff
        }
      }
      if (Number.isFinite(smallestDiff) && smallestDiff > 0) {
        step = base.integerOnly ? Math.max(1, Math.round(smallestDiff)) : smallestDiff
      }

      inferred[axis.key] = { ...base, min, max, step }
    } else {
      const allowed = new Set(base.allOptions.map((o) => String(o)))
      const matched = axis.values.filter((v) => allowed.has(String(v)))
      inferred[axis.key] = {
        ...base,
        values: matched.length > 0 ? matched : base.values,
      }
    }
  }
  return inferred
}

/**
 * Build a monotonic `[0..1]` Plotly colorscale with explicit `cmin`/`cmax` bounds so
 * `0` (break-even for Net P&L and Return/DD, or `1.0` for Profit Factor) always sits at the
 * red->green transition, and `maxDrawdown` places lower drawdown at green without `reversescale`.
 */
export function buildMetricColorscale(
  metric: SweepMetric,
  rawValues: readonly (number | null | undefined)[]
): { colorscale: Array<[number, string]>; cmin: number; cmax: number } {
  const nums = rawValues.filter(
    (v): v is number => typeof v === 'number' && Number.isFinite(v)
  )
  const fallback: Array<[number, string]> = [
    [0, '#ef4444'],
    [0.5, '#facc15'],
    [1, '#10b981'],
  ]
  if (nums.length === 0) {
    return { colorscale: fallback, cmin: 0, cmax: 1 }
  }

  let cmin = Math.min(...nums)
  let cmax = Math.max(...nums)
  if (cmin === cmax) {
    const pad = Math.max(1, Math.abs(cmin) * 0.1)
    cmin -= pad
    cmax += pad
  }

  if (metric === 'maxDrawdown') {
    return {
      colorscale: [
        [0, '#10b981'],
        [0.35, '#84cc16'],
        [0.65, '#f59e0b'],
        [1, '#ef4444'],
      ],
      cmin,
      cmax,
    }
  }

  const pivot =
    metric === 'netProfit' || metric === 'returnToDrawdown'
      ? 0
      : metric === 'profitFactor'
        ? 1
        : null

  if (pivot !== null) {
    if (cmin >= pivot) {
      return {
        colorscale: [
          [0, '#facc15'],
          [0.35, '#84cc16'],
          [1, '#10b981'],
        ],
        cmin,
        cmax,
      }
    }
    if (cmax <= pivot) {
      return {
        colorscale: [
          [0, '#991b1b'],
          [0.55, '#ef4444'],
          [1, '#f97316'],
        ],
        cmin,
        cmax,
      }
    }
    const pivotNorm = Math.min(0.95, Math.max(0.05, (pivot - cmin) / (cmax - cmin)))
    return {
      colorscale: [
        [0, '#ef4444'],
        [Number((pivotNorm * 0.55).toFixed(4)), '#f97316'],
        [Number(pivotNorm.toFixed(4)), '#facc15'],
        [Number((pivotNorm + (1 - pivotNorm) * 0.3).toFixed(4)), '#84cc16'],
        [1, '#10b981'],
      ],
      cmin,
      cmax,
    }
  }

  // winRatePct or other positive-bounded percentage metrics
  return {
    colorscale: [
      [0, '#ef4444'],
      [0.45, '#f59e0b'],
      [0.65, '#84cc16'],
      [1, '#10b981'],
    ],
    cmin,
    cmax,
  }
}
