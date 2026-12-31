import {
  ClipboardList,
  Download,
  Funnel,
  Pencil,
  RefreshCw,
  SlidersHorizontal,
  X,
} from 'lucide-react'
import { useCallback, useEffect, useMemo, useState } from 'react'
import { type QuotesData, tradingApi } from '@/api/trading'
import {
  ActiveFiltersRow,
  BookError,
  FilterChip,
  FilterDot,
  MarketData,
  PhoneLabel,
  SortHead,
  StateRow,
  SummaryStrip,
} from '@/components/books-b/BookParts'
import {
  FILTER_GROUP_LABEL,
  MICRO,
  MISSING,
  ORDER_STATUS_TONE,
  PHONE_TOOL,
  PIN,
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
import { senderOf, useOrderStrategies } from '@/components/books-b/useOrderStrategies'
import { ChartSymbolLink } from '@/components/trading/ChartSymbolLink'
import { earlierDay } from '@/components/trading/dock/format'
import GttTab from '@/components/trading/GttTab'
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
  AlertDialogTrigger,
} from '@/components/ui/alert-dialog'
import { Badge } from '@/components/ui/badge'
import { Button, buttonVariants } from '@/components/ui/button'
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
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { useMediaQuery } from '@/hooks/useMediaQuery'
import { type OrderEventType, useOrderEventRefresh } from '@/hooks/useOrderEventRefresh'
// Note: AlertDialog still used for Cancel All Orders
import { useSupportedExchanges } from '@/hooks/useSupportedExchanges'
import { PHONE_QUERY } from '@/lib/breakpoints'
import { holderName } from '@/lib/positionStrategies'
import { keyedRows } from '@/lib/rowKeys'
import { cn, makeFormatCurrency, sanitizeCSV } from '@/lib/utils'
import { useAuthStore } from '@/stores/authStore'
import { onModeChange } from '@/stores/themeStore'
import type { Order, OrderStats } from '@/types/trading'
import { showToast } from '@/utils/toast'

// Sort configuration types
type SortKey = 'timestamp' | 'symbol' | 'action' | 'order_status' | 'price'
interface SortConfig {
  key: SortKey
  direction: 'asc' | 'desc'
}

// Fixed: Defined outside component to prevent effect dependency churn and repeated socket re-subscriptions
const ORDER_BOOK_EVENTS: OrderEventType[] = [
  'order_event',
  'analyzer_update',
  'cancel_order_event',
  'modify_order_event',
  'close_position_event',
]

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

/** One spelling per status: some brokers write "trigger_pending". */
function normaliseOrderStatus(status: unknown): string {
  return String(status ?? '')
    .trim()
    .toLowerCase()
    .replace(/_/g, ' ')
}

/**
 * Orders still working at the exchange, which can be modified or cancelled.
 * An SL or SL-M order waits in "trigger pending" until its trigger price is
 * touched; it is as much a working order as an "open" one.
 */
function isWorkingOrder(status: unknown): boolean {
  const s = normaliseOrderStatus(status)
  return s === 'open' || s === 'trigger pending'
}

function countOrders(orders: Order[]): OrderStats {
  const count = (is: (order: Order) => boolean) => orders.filter(is).length
  const hasStatus = (status: string) => (order: Order) =>
    normaliseOrderStatus(order.order_status) === status
  return {
    total_buy_orders: count((order) => order.action === 'BUY'),
    total_sell_orders: count((order) => order.action === 'SELL'),
    total_completed_orders: count(hasStatus('complete')),
    total_open_orders: count((order) => isWorkingOrder(order.order_status)),
    total_rejected_orders: count(hasStatus('rejected')),
  }
}

/*
 * Below 768 a row reads in lines: symbol and side, then price; the tags, the
 * quantity, then the trigger; the strategy; the status and time, then the order
 * id; and on a working order its Cancel and Modify. The numbers are the cells'
 * places.
 */
const ROW = cn(
  REFLOW_ROW,
  'max-md:before:order-[4] max-md:after:order-[10] md:max-[105rem]:[&>td]:px-1.5'
)

/*
 * Cancel and Modify on a phone: two 100 wide buttons at the right of their
 * own line. Cancel's left margin is the line less both buttons and their gap,
 * so it never fits beside the status and order id and always starts a line.
 * The gap is the row's gap-x-2 in rem, so the pair stays on one line at any
 * default font size.
 */
const PHONE_ACTION = 'max-md:h-11 max-md:w-[100px] max-md:px-4 max-md:text-sm'

/*
 * Cancel and Modify pin at the right beside Symbol, so nothing
 * a trader acts on scrolls away. Modify is 72 wide, so Cancel pins 72 in.
 * The scrolling columns fade out under Cancel's left edge in the cell's own
 * ground, the cue that the table scrolls on.
 */
const PIN_CANCEL = cn(
  PIN,
  'md:max-[105rem]:right-[72px] md:max-[105rem]:shadow-[inset_1px_0_0_var(--color-line)]',
  'md:max-[105rem]:before:pointer-events-none md:max-[105rem]:before:absolute md:max-[105rem]:before:inset-y-0 md:max-[105rem]:before:right-full md:max-[105rem]:before:w-4 md:max-[105rem]:before:bg-linear-to-l md:max-[105rem]:before:to-transparent'
)
const PIN_MODIFY = cn(PIN, 'md:max-[105rem]:right-0')

// The fade's ground: the header's, and a row's at rest and under the pointer.
const FADE_HEAD = 'md:max-[105rem]:before:from-raised'
const FADE_CELL =
  'md:max-[105rem]:before:from-surface md:max-[105rem]:group-hover/row:before:from-raised'

// The last scrolling column keeps clear of the fade once scrolled to the end.
const CLEAR_FADE = 'md:max-[105rem]:pr-4!'

export default function OrderBook() {
  const { apiKey, user } = useAuthStore()
  const { isCrypto } = useSupportedExchanges()
  // The phone width the band lays out for: it mounts the Orders tools in one
  // place per width, so keyboard and screen-reader order follow what is drawn.
  const phone = useMediaQuery(PHONE_QUERY)
  const formatCurrency = useMemo(() => makeFormatCurrency(user?.broker), [user?.broker])
  const [orders, setOrders] = useState<Order[]>([])
  const [stats, setStats] = useState<OrderStats | null>(null)
  const [isLoading, setIsLoading] = useState(true)
  const [isRefreshing, setIsRefreshing] = useState(false)
  const [error, setError] = useState<string | null>(null)

  // Filter state
  const [statusFilter, setStatusFilter] = useState<string[]>([])
  const [strategyFilter, setStrategyFilter] = useState<string[]>([])
  const { senders, read: readStrategies } = useOrderStrategies('orders')
  const [settingsOpen, setSettingsOpen] = useState(false)
  // The page band carries the Orders tab's tools, so the page holds which tab
  // shows rather than leaving it inside Tabs.
  const [tab, setTab] = useState('orders')

  // Sort state - Default: most recent first
  const [sortConfig, setSortConfig] = useState<SortConfig>({
    key: 'timestamp',
    direction: 'desc',
  })

  // Modify order state
  const [modifyDialogOpen, setModifyDialogOpen] = useState(false)
  const [modifyingOrder, setModifyingOrder] = useState<Order | null>(null)
  const [quotes, setQuotes] = useState<QuotesData | null>(null)
  const [isLoadingQuotes, setIsLoadingQuotes] = useState(false)
  const [modifyForm, setModifyForm] = useState({
    quantity: 0,
    price: 0,
    trigger_price: 0,
    pricetype: 'MARKET' as string,
    product: 'MIS' as string,
  })

  // The orders of the strategies chosen. One whose strategy is not known stays in view.
  const ordersOfStrategies = useMemo(() => {
    if (strategyFilter.length === 0) return orders
    return orders.filter((order) => {
      const sender = senderOf(order, senders)
      return sender === null || strategyFilter.includes(sender)
    })
  }, [orders, strategyFilter, senders])

  // Filter and Sort orders
  const sortedAndFilteredOrders = useMemo(() => {
    // 1. Filter Logic
    const filtered =
      statusFilter.length === 0
        ? ordersOfStrategies
        : ordersOfStrategies.filter((order) =>
            statusFilter.includes(normaliseOrderStatus(order.order_status))
          )

    // 2. Sort Logic
    return [...filtered].sort((a, b) => {
      const aValue = a[sortConfig.key]
      const bValue = b[sortConfig.key]

      if (sortConfig.key === 'timestamp') {
        const aTime = parseTimestamp(aValue as string)
        const bTime = parseTimestamp(bValue as string)
        return sortConfig.direction === 'asc' ? aTime - bTime : bTime - aTime
      }

      // Numeric comparison for Price (broker payloads may carry it as string)
      if (sortConfig.key === 'price') {
        const aPrice = Number(aValue) || 0
        const bPrice = Number(bValue) || 0
        return sortConfig.direction === 'asc' ? aPrice - bPrice : bPrice - aPrice
      }

      // Standard string comparison for Symbol, Action, and Status
      if (aValue < bValue) return sortConfig.direction === 'asc' ? -1 : 1
      if (aValue > bValue) return sortConfig.direction === 'asc' ? 1 : -1

      // Symbol sort groups orders by instrument; order each group by price
      // so the book reads as a ladder per instrument (issue #1339 part 2).
      if (sortConfig.key === 'symbol') {
        return (Number(a.price) || 0) - (Number(b.price) || 0)
      }
      return 0
    })
  }, [ordersOfStrategies, statusFilter, sortConfig])

  const requestSort = (key: SortKey) => {
    setSortConfig((prev) => ({
      key,
      direction: prev.key === key && prev.direction === 'asc' ? 'desc' : 'asc',
    }))
  }

  const hasActiveFilters = statusFilter.length > 0 || strategyFilter.length > 0

  const toggleStatusFilter = (status: string) => {
    setStatusFilter((prev) => {
      if (prev.includes(status)) {
        return prev.filter((s) => s !== status)
      }
      return [...prev, status]
    })
  }

  const toggleStrategyFilter = (sender: string) => {
    setStrategyFilter((prev) =>
      prev.includes(sender) ? prev.filter((s) => s !== sender) : [...prev, sender]
    )
  }

  const clearFilters = () => {
    setStatusFilter([])
    setStrategyFilter([])
  }

  const fetchOrders = useCallback(
    async (showRefresh = false) => {
      if (!apiKey) {
        setIsLoading(false)
        return
      }

      if (showRefresh) setIsRefreshing(true)

      try {
        const response = await tradingApi.getOrders(apiKey)
        if (response.status === 'success' && response.data) {
          const read = response.data.orders || []
          setOrders(read)
          readStrategies(response.mode === 'analyze' ? 'sandbox' : 'live', read)
          setStats(response.data.statistics)
          setError(null)
        } else {
          setError(response.message || 'Failed to fetch orders')
        }
      } catch {
        setError('Failed to fetch orders')
      } finally {
        setIsLoading(false)
        setIsRefreshing(false)
      }
    },
    [apiKey, readStrategies]
  )

  useEffect(() => {
    fetchOrders()
  }, [fetchOrders])

  // Refresh on order events instead of polling
  useOrderEventRefresh(fetchOrders, {
    events: ORDER_BOOK_EVENTS,
  })

  // Listen for mode changes (live/analyze) and refresh data
  useEffect(() => {
    const unsubscribe = onModeChange(() => {
      fetchOrders()
    })
    return () => unsubscribe()
  }, [fetchOrders])

  const handleCancelOrder = async (orderid: string) => {
    try {
      const response = await tradingApi.cancelOrder(orderid)
      if (response.status === 'success') {
        showToast.success(`Order cancelled: ${orderid}`, 'orders')
        setTimeout(() => fetchOrders(true), 1000)
      } else {
        showToast.error(response.message || 'Failed to cancel order', 'orders')
      }
    } catch (error) {
      const axiosError = error as { response?: { data?: { message?: string } } }
      const message = axiosError.response?.data?.message || 'Failed to cancel order'
      showToast.error(message, 'orders')
    }
  }

  const handleCancelAllOrders = async () => {
    try {
      const response = await tradingApi.cancelAllOrders()
      if (response.status === 'success') {
        showToast.success(response.message || 'All orders cancelled', 'orders')
        // Delay refresh to allow broker to process cancellations
        setTimeout(() => fetchOrders(true), 2000)
      } else if (response.status === 'info') {
        showToast.info(response.message || 'No open orders to cancel', 'orders')
      } else {
        showToast.error(response.message || 'Failed to cancel all orders', 'orders')
      }
    } catch (error) {
      const axiosError = error as { response?: { data?: { message?: string } } }
      const message = axiosError.response?.data?.message || 'Failed to cancel all orders'
      showToast.error(message, 'orders')
    }
  }

  const openModifyDialog = async (order: Order) => {
    setModifyingOrder(order)
    setModifyForm({
      quantity: order.quantity,
      price: order.price,
      trigger_price: order.trigger_price,
      pricetype: order.pricetype,
      product: order.product,
    })
    setQuotes(null)
    setModifyDialogOpen(true)

    // Fetch quotes for the symbol
    if (apiKey) {
      setIsLoadingQuotes(true)
      try {
        const response = await tradingApi.getQuotes(apiKey, order.symbol, order.exchange)
        if (response.status === 'success' && response.data) {
          setQuotes(response.data)
        }
      } catch {
        // Silently fail - quotes are optional for order modification
      } finally {
        setIsLoadingQuotes(false)
      }
    }
  }

  const handleModifyOrder = async () => {
    if (!modifyingOrder) return

    const pt = modifyForm.pricetype
    const sendsPrice = pt === 'LIMIT' || pt === 'SL'
    const sendsTrigger = pt === 'SL' || pt === 'SL-M'

    try {
      const response = await tradingApi.modifyOrder(modifyingOrder.orderid, {
        symbol: modifyingOrder.symbol,
        exchange: modifyingOrder.exchange,
        action: modifyingOrder.action,
        product: modifyingOrder.product,
        pricetype: pt,
        quantity: modifyForm.quantity,
        ...(sendsPrice && { price: modifyForm.price }),
        ...(sendsTrigger && { trigger_price: modifyForm.trigger_price }),
      })
      if (response.status === 'success') {
        showToast.success(`Order modified: ${modifyingOrder.orderid}`, 'orders')
        setModifyDialogOpen(false)
        setTimeout(() => fetchOrders(true), 1000)
      } else {
        showToast.error(response.message || 'Failed to modify order', 'orders')
      }
    } catch (error) {
      const axiosError = error as { response?: { data?: { message?: string } } }
      const message = axiosError.response?.data?.message || 'Failed to modify order'
      showToast.error(message, 'orders')
    }
  }

  const nameOfSender = (order: Order) => {
    const sender = senderOf(order, senders)
    return sender === null ? '' : holderName(sender)
  }

  const exportToCSV = () => {
    if (sortedAndFilteredOrders.length === 0) {
      showToast.error('No data to export', 'system')
      return
    }

    try {
      const headers = [
        'Symbol',
        'Exchange',
        'Action',
        'Qty',
        'Price',
        'Trigger',
        'Type',
        ...(isCrypto ? [] : ['Product']),
        'Order ID',
        'Status',
        'Time',
        'Strategy',
      ]
      const rows = sortedAndFilteredOrders.map((o) => [
        sanitizeCSV(o.symbol),
        sanitizeCSV(o.exchange),
        sanitizeCSV(o.action),
        sanitizeCSV(o.quantity),
        sanitizeCSV(o.price),
        sanitizeCSV(o.trigger_price),
        sanitizeCSV(o.pricetype),
        ...(isCrypto ? [] : [sanitizeCSV(o.product)]),
        sanitizeCSV(o.orderid),
        sanitizeCSV(o.order_status),
        sanitizeCSV(o.timestamp),
        sanitizeCSV(nameOfSender(o)),
      ])

      const csv = [headers, ...rows].map((row) => row.join(',')).join('\n')
      const blob = new Blob([csv], { type: 'text/csv' })
      const url = URL.createObjectURL(blob)
      const a = document.createElement('a')
      a.href = url
      const filename = `orderbook_${new Date().toISOString().split('T')[0]}.csv`
      a.download = filename
      a.click()
      URL.revokeObjectURL(url)
      showToast.success(`Downloaded ${filename}`, 'clipboard')
    } catch {
      showToast.error('Failed to export CSV', 'system')
    }
  }

  const openOrders = orders.filter((o) => isWorkingOrder(o.order_status))
  const hiddenOpenOrders =
    openOrders.length - sortedAndFilteredOrders.filter((o) => isWorkingOrder(o.order_status)).length
  const counts =
    stats && strategyFilter.length > 0 && senders.matched ? countOrders(ordersOfStrategies) : stats

  const statusChip = (status: string, label: string) => (
    <FilterChip
      label={label}
      active={statusFilter.includes(status)}
      onToggle={() => toggleStatusFilter(status)}
    />
  )

  // A price of 0 is one the order does not carry: a MARKET order's price, or
  // no trigger, so it reads as --.
  const priceOrMissing = (value: number) => (Number(value) ? formatCurrency(value) : MISSING)
  const hasRows = !isLoading && !error && sortedAndFilteredOrders.length > 0
  const columnCount = isCrypto ? 13 : 14
  const sortProps = (key: SortKey) => ({
    active: sortConfig.key === key,
    direction: sortConfig.direction,
    onSort: hasRows ? () => requestSort(key) : undefined,
  })

  /*
   * The Orders tab's tools. From 768 they sit before Cancel All on the band's
   * first line; on a phone they follow the tabs on the second. They mount in
   * one place only, so keyboard and screen-reader order follow the screen.
   */
  const orderTools = (
    <div className="col-start-2 row-start-2 flex items-center gap-1 pr-1.5 md:row-start-1 md:gap-2 md:pr-0 md:pl-4">
      {/* Settings Button */}
      <Dialog open={settingsOpen} onOpenChange={setSettingsOpen}>
        <DialogTrigger asChild>
          <Button variant="secondary" className={cn('relative', PHONE_TOOL, TABLET_TOOL)}>
            <SlidersHorizontal />
            <span className="max-md:sr-only">Filters</span>
            {hasActiveFilters && <FilterDot />}
          </Button>
        </DialogTrigger>
        <DialogContent className="sm:max-w-[448px]">
          <DialogHeader>
            <DialogTitle>Order Filters</DialogTitle>
            <DialogDescription>Filter orders by status or strategy</DialogDescription>
          </DialogHeader>

          <div className="space-y-5">
            {/* Order Status */}
            <div className="space-y-2">
              <Label className={FILTER_GROUP_LABEL}>Order Status</Label>
              <div className="flex flex-wrap gap-2">
                {statusChip('complete', 'Complete')}
                {statusChip('open', 'Open')}
                {statusChip('trigger pending', 'Trigger Pending')}
                {statusChip('rejected', 'Rejected')}
                {statusChip('cancelled', 'Cancelled')}
              </div>
            </div>

            <StrategyFilter
              senders={senders}
              chosen={strategyFilter}
              onToggle={toggleStrategyFilter}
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
        onClick={() => fetchOrders(true)}
        disabled={isRefreshing}
      >
        <RefreshCw className={cn(isRefreshing && 'animate-spin')} />
        <span className="max-md:sr-only">Refresh</span>
      </Button>
      <Button variant="outline" className={cn(PHONE_TOOL, TABLET_TOOL)} onClick={exportToCSV}>
        <Download />
        <span className="max-md:sr-only">Export</span>
      </Button>
    </div>
  )

  return (
    <div data-page-flush className="flex min-w-0 flex-col">
      {/* The top bar carries the title; the h1 stays for assistive technology. */}
      <h1 className="sr-only">Order Book</h1>

      <Tabs value={tab} onValueChange={setTab} className="gap-0">
        {/*
         * The band and the tab strip. From 768 the description, the Orders
         * tools and Cancel All share the first line and the tabs the second;
         * on a phone Cancel All stays beside the description and the tools
         * sit at the right of the tabs. The DOM follows that order at each
         * width.
         */}
        <div className="bg-surface grid grid-cols-[minmax(0,1fr)_auto] md:grid-cols-[minmax(0,1fr)_auto_auto]">
          <div
            aria-hidden="true"
            className={cn('col-span-full row-start-1 border-b border-line', RULE)}
          />
          <div
            aria-hidden="true"
            className={cn('col-span-full row-start-2 border-b border-line', RULE)}
          />
          <div className="col-start-1 row-start-1 flex min-h-14 min-w-0 items-center pl-3 xl:pl-4">
            <p className="text-text-2 truncate text-sm leading-5">View and manage your orders</p>
          </div>

          {tab === 'orders' && !phone && orderTools}

          {tab === 'orders' && (
            <div className="col-start-2 row-start-1 flex items-center pr-3 pl-3 md:col-start-3 md:pl-4 xl:pr-4">
              <AlertDialog>
                <AlertDialogTrigger asChild>
                  <Button
                    variant="danger-outline"
                    className={cn('max-md:h-11 max-md:px-4', TABLET_TOOL)}
                    disabled={openOrders.length === 0}
                  >
                    <X />
                    Cancel All
                  </Button>
                </AlertDialogTrigger>
                <AlertDialogContent>
                  <AlertDialogHeader>
                    <AlertDialogTitle>Cancel All Orders?</AlertDialogTitle>
                    <AlertDialogDescription>
                      This will cancel all {openOrders.length} open orders
                      {hiddenOpenOrders > 0 && `, also the ${hiddenOpenOrders} your filters hide`}.
                      This action cannot be undone.
                    </AlertDialogDescription>
                  </AlertDialogHeader>
                  <AlertDialogFooter>
                    <AlertDialogCancel className="max-md:h-11">Keep Orders</AlertDialogCancel>
                    {/* The final confirm is the one solid danger. */}
                    <AlertDialogAction
                      className={cn(buttonVariants({ variant: 'destructive' }), 'max-md:h-11')}
                      onClick={handleCancelAllOrders}
                    >
                      Cancel All
                    </AlertDialogAction>
                  </AlertDialogFooter>
                </AlertDialogContent>
              </AlertDialog>
            </div>
          )}

          <TabsList className="col-start-1 row-start-2 h-13 border-transparent md:col-span-full md:h-10 xl:pl-1">
            <TabsTrigger value="orders" className="flex-none">
              Orders
            </TabsTrigger>
            <TabsTrigger value="gtt" className="flex-none">
              GTT
            </TabsTrigger>
          </TabsList>

          {tab === 'orders' && phone && orderTools}
        </div>

        <TabsContent value="orders">
          {/* Active Filters Bar */}
          {hasActiveFilters && (
            <ActiveFiltersRow
              values={statusFilter}
              strategies={strategyFilter}
              onClear={clearFilters}
            />
          )}
          <StrategiesNotRead what="orders" senders={senders} filtered={strategyFilter.length > 0} />

          {/* The day's counts from the server, or of the strategies chosen, whatever the status filter. */}
          <SummaryStrip
            columns="grid-cols-5"
            items={[
              { label: 'Buy Orders', value: counts?.total_buy_orders ?? MISSING },
              { label: 'Sell Orders', value: counts?.total_sell_orders ?? MISSING },
              { label: 'Completed', value: counts?.total_completed_orders ?? MISSING },
              { label: 'Open', value: counts?.total_open_orders ?? MISSING },
              { label: 'Rejected', value: counts?.total_rejected_orders ?? MISSING },
            ]}
          />

          {/* Orders Table */}
          <Table className="max-md:block md:max-xl:text-xs">
            <TableHeader className="max-md:block">
              <TableRow className={cn(SORT_BAR_ROW, 'md:max-[105rem]:[&>th]:px-1.5')}>
                <SortHead
                  label="Symbol"
                  {...sortProps('symbol')}
                  className={cn('2xl:w-32', PIN_SYMBOL, PINNED_HEAD)}
                />
                <TableHead className={cn('w-[72px]', SORT_BAR_HIDE)}>Exchange</TableHead>
                <SortHead label="Action" {...sortProps('action')} className="w-16" />
                <TableHead className={cn('w-16 text-right', SORT_BAR_HIDE)}>Qty</TableHead>
                <SortHead
                  label="Price"
                  align="right"
                  {...sortProps('price')}
                  className="w-[104px]"
                />
                <TableHead className={cn('w-24 text-right', SORT_BAR_HIDE)}>Trigger</TableHead>
                <TableHead className={cn('w-[72px]', SORT_BAR_HIDE)}>Type</TableHead>
                {!isCrypto && <TableHead className={cn('w-16', SORT_BAR_HIDE)}>Product</TableHead>}
                <TableHead className={SORT_BAR_HIDE}>Strategy</TableHead>
                <TableHead className={cn('w-[124px]', SORT_BAR_HIDE)}>Order ID</TableHead>
                <SortHead label="Status" {...sortProps('order_status')} className="w-[124px]" />
                <SortHead
                  label="Time"
                  {...sortProps('timestamp')}
                  className={cn('w-[100px]', CLEAR_FADE)}
                />
                <TableHead
                  className={cn(
                    'w-16 text-center',
                    PIN_CANCEL,
                    PINNED_HEAD,
                    FADE_HEAD,
                    SORT_BAR_HIDE
                  )}
                >
                  Cancel
                </TableHead>
                <TableHead
                  className={cn(
                    'w-[72px] min-w-[72px] text-center',
                    PIN_MODIFY,
                    PINNED_HEAD,
                    SORT_BAR_HIDE
                  )}
                >
                  Modify
                </TableHead>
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
                    'w-9',
                    'w-8',
                    'w-16',
                    'w-14',
                    'w-12',
                    ...(isCrypto ? [] : ['w-9']),
                    'w-20',
                    'w-24',
                    'w-16',
                    'w-16',
                    'w-5',
                    'w-5',
                  ]}
                />
              ) : error ? (
                <StateRow colSpan={columnCount}>
                  <BookError message={error} />
                </StateRow>
              ) : sortedAndFilteredOrders.length === 0 ? (
                <StateRow colSpan={columnCount}>
                  {hasActiveFilters ? (
                    <EmptyState
                      icon={Funnel}
                      title="No orders match your filters"
                      description="Try adjusting or clearing your filters to see results."
                      action={
                        <Button variant="ghost" size="sm" onClick={clearFilters}>
                          Clear Filters
                        </Button>
                      }
                    />
                  ) : (
                    <EmptyState
                      icon={ClipboardList}
                      title="No orders today"
                      description="Orders you place will display here."
                    />
                  )}
                </StateRow>
              ) : (
                keyedRows(sortedAndFilteredOrders, (o) => o.orderid).map(({ key, row: order }) => {
                  // A status this page has no style for keeps its own words and
                  // an empty ring; it is never shown as "open" when it is not.
                  const normalised = normaliseOrderStatus(order.order_status)
                  const tone = ORDER_STATUS_TONE[normalised]
                  const statusLabel = tone ? normalised : String(order.order_status ?? '')
                  const canCancel = isWorkingOrder(order.order_status)

                  return (
                    <TableRow key={key} className={cn('group/row', ROW)}>
                      <TableCell
                        className={cn('font-medium', PIN_SYMBOL, PINNED_CELL, 'max-md:order-[1]')}
                      >
                        <ChartSymbolLink
                          symbol={order.symbol}
                          exchange={order.exchange}
                          className="font-mono"
                        />
                      </TableCell>
                      <TableCell className="max-md:order-[5]">
                        <Badge variant="secondary" className="font-mono">
                          {order.exchange}
                        </Badge>
                      </TableCell>
                      <TableCell className="max-md:order-[2]">
                        <Badge variant={sideVariant(order.action)} className="font-mono">
                          {order.action}
                        </Badge>
                      </TableCell>
                      <TableCell className="text-right font-mono tabular-nums max-md:order-[8]">
                        <PhoneLabel>Qty</PhoneLabel>
                        {order.quantity}
                      </TableCell>
                      <TableCell className="text-right font-mono tabular-nums max-md:order-[3] max-md:ml-auto max-md:font-medium">
                        {priceOrMissing(order.price)}
                      </TableCell>
                      <TableCell className="text-right font-mono tabular-nums max-md:order-[9] max-md:ml-auto max-md:text-xs">
                        <PhoneLabel>Trigger</PhoneLabel>
                        {priceOrMissing(order.trigger_price)}
                      </TableCell>
                      <TableCell className="max-md:order-[6]">
                        <Badge variant="secondary" className="font-mono">
                          {order.pricetype}
                        </Badge>
                      </TableCell>
                      {!isCrypto && (
                        <TableCell className="max-md:order-[7]">
                          <Badge variant="secondary" className="font-mono">
                            {order.product}
                          </Badge>
                        </TableCell>
                      )}
                      <TableCell className="max-md:order-[10] max-md:basis-full">
                        <PhoneLabel>Strategy</PhoneLabel>
                        <SenderTag sender={senderOf(order, senders)} senders={senders} />
                      </TableCell>
                      <TableCell className="text-text-2 font-mono text-xs max-md:order-[13] max-md:ml-auto">
                        {order.orderid}
                      </TableCell>
                      <TableCell className="max-md:order-[11]">
                        <Badge variant={tone ?? 'status-unknown'}>{statusLabel}</Badge>
                      </TableCell>
                      <TableCell
                        className={cn(
                          'text-text-2 font-mono text-xs max-md:order-[12]',
                          CLEAR_FADE
                        )}
                      >
                        {`${earlierDay(order.timestamp)}${formatTime(order.timestamp)}`}
                      </TableCell>
                      <TableCell
                        className={cn(
                          'text-center',
                          PIN_CANCEL,
                          PINNED_CELL,
                          FADE_CELL,
                          'py-1 max-md:order-[14] max-md:mt-1.5 max-md:ml-[calc(100%_-_200px_-_var(--spacing)_*_2)] max-md:empty:hidden'
                        )}
                      >
                        {canCancel && (
                          <Button
                            variant="ghost"
                            size="icon-sm"
                            className={cn(
                              'text-loss hover:bg-loss-soft/56 hover:text-loss active:bg-loss-soft active:text-loss max-md:border-loss',
                              PHONE_ACTION
                            )}
                            onClick={() => handleCancelOrder(order.orderid)}
                            aria-label={`Cancel order ${order.orderid}`}
                          >
                            <X />
                            <span className="md:hidden">Cancel</span>
                          </Button>
                        )}
                      </TableCell>
                      <TableCell
                        className={cn(
                          'text-center',
                          PIN_MODIFY,
                          PINNED_CELL,
                          'py-1 max-md:order-[15] max-md:mt-1.5 max-md:empty:hidden'
                        )}
                      >
                        {canCancel && (
                          <Button
                            variant="ghost"
                            size="icon-sm"
                            className={cn('text-foreground max-md:border-edge', PHONE_ACTION)}
                            onClick={() => openModifyDialog(order)}
                            aria-label={`Modify order for ${order.symbol}`}
                          >
                            <Pencil />
                            <span className="md:hidden">Modify</span>
                          </Button>
                        )}
                      </TableCell>
                    </TableRow>
                  )
                })
              )}
            </TableBody>
          </Table>
        </TabsContent>

        <TabsContent value="gtt">
          <div className="p-3 xl:p-4">
            <GttTab />
          </div>
        </TabsContent>
      </Tabs>

      {/* Modify Order Dialog */}
      <Dialog open={modifyDialogOpen} onOpenChange={setModifyDialogOpen}>
        <DialogContent className="max-h-[calc(100dvh-2rem)] overflow-y-auto sm:max-w-[560px]">
          <DialogHeader>
            <DialogTitle className="flex items-center gap-2">
              <span>Modify Order</span>
              <Badge variant={sideVariant(modifyingOrder?.action)} className="font-mono">
                {modifyingOrder?.action}
              </Badge>
            </DialogTitle>
            <DialogDescription className="sr-only">Modify order details</DialogDescription>
          </DialogHeader>

          {/* Symbol and Order Info */}
          <div className="bg-raised space-y-3 rounded-md p-4">
            <div className="flex items-start justify-between gap-4">
              <div className="min-w-0 space-y-1">
                <div className="font-mono text-lg leading-7 font-semibold break-all">
                  {modifyingOrder?.symbol}
                </div>
                <Badge variant="outline" className="font-mono">
                  {modifyingOrder?.exchange}
                </Badge>
              </div>
              <div className="shrink-0 text-right">
                <div className={MICRO}>Order ID</div>
                <div className="font-mono text-sm leading-5">{modifyingOrder?.orderid}</div>
              </div>
            </div>
            <div
              className={cn(
                'flex flex-wrap items-center gap-x-4 gap-y-2 border-t border-line pt-3',
                RULE
              )}
            >
              <div className="flex items-center gap-2">
                <span className="text-text-2 text-xs">Type:</span>
                <Badge variant="outline" className="font-mono">
                  {modifyForm.pricetype}
                </Badge>
              </div>
              {!isCrypto && (
                <div className="flex items-center gap-2">
                  <span className="text-text-2 text-xs">Product:</span>
                  <Badge variant="outline" className="font-mono">
                    {modifyForm.product}
                  </Badge>
                </div>
              )}
              <div className="flex items-center gap-2">
                <span className="text-text-2 text-xs">Qty:</span>
                <span className="font-mono text-sm font-semibold">{modifyForm.quantity}</span>
              </div>
            </div>
          </div>

          {/* Market Quotes Section */}
          <MarketData quotes={quotes} isLoading={isLoadingQuotes} formatCurrency={formatCurrency} />

          {/* Editable Fields - Based on Order Type */}
          <div className="grid gap-3">
            {/* Quantity field - shown for all modifiable order types (LIMIT, SL, SL-M) */}
            {modifyForm.pricetype !== 'MARKET' && (
              <div className="grid grid-cols-[112px_minmax(0,1fr)] items-center gap-4 sm:grid-cols-[120px_minmax(0,1fr)]">
                <Label htmlFor="quantity" className="sm:justify-end">
                  Quantity
                </Label>
                <Input
                  id="quantity"
                  type="number"
                  step={isCrypto ? 'any' : '1'}
                  min="0"
                  value={modifyForm.quantity}
                  onChange={(e) => {
                    const raw = e.target.value
                    const parsed = isCrypto ? parseFloat(raw) : parseInt(raw, 10)
                    setModifyForm({ ...modifyForm, quantity: Number.isFinite(parsed) ? parsed : 0 })
                  }}
                  className="text-right font-mono tabular-nums max-md:h-11"
                />
              </div>
            )}
            {/* Price field - shown for LIMIT and SL orders */}
            {(modifyForm.pricetype === 'LIMIT' || modifyForm.pricetype === 'SL') && (
              <div className="grid grid-cols-[112px_minmax(0,1fr)] items-center gap-4 sm:grid-cols-[120px_minmax(0,1fr)]">
                <Label htmlFor="price" className="sm:justify-end">
                  Price
                </Label>
                <Input
                  id="price"
                  type="number"
                  step="0.05"
                  value={modifyForm.price}
                  onChange={(e) =>
                    setModifyForm({ ...modifyForm, price: parseFloat(e.target.value) || 0 })
                  }
                  className="text-right font-mono tabular-nums max-md:h-11"
                />
              </div>
            )}
            {/* Trigger Price field - shown for SL and SL-M orders */}
            {(modifyForm.pricetype === 'SL' || modifyForm.pricetype === 'SL-M') && (
              <div className="grid grid-cols-[112px_minmax(0,1fr)] items-center gap-4 sm:grid-cols-[120px_minmax(0,1fr)]">
                <Label htmlFor="trigger_price" className="sm:justify-end">
                  Trigger Price
                </Label>
                <Input
                  id="trigger_price"
                  type="number"
                  step="0.05"
                  value={modifyForm.trigger_price}
                  onChange={(e) =>
                    setModifyForm({ ...modifyForm, trigger_price: parseFloat(e.target.value) || 0 })
                  }
                  className="text-right font-mono tabular-nums max-md:h-11"
                />
              </div>
            )}
            {/* Info for MARKET orders */}
            {modifyForm.pricetype === 'MARKET' && (
              <div className="text-text-2 py-2 text-center text-sm">
                Market orders cannot be modified. Cancel and place a new order.
              </div>
            )}
          </div>
          <DialogFooter>
            <Button
              variant="outline"
              className="max-md:h-11"
              onClick={() => setModifyDialogOpen(false)}
            >
              Cancel
            </Button>
            <Button className="max-md:h-11" onClick={handleModifyOrder}>
              Modify Order
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  )
}
