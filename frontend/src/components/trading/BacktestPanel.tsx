/**
 * Backtesting a saved strategy, beside the chart it will trade.
 *
 * Sits on the same rail as the script editor and wears the same clothes,
 * because the two are one activity seen twice: a trader writes a strategy in
 * one panel and asks what it would have done in the other, over the instrument
 * the chart is already showing.
 *
 * **The instrument and the interval are the chart's, not this panel's.** A
 * backtest of something other than what the trader is looking at is the one
 * result they will misread, so there is no symbol box here. Changing the chart
 * changes what runs.
 *
 * **Only strategies are offered.** A study plots and places no orders, so it
 * has no trades, no equity curve and no report. Listing studies here would be
 * offering a button that can only ever answer with a refusal.
 */

import { Activity, Archive, Braces, Maximize2, Minimize2 } from 'lucide-react'
import { useCallback, useEffect, useInsertionEffect, useMemo, useRef, useState } from 'react'
import { type ArchivedBacktestDetail, backtestArchiveApi } from '@/api/backtestArchive'
import { formatPageTitle } from '@/hooks/usePageTitle'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogTitle,
} from '@/components/ui/dialog'
import { type PriceableItem, useLivePrice } from '@/hooks/useLivePrice'
import { cn } from '@/lib/utils'
import {
  type BacktestOutcome,
  MAX_BARS,
  type RunStop,
  runBacktest,
} from '@/lib/trading/backtestRun'
import {
  declaredOf,
  inputsOf,
  loadRememberInputs,
  loadSavedFile,
  loadSavedInputsFor,
  saveInputsFor,
  saveSelectedFile,
  settingsFromForm,
} from '@/lib/trading/backtestInputs'
import { chartMarkersFrom } from '@/lib/trading/backtestMarkers'
import { scriptHref } from '@/lib/trading/chartLink'
import {
  markToPrice,
  openCountOf,
  openPositionOf,
  type ReportTrade,
} from '@/lib/trading/openPosition'
import { quantityNote, quantityOf, unitsFor } from '@/lib/trading/strategyQuantity'
import { backtestLookbackDays } from '@/lib/trading/intervals'
import {
  compileSource,
  kindOf,
  listScripts,
  readScript,
  type StoredScript,
} from '@/lib/trading/openscriptFiles'
import { computeBacktestMetrics } from '@/lib/trading/backtestMetrics'
import { BacktestArchiveView } from './BacktestArchiveView'
import { BacktestMetricsTable } from './BacktestMetricsTable'
import { BacktestResultTabs } from './BacktestResultTabs'
import { BacktestStressView } from './BacktestStressView'
import { StrategyInputs } from './StrategyInputs'
import { PANEL_HEADER, PanelShell } from './panelShell'

/** The three chart facts a run is of. */
export interface RunTarget {
  symbol: string
  exchange: string
  interval: string
}

interface Props {
  apiKey: string
  /**
   * The chart this run is of, read fresh rather than held.
   *
   * A function and not three props, because the instrument, the exchange and
   * the interval are the chart's and change under this panel without it
   * re-rendering. Read at the moment Run is pressed, a backtest is always of
   * what the trader is looking at; held as props, it is of whatever the page
   * last happened to pass down.
   */
  getChartContext(): { symbol: string; exchange: string; interval: string } | null
  /**
   * Put this run's fills on the price, or clear them with an empty list.
   *
   * Answers false when there is no price series to mark, which a pane still
   * loading its history reaches, so the panel can say the chart was not marked
   * rather than leaving a reader to wonder where the arrows are.
   */
  onMarkChart?(
    markers: readonly unknown[],
    owner?: { file: string; onCleared: () => void }
  ): boolean
  /**
   * A strategy another panel wants run, or null.
   *
   * The editor's apply button hands one over rather than refusing: applying a
   * strategy to a chart means testing it over that chart's history and marking
   * what it did, which is the only thing "apply" can honestly mean for a script
   * that trades. Cleared through `onRan` so the same file can be sent twice.
   */
  /**
   * Bumped by the page when what `getChartContext` would answer has changed.
   *
   * The chart is not a value this can depend on, so this stands in for one.
   */
  chartRevision?: number
  /** Scroll the active chart to a clicked trade's timestamp (Unix seconds). */
  onNavigateTrade?(timeSec: number): void
  runFile?: string | null
  onRan?(): void
  /** Open a strategy's `.oscript` source file in the Scripts editor panel. */
  onOpenScriptSource?(file: string): void
}

/**
 * How far back a run reaches when the panel is first opened.
 *
 * **Coupled to `MAX_BARS`, which is why the number is written down here rather
 * than chosen.** A hundred and eighty days is about a hundred and twenty three
 * trading sessions, and an Indian equity session is 375 minutes, so the default
 * range at the finest interval asks for roughly forty six thousand bars. That
 * sits just under the ceiling on purpose: the panel's own default has to be a
 * range the panel will actually run, and before the ceiling was raised this
 * default was refused outright at one minute.
 *
 * Raising this without raising `MAX_BARS` puts the panel back in that state,
 * where the first thing a trader sees on opening it is a refusal.
 */
export const DEFAULT_DAYS = 180

function isoDaysAgo(days: number): string {
  const at = new Date()
  at.setDate(at.getDate() - days)
  return at.toISOString().slice(0, 10)
}

function today(): string {
  return new Date().toISOString().slice(0, 10)
}

/** Whether runs mark their trades on the chart, per browser. */
const MARKS_KEY = 'trading.panel.backtest.marks'
/** Whether edited strategy input values and strategy choice persist per browser. */
const REMEMBER_KEY = 'trading.panel.backtest.remember'
const AUTO_ARCHIVE_KEY = 'trading.panel.backtest.autoArchive'

function loadAutoArchive(): boolean {
  try {
    return window.localStorage.getItem(AUTO_ARCHIVE_KEY) !== 'off'
  } catch {
    return true
  }
}

function money(value: unknown, digits = 2): string {
  const n = Number(value)
  if (!Number.isFinite(n)) return '-'
  return n.toLocaleString(undefined, { minimumFractionDigits: digits, maximumFractionDigits: digits })
}

function percent(value: unknown): string {
  const n = Number(value)
  if (!Number.isFinite(n)) return '-'
  return `${(n * 100).toFixed(2)}%`
}

/**
 * A bar's time as the chart would label it: in the instrument's own zone.
 *
 * The zone is the one the run read its clock in. Without one, or with one this
 * browser cannot read, it is this browser's own clock, which is still a time a
 * trader can find on the chart.
 */
function barClock(time: number, zone: string | undefined): string {
  const shape: Intl.DateTimeFormatOptions = {
    day: '2-digit',
    month: 'short',
    year: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
    hourCycle: 'h23',
  }
  try {
    return new Intl.DateTimeFormat(undefined, { ...shape, timeZone: zone }).format(time)
  } catch {
    return new Intl.DateTimeFormat(undefined, shape).format(time)
  }
}

/** Where a stopped run stopped: the bar, counted as a trader counts, and its time. */
export function stoppedAt(
  stop: RunStop,
  barCount: number | undefined,
  zone: string | undefined
): string {
  if (stop.barIndex === null) return 'This run stopped part way through'
  const bar = (stop.barIndex + 1).toLocaleString()
  const of = barCount ? ` of ${barCount.toLocaleString()}` : ''
  const when = stop.barTime === null ? '' : `, ${barClock(stop.barTime, zone)}`
  return `This run stopped on bar ${bar}${of}${when}`
}

export function BacktestPanel({
  apiKey,
  getChartContext,
  onMarkChart,
  onNavigateTrade,
  chartRevision = 0,
  runFile = null,
  onRan,
  onOpenScriptSource,
}: Props) {
  const [marked, setMarked] = useState<number | null>(null)
  // Whether a run marks its trades on the chart. Remembered in this browser:
  // a trader reading the report alone turns it off once, not once per run.
  const [showMarks, setShowMarks] = useState<boolean>(() => {
    try {
      return window.localStorage.getItem(MARKS_KEY) !== 'off'
    } catch {
      return true
    }
  })
  // Closing the panel takes its marks off the chart: they are this panel's
  // report, and with the panel gone nothing on screen would explain them.
  const markChart = useRef(onMarkChart)
  // Updated after each commit, ahead of every effect, rather than during render,
  // which React may throw away before it reaches the screen.
  useInsertionEffect(() => {
    markChart.current = onMarkChart
  })
  useEffect(() => () => void markChart.current?.([]), [])

  const clearMarks = () => {
    onMarkChart?.([])
    setMarked(0)
  }

  /** Off clears the marks now; on puts this run's marks back without running again. */
  const toggleMarks = (on: boolean) => {
    setShowMarks(on)
    try {
      window.localStorage.setItem(MARKS_KEY, on ? 'on' : 'off')
    } catch {
      // Not remembered; the choice still applies now.
    }
    if (!onMarkChart) return
    if (!on) {
      clearMarks()
      return
    }
    if (outcome?.ok && file) {
      const marks = chartMarkersFrom(outcome.markers ?? [])
      setMarked(onMarkChart(marks, { file, onCleared: () => setMarked(0) }) ? marks.length : null)
    }
  }
  const [rememberInputs, setRememberInputs] = useState<boolean>(loadRememberInputs)
  const [autoArchive, setAutoArchive] = useState<boolean>(loadAutoArchive)
  const [poppedOut, setPoppedOut] = useState(false)
  const [popoutTab, setPopoutTab] = useState<'current' | 'stress' | 'archive'>('current')
  const [archiveStressRun, setArchiveStressRun] = useState<ArchivedBacktestDetail | null>(null)
  const [archivedState, setArchivedState] = useState<'none' | 'saved' | 'dedup'>('none')
  const [archiveRevision, setArchiveRevision] = useState(0)
  /** What the trader typed into an input box, by key. Only what they changed. */
  const [edited, setEdited] = useState<Record<string, string>>({})
  /**
   * Whether the settings section is open.
   *
   * It opens itself for a script that declares inputs, because a collapsed
   * section is indistinguishable from a strategy that has no parameters, and a
   * trader looking for the ones they wrote finds neither them nor a reason.
   * `controlsAreTheirs` records a trader closing it by hand, after which it
   * stays as they left it.
   */
  const [showControls, setShowControls] = useState(false)
  const [controlsAreTheirs, setControlsAreTheirs] = useState(false)
  // Only for the header. The run reads its own, fresh, at the moment it starts.
  const [target, setTarget] = useState<RunTarget | null>(null)
  const [scripts, setScripts] = useState<StoredScript[]>([])
  const [file, setFile] = useState<string>('')
  const [from, setFrom] = useState(() => isoDaysAgo(DEFAULT_DAYS))
  const [to, setTo] = useState(() => today())
  /**
   * Whether the trader has set the dates themselves.
   *
   * Once they have, the range stops following the interval. Somebody who typed
   * a range meant it, and rewriting it underneath them on the next timeframe
   * change would be this panel overruling a decision they made on purpose.
   */
  const [datesAreTheirs, setDatesAreTheirs] = useState(false)
  const [running, setRunning] = useState(false)
  const [outcome, setOutcome] = useState<BacktestOutcome | null>(null)
  const inflight = useRef<AbortController | null>(null)
  /** The strategy and instrument the automatic run last covered. See below. */
  const ranAutomatically = useRef('')

  // Only strategies, which means reading each script to ask what it declares
  // itself to be. The list is small and this happens once per panel open.
  useEffect(() => {
    let live = true
    const controller = new AbortController()

    void (async () => {
      try {
        const found = await listScripts(controller.signal)
        const strategies: StoredScript[] = []
        for (const one of found) {
          const source = await readScript(one.file, controller.signal)
          if ((await kindOf(source)) === 'strategy') strategies.push(one)
        }
        if (!live) return
        setScripts(strategies)
        const remembered = loadRememberInputs() ? loadSavedFile() : ''
        const initial =
          (remembered && strategies.some((s) => s.file === remembered) ? remembered : '') ||
          (strategies[0]?.file ?? '')
        setFile((held) => {
          const chosen = held || initial
          if (!held && chosen && loadRememberInputs()) {
            setEdited(loadSavedInputsFor(chosen))
          }
          return chosen
        })
      } catch {
        if (live) setScripts([])
      }
    })()

    return () => {
      live = false
      controller.abort()
    }
  }, [])

  // **The chart is not a React value, so the page says when it has changed.**
  // It is a library holding its own state and there is nothing here to depend
  // on, which is why this used to be read on a one second timer: a question
  // asked constantly and answered differently a few times a day.
  //
  // `chartRevision` is bumped by the page when the focused pane, its instrument
  // or its timeframe changes, which is the whole of what this reads. The run
  // does not rely on any of it: it reads its own, fresh, at the moment it
  // starts.
  // biome-ignore lint/correctness/useExhaustiveDependencies: the revision is the signal to re-read, not a value read here
  useEffect(() => {
    const now = getChartContext()
    setTarget((held) =>
      now &&
      (held?.symbol !== now.symbol ||
        held?.exchange !== now.exchange ||
        held?.interval !== now.interval)
        ? { symbol: now.symbol, exchange: now.exchange, interval: now.interval }
        : now
          ? held
          : null
    )
  }, [getChartContext, chartRevision])

  useEffect(() => () => inflight.current?.abort(), [])

  // -- the range follows the timeframe --------------------------------------
  //
  // **A range that is right for one interval is wrong for another.** Two months
  // of one minute bars is forty sessions of trading; two months of daily bars is
  // forty bars, which answers nothing. So the default reaches back by interval
  // rather than by a single number: months on an intraday frame, years on a
  // daily one. `backtestLookbackDays` holds the rule and the bar counts it rests
  // on.
  //
  // It is also what keeps an ordinary run cheap. A run starts on its own
  // whenever the instrument or the interval changes, so the default range is
  // paid on every symbol switch: a year of one minute bars would be tens of
  // megabytes fetched and seconds of folding, each time.
  //
  // Only while the dates are still this panel's. See `datesAreTheirs`.
  const interval = target?.interval ?? ''
  useEffect(() => {
    if (!interval || datesAreTheirs) return
    setFrom(isoDaysAgo(backtestLookbackDays(interval)))
    setTo(today())
  }, [interval, datesAreTheirs])

  // A file handed over from another panel: select it. The run follows from the
  // selection, below, rather than being started here as well, because two paths
  // that both start a run are two paths that both start the same run.
  //
  // Kept as an effect on the prop rather than a method, because the panel may
  // not be mounted at the moment the button is pressed and the request has to
  // survive until it is.
  //
  // The request is `runFile` and only `runFile`: `onRan` is rebuilt by its
  // owner, and listing it would re-select the handed-over strategy over a
  // choice the trader had since made.
  // biome-ignore lint/correctness/useExhaustiveDependencies: runFile is the request; the rest would re-fire it
  useEffect(() => {
    if (!runFile) return
    setFile(runFile)
    if (rememberInputs) {
      saveSelectedFile(runFile)
      setEdited(loadSavedInputsFor(runFile))
    } else {
      setEdited({})
    }
    // Handing over the strategy already selected must still run it: that press
    // is a trader asking for this strategy on this chart, and answering it with
    // nothing because the name matched reads as the button being broken.
    ranAutomatically.current = ''
    onRan?.()
    // react-doctor-disable-next-line react-doctor/exhaustive-deps -- runFile is the request; onRan is rebuilt by its owner and listing it would re-select the handed-over strategy over the trader's later choice
  }, [runFile])

  // Read off the last run's program: what this script takes as inputs, and what
  // it declares about itself. Both are the program's own, so nothing here is a
  // second opinion about a default or a capital.
  // -- the controls, which exist before the first run ----------------------
  //
  // **Read by compiling the chosen script, not by waiting for a report.** These
  // all used to come off the last run's program, so a strategy that had not run
  // yet had no controls at all: the trader picked it, saw an empty panel, and
  // had nothing to change. Worse, a run refused for any reason left the panel
  // permanently bare, which is what a ceiling that was too low did.
  //
  // The run's own program still wins once there is one. It is the program that
  // actually produced the figures on screen, so the settings shown beside them
  // are the settings they were computed under.
  const [chosen, setChosen] = useState<unknown>(null)

  useEffect(() => {
    if (!file) {
      setChosen(null)
      return
    }
    let live = true
    void (async () => {
      try {
        const source = await readScript(file)
        const built = await compileSource(file, source)
        if (!live) return
        setChosen(built.ok && built.program !== undefined ? JSON.parse(built.program) : null)
      } catch {
        // A script that will not compile has no controls to offer, which the
        // run itself reports properly when it is pressed.
        if (live) setChosen(null)
      }
    })()
    return () => {
      live = false
    }
  }, [file])

  const shown = outcome?.program ?? chosen
  const declaredInputs = useMemo(() => inputsOf(shown), [shown])

  useEffect(() => {
    if (controlsAreTheirs) return
    setShowControls(declaredInputs.length > 0)
  }, [declaredInputs, controlsAreTheirs])

  const declarations = useMemo(() => inputsOf(shown), [shown])
  const declared = useMemo(() => declaredOf(shown), [shown])
  const submittedInputs = useMemo(
    () => settingsFromForm(declarations, edited),
    [declarations, edited]
  )

  // Where the order size comes from, which the language decides and this only
  // reports. See `strategyQuantity.ts`: what the script states, runs.
  const quantity = useMemo(() => quantityOf(shown), [shown])
  const sending = useMemo(() => unitsFor(quantity, edited), [quantity, edited])

  // -- the position the strategy is still in --------------------------------
  //
  // A strategy applied to the chart draws and does not trade, so the question
  // in front of a trader watching one is where it would have them right now.
  // The run already answers it: the trade it never closed. What is added here
  // is the price, which the report cannot know because it ended at the last
  // bar and the instrument has gone on trading since.
  const trades = outcome?.trades as readonly ReportTrade[] | undefined
  const holding = useMemo(() => openPositionOf(trades), [trades])
  const alsoOpen = useMemo(() => Math.max(0, openCountOf(trades) - 1), [trades])

  // The platform's own live price and not a second feed. It already holds the
  // socket, decides when a tick has gone stale, falls back to quotes when the
  // socket is not there and stops work while the tab is hidden. All that is
  // wanted from it is the last price of the instrument this position is in.
  const watching = useMemo<PriceableItem[]>(
    () => (holding && target ? [{ symbol: target.symbol, exchange: target.exchange }] : []),
    [holding, target]
  )
  const { data: quoted, isLive } = useLivePrice(watching, { enabled: watching.length > 0 })
  const livePrice = quoted[0]?.ltp ?? null

  // Valued only against a price that actually arrived. Falling back to the
  // entry would show a profit of exactly zero, which reads as a position that
  // has not moved rather than as one nobody has priced.
  const valued = useMemo(
    () =>
      holding === null || livePrice === null
        ? null
        : markToPrice(holding, livePrice, outcome?.contract?.pointValue ?? 1),
    [holding, livePrice, outcome?.contract?.pointValue]
  )

  const runNamed = useCallback(
    async (
      which: string,
      triggerSource: 'manual' | 'auto' = 'manual',
      overrideEdited?: Record<string, string>
    ) => {
    const chart = getChartContext()
    if (!which || !chart) return

    inflight.current?.abort()
    const controller = new AbortController()
    inflight.current = controller

    setRunning(true)
    setOutcome(null)
    setArchivedState('none')
    try {
      const source = await readScript(which, controller.signal)
      const submittedInputs = settingsFromForm(declarations, overrideEdited ?? edited)
      const result = await runBacktest({
        file: which,
        source,
        symbol: chart.symbol,
        exchange: chart.exchange,
        interval: chart.interval,
        startDate: from,
        endDate: to,
        apiKey,
        inputs: submittedInputs,
        signal: controller.signal,
      })
      if (controller.signal.aborted) return
      setOutcome(result)

      if (result.ok && result.summary && autoArchive) {
        const resultDeclared = declaredOf(result.program)
        const metaName = (result.program as { meta?: { strategy?: { title?: string } } })?.meta
          ?.strategy?.title
        void backtestArchiveApi
          .saveRun({
            strategyFile: which,
            strategyName: typeof metaName === 'string' && metaName ? metaName : which,
            symbol: chart.symbol,
            exchange: chart.exchange,
            interval: chart.interval,
            startDate: from,
            endDate: to,
            currency: result.contract?.currency ?? 'INR',
            barCount: result.barCount ?? 0,
            ranMs: result.ranMs ?? 0,
            triggerSource,
            summary: result.summary,
            inputs: submittedInputs,
            declared: (resultDeclared ?? {}) as Record<string, unknown>,
            contract: (result.contract ?? {}) as unknown as Record<string, unknown>,
            instrument: (result.instrument ?? {}) as unknown as Record<string, unknown>,
            trades: result.trades ?? [],
            equity: result.equity ?? [],
          })
          .then((saved) => {
            if (!controller.signal.aborted) {
              setArchivedState(saved?.deduplicated ? 'dedup' : 'saved')
              setArchiveRevision((n) => n + 1)
            }
          })
          .catch(() => {
            // Archiving failure must never interrupt chart backtesting.
          })
      }

      // The fills go on the price as soon as they exist. A previous run's marks
      // are replaced rather than added to, and a run that produced none clears
      // them, so what is on the chart is always this run and only this run.
      if (onMarkChart) {
        if (showMarks) {
          const marks = result.ok ? chartMarkersFrom(result.markers ?? []) : []
          // Tied to the strategy, so removing it from the chart takes these
          // marks down with it, and the count beside the button stops.
          const owner = { file: which, onCleared: () => setMarked(0) }
          setMarked(onMarkChart(marks, owner) ? marks.length : null)
        } else {
          onMarkChart([])
          setMarked(0)
        }
      }
    } catch {
      if (!controller.signal.aborted) {
        setOutcome({ ok: false, problem: 'The script could not be read.' })
      }
    } finally {
      if (!controller.signal.aborted) setRunning(false)
    }
    },
    [apiKey, autoArchive, declarations, edited, from, getChartContext, onMarkChart, showMarks, to]
  )

  const run = useCallback(() => runNamed(file, 'manual'), [file, runNamed])

  // -- the automatic run ----------------------------------------------------
  //
  // **Three things start a run on their own: choosing a strategy, changing the
  // instrument, changing the interval.** Those are the three that change what a
  // run is *of*, so the report on screen would otherwise describe something the
  // chart is no longer showing, which is the one failure here a trader cannot
  // see: the figures are real, they are just about a different instrument.
  //
  // **Nothing else does, and that is deliberate.** A date box and an input box
  // are edits somebody makes several of before they mean any of them, and
  // re-running per keystroke would freeze the workspace answering questions
  // nobody asked, over a range half-typed. Those changes wait for the button.
  //
  // `runNamed` is rebuilt whenever a date or an input changes, so it cannot be a
  // dependency here: listing it would make every keystroke a trigger and undo
  // the paragraph above. It is read through a ref that is kept current by the
  // effect above this one, which runs first because effects run in the order
  // they are declared.
  const latestRun = useRef(runNamed)
  useEffect(() => {
    latestRun.current = runNamed
  }, [runNamed])

  // One string for the three things, so a chart poll that answered the same
  // instrument does not count as a change. The separator is a pipe because a
  // script name, an instrument, an exchange and an interval are each letters,
  // digits and a few punctuation marks that do not include one, so no two
  // different triples can spell the same key. `target` is already only rebuilt
  // when one of them differs, and this is the second guard: a run in flight
  // that was started for exactly this must not be started again beside itself.
  const automatic =
    file && target ? `${file}|${target.symbol}|${target.exchange}|${target.interval}` : ''

  useEffect(() => {
    if (!automatic || ranAutomatically.current === automatic) return
    ranAutomatically.current = automatic
    void latestRun.current(file, 'auto')
    // `file` is part of `automatic`, so listing it adds no trigger of its own.
  }, [automatic, file])

  const summary = outcome?.summary
  const ready = Boolean(file && target) && !running

  useEffect(() => {
    if (!poppedOut) return
    const prev = document.title
    const symPart = target ? `${target.symbol} (${target.interval})` : ''
    const tabName =
      popoutTab === 'stress'
        ? symPart
          ? `Stress Test · ${symPart}`
          : 'Stress Test'
        : popoutTab === 'archive'
          ? 'Backtest Archive'
          : symPart
            ? `Backtest · ${symPart}`
            : 'Backtest Workspace'
    document.title = formatPageTitle(tabName)
    return () => {
      document.title = prev
    }
  }, [poppedOut, popoutTab, target])

  const handleOpenScriptSource = useCallback(
    (scriptFile: string) => {
      if (!scriptFile) return
      if (onOpenScriptSource) {
        setPoppedOut(false)
        onOpenScriptSource(scriptFile)
        return
      }
      window.location.assign(scriptHref(scriptFile, target))
    },
    [onOpenScriptSource, target]
  )

  const controlsSection = (
    <>
      <div className="flex flex-col gap-1">
        <span className="text-[10px] uppercase tracking-wide text-muted-foreground">Strategy</span>
        <div className="flex items-center gap-1">
          <select
            className="h-8 min-w-0 flex-1 rounded border border-border bg-background px-2 text-xs"
            value={file}
            onChange={(e) => {
              const next = e.target.value
              setFile(next)
              // Load the next script's saved overrides (or clear when persistence is off)
              // so one script's inputs never leak into another.
              if (rememberInputs) {
                saveSelectedFile(next)
                setEdited(loadSavedInputsFor(next))
              } else {
                setEdited({})
              }
            }}
            disabled={scripts.length === 0}
          >
            {scripts.length === 0 && <option value="">No strategies saved</option>}
            {scripts.map((one) => (
              <option key={one.file} value={one.file}>
                {one.file}
              </option>
            ))}
          </select>
          <button
            type="button"
            disabled={!file}
            onClick={() => handleOpenScriptSource(file)}
            className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded border border-border text-muted-foreground hover:bg-accent hover:text-foreground disabled:opacity-40"
            title="Open strategy source code in editor"
            aria-label="Open strategy source code"
          >
            <Braces className="h-3.5 w-3.5" />
          </button>
        </div>
      </div>

      <div className="grid grid-cols-2 gap-2">
        <label className="flex flex-col gap-1">
          <span className="text-[10px] uppercase tracking-wide text-muted-foreground">From</span>
          <input
            type="date"
            className="h-8 rounded border border-border bg-background px-2 text-xs"
            value={from}
            max={to}
            onChange={(e) => {
              setDatesAreTheirs(true)
              setFrom(e.target.value)
            }}
          />
        </label>
        <label className="flex flex-col gap-1">
          <span className="text-[10px] uppercase tracking-wide text-muted-foreground">To</span>
          <input
            type="date"
            className="h-8 rounded border border-border bg-background px-2 text-xs"
            value={to}
            min={from}
            onChange={(e) => {
              setDatesAreTheirs(true)
              setTo(e.target.value)
            }}
          />
        </label>
      </div>

      <button
        type="button"
        className="h-8 rounded border border-border bg-accent/40 text-xs font-medium hover:bg-accent disabled:opacity-50"
        onClick={() => void run()}
        disabled={!ready}
      >
        {running ? 'Running' : 'Run backtest'}
      </button>

      {onMarkChart && (
        <div className="flex items-center gap-2 text-[11px]">
          <label className="flex cursor-pointer items-center gap-1.5 text-muted-foreground">
            <input
              type="checkbox"
              className="h-3.5 w-3.5 accent-primary"
              checked={showMarks}
              onChange={(event) => toggleMarks(event.target.checked)}
            />
            Show trades on chart
          </label>
          {marked !== null && marked > 0 && (
            <button
              type="button"
              className="ml-auto rounded border border-border px-2 py-0.5 hover:bg-accent"
              onClick={clearMarks}
            >
              Clear marks ({marked})
            </button>
          )}
        </div>
      )}
    </>
  )

  const metrics = useMemo(
    () =>
      summary
        ? computeBacktestMetrics({
            summary,
            analysis: outcome?.analysis,
            trades: outcome?.trades,
            equity: outcome?.equity,
            timeZone: outcome?.instrument?.timezone,
          })
        : null,
    [summary, outcome]
  )

  const summaryGridSection = metrics ? <BacktestMetricsTable metrics={metrics} /> : null

  const resultsTabsSection =
    summary && outcome ? (
      <BacktestResultTabs
        outcome={outcome}
        money={money}
        onSelectTrade={onNavigateTrade}
        title={target ? `${target.symbol} · ${file}` : file}
        subtitle={target ? `${target.exchange} · ${target.interval} · ${from} → ${to}` : undefined}
        exportContext={{ file, target, from, to, inputs: submittedInputs }}
      />
    ) : null

  const settingsSection =
    file !== '' && (declarations.length > 0 || declared) ? (
      <div className="rounded border border-border">
        <button
          type="button"
          className="flex h-7 w-full items-center px-2 text-[10px] uppercase tracking-wide text-muted-foreground hover:bg-accent/50"
          onClick={() => {
            setControlsAreTheirs(true)
            setShowControls((open) => !open)
          }}
          aria-expanded={showControls}
        >
          Settings
          <span className="ml-auto">{showControls ? 'hide' : 'show'}</span>
        </button>

        {showControls && (
          <div className="flex flex-col gap-2 border-t border-border p-2">
            <div className="flex flex-wrap items-center justify-between gap-2 text-[10px]">
              <label className="flex cursor-pointer items-center gap-1.5 text-muted-foreground">
                <input
                  type="checkbox"
                  className="h-3.5 w-3.5 accent-primary"
                  checked={autoArchive}
                  onChange={(e) => {
                    const on = e.target.checked
                    setAutoArchive(on)
                    try {
                      window.localStorage.setItem(AUTO_ARCHIVE_KEY, on ? 'on' : 'off')
                    } catch {
                      // Preference still applies for this session.
                    }
                  }}
                />
                Auto-save runs to archive
              </label>
            </div>
            {declarations.length === 0 ? (
              <p className="text-[10px] leading-relaxed text-muted-foreground">
                This script declares no settings, so there is nothing to change here. Its
                numbers are written into it: to make one adjustable, give it a name with
                input(), as in length = input(9, "Fast length", min = 1).
              </p>
            ) : (
              <>
                <div className="flex items-center justify-between gap-2 text-[10px]">
                  <label className="flex cursor-pointer items-center gap-1.5 text-muted-foreground">
                    <input
                      type="checkbox"
                      className="h-3.5 w-3.5 accent-primary"
                      checked={rememberInputs}
                      onChange={(e) => {
                        const on = e.target.checked
                        setRememberInputs(on)
                        try {
                          window.localStorage.setItem(REMEMBER_KEY, on ? 'on' : 'off')
                        } catch {
                          // Preference still applies for this session.
                        }
                        if (on && file) {
                          saveSelectedFile(file)
                          saveInputsFor(file, edited)
                        }
                      }}
                    />
                    Save last settings
                  </label>
                  {Object.keys(edited).length > 0 && (
                    <button
                      type="button"
                      className="rounded border border-border px-1.5 py-0.5 text-muted-foreground hover:bg-accent hover:text-foreground"
                      onClick={() => {
                        setEdited({})
                        saveInputsFor(file, {})
                      }}
                    >
                      Reset defaults
                    </button>
                  )}
                </div>
                <StrategyInputs
                  declarations={declarations}
                  edited={edited}
                  onChange={(key, value) =>
                    setEdited((held) => {
                      const next = { ...held, [key]: value }
                      if (rememberInputs && file) saveInputsFor(file, next)
                      return next
                    })
                  }
                  note="A box left empty uses the script's own default. Run again to apply a change. These are for testing on this chart only and never reach a strategy that is running live: set those under Strategies."
                />
              </>
            )}

            {declared && (
              <div className="flex flex-col gap-1">
                <span className="text-[10px] uppercase tracking-wide text-muted-foreground">
                  Declared by the script
                </span>
                <dl className="grid grid-cols-2 gap-x-2 gap-y-0.5 font-mono text-[10px] text-muted-foreground">
                  <dt>Capital</dt>
                  <dd className="text-right">
                    {declared.capital.toLocaleString()} {declared.currency}
                  </dd>
                  <dt>Order size</dt>
                  <dd className="text-right">
                    {sending === null ? `${declared.qty} ${declared.qtyType}` : `${sending} ${declared.qtyType}`}
                    {quantity.kind === 'input' && ' (yours)'}
                  </dd>
                  <dt>Pyramiding</dt>
                  <dd className="text-right">{declared.pyramiding}</dd>
                  <dt>Commission</dt>
                  <dd className="text-right">
                    {declared.commission} {declared.commissionType}
                  </dd>
                  <dt>Slippage</dt>
                  <dd className="text-right">{declared.slippage} ticks</dd>
                  <dt>Fills on</dt>
                  <dd className="text-right">{declared.fillOn}</dd>
                </dl>
                <p className="text-[10px] leading-relaxed text-muted-foreground">
                  These are the script's own, set in its `strategy()` line, and are shown
                  rather than offered: a commission supplied here beside a declared one
                  describes the same money twice and is refused before the first bar. Edit
                  the script to change them.
                </p>
              </div>
            )}
          </div>
        )}
      </div>
    ) : null

  const noticesSection = (
    <>
      {summary && (
        <>
          <p className="text-[10px] text-muted-foreground">
            {marked !== null && marked > 0
              ? `${marked} fills marked on the chart. `
              : marked === null && onMarkChart
                ? 'The chart has no price series to mark yet. '
                : ''}
            {outcome?.barCount?.toLocaleString()} bars, {Math.round(outcome?.ranMs ?? 0)}ms
            {outcome?.contract?.usedFallback
              ? '. This instrument has no stored tick or lot size, so the run used a tick of ' +
                `${outcome.contract.tickSize} and a lot of ${outcome.contract.lotSize}. Every figure in money rests on those.`
              : `. Tick ${outcome?.contract?.tickSize}, lot ${outcome?.contract?.lotSize}.`}
            {outcome?.instrument && !outcome.instrument.session
              ? ' No trading hours were available for this instrument, so everything the script reads from its session was empty in this run.'
              : ''}
          </p>

          {Number(summary.openTradeCount) > 0 && (
            <p className="text-[10px] text-muted-foreground">
              {String(summary.openTradeCount)} trade(s) were still open at the last bar. Their
              charges are counted and their profit is not, because it has not been realised.
            </p>
          )}
        </>
      )}

      {!target && (
        <p className="text-[11px] text-muted-foreground">
          Open a chart first. A run is of the instrument and interval on the chart beside it.
        </p>
      )}

      {outcome?.problem && (
        <p className="rounded border border-destructive/40 px-2 py-1.5 text-[11px] text-destructive">
          {outcome.problem}
        </p>
      )}

      {outcome?.diagnostics && outcome.diagnostics.length > 0 && (
        <div className="flex flex-col gap-1 rounded border border-destructive/40 p-2">
          <span className="text-[11px] font-medium text-destructive">
            This script does not compile
          </span>
          {outcome.diagnostics.slice(0, 5).map((d) => (
            <span key={`${d.code}-${d.line}-${d.column}`} className="font-mono text-[10px] text-muted-foreground">
              {d.line}:{d.column} {d.code} {d.message}
            </span>
          ))}
        </div>
      )}

      {outcome?.stopped && (
        <div className="flex flex-col gap-1 rounded border border-destructive/40 p-2">
          <span className="text-[11px] font-medium text-destructive">
            {stoppedAt(outcome.stopped, outcome.barCount, outcome.instrument?.timezone)}
          </span>
          {outcome.stopped.title && (
            <span className="text-[11px] leading-relaxed">
              {outcome.stopped.title}.{outcome.stopped.fix ? ` ${outcome.stopped.fix}` : ''}
            </span>
          )}
          <span className="font-mono text-[10px] text-muted-foreground">
            {outcome.stopped.line}:{outcome.stopped.column} {outcome.stopped.code}
          </span>
          <span className="text-[10px] leading-relaxed text-muted-foreground">
            The figures below are of the run up to that bar. Correct the script and run it again
            to test the whole range.
          </span>
        </div>
      )}

      {quantity.kind !== 'unknown' && (
        <p className="rounded border border-border px-2 py-1.5 text-[10px] leading-relaxed text-muted-foreground">
          <span className="font-medium text-foreground">
            Order size {sending === null ? '' : sending}
          </span>
          {' - '}
          {quantityNote(quantity)}
        </p>
      )}

      {holding && (
        <div className="flex flex-col gap-1 rounded border border-border p-2">
          <div className="flex items-baseline gap-1.5">
            <span className="text-[10px] uppercase tracking-wide text-muted-foreground">
              Position now
            </span>
            <span
              className={cn(
                'ml-auto text-[9px] uppercase tracking-wide',
                isLive && livePrice !== null ? 'text-emerald-500' : 'text-muted-foreground'
              )}
            >
              {livePrice === null ? 'No price yet' : isLive ? 'Live' : 'Last known'}
            </span>
          </div>

          <div className="flex items-baseline gap-2 font-mono text-[12px] tabular-nums">
            <span className={holding.side === 'short' ? 'text-destructive' : 'text-emerald-500'}>
              {holding.side === 'short' ? 'Short' : 'Long'} {holding.units}
            </span>
            <span className="text-muted-foreground">at {holding.entryPrice.toFixed(2)}</span>
            {valued && (
              <span
                className={cn(
                  'ml-auto',
                  valued.profit >= 0 ? 'text-emerald-500' : 'text-destructive'
                )}
              >
                {money(valued.profit)}
                {valued.profitPercent !== null && ` (${percent(valued.profitPercent)})`}
              </span>
            )}
          </div>

          <p className="text-[10px] leading-relaxed text-muted-foreground">
            {valued
              ? `Marked at ${valued.price.toFixed(2)}. `
              : 'No price has arrived for this instrument yet, so it is not valued. '}
            {alsoOpen > 0 && `${alsoOpen} more open ${alsoOpen === 1 ? 'trade' : 'trades'}. `}
            This strategy is on the chart, which draws and does not trade. Nothing is held at
            your broker because of it. Add it under Strategies to trade it.
          </p>
        </div>
      )}
    </>
  )

  return (
    <>
      <PanelShell
        id="trading-backtest-panel"
        label="Backtest"
        storageKey="trading.panel.backtest.width"
        defaultWidth={400}
        minWidth={320}
      >
        <div className={PANEL_HEADER}>
          <span className="text-xs font-medium">Backtest</span>
          {archivedState !== 'none' && (
            <span className="rounded bg-emerald-500/15 px-1.5 py-0.5 text-[9px] font-medium text-emerald-500">
              {archivedState === 'dedup' ? 'Archived' : 'Saved'}
            </span>
          )}
          <span className="ml-auto truncate font-mono text-[11px] text-muted-foreground">
            {target ? `${target.symbol} ${target.interval}` : 'No chart'}
          </span>
          <button
            type="button"
            onClick={() => {
              setPopoutTab('stress')
              setPoppedOut(true)
            }}
            className="inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-[10px] font-medium text-muted-foreground hover:bg-accent hover:text-foreground"
            title="Open stress testing"
            aria-label="Open stress testing"
          >
            <Activity className="h-3.5 w-3.5" />
            <span>Stress</span>
          </button>
          <button
            type="button"
            onClick={() => {
              setPopoutTab('archive')
              setPoppedOut(true)
            }}
            className="rounded p-1 text-muted-foreground hover:bg-accent hover:text-foreground"
            title="Open backtest archive"
            aria-label="Open backtest archive"
          >
            <Archive className="h-3.5 w-3.5" />
          </button>
          <button
            type="button"
            onClick={() => {
              setPopoutTab('current')
              setPoppedOut(true)
            }}
            className="rounded p-1 text-muted-foreground hover:bg-accent hover:text-foreground"
            title="Pop out backtest panel"
            aria-label="Pop out backtest panel"
          >
            <Maximize2 className="h-3.5 w-3.5" />
          </button>
        </div>

        {poppedOut ? (
          <div className="flex flex-1 flex-col items-center justify-center gap-2 p-4 text-center text-xs text-muted-foreground">
            <p>Backtest panel is open in a detached window.</p>
            <button
              type="button"
              onClick={() => setPoppedOut(false)}
              className="inline-flex items-center gap-1.5 rounded border border-border bg-accent/50 px-3 py-1.5 text-xs font-medium text-foreground hover:bg-accent"
            >
              <Minimize2 className="h-3.5 w-3.5" />
              Dock back to side panel
            </button>
          </div>
        ) : (
          <div className="flex min-h-0 flex-1 flex-col gap-2 overflow-y-auto p-2">
            {controlsSection}
            {summaryGridSection}
            {resultsTabsSection}
            {noticesSection}
            {settingsSection}
            <p className="mt-auto text-[10px] leading-relaxed text-muted-foreground">
              A run covers up to {MAX_BARS.toLocaleString()} bars and happens here in the browser, on
              the same engine the platform runs a strategy with. Nothing is sent to a broker.
            </p>
          </div>
        )}
      </PanelShell>

      {poppedOut && (
        <Dialog open={poppedOut} onOpenChange={setPoppedOut}>
          <DialogContent
            showCloseButton={false}
            className="flex h-[92vh] w-[97vw] max-w-7xl flex-col gap-0 overflow-hidden p-0 sm:max-w-7xl"
          >
            <div className="flex shrink-0 flex-wrap items-center gap-2 border-b border-border bg-muted/40 px-3 py-1.5">
              <div>
                <DialogTitle className="text-xs font-semibold leading-tight">
                  Backtest Workspace
                  {target ? ` · ${target.symbol} (${target.interval})` : ''}
                </DialogTitle>
                <DialogDescription className="sr-only">
                  Inspect the active run, run stress tests, pop out trades, or filter the backtest
                  archive.
                </DialogDescription>
              </div>

              <div className="ml-2 flex items-center gap-0.5 rounded border border-border bg-background p-0.5">
                <button
                  type="button"
                  onClick={() => setPopoutTab('current')}
                  className={cn(
                    'h-6 rounded px-2 text-[11px] transition-colors',
                    popoutTab === 'current'
                      ? 'bg-accent font-medium text-foreground'
                      : 'text-muted-foreground hover:text-foreground'
                  )}
                >
                  Current Backtest
                </button>
                <button
                  type="button"
                  onClick={() => setPopoutTab('stress')}
                  className={cn(
                    'inline-flex h-6 items-center gap-1 rounded px-2 text-[11px] transition-colors',
                    popoutTab === 'stress'
                      ? 'bg-accent font-medium text-foreground'
                      : 'text-muted-foreground hover:text-foreground'
                  )}
                >
                  <Activity className="h-3 w-3" />
                  Stress Test
                </button>
                <button
                  type="button"
                  onClick={() => setPopoutTab('archive')}
                  className={cn(
                    'inline-flex h-6 items-center gap-1 rounded px-2 text-[11px] transition-colors',
                    popoutTab === 'archive'
                      ? 'bg-accent font-medium text-foreground'
                      : 'text-muted-foreground hover:text-foreground'
                  )}
                >
                  <Archive className="h-3 w-3" />
                  Backtest Archive
                </button>
              </div>

              <div className="ml-auto flex items-center gap-1.5">
                <a
                  href="/stress-test"
                  target="_blank"
                  rel="noreferrer"
                  className="inline-flex h-6 items-center gap-1 rounded border border-border px-2 text-[11px] text-muted-foreground hover:bg-accent hover:text-foreground"
                >
                  Open Stress Lab ↗
                </a>
                <a
                  href="/backtest-archive"
                  target="_blank"
                  rel="noreferrer"
                  className="inline-flex h-6 items-center gap-1 rounded border border-border px-2 text-[11px] text-muted-foreground hover:bg-accent hover:text-foreground"
                >
                  Open Archive ↗
                </a>
                <button
                  type="button"
                  onClick={() => setPoppedOut(false)}
                  className="inline-flex h-6 items-center gap-1 rounded border border-border bg-accent/50 px-2 text-[11px] font-medium hover:bg-accent"
                >
                  <Minimize2 className="h-3 w-3" />
                  Dock
                </button>
              </div>
            </div>

            <div className="min-h-0 flex-1 overflow-hidden p-2.5">
              {popoutTab === 'current' ? (
                <div className="grid h-full min-h-0 grid-cols-1 gap-2.5 lg:grid-cols-12">
                  <div className="flex min-h-0 flex-col gap-1.5 overflow-y-auto pr-1 lg:col-span-4">
                    {controlsSection}
                    {summaryGridSection}
                    {settingsSection}
                    {noticesSection}
                  </div>
                  <div className="flex min-h-0 flex-col gap-2 overflow-y-auto rounded border border-border bg-card/30 p-2.5 lg:col-span-8">
                    {resultsTabsSection ?? (
                      <div className="flex flex-1 items-center justify-center text-xs text-muted-foreground">
                        Run a backtest to view its equity curve, drawdown, and trades table.
                      </div>
                    )}
                  </div>
                </div>
              ) : popoutTab === 'stress' ? (
                <BacktestStressView
                  file={file}
                  target={target}
                  from={from}
                  to={to}
                  apiKey={apiKey}
                  declarations={declarations}
                  edited={edited}
                  inputs={submittedInputs}
                  capital={declared?.capital && declared.capital > 0 ? declared.capital : 100000}
                  outcome={outcome}
                  runningBacktest={running}
                  seededRun={archiveStressRun}
                  onOpenScriptSource={handleOpenScriptSource}
                  onApplyInputs={(patch, runNow, openChart, context) => {
                    const nextFile = context?.file || file
                    const nextFrom = context?.from || from
                    const nextTo = context?.to || to
                    const nextEdited = context?.edited ?? { ...edited, ...patch }
                    if (context?.file && context.file !== file) {
                      setFile(context.file)
                      if (rememberInputs) saveSelectedFile(context.file)
                    }
                    if (context?.from && context.from !== from) {
                      setFrom(context.from)
                      setDatesAreTheirs(true)
                    }
                    if (context?.to && context.to !== to) {
                      setTo(context.to)
                      setDatesAreTheirs(true)
                    }
                    setEdited(nextEdited)
                    if (rememberInputs && nextFile) saveInputsFor(nextFile, nextEdited)
                    if (openChart) {
                      setShowMarks(true)
                      const sameTarget =
                        context?.target &&
                        target &&
                        context.target.symbol === target.symbol &&
                        context.target.exchange === target.exchange &&
                        context.target.interval === target.interval
                      if (context?.target && !sameTarget) {
                        const qs = new URLSearchParams({
                          symbol: context.target.symbol,
                          exchange: context.target.exchange,
                          interval: context.target.interval,
                          openPanel: 'backtest',
                          btFile: nextFile,
                          btFrom: nextFrom,
                          btTo: nextTo,
                          btInputs: JSON.stringify(nextEdited),
                        })
                        window.open(`/trading?${qs.toString()}`, '_blank', 'noopener,noreferrer')
                        return
                      }
                      setPoppedOut(false)
                    } else {
                      setPopoutTab('current')
                    }
                    if (runNow && nextFile) void runNamed(nextFile, 'manual', nextEdited)
                  }}
                />
              ) : (
                <div className="flex h-full min-h-0 flex-col">
                  <BacktestArchiveView
                    compact
                    refreshSignal={archiveRevision}
                    onSelectTrade={onNavigateTrade}
                    onOpenScriptSource={handleOpenScriptSource}
                    onOpenStressTest={(run) => {
                      setArchiveStressRun(run)
                      setPopoutTab('stress')
                    }}
                  />
                </div>
              )}
            </div>
          </DialogContent>
        </Dialog>
      )}
    </>
  )
}
