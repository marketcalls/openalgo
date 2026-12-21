import { ChartCandlestick, Download, RefreshCw, X } from 'lucide-react'
import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { tradingApi } from '@/api/trading'
import { BookBand, FeedTag, StaleNotice, StatCell, StatStrip } from '@/components/books-a/BookParts'
import {
  BookPhoneFooter,
  BookPhoneGroup,
  BookPhoneRow,
  BookPhoneSkeleton,
  BookPhoneSortHeader,
  RowFigure,
} from '@/components/books-a/BookPhoneRows'
import { GroupHeaderRow, SortableHeader } from '@/components/books-a/BookTableParts'
import {
  BAND_BUTTON,
  BOOK_TABLE,
  MISSING,
  PIN_BODY,
  PIN_END,
  PIN_FOOT,
  PIN_HEAD,
  PIN_START,
  signTone,
} from '@/components/books-a/bookStyles'
import {
  type FilterState,
  type GroupingType,
  PositionSettingsDialog,
} from '@/components/books-a/PositionSettingsDialog'
import { ActiveFiltersBar, CloseAllPositionsButton } from '@/components/books-a/PositionsBandParts'
import { BookError } from '@/components/books-b/BookParts'
import { ChartSymbolLink } from '@/components/trading/ChartSymbolLink'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { EmptyState } from '@/components/ui/empty-state'
import { Skeleton } from '@/components/ui/skeleton'
import {
  Table,
  TableBody,
  TableCell,
  TableFooter,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table'
import { useLivePrice } from '@/hooks/useLivePrice'
import { useMediaQuery } from '@/hooks/useMediaQuery'
import { useOrderEventRefresh } from '@/hooks/useOrderEventRefresh'
import { usePageVisibility } from '@/hooks/usePageVisibility'
import { useSupportedExchanges } from '@/hooks/useSupportedExchanges'
import { PHONE_QUERY } from '@/lib/breakpoints'
import { extractSlicedErrorReply, formatSlicedOrderOutcome } from '@/lib/orderSlicing'
import { cn, makeFormatCurrency, sanitizeCSV } from '@/lib/utils'
import { useAuthStore } from '@/stores/authStore'
import { onModeChange } from '@/stores/themeStore'
import type { Position } from '@/types/trading'
import { showToast } from '@/utils/toast'

const STORAGE_KEY = 'openalgo_positions_prefs'

type SortColumn = 0 | 3 | 4 | 6 | 7 | null
type SortDirection = 'asc' | 'desc'

interface Preferences {
  grouping: GroupingType
  filters: FilterState
}

function parseSymbol(symbol: string, exchange: string) {
  if (exchange === 'NSE' || exchange === 'BSE') {
    return { underlying: symbol, expiry: null, strike: null, optionType: null }
  }

  const futMatch = symbol.match(/^(.+?)(\d{1,2}[A-Z]{3}\d{2})FUT$/i)
  if (futMatch) {
    return { underlying: futMatch[1], expiry: futMatch[2], strike: null, optionType: 'FUT' }
  }

  const optMatch = symbol.match(/^(.+?)(\d{1,2}[A-Z]{3}\d{2})(\d+\.?\d*)(CE|PE)$/i)
  if (optMatch) {
    return {
      underlying: optMatch[1],
      expiry: optMatch[2],
      strike: optMatch[3],
      optionType: optMatch[4],
    }
  }

  return { underlying: symbol, expiry: null, strike: null, optionType: null }
}

/**
 * A row key per position: exchange, symbol and product, which a position book
 * holds one line for. A count is added only to a repeated line, so a sort or a
 * filter never hands one position's row to another the way an index would.
 */
function positionKeys(positions: Position[]): string[] {
  const seen = new Map<string, number>()
  return positions.map((position) => {
    const line = `${position.exchange}:${position.symbol}:${position.product}`
    const repeat = seen.get(line) ?? 0
    seen.set(line, repeat + 1)
    return repeat === 0 ? line : `${line}#${repeat}`
  })
}

function calculatePnlPercent(position: Position): number {
  const avgPrice = Number(position.average_price) || 0
  const qty = Number(position.quantity) || 0
  const pnl = Number(position.pnl) || 0

  // Use API-provided pnlpercent if available
  if (position.pnlpercent !== undefined && position.pnlpercent !== null) {
    return Number(position.pnlpercent) || 0
  }

  if (avgPrice === 0) return 0

  // For open positions with quantity, calculate based on investment
  if (qty !== 0) {
    const investment = Math.abs(avgPrice * qty)
    return investment > 0 ? (pnl / investment) * 100 : 0
  }

  // For closed positions (qty=0), return 0% like Zerodha
  // We cannot reliably calculate P&L% without knowing the original quantity
  // The P&L amount is still shown correctly from the API
  return 0
}

// The columns the table sorts by, offered by the phone list's Sort menu.
const SORT_OPTIONS: Array<{ column: SortColumn; label: string }> = [
  { column: 0, label: 'Symbol' },
  { column: 3, label: 'Qty' },
  { column: 4, label: 'Avg Price' },
  { column: 6, label: 'P&L' },
  { column: 7, label: 'P&L %' },
]

// Refresh and Export on a phone show only their glyph and keep their names for screen readers.
const BAND_ICON_BUTTON =
  'h-11 w-11 border-transparent px-0 max-md:[&_svg]:size-5 md:h-9 md:w-auto md:border-edge md:px-[15px] xl:h-8 xl:px-[11px]'

export default function Positions() {
  const { apiKey, user } = useAuthStore()
  const { isCrypto } = useSupportedExchanges()
  const formatCurrency = useMemo(() => makeFormatCurrency(user?.broker), [user?.broker])
  const [positions, setPositions] = useState<Position[]>([])
  const [isLoading, setIsLoading] = useState(true)
  const [isRefreshing, setIsRefreshing] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [showStaleWarning, setShowStaleWarning] = useState(false)

  // Page visibility tracking for resource optimization
  const { isVisible, wasHidden, timeSinceHidden } = usePageVisibility()
  const lastFetchRef = useRef<number>(Date.now())

  // Filter and grouping state
  const [grouping, setGrouping] = useState<GroupingType>('none')
  const [filters, setFilters] = useState<FilterState>({
    product: [],
    direction: [],
    exchange: [],
  })
  const [collapsedGroups, setCollapsedGroups] = useState<Set<string>>(new Set())
  const [sortColumn, setSortColumn] = useState<SortColumn>(null)
  const [sortDirection, setSortDirection] = useState<SortDirection>('asc')
  const [settingsOpen, setSettingsOpen] = useState(false)
  // Below 768 the table becomes the phone list. The test setup's matchMedia
  // answers false, so a test sees the table unless it matches the phone query.
  const phone = useMediaQuery(PHONE_QUERY)

  // Centralized real-time price hook with WebSocket + MultiQuotes fallback
  // Automatically pauses when tab is hidden
  const {
    data: enhancedPositions,
    isLive,
    isPaused,
  } = useLivePrice(positions, {
    enabled: positions.length > 0,
    useMultiQuotesFallback: true,
    staleThreshold: 5000,
    multiQuotesRefreshInterval: 30000,
    pauseWhenHidden: true,
  })

  // Load preferences from localStorage
  useEffect(() => {
    try {
      const saved = localStorage.getItem(STORAGE_KEY)
      if (saved) {
        const prefs: Preferences = JSON.parse(saved)
        if (prefs.grouping) setGrouping(prefs.grouping)
        if (prefs.filters)
          setFilters({
            product: prefs.filters.product || [],
            direction: prefs.filters.direction || [],
            exchange: prefs.filters.exchange || [],
          })
      }
    } catch (_e) {}
  }, [])

  // Save preferences to localStorage
  const savePreferences = useCallback(() => {
    localStorage.setItem(STORAGE_KEY, JSON.stringify({ grouping, filters }))
  }, [grouping, filters])

  useEffect(() => {
    savePreferences()
  }, [savePreferences])

  const fetchPositions = useCallback(
    async (showRefresh = false) => {
      if (!apiKey) {
        setIsLoading(false)
        return
      }

      if (showRefresh) setIsRefreshing(true)

      try {
        const response = await tradingApi.getPositions(apiKey)
        if (response.status === 'success' && response.data) {
          setPositions(response.data)
          setError(null)
        } else {
          setError(response.message || 'Failed to fetch positions')
        }
      } catch {
        setError('Failed to fetch positions')
      } finally {
        setIsLoading(false)
        setIsRefreshing(false)
      }
    },
    [apiKey]
  )

  // Initial fetch and visibility-aware polling
  // Pauses polling when tab is hidden to save resources
  useEffect(() => {
    // Don't poll when tab is hidden
    if (!isVisible) return

    fetchPositions()
    lastFetchRef.current = Date.now()
  }, [fetchPositions, isVisible])

  // Refresh on order events instead of polling
  useOrderEventRefresh(fetchPositions, {
    events: ['order_event', 'analyzer_update', 'close_position_event'],
  })

  // Refresh data when tab becomes visible after being hidden
  useEffect(() => {
    if (!wasHidden || !isVisible) return

    const timeSinceLastFetch = Date.now() - lastFetchRef.current

    // If hidden for more than 30 seconds, show stale warning and refresh
    if (timeSinceHidden > 30000 || timeSinceLastFetch > 30000) {
      setShowStaleWarning(true)
      fetchPositions()
      lastFetchRef.current = Date.now()
    }
  }, [wasHidden, isVisible, timeSinceHidden, fetchPositions])

  // Auto-dismiss stale data warning after 5 seconds
  useEffect(() => {
    if (!showStaleWarning) return
    const timeout = setTimeout(() => setShowStaleWarning(false), 5000)
    return () => clearTimeout(timeout)
  }, [showStaleWarning])

  // Listen for mode changes (live/analyze) and refresh data
  useEffect(() => {
    const unsubscribe = onModeChange(() => {
      fetchPositions()
    })
    return () => unsubscribe()
  }, [fetchPositions])

  // Get group key for a position
  const getGroupKey = useCallback(
    (pos: Position): string => {
      const exchange = pos.exchange
      const product = pos.product

      if (exchange === 'NSE' || exchange === 'BSE') {
        if (product === 'CNC') return 'Equity (Delivery)'
        if (product === 'MIS') return 'Equity (Intraday)'
      }

      const parsed = parseSymbol(pos.symbol, exchange)

      if (grouping === 'underlying') {
        return parsed.underlying
      } else if (grouping === 'underlying_expiry') {
        return parsed.expiry ? `${parsed.underlying} - ${parsed.expiry}` : parsed.underlying
      }

      return parsed.underlying
    },
    [grouping]
  )

  // Filter positions (use enhancedPositions for real-time LTP/PnL)
  const filteredPositions = useMemo(() => {
    return enhancedPositions.filter((pos) => {
      if (filters.product.length > 0 && !filters.product.includes(pos.product)) return false

      const qty = pos.quantity || 0
      if (filters.direction.length > 0) {
        const isLong = qty > 0
        const isShort = qty < 0
        if (filters.direction.includes('LONG') && !filters.direction.includes('SHORT') && !isLong)
          return false
        if (filters.direction.includes('SHORT') && !filters.direction.includes('LONG') && !isShort)
          return false
      }

      if (filters.exchange.length > 0 && !filters.exchange.includes(pos.exchange)) return false

      return true
    })
  }, [enhancedPositions, filters])

  // Sort positions
  const sortedPositions = useMemo(() => {
    if (sortColumn === null) return filteredPositions

    return [...filteredPositions].sort((a, b) => {
      let aVal: string | number
      let bVal: string | number

      switch (sortColumn) {
        case 0:
          aVal = a.symbol
          bVal = b.symbol
          break
        case 3:
          aVal = a.quantity || 0
          bVal = b.quantity || 0
          break
        case 4:
          aVal = a.average_price || 0
          bVal = b.average_price || 0
          break
        case 6:
          aVal = a.pnl || 0
          bVal = b.pnl || 0
          break
        case 7:
          aVal = calculatePnlPercent(a)
          bVal = calculatePnlPercent(b)
          break
        default:
          return 0
      }

      if (typeof aVal === 'string') {
        return sortDirection === 'asc'
          ? aVal.localeCompare(bVal as string)
          : (bVal as string).localeCompare(aVal)
      }
      return sortDirection === 'asc'
        ? (aVal as number) - (bVal as number)
        : (bVal as number) - (aVal as number)
    })
  }, [filteredPositions, sortColumn, sortDirection])

  // Group positions
  const groupedPositions = useMemo(() => {
    if (grouping === 'none') {
      return { _all: sortedPositions }
    }

    const groups: Record<string, Position[]> = {}
    sortedPositions.forEach((pos) => {
      const groupKey = getGroupKey(pos)
      if (!groups[groupKey]) groups[groupKey] = []
      groups[groupKey].push(pos)
    })

    return groups
  }, [sortedPositions, grouping, getGroupKey])

  // Calculate stats
  const stats = useMemo(() => {
    const long = filteredPositions.filter((p) => (p.quantity || 0) > 0).length
    const short = filteredPositions.filter((p) => (p.quantity || 0) < 0).length
    // Only count positions with non-zero quantity as "open"
    const total = long + short
    const totalPnl = filteredPositions.reduce((sum, p) => sum + (p.pnl || 0), 0)
    return { total, long, short, totalPnl }
  }, [filteredPositions])

  const handleSort = (column: SortColumn) => {
    if (sortColumn === column) {
      setSortDirection(sortDirection === 'asc' ? 'desc' : 'asc')
    } else {
      setSortColumn(column)
      setSortDirection('asc')
    }
  }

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
    setFilters({ product: [], direction: [], exchange: [] })
    setGrouping('none')
    setCollapsedGroups(new Set())
  }

  const changeGrouping = (value: GroupingType) => {
    setGrouping(value)
    setCollapsedGroups(new Set())
  }

  const toggleGroup = (groupKey: string) => {
    setCollapsedGroups((prev) => {
      const next = new Set(prev)
      if (next.has(groupKey)) {
        next.delete(groupKey)
      } else {
        next.add(groupKey)
      }
      return next
    })
  }

  const hasActiveFilters =
    filters.product.length > 0 ||
    filters.direction.length > 0 ||
    filters.exchange.length > 0 ||
    grouping !== 'none'

  const handleClosePosition = async (position: Position) => {
    const closeQty = Math.abs(position.quantity)
    try {
      const response = await tradingApi.closePosition(
        position.symbol,
        position.exchange,
        position.product
      )
      if (response.status === 'success') {
        const outcome = formatSlicedOrderOutcome(response, closeQty)
        showToast.success(
          outcome.orderIds.length > 1
            ? outcome.message
            : response.message || `Position closed for ${position.symbol}`,
          'positions'
        )
        fetchPositions(true)
      } else if (response.status === 'partial') {
        showToast.warning(formatSlicedOrderOutcome(response, closeQty).message, 'positions')
        fetchPositions(true)
      } else {
        const outcome = formatSlicedOrderOutcome(response, closeQty)
        showToast.error(
          outcome.hasUncertain ? outcome.message : response.message || 'Failed to close position',
          'positions'
        )
      }
    } catch (err) {
      const sliced = extractSlicedErrorReply(err)
      if (sliced) {
        const outcome = formatSlicedOrderOutcome(sliced, closeQty)
        if (outcome.kind === 'partial') showToast.warning(outcome.message, 'positions')
        else showToast.error(outcome.message, 'positions')
        fetchPositions(true)
      } else {
        showToast.error('Failed to close position', 'positions')
      }
    }
  }

  const handleCloseAllPositions = async () => {
    try {
      const response = await tradingApi.closeAllPositions()
      if (response.status === 'success') {
        // Toast handled by close_position_event socket
        fetchPositions(true)
      } else if (response.status === 'partial') {
        showToast.warning(formatSlicedOrderOutcome(response).message, 'positions')
        fetchPositions(true)
      } else {
        const outcome = formatSlicedOrderOutcome(response)
        showToast.error(
          outcome.hasUncertain
            ? outcome.message
            : response.message || 'Failed to close all positions',
          'positions'
        )
      }
    } catch (err) {
      const sliced = extractSlicedErrorReply(err)
      if (sliced) {
        const outcome = formatSlicedOrderOutcome(sliced)
        if (outcome.kind === 'partial') showToast.warning(outcome.message, 'positions')
        else showToast.error(outcome.message, 'positions')
        fetchPositions(true)
      } else {
        showToast.error('Failed to close all positions', 'positions')
      }
    }
  }

  const exportToCSV = () => {
    if (filteredPositions.length === 0) {
      showToast.error('No data to export', 'system')
      return
    }

    try {
      const headers = [
        'Symbol',
        'Exchange',
        ...(isCrypto ? [] : ['Product']),
        'Quantity',
        'Avg Price',
        'LTP',
        'P&L',
        'P&L %',
      ]
      const rows = filteredPositions.map((p) => [
        sanitizeCSV(p.symbol),
        sanitizeCSV(p.exchange),
        ...(isCrypto ? [] : [sanitizeCSV(p.product)]),
        sanitizeCSV(p.quantity),
        sanitizeCSV(p.average_price),
        sanitizeCSV(p.ltp),
        sanitizeCSV(p.pnl),
        sanitizeCSV(calculatePnlPercent(p)),
      ])

      const csv = [headers, ...rows].map((row) => row.join(',')).join('\n')
      const blob = new Blob([csv], { type: 'text/csv' })
      const url = URL.createObjectURL(blob)
      const a = document.createElement('a')
      a.href = url
      const filename = `positions_${new Date().toISOString().split('T')[0]}.csv`
      a.download = filename
      a.click()
      // Revoke the object URL to free memory
      URL.revokeObjectURL(url)
      showToast.success(`Downloaded ${filename}`, 'clipboard')
    } catch {
      showToast.error('Failed to export CSV', 'system')
    }
  }

  // Calculate group stats
  const calculateGroupStats = (positions: Position[]) => {
    let totalPnl = 0
    let totalInvestment = 0

    positions.forEach((pos) => {
      totalPnl += pos.pnl || 0
      const avgPrice = pos.average_price || 0
      const qty = Math.abs(pos.quantity || 0)
      totalInvestment += avgPrice * qty
    })

    const pnlPercent = totalInvestment > 0 ? (totalPnl / totalInvestment) * 100 : 0
    return { totalPnl, pnlPercent, count: positions.length }
  }

  // Sort group keys
  const sortedGroupKeys = Object.keys(groupedPositions).sort((a, b) => {
    if (a.startsWith('Equity') && !b.startsWith('Equity')) return -1
    if (!a.startsWith('Equity') && b.startsWith('Equity')) return 1
    return a.localeCompare(b)
  })

  // The total and the counts read -- until the first answer, and after a
  // failed read that left no positions. A failed refresh keeps
  // the positions already loaded, and their live figures stay on screen.
  const statsMissing = isLoading || (error !== null && positions.length === 0)
  const columnCount = isCrypto ? 8 : 9
  // The cells before P&L, so group and footer totals sit under P&L and P&L %.
  const leadSpan = isCrypto ? 5 : 6
  const signed = (value: number) => `${value >= 0 ? '+' : ''}${formatCurrency(value)}`
  const percent = (value: number) => `${value >= 0 ? '+' : ''}${value.toFixed(2)}%`

  const emptyState = (
    <EmptyState
      icon={ChartCandlestick}
      title="No positions match your filters"
      description="Try adjusting or clearing your filters to see results."
      action={
        hasActiveFilters ? (
          <Button variant="ghost" size="sm" className="max-md:h-11" onClick={clearFilters}>
            Clear Filters
          </Button>
        ) : undefined
      }
    />
  )

  const renderTable = () => {
    if (!isLoading && error) return <BookError message={error} />
    return (
      <>
        <Table className={BOOK_TABLE}>
          <TableHeader>
            <TableRow>
              <SortableHeader
                column={0}
                label="Symbol"
                className={cn('w-32 xl:w-36', PIN_START, PIN_HEAD)}
                onSort={handleSort}
              />
              <TableHead className="w-20 xl:w-24">Exchange</TableHead>
              {!isCrypto && <TableHead className="w-16 xl:w-18">Product</TableHead>}
              <SortableHeader
                column={3}
                label="Qty"
                className="w-20 text-right xl:w-24"
                onSort={handleSort}
              />
              <SortableHeader
                column={4}
                label="Avg Price"
                className="w-28 text-right xl:w-34"
                onSort={handleSort}
              />
              <TableHead className="w-28 text-right xl:w-34">LTP</TableHead>
              <SortableHeader
                column={6}
                label="P&L"
                className="w-30 text-right xl:w-34"
                onSort={handleSort}
              />
              <SortableHeader
                column={7}
                label="P&L %"
                className="w-20 text-right xl:w-24"
                onSort={handleSort}
              />
              <TableHead className={cn('w-14 text-right', PIN_END, PIN_HEAD)}>Action</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {isLoading
              ? [0, 1, 2].map((row) => (
                  <TableRow key={row} aria-hidden="true" className="hover:bg-transparent">
                    {Array.from({ length: columnCount }, (_, cell) => (
                      // react-doctor-disable-next-line react-doctor/no-array-index-as-key -- placeholder cells hold nothing and never reorder
                      <TableCell key={cell}>
                        <Skeleton className={cn('h-3', cell === 0 ? 'w-36' : 'ml-auto w-14')} />
                      </TableCell>
                    ))}
                  </TableRow>
                ))
              : sortedGroupKeys.map((groupKey) => {
                  const groupPositions = groupedPositions[groupKey]
                  const isCollapsed = collapsedGroups.has(groupKey)
                  const groupStats = calculateGroupStats(groupPositions)

                  return (
                    <React.Fragment key={groupKey}>
                      {/* Group Header Row */}
                      {grouping !== 'none' && (
                        <GroupHeaderRow
                          name={groupKey}
                          count={groupStats.count}
                          collapsed={isCollapsed}
                          onToggle={() => toggleGroup(groupKey)}
                          leadSpan={leadSpan}
                          amount={
                            <span className={signTone(groupStats.totalPnl)}>
                              {signed(groupStats.totalPnl)}
                            </span>
                          }
                          percent={
                            <span className={signTone(groupStats.pnlPercent)}>
                              {percent(groupStats.pnlPercent)}
                            </span>
                          }
                        />
                      )}

                      {/* Position Rows */}
                      {!isCollapsed &&
                        positionKeys(groupPositions).map((rowKey, index) => {
                          const position = groupPositions[index]
                          // A broker keeps reporting a position it has
                          // squared off, with quantity 0 and its realised
                          // P&L. Those rows stay - the figure is the point -
                          // but there is nothing left to close on them.
                          //
                          // Coerced, not compared directly: the quantity is
                          // typed as a number but does not always arrive as
                          // one. Zerodha's position mapping defaults it to
                          // the string "0", and a strict `!== 0` reads that
                          // as an open position, which is the exact row this
                          // guard exists to catch. calculatePnlPercent above
                          // coerces for the same reason.
                          const quantity = Number(position.quantity) || 0
                          const isOpen = quantity !== 0
                          const pnlPercent = calculatePnlPercent(position)

                          return (
                            <TableRow key={rowKey}>
                              <TableCell className={cn(PIN_START, PIN_BODY)}>
                                <ChartSymbolLink
                                  symbol={position.symbol}
                                  exchange={position.exchange}
                                  className="font-mono font-medium"
                                />
                              </TableCell>
                              <TableCell>
                                <Badge variant="secondary" className="font-mono">
                                  {position.exchange}
                                </Badge>
                              </TableCell>
                              {!isCrypto && (
                                <TableCell>
                                  <Badge variant="secondary" className="font-mono">
                                    {position.product}
                                  </Badge>
                                </TableCell>
                              )}
                              <TableCell
                                className={cn(
                                  'text-right font-mono',
                                  // A squared-off position is neither long nor
                                  // short. Colouring its 0 red read as a short.
                                  // Long and short are sides, so buy and sell.
                                  !isOpen
                                    ? 'text-muted-foreground'
                                    : quantity > 0
                                      ? 'text-buy'
                                      : 'text-sell'
                                )}
                              >
                                {position.quantity}
                              </TableCell>
                              <TableCell className="text-right font-mono">
                                {formatCurrency(position.average_price)}
                              </TableCell>
                              <TableCell className="text-right font-mono">
                                {position.ltp !== undefined ? (
                                  formatCurrency(position.ltp)
                                ) : (
                                  <span className="text-text-3">{MISSING}</span>
                                )}
                              </TableCell>
                              <TableCell
                                className={cn('text-right font-mono', signTone(position.pnl))}
                              >
                                {formatCurrency(position.pnl)}
                              </TableCell>
                              <TableCell
                                className={cn('text-right font-mono', signTone(pnlPercent))}
                              >
                                {percent(pnlPercent)}
                              </TableCell>
                              <TableCell className={cn('text-right', PIN_END, PIN_BODY)}>
                                {isOpen && (
                                  <Button
                                    variant="danger-outline"
                                    size="icon"
                                    // A 36 target on tablet, where a finger
                                    // presses it; on desktop, where a pointer
                                    // does, the glyph alone in a 24 box.
                                    className="size-9 xl:size-6 xl:border-transparent"
                                    onClick={() => handleClosePosition(position)}
                                    aria-label={`Close ${position.symbol} position`}
                                  >
                                    <X />
                                  </Button>
                                )}
                              </TableCell>
                            </TableRow>
                          )
                        })}
                    </React.Fragment>
                  )
                })}
          </TableBody>
          {!isLoading && filteredPositions.length > 0 && (
            <TableFooter>
              <TableRow className="hover:bg-transparent">
                <TableCell colSpan={leadSpan} className="text-text-2 text-right font-normal">
                  Total P&L:
                </TableCell>
                <TableCell className={cn('text-right font-mono', signTone(stats.totalPnl))}>
                  {signed(stats.totalPnl)}
                </TableCell>
                <TableCell />
                {/* Pinned with the Action column, so the total passes beneath it. */}
                <TableCell className={cn(PIN_END, PIN_FOOT)} />
              </TableRow>
            </TableFooter>
          )}
        </Table>
        {!isLoading && filteredPositions.length === 0 && emptyState}
      </>
    )
  }

  const sortHeader = (
    <BookPhoneSortHeader
      label="Symbol"
      options={SORT_OPTIONS}
      current={sortColumn}
      onSort={handleSort}
    />
  )

  const renderList = () => {
    if (isLoading)
      return (
        <>
          {sortHeader}
          <BookPhoneSkeleton />
        </>
      )
    if (error) return <BookError message={error} />
    if (filteredPositions.length === 0) return emptyState
    return (
      <>
        {sortHeader}
        {sortedGroupKeys.map((groupKey) => {
          const groupPositions = groupedPositions[groupKey]
          const isCollapsed = collapsedGroups.has(groupKey)
          const groupStats = calculateGroupStats(groupPositions)

          return (
            <React.Fragment key={groupKey}>
              {grouping !== 'none' && (
                <BookPhoneGroup
                  name={groupKey}
                  count={groupStats.count}
                  collapsed={isCollapsed}
                  onToggle={() => toggleGroup(groupKey)}
                  amount={
                    <span className={signTone(groupStats.totalPnl)}>
                      {signed(groupStats.totalPnl)}
                    </span>
                  }
                  percent={
                    <span className={signTone(groupStats.pnlPercent)}>
                      {percent(groupStats.pnlPercent)}
                    </span>
                  }
                />
              )}
              {!isCollapsed &&
                positionKeys(groupPositions).map((rowKey, index) => {
                  const position = groupPositions[index]
                  // Coerced for the reason the table gives: a squared-off
                  // position can arrive as the string "0".
                  const quantity = Number(position.quantity) || 0
                  const isOpen = quantity !== 0
                  const pnlPercent = calculatePnlPercent(position)
                  return (
                    <BookPhoneRow
                      key={rowKey}
                      symbol={
                        <ChartSymbolLink
                          symbol={position.symbol}
                          exchange={position.exchange}
                          // A 44 tap target without a taller row: a
                          // positioned ::after reaches 12 above and below
                          // and paints over the figures line, while the
                          // focus ring keeps to the symbol. A long contract
                          // name wraps rather than running under the P&L.
                          className="relative min-w-0 font-mono [overflow-wrap:anywhere] after:absolute after:inset-x-0 after:-inset-y-3"
                        />
                      }
                      tags={isCrypto ? [position.exchange] : [position.exchange, position.product]}
                      amount={
                        <span className={signTone(position.pnl)}>
                          {formatCurrency(position.pnl)}
                        </span>
                      }
                      amountLabel="P&L"
                      figures={
                        <>
                          <RowFigure
                            label="Qty"
                            value={position.quantity}
                            className={
                              !isOpen
                                ? 'text-muted-foreground'
                                : quantity > 0
                                  ? 'text-buy'
                                  : 'text-sell'
                            }
                          />
                          <RowFigure
                            label="Avg Price"
                            value={formatCurrency(position.average_price)}
                          />
                          <RowFigure
                            label="LTP"
                            value={
                              position.ltp !== undefined ? formatCurrency(position.ltp) : MISSING
                            }
                          />
                        </>
                      }
                      percent={<span className={signTone(pnlPercent)}>{percent(pnlPercent)}</span>}
                      percentLabel="P&L %"
                      actions={
                        isOpen ? (
                          <Button
                            variant="danger-outline"
                            size="icon-touch"
                            onClick={() => handleClosePosition(position)}
                            aria-label={`Close ${position.symbol} position`}
                          >
                            <X />
                          </Button>
                        ) : undefined
                      }
                    />
                  )
                })}
            </React.Fragment>
          )
        })}
        <BookPhoneFooter>
          <span className="text-text-2">Total P&L:</span>
          <span className={cn('font-mono', signTone(stats.totalPnl))}>
            {signed(stats.totalPnl)}
          </span>
        </BookPhoneFooter>
      </>
    )
  }

  return (
    <div data-page-flush className="flex min-w-0 flex-col">
      <BookBand
        title="Positions"
        description="Monitor and manage your active trading positions"
        tag={<FeedTag isLive={isLive} isPaused={isPaused} />}
        actions={
          <>
            <PositionSettingsDialog
              open={settingsOpen}
              onOpenChange={setSettingsOpen}
              hasActiveFilters={hasActiveFilters}
              isCrypto={isCrypto}
              grouping={grouping}
              onGroupingChange={changeGrouping}
              filters={filters}
              onToggleFilter={toggleFilter}
              onClearAll={clearFilters}
            />

            <Button
              variant="outline"
              className={BAND_ICON_BUTTON}
              onClick={() => fetchPositions(true)}
              disabled={isRefreshing}
            >
              <RefreshCw className={cn(isRefreshing && 'animate-spin')} />
              <span className="max-md:sr-only">Refresh</span>
            </Button>

            <Button variant="outline" className={BAND_ICON_BUTTON} onClick={exportToCSV}>
              <Download />
              <span className="max-md:sr-only">Export</span>
            </Button>

            <CloseAllPositionsButton
              openCount={stats.total}
              onConfirm={handleCloseAllPositions}
              className={cn(BAND_BUTTON, 'max-md:ml-2 max-md:px-4')}
            />
          </>
        }
      />

      {/* Stale Data Warning */}
      {showStaleWarning && <StaleNotice />}

      {/* Active Filters Bar */}
      {hasActiveFilters && (
        <ActiveFiltersBar
          grouping={grouping}
          filters={filters}
          isCrypto={isCrypto}
          onClearAll={clearFilters}
        />
      )}

      {/* Summary: Total P&L leads, the counts follow in ink. */}
      <StatStrip className="grid-cols-3 md:grid-cols-[minmax(0,280px)_repeat(3,minmax(0,1fr))] xl:grid-cols-[360px_repeat(3,minmax(0,1fr))]">
        <StatCell
          label="Total P&L"
          value={statsMissing ? MISSING : formatCurrency(stats.totalPnl)}
          tone={signTone(stats.totalPnl)}
          size="hero"
          className="col-span-3 md:col-span-1"
        />
        <StatCell label="Open Positions" value={statsMissing ? MISSING : stats.total} />
        <StatCell label="Long" value={statsMissing ? MISSING : stats.long} />
        <StatCell label="Short" value={statsMissing ? MISSING : stats.short} />
      </StatStrip>

      {/* Positions Table */}
      <div aria-busy={isLoading || undefined} className="bg-surface">
        {phone ? renderList() : renderTable()}
      </div>
    </div>
  )
}
