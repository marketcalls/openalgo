// pages/strategy/Wizard.tsx
// Create or edit a strategy. One page, not a stepped wizard: every section is
// visible at once so the shape of the whole strategy is readable while any part
// of it is being changed.

import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useMemo, useState } from 'react'
import { useNavigate } from 'react-router'
import {
  createStrategy,
  type ExpiryResolution,
  strategyQueryKeys,
  updateStrategy,
  useExpiryResolution,
  useLotSize,
} from '@/api/strategy_module'
import {
  Field,
  Note,
  RadioMark,
  StratBand,
  StratPanel,
} from '@/components/strategy-module/StrategyParts'
import {
  CHECKBOX,
  choiceTile,
  FIELD_TOUCH,
  HINT,
  INSET,
  MICRO,
  RULE,
  SEG_GROUP,
  SELECT_CLASS,
  segItem,
} from '@/components/strategy-module/strategyLook'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { useMediaQuery } from '@/hooks/useMediaQuery'
import { PHONE_QUERY, XL_UP_QUERY } from '@/lib/breakpoints'
import { cn } from '@/lib/utils'
import {
  allowedProductsForLegs,
  batchLotCapForSave,
  batchLotLimit,
  convertLegKind,
  DIRECTION_ACCEPTS,
  defaultProductForLegs,
  defaultQtyMode,
  derivativeExchangeFor,
  freshBatchLeg,
  freshSignalLeg,
  isDerivativeExchange,
  type Leg,
  type LockProfitMode,
  legToPayload,
  MAX_LEGS,
  MAX_NAME_LENGTH,
  maxBatchQuantityFor,
  maxQtyFor,
  type Product,
  productHintForLegs,
  SIGNAL_LEG_EXCHANGES,
  SIGNAL_MODE_TABS,
  STRATEGY_DIRECTION_LABELS,
  STRATEGY_KIND_HINT,
  STRATEGY_KIND_LABELS,
  type Strategy,
  type StrategyConfigPayload,
  type StrategyDirection,
  type StrategyKind,
  type StrategyType,
  type StrategyUpdatePayload,
  segmentSuitsExchange,
  TAB_DEFAULT_EXCHANGE,
  TAB_DEFAULT_UNDERLYINGS,
  TAB_INTRADAY_DEFAULTS,
  TAB_SEGMENTS,
  TAB_UNDERLYING_EXCHANGES,
  TAB_UNDERLYING_IS_CLOSED_SET,
  UNIVERSE_TAB_HINT,
  UNIVERSE_TAB_LABELS,
  UNIVERSE_TABS,
  type UniverseTab,
} from '@/types/strategy_module'
import { showToast } from '@/utils/toast'
import { useDebouncedValue } from '@/hooks/useDebouncedValue'
import { LegCard, type LegExpiryState, SignalLegCard } from './wizard/LegCards'
import { StrikePickerDialog } from './wizard/StrikePickerDialog'
import { TokenRevealDialog } from './wizard/TokenRevealDialog'
import { UnderlyingSearchField } from './wizard/UnderlyingSearchField'

// From 1280 the form sits in two columns: setup on the left, legs and risk on
// the right. The Scheduler moves to the left column there, and stays last
// below it, so the reading order always matches the screen.
const WIDE = XL_UP_QUERY

/** A tab the wizard knows, or the default when a stored value is unfamiliar. */
function asTab(value: string | undefined): UniverseTab {
  return UNIVERSE_TABS.includes(value as UniverseTab) ? (value as UniverseTab) : 'weekly_monthly'
}

interface StrategyWizardProps {
  /** When present the form pre-fills from this strategy and saves with PATCH. */
  editing?: Strategy
}

export default function StrategyWizard({ editing }: StrategyWizardProps = {}) {
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const isEdit = editing != null
  const wide = useMediaQuery(WIDE)
  const phone = useMediaQuery(PHONE_QUERY)

  const initialKind: StrategyKind = editing?.strategy_kind ?? 'batch'
  const storedTab = asTab(editing?.universe_tab)
  // A signal strategy cannot sit on an index-options tab, so a new one starts
  // on the first tab its kind allows.
  const initialTab: UniverseTab =
    initialKind === 'signal' && !SIGNAL_MODE_TABS.includes(storedTab)
      ? SIGNAL_MODE_TABS[0]
      : storedTab

  const [kind, setKind] = useState<StrategyKind>(initialKind)
  const [direction, setDirection] = useState<StrategyDirection>(editing?.direction ?? 'both')
  const isSignal = kind === 'signal'

  const [tab, setTab] = useState<UniverseTab>(initialTab)
  const [name, setName] = useState(editing?.name ?? '')
  const [chosenExchange, setChosenExchange] = useState<string | null>(
    editing?.underlying_exchange ?? null
  )
  const [underlying, setUnderlying] = useState(
    editing?.underlying ?? TAB_DEFAULT_UNDERLYINGS[initialTab][0].symbol
  )
  const [strategyType, setStrategyType] = useState<StrategyType>(
    editing?.strategy_type ?? 'intraday'
  )
  const [entryTime, setEntryTime] = useState(
    editing?.entry_time ?? TAB_INTRADAY_DEFAULTS[initialTab].entry
  )
  const [exitTime, setExitTime] = useState(
    editing?.exit_time ?? TAB_INTRADAY_DEFAULTS[initialTab].exit
  )

  const [legs, setLegs] = useState<Leg[]>(() =>
    editing && editing.legs.length > 0
      ? editing.legs
      : [initialKind === 'signal' ? freshSignalLeg(1, initialTab) : freshBatchLeg(1, initialTab)]
  )

  const [product, setProduct] = useState<Product>(
    editing?.product ??
      defaultProductForLegs(
        editing?.legs ?? [
          initialKind === 'signal' ? freshSignalLeg(1, initialTab) : freshBatchLeg(1, initialTab),
        ]
      )
  )

  const [overallSl, setOverallSl] = useState(
    editing?.overall_sl_mtm != null ? String(editing.overall_sl_mtm) : ''
  )
  const [overallTarget, setOverallTarget] = useState(
    editing?.overall_target_mtm != null ? String(editing.overall_target_mtm) : ''
  )
  const [trailToEntry, setTrailToEntry] = useState(editing?.trail_sl_to_entry ?? false)
  const [lockEnabled, setLockEnabled] = useState(editing?.lock_profit != null)
  const [lockMode, setLockMode] = useState<LockProfitMode>(editing?.lock_profit?.mode ?? 'lock')
  const [lockProfitReaches, setLockProfitReaches] = useState(
    editing?.lock_profit?.if_profit_reaches != null
      ? String(editing.lock_profit.if_profit_reaches)
      : ''
  )
  const [lockProfitFloor, setLockProfitFloor] = useState(
    editing?.lock_profit?.lock_profit != null ? String(editing.lock_profit.lock_profit) : ''
  )
  const [lockTrailStep, setLockTrailStep] = useState(
    editing?.lock_profit?.trail_step != null ? String(editing.lock_profit.trail_step) : ''
  )
  const [dailyLossLimit, setDailyLossLimit] = useState(
    editing?.daily_loss_limit_inr != null ? String(editing.daily_loss_limit_inr) : ''
  )

  const [schedulerEnabled, setSchedulerEnabled] = useState(editing?.scheduler?.enabled ?? false)
  const [schedulerStart, setSchedulerStart] = useState(editing?.scheduler?.start_time ?? '09:15')
  const [schedulerStop, setSchedulerStop] = useState(editing?.scheduler?.auto_stop_time ?? '15:20')

  const [strikePickerLegIndex, setStrikePickerLegIndex] = useState<number | null>(null)

  const closedUniverse = TAB_UNDERLYING_IS_CLOSED_SET[tab]
  const seededUnderlyings = TAB_DEFAULT_UNDERLYINGS[tab]

  // On a closed-universe tab the exchange comes from the seed entry; on an open
  // one every underlying on the tab is listed on the same exchange.
  // On a closed-universe tab the exchange follows the index that was picked:
  // NIFTY is quoted on NSE_INDEX and SENSEX on BSE_INDEX, and there is nothing
  // to choose. On an open one the operator chooses, because the same typed
  // symbol is listed on both venues: RELIANCE trades on NSE and on BSE.
  //
  // The explicit choice wins over the seed. Preferring the seed meant a stock
  // that happens to be in the tab's seed list, which is most of them, silently
  // went back to NSE the moment it was named, so BSE could be selected and
  // never submitted.
  const underlyingExchange = useMemo(() => {
    const seeded = seededUnderlyings.find((choice) => choice.symbol === underlying)?.exchange
    if (closedUniverse) return seeded ?? TAB_DEFAULT_EXCHANGE[tab]
    return chosenExchange ?? seeded ?? TAB_DEFAULT_EXCHANGE[tab]
  }, [underlying, seededUnderlyings, tab, chosenExchange, closedUniverse])

  // Batch legs share the strategy's underlying, so the lot ceiling is one
  // lookup for the whole form on the derivatives venue the legs resolve on.
  // Signal legs name their own instruments and carry their own caps, so the
  // lookup stays off there.
  const settledUnderlying = useDebouncedValue(underlying, 300)
  const batchQuantity = useLotSize(
    settledUnderlying,
    derivativeExchangeFor(underlyingExchange),
    !isSignal
  )
  const lotLimit = batchLotLimit(batchQuantity.freezeQty, batchQuantity.maxLotSize)

  const exchangeChoices = TAB_UNDERLYING_EXCHANGES[tab]

  // Expiry lists are per (underlying, instrument), not per leg: ten legs on one
  // underlying ask the platform once. Only fetched for the instrument types the
  // legs actually use.
  // Signal legs resolve their own expiries per card, against their own symbol,
  // so the strategy-level lookup is batch-only.
  const hasOptionsLeg = useMemo(
    () => !isSignal && legs.some((leg) => leg.segment === 'options'),
    [legs, isSignal]
  )
  const hasFuturesLeg = useMemo(
    () => !isSignal && legs.some((leg) => leg.segment === 'futures'),
    [legs, isSignal]
  )
  const optionExpiries = useExpiryResolution(
    underlying,
    underlyingExchange,
    'options',
    hasOptionsLeg
  )
  const futureExpiries = useExpiryResolution(
    underlying,
    underlyingExchange,
    'futures',
    hasFuturesLeg
  )

  const expiryStateFor = (leg: Leg): LegExpiryState => {
    if (leg.segment === 'cash' || !leg.expiry) {
      return { date: null, isLoading: false, error: null }
    }
    const source: ExpiryResolution = leg.segment === 'futures' ? futureExpiries : optionExpiries
    return {
      date: source.resolve(leg.expiry),
      isLoading: source.isLoading,
      error: source.error,
    }
  }

  const allowedProducts = useMemo(() => allowedProductsForLegs(legs), [legs])
  // Snap the product back into range when the leg composition changes: a
  // basket that gains a cash leg can no longer carry NRML. During render, so
  // the out-of-range product is never shown; the list is never empty and holds
  // its own first entry, so one correction settles it.
  if (!allowedProducts.includes(product)) setProduct(allowedProducts[0])

  const freshLegFor = (id: number, forTab: UniverseTab, forKind: StrategyKind): Leg =>
    forKind === 'signal' ? freshSignalLeg(id, forTab) : freshBatchLeg(id, forTab)

  const onTabChange = (next: UniverseTab) => {
    setTab(next)
    setUnderlying(TAB_DEFAULT_UNDERLYINGS[next][0].symbol)
    setChosenExchange(TAB_DEFAULT_EXCHANGE[next])
    const seeded = [freshLegFor(1, next, kind)]
    setLegs(seeded)
    setEntryTime(TAB_INTRADAY_DEFAULTS[next].entry)
    setExitTime(TAB_INTRADAY_DEFAULTS[next].exit)
    setProduct(defaultProductForLegs(seeded))
  }

  /**
   * Switch the strategy between kinds.
   *
   * The legs are reshaped rather than thrown away: the per-leg risk the user
   * has already typed means the same thing under both kinds. What cannot
   * survive is the shape - a leg keeping `strike_mode` into signal mode would
   * produce a payload the server refuses, naming a field no longer on screen.
   */
  const onKindChange = (next: StrategyKind) => {
    if (isEdit || next === kind) return
    const nextTab: UniverseTab =
      next === 'signal' && !SIGNAL_MODE_TABS.includes(tab) ? SIGNAL_MODE_TABS[0] : tab
    const reshaped = legs.map((leg) => convertLegKind(leg, next, nextTab))
    setKind(next)
    setTab(nextTab)
    setLegs(reshaped)
    if (nextTab !== tab) {
      setUnderlying(TAB_DEFAULT_UNDERLYINGS[nextTab][0].symbol)
      setEntryTime(TAB_INTRADAY_DEFAULTS[nextTab].entry)
      setExitTime(TAB_INTRADAY_DEFAULTS[nextTab].exit)
    }
    setProduct(defaultProductForLegs(reshaped))
  }

  const addLeg = () => {
    if (legs.length >= MAX_LEGS) {
      showToast.error(`Up to ${MAX_LEGS} legs per strategy`)
      return
    }
    setLegs([...legs, freshLegFor((legs.at(-1)?.id ?? 0) + 1, tab, kind)])
  }

  const updateLeg = (index: number, next: Leg) => {
    const copy = legs.slice()
    copy[index] = next
    setLegs(copy)
  }

  const removeLeg = (index: number) => {
    if (legs.length <= 1) return
    setLegs(legs.filter((_, i) => i !== index))
  }

  const [revealedToken, setRevealedToken] = useState<{
    token: string
    strategyId: number
  } | null>(null)

  const createMutation = useMutation({
    mutationFn: (payload: StrategyConfigPayload) => createStrategy(payload),
    onSuccess: (created) => {
      // A new strategy belongs in every cached list of them.
      queryClient.invalidateQueries({ queryKey: strategyQueryKeys.strategies() })
      setRevealedToken({ token: created.webhook_token, strategyId: created.strategy.id })
    },
    onError: (err: Error) => showToast.error(err.message || 'Failed to create strategy'),
  })

  const updateMutation = useMutation({
    mutationFn: (payload: StrategyUpdatePayload) => updateStrategy(editing?.id ?? 0, payload),
    onSuccess: (updated) => {
      // The page this navigates to, and the lists, must show the saved setup.
      queryClient.invalidateQueries({ queryKey: strategyQueryKeys.strategy(updated.id) })
      queryClient.invalidateQueries({ queryKey: strategyQueryKeys.strategies() })
      showToast.success('Strategy updated')
      navigate(`/strategy/${updated.id}`)
    },
    onError: (err: Error) => showToast.error(err.message || 'Failed to update strategy'),
  })

  /** Everything the server would refuse, refused here with a clearer message. */
  const validate = (): string | null => {
    if (!name.trim()) return 'Name is required'
    if (!isSignal && !underlying.trim()) return 'Underlying is required'
    if (strategyType === 'intraday') {
      if (!entryTime) return 'Entry time is required for an intraday strategy'
      if (!exitTime) return 'Exit time is required for an intraday strategy'
      if (entryTime >= exitTime) return 'Entry time must be earlier than exit time'
    }
    // A short cash leg the product cannot carry. Indian cash equity is sold
    // short intraday and never carried short, and the product is read as
    // intent: anything that is not MIS reaches a cash venue as CNC, which
    // makes the order a naked short delivery the broker refuses.
    if (product !== 'MIS') {
      for (const leg of legs) {
        if (leg.segment !== 'cash') continue
        if (leg.position === 'S' || leg.side === 'short') {
          return `Leg ${leg.id}: cash cannot be held short overnight. Use MIS for an intraday short, or make the leg long.`
        }
      }
    }
    const validationLotCap = batchLotCapForSave({
      freezeAwareCap: lotLimit.max,
      stored: editing ?? null,
      underlying,
      underlyingExchange,
      legs,
    })
    for (const leg of legs) {
      if (isSignal) {
        if (!leg.symbol?.trim()) return `Leg ${leg.id}: symbol is required`
        if (!leg.exchange?.trim()) return `Leg ${leg.id}: exchange is required`
        if (!SIGNAL_LEG_EXCHANGES.includes(leg.exchange.trim().toUpperCase())) {
          return `Leg ${leg.id}: ${leg.exchange.trim().toUpperCase()} is not a venue this module trades. Use one of ${SIGNAL_LEG_EXCHANGES.join(', ')}.`
        }
        if (!segmentSuitsExchange(leg.segment, leg.exchange)) {
          return `Leg ${leg.id}: a ${leg.segment} leg cannot trade on ${leg.exchange.trim().toUpperCase()}.`
        }
        if (!DIRECTION_ACCEPTS[direction].includes(leg.side ?? 'both')) {
          return `Leg ${leg.id}: side ${leg.side} is one a ${direction} strategy never acts on. Change the side, or the strategy direction.`
        }
        const qty = Number(leg.qty)
        if (!Number.isInteger(qty) || qty < 1) {
          return `Leg ${leg.id}: quantity must be a whole number of at least 1`
        }
        // Lots and units have different caps, because a lot count is a much
        // smaller number than the quantity it stands for.
        const mode = isDerivativeExchange(leg.exchange)
          ? (leg.qty_mode ?? defaultQtyMode(leg.exchange))
          : 'units'
        const cap = maxQtyFor(mode)
        if (qty > cap) {
          return `Leg ${leg.id}: ${mode === 'lots' ? 'lots' : 'quantity'} cannot be more than ${cap.toLocaleString('en-IN')}`
        }
        continue
      }
      if (leg.segment === 'options' && leg.strike_mode === 'strike') {
        if (leg.strike == null || leg.strike <= 0) {
          return `Leg ${leg.id}: pick a strike, or switch the leg to ATM-relative`
        }
      }
      // Shares on cash, lots on a derivative. They are not the same number -
      // and on a derivative the ceiling is the freeze-aware one the server
      // will enforce, not the flat fallback.
      const cap = maxBatchQuantityFor(leg.segment, validationLotCap)
      if ((leg.lots ?? 1) > cap) {
        const counted = leg.segment === 'cash' ? 'quantity' : 'lots'
        return `Leg ${leg.id}: ${counted} cannot be more than ${cap.toLocaleString('en-IN')}`
      }
      if (!TAB_SEGMENTS[tab].includes(leg.segment)) {
        return `Leg ${leg.id}: the ${UNIVERSE_TAB_LABELS[tab]} universe does not trade ${leg.segment}.`
      }
    }
    if (lockEnabled) {
      const reaches = Number(lockProfitReaches)
      const floor = Number(lockProfitFloor)
      if (!lockProfitReaches || reaches <= 0) return 'Lock-profit: enter the profit that starts it'
      if (!lockProfitFloor || floor < 0) return 'Lock-profit: enter the floor to lock'
      if (floor > reaches) {
        return 'Lock-profit: the floor cannot be above the profit that starts it'
      }
      if (lockMode === 'lock_and_trail' && (!lockTrailStep || Number(lockTrailStep) <= 0)) {
        return 'Lock-profit: a trail step is required for Lock + Trail'
      }
    }
    if (schedulerEnabled) {
      if (!schedulerStart) return 'Scheduler: a start time is required'
      if (!schedulerStop) return 'Scheduler: an auto-stop time is required'
      if (schedulerStart >= schedulerStop) {
        return 'Scheduler: the start time must be earlier than the auto-stop time'
      }
    }
    return null
  }

  const submit = () => {
    const problem = validate()
    if (problem) {
      showToast.error(problem)
      return
    }

    // The strategy row still carries one underlying, but a signal strategy's
    // legs each name their own instrument. The first leg stands in, so the
    // list and the detail header have something meaningful to show.
    const firstLeg = legs[0]
    const submittedUnderlying = isSignal
      ? firstLeg?.symbol?.trim().toUpperCase() || 'MULTI'
      : underlying.trim().toUpperCase()
    const submittedExchange = isSignal
      ? firstLeg?.exchange?.trim().toUpperCase() || TAB_DEFAULT_EXCHANGE[tab]
      : underlyingExchange

    const payload: StrategyConfigPayload = {
      name: name.trim(),
      strategy_kind: kind,
      direction,
      universe_tab: tab,
      underlying: submittedUnderlying,
      underlying_exchange: submittedExchange,
      strategy_type: strategyType,
      entry_time: strategyType === 'intraday' ? entryTime : null,
      exit_time: strategyType === 'intraday' ? exitTime : null,
      product,
      pricetype: 'MARKET',
      legs: legs.map((leg) => legToPayload(leg, kind)),
      overall_sl_mtm: overallSl ? Number(overallSl) : null,
      overall_target_mtm: overallTarget ? Number(overallTarget) : null,
      trail_sl_to_entry: trailToEntry,
      daily_loss_limit_inr: dailyLossLimit ? Number(dailyLossLimit) : null,
      lock_profit: lockEnabled
        ? {
            mode: lockMode,
            if_profit_reaches: Number(lockProfitReaches),
            lock_profit: Number(lockProfitFloor),
            trail_step: lockMode === 'lock_and_trail' ? Number(lockTrailStep) : null,
          }
        : null,
      scheduler: schedulerEnabled
        ? {
            enabled: true,
            days: ['MON', 'TUE', 'WED', 'THU', 'FRI'],
            start_time: schedulerStart,
            auto_stop_time: schedulerStop,
            default_mode: 'sandbox',
          }
        : null,
    }

    if (isEdit) {
      // The kind is fixed once a strategy exists: its legs mean different
      // things to the engine under each one.
      const { strategy_kind: _kind, ...update } = payload
      void _kind
      updateMutation.mutate(update)
    } else {
      createMutation.mutate(payload)
    }
  }

  const submitting = isEdit ? updateMutation.isPending : createMutation.isPending
  const pickerLeg = strikePickerLegIndex !== null ? legs[strikePickerLegIndex] : null

  const kindPanel = (
    <StratPanel
      title="Strategy kind"
      meta={
        isEdit
          ? 'Kind is locked after the strategy is created.'
          : 'Pick how the strategy is driven. This cannot be changed later.'
      }
      contentClassName="grid gap-4 md:max-xl:grid-cols-2"
    >
      <div className="grid grid-cols-1 content-start gap-2">
        {(['batch', 'signal'] as StrategyKind[]).map((option) => (
          <button
            key={option}
            type="button"
            disabled={isEdit && option !== kind}
            onClick={() => onKindChange(option)}
            className={choiceTile(kind === option, isEdit && option !== kind)}
          >
            <RadioMark selected={kind === option} />
            <span className="min-w-0">
              <span className="text-foreground block text-sm font-medium">
                {STRATEGY_KIND_LABELS[option]}
              </span>
              <span className="text-text-2 mt-0.5 block text-xs leading-4">
                {STRATEGY_KIND_HINT[option]}
              </span>
            </span>
          </button>
        ))}
      </div>

      <div className="flex min-w-0 flex-col">
        {/* Two across at every width; only the kind tiles carry a radio mark. */}
        <div className="grid grid-cols-2 gap-2">
          {UNIVERSE_TABS.map((option) => {
            const unavailable = isSignal && !SIGNAL_MODE_TABS.includes(option)
            return (
              <button
                key={option}
                type="button"
                disabled={unavailable}
                onClick={() => !unavailable && onTabChange(option)}
                className={choiceTile(tab === option, unavailable)}
              >
                <span className="min-w-0">
                  <span className="text-foreground block text-sm font-medium">
                    {UNIVERSE_TAB_LABELS[option]}
                  </span>
                  <span className="text-text-2 mt-0.5 block text-xs leading-4">
                    {UNIVERSE_TAB_HINT[option]}
                  </span>
                  {unavailable && (
                    <span className="text-text-3 mt-1 block text-xs leading-4">
                      not available in signal mode
                    </span>
                  )}
                </span>
              </button>
            )
          })}
        </div>
      </div>
    </StratPanel>
  )

  const directionPanel = isSignal && (
    <StratPanel
      title="Direction filter"
      meta="Restricts which signals the engine accepts. Long-only ignores short_entry / short_exit signals; short-only ignores the long ones. Both accepts all four."
    >
      <div className={SEG_GROUP}>
        {(['both', 'long_only', 'short_only'] as StrategyDirection[]).map((option) => (
          <button
            key={option}
            type="button"
            onClick={() => setDirection(option)}
            className={segItem(direction === option)}
          >
            {STRATEGY_DIRECTION_LABELS[option]}
          </button>
        ))}
      </div>
    </StratPanel>
  )

  const timingsPanel = (
    <StratPanel
      title="Index and Timings"
      meta="Pick the underlying and (for intraday) entry/exit windows."
      contentClassName="flex flex-col gap-4"
    >
      <div className="grid grid-cols-1 gap-4 md:max-xl:grid-cols-2">
        <Field label="Strategy name" htmlFor="strategy-name">
          <Input
            id="strategy-name"
            value={name}
            onChange={(event) => setName(event.target.value)}
            placeholder="e.g. Iron condor weekly"
            maxLength={MAX_NAME_LENGTH}
            className={FIELD_TOUCH}
          />
        </Field>

        {isSignal ? (
          <Note tone="info" className="text-xs leading-4">
            Signal mode: each leg picks its own symbol below. The strategy row shows the first leg's
            symbol as its label.
          </Note>
        ) : (
          <div className="flex min-w-0 flex-col gap-1.5">
            <Label htmlFor="underlying" className={MICRO}>
              Underlying
            </Label>
            <div className="flex min-w-0 flex-col gap-2 sm:flex-row sm:items-center">
              <div className="min-w-0 flex-1">
                {closedUniverse ? (
                  <select
                    id="underlying"
                    value={underlying}
                    onChange={(event) => setUnderlying(event.target.value)}
                    className={SELECT_CLASS}
                  >
                    {seededUnderlyings.map((choice) => (
                      <option key={choice.symbol} value={choice.symbol}>
                        {choice.symbol}: {choice.name}
                      </option>
                    ))}
                  </select>
                ) : (
                  <UnderlyingSearchField
                    id="underlying"
                    value={underlying}
                    onChange={setUnderlying}
                    searchExchange={underlyingExchange}
                    placeholder={`Search ${seededUnderlyings[0]?.symbol ?? 'symbol'}…`}
                  />
                )}
              </div>
              {exchangeChoices.length > 1 && !closedUniverse ? (
                <div className="flex shrink-0 items-center gap-2">
                  <Label htmlFor="underlying-exchange" className="text-text-2 text-xs">
                    Exchange
                  </Label>
                  <select
                    id="underlying-exchange"
                    value={underlyingExchange}
                    onChange={(event) => setChosenExchange(event.target.value)}
                    className={cn(SELECT_CLASS, 'w-28 font-mono')}
                  >
                    {exchangeChoices.map((venue) => (
                      <option key={venue} value={venue}>
                        {venue}
                      </option>
                    ))}
                  </select>
                </div>
              ) : (
                <p className="text-text-2 shrink-0 text-xs">
                  Exchange: <span className="text-foreground font-mono">{underlyingExchange}</span>
                </p>
              )}
            </div>
          </div>
        )}
      </div>

      <div className="grid grid-cols-2 gap-4 md:max-xl:grid-cols-3">
        <Field label="Strategy type" className="col-span-2 md:max-xl:col-span-1">
          <div className={SEG_GROUP}>
            {(['intraday', 'positional'] as StrategyType[]).map((option) => (
              <button
                key={option}
                type="button"
                onClick={() => setStrategyType(option)}
                className={segItem(strategyType === option)}
              >
                {option}
              </button>
            ))}
          </div>
        </Field>

        {strategyType === 'intraday' && (
          <>
            <Field label="Entry time (IST)" htmlFor="entry-time">
              <Input
                id="entry-time"
                type="time"
                value={entryTime}
                onChange={(event) => setEntryTime(event.target.value)}
                className={cn('font-mono', FIELD_TOUCH)}
              />
            </Field>
            <Field label="Exit time (IST)" htmlFor="exit-time">
              <Input
                id="exit-time"
                type="time"
                value={exitTime}
                onChange={(event) => setExitTime(event.target.value)}
                className={cn('font-mono', FIELD_TOUCH)}
              />
            </Field>
          </>
        )}
      </div>

      <Note tone="info" as="p" className="text-xs leading-4">
        {strategyType === 'intraday'
          ? 'Intraday signals only execute after your entry time and auto-exit at exit time.'
          : 'Positional strategies activate on signal and exit automatically at contract expiry.'}
      </Note>

      <Field label="Product" htmlFor="product" className="md:max-xl:max-w-[calc((100%-2rem)/3)]">
        <select
          id="product"
          value={product}
          onChange={(event) => setProduct(event.target.value as Product)}
          className={SELECT_CLASS}
        >
          {allowedProducts.map((option) => (
            <option key={option} value={option}>
              {option}
            </option>
          ))}
        </select>
        <p className={HINT}>{productHintForLegs(legs, product)}</p>
      </Field>
    </StratPanel>
  )

  const legsPanel = (
    <StratPanel
      title="Leg Builder"
      meta={`Up to ${MAX_LEGS} legs. Add as many as you need; remove the rest.`}
      actions={
        <Button variant="outline" size={phone ? 'touch' : 'sm'} onClick={addLeg}>
          + Add leg
        </Button>
      }
      contentClassName="py-0 xl:py-0"
    >
      {isSignal && (
        <Note className="mt-3 text-xs leading-4 xl:mt-4">
          Each leg reacts to long_entry / long_exit / short_entry / short_exit webhooks instead of
          being entered with the rest at start. The direction filter above decides which of the four
          the strategy accepts at all; each leg's Side narrows that further.
        </Note>
      )}
      <div className="[&>section:last-child]:border-b-0">
        {legs.map((leg, index) =>
          isSignal ? (
            <SignalLegCard
              key={leg.id}
              leg={leg}
              tab={tab}
              index={index}
              onChange={(next) => updateLeg(index, next)}
              onRemove={() => removeLeg(index)}
              removable={legs.length > 1}
            />
          ) : (
            <LegCard
              key={leg.id}
              leg={leg}
              tab={tab}
              index={index}
              expiry={expiryStateFor(leg)}
              lotLimit={lotLimit}
              onChange={(next) => updateLeg(index, next)}
              onRemove={() => removeLeg(index)}
              onOpenStrikePicker={() => setStrikePickerLegIndex(index)}
              removable={legs.length > 1}
            />
          )
        )}
      </div>
    </StratPanel>
  )

  const overallPanel = (
    <StratPanel
      title="Overall Strategy Settings"
      meta="Strategy-level risk applied across all legs. Evaluated against total MTM (realized + unrealized)."
      contentClassName="flex flex-col gap-4"
    >
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-3">
        <Field label="Overall SL (₹ MTM)" htmlFor="overall-sl">
          <Input
            id="overall-sl"
            type="number"
            min={0}
            step={1}
            value={overallSl}
            onChange={(event) => setOverallSl(event.target.value)}
            placeholder="empty = off"
            className={cn('font-mono', FIELD_TOUCH)}
          />
          <p className={HINT}>Enter as positive: applied as a negative threshold.</p>
        </Field>
        <Field label="Overall Target (₹ MTM)" htmlFor="overall-target">
          <Input
            id="overall-target"
            type="number"
            min={0}
            step={1}
            value={overallTarget}
            onChange={(event) => setOverallTarget(event.target.value)}
            placeholder="empty = off"
            className={cn('font-mono', FIELD_TOUCH)}
          />
        </Field>
        <Field label="Daily loss limit (₹)" htmlFor="daily-loss-limit">
          <Input
            id="daily-loss-limit"
            type="number"
            min={0}
            step={1}
            value={dailyLossLimit}
            onChange={(event) => setDailyLossLimit(event.target.value)}
            placeholder="empty = off"
            className={cn('font-mono', FIELD_TOUCH)}
          />
          <p className={HINT}>Also entered as a positive amount.</p>
        </Field>
      </div>

      <div className="flex flex-col gap-2">
        <label className="text-foreground flex min-h-8 items-center gap-2 text-sm font-medium max-md:min-h-11">
          <input
            type="checkbox"
            checked={lockEnabled}
            onChange={(event) => setLockEnabled(event.target.checked)}
            className={CHECKBOX}
          />
          Enable Lock-Profit
        </label>
        {lockEnabled && (
          <div className="bg-raised border-line flex flex-col gap-3 rounded-md border p-3">
            <div className={cn(SEG_GROUP, 'bg-surface')}>
              {(['lock', 'lock_and_trail'] as LockProfitMode[]).map((mode) => (
                <button
                  key={mode}
                  type="button"
                  onClick={() => setLockMode(mode)}
                  className={segItem(lockMode === mode, lockMode === mode ? '!bg-raised' : '')}
                >
                  {mode === 'lock' ? 'Lock (static floor)' : 'Lock + Trail (rising floor)'}
                </button>
              ))}
            </div>
            <div
              className={cn(
                'grid gap-3 sm:grid-cols-2',
                lockMode === 'lock_and_trail' && 'sm:grid-cols-3'
              )}
            >
              <Field label="If profit reaches (₹)">
                <Input
                  type="number"
                  min={0}
                  value={lockProfitReaches}
                  onChange={(event) => setLockProfitReaches(event.target.value)}
                  className={cn('bg-surface font-mono', FIELD_TOUCH)}
                />
              </Field>
              <Field label="Lock floor (₹)">
                <Input
                  type="number"
                  min={0}
                  value={lockProfitFloor}
                  onChange={(event) => setLockProfitFloor(event.target.value)}
                  className={cn('bg-surface font-mono', FIELD_TOUCH)}
                />
              </Field>
              {lockMode === 'lock_and_trail' && (
                <Field label="Trail step (₹)">
                  <Input
                    type="number"
                    min={0}
                    value={lockTrailStep}
                    onChange={(event) => setLockTrailStep(event.target.value)}
                    className={cn('bg-surface font-mono', FIELD_TOUCH)}
                  />
                </Field>
              )}
            </div>
          </div>
        )}
      </div>

      <label className="flex min-h-8 items-start gap-2 text-sm max-md:min-h-11">
        <input
          type="checkbox"
          checked={trailToEntry}
          onChange={(event) => setTrailToEntry(event.target.checked)}
          className={cn(CHECKBOX, 'mt-0.5')}
        />
        <span>
          <span className="text-foreground block font-medium">Trail SL to entry price</span>
          <span className="text-text-2 block text-xs leading-4">
            When ANY leg's SL fires, every other open leg's SL moves to its entry.
          </span>
        </span>
      </label>
    </StratPanel>
  )

  const schedulerPanel = (
    <StratPanel
      title="Scheduler"
      meta="Optional cron-based start. Mon to Fri default. Times are interpreted in IST (Asia/Kolkata)."
      contentClassName="flex flex-col gap-4"
    >
      <label className="text-foreground flex min-h-8 items-center gap-2 text-sm max-md:min-h-11">
        <input
          type="checkbox"
          checked={schedulerEnabled}
          onChange={(event) => setSchedulerEnabled(event.target.checked)}
          className={CHECKBOX}
        />
        Enable scheduled start (Mon to Fri)
      </label>
      {schedulerEnabled && (
        <div className="grid grid-cols-2 gap-3">
          <Field label="Start time (IST)">
            <Input
              type="time"
              value={schedulerStart}
              onChange={(event) => setSchedulerStart(event.target.value)}
              className={cn('font-mono', FIELD_TOUCH)}
            />
          </Field>
          <Field label="Auto-stop time (IST)">
            <Input
              type="time"
              value={schedulerStop}
              onChange={(event) => setSchedulerStop(event.target.value)}
              className={cn('font-mono', FIELD_TOUCH)}
            />
          </Field>
          <p className={cn(HINT, 'col-span-2')}>
            Required: a scheduled start with nothing to stop it runs until the session ends.
          </p>
        </div>
      )}
      <p className={HINT}>
        The webhook token is generated automatically on save and shown to you once. Copy it into
        TradingView.
      </p>
    </StratPanel>
  )

  return (
    <div data-page-flush className="flex min-w-0 flex-col">
      <StratBand
        title={isEdit ? `Edit "${editing?.name}"` : 'New strategy'}
        description={
          isEdit
            ? 'Edits are committed immediately. The webhook token is preserved - rotate it from the Webhook tab if needed.'
            : 'Configure legs and risk. Sandbox-only until you explicitly enable live mode on the detail page.'
        }
      />

      <div className="grid min-w-0 xl:grid-cols-[400px_minmax(0,1fr)]">
        <div className={cn('flex min-w-0 flex-col xl:border-r xl:border-line', RULE)}>
          {kindPanel}
          {directionPanel}
          {timingsPanel}
          {wide && schedulerPanel}
        </div>
        <div className="flex min-w-0 flex-col">
          {legsPanel}
          {overallPanel}
          {!wide && schedulerPanel}
        </div>
      </div>

      {/* Pinned to the bottom of the screen, so Save never scrolls away from a long form. */}
      <div
        className={cn(
          'bg-surface sticky bottom-[calc(3.5rem+env(safe-area-inset-bottom))] z-10 mt-auto flex items-center justify-end gap-2 border-t border-line py-3 md:bottom-7 max-md:[&>*]:flex-1',
          RULE,
          INSET
        )}
      >
        <Button
          variant="outline"
          size={phone ? 'touch' : 'default'}
          onClick={() => navigate(isEdit ? `/strategy/${editing?.id}` : '/strategy')}
        >
          Cancel
        </Button>
        <Button size={phone ? 'touch' : 'default'} onClick={submit} disabled={submitting}>
          {submitting ? 'Saving…' : isEdit ? 'Save changes' : 'Save and Continue'}
        </Button>
      </div>

      {pickerLeg && strikePickerLegIndex !== null && (
        <StrikePickerDialog
          open
          onOpenChange={(open) => {
            if (!open) setStrikePickerLegIndex(null)
          }}
          underlying={underlying}
          underlyingExchange={underlyingExchange}
          expiryRank={pickerLeg.expiry ?? 'monthly'}
          resolvedExpiry={expiryStateFor(pickerLeg).date}
          optionType={pickerLeg.option_type ?? 'CE'}
          selectedStrike={pickerLeg.strike ?? null}
          onPick={(strike) => {
            updateLeg(strikePickerLegIndex, { ...pickerLeg, strike })
          }}
        />
      )}

      <TokenRevealDialog
        revealed={revealedToken}
        phone={phone}
        onContinue={(strategyId) => navigate(`/strategy/${strategyId}`)}
      />
    </div>
  )
}
