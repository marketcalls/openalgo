import { describe, expect, it } from 'vitest'
import { foldBacktest } from './backtestFold'
import {
  analyzeOutlierDrop,
  analyzeTradeRobustness,
  computeStressScorecard,
  estimateBreakEvenSlippageTicks,
  jitterBars,
  runMonteCarloStress,
  runPreparedStressScenarios,
  splitBarsChronologically,
  withStrategyCostOverride,
} from './backtestStress'

const STRATEGY_WITH_COSTS = `//@version=1
cap = input(100000, "Capital", min = 1)
comm = input(10, "Commission", min = 0)
slip = input(1, "Slippage", min = 0)
strategy("stress probe", capital = cap, commission = comm, commissionType = "perTrade", slippage = slip, qty = 2)
fast = ema(close, 3)
slow = ema(close, 9)
if crossUp(fast, slow)
    buy(tag = "long")
if crossDown(fast, slow)
    close(tag = "long")
`

function waveBars(count = 240) {
  const start = 1_700_000_000_000
  return Array.from({ length: count }, (_, at) => {
    const trend = at * 0.08
    const wave = Math.sin(at / 4) * 6
    const close = 100 + trend + wave
    const open = 100 + trend + Math.sin((at - 1) / 4) * 6
    return {
      time: start + at * 60_000,
      open,
      high: Math.max(open, close) + 0.5,
      low: Math.min(open, close) - 0.5,
      close,
      volume: 100,
      oi: null,
    }
  })
}

async function compileTestStrategy(sourceText: string) {
  const { sourceFile, lex, parseTokens, check, emit, DiagnosticBag } = await import(
    'openalgo-script'
  )
  const bag = new DiagnosticBag()
  const handle = sourceFile('stress_probe.oscript', sourceText)
  const checked = check(handle, parseTokens(handle, lex(handle, bag), bag), bag)
  const emitted = emit(handle, checked, bag, {})
  if (!emitted.program) {
    throw new Error('Failed to compile test strategy')
  }
  return emitted.program
}

describe('Monte Carlo & outlier stress math', () => {
  it('is deterministic for a given seed and computes sensible distribution tails', () => {
    const pnls = [450, -180, 620, -210, 310, -150, 890, -240, 275, -120, 510, -190]
    const first = runMonteCarloStress(pnls, 100000, 400, 42)
    const second = runMonteCarloStress(pnls, 100000, 400, 42)

    expect(first).toEqual(second)
    expect(first.bootstrapP5NetProfit).toBeLessThanOrEqual(first.bootstrapMedianNetProfit)
    expect(first.bootstrapMedianNetProfit).toBeLessThanOrEqual(first.bootstrapP95NetProfit)
    expect(first.sequenceMedianDrawdown).toBeLessThanOrEqual(first.sequenceP95Drawdown)
    expect(first.sequenceP95Drawdown).toBeLessThanOrEqual(first.sequenceP99Drawdown)
    expect(first.sequenceWorstLosingStreak).toBeGreaterThanOrEqual(1)
    expect(first.histogram.reduce((sum, b) => sum + b.count, 0)).toBe(400)
  })

  it('computes outlier dependency when top winning trades are dropped', () => {
    // 1 huge outlier + modest steady edge
    const pnls = [5000, 200, 150, -100, 180, -90, 220, -80]
    const total = pnls.reduce((a, b) => a + b, 0)
    const drops = analyzeOutlierDrop(pnls, total)

    const drop1 = drops.find((d) => d.id === 'drop_top_1')!
    expect(drop1.removedCount).toBe(1)
    expect(drop1.removedProfit).toBe(5000)
    expect(drop1.remainingNetProfit).toBe(total - 5000)
    expect(drop1.survivesProfitable).toBe(true)

    const fragileDrops = analyzeOutlierDrop([5000, -400, -500, -600, 100], 3600)
    expect(fragileDrops[0].remainingNetProfit).toBe(-1400)
    expect(fragileDrops[0].survivesProfitable).toBe(false)
  })

  it('ignores open trades in realized trade robustness', () => {
    const report = analyzeTradeRobustness(
      [
        { netProfit: 300, isOpen: false },
        { netProfit: -100, isOpen: false },
        { netProfit: 9999, isOpen: true },
      ],
      100000,
      100,
      7
    )
    expect(report.closedTradeCount).toBe(2)
    expect(report.baselineNetProfit).toBe(200)
  })
})

describe('OHLC jitter, bar split & break-even interpolation', () => {
  it('perturbs OHLC prices on valid tick increments and preserves high/low envelope', () => {
    const bars = waveBars(50)
    const noisy = jitterBars(bars, 0.05, 2, 99)
    expect(noisy).toHaveLength(bars.length)
    for (const bar of noisy) {
      expect(bar.high!).toBeGreaterThanOrEqual(Math.max(bar.open!, bar.close!, bar.low!))
      expect(bar.low!).toBeLessThanOrEqual(Math.min(bar.open!, bar.close!, bar.high!))
    }
  })

  it('splits chronologically and estimates break-even slippage ticks linearly', () => {
    const bars = waveBars(101)
    const { firstHalf, secondHalf } = splitBarsChronologically(bars)
    expect(firstHalf).toHaveLength(50)
    expect(secondHalf).toHaveLength(51)

    const be = estimateBreakEvenSlippageTicks(1000, [
      {
        id: 'slip_1',
        category: 'friction',
        label: '+1t',
        description: '',
        ok: true,
        barCount: 100,
        tradeCount: 10,
        netProfit: 600,
        returnPercent: 0.6,
        maxDrawdown: 100,
        profitFactor: 1.5,
        winRate: 50,
        deltaNetProfit: -400,
        ranMs: 1,
      },
      {
        id: 'slip_2',
        category: 'friction',
        label: '+2t',
        description: '',
        ok: true,
        barCount: 100,
        tradeCount: 10,
        netProfit: -200,
        returnPercent: -0.2,
        maxDrawdown: 300,
        profitFactor: 0.8,
        winRate: 40,
        deltaNetProfit: -1200,
        ranMs: 1,
      },
    ])
    // Crosses zero between +1 tick (+600) and +2 ticks (-200) => 1.75 => 1.8 rounded
    expect(be).toBe(1.8)
  })
})

describe('real OpenScript engine stress execution (no OS6023)', () => {
  it('overrides input-backed slippage & commission and runs all stress scenarios cleanly', async () => {
    const program = await compileTestStrategy(STRATEGY_WITH_COSTS)
    const bars = waveBars(240)
    const contract = {
      currency: 'INR',
      symbol: 'TEST',
      exchange: 'NSE',
      tickSize: 0.05,
      lotSize: 1,
      pointValue: 1,
      digits: 2,
      usedFallback: false,
    }
    const priced = {
      currency: 'INR',
      symbol: 'TEST',
      exchange: 'NSE',
      tickSize: 0.05,
      lotSize: 1,
      pointValue: 1,
      digits: 2,
    }
    const inputs = { comm: 15, slip: 1 }

    const overridden = withStrategyCostOverride(program, inputs, {
      extraSlippageTicks: 4,
      commissionMultiplier: 2,
    }) as { meta: { strategy: { slippage: number; commission: number } } }
    expect(overridden.meta.strategy.slippage).toBe(5)
    expect(overridden.meta.strategy.commission).toBe(30)

    const result = await runPreparedStressScenarios(
      {
        program,
        bars,
        contract,
        priced,
        instrument: { interval: '1m', timezone: 'UTC', hasVolume: true },
        inputs,
      },
      {
        includeFriction: true,
        includeRegimeSplit: true,
        includeTickJitter: true,
        monteCarloIterations: 200,
        execute: (msg) => foldBacktest(msg),
      }
    )

    expect(result.ok).toBe(true)
    expect(result.scenarios.length).toBeGreaterThanOrEqual(9)
    for (const s of result.scenarios) {
      expect(s.ok, `scenario ${s.id} failed with ${s.error}`).toBe(true)
    }

    const base = result.scenarios.find((s) => s.id === 'baseline')!
    const slip10 = result.scenarios.find((s) => s.id === 'slip_10')!
    const comm2x = result.scenarios.find((s) => s.id === 'comm_2x')!
    expect(base.tradeCount).toBeGreaterThan(0)
    // Extra slippage and 2x commission strictly erode or match baseline profit
    expect(slip10.netProfit).toBeLessThanOrEqual(base.netProfit)
    expect(comm2x.netProfit).toBeLessThan(base.netProfit)
    expect(result.scorecard.checks).toHaveLength(5)
    expect(['Robust', 'Moderate', 'Fragile']).toContain(result.scorecard.grade)
  })

  it('grades scorecard cleanly across scenarios', () => {
    const robustness = analyzeTradeRobustness(
      Array.from({ length: 35 }, (_, i) => ({
        netProfit: i % 3 === 0 ? -120 : 250,
        isOpen: false,
      })),
      100000,
      200,
      11
    )
    const scorecard = computeStressScorecard(robustness, [
      {
        id: 'slip_5',
        category: 'friction',
        label: '+5t',
        description: '',
        ok: true,
        barCount: 200,
        tradeCount: 35,
        netProfit: 3200,
        returnPercent: 3.2,
        maxDrawdown: 500,
        profitFactor: 2.1,
        winRate: 65,
        deltaNetProfit: -400,
        ranMs: 1,
      },
      {
        id: 'regime_h1',
        category: 'regime',
        label: 'H1',
        description: '',
        ok: true,
        barCount: 100,
        tradeCount: 18,
        netProfit: 1800,
        returnPercent: 1.8,
        maxDrawdown: 300,
        profitFactor: 2.0,
        winRate: 65,
        deltaNetProfit: -1800,
        ranMs: 1,
      },
      {
        id: 'regime_h2',
        category: 'regime',
        label: 'H2',
        description: '',
        ok: true,
        barCount: 100,
        tradeCount: 17,
        netProfit: 1800,
        returnPercent: 1.8,
        maxDrawdown: 300,
        profitFactor: 2.0,
        winRate: 65,
        deltaNetProfit: -1800,
        ranMs: 1,
      },
    ])
    expect(scorecard.grade).toBe('Robust')
    expect(scorecard.score).toBe(100)
  })
})
