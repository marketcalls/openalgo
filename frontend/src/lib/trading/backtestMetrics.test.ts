import { describe, expect, it } from 'vitest'
import { attachAnalyticsToSummary, computeBacktestMetrics } from './backtestMetrics'

describe('computeBacktestMetrics', () => {
  it('computes trade averages, payoff ratio, side split, streaks, and risk ratios', () => {
    const startMs = Date.UTC(2026, 0, 1, 9, 15)
    const dayMs = 86_400_000
    // 12 trading days of equity
    const eqValues = [
      100000, 101200, 100800, 102500, 103100, 102000,
      104000, 105500, 104900, 106800, 107200, 108500,
    ]
    const equity = eqValues.map((eq, i) => ({
      barIndex: i,
      time: startMs + i * dayMs,
      equity: eq,
      drawdown: i === 2 ? -400 : i === 5 ? -1100 : 0,
      drawdownPercent: i === 2 ? -400 / 101200 : i === 5 ? -1100 / 103100 : 0,
    }))

    const trades = [
      { index: 1, side: 'long', netProfit: 1200, grossProfit: 1250, barsHeld: 5, maxFavourable: 1500, maxAdverse: -200, isOpen: false },
      { index: 2, side: 'short', netProfit: -400, grossProfit: -380, barsHeld: 3, maxFavourable: 100, maxAdverse: -450, isOpen: false },
      { index: 3, side: 'long', netProfit: 1700, grossProfit: 1750, barsHeld: 7, maxFavourable: 2000, maxAdverse: -150, isOpen: false },
      { index: 4, side: 'short', netProfit: 600, grossProfit: 630, barsHeld: 4, maxFavourable: 700, maxAdverse: -100, isOpen: false },
      { index: 5, side: 'long', netProfit: -1100, grossProfit: -1050, barsHeld: 2, maxFavourable: 50, maxAdverse: -1200, isOpen: false },
      { index: 6, side: 'long', netProfit: 2000, grossProfit: 2050, barsHeld: 6, maxFavourable: 2100, maxAdverse: -80, isOpen: false },
      { index: 7, side: 'short', netProfit: 1500, grossProfit: 1540, barsHeld: 5, maxFavourable: 1600, maxAdverse: -120, isOpen: false },
      { index: 8, side: 'long', netProfit: -600, grossProfit: -580, barsHeld: 3, maxFavourable: 90, maxAdverse: -620, isOpen: false },
      { index: 9, side: 'short', netProfit: 1900, grossProfit: 1940, barsHeld: 8, maxFavourable: 2100, maxAdverse: -110, isOpen: false },
      { index: 10, side: 'long', netProfit: 1300, grossProfit: 1340, barsHeld: 4, maxFavourable: 1400, maxAdverse: -90, isOpen: false },
    ]

    const summary = {
      capital: 100000,
      currency: 'INR',
      netProfit: 8100,
      returnPercent: 0.081,
      grossProfit: 10460,
      grossLoss: 2010,
      charges: 350,
      tradeCount: 10,
      openTradeCount: 0,
      wins: 7,
      losses: 3,
      scratches: 0,
      winRate: 0.7,
      averageWin: 10200 / 7,
      averageLoss: 2100 / 3,
      expectancy: 810,
      profitFactor: 10460 / 2010,
      maxDrawdown: -1100,
      maxDrawdownPercent: -1100 / 103100,
      longestDrawdownBars: 3,
      maxRunUp: 8500,
      maxRunUpPercent: 0.085,
      averageBarsHeld: 4.7,
      barsInMarket: 47,
      barCount: 100,
    }

    const metrics = computeBacktestMetrics({ summary, trades, equity, timeZone: 'Asia/Kolkata' })

    expect(metrics.averageWin).toBeCloseTo(10200 / 7, 2)
    expect(metrics.averageLoss).toBeCloseTo(700, 2)
    expect(metrics.payoffRatio).toBeCloseTo((10200 / 7) / 700, 3)
    expect(metrics.recoveryFactor).toBeCloseTo(8100 / 1100, 3)
    expect(metrics.timeInMarketPercent).toBeCloseTo(47, 1)
    expect(metrics.sharpeRatio).not.toBeNull()
    expect(metrics.sharpeRatio!).toBeGreaterThan(0)
    expect(metrics.sortinoRatio).not.toBeNull()
    expect(metrics.ulcerIndex).not.toBeNull()
    expect(metrics.var95Percent).not.toBeNull()
    expect(metrics.cvar95Percent).not.toBeNull()
    expect(metrics.sqn).not.toBeNull()
    expect(metrics.long.count).toBe(6)
    expect(metrics.short.count).toBe(4)
    expect(metrics.long.wins).toBe(4)
    expect(metrics.short.wins).toBe(3)

    const persisted = attachAnalyticsToSummary(summary, metrics)
    expect((persisted.analytics as Record<string, unknown>).sharpeRatio).toBe(metrics.sharpeRatio)
  })

  it('guards short runs with null for Sharpe/Sortino/VaR/SQN when sample size is too small', () => {
    const metrics = computeBacktestMetrics({
      summary: { capital: 100000, netProfit: 500, tradeCount: 1 },
      trades: [{ index: 1, side: 'long', netProfit: 500, isOpen: false }],
      equity: [{ barIndex: 0, time: Date.UTC(2026, 0, 1), equity: 100000 }],
    })
    expect(metrics.sharpeRatio).toBeNull()
    expect(metrics.sortinoRatio).toBeNull()
    expect(metrics.var95Percent).toBeNull()
    expect(metrics.sqn).toBeNull()
    expect(metrics.cagrPercent).toBeNull()
  })
})
