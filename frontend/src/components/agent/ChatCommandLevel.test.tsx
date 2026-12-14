import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { ChatCommandLevel } from './ChatCommandLevel'

const client = vi.hoisted(() => ({ get: vi.fn(), put: vi.fn() }))

vi.mock('@/api/client', () => ({
  webClient: client,
  fetchCSRFToken: vi.fn(async () => 'test-csrf-token'),
}))

const DOCKER_FULL_RISK =
  "Inside Docker, Full access runs every command without a sandbox and without approval cards, as the user that owns OpenAlgo's folder in the container, so a command can read OpenAlgo's own files, .env and the broker keys in it included."
const LEVEL = '/agent/api/commands/conversations/4/level'

function renderLevel(confirmFull: string | null) {
  client.get.mockResolvedValue({
    data: {
      status: 'success',
      data: { command_level: null, bot_on: true, bot_level: 'ask', confirm_full: confirmFull },
    },
  })
  client.put.mockResolvedValue({ data: { status: 'success', data: {} } })
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={queryClient}>
      <ChatCommandLevel conversationId={4} />
    </QueryClientProvider>
  )
}

async function chooseFullAccess() {
  await userEvent.click(await screen.findByRole('button', { name: /^Commands in this chat/ }))
  await userEvent.click(await screen.findByRole('menuitemradio', { name: 'Full access' }))
}

describe("a chat's command level", () => {
  beforeEach(() => {
    client.get.mockReset()
    client.put.mockReset()
  })

  it('inside Docker, asks before Full access, saying what a command can then read', async () => {
    renderLevel(DOCKER_FULL_RISK)

    await chooseFullAccess()

    const asked = await screen.findByRole('alertdialog', { name: 'Use Full access?' })
    expect(asked).toHaveTextContent(DOCKER_FULL_RISK)
    expect(client.put).not.toHaveBeenCalled()
    await userEvent.click(within(asked).getByRole('button', { name: 'Use Full access' }))
    expect(client.put).toHaveBeenCalledWith(LEVEL, { level: 'full' })
  })

  it('inside Docker, keeps the level when the question is cancelled', async () => {
    renderLevel(DOCKER_FULL_RISK)

    await chooseFullAccess()
    const asked = await screen.findByRole('alertdialog', { name: 'Use Full access?' })
    await userEvent.click(within(asked).getByRole('button', { name: 'Cancel' }))

    expect(screen.queryByRole('alertdialog')).toBeNull()
    expect(client.put).not.toHaveBeenCalled()
  })

  it('outside Docker, chooses Full access at once', async () => {
    renderLevel(null)

    await chooseFullAccess()

    expect(screen.queryByRole('alertdialog')).toBeNull()
    expect(client.put).toHaveBeenCalledWith(LEVEL, { level: 'full' })
  })
})
