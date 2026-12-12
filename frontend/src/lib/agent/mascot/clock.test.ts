import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { register } from './clock'

let frames: FrameRequestCallback[] = []
let now = 0

function runFrame() {
  const due = frames
  frames = []
  for (const callback of due) callback(now)
}

beforeEach(() => {
  frames = []
  now = 1000
  vi.useFakeTimers()
  vi.spyOn(performance, 'now').mockImplementation(() => now)
  vi.stubGlobal('requestAnimationFrame', (callback: FrameRequestCallback) => {
    frames.push(callback)
    return frames.length
  })
  vi.stubGlobal('cancelAnimationFrame', () => {
    frames = []
  })
})

afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

describe('the mascot clock', () => {
  it('draws a woken mascot on the next frame and lets it sleep', () => {
    const frame = vi.fn(() => Number.POSITIVE_INFINITY)
    const ticket = register(document.createElement('div'), frame)

    ticket.wake()
    runFrame()
    runFrame()

    expect(frame).toHaveBeenCalledTimes(1)
    ticket.dispose()
  })

  it('waits on a timer for a mascot due later, then draws it on a frame', () => {
    const frame = vi.fn(() => Number.POSITIVE_INFINITY)
    const ticket = register(document.createElement('div'), frame)

    ticket.wake(now + 500)
    expect(frames).toHaveLength(0)
    now += 500
    vi.advanceTimersByTime(500)
    runFrame()

    expect(frame).toHaveBeenCalledTimes(1)
    ticket.dispose()
  })

  it('draws two mascots on one frame', () => {
    const first = vi.fn(() => Number.POSITIVE_INFINITY)
    const second = vi.fn(() => Number.POSITIVE_INFINITY)
    const one = register(document.createElement('div'), first)
    const two = register(document.createElement('div'), second)

    one.wake()
    two.wake()
    expect(frames).toHaveLength(1)
    runFrame()

    expect(first).toHaveBeenCalledOnce()
    expect(second).toHaveBeenCalledOnce()
    one.dispose()
    two.dispose()
  })

  it('draws nothing while the tab is hidden', () => {
    const frame = vi.fn(() => Number.POSITIVE_INFINITY)
    const visibility = vi.spyOn(document, 'visibilityState', 'get').mockReturnValue('hidden')
    const ticket = register(document.createElement('div'), frame)

    ticket.wake()
    runFrame()
    expect(frame).not.toHaveBeenCalled()

    visibility.mockReturnValue('visible')
    document.dispatchEvent(new Event('visibilitychange'))
    runFrame()
    expect(frame).toHaveBeenCalledOnce()
    ticket.dispose()
  })

  it('stops drawing a mascot once it is gone', () => {
    const frame = vi.fn(() => now + 16)
    const ticket = register(document.createElement('div'), frame)

    ticket.wake()
    ticket.dispose()
    runFrame()

    expect(frame).not.toHaveBeenCalled()
  })
})
