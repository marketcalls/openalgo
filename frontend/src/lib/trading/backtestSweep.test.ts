import { describe, expect, it } from 'vitest'
import type { InputDeclaration } from './backtestInputs'
import { foldBacktest } from './backtestFold'
import {
  ALL_SLICE_VALUE,
  build3DCubeModel,
  build3DSurfaceModel,
  buildHeatmapMatrix,
  buildMetricColorscale,
  buildSweepCombinations,
  computeComboKey,
  computeSweepContextKey,
  defaultAxisConfig,
  expandAxisValues,
  filterSweepPoints,
  inferAxisConfigsFromSuiteAxes,
  resolvePopulatedSlices,
  runPreparedParameterSweep,
  type SweepRunResult,
} from './backtestSweep'

const SWEEP_SOURCE = `//@version=1
fastLen = input(3, "Fast EMA", min = 2, max = 20)
slowLen = input(9, "Slow EMA", min = 5, max = 50)
strategy("sweep probe", capital = 100000, qty = 2)
fast = ema(close, fastLen)
slow = ema(close, slowLen)
if crossUp(fast, slow)
    buy(tag = "long")
if crossDown(fast, slow)
    close(tag = "long")
`

function waveBars(count = 160) {
  const start = 1_700_000_000_000
  return Array.from({ length: count }, (_, at) => {
    const close = 100 + at * 0.05 + Math.sin(at / 4) * 5
    const open = 100 + at * 0.05 + Math.sin((at - 1) / 4) * 5
    return {
      time: start + at * 60_000,
      open,
      high: Math.max(open, close) + 0.4,
      low: Math.min(open, close) - 0.4,
      close,
      volume: 100,
      oi: null,
    }
  })
}

async function compileSweepProbe() {
  const { sourceFile, lex, parseTokens, check, emit, DiagnosticBag } = await import(
    'openalgo-script'
  )
  const bag = new DiagnosticBag()
  const handle = sourceFile('sweep_probe.oscript', SWEEP_SOURCE)
  const checked = check(handle, parseTokens(handle, lex(handle, bag), bag), bag)
  const emitted = emit(handle, checked, bag, {})
  if (!emitted.program) throw new Error('Failed to compile sweep probe')
  return emitted.program
}

describe('axis config & range expansion', () => {
  it('avoids floating-point drift and clamps strictly inside declared bounds', () => {
    const decl: InputDeclaration = {
      key: 'mult',
      kind: 'number',
      label: 'Multiplier',
      default: ['n', 1.5],
      min: 0.5,
      max: 2.0,
      step: 0.5,
      options: null,
      group: 'Indicators',
      tooltip: null,
    }
    const axis = defaultAxisConfig(decl)
    expect(axis?.kind).toBe('number')
    if (axis?.kind === 'number') {
      axis.min = 0
      axis.max = 5
      expect(expandAxisValues(axis)).toEqual([0.5, 1, 1.5, 2])
    }

    const textDecl: InputDeclaration = {
      key: 'sess',
      kind: 'string',
      label: 'Session',
      default: ['s', '0915-1515'],
      min: null,
      max: null,
      step: null,
      options: null,
      group: 'Session',
      tooltip: null,
    }
    expect(defaultAxisConfig(textDecl)).toBeNull()
  })

  it('enforces maxRuns cap unless deterministic sampling is enabled', () => {
    const a = {
      key: 'a',
      label: 'A',
      group: '',
      kind: 'number' as const,
      min: 1,
      max: 20,
      step: 1,
      declaredMin: 1,
      declaredMax: 20,
      integerOnly: true,
    }
    const b = { ...a, key: 'b', label: 'B' }
    const blocked = buildSweepCombinations([a, b], { maxRuns: 200 })
    expect(blocked.totalCount).toBe(400)
    expect(blocked.truncated).toBe(true)
    expect(blocked.combinations).toHaveLength(0)

    const sampled1 = buildSweepCombinations([a, b], {
      maxRuns: 50,
      sampleIfExceeded: true,
      seed: 123,
    })
    const sampled2 = buildSweepCombinations([a, b], {
      maxRuns: 50,
      sampleIfExceeded: true,
      seed: 123,
    })
    expect(sampled1.combinations).toHaveLength(50)
    expect(sampled1.combinations).toEqual(sampled2.combinations)
  })
})

describe('heatmap plateau detection', () => {
  it('ranks a broad profitable plateau above an isolated 1-cell spike', () => {
    const mk = (x: number, y: number, net: number): SweepRunResult => ({
      id: `x=${x}|y=${y}`,
      values: { x, y },
      ok: true,
      tradeCount: 20,
      netProfit: net,
      returnPercentPct: net / 1000,
      maxDrawdown: 100,
      profitFactor: net > 0 ? 1.5 : 0.7,
      winRatePct: 55,
      returnToDrawdown: net / 100,
      ranMs: 1,
    })

    // (x=1, y=1) is a lone spike surrounded by losses; (x=3, y=3) sits in a solid green plateau
    const runs: SweepRunResult[] = [
      mk(1, 1, 2000),
      mk(2, 1, -500),
      mk(3, 1, 900),
      mk(1, 2, -500),
      mk(2, 2, -400),
      mk(3, 2, 1100),
      mk(1, 3, -200),
      mk(2, 3, 1000),
      mk(3, 3, 1200),
    ]

    const matrix = buildHeatmapMatrix(
      {
        axes: [
          { key: 'x', label: 'X', values: [1, 2, 3] },
          { key: 'y', label: 'Y', values: [1, 2, 3] },
        ],
        runs,
      },
      'x',
      'y',
      'netProfit'
    )

    expect(matrix.bestCellKey).toBe('1|1')
    expect(matrix.bestPlateauCellKey).toBe('3|3')
  })
})

describe('real OpenScript 2D parameter sweep', () => {
  it('runs a 3x3 sweep through foldBacktest and builds a populated heatmap', async () => {
    const program = await compileSweepProbe()
    const bars = waveBars(160)
    const result = await runPreparedParameterSweep(
      {
        program,
        bars,
        contract: {
          currency: 'INR',
          symbol: 'TEST',
          exchange: 'NSE',
          tickSize: 0.05,
          lotSize: 1,
          pointValue: 1,
          digits: 2,
          usedFallback: false,
        },
        priced: {
          currency: 'INR',
          symbol: 'TEST',
          exchange: 'NSE',
          tickSize: 0.05,
          lotSize: 1,
          pointValue: 1,
          digits: 2,
        },
        instrument: { interval: '1m', timezone: 'UTC', hasVolume: true },
        inputs: {},
      },
      [
        {
          key: 'fastLen',
          label: 'Fast EMA',
          group: '',
          kind: 'number',
          min: 2,
          max: 4,
          step: 1,
          declaredMin: 2,
          declaredMax: 20,
          integerOnly: true,
        },
        {
          key: 'slowLen',
          label: 'Slow EMA',
          group: '',
          kind: 'number',
          min: 8,
          max: 12,
          step: 2,
          declaredMin: 5,
          declaredMax: 50,
          integerOnly: true,
        },
      ],
      { execute: (msg) => foldBacktest(msg) }
    )

    expect(result.ok).toBe(true)
    expect(result.runs).toHaveLength(9)
    expect(result.runs.every((r) => r.ok)).toBe(true)

    const validWinRates = result.runs
      .map((r) => r.winRatePct)
      .filter((v): v is number => v !== null)
    expect(validWinRates.length).toBeGreaterThan(0)
    // Scaled 0..100 percentage rather than raw 0..1 fraction
    expect(validWinRates.some((w) => w > 1)).toBe(true)

    const matrix = buildHeatmapMatrix(result, 'fastLen', 'slowLen', 'netProfit')
    expect(matrix.rows).toHaveLength(3)
    expect(matrix.rows[0]).toHaveLength(3)
    expect(matrix.bestCellKey).not.toBeNull()
  })

  it('skips cached comboKeys and collates new sweep results with existing cells', async () => {
    const program = await compileSweepProbe()
    const bars = waveBars(120)
    const cachedCell: SweepRunResult = {
      id: 'fastLen=2|slowLen=8',
      comboKey: computeComboKey({ fastLen: 2, slowLen: 8 }),
      values: { fastLen: 2, slowLen: 8 },
      ok: true,
      tradeCount: 7,
      netProfit: 777,
      returnPercentPct: 0.77,
      maxDrawdown: 50,
      profitFactor: 2.1,
      winRatePct: 70,
      returnToDrawdown: 15.5,
      ranMs: 1,
    }

    let execCount = 0
    const res = await runPreparedParameterSweep(
      {
        program,
        bars,
        contract: {
          currency: 'INR',
          symbol: 'TEST',
          exchange: 'NSE',
          tickSize: 0.05,
          lotSize: 1,
          pointValue: 1,
          digits: 2,
          usedFallback: false,
        },
        priced: {
          currency: 'INR',
          symbol: 'TEST',
          exchange: 'NSE',
          tickSize: 0.05,
          lotSize: 1,
          pointValue: 1,
          digits: 2,
        },
        instrument: { interval: '1m', timezone: 'UTC', hasVolume: true },
        inputs: {},
      },
      [
        {
          key: 'fastLen',
          label: 'Fast EMA',
          group: '',
          kind: 'number',
          min: 2,
          max: 3,
          step: 1,
          declaredMin: 2,
          declaredMax: 20,
          integerOnly: true,
        },
        {
          key: 'slowLen',
          label: 'Slow EMA',
          group: '',
          kind: 'number',
          min: 8,
          max: 10,
          step: 2,
          declaredMin: 5,
          declaredMax: 50,
          integerOnly: true,
        },
      ],
      {
        existingCells: [cachedCell],
        execute: (msg) => {
          execCount++
          return foldBacktest(msg)
        },
      }
    )

    expect(res.ok).toBe(true)
    expect(res.cachedCount).toBe(1)
    expect(res.newRunCount).toBe(3)
    expect(execCount).toBe(3)
    expect(res.runs).toHaveLength(4)

    const k1 = computeSweepContextKey({
      strategyFile: 'a.oscript',
      strategyHash: 'sha256:1',
      symbol: 'NIFTY',
      exchange: 'NFO',
      interval: '1m',
      startDate: '2026-11-01',
      endDate: '2026-12-01',
      fixedInputs: {},
    })
    const k2 = computeSweepContextKey({
      strategyFile: 'a.oscript',
      strategyHash: 'sha256:2',
      symbol: 'NIFTY',
      exchange: 'NFO',
      interval: '1m',
      startDate: '2026-11-01',
      endDate: '2026-12-01',
      fixedInputs: {},
    })
    expect(k1).not.toBe(k2)
  })
})

describe('multi-slider point filtering & 3D trace builders', () => {
  it('filters by profitableOnly, minTrades, maxDrawdownCap, keepPercent, and hollowMiddle', () => {
    const runs: SweepRunResult[] = [
      { id: '1', values: { x: 1, y: 1, z: 'ema' }, ok: true, tradeCount: 20, netProfit: 1000, returnPercentPct: 1, maxDrawdown: 100, profitFactor: 2.0, winRatePct: 60, returnToDrawdown: 10, ranMs: 1 },
      { id: '2', values: { x: 2, y: 1, z: 'sma' }, ok: true, tradeCount: 15, netProfit: 600, returnPercentPct: 0.6, maxDrawdown: 120, profitFactor: 1.5, winRatePct: 55, returnToDrawdown: 5, ranMs: 1 },
      { id: '3', values: { x: 3, y: 1, z: 'ema' }, ok: true, tradeCount: 3, netProfit: 800, returnPercentPct: 0.8, maxDrawdown: 50, profitFactor: 3.0, winRatePct: 70, returnToDrawdown: 16, ranMs: 1 },
      { id: '4', values: { x: 4, y: 1, z: 'ema' }, ok: true, tradeCount: 18, netProfit: -200, returnPercentPct: -0.2, maxDrawdown: 400, profitFactor: 0.8, winRatePct: 40, returnToDrawdown: -0.5, ranMs: 1 },
      { id: '5', values: { x: 5, y: 1, z: 'sma' }, ok: true, tradeCount: 22, netProfit: 300, returnPercentPct: 0.3, maxDrawdown: 150, profitFactor: 1.2, winRatePct: 52, returnToDrawdown: 2, ranMs: 1 },
      { id: '6', values: { x: 6, y: 1, z: 'ema' }, ok: true, tradeCount: 25, netProfit: 50, returnPercentPct: 0.05, maxDrawdown: 180, profitFactor: 1.05, winRatePct: 50, returnToDrawdown: 0.27, ranMs: 1 },
    ]

    const filtered = filterSweepPoints(runs, {
      metric: 'netProfit',
      profitableOnly: true,
      keepPercent: 50,
      hollowMiddle: false,
      minTrades: 10,
      maxDrawdownCap: 160,
      opacity: 0.8,
      pointSize: 6,
    })
    // Run 3 dropped by minTrades=10, Run 4 dropped by profitableOnly & maxDD; remaining [1000, 600, 300] -> top 50% keeps 2
    expect(filtered.filteredRuns.map((r) => r.id)).toEqual(['1', '2'])

    const hollow = filterSweepPoints(runs, {
      metric: 'netProfit',
      profitableOnly: false,
      keepPercent: 100,
      hollowMiddle: true,
      minTrades: 0,
      maxDrawdownCap: null,
      opacity: 0.8,
      pointSize: 6,
    })
    // Hollow keeps top 25% (ceil(6*0.25)=2 -> ids 1, 3) and bottom 15% (floor(6*0.85)=5 -> id 4)
    expect(hollow.filteredRuns.map((r) => r.id)).toEqual(['1', '3', '4'])

    const cube = build3DCubeModel(
      runs,
      [
        { key: 'x', label: 'X', values: [1, 2, 3, 4, 5, 6] },
        { key: 'y', label: 'Y', values: [1] },
        { key: 'z', label: 'MA Type', values: ['ema', 'sma'] },
      ],
      'x',
      'y',
      'z',
      'netProfit',
      0.75,
      6,
      '1',
      '1'
    )
    expect(cube.xAxis.isNumeric).toBe(true)
    expect(cube.xAxis.range).toEqual([0.7, 6.3])
    expect(cube.xAxis.tickvals).toEqual([1, 2, 3, 4, 5, 6])
    expect(cube.zAxis.isNumeric).toBe(false)
    expect(cube.zAxis.ticktext).toEqual(['ema', 'sma'])
    expect(cube.zAxis.range).toEqual([-0.4, 1.4])
    expect(cube.x).toHaveLength(6)

    const cubeSubset = build3DCubeModel(
      filtered.filteredRuns,
      [
        { key: 'x', label: 'X', values: [1, 2, 3, 4, 5, 6] },
        { key: 'y', label: 'Y', values: [1] },
        { key: 'z', label: 'MA Type', values: ['ema', 'sma'] },
      ],
      'x',
      'y',
      'z',
      'netProfit',
      0.75,
      6
    )
    expect(cubeSubset.xAxis.range).toEqual(cube.xAxis.range)
    expect(cubeSubset.zAxis.range).toEqual(cube.zAxis.range)

    const matrix = buildHeatmapMatrix(
      { axes: [{ key: 'x', label: 'X', values: [1, 2] }, { key: 'y', label: 'Y', values: [1] }], runs },
      'x',
      'y',
      'netProfit'
    )
    const surface = build3DSurfaceModel(matrix, [
      { key: 'x', label: 'X', values: [1, 2] },
      { key: 'y', label: 'Y', values: [1] },
    ])
    expect(surface.z[0]).toEqual([1000, 600])
  })

  it('samples strictly unseen combinations across consecutive collated batches', async () => {
    const program = await compileSweepProbe()
    const bars = waveBars(100)
    const axes = [
      {
        key: 'fastLen',
        label: 'Fast EMA',
        group: '',
        kind: 'number' as const,
        min: 2,
        max: 6,
        step: 1,
        declaredMin: 2,
        declaredMax: 20,
        integerOnly: true,
      },
      {
        key: 'slowLen',
        label: 'Slow EMA',
        group: '',
        kind: 'number' as const,
        min: 8,
        max: 14,
        step: 2,
        declaredMin: 5,
        declaredMax: 50,
        integerOnly: true,
      },
    ]
    const prepared = {
      program,
      bars,
      contract: {
        currency: 'INR',
        symbol: 'TEST',
        exchange: 'NSE',
        tickSize: 0.05,
        lotSize: 1,
        pointValue: 1,
        digits: 2,
        usedFallback: false,
      },
      priced: {
        currency: 'INR',
        symbol: 'TEST',
        exchange: 'NSE',
        tickSize: 0.05,
        lotSize: 1,
        pointValue: 1,
        digits: 2,
      },
      instrument: { interval: '1m', timezone: 'UTC', hasVolume: true },
      inputs: {},
    }

    // Total grid = 5 * 4 = 20. Sampling 8 twice should yield 16 distinct runs, then remaining 4 on batch 3.
    const batch1 = await runPreparedParameterSweep(prepared, axes, {
      maxRuns: 8,
      sampleIfExceeded: true,
      sampleUnseen: true,
      execute: (msg) => foldBacktest(msg),
    })
    expect(batch1.ok).toBe(true)
    expect(batch1.newRunCount).toBe(8)
    expect(batch1.runs).toHaveLength(8)
    expect(batch1.totalGridCount).toBe(20)

    const batch2 = await runPreparedParameterSweep(prepared, axes, {
      maxRuns: 8,
      sampleIfExceeded: true,
      sampleUnseen: true,
      existingCells: batch1.runs,
      execute: (msg) => foldBacktest(msg),
    })
    expect(batch2.ok).toBe(true)
    expect(batch2.newRunCount).toBe(8)
    expect(batch2.cachedCount).toBe(8)
    expect(batch2.runs).toHaveLength(16)

    const batch3 = await runPreparedParameterSweep(prepared, axes, {
      maxRuns: 8,
      sampleIfExceeded: true,
      sampleUnseen: true,
      existingCells: batch2.runs,
      execute: (msg) => foldBacktest(msg),
    })
    expect(batch3.ok).toBe(true)
    expect(batch3.newRunCount).toBe(4)
    expect(batch3.runs).toHaveLength(20)

    const batch4 = await runPreparedParameterSweep(prepared, axes, {
      maxRuns: 8,
      sampleIfExceeded: true,
      sampleUnseen: true,
      existingCells: batch3.runs,
      execute: (msg) => foldBacktest(msg),
    })
    expect(batch4.ok).toBe(true)
    expect(batch4.newRunCount).toBe(0)
    expect(batch4.exhaustedUnseen).toBe(true)
    expect(batch4.runs).toHaveLength(20)
  })

  it('infers checklist ranges and step sizes from archived sweep axes', () => {
    const inferred = inferAxisConfigsFromSuiteAxes(
      [
        { key: 'fastLen', label: 'Fast EMA', values: [4, 6, 8, 10] },
        { key: 'mode', label: 'MA Mode', values: ['ema'] },
      ],
      {
        fastLen: {
          key: 'fastLen',
          label: 'Fast EMA',
          group: 'Indicators',
          kind: 'number',
          min: 2,
          max: 20,
          step: 1,
          declaredMin: 2,
          declaredMax: 20,
          integerOnly: true,
        },
        mode: {
          key: 'mode',
          label: 'MA Mode',
          group: 'Indicators',
          kind: 'select',
          values: ['ema', 'sma'],
          allOptions: ['ema', 'sma'],
        },
      }
    )

    expect(inferred.fastLen).toMatchObject({ min: 4, max: 10, step: 2 })
    expect(inferred.mode).toMatchObject({ values: ['ema'] })
  })

  it('skips missing Z coordinates, supports ALL slice, and recovers from empty slices', () => {
    const legacy: SweepRunResult = {
      id: 'legacy',
      values: { x: 10, y: 20 },
      ok: true,
      tradeCount: 15,
      netProfit: 500,
      returnPercentPct: 0.5,
      maxDrawdown: 50,
      profitFactor: 1.8,
      winRatePct: 60,
      returnToDrawdown: 10,
      ranMs: 1,
    }
    const active: SweepRunResult = {
      id: 'active',
      values: { x: 12, y: 24, z: 37, gate: true, level: 10 },
      ok: true,
      tradeCount: 20,
      netProfit: 1200,
      returnPercentPct: 1.2,
      maxDrawdown: 80,
      profitFactor: 2.2,
      winRatePct: 65,
      returnToDrawdown: 15,
      ranMs: 1,
    }

    const cube = build3DCubeModel(
      [legacy, active],
      [
        { key: 'x', label: 'X', values: [10, 12] },
        { key: 'y', label: 'Y', values: [20, 24] },
        { key: 'z', label: 'Z', values: [37] },
      ],
      'x',
      'y',
      'z',
      'netProfit',
      0.8,
      6
    )
    expect(cube.x).toEqual([12])
    expect(cube.z).toEqual([37])

    // Explicit false matches 0 runs; ALL slice matches the valid run
    const emptyGate = filterSweepPoints(
      [legacy, active],
      {
        metric: 'netProfit',
        profitableOnly: false,
        keepPercent: 100,
        hollowMiddle: false,
        minTrades: 0,
        maxDrawdownCap: null,
        opacity: 0.8,
        pointSize: 6,
      },
      { gate: false }
    )
    expect(emptyGate.filteredRuns).toHaveLength(0)

    const allSlices = filterSweepPoints(
      [legacy, active],
      {
        metric: 'netProfit',
        profitableOnly: false,
        keepPercent: 100,
        hollowMiddle: false,
        minTrades: 0,
        maxDrawdownCap: null,
        opacity: 0.8,
        pointSize: 6,
      },
      { gate: ALL_SLICE_VALUE, level: ALL_SLICE_VALUE }
    )
    expect(allSlices.filteredRuns).toHaveLength(2)

    const resolved = resolvePopulatedSlices(
      [legacy, active],
      [
        { key: 'gate', label: 'Gate', values: [false, true] },
        { key: 'level', label: 'Level', values: [8, 10] },
      ],
      ['x', 'y', 'z'],
      { gate: false, level: 8 },
      true
    )
    expect(resolved).toEqual({ gate: ALL_SLICE_VALUE, level: ALL_SLICE_VALUE })
  })

  it('anchors zero break-even on Net PnL colorscales and keeps loss-only ranges red', () => {
    const skewed = buildMetricColorscale('netProfit', [-30000, -5000, 10000])
    expect(skewed.cmin).toBe(-30000)
    expect(skewed.cmax).toBe(10000)
    // 0 sits at 30000 / 40000 = 0.75 with break-even yellow (#facc15)
    expect(skewed.colorscale.find(([, c]) => c === '#facc15')?.[0]).toBe(0.75)

    const allLoss = buildMetricColorscale('netProfit', [-20000, -1000])
    expect(allLoss.colorscale[allLoss.colorscale.length - 1]?.[1]).toBe('#f97316')

    const dd = buildMetricColorscale('maxDrawdown', [100, 500])
    expect(dd.colorscale[0]?.[1]).toBe('#10b981')
    expect(dd.colorscale[dd.colorscale.length - 1]?.[1]).toBe('#ef4444')
  })

  it('filters heatmap and 3D cube/surface bounds dynamically using custom axis min/max', () => {
    const mk = (x: number, y: number, z: number, net: number): SweepRunResult => ({
      id: `${x}|${y}|${z}`,
      values: { x, y, z },
      ok: true,
      tradeCount: 20,
      netProfit: net,
      returnPercentPct: net / 1000,
      maxDrawdown: 100,
      profitFactor: 1.5,
      winRatePct: 55,
      returnToDrawdown: net / 100,
      ranMs: 1,
    })
    const runs = [
      mk(10, 2, 5, 100),
      mk(28, 4, 8, 500),
      mk(40, 6, 12, 900),
      mk(120, 8, 20, 1500),
    ]
    const axes = [
      { key: 'x', label: 'X', values: [10, 28, 40, 120] },
      { key: 'y', label: 'Y', values: [2, 4, 6, 8] },
      { key: 'z', label: 'Z', values: [5, 8, 12, 20] },
    ]
    const bounds = { x: { min: 25, max: 50 }, z: { min: 7, max: 15 } }

    const filtered = filterSweepPoints(
      runs,
      {
        metric: 'netProfit',
        profitableOnly: false,
        keepPercent: 100,
        hollowMiddle: false,
        minTrades: 0,
        maxDrawdownCap: null,
        opacity: 0.8,
        pointSize: 6,
      },
      {},
      bounds
    )
    expect(filtered.filteredRuns.map((r) => r.id)).toEqual(['40|6|12', '28|4|8'])

    const cube = build3DCubeModel(
      filtered.filteredRuns,
      axes,
      'x',
      'y',
      'z',
      'netProfit',
      0.8,
      6,
      null,
      null,
      bounds
    )
    expect(cube.x).toEqual([40, 28])
    expect(cube.xAxis.range).toEqual([23.5, 51.5])
    expect(cube.xAxis.tickvals).toEqual([28, 40])
    expect(cube.zAxis.tickvals).toEqual([8, 12])

    const matrix = buildHeatmapMatrix({ axes, runs }, 'x', 'y', 'netProfit', {}, bounds)
    expect(matrix.xValues).toEqual([28, 40])
  })

  it('emits periodic checkpoints during larger unattended batches', async () => {
    const program = await compileSweepProbe()
    const bars = waveBars(80)
    const checkpoints: number[] = []
    const res = await runPreparedParameterSweep(
      {
        program,
        bars,
        contract: {
          currency: 'INR',
          symbol: 'TEST',
          exchange: 'NSE',
          tickSize: 0.05,
          lotSize: 1,
          pointValue: 1,
          digits: 2,
          usedFallback: false,
        },
        priced: {
          currency: 'INR',
          symbol: 'TEST',
          exchange: 'NSE',
          tickSize: 0.05,
          lotSize: 1,
          pointValue: 1,
          digits: 2,
        },
        instrument: { interval: '1m', timezone: 'UTC', hasVolume: true },
        inputs: {},
      },
      [
        {
          key: 'fastLen',
          label: 'Fast EMA',
          group: '',
          kind: 'number',
          min: 2,
          max: 4,
          step: 1,
          declaredMin: 2,
          declaredMax: 20,
          integerOnly: true,
        },
        {
          key: 'slowLen',
          label: 'Slow EMA',
          group: '',
          kind: 'number',
          min: 8,
          max: 12,
          step: 2,
          declaredMin: 5,
          declaredMax: 50,
          integerOnly: true,
        },
      ],
      {
        maxRuns: 500,
        checkpointInterval: 4,
        onCheckpoint: (partial) => {
          checkpoints.push(partial.runs.length)
        },
        execute: (msg) => foldBacktest(msg),
      }
    )

    expect(res.ok).toBe(true)
    expect(res.runs).toHaveLength(9)
    expect(checkpoints).toEqual([4, 8])
  })
})
