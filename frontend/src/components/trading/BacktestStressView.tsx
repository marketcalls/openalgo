/**
 * Stress Testing & Parameter Sweep Workbench.
 *
 * Shared across the popped-out Backtest Workspace and standalone `/stress-test` page.
 * Renders a compact target selector bar (Strategy Script, Searchable Security/Exchange,
 * Timeframe, Date Range) that feeds both sub-modes:
 * - Robustness & Monte Carlo (instant trade permutation + worker friction/regime/jitter)
 * - Parameter Sweep & Heatmap (multi-parameter checklist + 2D plateau heatmap)
 */

import {
  Activity,
  AlertTriangle,
  Archive,
  Braces,
  CheckCircle2,
  ChevronDown,
  Grid3x3,
  Play,
  RefreshCw,
  ShieldAlert,
  ShieldCheck,
  Square,
} from 'lucide-react'
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import type { ArchivedBacktestDetail } from '@/api/backtestArchive'
import { type ArchivedStressDetail, stressArchiveApi } from '@/api/stressArchive'
import { apiClient } from '@/api/client'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogTitle,
} from '@/components/ui/dialog'
import {
  type InputDeclaration,
  inputsOf,
  loadRememberInputs,
  loadSavedInputsFor,
  saveInputsFor,
  settingsFromForm,
} from '@/lib/trading/backtestInputs'
import { moneyText, signedMoney } from '@/lib/trading/backtestFormat'
import type { BacktestOutcome } from '@/lib/trading/backtestRun'
import {
  analyzeTradeRobustness,
  readProgramCosts,
  type RobustnessCheck,
  runStressSuite,
  type ScenarioCategory,
  type StressScenarioResult,
  type StressSuiteProgress,
  type StressSuiteResult,
} from '@/lib/trading/backtestStress'
import {
  compileSource,
  kindOf,
  listScripts,
  readScript,
  type StoredScript,
} from '@/lib/trading/openscriptFiles'
import type {
  SweepRunResult,
  SweepSavedSettings,
  SweepSuiteResult,
} from '@/lib/trading/backtestSweep'
import { computeSweepContextKey, extractProgramSourceHash } from '@/lib/trading/backtestSweep'
import { cn } from '@/lib/utils'
import { BacktestStressArchiveList } from './BacktestStressArchiveList'
import { BacktestSweepView } from './BacktestSweepView'
import { StrategyInputs } from './StrategyInputs'

export interface StressTarget {
  symbol: string
  exchange: string
  interval: string
}

interface SecurityMatch {
  symbol: string
  exchange: string
  name?: string
  inHistorify?: boolean
}

export interface StressApplyContext {
  file: string
  target: StressTarget | null
  from: string
  to: string
  edited: Record<string, string>
}

interface Props {
  file: string
  target: StressTarget | null
  from: string
  to: string
  apiKey: string
  declarations: readonly InputDeclaration[]
  edited: Readonly<Record<string, string>>
  inputs: Record<string, unknown>
  capital: number
  outcome: BacktestOutcome | null
  runningBacktest: boolean
  /** Optional archived backtest run loaded from Backtest Archive. */
  seededRun?: ArchivedBacktestDetail | null
  /** Optional archived stress/sweep run loaded via /stress-test?stressRunId=... */
  seededStressRun?: ArchivedStressDetail | null
  onApplyInputs?: (
    patch: Record<string, string>,
    runNow?: boolean,
    openChart?: boolean,
    context?: StressApplyContext
  ) => void
  onTitleContextChange?: (label: string) => void
  onOpenScriptSource?: (file: string, target?: StressTarget | null) => void
}

const EXCHANGES = ['NSE', 'NFO', 'BSE', 'BFO', 'MCX', 'CDS', 'NSE_INDEX', 'BSE_INDEX'] as const
const INTERVALS = ['1s', '2s', '3s', '5s', '10s', '15s', '30s', '1m', '3m', '5m', '15m', '30m', '1h', 'D'] as const

const ROBUSTNESS_STORAGE_KEY = 'openalgo:stress-robustness:settings:v1'

interface RobustnessSavedSettings {
  iterations?: number
  includeFriction?: boolean
  includeRegimeSplit?: boolean
  includeTickJitter?: boolean
  autoSaveStress?: boolean
}

function readRobustnessSettings(): RobustnessSavedSettings {
  try {
    if (typeof window === 'undefined' || !window.localStorage) return {}
    const raw = window.localStorage.getItem(ROBUSTNESS_STORAGE_KEY)
    if (!raw) return {}
    const parsed = JSON.parse(raw)
    return parsed && typeof parsed === 'object' ? (parsed as RobustnessSavedSettings) : {}
  } catch {
    return {}
  }
}

function writeRobustnessSettings(settings: RobustnessSavedSettings) {
  try {
    if (typeof window === 'undefined' || !window.localStorage) return
    window.localStorage.setItem(ROBUSTNESS_STORAGE_KEY, JSON.stringify(settings))
  } catch {
    // ignore storage errors
  }
}

const CATEGORY_LABELS: Record<ScenarioCategory, string> = {
  baseline: 'Baseline',
  friction: 'Friction',
  regime: 'Regime',
  noise: 'Tick Noise',
}

function StatusIcon({ status }: { status: RobustnessCheck['status'] }) {
  if (status === 'pass') return <CheckCircle2 className="h-3 w-3 shrink-0 text-emerald-500" />
  if (status === 'warn') return <AlertTriangle className="h-3 w-3 shrink-0 text-amber-500" />
  return <ShieldAlert className="h-3 w-3 shrink-0 text-destructive" />
}

function GradeBadge({ grade, score }: { grade: 'Robust' | 'Moderate' | 'Fragile'; score: number }) {
  const tone =
    grade === 'Robust'
      ? 'border-emerald-500/40 bg-emerald-500/15 text-emerald-500'
      : grade === 'Moderate'
        ? 'border-amber-500/40 bg-amber-500/15 text-amber-500'
        : 'border-destructive/40 bg-destructive/15 text-destructive'

  return (
    <span
      className={cn(
        'inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-[11px] font-semibold',
        tone
      )}
    >
      <ShieldCheck className="h-3 w-3" />
      {grade} · {score}/100
    </span>
  )
}

function StatTile({
  label,
  value,
  sub,
  tone = 'neutral',
}: {
  label: string
  value: string
  sub?: string
  tone?: 'good' | 'bad' | 'warn' | 'neutral'
}) {
  const valueTone =
    tone === 'good'
      ? 'text-emerald-500'
      : tone === 'bad'
        ? 'text-destructive'
        : tone === 'warn'
          ? 'text-amber-500'
          : 'text-foreground'

  return (
    <div className="flex flex-col gap-0.5 rounded border border-border bg-card/50 px-2 py-1.5">
      <span className="text-[10px] uppercase tracking-wide text-muted-foreground">{label}</span>
      <span className={cn('font-mono text-xs font-semibold tabular-nums', valueTone)}>
        {value}
      </span>
      {sub && <span className="text-[10px] leading-tight text-muted-foreground">{sub}</span>}
    </div>
  )
}

function buildOutcomeFromArchive(run: ArchivedBacktestDetail): BacktestOutcome {
  return {
    ok: true,
    summary: run.summary,
    trades: run.trades,
    equity: run.equity,
    barCount: run.barCount,
    ranMs: run.ranMs,
    contract: {
      currency: run.currency || 'INR',
      symbol: run.symbol,
      exchange: run.exchange,
      tickSize: Number(run.contract?.tickSize ?? 0.05),
      lotSize: Number(run.contract?.lotSize ?? 1),
      pointValue: Number(run.contract?.pointValue ?? 1),
      digits: Number(run.contract?.digits ?? 2),
      usedFallback: Boolean(run.contract?.usedFallback),
    },
    instrument: run.instrument as BacktestOutcome['instrument'],
  }
}

export function BacktestStressView({
  file: propFile,
  target: propTarget,
  from: propFrom,
  to: propTo,
  apiKey,
  declarations: propDeclarations,
  edited: propEdited,
  inputs: propInputs,
  capital: propCapital,
  outcome: propOutcome,
  runningBacktest,
  seededRun = null,
  seededStressRun = null,
  onApplyInputs,
  onTitleContextChange,
  onOpenScriptSource,
}: Props) {
  const initialRobustness = useMemo(() => readRobustnessSettings(), [])
  const [mode, setMode] = useState<'robustness' | 'sweep' | 'archive'>('robustness')
  const [stressArchiveRevision, setStressArchiveRevision] = useState(0)
  const [seededSweep, setSeededSweep] = useState<SweepSuiteResult | null>(null)
  const [autoSaveStress, setAutoSaveStress] = useState(
    initialRobustness.autoSaveStress ?? true
  )

  // Target selector state (initialized from props or seededRun; freely changeable by user)
  const [scripts, setScripts] = useState<StoredScript[]>([])
  const [localFile, setLocalFile] = useState(seededRun?.strategyFile ?? propFile)
  const [localSymbol, setLocalSymbol] = useState(seededRun?.symbol ?? propTarget?.symbol ?? '')
  const [localExchange, setLocalExchange] = useState(
    seededRun?.exchange ?? propTarget?.exchange ?? 'NSE'
  )
  const [localInterval, setLocalInterval] = useState(
    seededRun?.interval ?? propTarget?.interval ?? '1m'
  )
  const [localFrom, setLocalFrom] = useState(seededRun?.startDate ?? propFrom)
  const [localTo, setLocalTo] = useState(seededRun?.endDate ?? propTo)
  const [customTarget, setCustomTarget] = useState(Boolean(seededRun))
  const [localProgram, setLocalProgram] = useState<unknown>(null)
  const [localEdited, setLocalEdited] = useState<Record<string, string>>(() =>
    seededRun?.inputs
      ? Object.fromEntries(
          Object.entries(seededRun.inputs).map(([k, v]) => [k, String(v)])
        )
      : { ...propEdited }
  )

  const [showBaseInputs, setShowBaseInputs] = useState(false)

  // Security search popover state
  const [searchOpen, setSearchOpen] = useState(false)
  const [searchQuery, setSearchQuery] = useState('')
  const [searchRows, setSearchRows] = useState<SecurityMatch[]>([])
  const [searching, setSearching] = useState(false)
  const searchContainerRef = useRef<HTMLDivElement | null>(null)

  // Load strategy scripts for script switcher
  useEffect(() => {
    let live = true
    const controller = new AbortController()
    void (async () => {
      try {
        const all = await listScripts(controller.signal)
        const strategies: StoredScript[] = []
        for (const item of all) {
          const src = await readScript(item.file, controller.signal)
          if ((await kindOf(src)) === 'strategy') strategies.push(item)
        }
        if (live) {
          setScripts(strategies)
          setLocalFile((cur) => cur || propFile || strategies[0]?.file || '')
        }
      } catch {
        // Keep current selection gracefully
      }
    })()
    return () => {
      live = false
      controller.abort()
    }
  }, [propFile])

  // Apply archive run immediately when seededRun updates
  const lastSeedIdRef = useRef<string | null>(seededRun?.id ?? null)
  useEffect(() => {
    if (!seededRun || seededRun.id === lastSeedIdRef.current) return
    lastSeedIdRef.current = seededRun.id
    setCustomTarget(true)
    setLocalFile(seededRun.strategyFile)
    setLocalSymbol(seededRun.symbol)
    setLocalExchange(seededRun.exchange)
    setLocalInterval(seededRun.interval)
    setLocalFrom(seededRun.startDate)
    setLocalTo(seededRun.endDate)
    setLocalEdited(
      seededRun.inputs
        ? Object.fromEntries(
            Object.entries(seededRun.inputs).map(([k, v]) => [k, String(v)])
          )
        : {}
    )
  }, [seededRun])

  // Sync from parent chart target automatically when user hasn't customized or loaded archive
  useEffect(() => {
    if (customTarget || seededRun) return
    if (propFile) setLocalFile(propFile)
    if (propTarget) {
      setLocalSymbol(propTarget.symbol)
      setLocalExchange(propTarget.exchange)
      setLocalInterval(propTarget.interval)
    }
    setLocalFrom(propFrom)
    setLocalTo(propTo)
    setLocalEdited({ ...propEdited })
  }, [customTarget, seededRun, propFile, propTarget, propFrom, propTo, propEdited])

  // Compile localFile when customized or different from parent outcome program
  useEffect(() => {
    if (!localFile) {
      setLocalProgram(null)
      return
    }
    if (!customTarget && localFile === propFile && propDeclarations.length > 0) {
      setLocalProgram(propOutcome?.program ?? null)
      return
    }
    let live = true
    void (async () => {
      try {
        const source = await readScript(localFile)
        const built = await compileSource(localFile, source)
        if (!live) return
        if (built.ok && built.program) {
          setLocalProgram(JSON.parse(built.program))
        }
      } catch {
        if (live) setLocalProgram(null)
      }
    })()
    return () => {
      live = false
    }
  }, [localFile, customTarget, propFile, propDeclarations.length, propOutcome?.program])

  // Search securities on /search and /historify/api/search-suggestions
  useEffect(() => {
    if (!searchOpen) return
    let live = true
    const timer = window.setTimeout(async () => {
      const q = searchQuery.trim()
      setSearching(true)
      try {
        const [brokerRes, histRes] = await Promise.all([
          q && apiKey
            ? apiClient
                .post<{ data?: Array<{ symbol: string; exchange: string; name?: string }> }>(
                  '/search',
                  { apikey: apiKey, query: q }
                )
                .then((r) => r.data?.data ?? [])
                .catch(() => [])
            : Promise.resolve([]),
          fetch(
            `/historify/api/search-suggestions?query=${encodeURIComponent(q)}&include_atm=1&atm_range=3`
          )
            .then((r) => (r.ok ? r.json() : null))
            .then((j) => [
              ...(j?.data?.atm_options ?? []),
              ...(j?.data?.historify ?? []),
            ])
            .catch(() => []),
        ])
        if (!live) return
        const map = new Map<string, SecurityMatch>()
        for (const h of histRes as Array<{ symbol?: string; exchange?: string; name?: string }>) {
          if (!h?.symbol || !h?.exchange) continue
          const k = `${h.exchange}:${h.symbol}`
          map.set(k, {
            symbol: h.symbol,
            exchange: h.exchange,
            name: h.name,
            inHistorify: true,
          })
        }
        for (const b of brokerRes) {
          if (!b?.symbol || !b?.exchange) continue
          const k = `${b.exchange}:${b.symbol}`
          const prev = map.get(k)
          map.set(k, {
            symbol: b.symbol,
            exchange: b.exchange,
            name: b.name || prev?.name,
            inHistorify: prev?.inHistorify,
          })
        }
        setSearchRows([...map.values()].slice(0, 40))
      } finally {
        if (live) setSearching(false)
      }
    }, 180)
    return () => {
      live = false
      window.clearTimeout(timer)
    }
  }, [searchOpen, searchQuery, apiKey])

  // Close search popover when clicking outside
  useEffect(() => {
    if (!searchOpen) return
    const onDown = (e: MouseEvent) => {
      if (
        searchContainerRef.current &&
        !searchContainerRef.current.contains(e.target as Node)
      ) {
        setSearchOpen(false)
      }
    }
    window.addEventListener('mousedown', onDown)
    return () => window.removeEventListener('mousedown', onDown)
  }, [searchOpen])

  const activeTarget = useMemo<StressTarget | null>(
    () =>
      localSymbol.trim()
        ? {
            symbol: localSymbol.trim().toUpperCase(),
            exchange: localExchange,
            interval: localInterval,
          }
        : null,
    [localSymbol, localExchange, localInterval]
  )

  useEffect(() => {
    if (!onTitleContextChange) return
    const parts = [activeTarget?.symbol, activeTarget?.interval, localFile].filter(Boolean)
    onTitleContextChange(parts.join(' · '))
  }, [onTitleContextChange, activeTarget, localFile])

  const matchesPropTarget =
    localFile === propFile &&
    activeTarget?.symbol === propTarget?.symbol &&
    activeTarget?.exchange === propTarget?.exchange &&
    activeTarget?.interval === propTarget?.interval &&
    localFrom === propFrom &&
    localTo === propTo

  const matchesSeededRun =
    seededRun !== null &&
    localFile === seededRun.strategyFile &&
    activeTarget?.symbol === seededRun.symbol &&
    activeTarget?.exchange === seededRun.exchange &&
    activeTarget?.interval === seededRun.interval &&
    localFrom === seededRun.startDate &&
    localTo === seededRun.endDate

  const activeDeclarations = useMemo(() => {
    const compiledDecls = inputsOf(localProgram)
    if (compiledDecls.length > 0) return compiledDecls
    if (localFile === propFile) return propDeclarations
    return []
  }, [localProgram, localFile, propFile, propDeclarations])

  const activeEdited = matchesPropTarget && !customTarget ? propEdited : localEdited

  const activeInputs = useMemo(() => {
    if (matchesPropTarget && !customTarget && Object.keys(propInputs).length > 0) {
      return propInputs
    }
    if (activeDeclarations.length > 0) {
      return settingsFromForm(activeDeclarations, activeEdited)
    }
    if (matchesSeededRun && seededRun?.inputs) return seededRun.inputs
    return {}
  }, [
    matchesPropTarget,
    customTarget,
    propInputs,
    activeDeclarations,
    activeEdited,
    matchesSeededRun,
    seededRun,
  ])

  const activeCapital = useMemo(() => {
    if (localProgram) return readProgramCosts(localProgram, activeInputs).capital
    if (matchesSeededRun && seededRun?.declared) {
      const cap = Number(seededRun.declared.capital)
      if (Number.isFinite(cap) && cap > 0) return cap
    }
    return propCapital > 0 ? propCapital : 100000
  }, [localProgram, activeInputs, matchesSeededRun, seededRun, propCapital])

  const activeOutcome = useMemo<BacktestOutcome | null>(() => {
    if (matchesPropTarget && !customTarget && propOutcome) return propOutcome
    if (matchesSeededRun && seededRun) return buildOutcomeFromArchive(seededRun)
    return null
  }, [matchesPropTarget, customTarget, propOutcome, matchesSeededRun, seededRun])

  // Robustness & Monte Carlo run state
  const [iterations, setIterations] = useState(initialRobustness.iterations ?? 1000)
  const [includeFriction, setIncludeFriction] = useState(
    initialRobustness.includeFriction ?? true
  )
  const [includeRegimeSplit, setIncludeRegimeSplit] = useState(
    initialRobustness.includeRegimeSplit ?? true
  )
  const [includeTickJitter, setIncludeTickJitter] = useState(
    initialRobustness.includeTickJitter ?? true
  )

  useEffect(() => {
    writeRobustnessSettings({
      iterations,
      includeFriction,
      includeRegimeSplit,
      includeTickJitter,
      autoSaveStress,
    })
  }, [iterations, includeFriction, includeRegimeSplit, includeTickJitter, autoSaveStress])

  const [running, setRunning] = useState(false)
  const [progress, setProgress] = useState<StressSuiteProgress | null>(null)
  const [suite, setSuite] = useState<StressSuiteResult | null>(null)
  const [error, setError] = useState<string | null>(null)
  const abortRef = useRef<AbortController | null>(null)

  useEffect(() => () => abortRef.current?.abort(), [])

  const contextKey = `${localFile}|${activeTarget?.symbol ?? ''}|${activeTarget?.exchange ?? ''}|${activeTarget?.interval ?? ''}|${localFrom}|${localTo}`
  const prevKeyRef = useRef(contextKey)
  const skipNextResetRef = useRef(false)
  useEffect(() => {
    if (prevKeyRef.current !== contextKey) {
      prevKeyRef.current = contextKey
      if (skipNextResetRef.current) {
        skipNextResetRef.current = false
        return
      }
      abortRef.current?.abort()
      setRunning(false)
      setSuite(null)
      setSeededSweep(null)
      setProgress(null)
      setError(null)
    }
  }, [contextKey])

  const loadArchivedStressRun = useCallback((detail: ArchivedStressDetail) => {
    skipNextResetRef.current = true
    setCustomTarget(true)
    setLocalFile(detail.strategyFile)
    setLocalSymbol(detail.symbol)
    setLocalExchange(detail.exchange)
    setLocalInterval(detail.interval)
    setLocalFrom(detail.startDate)
    setLocalTo(detail.endDate)
    setLocalEdited(
      detail.inputs
        ? Object.fromEntries(
            Object.entries(detail.inputs).map(([k, v]) => [k, String(v)])
          )
        : {}
    )
    setError(null)

    if (detail.kind === 'robustness') {
      const p = detail.payload as {
        tradeRobustness?: StressSuiteResult['tradeRobustness']
        scenarios?: StressSuiteResult['scenarios']
        breakEvenSlippageTicks?: number | null
        scorecard?: StressSuiteResult['scorecard']
        tickSize?: number
        capital?: number
        settings?: RobustnessSavedSettings
      }
      if (p.settings) {
        if (typeof p.settings.iterations === 'number') setIterations(p.settings.iterations)
        if (typeof p.settings.includeFriction === 'boolean') {
          setIncludeFriction(p.settings.includeFriction)
        }
        if (typeof p.settings.includeRegimeSplit === 'boolean') {
          setIncludeRegimeSplit(p.settings.includeRegimeSplit)
        }
        if (typeof p.settings.includeTickJitter === 'boolean') {
          setIncludeTickJitter(p.settings.includeTickJitter)
        }
      }
      if (p.tradeRobustness && p.scenarios && p.scorecard) {
        setSuite({
          ok: true,
          symbol: detail.symbol,
          exchange: detail.exchange,
          interval: detail.interval,
          currency: detail.currency || 'INR',
          capital: p.capital ?? 100000,
          tickSize: p.tickSize ?? 0.05,
          barCount: detail.barCount,
          tradeRobustness: p.tradeRobustness,
          scenarios: p.scenarios,
          breakEvenSlippageTicks: p.breakEvenSlippageTicks ?? detail.breakEvenSlippage ?? null,
          scorecard: p.scorecard,
        })
      }
      setMode('robustness')
      return
    }

    const cells = (detail.cells ?? []) as SweepRunResult[]
    const restoredSettings = detail.payload?.sweepSettings as SweepSavedSettings | undefined
    const totalGridCount =
      typeof detail.payload?.totalGridCount === 'number'
        ? detail.payload.totalGridCount
        : restoredSettings?.totalGridCount
    setSeededSweep({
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
      runs: cells,
    })
    setMode('sweep')
  }, [])

  const lastSeedStressIdRef = useRef<string | null>(null)
  useEffect(() => {
    if (!seededStressRun || seededStressRun.id === lastSeedStressIdRef.current) return
    lastSeedStressIdRef.current = seededStressRun.id
    loadArchivedStressRun(seededStressRun)
  }, [seededStressRun, loadArchivedStressRun])

  const currency = suite?.currency ?? activeOutcome?.contract?.currency ?? 'INR'
  const money = (value: unknown) => {
    const n = Number(value)
    return Number.isFinite(n) ? moneyText(n, currency) : '-'
  }
  const signed = (value: unknown) => {
    const n = Number(value)
    return Number.isFinite(n) ? signedMoney(n, currency) : '-'
  }

  const instantRobustness = useMemo(() => {
    if (!activeOutcome?.ok || !activeOutcome.trades) return null
    return analyzeTradeRobustness(activeOutcome.trades, activeCapital, iterations)
  }, [activeOutcome, activeCapital, iterations])

  const activeRobustness = suite?.ok ? suite.tradeRobustness : instantRobustness

  const startSuite = async () => {
    if (!localFile || !activeTarget) return
    abortRef.current?.abort()
    const controller = new AbortController()
    abortRef.current = controller

    setRunning(true)
    setError(null)
    setProgress({ completed: 0, total: 1, currentLabel: 'Preparing bars and compiled script...' })

    try {
      const source = await readScript(localFile, controller.signal)
      const res = await runStressSuite(
        {
          file: localFile,
          source,
          inputs: activeInputs,
          symbol: activeTarget.symbol,
          exchange: activeTarget.exchange,
          interval: activeTarget.interval,
          startDate: localFrom,
          endDate: localTo,
          apiKey,
          signal: controller.signal,
        },
        {
          includeFriction,
          includeRegimeSplit,
          includeTickJitter,
          monteCarloIterations: iterations,
          onProgress: (p) => {
            if (!controller.signal.aborted) setProgress(p)
          },
        }
      )

      if (controller.signal.aborted) return
      if (!res.ok) {
        setError(res.problem || 'Stress test could not complete.')
      } else {
        setSuite(res)
        if (autoSaveStress) {
          const sHash = extractProgramSourceHash(localProgram, source)
          const cKey = computeSweepContextKey({
            strategyFile: localFile,
            strategyHash: sHash,
            symbol: activeTarget.symbol,
            exchange: activeTarget.exchange,
            interval: activeTarget.interval,
            startDate: localFrom,
            endDate: localTo,
            fixedInputs: activeInputs,
          })
          void stressArchiveApi
            .saveRun({
              kind: 'robustness',
              contextKey: cKey,
              strategyFile: localFile,
              strategyHash: sHash,
              symbol: activeTarget.symbol,
              exchange: activeTarget.exchange,
              interval: activeTarget.interval,
              startDate: localFrom,
              endDate: localTo,
              currency: res.currency,
              barCount: res.barCount,
              grade: res.scorecard.grade,
              score: res.scorecard.score,
              breakEvenSlippage: res.breakEvenSlippageTicks,
              baselineNetProfit: res.tradeRobustness.baselineNetProfit,
              bestNetProfit: res.tradeRobustness.baselineNetProfit,
              comboCount: res.scenarios.length,
              inputs: activeInputs,
              payload: {
                tradeRobustness: res.tradeRobustness,
                scenarios: res.scenarios,
                breakEvenSlippageTicks: res.breakEvenSlippageTicks,
                scorecard: res.scorecard,
                tickSize: res.tickSize,
                capital: res.capital,
                settings: {
                  iterations,
                  includeFriction,
                  includeRegimeSplit,
                  includeTickJitter,
                },
              },
            })
            .then(() => setStressArchiveRevision((n) => n + 1))
            .catch(() => {
              // Non-blocking save
            })
        }
      }
    } catch (err) {
      if (!controller.signal.aborted) {
        setError(err instanceof Error ? err.message : 'Stress test failed unexpectedly.')
      }
    } finally {
      if (abortRef.current === controller) {
        setRunning(false)
      }
    }
  }

  const stopSuite = () => {
    abortRef.current?.abort()
    setRunning(false)
    setProgress(null)
  }

  const syncWithChart = useCallback(() => {
    setCustomTarget(false)
    if (propFile) setLocalFile(propFile)
    if (propTarget) {
      setLocalSymbol(propTarget.symbol)
      setLocalExchange(propTarget.exchange)
      setLocalInterval(propTarget.interval)
    }
    setLocalFrom(propFrom)
    setLocalTo(propTo)
    setLocalEdited({ ...propEdited })
  }, [propFile, propTarget, propFrom, propTo, propEdited])

  const readyToRun = Boolean(localFile && activeTarget) && (!matchesPropTarget || !runningBacktest)

  const scriptChoices = useMemo(() => {
    const set = new Set(scripts.map((s) => s.file))
    if (localFile && !set.has(localFile)) return [localFile, ...scripts.map((s) => s.file)]
    return scripts.map((s) => s.file)
  }, [scripts, localFile])

  return (
    <div className="flex h-full min-h-0 flex-col gap-2">
      {/* Compact Target Context Bar shared across Robustness and Parameter Sweep */}
      <div className="flex shrink-0 flex-wrap items-center gap-1.5 rounded border border-border bg-card/50 px-2 py-1.5 text-[11px]">
        {/* Sub-mode switcher */}
        <div className="inline-flex items-center gap-0.5 rounded border border-border bg-background p-0.5">
          <button
            type="button"
            onClick={() => setMode('robustness')}
            className={cn(
              'inline-flex h-6 items-center gap-1 rounded px-2 text-[11px] transition-colors',
              mode === 'robustness'
                ? 'bg-accent font-medium text-foreground'
                : 'text-muted-foreground hover:text-foreground'
            )}
          >
            <Activity className="h-3 w-3" />
            Robustness & Monte Carlo
          </button>
          <button
            type="button"
            onClick={() => setMode('sweep')}
            className={cn(
              'inline-flex h-6 items-center gap-1 rounded px-2 text-[11px] transition-colors',
              mode === 'sweep'
                ? 'bg-accent font-medium text-foreground'
                : 'text-muted-foreground hover:text-foreground'
            )}
          >
            <Grid3x3 className="h-3 w-3" />
            Parameter Sweep & Heatmap
          </button>
          <button
            type="button"
            onClick={() => setMode('archive')}
            className={cn(
              'inline-flex h-6 items-center gap-1 rounded px-2 text-[11px] transition-colors',
              mode === 'archive'
                ? 'bg-accent font-medium text-foreground'
                : 'text-muted-foreground hover:text-foreground'
            )}
          >
            <Archive className="h-3 w-3" />
            Stress & Sweep Archive
          </button>
        </div>

        {/* Script Selector */}
        <div className="flex items-center gap-1">
          <label className="flex items-center gap-1">
            <span className="text-[10px] uppercase text-muted-foreground">Script</span>
            <select
              aria-label="Stress test strategy"
              value={localFile}
              onChange={(e) => {
                const nextFile = e.target.value
                setCustomTarget(true)
                setLocalFile(nextFile)
                setLocalEdited(loadRememberInputs() && nextFile ? loadSavedInputsFor(nextFile) : {})
              }}
              className="h-7 max-w-[175px] rounded border border-border bg-background px-1.5 text-[11px]"
            >
              {scriptChoices.length === 0 && <option value="">No strategies</option>}
              {scriptChoices.map((name) => (
                <option key={name} value={name}>
                  {name}
                </option>
              ))}
            </select>
          </label>
          {onOpenScriptSource && (
            <button
              type="button"
              disabled={!localFile}
              onClick={() => onOpenScriptSource(localFile, activeTarget)}
              className="inline-flex h-7 w-7 shrink-0 items-center justify-center rounded border border-border text-muted-foreground hover:bg-accent hover:text-foreground disabled:opacity-40"
              title="Open strategy source code in editor"
              aria-label="Open strategy source code"
            >
              <Braces className="h-3.5 w-3.5" />
            </button>
          )}
        </div>

        {/* Security Symbol + Searchable Dropdown */}
        <div ref={searchContainerRef} className="relative flex items-center gap-1">
          <span className="text-[10px] uppercase text-muted-foreground">Symbol</span>
          <div className="flex items-center">
            <input
              aria-label="Stress test symbol"
              type="text"
              value={localSymbol}
              placeholder="e.g. NIFTY…"
              onFocus={() => {
                setSearchQuery('')
                setSearchOpen(true)
              }}
              onChange={(e) => {
                const next = e.target.value.toUpperCase()
                setCustomTarget(true)
                setLocalSymbol(next)
                setSearchQuery(next)
                setSearchOpen(true)
              }}
              onKeyDown={(e) => {
                if (e.key === 'Escape') setSearchOpen(false)
              }}
              className="h-7 w-36 rounded-l border border-border bg-background px-1.5 font-mono text-[11px]"
            />
            <button
              type="button"
              onClick={() => {
                if (!searchOpen) setSearchQuery('')
                setSearchOpen((v) => !v)
              }}
              className="inline-flex h-7 items-center rounded-r border border-l-0 border-border bg-muted/40 px-1.5 text-muted-foreground hover:bg-accent hover:text-foreground"
              title="Search instruments & Historify symbols"
              aria-label="Toggle stress test symbol suggestions"
              aria-expanded={searchOpen}
            >
              <ChevronDown className="h-3.5 w-3.5" />
            </button>
          </div>

          {searchOpen && (
            <div className="absolute top-8 left-0 z-50 w-72 rounded-md border border-border bg-popover p-1.5 shadow-lg">
              <input
                type="text"
                value={searchQuery}
                aria-label="Filter stress test symbols"
                autoComplete="off"
                name="stress-symbol-filter"
                onChange={(e) => setSearchQuery(e.target.value.toUpperCase())}
                onKeyDown={(e) => {
                  if (e.key === 'Escape') setSearchOpen(false)
                }}
                placeholder="Filter symbol (RELIANCE, NIFTY)…"
                className="mb-1 h-7 w-full rounded border border-border bg-background px-2 text-xs"
              />
              <div className="max-h-52 overflow-y-auto">
                {searching ? (
                  <div className="px-2 py-3 text-center text-[11px] text-muted-foreground">
                    Searching…
                  </div>
                ) : searchRows.length === 0 ? (
                  <div className="px-2 py-3 text-center text-[11px] text-muted-foreground">
                    No matching symbols
                  </div>
                ) : (
                  searchRows.map((row) => (
                    <button
                      key={`${row.exchange}:${row.symbol}`}
                      type="button"
                      onClick={() => {
                        setCustomTarget(true)
                        setLocalSymbol(row.symbol)
                        setLocalExchange(row.exchange)
                        setSearchOpen(false)
                      }}
                      className="flex w-full items-center justify-between rounded px-2 py-1 text-left text-[11px] hover:bg-accent"
                    >
                      <span className="truncate font-mono font-medium">{row.symbol}</span>
                      <span className="ml-2 shrink-0 text-[10px] text-muted-foreground">
                        {row.exchange}
                        {row.inHistorify ? ' · Historify' : ''}
                      </span>
                    </button>
                  ))
                )}
              </div>
            </div>
          )}
        </div>

        {/* Exchange */}
        <select
          aria-label="Stress test exchange"
          value={localExchange}
          onChange={(e) => {
            setCustomTarget(true)
            setLocalExchange(e.target.value)
          }}
          className="h-7 rounded border border-border bg-background px-1.5 text-[11px]"
        >
          {!EXCHANGES.includes(localExchange as (typeof EXCHANGES)[number]) && localExchange && (
            <option value={localExchange}>{localExchange}</option>
          )}
          {EXCHANGES.map((ex) => (
            <option key={ex} value={ex}>
              {ex}
            </option>
          ))}
        </select>

        {/* Interval */}
        <select
          aria-label="Stress test timeframe"
          value={localInterval}
          onChange={(e) => {
            setCustomTarget(true)
            setLocalInterval(e.target.value)
          }}
          className="h-7 rounded border border-border bg-background px-1.5 font-mono text-[11px]"
        >
          {!INTERVALS.includes(localInterval as (typeof INTERVALS)[number]) && localInterval && (
            <option value={localInterval}>{localInterval}</option>
          )}
          {INTERVALS.map((iv) => (
            <option key={iv} value={iv}>
              {iv}
            </option>
          ))}
        </select>

        {/* Date Range */}
        <input
          aria-label="Stress test from date"
          type="date"
          value={localFrom}
          max={localTo}
          onChange={(e) => {
            setCustomTarget(true)
            setLocalFrom(e.target.value)
          }}
          className="h-7 rounded border border-border bg-background px-1.5 text-[11px]"
        />
        <input
          aria-label="Stress test to date"
          type="date"
          value={localTo}
          min={localFrom}
          onChange={(e) => {
            setCustomTarget(true)
            setLocalTo(e.target.value)
          }}
          className="h-7 rounded border border-border bg-background px-1.5 text-[11px]"
        />

        {activeDeclarations.length > 0 && (
          <button
            type="button"
            onClick={() => setShowBaseInputs((v) => !v)}
            className={cn(
              'inline-flex h-7 items-center gap-1 rounded border px-2 text-[11px] transition-colors',
              showBaseInputs
                ? 'border-primary/50 bg-primary/10 text-foreground'
                : 'border-border text-muted-foreground hover:bg-accent hover:text-foreground'
            )}
            title="View or edit unswept base strategy inputs"
          >
            Base Inputs
            {Object.keys(activeEdited).length > 0 && (
              <span className="rounded bg-primary/20 px-1 text-[9px] font-mono text-primary">
                {Object.keys(activeEdited).length}
              </span>
            )}
          </button>
        )}

        {propTarget && !matchesPropTarget && (
          <button
            type="button"
            onClick={syncWithChart}
            className="inline-flex h-7 items-center gap-1 rounded border border-border px-2 text-[11px] text-muted-foreground hover:bg-accent hover:text-foreground"
            title="Reset back to active Trading chart script & symbol"
          >
            <RefreshCw className="h-3 w-3" />
            Sync Chart
          </button>
        )}

        {matchesSeededRun && seededRun && (
          <span className="ml-auto inline-flex items-center gap-1 rounded bg-primary/15 px-2 py-0.5 text-[10px] font-medium text-primary">
            <Archive className="h-3 w-3" />
            Archive Run
          </span>
        )}
      </div>

      <Dialog open={showBaseInputs && activeDeclarations.length > 0} onOpenChange={setShowBaseInputs}>
        <DialogContent className="max-h-[80vh] max-w-lg overflow-y-auto">
          <div className="flex items-center justify-between gap-2 pr-6">
            <div>
              <DialogTitle className="text-sm font-semibold">Base Inputs</DialogTitle>
              <DialogDescription className="text-xs text-muted-foreground">
                Used for Stress Test &amp; unswept Sweep parameters. Unchanged fields use script defaults.
              </DialogDescription>
            </div>
            <button
              type="button"
              onClick={() => {
                setCustomTarget(true)
                setLocalEdited({})
                if (loadRememberInputs() && localFile) saveInputsFor(localFile, {})
              }}
              className="shrink-0 rounded border border-border px-2 py-1 text-[11px] text-muted-foreground hover:bg-accent hover:text-foreground"
            >
              Reset to defaults
            </button>
          </div>
          <StrategyInputs
            declarations={activeDeclarations}
            edited={activeEdited}
            onChange={(key, value) => {
              setCustomTarget(true)
              const next = { ...activeEdited }
              if (value === '') delete next[key]
              else next[key] = value
              setLocalEdited(next)
              if (loadRememberInputs() && localFile) saveInputsFor(localFile, next)
            }}
          />
        </DialogContent>
      </Dialog>

      {mode === 'archive' ? (
        <BacktestStressArchiveList
          refreshSignal={stressArchiveRevision}
          onLoadRun={loadArchivedStressRun}
          onOpenScriptSource={
            onOpenScriptSource ? (file) => onOpenScriptSource(file, activeTarget) : undefined
          }
        />
      ) : mode === 'sweep' ? (
        <BacktestSweepView
          file={localFile}
          target={activeTarget}
          from={localFrom}
          to={localTo}
          apiKey={apiKey}
          declarations={activeDeclarations}
          edited={activeEdited}
          baseInputs={activeInputs}
          currency={currency}
          runningBacktest={matchesPropTarget && runningBacktest}
          seededSweep={seededSweep}
          onApplyInputs={
            onApplyInputs
              ? (patch, runNow, openChart) =>
                  onApplyInputs(patch, runNow, openChart, {
                    file: localFile,
                    target: activeTarget,
                    from: localFrom,
                    to: localTo,
                    edited: { ...activeEdited, ...patch },
                  })
              : undefined
          }
          onArchivedSweep={() => setStressArchiveRevision((n) => n + 1)}
        />
      ) : (
        <div className="flex min-h-0 flex-1 flex-col gap-2 overflow-y-auto pr-1">
          {/* Stress Controls */}
          <div className="flex flex-wrap items-center gap-2.5 rounded border border-border bg-card/40 px-2.5 py-1.5">
            <div className="flex items-center gap-1.5 text-xs font-semibold">
              <Activity className="h-3.5 w-3.5 text-primary" />
              Strategy Stress Testing
              {activeTarget && localFile && (
                <span className="font-mono text-[11px] font-normal text-muted-foreground">
                  · {localFile} on {activeTarget.symbol} ({activeTarget.interval})
                </span>
              )}
            </div>

            <div className="ml-auto flex flex-wrap items-center gap-2.5 text-[11px]">
              <label className="flex items-center gap-1">
                <span className="text-muted-foreground">MC</span>
                <select
                  aria-label="Monte Carlo iterations"
                  value={iterations}
                  onChange={(e) => setIterations(Number(e.target.value))}
                  className="h-6 rounded border border-border bg-background px-1.5 text-[11px]"
                >
                  <option value={500}>500</option>
                  <option value={1000}>1,000</option>
                  <option value={2500}>2,500</option>
                </select>
              </label>

              <label className="flex cursor-pointer items-center gap-1">
                <input
                  type="checkbox"
                  checked={includeFriction}
                  onChange={(e) => setIncludeFriction(e.target.checked)}
                  className="h-3 w-3 accent-primary"
                />
                Slippage & Fees
              </label>

              <label className="flex cursor-pointer items-center gap-1">
                <input
                  type="checkbox"
                  checked={includeRegimeSplit}
                  onChange={(e) => setIncludeRegimeSplit(e.target.checked)}
                  className="h-3 w-3 accent-primary"
                />
                H1 / H2
              </label>

              <label className="flex cursor-pointer items-center gap-1">
                <input
                  type="checkbox"
                  checked={includeTickJitter}
                  onChange={(e) => setIncludeTickJitter(e.target.checked)}
                  className="h-3 w-3 accent-primary"
                />
                Tick Noise
              </label>

              <label className="flex cursor-pointer items-center gap-1">
                <input
                  type="checkbox"
                  checked={autoSaveStress}
                  onChange={(e) => setAutoSaveStress(e.target.checked)}
                  className="h-3 w-3 accent-primary"
                />
                Archive
              </label>

              {running ? (
                <button
                  type="button"
                  onClick={stopSuite}
                  className="inline-flex h-7 items-center gap-1 rounded border border-destructive/50 bg-destructive/10 px-2.5 text-[11px] font-medium text-destructive hover:bg-destructive/20"
                >
                  <Square className="h-3 w-3" />
                  Stop
                </button>
              ) : (
                <button
                  type="button"
                  onClick={() => void startSuite()}
                  disabled={!readyToRun}
                  className="inline-flex h-7 items-center gap-1 rounded bg-primary px-2.5 text-[11px] font-medium text-primary-foreground hover:bg-primary/90 disabled:opacity-50"
                >
                  <Play className="h-3 w-3" />
                  Run Stress Suite
                </button>
              )}
            </div>
          </div>

          {running && progress && (
            <div className="flex flex-col gap-1 rounded border border-border bg-muted/30 px-2.5 py-1.5 text-[11px]">
              <div className="flex items-center justify-between">
                <span className="font-medium">{progress.currentLabel}</span>
                <span className="font-mono text-muted-foreground">
                  {progress.completed} / {progress.total}
                </span>
              </div>
              <div className="h-1 w-full overflow-hidden rounded-full bg-muted">
                <div
                  className="h-full bg-primary transition-all"
                  style={{
                    width: `${progress.total > 0 ? Math.min(100, (progress.completed / progress.total) * 100) : 0}%`,
                  }}
                />
              </div>
            </div>
          )}

          {error && (
            <div className="rounded border border-destructive/40 bg-destructive/10 px-2.5 py-1.5 text-xs text-destructive">
              {error}
            </div>
          )}

          {/* Scorecard Banner after Full Suite */}
          {suite?.ok && (
            <div className="flex flex-col gap-1.5 rounded border border-border bg-card/40 p-2.5">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex items-center gap-2">
                  <GradeBadge grade={suite.scorecard.grade} score={suite.scorecard.score} />
                  <span className="text-[11px] text-muted-foreground">
                    {suite.barCount.toLocaleString()} bars · Tick {suite.tickSize}
                  </span>
                </div>
                <div className="text-[11px]">
                  <span className="text-muted-foreground">Break-even slippage: </span>
                  <span className="font-mono font-semibold">
                    {suite.breakEvenSlippageTicks !== null
                      ? `+${suite.breakEvenSlippageTicks} ticks`
                      : suite.tradeRobustness.baselineNetProfit > 0
                        ? '> +10 ticks'
                        : '0 ticks'}
                  </span>
                </div>
              </div>

              <div className="grid grid-cols-1 gap-1.5 sm:grid-cols-2 lg:grid-cols-5">
                {suite.scorecard.checks.map((check) => (
                  <div
                    key={check.id}
                    className="flex items-start gap-1.5 rounded border border-border/70 bg-background/60 px-2 py-1 text-[10px]"
                  >
                    <StatusIcon status={check.status} />
                    <div className="min-w-0">
                      <div className="font-medium leading-tight">{check.label}</div>
                      <div className="leading-snug text-muted-foreground">{check.detail}</div>
                    </div>
                  </div>
                ))}
              </div>
            </div>
          )}

          {/* Instant Trade-Level Stress: Monte Carlo + Outlier Removal */}
          {activeRobustness ? (
            activeRobustness.closedTradeCount === 0 ? (
              <div className="flex flex-1 items-center justify-center rounded border border-dashed border-border p-4 text-xs text-muted-foreground">
                No closed trades loaded yet. Run a backtest or click Run Stress Suite above.
              </div>
            ) : (
              <div className="grid grid-cols-1 gap-2 lg:grid-cols-12">
                <div className="flex flex-col gap-2 rounded border border-border bg-card/30 p-2.5 lg:col-span-7">
                  <div className="flex items-center justify-between">
                    <h3 className="text-xs font-semibold">
                      Monte Carlo Distribution ({activeRobustness.monteCarlo.iterations.toLocaleString()} resamples)
                    </h3>
                    <span className="text-[10px] text-muted-foreground">
                      {activeRobustness.closedTradeCount} closed trades
                    </span>
                  </div>

                  <div className="grid grid-cols-2 gap-1.5 sm:grid-cols-3">
                    <StatTile
                      label="Bootstrap P5 Net P&L"
                      value={signed(activeRobustness.monteCarlo.bootstrapP5NetProfit)}
                      sub="5th percentile tail"
                      tone={activeRobustness.monteCarlo.bootstrapP5NetProfit >= 0 ? 'good' : 'bad'}
                    />
                    <StatTile
                      label="Bootstrap Median"
                      value={signed(activeRobustness.monteCarlo.bootstrapMedianNetProfit)}
                      sub={`P95: ${signed(activeRobustness.monteCarlo.bootstrapP95NetProfit)}`}
                      tone={activeRobustness.monteCarlo.bootstrapMedianNetProfit >= 0 ? 'good' : 'bad'}
                    />
                    <StatTile
                      label="Loss Probability"
                      value={`${activeRobustness.monteCarlo.bootstrapLossProbabilityPct.toFixed(1)}%`}
                      sub="Resamples <= 0"
                      tone={
                        activeRobustness.monteCarlo.bootstrapLossProbabilityPct <= 15
                          ? 'good'
                          : activeRobustness.monteCarlo.bootstrapLossProbabilityPct <= 35
                            ? 'warn'
                            : 'bad'
                      }
                    />
                    <StatTile
                      label="P95 Seq Drawdown"
                      value={money(activeRobustness.monteCarlo.sequenceP95Drawdown)}
                      sub={`${activeRobustness.monteCarlo.sequenceP95DrawdownPct.toFixed(1)}% of capital`}
                      tone="bad"
                    />
                    <StatTile
                      label="P99 Tail Drawdown"
                      value={money(activeRobustness.monteCarlo.sequenceP99Drawdown)}
                      sub={`Median DD: ${money(activeRobustness.monteCarlo.sequenceMedianDrawdown)}`}
                      tone="bad"
                    />
                    <StatTile
                      label="Worst Losing Streak"
                      value={`${activeRobustness.monteCarlo.sequenceWorstLosingStreak} trades`}
                      sub={`Actual: ${activeRobustness.longestLosingStreak} losses`}
                      tone={
                        activeRobustness.monteCarlo.sequenceWorstLosingStreak >= 8 ? 'warn' : 'neutral'
                      }
                    />
                  </div>

                  {activeRobustness.monteCarlo.histogram.length > 1 && (
                    <div className="flex flex-col gap-0.5">
                      <span className="text-[10px] text-muted-foreground">
                        Resampled Net P&L Distribution
                      </span>
                      <div className="flex h-12 items-end gap-1 rounded border border-border/70 bg-background/50 px-2 py-1">
                        {(() => {
                          const buckets = activeRobustness.monteCarlo.histogram
                          const maxCount = Math.max(1, ...buckets.map((b) => b.count))
                          return buckets.map((b, idx) => {
                            const heightPct = Math.max(4, Math.round((b.count / maxCount) * 100))
                            const mid = (b.from + b.to) / 2
                            return (
                              <div
                                key={`${idx}-${b.from}`}
                                className="group relative flex h-full flex-1 flex-col justify-end"
                                title={`${signed(b.from)} to ${signed(b.to)}: ${b.count} runs`}
                              >
                                <div
                                  className={cn(
                                    'w-full rounded-t transition-opacity group-hover:opacity-80',
                                    mid >= 0 ? 'bg-emerald-500/75' : 'bg-destructive/75'
                                  )}
                                  style={{ height: `${heightPct}%` }}
                                />
                              </div>
                            )
                          })
                        })()}
                      </div>
                      <div className="flex justify-between font-mono text-[9px] text-muted-foreground">
                        <span>{signed(activeRobustness.monteCarlo.histogram[0].from)}</span>
                        <span>
                          {signed(
                            activeRobustness.monteCarlo.histogram[
                              activeRobustness.monteCarlo.histogram.length - 1
                            ].to
                          )}
                        </span>
                      </div>
                    </div>
                  )}
                </div>

                <div className="flex flex-col gap-2 rounded border border-border bg-card/30 p-2.5 lg:col-span-5">
                  <div className="flex items-center justify-between">
                    <h3 className="text-xs font-semibold">Outlier Dependency</h3>
                    <span className="text-[10px] text-muted-foreground">
                      {activeRobustness.winningTradeCount}W / {activeRobustness.losingTradeCount}L
                    </span>
                  </div>
                  <p className="text-[11px] leading-snug text-muted-foreground">
                    Removes the largest winning trades to test whether edge depends on a few lucky spikes.
                  </p>

                  <div className="overflow-x-auto rounded border border-border">
                    <table className="w-full text-[11px]">
                      <thead className="bg-muted/50 text-[10px] uppercase tracking-wide text-muted-foreground">
                        <tr>
                          <th className="px-2 py-1 text-left font-normal">Cut</th>
                          <th className="px-2 py-1 text-right font-normal">Removed</th>
                          <th className="px-2 py-1 text-right font-normal">Remaining</th>
                          <th className="px-2 py-1 text-right font-normal">PF</th>
                        </tr>
                      </thead>
                      <tbody className="font-mono tabular-nums">
                        {activeRobustness.outlierDrop.map((row) => (
                          <tr key={row.id} className="border-t border-border">
                            <td className="px-2 py-1 font-sans">
                              <div className="font-medium leading-tight">{row.label}</div>
                              <div className="text-[10px] text-muted-foreground">
                                {row.removedCount}t
                                {row.retainedProfitPct !== null
                                  ? ` · ${Math.round(row.retainedProfitPct)}% kept`
                                  : ''}
                              </div>
                            </td>
                            <td className="px-2 py-1 text-right text-muted-foreground">
                              -{money(row.removedProfit)}
                            </td>
                            <td
                              className={cn(
                                'px-2 py-1 text-right font-medium',
                                row.survivesProfitable ? 'text-emerald-500' : 'text-destructive'
                              )}
                            >
                              {signed(row.remainingNetProfit)}
                            </td>
                            <td className="px-2 py-1 text-right">
                              {row.remainingProfitFactor === null
                                ? '∞'
                                : row.remainingProfitFactor.toFixed(2)}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </div>
              </div>
            )
          ) : (
            <div className="flex flex-1 flex-col items-center justify-center gap-1.5 rounded border border-dashed border-border p-6 text-center">
              <p className="text-xs font-medium">Ready to stress test</p>
              <p className="max-w-md text-[11px] text-muted-foreground">
                Pick any strategy script & security above and click{' '}
                <span className="font-medium text-foreground">Run Stress Suite</span>, or load a run from Backtest Archive.
              </p>
            </div>
          )}

          {/* Full Engine Stress Scenarios Matrix */}
          {suite?.ok && suite.scenarios.length > 0 && (
            <div className="flex flex-col gap-1.5 rounded border border-border bg-card/30 p-2.5">
              <div className="flex items-center justify-between">
                <h3 className="text-xs font-semibold">Engine Stress Scenarios</h3>
                <span className="text-[10px] text-muted-foreground">
                  Executed sequentially via OpenScript worker
                </span>
              </div>

              <div className="overflow-x-auto rounded border border-border">
                <table className="w-full text-[11px]">
                  <thead className="bg-muted/50 text-[10px] uppercase tracking-wide text-muted-foreground">
                    <tr>
                      <th className="px-2 py-1 text-left font-normal">Group</th>
                      <th className="px-2 py-1 text-left font-normal">Scenario</th>
                      <th className="px-2 py-1 text-right font-normal">Trades</th>
                      <th className="px-2 py-1 text-right font-normal">Net P&L</th>
                      <th className="px-2 py-1 text-right font-normal">Δ Base</th>
                      <th className="px-2 py-1 text-right font-normal">Max DD</th>
                      <th className="px-2 py-1 text-right font-normal">PF</th>
                      <th className="px-2 py-1 text-right font-normal">Win %</th>
                    </tr>
                  </thead>
                  <tbody className="font-mono tabular-nums">
                    {suite.scenarios.map((row: StressScenarioResult) => (
                      <tr
                        key={row.id}
                        className={cn(
                          'border-t border-border',
                          row.id === 'baseline' && 'bg-accent/25 font-medium'
                        )}
                        title={row.description}
                      >
                        <td className="px-2 py-1 font-sans text-[10px] text-muted-foreground">
                          {CATEGORY_LABELS[row.category]}
                        </td>
                        <td className="px-2 py-1 font-sans">
                          <span className="font-medium text-foreground">{row.label}</span>
                        </td>
                        {row.ok ? (
                          <>
                            <td className="px-2 py-1 text-right">{row.tradeCount}</td>
                            <td
                              className={cn(
                                'px-2 py-1 text-right font-medium',
                                row.netProfit >= 0 ? 'text-emerald-500' : 'text-destructive'
                              )}
                            >
                              {signed(row.netProfit)}
                            </td>
                            <td
                              className={cn(
                                'px-2 py-1 text-right text-muted-foreground',
                                row.deltaNetProfit > 0 && 'text-emerald-500',
                                row.deltaNetProfit < 0 && 'text-destructive'
                              )}
                            >
                              {row.id === 'baseline' ? '—' : signed(row.deltaNetProfit)}
                            </td>
                            <td className="px-2 py-1 text-right text-destructive">
                              {money(row.maxDrawdown)}
                            </td>
                            <td className="px-2 py-1 text-right">
                              {row.profitFactor !== null ? row.profitFactor.toFixed(2) : '-'}
                            </td>
                            <td className="px-2 py-1 text-right">
                              {row.winRate !== null ? `${row.winRate.toFixed(1)}%` : '-'}
                            </td>
                          </>
                        ) : (
                          <td colSpan={6} className="px-2 py-1 text-right font-sans text-destructive">
                            {row.error || 'Scenario failed'}
                          </td>
                        )}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          )}
        </div>
      )}
    </div>
  )
}
