import {
  AlertTriangle,
  BookMarked,
  Calendar,
  Download,
  FileText,
  Loader2,
  MoreHorizontal,
  Pause,
  Pencil,
  Play,
  Plus,
  Radio,
  RefreshCw,
  Search,
  ShieldAlert,
  Square,
  Trash2,
  XCircle,
} from 'lucide-react'
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { useNavigate } from 'react-router'
import { pythonStrategyApi } from '@/api/python-strategy'
import {
  type ExecutionMode,
  type StrategyBookResponse,
  type StrategyBookViewMode,
  type StrategyDeploymentMode,
  type StrategyOrderRow,
  type StrategyPositionRow,
  type StrategySummaryRow,
  type StrategyTradeRow,
  strategyBookApi,
} from '@/api/strategyBook'
import { tradingApi } from '@/api/trading'
import {
  StrategyLogsDialog,
  type StrategyLogsTarget,
} from '@/components/strategy-book/StrategyLogsDialog'
import { ChartSymbolLink } from '@/components/trading/ChartSymbolLink'
import { Alert, AlertDescription } from '@/components/ui/alert'
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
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
} from '@/components/ui/dialog'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu'
import { EmptyState } from '@/components/ui/empty-state'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'
import {
  Table,
  TableBody,
  TableCell,
  TableFooter,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { type PriceableItem, useLivePrice } from '@/hooks/useLivePrice'
import { type OrderEventType, useOrderEventRefresh } from '@/hooks/useOrderEventRefresh'
import { usePageVisibility } from '@/hooks/usePageVisibility'
import { cn, makeFormatCurrency, sanitizeCSV } from '@/lib/utils'
import { useAuthStore } from '@/stores/authStore'
import { onModeChange } from '@/stores/themeStore'
import { showToast } from '@/utils/toast'

const UNTAGGED_STRATEGY = 'Untagged'

const STRATEGY_BOOK_EVENTS: OrderEventType[] = [
  'order_event',
  'order_update',
  'analyzer_update',
  'close_position_event',
  'cancel_order_event',
  'modify_order_event',
]

const AUTO_REFRESH_INTERVAL_MS = 5000

type CardTab = 'positions' | 'orders' | 'trades'

interface PendingAction {
  kind: 'promote_live' | 'close_positions' | 'cancel_orders' | 'delete_strategy'
  strategy: string
  mode: ExecutionMode
  count?: number
  capital?: number | null
  multiplier?: number
  order_tag?: string | null
  update_metadata?: boolean
}

interface StrategyFormState {
  isEdit: boolean
  strategy: string
  mode: StrategyDeploymentMode
  capital: string
  multiplier: string
  orderTag: string
}

function isOpenOrderStatus(status: string): boolean {
  const normalized = (status || '').trim().toLowerCase().replace(/_/g, ' ')
  return normalized === 'open' || normalized === 'trigger pending' || normalized === 'pending'
}

function pnlToneClass(value: number): string {
  if (value > 0) return 'text-emerald-600 dark:text-emerald-400'
  if (value < 0) return 'text-red-600 dark:text-red-400'
  return 'text-muted-foreground'
}

function formatDeployedDate(iso: string | null): string {
  if (!iso) return '-'
  const date = new Date(iso)
  if (Number.isNaN(date.getTime())) return iso
  return date.toLocaleDateString('en-IN', {
    day: '2-digit',
    month: 'short',
    year: 'numeric',
  })
}

function formatCompactCapital(
  amount: number | null,
  formatCurrency: (n: number) => string
): string {
  if (amount === null || amount <= 0) return 'Set capital'
  if (amount >= 100_000) {
    return `${(amount / 100_000).toFixed(2)} L`
  }
  if (amount >= 1_000) {
    return `${(amount / 1_000).toFixed(2)} k`
  }
  return formatCurrency(amount)
}

function formatCompactValue(value: number, formatCurrency: (n: number) => string): string {
  if (Math.abs(value) >= 100_000) {
    return `${(value / 100_000).toFixed(2)} L`
  }
  if (Math.abs(value) >= 1_000) {
    return `${(value / 1_000).toFixed(2)} k`
  }
  return formatCurrency(value)
}

function getStrategyStatusDisplay(row: StrategySummaryRow): { label: string; className: string } {
  if (row.live_open_positions > 0) {
    return {
      label: 'Live-Entered',
      className: 'text-emerald-600 dark:text-emerald-400 font-semibold',
    }
  }
  if (row.sandbox_open_positions > 0) {
    return {
      label: 'Sandbox-Entered',
      className: 'text-violet-600 dark:text-violet-400 font-semibold',
    }
  }
  if (row.runtime_status === 'running') {
    return {
      label: 'Running',
      className: 'text-emerald-600 dark:text-emerald-400 font-medium',
    }
  }
  if (row.runtime_status === 'scheduled') {
    return {
      label: 'Scheduled',
      className: 'text-blue-600 dark:text-blue-400 font-medium',
    }
  }
  if (row.open_orders > 0) {
    return {
      label: 'Pending Order',
      className: 'text-amber-600 dark:text-amber-400 font-medium',
    }
  }
  if (row.total_trades > 0) {
    return {
      label: 'Exited',
      className: 'text-muted-foreground font-medium',
    }
  }
  return {
    label: row.runtime_status === 'stopped' ? 'Stopped' : 'Active',
    className: 'text-muted-foreground font-medium',
  }
}

function ModeBadge({ mode }: { mode: ExecutionMode }) {
  if (mode === 'live') {
    return (
      <Badge
        variant="outline"
        className="border-emerald-500/40 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300 text-[11px] font-medium"
      >
        Live
      </Badge>
    )
  }
  return (
    <Badge
      variant="outline"
      className="border-violet-500/40 bg-violet-500/10 text-violet-700 dark:text-violet-300 text-[11px] font-medium"
    >
      Sandbox
    </Badge>
  )
}

function OrderStatusBadge({ status }: { status: string }) {
  const normalized = (status || '').trim().toLowerCase().replace(/_/g, ' ')
  if (normalized === 'complete' || normalized === 'filled') {
    return (
      <Badge className="bg-emerald-500/15 text-emerald-700 dark:text-emerald-300 hover:bg-emerald-500/20">
        {status}
      </Badge>
    )
  }
  if (normalized === 'rejected') {
    return (
      <Badge className="bg-red-500/15 text-red-700 dark:text-red-300 hover:bg-red-500/20">
        {status}
      </Badge>
    )
  }
  if (normalized === 'cancelled' || normalized === 'canceled') {
    return <Badge variant="secondary">{status}</Badge>
  }
  return (
    <Badge className="bg-amber-500/15 text-amber-700 dark:text-amber-300 hover:bg-amber-500/20">
      {status || 'open'}
    </Badge>
  )
}

interface StrategyDeployedCardProps {
  row: StrategySummaryRow
  positions: StrategyPositionRow[]
  orders: StrategyOrderRow[]
  trades: StrategyTradeRow[]
  globalModeLabel: string
  viewMode: StrategyBookViewMode
  formatCurrency: (n: number) => string
  savingDeployment: string | null
  pythonActionId: string | null
  cancellingOrderId: string | null
  onDeploymentChange: (strategy: string, nextMode: StrategyDeploymentMode) => void
  onEditMetadata: (row: StrategySummaryRow) => void
  onTriggerAction: (action: PendingAction) => void
  onCancelSingleOrder: (orderid: string) => void
  onPythonStartStop: (row: StrategySummaryRow) => void
  onOpenPythonLogs: (row: StrategySummaryRow) => void
  onOpenPythonSchedule: (pythonId: string) => void
  onExportStrategy: (row: StrategySummaryRow, tab: CardTab) => void
}

function StrategyDeployedCard({
  row,
  positions,
  orders,
  trades,
  globalModeLabel,
  viewMode,
  formatCurrency,
  savingDeployment,
  pythonActionId,
  cancellingOrderId,
  onDeploymentChange,
  onEditMetadata,
  onTriggerAction,
  onCancelSingleOrder,
  onPythonStartStop,
  onOpenPythonLogs,
  onOpenPythonSchedule,
  onExportStrategy,
}: StrategyDeployedCardProps) {
  const [cardTab, setCardTab] = useState<CardTab>('positions')

  const isUntagged = row.strategy === UNTAGGED_STRATEGY
  const statusInfo = getStrategyStatusDisplay(row)
  const isPythonRunning = row.runtime_status === 'running'
  const isPythonBusy = row.python_id !== null && pythonActionId === row.python_id

  const closeTarget = useMemo((): { mode: ExecutionMode; count: number } | null => {
    if (isUntagged) return null
    if (viewMode === 'live' && row.live_open_positions > 0) {
      return { mode: 'live', count: row.live_open_positions }
    }
    if (viewMode === 'sandbox' && row.sandbox_open_positions > 0) {
      return { mode: 'sandbox', count: row.sandbox_open_positions }
    }
    if (row.live_open_positions > 0) return { mode: 'live', count: row.live_open_positions }
    if (row.sandbox_open_positions > 0)
      return { mode: 'sandbox', count: row.sandbox_open_positions }
    return null
  }, [isUntagged, viewMode, row.live_open_positions, row.sandbox_open_positions])

  const cancelTarget = useMemo((): { mode: ExecutionMode; count: number } | null => {
    if (isUntagged) return null
    if (viewMode === 'live' && row.live_open_orders > 0) {
      return { mode: 'live', count: row.live_open_orders }
    }
    if (viewMode === 'sandbox' && row.sandbox_open_orders > 0) {
      return { mode: 'sandbox', count: row.sandbox_open_orders }
    }
    if (row.live_open_orders > 0) return { mode: 'live', count: row.live_open_orders }
    if (row.sandbox_open_orders > 0) return { mode: 'sandbox', count: row.sandbox_open_orders }
    return null
  }, [isUntagged, viewMode, row.live_open_orders, row.sandbox_open_orders])

  const scheduleText = row.schedule?.start
    ? `${row.schedule.start}${row.schedule.stop ? ` - ${row.schedule.stop}` : ''}`
    : null

  return (
    <Card className="overflow-hidden border shadow-sm">
      {/* Top accent strip reflecting effective execution mode */}
      <div
        className={cn(
          'h-1 w-full',
          row.effective_mode === 'live' ? 'bg-emerald-500' : 'bg-violet-500'
        )}
      />

      {/* Card Header: Strategy Name, Source/Exchange Badges, Multiplier & Overflow Menu */}
      <CardHeader className="pb-3 pt-4">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div className="min-w-0 flex-1 space-y-1">
            <div className="flex flex-wrap items-center gap-2">
              <CardTitle className="text-base font-semibold tracking-tight text-primary">
                {row.strategy}
              </CardTitle>
              {row.source === 'python' && (
                <Badge variant="secondary" className="text-[10px] font-medium uppercase">
                  Python
                </Badge>
              )}
              {row.exchange && (
                <Badge variant="outline" className="text-[10px] font-medium">
                  {row.exchange}
                </Badge>
              )}
              <ModeBadge mode={row.effective_mode} />
              {row.order_tag && row.order_tag !== row.strategy && !isUntagged && (
                <span className="rounded bg-muted px-1.5 py-0.5 font-mono text-[11px] text-muted-foreground">
                  tag: {row.order_tag}
                </span>
              )}
            </div>
          </div>

          <div className="flex items-center gap-2 shrink-0">
            {!isUntagged && (
              <button
                type="button"
                onClick={() => onEditMetadata(row)}
                className="inline-flex items-center gap-1 rounded-md px-2 py-1 text-xs font-medium text-muted-foreground hover:bg-muted hover:text-foreground transition-colors"
                title="Edit capital, multiplier, and order tag"
              >
                <span>Multiplier:</span>
                <span className="font-semibold text-foreground">{row.multiplier}x</span>
              </button>
            )}

            {row.python_id && (
              <>
                <Button
                  type="button"
                  size="sm"
                  variant="outline"
                  className="h-7 px-2.5 text-xs"
                  onClick={() => onOpenPythonLogs(row)}
                  aria-label={`View logs for ${row.strategy}`}
                >
                  <FileText className="mr-1 h-3 w-3" aria-hidden="true" />
                  Logs
                </Button>
                <Button
                  type="button"
                  size="sm"
                  variant={isPythonRunning ? 'destructive' : 'outline'}
                  className="h-7 px-2.5 text-xs"
                  disabled={isPythonBusy}
                  onClick={() => onPythonStartStop(row)}
                >
                  {isPythonBusy ? (
                    <Loader2 className="mr-1 h-3 w-3 animate-spin" aria-hidden="true" />
                  ) : isPythonRunning ? (
                    <Square className="mr-1 h-3 w-3" aria-hidden="true" />
                  ) : (
                    <Play className="mr-1 h-3 w-3" aria-hidden="true" />
                  )}
                  {isPythonRunning ? 'Stop' : 'Start'}
                </Button>
              </>
            )}

            <DropdownMenu>
              <DropdownMenuTrigger asChild>
                <Button
                  type="button"
                  variant="ghost"
                  size="icon"
                  className="h-7 w-7"
                  aria-label={`Actions for ${row.strategy}`}
                >
                  <MoreHorizontal className="h-4 w-4" aria-hidden="true" />
                </Button>
              </DropdownMenuTrigger>
              <DropdownMenuContent align="end">
                {!isUntagged && (
                  <DropdownMenuItem onClick={() => onEditMetadata(row)}>
                    <Pencil className="mr-2 h-4 w-4" aria-hidden="true" />
                    Edit Capital, Multiplier &amp; Tag
                  </DropdownMenuItem>
                )}
                {row.python_id && (
                  <>
                    <DropdownMenuItem onClick={() => onOpenPythonLogs(row)}>
                      <FileText className="mr-2 h-4 w-4" aria-hidden="true" />
                      View Strategy Logs
                    </DropdownMenuItem>
                    <DropdownMenuItem onClick={() => onOpenPythonSchedule(row.python_id!)}>
                      <Calendar className="mr-2 h-4 w-4" aria-hidden="true" />
                      Edit Schedule
                    </DropdownMenuItem>
                  </>
                )}
                <DropdownMenuItem onClick={() => onExportStrategy(row, cardTab)}>
                  <Download className="mr-2 h-4 w-4" aria-hidden="true" />
                  Export {cardTab} CSV
                </DropdownMenuItem>
                {!isUntagged && (
                  <>
                    <DropdownMenuSeparator />
                    <DropdownMenuItem
                      disabled={!cancelTarget}
                      onClick={() => {
                        if (cancelTarget) {
                          onTriggerAction({
                            kind: 'cancel_orders',
                            strategy: row.strategy,
                            mode: cancelTarget.mode,
                            count: cancelTarget.count,
                          })
                        }
                      }}
                    >
                      <XCircle className="mr-2 h-4 w-4" aria-hidden="true" />
                      Cancel Open Orders ({row.open_orders})
                    </DropdownMenuItem>
                    <DropdownMenuItem
                      disabled={!closeTarget}
                      className="text-destructive focus:text-destructive"
                      onClick={() => {
                        if (closeTarget) {
                          onTriggerAction({
                            kind: 'close_positions',
                            strategy: row.strategy,
                            mode: closeTarget.mode,
                            count: closeTarget.count,
                          })
                        }
                      }}
                    >
                      <ShieldAlert className="mr-2 h-4 w-4" aria-hidden="true" />
                      Close Open Positions ({row.open_positions})
                    </DropdownMenuItem>
                    <DropdownMenuSeparator />
                    <DropdownMenuItem
                      disabled={row.open_positions > 0 || row.open_orders > 0}
                      className="text-destructive focus:text-destructive"
                      onClick={() =>
                        onTriggerAction({
                          kind: 'delete_strategy',
                          strategy: row.strategy,
                          mode: row.effective_mode,
                        })
                      }
                    >
                      <Trash2 className="mr-2 h-4 w-4" aria-hidden="true" />
                      Remove Strategy
                    </DropdownMenuItem>
                  </>
                )}
              </DropdownMenuContent>
            </DropdownMenu>
          </div>
        </div>
      </CardHeader>

      <CardContent className="space-y-4 pt-0">
        {/* 3-Column Metadata Strip matching deployed card reference */}
        <div className="grid grid-cols-1 gap-3 rounded-lg border bg-muted/25 p-3 sm:grid-cols-3 text-sm">
          {/* Column 1: Deployed On / Schedule + Execution Dropdown */}
          <div className="space-y-2">
            <div className="flex items-center gap-1.5 text-xs">
              <span className="font-semibold text-foreground">Deployed on:</span>
              <span className="text-muted-foreground">
                {formatDeployedDate(row.deployed_on)}
                {scheduleText ? ` · ${scheduleText}` : ''}
              </span>
            </div>
            <div className="flex items-center gap-2">
              <span className="text-xs font-semibold text-foreground">Execution:</span>
              {isUntagged ? (
                <span className="text-xs text-muted-foreground">
                  Follows global ({globalModeLabel})
                </span>
              ) : (
                <div className="flex items-center gap-1.5">
                  <Select
                    value={row.deployment_mode}
                    disabled={savingDeployment === row.strategy}
                    onValueChange={(val) =>
                      onDeploymentChange(row.strategy, val as StrategyDeploymentMode)
                    }
                  >
                    <SelectTrigger
                      className={cn(
                        'h-7 w-[180px] text-xs font-medium',
                        row.effective_mode === 'live'
                          ? 'border-emerald-500/50 text-emerald-700 dark:text-emerald-300'
                          : 'border-violet-500/50 text-violet-700 dark:text-violet-300'
                      )}
                      aria-label={`Execution mode for ${row.strategy}`}
                    >
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      <SelectItem value="sandbox">SANDBOX</SelectItem>
                      <SelectItem value="live">LIVE</SelectItem>
                      <SelectItem value="default">
                        DEFAULT ({globalModeLabel.toUpperCase()})
                      </SelectItem>
                    </SelectContent>
                  </Select>
                  {savingDeployment === row.strategy && (
                    <Loader2 className="h-3.5 w-3.5 animate-spin text-muted-foreground" />
                  )}
                </div>
              )}
            </div>
          </div>

          {/* Column 2: Capital + Status */}
          <div className="space-y-2">
            <div className="flex items-center gap-1.5 text-xs">
              <span className="font-semibold text-foreground">Capital:</span>
              {isUntagged ? (
                <span className="text-muted-foreground">-</span>
              ) : (
                <button
                  type="button"
                  onClick={() => onEditMetadata(row)}
                  className={cn(
                    'underline-offset-2 hover:underline',
                    row.capital && row.capital > 0
                      ? 'font-medium text-foreground'
                      : 'text-muted-foreground'
                  )}
                >
                  {formatCompactCapital(row.capital, formatCurrency)}
                </button>
              )}
            </div>
            <div className="flex items-center gap-1.5 text-xs">
              <span className="font-semibold text-foreground">Status:</span>
              <span className={statusInfo.className}>{statusInfo.label}</span>
            </div>
          </div>

          {/* Column 3: Broker + Activity / Quick Controls */}
          <div className="space-y-2">
            <div className="flex items-center gap-1.5 text-xs">
              <span className="font-semibold text-foreground">Broker:</span>
              <span className="text-muted-foreground">{row.broker_label}</span>
            </div>
            <div className="flex flex-wrap items-center gap-1.5 text-xs">
              <span className="font-semibold text-foreground">Summary:</span>
              <span className="text-muted-foreground tabular-nums">
                {row.total_orders} orders ({row.open_orders} open) · {row.total_trades} trades
              </span>
            </div>
          </div>
        </div>

        {/* Embedded Per-Strategy Tabs: Positions / Orders / Trades */}
        <Tabs value={cardTab} onValueChange={(v) => setCardTab(v as CardTab)}>
          <div className="flex flex-wrap items-center justify-between gap-2 pb-2">
            <TabsList className="h-8 flex overflow-x-auto">
              <TabsTrigger value="positions" className="h-7 px-3 text-xs shrink-0">
                Positions ({positions.length})
              </TabsTrigger>
              <TabsTrigger value="orders" className="h-7 px-3 text-xs shrink-0">
                Orders ({orders.length})
              </TabsTrigger>
              <TabsTrigger value="trades" className="h-7 px-3 text-xs shrink-0">
                Trades ({trades.length})
              </TabsTrigger>
            </TabsList>

            {(cancelTarget || closeTarget) && (
              <div className="flex items-center gap-1.5">
                {cancelTarget && (
                  <Button
                    type="button"
                    size="sm"
                    variant="outline"
                    className="h-7 px-2.5 text-xs"
                    onClick={() =>
                      onTriggerAction({
                        kind: 'cancel_orders',
                        strategy: row.strategy,
                        mode: cancelTarget.mode,
                        count: cancelTarget.count,
                      })
                    }
                  >
                    Cancel Orders ({cancelTarget.count})
                  </Button>
                )}
                {closeTarget && (
                  <Button
                    type="button"
                    size="sm"
                    variant="destructive"
                    className="h-7 px-2.5 text-xs"
                    onClick={() =>
                      onTriggerAction({
                        kind: 'close_positions',
                        strategy: row.strategy,
                        mode: closeTarget.mode,
                        count: closeTarget.count,
                      })
                    }
                  >
                    Close Pos ({closeTarget.count})
                  </Button>
                )}
              </div>
            )}
          </div>

          {/* Positions / Instrument Legs Table */}
          <TabsContent value="positions" className="mt-0">
            <section
              aria-label={`Positions for ${row.strategy}`}
              className="overflow-x-auto rounded-md border"
            >
              <Table>
                <TableHeader className="bg-muted/30">
                  <TableRow>
                    <TableHead scope="col">Instrument Symbol</TableHead>
                    <TableHead scope="col" className="text-right">
                      Qty
                    </TableHead>
                    <TableHead scope="col" className="text-right">
                      Avg Price
                    </TableHead>
                    <TableHead scope="col" className="text-right">
                      LTP
                    </TableHead>
                    <TableHead scope="col" className="text-right">
                      Val
                    </TableHead>
                    <TableHead scope="col" className="text-right">
                      P&amp;L
                    </TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {positions.length === 0 ? (
                    <TableRow>
                      <TableCell
                        colSpan={6}
                        className="py-4 text-center text-xs text-muted-foreground"
                      >
                        No positions yet for {row.strategy}.
                      </TableCell>
                    </TableRow>
                  ) : (
                    positions.map((pos, index) => (
                      <TableRow key={`${pos.mode}:${pos.exchange}:${pos.symbol}:${pos.product}`}>
                        <TableCell>
                          <div className="space-y-0.5">
                            <div className="flex items-center gap-1.5 font-medium">
                              <span className="text-xs text-muted-foreground tabular-nums">
                                {index + 1}.
                              </span>
                              <ChartSymbolLink symbol={pos.symbol} exchange={pos.exchange} />
                              {row.modes_present.length > 1 && <ModeBadge mode={pos.mode} />}
                            </div>
                            <div className="text-[11px] text-muted-foreground">
                              {pos.exchange} · {pos.product} · Realized:{' '}
                              {formatCurrency(pos.realized_pnl)} | Unrealized:{' '}
                              {formatCurrency(pos.unrealized_pnl)}
                            </div>
                          </div>
                        </TableCell>
                        <TableCell
                          className={cn(
                            'text-right font-medium tabular-nums',
                            pos.quantity > 0
                              ? 'text-emerald-600 dark:text-emerald-400'
                              : pos.quantity < 0
                                ? 'text-red-600 dark:text-red-400'
                                : 'text-muted-foreground'
                          )}
                        >
                          {pos.quantity}
                        </TableCell>
                        <TableCell className="text-right tabular-nums text-xs">
                          {formatCurrency(pos.average_price)}
                        </TableCell>
                        <TableCell className="text-right tabular-nums">
                          {pos.ltp === null ? '-' : formatCurrency(pos.ltp)}
                        </TableCell>
                        <TableCell className="text-right tabular-nums">
                          {pos.value === 0 ? '0' : formatCompactValue(pos.value, formatCurrency)}
                        </TableCell>
                        <TableCell
                          className={cn(
                            'text-right font-semibold tabular-nums',
                            pnlToneClass(pos.total_pnl)
                          )}
                        >
                          {formatCurrency(pos.total_pnl)}
                        </TableCell>
                      </TableRow>
                    ))
                  )}
                </TableBody>
                <TableFooter className="bg-muted/20">
                  <TableRow>
                    <TableCell colSpan={4} className="font-semibold">
                      Total
                      <span className="ml-2 text-xs font-normal text-muted-foreground">
                        Realized: {formatCurrency(row.realized_pnl)} · Unrealized:{' '}
                        {formatCurrency(row.unrealized_pnl)}
                      </span>
                    </TableCell>
                    <TableCell className="text-right font-semibold tabular-nums">
                      {row.total_value === 0
                        ? '0'
                        : formatCompactValue(row.total_value, formatCurrency)}
                    </TableCell>
                    <TableCell className="text-right tabular-nums">
                      <div className={cn('font-bold', pnlToneClass(row.total_pnl))}>
                        {formatCurrency(row.total_pnl)}
                      </div>
                      {row.roi_percent !== null && (
                        <div
                          className={cn('text-[11px] font-medium', pnlToneClass(row.roi_percent))}
                        >
                          {row.roi_percent > 0 ? '+' : ''}
                          {row.roi_percent.toFixed(2)}%
                        </div>
                      )}
                    </TableCell>
                  </TableRow>
                </TableFooter>
              </Table>
            </section>
          </TabsContent>

          {/* Orders Tab */}
          <TabsContent value="orders" className="mt-0">
            <section
              aria-label={`Orders for ${row.strategy}`}
              className="overflow-x-auto rounded-md border"
            >
              <Table>
                <TableHeader className="bg-muted/30">
                  <TableRow>
                    <TableHead scope="col">Time</TableHead>
                    <TableHead scope="col">Symbol</TableHead>
                    <TableHead scope="col">Mode</TableHead>
                    <TableHead scope="col">Action</TableHead>
                    <TableHead scope="col" className="text-right">
                      Qty
                    </TableHead>
                    <TableHead scope="col" className="text-right">
                      Price
                    </TableHead>
                    <TableHead scope="col">Type</TableHead>
                    <TableHead scope="col">Status</TableHead>
                    <TableHead scope="col">Order ID</TableHead>
                    <TableHead scope="col" className="text-right">
                      Action
                    </TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {orders.length === 0 ? (
                    <TableRow>
                      <TableCell
                        colSpan={10}
                        className="py-4 text-center text-xs text-muted-foreground"
                      >
                        No orders yet for {row.strategy}.
                      </TableCell>
                    </TableRow>
                  ) : (
                    orders.map((order, idx) => {
                      const open = isOpenOrderStatus(order.order_status)
                      return (
                        <TableRow key={`${order.mode}:${order.orderid || idx}`}>
                          <TableCell className="whitespace-nowrap text-xs text-muted-foreground tabular-nums">
                            {order.timestamp || '-'}
                          </TableCell>
                          <TableCell>
                            <div className="flex items-center gap-1.5">
                              <ChartSymbolLink symbol={order.symbol} exchange={order.exchange} />
                              <span className="text-xs text-muted-foreground">
                                {order.exchange}
                              </span>
                            </div>
                          </TableCell>
                          <TableCell>
                            <ModeBadge mode={order.mode} />
                          </TableCell>
                          <TableCell>
                            <Badge
                              variant="outline"
                              className={cn(
                                order.action === 'BUY'
                                  ? 'border-emerald-500/40 text-emerald-700 dark:text-emerald-300'
                                  : 'border-red-500/40 text-red-700 dark:text-red-300'
                              )}
                            >
                              {order.action}
                            </Badge>
                          </TableCell>
                          <TableCell className="text-right tabular-nums">
                            {order.quantity}
                          </TableCell>
                          <TableCell className="text-right tabular-nums">
                            {formatCurrency(Number(order.price) || 0)}
                          </TableCell>
                          <TableCell className="text-xs">
                            {order.pricetype} · {order.product}
                          </TableCell>
                          <TableCell>
                            <OrderStatusBadge status={order.order_status} />
                          </TableCell>
                          <TableCell className="font-mono text-xs text-muted-foreground">
                            {order.orderid}
                          </TableCell>
                          <TableCell className="text-right">
                            {open && order.orderid ? (
                              <Button
                                type="button"
                                size="sm"
                                variant="ghost"
                                className="h-7 px-2 text-xs text-destructive hover:text-destructive"
                                disabled={cancellingOrderId === order.orderid}
                                onClick={() => onCancelSingleOrder(order.orderid)}
                              >
                                {cancellingOrderId === order.orderid ? (
                                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                                ) : (
                                  'Cancel'
                                )}
                              </Button>
                            ) : (
                              <span className="text-xs text-muted-foreground">-</span>
                            )}
                          </TableCell>
                        </TableRow>
                      )
                    })
                  )}
                </TableBody>
              </Table>
            </section>
          </TabsContent>

          {/* Trades Tab */}
          <TabsContent value="trades" className="mt-0">
            <section
              aria-label={`Trades for ${row.strategy}`}
              className="overflow-x-auto rounded-md border"
            >
              <Table>
                <TableHeader className="bg-muted/30">
                  <TableRow>
                    <TableHead scope="col">Time</TableHead>
                    <TableHead scope="col">Symbol</TableHead>
                    <TableHead scope="col">Mode</TableHead>
                    <TableHead scope="col">Product</TableHead>
                    <TableHead scope="col">Action</TableHead>
                    <TableHead scope="col" className="text-right">
                      Qty
                    </TableHead>
                    <TableHead scope="col" className="text-right">
                      Fill Price
                    </TableHead>
                    <TableHead scope="col" className="text-right">
                      Trade Value
                    </TableHead>
                    <TableHead scope="col">Order ID</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {trades.length === 0 ? (
                    <TableRow>
                      <TableCell
                        colSpan={9}
                        className="py-4 text-center text-xs text-muted-foreground"
                      >
                        No executed trades yet for {row.strategy}.
                      </TableCell>
                    </TableRow>
                  ) : (
                    trades.map((trade, idx) => (
                      <TableRow key={`${trade.mode}:${trade.orderid || idx}:${idx}`}>
                        <TableCell className="whitespace-nowrap text-xs text-muted-foreground tabular-nums">
                          {trade.timestamp || '-'}
                        </TableCell>
                        <TableCell>
                          <div className="flex items-center gap-1.5">
                            <ChartSymbolLink symbol={trade.symbol} exchange={trade.exchange} />
                            <span className="text-xs text-muted-foreground">{trade.exchange}</span>
                          </div>
                        </TableCell>
                        <TableCell>
                          <ModeBadge mode={trade.mode} />
                        </TableCell>
                        <TableCell>
                          <Badge variant="secondary">{trade.product}</Badge>
                        </TableCell>
                        <TableCell>
                          <Badge
                            variant="outline"
                            className={cn(
                              trade.action === 'BUY'
                                ? 'border-emerald-500/40 text-emerald-700 dark:text-emerald-300'
                                : 'border-red-500/40 text-red-700 dark:text-red-300'
                            )}
                          >
                            {trade.action}
                          </Badge>
                        </TableCell>
                        <TableCell className="text-right tabular-nums">{trade.quantity}</TableCell>
                        <TableCell className="text-right tabular-nums">
                          {formatCurrency(Number(trade.average_price) || 0)}
                        </TableCell>
                        <TableCell className="text-right tabular-nums">
                          {formatCurrency(Number(trade.trade_value) || 0)}
                        </TableCell>
                        <TableCell className="font-mono text-xs text-muted-foreground">
                          {trade.orderid}
                        </TableCell>
                      </TableRow>
                    ))
                  )}
                </TableBody>
              </Table>
            </section>
          </TabsContent>
        </Tabs>
      </CardContent>
    </Card>
  )
}

export default function StrategyBook() {
  const navigate = useNavigate()
  const user = useAuthStore((s) => s.user)
  const formatCurrency = useMemo(() => makeFormatCurrency(user?.broker), [user?.broker])

  const [data, setData] = useState<StrategyBookResponse | null>(null)
  const [loading, setLoading] = useState(true)
  const [refreshing, setRefreshing] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [autoRefresh, setAutoRefresh] = useState(true)
  const [lastUpdated, setLastUpdated] = useState<Date | null>(null)

  const { isVisible, wasHidden } = usePageVisibility()
  const inFlightRef = useRef(false)
  const latestRequestIdRef = useRef(0)

  const [viewMode, setViewMode] = useState<StrategyBookViewMode>('all')
  const [searchQuery, setSearchQuery] = useState('')
  const [savingDeployment, setSavingDeployment] = useState<string | null>(null)
  const [pythonActionId, setPythonActionId] = useState<string | null>(null)
  const [cancellingOrderId, setCancellingOrderId] = useState<string | null>(null)

  // Add / Edit strategy metadata dialog
  const [formOpen, setFormOpen] = useState(false)
  const [formState, setFormState] = useState<StrategyFormState>({
    isEdit: false,
    strategy: '',
    mode: 'sandbox',
    capital: '',
    multiplier: '1',
    orderTag: '',
  })

  // Safety confirmation dialog
  const [pendingAction, setPendingAction] = useState<PendingAction | null>(null)
  const [runningAction, setRunningAction] = useState(false)

  // Strategy logs popup target
  const [logsTarget, setLogsTarget] = useState<StrategyLogsTarget | null>(null)

  const fetchData = useCallback(
    async (mode: 'initial' | 'manual' | 'background' = 'initial') => {
      // Skip overlapping background polls so slow broker replies never pile up
      if (mode === 'background' && inFlightRef.current) {
        return
      }
      const reqId = ++latestRequestIdRef.current
      inFlightRef.current = true
      if (mode === 'manual') {
        setRefreshing(true)
      } else if (mode === 'initial') {
        setLoading(true)
      }
      if (mode !== 'background') {
        setError(null)
      }
      try {
        const res = await strategyBookApi.getData(viewMode)
        if (reqId !== latestRequestIdRef.current) return
        if (res.status === 'success') {
          setData(res)
          setError(null)
          setLastUpdated(new Date())
        } else if (mode !== 'background') {
          setError(res.message || 'Could not load Strategy Book data.')
        }
      } catch (err) {
        if (reqId !== latestRequestIdRef.current) return
        if (mode !== 'background') {
          const msg =
            err instanceof Error
              ? err.message
              : 'Could not load Strategy Book data. Refresh to retry.'
          setError(msg)
        }
      } finally {
        if (reqId === latestRequestIdRef.current) {
          inFlightRef.current = false
          setLoading(false)
          setRefreshing(false)
        }
      }
    },
    [viewMode]
  )

  useEffect(() => {
    void fetchData('initial')
  }, [fetchData])

  // Periodic background auto-refresh for live LTP, P&L, fills, and strategy status
  useEffect(() => {
    if (!autoRefresh || !isVisible) return
    const timer = setInterval(() => {
      void fetchData('background')
    }, AUTO_REFRESH_INTERVAL_MS)
    return () => clearInterval(timer)
  }, [autoRefresh, isVisible, fetchData])

  // Refresh immediately when returning to the browser tab
  useEffect(() => {
    if (wasHidden && isVisible) {
      void fetchData('background')
    }
  }, [wasHidden, isVisible, fetchData])

  const handleOrderEvent = useCallback(() => {
    void fetchData('background')
  }, [fetchData])

  useOrderEventRefresh(handleOrderEvent, { events: STRATEGY_BOOK_EVENTS, delay: 300 })

  // Listen to Python Strategy Host SSE so start/stop/schedule updates appear immediately
  useEffect(() => {
    if (typeof EventSource === 'undefined') return
    const es = new EventSource('/python/api/events')
    es.onmessage = (event) => {
      try {
        const payload = JSON.parse(event.data) as { strategy_id?: string; status?: string }
        if (payload.strategy_id && payload.status) {
          void fetchData('background')
        }
      } catch {
        // Ignore heartbeat frames
      }
    }
    es.onerror = () => {}
    return () => {
      es.close()
    }
  }, [fetchData])

  useEffect(() => {
    return onModeChange(() => {
      void fetchData('background')
    })
  }, [fetchData])

  // Deduplicated instruments for WebSocket LTP streaming across all strategy cards
  const watchSymbols = useMemo<PriceableItem[]>(() => {
    const seen = new Map<string, PriceableItem>()
    for (const pos of data?.positions ?? []) {
      if (!pos.symbol || !pos.exchange) continue
      const key = `${pos.exchange}:${pos.symbol}`
      if (!seen.has(key)) {
        seen.set(key, {
          symbol: pos.symbol,
          exchange: pos.exchange,
          ltp: pos.ltp ?? undefined,
        })
      }
    }
    return Array.from(seen.values())
  }, [data?.positions])

  const {
    data: liveQuoteItems,
    isLive: isWsLive,
    isConnected: isWsConnected,
    isPaused: isWsPaused,
  } = useLivePrice(watchSymbols, {
    enabled: watchSymbols.length > 0 && autoRefresh,
    useMultiQuotesFallback: true,
    staleThreshold: 5000,
    multiQuotesRefreshInterval: 30000,
    pauseWhenHidden: true,
  })

  const liveLtpMap = useMemo(() => {
    const map = new Map<string, number>()
    for (const item of liveQuoteItems) {
      if (typeof item.ltp === 'number' && Number.isFinite(item.ltp) && item.ltp > 0) {
        map.set(`${item.exchange}:${item.symbol}`, item.ltp)
      }
    }
    return map
  }, [liveQuoteItems])

  // Apply real-time WebSocket LTP ticks to positions and recalculate Val / Unrealized / Total P&L
  const livePositions = useMemo<StrategyPositionRow[]>(() => {
    return (data?.positions ?? []).map((pos) => {
      const liveLtp = liveLtpMap.get(`${pos.exchange}:${pos.symbol}`)
      if (liveLtp === undefined) return pos
      const isOpen = Math.abs(pos.quantity) > 1e-9
      if (!isOpen) {
        return { ...pos, ltp: liveLtp }
      }
      const unrealized = Math.round(pos.quantity * (liveLtp - pos.average_price) * 100) / 100
      const totalPnl = Math.round((pos.realized_pnl + unrealized) * 100) / 100
      const todayTotalPnl = Math.round((pos.today_realized_pnl + unrealized) * 100) / 100
      const value = Math.round(Math.abs(pos.quantity) * liveLtp * 100) / 100
      return {
        ...pos,
        ltp: liveLtp,
        value,
        unrealized_pnl: unrealized,
        total_pnl: totalPnl,
        today_total_pnl: todayTotalPnl,
      }
    })
  }, [data?.positions, liveLtpMap])

  const positionsByStrategy = useMemo(() => {
    const map = new Map<string, StrategyPositionRow[]>()
    for (const pos of livePositions) {
      const list = map.get(pos.strategy) ?? []
      list.push(pos)
      map.set(pos.strategy, list)
    }
    return map
  }, [livePositions])

  // Recalculate per-strategy totals and ROI % from live WebSocket positions
  const liveStrategies = useMemo<StrategySummaryRow[]>(() => {
    return (data?.strategies ?? []).map((row) => {
      const stratPositions = positionsByStrategy.get(row.strategy)
      if (!stratPositions || stratPositions.length === 0) return row
      let totalValue = 0
      let realizedPnl = 0
      let todayRealizedPnl = 0
      let unrealizedPnl = 0
      for (const pos of stratPositions) {
        totalValue += pos.value
        realizedPnl += pos.realized_pnl
        todayRealizedPnl += pos.today_realized_pnl
        unrealizedPnl += pos.unrealized_pnl
      }
      totalValue = Math.round(totalValue * 100) / 100
      realizedPnl = Math.round(realizedPnl * 100) / 100
      todayRealizedPnl = Math.round(todayRealizedPnl * 100) / 100
      unrealizedPnl = Math.round(unrealizedPnl * 100) / 100
      const totalPnl = Math.round((realizedPnl + unrealizedPnl) * 100) / 100
      const todayTotalPnl = Math.round((todayRealizedPnl + unrealizedPnl) * 100) / 100
      const roiPercent =
        row.capital !== null && row.capital > 0
          ? Math.round((totalPnl / row.capital) * 10000) / 100
          : null
      return {
        ...row,
        total_value: totalValue,
        realized_pnl: realizedPnl,
        today_realized_pnl: todayRealizedPnl,
        unrealized_pnl: unrealizedPnl,
        total_pnl: totalPnl,
        today_total_pnl: todayTotalPnl,
        roi_percent: roiPercent,
      }
    })
  }, [data?.strategies, positionsByStrategy])

  const liveSummary = useMemo(() => {
    if (!data?.summary) return null
    const realized =
      Math.round(liveStrategies.reduce((acc, s) => acc + s.realized_pnl, 0) * 100) / 100
    const unrealized =
      Math.round(liveStrategies.reduce((acc, s) => acc + s.unrealized_pnl, 0) * 100) / 100
    const total = Math.round((realized + unrealized) * 100) / 100
    return {
      ...data.summary,
      realized_pnl: realized,
      unrealized_pnl: unrealized,
      total_pnl: total,
    }
  }, [data?.summary, liveStrategies])

  const ordersByStrategy = useMemo(() => {
    const map = new Map<string, StrategyOrderRow[]>()
    for (const order of data?.orders ?? []) {
      const list = map.get(order.strategy) ?? []
      list.push(order)
      map.set(order.strategy, list)
    }
    return map
  }, [data])

  const tradesByStrategy = useMemo(() => {
    const map = new Map<string, StrategyTradeRow[]>()
    for (const trade of data?.trades ?? []) {
      const list = map.get(trade.strategy) ?? []
      list.push(trade)
      map.set(trade.strategy, list)
    }
    return map
  }, [data])

  const filteredStrategies = useMemo(() => {
    const q = searchQuery.trim().toLowerCase()
    if (!q) return liveStrategies
    return liveStrategies.filter((row) => {
      if (
        row.strategy.toLowerCase().includes(q) ||
        row.order_tag.toLowerCase().includes(q) ||
        (row.exchange || '').toLowerCase().includes(q)
      ) {
        return true
      }
      const posHit = (positionsByStrategy.get(row.strategy) ?? []).some((p) =>
        p.symbol.toLowerCase().includes(q)
      )
      if (posHit) return true
      const ordHit = (ordersByStrategy.get(row.strategy) ?? []).some(
        (o) => o.symbol.toLowerCase().includes(q) || o.orderid.toLowerCase().includes(q)
      )
      return ordHit
    })
  }, [liveStrategies, searchQuery, positionsByStrategy, ordersByStrategy])

  const applyDeploymentUpdate = async (
    strategy: string,
    mode: StrategyDeploymentMode,
    options?: {
      capital?: number | null
      multiplier?: number
      order_tag?: string | null
      update_metadata?: boolean
    }
  ) => {
    setSavingDeployment(strategy)
    try {
      const res = await strategyBookApi.setDeployment({
        strategy,
        mode,
        ...options,
      })
      if (res.status === 'success') {
        showToast.success(res.message || `Updated ${strategy} deployment mode.`)
        await fetchData('background')
      } else {
        showToast.error(res.message || 'Could not update strategy deployment mode.')
      }
    } catch {
      showToast.error('Could not save strategy deployment mode. Try again.')
    } finally {
      setSavingDeployment(null)
    }
  }

  const handleDeploymentChange = (strategy: string, nextMode: StrategyDeploymentMode) => {
    if (nextMode === 'live') {
      setPendingAction({ kind: 'promote_live', strategy, mode: 'live' })
      return
    }
    void applyDeploymentUpdate(strategy, nextMode)
  }

  const openAddDialog = () => {
    setFormState({
      isEdit: false,
      strategy: '',
      mode: 'sandbox',
      capital: '',
      multiplier: '1',
      orderTag: '',
    })
    setFormOpen(true)
  }

  const openEditDialog = (row: StrategySummaryRow) => {
    setFormState({
      isEdit: true,
      strategy: row.strategy,
      mode: row.deployment_mode,
      capital: row.capital !== null ? String(row.capital) : '',
      multiplier: String(row.multiplier || 1),
      orderTag: row.order_tag !== row.strategy ? row.order_tag : '',
    })
    setFormOpen(true)
  }

  const handleSaveForm = async () => {
    const cleanName = formState.strategy.trim()
    if (!cleanName) {
      showToast.error('Enter a strategy name.')
      return
    }
    const parsedCapital = formState.capital.trim() === '' ? null : Number(formState.capital.trim())
    if (parsedCapital !== null && (Number.isNaN(parsedCapital) || parsedCapital < 0)) {
      showToast.error('Capital must be a valid positive number.')
      return
    }
    const parsedMultiplier = Number.parseInt(formState.multiplier.trim() || '1', 10)
    if (Number.isNaN(parsedMultiplier) || parsedMultiplier < 1) {
      showToast.error('Multiplier must be 1 or greater.')
      return
    }
    const cleanTag = formState.orderTag.trim() || null

    if (formState.mode === 'live') {
      setFormOpen(false)
      setPendingAction({
        kind: 'promote_live',
        strategy: cleanName,
        mode: 'live',
        capital: parsedCapital,
        multiplier: parsedMultiplier,
        order_tag: cleanTag,
        update_metadata: true,
      })
      return
    }

    await applyDeploymentUpdate(cleanName, formState.mode, {
      capital: parsedCapital,
      multiplier: parsedMultiplier,
      order_tag: cleanTag,
      update_metadata: true,
    })
    setFormOpen(false)
  }

  const handleConfirmPendingAction = async () => {
    if (!pendingAction) return
    setRunningAction(true)
    try {
      if (pendingAction.kind === 'promote_live') {
        await applyDeploymentUpdate(pendingAction.strategy, 'live', {
          capital: pendingAction.capital,
          multiplier: pendingAction.multiplier,
          order_tag: pendingAction.order_tag,
          update_metadata: pendingAction.update_metadata,
        })
      } else if (pendingAction.kind === 'close_positions') {
        const res = await strategyBookApi.closePositions(pendingAction.strategy, pendingAction.mode)
        const msg = res.message || `Submitted closing orders for ${pendingAction.strategy}.`
        if (res.status === 'error') showToast.error(msg)
        else showToast.success(msg)
        await fetchData('background')
      } else if (pendingAction.kind === 'cancel_orders') {
        const res = await strategyBookApi.cancelOrders(pendingAction.strategy, pendingAction.mode)
        const msg = res.message || `Cancelled open orders for ${pendingAction.strategy}.`
        if (res.status === 'error') showToast.error(msg)
        else showToast.success(msg)
        await fetchData('background')
      } else if (pendingAction.kind === 'delete_strategy') {
        const res = await strategyBookApi.deleteStrategy(pendingAction.strategy)
        const msg = res.message || `Removed strategy ${pendingAction.strategy}.`
        if (res.status === 'error') showToast.error(msg)
        else showToast.success(msg)
        await fetchData('background')
      }
    } catch {
      showToast.error('Action failed. Refresh Strategy Book and verify broker status.')
    } finally {
      setRunningAction(false)
      setPendingAction(null)
    }
  }

  const handleCancelSingleOrder = async (orderid: string) => {
    setCancellingOrderId(orderid)
    try {
      const res = await tradingApi.cancelOrder(orderid)
      if (res.status === 'success') {
        showToast.success(`Order ${orderid} cancelled.`)
        await fetchData('background')
      } else {
        showToast.error(res.message || `Could not cancel order ${orderid}.`)
      }
    } catch {
      showToast.error(`Could not cancel order ${orderid}.`)
    } finally {
      setCancellingOrderId(null)
    }
  }

  const handlePythonStartStop = async (row: StrategySummaryRow) => {
    if (!row.python_id) return
    setPythonActionId(row.python_id)
    try {
      const running = row.runtime_status === 'running'
      const res = running
        ? await pythonStrategyApi.stopStrategy(row.python_id)
        : await pythonStrategyApi.startStrategy(row.python_id)
      if (res.status === 'success') {
        showToast.success(res.message || `${row.strategy} ${running ? 'stopped' : 'started'}.`)
        await fetchData('background')
      } else {
        showToast.error(res.message || `Could not ${running ? 'stop' : 'start'} ${row.strategy}.`)
      }
    } catch {
      showToast.error(`Could not update ${row.strategy} runtime state.`)
    } finally {
      setPythonActionId(null)
    }
  }

  const handleExportStrategy = (row: StrategySummaryRow, tab: CardTab) => {
    let headers: string[] = []
    let csvRows: Array<Array<string | number>> = []

    if (tab === 'positions') {
      headers = [
        'Strategy',
        'Mode',
        'Symbol',
        'Exchange',
        'Product',
        'Qty',
        'Avg Price',
        'LTP',
        'Value',
        'Realized P&L',
        'Unrealized P&L',
        'Total P&L',
      ]
      csvRows = (positionsByStrategy.get(row.strategy) ?? []).map((p) => [
        p.strategy,
        p.mode,
        p.symbol,
        p.exchange,
        p.product,
        p.quantity,
        p.average_price,
        p.ltp ?? '',
        p.value,
        p.realized_pnl,
        p.unrealized_pnl,
        p.total_pnl,
      ])
    } else if (tab === 'orders') {
      headers = [
        'Strategy',
        'Mode',
        'Time',
        'Symbol',
        'Exchange',
        'Action',
        'Qty',
        'Price',
        'Type',
        'Product',
        'Status',
        'Order ID',
      ]
      csvRows = (ordersByStrategy.get(row.strategy) ?? []).map((o) => [
        o.strategy,
        o.mode,
        o.timestamp,
        o.symbol,
        o.exchange,
        o.action,
        o.quantity,
        o.price,
        o.pricetype,
        o.product,
        o.order_status,
        o.orderid,
      ])
    } else {
      headers = [
        'Strategy',
        'Mode',
        'Time',
        'Symbol',
        'Exchange',
        'Product',
        'Action',
        'Qty',
        'Fill Price',
        'Trade Value',
        'Order ID',
      ]
      csvRows = (tradesByStrategy.get(row.strategy) ?? []).map((t) => [
        t.strategy,
        t.mode,
        t.timestamp,
        t.symbol,
        t.exchange,
        t.product,
        t.action,
        t.quantity,
        t.average_price,
        t.trade_value,
        t.orderid,
      ])
    }

    const csv = [
      headers.map((h) => sanitizeCSV(h)).join(','),
      ...csvRows.map((r) => r.map((cell) => sanitizeCSV(String(cell ?? ''))).join(',')),
    ].join('\n')

    const blob = new Blob([csv], { type: 'text/csv;charset=utf-8;' })
    const url = URL.createObjectURL(blob)
    const link = document.createElement('a')
    link.href = url
    const slug = row.strategy.replace(/\W+/g, '_')
    link.download = `${slug}_${tab}_${new Date().toISOString().split('T')[0]}.csv`
    link.click()
    URL.revokeObjectURL(url)
  }

  const summary = liveSummary
  const globalModeLabel = data?.global_mode === 'sandbox' ? 'Sandbox' : 'Live'

  return (
    <div className="space-y-6">
      {/* Header */}
      <div className="flex flex-col gap-4 lg:flex-row lg:items-center lg:justify-between">
        <div>
          <div className="flex flex-wrap items-center gap-2.5">
            <BookMarked className="h-6 w-6 text-primary" aria-hidden="true" />
            <h1 className="text-2xl font-bold tracking-tight">Strategy Book</h1>
            {data && (
              <Badge variant="outline" className="text-xs font-normal">
                Global mode: {globalModeLabel}
              </Badge>
            )}
            {watchSymbols.length > 0 && (
              <Badge
                variant="outline"
                className={cn(
                  'text-xs font-normal gap-1.5',
                  isWsLive
                    ? 'border-emerald-500/40 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300'
                    : isWsConnected && !isWsPaused
                      ? 'border-sky-500/40 bg-sky-500/10 text-sky-700 dark:text-sky-300'
                      : 'text-muted-foreground'
                )}
              >
                <span
                  className={cn(
                    'h-1.5 w-1.5 rounded-full',
                    isWsLive
                      ? 'bg-emerald-500 animate-pulse'
                      : isWsConnected && !isWsPaused
                        ? 'bg-sky-500'
                        : 'bg-muted-foreground'
                  )}
                />
                {isWsLive
                  ? 'WS Live'
                  : isWsPaused
                    ? 'WS Paused'
                    : isWsConnected
                      ? 'WS Connected'
                      : 'REST Quotes'}
              </Badge>
            )}
          </div>
          <p className="mt-1 text-sm text-muted-foreground">
            Deployed view of all your strategies with per-strategy Live/Sandbox execution, live
            instrument legs, orders, trades, and P&amp;L.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <div className="relative w-full sm:w-56">
            <Search
              className="pointer-events-none absolute left-2.5 top-2.5 h-4 w-4 text-muted-foreground"
              aria-hidden="true"
            />
            <Input
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
              placeholder="Search strategy or symbol..."
              className="h-9 pl-8 text-sm"
              aria-label="Search deployed strategies"
            />
          </div>

          <fieldset
            aria-label="Filter Strategy Book by execution mode"
            className="inline-flex items-center rounded-md border bg-muted/40 p-0.5"
          >
            {(['all', 'live', 'sandbox'] as const).map((modeOption) => (
              <Button
                key={modeOption}
                type="button"
                size="sm"
                variant={viewMode === modeOption ? 'default' : 'ghost'}
                className="h-8 px-3 text-xs capitalize"
                aria-pressed={viewMode === modeOption}
                onClick={() => setViewMode(modeOption)}
              >
                {modeOption === 'all' ? 'All Modes' : modeOption === 'live' ? 'Live' : 'Sandbox'}
              </Button>
            ))}
          </fieldset>

          <Button type="button" variant="outline" size="sm" onClick={openAddDialog}>
            <Plus className="mr-1.5 h-4 w-4" aria-hidden="true" />
            Add Strategy Rule
          </Button>

          <Button
            type="button"
            variant={autoRefresh ? 'secondary' : 'outline'}
            size="sm"
            onClick={() => setAutoRefresh((prev) => !prev)}
            aria-pressed={autoRefresh}
            title={
              lastUpdated
                ? `Last updated at ${lastUpdated.toLocaleTimeString('en-IN')}`
                : 'Toggle 5-second auto-refresh'
            }
          >
            {autoRefresh ? (
              <Radio
                className="mr-1.5 h-3.5 w-3.5 text-emerald-500 animate-pulse"
                aria-hidden="true"
              />
            ) : (
              <Pause className="mr-1.5 h-3.5 w-3.5 text-muted-foreground" aria-hidden="true" />
            )}
            {autoRefresh ? 'Auto (5s)' : 'Paused'}
          </Button>

          <Button
            type="button"
            variant="outline"
            size="sm"
            onClick={() => void fetchData('manual')}
            disabled={refreshing}
            aria-label="Refresh Strategy Book"
          >
            <RefreshCw
              className={cn('mr-1.5 h-4 w-4', refreshing && 'animate-spin')}
              aria-hidden="true"
            />
            Refresh
          </Button>
        </div>
      </div>

      {error && (
        <Alert variant="destructive">
          <AlertTriangle className="h-4 w-4" aria-hidden="true" />
          <AlertDescription>{error}</AlertDescription>
        </Alert>
      )}

      {data?.warnings && data.warnings.length > 0 && (
        <Alert>
          <AlertTriangle className="h-4 w-4" aria-hidden="true" />
          <AlertDescription>
            <ul className="list-disc pl-4 space-y-0.5 text-sm">
              {data.warnings.map((warning) => (
                <li key={warning}>{warning}</li>
              ))}
            </ul>
          </AlertDescription>
        </Alert>
      )}

      {/* Portfolio Summary Strip */}
      <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-6">
        <Card>
          <CardHeader className="pb-1 pt-3.5">
            <CardDescription className="text-xs">Strategies</CardDescription>
            <CardTitle className="text-xl tabular-nums">{summary?.total_strategies ?? 0}</CardTitle>
          </CardHeader>
          <CardContent className="pb-3 text-xs text-muted-foreground">
            {summary?.live_deployed_count ?? 0} Live / {summary?.sandbox_deployed_count ?? 0}{' '}
            Sandbox
          </CardContent>
        </Card>

        <Card>
          <CardHeader className="pb-1 pt-3.5">
            <CardDescription className="text-xs">Open Positions</CardDescription>
            <CardTitle className="text-xl tabular-nums">{summary?.open_positions ?? 0}</CardTitle>
          </CardHeader>
          <CardContent className="pb-3 text-xs text-muted-foreground">Active legs</CardContent>
        </Card>

        <Card>
          <CardHeader className="pb-1 pt-3.5">
            <CardDescription className="text-xs">Orders</CardDescription>
            <CardTitle className="text-xl tabular-nums">
              {summary?.open_orders ?? 0}
              <span className="ml-1 text-xs font-normal text-muted-foreground">
                / {summary?.total_orders ?? 0}
              </span>
            </CardTitle>
          </CardHeader>
          <CardContent className="pb-3 text-xs text-muted-foreground">Open / Total</CardContent>
        </Card>

        <Card>
          <CardHeader className="pb-1 pt-3.5">
            <CardDescription className="text-xs">Trades</CardDescription>
            <CardTitle className="text-xl tabular-nums">{summary?.total_trades ?? 0}</CardTitle>
          </CardHeader>
          <CardContent className="pb-3 text-xs text-muted-foreground">Executed fills</CardContent>
        </Card>

        <Card>
          <CardHeader className="pb-1 pt-3.5">
            <CardDescription className="text-xs">Unrealized P&amp;L</CardDescription>
            <CardTitle
              className={cn('text-xl tabular-nums', pnlToneClass(summary?.unrealized_pnl ?? 0))}
            >
              {formatCurrency(summary?.unrealized_pnl ?? 0)}
            </CardTitle>
          </CardHeader>
          <CardContent className="pb-3 text-xs text-muted-foreground">
            Realized: {formatCurrency(summary?.realized_pnl ?? 0)}
          </CardContent>
        </Card>

        <Card>
          <CardHeader className="pb-1 pt-3.5">
            <CardDescription className="text-xs">Total P&amp;L</CardDescription>
            <CardTitle
              className={cn('text-xl tabular-nums', pnlToneClass(summary?.total_pnl ?? 0))}
            >
              {formatCurrency(summary?.total_pnl ?? 0)}
            </CardTitle>
          </CardHeader>
          <CardContent className="pb-3 text-xs text-muted-foreground">
            Across all strategies
          </CardContent>
        </Card>
      </div>

      {/* Stacked Deployed Strategy Cards */}
      {loading && !data ? (
        <div className="flex items-center justify-center py-12 text-muted-foreground">
          <Loader2 className="mr-2 h-5 w-5 animate-spin" aria-hidden="true" />
          Loading deployed strategies...
        </div>
      ) : filteredStrategies.length === 0 ? (
        <Card className="py-10">
          <CardContent>
            <EmptyState
              icon={BookMarked}
              title="No deployed strategies found"
              description="Upload a strategy under Python Strategies, place an order with a strategy tag, or click Add Strategy Rule above."
            />
          </CardContent>
        </Card>
      ) : (
        <div className="space-y-4">
          {filteredStrategies.map((row) => (
            <StrategyDeployedCard
              key={row.strategy}
              row={row}
              positions={positionsByStrategy.get(row.strategy) ?? []}
              orders={ordersByStrategy.get(row.strategy) ?? []}
              trades={tradesByStrategy.get(row.strategy) ?? []}
              globalModeLabel={globalModeLabel}
              viewMode={viewMode}
              formatCurrency={formatCurrency}
              savingDeployment={savingDeployment}
              pythonActionId={pythonActionId}
              cancellingOrderId={cancellingOrderId}
              onDeploymentChange={handleDeploymentChange}
              onEditMetadata={openEditDialog}
              onTriggerAction={setPendingAction}
              onCancelSingleOrder={(oid) => void handleCancelSingleOrder(oid)}
              onPythonStartStop={(r) => void handlePythonStartStop(r)}
              onOpenPythonLogs={(r) => {
                if (r.python_id) {
                  setLogsTarget({
                    pythonId: r.python_id,
                    strategyName: r.strategy,
                    runtimeStatus: r.runtime_status,
                  })
                }
              }}
              onOpenPythonSchedule={(pid) => navigate(`/python/${pid}/schedule`)}
              onExportStrategy={handleExportStrategy}
            />
          ))}
        </div>
      )}

      {/* Add / Edit Strategy Deployment & Metadata Dialog */}
      <Dialog open={formOpen} onOpenChange={setFormOpen}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>
              {formState.isEdit ? `Edit ${formState.strategy}` : 'Add Strategy Rule'}
            </DialogTitle>
            <DialogDescription>
              Set Live or Sandbox execution, capital (for ROI %), multiplier, and the exact order
              strategy tag sent by your script.
            </DialogDescription>
          </DialogHeader>

          <div className="space-y-4 py-2">
            <div className="space-y-1.5">
              <Label htmlFor="strategy-form-name">Strategy Name</Label>
              <Input
                id="strategy-form-name"
                value={formState.strategy}
                disabled={formState.isEdit}
                onChange={(e) => setFormState((s) => ({ ...s, strategy: e.target.value }))}
                placeholder="e.g. NIFTY_ORB_V1"
              />
            </div>

            <div className="grid grid-cols-2 gap-3">
              <div className="space-y-1.5">
                <Label htmlFor="strategy-form-mode">Execution Mode</Label>
                <Select
                  value={formState.mode}
                  onValueChange={(v) =>
                    setFormState((s) => ({ ...s, mode: v as StrategyDeploymentMode }))
                  }
                >
                  <SelectTrigger id="strategy-form-mode">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="sandbox">Sandbox</SelectItem>
                    <SelectItem value="live">Live</SelectItem>
                    <SelectItem value="default">Default (Global)</SelectItem>
                  </SelectContent>
                </Select>
              </div>

              <div className="space-y-1.5">
                <Label htmlFor="strategy-form-multiplier">Multiplier</Label>
                <Input
                  id="strategy-form-multiplier"
                  type="number"
                  min={1}
                  value={formState.multiplier}
                  onChange={(e) => setFormState((s) => ({ ...s, multiplier: e.target.value }))}
                />
              </div>
            </div>

            <div className="space-y-1.5">
              <Label htmlFor="strategy-form-capital">Allocated Capital (optional, for ROI %)</Label>
              <Input
                id="strategy-form-capital"
                type="number"
                min={0}
                value={formState.capital}
                onChange={(e) => setFormState((s) => ({ ...s, capital: e.target.value }))}
                placeholder="e.g. 200000"
              />
            </div>

            <div className="space-y-1.5">
              <Label htmlFor="strategy-form-tag">
                Order Strategy Tag (optional, if script sends a different tag)
              </Label>
              <Input
                id="strategy-form-tag"
                value={formState.orderTag}
                onChange={(e) => setFormState((s) => ({ ...s, orderTag: e.target.value }))}
                placeholder="e.g. telegram_copier"
              />
            </div>
          </div>

          <DialogFooter>
            <Button type="button" variant="outline" onClick={() => setFormOpen(false)}>
              Cancel
            </Button>
            <Button type="button" onClick={() => void handleSaveForm()}>
              Save
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      {/* Safety Confirmation Dialog */}
      <AlertDialog
        open={pendingAction !== null}
        onOpenChange={(open) => {
          if (!open && !runningAction) setPendingAction(null)
        }}
      >
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle className="flex items-center gap-2">
              <ShieldAlert className="h-5 w-5 text-destructive" aria-hidden="true" />
              {pendingAction?.kind === 'promote_live' &&
                `Deploy ${pendingAction.strategy} to Live?`}
              {pendingAction?.kind === 'close_positions' &&
                `Close ${pendingAction.strategy} (${pendingAction.mode === 'live' ? 'Live' : 'Sandbox'}) positions?`}
              {pendingAction?.kind === 'cancel_orders' &&
                `Cancel open orders for ${pendingAction.strategy}?`}
              {pendingAction?.kind === 'delete_strategy' &&
                `Remove ${pendingAction.strategy} from Strategy Book?`}
            </AlertDialogTitle>
            <AlertDialogDescription>
              {pendingAction?.kind === 'promote_live' &&
                `Future orders from "${pendingAction.strategy}" will be sent directly to your Live broker account with real money, even if the global OpenAlgo switch is in Sandbox.`}
              {pendingAction?.kind === 'close_positions' &&
                `This will submit MARKET closing orders for ${pendingAction.count ?? 0} open ${pendingAction.mode === 'live' ? 'Live' : 'Sandbox'} leg(s) belonging to "${pendingAction.strategy}".`}
              {pendingAction?.kind === 'cancel_orders' &&
                `This will cancel ${pendingAction.count ?? 0} open ${pendingAction.mode === 'live' ? 'Live' : 'Sandbox'} order(s) belonging to "${pendingAction.strategy}".`}
              {pendingAction?.kind === 'delete_strategy' &&
                `This removes the Live/Sandbox deployment rule and clears flat book records for "${pendingAction.strategy}".`}
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel disabled={runningAction}>Cancel</AlertDialogCancel>
            <AlertDialogAction
              onClick={(e) => {
                e.preventDefault()
                void handleConfirmPendingAction()
              }}
              disabled={runningAction}
              className={cn(
                pendingAction?.kind !== 'cancel_orders' &&
                  'bg-destructive text-destructive-foreground hover:bg-destructive/90'
              )}
            >
              {runningAction && <Loader2 className="mr-1.5 h-4 w-4 animate-spin" />}
              {pendingAction?.kind === 'promote_live' && 'Deploy to Live'}
              {pendingAction?.kind === 'close_positions' && 'Close Positions'}
              {pendingAction?.kind === 'cancel_orders' && 'Cancel Orders'}
              {pendingAction?.kind === 'delete_strategy' && 'Remove Strategy'}
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
      {/* Python Strategy Logs Popup */}
      <StrategyLogsDialog target={logsTarget} onClose={() => setLogsTarget(null)} />
    </div>
  )
}
