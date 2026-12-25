import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import appSource from '@/App.tsx?raw'
import type { Catalogue, DeviceList, DeviceRow, EndedDeviceRow } from '@/api/devices'
import { Layout } from '@/components/layout/Layout'
import { profileMenuItems } from '@/config/navigation'
import { isPreBrokerPath, PRE_BROKER_PATHS } from '@/lib/brokerProfiles'
import { useAuthStore } from '@/stores/authStore'
import { checkA11y } from '@/test/a11y-utils'
import { fireEvent, screen, waitFor, within } from '@/test/test-utils'
import ConnectedDevices from './ConnectedDevices'

vi.mock('@/components/socket/SocketProvider', () => ({
  SocketProvider: ({ children }: { children: React.ReactNode }) => children,
}))
vi.mock('@/components/agent/AgentEvents', () => ({ AgentEvents: () => null }))
vi.mock('@/components/layout/Navbar', () => ({ Navbar: () => null }))
vi.mock('@/components/layout/Footer', () => ({ Footer: () => null }))
vi.mock('@/components/layout/MobileBottomNav', () => ({ MobileBottomNav: () => null }))

// Connected devices (docs/prd/device-auth.md, "Connected devices page"): every
// signed-in device with when, where and from where it was approved and last
// used, signed out at once; no pending requests anywhere.

const MINUTE = 60_000
const DAY = 24 * 60 * MINUTE

const IST_DATE = new Intl.DateTimeFormat('en-IN', {
  timeZone: 'Asia/Kolkata',
  day: 'numeric',
  month: 'short',
  year: 'numeric',
})
const day = (iso: string) => IST_DATE.format(new Date(iso))
const iso = (ms: number) => `${new Date(ms).toISOString().slice(0, 19)}Z`

function catalogue(over: Partial<Catalogue> = {}): Catalogue {
  return {
    scopes: [
      {
        name: 'read:market',
        label: 'Market data',
        description: '',
        grantable: true,
        default_ticked: true,
      },
      {
        name: 'read:account',
        label: 'Account',
        description: '',
        grantable: true,
        default_ticked: true,
      },
      {
        name: 'write:orders',
        label: 'Trading',
        description: '',
        grantable: true,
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

function device(over: Partial<DeviceRow> = {}): DeviceRow {
  const now = Date.now()
  return {
    device_id: 'gid-phone',
    device_name: 'Pixel 8',
    client_id: 'openalgo-mobile',
    client_name: 'OpenAlgo Mobile',
    scopes: ['read:market', 'read:account', 'write:orders'],
    // Deliberately not the catalogue's labels: the page must use the catalogue.
    scope_labels: ['market', 'account', 'trading'],
    new: true,
    approved_at: iso(now - 2 * 60 * MINUTE),
    approved_ip: '192.168.1.40',
    approved_network: 'local network',
    requested_ip: '192.168.1.23',
    requested_network: 'local network',
    last_used_at: iso(now - 5 * MINUTE),
    last_used_ip: '49.36.12.7',
    last_used_network: 'internet',
    last_used_via: 'ws',
    lapses_at: iso(now + 30 * DAY),
    trading_ends_at: iso(now + 88 * DAY),
    ...over,
  }
}

function tv(over: Partial<DeviceRow> = {}): DeviceRow {
  return device({
    device_id: 'gid-tv',
    device_name: 'Living Room',
    client_id: 'openalgo-tv',
    client_name: 'OpenAlgo TV',
    scopes: ['read:market'],
    scope_labels: ['market'],
    new: false,
    last_used_at: null,
    last_used_ip: null,
    last_used_network: null,
    last_used_via: null,
    trading_ends_at: null,
    ...over,
  })
}

function ended(reason: string, over: Partial<DeviceRow> = {}): EndedDeviceRow {
  return {
    ...device({ device_id: `gid-${reason}`, device_name: `Old ${reason}`, new: false, ...over }),
    ended_at: iso(Date.now() - 3 * DAY),
    reason,
  }
}

interface Call {
  url: string
  method: string
  body: Record<string, unknown> | undefined
}

let calls: Call[] = []
let list: DeviceList
let cat: Catalogue | null
/** The discovery document, or null for a server that answers it with a 404. */
let discovery: Record<string, unknown> | null

const DISCOVERY_ON = { device_sign_in: true, device_auth_version: 1 }
const DISCOVERY_OFF = { device_sign_in: false, device_auth_version: 1, reason: 'turned_off' }

function serve() {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string, init?: RequestInit) => {
      const method = init?.method ?? 'GET'
      const body = init?.body ? JSON.parse(String(init.body)) : undefined
      calls.push({ url, method, body })
      const json = (payload: unknown, status = 200) =>
        new Response(JSON.stringify(payload), { status })
      if (url === '/auth/csrf-token') return json({ csrf_token: 'tok' })
      if (url === '/devices/api/catalogue') {
        return cat ? json({ status: 'success', ...cat }) : json({}, 404)
      }
      if (url === '/.well-known/openalgo-device') {
        return discovery ? json(discovery) : json({}, 404)
      }
      if (url === '/devices/api/list') return json({ status: 'success', ...list })
      const one = url.match(/^\/devices\/api\/([^/]+)\/sign-out$/)
      if (one && method === 'POST') {
        const id = decodeURIComponent(one[1])
        const row = list.active.find((d) => d.device_id === id)
        if (!row) {
          return json(
            {
              status: 'error',
              reason: 'unknown_device',
              message: 'This device is not signed in any more.',
            },
            404
          )
        }
        list = {
          active: list.active.filter((d) => d.device_id !== id),
          recent: [{ ...row, ended_at: iso(Date.now()), reason: 'signed_out' }, ...list.recent],
        }
        return json({ status: 'success', message: 'Signed out.' })
      }
      if (url === '/devices/api/sign-out-all' && method === 'POST') {
        const count = list.active.length
        list = {
          active: [],
          recent: [
            ...list.active.map((d) => ({ ...d, ended_at: iso(Date.now()), reason: 'signed_out' })),
            ...list.recent,
          ],
        }
        return json({
          status: 'success',
          signed_out: count,
          signing_key_replaced: body?.replace_signing_key === true,
        })
      }
      return json({}, 404)
    })
  )
}

function renderPage() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={['/devices']}>
        <ConnectedDevices />
      </MemoryRouter>
    </QueryClientProvider>
  )
}

const rowOf = async (name: string) =>
  (await screen.findByRole('heading', { name: new RegExp(name) })).closest(
    '[data-device-row]'
  ) as HTMLElement

beforeEach(() => {
  calls = []
  cat = catalogue()
  discovery = DISCOVERY_ON
  list = { active: [device(), tv()], recent: [] }
})

afterEach(() => {
  vi.unstubAllGlobals()
  useAuthStore.setState({ user: null, isAuthenticated: false })
})

describe('Connected devices', () => {
  it('shows each device with what it may do and where it was approved and used', async () => {
    serve()
    renderPage()
    const phone = await rowOf('Pixel 8')
    const text = phone.textContent ?? ''
    expect(within(phone).getByRole('heading').textContent).toContain('“Pixel 8”')
    expect(text).toContain('OpenAlgo Mobile')
    expect(within(phone).getByText('New')).toBeInTheDocument()
    // Permission labels come from the catalogue, not from a list of the page's own.
    expect(within(phone).getByText('Market data, Account, Trading')).toBeInTheDocument()
    expect(text).toContain(
      `Approved on ${day(device().approved_at)} from 192.168.1.40 (your local network). Requested from 192.168.1.23 (your local network).`
    )
    expect(text).toContain(
      'Last used 5 minutes ago from 49.36.12.7 (the internet), by the live feed.'
    )
    expect(text).toContain(`Signs out on ${day(device().lapses_at as string)} if unused.`)
    expect(text).toContain(
      `Trading ends on ${day(device().trading_ends_at as string)}; approve it again after that.`
    )

    const box = await rowOf('Living Room')
    expect(box.textContent).toContain('OpenAlgo TV')
    expect(box.textContent).toContain('Not used yet.')
    expect(box.textContent).not.toContain('Trading ends')
    expect(within(box).queryByText('New')).not.toBeInTheDocument()
    expect(within(box).getByText('Market data')).toBeInTheDocument()
  })

  it('Sign out asks to confirm, signs the device out and removes the row', async () => {
    serve()
    renderPage()
    const phone = await rowOf('Pixel 8')
    fireEvent.click(within(phone).getByRole('button', { name: 'Sign out' }))
    const dialog = await screen.findByRole('alertdialog')
    expect(dialog.textContent).toContain('“Pixel 8”')
    expect(calls.some((c) => c.method === 'POST')).toBe(false)
    fireEvent.click(within(dialog).getByRole('button', { name: 'Sign out' }))
    await waitFor(() =>
      expect(
        screen.queryByRole('heading', { name: /Pixel 8/ })?.closest('[data-device-row="active"]')
      ).toBeFalsy()
    )
    expect(calls.find((c) => c.method === 'POST' && c.url.endsWith('/sign-out'))?.url).toBe(
      '/devices/api/gid-phone/sign-out'
    )
    expect(await rowOf('Living Room')).toBeInTheDocument()
  })

  it('cancelling the confirmation signs nothing out', async () => {
    serve()
    renderPage()
    fireEvent.click(within(await rowOf('Pixel 8')).getByRole('button', { name: 'Sign out' }))
    fireEvent.click(
      within(await screen.findByRole('alertdialog')).getByRole('button', { name: 'Cancel' })
    )
    await waitFor(() => expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument())
    expect(calls.some((c) => c.method === 'POST')).toBe(false)
  })

  it('Sign out all devices confirms and signs every device out', async () => {
    serve()
    renderPage()
    await rowOf('Pixel 8')
    fireEvent.click(screen.getByRole('button', { name: 'Sign out all devices' }))
    const dialog = await screen.findByRole('alertdialog')
    const replace = within(dialog).getByRole('checkbox', { name: /Also replace the signing key/ })
    expect(replace).not.toBeChecked()
    expect(dialog.textContent).toContain(
      "Every access token stops at once, including Remote MCP clients', which sign in again by themselves."
    )
    fireEvent.click(within(dialog).getByRole('button', { name: 'Sign out all' }))
    await waitFor(() => expect(screen.getByText(/No devices are signed in/)).toBeInTheDocument())
    expect(calls.find((c) => c.url === '/devices/api/sign-out-all')?.body).toEqual({
      replace_signing_key: false,
    })
  })

  it('the emergency option also replaces the signing key', async () => {
    serve()
    renderPage()
    await rowOf('Pixel 8')
    fireEvent.click(screen.getByRole('button', { name: 'Sign out all devices' }))
    const dialog = await screen.findByRole('alertdialog')
    fireEvent.click(within(dialog).getByRole('checkbox', { name: /Also replace the signing key/ }))
    fireEvent.click(within(dialog).getByRole('button', { name: 'Sign out all' }))
    await waitFor(() =>
      expect(calls.find((c) => c.url === '/devices/api/sign-out-all')?.body).toEqual({
        replace_signing_key: true,
      })
    )
  })

  it('lists devices signed out recently, greyed, with the reason in words', async () => {
    list = {
      active: [],
      recent: [
        ended('signed_out'),
        ended('password_changed'),
        ended('reuse_detected'),
        ended('lapsed'),
        ended('trading_period_ended'),
        ended('device_signed_out'),
      ],
    }
    serve()
    renderPage()
    const section = (
      await screen.findByRole('heading', { name: 'Signed out in the last 30 days' })
    ).closest('section') as HTMLElement
    const words = within(section)
      .getAllByTestId('ended-reason')
      .map((n) => n.textContent)
    expect(words).toEqual([
      'Signed out by you',
      'Password changed',
      'Used from two places',
      'Lapsed: not used for 30 days',
      'Trading period ended',
      'Signed out on the device',
    ])
    expect(section.querySelector('[data-device-row="recent"]')?.className).toMatch(/opacity/)
    expect(within(section).queryByRole('button', { name: 'Sign out' })).not.toBeInTheDocument()
  })

  it('says so when device sign-in is turned off, with the way to turn it on', async () => {
    cat = catalogue({ device_auth_enabled: false })
    discovery = DISCOVERY_OFF
    serve()
    renderPage()
    const notice = await screen.findByText(/Device sign-in is turned off on this server/)
    expect(notice.textContent).toBe(
      'Device sign-in is turned off on this server. An admin can turn it on in Admin → Device sign-in.'
    )
    expect(notice.closest('[role="alert"]')?.textContent).not.toContain('.env')
    expect(screen.getByRole('link', { name: 'Admin → Device sign-in' })).toHaveAttribute(
      'href',
      '/admin/device-sign-in'
    )
  })

  it('still lists the devices while it is off, and signs them out', async () => {
    // Turning it off signs nobody out: they work again when it is turned back on.
    cat = catalogue({ device_auth_enabled: false })
    discovery = DISCOVERY_OFF
    serve()
    renderPage()
    const phone = await rowOf('Pixel 8')
    fireEvent.click(within(phone).getByRole('button', { name: 'Sign out' }))
    const dialog = await screen.findByRole('alertdialog')
    fireEvent.click(within(dialog).getByRole('button', { name: 'Sign out' }))
    await waitFor(() =>
      expect(calls.some((c) => c.url === '/devices/api/gid-phone/sign-out')).toBe(true)
    )
  })

  it('says why when device sign-in is not ready', async () => {
    cat = catalogue({ device_auth_enabled: true })
    discovery = { device_sign_in: false, device_auth_version: 1, reason: 'server_not_ready' }
    serve()
    renderPage()
    const notice = await screen.findByText(/Device sign-in is not ready on this server/)
    expect(notice.textContent).toBe(
      'Device sign-in is not ready on this server. Admin → Device sign-in says why.'
    )
    expect(screen.getByRole('link', { name: 'Admin → Device sign-in' })).toHaveAttribute(
      'href',
      '/admin/device-sign-in'
    )
  })

  it('says it is not available when neither discovery nor the session API answers', async () => {
    cat = null
    discovery = null
    serve()
    renderPage()
    expect(
      await screen.findByText('Device sign-in is not available on this server.')
    ).toBeInTheDocument()
  })

  it('says so when the catalogue reports the switch off', async () => {
    cat = catalogue({ device_auth_enabled: false })
    serve()
    renderPage()
    expect(
      await screen.findByText(/Device sign-in is turned off on this server/)
    ).toBeInTheDocument()
  })

  it('says so when Trading is turned off for devices, with the way to allow it', async () => {
    cat = catalogue({ write_enabled: false })
    serve()
    renderPage()
    const notice = await screen.findByText(/Trading from devices is turned off on this server/)
    expect(notice.textContent).not.toContain('DEVICE_AUTH')
    expect(screen.getByRole('link', { name: 'Admin → Device sign-in' })).toHaveAttribute(
      'href',
      '/admin/device-sign-in'
    )
  })

  it('says so when there is no API key', async () => {
    cat = catalogue({ has_api_key: false })
    serve()
    renderPage()
    expect(
      await screen.findByText(/Your devices use it on the server and never see it/)
    ).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'API Key page' })).toHaveAttribute('href', '/apikey')
  })

  it('never shows pending sign-in requests', async () => {
    serve()
    renderPage()
    await rowOf('Pixel 8')
    expect(calls.some((c) => c.url.includes('/request'))).toBe(false)
  })

  it('passes the accessibility checks', async () => {
    list = { active: [device(), tv()], recent: [ended('lapsed')] }
    serve()
    const { container } = renderPage()
    await rowOf('Pixel 8')
    await checkA11y(container)
  })
})

describe('the three registrations', () => {
  it('has a menu entry after Action Center', () => {
    const labels = profileMenuItems.map((item) => item.label)
    const entry = profileMenuItems.find((item) => item.href === '/devices')
    expect(entry?.label).toBe('Connected devices')
    expect(labels.indexOf('Connected devices')).toBe(labels.indexOf('Action Center') + 1)
    // Action Center stays right after API Key.
    expect(labels.indexOf('Action Center')).toBe(labels.indexOf('API Key') + 1)
  })

  it('is a route inside the sidebar layout', () => {
    const layout = appSource.indexOf('<Route element={<Layout />}>')
    const route = appSource.indexOf('<Route path="/devices" element={<ConnectedDevices />} />')
    const fullWidth = appSource.indexOf('<Route element={<FullWidthLayout />}>')
    expect(layout).toBeGreaterThan(-1)
    expect(route).toBeGreaterThan(layout)
    expect(route).toBeLessThan(fullWidth)
  })

  it('opens before a broker login', async () => {
    expect(PRE_BROKER_PATHS).toContain('/devices')
    expect(isPreBrokerPath('/devices/')).toBe(true)
    useAuthStore.setState({
      user: { username: 'trader', broker: null, isLoggedIn: false, loginTime: null },
      isAuthenticated: false,
    })
    serve()
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    render(
      <QueryClientProvider client={client}>
        <MemoryRouter initialEntries={['/devices']}>
          <Routes>
            <Route element={<Layout />}>
              <Route path="/devices" element={<ConnectedDevices />} />
            </Route>
            <Route path="/broker" element={<p>broker page</p>} />
            <Route path="/login" element={<p>login page</p>} />
          </Routes>
        </MemoryRouter>
      </QueryClientProvider>
    )
    expect(
      await screen.findByRole('heading', { name: 'Connected devices', level: 1 })
    ).toBeInTheDocument()
    expect(screen.queryByText('broker page')).not.toBeInTheDocument()
  })
})
