/**
 * What the panel adds on top of the built-in bot's chat it reuses.
 *
 * The thread, the markdown, the tool timeline and the composer are the `/agent`
 * page's own machinery and are tested where they live. What is pinned here is
 * what is only true beside the chart: the context is read when the message is
 * sent, a chip fills the box without sending, the turn is the built-in bot's on
 * the chart surface with the Agent page's model choice, and the panel reopens
 * its own chats.
 */

import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import type { ReactElement } from 'react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import type {
  BotRef,
  BotValues,
  BuiltinBot,
  ChatMessage,
  CheckBack,
  ConversationDetail,
  InboxItem,
  InboxView,
} from '@/api/agent'
import type { EngineSnapshot } from '@/api/agentEngines'
import type { FollowUpPayload } from '@/api/agentFollowUps'
import { UNDO_FRESH_START } from '@/components/agent/CompactionNote'
import { COMPACT_CONTEXT, NO_READING } from '@/components/agent/ContextRing'
import { mascotFill } from '@/lib/agent/mascot/palette'
import { chartMarkersFrom } from '@/lib/trading/backtestMarkers'
import type { ChartContext } from '@/lib/trading/chartContract'
import { BACKTEST_SPEC } from '@/test/backtestFixtures'
import { builtinBot } from '@/test/botFixtures'
import { claudeSnapshot, listing } from '@/test/engineFixtures'
import { modelInMenu } from '@/test/modelMenu'
import { act, render, screen, userEvent, waitFor, within } from '@/test/test-utils'
import { AgentPanel } from './AgentPanel'

/** Every stream the panel opens, so the request body can be inspected. */
const streams: { path: string; body: Record<string, unknown> }[] = []

/** Frames the next turn will deliver, ahead of its done frame. */
let replies: unknown[] = []

/** Held open until a test settles it: the turn's frames wait on it. */
let answerHeld: Promise<void> | null = null

/** Whether each stream's signal was aborted when it ended. */
const aborted: boolean[] = []

vi.mock('@/lib/agent/stream', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/agent/stream')>()),
  streamAgentFrames: async (request: {
    path: string
    body: Record<string, unknown>
    signal?: AbortSignal
    onFrame: (frame: unknown) => void
  }) => {
    streams.push({ path: request.path, body: request.body })
    if (answerHeld !== null) await answerHeld
    aborted.push(request.signal?.aborted ?? false)
    for (const frame of replies) request.onFrame(frame)
    request.onFrame({ type: 'done', reason: 'stop' })
  },
}))

/** Whether this instance has a usable model, for the setup gate. */
let configured = true

/** The model a request with none named runs on; null when no model is the default. */
let defaultModelId: number | null = 1

/** Whether that default is an engine row. */
let defaultIsEngine = false

/** The operator's trading switch, as the config page stores it. */
let tradingOn = false

/** The panel's own chats, as the list route answers them. */
let recentChats: Array<Record<string, unknown>> = []

/** Every list request, so its parameters can be inspected. */
const listed: Array<Record<string, unknown>> = []

/** The engines the instance lists. */
let engines: EngineSnapshot[] = []

/** A panel conversation the server has stored, when a test sets one, and what waits on the trader. */
let stored: ConversationDetail | null = null
let inboxView: InboxView = { rows: [], count: 0 }
/** The check-backs every conversation lists; empty unless a test sets them. */
let checkBacks: CheckBack[] = []
/** Held open until a test settles it: every conversation read waits on it. */
let openHeld: Promise<void> | null = null

/** A conversation id the server no longer has. */
const GONE = 99

/** The built-in bot the panel runs, and every change saved to a bot. */
let builtin: BuiltinBot = builtinBot({ name: 'Ava' })
const saved: Array<[BotRef, BotValues]> = []

vi.mock('@/api/agent', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/api/agent')>()),
  getStatus: async () => ({
    configured,
    default_model_id: defaultModelId,
    default_is_engine: defaultIsEngine,
    model_count: 1,
  }),
  // The composer asks which model the turn will run on so it knows whether a
  // file may be attached, and the picker lists them.
  listModels: async () => models,
  listModelCatalog: async () => [],
  getSettings: async () => ({
    data: { trading_enabled: tradingOn },
    defaults: { trading_enabled: false },
  }),
  listBots: async () => ({ bots: [], builtin, toolkits: [] }),
  updateBot: async (ref: BotRef, values: BotValues) => {
    saved.push([ref, values])
    builtin = { ...builtin, ...values }
    return builtin
  },
  listRoutines: async () => [],
  listConversations: async (params: Record<string, unknown>) => {
    listed.push(params)
    return recentChats
  },
  getConversation: async (id: number) => {
    if (openHeld !== null) await openHeld
    if (id === GONE) throw new Error('Conversation not found')
    if (stored !== null) {
      if (stored.conversation.id !== id) throw new Error('Conversation not found')
      return stored
    }
    return levelsChat(id)
  },
  getInbox: async () => inboxView,
  listCheckBacks: async () => checkBacks,
  listReportChannels: async () => ['telegram'],
  listWatches: async () => [],
  listQueued: async () => [],
  compactConversation: async (conversationId: number, modelId: unknown) => {
    contextCalls.push(['compact', conversationId, modelId])
    return divider(conversationId, 'manual')
  },
  startFresh: async (conversationId: number) => {
    contextCalls.push(['fresh', conversationId, null])
    return divider(conversationId, 'fresh')
  },
  undoFreshStart: async (conversationId: number, messageId: number) => {
    contextCalls.push(['undo', conversationId, messageId])
  },
}))

/** Every compact and fresh start the panel asked for. */
const contextCalls: Array<[string, number, unknown]> = []

function divider(conversationId: number, by: string) {
  return {
    id: 90,
    conversation_id: conversationId,
    role: 'compaction',
    content: by === 'fresh' ? '' : 'Levels drawn on RELIANCE.',
    tools: [],
    notices: [{ type: 'compaction', by }],
    created_at: '2026-12-11T09:01:00Z',
  }
}

/** Every message sent while a turn ran, as the composer posted it. */
const followUps: { conversationId: number; payload: FollowUpPayload }[] = []

vi.mock('@/api/agentFollowUps', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/api/agentFollowUps')>()),
  sendFollowUp: async (conversationId: number, payload: FollowUpPayload) => {
    followUps.push({ conversationId, payload })
    return { data: null, queue: [], action: 'steer', held: null, started: false }
  },
}))

function levelsChat(id: number) {
  return {
    conversation: { ...chat(id, 'Levels on RELIANCE'), model_id: 2 },
    messages: [
      { id: 11, role: 'user', content: 'draw the levels', created_at: '2026-12-11T09:00:00Z' },
      {
        id: 12,
        role: 'assistant',
        content: 'Drawn four levels from the last year of candles.',
        created_at: '2026-12-11T09:00:05Z',
      },
    ],
  }
}

vi.mock('@/api/agentEngines', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/api/agentEngines')>()),
  getEngines: async () => listing(engines),
}))

function chat(id: number, title: string) {
  return {
    id,
    user_id: 'trader',
    title,
    surface: 'chat',
    agno_session_id: null,
    engine_kind: null,
    bot_id: null,
    model_id: null,
    opened_on: 'trading',
    running: false,
    created_at: '2026-12-11T09:00:00Z',
    updated_at: '2026-12-11T09:00:05Z',
  }
}

/** The registered models the picker offers; empty unless a test sets them. */
let models: Array<Record<string, unknown>> = []

function model(id: number, name: string, extra: Record<string, unknown> = {}) {
  return {
    id,
    provider_kind: 'openai',
    model_name: name,
    display_name: name,
    base_url: null,
    enabled: true,
    is_default: false,
    supports_reasoning: false,
    default_reasoning_effort: 'off',
    supports_vision: false,
    tools_unreliable: false,
    last_tested_at: null,
    last_test_ok: true,
    last_test_error: null,
    has_api_key: true,
    api_key_fingerprint: null,
    ...extra,
  }
}

function context(overrides: Partial<ChartContext> = {}): ChartContext {
  return {
    symbol: 'RELIANCE',
    exchange: 'NSE',
    interval: 'D',
    chart_type: 'candlestick',
    bars_loaded: 400,
    visible_bars: 180,
    visible_from: 1772916803,
    visible_to: 1788468803,
    last_price: 1302.5,
    indicators: [],
    drawings: [],
    agent_groups: [],
    ...overrides,
  }
}

function wrap(node: ReactElement) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(<QueryClientProvider client={client}>{node}</QueryClientProvider>)
}

function box(): HTMLTextAreaElement {
  return screen.getByLabelText('Message the agent') as HTMLTextAreaElement
}

beforeEach(() => {
  streams.length = 0
  replies = []
  configured = true
  defaultModelId = 1
  defaultIsEngine = false
  tradingOn = false
  models = []
  recentChats = []
  listed.length = 0
  engines = []
  stored = null
  inboxView = { rows: [], count: 0 }
  checkBacks = []
  openHeld = null
  answerHeld = null
  aborted.length = 0
  builtin = builtinBot({ name: 'Ava' })
  saved.length = 0
  followUps.length = 0
  contextCalls.length = 0
  localStorage.clear()
  sessionStorage.clear()
})

describe('AgentPanel chart commands', () => {
  it('hands a draw command straight to the terminal', async () => {
    const commands = [
      {
        op: 'draw',
        group: 'levels',
        shapes: [{ kind: 'level', price: 1271, tone: 'bullish', id: 'ai:levels:0' }],
      },
    ]
    replies = [{ type: 'chart_command', commands }]
    const onChartCommand = vi.fn()
    wrap(<AgentPanel getChartContext={() => context()} onChartCommand={onChartCommand} />)

    await userEvent.type(box(), 'draw the levels{Enter}')

    // Delivered as it came off the wire. What each op means is the terminal's
    // business, and chartContract.test.ts is where that is pinned.
    await waitFor(() => expect(onChartCommand).toHaveBeenCalledWith(commands))
  })
})

describe('AgentPanel chart context', () => {
  it('reads the chart at send time, not at mount', async () => {
    // The operator opens the panel on one instrument and then loads another
    // before asking anything. A context captured at mount would have the agent
    // analysing the chart they used to be looking at.
    let current = context({ symbol: 'RELIANCE', interval: 'D' })
    const getChartContext = vi.fn(() => current)
    wrap(<AgentPanel getChartContext={getChartContext} onChartCommand={vi.fn()} />)

    expect(getChartContext).not.toHaveBeenCalled()

    current = context({ symbol: 'INFY', interval: '15m' })
    await userEvent.type(box(), 'what is the trend{Enter}')

    await waitFor(() => expect(streams).toHaveLength(1))
    expect(streams[0].path).toBe('/chat/stream')
    expect(streams[0].body.chart_context).toMatchObject({ symbol: 'INFY', interval: '15m' })
  })

  it('runs on the chart surface and asks for no order tools while trading is off', async () => {
    wrap(<AgentPanel getChartContext={() => context()} onChartCommand={vi.fn()} />)
    await userEvent.type(box(), 'read this chart{Enter}')

    await waitFor(() => expect(streams).toHaveLength(1))
    expect(streams[0].body.surface).toBe('chart')
    // The operator's switch is off, so the panel does not even ask: the backend
    // then builds no order tool into the run's schema at all.
    expect(streams[0].body.trading_enabled).toBe(false)
  })

  it('asks for order tools when the operator has trading on', async () => {
    tradingOn = true
    wrap(<AgentPanel getChartContext={() => context()} onChartCommand={vi.fn()} />)
    await screen.findByText(/wait for your approval/)
    await userEvent.type(box(), 'buy 1 share of RELIANCE{Enter}')

    await waitFor(() => expect(streams).toHaveLength(1))
    expect(streams[0].body.surface).toBe('chart')
    expect(streams[0].body.trading_enabled).toBe(true)
  })

  it('shows the approval card when an order pauses the run', async () => {
    tradingOn = true
    replies = [
      {
        type: 'confirm',
        run_id: 'run-1',
        session_id: 'session-1',
        requirements: [
          {
            id: 'req-1',
            tool_call_id: 'call-1',
            tool_name: 'place_order',
            args: { symbol: 'RELIANCE', exchange: 'NSE', action: 'BUY', quantity: 1 },
            kind: 'confirmation',
          },
        ],
      },
    ]
    wrap(<AgentPanel getChartContext={() => context()} onChartCommand={vi.fn()} />)
    await screen.findByText(/wait for your approval/)
    await userEvent.type(box(), 'buy 1 share of RELIANCE{Enter}')

    expect(await screen.findByText('This turn is waiting for your approval.')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Approve' })).toBeEnabled()
    expect(screen.getByRole('button', { name: 'Reject' })).toBeEnabled()
  })

  it('refuses to approve an order whose details never arrived', async () => {
    tradingOn = true
    replies = [
      {
        type: 'confirm',
        run_id: 'run-1',
        session_id: 'session-1',
        requirements: [
          {
            id: 'req-1',
            tool_call_id: 'call-1',
            tool_name: 'place_order',
            args: {},
            missing: ['exchange', 'symbol'],
          },
        ],
      },
    ]
    wrap(<AgentPanel getChartContext={() => context()} onChartCommand={vi.fn()} />)
    await screen.findByText(/wait for your approval/)
    await userEvent.type(box(), 'buy RELIANCE{Enter}')

    expect(
      await screen.findByText(/details did not arrive \(exchange, symbol\)/)
    ).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Approve' })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Reject' })).toBeEnabled()
  })

  it('still approves a tool that takes no arguments at all', async () => {
    // cancel_all_orders and close_all_positions have no arguments, so empty
    // arguments are complete, not lost.
    tradingOn = true
    replies = [
      {
        type: 'confirm',
        run_id: 'run-1',
        session_id: 'session-1',
        requirements: [
          {
            id: 'req-1',
            tool_call_id: 'call-1',
            tool_name: 'cancel_all_orders',
            args: {},
            missing: [],
          },
        ],
      },
    ]
    wrap(<AgentPanel getChartContext={() => context()} onChartCommand={vi.fn()} />)
    await screen.findByText(/wait for your approval/)
    await userEvent.type(box(), 'cancel all my orders{Enter}')

    expect(await screen.findByText('This turn is waiting for your approval.')).toBeInTheDocument()
    expect(screen.queryByText(/details did not arrive/)).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Approve' })).toBeEnabled()
  })

  it('sends no context when nothing is charted', async () => {
    wrap(<AgentPanel getChartContext={() => null} onChartCommand={vi.fn()} />)
    await userEvent.type(box(), 'hello{Enter}')

    await waitFor(() => expect(streams).toHaveLength(1))
    expect(streams[0].body.chart_context).toBeUndefined()
  })
})

describe('AgentPanel suggestion chips', () => {
  it('fills the composer and sends nothing', async () => {
    wrap(<AgentPanel getChartContext={() => context()} onChartCommand={vi.fn()} />)

    await userEvent.click(screen.getByRole('button', { name: 'Analyse this chart' }))

    // The instrument comes from the live context, so the chip is about the
    // chart in front of the operator rather than a generic prompt.
    expect(box().value).toBe('Analyse the RELIANCE D chart: trend, structure and momentum.')
    expect(streams).toHaveLength(0)
    // Sending stays the operator's action, and theirs alone.
    expect(screen.getByRole('button', { name: 'Send the message' })).toBeEnabled()
  })

  it('keeps what the operator was already writing', async () => {
    wrap(<AgentPanel getChartContext={() => context()} onChartCommand={vi.fn()} />)

    await userEvent.type(box(), 'ignore the gap')
    await userEvent.click(screen.getByRole('button', { name: 'Candlestick patterns' }))

    expect(box().value).toBe(
      'ignore the gap\nIdentify the candlestick patterns on this chart and mark them.'
    )
    expect(streams).toHaveLength(0)
  })

  it('offers a chart-shaped starting point rather than a menu', () => {
    wrap(<AgentPanel getChartContext={() => context()} onChartCommand={vi.fn()} />)
    for (const label of [
      'Analyse this chart',
      'Draw demand and supply',
      'Candlestick patterns',
      'Read my drawings',
    ]) {
      expect(screen.getByRole('button', { name: label })).toBeInTheDocument()
    }
  })
})

/**
 * The composer's own controls, tested here rather than against `onSend`
 * because what matters is the request the server receives. The panel is the
 * cheapest place to see one: it already mounts the whole stream path.
 */
describe('AgentPanel composer controls', () => {
  it('withholds web search from the turn when the switch is off', async () => {
    wrap(<AgentPanel getChartContext={() => context()} onChartCommand={vi.fn()} />)

    await userEvent.click(screen.getByRole('button', { name: 'Add to this message' }))
    await userEvent.click(await screen.findByRole('menuitemcheckbox', { name: 'Web search' }))
    await userEvent.type(box(), 'what is the news on this{Enter}')

    await waitFor(() => expect(streams).toHaveLength(1))
    // Only the off case is transmitted. Absent means on, which is the default
    // the backend had before the switch existed.
    expect(streams[0].body.web_search).toBe(false)
  })

  it('leaves web search alone when the switch is untouched', async () => {
    wrap(<AgentPanel getChartContext={() => context()} onChartCommand={vi.fn()} />)
    await userEvent.type(box(), 'read this chart{Enter}')

    await waitFor(() => expect(streams).toHaveLength(1))
    expect(streams[0].body.web_search).toBeUndefined()
  })

  it('sends an attached file in the body the backend parses', async () => {
    wrap(<AgentPanel getChartContext={() => context()} onChartCommand={vi.fn()} />)

    await userEvent.upload(
      screen.getByLabelText('Choose files to attach'),
      new File(['symbol,qty\nRELIANCE,10\n'], 'book.csv', { type: 'text/csv' })
    )
    await screen.findByText('book.csv')
    await userEvent.type(box(), 'what is in this{Enter}')

    await waitFor(() => expect(streams).toHaveLength(1))
    const files = streams[0].body.attachments as { name: string; mime: string; data: string }[]
    expect(files).toHaveLength(1)
    expect(files[0].name).toBe('book.csv')
    expect(files[0].mime).toBe('text/csv')
    // A data URL, which is what the server's decoder accepts alongside bare
    // base64, and what FileReader produces without a re-encoding step.
    expect(files[0].data.startsWith('data:')).toBe(true)
    // The message still carries the question. A file is not one.
    expect(streams[0].body.message).toBe('what is in this')
  })

  it('offers the chart screenshot, because this surface has a chart', async () => {
    const capture = vi.fn().mockResolvedValue(null)
    wrap(
      <AgentPanel
        getChartContext={() => context()}
        onChartCommand={vi.fn()}
        onCaptureChart={capture}
      />
    )

    await userEvent.click(screen.getByRole('button', { name: 'Add to this message' }))
    expect(
      await screen.findByRole('menuitem', { name: 'Attach chart screenshot' })
    ).toBeInTheDocument()
  })
})

/**
 * The setup gate, which this panel shares with `/agent` rather than
 * reimplementing. A composer that takes a question an unconfigured instance
 * cannot answer is worse than one that explains itself.
 */
describe('AgentPanel setup gate', () => {
  it('asks for a model instead of a question when none is configured', async () => {
    configured = false
    wrap(<AgentPanel getChartContext={() => context()} onChartCommand={vi.fn()} />)

    expect(await screen.findByText('Set up your agent')).toBeInTheDocument()
    expect(screen.queryByLabelText('Message the agent')).not.toBeInTheDocument()
    expect(streams).toHaveLength(0)
  })

  it.each<[string, Partial<EngineSnapshot>, string]>([
    [
      'changed since its test',
      { enabled: true, changed_since_test: true },
      'Claude Code changed since its safety test. Run Test again in Agent settings.',
    ],
    [
      'is switched off',
      { confinement: 'confined', switched_off: true },
      'Claude Code is off. Run Test in Agent settings to use it in chats again.',
    ],
  ])("gives the Agent page's next step when the bot's engine %s", async (_why, state, said) => {
    configured = false
    defaultModelId = 5
    defaultIsEngine = true
    models = [
      model(5, 'claude_code/default', {
        provider_kind: 'engine',
        display_name: 'Claude Code: its default model',
        is_default: true,
      }),
    ]
    engines = [claudeSnapshot(state)]
    wrap(<AgentPanel getChartContext={() => context()} onChartCommand={vi.fn()} />)

    expect(await screen.findByText(said)).toBeVisible()
    expect(screen.getByRole('link', { name: /Configure the agent/ })).toHaveAttribute(
      'href',
      '/agent/config'
    )
    expect(screen.queryByLabelText('Message the agent')).not.toBeInTheDocument()
    expect(streams).toHaveLength(0)
  })

  it('answers on an engine that is the default', async () => {
    defaultModelId = 5
    defaultIsEngine = true
    models = [
      model(1, 'gpt-4.1'),
      model(5, 'claude_code/default', {
        provider_kind: 'engine',
        display_name: 'Claude Code: its default model',
        is_default: true,
      }),
    ]
    wrap(<AgentPanel getChartContext={() => context()} onChartCommand={vi.fn()} />)

    await userEvent.type(
      await screen.findByLabelText('Message the agent'),
      'read this chart{Enter}'
    )
    await waitFor(() => expect(streams).toHaveLength(1))
    // No model named: the server runs the bot's default, the engine.
    expect(streams[0].body).not.toHaveProperty('model_id')
    expect(screen.queryByText(/answer only in the Agent chat/)).toBeNull()
  })

  it('shows the composer once one is', async () => {
    wrap(<AgentPanel getChartContext={() => context()} onChartCommand={vi.fn()} />)

    await waitFor(() => expect(screen.getByLabelText('Message the agent')).toBeInTheDocument())
    expect(screen.queryByText('Set up your agent')).not.toBeInTheDocument()
  })
})

describe('AgentPanel is the built-in bot', () => {
  it("shows the bot's name, not a second assistant", async () => {
    wrap(<AgentPanel getChartContext={() => context()} onChartCommand={vi.fn()} />)

    expect(await screen.findByText('Ask Ava about this chart')).toBeInTheDocument()
    expect(screen.getByRole('complementary', { name: 'Agent' })).toHaveTextContent('Ava')
    expect(screen.queryByText('Assistant')).toBeNull()
  })

  it('runs a turn on the chart surface as the built-in bot, with the chart sent', async () => {
    wrap(<AgentPanel getChartContext={() => context()} onChartCommand={vi.fn()} />)
    await userEvent.type(box(), 'read this chart{Enter}')

    await waitFor(() => expect(streams).toHaveLength(1))
    expect(streams[0].body.surface).toBe('chart')
    expect(streams[0].body.chart_context).toMatchObject({ symbol: 'RELIANCE', exchange: 'NSE' })
    // The server runs a chart turn as the built-in bot; no other bot can be named.
    expect(streams[0].body).not.toHaveProperty('bot_id')
  })
})

describe('AgentPanel recent chats', () => {
  it("lists the panel's own chats and reopens one with its model", async () => {
    models = [
      model(1, 'gpt-4.1', { is_default: true }),
      model(2, 'claude-sonnet-5-5', { provider_kind: 'anthropic' }),
    ]
    recentChats = [chat(7, 'Levels on RELIANCE')]
    wrap(<AgentPanel getChartContext={() => context()} onChartCommand={vi.fn()} />)

    await userEvent.click(await screen.findByRole('button', { name: 'Recent chats' }))
    await userEvent.click(await screen.findByRole('menuitem', { name: /Levels on RELIANCE/ }))

    expect(
      await screen.findByText('Drawn four levels from the last year of candles.')
    ).toBeVisible()
    expect(listed).toContainEqual({ bot_id: 'builtin', opened_on: 'trading', limit: 20 })
    // The chat's own model shows in the picker, as on /agent.
    expect(await screen.findByRole('button', { name: /claude-sonnet-5-5/ })).toBeInTheDocument()

    await userEvent.type(box(), 'and the zones{Enter}')
    await waitFor(() => expect(streams).toHaveLength(1))
    expect(streams[0].body.conversation_id).toBe(7)
    expect(streams[0].body.surface).toBe('chart')
  })

  it('says so when the panel has no chats yet', async () => {
    wrap(<AgentPanel getChartContext={() => context()} onChartCommand={vi.fn()} />)

    await userEvent.click(await screen.findByRole('button', { name: 'Recent chats' }))

    expect(await screen.findByText(/No chats yet/)).toBeInTheDocument()
  })

  it('keeps a question sent while the remembered chat was still loading', async () => {
    sessionStorage.setItem('oa-trading-agent-chat', '7')
    let opened = () => {}
    openHeld = new Promise<void>((resolve) => {
      opened = resolve
    })
    let answered = () => {}
    answerHeld = new Promise<void>((resolve) => {
      answered = resolve
    })
    wrap(<AgentPanel getChartContext={() => context()} onChartCommand={vi.fn()} />)

    await userEvent.type(box(), 'read this chart{Enter}')
    await waitFor(() => expect(streams).toHaveLength(1))
    await act(async () => {
      opened()
      await openHeld
    })
    await act(async () => {
      answered()
      await answerHeld
    })

    await waitFor(() => expect(aborted).toEqual([false]))
    expect(screen.getByText('read this chart')).toBeInTheDocument()
    expect(screen.queryByText('Drawn four levels from the last year of candles.')).toBeNull()
  })

  it('stays on a new chat started while a recent chat was still loading', async () => {
    recentChats = [chat(7, 'Levels on RELIANCE')]
    wrap(<AgentPanel getChartContext={() => context()} onChartCommand={vi.fn()} />)
    await userEvent.type(box(), 'read this chart{Enter}')
    await waitFor(() => expect(streams).toHaveLength(1))
    let opened = () => {}
    openHeld = new Promise<void>((resolve) => {
      opened = resolve
    })

    await userEvent.click(await screen.findByRole('button', { name: 'Recent chats' }))
    await userEvent.click(await screen.findByRole('menuitem', { name: /Levels on RELIANCE/ }))
    await userEvent.click(screen.getByRole('button', { name: 'Start a new conversation' }))
    await act(async () => {
      opened()
      await openHeld
    })

    expect(screen.queryByText('Drawn four levels from the last year of candles.')).toBeNull()
    expect(screen.queryByText('read this chart')).toBeNull()
  })

  it('comes back to the chat it had open when the panel opens again', async () => {
    sessionStorage.setItem('oa-trading-agent-chat', '7')
    wrap(<AgentPanel getChartContext={() => context()} onChartCommand={vi.fn()} />)

    expect(
      await screen.findByText('Drawn four levels from the last year of candles.')
    ).toBeVisible()
  })
})

describe('AgentPanel context ring', () => {
  async function opened() {
    sessionStorage.setItem('oa-trading-agent-chat', '7')
    wrap(<AgentPanel getChartContext={() => context()} onChartCommand={vi.fn()} />)
    expect(
      await screen.findByText('Drawn four levels from the last year of candles.')
    ).toBeVisible()
  }

  it('rings the context in the composer and opens on /context', async () => {
    await opened()

    expect(screen.getByTestId('context-ring')).toHaveAccessibleName('Context')
    await userEvent.type(box(), '/context{Enter}')

    expect(await screen.findByText(NO_READING)).toBeInTheDocument()
    expect(box()).toHaveValue('')
  })

  it("starts the panel's chat fresh on Ctrl+Shift+K in its box, and undoes it from the divider", async () => {
    await opened()

    act(() => (document.activeElement as HTMLElement | null)?.blur())
    await userEvent.keyboard('{Control>}{Shift>}K{/Shift}{/Control}')
    expect(contextCalls).toEqual([])
    await userEvent.click(screen.getByLabelText('Message the agent'))
    await userEvent.keyboard('{Control>}{Shift>}K{/Shift}{/Control}')

    const divider = await screen.findByTestId('fresh-start-divider')
    expect(contextCalls).toEqual([['fresh', 7, null]])
    await userEvent.click(within(divider).getByRole('button', { name: UNDO_FRESH_START }))
    await waitFor(() => expect(screen.queryByTestId('fresh-start-divider')).toBeNull())
    expect(contextCalls).toEqual([
      ['fresh', 7, null],
      ['undo', 7, expect.any(Number)],
    ])
  })

  it("compacts the panel's chat on the model it runs on", async () => {
    await opened()

    await userEvent.click(screen.getByTestId('context-ring'))
    await userEvent.click(await screen.findByRole('button', { name: COMPACT_CONTEXT }))

    expect(await screen.findByTestId('compaction-divider')).toBeInTheDocument()
    expect(contextCalls).toEqual([['compact', 7, 2]])
  })
})

describe('AgentPanel model choice', () => {
  const both = () => [
    model(1, 'gpt-4.1', { is_default: true }),
    model(2, 'claude-sonnet-5-5', { provider_kind: 'anthropic' }),
  ]

  const engineRow = () =>
    model(5, 'claude_code/default', {
      provider_kind: 'engine',
      display_name: 'Claude Code: its default model',
    })

  it("sends no model when none was picked, so the bot's default runs", async () => {
    models = both()
    wrap(<AgentPanel getChartContext={() => context()} onChartCommand={vi.fn()} />)

    expect(await screen.findByRole('button', { name: /gpt-4\.1/ })).toBeInTheDocument()
    await userEvent.type(box(), 'read this chart{Enter}')
    await waitFor(() => expect(streams).toHaveLength(1))
    expect(streams[0].body).not.toHaveProperty('model_id')
  })

  it('offers the engines in the picker, as the Agent page does', async () => {
    models = [...both(), engineRow()]
    engines = [claudeSnapshot({ enabled: true })]
    wrap(<AgentPanel getChartContext={() => context()} onChartCommand={vi.fn()} />)

    await userEvent.click(await screen.findByRole('button', { name: /gpt-4\.1/ }))
    await userEvent.click(await screen.findByRole('menuitem', { name: /^AI: / }))
    const cloud = await screen.findByRole('group', { name: 'Cloud' })
    expect(within(cloud).getByRole('menuitem', { name: /^Claude Code/ })).toBeInTheDocument()
  })

  it('runs the next turn on a model picked for a new chat', async () => {
    models = both()
    wrap(<AgentPanel getChartContext={() => context()} onChartCommand={vi.fn()} />)

    await userEvent.click(await screen.findByRole('button', { name: /gpt-4\.1/ }))
    await userEvent.click(await modelInMenu(/^Anthropic/, /claude-sonnet-5-5/))
    await userEvent.type(box(), 'read this chart{Enter}')

    await waitFor(() => expect(streams).toHaveLength(1))
    expect(streams[0].body.model_id).toBe(2)
  })
})

describe('AgentPanel draws and edits the built-in bot', () => {
  it('draws the green hexagon and the name on a new install', async () => {
    builtin = builtinBot()
    wrap(<AgentPanel getChartContext={() => context()} onChartCommand={vi.fn()} />)

    const header = await screen.findByRole('button', { name: 'OpenAlgo' })
    expect(header.querySelector('svg')).toHaveAttribute('data-mascot-shape', 'hexagon')
    expect(screen.getByText('Ask OpenAlgo about this chart')).toBeInTheDocument()
  })

  it('draws the look and name the trader gave it', async () => {
    builtin = builtinBot({ name: 'Desk', color: 'purple', shape: 'star' })
    wrap(<AgentPanel getChartContext={() => context()} onChartCommand={vi.fn()} />)

    const header = await screen.findByRole('button', { name: 'Desk' })
    expect(header.querySelector('svg')).toHaveAttribute('data-mascot-shape', 'star')
    expect(screen.getByText('Ask Desk about this chart')).toBeInTheDocument()
  })

  it('opens its panel over the column, and a change there is saved to it', async () => {
    const user = userEvent.setup()
    wrap(<AgentPanel getChartContext={() => context()} onChartCommand={vi.fn()} />)

    await user.click(await screen.findByRole('button', { name: 'Ava' }))
    const panel = await screen.findByRole('complementary', { name: 'Ava' })
    await user.click(within(panel).getByRole('switch', { name: 'Trade on paper' }))
    await user.click(within(panel).getByRole('button', { name: 'Settings' }))

    await waitFor(() => expect(saved).toEqual([['builtin', { paper: true }]]))
    expect(within(panel).queryByRole('button', { name: /^Delete/ })).toBeNull()
  })

  it("follows the built-in bot's model, which the server reads, until another is picked here", async () => {
    models = [model(1, 'gpt-4.1', { is_default: true }), model(2, 'gpt-5.1')]
    builtin = builtinBot({ name: 'Ava', model_id: 2 })
    const user = userEvent.setup()
    wrap(<AgentPanel getChartContext={() => context()} onChartCommand={vi.fn()} />)

    const picker = await screen.findByRole('button', { name: /gpt-5\.1/ })
    await user.type(box(), 'read this chart{Enter}')
    await waitFor(() => expect(streams).toHaveLength(1))
    expect(streams[0].body).not.toHaveProperty('model_id')

    await user.click(picker)
    expect(screen.getByRole('menuitemradio', { name: /Use Ava's model/ })).toBeChecked()
    await user.click(screen.getByRole('menuitem', { name: /^Model: / }))
    await user.click(await screen.findByRole('menuitemradio', { name: /gpt-4\.1/ }))
    await user.type(box(), 'and now{Enter}')
    await waitFor(() => expect(streams).toHaveLength(2))
    expect(streams[1].body.model_id).toBe(1)
  })

  it("runs on the built-in bot's engine, as a chat on the Agent page does", async () => {
    models = [
      model(1, 'gpt-4.1', { is_default: true }),
      model(5, 'claude_code/default', {
        provider_kind: 'engine',
        display_name: 'Claude Code: its default model',
      }),
    ]
    engines = [claudeSnapshot({ enabled: true })]
    builtin = builtinBot({ name: 'Ava', model_id: 5 })
    wrap(<AgentPanel getChartContext={() => context()} onChartCommand={vi.fn()} />)

    await screen.findByRole('button', { name: /Claude Code/ })
    await userEvent.type(box(), 'read this chart{Enter}')
    await waitFor(() => expect(streams).toHaveLength(1))
    expect(streams[0].body).not.toHaveProperty('model_id')
    expect(streams[0].body.surface).toBe('chart')
  })
})

function row(id: number, role: ChatMessage['role'], content: string, notices: unknown[] = []) {
  return {
    id,
    conversation_id: 41,
    role,
    content,
    tools: [],
    notices,
    created_at: '2026-12-11T04:00:00+00:00',
  } as unknown as ChatMessage
}

const PAUSED = {
  type: 'confirm',
  run_id: 'run-1',
  session_id: 'session-1',
  requirements: [
    {
      id: 'req-1',
      tool_call_id: 'call-1',
      tool_name: 'place_order',
      args: { symbol: 'SBIN', exchange: 'NSE', action: 'BUY', quantity: 1 },
      missing: [],
    },
  ],
}

const WAITING = {
  id: 5,
  conversation_id: 41,
  kind: 'approval',
  run_id: 'run-1',
  card: { source: 'api' },
} as unknown as InboxItem

function panelConversation(messages: ChatMessage[], openRequests: InboxItem[]) {
  return {
    conversation: { id: 41, surface: 'chat', opened_on: 'trading', running: false },
    messages,
    openRequests,
  } as unknown as ConversationDetail
}

describe("AgentPanel and the Inbox's items", () => {
  it("opens the conversation the Inbox's link names, its approval still waiting", async () => {
    tradingOn = true
    stored = panelConversation(
      [row(1, 'user', 'Buy one SBIN'), row(2, 'assistant', '', [PAUSED])],
      [WAITING]
    )
    const opened = vi.fn()

    wrap(
      <AgentPanel
        getChartContext={() => context()}
        onChartCommand={vi.fn()}
        openConversation={41}
        onOpened={opened}
      />
    )

    expect(await screen.findByText('Buy one SBIN')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Approve' })).toBeEnabled()
    await waitFor(() => expect(opened).toHaveBeenCalledTimes(1))
  })

  it("opens the Inbox's conversation rather than the one the panel had open", async () => {
    sessionStorage.setItem('oa-trading-agent-chat', '7')
    stored = panelConversation([row(1, 'user', 'Buy one SBIN')], [])

    wrap(
      <AgentPanel
        getChartContext={() => context()}
        onChartCommand={vi.fn()}
        openConversation={41}
      />
    )

    expect(await screen.findByText('Buy one SBIN')).toBeInTheDocument()
    expect(screen.queryByText('draw the levels')).not.toBeInTheDocument()
  })

  it('shows the answer once the approval is answered in the Inbox', async () => {
    tradingOn = true
    stored = panelConversation(
      [row(1, 'user', 'Buy one SBIN'), row(2, 'assistant', '', [PAUSED])],
      [WAITING]
    )
    inboxView = { rows: [WAITING], count: 1 }
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    render(
      <QueryClientProvider client={client}>
        <AgentPanel
          getChartContext={() => context()}
          onChartCommand={vi.fn()}
          openConversation={41}
        />
      </QueryClientProvider>
    )
    expect(await screen.findByRole('button', { name: 'Approve' })).toBeEnabled()
    await waitFor(() => expect(client.getQueryData(['agent', 'inbox'])).toEqual(inboxView))

    stored = panelConversation(
      [
        row(1, 'user', 'Buy one SBIN'),
        row(2, 'assistant', '', [PAUSED]),
        row(3, 'assistant', 'Placed order SB-1.'),
      ],
      []
    )
    inboxView = { rows: [], count: 0 }
    await client.invalidateQueries({ queryKey: ['agent', 'inbox'] })

    expect(await screen.findByText('Placed order SB-1.')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Approve' })).not.toBeInTheDocument()
  })

  it('links to the Inbox with how many items wait on the trader', async () => {
    inboxView = { rows: [WAITING, { ...WAITING, id: 6 }], count: 2 }

    wrap(<AgentPanel getChartContext={() => context()} onChartCommand={vi.fn()} />)

    const link = await screen.findByRole('link', { name: 'Inbox, 2 waiting on you' })
    expect(link).toHaveAttribute('href', '/agent/inbox')
    expect(link).toHaveTextContent('2')
  })

  it('says so when the conversation the link names is gone', async () => {
    const opened = vi.fn()

    wrap(
      <AgentPanel
        getChartContext={() => context()}
        onChartCommand={vi.fn()}
        openConversation={GONE}
        onOpened={opened}
      />
    )

    expect(await screen.findByText(/Could not open that conversation/)).toBeInTheDocument()
    expect(opened).toHaveBeenCalledTimes(1)
  })

  it('offers Also send to on a check-back, as the Agent page does', async () => {
    checkBacks = [
      {
        id: 5,
        conversation_id: 41,
        note: 'Has NIFTY held 24000?',
        due_at: '2026-12-11T10:00:00+00:00',
        status: 'pending',
        outcome: null,
        created_at: '2026-12-11T09:30:00+00:00',
        send_to: [],
        sent: null,
      },
    ]
    stored = panelConversation([row(1, 'user', 'Check NIFTY at ten')], [])

    wrap(
      <AgentPanel
        getChartContext={() => context()}
        onChartCommand={vi.fn()}
        openConversation={41}
        onOpened={vi.fn()}
      />
    )

    expect(
      await screen.findByRole('button', { name: 'Also send to: Has NIFTY held 24000?' })
    ).toBeInTheDocument()
  })

  it('leaves a chat opened on the Agent page there', async () => {
    stored = {
      conversation: { id: 41, surface: 'chat', opened_on: null, running: false },
      messages: [row(1, 'user', 'Buy one SBIN')],
      openRequests: [],
    } as unknown as ConversationDetail

    wrap(
      <AgentPanel
        getChartContext={() => context()}
        onChartCommand={vi.fn()}
        openConversation={41}
        onOpened={vi.fn()}
      />
    )

    expect(await screen.findByText(/opened on the Agent page/)).toBeInTheDocument()
    expect(screen.queryByText('Buy one SBIN')).not.toBeInTheDocument()
  })
})

describe('AgentPanel while the bot works', () => {
  it('sends a message typed mid-answer into the running turn, on the chart surface', async () => {
    builtin = builtinBot({ name: 'Ava', color: 'purple' })
    sessionStorage.setItem('oa-trading-agent-chat', '7')
    let answered = () => {}
    answerHeld = new Promise<void>((resolve) => {
      answered = resolve
    })
    let shown = context()
    wrap(<AgentPanel getChartContext={() => shown} onChartCommand={vi.fn()} />)
    expect(
      await screen.findByText('Drawn four levels from the last year of candles.')
    ).toBeVisible()
    await userEvent.type(box(), 'read this chart{Enter}')
    await waitFor(() => expect(streams).toHaveLength(1))

    const stop = await screen.findByRole('button', { name: 'Stop the running turn' })
    expect(stop).toHaveStyle({ backgroundColor: mascotFill('purple') })
    shown = context({ symbol: 'INFY' })
    await userEvent.type(box(), 'and mark the gap{Enter}')

    await waitFor(() => expect(followUps).toHaveLength(1))
    expect(followUps[0].conversationId).toBe(7)
    expect(followUps[0].payload).toMatchObject({
      message: 'and mark the gap',
      follow_up: 'steer',
      surface: 'chart',
      chart_context: { symbol: 'INFY', exchange: 'NSE' },
    })
    expect(streams).toHaveLength(1)
    await act(async () => {
      answered()
      await answerHeld
    })
  })
})

describe('AgentPanel backtest card', () => {
  const card = { type: 'viz', kind: 'backtest', spec: BACKTEST_SPEC, title: 'Backtest', source: '' }

  it('draws the card and puts its trades on the chart that shows its symbol', async () => {
    replies = [card]
    const onMarkBacktest = vi.fn(() => true)
    wrap(
      <AgentPanel
        getChartContext={() => context({ symbol: 'SBIN' })}
        onChartCommand={vi.fn()}
        onMarkBacktest={onMarkBacktest}
      />
    )

    await userEvent.type(box(), 'backtest a supertrend on SBIN{Enter}')
    await userEvent.click(await screen.findByRole('button', { name: 'Show trades on chart' }))

    expect(screen.getByText('Backtest: SupertrendLong')).toBeInTheDocument()
    expect(onMarkBacktest).toHaveBeenCalledWith(chartMarkersFrom(BACKTEST_SPEC.markers))
  })

  it('offers no chart button when the chart shows another symbol', async () => {
    replies = [card]
    wrap(
      <AgentPanel
        getChartContext={() => context({ symbol: 'RELIANCE' })}
        onChartCommand={vi.fn()}
        onMarkBacktest={vi.fn()}
      />
    )

    await userEvent.type(box(), 'backtest a supertrend on SBIN{Enter}')

    expect(await screen.findByText('Backtest: SupertrendLong')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Show trades on chart' })).not.toBeInTheDocument()
  })

  it('offers no chart button when the chart shows the symbol at another interval', async () => {
    replies = [card]
    wrap(
      <AgentPanel
        getChartContext={() => context({ symbol: 'SBIN', interval: '5m' })}
        onChartCommand={vi.fn()}
        onMarkBacktest={vi.fn()}
      />
    )

    await userEvent.type(box(), 'backtest a supertrend on SBIN{Enter}')

    expect(await screen.findByText('Backtest: SupertrendLong')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Show trades on chart' })).not.toBeInTheDocument()
  })
})
