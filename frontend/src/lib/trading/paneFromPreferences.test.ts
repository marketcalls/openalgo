/**
 * A pane the chart cannot capture still has a setup: the preferences it
 * stores, or the document its grid was opened from.
 *
 * The chart setup a device reads is built per pane, so one pane that is
 * loading, has failed history or is replaying never blocks the others. These
 * pin the two fallbacks that make that possible: reading a pane back from its
 * stored preferences (the inverse of the map a named workspace opens on), and
 * a prepared grid capturing what it can and keeping its document's pane for
 * the rest.
 */
import type { WorkspacePane, WorkspacePayload } from 'openalgo-charts/workspace'
import { describe, expect, it, vi } from 'vitest'
import { LAYOUTS } from '@/lib/chart/layouts'
import { PreparedChartGrid } from './preparedGrid'
import type { TradingTerminal } from './terminal'
import { capturePresetWorkspace } from './workspaceGrid'
import {
  createWorkspacePanePreferences,
  paneFromPreferences,
  parseTerminalWorkspacePane,
} from './workspaceState'

const STUDIED: WorkspacePane = {
  id: 'p3',
  symbol: 'M&M',
  exchange: 'NSE',
  interval: '15m',
  chartType: 'heikin-ashi',
  chart: {
    version: 1,
    grid: { vertLines: false, horzLines: true },
    indicators: [
      {
        indicatorId: 'ema',
        instanceId: 'i1',
        settings: { length: 20 },
        paneIndex: 0,
        visible: true,
      },
      {
        indicatorId: 'openscript:rsi_div',
        instanceId: 'i2',
        settings: { length: 14 },
        paneIndex: 1,
        visible: false,
      },
    ],
  },
  settings: { 'canvas.grid.vertLines': false, 'scales.mode': 'logarithmic' },
  volume: false,
  magnet: 'strong',
  stay: true,
  comparisons: [{ id: 'c1', symbol: 'TCS', exchange: 'NSE', color: '#ff9800', visible: true }],
  comparisonMode: 'percent',
}

describe('a pane read back from its stored preferences', () => {
  it('round-trips the map a named workspace opens on', () => {
    const map = createWorkspacePanePreferences(STUDIED, 'oa-trading-p3')
    expect(paneFromPreferences((key) => map.getItem(key), 'oa-trading-p3', 'p3')).toEqual(
      parseTerminalWorkspacePane(STUDIED)
    )
  })

  it('lists every key the map holds, including entries the terminal writes later', () => {
    const map = createWorkspacePanePreferences(STUDIED, 'oa-trading-p3')
    map.setItem('oa-trading-p3-draw:NSE:M%26M', '{"version":2,"drawings":[]}')
    const keys = map.keys()
    expect(keys).toContain('oa-trading-p3-symbol')
    expect(keys).toContain('oa-trading-p3-indicators')
    expect(keys).toContain('oa-trading-p3-draw:NSE:M%26M')
    expect(keys.every((key) => key.startsWith('oa-trading-p3-'))).toBe(true)
  })

  it('reads what the terminal wrote to localStorage, with its defaults for what it never wrote', () => {
    const store = new Map([
      ['oa-trading-p1-symbol', JSON.stringify({ symbol: 'INFY', exchange: 'NSE' })],
      ['oa-trading-p1-magnet', '1'],
      ['oa-trading-p1-indicators', JSON.stringify({ version: 2, indicators: [] })],
    ])
    expect(paneFromPreferences((key) => store.get(key) ?? null, 'oa-trading-p1', 'p1')).toEqual(
      parseTerminalWorkspacePane({
        id: 'p1',
        symbol: 'INFY',
        exchange: 'NSE',
        interval: '5m',
        chartType: 'candlestick',
        chart: { version: 1, indicators: [] },
        settings: {},
        volume: true,
        // An old save with the magnet on and no mode is the strong magnet,
        // as the terminal reads it.
        magnet: 'strong',
        stay: false,
        comparisons: [],
        comparisonMode: 'price',
      })
    )
  })

  it("reads the first pane's entries from before panes had their own namespace", () => {
    const store = new Map([['-symbol', JSON.stringify({ symbol: 'SBIN', exchange: 'NSE' })]])
    expect(
      paneFromPreferences((key) => store.get(key) ?? null, 'oa-trading-p0', 'p0')?.symbol
    ).toBe('SBIN')
    expect(paneFromPreferences((key) => store.get(key) ?? null, 'oa-trading-p1', 'p1')).toBeNull()
  })

  it('costs only the studies when the stored list cannot be read', () => {
    const store = new Map([
      ['oa-trading-p0-symbol', JSON.stringify({ symbol: 'INFY', exchange: 'NSE' })],
      ['oa-trading-p0-indicators', '{not json'],
      ['oa-trading-p0-chartsettings', '[1,2]'],
    ])
    const pane = paneFromPreferences((key) => store.get(key) ?? null, 'oa-trading-p0', 'p0')
    expect(pane?.chart.indicators ?? []).toEqual([])
    expect(pane?.settings).toEqual({})
  })

  it('is nothing for a namespace that holds no symbol', () => {
    expect(paneFromPreferences(() => null, 'oa-trading-p0', 'p0')).toBeNull()
    expect(paneFromPreferences(() => '{"symbol":5}', 'oa-trading-p0', 'p0')).toBeNull()
  })
})

describe('a prepared grid captures each pane on its own', () => {
  const SYNC = { crosshair: true, viewport: false, symbol: false, interval: true }
  const pane = (id: string, symbol: string): WorkspacePane => ({
    ...parseTerminalWorkspacePane({ ...STUDIED, id }),
    symbol,
  })
  function grid(): PreparedChartGrid {
    return new PreparedChartGrid(
      capturePresetWorkspace(
        LAYOUTS[1],
        [pane('left', 'BHEL'), pane('right', 'SBIN')],
        'left',
        SYNC
      )
    )
  }
  const terminal = (capture: (id: string) => WorkspacePane) =>
    ({
      setWorkspaceTransitionLocked: vi.fn(),
      setArmed: vi.fn(),
      destroy: vi.fn(),
      captureWorkspacePane: vi.fn(capture),
    }) as unknown as TradingTerminal

  it("keeps a failing pane's document pane and captures the others", () => {
    const owner = grid()
    owner.register(
      'left',
      terminal((id) => pane(id, 'INFY'))
    )
    owner.register(
      'right',
      terminal(() => {
        throw new Error('Chart history is loading or unavailable')
      })
    )
    owner.setWeights({ columns: [2, 1], rows: [1] })

    const { payload, failed } = owner.captureEach('right', SYNC)
    expect(failed).toEqual(['right'])
    expect(payload.panes.map((item) => [item.id, item.symbol])).toEqual([
      ['left', 'INFY'],
      ['right', 'SBIN'],
    ])
    expect(payload.activePaneId).toBe('right')
    expect(payload.sync).toEqual(SYNC)
    expect(payload.layout.columnWeights).toEqual([2, 1])
    owner.destroy()
  })

  it('keeps the document pane for a pane whose chart is not built yet', () => {
    const owner = grid()
    owner.register(
      'left',
      terminal((id) => pane(id, 'INFY'))
    )
    const { payload, failed }: { payload: WorkspacePayload; failed: string[] } = owner.captureEach(
      'left',
      SYNC
    )
    expect(failed).toEqual(['right'])
    expect(payload.panes[1].symbol).toBe('SBIN')
    owner.destroy()
  })

  it('refuses once the grid has closed', () => {
    const owner = grid()
    owner.destroy()
    expect(() => owner.captureEach('left', SYNC)).toThrow('closed')
  })
})
