import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { BotChange } from '@/api/agent'
import { render, screen, userEvent } from '@/test/test-utils'
import { BotHistory } from './BotHistory'

const historyApi = vi.hoisted(() => ({ getBotChanges: vi.fn() }))

vi.mock('@/api/agent', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/api/agent')>()),
  ...historyApi,
}))

function change(values: Partial<BotChange>): BotChange {
  return {
    id: 1,
    at: '2026-12-06T09:00:00Z',
    actor: 'person',
    field: 'name',
    summary: 'Name: "Options desk" to "Swing desk"',
    before: '"Options desk"',
    after: '"Swing desk"',
    restorable: false,
    ...values,
  }
}

function renderHistory(instructions = 'Be brief.') {
  const onUse = vi.fn()
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={client}>
      <BotHistory botId={7} instructions={instructions} onUse={onUse} />
    </QueryClientProvider>
  )
  return onUse
}

describe('the bot history', () => {
  beforeEach(() => historyApi.getBotChanges.mockReset())

  it('lists each change, and offers only instructions changes an earlier version', async () => {
    historyApi.getBotChanges.mockResolvedValue([
      change({ id: 2 }),
      change({
        id: 1,
        field: 'instructions',
        summary: 'Instructions: 20 to 9 characters',
        before: 'Answer in two lines.',
        after: 'Be brief.',
        restorable: true,
      }),
    ])
    const user = userEvent.setup()
    const onUse = renderHistory()

    expect(await screen.findByText('Name: "Options desk" to "Swing desk"')).toBeInTheDocument()
    expect(screen.getAllByRole('button', { name: 'Earlier version' })).toHaveLength(1)
    await user.click(screen.getByRole('button', { name: 'Earlier version' }))

    expect(screen.getByText('Answer in two lines.')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Put back in the editor' }))
    expect(onUse).toHaveBeenCalledWith('Answer in two lines.')
  })

  it('says which changes the bot made itself', async () => {
    historyApi.getBotChanges.mockResolvedValue([
      change({ id: 2, actor: 'bot', summary: 'Name: "Swing desk" to "bossbot"' }),
      change({ id: 1 }),
    ])
    renderHistory()

    const [byBot, byYou] = await screen.findAllByRole('listitem')
    expect(byBot).toHaveTextContent(/, by the bot$/)
    expect(byYou).not.toHaveTextContent('by the bot')
  })

  it('shows a masked version but never offers it back', async () => {
    historyApi.getBotChanges.mockResolvedValue([
      change({
        field: 'instructions',
        summary: 'Instructions: 52 to 9 characters',
        before: 'Use the key «redacted 35 chars».',
        restorable: false,
      }),
    ])
    const user = userEvent.setup()
    renderHistory()

    await user.click(await screen.findByRole('button', { name: 'Earlier version' }))

    expect(screen.getByText(/only a masked copy was kept/)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /Put back/ })).not.toBeInTheDocument()
  })

  it('says when there is nothing yet, and when the history cannot be read', async () => {
    historyApi.getBotChanges.mockResolvedValueOnce([])
    renderHistory()
    expect(await screen.findByText(/No changes yet/)).toBeInTheDocument()

    historyApi.getBotChanges.mockRejectedValueOnce(new Error('Network down'))
    renderHistory()
    expect(await screen.findByRole('alert')).toHaveTextContent('Network down')
  })
})
