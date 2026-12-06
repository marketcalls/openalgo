/**
 * The sidebar lists bots with their chats under them, and deleting a
 * conversation that ran on an engine says the engine keeps its own copy.
 */

import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { Bot, Conversation, ListConversationsParams } from '@/api/agent'
import { render, screen, userEvent, waitFor, within } from '@/test/test-utils'
import { ConversationSidebar, type ConversationSidebarProps } from './ConversationSidebar'

function conversation(
  id: number,
  title: string,
  engineKind: string | null = null,
  botId: number | null = null
): Conversation {
  return {
    id,
    user_id: 'trader',
    title,
    surface: 'chat',
    agno_session_id: null,
    engine_kind: engineKind,
    bot_id: botId,
    model_id: null,
    created_at: '2026-12-04T09:00:00Z',
    updated_at: '2026-12-04T09:00:00Z',
  }
}

const OPTIONS_DESK: Bot = {
  id: 7,
  name: 'Options desk',
  description: null,
  instructions: null,
  color: 'amber',
  model_id: null,
  reasoning_effort: null,
  toolkits: null,
  connectors: null,
  may_trade: false,
  position: 0,
  created_at: '2026-12-04T09:00:00Z',
  updated_at: '2026-12-04T09:00:00Z',
}

const deskChats = Array.from({ length: 8 }, (_, index) =>
  conversation(100 + index, `Desk chat ${index + 1}`, null, OPTIONS_DESK.id)
)

const asked = vi.hoisted(() => [] as Array<ListConversationsParams | undefined>)
const answering = vi.hoisted(() => new Set<number>())

vi.mock('@/api/agent', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/api/agent')>()),
  listBots: async () => ({
    bots: [OPTIONS_DESK],
    builtin: { id: null, name: 'OpenAlgo' },
    toolkits: [],
  }),
  listConversations: async (params?: ListConversationsParams) => {
    asked.push(params)
    const rows =
      params?.bot_id === OPTIONS_DESK.id
        ? deskChats
        : [conversation(1, 'On Claude Code', 'claude_code'), conversation(2, 'On GPT')]
    return rows.map((row) => ({ ...row, running: answering.has(row.id) }))
  },
}))

beforeEach(() => {
  asked.length = 0
  answering.clear()
})

const ENGINE_COPY = 'The engine keeps its own copy of this chat'

function renderSidebar(props: Partial<ConversationSidebarProps> = {}) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const handlers = { onNewChat: vi.fn(), onSelect: vi.fn(), onEditBot: vi.fn() }
  const view = (next: Partial<ConversationSidebarProps>) => (
    <QueryClientProvider client={client}>
      <ConversationSidebar activeId={null} {...handlers} {...next} />
    </QueryClientProvider>
  )
  const { rerender } = render(view(props))
  return {
    ...handlers,
    rerender: (next: Partial<ConversationSidebarProps>) => rerender(view(next)),
  }
}

describe('ConversationSidebar bots', () => {
  it("lists the built-in bot first with its chats open, and a bot's chats once it is opened", async () => {
    const user = userEvent.setup()
    renderSidebar()

    const builtin = await screen.findByRole('button', { name: 'OpenAlgo' })
    const desk = screen.getByRole('button', { name: 'Options desk' })
    expect(builtin.compareDocumentPosition(desk) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    expect(builtin).toHaveAttribute('aria-expanded', 'true')
    expect(desk).toHaveAttribute('aria-expanded', 'false')
    expect(await screen.findByRole('button', { name: /^On GPT/ })).toBeInTheDocument()
    expect(asked.some((params) => params?.bot_id === OPTIONS_DESK.id)).toBe(false)

    await user.click(desk)

    expect(desk).toHaveAttribute('aria-expanded', 'true')
    expect(await screen.findByRole('button', { name: /^Desk chat 1/ })).toBeInTheDocument()
    expect(asked).toContainEqual({ surface: 'chat', bot_id: OPTIONS_DESK.id })
    expect(asked).toContainEqual({ surface: 'chat', bot_id: 'builtin' })
  })

  it('shows six chats under a bot and the rest behind Show all', async () => {
    const user = userEvent.setup()
    renderSidebar({ activeBotId: OPTIONS_DESK.id })

    const section = await screen.findByRole('region', { name: 'Options desk' })
    await within(section).findByRole('button', { name: /^Desk chat 1/ })
    expect(within(section).queryByRole('button', { name: /^Desk chat 7/ })).toBeNull()

    await user.click(within(section).getByRole('button', { name: 'Show all (8)' }))

    expect(within(section).getByRole('button', { name: /^Desk chat 8/ })).toBeInTheDocument()
    expect(within(section).getByRole('button', { name: 'Show fewer' })).toBeInTheDocument()
  })

  it('keeps the open chat in view when it is past the first six', async () => {
    renderSidebar({ activeId: 107, activeBotId: OPTIONS_DESK.id })

    const section = await screen.findByRole('region', { name: 'Options desk' })
    const open = await within(section).findByRole('button', { name: /^Desk chat 8/ })
    expect(open).toHaveAttribute('aria-current', 'true')
    expect(within(section).queryByRole('button', { name: /^Desk chat 7/ })).toBeNull()
  })

  it("starts a chat with a bot from its row, and opens a bot's settings or a new bot's", async () => {
    const user = userEvent.setup()
    const handlers = renderSidebar()

    await user.click(await screen.findByRole('button', { name: 'New chat with Options desk' }))
    expect(handlers.onNewChat).toHaveBeenLastCalledWith(OPTIONS_DESK.id)

    await user.click(screen.getByRole('button', { name: 'New chat with OpenAlgo' }))
    expect(handlers.onNewChat).toHaveBeenLastCalledWith(null)

    await user.click(screen.getByRole('button', { name: 'Options desk settings' }))
    expect(handlers.onEditBot).toHaveBeenLastCalledWith(OPTIONS_DESK)

    await user.click(screen.getByRole('button', { name: 'New bot' }))
    expect(handlers.onEditBot).toHaveBeenLastCalledWith(null)

    expect(screen.queryByRole('button', { name: 'OpenAlgo settings' })).toBeNull()
  })

  it('disables every bot action while work runs that leaving would lose', async () => {
    renderSidebar({ busy: true })

    expect(await screen.findByRole('button', { name: 'New chat with Options desk' })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Options desk settings' })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'New bot' })).toBeDisabled()
  })
})

describe('ConversationSidebar answering', () => {
  it('leaves every chat to use while the one on screen answers, and marks those answering', async () => {
    answering.add(2)
    renderSidebar({ activeId: 1, answering: true })

    const answeringRow = await screen.findByRole('button', { name: /^On GPT/ })
    expect(answeringRow).toBeEnabled()
    expect(within(answeringRow).getByText('Answering')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /^On Claude Code/ })).not.toHaveTextContent(
      'Answering'
    )
    expect(screen.getByRole('button', { name: 'New chat' })).toBeEnabled()
    expect(screen.getByRole('button', { name: 'Delete On GPT' })).toBeEnabled()
  })

  it('reads the chats again as the chat on screen starts and stops answering', async () => {
    const { rerender } = renderSidebar({ activeId: 1 })
    await screen.findByRole('button', { name: /^On GPT/ })

    const before = asked.length
    rerender({ activeId: 1, answering: true })
    await waitFor(() => expect(asked.length).toBeGreaterThan(before))

    const during = asked.length
    rerender({ activeId: 1, answering: false })
    await waitFor(() => expect(asked.length).toBeGreaterThan(during))
  })
})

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
