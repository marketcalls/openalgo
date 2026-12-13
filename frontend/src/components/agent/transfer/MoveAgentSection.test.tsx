import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import type {
  ExportScope,
  TransferChoices,
  TransferSummary,
  TransferUpload,
} from '@/api/agentTransfer'
import { render, screen, userEvent, waitFor, within } from '@/test/test-utils'
import { botReview, noCounts, transferResult, transferReview } from '@/test/transferFixtures'
import { MoveAgentSection } from './MoveAgentSection'

const PROMPT = 'Write your export as JSON in the format openalgo.assistant.'

const state = vi.hoisted(() => ({
  exported: [] as ExportScope[],
  saved: [] as string[],
  checked: [] as Array<[TransferUpload, TransferChoices]>,
  imported: [] as Array<[TransferUpload, TransferChoices]>,
  copied: [] as string[],
}))

vi.mock('@/api/agentTransfer', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/api/agentTransfer')>()),
  getTransferSummary: async (): Promise<TransferSummary> => ({
    bots: 3,
    uploaded: 2,
    connectors: 1,
    chats: { count: 12, messages: 340, bytes: 1_400_000 },
  }),
  exportAgent: async (scope: ExportScope) => {
    state.exported.push(scope)
    return { fileName: 'openalgo-agent-2026-12-11.zip', blob: new Blob(['PK']) }
  },
  getAssistantPrompt: async () => ({ prompt: PROMPT, format: 'openalgo.assistant' }),
  checkImport: async (upload: TransferUpload, choices: TransferChoices) => {
    state.checked.push([upload, choices])
    const counts = noCounts()
    counts.facts = { added: 4, skipped: 0 }
    counts.routines = { added: 1, skipped: 0 }
    const merged = choices.bots?.['bot-1'] === 7
    const taken = choices.take?.['bot-1'] === true
    return transferReview({
      bots: [
        botReview({
          key: 'builtin',
          name: 'OpenAlgo',
          builtin: true,
          targets: [
            { value: 'new', label: 'A new bot' },
            { value: 'builtin', label: 'OpenAlgo' },
          ],
        }),
        botReview({
          counts,
          target: merged ? 7 : 'new',
          target_name: merged ? 'Options desk' : 'Night watch',
          offers: merged ? ['description'] : [],
          fills: merged && taken ? ['description'] : [],
          targets: [
            { value: 'new', label: 'A new bot' },
            { value: 7, label: 'Options desk' },
          ],
        }),
      ],
      packs: {
        added: ['swing-scan-2'],
        skipped: [],
        renamed: [{ what: 'uploaded skill', from: 'swing-scan', to: 'swing-scan-2' }],
      },
      connectors: { added: ['Screener'], offered: [] },
      settings: [
        { key: 'max_order_value', value: '20000', here: '50000', offered: true, reason: '' },
        {
          key: 'trading_enabled',
          value: true,
          here: false,
          offered: false,
          reason: 'Only you turn this on, in Trading.',
        },
      ],
    })
  },
  runImport: async (upload: TransferUpload, choices: TransferChoices) => {
    state.imported.push([upload, choices])
    return transferResult({
      label: 'openalgo-agent-2026-12-11.zip',
      connectors: ['Screener'],
      settings: ['max_order_value'],
      bots: [
        {
          key: 'bot-1',
          bot_id: 7,
          name: 'Options desk',
          new: false,
          counts: { facts: 4, skills: 0, routines: 1, watches: 0, calls: 0, chats: 0, archive: 0 },
          renamed: [],
        },
      ],
    })
  },
}))

vi.mock('@/lib/agent/cardImage', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/agent/cardImage')>()),
  downloadBlob: (_blob: Blob, name: string) => {
    state.saved.push(name)
  },
}))

vi.mock('@/lib/agent/transfer', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/agent/transfer')>()),
  copyText: async (text: string) => {
    state.copied.push(text)
    return true
  },
}))

beforeEach(() => {
  state.exported = []
  state.saved = []
  state.checked = []
  state.imported = []
  state.copied = []
})

function readText(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader()
    reader.onload = () => resolve(String(reader.result))
    reader.onerror = () => reject(reader.error)
    reader.readAsText(file)
  })
}

function renderSection() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={client}>
      <MoveAgentSection />
    </QueryClientProvider>
  )
}

describe('MoveAgentSection', () => {
  it('counts what the file holds and leaves the chats out unless ticked', async () => {
    const user = userEvent.setup()
    renderSection()

    expect(
      await screen.findByText(/3 bots with their memory, skills, journal, routines and watches/)
    ).toBeInTheDocument()
    expect(
      screen.getByText(/12 chats, 340 messages, about 1.4 MB before packing/)
    ).toBeInTheDocument()
    expect(
      screen.getByText(/Never in the file: API keys, the vault, broker sessions/)
    ).toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: 'Export' }))
    await waitFor(() => expect(state.exported).toEqual([{ memory: true, chats: false }]))
    expect(state.saved).toEqual(['openalgo-agent-2026-12-11.zip'])

    await user.click(screen.getByRole('checkbox', { name: /Include the chats/ }))
    await user.click(screen.getByRole('button', { name: 'Export' }))
    await waitFor(() => expect(state.exported.at(-1)).toEqual({ memory: true, chats: true }))
  })

  it('reviews a file, merges a bot where the trader points it, and shows what came in', async () => {
    const user = userEvent.setup()
    renderSection()
    const file = new File(['PK'], 'openalgo-agent-2026-12-11.zip', { type: 'application/zip' })

    await user.upload(screen.getByLabelText('Agent file to import'), file)

    const dialog = await screen.findByRole('dialog', { name: 'Import' })
    const night = await within(dialog).findByRole('region', { name: 'Bot Night watch' })
    expect(within(night).getByText('4 facts added')).toBeInTheDocument()
    expect(within(night).getByText('1 routine added')).toBeInTheDocument()
    expect(
      within(dialog).getByText('swing-scan is already taken here, so it comes in as swing-scan-2.')
    ).toBeInTheDocument()
    expect(within(dialog).getByText(/Screener: set it up again/)).toBeInTheDocument()
    expect(
      within(dialog).getByText(/trading_enabled is on in the file and stays off here/)
    ).toBeInTheDocument()
    const builtin = within(dialog).getByRole('region', { name: 'Bot OpenAlgo' })
    expect(within(builtin).getByRole('combobox')).toBeEnabled()
    expect(within(builtin).queryByRole('checkbox')).not.toBeInTheDocument()

    await user.click(within(night).getByRole('combobox'))
    await user.click(await screen.findByRole('option', { name: 'Options desk (merge)' }))
    await waitFor(() => expect(state.checked.at(-1)?.[1]).toEqual({ bots: { 'bot-1': 7 } }))
    const take = await within(dialog).findByRole('checkbox', {
      name: /Use the file's job in Options desk/,
    })
    expect(take).not.toBeChecked()
    expect(within(dialog).getByText("The file's job")).toBeInTheDocument()

    await user.click(take)
    await waitFor(() =>
      expect(state.checked.at(-1)?.[1]).toEqual({ bots: { 'bot-1': 7 }, take: { 'bot-1': true } })
    )
    await user.click(
      within(dialog).getByRole('checkbox', { name: /keep the agent as safe or safer/ })
    )
    await waitFor(() =>
      expect(state.checked.at(-1)?.[1]).toEqual({
        bots: { 'bot-1': 7 },
        take: { 'bot-1': true },
        settings: true,
      })
    )
    await user.click(within(dialog).getByRole('button', { name: 'Import' }))

    expect(
      await within(dialog).findByText('Imported from openalgo-agent-2026-12-11.zip.')
    ).toBeInTheDocument()
    expect(
      within(dialog)
        .getByText(/Options desk/)
        .closest('li')
    ).toHaveTextContent('Options desk: 4 facts, 1 routine')
    expect(
      within(dialog).getByText(/Connectors to set up again in Connectors: Screener/)
    ).toBeInTheDocument()
    expect(state.imported).toEqual([
      [
        { kind: 'file', file },
        { bots: { 'bot-1': 7 }, take: { 'bot-1': true }, settings: true },
      ],
    ])
  })

  it('copies the prompt for another assistant and reads its pasted reply', async () => {
    const user = userEvent.setup()
    renderSection()

    await user.click(await screen.findByRole('button', { name: 'Copy prompt' }))
    expect(state.copied).toEqual([PROMPT])
    expect(await screen.findByText(/Copied\. Paste it into the assistant/)).toBeInTheDocument()

    await user.click(screen.getByRole('textbox', { name: /Paste its reply/ }))
    await user.paste('Here it is: ```json {"format": "openalgo.assistant"} ```')
    await user.click(screen.getByRole('button', { name: 'Read the reply' }))

    const dialog = await screen.findByRole('dialog', { name: 'Import' })
    expect(
      await within(dialog).findByRole('region', { name: 'Bot Night watch' })
    ).toBeInTheDocument()
    const [upload] = state.checked[0] ?? []
    expect(upload?.kind).toBe('file')
    if (upload?.kind === 'file') {
      expect(upload.file.name).toBe('assistant-reply.txt')
      expect(await readText(upload.file)).toBe(
        'Here it is: ```json {"format": "openalgo.assistant"} ```'
      )
    }
  })

  it('sends a chosen folder of skills with each file at its path', async () => {
    const user = userEvent.setup()
    renderSection()
    const text = '---\nname: scan\n---\nScan.'
    const skill = new File([text], 'SKILL.md', { type: 'text/markdown' })
    Object.defineProperty(skill, 'webkitRelativePath', { value: 'my-skills/scan/SKILL.md' })
    Object.defineProperty(skill, 'text', { value: async () => text })

    await user.upload(screen.getByLabelText('Skills folder to import'), skill)

    await screen.findByRole('dialog', { name: 'Import' })
    await waitFor(() =>
      expect(state.checked[0]?.[0]).toEqual({
        kind: 'folder',
        name: 'my-skills',
        files: [{ path: 'my-skills/scan/SKILL.md', text: '---\nname: scan\n---\nScan.' }],
      })
    )
  })
})
