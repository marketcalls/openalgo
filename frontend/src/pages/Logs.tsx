import {
  ArrowLeft,
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  Download,
  FileText,
  Funnel,
  RefreshCw,
  Search,
} from 'lucide-react'
import { Fragment, type ReactNode, useCallback, useEffect, useId, useState } from 'react'
import { Link } from 'react-router'
import { webClient } from '@/api/client'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { EmptyState } from '@/components/ui/empty-state'
import { FilterBar } from '@/components/ui/filter-bar'
import { Input } from '@/components/ui/input'
import { JsonEditor } from '@/components/ui/json-editor'
import { KeyValueList } from '@/components/ui/key-value-list'
import { Sheet, SheetContent, SheetHeader, SheetTitle, SheetTrigger } from '@/components/ui/sheet'
import { Skeleton } from '@/components/ui/skeleton'
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table'
import { Tooltip, TooltipContent, TooltipTrigger } from '@/components/ui/tooltip'
import { useMediaQuery } from '@/hooks/useMediaQuery'
import { PHONE_QUERY } from '@/lib/breakpoints'
import { cn } from '@/lib/utils'
import { showToast } from '@/utils/toast'

interface LogEntry {
  id: number
  api_type: string
  request_data: Record<string, unknown>
  response_data: Record<string, unknown>
  strategy: string
  created_at: string
}

interface LogsResponse {
  logs: LogEntry[]
  total_pages: number
  current_page: number
}

// Below 1024 the calls are list rows; below 768 the dates move into the Filters sheet.
// The test setup answers every media query false, so tests see the table and the inline dates.
const LIST_ROWS = '(max-width: 1023.98px)'

// Hairlines that turn dashed in Analyzer.
const RULE = '[--tw-border-style:var(--rule-style)]'
const MICRO =
  'text-text-3 text-xs leading-4 font-medium tracking-[0.06em] whitespace-nowrap uppercase font-stretch-[90%]'

const HEAD = 'h-7 first:pl-3 last:pr-3'
const CELL = 'py-1 text-xs leading-4 first:pl-3 last:pr-3'

/** A request field as the request carried it, or undefined when it is absent. */
function requestField(data: Record<string, unknown>, key: string): string | undefined {
  return data[key] ? String(data[key]) : undefined
}

/** The fields a log row shows, read with the same presence rules as the source tiles. */
function rowFields(log: LogEntry) {
  const data = log.request_data || {}
  const price = requestField(data, 'price')
  return {
    action: requestField(data, 'action'),
    exchange: requestField(data, 'exchange'),
    symbol: requestField(data, 'symbol'),
    quantity: requestField(data, 'quantity'),
    price: price === '0' ? undefined : price,
    product: requestField(data, 'product'),
    pricetype: requestField(data, 'pricetype'),
    orderid: requestField(data, 'orderid'),
  }
}

/** The server's "2026-12-17 02:33:41 PM" split into its date and its time, both as sent. */
function splitTimestamp(createdAt: string): { date?: string; time: string } {
  const space = createdAt.indexOf(' ')
  if (space < 0) return { time: createdAt }
  return { date: createdAt.slice(0, space), time: createdAt.slice(space + 1) }
}

function Missing() {
  return <span className="text-text-3">--</span>
}

function Value({ children, className }: { children?: string; className?: string }) {
  return children ? <span className={cn('font-mono', className)}>{children}</span> : <Missing />
}

function ActionTag({ action }: { action?: string }) {
  if (!action) return <Missing />
  return (
    <Badge variant={action === 'BUY' ? 'buy' : 'sell'} className="font-mono">
      {action}
    </Badge>
  )
}

function JsonPane({ label, json, height }: { label: string; json: string; height: number }) {
  return (
    <div className="flex min-w-0 flex-col gap-2">
      <h4 className={MICRO}>{label}</h4>
      <div className="border-line bg-surface overflow-hidden rounded-md border" style={{ height }}>
        <JsonEditor value={json} readOnly={true} lineWrapping={false} />
      </div>
    </div>
  )
}

/** The request and the response of one call: side by side in the table, stacked in a list row. */
function JsonPair({ log, sideBySide }: { log: LogEntry; sideBySide: boolean }) {
  const requestJson = JSON.stringify(log.request_data || {}, null, 2)
  const responseJson = JSON.stringify(log.response_data, null, 2)
  const requestLines = requestJson.split('\n').length
  const responseLines = responseJson.split('\n').length
  // Allow up to 70vh height, minimum 120px
  const maxHeight = typeof window !== 'undefined' ? window.innerHeight * 0.7 : 600
  const paneHeight = (lines: number) => Math.min(Math.max(lines * 20 + 24, 120), maxHeight)
  const shared = paneHeight(Math.max(requestLines, responseLines))

  return (
    <div className={cn('grid gap-3', sideBySide ? 'grid-cols-2' : 'grid-cols-1')}>
      <JsonPane
        label="Request Data"
        json={requestJson}
        height={sideBySide ? shared : paneHeight(requestLines)}
      />
      <JsonPane
        label="Response Data"
        json={responseJson}
        height={sideBySide ? shared : paneHeight(responseLines)}
      />
    </div>
  )
}

function PageBand({ actions }: { actions: ReactNode }) {
  return (
    <div
      className={cn(
        'border-line bg-surface flex flex-col gap-3 border-b px-3 py-3 md:min-h-12 md:flex-row md:items-center md:gap-4 md:py-2 xl:px-4',
        RULE
      )}
    >
      <h1 className="sr-only">Live Trading Logs</h1>
      <div className="flex min-w-0 flex-1 items-center gap-2">
        <Button asChild variant="ghost" size="icon-sm" className="-ml-1 max-md:size-11">
          <Link to="/logs" aria-label="Back to Logs">
            <ArrowLeft />
          </Link>
        </Button>
        <p className="text-text-2 min-w-0 text-sm leading-5 md:truncate">
          View and search your real-time API trading logs
        </p>
      </div>
      <div className="grid auto-cols-fr grid-flow-col gap-2 md:flex md:shrink-0 md:items-center">
        {actions}
      </div>
    </div>
  )
}

function TableHeadRow() {
  return (
    <TableRow className="hover:bg-transparent">
      <TableHead className={cn(HEAD, 'w-8')}>
        <span className="sr-only">View Request/Response Data</span>
      </TableHead>
      <TableHead className={cn(HEAD, 'w-42')}>Timestamp</TableHead>
      <TableHead className={cn(HEAD, 'w-32')}>API Type</TableHead>
      <TableHead className={cn(HEAD, 'hidden w-36 xl:table-cell')}>Source</TableHead>
      <TableHead className={cn(HEAD, 'w-14')}>Action</TableHead>
      <TableHead className={cn(HEAD, 'w-58')}>Symbol</TableHead>
      <TableHead className={cn(HEAD, 'w-16 text-right')}>Quantity</TableHead>
      <TableHead className={cn(HEAD, 'w-22 text-right')}>Price</TableHead>
      <TableHead className={cn(HEAD, 'w-14')}>Product</TableHead>
      <TableHead className={cn(HEAD, 'w-20')}>Price Type</TableHead>
      <TableHead className={cn(HEAD, 'hidden w-32 xl:table-cell')}>Order ID</TableHead>
    </TableRow>
  )
}

export default function LogsPage() {
  const [logs, setLogs] = useState<LogEntry[]>([])
  const [totalPages, setTotalPages] = useState(1)
  const [currentPage, setCurrentPage] = useState(1)
  const [isLoading, setIsLoading] = useState(true)
  const [isRefreshing, setIsRefreshing] = useState(false)

  // Filters
  const [startDate, setStartDate] = useState('')
  const [endDate, setEndDate] = useState('')
  const [searchQuery, setSearchQuery] = useState('')

  // Expanded log entries
  const [expandedLogs, setExpandedLogs] = useState<Set<number>>(new Set())

  const listRows = useMediaQuery(LIST_ROWS)
  const phone = useMediaQuery(PHONE_QUERY)
  const [filtersOpen, setFiltersOpen] = useState(false)
  const dateFilterNote = useId()

  const fetchLogs = useCallback(
    async (page: number = 1) => {
      try {
        const params = new URLSearchParams()
        params.append('page', page.toString())
        if (startDate) params.append('start_date', startDate)
        if (endDate) params.append('end_date', endDate)
        if (searchQuery) params.append('search', searchQuery)

        const response = await webClient.get<LogsResponse>(`/logs/?${params.toString()}`, {
          headers: {
            'X-Requested-With': 'XMLHttpRequest',
          },
        })

        setLogs(Array.isArray(response.data.logs) ? response.data.logs : [])
        setTotalPages(response.data.total_pages || 1)
        setCurrentPage(response.data.current_page || 1)
      } catch (_error) {
        showToast.error('Failed to load logs', 'monitoring')
      } finally {
        setIsLoading(false)
        setIsRefreshing(false)
      }
    },
    [startDate, endDate, searchQuery]
  )

  useEffect(() => {
    fetchLogs()
  }, [fetchLogs])

  // Debounced search
  useEffect(() => {
    const timer = setTimeout(() => {
      if (!isLoading) {
        setCurrentPage(1)
        fetchLogs(1)
      }
    }, 300)

    return () => clearTimeout(timer)
    // eslint-disable-next-line react-hooks/exhaustive-deps
    // react-doctor-disable-next-line react-doctor/prefer-use-effect-event -- fetchLogs changes exactly when a filter changes, and that change is what restarts this debounce
  }, [fetchLogs, isLoading])

  const handleRefresh = async () => {
    setIsRefreshing(true)
    await fetchLogs(currentPage)
    showToast.success('Logs refreshed', 'monitoring')
  }

  const handleExport = () => {
    const params = new URLSearchParams()
    if (startDate) params.append('start_date', startDate)
    if (endDate) params.append('end_date', endDate)
    if (searchQuery) params.append('search', searchQuery)

    window.open(`/logs/export?${params.toString()}`, '_blank')
  }

  const handleDateChange = () => {
    setCurrentPage(1)
    fetchLogs(1)
  }

  const toggleExpanded = (logId: number) => {
    setExpandedLogs((prev) => {
      const newSet = new Set(prev)
      if (newSet.has(logId)) {
        newSet.delete(logId)
      } else {
        newSet.add(logId)
      }
      return newSet
    })
  }

  const renderPagination = () => {
    if (totalPages <= 1) return null

    const pages: (number | string)[] = []
    const maxVisiblePages = 5

    if (totalPages <= maxVisiblePages) {
      for (let i = 1; i <= totalPages; i++) {
        pages.push(i)
      }
    } else {
      pages.push(1)
      if (currentPage > 3) {
        pages.push('gap-start')
      }
      for (
        let i = Math.max(2, currentPage - 1);
        i <= Math.min(totalPages - 1, currentPage + 1);
        i++
      ) {
        if (!pages.includes(i)) {
          pages.push(i)
        }
      }
      if (currentPage < totalPages - 2) {
        pages.push('gap-end')
      }
      if (!pages.includes(totalPages)) {
        pages.push(totalPages)
      }
    }

    return (
      <nav
        aria-label="Pagination"
        className={cn(
          'border-line flex min-h-10 items-center justify-center gap-1 border-t px-3 py-1.5 max-md:py-2',
          RULE
        )}
      >
        <Button
          variant="outline"
          size="icon-sm"
          className="max-md:h-11 max-md:w-9"
          onClick={() => fetchLogs(currentPage - 1)}
          disabled={currentPage <= 1}
          aria-label="Previous page"
        >
          <ChevronLeft />
        </Button>
        {pages.map((page) => (
          <Button
            // A page number, or one of the two gaps, each named for its side.
            key={page}
            variant={page === currentPage ? 'secondary' : 'ghost'}
            size="sm"
            className={cn(
              'min-w-7 px-1.5 font-mono max-md:h-11 max-md:min-w-9',
              page === currentPage && 'text-foreground',
              typeof page !== 'number' && 'disabled:opacity-100 text-text-3'
            )}
            aria-current={page === currentPage ? 'page' : undefined}
            onClick={() => typeof page === 'number' && fetchLogs(page)}
            disabled={typeof page !== 'number'}
          >
            {typeof page === 'number' ? page : '...'}
          </Button>
        ))}
        <Button
          variant="outline"
          size="icon-sm"
          className="max-md:h-11 max-md:w-9"
          onClick={() => fetchLogs(currentPage + 1)}
          disabled={currentPage >= totalPages}
          aria-label="Next page"
        >
          <ChevronRight />
        </Button>
      </nav>
    )
  }

  // The bands keep their place while the first page loads, with every control held off
  // until the answer, as the spinner that stood here before held the whole page.
  const actions = (
    <>
      <Button
        variant="outline"
        className="max-md:h-11"
        onClick={handleRefresh}
        disabled={isLoading || isRefreshing}
      >
        <RefreshCw className={isRefreshing ? 'animate-spin' : ''} />
        Refresh
      </Button>
      <Button className="max-md:h-11" onClick={handleExport} disabled={isLoading}>
        <Download />
        Export to CSV
      </Button>
    </>
  )

  const dateField = (label: string, value: string, onChange: (value: string) => void) => (
    <label className="flex flex-col gap-1.5 md:flex-row md:items-center md:gap-2">
      <span className={MICRO}>{label}</span>
      <Input
        type="date"
        value={value}
        onChange={(e) => onChange(e.target.value)}
        onBlur={handleDateChange}
        disabled={isLoading}
        className="date-input-styled font-mono max-md:h-11 md:w-36"
      />
    </label>
  )

  const searchField = (
    <div className="relative min-w-0 flex-1 md:w-80 md:flex-none">
      <label htmlFor="logs-search" className="sr-only">
        Search
      </label>
      <Search className="text-text-2 pointer-events-none absolute top-1/2 left-2.5 size-4 -translate-y-1/2" />
      <Input
        id="logs-search"
        type="text"
        placeholder="Search logs..."
        value={searchQuery}
        onChange={(e) => setSearchQuery(e.target.value)}
        disabled={isLoading}
        className="pl-8 max-md:h-11"
      />
    </div>
  )

  const datesSet = Boolean(startDate || endDate)

  const filters = phone ? (
    <div className={cn('border-line flex items-center gap-2 border-b px-3 py-3', RULE)}>
      {searchField}
      <Sheet open={filtersOpen} onOpenChange={setFiltersOpen}>
        <SheetTrigger asChild>
          <Button
            variant="outline"
            size="icon-touch"
            className="relative shrink-0"
            aria-label="Filters"
            aria-describedby={datesSet ? dateFilterNote : undefined}
            disabled={isLoading}
          >
            <Funnel />
            {datesSet && (
              <span
                aria-hidden="true"
                className="bg-brand absolute top-2 right-2 size-1.5 rounded-full"
              />
            )}
          </Button>
        </SheetTrigger>
        {/* The dot's words, kept out of the trigger's name "Filters". */}
        {datesSet && (
          <span id={dateFilterNote} className="sr-only">
            Date filter set
          </span>
        )}
        <SheetContent
          side="bottom"
          aria-describedby={undefined}
          // Radix would start on the first date field, whose blur fetches. Start on Close
          // instead, as the menu sheet does; the sheet keeps focus inside it and hands it
          // back to Filters when it closes.
          onOpenAutoFocus={(event) => {
            event.preventDefault()
            const sheet = event.currentTarget as HTMLElement
            ;(sheet.querySelector<HTMLElement>('[data-slot="sheet-close"]') ?? sheet).focus()
          }}
          className="gap-0 pb-6"
        >
          <SheetHeader className="min-h-14 justify-center px-4 py-3 pr-14">
            <SheetTitle>Filters</SheetTitle>
          </SheetHeader>
          <div className="grid grid-cols-2 gap-3 px-4">
            {dateField('Start Date', startDate, setStartDate)}
            {dateField('End Date', endDate, setEndDate)}
          </div>
        </SheetContent>
      </Sheet>
    </div>
  ) : (
    <FilterBar>
      <span className={MICRO}>Filters</span>
      {dateField('Start Date', startDate, setStartDate)}
      {dateField('End Date', endDate, setEndDate)}
      {searchField}
    </FilterBar>
  )

  const emptyState = (
    <EmptyState icon={FileText} title="No logs found for the selected date range" description="" />
  )

  const renderTable = () => (
    <Table>
      <TableHeader>
        <TableHeadRow />
      </TableHeader>
      <TableBody>
        {isLoading ? (
          Array.from({ length: 12 }, (_, row) => (
            // react-doctor-disable-next-line react-doctor/no-array-index-as-key -- placeholder rows with no content of their own
            <TableRow key={row} className="hover:bg-transparent">
              <TableCell className={cn(CELL, 'h-7')} />
              <TableCell className={CELL}>
                <Skeleton className="h-3 w-36" />
              </TableCell>
              <TableCell className={CELL}>
                <Skeleton className="h-3 w-20" />
              </TableCell>
              <TableCell className={cn(CELL, 'hidden xl:table-cell')}>
                <Skeleton className="h-3 w-20" />
              </TableCell>
              <TableCell className={CELL}>
                <Skeleton className="h-3 w-8" />
              </TableCell>
              <TableCell className={CELL}>
                <Skeleton className="h-3 w-32" />
              </TableCell>
              <TableCell className={CELL}>
                <Skeleton className="ml-auto h-3 w-8" />
              </TableCell>
              <TableCell className={CELL}>
                <Skeleton className="ml-auto h-3 w-12" />
              </TableCell>
              <TableCell className={CELL}>
                <Skeleton className="h-3 w-8" />
              </TableCell>
              <TableCell className={CELL}>
                <Skeleton className="h-3 w-12" />
              </TableCell>
              <TableCell className={cn(CELL, 'hidden xl:table-cell')}>
                <Skeleton className="h-3 w-24" />
              </TableCell>
            </TableRow>
          ))
        ) : logs.length === 0 ? (
          <TableRow className="hover:bg-transparent">
            <TableCell colSpan={11} className="p-0">
              {emptyState}
            </TableCell>
          </TableRow>
        ) : (
          logs.map((log) => {
            const isExpanded = expandedLogs.has(log.id)
            const fields = rowFields(log)
            return (
              <Fragment key={log.id}>
                <TableRow data-state={isExpanded ? 'selected' : undefined}>
                  <TableCell className={cn(CELL, 'py-0.5')}>
                    <Tooltip>
                      <TooltipTrigger asChild>
                        <Button
                          variant="ghost"
                          size="icon-xs"
                          aria-label="View Request/Response Data"
                          aria-expanded={isExpanded}
                          onClick={() => toggleExpanded(log.id)}
                        >
                          {isExpanded ? <ChevronDown /> : <ChevronRight />}
                        </Button>
                      </TooltipTrigger>
                      <TooltipContent>View Request/Response Data</TooltipContent>
                    </Tooltip>
                  </TableCell>
                  <TableCell className={cn(CELL, 'text-text-2 font-mono')}>
                    {log.created_at}
                  </TableCell>
                  <TableCell className={CELL}>
                    <Badge variant="secondary" className="font-mono">
                      {log.api_type}
                    </Badge>
                  </TableCell>
                  <TableCell className={cn(CELL, 'hidden xl:table-cell')}>
                    <span className="block max-w-36 truncate" title={log.strategy}>
                      {log.strategy}
                    </span>
                  </TableCell>
                  <TableCell className={CELL}>
                    <ActionTag action={fields.action} />
                  </TableCell>
                  <TableCell className={CELL}>
                    {fields.symbol ? (
                      <span className="inline-flex items-center gap-2">
                        <span className="font-mono font-medium">{fields.symbol}</span>
                        {fields.exchange && (
                          <Badge variant="secondary" className="font-mono">
                            {fields.exchange}
                          </Badge>
                        )}
                      </span>
                    ) : (
                      <Missing />
                    )}
                  </TableCell>
                  <TableCell className={cn(CELL, 'text-right')}>
                    <Value>{fields.quantity}</Value>
                  </TableCell>
                  <TableCell className={cn(CELL, 'text-right')}>
                    <Value>{fields.price}</Value>
                  </TableCell>
                  <TableCell className={CELL}>
                    <Value>{fields.product}</Value>
                  </TableCell>
                  <TableCell className={CELL}>
                    <Value>{fields.pricetype}</Value>
                  </TableCell>
                  <TableCell className={cn(CELL, 'hidden xl:table-cell')}>
                    {fields.orderid ? (
                      <span className="block max-w-32 truncate font-mono" title={fields.orderid}>
                        {fields.orderid}
                      </span>
                    ) : (
                      <Missing />
                    )}
                  </TableCell>
                </TableRow>
                {isExpanded && (
                  <TableRow className="hover:bg-transparent">
                    <TableCell colSpan={11} className="p-3 whitespace-normal">
                      {/* Source and Order ID leave the row below 1280, so they open with the call. */}
                      <KeyValueList
                        className="mb-3 xl:hidden"
                        columns={2}
                        density={28}
                        items={[
                          { label: 'Source', value: log.strategy, mono: false },
                          { label: 'Order ID', value: fields.orderid },
                        ]}
                      />
                      <JsonPair log={log} sideBySide={true} />
                    </TableCell>
                  </TableRow>
                )}
              </Fragment>
            )
          })
        )}
      </TableBody>
    </Table>
  )

  const renderList = () => {
    if (isLoading) {
      return (
        <ul aria-hidden="true">
          {Array.from({ length: 6 }, (_, row) => (
            // react-doctor-disable-next-line react-doctor/no-array-index-as-key -- placeholder rows with no content of their own
            <li key={row} className="border-grid flex flex-col gap-2 border-b px-3 py-3">
              <Skeleton className="h-4 w-48" />
              <Skeleton className="h-3 w-40" />
              <Skeleton className="h-3 w-64" />
            </li>
          ))}
        </ul>
      )
    }
    if (logs.length === 0) return emptyState
    return (
      <ul>
        {logs.map((log) => {
          const isExpanded = expandedLogs.has(log.id)
          const fields = rowFields(log)
          const { date, time } = splitTimestamp(log.created_at)
          return (
            <li
              key={log.id}
              className={cn(
                'border-grid border-b',
                isExpanded && 'bg-pressed shadow-[inset_2px_0_0_0_var(--color-brand)]'
              )}
            >
              <div className="relative flex flex-col gap-1.5 px-3 py-2.5 text-xs leading-4">
                <div className="flex min-w-0 items-center gap-2">
                  {fields.action && <ActionTag action={fields.action} />}
                  <span className="truncate font-mono text-sm leading-5 font-medium">
                    {fields.symbol ?? <Missing />}
                  </span>
                  {fields.exchange && (
                    <Badge variant="secondary" className="font-mono">
                      {fields.exchange}
                    </Badge>
                  )}
                  <span className="text-text-2 ml-auto font-mono whitespace-nowrap">{time}</span>
                  {/* The button's hit area stretches over the whole summary, so a tap anywhere opens the call. */}
                  <Button
                    variant="ghost"
                    size="icon-xs"
                    className="-mr-1 after:absolute after:inset-0"
                    aria-label="View Request/Response Data"
                    aria-expanded={isExpanded}
                    onClick={() => toggleExpanded(log.id)}
                  >
                    {isExpanded ? <ChevronDown /> : <ChevronRight />}
                  </Button>
                </div>
                <div className="flex min-w-0 flex-wrap items-center gap-x-3 gap-y-1">
                  <Badge variant="secondary" className="font-mono">
                    {log.api_type}
                  </Badge>
                  <span className="text-text-2 truncate">{log.strategy}</span>
                  {date && <span className="text-text-3 font-mono">{date}</span>}
                </div>
                <div className="flex flex-wrap gap-x-3 gap-y-1">
                  {(
                    [
                      ['Quantity', fields.quantity],
                      ['Price', fields.price],
                      ['Product', fields.product],
                      ['Price Type', fields.pricetype],
                    ] as const
                  ).map(([label, value]) => (
                    <span key={label} className="whitespace-nowrap">
                      <span className="text-text-3">{label}</span>{' '}
                      <Value className="text-foreground">{value}</Value>
                    </span>
                  ))}
                </div>
                {fields.orderid && (
                  <div className="min-w-0 truncate">
                    <span className="text-text-3">Order ID</span>{' '}
                    <span className="font-mono">{fields.orderid}</span>
                  </div>
                )}
              </div>
              {isExpanded && (
                <div className="px-3 pb-3">
                  <JsonPair log={log} sideBySide={false} />
                </div>
              )}
            </li>
          )
        })}
      </ul>
    )
  }

  return (
    <div data-page-flush className="flex min-w-0 flex-col">
      <PageBand actions={actions} />
      {filters}
      <div aria-busy={isLoading || undefined}>{listRows ? renderList() : renderTable()}</div>

      {/* Pagination */}
      {!isLoading && renderPagination()}
    </div>
  )
}
