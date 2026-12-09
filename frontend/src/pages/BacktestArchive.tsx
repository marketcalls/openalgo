import { Activity, Archive, ArrowLeft, Trash2 } from 'lucide-react'
import { useState } from 'react'
import { Link, useNavigate } from 'react-router'
import { backtestArchiveApi } from '@/api/backtestArchive'
import { Navbar } from '@/components/layout/Navbar'
import { BacktestArchiveView } from '@/components/trading/BacktestArchiveView'
import { scriptHref } from '@/lib/trading/chartLink'

export default function BacktestArchive() {
  const navigate = useNavigate()
  const [refreshSignal, setRefreshSignal] = useState(0)
  const [confirmClear, setConfirmClear] = useState(false)

  const handleClear = async () => {
    try {
      await backtestArchiveApi.clearRuns()
      setConfirmClear(false)
      setRefreshSignal((n) => n + 1)
    } catch {
      setConfirmClear(false)
    }
  }

  return (
    <div className="flex h-screen flex-col bg-background text-foreground">
      <Navbar fluid />

      <main className="flex min-h-0 flex-1 flex-col gap-2 p-3">
        <header className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2.5">
            <div className="flex h-8 w-8 items-center justify-center rounded-md border border-border bg-accent/50">
              <Archive className="h-4 w-4 text-primary" />
            </div>
            <div>
              <h1 className="text-lg font-semibold leading-tight">Backtest Archive</h1>
              <p className="text-xs text-muted-foreground">
                Every OpenScript backtest saved automatically—filter by security, strategy,
                profit/loss, and compare runs.
              </p>
            </div>
          </div>

          <div className="flex items-center gap-2">
            {confirmClear ? (
              <div className="flex items-center gap-1.5 rounded border border-destructive/40 bg-destructive/10 px-2.5 py-1 text-xs">
                <span className="text-destructive">Clear all runs?</span>
                <button
                  type="button"
                  onClick={() => void handleClear()}
                  className="rounded bg-destructive px-2 py-0.5 font-medium text-destructive-foreground"
                >
                  Confirm
                </button>
                <button
                  type="button"
                  onClick={() => setConfirmClear(false)}
                  className="rounded border border-border px-2 py-0.5 hover:bg-accent"
                >
                  Cancel
                </button>
              </div>
            ) : (
              <button
                type="button"
                onClick={() => setConfirmClear(true)}
                className="inline-flex h-8 items-center gap-1.5 rounded border border-border px-2.5 text-xs text-muted-foreground hover:border-destructive/50 hover:text-destructive"
              >
                <Trash2 className="h-3.5 w-3.5" />
                Clear Archive
              </button>
            )}

            <Link
              to="/stress-test"
              className="inline-flex h-7 items-center gap-1 rounded border border-border px-2.5 text-xs hover:bg-accent"
            >
              <Activity className="h-3.5 w-3.5 text-primary" />
              Stress Lab
            </Link>
            <Link
              to="/trading"
              className="inline-flex h-7 items-center gap-1 rounded border border-border bg-accent/50 px-2.5 text-xs font-medium hover:bg-accent"
            >
              <ArrowLeft className="h-3.5 w-3.5" />
              Back to Trading Charts
            </Link>
          </div>
        </header>

        <BacktestArchiveView
          refreshSignal={refreshSignal}
          onOpenScriptSource={(file, target) => navigate(scriptHref(file, target))}
        />
      </main>
    </div>
  )
}
