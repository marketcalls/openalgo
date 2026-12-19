import { Download, Eye, Funnel, Inbox } from 'lucide-react'
import { type ReactNode, useEffect, useId, useRef, useState } from 'react'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { EmptyState } from '@/components/ui/empty-state'
import { FilterBar } from '@/components/ui/filter-bar'
import { Input } from '@/components/ui/input'
import { JsonEditor } from '@/components/ui/json-editor'
import { Label } from '@/components/ui/label'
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
import { useMediaQuery } from '@/hooks/useMediaQuery'
import { PHONE_QUERY } from '@/lib/breakpoints'
import { cn } from '@/lib/utils'

interface ApiRequest {
  timestamp: string
  api_type: string
  source: string
  symbol?: string
  quantity?: number
  position_size?: number
  orderid?: string
  exchange?: string
  action?: string
  request_data: Record<string, unknown>
  response_data?: Record<string, unknown>
  analysis: {
    issues?: boolean | string[]
    error?: string
    error_type?: string
    warnings?: string[]
  }
}

interface Stats {
  total_requests: number
  issues: {
    total: number
  }
  symbols: string[]
  sources: string[]
}

interface AnalyzerData {
  requests: ApiRequest[]
  stats: Stats
}

// Below 1024 the requests are list rows; below 768 the date form moves into the Filters sheet.
// The test setup answers every media query false, so tests see the table and the inline form.
const LIST_ROWS = '(max-width: 1023.98px)'

// Hairlines that turn dashed in Analyzer.
const RULE = '[--tw-border-style:var(--rule-style)]'
const MICRO =
  'text-text-3 text-xs leading-4 font-medium tracking-[0.06em] whitespace-nowrap uppercase font-stretch-[90%]'

const HEAD = 'h-7 first:pl-3 last:pr-3'

// One placeholder bar per column while requests load, sized like the column's usual content.
const SKELETON_COLUMNS = [
  ['timestamp', 'w-32'],
  ['api-type', 'w-20'],
  ['source', 'w-20'],
  ['details', 'w-40'],
  ['exchange', 'w-8'],
  ['action', 'w-8'],
  ['status', 'w-14'],
  ['view', 'w-12'],
] as const
const CELL = 'py-1 text-xs leading-4 first:pl-3 last:pr-3'

function Missing() {
  return <span className="text-text-3">--</span>
}

/** The Details cell: the same words the page has always built, with the symbol and ids in mono. */
function RequestDetails({ request }: { request: ApiRequest }) {
  if (request.api_type === 'cancelorder') {
    return (
      <span>
        <span className="text-text-2">OrderID: </span>
        <span className="font-mono">{`${request.orderid}`}</span>
      </span>
    )
  }

  const quantity = request.quantity ? ` (${request.quantity})` : ''
  const size =
    request.api_type === 'placesmartorder' && request.position_size
      ? ` [Size: ${request.position_size}]`
      : ''
  if (!request.symbol && !quantity && !size) return <Missing />
  return (
    <span>
      {request.symbol && <span className="font-mono font-medium">{request.symbol}</span>}
      <span className="text-text-2">
        {quantity}
        {size}
      </span>
    </span>
  )
}

function ExchangeTag({ exchange }: { exchange?: string }) {
  if (!exchange) return <Missing />
  return (
    <Badge variant="secondary" className="font-mono">
      {exchange}
    </Badge>
  )
}

function ActionTag({ action }: { action?: string }) {
  if (!action) return <Missing />
  return (
    <Badge variant={action === 'BUY' ? 'buy' : 'sell'} className="font-mono">
      {action}
    </Badge>
  )
}

function StatusPill({ request }: { request: ApiRequest }) {
  return request.analysis.issues ? (
    <Badge variant="status-failed">Error</Badge>
  ) : (
    <Badge variant="status-done">Success</Badge>
  )
}

function StatCell({
  label,
  value,
  caption,
  className,
}: {
  label: string
  value: ReactNode
  caption: string
  className?: string
}) {
  return (
    <div
      className={cn(
        'border-line flex min-w-0 flex-col gap-1 border-r border-b px-3 py-3 xl:px-4',
        RULE
      )}
    >
      <span className={cn(MICRO, 'truncate')}>{label}</span>
      <div className={cn('text-foreground font-mono text-lg leading-6 font-medium', className)}>
        {value}
      </div>
      <span className="text-text-3 truncate text-xs leading-4">{caption}</span>
    </div>
  )
}

export default function Analyzer() {
  const [data, setData] = useState<AnalyzerData | null>(null)
  const [isLoading, setIsLoading] = useState(true)
  const [startDate, setStartDate] = useState('')
  const [endDate, setEndDate] = useState('')
  const [selectedRequest, setSelectedRequest] = useState<ApiRequest | null>(null)
  const [showDetailsDialog, setShowDetailsDialog] = useState(false)

  const listRows = useMediaQuery(LIST_ROWS)
  const phone = useMediaQuery(PHONE_QUERY)
  const [filtersOpen, setFiltersOpen] = useState(false)
  const dateFilterNote = useId()

  // biome-ignore lint/correctness/useExhaustiveDependencies: one-time data load on mount; subsequent fetches are triggered explicitly by the filter form // react-doctor-disable-next-line react-doctor/no-fetch-in-effect -- runs once on mount, and fetchData lets only the newest request (dataRequest) fill the page, so a slow first load cannot overwrite a filter applied after it
  useEffect(() => {
    fetchData()
  }, [])

  // Only the newest request may fill the page: a slow first load answering
  // after a filter was applied would otherwise put the unfiltered list back.
  const dataRequest = useRef(0)
  const fetchData = async (start?: string, end?: string) => {
    const request = ++dataRequest.current
    setIsLoading(true)
    try {
      const params = new URLSearchParams()
      if (start) params.append('start_date', start)
      if (end) params.append('end_date', end)

      const url = params.toString() ? `/analyzer/api/data?${params}` : '/analyzer/api/data'

      const response = await fetch(url, {
        credentials: 'include',
      })

      if (response.ok) {
        const result = await response.json()
        if (result.status === 'success' && request === dataRequest.current) {
          setData(result.data)
        }
      }
    } catch (_error) {
    } finally {
      if (request === dataRequest.current) setIsLoading(false)
    }
  }

  const handleFilter = (e: React.FormEvent) => {
    e.preventDefault()
    fetchData(startDate, endDate)
  }

  const handleExport = () => {
    const params = new URLSearchParams()
    if (startDate) params.append('start_date', startDate)
    if (endDate) params.append('end_date', endDate)

    const url = params.toString() ? `/analyzer/export?${params}` : '/analyzer/export'
    window.location.href = url
  }

  const viewDetails = (request: ApiRequest) => {
    setSelectedRequest(request)
    setShowDetailsDialog(true)
  }

  // Clean request data for display (remove apikey)
  const cleanRequestData = (data: Record<string, unknown>): Record<string, unknown> => {
    const cleaned = { ...data }
    delete cleaned.apikey
    return cleaned
  }

  const stats = data?.stats
  const requests = data?.requests || []

  // The form keeps its place while requests load, held off as the spinner that stood here held the page.
  const dateField = (
    id: string,
    label: string,
    value: string,
    onChange: (value: string) => void
  ) => (
    <div className="flex flex-col gap-1.5 md:flex-row md:items-center md:gap-2">
      <Label htmlFor={id} className={MICRO}>
        {label}
      </Label>
      <Input
        id={id}
        type="date"
        value={value}
        onChange={(e) => onChange(e.target.value)}
        disabled={isLoading}
        className="date-input-styled font-mono max-md:h-11 md:w-36"
      />
    </div>
  )

  const filterButtons = (
    <>
      <Button type="submit" className="max-md:h-11" disabled={isLoading}>
        <Funnel />
        Filter
      </Button>
      <Button
        type="button"
        variant="secondary"
        className="max-md:h-11"
        onClick={handleExport}
        disabled={isLoading}
      >
        <Download />
        Export CSV
      </Button>
    </>
  )

  const datesSet = Boolean(startDate || endDate)

  const filters = phone ? (
    <div className={cn('border-line border-b px-3 py-1.5', RULE)}>
      <Sheet open={filtersOpen} onOpenChange={setFiltersOpen}>
        <SheetTrigger asChild>
          <Button
            variant="outline"
            size="touch"
            className="relative"
            aria-describedby={datesSet ? dateFilterNote : undefined}
            disabled={isLoading}
          >
            <Funnel />
            Filters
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
          // Start on Close, as the menu sheet does, rather than on a date field; the
          // sheet keeps focus inside it and hands it back to Filters when it closes.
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
          <form
            onSubmit={(e) => {
              handleFilter(e)
              setFiltersOpen(false)
            }}
            className="flex flex-col gap-3 px-4"
          >
            <div className="grid grid-cols-2 gap-3">
              {dateField('start_date', 'Start Date', startDate, setStartDate)}
              {dateField('end_date', 'End Date', endDate, setEndDate)}
            </div>
            <div className="grid grid-cols-2 gap-3 pt-1">{filterButtons}</div>
          </form>
        </SheetContent>
      </Sheet>
    </div>
  ) : (
    <form onSubmit={handleFilter}>
      <FilterBar>
        <span className={MICRO}>Filters</span>
        {dateField('start_date', 'Start Date', startDate, setStartDate)}
        {dateField('end_date', 'End Date', endDate, setEndDate)}
        <div className="flex items-center gap-2">{filterButtons}</div>
      </FilterBar>
    </form>
  )

  const statValue = (value: number | undefined) =>
    isLoading ? <Skeleton className="my-1 h-4 w-10" /> : value === undefined ? '--' : value

  const emptyState = <EmptyState icon={Inbox} title="No requests found" description="" />

  const viewButton = (request: ApiRequest, stretch: boolean) => (
    <Button
      variant={stretch ? 'ghost' : 'secondary'}
      size={stretch ? 'sm' : 'xs'}
      className={cn(stretch && 'text-foreground -my-1 -mr-2 after:absolute after:inset-0')}
      onClick={() => viewDetails(request)}
    >
      <Eye />
      View
    </Button>
  )

  const renderTable = () => (
    <Table>
      <TableHeader>
        <TableRow className="hover:bg-transparent">
          <TableHead className={cn(HEAD, 'w-38')}>Timestamp</TableHead>
          <TableHead className={cn(HEAD, 'w-32')}>API Type</TableHead>
          <TableHead className={cn(HEAD, 'w-32')}>Source</TableHead>
          <TableHead className={HEAD}>Details</TableHead>
          <TableHead className={cn(HEAD, 'w-22')}>Exchange</TableHead>
          <TableHead className={cn(HEAD, 'w-14')}>Action</TableHead>
          <TableHead className={cn(HEAD, 'w-24')}>Status</TableHead>
          <TableHead className={cn(HEAD, 'w-18')}>View</TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        {isLoading ? (
          Array.from({ length: 12 }, (_, row) => (
            // react-doctor-disable-next-line react-doctor/no-array-index-as-key -- placeholder rows with no content of their own
            <TableRow key={row} className="hover:bg-transparent">
              {SKELETON_COLUMNS.map(([column, width]) => (
                <TableCell key={column} className={cn(CELL, 'h-7')}>
                  <Skeleton className={cn('h-3', width)} />
                </TableCell>
              ))}
            </TableRow>
          ))
        ) : requests.length === 0 ? (
          <TableRow className="hover:bg-transparent">
            <TableCell colSpan={8} className="p-0">
              {emptyState}
            </TableCell>
          </TableRow>
        ) : (
          requests.map((request, index) => (
            // react-doctor-disable-next-line react-doctor/no-array-index-as-key -- a row holds no state: every cell renders from its request, and View is handed the request object itself, not the position
            <TableRow key={index}>
              <TableCell className={cn(CELL, 'text-text-2 font-mono')}>
                {request.timestamp}
              </TableCell>
              <TableCell className={CELL}>
                <Badge variant="secondary" className="font-mono">
                  {request.api_type}
                </Badge>
              </TableCell>
              <TableCell className={CELL}>
                <Badge
                  variant="secondary"
                  className="block max-w-[120px] truncate"
                  title={request.source}
                >
                  {request.source}
                </Badge>
              </TableCell>
              <TableCell className={CELL}>
                <RequestDetails request={request} />
              </TableCell>
              <TableCell className={CELL}>
                <ExchangeTag exchange={request.exchange} />
              </TableCell>
              <TableCell className={CELL}>
                <ActionTag action={request.action} />
              </TableCell>
              <TableCell className={CELL}>
                <StatusPill request={request} />
              </TableCell>
              <TableCell className={cn(CELL, 'py-0.5')}>{viewButton(request, false)}</TableCell>
            </TableRow>
          ))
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
              <Skeleton className="h-3 w-64" />
            </li>
          ))}
        </ul>
      )
    }
    if (requests.length === 0) return emptyState
    return (
      <ul>
        {requests.map((request, index) => (
          // react-doctor-disable-next-line react-doctor/no-array-index-as-key -- a row holds no state: every line renders from its request, and View is handed the request object itself, not the position
          <li key={index} className="border-grid border-b">
            {/* View's hit area stretches over the row, so a tap anywhere opens the request. */}
            <div className="relative flex flex-col gap-1.5 px-3 py-2.5 text-xs leading-4">
              <div className="flex min-w-0 items-center gap-2">
                <StatusPill request={request} />
                <Badge variant="secondary" className="font-mono">
                  {request.api_type}
                </Badge>
                <span className="text-text-3 ml-auto font-mono whitespace-nowrap">
                  {request.timestamp}
                </span>
              </div>
              <div className="flex min-w-0 items-center gap-2">
                <div className="flex min-w-0 flex-1 flex-wrap items-center gap-x-3 gap-y-1">
                  <RequestDetails request={request} />
                  {request.exchange && <ExchangeTag exchange={request.exchange} />}
                  {request.action && <ActionTag action={request.action} />}
                  <span className="text-text-2 truncate">{request.source}</span>
                </div>
                {viewButton(request, true)}
              </div>
            </div>
          </li>
        ))}
      </ul>
    )
  }

  return (
    <div data-page-flush className="flex min-w-0 flex-col">
      <div
        className={cn(
          'border-line bg-surface flex items-center border-b px-3 py-3 md:min-h-12 md:py-2 xl:px-4',
          RULE
        )}
      >
        <h1 className="sr-only">Sandbox Request Monitor</h1>
        <p className="text-text-2 min-w-0 text-sm leading-5 md:truncate">
          Review and validate your sandbox API requests before going live
        </p>
      </div>

      {filters}

      {/* Stats: the right hairline of the last column is clipped. */}
      <div className="overflow-hidden">
        <div className="-mr-px grid grid-cols-2 lg:grid-cols-4">
          <StatCell
            label="Total Requests"
            value={statValue(stats?.total_requests)}
            caption="Last 24 hours"
          />
          <StatCell
            label="Issues Found"
            value={statValue(stats?.issues.total)}
            caption="Needs Attention"
            className="text-warning"
          />
          <StatCell
            label="Unique Symbols"
            value={statValue(stats?.symbols.length)}
            caption="Tracked"
          />
          <StatCell
            label="Active Sources"
            value={statValue(stats?.sources.length)}
            caption="Connected"
          />
        </div>
      </div>

      <div aria-busy={isLoading || undefined}>{listRows ? renderList() : renderTable()}</div>

      {/* Request Details Dialog: a full-height sheet on phones. */}
      <Dialog open={showDetailsDialog} onOpenChange={setShowDetailsDialog}>
        <DialogContent className="w-[calc(100vw-4rem)] max-w-none p-5 sm:max-w-none max-md:top-auto max-md:bottom-0 max-md:h-[calc(100dvh-3rem)] max-md:w-full max-md:translate-y-0 max-md:content-start max-md:rounded-b-none max-md:p-4">
          <DialogHeader>
            <DialogTitle>Request Details</DialogTitle>
          </DialogHeader>
          {selectedRequest &&
            (() => {
              const requestJson = JSON.stringify(
                cleanRequestData(selectedRequest.request_data),
                null,
                2
              )
              const responseJson = JSON.stringify(
                selectedRequest.response_data || selectedRequest.analysis,
                null,
                2
              )
              const requestLines = requestJson.split('\n').length
              const responseLines = responseJson.split('\n').length
              const maxLines = Math.max(requestLines, responseLines)
              // Allow up to 70vh height
              const height = Math.min(Math.max(maxLines * 20 + 24, 200), window.innerHeight * 0.7)
              // The editor grows to its content, so the pane host is what scrolls. Side by
              // side the panes share the taller one's height. Stacked below 1024, each pane
              // takes its own content's height, wrapped lines included, until 60vh or the
              // dialog body's 85vh limit stops it.
              const paneStyle = listRows ? undefined : { height }
              const paneHost = cn(
                'border-line bg-surface overflow-auto rounded-md border',
                listRows && 'max-h-[60vh]'
              )

              return (
                <div className="grid max-h-[85vh] grid-cols-1 gap-4 overflow-y-auto lg:grid-cols-2">
                  <div className="flex min-w-0 flex-col gap-2 overflow-hidden">
                    <h4 className={MICRO}>Request Data</h4>
                    <div className={paneHost} style={paneStyle}>
                      <JsonEditor value={requestJson} readOnly={true} lineWrapping={phone} />
                    </div>
                  </div>
                  <div className="flex min-w-0 flex-col gap-2 overflow-hidden">
                    <h4 className={MICRO}>Response Data</h4>
                    <div className={paneHost} style={paneStyle}>
                      <JsonEditor value={responseJson} readOnly={true} lineWrapping={phone} />
                    </div>
                  </div>
                </div>
              )
            })()}
        </DialogContent>
      </Dialog>
    </div>
  )
}
