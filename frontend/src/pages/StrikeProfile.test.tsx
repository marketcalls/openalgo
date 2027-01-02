import { fireEvent, render, screen } from '@testing-library/react'
import type * as Plotly from 'plotly.js'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import StrikeProfile from './StrikeProfile'

const harness = vi.hoisted(() => ({
  api: { getUnderlyings: vi.fn(), getExpiries: vi.fn(), getProfileData: vi.fn() },
  exchanges: {
    toolsFnoExchanges: [
      { value: 'NFO', label: 'NFO' },
      { value: 'MCX', label: 'MCX' },
    ],
    defaultToolsFnoExchange: 'NFO',
    defaultUnderlyings: { NFO: ['NIFTY'], MCX: ['CRUDEOIL'] },
  },
  plot: vi.fn((_props: { data: Plotly.Data[]; layout: Partial<Plotly.Layout> }) => null),
}))

vi.mock('@/api/strike-profile', () => ({ strikeProfileApi: harness.api }))
vi.mock('@/hooks/useSupportedExchanges', () => ({ useSupportedExchanges: () => harness.exchanges }))
vi.mock('@/lib/Plot2D', () => ({ default: harness.plot }))
vi.mock('@/utils/toast', () => ({ showToast: { error: vi.fn(), success: vi.fn() } }))

describe('Strike Profile exposure units', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    harness.api.getExpiries.mockResolvedValue({ status: 'success', expiries: ['16-DEC-2026'] })
  })

  it.each([
    {
      exchange: 'NFO',
      symbol: 'NIFTY',
      gex: 1.25,
      dex: -2,
      gexLabel: '+1.25 Cr',
      dexLabel: '-2.00 Cr',
      gexUnit: 'Cr',
      dexUnit: 'Cr',
      gexCoord: 1.25,
      dexCoord: -2,
    },
    {
      exchange: 'MCX',
      symbol: 'CRUDEOIL',
      gex: -0.00452,
      dex: 0.9,
      gexLabel: '-45.2 K',
      dexLabel: '+90.0 L',
      gexUnit: 'K',
      dexUnit: 'L',
      gexCoord: -45.2,
      dexCoord: 90,
    },
    {
      exchange: 'MCX',
      symbol: 'NATGASMINI',
      gex: 0.003,
      dex: -0.1,
      gexLabel: '+30.0 K',
      dexLabel: '-10.0 L',
      gexUnit: 'K',
      dexUnit: 'L',
      gexCoord: 30,
      dexCoord: -10,
    },
  ])('formats $symbol badges and shares one scale across chart strikes', async (fixture) => {
    const { exchange, symbol, gex, dex, gexLabel, dexLabel, gexUnit, dexUnit, gexCoord, dexCoord } =
      fixture
    harness.exchanges.defaultToolsFnoExchange = exchange
    harness.exchanges.defaultUnderlyings = { NFO: [symbol], MCX: [symbol] }
    harness.api.getUnderlyings.mockResolvedValue({ status: 'success', underlyings: [symbol] })
    harness.api.getProfileData.mockResolvedValue({
      status: 'success',
      exchange,
      underlying: symbol,
      spot_price: 100,
      strikes: [99, 100, 101],
      expiries: [
        {
          available: true,
          expiry: '16DEC26',
          expiry_ts: null,
          dte: 11,
          cells: [
            [gex / 20, dex / 20],
            [gex, dex],
            [-gex / 20, -dex / 20],
          ].map(([cellGex, cellDex]) => ({
            gex: cellGex,
            dex: cellDex,
            ce_gex: cellGex,
            pe_gex: 0,
            ce_dex: cellDex,
            pe_dex: 0,
            ce_oi: 1,
            pe_oi: 0,
            unpriced: false,
          })),
        },
      ],
    })

    render(<StrikeProfile />)

    expect(await screen.findByText(gexLabel)).toBeVisible()
    expect(screen.getByText(dexLabel)).toBeVisible()
    expect(harness.api.getProfileData).toHaveBeenLastCalledWith({
      exchange,
      underlying: symbol,
      expiry_dates: ['16DEC26'],
      range_pct: 5,
    })
    const [gexChart, dexChart] = screen.getAllByRole('button', { name: 'Chart' })

    for (const [button, label, unit, coordinate] of [
      [gexChart, gexLabel, gexUnit, gexCoord],
      [dexChart, dexLabel, dexUnit, dexCoord],
    ] as const) {
      fireEvent.click(button)
      const chart = harness.plot.mock.lastCall?.[0]
      expect(chart?.data[0]).toMatchObject({
        x: [
          expect.closeTo(-coordinate / 20, 4),
          expect.closeTo(coordinate, 4),
          expect.closeTo(coordinate / 20, 4),
        ],
        y: [101, 100, 99],
        customdata: [
          [expect.any(String), expect.any(String)],
          [label, expect.stringContaining(label)],
          [expect.any(String), expect.any(String)],
        ],
        hovertemplate: expect.stringContaining('%{customdata[0]}'),
      })
      expect(chart?.layout.xaxis?.ticksuffix).toBe(` ${unit}`)
    }
  })
})
