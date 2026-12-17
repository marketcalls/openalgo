/**
 * The data views the parity page draws twice: once by the dashboard library
 * with its own default theme, and once as OpenAlgo's data view card, from the
 * same `data_view` frame.
 */

export interface DashboardCase {
  name: string
  title: string
  /** Whether the view paints marks in the library's palette. */
  marked: boolean
  frame: Record<string, unknown>
}

const POSITIONS = {
  columns: [
    { key: 'symbol', label: 'Symbol', kind: 'text', format: 'number' },
    { key: 'qty', label: 'Qty', kind: 'number', format: 'count' },
    { key: 'pnl', label: 'P&L', kind: 'number', format: 'money' },
  ],
  rows: [
    ['RELIANCE', 250, 48250.5],
    ['HDFCBANK', 400, -12340],
    ['INFY', 150, 9875.25],
    ['TCS', 60, -4520.75],
    ['SBIN', 900, 31210],
  ],
  dropped: 0,
}

const frame = (view: string, chart: Record<string, unknown> | null) => ({
  view,
  shape: 'auto',
  asked: 'auto',
  reason: null,
  chart,
  table: POSITIONS,
  sources: [{ label: 'r1-pos', tool: 'get_positions', name: 'positions' }],
})

export const DASHBOARD_CASES: readonly DashboardCase[] = [
  {
    name: 'donut',
    marked: true,
    title: 'Who holds RELIANCE',
    frame: frame('donut', {
      labels: ['Promoters', 'FIIs', 'DIIs', 'Public'],
      values: [50.3, 22.1, 16.4, 11.2],
      total: 100,
      value_label: 'Holding',
      format: 'percent',
    }),
  },
  {
    name: 'leaderboard',
    marked: true,
    title: 'P&L by position',
    frame: frame('rank_bars', {
      labels: ['RELIANCE', 'SBIN', 'INFY', 'TCS', 'HDFCBANK'],
      values: [48250.5, 31210, 9875.25, -4520.75, -12340],
      value_label: 'P&L',
      format: 'money',
    }),
  },
  {
    name: 'timeseries',
    marked: true,
    title: 'NIFTY and BANKNIFTY',
    frame: frame('lines', {
      labels: ['01 Dec', '02 Dec', '03 Dec', '04 Dec', '05 Dec', '08 Dec'],
      series: [
        { name: 'NIFTY', values: [100, 100.8, 101.4, 100.9, 102.2, 102.9] },
        { name: 'BANKNIFTY', values: [100, 99.6, 100.7, 101.8, 101.1, 103.4] },
      ],
      rebased: true,
      indexed_at: '01 Dec',
      format: 'number',
    }),
  },
  { name: 'table', title: 'Open positions', marked: false, frame: frame('table', null) },
  {
    name: 'stat',
    marked: false,
    title: 'Funds',
    frame: frame('hero', { value: 245310.75, value_label: 'Available cash', format: 'money' }),
  },
]
