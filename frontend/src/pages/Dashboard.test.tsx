/**
 * The dashboard's funds snapshot refreshes while the page is visible and says
 * when it was taken.
 *
 * Issue #2470: the Unrealized P&L card showed the funds snapshot from when the
 * page opened, with no time on it, and only an order or mode event refreshed
 * it. A position that turned into a loss kept showing a green profit until
 * the page was reloaded.
 */

import { act } from 'react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { fireEvent, render, screen } from '@/test/test-utils'

const visibility = vi.hoisted(() => ({ isVisible: true }))

vi.mock('@/hooks/usePageVisibility', () => ({
  usePageVisibility: () => ({
    isVisible: visibility.isVisible,
    wasHidden: false,
    timeSinceHidden: 0,
  }),
}))
vi.mock('@/hooks/useOrderEventRefresh', () => ({ useOrderEventRefresh: () => {} }))
vi.mock('@/stores/themeStore', () => ({ onModeChange: () => () => {} }))

import Dashboard, { FUNDS_REFRESH_INTERVAL_MS } from './Dashboard'

function funds(m2munrealized: string) {
  return {
    status: 'success',
    data: {
      availablecash: '100000.00',
      collateral: '0.00',
      m2munrealized,
      m2mrealized: '0.00',
      utiliseddebits: '0.00',
    },
  }
}

function jsonResponse(body: unknown) {
  return { status: 200, json: async () => body } as Response
}

let fetchMock: ReturnType<typeof vi.fn>
let fundsQueue: unknown[]

function fundsCalls() {
  return fetchMock.mock.calls.filter(([url]) => url === '/auth/dashboard-data').length
}

async function flush() {
  await act(async () => {
    await Promise.resolve()
    await Promise.resolve()
  })
}

beforeEach(() => {
  vi.useFakeTimers({ shouldAdvanceTime: false })
  vi.setSystemTime(new Date(2026, 10, 27, 10, 15, 0))
  visibility.isVisible = true
  fundsQueue = []
  fetchMock = vi.fn(async (url: string) => {
    if (url === '/auth/dashboard-data') {
      const next = fundsQueue.length > 1 ? fundsQueue.shift() : fundsQueue[0]
      return jsonResponse(next)
    }
    return jsonResponse({ status: 'success', total_symbols: 10 })
  })
  vi.stubGlobal('fetch', fetchMock)
})

afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

describe('Dashboard funds snapshot (#2470)', () => {
  it('shows when the snapshot was taken and refreshes it on a timer', async () => {
    fundsQueue = [funds('1200.00'), funds('-800.00')]
    render(<Dashboard />)
    await flush()

    expect(screen.getByText('1200.00')).toHaveClass('text-green-600')
    expect(screen.getByText('Funds snapshot as of 10:15:00')).toBeInTheDocument()
    expect(fundsCalls()).toBe(1)

    await act(async () => {
      vi.advanceTimersByTime(FUNDS_REFRESH_INTERVAL_MS)
    })
    await flush()

    expect(fundsCalls()).toBe(2)
    expect(screen.getByText('-800.00')).toHaveClass('text-red-600')
    expect(screen.getByText('Funds snapshot as of 10:15:30')).toBeInTheDocument()
  })

  it('makes no timed requests while the page is hidden', async () => {
    visibility.isVisible = false
    fundsQueue = [funds('1200.00')]
    render(<Dashboard />)
    await flush()

    await act(async () => {
      vi.advanceTimersByTime(FUNDS_REFRESH_INTERVAL_MS * 3)
    })
    await flush()

    expect(fundsCalls()).toBe(0)
    expect(screen.getByText('Not loaded yet')).toBeInTheDocument()
  })

  it('does not start a second request while one is in flight', async () => {
    let release: (value: Response) => void = () => {}
    fetchMock.mockImplementation((url: string) => {
      if (url === '/auth/dashboard-data') {
        return new Promise<Response>((resolve) => {
          release = resolve
        })
      }
      return Promise.resolve(jsonResponse({ status: 'success' }))
    })

    render(<Dashboard />)
    await flush()
    expect(fundsCalls()).toBe(1)

    // Two timer ticks and a manual refresh while the first request hangs.
    await act(async () => {
      vi.advanceTimersByTime(FUNDS_REFRESH_INTERVAL_MS * 2)
    })
    fireEvent.click(screen.getByRole('button', { name: 'Refresh funds' }))
    await flush()
    expect(fundsCalls()).toBe(1)

    // The queued refresh runs once, after the first answer arrives.
    await act(async () => {
      release(jsonResponse(funds('500.00')))
    })
    await flush()
    expect(fundsCalls()).toBe(2)
  })

  it('refreshes on demand from the card', async () => {
    fundsQueue = [funds('1200.00'), funds('-800.00')]
    render(<Dashboard />)
    await flush()
    expect(screen.getByText('1200.00')).toBeInTheDocument()

    vi.setSystemTime(new Date(2026, 10, 27, 10, 15, 7))
    fireEvent.click(screen.getByRole('button', { name: 'Refresh funds' }))
    await flush()

    expect(fundsCalls()).toBe(2)
    expect(screen.getByText('-800.00')).toBeInTheDocument()
    expect(screen.getByText('Funds snapshot as of 10:15:07')).toBeInTheDocument()
  })
})
