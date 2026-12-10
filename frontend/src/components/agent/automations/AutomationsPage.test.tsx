import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type {
  Routine,
  RoutineBotRef,
  RoutineCalendarDay,
  RoutineRun,
  RoutineSchedule,
  RoutineScheduleWords,
  RoutineValues,
} from '@/api/agent'
import {
  EVERY_MARKET_MINUTE,
  routine,
  routineRun,
  WEEKDAYS_PREVIEW,
} from '@/test/automationFixtures'
import { renderWithQuery } from '@/test/queryRender'
import { AutomationsPage } from './AutomationsPage'

const server = vi.hoisted(() => ({
  routines: [] as Routine[],
  listRefuse: null as string | null,
  updated: [] as Array<[number, RoutineValues]>,
  updateRefuse: null as string | null,
  updateGate: null as Promise<void> | null,
  undone: [] as number[],
  undoRefuse: null as string | null,
  deleted: [] as number[],
  ran: [] as number[],
  calendars: [] as Array<[RoutineBotRef, string, number]>,
  calendar: [] as RoutineCalendarDay[],
  previewed: [] as Array<Partial<RoutineSchedule> | RoutineScheduleWords>,
}))

vi.mock('@/api/agent', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/api/agent')>()),
  listRoutines: async () => {
    if (server.listRefuse) throw new Error(server.listRefuse)
    return server.routines
  },
  updateRoutine: async (id: number, values: RoutineValues) => {
    if (server.updateRefuse) throw new Error(server.updateRefuse)
    server.updated.push([id, values])
    await server.updateGate
    return routine(id)
  },
  undoRoutineChange: async (id: number) => {
    if (server.undoRefuse) throw new Error(server.undoRefuse)
    server.undone.push(id)
    return routine(id)
  },
  deleteRoutine: async (id: number) => {
    server.deleted.push(id)
  },
  runRoutine: async (id: number): Promise<RoutineRun> => {
    server.ran.push(id)
    return routineRun({ routine_id: id, manual: true, source: 'manual', conversation_id: 41 })
  },
  listRoutineRuns: async (id: number) => [routineRun({ routine_id: id })],
  routineCalendar: async (bot: RoutineBotRef, start: string, days: number) => {
    server.calendars.push([bot, start, days])
    return server.calendar
  },
  previewSchedule: async (schedule: Partial<RoutineSchedule> | RoutineScheduleWords) => {
    server.previewed.push(schedule)
    return WEEKDAYS_PREVIEW
  },
}))

const BOTS = [
  { ref: 'builtin' as const, name: 'OpenAlgo' },
  { ref: 7, name: 'Options desk' },
]

function renderPage(onOpenChat = vi.fn()) {
  renderWithQuery(
    <AutomationsPage bot={7} bots={BOTS} onChangeBot={vi.fn()} onOpenChat={onOpenChat} />
  )
  return onOpenChat
}

beforeEach(() => {
  server.routines = []
  server.listRefuse = null
  server.updated = []
  server.updateRefuse = null
  server.updateGate = null
  server.undone = []
  server.undoRefuse = null
  server.deleted = []
  server.ran = []
  server.calendars = []
  server.calendar = []
  server.previewed = []
})

afterEach(() => {
  vi.useRealTimers()
})

describe('AutomationsPage', () => {
  it('lists each automation with its rule and state; a done one-time routine has no switch', async () => {
    server.routines = [
      routine(1),
      routine(2, {
        name: 'Expiry look',
        done: true,
        enabled: false,
        next_at: null,
        described: 'Once, at 09:00 IST on Mon 7 Dec 2026',
      }),
    ]
    renderPage()

    const list = await screen.findByRole('list', { name: 'Automations' })
    const [open, expiry] = within(list).getAllByRole('listitem')
    expect(open).toHaveTextContent('Weekdays at 09:20 IST, on trading days')
    expect(open).toHaveTextContent('On · next Tue 08 Dec 2026, 09:20')
    expect(
      within(open as HTMLElement).getByRole('switch', { name: 'Run Open check on its schedule' })
    ).toBeChecked()
    expect(expiry).toHaveTextContent('Done')
    expect(within(expiry as HTMLElement).queryByRole('switch')).toBeNull()
  })

  it('shows why the server refused a switch beside it', async () => {
    server.routines = [routine(1)]
    server.updateRefuse = 'Its time has passed. Edit it to pick a new time.'
    const user = userEvent.setup()
    renderPage()

    await user.click(await screen.findByRole('switch', { name: /Run Open check/ }))

    const row = screen.getAllByRole('listitem')[0] as HTMLElement
    expect(await within(row).findByRole('alert')).toHaveTextContent(
      'Its time has passed. Edit it to pick a new time.'
    )
  })

  it('opens a card with its rule, the next three runs and its AI runs today', async () => {
    server.routines = [routine(1, { ai_runs_today: 3 })]
    const user = userEvent.setup()
    renderPage()

    await user.click(await screen.findByRole('button', { name: 'Open Open check' }))

    const card = await screen.findByRole('dialog')
    const next = await within(card).findByRole('list', { name: 'Next runs' })
    expect(
      within(next)
        .getAllByRole('listitem')
        .map((item) => item.textContent)
    ).toEqual(['Tue 08 Dec 2026, 09:20', 'Wed 09 Dec 2026, 09:20', 'Thu 10 Dec 2026, 09:20'])
    expect(server.previewed).toEqual([])
    expect(card).toHaveTextContent('3 of 24 AI runs today')
  })

  it('shows a paused repeat that made all its runs the runs it would start if turned on', async () => {
    server.routines = [
      routine(1, {
        enabled: false,
        runs_left: 0,
        next_at: null,
        next_runs: ['2026-12-08T03:50:00+00:00', '2026-12-09T03:50:00+00:00'],
      }),
    ]
    const user = userEvent.setup()
    renderPage()

    await user.click(await screen.findByRole('button', { name: 'Open Open check' }))

    const card = await screen.findByRole('dialog')
    expect(within(card).getByRole('heading', { name: 'Next runs if turned on' })).toBeVisible()
    expect(
      within(within(card).getByRole('list', { name: 'Next runs' }))
        .getAllByRole('listitem')
        .map((item) => item.textContent)
    ).toEqual(['Tue 08 Dec 2026, 09:20', 'Wed 09 Dec 2026, 09:20'])
  })

  it('shows a one-time routine still waiting to start with its switch and Pause', async () => {
    server.routines = [
      routine(1, {
        name: 'Expiry plan',
        waiting: true,
        next_at: null,
        next_runs: [],
        described: 'Once, at 09:00 IST on Mon 7 Dec 2026',
      }),
    ]
    const user = userEvent.setup()
    renderPage()

    const row = (await screen.findAllByRole('listitem'))[0] as HTMLElement
    expect(row).toHaveTextContent('Waiting to start')
    expect(within(row).getByRole('switch')).toBeChecked()
    await user.click(within(row).getByRole('button', { name: 'Open Expiry plan' }))
    const card = await screen.findByRole('dialog')
    expect(card).toHaveTextContent('It keeps trying until 12 hours after its time')
    await user.click(within(card).getByRole('button', { name: 'Pause' }))

    await waitFor(() => expect(server.updated).toEqual([[1, { enabled: false }]]))
  })

  it('holds each switch as asked until its own change lands, and never sends one twice', async () => {
    server.routines = [routine(1), routine(2, { name: 'Close check' })]
    let release = () => {}
    server.updateGate = new Promise<void>((resolve) => {
      release = resolve
    })
    const user = userEvent.setup()
    renderPage()
    const first = await screen.findByRole('switch', { name: 'Run Open check on its schedule' })
    const second = screen.getByRole('switch', { name: 'Run Close check on its schedule' })

    await user.click(first)
    await user.click(second)
    await user.click(first)

    expect(first).not.toBeChecked()
    expect(second).not.toBeChecked()
    expect(first).toBeDisabled()
    expect(server.updated).toEqual([
      [1, { enabled: false }],
      [2, { enabled: false }],
    ])
    release()
    await waitFor(() => expect(first).toBeEnabled())
  })

  it('keeps Pause off while its change is on its way', async () => {
    server.routines = [routine(1)]
    let release = () => {}
    server.updateGate = new Promise<void>((resolve) => {
      release = resolve
    })
    const user = userEvent.setup()
    renderPage()
    await user.click(await screen.findByRole('button', { name: 'Open Open check' }))
    const card = await screen.findByRole('dialog')

    await user.click(within(card).getByRole('button', { name: 'Pause' }))

    const resume = within(card).getByRole('button', { name: 'Resume' })
    expect(resume).toBeDisabled()
    await user.click(resume)
    expect(server.updated).toEqual([[1, { enabled: false }]])
    release()
    await waitFor(() => expect(within(card).getByRole('button', { name: 'Pause' })).toBeEnabled())
  })

  it('says a routine reached its AI run limit today', async () => {
    server.routines = [routine(1, { ai_runs_today: 24 })]
    const user = userEvent.setup()
    renderPage()

    await user.click(await screen.findByRole('button', { name: 'Open Open check' }))

    expect(await screen.findByRole('dialog')).toHaveTextContent(
      'It reached its limit today, so its other runs today are skipped.'
    )
  })

  it('pauses, undoes and runs from the card, and says why an undo was refused', async () => {
    server.routines = [routine(1, { undo: ['schedule'] })]
    const user = userEvent.setup()
    renderPage()
    await user.click(await screen.findByRole('button', { name: 'Open Open check' }))
    const card = await screen.findByRole('dialog')

    await user.click(within(card).getByRole('button', { name: 'Pause' }))
    await waitFor(() => expect(server.updated).toEqual([[1, { enabled: false }]]))
    await user.click(within(card).getByRole('button', { name: 'Undo' }))
    await waitFor(() => expect(server.undone).toEqual([1]))
    await user.click(within(card).getByRole('button', { name: 'Run now' }))
    await waitFor(() => expect(server.ran).toEqual([1]))

    server.undoRefuse = "It changed since, so it can't be undone here."
    await user.click(within(card).getByRole('button', { name: 'Undo' }))
    expect(await within(card).findByRole('alert')).toHaveTextContent(
      "It changed since, so it can't be undone here."
    )
  })

  it('has nothing to undo after a change made elsewhere', async () => {
    server.routines = [routine(1)]
    const user = userEvent.setup()
    renderPage()

    await user.click(await screen.findByRole('button', { name: 'Open Open check' }))

    expect(
      within(await screen.findByRole('dialog')).getByRole('button', { name: 'Undo' })
    ).toBeDisabled()
  })

  it('deletes only after it is confirmed', async () => {
    server.routines = [routine(1)]
    const user = userEvent.setup()
    renderPage()
    await user.click(await screen.findByRole('button', { name: 'Open Open check' }))

    await user.click(
      within(await screen.findByRole('dialog')).getByRole('button', { name: 'Delete' })
    )
    const confirm = await screen.findByRole('alertdialog')
    expect(server.deleted).toEqual([])
    await user.click(within(confirm).getByRole('button', { name: 'Delete' }))

    await waitFor(() => expect(server.deleted).toEqual([1]))
  })

  it('opens the chat of a recent run', async () => {
    server.routines = [routine(1)]
    const user = userEvent.setup()
    const onOpenChat = renderPage()
    await user.click(await screen.findByRole('button', { name: 'Open Open check' }))

    await user.click(
      await within(await screen.findByRole('dialog')).findByRole('button', { name: 'Open chat' })
    )

    expect(onOpenChat).toHaveBeenCalledWith(40)
  })

  it('warns of a schedule that comes due more often than its limit, and opens its editor', async () => {
    server.routines = [
      routine(1, {
        name: 'Tape',
        runs_per_day: EVERY_MARKET_MINUTE.runs_per_day,
        described: EVERY_MARKET_MINUTE.described,
      }),
    ]
    const user = userEvent.setup()
    renderPage()

    const limits = await screen.findByRole('region', { name: 'Limits' })
    expect(limits).toHaveTextContent(
      'Tape comes due up to 376 times a day, more than its limit of 24 AI runs a day, so runs past the limit are skipped.'
    )
    expect(within(limits).queryByRole('button', { name: /Raise/ })).toBeNull()
    await user.click(within(limits).getByRole('button', { name: 'Edit Tape' }))

    const editor = await screen.findByRole('dialog', { name: 'Edit Tape' })
    expect(within(editor).getByLabelText('AI runs a day, at most')).toHaveValue(24)
    expect(server.updated).toEqual([])
  })

  it('invites a first automation when there is none', async () => {
    renderPage()

    expect(await screen.findByText('No automations yet')).toBeInTheDocument()
    expect(screen.getAllByRole('button', { name: 'New automation' })).toHaveLength(1)
  })

  it('says why the list could not be read, and reads it again', async () => {
    server.listRefuse = 'Could not read the automations'
    const user = userEvent.setup()
    renderPage()

    expect(await screen.findByRole('alert')).toHaveTextContent('Could not read the automations')
    server.listRefuse = null
    server.routines = [routine(1)]
    await user.click(screen.getByRole('button', { name: 'Retry' }))

    expect(await screen.findByRole('list', { name: 'Automations' })).toBeInTheDocument()
  })

  it("shows the week's runs on the calendar, a busy day as one band", async () => {
    vi.useFakeTimers({ toFake: ['Date'] })
    vi.setSystemTime(new Date('2026-12-08T04:30:00Z'))
    server.routines = [routine(1), routine(2, { name: 'Tape', ai_runs_per_day: 1440 })]
    server.calendar = [
      {
        routine_id: 1,
        date: '2026-12-09',
        times: ['2026-12-09T03:50:00+00:00'],
        count: 1,
        last: '2026-12-09T03:50:00+00:00',
        skipped: 0,
        skipped_from: null,
        skipped_until: null,
      },
      {
        routine_id: 2,
        date: '2026-12-08',
        times: ['2026-12-08T04:31:00+00:00', '2026-12-08T04:32:00+00:00'],
        count: 330,
        last: '2026-12-08T10:00:00+00:00',
        skipped: 0,
        skipped_from: null,
        skipped_until: null,
      },
    ]
    const user = userEvent.setup()
    renderPage()

    await user.click(await screen.findByRole('tab', { name: 'Calendar' }))

    expect(
      await screen.findByRole('button', { name: 'Open check, Wed 9 Dec, 09:20' })
    ).toBeInTheDocument()
    expect(
      screen.getByRole('button', { name: 'Tape, Tue 8 Dec, 330 runs from 10:01 to 15:30' })
    ).toBeInTheDocument()
    expect(server.calendars).toEqual([[7, '2026-12-07', 7]])
    expect(screen.getByRole('heading', { name: '7 to 13 Dec 2026' })).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Next week' }))
    await waitFor(() => expect(server.calendars.at(-1)).toEqual([7, '2026-12-14', 7]))
  })

  it('stops paging at the last week the server shows', async () => {
    vi.useFakeTimers({ toFake: ['Date'] })
    vi.setSystemTime(new Date('2026-12-08T04:30:00Z'))
    server.routines = [routine(1)]
    const user = userEvent.setup()
    renderPage()
    await user.click(await screen.findByRole('tab', { name: 'Calendar' }))
    const next = screen.getByRole('button', { name: 'Next week' })

    for (let week = 0; week < 52; week += 1) await user.click(next)

    expect(screen.getByRole('heading', { name: '6 to 12 Dec 2027' })).toBeInTheDocument()
    expect(next).toBeDisabled()
  })

  it('draws the runs past the daily limit as skipped, apart from the runs that start', async () => {
    vi.useFakeTimers({ toFake: ['Date'] })
    vi.setSystemTime(new Date('2026-12-08T04:30:00Z'))
    server.routines = [routine(2, { name: 'Tape', ai_runs_today: 24 })]
    server.calendar = [
      {
        routine_id: 2,
        date: '2026-12-08',
        times: [],
        count: 0,
        last: null,
        skipped: 330,
        skipped_from: '2026-12-08T04:31:00+00:00',
        skipped_until: '2026-12-08T10:00:00+00:00',
      },
      {
        routine_id: 2,
        date: '2026-12-09',
        times: ['2026-12-09T03:45:00+00:00', '2026-12-09T03:46:00+00:00'],
        count: 2,
        last: '2026-12-09T03:46:00+00:00',
        skipped: 374,
        skipped_from: '2026-12-09T03:47:00+00:00',
        skipped_until: '2026-12-09T10:00:00+00:00',
      },
    ]
    const user = userEvent.setup()
    renderPage()

    await user.click(await screen.findByRole('tab', { name: 'Calendar' }))

    expect(
      await screen.findByRole('button', {
        name: 'Tape, Tue 8 Dec, 330 runs from 10:01 to 15:30, skipped: past its daily limit on AI runs',
      })
    ).toHaveTextContent('330 skipped, 10:01 to 15:30')
    expect(screen.getByRole('button', { name: 'Tape, Wed 9 Dec, 09:15' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Tape, Wed 9 Dec, 09:16' })).toBeInTheDocument()
    expect(
      screen.getByRole('button', {
        name: 'Tape, Wed 9 Dec, 374 runs from 09:17 to 15:30, skipped: past its daily limit on AI runs',
      })
    ).toBeInTheDocument()
    expect(
      screen.queryByRole('button', { name: /^Tape, \w+ \d+ \w+, \d+ runs from .* to [^,]*$/ })
    ).toBeNull()
  })
})
