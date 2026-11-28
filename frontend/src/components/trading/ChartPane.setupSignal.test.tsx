/**
 * Which chart events say the setup changed.
 *
 * A pane already tells the page about every pointer-up, wheel and key-up over
 * the chart, because a named workspace's autosave captures the view and the
 * view changes on every pan and zoom. The setup devices read has no view in
 * it, so it listens to a second, narrower signal: the terminal's own change
 * callback (a stored preference changed, a study pane moved or folded, undo, a
 * history load). Panning, zooming and clicking a chart must never schedule a
 * save of it.
 */
import type { WorkspacePane } from 'openalgo-charts/workspace'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { LAYOUTS } from '@/lib/chart/layouts'
import { PreparedChartGrid } from '@/lib/trading/preparedGrid'
import type { SetupChange, TerminalOptions } from '@/lib/trading/terminal'
import { capturePresetWorkspace } from '@/lib/trading/workspaceGrid'
import { act, cleanup, fireEvent, render, screen } from '@/test/test-utils'
import { ChartPane } from './ChartPane'
import { WorkspaceGrid } from './WorkspaceGrid'

interface Owner {
  options: TerminalOptions
  resolve(): void
}
const fake = vi.hoisted(() => ({ owners: [] as Owner[] }))
vi.mock('@/utils/toast', () => ({
  showToast: { success: vi.fn(), error: vi.fn(), info: vi.fn() },
}))
vi.mock('@/lib/trading/terminal', () => ({
  TradingTerminal: class {
    options: TerminalOptions
    resolve!: () => void
    pending = new Promise<void>((resolve) => {
      this.resolve = resolve
    })
    destroy = vi.fn()
    setArmed = vi.fn()
    setWorkspaceTransitionLocked = vi.fn()
    setLinkGroup = vi.fn()
    setDrawTool = vi.fn(async () => {})
    setDrawLatch = vi.fn()
    setMagnet = vi.fn()
    setDrawStay = vi.fn()
    applyTheme = vi.fn()
    replayPickingBar = () => false
    replayLoadingBars = () => false
    search = async () => []
    gridState = () => ({ vertical: true, horizontal: true })
    volumeVisible = () => true
    drawStats = () => ({
      count: 0,
      canUndo: false,
      canRedo: false,
      hasSelection: false,
      magnet: false,
      stay: false,
      tool: null,
      shortcuts: {},
    })
    constructor(options: TerminalOptions) {
      this.options = options
      fake.owners.push(this)
    }
    init() {
      this.options.callbacks.onReady({
        intervalGroups: [],
        interval: '5m',
        chartType: 'candlestick',
      })
      return this.pending
    }
  },
}))

const pane = (id: string): WorkspacePane => ({
  id,
  symbol: 'BHEL',
  exchange: 'NSE',
  interval: '5m',
  chartType: 'candlestick',
  chart: { version: 1 },
  settings: {},
  volume: true,
  magnet: 'off',
  stay: false,
  comparisons: [],
  comparisonMode: 'price',
})
const props = { apiKey: 'fixture', wsUrl: 'ws://fixture.invalid' }

beforeEach(() => {
  fake.owners.length = 0
})
afterEach(cleanup)

describe('a chart pane reports setup changes apart from view changes', () => {
  it('reports a change the terminal announces to both listeners, once the chart is ready', async () => {
    const workspace = vi.fn()
    const setup = vi.fn()
    render(<ChartPane {...props} paneId="p0" onWorkspaceChange={workspace} onSetupChange={setup} />)
    // Before the first load finishes, what the terminal writes is its own
    // restore, not a change the trader made.
    act(() =>
      fake.owners[0].options.callbacks.onWorkspaceChange?.({ kind: 'stored', key: 'indicators' })
    )
    expect(workspace).not.toHaveBeenCalled()
    expect(setup).not.toHaveBeenCalled()

    await act(async () => fake.owners[0].resolve())
    act(() =>
      fake.owners[0].options.callbacks.onWorkspaceChange?.({ kind: 'stored', key: 'draw:NSE:INFY' })
    )
    expect(workspace).toHaveBeenCalledOnce()
    expect(setup).toHaveBeenCalledExactlyOnceWith('p0', { kind: 'stored', key: 'draw:NSE:INFY' })
  })

  it('passes on each kind of change as the terminal says it, with the pane it came from', async () => {
    const workspace = vi.fn()
    const setup = vi.fn()
    render(<ChartPane {...props} paneId="p2" onWorkspaceChange={workspace} onSetupChange={setup} />)
    await act(async () => fake.owners[0].resolve())
    const changes: SetupChange[] = [
      { kind: 'stored', key: 'alerts' },
      { kind: 'layout' },
      { kind: 'loaded' },
      { kind: 'loaded', keys: ['symbol'] },
    ]
    for (const change of changes)
      act(() => fake.owners[0].options.callbacks.onWorkspaceChange?.(change))
    expect(setup.mock.calls).toEqual(changes.map((change) => ['p2', change]))
    // Named-workspace autosave hears every one of them, as before.
    expect(workspace).toHaveBeenCalledTimes(changes.length)
  })

  it('reports a pointer-up, a wheel and a key-up over the chart as view changes only', async () => {
    const workspace = vi.fn()
    const setup = vi.fn()
    render(<ChartPane {...props} paneId="p0" onWorkspaceChange={workspace} onSetupChange={setup} />)
    await act(async () => fake.owners[0].resolve())
    const chart = screen.getByRole('region', { name: 'Chart p0' })

    fireEvent.pointerDown(chart)
    fireEvent.pointerUp(chart)
    fireEvent.wheel(chart, { deltaY: -120 })
    fireEvent.keyUp(chart, { key: 'ArrowLeft' })
    fireEvent.focus(chart)

    expect(workspace).toHaveBeenCalledTimes(3)
    expect(setup).not.toHaveBeenCalled()
  })
})

describe('a prepared grid forwards setup changes like workspace changes', () => {
  function grid() {
    return new PreparedChartGrid(
      capturePresetWorkspace(LAYOUTS[1], [pane('left'), pane('right')], 'left', {
        crosshair: true,
        viewport: true,
        symbol: false,
        interval: false,
      })
    )
  }
  async function mount(active: boolean, transitionLocked = false) {
    const owner = grid()
    const workspace = vi.fn()
    const setup = vi.fn()
    const view = render(
      <WorkspaceGrid
        {...props}
        owner={owner}
        active={active}
        transitionLocked={transitionLocked}
        onWorkspaceChange={workspace}
        onSetupChange={setup}
      />
    )
    await act(async () => fake.owners.forEach((owner) => owner.resolve()))
    return { owner, workspace, setup, view }
  }

  it('forwards a pane change while the grid is on screen and unlocked', async () => {
    const { owner, workspace, setup } = await mount(true)
    act(() =>
      fake.owners[1].options.callbacks.onWorkspaceChange?.({ kind: 'stored', key: 'draw:NSE:BHEL' })
    )
    expect(workspace).toHaveBeenCalledOnce()
    expect(setup).toHaveBeenCalledExactlyOnceWith('right', { kind: 'stored', key: 'draw:NSE:BHEL' })
    owner.destroy()
  })

  it('forwards neither from a grid that is hidden or locked', async () => {
    const hidden = await mount(false)
    act(() => fake.owners[0].options.callbacks.onWorkspaceChange?.({ kind: 'layout' }))
    expect(hidden.workspace).not.toHaveBeenCalled()
    expect(hidden.setup).not.toHaveBeenCalled()
    hidden.owner.destroy()
    hidden.view.unmount()

    fake.owners.length = 0
    const locked = await mount(true, true)
    act(() => fake.owners[0].options.callbacks.onWorkspaceChange?.({ kind: 'layout' }))
    expect(locked.workspace).not.toHaveBeenCalled()
    expect(locked.setup).not.toHaveBeenCalled()
    locked.owner.destroy()
  })

  it('reports a dragged divider to both listeners', async () => {
    const { owner, workspace, setup } = await mount(true)
    fireEvent.doubleClick(screen.getByRole('separator', { name: 'Resize chart columns' }))
    expect(workspace).toHaveBeenCalledOnce()
    expect(setup).toHaveBeenCalledExactlyOnceWith('left', { kind: 'layout' })
    owner.destroy()
  })
})
