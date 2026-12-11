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

  it('names the routine whose code it replaces, as it is stored', () => {
    renderPending([
      requirement({
        args: {
          code: 'print(2)\n',
          routine: 7,
          name: 'Close report',
          task: 'Report the close',
          kind: 'code',
          when: 'Weekdays at 15:35 IST',
          event: '',
          time_limit: 300,
        },
      }),
    ])

    expect(screen.getByText('Replace the code of routine #7: Close report')).toBeInTheDocument()
    expect(screen.getByText('Weekdays at 15:35 IST')).toBeInTheDocument()
    expect(screen.getByText('300 seconds')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Approve' })).toBeEnabled()
  })

  it('says what saving the code does to Places orders, as the server worked it out', () => {
    const keeps =
      'This is the code it runs now, so Places orders stays on: it places orders without asking you.'
    renderPending([
      requirement({
        args: {
          code: 'print(2)\n',
          routine: 7,
          name: 'Close report',
          task: 'Report the close',
          kind: 'code',
          when: 'Weekdays at 15:35 IST',
          event: '',
          time_limit: 300,
          orders: keeps,
        },
      }),
    ])

    expect(screen.getByText(keeps)).toBeInTheDocument()
    expect(screen.queryByText(/It places no orders/)).toBeNull()
  })

  it('cannot be approved for a routine that is not yours', () => {
    renderPending([
      requirement({
        args: { code: 'print(2)\n', routine: 7, time_limit: 0 },
        missing: ['routine'],
      }),
    ])

    expect(screen.getByText(/No routine #7 of yours/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Approve' })).toBeDisabled()
  })

  it('wraps long lines so nothing hides past the edge', () => {
    renderPending([requirement()])

    const code = screen.getByText(/# setup line 0/).closest('pre') as HTMLElement
    expect(code.className).toContain('whitespace-pre-wrap')
    expect(code.className).toContain('wrap-anywhere')
    expect(code.className).not.toMatch(/(^|\s)whitespace-pre(\s|$)/)
  })
})

describe('the confirm card for resuming a routine', () => {
  it('says it places orders without asking once it runs again', async () => {
    const user = userEvent.setup()
    const onConfirm = renderPending([
      {
        id: 'req-2',
        tool_call_id: 'call-2',
        tool_name: 'routine_resume',
        args: {
          routine: 7,
          name: 'Morning buy',
          kind: 'code',
          when: 'Weekdays at 09:20 IST',
          orders: 'Its code places orders without asking you: Places orders is on.',
        },
        kind: 'confirmation',
        missing: [],
      },
    ])

    const card = screen.getByText('Resume routine #7: Morning buy').closest('li') as HTMLElement
    expect(within(card).getByText('Code')).toBeInTheDocument()
    expect(within(card).getByText('Weekdays at 09:20 IST')).toBeInTheDocument()
    expect(within(card).getByText(/places orders without asking you/)).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Approve' }))
    expect(onConfirm).toHaveBeenLastCalledWith({ 'req-2': true })
  })

  it('shows how many AI runs a day a routine that trades on its own may start', () => {
    renderPending([
      {
        id: 'req-3',
        tool_call_id: 'call-3',
        tool_name: 'routine_resume',
        args: {
          routine: 8,
          name: 'Open',
          kind: 'ai',
          when: 'Weekdays at 09:20 IST',
          orders: 'It trades on its own: its orders go out without asking you.',
          ai_runs_per_day: 30,
        },
        kind: 'confirmation',
        missing: [],
      },
    ])

    const card = screen.getByText('Resume routine #8: Open').closest('li') as HTMLElement
    expect(within(card).getByText('AI runs')).toBeInTheDocument()
    expect(within(card).getByText('At most 30 a day')).toBeInTheDocument()
  })

  it("shows an AI routine's task, which its runs are told", () => {
    renderPending([
      {
        id: 'req-4',
        tool_call_id: 'call-4',
        tool_name: 'routine_resume',
        args: {
          routine: 8,
          name: 'Open',
          kind: 'ai',
          when: 'Weekdays at 09:20 IST',
          task: 'Buy SBIN at the open',
          orders: 'It trades on its own: its orders go out without asking you.',
          ai_runs_per_day: 30,
        },
        kind: 'confirmation',
        missing: [],
      },
    ])

    const card = screen.getByText('Resume routine #8: Open').closest('li') as HTMLElement
    expect(within(card).getByText('Task')).toBeInTheDocument()
    expect(within(card).getByText('Buy SBIN at the open')).toBeInTheDocument()
  })

  it('cannot be approved for a routine that is not yours', () => {
    renderPending([
      {
        id: 'req-2',
        tool_call_id: 'call-2',
        tool_name: 'routine_resume',
        args: { routine: 7, name: '', kind: '', when: '', orders: '' },
        kind: 'confirmation',
        missing: ['routine'],
      },
    ])

    expect(screen.getByText(/No routine #7 of yours, so it cannot be resumed/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Approve' })).toBeDisabled()
  })
})

describe('the confirm card for deleting a routine', () => {
  it('shows the routine as stored, whose bot it is, and that its history goes', async () => {
    const user = userEvent.setup()
    const onConfirm = renderPending([
      {
        id: 'req-4',
        tool_call_id: 'call-4',
        tool_name: 'routine_delete',
        args: {
          routine: 9,
          name: 'NHPC quote',
          bot: 'mossbot',
          kind: 'ai',
          when: 'Weekdays at 09:20 IST',
          task: 'Quote NHPC',
        },
        kind: 'confirmation',
        missing: [],
      },
    ])

    const card = screen.getByText('Delete routine #9: NHPC quote').closest('li') as HTMLElement
    expect(within(card).getByText('mossbot')).toBeInTheDocument()
    expect(within(card).getByText('Weekdays at 09:20 IST')).toBeInTheDocument()
    expect(within(card).getByText('Quote NHPC')).toBeInTheDocument()
    expect(within(card).getByText(/its run history goes with it/)).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Approve' }))
    expect(onConfirm).toHaveBeenLastCalledWith({ 'req-4': true })
  })

  it('cannot be approved for a routine that is not yours', () => {
    renderPending([
      {
        id: 'req-5',
        tool_call_id: 'call-5',
        tool_name: 'routine_delete',
        args: { routine: 9, name: '', bot: '', kind: '', when: '', task: '' },
        kind: 'confirmation',
        missing: ['routine'],
      },
    ])

    expect(screen.getByText(/No routine #9 of yours, so it cannot be deleted/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Approve' })).toBeDisabled()
  })
})
