import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { FakeMcpServer, SIGN_IN_PAGE, wireMcpApi } from '@/test/mcpFakeServer'
import { customConnector } from '@/test/mcpFixtures'
import { ConnectorSignInCard } from './ConnectorSignInCard'

const api = vi.hoisted(() => ({
  getMcpConnectors: vi.fn(),
  createMcpConnector: vi.fn(),
  updateMcpConnector: vi.fn(),
  patchMcpConnector: vi.fn(),
  deleteMcpConnector: vi.fn(),
  testMcpConnector: vi.fn(),
  startMcpSignIn: vi.fn(),
  getMcpSignInStatus: vi.fn(),
  cancelMcpSignIn: vi.fn(),
}))

vi.mock('@/api/agentMcp', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/api/agentMcp')>()),
  ...api,
}))

let server: FakeMcpServer

function renderCard(spec: Record<string, unknown>) {
  render(
    <QueryClientProvider
      client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
    >
      <MemoryRouter>
        <ConnectorSignInCard spec={spec} title="" />
      </MemoryRouter>
    </QueryClientProvider>
  )
}

const ACME = {
  key: 'acme',
  title: 'Acme research',
  state: 'needs_sign_in',
  page: '/agent/config/connectors/custom/acme',
}

beforeEach(() => {
  server = new FakeMcpServer([
    customConnector({
      auth_method: 'oauth',
      headers: [],
      oauth: { state: 'needs_sign_in', ended_at: null },
    }),
  ])
  wireMcpApi(api, server)
  vi.spyOn(window, 'open').mockReturnValue(null)
})

afterEach(() => {
  vi.restoreAllMocks()
})

describe('ConnectorSignInCard', () => {
  it('signs in in a new tab, then says to ask again', async () => {
    const user = userEvent.setup()
    renderCard(ACME)

    await user.click(screen.getByRole('button', { name: 'Sign in' }))
    expect(api.startMcpSignIn).toHaveBeenCalledWith('acme')
    expect(window.open).toHaveBeenCalledWith(SIGN_IN_PAGE, '_blank', 'noopener,noreferrer')
    expect(await screen.findByRole('link', { name: 'open the sign-in page' })).toHaveAttribute(
      'rel',
      'noopener noreferrer'
    )

    server.approveSignIn('acme', 'flow-1')
    expect(
      await screen.findByText('Signed in to Acme research. Ask again.', undefined, {
        timeout: 5000,
      })
    ).toBeInTheDocument()
  })

  it('offers Reconnect for a sign-in that expired', () => {
    renderCard({ ...ACME, state: 'expired' })

    expect(screen.getByText(/OpenAlgo lost access to Acme research/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Reconnect' })).toBeInTheDocument()
  })

  it('starts no sign-in for a key its page does not name, and only links the page', async () => {
    const user = userEvent.setup()
    renderCard({ ...ACME, key: 'other' })

    expect(screen.queryByRole('button', { name: 'Sign in' })).toBeNull()
    await user.click(screen.getByRole('link', { name: 'Sign in to Acme research' }))
    expect(api.startMcpSignIn).not.toHaveBeenCalled()
  })

  it('starts no sign-in from a module page', () => {
    renderCard({ ...ACME, key: 'nse', page: '/agent/config/connectors/module/nse' })

    expect(screen.queryByRole('button', { name: 'Sign in' })).toBeNull()
    expect(screen.getByRole('link', { name: 'Sign in to Acme research' })).toHaveAttribute(
      'href',
      '/agent/config/connectors/module/nse'
    )
  })

  it('shows why a sign-in did not finish', async () => {
    const user = userEvent.setup()
    renderCard(ACME)

    await user.click(screen.getByRole('button', { name: 'Sign in' }))
    await screen.findByRole('button', { name: 'Cancel' })
    server.denySignIn('flow-1', 'Sign-in was not approved. Press Sign in to try again.')
    await waitFor(
      () =>
        expect(
          screen.getByText('Sign-in was not approved. Press Sign in to try again.')
        ).toBeInTheDocument(),
      { timeout: 5000 }
    )
  })
})
