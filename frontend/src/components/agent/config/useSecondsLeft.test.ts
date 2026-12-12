import { act, renderHook } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { formatCountdown } from './deviceSignIn'
import { useSecondsLeft } from './useSecondsLeft'

const NOW_MS = 1_800_000_000_000
const NOW_S = NOW_MS / 1000

beforeEach(() => {
  vi.useFakeTimers()
  vi.setSystemTime(NOW_MS)
})

afterEach(() => {
  vi.useRealTimers()
})

describe('useSecondsLeft', () => {
  it('counts down once a second and stops its timer at zero', () => {
    const { result } = renderHook(() => useSecondsLeft(NOW_S + 3))
    expect(result.current).toBe(3)
    expect(vi.getTimerCount()).toBe(1)

    act(() => {
      vi.advanceTimersByTime(1000)
    })
    expect(result.current).toBe(2)

    act(() => {
      vi.advanceTimersByTime(2000)
    })
    expect(result.current).toBe(0)
    expect(vi.getTimerCount()).toBe(0)
  })

  it('starts no timer without a deadline or once it has passed', () => {
    const none = renderHook(() => useSecondsLeft(null))
    expect(none.result.current).toBeNull()
    const past = renderHook(() => useSecondsLeft(NOW_S - 5))
    expect(past.result.current).toBe(0)
    expect(vi.getTimerCount()).toBe(0)
  })

  it('clears its timer when the countdown goes away', () => {
    const { unmount } = renderHook(() => useSecondsLeft(NOW_S + 600))
    expect(vi.getTimerCount()).toBe(1)

    unmount()

    expect(vi.getTimerCount()).toBe(0)
  })
})

describe('formatCountdown', () => {
  it('reads as minutes and seconds', () => {
    expect(formatCountdown(600)).toBe('10:00')
    expect(formatCountdown(599)).toBe('9:59')
    expect(formatCountdown(5)).toBe('0:05')
  })
})
