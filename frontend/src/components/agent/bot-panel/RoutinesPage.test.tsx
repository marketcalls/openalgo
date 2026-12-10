import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import type {
  Routine,
  RoutineBotRef,
  RoutineRun,
  RoutineSchedule,
  RoutineScheduleWords,
  RoutineValues,
  SchedulePreview,
} from '@/api/agent'
import { renderWithQuery } from '@/test/queryRender'
import { RoutinesPage } from './RoutinesPage'

const server = vi.hoisted(() => ({
  routines: [] as Routine[],
  created: [] as Array<[RoutineBotRef, RoutineValues]>,
  updated: [] as Array<[number, RoutineValues]>,
  deleted: [] as number[],
  ran: [] as number[],
  replaced: [] as number[],
  refuse: null as string | null,
  previewed: [] as Array<Partial<RoutineSchedule> | RoutineScheduleWords>,
  previewRefuse: null as string | null,
}))

const EVERY_MARKET_MINUTE: SchedulePreview = {
  schedule: {
    kind: 'interval',
    at: '09:15',
    days: '1234567',
    every_minutes: 1,
    until: '15:30',
    trading_days: true,
    cron: '',
    repeat: 0,
  },
  described: 'Every minute from 09:15 to 15:30 IST, on trading days',
  next: ['2026-12-08T03:46:00+00:00', '2026-12-08T03:47:00+00:00', '2026-12-08T03:48:00+00:00'],
  runs_per_day: 376,
}

vi.mock('@/api/agent', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/api/agent')>()),
  listRoutines: async () => server.routines,
  createRoutine: async (bot: RoutineBotRef, values: RoutineValues) => {
    if (server.refuse) throw new Error(server.refuse)
    server.created.push([bot, values])
    const trigger = values.trigger ?? 'schedule'
    return routine(9, {
      name: values.name,
      trigger,
      address:
        trigger === 'webhook' ? 'https://algo.example.com/agent/webhook/oaar_first' : undefined,
    })
  },
  updateRoutine: async (id: number, values: RoutineValues) => {
    server.updated.push([id, values])
    return routine(id)
  },
  deleteRoutine: async (id: number) => {
    server.deleted.push(id)
  },
  runRoutine: async (id: number): Promise<RoutineRun> => {
    server.ran.push(id)
    return run({ routine_id: id, manual: true, source: 'manual', conversation_id: 41 })
  },
  replaceRoutineAddress: async (id: number) => {
    server.replaced.push(id)
    return 'https://algo.example.com/agent/webhook/oaar_second'
  },
  previewSchedule: async (schedule: Partial<RoutineSchedule> | RoutineScheduleWords) => {
    server.previewed.push(schedule)
    if (server.previewRefuse) throw new Error(server.previewRefuse)
    return EVERY_MARKET_MINUTE
  },
}))

function run(values: Partial<RoutineRun> = {}): RoutineRun {
  return {
    id: 1,
    routine_id: 1,
    scheduled_for: '2026-12-07T03:50:00+00:00',
    status: 'started',
    manual: false,
    source: 'schedule',
    conversation_id: 40,
    outcome: null,
    times: 1,
    first_for: null,
    started_at: '2026-12-07T03:50:02+00:00',
    created_at: '2026-12-07T03:50:02+00:00',
    ...values,
  }
}

function routine(id: number, values: Partial<Routine> = {}): Routine {
  return {
    id,
    bot_id: 7,
    name: 'Open check',
    task: 'Check my positions',
    trigger: 'schedule',
    event: null,
    has_address: false,
    schedule: {
      kind: 'daily',
      at: '09:20',
      days: '12345',
      every_minutes: null,
      until: null,
      trading_days: true,
    },
    enabled: true,
    options: { web_search: true, trading_enabled: false },
    kind: 'ai',
    ai_runs_per_day: 24,
    ai_runs_today: 1,
    runs_left: null,
    failures: 0,
    described: 'Weekdays at 09:20 IST, on trading days',
    next_at: '2026-12-08T03:50:00+00:00',
    last_run: run(),
    created_at: '2026-12-01T00:00:00+00:00',
    updated_at: '2026-12-01T00:00:00+00:00',
    ...values,
  }
}

beforeEach(() => {
  server.routines = []
  server.created = []
  server.updated = []
  server.deleted = []
  server.ran = []
  server.replaced = []
  server.refuse = null
  server.previewed = []
  server.previewRefuse = null
})

function webhookRoutine(values: Partial<Routine> = {}): Routine {
  return routine(2, {
    name: 'Alert desk',
    trigger: 'webhook',
    schedule: null,
    has_address: true,
    described: 'When its webhook is called',
    next_at: null,
    last_run: run({ source: 'webhook' }),
    ...values,
  })
}

function renderPage(bot: RoutineBotRef = 7) {
  const onOpenChat = vi.fn()
  renderWithQuery(<RoutinesPage bot={bot} botName="Desk" color="blue" onOpenChat={onOpenChat} />)
  return { onOpenChat }
}

describe('RoutinesPage', () => {
  it('shows each routine with its schedule, its next time and its last run', async () => {
    server.routines = [routine(1)]
    const { onOpenChat } = renderPage()

    const card = await screen.findByRole('article', { name: 'Open check' })
    expect(card).toHaveTextContent('Weekdays at 09:20 IST, on trading days')
    expect(card).toHaveTextContent('Next: Tue 8 Dec, 09:20 IST')
    expect(card).toHaveTextContent('Last: Ran, Mon 7 Dec, 09:20 IST')
    await userEvent.click(within(card).getByRole('button', { name: 'Open chat' }))

    expect(onOpenChat).toHaveBeenCalledWith(40)
  })

  it('says why a run could not start, and when one waits after repeated failures', async () => {
    server.routines = [
      routine(1, {
        failures: 3,
        last_run: run({ status: 'failed', outcome: 'No API key', conversation_id: null }),
      }),
    ]
    renderPage()

    const card = await screen.findByRole('article', { name: 'Open check' })
    expect(card).toHaveTextContent('Last: Could not start, Mon 7 Dec, 09:20 IST')
    expect(card).toHaveTextContent('No API key')
    expect(card).toHaveTextContent('Could not start 3 times in a row')
    expect(within(card).queryByRole('button', { name: 'Open chat' })).toBeNull()
  })

  it('pauses a routine from its switch', async () => {
    server.routines = [routine(1)]
    renderPage()

    await userEvent.click(
      await screen.findByRole('switch', { name: 'Run Open check on its schedule' })
    )

    await waitFor(() => expect(server.updated).toEqual([[1, { enabled: false }]]))
  })

  it('runs one now and opens the chat it runs in', async () => {
    server.routines = [routine(1)]
    const { onOpenChat } = renderPage()

    await userEvent.click(await screen.findByRole('button', { name: 'Run now' }))

    await waitFor(() => expect(onOpenChat).toHaveBeenCalledWith(41))
    expect(server.ran).toEqual([1])
  })

  it('adds a routine for the built-in bot from the form', async () => {
    renderPage('builtin')
    expect(await screen.findByText(/Tasks Desk does on a schedule/)).toBeInTheDocument()

    await userEvent.click(screen.getByRole('button', { name: 'Add a routine' }))
    const form = screen.getByRole('form', { name: 'New routine' })
    await userEvent.type(within(form).getByLabelText('Name'), 'Close check')
    await userEvent.type(within(form).getByLabelText('What to do each run'), 'Sum up the day')
    await userEvent.click(within(form).getByRole('button', { name: 'Sat' }))
    await userEvent.click(within(form).getByRole('button', { name: 'Fri' }))
    await userEvent.click(within(form).getByRole('button', { name: 'Add routine' }))

    await waitFor(() => expect(server.created).toHaveLength(1))
    const [[bot, values]] = server.created
    expect(bot).toBe('builtin')
    expect(values).toEqual({
      name: 'Close check',
      task: 'Sum up the day',
      trigger: 'schedule',
      schedule: {
        kind: 'daily',
        at: '09:20',
        days: '12346',
        every_minutes: null,
        until: null,
        trading_days: true,
      },
      options: { web_search: true, trading_enabled: false },
      ai_runs_per_day: 24,
    })
    await waitFor(() => expect(screen.queryByRole('form')).toBeNull())
  })

  it('offers trading on its own only to a scheduled routine that may offer orders', async () => {
    renderPage('builtin')
    expect(await screen.findByText(/Tasks Desk does on a schedule/)).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Add a routine' }))
    const form = screen.getByRole('form', { name: 'New routine' })
    const alone = () => within(form).queryByRole('switch', { name: 'May trade on its own' })
    expect(alone()).toBeNull()

    await userEvent.type(within(form).getByLabelText('Name'), 'Open buy')
    await userEvent.type(within(form).getByLabelText('What to do each run'), 'Buy SBIN')
    await userEvent.click(within(form).getByRole('switch', { name: 'May offer orders' }))
    await userEvent.click(alone() as HTMLElement)
    expect(within(form).getByText('Run now still asks you to approve each one')).toBeInTheDocument()
    await userEvent.click(within(form).getByRole('button', { name: 'From a webhook' }))
    expect(alone()).toBeNull()
    await userEvent.click(within(form).getByRole('button', { name: 'On a schedule' }))
    await userEvent.click(within(form).getByRole('button', { name: 'Add routine' }))

    await waitFor(() => expect(server.created).toHaveLength(1))
    expect(server.created[0][1].options).toEqual({
      web_search: true,
      trading_enabled: true,
      may_trade: true,
    })
  })

  it('says in the list which routine trades on its own', async () => {
    server.routines = [
      routine(3, { options: { web_search: true, trading_enabled: true, may_trade: true } }),
    ]
    renderPage()

    expect(
      await screen.findByText('Weekdays at 09:20 IST, on trading days. Trades on its own')
    ).toBeInTheDocument()
  })

  it("keeps the form open with the server's reason when it refuses", async () => {
    server.refuse = 'That time has passed: choose one ahead.'
    renderPage()

    await userEvent.click(await screen.findByRole('button', { name: 'Add a routine' }))
    const form = screen.getByRole('form', { name: 'New routine' })
    await userEvent.type(within(form).getByLabelText('Name'), 'Once')
    await userEvent.type(within(form).getByLabelText('What to do each run'), 'Look')
    await userEvent.click(within(form).getByRole('button', { name: 'Once' }))
    await userEvent.click(within(form).getByRole('button', { name: 'Add routine' }))

    expect(await within(form).findByRole('alert')).toHaveTextContent(
      'That time has passed: choose one ahead.'
    )
    expect(within(form).queryByRole('button', { name: 'Sat' })).toBeNull()
  })

  it('adds a webhook routine and shows its address only this once', async () => {
    server.routines = [webhookRoutine({ id: 9 })]
    renderPage()

    await userEvent.click(await screen.findByRole('button', { name: 'Add a routine' }))
    const form = screen.getByRole('form', { name: 'New routine' })
    await userEvent.type(within(form).getByLabelText('Name'), 'Alert desk')
    await userEvent.type(within(form).getByLabelText('What to do each run'), 'Read the alert')
    await userEvent.click(within(form).getByRole('button', { name: 'From a webhook' }))
    expect(within(form).queryByRole('button', { name: 'Daily' })).toBeNull()
    await userEvent.click(within(form).getByRole('button', { name: 'Add routine' }))

    await waitFor(() => expect(server.created).toHaveLength(1))
    expect(server.created[0][1]).toEqual({
      name: 'Alert desk',
      task: 'Read the alert',
      trigger: 'webhook',
      options: { web_search: true, trading_enabled: false },
      ai_runs_per_day: 24,
    })
    const address = await screen.findByRole('textbox', { name: 'Webhook address' })
    expect(address).toHaveValue('https://algo.example.com/agent/webhook/oaar_first')
    expect(screen.getByText(/shown only this once/)).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Done' }))

    expect(screen.queryByRole('textbox', { name: 'Webhook address' })).toBeNull()
  })

  it('replaces a webhook address only after asking, and shows the new one', async () => {
    server.routines = [webhookRoutine()]
    renderPage()

    const card = await screen.findByRole('article', { name: 'Alert desk' })
    expect(card).toHaveTextContent('When its webhook is called')
    expect(card).toHaveTextContent('Waiting for a call')
    expect(card).toHaveTextContent('Last: Ran, Mon 7 Dec, 09:20 IST, by its webhook')
    await userEvent.click(within(card).getByRole('button', { name: 'Replace address' }))
    expect(server.replaced).toEqual([])
    await userEvent.click(within(card).getByRole('button', { name: 'Replace' }))

    expect(await within(card).findByRole('textbox', { name: 'Webhook address' })).toHaveValue(
      'https://algo.example.com/agent/webhook/oaar_second'
    )
    expect(server.replaced).toEqual([2])
  })

  it('test-runs a webhook routine and turns it off from its switch', async () => {
    server.routines = [webhookRoutine()]
    const { onOpenChat } = renderPage()

    await userEvent.click(await screen.findByRole('button', { name: 'Test run' }))
    await waitFor(() => expect(onOpenChat).toHaveBeenCalledWith(41))
    await userEvent.click(
      screen.getByRole('switch', { name: 'Run Alert desk when its webhook is called' })
    )

    await waitFor(() => expect(server.updated).toEqual([[2, { enabled: false }]]))
  })

  it('adds an event routine for one symbol', async () => {
    renderPage()

    await userEvent.click(await screen.findByRole('button', { name: 'Add a routine' }))
    const form = screen.getByRole('form', { name: 'New routine' })
    await userEvent.type(within(form).getByLabelText('Name'), 'Fills')
    await userEvent.type(within(form).getByLabelText('What to do each run'), 'Set a stop')
    await userEvent.click(within(form).getByRole('button', { name: 'On an event' }))
    await userEvent.selectOptions(within(form).getByLabelText('When'), 'order_filled')
    await userEvent.type(within(form).getByLabelText('Only for this symbol'), 'sbin')
    await userEvent.click(within(form).getByRole('button', { name: 'Add routine' }))

    await waitFor(() => expect(server.created).toHaveLength(1))
    expect(server.created[0][1]).toMatchObject({
      trigger: 'event',
      event: { on: 'order_filled', symbol: 'SBIN' },
    })
    expect(server.created[0][1]).not.toHaveProperty('schedule')
  })

  it('says why a call was skipped', async () => {
    server.routines = [
      webhookRoutine({
        last_run: run({
          source: 'webhook',
          status: 'skipped',
          outcome: 'Skipped: the run before it was still answering.',
          conversation_id: null,
        }),
      }),
    ]
    renderPage()

    const card = await screen.findByRole('article', { name: 'Alert desk' })
    expect(card).toHaveTextContent('Last: Skipped, Mon 7 Dec, 09:20 IST, by its webhook')
    expect(card).toHaveTextContent('the run before it was still answering')
  })

  it('adds a routine typed in words, with a live preview of when it runs', async () => {
    renderPage()

    await userEvent.click(await screen.findByRole('button', { name: 'Add a routine' }))
    const form = screen.getByRole('form', { name: 'New routine' })
    await userEvent.type(within(form).getByLabelText('Name'), 'Tape')
    await userEvent.type(within(form).getByLabelText('What to do each run'), 'Read the tape')
    await userEvent.click(within(form).getByRole('button', { name: 'Custom' }))
    expect(within(form).queryByRole('button', { name: 'Sat' })).toBeNull()
    await userEvent.type(
      within(form).getByLabelText('When, in words or cron, IST'),
      'every minute from 9:15 to 15:30'
    )

    await waitFor(() =>
      expect(server.previewed.at(-1)).toEqual({
        text: 'every minute from 9:15 to 15:30',
        trading_days: true,
      })
    )
    const preview = await within(form).findByLabelText('When it runs')
    expect(preview).toHaveTextContent('Every minute from 09:15 to 15:30 IST, on trading days')
    expect(preview).toHaveTextContent('Next: Tue 8 Dec, 09:16 IST; Tue 8 Dec, 09:17 IST')
    expect(preview).toHaveTextContent(
      "Comes due up to 376 times a day, so after 24 AI runs a day the rest of that day's are skipped."
    )
    const limit = within(form).getByLabelText('AI runs a day, at most')
    await userEvent.clear(limit)
    await userEvent.type(limit, '400')
    expect(preview).toHaveTextContent('Comes due up to 376 times a day.')
    await userEvent.click(within(form).getByRole('button', { name: 'Add routine' }))

    await waitFor(() => expect(server.created).toHaveLength(1))
    expect(server.created[0][1]).toMatchObject({
      schedule: { text: 'every minute from 9:15 to 15:30', trading_days: true },
      ai_runs_per_day: 400,
    })
  })

  it('says what it reads when the words are not a schedule', async () => {
    server.previewRefuse = "That is not a schedule OpenAlgo reads: try 'every 15m'."
    renderPage()

    await userEvent.click(await screen.findByRole('button', { name: 'Add a routine' }))
    const form = screen.getByRole('form', { name: 'New routine' })
    await userEvent.click(within(form).getByRole('button', { name: 'Custom' }))
    await userEvent.type(within(form).getByLabelText('When, in words or cron, IST'), 'soon')

    expect(
      await within(form).findByText("That is not a schedule OpenAlgo reads: try 'every 15m'.")
    ).toBeInTheDocument()
  })

  it('opens a cron routine in words, with the runs it has left', async () => {
    server.routines = [
      routine(4, {
        schedule: {
          kind: 'cron',
          at: '',
          days: '',
          every_minutes: 0,
          until: '',
          trading_days: false,
          cron: '0 8 * * MON-FRI',
          repeat: 5,
        },
        described: 'Weekdays at 08:00 IST, stops after 5 runs',
        runs_left: 3,
      }),
    ]
    renderPage()

    const card = await screen.findByRole('article', { name: 'Open check' })
    expect(card).toHaveTextContent('Next: Tue 8 Dec, 09:20 IST, 3 runs left')
    await userEvent.click(within(card).getByRole('button', { name: 'Edit Open check' }))
    const form = screen.getByRole('form', { name: 'Edit Open check' })

    expect(within(form).getByRole('button', { name: 'Custom' })).toHaveAttribute(
      'aria-pressed',
      'true'
    )
    expect(within(form).getByLabelText('When, in words or cron, IST')).toHaveValue(
      '0 8 * * MON-FRI, 5 times'
    )
  })

  it('says when the daily limit on AI runs was reached and how many times in a row were skipped', async () => {
    server.routines = [
      routine(1, {
        ai_runs_today: 24,
        last_run: run({
          status: 'skipped',
          outcome: 'Skipped: it reached its limit of 24 AI runs for today.',
          conversation_id: null,
          times: 5,
          first_for: '2026-12-07T03:46:00+00:00',
        }),
      }),
    ]
    renderPage()

    const card = await screen.findByRole('article', { name: 'Open check' })
    expect(card).toHaveTextContent('Last: Skipped 5 times in a row, Mon 7 Dec, 09:20 IST')
    expect(card).toHaveTextContent(
      'Reached its limit of 24 AI runs today, so its other runs today are skipped.'
    )
  })

  it('deletes a routine only after asking', async () => {
    server.routines = [routine(1)]
    renderPage()

    await userEvent.click(await screen.findByRole('button', { name: 'Edit Open check' }))
    const form = screen.getByRole('form', { name: 'Edit Open check' })
    expect(within(form).getByLabelText('Name')).toHaveValue('Open check')
    await userEvent.click(within(form).getByRole('button', { name: 'Delete' }))
    expect(server.deleted).toEqual([])
    await userEvent.click(within(form).getByRole('button', { name: 'Delete' }))

    await waitFor(() => expect(server.deleted).toEqual([1]))
  })
})
