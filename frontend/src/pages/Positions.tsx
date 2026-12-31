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
import { ClosePositionDialog } from '@/components/books-a/ClosePositionDialog'
import {
  type FilterState,
  type GroupingType,
  PositionSettingsDialog,
} from '@/components/books-a/PositionSettingsDialog'
import { ActiveFiltersBar, CloseAllPositionsButton } from '@/components/books-a/PositionsBandParts'
import {
  Figure,
  StrategiesUnread,
  StrategyTag,
  UnconfirmedHidden,
  UndecidedNotice,
  Unknown,
} from '@/components/books-a/StrategyParts'
import {
  type CloseOne,
  MODE_NAMES,
  type PositionBook,
  useCloseQuestion,
  whyClosed,
} from '@/components/books-a/useCloseQuestion'
import {
  canClose,
  type SortColumn,
  type SortDirection,
  usePositionRows,
} from '@/components/books-a/usePositionRows'
import { usePositionStrategies } from '@/components/books-a/usePositionStrategies'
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
import {
  closeLabel,
  holderName,
  isShared,
  keyedPositions,
  namedHolders,
  type PositionRow,
  whyNoTotal,
} from '@/lib/positionStrategies'
import { cn, makeFormatCurrency, sanitizeCSV } from '@/lib/utils'
import { useAuthStore } from '@/stores/authStore'
import { onModeChange, useThemeStore } from '@/stores/themeStore'
import type { BookMode, Position } from '@/types/trading'
import { showToast, toast } from '@/utils/toast'

const STORAGE_KEY = 'openalgo_positions_prefs'

interface Preferences {
  grouping: GroupingType
  filters: FilterState
}

/** Before the first answer, and again after a switch of mode. */
const nothingRead = (): Omit<PositionBook, 'failed'> => ({
  mode: useThemeStore.getState().appMode === 'live' ? 'live' : 'sandbox',
  positions: [],
  read: false,
  since: Date.now(),
})
const NO_FILTERS: FilterState = { strategy: [], product: [], direction: [], exchange: [] }

/**
 * The server's sentence for a failed close, whatever its status, or the fallback when a broker's web
 * page or an object came in its place. `serverSentence` passes on a 409 or 429 only, and the advice to
 * check the order book before closing again comes with a 5xx.
 */
function serverMessage(error: unknown, fallback: string): string {
  const { response } = error as { response?: { data?: { message?: unknown } } }
  const said = response?.data?.message
  if (typeof said !== 'string' || said.length > 400 || /<\/?[a-z!]/i.test(said)) return fallback
  return said.trim() || fallback
}

/** The mode the server is in, when it refused a close that was meant for the other one. */
function modeOfRefusal(error: unknown): BookMode | null {
  const { response } = error as { response?: { data?: { code?: unknown; mode?: unknown } } }
  const { code, mode } = response?.data ?? {}
  return code === 'mode_changed' && (mode === 'live' || mode === 'sandbox') ? mode : null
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
  const [lastRead, setLastRead] = useState(nothingRead)
  const { mode, positions } = lastRead
  const [isLoading, setIsLoading] = useState(true)
  const [isRefreshing, setIsRefreshing] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [showStaleWarning, setShowStaleWarning] = useState(false)

  // Page visibility tracking for resource optimization
  const { isVisible, wasHidden, timeSinceHidden } = usePageVisibility()
  const lastFetchRef = useRef<number>(Date.now())

  // Filter and grouping state
  const [grouping, setGrouping] = useState<GroupingType>('none')
  const [filters, setFilters] = useState<FilterState>(NO_FILTERS)
  const [collapsedGroups, setCollapsedGroups] = useState<Set<string>>(new Set())
  const [sortColumn, setSortColumn] = useState<SortColumn>(null)
  const [sortDirection, setSortDirection] = useState<SortDirection>('asc')
  const [settingsOpen, setSettingsOpen] = useState(false)
  // Below 768 the table becomes the phone list. The test setup's matchMedia
  // answers false, so a test sees the table unless it matches the phone query.
  const phone = useMediaQuery(PHONE_QUERY)
  const { strategies, read: readStrategies, readAgain } = usePositionStrategies()
  const book: PositionBook = { ...lastRead, failed: error !== null }
  const question = useCloseQuestion<CloseOne>(book, whyClosed)
  const askingFrom = useRef<HTMLElement | null>(null)
  const titleRef = useRef<HTMLHeadingElement>(null)
  const focusTitle = useCallback(() => titleRef.current?.focus({ preventScroll: true }), [])
  /** For the Close of a row, which goes with its position. */
  const passFocusOn = useCallback(
    (button: HTMLElement | null) => () => {
      if (document.activeElement === button) focusTitle()
    },
    [focusTitle]
  )

  // Centralized real-time price hook with WebSocket + MultiQuotes fallback
  // Automatically pauses when tab is hidden
  const {
    data: enhancedPositions,
    isLive,
    isPaused,
    multiQuotes,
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
            strategy: prefs.filters.strategy || [],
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

  const askedRef = useRef(0)
  const shownRef = useRef(0)
  const fetchPositions = useCallback(
    async (showRefresh = false) => {
      if (!apiKey) {
        setIsLoading(false)
        return
      }

      if (showRefresh) setIsRefreshing(true)
      const asked = ++askedRef.current
      const response = await tradingApi.getPositions(apiKey).catch(() => null)
      // An answer that a later request has already overtaken is of an older book, or of the other mode.
      if (asked < shownRef.current) return
      if (response?.status === 'success' && response.data) {
        shownRef.current = asked
        const heldIn: BookMode = response.mode === 'analyze' ? 'sandbox' : 'live'
        setLastRead({ mode: heldIn, positions: response.data, read: true, since: Date.now() })
        setError(null)
        readStrategies(heldIn, response.data)
      } else {
        setError(response?.message || 'Failed to fetch positions')
      }
      setIsLoading(false)
      setIsRefreshing(false)
    },
    [apiKey, readStrategies]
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

  // The server closes in the mode it is in, so after a switch the positions of the other mode go
  // before the new ones are read, and an answer to an earlier request no longer counts.
  const startOver = useCallback(() => {
    shownRef.current = askedRef.current + 1
    setLastRead(nothingRead())
    setError(null)
    setIsLoading(true)
    fetchPositions()
  }, [fetchPositions])
  useEffect(() => onModeChange(startOver), [startOver])

  const {
    splitOf,
    rows: filteredRows,
    groups,
    grouped,
    stats,
    openPositions,
    hiddenPositions,
    hiddenUnconfirmed,
    holders,
  } = usePositionRows({
    positions: enhancedPositions,
    quotes: multiQuotes,
    strategies,
    grouping,
    filters,
    sortColumn,
    sortDirection,
  })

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
    setFilters(NO_FILTERS)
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
    filters.strategy.length > 0 ||
    filters.product.length > 0 ||
    filters.direction.length > 0 ||
    filters.exchange.length > 0 ||
    grouping !== 'none'

  const closeFailed = (error: unknown, fallback: string) => {
    const message = serverMessage(error, fallback)
    const serverMode = modeOfRefusal(error)
    if (!serverMode) {
      showToast.error(message, 'positions')
      return
    }
    // Not showToast: its messages can be switched off, and this one says that nothing was closed.
    toast.warning(message)
    const now = serverMode === 'live' ? 'live' : 'analyzer'
    const { appMode, setAppMode } = useThemeStore.getState()
    // A change of the header's mode starts the page over by itself.
    if (appMode === now) startOver()
    else setAppMode(now)
  }

  const handleClosePosition = async (position: Position, meantFor: BookMode) => {
    try {
      const response = await tradingApi.closePosition(
        position.symbol,
        position.exchange,
        position.product,
        meantFor
      )
      if (response.status === 'success') {
        showToast.success(response.message || `Position closed for ${position.symbol}`, 'positions')
        fetchPositions(true)
      } else {
        showToast.error(response.message || 'Failed to close position', 'positions')
      }
    } catch (error) {
      closeFailed(error, 'Failed to close position')
    }
  }

  // Close ends the whole contract at the broker, so it asks first when that is known to end another
  // holder's part. What is not known never holds an exit back.
  const pressClose = ({ position, holder }: PositionRow, from: HTMLElement) => {
    if (strategies.state === 'ready' && isShared(position, strategies)) {
      askingFrom.current = from
      question.ask({ mode, position, holder })
    } else {
      handleClosePosition(position, mode)
    }
  }

  const settleUndecided = async (strategy: string, name: string, heldIn: BookMode) => {
    const failed = 'That could not be saved. Refresh the page and try again.'
    try {
      const response = await tradingApi.settleUndecidedStrategy(strategy, heldIn)
      if (response.status === 'success') {
        showToast.success(`${name} is now counted in ${MODE_NAMES[heldIn]}`, 'positions')
        await readAgain()
      } else {
        showToast.error(response.message || failed, 'positions')
      }
    } catch (error) {
      showToast.error(serverMessage(error, failed), 'positions')
    }
  }

  const handleCloseAllPositions = async (meantFor: BookMode) => {
    try {
      const response = await tradingApi.closeAllPositions(meantFor)
      if (response.status === 'success') {
        // Toast handled by close_position_event socket
        fetchPositions(true)
      } else {
        showToast.error(response.message || 'Failed to close all positions', 'positions')
      }
    } catch (error) {
      closeFailed(error, 'Failed to close all positions')
    }
  }

  const exportToCSV = () => {
    if (filteredRows.length === 0) {
      showToast.error('No data to export', 'system')
      return
    }

    try {
      const headers = [
        'Symbol',
        'Exchange',
        ...(isCrypto ? [] : ['Product']),
        'Strategy',
        'Quantity',
        'Avg Price',
        'LTP',
        'P&L',
        'P&L %',
      ]
      const holdersOf = ({ holder, split }: PositionRow) =>
        holder
          ? holderName(holder)
          : split &&
            namedHolders(split)
              .map((share) => holderName(share.holder))
              .join(' + ')
      const rows = filteredRows.map((row) => [
        sanitizeCSV(row.position.symbol),
        sanitizeCSV(row.position.exchange),
        ...(isCrypto ? [] : [sanitizeCSV(row.position.product)]),
        sanitizeCSV(holdersOf(row)),
        sanitizeCSV(row.quantity),
        sanitizeCSV(row.averagePrice),
        sanitizeCSV(row.position.ltp),
        sanitizeCSV(row.pnl),
        sanitizeCSV(row.pnlPercent),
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

  // The total and the counts read -- until the first answer, and after a
  // failed read that left no positions. A failed refresh keeps
  // the positions already loaded, and their live figures stay on screen.
  const statsMissing = isLoading || (error !== null && positions.length === 0)
  const columnCount = isCrypto ? 9 : 10
  // The cells before P&L, so group and footer totals sit under P&L and P&L %.
  const leadSpan = isCrypto ? 6 : 7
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
              <TableHead className="w-28 min-[90rem]:w-36">Strategy</TableHead>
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
              : groups.map((group) => {
                  const isCollapsed = collapsedGroups.has(group.key)

                  return (
                    <React.Fragment key={group.key}>
                      {/* Group Header Row */}
                      {grouped && (
                        <GroupHeaderRow
                          name={group.name}
                          count={group.rows.length}
                          collapsed={isCollapsed}
                          onToggle={() => toggleGroup(group.key)}
                          leadSpan={leadSpan}
                          amount={
                            <Figure
                              value={group.totalPnl}
                              why={whyNoTotal(group.rows)}
                              format={signed}
                            />
                          }
                          percent={
                            <Figure
                              value={group.pnlPercent}
                              why={whyNoTotal(group.rows)}
                              format={percent}
                            />
                          }
                        />
                      )}

                      {/* Position Rows */}
                      {!isCollapsed &&
                        keyedPositions(group.rows).map(({ key: rowKey, row }) => {
                          const { position } = row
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
                          // guard exists to catch.
                          const quantity = Number(row.quantity) || 0
                          const isOpen = quantity !== 0

                          return (
                            <TableRow key={rowKey}>
                              <TableCell className={cn(PIN_START, PIN_BODY)}>
                                <ChartSymbolLink
                                  symbol={position.symbol}
                                  exchange={position.exchange}
                                  className="font-mono font-medium"
                                />
                                {position.message && (
                                  <p className="text-text-2 max-w-sm text-xs whitespace-normal">
                                    {position.message}
                                  </p>
                                )}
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
                              <TableCell>
                                <StrategyTag
                                  row={row}
                                  failed={strategies.state === 'failed'}
                                  className="max-w-28 min-[90rem]:max-w-36"
                                />
                              </TableCell>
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
                                {row.quantity}
                              </TableCell>
                              <TableCell className="text-right font-mono">
                                <Figure
                                  value={row.averagePrice}
                                  why={row.noAverage}
                                  format={formatCurrency}
                                  plain
                                />
                              </TableCell>
                              <TableCell className="text-right font-mono">
                                {position.ltp !== undefined ? (
                                  formatCurrency(position.ltp)
                                ) : (
                                  <Unknown why="The last price is not known" />
                                )}
                              </TableCell>
                              <TableCell className="text-right font-mono">
                                <Figure value={row.pnl} why={row.noPnl} format={formatCurrency} />
                              </TableCell>
                              <TableCell className="text-right font-mono">
                                <Figure
                                  value={row.pnlPercent}
                                  why={whyNoTotal([row])}
                                  format={percent}
                                />
                              </TableCell>
                              <TableCell className={cn('text-right', PIN_END, PIN_BODY)}>
                                {canClose(row) && (
                                  <Button
                                    ref={passFocusOn}
                                    variant="danger-outline"
                                    size="icon"
                                    // A 36 target on tablet, where a finger
                                    // presses it; on desktop, where a pointer
                                    // does, the glyph alone in a 24 box.
                                    className="size-9 xl:size-6 xl:border-transparent"
                                    onClick={(event) => pressClose(row, event.currentTarget)}
                                    aria-label={closeLabel(row, isCrypto)}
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
          {!isLoading && filteredRows.length > 0 && (
            <TableFooter>
              <TableRow className="hover:bg-transparent">
                <TableCell colSpan={leadSpan} className="text-text-2 text-right font-normal">
                  Total P&L:
                </TableCell>
                <TableCell className="text-right font-mono">
                  <Figure value={stats.totalPnl} why={whyNoTotal(filteredRows)} format={signed} />
                </TableCell>
                <TableCell />
                {/* Pinned with the Action column, so the total passes beneath it. */}
                <TableCell className={cn(PIN_END, PIN_FOOT)} />
              </TableRow>
            </TableFooter>
          )}
        </Table>
        {!isLoading && filteredRows.length === 0 && emptyState}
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
    if (filteredRows.length === 0) return emptyState
    return (
      <>
        {sortHeader}
        {groups.map((group) => {
          const isCollapsed = collapsedGroups.has(group.key)

          return (
            <React.Fragment key={group.key}>
              {grouped && (
                <BookPhoneGroup
                  name={group.name}
                  count={group.rows.length}
                  collapsed={isCollapsed}
                  onToggle={() => toggleGroup(group.key)}
                  amount={
                    <Figure value={group.totalPnl} why={whyNoTotal(group.rows)} format={signed} />
                  }
                  percent={
                    <Figure
                      value={group.pnlPercent}
                      why={whyNoTotal(group.rows)}
                      format={percent}
                    />
                  }
                />
              )}
              {!isCollapsed &&
                keyedPositions(group.rows).map(({ key: rowKey, row }) => {
                  const { position } = row
                  // Coerced for the reason the table gives: a squared-off
                  // position can arrive as the string "0".
                  const quantity = Number(row.quantity) || 0
                  const isOpen = quantity !== 0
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
                      owner={
                        <StrategyTag
                          row={row}
                          failed={strategies.state === 'failed'}
                          className="max-w-full"
                        />
                      }
                      amount={<Figure value={row.pnl} why={row.noPnl} format={formatCurrency} />}
                      amountLabel="P&L"
                      figures={
                        <>
                          <RowFigure
                            label="Qty"
                            value={row.quantity}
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
                            value={
                              <Figure
                                value={row.averagePrice}
                                why={row.noAverage}
                                format={formatCurrency}
                                plain
                              />
                            }
                          />
                          <RowFigure
                            label="LTP"
                            value={
                              position.ltp !== undefined ? (
                                formatCurrency(position.ltp)
                              ) : (
                                <Unknown why="The last price is not known" />
                              )
                            }
                          />
                        </>
                      }
                      percent={
                        <Figure value={row.pnlPercent} why={whyNoTotal([row])} format={percent} />
                      }
                      percentLabel="P&L %"
                      note={position.message}
                      actions={
                        canClose(row) ? (
                          <Button
                            ref={passFocusOn}
                            variant="danger-outline"
                            size="icon-touch"
                            onClick={(event) => pressClose(row, event.currentTarget)}
                            aria-label={closeLabel(row, isCrypto)}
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
          <span className="font-mono">
            <Figure value={stats.totalPnl} why={whyNoTotal(filteredRows)} format={signed} />
          </span>
        </BookPhoneFooter>
      </>
    )
  }

  return (
    <div data-page-flush className="flex min-w-0 flex-col">
      <BookBand
        title="Positions"
        titleRef={titleRef}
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
              holders={holders}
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
              book={book}
              positions={openPositions}
              hidden={hiddenPositions}
              isCrypto={isCrypto}
              onConfirm={handleCloseAllPositions}
              onFocusLost={focusTitle}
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
          value={statsMissing || stats.totalPnl === null ? MISSING : formatCurrency(stats.totalPnl)}
          tone={signTone(stats.totalPnl ?? 0)}
          caption={!statsMissing && stats.totalPnl === null ? 'A part of it is not known' : null}
          size="hero"
          className="col-span-3 md:col-span-1"
        />
        <StatCell label="Open Positions" value={statsMissing ? MISSING : stats.total} />
        <StatCell label="Long" value={statsMissing ? MISSING : stats.long} />
        <StatCell label="Short" value={statsMissing ? MISSING : stats.short} />
      </StatStrip>

      {!statsMissing && (
        <StrategiesUnread
          failed={strategies.state === 'failed'}
          filtered={strategies.state !== 'ready' && filters.strategy.length > 0}
        />
      )}
      {!statsMissing && <UnconfirmedHidden count={hiddenUnconfirmed} />}
      {!statsMissing && strategies.state === 'ready' && (
        <UndecidedNotice legs={strategies.undecided} onSettle={settleUndecided} />
      )}

      {/* Positions Table */}
      <div aria-busy={isLoading || undefined} className="bg-surface">
        {phone ? renderList() : renderTable()}
      </div>

      <ClosePositionDialog
        open={question.open}
        asked={question.asked}
        book={book}
        split={question.asked && splitOf(question.asked.position)}
        failed={strategies.state === 'failed'}
        isCrypto={isCrypto}
        onDismiss={question.dismiss}
        onConfirm={() =>
          question.confirm((asked) => handleClosePosition(asked.position, asked.mode))
        }
        // It has no trigger of its own to go back to, so focus returns to the Close that opened it.
        onCloseAutoFocus={(event) => {
          event.preventDefault()
          askingFrom.current?.focus()
          // Its row may be gone by now.
          if (document.activeElement !== askingFrom.current) focusTitle()
        }}
      />
    </div>
  )
}
