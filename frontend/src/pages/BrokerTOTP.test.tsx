import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Route, Routes } from 'react-router'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { syncBrokerSession } from '@/components/auth/AuthSync'
import BrokerTOTP from './BrokerTOTP'

vi.mock('@/components/auth/AuthSync', () => ({ syncBrokerSession: vi.fn() }))

function serve() {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string) => {
      const json = (body: unknown) => new Response(JSON.stringify(body), { status: 200 })
      if (url === '/auth/csrf-token') return json({ csrf_token: 'tok' })
      if (url === '/angel/callback') return json({ status: 'success' })
      return new Response('{}', { status: 404 })
    })
  )
}

async function signIn() {
  render(
    <MemoryRouter initialEntries={['/broker/angel/totp']}>
      <Routes>
        <Route path="/broker/:broker/totp" element={<BrokerTOTP />} />
        <Route path="/dashboard" element={<p>Dashboard</p>} />
      </Routes>
    </MemoryRouter>
  )
  const user = userEvent.setup()
  for (const input of screen.getAllByRole('textbox')) await user.type(input, '123456')
  const password = document.querySelector<HTMLInputElement>('input[type="password"]')
  if (password) await user.type(password, '1234')
  await user.click(screen.getByRole('button', { name: /authenticate/i }))
}

beforeEach(serve)

afterEach(() => {
  vi.unstubAllGlobals()
  vi.mocked(syncBrokerSession).mockReset()
})

describe('BrokerTOTP after the broker accepts the sign-in', () => {
  it('goes to the dashboard once the session is loaded', async () => {
    vi.mocked(syncBrokerSession).mockResolvedValue(true)
    await signIn()
    expect(await screen.findByText('Dashboard')).toBeInTheDocument()
  })

  it('stays and says to reload when the session could not be loaded', async () => {
    vi.mocked(syncBrokerSession).mockResolvedValue(false)
    await signIn()
    expect(await screen.findByText(/could not load the session/i)).toBeInTheDocument()
    await waitFor(() => expect(syncBrokerSession).toHaveBeenCalled())
    expect(screen.queryByText('Dashboard')).not.toBeInTheDocument()
  })
})
