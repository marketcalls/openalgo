/**
 * Multi-parameter sweep checklist & 2D robustness heatmap inside the Stress Test tab.
 */

import {
  ArrowLeftRight,
  Box,
  Grid3x3,
  Layers,
  PanelRightClose,
  PanelRightOpen,
  Play,
  Sparkles,
  Square,
  Trash2,
} from 'lucide-react'
import { lazy, Suspense, useEffect, useMemo, useRef, useState } from 'react'
import { stressArchiveApi } from '@/api/stressArchive'
import type { InputDeclaration, InputValue } from '@/lib/trading/backtestInputs'
import { moneyText, signedMoney } from '@/lib/trading/backtestFormat'
import {
  ALL_SLICE_VALUE,
  type AxisRangeBound,
  build3DCubeModel,
  build3DSurfaceModel,
  buildHeatmapMatrix,
  buildSweepCombinations,
  defaultAxisConfig,
  expandAxisValues,
  filterSweepPoints,
  inferAxisConfigsFromSuiteAxes,
  MAX_SWEEP_RUNS,
  resolvePopulatedSlices,
  runParameterSweep,
  type SweepAxisConfig,
  type SweepFilterState,
  type SweepMetric,
  type SweepProgress,
  type SweepRunResult,
  type SweepSavedSettings,
  type SweepSuiteResult,
} from '@/lib/trading/backtestSweep'
import { defaultPoolConcurrency, getHardwareConcurrency } from '@/lib/trading/backtestWorker'
import { readScript } from '@/lib/trading/openscriptFiles'
import { cn } from '@/lib/utils'

const BacktestSweep3D = lazy(() => import('./BacktestSweep3D'))

interface Props {
  file: string
  target: { symbol: string; exchange: string; interval: string } | null
  from: string
  to: string
  apiKey: string
  declarations: readonly InputDeclaration[]
  edited: Readonly<Record<string, string>>
  baseInputs: Record<string, unknown>
  currency: string
  runningBacktest: boolean
  seededSweep?: SweepSuiteResult | null
  onApplyInputs?: (patch: Record<string, string>, runNow?: boolean, openChart?: boolean) => void
  onArchivedSweep?: () => void
}

const METRIC_OPTIONS: Array<{ id: SweepMetric; label: string }> = [
  { id: 'netProfit', label: 'Net P&L' },
  { id: 'profitFactor', label: 'Profit Factor' },
  { id: 'winRatePct', label: 'Win Rate %' },
  { id: 'returnToDrawdown', label: 'Return / Max DD' },
  { id: 'maxDrawdown', label: 'Max Drawdown' },
]

const SWEEP_BATCH_OPTIONS = [200, 500, 1000, 2000, 5000] as const

function formatDurationCompact(totalSeconds: number): string {
  const s = Math.max(0, Math.round(totalSeconds))
  if (s < 60) return `${s}s`
  const m = Math.floor(s / 60)
  const rem = s % 60
  return rem > 0 ? `${m}m ${rem}s` : `${m}m`
}

const SWEEP_STORAGE_KEY = 'openalgo:stress-sweep:settings:v1'

interface StoredSweepStore {
  latest?: SweepSavedSettings
  byFile?: Record<string, SweepSavedSettings>
  byContext?: Record<string, SweepSavedSettings>
}

function readSweepStore(): StoredSweepStore {
  try {
    if (typeof window === 'undefined' || !window.localStorage) return {}
    const raw = window.localStorage.getItem(SWEEP_STORAGE_KEY)
    if (!raw) return {}
    const parsed = JSON.parse(raw)
    return parsed && typeof parsed === 'object' ? (parsed as StoredSweepStore) : {}
  } catch {
    return {}
  }
}

function capRecordEntries<T>(
  map: Record<string, T> | undefined,
  key: string,
  value: T,
  maxEntries = 40
): Record<string, T> {
  const next = { ...(map ?? {}), [key]: value }
  const keys = Object.keys(next)
  if (keys.length > maxEntries) {
    for (const drop of keys.slice(0, keys.length - maxEntries)) {
      delete next[drop]
    }
  }
  return next
}

function writeSweepSettingsToStore(
  settings: SweepSavedSettings,
  file?: string,
  contextKey?: string
) {
  try {
    if (typeof window === 'undefined' || !window.localStorage) return
    const store = readSweepStore()
    const nextStore: StoredSweepStore = {
      ...store,
      latest: settings,
      ...(file ? { byFile: capRecordEntries(store.byFile, file, settings) } : {}),
      ...(contextKey
        ? { byContext: capRecordEntries(store.byContext, contextKey, settings) }
        : {}),
    }
    window.localStorage.setItem(SWEEP_STORAGE_KEY, JSON.stringify(nextStore))
  } catch {
    // Ignore storage unavailability/quota failures
  }
}

function lookupSavedSweepSettings(
  file?: string,
  contextKey?: string,
  archived?: SweepSavedSettings
): SweepSavedSettings | null {
  const store = readSweepStore()
  const latest = store.latest
  const fileSaved = file ? store.byFile?.[file] : undefined
  const ctxSaved = contextKey ? store.byContext?.[contextKey] : undefined
  if (!latest && !fileSaved && !ctxSaved && !archived) return null
  return {
    ...(latest
      ? {
          showHostSettings: latest.showHostSettings,
          sampleIfExceeded: latest.sampleIfExceeded,
          sampleUnseen: latest.sampleUnseen,
          collateAndSave: latest.collateAndSave,
          viewMode: latest.viewMode,
          metric: latest.metric,
          filterState: latest.filterState,
        }
      : {}),
    ...fileSaved,
    ...ctxSaved,
    ...archived,
  }
}

function formatMetric(value: number | null, metric: SweepMetric, currency: string): string {
  if (value === null || !Number.isFinite(value)) return '-'
  if (metric === 'netProfit') return signedMoney(value, currency)
  if (metric === 'maxDrawdown') return moneyText(value, currency)
  if (metric === 'winRatePct') return `${value.toFixed(1)}%`
  return value.toFixed(2)
}

function cellBackground(
  value: number | null,
  min: number | null,
  max: number | null,
  metric: SweepMetric
): string | undefined {
  if (value === null || min === null || max === null) return undefined
  if (metric === 'netProfit' || metric === 'returnToDrawdown') {
    if (value >= 0) {
      const top = Math.max(1, max)
      const alpha = Math.min(0.45, 0.08 + (value / top) * 0.37)
      return `rgba(16, 185, 129, ${alpha.toFixed(3)})`
    }
    const bottom = Math.min(-1, min)
    const alpha = Math.min(0.45, 0.08 + (value / bottom) * 0.37)
    return `rgba(239, 68, 68, ${alpha.toFixed(3)})`
  }

  const span = max - min
  if (span <= 0) return 'rgba(16, 185, 129, 0.16)'
  const rawRatio = (value - min) / span
  const ratio = metric === 'maxDrawdown' ? 1 - rawRatio : rawRatio
  if (ratio >= 0.5) {
    const alpha = 0.08 + ((ratio - 0.5) / 0.5) * 0.35
    return `rgba(16, 185, 129, ${alpha.toFixed(3)})`
  }
  const alpha = 0.08 + ((0.5 - ratio) / 0.5) * 0.32
  return `rgba(239, 68, 68, ${alpha.toFixed(3)})`
}

export function BacktestSweepView({
  file,
  target,
  from,
  to,
  apiKey,
  declarations,
  edited,
  baseInputs,
  currency,
  runningBacktest,
  seededSweep = null,
  onApplyInputs,
  onArchivedSweep,
}: Props) {
  const initialSaved = useMemo(
    () => lookupSavedSweepSettings(file, seededSweep?.contextKey, seededSweep?.restoredSettings),
    // Initial mount snapshot only; reactive hydration happens in effects below
    // eslint-disable-next-line react-hooks/exhaustive-deps
    []
  )

  const [configs, setConfigs] = useState<Record<string, SweepAxisConfig>>({})
  const [selectedKeys, setSelectedKeys] = useState<string[]>([])
  const [showHostSettings, setShowHostSettings] = useState(
    initialSaved?.showHostSettings ?? false
  )
  const [sampleIfExceeded, setSampleIfExceeded] = useState(
    initialSaved?.sampleIfExceeded ?? false
  )
  const [batchLimit, setBatchLimit] = useState<number>(
    initialSaved?.batchLimit ?? MAX_SWEEP_RUNS
  )
  const [concurrencyLimit, setConcurrencyLimit] = useState<number>(
    initialSaved?.concurrency ?? 0
  )
  const [sampleUnseen, setSampleUnseen] = useState(initialSaved?.sampleUnseen ?? true)
  const [collateAndSave, setCollateAndSave] = useState(initialSaved?.collateAndSave ?? true)

  const [running, setRunning] = useState(false)
  const sweepStartedAtRef = useRef<number>(0)
  const [progress, setProgress] = useState<SweepProgress | null>(null)
  const [autoHydratedSuite, setAutoHydratedSuite] = useState<SweepSuiteResult | null>(null)
  const effectiveSeedSweep = seededSweep ?? autoHydratedSuite
  const [suite, setSuite] = useState<SweepSuiteResult | null>(effectiveSeedSweep)
  const [error, setError] = useState<string | null>(null)

  const [viewMode, setViewMode] = useState<'2d' | 'cube' | 'surface'>(
    initialSaved?.viewMode ??
      (seededSweep?.ok && seededSweep.axes.length >= 3 ? 'cube' : '2d')
  )
  const [metric, setMetric] = useState<SweepMetric>(initialSaved?.metric ?? 'netProfit')
  const [xKey, setXKey] = useState<string>(
    initialSaved?.xKey ?? seededSweep?.axes[0]?.key ?? ''
  )
  const [yKey, setYKey] = useState<string | null>(
    initialSaved?.yKey !== undefined ? initialSaved.yKey : (seededSweep?.axes[1]?.key ?? null)
  )
  const [zKey, setZKey] = useState<string | null>(
    initialSaved?.zKey !== undefined ? initialSaved.zKey : (seededSweep?.axes[2]?.key ?? null)
  )
  const [pinnedSlices, setPinnedSlices] = useState<Record<string, InputValue>>(
    initialSaved?.pinnedSlices ?? {}
  )
  const [axisBounds, setAxisBounds] = useState<Record<string, AxisRangeBound>>(
    initialSaved?.axisBounds ?? {}
  )
  const [inspectedRun, setInspectedRun] = useState<SweepRunResult | null>(null)
  const [showRunsTable, setShowRunsTable] = useState<boolean>(
    initialSaved?.showRunsTable ?? false
  )
  const [showSidebarChecklist, setShowSidebarChecklist] = useState<boolean>(true)
  const [runsSortKey, setRunsSortKey] = useState<string>('netProfit')
  const [runsSortDir, setRunsSortDir] = useState<'asc' | 'desc'>('desc')
  const runsTableBodyRef = useRef<HTMLTableSectionElement | null>(null)
  const camera3DRef = useRef<Record<string, unknown> | null>(null)

  const [filterState, setFilterState] = useState<SweepFilterState>(
    initialSaved?.filterState ?? {
      metric: 'netProfit',
      profitableOnly: false,
      keepPercent: 100,
      hollowMiddle: false,
      minTrades: 0,
      maxDrawdownCap: null,
      opacity: 0.78,
      pointSize: 6,
    }
  )

  const abortRef = useRef<AbortController | null>(null)
  useEffect(() => () => abortRef.current?.abort(), [])

  // Build sweepable candidates from declarations
  const sweepable = useMemo(() => {
    const out: Array<{ decl: InputDeclaration; config: SweepAxisConfig }> = []
    for (const decl of declarations) {
      const cfg = defaultAxisConfig(decl, edited[decl.key])
      if (cfg) out.push({ decl, config: cfg })
    }
    return out
  }, [declarations, edited])

  const hydratedChecklistKeyRef = useRef<string | null>(null)
  const autoLoadTargetRef = useRef<string | null>(null)

  // Reset selections when switching to an unseeded script
  const prevFileRef = useRef(file)
  useEffect(() => {
    if (prevFileRef.current !== file) {
      prevFileRef.current = file
      hydratedChecklistKeyRef.current = null
      autoLoadTargetRef.current = null
      abortRef.current?.abort()
      setRunning(false)
      setError(null)
      setInspectedRun(null)
      if (!seededSweep?.ok || (seededSweep.strategyFile && seededSweep.strategyFile !== file)) {
        setAutoHydratedSuite(null)
        setSuite(null)
        setSelectedKeys([])
        setConfigs({})
      }
    }
  }, [file, seededSweep])

  // Auto-load the latest saved/collated sweep for the current strategy + security when opening fresh
  const autoHydrateKey = target
    ? `${file}|${target.symbol}|${target.exchange}|${target.interval}`
    : ''
  useEffect(() => {
    if (seededSweep?.ok || !file || !target || running) return
    if (autoLoadTargetRef.current === autoHydrateKey) return
    autoLoadTargetRef.current = autoHydrateKey

    if (
      suite?.ok &&
      suite.strategyFile === file &&
      suite.symbol === target.symbol &&
      suite.exchange === target.exchange &&
      suite.interval === target.interval
    ) {
      return
    }

    let alive = true
    void (async () => {
      try {
        const list = await stressArchiveApi.listRuns({
          kind: 'sweep',
          security: target.symbol,
          interval: target.interval,
          limit: 25,
        })
        if (!alive) return
        const targetMatch = (list.runs ?? []).find(
          (r) =>
            r.strategyFile === file &&
            r.symbol === target.symbol &&
            r.exchange === target.exchange &&
            r.interval === target.interval &&
            r.startDate === from &&
            r.endDate === to
        )
        if (!targetMatch) return

        const detail = await stressArchiveApi.getRun(targetMatch.id)
        if (!alive || !detail.cells || detail.cells.length === 0) return

        const restoredSettings = detail.payload?.sweepSettings as SweepSavedSettings | undefined
        const totalGridCount =
          typeof detail.payload?.totalGridCount === 'number'
            ? detail.payload.totalGridCount
            : restoredSettings?.totalGridCount

        setAutoHydratedSuite({
          ok: true,
          strategyFile: detail.strategyFile,
          contextKey: detail.contextKey,
          strategyHash: detail.strategyHash,
          totalGridCount,
          restoredSettings,
          symbol: detail.symbol,
          exchange: detail.exchange,
          interval: detail.interval,
          currency: detail.currency || 'INR',
          barCount: detail.barCount,
          axes: detail.axes.map((a) => ({ key: a.key, label: a.label, values: a.values })),
          runs: detail.cells,
        })
      } catch {
        // Non-blocking fallback when no archived sweep exists or API unavailable
      }
    })()

    return () => {
      alive = false
    }
  }, [seededSweep, file, target, from, to, autoHydrateKey, running, suite])

  // Hydrate when a saved sweep is loaded from Stress & Sweep Archive (or auto-loaded for target)
  useEffect(() => {
    if (!effectiveSeedSweep?.ok) return
    hydratedChecklistKeyRef.current = null
    setSuite(effectiveSeedSweep)

    const saved = lookupSavedSweepSettings(
      effectiveSeedSweep.strategyFile ?? file,
      effectiveSeedSweep.contextKey,
      effectiveSeedSweep.restoredSettings
    )
    const axisKeys = new Set(effectiveSeedSweep.axes.map((a) => a.key))
    const nextX =
      saved?.xKey && axisKeys.has(saved.xKey) ? saved.xKey : (effectiveSeedSweep.axes[0]?.key ?? '')
    const nextY =
      saved?.yKey !== undefined
        ? saved.yKey && axisKeys.has(saved.yKey) && saved.yKey !== nextX
          ? saved.yKey
          : null
        : (effectiveSeedSweep.axes[1]?.key ?? null)
    const nextZ =
      saved?.zKey !== undefined
        ? saved.zKey && axisKeys.has(saved.zKey) && saved.zKey !== nextX && saved.zKey !== nextY
          ? saved.zKey
          : null
        : (effectiveSeedSweep.axes[2]?.key ?? null)

    setXKey(nextX)
    setYKey(nextY)
    setZKey(nextZ)

    const resolvedViewMode: '2d' | 'cube' | 'surface' = saved?.viewMode
      ? saved.viewMode === 'cube' && effectiveSeedSweep.axes.length < 3
        ? effectiveSeedSweep.axes.length >= 2
          ? 'surface'
          : '2d'
        : saved.viewMode === 'surface' && !nextY
          ? '2d'
          : saved.viewMode
      : effectiveSeedSweep.axes.length >= 3
        ? 'cube'
        : '2d'

    setViewMode(resolvedViewMode)

    const targetExtraAxes = effectiveSeedSweep.axes.filter(
      (a) =>
        a.key !== nextX &&
        a.key !== nextY &&
        (resolvedViewMode !== 'cube' || a.key !== nextZ)
    )
    const requiredKeys =
      resolvedViewMode === 'cube' && nextZ
        ? [nextX, nextY, nextZ].filter((k): k is string => Boolean(k))
        : [nextX, nextY].filter((k): k is string => Boolean(k))

    const seedPreferredSlices: Record<string, InputValue> = {
      ...(saved?.pinnedSlices ?? {}),
    }
    if (saved?.axisConfigs) {
      for (const axis of targetExtraAxes) {
        if (axis.key in seedPreferredSlices) continue
        const cfg = saved.axisConfigs[axis.key]
        if (!cfg) continue
        const vals = expandAxisValues(cfg)
        if (vals.length === 1) {
          seedPreferredSlices[axis.key] = vals[0]
        }
      }
    }

    const resolvedSlices = resolvePopulatedSlices(
      effectiveSeedSweep.runs,
      targetExtraAxes,
      requiredKeys,
      seedPreferredSlices,
      resolvedViewMode === 'cube' || resolvedViewMode === 'surface'
    )
    setPinnedSlices(resolvedSlices)

    if (saved?.metric) setMetric(saved.metric)
    if (saved?.batchLimit) setBatchLimit(saved.batchLimit)
    if (saved?.concurrency !== undefined) setConcurrencyLimit(saved.concurrency)
    if (saved?.axisBounds) setAxisBounds(saved.axisBounds)
    if (saved?.filterState) setFilterState(saved.filterState)
    if (saved?.showRunsTable !== undefined) setShowRunsTable(saved.showRunsTable)
    if (saved?.showHostSettings !== undefined) setShowHostSettings(saved.showHostSettings)
    if (saved?.sampleIfExceeded !== undefined) setSampleIfExceeded(saved.sampleIfExceeded)
    if (saved?.sampleUnseen !== undefined) setSampleUnseen(saved.sampleUnseen)
    if (saved?.collateAndSave !== undefined) setCollateAndSave(saved.collateAndSave)
  }, [effectiveSeedSweep, file])

  // Hydrate checklist selection & parameter ranges when declarations finish compiling
  const sweepableSignature = sweepable.map((s) => s.decl.key).join(',')
  useEffect(() => {
    if (sweepable.length === 0) return
    const targetFile = file || effectiveSeedSweep?.strategyFile || ''
    const hydrationKey = `${targetFile}|${effectiveSeedSweep?.contextKey ?? ''}|${effectiveSeedSweep?.runs.length ?? 0}|${sweepableSignature}`
    const defaults: Record<string, SweepAxisConfig> = {}
    for (const item of sweepable) {
      defaults[item.decl.key] = item.config
    }

    if (hydratedChecklistKeyRef.current !== hydrationKey) {
      hydratedChecklistKeyRef.current = hydrationKey
      const saved = lookupSavedSweepSettings(
        targetFile,
        effectiveSeedSweep?.contextKey,
        effectiveSeedSweep?.restoredSettings
      )
      const inferred =
        effectiveSeedSweep?.ok && effectiveSeedSweep.axes.length > 0
          ? inferAxisConfigsFromSuiteAxes(effectiveSeedSweep.axes, defaults)
          : {}

      const mergedConfigs: Record<string, SweepAxisConfig> = { ...defaults, ...inferred }
      if (saved?.axisConfigs) {
        for (const [key, cfg] of Object.entries(saved.axisConfigs)) {
          if (defaults[key] && cfg && cfg.kind === defaults[key].kind) {
            mergedConfigs[key] = cfg
          }
        }
      }
      setConfigs(mergedConfigs)

      const validKeySet = new Set(sweepable.map((s) => s.decl.key))
      const savedKeys = (saved?.selectedKeys ?? []).filter((k) => validKeySet.has(k))
      if (savedKeys.length > 0) {
        setSelectedKeys(savedKeys)
      } else if (effectiveSeedSweep?.ok && effectiveSeedSweep.axes.length > 0) {
        const archiveAxisKeys = effectiveSeedSweep.axes
          .map((a) => a.key)
          .filter((k) => validKeySet.has(k))
        if (archiveAxisKeys.length > 0) {
          setSelectedKeys(archiveAxisKeys)
        }
      } else {
        const preferred = sweepable
          .filter((s) => s.decl.group !== 'Backtest Settings' && s.config.kind === 'number')
          .slice(0, 2)
          .map((s) => s.decl.key)
        setSelectedKeys(
          preferred.length > 0 ? preferred : sweepable.slice(0, 1).map((s) => s.decl.key)
        )
      }

      if (saved?.showHostSettings !== undefined) setShowHostSettings(saved.showHostSettings)
      if (saved?.sampleIfExceeded !== undefined) setSampleIfExceeded(saved.sampleIfExceeded)
      if (saved?.sampleUnseen !== undefined) setSampleUnseen(saved.sampleUnseen)
      if (saved?.collateAndSave !== undefined) setCollateAndSave(saved.collateAndSave)
      if (saved?.metric) setMetric(saved.metric)
      if (saved?.batchLimit) setBatchLimit(saved.batchLimit)
      if (saved?.concurrency !== undefined) setConcurrencyLimit(saved.concurrency)
      if (saved?.axisBounds) setAxisBounds(saved.axisBounds)
      if (saved?.filterState) setFilterState(saved.filterState)
      if (saved?.showRunsTable !== undefined) setShowRunsTable(saved.showRunsTable)
      return
    }

    // Subsequent edits to base input defaults keep existing customized configs intact
    setConfigs((prev) => {
      const next = { ...prev }
      let changed = false
      for (const item of sweepable) {
        if (!next[item.decl.key]) {
          next[item.decl.key] = item.config
          changed = true
        }
      }
      return changed ? next : prev
    })
  }, [sweepable, sweepableSignature, file, effectiveSeedSweep])

  // Persist user's last-used checklist, ranges & view settings automatically to localStorage
  useEffect(() => {
    if (!hydratedChecklistKeyRef.current || sweepable.length === 0) return
    const snapshot: SweepSavedSettings = {
      selectedKeys,
      axisConfigs: configs,
      batchLimit,
      concurrency: concurrencyLimit,
      showHostSettings,
      sampleIfExceeded,
      sampleUnseen,
      collateAndSave,
      viewMode,
      metric,
      xKey,
      yKey,
      zKey,
      pinnedSlices,
      axisBounds,
      filterState,
      totalGridCount: suite?.totalGridCount,
      showRunsTable,
    }
    writeSweepSettingsToStore(snapshot, file, suite?.contextKey ?? seededSweep?.contextKey)
  }, [
    configs,
    selectedKeys,
    batchLimit,
    concurrencyLimit,
    showHostSettings,
    sampleIfExceeded,
    sampleUnseen,
    collateAndSave,
    viewMode,
    metric,
    xKey,
    yKey,
    zKey,
    pinnedSlices,
    axisBounds,
    filterState,
    showRunsTable,
    suite?.totalGridCount,
    suite?.contextKey,
    seededSweep?.contextKey,
    file,
    sweepable.length,
  ])

  const activeAxes = useMemo(
    () =>
      selectedKeys
        .map((k) => configs[k])
        .filter((cfg): cfg is SweepAxisConfig => cfg !== undefined),
    [selectedKeys, configs]
  )

  const activeAxisValuesMap = useMemo(() => {
    const map = new Map<string, InputValue[]>()
    for (const ax of activeAxes) {
      map.set(ax.key, expandAxisValues(ax))
    }
    return map
  }, [activeAxes])

  const gridPreview = useMemo(
    () =>
      buildSweepCombinations(activeAxes, {
        maxRuns: batchLimit,
        sampleIfExceeded,
      }),
    [activeAxes, batchLimit, sampleIfExceeded]
  )

  const toggleKey = (key: string) => {
    setSelectedKeys((prev) =>
      prev.includes(key) ? prev.filter((k) => k !== key) : [...prev, key]
    )
  }

  const updateNumericAxis = (key: string, field: 'min' | 'max' | 'step', raw: string) => {
    const val = Number(raw)
    if (!Number.isFinite(val)) return
    setConfigs((prev) => {
      const cur = prev[key]
      if (!cur || cur.kind !== 'number') return prev
      return {
        ...prev,
        [key]: { ...cur, [field]: val },
      }
    })
  }

  const toggleOptionValue = (key: string, value: InputValue) => {
    setConfigs((prev) => {
      const cur = prev[key]
      if (!cur || cur.kind === 'number') return prev
      const exists = cur.values.some((v) => String(v) === String(value))
      const nextValues = exists
        ? cur.values.filter((v) => String(v) !== String(value))
        : [...cur.values, value]
      return {
        ...prev,
        [key]: { ...cur, values: nextValues },
      }
    })
  }

  const startSweep = async () => {
    if (!file || !target || activeAxes.length === 0) return
    abortRef.current?.abort()
    const controller = new AbortController()
    abortRef.current = controller

    sweepStartedAtRef.current = Date.now()
    setRunning(true)
    setError(null)
    setInspectedRun(null)
    setProgress({
      completed: 0,
      total: Math.max(1, gridPreview.combinations.length),
      currentLabel: 'Preparing bars...',
    })

    const applyAndSaveSweep = (res: SweepSuiteResult, notifyArchiveList: boolean) => {
      const resWithFile: SweepSuiteResult = { ...res, strategyFile: file }
      setSuite(resWithFile)
      const axisKeys = new Set(res.axes.map((a) => a.key))
      const nextX = axisKeys.has(xKey) ? xKey : (res.axes[0]?.key ?? '')
      const nextY =
        yKey && axisKeys.has(yKey) && yKey !== nextX
          ? yKey
          : (res.axes.find((a) => a.key !== nextX)?.key ?? null)
      const nextZ =
        zKey && axisKeys.has(zKey) && zKey !== nextX && zKey !== nextY
          ? zKey
          : (res.axes.find((a) => a.key !== nextX && a.key !== nextY)?.key ?? null)
      setXKey(nextX)
      setYKey(nextY)
      setZKey(nextZ)
      const targetExtraAxes = res.axes.filter(
        (a) => a.key !== nextX && a.key !== nextY && (viewMode !== 'cube' || a.key !== nextZ)
      )
      const preferredSlices: Record<string, InputValue> = {}
      for (const axis of targetExtraAxes) {
        const sweptVals = activeAxisValuesMap.get(axis.key)
        if (pinnedSlices[axis.key] === ALL_SLICE_VALUE) {
          preferredSlices[axis.key] = ALL_SLICE_VALUE
        } else if (sweptVals && sweptVals.length === 1) {
          preferredSlices[axis.key] = sweptVals[0]
        } else if (
          pinnedSlices[axis.key] !== undefined &&
          (sweptVals ?? axis.values).some((v) => String(v) === String(pinnedSlices[axis.key]))
        ) {
          preferredSlices[axis.key] = pinnedSlices[axis.key]
        } else if (viewMode === 'cube' && axis.values.length > 1) {
          preferredSlices[axis.key] = ALL_SLICE_VALUE
        } else if (sweptVals && sweptVals.length > 0) {
          preferredSlices[axis.key] = sweptVals[0]
        } else if (axis.values.length > 0) {
          preferredSlices[axis.key] = axis.values[0]
        }
      }
      const requiredKeys =
        viewMode === 'cube' && nextZ
          ? [nextX, nextY, nextZ].filter((k): k is string => Boolean(k))
          : [nextX, nextY].filter((k): k is string => Boolean(k))
      const slices = resolvePopulatedSlices(
        res.runs,
        targetExtraAxes,
        requiredKeys,
        preferredSlices,
        viewMode === 'cube'
      )
      setPinnedSlices(slices)

      const savedSnapshot: SweepSavedSettings = {
        selectedKeys,
        axisConfigs: configs,
        batchLimit,
        concurrency: concurrencyLimit,
        showHostSettings,
        sampleIfExceeded,
        sampleUnseen,
        collateAndSave,
        viewMode,
        metric,
        xKey: nextX,
        yKey: nextY,
        zKey: nextZ,
        pinnedSlices: slices,
        axisBounds,
        filterState,
        totalGridCount: res.totalGridCount,
        showRunsTable,
      }
      writeSweepSettingsToStore(savedSnapshot, file, res.contextKey)

      if (collateAndSave) {
        const bestOk = res.runs
          .filter((r) => r.ok)
          .sort((a, b) => b.netProfit - a.netProfit)[0]
        void stressArchiveApi
          .saveRun({
            kind: 'sweep',
            contextKey: res.contextKey,
            strategyFile: file,
            strategyHash: res.strategyHash,
            symbol: target.symbol,
            exchange: target.exchange,
            interval: target.interval,
            startDate: from,
            endDate: to,
            currency: res.currency,
            barCount: res.barCount,
            bestNetProfit: bestOk?.netProfit ?? 0,
            comboCount: res.runs.length,
            axes: res.axes,
            inputs: baseInputs,
            payload: {
              cachedCount: res.cachedCount ?? 0,
              newRunCount: res.newRunCount ?? res.runs.length,
              totalGridCount: res.totalGridCount,
              axes: res.axes,
              sweepSettings: savedSnapshot,
            },
            cells: res.runs,
          })
          .then(() => {
            if (notifyArchiveList) onArchivedSweep?.()
          })
          .catch(() => {
            // Archiving never blocks interactive sweep results
          })
      }
    }

    try {
      const source = await readScript(file, controller.signal)
      const res = await runParameterSweep(
        {
          file,
          source,
          inputs: baseInputs,
          symbol: target.symbol,
          exchange: target.exchange,
          interval: target.interval,
          startDate: from,
          endDate: to,
          apiKey,
          signal: controller.signal,
        },
        activeAxes,
        {
          maxRuns: batchLimit,
          concurrency: concurrencyLimit > 0 ? concurrencyLimit : defaultPoolConcurrency(),
          sampleIfExceeded,
          sampleUnseen,
          checkpointInterval: 100,
          onCheckpoint: (partial) => {
            if (!controller.signal.aborted) {
              applyAndSaveSweep(partial, false)
            }
          },
          fetchCollatedCells: collateAndSave
            ? (ctx) => stressArchiveApi.getCollatedCells(ctx)
            : undefined,
          onProgress: (p) => {
            if (!controller.signal.aborted) setProgress(p)
          },
        }
      )

      if (controller.signal.aborted) {
        // Save any partial progress completed before user stopped the sweep
        if (res.runs.length > 0 && (res.newRunCount ?? 0) > 0) {
          applyAndSaveSweep({ ...res, ok: true, problem: undefined }, true)
        }
        return
      }
      if (!res.ok) {
        setError(res.problem || 'Parameter sweep failed.')
      } else {
        applyAndSaveSweep(res, true)
      }
    } catch (err) {
      if (!controller.signal.aborted) {
        setError(err instanceof Error ? err.message : 'Parameter sweep failed unexpectedly.')
      }
    } finally {
      if (abortRef.current === controller) {
        setRunning(false)
      }
    }
  }

  const stopSweep = () => {
    abortRef.current?.abort()
    setRunning(false)
    setProgress(null)
  }

  const effectiveFilter = useMemo<SweepFilterState>(
    () => ({
      ...filterState,
      metric,
      hollowMiddle: viewMode === 'cube' ? filterState.hollowMiddle : false,
    }),
    [filterState, metric, viewMode]
  )

  const extraAxes = useMemo(() => {
    if (!suite?.ok) return []
    return suite.axes.filter(
      (a) => a.key !== xKey && a.key !== yKey && (viewMode !== 'cube' || a.key !== zKey)
    )
  }, [suite, xKey, yKey, zKey, viewMode])

  const activePinned = useMemo(() => {
    const out: Record<string, InputValue> = {}
    for (const ax of extraAxes) {
      if (ax.key in pinnedSlices) {
        out[ax.key] = pinnedSlices[ax.key]
        continue
      }
      const checklistVals = activeAxisValuesMap.get(ax.key)
      if (checklistVals && checklistVals.length === 1) {
        out[ax.key] = checklistVals[0]
      } else if ((viewMode === 'cube' || viewMode === 'surface') && ax.values.length > 1) {
        out[ax.key] = ALL_SLICE_VALUE
      } else if (checklistVals && checklistVals.length > 0) {
        out[ax.key] = checklistVals[0]
      } else if (ax.values.length > 0) {
        out[ax.key] = ax.values[0]
      }
    }
    return out
  }, [extraAxes, pinnedSlices, activeAxisValuesMap, viewMode])

  const activeAxisBounds = useMemo(() => {
    const out: Record<string, AxisRangeBound> = {}
    if (xKey && axisBounds[xKey]) out[xKey] = axisBounds[xKey]
    if (yKey && axisBounds[yKey]) out[yKey] = axisBounds[yKey]
    if (viewMode === 'cube' && zKey && axisBounds[zKey]) out[zKey] = axisBounds[zKey]
    return out
  }, [xKey, yKey, zKey, viewMode, axisBounds])

  const filteredSlice = useMemo(() => {
    if (!suite?.ok) return null
    return filterSweepPoints(suite.runs, effectiveFilter, activePinned, activeAxisBounds)
  }, [suite, effectiveFilter, activePinned, activeAxisBounds])

  const heatmap = useMemo(() => {
    if (!suite?.ok || !xKey) return null
    const runsForHeatmap = filteredSlice ? filteredSlice.filteredRuns : suite.runs
    return buildHeatmapMatrix(
      { axes: suite.axes, runs: runsForHeatmap },
      xKey,
      yKey,
      metric,
      activePinned,
      activeAxisBounds
    )
  }, [suite, filteredSlice, xKey, yKey, metric, activePinned, activeAxisBounds])

  const cubeModel = useMemo(() => {
    if (!suite?.ok || viewMode !== 'cube' || !xKey || !yKey || !zKey || !filteredSlice) {
      return null
    }
    let bestRunId: string | null = null
    let bestPlateauRunId: string | null = null
    if (heatmap) {
      for (const r of heatmap.rows) {
        for (const c of r) {
          if (c.key === heatmap.bestCellKey && c.run) bestRunId = c.run.id
          if (c.key === heatmap.bestPlateauCellKey && c.run) bestPlateauRunId = c.run.id
        }
      }
    }
    return build3DCubeModel(
      filteredSlice.filteredRuns,
      suite.axes,
      xKey,
      yKey,
      zKey,
      metric,
      effectiveFilter.opacity,
      effectiveFilter.pointSize,
      bestRunId,
      bestPlateauRunId,
      activeAxisBounds
    )
  }, [suite, viewMode, xKey, yKey, zKey, filteredSlice, metric, effectiveFilter, heatmap, activeAxisBounds])

  const surfaceModel = useMemo(() => {
    if (!suite?.ok || viewMode !== 'surface' || !heatmap) return null
    return build3DSurfaceModel(heatmap, suite.axes, activeAxisBounds)
  }, [suite, viewMode, heatmap, activeAxisBounds])

  // Select best plateau cell automatically when heatmap changes
  useEffect(() => {
    if (!heatmap) {
      setInspectedRun(null)
      return
    }
    const targetKey = heatmap.bestPlateauCellKey ?? heatmap.bestCellKey
    if (!targetKey) {
      setInspectedRun(null)
      return
    }
    for (const row of heatmap.rows) {
      const found = row.find((c) => c.key === targetKey)
      if (found?.run) {
        setInspectedRun(found.run)
        break
      }
    }
  }, [heatmap])

  useEffect(() => {
    if (!showRunsTable || !inspectedRun || !runsTableBodyRef.current) return
    const targetEl = runsTableBodyRef.current.querySelector(
      `[data-run-id="${CSS.escape(inspectedRun.id)}"]`
    ) as HTMLElement | null
    targetEl?.scrollIntoView?.({ block: 'nearest', behavior: 'smooth' })
  }, [inspectedRun, showRunsTable])

  const sortedTableRuns = useMemo(() => {
    const source = filteredSlice ? filteredSlice.filteredRuns : suite?.ok ? suite.runs : []
    const dir = runsSortDir === 'asc' ? 1 : -1
    const getSortVal = (run: SweepRunResult): number => {
      if (runsSortKey === 'totalLotsTraded') return run.totalLotsTraded ?? -1
      if (runsSortKey === 'tradeCount') return run.tradeCount
      if (runsSortKey === 'netProfit') return run.netProfit
      if (runsSortKey === 'maxDrawdown') return run.maxDrawdown
      if (runsSortKey === 'winRatePct') return run.winRatePct ?? -1
      if (runsSortKey === 'profitFactor') return run.profitFactor ?? -1
      if (runsSortKey === 'avgWin') return run.avgWin ?? -Infinity
      if (runsSortKey === 'avgLoss') return run.avgLoss ?? -Infinity
      if (runsSortKey === 'returnToDrawdown') return run.returnToDrawdown ?? -Infinity
      return run.netProfit
    }
    return [...source].sort((a, b) => (getSortVal(a) - getSortVal(b)) * dir)
  }, [filteredSlice, suite, runsSortKey, runsSortDir])

  const grouped = useMemo(() => {
    const groups = new Map<string, Array<{ decl: InputDeclaration; config: SweepAxisConfig }>>()
    for (const item of sweepable) {
      if (!showHostSettings && item.decl.group === 'Backtest Settings') continue
      const g = item.decl.group || 'Strategy Parameters'
      const list = groups.get(g) ?? []
      list.push(item)
      groups.set(g, list)
    }
    return [...groups.entries()]
  }, [sweepable, showHostSettings])

  const hasHostSettings = sweepable.some((s) => s.decl.group === 'Backtest Settings')
  const blockedByLimit = gridPreview.totalCount > batchLimit && !sampleIfExceeded
  const canRun =
    Boolean(file && target) &&
    !runningBacktest &&
    !running &&
    gridPreview.combinations.length > 0 &&
    !blockedByLimit

  const applyPatch = (run: SweepRunResult, runNow: boolean, openChart = false) => {
    const patch: Record<string, string> = {}
    for (const [k, v] of Object.entries(run.values)) {
      patch[k] = String(v)
    }
    if (openChart && file && target) {
      const mergedForFile: Record<string, string> = { ...edited, ...patch }
      try {
        window.localStorage.setItem('trading.panel.backtest.file', file)
        window.localStorage.setItem('trading.panel.backtest.marks', 'on')
        const raw = window.localStorage.getItem('trading.panel.backtest.inputs')
        const map = raw ? (JSON.parse(raw) as Record<string, Record<string, string>>) : {}
        map[file] = mergedForFile
        window.localStorage.setItem('trading.panel.backtest.inputs', JSON.stringify(map))
      } catch {
        // Non-blocking storage fallback
      }
      if (onApplyInputs) {
        onApplyInputs(patch, runNow, openChart)
        return
      }
      const qs = new URLSearchParams({
        symbol: target.symbol,
        exchange: target.exchange,
        interval: target.interval,
        openPanel: 'backtest',
        btFile: file,
        btFrom: from,
        btTo: to,
        btInputs: JSON.stringify(mergedForFile),
      })
      window.open(`/trading?${qs.toString()}`, '_blank', 'noopener,noreferrer')
      return
    }
    if (onApplyInputs) {
      onApplyInputs(patch, runNow, openChart)
    }
  }

  const hasHeatmapResults = Boolean(suite?.ok && heatmap)

  const renderParameterChecklist = (inSidebar: boolean) => (
    <div
      className={cn(
        'flex flex-col gap-2 rounded border border-border',
        inSidebar ? 'bg-background/50 p-2' : 'bg-card/40 p-2.5'
      )}
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <button
          type="button"
          onClick={() => inSidebar && setShowSidebarChecklist((v) => !v)}
          className={cn(
            'flex items-center gap-1.5 text-left font-semibold',
            inSidebar ? 'cursor-pointer text-[11px]' : 'cursor-default text-xs'
          )}
          title={inSidebar ? 'Collapse or expand sweep parameters' : undefined}
        >
          <Grid3x3 className="h-3.5 w-3.5 text-primary" />
          <span>{inSidebar ? 'Parameters & Run' : 'Parameter Checklist & Ranges'}</span>
        </button>

        <div className="flex flex-wrap items-center gap-2 text-[10px]">
          <span
            className={cn(
              'font-mono',
              blockedByLimit ? 'font-medium text-amber-500' : 'text-muted-foreground'
            )}
          >
            {gridPreview.totalCount.toLocaleString()} {inSidebar ? 'combos' : 'combinations'}
            {gridPreview.truncated && sampleIfExceeded
              ? ` (${gridPreview.combinations.length})`
              : ''}
          </span>
          {inSidebar && (
            <button
              type="button"
              onClick={() => setShowSidebarChecklist((v) => !v)}
              className="rounded border border-border px-1.5 py-0.5 text-[10px] text-muted-foreground hover:bg-accent hover:text-foreground"
            >
              {showSidebarChecklist ? 'Hide' : 'Show'}
            </button>
          )}
        </div>
      </div>

      {(!inSidebar || showSidebarChecklist) && (
        <>
          {hasHostSettings && (
            <label className="flex cursor-pointer items-center gap-1.5 text-[11px] text-muted-foreground">
              <input
                type="checkbox"
                checked={showHostSettings}
                onChange={(e) => setShowHostSettings(e.target.checked)}
                className="h-3.5 w-3.5 accent-primary"
              />
              Show Backtest Settings
            </label>
          )}

          {sweepable.length === 0 ? (
            <p className="rounded border border-dashed border-border p-3 text-center text-xs text-muted-foreground">
              This strategy declares no adjustable numeric, select, or boolean inputs to sweep.
            </p>
          ) : (
            <div className="flex flex-col gap-2">
              {grouped.map(([groupName, items]) => (
                <div key={groupName} className="flex flex-col gap-1">
                  <span className="text-[10px] font-medium uppercase tracking-wide text-muted-foreground">
                    {groupName}
                  </span>
                  <div
                    className={cn(
                      'grid grid-cols-1 gap-1.5',
                      !inSidebar && 'md:grid-cols-2'
                    )}
                  >
                    {items.map(({ decl }) => {
                      const cfg = configs[decl.key]
                      if (!cfg) return null
                      const checked = selectedKeys.includes(decl.key)
                      const count = checked ? expandAxisValues(cfg).length : 0

                      return (
                        <div
                          key={decl.key}
                          className={cn(
                            'flex flex-col gap-1.5 rounded border text-[11px]',
                            inSidebar ? 'px-2 py-1.5' : 'px-2.5 py-2',
                            checked
                              ? 'border-primary/50 bg-accent/25'
                              : 'border-border/70 bg-background/40'
                          )}
                        >
                          <div className="flex items-center justify-between gap-2">
                            <label className="flex cursor-pointer items-center gap-2 font-medium">
                              <input
                                type="checkbox"
                                checked={checked}
                                onChange={() => toggleKey(decl.key)}
                                className="h-3.5 w-3.5 accent-primary"
                              />
                              <span>{decl.label}</span>
                            </label>
                            {checked && (
                              <span className="font-mono text-[10px] text-muted-foreground">
                                {count} val{count === 1 ? '' : 's'}
                              </span>
                            )}
                          </div>

                          {checked && cfg.kind === 'number' && (
                            <div className="grid grid-cols-3 gap-1.5 pl-5">
                              <label className="flex flex-col gap-0.5 text-[10px] text-muted-foreground">
                                Min
                                <input
                                  type="number"
                                  value={cfg.min}
                                  step={cfg.step}
                                  min={cfg.declaredMin ?? undefined}
                                  max={cfg.declaredMax ?? undefined}
                                  onChange={(e) => updateNumericAxis(decl.key, 'min', e.target.value)}
                                  className="h-6 rounded border border-border bg-background px-1.5 font-mono text-[11px] text-foreground"
                                />
                              </label>
                              <label className="flex flex-col gap-0.5 text-[10px] text-muted-foreground">
                                Max
                                <input
                                  type="number"
                                  value={cfg.max}
                                  step={cfg.step}
                                  min={cfg.declaredMin ?? undefined}
                                  max={cfg.declaredMax ?? undefined}
                                  onChange={(e) => updateNumericAxis(decl.key, 'max', e.target.value)}
                                  className="h-6 rounded border border-border bg-background px-1.5 font-mono text-[11px] text-foreground"
                                />
                              </label>
                              <label className="flex flex-col gap-0.5 text-[10px] text-muted-foreground">
                                Step
                                <input
                                  type="number"
                                  value={cfg.step}
                                  min={cfg.integerOnly ? 1 : 0.0001}
                                  step={cfg.integerOnly ? 1 : 'any'}
                                  onChange={(e) => updateNumericAxis(decl.key, 'step', e.target.value)}
                                  className="h-6 rounded border border-border bg-background px-1.5 font-mono text-[11px] text-foreground"
                                />
                              </label>
                            </div>
                          )}

                          {checked && cfg.kind !== 'number' && (
                            <div className="flex flex-wrap gap-1 pl-5">
                              {cfg.allOptions.map((opt) => {
                                const active = cfg.values.some((v) => String(v) === String(opt))
                                return (
                                  <button
                                    key={String(opt)}
                                    type="button"
                                    onClick={() => toggleOptionValue(decl.key, opt)}
                                    className={cn(
                                      'rounded border px-2 py-0.5 font-mono text-[10px] transition-colors',
                                      active
                                        ? 'border-primary/60 bg-primary/15 text-foreground'
                                        : 'border-border text-muted-foreground hover:text-foreground'
                                    )}
                                  >
                                    {String(opt)}
                                  </button>
                                )
                              })}
                            </div>
                          )}
                        </div>
                      )
                    })}
                  </div>
                </div>
              ))}
            </div>
          )}
        </>
      )}

      {/* Action & Guardrail Footer */}
      <div className="flex flex-wrap items-center justify-between gap-2 border-t border-border pt-2">
        <div className="flex flex-wrap items-center gap-2.5 text-[11px]">
          <label className="flex cursor-pointer items-center gap-1.5 text-muted-foreground">
            <input
              type="checkbox"
              checked={collateAndSave}
              onChange={(e) => setCollateAndSave(e.target.checked)}
              className="h-3.5 w-3.5 accent-primary"
            />
            Collate & save
          </label>
          <label className="flex items-center gap-1 text-muted-foreground">
            <span>Batch</span>
            <select
              aria-label="Sweep batch limit"
              value={batchLimit}
              onChange={(e) => setBatchLimit(Number(e.target.value))}
              disabled={running}
              className="h-6 rounded border border-border bg-background px-1 font-mono text-[11px] text-foreground"
              title="Max combinations to run in one unattended sweep batch (checkpoints every 100 runs)"
            >
              {SWEEP_BATCH_OPTIONS.map((opt) => (
                <option key={opt} value={opt}>
                  {opt.toLocaleString()}
                </option>
              ))}
            </select>
          </label>
          {(() => {
            const hwCores = getHardwareConcurrency()
            const autoWorkers = defaultPoolConcurrency()
            const threadPresets = Array.from(
              new Set([1, 2, 4, 6, 8, hwCores].filter((n) => n >= 1 && n <= Math.max(8, hwCores)))
            ).sort((a, b) => a - b)
            return (
              <label className="flex items-center gap-1 text-muted-foreground">
                <span>Threads</span>
                <select
                  aria-label="Sweep worker threads"
                  value={concurrencyLimit}
                  onChange={(e) => setConcurrencyLimit(Number(e.target.value))}
                  disabled={running}
                  className="h-6 rounded border border-border bg-background px-1 font-mono text-[11px] text-foreground"
                  title={`Parallel Web Worker threads for sweeps (detected ${hwCores} CPU cores)`}
                >
                  <option value={0}>Auto ({autoWorkers})</option>
                  {threadPresets.map((n) => (
                    <option key={n} value={n}>
                      {n} {n === 1 ? 'worker' : 'workers'}
                    </option>
                  ))}
                </select>
              </label>
            )
          })()}
          {gridPreview.totalCount > batchLimit && (
            <>
              <label className="flex cursor-pointer items-center gap-1.5 text-amber-500">
                <input
                  type="checkbox"
                  checked={sampleIfExceeded}
                  onChange={(e) => setSampleIfExceeded(e.target.checked)}
                  className="h-3.5 w-3.5 accent-primary"
                />
                Cap exceeds {batchLimit.toLocaleString()} — sample {batchLimit.toLocaleString()} instead
              </label>
              {sampleIfExceeded && (
                <label
                  className="flex cursor-pointer items-center gap-1.5 text-muted-foreground"
                  title="Pick new untested combinations each batch instead of repeating the same fixed sample"
                >
                  <input
                    type="checkbox"
                    checked={sampleUnseen}
                    onChange={(e) => setSampleUnseen(e.target.checked)}
                    className="h-3.5 w-3.5 accent-primary"
                  />
                  Sample unseen combinations
                </label>
              )}
            </>
          )}
          {!inSidebar && gridPreview.totalCount <= batchLimit && (
            <span className="text-muted-foreground">
              Fetches bars once; auto-checkpoints large runs every 100 combinations.
            </span>
          )}
        </div>

        {running ? (
          <button
            type="button"
            onClick={stopSweep}
            className="inline-flex h-7 items-center gap-1.5 rounded border border-destructive/50 bg-destructive/10 px-3 text-xs font-medium text-destructive hover:bg-destructive/20"
          >
            <Square className="h-3 w-3" />
            Stop Sweep
          </button>
        ) : (
          <button
            type="button"
            onClick={() => void startSweep()}
            disabled={!canRun}
            className="inline-flex h-7 items-center gap-1.5 rounded bg-primary px-3 text-xs font-medium text-primary-foreground hover:bg-primary/90 disabled:opacity-50"
          >
            <Play className="h-3 w-3" />
            Run Sweep (
            {gridPreview.truncated && sampleIfExceeded && sampleUnseen && suite?.ok && collateAndSave
              ? `+${gridPreview.combinations.length}`
              : gridPreview.combinations.length}
            )
          </button>
        )}
      </div>
    </div>
  )

  return (
    <div
      className={cn(
        'flex h-full min-h-0 flex-col gap-2 pr-1',
        hasHeatmapResults ? 'overflow-y-auto lg:overflow-hidden' : 'overflow-y-auto'
      )}
    >
      {/* Parameter Checklist sits at top only before first sweep results exist */}
      {!hasHeatmapResults && renderParameterChecklist(false)}

      {running && progress && (() => {
        const elapsedSec = (Date.now() - sweepStartedAtRef.current) / 1000
        const etaSec =
          progress.completed >= 3 && progress.total > progress.completed && elapsedSec > 0
            ? (elapsedSec / progress.completed) * (progress.total - progress.completed)
            : null
        return (
          <div className="flex flex-col gap-1 rounded border border-border bg-muted/30 px-3 py-2 text-[11px]">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <span className="font-mono">{progress.currentLabel}</span>
              <span className="font-mono text-muted-foreground">
                {progress.completed} / {progress.total}
                {elapsedSec >= 1 ? ` · ${formatDurationCompact(elapsedSec)} elapsed` : ''}
                {etaSec !== null ? ` · ~${formatDurationCompact(etaSec)} left` : ''}
                {collateAndSave && progress.total >= 100 ? ' · auto-saving / 100' : ''}
              </span>
            </div>
            <div className="h-1.5 w-full overflow-hidden rounded-full bg-muted">
              <div
                className="h-full bg-primary transition-all"
                style={{
                  width: `${progress.total > 0 ? Math.min(100, (progress.completed / progress.total) * 100) : 0}%`,
                }}
              />
            </div>
          </div>
        )
      })()}

      {error && (
        <div className="rounded border border-destructive/40 bg-destructive/10 px-3 py-2 text-xs text-destructive">
          {error}
        </div>
      )}

      {/* Heatmap Matrix & 3D Views */}
      {suite?.ok && heatmap && (
        <div className="flex min-h-0 flex-1 flex-col gap-2 rounded border border-border bg-card/30 p-2.5">
          {/* View Mode + Axis + Collation Bar */}
          <div className="flex shrink-0 flex-wrap items-center gap-2 text-[11px]">
            <div className="inline-flex items-center gap-0.5 rounded border border-border bg-background p-0.5">
              <button
                type="button"
                onClick={() => setViewMode('2d')}
                className={cn(
                  'inline-flex h-6 items-center gap-1 rounded px-2 text-[11px]',
                  viewMode === '2d'
                    ? 'bg-accent font-medium text-foreground'
                    : 'text-muted-foreground hover:text-foreground'
                )}
              >
                <Grid3x3 className="h-3 w-3" />
                2D Table
              </button>
              <button
                type="button"
                disabled={suite.axes.length < 3}
                onClick={() => {
                  const nextYVal =
                    yKey ?? suite.axes.find((a) => a.key !== xKey)?.key ?? null
                  if (!yKey && nextYVal) setYKey(nextYVal)
                  if (!zKey && suite.axes.length >= 3) {
                    const candidate = suite.axes.find(
                      (a) => a.key !== xKey && a.key !== nextYVal
                    )
                    if (candidate) setZKey(candidate.key)
                  }
                  setViewMode('cube')
                }}
                title={
                  suite.axes.length < 3
                    ? 'Sweep at least 3 parameters for 3D Cube'
                    : 'Interactive 3-axis hollow 3D cube'
                }
                className={cn(
                  'inline-flex h-6 items-center gap-1 rounded px-2 text-[11px] disabled:opacity-40',
                  viewMode === 'cube'
                    ? 'bg-accent font-medium text-foreground'
                    : 'text-muted-foreground hover:text-foreground'
                )}
              >
                <Box className="h-3 w-3" />
                3D Cube
              </button>
              <button
                type="button"
                disabled={suite.axes.length < 2}
                onClick={() => {
                  if (!yKey) {
                    const candidate = suite.axes.find((a) => a.key !== xKey)
                    if (candidate) setYKey(candidate.key)
                  }
                  setViewMode('surface')
                }}
                title={suite.axes.length < 2 ? 'Sweep at least 2 parameters for 3D Surface' : '3D Metric Surface'}
                className={cn(
                  'inline-flex h-6 items-center gap-1 rounded px-2 text-[11px] disabled:opacity-40',
                  viewMode === 'surface'
                    ? 'bg-accent font-medium text-foreground'
                    : 'text-muted-foreground hover:text-foreground'
                )}
              >
                <Layers className="h-3 w-3" />
                3D Surface
              </button>
            </div>

            <label className="flex items-center gap-1">
              <span className="text-muted-foreground">Metric</span>
              <select
                aria-label="Heatmap metric"
                value={metric}
                onChange={(e) => setMetric(e.target.value as SweepMetric)}
                className="h-7 rounded border border-border bg-background px-1.5 text-[11px]"
              >
                {METRIC_OPTIONS.map((opt) => (
                  <option key={opt.id} value={opt.id}>
                    {opt.label}
                  </option>
                ))}
              </select>
            </label>

            {(() => {
              const updateBound = (
                axisKey: string,
                field: 'min' | 'max',
                raw: string
              ) => {
                const parsed = raw.trim() === '' ? null : Number(raw)
                if (parsed !== null && !Number.isFinite(parsed)) return
                setAxisBounds((prev) => ({
                  ...prev,
                  [axisKey]: { ...(prev[axisKey] ?? {}), [field]: parsed },
                }))
              }

              const renderAxisBounds = (axisKey: string | null, tag: string) => {
                if (!axisKey) return null
                const ax = suite.axes.find((a) => a.key === axisKey)
                if (!ax) return null
                const nums = ax.values.filter(
                  (v): v is number => typeof v === 'number' && Number.isFinite(v)
                )
                if (nums.length === 0) return null
                const dataMin = Math.min(...nums)
                const dataMax = Math.max(...nums)
                const cur = axisBounds[axisKey]
                const hasCustom =
                  (cur?.min !== undefined && cur.min !== null) ||
                  (cur?.max !== undefined && cur.max !== null)

                return (
                  <span className="inline-flex items-center gap-0.5">
                    <input
                      aria-label={`${tag} axis min`}
                      type="number"
                      step="any"
                      placeholder={String(dataMin)}
                      value={cur?.min ?? ''}
                      onChange={(e) => updateBound(axisKey, 'min', e.target.value)}
                      title={`${ax.label} min scale (data min: ${dataMin}; blank = auto)`}
                      className="h-7 w-14 rounded border border-border bg-background px-1 font-mono text-[10px] text-foreground placeholder:text-muted-foreground/60"
                    />
                    <span className="text-[10px] text-muted-foreground">–</span>
                    <input
                      aria-label={`${tag} axis max`}
                      type="number"
                      step="any"
                      placeholder={String(dataMax)}
                      value={cur?.max ?? ''}
                      onChange={(e) => updateBound(axisKey, 'max', e.target.value)}
                      title={`${ax.label} max scale (data max: ${dataMax}; blank = auto)`}
                      className="h-7 w-14 rounded border border-border bg-background px-1 font-mono text-[10px] text-foreground placeholder:text-muted-foreground/60"
                    />
                    {hasCustom && (
                      <button
                        type="button"
                        onClick={() =>
                          setAxisBounds((prev) => {
                            const next = { ...prev }
                            delete next[axisKey]
                            return next
                          })
                        }
                        title={`Reset ${ax.label} scale to full backtest range (${dataMin}–${dataMax})`}
                        className="h-7 rounded border border-border px-1 text-[10px] text-muted-foreground hover:bg-accent hover:text-foreground"
                      >
                        ×
                      </button>
                    )}
                  </span>
                )
              }

              return (
                <>
                  <div className="flex items-center gap-1">
                    <span className="text-muted-foreground">X</span>
                    <select
                      aria-label="Heatmap X axis"
                      value={xKey}
                      onChange={(e) => {
                        const next = e.target.value
                        setXKey(next)
                        if (yKey === next) setYKey(null)
                        if (zKey === next) setZKey(null)
                      }}
                      className="h-7 rounded border border-border bg-background px-1.5 text-[11px]"
                    >
                      {suite.axes.map((a) => (
                        <option key={a.key} value={a.key}>
                          {a.label}
                        </option>
                      ))}
                    </select>
                    {renderAxisBounds(xKey, 'X')}
                  </div>

                  <div className="flex items-center gap-1">
                    <span className="text-muted-foreground">Y</span>
                    <select
                      aria-label="Heatmap Y axis"
                      value={yKey ?? ''}
                      onChange={(e) => {
                        const next = e.target.value || null
                        setYKey(next)
                        if (next && zKey === next) setZKey(null)
                      }}
                      className="h-7 rounded border border-border bg-background px-1.5 text-[11px]"
                    >
                      <option value="">None (1D)</option>
                      {suite.axes
                        .filter((a) => a.key !== xKey)
                        .map((a) => (
                          <option key={a.key} value={a.key}>
                            {a.label}
                          </option>
                        ))}
                    </select>
                    {renderAxisBounds(yKey, 'Y')}
                  </div>

                  {viewMode === 'cube' && suite.axes.length >= 3 && (
                    <div className="flex items-center gap-1">
                      <span className="text-muted-foreground">Z</span>
                      <select
                        aria-label="Heatmap Z axis"
                        value={zKey ?? ''}
                        onChange={(e) => setZKey(e.target.value || null)}
                        className="h-7 rounded border border-border bg-background px-1.5 text-[11px]"
                      >
                        {suite.axes
                          .filter((a) => a.key !== xKey && a.key !== yKey)
                          .map((a) => (
                            <option key={a.key} value={a.key}>
                              {a.label}
                            </option>
                          ))}
                      </select>
                      {renderAxisBounds(zKey, 'Z')}
                    </div>
                  )}
                </>
              )
            })()}

            {yKey && (
              <button
                type="button"
                onClick={() => {
                  const prevX = xKey
                  setXKey(yKey)
                  setYKey(prevX)
                }}
                className="inline-flex h-7 items-center gap-1 rounded border border-border px-2 text-[11px] text-muted-foreground hover:bg-accent hover:text-foreground"
                title="Swap X and Y axes"
              >
                <ArrowLeftRight className="h-3 w-3" />
                Swap
              </button>
            )}

            <button
              type="button"
              aria-label="Toggle backtests side panel"
              aria-expanded={showRunsTable}
              onClick={() => setShowRunsTable((v) => !v)}
              className={cn(
                'inline-flex h-7 items-center gap-1 rounded border px-2 text-[11px] transition-colors',
                showRunsTable
                  ? 'border-primary/50 bg-accent font-medium text-foreground'
                  : 'border-border text-muted-foreground hover:bg-accent hover:text-foreground'
              )}
              title={
                showRunsTable
                  ? 'Collapse specific backtests table'
                  : 'Expand specific backtests & money used table'
              }
            >
              {showRunsTable ? (
                <PanelRightClose className="h-3.5 w-3.5" />
              ) : (
                <PanelRightOpen className="h-3.5 w-3.5" />
              )}
              Backtests ({sortedTableRuns.length})
            </button>

            {suite.contextKey && (
              <div className="ml-auto flex flex-wrap items-center gap-1.5 text-[10px] text-muted-foreground">
                <span className="rounded border border-border bg-background px-1.5 py-0.5 font-mono">
                  {suite.runs.length.toLocaleString()}
                  {suite.totalGridCount && suite.totalGridCount >= suite.runs.length
                    ? ` / ${suite.totalGridCount.toLocaleString()} explored`
                    : ' collated'}
                  {suite.newRunCount !== undefined
                    ? ` (+${suite.newRunCount} new${suite.cachedCount ? `, ${suite.cachedCount} cached` : ''})`
                    : suite.cachedCount
                      ? ` (${suite.cachedCount} cached)`
                      : ''}
                </span>
                {suite.exhaustedUnseen && (
                  <span className="rounded border border-emerald-500/40 bg-emerald-500/10 px-1.5 py-0.5 font-medium text-emerald-500">
                    All combinations explored
                  </span>
                )}
                <button
                  type="button"
                  onClick={() => {
                    if (!suite.contextKey) return
                    void stressArchiveApi.clearCollatedContext(suite.contextKey).then(() => {
                      setSuite((cur) =>
                        cur ? { ...cur, cachedCount: 0, exhaustedUnseen: false } : cur
                      )
                    })
                  }}
                  className="inline-flex h-6 items-center gap-1 rounded border border-border px-1.5 hover:border-destructive/50 hover:text-destructive"
                  title="Clear collated cache for this strategy + symbol"
                >
                  <Trash2 className="h-3 w-3" />
                  Clear Cache
                </button>
              </div>
            )}
          </div>

          {(() => {
            const is3DView =
              (viewMode === 'cube' && Boolean(cubeModel)) ||
              (viewMode === 'surface' && Boolean(surfaceModel))

            const renderSliceControls = (vertical: boolean) => {
              if (extraAxes.length === 0) return null
              return (
                <div
                  className={cn(
                    'rounded border border-border/70 bg-background/50 px-2.5 py-2 text-[11px]',
                    vertical ? 'flex flex-col gap-2' : 'flex flex-wrap items-center gap-3 py-1.5'
                  )}
                >
                  <span className="text-[10px] font-medium uppercase tracking-wide text-muted-foreground">
                    Slice Controls
                  </span>
                  {extraAxes.map((extra) => {
                    const curVal = activePinned[extra.key] ?? extra.values[0]
                    const isAll = curVal === ALL_SLICE_VALUE
                    const curIdx = isAll
                      ? 0
                      : Math.max(
                          0,
                          extra.values.findIndex((v) => String(v) === String(curVal))
                        )
                    return (
                      <div
                        key={extra.key}
                        className={cn(
                          vertical ? 'flex flex-col gap-1' : 'flex items-center gap-2'
                        )}
                      >
                        <div className="flex items-center justify-between gap-2">
                          <span className="text-muted-foreground">{extra.label}</span>
                          <div className="flex items-center gap-1.5">
                            {extra.values.length > 1 && (
                              <button
                                type="button"
                                onClick={() =>
                                  setPinnedSlices((prev) => ({
                                    ...prev,
                                    [extra.key]: isAll ? extra.values[0] : ALL_SLICE_VALUE,
                                  }))
                                }
                                className={cn(
                                  'rounded border px-1 py-0 text-[9px] font-medium transition-colors',
                                  isAll
                                    ? 'border-primary/60 bg-primary/15 text-foreground'
                                    : 'border-border text-muted-foreground hover:text-foreground'
                                )}
                                title={
                                  isAll
                                    ? 'Showing all values — click or drag slider to pin one'
                                    : 'Include all values in this slice'
                                }
                              >
                                All
                              </button>
                            )}
                            <span className="min-w-[2.2rem] text-right font-mono font-semibold">
                              {isAll ? `All (${extra.values.length})` : String(curVal ?? '-')}
                            </span>
                          </div>
                        </div>
                        {extra.values.length > 1 && (
                          <input
                            aria-label={`${extra.label} slice`}
                            type="range"
                            min={0}
                            max={extra.values.length - 1}
                            step={1}
                            value={curIdx}
                            onChange={(e) => {
                              const nextVal = extra.values[Number(e.target.value)]
                              if (nextVal !== undefined) {
                                setPinnedSlices((prev) => ({ ...prev, [extra.key]: nextVal }))
                              }
                            }}
                            className={cn(
                              'h-1.5 accent-primary',
                              vertical ? 'w-full' : 'w-24',
                              isAll && 'opacity-60'
                            )}
                          />
                        )}
                      </div>
                    )
                  })}
                </div>
              )
            }

            const renderFilterControls = (vertical: boolean) => {
              if (!filteredSlice) return null
              return (
                <div
                  className={cn(
                    'rounded border border-border/70 bg-background/50 px-2.5 py-2 text-[11px]',
                    vertical
                      ? 'flex flex-col gap-2.5'
                      : 'flex flex-wrap items-center gap-x-4 gap-y-1.5 py-1.5'
                  )}
                >
                  {vertical && (
                    <div className="flex items-center justify-between border-b border-border/60 pb-1.5">
                      <span className="text-[10px] font-medium uppercase tracking-wide text-muted-foreground">
                        Filters & Cube
                      </span>
                      <span className="font-mono text-[10px] text-muted-foreground">
                        Showing{' '}
                        {viewMode === 'cube' && cubeModel
                          ? cubeModel.x.length
                          : filteredSlice.filteredRuns.length}{' '}
                        / {filteredSlice.totalInSlice}
                      </span>
                    </div>
                  )}

                  <label
                    className={cn(vertical ? 'flex flex-col gap-1' : 'flex items-center gap-1.5')}
                  >
                    <span className="flex items-center justify-between gap-2">
                      <span className="text-muted-foreground">Top %</span>
                      <span className="font-mono text-[10px]">{filterState.keepPercent}%</span>
                    </span>
                    <input
                      aria-label="Keep top percent"
                      type="range"
                      min={10}
                      max={100}
                      step={5}
                      value={filterState.keepPercent}
                      onChange={(e) =>
                        setFilterState((f) => ({ ...f, keepPercent: Number(e.target.value) }))
                      }
                      className={cn('h-1.5 accent-primary', vertical ? 'w-full' : 'w-20')}
                    />
                  </label>

                  <label
                    className={cn(vertical ? 'flex flex-col gap-1' : 'flex items-center gap-1.5')}
                  >
                    <span className="flex items-center justify-between gap-2">
                      <span className="text-muted-foreground">Min Trades</span>
                      <span className="font-mono text-[10px]">{filterState.minTrades}</span>
                    </span>
                    <input
                      aria-label="Minimum trades filter"
                      type="range"
                      min={0}
                      max={Math.max(1, filteredSlice.maxTradesObserved)}
                      step={1}
                      value={Math.min(
                        filterState.minTrades,
                        Math.max(1, filteredSlice.maxTradesObserved)
                      )}
                      onChange={(e) =>
                        setFilterState((f) => ({ ...f, minTrades: Number(e.target.value) }))
                      }
                      className={cn('h-1.5 accent-primary', vertical ? 'w-full' : 'w-20')}
                    />
                  </label>

                  <label
                    className={cn(vertical ? 'flex flex-col gap-1' : 'flex items-center gap-1.5')}
                  >
                    <span className="flex items-center justify-between gap-2">
                      <span className="text-muted-foreground">Max DD</span>
                      <span className="font-mono text-[10px]">
                        {filterState.maxDrawdownCap === null
                          ? 'Any'
                          : moneyText(filterState.maxDrawdownCap, currency)}
                      </span>
                    </span>
                    <input
                      aria-label="Max drawdown cap"
                      type="range"
                      min={0}
                      max={Math.max(100, Math.ceil(filteredSlice.maxDrawdownObserved))}
                      step={Math.max(1, Math.round(filteredSlice.maxDrawdownObserved / 25) || 10)}
                      value={
                        filterState.maxDrawdownCap ??
                        Math.max(100, Math.ceil(filteredSlice.maxDrawdownObserved))
                      }
                      onChange={(e) => {
                        const maxVal = Math.max(100, Math.ceil(filteredSlice.maxDrawdownObserved))
                        const val = Number(e.target.value)
                        setFilterState((f) => ({
                          ...f,
                          maxDrawdownCap: val >= maxVal ? null : val,
                        }))
                      }}
                      className={cn('h-1.5 accent-primary', vertical ? 'w-full' : 'w-20')}
                    />
                  </label>

                  {viewMode === 'cube' && (
                    <>
                      <label
                        className={cn(
                          vertical ? 'flex flex-col gap-1' : 'flex items-center gap-1.5'
                        )}
                      >
                        <span className="flex items-center justify-between gap-2">
                          <span className="text-muted-foreground">Opacity</span>
                          <span className="font-mono text-[10px]">
                            {filterState.opacity.toFixed(2)}
                          </span>
                        </span>
                        <input
                          aria-label="3D point opacity"
                          type="range"
                          min={0.2}
                          max={1}
                          step={0.05}
                          value={filterState.opacity}
                          onChange={(e) =>
                            setFilterState((f) => ({ ...f, opacity: Number(e.target.value) }))
                          }
                          className={cn('h-1.5 accent-primary', vertical ? 'w-full' : 'w-16')}
                        />
                      </label>

                      <label
                        className={cn(
                          vertical ? 'flex flex-col gap-1' : 'flex items-center gap-1.5'
                        )}
                      >
                        <span className="flex items-center justify-between gap-2">
                          <span className="text-muted-foreground">Size</span>
                          <span className="font-mono text-[10px]">{filterState.pointSize}</span>
                        </span>
                        <input
                          aria-label="3D point size"
                          type="range"
                          min={3}
                          max={14}
                          step={1}
                          value={filterState.pointSize}
                          onChange={(e) =>
                            setFilterState((f) => ({ ...f, pointSize: Number(e.target.value) }))
                          }
                          className={cn('h-1.5 accent-primary', vertical ? 'w-full' : 'w-14')}
                        />
                      </label>
                    </>
                  )}

                  <div className={cn('flex items-center gap-3', vertical && 'pt-0.5')}>
                    {viewMode === 'cube' && (
                      <label className="flex cursor-pointer items-center gap-1">
                        <input
                          type="checkbox"
                          checked={filterState.hollowMiddle}
                          onChange={(e) =>
                            setFilterState((f) => ({ ...f, hollowMiddle: e.target.checked }))
                          }
                          className="h-3 w-3 accent-primary"
                        />
                        Hollow Mid
                      </label>
                    )}

                    <label className="flex cursor-pointer items-center gap-1">
                      <input
                        type="checkbox"
                        checked={filterState.profitableOnly}
                        onChange={(e) =>
                          setFilterState((f) => ({ ...f, profitableOnly: e.target.checked }))
                        }
                        className="h-3 w-3 accent-primary"
                      />
                      Profitable Only
                    </label>
                  </div>

                  {!vertical && (
                    <span className="ml-auto font-mono text-[10px] text-muted-foreground">
                      Showing {filteredSlice.filteredRuns.length} / {filteredSlice.totalInSlice}
                    </span>
                  )}
                </div>
              )
            }

            const mainVisual = is3DView ? (
              <div className="relative flex min-h-[560px] min-w-0 flex-1 flex-col">
                <Suspense
                  fallback={
                    <div className="flex min-h-[560px] flex-1 items-center justify-center rounded border border-border bg-background/40 text-xs text-muted-foreground">
                      Loading 3D renderer...
                    </div>
                  }
                >
                  <BacktestSweep3D
                    mode={viewMode === 'cube' && cubeModel ? 'cube' : 'surface'}
                    metric={metric}
                    metricLabel={METRIC_OPTIONS.find((m) => m.id === metric)?.label ?? metric}
                    cube={cubeModel}
                    surface={surfaceModel}
                    pointOpacity={filterState.opacity}
                    height="100%"
                    initialCamera={camera3DRef.current}
                    onCameraChange={(cam) => {
                      camera3DRef.current = cam
                    }}
                    onSelectRun={(runId) => {
                      const found = suite.runs.find((r) => r.id === runId)
                      if (found) {
                        setInspectedRun(found)
                        setShowRunsTable(true)
                      }
                    }}
                  />
                </Suspense>
                {viewMode === 'cube' && cubeModel && cubeModel.x.length === 0 && (
                  <div className="pointer-events-none absolute inset-0 flex items-center justify-center p-4">
                    <div className="pointer-events-auto flex flex-col items-center gap-2 rounded border border-border bg-background/90 px-4 py-3 text-center text-xs shadow-sm backdrop-blur">
                      <span className="text-muted-foreground">
                        No points match the current Slice Controls / Filters for these 3 axes.
                      </span>
                      <button
                        type="button"
                        onClick={() => {
                          const nextSlices: Record<string, InputValue> = {}
                          for (const ax of extraAxes) {
                            if (ax.values.length > 1) nextSlices[ax.key] = ALL_SLICE_VALUE
                            else if (ax.values.length === 1) nextSlices[ax.key] = ax.values[0]
                          }
                          setPinnedSlices(nextSlices)
                          setAxisBounds({})
                          setFilterState((f) => ({
                            ...f,
                            profitableOnly: false,
                            keepPercent: 100,
                            hollowMiddle: false,
                            minTrades: 0,
                            maxDrawdownCap: null,
                          }))
                        }}
                        className="h-7 rounded bg-primary px-3 text-[11px] font-medium text-primary-foreground hover:bg-primary/90"
                      >
                        Show All Slices & Reset Filters
                      </button>
                    </div>
                  </div>
                )}
              </div>
            ) : (
              <div className="min-h-0 flex-1 overflow-auto rounded border border-border">
                <table aria-label="2D parameter heatmap" className="w-full border-collapse text-[11px]">
                  <thead>
                    <tr className="bg-muted/50 text-[10px] text-muted-foreground">
                      <th className="border-b border-r border-border px-2 py-1.5 text-left font-normal">
                        {yKey
                          ? `${suite.axes.find((a) => a.key === yKey)?.label ?? yKey} \\ ${suite.axes.find((a) => a.key === xKey)?.label ?? xKey}`
                          : suite.axes.find((a) => a.key === xKey)?.label ?? xKey}
                      </th>
                      {heatmap.xValues.map((xv) => (
                        <th
                          key={String(xv)}
                          className="border-b border-border px-2 py-1.5 text-center font-mono font-medium"
                        >
                          {String(xv)}
                        </th>
                      ))}
                    </tr>
                  </thead>
                  <tbody className="font-mono tabular-nums">
                    {heatmap.rows.map((row, rIdx) => {
                      const yVal = heatmap.yValues[rIdx]
                      return (
                        <tr key={yVal === null ? 'single' : String(yVal)}>
                          <td className="border-r border-t border-border bg-muted/30 px-1.5 py-1 text-left font-medium text-muted-foreground">
                            {yVal === null ? 'Value' : String(yVal)}
                          </td>
                          {row.map((cell) => {
                            const isBestPlateau = heatmap.bestPlateauCellKey === cell.key
                            const isBestSingle = heatmap.bestCellKey === cell.key
                            const isSelected = inspectedRun && cell.run?.id === inspectedRun.id
                            return (
                              <td
                                key={cell.key}
                                onClick={() => cell.run && setInspectedRun(cell.run)}
                                style={{
                                  backgroundColor: cellBackground(
                                    cell.metricValue,
                                    heatmap.minMetric,
                                    heatmap.maxMetric,
                                    metric
                                  ),
                                }}
                                className={cn(
                                  'cursor-pointer border border-border/60 px-1.5 py-1 text-center transition-all hover:brightness-110',
                                  isBestPlateau && 'ring-2 ring-inset ring-sky-400',
                                  !isBestPlateau && isBestSingle && 'ring-2 ring-inset ring-amber-400',
                                  isSelected && 'outline-2 outline-foreground'
                                )}
                                title={
                                  cell.run?.ok
                                    ? `Trades: ${cell.run.tradeCount} · Neighbor Avg: ${formatMetric(cell.neighborAvg, metric, currency)}`
                                    : cell.run?.error || 'Not tested'
                                }
                              >
                                {formatMetric(cell.metricValue, metric, currency)}
                              </td>
                            )
                          })}
                        </tr>
                      )
                    })}
                  </tbody>
                </table>
              </div>
            )

            return (
              <div
                className={cn(
                  'grid min-h-0 flex-1 grid-cols-1 gap-2.5 lg:items-stretch',
                  showRunsTable
                    ? 'lg:grid-cols-[288px_minmax(0,1fr)] xl:grid-cols-[288px_minmax(0,1fr)_370px]'
                    : 'lg:grid-cols-[296px_minmax(0,1fr)]'
                )}
              >
                {/* Left column: Slice Controls, Filters, and EMA/Trade Parameters */}
                <div className="flex min-h-0 flex-col gap-2 lg:h-full lg:overflow-y-auto lg:pr-0.5">
                  {renderSliceControls(true)}
                  {renderFilterControls(true)}
                  {renderParameterChecklist(true)}
                </div>

                {/* Main center/right canvas: 3D Cube, 3D Surface, or 2D Table */}
                <div className="flex min-h-0 min-w-0 flex-col gap-2 lg:h-full">{mainVisual}</div>

                {/* Far-right collapsible Backtests table (completely collapses to 0 width when hidden) */}
                {showRunsTable && (
                  <aside
                    aria-label="Specific backtests table"
                    className="flex min-h-0 max-h-[680px] flex-col rounded border border-border bg-background/60 lg:col-span-2 lg:h-full lg:max-h-none xl:col-span-1"
                  >
                    <div className="flex items-center justify-between gap-2 border-b border-border bg-muted/40 px-2.5 py-1.5">
                      <div className="flex items-center gap-1.5 text-[11px] font-medium">
                        <span>Backtests</span>
                        <span className="rounded bg-muted px-1.5 py-0.5 font-mono text-[10px] text-muted-foreground">
                          {sortedTableRuns.length}
                        </span>
                      </div>
                      <button
                        type="button"
                        aria-label="Collapse backtests side panel"
                        onClick={() => setShowRunsTable(false)}
                        className="inline-flex h-6 items-center gap-1 rounded border border-border px-1.5 text-[10px] text-muted-foreground hover:bg-accent hover:text-foreground"
                        title="Collapse side panel"
                      >
                        <PanelRightClose className="h-3 w-3" />
                        Hide
                      </button>
                    </div>

                    {inspectedRun && (
                      <div className="border-b border-border bg-accent/30 px-2.5 py-1.5 text-[10px]">
                        <div className="flex items-center justify-between gap-2">
                          <div
                            className="min-w-0 truncate font-mono font-semibold text-foreground"
                            title={Object.entries(inspectedRun.values)
                              .map(([k, v]) => `${k}=${String(v)}`)
                              .join(' · ')}
                          >
                            Selected:{' '}
                            {Object.entries(inspectedRun.values)
                              .map(([k, v]) => `${k}=${String(v)}`)
                              .join(' · ')}
                          </div>
                          {(onApplyInputs || (file && target)) && (
                            <button
                              type="button"
                              onClick={() => applyPatch(inspectedRun, true, true)}
                              className="shrink-0 rounded bg-primary px-2 py-0.5 text-[10px] font-medium text-primary-foreground hover:bg-primary/90"
                              title="Apply these parameters and open this backtest on the trading chart"
                            >
                              Open on Chart ↗
                            </button>
                          )}
                        </div>
                        <div className="mt-0.5 flex flex-wrap gap-x-2.5 gap-y-0.5 font-mono text-muted-foreground">
                          <span>Trades: {inspectedRun.tradeCount}</span>
                          {inspectedRun.totalLotsTraded != null && (
                            <span>
                              Lots:{' '}
                              {Number.isInteger(inspectedRun.totalLotsTraded)
                                ? inspectedRun.totalLotsTraded
                                : inspectedRun.totalLotsTraded.toFixed(1)}
                            </span>
                          )}
                          <span>Net: {signedMoney(inspectedRun.netProfit, currency)}</span>
                          <span>DD: {moneyText(inspectedRun.maxDrawdown, currency)}</span>
                        </div>
                      </div>
                    )}

                    {sortedTableRuns.length === 0 ? (
                      <div className="px-3 py-6 text-center text-[11px] text-muted-foreground">
                        No backtests match the current slice and filter sliders.
                      </div>
                    ) : (
                      <div className="min-h-0 flex-1 overflow-auto">
                        <table
                          aria-label="Specific backtests performance table"
                          className="w-full border-collapse text-[10px]"
                        >
                          <thead className="sticky top-0 z-10 bg-muted/85 text-muted-foreground backdrop-blur-xs">
                            <tr>
                              {(
                                [
                                  { key: 'totalLotsTraded', label: 'Lots', defaultDir: 'desc' },
                                  { key: 'tradeCount', label: 'Trades', defaultDir: 'desc' },
                                  { key: 'netProfit', label: 'Net P&L', defaultDir: 'desc' },
                                  { key: 'maxDrawdown', label: 'Max DD', defaultDir: 'asc' },
                                  { key: 'winRatePct', label: 'Win %', defaultDir: 'desc' },
                                  { key: 'profitFactor', label: 'PF', defaultDir: 'desc' },
                                  { key: 'avgWin', label: 'Avg Win', defaultDir: 'desc' },
                                  { key: 'avgLoss', label: 'Avg Loss', defaultDir: 'desc' },
                                  { key: 'returnToDrawdown', label: 'R/DD', defaultDir: 'desc' },
                                ] as const
                              ).map((col) => (
                                <th
                                  key={col.key}
                                  onClick={() => {
                                    if (runsSortKey === col.key) {
                                      setRunsSortDir((d) => (d === 'asc' ? 'desc' : 'asc'))
                                    } else {
                                      setRunsSortKey(col.key)
                                      setRunsSortDir(col.defaultDir)
                                    }
                                  }}
                                  className="cursor-pointer whitespace-nowrap border-b border-border px-1.5 py-1.5 text-right font-medium hover:text-foreground"
                                >
                                  {col.label}
                                  {runsSortKey === col.key
                                    ? runsSortDir === 'asc'
                                      ? ' ↑'
                                      : ' ↓'
                                    : ''}
                                </th>
                              ))}
                              {(onApplyInputs || (file && target)) && (
                                <th className="whitespace-nowrap border-b border-border px-1.5 py-1.5 text-right font-medium">
                                  Chart
                                </th>
                              )}
                            </tr>
                          </thead>
                          <tbody ref={runsTableBodyRef} className="font-mono tabular-nums">
                            {(() => {
                              const topSlice = sortedTableRuns.slice(0, 250)
                              const displayRuns =
                                inspectedRun && !topSlice.some((r) => r.id === inspectedRun.id)
                                  ? [inspectedRun, ...topSlice.slice(0, 249)]
                                  : topSlice
                              return displayRuns.map((run) => {
                                const isSelected = inspectedRun?.id === run.id
                                const paramSummary = Object.entries(run.values)
                                  .map(([k, v]) => `${k}=${String(v)}`)
                                  .join(' · ')
                                return (
                                  <tr
                                    key={run.id}
                                    data-run-id={run.id}
                                    onClick={() => setInspectedRun(run)}
                                    onDoubleClick={() => applyPatch(run, true, true)}
                                    className={cn(
                                      'cursor-pointer border-t border-border/60 transition-colors hover:bg-accent/50',
                                      isSelected && 'bg-primary/15 ring-1 ring-inset ring-primary/50'
                                    )}
                                    title={`${paramSummary} (double-click to open on chart)`}
                                  >
                                    <td className="whitespace-nowrap px-1.5 py-1 text-right">
                                      {run.totalLotsTraded !== undefined &&
                                      run.totalLotsTraded !== null
                                        ? Number.isInteger(run.totalLotsTraded)
                                          ? run.totalLotsTraded.toLocaleString()
                                          : run.totalLotsTraded.toFixed(1)
                                        : '-'}
                                    </td>
                                    <td className="whitespace-nowrap px-1.5 py-1 text-right">
                                      {run.tradeCount}
                                    </td>
                                    <td
                                      className={cn(
                                        'whitespace-nowrap px-1.5 py-1 text-right',
                                        run.netProfit >= 0 ? 'text-emerald-500' : 'text-destructive'
                                      )}
                                    >
                                      {signedMoney(run.netProfit, currency)}
                                    </td>
                                    <td className="whitespace-nowrap px-1.5 py-1 text-right text-muted-foreground">
                                      {moneyText(run.maxDrawdown, currency)}
                                    </td>
                                    <td className="whitespace-nowrap px-1.5 py-1 text-right">
                                      {run.winRatePct !== null
                                        ? `${run.winRatePct.toFixed(1)}%`
                                        : '-'}
                                    </td>
                                    <td className="whitespace-nowrap px-1.5 py-1 text-right">
                                      {run.profitFactor !== null
                                        ? run.profitFactor.toFixed(2)
                                        : '-'}
                                    </td>
                                    <td className="whitespace-nowrap px-1.5 py-1 text-right text-emerald-500">
                                      {run.avgWin !== undefined && run.avgWin !== null
                                        ? signedMoney(run.avgWin, currency)
                                        : '-'}
                                    </td>
                                    <td className="whitespace-nowrap px-1.5 py-1 text-right text-destructive">
                                      {run.avgLoss !== undefined && run.avgLoss !== null
                                        ? signedMoney(run.avgLoss, currency)
                                        : '-'}
                                    </td>
                                    <td className="whitespace-nowrap px-1.5 py-1 text-right text-muted-foreground">
                                      {run.returnToDrawdown !== null
                                        ? run.returnToDrawdown.toFixed(2)
                                        : '-'}
                                    </td>
                                    {(onApplyInputs || (file && target)) && (
                                      <td className="whitespace-nowrap px-1.5 py-1 text-right">
                                        <button
                                          type="button"
                                          aria-label={`Open backtest ${run.id} on chart`}
                                          onClick={(e) => {
                                            e.stopPropagation()
                                            applyPatch(run, true, true)
                                          }}
                                          className="rounded border border-border px-1.5 py-0.5 text-[9px] text-muted-foreground hover:border-primary/50 hover:bg-primary/15 hover:text-foreground"
                                          title="Open this backtest on the trading chart"
                                        >
                                          Chart ↗
                                        </button>
                                      </td>
                                    )}
                                  </tr>
                                )
                              })
                            })()}
                          </tbody>
                        </table>
                        {sortedTableRuns.length > 250 && (
                          <div className="border-t border-border bg-muted/30 px-2 py-1 text-center text-[10px] text-muted-foreground">
                            Showing top 250 of {sortedTableRuns.length.toLocaleString()} matching
                            backtests
                          </div>
                        )}
                      </div>
                    )}
                  </aside>
                )}
              </div>
            )
          })()}

          {/* Selected Cell Inspector */}
          {inspectedRun && (
            <div className="flex flex-wrap items-center justify-between gap-3 rounded border border-border bg-background/70 px-3 py-2 text-[11px]">
              <div className="flex flex-col gap-0.5">
                <div className="flex flex-wrap items-center gap-1.5 font-mono font-semibold">
                  <Sparkles className="h-3.5 w-3.5 text-sky-400" />
                  {Object.entries(inspectedRun.values)
                    .map(([k, v]) => `${k}=${String(v)}`)
                    .join(' · ')}
                </div>
                <div className="flex flex-wrap gap-3 font-mono text-[10px] text-muted-foreground">
                  <span>Net: {signedMoney(inspectedRun.netProfit, currency)}</span>
                  <span>Trades: {inspectedRun.tradeCount}</span>
                  <span>
                    PF:{' '}
                    {inspectedRun.profitFactor !== null
                      ? inspectedRun.profitFactor.toFixed(2)
                      : '-'}
                  </span>
                  <span>
                    Win:{' '}
                    {inspectedRun.winRatePct !== null
                      ? `${inspectedRun.winRatePct.toFixed(1)}%`
                      : '-'}
                  </span>
                  <span>Max DD: {moneyText(inspectedRun.maxDrawdown, currency)}</span>
                  {inspectedRun.maxCapitalUsed !== undefined &&
                    inspectedRun.maxCapitalUsed !== null && (
                      <span>Money Used: {moneyText(inspectedRun.maxCapitalUsed, currency)}</span>
                    )}
                </div>
              </div>

              {(onApplyInputs || (file && target)) && (
                <div className="flex items-center gap-2">
                  {onApplyInputs && (
                    <button
                      type="button"
                      onClick={() => applyPatch(inspectedRun, false)}
                      className="h-7 rounded border border-border px-2.5 text-xs font-medium hover:bg-accent"
                    >
                      Apply Parameters
                    </button>
                  )}
                  <button
                    type="button"
                    onClick={() => applyPatch(inspectedRun, true, true)}
                    className="h-7 rounded bg-primary px-2.5 text-xs font-medium text-primary-foreground hover:bg-primary/90"
                  >
                    Open on Chart ↗
                  </button>
                </div>
              )}
            </div>
          )}
        </div>
      )}
    </div>
  )
}
