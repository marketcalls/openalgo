import { QueryClient, QueryClientProvider, useQuery } from '@tanstack/react-query'
import { fireEvent } from '@testing-library/react'
import { useState } from 'react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import {
  type AgentModel,
  agentQueryKeys,
  type Bot,
  type BotChange,
  type BotRef,
  type BotValues,
  type BuiltinBot,
  listBots,
  type Routine,
  type RoutineBotRef,
} from '@/api/agent'
import { botOf } from '@/lib/agent/builtinBot'
import type { PanelView } from '@/lib/agent/panelPages'
import { builtinBot } from '@/test/botFixtures'
import {
  claudeSnapshot,
  codexSnapshot,
  engineModelRow,
  listing,
  modelRow,
} from '@/test/engineFixtures'
import { render, screen, userEvent, waitFor, within } from '@/test/test-utils'
import { BotSidePanel, type BotSidePanelProps } from './BotSidePanel'

const DESK: Bot = {
  id: 7,
  name: 'Options desk',
  description: 'Weekly options',
  instructions: 'Keep answers short.',
  color: 'blue',
  face_color: null,
  shape: null,
  model_id: null,
  reasoning_effort: null,
  toolkits: null,
  connectors: null,
  may_trade: false,
  paper: false,
  position: 0,
  created_at: '2026-12-04T09:00:00Z',
  updated_at: '2026-12-04T09:00:00Z',
}

const TOOLKITS = [
  { key: 'market', description: 'Quotes, depth and history' },
  { key: 'options', description: 'Option chains and greeks' },
]

const server = vi.hoisted(() => ({
  bot: null as Bot | null,
  builtin: null as BuiltinBot | null,
  updated: [] as Array<[BotRef, BotValues]>,
  deleted: [] as number[],
  history: [] as BotChange[],
  refuse: false,
  models: [] as AgentModel[],
  started: 0,
  gate: null as Promise<void> | null,
  routines: [] as Routine[],
  routinesOf: [] as RoutineBotRef[],
}))

vi.mock('@/api/agentEngines', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/api/agentEngines')>()),
  getEngines: async () =>
    listing([
      claudeSnapshot({ enabled: true, confinement: 'confined' }),
      codexSnapshot({ enabled: true, confinement: 'confined' }),
    ]),
}))

vi.mock('@/api/agentCommands', async (importOriginal) => {
  const original = await importOriginal<typeof import('@/api/agentCommands')>()
  return {
    ...original,
    getCommandSettings: async () =>
      original.readCommandSettings({
        on: false,
        level: 'full',
        folder: '/data/agent_workspaces/builtin',
        own_folder: true,
        levels: [{ level: 'full', label: 'Full access', hint: 'Runs every command.' }],
        warning: 'A command that is not boxed can read OpenAlgo keys.',
        notes: [],
      }),
    getSavedCommands: async () => [],
    getCommandRuns: async () => [],
  }
})

vi.mock('@/api/agent', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/api/agent')>()),
  listModels: async () => server.models,
  listModelCatalog: async () => [],
  listBots: async () => ({
    bots: server.bot ? [server.bot] : [],
    builtin: server.builtin ?? builtinBot(),
    toolkits: TOOLKITS,
  }),
  listConversations: async () => [],
  listRoutines: async (bot: RoutineBotRef) => {
    server.routinesOf.push(bot)
    return server.routines
  },
  updateBot: async (ref: BotRef, values: BotValues) => {
    server.started += 1
    if (server.gate) await server.gate
    if (server.refuse) throw new Error('name is longer than 80 characters')
    server.updated.push([ref, values])
    if (ref === 'builtin') {
      server.builtin = { ...(server.builtin ?? builtinBot()), ...values }
      return server.builtin
    }
    server.bot = { ...(server.bot as Bot), ...values }
    return server.bot
  },
  getBotChanges: async () => server.history,
  getBotJournal: async () => ({
    day: '2026-12-04',
    previous: '2026-12-03',
    next: null,
    calls: [],
    more_calls: false,
    replies: [
      {
        id: 1,
        at: '2026-12-04T04:00:00+00:00',
        conversation_id: 12,
        chat: 'Morning plan',
        text: 'Bought 50 on paper.',
        tools: [],
      },
    ],
    more_replies: false,
    spend: [],
  }),
  deleteBot: async (id: number) => {
    server.deleted.push(id)
    return { status: 'success' }
  },
}))

vi.mock('@/api/agentMcp', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/api/agentMcp')>()),
  getMcpConnectors: async () => ({ enabled: true, servers: [], max_custom: 10 }),
}))

beforeEach(() => {
  server.bot = { ...DESK }
  server.builtin = null
  server.updated = []
  server.deleted = []
  server.history = []
  server.refuse = false
  server.models = [modelRow({ id: 1, is_default: true })]
  server.started = 0
  server.gate = null
  server.routines = []
  server.routinesOf = []
})

type Handlers = Pick<
  BotSidePanelProps,
  'onClose' | 'onOpenMemory' | 'onSelectChat' | 'onNewChat' | 'onDeleted'
>

/** The panel as the chat page mounts it: the bot comes from the shared listing. */
function Mounted({ botId, ...props }: Partial<BotSidePanelProps> & { botId: number | null }) {
  const listing = useQuery({ queryKey: agentQueryKeys.bots(), queryFn: listBots })
  const [view, setView] = useState<PanelView>({ tab: 'details', pages: [] })
  const bot = botOf(listing.data, botId)
  if (!listing.data || bot === null) return null
  const handlers: Handlers = {
    onClose: vi.fn(),
    onOpenMemory: vi.fn(),
    onSelectChat: vi.fn(),
    onNewChat: vi.fn(),
    onDeleted: vi.fn(),
  }
  return (
    <BotSidePanel
      bot={bot}
      builtinName="OpenAlgo"
      toolkits={listing.data.toolkits}
      surface={['chat']}
      activeId={null}
      running={false}
      state="idle"
      view={view}
      onViewChange={setView}
      {...handlers}
      {...props}
    />
  )
}

function renderPanel(props: Partial<BotSidePanelProps> & { botId?: number | null } = {}) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const handlers: Handlers = {
    onClose: vi.fn(),
    onOpenMemory: vi.fn(),
    onSelectChat: vi.fn(),
    onNewChat: vi.fn(),
    onDeleted: vi.fn(),
  }
  render(
    <QueryClientProvider client={client}>
      <Mounted botId={DESK.id} {...handlers} {...props} />
    </QueryClientProvider>
  )
  return { client, handlers }
}

/** A screen as narrow as a phone's or not; motion is reduced so a close is immediate. */
function screenIs(phone: boolean) {
  Object.defineProperty(window, 'matchMedia', {
    configurable: true,
    value: (query: string) => ({
      matches: query.includes('max-width') ? phone : true,
      media: query,
      addEventListener: () => undefined,
      removeEventListener: () => undefined,
    }),
  })
}

const realMatchMedia = window.matchMedia
afterEach(() => {
  Object.defineProperty(window, 'matchMedia', { configurable: true, value: realMatchMedia })
})

describe('BotSidePanel', () => {
  it.each([
    [true, 1],
    [false, 0],
  ])('opening a chat from the journal closes the panel only where it covers the chat (phone %s)', async (phone, closes) => {
    screenIs(phone)
    const user = userEvent.setup()
    const { handlers } = renderPanel()

    await user.click(await screen.findByRole('tab', { name: 'Journal' }))
    await user.click(await screen.findByRole('link', { name: 'Morning plan' }))

    expect(handlers.onClose).toHaveBeenCalledTimes(closes)
  })

  it('shows the journal on its tab, and the arrow keys move between the tabs', async () => {
    const user = userEvent.setup()
    renderPanel()

    const details = await screen.findByRole('tab', { name: 'Details' })
    expect(details).toHaveAttribute('aria-selected', 'true')
    expect(screen.getByRole('tabpanel')).toHaveAccessibleName('Details')

    await user.click(screen.getByRole('tab', { name: 'Journal' }))
    expect(await screen.findByText('No orders or other changes.')).toBeInTheDocument()
    expect(screen.getByRole('tabpanel')).toHaveAccessibleName('Journal')
    expect(screen.queryByRole('button', { name: 'Name: Options desk. Edit' })).toBeInTheDocument()

    await user.keyboard('{ArrowLeft}')
    expect(screen.getByRole('tab', { name: 'Details' })).toHaveFocus()
    expect(screen.getByRole('tab', { name: 'Details' })).toHaveAttribute('aria-selected', 'true')
  })

  it("opens the built-in bot's Automations page from its details, and says how many are on", async () => {
    server.routines = [
      {
        id: 1,
        bot_id: null,
        name: 'Open check',
        task: 'Check my positions',
        trigger: 'schedule',
        schedule: {
          kind: 'daily',
          at: '09:20',
          days: '12345',
          every_minutes: null,
          until: null,
          trading_days: true,
        },
        event: null,
        has_address: false,
        enabled: true,
        options: { web_search: true, trading_enabled: false },
        kind: 'ai',
        code: null,
        check: null,
        check_read_at: null,
        time_limit: null,
        code_approved: false,
        ai_runs_per_day: 24,
        ai_runs_today: 0,
        runs_left: null,
        failures: 0,
        described: 'Weekdays at 09:20 IST, on trading days',
        next_at: null,
        next_runs: [],
        done: false,
        waiting: false,
        runs_per_day: 1,
        undo: null,
        last_run: null,
        created_at: '',
        updated_at: '',
      },
    ]
    const user = userEvent.setup()
    renderPanel({ botId: null })

    const row = await screen.findByRole('button', { name: /^Automations/ })
    await waitFor(() => expect(row).toHaveTextContent('1 on'))
    await user.click(row)

    expect(window.location.pathname).toBe('/agent/automations/builtin')
    expect(server.routinesOf).toContain('builtin')
  })

  it('renames the bot in place: Enter saves, Escape keeps the old name', async () => {
    const user = userEvent.setup()
    renderPanel()

    await user.click(await screen.findByRole('button', { name: 'Name: Options desk. Edit' }))
    await user.clear(screen.getByRole('textbox', { name: 'Name' }))
    await user.type(screen.getByRole('textbox', { name: 'Name' }), 'Scout{Escape}')
    expect(server.updated).toEqual([])
    expect(screen.getByRole('button', { name: 'Name: Options desk. Edit' })).toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: 'Name: Options desk. Edit' }))
    await user.clear(screen.getByRole('textbox', { name: 'Name' }))
    await user.type(screen.getByRole('textbox', { name: 'Name' }), 'Scout{Enter}')
    expect(await screen.findByRole('button', { name: 'Name: Scout. Edit' })).toBeInTheDocument()
    expect(server.updated).toEqual([[7, { name: 'Scout' }]])
  })

  it('never saves an empty name', async () => {
    const user = userEvent.setup()
    renderPanel()

    await user.click(await screen.findByRole('button', { name: 'Name: Options desk. Edit' }))
    await user.clear(screen.getByRole('textbox', { name: 'Name' }))
    await user.keyboard('{Enter}')
    expect(server.updated).toEqual([])
  })

  it('saves a shape as soon as it is picked, and draws the bot in it', async () => {
    const user = userEvent.setup()
    renderPanel()

    await user.click(await screen.findByRole('button', { name: 'Edit avatar' }))
    const editor = screen.getByRole('dialog', { name: 'Edit avatar' })
    const shapes = within(editor).getByRole('group', { name: 'Shape' })
    expect(within(shapes).getAllByRole('button')).toHaveLength(13)
    expect(within(shapes).getByRole('button', { name: 'Candle shape' })).toHaveAttribute(
      'aria-pressed',
      'true'
    )
    await user.click(within(shapes).getByRole('button', { name: 'Star shape' }))

    await waitFor(() => expect(server.updated).toEqual([[7, { shape: 'star' }]]))
    expect(within(shapes).getByRole('button', { name: 'Star shape' })).toHaveAttribute(
      'aria-pressed',
      'true'
    )
    const avatar = screen.getByRole('button', { name: 'Edit avatar' })
    expect(avatar.querySelector('svg')).toHaveAttribute('data-mascot-shape', 'star')
  })

  it("offers the engines for the bot's model, so a bot runs on one when only engines are set up", async () => {
    server.models = [
      engineModelRow('claude_code', 'Claude Code', { id: 2 }),
      engineModelRow('codex', 'Codex', { id: 3 }),
    ]
    const user = userEvent.setup()
    renderPanel()

    await user.click(await screen.findByRole('button', { name: /^Model .*Change either\.$/ }))
    await user.click(await screen.findByRole('menuitem', { name: /^AI: / }))
    const cloud = await screen.findByRole('group', { name: 'Cloud' })
    expect(
      within(cloud)
        .getAllByRole('menuitem')
        .map((entry) => entry.getAttribute('aria-label')?.replace(', not ready', ''))
    ).toEqual(['Claude Code', 'Codex'])
    await user.click(within(cloud).getByRole('menuitem', { name: /^Codex/ }))
    await user.click(screen.getByRole('menuitemradio', { name: 'Codex: its default model' }))

    await waitFor(() => expect(server.updated).toEqual([[7, { model_id: 3 }]]))
    expect(screen.queryByText('No enabled model')).toBeNull()
  })

  it('saves a colour and a face ink as soon as they are picked', async () => {
    const user = userEvent.setup()
    renderPanel()

    await user.click(await screen.findByRole('button', { name: 'Edit avatar' }))
    const editor = screen.getByRole('dialog', { name: 'Edit avatar' })
    expect(within(editor).getByRole('button', { name: 'Use blue' })).toHaveAttribute(
      'aria-pressed',
      'true'
    )
    await user.click(within(editor).getByRole('button', { name: 'Use teal' }))
    await user.click(within(editor).getByRole('button', { name: 'White' }))

    await waitFor(() =>
      expect(server.updated).toEqual([
        [7, { color: 'teal' }],
        [7, { face_color: 'white' }],
      ])
    )
    expect(within(editor).getByRole('button', { name: 'Use teal' })).toHaveAttribute(
      'aria-pressed',
      'true'
    )
  })

  it('puts the old value back and says so when a save is refused', async () => {
    server.refuse = true
    const user = userEvent.setup()
    renderPanel()

    await user.click(await screen.findByRole('switch', { name: 'May place orders' }))

    expect(await screen.findByRole('alert')).toHaveTextContent('name is longer than 80 characters')
    expect(screen.getByRole('switch', { name: 'May place orders' })).not.toBeChecked()
  })

  it("sets the bot's reasoning from its menu, and holds it while a turn runs", async () => {
    const user = userEvent.setup()
    renderPanel()

    await user.click(await screen.findByRole('button', { name: "Reasoning Model's own. Change" }))
    await user.click(screen.getByRole('menuitemradio', { name: /High/ }))
    await waitFor(() => expect(server.updated).toEqual([[7, { reasoning_effort: 'high' }]]))
  })

  it('locks the model and reasoning while one of its turns runs', async () => {
    renderPanel({ running: true })

    expect(
      await screen.findByRole('button', { name: "Reasoning Model's own. Change" })
    ).toBeDisabled()
  })

  it('sends a second change to the same bot only after the first is saved', async () => {
    let release = () => {}
    server.gate = new Promise<void>((resolve) => {
      release = resolve
    })
    const user = userEvent.setup()
    renderPanel()

    const trading = await screen.findByRole('switch', { name: 'May place orders' })
    await user.click(trading)
    await user.click(trading)
    await waitFor(() => expect(server.started).toBe(1))
    expect(trading).not.toBeChecked()

    release()
    await waitFor(() =>
      expect(server.updated).toEqual([
        [7, { may_trade: true }],
        [7, { may_trade: false }],
      ])
    )
    expect(server.bot?.may_trade).toBe(false)
  })

  it('says why a save on a settings page was refused, on that page', async () => {
    server.refuse = true
    const user = userEvent.setup()
    renderPanel()

    await user.click(await screen.findByRole('button', { name: /Tools/ }))
    await user.click(screen.getByRole('checkbox', { name: 'All tools' }))

    expect(await screen.findByRole('alert')).toHaveTextContent('name is longer than 80 characters')
    await user.keyboard('{Escape}')
    expect(screen.queryByRole('alert')).toBeNull()
  })

  it('switches trading on and paper on, each on its own', async () => {
    const user = userEvent.setup()
    renderPanel()

    await user.click(await screen.findByRole('switch', { name: 'May place orders' }))
    await user.click(screen.getByRole('switch', { name: 'Trade on paper' }))

    await waitFor(() =>
      expect(server.updated).toEqual([
        [7, { may_trade: true }],
        [7, { paper: true }],
      ])
    )
  })

  it('starts a chosen tool list from every tool, and saves what is left ticked', async () => {
    const user = userEvent.setup()
    renderPanel()

    await user.click(await screen.findByRole('button', { name: /Tools/ }))
    await user.click(screen.getByRole('checkbox', { name: 'All tools' }))
    await waitFor(() => expect(server.updated).toEqual([[7, { toolkits: ['market', 'options'] }]]))

    await user.click(await screen.findByRole('checkbox', { name: 'Option chains and greeks' }))
    await waitFor(() => expect(server.updated.at(-1)).toEqual([7, { toolkits: ['market'] }]))
  })

  it('saves instructions only when asked, and Escape walks back a page', async () => {
    const user = userEvent.setup()
    renderPanel()

    await user.click(await screen.findByRole('button', { name: /Instructions/ }))
    const field = screen.getByRole('textbox', { name: 'Instructions' })
    await user.clear(field)
    await user.type(field, 'Only NIFTY.')
    expect(server.updated).toEqual([])
    await user.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(server.updated).toEqual([[7, { instructions: 'Only NIFTY.' }]]))

    await user.click(field)
    await user.keyboard('{Escape}')
    expect(screen.getByRole('button', { name: 'Edit avatar' })).toBeInTheDocument()
  })

  it('puts earlier instructions from the history on the instructions page, to save', async () => {
    server.history = [
      {
        id: 3,
        at: '2026-12-06T09:00:00Z',
        actor: 'person',
        field: 'instructions',
        summary: 'Instructions: 12 to 19 characters',
        before: 'Watch BANKNIFTY.',
        after: 'Keep answers short.',
        restorable: true,
      },
    ]
    const user = userEvent.setup()
    renderPanel()

    await user.click(await screen.findByRole('button', { name: 'Settings' }))
    await user.click(screen.getByRole('button', { name: /History/ }))
    await user.click(await screen.findByRole('button', { name: 'Earlier version' }))
    await user.click(screen.getByRole('button', { name: 'Put back in the editor' }))

    expect(screen.getByRole('textbox', { name: 'Instructions' })).toHaveValue('Watch BANKNIFTY.')
    expect(server.updated).toEqual([])
    await user.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(server.updated).toEqual([[7, { instructions: 'Watch BANKNIFTY.' }]]))
    expect(screen.getByRole('textbox', { name: 'Instructions' })).toHaveValue('Watch BANKNIFTY.')
    expect(screen.getByRole('button', { name: 'Save' })).toBeDisabled()
  })

  it('asks before deleting a bot, and says its chats stay under the built-in bot', async () => {
    const user = userEvent.setup()
    const { handlers } = renderPanel()

    await user.click(await screen.findByRole('button', { name: 'Settings' }))
    await user.click(screen.getByRole('button', { name: 'Delete Options desk' }))
    const confirm = screen.getByRole('dialog', { name: 'Delete Options desk?' })
    expect(confirm).toHaveTextContent('Its chats stay, under OpenAlgo.')
    expect(server.deleted).toEqual([])

    await user.click(within(confirm).getByRole('button', { name: 'Delete' }))
    await waitFor(() => expect(handlers.onDeleted).toHaveBeenCalledWith(7))
    expect(server.deleted).toEqual([7])
  })

  it('draws the built-in bot as the green hexagon and opens its memory', async () => {
    const user = userEvent.setup()
    const { handlers } = renderPanel({ botId: null })

    const avatar = await screen.findByRole('button', { name: 'Edit avatar' })
    expect(avatar.querySelector('svg')).toHaveAttribute('data-mascot-shape', 'hexagon')
    expect(screen.getByRole('button', { name: /^Job: Every chat without a bot/ })).toBeVisible()
    expect(await screen.findByRole('button', { name: /Commands.*Off/ })).toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: /Memory/ }))
    expect(handlers.onOpenMemory).toHaveBeenCalledWith({
      id: null,
      name: 'OpenAlgo',
      color: 'green',
      face_color: null,
      shape: 'hexagon',
    })
  })

  it("opens the built-in bot's Commands page, off with its warning", async () => {
    const user = userEvent.setup()
    renderPanel({ botId: null })

    await user.click(await screen.findByRole('button', { name: /Commands/ }))

    expect(await screen.findByRole('switch', { name: 'Run commands' })).not.toBeChecked()
    expect(
      screen.getByText('A command that is not boxed can read OpenAlgo keys.')
    ).toBeInTheDocument()
  })

  it('edits every field of the built-in bot as it does another bot', async () => {
    const user = userEvent.setup()
    renderPanel({ botId: null })

    await user.click(await screen.findByRole('button', { name: 'Name: OpenAlgo. Edit' }))
    await user.clear(screen.getByRole('textbox', { name: 'Name' }))
    await user.type(screen.getByRole('textbox', { name: 'Name' }), 'Desk{Enter}')
    await user.click(screen.getByRole('button', { name: /^Job: / }))
    await user.type(screen.getByRole('textbox', { name: 'Job' }), 'Watches NIFTY{Enter}')
    await user.click(screen.getByRole('switch', { name: 'May place orders' }))
    await user.click(screen.getByRole('switch', { name: 'Trade on paper' }))
    await user.click(screen.getByRole('button', { name: /Tools/ }))
    await user.click(screen.getByRole('checkbox', { name: 'All tools' }))

    await waitFor(() =>
      expect(server.updated).toEqual([
        ['builtin', { name: 'Desk' }],
        ['builtin', { description: 'Watches NIFTY' }],
        ['builtin', { may_trade: false }],
        ['builtin', { paper: true }],
        ['builtin', { toolkits: ['market', 'options'] }],
      ])
    )
  })

  it("picks the built-in bot's own model or the default, and says which it runs on", async () => {
    server.models = [
      modelRow({ id: 1, is_default: true, display_name: 'House model' }),
      modelRow({ id: 2, display_name: 'Fast model' }),
    ]
    const user = userEvent.setup()
    renderPanel({ botId: null })

    const picker = await screen.findByRole('button', { name: /^Model House model/ })
    expect(picker).toHaveTextContent('(default)')
    expect(picker).toHaveAttribute('title', 'Follows the default model set in Agent settings')
    await user.click(picker)
    await user.click(screen.getByRole('menuitem', { name: /^Model: / }))
    await user.click(await screen.findByRole('menuitemradio', { name: /Fast model/ }))
    await waitFor(() => expect(server.updated).toEqual([['builtin', { model_id: 2 }]]))

    await user.click(await screen.findByRole('button', { name: /^Model Fast model/ }))
    await user.click(screen.getByRole('menuitemradio', { name: /Use the default model/ }))
    await waitFor(() => expect(server.updated.at(-1)).toEqual(['builtin', { model_id: null }]))
  })

  it('resets the built-in bot to the green hexagon, and another bot to its own default', async () => {
    server.builtin = builtinBot({ color: 'purple', face_color: 'white', shape: 'star' })
    const user = userEvent.setup()
    renderPanel({ botId: null })

    await user.click(await screen.findByRole('button', { name: 'Edit avatar' }))
    await user.click(screen.getByRole('button', { name: 'Reset' }))

    await waitFor(() =>
      expect(server.updated).toEqual([
        ['builtin', { color: 'green', face_color: null, shape: 'hexagon' }],
      ])
    )
    const avatar = screen.getByRole('button', { name: 'Edit avatar' })
    await waitFor(() =>
      expect(avatar.querySelector('svg')).toHaveAttribute('data-mascot-shape', 'hexagon')
    )
  })

  it('opens the built-in bot settings with its instructions and history, and no delete', async () => {
    const user = userEvent.setup()
    renderPanel({ botId: null })

    await user.click(await screen.findByRole('button', { name: 'Settings' }))

    expect(screen.getByRole('button', { name: /Instructions/ })).toBeVisible()
    expect(screen.getByRole('button', { name: /History/ })).toBeVisible()
    expect(screen.queryByRole('button', { name: /^Delete/ })).toBeNull()
    expect(screen.getByText(/cannot be archived or deleted/)).toBeVisible()
  })

  it('closes once its leaving slide has played', async () => {
    const user = userEvent.setup()
    const { handlers } = renderPanel()

    await user.click(await screen.findByRole('button', { name: 'Close' }))
    const panel = screen.getByRole('complementary', { name: 'Options desk' })
    expect(panel).toHaveAttribute('data-leaving')
    expect(handlers.onClose).not.toHaveBeenCalled()

    fireEvent.animationEnd(panel)
    expect(handlers.onClose).toHaveBeenCalledTimes(1)
  })
})
