import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { AgentModel } from '@/api/agent'
import type { ConversationPin } from '@/lib/agent/engines'
import {
  claudeSnapshot,
  codexSnapshot,
  engineModelRow,
  listing,
  modelRow,
} from '@/test/engineFixtures'
import { render, screen, userEvent, waitFor, within } from '@/test/test-utils'
import { ModelPicker } from './ModelPicker'

let models: AgentModel[] = []

const usable = () =>
  listing([
    claudeSnapshot({ enabled: true, confinement: 'confined' }),
    codexSnapshot({ enabled: true }),
  ])

const getEngines = vi.fn(async () => usable())

vi.mock('@/api/agent', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/api/agent')>()),
  listModels: async () => models,
}))

vi.mock('@/api/agentEngines', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/api/agentEngines')>()),
  getEngines: () => getEngines(),
}))

const api = modelRow({ id: 1, is_default: true })
const claude = engineModelRow('claude_code', 'Claude Code', { id: 2 })
const codex = engineModelRow('codex', 'Codex', {
  id: 3,
  model_name: 'codex/gpt-6-luna',
  display_name: 'Codex: GPT-6-Luna',
})

function renderPicker(
  props: {
    pin?: ConversationPin
    hideEngines?: boolean
    onChange?: (id: number | null) => void
  } = {}
) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={client}>
      <ModelPicker value={null} onChange={props.onChange ?? vi.fn()} {...props} />
    </QueryClientProvider>
  )
}

async function openMenu() {
  await userEvent.click(await screen.findByRole('button', { name: /^Model / }))
  return screen.findByRole('menu')
}

function option(name: RegExp) {
  return screen.getByRole('menuitemradio', { name })
}

beforeEach(() => {
  models = [api, claude, codex]
  getEngines.mockReset()
  getEngines.mockImplementation(async () => usable())
})

describe('ModelPicker engines group', () => {
  it('lists engine rows under Engines, each naming the engine it runs on', async () => {
    renderPicker()
    await openMenu()

    const group = await screen.findByRole('group', { name: 'Engines' })
    const rows = within(group).getAllByRole('menuitemradio')
    expect(rows).toHaveLength(2)
    expect(await within(group).findByText('runs on Claude Code')).toBeInTheDocument()
    expect(within(group).getByText('runs on Codex')).toBeInTheDocument()
    expect(within(group).queryByText(/GPT-6\.1 Sol/)).toBeNull()
    for (const row of [option(/GPT-6\.1 Sol/), option(/Claude Code: its default model/)]) {
      expect(row).not.toHaveAttribute('aria-disabled')
    }
  })

  it('disables an engine that has not passed its safety test, with the route sentence', async () => {
    renderPicker()
    await openMenu()
    await screen.findByText('runs on Codex')

    const codexRow = option(/Codex: GPT-6-Luna/)
    await waitFor(() => expect(codexRow).toHaveAttribute('aria-disabled', 'true'))
    expect(codexRow).toHaveAttribute(
      'title',
      'Run the safety test for Codex in Settings, Engines, before chatting with it.'
    )
  })

  it('disables API models and other engines in a conversation pinned to an engine', async () => {
    const onChange = vi.fn()
    renderPicker({ pin: { engine: 'claude_code' }, onChange })
    await openMenu()
    await screen.findByText('runs on Claude Code')

    const apiRow = option(/GPT-6\.1 Sol/)
    expect(apiRow).toHaveAttribute('aria-disabled', 'true')
    expect(apiRow).toHaveAttribute(
      'title',
      'This conversation runs on Claude Code. Start a new conversation to use API models.'
    )
    const codexRow = option(/Codex: GPT-6-Luna/)
    expect(codexRow).toHaveAttribute('aria-disabled', 'true')
    expect(codexRow).toHaveAttribute(
      'title',
      'This conversation runs on Claude Code. Start a new conversation to use Codex.'
    )
    const claudeRow = option(/Claude Code: its default model/)
    expect(claudeRow).not.toHaveAttribute('aria-disabled')
    expect(claudeRow).not.toHaveAttribute('title')

    await userEvent.click(apiRow)
    expect(onChange).not.toHaveBeenCalled()
  })

  it('disables every engine in a conversation that has API-model turns', async () => {
    renderPicker({ pin: 'api' })
    await openMenu()
    await screen.findByText('runs on Claude Code')

    expect(option(/GPT-6\.1 Sol/)).not.toHaveAttribute('aria-disabled')
    expect(option(/Claude Code: its default model/)).toHaveAttribute(
      'title',
      'This conversation runs on API models. Start a new conversation to use Claude Code.'
    )
    expect(option(/Codex: GPT-6-Luna/)).toHaveAttribute('aria-disabled', 'true')
  })

  it('disables an engine that is switched off for chats, with the route sentence', async () => {
    getEngines.mockImplementation(async () =>
      listing([claudeSnapshot({ enabled: false, confinement: 'confined' }), codexSnapshot()])
    )
    renderPicker()
    await openMenu()
    await screen.findByText('runs on Claude Code')

    const claudeRow = option(/Claude Code: its default model/)
    await waitFor(() => expect(claudeRow).toHaveAttribute('aria-disabled', 'true'))
    expect(claudeRow).toHaveAttribute(
      'title',
      'Claude Code is switched off for chats. Turn it on in Settings, Engines.'
    )
    expect(option(/GPT-6\.1 Sol/)).not.toHaveAttribute('aria-disabled')
  })

  it('disables an engine that is on but signed out, and says so on the trigger', async () => {
    getEngines.mockImplementation(async () =>
      listing([claudeSnapshot({ enabled: true, confinement: 'confined', signed_in: false })])
    )
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    render(
      <QueryClientProvider client={client}>
        <ModelPicker value={2} onChange={vi.fn()} />
      </QueryClientProvider>
    )
    const signedOut =
      'Claude Code is signed out on the machine running OpenAlgo. Sign in to it as the Engines panel shows, then choose Check again.'

    const trigger = await screen.findByRole('button', { name: /^Model Claude Code/ })
    await waitFor(() => expect(trigger).toHaveAttribute('title', signedOut))
    await userEvent.click(trigger)
    const claudeRow = await screen.findByRole('menuitemradio', {
      name: /Claude Code: its default model/,
    })
    expect(claudeRow).toHaveAttribute('aria-disabled', 'true')
    expect(claudeRow).toHaveAttribute('title', signedOut)
    expect(option(/GPT-6\.1 Sol/)).not.toHaveAttribute('aria-disabled')
  })

  it('disables an engine that is on but has not passed its safety test', async () => {
    getEngines.mockImplementation(async () =>
      listing([claudeSnapshot({ enabled: true }), codexSnapshot({ enabled: true })])
    )
    renderPicker()
    await openMenu()
    await screen.findByText('runs on Claude Code')

    const claudeRow = option(/Claude Code: its default model/)
    await waitFor(() => expect(claudeRow).toHaveAttribute('aria-disabled', 'true'))
    expect(claudeRow).toHaveAttribute(
      'title',
      'Run the safety test for Claude Code in Settings, Engines, before chatting with it.'
    )
    expect(option(/Codex: GPT-6-Luna/)).toHaveAttribute('aria-disabled', 'true')
    expect(option(/GPT-6\.1 Sol/)).not.toHaveAttribute('aria-disabled')
  })

  it('says on the trigger why the picked model cannot run in this conversation', async () => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    render(
      <QueryClientProvider client={client}>
        <ModelPicker value={2} onChange={vi.fn()} pin="api" />
      </QueryClientProvider>
    )

    const trigger = await screen.findByRole('button', { name: /^Model Claude Code/ })
    await waitFor(() =>
      expect(trigger).toHaveAttribute(
        'title',
        'This conversation runs on API models. Start a new conversation to use Claude Code.'
      )
    )
  })

  it('leaves engine rows out where engines do not answer, and asks for no engine names', async () => {
    renderPicker({ hideEngines: true })
    await openMenu()

    expect(screen.queryByRole('group', { name: 'Engines' })).toBeNull()
    expect(screen.getAllByRole('menuitemradio')).toHaveLength(1)
    expect(getEngines).not.toHaveBeenCalled()
  })

  it('asks for no engine names when no engine row is registered', async () => {
    models = [api]
    renderPicker()
    await openMenu()

    expect(screen.queryByText('Engines')).toBeNull()
    expect(getEngines).not.toHaveBeenCalled()
  })
})
