import { renderHook } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { useStampedIds } from './timeStamps'

const AT = Date.parse('2026-12-13T09:49:00Z')

describe('the ids to stamp while an answer streams', () => {
  it('stay the same set until a message comes, goes or changes its time', () => {
    const asked = { id: 'q', at: AT, content: 'Funds?' }
    const answer = (content: string) => ({ id: 'a', at: AT + 1000, content })
    const { result, rerender } = renderHook(({ messages }) => useStampedIds(messages), {
      initialProps: { messages: [asked, answer('You')] },
    })
    const first = result.current

    rerender({ messages: [asked, answer('You have')] })
    expect(result.current).toBe(first)

    rerender({ messages: [asked, answer('You have'), { id: 'n', at: AT + 3_600_000 }] })
    expect(result.current).not.toBe(first)
    expect([...result.current]).toEqual(['q', 'n'])
  })
})
