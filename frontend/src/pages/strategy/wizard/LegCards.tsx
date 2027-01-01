import type { ReactNode } from 'react'
import { useExpiryResolution, useLotSize } from '@/api/strategy_module'
import { Field } from '@/components/strategy-module/StrategyParts'
import {
  FIELD_TOUCH,
  HINT,
  MICRO,
  positionSegItem,
  RULE,
  SEG_GROUP,
  SELECT_CLASS,
  segItem,
} from '@/components/strategy-module/strategyLook'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { cn } from '@/lib/utils'
import {
  ATM_OFFSETS,
  batchQuantityLabelFor,
  defaultQtyMode,
  derivativeExchangeFor,
  EXPIRY_RANK_LABELS,
  type ExpiryRank,
  expiriesFor,
  isDerivativeExchange,
  isWholeLots,
  LEG_SIDE_LABELS,
  type Leg,
  type LegPosition,
  type LegSide,
  MAX_SIGNAL_LOTS,
  MAX_SIGNAL_QTY,
  maxBatchQuantityFor,
  maxQtyFor,
  type OptionType,
  type QtyMode,
  resolvedQuantity,
  type Segment,
  SIGNAL_LEG_EXCHANGES,
  signalSegmentsForTab,
  TAB_DEFAULT_EXCHANGE,
  TAB_SEGMENTS,
  type UniverseTab,
  withQtyMode,
} from '@/types/strategy_module'
import { UnderlyingSearchField } from './UnderlyingSearchField'

/** One leg on the builder's hairlines: its number, Remove, then its fields. */
function LegShell({
  index,
  removable,
  onRemove,
  children,
}: {
  index: number
  removable: boolean
  onRemove: () => void
  children: ReactNode
}) {
  return (
    <section className={cn('@container border-b border-line py-3 xl:py-4', RULE)}>
      <div className="flex min-h-8 items-center justify-between gap-2 pb-2">
        <div className="text-foreground text-sm font-semibold">Leg {index + 1}</div>
        {removable && (
          <Button size="sm" variant="ghost" className="max-md:h-11" onClick={onRemove}>
            Remove
          </Button>
        )}
      </div>
      <div className="flex flex-col gap-3">{children}</div>
    </section>
  )
}

/** The per-leg stop, target and trail, the same under both kinds of strategy. */
function LegRiskFields({
  leg,
  update,
}: {
  leg: Leg
  update: <K extends keyof Leg>(key: K, value: Leg[K]) => void
}) {
  const unit = (leg.risk_unit ?? 'points') === 'percent' ? '%' : 'pts'
  return (
    <>
      <div className="grid grid-cols-2 gap-3 @xl:grid-cols-5">
        <Field label="Risk measured in" className="col-span-2 @xl:col-span-1">
          <div className={SEG_GROUP}>
            {(['points', 'percent'] as const).map((riskUnit) => (
              <button
                key={riskUnit}
                type="button"
                onClick={() => update('risk_unit', riskUnit)}
                className={segItem((leg.risk_unit ?? 'points') === riskUnit, 'text-xs')}
              >
                {riskUnit === 'points' ? 'Points' : '% of entry'}
              </button>
            ))}
          </div>
        </Field>
        <Field label={`Stop Loss (${unit})`}>
          <Input
            type="number"
            step={0.01}
            min={0}
            max={unit === '%' ? 100 : undefined}
            value={leg.sl_pts ?? ''}
            placeholder="0 = off"
            onChange={(event) =>
              update('sl_pts', event.target.value === '' ? null : Number(event.target.value))
            }
            className={cn('font-mono', FIELD_TOUCH)}
          />
        </Field>
        <Field label={`Target (${unit})`}>
          <Input
            type="number"
            step={0.01}
            min={0}
            max={unit === '%' ? 100 : undefined}
            value={leg.target_pts ?? ''}
            placeholder="0 = off"
            onChange={(event) =>
              update('target_pts', event.target.value === '' ? null : Number(event.target.value))
            }
            className={cn('font-mono', FIELD_TOUCH)}
          />
        </Field>
        <Field label={`Trail SL: X (${unit})`}>
          <Input
            type="number"
            step={0.01}
            min={0}
            value={leg.trail?.x ?? 0}
            onChange={(event) =>
              update('trail', { x: Number(event.target.value || 0), y: leg.trail?.y ?? 0 })
            }
            className={cn('font-mono', FIELD_TOUCH)}
          />
        </Field>
        <Field label="Trail SL: Y (step)">
          <Input
            type="number"
            step={0.01}
            min={0}
            value={leg.trail?.y ?? 0}
            onChange={(event) =>
              update('trail', { x: leg.trail?.x ?? 0, y: Number(event.target.value || 0) })
            }
            className={cn('font-mono', FIELD_TOUCH)}
          />
        </Field>
      </div>
      <p className={HINT}>
        {(leg.risk_unit ?? 'points') === 'percent'
          ? 'Stop, target and trail are a percentage of the entry price.'
          : 'Stop, target and trail are absolute point distances.'}{' '}
        Advance the stop by Y points for every X points the leg moves in your favour. Both halves
        are required together. Leave both at 0 for a leg with no trailing stop.
      </p>
    </>
  )
}

// ---------------------------------------------------------------------------
// Batch leg
// ---------------------------------------------------------------------------

/** What a leg's expiry rank resolved to, for the line under the rank picker. */
export interface LegExpiryState {
  date: string | null
  isLoading: boolean
  error: string | null
}

interface LegCardProps {
  leg: Leg
  tab: UniverseTab
  index: number
  expiry: LegExpiryState
  onChange: (next: Leg) => void
  onRemove: () => void
  onOpenStrikePicker: () => void
  removable: boolean
}

export function LegCard({
  leg,
  tab,
  index,
  expiry,
  onChange,
  onRemove,
  onOpenStrikePicker,
  removable,
}: LegCardProps) {
  const segments = TAB_SEGMENTS[tab]
  const expiries = expiriesFor(tab, leg.segment)

  const update = <K extends keyof Leg>(key: K, value: Leg[K]) => {
    onChange({ ...leg, [key]: value })
  }

  return (
    <LegShell index={index} removable={removable} onRemove={onRemove}>
      {/* From a 760 leg column (the 1024 and 1440 screens) the instrument is
          one line; below it four across, then two. Option Type and Strike
          mode take a whole phone row and Strike mode two of the four, so its
          two choices are never cut off; the cells keep their order. */}
      <div className="grid grid-cols-2 gap-3 @xl:grid-cols-4 @[47.5rem]:grid-cols-[5.5rem_9rem_3.5rem_4.5rem_5rem_11.5rem_minmax(5.5rem,1fr)] @[47.5rem]:gap-x-2">
        <Field label="Segment">
          <select
            value={leg.segment}
            onChange={(event) => {
              const segment = event.target.value as Segment
              // Resolve the new strike mode first: the offset and strike
              // defaults have to be evaluated against it, not against the
              // value the leg is leaving, or a round trip through a futures
              // segment comes back with a mode and no value to go with it.
              const strikeMode = segment === 'options' ? (leg.strike_mode ?? 'atm') : null
              onChange({
                ...leg,
                segment,
                expiry: segment === 'cash' ? null : (expiriesFor(tab, segment)[0] ?? 'monthly'),
                option_type: segment === 'options' ? (leg.option_type ?? 'CE') : null,
                strike_mode: strikeMode,
                atm_offset: strikeMode === 'atm' ? (leg.atm_offset ?? 'ATM') : null,
                strike: strikeMode === 'strike' ? (leg.strike ?? null) : null,
                premium: strikeMode === 'premium' ? (leg.premium ?? null) : null,
                premium_comparison:
                  strikeMode === 'premium' ? (leg.premium_comparison ?? 'closest') : null,
                premium_strike_filter:
                  strikeMode === 'premium' ? (leg.premium_strike_filter ?? 'none') : null,
              })
            }}
            className={SELECT_CLASS}
          >
            {segments.map((segment) => (
              <option key={segment} value={segment}>
                {segment}
              </option>
            ))}
          </select>
        </Field>

        {leg.segment !== 'cash' && (
          <Field label="Expiry">
            <select
              value={leg.expiry ?? expiries[0]}
              onChange={(event) => update('expiry', event.target.value as ExpiryRank)}
              className={SELECT_CLASS}
            >
              {expiries.map((rank) => (
                <option key={rank} value={rank}>
                  {EXPIRY_RANK_LABELS[rank]}
                </option>
              ))}
            </select>
            {/* The rank is what is stored, because that is what survives a
                roll. The date is what the operator can check. */}
            {expiry.isLoading ? (
              <p className={HINT}>resolving…</p>
            ) : expiry.error ? (
              <p className={cn(HINT, 'text-loss')} title={expiry.error}>
                could not resolve
              </p>
            ) : expiry.date ? (
              <p className={cn(HINT, 'font-mono')}>{expiry.date}</p>
            ) : (
              <p className={cn(HINT, 'text-warning')}>not listed</p>
            )}
          </Field>
        )}

        <Field label={batchQuantityLabelFor(leg.segment)}>
          <Input
            type="number"
            min={1}
            max={maxBatchQuantityFor(leg.segment)}
            value={leg.lots ?? 1}
            onChange={(event) =>
              update(
                'lots',
                Math.min(
                  maxBatchQuantityFor(leg.segment),
                  Math.max(1, Number.parseInt(event.target.value || '1', 10))
                )
              )
            }
            className={cn('font-mono', FIELD_TOUCH)}
          />
          {leg.segment === 'cash' && <p className={HINT}>Shares, sent as-is.</p>}
        </Field>

        <Field label="Position">
          <div className={SEG_GROUP}>
            {(['B', 'S'] as LegPosition[]).map((position) => (
              <button
                key={position}
                type="button"
                onClick={() => update('position', position)}
                className={positionSegItem(position, leg.position === position)}
              >
                {position}
              </button>
            ))}
          </div>
        </Field>

        {leg.segment === 'options' && (
          <>
            <Field label="Option Type" className="col-span-2 @xl:col-span-1">
              <div className={SEG_GROUP}>
                {(['CE', 'PE'] as OptionType[]).map((optionType) => (
                  <button
                    key={optionType}
                    type="button"
                    onClick={() => update('option_type', optionType)}
                    className={segItem(leg.option_type === optionType)}
                  >
                    {optionType}
                  </button>
                ))}
              </div>
            </Field>

            <Field label="Strike mode" className="col-span-2 @[47.5rem]:col-span-1">
              <select
                value={leg.strike_mode ?? 'atm'}
                onChange={(event) => {
                  const mode = event.target.value as NonNullable<typeof leg.strike_mode>
                  onChange({
                    ...leg,
                    strike_mode: mode,
                    atm_offset: mode === 'atm' ? (leg.atm_offset ?? 'ATM') : null,
                    strike: mode === 'strike' ? (leg.strike ?? null) : null,
                    premium: mode === 'premium' ? (leg.premium ?? null) : null,
                    premium_comparison:
                      mode === 'premium' ? (leg.premium_comparison ?? 'closest') : null,
                    premium_strike_filter:
                      mode === 'premium' ? (leg.premium_strike_filter ?? 'none') : null,
                  })
                }}
                className={SELECT_CLASS}
              >
                <option value="atm">ATM-relative</option>
                <option value="strike">Direct strike</option>
                <option value="premium">By premium</option>
              </select>
            </Field>

            {leg.strike_mode === 'atm' ? (
              <Field label="Strike offset">
                <select
                  value={leg.atm_offset ?? 'ATM'}
                  onChange={(event) => update('atm_offset', event.target.value)}
                  className={cn(SELECT_CLASS, 'font-mono')}
                >
                  {ATM_OFFSETS.map((offset) => (
                    <option key={offset} value={offset}>
                      {offset}
                    </option>
                  ))}
                </select>
              </Field>
            ) : leg.strike_mode === 'strike' ? (
              <Field label="Strike value" className="col-span-2 @xl:col-span-1">
                <div className="flex flex-wrap gap-2">
                  <Input
                    type="number"
                    step={0.01}
                    value={leg.strike ?? ''}
                    placeholder="Pick from list →"
                    readOnly
                    className={cn('w-auto min-w-24 flex-1 font-mono', FIELD_TOUCH)}
                  />
                  <Button
                    type="button"
                    variant="outline"
                    className="shrink-0 max-md:h-11"
                    onClick={onOpenStrikePicker}
                  >
                    Pick strike
                  </Button>
                </div>
                <p className={HINT}>
                  Filtered by underlying + resolved expiry rank ({leg.expiry}).
                </p>
              </Field>
            ) : (
              <div className="grid gap-3 sm:col-span-2 sm:grid-cols-3">
                <div className="space-y-1.5">
                  <Label className="text-xs uppercase">Premium value</Label>
                  <Input
                    type="number"
                    min={0.01}
                    step={0.05}
                    value={leg.premium ?? ''}
                    onChange={(event) =>
                      update(
                        'premium',
                        event.target.value === '' ? null : Number(event.target.value)
                      )
                    }
                    className="h-9 font-mono"
                    placeholder="e.g. 100"
                  />
                </div>
                <div className="space-y-1.5">
                  <Label className="text-xs uppercase">Premium match</Label>
                  <select
                    value={leg.premium_comparison ?? 'closest'}
                    onChange={(event) =>
                      update(
                        'premium_comparison',
                        event.target.value as NonNullable<typeof leg.premium_comparison>
                      )
                    }
                    className={SELECT_CLASS}
                  >
                    <option value="closest">Closest to</option>
                    <option value="higher">Higher than</option>
                    <option value="lower">Lower than</option>
                  </select>
                </div>
                <div className="space-y-1.5">
                  <Label className="text-xs uppercase">Strike selection</Label>
                  <select
                    value={leg.premium_strike_filter ?? 'none'}
                    onChange={(event) =>
                      update(
                        'premium_strike_filter',
                        event.target.value as NonNullable<typeof leg.premium_strike_filter>
                      )
                    }
                    className={SELECT_CLASS}
                  >
                    <option value="none">All strikes</option>
                    <option value="liquid">Liquid multiples</option>
                  </select>
                </div>
                <p className="text-xs text-muted-foreground sm:col-span-3">
                  Scans the selected expiry's live option chain. Liquid multiples restricts NIFTY to
                  100-point and BANKNIFTY to 500-point strikes.
                </p>
              </div>
            )}
          </>
        )}
      </div>

      <LegRiskFields leg={leg} update={update} />
    </LegShell>
  )
}

// ---------------------------------------------------------------------------
// Signal leg
// ---------------------------------------------------------------------------

interface SignalLegCardProps {
  leg: Leg
  tab: UniverseTab
  index: number
  onChange: (next: Leg) => void
  onRemove: () => void
  removable: boolean
}

/**
 * One signal-mode leg.
 *
 * A different shape from a batch leg, not a superset: it names its own
 * instrument and its own absolute quantity, and carries no option fields at
 * all. The validator refuses the batch fields here and the signal fields
 * there, so the two cards stay separate rather than one form hiding half of
 * itself.
 */
export function SignalLegCard({
  leg,
  tab,
  index,
  onChange,
  onRemove,
  removable,
}: SignalLegCardProps) {
  const cashVenue = TAB_DEFAULT_EXCHANGE[tab]
  const derivativeVenue = derivativeExchangeFor(cashVenue)
  const venueFor = (segment: Segment) => (segment === 'futures' ? derivativeVenue : cashVenue)

  // A futures leg still names its contract by rank, so the same resolution the
  // batch card does applies - keyed on this leg's own symbol, because in
  // signal mode there is no single strategy-level underlying to key on.
  const expiry = useExpiryResolution(
    leg.symbol ?? '',
    leg.exchange || venueFor(leg.segment),
    'futures',
    leg.segment === 'futures' && Boolean(leg.symbol?.trim())
  )
  const resolvedExpiry = leg.expiry ? expiry.resolve(leg.expiry) : null

  const update = <K extends keyof Leg>(key: K, value: Leg[K]) => {
    onChange({ ...leg, [key]: value })
  }

  // The leg's own exchange decides whether it is counted in lots, because that
  // is what the validator checks - not the segment, and not the tab.
  const venue = leg.exchange || venueFor(leg.segment)
  const derivative = isDerivativeExchange(venue)
  const qtyMode: QtyMode = derivative ? (leg.qty_mode ?? defaultQtyMode(venue)) : 'units'
  const qty = leg.qty ?? 1

  const lot = useLotSize(leg.symbol, venue, derivative && Boolean(leg.symbol?.trim()))
  const sent = resolvedQuantity(qty, qtyMode, lot.lotSize)
  const partLot = qtyMode === 'units' && derivative && !isWholeLots(qty, lot.lotSize)

  const quantityLabel =
    qtyMode === 'lots' ? 'Lots' : derivative ? 'Quantity (units)' : 'Quantity (shares)'

  // The spinner should move by a tradeable amount. In units mode on a
  // derivative that is one lot, so 500 goes to 1000 rather than to 501, which
  // is not a quantity the exchange accepts. Typing is untouched: an arbitrary
  // number is still allowed, and a part lot is still flagged below and refused
  // by the server. Shares and lot counts both step by one.
  const qtyStep = qtyMode === 'units' && derivative && lot.lotSize ? lot.lotSize : 1

  const setQtyMode = (mode: QtyMode) => {
    // The lot size the card has already resolved, so the toggle converts
    // rather than reinterpreting: one lot of RELIANCE becomes 500 shares.
    if (mode !== qtyMode) onChange(withQtyMode(leg, mode, lot.lotSize))
  }

  return (
    <LegShell index={index} removable={removable} onRemove={onRemove}>
      <div className="grid grid-cols-1 gap-3 @xl:grid-cols-2">
        <Field label="Symbol">
          <UnderlyingSearchField
            value={leg.symbol ?? ''}
            onChange={(symbol) => {
              // Picking a symbol fills the venue in, but never overwrites
              // one the user has already set by hand.
              const nextVenue = leg.exchange || venueFor(leg.segment)
              onChange({
                ...leg,
                symbol,
                exchange: nextVenue,
                qty_mode: leg.qty_mode ?? defaultQtyMode(nextVenue),
              })
            }}
            searchExchange={leg.segment === 'futures' ? derivativeVenue : cashVenue}
            placeholder={leg.segment === 'cash' ? 'e.g. RELIANCE' : 'e.g. CRUDEOIL'}
          />
        </Field>

        <Field label="Exchange">
          <select
            value={leg.exchange || venueFor(leg.segment)}
            onChange={(event) => {
              const nextVenue = event.target.value.toUpperCase()
              // The segment follows the venue rather than being left to
              // contradict it. A leg marked cash on NFO validated and the
              // segment was then ignored, so the leg traded whatever the
              // symbol happened to be.
              const nextSegment: Segment = isDerivativeExchange(nextVenue) ? 'futures' : 'cash'
              onChange({
                ...leg,
                exchange: nextVenue,
                segment: nextSegment,
                expiry: nextSegment === 'futures' ? (leg.expiry ?? 'monthly') : null,
                // Lots on a cash venue is refused outright, so moving to one
                // moves the leg to units rather than leaving it unsavable.
                qty_mode: defaultQtyMode(nextVenue),
              })
            }}
            className={cn(SELECT_CLASS, 'font-mono')}
          >
            {SIGNAL_LEG_EXCHANGES.map((venue) => (
              <option key={venue} value={venue}>
                {venue}
              </option>
            ))}
          </select>
        </Field>
      </div>

      <div className="grid grid-cols-2 gap-3 @xl:grid-cols-4">
        <Field label="Segment">
          <select
            value={leg.segment}
            onChange={(event) => {
              const segment = event.target.value as Segment
              const wasDefaultVenue = !leg.exchange || leg.exchange === venueFor(leg.segment)
              const nextVenue = wasDefaultVenue ? venueFor(segment) : (leg.exchange as string)
              onChange({
                ...leg,
                segment,
                // Refused outright on a cash leg, so it is cleared here
                // rather than left for the payload to strip.
                expiry: segment === 'futures' ? (leg.expiry ?? 'monthly') : null,
                exchange: nextVenue,
                qty_mode: defaultQtyMode(nextVenue),
              })
            }}
            className={SELECT_CLASS}
          >
            {signalSegmentsForTab(tab).map((segment) => (
              <option key={segment} value={segment}>
                {segment}
              </option>
            ))}
          </select>
        </Field>

        {leg.segment === 'futures' && (
          <Field label="Expiry">
            <select
              value={leg.expiry ?? 'monthly'}
              onChange={(event) => update('expiry', event.target.value as ExpiryRank)}
              className={SELECT_CLASS}
            >
              {expiriesFor(tab, 'futures').map((rank) => (
                <option key={rank} value={rank}>
                  {EXPIRY_RANK_LABELS[rank]}
                </option>
              ))}
            </select>
            {!leg.symbol?.trim() ? (
              <p className={HINT}>pick a symbol first</p>
            ) : expiry.isLoading ? (
              <p className={HINT}>resolving…</p>
            ) : expiry.error ? (
              <p className={cn(HINT, 'text-loss')} title={expiry.error}>
                could not resolve
              </p>
            ) : resolvedExpiry ? (
              <p className={cn(HINT, 'font-mono')}>{resolvedExpiry}</p>
            ) : (
              <p className={cn(HINT, 'text-warning')}>not listed</p>
            )}
          </Field>
        )}

        <Field label="Side">
          <select
            value={leg.side ?? 'both'}
            onChange={(event) => update('side', event.target.value as LegSide)}
            className={SELECT_CLASS}
          >
            {(['long', 'short', 'both'] as LegSide[]).map((side) => (
              <option key={side} value={side}>
                {LEG_SIDE_LABELS[side]}
              </option>
            ))}
          </select>
          {/* The single most confusable thing in this feature. */}
          <p className={HINT}>
            Which signals this leg accepts, not the side it is held. Both takes all four actions;
            whichever signal opens the leg decides whether it is long or short.
          </p>
        </Field>

        <div className="flex min-w-0 flex-col gap-1.5">
          <div className="flex items-center justify-between gap-2">
            <Label className={MICRO}>{quantityLabel}</Label>
            <div className="border-line bg-raised flex h-5 gap-px rounded-sm border p-px max-md:h-11">
              {(['lots', 'units'] as QtyMode[]).map((mode) => (
                <button
                  key={mode}
                  type="button"
                  disabled={mode === 'lots' && !derivative}
                  onClick={() => setQtyMode(mode)}
                  title={
                    mode === 'lots' && !derivative
                      ? `${venue} has no lot size to multiply by, so cash is counted in shares.`
                      : undefined
                  }
                  className={cn(
                    'rounded-[3px] px-1.5 text-xs leading-none font-medium uppercase transition-colors max-md:min-w-11 max-md:px-3 focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-ring',
                    qtyMode === mode
                      ? 'bg-surface text-foreground shadow-[0_0_0_1px_var(--color-line)]'
                      : 'text-text-2 hover:text-foreground',
                    mode === 'lots' && !derivative && 'cursor-not-allowed opacity-40'
                  )}
                >
                  {/* On a derivative "units" is contracts. On cash it is
                      shares, which is the word the instrument actually uses. */}
                  {mode === 'units' && !derivative ? 'shares' : mode}
                </button>
              ))}
            </div>
          </div>
          <Input
            type="number"
            min={qtyStep}
            max={qtyMode === 'lots' ? MAX_SIGNAL_LOTS : MAX_SIGNAL_QTY}
            step={qtyStep}
            value={qty}
            onChange={(event) =>
              update(
                'qty',
                Math.min(
                  maxQtyFor(qtyMode),
                  Math.max(1, Number.parseInt(event.target.value || '1', 10) || 1)
                )
              )
            }
            className={cn('font-mono', FIELD_TOUCH, partLot && 'border-warning')}
          />
          {qtyMode === 'lots' ? (
            lot.isLoading ? (
              <p className={HINT}>reading lot size…</p>
            ) : sent != null ? (
              <p className={HINT}>
                <span className="font-mono">
                  {qty} {qty === 1 ? 'lot' : 'lots'} = {sent}
                </span>{' '}
                (lot size {lot.lotSize}). The lot count is what is stored - lot sizes get revised,
                and a saved quantity would silently become a different number of lots.
              </p>
            ) : (
              <p className={cn(HINT, 'text-warning')}>
                {leg.symbol?.trim()
                  ? 'Lot size unknown, so the quantity cannot be shown. The master contract may not be downloaded; the engine resolves it at entry.'
                  : 'Pick a symbol to see what this sends.'}
              </p>
            )
          ) : partLot ? (
            <p className={cn(HINT, 'text-warning')}>
              <span className="font-mono">{qty}</span> is not a whole number of lots
              {lot.lotSize ? ` (lot size ${lot.lotSize})` : ''}. The broker refuses a part lot.
            </p>
          ) : derivative && sent != null && lot.lotSize ? (
            <p className={HINT}>
              <span className="font-mono">
                {sent} = {sent / lot.lotSize} {sent / lot.lotSize === 1 ? 'lot' : 'lots'}
              </span>{' '}
              (lot size {lot.lotSize}), sent as-is.
            </p>
          ) : (
            <p className={HINT}>{derivative ? 'Units, sent as-is.' : 'Shares, sent as-is.'}</p>
          )}
        </div>
      </div>

      <LegRiskFields leg={leg} update={update} />
    </LegShell>
  )
}
