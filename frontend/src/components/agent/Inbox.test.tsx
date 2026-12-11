import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router'
import { describe, expect, it, vi } from 'vitest'
import type { BotListing, InboxAnswer, InboxItem } from '@/api/agent'
import type { UseInboxResult } from '@/lib/agent/inbox'
import { InboxPanel } from './Inbox'

const BOTS = {
  bots: [{ id: 3, name: 'Desk' }],
  builtin: { id: null, name: 'OpenAlgo' },
  toolkits: [],
} as unknown as BotListing

function item(id: number, values: Partial<InboxItem> = {}): InboxItem {
  return {
    id,
    bot_id: 3,
    conversation_id: 40 + id,
    kind: 'approval',
    origin: 'routine',
    subject: 'Morning scan',
    text: 'Buy 10 INFY at market.',
    link: null,
    card: {
      source: 'api',
      requirements: [
        {
          id: `call-${id}`,
          tool_call_id: `call-${id}`,
          tool_name: 'place_order',
          args: { symbol: 'INFY', quantity: 10 },
          missing: [],
          kind: 'order',
          summary: 'Buy 10 INFY at market.',
        },
      ],
    },
    run_id: `run-${id}`,
    request_id: null,
    routine_id: null,
    state: 'open',
    expires_at: null,
    settled_at: null,
    outcome: null,
    created_at: '2026-12-07T03:51:00+00:00',
    ...values,
  }
}

function inbox(rows: InboxItem[], answers = true) {
  return {
    view: { rows, count: rows.length },
    error: null,
    answering: null,
    answer: vi.fn(async (_item: InboxItem, _answer: InboxAnswer) => answers),
    dismiss: vi.fn(async (_item: InboxItem) => answers),
  } satisfies UseInboxResult
}

function panel(state: UseInboxResult, onOpenChat = vi.fn(), onLeave = vi.fn()) {
  render(
    <MemoryRouter>
      <InboxPanel inbox={state} bots={BOTS} onOpenChat={onOpenChat} onLeave={onLeave} />
    </MemoryRouter>
  )
  return { onOpenChat, onLeave }
}

const open = (name: RegExp) => userEvent.click(screen.getByRole('button', { name }))

describe('InboxPanel', () => {
  it('lists what waits on the trader, each labelled by what it asks', () => {
    panel(
      inbox([
        item(1),
        item(2, { kind: 'question', card: { questions: [] } }),
        item(3, { kind: 'failed', bot_id: null, conversation_id: null, text: 'No API key.' }),
      ])
    )

    const [approval, question, failed] = screen.getAllByRole('listitem')
    expect(within(approval).getByText('Approve or reject')).toBeInTheDocument()
    expect(within(question).getByText('Question')).toBeInTheDocument()
    expect(within(failed).getByText('Could not run')).toBeInTheDocument()
    expect(within(failed).getByText('OpenAlgo')).toBeInTheDocument()
  })

  it('approves in place with a note, then opens the next item', async () => {
    const state = inbox([item(1), item(2, { subject: 'Evening scan' })])
    panel(state)

    await open(/Morning scan/)
    await userEvent.type(screen.getByLabelText('A note for the bot'), 'Only this once')
    await userEvent.click(screen.getByRole('button', { name: 'Approve' }))

    expect(state.answer).toHaveBeenCalledWith(state.view.rows[0], {
      decision: 'approve',
      note: 'Only this once',
    })
    expect(await screen.findByRole('heading', { name: 'Evening scan' })).toBeInTheDocument()
  })

  it('goes back to the list once the last item is answered', async () => {
    const state = inbox([item(1)])
    panel(state)

    await open(/Morning scan/)
    await userEvent.click(screen.getByRole('button', { name: 'Reject' }))

    expect(state.answer).toHaveBeenCalledWith(state.view.rows[0], { decision: 'reject' })
    expect(await screen.findByRole('list')).toBeInTheDocument()
  })

  it('stays on an item whose answer the server refused', async () => {
    const state = inbox([item(1), item(2, { subject: 'Evening scan' })], false)
    panel(state)

    await open(/Morning scan/)
    await userEvent.click(screen.getByRole('button', { name: 'Approve' }))

    expect(screen.getByRole('heading', { name: 'Morning scan' })).toBeInTheDocument()
  })

  it('never offers Approve on a call that lacks an argument', async () => {
    const lacking = item(1)
    lacking.card.requirements = lacking.card.requirements?.map((requirement) => ({
      ...requirement,
      missing: ['quantity'],
    }))
    panel(inbox([lacking]))

    await open(/Morning scan/)

    expect(screen.getByRole('button', { name: 'Approve' })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Reject' })).toBeEnabled()
    expect(screen.getByText(/did not arrive \(quantity\)/)).toBeInTheDocument()
  })

  it("answers an engine's parked call the same way, and says when it expires", async () => {
    const state = inbox([
      item(1, {
        card: {
          source: 'engine',
          tool: 'place_order',
          args: { symbol: 'TCS' },
          summary: 'Buy 5 TCS.',
          missing: [],
        },
        request_id: 'req-1',
        expires_at: '2026-12-07T04:00:00+00:00',
      }),
    ])
    panel(state)

    await open(/Morning scan/)

    expect(screen.getByText('Buy 5 TCS.')).toBeInTheDocument()
    expect(screen.getByText(/expires at Mon 7 Dec, 09:30 IST/)).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Approve' }))
    expect(state.answer).toHaveBeenCalledWith(state.view.rows[0], { decision: 'approve' })
  })

  it("answers a routine report's question with the report shown above it", async () => {
    const asked = item(1, {
      kind: 'question',
      subject: 'Gap scan',
      text: 'Should I widen the band to 3%?',
      card: {
        questions: [{ question: 'Should I widen the band to 3%?', options: [] }],
        report: 'Nothing gapped more than 2% today.',
      },
      request_id: 'run-9',
    })
    const state = inbox([asked])
    panel(state)

    await open(/Gap scan/)
    expect(screen.getByText('Nothing gapped more than 2% today.')).toBeInTheDocument()
    await userEvent.type(screen.getByRole('textbox'), 'Yes, 3%')
    await userEvent.keyboard('{Enter}')

    expect(state.answer).toHaveBeenCalledWith(asked, {
      text: 'Q: Should I widen the band to 3%?\nA: Yes, 3%',
    })
  })

  it('links a failure to the page that fixes it and dismisses it', async () => {
    const { onLeave } = panel(
      inbox([
        item(1, {
          kind: 'engine',
          origin: 'engine',
          bot_id: null,
          conversation_id: null,
          subject: 'Claude Code was switched off',
          text: 'Its safety test failed after the update.',
          link: '/agent/config/engines',
          card: { fix: '/agent/config/engines' },
        }),
        item(2, { link: 'https://evil.example/agent/config/connectors/custom/acme' }),
      ])
    )

    const [engine] = screen.getAllByRole('listitem')
    expect(within(engine).getByText('Engine safety test')).toBeInTheDocument()
    await open(/Claude Code was switched off/)
    const link = screen.getByRole('link', { name: 'Open the engine settings' })
    expect(link).toHaveAttribute('href', '/agent/config/engines')
    await userEvent.click(link)
    expect(onLeave).toHaveBeenCalled()
  })

  it('opens the chat an item belongs to', async () => {
    const { onOpenChat } = panel(inbox([item(1)]))

    await open(/Morning scan/)
    await userEvent.click(screen.getByRole('button', { name: 'Open the chat' }))

    expect(onOpenChat).toHaveBeenCalledWith(41)
  })

  it("opens an item asked beside the chart in the Trading page's panel", async () => {
    const { onOpenChat, onLeave } = panel(inbox([item(1, { surface: 'chart' })]))

    await open(/Morning scan/)
    const link = screen.getByRole('link', { name: 'Open on the Trading page' })
    expect(link).toHaveAttribute('href', '/trading?agent_chat=41')
    expect(screen.queryByRole('button', { name: 'Open the chat' })).toBeNull()
    expect(screen.getByRole('button', { name: 'Approve' })).toBeEnabled()
    await userEvent.click(link)

    expect(onLeave).toHaveBeenCalled()
    expect(onOpenChat).not.toHaveBeenCalled()
  })

  it('dismisses an item that asks no decision', async () => {
    const failed = item(1, { kind: 'failed', conversation_id: null, text: 'No API key.' })
    const state = inbox([failed])
    panel(state)

    await open(/Morning scan/)
    await userEvent.click(screen.getByRole('button', { name: 'Dismiss' }))

    expect(state.dismiss).toHaveBeenCalledWith(failed)
  })

  it('offers the skills once, answered in place for the built-in bot or not now', async () => {
    const offer = item(9, {
      kind: 'offer',
      bot_id: null,
      conversation_id: null,
      origin: 'setup',
      subject: 'Skills are now turned on per bot',
      text: 'Skills are now turned on per bot. Turn on OpenScript and Flow for a bot?',
      link: '/agent?settings=skills',
      card: {
        offer: 'skills',
        skills: [
          { name: 'openscript', title: 'OpenScript' },
          { name: 'flow-builder', title: 'Flow' },
        ],
      },
    })
    const state = inbox([offer])
    const { onLeave } = panel(state)

    await open(/Skills are now turned on per bot/)
    expect(screen.getByText('Turn on OpenScript and Flow for a bot?')).toBeInTheDocument()
    expect(screen.getByRole('combobox', { name: 'Bot' })).toHaveTextContent('OpenAlgo')
    const link = screen.getByRole('link', { name: "Open OpenAlgo's Skills settings" })
    expect(link).toHaveAttribute('href', '/agent?settings=skills')
    expect(screen.queryByRole('button', { name: 'Dismiss' })).toBeNull()

    await userEvent.click(screen.getByRole('button', { name: 'Turn on' }))
    expect(state.answer).toHaveBeenCalledWith(offer, { turn_on: true, bot_id: null })

    await open(/Skills are now turned on per bot/)
    await userEvent.click(screen.getByRole('button', { name: 'Not now' }))
    expect(state.answer).toHaveBeenLastCalledWith(offer, { turn_on: false })

    await open(/Skills are now turned on per bot/)
    await userEvent.click(screen.getByRole('link', { name: "Open OpenAlgo's Skills settings" }))
    expect(onLeave).toHaveBeenCalled()
  })

  it('says what shows up here when nothing waits', () => {
    panel(inbox([]))

    expect(screen.getByText('Nothing waits on you.')).toBeInTheDocument()
  })
})
