import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import type { ReactNode } from 'react'
import { describe, expect, it, vi } from 'vitest'
import { act, renderHook } from '@/test/test-utils'
import { createAgentMessage } from './useAgentStream'
import { useFollowUps, useNextTurns } from './useFollowUps'

vi.mock('@/components/socket/SocketProvider', async () => {
  const { testSocket } = await import('@/test/fakeSocket')
  return { useSocketContext: () => ({ socket: testSocket, playAlertSound: () => {} }) }
})

vi.mock('@/api/agent', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/api/agent')>()),
  listQueued: vi.fn(async () => []),
}))

function steersWhileRunning(origin: 'routine' | null): boolean {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={client}>{children}</QueryClientProvider>
  )
  const messages = [
    createAgentMessage('user', 'Check the NIFTY breakout', { origin }),
    createAgentMessage('assistant', '', { streaming: true }),
  ]
  const { result } = renderHook(
    () =>
      useFollowUps({
        conversationId: 7,
        running: true,
        messages,
        reopen: vi.fn(),
        tradingEnabled: false,
        effort: 'off',
        followUpDefault: 'steer',
      }),
    { wrapper }
  )
  return result.current.steers
}

describe('useFollowUps', () => {
  it("offers to steer the trader's own turn, and only to queue beside a routine's run", () => {
    expect(steersWhileRunning(null)).toBe(true)
    expect(steersWhileRunning('routine')).toBe(false)
  })
})

function nextTurns(running: boolean, chat: number | null = 7) {
  const send = vi.fn()
  const hook = renderHook(
    (props: { running: boolean; chat: number | null }) =>
      useNextTurns(props.running, props.chat, send),
    { initialProps: { running, chat } }
  )
  return { send, hook }
}

describe('useNextTurns', () => {
  it('sends a card answer or a view message at once when no turn runs', () => {
    const { send, hook } = nextTurns(false)

    let taken = false
    act(() => hook.result.current.answer('A: NIFTY'))
    act(() => {
      taken = hook.result.current.fromView('Explain this diagram')
    })

    expect(taken).toBe(true)
    expect(send.mock.calls).toEqual([['A: NIFTY'], ['Explain this diagram']])
  })

  it('holds a card answer given while the turn that asked ends, and sends it once it has', () => {
    const { send, hook } = nextTurns(true)

    act(() => hook.result.current.answer('A: NIFTY'))
    expect(send).not.toHaveBeenCalled()
    hook.rerender({ running: false, chat: 7 })

    expect(send.mock.calls).toEqual([['A: NIFTY']])
    hook.rerender({ running: true, chat: 7 })
    hook.rerender({ running: false, chat: 7 })
    expect(send).toHaveBeenCalledTimes(1)
  })

  it('holds one view message while a turn runs, refuses another, and sends the held one when it ends', () => {
    const { send, hook } = nextTurns(true)

    const answers: boolean[] = []
    act(() => {
      answers.push(hook.result.current.fromView('first'))
      answers.push(hook.result.current.fromView('second'))
    })
    expect(answers).toEqual([true, false])
    expect(send).not.toHaveBeenCalled()

    hook.rerender({ running: false, chat: 7 })
    expect(send.mock.calls).toEqual([['first']])

    hook.rerender({ running: true, chat: 7 })
    act(() => {
      answers.push(hook.result.current.fromView('third'))
    })
    expect(answers[2]).toBe(true)
  })

  it('sends a held card answer and a held view message as two turns, oldest first', () => {
    const { send, hook } = nextTurns(true)

    act(() => {
      hook.result.current.fromView('From the view')
      hook.result.current.answer('A: NIFTY')
    })
    hook.rerender({ running: false, chat: 7 })
    expect(send.mock.calls).toEqual([['From the view']])

    hook.rerender({ running: true, chat: 7 })
    expect(send).toHaveBeenCalledTimes(1)
    hook.rerender({ running: false, chat: 7 })
    expect(send.mock.calls).toEqual([['From the view'], ['A: NIFTY']])
  })

  it('never sends what is held for one chat into another', () => {
    const { send, hook } = nextTurns(true)

    act(() => {
      hook.result.current.fromView('For chat 7')
      hook.result.current.answer('A: chat 7')
    })
    hook.rerender({ running: false, chat: 8 })
    hook.rerender({ running: false, chat: 8 })

    expect(send).not.toHaveBeenCalled()
    let taken = false
    act(() => {
      taken = hook.result.current.fromView('For chat 8')
    })
    expect(taken).toBe(true)
    expect(send.mock.calls).toEqual([['For chat 8']])
  })

  it('keeps what is held for a chat, and sends it once that chat is open and idle again', () => {
    const { send, hook } = nextTurns(true)

    act(() => {
      hook.result.current.fromView('For chat 7')
    })
    hook.rerender({ running: false, chat: 8 })
    hook.rerender({ running: true, chat: 7 })
    expect(send).not.toHaveBeenCalled()
    let second = true
    act(() => {
      second = hook.result.current.fromView('Another for chat 7')
    })
    expect(second).toBe(false)

    hook.rerender({ running: false, chat: 7 })
    expect(send.mock.calls).toEqual([['For chat 7']])
  })
})
