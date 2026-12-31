import { describe, expect, it } from 'vitest'
import type { ChatMessage } from '@/api/agent'
import { newestShownQuestion, showsNextTurn } from './nextTurn'
import type { AgentMessage } from './useAgentStream'

function shown(id: string, role: AgentMessage['role']): AgentMessage {
  return { id, role, content: '' } as AgentMessage
}

function row(id: number, role: ChatMessage['role']): ChatMessage {
  return {
    id,
    conversation_id: 7,
    role,
    content: '',
    tools: [],
    notices: [],
    created_at: '2026-12-06T10:00:00',
  }
}

describe('newestShownQuestion', () => {
  it('reads the stored id of the newest question, skipping answers and local ids', () => {
    const thread = [
      shown('stored-3', 'user'),
      shown('stored-4', 'assistant'),
      shown('stored-5', 'user'),
      shown('assistant-2', 'assistant'),
      shown('user-9', 'user'),
    ]
    expect(newestShownQuestion(thread)).toBe(5)
    expect(newestShownQuestion([])).toBe(0)
  })
})

describe('showsNextTurn', () => {
  const answered = [row(5, 'user'), row(6, 'assistant')]

  it('is false while the stored chat ends with the question on screen', () => {
    expect(showsNextTurn(answered, false, 5)).toBe(false)
    expect(showsNextTurn(answered, true, 5)).toBe(false)
  })

  it('is true once a newer question is answering or answered', () => {
    expect(showsNextTurn([...answered, row(7, 'user')], true, 5)).toBe(true)
    expect(showsNextTurn([...answered, row(7, 'user'), row(8, 'assistant')], false, 5)).toBe(true)
  })

  it('waits on a newer question stored but not yet running', () => {
    expect(showsNextTurn([...answered, row(7, 'user')], false, 5)).toBe(false)
  })
})
