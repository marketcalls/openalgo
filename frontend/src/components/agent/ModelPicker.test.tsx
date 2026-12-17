import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { type AgentModel, agentQueryKeys, type CatalogAi, type ReasoningEffort } from '@/api/agent'
import type { ConversationPin } from '@/lib/agent/engines'
import {
  claudeSnapshot,
  codexSnapshot,
  engineModelRow,
  listing,
  modelRow,
  opencodeSnapshot,
} from '@/test/engineFixtures'
import { act, render, screen, userEvent, waitFor, within } from '@/test/test-utils'
import { ModelPicker } from './ModelPicker'

let models: AgentModel[] = []
let catalog: CatalogAi[] = []

const usable = () =>
  listing([
    claudeSnapshot({ enabled: true, confinement: 'confined' }),
    codexSnapshot({ enabled: true }),
  ])

const getEngines = vi.fn(async () => usable())
const pickCatalogModel = vi.fn()
const readCatalog = vi.fn(async () => catalog)

vi.mock('@/api/agent', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/api/agent')>()),
  listModels: async () => models,
  listModelCatalog: () => readCatalog(),
  pickCatalogModel: (ai: string, model: string) => pickCatalogModel(ai, model),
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

function openaiCatalog(names: string[], rows: Record<string, number> = {}): CatalogAi {
  return {
    key: 'api:openai',
    title: 'OpenAI',
    section: 'api',
    addable: true,
    default: null,
    models: names.map((name) => ({
      name,
      label: name,
      reasoning: name.includes('think'),
      row_id: rows[name] ?? null,
    })),
  }
}

interface PickerProps {
  pin?: ConversationPin
  hideEngines?: boolean
  onChange?: (id: number | null) => void
  value?: number | null
  effort?: ReasoningEffort
  onEffortChange?: (effort: ReasoningEffort) => void
  onManage?: () => void
  follow?: { botName: string; modelId: number | null }
  scope?: 'chat' | 'bot'
}

function renderPicker(props: PickerProps = {}) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const rendered = render(
    <QueryClientProvider client={client}>
      <ModelPicker value={null} onChange={props.onChange ?? vi.fn()} {...props} />
    </QueryClientProvider>
  )
  return { ...rendered, client }
}

function slowAdd(): (row: AgentModel) => void {
  let answer: (row: AgentModel) => void = () => {}
  pickCatalogModel.mockReturnValue(
    new Promise<AgentModel>((resolve) => {
      answer = resolve
    })
  )
  return (row) => answer(row)
}

async function openMenu() {
  await userEvent.click(await screen.findByRole('button', { name: /^Model / }))
  return screen.findByRole('menu')
}

function option(name: RegExp) {
  return screen.getByRole('menuitemradio', { name })
}

async function openAiPage() {
  await userEvent.click(await screen.findByRole('menuitem', { name: /^AI: / }))
}

async function browse(name: string | RegExp) {
  await openAiPage()
  await userEvent.click(await screen.findByRole('menuitem', { name }))
}

async function openModelPage() {
  await userEvent.click(await screen.findByRole('menuitem', { name: /^Model: / }))
}

beforeEach(() => {
  models = [api, claude, codex]
  catalog = []
  getEngines.mockReset()
  getEngines.mockImplementation(async () => usable())
  pickCatalogModel.mockReset()
  readCatalog.mockClear()
})

describe('ModelPicker pages', () => {
  it('asks three things: the AI, the model and the thinking level', async () => {
    models = [modelRow({ id: 1, is_default: true, supports_reasoning: true })]
    renderPicker({ onEffortChange: vi.fn() })
    await openMenu()

    expect(screen.getByRole('menuitem', { name: 'AI: OpenAI' })).toBeInTheDocument()
    expect(screen.getByRole('menuitem', { name: 'Model: GPT-6.1 Sol' })).toBeInTheDocument()
    expect(screen.getByRole('group', { name: 'Thinking' })).toBeInTheDocument()
  })

  it('lists every AI under Cloud and API keys, with the one in use checked', async () => {
    renderPicker()
    await openMenu()
    await openAiPage()

    const cloud = screen.getByRole('group', { name: 'Cloud' })
    await waitFor(() =>
      expect(
        within(cloud)
          .getAllByRole('menuitem')
          .map((entry) => entry.getAttribute('aria-label'))
      ).toEqual(['Claude Code', 'Codex, not ready'])
    )
    const keys = screen.getByRole('group', { name: 'API keys' })
    expect(within(keys).getByRole('menuitem', { name: 'OpenAI' })).toBeInTheDocument()
  })

  it('changes nothing while an AI is browsed, and picks only when a model is chosen', async () => {
    const onChange = vi.fn()
    renderPicker({ onChange })
    await openMenu()
    await browse('Claude Code')

    expect(onChange).not.toHaveBeenCalled()
    await userEvent.click(option(/Claude Code: its default model/))
    expect(onChange).toHaveBeenCalledWith(2)
  })

  it('tells a screen reader how many models each AI offers and which one is in use', async () => {
    renderPicker()
    await openMenu()
    await openAiPage()

    expect(await screen.findByRole('menuitem', { name: 'OpenAI' })).toHaveAccessibleDescription(
      '1 model, in use'
    )
    expect(screen.getByRole('menuitem', { name: /^Codex/ })).toHaveAccessibleDescription('1 model')
  })

  it('goes back a page with Escape, and closes from the first page', async () => {
    renderPicker()
    await openMenu()
    await openModelPage()
    expect(screen.getByRole('menuitem', { name: 'Back' })).toBeInTheDocument()

    await userEvent.keyboard('{Escape}')
    expect(await screen.findByRole('menuitem', { name: /^AI: / })).toBeInTheDocument()
    await userEvent.keyboard('{Escape}')
    await waitFor(() => expect(screen.queryByRole('menu')).toBeNull())
  })

  it('marks an engine that cannot answer, and says why above its models', async () => {
    renderPicker()
    await openMenu()
    const sentence = 'Run the safety test for Codex in Agent settings, before chatting with it.'

    await openAiPage()
    const entry = await screen.findByRole('menuitem', { name: 'Codex, not ready' })
    expect(entry).toHaveAttribute('title', sentence)
    await userEvent.click(entry)
    expect(screen.getByText(sentence)).toBeInTheDocument()
    const codexRow = option(/Codex: GPT-6-Luna/)
    expect(codexRow).toHaveAttribute('aria-disabled', 'true')
    expect(codexRow).toHaveAttribute('title', sentence)
  })

  it('disables API models and other engines in a conversation pinned to an engine', async () => {
    const onChange = vi.fn()
    renderPicker({ pin: { engine: 'claude_code' }, onChange })
    await openMenu()
    await openModelPage()

    const apiRow = option(/GPT-6\.1 Sol/)
    expect(apiRow).toHaveAttribute('aria-disabled', 'true')
    expect(apiRow).toHaveAttribute(
      'title',
      'This conversation runs on Claude Code. Start a new conversation to use API models.'
    )
    await userEvent.click(apiRow)
    expect(onChange).not.toHaveBeenCalled()

    await userEvent.click(screen.getByRole('menuitem', { name: 'Back' }))
    await browse(/^Codex/)
    expect(option(/Codex: GPT-6-Luna/)).toHaveAttribute(
      'title',
      'This conversation runs on Claude Code. Start a new conversation to use Codex.'
    )
    await userEvent.click(screen.getByRole('menuitem', { name: 'Back' }))
    await userEvent.click(await screen.findByRole('menuitem', { name: 'Claude Code' }))
    const claudeRow = option(/Claude Code: its default model/)
    expect(claudeRow).not.toHaveAttribute('aria-disabled')
    expect(claudeRow).not.toHaveAttribute('title')
  })

  it('disables every engine in a conversation that has API-model turns', async () => {
    renderPicker({ pin: 'api' })
    await openMenu()
    await browse(/^Claude Code/)

    expect(option(/Claude Code: its default model/)).toHaveAttribute(
      'title',
      'This conversation runs on API models. Start a new conversation to use Claude Code.'
    )
  })

  it('disables an engine that is on but signed out, and says so on the trigger', async () => {
    getEngines.mockImplementation(async () =>
      listing([claudeSnapshot({ enabled: true, confinement: 'confined', signed_in: false })])
    )
    renderPicker({ value: 2 })
    const signedOut =
      'Claude Code is signed out on the machine running OpenAlgo. Sign in to it as Agent settings shows, then choose Check again.'

    const trigger = await screen.findByRole('button', { name: /^Model Claude Code/ })
    await waitFor(() => expect(trigger).toHaveAttribute('title', signedOut))
    await userEvent.click(trigger)
    await openModelPage()
    const claudeRow = await screen.findByRole('menuitemradio', {
      name: /Claude Code: its default model/,
    })
    expect(claudeRow).toHaveAttribute('aria-disabled', 'true')
    expect(claudeRow).toHaveAttribute('title', signedOut)
  })

  it("marks a model whose sign-in OpenAlgo's OpenCode lacks, links the Engines page, and still picks it", async () => {
    const goSignIn =
      'Sign in to OpenCode Go on the machine running OpenAlgo, as the Engines page shows.'
    getEngines.mockImplementation(async () =>
      listing([opencodeSnapshot({ enabled: true, confinement: 'confined' })])
    )
    models = [
      api,
      engineModelRow('opencode', 'OpenCode', {
        id: 9,
        model_name: 'opencode/opencode-go/deepseek-v4.1-flash',
        display_name: 'OpenCode Go: deepseek-v4.1-flash',
        sign_in_needed: goSignIn,
      }),
      engineModelRow('opencode', 'OpenCode', {
        id: 10,
        model_name: 'opencode/opencode/big-pickle',
        display_name: 'OpenCode Zen: big-pickle',
        sign_in_needed: null,
      }),
    ]
    const onChange = vi.fn()
    renderPicker({ onChange })
    await openMenu()
    await browse(/^OpenCode/)

    const marked = await screen.findByRole('menuitemradio', {
      name: 'OpenCode Go: deepseek-v4.1-flash',
    })
    expect(marked).toHaveAttribute('title', goSignIn)
    expect(marked).toHaveTextContent('Sign in')
    expect(marked).not.toHaveAttribute('aria-disabled', 'true')
    const unmarked = option(/OpenCode Zen: big-pickle/)
    expect(unmarked).not.toHaveAttribute('title')
    expect(unmarked).not.toHaveTextContent('Sign in')
    expect(screen.getByRole('menuitem', { name: goSignIn })).toHaveAttribute(
      'href',
      '/agent/config/engines'
    )

    await userEvent.click(marked)
    expect(onChange).toHaveBeenCalledWith(9)
  })

  it("says on the trigger and the first page why a marked model's turn would be refused", async () => {
    const goSignIn =
      'Sign in to OpenCode Go on the machine running OpenAlgo, as the Engines page shows.'
    getEngines.mockImplementation(async () =>
      listing([opencodeSnapshot({ enabled: true, confinement: 'confined' })])
    )
    models = [
      api,
      engineModelRow('opencode', 'OpenCode', {
        id: 9,
        model_name: 'opencode/opencode-go/deepseek-v4.1-flash',
        display_name: 'OpenCode Go: deepseek-v4.1-flash',
        sign_in_needed: goSignIn,
      }),
    ]
    renderPicker({ value: 9 })

    const trigger = await screen.findByRole('button', { name: /^Model OpenCode Go/ })
    await waitFor(() => expect(trigger).toHaveAttribute('title', goSignIn))
    await userEvent.click(trigger)
    expect(
      await screen.findByRole('menuitem', {
        name: `Model: OpenCode Go: deepseek-v4.1-flash, ${goSignIn}`,
      })
    ).toHaveTextContent('Not ready')
  })

  it('says on the trigger why the picked model cannot run in this conversation', async () => {
    renderPicker({ value: 2, pin: 'api' })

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
    await openAiPage()

    expect(screen.getAllByRole('menuitem', { name: /^(OpenAI|Claude Code|Codex)/ })).toHaveLength(1)
    expect(screen.queryByRole('group', { name: 'Cloud' })).toBeNull()
    expect(getEngines).not.toHaveBeenCalled()
  })

  it('asks for no engine names when no engine is registered or connected', async () => {
    models = [api]
    renderPicker()
    await openMenu()
    await openAiPage()

    expect(screen.queryByRole('group', { name: 'Cloud' })).toBeNull()
    expect(getEngines).not.toHaveBeenCalled()
  })

  it('offers the default model in the bot panel, read as the default', async () => {
    models = [api]
    const onChange = vi.fn()
    renderPicker({ scope: 'bot', value: 1, onChange })

    await openMenu()
    await userEvent.click(screen.getByRole('menuitemradio', { name: /^Use the default model/ }))
    expect(onChange).toHaveBeenCalledWith(null)
  })
})

describe('ModelPicker catalog', () => {
  it("offers every model a connected AI lists, beside the trader's own", async () => {
    models = [api]
    catalog = [openaiCatalog(['gpt-6.1-mini', 'gpt-6.1-sol'], { 'gpt-6.1-sol': 1 })]
    renderPicker()
    await openMenu()
    await openModelPage()

    const yours = await screen.findByRole('group', { name: 'Your models' })
    expect(
      within(yours)
        .getAllByRole('menuitemradio')
        .map((row) => row.textContent)
    ).toEqual(['GPT-6.1 SolDefault'])
    const more = screen.getByRole('group', { name: 'More from OpenAI' })
    expect(
      within(more)
        .getAllByRole('menuitemradio')
        .map((row) => row.textContent)
    ).toEqual(['gpt-6.1-mini'])
  })

  it('adds the row of a model never used before, then picks it', async () => {
    models = [api]
    catalog = [openaiCatalog(['gpt-6.1-mini', 'gpt-6.1-sol'], { 'gpt-6.1-sol': 1 })]
    const added = modelRow({ id: 11, model_name: 'gpt-6.1-mini', display_name: 'gpt-6.1-mini' })
    pickCatalogModel.mockResolvedValue(added)
    const onChange = vi.fn()
    renderPicker({ onChange })
    await openMenu()
    await openModelPage()

    await userEvent.click(await screen.findByRole('menuitemradio', { name: 'gpt-6.1-mini' }))

    await waitFor(() => expect(onChange).toHaveBeenCalledWith(11))
    expect(pickCatalogModel).toHaveBeenCalledWith('api:openai', 'gpt-6.1-mini')
  })

  it('keeps a newer pick when a slower add answers after it', async () => {
    const nano = modelRow({ id: 5, model_name: 'gpt-6.1-nano', display_name: 'gpt-6.1-nano' })
    models = [api, nano]
    catalog = [
      openaiCatalog(['gpt-6.1-mini', 'gpt-6.1-sol', 'gpt-6.1-nano'], {
        'gpt-6.1-sol': 1,
        'gpt-6.1-nano': 5,
      }),
    ]
    const answer = slowAdd()
    const onChange = vi.fn()
    renderPicker({ onChange })
    await openMenu()
    await openModelPage()

    await userEvent.click(await screen.findByRole('menuitemradio', { name: 'gpt-6.1-mini' }))
    await userEvent.click(screen.getByRole('menuitemradio', { name: 'gpt-6.1-nano' }))
    await act(async () => {
      answer(modelRow({ id: 11, model_name: 'gpt-6.1-mini', display_name: 'gpt-6.1-mini' }))
      await new Promise((resolve) => setTimeout(resolve, 20))
    })

    expect(onChange.mock.calls).toEqual([[5]])
  })

  it('adds a model once however often it is clicked while it is being added', async () => {
    models = [api]
    catalog = [openaiCatalog(['gpt-6.1-mini', 'gpt-6.1-sol'], { 'gpt-6.1-sol': 1 })]
    slowAdd()
    renderPicker()
    await openMenu()
    await openModelPage()

    const mini = await screen.findByRole('menuitemradio', { name: 'gpt-6.1-mini' })
    await userEvent.dblClick(mini)
    await userEvent.click(mini)

    expect(pickCatalogModel).toHaveBeenCalledTimes(1)
  })

  it('reads the catalog again whenever the model list changes', async () => {
    models = [api]
    const { client } = renderPicker()
    await waitFor(() => expect(readCatalog).toHaveBeenCalledTimes(1))

    await act(() => client.invalidateQueries({ queryKey: agentQueryKeys.models() }))

    await waitFor(() => expect(readCatalog).toHaveBeenCalledTimes(2))
  })

  it('says why a model could not be added, and stays on its page', async () => {
    models = [api]
    catalog = [openaiCatalog(['gpt-6.1-mini', 'gpt-6.1-sol'], { 'gpt-6.1-sol': 1 })]
    pickCatalogModel.mockRejectedValue({
      response: { data: { message: 'OpenAI does not list that model. Pick one from the menu.' } },
    })
    const onChange = vi.fn()
    renderPicker({ onChange })
    await openMenu()
    await openModelPage()

    await userEvent.click(await screen.findByRole('menuitemradio', { name: 'gpt-6.1-mini' }))

    expect(await screen.findByRole('alert')).toHaveTextContent(
      'OpenAI does not list that model. Pick one from the menu.'
    )
    expect(onChange).not.toHaveBeenCalled()
  })

  it('suggests four models, the rest behind Show all, and the one in use always', async () => {
    const names = ['m1', 'm2', 'm3', 'm4', 'm5', 'm6', 'm7']
    models = [modelRow({ id: 7, model_name: 'm7', display_name: 'm7', is_default: true })]
    catalog = [openaiCatalog(names, { m7: 7 })]
    const user = userEvent.setup()
    renderPicker()
    await openMenu()
    await openModelPage()

    expect(
      (await screen.findAllByRole('menuitemradio')).map((row) => row.textContent?.slice(0, 2))
    ).toEqual(['m7', 'm1', 'm2', 'm3'])
    await user.click(screen.getByRole('menuitem', { name: 'Show all 7 models' }))
    expect(screen.getAllByRole('menuitemradio')).toHaveLength(7)
    await user.click(screen.getByRole('menuitem', { name: 'Show suggested only' }))
    expect(screen.getAllByRole('menuitemradio')).toHaveLength(4)
  })

  it("searches an AI's models once it has more than eight", async () => {
    const names = [
      'gpt-1',
      'gpt-2',
      'gpt-3',
      'gpt-4',
      'gpt-5',
      'gpt-6',
      'gpt-7',
      'mini-8',
      'mini-9',
    ]
    models = [modelRow({ id: 1, model_name: 'gpt-1', display_name: 'gpt-1', is_default: true })]
    catalog = [openaiCatalog(names, { 'gpt-1': 1 })]
    const user = userEvent.setup()
    renderPicker()
    await openMenu()
    await openModelPage()

    await user.type(await screen.findByRole('textbox', { name: 'Search models' }), 'mini')
    expect(screen.getAllByRole('menuitemradio').map((row) => row.textContent)).toEqual([
      'mini-8',
      'mini-9',
    ])
    expect(screen.queryByRole('menuitem', { name: /Show all/ })).toBeNull()
    await user.type(screen.getByRole('textbox', { name: 'Search models' }), 'zzz')
    expect(screen.getByText('No model matches “minizzz”')).toBeInTheDocument()
  })

  it('marks the default model and the bot model a chat follows', async () => {
    models = [
      modelRow({ id: 1, display_name: 'GPT One', is_default: true }),
      modelRow({ id: 2, model_name: 'gpt-two', display_name: 'GPT Two' }),
    ]
    renderPicker({ follow: { botName: 'Scout', modelId: 2 } })
    await openMenu()

    expect(screen.getByRole('menuitemradio', { name: /Use Scout's model/ })).toHaveAttribute(
      'aria-checked',
      'true'
    )
    await openModelPage()
    expect(option(/^GPT One/)).toHaveTextContent('GPT OneDefault')
    expect(option(/^GPT Two/)).toHaveTextContent("GPT Two(bot's model)")
  })
})

describe('ModelPicker thinking', () => {
  it('sets the thinking level for the next turn from the first page', async () => {
    models = [modelRow({ id: 1, is_default: true, supports_reasoning: true })]
    const onEffortChange = vi.fn()
    const user = userEvent.setup()
    renderPicker({ effort: 'off', onEffortChange })
    await openMenu()

    const levels = screen.getByRole('group', { name: 'Thinking' })
    expect(within(levels).getByRole('menuitemradio', { name: 'Auto' })).toHaveAttribute(
      'aria-checked',
      'true'
    )
    await user.click(within(levels).getByRole('menuitemradio', { name: 'High' }))
    expect(onEffortChange).toHaveBeenCalledWith('high')
  })

  it('says why a model that does not think offers no levels', async () => {
    models = [modelRow({ id: 1, is_default: true, supports_reasoning: false })]
    renderPicker({ onEffortChange: vi.fn() })
    await openMenu()

    expect(screen.queryByRole('group', { name: 'Thinking' })).toBeNull()
    expect(screen.getByText('Not offered by GPT-6.1 Sol')).toHaveAttribute(
      'title',
      expect.stringContaining('GPT-6.1 Sol does not take a thinking level')
    )
  })

  it('offers no thinking level until a model is chosen', async () => {
    models = [modelRow({ id: 1, supports_reasoning: true })]
    renderPicker({ onEffortChange: vi.fn() })
    await openMenu()

    expect(screen.getByRole('menuitem', { name: /^Model: Select a model/ })).toBeInTheDocument()
    expect(screen.queryByText('Thinking')).toBeNull()
    expect(screen.queryByText(/^Not offered by/)).toBeNull()
  })

  it('stays open on the thinking levels after picking a model that thinks', async () => {
    models = [api]
    catalog = [openaiCatalog(['gpt-6.1-sol', 'think-7'], { 'gpt-6.1-sol': 1 })]
    pickCatalogModel.mockResolvedValue(
      modelRow({ id: 12, model_name: 'think-7', display_name: 'think-7', supports_reasoning: true })
    )
    renderPicker({ onEffortChange: vi.fn() })
    await openMenu()
    await openModelPage()

    await userEvent.click(await screen.findByRole('menuitemradio', { name: 'think-7' }))

    expect(await screen.findByRole('menuitem', { name: /^Model: / })).toBeInTheDocument()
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
