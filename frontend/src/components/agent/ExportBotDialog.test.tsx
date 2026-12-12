import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { BotMemory } from '@/api/agent'
import { render, screen, userEvent, waitFor } from '@/test/test-utils'
import { ExportBotDialog } from './ExportBotDialog'

const state = vi.hoisted(() => ({
  lines: 2,
  exported: [] as Array<[number | 'builtin', boolean]>,
  saved: [] as Array<[string, string, number]>,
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
  exportBot: async (owner: number | 'builtin', withMemory: boolean) => {
    state.exported.push([owner, withMemory])
    return { fileName: 'options-desk.openalgo-bot.json', text: '{"format":"openalgo.bot"}' }
  },
}))

vi.mock('@/lib/agent/cardImage', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/agent/cardImage')>()),
  downloadBlob: (blob: Blob, name: string) => {
    state.saved.push([name, blob.type, blob.size])
  },
}))

beforeEach(() => {
  state.lines = 2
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
  it('saves the file without its notes unless they are ticked', async () => {
    const user = userEvent.setup()
    const onClose = renderDialog()

    expect(screen.getByRole('dialog', { name: 'Export Options desk' })).toHaveTextContent(
      'Its chats, journal, model, connectors and trading switches stay here.'
    )
    expect(await screen.findByText(/2 lines, secrets masked/)).toBeInTheDocument()
    expect(screen.getByRole('checkbox', { name: /Include its memory/ })).not.toBeChecked()
    await user.click(screen.getByRole('button', { name: 'Export' }))

    await waitFor(() => expect(state.exported).toEqual([[7, false]]))
    await waitFor(() =>
      expect(state.saved).toEqual([
        ['options-desk.openalgo-bot.json', 'application/json', '{"format":"openalgo.bot"}'.length],
      ])
    )
    expect(onClose).toHaveBeenCalled()
  })

  it('puts its notes in when ticked', async () => {
    const user = userEvent.setup()
    renderDialog()

    await user.click(await screen.findByRole('checkbox', { name: /Include its memory/ }))
    await user.click(screen.getByRole('button', { name: 'Export' }))

    await waitFor(() => expect(state.exported).toEqual([[7, true]]))
  })

  it('offers no notes for a bot that has none', async () => {
    state.lines = 0
    renderDialog()

    expect(await screen.findByText('It has no notes yet.')).toBeInTheDocument()
    expect(screen.getByRole('checkbox', { name: /Include its memory/ })).toBeDisabled()
  })
})
