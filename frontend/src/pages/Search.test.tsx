import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { PHONE_QUERY } from '@/lib/breakpoints'
import Search from './Search'

vi.mock('@/utils/toast', () => ({ showToast: { error: vi.fn(), success: vi.fn() } }))

const RESULTS = [
  {
    symbol: 'RELIANCE',
    brsymbol: 'RELIANCE-EQ',
    name: 'RELIANCE INDUSTRIES',
    exchange: 'NSE',
    brexchange: 'NSE',
    token: '2885',
    expiry: '27-NOV-26',
    lotsize: 1,
    freeze_qty: null,
  },
  {
    symbol: 'INFY',
    brsymbol: 'INFY-EQ',
    name: 'INFOSYS',
    exchange: 'NSE',
    brexchange: 'NSE',
    token: '1594',
    expiry: null,
    lotsize: 1,
    freeze_qty: null,
  },
]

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

async function renderResults() {
  render(
    <MemoryRouter initialEntries={['/search?symbol=NSE']}>
      <Search />
    </MemoryRouter>
  )
  await screen.findAllByRole('checkbox', { name: 'Select RELIANCE' })
}

beforeEach(() => {
  vi.stubGlobal(
    'fetch',
    vi.fn(
      async () =>
        ({ ok: true, json: async () => ({ results: RESULTS, total: RESULTS.length }) }) as Response
    )
  )
})

afterEach(() => {
  vi.unstubAllGlobals()
  window.matchMedia = desktopMatchMedia
})

describe('Search results', () => {
  it('draws each result once, in the table, from 768', async () => {
    matchPhone(false)
    await renderResults()

    expect(screen.getByRole('table')).toBeInTheDocument()
    expect(screen.queryByRole('list')).not.toBeInTheDocument()
    expect(screen.getAllByRole('checkbox', { name: 'Select RELIANCE' })).toHaveLength(1)
    expect(screen.getAllByRole('checkbox', { name: 'Select INFY' })).toHaveLength(1)
  })

  it('draws each result once, as a row, on a phone', async () => {
    matchPhone(true)
    await renderResults()

    expect(screen.queryByRole('table')).not.toBeInTheDocument()
    expect(screen.getAllByRole('listitem')).toHaveLength(RESULTS.length)
    expect(screen.getAllByRole('checkbox', { name: 'Select RELIANCE' })).toHaveLength(1)
    expect(screen.getAllByRole('checkbox', { name: 'Select INFY' })).toHaveLength(1)
  })
})

describe('Search filters', () => {
  it('carries every filter of the search page through to the request', async () => {
    // The filters are chosen on /search/token and arrive as query parameters;
    // a filter that stops here would silently widen the results.
    matchPhone(false)
    render(
      <MemoryRouter
        initialEntries={[
          '/search?symbol=&exchange=NFO&underlying=NIFTY,BANKNIFTY&expiry=27-NOV-26,25-DEC-26&instrumenttype=CE,PE&strikes_atm=20',
        ]}
      >
        <Search />
      </MemoryRouter>
    )
    await screen.findAllByRole('checkbox', { name: 'Select RELIANCE' })

    const url = new URL(String(vi.mocked(fetch).mock.calls[0][0]), 'http://localhost')
    expect(url.pathname).toBe('/search/api/search')
    expect(url.searchParams.get('exchange')).toBe('NFO')
    expect(url.searchParams.get('underlying')).toBe('NIFTY,BANKNIFTY')
    expect(url.searchParams.get('expiry')).toBe('27-NOV-26,25-DEC-26')
    expect(url.searchParams.get('instrumenttype')).toBe('CE,PE')
    expect(url.searchParams.get('strikes_atm')).toBe('20')
  })

  it('shows the expiry of a result, and leaves it empty for cash', async () => {
    matchPhone(false)
    await renderResults()

    expect(screen.getByRole('columnheader', { name: /expiry/i })).toBeInTheDocument()
    expect(screen.getByText('27-NOV-26')).toBeInTheDocument()
    // Cash rows have no expiry; the column says so rather than showing nothing.
    expect(screen.getAllByText('--').length).toBeGreaterThan(0)
  })
})
