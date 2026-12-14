import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, renderHook, waitFor } from '@testing-library/react'
import type { ReactNode } from 'react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { InboxItem, InboxView } from '@/api/agent'
import { nextAfter, useInbox, useInboxNotices } from './inbox'

const shown = vi.hoisted(() => ({ notices: [] as { title: string; tag: string }[] }))

const server = vi.hoisted(() => ({
  view: { rows: [], count: 0 } as InboxView,
  dismissing: null as Promise<void> | null,
}))

vi.mock('@/api/agent', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/api/agent')>()),
  getInbox: async () => server.view,
  dismissInboxItem: async () => {
    await server.dismissing
  },
}))

vi.mock('@/lib/trading/alertNotify', () => ({
  notifyIfHidden: (notice: { title: string; tag: string }) => {
    shown.notices.push(notice)
    return true
  },
}))

function item(id: number, values: Partial<InboxItem> = {}): InboxItem {
  return {
    id,
    bot_id: null,
    conversation_id: 7,
    kind: 'approval',
    origin: 'routine',
    subject: 'Morning scan',
    text: 'Buy 10 INFY.',
    card: {},
    run_id: null,
    request_id: null,
    routine_id: null,
    state: 'open',
    expires_at: null,
    settled_at: null,
    outcome: null,
    created_at: '2026-12-07T03:51:00+00:00',
    ...values,
  }
}

const view = (rows: InboxItem[]): InboxView => ({ rows, count: rows.length })

beforeEach(() => {
  shown.notices = []
})

afterEach(() => {
  vi.restoreAllMocks()
})

describe('useInboxNotices', () => {
  it('notifies of items that arrive after the page loaded, never of those already there', () => {
    const { rerender } = renderHook(({ listed }) => useInboxNotices(listed, true), {
      initialProps: { listed: view([item(1)]) },
    })
    expect(shown.notices).toEqual([])

    rerender({ listed: view([item(2, { kind: 'question' }), item(1)]) })

    expect(shown.notices).toEqual([
      expect.objectContaining({ title: 'A bot asks you', tag: 'agent-inbox-2' }),
    ])
  })

  it('never notifies of the items a first read finds, even in a hidden tab', () => {
    const { rerender } = renderHook(({ listed, ready }) => useInboxNotices(listed, ready), {
      initialProps: { listed: view([]), ready: false },
    })

    rerender({ listed: view([item(1), item(2, { kind: 'question' })]), ready: true })
    expect(shown.notices).toEqual([])

    rerender({ listed: view([item(3), item(1), item(2)]), ready: true })
    expect(shown.notices).toEqual([expect.objectContaining({ tag: 'agent-inbox-3' })])
  })

  it('says an alert channel stopped when WhatsApp logged OpenAlgo out', () => {
    const { rerender } = renderHook(({ listed }) => useInboxNotices(listed, true), {
      initialProps: { listed: view([]) },
    })

    rerender({
      listed: view([item(4, { kind: 'channel', origin: 'channel', conversation_id: null })]),
    })

    expect(shown.notices).toEqual([
      expect.objectContaining({ title: 'An alert channel stopped', tag: 'agent-inbox-4' }),
    ])
  })

  it('never notifies of a request the trader made in a chat they are in', () => {
    const { rerender } = renderHook(({ listed }) => useInboxNotices(listed, true), {
      initialProps: { listed: view([]) },
    })

    rerender({ listed: view([item(3, { origin: 'chat' })]) })

    expect(shown.notices).toEqual([])
  })
})

describe('useInbox', () => {
  it('counts a dismissal on its way as the item being sent', async () => {
    const failed = item(4, { kind: 'failed' })
    server.view = view([failed])
    let release = () => {}
    server.dismissing = new Promise<void>((resolve) => {
      release = resolve
    })
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    const { result } = renderHook(() => useInbox(), {
      wrapper: ({ children }: { children: ReactNode }) => (
        <QueryClientProvider client={client}>{children}</QueryClientProvider>
      ),
    })
    await waitFor(() => expect(result.current.ready).toBe(true))

    let dismissed: Promise<boolean> = Promise.resolve(false)
    act(() => {
      dismissed = result.current.dismiss(failed)
    })

    await waitFor(() => expect(result.current.sending).toBe(4))
    release()
    expect(await dismissed).toBe(true)
  })
})

describe('nextAfter', () => {
  it('opens the item after the answered one, else the one before, else none', () => {
    const rows = [item(1), item(2), item(3)]

    expect(nextAfter(rows, 2)?.id).toBe(3)
    expect(nextAfter(rows, 3)?.id).toBe(2)
    expect(nextAfter([item(1)], 1)).toBeNull()
  })
})
