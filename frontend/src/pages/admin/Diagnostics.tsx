import {
  AlertTriangle,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Download,
  FileText,
  RefreshCw,
  XCircle,
} from 'lucide-react'
import type * as React from 'react'
import { useEffect, useMemo, useState } from 'react'
import { adminApi } from '@/api/admin'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Skeleton } from '@/components/ui/skeleton'
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table'
import { cn } from '@/lib/utils'
import type {
  DiagnosticCheck,
  ErrorEntry,
  ErrorGroup,
  ErrorsStats,
  SystemInfo,
  SystemRuntime,
} from '@/types/admin'
import { showToast } from '@/utils/toast'
import {
  AdminBand,
  AdminPage,
  AdminPanel,
  BAND_BUTTON,
  BackToAdmin,
  MICRO,
  PanelNote,
  RULE,
  TABLE_INSET,
} from './AdminParts'
import { formatUptime, webServerNotes, webServerRows } from './webServerSummary'

const LEVEL_OPTIONS = ['', 'ERROR', 'CRITICAL', 'WARNING', 'INFO']

/** A panel in the grid: its own hairlines at the right and below. */
const CELL = cn('border-r border-b border-line', RULE)

/** Error and critical lines take the loss tone; every other level stays neutral. */
function levelVariant(level: string | undefined) {
  return level === 'CRITICAL' || level === 'ERROR' ? 'loss' : 'secondary'
}

// The label and its value stay sibling spans: the tests read a value as the label's next sibling.
function KV({ label, value }: { label: string; value: React.ReactNode }) {
  return (
    <div className="border-grid flex min-h-7 items-baseline justify-between gap-4 border-b px-(--card-pad) py-1.5 last:border-0">
      <span className="text-text-2 shrink-0 text-xs leading-4">{label}</span>
      <span className="text-foreground text-right font-mono text-xs leading-4 break-all">
        {value === null || value === undefined || value === '' ? (
          <span className="text-text-3 font-sans">not set</span>
        ) : typeof value === 'boolean' ? (
          value ? (
            'Yes'
          ) : (
            'No'
          )
        ) : (
          value
        )}
      </span>
    </div>
  )
}

/** Placeholder rows in the shape of a key and value list. */
function KVSkeleton({ rows }: { rows: number }) {
  return (
    <div aria-hidden="true">
      {Array.from({ length: rows }, (_, row) => (
        <div
          key={row}
          className="border-grid flex h-7 items-center justify-between gap-4 border-b px-(--card-pad) last:border-0"
        >
          <Skeleton className="h-3 w-20" />
          <Skeleton className="h-3 w-28" />
        </div>
      ))}
    </div>
  )
}

function Section({
  title,
  description,
  className,
  children,
}: {
  title: React.ReactNode
  description?: string
  className?: string
  children: React.ReactNode
}) {
  return (
    <AdminPanel title={title} className={className}>
      {description ? <PanelNote>{description}</PanelNote> : null}
      {children}
    </AdminPanel>
  )
}

/** The web server rows, led by any note the server wrote for the operator. */
function WebServerDetails({ runtime }: { runtime: SystemRuntime }) {
  const notes = webServerNotes(runtime)
  const rows = webServerRows(runtime)
  return (
    <div>
      {notes.length > 0 ? (
        <div className="px-(--card-pad) pb-2">
          <div
            role="note"
            aria-label="Web server notes"
            className="bg-warning-soft border-warning/40 text-foreground flex items-start gap-2 rounded-md border p-3 text-sm leading-5"
          >
            <AlertTriangle aria-hidden="true" className="text-warning mt-0.5 size-4 shrink-0" />
            <ul className="space-y-1.5">
              {notes.map((note) => (
                <li key={note}>{note}</li>
              ))}
            </ul>
          </div>
        </div>
      ) : null}
      <div>
        {rows.map((row) => (
          <KV key={row.label} label={row.label} value={row.value} />
        ))}
      </div>
    </div>
  )
}

/** One fact in an expanded error: the label in text-3, the value in mono. */
function ErrorFact({ label, value }: { label: string; value: React.ReactNode }) {
  return (
    <div className="min-w-0">
      <span className="text-text-3">{label}</span>{' '}
      <span className="font-mono break-all">{value}</span>
    </div>
  )
}

const EXCEPTION_BLOCK =
  'bg-canvas border-grid max-h-80 overflow-auto rounded-sm border p-2 font-mono text-xs leading-4 break-all whitespace-pre-wrap'

/** The Grouped and Recent switch: two buttons drawn as segments. */
function ViewButton({
  pressed,
  onClick,
  children,
}: {
  pressed: boolean
  onClick: () => void
  children: React.ReactNode
}) {
  return (
    <button
      type="button"
      aria-pressed={pressed}
      onClick={onClick}
      className={cn(
        'text-text-2 hover:text-foreground focus-visible:outline-ring inline-flex flex-1 items-center justify-center rounded-sm border border-transparent px-[7px] text-xs font-medium whitespace-nowrap transition-colors focus-visible:outline-2 focus-visible:outline-offset-1 md:flex-none',
        pressed && 'border-line bg-surface text-foreground'
      )}
    >
      {children}
    </button>
  )
}

/**
 * A key for each error entry that survives a reload: its own time, file and
 * message, numbered among exact repeats in the server's order. Keyed by
 * position instead, the row a trader had expanded became a different error as
 * soon as a newer one arrived at the top.
 */
function errorKeys(entries: ErrorEntry[]): string[] {
  const seen = new Map<string, number>()
  return entries.map((entry) => {
    const base = `${entry.ts ?? ''}|${entry.file ?? ''}|${entry.message ?? ''}`
    const repeat = seen.get(base) ?? 0
    seen.set(base, repeat + 1)
    return repeat === 0 ? base : `${base}#${repeat}`
  })
}

export default function Diagnostics() {
  const [info, setInfo] = useState<SystemInfo | null>(null)
  const [errors, setErrors] = useState<ErrorEntry[]>([])
  const [errorStats, setErrorStats] = useState<ErrorsStats | null>(null)
  const [diagChecks, setDiagChecks] = useState<DiagnosticCheck[] | null>(null)
  const [diagRanAt, setDiagRanAt] = useState<string | null>(null)
  const [isLoading, setIsLoading] = useState(true)
  const [isRunningDiag, setIsRunningDiag] = useState(false)
  const [errorLevelFilter, setErrorLevelFilter] = useState('')
  const [errorQuery, setErrorQuery] = useState('')
  const [expandedError, setExpandedError] = useState<string | null>(null)
  const [errorView, setErrorView] = useState<'recent' | 'grouped'>('recent')
  const [groups, setGroups] = useState<ErrorGroup[]>([])
  const [expandedGroup, setExpandedGroup] = useState<string | null>(null)

  const loadAll = async () => {
    setIsLoading(true)
    try {
      const [sys, list, stats, grouped] = await Promise.all([
        adminApi.getSystemInfo(),
        adminApi.getErrors({ limit: 100 }),
        adminApi.getErrorStats(),
        adminApi.getErrorGroups(50),
      ])
      setInfo(sys)
      setErrors(list.data)
      setErrorStats(stats)
      setGroups(grouped.groups)
    } catch {
      showToast.error('Failed to load diagnostics', 'admin')
    } finally {
      setIsLoading(false)
    }
  }

  const reloadErrors = async () => {
    try {
      const list = await adminApi.getErrors({
        limit: 100,
        level: errorLevelFilter || undefined,
        q: errorQuery || undefined,
      })
      setErrors(list.data)
    } catch {
      showToast.error('Failed to reload errors', 'admin')
    }
  }

  const runDiagnostics = async () => {
    setIsRunningDiag(true)
    try {
      const response = await adminApi.runDiagnostics()
      setDiagChecks(response.checks)
      setDiagRanAt(response.ran_at)
      showToast.success('Diagnostics complete', 'admin')
    } catch {
      showToast.error('Diagnostics failed', 'admin')
    } finally {
      setIsRunningDiag(false)
    }
  }

  // biome-ignore lint/correctness/useExhaustiveDependencies: one-time initial load on mount; loadAll is recreated each render and adding it would re-run the load on every render
  useEffect(() => {
    loadAll()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  const isAnalyze = info?.mode.analyze_mode === true

  const downloadReport = (format: 'md' | 'txt') => {
    adminApi.downloadReport(format)
  }

  const filteredErrors = useMemo(() => errors, [errors])
  /** Newest first, each with the key that keeps its row and its expansion. */
  const recentErrors = useMemo(() => {
    const keys = errorKeys(filteredErrors)
    return filteredErrors.map((err, i) => ({ err, key: keys[i] })).reverse()
  }, [filteredErrors])

  // The first load draws the panels with placeholder rows; later loads keep what is shown.
  const firstLoad = isLoading && !info

  return (
    <AdminPage
      title="Diagnostics"
      aria-busy={isLoading || undefined}
      // Each load blocks the page, so nothing is acted on while the data is read.
      inert={isLoading || undefined}
    >
      <AdminBand
        back={<BackToAdmin />}
        description={
          <p>
            Use this page to troubleshoot issues. Click{' '}
            <span className="text-foreground font-semibold">Download .md</span> and attach it when
            asking for help on the OpenAlgo community — secrets and tokens are never included.
          </p>
        }
        actions={
          <>
            <Button
              variant="outline"
              className={cn(BAND_BUTTON, 'max-md:w-11 max-md:flex-none max-md:px-0')}
              onClick={loadAll}
            >
              <RefreshCw className={cn(isLoading && 'animate-spin motion-reduce:animate-none')} />
              <span className="max-md:sr-only">Refresh</span>
            </Button>
            <Button variant="outline" className={BAND_BUTTON} onClick={() => downloadReport('txt')}>
              <FileText /> Download .txt
            </Button>
            <Button className={BAND_BUTTON} onClick={() => downloadReport('md')}>
              <Download /> Download .md
            </Button>
          </>
        }
      />

      {/* Mode strip */}
      {firstLoad ? (
        <div className={cn('flex h-14 items-center border-b border-line px-3 xl:px-4', RULE)}>
          <Skeleton className="h-8 w-40" />
        </div>
      ) : info?.mode ? (
        <div
          className={cn(
            'flex min-h-14 flex-col gap-1 border-b border-line px-3 py-2 md:flex-row md:items-center md:justify-between md:gap-4 xl:px-4',
            RULE
          )}
        >
          <div>
            <div className={MICRO}>Trading Mode</div>
            {/* Analyzer draws the mode as the dashed accent plate the top bar uses. */}
            <div
              className={cn(
                'font-mono font-semibold',
                isAnalyze
                  ? 'border-brand bg-brand-soft text-brand mt-0.5 inline-block rounded-sm border border-dashed px-1.5 text-sm leading-5'
                  : 'text-foreground text-lg leading-6'
              )}
            >
              {info.mode.label}
            </div>
          </div>
          <div className="text-text-2 max-w-md text-sm leading-5 md:text-right">
            {isAnalyze
              ? 'Sandbox mode — orders use sandbox capital and never reach the broker.'
              : 'Live mode — orders are routed to the real broker account.'}
          </div>
        </div>
      ) : null}

      <div className="overflow-hidden">
        <div className="-mr-px grid grid-cols-1 md:grid-cols-2 xl:grid-cols-4">
          {/* Diagnostics probes */}
          <AdminPanel
            title="Latency & Connectivity Probes"
            meta={diagRanAt ? `Last run: ${diagRanAt}` : 'Not run yet'}
            actions={
              <Button
                variant="secondary"
                size="sm"
                className="max-md:h-11"
                onClick={runDiagnostics}
                disabled={isRunningDiag}
              >
                <RefreshCw
                  className={cn(isRunningDiag && 'animate-spin motion-reduce:animate-none')}
                />
                Run checks
              </Button>
            }
            className={cn(CELL, 'md:col-span-2 lg:col-span-1 lg:col-start-1 xl:col-span-4')}
          >
            <PanelNote>
              On-demand checks. No external HTTP calls — TCP-only probes to known endpoints.
            </PanelNote>
            {diagChecks ? (
              <Table className={TABLE_INSET}>
                <TableHeader>
                  <TableRow className="hover:bg-transparent">
                    <TableHead className="w-12">Status</TableHead>
                    <TableHead>Check</TableHead>
                    <TableHead className="w-20 text-right">Latency</TableHead>
                    <TableHead className="hidden w-42 xl:table-cell">Detail</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {diagChecks.map((check) => (
                    <TableRow key={check.name} className="hover:bg-transparent">
                      <TableCell className="align-top xl:align-middle xl:py-1.5">
                        {check.ok ? (
                          <CheckCircle2 className="text-profit size-4" />
                        ) : (
                          <XCircle className="text-loss size-4" />
                        )}
                      </TableCell>
                      <TableCell className="whitespace-normal xl:py-1.5">
                        <div className="font-medium">{check.name}</div>
                        {/* Below desktop the detail sits under the check's name. */}
                        <div className="text-text-2 text-xs leading-4 xl:hidden">
                          {check.detail}
                        </div>
                      </TableCell>
                      <TableCell className="text-right align-top font-mono xl:align-middle xl:py-1.5">
                        {check.ms !== null ? `${check.ms} ms` : '--'}
                      </TableCell>
                      <TableCell className="text-text-2 hidden text-sm whitespace-normal xl:table-cell xl:py-1.5">
                        {check.detail}
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            ) : (
              <p className="text-text-2 px-(--card-pad) pb-3 text-sm leading-5">
                Click "Run checks" to probe DB, loopback HTTP, WebSocket proxy, and active broker
                reachability.
              </p>
            )}
          </AdminPanel>

          {/* Web server. While the first answer is out its title is a placeholder too, so
              nothing reads as the web server before the server has described it. */}
          {firstLoad ? (
            <AdminPanel
              title={<Skeleton className="h-4 w-24" />}
              className={cn(
                CELL,
                'md:col-span-2 lg:col-span-1 lg:col-start-1 lg:row-start-2 xl:col-span-2'
              )}
            >
              <KVSkeleton rows={8} />
            </AdminPanel>
          ) : info?.runtime ? (
            <Section
              title="Web server"
              description="How OpenAlgo serves requests and market data on this server."
              className={cn(
                CELL,
                'md:col-span-2 lg:col-span-1 lg:col-start-1 lg:row-start-2 xl:col-span-2'
              )}
            >
              <WebServerDetails runtime={info.runtime} />
            </Section>
          ) : null}

          {/* Recent errors */}
          <Section
            title="Errors"
            description="Browse the tail of log/errors.jsonl, grouped by fingerprint or as a chronological list. Browser errors land here too."
            className={cn(
              CELL,
              'md:col-span-2 lg:col-span-1 lg:col-start-2 lg:row-span-2 lg:row-start-1 xl:col-span-2 xl:col-start-3 xl:row-span-1 xl:row-start-2'
            )}
          >
            {firstLoad ? (
              <div className="space-y-2 px-(--card-pad) pb-3" aria-hidden="true">
                <Skeleton className="h-5 w-72 max-w-full" />
                <Skeleton className="h-7 w-48" />
                {Array.from({ length: 8 }, (_, row) => (
                  <Skeleton key={row} className="h-5 w-full" />
                ))}
              </div>
            ) : (
              <>
                {errorStats ? (
                  <div className="flex flex-wrap gap-1.5 px-(--card-pad) pb-2">
                    <Badge variant="secondary" className="font-mono">
                      Total: {errorStats.total}
                    </Badge>
                    <Badge variant="secondary" className="font-mono">
                      Last 24h: {errorStats.last_24h}
                    </Badge>
                    <Badge variant="secondary" className="font-mono">
                      Last 1h: {errorStats.last_1h}
                    </Badge>
                    {Object.entries(errorStats.by_level).map(([lvl, count]) => (
                      <Badge key={lvl} variant="secondary" className="font-mono">
                        {lvl}: {count}
                      </Badge>
                    ))}
                  </div>
                ) : null}

                <div
                  className={cn(
                    'flex flex-wrap items-center gap-2 border-t border-line px-(--card-pad) py-2',
                    RULE
                  )}
                >
                  <div className="bg-raised flex h-11 w-full rounded-md p-0.5 md:h-7 md:w-auto">
                    <ViewButton
                      pressed={errorView === 'grouped'}
                      onClick={() => setErrorView('grouped')}
                    >
                      Grouped ({groups.length})
                    </ViewButton>
                    <ViewButton
                      pressed={errorView === 'recent'}
                      onClick={() => setErrorView('recent')}
                    >
                      Recent ({errors.length})
                    </ViewButton>
                  </div>
                  {errorView === 'recent' ? (
                    <div className="flex w-full flex-wrap items-center gap-2 2xl:ml-auto 2xl:w-auto">
                      <select
                        value={errorLevelFilter}
                        onChange={(e) => setErrorLevelFilter(e.target.value)}
                        className="border-edge bg-raised text-foreground focus-visible:outline-ring h-11 flex-1 rounded-md border px-2 text-sm focus-visible:outline-2 focus-visible:outline-offset-0 md:h-7 md:w-32 md:flex-none md:text-xs"
                      >
                        {LEVEL_OPTIONS.map((opt) => (
                          <option key={opt} value={opt}>
                            {opt || 'All levels'}
                          </option>
                        ))}
                      </select>
                      <Input
                        placeholder="Search message or exception"
                        value={errorQuery}
                        onChange={(e) => setErrorQuery(e.target.value.slice(0, 200))}
                        className="h-11 w-full md:h-7 md:w-56 md:flex-1 md:text-xs xl:flex-none"
                      />
                      <Button
                        size="sm"
                        variant="outline"
                        className="max-md:h-11"
                        onClick={reloadErrors}
                      >
                        Apply
                      </Button>
                    </div>
                  ) : null}
                </div>

                {/* The list scrolls inside the panel beside the web server, not the page. */}
                <div
                  className={cn('border-t border-line lg:max-h-[36rem] lg:overflow-y-auto', RULE)}
                >
                  {errorView === 'grouped' ? (
                    groups.length === 0 ? (
                      <p className="text-text-2 px-(--card-pad) py-6 text-center text-sm leading-5">
                        No errors recorded.
                      </p>
                    ) : (
                      <ul>
                        {groups.map((group) => {
                          const isOpen = expandedGroup === group.fingerprint
                          const sample = group.sample
                          const exc = Array.isArray(sample.exception)
                            ? sample.exception.join('')
                            : sample.exception || ''
                          return (
                            <li
                              key={group.fingerprint}
                              className="border-grid border-b last:border-b-0"
                            >
                              <button
                                type="button"
                                className="hover:bg-raised focus-visible:outline-ring flex min-h-11 w-full flex-wrap items-center gap-x-2 gap-y-1 px-(--card-pad) py-1.5 text-left focus-visible:outline-2 focus-visible:-outline-offset-2 md:min-h-8"
                                onClick={() => setExpandedGroup(isOpen ? null : group.fingerprint)}
                              >
                                {isOpen ? (
                                  <ChevronDown className="text-text-3 size-4 shrink-0" />
                                ) : (
                                  <ChevronRight className="text-text-3 size-4 shrink-0" />
                                )}
                                <Badge variant="outline" className="shrink-0 font-mono">
                                  ×{group.count}
                                </Badge>
                                <Badge
                                  variant={levelVariant(group.level)}
                                  className="shrink-0 font-mono"
                                >
                                  {group.level ?? '?'}
                                </Badge>
                                <span className="text-text-3 shrink-0 font-mono text-xs">
                                  {group.module ?? group.logger ?? '?'}
                                </span>
                                <span className="min-w-0 basis-full truncate text-sm leading-5 md:min-w-48 md:flex-1 md:basis-auto">
                                  {sample.message}
                                </span>
                                <span className="text-text-2 hidden shrink-0 font-mono text-xs md:inline">
                                  last: {group.last_seen}
                                </span>
                              </button>
                              {isOpen ? (
                                <div className="bg-raised space-y-2 px-3 py-3 text-xs leading-4">
                                  <div className="grid grid-cols-1 gap-2 md:grid-cols-3">
                                    <ErrorFact label="Fingerprint:" value={group.fingerprint} />
                                    <ErrorFact
                                      label="First seen:"
                                      value={group.first_seen ?? '--'}
                                    />
                                    <ErrorFact label="Logger:" value={group.logger ?? '--'} />
                                  </div>
                                  {exc ? <pre className={EXCEPTION_BLOCK}>{exc}</pre> : null}
                                </div>
                              ) : null}
                            </li>
                          )
                        })}
                      </ul>
                    )
                  ) : null}

                  {errorView === 'recent' ? (
                    filteredErrors.length === 0 ? (
                      <p className="text-text-2 px-(--card-pad) py-6 text-center text-sm leading-5">
                        No errors recorded.
                      </p>
                    ) : (
                      <ul>
                        {recentErrors.map(({ err, key }) => {
                          const isOpen = expandedError === key
                          const exc = Array.isArray(err.exception)
                            ? err.exception.join('')
                            : err.exception || ''
                          return (
                            <li key={key} className="border-grid border-b last:border-b-0">
                              <button
                                type="button"
                                className="hover:bg-raised focus-visible:outline-ring flex min-h-11 w-full flex-wrap items-center gap-x-2 gap-y-1 px-(--card-pad) py-1.5 text-left focus-visible:outline-2 focus-visible:-outline-offset-2 md:min-h-8"
                                onClick={() => setExpandedError(isOpen ? null : key)}
                              >
                                {isOpen ? (
                                  <ChevronDown className="text-text-3 size-4 shrink-0" />
                                ) : (
                                  <ChevronRight className="text-text-3 size-4 shrink-0" />
                                )}
                                <Badge
                                  variant={levelVariant(err.level)}
                                  className="shrink-0 font-mono"
                                >
                                  {err.level ?? '?'}
                                </Badge>
                                <span className="text-text-2 shrink-0 font-mono text-xs">
                                  {err.ts}
                                </span>
                                <span className="text-text-3 shrink-0 font-mono text-xs">
                                  {err.module ?? '?'}
                                </span>
                                <span className="min-w-0 basis-full truncate text-sm leading-5 md:min-w-48 md:flex-1 md:basis-auto">
                                  {err.message}
                                </span>
                              </button>
                              {isOpen ? (
                                <div className="bg-raised space-y-2 px-3 py-3 text-xs leading-4">
                                  <div className="grid grid-cols-1 gap-2 md:grid-cols-3">
                                    <ErrorFact label="Logger:" value={err.logger ?? '--'} />
                                    <ErrorFact label="File:" value={err.file ?? '--'} />
                                    {err.request ? (
                                      <ErrorFact
                                        label="Request:"
                                        value={`${err.request.method} ${err.request.path}`}
                                      />
                                    ) : null}
                                  </div>
                                  {exc ? <pre className={EXCEPTION_BLOCK}>{exc}</pre> : null}
                                </div>
                              ) : null}
                            </li>
                          )
                        })}
                      </ul>
                    )
                  ) : null}
                </div>
              </>
            )}
          </Section>

          {/* Host */}
          <Section title="Host" className={cn(CELL, 'xl:col-span-2')}>
            {firstLoad ? (
              <KVSkeleton rows={6} />
            ) : (
              <div>
                <KV label="System" value={info?.host.system} />
                <KV label="Release" value={info?.host.release} />
                <KV label="Architecture" value={info?.host.machine} />
                <KV label="Platform" value={info?.host.platform} />
                <KV
                  label="Distro"
                  value={
                    info?.host.distro
                      ? `${info.host.distro.name ?? ''} (${info.host.distro.id ?? ''} ${info.host.distro.version_id ?? ''})`
                      : null
                  }
                />
                <KV label="In Docker" value={info?.host.in_docker} />
                {info?.host.is_raspberry_pi ? (
                  <KV label="Raspberry Pi" value={info.host.rpi_model} />
                ) : null}
                {info?.host.is_termux ? <KV label="Termux" value={true} /> : null}
                {info?.host.is_android ? <KV label="Android" value={true} /> : null}
              </div>
            )}
          </Section>

          {/* Hardware */}
          <Section title="Hardware" className={cn(CELL, 'xl:col-span-2')}>
            {firstLoad ? (
              <KVSkeleton rows={6} />
            ) : (
              <div>
                <KV label="CPU count" value={info?.hardware.cpu_count} />
                <KV label="CPU model" value={info?.hardware.cpu_model} />
                <KV
                  label="Memory total"
                  value={
                    info?.hardware.memory_total_mb ? `${info.hardware.memory_total_mb} MB` : null
                  }
                />
                <KV
                  label="Memory available"
                  value={
                    info?.hardware.memory_available_mb !== undefined &&
                    info?.hardware.memory_available_mb !== null
                      ? `${info.hardware.memory_available_mb} MB (${info.hardware.memory_percent}% used)`
                      : null
                  }
                />
                {info?.hardware.disk_log ? (
                  <KV
                    label="Disk (log/)"
                    value={`${info.hardware.disk_log.free_gb} GB free of ${info.hardware.disk_log.total_gb} GB`}
                  />
                ) : null}
                {info?.hardware.disk_db ? (
                  <KV
                    label="Disk (db/)"
                    value={`${info.hardware.disk_db.free_gb} GB free of ${info.hardware.disk_db.total_gb} GB`}
                  />
                ) : null}
              </div>
            )}
          </Section>

          {/* Runtime */}
          <Section title="Runtime" className={CELL}>
            {firstLoad ? (
              <KVSkeleton rows={3} />
            ) : (
              <div>
                <KV label="Python" value={info?.runtime.python_version} />
                <KV label="Implementation" value={info?.runtime.python_implementation} />
                <KV
                  label="Process uptime"
                  value={formatUptime(info?.runtime.process_uptime_seconds)}
                />
              </div>
            )}
          </Section>

          {/* Time */}
          <Section title="Time" className={CELL}>
            {firstLoad ? (
              <KVSkeleton rows={3} />
            ) : (
              <div>
                <KV label="Server time" value={info?.time.server_time} />
                <KV label="Server timezone" value={info?.time.server_tz} />
                <KV label="IST time" value={info?.time.ist_time} />
              </div>
            )}
          </Section>

          {/* Build */}
          <Section title="Build" className={CELL}>
            {firstLoad ? (
              <KVSkeleton rows={5} />
            ) : (
              <div>
                <KV label="OpenAlgo" value={info?.build.openalgo_version} />
                <KV label="OpenAlgo SDK" value={info?.build.openalgo_sdk_version} />
                <KV label="Git branch" value={info?.build.git_branch} />
                <KV label="Git commit" value={info?.build.git_commit} />
                <KV label="Frontend build" value={info?.build.frontend_build_time} />
              </div>
            )}
          </Section>

          {/* Brokers */}
          <Section title="Brokers" className={CELL}>
            {firstLoad ? (
              <KVSkeleton rows={3} />
            ) : (
              <div>
                <KV label="Active broker" value={info?.brokers.active_broker} />
                <KV label="User logged in" value={info?.brokers.user_logged_in} />
                <KV
                  label="Configured"
                  value={
                    info?.brokers.configured_brokers && info.brokers.configured_brokers.length > 0
                      ? info.brokers.configured_brokers.join(', ')
                      : null
                  }
                />
              </div>
            )}
          </Section>

          {/* Configuration */}
          <Section
            title="Configuration"
            description="Sensitive values are shown only as set/not set."
            className={cn(CELL, 'md:col-span-2 lg:col-span-1 xl:col-span-2')}
          >
            {firstLoad ? (
              <KVSkeleton rows={6} />
            ) : (
              <>
                <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-1 xl:grid-cols-2">
                  <div>
                    <KV
                      label="Valid brokers"
                      value={info?.config.valid_brokers.join(', ') || null}
                    />
                    <KV label="Log level" value={info?.config.log_level} />
                    <KV label="Log to file" value={info?.config.log_to_file} />
                    <KV label="Log directory" value={info?.config.log_dir} />
                    <KV label="Flask debug" value={info?.config.flask_debug} />
                    <KV label="API rate limit" value={info?.config.api_rate_limit} />
                  </div>
                  <div>
                    <KV label="WebSocket host" value={info?.config.websocket_host} />
                    <KV label="WebSocket port" value={info?.config.websocket_port} />
                    <KV label="Max symbols/WS" value={info?.config.max_symbols_per_websocket} />
                    <KV label="Max WS connections" value={info?.config.max_websocket_connections} />
                  </div>
                </div>
                {info?.config.secrets_present ? (
                  <div className={cn('border-t border-line px-(--card-pad) py-3', RULE)}>
                    <div className={cn(MICRO, 'mb-2')}>Secrets (presence only)</div>
                    <div className="flex flex-wrap gap-1.5">
                      {Object.entries(info.config.secrets_present).map(([key, present]) => (
                        <Badge
                          key={key}
                          variant={present ? 'secondary' : 'outline'}
                          className={cn('font-mono', !present && 'text-text-3')}
                        >
                          {key}: {present ? 'set' : 'not set'}
                        </Badge>
                      ))}
                    </div>
                  </div>
                ) : null}
                {info?.config.secret_strength &&
                Object.keys(info.config.secret_strength).length > 0 ? (
                  <div className={cn('border-t border-line px-(--card-pad) py-3', RULE)}>
                    <div className={cn(MICRO, 'mb-2')}>
                      Secret strength{' '}
                      <span className="normal-case tracking-normal">
                        (random vs default placeholder)
                      </span>
                    </div>
                    <div className="flex flex-wrap gap-1.5">
                      {Object.entries(info.config.secret_strength).map(([key, isRandom]) => (
                        <Badge
                          key={key}
                          variant={isRandom ? 'secondary' : 'loss'}
                          className="font-mono"
                        >
                          {key}: {isRandom ? 'yes' : 'NO — using default'}
                        </Badge>
                      ))}
                    </div>
                  </div>
                ) : null}
              </>
            )}
          </Section>

          {/* Databases */}
          <Section
            title="Databases"
            className={cn(CELL, 'md:col-span-2 lg:col-span-1 xl:col-span-2')}
          >
            <Table className={TABLE_INSET}>
              <TableHeader>
                <TableRow className="hover:bg-transparent">
                  <TableHead>Name</TableHead>
                  <TableHead>Status</TableHead>
                  <TableHead className="text-right">Size</TableHead>
                  <TableHead>Modified</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody className="[&_td]:py-1.5">
                {firstLoad
                  ? Array.from({ length: 6 }, (_, row) => (
                      <TableRow key={row} className="hover:bg-transparent">
                        <TableCell>
                          <Skeleton className="h-3.5 w-16" />
                        </TableCell>
                        <TableCell>
                          <Skeleton className="h-3.5 w-14" />
                        </TableCell>
                        <TableCell>
                          <Skeleton className="ml-auto h-3.5 w-12" />
                        </TableCell>
                        <TableCell>
                          <Skeleton className="h-3.5 w-32" />
                        </TableCell>
                      </TableRow>
                    ))
                  : info?.databases.map((db) => (
                      <TableRow key={db.name}>
                        <TableCell className="font-mono font-medium">{db.name}</TableCell>
                        <TableCell>
                          {db.exists ? (
                            <Badge variant="status-done">present</Badge>
                          ) : (
                            <Badge variant="status-off">missing</Badge>
                          )}
                        </TableCell>
                        <TableCell className="text-right font-mono">
                          {db.exists ? `${db.size_mb} MB` : '--'}
                        </TableCell>
                        <TableCell className="text-text-2 font-mono text-xs">
                          {db.modified ?? '--'}
                        </TableCell>
                      </TableRow>
                    ))}
              </TableBody>
            </Table>
          </Section>
        </div>
      </div>
    </AdminPage>
  )
}
