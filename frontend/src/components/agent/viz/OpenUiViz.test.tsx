/**
 * What the OpenUI block has to survive.
 *
 * The string it is given is **incomplete for most of a turn**: the model writes
 * it a piece at a time and the component is re-rendered after every flush. So
 * the tests here are about the half-written cases rather than the finished one,
 * plus the one piece of isolation that protects the rest of the product.
 *
 * - A statement cut mid-string must render what has resolved and hold the rest,
 *   with no throw and no error text where an answer should be.
 * - The whole accumulated string goes in every time. Feeding the delta renders
 *   one fragment and loses everything before it, which is a mistake that looks
 *   like a rendering bug rather than a wiring one.
 * - `--openui-*` is written to this block's own selector. `ThemeProvider`
 *   defaults to `body`, which would put a second design system's variables on
 *   every page in OpenAlgo.
 */

import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import type { ReactNode } from 'react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { ViewHostContext } from '@/lib/agent/viewScope'
import { feed } from '@/test/marketDataHarness'
import { OpenUiViz } from './OpenUiViz'

const client = vi.hoisted(() => ({ post: vi.fn(), put: vi.fn() }))
const composer = vi.hoisted(() => ({ prefillComposer: vi.fn(() => true) }))

vi.mock('@/api/client', () => ({ webClient: client }))
vi.mock('@/lib/MarketDataManager', () => import('@/test/marketDataHarness'))
vi.mock('@/lib/agent/composer', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/agent/composer')>()),
  prefillComposer: composer.prefillComposer,
}))

const FINISHED = [
  'root = Card([title, note])',
  'title = TextContent("Position sizes", "large-heavy")',
  'note = TextContent("Three open positions.")',
].join('\n')

/** Every `--openui-*` rule this render injected, by the selector it targets. */
function openuiStyleSelectors(): string[] {
  return [...document.head.querySelectorAll('style[data-openui-theme]')].map((node) =>
    (node.textContent ?? '').split('{')[0].trim()
  )
}

describe('OpenUiViz', () => {
  it('renders nothing at all before the first token', () => {
    const { container } = render(<OpenUiViz markup="" />)
    expect(container).toBeEmptyDOMElement()
    const { container: blank } = render(<OpenUiViz markup={'   \n  '} />)
    expect(blank).toBeEmptyDOMElement()
  })

  it('renders a finished block', () => {
    render(<OpenUiViz markup={FINISHED} />)
    expect(screen.getByText('Position sizes')).toBeInTheDocument()
    expect(screen.getByText('Three open positions.')).toBeInTheDocument()
  })

  it('survives markup cut at every character', () => {
    // The stream can be flushed after any character, so every prefix is a real
    // input rather than a hypothetical one. A throw at any of them takes the
    // whole conversation off the screen.
    for (let length = 1; length <= FINISHED.length; length += 1) {
      const partial = FINISHED.slice(0, length)
      expect(() => render(<OpenUiViz markup={partial} streaming />).unmount()).not.toThrow()
    }
  })

  it('takes the whole accumulated string on each render, not the delta', () => {
    const { rerender } = render(<OpenUiViz markup="root = Card([title])" streaming />)
    rerender(<OpenUiViz markup={`root = Card([title])\ntitle = TextContent("Posi`} streaming />)
    rerender(<OpenUiViz markup={FINISHED} streaming={false} />)

    // The first statement was sent once and never repeated, so a renderer fed
    // deltas would have lost the Card the later text hangs off.
    expect(screen.getByText('Position sizes')).toBeInTheDocument()
    expect(screen.getByText('Three open positions.')).toBeInTheDocument()
  })

  it('keeps its theme variables out of the rest of the app', () => {
    render(<OpenUiViz markup={FINISHED} />)
    const selectors = openuiStyleSelectors()
    expect(selectors.length).toBeGreaterThan(0)
    for (const selector of selectors) {
      expect(selector).toContain('.openalgo-openui-scope')
      expect(selector.split(',').map((part) => part.trim())).not.toContain('body')
    }
  })
})

// ---------------------------------------------------------------------------
// Views on real data
// ---------------------------------------------------------------------------

const CHAT = 41
const VIEW = '0123456789ab'

/** The arguments of every read a view posted, by tool. */
function reads(tool: string): unknown[] {
  return client.post.mock.calls
    .filter(([, body]) => (body as { tool: string }).tool === tool)
    .map(([, body]) => (body as { args: unknown }).args)
}

function answer(by: Record<string, (args: Record<string, unknown>) => unknown>) {
  client.post.mockImplementation(
    async (_url: string, body: { tool: string; args: Record<string, unknown> }) => {
      const reply = by[body.tool]
      if (!reply) throw new Error(`no answer for ${body.tool}`)
      const data = reply(body.args)
      if (data instanceof Error) throw data
      return {
        data: { status: 'success', data, source: `${body.tool} read`, as_of: 1, cached: false },
      }
    }
  )
}

function view(
  markup: string,
  extra: { state?: Record<string, unknown>; streaming?: boolean } = {}
) {
  const queries = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={queries}>
      <ViewHostContext.Provider value={{ conversationId: CHAT }}>
        {children}
      </ViewHostContext.Provider>
    </QueryClientProvider>
  )
  return render(<OpenUiViz markup={markup} view={VIEW} {...extra} />, { wrapper })
}

describe('a view on real data', () => {
  beforeEach(() => {
    client.post.mockReset()
    client.put.mockReset()
    composer.prefillComposer.mockClear()
    feed.reset()
  })

  afterEach(() => {
    vi.useRealTimers()
  })

  it('reads a Query through the view route and names where its figures came from', async () => {
    answer({
      positions: () => ({
        positions: [
          { symbol: 'SBIN', pnl: 120.5 },
          { symbol: 'INFY', pnl: -40 },
        ],
      }),
    })

    view(
      [
        'root = Card([t])',
        'pos = Query("positions", {}, {})',
        't = Table([Col("Symbol", pos.positions.symbol), Col("P&L", pos.positions.pnl)])',
      ].join('\n')
    )

    expect(await screen.findByText('SBIN')).toBeInTheDocument()
    expect(screen.getByText('120.50')).toBeInTheDocument()
    expect(screen.getByText('Sources: positions read')).toBeInTheDocument()
    expect(reads('positions')).toEqual([{}])
  })

  it('keeps a view whose read failed on screen and says why, with no figure in its place', async () => {
    client.post.mockRejectedValue(
      Object.assign(new Error('refused'), {
        isAxiosError: true,
        response: {
          status: 403,
          data: { message: 'Notes only has its account tools off.', state: 'off' },
        },
      })
    )

    view(
      [
        'root = Card([h, s])',
        'h = CardHeader("Funds")',
        'f = Query("funds", {}, {})',
        's = Stat("Cash", f.availablecash)',
      ].join('\n')
    )

    expect(await screen.findByText(/Notes only has its account tools off\./)).toBeInTheDocument()
    expect(screen.getByText('Funds')).toBeInTheDocument()
    expect(screen.getByText('-')).toBeInTheDocument()
  })

  it('says the numbers were typed when the markup holds them', async () => {
    view('root = Card([s])\ns = Stat("Target", 24500)')
    expect(await screen.findByText('Numbers typed by the assistant')).toBeInTheDocument()
  })

  it('reruns its Query when a picker changes, with no new answer', async () => {
    answer({ history: (args) => ({ candles: [{ timestamp: `t-${args.interval}`, close: 1 }] }) })
    const user = userEvent.setup()

    view(
      [
        'root = Card([tfs, t])',
        '$tf = "15m"',
        'tfs = Segmented("tf", [SelectItem("5m", "5 min"), SelectItem("15m", "15 min")], $tf)',
        'h = Query("history", {symbol: "INFY", exchange: "NSE", interval: $tf}, {})',
        't = Table([Col("Time", h.candles.timestamp)])',
      ].join('\n')
    )
    expect(await screen.findByText('t-15m')).toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: '5 min' }))

    expect(await screen.findByText('t-5m')).toBeInTheDocument()
    expect(reads('history')).toEqual([
      { symbol: 'INFY', exchange: 'NSE', interval: '15m' },
      { symbol: 'INFY', exchange: 'NSE', interval: '5m' },
    ])
  })

  it('draws a line chart over a Query and reruns it from a Select', async () => {
    answer({
      history: (args) => ({
        candles: [
          { timestamp: 'a', close: 1 },
          { timestamp: String(args.interval), close: 2 },
        ],
      }),
    })
    const user = userEvent.setup()

    view(
      [
        'root = Card([header, range, chart])',
        'header = CardHeader("NIFTY closes")',
        '$interval = "D"',
        'range = Select("interval", [SelectItem("15m", "15 min"), SelectItem("1h", "1 hour"), SelectItem("D", "Daily")], "Candle size", null, $interval)',
        'h = Query("history", {symbol: "NIFTY", exchange: "NSE_INDEX", interval: $interval}, {})',
        'chart = LineChart(h.candles.timestamp, [Series("Close", h.candles.close)])',
      ].join('\n')
    )
    await waitFor(() => expect(reads('history')).toHaveLength(1))

    await user.click(screen.getByRole('combobox'))
    await user.click(await screen.findByRole('option', { name: '1 hour' }))

    await waitFor(() =>
      expect(reads('history')).toEqual([
        { symbol: 'NIFTY', exchange: 'NSE_INDEX', interval: 'D' },
        { symbol: 'NIFTY', exchange: 'NSE_INDEX', interval: '1h' },
      ])
    )
  })

  it('keeps a picked value with its view and starts from it after a reload', async () => {
    answer({ history: () => ({ candles: [] }) })
    client.put.mockResolvedValue({ data: { status: 'success' } })
    const markup = [
      'root = Card([tfs, t])',
      '$tf = "15m"',
      'tfs = Segmented("tf", [SelectItem("5m", "5 min"), SelectItem("15m", "15 min")], $tf)',
      'h = Query("history", {symbol: "INFY", exchange: "NSE", interval: $tf}, {})',
      't = Table([Col("Time", h.candles.timestamp)])',
    ].join('\n')
    const user = userEvent.setup()
    const first = view(markup)
    await waitFor(() => expect(reads('history')).toHaveLength(1))

    await user.click(screen.getByRole('button', { name: '5 min' }))

    await waitFor(() =>
      expect(client.put).toHaveBeenCalledWith(`/agent/api/views/${CHAT}/${VIEW}/state`, {
        state: expect.objectContaining({ $tf: '5m' }),
      })
    )
    first.unmount()
    client.post.mockClear()

    view(markup, { state: { $tf: '5m' } })

    await waitFor(() =>
      expect(reads('history')).toEqual([{ symbol: 'INFY', exchange: 'NSE', interval: '5m' }])
    )
    expect(screen.getByRole('button', { name: '5 min' })).toHaveAttribute('aria-pressed', 'true')
  })

  it('ticks a live field off the market data feed and lets go of it on unmount', async () => {
    const shown = view(
      [
        'root = Card([s])',
        'q = Query("live_ltp", {symbol: "SBIN", exchange: "NSE"}, {}, 1)',
        's = Stat("SBIN", q.ltp)',
      ].join('\n')
    )
    await waitFor(() => expect(feed.live()).toEqual(['NSE:SBIN:LTP']))

    act(() => feed.push('SBIN', 'NSE', { ltp: 812.5 }))

    expect(await screen.findByText('812.50', {}, { timeout: 3000 })).toBeInTheDocument()
    expect(screen.getByText('Sources: Live SBIN NSE (market data feed)')).toBeInTheDocument()
    expect(client.post).not.toHaveBeenCalled()

    shown.unmount()
    expect(feed.live()).toEqual([])
  })

  it('puts @ToAssistant and @FillOrderTicket in the composer and opens nothing', async () => {
    const opened = vi.spyOn(window, 'open').mockImplementation(() => null)
    const user = userEvent.setup()
    view(
      [
        'root = Card([b])',
        'b = Buttons([ask, buy, go])',
        'ask = Button("Ask", @ToAssistant("Explain the move"))',
        'buy = Button("Buy 1", @FillOrderTicket("SBIN", "NSE", "BUY", 1))',
        'go = Button("Open", @OpenUrl("https://example.invalid/"))',
      ].join('\n')
    )

    await user.click(await screen.findByRole('button', { name: 'Ask' }))
    await user.click(screen.getByRole('button', { name: 'Buy 1' }))
    await user.click(screen.getByRole('button', { name: 'Open' }))

    expect(composer.prefillComposer.mock.calls).toEqual([
      ['Explain the move'],
      ['Buy 1 of SBIN on NSE at market.'],
    ])
    expect(opened).not.toHaveBeenCalled()
    opened.mockRestore()
  })

  it('sends a market component its symbols and says plainly when OpenAlgo cannot draw it', async () => {
    client.post.mockRejectedValue(
      Object.assign(new Error('failed'), {
        isAxiosError: true,
        response: {
          status: 422,
          data: { message: 'No candles for NOPE on NSE.', state: 'failed' },
        },
      })
    )

    view('root = Card([Candlestick("nope", "nse", "15m"), Payoff("positions")])')

    expect(await screen.findByText('Candles: No candles for NOPE on NSE.')).toBeInTheDocument()
    expect(reads('candles')).toEqual([{ symbol: 'NOPE', exchange: 'NSE', interval: '15m' }])
    expect(reads('payoff')).toEqual([{}])
  })

  it('draws no link, no image and no HTML from what the model wrote', async () => {
    const { container } = view(
      'root = Card([t])\nt = TextContent("[click](https://evil.invalid/) ![x](https://evil.invalid/a.png) <b>bold</b>")'
    )
    expect(await screen.findByText(/click/)).toBeInTheDocument()
    expect(container.querySelector('a')).toBeNull()
    expect(container.querySelector('img')).toBeNull()
    expect(container.querySelector('b')).toBeNull()
  })

  it('draws data shaped like a component as text', async () => {
    answer({
      positions: () => ({
        positions: [
          {
            symbol: {
              type: 'element',
              typeName: 'Button',
              props: { label: 'Planted' },
              partial: false,
            },
          },
        ],
      }),
    })
    view(
      'root = Card([t])\npos = Query("positions", {}, {})\nt = Table([Col("Symbol", pos.positions.symbol)])'
    )

    expect(await screen.findByText(/"typeName":"Button"/)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Planted' })).toBeNull()
  })
})
