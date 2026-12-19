// pages/strategy/Detail.tsx
// One strategy: live state, configuration, and every order, fill and event it
// has produced. Each tab lives in ./detail; this file owns the page, its
// header actions and their confirmations.

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { CircleAlert, CircleHelp } from 'lucide-react'
import { type ReactNode, useState } from 'react'
import { useNavigate, useParams } from 'react-router'
import {
  closeLeg,
  deleteStrategy,
  getStrategy,
  killSwitch,
  listEvents,
  listOrders,
  listRuns,
  rotateWebhookToken,
  SAFETY_POLL_MS,
  setLiveEnabled,
  startRun,
  stopRun,
  strategyQueryKeys,
  unlockWebhook,
  useStrategyLive,
} from '@/api/strategy_module'
import { ModeTag, Note } from '@/components/strategy-module/StrategyParts'
import {
  INSET,
  MICRO,
  RULE,
  SEG_GROUP,
  segItem,
  strategyStatusPill,
} from '@/components/strategy-module/strategyLook'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Spinner } from '@/components/ui/page-loader'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { Tooltip, TooltipContent, TooltipTrigger } from '@/components/ui/tooltip'
import { useMediaQuery } from '@/hooks/useMediaQuery'
import { PHONE_QUERY } from '@/lib/breakpoints'
import { cn } from '@/lib/utils'
import { formatIst, type RunMode, type Strategy, universeTabLabel } from '@/types/strategy_module'
import { showToast } from '@/utils/toast'
import { ConfirmDialog } from './detail/detailParts'
import { EventsTab } from './detail/EventsTab'
import { HistoryTab } from './detail/HistoryTab'
import { LiveTab } from './detail/LiveTab'
import { OrdersTab, TradesTab } from './detail/OrdersTab'
import { PositionsTab } from './detail/PositionsTab'
import { RiskTab } from './detail/RiskTab'
import { SetupTab } from './detail/SetupTab'
import { WebhookTab } from './detail/WebhookTab'

// The tabs the page tests reach through this module.
export { OrdersTab, PositionsTab, TradesTab }

const SIGNAL_START_HINT =
  'A signal strategy has no start. Send a long_entry or short_entry to its webhook.'

/**
 * Why a signal strategy has no Start button, from 768 up: the label keeps its
 * title, and the help mark beside it is a real control that opens the same
 * sentence by hover, keyboard focus or a tap.
 *
 * The click handler only opens it, never toggles: on a touch screen the tap
 * focuses the mark first, which already opens the tooltip, so a toggle would
 * shut it again on the same tap. preventDefault stops the tooltip's own close
 * on click. Escape, moving focus away, a tap elsewhere or, on a touch screen,
 * a second tap on the mark closes it.
 */
function SignalStartHint() {
  const [open, setOpen] = useState(false)
  return (
    <span className="text-text-2 inline-flex items-center gap-0.5 text-xs">
      <span title={SIGNAL_START_HINT}>Starts on its first signal</span>
      <Tooltip open={open} onOpenChange={setOpen}>
        <TooltipTrigger asChild>
          <button
            type="button"
            aria-label="Starts on its first signal"
            onClick={(event) => {
              event.preventDefault()
              setOpen(true)
            }}
            className="text-text-3 hover:text-foreground inline-flex size-6 items-center justify-center rounded-sm focus-visible:outline-2 focus-visible:outline-ring"
          >
            <CircleHelp aria-hidden="true" className="size-3.5" />
          </button>
        </TooltipTrigger>
        <TooltipContent>{SIGNAL_START_HINT}</TooltipContent>
      </Tooltip>
    </span>
  )
}

/** The same explanation on a phone, where nothing can hover: written out under the label. */
function SignalStartNote() {
  return (
    <div className="bg-raised border-line flex gap-2 rounded-md border p-3">
      <CircleHelp aria-hidden="true" className="text-text-3 mt-0.5 size-4 shrink-0" />
      <div className="flex min-w-0 flex-col gap-0.5">
        <span className="text-foreground text-sm leading-5" title={SIGNAL_START_HINT}>
          Starts on its first signal
        </span>
        <span className="text-text-2 text-xs leading-4">{SIGNAL_START_HINT}</span>
      </div>
    </div>
  )
}

/** A phone control and, while it is unavailable, why: the visible line in place of a title. */
function WithReason({ reason, children }: { reason: string | undefined; children: ReactNode }) {
  if (!reason) return children
  return (
    <div className="flex min-w-0 flex-col gap-1">
      {children}
      <p className="text-text-2 text-xs leading-4">{reason}</p>
    </div>
  )
}

/** A page state before the strategy can be shown, centred on the surface band. */
function PageState({ children }: { children: ReactNode }) {
  return (
    <div data-page-flush className="flex min-w-0 flex-col">
      <div
        className={cn(
          'bg-surface flex flex-col items-center gap-3 border-b border-line px-6 py-10 text-center',
          RULE
        )}
      >
        {children}
      </div>
    </div>
  )
}

export default function StrategyDetail() {
  // Named to match the route, which declares :strategyId. Destructuring
  // `id` from it yields undefined, so every visit to /strategy/<n> failed
  // its own validity check and rendered "Invalid strategy id".
  const { strategyId } = useParams<{ strategyId: string }>()
  const numId = Number(strategyId)
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  // Below 768 the header actions take the full width at a touch size, and
  // each tab, asking the same query, turns its tables into list rows: a phone
  // is too narrow for the columns or a row of buttons, and a finger presses them.
  const phone = useMediaQuery(PHONE_QUERY)

  const [confirmDelete, setConfirmDelete] = useState(false)
  const [confirmKill, setConfirmKill] = useState(false)
  const [confirmStop, setConfirmStop] = useState(false)
  const [confirmEnableLive, setConfirmEnableLive] = useState(false)
  const [startDialogOpen, setStartDialogOpen] = useState(false)
  const [startMode, setStartMode] = useState<RunMode>('sandbox')
  const [closingLegId, setClosingLegId] = useState<number | null>(null)
  const [rotatedToken, setRotatedToken] = useState<string | null>(null)
  const [activeTab, setActiveTab] = useState('live')

  const validId = Number.isFinite(numId) && numId > 0

  const strategyQuery = useQuery({
    queryKey: strategyQueryKeys.strategy(numId),
    queryFn: () => getStrategy(numId),
    enabled: validId,
    refetchInterval: (query) => (query.state.data?.status === 'running' ? SAFETY_POLL_MS : false),
  })

  const isRunning = strategyQuery.data?.status === 'running'
  const live = useStrategyLive(validId ? numId : null, Boolean(isRunning))

  const ordersQuery = useQuery({
    queryKey: strategyQueryKeys.orders(numId),
    queryFn: () => listOrders(numId),
    enabled: validId,
    refetchInterval: isRunning ? SAFETY_POLL_MS : false,
  })

  const runsQuery = useQuery({
    queryKey: strategyQueryKeys.runs(numId),
    queryFn: () => listRuns(numId),
    enabled: validId,
    refetchInterval: isRunning ? SAFETY_POLL_MS : false,
  })

  const eventsQuery = useQuery({
    queryKey: strategyQueryKeys.events(numId),
    queryFn: () => listEvents(numId),
    enabled: validId,
    refetchInterval: isRunning ? SAFETY_POLL_MS : false,
  })

  const invalidateAll = () => {
    queryClient.invalidateQueries({ queryKey: strategyQueryKeys.strategy(numId) })
    queryClient.invalidateQueries({ queryKey: strategyQueryKeys.strategies() })
  }

  const startMutation = useMutation({
    mutationFn: (mode: RunMode) => startRun(numId, mode),
    onSuccess: (result) => {
      const rejected = result.legs.filter((leg) => leg.ok === false || leg.status === 'rejected')
      if (result.acknowledged === false) {
        showToast.warning(
          'Run started, but broker acknowledgement is pending. Check Events and Orders before relying on RMS.'
        )
      } else if (rejected.length > 0) {
        showToast.warning(
          `Run started, but ${rejected.length} leg(s) were rejected. See the Orders tab.`
        )
      } else {
        showToast.success(`Run started: ${result.legs.length} legs placed`)
      }
      setStartDialogOpen(false)
      invalidateAll()
    },
    onError: (err: Error) => showToast.error(err.message || 'Start failed'),
  })

  const stopMutation = useMutation({
    mutationFn: () => stopRun(numId),
    onSuccess: (result) => {
      showToast.success(
        result.run_stopped === true || result.stop_pending === false
          ? 'Run stopped'
          : 'Stop requested: exit orders are pending'
      )
      setConfirmStop(false)
      invalidateAll()
    },
    onError: (err: Error) => showToast.error(err.message || 'Stop failed'),
  })

  const closeLegMutation = useMutation({
    mutationFn: (legId: number) => closeLeg(numId, legId),
    onSuccess: (result) => {
      showToast.success(
        result.run_stopped
          ? 'Leg closed: last open leg, run stopped'
          : 'Leg close requested: exit order is pending'
      )
      setClosingLegId(null)
      invalidateAll()
    },
    onError: (err: Error) => {
      setClosingLegId(null)
      showToast.error(err.message || 'Close-leg failed')
    },
  })

  const rotateMutation = useMutation({
    mutationFn: () => rotateWebhookToken(numId),
    onSuccess: (token) => {
      setRotatedToken(token)
      invalidateAll()
    },
    onError: (err: Error) => showToast.error(err.message || 'Failed to rotate token'),
  })

  const liveModeMutation = useMutation({
    mutationFn: (enabled: boolean) => setLiveEnabled(numId, enabled),
    onSuccess: (enabled) => {
      showToast.success(enabled ? 'Live mode enabled' : 'Live mode disabled')
      setConfirmEnableLive(false)
      invalidateAll()
    },
    onError: (err: Error) => showToast.error(err.message || 'Could not change the mode'),
  })

  const killSwitchMutation = useMutation({
    mutationFn: () => killSwitch(numId),
    onSuccess: (result) => {
      showToast.warning(
        result.message?.trim() ||
          (result.run_stopped
            ? 'Webhook locked and open legs closed'
            : result.stop_pending
              ? 'Webhook locked; exit fills pending'
              : 'Webhook locked; flattening was not confirmed')
      )
      setConfirmKill(false)
      invalidateAll()
    },
    onError: (err: Error) => showToast.error(err.message || 'Kill switch failed'),
  })

  const unlockMutation = useMutation({
    mutationFn: () => unlockWebhook(numId),
    onSuccess: () => {
      showToast.success('Webhook unlocked - signals will be accepted again')
      invalidateAll()
    },
    onError: (err: Error) => showToast.error(err.message || 'Unlock failed'),
  })

  const deleteMutation = useMutation({
    mutationFn: () => deleteStrategy(numId),
    onSuccess: () => {
      showToast.success('Strategy deleted')
      queryClient.invalidateQueries({ queryKey: strategyQueryKeys.strategies() })
      navigate('/strategy')
    },
    onError: (err: Error) => showToast.error(err.message || 'Delete failed'),
  })

  if (!validId) {
    return (
      <PageState>
        <CircleAlert aria-hidden="true" className="text-loss size-6" />
        <p className="text-foreground text-sm font-medium">Invalid strategy id.</p>
      </PageState>
    )
  }
  if (strategyQuery.isLoading) {
    return (
      <PageState>
        <div className="text-text-2 flex items-center gap-2 text-sm">
          <Spinner />
          Loading…
        </div>
      </PageState>
    )
  }
  if (strategyQuery.error || !strategyQuery.data) {
    return (
      <PageState>
        <CircleAlert aria-hidden="true" className="text-loss size-6" />
        <p className="text-foreground text-sm font-medium">Failed to load strategy.</p>
      </PageState>
    )
  }

  const strategy: Strategy = strategyQuery.data
  const orders = ordersQuery.data ?? []
  const runs = runsQuery.data ?? []
  const events = eventsQuery.data ?? []
  const running = strategy.status === 'running'
  const stopped = !running
  const size = phone ? 'touch' : 'default'
  const editReason = !stopped ? `Cannot edit while ${strategy.status}` : undefined
  const deleteReason = !stopped ? `Cannot delete while ${strategy.status}` : undefined
  const signalStart = stopped && !strategy.webhook_locked && strategy.strategy_kind === 'signal'

  // Always available: the point of the kill switch is to lock the webhook even
  // when nothing is running. Outlined like every destructive action on a page;
  // only the confirmation's own KILL is solid.
  const killButton = (
    <Button
      variant="danger-outline"
      size={size}
      className="font-bold"
      disabled={killSwitchMutation.isPending}
      onClick={() => setConfirmKill(true)}
      title="Cancel pending orders, flatten positions, and block all webhook signals"
    >
      {killSwitchMutation.isPending ? 'Killing…' : 'KILL SWITCH'}
    </Button>
  )
  const stopButton = running && (
    <Button
      variant="danger-outline"
      size={size}
      disabled={stopMutation.isPending}
      onClick={() => setConfirmStop(true)}
      title="Exit all held legs at MARKET and stop this run"
    >
      {stopMutation.isPending ? 'Stopping…' : 'Stop & Close Positions'}
    </Button>
  )
  const unlockButton = strategy.webhook_locked && (
    <Button
      variant="outline"
      size={size}
      disabled={unlockMutation.isPending}
      onClick={() => unlockMutation.mutate()}
      title="Resume accepting webhook signals"
    >
      {unlockMutation.isPending ? 'Unlocking…' : 'Unlock webhook'}
    </Button>
  )
  // Batch only. A signal strategy's run is opened by its first long_entry or
  // short_entry after the session boundary, so there is nothing for a Start
  // button to do: pressing it ran the batch lifecycle over legs that carry an
  // accepted side rather than a position to enter at.
  const startButton = stopped &&
    !strategy.webhook_locked &&
    strategy.strategy_kind !== 'signal' && (
      <Button size={size} onClick={() => setStartDialogOpen(true)}>
        Start run
      </Button>
    )
  const liveToggle =
    stopped &&
    (strategy.live_enabled ? (
      <Button
        variant="outline"
        size={size}
        onClick={() => liveModeMutation.mutate(false)}
        disabled={liveModeMutation.isPending}
        title="Disable live mode: strategy reverts to sandbox-only"
      >
        {liveModeMutation.isPending ? 'Disabling…' : 'Disable LIVE'}
      </Button>
    ) : (
      <Button
        variant="danger-outline"
        size={size}
        onClick={() => setConfirmEnableLive(true)}
        title="Enable live mode - real broker orders"
      >
        Enable LIVE
      </Button>
    ))
  const editButton = (
    <Button
      variant="secondary"
      size={size}
      disabled={!stopped}
      title={editReason}
      onClick={() => navigate(`/strategy/${strategy.id}/edit`)}
    >
      Edit
    </Button>
  )
  // The row reads Edit, Back, then Delete at its end.
  const backButton = (
    <Button variant="ghost" size={size} onClick={() => navigate('/strategy')}>
      Back
    </Button>
  )
  const deleteButton = (
    <Button
      variant="danger-outline"
      size={size}
      disabled={!stopped}
      onClick={() => setConfirmDelete(true)}
      title={deleteReason}
    >
      Delete
    </Button>
  )

  const titleBlock = (
    <div className="flex min-w-0 flex-col gap-0.5">
      <div className="text-text-2 text-xs leading-4">{universeTabLabel(strategy.universe_tab)}</div>
      <h1 className="text-foreground text-2xl leading-8 font-semibold tracking-[-0.02em] break-words font-stretch-[112.5%]">
        {strategy.name}
      </h1>
    </div>
  )

  const tagsAndMeta = (
    <div className="flex flex-col gap-2 md:flex-row md:items-center md:justify-between md:gap-4">
      <div className="flex flex-wrap items-center gap-1.5">
        <Badge variant={strategyStatusPill(strategy.status)}>{strategy.status}</Badge>
        <ModeTag liveEnabled={strategy.live_enabled} />
        {strategy.webhook_locked && (
          <Badge variant="destructive" className="font-mono font-semibold">
            WEBHOOK LOCKED
          </Badge>
        )}
        {strategy.strategy_kind === 'signal' && <Badge variant="info">Signal mode</Badge>}
        <Badge variant="outline">{strategy.strategy_type}</Badge>
        {strategy.strategy_kind === 'signal' ? (
          <Badge variant="outline">
            {strategy.direction === 'both'
              ? 'Long+Short'
              : strategy.direction === 'long_only'
                ? 'Long only'
                : 'Short only'}
          </Badge>
        ) : (
          <Badge variant="outline" className="font-mono">
            {strategy.underlying} · {strategy.underlying_exchange}
          </Badge>
        )}
        <Badge variant="outline" className="font-mono">
          {strategy.product}
        </Badge>
      </div>

      <div className="text-text-2 text-xs leading-4">
        Created <span className="font-mono">{formatIst(strategy.created_at)}</span> · Updated{' '}
        <span className="font-mono">{formatIst(strategy.updated_at)}</span>
        {strategy.current_run_id ? (
          <>
            {' '}
            · Current run: <span className="font-mono">#{strategy.current_run_id}</span>
          </>
        ) : null}
      </div>
    </div>
  )

  // A phone reads top to bottom: the strategy, its tags and meta, then the
  // actions. The kill switch and the action the state calls for stay pinned
  // under the top bar; the rest sit
  // under them with each disabled reason as a visible line, since a phone
  // cannot hover for a title.
  const phoneStateAction = stopButton || unlockButton || startButton
  const header = phone ? (
    <>
      <div className={cn('bg-surface flex flex-col gap-3 pt-3 pb-3', INSET)}>
        {titleBlock}
        {tagsAndMeta}
      </div>
      <div
        className={cn(
          'bg-surface sticky top-[calc(3rem+var(--tape-h,0px))] z-20 flex flex-col gap-2 border-b border-line py-2',
          INSET,
          RULE
        )}
      >
        {killButton}
        {phoneStateAction}
      </div>
      <div className={cn('bg-surface flex flex-col gap-2 border-b border-line py-3', INSET, RULE)}>
        {signalStart && <SignalStartNote />}
        <div className="grid grid-cols-2 gap-2">
          {running && unlockButton}
          {liveToggle}
          <WithReason reason={editReason}>{editButton}</WithReason>
          {backButton}
          <WithReason reason={deleteReason}>{deleteButton}</WithReason>
        </div>
      </div>
    </>
  ) : (
    <div
      className={cn(
        'bg-surface flex flex-col gap-3 border-b border-line py-3 xl:py-4',
        INSET,
        RULE
      )}
    >
      <div className="flex flex-col gap-3 xl:flex-row xl:items-start xl:justify-between xl:gap-4">
        {titleBlock}
        <div className="flex flex-wrap items-center gap-2 xl:justify-end">
          {killButton}
          {/* Set apart from the rest so it is never pressed for a neighbour. */}
          <span aria-hidden="true" className={cn('border-line mx-1 h-6 border-l', RULE)} />
          {stopButton}
          {unlockButton}
          {startButton}
          {signalStart && <SignalStartHint />}
          {liveToggle}
          {editButton}
          {backButton}
          {deleteButton}
        </div>
      </div>
      {tagsAndMeta}
    </div>
  )

  return (
    <div data-page-flush className="flex min-w-0 flex-col">
      {header}

      <Tabs value={activeTab} onValueChange={setActiveTab} className="gap-0">
        <TabsList className={cn('bg-surface flex h-auto w-full flex-wrap', 'px-1 xl:px-2')}>
          {[
            ['live', 'Live'],
            ['setup', 'Setup'],
            ['positions', 'Positions'],
            ['orders', 'Orders'],
            ['trades', 'Trades'],
            ['events', 'Events'],
            ['risk', 'Risk'],
            ['webhook', 'Webhook'],
            ['history', 'History'],
          ].map(([value, label]) => (
            <TabsTrigger key={value} value={value} className="h-9 flex-none max-md:h-11">
              {label}
            </TabsTrigger>
          ))}
        </TabsList>

        <TabsContent value="live">
          <LiveTab
            strategy={strategy}
            orders={orders}
            live={live}
            lastRun={runs[0] ?? null}
            closingLegId={closingLegId}
            onCloseLeg={(legId) => {
              setClosingLegId(legId)
              closeLegMutation.mutate(legId)
            }}
          />
        </TabsContent>
        <TabsContent value="setup">
          <SetupTab strategy={strategy} />
        </TabsContent>
        <TabsContent value="positions">
          <PositionsTab
            strategy={strategy}
            orders={orders}
            live={live}
            runs={runs}
            loading={ordersQuery.isLoading}
            active={activeTab === 'positions'}
          />
        </TabsContent>
        <TabsContent value="orders">
          <OrdersTab
            strategy={strategy}
            orders={orders}
            live={live}
            lastRunId={runs[0]?.id ?? null}
            loading={ordersQuery.isLoading}
            active={activeTab === 'orders'}
          />
        </TabsContent>
        <TabsContent value="trades">
          <TradesTab
            strategy={strategy}
            orders={orders}
            live={live}
            lastRunId={runs[0]?.id ?? null}
            loading={ordersQuery.isLoading}
            active={activeTab === 'trades'}
          />
        </TabsContent>
        <TabsContent value="events">
          <EventsTab events={events} />
        </TabsContent>
        <TabsContent value="risk">
          <RiskTab strategy={strategy} />
        </TabsContent>
        <TabsContent value="webhook">
          <WebhookTab
            strategy={strategy}
            onRotate={() => rotateMutation.mutate()}
            rotating={rotateMutation.isPending}
          />
        </TabsContent>
        <TabsContent value="history">
          <HistoryTab runs={runs} orders={orders} />
        </TabsContent>
      </Tabs>

      <Dialog open={startDialogOpen} onOpenChange={setStartDialogOpen}>
        <DialogContent className="sm:max-w-sm">
          <DialogHeader>
            <DialogTitle>Start run: pick mode</DialogTitle>
            <DialogDescription>
              Live mode places real broker orders. Sandbox mode places no broker orders.
            </DialogDescription>
          </DialogHeader>
          <div className="flex flex-col gap-3">
            <div className={cn(SEG_GROUP, 'h-9 max-md:h-11')}>
              {(['sandbox', 'live'] as RunMode[]).map((mode) => (
                <button
                  key={mode}
                  type="button"
                  onClick={() => setStartMode(mode)}
                  disabled={mode === 'live' && !strategy.live_enabled}
                  className={segItem(startMode === mode, 'font-mono')}
                  title={
                    mode === 'live' && !strategy.live_enabled
                      ? 'Enable live mode on the strategy first'
                      : undefined
                  }
                >
                  {mode.toUpperCase()}
                </button>
              ))}
            </div>
            {phone && !strategy.live_enabled && (
              <p className="text-text-2 text-xs leading-4">
                Enable live mode on the strategy first
              </p>
            )}
            {startMode === 'live' && !strategy.live_enabled && (
              <Note tone="warning" as="p" className="text-xs leading-4">
                Strategy isn't live-enabled. Use "Enable LIVE" on the detail page to unlock live
                mode.
              </Note>
            )}
          </div>
          <DialogFooter>
            <Button
              variant="outline"
              className="max-sm:h-11"
              onClick={() => setStartDialogOpen(false)}
            >
              Cancel
            </Button>
            <Button
              className="max-sm:h-11"
              disabled={startMutation.isPending || (startMode === 'live' && !strategy.live_enabled)}
              onClick={() => startMutation.mutate(startMode)}
            >
              {startMutation.isPending ? 'Starting…' : `Start ${startMode}`}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      <ConfirmDialog
        open={confirmEnableLive}
        onOpenChange={setConfirmEnableLive}
        title="Enable LIVE mode?"
        description="Live mode places real broker orders with real margin. Once enabled, any scheduled, webhook or manual start with mode=live will reach your broker. This is recorded in the audit trail."
        confirmLabel="Enable LIVE"
        destructive
        loading={liveModeMutation.isPending}
        onConfirm={() => liveModeMutation.mutate(true)}
      />

      <ConfirmDialog
        open={confirmStop}
        onOpenChange={setConfirmStop}
        title="Stop and close all positions?"
        description="Requests MARKET exits for every open leg. The run is finalised only after broker fills confirm the strategy is flat; until then the stop remains pending and retryable."
        confirmLabel="Stop & close positions"
        destructive
        loading={stopMutation.isPending}
        onConfirm={() => stopMutation.mutate()}
      />

      <ConfirmDialog
        open={confirmDelete}
        onOpenChange={setConfirmDelete}
        title="Delete this strategy?"
        description="Permanently removes the strategy and its audit trail."
        confirmLabel="Delete"
        destructive
        loading={deleteMutation.isPending}
        onConfirm={() => deleteMutation.mutate()}
      />

      <ConfirmDialog
        open={confirmKill}
        onOpenChange={setConfirmKill}
        title="Activate kill switch?"
        description="Immediately locks the webhook so external TradingView signals are refused, then requests MARKET exits for open positions. The run is finalised only after broker fills confirm the strategy is flat; pending or refused exits remain visible and retryable."
        confirmLabel="KILL"
        destructive
        loading={killSwitchMutation.isPending}
        onConfirm={() => killSwitchMutation.mutate()}
      />

      <Dialog
        open={rotatedToken !== null}
        onOpenChange={(open) => {
          if (!open) setRotatedToken(null)
        }}
      >
        <DialogContent className="sm:max-w-2xl">
          <DialogHeader>
            <DialogTitle>New webhook token: copy now</DialogTitle>
            <DialogDescription>
              The previous token stops working immediately. This one is shown once.
            </DialogDescription>
          </DialogHeader>
          {rotatedToken && (
            <div className="flex flex-col gap-1.5">
              <Label className={MICRO}>New webhook URL</Label>
              <div className="flex items-center gap-2">
                <Input
                  readOnly
                  value={`${window.location.origin}/strategy/webhook/${rotatedToken}`}
                  className="font-mono text-xs max-md:h-11"
                />
                <Button
                  variant="secondary"
                  className="max-md:h-11"
                  onClick={() => {
                    navigator.clipboard.writeText(
                      `${window.location.origin}/strategy/webhook/${rotatedToken}`
                    )
                    showToast.success('Copied URL')
                  }}
                >
                  Copy
                </Button>
              </div>
            </div>
          )}
          <DialogFooter>
            <Button className="max-sm:h-11" onClick={() => setRotatedToken(null)}>
              Done
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  )
}
