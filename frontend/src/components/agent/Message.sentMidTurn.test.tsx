import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import type { ChatMessage } from '@/api/agent'
import { hydrateMessages } from '@/lib/agent/hydrate'
import { createAgentMessage } from '@/lib/agent/useAgentStream'
import { Message } from './Message'

function stored(overrides: Partial<ChatMessage>): ChatMessage {
  return {
    id: 41,
    conversation_id: 7,
    role: 'user',
    content: 'And BANKNIFTY?',
    tools: [],
    notices: [],
    created_at: '2026-12-11T09:07:56',
    ...overrides,
  }
}

describe('a message sent while the bot worked', () => {
  it('says so under its text', () => {
    render(
      <Message message={createAgentMessage('user', 'And BANKNIFTY?', { sentMidTurn: true })} />
    )

    expect(screen.getByText('sent mid-turn')).toBeInTheDocument()
  })

  it('carries no label when it started its own turn', () => {
    render(<Message message={createAgentMessage('user', 'How is NIFTY?')} />)

    expect(screen.queryByText('sent mid-turn')).toBeNull()
  })

  it('keeps the label once the chat is opened again', () => {
    const [steered, typed] = hydrateMessages([
      stored({ sent_mid_turn: true }),
      stored({ id: 42, content: 'Thanks' }),
    ])

    expect(steered.sentMidTurn).toBe(true)
    expect(typed.sentMidTurn).toBe(false)
  })
})
