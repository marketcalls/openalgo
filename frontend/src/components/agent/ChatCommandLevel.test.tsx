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

const CONTAINER_FULL_RISK =
  "In a container, Full access runs every command without a sandbox and without approval cards, as the user that owns OpenAlgo's folder, so a command can read OpenAlgo's own files, .env and the broker keys in it, and could place an order without the order approval card."
const LEVEL = '/agent/api/commands/conversations/4/level'

function renderLevel(confirmation: string | null) {
  client.get.mockResolvedValue({
    data: {
      status: 'success',
      data: {
        command_level: null,
        bot_on: true,
        bot_level: 'ask',
        full_access_confirmation: confirmation,
      },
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

  it('in a container, asks before Full access and sends the confirmation', async () => {
    renderLevel(CONTAINER_FULL_RISK)

    await chooseFullAccess()

    const asked = await screen.findByRole('alertdialog', { name: 'Use Full access?' })
    expect(asked).toHaveTextContent(CONTAINER_FULL_RISK)
    expect(client.put).not.toHaveBeenCalled()
    await userEvent.click(within(asked).getByRole('button', { name: 'Use Full access' }))
    expect(client.put).toHaveBeenCalledWith(LEVEL, { level: 'full', full_access_confirmed: true })
  })

  it('in a container, keeps the level when the question is cancelled', async () => {
    renderLevel(CONTAINER_FULL_RISK)

    await chooseFullAccess()
    const asked = await screen.findByRole('alertdialog', { name: 'Use Full access?' })
    await userEvent.click(within(asked).getByRole('button', { name: 'Cancel' }))

    expect(screen.queryByRole('alertdialog')).toBeNull()
    expect(client.put).not.toHaveBeenCalled()
  })

  it('outside a container, chooses Full access at once', async () => {
    renderLevel(null)

    await chooseFullAccess()

    expect(screen.queryByRole('alertdialog')).toBeNull()
    expect(client.put).toHaveBeenCalledWith(LEVEL, { level: 'full' })
  })
})
