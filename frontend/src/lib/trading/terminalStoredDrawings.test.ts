/**
 * What a pane holds in its own drawings entries, read from its preference
 * store rather than from the chart.
 *
 * The chart setup a device reads takes each instrument's drawings from where
 * the terminal keeps them, because a capture of the chart is refused while it
 * loads and covers only the instrument on screen. A preset pane keeps them in
 * `localStorage` under its namespace; a named workspace's pane keeps them in
 * its detached map, which never reaches `localStorage`.
 */
import type { WorkspacePane } from 'openalgo-charts/workspace'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { type TerminalCallbacks, type TerminalOptions, TradingTerminal } from './terminal'

const DOC = (price: number) =>
  JSON.stringify({
    version: 2,
    drawings: [
      {
        id: `d${price}`,
        tool: 'horizontal-line',
        paneIndex: 0,
        points: [{ time: 60, price }],
        style: { color: '#2962ff' },
      },
    ],
  })

const terminals: TradingTerminal[] = []
function terminal(extra: Partial<TerminalOptions> = {}) {
  const callbacks: TerminalCallbacks = {
    onReady: vi.fn(),
    onToast: vi.fn(),
    onWsState: vi.fn(),
    onSymbolLoaded: vi.fn(),
    onLtp: vi.fn(),
  }
  const instance = new TradingTerminal({
    apiKey: 'test',
    wsUrl: 'ws://test.invalid',
    container: document.createElement('div'),
    legendEl: document.createElement('div'),
    storageKey: 'oa-trading-p0',
    getTheme: () => ({ mode: 'dark', appMode: 'live' }),
    callbacks,
    ...extra,
  })
  terminals.push(instance)
  return { instance, callbacks }
}

beforeEach(() => localStorage.clear())
afterEach(() => {
  for (const instance of terminals.splice(0)) instance.destroy()
  vi.restoreAllMocks()
})

describe('a pane lists the drawings it stores', () => {
  it("lists each instrument of its own namespace with its text, and nothing of another pane's or the page's", () => {
    localStorage.setItem('oa-trading-p0-draw-scoped', '1')
    localStorage.setItem('oa-trading-p0-draw:NSE:INFY', DOC(1500))
    localStorage.setItem('oa-trading-p0-draw:NSE:M%26M', DOC(3000))
    localStorage.setItem('oa-trading-p0-draw:NSE_INDEX:NIFTY', DOC(26000))
    // Another pane, a pane whose number starts the same, the pre-instrument
    // entry, its marker and page-level keys: none of them are this pane's.
    localStorage.setItem('oa-trading-p1-draw:NSE:TCS', DOC(4100))
    localStorage.setItem('oa-trading-p01-draw:NSE:TCS', DOC(4100))
    localStorage.setItem('oa-trading-p0-draw', DOC(1))
    localStorage.setItem('oa-trading-layout', 'grid4')
    localStorage.setItem('oa-trading-p0-indicators', '{"version":2,"indicators":[]}')
    const { instance } = terminal()

    expect(instance.storedDrawingEntries()).toEqual([
      { instrument: 'NSE:INFY', text: DOC(1500) },
      { instrument: 'NSE:M%26M', text: DOC(3000) },
      { instrument: 'NSE_INDEX:NIFTY', text: DOC(26000) },
    ])
  })

  it('lists an emptied entry, which records that the trader cleared that instrument', () => {
    localStorage.setItem('oa-trading-p0-draw-scoped', '1')
    localStorage.setItem('oa-trading-p0-draw:NSE:SBIN', '{"version":2,"drawings":[]}')
    const { instance } = terminal()
    expect(instance.storedDrawingEntries()).toEqual([
      { instrument: 'NSE:SBIN', text: '{"version":2,"drawings":[]}' },
    ])
  })

  it("lists a named workspace pane's own map and writes nothing to localStorage", () => {
    localStorage.setItem('oa-trading-p0-draw:NSE:INFY', DOC(1500))
    const before = { ...localStorage }
    const pane: WorkspacePane = {
      id: 'p0',
      symbol: 'BHEL',
      exchange: 'NSE',
      interval: '5m',
      chartType: 'candlestick',
      chart: { version: 1, drawings: JSON.parse(DOC(250)) },
      settings: {},
      volume: true,
      magnet: 'off',
      stay: false,
      comparisons: [],
      comparisonMode: 'price',
    }
    const { instance } = terminal({ initialWorkspacePane: pane })

    const entries = instance.storedDrawingEntries()
    expect(entries).toEqual([{ instrument: 'NSE:BHEL', text: expect.any(String) }])
    expect(JSON.parse(entries[0].text)).toEqual(JSON.parse(DOC(250)))
    expect({ ...localStorage }).toEqual(before)
  })

  it('lists nothing for a pane whose persistence is switched off', () => {
    localStorage.setItem('oa-trading-p0-draw:NSE:INFY', DOC(1500))
    const { instance } = terminal({ preferences: null })
    expect(instance.storedDrawingEntries()).toEqual([])
  })

  it('lists nothing when browser storage refuses to be read, and adds no second message', () => {
    const refuse = () => {
      throw new DOMException('blocked', 'SecurityError')
    }
    vi.spyOn(Storage.prototype, 'getItem').mockImplementation(refuse)
    vi.spyOn(Storage.prototype, 'key').mockImplementation(refuse)
    const { instance, callbacks } = terminal()
    const shown = vi.mocked(callbacks.onToast).mock.calls.length
    expect(shown).toBeLessThanOrEqual(1)

    expect(instance.storedDrawingEntries()).toEqual([])
    expect(instance.storedDrawingEntries()).toEqual([])
    expect(callbacks.onToast).toHaveBeenCalledTimes(shown)
  })
})

describe('a pane reads one instrument it stores', () => {
  it("returns one preset pane's entry from localStorage, and null for an instrument it never stored", () => {
    localStorage.setItem('oa-trading-p0-draw:NSE:INFY', DOC(1500))
    localStorage.setItem('oa-trading-p1-draw:NSE:TCS', DOC(4100))
    const { instance } = terminal()
    const read = vi.spyOn(Storage.prototype, 'key')

    expect(instance.storedDrawingEntry('NSE:INFY')).toBe(DOC(1500))
    expect(instance.storedDrawingEntry('NSE:TCS')).toBeNull()
    expect(instance.storedDrawingEntry('')).toBeNull()
    // One read by name: nothing is listed to find it.
    expect(read).not.toHaveBeenCalled()
  })

  it("returns a named workspace pane's entry from its own map, never from localStorage", () => {
    localStorage.setItem('oa-trading-p0-draw:NSE:BHEL', DOC(9))
    const pane: WorkspacePane = {
      id: 'p0',
      symbol: 'BHEL',
      exchange: 'NSE',
      interval: '5m',
      chartType: 'candlestick',
      chart: { version: 1, drawings: JSON.parse(DOC(250)) },
      settings: {},
      volume: true,
      magnet: 'off',
      stay: false,
      comparisons: [],
      comparisonMode: 'price',
    }
    const { instance } = terminal({ initialWorkspacePane: pane })
    expect(JSON.parse(instance.storedDrawingEntry('NSE:BHEL') ?? 'null')).toEqual(
      JSON.parse(DOC(250))
    )
    expect(instance.storedDrawingEntry('NSE:INFY')).toBeNull()
  })

  it('returns null when browser storage refuses to be read', () => {
    vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => {
      throw new DOMException('blocked', 'SecurityError')
    })
    const { instance } = terminal()
    expect(instance.storedDrawingEntry('NSE:INFY')).toBeNull()
  })
})

describe('a capture for the chart setup leaves the drawings out', () => {
  function ready(instance: TradingTerminal) {
    const drawings = JSON.parse(DOC(26100))
    const toJSON = vi.fn(() => drawings)
    Object.assign(instance, {
      chart: {
        getState: () => ({
          version: 2,
          viewport: { from: 10, to: 90 },
          indicators: [],
          drawings,
        }),
        getDataContext: () => ({ symbol: 'INFY', exchange: 'NSE', interval: '5m' }),
        destroy() {},
      },
      sym: { symbol: 'INFY', exchange: 'NSE' },
      interval: '5m',
      draw: { toJSON, magnetMode: () => 'off', destroy() {} },
    })
    return { toJSON, drawings }
  }

  it('has no chart.drawings and never serialises the drawing controller', () => {
    const { instance } = terminal()
    const { toJSON } = ready(instance)
    const pane = instance.captureWorkspacePane('p0', { drawings: false })
    expect(pane.chart).not.toHaveProperty('drawings')
    expect(pane.chart.version).toBe(2)
    expect(toJSON).not.toHaveBeenCalled()
    Object.assign(instance, { chart: null, draw: null })
  })

  it('keeps the drawings on screen for a named workspace save, as before', () => {
    const { instance } = terminal()
    const { toJSON, drawings } = ready(instance)
    const pane = instance.captureWorkspacePane('p0')
    expect(pane.chart.drawings).toEqual(drawings)
    expect(toJSON).toHaveBeenCalledOnce()
    Object.assign(instance, { chart: null, draw: null })
  })
})

describe('the change signal says what changed', () => {
  type Private = {
    lsSet(key: string, value: string): void
    storeDrawings(): void
    saveAlerts(): void
    loadRememberedInstrument(): Promise<void>
  }
  const inside = (instance: TradingTerminal) => instance as unknown as Private

  it('reports a drawing change with its instrument key, and an indicator change with its own', () => {
    const { instance, callbacks } = terminal()
    callbacks.onWorkspaceChange = vi.fn()
    Object.assign(instance, { drawOwner: 'draw:NSE:INFY', drawJson: JSON.parse(DOC(1500)) })
    inside(instance).storeDrawings()
    inside(instance).lsSet('indicators', '{"version":2,"indicators":[]}')
    expect(callbacks.onWorkspaceChange).toHaveBeenNthCalledWith(1, {
      kind: 'stored',
      key: 'draw:NSE:INFY',
    })
    expect(callbacks.onWorkspaceChange).toHaveBeenNthCalledWith(2, {
      kind: 'stored',
      key: 'indicators',
    })
    expect(localStorage.getItem('oa-trading-p0-draw:NSE:INFY')).toBe(DOC(1500))
  })

  it("reports an alert's save as the alerts key, and a setting through its own setter", () => {
    const { instance, callbacks } = terminal()
    callbacks.onWorkspaceChange = vi.fn()
    Object.assign(instance, {
      alerts: { toJSON: () => ({ version: 1, alerts: [{ id: 'a1' }] }), destroy() {} },
    })
    inside(instance).saveAlerts()
    instance.setGrid(false, true)
    expect(callbacks.onWorkspaceChange).toHaveBeenNthCalledWith(1, {
      kind: 'stored',
      key: 'alerts',
    })
    expect(callbacks.onWorkspaceChange).toHaveBeenNthCalledWith(2, { kind: 'stored', key: 'grid' })
    Object.assign(instance, { alerts: null })
  })

  it('reports nothing for an order product, nor for a value written again unchanged', () => {
    const { instance, callbacks } = terminal()
    callbacks.onWorkspaceChange = vi.fn()
    instance.setProduct('MIS')
    instance.setGrid(false, true)
    instance.setGrid(false, true)
    expect(callbacks.onWorkspaceChange).toHaveBeenCalledExactlyOnceWith({
      kind: 'stored',
      key: 'grid',
    })
  })

  it('reports a study pane moved or folded, and an undo, as a layout change', () => {
    const { instance, callbacks } = terminal()
    callbacks.onWorkspaceChange = vi.fn()
    Object.assign(instance, {
      chart: {
        movePane: () => true,
        setPaneCollapsed: () => true,
        primaryPaneIndex: () => 0,
        destroy() {},
      },
    })
    expect(instance.moveStudyPane(1, -1)).toBe(true)
    expect(instance.setStudyPaneCollapsed(1, true)).toBe(true)
    expect(callbacks.onWorkspaceChange).toHaveBeenNthCalledWith(1, { kind: 'layout' })
    expect(callbacks.onWorkspaceChange).toHaveBeenNthCalledWith(2, { kind: 'layout' })
    Object.assign(instance, { chart: null })
  })

  it('reports a history load, with what it wrote while the history was pending', async () => {
    const { instance, callbacks } = terminal()
    callbacks.onWorkspaceChange = vi.fn()
    let write = true
    Object.assign(instance, {
      rest: {},
      chartToolsReady: Promise.resolve(),
      loadSymbolRequest: async () => {
        // A new instrument is written before its history arrives.
        if (write) inside(instance).lsSet('symbol', '{"symbol":"TCS","exchange":"NSE"}')
        return true
      },
    })
    await instance.loadSymbol({ symbol: 'TCS', exchange: 'NSE' })
    expect(callbacks.onWorkspaceChange).toHaveBeenCalledExactlyOnceWith({
      kind: 'loaded',
      keys: ['symbol'],
    })

    // A reload of the same instrument writes nothing new and says only that it loaded.
    write = false
    await instance.loadSymbol({ symbol: 'TCS', exchange: 'NSE' })
    expect(callbacks.onWorkspaceChange).toHaveBeenLastCalledWith({ kind: 'loaded' })
    Object.assign(instance, { rest: null })
  })

  describe('a load the pane starts by itself reports none of what it wrote', () => {
    const BHEL = { symbol: 'BHEL', exchange: 'NSE', name: 'BHARAT HEAVY ELECTRICALS' }
    const BAR = { time: 60, open: 1, high: 2, low: 1, close: 2, volume: 10 }

    /**
     * A pane whose loads run for real against a feed that knows every
     * instrument but an expired one. The chart itself is not drawn: building
     * it is where the drawings are handed over to the instrument, so it
     * writes that instrument's entry here.
     */
    function booting(bars: () => Promise<unknown[]> = async () => [BAR]) {
      const { instance, callbacks } = terminal()
      const onWorkspaceChange = vi.fn()
      callbacks.onWorkspaceChange = onWorkspaceChange
      Object.assign(instance, {
        rest: { getBars: () => bars() },
        chartToolsReady: Promise.resolve(),
        api: async (_path: string, body: { symbol: string; exchange: string }) => ({
          data: { ...body, lotsize: 1, tick_size: 0.05 },
        }),
        search: async (symbol: string, exchange?: string) =>
          symbol === BHEL.symbol && exchange === BHEL.exchange ? [BHEL] : [],
        buildChart: () => inside(instance).lsSet('draw:NSE:BHEL', DOC(250)),
        connectLive: () => {},
        pollBook: () => {},
      })
      return { instance, onWorkspaceChange }
    }
    afterEach(() => {
      for (const instance of terminals) Object.assign(instance, { rest: null })
    })

    it('falls back to the default when the remembered contract is gone, and says only that it loaded', async () => {
      localStorage.setItem(
        'oa-trading-p0-symbol',
        JSON.stringify({ symbol: 'NIFTY27NOV25FUT', exchange: 'NFO' })
      )
      const { instance, onWorkspaceChange } = booting()
      await inside(instance).loadRememberedInstrument()
      expect(localStorage.getItem('oa-trading-p0-symbol')).toBe(
        JSON.stringify({ symbol: 'BHEL', exchange: 'NSE' })
      )
      expect(localStorage.getItem('oa-trading-p0-draw:NSE:BHEL')).toBe(DOC(250))
      expect(onWorkspaceChange).toHaveBeenCalledExactlyOnceWith({ kind: 'loaded' })
    })

    it("loads a new pane's first instrument without reporting it", async () => {
      const { instance, onWorkspaceChange } = booting()
      await inside(instance).loadRememberedInstrument()
      expect(localStorage.getItem('oa-trading-p0-symbol')).toBe(
        JSON.stringify({ symbol: 'BHEL', exchange: 'NSE' })
      )
      expect(onWorkspaceChange).toHaveBeenCalledExactlyOnceWith({ kind: 'loaded' })
    })

    it('still reports a value the trader set while that load was pending', async () => {
      let arrive!: (bars: unknown[]) => void
      const { instance, onWorkspaceChange } = booting(
        () =>
          new Promise((resolve) => {
            arrive = resolve
          })
      )
      const loading = inside(instance).loadRememberedInstrument()
      await vi.waitFor(() => expect(arrive).toBeTypeOf('function'))
      instance.setGrid(false, true)
      arrive([BAR])
      await loading
      expect(onWorkspaceChange).toHaveBeenCalledExactlyOnceWith({ kind: 'loaded', keys: ['grid'] })
    })

    it('still reports the instrument of a load the trader asked for, and what its chart wrote', async () => {
      const { instance, onWorkspaceChange } = booting()
      await instance.loadSymbol(BHEL)
      expect(onWorkspaceChange).toHaveBeenCalledExactlyOnceWith({
        kind: 'loaded',
        keys: ['symbol', 'draw:NSE:BHEL'],
      })
    })
  })
})
