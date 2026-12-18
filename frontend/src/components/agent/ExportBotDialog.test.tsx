import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { BotMemory } from '@/api/agent'
import type { ExportScope, TransferSummary } from '@/api/agentTransfer'
import { render, screen, userEvent, waitFor } from '@/test/test-utils'
import { ExportBotDialog } from './ExportBotDialog'

const state = vi.hoisted(() => ({
  lines: 2,
  chats: 3,
  exported: [] as ExportScope[],
  saved: [] as string[],
}))

vi.mock('@/api/agent', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/api/agent')>()),
  getBotMemory: async (): Promise<BotMemory> => ({
    notes: 'x',
    revision: 1,
    lines: state.lines,
    bytes: 1,
    archived: 0,
    forgotten: [],
    max_lines: 200,
    max_bytes: 24000,
  }),
}))

vi.mock('@/api/agentTransfer', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/api/agentTransfer')>()),
  getTransferSummary: async (): Promise<TransferSummary> => ({
    bots: 1,
    uploaded: 0,
    connectors: 0,
    chats: { count: state.chats, messages: 40, bytes: 52_000 },
    bot_chats: { count: state.chats, messages: 40, bytes: 52_000 },
  }),
  exportAgent: async (scope: ExportScope) => {
    state.exported.push(scope)
    return { fileName: 'openalgo-bot-options-desk-2026-12-11.zip', blob: new Blob(['PK']) }
  },
}))

vi.mock('@/lib/agent/cardImage', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/agent/cardImage')>()),
  downloadBlob: (_blob: Blob, name: string) => {
    state.saved.push(name)
  },
}))

beforeEach(() => {
  state.lines = 2
  state.chats = 3
  state.exported = []
  state.saved = []
})

function renderDialog(onClose = vi.fn()) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={client}>
      <ExportBotDialog bot={{ id: 7, name: 'Options desk', color: null }} onClose={onClose} />
    </QueryClientProvider>
  )
  return onClose
}

describe('ExportBotDialog', () => {
  it('saves the bot without its memory or chats unless they are ticked', async () => {
    const user = userEvent.setup()
    const onClose = renderDialog()

    expect(screen.getByRole('dialog', { name: 'Export Options desk' })).toHaveTextContent(
      "Keys, its model and its connectors' sign-ins stay here."
    )
    expect(await screen.findByText(/2 lines, and its journal/)).toBeInTheDocument()
    expect(await screen.findByText('3 chats, about 52 kB.')).toBeInTheDocument()
    expect(screen.getByRole('checkbox', { name: /Include its memory/ })).not.toBeChecked()
    expect(screen.getByRole('checkbox', { name: /Include its chats/ })).not.toBeChecked()
    await user.click(screen.getByRole('button', { name: 'Export' }))

    await waitFor(() => expect(state.exported).toEqual([{ bot: 7, memory: false, chats: false }]))
    await waitFor(() => expect(state.saved).toEqual(['openalgo-bot-options-desk-2026-12-11.zip']))
    expect(onClose).toHaveBeenCalled()
  })

  it('puts its memory and chats in when ticked', async () => {
    const user = userEvent.setup()
    renderDialog()

    await user.click(await screen.findByRole('checkbox', { name: /Include its memory/ }))
    await screen.findByText('3 chats, about 52 kB.')
    await user.click(screen.getByRole('checkbox', { name: /Include its chats/ }))
    await user.click(screen.getByRole('button', { name: 'Export' }))

    await waitFor(() => expect(state.exported).toEqual([{ bot: 7, memory: true, chats: true }]))
  })

  it('offers no chats for a bot that has none', async () => {
    state.chats = 0
    renderDialog()

    expect(await screen.findByText('It has no chats yet.')).toBeInTheDocument()
    expect(screen.getByRole('checkbox', { name: /Include its chats/ })).toBeDisabled()
  })
})
