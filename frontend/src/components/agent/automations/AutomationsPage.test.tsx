import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type {
  AutomationSwitches,
  CheckBack,
  Routine,
  RoutineBotRef,
  RoutineCalendarDay,
  RoutineRun,
  RoutineSchedule,
  RoutineScheduleWords,
  RoutineScope,
  RoutineValues,
  Watch,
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
  /** Each scope's own listing when set; else every scope lists `routines`. */
  byScope: null as ((scope: RoutineScope) => Routine[]) | null,
  created: [] as Array<[RoutineBotRef, RoutineValues]>,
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
  switches: { paused_all: false, on: {} } as AutomationSwitches,
  botSwitched: [] as Array<[RoutineBotRef, boolean]>,
  pausedAll: [] as boolean[],
  watches: [] as Watch[],
  checkBacks: [] as CheckBack[],
  watchPaused: [] as Array<[number, boolean]>,
  checkBackPaused: [] as Array<[number, boolean]>,
  watchCancelled: [] as Array<[number, number]>,
}))

vi.mock('@/api/agent', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/api/agent')>()),
  listRoutines: async (scope: RoutineScope) => {
    if (server.listRefuse) throw new Error(server.listRefuse)
    return server.byScope ? server.byScope(scope) : server.routines
  },
  createRoutine: async (bot: RoutineBotRef, values: RoutineValues) => {
    server.created.push([bot, values])
    return routine(99, { bot_id: bot === 'builtin' ? null : bot })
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
  getAutomationSwitches: async () => server.switches,
  setBotAutomations: async (bot: RoutineBotRef, on: boolean) => {
    server.botSwitched.push([bot, on])
    server.switches = { ...server.switches, on: { ...server.switches.on, [String(bot)]: on } }
  },
  setAutomationsPaused: async (paused: boolean) => {
    server.pausedAll.push(paused)
    server.switches = { ...server.switches, paused_all: paused }
  },
  listBotWatches: async () => server.watches,
  listBotCheckBacks: async () => server.checkBacks,
  setWatchPaused: async (id: number, paused: boolean) => {
    server.watchPaused.push([id, paused])
    server.watches = server.watches.map((each) =>
      each.id === id ? { ...each, status: paused ? 'paused' : 'watching' } : each
    )
    return server.watches.find((each) => each.id === id)
  },
  setCheckBackPaused: async (id: number, paused: boolean) => {
    server.checkBackPaused.push([id, paused])
    server.checkBacks = server.checkBacks.map((each) =>
      each.id === id ? { ...each, status: paused ? 'paused' : 'pending' } : each
    )
    return server.checkBacks.find((each) => each.id === id)
  },
  cancelWatch: async (conversationId: number, id: number) => {
    server.watchCancelled.push([conversationId, id])
    server.watches = server.watches.filter((each) => each.id !== id)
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
  server.byScope = null
  server.created = []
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
  server.switches = { paused_all: false, on: {} }
  server.botSwitched = []
  server.pausedAll = []
  server.watches = []
  server.checkBacks = []
  server.watchPaused = []
  server.checkBackPaused = []
  server.watchCancelled = []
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
      await within(await screen.findByRole('dialog')).findByRole('button', {
        name: 'See run of Open check, Mon 07 Dec 2026, 09:20',
      })
    )

    expect(onOpenChat).toHaveBeenCalledWith(40)
  })

  it('opens the card of the routine its address names', async () => {
    server.routines = [routine(1), routine(2, { name: 'Close check' })]
    renderWithQuery(
      <AutomationsPage
        bot={7}
        bots={BOTS}
        openRoutine={2}
        onChangeBot={vi.fn()}
        onOpenChat={vi.fn()}
      />
    )

    expect(await screen.findByRole('dialog')).toHaveAccessibleName('Close check')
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

const EVERY_BOT = [
  { ref: 'builtin' as const, name: 'OpenAlgo' },
  { ref: 7, name: 'Options desk' },
  { ref: 9, name: 'mossbot' },
]

function renderScope(bot: RoutineScope, onChangeBot = vi.fn()) {
  renderWithQuery(
    <AutomationsPage bot={bot} bots={EVERY_BOT} onChangeBot={onChangeBot} onOpenChat={vi.fn()} />
  )
  return onChangeBot
}

describe('AutomationsPage for every bot', () => {
  it("groups every bot's automations under its name, in the bots' order, each group in list order", async () => {
    server.routines = [
      routine(1, { bot_id: 9, name: 'NHPC quote' }),
      routine(2, { bot_id: 7, name: 'Open check' }),
      routine(3, { bot_id: null, name: 'Close look' }),
      routine(4, { bot_id: 9, name: 'Gap watch' }),
    ]
    renderScope('all')

    const groups = await screen.findAllByRole('region', { name: /OpenAlgo|Options desk|mossbot/ })
    expect(groups.map((group) => group.getAttribute('aria-label'))).toEqual([
      'OpenAlgo',
      'Options desk',
      'mossbot',
    ])
    const moss = within(groups[2] as HTMLElement)
    expect(moss.getByRole('heading')).toHaveTextContent('mossbot2 automations')
    const rows = within(moss.getByRole('list', { name: "mossbot's automations" })).getAllByRole(
      'listitem'
    )
    expect(
      rows.map((row) => within(row).getByRole('button', { name: /^Open / }).textContent)
    ).toEqual(['Gap watch', 'NHPC quote'])
    expect(screen.getByText(/Or ask a bot in a chat/)).toBeInTheDocument()
  })

  it('says in its own row which run waits for a free slot, and how many wait ahead', async () => {
    server.routines = [
      routine(1, {
        bot_id: 9,
        name: 'NHPC quote',
        queued: { ahead: 1, line: 'Waiting for a free slot (1 ahead)' },
      }),
      routine(2, { bot_id: 7, name: 'Open check' }),
    ]
    renderScope('all')

    const moss = await screen.findByRole('list', { name: "mossbot's automations" })
    expect(within(moss).getByText('Waiting for a free slot (1 ahead)')).toBeInTheDocument()
    const desk = screen.getByRole('list', { name: "Options desk's automations" })
    expect(within(desk).queryByText(/Waiting for a free slot/)).toBeNull()
  })

  it('narrows to one bot from the list of bots, and back to every bot', async () => {
    server.routines = [routine(1, { bot_id: 9 })]
    const user = userEvent.setup()
    const onChangeBot = renderScope(9)
    await screen.findByRole('list', { name: 'Automations' })

    await user.click(screen.getByRole('combobox', { name: 'Bot' }))
    await user.click(await screen.findByRole('option', { name: 'All bots' }))
    expect(onChangeBot).toHaveBeenLastCalledWith('all')

    await user.click(screen.getByRole('combobox', { name: 'Bot' }))
    await user.click(await screen.findByRole('option', { name: 'Options desk' }))
    expect(onChangeBot).toHaveBeenLastCalledWith(7)
  })

  it('makes a new automation for the bot picked from every bot', async () => {
    server.routines = [routine(1, { bot_id: 7 })]
    const user = userEvent.setup()
    renderScope('all')

    await user.click(await screen.findByRole('button', { name: 'New automation' }))
    await user.click(await screen.findByRole('menuitem', { name: 'mossbot' }))

    expect(await screen.findByRole('dialog')).toHaveTextContent('mossbot')
  })

  it('says which other bots have automations when the bot shown has none, each opening its own', async () => {
    server.byScope = (scope) =>
      scope === 'all'
        ? [routine(1, { bot_id: 9 }), routine(2, { bot_id: null }), routine(3, { bot_id: null })]
        : []
    const user = userEvent.setup()
    const onChangeBot = renderScope(7)

    expect(await screen.findByText('No automations yet')).toBeInTheDocument()
    const others = await screen.findByRole('list', { name: "Other bots' automations" })
    expect(
      within(others)
        .getAllByRole('button')
        .map((link) => link.textContent)
    ).toEqual(['OpenAlgo has 2 automations', 'mossbot has 1 automation'])

    await user.click(within(others).getByRole('button', { name: 'mossbot has 1 automation' }))
    expect(onChangeBot).toHaveBeenCalledWith(9)
  })

  it('names no other bot when none has an automation', async () => {
    renderScope(7)

    expect(await screen.findByText('No automations yet')).toBeInTheDocument()
    await waitFor(() =>
      expect(screen.queryByRole('list', { name: "Other bots' automations" })).toBeNull()
    )
  })
})

describe("An automation's row menu", () => {
  async function openMenu(name = 'Open check') {
    const user = userEvent.setup()
    renderScope('all')
    await user.click(await screen.findByRole('button', { name: `Actions for ${name}` }))
    return user
  }

  it('deletes from the row only after it is confirmed', async () => {
    server.routines = [routine(1, { bot_id: 9 })]
    const user = await openMenu()

    await user.click(await screen.findByRole('menuitem', { name: 'Delete' }))
    const confirm = await screen.findByRole('alertdialog')
    expect(confirm).toHaveTextContent('Delete Open check?')
    expect(server.deleted).toEqual([])
    await user.click(within(confirm).getByRole('button', { name: 'Keep it' }))
    expect(server.deleted).toEqual([])

    await user.click(screen.getByRole('button', { name: 'Actions for Open check' }))
    await user.click(await screen.findByRole('menuitem', { name: 'Delete' }))
    await user.click(
      within(await screen.findByRole('alertdialog')).getByRole('button', { name: 'Delete' })
    )
    await waitFor(() => expect(server.deleted).toEqual([1]))
  })

  it('runs it now', async () => {
    server.routines = [routine(1)]
    const user = await openMenu()

    await user.click(await screen.findByRole('menuitem', { name: 'Run now' }))

    await waitFor(() => expect(server.ran).toEqual([1]))
  })

  it('pauses one that is on, and resumes one that is paused', async () => {
    server.routines = [routine(1), routine(2, { name: 'Late look', enabled: false })]
    const user = await openMenu()

    await user.click(await screen.findByRole('menuitem', { name: 'Pause' }))
    await waitFor(() => expect(server.updated).toEqual([[1, { enabled: false }]]))
    await user.click(screen.getByRole('button', { name: 'Actions for Late look' }))
    await user.click(await screen.findByRole('menuitem', { name: 'Resume' }))

    await waitFor(() => expect(server.updated).toContainEqual([2, { enabled: true }]))
  })

  it('opens its editor under its own bot', async () => {
    server.routines = [routine(1, { bot_id: 9, name: 'Tape' })]
    const user = await openMenu('Tape')

    await user.click(await screen.findByRole('menuitem', { name: 'Edit' }))

    expect(await screen.findByRole('dialog', { name: 'Edit Tape' })).toBeInTheDocument()
  })

  it('offers no pause on a one-time routine that is done', async () => {
    server.routines = [routine(1, { done: true, enabled: false, next_at: null })]
    await openMenu()

    expect(await screen.findByRole('menuitem', { name: 'Run now' })).toBeInTheDocument()
    expect(screen.queryByRole('menuitem', { name: /Pause|Resume/ })).toBeNull()
  })
})

function watch(id: number, values: Partial<Watch> = {}): Watch {
  return {
    id,
    conversation_id: 41,
    bot_id: 7,
    symbol: 'NIFTY',
    exchange: 'NSE_INDEX',
    condition: 'above',
    level: 24450,
    orderid: null,
    note: 'Check the straddle',
    status: 'watching',
    set_price: 24380,
    last_price: null,
    expires_at: '2026-12-14T04:30:00+00:00',
    created_at: '2026-12-07T04:30:00+00:00',
    ...values,
  }
}

function checkBack(id: number, values: Partial<CheckBack> = {}): CheckBack {
  return {
    id,
    conversation_id: 42,
    bot_id: 7,
    note: 'Has NIFTY held 24000?',
    due_at: '2026-12-07T05:00:00+00:00',
    status: 'pending',
    outcome: null,
    created_at: '2026-12-07T04:30:00+00:00',
    ...values,
  }
}

describe('Switching automations off', () => {
  it("turns a bot's automations off, and says none of them runs until it is back on", async () => {
    server.routines = [routine(1)]
    const user = userEvent.setup()
    renderPage()

    const on = await screen.findByRole('switch', { name: 'Options desk: Automations on' })
    expect(on).toBeChecked()
    await user.click(on)

    expect(server.botSwitched).toEqual([[7, false]])
    expect(
      await screen.findByText(
        /Options desk's automations are off, so none of its routines, check-backs or price watches runs/
      )
    ).toBeInTheDocument()
    expect(screen.getByRole('switch', { name: 'Options desk: Automations on' })).not.toBeChecked()
    expect(server.updated).toEqual([])
  })

  it('pauses every bot from All bots, says so, and resumes them', async () => {
    server.routines = [routine(1, { bot_id: 9 }), routine(2, { bot_id: null })]
    const user = userEvent.setup()
    renderScope('all')

    await user.click(await screen.findByRole('button', { name: 'Pause all' }))

    expect(server.pausedAll).toEqual([true])
    expect(
      await screen.findByText(
        /Pause all is on, so no routine, check-back or price watch of any bot runs/
      )
    ).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Resume all' }))
    expect(server.pausedAll).toEqual([true, false])
    await waitFor(() => expect(screen.queryByText(/Pause all is on/)).toBeNull())
  })

  it("gives each bot's group in All bots its own switch", async () => {
    server.routines = [routine(1, { bot_id: 9 }), routine(2, { bot_id: null })]
    server.switches = { paused_all: false, on: { builtin: true, '9': false } }
    const user = userEvent.setup()
    renderScope('all')

    const moss = await screen.findByRole('switch', { name: 'mossbot: Automations on' })
    expect(moss).not.toBeChecked()
    expect(screen.getByRole('switch', { name: 'OpenAlgo: Automations on' })).toBeChecked()
    await user.click(moss)

    expect(server.botSwitched).toEqual([[9, true]])
  })
})

describe('Watches and check-backs on the Automations page', () => {
  it('pauses a watch and resumes a check-back, each with its own switch', async () => {
    server.watches = [watch(3)]
    server.checkBacks = [checkBack(4, { status: 'paused' })]
    const user = userEvent.setup()
    renderPage()

    const list = await screen.findByRole('list', { name: 'Watches and check-backs' })
    const [watchRow, checkBackRow] = within(list).getAllByRole('listitem')
    expect(watchRow).toHaveTextContent('NIFTY at or above 24,450.00')
    expect(checkBackRow).toHaveTextContent('Paused: does not start, even once due at')
    const watching = within(watchRow as HTMLElement).getByRole('switch')
    expect(watching).toBeChecked()
    await user.click(watching)
    await user.click(within(checkBackRow as HTMLElement).getByRole('switch'))

    expect(server.watchPaused).toEqual([[3, true]])
    expect(server.checkBackPaused).toEqual([[4, false]])
    await waitFor(() =>
      expect(within(list).getAllByRole('listitem')[0]).toHaveTextContent(
        'Paused: not checked. Still ends at'
      )
    )
  })

  it('stops a watch and opens its chat', async () => {
    server.watches = [watch(3)]
    const onOpenChat = vi.fn()
    const user = userEvent.setup()
    renderPage(onOpenChat)

    await user.click(await screen.findByRole('button', { name: 'Open chat' }))
    await user.click(screen.getByRole('button', { name: 'Stop watching: Check the straddle' }))

    expect(onOpenChat).toHaveBeenCalledWith(41)
    expect(server.watchCancelled).toEqual([[41, 3]])
    await waitFor(() =>
      expect(screen.queryByRole('list', { name: 'Watches and check-backs' })).toBeNull()
    )
  })

  it("names each watch's bot when every bot shows", async () => {
    server.watches = [watch(3, { bot_id: null })]
    renderScope('all')

    expect(await screen.findByText('OpenAlgo: NIFTY at or above 24,450.00')).toBeInTheDocument()
  })
})
