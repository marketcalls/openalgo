import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { Bot, BotFilePreview } from '@/api/agent'
import { render, screen, userEvent, waitFor } from '@/test/test-utils'
import { ImportBotDialog } from './ImportBotDialog'

const PREVIEW: BotFilePreview = {
  name: 'Scout',
  description: 'Watches the open',
  instructions: 'Check the gap first.',
  color: 'teal',
  face_color: null,
  shape: 'star',
  toolkits: ['market', 'options'],
  skills: ['trade-plan'],
  memory_lines: 3,
}

const state = vi.hoisted(() => ({
  refusal: null as string | null,
  imported: [] as File[],
}))

vi.mock('@/api/agent', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/api/agent')>()),
  checkBotFile: async () => {
    if (state.refusal) throw new Error(state.refusal)
    return PREVIEW
  },
  importBot: async (file: File) => {
    state.imported.push(file)
    return { id: 9, name: 'Scout' } as Bot
  },
}))

beforeEach(() => {
  state.refusal = null
  state.imported = []
})

const FILE = new File(['{}'], 'scout.openalgo-bot.json', { type: 'application/json' })

function renderDialog(onImported = vi.fn()) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={client}>
      <ImportBotDialog file={FILE} onClose={vi.fn()} onImported={onImported} />
    </QueryClientProvider>
  )
  return onImported
}

describe('ImportBotDialog', () => {
  it('shows what the file holds, then adds the bot', async () => {
    const user = userEvent.setup()
    const onImported = renderDialog()

    expect(await screen.findByText('Scout')).toBeInTheDocument()
    expect(screen.getByText('market, options')).toBeInTheDocument()
    expect(screen.getByText('trade-plan')).toBeInTheDocument()
    expect(screen.getByText('3 lines')).toBeInTheDocument()
    expect(screen.getByText('Check the gap first.')).toBeInTheDocument()
    expect(screen.getByText(/It arrives with trading off/)).toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: 'Import' }))

    await waitFor(() => expect(onImported).toHaveBeenCalledWith({ id: 9, name: 'Scout' }))
    expect(state.imported).toEqual([FILE])
  })

  it('says why a file is refused, and imports nothing', async () => {
    state.refusal = 'This file was made by a newer OpenAlgo. Update, then import it again.'
    renderDialog()

    expect(await screen.findByRole('alert')).toHaveTextContent(state.refusal)
    expect(screen.getByRole('button', { name: 'Import' })).toBeDisabled()
  })
})
