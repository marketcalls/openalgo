import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import appSource from '@/App.tsx?raw'
import adminIndexSource from '@/pages/admin/AdminIndex.tsx?raw'
import { checkA11y } from '@/test/a11y-utils'
import type { DeviceSignInResponse, DeviceSignInSettings } from '@/types/admin'

const api = vi.hoisted(() => ({
  getDeviceSignIn: vi.fn(),
  updateDeviceSignIn: vi.fn(),
}))
const toast = vi.hoisted(() => ({ error: vi.fn(), success: vi.fn(), info: vi.fn() }))

vi.mock('@/api/admin', () => ({ adminApi: api }))
vi.mock('@/utils/toast', () => ({ showToast: toast }))

import DeviceSignIn, { SAVED } from './DeviceSignIn'

// Admin, Device sign-in (docs/prd/device-auth.md, "Configuration"): the
// settings live in the database, off until the admin turns them on, and apply
// at once without a restart.

const DEFAULTS: DeviceSignInSettings = {
  enabled: false,
  write_enabled: true,
  trusted_proxies: 'local',
  client_ip_header: 'X-Real-IP',
}

function answer(
  settings: Partial<DeviceSignInSettings> = {},
  state: Partial<DeviceSignInResponse['state']> = {}
): DeviceSignInResponse {
  const merged = { ...DEFAULTS, ...settings }
  return {
    status: 'success',
    settings: merged,
    defaults: DEFAULTS,
    state: {
      ready: merged.enabled,
      reason: merged.enabled ? null : 'turned_off',
      pepper_ok: true,
      preparation_failed: false,
      active_devices: 2,
      docker_gateway_untrusted: null,
      docker_trusted: 'local,docker_gateway',
      ...state,
    },
    updated_at: null,
    updated_by: null,
  }
}

function renderPage() {
  return render(
    <MemoryRouter initialEntries={['/admin/device-sign-in']}>
      <DeviceSignIn />
    </MemoryRouter>
  )
}

const master = () => screen.findByRole('switch', { name: 'Device sign-in' })
const trading = () => screen.getByRole('switch', { name: 'Allow devices to trade' })
const save = () => screen.getByRole('button', { name: 'Save changes' })

beforeEach(() => {
  vi.clearAllMocks()
  api.getDeviceSignIn.mockResolvedValue(answer())
})

describe('Admin, Device sign-in', () => {
  it('shows it off with Trading allowed, and the way to Connected devices', async () => {
    renderPage()
    expect(await master()).toHaveAttribute('aria-checked', 'false')
    expect(trading()).toHaveAttribute('aria-checked', 'true')
    expect(screen.getByText('Off')).toBeInTheDocument()
    expect(screen.getByTestId('device-sign-in-status').textContent).toContain(
      'Nothing is signed out.'
    )
    expect(screen.getByRole('link', { name: 'Connected devices' })).toHaveAttribute(
      'href',
      '/devices'
    )
    expect(save()).toBeDisabled()
  })

  it('turns it on with one save of what changed, and says it applies now', async () => {
    api.updateDeviceSignIn.mockResolvedValue({ ...answer({ enabled: true }), changed: ['enabled'] })
    renderPage()
    fireEvent.click(await master())
    expect(screen.getByText('Unsaved changes')).toBeInTheDocument()
    fireEvent.click(save())

    await waitFor(() => expect(api.updateDeviceSignIn).toHaveBeenCalledWith({ enabled: true }))
    expect(await screen.findByText('On')).toBeInTheDocument()
    expect(screen.getByTestId('device-sign-in-status').textContent).toBe(
      'On. The OpenAlgo mobile and TV apps can sign in with a code. 2 devices of yours are signed in now.'
    )
    expect(toast.success).toHaveBeenCalledWith(SAVED, 'admin')
    expect(SAVED).toContain('nothing needs a restart')
    expect(save()).toBeDisabled()
  })

  it('stops trading from devices', async () => {
    api.getDeviceSignIn.mockResolvedValue(answer({ enabled: true }))
    api.updateDeviceSignIn.mockResolvedValue(answer({ enabled: true, write_enabled: false }))
    renderPage()
    await master()
    fireEvent.click(trading())
    fireEvent.click(save())
    await waitFor(() =>
      expect(api.updateDeviceSignIn).toHaveBeenCalledWith({ write_enabled: false })
    )
    await waitFor(() => expect(trading()).toHaveAttribute('aria-checked', 'false'))
  })

  it('keeps the proxy settings under Advanced, with their defaults and help', async () => {
    renderPage()
    await master()
    expect(screen.queryByLabelText('Trusted proxies')).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Advanced' }))
    const proxies = screen.getByLabelText('Trusted proxies')
    const header = screen.getByLabelText('Client IP header')
    expect(proxies).toHaveValue('local')
    expect(header).toHaveValue('X-Real-IP')
    const text = document.body.textContent ?? ''
    expect(text).toContain('the official nginx setup')
    expect(text).toContain('local,docker_gateway')
    expect(text).toContain('ngrok tunnel, cloudflared, Caddy')
    expect(text).not.toContain('DEVICE_AUTH')

    api.updateDeviceSignIn.mockResolvedValue(answer({ client_ip_header: 'X-Forwarded-For' }))
    fireEvent.change(header, { target: { value: 'X-Forwarded-For' } })
    fireEvent.click(save())
    await waitFor(() =>
      expect(api.updateDeviceSignIn).toHaveBeenCalledWith({ client_ip_header: 'X-Forwarded-For' })
    )
  })

  it('shows a refused value next to its field and keeps what was typed', async () => {
    api.updateDeviceSignIn.mockRejectedValue({
      response: {
        data: {
          status: 'error',
          field: 'trusted_proxies',
          message:
            "Trusted proxies: 'nginx-box' is not local, docker_gateway, none, an IP address or a CIDR range.",
        },
      },
    })
    renderPage()
    await master()
    fireEvent.click(screen.getByRole('button', { name: 'Advanced' }))
    fireEvent.change(screen.getByLabelText('Trusted proxies'), {
      target: { value: 'local,nginx-box' },
    })
    fireEvent.click(save())

    const alert = await screen.findByRole('alert')
    expect(alert.textContent).toContain("'nginx-box' is not local")
    expect(screen.getByLabelText('Trusted proxies')).toHaveValue('local,nginx-box')
    expect(screen.getByLabelText('Trusted proxies')).toHaveAttribute('aria-invalid', 'true')
    expect(toast.error).toHaveBeenCalled()
  })

  it('says why turning it on was refused', async () => {
    api.updateDeviceSignIn.mockRejectedValue({
      response: { data: { status: 'error', message: 'Device sign-in could not be turned on.' } },
    })
    renderPage()
    fireEvent.click(await master())
    fireEvent.click(save())
    expect(await screen.findByText('Device sign-in could not be turned on.')).toBeInTheDocument()
    expect(screen.getByText('Off')).toBeInTheDocument()
  })

  it('names the cause when it is on but not ready', async () => {
    api.getDeviceSignIn.mockResolvedValue(
      answer({ enabled: true }, { ready: false, reason: 'server_not_ready', pepper_ok: false })
    )
    renderPage()
    await master()
    expect(screen.getByText('Not ready')).toBeInTheDocument()
    expect(screen.getByTestId('device-sign-in-status').textContent).toContain(
      'API_KEY_PEPPER in .env is shorter than 32 characters'
    )
  })

  it('offers to trust the gateway of a container that does not', async () => {
    api.getDeviceSignIn.mockResolvedValue(answer({}, { docker_gateway_untrusted: '172.17.0.1' }))
    renderPage()
    await master()
    fireEvent.click(screen.getByRole('button', { name: 'Advanced' }))
    const hint = screen.getByText(/runs in a container/)
    expect(hint.textContent).toContain('172.17.0.1')
    fireEvent.click(
      within(hint.closest('[role="alert"]') as HTMLElement).getByRole('button', {
        name: 'Use local,docker_gateway',
      })
    )
    expect(screen.getByLabelText('Trusted proxies')).toHaveValue('local,docker_gateway')
  })

  it('discards unsaved changes', async () => {
    renderPage()
    fireEvent.click(await master())
    fireEvent.click(screen.getByRole('button', { name: 'Discard' }))
    expect(await master()).toHaveAttribute('aria-checked', 'false')
    expect(screen.getByText('No pending changes')).toBeInTheDocument()
  })

  it('says so when the settings cannot be read', async () => {
    api.getDeviceSignIn.mockRejectedValue(new Error('500'))
    renderPage()
    expect(
      await screen.findByText('The device sign-in settings could not be read.')
    ).toBeInTheDocument()
  })

  it('is linked from the admin index and routed', () => {
    expect(adminIndexSource).toContain("href: '/admin/device-sign-in'")
    expect(appSource).toContain('<Route path="/admin/device-sign-in" element={<DeviceSignIn />} />')
  })

  it('passes the accessibility checks', async () => {
    const { container } = renderPage()
    await master()
    fireEvent.click(screen.getByRole('button', { name: 'Advanced' }))
    await checkA11y(container)
  })
})
