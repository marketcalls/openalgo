import { renderHook } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { InboxItem, InboxView } from '@/api/agent'
import { nextAfter, useInboxNotices } from './inbox'

const shown = vi.hoisted(() => ({ notices: [] as { title: string; tag: string }[] }))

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
    const { rerender } = renderHook(({ listed }) => useInboxNotices(listed), {
      initialProps: { listed: view([item(1)]) },
    })
    expect(shown.notices).toEqual([])

    rerender({ listed: view([item(2, { kind: 'question' }), item(1)]) })

    expect(shown.notices).toEqual([
      expect.objectContaining({ title: 'A bot asks you', tag: 'agent-inbox-2' }),
    ])
  })

  it('never notifies of a request the trader made in a chat they are in', () => {
    const { rerender } = renderHook(({ listed }) => useInboxNotices(listed), {
      initialProps: { listed: view([]) },
    })

    rerender({ listed: view([item(3, { origin: 'chat' })]) })

    expect(shown.notices).toEqual([])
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
