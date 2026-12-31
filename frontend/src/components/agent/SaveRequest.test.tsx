import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import type { ConfirmRequirement } from '@/api/agent'
import { createAgentMessage } from '@/lib/agent/useAgentStream'
import { Message } from './Message'

const SOURCE = `${Array.from({ length: 300 }, (_, line) => `value_${line} = ${line}  # line ${line} of the strategy`).join('\n')}\n`
const HIDDEN =
  'The source holds an invisible character that reorders how text reads (U+202E on line 2), shown here as its code point. The save refuses it.'

function save(overrides: Partial<ConfirmRequirement> = {}): ConfirmRequirement {
  return {
    id: 'req-1',
    tool_call_id: 'call-1',
    tool_name: 'save_python_strategy',
    args: { filename: 'ema_cross', description: 'EMA 20/50 cross', source: SOURCE, hidden: [] },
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

describe('the confirm card for a save', () => {
  it('holds the whole source, folded until the trader opens it', async () => {
    const user = userEvent.setup()
    expect(SOURCE.length).toBeGreaterThan(10_000)
    const onConfirm = renderPending([save()])

    const card = screen.getByText('Save the Python strategy ema_cross').closest('li') as HTMLElement
    const code = card.querySelector('pre') as HTMLElement
    expect(code.textContent).toBe(SOURCE)
    expect(within(card).getByText('EMA 20/50 cross')).toBeInTheDocument()
    expect(within(card).getByText('The whole source, 300 lines:')).toBeInTheDocument()
    expect(within(card).getByText(/Nothing starts it/)).toBeInTheDocument()

    const more = within(card).getByRole('button', { name: 'Show all 300 lines' })
    expect(more).toHaveAttribute('aria-expanded', 'false')
    expect(code.className).toContain('overflow-hidden')
    await user.click(more)
    expect(within(card).getByRole('button', { name: 'Show fewer lines' })).toHaveAttribute(
      'aria-expanded',
      'true'
    )
    expect(code.className).toContain('overflow-auto')

    await user.click(screen.getByRole('button', { name: 'Approve' }))
    expect(onConfirm).toHaveBeenLastCalledWith({ 'req-1': true })
  })

  it('names what it cannot show and cannot be approved', () => {
    renderPending([
      save({
        args: {
          filename: 'ema_cross',
          source: 'a = 1\nb = 2 <U+202E># hidden\n',
          hidden: [HIDDEN],
        },
        missing: ['source'],
      }),
    ])

    expect(screen.getByText(HIDDEN)).toBeInTheDocument()
    expect(screen.getByText(/<U\+202E>/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Approve' })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Reject' })).toBeEnabled()
  })

  it('shows a short source whole with nothing to unfold', () => {
    renderPending([save({ args: { filename: 'x', source: 'print(1)\n', hidden: [] } })])

    expect(screen.getByText('The whole source, 1 line:')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /Show all/ })).toBeNull()
  })

  it('says a study replaces the script of that name', () => {
    renderPending([
      save({
        tool_name: 'save_openscript',
        args: { filename: 'ema.oscript', replace: true, source: 'plot(close)\n', hidden: [] },
      }),
    ])

    expect(screen.getByText('Replace the OpenScript study ema.oscript')).toBeInTheDocument()
    expect(screen.getByText(/whose source is kept as a \.bak file/)).toBeInTheDocument()
  })

  it('shows a flow as it is stored, inactive', () => {
    renderPending([
      save({
        tool_name: 'save_flow',
        args: { name: 'Funds (imported)', workflow: '{\n  "nodes": []\n}', hidden: [] },
      }),
    ])

    const card = screen.getByText('Save the flow: Funds (imported)').closest('li') as HTMLElement
    expect(within(card).getByText('The whole workflow, 3 lines:')).toBeInTheDocument()
    expect(within(card).getByText(/Imported inactive/)).toBeInTheDocument()
  })
})
