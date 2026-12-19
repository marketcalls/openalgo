import { Pencil, RotateCw, Save, Send, Trash2 } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { Checkbox } from '@/components/ui/checkbox'
import { type KeyValueItem, KeyValueList } from '@/components/ui/key-value-list'
import { useMediaQuery } from '@/hooks/useMediaQuery'
import { BELOW_XL_QUERY, LG_UP_QUERY } from '@/lib/breakpoints'
import { isLegClosed, isLegExecutable, type StrategyLeg, strikeMoneyness } from '@/lib/strategyMath'
import { formatIndian } from '@/lib/trading/format'
import { cn } from '@/lib/utils'
import { aggregatePositionGreeks, type LegGreeks } from './GreeksTab'
import { MICRO_LABEL, moneynessTagClass, RULE, sideChipClass } from './tags'

/** 1024 to 1279. */
const TABLET_LANDSCAPE = `${LG_UP_QUERY} and ${BELOW_XL_QUERY}`

export interface PositionsPanelProps {
  legs: StrategyLeg[]
  onToggleLeg: (id: string) => void
  onToggleSide: (id: string) => void
  onEditLeg: (id: string) => void
  onRemoveLeg: (id: string) => void
  onToggleAll: (active: boolean) => void
  onReset: () => void

  probOfProfit: number | null
  maxProfit: number
  maxLoss: number
  breakevens: number[]
  totalPnl: number
  netCredit: number
  estPremium: number
  /** Broker-computed margin requirement. undefined while loading / unavailable. */
  marginRequired?: number | null
  isMarginLoading?: boolean
  /**
   * Whether the broker supports the /margin endpoint. `false` hides the row
   * entirely so we don't show a dash for a feature the broker can't provide.
   */
  marginSupported?: boolean | null
  /** ATM strike from the live chain — used to compute per-leg moneyness. */
  atmStrike?: number | null
  /** Common strike increment (e.g. 50 for NIFTY) — drives moneyness step count. */
  strikeStep?: number
  /**
   * Per-leg Greeks. When given, the panel repeats the Greeks tab's four
   * positional totals beside the payoff, so payoff and Greeks read together.
   */
  greeksByLeg?: Record<string, LegGreeks>

  /** Opens the Save Strategy dialog. Button hidden if omitted. */
  onSaveStrategy?: () => void
  /** Opens the Execute Basket dialog. Button hidden if omitted. */
  onExecute?: () => void
  /** True when editing an existing saved strategy (changes Save label to Update). */
  isUpdating?: boolean
  /** True when no broker session — disables Execute. */
  executeDisabled?: boolean
  formatCurrency: (value: number) => string
}

function formatPct(v: number): string {
  if (!Number.isFinite(v)) return '--'
  return `${v.toFixed(2)}%`
}

export function PositionsPanel({
  legs,
  onToggleLeg,
  onToggleSide,
  onEditLeg,
  onRemoveLeg,
  onToggleAll,
  onReset,
  probOfProfit,
  maxProfit,
  maxLoss,
  breakevens,
  totalPnl,
  netCredit,
  estPremium,
  marginRequired,
  isMarginLoading,
  marginSupported,
  atmStrike = null,
  strikeStep = 0,
  greeksByLeg,
  onSaveStrategy,
  onExecute,
  isUpdating = false,
  executeDisabled = false,
  formatCurrency,
}: PositionsPanelProps) {
  const allSelected = legs.length > 0 && legs.every((l) => l.active)
  const activeCount = legs.filter((l) => l.active).length
  const executableCount = legs.filter(isLegExecutable).length
  // Tablet landscape, where this panel is the left column and has to show the
  // legs, Greeks, metrics and breakevens above the actions in one screen.
  const tablet = useMediaQuery(TABLET_LANDSCAPE)

  // Risk / Reward — meaningful only when both ends are finite and on opposite
  // sides of zero. Unlimited strategies have no defined ratio.
  const riskReward =
    Number.isFinite(maxProfit) && Number.isFinite(maxLoss) && maxProfit > 0 && maxLoss < 0
      ? `1 : ${(Math.abs(maxProfit) / Math.abs(maxLoss)).toFixed(2)}`
      : 'NA'

  const positional = greeksByLeg ? aggregatePositionGreeks(legs, greeksByLeg) : null
  const greekItems: KeyValueItem[] = positional
    ? [
        { label: 'Delta', value: formatIndian(positional.delta, 2) },
        { label: 'Theta', value: formatIndian(positional.theta, 2) },
        { label: 'Gamma', value: formatIndian(positional.gamma, 6) },
        { label: 'Vega', value: formatIndian(positional.vega, 2) },
      ]
    : []

  const metricItems: KeyValueItem[] = [
    {
      label: 'Max Profit',
      value: Number.isFinite(maxProfit)
        ? formatCurrency(maxProfit)
        : Math.abs(maxProfit) === Infinity
          ? 'Unlimited'
          : '--',
      tone: 'profit',
    },
    {
      label: 'Max Loss',
      value: Number.isFinite(maxLoss)
        ? formatCurrency(maxLoss)
        : Math.abs(maxLoss) === Infinity
          ? 'Unlimited'
          : '--',
      tone: 'loss',
    },
    {
      label: 'Prob. of Profit',
      value: probOfProfit === null ? '--' : formatPct(probOfProfit * 100),
    },
    { label: 'Risk : Reward', value: riskReward },
    {
      label: 'Total P&L',
      value: formatCurrency(totalPnl),
      tone: totalPnl > 0 ? 'profit' : totalPnl < 0 ? 'loss' : 'neutral',
    },
    {
      label: 'Net Credit',
      value: formatCurrency(netCredit),
      tone: netCredit > 0 ? 'profit' : netCredit < 0 ? 'loss' : 'neutral',
    },
    { label: 'Est. Premium', value: formatCurrency(Math.abs(estPremium)) },
  ]
  if (marginSupported === true) {
    metricItems.push({
      label: 'Margin Req.',
      value: isMarginLoading
        ? 'Calculating…'
        : marginRequired !== null && marginRequired !== undefined
          ? formatCurrency(marginRequired)
          : '--',
      mono: !isMarginLoading,
    })
  }

  return (
    <div className="flex min-w-0 flex-col bg-surface lg:h-full lg:min-h-0">
      {/* Header: title and count. On tablet landscape the switch above already
          names the panel, so the title stays for assistive technology only and
          Select all leads, as the tablet board draws it. */}
      <div className="flex h-10 shrink-0 items-baseline gap-2 px-4 pt-2.5 lg:max-xl:sr-only">
        <h3 className="text-sm leading-5 font-semibold text-foreground">Positions</h3>
        <p className="min-w-0 text-xs text-text-3">
          {legs.length > 0 ? `${activeCount}/${legs.length} active` : 'No legs added yet'}
        </p>
      </div>

      {/* Select all, then Reset: one row, so the order read is the order drawn
          at every width. Checked legs count in payoff, Greeks and P&L; unchecked
          legs are excluded. */}
      <div className={cn('flex h-8 shrink-0 items-center gap-2.5 border-b px-4 max-md:h-11', RULE)}>
        {legs.length > 0 && (
          <>
            <Checkbox
              checked={allSelected ? true : activeCount > 0 ? 'indeterminate' : false}
              onCheckedChange={() => onToggleAll(!allSelected)}
              title={allSelected ? 'Exclude all legs' : 'Include all legs'}
            />
            <label className="text-sm text-foreground">Select all</label>
            <span className="rounded-sm bg-raised px-1 font-mono text-[11px] leading-4 text-text-2 tabular-nums">
              {activeCount}/{legs.length}
            </span>
          </>
        )}
        <Button
          variant="ghost"
          size="xs"
          onClick={onReset}
          disabled={legs.length === 0}
          className="ml-auto max-md:h-11"
        >
          <RotateCw className="size-3.5" />
          Reset
        </Button>
      </div>

      <div className="flex min-w-0 flex-col lg:min-h-0 lg:flex-1 lg:overflow-y-auto">
        {/* Legs list */}
        {legs.length === 0 ? (
          <div className="flex flex-col items-center justify-center gap-1 px-4 py-8 text-center">
            <p className="text-sm text-text-2">No legs yet</p>
            <p className="text-xs text-text-3">Pick a template or add manually</p>
          </div>
        ) : (
          <ul className={cn('shrink-0 border-b', RULE)}>
            {legs.map((leg, idx) => {
              const isClosed = isLegClosed(leg)
              const sign = leg.side === 'BUY' ? 1 : -1
              const qty = leg.lots * leg.lotSize
              const realisedPnl = isClosed ? sign * ((leg.exitPrice ?? 0) - leg.price) * qty : 0
              const descriptor =
                leg.segment === 'OPTION' && leg.strike !== undefined && leg.optionType
                  ? `${leg.strike}${leg.optionType}`
                  : 'FUT'
              const m = strikeMoneyness(leg.strike, atmStrike, strikeStep, leg.optionType)
              return (
                <li
                  key={leg.id}
                  className={cn(
                    'flex min-h-14 items-center gap-2 border-b px-4 py-1.5 transition-colors last:border-b-0 hover:bg-raised md:min-h-11',
                    RULE,
                    !leg.active && !isClosed && 'bg-raised/60'
                  )}
                >
                  <span className="w-3.5 shrink-0 text-center font-mono text-xs text-text-3 tabular-nums">
                    {idx + 1}
                  </span>
                  <Checkbox
                    checked={leg.active}
                    onCheckedChange={() => !isClosed && onToggleLeg(leg.id)}
                    disabled={isClosed}
                    title={
                      isClosed
                        ? 'Closed position'
                        : leg.active
                          ? 'Included in analysis: click to exclude'
                          : 'Excluded from analysis: click to include'
                    }
                    aria-label={leg.active ? 'Exclude leg' : 'Include leg'}
                  />
                  <button
                    type="button"
                    onClick={() => !isClosed && onToggleSide(leg.id)}
                    disabled={isClosed}
                    title={
                      isClosed
                        ? 'Closed position'
                        : `${leg.side === 'BUY' ? 'Buy' : 'Sell'}: click to flip to ${leg.side === 'BUY' ? 'Sell' : 'Buy'}`
                    }
                    aria-label={leg.side === 'BUY' ? 'Buy' : 'Sell'}
                    className={cn(
                      'size-6 transition-opacity outline-none focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring',
                      isClosed
                        ? 'inline-flex shrink-0 cursor-not-allowed items-center justify-center rounded-sm bg-raised font-mono text-[11px] text-text-3'
                        : cn(sideChipClass(leg.side), 'cursor-pointer hover:opacity-88')
                    )}
                  >
                    {leg.side === 'BUY' ? 'B' : 'S'}
                  </button>

                  <div className="min-w-0 flex-1">
                    <div
                      className={cn(
                        'flex flex-wrap items-center gap-x-1.5 font-mono text-sm leading-5 font-medium text-foreground [overflow-wrap:anywhere]',
                        (isClosed || !leg.active) && 'text-text-3 line-through'
                      )}
                    >
                      <span className="tabular-nums">{leg.lots}×</span>
                      <span>{descriptor}</span>
                    </div>
                    <div className="flex flex-wrap items-center gap-x-1.5 font-mono text-xs leading-4 text-text-3 tabular-nums">
                      <span>{leg.expiry}</span>
                      {m && (
                        <span
                          className={moneynessTagClass(m.kind)}
                          title={
                            m.kind === 'ATM'
                              ? 'At the Money'
                              : m.kind === 'ITM'
                                ? `In the Money · ${Math.abs(m.steps)} ${Math.abs(m.steps) === 1 ? 'strike' : 'strikes'} from ATM`
                                : `Out of the Money · ${Math.abs(m.steps)} ${Math.abs(m.steps) === 1 ? 'strike' : 'strikes'} from ATM`
                          }
                        >
                          {m.label}
                        </span>
                      )}
                    </div>
                  </div>

                  {/* Price, or the realised P&L of a closed leg */}
                  {isClosed ? (
                    <span
                      className={cn(
                        'shrink-0 font-mono text-xs tabular-nums',
                        realisedPnl > 0
                          ? 'text-profit'
                          : realisedPnl < 0
                            ? 'text-loss'
                            : 'text-foreground'
                      )}
                      title={`Entry ${formatCurrency(leg.price)} → Exit ${formatCurrency(leg.exitPrice ?? 0)}`}
                    >
                      {formatCurrency(realisedPnl)}
                    </span>
                  ) : (
                    <span
                      className="shrink-0 font-mono text-xs text-text-2 tabular-nums"
                      title={
                        leg.marketPrice !== undefined
                          ? `Current mark ${formatCurrency(leg.marketPrice)}`
                          : undefined
                      }
                    >
                      {formatCurrency(leg.price)}
                    </span>
                  )}

                  {/* Always visible, so touch can reach them. */}
                  <div className="flex shrink-0 items-center">
                    <Button
                      variant="ghost"
                      size="icon-xs"
                      className="max-md:size-11"
                      onClick={() => onEditLeg(leg.id)}
                      aria-label="Edit position"
                    >
                      <Pencil className="size-3.5" />
                    </Button>
                    <Button
                      variant="ghost"
                      size="icon-xs"
                      className="text-loss hover:text-loss max-md:size-11"
                      onClick={() => onRemoveLeg(leg.id)}
                      aria-label="Remove position"
                    >
                      <Trash2 className="size-3.5" />
                    </Button>
                  </div>
                </li>
              )
            })}
          </ul>
        )}

        {/* The Greeks tab's four positional totals, beside the payoff. On
            tablet landscape they are one row of four, each name over its
            figure, as the tablet board draws them; the group's title stays
            for assistive technology. A figure never breaks: a column widens
            to it instead. */}
        {positional && legs.length > 0 && (
          <div className={cn('shrink-0 border-b px-4 pt-2 pb-1 lg:max-xl:py-0', RULE)}>
            <p className={cn(MICRO_LABEL, 'lg:max-xl:sr-only')}>Positional Greeks</p>
            {tablet ? (
              <dl className="grid grid-cols-[repeat(4,minmax(max-content,1fr))]">
                {greekItems.map((item) => (
                  <div
                    key={item.label}
                    className={cn(
                      'border-l px-2 py-1.5 first:border-l-0 first:pl-0 last:pr-0',
                      RULE
                    )}
                  >
                    <dt className={MICRO_LABEL}>{item.label}</dt>
                    <dd className="font-mono text-xs leading-4 whitespace-nowrap text-foreground tabular-nums">
                      {item.value}
                    </dd>
                  </div>
                ))}
              </dl>
            ) : (
              <KeyValueList items={greekItems} columns={2} density={28} wrap />
            )}
          </div>
        )}

        {/* Metrics: one column, or two side by side on tablet landscape, where
            the left column has to show them above the actions. Row by row, so
            Max Profit sits beside Max Loss as the tablet board pairs them.
            There a figure stays on one line and its name wraps instead, so a
            figure is never split; elsewhere the figure wraps rather than end
            in an ellipsis. */}
        <div className={cn('shrink-0 border-b px-4 py-1', RULE)}>
          <KeyValueList
            items={metricItems}
            density={28}
            wrap
            className="lg:max-xl:grid lg:max-xl:grid-cols-2 lg:max-xl:gap-x-4 lg:max-xl:[&>*]:gap-2 lg:max-xl:[&>*:nth-last-child(2):nth-child(odd)]:border-b-0 lg:max-xl:[&_dd]:shrink-0 lg:max-xl:[&_dd]:whitespace-nowrap lg:max-xl:[&_dt]:shrink lg:max-xl:[&_dt]:whitespace-normal"
          />
        </div>

        {/* Breakevens */}
        {breakevens.length > 0 && (
          <div className="flex shrink-0 flex-wrap items-center gap-1.5 px-4 py-2.5">
            <span className={MICRO_LABEL}>Breakevens</span>
            {/* Breakevens are distinct prices (uniqueSorted roots), so each is its own key. */}
            {breakevens.map((b) => (
              <span
                key={b}
                className="rounded-sm bg-raised px-1.5 font-mono text-xs leading-5 text-foreground tabular-nums"
              >
                {formatCurrency(b)}
              </span>
            ))}
          </div>
        )}
      </div>

      {/* Actions: pinned at the panel foot. On a phone they stay last in the
          panel and stick above the bottom bar while the panel is on screen. On
          tablet landscape the band is as tight as the board draws it, so the
          breakevens clear it. */}
      {(onSaveStrategy || onExecute) && (
        <div
          className={cn(
            'flex shrink-0 items-center gap-2 border-t bg-surface px-4 py-2.5 lg:max-xl:py-1.5',
            RULE,
            'max-md:sticky max-md:bottom-[calc(3.5rem+env(safe-area-inset-bottom))] max-md:z-10'
          )}
        >
          {onSaveStrategy && (
            <Button
              variant="secondary"
              size="lg"
              onClick={onSaveStrategy}
              disabled={legs.length === 0}
              title={legs.length === 0 ? 'Add at least one leg to save' : ''}
              className="flex-1 max-md:h-11"
            >
              <Save />
              {isUpdating ? 'Update Strategy' : 'Save Strategy'}
            </Button>
          )}
          {onExecute && (
            <Button
              size="lg"
              onClick={onExecute}
              disabled={executableCount === 0 || executeDisabled}
              title={
                executableCount === 0
                  ? 'Add at least one resolved active leg to execute'
                  : executeDisabled
                    ? 'API key required'
                    : ''
              }
              className="flex-1 max-md:h-11"
            >
              <Send />
              Execute
            </Button>
          )}
        </div>
      )}
    </div>
  )
}
