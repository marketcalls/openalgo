/**
 * The bot editor: a new bot exists only once saved, starts with trading off and
 * every tool, a chosen tool list starts from everything, a delete asks first
 * and says where the bot's chats go, and earlier instructions come back from
 * the history into the editor.
 */

import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { Bot, BotChange, BotValues } from '@/api/agent'
import { modelRow } from '@/test/engineFixtures'
import { render, screen, userEvent, waitFor, within } from '@/test/test-utils'
import { BotPanel, type BotPanelProps } from './BotPanel'

const DESK: Bot = {
  id: 7,
  name: 'Options desk',
  description: 'Weekly options',
  instructions: null,
  color: 'amber',
  model_id: null,
  reasoning_effort: null,
  toolkits: null,
  connectors: null,
  may_trade: false,
  paper: false,
  position: 0,
  created_at: '2026-12-04T09:00:00Z',
  updated_at: '2026-12-04T09:00:00Z',
}

const TOOLKITS = [
  { key: 'market', description: 'Quotes, depth and history' },
  { key: 'options', description: 'Option chains and greeks' },
  { key: 'websearch', description: 'Search and read the web' },
]

const calls = vi.hoisted(() => ({
  created: [] as BotValues[],
  updated: [] as Array<[number, BotValues]>,
  deleted: [] as number[],
  history: [] as BotChange[],
}))

vi.mock('@/api/agent', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/api/agent')>()),
  listModels: async () => [modelRow({ id: 1, is_default: true })],
  listBots: async () => ({
    bots: [DESK],
    builtin: { id: null, name: 'OpenAlgo' },
    toolkits: TOOLKITS,
  }),
  createBot: async (values: BotValues) => {
    calls.created.push(values)
    return { ...DESK, ...values, id: 8 }
  },
  updateBot: async (id: number, values: BotValues) => {
    calls.updated.push([id, values])
    return { ...DESK, ...values, id }
  },
  getBotChanges: async () => calls.history,
  deleteBot: async (id: number) => {
    calls.deleted.push(id)
    return { status: 'success' }
  },
}))

vi.mock('@/api/agentMcp', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/api/agentMcp')>()),
  getMcpConnectors: async () => ({ enabled: true, servers: [], max_custom: 10 }),
}))

beforeEach(() => {
  calls.created.length = 0
  calls.updated.length = 0
  calls.deleted.length = 0
  calls.history = []
})

function renderPanel(props: Partial<BotPanelProps> = {}) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const handlers = { onOpenChange: vi.fn(), onSaved: vi.fn(), onDeleted: vi.fn() }
  render(
    <QueryClientProvider client={client}>
      <BotPanel open bot={null} {...handlers} {...props} />
    </QueryClientProvider>
  )
  return handlers
}

describe('BotPanel', () => {
  it('saves the colour picked, over the free one a new bot starts on', async () => {
    const user = userEvent.setup()
    renderPanel()

    expect(screen.getByRole('button', { name: 'Use green' })).toHaveAttribute(
      'aria-pressed',
      'true'
    )
    await user.type(screen.getByLabelText('Name'), 'Scalper')
    await user.click(screen.getByRole('button', { name: 'Use teal' }))
    expect(screen.getByRole('button', { name: 'Use teal' })).toHaveAttribute('aria-pressed', 'true')
    await user.click(screen.getByRole('button', { name: 'Create bot' }))

    await waitFor(() => expect(calls.created).toHaveLength(1))
    expect(calls.created[0]).toMatchObject({ name: 'Scalper', color: 'teal' })
  })

  it('creates a bot from what was typed, with trading off and every tool', async () => {
    const user = userEvent.setup()
    const handlers = renderPanel()

    const create = screen.getByRole('button', { name: 'Create bot' })
    expect(create).toBeDisabled()
    expect(screen.getByRole('switch', { name: 'May place orders' })).not.toBeChecked()

    await user.type(screen.getByLabelText('Name'), 'Scalper')
    await user.type(screen.getByLabelText('Instructions'), 'Keep answers short.')
    await user.click(create)

    await waitFor(() => expect(calls.created).toHaveLength(1))
    expect(calls.created[0]).toEqual({
      name: 'Scalper',
      description: null,
      instructions: 'Keep answers short.',
      color: 'green',
      model_id: null,
      reasoning_effort: null,
      toolkits: null,
      connectors: null,
      may_trade: false,
      paper: false,
    })
    await waitFor(() =>
      expect(handlers.onSaved).toHaveBeenCalledWith(expect.objectContaining({ id: 8 }), true)
    )
    expect(handlers.onOpenChange).toHaveBeenCalledWith(false)
  })

  it('saves a bot set to trade on paper, which is off until switched on', async () => {
    const user = userEvent.setup()
    renderPanel({ bot: DESK })

    const paper = screen.getByRole('switch', { name: 'Trade on paper' })
    expect(paper).not.toBeChecked()
    await user.click(paper)
    await user.click(screen.getByRole('button', { name: 'Save' }))

    await waitFor(() => expect(calls.updated).toHaveLength(1))
    expect(calls.updated[0][1].paper).toBe(true)
  })

  it('starts a chosen tool list from every tool, and saves what is left ticked', async () => {
    const user = userEvent.setup()
    renderPanel({ bot: DESK })

    await user.click(await screen.findByRole('combobox', { name: 'Tools' }))
    await user.click(await screen.findByRole('option', { name: 'Chosen tools' }))

    const web = await screen.findByRole('checkbox', { name: 'Search and read the web' })
    expect(screen.getByRole('checkbox', { name: 'Quotes, depth and history' })).toBeChecked()
    expect(web).toBeChecked()
    await user.click(web)
    await user.click(screen.getByRole('button', { name: 'Save' }))

    await waitFor(() => expect(calls.updated).toHaveLength(1))
    const [id, values] = calls.updated[0]
    expect(id).toBe(DESK.id)
    expect(values.toolkits).toEqual(['market', 'options'])
    expect(values.name).toBe('Options desk')
  })

  it('puts earlier instructions from the history back in the editor, to save', async () => {
    calls.history = [
      {
        id: 3,
        at: '2026-12-06T09:00:00Z',
        actor: 'person',
        field: 'instructions',
        summary: 'Instructions: 19 to 0 characters',
        before: 'Keep answers short.',
        after: '',
        restorable: true,
      },
    ]
    const user = userEvent.setup()
    renderPanel({ bot: DESK })

    await user.click(await screen.findByRole('button', { name: 'Earlier version' }))
    await user.click(screen.getByRole('button', { name: 'Put back in the editor' }))

    expect(screen.getByLabelText('Instructions')).toHaveValue('Keep answers short.')
    expect(screen.getByRole('button', { name: 'In the editor' })).toBeDisabled()
    expect(calls.updated).toEqual([])
    await user.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(calls.updated).toHaveLength(1))
    expect(calls.updated[0][1].instructions).toBe('Keep answers short.')
  })

  it('asks before deleting a bot, and says its chats stay under the built-in bot', async () => {
    const user = userEvent.setup()
    const handlers = renderPanel({ bot: DESK })

    await user.click(screen.getByRole('button', { name: 'Delete' }))
    const confirm = await screen.findByRole('dialog', { name: 'Delete Options desk?' })
    expect(confirm).toHaveTextContent('Its chats stay, under OpenAlgo.')
    expect(calls.deleted).toEqual([])

    await user.click(within(confirm).getByRole('button', { name: 'Delete' }))

    await waitFor(() => expect(calls.deleted).toEqual([DESK.id]))
    expect(handlers.onDeleted).toHaveBeenCalledWith(DESK.id)
  })
})
