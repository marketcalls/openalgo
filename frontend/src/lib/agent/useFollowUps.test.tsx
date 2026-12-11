import { describe, expect, it, vi } from 'vitest'
import { act, renderHook } from '@/test/test-utils'
import { useAnswerAfterTurn } from './useFollowUps'

describe('useAnswerAfterTurn', () => {
  it('sends a card answer at once when no turn runs', () => {
    const send = vi.fn()
    const { result } = renderHook(() => useAnswerAfterTurn(false, send))

    act(() => result.current('A: NIFTY'))

    expect(send).toHaveBeenCalledWith('A: NIFTY')
  })

  it('holds a card answer given while the turn that asked ends, and sends it once it has', () => {
    const send = vi.fn()
    const { result, rerender } = renderHook(
      ({ running }: { running: boolean }) => useAnswerAfterTurn(running, send),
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
