import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { renderHook, waitFor } from '@testing-library/react'
import type { ReactNode } from 'react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { InboxReadTarget, InboxView } from '@/api/agent'
import { useReadOpenChat } from './inbox'

const server = vi.hoisted(() => ({
  view: { rows: [], unread: 0, unread_chats: [] } as InboxView,
  read: [] as InboxReadTarget[],
}))

vi.mock('@/api/agent', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/api/agent')>()),
  getInbox: async () => server.view,
  markInboxRead: async (target: InboxReadTarget) => {
    server.read.push(target)
  },
}))

function opened(conversationId: number) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={client}>{children}</QueryClientProvider>
  )
  return renderHook(() => useReadOpenChat(conversationId), { wrapper })
}

beforeEach(() => {
  server.read = []
})

describe('useReadOpenChat', () => {
  it('marks the open chat read when its unread line is older than the listed ones', async () => {
    server.view = { rows: [], unread: 1, unread_chats: [41] }

    opened(41)

    await waitFor(() => expect(server.read).toEqual([{ conversation_id: 41 }]))
  })

  it('asks nothing when the open chat has no unread line', async () => {
    server.view = { rows: [], unread: 1, unread_chats: [7] }

    const { result } = opened(41)

    await waitFor(() => expect(result.current).toBeUndefined())
    expect(server.read).toEqual([])
  })
})
