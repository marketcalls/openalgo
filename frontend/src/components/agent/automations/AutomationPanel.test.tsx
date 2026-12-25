import { screen, within } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { Routine, RoutineRun } from '@/api/agent'
import { routine, routineRun } from '@/test/automationFixtures'
import { renderWithQuery } from '@/test/queryRender'
import { AutomationPanel } from './AutomationPanel'

const server = vi.hoisted(() => ({
  runs: [] as RoutineRun[],
  titles: {} as Record<number, string | null>,
}))

vi.mock('@/api/agent', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/api/agent')>()),
  listRoutineRuns: async () => server.runs,
  getConversation: async (id: number) => {
    if (!(id in server.titles)) throw new Error('Conversation not found')
    return { conversation: { id, title: server.titles[id] }, messages: [], openRequests: [] }
  },
}))

const CODE = 'print("positions")\n'
const ORDERED = routineRun({
  id: 9,
  status: 'ran',
  ai: false,
  conversation_id: 41,
  output: 'Bought 1 SBIN',
  duration_ms: 1400,
  orders: [
    {
      call: 'placeorder',
      action: 'BUY',
      quantity: '1',
      symbol: 'SBIN',
      result: 'done',
      orderid: 'O7',
    },
    {
      call: 'placeorder',
      action: 'SELL',
      quantity: '1',
      symbol: 'INFY',
      result: 'queued for approval',
      pending_order_id: '12',
    },
  ],
})

function renderPanel(shown: Routine) {
  const noop = () => {}
  renderWithQuery(
    <AutomationPanel
      routine={shown}
      address={null}
      onAddressDone={noop}
      on={shown.enabled}
      switching={false}
      starting={false}
      undoing={false}
      replacing={false}
      refusal={null}
      onRun={noop}
      onToggle={noop}
      onEdit={noop}
      onUndo={noop}
      onDelete={noop}
      onReplaceAddress={noop}
      onOpenChat={noop}
    />
  )
}

beforeEach(() => {
  server.runs = []
  server.titles = {}
})

describe('AutomationPanel', () => {
  it('says at the top that nothing is sent to a Discord whose place is not on record', () => {
    const options = { web_search: true, trading_enabled: false, send_to: ['discord' as const] }
    renderPanel(routine(1, { options }))

    expect(screen.getByText(/^Nothing is sent to Discord:/)).toBeInTheDocument()
  })

  it('shows a code routine that places orders: its kind, its code, its last output and orders', async () => {
    server.runs = [ORDERED]
    renderPanel(
      routine(2, {
        kind: 'code',
        code: CODE,
        code_approved: true,
        options: { web_search: false, trading_enabled: true, may_trade: true },
        last_run: ORDERED,
      })
    )

    expect(screen.getByText('Code')).toBeInTheDocument()
    expect(screen.getByText('Places orders')).toBeInTheDocument()
    expect(screen.queryByRole('region', { name: 'AI runs' })).toBeNull()
    expect(screen.getByRole('region', { name: 'Its code' })).toHaveTextContent('print("positions")')
    const output = screen.getByRole('region', { name: 'Last output' })
    expect(output).toHaveTextContent('Bought 1 SBIN')
    expect(output).toHaveTextContent('in 1.4 s')
    expect(within(output).getByRole('list', { name: 'Orders' })).toHaveTextContent(
      'placeorder BUY 1 SBIN: done, order O7'
    )
    expect(output).toHaveTextContent(
      'placeorder SELL 1 INFY: queued for approval, waiting in the Action Center as 12'
    )
    const recent = screen.getByRole('region', { name: 'Recent runs' })
    expect(await within(recent).findByText(/Ran,/)).toBeInTheDocument()
  })

  it('says a routine whose code is not confirmed places no orders', () => {
    renderPanel(
      routine(2, {
        kind: 'code',
        code: CODE,
        code_approved: false,
        options: { web_search: false, trading_enabled: true, may_trade: true },
        last_run: null,
      })
    )

    expect(screen.queryByText('Places orders')).toBeNull()
    expect(screen.getByText('Places no orders')).toBeInTheDocument()
  })

  it('shows the page a check watches, and that only woken runs count', () => {
    renderPanel(
      routine(3, {
        kind: 'check',
        check: { type: 'url', url: 'https://example.com/notices' },
        task: 'Tell me if it matters',
        last_run: routineRun({ status: 'ran', ai: false, outcome: 'The page has not changed.' }),
      })
    )

    expect(screen.getByText('Check then AI')).toBeInTheDocument()
    expect(screen.getByRole('region', { name: 'Its check' })).toHaveTextContent(
      'Watches https://example.com/notices'
    )
    expect(screen.getByText(/Only runs where its check wakes the bot count/)).toBeInTheDocument()
    expect(screen.getByRole('region', { name: 'Instructions' })).toHaveTextContent(
      'Tell me if it matters'
    )
    expect(screen.queryByRole('region', { name: 'Last output' })).toBeNull()
  })

  it('keeps an AI routine as it was', () => {
    renderPanel(routine(1))

    expect(screen.getByText('AI')).toBeInTheDocument()
    expect(screen.getByRole('region', { name: 'AI runs' })).toBeInTheDocument()
    expect(screen.getByText('Each run is asked')).toBeInTheDocument()
    expect(screen.queryByRole('region', { name: 'Last output' })).toBeNull()
    expect(screen.queryByText(/Waiting for a free slot/)).toBeNull()
  })

  it('says how many runs wait ahead while its run waits behind others for a free slot', () => {
    renderPanel(routine(1, { queued: { ahead: 2, line: 'Waiting for a free slot (2 ahead)' } }))

    expect(screen.getByText('Waiting for a free slot (2 ahead)')).toBeInTheDocument()
  })

  it('says its run waits for your approval while its turn waits on you, with no place in line', () => {
    renderPanel(
      routine(1, { queued: { ahead: null, line: 'Waiting for your approval in the Inbox' } })
    )

    expect(screen.getByText('Waiting for your approval in the Inbox')).toBeInTheDocument()
    expect(screen.queryByText(/Waiting for a free slot/)).toBeNull()
  })

  it('names each run its See run button opens', async () => {
    server.runs = [
      routineRun({ id: 1, conversation_id: 40 }),
      routineRun({ id: 2, conversation_id: 41, scheduled_for: '2026-12-08T03:50:00+00:00' }),
    ]
    renderPanel(routine(1))

    expect(
      await screen.findByRole('button', { name: 'See run of Open check, Mon 07 Dec 2026, 09:20' })
    ).toBeInTheDocument()
    expect(
      screen.getByRole('button', { name: 'See run of Open check, Tue 08 Dec 2026, 09:20' })
    ).toBeInTheDocument()
  })

  it('names the chat a routine reports into by its title', async () => {
    server.titles = { 12: 'Morning plan' }
    renderPanel(
      routine(1, { options: { web_search: true, trading_enabled: false, report_to: 12 } })
    )

    expect(await screen.findByText('Reports to the chat "Morning plan"')).toBeInTheDocument()
  })

  it('names a chat it cannot read by its number', async () => {
    renderPanel(
      routine(1, { options: { web_search: true, trading_enabled: false, report_to: 13 } })
    )

    expect(await screen.findByText('Reports to Chat #13')).toBeInTheDocument()
  })
})
