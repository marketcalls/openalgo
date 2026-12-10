import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router'
import { describe, expect, it, vi } from 'vitest'
import type { BotListing, InboxLine } from '@/api/agent'
import type { UseInboxResult } from '@/lib/agent/inbox'
import { InboxList } from './Inbox'

const BOTS = {
  bots: [{ id: 3, name: 'Desk' }],
  builtin: { id: null, name: 'OpenAlgo' },
  toolkits: [],
} as unknown as BotListing

function line(id: number, values: Partial<InboxLine> = {}): InboxLine {
  return {
    id,
    bot_id: 3,
    conversation_id: 40 + id,
    kind: 'result',
    origin: 'routine',
    subject: 'Morning scan, the run for 09:20 IST on Mon 7 Dec',
    text: 'Two breakouts: INFY and TCS.',
    created_at: '2026-12-07T03:51:00+00:00',
    read_at: null,
    ...values,
  }
}

function inbox(rows: InboxLine[], unread = rows.filter((row) => !row.read_at).length) {
  return {
    view: { rows, unread, unread_chats: [] },
    error: null,
    markRead: vi.fn(),
    clear: vi.fn(),
  } satisfies UseInboxResult
}

describe('InboxList', () => {
  it('opens a line in its chat and marks it read', async () => {
    const onOpenChat = vi.fn()
    const state = inbox([line(1)])
    render(<InboxList inbox={state} bots={BOTS} onOpenChat={onOpenChat} />)

    await userEvent.click(
      screen.getByRole('button', {
        name: 'Unread: Desk, Morning scan, the run for 09:20 IST on Mon 7 Dec',
      })
    )

    expect(state.markRead).toHaveBeenCalledWith({ id: 1 })
    expect(onOpenChat).toHaveBeenCalledWith(41)
  })

  it('says which lines wait on the trader and which could not start', () => {
    render(
      <InboxList
        inbox={inbox([
          line(1, { kind: 'approval' }),
          line(2, { kind: 'failed', conversation_id: null, bot_id: null, text: 'No API key' }),
        ])}
        bots={BOTS}
        onOpenChat={vi.fn()}
      />
    )

    const [approval, failed] = screen.getAllByRole('listitem')
    expect(within(approval).getByText('Waits on you')).toBeInTheDocument()
    expect(within(failed).getByText('Could not start')).toBeInTheDocument()
    expect(within(failed).getByText('OpenAlgo')).toBeInTheDocument()
    expect(within(failed).queryByRole('button', { name: /OpenAlgo,/ })).toBeNull()
  })

  it('links a line to the connector page it names, and to nothing else', async () => {
    const onLeave = vi.fn()
    const state = inbox([
      line(1, {
        kind: 'approval',
        text: 'Acme research needs you to sign in.',
        link: '/agent/config/connectors/custom/acme',
      }),
      line(2, { link: 'https://evil.example/agent/config/connectors/custom/acme' }),
      line(3, { link: '/agent/config/connectors/custom/../../logout' }),
    ])
    render(
      <MemoryRouter>
        <InboxList inbox={state} bots={BOTS} onOpenChat={vi.fn()} onLeave={onLeave} />
      </MemoryRouter>
    )

    const links = screen.getAllByRole('link', { name: "Open the connector's page" })
    expect(links).toHaveLength(1)
    expect(links[0]).toHaveAttribute('href', '/agent/config/connectors/custom/acme')
    await userEvent.click(links[0] as HTMLElement)
    expect(state.markRead).toHaveBeenCalledWith({ id: 1 })
    expect(onLeave).toHaveBeenCalled()
  })

  it('shows an engine line as from the safety test, linked to the engine settings', async () => {
    const onLeave = vi.fn()
    const state = inbox([
      line(1, {
        origin: 'engine',
        bot_id: null,
        conversation_id: null,
        subject: 'Claude Code 2.1.341 needs its safety test',
        text: 'OpenAlgo ran the safety test again by itself after the update.',
        link: '/agent/config/engines',
      }),
    ])
    render(
      <MemoryRouter>
        <InboxList inbox={state} bots={BOTS} onOpenChat={vi.fn()} onLeave={onLeave} />
      </MemoryRouter>
    )

    const [engine] = screen.getAllByRole('listitem')
    expect(within(engine).getByText('Engine safety test')).toBeInTheDocument()
    expect(within(engine).queryByText('OpenAlgo')).toBeNull()
    const link = within(engine).getByRole('link', { name: 'Open the engine settings' })
    expect(link).toHaveAttribute('href', '/agent/config/engines')
    await userEvent.click(link)
    expect(state.markRead).toHaveBeenCalledWith({ id: 1 })
    expect(onLeave).toHaveBeenCalled()
  })

  it('marks every line read, and clears one', async () => {
    const state = inbox([line(1), line(2, { read_at: '2026-12-07T04:00:00+00:00' })])
    render(<InboxList inbox={state} bots={BOTS} onOpenChat={vi.fn()} />)

    await userEvent.click(screen.getByRole('button', { name: 'Mark all read' }))
    await userEvent.click(screen.getAllByRole('button', { name: /^Clear: / })[1])

    expect(state.markRead).toHaveBeenCalledWith({})
    expect(state.clear).toHaveBeenCalledWith(line(2, { read_at: '2026-12-07T04:00:00+00:00' }))
  })

  it('says what will show up when there is nothing yet', () => {
    render(<InboxList inbox={inbox([])} bots={BOTS} onOpenChat={vi.fn()} />)

    expect(screen.getByText('Nothing here yet.')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Mark all read' })).toBeNull()
  })
})
