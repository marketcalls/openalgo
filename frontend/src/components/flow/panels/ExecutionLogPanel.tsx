// components/flow/panels/ExecutionLogPanel.tsx
// Displays real-time execution logs from workflow runs

import { AlertCircle, CheckCircle2, Terminal, X, XCircle } from 'lucide-react'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { ScrollArea } from '@/components/ui/scroll-area'
import { cn } from '@/lib/utils'

export interface LogEntry {
  time: string
  message: string
  level: 'info' | 'error' | 'warning'
  node?: string
}

/**
 * 'started' is a run the server accepted and is finishing in the background
 * (a workflow that waits, under the gthread web server only). Its result lands
 * in the workflow's execution history, not in this panel.
 */
export type ExecutionStatus = 'idle' | 'running' | 'started' | 'success' | 'error'

interface ExecutionLogPanelProps {
  logs: LogEntry[]
  status: ExecutionStatus
  onClose: () => void
}

/** The run's state as a status pill: working while it runs, done or failed once it ends. */
const STATUS_TONE = {
  idle: 'status-off',
  running: 'status-working',
  started: 'status-working',
  success: 'status-done',
  error: 'status-failed',
} as const

export function ExecutionLogPanel({ logs, status, onClose }: ExecutionLogPanelProps) {
  const getStatusText = () => {
    switch (status) {
      case 'running':
        return 'Executing...'
      case 'started':
        return 'Running in background'
      case 'success':
        return 'Completed'
      case 'error':
        return 'Failed'
      default:
        return 'Ready'
    }
  }

  const formatTime = (isoString: string) => {
    try {
      const date = new Date(isoString)
      return date.toLocaleTimeString('en-US', {
        hour: '2-digit',
        minute: '2-digit',
        second: '2-digit',
        hour12: false,
      })
    } catch {
      return isoString
    }
  }

  const getLevelIcon = (level: string) => {
    switch (level) {
      case 'error':
        return <XCircle className="text-loss size-4" />
      case 'warning':
        return <AlertCircle className="text-warning size-4" />
      default:
        return <CheckCircle2 className="text-text-3 size-4" />
    }
  }

  const errorCount = logs.filter((l) => l.level === 'error').length

  return (
    <div className="bg-surface flex h-full min-w-0 flex-col">
      {/* Header */}
      <div
        className={cn(
          'border-line flex h-9 shrink-0 items-center gap-3 border-b px-3 xl:px-4',
          '[--tw-border-style:var(--rule-style)]'
        )}
      >
        <span className="text-foreground text-sm leading-5 font-semibold">Execution Log</span>
        <Badge variant={STATUS_TONE[status]}>{getStatusText()}</Badge>
        <div className="flex-1" />
        {/* Summary */}
        {logs.length > 0 && (
          <div className="text-text-3 flex items-center gap-3 font-mono text-xs leading-4">
            <span>{logs.length} log entries</span>
            <span className={cn(errorCount > 0 && 'text-loss')}>{errorCount} errors</span>
          </div>
        )}
        <Button
          variant="ghost"
          size="icon-sm"
          className="-mr-1"
          onClick={onClose}
          aria-label="Close execution log"
        >
          <X />
        </Button>
      </div>

      {/* Log entries */}
      <ScrollArea className="min-h-0 flex-1">
        {logs.length === 0 ? (
          <div className="flex flex-col items-center justify-center px-6 py-6 text-center">
            <Terminal className="text-text-3 size-6" />
            <p className="text-foreground pt-3 text-sm leading-5 font-medium">No logs yet</p>
            <p className="text-text-2 pt-1 text-xs leading-4">
              Click "Run Now" to execute the workflow
            </p>
          </div>
        ) : (
          <div className="py-1">
            {logs.map((log, index) => (
              // react-doctor-disable-next-line react-doctor/no-array-index-as-key -- the log is replaced whole for each run and drawn in server order, rows hold no state, and two entries can share time and message, so position is the only identity
              <div
                key={index}
                className={cn(
                  'flex min-h-7 items-start gap-3 px-3 py-1.5 xl:px-4',
                  log.level === 'error' && 'bg-loss-soft',
                  log.level === 'warning' && 'bg-warning-soft'
                )}
              >
                <span className="text-text-3 w-[72px] shrink-0 font-mono text-xs leading-4">
                  {formatTime(log.time)}
                </span>
                <span className="shrink-0">{getLevelIcon(log.level)}</span>
                <p className="text-foreground min-w-0 flex-1 text-xs leading-4 break-words">
                  {log.message}
                </p>
              </div>
            ))}
          </div>
        )}
      </ScrollArea>
    </div>
  )
}
