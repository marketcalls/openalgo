import type { Bar, BarsRequest, DataFeed } from 'openalgo-charts'
import { describe, expect, it, vi } from 'vitest'
import { PremiumArchive } from './combinedPremium'
import { ExpressionFeed, isChartExpression, resolveLeg } from './expressionFeed'

const bar = (time: number, close: number): Bar => ({
  time,
  open: close,
  high: close,
  low: close,
  close,
})

function inner(answers: Record<string, Bar[]>) {
  const requests: BarsRequest[] = []
  const feed: DataFeed = {
    getBars: async (req) => {
      requests.push(req)
      return answers[`${req.exchange}:${req.symbol}`] ?? []
    },
    getCachedBars: vi.fn(async () => undefined),
  }
  return { feed, requests }
}

describe('ExpressionFeed', () => {
  it('retains minute excursions in a five-minute candle without adding leg extrema', async () => {
    const start = Date.parse('2026-11-20T03:45:00Z') / 1000
    const getBars = vi.fn(async (req: BarsRequest) => {
      const prices = req.symbol === 'CE'
        ? [220, 280, 190, 225, 227.25]
        : [220, 223.7, 200, 220, 220]
      if (req.interval === '5m')
        return [{ ...bar(start, prices[4]), open: prices[0], high: 350, low: 100, volume: 50 }]
      return prices.map((price, i) => ({ ...bar(start + i * 60, price), volume: 10 }))
    })
    const archive = new PremiumArchive(null, 'wicks')
    const feed = new ExpressionFeed({ getBars }, () => 'NFO', archive)
    const req = { symbol: 'CE+PE', exchange: '', interval: '5m', from: start, to: start + 300 }
    expect(await feed.getBars(req)).toEqual([
      { time: start, open: 440, high: 503.7, low: 390, close: 447.25, volume: 100 },
    ])
    expect(getBars.mock.calls.filter(([r]) => r.interval === '1m')).toHaveLength(2)
    archive.record('CE+PE|5m', { ...bar(start, 445), high: 450, low: 435 })
    expect((await feed.getBars(req))[0]).toMatchObject({ high: 503.7, low: 390 })
    archive.record('CE+PE|1m', { ...bar(start + 120, 400), high: 510, low: 380 })
    expect((await feed.getBars(req))[0]).toMatchObject({ high: 510, low: 380 })
    archive.flush()
  })

  it('keeps recorded premium extrema through refreshes and carries minute wicks to coarser bars', async () => {
    const { feed } = inner({
      'NFO:CE': [{ ...bar(60, 110), open: 100, high: 150, low: 70, volume: 20 }],
      'NFO:PE': [{ ...bar(60, 90), open: 100, high: 140, low: 60, volume: 30 }],
    })
    const archive = new PremiumArchive(null, 'test')
    const expr = new ExpressionFeed(feed, () => 'NFO', archive)
    const request = { symbol: 'CE+PE', exchange: '', interval: '1m' }
    expect((await expr.getBars(request))[0]).toMatchObject({ high: 200, low: 200, volume: 50 })
    archive.record('CE+PE|1m', { ...bar(60, 203), open: 201, high: 215, low: 190 })
    expect((await expr.getBars(request))[0]).toMatchObject({
      open: 201,
      high: 215,
      low: 190,
      close: 203,
      volume: 50,
    })
    expect((await expr.getBars({ ...request, interval: '5m' }))[0]).toMatchObject({
      high: 215,
      low: 190,
    })
    archive.flush()
  })
  it('retains combined leg activity for straddles, spreads and repeated symbols', async () => {
    const { feed } = inner({
      'NFO:CE': [{ ...bar(60, 100), volume: 20 }],
      'NFO:PE': [{ ...bar(60, 200), volume: 30 }],
    })
    const expression = new ExpressionFeed(feed, () => 'NFO')
    for (const symbol of ['CE+PE', 'CE-PE', '2*CE+PE', 'CE+CE+PE']) {
      // No exchange: a computed chart is several instruments and has none.
      const bars = await expression.getBars({ symbol, exchange: '', interval: '1m' })
      expect(bars[0].volume).toBe(50)
    }
  })

  it('fetches every leg through the inner feed with the pane exchange and folds them', async () => {
    const { feed, requests } = inner({
      'NFO:CE': [bar(60, 100), bar(120, 101)],
      'NFO:PE': [bar(60, 200), bar(120, 202)],
    })
    const expression = new ExpressionFeed(feed, () => 'NFO')
    const bars = await expression.getBars({
      symbol: 'CE+PE',
      exchange: '',
      interval: '1m',
      from: 0,
      to: 130,
    })
    expect(bars.map((b) => [b.time, b.close])).toEqual([
      [60, 300],
      [120, 303],
    ])
    expect(requests.map((r) => `${r.exchange}:${r.symbol}`)).toEqual(['NFO:CE', 'NFO:PE'])
    // The window and interval travel unchanged, so a repair or a page of the
    // combination is a repair or a page of every leg.
    expect(requests[0]).toMatchObject({ interval: '1m', from: 0, to: 130 })
    expect(Object.keys(expression.legBars)).toEqual(['CE', 'PE'])
  })

  it('keeps the exchange a leg names for itself', async () => {
    const { feed, requests } = inner({ 'NSE:RELIANCE': [bar(60, 10)], 'NFO:NIFTY': [bar(60, 20)] })
    await new ExpressionFeed(feed, () => 'NFO').getBars({
      symbol: 'NSE:RELIANCE+NIFTY',
      exchange: '',
      interval: '1m',
    })
    expect(requests.map((r) => `${r.exchange}:${r.symbol}`)).toEqual(['NSE:RELIANCE', 'NFO:NIFTY'])
  })

  it('refuses a combination with a missing leg rather than charting a gap', async () => {
    const { feed } = inner({ 'NFO:CE': [bar(60, 100)] })
    await expect(
      new ExpressionFeed(feed, () => 'NFO').getBars({
        symbol: 'CE+PE',
        exchange: '',
        interval: '1m',
      })
    ).rejects.toThrow('no bars for PE')
  })

  it('passes a hyphenated instrument through instead of folding it', async () => {
    // The reported failure, one layer below where it looked like it was. Every
    // load goes through this feed, and `BAJAJ-AUTO` is a subtraction to the
    // grammar, so the chart asked the history API for `BAJAJ` and `AUTO`:
    // two instruments that do not exist, and a 400 for a symbol the platform
    // resolves perfectly well.
    const { feed, requests } = inner({ 'NSE:BAJAJ-AUTO': [bar(60, 11577)] })
    const expression = new ExpressionFeed(feed, () => 'NSE')

    const bars = await expression.getBars({
      symbol: 'BAJAJ-AUTO',
      exchange: 'NSE',
      interval: '1h',
    })

    expect(bars).toHaveLength(1)
    expect(requests).toHaveLength(1)
    expect(requests[0]).toMatchObject({ symbol: 'BAJAJ-AUTO', exchange: 'NSE' })
  })

  it('keeps a hyphenated instrument out of the fold on the cache peek too', async () => {
    const { feed } = inner({ 'NSE:BAJAJ-AUTO': [bar(60, 11577)] })
    const expression = new ExpressionFeed(feed, () => 'NSE')

    await expression.getCachedBars({ symbol: 'BAJAJ-AUTO', exchange: 'NSE', interval: '1h' })

    expect(feed.getCachedBars).toHaveBeenCalledTimes(1)
  })

  it('still folds a computed chart, which carries no exchange of its own', async () => {
    // The capability this feed exists for, and the one the fix must not cost.
    const { feed } = inner({
      'NFO:CE': [{ ...bar(60, 100), volume: 20 }],
      'NFO:PE': [{ ...bar(60, 200), volume: 30 }],
    })
    const expression = new ExpressionFeed(feed, () => 'NFO')

    const bars = await expression.getBars({ symbol: 'CE-PE', exchange: '', interval: '1m' })

    expect(bars[0].close).toBe(-100)
  })

  it('passes a plain symbol straight through, cache peek included', async () => {
    const { feed, requests } = inner({ 'NFO:NIFTY29SEP26FUT': [bar(60, 23000)] })
    const expression = new ExpressionFeed(feed, () => 'NSE')
    const bars = await expression.getBars({
      symbol: 'NIFTY29SEP26FUT',
      exchange: 'NFO',
      interval: '1m',
    })
    expect(bars).toHaveLength(1)
    expect(requests).toHaveLength(1)
    await expression.getCachedBars({ symbol: 'NIFTY29SEP26FUT', exchange: 'NFO', interval: '1m' })
    expect(feed.getCachedBars).toHaveBeenCalledTimes(1)
    // A combination is always folded fresh.
    await expression.getCachedBars({ symbol: 'CE+PE', exchange: '', interval: '1m' })
    expect(feed.getCachedBars).toHaveBeenCalledTimes(1)
  })
})

describe('helpers', () => {
  it('resolveLeg honours a named exchange and falls back to the default', () => {
    expect(resolveLeg('NSE:RELIANCE', 'NFO')).toEqual({ exchange: 'NSE', symbol: 'RELIANCE' })
    expect(resolveLeg('NIFTY', 'NFO')).toEqual({ exchange: 'NFO', symbol: 'NIFTY' })
  })

  it('isChartExpression tells arithmetic from a symbol and a half-typed one from both', () => {
    expect(isChartExpression('CE+PE')).toBe(true)
    expect(isChartExpression('NIFTY29SEP26FUT')).toBe(false)
    expect(isChartExpression('NIFTY/')).toBe(false)
    expect(isChartExpression('')).toBe(false)
  })
})
