import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import type { CheckBack, ReportChannel } from '@/api/agent'
import { useCheckBacks } from '@/lib/agent/checkBacks'
import { createAgentMessage } from '@/lib/agent/useAgentStream'
import { CheckBacks } from './CheckBacks'
import { Message } from './Message'

const server = vi.hoisted(() => ({
  rows: [] as CheckBack[],
  sent: [] as ReportChannel[][],
  answered: [] as (() => void)[],
}))

vi.mock('@/api/agent', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/api/agent')>()),
  listCheckBacks: async () => server.rows,
  changeCheckBackSendTo: (_chat: number, _id: number, sendTo: ReportChannel[]) => {
    server.sent.push(sendTo)
    return new Promise<void>((resolve) => {
      server.answered.push(() => {
        server.rows = server.rows.map((row) => ({ ...row, send_to: sendTo }))
        resolve()
      })
    })
  },
}))

function Live() {
  const checkBacks = useCheckBacks(7)
  return (
    <CheckBacks
      items={checkBacks.items}
      error={checkBacks.error}
      botName="Desk"
      onCancel={checkBacks.cancel}
      channels={['telegram', 'slack']}
      onSendTo={checkBacks.sendTo}
    />
  )
}

function checkBack(id: number, values: Partial<CheckBack> = {}): CheckBack {
  return {
    id,
    conversation_id: 7,
    bot_id: null,
    note: 'Has NIFTY held 24000?',
    due_at: '2026-12-07T05:00:00+00:00',
    status: 'pending',
    outcome: null,
    created_at: '2026-12-07T04:30:00+00:00',
    send_to: [],
    sent: null,
    ...values,
  }
}

describe('CheckBacks', () => {
  it('says a paused check-back does not start, and where to resume it', () => {
    render(
      <CheckBacks
        items={[checkBack(1, { status: 'paused' })]}
        error={null}
        botName="Desk"
        onCancel={vi.fn()}
      />
    )

    expect(screen.getByRole('region', { name: 'Check-backs' })).toHaveTextContent(
      'Paused, does not start until resumed on the Automations page (due Mon 7 Dec, 10:30 IST): Has NIFTY held 24000?'
    )
  })

  it('changes where a paused one also sends, and it stays paused', async () => {
    const onSendTo = vi.fn()
    const item = checkBack(6, { status: 'paused', send_to: [] })
    render(
      <CheckBacks
        items={[item]}
        error={null}
        botName="Desk"
        onCancel={vi.fn()}
        channels={['telegram']}
        onSendTo={onSendTo}
      />
    )

    await userEvent.click(
      screen.getByRole('button', { name: 'Also send to: Has NIFTY held 24000?' })
    )
    await userEvent.click(await screen.findByRole('menuitemcheckbox', { name: 'Telegram' }))

    expect(onSendTo).toHaveBeenCalledWith(item, 'telegram', true)
  })

  it('says where its answer also goes and changes it from the menu', async () => {
    const onSendTo = vi.fn()
    const item = checkBack(5, { send_to: ['telegram'] })
    render(
      <CheckBacks
        items={[item]}
        error={null}
        botName="Desk"
        onCancel={vi.fn()}
        channels={['telegram', 'slack']}
        onSendTo={onSendTo}
      />
    )

    expect(screen.getByText('Also sent to Telegram.')).toBeInTheDocument()
    await userEvent.click(
      screen.getByRole('button', { name: 'Also send to: Has NIFTY held 24000?' })
    )
    await userEvent.click(await screen.findByRole('menuitemcheckbox', { name: 'Slack' }))

    expect(onSendTo).toHaveBeenCalledWith(item, 'slack', true)
  })

  it('keeps both of two channels ticked before the first change is answered', async () => {
    server.rows = [checkBack(5)]
    server.sent = []
    server.answered = []
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    render(
      <QueryClientProvider client={client}>
        <Live />
      </QueryClientProvider>
    )
    const menu = await screen.findByRole('button', { name: 'Also send to: Has NIFTY held 24000?' })

    await userEvent.click(menu)
    await userEvent.click(await screen.findByRole('menuitemcheckbox', { name: 'Telegram' }))
    await userEvent.click(menu)
    await userEvent.click(await screen.findByRole('menuitemcheckbox', { name: 'Slack' }))
    for (let index = 0; index < 2; index += 1) {
      await waitFor(() => expect(server.answered.length).toBeGreaterThan(index))
      server.answered[index]()
    }

    await waitFor(() => expect(server.sent).toHaveLength(2))
    expect(server.sent.at(-1)).toEqual(['telegram', 'slack'])
    expect(await screen.findByText('Also sent to Telegram and Slack.')).toBeInTheDocument()
  })

  it('says when the bot comes back and what for, and cancels one', async () => {
    const onCancel = vi.fn()
    render(<CheckBacks items={[checkBack(1)]} error={null} botName="Desk" onCancel={onCancel} />)

    expect(screen.getByRole('region', { name: 'Check-backs' })).toHaveTextContent(
      'Desk comes back at Mon 7 Dec, 10:30 IST: Has NIFTY held 24000?'
    )
    await userEvent.click(
      screen.getByRole('button', { name: 'Cancel the check-back: Has NIFTY held 24000?' })
    )

    expect(onCancel).toHaveBeenCalledWith(checkBack(1))
  })

  it('shows why one did not come back, with a way to clear it', async () => {
    const onCancel = vi.fn()
    const missed = checkBack(2, { status: 'failed', outcome: 'Missed: OpenAlgo was not running.' })
    render(<CheckBacks items={[missed]} error={null} botName="Desk" onCancel={onCancel} />)

    expect(screen.getByText('Missed: OpenAlgo was not running.')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Dismiss: Has NIFTY held 24000?' }))

    expect(onCancel).toHaveBeenCalledWith(missed)
  })

  it('says why one could not start yet while it is still tried again', () => {
    render(
      <CheckBacks
        items={[checkBack(4, { outcome: 'No API key' })]}
        error={null}
        botName="Desk"
        onCancel={vi.fn()}
      />
    )

    expect(screen.getByText('Could not start yet, trying again: No API key')).toBeInTheDocument()
    expect(
      screen.getByRole('button', { name: 'Cancel the check-back: Has NIFTY held 24000?' })
    ).toBeInTheDocument()
  })

  it('offers nothing to press on one starting now', () => {
    render(
      <CheckBacks
        items={[checkBack(3, { status: 'starting' })]}
        error={null}
        botName="Desk"
        onCancel={vi.fn()}
      />
    )

    expect(screen.getByText(/Desk comes back now/)).toBeInTheDocument()
    expect(screen.queryByRole('button')).toBeNull()
  })

  it('takes no room when there are none', () => {
    const { container } = render(
      <CheckBacks items={[]} error={null} botName="Desk" onCancel={vi.fn()} />
    )

    expect(container).toBeEmptyDOMElement()
  })
})

describe('an opening the server wrote, in the thread', () => {
  it("shows a check-back's as a quiet line, not words in the trader's name", () => {
    const opening = createAgentMessage(
      'user',
      '[Check back] Check-back set for 10:30 IST on Mon 7 Dec: Has NIFTY held 24000?',
      { origin: 'check_back' }
    )
    render(<Message message={opening} onEdit={vi.fn()} />)

    expect(
      screen.getByText('Check-back set for 10:30 IST on Mon 7 Dec: Has NIFTY held 24000?')
    ).toBeInTheDocument()
    expect(screen.queryByRole('button')).toBeNull()
  })

  it("shows a routine's opening as a quiet line, never as the trader's words", () => {
    const opening = createAgentMessage(
      'user',
      '[Routine] Open check, the run for 09:20 IST on Mon 7 Dec. Task: Check my positions',
      { origin: 'routine' }
    )
    render(<Message message={opening} onEdit={vi.fn()} />)

    expect(
      screen.getByText('Open check, the run for 09:20 IST on Mon 7 Dec. Task: Check my positions')
    ).toBeInTheDocument()
    expect(screen.queryByRole('button')).toBeNull()
  })

  it.each([
    'code_run',
    'routine',
  ] as const)("shows what a code run printed open, as the routine's text and not the bot's (%s)", (origin) => {
    const run = createAgentMessage(
      'user',
      [
        '[Routine] Desk, the run for 15:35 IST on Mon 7 Dec. Its code ran.',
        '',
        '<outside_event source="code" trust="outside" routine="Desk">',
        'NIFTY closed above 24000',
        '</outside_event>',
      ].join('\n'),
      { origin }
    )
    render(<Message message={run} onEdit={vi.fn()} />)

    const printed = screen.getByText('NIFTY closed above 24000')
    expect(printed).toBeVisible()
    expect(printed.closest('details')).toHaveAttribute('open')
    expect(screen.getByText('What its code printed')).toBeInTheDocument()
  })
})
