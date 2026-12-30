import { Download, Funnel, Inbox, RefreshCw, SlidersHorizontal } from 'lucide-react'
import { useCallback, useEffect, useMemo, useState } from 'react'
import { tradingApi } from '@/api/trading'
import {
  ActiveFiltersRow,
  BookError,
  FilterChip,
  FilterDot,
  PhoneLabel,
  SortHead,
  StateRow,
  SummaryStrip,
} from '@/components/books-b/BookParts'
import {
  FILTER_GROUP_LABEL,
  MISSING,
  PHONE_TOOL,
  PIN_SYMBOL,
  PINNED_CELL,
  PINNED_HEAD,
  REFLOW_ROW,
  RULE,
  SKELETON_REFLOW_ROW,
  SORT_BAR_HIDE,
  SORT_BAR_ROW,
  sideVariant,
  TABLET_TOOL,
} from '@/components/books-b/bookStyles'
import {
  SenderTag,
  StrategiesNotRead,
  StrategyFilter,
} from '@/components/books-b/OrderStrategyParts'
import { nameOf, senderOf, useOrderStrategies } from '@/components/books-b/useOrderStrategies'
import { ChartSymbolLink } from '@/components/trading/ChartSymbolLink'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { SkeletonRows } from '@/components/ui/data-parts'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from '@/components/ui/dialog'
import { EmptyState } from '@/components/ui/empty-state'
import { Label } from '@/components/ui/label'
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table'
import { useOrderEventRefresh } from '@/hooks/useOrderEventRefresh'
import { useSupportedExchanges } from '@/hooks/useSupportedExchanges'
import { keyedRows } from '@/lib/rowKeys'
import { cn, makeFormatCurrency, sanitizeCSV } from '@/lib/utils'
import { useAuthStore } from '@/stores/authStore'
import { onModeChange } from '@/stores/themeStore'
import type { Trade } from '@/types/trading'
import { showToast } from '@/utils/toast'

interface FilterState {
  action: string[]
  exchange: string[]
  product: string[]
  /** Who sent the order, as `lib/positionStrategies` writes holders. */
  strategy: string[]
}

const NO_FILTERS: FilterState = { action: [], exchange: [], product: [], strategy: [] }

// Sort configuration types
type SortKey = 'timestamp' | 'symbol' | 'action'
interface SortConfig {
  key: SortKey
  direction: 'asc' | 'desc'
}

/**
 * Helper to convert various broker timestamp formats into a sortable number.
 * Ensures chronological accuracy for non-ISO formats.
 */
function parseTimestamp(timestamp: string): number {
  if (!timestamp) return 0

  let date = new Date(timestamp)

  // If invalid, try "HH:MM:SS DD-MM-YYYY" (Flattrade/Shoonya/Zebu/Firstock norentm format)
  if (Number.isNaN(date.getTime())) {
    const norentm = timestamp.match(/^(\d{2}:\d{2}:\d{2})\s+(\d{2})-(\d{2})-(\d{4})$/)
    if (norentm) {
      date = new Date(`${norentm[4]}-${norentm[3]}-${norentm[2]}T${norentm[1]}`)
    }
  }

  // If invalid, try "DD-MM-YYYY HH:MM:SS"
  if (Number.isNaN(date.getTime())) {
    const ddmmyyyy = timestamp.match(/^(\d{2})-(\d{2})-(\d{4})\s+(\d{2}:\d{2}:\d{2})$/)
    if (ddmmyyyy) {
      date = new Date(`${ddmmyyyy[3]}-${ddmmyyyy[2]}-${ddmmyyyy[1]}T${ddmmyyyy[4]}`)
    }
  }

  return date.getTime() || 0
}

function formatTime(timestamp: string): string {
  if (!timestamp) return MISSING

  const timeValue = parseTimestamp(timestamp)
  if (timeValue === 0) {
    // Last resort: extract HH:MM:SS if embedded in the string
    const timeMatch = timestamp.match(/(\d{2}:\d{2}:\d{2})/)
    return timeMatch ? timeMatch[1] : timestamp
  }

  const date = new Date(timeValue)
  return date.toLocaleTimeString('en-IN', {
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
  })
}

/*
 * Below 768 a trade reads in four lines: symbol and side, then its value;
 * the tags and quantity, then the price; the strategy; the order id, then the
 * time.
 */
const ROW = cn(REFLOW_ROW, 'max-md:before:order-[4] max-md:after:order-[9]')

export default function TradeBook() {
  const { apiKey, user } = useAuthStore()
  const { isCrypto } = useSupportedExchanges()
  const formatCurrency = useMemo(() => makeFormatCurrency(user?.broker), [user?.broker])
  const [trades, setTrades] = useState<Trade[]>([])
  const [isLoading, setIsLoading] = useState(true)
  const [isRefreshing, setIsRefreshing] = useState(false)
  const [error, setError] = useState<string | null>(null)

  // Filter state
  const [filters, setFilters] = useState<FilterState>(NO_FILTERS)
  const { senders, read: readStrategies } = useOrderStrategies('trades')
  const [settingsOpen, setSettingsOpen] = useState(false)

  // Sort state - Default: most recent first
  const [sortConfig, setSortConfig] = useState<SortConfig>({
    key: 'timestamp',
    direction: 'desc',
  })

  // Filter and Sort trades
  const sortedAndFilteredTrades = useMemo(() => {
    // 1. Filter Logic
    const filtered = trades.filter((trade) => {
      if (filters.action.length > 0 && !filters.action.includes(trade.action)) return false
      if (filters.exchange.length > 0 && !filters.exchange.includes(trade.exchange)) return false
      if (filters.product.length > 0 && !filters.product.includes(trade.product)) return false
      if (filters.strategy.length > 0) {
        // A trade whose strategy is not known stays in view.
        const sender = senderOf(trade, senders)
        if (sender !== null && !filters.strategy.includes(sender)) return false
      }
      return true
    })

    // 2. Sort Logic
    return [...filtered].sort((a, b) => {
      const aValue = a[sortConfig.key]
      const bValue = b[sortConfig.key]

      if (sortConfig.key === 'timestamp') {
        const aTime = parseTimestamp(aValue as string)
        const bTime = parseTimestamp(bValue as string)
        return sortConfig.direction === 'asc' ? aTime - bTime : bTime - aTime
      }

      // Standard alphabetical sort for Symbol and Action
      if (aValue < bValue) return sortConfig.direction === 'asc' ? -1 : 1
      if (aValue > bValue) return sortConfig.direction === 'asc' ? 1 : -1
      return 0
    })
  }, [trades, filters, senders, sortConfig])

  const requestSort = (key: SortKey) => {
    setSortConfig((prev) => ({
      key,
      direction: prev.key === key && prev.direction === 'asc' ? 'desc' : 'asc',
    }))
  }

  const hasActiveFilters =
    filters.action.length > 0 ||
    filters.exchange.length > 0 ||
    filters.product.length > 0 ||
    filters.strategy.length > 0

  const toggleFilter = (type: keyof FilterState, value: string) => {
    setFilters((prev) => {
      const arr = prev[type]
      const index = arr.indexOf(value)
      if (index > -1) {
        return { ...prev, [type]: arr.filter((v) => v !== value) }
      }
      return { ...prev, [type]: [...arr, value] }
    })
  }

  const clearFilters = () => {
    setFilters(NO_FILTERS)
  }

  const fetchTrades = useCallback(
    async (showRefresh = false) => {
      if (!apiKey) {
        setIsLoading(false)
        return
      }

      if (showRefresh) setIsRefreshing(true)

      try {
        const response = await tradingApi.getTrades(apiKey)
        if (response.status === 'success' && response.data) {
          setTrades(response.data)
          readStrategies(response.mode === 'analyze' ? 'sandbox' : 'live', response.data)
          setError(null)
        } else {
          setError(response.message || 'Failed to fetch trades')
        }
      } catch {
        setError('Failed to fetch trades')
      } finally {
        setIsLoading(false)
        setIsRefreshing(false)
      }
    },
    [apiKey, readStrategies]
  )

  useEffect(() => {
    fetchTrades()
  }, [fetchTrades])

  // Refresh on order events instead of polling
  useOrderEventRefresh(fetchTrades, {
    events: ['order_event', 'analyzer_update', 'close_position_event'],
  })

  // Listen for mode changes (live/analyze) and refresh data
  useEffect(() => {
    const unsubscribe = onModeChange(() => {
      fetchTrades()
    })
    return () => unsubscribe()
  }, [fetchTrades])

  const nameOfSender = (trade: Trade) => {
    const sender = senderOf(trade, senders)
    return sender === null ? '' : nameOf(sender, senders)
  }

  const exportToCSV = () => {
    if (sortedAndFilteredTrades.length === 0) {
      showToast.error('No data to export', 'system')
      return
    }

    try {
      const headers = [
        'Symbol',
        'Exchange',
        ...(isCrypto ? [] : ['Product']),
        'Action',
        'Qty',
        'Price',
        'Trade Value',
        'Order ID',
        'Time',
        'Strategy',
      ]
      const rows = sortedAndFilteredTrades.map((t) => [
        sanitizeCSV(t.symbol),
        sanitizeCSV(t.exchange),
        ...(isCrypto ? [] : [sanitizeCSV(t.product)]),
        sanitizeCSV(t.action),
        sanitizeCSV(t.quantity),
        sanitizeCSV(t.average_price),
        sanitizeCSV(t.trade_value),
        sanitizeCSV(t.orderid),
        sanitizeCSV(t.timestamp),
        sanitizeCSV(nameOfSender(t)),
      ])

      const csv = [headers, ...rows].map((row) => row.join(',')).join('\n')
      const blob = new Blob([csv], { type: 'text/csv' })
      const url = URL.createObjectURL(blob)
      const a = document.createElement('a')
      a.href = url
      const filename = `tradebook_${new Date().toISOString().split('T')[0]}.csv`
      a.download = filename
      a.click()
      URL.revokeObjectURL(url)
      showToast.success(`Downloaded ${filename}`, 'clipboard')
    } catch {
      showToast.error('Failed to export CSV', 'system')
    }
  }

  const stats = {
    total: sortedAndFilteredTrades.length,
    buyTrades: sortedAndFilteredTrades.filter((t) => t.action === 'BUY').length,
    sellTrades: sortedAndFilteredTrades.filter((t) => t.action === 'SELL').length,
  }

  const filterChip = (type: keyof FilterState, value: string, label: string) => (
    <FilterChip
      label={label}
      active={filters[type].includes(value)}
      onToggle={() => toggleFilter(type, value)}
      mono={type !== 'action'}
    />
  )

  const hasRows = !isLoading && !error && sortedAndFilteredTrades.length > 0
  const columnCount = isCrypto ? 9 : 10
  const sortProps = (key: SortKey) => ({
    active: sortConfig.key === key,
    direction: sortConfig.direction,
    onSort: hasRows ? () => requestSort(key) : undefined,
  })
  // The counts follow the rows on show; while none have been read they are unknown.
  const count = (value: number) => (isLoading || error ? MISSING : value)

  return (
    <div data-page-flush className="flex min-w-0 flex-col">
      {/* Header */}
      <div
        className={cn(
          'bg-surface flex min-h-14 items-center gap-3 border-b border-line pr-1.5 pl-3 md:pr-3 xl:px-4',
          RULE
        )}
      >
        {/* The top bar carries the title; the h1 stays for assistive technology. */}
        <h1 className="sr-only">Trade Book</h1>
        <p className="text-text-2 min-w-0 flex-1 truncate text-sm leading-5">
          View your executed trades
        </p>
        <div className="flex shrink-0 items-center gap-1 md:gap-2">
          {/* Settings Button */}
          <Dialog open={settingsOpen} onOpenChange={setSettingsOpen}>
            <DialogTrigger asChild>
              <Button
                variant="secondary"
                className={cn('relative', PHONE_TOOL, TABLET_TOOL)}
                aria-label="Open trade filters"
              >
                <SlidersHorizontal />
                <span className="max-md:sr-only">Filters</span>
                {hasActiveFilters && <FilterDot />}
              </Button>
            </DialogTrigger>
            <DialogContent className="sm:max-w-[448px]">
              <DialogHeader>
                <DialogTitle>Trade Filters</DialogTitle>
                <DialogDescription>
                  {/* Crypto has no product to filter by. */}
                  {isCrypto
                    ? 'Filter trades by action, exchange, or strategy'
                    : 'Filter trades by action, exchange, product, or strategy'}
                </DialogDescription>
              </DialogHeader>

              <div className="space-y-5">
                {/* Action */}
                <div className="space-y-2">
                  <Label className={FILTER_GROUP_LABEL}>Action</Label>
                  <div className="flex flex-wrap gap-2">
                    {filterChip('action', 'BUY', 'Buy')}
                    {filterChip('action', 'SELL', 'Sell')}
                  </div>
                </div>

                {/* Exchange */}
                <div className="space-y-2">
                  <Label className={FILTER_GROUP_LABEL}>Exchange</Label>
                  <div className="flex flex-wrap gap-2">
                    {filterChip('exchange', 'NSE', 'NSE')}
                    {filterChip('exchange', 'BSE', 'BSE')}
                    {filterChip('exchange', 'NFO', 'NFO')}
                    {filterChip('exchange', 'BFO', 'BFO')}
                    {filterChip('exchange', 'MCX', 'MCX')}
                    {filterChip('exchange', 'CDS', 'CDS')}
                  </div>
                </div>

                {/* Product */}
                {!isCrypto && (
                  <div className="space-y-2">
                    <Label className={FILTER_GROUP_LABEL}>Product</Label>
                    <div className="flex flex-wrap gap-2">
                      {filterChip('product', 'CNC', 'CNC')}
                      {filterChip('product', 'MIS', 'MIS')}
                      {filterChip('product', 'NRML', 'NRML')}
                    </div>
                  </div>
                )}

                <StrategyFilter
                  senders={senders}
                  chosen={filters.strategy}
                  onToggle={(sender) => toggleFilter('strategy', sender)}
                />
              </div>

              <DialogFooter>
                <Button variant="ghost" className="max-md:h-11" onClick={clearFilters}>
                  Clear All
                </Button>
                <Button className="max-md:h-11" onClick={() => setSettingsOpen(false)}>
                  Done
                </Button>
              </DialogFooter>
            </DialogContent>
          </Dialog>

          <Button
            variant="outline"
            className={cn(PHONE_TOOL, TABLET_TOOL)}
            onClick={() => fetchTrades(true)}
            disabled={isRefreshing}
            aria-label="Refresh tradebook"
          >
            <RefreshCw className={cn(isRefreshing && 'animate-spin')} />
            <span className="max-md:sr-only">Refresh</span>
          </Button>
          <Button
            variant="outline"
            className={cn(PHONE_TOOL, TABLET_TOOL)}
            onClick={exportToCSV}
            aria-label="Export tradebook to CSV"
          >
            <Download />
            <span className="max-md:sr-only">Export</span>
          </Button>
        </div>
      </div>

      {/* Active Filters Bar */}
      {hasActiveFilters && (
        <ActiveFiltersRow
          mono
          values={[...filters.action, ...filters.exchange, ...(isCrypto ? [] : filters.product)]}
          strategies={filters.strategy.map((id) => ({ id, name: nameOf(id, senders) }))}
          onClear={clearFilters}
          clearLabel="Clear active filters"
        />
      )}
      <StrategiesNotRead what="trades" senders={senders} filtered={filters.strategy.length > 0} />

      {/* The counts follow the filters. */}
      <SummaryStrip
        columns="grid-cols-3"
        items={[
          { label: 'Total Trades', value: count(stats.total) },
          { label: 'Buy Trades', value: count(stats.buyTrades) },
          { label: 'Sell Trades', value: count(stats.sellTrades) },
        ]}
      />

      {/* Trades Table */}
      <Table className="max-md:block">
        <TableHeader className="max-md:block">
          <TableRow className={SORT_BAR_ROW}>
            <SortHead
              label="Symbol"
              {...sortProps('symbol')}
              className={cn('md:w-32', PIN_SYMBOL, PINNED_HEAD)}
            />
            <TableHead className={cn('w-[72px]', SORT_BAR_HIDE)}>Exchange</TableHead>
            {!isCrypto && <TableHead className={cn('w-16', SORT_BAR_HIDE)}>Product</TableHead>}
            <SortHead label="Action" {...sortProps('action')} className="w-[72px]" />
            <TableHead className={cn('w-20 text-right', SORT_BAR_HIDE)}>Qty</TableHead>
            <TableHead className={cn('w-28 text-right', SORT_BAR_HIDE)}>Price</TableHead>
            <TableHead className={cn('w-[136px] text-right', SORT_BAR_HIDE)}>Trade Value</TableHead>
            <TableHead className={SORT_BAR_HIDE}>Strategy</TableHead>
            <TableHead className={cn('w-32', SORT_BAR_HIDE)}>Order ID</TableHead>
            <SortHead label="Time" {...sortProps('timestamp')} className="w-[104px]" />
          </TableRow>
        </TableHeader>
        <TableBody className="max-md:block">
          {isLoading ? (
            <SkeletonRows
              rows={8}
              rowClassName={SKELETON_REFLOW_ROW}
              blockClassName="h-3"
              widths={[
                'w-28',
                'w-9',
                ...(isCrypto ? [] : ['w-9']),
                'w-9',
                'w-8',
                'w-16',
                'w-20',
                'w-20',
                'w-24',
                'w-16',
              ]}
            />
          ) : error ? (
            <StateRow colSpan={columnCount}>
              <BookError message={error} />
            </StateRow>
          ) : sortedAndFilteredTrades.length === 0 ? (
            <StateRow colSpan={columnCount}>
              {hasActiveFilters ? (
                <EmptyState
                  icon={Funnel}
                  title="No trades match your filters"
                  titleAs="p"
                  action={
                    <Button variant="ghost" size="sm" onClick={clearFilters}>
                      Clear Filters
                    </Button>
                  }
                />
              ) : (
                <EmptyState icon={Inbox} title="No trades today" titleAs="p" />
              )}
            </StateRow>
          ) : (
            keyedRows(sortedAndFilteredTrades, (t) => `${t.orderid}-${t.timestamp}`).map(
              ({ key, row: trade }) => (
                <TableRow key={key} className={cn('group/row', ROW)}>
                  <TableCell
                    className={cn('font-medium', PIN_SYMBOL, PINNED_CELL, 'max-md:order-[1]')}
                  >
                    <ChartSymbolLink
                      symbol={trade.symbol}
                      exchange={trade.exchange}
                      className="font-mono"
                    />
                  </TableCell>
                  <TableCell className="max-md:order-[5]">
                    <Badge variant="secondary" className="font-mono">
                      {trade.exchange}
                    </Badge>
                  </TableCell>
                  {!isCrypto && (
                    <TableCell className="max-md:order-[6]">
                      <Badge variant="secondary" className="font-mono">
                        {trade.product}
                      </Badge>
                    </TableCell>
                  )}
                  <TableCell className="max-md:order-[2]">
                    <Badge variant={sideVariant(trade.action)} className="font-mono">
                      {trade.action}
                    </Badge>
                  </TableCell>
                  <TableCell className="text-right font-mono tabular-nums max-md:order-[7]">
                    <PhoneLabel>Qty</PhoneLabel>
                    {trade.quantity}
                  </TableCell>
                  <TableCell className="text-right font-mono tabular-nums max-md:order-[8] max-md:ml-auto">
                    <PhoneLabel>Price</PhoneLabel>
                    {formatCurrency(trade.average_price)}
                  </TableCell>
                  <TableCell className="text-right font-mono tabular-nums max-md:order-[3] max-md:ml-auto max-md:font-medium">
                    {formatCurrency(trade.trade_value)}
                  </TableCell>
                  <TableCell className="max-md:order-[9] max-md:basis-full">
                    <PhoneLabel>Strategy</PhoneLabel>
                    <SenderTag sender={senderOf(trade, senders)} senders={senders} />
                  </TableCell>
                  <TableCell className="text-text-2 font-mono text-xs max-md:order-[10]">
                    {trade.orderid}
                  </TableCell>
                  <TableCell className="text-text-2 font-mono text-xs max-md:order-[11] max-md:ml-auto">
                    {formatTime(trade.timestamp)}
                  </TableCell>
                </TableRow>
              )
            )
          )}
        </TableBody>
      </Table>
    </div>
  )
}
