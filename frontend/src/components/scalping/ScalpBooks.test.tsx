import { act, fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import type { ScalpingPositionRow, StopExitState } from '@/types/scalping'
import { ScalpBooks } from './ScalpBooks'

const row = (state: StopExitState | null): ScalpingPositionRow => ({
  symbol: 'NIFTY16JUN2623600CE',
  exchange: 'NFO',
  product: 'NRML',
  side: 'BUY',
  netQty: 5400,
  ltp: 89,
  sl: 90,
  target: null,
  trailingStep: null,
  stopExit: state && { state, message: '1800 of 5400 went out. Check the order book.' },
  realizedPnl: 0,
  unrealizedPnl: 0,
  totalPnl: 0,
  avgPrice: 100,
  buyQty: 5400,
  buyAvg: 100,
  sellQty: 0,
  sellAvg: 0,
})

const show = (phone: boolean, state: StopExitState | null, onArmAgain = vi.fn(async () => {})) =>
  render(
    <ScalpBooks
      phone={phone}
      positionRows={[row(state)]}
      orders={[]}
      trades={[]}
      totals={null}
      onRisk={() => {}}
      onClose={() => {}}
      isClosing={() => false}
      onArmAgain={onArmAgain}
    />
  )

describe.each([
  ['table', false],
  ['phone list', true],
])('the positions %s', (_name, phone) => {
  it.each([
    ['retrying', 'Trying again'],
    ['needs_you', 'Needs you'],
    ['needs_you_retrying', 'Needs you, trying again'],
  ] as const)('says that a stop exit is %s', (state, label) => {
    show(phone, state)
    expect(screen.getByText(label)).toBeInTheDocument()
    expect(screen.getByText('1800 of 5400 went out. Check the order book.')).toBeInTheDocument()
  })

  it('arms a stop again that needs the trader, once per press', async () => {
    let answer = () => {}
    const armAgain = vi.fn(
      () =>
        new Promise<void>((resolve) => {
          answer = resolve
        })
    )
    show(phone, 'needs_you', armAgain)
    const button = screen.getByRole('button', { name: 'Arm again' })
    fireEvent.click(button)
    fireEvent.click(button)
    expect(armAgain).toHaveBeenCalledExactlyOnceWith(row('needs_you'))
    expect(button).toBeDisabled()
    await act(async () => answer())
    expect(button).toBeEnabled()
  })

  it.each([
    'retrying',
    'needs_you_retrying',
    null,
  ] as const)('offers no Arm again when %s', (state) => {
    show(phone, state)
    expect(screen.queryByRole('button', { name: 'Arm again' })).not.toBeInTheDocument()
  })

  it('says nothing about a stop that has not fired', () => {
    show(phone, null)
    expect(screen.queryByText(/Needs you|Trying again/)).not.toBeInTheDocument()
  })
})
