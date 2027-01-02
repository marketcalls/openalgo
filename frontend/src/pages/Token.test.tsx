import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Route, Routes, useLocation } from 'react-router'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { PHONE_QUERY } from '@/lib/breakpoints'
import Token from './Token'

vi.mock('@/utils/toast', () => ({ showToast: { error: vi.fn(), success: vi.fn() } }))

vi.mock('@/hooks/useSupportedExchanges', () => ({
  useSupportedExchanges: () => ({
    allExchanges: [
      { value: 'NSE', label: 'NSE' },
      { value: 'NFO', label: 'NFO' },
    ],
    fnoExchanges: [{ value: 'NFO', label: 'NFO' }],
    isCrypto: false,
  }),
}))

const desktopMatchMedia = window.matchMedia

function matchPhone(phone: boolean) {
  window.matchMedia = vi.fn().mockImplementation((query: string) => ({
    matches: phone && query === PHONE_QUERY,
    media: query,
    onchange: null,
    addListener: vi.fn(),
    removeListener: vi.fn(),
    addEventListener: vi.fn(),
    removeEventListener: vi.fn(),
    dispatchEvent: vi.fn(),
  }))
}

function json(body: unknown) {
  return { ok: true, json: async () => body } as Response
}

/** The query string the form submitted to, or null while it has not. */
function LocationProbe() {
  const location = useLocation()
  return <div data-testid="submitted">{location.search}</div>
}

function renderForm() {
  render(
    <MemoryRouter initialEntries={['/search/token']}>
      <Routes>
        <Route path="/search/token" element={<Token />} />
        <Route path="/search" element={<LocationProbe />} />
      </Routes>
    </MemoryRouter>
  )
}

function submitted(): URLSearchParams {
  return new URLSearchParams(screen.getByTestId('submitted').textContent || '')
}

async function pickFromPicker(
  user: ReturnType<typeof userEvent.setup>,
  title: string,
  values: string[]
) {
  // The lists arrive from the server, so the trigger and the options are
  // awaited rather than assumed to be there on the next tick.
  const trigger = await screen.findByRole('button', { name: title })
  await user.click(trigger)
  for (const value of values) {
    await user.click(await screen.findByRole('checkbox', { name: value }))
  }
  await user.keyboard('{Escape}')
}

beforeEach(() => {
  matchPhone(false)
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input)
      if (url.includes('/search/api/underlyings')) {
        return json({ status: 'success', underlyings: ['NIFTY', 'BANKNIFTY', 'FINNIFTY'] })
      }
      if (url.includes('/search/api/expiries')) {
        const underlying = new URL(url, 'http://localhost').searchParams.get('underlying')
        return json({
          status: 'success',
          expiries: underlying === 'BANKNIFTY' ? ['30-DEC-26'] : ['27-NOV-26'],
        })
      }
      return json({ status: 'success', results: [], total: 0 })
    })
  )
})

afterEach(() => {
  vi.unstubAllGlobals()
  window.matchMedia = desktopMatchMedia
})

describe('Symbol search form', () => {
  it('sends several underlyings and expiries, and the ATM window, as one request', async () => {
    const user = userEvent.setup()
    renderForm()

    // Exchange: the picker the page already had, drawn twice (popover + sheet).
    await user.click(screen.getAllByRole('button', { name: 'Select Exchange(s)' })[0])
    await user.click(await screen.findByRole('checkbox', { name: 'NFO' }))
    await user.keyboard('{Escape}')

    await pickFromPicker(user, 'Underlying', ['NIFTY', 'BANKNIFTY'])
    await user.click(await screen.findByRole('checkbox', { name: 'Calls' }))

    // The expiry list is the union of what each underlying trades.
    await pickFromPicker(user, 'Expiry Date', ['27-NOV-26', '30-DEC-26'])

    await user.type(await screen.findByLabelText('N strikes from ATM'), '20')
    await user.click(screen.getByRole('button', { name: /search symbol/i }))

    const params = submitted()
    expect(params.get('exchange')).toBe('NFO')
    expect(params.get('underlying')).toBe('NIFTY,BANKNIFTY')
    expect(params.get('expiry')).toBe('27-NOV-26,30-DEC-26')
    expect(params.get('instrumenttype')).toBe('CE')
    expect(params.get('strikes_atm')).toBe('20')
  })

  it('asks for the expiries of every underlying it was given', async () => {
    const user = userEvent.setup()
    renderForm()

    await user.click(screen.getAllByRole('button', { name: 'Select Exchange(s)' })[0])
    await user.click(await screen.findByRole('checkbox', { name: 'NFO' }))
    await user.keyboard('{Escape}')
    await pickFromPicker(user, 'Underlying', ['NIFTY', 'BANKNIFTY'])

    const expiryUrls = () =>
      vi
        .mocked(fetch)
        .mock.calls.map(([input]) => String(input))
        .filter((url) => url.includes('/search/api/expiries'))

    await waitFor(() => {
      expect(expiryUrls().some((url) => url.includes('underlying=NIFTY'))).toBe(true)
      expect(expiryUrls().some((url) => url.includes('underlying=BANKNIFTY'))).toBe(true)
    })
  })

  it('offers no ATM window until an option is asked for', async () => {
    renderForm()
    expect(screen.queryByLabelText('N strikes from ATM')).not.toBeInTheDocument()
  })
})
