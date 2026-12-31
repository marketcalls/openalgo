import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { CommandsPage } from './CommandsPage'

const client = vi.hoisted(() => ({ get: vi.fn(), post: vi.fn(), put: vi.fn(), delete: vi.fn() }))

vi.mock('@/api/client', () => ({
  webClient: client,
  fetchCSRFToken: vi.fn(async () => 'test-csrf-token'),
}))

const WARNING =
  "A command that is not boxed, at any level, can read OpenAlgo's keys and call OpenAlgo's own API on 127.0.0.1."
const FULL_RISK = `Full access runs every command without asking you. ${WARNING}`

const CONTAINER_FULL_RISK =
  "In a container, Full access runs every command without a sandbox and without approval cards, as the user that owns OpenAlgo's folder, so a command can read OpenAlgo's own files, .env and the broker keys in it, and could place an order without the order approval card."

function settings(on: boolean, inContainer = false, level = inContainer ? 'ask' : 'full') {
  return {
    on,
    level,
    folder: '/data/agent_workspaces/builtin',
    own_folder: true,
    default_folder: '/data/agent_workspaces/builtin',
    levels: [
      { level: 'ask', label: 'Ask for approval', hint: 'Asks you before each command.' },
      { level: 'auto', label: 'Approve for me', hint: 'The engine reviews.' },
      { level: 'full', label: 'Full access', hint: inContainer ? CONTAINER_FULL_RISK : FULL_RISK },
    ],
    warning: WARNING,
    notes: ['Commands are not boxed on this computer.'],
    sandbox: 'off',
    full_access_confirmation: inContainer ? CONTAINER_FULL_RISK : null,
  }
}

const SAVED = [
  { id: 7, engine: 'api', folder: '/data/w', command: 'git status', created_at: '2026-12-11' },
]
const RUNS = [
  {
    id: 1,
    conversation_id: 4,
    engine: 'codex',
    command: 'echo hi',
    folder: '/data/w',
    level: 'ask',
    approved_by: 'trader',
    outcome: 'ran',
    exit_code: 0,
    duration_ms: 120,
    started_at: '2026-12-11T09:00:00+00:00',
  },
]

function answer(url: string, shown: ReturnType<typeof settings>) {
  if (url.endsWith('/rules')) return { data: { status: 'success', data: SAVED } }
  if (url.endsWith('/runs')) return { data: { status: 'success', data: RUNS } }
  return { data: { status: 'success', data: shown } }
}

function renderPage(on: boolean, inContainer = false, level?: string) {
  const shown = settings(on, inContainer, level)
  client.get.mockImplementation(async (url: string) => answer(url, shown))
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={queryClient}>
      <CommandsPage bot="builtin" color={null} />
    </QueryClientProvider>
  )
}

describe("a bot's Commands page", () => {
  beforeEach(() => {
    client.get.mockReset()
    client.put.mockReset()
    client.delete.mockReset()
  })

  it('is off with the warning shown on the switch', async () => {
    renderPage(false)

    const toggle = await screen.findByRole('switch', { name: 'Run commands' })
    expect(toggle).not.toBeChecked()
    expect(screen.getByText(WARNING)).toBeInTheDocument()
    expect(screen.queryByRole('radiogroup', { name: 'Approval level' })).toBeNull()
    expect(client.get).toHaveBeenCalledWith('/agent/api/commands/bots/builtin')
  })

  it('turning it on sends exactly on: true', async () => {
    renderPage(false)
    client.put.mockResolvedValue({ data: { status: 'success', data: settings(true) } })

    await userEvent.click(await screen.findByRole('switch', { name: 'Run commands' }))

    expect(client.put).toHaveBeenCalledWith('/agent/api/commands/bots/builtin', { on: true })
    expect(await screen.findByRole('radiogroup', { name: 'Approval level' })).toBeInTheDocument()
  })

  it('names the risk on Full access, which starts picked', async () => {
    renderPage(true)

    const full = await screen.findByRole('radio', { name: 'Full access' })
    expect(full).toBeChecked()
    expect(full).toHaveAccessibleDescription(FULL_RISK)
  })

  it('in a container, says what Full access means there and asks before choosing it', async () => {
    renderPage(true, true)
    client.put.mockResolvedValue({ data: { status: 'success', data: settings(true, true) } })

    const full = await screen.findByRole('radio', { name: 'Full access' })
    expect(full).toHaveAccessibleDescription(CONTAINER_FULL_RISK)
    await userEvent.click(full)

    const asked = await screen.findByRole('alertdialog', { name: 'Use Full access?' })
    expect(asked).toHaveTextContent(CONTAINER_FULL_RISK)
    expect(client.put).not.toHaveBeenCalled()
    await userEvent.click(within(asked).getByRole('button', { name: 'Cancel' }))
    expect(client.put).not.toHaveBeenCalled()

    await userEvent.click(full)
    await userEvent.click(
      within(await screen.findByRole('alertdialog')).getByRole('button', {
        name: 'Use Full access',
      })
    )
    expect(client.put).toHaveBeenCalledWith('/agent/api/commands/bots/builtin', {
      level: 'full',
      full_access_confirmed: true,
    })
  })

  it('outside a container, Full access is chosen without a second question', async () => {
    renderPage(true, false, 'ask')
    client.put.mockResolvedValue({ data: { status: 'success', data: settings(true) } })

    await userEvent.click(await screen.findByRole('radio', { name: 'Full access' }))

    expect(screen.queryByRole('alertdialog')).toBeNull()
    expect(client.put).toHaveBeenCalledWith('/agent/api/commands/bots/builtin', { level: 'full' })
  })

  it('lists saved commands and forgets one', async () => {
    renderPage(true)
    client.delete.mockResolvedValue({ data: { status: 'success', data: { id: 7 } } })

    const saved = await screen.findByRole('list', { name: 'Always allowed commands' })
    expect(within(saved).getByText('git status')).toBeInTheDocument()
    await userEvent.click(within(saved).getByRole('button', { name: 'Forget' }))

    expect(client.delete).toHaveBeenCalledWith('/agent/api/commands/bots/builtin/rules/7')
  })

  it('shows the record with who approved, the exit code, the level and the chat', async () => {
    renderPage(true)

    const record = await screen.findByRole('list', { name: 'Command record' })
    await waitFor(() => expect(within(record).getByText('echo hi')).toBeInTheDocument())
    expect(record).toHaveTextContent('exit 0')
    expect(record).toHaveTextContent('approved by: You')
    expect(record).toHaveTextContent('Ask for approval')
    expect(record).toHaveTextContent('chat 4')
  })
})
