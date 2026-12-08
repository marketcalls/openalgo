import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { ConfirmRequirement } from '@/api/agent'
import { createAgentMessage } from '@/lib/agent/useAgentStream'
import { customConnector, listingOf } from '@/test/mcpFixtures'
import { Message } from './Message'

const api = vi.hoisted(() => ({ getMcpConnectors: vi.fn() }))

vi.mock('@/api/agentMcp', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/api/agentMcp')>()),
  ...api,
}))

function requirement(overrides: Partial<ConfirmRequirement> = {}): ConfirmRequirement {
  return {
    id: 'req-1',
    tool_call_id: 'call-1',
    tool_name: 'request_mcp_action',
    args: {
      server: 'acme',
      tool: 'save_note',
      arguments: { title: 'Nifty view', body: 'Range bound until expiry', tags: ['nifty'] },
    },
    kind: 'confirmation',
    missing: [],
    ...overrides,
  }
}

function renderPending(requirements: ConfirmRequirement[], onConfirm = vi.fn()) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const message = createAgentMessage('assistant', '', {
    pending: { runId: 'run-1', sessionId: 'session-1', requirements },
  })
  render(
    <QueryClientProvider client={client}>
      <Message message={message} onConfirm={onConfirm} />
    </QueryClientProvider>
  )
  return onConfirm
}

beforeEach(() => {
  api.getMcpConnectors.mockReset()
  api.getMcpConnectors.mockResolvedValue(listingOf([customConnector({ enabled: true })]))
})

describe('the confirm card for a connector call', () => {
  it('names the connector and the tool, and shows the exact arguments', async () => {
    renderPending([requirement()])

    expect(await screen.findByText('Send a request to Acme research')).toBeInTheDocument()
    const card = screen.getByText('Send a request to Acme research').closest('li') as HTMLElement
    expect(within(card).getByText('save_note')).toBeInTheDocument()
    expect(within(card).getByText('(acme)')).toBeInTheDocument()
    const shown = within(card).getByText(/Nifty view/)
    expect(shown.textContent).toBe(
      JSON.stringify(
        { title: 'Nifty view', body: 'Range bound until expiry', tags: ['nifty'] },
        null,
        2
      )
    )
  })

  it('names the server by its key when the listing does not know it', async () => {
    api.getMcpConnectors.mockResolvedValue(listingOf([]))
    renderPending([requirement({ args: { server: 'gone', tool: 'x', arguments: {} } })])

    expect(await screen.findByText('Send a request to gone')).toBeInTheDocument()
  })

  it('approves or rejects through the existing decision', async () => {
    const user = userEvent.setup()
    const onConfirm = renderPending([requirement()])

    await user.click(screen.getByRole('button', { name: 'Approve' }))
    expect(onConfirm).toHaveBeenLastCalledWith({ 'req-1': true })
    await user.click(screen.getByRole('button', { name: 'Reject' }))
    expect(onConfirm).toHaveBeenLastCalledWith({ 'req-1': false })
  })

  it('cannot be approved when the arguments did not arrive', () => {
    renderPending([
      requirement({ args: { server: 'acme', tool: 'save_note' }, missing: ['arguments'] }),
    ])

    expect(screen.getByRole('button', { name: 'Approve' })).toBeDisabled()
    expect(screen.getByText(/Some details did not arrive \(arguments\)/)).toBeInTheDocument()
  })

  it('leaves every other confirm card as it was', () => {
    renderPending([
      requirement({ tool_name: 'place_order', args: { symbol: 'SBIN', quantity: 1 } }),
    ])

    expect(screen.getByText('place_order')).toBeInTheDocument()
    expect(screen.queryByText(/Send a request to/)).toBeNull()
    expect(api.getMcpConnectors).not.toHaveBeenCalled()
  })
})
