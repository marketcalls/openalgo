import { render, screen, waitFor } from '@testing-library/react'
import type * as PlotlyTypes from 'plotly.js'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

/**
 * What a trader reads on the options tools.
 *
 * Every figure is grouped the Indian way (25,752.80, 1,23,456), a price has two
 * decimals, a strike is written as it is listed, a percentage column keeps one
 * count of decimals, and a time is on the Indian clock with its date. Each page
 * is rendered with a served reply and its text read back; the chart it hands
 * Plotly is read for the formats Plotly will apply.
 */

interface PlotProps {
  data: PlotlyTypes.Data[]
  layout: Partial<PlotlyTypes.Layout>
  config?: Partial<PlotlyTypes.Config>
}

const mocks = vi.hoisted(() => {
  const listing = () => ({ getUnderlyings: vi.fn(), getExpiries: vi.fn() })
  return {
    plots: [] as PlotProps[],
    gex: { ...listing(), getGEXData: vi.fn() },
    gamma: { ...listing(), getGammaDensity: vi.fn() },
    ivSmile: { ...listing(), getIVSmileData: vi.fn() },
    oiTracker: { ...listing(), getOIData: vi.fn(), getMaxPain: vi.fn() },
    strikeProfile: { ...listing(), getProfileData: vi.fn() },
  }
})

vi.mock('@/api/gex', () => ({ gexApi: mocks.gex }))
vi.mock('@/api/gamma-density', () => ({ gammaDensityApi: mocks.gamma }))
vi.mock('@/api/iv-smile', () => ({ ivSmileApi: mocks.ivSmile }))
vi.mock('@/api/oi-tracker', () => ({ oiTrackerApi: mocks.oiTracker }))
vi.mock('@/api/strike-profile', () => ({ strikeProfileApi: mocks.strikeProfile }))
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
  const exchanges = [{ value: 'NFO', label: 'NFO' }]
  const value = {
    toolsFnoExchanges: exchanges,
    defaultToolsFnoExchange: 'NFO',
    fnoExchanges: exchanges,
    defaultFnoExchange: 'NFO',
    defaultUnderlyings: { NFO: ['NIFTY'] },
    isCrypto: false,
  }
  return { useSupportedExchanges: () => value }
})

// 10:15 IST on 7 Dec 2026.
const NOW = Date.UTC(2026, 11, 7, 4, 45)

const OI_CHAIN = [
  { strike: 25700, ce_oi: 1_200_000, pe_oi: 2_400_000 },
  { strike: 25750, ce_oi: 3_000_000, pe_oi: 1_500_000 },
  { strike: 25800, ce_oi: 4_500_000, pe_oi: 750_000 },
]

const OI_REPLY = {
  status: 'success',
  underlying: 'NIFTY',
  spot_price: 25752.8,
  futures_price: 25894.3,
  lot_size: 1250,
  pcr_oi: 0.53,
  pcr_volume: 1.1,
  total_ce_oi: 8_700_000,
  total_pe_oi: 4_650_000,
  atm_strike: 25750,
  chain: OI_CHAIN,
}

const gexRow = (strike: number, ceGex: number, peGex: number) => ({
  strike,
  ce_oi: 1_000_000,
  pe_oi: 900_000,
  ce_gamma: 0.0012,
  pe_gamma: 0.0011,
  ce_gex: ceGex,
  pe_gex: peGex,
  net_gex: ceGex + peGex,
})

const GEX_REPLY = {
  status: 'success',
  spot_price: 23962.8,
  futures_price: 24008.3,
  lot_size: 75,
  atm_strike: 24000,
  pcr_oi: 0.8,
  total_ce_gex: 1_234_567.891,
  total_pe_gex: -1_345_678.9,
  total_net_gex: -111_111.009,
  chain: [gexRow(23950, 600_000.5, -700_000.25), gexRow(24000, 634_567.391, -645_678.65)],
}

const MAX_PAIN_REPLY = {
  status: 'success',
  spot_price: 25752.8,
  futures_price: 25894.3,
  atm_strike: 25750,
  max_pain_strike: 25500,
  lot_size: 75,
  pcr_oi: 0.9,
  pcr_volume: 1.2,
  pain_data: [
    { strike: 25500, ce_pain: 1, pe_pain: 1, total_pain: 2, total_pain_cr: 15234.5 },
    { strike: 25750, ce_pain: 1, pe_pain: 1, total_pain: 2, total_pain_cr: 5000 },
  ],
}

const IV_SMILE_REPLY = {
  status: 'success',
  spot_price: 25752.8,
  atm_strike: 25750,
  atm_iv: 31.7,
  skew: 1.5,
  chain: [
    { strike: 25700, ce_iv: 31.7, pe_iv: 36.28 },
    { strike: 25750, ce_iv: 30.15, pe_iv: 33 },
  ],
}

const band = {
  sigma_move: 150,
  one_sigma_low: 25600,
  one_sigma_high: 25900,
  two_sigma_low: 25450,
  two_sigma_high: 26050,
}

const GAMMA_REPLY = {
  status: 'success',
  spot_price: 25752.8,
  atm_strike: 25750,
  atm_iv: 12.5,
  dte_days: 3,
  ...band,
  intraday_band: band,
  expiry_band: band,
  chain: OI_CHAIN.map((row) => ({
    ...row,
    iv: 12.5,
    density_intraday: 1,
    density_expiry: 2,
  })),
}

const profileCell = {
  ce_oi: 1_234_567,
  pe_oi: 765_432,
  ce_gex: 10,
  pe_gex: -4,
  ce_dex: 3,
  pe_dex: -1,
  gex: 6,
  dex: 2,
  unpriced: false,
}

const STRIKE_PROFILE_REPLY = {
  status: 'success',
  underlying: 'NIFTY',
  exchange: 'NFO',
  spot_price: 25752.8,
  as_of: NOW / 1000,
  range_pct: 5,
  strikes: [25700, 25750, 25800],
  flip: 25712.4,
  call_wall: 25800,
  put_wall: 25700,
  expiries: [
    {
      expiry: '28AUG26',
      expiry_ts: null,
      dte: 3,
      available: true,
      net_gex: 18,
      net_dex: 6,
      cells: [profileCell, profileCell, profileCell],
    },
  ],
}

const titleOf = (plot: PlotProps): string => {
  const title = plot.layout.title
  return typeof title === 'string' ? title : (title?.text ?? '')
}

const plotTitled = (fragment: string): PlotProps => {
  const found = mocks.plots.filter((p) => titleOf(p).includes(fragment))
  return found[found.length - 1]
}

const lastPlot = (): PlotProps => mocks.plots[mocks.plots.length - 1]

/** The hover template of every trace, so one trace left ungrouped is caught. */
const hoverTemplates = (plot: PlotProps): (string | string[] | undefined)[] =>
  plot.data.map((trace) => ('hovertemplate' in trace ? trace.hovertemplate : undefined))

beforeEach(() => {
  mocks.plots.length = 0
  const apis = [mocks.gex, mocks.gamma, mocks.ivSmile, mocks.oiTracker, mocks.strikeProfile]
  for (const api of apis) {
    for (const fn of Object.values(api)) fn.mockReset()
    api.getUnderlyings.mockResolvedValue({ status: 'success', underlyings: ['NIFTY'] })
    api.getExpiries.mockResolvedValue({ status: 'success', expiries: ['28-AUG-2026'] })
  }
  mocks.oiTracker.getOIData.mockResolvedValue(OI_REPLY)
  mocks.oiTracker.getMaxPain.mockResolvedValue(MAX_PAIN_REPLY)
  mocks.gex.getGEXData.mockResolvedValue(GEX_REPLY)
  mocks.ivSmile.getIVSmileData.mockResolvedValue(IV_SMILE_REPLY)
  mocks.gamma.getGammaDensity.mockResolvedValue(GAMMA_REPLY)
  mocks.strikeProfile.getProfileData.mockResolvedValue(STRIKE_PROFILE_REPLY)
  // Only the clock is faked: the pages' own timers and waitFor keep running.
  vi.useFakeTimers({ toFake: ['Date'] })
  vi.setSystemTime(NOW)
})

afterEach(() => {
  vi.useRealTimers()
})

describe('OI Tracker', () => {
  it('writes spot, futures, lot size and ATM grouped, prices to two decimals', async () => {
    const { default: OITracker } = await import('./OITracker')
    render(<OITracker />)
    expect(await screen.findByText('Spot: 25,752.80')).toBeInTheDocument()
    expect(screen.getByText('Futures: 25,894.30')).toBeInTheDocument()
    expect(screen.getByText('Lot Size: 1,250')).toBeInTheDocument()
    expect(screen.getByText('ATM: 25,750')).toBeInTheDocument()
    expect(screen.getByText('Total CE OI: 87.0L')).toBeInTheDocument()
  })

  it('has Plotly group the OI axis and the strike labels the Indian way', async () => {
    const { default: OITracker } = await import('./OITracker')
    render(<OITracker />)
    await screen.findByText('Spot: 25,752.80')
    const plot = lastPlot()
    expect(plot.config?.locale).toBe('en-IN')
    expect(plot.layout.yaxis?.tickformat).toBe(',')
    expect(plot.layout.xaxis?.ticktext).toContain('25,750')
  })
})

describe('GEX Dashboard', () => {
  it('writes the cards grouped and the Net GEX total in lakh', async () => {
    const { default: GEXDashboard } = await import('./GEXDashboard')
    render(<GEXDashboard />)
    expect(await screen.findByText('Spot: 23,962.80')).toBeInTheDocument()
    expect(screen.getByText('Futures: 24,008.30')).toBeInTheDocument()
    expect(screen.getByText('ATM: 24,000')).toBeInTheDocument()
    expect(screen.getByText('Net GEX: -1.1L')).toBeInTheDocument()
  })

  it('writes the GEX table to two decimals with Indian grouping', async () => {
    const { default: GEXDashboard } = await import('./GEXDashboard')
    render(<GEXDashboard />)
    expect(await screen.findByText('12,34,567.89')).toBeInTheDocument()
    expect(screen.getByText('-13,45,678.90')).toBeInTheDocument()
  })

  it('has Plotly group both value axes', async () => {
    const { default: GEXDashboard } = await import('./GEXDashboard')
    render(<GEXDashboard />)
    await screen.findByText('Spot: 23,962.80')
    for (const title of ['OI Walls', 'Net GEX Walls']) {
      const plot = plotTitled(title)
      expect(plot.config?.locale).toBe('en-IN')
      expect(plot.layout.yaxis?.tickformat).toBe(',')
    }
  })

  it('labels the Net GEX axis with the formula the figures follow', async () => {
    const { default: GEXDashboard } = await import('./GEXDashboard')
    render(<GEXDashboard />)
    await screen.findByText('Spot: 23,962.80')
    const axis = plotTitled('Net GEX Walls').layout.yaxis?.title
    expect(typeof axis === 'string' ? axis : axis?.text).toBe(
      'Net GEX (gamma x open interest in units)'
    )
  })
})

describe('Max Pain', () => {
  it('writes the max pain strike grouped and puts one grouped format on the pain axis', async () => {
    const { default: MaxPain } = await import('./MaxPain')
    render(<MaxPain />)
    expect(await screen.findByText('Max Pain: 25,500')).toBeInTheDocument()
    expect(screen.getByText('Spot: 25,752.80')).toBeInTheDocument()
    const plot = lastPlot()
    expect(plot.config?.locale).toBe('en-IN')
    expect(plot.layout.yaxis?.tickformat).toBe(',')
    expect(hoverTemplates(plot)).toEqual([
      'Strike %{text}<br>MaxPain: %{y:,.2f} Crs.<extra></extra>',
    ])
  })
})

describe('IV Smile', () => {
  it('writes every implied volatility to two decimals', async () => {
    const { default: IVSmile } = await import('./IVSmile')
    render(<IVSmile />)
    expect(await screen.findByText('ATM IV: 31.70%')).toBeInTheDocument()
    expect(screen.getByText('Skew (25d): +1.50%')).toBeInTheDocument()
    expect(screen.getByText('36.28%')).toBeInTheDocument()
    expect(screen.getByText('33.00%')).toBeInTheDocument()
  })

  it('has Plotly group the strike axis and the strike in the hover', async () => {
    const { default: IVSmile } = await import('./IVSmile')
    render(<IVSmile />)
    await screen.findByText('ATM IV: 31.70%')
    const plot = lastPlot()
    expect(plot.config?.locale).toBe('en-IN')
    expect(plot.layout.xaxis?.tickformat).toBe(',')
    const hovers = hoverTemplates(plot)
    expect(hovers).toHaveLength(2)
    for (const hover of hovers) expect(hover).toMatch(/^Strike: %\{x:,\}<br>/)
  })
})

describe('OI Range', () => {
  it('writes the badges grouped and the update time with its date in IST', async () => {
    const { default: OIRange } = await import('./OIRange')
    render(<OIRange />)
    expect(await screen.findByText('Spot: 25,752.80')).toBeInTheDocument()
    expect(screen.getByText('ATM: 25,750')).toBeInTheDocument()
    expect(screen.getByText('Last updated: 07 Dec 2026, 10:15 IST')).toBeInTheDocument()
    await waitFor(() => expect(titleOf(lastPlot())).toContain('(25,700 - 25,800)'))
  })
})

describe('Gamma Density', () => {
  it('writes spot to two decimals and the update time with its date in IST', async () => {
    const { default: GammaDensity } = await import('./GammaDensity')
    render(<GammaDensity />)
    expect(await screen.findByText('25,752.80')).toBeInTheDocument()
    expect(screen.getByText('Last updated: 07 Dec 2026, 10:15 IST.')).toBeInTheDocument()
    expect(lastPlot().layout.xaxis?.tickformat).toBe(',')
  })
})

describe('Strike Profile', () => {
  it('writes spot to two decimals and the time of the reading with its date', async () => {
    const { default: StrikeProfile } = await import('./StrikeProfile')
    render(<StrikeProfile />)
    expect(await screen.findByText('As of 07 Dec 2026, 10:15 IST')).toBeInTheDocument()
    expect(screen.getByText('25,752.80')).toBeInTheDocument()
  })
})

describe('A put-call ratio with no call open interest', () => {
  it('reads as a dash on the OI Tracker, beside a volume ratio that has a value', async () => {
    mocks.oiTracker.getOIData.mockResolvedValue({ ...OI_REPLY, pcr_oi: null })
    const { default: OITracker } = await import('./OITracker')
    render(<OITracker />)
    expect(await screen.findByText('PCR (OI): -')).toBeInTheDocument()
    expect(screen.getByText('PCR (Vol): 1.10')).toBeInTheDocument()
  })

  it('reads as a dash on Max Pain, for open interest and for volume', async () => {
    mocks.oiTracker.getMaxPain.mockResolvedValue({
      ...MAX_PAIN_REPLY,
      pcr_oi: null,
      pcr_volume: null,
    })
    const { default: MaxPain } = await import('./MaxPain')
    render(<MaxPain />)
    expect(await screen.findByText('PCR (OI): -')).toBeInTheDocument()
    expect(screen.getByText('PCR (Vol): -')).toBeInTheDocument()
  })

  it('reads as a dash on the GEX Dashboard', async () => {
    mocks.gex.getGEXData.mockResolvedValue({ ...GEX_REPLY, pcr_oi: null })
    const { default: GEXDashboard } = await import('./GEXDashboard')
    render(<GEXDashboard />)
    expect(await screen.findByText('PCR: -')).toBeInTheDocument()
  })

  it('leaves a ratio that has a value as it was', async () => {
    const { default: OITracker } = await import('./OITracker')
    render(<OITracker />)
    expect(await screen.findByText('PCR (OI): 0.53')).toBeInTheDocument()
    expect(screen.getByText('PCR (Vol): 1.10')).toBeInTheDocument()
  })

  it('reads as a dash on OI Range, which works the ratio out over the strikes shown', async () => {
    mocks.oiTracker.getOIData.mockResolvedValue({
      ...OI_REPLY,
      chain: OI_CHAIN.map((row) => ({ ...row, ce_oi: 0 })),
    })
    const { default: OIRange } = await import('./OIRange')
    render(<OIRange />)
    expect(await screen.findByText('PCR (range): -')).toBeInTheDocument()
  })

  it('reads 0.53 on OI Range when the strikes shown carry call OI', async () => {
    const { default: OIRange } = await import('./OIRange')
    render(<OIRange />)
    expect(await screen.findByText('PCR (range): 0.53')).toBeInTheDocument()
  })
})
