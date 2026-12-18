import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import type { ReactElement } from 'react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { AgentQuestionSet } from '@/lib/agent/questions'
import { type AgentMessage, createAgentMessage } from '@/lib/agent/useAgentStream'
import { builtinBot } from '@/test/botFixtures'
import { render, screen, userEvent, waitFor } from '@/test/test-utils'
import AgentChat from './AgentChat'

const send = vi.fn()
const queueMessage = vi.fn(async () => ({ data: { id: 1, content: '' }, started: false }))
const stream = { messages: [] as AgentMessage[], running: false }

const EXPIRY: AgentQuestionSet = {
  id: 'q_1',
  questions: [{ question: 'Which expiry?', options: [{ label: 'Weekly' }, { label: 'Monthly' }] }],
}

function asked(id: string): AgentMessage {
  return createAgentMessage('assistant', 'Before I build it:', { id, questions: [EXPIRY] })
}

vi.mock('@/api/agent', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/api/agent')>()),
  queueMessage: (...args: unknown[]) => queueMessage(...(args as [])),
  listQueued: async () => [],
  getSettings: async () => ({ data: { trading_enabled: false } }),
  listModels: async () => [],
  listConversations: async () => [],
  listBots: async () => ({ bots: [], builtin: builtinBot(), toolkits: [] }),
}))

vi.mock('@/lib/agent/useAgentStream', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/agent/useAgentStream')>()),
  useAgentStream: () => ({
    messages: stream.messages,
    running: stream.running,
    error: null,
    conversationId: 66,
    send,
    stop: vi.fn(),
    confirm: vi.fn(),
    reset: vi.fn(),
    setConversation: vi.fn(),
  }),
}))

vi.mock('@/components/agent/ConversationSidebar', () => ({
  ConversationSidebar: () => <aside />,
}))
vi.mock('@/components/agent/ModelPicker', () => ({ ModelPicker: () => <div /> }))

function wrap(node: ReactElement) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(<QueryClientProvider client={client}>{node}</QueryClientProvider>)
}

beforeEach(() => {
  send.mockClear()
  queueMessage.mockClear()
  stream.running = false
})

describe('AgentChat questions', () => {
  it('sends the answer as the next message', async () => {
    stream.messages = [createAgentMessage('user', 'Build me a straddle'), asked('stored-2')]
    const user = userEvent.setup()
    wrap(<AgentChat />)

    await user.click(await screen.findByRole('button', { name: 'Weekly' }))

    expect(send).toHaveBeenCalledWith('Q: Which expiry?\nA: Weekly', expect.anything())
  })

  it('keeps the answer until the reply that asked has ended, then sends it', async () => {
    stream.messages = [createAgentMessage('user', 'Build me a straddle'), asked('stored-2')]
    stream.running = true
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    const page = () => (
      <QueryClientProvider client={client}>
        <AgentChat />
      </QueryClientProvider>
    )
    const user = userEvent.setup()
    const view = render(page())

    await user.click(await screen.findByRole('button', { name: 'Weekly' }))

    expect(send).not.toHaveBeenCalled()
    expect(queueMessage).not.toHaveBeenCalled()
    stream.running = false
    view.rerender(page())
    await waitFor(() =>
      expect(send).toHaveBeenCalledWith('Q: Which expiry?\nA: Weekly', expect.anything())
    )
    expect(queueMessage).not.toHaveBeenCalled()
  })

  it('offers no buttons on a card something was said after', async () => {
    stream.messages = [asked('stored-2'), createAgentMessage('user', 'Weekly, the usual')]
    wrap(<AgentChat />)

    expect(await screen.findByRole('region', { name: 'Questions asked' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Weekly' })).toBeNull()
  })
})
