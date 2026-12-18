import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Route, Routes } from 'react-router'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { syncBrokerSession } from '@/components/auth/AuthSync'
import Login from './Login'

vi.mock('@/components/auth/AuthSync', () => ({ syncBrokerSession: vi.fn() }))

// A login can resume a broker session the server still holds. The app then
// moves to the dashboard without a page reload, and AuthSync only reads the
// session on a full load: without a sync here the API key, capabilities and
// app mode stay unset and every order ticket is disabled until a reload.

let loginReply: Record<string, unknown>

function serve() {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string) => {
      const json = (body: unknown, status = 200) =>
        new Response(JSON.stringify(body), {
          status,
          headers: { 'content-type': 'application/json' },
        })
      if (url === '/auth/check-setup') return json({ needs_setup: false })
      if (url === '/auth/session-status') return json({ status: 'error' }, 401)
      if (url === '/auth/csrf-token') return json({ csrf_token: 'tok' })
      if (url === '/auth/login') return json(loginReply)
      return json({}, 404)
    })
  )
}

async function signIn() {
  render(
    <MemoryRouter initialEntries={['/login']}>
      <Routes>
        <Route path="/login" element={<Login />} />
        <Route path="/dashboard" element={<p>Dashboard</p>} />
        <Route path="/broker" element={<p>Broker login</p>} />
      </Routes>
    </MemoryRouter>
  )
  const user = userEvent.setup()
  await user.type(await screen.findByLabelText('Username'), 'trader')
  await user.type(screen.getByLabelText('Password'), 'secret')
  await user.click(screen.getByRole('button', { name: /sign in/i }))
}

beforeEach(serve)

afterEach(() => {
  vi.unstubAllGlobals()
  vi.mocked(syncBrokerSession).mockReset()
})

describe('Login', () => {
  it('loads the broker session before going on when the login resumes one', async () => {
    vi.mocked(syncBrokerSession).mockResolvedValue(true)
    loginReply = { status: 'success', broker: 'angel', redirect: '/dashboard' }
    await signIn()
    expect(await screen.findByText('Dashboard')).toBeInTheDocument()
    expect(syncBrokerSession).toHaveBeenCalledTimes(1)
  })

  it('leaves the session alone when no broker is signed in yet', async () => {
    loginReply = { status: 'success', redirect: '/broker' }
    await signIn()
    expect(await screen.findByText('Broker login')).toBeInTheDocument()
    await waitFor(() => expect(syncBrokerSession).not.toHaveBeenCalled())
  })
})
