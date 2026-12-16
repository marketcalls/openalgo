import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import type { ReactNode } from 'react'
import { describe, expect, it, vi } from 'vitest'
import { act, renderHook } from '@/test/test-utils'
import { createAgentMessage } from './useAgentStream'
import { useAnswerAfterTurn, useFollowUps, useViewMessage } from './useFollowUps'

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

describe('useAnswerAfterTurn', () => {
  it('sends a card answer at once when no turn runs', () => {
    const send = vi.fn()
    const { result } = renderHook(() => useAnswerAfterTurn(false, 7, send))

    act(() => result.current('A: NIFTY'))

    expect(send).toHaveBeenCalledWith('A: NIFTY')
  })

  it('holds a card answer given while the turn that asked ends, and sends it once it has', () => {
    const send = vi.fn()
    const { result, rerender } = renderHook(
      ({ running }: { running: boolean }) => useAnswerAfterTurn(running, 7, send),
      { initialProps: { running: true } }
    )

    act(() => result.current('A: NIFTY'))
    expect(send).not.toHaveBeenCalled()
    rerender({ running: false })

    expect(send).toHaveBeenCalledTimes(1)
    expect(send).toHaveBeenCalledWith('A: NIFTY')
    rerender({ running: true })
    rerender({ running: false })
    expect(send).toHaveBeenCalledTimes(1)
  })
})

describe('useViewMessage', () => {
  it('sends a view message at once when no turn runs', () => {
    const send = vi.fn()
    const { result } = renderHook(() => useViewMessage(false, 7, send))

    let taken = false
    act(() => {
      taken = result.current('Explain this diagram')
    })

    expect(taken).toBe(true)
    expect(send).toHaveBeenCalledWith('Explain this diagram')
  })

  it('holds one message while a turn runs, refuses another, and sends the held one when it ends', () => {
    const send = vi.fn()
    const { result, rerender } = renderHook(
      ({ running }: { running: boolean }) => useViewMessage(running, 7, send),
      { initialProps: { running: true } }
    )

    const answers: boolean[] = []
    act(() => {
      answers.push(result.current('first'))
      answers.push(result.current('second'))
    })
    expect(answers).toEqual([true, false])
    expect(send).not.toHaveBeenCalled()

    rerender({ running: false })
    expect(send).toHaveBeenCalledTimes(1)
    expect(send).toHaveBeenCalledWith('first')

    rerender({ running: true })
    act(() => {
      answers.push(result.current('third'))
    })
    expect(answers[2]).toBe(true)
  })

  it('drops a held message when the trader opens another chat before the turn ends', () => {
    const send = vi.fn()
    const { result, rerender } = renderHook(
      ({ running, chat }: { running: boolean; chat: number | null }) =>
        useViewMessage(running, chat, send),
      { initialProps: { running: true, chat: 7 as number | null } }
    )

    act(() => {
      result.current('For chat 7')
    })
    rerender({ running: false, chat: 8 })
    rerender({ running: false, chat: 8 })

    expect(send).not.toHaveBeenCalled()
    let taken = false
    act(() => {
      taken = result.current('For chat 8')
    })
    expect(taken).toBe(true)
    expect(send).toHaveBeenCalledWith('For chat 8')
  })
})
