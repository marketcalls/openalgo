import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { AgentModel, ReasoningEffort } from '@/api/agent'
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
    value?: number | null
    effort?: ReasoningEffort
    onEffortChange?: (effort: ReasoningEffort) => void
    onManage?: () => void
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

function rail() {
  return screen.getByRole('group', { name: 'Providers' })
}

async function showProvider(name: string) {
  await userEvent.click(await within(rail()).findByRole('menuitemradio', { name }))
}

beforeEach(() => {
  models = [api, claude, codex]
  getEngines.mockReset()
  getEngines.mockImplementation(async () => usable())
})

describe('ModelPicker providers', () => {
  it('opens on the provider of the model in use, with a rail of every provider', async () => {
    renderPicker()
    await openMenu()

    const entries = await within(rail()).findAllByRole('menuitemradio')
    await waitFor(() =>
      expect(entries.map((entry) => entry.getAttribute('aria-label'))).toEqual([
        'Claude Code',
        'Codex',
        'OpenAI',
      ])
    )
    expect(within(rail()).getByRole('menuitemradio', { name: 'OpenAI' })).toHaveAttribute(
      'aria-checked',
      'true'
    )
    expect(screen.getByText('Choose a model for this chat.')).toBeInTheDocument()
    expect(screen.getAllByRole('menuitemradio', { name: /GPT-6\.1 Sol/ })).toHaveLength(1)
    expect(screen.queryByRole('menuitemradio', { name: /Codex: GPT-6-Luna/ })).toBeNull()
  })

  it('lists an engine as a provider of its own, under Cloud', async () => {
    renderPicker()
    await openMenu()
    await showProvider('Claude Code')

    expect(screen.getByText('Cloud')).toBeInTheDocument()
    expect(screen.getByText('API keys')).toBeInTheDocument()
    expect(option(/Claude Code: its default model/)).not.toHaveAttribute('aria-disabled')
    expect(screen.queryByRole('menuitemradio', { name: /GPT-6\.1 Sol/ })).toBeNull()
  })

  it('marks an engine that cannot answer, and says why above its models', async () => {
    renderPicker()
    await openMenu()
    const sentence = 'Run the safety test for Codex in Agent settings, before chatting with it.'

    const entry = await within(rail()).findByRole('menuitemradio', { name: 'Codex' })
    await waitFor(() => expect(entry).toHaveAttribute('title', 'Codex · Not ready'))
    await showProvider('Codex')
    expect(screen.getByText(sentence)).toBeInTheDocument()
    const codexRow = option(/Codex: GPT-6-Luna/)
    expect(codexRow).toHaveAttribute('aria-disabled', 'true')
    expect(codexRow).toHaveAttribute('title', sentence)
  })

  it('disables API models and other engines in a conversation pinned to an engine', async () => {
    const onChange = vi.fn()
    renderPicker({ pin: { engine: 'claude_code' }, onChange })
    await openMenu()

    const apiRow = option(/GPT-6\.1 Sol/)
    expect(apiRow).toHaveAttribute('aria-disabled', 'true')
    expect(apiRow).toHaveAttribute(
      'title',
      'This conversation runs on Claude Code. Start a new conversation to use API models.'
    )
    await userEvent.click(apiRow)
    expect(onChange).not.toHaveBeenCalled()

    await showProvider('Codex')
    const codexRow = option(/Codex: GPT-6-Luna/)
    expect(codexRow).toHaveAttribute('aria-disabled', 'true')
    expect(codexRow).toHaveAttribute(
      'title',
      'This conversation runs on Claude Code. Start a new conversation to use Codex.'
    )
    await showProvider('Claude Code')
    const claudeRow = option(/Claude Code: its default model/)
    expect(claudeRow).not.toHaveAttribute('aria-disabled')
    expect(claudeRow).not.toHaveAttribute('title')
  })

  it('disables every engine in a conversation that has API-model turns', async () => {
    renderPicker({ pin: 'api' })
    await openMenu()

    expect(option(/GPT-6\.1 Sol/)).not.toHaveAttribute('aria-disabled')
    await showProvider('Claude Code')
    expect(option(/Claude Code: its default model/)).toHaveAttribute(
      'title',
      'This conversation runs on API models. Start a new conversation to use Claude Code.'
    )
    await showProvider('Codex')
    expect(option(/Codex: GPT-6-Luna/)).toHaveAttribute('aria-disabled', 'true')
  })

  it('disables an engine that is switched off for chats, with the route sentence', async () => {
    getEngines.mockImplementation(async () =>
      listing([claudeSnapshot({ enabled: false, confinement: 'confined' }), codexSnapshot()])
    )
    renderPicker()
    await openMenu()
    await showProvider('Claude Code')

    const claudeRow = option(/Claude Code: its default model/)
    await waitFor(() => expect(claudeRow).toHaveAttribute('aria-disabled', 'true'))
    expect(claudeRow).toHaveAttribute(
      'title',
      'Claude Code is switched off for chats. Turn it on in Agent settings.'
    )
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
      'Claude Code is signed out on the machine running OpenAlgo. Sign in to it as Agent settings shows, then choose Check again.'

    const trigger = await screen.findByRole('button', { name: /^Model Claude Code/ })
    await waitFor(() => expect(trigger).toHaveAttribute('title', signedOut))
    await userEvent.click(trigger)
    const claudeRow = await screen.findByRole('menuitemradio', {
      name: /Claude Code: its default model/,
    })
    expect(claudeRow).toHaveAttribute('aria-disabled', 'true')
    expect(claudeRow).toHaveAttribute('title', signedOut)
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

  it('leaves engines out where engines do not answer, and asks for no engine names', async () => {
    renderPicker({ hideEngines: true })
    await openMenu()

    expect(
      within(rail())
        .getAllByRole('menuitemradio')
        .map((entry) => entry.getAttribute('aria-label'))
    ).toEqual(['OpenAI'])
    expect(screen.queryByText('Cloud')).toBeNull()
    expect(getEngines).not.toHaveBeenCalled()
  })

  it('asks for no engine names when no engine row is registered', async () => {
    models = [api]
    renderPicker()
    await openMenu()

    expect(screen.queryByText('Cloud')).toBeNull()
    expect(getEngines).not.toHaveBeenCalled()
  })

  it('says a pick sets the bot when it sits in the bot panel', async () => {
    models = [api]
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    render(
      <QueryClientProvider client={client}>
        <ModelPicker value={null} onChange={vi.fn()} scope="bot" variant="row" />
      </QueryClientProvider>
    )
    await openMenu()

    expect(screen.getByText('Choose a model for this bot.')).toBeInTheDocument()
  })
})

const openai = (id: number, name: string) =>
  modelRow({ id, model_name: name.toLowerCase().replace(/ /g, '-'), display_name: name })

const SEVEN_OPENAI = [
  openai(11, 'GPT A'),
  openai(12, 'GPT B'),
  openai(13, 'GPT C'),
  openai(14, 'GPT D'),
  openai(15, 'GPT E'),
  openai(16, 'GPT F'),
  openai(17, 'Mini G'),
]

describe('ModelPicker menu', () => {
  it('suggests four models, the rest behind Show all, and the one in use always', async () => {
    models = SEVEN_OPENAI.slice(0, 6)
    const user = userEvent.setup()
    renderPicker({ value: 16 })
    await openMenu()

    const suggested = screen.getByRole('group', { name: 'Suggested' })
    expect(
      within(suggested)
        .getAllByRole('menuitemradio')
        .map((row) => row.textContent)
    ).toEqual(['GPT A', 'GPT B', 'GPT C', 'GPT D', 'GPT F'])
    await user.click(screen.getByRole('menuitem', { name: 'Show all 6 models' }))
    const all = screen.getByRole('group', { name: 'All models · 6' })
    expect(within(all).getAllByRole('menuitemradio')).toHaveLength(6)
    await user.click(screen.getByRole('menuitem', { name: 'Show suggested only' }))
    expect(screen.getByRole('group', { name: 'Suggested' })).toBeInTheDocument()
  })

  it('marks the default model and the bot model a chat follows', async () => {
    models = [
      modelRow({ id: 1, display_name: 'GPT One', is_default: true }),
      modelRow({ id: 2, display_name: 'GPT Two' }),
    ]
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    render(
      <QueryClientProvider client={client}>
        <ModelPicker value={null} onChange={vi.fn()} follow={{ botName: 'Scout', modelId: 2 }} />
      </QueryClientProvider>
    )
    await openMenu()

    expect(option(/^GPT One/)).toHaveTextContent('GPT OneDefault')
    expect(option(/^GPT Two/)).toHaveTextContent("GPT Two(bot's model)")
    expect(screen.getByRole('menuitemradio', { name: /Use Scout's model/ })).toHaveAttribute(
      'aria-checked',
      'true'
    )
  })

  it("searches a provider's models once it has more than six", async () => {
    models = SEVEN_OPENAI
    const user = userEvent.setup()
    renderPicker()
    await openMenu()

    await user.type(screen.getByRole('textbox', { name: 'Search models' }), 'gpt')
    expect(
      within(screen.getByRole('group', { name: '6 results' })).getAllByRole('menuitemradio')
    ).toHaveLength(6)
    expect(screen.queryByRole('menuitem', { name: /Show all/ })).toBeNull()
    await user.type(screen.getByRole('textbox', { name: 'Search models' }), 'zzz')
    expect(screen.getByText('Nothing matches “gptzzz”')).toBeInTheDocument()
  })

  it('sets the reasoning for the next turn from the row under the models', async () => {
    models = [modelRow({ id: 1, is_default: true, supports_reasoning: true })]
    const onEffortChange = vi.fn()
    const user = userEvent.setup()
    renderPicker({ effort: 'off', onEffortChange })
    await openMenu()

    const levels = screen.getByRole('group', { name: 'Reasoning' })
    expect(within(levels).getByRole('menuitemradio', { name: 'Auto' })).toHaveAttribute(
      'aria-checked',
      'true'
    )
    await user.click(within(levels).getByRole('menuitemradio', { name: 'High' }))
    expect(onEffortChange).toHaveBeenCalledWith('high')
  })

  it('says why a model that does not reason offers no levels', async () => {
    models = [modelRow({ id: 1, is_default: true, supports_reasoning: false })]
    renderPicker({ onEffortChange: vi.fn() })
    await openMenu()

    expect(screen.queryByRole('group', { name: 'Reasoning' })).toBeNull()
    expect(screen.getByText('Not offered by GPT-6.1 Sol')).toHaveAttribute(
      'title',
      expect.stringContaining('GPT-6.1 Sol does not take a reasoning effort')
    )
  })

  it('opens the model settings from its last row, and only when asked to', async () => {
    models = [api]
    const onManage = vi.fn()
    const user = userEvent.setup()
    const view = renderPicker()
    await openMenu()
    expect(screen.queryByRole('menuitem', { name: 'Manage models' })).toBeNull()
    view.unmount()

    renderPicker({ onManage })
    await openMenu()
    await user.click(screen.getByRole('menuitem', { name: 'Manage models' }))
    expect(onManage).toHaveBeenCalledTimes(1)
  })
})
