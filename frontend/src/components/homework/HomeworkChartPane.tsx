import {
  BarChart3,
  Camera,
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  Maximize2,
  Minimize2,
  PanelRight,
  Redo2,
  RefreshCw,
  Rewind,
  Search,
  Settings2,
  Shapes,
  SlidersHorizontal,
  Undo2,
  Upload,
} from 'lucide-react'
import { type Bar, registeredIndicators } from 'openalgo-charts'
import type { Widget } from 'openalgo-charts/widget'
import { captureName } from 'openalgo-charts/widget'
import {
  forwardRef,
  useCallback,
  useEffect,
  useImperativeHandle,
  useMemo,
  useRef,
  useState,
} from 'react'
import { ChartContextMenu, type ChartMenuAnchor } from '@/components/chart/ChartContextMenu'
import { ChartReplayBar } from '@/components/chart/ChartReplayBar'
import { OpenAlgoChart } from '@/components/chart/OpenAlgoChart'
import { useChartReplay } from '@/components/chart/useChartReplay'
import {
  type CatalogEntry,
  IndicatorPickerDialog,
} from '@/components/trading/IndicatorPickerDialog'
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/popover'
import type { HomeworkSymbolOption } from '@/api/homework'
import { TimeframeMenu } from '@/components/trading/TimeframeMenu'
import { Button } from '@/components/ui/button'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu'
import {
  createHomeworkFeed,
  intervalToSeconds,
  istDateTimeToEpochSec,
  sessionsToChartBars,
} from '@/lib/homework/homeworkFeed'
import {
  HomeworkOverlayPrimitive,
  buildOverlayState,
} from '@/lib/homework/homeworkPrimitive'
import { MARKER_COLORS, fmtMoney } from '@/lib/homework/parser'
import { loadWidgetStateBackup, saveWidgetStateBackup } from '@/lib/homework/storage'
import type {
  HomeworkPrefs,
  HomeworkSessionRecord,
  ParsedOrder,
  TimelineData,
} from '@/lib/homework/types'
import {
  CHART_TYPE_GROUPS,
  CHART_TYPES,
  chartTypeIcon,
  widgetChartType,
} from '@/lib/trading/chartTypes'
import { pruneEmptyPanes } from '@/lib/homework/chartPanes'
import { loadCustomIndicators } from '@/lib/trading/customIndicators'
import { loadOpenScriptStudies } from '@/lib/trading/openscriptStudies'
import { chartTimeframePreferences } from '@/lib/trading/timeframePreferences'
import { cn } from '@/lib/utils'
import { showToast as appToast } from '@/utils/toast'

const HOMEWORK_SECONDS_INTERVALS = ['1s', '5s', '10s', '15s', '30s', '45s']
const HOMEWORK_INTERVALS = ['1m', '2m', '3m', '5m', '10m', '15m', '30m', '1h', 'D']

export interface HomeworkChartPaneHandle {
  jumpToDate: (dateISO: string) => void
  focusTimeWindow: (dateISO: string, startTime24: string, endTime24: string, padBars?: number) => void
  focusBarAtTime: (dateISO: string, time24: string, spanBars?: number) => void
  getVisibleBarRange: () => { start: number; end: number } | null
}

interface HomeworkChartPaneProps {
  allSessions: HomeworkSessionRecord[]
  symbols: string[]
  symbolOptions?: HomeworkSymbolOption[]
  activeSymbol: string
  activeExchange: string
  activeDateISO: string
  interval: string
  chartType: string
  timeline: TimelineData
  prefs: HomeworkPrefs
  feedRevision: number
  selectedOrderUid: number | null
  selectedRTId: number | null
  selectedPsyUid: string | null
  selectionBannerText: string | null
  scopedExecCount: number
  scopedCancCount: number
  scopedLots: number
  scopedRtCount: number
  scopedWins: number
  scopedLosses: number
  scopedGrossPnl: number
  missingCandlesForActiveDay: boolean
  isAutoDownloading: boolean
  syncingToday: boolean
  sidebarOpen: boolean
  onSymbolChange: (sym: string, option?: HomeworkSymbolOption) => void
  onDateChange: (dateISO: string) => void
  onPrevDay: () => void
  onNextDay: () => void
  onIntervalChange: (nextInterval: string) => void
  onChartTypeChange: (nextChartType: string) => void
  onClearSelection: () => void
  onSelectOrder: (uid: number, panToBar: boolean) => void
  onOpenVault: (tab?: 'files' | 'tradesJson' | 'sync' | 'historify') => void
  onOpenOverlaySettings: () => void
  onToggleSidebar: () => void
  onToggleVolume?: () => void
  onToggleRail?: () => void
  onSyncToday: () => void
  onLoadDemo: () => void
  onFetchMissingCandles: () => void
  onViewportChanged: () => void
}

function findBarIndexByEpoch(bars: readonly Bar[], epochSec: number): number {
  if (!bars.length) return -1
  let lo = 0
  let hi = bars.length - 1
  let best = 0
  while (lo <= hi) {
    const mid = (lo + hi) >> 1
    if (bars[mid].time <= epochSec) {
      best = mid
      lo = mid + 1
    } else {
      hi = mid - 1
    }
  }
  return best
}

export const HomeworkChartPane = forwardRef<HomeworkChartPaneHandle, HomeworkChartPaneProps>(
  function HomeworkChartPane(props, ref) {
    const {
      allSessions,
      symbols,
      symbolOptions = [],
      activeSymbol,
      activeExchange,
      activeDateISO,
      interval,
      chartType: chartTypeId,
      timeline,
      prefs,
      feedRevision,
      selectedOrderUid,
      selectedRTId,
      selectedPsyUid,
      selectionBannerText,
      scopedExecCount,
      scopedCancCount,
      scopedLots,
      scopedRtCount,
      scopedWins,
      scopedLosses,
      scopedGrossPnl,
      missingCandlesForActiveDay,
      isAutoDownloading,
      syncingToday,
      sidebarOpen,
      onSymbolChange,
      onDateChange,
      onPrevDay,
      onNextDay,
      onIntervalChange,
      onChartTypeChange,
      onClearSelection,
      onSelectOrder,
      onOpenVault,
      onOpenOverlaySettings,
      onToggleSidebar,
      onToggleVolume,
      onToggleRail,
      onSyncToday,
      onLoadDemo,
      onFetchMissingCandles,
      onViewportChanged,
    } = props

    const paneRef = useRef<HTMLDivElement | null>(null)
    const widgetRef = useRef<Widget | null>(null)
    const [widget, setWidget] = useState<Widget | null>(null)
    const [fullscreen, setFullscreen] = useState(false)
    const [indicatorsOpen, setIndicatorsOpen] = useState(false)
    const [catalogRevision, setCatalogRevision] = useState(0)
    const [menuAt, setMenuAt] = useState<ChartMenuAnchor | null>(null)
    const [localRailVisible, setLocalRailVisible] = useState(true)
    const [localVolumeVisible, setLocalVolumeVisible] = useState(false)
    const railVisible = onToggleRail ? prefs.railVisible !== false : localRailVisible
    const volumeVisible = onToggleVolume ? !!prefs.volumeVisible : localVolumeVisible
    const [activeIndicators, setActiveIndicators] = useState<{ id: string; name: string }[]>([])
    const [historyState, setHistoryState] = useState({ undo: false, redo: false })

    // Direct-hit Tooltip state from OpenAlgoChart crosshair + IPrimitive hitTest
    const [tooltip, setTooltip] = useState<{
      visible: boolean
      left: number
      top: number
      orders: ParsedOrder[]
    }>({ visible: false, left: 0, top: 0, orders: [] })

    // Live ref to sessions for HomeworkDataFeed
    const sessionsRef = useRef(allSessions)
    sessionsRef.current = allSessions
    const timelineRef = useRef(timeline)
    timelineRef.current = timeline
    const onSelectOrderRef = useRef(onSelectOrder)
    onSelectOrderRef.current = onSelectOrder
    const onViewportChangedRef = useRef(onViewportChanged)
    onViewportChangedRef.current = onViewportChanged

    // Stable DataFeed reference so reloadVault()/feedRevision reloads bars in-place
    // without tearing down OpenAlgoChart and interrupting indicator/layout persistence.
    const feed = useMemo(
      () =>
        createHomeworkFeed((sym) =>
          sessionsRef.current.filter((s) => s.symbol === sym)
        ),
      []
    )

    // Reload bars in-place when Vault sessions/candles change after initial mount
    const lastFeedRevisionRef = useRef(feedRevision)
    useEffect(() => {
      if (lastFeedRevisionRef.current === feedRevision) return
      lastFeedRevisionRef.current = feedRevision
      if (widget && !widget.isDestroyed) {
        void widget.reload()
      }
    }, [feedRevision, widget])

    const replay = useChartReplay(widget)

    const intervalSec = useMemo(() => intervalToSeconds(interval), [interval])

    // Latest bar timestamp for OpenAlgoChart's dataEndsAt clock
    const dataEndsAt = useMemo(() => {
      const baseIv = /^\d+s$/i.test(interval) ? '1m' : interval
      const bars = sessionsToChartBars(timeline.symbolSessions, baseIv)
      if (!bars.length) return undefined
      const last = bars[bars.length - 1].time
      return /^\d+s$/i.test(interval) ? last + 59 : last
    }, [timeline.symbolSessions, interval])

    // Persistent IPrimitive overlay instance
    const primitiveRef = useRef<HomeworkOverlayPrimitive | null>(null)
    if (!primitiveRef.current) {
      primitiveRef.current = new HomeworkOverlayPrimitive(
        buildOverlayState({
          curr: timeline.curr,
          orders: timeline.orders,
          roundTrips: timeline.roundTrips,
          psyNotes: timeline.psyNotes,
          selectedOrderUid,
          selectedRTId,
          selectedPsyUid,
          prefs,
          intervalSec,
          isReplayActive: replay.mode === 'active',
        })
      )
    }

    // Push updated markers/selection/zones into IPrimitive (re-runs on replay steps too)
    useEffect(() => {
      primitiveRef.current?.update(
        buildOverlayState({
          curr: timeline.curr,
          orders: timeline.orders,
          roundTrips: timeline.roundTrips,
          psyNotes: timeline.psyNotes,
          selectedOrderUid,
          selectedRTId,
          selectedPsyUid,
          prefs,
          intervalSec,
          isReplayActive: replay.mode === 'active',
        })
      )
    }, [
      timeline,
      selectedOrderUid,
      selectedRTId,
      selectedPsyUid,
      prefs,
      intervalSec,
      replay.mode,
      replay.state?.index,
    ])

    // Attach IPrimitive + click/hover listeners when widget becomes ready
    useEffect(() => {
      if (!widget || widget.isDestroyed) return
      const prim = primitiveRef.current
      if (!prim) return

      widget.chart.addPrimitive?.(prim, 0)

      const offClick = widget.chart.subscribeClick((externalId) => {
        if (!externalId.startsWith('hw_order:')) return
        const uid = Number(externalId.slice('hw_order:'.length))
        if (Number.isFinite(uid)) {
          onSelectOrderRef.current(uid, false)
        }
      })

      // Auto-scale vertically on double-click without resetting horizontal scroll to the last candle
      const offDblClick = widget.chart.on('dblclick', (evt) => {
        evt.handled = true
        widget.chart.setAutoScale(true)
      })

      const offCross = widget.chart.subscribeCrosshairMove((evt) => {
        const container = paneRef.current
        if (!container || !evt.point || evt.index == null) {
          setTooltip((prev) => (prev.visible ? { ...prev, visible: false } : prev))
          return
        }

        const barOrders = prim.ordersAtBarIndex(evt.index)
        if (!barOrders.length) {
          setTooltip((prev) => (prev.visible ? { ...prev, visible: false } : prev))
          return
        }

        const rect = container.getBoundingClientRect()
        const tipW = 240
        const tipH = barOrders.length > 1 ? Math.min(260, barOrders.length * 54 + 20) : 84
        let left = evt.point.x + 20
        let top = evt.point.y + 44 - tipH / 2
        if (left + tipW > rect.width - 90) left = evt.point.x - tipW - 12
        if (left < 56) left = 56
        if (top < 52) top = 52
        if (top + tipH > rect.height - 36) top = rect.height - 36 - tipH

        setTooltip({
          visible: true,
          left: Math.round(left),
          top: Math.round(top),
          orders: barOrders,
        })
      })

      const rangeTimer = window.setInterval(() => {
        if (widget.isDestroyed) return
        setHistoryState({ undo: widget.draw.canUndo(), redo: widget.draw.canRedo() })
      }, 400)

      return () => {
        offClick()
        offDblClick()
        offCross()
        window.clearInterval(rangeTimer)
        try {
          widget.chart.removePrimitive?.(prim)
        } catch {
          // Chart already torn down
        }
      }
    }, [widget])

    // Sync active indicators list from widget & maintain synchronous localStorage backup
    useEffect(() => {
      if (!widget || widget.isDestroyed) {
        setActiveIndicators([])
        return
      }
      let cancelled = false
      let settled = false

      const syncIndicators = () => {
        if (!widget.isDestroyed) {
          setActiveIndicators(widget.chart.indicators().map((i) => ({ id: i.id, name: i.name })))
        }
      }

      const syncBackup = () => {
        if (cancelled || !settled || widget.isDestroyed) return
        saveWidgetStateBackup(widget.getState())
      }

      syncIndicators()
      // Enable full 2D panning (vertical + horizontal) instead of widget default horizontal-only
      widget.chart.setNavigationOptions?.({ mousePan: 'both' })

      void widget.ready.then(() => {
        if (cancelled || widget.isDestroyed) return
        if (widget.chart.indicators().length === 0) {
          const backup = loadWidgetStateBackup()
          const rawChart =
            backup && backup.chart && typeof backup.chart === 'object'
              ? (backup.chart as Record<string, unknown>)
              : null
          const hasStudies =
            !!rawChart &&
            ((Array.isArray(rawChart.indicators) && rawChart.indicators.length > 0) ||
              (Array.isArray(rawChart.studies) && rawChart.studies.length > 0))
          const hasSettings =
            !!rawChart &&
            !!rawChart.settings &&
            typeof rawChart.settings === 'object' &&
            Object.keys(rawChart.settings as Record<string, unknown>).length > 0
          if (rawChart && (hasStudies || hasSettings)) {
            const {
              drawings: _dropDrawings,
              viewport: _dropViewport,
              barSpacing: _dropSpacing,
              ...chartWithoutDrawings
            } = rawChart
            widget.restoreState({
              ...backup,
              symbol: widget.symbol(),
              exchange: widget.exchange(),
              interval: widget.interval(),
              chartType: widget.chartType(),
              chart: chartWithoutDrawings,
            })
          }
        }
        pruneEmptyPanes(widget.chart)
        widget.chart.setNavigationOptions?.({ mousePan: 'both' })
        settled = true
        syncIndicators()
        syncBackup()
      })

      const syncAfterMutation = () => {
        if (cancelled || !settled || widget.isDestroyed) return
        pruneEmptyPanes(widget.chart)
        syncIndicators()
        syncBackup()
      }

      const offObjects = widget.objects.subscribe(syncAfterMutation)
      const offIndRemoved = widget.chart.on('indicatorRemoved', () => {
        queueMicrotask(syncAfterMutation)
      })
      const offLayout = widget.on('layout', syncBackup)
      const offIndSettings = widget.chart.on('indicatorSettings', syncBackup)
      const onBeforeUnload = () => syncBackup()
      window.addEventListener('beforeunload', onBeforeUnload)

      return () => {
        cancelled = true
        offObjects()
        offIndRemoved()
        offLayout()
        offIndSettings()
        window.removeEventListener('beforeunload', onBeforeUnload)
      }
    }, [widget])

    // Sync drawing rail visibility
    useEffect(() => {
      const rail = widget?.root.querySelector<HTMLElement>('.oac-rail')
      if (!rail) return
      rail.style.display = railVisible ? '' : 'none'
    }, [widget, railVisible])

    // Fullscreen listener
    useEffect(() => {
      const sync = () => setFullscreen(document.fullscreenElement === paneRef.current)
      document.addEventListener('fullscreenchange', sync)
      return () => document.removeEventListener('fullscreenchange', sync)
    }, [])

    // Re-check custom JS indicators & saved OpenScript studies whenever picker opens
    useEffect(() => {
      if (!indicatorsOpen) return
      let cancelled = false
      void Promise.allSettled([loadCustomIndicators(), loadOpenScriptStudies()]).then(() => {
        if (!cancelled) setCatalogRevision((n) => n + 1)
      })
      return () => {
        cancelled = true
      }
    }, [indicatorsOpen])

    const catalog = useMemo<CatalogEntry[]>(() => {
      if (!indicatorsOpen) return []
      return registeredIndicators().map((d) => ({
        id: d.id,
        name: d.name,
        category: d.category ?? 'Other',
      }))
      // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [indicatorsOpen, catalogRevision])

    const openIndicatorSettings = (instanceId: string) => {
      if (!widget) return
      const object = widget.objects
        .list()
        .find((o) => o.kind === 'indicator' && o.sourceId === instanceId)
      widget.objects.openSettings(object?.id ?? instanceId)
    }

    const focusRangeByIndices = useCallback((startIdx: number, endIdx: number, total: number) => {
      const w = widgetRef.current
      if (!w || w.isDestroyed || total <= 0) return
      w.chart.setVisibleLogicalRange({
        from: Math.max(-2, startIdx),
        to: Math.min(total + 4, endIdx),
      })
      onViewportChangedRef.current()
    }, [])

    const jumpToDate = useCallback(
      (dateISO: string) => {
        const w = widgetRef.current
        if (!w || w.isDestroyed) return
        const bars = w.series.getData()
        if (!bars.length) return

        const dayStartEpoch = istDateTimeToEpochSec(dateISO, '00:00')
        const dayEndEpoch = istDateTimeToEpochSec(dateISO, '23:59')
        let sIdx = -1
        let eIdx = -1
        for (let i = 0; i < bars.length; i++) {
          if (bars[i].time >= dayStartEpoch && bars[i].time <= dayEndEpoch) {
            if (sIdx < 0) sIdx = i
            eIdx = i
          }
        }
        if (sIdx < 0) return

        // Frame active orders if day has many bars
        const dayOrders = timelineRef.current.orders.filter((o) => o.dateISO === dateISO)
        if (dayOrders.length && eIdx - sIdx > 120) {
          const firstOrdIdx = findBarIndexByEpoch(
            bars,
            istDateTimeToEpochSec(dateISO, dayOrders[0].time24)
          )
          const lastOrdIdx = findBarIndexByEpoch(
            bars,
            istDateTimeToEpochSec(dateISO, dayOrders[dayOrders.length - 1].time24)
          )
          const pad = Math.max(12, Math.round((lastOrdIdx - firstOrdIdx) * 0.18))
          let fs = Math.max(sIdx - 2, firstOrdIdx - pad)
          let fe = Math.min(eIdx + 3, lastOrdIdx + pad)
          if (fe - fs < 40) {
            const mid = Math.round((fs + fe) / 2)
            fs = mid - 24
            fe = mid + 24
          }
          focusRangeByIndices(fs, fe, bars.length)
        } else {
          focusRangeByIndices(sIdx - 2, eIdx + 3, bars.length)
        }
      },
      [focusRangeByIndices]
    )

    const focusTimeWindow = useCallback(
      (dateISO: string, startTime24: string, endTime24: string, padBars = 14) => {
        const w = widgetRef.current
        if (!w || w.isDestroyed) return
        const bars = w.series.getData()
        if (!bars.length) return
        const sIdx = findBarIndexByEpoch(bars, istDateTimeToEpochSec(dateISO, startTime24))
        const eIdx = findBarIndexByEpoch(bars, istDateTimeToEpochSec(dateISO, endTime24))
        const span = Math.max(36, (eIdx - sIdx) * 3 + padBars)
        const mid = (sIdx + eIdx) / 2
        focusRangeByIndices(Math.round(mid - span / 2), Math.round(mid + span / 2), bars.length)
      },
      [focusRangeByIndices]
    )

    const focusBarAtTime = useCallback(
      (dateISO: string, time24: string, spanBars = 56) => {
        const w = widgetRef.current
        if (!w || w.isDestroyed) return
        const bars = w.series.getData()
        if (!bars.length) return
        const idx = findBarIndexByEpoch(bars, istDateTimeToEpochSec(dateISO, time24))
        const half = Math.round(spanBars / 2)
        focusRangeByIndices(idx - half, idx + half, bars.length)
      },
      [focusRangeByIndices]
    )

    useImperativeHandle(
      ref,
      () => ({
        jumpToDate,
        focusTimeWindow,
        focusBarAtTime,
        getVisibleBarRange: () => {
          const w = widgetRef.current
          if (!w || w.isDestroyed) return null
          const r = w.chart.getVisibleLogicalRange()
          if (!r) return null
          return { start: Math.floor(r.from), end: Math.ceil(r.to) }
        },
      }),
      [focusBarAtTime, focusTimeWindow, jumpToDate]
    )

    const toggleFullscreen = () => {
      const el = paneRef.current
      if (!el) return
      if (document.fullscreenElement) void document.exitFullscreen()
      else {
        void el.requestFullscreen().catch(() => {
          appToast.error('Full screen is not available in this browser.')
        })
      }
    }

    const copyChartImage = async () => {
      const instance = widgetRef.current
      if (!instance) return
      try {
        const canvas = instance.chart.takeScreenshot()
        const blob = await new Promise<Blob | null>((resolve) =>
          canvas.toBlob(resolve, 'image/png')
        )
        if (!blob) throw new Error('no image')
        await navigator.clipboard.write([new ClipboardItem({ 'image/png': blob })])
        appToast.success('Chart copied to clipboard.', 'clipboard')
      } catch {
        appToast.error('Could not copy chart image; use Download image instead.', 'clipboard')
      }
    }

    const downloadChartImage = () => {
      const instance = widgetRef.current
      if (!instance) return
      instance.chart.downloadScreenshot(`${captureName(instance.symbol(), instance.interval())}.png`)
    }

    const menuHost = fullscreen ? paneRef.current : null
    const chartTypeDef = CHART_TYPES[chartTypeId] ?? CHART_TYPES.candlestick
    const [symPickerOpen, setSymPickerOpen] = useState(false)
    const [symQuery, setSymQuery] = useState('')
    const [symFilter, setSymFilter] = useState<'all' | 'historify' | 'traded'>('all')

    const mergedSymbolList = useMemo(() => {
      const tradedSet = new Set(symbols)
      const byKey = new Map<
        string,
        HomeworkSymbolOption & { traded: boolean }
      >()

      for (const opt of symbolOptions) {
        const key = opt.symbol
        if (!byKey.has(key)) {
          byKey.set(key, { ...opt, traded: tradedSet.has(opt.symbol) })
        }
      }
      for (const sym of symbols) {
        if (!byKey.has(sym)) {
          byKey.set(sym, {
            symbol: sym,
            exchange: '',
            label: sym,
            source: 'preset',
            traded: true,
          })
        }
      }

      const q = symQuery.trim().toUpperCase()
      return Array.from(byKey.values()).filter((item) => {
        if (symFilter === 'historify' && item.source !== 'historify') return false
        if (symFilter === 'traded' && !item.traded) return false
        if (!q) return true
        return (
          item.symbol.toUpperCase().includes(q) ||
          item.label.toUpperCase().includes(q) ||
          item.exchange.toUpperCase().includes(q)
        )
      })
    }, [symbolOptions, symbols, symQuery, symFilter])

    const dayIdx = timeline.dayBounds.findIndex((b) => b.dateISO === activeDateISO)
    const hasChartData = timeline.bars.length > 0
    const isEmpty = !timeline.symbolSessions.length

    return (
      <div
        ref={paneRef}
        onContextMenuCapture={(event) => {
          if (!(event.target instanceof HTMLCanvasElement)) return
          event.preventDefault()
          event.stopPropagation()
          setMenuAt({ x: event.clientX, y: event.clientY })
        }}
        className="relative flex h-full min-h-0 min-w-0 flex-1 flex-col overflow-hidden bg-background"
      >
        {/* UNIFIED HOMEWORK + OPENALGOCHART TOOLBAR */}
        <div className="flex min-h-10 shrink-0 flex-wrap items-center justify-between gap-1.5 border-b bg-card/80 px-2.5 py-1">
          <div className="flex flex-wrap items-center gap-1.5 min-w-0">
            {/* Searchable Symbol Switcher (NIFTY + ATM + Historify + Traded) */}
            <Popover
              open={symPickerOpen}
              onOpenChange={(next) => {
                setSymPickerOpen(next)
                if (next) setSymQuery('')
              }}
            >
              <PopoverTrigger asChild>
                <button
                  type="button"
                  title="Switch Instrument (Vault, Historify & ATM Options)"
                  className="inline-flex h-7 items-center gap-1.5 rounded-md border bg-background px-2 text-xs font-semibold text-foreground hover:bg-accent"
                >
                  <Search className="h-3 w-3 text-muted-foreground" />
                  <span className="max-w-[11rem] truncate">{activeSymbol || 'Select Symbol'}</span>
                  <ChevronDown className="h-3 w-3 text-muted-foreground" />
                </button>
              </PopoverTrigger>
              <PopoverContent
                container={menuHost}
                align="start"
                className="flex w-80 max-w-[calc(100vw-1rem)] flex-col gap-1.5 p-2"
              >
                <div className="flex items-center gap-1.5 rounded-md border bg-background px-2 py-1">
                  <Search className="h-3.5 w-3.5 shrink-0 text-muted-foreground" />
                  <input
                    type="text"
                    value={symQuery}
                    onChange={(e) => setSymQuery(e.target.value)}
                    placeholder="Search NIFTY, ATM option, or Historify..."
                    autoFocus
                    className="w-full bg-transparent text-xs outline-none placeholder:text-muted-foreground"
                  />
                </div>
                <div className="flex items-center gap-1">
                  {(['all', 'historify', 'traded'] as const).map((tab) => (
                    <button
                      key={tab}
                      type="button"
                      onClick={() => setSymFilter(tab)}
                      className={cn(
                        'rounded px-2 py-0.5 text-[10px] font-medium capitalize',
                        symFilter === tab
                          ? 'bg-primary text-primary-foreground'
                          : 'bg-muted text-muted-foreground hover:bg-muted/80'
                      )}
                    >
                      {tab}
                    </button>
                  ))}
                </div>
                <div className="max-h-72 overflow-y-auto divide-y divide-border/40">
                  {mergedSymbolList.length === 0 ? (
                    <div className="py-4 text-center text-xs text-muted-foreground">
                      No matching symbols
                    </div>
                  ) : (
                    mergedSymbolList.map((opt) => (
                      <button
                        key={`${opt.symbol}:${opt.exchange}`}
                        type="button"
                        onClick={() => {
                          setSymPickerOpen(false)
                          onSymbolChange(opt.symbol, opt)
                        }}
                        className={cn(
                          'flex w-full items-center justify-between gap-2 px-2 py-1.5 text-left text-xs hover:bg-accent rounded-sm',
                          opt.symbol === activeSymbol && 'bg-primary/10 text-primary font-semibold'
                        )}
                      >
                        <div className="min-w-0">
                          <div className="truncate font-medium">{opt.symbol}</div>
                          <div className="truncate text-[10px] text-muted-foreground">
                            {opt.exchange || 'Vault'}
                            {opt.last_date ? ` • ${opt.last_date}` : ''}
                          </div>
                        </div>
                        <div className="flex shrink-0 items-center gap-1">
                          {opt.is_atm && (
                            <span className="rounded bg-amber-500/15 px-1 py-0.5 text-[9px] font-semibold text-amber-400">
                              ATM
                            </span>
                          )}
                          {opt.source === 'historify' && (
                            <span className="rounded bg-emerald-500/15 px-1 py-0.5 text-[9px] font-medium text-emerald-400">
                              {opt.intervals?.length ? opt.intervals.join(',') : 'Hist'}
                            </span>
                          )}
                          {opt.traded && (
                            <span className="rounded bg-blue-500/15 px-1 py-0.5 text-[9px] font-medium text-blue-400">
                              Traded
                            </span>
                          )}
                        </div>
                      </button>
                    ))
                  )}
                </div>
              </PopoverContent>
            </Popover>

            {/* Date Stepper */}
            <div className="inline-flex h-7 items-center rounded-md border bg-background px-0.5">
              <Button
                variant="ghost"
                size="icon"
                className="h-6 w-6"
                disabled={dayIdx <= 0}
                onClick={onPrevDay}
                title="Previous Trading Day"
              >
                <ChevronLeft className="h-3.5 w-3.5" />
              </Button>
              <select
                value={activeDateISO}
                onChange={(e) => onDateChange(e.target.value)}
                className="h-6 bg-transparent px-1 font-mono text-[11px] font-medium text-foreground outline-none"
              >
                {!timeline.dayBounds.length && <option value="">--</option>}
                {timeline.dayBounds.map((b) => (
                  <option key={b.dateISO} value={b.dateISO}>
                    {b.dateLabel}
                  </option>
                ))}
              </select>
              <Button
                variant="ghost"
                size="icon"
                className="h-6 w-6"
                disabled={dayIdx < 0 || dayIdx >= timeline.dayBounds.length - 1}
                onClick={onNextDay}
                title="Next Trading Day"
              >
                <ChevronRight className="h-3.5 w-3.5" />
              </Button>
            </div>

            {/* Native OpenAlgoChart TimeframeMenu */}
            <TimeframeMenu
              current={interval}
              groups={[
                { label: 'seconds', items: HOMEWORK_SECONDS_INTERVALS },
                { label: 'minutes', items: HOMEWORK_INTERVALS },
              ]}
              preferences={chartTimeframePreferences()}
              container={menuHost}
              canSelectInterval={() => true}
              onSelect={onIntervalChange}
            />

            {/* Chart Type Picker */}
            <DropdownMenu>
              <DropdownMenuTrigger asChild>
                <Button variant="ghost" size="icon" className="h-7 w-7" title={chartTypeDef.label}>
                  {chartTypeIcon(chartTypeDef.iconKey)}
                </Button>
              </DropdownMenuTrigger>
              <DropdownMenuContent container={menuHost} align="start" className="w-52">
                {CHART_TYPE_GROUPS.map((group, index) => (
                  <div key={group[0].value}>
                    {index > 0 ? <DropdownMenuSeparator /> : null}
                    {group.map((def) => (
                      <DropdownMenuItem
                        key={def.value}
                        onSelect={() => onChartTypeChange(def.value)}
                        className={cn('gap-2', def.value === chartTypeId && 'text-primary')}
                      >
                        {chartTypeIcon(def.iconKey)}
                        <span>{def.label}</span>
                      </DropdownMenuItem>
                    ))}
                  </div>
                ))}
              </DropdownMenuContent>
            </DropdownMenu>

            {/* Native OpenAlgoChart 100+ Indicators */}
            <Button
              variant="outline"
              size="sm"
              className="h-7 shrink-0 gap-1 px-2 text-xs"
              title="Indicators"
              onClick={() => setIndicatorsOpen(true)}
            >
              <BarChart3 className="h-3.5 w-3.5" />
              <span className="hidden md:inline">Indicators</span>
              {activeIndicators.length > 0 ? (
                <span className="rounded bg-primary/15 px-1 font-medium text-[10px] text-primary">
                  {activeIndicators.length}
                </span>
              ) : null}
            </Button>

            {/* Native OpenAlgoChart Bar Replay */}
            <Button
              variant="outline"
              size="sm"
              className={cn(
                'h-7 shrink-0 gap-1 px-2 text-xs',
                replay.mode !== 'off' && 'border-primary text-primary'
              )}
              title="Bar-by-Bar Candle Replay"
              onClick={() => (replay.mode === 'off' ? replay.arm() : replay.exit())}
            >
              <Rewind className="h-3.5 w-3.5" />
              <span className="hidden md:inline">Replay</span>
            </Button>

            {/* Drawing Undo / Redo */}
            <Button
              variant="ghost"
              size="icon"
              className="h-7 w-7 shrink-0"
              title="Undo drawing"
              disabled={!historyState.undo}
              onClick={() => widget?.draw.undo()}
            >
              <Undo2 className="h-3.5 w-3.5" />
            </Button>
            <Button
              variant="ghost"
              size="icon"
              className="h-7 w-7 shrink-0"
              title="Redo drawing"
              disabled={!historyState.redo}
              onClick={() => widget?.draw.redo()}
            >
              <Redo2 className="h-3.5 w-3.5" />
            </Button>

            <div className="hidden xl:block h-4 w-px bg-border mx-0.5" />

            {/* Live KPI Strip */}
            <div className="hidden xl:flex items-center gap-1 font-mono text-[11px]">
              <span className="px-1.5 py-0.5 rounded border bg-background text-foreground">
                {scopedExecCount} Exec
              </span>
              {scopedCancCount > 0 && (
                <span className="px-1.5 py-0.5 rounded border border-dashed text-muted-foreground">
                  {scopedCancCount} Canc
                </span>
              )}
              <span className="px-1.5 py-0.5 rounded border bg-background text-foreground">
                {scopedLots}L
              </span>
              <span className="px-1.5 py-0.5 rounded border bg-background text-foreground">
                {scopedRtCount} RT ({scopedWins}W/{scopedLosses}L)
              </span>
              <span
                className={cn(
                  'px-1.5 py-0.5 rounded border font-semibold',
                  scopedGrossPnl >= 0
                    ? 'bg-emerald-500/10 border-emerald-500/30 text-emerald-400'
                    : 'bg-red-500/10 border-red-500/30 text-red-400'
                )}
              >
                P&amp;L: {fmtMoney(scopedGrossPnl, timeline.curr)}
              </span>
            </div>
          </div>

          <div className="flex items-center gap-1 ml-auto">
            {activeDateISO && (
              <Button
                variant="outline"
                size="sm"
                className="h-7 px-2 text-xs"
                onClick={() => {
                  onClearSelection()
                  jumpToDate(activeDateISO)
                }}
                title="Fit Current Day"
              >
                Fit Day
              </Button>
            )}

            <Button
              variant="outline"
              size="sm"
              className="h-7 gap-1 px-2 text-xs"
              disabled={syncingToday}
              onClick={onSyncToday}
              title="Pull today's orderbook & tradebook from OpenAlgo and auto-fetch 1m candles"
            >
              <RefreshCw className={cn('h-3.5 w-3.5', syncingToday && 'animate-spin')} />
              <span className="hidden sm:inline">
                {syncingToday ? 'Syncing...' : 'Sync Today'}
              </span>
            </Button>

            <Button
              size="sm"
              className="h-7 gap-1 px-2.5 text-xs font-semibold"
              onClick={() => onOpenVault('files')}
              title="Import files, paste screenshot Trades JSON, or download from Historify"
            >
              <Upload className="h-3.5 w-3.5" />
              <span>+ Data</span>
              <span className="font-mono text-[10px] opacity-75">({allSessions.length}d)</span>
            </Button>

            <Button
              variant="outline"
              size="icon"
              className="h-7 w-7"
              onClick={onOpenOverlaySettings}
              title="Homework Markers, Zones & Auto-Download Settings"
            >
              <SlidersHorizontal className="h-3.5 w-3.5" />
            </Button>

            <DropdownMenu>
              <DropdownMenuTrigger asChild>
                <Button variant="ghost" size="icon" className="h-7 w-7" title="Chart image">
                  <Camera className="h-3.5 w-3.5" />
                </Button>
              </DropdownMenuTrigger>
              <DropdownMenuContent container={menuHost} align="end" className="w-44">
                <DropdownMenuItem onSelect={() => void copyChartImage()}>
                  Copy to clipboard
                </DropdownMenuItem>
                <DropdownMenuItem onSelect={downloadChartImage}>Download PNG</DropdownMenuItem>
              </DropdownMenuContent>
            </DropdownMenu>

            <Button
              variant="ghost"
              size="icon"
              className="h-7 w-7"
              title="Objects"
              onClick={() => widgetRef.current?.openObjects()}
            >
              <Shapes className="h-3.5 w-3.5" />
            </Button>

            <Button
              variant="ghost"
              size="icon"
              className="h-7 w-7"
              title="Chart settings"
              onClick={() => widgetRef.current?.openSettings()}
            >
              <Settings2 className="h-3.5 w-3.5" />
            </Button>

            <Button
              variant="ghost"
              size="icon"
              className="h-7 w-7"
              title={fullscreen ? 'Exit full screen' : 'Full screen'}
              onClick={toggleFullscreen}
            >
              {fullscreen ? (
                <Minimize2 className="h-3.5 w-3.5" />
              ) : (
                <Maximize2 className="h-3.5 w-3.5" />
              )}
            </Button>

            <Button
              variant={sidebarOpen ? 'secondary' : 'outline'}
              size="sm"
              className="h-7 gap-1 px-2 text-xs"
              onClick={onToggleSidebar}
              title="Show/Hide Homework Sidebar"
            >
              <PanelRight className="h-3.5 w-3.5" />
              <span className="hidden sm:inline">Panel</span>
            </Button>
          </div>
        </div>

        {/* CHART BODY */}
        <div className="relative flex-1 min-h-0 flex flex-col overflow-hidden">
          {activeSymbol && hasChartData ? (
            <OpenAlgoChart
              feed={feed}
              dataEndsAt={dataEndsAt}
              volume={volumeVisible}
              symbol={activeSymbol}
              exchange={activeExchange}
              interval={interval}
              chartType={widgetChartType(chartTypeId)}
              persistKey="homework"
              topbar={false}
              onReady={(instance) => {
                widgetRef.current = instance
                setWidget(instance)
              }}
              onIntervalRejected={(rejected) => {
                appToast.error(`Cannot draw ${rejected} candles.`)
              }}
            />
          ) : !isEmpty ? (
            <div className="flex-1 flex flex-col items-center justify-center p-6 text-center bg-black/90">
              <p className="text-sm font-semibold text-white mb-1">
                {activeSymbol} • {activeDateISO || 'No Candles'}
              </p>
              <p className="text-xs text-muted-foreground max-w-md mb-4">
                {isAutoDownloading
                  ? `Auto-downloading 1-minute candles for ${activeSymbol} (${activeDateISO}) via Historify...`
                  : 'Trades are saved for this day, but 1-minute candles are not in IndexedDB yet.'}
              </p>
              {!isAutoDownloading && activeDateISO && (
                <Button size="sm" onClick={onFetchMissingCandles}>
                  Download 1m Candles via Historify
                </Button>
              )}
            </div>
          ) : null}

          {/* MISSING CANDLES BANNER WHEN MULTI-DAY HAS ONE DAY WITHOUT BARS */}
          {!isEmpty && hasChartData && missingCandlesForActiveDay && (
            <div className="absolute top-3 left-1/2 -translate-x-1/2 z-20 flex items-center gap-2.5 px-3.5 py-2 rounded-lg bg-card/95 border border-amber-500/40 shadow-xl text-xs">
              <span className="text-amber-300 font-medium">
                {isAutoDownloading
                  ? `Auto-downloading 1m candles for ${activeDateISO} via Historify...`
                  : `No 1m candles in IndexedDB for ${activeDateISO}.`}
              </span>
              {!isAutoDownloading && (
                <Button size="sm" className="h-6 px-2.5 text-[11px]" onClick={onFetchMissingCandles}>
                  Download via Historify
                </Button>
              )}
            </div>
          )}

          {/* ACTIVE SELECTION BANNER */}
          {selectionBannerText && (
            <div className="absolute bottom-9 left-14 z-20 flex items-center gap-2 px-2.5 py-1 bg-card/95 border border-border rounded-md shadow-xl text-[11.5px]">
              <span className="text-foreground font-medium">{selectionBannerText}</span>
              <Button
                variant="outline"
                size="sm"
                onClick={onClearSelection}
                className="h-5 px-2 text-[10px]"
              >
                Clear
              </Button>
            </div>
          )}

          {/* DIRECT HIT-TESTED ORDER TOOLTIP */}
          {tooltip.visible && tooltip.orders.length > 0 && (
            <div
              style={{ left: tooltip.left, top: tooltip.top }}
              className="absolute z-35 pointer-events-none min-w-[195px] max-w-[295px] bg-[#0c0c0c]/95 backdrop-blur-md border border-[#3a3a3a] rounded-lg shadow-2xl px-2.5 py-2"
            >
              {tooltip.orders.map((ord, idx) => {
                const col = ord.cancelled ? '#a3a3a3' : MARKER_COLORS[ord.tradeType] || '#ffffff'
                const icon = ord.tradeType === 'LE' || ord.tradeType === 'SX' ? '▲' : '▼'
                const codeStr = ord.cancelled
                  ? `${icon} ${ord.tradeType} [CANC]`
                  : `${icon} ${ord.tradeType}`
                return (
                  <div
                    key={ord.uid}
                    className={idx > 0 ? 'pt-1.5 mt-1.5 border-t border-[#1c1c1c]' : ''}
                  >
                    <div className="flex items-center justify-between gap-2.5 mb-0.5">
                      <span
                        style={{ color: col }}
                        className="font-mono font-bold text-[12.5px] tracking-wide"
                      >
                        {codeStr}
                      </span>
                      <span
                        className={`font-mono font-bold text-[13px] ${
                          ord.cancelled ? 'text-neutral-300' : 'text-white'
                        }`}
                      >
                        {timeline.curr}
                        {ord.price.toFixed(2)}
                      </span>
                    </div>
                    <div className="text-[11px] text-neutral-300 flex justify-between gap-2">
                      <span
                        className={`font-semibold ${
                          ord.cancelled ? 'text-neutral-400' : 'text-white'
                        }`}
                      >
                        {ord.contract}
                      </span>
                      <span className="font-mono text-[10.5px]">
                        {ord.action} • {ord.orderType}
                      </span>
                    </div>
                    <div className="text-[10px] text-neutral-500 mt-0.5 font-mono flex justify-between gap-2">
                      <span>
                        {ord.lots}L ({ord.qty} qty)
                        {ord.cancelled ? ` • ${ord.status}` : ''}
                      </span>
                      <span>
                        {ord.shortDate} {ord.time24}
                      </span>
                    </div>
                  </div>
                )
              })}
            </div>
          )}

          {/* EMPTY VAULT OVERLAY */}
          {isEmpty && (
            <div className="absolute inset-0 z-20 flex items-center justify-center bg-background/95 p-5">
              <div className="max-w-[500px] w-full bg-card border rounded-xl p-6 text-center shadow-xl">
                <h2 className="text-base font-semibold text-foreground mb-2">
                  Trading Homework Player
                </h2>
                <p className="text-xs text-muted-foreground leading-relaxed mb-4">
                  Powered by OpenAlgo&apos;s charting engine. Sync today&apos;s trades directly
                  from OpenAlgo, paste screenshot-extracted Trades JSON (1m candles auto-download
                  via Historify), or drop your <b className="text-foreground">.json</b>,{' '}
                  <b className="text-foreground">.html</b>, or{' '}
                  <b className="text-foreground">.csv</b> files anywhere here.
                </p>
                <div className="flex flex-wrap justify-center gap-2">
                  <Button size="sm" onClick={onSyncToday} disabled={syncingToday}>
                    {syncingToday ? 'Syncing...' : 'Sync Today from OpenAlgo'}
                  </Button>
                  <Button
                    size="sm"
                    variant="outline"
                    onClick={() => onOpenVault('tradesJson')}
                  >
                    Paste Screenshot Trades JSON
                  </Button>
                  <Button size="sm" variant="secondary" onClick={onLoadDemo}>
                    Load 2-Day Demo
                  </Button>
                </div>
              </div>
            </div>
          )}
        </div>

        {/* Native OpenAlgoChart Context Menu & Bar Replay Transport */}
        <ChartContextMenu
          widget={widget}
          at={menuAt}
          onClose={() => setMenuAt(null)}
          railVisible={railVisible}
          onToggleRail={() => {
            if (onToggleRail) onToggleRail()
            else setLocalRailVisible((on) => !on)
          }}
          volumeVisible={volumeVisible}
          onToggleVolume={() => {
            if (onToggleVolume) onToggleVolume()
            else setLocalVolumeVisible((on) => !on)
          }}
        />
        <ChartReplayBar replay={replay} />

        <IndicatorPickerDialog
          open={indicatorsOpen}
          catalog={catalog}
          active={activeIndicators}
          onAdd={(indicatorId) => widget?.chart.addIndicator(indicatorId)}
          onRemove={(instanceId) => widget?.chart.removeIndicator(instanceId)}
          onSettings={openIndicatorSettings}
          onClose={() => setIndicatorsOpen(false)}
        />
      </div>
    )
  }
)
