/**
 * Product selection on the charting terminal.
 *
 * MCX, NCO and CDS masters carry `lotsize: 1` for every single contract - all
 * 15,772 MCX rows, all 27,335 NCO rows and all 7,691 CDS rows in a current
 * master. NFO and BFO never do (20, 25, 30, 50, 65 ...). So a derivative test
 * written as `DERIVATIVE_EXCHANGES.has(exchange) && lotsize > 1` reads every
 * commodity and currency contract as cash equity and offers CNC, which those
 * segments do not accept - the broker rejects the order. See issue #1752.
 *
 * These cases are deliberately lot-size-free: the exchange is the only input,
 * so the guard cannot be reintroduced without failing here.
 */

import { readFileSync } from 'node:fs'
import { join } from 'node:path'

import { CandleBuilder, type IndicatorState } from 'openalgo-charts'
import { describe, expect, it, vi } from 'vitest'

import { priceDp } from './format'
import {
  buildOrderTicket,
  dedupeIndicators,
  ORDER_COOLDOWN_MS,
  orderUnits,
  productOptionsFor,
  resolveTick,
  type SymbolView,
  sameIndicatorInstances,
  sameIndicatorRecords,
  TradingTerminal,
  usesLots,
} from './terminal'

/** Every segment whose contracts carry lotsize 1 in the master. */
const LOTSIZE_ONE_SEGMENTS = ['MCX', 'NCO', 'CDS', 'BCD', 'NCDEX']
/** Segments with a real lot size, which worked before the fix too. */
const REAL_LOTSIZE_SEGMENTS = ['NFO', 'BFO']
const CASH_EQUITY = ['NSE', 'BSE']

describe('productOptionsFor', () => {
  it.each(LOTSIZE_ONE_SEGMENTS)('%s offers NRML, not CNC, despite lotsize 1', (exchange) => {
    expect(productOptionsFor(exchange)).toEqual(['MIS', 'NRML'])
  })

  it.each(REAL_LOTSIZE_SEGMENTS)('%s still offers NRML', (exchange) => {
    expect(productOptionsFor(exchange)).toEqual(['MIS', 'NRML'])
  })

  it.each(CASH_EQUITY)('%s keeps CNC and must never be given NRML', (exchange) => {
    expect(productOptionsFor(exchange)).toEqual(['MIS', 'CNC'])
  })

  it('CRYPTO is a derivative segment: NRML, never CNC', () => {
    expect(productOptionsFor('CRYPTO')).toEqual(['MIS', 'NRML'])
    expect(usesLots('CRYPTO')).toBe(true)
  })

  it('defaults an unknown segment to cash equity', () => {
    expect(productOptionsFor('NSE_INDEX')).toEqual(['MIS', 'CNC'])
  })

  it('offers MIS everywhere, so intraday is never lost', () => {
    for (const exchange of [...LOTSIZE_ONE_SEGMENTS, ...REAL_LOTSIZE_SEGMENTS, ...CASH_EQUITY]) {
      expect(productOptionsFor(exchange)).toContain('MIS')
    }
  })

  it('never offers CNC and NRML together', () => {
    for (const exchange of [...LOTSIZE_ONE_SEGMENTS, ...REAL_LOTSIZE_SEGMENTS, ...CASH_EQUITY]) {
      const options = productOptionsFor(exchange)
      expect(options.includes('CNC') && options.includes('NRML')).toBe(false)
    }
  })
})

describe('usesLots', () => {
  it.each([
    ...LOTSIZE_ONE_SEGMENTS,
    ...REAL_LOTSIZE_SEGMENTS,
  ])('%s takes quantity in lots', (exchange) => {
    expect(usesLots(exchange)).toBe(true)
  })

  it.each(CASH_EQUITY)('%s takes quantity in shares', (exchange) => {
    expect(usesLots(exchange)).toBe(false)
  })

  /**
   * The reason dropping the `lotsize > 1` guard is safe for order sizing:
   * orderQty() is `lots x lotsize`, and on every affected segment lotsize is 1,
   * so the number sent to the broker is identical either way. Only the label
   * and the product list change.
   */
  it('leaves the order quantity unchanged where lotsize is 1', () => {
    const orderQty = (qty: number, lots: boolean, lotsize: number) => (lots ? qty * lotsize : qty)
    for (const exchange of LOTSIZE_ONE_SEGMENTS) {
      expect(orderQty(7, usesLots(exchange), 1)).toBe(7)
    }
  })

  it('still multiplies by a real lot size', () => {
    expect(usesLots('NFO') ? 7 * 75 : 7).toBe(525)
  })
})

/**
 * Where the forming bar's volume comes from.
 *
 * The terminal holds exactly one subscription per symbol, and for anything
 * tradeable that is Depth. A depth payload carries `ltp` but no last-traded
 * quantity, so the builder's 'ltq-sum' mode has nothing to accumulate and the
 * live bar reads 0 on a symbol that is visibly trading. The dual LTP+Depth
 * subscribe that would supply ltq is not an option: brokers whose adapters
 * track one mode per symbol froze the chart on it (issue #1664).
 *
 * So the history repair supplies that one field, through the builder's own
 * `reconcile`. These cases pin why the builder's copy must be updated rather
 * than `rawBars` alone, and what reconcile keeps from each side.
 */
describe('forming-bar volume', () => {
  const BUCKET = 60
  const bar = (time: number, volume: number) => ({
    time,
    open: 100,
    high: 100,
    low: 100,
    close: 100,
    volume,
  })

  it('stays at zero on a depth-only feed, however many ticks arrive', () => {
    const b = new CandleBuilder({ intervalSec: BUCKET, volumeMode: 'ltq-sum' })
    b.seed(bar(0, 5000))
    // Depth gives a price and no ltq, which is the whole problem.
    b.onTick({ time: BUCKET, price: 101 })
    b.onTick({ time: BUCKET + 30, price: 102 })
    expect(b.current()?.volume).toBe(0)
  })

  it('survives the next tick once re-seeded from history', () => {
    const b = new CandleBuilder({ intervalSec: BUCKET, volumeMode: 'ltq-sum' })
    b.seed(bar(0, 5000))
    b.onTick({ time: BUCKET, price: 101 })
    const cur = b.current()
    expect(cur?.volume).toBe(0)

    // What the reconcile does with the history reading for this bucket.
    b.seed({ ...cur!, volume: 4200 })
    const u = b.onTick({ time: BUCKET + 40, price: 103 })

    // Patching rawBars without re-seeding would lose this: the builder folds
    // the tick into its own copy and writes the stale 0 straight back.
    expect(u?.bar.volume).toBe(4200)
    expect(u?.isNew).toBe(false)
    // The ticks still own the price. History is a poll and lags them.
    expect(u?.bar.close).toBe(103)
  })

  it('reconcile takes the sampled volume and a provisional open, and keeps the live close', () => {
    const b = new CandleBuilder({ intervalSec: BUCKET, volumeMode: 'ltq-sum' })
    b.seed(bar(0, 5000))
    // History stopped at the previous bar, so this tick opens the bucket at
    // whatever price it carries: provisional, and history knows the open.
    const opened = b.onTick({ time: BUCKET + 10, price: 101 })
    expect(opened?.provisional).toBe(true)
    const merged = b.reconcile({
      time: BUCKET,
      open: 100.5,
      high: 101.5,
      low: 100.2,
      close: 100.9,
      volume: 4200,
    })
    expect(merged).toMatchObject({ open: 100.5, high: 101.5, low: 100.2, close: 101, volume: 4200 })
    const u = b.onTick({ time: BUCKET + 40, price: 103 })
    expect(u?.bar).toMatchObject({ open: 100.5, close: 103, volume: 4200 })
    expect(u?.provisional).toBe(false)
  })

  it('starts the next bar clean rather than carrying the correction forward', () => {
    const b = new CandleBuilder({ intervalSec: BUCKET, volumeMode: 'ltq-sum' })
    b.seed(bar(0, 0))
    b.onTick({ time: BUCKET, price: 101 })
    b.seed({ ...b.current()!, volume: 4200 })
    const u = b.onTick({ time: BUCKET * 2, price: 104 })
    expect(u?.isNew).toBe(true)
    expect(u?.bar.volume).toBe(0)
  })
})

describe('resolveTick', () => {
  // Values taken from the live master contract.
  it.each([
    ['NSE_INDEX', 0.0005],
    ['BSE_INDEX', 0.0001],
    ['MCX_INDEX', 0.0005],
    ['GLOBAL_INDEX', 0.0001],
  ])('pins %s to paise, whatever tick the feed supplies', (exchange, fed) => {
    // A sub-paise tick put four decimals on the axis, so NIFTY read 24175.6500.
    expect(resolveTick(exchange, fed)).toBe(0.05)
    expect(priceDp(resolveTick(exchange, fed), 24175)).toBe(2)
  })

  it('leaves a tradeable instrument its real tick', () => {
    expect(resolveTick('NSE', 0.1)).toBe(0.1)
    expect(resolveTick('NFO', 0.05)).toBe(0.05)
  })

  it('keeps four decimals for a currency pair, which genuinely quotes in them', () => {
    // The reason this is exchange-scoped rather than a blanket clamp on fine
    // ticks: USDINR at 0.0025 must keep its precision.
    expect(resolveTick('CDS', 0.0025)).toBe(0.0025)
    expect(priceDp(resolveTick('CDS', 0.0025), 87)).toBe(4)
  })

  it('falls back when the master contract carries nothing usable', () => {
    expect(resolveTick('NSE', 0)).toBe(0.05)
    expect(resolveTick('NSE', undefined)).toBe(0.05)
    expect(resolveTick('NSE', 'nonsense')).toBe(0.05)
  })
})

describe('dedupeIndicators', () => {
  const ema = (period: number) => ({ indicatorId: 'ema', settings: { period } })

  it('collapses an exact repeat, which can only be an accident', () => {
    // Two overlapping symbol loads re-applied the tracked list against one
    // chart, and the doubled list was persisted and doubled again on every
    // rebuild: thirty identical legend rows covering the chart.
    const doubled = [ema(20), ema(20), ema(20)]
    expect(dedupeIndicators(doubled)).toEqual([ema(20)])
  })

  it('keeps two instances that differ in their settings', () => {
    // A 20 and a 50 EMA is a normal thing to want, and they are told apart on
    // the chart, so neither is an accident.
    const pair = [ema(20), ema(50)]
    expect(dedupeIndicators(pair)).toEqual(pair)
  })

  it('keeps different indicators sharing settings', () => {
    const mixed = [
      { indicatorId: 'ema', settings: { period: 20 } },
      { indicatorId: 'sma', settings: { period: 20 } },
    ]
    expect(dedupeIndicators(mixed)).toEqual(mixed)
  })

  it('preserves the order the first of each appeared in', () => {
    const list = [ema(50), ema(20), ema(50), ema(20)]
    expect(dedupeIndicators(list)).toEqual([ema(50), ema(20)])
  })

  it('leaves an empty list alone', () => {
    expect(dedupeIndicators([])).toEqual([])
  })

  it('preserves the optional visibility carried by a saved instance', () => {
    const hidden = { ...ema(20), visible: false }
    expect(dedupeIndicators([hidden])).toEqual([hidden])
  })
})

describe('sameIndicatorRecords', () => {
  it('ignores object notifications that did not change indicator persistence', () => {
    const saved = [{ indicatorId: 'ema', settings: { period: 20 }, visible: true }]
    expect(sameIndicatorRecords(saved, [{ ...saved[0], settings: { period: 20 } }])).toBe(true)
  })

  it('detects visibility and settings changes', () => {
    const saved = [{ indicatorId: 'ema', settings: { period: 20 }, visible: true }]
    expect(sameIndicatorRecords(saved, [{ ...saved[0], visible: false }])).toBe(false)
    expect(sameIndicatorRecords(saved, [{ ...saved[0], settings: { period: 50 } }])).toBe(false)
  })
})

describe('sameIndicatorInstances', () => {
  it('detects a rebuilt instance even when its descriptor and settings are unchanged', () => {
    expect(
      sameIndicatorInstances([{ id: 'ema-1', name: 'EMA' }], [{ id: 'ema-2', name: 'EMA' }])
    ).toBe(false)
  })

  it('ignores unrelated object notifications for the same live instances', () => {
    const current = [{ id: 'ema-2', name: 'EMA' }]
    expect(
      sameIndicatorInstances(
        current,
        current.map((item) => ({ ...item }))
      )
    ).toBe(true)
  })
})

describe('chart object lifecycle', () => {
  const methods = TradingTerminal.prototype as unknown as {
    applyIndicators(this: unknown): Promise<void>
    syncIndicators(this: unknown): void
    destroy(this: unknown): void
  }

  it('restores saved visibility and treats a legacy record as visible', async () => {
    const visibilities: boolean[] = []
    const addIndicator = vi.fn((_id: string, _settings: Record<string, unknown>) => ({
      setVisible: (visible: boolean) => visibilities.push(visible),
    }))
    const syncIndicators = vi.fn()
    const terminal = Object.assign(Object.create(TradingTerminal.prototype), {
      // Read after a restore, for a study whose inputs the chart refused.
      chart: { addIndicator, indicators: () => [] },
      destroyed: false,
      activeIndicators: [
        { indicatorId: 'ema', settings: { period: 9 }, visible: false },
        { indicatorId: 'sma', settings: { period: 20 } },
      ],
      restoringIndicatorsOn: null,
      applyingIndicators: false,
      loadIndicators: vi.fn().mockResolvedValue(undefined),
      syncIndicators,
    })

    await methods.applyIndicators.call(terminal)

    expect(addIndicator.mock.calls.map(([id]) => id)).toEqual(['ema', 'sma'])
    expect(visibilities).toEqual([false, true])
    expect(syncIndicators).toHaveBeenCalledOnce()
    expect(terminal.restoringIndicatorsOn).toBeNull()
  })

  it('restores every modern instance in its recorded pane', async () => {
    const restored: { id: string; paneIndex?: number }[] = []
    const terminal = Object.assign(Object.create(TradingTerminal.prototype), {
      chart: {
        restoreState: (input: { indicators: IndicatorState[] }) => {
          for (const record of input.indicators)
            restored.push({ id: record.indicatorId, paneIndex: record.paneIndex })
          return { applied: true, indicators: input.indicators.length }
        },
        indicators: () => [],
      },
      destroyed: false,
      activeIndicators: [
        { indicatorId: 'rsi', settings: { period: 14 }, paneIndex: 2 },
        { indicatorId: 'rsi', settings: { period: 14 }, paneIndex: 2 },
      ],
      restoringIndicatorsOn: null,
      applyingIndicators: false,
      loadIndicators: async () => {},
      syncIndicators: () => {},
    })
    await methods.applyIndicators.call(terminal)
    expect(restored).toEqual([
      { id: 'rsi', paneIndex: 2 },
      { id: 'rsi', paneIndex: 2 },
    ])
  })

  it('keeps the tracked studies when the chart refuses to rebuild them', async () => {
    // openalgo-charts 2.7.3 answers a study that throws while it is rebuilt
    // with a refusal and the chart's own state put back, where 2.7.2 threw.
    // Syncing from that bare chart would overwrite the saved studies.
    const studies = [{ indicatorId: 'rsi', settings: { period: 14 }, paneIndex: 1 }]
    const syncIndicators = vi.fn()
    const toast = vi.fn()
    const terminal = Object.assign(Object.create(TradingTerminal.prototype), {
      chart: {
        restoreState: () => ({ applied: false, series: [], indicators: 0, reason: 'study failed' }),
        indicators: () => [],
      },
      destroyed: false,
      activeIndicators: studies,
      restoringIndicatorsOn: null,
      applyingIndicators: false,
      loadIndicators: async () => {},
      cleanError: (error: Error) => error.message,
      toast,
      syncIndicators,
    })

    await methods.applyIndicators.call(terminal)

    expect(toast).toHaveBeenCalledWith('Indicators could not be restored: study failed', 'err')
    expect(syncIndicators).not.toHaveBeenCalled()
    expect(terminal.activeIndicators).toBe(studies)
    expect(terminal.restoringIndicatorsOn).toBeNull()
    expect(terminal.applyingIndicators).toBe(false)
  })

  it('disposes inventory observation before drawing and chart teardown', () => {
    const order: string[] = []
    const terminal = Object.assign(Object.create(TradingTerminal.prototype), {
      destroyed: false,
      onVisibilityChange: () => {},
      offData: null,
      data: null,
      objects: { destroy: () => order.push('objects') },
      detachAlerts: () => order.push('alerts'),
      cb: { onObjectsChange: () => {} },
      offProfileObject: null,
      detachDrawing: () => order.push('drawing'),
      bookTimer: null,
      stopLtpFallback: () => {},
      offLtp: null,
      offDepth: null,
      offWsState: null,
      offWsControl: null,
      offOrderUpdate: null,
      offReplayPointer: null,
      offLegendActions: null,
      ws: null,
      stopReplay: () => {},
      profileLayer: null,
      chart: { destroy: () => order.push('chart') },
      screenshotExcluded: [],
    })

    methods.destroy.call(terminal)

    expect(order).toEqual(['alerts', 'objects', 'drawing', 'chart'])
    expect(terminal.objects).toBeNull()
    expect(terminal.chart).toBeNull()
  })

  it('clears a rejected lazy-load guard so a later sync persists live state', async () => {
    const persisted = vi.fn()
    const indicator = {
      id: 'ema-next',
      indicatorId: 'ema',
      paneIndex: 0,
      name: 'EMA',
      settings: () => ({ period: 9 }),
      visible: () => false,
      barSource: () => 'chart',
    }
    const chart = { indicators: () => [indicator] }
    const terminal = Object.assign(Object.create(TradingTerminal.prototype), {
      chart,
      destroyed: false,
      activeIndicators: [],
      announcedIndicators: [{ id: indicator.id, name: indicator.name }],
      restoringIndicatorsOn: null,
      applyingIndicators: false,
      loadIndicators: vi.fn().mockRejectedValue(new Error('chunk failed')),
      cleanError: () => 'chunk failed',
      toast: vi.fn(),
      lsSet: persisted,
    })

    await methods.applyIndicators.call(terminal)

    expect(terminal.restoringIndicatorsOn).toBeNull()
    expect(terminal.toast).toHaveBeenCalledWith(
      'Indicators could not be restored: chunk failed',
      'err'
    )

    methods.syncIndicators.call(terminal)

    expect(persisted).toHaveBeenCalledWith(
      'indicators',
      JSON.stringify({
        version: 2,
        indicators: [
          {
            instanceId: 'ema-next',
            indicatorId: 'ema',
            settings: { period: 9 },
            visible: false,
            paneIndex: 0,
          },
        ],
      })
    )
    expect(terminal.activeIndicators).toEqual([
      {
        instanceId: 'ema-next',
        indicatorId: 'ema',
        settings: { period: 9 },
        visible: false,
        paneIndex: 0,
      },
    ])
  })
})

describe('terminal indicator templates', () => {
  const methods = TradingTerminal.prototype as unknown as {
    captureIndicatorTemplate(this: unknown): IndicatorState[]
    applyIndicatorTemplate(
      this: unknown,
      input: IndicatorState[],
      mode: 'replace' | 'append'
    ): Promise<void>
  }
  const study = (period: number): IndicatorState => ({
    indicatorId: 'ema',
    settings: { period, 'plot.ema.color': '#fa0' },
    paneIndex: 0,
    visible: false,
  })
  function driver() {
    let state = [study(9)]
    let writes = 0
    let failNext = false
    const chart = {
      getState: () => ({ version: 1, indicators: state }),
      panes: () => [{}],
      restoreState: (input: { indicators: IndicatorState[] }) => {
        if (!terminal.applyingIndicators) throw new Error('Intermediate state was not guarded')
        expect(Object.keys(input).sort()).toEqual(['alerts', 'drawings', 'indicators', 'version'])
        state = input.indicators
        writes++
        if (failNext) {
          failNext = false
          throw new Error('restore failed')
        }
        return { applied: true, series: [], indicators: state.length }
      },
    }
    const terminal = Object.assign(Object.create(TradingTerminal.prototype), {
      chart,
      destroyed: false,
      applyingIndicators: false,
      loadIndicators: async () => {
        await import('openalgo-charts/indicators')
      },
      syncIndicators: () => {},
    })
    return {
      terminal,
      state: () => state,
      writes: () => writes,
      fail: () => {
        failNext = true
      },
    }
  }

  it('captures styles and visibility without sharing mutable chart state', () => {
    const { terminal, state } = driver()
    const captured = methods.captureIndicatorTemplate.call(terminal)
    captured[0].settings.period = 100
    expect(state()).toEqual([study(9)])
    expect(captured[0].visible).toBe(false)
  })

  it('replaces only studies under the synchronization guard and allows empty templates', async () => {
    const { terminal, state } = driver()
    await methods.applyIndicatorTemplate.call(terminal, [study(21), study(21)], 'replace')
    expect(state()).toEqual([study(21), study(21)])
    expect(terminal.applyingIndicators).toBe(false)
    await methods.applyIndicatorTemplate.call(terminal, [], 'replace')
    expect(state()).toEqual([])
  })

  it('does not remove current studies when a custom descriptor is unavailable', async () => {
    const { terminal, state, writes } = driver()
    await expect(
      methods.applyIndicatorTemplate.call(
        terminal,
        [{ ...study(21), indicatorId: 'missing-custom' }],
        'replace'
      )
    ).rejects.toThrow(/missing-custom/)
    expect(writes()).toBe(0)
    expect(state()).toEqual([study(9)])
  })

  it('abandons a template when its chart was replaced during module loading', async () => {
    const { terminal, writes } = driver()
    let finish!: () => void
    terminal.loadIndicators = () =>
      new Promise<void>((resolve) => {
        finish = resolve
      })
    const applying = methods.applyIndicatorTemplate.call(terminal, [study(21)], 'replace')
    terminal.chart = null
    finish()
    await expect(applying).rejects.toThrow(/changed|available/i)
    expect(writes()).toBe(0)
  })

  it('restores the previous studies and releases the guard after a failed restore', async () => {
    const { terminal, state, fail } = driver()
    fail()
    await expect(
      methods.applyIndicatorTemplate.call(terminal, [study(21)], 'replace')
    ).rejects.toThrow('restore failed')
    expect(state()).toEqual([study(9)])
    expect(terminal.applyingIndicators).toBe(false)
  })
})

/**
 * One-Click off: a click opens a ticket instead of placing. The ticket has to
 * carry exactly what the armed path would have sent, or a trader who reads
 * the chart, disarms, and confirms is confirming a different order from the
 * one the chart was about to fire. These pin the two against each other
 * through the one sizing function and the one price mapping they share.
 */
describe('orderUnits', () => {
  it('multiplies lots out on a derivative segment', () => {
    expect(orderUnits(2, true, 75)).toBe(150)
  })

  it('passes shares through on cash equity', () => {
    expect(orderUnits(7, false, 1)).toBe(7)
  })

  it('floors to whole lots and never below one', () => {
    expect(orderUnits(2.9, true, 50)).toBe(100)
    expect(orderUnits(0, true, 50)).toBe(50)
    expect(orderUnits(Number.NaN, false, 1)).toBe(1)
  })
})

describe('buildOrderTicket', () => {
  const fno: SymbolView = {
    symbol: 'NIFTY28MAR2420800CE',
    exchange: 'NFO',
    name: 'NIFTY',
    lots: true,
    lotsize: 75,
    tick: 0.05,
    freezeQty: 1800,
    quoteOnly: false,
    productOptions: ['MIS', 'NRML'],
    product: 'NRML',
  }
  const cash: SymbolView = {
    ...fno,
    symbol: 'SBIN',
    exchange: 'NSE',
    lots: false,
    lotsize: 1,
    productOptions: ['MIS', 'CNC'],
    product: 'CNC',
  }

  it('sizes the ticket the way the armed path sizes the order', () => {
    const t = buildOrderTicket({
      sym: fno,
      qty: 2,
      product: 'NRML',
      side: 'BUY',
      type: 'MARKET',
      price: 0,
    })
    expect(t.quantity).toBe(orderUnits(2, fno.lots, fno.lotsize))
    expect(t.quantity).toBe(150)
    expect(t.lotSize).toBe(75)
    expect(t.tickSize).toBe(0.05)
  })

  it('carries the pane product and the terminal strategy tag through', () => {
    const t = buildOrderTicket({
      sym: cash,
      qty: 10,
      product: 'MIS',
      side: 'SELL',
      type: 'MARKET',
      price: 0,
    })
    expect(t).toMatchObject({
      symbol: 'SBIN',
      exchange: 'NSE',
      action: 'SELL',
      quantity: 10,
      lotSize: 1,
      product: 'MIS',
      strategy: 'chart-trading',
    })
  })

  it('sends no price on a market order, the way placeFromMenu does', () => {
    const t = buildOrderTicket({
      sym: fno,
      qty: 1,
      product: 'MIS',
      side: 'BUY',
      type: 'MARKET',
      price: 123.45,
    })
    expect(t.priceType).toBe('MARKET')
    expect(t.price).toBeUndefined()
    expect(t.triggerPrice).toBeUndefined()
  })

  it('puts the clicked price on a limit and nothing on its trigger', () => {
    const t = buildOrderTicket({
      sym: fno,
      qty: 1,
      product: 'MIS',
      side: 'BUY',
      type: 'LIMIT',
      price: 123.45,
    })
    expect(t.priceType).toBe('LIMIT')
    expect(t.price).toBe(123.45)
    expect(t.triggerPrice).toBeUndefined()
  })

  it('puts the clicked price on both fields of a stop, as the armed path does', () => {
    // placeFromMenu sends price and triggerPrice both equal to the row's price
    // for SL; the ticket must show the trader the same two numbers.
    const t = buildOrderTicket({
      sym: fno,
      qty: 1,
      product: 'MIS',
      side: 'SELL',
      type: 'SL',
      price: 120,
    })
    expect(t.priceType).toBe('SL')
    expect(t.price).toBe(120)
    expect(t.triggerPrice).toBe(120)
  })

  it('gives a stop-market only its trigger', () => {
    const t = buildOrderTicket({
      sym: fno,
      qty: 1,
      product: 'MIS',
      side: 'SELL',
      type: 'SL-M',
      price: 120,
    })
    expect(t.price).toBeUndefined()
    expect(t.triggerPrice).toBe(120)
  })
})

/**
 * Where the fork sits. Read from the source, the way replayTradingLock.test.ts
 * does, because driving a terminal needs a DOM and a broker: every guard the
 * armed path applies has to run before the ticket opens, and the cooldown has
 * to sit on the armed placement alone.
 */
describe('placeFromMenu forks after its guards', () => {
  const SRC = readFileSync(join(process.cwd(), 'src/lib/trading/terminal.ts'), 'utf8')
  const at = SRC.indexOf('private async placeFromMenu(')
  const body = at === -1 ? '' : SRC.slice(at, SRC.indexOf('async exitPosition()', at))
  const ticketAt = body.indexOf('onOrderTicket(')
  const placeAt = body.indexOf('trade.place(')

  it('opens the ticket after replay, quote-only and stop-side checks without blocking on freezeQty', () => {
    expect(at).toBeGreaterThan(-1)
    expect(ticketAt).toBeGreaterThan(-1)
    for (const guard of ['refuseWhileReplaying()', 'quoteOnly', 'stop must be']) {
      const guardAt = body.indexOf(guard)
      expect(guardAt, guard).toBeGreaterThan(-1)
      expect(guardAt, guard).toBeLessThan(ticketAt)
    }
    expect(body).not.toContain('exceeds the freeze limit')
  })

  it('never reaches the broker on the disarmed path', () => {
    expect(placeAt).toBeGreaterThan(ticketAt)
    expect(body.slice(ticketAt, placeAt)).toContain('return')
    const forkAt = body.indexOf('this.armed')
    expect(forkAt).toBeGreaterThan(-1)
    expect(forkAt).toBeLessThan(ticketAt)
  })

  it('applies the scalping cooldown to the armed placement', () => {
    expect(ORDER_COOLDOWN_MS).toBe(120)
    const coolAt = body.indexOf('ORDER_COOLDOWN_MS')
    expect(coolAt).toBeGreaterThan(ticketAt)
    expect(coolAt).toBeLessThan(placeAt)
  })
})

/**
 * The confirmed ticket goes back out through the terminal's feed, which
 * asserts the page's mode against the server before it posts, exactly as
 * the armed path does. A ticket that posted straight to the API would be
 * the one order route on the page deciding on the server's global switch.
 */
describe('placeTicket keeps the mode assertion', () => {
  const SRC = readFileSync(join(process.cwd(), 'src/lib/trading/terminal.ts'), 'utf8')
  const at = SRC.indexOf('async placeTicket(')
  const body = at === -1 ? '' : SRC.slice(at, SRC.indexOf('async exitPosition()', at))

  it('places through the trade feed with the page mode and preserves sliced replies', () => {
    expect(at).toBeGreaterThan(-1)
    expect(body).toContain('this.trade.place(')
    expect(body).toContain('mode: this.tradeMode()')
    expect(body).toContain('this.tradingLocked()')
    expect(body).toContain('lastPlaceReply')
    expect(SRC).toContain('fetchImpl: placeFetch')
    expect(SRC).toContain('freezeQty: Number(info.freeze_qty) || 0')
  })

  it('is the route the pane hands its ticket', () => {
    const pane = readFileSync(join(process.cwd(), 'src/components/trading/ChartPane.tsx'), 'utf8')
    const dialogAt = pane.indexOf('<PlaceOrderDialog')
    expect(dialogAt).toBeGreaterThan(-1)
    const dialog = pane.slice(dialogAt, pane.indexOf('/>', dialogAt))
    expect(dialog).toContain('place={')
    expect(dialog).toContain('.placeTicket(')
    expect(dialog).toContain('container={menuHost}')
    expect(pane).not.toContain('tradingApi.placeOrder')
  })
})

/**
 * The chart's own navigation defaults are the chart's.
 *
 * `buildChart` used to pass `navigation: { mousePan: 'horizontal' }`, so
 * dragging the plot moved through time and never through price. The engine's
 * default is `both`, and the option is a trader's own: the engine offers it in
 * chart settings as "Mouse drag" under Navigation in the Axes tab, and
 * `restoreChartSettings` reapplies whatever they chose after every rebuild.
 *
 * Pinning it at build time did two things, and the second is the worse one. It
 * turned vertical panning off for everybody who had never opened the dialog,
 * and it made "Reset to defaults" return to horizontal rather than to the
 * engine's default, because `chartDefaults` is read off the chart just after it
 * is built.
 *
 * It survived three chart upgrades because nothing reads as wrong about a line
 * that appears to state a default. This is what says it is not one.
 */
describe('the chart is built without overriding its navigation defaults', () => {
  const source = readFileSync(join(process.cwd(), 'src/lib/trading/terminal.ts'), 'utf8')

  it('pins no mouse-drag axis at build time', () => {
    const pinned = source
      .split('\n')
      .filter((line) => !line.trimStart().startsWith('//') && !line.trimStart().startsWith('*'))
      .filter((line) => /mousePan\s*:/.test(line))
    expect(pinned, `mousePan is set in terminal.ts:\n${pinned.join('\n')}`).toEqual([])
  })

  it('and passes no navigation options at all', () => {
    // Narrower than the rule and deliberately so: the two fields on
    // ChartNavigationOptions are both the trader's, and a host that wanted one
    // of them would be making the same mistake about the other.
    const pinned = source
      .split('\n')
      .filter((line) => !line.trimStart().startsWith('//') && !line.trimStart().startsWith('*'))
      .filter((line) => /^\s*navigation\s*:/.test(line))
    expect(pinned, `navigation is passed in terminal.ts:\n${pinned.join('\n')}`).toEqual([])
  })
})

/**
 * A hidden tab keeps fetching when an alert is waiting on the answer.
 *
 * Hiding the tab used to stop the poll and the bar-close repair unconditionally.
 * The stream keeps running either way, so an alert still evaluated on whatever
 * ticks arrived, but the two refreshes that correct a bar were gone, and the
 * default alert policy is precisely the one that waits for a bar to close. An
 * alert set and then left in a background tab is the ordinary way to use an
 * alert, and it was the case that worked least well.
 *
 * Asserted against the source rather than a live terminal: building one needs a
 * broker session, a socket and a canvas. What can be pinned here is that the
 * decision is made from the armed alerts and not from the tab alone, and that
 * the saving is still taken when there is nothing armed.
 */
describe('a chart with an armed alert stays awake when the tab is hidden', () => {
  const source = readFileSync(join(process.cwd(), 'src/lib/trading/terminal.ts'), 'utf8')

  it('does not decide visibility from the tab alone', () => {
    // The shape this replaces, which ignored every alert on the chart.
    expect(source).not.toContain("this.data?.setVisible(document.visibilityState !== 'hidden')")
  })

  it('keeps the feed live while an alert is armed', () => {
    expect(source).toContain('this.data?.setVisible(visible || this.alertsArmed())')
  })

  it('reads armed from the controller rather than counting alerts', () => {
    // A disabled, expired or already-triggered alert is not waiting for
    // anything, and keeping a feed awake for one is a cost with no answer.
    expect(source).toMatch(/alertsArmed\(\)[\s\S]{0,400}state === 'armed'/)
  })

  it('re-decides when the set of alerts changes', () => {
    // Arming the first alert on a tab that is already hidden has to wake the
    // feed, and removing the last one has to let it sleep. Neither is a
    // visibility change, so nothing else would ask.
    expect(source).toMatch(/const save = \(\) => \{[\s\S]{0,400}this\.onVisibilityChange\(\)/)
  })

  it('still lets comparisons follow the tab', () => {
    // They are drawn, not watched. Nothing fires from a comparison, so keeping
    // one awake buys nothing.
    expect(source).toContain('this.comparisons?.setVisibleHost(visible)')
  })
})

describe('chart slicing ticket and exit replies', () => {
  it('threads freezeQty from the loaded symbol into buildOrderTicket', () => {
    const sym: SymbolView = {
      symbol: 'NIFTY29DEC2625000CE',
      exchange: 'NFO',
      name: 'NIFTY',
      lots: true,
      lotsize: 65,
      tick: 0.05,
      freezeQty: 1800,
      quoteOnly: false,
      productOptions: ['NRML', 'MIS'],
      product: 'NRML',
    }
    expect(
      buildOrderTicket({
        sym,
        qty: 30,
        product: 'NRML',
        side: 'BUY',
        type: 'MARKET',
        price: 0,
      })
    ).toMatchObject({ quantity: 1950, lotSize: 65, freezeQty: 1800 })
  })

  it('preserves partial reply in placeTicket even when trade.place throws because no orderid came back', async () => {
    const host = Object.create(TradingTerminal.prototype) as Record<string, unknown>
    const pollBook = vi.fn()
    host.tradingLocked = () => false
    host.tradeMode = () => 'live'
    host.pollBook = pollBook
    host.trade = {
      place: vi.fn(async () => {
        host.lastPlaceReply = {
          status: 'partial',
          orderids: [],
          uncertain_quantity: 1755,
          unsent_quantity: 195,
        }
        throw new Error('openalgo-charts: placeorder returned no orderid')
      }),
    }

    const res = await (host as unknown as TradingTerminal).placeTicket({
      symbol: 'NIFTY29DEC2625000CE',
      exchange: 'NFO',
      action: 'BUY',
      quantity: 1950,
      pricetype: 'MARKET',
      product: 'NRML',
    })

    expect(res).toEqual({
      orderId: '',
      reply: {
        status: 'partial',
        orderids: [],
        uncertain_quantity: 1755,
        unsent_quantity: 195,
      },
    })
    expect(pollBook).toHaveBeenCalledTimes(1)
  })

  it('warns in plain English on partial exitPosition and reports multi-slice exits', async () => {
    const host = Object.create(TradingTerminal.prototype) as Record<string, unknown>
    const toasts: Array<[string, string]> = []
    host.refuseWhileReplaying = () => false
    host.tradeMode = () => 'live'
    host.pollBook = vi.fn()
    host.toast = (msg: string, kind = '') => toasts.push([msg, kind])
    host.sym = { symbol: 'NIFTY29DEC2625000CE', exchange: 'NFO' }
    host.position = { net: 1950, avg: 100, product: 'NRML' }
    host.product = 'NRML'
    host.trade = {
      place: vi
        .fn()
        .mockImplementationOnce(async () => {
          host.lastPlaceReply = {
            status: 'partial',
            orderid: 'E1',
            orderids: ['E1'],
            unsent_quantity: 195,
          }
          return { orderId: 'E1' }
        })
        .mockImplementationOnce(async () => {
          host.lastPlaceReply = {
            status: 'success',
            orderid: 'E2',
            orderids: ['E2', 'E3'],
          }
          return { orderId: 'E2' }
        }),
    }

    await (host as unknown as TradingTerminal).exitPosition()
    await (host as unknown as TradingTerminal).exitPosition()

    expect(toasts[0]?.[1]).toBe('warn')
    expect(toasts[0]?.[0]).toContain('1 slice placed (1755 qty)')
    expect(toasts[0]?.[0]).toContain('195 qty was not sent')
    expect(toasts[0]?.[0]).not.toMatch(/207|HTTP/i)
    expect(toasts[1]).toEqual(['position closed (2 slices)', 'ok'])
  })
})
