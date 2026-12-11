/**
 * A conversation runs on one engine, or on API models, for its whole life.
 *
 * The chat route enforces that; the page has to know it too, or the picker
 * offers a model the next turn is refused for. These tests pin where the page
 * learns it: the stored row when a conversation is opened, and the turn's own
 * model once the server accepts the first engine turn of a new one. They also
 * pin that an engine turn's tool calls and charts read exactly as an API-model
 * turn's do, live and after a reload.
 */

import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import type { ReactElement } from 'react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { AgentModel, ChatMessage, Conversation } from '@/api/agent'
import { ENGINE_COMPACTION_HINT, ENGINE_COMPACTION_TITLE } from '@/components/agent/CompactionNote'
import { COMPACT_NOW } from '@/components/agent/ContextReading'
import type { AgentFrame, AgentStreamRequest } from '@/lib/agent/stream'
import { builtinBot } from '@/test/botFixtures'
import { claudeSnapshot, engineModelRow, listing, modelRow } from '@/test/engineFixtures'
import { fireEvent, render, screen, userEvent, waitFor, within } from '@/test/test-utils'
import AgentChat from './AgentChat'

let replies: AgentFrame[] = []
let realStream = false
const sent: Record<string, unknown>[] = []
const compacted: Array<[number, unknown]> = []
let openedModel: number | null = null

const charts = vi.hoisted(() => {
  const drawn: Array<{ host: HTMLElement; bars: unknown[] }> = []
  const createChart = (host: HTMLElement) => {
    const chart = { host, bars: [] as unknown[] }
    drawn.push(chart)
    return {
      addSeries: () => ({
        setData: (bars: unknown[]) => {
          if (chart.bars.length === 0) chart.bars = bars
        },
        priceScale: () => ({ setOptions: () => {} }),
      }),
      primaryBars: () => chart.bars,
      fitContent: () => {},
      timeScale: { barSpacing: 6, setBarSpacing: () => {} },
      addIndicator: () => {},
      destroy: () => {},
    }
  }
  return { drawn, createChart }
})

vi.mock('openalgo-charts', () => ({
  createChart: charts.createChart,
  isValidTimezone: () => false,
  lightTheme: {},
  darkTheme: {},
}))

vi.mock('openalgo-charts/transform', () => ({}))

vi.mock('openalgo-charts/indicators', () => ({}))

function bar(time: number, close: number) {
  return { time, open: close, high: close, low: close, close, volume: 0 }
}

const NIFTY_DAILY = {
  symbol: 'NIFTY',
  exchange: 'NSE_INDEX',
  interval: 'D',
  chart_type: 'candlestick',
  start_date: '2026-12-01',
  end_date: '2026-12-03',
  bar_count: 3,
  bars: [bar(1795996800, 26110), bar(1796083200, 26180), bar(1796169600, 26150)],
  indicators: [],
}

const HISTORY_ROWS = {
  data: [
    { date: '2026-12-02', close: 26180 },
    { date: '2026-12-03', close: 26150 },
  ],
}

vi.mock('@/lib/agent/stream', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/agent/stream')>()
  return {
    ...actual,
    streamAgentFrames: async (request: AgentStreamRequest) => {
      if (realStream) return actual.streamAgentFrames(request)
      sent.push(request.body as Record<string, unknown>)
      for (const frame of replies) request.onFrame(frame)
    },
  }
})

vi.mock('@/api/client', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/api/client')>()),
  fetchCSRFToken: async () => 'test-csrf-token',
}))

const api = modelRow({ id: 1, is_default: true })
const claude = engineModelRow('claude_code', 'Claude Code', { id: 2 })
const models: AgentModel[] = [api, claude]

const pinnedRow: Conversation = {
  id: 41,
  user_id: 'trader',
  title: 'Nifty outlook',
  surface: 'chat',
  agno_session_id: null,
  engine_kind: 'claude_code',
  created_at: '2026-12-04T09:00:00+00:00',
  updated_at: '2026-12-04T09:05:00+00:00',
}

const storedTurns: ChatMessage[] = [
  {
    id: 301,
    conversation_id: 41,
    role: 'user',
    content: 'What moves Nifty this week?',
    tools: [],
    notices: [],
    created_at: '2026-12-04T09:00:00+00:00',
  },
  {
    id: 302,
    conversation_id: 41,
    role: 'assistant',
    content: 'The RBI policy on Friday.',
    tools: [
      {
        id: 'toolu_01',
        name: 'get_history',
        args: { symbol: 'NIFTY', exchange: 'NSE_INDEX', interval: 'D' },
        ok: true,
        result: HISTORY_ROWS,
        duration: 0.42,
      },
    ],
    notices: [
      {
        type: 'viz',
        kind: 'candles',
        spec: NIFTY_DAILY,
        title: 'NIFTY NSE_INDEX D',
        source: 'history_service',
      },
      {
        type: 'usage',
        input_tokens: 900,
        output_tokens: 40,
        total_tokens: 940,
        cached_tokens: 0,
        reasoning_tokens: 0,
        cost_usd: null,
        model: 'claude-opus-5-5',
        ttft_ms: 700,
        billing: 'engine',
        context_tokens: 12_000,
        context_window: 200_000,
      },
    ],
    created_at: '2026-12-04T09:00:05+00:00',
  },
]

const engineCompaction: ChatMessage = {
  id: 303,
  conversation_id: 41,
  role: 'compaction',
  content: '',
  tools: [],
  notices: [{ type: 'compaction', by: 'engine' }],
  created_at: '2026-12-04T09:06:00+00:00',
}

const usageSetting = vi.hoisted(() => ({ on: true }))

vi.mock('@/api/agent', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/api/agent')>()),
  listModels: async () => models,
  listCatalogModels: async () => ({ available: false, provider: null, data: [] }),
  getSettings: async () => ({ data: { trading_enabled: false, show_usage: usageSetting.on } }),
  getVoiceConfig: async () => ({ data: {} }),
  listConversations: async () => [pinnedRow],
  getConversation: async () => ({
    conversation: { ...pinnedRow, model_id: openedModel },
    messages: storedTurns,
  }),
  compactConversation: async (conversationId: number, modelId: unknown) => {
    compacted.push([conversationId, modelId])
    return engineCompaction
  },
  listBots: async () => ({ bots: [], builtin: builtinBot(), toolkits: [] }),
}))

vi.mock('@/api/agentEngines', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/api/agentEngines')>()),
  getEngines: async () => listing([claudeSnapshot({ enabled: true, confinement: 'confined' })]),
}))

vi.mock('@/components/agent/VoiceButton', () => ({ VoiceButton: () => null }))

const API_REFUSED =
  'This conversation runs on Claude Code. Start a new conversation to use API models.'

function wrap(node: ReactElement) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(<QueryClientProvider client={client}>{node}</QueryClientProvider>)
}

async function apiRowInPicker(trigger: RegExp) {
  await userEvent.click(await screen.findByRole('button', { name: trigger }))
  const rail = await screen.findByRole('group', { name: 'Providers' })
  await userEvent.click(within(rail).getByRole('menuitemradio', { name: 'OpenAI' }))
  return screen.findByRole('menuitemradio', { name: /^GPT-6\.1 Sol/ })
}

/** The engine's model row, after opening the engine in the picker's rail. */
async function claudeCodeRow() {
  const rail = await screen.findByRole('group', { name: 'Providers' })
  await userEvent.click(await within(rail).findByRole('menuitemradio', { name: 'Claude Code' }))
  return screen.findByRole('menuitemradio', { name: /Claude Code: its default model/ })
}

/** Give the new chat Claude Code before its first message. */
async function pickClaudeCode() {
  await userEvent.click(await screen.findByRole('button', { name: /^Model GPT-6\.1 Sol/ }))
  await userEvent.click(await claudeCodeRow())
  await screen.findByRole('button', { name: /^Model Claude Code/ })
}

beforeEach(() => {
  replies = []
  realStream = false
  sent.length = 0
  compacted.length = 0
  openedModel = null
  charts.drawn.length = 0
  localStorage.clear()
})

/** The chart a `candles` visualization drew, by the instrument it names. */
async function drawnChart(symbol: string) {
  const figure = await screen.findByRole('figure', { name: new RegExp(symbol) })
  await waitFor(() => expect(charts.drawn.some((chart) => figure.contains(chart.host))).toBe(true))
  return figure
}

afterEach(() => {
  vi.restoreAllMocks()
  usageSetting.on = true
})

describe('AgentChat engine conversations', () => {
  it('shows no usage line while the token usage setting is off', async () => {
    usageSetting.on = false
    const user = userEvent.setup()
    wrap(<AgentChat />)

    await user.click(await screen.findByRole('button', { name: /^Nifty outlook/ }))
    expect(await screen.findByText('The RBI policy on Friday.')).toBeInTheDocument()
    expect(screen.queryByText('900 in')).not.toBeInTheDocument()
    expect(screen.queryByText('940 tokens')).not.toBeInTheDocument()
  })

  it('opens a conversation pinned to an engine with API models refused and its usage shown', async () => {
    const user = userEvent.setup()
    wrap(<AgentChat />)

    await user.click(await screen.findByRole('button', { name: /^Nifty outlook/ }))
    expect(await screen.findByText('The RBI policy on Friday.')).toBeInTheDocument()
    await waitFor(() => expect(screen.getAllByText('900 in').length).toBeGreaterThan(0))
    expect(screen.queryByText(/billed to/)).not.toBeInTheDocument()

    const apiRow = await apiRowInPicker(/^Model GPT-6\.1 Sol/)
    expect(apiRow).toHaveAttribute('aria-disabled', 'true')
    expect(apiRow).toHaveAttribute('title', API_REFUSED)
    const followRow = screen.getByRole('menuitemradio', { name: /^Use OpenAlgo's model/ })
    expect(followRow).toHaveAttribute('aria-disabled', 'true')
    expect(followRow).toHaveAttribute('title', API_REFUSED)
    expect(await claudeCodeRow()).not.toHaveAttribute('aria-disabled')
  })

  it('pins a new conversation to the engine its first accepted turn ran on, until New chat', async () => {
    replies = [
      { type: 'start', run_id: 'run-1', session_id: 'session-1', conversation_id: 50 },
      { type: 'token', delta: 'Hello from the engine.' },
      {
        type: 'usage',
        input_tokens: 10,
        output_tokens: 5,
        total_tokens: 15,
        cached_tokens: 0,
        reasoning_tokens: 0,
        cost_usd: null,
        model: 'claude-opus-5-5',
        ttft_ms: 300,
        billing: 'engine',
      },
      { type: 'done', reason: 'stop' },
    ]
    const user = userEvent.setup()
    wrap(<AgentChat />)

    const before = await apiRowInPicker(/^Model GPT-6\.1 Sol/)
    expect(before).not.toHaveAttribute('aria-disabled')
    await user.keyboard('{Escape}')
    await pickClaudeCode()

    await user.type(screen.getByLabelText('Message the agent'), 'hello{Enter}')
    expect(await screen.findByText('Hello from the engine.')).toBeInTheDocument()
    expect(sent[0]).toMatchObject({ model_id: 2, surface: 'chat' })
    expect(screen.getAllByText('10 in').length).toBeGreaterThan(0)
    expect(screen.queryByText(/billed to/)).not.toBeInTheDocument()

    const pinned = await apiRowInPicker(/^Model Claude Code/)
    expect(pinned).toHaveAttribute('title', API_REFUSED)
    await user.keyboard('{Escape}')

    // A new chat follows its bot again, here the built-in one on the default model.
    await user.click(screen.getByRole('button', { name: 'New chat' }))
    const fresh = await apiRowInPicker(/^Model GPT-6\.1 Sol/)
    expect(fresh).not.toHaveAttribute('aria-disabled')
  })

  it("shows the chat route's refusal sentence in the composer, with no status code", async () => {
    realStream = true
    const refusal =
      'This conversation runs on API models. Start a new conversation to use Claude Code.'
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(
      new Response(JSON.stringify({ status: 'error', message: refusal, kind: 'input' }), {
        status: 409,
        headers: { 'Content-Type': 'application/json' },
      })
    )
    const user = userEvent.setup()
    wrap(<AgentChat />)

    await user.type(await screen.findByLabelText('Message the agent'), 'hello{Enter}')

    const alert = await screen.findByRole('alert')
    expect(alert).toHaveTextContent(refusal)
    expect(alert.textContent).not.toMatch(/409|status/)
  })

  it("shows an engine turn's tool calls and chart as it streams, as on an API-model turn", async () => {
    replies = [
      { type: 'start', run_id: 'run-2', session_id: 'session-2', conversation_id: 51 },
      {
        type: 'tool_start',
        id: 'toolu_01',
        name: 'get_history',
        args: { symbol: 'NIFTY', exchange: 'NSE_INDEX', interval: 'D' },
      },
      {
        type: 'tool_end',
        id: 'toolu_01',
        name: 'get_history',
        ok: true,
        result: HISTORY_ROWS,
        duration: 0.42,
      },
      {
        type: 'viz',
        kind: 'candles',
        spec: NIFTY_DAILY,
        title: 'NIFTY NSE_INDEX D',
        source: 'history_service',
      },
      { type: 'tool_start', id: 'toolu_02', name: 'get_quote', args: { symbol: 'NIFTY' } },
      {
        type: 'tool_end',
        id: 'toolu_02',
        name: 'get_quote',
        ok: false,
        result: 'This reply has used its 25 tool calls. Answer with what you have.',
        duration: null,
      },
      { type: 'token', delta: 'NIFTY closed at 26150.' },
      {
        type: 'usage',
        input_tokens: 1200,
        output_tokens: 60,
        total_tokens: 1260,
        cached_tokens: 0,
        reasoning_tokens: 0,
        cost_usd: null,
        model: 'claude-opus-5-5',
        ttft_ms: 900,
        billing: 'engine',
      },
      { type: 'done', reason: 'stop' },
    ]
    const user = userEvent.setup()
    wrap(<AgentChat />)
    await pickClaudeCode()

    await user.type(await screen.findByLabelText('Message the agent'), 'Plot NIFTY{Enter}')
    expect(await screen.findByText('NIFTY closed at 26150.')).toBeInTheDocument()

    const figure = await drawnChart('NIFTY')
    expect(figure).toHaveTextContent('3 bars')

    expect(
      screen.getByRole('button', { name: 'Get history · Completed · Tool details' })
    ).toBeVisible()
    await user.click(screen.getByRole('button', { name: 'Get quote · Failed · Tool details' }))
    expect(screen.getByText(/used its 25 tool calls/)).toBeVisible()
    expect(screen.getAllByText('1,200 in').length).toBeGreaterThan(0)
    expect(screen.queryByText(/billed to/)).not.toBeInTheDocument()
  })

  it("shows an engine chat's context reading on /context, below the share it shows from", async () => {
    const user = userEvent.setup()
    wrap(<AgentChat />)

    await user.click(await screen.findByRole('button', { name: /^Nifty outlook/ }))
    expect(await screen.findByText('The RBI policy on Friday.')).toBeInTheDocument()
    expect(screen.queryByTestId('context-reading')).toBeNull()

    await user.type(screen.getByLabelText('Message the agent'), '/context{Enter}')

    const readings = await screen.findAllByTestId('context-reading')
    expect(readings[0]).toHaveTextContent('Context 12K (6% of 200K)')
    expect(screen.getByLabelText('Message the agent')).toHaveValue('')
  })

  it('sends a pasted image with the first message of an engine chat', async () => {
    replies = [{ type: 'done', reason: 'stop' }]
    const user = userEvent.setup()
    wrap(<AgentChat />)
    await pickClaudeCode()

    fireEvent.paste(screen.getByLabelText('Message the agent'), {
      clipboardData: {
        files: [new File(['png bytes'], 'levels.png', { type: 'image/png' })],
        types: ['Files'],
      },
    })
    expect(await screen.findByText('levels.png')).toBeInTheDocument()
    await user.type(screen.getByLabelText('Message the agent'), 'Read these levels{Enter}')

    await waitFor(() => expect(sent).toHaveLength(1))
    expect(sent[0]).toMatchObject({ model_id: 2, attachments: [{ name: 'levels.png' }] })
  })

  it('compacts an engine chat from its context reading', async () => {
    openedModel = claude.id
    const user = userEvent.setup()
    wrap(<AgentChat />)

    await user.click(await screen.findByRole('button', { name: /^Nifty outlook/ }))
    expect(await screen.findByText('The RBI policy on Friday.')).toBeInTheDocument()
    await user.type(screen.getByLabelText('Message the agent'), '/context{Enter}')
    const [reading] = await screen.findAllByTestId('context-reading')
    await user.click(within(reading).getByRole('button', { name: COMPACT_NOW }))

    expect(await screen.findByRole('button', { name: ENGINE_COMPACTION_TITLE })).toBeInTheDocument()
    expect(compacted).toEqual([[41, claude.id]])
  })

  it('compacts an engine chat on /compact', async () => {
    openedModel = claude.id
    const user = userEvent.setup()
    wrap(<AgentChat />)

    await user.click(await screen.findByRole('button', { name: /^Nifty outlook/ }))
    expect(await screen.findByText('The RBI policy on Friday.')).toBeInTheDocument()
    await user.type(screen.getByLabelText('Message the agent'), '/compact{Enter}')

    await user.click(await screen.findByRole('button', { name: ENGINE_COMPACTION_TITLE }))
    expect(screen.getByText(ENGINE_COMPACTION_HINT)).toBeInTheDocument()
    expect(compacted).toEqual([[41, claude.id]])
    expect(screen.getByLabelText('Message the agent')).toHaveValue('')
  })

  it("shows a stored engine turn's tool calls and chart after a reload", async () => {
    const user = userEvent.setup()
    wrap(<AgentChat />)

    await user.click(await screen.findByRole('button', { name: /^Nifty outlook/ }))
    expect(await screen.findByText('The RBI policy on Friday.')).toBeInTheDocument()

    await drawnChart('NIFTY')
    await user.click(screen.getByRole('button', { name: /^Get history · Completed/ }))
    expect(screen.getByRole('table')).toHaveTextContent('26180')
  })
})
