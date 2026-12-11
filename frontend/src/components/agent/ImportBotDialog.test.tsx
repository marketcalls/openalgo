import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { TransferChoices, TransferUpload } from '@/api/agentTransfer'
import { render, screen, userEvent, waitFor } from '@/test/test-utils'
import { botReview, noCounts, transferResult, transferReview } from '@/test/transferFixtures'
import { ImportBotDialog } from './ImportBotDialog'

const state = vi.hoisted(() => ({
  refusal: null as string | null,
  blocked: null as string | null,
  checked: [] as TransferChoices[],
  imported: [] as Array<[TransferUpload, TransferChoices]>,
}))

vi.mock('@/api/agentTransfer', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/api/agentTransfer')>()),
  checkImport: async (_upload: TransferUpload, choices: TransferChoices) => {
    if (state.refusal) throw new Error(state.refusal)
    state.checked.push(choices)
    const counts = noCounts()
    counts.facts = { added: 3, skipped: 1 }
    counts.skills = { added: 1, skipped: 0 }
    return transferReview({
      blocked: state.blocked,
      bots: [
        botReview({
          counts,
          switches: { may_trade: true, skills: ['swing-scan'] },
          renamed: [{ what: 'learned skill', from: 'trade-plan', to: 'trade-plan-2' }],
        }),
      ],
    })
  },
  runImport: async (upload: TransferUpload, choices: TransferChoices) => {
    state.imported.push([upload, choices])
    return transferResult()
  },
}))

beforeEach(() => {
  state.refusal = null
  state.blocked = null
  state.checked = []
  state.imported = []
})

const FILE = new File(['PK'], 'night-watch.zip', { type: 'application/zip' })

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
  it('shows what the file adds and what stays off, then imports it', async () => {
    const user = userEvent.setup()
    const onImported = renderDialog()

    expect(await screen.findByText('Night watch')).toBeInTheDocument()
    expect(screen.getByText('3 facts added, 1 already here')).toBeInTheDocument()
    expect(screen.getByText('1 learned skill added')).toBeInTheDocument()
    expect(
      screen.getByText(
        'The learned skill trade-plan is already taken here, so it comes in as trade-plan-2.'
      )
    ).toBeInTheDocument()
    expect(
      screen.getByText(/In the file it may trade and 1 uploaded skill is on\. Here that stays off/)
    ).toBeInTheDocument()
    expect(screen.getByText('Flag gaps over 1 percent.')).toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: 'Import' }))

    await waitFor(() => expect(onImported).toHaveBeenCalledWith(9))
    expect(state.imported).toEqual([[{ kind: 'file', file: FILE }, {}]])
  })

  it('keeps the review on screen and Import off while a choice cannot be imported', async () => {
    state.blocked = 'Two bots of the file go into the same bot. Choose another for one.'
    renderDialog()

    expect(await screen.findByRole('alert')).toHaveTextContent(state.blocked)
    expect(screen.getByText('3 facts added, 1 already here')).toBeInTheDocument()
    expect(screen.getByRole('combobox')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Import' })).toBeDisabled()
  })

  it('says why a file is refused, and imports nothing', async () => {
    state.refusal = 'This file was made by a newer OpenAlgo. Update, then import it again.'
    renderDialog()

    expect(await screen.findByRole('alert')).toHaveTextContent(state.refusal)
    expect(screen.getByRole('button', { name: 'Import' })).toBeDisabled()
    expect(state.imported).toEqual([])
  })
})
