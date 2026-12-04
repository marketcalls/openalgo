import { afterEach, describe, expect, it, vi } from 'vitest'
import { localPremiumHistory, premiumExpiryEnd, usesLocalPremium } from './localPremium'
import { ExpressionFeed } from './expressionFeed'
import { PremiumArchive } from './combinedPremium'

const symbol = "'NFO:NIFTY23NOV2625800CE'+'NFO:NIFTY23NOV2625800PE'"
afterEach(() => vi.unstubAllGlobals())
describe('local premium archive', () => {
  it('uses IST expiry boundaries and keeps SENSEX on its own feed', () => {
    const end = Date.parse('2026-11-23T18:30:00Z') / 1000
    expect(premiumExpiryEnd(symbol)).toBe(end)
    expect(usesLocalPremium(symbol, end - 1)).toBe(false)
    expect(usesLocalPremium(symbol, end)).toBe(true)
    expect(usesLocalPremium(symbol.replaceAll('NFO:NIFTY', 'BFO:SENSEX'), end)).toBe(false)
  })
  it('uses archive candles directly, without broker history or browser overwrites', async () => {
    const bars = [{ time: 60, open: 440, high: 503.75, low: 390, close: 447.25 }]
    const fetcher = vi.fn(async (_url: string, _options: RequestInit) => ({ ok: true, json: async () => ({ status: 'success', data: { bars } }) }))
    vi.stubGlobal('fetch', fetcher)
    const broker = { getBars: vi.fn(async () => []) }
    const feed = new ExpressionFeed(broker, () => 'NFO', new PremiumArchive(null, 'test'), localPremiumHistory)
    expect(await feed.getBars({ symbol, exchange: '', interval: '5m', from: 0, to: 300 })).toEqual(bars)
    expect(broker.getBars).not.toHaveBeenCalled()
    expect(JSON.parse(fetcher.mock.calls[0][1].body as string)).toMatchObject({ interval: '5m', ce: 'NIFTY23NOV2625800CE' })
  })
})
