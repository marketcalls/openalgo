import { LayoutGrid, Link2 as LinkIcon } from 'lucide-react'
import { type ChartObjects, createLinkGroup, type LinkGroup } from 'openalgo-charts'
import type { WorkspaceDocument, WorkspacePane, WorkspacePayload } from 'openalgo-charts/workspace'
import {
  type CSSProperties,
  lazy,
  Suspense,
  useCallback,
  useEffect,
  useInsertionEffect,
  useMemo,
  useRef,
  useState,
} from 'react'
import { Link, useSearchParams } from 'react-router'
import { AccountControls } from '@/components/layout/AccountControls'
import { readJsonReply } from '@/lib/jsonReply'

// Lazy, because the panel pulls the markdown renderer and the syntax
// highlighter's grammars and themes behind it. Statically imported, every
// trader loading a chart paid for a chat they may never open. The heavy
// visualization packages inside it are already lazy for the same reason.
const AgentPanel = lazy(() =>
  import('@/components/trading/AgentPanel').then((m) => ({ default: m.AgentPanel }))
)

// The other side panels are lazy for the same reason: each is shown only once
// its rail button is pressed, and none is needed to paint a chart. Loaded with
// the page they cost every trader their code before the first candle, and the
// Strategies panel alone brought the Flow editor's instrument constants with
// it. A remembered open panel is fetched beside the chart rather than before it.
const AlertsPanel = lazy(() =>
  import('@/components/trading/AlertsPanel').then((m) => ({ default: m.AlertsPanel }))
)
// Brings the widget tier's data window with it, which nothing else needs to
// paint a chart.
const DataWindowPanel = lazy(() =>
  import('@/components/trading/DataWindowPanel').then((m) => ({ default: m.DataWindowPanel }))
)
const OptionChainPanel = lazy(() =>
  import('@/components/trading/OptionChainPanel').then((m) => ({ default: m.OptionChainPanel }))
)
const ScriptPanel = lazy(() =>
  import('@/components/trading/ScriptPanel').then((m) => ({ default: m.ScriptPanel }))
)
const StrategiesPanel = lazy(() =>
  import('@/components/trading/StrategiesPanel').then((m) => ({ default: m.StrategiesPanel }))
)
const WatchlistPanel = lazy(() =>
  import('@/components/trading/WatchlistPanel').then((m) => ({ default: m.WatchlistPanel }))
)

import type { MagnetMode } from 'openalgo-charts/draw'
import { DraftTape } from '@/components/layout/DraftTape'
import { BacktestPanel } from '@/components/trading/BacktestPanel'
import {
  BOTTOM_BAR_PX,
  type BottomBarControl,
  ChartBottomBar,
} from '@/components/trading/ChartBottomBar'
import { ChartPane } from '@/components/trading/ChartPane'
import { DrawingRail, DrawingRailTab } from '@/components/trading/DrawingRail'
import {
  ChartOrderBridgeContext,
  type ChartOrderBridgeRef,
} from '@/components/trading/dock/chartOrderBridge'
import { DOCK_ID } from '@/components/trading/dock/DockShell'
import {
  type DockTab,
  escapeTarget,
  readDockTab,
  writeDockTab,
} from '@/components/trading/dock/dockState'
import { TradingDock } from '@/components/trading/dock/TradingDock'
import { GridDividers } from '@/components/trading/GridDividers'
import { IndicatorTemplates } from '@/components/trading/IndicatorTemplates'
import { ObjectsPanel } from '@/components/trading/ObjectsPanel'
import { PhoneTabBar } from '@/components/trading/phone/PhoneTabBar'
import {
  dockSlot,
  PHONE_ACCOUNT,
  PHONE_BAND,
  PHONE_DASHBOARD,
  PHONE_HIDDEN,
  PHONE_PAGE,
  PHONE_TOOLBAR_HOST,
  RAIL_SLOT,
  WORK_AREA,
  workMain,
} from '@/components/trading/phone/phoneStyles'
import { isPanelId, type PanelId, RightRail } from '@/components/trading/RightRail'
import { LayoutGlyph } from '@/components/trading/shell/LayoutGlyph'
import {
  ACCOUNT_HIT,
  BOOT_LINK,
  BOOT_STATE,
  STRIP,
  TERMINAL_BAND,
} from '@/components/trading/shell/shellStyles'
import { TickBox } from '@/components/trading/TickBox'
import { Tip } from '@/components/trading/Tip'
import { TB_BTN, TB_HIT, TB_ICON, TB_ON, ToolbarDivider } from '@/components/trading/toolbarStyles'
import { WorkspaceGrid } from '@/components/trading/WorkspaceGrid'
import { WorkspaceMenu } from '@/components/trading/WorkspaceMenu'
import { type ReplayPickSource, WorkspaceReplayBar } from '@/components/trading/WorkspaceReplayBar'
import { Button } from '@/components/ui/button'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu'
import { Switch } from '@/components/ui/switch'
import { type ChartSyncSources, useChartSync } from '@/hooks/useChartSync'
import { useChartWorkspaceCatalog } from '@/hooks/useChartWorkspaceCatalog'
import { useMediaQuery } from '@/hooks/useMediaQuery'
import { useWorkspaceAutosave } from '@/hooks/useWorkspaceAutosave'
import { useWorkspaceGridTransition } from '@/hooks/useWorkspaceGridTransition'
import { PANEL_CHAT_PARAM, readPanelChat } from '@/lib/agent/storedThread'
import type { AgentChartCommand } from '@/lib/agent/stream'
import { PHONE_QUERY } from '@/lib/breakpoints'
import { LAYOUTS, type LayoutPreset } from '@/lib/chart/layouts'
import { clearLog, fetchLog, type LoggedFire } from '@/lib/trading/alertLog'
import { alertRuntimeKey, removeWorkspaceAlertRuntime } from '@/lib/trading/alertRuntime'
import { historyChord } from '@/lib/trading/chartHistory'
import { hasChartRequest, readChartRequest, withoutChartRequest } from '@/lib/trading/chartLink'
import {
  type EntryKey,
  entryKey,
  gridEntryKeys,
  gridStorageKey,
  parseEntryKey,
  workspaceContext,
} from '@/lib/trading/chartSync'
import { customIndicatorIds, subscribeCustomIndicatorIds } from '@/lib/trading/customIndicators'
import { chartMayTakeKey } from '@/lib/trading/drawingKeys'
import { ChromeIcon, lineStroke24 } from '@/lib/trading/glyphs'
import {
  type GridWeights,
  parseAreas,
  parseTracks,
  readGridWeights,
  tracksTemplate,
  writeGridWeights,
} from '@/lib/trading/gridSizes'
import { idForScript } from '@/lib/trading/openscriptFiles'
import type { PreparedChartGrid } from '@/lib/trading/preparedGrid'
import type {
  AlertFire,
  AlertsView,
  DrawStats,
  SearchRow,
  SetupChange,
  TradingTerminal,
} from '@/lib/trading/terminal'
import { chartTimeframePreferences } from '@/lib/trading/timeframePreferences'
import { capturePresetWorkspace } from '@/lib/trading/workspaceGrid'
import {
  WorkspaceReplayCoordinator,
  type WorkspaceReplaySnapshot,
} from '@/lib/trading/workspaceReplay'
import { paneFromPreferences } from '@/lib/trading/workspaceState'
import { cn } from '@/lib/utils'
import { useAuthStore } from '@/stores/authStore'
import { showToast } from '@/utils/toast'

const NO_DRAW: DrawStats = {
  count: 0,
  canUndo: false,
  canRedo: false,
  hasSelection: false,
  magnet: false,
  magnetMode: 'off',
  removable: 0,
  selectable: 0,
  stay: false,
  tool: null,
  shortcuts: {},
}

const LAYOUT_KEY = 'oa-trading-layout'
const SYNC_KEY = 'oa-trading-sync'
const PANEL_KEY = 'oa-trading-panel'
/**
 * One-Click, the scalping terminal's convention ('1' / '0'). Off by default
 * and off whenever the key is unreadable: a chart must never open with its
 * Buy button live because storage was cleared or blocked.
 */
const ARMED_KEY = 'oa-trading-armed'
/** The drawing rail folded away ('1') or shown ('0'), beside the rail's last tools. */
const RAIL_FOLDED_KEY = 'oa-trading-rail-folded'

/** Shown unless the trader folded it: an unreadable key keeps the tools in reach. */
function readRailShown(): boolean {
  try {
    return localStorage.getItem(RAIL_FOLDED_KEY) !== '1'
  } catch {
    return true
  }
}

/**
 * Where the folded rail's tab sits, from the bottom of the chart area: the
 * bottom bar's strip, the grid's 8px gutter and a pane's 1px border, then
 * centred on the 22px time axis, so the tab sits at the left end of the axis
 * row rather than over the plot or the watermark in its corner.
 */
const RAIL_TAB_BOTTOM = BOTTOM_BAR_PX + 8 + 1 + (22 - 26) / 2
/**
 * How many firings the session log keeps.
 *
 * A repeating alert on a one-minute chart left running through a session fires
 * hundreds of times, and past the first screenful nobody is reading them: the
 * cost is memory that is never given back. The oldest go first, because the
 * question the log answers is what just happened.
 */
const ALERT_LOG_LIMIT = 200

/**
 * A stored firing as the panel renders one.
 *
 * Keyed on the row id rather than on the alert's, because one alert fires many
 * times and each firing is its own row. The `log-` prefix keeps a stored row
 * from ever colliding with a live one, which is keyed by alert and sequence.
 */
function loggedToFire(row: LoggedFire): AlertFire {
  return {
    key: `log-${row.id}`,
    alertId: row.alertId,
    title: row.title,
    message: row.message,
    symbol: row.symbol,
    exchange: row.exchange,
    ...(typeof row.price === 'number' ? { price: row.price } : {}),
    firedAt: row.firedAt ?? 0,
    delivered: row.delivered,
  }
}

function readArmed(): boolean {
  try {
    return localStorage.getItem(ARMED_KEY) === '1'
  } catch {
    return false
  }
}

/**
 * What a linked grid agrees on. The engine keeps the three independent, so the
 * control does too: a trader watching one instrument across four timeframes
 * wants crosshair and time linked and the symbol emphatically not, while a
 * sector grid wants the opposite.
 *
 * Crosshair and time default on and symbol defaults off, which is the reading
 * that never surprises: linking the pointer costs nothing, and silently
 * replacing the instrument in three panes because you changed one is a bad way
 * to learn a feature exists. With a single pane a group of one does nothing, so
 * the defaults are invisible until a grid makes them useful.
 */
interface SyncState {
  crosshair: boolean
  viewport: boolean
  symbol: boolean
  interval: boolean
}
const SYNC_DEFAULT: SyncState = { crosshair: true, viewport: true, symbol: false, interval: false }

/** A preset's own split, which a layout opens with until somebody drags it. */
function presetWeights(preset: LayoutPreset): GridWeights {
  return { columns: parseTracks(preset.cols), rows: parseTracks(preset.rows) }
}

function readSync(): SyncState {
  try {
    const raw = localStorage.getItem(SYNC_KEY)
    if (!raw) return SYNC_DEFAULT
    const p = JSON.parse(raw) as Partial<SyncState>
    return {
      crosshair: p.crosshair ?? SYNC_DEFAULT.crosshair,
      viewport: p.viewport ?? SYNC_DEFAULT.viewport,
      symbol: p.symbol ?? SYNC_DEFAULT.symbol,
      interval: p.interval ?? SYNC_DEFAULT.interval,
    }
  } catch {
    return SYNC_DEFAULT
  }
}

export default function Trading() {
  const account = useAuthStore((state) =>
    state.isAuthenticated ? (state.user?.username ?? null) : null
  )
  return <TradingWorkspace key={account ?? 'signed-out'} account={account} />
}

function TradingWorkspace({ account }: { account: string | null }) {
  const workspaceCatalog = useChartWorkspaceCatalog(account)
  const workspacePending = useRef(false)
  const visibleGrid = useRef<PreparedChartGrid | null>(null)
  const [activeWorkspaceId, setActiveWorkspaceId] = useState<string | null>(null)
  const savedWorkspaceSnapshot = useRef<WorkspacePayload | undefined>(undefined)
  const [workspaceMessage, setWorkspaceMessage] = useState('Unsaved')
  const [saveStamp, setSaveStamp] = useState(0)
  const restoreAttempted = useRef(false)
  const [layoutId, setLayoutId] = useState(() => {
    const saved = localStorage.getItem(LAYOUT_KEY)
    return LAYOUTS.some((l) => l.id === saved) ? (saved as string) : 'single'
  })
  const [sync, setSync] = useState<SyncState>(readSync)
  /**
   * One-Click for the whole workspace. Every pane follows it, like sync: the
   * on-chart Buy in one pane must not fire while the same button in the next
   * pane asks first.
   */
  const [armed, setArmed] = useState<boolean>(readArmed)
  /**
   * One group for the whole workspace, created once and kept for the life of
   * the page. Panes join it as their charts are built and re-join after every
   * rebuild, so changing a layout, theme or chart type does not quietly drop a
   * pane out of the group it still thinks it belongs to.
   */
  const [linkGroup, setLinkGroup] = useState<LinkGroup | null>(null)

  const [apiKey, setApiKey] = useState<string | null>(null)
  const [wsUrl, setWsUrl] = useState<string | null>(null)
  const [noApiKey, setNoApiKey] = useState(false)

  /* ── one drawing rail for every pane ─────────────────────────────────── */
  const [tool, setTool] = useState<string | null>(null)
  const [magnet, setMagnet] = useState<MagnetMode>('off')
  const [stay, setStay] = useState(false)
  /** A tool held by a double-click on the rail, until Escape or another pick. */
  const [latched, setLatched] = useState(false)
  // Folded or not, remembered beside the rail's other choices. The rail stays
  // mounted while folded, so the armed tool, the drawings and the chords carry
  // on; a tool armed by its chord does not unfold it. The chart's right-click
  // "Hide drawing tools" folds it the same way.
  const [showRail, setShowRail] = useState(readRailShown)
  useEffect(() => {
    try {
      localStorage.setItem(RAIL_FOLDED_KEY, showRail ? '0' : '1')
    } catch {
      // Storage refused: the fold holds for this visit.
    }
  }, [showRail])
  const [stats, setStats] = useState<DrawStats>(NO_DRAW)
  // Undo / delete act on the pane you last drew in; arming a tool hits them all,
  // so whichever pane you click next is the one that gets the shape.
  const activeRef = useRef<TradingTerminal | null>(null)

  /* ── side panels ─────────────────────────────────────────────────────── */
  const [panel, setPanel] = useState<PanelId | null>(() => {
    const saved = localStorage.getItem(PANEL_KEY)
    // Checked against the rail's own list rather than a second copy of it, so
    // a panel added or renamed there cannot leave this reading a stale name.
    return isPanelId(saved) ? saved : null
  })
  /**
   * A script the chart has asked to show the source of, or null.
   *
   * Set by the braces button on a study's legend row, cleared by the panel the
   * moment it opens the file. It lives here rather than in the panel because
   * the panel is unmounted while another one is up: the request has to survive
   * long enough to bring the panel back.
   */
  const [scriptSource, setScriptSource] = useState<string | null>(null)
  /**
   * A strategy the editor asked to have tested, until the backtest panel takes
   * it. Held on the page rather than passed straight across, because the panel
   * is not mounted while the editor is showing and the request has to outlive
   * the switch between them.
   */
  const [backtestFile, setBacktestFile] = useState<string | null>(null)
  /** The chart the Backtest panel's marks are on, so clearing reaches it. */
  const backtestMarked = useRef<TradingTerminal | null>(null)
  const showScriptSource = useCallback((file: string) => {
    setScriptSource(file)
    setPanel('scripts')
  }, [])
  /**
   * The bottom dock: which book is open under the grid, or null for the
   * collapsed strip. Page-level like the side panels, and for the same
   * reason: the books span every symbol, so they belong to no one pane.
   */
  const [dock, setDock] = useState<DockTab | null>(readDockTab)
  /** A phone draws the tab bar under the work area; every other width keeps the rail and the strip. */
  const phone = useMediaQuery(PHONE_QUERY)
  /**
   * Which pane a panel click loads into, and whose instrument the watchlist
   * highlights. The first pane until the user touches another, so a click in
   * the panel does something sensible before any pane has been focused.
   */
  const [focusedPane, setFocusedPane] = useState('p0')
  /**
   * Bumped whenever what `readChartContext` would answer has changed.
   *
   * A panel acting on the chart needs its instrument and its timeframe, and the
   * chart is not a React value: it is a library holding its own state, so there
   * is nothing to depend on. The only way to notice a change was to read it on
   * a timer, a question asked every second and answered differently a few times
   * a day.
   *
   * Three things change the answer and all three are already known here: the
   * focused pane, that pane's symbol, and its timeframe. A counter is enough,
   * because the panels re-read the context themselves and only need telling
   * that it is worth re-reading.
   */
  const [chartRevision, setChartRevision] = useState(0)
  const noteChartChanged = useCallback(() => setChartRevision((at) => at + 1), [])
  const [toolbarHost, setToolbarHost] = useState<HTMLDivElement | null>(null)
  const [paneSymbols, setPaneSymbols] = useState<Record<string, string | null>>({})
  const [paneObjects, setPaneObjects] = useState<Record<string, ChartObjects>>({})
  const [paneAlerts, setPaneAlerts] = useState<Record<string, AlertsView>>({})
  /**
   * Every alert that has fired, oldest first.
   *
   * Read back from the server on load and added to as firings happen. Alerts
   * are still evaluated by the chart that is open, so nothing fires because of
   * this list; what the server keeps is the history, which is the part a closed
   * tab used to take with it. Capped in the page as well as on the server,
   * because a repeating alert on a one-minute chart left running all day is a
   * list nobody reads and memory nobody gets back.
   */
  const [alertLog, setAlertLog] = useState<AlertFire[]>([])
  /**
   * Bumped whenever an alert changes.
   *
   * The controller is mutable and its `list()` hands back a copy, so nothing in
   * React knows that a drag, a Delete key or a firing has made the rendered
   * list stale. This is what says so.
   */
  const [alertRevision, setAlertRevision] = useState(0)
  /**
   * Every live pane's terminal, keyed by pane id.
   *
   * activeRef alone is not enough: it is only set once the user has clicked
   * into a pane, so on a fresh page load the panels had nothing to act on and
   * their search returned no results at all. This is populated as each pane
   * builds, so the panels work from the first paint.
   */
  const terminalsRef = useRef<Record<string, TradingTerminal | null>>({})
  /** The bottom bar once its code has loaded; told when a pane finishes loading. */
  const bottomBar = useRef<BottomBarControl | null>(null)
  const layoutIdRef = useRef(layoutId)
  // Updated after each commit, ahead of every effect, rather than during render,
  // which React may throw away before it reaches the screen.
  useInsertionEffect(() => {
    layoutIdRef.current = layoutId
  })
  const replayCoordinator = useRef<WorkspaceReplayCoordinator | null>(null)
  const [replaySnapshot, setReplaySnapshot] = useState<WorkspaceReplaySnapshot>({
    phase: 'idle',
    scope: 'focused',
    ownerId: null,
    state: null,
  })
  const replaySnapshotRef = useRef(replaySnapshot)
  const [replayError, setReplayError] = useState<string | null>(null)
  const [confirmReplayExit, setConfirmReplayExit] = useState(false)
  /**
   * The start bar under the pointer while one is chosen, for the replay bar's
   * label. A listener set here rather than page state, so a crosshair sweep
   * re-renders the bar alone and not every pane. Held by the page because the
   * bar subscribes before the coordinator below exists.
   */
  const replayPickListeners = useRef(new Set<() => void>())
  const replayPick = useRef<ReplayPickSource>({
    subscribe: (listener) => {
      replayPickListeners.current.add(listener)
      return () => {
        replayPickListeners.current.delete(listener)
      }
    },
    time: () => {
      const owner = replaySnapshotRef.current.ownerId
      const terminal = owner ? terminalsRef.current[owner] : null
      return terminal?.replayPickingBar() ? (terminal.replayPickBar()?.time ?? null) : null
    },
  }).current
  const replayPaneIds = useCallback(
    () =>
      visibleGrid.current
        ? visibleGrid.current.payload.panes.map((pane) => pane.id)
        : (LAYOUTS.find((item) => item.id === layoutIdRef.current) ?? LAYOUTS[0]).cells.map(
            (_, index) => `p${index}`
          ),
    []
  )
  const updateReplayMembers = useCallback(() => {
    replayCoordinator.current?.setMembers(
      replayPaneIds().flatMap((id) => {
        const terminal = terminalsRef.current[id]
        return terminal ? [{ id, terminal }] : []
      })
    )
  }, [replayPaneIds])
  useEffect(() => {
    let current = true
    const coordinator = new WorkspaceReplayCoordinator({
      onChange: (snapshot) => {
        replaySnapshotRef.current = snapshot
        if (current) {
          setReplaySnapshot(snapshot)
          if (snapshot.phase !== 'active') setConfirmReplayExit(false)
        }
      },
      onError: (error) => {
        if (current)
          setReplayError(error instanceof Error ? error.message : 'Unable to replay this workspace')
      },
    })
    replayCoordinator.current = coordinator
    const offPick = coordinator.subscribePick(() => {
      for (const listener of [...replayPickListeners.current]) listener()
    })
    updateReplayMembers()
    return () => {
      current = false
      offPick()
      coordinator.destroy()
      if (replayCoordinator.current === coordinator) replayCoordinator.current = null
    }
  }, [updateReplayMembers])
  const stopWorkspaceReplay = useCallback(() => {
    setConfirmReplayExit(false)
    replayCoordinator.current?.stop()
  }, [])
  const requestReplayExit = useCallback(() => {
    if (replaySnapshotRef.current.phase === 'active') setConfirmReplayExit(true)
    else stopWorkspaceReplay()
  }, [stopWorkspaceReplay])
  const startWorkspaceReplay = useCallback(
    (paneId: string) => {
      if (workspacePending.current) return
      setReplayError(null)
      const coordinator = replayCoordinator.current
      if (!coordinator) return
      if (coordinator.state().phase !== 'idle') requestReplayExit()
      else {
        if (replayPaneIds().some((id) => !terminalsRef.current[id])) {
          setReplayError('Every visible chart must be ready before replay')
          return
        }
        updateReplayMembers()
        coordinator.start(paneId)
      }
    },
    [replayPaneIds, requestReplayExit, updateReplayMembers]
  )

  const noteTerminal = useCallback(
    (paneId: string, terminal: TradingTerminal | null) => {
      if (visibleGrid.current) return
      if (terminal) terminalsRef.current[paneId] = terminal
      else {
        if (activeRef.current === terminalsRef.current[paneId]) activeRef.current = null
        delete terminalsRef.current[paneId]
      }
      updateReplayMembers()
    },
    [updateReplayMembers]
  )

  const noteAlerts = useCallback((paneId: string, view: AlertsView | null) => {
    setPaneAlerts((previous) => {
      if (view) {
        if (previous[paneId] === view) return previous
        return { ...previous, [paneId]: view }
      }
      if (!(paneId in previous)) return previous
      const next = { ...previous }
      delete next[paneId]
      return next
    })
    setAlertRevision((n) => n + 1)
  }, [])

  const noteAlertFired = useCallback((fire: AlertFire) => {
    setAlertLog((previous) =>
      previous.length < ALERT_LOG_LIMIT
        ? [...previous, fire]
        : [...previous.slice(previous.length - ALERT_LOG_LIMIT + 1), fire]
    )
  }, [])

  /**
   * The history from before this tab was opened.
   *
   * Once, on load. Not on every panel open: the rows a trader is watching for
   * arrive live through `noteAlertFired`, so refetching would only replace a
   * list that is already correct, and it would do it while they are reading it.
   */
  useEffect(() => {
    let cancelled = false
    void fetchLog().then((fires) => {
      if (cancelled) return
      // The server answers newest first and this list is oldest first, which is
      // what the panel reverses for display.
      setAlertLog((live) => [...fires.map(loggedToFire).reverse(), ...live])
    })
    return () => {
      cancelled = true
    }
  }, [])

  const clearAlertLog = useCallback(() => {
    // Emptied here first: the button has to answer immediately, and the rows
    // are a log rather than anything a decision rests on.
    setAlertLog([])
    void clearLog().then((cleared) => {
      if (!cleared) {
        showToast.error('The log could not be cleared. It will be back on the next reload.')
      }
    })
  }, [])

  const noteObjects = useCallback((paneId: string, objects: ChartObjects | null) => {
    setPaneObjects((previous) => {
      if (objects) {
        if (previous[paneId] === objects) return previous
        return { ...previous, [paneId]: objects }
      }
      if (!(paneId in previous)) return previous
      const next = { ...previous }
      delete next[paneId]
      return next
    })
  }, [])

  /** The pane a panel acts on: the focused one, else any pane that is up. */
  const panelTarget = useCallback(
    () =>
      workspacePending.current
        ? null
        : (terminalsRef.current[focusedPane] ??
          activeRef.current ??
          Object.values(terminalsRef.current)[0] ??
          null),
    [focusedPane]
  )

  /**
   * Put a backtest's fills on the chart, or clear them with an empty list.
   *
   * The marks live on one chart. Clearing goes to that chart, wherever focus
   * has moved since; a new run on another chart takes the old marks down
   * first, so none are left behind with nothing pointing at them. The
   * Backtest panel and the assistant's backtest card share it, so the chart
   * holds one run's marks at a time.
   */
  const markBacktest = useCallback(
    (markers: readonly unknown[], owner?: { file: string; onCleared: () => void }) => {
      const marked = backtestMarked.current
      const target = markers.length > 0 ? panelTarget() : (marked ?? panelTarget())
      if (marked && marked !== target) marked.setBacktestMarkers([])
      const ok =
        target?.setBacktestMarkers(
          markers as never,
          owner ? { indicatorId: idForScript(owner.file), onCleared: owner.onCleared } : null
        ) ?? false
      backtestMarked.current = ok && markers.length > 0 ? target : null
      return ok
    },
    [panelTarget]
  )

  const focusPane = useCallback(
    (t: TradingTerminal | null, paneId?: string) => {
      if (workspacePending.current) return
      activeRef.current = t
      if (visibleGrid.current && t) {
        setMagnet(t.drawStats().magnetMode)
        setStay(t.drawStats().stay)
      }
      if (paneId) {
        setFocusedPane(paneId)
        // The context follows the focused pane, so focusing another one changes
        // the answer without any chart having changed.
        noteChartChanged()
      }
      if (t) setStats(t.drawStats())
    },
    [noteChartChanged]
  )

  const noteSymbol = useCallback(
    (paneId: string, key: string | null) => {
      setPaneSymbols((prev) => (prev[paneId] === key ? prev : { ...prev, [paneId]: key }))
      noteChartChanged()
      // A pane on a preset range shows the same span of its new bars.
      const terminal = terminalsRef.current[paneId]
      if (terminal && !workspacePending.current) bottomBar.current?.paneLoaded(terminal)
    },
    [noteChartChanged]
  )

  /**
   * Load an instrument chosen in a side panel.
   *
   * Panels are page-level and panes are not, so the click has to be routed to
   * one. It goes to the pane the user last touched -- the same pane the drawing
   * rail acts on, so "the pane I am working in" means one thing everywhere.
   */
  const sendToFocusedPane = useCallback(
    (row: SearchRow) => {
      stopWorkspaceReplay()
      void panelTarget()?.loadSymbol(row)
    },
    [panelTarget, stopWorkspaceReplay]
  )

  /**
   * Whether any pane is replaying, or picking a bar to replay from. The
   * dock's actions go to the broker at the live price, and the chart already
   * refuses every order route while a replayed session is on screen; a
   * Cancel in the dock under that chart has to refuse in the same breath.
   * Any pane, not just the focused one: the dock is page-level and the
   * replayed chart is on screen whichever pane it is in.
   */
  const tradingLocked = useCallback(
    () =>
      workspacePending.current ||
      replaySnapshotRef.current.phase !== 'idle' ||
      Object.values(terminalsRef.current).some(
        (t) =>
          t !== null &&
          (t.replayActive() ||
            t.replayPickingBar() ||
            t.replayLoadingBars() ||
            t.dataUnavailable() ||
            t.alertDialogOpen())
      ),
    []
  )

  /** Bound to the focused pane so panel search returns broker-supported rows. */
  const searchFromFocusedPane = useCallback(
    (query: string, exchange?: string, limit?: number) =>
      panelTarget()?.search(query, exchange, limit) ?? Promise.resolve([]),
    [panelTarget]
  )

  /**
   * The agent's two ends, both resolved through `panelTarget` at call time.
   *
   * That is what makes the chart context fresh: the pane is looked up when the
   * message is sent, not when the panel mounted, so loading a symbol and then
   * asking about it asks about the symbol that is there. It also means the
   * agent follows the focused pane in a grid layout, the same way the
   * watchlist and the option chain already do.
   */
  const readChartContext = useCallback(() => panelTarget()?.chartContext() ?? null, [panelTarget])

  const applyChartCommands = useCallback(
    (commands: AgentChartCommand[]) => {
      stopWorkspaceReplay()
      void panelTarget()?.applyChartCommands(commands)
    },
    [panelTarget, stopWorkspaceReplay]
  )

  /**
   * The focused pane as a PNG, for the agent composer's screenshot item.
   *
   * The same capture the camera menu's save and copy use, so what the model is
   * shown is exactly what saving would have produced: the interaction-only
   * overlays taken down, the OHLC readout painted in.
   */
  const captureChart = useCallback(
    () => panelTarget()?.snapshotPng() ?? Promise.resolve(null),
    [panelTarget]
  )
  // The same rule the objects panel follows: the focused pane when it has
  // alerts, else whichever pane does, so the panel is useful before the trader
  // has clicked into a chart.
  const alertsPaneId = paneAlerts[focusedPane]
    ? focusedPane
    : (Object.keys(paneAlerts)[0] ?? focusedPane)
  const alertsPaneNumber = visibleGrid.current
    ? visibleGrid.current.payload.panes.findIndex((pane) => pane.id === alertsPaneId) + 1
    : Number(alertsPaneId.slice(1)) + 1
  const alertsPaneLabel = `Pane ${alertsPaneNumber}${
    paneSymbols[alertsPaneId] ? ` · ${paneSymbols[alertsPaneId]}` : ''
  }`
  /**
   * Open the alert editor, on a new alert or on one already in the list.
   *
   * The editor is a dialog the pane owns, because it needs the instrument's
   * tick and the drawing tier as they are at the moment it opens. The page asks
   * for it rather than rendering it, which is why this goes through the
   * terminal instead of setting state here.
   */
  const openAlertEditor = useCallback(
    (alertId?: string) => {
      void panelTarget()?.openAlerts(undefined, alertId)
    },
    [panelTarget]
  )

  const objectsPaneId = paneObjects[focusedPane]
    ? focusedPane
    : (Object.keys(paneObjects)[0] ?? focusedPane)
  const objectsPaneNumber = visibleGrid.current
    ? visibleGrid.current.payload.panes.findIndex((pane) => pane.id === objectsPaneId) + 1
    : Number(objectsPaneId.slice(1)) + 1
  const objectsPaneLabel = `Pane ${objectsPaneNumber}${
    paneSymbols[objectsPaneId] ? ` · ${paneSymbols[objectsPaneId]}` : ''
  }`
  const railStats: DrawStats = {
    ...stats,
    tool,
    magnet: magnet !== 'off',
    magnetMode: magnet,
    stay,
  }
  /**
   * A pane's drawing state, for the rail. When the pane being drawn in drops
   * its tool (the shape is placed and nothing holds the tool, or Escape ended
   * the eraser there), the rail and every other pane return to the cursor
   * with it, rather than the rail showing a tool no pane is using.
   */
  const onPaneDrawStats = useCallback((value: DrawStats) => {
    setStats(value)
    if (activeRef.current?.drawStats().tool === null) {
      setTool(null)
      setLatched(false)
    }
  }, [])
  /** Pick a tool from the rail; `latch` holds it after each placement until Escape. */
  const pickTool = useCallback((id: string | null, latch = false) => {
    setTool(id)
    setLatched(id !== null && latch)
  }, [])
  /**
   * Hand a key event to the focused pane; it reports whether the drawing tier
   * claimed it, as a chord arming a tool or as an edit of the selection
   * (delete, duplicate, a nudge). Both tables ship with the lazily loaded
   * tier, so the terminal -- not this page and not the rail -- can answer.
   */
  const onDrawKey = useCallback((e: KeyboardEvent) => {
    if (workspacePending.current) return false
    const t = activeRef.current
    if (!t || !t.handleDrawKey(e)) return false
    setTool(t.drawStats().tool)
    setStats(t.drawStats())
    return true
  }, [])

  /**
   * Ctrl+Z, Ctrl+Y and Ctrl+Shift+Z walk the focused chart's undo timeline:
   * drawings, studies, panes, scales, the chart type and the interval, in the
   * order they were made. Captured on the window so it is one press whether
   * the drawing rail is shown or not, and never taken from a field, a dialog,
   * an open menu or the order ticket (chartMayTakeKey). Nothing on the
   * timeline is an order, so no press can place, change or cancel one.
   */
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const direction = historyChord(e)
      if (!direction || e.repeat || workspacePending.current) return
      if (!chartMayTakeKey(e)) return
      const t = activeRef.current
      if (!t) return
      e.preventDefault()
      e.stopPropagation()
      t.historyPress(direction)
      setStats(t.drawStats())
    }
    window.addEventListener('keydown', onKey, { capture: true })
    return () => window.removeEventListener('keydown', onKey, { capture: true })
  }, [])

  /** The dock fills this; each chart's right-click menu reads it as it opens. */
  const orderBridge = useRef<ChartOrderBridgeRef['current']>(null)

  const act = (fn: (t: TradingTerminal) => void) => {
    if (workspacePending.current) return
    const t = activeRef.current
    if (!t) return
    fn(t)
    setStats(t.drawStats())
  }

  useEffect(() => {
    localStorage.setItem(LAYOUT_KEY, layoutId)
  }, [layoutId])

  useEffect(() => {
    if (panel) localStorage.setItem(PANEL_KEY, panel)
    else localStorage.removeItem(PANEL_KEY)
  }, [panel])

  useEffect(() => {
    writeDockTab(dock)
  }, [dock])

  useEffect(() => {
    try {
      localStorage.setItem(ARMED_KEY, armed ? '1' : '0')
    } catch {
      // Storage refused (private mode, quota): the switch still works for
      // this visit, it just does not survive a reload.
    }
  }, [armed])

  /**
   * Escape closes the open panel, the way it disarms a drawing tool. Without
   * it the only way back to a full-width chart is a 32px target in the corner.
   *
   * Closing the panel is the LAST thing Escape should do, so this yields twice:
   *
   * - to any open Radix surface. Checking only the scroll lock and role=dialog
   *   missed the non-modal ones: the option chain's underlying combobox is a
   *   Popover, which sets neither, so dismissing the search closed the whole
   *   panel underneath it.
   * - to an armed drawing tool, which DrawingRail disarms on the same key
   *   without stopping propagation. One Escape did both.
   *
   * The bottom dock slots in after those two and before the panel, but only
   * while it is the topmost thing with focus: focus is inside it, or it is
   * the only thing open. escapeTarget holds that rule.
   */
  useEffect(() => {
    if (!panel && !dock) return
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== 'Escape') return
      if (tool) return
      // Never steal Escape from a field, the way DrawingRail does not.
      const target = e.target as HTMLElement | null
      if (
        target &&
        (target.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(target.tagName))
      ) {
        return
      }
      if (document.body.hasAttribute('data-scroll-locked')) return
      if (
        document.querySelector(
          '[data-trading-dialog-open="true"],' +
            '[data-state="open"][role="dialog"],' +
            '[data-state="open"][data-slot="popover-content"],' +
            '[data-state="open"][role="menu"],' +
            '[data-state="open"][role="listbox"]'
        )
      ) {
        return
      }
      const dockEl = document.getElementById(DOCK_ID)
      const closes = escapeTarget({
        dock: dock !== null,
        panel: panel !== null,
        // A phone draws an open book over the panel, so the book is the top
        // layer there wherever focus is, the tab bar included.
        focusInDock: phone || (!!dockEl && dockEl.contains(document.activeElement)),
      })
      if (closes === 'dock') setDock(null)
      else if (closes === 'panel') setPanel(null)
    }
    // Capture sees an open pane dialog before that dialog's own window-level
    // Escape listener unmounts it. In bubble order the dialog could disappear
    // first, making this handler also close the panel underneath it.
    window.addEventListener('keydown', onKey, { capture: true })
    return () => window.removeEventListener('keydown', onKey, { capture: true })
  }, [panel, dock, tool, phone])

  useEffect(() => {
    localStorage.setItem(SYNC_KEY, JSON.stringify(sync))
    // setOptions, not a rebuild: the engine clears the linked crosshairs when
    // that switch goes off and converges the group on its agreed symbol when
    // the symbol switch comes on, neither of which a fresh group would do.
    linkGroup?.setOptions(sync)
    visibleGrid.current?.linkGroup.setOptions(sync)
  }, [sync, linkGroup])

  useEffect(() => {
    // Setup owns the group so an effect restart cannot reuse a destroyed one.
    const group = createLinkGroup()
    setLinkGroup(group)
    return () => group.destroy()
  }, [])

  // Fetch the API key + WS URL once; every pane shares them.
  // react-doctor-disable-next-line react-doctor/no-fetch-in-effect -- runs once on mount, and the alive flag the cleanup clears drops a reply that lands after unmount
  useEffect(() => {
    let alive = true
    ;(async () => {
      try {
        const [keyRes, cfgRes] = await Promise.all([
          fetch('/api/websocket/apikey').then(readJsonReply),
          fetch('/api/websocket/config').then(readJsonReply),
        ])
        if (!alive) return
        if (keyRes.status !== 'success') {
          setNoApiKey(true)
          return
        }
        setApiKey(keyRes.api_key)
        setWsUrl(cfgRes.websocket_url || 'ws://127.0.0.1:8765')
      } catch {
        if (alive) setNoApiKey(true)
      }
    })()
    return () => {
      alive = false
    }
  }, [])

  const layout = LAYOUTS.find((l) => l.id === layoutId) ?? LAYOUTS[0]
  /**
   * The unnamed grid's split. Read once per layout from this browser, and held
   * here while a divider is dragged so the charts follow the pointer before
   * anything is written.
   */
  const storedWeights = useMemo(
    () => readGridWeights(localStorage, layout.id, presetWeights(layout)),
    [layout]
  )
  const [liveWeights, setLiveWeights] = useState<{ id: string; weights: GridWeights } | null>(null)
  const gridWeights = liveWeights?.id === layout.id ? liveWeights.weights : storedWeights
  const keepGridWeights = (weights: GridWeights) => {
    setLiveWeights({ id: layout.id, weights })
    writeGridWeights(localStorage, layout.id, weights, presetWeights(layout))
    noteWorkspaceChanged()
  }
  /** The preset with the dragged split, which is what a save captures. */
  const sizedLayout: LayoutPreset = {
    ...layout,
    cols: tracksTemplate(gridWeights.columns),
    rows: tracksTemplate(gridWeights.rows),
  }

  const lockWorkspace = useCallback(
    (pending: boolean) => {
      if (pending) stopWorkspaceReplay()
      workspacePending.current = pending
      for (const terminal of Object.values(terminalsRef.current)) {
        terminal?.setWorkspaceTransitionLocked(pending)
        if (pending) terminal?.setArmed(false)
      }
    },
    [stopWorkspaceReplay]
  )
  const publishWorkspace = useCallback(
    (grid: PreparedChartGrid) => {
      visibleGrid.current = grid
      terminalsRef.current = Object.fromEntries(grid.terminals)
      updateReplayMembers()
      setPaneSymbols(Object.fromEntries(grid.symbols))
      setPaneObjects(Object.fromEntries(grid.objects))
      const focused = grid.terminals.get(grid.payload.activePaneId) ?? null
      activeRef.current = focused
      setFocusedPane(grid.payload.activePaneId)
      setSync(grid.payload.sync)
      setArmed(false)
      setTool(null)
      setLatched(false)
      const draw = focused?.drawStats() ?? NO_DRAW
      setStats(draw)
      setMagnet(draw.magnetMode)
      setStay(draw.stay)
    },
    [updateReplayMembers]
  )
  const workspace = useWorkspaceGridTransition(account, publishWorkspace, lockWorkspace)

  const bindAlertRuntime = (
    terminals: Iterable<[string, TradingTerminal | null]>,
    workspaceId: string | null,
    mode: 'restore' | 'seed'
  ) => {
    for (const [paneId, terminal] of terminals) {
      terminal?.setAlertRuntimeScope(
        account && workspaceId ? alertRuntimeKey(account, workspaceId, paneId) : null,
        mode
      )
    }
  }

  const captureWorkspace = () => {
    if (workspacePending.current) throw new Error('Wait for the workspace to finish loading')
    if (replaySnapshotRef.current.phase !== 'idle')
      throw new Error('Stop replay before saving the workspace')
    if (visibleGrid.current) return visibleGrid.current.capture(focusedPane, sync)
    const panes = layout.cells.map((_, index) => {
      const id = `p${index}`,
        terminal = terminalsRef.current[id]
      if (!terminal) throw new Error('Every chart must be ready before saving')
      return terminal.captureWorkspacePane(id)
    })
    return capturePresetWorkspace(
      sizedLayout,
      panes,
      panes.some((pane) => pane.id === focusedPane) ? focusedPane : panes[0].id,
      sync
    )
  }
  const autosave = useWorkspaceAutosave({
    identity: activeWorkspaceId ? `${account}:${activeWorkspaceId}` : null,
    enabled: workspaceCatalog.catalog?.autosave === true,
    paused: workspace.pending || replaySnapshot.phase !== 'idle',
    isPaused: () => workspacePending.current || replaySnapshotRef.current.phase !== 'idle',
    capture: captureWorkspace,
    save: async (payload) => {
      if (!activeWorkspaceId) throw new Error('Save this workspace with a name first')
      await workspaceCatalog.run((repository) =>
        repository.saveWorkspace(activeWorkspaceId, payload)
      )
    },
  })
  useEffect(() => {
    if (activeWorkspaceId && saveStamp > 0) {
      autosave.markSaved(savedWorkspaceSnapshot.current)
      savedWorkspaceSnapshot.current = undefined
    }
  }, [activeWorkspaceId, saveStamp, autosave.markSaved])

  /* ── the chart setup devices read ───────────────────────────────────── */

  /**
   * The named workspace each prepared grid belongs to, recorded before the
   * grid is published (and on Save As and removal), so the context read with
   * a grid is always that grid's, even before the active id has re-rendered.
   */
  const gridWorkspace = useRef(new WeakMap<PreparedChartGrid, string | null>())
  /**
   * The context on screen, from the storage the terminals on screen use: the
   * preset grid writes localStorage (also right after Save As), a prepared
   * grid its detached maps, as its named workspace or, once that was removed,
   * as a draft.
   */
  const contextOf = (grid: PreparedChartGrid | null) =>
    workspaceContext(grid !== null, grid ? (gridWorkspace.current.get(grid) ?? null) : null)
  const chartSyncContext = contextOf(visibleGrid.current)
  /** This page's last good capture of each pane, by grid and pane. */
  const lastPaneCaptures = useRef(new Map<string, WorkspacePane>())
  /**
   * One pane as the setup devices read holds it: its live capture without
   * drawings, else this page's last good capture while its instrument,
   * interval and chart type are unchanged, else its stored preferences, else
   * the document's own pane. One pane that cannot be captured never holds
   * back the rest.
   */
  const syncPane = (
    grid: string,
    id: string,
    terminal: TradingTerminal | null | undefined,
    fallback?: WorkspacePane,
    captured?: WorkspacePane
  ): WorkspacePane | null => {
    const key = `${grid}|${id}`
    if (captured) {
      lastPaneCaptures.current.set(key, captured)
      return captured
    }
    if (terminal && fallback === undefined) {
      try {
        const pane = terminal.captureWorkspacePane(id, { drawings: false })
        lastPaneCaptures.current.set(key, pane)
        return pane
      } catch {
        // Loading, failed history, replay: a fallback below stands in.
      }
    }
    const stored = terminal
      ? terminal.storedWorkspacePane(id)
      : grid === 'preset'
        ? paneFromPreferences((name) => localStorage.getItem(name), `oa-trading-${id}`, id)
        : null
    const last = lastPaneCaptures.current.get(key)
    if (
      last &&
      stored &&
      last.symbol === stored.symbol &&
      last.exchange === stored.exchange &&
      last.interval === stored.interval &&
      last.chartType === stored.chartType
    )
      return last
    return stored ?? fallback ?? null
  }
  const chartSyncSources = (): ChartSyncSources | null => {
    // Nothing until the saved workspace has had its turn to open, so the
    // first upload describes what this browser shows.
    if (!apiKey || !wsUrl || workspacePending.current || workspaceCatalog.loading) return null
    if (workspaceCatalog.catalog && !restoreAttempted.current) return null
    const grid = visibleGrid.current
    const context = contextOf(grid)
    const panes = grid
      ? grid.payload.panes.map((pane) => pane.id)
      : layout.cells.map((_, i) => `p${i}`)
    return {
      context,
      panes,
      workspace: () => {
        if (grid) {
          // Each chart captured once; one that refuses keeps the document's pane
          // and is listed in `failed`, for the fallbacks above.
          const { payload, failed } = grid.captureEach(focusedPane, sync, { drawings: false })
          return {
            ...payload,
            panes: payload.panes.map((pane, index) => {
              const own = grid.payload.panes[index] ?? pane
              const terminal = grid.terminals.get(pane.id)
              return failed.includes(pane.id)
                ? (syncPane(grid.key, pane.id, terminal, own) ?? own)
                : (syncPane(grid.key, pane.id, terminal, own, pane) ?? pane)
            }),
          }
        }
        const captured = panes.map((id) => {
          const pane = syncPane('preset', id, terminalsRef.current[id])
          if (!pane) throw new Error('A chart has no instrument yet')
          return pane
        })
        return capturePresetWorkspace(
          sizedLayout,
          captured,
          panes.includes(focusedPane) ? focusedPane : panes[0],
          sync
        )
      },
      entry: (key: EntryKey) => {
        const { context: owner, pane, instrument } = parseEntryKey(key)
        if (owner === 'grid') {
          try {
            return localStorage.getItem(gridStorageKey(key))
          } catch {
            return undefined
          }
        }
        if (owner !== context || !grid) return undefined
        const terminal = grid.terminals.get(pane)
        return terminal ? terminal.storedDrawingEntry(instrument) : undefined
      },
      timeframes: () => {
        const preferences = chartTimeframePreferences()
        return {
          version: 1,
          favorites: [...preferences.favorites()],
          custom: [...preferences.custom()],
        }
      },
      customIds: customIndicatorIds,
      gridKeys: () => gridEntryKeys(localStorage),
      contextKeys: () =>
        grid && context !== 'grid'
          ? [...grid.terminals].flatMap(([pane, terminal]) =>
              terminal
                .storedDrawingEntries()
                .map(({ instrument }) => entryKey(context, pane, instrument))
            )
          : [],
    }
  }
  const chartSync = useChartSync({
    account,
    sources: chartSyncSources,
    paused: workspace.pending || replaySnapshot.phase !== 'idle',
  })
  const changeChartSync = chartSync.changed
  /** A layout, link or save change made on the page itself, for autosave and devices alike. */
  const noteWorkspaceChanged = () => {
    autosave.changed()
    changeChartSync({ page: 'workspace' })
  }
  const noteSetupChange = useCallback(
    (pane: string, change: SetupChange) => changeChartSync({ pane, change }),
    [changeChartSync]
  )
  useEffect(
    () => chartTimeframePreferences().subscribe(() => changeChartSync({ page: 'preferences' })),
    [changeChartSync]
  )
  useEffect(
    () => subscribeCustomIndicatorIds(() => changeChartSync({ page: 'custom_ids' })),
    [changeChartSync]
  )
  const shownChartSyncContext = useRef(chartSyncContext)
  useEffect(() => {
    // A workspace opened, saved as or removed: the store on screen changed.
    if (shownChartSyncContext.current === chartSyncContext) return
    shownChartSyncContext.current = chartSyncContext
    // react-doctor-disable-next-line react-doctor/no-adjust-state-on-prop-change -- this tells the chart-sync owner, an external system that schedules the save to other devices; it sets no state of this page
    changeChartSync({ page: 'context' })
  }, [chartSyncContext, changeChartSync])
  // Opening a workspace turns One-Click off as it starts, during render so the
  // switch is never drawn on for the workspace being opened.
  const [sawPending, setSawPending] = useState(false)
  if (workspace.pending !== sawPending) {
    setSawPending(workspace.pending)
    if (workspace.pending) setArmed(false)
  }
  const openWorkspace = async (document: WorkspaceDocument) => {
    const revision = workspaceCatalog.catalog?.revision
    await workspace.open(
      document,
      (signal) =>
        workspaceCatalog.run((repository) =>
          repository.openWorkspace(document.id, { signal, expectedRevision: revision })
        ),
      (grid) => {
        gridWorkspace.current.set(grid, document.id)
        bindAlertRuntime(grid.terminals, document.id, 'restore')
      }
    )
    setActiveWorkspaceId(document.id)
    setWorkspaceMessage('Saved')
    setSaveStamp((value) => value + 1)
  }
  const saveWorkspaceAs = async (name: string) => {
    const payload = captureWorkspace()
    const document = await workspaceCatalog.run(async (repository) => {
      const saved = await repository.createWorkspace(name, payload)
      await repository.openWorkspace(saved.id)
      return saved
    })
    savedWorkspaceSnapshot.current = payload
    if (visibleGrid.current) gridWorkspace.current.set(visibleGrid.current, document.id)
    bindAlertRuntime(Object.entries(terminalsRef.current), document.id, 'seed')
    setActiveWorkspaceId(document.id)
    setWorkspaceMessage('Saved')
    setSaveStamp((value) => value + 1)
    return document
  }
  const createWorkspace = async (name: string) => {
    const payload = capturePresetWorkspace(
      LAYOUTS[0],
      [
        {
          id: 'p0',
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
        },
      ],
      'p0',
      SYNC_DEFAULT
    )
    return prepareNewWorkspace(payload, (repository) => repository.createWorkspace(name, payload))
  }
  const prepareNewWorkspace = async (
    payload: WorkspacePayload,
    create: Parameters<typeof workspaceCatalog.run<WorkspaceDocument>>[0]
  ) => {
    let saved: WorkspaceDocument | undefined
    await workspace.open(
      payload,
      (signal) =>
        workspaceCatalog.run(async (repository) => {
          signal.throwIfAborted()
          saved = await create(repository)
          signal.throwIfAborted()
          await repository.openWorkspace(saved.id, { signal })
        }),
      (grid) => {
        if (!saved) return
        gridWorkspace.current.set(grid, saved.id)
        bindAlertRuntime(grid.terminals, saved.id, 'seed')
      }
    )
    if (!saved) throw new Error('Workspace was not saved')
    setActiveWorkspaceId(saved.id)
    setWorkspaceMessage('Saved')
    setSaveStamp((value) => value + 1)
    return saved
  }
  const changeLayout = (id: string) => {
    if (workspacePending.current) return
    const next = LAYOUTS.find((item) => item.id === id)
    if (!next) return
    stopWorkspaceReplay()
    if (!visibleGrid.current && !activeWorkspaceId) {
      if (!next.cells.some((_, index) => `p${index}` === focusedPane)) {
        focusPane(terminalsRef.current.p0 ?? null, 'p0')
      }
      setLayoutId(id)
      setWorkspaceMessage('Unsaved')
      noteWorkspaceChanged()
      return
    }
    try {
      const current = captureWorkspace()
      const panes = next.cells.map((_, index) => ({
        ...(current.panes[index] ?? current.panes[0]),
        id: `p${index}`,
      }))
      const focusedIndex = current.panes.findIndex((pane) => pane.id === focusedPane)
      const nextFocus = focusedIndex >= 0 && focusedIndex < panes.length ? `p${focusedIndex}` : 'p0'
      const payload = capturePresetWorkspace(next, panes, nextFocus, sync)
      void workspace
        .open(
          payload,
          async () => {},
          (grid) => {
            gridWorkspace.current.set(grid, activeWorkspaceId)
            bindAlertRuntime(grid.terminals, activeWorkspaceId, 'seed')
          }
        )
        .then(() => {
          setLayoutId(id)
          setWorkspaceMessage('Unsaved')
          noteWorkspaceChanged()
        })
        .catch(() => {})
    } catch (error) {
      setWorkspaceMessage(error instanceof Error ? error.message : String(error))
    }
  }
  // react-doctor-disable-next-line react-doctor/no-set-state-after-await-in-effect -- restoreAttempted is set before the first await, so this opens a workspace at most once and no two runs can overlap
  useEffect(() => {
    if (
      restoreAttempted.current ||
      workspaceCatalog.loading ||
      !workspaceCatalog.catalog ||
      !apiKey ||
      !wsUrl
    )
      return
    restoreAttempted.current = true
    const document = workspaceCatalog.catalog.workspaces.find(
      (item) => item.id === workspaceCatalog.catalog?.activeWorkspaceId
    )
    if (document) void openWorkspace(document).catch(() => {})
  })
  /**
   * A chart link from the order book, trade book or positions page.
   *
   * Applied after the saved workspace has had its turn: declared after the
   * restore above, which locks the page synchronously when it opens one, so a
   * restore can never land on top of the instrument the link asked for. The
   * parameters are dropped once applied, so a refresh keeps whatever the
   * trader has charted since.
   */
  const [searchParams, setSearchParams] = useSearchParams()
  const handledChartQuery = useRef<string | null>(null)
  useEffect(() => {
    if (!hasChartRequest(searchParams)) return
    const query = searchParams.toString()
    if (handledChartQuery.current === query) return
    if (workspacePending.current || workspaceCatalog.loading) return
    if (workspaceCatalog.catalog && !restoreAttempted.current) return
    const request = readChartRequest(searchParams)
    if (request) {
      const target = panelTarget()
      if (!target) return
      void target.whenReady().then(() => {
        if (!workspacePending.current) sendToFocusedPane(request)
      })
    }
    handledChartQuery.current = query
    setSearchParams(withoutChartRequest(searchParams), { replace: true })
  })
  /** A conversation of the agent panel the Inbox's link asked for, until the panel opens it. */
  const [panelChat, setPanelChat] = useState<number | null>(null)
  useEffect(() => {
    const asked = readPanelChat(searchParams)
    if (asked === null) return
    setPanelChat(asked)
    setPanel('agent')
    const rest = new URLSearchParams(searchParams)
    rest.delete(PANEL_CHAT_PARAM)
    setSearchParams(rest, { replace: true })
  }, [searchParams, setSearchParams])
  const panelChatOpened = useCallback(() => setPanelChat(null), [])
  const workspaceMenu = (
    <WorkspaceMenu
      {...workspaceCatalog}
      activeId={activeWorkspaceId}
      transitionPending={workspace.pending}
      cancelOpening={workspace.cancel}
      status={autosave.status}
      error={autosave.error || workspaceCatalog.error}
      saveAs={saveWorkspaceAs}
      create={createWorkspace}
      openWorkspace={openWorkspace}
      importWorkspace={(document) =>
        prepareNewWorkspace(document, async (repository) => {
          const saved = await repository.importDocument(document)
          if (saved.kind !== 'workspace') throw new Error('Expected a chart workspace')
          return saved
        })
      }
      save={async () => {
        if (!activeWorkspaceId) throw new Error('Save this workspace with a name first')
        if (replaySnapshotRef.current.phase !== 'idle')
          throw new Error('Stop replay before saving the workspace')
        noteWorkspaceChanged()
        await autosave.flush()
      }}
      onRemoved={(id) => {
        // Its drawings on the server go with it, at the next save.
        chartSync.changed({ removed: workspaceContext(true, id) })
        const grid = visibleGrid.current
        if (grid && gridWorkspace.current.get(grid) === id) gridWorkspace.current.set(grid, null)
        if (activeWorkspaceId === id) {
          bindAlertRuntime(Object.entries(terminalsRef.current), null, 'seed')
          setActiveWorkspaceId(null)
          setWorkspaceMessage('Unsaved')
        }
        if (account) {
          try {
            removeWorkspaceAlertRuntime(localStorage, account, id)
          } catch {
            setWorkspaceMessage('Workspace removed, but its alert history could not be cleared')
          }
        }
      }}
    />
  )
  const paneCount = workspace.current?.payload.panes.length ?? layout.cells.length
  const activeLayoutId = workspace.current?.payload.layout.preset ?? layoutId
  const activeLayoutLabel = LAYOUTS.find((item) => item.id === activeLayoutId)?.label ?? 'Custom'

  const chartIds =
    workspace.current?.geometry.panes.map((pane) => pane.id) ??
    layout.cells.map((_, index) => `p${index}`)

  /**
   * Workspace controls share one row with the selected chart's controls.
   *
   * Which chart the row drives is chosen here too, under the layouts, once
   * there is more than one chart to choose between. It used to be a "Chart 1"
   * button of its own at the head of the row, which on a single chart was a
   * label for the only chart there is. Clicking a chart still selects it, and
   * the selected chart's frame carries the accent, so the row needs no word
   * to say which one it is driving.
   */
  const layoutPicker = (
    <DropdownMenu>
      <Tip
        tip={{
          title: `Layout: ${activeLayoutLabel}`,
          sub: 'How many charts, and how they sit. Drag the gap between two charts to resize them; double-click the gap to put the sizes back.',
        }}
      >
        <DropdownMenuTrigger asChild>
          <button
            type="button"
            className={cn(TB_BTN, TB_ICON)}
            data-workspace-control
            aria-label={`Chart layout: ${activeLayoutLabel}`}
          >
            <LayoutGrid className="h-4 w-4" strokeWidth={lineStroke24(16)} />
          </button>
        </DropdownMenuTrigger>
      </Tip>
      <DropdownMenuContent align="start" className="w-56" data-workspace-control>
        <div className="grid grid-cols-4 gap-1 p-1">
          {LAYOUTS.map((l) => (
            <DropdownMenuItem
              key={l.id}
              onSelect={() => changeLayout(l.id)}
              title={l.label}
              className={cn(
                'flex aspect-square flex-col items-center justify-center gap-1 rounded-md border p-0',
                // The current preset keeps its accent edge while it has focus,
                // and takes the menu's own focus ground like every other tile,
                // so the keyboard can always see where it is.
                l.id === layoutId
                  ? 'border-brand bg-brand-soft text-brand'
                  : 'border-line text-text-2 focus:text-foreground'
              )}
            >
              <LayoutGlyph preset={l} />
              <span
                className={cn(
                  'font-mono text-xs leading-4 font-medium',
                  l.id === layoutId ? 'text-brand' : 'text-text-3'
                )}
              >
                {l.cells.length}
              </span>
            </DropdownMenuItem>
          ))}
        </div>
        {chartIds.length > 1 && (
          <>
            <DropdownMenuSeparator />
            <DropdownMenuLabel className="flex h-6 items-center py-0">
              Selected chart
            </DropdownMenuLabel>
            {chartIds.map((id, index) => (
              <DropdownMenuItem
                key={id}
                onSelect={() => focusPane(terminalsRef.current[id] ?? null, id)}
                className={cn(
                  'h-7 text-xs',
                  // The accent text keeps saying this is the selected chart
                  // while it has focus, and a ring shows the keyboard where it
                  // is: the menu's focus ground alone sits too close to the
                  // selected ground to be seen.
                  id === focusedPane &&
                    'bg-brand-soft text-brand focus:text-brand focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-ring focus-visible:outline-solid'
                )}
              >
                Chart {index + 1}
                {paneSymbols[id] ? ': ' : ''}
                {paneSymbols[id] && <span className="font-mono">{paneSymbols[id]}</span>}
              </DropdownMenuItem>
            ))}
          </>
        )}
        {/* Only once a device reads charts: without one there is nothing to send. */}
        {chartSync.devicesReading && (
          <>
            <DropdownMenuSeparator />
            <DropdownMenuItem
              className="px-2 py-1.5 text-xs"
              onSelect={() => void chartSync.mirror()}
            >
              Send this browser's charts to your devices
            </DropdownMenuItem>
          </>
        )}
      </DropdownMenuContent>
    </DropdownMenu>
  )

  /**
   * Chart sync, beside the layout picker because the two describe the same
   * thing: how the panes relate to each other. Page-level, so only pane zero
   * carries it.
   *
   * The trigger lights up only while something is actually linked, and it is
   * disabled outright on a single-pane layout. A group of one has nobody to
   * sync with, so an inviting control there would promise something it cannot
   * do; disabled with its state still readable is the honest version.
   */
  const syncOn = sync.crosshair || sync.viewport || sync.symbol || sync.interval
  const syncPicker = (
    <DropdownMenu>
      <Tip
        tip={{
          title:
            paneCount < 2
              ? 'Chart sync needs more than one chart'
              : syncOn
                ? 'Chart sync is on'
                : 'Chart sync is off',
          sub: 'Link the crosshair, time range, symbol or interval across charts',
        }}
      >
        {/* Wrapped, so the label still shows while the button is disabled. */}
        <span className="inline-flex shrink-0">
          <DropdownMenuTrigger asChild>
            <button
              type="button"
              disabled={paneCount < 2}
              className={cn(TB_BTN, TB_ICON, syncOn && paneCount > 1 && TB_ON)}
              aria-label="Chart sync"
            >
              <LinkIcon className="h-4 w-4" strokeWidth={lineStroke24(16)} />
            </button>
          </DropdownMenuTrigger>
        </span>
      </Tip>
      <DropdownMenuContent align="start" className="w-56">
        <DropdownMenuLabel className="flex h-6 items-center py-0">
          Sync across panes
        </DropdownMenuLabel>
        {(
          [
            ['crosshair', 'Crosshair', 'Mirror the hovered bar'],
            ['viewport', 'Time range', 'Mirror pan and zoom'],
            ['symbol', 'Symbol', 'Load the same instrument everywhere'],
            ['interval', 'Interval', 'Use the same interval where supported'],
          ] as const
        ).map(([key, label, hint]) => (
          // A label, not a button, and the row carries no click handler of its
          // own. A <button> wrapping a checkbox is invalid HTML and behaves
          // exactly as badly as that suggests: the row handler and the input's
          // own change both fire, the switch toggles twice, and it appears to
          // do nothing at all. The label forwards a click on the text to the
          // input, so every part of the row toggles it exactly once.
          //
          // Independent switches keep the menu open while they are set.
          <label
            key={key}
            className="flex w-full cursor-pointer items-start gap-2 rounded-sm px-2 py-1 text-left text-xs leading-4 transition-colors duration-120 ease-out hover:bg-pressed motion-reduce:transition-none max-md:py-2"
          >
            <TickBox
              checked={sync[key]}
              onChange={(next) => {
                if (key === 'symbol' || key === 'interval') stopWorkspaceReplay()
                setSync((p) => ({ ...p, [key]: next }))
                noteWorkspaceChanged()
              }}
              label={label}
              className="mt-0.5"
            />
            <span className="min-w-0 flex-1">
              <span className="block font-medium text-foreground">{label}</span>
              <span className="block text-text-2">{hint}</span>
            </span>
          </label>
        ))}
      </DropdownMenuContent>
    </DropdownMenu>
  )

  /**
   * One-Click, beside the layout and sync pickers because, like them, it is a
   * property of the workspace and not of one pane. The switch is the control
   * and the badge is its label, so clicking either toggles it once. A label,
   * not a button, for the reason the sync rows give: a button wrapping a
   * switch fires twice.
   */
  const armedControl = (
    <Tip
      tip={{
        title: armed ? 'One-Click is on' : 'One-Click is off',
        sub: armed
          ? 'Buy and Sell on the chart send a live order at once'
          : 'Buy and Sell on the chart open the order ticket first',
      }}
    >
      <label
        className={cn(
          'flex h-[var(--tb-size,1.75rem)] shrink-0 cursor-pointer select-none items-center gap-1 rounded-md border pr-1.5 pl-1 text-xs leading-4 font-medium transition-colors duration-120 ease-out motion-reduce:transition-none',
          TB_HIT,
          armed
            ? 'border-loss bg-loss-soft text-loss'
            : 'border-transparent text-text-2 hover:bg-surface hover:text-foreground'
        )}
      >
        <Switch
          checked={armed}
          onCheckedChange={setArmed}
          aria-label="One-Click"
          // Switched on, the track carries the same red as the border and the
          // word.
          // Left on the app's accent it was a pale switch inside a red control
          // saying two different things about one state, and the accent is what
          // every harmless toggle on the page is already wearing.
          className={cn(
            armed &&
              'data-[state=checked]:border-loss data-[state=checked]:bg-loss [&>span]:data-[state=checked]:bg-on-fill'
          )}
        />
        {/* One control, not two. The switch and a badge beside it were the same
          state said twice, and the badge said it in the loudest colour in the
          row while sitting at a different height from every button around it.
          The border makes it one control at the row's own height and the
          switch is still what you press.

          ON, not ARMED. The state is worth shouting about, because it is the
          one where a click on the chart sends a live order, and the capitals
          and the red are what do the shouting. The word itself only has to
          say which way the switch is thrown, and a trader should not have to
          learn a second vocabulary to read a toggle. */}
        <span className="whitespace-nowrap">
          {/* The name stays at every width, because "off" alone does not say
            what is off. The state word is the part that gives way: the switch
            beside it already shows the state, and when it is on the whole
            control is in the on-state red. The word comes back from 2xl, where
            the row has room. The accessible name is the switch's own
            aria-label, so it never depends on this text. */}
          One-Click
          <span className="hidden 2xl:inline"> {armed ? 'ON' : 'off'}</span>
        </span>
      </label>
    </Tip>
  )

  const workspaceControls = (
    <>
      {/* These are the workspace, not this chart: the grid and what syncs
          across it, the saved layouts and studies, and whether a click
          anywhere in it sends an order. Three groups, each behind a hairline. */}
      <ToolbarDivider />
      {layoutPicker}
      {syncPicker}
      <ToolbarDivider />
      {workspaceMenu}
      <IndicatorTemplates key={account} {...workspaceCatalog} target={panelTarget} />
      <ToolbarDivider />
      {armedControl}
    </>
  )

  const accountControls = (
    <div className={cn('flex shrink-0 items-center gap-1 pr-2 pl-0.5', ACCOUNT_HIT, PHONE_ACCOUNT)}>
      <AccountControls variant="toolbar" />
    </div>
  )

  return (
    <ChartOrderBridgeContext.Provider value={orderBridge}>
      <div className={cn('flex flex-1 flex-col overflow-hidden', PHONE_PAGE)}>
        <DraftTape />
        {/* Rail + grid */}
        <div aria-live="polite">
          {autosave.error && (
            <p role="alert" className={cn(STRIP, 'text-loss')}>
              Workspace not saved: {autosave.error}
            </p>
          )}
          {workspaceMessage !== 'Saved' && workspaceMessage !== 'Unsaved' && (
            <p role="alert" className={cn(STRIP, 'text-loss')}>
              {workspaceMessage}
            </p>
          )}
          {workspace.pending && (
            <output className={cn(STRIP, 'gap-3 py-0 text-foreground')}>
              Loading workspace...
              <Button
                variant="ghost"
                size="sm"
                className="text-sm text-foreground"
                onClick={workspace.cancel}
              >
                Cancel
              </Button>
            </output>
          )}
          {workspace.error && (
            <p role="alert" className={cn(STRIP, 'text-loss')}>
              {workspace.error}
            </p>
          )}
        </div>
        {/* The terminal's one header. The app's navbar is not on this page:
            the chart takes the viewport, and the way back to the dashboard
            and the account controls the navbar carries (broker, Live or
            Analyze, light or dark, the profile menu) sit at the two ends of
            this row instead. They stay put while the chart controls between
            them scroll on a narrow screen. */}
        <div className={cn(TERMINAL_BAND, PHONE_BAND)}>
          <Tip tip={{ title: 'Dashboard', sub: 'Leave the terminal for the dashboard' }}>
            <Link
              to="/dashboard"
              aria-label="Dashboard"
              className={cn(
                TB_BTN,
                'gap-1 max-md:w-7 max-md:px-0 md:pr-2 md:pl-1',
                PHONE_DASHBOARD
              )}
            >
              <ChromeIcon id="chevron-left" size={phone ? 20 : 16} className="text-text-3" />
              <span className="hidden md:inline">Dashboard</span>
            </Link>
          </Tip>
          <ToolbarDivider className={PHONE_HIDDEN} />
          {/* A phone draws the account controls at the end of the first row,
              above the chart controls, so they come first there and focus
              follows the screen. The host keeps its place either way, so the
              toolbar portal is never remounted. */}
          {phone && accountControls}
          {/* Below 1640 the chart controls can outrun the row and scroll, so
              their right end fades into the band to say there is more; the
              padding behind the fade lets the last control scroll clear of it.
              1640 is where the row fits in Analyze, whose mode plate is the
              wider one; the width query stops one pixel short of it. */}
          <div
            ref={setToolbarHost}
            className={cn(
              "relative h-full min-w-0 flex-1 [&>[role=toolbar]]:h-full max-[1640px]:[&>[role=toolbar]]:pr-8 max-[1640px]:after:pointer-events-none max-[1640px]:after:absolute max-[1640px]:after:inset-y-0 max-[1640px]:after:right-0 max-[1640px]:after:w-8 max-[1640px]:after:bg-linear-to-r max-[1640px]:after:from-transparent max-[1640px]:after:via-canvas max-[1640px]:after:via-50% max-[1640px]:after:to-canvas max-[1640px]:after:content-['']",
              PHONE_TOOLBAR_HOST
            )}
            data-workspace-toolbar
          />
          <ToolbarDivider className={PHONE_HIDDEN} />
          {!phone && accountControls}
        </div>
        {/* The work area: the charts and their panels, then the dock. Its
            box exists only on a phone, where an open book covers it. */}
        <div className={WORK_AREA}>
          <main
            className={cn('flex min-h-0 flex-1', workMain(dock !== null))}
            // Where a tablet's panel drawer stops, so the bar stays in reach.
            style={{ '--chart-bottom-bar': `${BOTTOM_BAR_PX}px` } as CSSProperties}
            inert={workspace.pending ? true : undefined}
          >
            {apiKey && wsUrl && (
              <DrawingRail
                folded={!showRail}
                onFold={() => setShowRail(false)}
                stats={railStats}
                latched={latched}
                onPick={pickTool}
                onUndo={() => act((t) => t.historyPress('undo'))}
                onRedo={() => act((t) => t.historyPress('redo'))}
                onDeleteSelected={() => act((t) => t.removeDrawings(false))}
                onRemoveAll={() => act((t) => t.requestRemoveAllDrawings())}
                onSelectAll={() => act((t) => t.selectAllDrawings())}
                onHideSelected={() => act((t) => t.hideSelectedDrawings())}
                onLockSelected={() => act((t) => t.styleSelectedDrawing({ locked: true }))}
                onMagnet={(v) => {
                  setMagnet(v)
                  if (visibleGrid.current)
                    for (const terminal of visibleGrid.current.terminals.values())
                      terminal.setMagnet(v)
                }}
                onStay={(v) => {
                  setStay(v)
                  if (visibleGrid.current)
                    for (const terminal of visibleGrid.current.terminals.values())
                      terminal.setDrawStay(v)
                }}
                onShortcut={onDrawKey}
              />
            )}
            <div className="relative min-h-0 min-w-0 flex-1 bg-canvas">
              {noApiKey ? (
                <div className={BOOT_STATE}>
                  <p>No API key found for charting.</p>
                  <a href="/apikey" className={BOOT_LINK}>
                    Generate an API key
                  </a>
                </div>
              ) : apiKey && wsUrl && linkGroup ? (
                <div className="relative h-full">
                  {/* The grid stops above the bottom bar's strip, kept clear from
                      the first render so nothing moves when the bar arrives. */}
                  {!showRail && (
                    <DrawingRailTab onUnfold={() => setShowRail(true)} bottom={RAIL_TAB_BOTTOM} />
                  )}
                  <div className="absolute inset-x-0 top-0" style={{ bottom: BOTTOM_BAR_PX }}>
                    {!workspace.current && (
                      <div
                        key="unnamed"
                        // Edge to edge, 1px apart: GridDividers draws the
                        // hairline in each gap and reads the same geometry.
                        className="grid h-full min-h-0 gap-px"
                        style={{
                          gridTemplateColumns: sizedLayout.cols,
                          gridTemplateRows: sizedLayout.rows,
                          gridTemplateAreas: layout.areas,
                        }}
                      >
                        {layout.cells.map((cell, i) => (
                          <ChartPane
                            // react-doctor-disable-next-line react-doctor/no-array-index-as-key -- a pane's id is its cell position by design (p0, p1, ...); the key is that same id, which the workspace stores and replay addresses
                            key={`p${i}`}
                            paneId={`p${i}`}
                            paneLabel={`Chart ${i + 1}`}
                            toolbarHost={toolbarHost}
                            focused={focusedPane === `p${i}`}
                            apiKey={apiKey}
                            wsUrl={wsUrl}
                            style={{ gridArea: cell }}
                            sharedTool={tool}
                            sharedMagnet={magnet}
                            sharedStay={stay}
                            sharedLatch={latched}
                            onWorkspaceChange={autosave.changed}
                            onSetupChange={noteSetupChange}
                            onReplayStart={startWorkspaceReplay}
                            workspaceReplay={replaySnapshot}
                            onBeforeSourceChange={stopWorkspaceReplay}
                            onFocusPane={focusPane}
                            onSymbolChange={(id, key) => {
                              if (!visibleGrid.current) noteSymbol(id, key)
                            }}
                            onIntervalChange={() => {
                              if (!visibleGrid.current) noteChartChanged()
                            }}
                            onTerminalChange={noteTerminal}
                            onObjectsChange={(id, objects) => {
                              if (!visibleGrid.current) noteObjects(id, objects)
                            }}
                            onOpenScriptSource={showScriptSource}
                            onAlertsReady={(id, view) => {
                              if (!visibleGrid.current) noteAlerts(id, view)
                            }}
                            onAlertFired={noteAlertFired}
                            onAlertsChanged={() => setAlertRevision((n) => n + 1)}
                            onDrawStats={(value) => {
                              if (!visibleGrid.current) onPaneDrawStats(value)
                            }}
                            onToggleRail={() => setShowRail((v) => !v)}
                            railVisible={showRail}
                            linkGroup={linkGroup}
                            armed={armed}
                            transitionLocked={workspace.pending}
                            layoutPicker={workspaceControls}
                          />
                        ))}
                      </div>
                    )}
                    {!workspace.current && layout.cells.length > 1 && !workspace.pending && (
                      <GridDividers
                        key={layout.id}
                        cells={parseAreas(layout.areas)}
                        weights={gridWeights}
                        onChange={(weights) => setLiveWeights({ id: layout.id, weights })}
                        onCommit={keepGridWeights}
                        onReset={() => keepGridWeights(presetWeights(layout))}
                      />
                    )}
                    {workspace.grids.map((owner) => (
                      <WorkspaceGrid
                        key={owner.key}
                        owner={owner}
                        active={workspace.current === owner}
                        toolbarHost={toolbarHost}
                        focusedPaneId={focusedPane}
                        apiKey={apiKey}
                        wsUrl={wsUrl}
                        sharedTool={tool}
                        sharedLatch={latched}
                        transitionLocked={workspace.pending}
                        armed={armed}
                        railVisible={showRail}
                        onToggleRail={() => setShowRail((value) => !value)}
                        onWorkspaceChange={autosave.changed}
                        onSetupChange={noteSetupChange}
                        onReplayStart={startWorkspaceReplay}
                        workspaceReplay={replaySnapshot}
                        onBeforeSourceChange={stopWorkspaceReplay}
                        onFocusPane={focusPane}
                        onSymbolChange={noteSymbol}
                        onIntervalChange={noteChartChanged}
                        onObjectsChange={noteObjects}
                        onOpenScriptSource={showScriptSource}
                        onAlertsReady={noteAlerts}
                        onAlertFired={noteAlertFired}
                        onAlertsChanged={() => setAlertRevision((n) => n + 1)}
                        onDrawStats={onPaneDrawStats}
                        onTerminalChange={(id, terminal) => {
                          if (visibleGrid.current !== owner) return
                          if (terminal) terminalsRef.current[id] = terminal
                          else delete terminalsRef.current[id]
                          updateReplayMembers()
                        }}
                        layoutPicker={workspaceControls}
                      />
                    ))}
                    <WorkspaceReplayBar
                      snapshot={replaySnapshot}
                      error={replayError}
                      ownerLabel={
                        replaySnapshot.ownerId
                          ? (paneSymbols[replaySnapshot.ownerId] ?? replaySnapshot.ownerId)
                          : undefined
                      }
                      onScopeChange={(scope) => replayCoordinator.current?.setScope(scope)}
                      onPlay={(speed) => replayCoordinator.current?.play(speed)}
                      onPause={() => replayCoordinator.current?.pause()}
                      onStep={() => replayCoordinator.current?.step()}
                      onStepBack={() => replayCoordinator.current?.stepBack()}
                      onSeek={(index) => replayCoordinator.current?.seek(index)}
                      onStop={requestReplayExit}
                      confirmExit={confirmReplayExit}
                      onCancelExit={() => setConfirmReplayExit(false)}
                      onConfirmExit={stopWorkspaceReplay}
                      pick={replayPick}
                      interval={
                        replaySnapshot.ownerId
                          ? terminalsRef.current[replaySnapshot.ownerId]?.currentInterval()
                          : undefined
                      }
                    />
                  </div>
                  <ChartBottomBar
                    pane={panelTarget}
                    panes={() =>
                      Object.values(terminalsRef.current).filter(
                        (terminal): terminal is TradingTerminal => terminal !== null
                      )
                    }
                    focusKey={focusedPane}
                    control={bottomBar}
                  />
                </div>
              ) : (
                <div className={BOOT_STATE}>Loading charting terminal…</div>
              )}
            </div>

            {/* Side panels, between the grid and the rail that toggles them.
                Both are page-level: they act on the focused pane rather than
                belonging to one, so repeating them per pane would be wrong. */}
            {apiKey && wsUrl && panel === 'watchlist' && (
              <Suspense fallback={null}>
                <WatchlistPanel
                  apiKey={apiKey}
                  onPick={sendToFocusedPane}
                  search={searchFromFocusedPane}
                  activeSymbol={paneSymbols[focusedPane] ?? null}
                />
              </Suspense>
            )}
            {apiKey && wsUrl && panel === 'options' && (
              <Suspense fallback={null}>
                <OptionChainPanel
                  apiKey={apiKey}
                  onPick={sendToFocusedPane}
                  activeSymbol={paneSymbols[focusedPane] ?? null}
                />
              </Suspense>
            )}
            {apiKey && wsUrl && panel === 'agent' && (
              <Suspense fallback={null}>
                <AgentPanel
                  getChartContext={readChartContext}
                  onChartCommand={applyChartCommands}
                  onCaptureChart={captureChart}
                  onMarkBacktest={markBacktest}
                  openConversation={panelChat}
                  onOpened={panelChatOpened}
                />
              </Suspense>
            )}
            {apiKey && wsUrl && panel === 'alerts' && (
              <Suspense fallback={null}>
                <AlertsPanel
                  view={paneAlerts[alertsPaneId] ?? null}
                  log={alertLog}
                  paneLabel={alertsPaneLabel}
                  onEdit={openAlertEditor}
                  onClearLog={clearAlertLog}
                  revision={alertRevision}
                />
              </Suspense>
            )}
            {apiKey && wsUrl && panel === 'objects' && (
              <ObjectsPanel
                model={paneObjects[objectsPaneId] ?? null}
                paneLabel={objectsPaneLabel}
              />
            )}
            {apiKey && wsUrl && panel === 'data' && (
              <Suspense fallback={null}>
                {/* Same pane rule as Objects. A pane builds a new chart and a new
                    inventory together, so the inventory changing is what brings
                    the panel onto the new chart. */}
                <DataWindowPanel
                  chart={
                    paneObjects[objectsPaneId]
                      ? (terminalsRef.current[objectsPaneId]?.liveChart() ?? null)
                      : null
                  }
                  paneLabel={objectsPaneLabel}
                />
              </Suspense>
            )}
            {apiKey && wsUrl && panel === 'strategies' && (
              <Suspense fallback={null}>
                <StrategiesPanel getChartContext={readChartContext} />
              </Suspense>
            )}
            {apiKey && wsUrl && panel === 'backtest' && (
              <BacktestPanel
                apiKey={apiKey}
                // The same reader the assistant uses, for the same reason: a run
                // is of the instrument and interval on the chart at the moment
                // Run is pressed, not of whatever this page last rendered with.
                getChartContext={readChartContext}
                // Bumped when the focused pane, its instrument or its timeframe
                // changes, so the panel re-reads the chart when there is something
                // new to read rather than asking it every second.
                chartRevision={chartRevision}
                // The same pane helper every panel uses: the focused one, else any
                // that is up. A run marks the chart it was a run of.
                onMarkChart={markBacktest}
                runFile={backtestFile}
                onRan={() => setBacktestFile(null)}
              />
            )}
            {apiKey && wsUrl && panel === 'scripts' && (
              <Suspense fallback={null}>
                <ScriptPanel
                  // `panelTarget`, not `act`. Both reach a chart, but `act` wants
                  // the pane a toolbar button was pressed over and answers null
                  // until one has been focused, so adding a study did nothing at
                  // all until the trader happened to click the chart first. This is
                  // the helper written for a panel: the focused pane, else any pane
                  // that is up. It is the same one the watchlist and the assistant
                  // use for the same reason.
                  onAddToChart={(indicatorId) => {
                    const target = panelTarget()
                    if (!target) return false
                    void target.addIndicatorById(indicatorId)
                    return true
                  }}
                  openFile={scriptSource}
                  onOpened={() => setScriptSource(null)}
                  // **Applying a strategy does both halves, because it is one act.**
                  //
                  // A strategy has two things to show and they used to arrive by
                  // different doors. Adding it from the indicator list drew its
                  // plots and gave it a legend row and a settings dialog, and drew
                  // no trades. Applying it from the editor marked every entry and
                  // exit on the price, and drew no lines and no legend, so there
                  // was nothing on the chart to open settings on or to remove. A
                  // trader wanting both had to do both, and had no way of knowing
                  // that.
                  //
                  // So this adds it to the chart and runs it. The study is what
                  // carries the name, the band and the settings; the run is what
                  // knows the trades, because an order is not a marker the language
                  // declares and only the report has them.
                  onBacktest={(file) => {
                    const pane = panelTarget()
                    if (!pane) return false
                    // The plots first, so the legend is there while the run works.
                    // A strategy that will not register is not a reason to refuse
                    // the run: the marks are the half a trader asked for by name.
                    void pane.addIndicatorById(idForScript(file))
                    setBacktestFile(file)
                    setPanel('backtest')
                    return true
                  }}
                />
              </Suspense>
            )}

            {apiKey && wsUrl && (
              <div className={RAIL_SLOT}>
                <RightRail active={panel} onSelect={setPanel} />
              </div>
            )}
          </main>

          {/* The bottom dock: orders, positions and trades across every symbol.
              Under the rails and the side panel, full width, because the books
              are the workspace's and not one pane's. */}
          {apiKey && wsUrl && (
            <div className={dockSlot(dock !== null)}>
              <TradingDock
                tab={dock}
                onTabChange={setDock}
                apiKey={apiKey}
                onPick={sendToFocusedPane}
                activeSymbol={paneSymbols[focusedPane] ?? null}
                tradingLocked={tradingLocked}
                bridge={orderBridge}
              />
            </div>
          )}
        </div>
        {phone && apiKey && wsUrl && (
          <PhoneTabBar panel={panel} dock={dock} onPanelChange={setPanel} onDockChange={setDock} />
        )}
      </div>
    </ChartOrderBridgeContext.Provider>
  )
}
