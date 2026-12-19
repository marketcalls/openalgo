import { useState } from 'react'
import { describe, expect, it } from 'vitest'
import { render, screen, userEvent } from '@/test/test-utils'
import { DEFAULT_CHARGES, type ChargeState } from '@/lib/portfolioRequest'
import { ChargeControls } from './ChargeControls'

function Harness() {
  const [value, setValue] = useState<ChargeState>(DEFAULT_CHARGES)
  const [exchange, setExchange] = useState<'NSE' | 'BSE'>('NSE')
  return (
    <ChargeControls
      value={value}
      onChange={setValue}
      exchange={exchange}
      onExchange={setExchange}
    />
  )
}

describe('ChargeControls', () => {
  it('updates the exchange transaction rate with the venue', async () => {
    const user = userEvent.setup()
    render(<Harness />)

    expect(screen.getByDisplayValue('0.00307')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'BSE' }))

    expect(screen.getByDisplayValue('0.00375')).toBeInTheDocument()
  })

  it('names every charge control for screen readers', async () => {
    const user = userEvent.setup()
    render(<Harness />)

    // Brokerage starts in flat mode, so the flat field is the one on screen.
    expect(screen.getByLabelText('Per order (₹)')).toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: '% of order' }))
    expect(screen.getByLabelText('Rate (%)')).toBeInTheDocument()
    expect(screen.getByLabelText('Cap / order (₹)')).toBeInTheDocument()

    for (const name of [
      'STT (%)',
      'Exchange txn (%)',
      'Stamp duty (%)',
      'GST (%)',
      'SEBI (₹/crore)',
      'Slippage (%)',
    ]) {
      expect(screen.getByLabelText(name)).toBeInTheDocument()
    }
  })
})
