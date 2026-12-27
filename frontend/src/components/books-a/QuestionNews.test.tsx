import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { act, render, screen } from '@/test/test-utils'
import { QuestionNews } from './QuestionNews'

const FAILED = 'The positions could not be refreshed since 02:30:00 pm.'
const quantities = (all: Record<string, number>) => new Map(Object.entries(all))
const heard = () => screen.getByRole('status').textContent
const after = (ms: number) => act(() => vi.advanceTimersByTime(ms))

describe('what a screen reader hears of an open question', () => {
  beforeEach(() => {
    vi.useFakeTimers()
  })
  afterEach(() => {
    vi.useRealTimers()
  })

  function ask(first: Record<string, number>) {
    const { rerender } = render(<QuestionNews quantities={quantities(first)} unsure={null} />)
    return (next: Record<string, number>, unsure: string | null = null) =>
      rerender(<QuestionNews quantities={quantities(next)} unsure={unsure} />)
  }

  it('is nothing until something changes, then the change at once', () => {
    const show = ask({ SBIN: 150 })
    show({ SBIN: 150 })
    after(20000)
    expect(heard()).toBe('')
    show({ SBIN: 151 })
    after(0)
    expect(heard()).toBe('SBIN is now 151.')
  })

  it('is one sentence in five seconds, with the latest quantity, however busy the market', () => {
    const show = ask({ SBIN: 150 })
    const sentences = new Set<string | null>()
    for (let quantity = 151; quantity <= 195; quantity += 1) {
      show({ SBIN: quantity })
      after(200)
      sentences.add(heard())
    }
    expect([...sentences]).toEqual(['SBIN is now 151.', 'SBIN is now 175.'])
    after(5000)
    expect(heard()).toBe('SBIN is now 195.')
  })

  it('names up to three positions, new and closed ones too, and counts more than that', () => {
    const show = ask({ SBIN: 150, INFY: -10, TCS: 5 })
    show({ SBIN: 150, TCS: 6, ITC: 40 })
    after(0)
    expect(heard()).toBe('INFY is closed. TCS is now 6. ITC is now 40.')
    show({ SBIN: 1, TCS: 2, ITC: 3, LT: 4 })
    after(5000)
    expect(heard()).toBe('4 quantities changed.')
  })

  it('is the failed refresh once, and that it works again', () => {
    const show = ask({ SBIN: 150 })
    show({ SBIN: 150 }, FAILED)
    after(0)
    expect(heard()).toBe(FAILED)
    show({ SBIN: 150 }, FAILED)
    show({ SBIN: 154 })
    after(4000)
    expect(heard()).toBe(FAILED)
    after(1000)
    expect(heard()).toBe('The positions are refreshed. SBIN is now 154.')
  })
})
