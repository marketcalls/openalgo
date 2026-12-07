/**
 * The equity, drawdown and trades tabs under a backtest's figures.
 *
 * The chart itself is a canvas library, so it is replaced by a probe that says
 * which curve it was asked for; `BacktestChart.test.ts` holds what it is fed.
 */

import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { BacktestOutcome } from '@/lib/trading/backtestRun'
import { render, screen, userEvent } from '@/test/test-utils'

vi.mock('./BacktestChart', async (importOriginal) => ({
  ...(await importOriginal<typeof import('./BacktestChart')>()),
  BacktestChart: ({ show }: { show: string }) => <div data-testid="curve">{show}</div>,
}))

const { BacktestResultTabs } = await import('./BacktestResultTabs')

const money = (value: unknown) => Number(value).toFixed(2)

function outcome(extra: Partial<BacktestOutcome> = {}): BacktestOutcome {
  const at = (minute: number) => Date.UTC(2026, 8, 15, 9, minute)
  return {
    ok: true,
    equity: [
      { time: at(0), equity: 100000, drawdown: 0 },
      { time: at(1), equity: 99500, drawdown: -500 },
      { time: at(2), equity: 100800, drawdown: 0 },
    ],
    trades: [
      {
        index: 0,
        side: 'long',
        units: 75,
        openedAt: at(0),
        entryPrice: 100,
        exitPrice: 105,
        netProfit: 5,
      },
      {
        index: 1,
        side: 'short',
        units: 150,
        openedAt: at(1),
        entryPrice: 105,
        isOpen: true,
        netProfit: -2,
      },
    ],
    ...extra,
  } as BacktestOutcome
}

beforeEach(() => localStorage.clear())

describe('BacktestResultTabs', () => {
  it('opens on the equity curve, with drawdown and trades one click away', async () => {
    render(<BacktestResultTabs outcome={outcome()} money={money} />)
    expect(screen.getByRole('tab', { name: 'Equity' })).toHaveAttribute('aria-selected', 'true')
    expect(screen.getByTestId('curve')).toHaveTextContent('equity')

    await userEvent.click(screen.getByRole('tab', { name: 'Drawdown' }))
    expect(screen.getByTestId('curve')).toHaveTextContent('drawdown')

    await userEvent.click(screen.getByRole('tab', { name: 'Trades (2)' }))
    expect(screen.queryByTestId('curve')).toBeNull()
    expect(screen.getByText('Side')).toBeInTheDocument()
    expect(screen.getByText('Qty')).toBeInTheDocument()
    expect(screen.getByText('Time')).toBeInTheDocument()
    expect(screen.getByText('Net')).toBeInTheDocument()
    expect(screen.getByText('Cum.')).toBeInTheDocument()
    expect(screen.queryByText('Entry')).toBeNull()
    expect(screen.queryByText('Exit')).toBeNull()
    expect(screen.getByText('75')).toBeInTheDocument()
    expect(screen.getByText('150')).toBeInTheDocument()
    expect(screen.getAllByText('5.00')).toHaveLength(2) // row 1 net=5.00 and cum=5.00
    expect(screen.getByText('3.00')).toBeInTheDocument() // row 2 cum = 5 + (-2) = 3.00
    expect(screen.getAllByText(/15 Sept?/)).toHaveLength(2)
  })

  it('navigates the chart to the trade timestamp when a trade row is clicked', async () => {
    const onSelectTrade = vi.fn()
    render(<BacktestResultTabs outcome={outcome()} money={money} onSelectTrade={onSelectTrade} />)
    await userEvent.click(screen.getByRole('tab', { name: 'Trades (2)' }))

    const row = screen.getByText('75').closest('tr')!
    await userEvent.click(row)
    expect(onSelectTrade).toHaveBeenCalledWith(Math.floor(Date.UTC(2026, 8, 15, 9, 0) / 1000))
    expect(row.className).toContain('bg-accent/70')

    const secondRow = screen.getByText('150').closest('tr')!
    secondRow.focus()
    await userEvent.keyboard('{Enter}')
    expect(onSelectTrade).toHaveBeenLastCalledWith(
      Math.floor(Date.UTC(2026, 8, 15, 9, 1) / 1000)
    )
  })

  it('remembers the tab last chosen for the next run', async () => {
    const first = render(<BacktestResultTabs outcome={outcome()} money={money} />)
    await userEvent.click(screen.getByRole('tab', { name: 'Drawdown' }))
    first.unmount()

    render(<BacktestResultTabs outcome={outcome()} money={money} />)
    expect(screen.getByRole('tab', { name: 'Drawdown' })).toHaveAttribute('aria-selected', 'true')
  })

  it('says so when there is nothing to draw or list', async () => {
    render(<BacktestResultTabs outcome={outcome({ equity: [], trades: [] })} money={money} />)
    expect(screen.getByText('This run has too few bars to draw an equity curve.')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('tab', { name: 'Trades' }))
    expect(screen.getByText('This run took no trades.')).toBeInTheDocument()
  })

  it('opens a pop-out trades table dialog with filters when Table is clicked', async () => {
    render(<BacktestResultTabs outcome={outcome()} money={money} title="NIFTY · probe" />)
    await userEvent.click(screen.getByRole('button', { name: 'Pop out trades table' }))

    expect(await screen.findByText('NIFTY · probe')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Winners' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Losers' })).toBeInTheDocument()

    await userEvent.click(screen.getByRole('button', { name: 'Winners' }))
    expect(screen.getByText('75')).toBeInTheDocument()
    expect(screen.queryByText('150')).toBeNull()
  })

  it('builds a complete backtest events JSON report with sizing outliers and exports on click', async () => {
    const { buildBacktestEventsReport } = await import('@/lib/trading/backtestExportJson')
    const mixedOutcome = outcome({
      trades: [
        {
          index: 1,
          side: 'long',
          units: 400,
          entryPrice: 120,
          exitPrice: 125,
          openedAt: 1789462800000,
          closedAt: 1789462860000,
          netProfit: 2000,
        },
        {
          index: 2,
          side: 'long',
          units: 400,
          entryPrice: 125,
          exitPrice: 126,
          openedAt: 1789462920000,
          closedAt: 1789462980000,
          netProfit: 400,
        },
        {
          index: 3,
          side: 'long',
          units: 8,
          entryPrice: 3500,
          exitPrice: 3450,
          openedAt: 1789463040000,
          closedAt: 1789463100000,
          netProfit: -400,
        },
      ],
    })

    const report = buildBacktestEventsReport(mixedOutcome, {
      file: 'ema.oscript',
      target: { symbol: 'NIFTY', exchange: 'NFO', interval: '5m' },
      from: '2026-09-01',
      to: '2026-09-15',
      inputs: { fast: 9 },
    })

    expect(report.meta.file).toBe('ema.oscript')
    expect(report.sizingAnalysis.minQty).toBe(8)
    expect(report.sizingAnalysis.maxQty).toBe(400)
    expect(report.sizingAnalysis.mostCommonQty).toBe(400)
    expect(report.sizingAnalysis.anomalousQtyTrades).toHaveLength(1)
    expect(report.sizingAnalysis.anomalousQtyTrades[0]).toMatchObject({
      tradeIndex: 3,
      qty: 8,
      entryPrice: 3500,
      notionalValue: 28000,
    })
    expect(report.events.length).toBeGreaterThanOrEqual(6)

    const createUrl = vi.fn(() => 'blob:mock-url')
    const revokeUrl = vi.fn()
    vi.stubGlobal('URL', { createObjectURL: createUrl, revokeObjectURL: revokeUrl })
    const clickSpy = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {})

    render(
      <BacktestResultTabs
        outcome={mixedOutcome}
        money={money}
        exportContext={{ file: 'ema.oscript' }}
      />
    )
    await userEvent.click(screen.getByRole('button', { name: 'Export backtest JSON' }))
    expect(createUrl).toHaveBeenCalledTimes(1)
    expect(clickSpy).toHaveBeenCalledTimes(1)
    expect(revokeUrl).toHaveBeenCalledWith('blob:mock-url')

    clickSpy.mockRestore()
    vi.unstubAllGlobals()
  })
})

describe('the line over each curve', () => {
  it('says where equity ended and how far it moved, in rupees', () => {
    render(<BacktestResultTabs outcome={outcome()} money={money} />)
    const line = screen.getByText(/Equity ₹1,00,800/).closest('p')
    expect(line?.textContent).toContain('+₹800 (+0.80%)')
    expect(line?.textContent).toContain('from ₹1,00,000 at the start')
  })

  it('names the deepest drawdown, its share and when, in the run zone', async () => {
    const run = outcome({ instrument: { timezone: 'UTC' } } as Partial<BacktestOutcome>)
    render(<BacktestResultTabs outcome={run} money={money} />)
    await userEvent.click(screen.getByRole('tab', { name: 'Drawdown' }))
    const line = screen.getByText(/Deepest drawdown/).closest('p')
    expect(line?.textContent).toContain('-₹500 (-0.50%)')
    expect(line?.textContent).toMatch(/on 15 Sept? 2026, 09:01/)
  })
})
