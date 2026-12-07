import { describe, expect, it, vi } from 'vitest'
import { SETUP_JOBS } from '@/lib/agent/setup'
import { render, screen, userEvent } from '@/test/test-utils'
import { SetupCard } from './SetupCard'

describe('SetupCard', () => {
  it('offers each job and Something else, under the bot name', () => {
    render(<SetupCard botName="Desk" disabled={false} onPick={vi.fn()} onOther={vi.fn()} />)

    expect(
      screen.getByRole('region', { name: 'What should I help you with first?' })
    ).toBeInTheDocument()
    expect(screen.getByText(/Desk sets itself up for the job you pick/)).toBeInTheDocument()
    for (const job of SETUP_JOBS) {
      expect(screen.getByRole('button', { name: job })).toBeEnabled()
    }
    expect(screen.getByRole('button', { name: 'Something else' })).toBeEnabled()
  })

  it('sends the job picked, and hands Something else to the composer', async () => {
    const onPick = vi.fn()
    const onOther = vi.fn()
    render(<SetupCard botName="Desk" disabled={false} onPick={onPick} onOther={onOther} />)

    await userEvent.click(screen.getByRole('button', { name: SETUP_JOBS[1] }))
    await userEvent.click(screen.getByRole('button', { name: 'Something else' }))

    expect(onPick).toHaveBeenCalledWith(SETUP_JOBS[1])
    expect(onOther).toHaveBeenCalledTimes(1)
  })

  it('takes no pick while a turn runs', () => {
    render(<SetupCard botName="Desk" disabled onPick={vi.fn()} onOther={vi.fn()} />)

    expect(screen.getByRole('button', { name: SETUP_JOBS[0] })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Something else' })).toBeDisabled()
  })
})
