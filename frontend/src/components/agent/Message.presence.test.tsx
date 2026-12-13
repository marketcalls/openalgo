import { act, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { _resetLiveStatusForTests, putTurnStatus } from '@/lib/agent/liveStatus'
import { createAgentMessage } from '@/lib/agent/useAgentStream'
import { Message } from './Message'
import { MASCOT_STANDS_MS } from './TurnStatusLine'

afterEach(() => {
  vi.useRealTimers()
  _resetLiveStatusForTests()
})

describe("a running turn's status line", () => {
  it('shows the bot in its colour thinking, then its working dots', () => {
    vi.useFakeTimers()
    const empty = createAgentMessage('assistant', '', { streaming: true })
    const { container } = render(<Message message={empty} mascotColor="#12ab34" />)

    const line = screen.getByTestId('turn-status')
    expect(line).toHaveTextContent('Thinking')
    expect(line.querySelector('svg')).toHaveAttribute('data-mascot-state', 'thinking')
    expect(container.querySelector('[id$="-fill"] stop:nth-child(2)')).toHaveAttribute(
      'stop-color',
      '#12ab34'
    )

    act(() => vi.advanceTimersByTime(MASCOT_STANDS_MS))
    act(() => vi.advanceTimersByTime(300))
    const dots = screen.getByTestId('working-dots')
    expect(dots.firstElementChild).toHaveStyle({ backgroundColor: '#12ab34' })
  })

  it('stays for the whole turn, saying what the bot does in plain words', () => {
    vi.useFakeTimers()
    const running = createAgentMessage('assistant', 'Let me check.', {
      streaming: true,
      tools: [{ id: 'a', name: 'get_positions', args: {}, ok: true, result: [] }],
    })
    render(<Message message={running} />)

    act(() => {
      putTurnStatus(running.id, { phrase: 'Looking at your positions', step: 'account' })
      vi.advanceTimersByTime(20)
    })

    const line = screen.getByTestId('turn-status')
    expect(line).toHaveTextContent('Looking at your positions')
    expect(line).not.toHaveTextContent('get_positions')
  })

  it('is gone once the turn ends', () => {
    const finished = createAgentMessage('assistant', 'Done.', { streaming: false })
    render(<Message message={finished} />)
    expect(screen.queryByTestId('turn-status')).toBeNull()
  })
})
