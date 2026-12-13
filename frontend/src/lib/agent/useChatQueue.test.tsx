import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import type { ReactNode } from 'react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { ChatMessage, ConversationDetail, QueuedMessage } from '@/api/agent'
import { testSocket as socket } from '@/test/fakeSocket'
import { act, renderHook, waitFor } from '@/test/test-utils'
import { subscribeComposerPrefill } from './composer'
import type { AgentMessage } from './useAgentStream'
import { NOT_TAKEN_NOW, type UseChatQueueOptions, useChatQueue } from './useChatQueue'

vi.mock('@/components/socket/SocketProvider', async () => {
  const { testSocket } = await import('@/test/fakeSocket')
  return { useSocketContext: () => ({ socket: testSocket, playAlertSound: () => {} }) }
})

const CHAT = 7

interface Sent {
  message: string
  follow_up: string
  [key: string]: unknown
}

/** A server that steers what it is asked to while a turn runs and it `takes` messages. */
const api = vi.hoisted(() => ({
  waiting: [] as QueuedMessage[],
  details: [] as ConversationDetail[],
  started: false,
  sent: [] as Sent[],
  steered: [] as string[],
  deleted: [] as number[],
  steeredWaiting: [] as [number, boolean][],
  restarted: [] as [number, boolean][],
  takes: true,
  fails: false,
  nextId: 10,
  gate: null as Promise<void> | null,
}))

vi.mock('@/api/agent', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/api/agent')>()),
  listQueued: async () => api.waiting,
  deleteQueued: async (_id: number, queuedId: number) => {
    api.deleted.push(queuedId)
    api.waiting = api.waiting.filter((entry) => entry.id !== queuedId)
    return api.waiting
  },
  getConversation: async () => api.details.shift() ?? api.details[0],
}))

vi.mock('@/api/agentFollowUps', () => ({
  sendFollowUp: async (_id: number, payload: Sent) => {
    if (api.fails) throw new Error('offline')
    if (api.gate && api.sent.length === 0) {
      api.sent.push(payload)
      await api.gate
    } else {
      api.sent.push(payload)
    }
    const added = item(api.nextId++, payload.message)
    const steer = payload.follow_up === 'steer' && api.takes
    if (steer) api.steered.push(payload.message)
    api.waiting = [...api.waiting, { ...added, steering: steer }]
    return {
      data: added,
      queue: api.waiting,
      action: steer ? 'steer' : 'queue',
      held: null,
      started: api.started,
    }
  },
  steerWaiting: async (_id: number, queuedId: number, all: boolean) => {
    api.steeredWaiting.push([queuedId, all])
    if (api.takes) {
      api.waiting = api.waiting.map((entry) =>
        all || entry.id === queuedId ? { ...entry, steering: true } : entry
      )
    }
    return { steered: api.takes, held: null, started: false, data: api.waiting }
  },
  restartWithWaiting: async (_id: number, queuedId: number, all: boolean) => {
    api.restarted.push([queuedId, all])
    return { steered: false, held: null, started: false, data: api.waiting }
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
  api.sent = []
  api.steered = []
  api.deleted = []
  api.steeredWaiting = []
  api.restarted = []
  api.takes = true
  api.fails = false
  api.nextId = 10
  api.gate = null
})

describe('useChatQueue', () => {
  it('keeps a message queued with its switches and lists it', async () => {
    const { result } = renderQueue()

    act(() =>
      result.current.followUp(
        'And BANKNIFTY?',
        { trading_enabled: false, web_search: false },
        'queue'
      )
    )

    await waitFor(() =>
      expect(result.current.items.map((entry) => entry.content)).toEqual(['And BANKNIFTY?'])
    )
    expect(api.sent).toEqual([
      { trading_enabled: false, web_search: false, message: 'And BANKNIFTY?', follow_up: 'queue' },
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

    act(() => result.current.followUp('And BANKNIFTY?', { trading_enabled: false }, 'steer'))

    await waitFor(() => expect(props.reopen).toHaveBeenCalledTimes(1))
  })

  it('sends every waiting message now when no answer runs, through the server', async () => {
    api.waiting = [item(1, 'And BANKNIFTY?'), item(2, 'And the VIX?')]
    const { result } = renderQueue({ running: false })
    await waitFor(() => expect(result.current.items).toHaveLength(2))

    act(() => result.current.steer(true))

    await waitFor(() => expect(api.steeredWaiting).toEqual([[1, true]]))
  })

  it('stops the answer to send the first waiting message, or all of them', async () => {
    api.waiting = [item(1, 'And BANKNIFTY?'), item(2, 'And the VIX?')]
    const { result } = renderQueue()
    await waitFor(() => expect(result.current.items).toHaveLength(2))

    act(() => result.current.restart(false))
    await waitFor(() => expect(api.restarted).toEqual([[1, false]]))
    act(() => result.current.restart(true))

    await waitFor(() =>
      expect(api.restarted).toEqual([
        [1, false],
        [1, true],
      ])
    )
  })

  it('takes a message back for editing only once the server has deleted it', async () => {
    api.waiting = [item(1, 'And BANKNIFTY?')]
    const { result } = renderQueue()
    await waitFor(() => expect(result.current.items).toHaveLength(1))
    const edited = vi.fn()

    act(() => result.current.remove(result.current.items[0], edited))

    await waitFor(() => expect(edited).toHaveBeenCalledTimes(1))
    expect(api.deleted).toEqual([1])
    expect(result.current.items).toEqual([])
  })

  describe('while the answer runs', () => {
    it('steers a message typed mid-answer into the answer', async () => {
      const { result } = renderQueue()
      await waitFor(() => expect(result.current.items).toEqual([]))

      act(() => result.current.followUp('And BANKNIFTY?', { trading_enabled: false }, 'steer'))

      await waitFor(() => expect(api.steered).toEqual(['And BANKNIFTY?']))
      expect(result.current.items.map((entry) => entry.steering)).toEqual([true])
      expect(result.current.error).toBeNull()
    })

    it('steers a second message typed while the first is still going in', async () => {
      let open = () => {}
      api.gate = new Promise((resolve) => {
        open = resolve
      })
      const { result } = renderQueue()
      await waitFor(() => expect(result.current.items).toEqual([]))

      act(() =>
        result.current.followUp('Also show my positions', { trading_enabled: false }, 'steer')
      )
      await waitFor(() => expect(api.sent).toHaveLength(1))
      act(() => result.current.followUp('And the holdings', { trading_enabled: false }, 'steer'))
      open()

      await waitFor(() =>
        expect(api.steered).toEqual(['Also show my positions', 'And the holdings'])
      )
      expect(api.sent.map((sent) => sent.follow_up)).toEqual(['steer', 'steer'])
    })

    it('steers a message typed while others wait, which keep waiting', async () => {
      api.waiting = [item(1, 'First')]
      const { result } = renderQueue()
      await waitFor(() => expect(result.current.items).toHaveLength(1))

      act(() => result.current.followUp('Second', { trading_enabled: false }, 'steer'))

      await waitFor(() => expect(result.current.items).toHaveLength(2))
      expect(api.steered).toEqual(['Second'])
      expect(result.current.items.map((entry) => entry.steering ?? false)).toEqual([false, true])
    })

    it('steers all waiting messages as one without stopping the answer', async () => {
      api.waiting = [item(1, 'And BANKNIFTY?'), item(2, 'And the VIX?')]
      const { result } = renderQueue()
      await waitFor(() => expect(result.current.items).toHaveLength(2))

      act(() => result.current.steer(true))

      await waitFor(() =>
        expect(result.current.items.map((entry) => entry.steering)).toEqual([true, true])
      )
      expect(api.steeredWaiting).toEqual([[1, true]])
      expect(api.restarted).toEqual([])
    })

    it('steers the next waiting message, past one already steering', async () => {
      api.waiting = [{ ...item(1, 'Going in'), steering: true }, item(2, 'Next')]
      const { result } = renderQueue()
      await waitFor(() => expect(result.current.items).toHaveLength(2))

      act(() => result.current.steer(false))

      await waitFor(() => expect(api.steeredWaiting).toEqual([[2, false]]))
    })

    it('puts a message the server could not take back into the box, with the reason', async () => {
      api.fails = true
      const prefilled: string[] = []
      const unsubscribe = subscribeComposerPrefill((text) => prefilled.push(text), true)
      const { result } = renderQueue()
      await waitFor(() => expect(result.current.items).toEqual([]))

      act(() => result.current.followUp('And BANKNIFTY?', { trading_enabled: false }, 'steer'))

      await waitFor(() => expect(result.current.error).toBe('offline'))
      expect(prefilled).toEqual(['And BANKNIFTY?'])
      unsubscribe()
    })

    it('says so when the answer cannot take the message, which keeps waiting', async () => {
      api.waiting = [item(1, 'And BANKNIFTY?')]
      api.takes = false
      const { result } = renderQueue()
      await waitFor(() => expect(result.current.items).toHaveLength(1))

      act(() => result.current.steer(false))

      await waitFor(() => expect(result.current.error).toBe(NOT_TAKEN_NOW))
      expect(result.current.items).toHaveLength(1)
    })
  })
})
