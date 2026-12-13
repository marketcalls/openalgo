import { fireEvent, render, screen } from '@testing-library/react'
import { act } from 'react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { userBubbleTone } from '@/lib/agent/userBubble'
import { createAgentMessage } from '@/lib/agent/useAgentStream'
import { Message } from './Message'
import { LONG_PRESS_MS } from './MessageTime'

afterEach(() => vi.useRealTimers())

const AT = Date.parse('2026-12-13T09:49:42Z')
const REFUSAL = { status: 'error', message: 'Margin is short by 1,200.' }

function answer() {
  return createAgentMessage('assistant', 'Checking your funds.You can buy one lot.', {
    reasoning: 'The trader wants a lot of NIFTY.',
    tools: [
      { id: 'a', name: 'get_funds', args: {}, ok: true, result: [], at: 21 },
      { id: 'b', name: 'place_order', args: {}, ok: true, result: REFUSAL, at: 41 },
    ],
  })
}

describe('tool calls in a chat', () => {
  it('hides the steps and the reasoning, and keeps a refused order', () => {
    render(<Message message={answer()} showToolCalls={false} />)

    expect(screen.queryByText('Reasoning')).toBeNull()
    expect(screen.queryByText(/Get funds/)).toBeNull()
    expect(screen.getByTestId('refused-order')).toHaveTextContent(
      'Place order did not go through. Margin is short by 1,200.'
    )
  })

  it.each([
    ['an API model', 'get_funds', 'place_order'],
    ['Claude Code', 'mcp__openalgo__get_funds', 'mcp__openalgo__place_order'],
    ['Codex', 'get_funds', 'place_order'],
  ])('hides the steps of %s the same way', (_kind, read, order) => {
    const turn = createAgentMessage('assistant', 'Done.', {
      tools: [
        { id: 'a', name: read, args: {}, ok: true, result: [] },
        { id: 'b', name: order, args: {}, ok: false, result: REFUSAL },
      ],
    })
    render(<Message message={turn} showToolCalls={false} />)

    expect(screen.queryByText(/Get funds/)).toBeNull()
    expect(screen.getByTestId('refused-order')).toHaveTextContent('Margin is short by 1,200.')
  })

  it('shows the steps and the reasoning when switched on', () => {
    render(<Message message={answer()} showToolCalls />)

    expect(screen.getByText('Reasoning')).toBeInTheDocument()
    expect(screen.queryByTestId('refused-order')).toBeNull()
  })

  it('stacks what the bot said before a step and after it as two messages', () => {
    const { container } = render(<Message message={answer()} showToolCalls={false} />)

    const said = [...container.querySelectorAll('p')].map((node) => node.textContent)
    expect(said).toContain('Checking your funds.')
    expect(said).toContain('You can buy one lot.')
  })
})

describe("the trader's own message", () => {
  it("wears the bot's colour, with text that reads on it", () => {
    const asked = createAgentMessage('user', 'Buy one lot of NIFTY')
    render(<Message message={asked} mascotColor="yellow" colorBubble />)

    const tone = userBubbleTone('yellow')
    const bubble = screen.getByTestId('user-bubble')
    expect(bubble.style.backgroundImage).toContain('linear-gradient(to bottom left')
    expect(bubble.style.color).not.toBe('')
    expect(tone.ink).toBe('#111827')
    expect(bubble).not.toHaveClass('bg-primary')
  })

  it("keeps the theme's colour when switched off", () => {
    render(<Message message={createAgentMessage('user', 'Hi')} mascotColor="yellow" />)

    expect(screen.getByTestId('user-bubble')).toHaveClass('bg-primary')
  })
})

describe('the exact time of a message', () => {
  it('shows on hover and after a long press', () => {
    vi.useFakeTimers()
    const asked = createAgentMessage('user', 'Buy one lot', { at: AT })
    const { container } = render(<Message message={asked} />)
    const root = container.querySelector('[data-message-id]') as HTMLElement

    expect(root).toHaveAttribute('title', '13 Dec 2026, 3:19:42 PM IST')
    fireEvent.pointerDown(root, { pointerType: 'touch' })
    act(() => vi.advanceTimersByTime(LONG_PRESS_MS))

    expect(screen.getByTestId('exact-time')).toHaveTextContent('13 Dec 2026, 3:19:42 PM IST')
  })
})
