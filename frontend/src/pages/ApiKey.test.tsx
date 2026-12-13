import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { DeviceRow } from '@/api/devices'
import { useAuthStore } from '@/stores/authStore'
import { fireEvent, render, screen, waitFor, within } from '@/test/test-utils'
import ApiKey from './ApiKey'

// Regenerating the API key does not sign devices out: they use the account's
// key on the server. So the confirmation names the devices that can trade and
// offers to sign every device out in the same step, only when ticked (M-6).

const KEY = 'a'.repeat(64)

function device(over: Partial<DeviceRow>): DeviceRow {
  return {
    device_id: 'gid',
    device_name: 'Pixel 8',
    client_id: 'openalgo-mobile',
    client_name: 'OpenAlgo Mobile',
    scopes: ['read:market'],
    scope_labels: ['Market data'],
    new: false,
    approved_at: '2026-11-28T04:00:00Z',
    approved_ip: '192.168.1.40',
    approved_network: 'local network',
    requested_ip: '192.168.1.23',
    requested_network: 'local network',
    last_used_at: null,
    last_used_ip: null,
    last_used_network: null,
    last_used_via: null,
    lapses_at: '2026-12-28T04:00:00Z',
    trading_ends_at: null,
    ...over,
  }
}

interface Call {
  url: string
  method: string
  body: unknown
}

let calls: Call[] = []
let devices: DeviceRow[] | null

function serve() {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string, init?: RequestInit) => {
      const method = init?.method ?? 'GET'
      const body = init?.body ? JSON.parse(String(init.body)) : undefined
      calls.push({ url, method, body })
      const json = (payload: unknown, status = 200) =>
        new Response(JSON.stringify(payload), {
          status,
          headers: { 'content-type': 'application/json' },
        })
      if (url === '/auth/csrf-token') return json({ csrf_token: 'tok' })
      if (url === '/apikey' && method === 'GET') return json({ api_key: KEY, order_mode: 'auto' })
      if (url === '/apikey' && method === 'POST') return json({ api_key: 'b'.repeat(64) })
      if (url === '/apikey/mode') return json({ mode: 'semi_auto' })
      if (url === '/devices/api/list') {
        return devices ? json({ status: 'success', active: devices, recent: [] }) : json({}, 404)
      }
      if (url === '/devices/api/sign-out-all') {
        return json({
          status: 'success',
          signed_out: devices?.length ?? 0,
          signing_key_replaced: false,
        })
      }
      return json({}, 404)
    })
  )
}

async function openRegenerate() {
  render(<ApiKey />)
  fireEvent.click(await screen.findByRole('button', { name: 'Regenerate' }))
  return screen.findByRole('alertdialog')
}

beforeEach(() => {
  calls = []
  devices = [
    device({ device_id: 'gid-phone', scopes: ['read:market', 'write:orders'] }),
    device({ device_id: 'gid-tv', device_name: 'Living Room', client_name: 'OpenAlgo TV' }),
  ]
  useAuthStore.setState({
    user: { username: 'trader', broker: 'zerodha', isLoggedIn: true, loginTime: null },
    isAuthenticated: true,
  })
})

afterEach(() => {
  vi.unstubAllGlobals()
  useAuthStore.setState({ user: null, isAuthenticated: false, apiKey: null })
})

describe('API Key regenerate confirmation', () => {
  it('lists the devices that can trade and offers to sign every device out', async () => {
    serve()
    const dialog = await openRegenerate()
    await within(dialog).findByText(/These devices can place orders/)
    const listed = within(dialog)
      .getAllByRole('listitem')
      .map((li) => li.textContent)
    expect(listed).toEqual(['“Pixel 8” (OpenAlgo Mobile)'])
    const box = within(dialog).getByRole('checkbox', { name: 'Also sign out all devices' })
    expect(box).not.toBeChecked()
  })

  it('regenerates without signing devices out when the box is left unticked', async () => {
    serve()
    const dialog = await openRegenerate()
    await within(dialog).findByRole('checkbox', { name: 'Also sign out all devices' })
    fireEvent.click(within(dialog).getByRole('button', { name: 'Regenerate' }))
    await waitFor(() =>
      expect(calls.some((c) => c.url === '/apikey' && c.method === 'POST')).toBe(true)
    )
    expect(calls.some((c) => c.url === '/devices/api/sign-out-all')).toBe(false)
  })

  it('moves the stored key to the new one, so trading screens stop using the revoked key', async () => {
    serve()
    useAuthStore.setState({ apiKey: KEY })
    const dialog = await openRegenerate()
    await within(dialog).findByRole('checkbox', { name: 'Also sign out all devices' })
    fireEvent.click(within(dialog).getByRole('button', { name: 'Regenerate' }))
    await waitFor(() => expect(useAuthStore.getState().apiKey).toBe('b'.repeat(64)))
  })

  it('signs every device out too when ticked', async () => {
    serve()
    const dialog = await openRegenerate()
    fireEvent.click(
      await within(dialog).findByRole('checkbox', { name: 'Also sign out all devices' })
    )
    fireEvent.click(within(dialog).getByRole('button', { name: 'Regenerate' }))
    await waitFor(() =>
      expect(calls.find((c) => c.url === '/devices/api/sign-out-all')?.body).toEqual({
        replace_signing_key: false,
      })
    )
    expect(calls.some((c) => c.url === '/apikey' && c.method === 'POST')).toBe(true)
  })

  it('says nothing about devices when none are signed in or device sign-in is off', async () => {
    devices = null
    serve()
    const dialog = await openRegenerate()
    await waitFor(() => expect(calls.some((c) => c.url === '/devices/api/list')).toBe(true))
    expect(within(dialog).queryByRole('checkbox')).not.toBeInTheDocument()
    expect(within(dialog).queryByText(/place orders/)).not.toBeInTheDocument()
  })
})

describe('API Key requests', () => {
  it('regenerates the key without naming an account', async () => {
    serve()
    const dialog = await openRegenerate()
    await within(dialog).findByRole('checkbox', { name: 'Also sign out all devices' })
    fireEvent.click(within(dialog).getByRole('button', { name: 'Regenerate' }))
    await waitFor(() =>
      expect(calls.find((c) => c.url === '/apikey' && c.method === 'POST')?.body).toEqual({})
    )
  })

  it('changes the order mode without naming an account', async () => {
    serve()
    render(<ApiKey />)
    fireEvent.click(await screen.findByRole('button', { name: 'Semi-Auto' }))
    await waitFor(() =>
      expect(calls.find((c) => c.url === '/apikey/mode')?.body).toEqual({ mode: 'semi_auto' })
    )
  })
})
