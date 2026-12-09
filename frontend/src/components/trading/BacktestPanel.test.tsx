/**
 * What the backtest panel tells a trader about a run that did not go the whole way.
 *
 * The run itself is replaced here, because what is under test is the panel's
 * reading of an outcome, not the engine. `backtestSession.test.ts` holds the
 * engine to producing these outcomes for real.
 */

import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { BacktestOutcome } from '@/lib/trading/backtestRun'
import { act, cleanup, fireEvent, render, screen } from '@/test/test-utils'
import type { SweepSuiteResult } from '@/lib/trading/backtestSweep'
import { BacktestSweepView } from './BacktestSweepView'

const runBacktest = vi.fn()
vi.mock('@/lib/trading/backtestRun', () => ({
  MAX_BARS: 100000,
  runBacktest: (...args: unknown[]) => runBacktest(...args),
}))

vi.mock('@/lib/trading/openscriptFiles', () => ({
  listScripts: async () => [{ file: 'probe.oscript', mtime: 1, bytes: 1 }],
  readScript: async () => 'version 1\nstrategy("probe")\n',
  kindOf: async () => 'strategy',
  compileSource: async () => ({ ok: false, diagnostics: [] }),
}))

vi.mock('@/hooks/useLivePrice', () => ({
  useLivePrice: () => ({ data: [], isLive: false }),
}))

const saveRunMock = vi.fn(async () => ({ id: 'bt_test_1' }))
const getRunMock = vi.fn(async (id: string) => ({
  id,
  strategyFile: 'archive_probe.oscript',
  strategyName: 'Archive Probe',
  symbol: 'NIFTY08DEC2625650PE',
  underlying: 'NIFTY',
  exchange: 'NFO',
  interval: '5m',
  startDate: '2026-11-01',
  endDate: '2026-12-05',
  currency: 'INR',
  barCount: 500,
  ranMs: 12,
  tradeCount: 2,
  winRate: 0.5,
  netProfit: 1200,
  returnPercent: 0.012,
  maxDrawdown: 300,
  profitFactor: 1.8,
  expectancy: 600,
  grossProfit: 1500,
  grossLoss: -300,
  isFavorite: false,
  notes: '',
  tags: [],
  createdAt: Date.now(),
  summary: { netProfit: 1200, tradeCount: 2, winRate: 0.5 },
  inputs: {},
  declared: { capital: 100000 },
  contract: { currency: 'INR', tickSize: 0.05, lotSize: 1, pointValue: 1, digits: 2 },
  instrument: { timezone: 'Asia/Kolkata' },
  trades: [
    { index: 1, netProfit: 1500, isOpen: false },
    { index: 2, netProfit: -300, isOpen: false },
  ],
  equity: [],
}))
const listRunsMock = vi.fn(async () => ({
  status: 'success',
  runs: [
    {
      id: 'bt_arch_1',
      strategyFile: 'archive_probe.oscript',
      strategyName: 'Archive Probe',
      symbol: 'NIFTY08DEC2625650PE',
      underlying: 'NIFTY',
      exchange: 'NFO',
      interval: '5m',
      startDate: '2026-11-01',
      endDate: '2026-12-05',
      currency: 'INR',
      barCount: 500,
      tradeCount: 2,
      winRate: 0.5,
      netProfit: 1200,
      returnPercent: 0.012,
      maxDrawdown: 300,
      profitFactor: 1.8,
      isFavorite: false,
      tags: [],
      createdAt: Date.now(),
    },
  ],
  total: 1,
  aggregates: {
    totalRuns: 1,
    profitableRuns: 1,
    losingRuns: 0,
    breakevenRuns: 0,
    totalNetProfit: 1200,
    avgNetProfit: 1200,
    avgReturnPercent: 0.012,
    avgWinRate: 0.5,
    totalTrades: 2,
    bestRun: null,
    worstRun: null,
  },
  facets: { strategies: ['archive_probe.oscript'], symbols: ['NIFTY08DEC2625650PE'], underlyings: ['NIFTY'], intervals: ['5m'], exchanges: ['NFO'] },
}))
vi.mock('@/api/backtestArchive', () => ({
  backtestArchiveApi: {
    saveRun: (...args: unknown[]) => saveRunMock(...args),
    listRuns: (...args: unknown[]) => listRunsMock(...args),
    getRun: (...args: unknown[]) => getRunMock(...(args as [string])),
    updateRun: vi.fn(),
    deleteRun: vi.fn(),
    clearRuns: vi.fn(),
  },
}))

// A canvas chart, which has nothing to say about either of these.
vi.mock('./BacktestChart', async (importOriginal) => ({
  ...(await importOriginal<typeof import('./BacktestChart')>()),
  BacktestChart: () => null,
}))

const { BacktestPanel } = await import('./BacktestPanel')

/** A run that reached bar 18 of 85 and was stopped there by a refused entry. */
function stoppedRun(extra: Partial<BacktestOutcome> = {}): BacktestOutcome {
  return {
    ok: true,
    summary: { netProfit: 0, returnPercent: 0, tradeCount: 1, openTradeCount: 1 },
    trades: [],
    equity: [],
    markers: [],
    barCount: 85,
    ranMs: 3,
    contract: {
      currency: 'INR',
      symbol: 'AAA',
      exchange: 'XX',
      tickSize: 0.05,
      lotSize: 1,
      pointValue: 1,
      digits: 2,
      usedFallback: false,
    },
    instrument: {
      interval: '30m',
      timezone: 'UTC',
      session: { start: '09:00', end: '17:30', days: [1, 2, 3, 4, 5] },
      hasVolume: true,
    },
    stopped: {
      code: 'OS7008',
      title: 'The entry was refused by pyramiding',
      fix: 'Raise pyramiding in the declaration, or test pos.size before entering again.',
      line: 4,
      column: 5,
      barIndex: 17,
      barTime: Date.UTC(2026, 8, 15, 9, 0),
    },
    ...extra,
  }
}

function openPanel() {
  render(
    <BacktestPanel
      apiKey="key"
      getChartContext={() => ({ symbol: 'AAA', exchange: 'XX', interval: '30m' })}
    />
  )
}

describe('a run the script stopped part way', () => {
  it('says where it stopped, why, and what to do about it', async () => {
    // THE SILENT STOP. The record said which order was refused and on which
    // bar, and the panel showed a report of fewer trades with no word about
    // it, which reads as a strategy that found little to do.
    runBacktest.mockResolvedValue(stoppedRun())

    openPanel()

    const heading = await screen.findByText(/This run stopped on bar 18 of 85/)
    // The bar's own time, in the zone the run read its clock in.
    expect(heading.textContent).toMatch(/09:00/)
    expect(heading.textContent).toMatch(/2026/)
    expect(
      screen.getByText(
        'The entry was refused by pyramiding. Raise pyramiding in the declaration, or test pos.size before entering again.'
      )
    ).toBeInTheDocument()
    expect(screen.getByText('4:5 OS7008')).toBeInTheDocument()
    expect(screen.getByText(/are of the run up to that bar/)).toBeInTheDocument()
  })
})

describe('a run with no trading hours', () => {
  it('says the session was empty, and only when it was', async () => {
    // A session strategy with no hours to read never trades, and its report is
    // indistinguishable from one that found nothing to do.
    runBacktest.mockResolvedValue(
      stoppedRun({ stopped: undefined, instrument: { interval: '30m' } })
    )
    openPanel()
    expect(await screen.findByText(/No trading hours were available/)).toBeInTheDocument()
    cleanup()

    runBacktest.mockResolvedValue(stoppedRun({ stopped: undefined }))
    openPanel()
    await screen.findByText(/85 bars/)
    expect(screen.queryByText(/No trading hours were available/)).not.toBeInTheDocument()
    expect(screen.queryByText(/This run stopped/)).not.toBeInTheDocument()
  })
})

describe('the marks a run puts on the chart', () => {
  beforeEach(() => localStorage.clear())

  function markedRun(): BacktestOutcome {
    return stoppedRun({
      stopped: undefined,
      markers: [{ time: Date.UTC(2026, 8, 15, 9, 0), kind: 'entry', side: 'buy', units: 1, price: 100 }],
    } as Partial<BacktestOutcome>)
  }

  function openWithMarks(onMarkChart: ReturnType<typeof vi.fn>) {
    return render(
      <BacktestPanel
        apiKey="key"
        getChartContext={() => ({ symbol: 'AAA', exchange: 'XX', interval: '30m' })}
        onMarkChart={onMarkChart}
      />
    )
  }

  it('ties the marks to the strategy, and clears them from the button', async () => {
    runBacktest.mockResolvedValue(markedRun())
    const onMarkChart = vi.fn(() => true)
    openWithMarks(onMarkChart)

    const clear = await screen.findByRole('button', { name: /Clear marks/ })
    const [marks, owner] = onMarkChart.mock.calls[0] as unknown as [unknown[], { file: string }]
    expect(marks.length).toBeGreaterThan(0)
    expect(owner.file).toBe('probe.oscript')

    await act(async () => clear.click())
    expect(onMarkChart).toHaveBeenLastCalledWith([])
    expect(screen.queryByRole('button', { name: /Clear marks/ })).toBeNull()
  })

  it('stops counting the marks once removing the strategy took them down', async () => {
    runBacktest.mockResolvedValue(markedRun())
    const onMarkChart = vi.fn(() => true)
    openWithMarks(onMarkChart)
    await screen.findByRole('button', { name: /Clear marks/ })

    const [, owner] = onMarkChart.mock.calls[0] as unknown as [unknown[], { onCleared(): void }]
    await act(async () => owner.onCleared())
    expect(screen.queryByText(/fills marked on the chart/)).toBeNull()
  })

  it('shows the count on the button beside Run backtest', async () => {
    runBacktest.mockResolvedValue(markedRun())
    openWithMarks(vi.fn(() => true))
    expect(await screen.findByRole('button', { name: 'Clear marks (1)' })).toBeInTheDocument()
  })

  it('draws nothing on the chart with the switch off, and remembers it', async () => {
    runBacktest.mockResolvedValue(markedRun())
    const onMarkChart = vi.fn(() => true)
    const first = openWithMarks(onMarkChart)
    await screen.findByRole('button', { name: /Clear marks/ })

    const toggle = screen.getByRole('checkbox', { name: 'Show trades on chart' })
    await act(async () => toggle.click())
    expect(onMarkChart).toHaveBeenLastCalledWith([])
    expect(screen.queryByRole('button', { name: /Clear marks/ })).toBeNull()
    first.unmount()

    // The next panel, and its automatic run, keep the chart clean.
    onMarkChart.mockClear()
    openWithMarks(onMarkChart)
    expect(await screen.findByRole('checkbox', { name: 'Show trades on chart' })).not.toBeChecked()
    await screen.findByText(/bars, /)
    expect(onMarkChart.mock.calls.every(([marks]) => (marks as unknown[]).length === 0)).toBe(true)
  })

  it('puts the marks back when the switch is turned on, without running again', async () => {
    localStorage.setItem('trading.panel.backtest.marks', 'off')
    runBacktest.mockResolvedValue(markedRun())
    const onMarkChart = vi.fn(() => true)
    openWithMarks(onMarkChart)
    await screen.findByText(/bars, /)
    const runs = runBacktest.mock.calls.length

    await act(async () => screen.getByRole('checkbox', { name: 'Show trades on chart' }).click())
    const [marks] = onMarkChart.mock.calls.at(-1) as unknown as [unknown[]]
    expect(marks.length).toBe(1)
    expect(runBacktest.mock.calls.length).toBe(runs)
    expect(await screen.findByRole('button', { name: 'Clear marks (1)' })).toBeInTheDocument()
  })

  it('takes its marks off the chart when the panel closes', async () => {
    runBacktest.mockResolvedValue(markedRun())
    const onMarkChart = vi.fn(() => true)
    const view = openWithMarks(onMarkChart)
    await screen.findByRole('button', { name: /Clear marks/ })

    view.unmount()
    expect(onMarkChart).toHaveBeenLastCalledWith([])
  })
})

describe('remembering strategy inputs', () => {
  it('saves and restores edited strategy settings across panel remounts', async () => {
    localStorage.clear()
    runBacktest.mockResolvedValue({
      ...stoppedRun({ stopped: undefined }),
      program: {
        kind: 'strategy',
        inputs: [{ key: 'fast', label: 'Fast length', type: 'int', default: 9, min: 1 }],
      },
    })

    const first = render(
      <BacktestPanel
        apiKey="key"
        getChartContext={() => ({ symbol: 'AAA', exchange: 'XX', interval: '30m' })}
      />
    )
    const input = (await screen.findByLabelText(/Fast length/)) as HTMLInputElement
    expect(screen.getByRole('checkbox', { name: 'Save last settings' })).toBeChecked()

    await act(async () => {
      const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!
      setter.call(input, '21')
      input.dispatchEvent(new Event('input', { bubbles: true }))
      input.dispatchEvent(new Event('change', { bubbles: true }))
    })
    expect(JSON.parse(localStorage.getItem('trading.panel.backtest.inputs') || '{}')).toEqual({
      'probe.oscript': { fast: '21' },
    })
    first.unmount()

    render(
      <BacktestPanel
        apiKey="key"
        getChartContext={() => ({ symbol: 'AAA', exchange: 'XX', interval: '30m' })}
      />
    )
    const restored = (await screen.findByLabelText(/Fast length/)) as HTMLInputElement
    expect(restored.value).toBe('21')
  })
})

describe('pop-out workspace & archive auto-save', () => {
  it('auto-saves completed runs and pops out a workspace containing the Backtest Archive', async () => {
    localStorage.clear()
    saveRunMock.mockClear()
    listRunsMock.mockClear()
    runBacktest.mockResolvedValue(stoppedRun({ stopped: undefined }))

    render(
      <BacktestPanel
        apiKey="key"
        getChartContext={() => ({ symbol: 'NIFTY08DEC2625650PE', exchange: 'NFO', interval: '1m' })}
      />
    )

    await screen.findByText(/bars, /)
    expect(saveRunMock).toHaveBeenCalledTimes(1)

    await act(async () => {
      screen.getByRole('button', { name: 'Pop out backtest panel' }).click()
    })
    expect(await screen.findByText(/Backtest Workspace/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Current Backtest' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Stress Test' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Backtest Archive' })).toBeInTheDocument()

    await act(async () => {
      screen.getByRole('button', { name: 'Stress Test' }).click()
    })
    expect(await screen.findByText(/Strategy Stress Testing/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /Run Stress Suite/ })).toBeInTheDocument()

    await act(async () => {
      screen.getByRole('button', { name: 'Backtest Archive' }).click()
    })
    expect(listRunsMock).toHaveBeenCalled()
    expect(await screen.findByRole('group', { name: 'Filter by profit or loss' })).toBeInTheDocument()

    await act(async () => {
      screen.getByRole('button', { name: 'Dock' }).click()
    })
    expect(screen.queryByText(/Backtest Workspace/)).toBeNull()

    await act(async () => {
      screen.getByRole('button', { name: 'Open stress testing' }).click()
    })
    expect(await screen.findByText(/Strategy Stress Testing/)).toBeInTheDocument()
  })

  it('shows instant Monte Carlo and outlier dependency cards when completed trades exist', async () => {
    localStorage.clear()
    runBacktest.mockResolvedValue(
      stoppedRun({
        stopped: undefined,
        trades: [
          { index: 1, netProfit: 4500, isOpen: false },
          { index: 2, netProfit: 320, isOpen: false },
          { index: 3, netProfit: -180, isOpen: false },
          { index: 4, netProfit: 410, isOpen: false },
          { index: 5, netProfit: -150, isOpen: false },
        ],
      })
    )

    render(
      <BacktestPanel
        apiKey="key"
        getChartContext={() => ({ symbol: 'NIFTY08DEC2625650PE', exchange: 'NFO', interval: '1m' })}
      />
    )
    await screen.findByText(/bars, /)

    await act(async () => {
      screen.getByRole('button', { name: 'Open stress testing' }).click()
    })
    expect(await screen.findByText(/Monte Carlo Distribution/)).toBeInTheDocument()
    expect(screen.getByText(/Outlier Dependency/)).toBeInTheDocument()
    expect(screen.getByText('Drop Best 1 Trade')).toBeInTheDocument()
    expect(screen.getByText('Bootstrap P5 Net P&L')).toBeInTheDocument()
  })

  it('shows Parameter Sweep & Heatmap checklist when declarations exist', async () => {
    localStorage.clear()
    runBacktest.mockResolvedValue({
      ...stoppedRun({ stopped: undefined }),
      program: {
        kind: 'strategy',
        inputs: [
          { key: 'fast', label: 'Fast EMA', kind: 'number', default: ['n', 5], min: 2, max: 20, step: 1, group: 'MA' },
          { key: 'slow', label: 'Slow EMA', kind: 'number', default: ['n', 15], min: 5, max: 50, step: 5, group: 'MA' },
        ],
      },
    })

    render(
      <BacktestPanel
        apiKey="key"
        getChartContext={() => ({ symbol: 'NIFTY08DEC2625650PE', exchange: 'NFO', interval: '1m' })}
      />
    )
    await screen.findByText(/bars, /)

    await act(async () => {
      screen.getByRole('button', { name: 'Open stress testing' }).click()
    })
    await act(async () => {
      screen.getByRole('button', { name: 'Parameter Sweep & Heatmap' }).click()
    })

    expect(await screen.findByText(/Parameter Checklist & Ranges/)).toBeInTheDocument()
    expect(screen.getByLabelText('Fast EMA')).toBeChecked()
    expect(screen.getByLabelText('Slow EMA')).toBeChecked()
    expect(screen.getByText(/25 combinations/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /Run Sweep \(25\)/ })).toBeInTheDocument()
    expect(screen.getByLabelText('Stress test strategy')).toBeInTheDocument()
    expect(screen.getByLabelText('Stress test symbol')).toHaveValue('NIFTY08DEC2625650PE')
  })

  it('supports Archive row checklist actions and loading an archived run into Stress Test', async () => {
    localStorage.clear()
    getRunMock.mockClear()
    runBacktest.mockResolvedValue(stoppedRun({ stopped: undefined }))

    render(
      <BacktestPanel
        apiKey="key"
        getChartContext={() => ({ symbol: 'RELIANCE', exchange: 'NSE', interval: '1m' })}
      />
    )
    await screen.findByText(/bars, /)

    await act(async () => {
      screen.getByRole('button', { name: 'Open backtest archive' }).click()
    })
    const checkbox = await screen.findByLabelText(/Select NIFTY08DEC2625650PE archive_probe\.oscript/)
    await act(async () => {
      checkbox.click()
    })
    expect(await screen.findByText(/1 checked:/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Pin' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Export' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Delete' })).toBeInTheDocument()

    await act(async () => {
      screen.getByRole('button', { name: 'Open in Stress Test' }).click()
    })
    expect(getRunMock).toHaveBeenCalledWith('bt_arch_1')
    expect(await screen.findByText('Archive Run')).toBeInTheDocument()
    expect(await screen.findByText(/Monte Carlo Distribution/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Stress & Sweep Archive' })).toBeInTheDocument()
  })

  it('updates 2D heatmap table cells when filter sliders change and exposes Threads selector', async () => {
    localStorage.clear()
    const seededSweep: SweepSuiteResult = {
      ok: true,
      strategyFile: 'probe.oscript',
      symbol: 'NIFTY',
      exchange: 'NFO',
      interval: '5m',
      currency: 'INR',
      barCount: 500,
      axes: [
        { key: 'fast', label: 'Fast', values: [5, 10] },
        { key: 'slow', label: 'Slow', values: [20, 30] },
      ],
      runs: [
        {
          id: 'fast=5|slow=20',
          values: { fast: 5, slow: 20 },
          ok: true,
          netProfit: 1200,
          profitFactor: 1.8,
          winRatePct: 60,
          maxDrawdown: 300,
          returnToDrawdown: 4,
          totalLotsTraded: 40,
          avgWin: 310,
          avgLoss: -140,
          tradeCount: 20,
          ranMs: 5,
        },
        {
          id: 'fast=10|slow=20',
          values: { fast: 10, slow: 20 },
          ok: true,
          netProfit: -400,
          profitFactor: 0.7,
          winRatePct: 35,
          maxDrawdown: 900,
          returnToDrawdown: -0.44,
          totalLotsTraded: 12,
          avgWin: 120,
          avgLoss: -260,
          tradeCount: 5,
          ranMs: 5,
        },
        {
          id: 'fast=5|slow=30',
          values: { fast: 5, slow: 30 },
          ok: true,
          netProfit: 2500,
          profitFactor: 2.2,
          winRatePct: 65,
          maxDrawdown: 200,
          returnToDrawdown: 12.5,
          totalLotsTraded: 50,
          avgWin: 420,
          avgLoss: -110,
          tradeCount: 25,
          ranMs: 5,
        },
        {
          id: 'fast=10|slow=30',
          values: { fast: 10, slow: 30 },
          ok: true,
          netProfit: 600,
          profitFactor: 1.3,
          winRatePct: 50,
          maxDrawdown: 500,
          returnToDrawdown: 1.2,
          totalLotsTraded: 16,
          avgWin: 210,
          avgLoss: -130,
          tradeCount: 8,
          ranMs: 5,
        },
      ],
    }

    const onApplyInputs = vi.fn()

    render(
      <BacktestSweepView
        file="probe.oscript"
        target={{ symbol: 'NIFTY', exchange: 'NFO', interval: '5m' }}
        from="2026-01-01"
        to="2026-02-01"
        apiKey="key"
        declarations={[
          { key: 'fast', label: 'Fast', kind: 'number', default: ['n', 5], min: 1, max: 20, step: 5 },
          { key: 'slow', label: 'Slow', kind: 'number', default: ['n', 20], min: 10, max: 40, step: 10 },
        ]}
        edited={{ fast: '5', slow: '20' }}
        baseInputs={{ fast: 5, slow: 20 }}
        currency="INR"
        runningBacktest={false}
        seededSweep={seededSweep}
        onApplyInputs={onApplyInputs}
      />
    )

    expect(screen.getByLabelText('Sweep worker threads')).toBeInTheDocument()
    const table = screen.getByLabelText('2D parameter heatmap')
    expect(table.textContent).toContain('+₹1,200')
    expect(table.textContent).toContain('-₹400')
    expect(table.textContent).toContain('+₹2,500')
    expect(table.textContent).toContain('+₹600')

    expect(screen.queryByLabelText('Specific backtests table')).toBeNull()
    await act(async () => {
      screen.getByLabelText('Toggle backtests side panel').click()
    })

    const sideTable = screen.getByLabelText('Specific backtests performance table')
    expect(sideTable.textContent).toContain('Lots')
    expect(sideTable.textContent).toContain('Trades')
    expect(sideTable.textContent).toContain('Net P&L')
    expect(sideTable.textContent).toContain('Max DD')
    expect(sideTable.textContent).toContain('Avg Win')
    expect(sideTable.textContent).toContain('Avg Loss')
    expect(sideTable.textContent).toContain('+₹420')
    expect(sideTable.textContent).toContain('-₹260')

    // Raising Minimum trades filter removes runs with < 15 trades from both 2D table & side table
    fireEvent.change(screen.getByLabelText('Minimum trades filter'), { target: { value: '15' } })
    expect(screen.getByText('Showing 2 / 4')).toBeInTheDocument()
    expect(table.textContent).toContain('+₹1,200')
    expect(table.textContent).toContain('+₹2,500')
    expect(table.textContent).not.toContain('-₹400')
    expect(table.textContent).not.toContain('+₹600')
    expect(sideTable.textContent).not.toContain('-₹260')

    // Tightening Top % keeps only the top-ranked cell in the 2D table
    fireEvent.change(screen.getByLabelText('Keep top percent'), { target: { value: '50' } })
    expect(screen.getByText('Showing 1 / 4')).toBeInTheDocument()
    expect(table.textContent).toContain('+₹2,500')
    expect(table.textContent).not.toContain('+₹1,200')

    // Clicking Chart ↗ on a row in the side panel redirects with parameters to open on chart
    await act(async () => {
      screen.getByLabelText('Open backtest fast=5|slow=30 on chart').click()
    })
    expect(onApplyInputs).toHaveBeenCalledWith({ fast: '5', slow: '30' }, true, true)

    // Double-clicking a row opens in a new window when no in-page override blocks it
    const openSpy = vi.spyOn(window, 'open').mockImplementation(() => null)
    const rowEl = sideTable.querySelector('[data-run-id="fast=5|slow=30"]')
    expect(rowEl).not.toBeNull()
    fireEvent.doubleClick(rowEl!)
    expect(onApplyInputs).toHaveBeenCalledTimes(2)
    openSpy.mockRestore()

    // Collapsing and re-expanding the side panel
    await act(async () => {
      screen.getByLabelText('Collapse backtests side panel').click()
    })
    expect(screen.queryByLabelText('Specific backtests table')).toBeNull()
    await act(async () => {
      screen.getByLabelText('Toggle backtests side panel').click()
    })
    expect(screen.getByLabelText('Specific backtests table')).toBeInTheDocument()
  })

  it('opens searchable symbol dropdown on focus/typing in Stress Test and labels Historify rows', async () => {
    localStorage.clear()
    runBacktest.mockResolvedValue(stoppedRun({ stopped: undefined }))
    const fetchSpy = vi.spyOn(globalThis, 'fetch').mockImplementation(async (input) => {
      const url = typeof input === 'string' ? input : input instanceof Request ? input.url : String(input)
      if (url.includes('/historify/api/search-suggestions')) {
        return new Response(
          JSON.stringify({
            status: 'success',
            data: {
              historify: [
                { symbol: 'BANKNIFTY08DEC2652000CE', exchange: 'NFO', in_historify: true },
              ],
              atm_options: [
                { symbol: 'NIFTY08DEC2625650CE', exchange: 'NFO', in_historify: false },
              ],
            },
          }),
          { status: 200, headers: { 'Content-Type': 'application/json' } }
        )
      }
      return new Response(JSON.stringify({ status: 'success', data: [] }), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      })
    })

    try {
      render(
        <BacktestPanel
          apiKey="key"
          getChartContext={() => ({ symbol: 'NIFTY', exchange: 'NSE_INDEX', interval: '1m' })}
        />
      )
      await screen.findByText(/bars, /)

      await act(async () => {
        screen.getByRole('button', { name: 'Open stress testing' }).click()
      })

      const symInput = screen.getByLabelText('Stress test symbol')
      fireEvent.focus(symInput)

      const optionBtn = await screen.findByRole('button', { name: /BANKNIFTY08DEC2652000CE/ })
      expect(optionBtn.textContent).toContain('NFO · Historify')

      await act(async () => {
        optionBtn.click()
      })
      expect(screen.getByLabelText('Stress test symbol')).toHaveValue('BANKNIFTY08DEC2652000CE')
      expect(screen.getByLabelText('Stress test exchange')).toHaveValue('NFO')
    } finally {
      fetchSpy.mockRestore()
    }
  })
})
