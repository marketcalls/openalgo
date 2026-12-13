import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router'
import { describe, expect, it, vi } from 'vitest'
import type { BotListing, InboxAnswer, InboxItem, InboxView } from '@/api/agent'
import type { UseInboxResult } from '@/lib/agent/inbox'
import { builtinBot } from '@/test/botFixtures'
import { InboxButton, InboxPanel } from './Inbox'

const listed = vi.hoisted(() => ({ view: { rows: [], count: 0 } as InboxView }))

vi.mock('@/api/agent', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/api/agent')>()),
  getInbox: async () => listed.view,
}))

const BOTS = {
  bots: [{ id: 3, name: 'Desk' }],
  builtin: builtinBot(),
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
    ready: true,
    listError: null,
    retry: vi.fn(),
    error: null,
    sending: null,
    answer: vi.fn(async (_item: InboxItem, _answer: InboxAnswer) => answers),
    dismiss: vi.fn(async (_item: InboxItem) => answers),
  } satisfies UseInboxResult
}

const CODE = 'import openalgo\nprint("scan")\n'

function approvalOf(id: number, toolName: string, args: Record<string, unknown>): InboxItem {
  return item(id, {
    card: {
      source: 'api',
      requirements: [
        {
          id: `call-${id}`,
          tool_call_id: `call-${id}`,
          tool_name: toolName,
          args,
          missing: [],
          kind: 'confirmation',
          summary: `The bot asks to run ${toolName}.`,
        },
      ],
    },
  })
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

const armed = (name: string) =>
  waitFor(() => expect(screen.getByRole('button', { name })).toBeEnabled())

const openArmed = async (name: RegExp, action: string) => {
  await open(name)
  await armed(action)
}

const openToAnswer = async (name: RegExp) => {
  await open(name)
  await waitFor(() => expect(screen.getByRole('textbox')).toBeEnabled())
}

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

    await openArmed(/Morning scan/, 'Approve')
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

    await openArmed(/Morning scan/, 'Reject')
    await userEvent.click(screen.getByRole('button', { name: 'Reject' }))

    expect(state.answer).toHaveBeenCalledWith(state.view.rows[0], { decision: 'reject' })
    expect(await screen.findByRole('list')).toBeInTheDocument()
  })

  it('stays on an item whose answer the server refused', async () => {
    const state = inbox([item(1), item(2, { subject: 'Evening scan' })], false)
    panel(state)

    await openArmed(/Morning scan/, 'Approve')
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

    await openArmed(/Morning scan/, 'Reject')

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

    await openArmed(/Morning scan/, 'Approve')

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

    await openToAnswer(/Gap scan/)
    expect(screen.getByText('Nothing gapped more than 2% today.')).toBeInTheDocument()
    await userEvent.type(screen.getByRole('textbox'), 'Yes, 3%')
    await userEvent.keyboard('{Enter}')

    expect(state.answer).toHaveBeenCalledWith(asked, {
      text: 'Q: Should I widen the band to 3%?\nA: Yes, 3%',
      trading_enabled: false,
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

  it('says WhatsApp logged OpenAlgo out, links to the page that pairs it again and dismisses it', async () => {
    const lost = item(1, {
      kind: 'channel',
      origin: 'channel',
      bot_id: null,
      conversation_id: null,
      subject: 'WhatsApp logged OpenAlgo out',
      text: 'Nothing reaches WhatsApp until you pair the device again.',
      link: '/whatsapp',
      card: { fix: '/whatsapp', channel: 'whatsapp' },
      request_id: 'channel:whatsapp',
    })
    const state = inbox([lost])
    const { onLeave } = panel(state)

    const [row] = screen.getAllByRole('listitem')
    expect(within(row).getByText('WhatsApp')).toBeInTheDocument()
    expect(within(row).getByText('Alerts stopped')).toBeInTheDocument()
    await openArmed(/WhatsApp logged OpenAlgo out/, 'Dismiss')
    expect(screen.queryByRole('button', { name: 'Open the chat' })).toBeNull()
    const link = screen.getByRole('link', { name: 'Open the WhatsApp page' })
    expect(link).toHaveAttribute('href', '/whatsapp')
    await userEvent.click(link)
    expect(onLeave).toHaveBeenCalled()
    await userEvent.click(screen.getByRole('button', { name: 'Dismiss' }))
    expect(state.dismiss).toHaveBeenCalledWith(lost)
  })

  it('opens the chat an item belongs to', async () => {
    const { onOpenChat } = panel(inbox([item(1)]))

    await open(/Morning scan/)
    await userEvent.click(screen.getByRole('button', { name: 'Open the chat' }))

    expect(onOpenChat).toHaveBeenCalledWith(41)
  })

  it("opens an item asked beside the chart in the Trading page's panel", async () => {
    const { onOpenChat, onLeave } = panel(inbox([item(1, { surface: 'chart' })]))

    await openArmed(/Morning scan/, 'Approve')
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

    await openArmed(/Morning scan/, 'Dismiss')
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

    await armed('Turn on')
    await userEvent.click(screen.getByRole('button', { name: 'Turn on' }))
    expect(state.answer).toHaveBeenCalledWith(offer, { turn_on: true, bot_id: null })

    await openArmed(/Skills are now turned on per bot/, 'Not now')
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

  it('approves only the item read when Approve is clicked twice fast, and arms the next after a pause', async () => {
    const state = inbox([item(1), item(2, { subject: 'Evening scan' })])
    panel(state)

    await openArmed(/Morning scan/, 'Approve')
    await userEvent.click(screen.getByRole('button', { name: 'Approve' }))
    await screen.findByRole('heading', { name: 'Evening scan' })
    await userEvent.click(screen.getByRole('button', { name: 'Approve' }))

    expect(state.answer).toHaveBeenCalledTimes(1)
    expect(state.answer).toHaveBeenCalledWith(state.view.rows[0], { decision: 'approve' })
    expect(screen.getByRole('button', { name: 'Approve' })).toBeDisabled()
    await waitFor(() => expect(screen.getByRole('button', { name: 'Approve' })).toBeEnabled())
  })

  it('approves nothing when the click that opened an item from the list lands again on Approve', async () => {
    const state = inbox([item(1)])
    panel(state)

    await open(/Morning scan/)
    await userEvent.click(screen.getByRole('button', { name: 'Approve' }))

    expect(state.answer).not.toHaveBeenCalled()
    await armed('Approve')
    await userEvent.click(screen.getByRole('button', { name: 'Approve' }))
    expect(state.answer).toHaveBeenCalledTimes(1)
  })

  it('keeps every action of an item off while its answer or dismissal is on its way', async () => {
    const failed = item(1, { kind: 'failed', conversation_id: null, text: 'No API key.' })
    panel({ ...inbox([failed, item(2, { subject: 'Evening scan' })]), sending: 1 })

    await open(/Morning scan/)

    expect(screen.getByRole('button', { name: 'Dismiss' })).toBeDisabled()
  })

  it('shows routine code to approve as the chat does: the whole code under its warning', async () => {
    panel(
      inbox([
        approvalOf(1, 'routine_code', {
          code: CODE,
          routine: 0,
          name: 'Gap scan',
          kind: 'code',
          when: 'Weekdays at 09:20 IST',
          time_limit: 60,
        }),
      ])
    )

    await open(/Morning scan/)

    expect(screen.getByText('Save a new code routine: Gap scan')).toBeInTheDocument()
    expect(
      screen.getByText("This code runs on this computer with OpenAlgo's access.")
    ).toBeInTheDocument()
    expect(screen.getByText('The whole code, 2 lines:')).toBeInTheDocument()
    expect(screen.queryByText(/"code":/)).toBeNull()
  })

  it('shows a resume and a delete as the chat does', async () => {
    panel(
      inbox([
        approvalOf(1, 'routine_resume', {
          routine: 4,
          name: 'Gap scan',
          kind: 'ai',
          when: 'Weekdays at 09:20 IST',
          ai_runs_per_day: 24,
          orders: 'It places orders without asking you.',
        }),
        item(2, {
          subject: 'Evening scan',
          card: {
            source: 'engine',
            kind: 'confirmation',
            tool: 'routine_delete',
            args: { routine: 5, name: 'Close check', bot: 'Desk', kind: 'ai', when: 'Daily' },
            summary: 'Delete routine #5.',
            missing: [],
          },
          request_id: 'req-2',
        }),
      ])
    )

    await open(/Morning scan/)
    expect(screen.getByText('Resume routine #4: Gap scan')).toBeInTheDocument()
    expect(screen.getByText('At most 24 a day')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'All items' }))

    await open(/Evening scan/)
    expect(screen.getByText('Delete routine #5: Close check')).toBeInTheDocument()
    expect(
      screen.getByText('It stops running, and its run history goes with it.')
    ).toBeInTheDocument()
    expect(screen.queryByText(/"routine":/)).toBeNull()
  })

  it('answers a question with trading on when the turn that asked had it on', async () => {
    const question = item(1, {
      kind: 'question',
      subject: 'Gap scan',
      card: { questions: [{ question: 'Buy the dip?', options: [] }], trading: true },
      request_id: 'run-9',
    })
    const state = inbox([question])
    panel(state)

    await openToAnswer(/Gap scan/)
    await userEvent.type(screen.getByRole('textbox'), 'Yes')
    await userEvent.keyboard('{Enter}')

    expect(state.answer).toHaveBeenCalledWith(question, {
      text: 'Q: Buy the dip?\nA: Yes',
      trading_enabled: true,
    })
  })

  it('says it is reading the inbox until the first read lands', () => {
    panel({ ...inbox([]), ready: false })

    expect(screen.getByRole('status')).toHaveTextContent('Reading the inbox')
    expect(screen.queryByText('Nothing waits on you.')).toBeNull()
  })

  it('says why the inbox could not be read, and reads it again', async () => {
    const state = { ...inbox([]), ready: false, listError: 'Could not read the inbox' }
    panel(state)

    expect(screen.getByRole('alert')).toHaveTextContent('Could not read the inbox')
    expect(screen.queryByText('Nothing waits on you.')).toBeNull()
    await userEvent.click(screen.getByRole('button', { name: 'Retry' }))

    expect(state.retry).toHaveBeenCalled()
  })

  it('links a routine that could not run to its card on the Automations page', async () => {
    const { onLeave } = panel(
      inbox([
        item(1, {
          kind: 'failed',
          origin: 'routine',
          routine_id: 5,
          bot_id: null,
          conversation_id: null,
          text: 'No API key.',
        }),
        item(2, {
          kind: 'failed',
          origin: 'routine',
          routine_id: 6,
          subject: 'Evening scan',
          conversation_id: null,
        }),
      ])
    )

    await open(/Evening scan/)
    expect(screen.getByRole('link', { name: 'Open the automation' })).toHaveAttribute(
      'href',
      '/agent/automations/3?routine=6'
    )
    await userEvent.click(screen.getByRole('button', { name: 'All items' }))
    await open(/Morning scan/)
    const link = screen.getByRole('link', { name: 'Open the automation' })
    expect(link).toHaveAttribute('href', '/agent/automations/builtin?routine=5')
    await userEvent.click(link)

    expect(onLeave).toHaveBeenCalled()
  })

  it('moves focus to the next item after an answer and says which it is', async () => {
    panel(inbox([item(1), item(2, { subject: 'Evening scan' })]))

    await openArmed(/Morning scan/, 'Reject')
    await userEvent.click(screen.getByRole('button', { name: 'Reject' }))

    const heading = await screen.findByRole('heading', { name: 'Evening scan' })
    expect(heading).toHaveFocus()
    expect(screen.getByText('Sent. Next: Evening scan, from Desk.')).toBeInTheDocument()
  })

  it('takes focus back to the row the trader came from', async () => {
    panel(inbox([item(1), item(2, { subject: 'Evening scan' })]))

    await open(/Evening scan/)
    await userEvent.click(screen.getByRole('button', { name: 'All items' }))

    expect(screen.getByRole('button', { name: /Evening scan/ })).toHaveFocus()
  })
})

describe('InboxButton', () => {
  it('opens at the Inbox address, as the Trading page links it', async () => {
    listed.view = { rows: [item(1)], count: 1 }
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    render(
      <QueryClientProvider client={client}>
        <MemoryRouter initialEntries={['/agent/inbox']}>
          <InboxButton bots={BOTS} onOpenChat={vi.fn()} />
        </MemoryRouter>
      </QueryClientProvider>
    )

    const sheet = await screen.findByRole('dialog', { name: 'Inbox' })
    expect(await within(sheet).findByRole('button', { name: /Morning scan/ })).toBeInTheDocument()
  })
})
