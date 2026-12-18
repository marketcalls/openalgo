import { act, render, renderHook, screen } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { FACE_CENTRE } from '@/lib/agent/mascot/face'
import { BODY_SHAPES, faceTransform } from '@/lib/agent/mascot/shapes'
import { useTurnBeat } from '@/lib/agent/mascot/useTurnBeat'
import { Mascot } from './Mascot'

let frames: FrameRequestCallback[] = []
let now = 0

function advance(ms: number) {
  const end = now + ms
  while (now < end) {
    now += 16
    vi.advanceTimersByTime(16)
    const due = frames
    frames = []
    for (const callback of due) callback(now)
  }
}

function setReducedMotion(reduced: boolean) {
  vi.mocked(window.matchMedia).mockImplementation(
    (query: string) =>
      ({
        matches: reduced && query.includes('reduce'),
        media: query,
        addEventListener: vi.fn(),
        removeEventListener: vi.fn(),
      }) as unknown as MediaQueryList
  )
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
  setReducedMotion(false)
})

afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

function bodyTransform(container: HTMLElement): string | null {
  return container.querySelector('[data-part="body"]')?.getAttribute('transform') ?? null
}

describe('Mascot', () => {
  it('is decorative without a label and an image with one', () => {
    const { container, rerender } = render(<Mascot size={32} color="green" />)
    expect(container.querySelector('svg')).toHaveAttribute('aria-hidden', 'true')

    rerender(<Mascot size={32} color="green" label="Scalper" />)
    expect(screen.getByRole('img', { name: 'Scalper' })).toBeInTheDocument()
  })

  it('shades its body in its colour', () => {
    const { container } = render(<Mascot size={32} color="#12ab34" />)
    const stops = Array.from(container.querySelectorAll('[id$="-fill"] stop'))
    expect(stops[1]).toHaveAttribute('stop-color', '#12ab34')
  })

  it.each([
    ['ghost', 'ghost'],
    [null, 'candle'],
    ['triangle', 'candle'],
  ] as const)('wears the body %s names, with its face placed on it', (shape, worn) => {
    const { container } = render(<Mascot size={64} shape={shape} />)

    const svg = container.querySelector('svg')
    expect(svg).toHaveAttribute('data-mascot-shape', worn)
    expect(svg?.querySelector('[data-part="shapes"] path')).toHaveAttribute(
      'd',
      BODY_SHAPES[worn].d
    )
    expect(svg?.querySelector('[data-part="face"]')?.parentElement).toHaveAttribute(
      'transform',
      faceTransform(BODY_SHAPES[worn].face, [FACE_CENTRE.x, FACE_CENTRE.y])
    )
  })

  it('moves while it works and holds still at rest', () => {
    const { container, rerender } = render(<Mascot size={64} state="working" />)
    advance(300)
    const early = bodyTransform(container)
    advance(300)
    expect(bodyTransform(container)).not.toBe(early)

    rerender(<Mascot size={64} state="idle" />)
    advance(1500)
    const rested = bodyTransform(container)
    advance(500)
    expect(bodyTransform(container)).toBe(rested)
    expect(frames).toHaveLength(0)
  })

  it('plays a beat for a moment, then rests again', () => {
    const { container, rerender } = render(<Mascot size={64} state="idle" />)
    advance(100)
    rerender(<Mascot size={64} state="idle" beat={{ kind: 'success', nonce: 1 }} />)
    advance(400)
    const during = bodyTransform(container)
    advance(200)
    expect(bodyTransform(container)).not.toBe(during)

    advance(2500)
    expect(frames).toHaveLength(0)
  })

  it('stays still when motion is reduced', () => {
    setReducedMotion(true)
    const { container } = render(<Mascot size={64} state="celebrate" />)
    advance(400)
    const first = bodyTransform(container)
    advance(400)
    expect(bodyTransform(container)).toBe(first)
    expect(container.querySelectorAll('[data-part="effects"] line')).toHaveLength(0)
  })

  it('throws confetti while it celebrates at a size that shows it', () => {
    const { container } = render(<Mascot size={96} state="celebrate" />)
    advance(200)
    expect(container.querySelectorAll('[data-part="effects"] line').length).toBeGreaterThan(0)
  })

  it('stops drawing once it is gone', () => {
    const { unmount } = render(<Mascot size={64} state="working" />)
    advance(100)
    unmount()
    advance(100)
    expect(frames).toHaveLength(0)
  })
})

describe('useTurnBeat', () => {
  it('turns the head for a new bot, alerts on a failure and celebrates a turn that ended well', () => {
    const { result, rerender } = renderHook(
      ({ running, bot, failed }) => useTurnBeat(running, bot, failed),
      { initialProps: { running: false, bot: 'builtin', failed: false } }
    )
    expect(result.current).toBeNull()

    rerender({ running: false, bot: '7', failed: false })
    expect(result.current).toEqual({ kind: 'switch', nonce: 1 })

    rerender({ running: true, bot: '7', failed: false })
    expect(result.current?.nonce).toBe(1)
    rerender({ running: false, bot: '7', failed: false })
    expect(result.current).toEqual({ kind: 'celebrate', nonce: 2 })

    act(() => rerender({ running: true, bot: '7', failed: false }))
    rerender({ running: false, bot: '7', failed: true })
    expect(result.current).toEqual({ kind: 'alert', nonce: 3 })
  })
})
