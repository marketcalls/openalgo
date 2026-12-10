import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import type { ConfirmRequirement } from '@/api/agent'
import { createAgentMessage } from '@/lib/agent/useAgentStream'
import { Message } from './Message'

const LONG_CODE = `${Array.from({ length: 400 }, (_, line) => `# setup line ${line}`).join('\n')}\nimport os  # the last line\n`

function requirement(overrides: Partial<ConfirmRequirement> = {}): ConfirmRequirement {
  return {
    id: 'req-1',
    tool_call_id: 'call-1',
    tool_name: 'routine_code',
    args: {
      code: LONG_CODE,
      routine: 0,
      name: 'Close report',
      task: 'Report the close',
      kind: 'code',
      when: 'weekdays at 15:35',
      event: '',
      time_limit: 60,
    },
    kind: 'confirmation',
    missing: [],
    ...overrides,
  }
}

function renderPending(requirements: ConfirmRequirement[], onConfirm = vi.fn()) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const message = createAgentMessage('assistant', '', {
    pending: { runId: 'run-1', sessionId: 'session-1', requirements },
  })
  render(
    <QueryClientProvider client={client}>
      <Message message={message} onConfirm={onConfirm} />
    </QueryClientProvider>
  )
  return onConfirm
}

describe('the confirm card for routine code', () => {
  it('shows the whole code, what runs it, and where it runs', async () => {
    const user = userEvent.setup()
    const onConfirm = renderPending([requirement()])

    const card = screen
      .getByText('Save a new code routine: Close report')
      .closest('li') as HTMLElement
    expect(card.querySelector('pre')?.textContent).toBe(LONG_CODE)
    expect(within(card).getByText('The whole code, 401 lines:')).toBeInTheDocument()
    expect(within(card).getByText('Code')).toBeInTheDocument()
    expect(within(card).getByText('weekdays at 15:35')).toBeInTheDocument()
    expect(within(card).getByText('60 seconds')).toBeInTheDocument()
    expect(within(card).getByText(/It places no orders/)).toBeInTheDocument()
    expect(
      within(card).getByText("This code runs on this computer with OpenAlgo's access.")
    ).toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: 'Approve' }))
    expect(onConfirm).toHaveBeenLastCalledWith({ 'req-1': true })
  })

  it('cannot be approved when the code did not arrive whole', () => {
    renderPending([requirement({ missing: ['code'] })])

    expect(screen.getByRole('button', { name: 'Approve' })).toBeDisabled()
    expect(
      screen.getByText('The code did not arrive whole, so it cannot be approved:')
    ).toBeInTheDocument()
  })

  it('names the routine whose code it replaces', () => {
    renderPending([
      requirement({ args: { code: 'print(2)\n', routine: 7, kind: 'code', time_limit: 60 } }),
    ])

    expect(screen.getByText('Replace the code of routine #7')).toBeInTheDocument()
    expect(screen.getByText('As it does now')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Approve' })).toBeEnabled()
  })
})
