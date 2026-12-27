/**
 * The sidebar lists bots with their chats under them, finds messages in
 * them, keeps Search, Inbox, Automations and New chat in one row at its top,
 * and deleting a conversation that ran on an engine says the engine keeps its
 * own copy.
 */

import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import type {
  Bot,
  BuiltinBot,
  Conversation,
  ConversationDetail,
  InboxView,
  ListConversationsParams,
  MessageHit,
  SearchMessagesParams,
} from '@/api/agent'
import { _resetLiveStatusForTests, putChatStep } from '@/lib/agent/liveStatus'
import { builtinBot } from '@/test/botFixtures'
import { act, render, screen, userEvent, waitFor, within } from '@/test/test-utils'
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
  face_color: 'white',
  shape: 'star',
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
const waiting = vi.hoisted(() => new Map<number, number>())
const searched = vi.hoisted(() => [] as SearchMessagesParams[])
const opened = vi.hoisted(() => [] as Array<[number, number | undefined]>)
const shelf = vi.hoisted(() => ({
  bots: [] as Bot[],
  builtin: null as BuiltinBot | null,
  updated: [] as Array<[number, unknown]>,
}))
const builtinExtra = vi.hoisted(() => [] as Conversation[])
const inbox = vi.hoisted(() => ({ view: { rows: [], count: 0 } as InboxView }))

function hit(conversationId: number, messageId: number, role: MessageHit['role']): MessageHit {
  return {
    conversation_id: conversationId,
    message_id: messageId,
    role,
    created_at: '2026-12-04T09:00:00Z',
    snippet: 'NIFTY closed at 24,500.',
    match_start: 0,
    match_length: 5,
    title: `Chat ${conversationId}`,
    bot_id: role === 'assistant' ? OPTIONS_DESK.id : null,
    surface: 'chat',
  }
}

vi.mock('@/api/agent', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/api/agent')>()),
  listBots: async () => ({
    bots: [OPTIONS_DESK, ...shelf.bots],
    builtin: shelf.builtin ?? builtinBot(),
    toolkits: [],
  }),
  listConversations: async (params?: ListConversationsParams) => {
    asked.push(params)
    const rows =
      params?.bot_id === OPTIONS_DESK.id
        ? deskChats
        : [
            conversation(1, 'On Claude Code', 'claude_code'),
            conversation(2, 'On GPT'),
            ...builtinExtra,
          ]
    return rows.map((row) => ({
      ...row,
      running: answering.has(row.id),
      queued: waiting.get(row.id) ?? 0,
    }))
  },
  searchMessages: async (params: SearchMessagesParams) => {
    searched.push(params)
    return [hit(2, 21, 'assistant'), hit(1, 11, 'user')]
  },
  updateBot: async (id: number, values: { archived?: boolean }) => {
    shelf.updated.push([id, values])
    shelf.bots = shelf.bots.map((bot) => (bot.id === id ? { ...bot, ...values } : bot))
    return shelf.bots.find((bot) => bot.id === id)
  },
  getInbox: async () => inbox.view,
  getConversation: async (id: number, through?: number): Promise<ConversationDetail> => {
    opened.push([id, through])
    return { conversation: conversation(id, `Chat ${id}`), messages: [] }
  },
}))

beforeEach(() => {
  _resetLiveStatusForTests()
  asked.length = 0
  answering.clear()
  waiting.clear()
  searched.length = 0
  opened.length = 0
  shelf.bots = []
  shelf.builtin = null
  shelf.updated = []
  builtinExtra.length = 0
  inbox.view = { rows: [], count: 0 }
  window.localStorage.removeItem('oa-agent-sidebar-collapsed')
  window.history.pushState({}, '', '/agent')
})

const ENGINE_COPY = 'The engine keeps its own copy of this chat'

function renderSidebar(props: Partial<ConversationSidebarProps> = {}) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const handlers = {
    onNewChat: vi.fn(),
    onSelect: vi.fn(),
    onFocusMessage: vi.fn(),
    onEditBot: vi.fn(),
    onCreateBot: vi.fn(),
  }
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
  it('tags a chat opened beside the chart on the trading page', async () => {
    builtinExtra.push({ ...conversation(3, 'Levels on RELIANCE'), opened_on: 'trading' })
    renderSidebar()

    const trading = await screen.findByRole('button', { name: /^Levels on RELIANCE/ })
    expect(within(trading).getByText('Trading')).toBeInTheDocument()
    const typed = screen.getByRole('button', { name: /^On GPT/ })
    expect(within(typed).queryByText('Trading')).toBeNull()
  })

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

    await user.click(screen.getByRole('button', { name: 'Actions for Options desk' }))
    await user.click(screen.getByRole('menuitem', { name: 'Edit profile' }))
    expect(handlers.onEditBot).toHaveBeenLastCalledWith(OPTIONS_DESK)

    await user.click(screen.getByRole('button', { name: 'New bot' }))
    expect(handlers.onCreateBot).toHaveBeenCalledTimes(1)

    await user.click(screen.getByRole('button', { name: 'Actions for OpenAlgo' }))
    await user.click(screen.getByRole('menuitem', { name: 'Edit profile' }))
    expect(handlers.onEditBot).toHaveBeenLastCalledWith(builtinBot())
  })

  it("opens a bot's actions from its row with a right-click, and asks to delete it", async () => {
    const user = userEvent.setup()
    const onDeleteBot = vi.fn()
    const onArchiveBot = vi.fn()
    const onOpenMemory = vi.fn()
    renderSidebar({ onDeleteBot, onArchiveBot, onOpenMemory })

    const desk = await screen.findByRole('region', { name: 'Options desk' })
    await user.pointer({
      keys: '[MouseRight]',
      target: within(desk).getByRole('button', { name: 'Options desk' }),
    })
    const menu = await screen.findByRole('menu')
    expect(
      within(menu)
        .getAllByRole('menuitem')
        .map((item) => item.textContent)
    ).toEqual(['Edit profile', 'Memory', 'Archive', 'Delete'])
    await user.click(within(menu).getByRole('menuitem', { name: 'Delete' }))
    expect(onDeleteBot).toHaveBeenCalledWith(OPTIONS_DESK)

    const builtin = screen.getByRole('region', { name: 'OpenAlgo' })
    await user.click(within(builtin).getByRole('button', { name: 'Actions for OpenAlgo' }))
    expect(
      within(await screen.findByRole('menu'))
        .getAllByRole('menuitem')
        .map((item) => item.textContent)
    ).toEqual(['Edit profile', 'Memory'])
  })

  it('draws each bot in its own look, the built-in bot in the one it keeps', async () => {
    shelf.builtin = builtinBot({ color: 'purple', shape: 'star' })
    renderSidebar()

    const desk = await screen.findByRole('button', { name: 'Options desk' })
    expect(desk.querySelector('[data-mascot-shape]')).toHaveAttribute('data-mascot-shape', 'star')
    const builtin = screen.getByRole('button', { name: 'OpenAlgo' })
    expect(builtin.querySelector('[data-mascot-shape]')).toHaveAttribute(
      'data-mascot-shape',
      'star'
    )
  })

  it('draws the built-in bot as the green hexagon on a new install', async () => {
    renderSidebar()

    const builtin = await screen.findByRole('button', { name: 'OpenAlgo' })
    expect(builtin.querySelector('[data-mascot-shape]')).toHaveAttribute(
      'data-mascot-shape',
      'hexagon'
    )
  })

  it("opens a bot's memory and journal, the built-in bot's too", async () => {
    const user = userEvent.setup()
    const onOpenMemory = vi.fn()
    const onOpenJournal = vi.fn()
    renderSidebar({ onOpenMemory, onOpenJournal })

    await user.click(await screen.findByRole('button', { name: 'Actions for Options desk' }))
    await user.click(screen.getByRole('menuitem', { name: 'Journal' }))
    expect(onOpenJournal).toHaveBeenLastCalledWith(
      expect.objectContaining({
        id: OPTIONS_DESK.id,
        name: 'Options desk',
        face_color: 'white',
        shape: 'star',
      })
    )
    await user.click(screen.getByRole('button', { name: 'Actions for OpenAlgo' }))
    await user.click(screen.getByRole('menuitem', { name: 'Journal' }))
    expect(onOpenJournal).toHaveBeenLastCalledWith(
      expect.objectContaining({ id: null, name: 'OpenAlgo' })
    )
    await user.click(screen.getByRole('button', { name: 'Actions for Options desk' }))
    await user.click(screen.getByRole('menuitem', { name: 'Memory' }))
    expect(onOpenMemory).toHaveBeenLastCalledWith(expect.objectContaining({ id: OPTIONS_DESK.id }))
  })

  it('exports a bot from its menu, the built-in bot too', async () => {
    const user = userEvent.setup()
    const onExportBot = vi.fn()
    renderSidebar({ onExportBot })

    await user.click(await screen.findByRole('button', { name: 'Actions for Options desk' }))
    await user.click(screen.getByRole('menuitem', { name: 'Export' }))
    expect(onExportBot).toHaveBeenLastCalledWith(
      expect.objectContaining({ id: OPTIONS_DESK.id, name: 'Options desk' })
    )
    await user.click(screen.getByRole('button', { name: 'Actions for OpenAlgo' }))
    await user.click(screen.getByRole('menuitem', { name: 'Export' }))
    expect(onExportBot).toHaveBeenLastCalledWith(
      expect.objectContaining({ id: null, name: 'OpenAlgo' })
    )
  })

  it('keeps an archived bot out of the list, and restores it or asks to delete it from Archived bots', async () => {
    shelf.bots = [{ ...OPTIONS_DESK, id: 9, name: 'Old desk', archived: true }]
    const user = userEvent.setup()
    const onDeleteBot = vi.fn()
    const onArchiveBot = vi.fn()
    renderSidebar({ onDeleteBot, onArchiveBot })

    await user.click(await screen.findByRole('button', { name: 'Actions for Options desk' }))
    await user.click(screen.getByRole('menuitem', { name: 'Archive' }))
    expect(onArchiveBot).toHaveBeenCalledWith(OPTIONS_DESK)

    expect(screen.queryByRole('region', { name: 'Old desk' })).toBeNull()
    await user.click(screen.getByRole('button', { name: '1 archived' }))
    let archived = screen.getByRole('dialog', { name: 'Archived bots' })
    await user.click(within(archived).getByRole('button', { name: 'Delete Old desk' }))
    expect(onDeleteBot).toHaveBeenCalledWith(expect.objectContaining({ id: 9 }))
    expect(screen.queryByRole('dialog', { name: 'Archived bots' })).toBeNull()

    await user.click(screen.getByRole('button', { name: '1 archived' }))
    archived = screen.getByRole('dialog', { name: 'Archived bots' })
    await user.click(within(archived).getByRole('button', { name: 'Restore Old desk' }))

    await waitFor(() => expect(shelf.updated).toEqual([[9, { archived: false }]]))
    expect(await screen.findByRole('region', { name: 'Old desk' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: '1 archived' })).toBeNull()
  })

  it('disables every bot action while work runs that leaving would lose', async () => {
    const user = userEvent.setup()
    renderSidebar({ busy: true, onDeleteBot: vi.fn() })

    expect(await screen.findByRole('button', { name: 'New chat with Options desk' })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'New chat' })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'New bot' })).toBeDisabled()
    await user.click(screen.getByRole('button', { name: 'Actions for Options desk' }))
    expect(screen.getByRole('menuitem', { name: 'Edit profile' })).toHaveAttribute(
      'aria-disabled',
      'true'
    )
    expect(screen.getByRole('menuitem', { name: 'Delete' })).toHaveAttribute(
      'aria-disabled',
      'true'
    )
  })
})

describe('ConversationSidebar answering', () => {
  it("says what a running chat's bot is doing, in plain words", async () => {
    answering.add(2)
    renderSidebar({ activeId: 1 })
    const answeringRow = await screen.findByRole('button', { name: /^On GPT/ })

    act(() => putChatStep(2, 'prices'))

    await waitFor(() =>
      expect(within(answeringRow).getByText('Checking prices')).toBeInTheDocument()
    )
  })

  it('leaves every chat to use while the one on screen answers, and marks those answering', async () => {
    answering.add(2)
    renderSidebar({ activeId: 1, answering: true })

    const answeringRow = await screen.findByRole('button', { name: /^On GPT/ })
    expect(answeringRow).toBeEnabled()
    expect(within(answeringRow).getByText('Thinking')).toBeInTheDocument()
    expect(within(answeringRow).getByTestId('working-dots')).toBeInTheDocument()
    expect(
      within(screen.getByRole('button', { name: /^On Claude Code/ })).queryByTestId(
        'chat-row-status'
      )
    ).toBeNull()
    expect(screen.getByRole('button', { name: 'New chat' })).toBeEnabled()
    expect(screen.getByRole('button', { name: 'Delete On GPT' })).toBeEnabled()
  })

  it('says how many messages wait in a chat, answering or not', async () => {
    answering.add(2)
    waiting.set(2, 2)
    waiting.set(1, 1)
    renderSidebar({ activeId: 1 })

    const answeringRow = await screen.findByRole('button', { name: /^On GPT/ })
    expect(within(answeringRow).getByText('Thinking · 2 queued')).toBeInTheDocument()
    const idleRow = screen.getByRole('button', { name: /^On Claude Code/ })
    expect(within(idleRow).getByText('1 queued')).toBeInTheDocument()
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

describe('ConversationSidebar search', () => {
  it('shows the messages found in place of the bots, each with who wrote it', async () => {
    const user = userEvent.setup()
    renderSidebar()
    await screen.findByText('On GPT')

    await user.type(screen.getByRole('searchbox', { name: 'Search chats' }), 'nifty')

    const found = await screen.findByRole('region', { name: 'Messages found' })
    expect(within(found).getByText('Messages, 2')).toBeInTheDocument()
    expect(within(found).getAllByText('NIFTY')[0].tagName).toBe('MARK')
    expect(within(found).getByText('Options desk:', { exact: false })).toBeInTheDocument()
    expect(within(found).getByText('You:', { exact: false })).toBeInTheDocument()
    expect(screen.queryByText('On GPT')).toBeNull()
    await waitFor(() => expect(searched.at(-1)).toMatchObject({ q: 'nifty' }))
    expect(searched.map((params) => params.q)).toEqual(['nifty'])
  })

  it('searches nothing for one letter, and Escape brings the bots back', async () => {
    const user = userEvent.setup()
    renderSidebar()
    const box = await screen.findByRole('searchbox', { name: 'Search chats' })

    await user.type(box, 'n')
    expect(screen.getByText('On GPT')).toBeInTheDocument()

    await user.type(box, 'i')
    await screen.findByRole('region', { name: 'Messages found' })
    await user.keyboard('{Escape}')

    expect(box).toHaveValue('')
    expect(box).toHaveFocus()
    expect(await screen.findByText('On GPT')).toBeInTheDocument()
  })

  it('passes Escape on from an empty pill, which keeps its focus', async () => {
    const user = userEvent.setup()
    renderSidebar()
    const box = await screen.findByRole('searchbox', { name: 'Search chats' })
    const escapes: boolean[] = []
    const onKey = (event: KeyboardEvent) => {
      if (event.key === 'Escape') escapes.push(event.defaultPrevented)
    }
    window.addEventListener('keydown', onKey)

    try {
      await user.click(box)
      await user.keyboard('{Escape}')
      await user.type(box, 'nifty')
      await user.keyboard('{Escape}')
    } finally {
      window.removeEventListener('keydown', onKey)
    }

    expect(escapes).toEqual([false, true])
    expect(box).toHaveValue('')
    expect(box).toHaveFocus()
  })

  it('opens another chat far enough back to show the message found', async () => {
    const user = userEvent.setup()
    const handlers = renderSidebar({ activeId: 5 })
    await user.type(await screen.findByRole('searchbox', { name: 'Search chats' }), 'nifty')

    await user.click(await screen.findByRole('button', { name: /^Chat 2/ }))

    await waitFor(() => expect(handlers.onSelect).toHaveBeenCalled())
    expect(opened).toEqual([[2, 21]])
    expect(handlers.onSelect.mock.calls[0][0]).toBe(2)
    expect(handlers.onSelect.mock.calls[0][3]).toBe(21)
  })

  it('brings a message of the chat on screen into view without opening it again', async () => {
    const user = userEvent.setup()
    const handlers = renderSidebar({ activeId: 1 })
    await user.type(await screen.findByRole('searchbox', { name: 'Search chats' }), 'nifty')

    await user.click(await screen.findByRole('button', { name: /^Chat 1/ }))

    expect(handlers.onFocusMessage).toHaveBeenCalledWith(11)
    expect(opened).toEqual([])
  })
})

const FOLLOWS = Node.DOCUMENT_POSITION_FOLLOWING

describe('ConversationSidebar top row', () => {
  it('stays 256 px wide, as the sidebar was before the row', async () => {
    renderSidebar()
    await screen.findByText('On GPT')

    expect(screen.getByRole('complementary', { name: 'Conversations' })).toHaveClass('w-64')
  })

  it('holds the Search pill, then Inbox, Automations and New chat as icons, with no rows under them', async () => {
    renderSidebar()
    await screen.findByText('On GPT')

    const search = screen.getByRole('searchbox', { name: 'Search chats' })
    expect(search).toHaveAttribute('aria-keyshortcuts', 'Control+K Meta+K')
    const inboxIcon = screen.getByRole('button', { name: 'Inbox' })
    const automations = screen.getByRole('link', { name: 'Automations' })
    const newChat = screen.getByRole('button', { name: 'New chat' })
    const row = newChat.parentElement
    expect(inboxIcon.parentElement).toBe(row)
    expect(automations.parentElement).toBe(row)
    expect(row?.contains(search)).toBe(true)
    expect(search.compareDocumentPosition(inboxIcon) & FOLLOWS).toBeTruthy()
    expect(inboxIcon.compareDocumentPosition(automations) & FOLLOWS).toBeTruthy()
    expect(automations.compareDocumentPosition(newChat) & FOLLOWS).toBeTruthy()

    expect(automations).toHaveAttribute('href', '/agent/automations/all')
    expect(search).toHaveAttribute('title', 'Search chats (Ctrl+K)')
    for (const [icon, words] of [
      [inboxIcon, 'Inbox'],
      [automations, 'Automations'],
      [newChat, 'New chat'],
    ] as const) {
      expect(icon).toHaveTextContent(/^$/)
      expect(icon).toHaveAttribute('title', words)
      expect(icon).toHaveAttribute('data-variant', 'ghost')
    }
    expect(screen.queryByText('New chat')).toBeNull()
    expect(screen.queryByText('Automations')).toBeNull()
    expect(screen.queryByText('Inbox')).toBeNull()
  })

  it.each([
    [1, '1'],
    [9, '9'],
    [10, '9+'],
    [12, '9+'],
  ])('badges the Inbox icon with %i waiting as %s', async (count, badge) => {
    inbox.view = { rows: [], count }
    renderSidebar()

    const icon = await screen.findByRole('button', { name: `Inbox, ${count} waiting on you` })
    expect(within(icon).getByTestId('sidebar-icon-badge')).toHaveTextContent(badge)
    expect(icon).toHaveAttribute('title', `Inbox, ${count} waiting on you`)
  })

  it('draws no badge while nothing waits', async () => {
    renderSidebar()
    await screen.findByText('On GPT')

    const icon = screen.getByRole('button', { name: 'Inbox' })
    expect(within(icon).queryByTestId('sidebar-icon-badge')).toBeNull()
  })

  it('fills the Inbox icon while the Inbox is open', async () => {
    const user = userEvent.setup()
    renderSidebar()
    await screen.findByText('On GPT')
    const icon = screen.getByRole('button', { name: 'Inbox' })
    expect(icon).toHaveAttribute('aria-expanded', 'false')

    await user.click(icon)

    expect(await screen.findByRole('dialog', { name: 'Inbox' })).toBeInTheDocument()
    expect(icon).toHaveAttribute('aria-expanded', 'true')
    expect(icon).toHaveAttribute('data-variant', 'default')
  })

  it('starts a new chat with the bot on screen from the New chat icon', async () => {
    const user = userEvent.setup()
    const handlers = renderSidebar({ activeBotId: OPTIONS_DESK.id })
    await screen.findByRole('button', { name: /^Desk chat 1/ })

    await user.click(screen.getByRole('button', { name: 'New chat' }))

    expect(handlers.onNewChat).toHaveBeenCalledWith(OPTIONS_DESK.id)
  })

  it('focuses the search on Ctrl+K or Cmd+K, and Escape clears it', async () => {
    const user = userEvent.setup()
    renderSidebar()
    await screen.findByText('On GPT')
    const box = screen.getByRole('searchbox', { name: 'Search chats' })

    await user.keyboard('{Control>}k{/Control}')
    expect(box).toHaveFocus()
    await user.keyboard('nifty')
    await screen.findByRole('region', { name: 'Messages found' })

    await user.keyboard('{Escape}')
    expect(box).toHaveValue('')
    expect(box).toHaveFocus()
    expect(await screen.findByText('On GPT')).toBeInTheDocument()

    box.blur()
    await user.keyboard('{Meta>}k{/Meta}')
    expect(box).toHaveFocus()
  })

  it('leaves Ctrl+Shift+K to the message box', async () => {
    const user = userEvent.setup()
    renderSidebar()
    await screen.findByText('On GPT')

    await user.keyboard('{Control>}{Shift>}K{/Shift}{/Control}')

    expect(screen.getByRole('searchbox', { name: 'Search chats' })).not.toHaveFocus()
  })

  it('clears the search from its button and keeps the pill focused', async () => {
    const user = userEvent.setup()
    renderSidebar()
    const box = await screen.findByRole('searchbox', { name: 'Search chats' })
    await user.type(box, 'nifty')
    await screen.findByRole('region', { name: 'Messages found' })

    await user.click(screen.getByRole('button', { name: 'Clear the search' }))

    expect(box).toHaveValue('')
    expect(box).toHaveFocus()
    expect(await screen.findByText('On GPT')).toBeInTheDocument()
  })

  it('keeps every icon while collapsed, and Search expands it with the pill focused', async () => {
    window.localStorage.setItem('oa-agent-sidebar-collapsed', '1')
    inbox.view = { rows: [], count: 2 }
    const user = userEvent.setup()
    renderSidebar()

    expect(screen.queryByRole('searchbox')).toBeNull()
    const inboxIcon = await screen.findByRole('button', { name: 'Inbox, 2 waiting on you' })
    expect(within(inboxIcon).getByTestId('sidebar-icon-badge')).toHaveTextContent('2')
    expect(screen.getByRole('link', { name: 'Automations' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'New chat' })).toBeInTheDocument()
    const search = screen.getByRole('button', { name: 'Search chats' })
    expect(search).toHaveAttribute('title', 'Search chats (Ctrl+K)')
    expect(search).toHaveAttribute('aria-keyshortcuts', 'Control+K Meta+K')

    await user.click(search)

    expect(await screen.findByRole('searchbox', { name: 'Search chats' })).toHaveFocus()
  })

  it('opens the Inbox at its address while the sidebar is collapsed', async () => {
    window.localStorage.setItem('oa-agent-sidebar-collapsed', '1')
    window.history.pushState({}, '', '/agent/inbox')
    renderSidebar()

    expect(await screen.findByRole('dialog', { name: 'Inbox' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Inbox', hidden: true })).toHaveAttribute(
      'data-variant',
      'default'
    )
  })

  it('expands a collapsed sidebar on Ctrl+K with the pill focused', async () => {
    const user = userEvent.setup()
    renderSidebar()
    await screen.findByText('On GPT')
    await user.click(screen.getByRole('button', { name: 'Hide conversations' }))
    expect(screen.queryByRole('searchbox')).toBeNull()

    await user.keyboard('{Control>}k{/Control}')

    expect(await screen.findByRole('searchbox', { name: 'Search chats' })).toHaveFocus()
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
