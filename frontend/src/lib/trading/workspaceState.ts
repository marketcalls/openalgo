import { parseWorkspacePayload, type WorkspacePane } from 'openalgo-charts/workspace'
import { savedInstrument } from './drawingScope'
import { readStoredIndicators } from './indicatorTemplates'

/** Validate before constructing a terminal or touching its preference namespace. */
export function parseTerminalWorkspacePane(input: unknown): WorkspacePane {
  if (!input || typeof input !== 'object' || Array.isArray(input))
    throw new Error('Workspace pane must be a record')
  const identity = Object.getOwnPropertyDescriptor(input, 'id')
  if (!identity || !('value' in identity)) throw new Error('Workspace pane needs a plain ID')
  const id: unknown = identity.value
  const pane = parseWorkspacePayload({
    layout: {
      rows: 1,
      columns: 1,
      slots: [{ paneId: id, row: 0, column: 0, rowSpan: 1, columnSpan: 1 }],
    },
    activePaneId: id,
    panes: [input],
  }).panes[0]
  return pane
}

/**
 * A pane's preference store that can say what it holds. A named workspace's
 * pane keeps its drawings here, one entry per instrument, and the chart setup
 * devices read lists them without a chart to ask.
 */
export type WorkspacePanePreferences = Pick<Storage, 'getItem' | 'setItem'> & { keys(): string[] }

/** Each preparation owns a detached preference map; no browser write is made. */
export function createWorkspacePanePreferences(
  input: WorkspacePane,
  namespace: string
): WorkspacePanePreferences {
  const pane = parseTerminalWorkspacePane(input)
  const grid = pane.chart.grid
  const values = new Map(
    Object.entries({
      symbol: JSON.stringify({ symbol: pane.symbol, exchange: pane.exchange }),
      interval: pane.interval,
      ctype: pane.chartType,
      grid: `${grid?.vertLines === false ? '0' : '1'}${grid?.horzLines === false ? '0' : '1'}`,
      vol: pane.volume ? '1' : '0',
      magnet: pane.magnet === 'off' ? '0' : '1',
      'magnet-mode': pane.magnet,
      stay: pane.stay ? '1' : '0',
      chartsettings: JSON.stringify(pane.settings),
      indicators: JSON.stringify({ version: 2, indicators: pane.chart.indicators ?? [] }),
      draw: JSON.stringify(pane.chart.drawings ?? { version: 2, drawings: [] }),
      alerts: JSON.stringify(pane.chart.alerts ?? { version: 1, alerts: [] }),
      comparisons: JSON.stringify({ mode: pane.comparisonMode, items: pane.comparisons }),
    }).map(([key, value]) => [`${namespace}-${key}`, value])
  )
  return {
    getItem: (key) => values.get(key) ?? null,
    setItem: (key, value) => {
      values.set(key, value)
    },
    keys: () => [...values.keys()],
  }
}

/** A stored JSON value, or null when it is missing or unreadable. */
function storedJson(raw: string | null): unknown {
  if (raw === null) return null
  try {
    return JSON.parse(raw)
  } catch {
    return null
  }
}

/**
 * A pane as its stored preferences describe it: the inverse of
 * `createWorkspacePanePreferences`, read the way the terminal reads them when
 * it builds the pane, with the terminal's defaults for what was never stored.
 *
 * What a chart applies to its engine (the settings blocks, study panes and
 * their weights) is not in the preferences, so this is the setup a pane falls
 * back to when its chart cannot be captured, not a capture. A part that cannot
 * be read costs that part: unreadable studies leave a pane with none rather
 * than no pane. Null when the namespace holds no instrument.
 */
export function paneFromPreferences(
  read: (key: string) => string | null,
  namespace: string,
  id: string
): WorkspacePane | null {
  // The first pane also reads the entries from before panes had their own
  // namespace, as the terminal does.
  const get = (key: string): string | null => {
    const value = read(`${namespace}-${key}`)
    return value !== null || !namespace.endsWith('-p0') ? value : read(`-${key}`)
  }
  const instrument = savedInstrument(get('symbol'))
  if (!instrument?.symbol) return null

  let indicators: WorkspacePane['chart']['indicators'] = []
  try {
    const raw = get('indicators')
    indicators = readStoredIndicators(raw ? JSON.parse(raw) : []).map((study) => ({
      ...study,
      paneIndex: study.paneIndex ?? 0,
    }))
  } catch {
    indicators = []
  }

  const grid = get('grid')
  const chart: WorkspacePane['chart'] = {
    version: 1,
    ...(grid?.length === 2
      ? { grid: { vertLines: grid[0] === '1', horzLines: grid[1] === '1' } }
      : {}),
    indicators,
  }

  const saved = storedJson(get('chartsettings'))
  const settings =
    saved && typeof saved === 'object' && !Array.isArray(saved)
      ? (saved as WorkspacePane['settings'])
      : {}

  const mode = get('magnet-mode')
  const magnet: WorkspacePane['magnet'] =
    mode === 'off' || mode === 'weak' || mode === 'strong'
      ? mode
      : get('magnet') === '1'
        ? 'strong'
        : 'off'

  const compared = storedJson(get('comparisons')) as { items?: unknown; mode?: unknown } | null
  const comparisonMode: WorkspacePane['comparisonMode'] =
    compared?.mode === 'percent' ? 'percent' : 'price'
  const comparisons = Array.isArray(compared?.items)
    ? (compared.items as WorkspacePane['comparisons'])
    : []

  const pane = {
    id,
    symbol: instrument.symbol,
    exchange: instrument.exchange ?? '',
    interval: get('interval') || '5m',
    chartType: get('ctype') || 'candlestick',
    chart,
    settings,
    volume: get('vol') !== '0',
    magnet,
    stay: get('stay') === '1',
    comparisons,
    comparisonMode,
  }
  try {
    return parseTerminalWorkspacePane(pane)
  } catch {
    // A part the library refuses (a comparison or a setting from another
    // build) is dropped before the pane is.
    try {
      return parseTerminalWorkspacePane({ ...pane, settings: {}, comparisons: [] })
    } catch {
      return null
    }
  }
}

export interface WorkspacePaneSupport {
  chartTypes: ReadonlySet<string>
  intervals: ReadonlySet<string>
  indicators: ReadonlySet<string>
}

/** A named layout must never silently substitute another type, interval or study. */
export function validateWorkspacePaneSupport(
  pane: WorkspacePane,
  support: WorkspacePaneSupport
): void {
  if (!support.chartTypes.has(pane.chartType))
    throw new Error(`Unsupported workspace chart type: ${pane.chartType}`)
  if (!support.intervals.has(pane.interval))
    throw new Error(`Unsupported workspace interval: ${pane.interval}`)
  const missing = [
    ...new Set((pane.chart.indicators ?? []).map((study) => study.indicatorId)),
  ].filter((id) => !support.indicators.has(id))
  if (missing.length) throw new Error(`Unavailable workspace studies: ${missing.join(', ')}`)
}
