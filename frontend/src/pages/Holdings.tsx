import { Download, RefreshCw, Wallet } from 'lucide-react'
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { tradingApi } from '@/api/trading'
import { BookBand, FeedTag, StaleNotice, StatCell, StatStrip } from '@/components/books-a/BookParts'
import {
  BookPhoneFooter,
  BookPhoneRow,
  BookPhoneSkeleton,
  RowFigure,
} from '@/components/books-a/BookPhoneRows'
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
import { BookError } from '@/components/books-b/BookParts'
import { PlaceOrderDialog } from '@/components/trading'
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
import { calculateLiveStats, useLivePrice } from '@/hooks/useLivePrice'
import { useMediaQuery } from '@/hooks/useMediaQuery'
import { useOrderEventRefresh } from '@/hooks/useOrderEventRefresh'
import { usePageVisibility } from '@/hooks/usePageVisibility'
import { PHONE_QUERY } from '@/lib/breakpoints'
import { cn, makeFormatCurrency, sanitizeCSV } from '@/lib/utils'
import { useAuthStore } from '@/stores/authStore'
import { useThemeStore } from '@/stores/themeStore'
import { onModeChange } from '@/stores/themeStore'
import type { Holding, HoldingsStats } from '@/types/trading'
import { showToast } from '@/utils/toast'

// Add buys and Exit sells, so each wears its side's colour on an outline.
const ADD_BUTTON = 'border-buy/50 text-buy hover:bg-buy-soft hover:text-buy active:bg-buy-soft'
const EXIT_BUTTON =
  'border-sell/50 text-sell hover:bg-sell-soft hover:text-sell active:bg-sell-soft'

function formatPercent(value: number): string {
  return `${value >= 0 ? '+' : ''}${value.toFixed(2)}%`
}

// Which holding the order dialog is currently acting on, and in which
// direction. Add buys more of the same scrip; Exit sells the full holding.
interface HoldingOrderIntent {
  symbol: string
  exchange: string
  action: 'BUY' | 'SELL'
  quantity: number
}

// These holdings adapters hard-code pnl/pnlpercent to 0 and rely on the browser
// to derive them from the live LTP -- their own comments say so ("LTP is
// missing", "Would need current price to calculate P&L", "Will be calculated
// when market price is available"). Refetching the book cannot fix it, because
// the zero originates in the adapter. Keep in step with the holdings blocks in
// broker/*/mapping/order_data.py.
const HOLDINGS_PLACEHOLDER_PNL_BROKERS = new Set([
  'flattrade',
  'motilal',
  'shoonya',
  'tradesmart',
])

export default function Holdings() {
  const { apiKey, user } = useAuthStore()
  const { appMode } = useThemeStore()
  const shouldRecalculatePnl =
    appMode === 'analyzer' ||
    HOLDINGS_PLACEHOLDER_PNL_BROKERS.has(user?.broker?.toLowerCase() ?? '')
  const formatCurrency = useMemo(() => makeFormatCurrency(user?.broker), [user?.broker])
  const [holdings, setHoldings] = useState<Holding[]>([])
  const [stats, setStats] = useState<HoldingsStats | null>(null)
  const [isLoading, setIsLoading] = useState(true)
  const [isRefreshing, setIsRefreshing] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [showStaleWarning, setShowStaleWarning] = useState(false)
  const [orderIntent, setOrderIntent] = useState<HoldingOrderIntent | null>(null)
  // Below 768 the table becomes the phone list.
  const phone = useMediaQuery(PHONE_QUERY)

  // Page visibility tracking for resource optimization
  const { isVisible, wasHidden, timeSinceHidden } = usePageVisibility()
  const lastFetchRef = useRef<number>(Date.now())

  // Centralized real-time price hook with WebSocket + MultiQuotes fallback
  // Automatically pauses when tab is hidden
  const {
    data: enhancedHoldings,
    isLive,
    isPaused,
  } = useLivePrice(holdings, {
    enabled: holdings.length > 0,
    useMultiQuotesFallback: true,
    staleThreshold: 5000,
    multiQuotesRefreshInterval: 30000,
    pauseWhenHidden: true,
    recalculatePnl: shouldRecalculatePnl,
  })

  // Calculate enhanced stats based on real-time data
  const enhancedStats = useMemo(() => {
    if (!stats) return stats

    // Check if any holding has live data
    const hasAnyLiveData = enhancedHoldings.some(
      (h) => (h as Holding & { _dataSource?: string })._dataSource !== 'rest'
    )

    // If no live data, return original REST stats
    if (!hasAnyLiveData) return stats

    // Recalculate stats with real-time data
    return calculateLiveStats(enhancedHoldings, stats)
  }, [stats, enhancedHoldings])

  const fetchHoldings = useCallback(
    async (showRefresh = false) => {
      if (!apiKey) {
        setIsLoading(false)
        return
      }

      if (showRefresh) setIsRefreshing(true)

      try {
        const response = await tradingApi.getHoldings(apiKey)
        if (response.status === 'success' && response.data) {
          setHoldings(response.data.holdings || [])
          setStats(response.data.statistics)
          setError(null)
        } else {
          setError(response.message || 'Failed to fetch holdings')
        }
      } catch {
        setError('Failed to fetch holdings')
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

    fetchHoldings()
    lastFetchRef.current = Date.now()
  }, [fetchHoldings, isVisible])

  // Refresh on order events instead of polling
  useOrderEventRefresh(fetchHoldings, {
    events: ['order_event', 'analyzer_update'],
  })

  // Refresh data when tab becomes visible after being hidden
  useEffect(() => {
    if (!wasHidden || !isVisible) return

    const timeSinceLastFetch = Date.now() - lastFetchRef.current

    // If hidden for more than 30 seconds, show stale warning and refresh
    if (timeSinceHidden > 30000 || timeSinceLastFetch > 30000) {
      setShowStaleWarning(true)
      fetchHoldings()
      lastFetchRef.current = Date.now()
    }
  }, [wasHidden, isVisible, timeSinceHidden, fetchHoldings])

  // Auto-dismiss stale data warning after 5 seconds
  useEffect(() => {
    if (!showStaleWarning) return
    const timeout = setTimeout(() => setShowStaleWarning(false), 5000)
    return () => clearTimeout(timeout)
  }, [showStaleWarning])

  // Listen for mode changes (live/analyze) and refresh data
  useEffect(() => {
    const unsubscribe = onModeChange(() => {
      fetchHoldings()
    })
    return () => unsubscribe()
  }, [fetchHoldings])

  const exportToCSV = () => {
    if (enhancedHoldings.length === 0) {
      showToast.error('No data to export', 'system')
      return
    }

    try {
      const headers = [
        'Symbol',
        'Exchange',
        'Quantity',
        'Avg Price',
        'LTP',
        'Product',
        'P&L',
        'P&L %',
      ]
      const rows = enhancedHoldings.map((h) => [
        sanitizeCSV(h.symbol),
        sanitizeCSV(h.exchange),
        sanitizeCSV(h.quantity),
        sanitizeCSV(h.average_price),
        sanitizeCSV(h.ltp),
        sanitizeCSV(h.product),
        sanitizeCSV(h.pnl),
        sanitizeCSV(h.pnlpercent),
      ])

      const csv = [headers, ...rows].map((row) => row.join(',')).join('\n')
      const blob = new Blob([csv], { type: 'text/csv' })
      const url = URL.createObjectURL(blob)
      const a = document.createElement('a')
      a.href = url
      const filename = `holdings_${new Date().toISOString().split('T')[0]}.csv`
      a.download = filename
      a.click()
      // Revoke the object URL to free memory
      URL.revokeObjectURL(url)
      showToast.success(`Downloaded ${filename}`, 'clipboard')
    } catch {
      showToast.error('Failed to export CSV', 'system')
    }
  }

  const addHolding = (holding: Holding) =>
    setOrderIntent({
      symbol: holding.symbol,
      exchange: holding.exchange,
      action: 'BUY',
      quantity: holding.quantity,
    })

  const exitHolding = (holding: Holding) =>
    setOrderIntent({
      symbol: holding.symbol,
      exchange: holding.exchange,
      action: 'SELL',
      quantity: holding.quantity,
    })

  const totalPnl = enhancedStats
    ? `${enhancedStats.totalprofitandloss >= 0 ? '+' : ''}${formatCurrency(enhancedStats.totalprofitandloss)}`
    : MISSING
  const totalPercent = enhancedStats ? formatPercent(enhancedStats.totalpnlpercentage) : MISSING

  const emptyState = (
    <EmptyState
      icon={Wallet}
      title="No holdings found"
      description="Connect a broker to start tracking your portfolio."
    />
  )

  const renderTable = () => {
    if (!isLoading && error) return <BookError message={error} />
    // An empty book keeps the column names above its empty state, as Positions does.
    const empty = !isLoading && holdings.length === 0
    return (
      <>
        <Table className={BOOK_TABLE}>
          <TableHeader>
            <TableRow>
              <TableHead className={cn('w-32 xl:w-36', PIN_START, PIN_HEAD)}>Trading Symbol</TableHead>
              <TableHead className="w-20 xl:w-24">Exchange</TableHead>
              <TableHead className="w-20 text-right xl:w-24">Quantity</TableHead>
              <TableHead className="w-28 text-right xl:w-30">Avg Price</TableHead>
              <TableHead className="w-28 text-right xl:w-30">LTP</TableHead>
              <TableHead className="w-18 xl:w-20">Product</TableHead>
              <TableHead className="w-32 text-right xl:w-36">Profit and Loss</TableHead>
              <TableHead className="w-20 text-right xl:w-24">PnL %</TableHead>
              <TableHead className={cn('w-36 text-center xl:w-30', PIN_END, PIN_HEAD)}>
                Actions
              </TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {isLoading
              ? [0, 1, 2].map((row) => (
                  <TableRow key={row} aria-hidden="true" className="hover:bg-transparent">
                    {Array.from({ length: 9 }, (_, cell) => (
                      // react-doctor-disable-next-line react-doctor/no-array-index-as-key -- placeholder cells hold nothing and never reorder
                      <TableCell key={cell}>
                        <Skeleton className={cn('h-3', cell === 0 ? 'w-28' : 'ml-auto w-14')} />
                      </TableCell>
                    ))}
                  </TableRow>
                ))
              : enhancedHoldings.map((holding, index) => (
                  // react-doctor-disable-next-line react-doctor/no-array-index-as-key -- a row holds no state and its buttons act on the holding of the same render, so a key that follows position cannot act on the wrong holding; symbol and exchange can repeat, which is what the index separates
                  <TableRow key={`${holding.symbol}-${holding.exchange}-${index}`}>
                    <TableCell className={cn('font-mono font-medium', PIN_START, PIN_BODY)}>
                      {holding.symbol}
                    </TableCell>
                    <TableCell>
                      <Badge variant="secondary" className="font-mono">
                        {holding.exchange}
                      </Badge>
                    </TableCell>
                    <TableCell className="text-right font-mono">{holding.quantity}</TableCell>
                    <TableCell className="text-right font-mono">
                      {holding.average_price !== undefined ? (
                        formatCurrency(holding.average_price)
                      ) : (
                        <span className="text-text-3">{MISSING}</span>
                      )}
                    </TableCell>
                    <TableCell className="text-right font-mono">
                      {holding.ltp !== undefined ? (
                        formatCurrency(holding.ltp)
                      ) : (
                        <span className="text-text-3">{MISSING}</span>
                      )}
                    </TableCell>
                    <TableCell>
                      <Badge variant="secondary" className="font-mono">
                        {holding.product}
                      </Badge>
                    </TableCell>
                    <TableCell className={cn('text-right font-mono', signTone(holding.pnl))}>
                      {formatCurrency(holding.pnl)}
                    </TableCell>
                    <TableCell className={cn('text-right font-mono', signTone(holding.pnlpercent))}>
                      {formatPercent(holding.pnlpercent)}
                    </TableCell>
                    <TableCell className={cn('text-center', PIN_END, PIN_BODY)}>
                      <div className="flex items-center justify-center gap-2">
                        <Button
                          variant="outline"
                          className={cn('h-9 px-4 xl:h-6 xl:px-2 xl:text-xs', ADD_BUTTON)}
                          onClick={() => addHolding(holding)}
                        >
                          Add
                        </Button>
                        <Button
                          variant="outline"
                          className={cn('h-9 px-4 xl:h-6 xl:px-2 xl:text-xs', EXIT_BUTTON)}
                          onClick={() => exitHolding(holding)}
                        >
                          Exit
                        </Button>
                      </div>
                    </TableCell>
                  </TableRow>
                ))}
          </TableBody>
          {!isLoading && !empty && (
            <TableFooter>
              <TableRow className="hover:bg-transparent">
                <TableCell colSpan={6} className="text-text-2 text-right font-normal">
                  Total P&L:
                </TableCell>
                <TableCell
                  className={cn(
                    'text-right font-mono',
                    enhancedStats ? signTone(enhancedStats.totalprofitandloss) : 'text-text-3'
                  )}
                >
                  {totalPnl}
                </TableCell>
                <TableCell
                  className={cn(
                    'text-right font-mono',
                    enhancedStats ? signTone(enhancedStats.totalpnlpercentage) : 'text-text-3'
                  )}
                >
                  {totalPercent}
                </TableCell>
                {/* Keeps the footer aligned with the Actions column and, pinned
                  with it, lets the totals pass beneath it. */}
                <TableCell className={cn(PIN_END, PIN_FOOT)} />
              </TableRow>
            </TableFooter>
          )}
        </Table>
        {empty && emptyState}
      </>
    )
  }

  const renderList = () => {
    if (isLoading) return <BookPhoneSkeleton />
    if (error) return <BookError message={error} />
    if (holdings.length === 0) return emptyState
    return (
      <>
        {enhancedHoldings.map((holding, index) => (
          <BookPhoneRow
            // react-doctor-disable-next-line react-doctor/no-array-index-as-key -- as the table: symbol and exchange can repeat, which is what the index separates
            key={`${holding.symbol}-${holding.exchange}-${index}`}
            symbol={<span className="font-mono">{holding.symbol}</span>}
            tags={[holding.exchange, holding.product]}
            amount={<span className={signTone(holding.pnl)}>{formatCurrency(holding.pnl)}</span>}
            amountLabel="Profit and Loss"
            figures={
              <>
                <RowFigure label="Quantity" value={holding.quantity} />
                <RowFigure
                  label="Avg Price"
                  value={
                    holding.average_price !== undefined
                      ? formatCurrency(holding.average_price)
                      : MISSING
                  }
                />
                <RowFigure
                  label="LTP"
                  value={holding.ltp !== undefined ? formatCurrency(holding.ltp) : MISSING}
                />
              </>
            }
            percent={
              <span className={signTone(holding.pnlpercent)}>
                {formatPercent(holding.pnlpercent)}
              </span>
            }
            percentLabel="PnL %"
            actions={
              <>
                <Button
                  variant="outline"
                  className={cn('h-11 px-6', ADD_BUTTON)}
                  onClick={() => addHolding(holding)}
                >
                  Add
                </Button>
                <Button
                  variant="outline"
                  className={cn('h-11 px-6', EXIT_BUTTON)}
                  onClick={() => exitHolding(holding)}
                >
                  Exit
                </Button>
              </>
            }
          />
        ))}
        <BookPhoneFooter>
          <span className="text-text-2">Total P&L:</span>
          <span className="flex items-baseline gap-2 font-mono">
            <span
              className={enhancedStats ? signTone(enhancedStats.totalprofitandloss) : 'text-text-3'}
            >
              {totalPnl}
            </span>
            <span
              className={cn(
                'text-xs',
                enhancedStats ? signTone(enhancedStats.totalpnlpercentage) : 'text-text-3'
              )}
            >
              {totalPercent}
            </span>
          </span>
        </BookPhoneFooter>
      </>
    )
  }

  return (
    <div data-page-flush className="flex min-w-0 flex-col">
      <BookBand
        title="Investor Summary"
        description="View your holdings portfolio"
        tag={<FeedTag isLive={isLive} isPaused={isPaused} />}
        actions={
          <>
            <Button
              variant="outline"
              className={cn(BAND_BUTTON, 'max-md:px-4')}
              onClick={() => fetchHoldings(true)}
              disabled={isRefreshing}
            >
              <RefreshCw className={cn(isRefreshing && 'animate-spin')} />
              Refresh
            </Button>
            <Button
              variant="outline"
              className={cn(BAND_BUTTON, 'max-md:px-4')}
              onClick={exportToCSV}
            >
              <Download />
              Export
            </Button>
          </>
        }
      />

      {/* Stale Data Warning */}
      {showStaleWarning && <StaleNotice />}

      {/* Summary: what the holdings are worth leads, in ink. Two by two on a
          phone; on a portrait tablet the value takes the whole first row so
          the other three have room for their full figures. */}
      <StatStrip className="grid-cols-2 md:grid-cols-3 lg:grid-cols-[minmax(0,4fr)_repeat(3,minmax(0,3fr))]">
        <StatCell
          label="Total Holding Value"
          value={enhancedStats ? formatCurrency(enhancedStats.totalholdingvalue) : MISSING}
          size="pair-lead"
          className="md:col-span-3 lg:col-span-1"
        />
        <StatCell
          label="Total Investment Value"
          value={enhancedStats ? formatCurrency(enhancedStats.totalinvvalue) : MISSING}
          size="pair"
        />
        <StatCell
          label="Total Profit and Loss"
          value={enhancedStats ? formatCurrency(enhancedStats.totalprofitandloss) : MISSING}
          tone={enhancedStats ? signTone(enhancedStats.totalprofitandloss) : undefined}
          size="pair"
        />
        <StatCell
          label="Total PnL Percentage"
          value={enhancedStats ? formatPercent(enhancedStats.totalpnlpercentage) : MISSING}
          tone={enhancedStats ? signTone(enhancedStats.totalpnlpercentage) : undefined}
          size="pair"
        />
      </StatStrip>

      {/* Holdings Table */}
      <div aria-busy={isLoading || undefined} className="bg-surface">
        {phone ? renderList() : renderTable()}
      </div>

      {/* Same order dialog the Option Chain uses, prefilled from the holding.
          Exit defaults to the full held quantity; Add starts from the same
          number so the user only has to change it when topping up. CNC is
          forced because a holding is by definition a delivery position. */}
      <PlaceOrderDialog
        open={orderIntent !== null}
        onOpenChange={(open) => {
          if (!open) setOrderIntent(null)
        }}
        symbol={orderIntent?.symbol ?? ''}
        exchange={orderIntent?.exchange ?? ''}
        action={orderIntent?.action ?? 'BUY'}
        quantity={orderIntent?.quantity}
        product="CNC"
        priceType="MARKET"
        strategy="Holdings"
        onSuccess={(orderId) => {
          showToast.success(`Order ${orderId} placed`, 'orders')
          setOrderIntent(null)
          fetchHoldings(true)
        }}
        onError={(message) => showToast.error(message, 'orders')}
      />
    </div>
  )
}
