import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import type { ReactElement } from 'react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { EngineRequest } from '@/api/agent'
import { type AgentEngineRequest, readEngineRequest } from '@/lib/agent/engineRequests'
import { toolStepLabel } from '@/lib/agent/toolStepLabel'
import { LIVE_OUTPUT_CHARS, liveOutput } from '@/lib/agent/useAgentStream'
import { EngineRequestCard } from './EngineRequestCard'

const client = vi.hoisted(() => ({ get: vi.fn(), post: vi.fn(), put: vi.fn(), delete: vi.fn() }))

vi.mock('@/api/client', () => ({
  webClient: client,
  fetchCSRFToken: vi.fn(async () => 'test-csrf-token'),
}))

const ROUTE = '/agent/api/chat/run-1/requests/req-1'
const COMMAND = 'git status --short'

function commandRequest(args: Record<string, unknown> = {}): AgentEngineRequest {
  const request: EngineRequest = {
    run_id: 'run-1',
    request_id: 'req-1',
    kind: 'command',
    tool: 'run_command',
    server: null,
    args: {
      command: COMMAND,
      folder: '/srv/work',
      bot: 'Ops desk',
      engine: 'claude_code',
      level: 'ask',
      may_save: true,
      save_refusal: null,
      ...args,
    },
    summary: 'Run this command on this computer, in /srv/work.',
    missing: [],
    expires_at: Date.now() / 1000 + 300,
    paper: false,
  }
  return { request, outcome: { status: 'pending' }, at: 0, vizBefore: 0 }
}

function renderCard(ui: ReactElement) {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(<QueryClientProvider client={queryClient}>{ui}</QueryClientProvider>)
}

describe('a command card', () => {
  beforeEach(() => {
    client.post.mockReset()
  })

  it('shows the command, its folder, the bot and the model', () => {
    renderCard(<EngineRequestCard item={commandRequest()} live />)

    expect(screen.getByText(COMMAND)).toBeInTheDocument()
    expect(screen.getByText('/srv/work')).toBeInTheDocument()
    expect(screen.getByText('Ops desk')).toBeInTheDocument()
    expect(screen.getByText('Claude Code')).toBeInTheDocument()
  })

  it('approves once without saving', async () => {
    client.post.mockResolvedValue({ data: { status: 'success', decision: 'allow' } })
    renderCard(<EngineRequestCard item={commandRequest()} live />)

    await userEvent.click(screen.getByRole('button', { name: 'Approve once' }))

    expect(client.post).toHaveBeenCalledWith(ROUTE, { decision: 'allow' })
  })

  it('always allow saves the exact command and is answered once', async () => {
    client.post.mockResolvedValue({ data: { status: 'success', decision: 'allow' } })
    renderCard(<EngineRequestCard item={commandRequest()} live />)

    await userEvent.click(screen.getByRole('button', { name: 'Always allow this command' }))

    expect(client.post).toHaveBeenCalledWith(ROUTE, { decision: 'allow', remember: true })
    await waitFor(() =>
      expect(screen.getByText(/Saved. This exact command runs without asking/)).toBeInTheDocument()
    )
    expect(screen.getByRole('button', { name: 'Approve once' })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Deny' })).toBeDisabled()
  })

  it('a command holding a key cannot be saved and says why', () => {
    renderCard(
      <EngineRequestCard
        item={commandRequest({ may_save: false, save_refusal: 'It holds a key.' })}
        live
      />
    )

    expect(screen.queryByRole('button', { name: 'Always allow this command' })).toBeNull()
    expect(screen.getByText('It holds a key.')).toBeInTheDocument()
  })

  it('deny answers deny', async () => {
    client.post.mockResolvedValue({ data: { status: 'success', decision: 'deny' } })
    renderCard(<EngineRequestCard item={commandRequest()} live />)

    await userEvent.click(screen.getByRole('button', { name: 'Deny' }))

    expect(client.post).toHaveBeenCalledWith(ROUTE, { decision: 'deny' })
  })

  it('counts and numbers the lines, so no tail passes unseen', () => {
    const command = `echo one\n\n\n${'x'.repeat(10)}`
    renderCard(<EngineRequestCard item={commandRequest({ command })} live />)

    expect(screen.getByText('4 lines, 21 characters')).toBeInTheDocument()
    const lines = document.querySelectorAll('[data-command-line]')
    expect(lines).toHaveLength(4)
    expect(lines[3]?.textContent).toBe(`4${'x'.repeat(10)}`)
  })

  it('writes characters that hide or reorder text as marked codes', () => {
    const command = 'echo \u001b[2Ksafe \u202Ercs.exe\rrm -rf x'
    renderCard(<EngineRequestCard item={commandRequest({ command })} live />)

    const marked = [...document.querySelectorAll('mark')].map((mark) => mark.textContent)
    expect(marked).toEqual(['\\x1b', '\\u202e', '\\r'])
    expect(screen.getByText(/invisible or change how text is shown/)).toBeInTheDocument()
  })

  it('says what Always allow trusts', () => {
    const note = 'Always allow saves the exact command, not what it does.'
    renderCard(<EngineRequestCard item={commandRequest({ save_note: note })} live />)

    expect(screen.getByText(note)).toBeInTheDocument()
  })

  it('a stored command card reads back as a command', () => {
    const read = readEngineRequest({ ...commandRequest().request })

    expect(read.kind).toBe('command')
  })
})

describe('a command step', () => {
  it('is labelled in words', () => {
    expect(toolStepLabel({ name: 'run_command', args: { command: COMMAND } })).toBe('Run a command')
  })

  it('keeps the latest output while it runs', () => {
    const long = 'x'.repeat(LIVE_OUTPUT_CHARS)

    const kept = liveOutput(liveOutput(undefined, long), 'tail')

    expect(kept).toHaveLength(LIVE_OUTPUT_CHARS)
    expect(kept.endsWith('tail')).toBe(true)
  })
})
