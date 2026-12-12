import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import type { ReactNode } from 'react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { ChatMessage, ConversationDetail, QueuedMessage } from '@/api/agent'
import { testSocket as socket } from '@/test/fakeSocket'
import { act, renderHook, waitFor } from '@/test/test-utils'
import type { AgentMessage } from './useAgentStream'
import { NOT_TAKEN_NOW, type UseChatQueueOptions, useChatQueue } from './useChatQueue'

vi.mock('@/components/socket/SocketProvider', async () => {
  const { testSocket } = await import('@/test/fakeSocket')
  return { useSocketContext: () => ({ socket: testSocket, playAlertSound: () => {} }) }
})

const CHAT = 7

const api = vi.hoisted(() => ({
  waiting: [] as QueuedMessage[],
  details: [] as ConversationDetail[],
  started: false,
  queued: [] as unknown[],
  deleted: [] as number[],
  steered: [] as number[],
  takes: true,
}))

vi.mock('@/api/agent', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/api/agent')>()),
  listQueued: async () => api.waiting,
  queueMessage: async (_id: number, payload: { message: string }) => {
    api.queued.push(payload)
    return { data: item(10, payload.message), started: api.started }
  },
  deleteQueued: async (_id: number, queuedId: number) => {
    api.deleted.push(queuedId)
    api.waiting = api.waiting.filter((entry) => entry.id !== queuedId)
    return api.waiting
  },
  getConversation: async () => api.details.shift() ?? api.details[0],
  steerQueued: async (_id: number, queuedId: number) => {
    api.steered.push(queuedId)
    if (api.takes) api.waiting = api.waiting.filter((entry) => entry.id !== queuedId)
    return { steered: api.takes, started: false, data: api.waiting }
  },
}))

function item(id: number, content: string): QueuedMessage {
  return { id, conversation_id: CHAT, content, created_at: '2026-12-06T10:00:00' }
}

function row(id: number, role: ChatMessage['role']): ChatMessage {
  return {
    id,
    conversation_id: CHAT,
    role,
    content: '',
    tools: [],
    notices: [],
    created_at: '2026-12-06T10:00:00',
  }
}

function detail(rows: ChatMessage[], running: boolean): ConversationDetail {
  return {
    conversation: { id: CHAT, running } as ConversationDetail['conversation'],
    messages: rows,
  }
}

const ON_SCREEN = [{ id: 'stored-5', role: 'user', content: 'NIFTY?' } as AgentMessage]

function renderQueue(overrides: Partial<UseChatQueueOptions> = {}) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={client}>{children}</QueryClientProvider>
  )
  const props: UseChatQueueOptions = {
    conversationId: CHAT,
    running: true,
    messages: ON_SCREEN,
    reopen: vi.fn(),
    send: vi.fn(async () => undefined),
    stop: vi.fn(async () => undefined),
    steers: false,
    ...overrides,
  }
  const view = renderHook((current: UseChatQueueOptions) => useChatQueue(current), {
    wrapper,
    initialProps: props,
  })
  return { ...view, props }
}

beforeEach(() => {
  socket.reset()
  api.waiting = []
  api.details = []
  api.started = false
  api.queued = []
  api.deleted = []
  api.steered = []
  api.takes = true
})

describe('useChatQueue', () => {
  it('keeps a message with its switches and lists it', async () => {
    const { result } = renderQueue()

    act(() => result.current.queue('And BANKNIFTY?', { trading_enabled: false, web_search: false }))

    await waitFor(() =>
      expect(result.current.items.map((entry) => entry.content)).toEqual(['And BANKNIFTY?'])
    )
    expect(api.queued).toEqual([
      { trading_enabled: false, web_search: false, message: 'And BANKNIFTY?' },
    ])
  })

  it('opens the turn the server sent once the answer on screen ends', async () => {
    api.waiting = [item(1, 'And BANKNIFTY?')]
    const answered = [row(5, 'user'), row(6, 'assistant')]
    api.details = [detail(answered, false), detail([...answered, row(7, 'user')], true)]
    const { result, rerender, props } = renderQueue()
    await waitFor(() => expect(result.current.items).toHaveLength(1))

    rerender({ ...props, running: false })

    await waitFor(() => expect(props.reopen).toHaveBeenCalledTimes(1), { timeout: 3000 })
    const [id, opened] = vi.mocked(props.reopen).mock.calls[0]
    expect(id).toBe(CHAT)
    expect(opened.messages.at(-1)?.id).toBe(7)
  })

  it('follows a turn the server started in the chat on screen, as a check-back does', async () => {
    api.details = [detail([row(5, 'user'), row(6, 'assistant'), row(8, 'user')], true)]
    const { props } = renderQueue({ running: false })

    socket.push('agent_conversations', { conversation_id: CHAT, running: true })

    await waitFor(() => expect(props.reopen).toHaveBeenCalledTimes(1))
    expect(vi.mocked(props.reopen).mock.calls[0][1].messages.at(-1)?.id).toBe(8)
  })

  it.each([
    ['another chat', { conversation_id: CHAT + 1, running: true }, false],
    ['a turn that ended', { conversation_id: CHAT, running: false }, false],
    ['a turn while this page answers', { conversation_id: CHAT, running: true }, true],
  ])('follows nothing for %s', async (_case, payload, running) => {
    api.details = [detail([row(5, 'user'), row(6, 'assistant'), row(8, 'user')], true)]
    const { props } = renderQueue({ running })

    socket.push('agent_conversations', payload)
    await new Promise((resolve) => setTimeout(resolve, 50))

    expect(props.reopen).not.toHaveBeenCalled()
  })

  it('reads the chat on screen again when a report is written into it', async () => {
    api.details = [detail([row(5, 'user'), row(6, 'assistant'), row(9, 'assistant')], false)]
    const { props } = renderQueue({ running: false })

    socket.push('agent_conversations', { conversation_id: CHAT, running: false, written: 'report' })

    await waitFor(() => expect(props.reopen).toHaveBeenCalledTimes(1))
    expect(vi.mocked(props.reopen).mock.calls[0][1].messages.at(-1)?.id).toBe(9)
  })

  it('reads a report written while the page answers once its answer ends', async () => {
    api.details = [detail([row(5, 'user'), row(6, 'assistant'), row(9, 'assistant')], false)]
    const { props, rerender } = renderQueue({ running: true })

    socket.push('agent_conversations', { conversation_id: CHAT, running: false, written: 'report' })
    await new Promise((resolve) => setTimeout(resolve, 50))
    expect(props.reopen).not.toHaveBeenCalled()

    rerender({ ...props, running: false })

    await waitFor(() => expect(props.reopen).toHaveBeenCalledTimes(1))
    expect(vi.mocked(props.reopen).mock.calls[0][1].messages.at(-1)?.id).toBe(9)
  })

  it('reads nothing for a report written into another chat', async () => {
    api.details = [detail([row(5, 'user'), row(6, 'assistant')], false)]
    const { props } = renderQueue({ running: false })

    socket.push('agent_conversations', {
      conversation_id: CHAT + 1,
      running: false,
      written: 'report',
    })
    await new Promise((resolve) => setTimeout(resolve, 50))

    expect(props.reopen).not.toHaveBeenCalled()
  })

  it("follows the queue's next turn once when its started event comes too", async () => {
    api.waiting = [item(1, 'And BANKNIFTY?')]
    const answered = [row(5, 'user'), row(6, 'assistant')]
    api.details = [detail(answered, false), detail([...answered, row(7, 'user')], true)]
    const { result, rerender, props } = renderQueue()
    await waitFor(() => expect(result.current.items).toHaveLength(1))

    rerender({ ...props, running: false })
    socket.push('agent_conversations', { conversation_id: CHAT, running: true })

    await waitFor(() => expect(props.reopen).toHaveBeenCalledTimes(1), { timeout: 3000 })
    await new Promise((resolve) => setTimeout(resolve, 600))
    expect(props.reopen).toHaveBeenCalledTimes(1)
  })

  it('follows nothing when the answer ended with nothing waiting', async () => {
    api.details = [detail([row(5, 'user'), row(6, 'assistant')], false)]
    const { rerender, props } = renderQueue()

    rerender({ ...props, running: false })
    await new Promise((resolve) => setTimeout(resolve, 50))

    expect(props.reopen).not.toHaveBeenCalled()
  })

  it('follows a message the server sent at once because the answer had just ended', async () => {
    api.started = true
    api.details = [detail([row(5, 'user'), row(6, 'assistant'), row(7, 'user')], true)]
    const { result, props } = renderQueue({ running: false })

    act(() => result.current.queue('And BANKNIFTY?', { trading_enabled: false }))

    await waitFor(() => expect(props.reopen).toHaveBeenCalledTimes(1))
  })

  it('stops the answer to send the first message now, and sends it itself when none runs', async () => {
    api.waiting = [item(1, 'And BANKNIFTY?')]
    const running = renderQueue()
    await waitFor(() => expect(running.result.current.items).toHaveLength(1))

    act(() => running.result.current.sendNow(running.result.current.items[0]))
    expect(running.props.stop).toHaveBeenCalledTimes(1)
    expect(api.deleted).toEqual([])
    running.unmount()

    const idle = renderQueue({ running: false })
    await waitFor(() => expect(idle.result.current.items).toHaveLength(1))
    act(() => idle.result.current.sendNow(idle.result.current.items[0]))

    await waitFor(() => expect(idle.props.send).toHaveBeenCalledWith('And BANKNIFTY?'))
    expect(api.deleted).toEqual([1])
  })

  describe('on an engine', () => {
    it('sends a message typed mid-answer into the answer', async () => {
      const { result } = renderQueue({ steers: true })
      await waitFor(() => expect(result.current.items).toEqual([]))

      act(() => result.current.queue('And BANKNIFTY?', { trading_enabled: false }))

      await waitFor(() => expect(api.steered).toEqual([10]))
      expect(result.current.error).toBeNull()
    })

    it('leaves a message typed behind others waiting, in its turn', async () => {
      api.waiting = [item(1, 'First')]
      const { result } = renderQueue({ steers: true })
      await waitFor(() => expect(result.current.items).toHaveLength(1))

      act(() => result.current.queue('Second', { trading_enabled: false }))

      await waitFor(() => expect(result.current.items).toHaveLength(2))
      expect(api.steered).toEqual([])
    })

    it('sends the first message now without stopping the answer', async () => {
      api.waiting = [item(1, 'And BANKNIFTY?')]
      const { result, props } = renderQueue({ steers: true })
      await waitFor(() => expect(result.current.items).toHaveLength(1))

      act(() => result.current.sendNow(result.current.items[0]))

      await waitFor(() => expect(result.current.items).toEqual([]))
      expect(api.steered).toEqual([1])
      expect(props.stop).not.toHaveBeenCalled()
    })

    it('says so when the answer cannot take the message, which keeps waiting', async () => {
      api.waiting = [item(1, 'And BANKNIFTY?')]
      api.takes = false
      const { result } = renderQueue({ steers: true })
      await waitFor(() => expect(result.current.items).toHaveLength(1))

      act(() => result.current.sendNow(result.current.items[0]))

      await waitFor(() => expect(result.current.error).toBe(NOT_TAKEN_NOW))
      expect(result.current.items).toHaveLength(1)
    })
  })
})
