import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { Routine, RoutineBotRef, RoutineRun, RoutineValues } from '@/api/agent'
import { renderWithQuery } from '@/test/queryRender'
import { RoutinesPage } from './RoutinesPage'

const server = vi.hoisted(() => ({
  routines: [] as Routine[],
  created: [] as Array<[RoutineBotRef, RoutineValues]>,
  updated: [] as Array<[number, RoutineValues]>,
  deleted: [] as number[],
  ran: [] as number[],
  refuse: null as string | null,
}))

vi.mock('@/api/agent', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/api/agent')>()),
  listRoutines: async () => server.routines,
  createRoutine: async (bot: RoutineBotRef, values: RoutineValues) => {
    if (server.refuse) throw new Error(server.refuse)
    server.created.push([bot, values])
    return routine(9, { name: values.name })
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
    return run({ routine_id: id, manual: true, conversation_id: 41 })
  },
}))

function run(values: Partial<RoutineRun> = {}): RoutineRun {
  return {
    id: 1,
    routine_id: 1,
    scheduled_for: '2026-12-07T03:50:00+00:00',
    status: 'started',
    manual: false,
    conversation_id: 40,
    outcome: null,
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
  server.refuse = null
})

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
      schedule: {
        kind: 'daily',
        at: '09:20',
        days: '12346',
        every_minutes: null,
        until: null,
        trading_days: true,
      },
      options: { web_search: true, trading_enabled: false },
    })
    await waitFor(() => expect(screen.queryByRole('form')).toBeNull())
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
