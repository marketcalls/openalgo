import { render, screen } from '@testing-library/react'
import type * as PlotlyTypes from 'plotly.js'
import { beforeEach, describe, expect, it, vi } from 'vitest'

/**
 * An open interest chart in lots shows MCX open interest as the exchange
 * publishes it, in lots, and divides NFO open interest, published in units, by
 * the lot size. A GOLDM lot is 100 g, so dividing its 391 lots by 100 drew 4.
 */

interface PlotProps {
  data: PlotlyTypes.Data[]
  layout: Partial<PlotlyTypes.Layout>
}

const mocks = vi.hoisted(() => ({
  plots: [] as PlotProps[],
  gex: { getUnderlyings: vi.fn(), getExpiries: vi.fn(), getGEXData: vi.fn() },
  oiTracker: {
    getUnderlyings: vi.fn(),
    getExpiries: vi.fn(),
    getOIData: vi.fn(),
    getMaxPain: vi.fn(),
  },
}))

vi.mock('@/api/gex', () => ({ gexApi: mocks.gex }))
vi.mock('@/api/oi-tracker', () => ({ oiTrackerApi: mocks.oiTracker }))
vi.mock('@/lib/Plot2D', () => ({
  default: (props: PlotProps) => {
    mocks.plots.push(props)
    return null
  },
}))
vi.mock('@/utils/toast', () => ({
  showToast: { error: vi.fn(), success: vi.fn(), warning: vi.fn(), info: vi.fn() },
}))
vi.mock('@/hooks/useSupportedExchanges', () => {
  const exchanges = [{ value: 'MCX', label: 'MCX' }]
  const value = {
    toolsFnoExchanges: exchanges,
    defaultToolsFnoExchange: 'MCX',
    fnoExchanges: exchanges,
    defaultFnoExchange: 'MCX',
    defaultUnderlyings: { MCX: ['GOLDM'] },
    isCrypto: false,
  }
  return { useSupportedExchanges: () => value }
})

const GOLDM_CHAIN = [
  { strike: 129000, ce_oi: 301, pe_oi: 350 },
  { strike: 130000, ce_oi: 391, pe_oi: 310 },
  { strike: 131000, ce_oi: 371, pe_oi: 95 },
]

const NIFTY_CHAIN = [
  { strike: 23900, ce_oi: 225_000, pe_oi: 375_000 },
  { strike: 24000, ce_oi: 600_000, pe_oi: 525_000 },
  { strike: 24100, ce_oi: 450_000, pe_oi: 150_000 },
]

const CDS_CHAIN = [
  { strike: 84.5, ce_oi: 301_000, pe_oi: 350_000 },
  { strike: 85, ce_oi: 391_000, pe_oi: 310_000 },
  { strike: 85.5, ce_oi: 371_000, pe_oi: 95_000 },
]

type Unit = 'lots' | 'units' | null

const oiReply = (lotSize: number, oiUnit: Unit, chain: typeof GOLDM_CHAIN) => ({
  status: 'success',
  spot_price: chain[1].strike,
  futures_price: null,
  lot_size: lotSize,
  oi_unit: oiUnit,
  pcr_oi: 1,
  pcr_volume: 1,
  total_ce_oi: chain.reduce((sum, row) => sum + row.ce_oi, 0),
  total_pe_oi: chain.reduce((sum, row) => sum + row.pe_oi, 0),
  atm_strike: chain[1].strike,
  chain,
})

const gexReply = (lotSize: number, oiUnit: Unit, chain: typeof GOLDM_CHAIN) => ({
  ...oiReply(lotSize, oiUnit, chain),
  total_ce_gex: 3,
  total_pe_gex: 3,
  total_net_gex: 0,
  chain: chain.map((row) => ({
    ...row,
    ce_gamma: 0.0001,
    pe_gamma: 0.0001,
    ce_gex: 1,
    pe_gex: 1,
    net_gex: 0,
  })),
})

const traceY = (name: string): unknown => {
  for (const plot of [...mocks.plots].reverse()) {
    const trace = plot.data.find((t) => t.name === name)
    if (trace && 'y' in trace) return trace.y
  }
  return undefined
}

beforeEach(() => {
  mocks.plots.length = 0
  for (const api of [mocks.gex, mocks.oiTracker]) {
    for (const fn of Object.values(api)) fn.mockReset()
    api.getUnderlyings.mockResolvedValue({ status: 'success', underlyings: ['GOLDM'] })
    api.getExpiries.mockResolvedValue({ status: 'success', expiries: ['30-DEC-2026'] })
  }
})

describe('OI Tracker', () => {
  it('draws MCX open interest in the lots the exchange publishes', async () => {
    mocks.oiTracker.getOIData.mockResolvedValue(oiReply(100, 'lots', GOLDM_CHAIN))
    const { default: OITracker } = await import('./OITracker')
    render(<OITracker />)
    await screen.findByText('Lot Size: 100')
    expect(traceY('Call Options OI (lots)')).toEqual([301, 391, 371])
    expect(traceY('Put Options OI (lots)')).toEqual([350, 310, 95])
  })

  it('draws NFO open interest, published in units, divided by the lot size', async () => {
    mocks.oiTracker.getOIData.mockResolvedValue(oiReply(75, 'units', NIFTY_CHAIN))
    const { default: OITracker } = await import('./OITracker')
    render(<OITracker />)
    await screen.findByText('Lot Size: 75')
    expect(traceY('Call Options OI (lots)')).toEqual([3000, 8000, 6000])
  })

  it('divides CDS open interest, whose unit is not known, by the lot size', async () => {
    mocks.oiTracker.getOIData.mockResolvedValue(oiReply(1000, null, CDS_CHAIN))
    const { default: OITracker } = await import('./OITracker')
    render(<OITracker />)
    await screen.findByText('Lot Size: 1,000')
    expect(traceY('Call Options OI (lots)')).toEqual([301, 391, 371])
  })
})

describe('OI Range', () => {
  it('draws MCX open interest in the lots the exchange publishes', async () => {
    mocks.oiTracker.getOIData.mockResolvedValue(oiReply(100, 'lots', GOLDM_CHAIN))
    const { default: OIRange } = await import('./OIRange')
    render(<OIRange />)
    await screen.findByText('Lot Size: 100')
    expect(traceY('Call Options OI (lots)')).toEqual([301, 391, 371])
  })

  it('divides CDS open interest, whose unit is not known, by the lot size', async () => {
    mocks.oiTracker.getOIData.mockResolvedValue(oiReply(1000, null, CDS_CHAIN))
    const { default: OIRange } = await import('./OIRange')
    render(<OIRange />)
    await screen.findByText('Lot Size: 1,000')
    expect(traceY('Call Options OI (lots)')).toEqual([301, 391, 371])
  })
})

describe('GEX Dashboard', () => {
  it('draws the MCX OI walls and lists the top strikes in the lots the exchange publishes', async () => {
    mocks.gex.getGEXData.mockResolvedValue(gexReply(100, 'lots', GOLDM_CHAIN))
    const { default: GEXDashboard } = await import('./GEXDashboard')
    render(<GEXDashboard />)
    await screen.findByText('Lot Size: 100')
    expect(traceY('Call OI (lots)')).toEqual([301, 391, 371])
    expect(traceY('Put OI (lots)')).toEqual([350, 310, 95])
    expect(screen.getByText('391')).toBeInTheDocument()
  })

  it('draws NFO OI walls divided by the lot size', async () => {
    mocks.gex.getGEXData.mockResolvedValue(gexReply(75, 'units', NIFTY_CHAIN))
    const { default: GEXDashboard } = await import('./GEXDashboard')
    render(<GEXDashboard />)
    await screen.findByText('Lot Size: 75')
    expect(traceY('Call OI (lots)')).toEqual([3000, 8000, 6000])
  })

  it('divides CDS OI walls, whose unit is not known, by the lot size', async () => {
    mocks.gex.getGEXData.mockResolvedValue(gexReply(1000, null, CDS_CHAIN))
    const { default: GEXDashboard } = await import('./GEXDashboard')
    render(<GEXDashboard />)
    await screen.findByText('Lot Size: 1,000')
    expect(traceY('Call OI (lots)')).toEqual([301, 391, 371])
    expect(traceY('Put OI (lots)')).toEqual([350, 310, 95])
  })
})
