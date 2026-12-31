import { fireEvent, render, screen, within } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { mergeOptionChainMarketData } from '@/hooks/useOptionChainLive'
import { positionLegGreeks } from '@/lib/strategyContracts'
import type { StrategyLeg } from '@/lib/strategyMath'
import { makeFormatCurrency } from '@/lib/utils'
import { aggregatePositionGreeks, GreeksTab, type LegGreeks } from './GreeksTab'

function optionLeg(overrides: Partial<StrategyLeg> = {}): StrategyLeg {
  return {
    id: 'call',
    segment: 'OPTION',
    side: 'BUY',
    lots: 2,
    lotSize: 100,
    expiry: '13AUG26',
    strike: 24_600,
    optionType: 'CE',
    price: 100,
    iv: 20,
    active: true,
    symbol: 'NIFTY13AUG2624600CE',
    ...overrides,
  }
}

function futureLeg(overrides: Partial<StrategyLeg> = {}): StrategyLeg {
  return {
    id: 'future',
    segment: 'FUTURE',
    side: 'BUY',
    lots: 2,
    lotSize: 50,
    expiry: '27AUG26',
    price: 25_000,
    iv: 0,
    active: true,
    symbol: 'NIFTY27AUG26FUT',
    ...overrides,
  }
}

const OPTION_GREEKS: Record<string, LegGreeks> = {
  call: {
    legId: 'call',
    iv: 20,
    delta: 0.5,
    gamma: 0.02,
    theta: -3,
    vega: 5,
  },
}

describe('GreeksTab positional units', () => {
  it('keeps two lots in decimal-mode positional Greeks and applies direction', () => {
    render(
      <GreeksTab
        legs={[optionLeg()]}
        greeksByLeg={OPTION_GREEKS}
        formatCurrency={makeFormatCurrency(null)}
      />
    )

    // Hand-derived: BUY sign (+1) * 2 lots * 100 lot size * 0.5 delta = 100.
    expect(screen.getByTestId('net-delta')).toHaveTextContent('100.00')
    expect(screen.getByTestId('net-delta')).not.toHaveTextContent('₹')

    const optionRow = screen.getByText(/13AUG26 24600CE/).closest('tr')
    expect(optionRow).not.toBeNull()
    expect(within(optionRow as HTMLElement).getAllByRole('cell')[2]).toHaveTextContent('100.00')

    fireEvent.click(screen.getByText('Currency values'))
    expect(screen.getByTestId('net-delta')).toHaveTextContent('100.00')
    expect(screen.getByTestId('net-delta')).not.toHaveTextContent('₹')
    expect(screen.getByTestId('net-theta')).toHaveTextContent('-₹600.00')
    expect(screen.getByTestId('net-vega')).toHaveTextContent('₹1,000.00')
  })

  it('adds signed futures quantity to delta and zero to the other Greeks', () => {
    render(
      <GreeksTab
        legs={[futureLeg(), futureLeg({ id: 'short-future', side: 'SELL', lots: 1, lotSize: 25 })]}
        greeksByLeg={{}}
        formatCurrency={makeFormatCurrency(null)}
      />
    )

    // Hand-derived: +2 * 50 - 1 * 25 = +75 underlying units.
    expect(screen.getByTestId('net-delta')).toHaveTextContent('75.00')
    expect(screen.getByTestId('net-gamma')).toHaveTextContent('0.000000')
    expect(screen.getByTestId('net-theta')).toHaveTextContent('0.00')
    expect(screen.getByTestId('net-vega')).toHaveTextContent('0.00')
  })

  it('labels quantity and currency dimensions without calling delta or gamma rupees', () => {
    render(
      <GreeksTab
        legs={[optionLeg()]}
        greeksByLeg={OPTION_GREEKS}
        formatCurrency={makeFormatCurrency('deltaexchange')}
      />
    )

    expect(screen.getByRole('columnheader', { name: /Delta.*underlying units/i })).toBeVisible()
    expect(screen.getByRole('columnheader', { name: /Gamma.*delta.*price point/i })).toBeVisible()
    expect(
      screen.getByRole('columnheader', { name: /Theta.*position currency.*per day/i })
    ).toBeVisible()
    expect(
      screen.getByRole('columnheader', { name: /Vega.*position currency.*1% IV/i })
    ).toBeVisible()
    expect(screen.getByRole('table')).not.toHaveTextContent('₹')

    fireEvent.click(screen.getByText('Currency values'))
    expect(screen.getByTestId('net-theta')).toHaveTextContent('-$600.00')
    expect(screen.getByTestId('net-vega')).toHaveTextContent('$1,000.00')
    expect(screen.getByTestId('net-delta')).not.toHaveTextContent('$')
    expect(screen.getByTestId('net-gamma')).not.toHaveTextContent('$')
  })
})

describe('a deep in-the-money leg in the last minutes before expiry', () => {
  function contract(symbol: string, ltp: number) {
    return {
      symbol,
      label: symbol,
      ltp,
      bid: 0,
      ask: 0,
      bid_qty: 0,
      ask_qty: 0,
      open: ltp,
      high: ltp,
      low: ltp,
      prev_close: ltp,
      volume: 0,
      oi: 0,
      lotsize: 75,
      tick_size: 0.05,
    }
  }

  it('keeps its full delta in the position total', () => {
    // The ATM pair puts the forward at 24000. The 23000 call at 1002 is 2 points
    // over intrinsic and needs 618 percent five minutes out: its IV is not
    // reported, and its delta is 1, not dropped from the total.
    const now = Math.floor(Date.now() / 1000)
    const polled = {
      status: 'success' as const,
      underlying: 'NIFTY',
      underlying_symbol: 'NIFTY',
      underlying_exchange: 'NSE_INDEX',
      underlying_ltp: 24000,
      underlying_prev_close: 24000,
      expiry_date: '29DEC26',
      expiry_ts: now + 5 * 60,
      server_ts: now,
      atm_strike: 24000,
      chain: [
        {
          strike: 23000,
          ce: contract('NIFTY29DEC2623000CE', 1002),
          pe: contract('NIFTY29DEC2623000PE', 0.05),
        },
        {
          strike: 24000,
          ce: contract('NIFTY29DEC2624000CE', 20),
          pe: contract('NIFTY29DEC2624000PE', 20),
        },
      ],
    }
    const leg = optionLeg({
      id: 'deep-call',
      strike: 23000,
      lots: 2,
      lotSize: 75,
      symbol: 'NIFTY29DEC2623000CE',
    })

    const merged = mergeOptionChainMarketData(polled, 'NFO', new Map(), 0)
    const greeks = positionLegGreeks(leg, merged.chain[0].ce ?? undefined)

    expect(greeks).toMatchObject({ delta: 1, gamma: 0, theta: 0, vega: 0 })
    expect(aggregatePositionGreeks([leg], { [leg.id]: greeks }).delta).toBe(150)
    render(
      <GreeksTab
        legs={[leg]}
        greeksByLeg={{ [leg.id]: greeks }}
        formatCurrency={makeFormatCurrency(null)}
      />
    )
    expect(screen.getByTestId('net-delta')).toHaveTextContent('150.00')
  })
})
