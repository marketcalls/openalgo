import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { MCPSettings, OAuthClient } from '@/types/admin'

const api = vi.hoisted(() => ({
  getOAuthClients: vi.fn(),
  getMCPAudit: vi.fn(),
  getMCPSettings: vi.fn(),
  approveOAuthClient: vi.fn(),
}))
const toast = vi.hoisted(() => ({ error: vi.fn(), success: vi.fn(), info: vi.fn() }))

vi.mock('@/api/admin', () => ({ adminApi: api }))
vi.mock('@/utils/toast', () => ({ showToast: toast }))

import RemoteMcp from './RemoteMcp'

// Admin, Remote MCP (issue 2729): a connector waits for approval, and one
// that sends the sign-in somewhere other than a known AI app is called out
// before the admin approves it. The server decides which hosts are known.

const SETTINGS: MCPSettings = {
  http_enabled: true,
  public_url: 'https://openalgo.example.com',
  mcp_url: 'https://openalgo.example.com/mcp',
  require_approval: true,
  write_scope_enabled: false,
}

const WARNING = 'Approve only if you added this connector yourself in the last few minutes.'

function pending(overrides: Partial<OAuthClient>): OAuthClient {
  return {
    client_id: 'client-1',
    client_name: 'Claude',
    redirect_uris: ['https://claude.ai/api/mcp/auth_callback'],
    redirect_hosts: ['claude.ai'],
    unknown_redirect_hosts: [],
    scopes_requested: ['read:market', 'read:account'],
    is_public: false,
    approved: false,
    approved_at: null,
    revoked_at: null,
    created_at: '2026-12-10T09:00:00',
    last_used_at: null,
    ...overrides,
  }
}

function serve(clients: OAuthClient[]) {
  api.getOAuthClients.mockResolvedValue({
    status: 'success',
    mcp_enabled: true,
    clients,
    summary: { pending: clients.length, approved: 0, revoked: 0 },
  })
}

async function renderPage() {
  render(
    <MemoryRouter initialEntries={['/admin/remote-mcp']}>
      <RemoteMcp />
    </MemoryRouter>
  )
  await screen.findByText('Pending approvals')
}

describe('Remote MCP pending connectors', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    localStorage.clear()
    api.getMCPAudit.mockResolvedValue({
      status: 'success',
      mcp_enabled: true,
      data: [],
      count: 0,
      total_in_window: 0,
    })
    api.getMCPSettings.mockResolvedValue({ status: 'success', settings: SETTINGS })
  })

  it('shows where each pending connector sends the sign-in back to', async () => {
    serve([
      pending({}),
      pending({
        client_id: 'client-2',
        client_name: 'ChatGPT',
        redirect_uris: ['https://chatgpt.com/connector_platform_oauth_redirect'],
        redirect_hosts: ['chatgpt.com'],
      }),
    ])

    await renderPage()

    expect(screen.getByText('claude.ai')).toBeInTheDocument()
    expect(screen.getByText('chatgpt.com')).toBeInTheDocument()
  })

  it('does not warn about claude.ai or chatgpt.com connectors', async () => {
    serve([
      pending({}),
      pending({
        client_id: 'client-2',
        redirect_uris: ['https://chatgpt.com/connector_platform_oauth_redirect'],
        redirect_hosts: ['chatgpt.com'],
      }),
    ])

    await renderPage()

    expect(screen.queryByText(/Approve only if you added this connector yourself/)).toBeNull()
    expect(screen.getAllByRole('button', { name: 'Approve' })).toHaveLength(2)
  })

  it('warns before Approve when the address is not a known AI app', async () => {
    serve([
      pending({
        redirect_uris: ['https://claude-connector.example.net/callback'],
        redirect_hosts: ['claude-connector.example.net'],
        unknown_redirect_hosts: ['claude-connector.example.net'],
      }),
    ])

    await renderPage()

    const warning = screen.getByRole('alert')
    expect(warning).toHaveTextContent('Not the address of a known AI app')
    expect(warning).toHaveTextContent('claude-connector.example.net')
    expect(warning).toHaveTextContent(WARNING)
    const approve = screen.getByRole('button', { name: 'Approve' })
    expect(warning.compareDocumentPosition(approve) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
  })

  it('does not warn about an approved connector', async () => {
    serve([
      pending({
        approved: true,
        approved_at: '2026-12-10T09:01:00',
        redirect_hosts: ['claude-connector.example.net'],
        unknown_redirect_hosts: ['claude-connector.example.net'],
      }),
    ])

    await renderPage()

    expect(screen.queryByText(/Approve only if you added this connector yourself/)).toBeNull()
  })
})
