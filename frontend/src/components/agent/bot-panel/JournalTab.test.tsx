import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { BotJournal, JournalCall } from '@/api/agent'
import { render, screen, userEvent, within } from '@/test/test-utils'
import { JournalTab } from './JournalTab'

const ORDER: JournalCall = {
  id: 1,
  at: '2026-12-04T03:45:00+00:00',
  tool: 'place_order',
  line: 'action=BUY quantity=50 symbol=NIFTY24DECFUT exchange=NFO',
  outcome: 'done',
  paper: true,
  order_ids: ['2512040001'],
  conversation_id: 12,
  chat: 'Morning plan',
  chat_deleted: false,
  imported: false,
}

function journal(fields: Partial<BotJournal> = {}): BotJournal {
  return {
    day: '2026-12-04',
    previous: '2026-12-03',
    next: '2026-12-05',
    calls: [],
    more_calls: false,
    replies: [],
    more_replies: false,
    spend: [],
    ...fields,
  }
}

const state = vi.hoisted(() => ({
  asked: [] as Array<string | null>,
  days: {} as Record<string, BotJournal>,
}))

vi.mock('@/api/agent', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/api/agent')>()),
  getBotJournal: async (_owner: unknown, day: string | null) => {
    state.asked.push(day)
    return state.days[day ?? 'today']
  },
}))

function renderJournal() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={client}>
      <JournalTab bot={{ id: 7, name: 'Options desk', color: null }} />
    </QueryClientProvider>
  )
}

function section(name: string): HTMLElement {
  return screen.getByRole('region', { name })
}

describe('the journal', () => {
  beforeEach(() => {
    state.asked = []
    state.days = {}
  })

  it("shows a day's changes, answers and spend", async () => {
    state.days.today = journal({
      next: null,
      calls: [ORDER],
      replies: [
        {
          id: 41,
          at: '2026-12-04T03:46:00+00:00',
          conversation_id: 12,
          chat: 'Morning plan',
          text: 'Bought 50 NIFTY futures on paper.',
          tools: ['place_order'],
        },
      ],
      spend: [
        {
          kind: 'turn',
          billing: 'metered',
          calls: 2,
          unpriced: 0,
          input_tokens: 2400,
          output_tokens: 600,
          cost_usd: 0.04,
        },
      ],
    })
    renderJournal()

    expect(await screen.findByText('Today')).toBeInTheDocument()
    const changes = section('Changes it made')
    expect(within(changes).getByText('09:15')).toBeInTheDocument()
    expect(within(changes).getByText('Done')).toBeInTheDocument()
    expect(within(changes).getByText('Paper')).toBeInTheDocument()
    expect(within(changes).getByText(/order 2512040001/)).toBeInTheDocument()
    expect(
      within(section('Answers')).getByText('Bought 50 NIFTY futures on paper.')
    ).toBeInTheDocument()
    expect(within(section('Spend')).getByText('$0.0400')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Next day' })).toBeDisabled()
  })

  it('steps back a day and returns to today', async () => {
    state.days.today = journal({ day: '2026-12-07', previous: '2026-12-06', next: null })
    state.days['2026-12-06'] = journal({
      day: '2026-12-06',
      previous: '2026-12-05',
      next: '2026-12-07',
    })
    const user = userEvent.setup()
    renderJournal()

    await screen.findByText('Today')
    await user.click(screen.getByRole('button', { name: 'Previous day' }))

    expect(await screen.findByText('Sun, 6 Dec, 2026')).toBeInTheDocument()
    expect(state.asked).toEqual([null, '2026-12-06'])
    await user.click(screen.getByRole('button', { name: 'Today' }))
    expect(await screen.findByText('Today')).toBeInTheDocument()
  })

  it('names a deleted chat and links the others', async () => {
    state.days.today = journal({
      next: null,
      calls: [
        ORDER,
        {
          ...ORDER,
          id: 2,
          outcome: 'blocked',
          conversation_id: null,
          chat: null,
          chat_deleted: true,
        },
      ],
    })
    renderJournal()

    expect(await screen.findByText('a deleted chat')).toBeInTheDocument()
    expect(screen.getByText('Blocked by a risk limit')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Morning plan' })).toHaveAttribute(
      'href',
      '/agent/c/12'
    )
  })

  it('marks an entry brought with an agent file, beside an own entry of the same id', async () => {
    state.days.today = journal({
      next: null,
      calls: [ORDER, { ...ORDER, conversation_id: null, chat: 'Old desk', imported: true }],
    })
    renderJournal()

    expect(
      await screen.findByText(/Imported, from the chat Old desk, order 2512040001/)
    ).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Morning plan' })).toBeInTheDocument()
    expect(screen.getAllByText('place_order')).toHaveLength(2)
  })

  it('says when a day is empty', async () => {
    state.days.today = journal({ next: null })
    renderJournal()

    expect(await screen.findByText('No orders or other changes.')).toBeInTheDocument()
    expect(screen.getByText('No answers.')).toBeInTheDocument()
    expect(screen.getByText('Nothing spent.')).toBeInTheDocument()
  })
})
