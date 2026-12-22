import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { ApprovalsPage } from './ApprovalsPage'

const client = vi.hoisted(() => ({ get: vi.fn(), put: vi.fn() }))

vi.mock('@/api/client', () => ({
  webClient: client,
  fetchCSRFToken: vi.fn(async () => 'test-csrf-token'),
}))

const ORDERS_KEPT =
  'Orders keep their own approval at every level: May place orders, the order checks and the approval card.'
const ROUTE = '/agent/api/commands/bots/3'

function settings(approval: string, setBefore = false, command = approval) {
  return {
    on: true,
    level: command,
    approval_level: approval,
    approval_label: setBefore ? 'Ask for approval, commands at Full access' : 'Approve for me',
    set_before_levels: setBefore,
    orders_kept: ORDERS_KEPT,
    folder: '/w',
    own_folder: true,
    default_folder: '/w',
    levels: [
      {
        level: 'ask',
        label: 'Ask for approval',
        hint: 'Asks before each command.',
        approval_hint: 'Asks you before anything that changes something.',
      },
      {
        level: 'auto',
        label: 'Approve for me',
        hint: 'The engine reviews.',
        approval_hint: 'Reads run; the engine reviewer decides its commands.',
      },
      {
        level: 'full',
        label: 'Full access',
        hint: 'Runs every command.',
        approval_hint: 'Saves and commands run without a card.',
      },
    ],
    warning: '',
    notes: [],
    sandbox: 'off',
    full_access_confirmation: null,
  }
}

function renderPage(shown: ReturnType<typeof settings>) {
  client.get.mockResolvedValue({ data: { status: 'success', data: shown } })
  client.put.mockResolvedValue({ data: { status: 'success', data: settings('full') } })
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={queryClient}>
      <ApprovalsPage bot={3} />
    </QueryClientProvider>
  )
}

describe("a bot's approval level page", () => {
  beforeEach(() => {
    client.get.mockReset()
    client.put.mockReset()
  })

  it('shows what each level means for every tool, and that orders keep their approval', async () => {
    renderPage(settings('auto'))

    const picked = await screen.findByRole('radio', { name: 'Approve for me' })

    expect(picked).toBeChecked()
    expect(screen.getByText('Saves and commands run without a card.')).toBeInTheDocument()
    expect(screen.getByText(ORDERS_KEPT)).toBeInTheDocument()
  })

  it('says a bot set before approval levels keeps its old behaviour until a level is chosen', async () => {
    renderPage(settings('ask', true, 'full'))

    expect(
      await screen.findByText(
        'Set before approval levels: Ask for approval, commands at Full access. Choose a level to use it for every tool.'
      )
    ).toBeInTheDocument()
    for (const name of ['Ask for approval', 'Approve for me', 'Full access']) {
      expect(screen.getByRole('radio', { name })).not.toBeChecked()
    }
  })

  it('saves the level chosen for the bot', async () => {
    renderPage(settings('ask'))

    await userEvent.click(await screen.findByRole('radio', { name: 'Full access' }))

    await waitFor(() => expect(client.put).toHaveBeenCalledWith(ROUTE, { level: 'full' }))
  })
})
