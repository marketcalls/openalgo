import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { ToolCall } from '@/api/agent'
import { customConnector } from '@/test/mcpFixtures'
import { UsedInSession } from './UsedInSession'

const api = vi.hoisted(() => ({ getMcpConnectors: vi.fn() }))

vi.mock('@/api/agentMcp', async (actual) => ({
  ...(await actual<typeof import('@/api/agentMcp')>()),
  getMcpConnectors: api.getMcpConnectors,
}))

const drew: ToolCall = {
  id: 'a',
  name: 'call_mcp_tool',
  args: { server: 'excalidraw', tool: 'read_me', arguments: {} },
  ok: true,
}

function shown(turns: ToolCall[][]) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={client}>
      <UsedInSession turns={turns} />
    </QueryClientProvider>
  )
}

describe('Used in this session', () => {
  beforeEach(() => {
    api.getMcpConnectors.mockReset()
    api.getMcpConnectors.mockResolvedValue({
      servers: [customConnector({ key: 'excalidraw', title: 'Excalidraw' })],
    })
  })

  it('shows nothing while the chat has used nothing', () => {
    const { container } = shown([[], [{ id: 'q', name: 'get_quotes', ok: true }]])
    expect(container).toBeEmptyDOMElement()
    expect(api.getMcpConnectors).not.toHaveBeenCalled()
  })

  it('does not count a call that failed', () => {
    const { container } = shown([[{ ...drew, ok: false }]])
    expect(container).toBeEmptyDOMElement()
  })

  it("lists the connectors the chat's steps used, by their titles", async () => {
    shown([[drew], [{ ...drew, id: 'b' }]])
    await userEvent.click(screen.getByRole('button', { name: 'Used in this session' }))
    const dialog = await screen.findByRole('dialog')
    expect(dialog).toHaveTextContent('Used in this session')
    expect(await screen.findByText('Excalidraw')).toBeInTheDocument()
    expect(dialog).toHaveTextContent('Connectors')
    expect(dialog).not.toHaveTextContent('Skills')
  })
})
