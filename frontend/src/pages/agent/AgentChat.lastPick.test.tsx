/**
 * With no default model (an engine never is one), a new chat whose bot has no
 * model of its own starts on the model last picked, and its turns send it. A
 * default model, or the bot's own, still comes first. A chat holding only a
 * routine's reports has had no turn, so it reads as a new chat does.
 */

import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import type { ReactElement } from 'react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { AgentModel, ChatMessage, Conversation, listBots } from '@/api/agent'
import type { AgentFrame, AgentStreamRequest } from '@/lib/agent/stream'
import { MODEL_CHOICE_KEY } from '@/lib/agent/useModelChoice'
import { builtinBot } from '@/test/botFixtures'
import { claudeSnapshot, engineModelRow, listing, modelRow } from '@/test/engineFixtures'
import { act, render, screen, userEvent, waitFor, within } from '@/test/test-utils'
import AgentChat from './AgentChat'

const sonnet = engineModelRow('claude_code', 'Claude Code', {
  id: 2,
  model_name: 'claude_code/claude-sonnet-5-5',
  display_name: 'Claude Code: Claude Sonnet 5.5',
})
const opus = engineModelRow('claude_code', 'Claude Code', {
  id: 4,
  model_name: 'claude_code/claude-opus-5-5',
  display_name: 'Claude Code: Claude Opus 5.5',
})
const apiDefault = modelRow({ id: 1, is_default: true })

let models: AgentModel[] = []
type BotListing = Awaited<ReturnType<typeof listBots>>
const builtinOnly: BotListing = {
  bots: [],
  builtin: builtinBot(),
  toolkits: [],
}
let botListing: () => Promise<BotListing> = async () => builtinOnly
let conversations: Conversation[] = []

const resultsChat: Conversation = {
  id: 69,
  user_id: 'trader',
  title: 'NHPC check · Results',
  surface: 'chat',
  agno_session_id: null,
  engine_kind: null,
  bot_id: null,
  model_id: null,
  created_at: '2026-12-11T03:50:00+00:00',
  updated_at: '2026-12-11T03:50:00+00:00',
}

const onlyAReport: ChatMessage[] = [
  {
    id: 501,
    conversation_id: 69,
    role: 'assistant',
    content: 'NHPC closed above 85 on twice the usual volume.',
    tools: [],
    notices: [
      {
        type: 'report',
        routine_id: 3,
        routine: 'NHPC check',
        run_id: 9,
        run_chat: 68,
        at: '2026-12-11T03:50:00',
      },
    ],
    created_at: '2026-12-11T03:50:00+00:00',
  },
]
let opened: Conversation = resultsChat
const sent: Record<string, unknown>[] = []
const answered: AgentFrame[] = [
  { type: 'start', run_id: 'run-1', session_id: 'session-1', conversation_id: 50 },
  { type: 'token', delta: 'Done.' },
  { type: 'done', reason: 'stop' },
]
const BUSY = 'Every Claude Code slot is busy. Try again in a moment.'
let replies: AgentFrame[] = answered

vi.mock('@/lib/agent/stream', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/agent/stream')>()),
  streamAgentFrames: async (request: AgentStreamRequest) => {
    sent.push(request.body as Record<string, unknown>)
    for (const frame of replies) request.onFrame(frame)
  },
}))

vi.mock('@/api/client', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/api/client')>()),
  fetchCSRFToken: async () => 'test-csrf-token',
}))

vi.mock('@/api/agent', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/api/agent')>()),
  listModels: async () => models,
  listCatalogModels: async () => ({ available: false, provider: null, data: [] }),
  getSettings: async () => ({ data: { trading_enabled: false } }),
  getVoiceConfig: async () => ({ data: {} }),
  listConversations: async () => conversations,
  getConversation: async () => ({ conversation: opened, messages: onlyAReport }),
  listBots: () => botListing(),
}))

vi.mock('@/api/agentEngines', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/api/agentEngines')>()),
  getEngines: async () => listing([claudeSnapshot({ enabled: true, confinement: 'confined' })]),
}))

vi.mock('@/components/agent/VoiceButton', () => ({ VoiceButton: () => null }))

function wrap(node: ReactElement) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(<QueryClientProvider client={client}>{node}</QueryClientProvider>)
}

async function pick(trigger: RegExp, row: RegExp) {
  await userEvent.click(await screen.findByRole('button', { name: trigger }))
  const rail = await screen.findByRole('group', { name: 'Providers' })
  await userEvent.click(await within(rail).findByRole('menuitemradio', { name: 'Claude Code' }))
  await userEvent.click(await screen.findByRole('menuitemradio', { name: row }))
}

async function ask(words: string) {
  await userEvent.type(screen.getByLabelText('Message the agent'), `${words}{Enter}`)
  await screen.findAllByText('Done.')
}

beforeEach(() => {
  models = [sonnet, opus]
  botListing = async () => builtinOnly
  conversations = []
  opened = resultsChat
  replies = answered
  sent.length = 0
  localStorage.clear()
  window.history.pushState({}, '', '/')
})

describe('AgentChat with no default model', () => {
  it('starts each new chat on the model last picked, and sends it', async () => {
    wrap(<AgentChat />)

    await pick(/^Model Select a model/, /^Claude Code: Claude Opus 5\.5/)
    await ask('hello')
    expect(sent[0]).toMatchObject({ model_id: opus.id })

    await userEvent.click(screen.getByRole('button', { name: 'New chat' }))
    expect(
      await screen.findByRole('button', { name: /^Model Claude Code: Claude Opus 5\.5/ })
    ).toBeInTheDocument()
    await ask('again')
    expect(sent[1]).toMatchObject({ model_id: opus.id })
  })

  it('remembers the pick after the page is opened again', async () => {
    localStorage.setItem(MODEL_CHOICE_KEY, String(sonnet.id))
    wrap(<AgentChat />)

    expect(
      await screen.findByRole('button', { name: /^Model Claude Code: Claude Sonnet 5\.5/ })
    ).toBeInTheDocument()
    await ask('hello')
    expect(sent[0]).toMatchObject({ model_id: sonnet.id })
  })

  it('keeps the model a chat started on when another tab picks another', async () => {
    localStorage.setItem(MODEL_CHOICE_KEY, String(opus.id))
    wrap(<AgentChat />)
    await screen.findByRole('button', { name: /^Model Claude Code: Claude Opus 5\.5/ })
    await ask('hello')

    localStorage.setItem(MODEL_CHOICE_KEY, String(sonnet.id))
    act(() => {
      window.dispatchEvent(new StorageEvent('storage', { key: MODEL_CHOICE_KEY }))
    })
    await ask('again')

    expect(sent.map((body) => body.model_id)).toEqual([opus.id, opus.id])
    expect(
      screen.getByRole('button', { name: /^Model Claude Code: Claude Opus 5\.5/ })
    ).toBeInTheDocument()
  })

  it("offers its bot's model, not the last pick, to follow in a chat already started", async () => {
    localStorage.setItem(MODEL_CHOICE_KEY, String(opus.id))
    wrap(<AgentChat />)
    await ask('hello')

    await userEvent.click(
      await screen.findByRole('button', { name: /^Model Claude Code: Claude Opus 5\.5/ })
    )
    const follow = await screen.findByRole('menuitemradio', { name: /^Use OpenAlgo's model/ })
    expect(follow).not.toHaveTextContent('Claude Opus')
  })

  it("sends no model while the chat's bot is still loading", async () => {
    localStorage.setItem(MODEL_CHOICE_KEY, String(opus.id))
    botListing = () => new Promise<BotListing>(() => {})
    window.history.pushState({}, '', '/agent?bot=7')
    wrap(<AgentChat />)
    await userEvent.type(await screen.findByLabelText('Message the agent'), 'hello{Enter}')

    await waitFor(() => expect(sent).toHaveLength(1))
    expect(sent[0].model_id ?? null).toBeNull()
  })

  it('offers the engines in a chat holding only a report, on the model last picked', async () => {
    localStorage.setItem(MODEL_CHOICE_KEY, String(sonnet.id))
    conversations = [resultsChat]
    wrap(<AgentChat />)
    await userEvent.click(await screen.findByRole('button', { name: /^NHPC check · Results/ }))
    expect(await screen.findByText(/NHPC closed above 85/)).toBeInTheDocument()

    await userEvent.click(
      await screen.findByRole('button', { name: /^Model Claude Code: Claude Sonnet 5\.5/ })
    )
    const rail = await screen.findByRole('group', { name: 'Providers' })
    await userEvent.click(await within(rail).findByRole('menuitemradio', { name: 'Claude Code' }))
    for (const row of [/^Claude Code: Claude Sonnet 5\.5/, /^Claude Code: Claude Opus 5\.5/]) {
      expect(await screen.findByRole('menuitemradio', { name: row })).not.toHaveAttribute(
        'aria-disabled'
      )
    }
    await userEvent.keyboard('{Escape}')

    await ask('Should I add?')
    expect(sent[0]).toMatchObject({ model_id: sonnet.id, conversation_id: resultsChat.id })
  })

  it('still offers the engines in a chat holding only a report after a refused send', async () => {
    localStorage.setItem(MODEL_CHOICE_KEY, String(sonnet.id))
    conversations = [resultsChat]
    replies = [{ type: 'error', message: BUSY, kind: 'limit' }]
    wrap(<AgentChat />)
    await userEvent.click(await screen.findByRole('button', { name: /^NHPC check · Results/ }))
    expect(await screen.findByText(/NHPC closed above 85/)).toBeInTheDocument()

    await userEvent.type(screen.getByLabelText('Message the agent'), 'Should I add?{Enter}')
    expect(await screen.findByText(BUSY)).toBeInTheDocument()

    await userEvent.click(
      await screen.findByRole('button', { name: /^Model Claude Code: Claude Sonnet 5\.5/ })
    )
    const rail = await screen.findByRole('group', { name: 'Providers' })
    await userEvent.click(await within(rail).findByRole('menuitemradio', { name: 'Claude Code' }))
    expect(
      await screen.findByRole('menuitemradio', { name: /^Claude Code: Claude Opus 5\.5/ })
    ).not.toHaveAttribute('aria-disabled')
  })

  it('reads a chat as one with turns when the server says so, past the messages shown', async () => {
    localStorage.setItem(MODEL_CHOICE_KEY, String(sonnet.id))
    conversations = [resultsChat]
    opened = { ...resultsChat, has_turns: true }
    wrap(<AgentChat />)
    await userEvent.click(await screen.findByRole('button', { name: /^NHPC check · Results/ }))
    expect(await screen.findByText(/NHPC closed above 85/)).toBeInTheDocument()

    await userEvent.click(await screen.findByRole('button', { name: /^Model / }))
    const rail = await screen.findByRole('group', { name: 'Providers' })
    await userEvent.click(await within(rail).findByRole('menuitemradio', { name: 'Claude Code' }))
    expect(
      await screen.findByRole('menuitemradio', { name: /^Claude Code: Claude Sonnet 5\.5/ })
    ).toHaveAttribute('aria-disabled', 'true')
  })

  it('follows the default model while there is one, whatever was picked last', async () => {
    models = [apiDefault, sonnet]
    localStorage.setItem(MODEL_CHOICE_KEY, String(sonnet.id))
    wrap(<AgentChat />)

    expect(await screen.findByRole('button', { name: /^Model GPT-6\.1 Sol/ })).toBeInTheDocument()
    await ask('hello')
    expect(sent[0].model_id ?? null).toBeNull()
  })
})
