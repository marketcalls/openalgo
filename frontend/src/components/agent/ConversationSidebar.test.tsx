/**
 * Deleting a conversation that ran on an engine says the engine keeps its own copy.
 */

import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { describe, expect, it, vi } from 'vitest'
import type { Conversation } from '@/api/agent'
import { render, screen, userEvent } from '@/test/test-utils'
import { ConversationSidebar } from './ConversationSidebar'

function conversation(id: number, title: string, engineKind: string | null): Conversation {
  return {
    id,
    user_id: 'trader',
    title,
    surface: 'chat',
    agno_session_id: null,
    engine_kind: engineKind,
    created_at: '2026-12-04T09:00:00Z',
    updated_at: '2026-12-04T09:00:00Z',
  }
}

vi.mock('@/api/agent', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/api/agent')>()),
  listConversations: async () => [
    conversation(1, 'On Claude Code', 'claude_code'),
    conversation(2, 'On GPT', null),
  ],
}))

const ENGINE_COPY = 'The engine keeps its own copy of this chat'

function renderSidebar() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={client}>
      <ConversationSidebar activeId={null} onNewChat={vi.fn()} onSelect={vi.fn()} />
    </QueryClientProvider>
  )
}

describe('ConversationSidebar delete confirmation', () => {
  it('says an engine keeps its own copy of an engine conversation', async () => {
    const user = userEvent.setup()
    renderSidebar()

    await user.click(await screen.findByRole('button', { name: 'Delete On Claude Code' }))

    expect(await screen.findByRole('dialog')).toHaveTextContent(ENGINE_COPY)
  })

  it('says nothing about an engine for an API-model conversation', async () => {
    const user = userEvent.setup()
    renderSidebar()

    await user.click(await screen.findByRole('button', { name: 'Delete On GPT' }))

    expect(await screen.findByRole('dialog')).not.toHaveTextContent(ENGINE_COPY)
  })
})
