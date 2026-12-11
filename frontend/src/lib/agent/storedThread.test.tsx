import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, renderHook, waitFor } from '@testing-library/react'
import type { ReactNode } from 'react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { ConversationDetail, InboxItem, InboxView } from '@/api/agent'
import {
  conversationPlace,
  readPanelChat,
  showsWaiting,
  useAnsweredElsewhere,
  useOpenStored,
} from './storedThread'
import type { AgentMessage } from './useAgentStream'

let view: InboxView = { rows: [], count: 0 }
const reads: number[] = []
let reading: Promise<void> | null = null

vi.mock('@/api/agent', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/api/agent')>()),
  getInbox: async () => view,
  getConversation: async (id: number) => {
    reads.push(id)
    await reading
    if (id === 404) throw new Error('gone')
    return { conversation: { id, running: false }, messages: [], openRequests: [] }
  },
}))

function item(id: number, conversation: number): InboxItem {
  return { id, conversation_id: conversation, kind: 'approval' } as unknown as InboxItem
}

function message(overrides: Partial<AgentMessage>): AgentMessage {
  return {
    role: 'assistant',
    pending: null,
    questions: [],
    ...overrides,
  } as unknown as AgentMessage
}

const WAITING = [message({ pending: { runId: 'r1' } as AgentMessage['pending'] })]

function wrapper() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return {
    client,
    wrapper: ({ children }: { children: ReactNode }) => (
      <QueryClientProvider client={client}>{children}</QueryClientProvider>
    ),
  }
}

beforeEach(() => {
  view = { rows: [], count: 0 }
  reads.length = 0
  reading = null
})

describe('where a conversation is answered', () => {
  it("opens the Trading page's panel for a chart conversation and the chat otherwise", () => {
    expect(conversationPlace(41, 'chart')).toBe('/trading?agent_chat=41')
    expect(conversationPlace(41, 'chat')).toBe('/agent/c/41')
    expect(conversationPlace(41, null)).toBe('/agent/c/41')
  })

  it('reads the panel conversation an address asks for, and nothing else', () => {
    expect(readPanelChat(new URLSearchParams('agent_chat=41'))).toBe(41)
    expect(readPanelChat(new URLSearchParams('agent_chat=x'))).toBeNull()
    expect(readPanelChat(new URLSearchParams('agent_chat=-2'))).toBeNull()
    expect(readPanelChat(new URLSearchParams('symbol=SBIN'))).toBeNull()
  })
})

describe('showsWaiting', () => {
  it('is a paused call, or questions the last answer asked', () => {
    expect(showsWaiting(WAITING)).toBe(true)
    expect(showsWaiting([message({ questions: [{ id: 'q' }] as AgentMessage['questions'] })])).toBe(
      true
    )
    expect(
      showsWaiting([
        message({ questions: [{ id: 'q' }] as AgentMessage['questions'] }),
        message({ role: 'user' }),
      ])
    ).toBe(false)
    expect(showsWaiting([message({})])).toBe(false)
  })
})

describe('useAnsweredElsewhere', () => {
  function follow(messages: AgentMessage[], running = false) {
    const reopen = vi.fn()
    const { client, wrapper: Wrapper } = wrapper()
    const hook = renderHook(
      (props: { messages: AgentMessage[]; running: boolean }) =>
        useAnsweredElsewhere({ conversationId: 7, reopen, ...props }),
      { wrapper: Wrapper, initialProps: { messages, running } }
    )
    return { reopen, client, hook }
  }

  it('reads the conversation again once its item settles somewhere else', async () => {
    view = { rows: [item(1, 7), item(2, 9)], count: 2 }
    const { reopen, client } = follow(WAITING)
    await waitFor(() => expect(client.getQueryData(['agent', 'inbox'])).toBeTruthy())

    view = { rows: [item(2, 9)], count: 1 }
    await client.invalidateQueries()

    await waitFor(() => expect(reopen).toHaveBeenCalledTimes(1))
    expect(reads).toEqual([7])
    expect(reopen.mock.calls[0][0]).toBe(7)
  })

  it('leaves the thread alone when the item settled from it, or another chat changed', async () => {
    view = { rows: [item(1, 7), item(2, 9)], count: 2 }
    const answeredHere = follow([message({ role: 'user' })])
    await waitFor(() => expect(answeredHere.client.getQueryData(['agent', 'inbox'])).toBeTruthy())

    view = { rows: [item(1, 7)], count: 1 }
    await answeredHere.client.invalidateQueries()
    view = { rows: [], count: 0 }
    await answeredHere.client.invalidateQueries()

    await waitFor(() => expect(answeredHere.client.isFetching()).toBe(0))
    expect(answeredHere.reopen).not.toHaveBeenCalled()
    expect(reads).toEqual([])
  })

  it('never puts the stored chat over a turn that started during its read', async () => {
    let release = () => {}
    reading = new Promise<void>((resolve) => {
      release = resolve
    })
    view = { rows: [item(1, 7)], count: 1 }
    const { reopen, client, hook } = follow(WAITING)
    await waitFor(() => expect(client.getQueryData(['agent', 'inbox'])).toBeTruthy())

    view = { rows: [], count: 0 }
    await client.invalidateQueries()
    await waitFor(() => expect(reads).toEqual([7]))
    hook.rerender({ messages: [...WAITING, message({ role: 'user' })], running: true })
    await act(async () => {
      release()
      await new Promise((resolve) => setTimeout(resolve, 0))
    })

    expect(reopen).not.toHaveBeenCalled()
  })

  it('never reads again on the first listing it sees', async () => {
    view = { rows: [], count: 0 }
    const { reopen, client } = follow(WAITING)

    await waitFor(() => expect(client.getQueryData(['agent', 'inbox'])).toBeTruthy())

    expect(reopen).not.toHaveBeenCalled()
  })
})

describe('useOpenStored', () => {
  it('opens the conversation an address names once, and says when it cannot', async () => {
    const reopen = vi.fn()
    const opened = vi.fn()
    const { wrapper: Wrapper } = wrapper()

    const { rerender } = renderHook(
      ({ id }: { id: number | null }) => useOpenStored(id, reopen, opened),
      { wrapper: Wrapper, initialProps: { id: 41 as number | null } }
    )
    await waitFor(() => expect(opened).toHaveBeenCalledWith(null))
    expect(reopen.mock.calls[0][0]).toBe(41)
    expect((reopen.mock.calls[0][1] as ConversationDetail).conversation.id).toBe(41)

    rerender({ id: 404 })

    await waitFor(() => expect(opened).toHaveBeenCalledTimes(2))
    expect(opened.mock.calls[1][0]).toMatch(/Could not open that conversation/)
    expect(reopen).toHaveBeenCalledTimes(1)
  })
})
