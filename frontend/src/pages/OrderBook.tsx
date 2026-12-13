import {
  ArrowDown,
  ArrowUp,
  CheckCircle2,
  ClipboardList,
  Clock,
  Download,
  FilterX,
  Loader2,
  Pencil,
  RefreshCw,
  Settings2,
  X,
  XCircle,
} from 'lucide-react'
import { useCallback, useEffect, useMemo, useState } from 'react'
import { type QuotesData, tradingApi } from '@/api/trading'
import { ChartSymbolLink } from '@/components/trading/ChartSymbolLink'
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
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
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
import { type OrderEventType, useOrderEventRefresh } from '@/hooks/useOrderEventRefresh'
import { shownDecimals, snapTick } from '@/lib/trading/format'
// Note: AlertDialog still used for Cancel All Orders
import { useSupportedExchanges } from '@/hooks/useSupportedExchanges'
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

type OrderWithTickSize = Order & { tick_size?: number | null }
type QuotesWithTickSize = QuotesData & { tick_size?: number | null }

function validTickSize(value: unknown): number {
  const tick = Number(value)
  return Number.isFinite(tick) && tick > 0 ? tick : 0
}

function priceDecimalsForTickSize(value: unknown, referencePrice: number): number {
  const tick = validTickSize(value)
  return shownDecimals(tick > 0 ? tick : undefined, referencePrice)
}

// Fixed: Defined outside component to prevent effect dependency churn and repeated socket re-subscriptions
const ORDER_BOOK_EVENTS: OrderEventType[] = [
  'order_event',
  'analyzer_update',
  'cancel_order_event',
  'modify_order_event',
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
  if (!timestamp) return '-'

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

const statusConfig: Record<string, { icon: typeof CheckCircle2; color: string; label: string }> = {
  complete: { icon: CheckCircle2, color: 'text-green-500', label: 'complete' },
  rejected: { icon: XCircle, color: 'text-red-500', label: 'rejected' },
  cancelled: { icon: XCircle, color: 'text-gray-500', label: 'cancelled' },
  open: { icon: Clock, color: 'text-blue-500', label: 'open' },
  'trigger pending': { icon: Clock, color: 'text-amber-500', label: 'trigger pending' },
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

/**
 * One filter toggle. Defined at module scope so it keeps its identity across
 * renders: a component declared inside the page is a new type on each render,
 * and the button would be remounted, losing keyboard focus, on every toggle.
 */
function FilterChip({
  label,
  active,
  onToggle,
}: {
  label: string
  active: boolean
  onToggle: () => void
}) {
  return (
    <Button
      variant={active ? 'default' : 'outline'}
      size="sm"
      className={cn('rounded-full', active && 'bg-pink-500 hover:bg-pink-600')}
      onClick={onToggle}
    >
      {label}
    </Button>
  )
}

export default function OrderBook() {
  const { apiKey, user } = useAuthStore()
  const { isCrypto } = useSupportedExchanges()
  const formatCurrency = useMemo(() => makeFormatCurrency(user?.broker), [user?.broker])
  const [orders, setOrders] = useState<Order[]>([])
  const [stats, setStats] = useState<OrderStats | null>(null)
  const [isLoading, setIsLoading] = useState(true)
  const [isRefreshing, setIsRefreshing] = useState(false)
  const [error, setError] = useState<string | null>(null)

  // Filter state
  const [statusFilter, setStatusFilter] = useState<string[]>([])
  const [settingsOpen, setSettingsOpen] = useState(false)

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
  const orderTickSize = validTickSize((modifyingOrder as OrderWithTickSize | null)?.tick_size)
  const quoteTickSize = validTickSize((quotes as QuotesWithTickSize | null)?.tick_size)
  const modifyTickSize = orderTickSize || quoteTickSize
  const snapModifyPrice = (price: number) =>
    modifyTickSize > 0 ? snapTick(price, modifyTickSize, 0) : price

  // Filter and Sort orders
  const sortedAndFilteredOrders = useMemo(() => {
    // 1. Filter Logic
    const filtered =
      statusFilter.length === 0
        ? orders
        : orders.filter((order) => statusFilter.includes(normaliseOrderStatus(order.order_status)))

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
  }, [orders, statusFilter, sortConfig])

  const requestSort = (key: SortKey) => {
    setSortConfig((prev) => ({
      key,
      direction: prev.key === key && prev.direction === 'asc' ? 'desc' : 'asc',
    }))
  }

  const hasActiveFilters = statusFilter.length > 0

  const toggleStatusFilter = (status: string) => {
    setStatusFilter((prev) => {
      if (prev.includes(status)) {
        return prev.filter((s) => s !== status)
      }
      return [...prev, status]
    })
  }

  const clearFilters = () => {
    setStatusFilter([])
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
          setOrders(response.data.orders || [])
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
    [apiKey]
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
        ...(sendsPrice && { price: snapModifyPrice(modifyForm.price) }),
        ...(sendsTrigger && { trigger_price: snapModifyPrice(modifyForm.trigger_price) }),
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

  const statusChip = (status: string, label: string) => (
    <FilterChip
      label={label}
      active={statusFilter.includes(status)}
      onToggle={() => toggleStatusFilter(status)}
    />
  )

  return (
    <div className="space-y-6">
      {/* Page Header */}
      <div>
        <h1 className="text-3xl font-bold tracking-tight">Order Book</h1>
        <p className="text-muted-foreground">View and manage your orders</p>
      </div>

      <Tabs defaultValue="orders" className="space-y-6">
        <TabsList className="h-10">
          <TabsTrigger value="orders" className="min-w-[110px] text-sm">
            Orders
          </TabsTrigger>
          <TabsTrigger value="gtt" className="min-w-[110px] text-sm">
            GTT
          </TabsTrigger>
        </TabsList>

        <TabsContent value="orders" className="space-y-6">
          {/* Orders tab toolbar */}
          <div className="flex items-center justify-end gap-2 flex-wrap">
            {/* Settings Button */}
            <Dialog open={settingsOpen} onOpenChange={setSettingsOpen}>
              <DialogTrigger asChild>
                <Button
                  variant={hasActiveFilters ? 'default' : 'outline'}
                  size="sm"
                  className="relative"
                >
                  <Settings2 className="h-4 w-4 mr-2" />
                  Filters
                  {hasActiveFilters && (
                    <span className="absolute -top-1 -right-1 w-2.5 h-2.5 bg-red-500 rounded-full" />
                  )}
                </Button>
              </DialogTrigger>
              <DialogContent className="max-w-md">
                <DialogHeader>
                  <DialogTitle>Order Filters</DialogTitle>
                  <DialogDescription>Filter orders by status</DialogDescription>
                </DialogHeader>

                <div className="space-y-6 py-4">
                  {/* Order Status */}
                  <div className="space-y-3">
                    <Label className="text-xs font-semibold uppercase tracking-wider text-muted-foreground">
                      Order Status
                    </Label>
                    <div className="flex flex-wrap gap-2">
                      {statusChip('complete', 'Complete')}
                      {statusChip('open', 'Open')}
                      {statusChip('trigger pending', 'Trigger Pending')}
                      {statusChip('rejected', 'Rejected')}
                      {statusChip('cancelled', 'Cancelled')}
                    </div>
                  </div>
                </div>

                <DialogFooter>
                  <Button variant="ghost" onClick={clearFilters}>
                    Clear All
                  </Button>
                  <Button onClick={() => setSettingsOpen(false)}>Done</Button>
                </DialogFooter>
              </DialogContent>
            </Dialog>

            <Button
              variant="outline"
              size="sm"
              onClick={() => fetchOrders(true)}
              disabled={isRefreshing}
            >
              <RefreshCw className={cn('h-4 w-4 mr-2', isRefreshing && 'animate-spin')} />
              Refresh
            </Button>
            <Button variant="outline" size="sm" onClick={exportToCSV}>
              <Download className="h-4 w-4 mr-2" />
              Export
            </Button>
            <AlertDialog>
              <AlertDialogTrigger asChild>
                <Button variant="destructive" size="sm" disabled={openOrders.length === 0}>
                  <X className="h-4 w-4 mr-2" />
                  Cancel All
                </Button>
              </AlertDialogTrigger>
              <AlertDialogContent>
                <AlertDialogHeader>
                  <AlertDialogTitle>Cancel All Orders?</AlertDialogTitle>
                  <AlertDialogDescription>
                    This will cancel all {openOrders.length} open orders. This action cannot be
                    undone.
                  </AlertDialogDescription>
                </AlertDialogHeader>
                <AlertDialogFooter>
                  <AlertDialogCancel>Keep Orders</AlertDialogCancel>
                  <AlertDialogAction onClick={handleCancelAllOrders}>Cancel All</AlertDialogAction>
                </AlertDialogFooter>
              </AlertDialogContent>
            </AlertDialog>
          </div>

          {/* Active Filters Bar */}
          {hasActiveFilters && (
            <div className="flex flex-wrap items-center gap-3">
              <span className="text-sm text-muted-foreground">Active Filters:</span>
              {statusFilter.map((status) => (
                <Badge
                  key={status}
                  variant="secondary"
                  className="bg-pink-500/10 text-pink-600 border-pink-500/30"
                >
                  {status}
                </Badge>
              ))}
              <Button
                variant="outline"
                size="sm"
                className="text-red-500 border-red-500/50 hover:bg-red-500/10"
                onClick={clearFilters}
              >
                Clear All
              </Button>
            </div>
          )}

          {/* Stats Cards */}
          <div className="grid gap-4 md:grid-cols-5">
            <Card>
              <CardHeader className="pb-2">
                <CardDescription>Buy Orders</CardDescription>
                <CardTitle className="text-2xl text-green-600">
                  {stats?.total_buy_orders ?? 0}
                </CardTitle>
              </CardHeader>
            </Card>
            <Card>
              <CardHeader className="pb-2">
                <CardDescription>Sell Orders</CardDescription>
                <CardTitle className="text-2xl text-red-600">
                  {stats?.total_sell_orders ?? 0}
                </CardTitle>
              </CardHeader>
            </Card>
            <Card>
              <CardHeader className="pb-2">
                <CardDescription>Completed</CardDescription>
                <CardTitle className="text-2xl">{stats?.total_completed_orders ?? 0}</CardTitle>
              </CardHeader>
            </Card>
            <Card>
              <CardHeader className="pb-2">
                <CardDescription>Open</CardDescription>
                <CardTitle className="text-2xl text-blue-600">
                  {stats?.total_open_orders ?? 0}
                </CardTitle>
              </CardHeader>
            </Card>
            <Card>
              <CardHeader className="pb-2">
                <CardDescription>Rejected</CardDescription>
                <CardTitle className="text-2xl text-red-600">
                  {stats?.total_rejected_orders ?? 0}
                </CardTitle>
              </CardHeader>
            </Card>
          </div>

          {/* Orders Table */}
          <Card>
            <CardContent className="py-0">
              {isLoading ? (
                <div className="flex items-center justify-center py-12">
                  <Loader2 className="h-8 w-8 animate-spin" />
                </div>
              ) : error ? (
                <div className="text-center py-12 text-muted-foreground">{error}</div>
              ) : sortedAndFilteredOrders.length === 0 ? (
                hasActiveFilters ? (
                  <EmptyState
                    icon={FilterX}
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
                )
              ) : (
                <div className="overflow-x-auto">
                  <Table>
                    <TableHeader>
                      <TableRow>
                        <TableHead
                          className="w-[120px] cursor-pointer hover:bg-muted/50 transition-colors"
                          onClick={() => requestSort('symbol')}
                        >
                          <div className="flex items-center gap-1">
                            Symbol
                            {sortConfig.key === 'symbol' &&
                              (sortConfig.direction === 'asc' ? (
                                <ArrowUp className="h-3 w-3" />
                              ) : (
                                <ArrowDown className="h-3 w-3" />
                              ))}
                          </div>
                        </TableHead>
                        <TableHead className="w-[80px]">Exchange</TableHead>
                        <TableHead
                          className="w-[70px] cursor-pointer hover:bg-muted/50 transition-colors"
                          onClick={() => requestSort('action')}
                        >
                          <div className="flex items-center gap-1">
                            Action
                            {sortConfig.key === 'action' &&
                              (sortConfig.direction === 'asc' ? (
                                <ArrowUp className="h-3 w-3" />
                              ) : (
                                <ArrowDown className="h-3 w-3" />
                              ))}
                          </div>
                        </TableHead>
                        <TableHead className="w-[70px] text-right">Qty</TableHead>
                        <TableHead
                          className="w-[100px] text-right cursor-pointer hover:bg-muted/50 transition-colors"
                          onClick={() => requestSort('price')}
                        >
                          <div className="flex items-center justify-end gap-1">
                            Price
                            {sortConfig.key === 'price' &&
                              (sortConfig.direction === 'asc' ? (
                                <ArrowUp className="h-3 w-3" />
                              ) : (
                                <ArrowDown className="h-3 w-3" />
                              ))}
                          </div>
                        </TableHead>
                        <TableHead className="w-[100px] text-right">Trigger</TableHead>
                        <TableHead className="w-[80px]">Type</TableHead>
                        {!isCrypto && <TableHead className="w-[70px]">Product</TableHead>}
                        <TableHead className="w-[140px]">Order ID</TableHead>
                        <TableHead
                          className="w-[100px] cursor-pointer hover:bg-muted/50 transition-colors"
                          onClick={() => requestSort('order_status')}
                        >
                          <div className="flex items-center gap-1">
                            Status
                            {sortConfig.key === 'order_status' &&
                              (sortConfig.direction === 'asc' ? (
                                <ArrowUp className="h-3 w-3" />
                              ) : (
                                <ArrowDown className="h-3 w-3" />
                              ))}
                          </div>
                        </TableHead>
                        <TableHead
                          className="w-[100px] cursor-pointer hover:bg-muted/50 transition-colors"
                          onClick={() => requestSort('timestamp')}
                        >
                          <div className="flex items-center gap-1">
                            Time
                            {sortConfig.key === 'timestamp' &&
                              (sortConfig.direction === 'asc' ? (
                                <ArrowUp className="h-3 w-3" />
                              ) : (
                                <ArrowDown className="h-3 w-3" />
                              ))}
                          </div>
                        </TableHead>
                        <TableHead className="w-[60px]">Cancel</TableHead>
                        <TableHead className="w-[60px]">Modify</TableHead>
                      </TableRow>
                    </TableHeader>
                    <TableBody>
                      {keyedRows(sortedAndFilteredOrders, (o) => o.orderid).map(
                        ({ key, row: order }) => {
                          // A status this page has no style for keeps its own
                          // words; it is never shown as "open" when it is not.
                          const status = statusConfig[normaliseOrderStatus(order.order_status)] ?? {
                            ...statusConfig.open,
                            label: String(order.order_status ?? ''),
                          }
                          const StatusIcon = status.icon
                          const canCancel = isWorkingOrder(order.order_status)

                          return (
                            <TableRow key={key}>
                              <TableCell className="font-medium">
                                <ChartSymbolLink symbol={order.symbol} exchange={order.exchange} />
                              </TableCell>
                              <TableCell>
                                <Badge variant="outline">{order.exchange}</Badge>
                              </TableCell>
                              <TableCell>
                                <Badge
                                  variant={order.action === 'BUY' ? 'default' : 'destructive'}
                                  className={order.action === 'BUY' ? 'bg-green-500' : ''}
                                >
                                  {order.action}
                                </Badge>
                              </TableCell>
                              <TableCell className="text-right font-mono">
                                {order.quantity}
                              </TableCell>
                              <TableCell className="text-right font-mono">
                                {formatCurrency(
                                  order.price,
                                  priceDecimalsForTickSize(
                                    (order as OrderWithTickSize).tick_size,
                                    order.price
                                  )
                                )}
                              </TableCell>
                              <TableCell className="text-right font-mono">
                                {formatCurrency(
                                  order.trigger_price,
                                  priceDecimalsForTickSize(
                                    (order as OrderWithTickSize).tick_size,
                                    order.trigger_price
                                  )
                                )}
                              </TableCell>
                              <TableCell>
                                <Badge variant="secondary">{order.pricetype}</Badge>
                              </TableCell>
                              {!isCrypto && (
                                <TableCell>
                                  <Badge variant="outline">{order.product}</Badge>
                                </TableCell>
                              )}
                              <TableCell className="font-mono text-xs">{order.orderid}</TableCell>
                              <TableCell>
                                <div className={cn('flex items-center gap-1', status.color)}>
                                  <StatusIcon className="h-4 w-4" />
                                  <span className="text-sm">{status.label}</span>
                                </div>
                              </TableCell>
                              <TableCell className="text-sm text-muted-foreground">
                                {formatTime(order.timestamp)}
                              </TableCell>
                              <TableCell>
                                {canCancel && (
                                  <Button
                                    variant="ghost"
                                    size="icon"
                                    className="h-8 w-8 text-destructive hover:text-destructive hover:bg-destructive/10"
                                    onClick={() => handleCancelOrder(order.orderid)}
                                    aria-label={`Cancel order ${order.orderid}`}
                                  >
                                    <X className="h-4 w-4" />
                                  </Button>
                                )}
                              </TableCell>
                              <TableCell>
                                {canCancel && (
                                  <Button
                                    variant="ghost"
                                    size="icon"
                                    className="h-8 w-8 text-blue-500 hover:text-blue-600"
                                    onClick={() => openModifyDialog(order)}
                                    aria-label={`Modify order for ${order.symbol}`}
                                  >
                                    <Pencil className="h-4 w-4" />
                                  </Button>
                                )}
                              </TableCell>
                            </TableRow>
                          )
                        }
                      )}
                    </TableBody>
                  </Table>
                </div>
              )}
            </CardContent>
          </Card>
        </TabsContent>

        <TabsContent value="gtt" className="space-y-6">
          <GttTab />
        </TabsContent>
      </Tabs>

      {/* Modify Order Dialog */}
      <Dialog open={modifyDialogOpen} onOpenChange={setModifyDialogOpen}>
        <DialogContent className="sm:max-w-[550px]">
          <DialogHeader>
            <DialogTitle className="flex items-center gap-3">
              <span>Modify Order</span>
              <Badge
                variant={modifyingOrder?.action === 'BUY' ? 'default' : 'destructive'}
                className={modifyingOrder?.action === 'BUY' ? 'bg-green-500' : ''}
              >
                {modifyingOrder?.action}
              </Badge>
            </DialogTitle>
            <DialogDescription className="sr-only">Modify order details</DialogDescription>
          </DialogHeader>

          {/* Symbol and Order Info */}
          <div className="rounded-lg border p-4 space-y-3">
            <div className="flex items-center justify-between">
              <div>
                <div className="text-lg font-semibold">{modifyingOrder?.symbol}</div>
                <div className="text-sm text-muted-foreground">{modifyingOrder?.exchange}</div>
              </div>
              <div className="text-right">
                <div className="text-xs text-muted-foreground">Order ID</div>
                <div className="font-mono text-sm">{modifyingOrder?.orderid}</div>
              </div>
            </div>
            <div className="flex items-center gap-3 pt-2 border-t">
              <div className="flex items-center gap-2">
                <span className="text-xs text-muted-foreground">Type:</span>
                <Badge variant="secondary" className="text-xs">
                  {modifyForm.pricetype}
                </Badge>
              </div>
              {!isCrypto && (
                <div className="flex items-center gap-2">
                  <span className="text-xs text-muted-foreground">Product:</span>
                  <Badge variant="outline" className="text-xs">
                    {modifyForm.product}
                  </Badge>
                </div>
              )}
              <div className="flex items-center gap-2">
                <span className="text-xs text-muted-foreground">Qty:</span>
                <span className="font-mono text-sm font-medium">{modifyForm.quantity}</span>
              </div>
            </div>
          </div>

          {/* Market Quotes Section */}
          <div className="rounded-lg border bg-muted/50 p-4">
            <div className="flex items-center justify-between mb-3">
              <span className="text-sm font-medium">Market Data</span>
              {isLoadingQuotes && <Loader2 className="h-4 w-4 animate-spin" />}
            </div>
            {quotes ? (
              <div className="grid grid-cols-4 gap-4 text-sm">
                <div>
                  <div className="text-muted-foreground text-xs">LTP</div>
                  <div className="font-mono font-semibold">
                    {formatCurrency(
                      quotes.ltp,
                      priceDecimalsForTickSize(modifyTickSize, quotes.ltp)
                    )}
                  </div>
                </div>
                <div>
                  <div className="text-muted-foreground text-xs">Bid</div>
                  <div className="font-mono text-green-600">
                    {formatCurrency(
                      quotes.bid,
                      priceDecimalsForTickSize(modifyTickSize, quotes.bid)
                    )}
                  </div>
                </div>
                <div>
                  <div className="text-muted-foreground text-xs">Ask</div>
                  <div className="font-mono text-red-600">
                    {formatCurrency(
                      quotes.ask,
                      priceDecimalsForTickSize(modifyTickSize, quotes.ask)
                    )}
                  </div>
                </div>
                <div>
                  <div className="text-muted-foreground text-xs">Prev Close</div>
                  <div className="font-mono">
                    {formatCurrency(
                      quotes.prev_close,
                      priceDecimalsForTickSize(modifyTickSize, quotes.prev_close)
                    )}
                  </div>
                </div>
                <div>
                  <div className="text-muted-foreground text-xs">Open</div>
                  <div className="font-mono">
                    {formatCurrency(
                      quotes.open,
                      priceDecimalsForTickSize(modifyTickSize, quotes.open)
                    )}
                  </div>
                </div>
                <div>
                  <div className="text-muted-foreground text-xs">High</div>
                  <div className="font-mono text-green-600">
                    {formatCurrency(
                      quotes.high,
                      priceDecimalsForTickSize(modifyTickSize, quotes.high)
                    )}
                  </div>
                </div>
                <div>
                  <div className="text-muted-foreground text-xs">Low</div>
                  <div className="font-mono text-red-600">
                    {formatCurrency(
                      quotes.low,
                      priceDecimalsForTickSize(modifyTickSize, quotes.low)
                    )}
                  </div>
                </div>
                <div>
                  <div className="text-muted-foreground text-xs">Volume</div>
                  <div className="font-mono">{quotes.volume.toLocaleString('en-IN')}</div>
                </div>
              </div>
            ) : (
              <div className="text-sm text-muted-foreground">
                {isLoadingQuotes ? 'Loading quotes...' : 'Quotes not available'}
              </div>
            )}
          </div>

          {/* Editable Fields - Based on Order Type */}
          <div className="grid gap-4 py-2">
            {/* Quantity field - shown for all modifiable order types (LIMIT, SL, SL-M) */}
            {modifyForm.pricetype !== 'MARKET' && (
              <div className="grid grid-cols-4 items-center gap-4">
                <Label htmlFor="quantity" className="text-right">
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
                  className="col-span-3"
                />
              </div>
            )}
            {/* Price field - shown for LIMIT and SL orders */}
            {(modifyForm.pricetype === 'LIMIT' || modifyForm.pricetype === 'SL') && (
              <div className="grid grid-cols-4 items-center gap-4">
                <Label htmlFor="price" className="text-right">
                  Price
                </Label>
                <Input
                  id="price"
                  type={modifyTickSize > 0 ? 'number' : 'text'}
                  inputMode="decimal"
                  step={modifyTickSize > 0 ? modifyTickSize : undefined}
                  value={modifyForm.price}
                  onChange={(e) =>
                    setModifyForm({ ...modifyForm, price: parseFloat(e.target.value) || 0 })
                  }
                  onBlur={() =>
                    setModifyForm((prev) => ({
                      ...prev,
                      price: snapModifyPrice(prev.price),
                    }))
                  }
                  className="col-span-3"
                />
              </div>
            )}
            {/* Trigger Price field - shown for SL and SL-M orders */}
            {(modifyForm.pricetype === 'SL' || modifyForm.pricetype === 'SL-M') && (
              <div className="grid grid-cols-4 items-center gap-4">
                <Label htmlFor="trigger_price" className="text-right">
                  Trigger Price
                </Label>
                <Input
                  id="trigger_price"
                  type={modifyTickSize > 0 ? 'number' : 'text'}
                  inputMode="decimal"
                  step={modifyTickSize > 0 ? modifyTickSize : undefined}
                  value={modifyForm.trigger_price}
                  onChange={(e) =>
                    setModifyForm({ ...modifyForm, trigger_price: parseFloat(e.target.value) || 0 })
                  }
                  onBlur={() =>
                    setModifyForm((prev) => ({
                      ...prev,
                      trigger_price: snapModifyPrice(prev.trigger_price),
                    }))
                  }
                  className="col-span-3"
                />
              </div>
            )}
            {/* Info for MARKET orders */}
            {modifyForm.pricetype === 'MARKET' && (
              <div className="text-sm text-muted-foreground text-center py-2">
                Market orders cannot be modified. Cancel and place a new order.
              </div>
            )}
          </div>
          <DialogFooter>
            <Button variant="outline" onClick={() => setModifyDialogOpen(false)}>
              Cancel
            </Button>
            <Button onClick={handleModifyOrder}>Modify Order</Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  )
}
