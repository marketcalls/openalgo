/**
 * The kind switch, and the one rule that makes it safe to deploy out of step.
 *
 * A backend that learns a fourth kind has to be able to ship before every
 * browser has the client that draws it. The first test is that case: an
 * unrecognised kind renders **nothing at all**, and in particular renders no
 * message about it. An error where an answer should be is worse than a chart
 * that is not there, and the prose the model wrote beside it still stands.
 *
 * The delegation tests deliberately assert only that the branch was taken, not
 * what the renderer drew. Each renderer owns its own spec parsing and its own
 * "nothing to draw" text; asserting that here would be a second copy of their
 * contract, and a copy drifts.
 */

import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen } from '@testing-library/react'
import type { ReactNode } from 'react'
import { MemoryRouter } from 'react-router'
import { beforeAll, describe, expect, it, vi } from 'vitest'
import { ViewHostContext } from '@/lib/agent/viewScope'
import type { AgentVizItem } from '@/lib/agent/viz'
import { OPENUI_VIZ, openUiSpec } from '@/lib/agent/viz'
import { VizBlock } from './VizBlock'

// The two live cards subscribe through the shared market data manager, which
// opens a WebSocket and fetches a CSRF token. Neither exists in jsdom, and
// neither is what this file is about.
vi.mock('@/lib/MarketDataManager', () => import('@/test/marketDataHarness'))

const client = vi.hoisted(() => ({ post: vi.fn(), put: vi.fn() }))
vi.mock('@/api/client', () => ({ webClient: client }))

// The instrument card mounts the live-quote layer, which reaches the shared
// WebSocket manager and the market calendar. Neither exists in jsdom, and
// neither is what this file is about: it tests that a branch was taken.
vi.mock('@/hooks/useLiveQuote', () => ({
  useLiveQuote: () => ({
    data: {},
    isLive: false,
    isConnected: false,
    isLoading: false,
    isPaused: false,
    isFallbackMode: false,
    dataSource: 'none',
    refresh: async () => {},
  }),
}))

vi.mock('@/hooks/useMarketStatus', () => ({
  useMarketStatus: () => ({
    isMarketOpen: () => false,
    isAnyMarketOpen: () => false,
    isHolidayForExchange: () => false,
    getMarketStatus: () => null,
    timings: [],
    holidays: [],
    isLoading: false,
    error: null,
  }),
}))

function Routed({ children }: { children: ReactNode }) {
  return (
    <QueryClientProvider client={new QueryClient()}>
      <MemoryRouter>{children}</MemoryRouter>
    </QueryClientProvider>
  )
}

function item(kind: string, spec: Record<string, unknown> = {}): AgentVizItem {
  return { kind, spec, title: 'A chart', source: 'history_service', at: 0 }
}

describe('VizBlock', () => {
  beforeAll(async () => {
    // The OpenUI branch is a lazy import, and resolving it for the first time
    // pulls in the whole component library. Warming the module cache here
    // keeps that cost out of a per-test timeout.
    await import('./OpenUiViz')
  }, 120_000)

  it('renders nothing, and says nothing, for a kind it does not know', () => {
    for (const kind of [
      'sankey',
      '',
      'CANDLES',
      'openui ',
      'live',
      'live_quote',
      'SNAPSHOT',
      'snapshots',
    ]) {
      const { container } = render(<VizBlock item={item(kind, { anything: true })} />)
      expect(container).toBeEmptyDOMElement()
    }
  })

  it("asks for a connector's sign-in, offering it here and on its page", () => {
    render(
      <Routed>
        <VizBlock
          item={item('connector_sign_in', {
            key: 'acme',
            title: 'Acme research',
            state: 'needs_sign_in',
            page: '/agent/config/connectors/custom/acme',
          })}
        />
      </Routed>
    )

    expect(
      screen.getByText(/Acme research needs you to sign in before the agent can use it/)
    ).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Sign in' })).toBeEnabled()
    expect(screen.getByRole('link', { name: "Open the connector's page" })).toHaveAttribute(
      'href',
      '/agent/config/connectors/custom/acme'
    )
  })

  it('says a sign-in expired, and offers Reconnect', () => {
    render(
      <Routed>
        <VizBlock
          item={item('connector_sign_in', {
            title: 'Acme research',
            state: 'expired',
            page: '/agent/config/connectors/custom/acme',
          })}
        />
      </Routed>
    )

    expect(screen.getByText(/OpenAlgo lost access to Acme research/)).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Reconnect Acme research' })).toBeInTheDocument()
  })

  it('draws no sign-in card for a page that is not a connector page', () => {
    for (const page of [
      'https://evil.example/agent/config/connectors/custom/acme',
      '/agent/config/connectors/custom/../../logout',
      '/agent/config/models',
      42,
    ]) {
      const { container } = render(
        <Routed>
          <VizBlock item={item('connector_sign_in', { title: 'Acme', page })} />
        </Routed>
      )
      expect(container).toBeEmptyDOMElement()
    }
  })

  it('draws OpenUI markup through the OpenUI renderer', async () => {
    render(
      <VizBlock
        item={{
          ...item(OPENUI_VIZ),
          spec: openUiSpec('root = Col([t])\nt = Text("Funds available")'),
        }}
      />
    )
    // Awaited, not immediate: the OpenUI runtime is the heaviest of the three
    // and is fetched only once a turn actually composes markup, so the block
    // arrives on the chunk rather than with the page.
    expect(await screen.findByText('Funds available')).toBeInTheDocument()
  })

  it('lets a whole view read while the rest of its answer streams', async () => {
    client.post.mockResolvedValue({
      data: {
        status: 'success',
        data: { positions: [{ symbol: 'SBIN', pnl: 120.5 }] },
        source: 'Positions (broker)',
        as_of: 1,
        cached: false,
      },
    })
    const markup = [
      'root = Col([t])',
      'pos = Query("positions", {}, {})',
      't = Table(["Symbol", "P&L"], @Each(pos.positions, "p", [p.symbol, p.pnl]))',
    ].join('\n')
    render(
      <QueryClientProvider client={new QueryClient()}>
        <ViewHostContext.Provider value={{ conversationId: 7 }}>
          <VizBlock
            item={{ ...item(OPENUI_VIZ), spec: openUiSpec(markup, '0123456789ab') }}
            streaming
          />
        </ViewHostContext.Provider>
      </QueryClientProvider>
    )

    expect(await screen.findByText('SBIN')).toBeInTheDocument()
    expect(client.post).toHaveBeenCalledWith(
      expect.stringContaining('/view-data'),
      expect.objectContaining({ tool: 'positions' })
    )
  })

  it('hands a candles frame to the candle renderer', () => {
    const { container } = render(
      <VizBlock
        item={item('candles', {
          symbol: 'INFY',
          exchange: 'NSE',
          interval: 'D',
          chart_type: 'candlestick',
          bars: [{ time: 1780444800, open: 1, high: 2, low: 1, close: 2 }],
          indicators: [],
        })}
      />
    )
    expect(container).not.toBeEmptyDOMElement()
  })

  it('hands an instrument frame to the instrument card', () => {
    render(
      <VizBlock
        item={item('instrument', {
          symbol: 'RELIANCE',
          exchange: 'NSE',
          currency: 'INR',
          quote: { ltp: 1302.5, prev_close: 1313.1 },
        })}
      />
    )
    expect(screen.getByText('RELIANCE')).toBeInTheDocument()
  })

  it('hands a live quotes frame to the live quotes card', () => {
    render(
      <VizBlock
        item={item('live_quotes', {
          mode: 'LTP',
          instruments: [
            {
              symbol: 'RELIANCE',
              exchange: 'NSE',
              calendar_exchange: 'NSE',
              seed: { ltp: 1302.5 },
            },
          ],
          subscribe: [{ symbol: 'RELIANCE', exchange: 'NSE' }],
          market: { known: false, exchanges: [] },
        })}
      />
    )
    expect(screen.getByText('RELIANCE')).toBeInTheDocument()
  })

  it('hands a live combo frame to the live combo card', () => {
    render(
      <VizBlock
        item={item('live_combo', {
          structure: 'straddle',
          label: 'NIFTY 08SEP26 23850 straddle',
          legs: [
            {
              symbol: 'NIFTY08SEP2623850CE',
              exchange: 'NFO',
              multiplier: 1,
              side: 'BUY',
              seed: { ltp: 120.5 },
            },
          ],
          formula: { kind: 'signed_sum', constant: null, per: 'unit', expression: '' },
          subscribe: [{ symbol: 'NIFTY08SEP2623850CE', exchange: 'NFO' }],
          market: { known: false, exchanges: [] },
        })}
      />
    )
    expect(screen.getByText('NIFTY 08SEP26 23850 straddle')).toBeInTheDocument()
  })

  it('hands a snapshot frame to the snapshot card', () => {
    render(
      <VizBlock
        item={item('snapshot', {
          read: 'quotes',
          args: { symbol: 'SBIN', exchange: 'NSE' },
          data: { symbol: 'SBIN', exchange: 'NSE', quote: { ltp: 812.4, prev_close: 803.1 } },
          as_of: 1796964300,
          mode: 'live',
        })}
      />
    )
    expect(screen.getByText('SBIN')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Go live with SBIN' })).toBeInTheDocument()
  })

  it('hands a plotly frame to the plotly renderer', () => {
    const { container } = render(
      <VizBlock
        item={item('plotly', {
          engine: '2d',
          data: [{ type: 'bar', x: [1, 2], y: [3, 4] }],
          layout: {},
          config: {},
        })}
      />
    )
    expect(container).not.toBeEmptyDOMElement()
  })
})
