/**
 * A bot's memory sheet: the notes and how full they are, a save that names the
 * revision it was read at, the conflict when the bot wrote meanwhile, and Undo
 * on the latest change only.
 */

import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { AxiosError, type AxiosResponse } from 'axios'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { BotMemory, BotMemoryChange, MemoryOwner } from '@/api/agent'
import type { MemoryBot } from '@/lib/agent/memory'
import { render, screen, userEvent, waitFor } from '@/test/test-utils'
import { MemoryPanel } from './MemoryPanel'

const NOTES = '- 2026-12-07 · from chat "Plan" · Trades only NIFTY weeklies'

const state = vi.hoisted(() => ({
  memory: null as BotMemory | null,
  changes: [] as BotMemoryChange[],
  saved: [] as Array<[MemoryOwner, string, number, string[] | undefined]>,
  undone: [] as Array<[MemoryOwner, number, number]>,
  conflicts: 0,
}))

function memoryAt(revision: number, notes = NOTES, forgotten: string[] = []): BotMemory {
  return {
    notes,
    revision,
    lines: notes.split('\n').length,
    bytes: notes.length,
    archived: 0,
    forgotten,
    max_lines: 200,
    max_bytes: 24000,
  }
}

function conflict(): AxiosError {
  return new AxiosError('Request failed with status code 409', '409', undefined, undefined, {
    status: 409,
    data: { status: 'error', message: 'The memory changed since it was read' },
  } as AxiosResponse)
}

vi.mock('@/api/agent', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/api/agent')>()),
  getBotMemory: async () => state.memory,
  getBotMemoryChanges: async () => state.changes,
  getBotSkills: async () => [],
  getBotSkillChanges: async () => [],
  saveBotMemory: async (
    owner: MemoryOwner,
    notes: string,
    revision: number,
    forgotten?: string[]
  ) => {
    state.saved.push([owner, notes, revision, forgotten])
    if (state.conflicts > 0) {
      state.conflicts -= 1
      throw conflict()
    }
    return memoryAt(revision + 1, notes, forgotten)
  },
  undoBotMemoryChange: async (owner: MemoryOwner, changeId: number, revision: number) => {
    state.undone.push([owner, changeId, revision])
    return memoryAt(revision + 1, 'before')
  },
}))

beforeEach(() => {
  state.memory = memoryAt(2)
  state.changes = [
    {
      id: 11,
      at: new Date().toISOString(),
      actor: 'bot',
      conversation_id: 4,
      summary: 'Saved: Trades only NIFTY weeklies',
      revision: 2,
    },
    {
      id: 10,
      at: new Date().toISOString(),
      actor: 'person',
      conversation_id: null,
      summary: 'Edited by you',
      revision: 1,
    },
  ]
  state.saved.length = 0
  state.undone.length = 0
  state.conflicts = 0
})

function renderPanel(bot: MemoryBot = { id: 7, name: 'Options desk', color: 'amber' }) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={client}>
      <MemoryPanel open bot={bot} onOpenChange={vi.fn()} />
    </QueryClientProvider>
  )
}

const notesBox = () => screen.findByLabelText('Notes')

describe('MemoryPanel', () => {
  it('shows the notes, how full they are, and Undo on the latest change only', async () => {
    renderPanel()

    expect(await notesBox()).toHaveValue(NOTES)
    expect(screen.getByText(`1 of 200 lines, ${NOTES.length} of 24,000 bytes`)).toBeInTheDocument()
    expect(await screen.findByText('Saved: Trades only NIFTY weeklies')).toBeInTheDocument()
    expect(screen.getByText('Edited by you')).toBeInTheDocument()
    expect(screen.getAllByRole('button', { name: 'Undo' })).toHaveLength(1)
  })

  it('saves the edited notes with the revision they were read at', async () => {
    const user = userEvent.setup()
    renderPanel()

    const box = await notesBox()
    expect(screen.getByRole('button', { name: 'Save' })).toBeDisabled()
    await user.clear(box)
    await user.type(box, 'Swing trader')
    await user.click(screen.getByRole('button', { name: 'Save' }))

    await waitFor(() => expect(state.saved).toEqual([[7, 'Swing trader', 2, undefined]]))
  })

  it('says the bot changed its memory meanwhile, and can overwrite with the latest revision', async () => {
    const user = userEvent.setup()
    state.conflicts = 1
    renderPanel()

    const box = await notesBox()
    await user.type(box, ' and BANKNIFTY')
    await user.click(screen.getByRole('button', { name: 'Save' }))

    expect(
      await screen.findByText('Options desk changed its memory while you were editing.')
    ).toBeInTheDocument()
    state.memory = memoryAt(3)
    await user.click(screen.getByRole('button', { name: 'Overwrite with mine' }))

    await waitFor(() => expect(state.saved).toHaveLength(2))
    expect(state.saved[1]).toEqual([7, `${NOTES} and BANKNIFTY`, 3, undefined])
  })

  it('undoes the latest change at the current revision, for the built-in bot too', async () => {
    const user = userEvent.setup()
    renderPanel({ id: null, name: 'OpenAlgo', color: null })

    await user.click(await screen.findByRole('button', { name: 'Undo' }))

    await waitFor(() => expect(state.undone).toEqual([['builtin', 11, 2]]))
    expect(await notesBox()).toHaveValue('before')
  })

  it('lists what it forgot, and stops forgetting one with the notes as stored', async () => {
    const user = userEvent.setup()
    state.memory = memoryAt(4, NOTES, ['old broker', 'Ravi'])
    renderPanel()

    expect(await screen.findByText('old broker')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Stop forgetting old broker' }))

    await waitFor(() => expect(state.saved).toEqual([[7, NOTES, 4, ['Ravi']]]))
    await waitFor(() => expect(screen.queryByText('old broker')).not.toBeInTheDocument())
    expect(screen.getByText('Ravi')).toBeInTheDocument()
  })

  it('does not stop forgetting while the notes have an unsaved edit', async () => {
    const user = userEvent.setup()
    state.memory = memoryAt(4, NOTES, ['Ravi'])
    renderPanel()

    await user.type(await notesBox(), ' edited')

    expect(screen.getByRole('button', { name: 'Stop forgetting Ravi' })).toBeDisabled()
  })
})
