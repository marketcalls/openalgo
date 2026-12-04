import { Maximize2, Minimize2 } from 'lucide-react'
import { lazy, Suspense, useEffect, useRef, useState } from 'react'
import { Link } from 'react-router'
import { Navbar } from '@/components/layout/Navbar'
import { ChartPane } from '@/components/trading/ChartPane'
import { SymbolSearchDialog } from '@/components/trading/SymbolSearchDialog'
import { Button } from '@/components/ui/button'
import { type PremiumPaneHandle, usePremiumGroup } from '@/hooks/usePremiumGroup'
import { type PremiumLeg, premiumExpression, premiumLabel } from '@/lib/trading/combinedPremium'
import { usesLocalPremium } from '@/lib/trading/localPremium'
import {
  adoptPremiumChartPreferences,
  carryPremiumChartPreferences,
  contractParts,
  migratePremiumWorkspace,
  type PremiumIndex,
  shiftPremiumPair,
} from '@/lib/trading/premiumWorkspace'
import type { TradingTerminal } from '@/lib/trading/terminal'
import { useAuthStore } from '@/stores/authStore'

const ScriptPanel = lazy(() =>
  import('@/components/trading/ScriptPanel').then((m) => ({ default: m.ScriptPanel }))
)
type Pair = { ce: PremiumLeg; pe: PremiumLeg }
const EMPTY = { symbol: '', exchange: 'NFO' }

function readPair(key: string): Pair | null {
  try {
    const pair = JSON.parse(localStorage.getItem(key) ?? 'null')
    if (pair) premiumExpression(pair.ce, pair.pe)
    return pair
  } catch {
    return null
  }
}

function PremiumPane({
  id,
  apiKey,
  wsUrl,
  slot,
  register,
  focused,
  onFocus,
  groupBusy,
  nearby,
  index,
}: {
  id: string
  apiKey: string
  wsUrl: string
  slot: number
  register(slot: number, handle: PremiumPaneHandle | null): void
  focused: boolean
  onFocus(): void
  groupBusy: boolean
  nearby: number[]
  index: PremiumIndex
}) {
  const saved = useRef(readPair(`${id}-pair`))
  const [applied, setApplied] = useState<Pair | null>(saved.current)
  const [editing, setEditing] = useState(!saved.current)
  const [tools, setTools] = useState(false)
  const [pinned, setPinned] = useState(() => {
    try {
      return localStorage.getItem(`${id}-pinned`) === '1'
    } catch {
      return false
    }
  })
  const [indicatorsRequest, setIndicatorsRequest] = useState(0)
  const [maximized, setMaximized] = useState(false)
  const ownsFullscreen = useRef(false)
  useEffect(() => {
    const sync = () => {
      if (!document.fullscreenElement) {
        setMaximized(false)
        ownsFullscreen.current = false
      }
    }
    const onEscape = (event: KeyboardEvent) => {
      if (event.key === 'Escape' && !document.fullscreenElement) setMaximized(false)
    }
    document.addEventListener('fullscreenchange', sync)
    document.addEventListener('keydown', onEscape)
    return () => {
      document.removeEventListener('fullscreenchange', sync)
      document.removeEventListener('keydown', onEscape)
    }
  }, [])
  async function toggleChartFullscreen() {
    if (maximized) {
      setMaximized(false)
      if (ownsFullscreen.current && document.fullscreenElement) await document.exitFullscreen()
      ownsFullscreen.current = false
      return
    }
    setMaximized(true)
    setEditing(false)
    if (!document.fullscreenElement) {
      try {
        // Full-document fullscreen keeps body-mounted menus and dialogs reachable.
        await document.documentElement.requestFullscreen()
        ownsFullscreen.current = true
      } catch {
        // Still expand to the viewport if the browser disallows native fullscreen.
        ownsFullscreen.current = false
      }
    }
  }
  const [ce, setCe] = useState(saved.current?.ce ?? EMPTY)
  const [pe, setPe] = useState(saved.current?.pe ?? EMPTY)
  const [picker, setPicker] = useState<'ce' | 'pe' | 'pair' | null>(null)
  const [quickStrike, setQuickStrike] = useState('')
  const [archiveExpiry, setArchiveExpiry] = useState('')
  const [ready, setReady] = useState(false)
  const [generation, setGeneration] = useState(0)
  const loadingPair = useRef(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [scripts, setScripts] = useState(false)
  const [scriptFile, setScriptFile] = useState<string | null>(null)
  const [quality, setQuality] = useState({
    observed: 0,
    approximate: 0,
    dayLow: null as number | null,
  })
  const terminal = useRef<TradingTerminal | null>(null)
  const mounted = useRef(true)
  useEffect(() => {
    mounted.current = true
    return () => {
      mounted.current = false
    }
  }, [])
  useEffect(() => {
    const timer = setInterval(() => {
      if (terminal.current) setQuality(terminal.current.premiumStatus())
    }, 2000)
    return () => clearInterval(timer)
  }, [])

  async function validate(pair: Pair) {
    premiumExpression(pair.ce, pair.pe)
    if (contractParts(pair.ce).index !== index)
      throw new Error(`Use the ${contractParts(pair.ce).index} workspace for this contract.`)
    if (usesLocalPremium(premiumExpression(pair.ce, pair.pe)) && archiveExpiry) return
    for (const leg of [pair.ce, pair.pe]) {
      const rows = await terminal.current!.search(leg.symbol, leg.exchange, 50)
      if (!rows.some((row) => row.symbol === leg.symbol && row.exchange === leg.exchange))
        throw new Error(
          `Contract unavailable: ${leg.symbol}. Choose a nearby listed strike; no automatic substitution was made.`
        )
    }
  }
  async function load(pair: Pair, validated = false): Promise<boolean> {
    const owner = terminal.current
    if (!owner || loadingPair.current) return false
    loadingPair.current = true
    setError('')
    setBusy(true)
    try {
      const symbol = premiumExpression(pair.ce, pair.pe)
      if (!validated) await validate(pair)
      const loaded = await owner.loadSymbol({ symbol, exchange: '', expression: true })
      if (!mounted.current || terminal.current !== owner) return false
      if (!loaded) throw new Error('Unable to load this pair. Check broker history and retry.')
      setApplied(pair)
      setCe(pair.ce)
      setPe(pair.pe)
      setQuickStrike(pair.ce.symbol.match(/\d{2}[A-Z]{3}\d{2}(\d+(?:\.\d+)?)CE$/)?.[1] ?? '')
      setEditing(false)
      try {
        localStorage.setItem(`${id}-pair`, JSON.stringify(pair))
      } catch {
        setError('This browser could not save your selected contracts.')
      }
      return true
    } catch (e) {
      if (mounted.current) {
        setError(e instanceof Error ? e.message : 'Unable to load pair.')
        setEditing(true)
      }
      return false
    } finally {
      loadingPair.current = false
      if (mounted.current) setBusy(false)
    }
  }

  const actions = useRef({ applied, pinned, load, validate })
  actions.current = { applied, pinned, load, validate }
  useEffect(() => {
    if (!ready) return
    register(slot, {
      pair: () => actions.current.applied,
      pinned: () => actions.current.pinned,
      validate: (pair) => {
        if (loadingPair.current)
          return Promise.reject(
            new Error('A panel is still loading. Retry the group change when it finishes.')
          )
        return actions.current.validate(pair)
      },
      apply: (pair) => actions.current.load(pair, true),
      clear: () => {
        saved.current = null
        setApplied(null)
        setCe(EMPTY)
        setPe(EMPTY)
        setEditing(true)
        try {
          localStorage.removeItem(`${id}-pair`)
        } catch {
          /* visit only */
        }
        setGeneration((n) => n + 1)
      },
      supports: (interval) => terminal.current?.supportsInterval(interval) ?? false,
      interval: (interval) => {
        return terminal.current?.chooseInterval(interval) === interval
      },
    })
    return () => register(slot, null)
  }, [ready, register, slot, id])

  return (
    <div className="min-h-0 min-w-0">
      <section
        className={`${maximized ? 'fixed inset-0 z-40' : 'relative h-full'} flex min-h-0 min-w-0 flex-col overflow-hidden rounded border bg-card`}
        aria-label="Combined premium panel"
        data-chart-expanded={maximized}
        onPointerDownCapture={onFocus}
        onFocusCapture={onFocus}
        aria-busy={busy || groupBusy}
      >
        {groupBusy && (
          <div className="absolute inset-0 z-50 flex items-center justify-center bg-background/90 text-sm">
            Updating strike group…
          </div>
        )}
        <div className="flex h-8 shrink-0 items-center gap-1 border-b px-2">
          <span
            className="min-w-0 flex-1 truncate text-xs font-semibold"
            title={
              applied
                ? `${applied.ce.symbol} + ${applied.pe.symbol}`
                : 'Choose a fixed CE + PE pair'
            }
          >
            {applied ? premiumLabel(applied.ce, applied.pe) : 'Choose strikes'}
            {applied &&
              usesLocalPremium(premiumExpression(applied.ce, applied.pe)) &&
              ' · 5s archive'}
          </span>
          <Button
            variant="ghost"
            size="sm"
            className="h-7 px-2 text-xs"
            aria-expanded={editing}
            onClick={() => setEditing(!editing)}
          >
            Strikes
          </Button>
          <button
            type="button"
            className="shrink-0 px-1 text-xs"
            title="Keep this chart fixed during group shifts"
            aria-pressed={pinned}
            onClick={() => {
              setPinned(!pinned)
              try {
                localStorage.setItem(`${id}-pinned`, pinned ? '0' : '1')
              } catch {
                /* visit only */
              }
            }}
          >
            {pinned ? 'Pinned' : 'Pin'}
          </button>
          <Button
            variant="ghost"
            size="sm"
            className="h-7 px-2 text-xs"
            aria-expanded={tools}
            onClick={() => setTools(!tools)}
          >
            Tools
          </Button>
          <details className="relative text-xs">
            <summary
              className="cursor-pointer px-1 text-muted-foreground"
              title="Candle quality and observed day low"
            >
              Info
            </summary>
            <p className="absolute right-0 top-6 z-30 w-64 rounded border bg-popover p-3 text-popover-foreground shadow-lg">
              {quality.observed} observed / {quality.approximate} approximate candles. Observed low
              today: {quality.dayLow?.toFixed(2) ?? '—'}.
              {applied && ` Expiry: ${applied.ce.symbol.match(/\d{2}[A-Z]{3}\d{2}/)?.[0] ?? ''}.`}
            </p>
          </details>
          <Button
            variant="ghost"
            size="sm"
            className="ml-auto h-7 w-7 shrink-0 px-0"
            aria-label={maximized ? 'Restore chart' : 'Full screen chart'}
            title={maximized ? 'Restore chart' : 'Full screen chart'}
            onClick={() => void toggleChartFullscreen()}
          >
            {maximized ? <Minimize2 className="h-4 w-4" /> : <Maximize2 className="h-4 w-4" />}
          </Button>
        </div>
        {editing && (
          <fieldset
            className="absolute inset-x-0 top-8 z-20 flex min-w-0 flex-wrap items-center gap-2 border-b bg-card p-2 shadow-lg"
            aria-label="Strike selection"
          >
            <Button size="sm" disabled={!ready || busy} onClick={() => setPicker('pair')}>
              Select straddle
            </Button>
            {applied && nearby.length > 0 && (
              <div className="flex items-center gap-1">
                <Button
                  size="sm"
                  variant="outline"
                  disabled={busy}
                  onClick={() => {
                    const strike = contractParts(applied.ce).strike
                    const next = nearby.filter((n) => n < strike).at(-1)
                    if (next !== undefined) void load(shiftPremiumPair(applied, next - strike))
                  }}
                >
                  Previous strike
                </Button>
                <select
                  aria-label="Nearby strikes"
                  className="min-w-0 rounded border bg-background p-1"
                  value=""
                  disabled={busy}
                  onChange={(e) => {
                    const strike = Number(e.target.value)
                    if (strike)
                      void load(
                        shiftPremiumPair(applied, strike - contractParts(applied.ce).strike)
                      )
                  }}
                >
                  <option value="">Nearby strikes</option>
                  {nearby.map((n) => (
                    <option key={n} value={n}>
                      {n}
                    </option>
                  ))}
                </select>
                <Button
                  size="sm"
                  variant="outline"
                  disabled={busy}
                  onClick={() => {
                    const strike = contractParts(applied.ce).strike
                    const next = nearby.find((n) => n > strike)
                    if (next !== undefined) void load(shiftPremiumPair(applied, next - strike))
                  }}
                >
                  Next strike
                </Button>
              </div>
            )}
            {applied && (
              <form
                className="flex items-center gap-1"
                onSubmit={(event) => {
                  event.preventDefault()
                  const strike = quickStrike.trim()
                  if (!/^\d+(?:\.\d+)?$/.test(strike) || Number(strike) <= 0) return
                  const replace = (symbol: string) =>
                    symbol.replace(
                      /(\d{2}[A-Z]{3}\d{2})\d+(?:\.\d+)?(CE|PE)$/,
                      (_match, expiry: string, kind: string) => `${expiry}${strike}${kind}`
                    )
                  const pair = {
                    ce: { ...applied.ce, symbol: replace(applied.ce.symbol) },
                    pe: { ...applied.pe, symbol: replace(applied.pe.symbol) },
                  }
                  setCe(pair.ce)
                  setPe(pair.pe)
                  void load(pair)
                }}
              >
                <input
                  aria-label="Quick straddle strike"
                  placeholder="Strike"
                  inputMode="decimal"
                  value={quickStrike}
                  onChange={(event) => setQuickStrike(event.target.value)}
                  className="w-24 rounded border bg-background px-2 py-1 text-sm"
                />
                <Button
                  type="submit"
                  size="sm"
                  variant="outline"
                  disabled={!ready || busy || !quickStrike}
                >
                  Go
                </Button>
              </form>
            )}
            <label className="flex items-center gap-1 text-xs">
              Archived NIFTY expiry
              <input
                type="date"
                aria-label="Archived NIFTY expiry"
                value={archiveExpiry}
                onChange={(event) => setArchiveExpiry(event.target.value)}
                className="rounded border bg-background p-1"
              />
            </label>
            <Button
              variant="outline"
              size="sm"
              disabled={!ready || busy}
              onClick={() => setPicker('ce')}
              title={ce.symbol}
            >
              {ce.symbol || 'Select CE'}
            </Button>
            <span>+</span>
            <Button
              variant="outline"
              size="sm"
              disabled={!ready || busy}
              onClick={() => setPicker('pe')}
              title={pe.symbol}
            >
              {pe.symbol || 'Select PE'}
            </Button>
            <Button
              size="sm"
              disabled={!ready || busy || !ce.symbol || !pe.symbol}
              onClick={() => void load({ ce, pe })}
            >
              {busy ? 'Loading…' : 'Apply pair'}
            </Button>
            {applied && (
              <Button
                size="sm"
                variant="ghost"
                onClick={() => {
                  setCe(applied.ce)
                  setPe(applied.pe)
                  setEditing(false)
                }}
              >
                Cancel
              </Button>
            )}
          </fieldset>
        )}
        {error && (
          <p role="alert" className="px-2 text-sm text-destructive">
            {error}
          </p>
        )}
        {tools && (
          <div className="flex flex-wrap gap-1 px-2" role="toolbar" aria-label="Drawing tools">
            <Button
              variant="outline"
              size="sm"
              disabled={!ready}
              onClick={() => setIndicatorsRequest((request) => request + 1)}
            >
              Indicators
            </Button>
            {applied && usesLocalPremium(premiumExpression(applied.ce, applied.pe)) && (
              <Button
                variant="outline"
                size="sm"
                disabled={!ready}
                onClick={() => terminal.current?.chooseInterval('5s')}
              >
                5-second candles
              </Button>
            )}
            {(
              [
                ['Cursor', null],
                ['Horizontal line', 'horizontal-line'],
                ['Horizontal ray', 'horizontal-ray'],
                ['Trend line', 'trend-line'],
              ] as const
            ).map(([label, tool]) => (
              <Button
                key={label}
                size="sm"
                variant="ghost"
                disabled={!ready}
                onClick={() => void terminal.current?.setDrawTool(tool)}
              >
                {label}
              </Button>
            ))}
            <Button
              size="sm"
              variant="ghost"
              onClick={() => terminal.current?.historyPress('undo')}
            >
              Undo
            </Button>
            <Button
              size="sm"
              variant="ghost"
              onClick={() => terminal.current?.removeDrawings(false)}
            >
              Delete selected
            </Button>
            <Button variant="ghost" size="sm" onClick={() => setScripts(!scripts)}>
              OpenScript
            </Button>
          </div>
        )}
        <div className="relative flex min-h-0 flex-1">
          <div className="min-h-0 min-w-0 flex-1">
            <ChartPane
              key={generation}
              paneId={id}
              paneLabel="Fixed CE + PE premium"
              apiKey={apiKey}
              wsUrl={wsUrl}
              combinedPremium
              focused={focused}
              onFocusPane={onFocus}
              indicatorsRequest={indicatorsRequest}
              hideToolbar={!tools}
              onTerminalChange={(_, owner) => {
                terminal.current = owner
                if (!owner) setReady(false)
              }}
              onInitialized={(_, owner) => {
                terminal.current = owner
                setReady(true)
              }}
              onInitializationError={(_, e) =>
                setError(e instanceof Error ? e.message : 'Chart initialization failed')
              }
              onOpenScriptSource={(file) => {
                setScriptFile(file)
                setScripts(true)
              }}
            />
          </div>
          {scripts && (
            <aside
              className="absolute inset-y-0 right-0 z-20 w-80 max-w-full overflow-auto border-l bg-card shadow-lg"
              aria-label="OpenScript editor"
            >
              <Button variant="ghost" size="sm" onClick={() => setScripts(false)}>
                Close editor
              </Button>
              <Suspense fallback={<p>Loading editor…</p>}>
                <ScriptPanel
                  openFile={scriptFile}
                  onOpened={() => setScriptFile(null)}
                  onAddToChart={(indicator) => {
                    if (!terminal.current?.liveChart()) return false
                    void terminal.current.addIndicatorById(indicator)
                    return true
                  }}
                />
              </Suspense>
            </aside>
          )}
        </div>
        <SymbolSearchDialog
          open={picker !== null}
          onOpenChange={(open) => {
            if (!open) setPicker(null)
          }}
          search={async (query, exchange, limit) => {
            let rows
            if (archiveExpiry) {
              const params = new URLSearchParams({
                query,
                expiry: archiveExpiry,
                limit: String(limit ?? 50),
              })
              const response = await fetch(`/straddle/api/archive/search?${params}`)
              const body = await response.json()
              if (!response.ok || body.status !== 'success')
                throw new Error(body.message ?? 'Archive search failed')
              rows = body.data as {
                symbol: string
                exchange: string
                name: string
                expression?: boolean
              }[]
            } else {
              rows = (await terminal.current?.search(query, exchange, limit)) ?? []
            }
            return rows.filter(
              (row) =>
                ['NFO', 'BFO'].includes(row.exchange) &&
                row.symbol.startsWith(index) &&
                row.symbol.endsWith(picker === 'pe' ? 'PE' : 'CE') &&
                !row.expression
            )
          }}
          onPick={(row) => {
            const leg = { symbol: row.symbol, exchange: row.exchange }
            if (picker === 'pair') {
              const pair = { ce: leg, pe: { ...leg, symbol: leg.symbol.replace(/CE$/, 'PE') } }
              setCe(pair.ce)
              setPe(pair.pe)
              setPicker(null)
              void load(pair)
              return
            }
            if (picker === 'ce') setCe(leg)
            else setPe(leg)
            setPicker(null)
          }}
        />
      </section>
    </div>
  )
}

export default function CombinedPremium() {
  const user = useAuthStore((s) => s.user)
  const base = `oa-premium-${encodeURIComponent(user?.username ?? '')}-${encodeURIComponent(user?.broker ?? '')}`
  const [index, setIndex] = useState<PremiumIndex>(() => {
    try {
      const stored = localStorage.getItem(`${base}-index`)
      const legacy = readPair(`${base}-0-pair`)
      const selected =
        stored === 'SENSEX' || (!stored && legacy?.ce.symbol.startsWith('SENSEX'))
          ? 'SENSEX'
          : 'NIFTY'
      migratePremiumWorkspace(localStorage, base, selected)
      migratePremiumWorkspace(localStorage, base, selected === 'NIFTY' ? 'SENSEX' : 'NIFTY')
      adoptPremiumChartPreferences(localStorage, base, selected)
      return selected
    } catch {
      return 'NIFTY'
    }
  })
  const changeIndex = (next: PremiumIndex) => {
    try {
      migratePremiumWorkspace(localStorage, base, next)
      carryPremiumChartPreferences(localStorage, base, index, next)
      localStorage.setItem(`${base}-index`, next)
    } catch {
      /* retain for visit */
    }
    setIndex(next)
  }
  return (
    <CombinedPremiumWorkspace
      key={`${base}-${index}`}
      scope={`${base}-${index}`}
      index={index}
      onIndexChange={changeIndex}
    />
  )
}

function CombinedPremiumWorkspace({
  scope,
  index,
  onIndexChange,
}: {
  scope: string
  index: PremiumIndex
  onIndexChange(index: PremiumIndex): void
}) {
  const [credentials, setCredentials] = useState<{ apiKey: string; wsUrl: string } | null>(null)
  const [error, setError] = useState('')
  const [chartView, setChartView] = useState(() => {
    try {
      return localStorage.getItem(`${scope}-chart-view`) !== '0'
    } catch {
      return true
    }
  })
  const [fullscreen, setFullscreen] = useState(false)
  useEffect(() => {
    const sync = () => setFullscreen(document.fullscreenElement === document.documentElement)
    document.addEventListener('fullscreenchange', sync)
    return () => document.removeEventListener('fullscreenchange', sync)
  }, [])
  useEffect(() => {
    try {
      localStorage.setItem(`${scope}-chart-view`, chartView ? '1' : '0')
    } catch {
      /* retain for this visit */
    }
  }, [chartView, scope])
  async function toggleFullscreen() {
    try {
      if (document.fullscreenElement) await document.exitFullscreen()
      else {
        setChartView(true)
        // Include body portals, so chart menus and dialogs work in workspace fullscreen.
        await document.documentElement.requestFullscreen()
      }
    } catch {
      setError(
        'Full screen is unavailable. Chart view still maximizes the workspace; you can also use F11.'
      )
    }
  }
  const [count, setCount] = useState(() => {
    try {
      const n = Number(localStorage.getItem(`${scope}-count`))
      return [1, 2, 4, 5, 6].includes(n) ? n : 5
    } catch {
      return 5
    }
  })
  const [columns, setColumns] = useState<'grid' | 'columns'>(() => {
    try {
      return localStorage.getItem(`${scope}-layout`) === 'columns' ? 'columns' : 'grid'
    } catch {
      return 'grid'
    }
  })
  const [focused, setFocused] = useState(0)
  const [fit, setFit] = useState(() => {
    try {
      return localStorage.getItem(`${scope}-fit`) !== '0'
    } catch {
      return true
    }
  })
  const group = usePremiumGroup(index, count, credentials?.apiKey, scope)
  // biome-ignore lint/correctness/useExhaustiveDependencies: Reconnect when the account or broker namespace changes.
  useEffect(() => {
    setCredentials(null)
    const controller = new AbortController()
    void Promise.all(
      ['/api/websocket/apikey', '/api/websocket/config'].map(async (url) => {
        const response = await fetch(url, { signal: controller.signal })
        if (!response.ok) throw new Error('Unable to access chart connection settings.')
        return response.json()
      })
    )
      .then(([key, config]) => {
        if (controller.signal.aborted) return
        if (key.status !== 'success' || !key.api_key)
          throw new Error('Set up your OpenAlgo API key before opening charts.')
        setCredentials({
          apiKey: key.api_key,
          wsUrl: config.websocket_url || 'ws://127.0.0.1:8765',
        })
      })
      .catch((e) => {
        if (!controller.signal.aborted) setError(e.message)
      })
    return () => controller.abort()
  }, [scope])
  useEffect(() => {
    try {
      localStorage.setItem(`${scope}-count`, String(count))
      localStorage.setItem(`${scope}-layout`, columns)
    } catch {
      setError('Layout cannot be saved in this browser.')
    }
  }, [count, columns, scope])

  const cols = columns === 'columns' ? count : count <= 2 ? count : count === 4 ? 2 : 3
  return (
    <div className="flex h-dvh flex-col overflow-hidden bg-background">
      {!chartView && <Navbar fluid />}
      <header className="flex min-h-9 min-w-0 shrink-0 items-center gap-1 border-b px-2 py-0.5">
        <div className="flex min-w-0 flex-1 items-center gap-1 overflow-x-auto whitespace-nowrap [&>*]:shrink-0">
          <h1 className="text-sm font-semibold">Combined Premium</h1>
          <select
            aria-label="Index workspace"
            value={index}
            disabled={group.busy}
            className="rounded border bg-background p-1 text-sm"
            onChange={(e) => onIndexChange(e.target.value as PremiumIndex)}
          >
            <option>NIFTY</option>
            <option>SENSEX</option>
          </select>
          <select
            aria-label="Group expiry"
            value={group.expiry}
            disabled={group.busy || !group.ready}
            className="rounded border bg-background p-1 text-sm"
            onChange={(e) => void group.changeExpiry(e.target.value)}
          >
            {!group.expiry && <option value="">Expiry</option>}
            {group.expiries.map((date) => (
              <option key={date}>{date}</option>
            ))}
          </select>
          <div role="toolbar" aria-label="Shift all unpinned strikes" className="flex gap-1">
            {[-200, -100, 100, 200].map((step) => (
              <Button
                key={step}
                size="sm"
                variant="outline"
                className="h-7 px-2"
                disabled={group.busy || !group.ready}
                onClick={() => void group.shift(step)}
              >
                {step > 0 ? '+' : ''}
                {step}
              </Button>
            ))}
          </div>
          <Button
            size="sm"
            variant="outline"
            className="h-7"
            disabled={group.busy || !group.expiry || !group.ready}
            onClick={() => void group.centre()}
          >
            Centre on ATM
          </Button>
          <label className="text-xs">
            Spacing{' '}
            <select
              aria-label="Initial strike spacing"
              value={group.spacing}
              onChange={(e) => group.setSpacing(Number(e.target.value))}
              className="rounded border bg-background p-1"
            >
              {[50, 100, 200, 500].map((n) => (
                <option key={n}>{n}</option>
              ))}
            </select>
          </label>
          <Button
            size="sm"
            variant="ghost"
            className="h-7"
            disabled={group.busy || !group.undo}
            onClick={() => void group.undo?.()}
          >
            Undo strikes
          </Button>
          <select
            aria-label="All chart timeframes"
            defaultValue=""
            disabled={group.busy || !group.ready}
            className="rounded border bg-background p-1 text-sm"
            onChange={(e) => {
              const interval = e.target.value
              if (interval) void group.timeframe(interval)
              e.target.value = ''
            }}
          >
            <option value="">Timeframe: all charts</option>
            {['1m', '2m', '3m', '5m', '10m', '15m', '30m', '1h', 'D'].map((iv) => (
              <option key={iv}>{iv}</option>
            ))}
          </select>
          <label className="text-sm">
            Charts{' '}
            <select
              aria-label="Number of charts"
              disabled={group.busy}
              className="rounded border bg-background p-1"
              value={count}
              onChange={(e) => setCount(Number(e.target.value))}
            >
              {[1, 2, 4, 5, 6].map((n) => (
                <option key={n}>{n}</option>
              ))}
            </select>
          </label>
          <label className="flex items-center gap-1 text-xs">
            <input
              type="checkbox"
              checked={fit}
              onChange={(e) => {
                setFit(e.target.checked)
                try {
                  localStorage.setItem(`${scope}-fit`, e.target.checked ? '1' : '0')
                } catch {
                  /* visit */
                }
              }}
            />
            Fit all charts
          </label>
          <label className="text-sm">
            Layout{' '}
            <select
              aria-label="Chart layout"
              className="rounded border bg-background p-1"
              value={columns}
              onChange={(e) => setColumns(e.target.value as typeof columns)}
            >
              <option value="grid">Grid</option>
              <option value="columns">Side by side</option>
            </select>
          </label>
          {!chartView && (
            <Link
              className="ml-auto text-sm underline"
              to="/trading"
              target="_blank"
              rel="noopener noreferrer"
            >
              Open Trading alongside
            </Link>
          )}
        </div>
        <div className="ml-1 flex shrink-0 items-center gap-1 whitespace-nowrap">
          <Button
            variant="ghost"
            size="sm"
            className="h-7 text-xs"
            onClick={() => setChartView(!chartView)}
          >
            {chartView ? 'Show navigation' : 'Chart view'}
          </Button>
          <Button
            variant="outline"
            size="sm"
            className="h-7 text-xs"
            onClick={() => void toggleFullscreen()}
          >
            {fullscreen ? 'Exit full screen' : 'Full screen'}
          </Button>
        </div>
      </header>
      {group.message && (
        <output className="flex items-center gap-2 px-2 py-1 text-xs">
          {group.message}
          <Button
            size="sm"
            variant="ghost"
            disabled={group.busy}
            onClick={() => void group.retry()}
          >
            Retry workspace
          </Button>
        </output>
      )}
      {group.proposal.length > 0 && (
        <section
          className="flex flex-wrap items-center gap-2 border-b p-2 text-xs"
          aria-label="Review alternative strikes"
        >
          <span>
            Nearest listed alternatives:{' '}
            {group.proposal
              .map(([slot, pair]) => `Chart ${slot + 1}: ${premiumLabel(pair.ce, pair.pe)}`)
              .join(' / ')}
          </span>
          <Button size="sm" disabled={group.busy} onClick={() => void group.applyProposal()}>
            Apply alternatives
          </Button>
          <Button size="sm" variant="ghost" onClick={group.dismissProposal}>
            Cancel
          </Button>
        </section>
      )}
      {error && (
        <p role="alert" className="p-3 text-destructive">
          {error}
        </p>
      )}
      {!credentials && !error && <p className="p-3">Connecting to OpenAlgo…</p>}
      <main className="min-h-0 flex-1 overflow-auto p-1">
        {credentials && (
          <div
            className="grid h-full gap-1"
            style={{
              gridTemplateColumns: `repeat(${cols}, minmax(${fit ? '0' : '360px'}, 1fr))`,
              gridAutoRows: 'minmax(380px, 1fr)',
            }}
          >
            {Array.from({ length: count }, (_, i) => (
              <PremiumPane
                key={`${scope}-${i}`}
                id={`${scope}-${i}`}
                {...credentials}
                slot={i}
                register={group.register}
                focused={focused === i}
                onFocus={() => setFocused(i)}
                groupBusy={group.busy}
                index={index}
                nearby={
                  group.chain?.chain
                    .filter((row) => row.ce && row.pe)
                    .map((row) => row.strike)
                    .sort((a, b) => a - b) ?? []
                }
              />
            ))}
          </div>
        )}
      </main>
    </div>
  )
}
