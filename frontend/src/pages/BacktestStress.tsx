import { Activity, Archive, ArrowLeft } from 'lucide-react'
import { useEffect, useState } from 'react'
import { Link, useNavigate, useSearchParams } from 'react-router'
import { type ArchivedBacktestDetail, backtestArchiveApi } from '@/api/backtestArchive'
import { type ArchivedStressDetail, stressArchiveApi } from '@/api/stressArchive'
import { Navbar } from '@/components/layout/Navbar'
import { BacktestStressView } from '@/components/trading/BacktestStressView'
import { formatPageTitle } from '@/hooks/usePageTitle'
import {
  loadRememberInputs,
  loadSavedFile,
  loadSavedInputsFor,
} from '@/lib/trading/backtestInputs'
import { backtestLookbackDays } from '@/lib/trading/intervals'
import { scriptHref } from '@/lib/trading/chartLink'
import { useAuthStore } from '@/stores/authStore'

function isoDaysAgo(days: number): string {
  const d = new Date()
  d.setDate(d.getDate() - days)
  return d.toISOString().slice(0, 10)
}

function todayIso(): string {
  return new Date().toISOString().slice(0, 10)
}

export default function BacktestStress() {
  const navigate = useNavigate()
  const [searchParams] = useSearchParams()
  const archiveId = searchParams.get('archiveId')
  const stressRunId = searchParams.get('stressRunId')

  const storedApiKey = useAuthStore((s) => s.apiKey)
  const [apiKey, setApiKey] = useState<string>(storedApiKey || '')
  const [seededRun, setSeededRun] = useState<ArchivedBacktestDetail | null>(null)
  const [seededStressRun, setSeededStressRun] = useState<ArchivedStressDetail | null>(null)
  const [loadingArchive, setLoadingArchive] = useState(Boolean(archiveId || stressRunId))
  const [archiveError, setArchiveError] = useState<string | null>(null)
  const [titleContext, setTitleContext] = useState<string>('')

  useEffect(() => {
    if (storedApiKey) {
      setApiKey(storedApiKey)
      return
    }
    let alive = true
    void (async () => {
      try {
        const res = await fetch('/api/websocket/apikey')
        const json = await res.json()
        if (alive && json?.status === 'success' && json.api_key) {
          setApiKey(String(json.api_key))
        }
      } catch {
        // Fallback leaves apiKey empty
      }
    })()
    return () => {
      alive = false
    }
  }, [storedApiKey])

  useEffect(() => {
    if (!archiveId && !stressRunId) {
      setSeededRun(null)
      setSeededStressRun(null)
      setLoadingArchive(false)
      return
    }
    let alive = true
    setLoadingArchive(true)
    setArchiveError(null)
    void (async () => {
      try {
        if (stressRunId) {
          const stressRun = await stressArchiveApi.getRun(stressRunId)
          if (alive) setSeededStressRun(stressRun)
        } else if (archiveId) {
          const run = await backtestArchiveApi.getRun(archiveId)
          if (alive) setSeededRun(run)
        }
      } catch {
        if (alive) setArchiveError('Could not load the archived run.')
      } finally {
        if (alive) setLoadingArchive(false)
      }
    })()
    return () => {
      alive = false
    }
  }, [archiveId, stressRunId])

  useEffect(() => {
    document.title = formatPageTitle(
      titleContext ? `${titleContext} · Stress Testing` : 'Stress Testing'
    )
  }, [titleContext])

  return (
    <div className="flex h-screen flex-col bg-background text-foreground">
      <Navbar fluid />

      <main className="flex min-h-0 flex-1 flex-col gap-2 p-3">
        <header className="flex shrink-0 flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <div className="flex h-7 w-7 items-center justify-center rounded border border-border bg-accent/50">
              <Activity className="h-3.5 w-3.5 text-primary" />
            </div>
            <div>
              <h1 className="text-sm font-semibold leading-tight">
                Backtest Stress Lab
                {titleContext && (
                  <span className="ml-2 font-mono text-xs font-normal text-muted-foreground">
                    · {titleContext}
                  </span>
                )}
              </h1>
              <p className="text-[11px] text-muted-foreground">
                Standalone Monte Carlo, friction shock, regime split, and parameter heatmap runner.
              </p>
            </div>
          </div>

          <div className="flex items-center gap-1.5">
            <Link
              to="/backtest-archive"
              className="inline-flex h-7 items-center gap-1 rounded border border-border px-2.5 text-xs hover:bg-accent"
            >
              <Archive className="h-3.5 w-3.5" />
              Backtest Archive
            </Link>
            <Link
              to="/trading"
              className="inline-flex h-7 items-center gap-1 rounded border border-border bg-accent/50 px-2.5 text-xs font-medium hover:bg-accent"
            >
              <ArrowLeft className="h-3.5 w-3.5" />
              Trading Charts
            </Link>
          </div>
        </header>

        {archiveError && (
          <div className="rounded border border-destructive/40 bg-destructive/10 px-3 py-1.5 text-xs text-destructive">
            {archiveError}
          </div>
        )}

        {loadingArchive ? (
          <div className="flex flex-1 items-center justify-center text-xs text-muted-foreground">
            Loading archived run into Stress Lab...
          </div>
        ) : (
          <div className="min-h-0 flex-1 overflow-hidden">
            {(() => {
              const remember = loadRememberInputs()
              const initialFile = seededRun?.strategyFile ?? (remember ? loadSavedFile() : '')
              const initialEdited = seededRun?.inputs
                ? Object.fromEntries(
                    Object.entries(seededRun.inputs).map(([k, v]) => [k, String(v)])
                  )
                : remember && initialFile
                  ? loadSavedInputsFor(initialFile)
                  : {}
              const defaultLookback = backtestLookbackDays(seededRun?.interval ?? '1m')
              return (
                <BacktestStressView
                  file={initialFile}
                  target={
                    seededRun
                      ? {
                          symbol: seededRun.symbol,
                          exchange: seededRun.exchange,
                          interval: seededRun.interval,
                        }
                      : null
                  }
                  from={seededRun?.startDate ?? isoDaysAgo(defaultLookback)}
                  to={seededRun?.endDate ?? todayIso()}
                  apiKey={apiKey}
                  declarations={[]}
                  edited={initialEdited}
                  inputs={seededRun?.inputs ?? {}}
                  capital={Number(seededRun?.declared?.capital) || 100000}
                  outcome={null}
                  runningBacktest={false}
                  seededRun={seededRun}
                  seededStressRun={seededStressRun}
                  onTitleContextChange={setTitleContext}
                  onOpenScriptSource={(file, target) => navigate(scriptHref(file, target))}
                />
              )
            })()}
          </div>
        )}
      </main>
    </div>
  )
}
