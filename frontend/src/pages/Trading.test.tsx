import userEvent from '@testing-library/user-event'
import type { WorkspacePane, WorkspacePayload } from 'openalgo-charts/workspace'
import type { ComponentProps } from 'react'
import { useEffect } from 'react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { ChartPane } from '@/components/trading/ChartPane'
import type { WorkspaceMenu } from '@/components/trading/WorkspaceMenu'
import { LAYOUTS } from '@/lib/chart/layouts'
import { fingerprint } from '@/lib/trading/chartSync'
import type { PreparedChartGrid } from '@/lib/trading/preparedGrid'
import type { SetupChange, TradingTerminal } from '@/lib/trading/terminal'
import { chartTimeframePreferences } from '@/lib/trading/timeframePreferences'
import type { WorkspaceReplaySnapshot } from '@/lib/trading/workspaceReplay'
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@/test/test-utils'
import { showToast } from '@/utils/toast'
import Trading from './Trading'

/** A pane's chart as the fake terminals hold it: what a capture or a read returns. */
type FakeTerminal = Record<string, unknown> & {
  paneId?: string
  maps?: Map<string, string>
}

const fake = vi.hoisted(() => ({
  autosave: {
    paused: false,
    capture: () => ({}),
    isPaused: undefined as (() => boolean) | undefined,
  },
  snapshot: {
    phase: 'idle',
    scope: 'focused',
    ownerId: null,
    state: null,
  } as WorkspaceReplaySnapshot,
  callbacks: null as null | { onChange(snapshot: WorkspaceReplaySnapshot): void },
  members: vi.fn(),
  start: vi.fn(),
  stop: vi.fn(),
  destroy: vi.fn(),
  terminal: {
    setWorkspaceTransitionLocked: vi.fn(),
    setArmed: vi.fn(),
    drawStats: () => ({}),
    currentInterval: () => '5m',
    replayPickingBar: () => false,
    loadSymbol: vi.fn(async () => true),
    whenReady: () => fake.ready,
    setAlertRuntimeScope: vi.fn(),
    // A preset pane's chart, from the test's pane table.
    captureWorkspacePane: (id: string) => {
      const pane = fake.panes[id]
      if (!pane || fake.uncapturable.has(id)) throw new Error('Chart is not available')
      return structuredClone(pane)
    },
    storedWorkspacePane: (id: string) => (fake.panes[id] ? structuredClone(fake.panes[id]) : null),
    storedDrawingEntry: () => null,
    storedDrawingEntries: () => [],
  } as FakeTerminal,
  ready: Promise.resolve(),
  publish: null as null | ((grid: PreparedChartGrid) => void),
  lock: null as null | ((pending: boolean) => void),
  changed: vi.fn(),
  markSaved: vi.fn(),
  missingPane: '',
  /** Each pane's chart, by pane id, as its terminal would capture it. */
  panes: {} as Record<string, WorkspacePane>,
  /** Panes whose chart refuses a capture (loading, failed history): their stored preferences remain. */
  uncapturable: new Set<string>(),
  /** The props each mocked pane was last rendered with. */
  paneProps: {} as Record<string, ComponentProps<typeof ChartPane>>,
  /** The mocked panes render the toolbar's workspace controls (the first pane only). */
  showToolbar: false,
  /** The terminals of a prepared grid's panes, each with its detached drawings map. */
  prepared: {} as Record<string, FakeTerminal>,
  menu: null as null | ComponentProps<typeof WorkspaceMenu>,
  catalog: { catalog: null, loading: false, pending: false, error: null } as Record<
    string,
    unknown
  >,
}))
vi.mock('@/stores/authStore', () => {
  const state = {
    isAuthenticated: true,
    user: { username: 'fixture', broker: 'fixturebroker' },
    logout: () => {},
  }
  // The page reads one field through a selector; the header's account
  // controls, shared with the navbar, read the whole store.
  return {
    useAuthStore: (selector?: (value: typeof state) => unknown) =>
      selector ? selector(state) : state,
  }
})
vi.mock('@/hooks/useProfileMenuItems', async () => {
  const { User, Key } = await import('lucide-react')
  return {
    useProfileMenuItems: () => [
      { href: '/profile', label: 'Profile', icon: User },
      { href: '/apikey', label: 'API Key', icon: Key },
    ],
  }
})
vi.mock('openalgo-charts', () => ({
  createLinkGroup: () => ({ setOptions() {}, destroy() {} }),
  VERSION: '2.7.5',
}))
vi.mock('@/hooks/useChartWorkspaceCatalog', () => ({
  useChartWorkspaceCatalog: () => fake.catalog,
}))
vi.mock('@/hooks/useWorkspaceAutosave', () => ({
  useWorkspaceAutosave: (options: typeof fake.autosave) => {
    fake.autosave = options
    return { status: 'Unsaved', error: null, changed: fake.changed, markSaved: fake.markSaved }
  },
}))
vi.mock('@/hooks/useWorkspaceGridTransition', async () => {
  const { useState } = await import('react')
  const { PreparedChartGrid } = await import('@/lib/trading/preparedGrid')
  return {
    useWorkspaceGridTransition: (
      _account: unknown,
      publish: (grid: PreparedChartGrid) => void,
      lock: (pending: boolean) => void
    ) => {
      fake.publish = publish
      fake.lock = lock
      const [current, setCurrent] = useState<PreparedChartGrid | null>(null)
      // A grid opens as the real transition opens one: locked while it is
      // prepared, published once its catalogue write is through.
      const open = async (
        payload: WorkspacePayload,
        persist: (signal: AbortSignal) => Promise<unknown>,
        beforePublish?: (grid: PreparedChartGrid) => void
      ) => {
        const grid = new PreparedChartGrid(payload)
        for (const pane of grid.payload.panes)
          grid.register(pane.id, fake.prepared[pane.id] as unknown as TradingTerminal)
        lock(true)
        try {
          await persist(new AbortController().signal)
          beforePublish?.(grid)
          publish(grid)
          setCurrent(grid)
        } finally {
          lock(false)
        }
      }
      return { grids: current ? [current] : [], current, pending: false, open, cancel() {} }
    },
  }
})
vi.mock('@/lib/trading/workspaceReplay', () => ({
  WorkspaceReplayCoordinator: class {
    constructor(callbacks: typeof fake.callbacks) {
      fake.callbacks = callbacks
    }
    setMembers = fake.members
    state = () => fake.snapshot
    start = fake.start
    stop = fake.stop
    destroy = fake.destroy
    subscribePick = () => () => {}
  },
}))
vi.mock('@/components/trading/ChartPane', () => ({
  ChartPane: (props: ComponentProps<typeof ChartPane>) => {
    fake.paneProps[props.paneId] = props
    useEffect(() => {
      const terminal = props.initialWorkspacePane
        ? fake.prepared[props.paneId]
        : fake.missingPane === props.paneId
          ? null
          : fake.terminal
      props.onTerminalChange?.(props.paneId, (terminal ?? null) as unknown as TradingTerminal)
      return () => props.onTerminalChange?.(props.paneId, null)
    }, [props.paneId, props.onTerminalChange, props.initialWorkspacePane])
    return (
      <>
        {fake.showToolbar && props.paneId === 'p0' && <div>{props.layoutPicker}</div>}
        <button type="button" onClick={() => props.onReplayStart?.(props.paneId)}>
          Replay {props.paneId}
        </button>
        <button type="button" onClick={() => props.onBeforeSourceChange?.()}>
          Change source {props.paneId}
        </button>
      </>
    )
  },
}))
vi.mock('@/components/trading/DrawingRail', async (importOriginal) => {
  // The real tab, and a stand-in rail that says whether it is folded and
  // offers the fold, so the page's half of folding is what is under test.
  const actual = await importOriginal<typeof import('@/components/trading/DrawingRail')>()
  return {
    ...actual,
    DrawingRail: (props: { folded?: boolean; onFold?(): void }) => (
      <div data-testid="drawing-rail" hidden={props.folded}>
        <button type="button" onClick={props.onFold}>
          Hide drawing tools
        </button>
      </div>
    ),
  }
})
vi.mock('@/components/trading/IndicatorTemplates', () => ({ IndicatorTemplates: () => null }))
vi.mock('@/components/trading/WorkspaceMenu', () => ({
  WorkspaceMenu: (props: ComponentProps<typeof WorkspaceMenu>) => {
    fake.menu = props
    return null
  },
}))
vi.mock('@/utils/toast', () => ({
  showToast: { success: vi.fn(), error: vi.fn(), info: vi.fn(), warning: vi.fn() },
}))
vi.mock('@/components/trading/dock/TradingDock', () => ({ TradingDock: () => null }))
vi.mock('@/components/trading/RightRail', () => ({ RightRail: () => null, isPanelId: () => false }))

beforeEach(() => {
  vi.clearAllMocks()
  localStorage.clear()
  fake.snapshot = { phase: 'idle', scope: 'focused', ownerId: null, state: null }
  fake.missingPane = ''
  fake.panes = {}
  fake.uncapturable = new Set()
  fake.paneProps = {}
  fake.showToolbar = false
  fake.prepared = {}
  fake.menu = null
  fake.catalog = { catalog: null, loading: false, pending: false, error: null }
  fake.stop.mockImplementation(() => {
    fake.snapshot = { ...fake.snapshot, phase: 'idle', ownerId: null }
    fake.callbacks?.onChange(fake.snapshot)
  })
  vi.stubGlobal(
    'fetch',
    vi.fn(async () => ({
      ok: true,
      status: 200,
      json: async () => ({
        status: 'success',
        api_key: 'fixture',
        websocket_url: 'ws://fixture.invalid',
      }),
    }))
  )
})
afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
  window.history.replaceState(null, '', '/')
  fake.ready = Promise.resolve()
})

describe('workspace replay page ownership', () => {
  it('cancels a picker before a source change without presenting an active-exit dialog', async () => {
    render(<Trading />)
    await waitFor(() => expect(screen.getByRole('button', { name: 'Replay p0' })).toBeVisible())
    act(() => {
      fake.snapshot = { ...fake.snapshot, phase: 'picking', ownerId: 'p0' }
      fake.callbacks?.onChange(fake.snapshot)
    })
    fireEvent.click(screen.getByRole('button', { name: 'Change source p0' }))
    expect(fake.stop).toHaveBeenCalledOnce()
    expect(fake.autosave.paused).toBe(false)
    expect(screen.queryByRole('dialog')).toBeNull()
  })

  it('refuses replay when any visible grid pane is missing instead of replaying a partial grid', async () => {
    localStorage.setItem('oa-trading-layout', LAYOUTS[1].id)
    fake.missingPane = 'p1'
    render(<Trading />)
    await waitFor(() => expect(screen.getByRole('button', { name: 'Replay p0' })).toBeVisible())
    fireEvent.click(screen.getByRole('button', { name: 'Replay p0' }))
    expect(fake.start).not.toHaveBeenCalled()
    expect(screen.getByRole('alert')).toHaveTextContent(
      'Every visible chart must be ready before replay'
    )
  })

  it('publishes visible members, pauses autosave for every replay phase and resumes on cancellation', async () => {
    const view = render(<Trading />)
    await waitFor(() => expect(screen.getByRole('button', { name: 'Replay p0' })).toBeVisible())
    // The members are published by an effect that can run just after the
    // button appears; on a loaded runner the check used to land in between.
    await waitFor(() =>
      expect(fake.members).toHaveBeenLastCalledWith([{ id: 'p0', terminal: fake.terminal }])
    )
    fireEvent.click(screen.getByRole('button', { name: 'Replay p0' }))
    expect(fake.start).toHaveBeenCalledExactlyOnceWith('p0')
    for (const phase of ['picking', 'loading', 'active'] as const) {
      act(() => {
        fake.snapshot = { ...fake.snapshot, phase, ownerId: 'p0' }
        fake.callbacks?.onChange(fake.snapshot)
        expect(fake.autosave.isPaused?.()).toBe(true)
      })
      expect(fake.autosave.paused).toBe(true)
      expect(() => fake.autosave.capture()).toThrow('Stop replay before saving')
      expect(screen.getAllByRole('region', { name: 'Workspace replay' })).toHaveLength(1)
    }
    fireEvent.click(screen.getByRole('button', { name: 'Stop replay' }))
    expect(fake.autosave.paused).toBe(true)
    expect(fake.stop).not.toHaveBeenCalled()
    fireEvent.click(screen.getByRole('button', { name: 'Stay' }))
    expect(fake.autosave.paused).toBe(true)
    fireEvent.click(screen.getByRole('button', { name: 'Replay p0' }))
    fireEvent.click(screen.getByRole('button', { name: 'Leave' }))
    expect(fake.autosave.paused).toBe(false)
    act(() => fake.lock?.(true))
    expect(fake.stop).toHaveBeenCalledTimes(2)
    expect(fake.terminal.setWorkspaceTransitionLocked).toHaveBeenLastCalledWith(true)
    view.unmount()
    expect(fake.destroy).toHaveBeenCalledOnce()
  })
})

describe('bottom bar', () => {
  it('spends one strip on the whole grid, however many charts it holds', async () => {
    const widest = LAYOUTS.reduce((a, b) => (b.cells.length > a.cells.length ? b : a))
    localStorage.setItem('oa-trading-layout', widest.id)
    const { container } = render(<Trading />)
    await waitFor(() => expect(screen.getByRole('button', { name: 'Replay p0' })).toBeVisible())
    expect(screen.getAllByRole('button', { name: /^Replay p/ })).toHaveLength(widest.cells.length)
    expect(container.querySelectorAll('[data-trading-bottombar]')).toHaveLength(1)
    const grid = container.querySelector('[data-trading-bottombar]')?.previousElementSibling
    expect((grid as HTMLElement).style.bottom).toBe('28px')
  })
})

describe('chart grid dividers', () => {
  const gridOf = (container: HTMLElement) =>
    container.querySelector('[data-trading-bottombar]')?.previousElementSibling
      ?.firstElementChild as HTMLElement

  it('opens a layout with nothing stored at equal sizes, with a divider in each gap', async () => {
    localStorage.setItem('oa-trading-layout', 'grid4')
    const { container } = render(<Trading />)
    await waitFor(() => expect(screen.getByRole('button', { name: 'Replay p0' })).toBeVisible())
    expect(gridOf(container).style.gridTemplateColumns).toBe('1fr 1fr')
    expect(gridOf(container).style.gridTemplateRows).toBe('1fr 1fr')
    expect(screen.getAllByRole('separator')).toHaveLength(2)
  })

  it('draws a stored split, and a double-click puts the layout back and forgets it', async () => {
    localStorage.setItem('oa-trading-layout', 'grid4')
    localStorage.setItem(
      'oa-trading-layout-sizes',
      JSON.stringify({ grid4: { columns: [1.5, 0.5], rows: [1, 1] } })
    )
    const { container } = render(<Trading />)
    await waitFor(() => expect(screen.getByRole('button', { name: 'Replay p0' })).toBeVisible())
    expect(gridOf(container).style.gridTemplateColumns).toBe('1.5fr 0.5fr')
    fireEvent.doubleClick(screen.getByRole('separator', { name: 'Resize chart columns' }))
    expect(gridOf(container).style.gridTemplateColumns).toBe('1fr 1fr')
    expect(JSON.parse(localStorage.getItem('oa-trading-layout-sizes')!)).toEqual({})
    expect(fake.changed).toHaveBeenCalled()
  })

  it('offers no divider on a single chart', async () => {
    localStorage.setItem('oa-trading-layout', 'single')
    render(<Trading />)
    await waitFor(() => expect(screen.getByRole('button', { name: 'Replay p0' })).toBeVisible())
    expect(screen.queryByRole('separator')).toBeNull()
  })
})

describe('terminal header', () => {
  it('replaces the app navbar with the way out and the account controls, all named', async () => {
    const user = userEvent.setup()
    const { container } = render(<Trading />)
    await waitFor(() => expect(screen.getByRole('button', { name: 'Replay p0' })).toBeVisible())

    // The page has no navbar of its own any more: the row is the header.
    expect(container.querySelector('[data-testid="navbar-row"]')).toBeNull()

    const dashboard = screen.getByRole('link', { name: 'Dashboard' })
    expect(dashboard).toHaveAttribute('href', '/dashboard')
    expect(screen.getByRole('button', { name: 'Switch to Analyze mode' })).toBeEnabled()
    expect(screen.getByRole('button', { name: /^Switch to (dark|light) mode$/ })).toBeEnabled()
    const profile = screen.getByRole('button', { name: 'Open user menu' })
    expect(screen.getByText('fixturebroker')).toBeInTheDocument()
    expect(screen.getByText('Live', { exact: true })).toBeInTheDocument()

    // All four sit outside the chart toolbar's scrolling region, so a narrow
    // screen scrolls the chart controls and never these.
    const host = container.querySelector('[data-workspace-toolbar]') as HTMLElement
    for (const control of [
      dashboard,
      profile,
      screen.getByRole('button', { name: 'Switch to Analyze mode' }),
      screen.getByRole('button', { name: /^Switch to (dark|light) mode$/ }),
    ]) {
      expect(host.contains(control)).toBe(false)
      expect(host.parentElement?.contains(control)).toBe(true)
    }

    await user.click(profile)
    const menu = await screen.findByRole('menu')
    expect(within(menu).getByRole('menuitem', { name: 'Profile' })).toBeVisible()
    expect(within(menu).getByRole('menuitem', { name: 'Logout' })).toBeVisible()
    // No rail or tabs here: the menu itself leads to the other pages.
    expect(within(menu).getByRole('menuitem', { name: 'Docs' })).toBeVisible()
  })
})

describe('folding the drawing rail', () => {
  it('folds behind a tab that unfolds it, and remembers the choice across a remount', async () => {
    const user = userEvent.setup()
    const first = render(<Trading />)
    await waitFor(() => expect(screen.getByRole('button', { name: 'Replay p0' })).toBeVisible())
    expect(screen.getByTestId('drawing-rail')).toBeVisible()
    expect(screen.queryByRole('button', { name: 'Show drawing tools' })).toBeNull()

    await user.click(screen.getByRole('button', { name: 'Hide drawing tools' }))
    // Folded, not removed: the rail keeps its tool and its chords.
    expect(screen.getByTestId('drawing-rail')).not.toBeVisible()
    const tab = screen.getByRole('button', { name: 'Show drawing tools' })
    expect(localStorage.getItem('oa-trading-rail-folded')).toBe('1')

    // The tab keeps its press from the chart, whose pointer handling listens
    // above the page's root.
    const pressed = vi.fn()
    document.addEventListener('pointerdown', pressed)
    fireEvent.pointerDown(tab)
    document.removeEventListener('pointerdown', pressed)
    expect(pressed).not.toHaveBeenCalled()

    first.unmount()
    render(<Trading />)
    await waitFor(() => expect(screen.getByRole('button', { name: 'Replay p0' })).toBeVisible())
    expect(screen.getByTestId('drawing-rail')).not.toBeVisible()
    await user.click(screen.getByRole('button', { name: 'Show drawing tools' }))
    expect(screen.getByTestId('drawing-rail')).toBeVisible()
    expect(screen.queryByRole('button', { name: 'Show drawing tools' })).toBeNull()
    expect(localStorage.getItem('oa-trading-rail-folded')).toBe('0')
  })
})

describe('opening a chart from a link', () => {
  it('loads the linked instrument once the chart is ready, then drops it from the address', async () => {
    let settle = () => {}
    fake.ready = new Promise<void>((resolve) => {
      settle = resolve
    })
    window.history.replaceState(null, '', '/trading?symbol=NIFTY28MAR2420800CE&exchange=NFO')
    render(<Trading />)
    await waitFor(() => expect(screen.getByRole('button', { name: 'Replay p0' })).toBeVisible())
    await waitFor(() => expect(window.location.search).toBe(''))
    // Loaded before the chart had a feed, the pane's own first load would
    // overtake it and the trader would land on the wrong instrument.
    expect(fake.terminal.loadSymbol).not.toHaveBeenCalled()

    await act(async () => settle())
    expect(fake.terminal.loadSymbol).toHaveBeenCalledExactlyOnceWith({
      symbol: 'NIFTY28MAR2420800CE',
      exchange: 'NFO',
    })
  })

  it('drops a symbol without its exchange instead of guessing one', async () => {
    window.history.replaceState(null, '', '/trading?symbol=SBIN')
    render(<Trading />)
    await waitFor(() => expect(screen.getByRole('button', { name: 'Replay p0' })).toBeVisible())
    await waitFor(() => expect(window.location.search).toBe(''))
    expect(fake.terminal.loadSymbol).not.toHaveBeenCalled()
  })
})

/* ── chart sync on the page ──────────────────────────────────────────── */

describe('chart setup saves follow configuration changes only', () => {
  interface Body {
    mode: string
    workspace_context?: string
    workspace?: WorkspacePayload
    preferences?: { timeframes: { favorites: string[] } }
    drawings?: Record<string, Record<string, Record<string, unknown>>>
    delete_contexts?: string[]
  }
  const server = { bodies: [] as Body[], devicesReading: false, revision: 0 }
  const doc = (price: number) =>
    JSON.stringify({
      version: 2,
      drawings: [
        { id: `d${price}`, tool: 'horizontal-line', paneIndex: 0, points: [{ time: 60, price }] },
      ],
    })
  const pane = (id: string, symbol: string, extra: Partial<WorkspacePane> = {}): WorkspacePane => ({
    id,
    symbol,
    exchange: 'NSE',
    interval: '5m',
    chartType: 'candlestick',
    chart: { version: 2, viewport: { from: 10, to: 90 }, barSpacing: 6, indicators: [] },
    settings: {},
    volume: true,
    magnet: 'off',
    stay: false,
    comparisons: [],
    comparisonMode: 'price',
    ...extra,
  })
  const keysOf = (body: Body) =>
    Object.entries(body.drawings ?? {}).flatMap(([context, panes]) =>
      Object.entries(panes).flatMap(([paneId, instruments]) =>
        Object.keys(instruments).map((instrument) => `${context}|${paneId}|${instrument}`)
      )
    )
  const ok = (body: unknown) => ({ ok: true, status: 200, json: async () => body })

  function serve() {
    vi.stubGlobal(
      'fetch',
      vi.fn(async (url: string, init?: RequestInit) => {
        if (url === '/api/websocket/apikey') return ok({ status: 'success', api_key: 'fixture' })
        if (url === '/api/websocket/config')
          return ok({ status: 'success', websocket_url: 'ws://fixture.invalid' })
        if (url === '/auth/csrf-token') return ok({ csrf_token: 'token' })
        if (url === '/chart-sync/api/summary')
          return ok({
            status: 'success',
            data: {
              store_id: '7f3a9c01b2d4e6f8',
              revision: server.revision,
              saved_at: null,
              writer_id: null,
              devices_reading: server.devicesReading,
              pruned_contexts: {},
            },
          })
        if (url === '/chart-sync/api/state') {
          const body = JSON.parse(String(init?.body)) as Body
          server.bodies.push(body)
          server.revision++
          return ok({
            status: 'success',
            data: {
              store_id: '7f3a9c01b2d4e6f8',
              revision: server.revision,
              saved_at: '2026-11-29T00:00:00Z',
              workspace: body.workspace ? 'taken' : 'absent',
              preferences: 'absent',
              custom_ids: 'absent',
              taken: keysOf(body).map((key) => key.split('|')),
              kept: [],
              skipped: [],
              removed: [],
              removed_more: 0,
              removed_private: 0,
              removed_credentials: 0,
              devices_reading: server.devicesReading,
            },
          })
        }
        return { ok: false, status: 404, json: async () => ({}) }
      })
    )
  }

  /** Let the 2 s debounce and the requests behind it run. */
  const later = (ms = 2100) =>
    act(async () => {
      await vi.advanceTimersByTimeAsync(ms)
    })
  const press = () => act(() => window.dispatchEvent(new Event('pointerdown')))
  const signal = (paneId: string, change: SetupChange) =>
    act(() => {
      // What a terminal's own change notice reaches the page as.
      fake.paneProps[paneId].onWorkspaceChange?.()
      fake.paneProps[paneId].onSetupChange?.(paneId, change)
    })

  /** The page after its first run: acknowledged, every grid entry up, and an input made. */
  async function opened() {
    const view = render(<Trading />)
    await waitFor(() => expect(screen.getByRole('button', { name: 'Replay p0' })).toBeVisible())
    await later(500)
    await waitFor(() => expect(server.bodies.map((body) => body.mode)).toEqual(['first_run']))
    server.bodies.length = 0
    press()
    return view
  }

  beforeEach(() => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    server.bodies = []
    server.devicesReading = false
    server.revision = 0
    serve()
    localStorage.setItem('oa-trading-layout', 'grid4')
    fake.panes = {
      p0: pane('p0', 'INFY'),
      p1: pane('p1', 'TCS'),
      p2: pane('p2', 'SBIN'),
      p3: pane('p3', 'HDFCBANK'),
    }
    localStorage.setItem('oa-trading-p1-draw:NSE:TCS', doc(4100))
  })
  afterEach(() => {
    vi.useRealTimers()
  })

  it('sends one save for a study added in a pane, with the study and no drawings', async () => {
    await opened()
    fake.panes.p0 = pane('p0', 'INFY', {
      chart: {
        version: 2,
        viewport: { from: 1, to: 2 },
        indicators: [
          { instanceId: 'i1', indicatorId: 'ema', settings: { length: 20 }, paneIndex: 0 },
        ],
      },
    })
    signal('p0', { kind: 'stored', key: 'indicators' })
    await later()
    expect(server.bodies).toHaveLength(1)
    const [body] = server.bodies
    expect(body.mode).toBe('replace')
    expect(body.workspace_context).toBe('grid')
    expect(body.workspace?.panes[0].chart.indicators).toEqual([
      expect.objectContaining({ indicatorId: 'ema', settings: { length: 20 } }),
    ])
    expect(body.workspace?.panes[0].chart).not.toHaveProperty('viewport')
    expect(body.drawings).toBeUndefined()
    // Named-workspace autosave heard it too.
    expect(fake.changed).toHaveBeenCalled()
  })

  it('uploads every pane in the first run when one chart cannot be captured, from its stored preferences', async () => {
    fake.uncapturable.add('p2')
    render(<Trading />)
    await waitFor(() => expect(screen.getByRole('button', { name: 'Replay p0' })).toBeVisible())
    await later(500)
    await waitFor(() => expect(server.bodies).toHaveLength(1))
    const [body] = server.bodies
    expect(body.mode).toBe('first_run')
    expect(body.workspace?.panes.map((item) => item.symbol)).toEqual([
      'INFY',
      'TCS',
      'SBIN',
      'HDFCBANK',
    ])
    expect(keysOf(body)).toEqual(['grid|p1|NSE:TCS'])
  })

  it('sends nothing for a wheel zoom, a pan or a click that only focuses another pane', async () => {
    await opened()
    act(() => {
      // Pointer-up, wheel and key-up over a chart reach the page as these.
      fake.paneProps.p0.onWorkspaceChange?.()
      fake.paneProps.p0.onWorkspaceChange?.()
      fake.paneProps.p1.onWorkspaceChange?.()
      fake.paneProps.p1.onFocusPane?.(fake.terminal as unknown as TradingTerminal, 'p1')
    })
    await later(10_000)
    expect(server.bodies).toEqual([])
    expect(fake.changed).toHaveBeenCalled()
  })

  it('sends a drawing once, then a symbol switch with the workspace only', async () => {
    await opened()
    localStorage.setItem('oa-trading-p0-draw:NSE:INFY', doc(1500))
    signal('p0', { kind: 'stored', key: 'draw:NSE:INFY' })
    await later()
    expect(server.bodies).toHaveLength(1)
    expect(keysOf(server.bodies[0])).toEqual(['grid|p0|NSE:INFY'])
    expect(server.bodies[0].workspace).toBeUndefined()

    fake.panes.p0 = pane('p0', 'RELIANCE')
    signal('p0', { kind: 'loaded', keys: ['symbol'] })
    await later()
    expect(server.bodies).toHaveLength(2)
    expect(server.bodies[1].workspace?.panes[0].symbol).toBe('RELIANCE')
    expect(keysOf(server.bodies[1])).toEqual([])
  })

  it('sends nothing for an alert that fires, a history load or the One-Click switch', async () => {
    fake.showToolbar = true
    await opened()
    signal('p0', { kind: 'stored', key: 'alerts' })
    signal('p1', { kind: 'loaded' })
    fireEvent.click(screen.getByRole('switch', { name: 'One-Click' }))
    expect(localStorage.getItem('oa-trading-armed')).toBe('1')
    await later(10_000)
    expect(server.bodies).toEqual([])
  })

  it('sends one save each for a dragged divider, a layout preset, a link toggle and a new interval favourite', async () => {
    fake.showToolbar = true
    localStorage.setItem(
      'oa-trading-layout-sizes',
      JSON.stringify({ grid4: { columns: [1.5, 0.5], rows: [1, 1] } })
    )
    await opened()

    fireEvent.doubleClick(screen.getByRole('separator', { name: 'Resize chart columns' }))
    await later()
    expect(server.bodies).toHaveLength(1)
    expect(server.bodies[0].workspace?.layout.columnWeights).toEqual([1, 1])

    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime })
    await user.click(screen.getByRole('button', { name: /^Chart layout/ }))
    const presets = within(await screen.findByRole('menu')).getAllByRole('menuitem')
    await user.click(presets.find((item) => item.getAttribute('title') === LAYOUTS[1].label)!)
    await later()
    expect(server.bodies).toHaveLength(2)
    expect(server.bodies[1].workspace?.panes).toHaveLength(LAYOUTS[1].cells.length)

    await user.click(screen.getByRole('button', { name: 'Chart sync' }))
    await user.click(await screen.findByRole('checkbox', { name: 'Symbol' }))
    await user.keyboard('{Escape}')
    await later()
    expect(server.bodies).toHaveLength(3)
    expect(server.bodies[2].workspace?.sync.symbol).toBe(true)

    act(() => chartTimeframePreferences().toggle('3m'))
    await later()
    expect(server.bodies).toHaveLength(4)
    expect(server.bodies[3].preferences?.timeframes.favorites).toContain('3m')
    expect(server.bodies[3].workspace).toBeUndefined()
    act(() => chartTimeframePreferences().toggle('3m'))
  })

  it('keeps the grid after Save As, sends the named workspace after a reload, and draft with the deletion when it is removed', async () => {
    const saved = new Map<string, WorkspacePayload & { id: string; name: string }>()
    const repository = {
      createWorkspace: async (name: string, payload: WorkspacePayload) => {
        const document = { ...payload, id: 'W1', name, kind: 'workspace' as const }
        saved.set('W1', document)
        return document
      },
      openWorkspace: async () => {},
    }
    fake.catalog = {
      catalog: null,
      loading: false,
      pending: false,
      error: null,
      run: async (work: (value: typeof repository) => Promise<unknown>) => work(repository),
    }
    fake.showToolbar = true
    const first = await opened()

    // Save As from the preset grid: the panes still write localStorage.
    await act(async () => {
      await fake.menu?.saveAs('Mine')
    })
    localStorage.setItem('oa-trading-p0-draw:NSE:INFY', doc(1600))
    signal('p0', { kind: 'stored', key: 'draw:NSE:INFY' })
    await later()
    expect(server.bodies.map((body) => body.workspace_context ?? 'grid')).toEqual(['grid'])
    expect(keysOf(server.bodies[0])).toEqual(['grid|p0|NSE:INFY'])
    first.unmount()
    server.bodies.length = 0

    // A reload opens the saved workspace on detached maps.
    const document = saved.get('W1')!
    const map = (entries: Record<string, string>) => new Map(Object.entries(entries))
    const preparedTerminal = (id: string, entries: Record<string, string>): FakeTerminal => {
      const maps = map(entries)
      return {
        ...fake.terminal,
        paneId: id,
        maps,
        captureWorkspacePane: (paneId: string) => structuredClone(fake.panes[paneId]),
        storedDrawingEntry: (instrument: string) => maps.get(`draw:${instrument}`) ?? null,
        storedDrawingEntries: () =>
          [...maps].map(([key, text]) => ({ instrument: key.slice(5), text })),
      }
    }
    fake.prepared = Object.fromEntries(
      document.panes.map((item) => [
        item.id,
        preparedTerminal(item.id, item.id === 'p0' ? { 'draw:NSE:INFY': doc(9000) } : {}),
      ])
    )
    fake.catalog = {
      ...fake.catalog,
      catalog: {
        version: 1,
        revision: 1,
        workspaces: [document],
        templates: [],
        recentWorkspaceIds: ['W1'],
        activeWorkspaceId: 'W1',
        autosave: false,
      },
    }
    fake.menu = null
    render(<Trading />)
    await waitFor(() => expect(fake.paneProps.p0?.initialWorkspacePane).toBeDefined())
    await waitFor(() => expect(fake.menu?.activeId).toBe('W1'))
    press()
    await later()
    const named = `ws:${fingerprint('W1')}`
    expect(server.bodies.map((body) => body.workspace_context)).toEqual([named])
    expect(keysOf(server.bodies[0])).toEqual([`${named}|p0|NSE:INFY`])
    expect(server.bodies[0].drawings?.grid).toBeUndefined()

    // Removed from the catalogue while its grid stays on screen.
    act(() => fake.menu?.onRemoved?.('W1'))
    await later()
    expect(server.bodies).toHaveLength(2)
    const removal = server.bodies[1]
    expect(removal.workspace_context).toBe('draft')
    expect(removal.delete_contexts).toEqual([named])
    expect(keysOf(removal)).toEqual(['draft|p0|NSE:INFY'])
  })

  it('shows nothing about chart sync while no device reads charts, and the menu entry once one does', async () => {
    fake.showToolbar = true
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime })
    const first = await opened()
    await user.click(screen.getByRole('button', { name: /^Chart layout/ }))
    expect(await screen.findByRole('menu')).toBeVisible()
    expect(screen.queryByRole('menuitem', { name: /Send this browser/ })).toBeNull()
    await user.keyboard('{Escape}')
    expect(showToast.info).not.toHaveBeenCalled()
    expect(showToast.error).not.toHaveBeenCalled()
    // The four names the toolbar pins stay as they are.
    expect(screen.getByRole('link', { name: 'Dashboard' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Switch to Analyze mode' })).toBeInTheDocument()
    expect(
      screen.getByRole('button', { name: /^Switch to (dark|light) mode$/ })
    ).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Open user menu' })).toBeInTheDocument()
    first.unmount()

    server.devicesReading = true
    render(<Trading />)
    await waitFor(() => expect(screen.getByRole('button', { name: 'Replay p0' })).toBeVisible())
    await later(500)
    await user.click(screen.getByRole('button', { name: /^Chart layout/ }))
    const entry = await screen.findByRole('menuitem', {
      name: "Send this browser's charts to your devices",
    })
    server.bodies.length = 0
    await user.click(entry)
    await later(500)
    expect(server.bodies.map((body) => body.mode)).toEqual(['mirror'])
  })
})
