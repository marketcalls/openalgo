import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { Catalogue, PendingRequest } from '@/api/devices'
import { DEVICE_RETURN_KEY, rememberDeviceCode } from '@/lib/deviceReturn'
import { useAuthStore } from '@/stores/authStore'
import { checkA11y } from '@/test/a11y-utils'
import { fireEvent, render, screen, userEvent, waitFor } from '@/test/test-utils'
import DeviceApprove from './DeviceApprove'
import Login from './Login'

// The approval page a device's link opens (docs/prd/device-auth.md,
// "Approval page"). Without an authenticator code, five rules protect an
// approval: a fresh password, Trading never ticked for the trader, the typed
// code on a different network, a warning in the error colour, and the
// Connected devices list.

const CODE = 'BDKF-QRTW'

interface Call {
  url: string
  method: string
  body: Record<string, unknown> | undefined
}

let calls: Call[] = []

function catalogue(over: Partial<Catalogue> = {}): Catalogue {
  return {
    scopes: [
      {
        name: 'read:market',
        label: 'Market data',
        description: 'Quotes, depth and history.',
        grantable: true,
        default_ticked: true,
      },
      {
        name: 'read:account',
        label: 'Account',
        description: 'Orders, positions and funds.',
        grantable: true,
        default_ticked: true,
      },
      {
        name: 'write:orders',
        label: 'Trading',
        description: 'Place, modify and cancel orders.',
        grantable: true,
        default_ticked: false,
      },
      {
        name: 'read:charts',
        label: 'Charts',
        description: 'Chart layouts.',
        grantable: true,
        default_ticked: true,
      },
      {
        name: 'write:charts',
        label: 'Change charts',
        description: 'Saving chart layouts.',
        grantable: false,
        default_ticked: false,
      },
    ],
    device_auth_enabled: true,
    write_enabled: true,
    has_api_key: true,
    password_fresh: true,
    password_needs_totp: false,
    approvals_locked: false,
    ...over,
  }
}

function pending(over: Partial<PendingRequest> = {}): PendingRequest {
  return {
    client_id: 'openalgo-mobile',
    client_name: 'OpenAlgo Mobile',
    device_name: 'Pixel 8',
    scopes: [
      { name: 'read:market', label: 'Market data', description: 'Quotes.', ticked: true },
      { name: 'read:account', label: 'Account', description: 'Orders.', ticked: true },
      // A server that pre-ticked Trading must still not get it ticked.
      { name: 'write:orders', label: 'Trading', description: 'Orders.', ticked: true },
    ],
    request_ip: '192.168.1.23',
    request_network: 'local network',
    request_host: '192.168.1.20:5000',
    host_recognised: true,
    age_seconds: 20,
    expires_in: 580,
    same_network: true,
    show_code: true,
    viewer_ip: '192.168.1.40',
    viewer_network: 'local network',
    user_code: CODE,
    ...over,
  }
}

const FAR: Partial<PendingRequest> = {
  request_ip: '49.36.12.7',
  request_network: 'internet',
  same_network: false,
  show_code: false,
  user_code: undefined,
}

type Answer = { status?: number; body: Record<string, unknown> }
type Handler = (body: Record<string, unknown> | undefined) => Answer

interface Server {
  catalogue?: Catalogue | Answer
  lookup?: PendingRequest | Answer
  approve?: Handler
  deny?: Handler
  confirm?: Handler
  sessionStatus?: Record<string, unknown>
  discovery?: Answer
}

function isAnswer(value: unknown): value is Answer {
  return !!value && typeof value === 'object' && 'body' in value
}

function serve(server: Server = {}) {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string, init?: RequestInit) => {
      const method = init?.method ?? 'GET'
      const body = init?.body ? JSON.parse(String(init.body)) : undefined
      calls.push({ url, method, body })
      const json = ({ status = 200, body: payload }: Answer) =>
        new Response(JSON.stringify(payload), { status })
      if (url === '/auth/csrf-token') return json({ body: { csrf_token: 'tok' } })
      if (url === '/auth/session-status') {
        return json({
          body: server.sessionStatus ?? {
            status: 'success',
            authenticated: false,
            logged_in: false,
            session_needs_https: false,
          },
        })
      }
      if (url === '/.well-known/openalgo-device') {
        return json(server.discovery ?? { status: 404, body: {} })
      }
      if (url === '/devices/api/catalogue') {
        const c = server.catalogue ?? catalogue()
        return json(isAnswer(c) ? c : { body: { status: 'success', ...c } })
      }
      if (url === '/devices/api/request/lookup') {
        const p = server.lookup ?? pending()
        return json(isAnswer(p) ? p : { body: { status: 'success', request: p } })
      }
      if (url === '/devices/api/request/approve') {
        return json(
          server.approve?.(body) ?? {
            body: {
              status: 'success',
              message: 'Done. Go back to your device; it signs in within a few seconds.',
            },
          }
        )
      }
      if (url === '/devices/api/request/deny') {
        return json(
          server.deny?.(body) ?? {
            body: {
              status: 'success',
              message: 'Denied. That device cannot sign in with this code.',
            },
          }
        )
      }
      if (url === '/devices/api/confirm-password') {
        return json(server.confirm?.(body) ?? { body: { status: 'success', password_fresh: true } })
      }
      return json({ status: 404, body: {} })
    })
  )
}

function signIn() {
  useAuthStore.setState({
    user: { username: 'trader', broker: null, isLoggedIn: false, loginTime: null },
    isAuthenticated: false,
  })
}

function open(path = `/device?user_code=${CODE}`) {
  window.history.pushState({}, '', path)
  return render(<DeviceApprove />)
}

const approveButton = () => screen.findByRole('button', { name: 'Approve' })

function refusal(reason: string, message: string, status = 400): Answer {
  return { status, body: { status: 'error', reason, message } }
}

beforeEach(() => {
  calls = []
  sessionStorage.clear()
  useAuthStore.setState({ user: null, isAuthenticated: false, apiKey: null })
})

afterEach(() => {
  vi.unstubAllGlobals()
  sessionStorage.clear()
  window.history.pushState({}, '', '/')
})

describe('signed out', () => {
  it('remembers a valid code and goes to the login page', async () => {
    serve()
    open('/device?user_code=bdkf qrtw')
    await waitFor(() => expect(window.location.pathname).toBe('/login'))
    expect(JSON.parse(sessionStorage.getItem(DEVICE_RETURN_KEY) ?? '{}').code).toBe('BDKFQRTW')
    expect(calls.some((c) => c.url.startsWith('/devices/api/'))).toBe(false)
  })

  it('stores nothing for an invalid code', async () => {
    serve()
    open('/device?user_code=//evil.example')
    await waitFor(() => expect(window.location.pathname).toBe('/login'))
    expect(sessionStorage.length).toBe(0)
  })

  it('on an https install opened over http, says to use the domain instead of looping', async () => {
    serve({
      sessionStatus: {
        status: 'success',
        authenticated: false,
        logged_in: false,
        session_needs_https: true,
      },
    })
    open()
    expect(await screen.findByText(/keeps your sign-in only over https/i)).toBeInTheDocument()
    expect(window.location.pathname).toBe('/device')
    expect(sessionStorage.length).toBe(0)
  })

  it('a session that ended since the page loaded is sent to the login page too', async () => {
    signIn()
    serve({
      catalogue: {
        status: 401,
        body: { status: 'error', error: 'session_expired', message: 'Your session has expired.' },
      },
    })
    open()
    await waitFor(() => expect(window.location.pathname).toBe('/login'))
    expect(sessionStorage.getItem(DEVICE_RETURN_KEY)).not.toBeNull()
  })
})

describe('the login page returns to the approval page', () => {
  function serveLogin(answer: Record<string, unknown>) {
    vi.stubGlobal(
      'fetch',
      vi.fn(async (url: string) => {
        const json = (body: unknown) =>
          new Response(JSON.stringify(body), {
            status: 200,
            headers: { 'content-type': 'application/json' },
          })
        if (url === '/auth/check-setup') return json({ needs_setup: false })
        if (url === '/auth/session-status') return json({ status: 'success', authenticated: false })
        if (url === '/auth/csrf-token') return json({ csrf_token: 'tok' })
        if (url === '/auth/login') return json(answer)
        if (url === '/auth/login/totp') return json({ status: 'success' })
        return json({})
      })
    )
  }

  async function signInWithPassword() {
    fireEvent.change(await screen.findByLabelText('Username'), { target: { value: 'trader' } })
    fireEvent.change(screen.getByLabelText('Password'), { target: { value: 'secret' } })
    fireEvent.click(screen.getByRole('button', { name: /sign in/i }))
  }

  it('after the password', async () => {
    serveLogin({ status: 'success' })
    rememberDeviceCode(CODE)
    window.history.pushState({}, '', '/login')
    render(<Login />)
    await signInWithPassword()
    await waitFor(() => expect(window.location.pathname).toBe('/device'))
    expect(window.location.search).toBe(`?user_code=${CODE}`)
  })

  it('after the login authenticator step', async () => {
    serveLogin({ status: 'totp_required' })
    rememberDeviceCode(CODE)
    window.history.pushState({}, '', '/login')
    render(<Login />)
    await signInWithPassword()
    fireEvent.change(await screen.findByLabelText('Authentication code'), {
      target: { value: '123456' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Verify code' }))
    await waitFor(() => expect(window.location.pathname).toBe('/device'))
    expect(window.location.search).toBe(`?user_code=${CODE}`)
  })

  it('and nowhere else: a planted target is ignored', async () => {
    serveLogin({ status: 'success' })
    sessionStorage.setItem(DEVICE_RETURN_KEY, '//evil.example')
    window.history.pushState({}, '', '/login')
    render(<Login />)
    await signInWithPassword()
    await waitFor(() => expect(window.location.pathname).toBe('/broker'))
  })

  it('without a remembered code the login goes where it always did', async () => {
    serveLogin({ status: 'success', redirect: '/dashboard' })
    window.history.pushState({}, '', '/login')
    render(<Login />)
    await signInWithPassword()
    await waitFor(() => expect(window.location.pathname).toBe('/dashboard'))
  })
})

describe('signed in', () => {
  beforeEach(() => signIn())

  it('looks the request up with a POST, never with the code in a query string', async () => {
    serve()
    open()
    await approveButton()
    const lookups = calls.filter((c) => c.url.includes('/request/lookup'))
    expect(lookups).toHaveLength(1)
    expect(lookups[0].method).toBe('POST')
    expect(lookups[0].body).toEqual({ user_code: CODE })
    expect(calls.every((c) => !c.url.includes('BDKF'))).toBe(true)
  })

  it('says what the request says it is and what the device calls itself', async () => {
    serve()
    open()
    expect(
      await screen.findByText(
        "This request says it is OpenAlgo Mobile, and the device calls itself 'Pixel 8'."
      )
    ).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: 'Sign in a device?' })).toBeInTheDocument()
    expect(
      screen.getByText(
        'Requested 20 seconds ago from 192.168.1.23, your local network, the same network as this browser.'
      )
    ).toBeInTheDocument()
    expect(screen.getByText('The device used 192.168.1.20:5000.')).toBeInTheDocument()
    expect(
      screen.getByText(
        'Only approve a sign-in you started yourself, just now. Never approve a code someone sent you.'
      )
    ).toBeInTheDocument()
  })

  it('names an address the server does not recognise as such', async () => {
    serve({ lookup: pending({ request_host: null, host_recognised: false }) })
    open()
    expect(
      await screen.findByText('The device used an address this server does not recognise.')
    ).toBeInTheDocument()
  })

  it('same network: shows the code for comparison and approves with one tap', async () => {
    serve()
    open()
    expect(await screen.findByText(CODE)).toBeInTheDocument()
    expect(screen.getByText('Check that your device shows this code.')).toBeInTheDocument()
    expect(screen.queryByLabelText('Type the code your device shows')).not.toBeInTheDocument()
    const approve = await approveButton()
    expect(approve).toBeEnabled()
    fireEvent.click(approve)
    expect(
      await screen.findByText('Done. Go back to your device; it signs in within a few seconds.')
    ).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Connected devices' })).toHaveAttribute(
      'href',
      '/devices'
    )
    const sent = calls.find((c) => c.url.includes('/request/approve'))
    expect(sent?.method).toBe('POST')
    expect(sent?.body).toEqual({ user_code: CODE, scopes: ['read:market', 'read:account'] })
  })

  it('different network: hides the code, warns in the error colour and needs the typed code', async () => {
    serve({ lookup: pending(FAR) })
    const { container } = open()
    const warning = await screen.findByText(
      'This request came from a different network than this browser (49.36.12.7, the internet). If you did not start it yourself on a device in front of you, press Deny.'
    )
    expect(warning.closest('[role="alert"]')?.className).toMatch(/destructive/)
    const html = container.innerHTML
    expect(html).not.toContain(CODE)
    expect(html).not.toContain('BDKFQRTW')
    expect(document.body.innerHTML).not.toContain(CODE)

    const approve = await approveButton()
    expect(approve).toBeDisabled()
    const field = screen.getByLabelText('Type the code your device shows')
    fireEvent.change(field, { target: { value: 'bdkf' } })
    expect(approve).toBeDisabled()
    fireEvent.change(field, { target: { value: 'bdkf qrtw' } })
    expect(approve).toBeEnabled()
    fireEvent.click(approve)
    await screen.findByText('Done. Go back to your device; it signs in within a few seconds.')
    const sent = calls.find((c) => c.url.includes('/request/approve'))
    expect(sent?.body?.typed_code).toBe('BDKF-QRTW')
  })

  it('a wrong typed code says so, and the third denies the request', async () => {
    let attempts = 0
    serve({
      lookup: pending(FAR),
      approve: () => {
        attempts += 1
        return attempts < 3
          ? refusal(
              'code_mismatch',
              'That code does not match the one on your device. Check the device and type it again.'
            )
          : refusal(
              'denied',
              'That code did not match three times, so this sign-in was denied. Start the sign-in again on your device.',
              410
            )
      },
    })
    open()
    const field = await screen.findByLabelText('Type the code your device shows')
    for (const guess of ['BCDF-GHJK', 'BCDF-GHJL']) {
      fireEvent.change(field, { target: { value: guess } })
      fireEvent.click(await approveButton())
      expect(
        await screen.findByText(
          'That code does not match the one on your device. Check the device and type it again.'
        )
      ).toBeInTheDocument()
      expect(field).toHaveValue('')
    }
    fireEvent.change(field, { target: { value: 'BCDF-GHJM' } })
    fireEvent.click(await approveButton())
    expect(
      await screen.findByText(
        'That code did not match three times, so this sign-in was denied. Start the sign-in again on your device.'
      )
    ).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Approve' })).not.toBeInTheDocument()
  })

  it('offers the asked-for scopes from the catalogue, with Trading unticked', async () => {
    serve()
    open()
    const market = await screen.findByRole('checkbox', { name: 'Market data' })
    const account = screen.getByRole('checkbox', { name: 'Account' })
    const trading = screen.getByRole('checkbox', { name: 'Trading' })
    expect(market).toBeChecked()
    expect(account).toBeChecked()
    expect(trading).not.toBeChecked()
    expect(screen.getByText('Place, modify and cancel orders.')).toBeInTheDocument()
    expect(screen.queryByRole('checkbox', { name: 'Charts' })).not.toBeInTheDocument()
    // No authenticator code for Trading, ticked or not.
    fireEvent.click(trading)
    expect(trading).toBeChecked()
    expect(screen.queryByLabelText(/authenticator/i)).not.toBeInTheDocument()
    fireEvent.click(await approveButton())
    await screen.findByText('Done. Go back to your device; it signs in within a few seconds.')
    const sent = calls.find((c) => c.url.includes('/request/approve'))
    expect(sent?.body?.scopes).toEqual(['read:market', 'read:account', 'write:orders'])
  })

  it('offers Charts ticked when the device asks for it, and sends it', async () => {
    const asked = pending()
    asked.scopes = [
      ...asked.scopes,
      { name: 'read:charts', label: 'Charts', description: 'Chart layouts.', ticked: true },
    ]
    serve({ lookup: asked })
    open()
    const charts = await screen.findByRole('checkbox', { name: 'Charts' })
    expect(charts).toBeChecked()
    expect(screen.getByText('Chart layouts.')).toBeInTheDocument()
    expect(screen.getByRole('checkbox', { name: 'Trading' })).not.toBeChecked()
    fireEvent.click(await approveButton())
    await screen.findByText('Done. Go back to your device; it signs in within a few seconds.')
    const sent = calls.find((c) => c.url.includes('/request/approve'))
    expect(sent?.body?.scopes).toEqual(['read:market', 'read:account', 'read:charts'])
  })

  it('lets the trader untick Charts before approving', async () => {
    const asked = pending()
    asked.scopes = [
      ...asked.scopes,
      { name: 'read:charts', label: 'Charts', description: 'Chart layouts.', ticked: true },
    ]
    serve({ lookup: asked })
    open()
    fireEvent.click(await screen.findByRole('checkbox', { name: 'Charts' }))
    fireEvent.click(await approveButton())
    await screen.findByText('Done. Go back to your device; it signs in within a few seconds.')
    const sent = calls.find((c) => c.url.includes('/request/approve'))
    expect(sent?.body?.scopes).toEqual(['read:market', 'read:account'])
  })

  it('leaves out a scope the catalogue says is not grantable now', async () => {
    const c = catalogue()
    c.scopes = c.scopes.map((s) => (s.name === 'write:orders' ? { ...s, grantable: false } : s))
    serve({ catalogue: c })
    open()
    await screen.findByRole('checkbox', { name: 'Market data' })
    expect(screen.queryByRole('checkbox', { name: 'Trading' })).not.toBeInTheDocument()
  })

  it('keeps at least one box ticked', async () => {
    serve()
    open()
    fireEvent.click(await screen.findByRole('checkbox', { name: 'Market data' }))
    fireEvent.click(screen.getByRole('checkbox', { name: 'Account' }))
    expect(await approveButton()).toBeDisabled()
    expect(screen.getByText('Tick at least one permission.')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('checkbox', { name: 'Account' }))
    expect(await approveButton()).toBeEnabled()
  })

  it('a stale password check must be confirmed before Approve works', async () => {
    serve({ catalogue: catalogue({ password_fresh: false }) })
    open()
    expect(await screen.findByText('Confirm your password to approve')).toBeInTheDocument()
    expect(await approveButton()).toBeDisabled()
    expect(screen.queryByLabelText('Authenticator code')).not.toBeInTheDocument()
    fireEvent.change(screen.getByLabelText('Password'), { target: { value: 'correct-horse' } })
    fireEvent.click(screen.getByRole('button', { name: 'Confirm password' }))
    await waitFor(async () => expect(await approveButton()).toBeEnabled())
    expect(screen.queryByText('Confirm your password to approve')).not.toBeInTheDocument()
    expect(calls.find((c) => c.url.includes('/confirm-password'))?.body).toEqual({
      password: 'correct-horse',
    })
  })

  it('asks for the authenticator code in the confirmation when the login asks for it', async () => {
    serve({ catalogue: catalogue({ password_fresh: false, password_needs_totp: true }) })
    open()
    fireEvent.change(await screen.findByLabelText('Password'), {
      target: { value: 'correct-horse' },
    })
    fireEvent.change(screen.getByLabelText('Authenticator code'), { target: { value: '123456' } })
    fireEvent.click(screen.getByRole('button', { name: 'Confirm password' }))
    await waitFor(async () => expect(await approveButton()).toBeEnabled())
    expect(calls.find((c) => c.url.includes('/confirm-password'))?.body).toEqual({
      password: 'correct-horse',
      totp_code: '123456',
    })
  })

  it('a wrong password shows the sentence and keeps Approve disabled', async () => {
    serve({
      catalogue: catalogue({ password_fresh: false }),
      confirm: () => refusal('wrong', 'That password is not right. Try again.'),
    })
    open()
    fireEvent.change(await screen.findByLabelText('Password'), { target: { value: 'nope' } })
    fireEvent.click(screen.getByRole('button', { name: 'Confirm password' }))
    expect(await screen.findByText('That password is not right. Try again.')).toBeInTheDocument()
    expect(await approveButton()).toBeDisabled()
  })

  it('the locked state shows its sentence', async () => {
    serve({ catalogue: catalogue({ password_fresh: false, approvals_locked: true }) })
    open()
    expect(
      await screen.findByText(
        'Device approvals are locked for 15 minutes after five wrong passwords. Try again later.'
      )
    ).toBeInTheDocument()
    expect(await approveButton()).toBeDisabled()
    expect(screen.queryByLabelText('Password')).not.toBeInTheDocument()
  })

  it('the fifth wrong password locks the page', async () => {
    serve({
      catalogue: catalogue({ password_fresh: false }),
      confirm: () =>
        refusal(
          'locked',
          'Device approvals are locked for 15 minutes after five wrong passwords. Try again later.',
          403
        ),
    })
    open()
    fireEvent.change(await screen.findByLabelText('Password'), { target: { value: 'nope' } })
    fireEvent.click(screen.getByRole('button', { name: 'Confirm password' }))
    await screen.findAllByText(
      'Device approvals are locked for 15 minutes after five wrong passwords. Try again later.'
    )
    expect(screen.queryByLabelText('Password')).not.toBeInTheDocument()
    expect(await approveButton()).toBeDisabled()
  })

  it('no API key disables Approve and links to the API Key page', async () => {
    serve({ catalogue: catalogue({ has_api_key: false }) })
    open()
    expect(
      await screen.findByText(/Your devices use it on the server and never see it/)
    ).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'API Key page' })).toHaveAttribute('href', '/apikey')
    expect(await approveButton()).toBeDisabled()
  })

  it('Deny denies', async () => {
    serve()
    open()
    fireEvent.click(await screen.findByRole('button', { name: 'Deny' }))
    expect(
      await screen.findByText('Denied. That device cannot sign in with this code.')
    ).toBeInTheDocument()
    expect(calls.find((c) => c.url.includes('/request/deny'))?.body).toEqual({ user_code: CODE })
  })

  it('an expired or used code says to start again', async () => {
    serve({
      lookup: refusal(
        'gone',
        'This code has expired or was already used. Start the sign-in again on your device.',
        404
      ),
    })
    open()
    expect(
      await screen.findByText(
        'This code has expired or was already used. Start the sign-in again on your device.'
      )
    ).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Approve' })).not.toBeInTheDocument()
  })

  it('without a code in the link, asks for the code and uses it as the typed code', async () => {
    serve({ lookup: pending(FAR) })
    open('/device')
    const field = await screen.findByLabelText('Code shown on your device')
    fireEvent.change(field, { target: { value: 'bdkf-qrtw' } })
    fireEvent.click(screen.getByRole('button', { name: 'Continue' }))
    const approve = await approveButton()
    expect(screen.queryByLabelText('Type the code your device shows')).not.toBeInTheDocument()
    expect(approve).toBeEnabled()
    fireEvent.click(approve)
    await screen.findByText('Done. Go back to your device; it signs in within a few seconds.')
    expect(calls.find((c) => c.url.includes('/request/approve'))?.body).toEqual({
      user_code: CODE,
      scopes: ['read:market', 'read:account'],
      typed_code: CODE,
    })
  })

  it('takes the code typed as eight letters, with no dash', async () => {
    const user = userEvent.setup()
    serve({ lookup: pending(FAR) })
    open('/device')
    const field = await screen.findByLabelText('Code shown on your device')

    await user.type(field, 'bdkfqrtw')
    await user.click(screen.getByRole('button', { name: 'Continue' }))

    await approveButton()
    expect(calls.find((c) => c.url.includes('/request/lookup'))?.body).toEqual({ user_code: CODE })
  })

  it('a code pasted over a wrong one in the typed-code boxes replaces it', async () => {
    const user = userEvent.setup()
    serve({ lookup: pending(FAR) })
    open()
    const approve = await approveButton()
    const field = screen.getByLabelText('Type the code your device shows')
    await user.type(field, 'bcdfghjm')

    await user.click(field)
    await user.paste('BDKF-QRTW')
    await user.click(approve)

    await screen.findByText('Done. Go back to your device; it signs in within a few seconds.')
    expect(calls.find((c) => c.url.includes('/request/approve'))?.body?.typed_code).toBe(CODE)
  })

  it('says so when device sign-in is turned off on the server, without asking the session API', async () => {
    // While it is off there is nothing to approve.
    serve({
      catalogue: { status: 404, body: {} },
      discovery: {
        body: { device_sign_in: false, device_auth_version: 1, reason: 'turned_off' },
      },
    })
    open()
    const notice = await screen.findByText(/Device sign-in is turned off on this server/)
    expect(notice.textContent).toBe(
      'Device sign-in is turned off on this server. An admin can turn it on in Admin → Device sign-in.'
    )
    expect(screen.getByRole('link', { name: 'Admin → Device sign-in' })).toHaveAttribute(
      'href',
      '/admin/device-sign-in'
    )
    expect(calls.some((c) => c.url.startsWith('/devices/api/'))).toBe(false)
  })

  it('says why when device sign-in is not ready, without naming .env', async () => {
    serve({
      catalogue: { status: 404, body: {} },
      discovery: {
        body: { device_sign_in: false, device_auth_version: 1, reason: 'server_not_ready' },
      },
    })
    open()
    const notice = await screen.findByText(/Device sign-in is not ready on this server/)
    expect(notice.textContent).not.toContain('.env')
    expect(screen.getByRole('link', { name: 'Admin → Device sign-in' })).toBeInTheDocument()
  })

  it('says it is not available when neither discovery nor the session API answers', async () => {
    serve({ catalogue: { status: 404, body: {} } })
    open()
    expect(
      await screen.findByText('Device sign-in is not available on this server.')
    ).toBeInTheDocument()
  })

  it('passes the accessibility checks', async () => {
    serve({ lookup: pending(FAR), catalogue: catalogue({ password_fresh: false }) })
    const { container } = open()
    await approveButton()
    await checkA11y(container)
  })
})
