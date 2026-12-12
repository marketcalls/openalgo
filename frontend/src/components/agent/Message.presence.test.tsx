import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { createAgentMessage } from '@/lib/agent/useAgentStream'
import { Message } from './Message'

describe("a turn's mascot", () => {
  it('thinks in the bot colour until anything arrives', () => {
    const empty = createAgentMessage('assistant', '', { streaming: true })
    const { container } = render(<Message message={empty} mascotColor="#12ab34" />)

    const presence = screen.getByTestId('turn-presence')
    expect(presence).toHaveTextContent('Thinking')
    expect(presence.querySelector('svg')).toHaveAttribute('data-mascot-state', 'thinking')
    expect(container.querySelector('[id$="-fill"] stop:nth-child(2)')).toHaveAttribute(
      'stop-color',
      '#12ab34'
    )
  })

  it('works beside a tool that is still running, and leaves once it is done', () => {
    const running = createAgentMessage('assistant', 'Let me check.', {
      streaming: true,
      tools: [{ id: 'a', name: 'get_positions', args: {} }],
    })
    const { rerender } = render(<Message message={running} />)
    const presence = screen.getByTestId('turn-presence')
    expect(presence.querySelector('svg')).toHaveAttribute('data-mascot-state', 'working')
    expect(presence).not.toHaveTextContent('Thinking')

    const done = createAgentMessage('assistant', 'Let me check.', {
      streaming: true,
      tools: [{ id: 'a', name: 'get_positions', args: {}, ok: true, result: [] }],
    })
    rerender(<Message message={done} />)
    expect(screen.queryByTestId('turn-presence')).toBeNull()
  })

  it('is gone once the turn ends', () => {
    const finished = createAgentMessage('assistant', '', { streaming: false })
    render(<Message message={finished} />)
    expect(screen.queryByTestId('turn-presence')).toBeNull()
  })
})
