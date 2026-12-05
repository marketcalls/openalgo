/**
 * A conversation runs on one engine, or on API models, for its whole life.
 *
 * The chat route enforces that; the page has to know it too, or the picker
 * offers a model the next turn is refused for. These tests pin where the page
 * learns it: the stored row when a conversation is opened, and the turn's own
 * model once the server accepts the first engine turn of a new one.
 */

import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import type { ReactElement } from 'react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { AgentModel, ChatMessage, Conversation } from '@/api/agent'
import type { AgentFrame, AgentStreamRequest } from '@/lib/agent/stream'
import { claudeSnapshot, engineModelRow, listing, modelRow } from '@/test/engineFixtures'
import { render, screen, userEvent, waitFor } from '@/test/test-utils'
import AgentChat from './AgentChat'

let replies: AgentFrame[] = []
let realStream = false
const sent: Record<string, unknown>[] = []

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
    tools: [],
    notices: [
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
      },
    ],
    created_at: '2026-12-04T09:00:05+00:00',
  },
]

vi.mock('@/api/agent', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/api/agent')>()),
  listModels: async () => models,
  listCatalogModels: async () => ({ available: false, provider: null, data: [] }),
  getSettings: async () => ({ data: { trading_enabled: false } }),
  getVoiceConfig: async () => ({ data: {} }),
  listConversations: async () => [pinnedRow],
  getConversation: async () => ({ conversation: pinnedRow, messages: storedTurns }),
}))

vi.mock('@/api/agentEngines', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/api/agentEngines')>()),
  getEngines: async () => listing([claudeSnapshot({ enabled: true })], { preview: true }),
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
  return screen.findByRole('menuitemradio', { name: /GPT-6\.1 Sol/ })
}

beforeEach(() => {
  replies = []
  realStream = false
  sent.length = 0
  localStorage.clear()
})

afterEach(() => {
  vi.restoreAllMocks()
})

describe('AgentChat engine conversations', () => {
  it('opens a conversation pinned to an engine with API models refused and its billing named', async () => {
    const user = userEvent.setup()
    wrap(<AgentChat />)

    await user.click(await screen.findByRole('button', { name: /^Nifty outlook/ }))
    expect(await screen.findByText('The RBI policy on Friday.')).toBeInTheDocument()
    await waitFor(() =>
      expect(screen.getAllByText('billed to your Claude Code account').length).toBeGreaterThan(0)
    )

    const apiRow = await apiRowInPicker(/^Model GPT-6\.1 Sol/)
    expect(apiRow).toHaveAttribute('aria-disabled', 'true')
    expect(apiRow).toHaveAttribute('title', API_REFUSED)
    expect(
      screen.getByRole('menuitemradio', { name: /Claude Code: its default model/ })
    ).not.toHaveAttribute('aria-disabled')
  })

  it('pins a new conversation to the engine its first accepted turn ran on, until New chat', async () => {
    localStorage.setItem('oa-agent-model', '2')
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

    const before = await apiRowInPicker(/^Model Claude Code/)
    expect(before).not.toHaveAttribute('aria-disabled')
    await user.keyboard('{Escape}')

    await user.type(screen.getByLabelText('Message the agent'), 'hello{Enter}')
    expect(await screen.findByText('Hello from the engine.')).toBeInTheDocument()
    expect(sent[0]).toMatchObject({ model_id: 2, surface: 'chat' })
    expect(screen.getAllByText('billed to your Claude Code account').length).toBeGreaterThan(0)

    const pinned = await apiRowInPicker(/^Model Claude Code/)
    expect(pinned).toHaveAttribute('title', API_REFUSED)
    await user.keyboard('{Escape}')

    await user.click(screen.getByRole('button', { name: 'New chat' }))
    const fresh = await apiRowInPicker(/^Model Claude Code/)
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
})
