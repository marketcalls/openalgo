import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import type { ContextReading } from '@/lib/agent/context'
import type { ContextControls } from '@/lib/agent/useContextControls'
import { render, screen } from '@/test/test-utils'
import {
  COMPACT_CONTEXT,
  COMPACTING,
  ContextRing,
  NO_READING,
  START_FRESH,
  STARTING_FRESH,
  UNKNOWN_WINDOW,
} from './ContextRing'

function controls(overrides: Partial<ContextControls> = {}): ContextControls {
  return {
    reading: { tokens: 164_000, window: 200_000, percent: 82 },
    open: true,
    setOpen: vi.fn(),
    compacting: false,
    startingFresh: false,
    note: null,
    compact: vi.fn(),
    startFresh: vi.fn(),
    handleCommand: vi.fn(() => null),
    ...overrides,
  }
}

describe('the context ring', () => {
  it('names the share it rings, and says it in tokens of the window', () => {
    render(<ContextRing controls={controls()} />)

    expect(screen.getByTestId('context-ring')).toHaveAccessibleName('Context: 82% used')
    expect(screen.getByTestId('context-meter')).toHaveTextContent('82% used164K of 200K tokens')
  })

  it.each<[string, ContextReading | null, string]>([
    ['no answer measured yet', null, NO_READING],
    ['a window nobody reported', { tokens: 150_000, window: null, percent: null }, UNKNOWN_WINDOW],
  ])('is honest with %s', (_case, reading, said) => {
    render(<ContextRing controls={controls({ reading })} />)

    expect(screen.getByTestId('context-ring')).toHaveAccessibleName('Context')
    expect(screen.getByText(said)).toBeInTheDocument()
    expect(screen.queryByTestId('context-meter')).toBeNull()
  })

  it('compacts and starts fresh from its popover, Start fresh naming its keys', async () => {
    const user = userEvent.setup()
    const ring = controls()
    render(<ContextRing controls={ring} />)

    await user.click(screen.getByRole('button', { name: COMPACT_CONTEXT }))
    await user.click(screen.getByRole('button', { name: /Start fresh/ }))

    expect(ring.compact).toHaveBeenCalledOnce()
    expect(ring.startFresh).toHaveBeenCalledOnce()
    expect(screen.getByRole('button', { name: /Start fresh/ })).toHaveTextContent('Ctrl+Shift+K')
  })

  it.each<[Partial<ContextControls>, string]>([
    [{ compacting: true }, COMPACTING],
    [{ startingFresh: true }, STARTING_FRESH],
  ])('waits while one runs: %j', (state, label) => {
    render(<ContextRing controls={controls(state)} />)

    expect(screen.getByRole('button', { name: new RegExp(label) })).toBeDisabled()
    expect(
      screen.getAllByRole('button').filter((button) => button.textContent?.includes(START_FRESH))
    ).toHaveLength(state.startingFresh ? 0 : 1)
  })

  it('says why the last one did not happen', () => {
    render(
      <ContextRing controls={controls({ note: 'Stop the answer first, then start fresh.' })} />
    )

    expect(screen.getByRole('alert')).toHaveTextContent('Stop the answer first, then start fresh.')
  })
})
