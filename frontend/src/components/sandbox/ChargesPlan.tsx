import { Loader2, Save, Undo2 } from 'lucide-react'
import { Fragment, useMemo, useState } from 'react'
import type { ChargeSegment, ChargeSettings, StatutoryRates } from '@/api/sandbox-charges'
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
import { KeyValueList } from '@/components/ui/key-value-list'
import { Label } from '@/components/ui/label'
import { Switch } from '@/components/ui/switch'
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table'
import { CHARGE_WORDS, describePlan, isAmount, type Money } from '@/lib/sandboxCharges'
import { cn } from '@/lib/utils'
import { type Draft, sameAmount } from './planDraft'
import { SandboxPanelHead } from './SandboxParts'
import { FIGURE, INSET, MICRO, RULE } from './sandboxLook'

function sttText(rates: StatutoryRates): string {
  const buy = Number(rates.stt_buy) > 0
  const sell = Number(rates.stt_sell) > 0
  if (buy && sell) {
    return rates.stt_buy === rates.stt_sell
      ? `${rates.stt_sell}% on buy and sell`
      : `${rates.stt_buy}% on buy, ${rates.stt_sell}% on sell`
  }
  if (sell) return `${rates.stt_sell}% on sell`
  if (buy) return `${rates.stt_buy}% on buy`
  return 'None'
}

/** The exchange rates in the segment's own order, main exchange first. */
function exchangeText(segment: ChargeSegment): string {
  const rates = segment.statutory.exchange_txn
  const listed = segment.exchanges.filter((exchange) => exchange in rates)
  if (listed.length === 0) return 'None'
  return listed.map((exchange) => `${exchange} ${rates[exchange]}%`).join(', ')
}

function rateText(rate: string, suffix = ''): string {
  return Number(rate) > 0 ? `${rate}%${suffix}` : 'None'
}

/** Inputs are 44 on a phone and 32 from 768. */
const FIELD = 'h-11 text-right font-mono tabular-nums md:h-8'

interface PlanTabProps {
  saved: ChargeSettings
  draft: Draft
  enabled: boolean
  dirty: boolean
  money: Money
  saving: boolean
  resetting: boolean
  /** A phone shows one block per segment in place of the table. */
  phone: boolean
  onEnabled: (enabled: boolean) => void
  onChange: (key: string, field: 'flat' | 'percent', value: string) => void
  onSave: () => void
  onReset: () => Promise<unknown>
}

export function PlanTab({
  saved,
  draft,
  enabled,
  dirty,
  money,
  saving,
  resetting,
  phone,
  onEnabled,
  onChange,
  onSave,
  onReset,
}: PlanTabProps) {
  const [confirmReset, setConfirmReset] = useState(false)
  const crypto = saved.market === 'crypto'
  const none = CHARGE_WORDS[saved.market].none
  const groups = useMemo(() => {
    const order: string[] = []
    const byGroup: Record<string, ChargeSegment[]> = {}
    for (const segment of saved.segments) {
      if (!byGroup[segment.group]) {
        byGroup[segment.group] = []
        order.push(segment.group)
      }
      byGroup[segment.group].push(segment)
    }
    return order.map((name) => ({ name, segments: byGroup[name] }))
  }, [saved.segments])

  const valid = saved.segments.every((segment) => {
    const typed = draft[segment.key]
    return typed === undefined || (isAmount(typed.flat) && isAmount(typed.percent))
  })

  /** What a segment holds now: the typed plan, else the saved one. */
  const typedFor = (segment: ChargeSegment) =>
    draft[segment.key] ?? { flat: segment.flat, percent: segment.percent }

  const flatInput = (segment: ChargeSegment, typed: { flat: string; percent: string }) => (
    <Input
      type="number"
      inputMode="decimal"
      min="0"
      max={saved.limits.flat_max}
      step="any"
      aria-label={`${segment.label} amount per executed order`}
      aria-invalid={!isAmount(typed.flat)}
      value={typed.flat}
      onChange={(event) => onChange(segment.key, 'flat', event.target.value)}
      className={FIELD}
    />
  )

  const percentInput = (segment: ChargeSegment, typed: { flat: string; percent: string }) => (
    <Input
      type="number"
      inputMode="decimal"
      min="0"
      max={saved.limits.percent_max}
      step="any"
      aria-label={`${segment.label} percentage of trade value`}
      aria-invalid={!isAmount(typed.percent)}
      value={typed.percent}
      onChange={(event) => onChange(segment.key, 'percent', event.target.value)}
      className={FIELD}
    />
  )

  // The sentence and its "Not saved" mark share one parent.
  const chargedAs = (segment: ChargeSegment, typed: { flat: string; percent: string }) => {
    const changed =
      !sameAmount(typed.flat, segment.flat) || !sameAmount(typed.percent, segment.percent)
    const invalid = !isAmount(typed.flat) || !isAmount(typed.percent)
    return (
      <>
        <span data-testid={`plan-${segment.key}`} className={cn(invalid && 'text-loss')}>
          {describePlan(typed.flat, typed.percent, money, none)}
        </span>
        {changed && (
          <Badge variant="warning" className="ml-2 align-middle">
            Not saved
          </Badge>
        )}
      </>
    )
  }

  const resetButton = (
    <Button
      variant="outline"
      onClick={() => setConfirmReset(true)}
      disabled={saving || resetting}
      className={cn(phone ? 'h-11 w-full' : 'md:h-9 xl:h-8')}
    >
      <Undo2 />
      Reset to defaults
    </Button>
  )

  return (
    <div className="flex flex-col">
      <div className={cn('flex items-start justify-between gap-6 border-b py-3', RULE, INSET)}>
        <div className="flex min-w-0 flex-col gap-0.5">
          <Label htmlFor="charges-enabled" className="font-semibold">
            Charge sandbox trades
          </Label>
          <p className="text-text-2 text-sm leading-5">
            {!enabled
              ? 'Sandbox trades cost nothing. Results will look better than the same trades would in a live account.'
              : crypto
                ? 'Every sandbox trade pays the venue fee entered below. It is taken from the available balance when the order fills.'
                : 'Every sandbox trade pays brokerage and statutory charges. They are taken from the available balance when the order fills.'}
          </p>
        </div>
        {/* Level with the label's first line. The switch draws 16 x 28; its own ::after takes
            the taps around it (insets count from inside its 1px edge): 44 x 44 on a phone,
            36 tall from 768. */}
        <div className="flex h-5 shrink-0 items-center">
          <Switch
            id="charges-enabled"
            checked={enabled}
            onCheckedChange={onEnabled}
            className="relative after:absolute after:-inset-x-[9px] after:-inset-y-[15px] md:after:-inset-y-[11px]"
          />
        </div>
      </div>

      <div className={cn(!enabled && 'opacity-60')}>
        <SandboxPanelHead title={crypto ? 'Venue fee' : 'Brokerage plan'} />
        <p className={cn('text-text-2 max-w-[60rem] py-3 text-sm leading-5', INSET)}>
          {crypto
            ? 'Enter the fee your venue charges on each order. When both an amount and a percentage are set, the lower of the two is charged on each executed order. Set either to 0 to leave it out. Until a fee is entered, trades cost nothing here.'
            : 'Enter what your broker charges in each segment. When both an amount and a percentage are set, the lower of the two is charged on each executed order. Set either to 0 to leave it out.'}
        </p>

        {phone ? (
          <div className={cn('border-t', RULE)}>
            {groups.map((group) => (
              <Fragment key={group.name}>
                <div className={cn(MICRO, 'bg-raised flex h-7 items-center', INSET)}>
                  {group.name}
                </div>
                {group.segments.map((segment) => {
                  const typed = typedFor(segment)
                  return (
                    <div
                      key={segment.key}
                      className={cn('border-grid flex flex-col gap-2 border-b py-3', INSET)}
                    >
                      <div>
                        <div className="text-sm leading-5 font-medium">{segment.label}</div>
                        <div className="text-text-2 text-xs leading-4">{segment.applies_to}</div>
                      </div>
                      <div className="grid grid-cols-2 gap-2">
                        <div className="flex flex-col gap-1">
                          <div className={MICRO}>Per executed order</div>
                          {flatInput(segment, typed)}
                        </div>
                        <div className="flex flex-col gap-1">
                          <div className={MICRO}>% of trade value</div>
                          {percentInput(segment, typed)}
                        </div>
                      </div>
                      <div className="text-xs leading-4">{chargedAs(segment, typed)}</div>
                    </div>
                  )
                })}
              </Fragment>
            ))}
            <div className="p-3">{resetButton}</div>
          </div>
        ) : (
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Segment</TableHead>
                <TableHead className="w-36">Per executed order</TableHead>
                <TableHead className="w-36">% of trade value</TableHead>
                <TableHead>Charged as</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {groups.map((group) => (
                <Fragment key={group.name}>
                  <TableRow className="bg-raised hover:bg-raised">
                    <TableCell colSpan={4} className={cn(MICRO, 'h-7 py-0')}>
                      {group.name}
                    </TableCell>
                  </TableRow>
                  {group.segments.map((segment) => {
                    const typed = typedFor(segment)
                    return (
                      <TableRow key={segment.key}>
                        <TableCell className="whitespace-normal">
                          <div className="font-medium">{segment.label}</div>
                          <div className="text-text-2 text-xs">{segment.applies_to}</div>
                        </TableCell>
                        <TableCell>{flatInput(segment, typed)}</TableCell>
                        <TableCell>{percentInput(segment, typed)}</TableCell>
                        <TableCell className="whitespace-normal">
                          {chargedAs(segment, typed)}
                        </TableCell>
                      </TableRow>
                    )
                  })}
                </Fragment>
              ))}
            </TableBody>
          </Table>
        )}

        {/* Pinned to the bottom of the screen while the plan is in view, so Save never scrolls away. */}
        <div
          className={cn(
            'bg-surface sticky bottom-[calc(3.5rem+env(safe-area-inset-bottom))] z-10 flex items-center gap-3 border-t py-3 md:bottom-7',
            RULE,
            INSET
          )}
        >
          {!phone && resetButton}
          <span className="text-text-2 min-w-0 flex-1 text-xs leading-4 md:text-right md:text-sm md:leading-5">
            {dirty ? 'You have changes that are not saved.' : 'Saved. Applies to the next trade.'}
          </span>
          <Button
            onClick={onSave}
            disabled={!dirty || !valid || saving || resetting}
            className="h-11 px-[15px] md:h-9 xl:h-8 xl:px-[11px]"
          >
            {saving ? <Loader2 className="animate-spin" /> : <Save />}
            Save charges
          </Button>
        </div>
      </div>

      {crypto ? (
        <div className={cn(!enabled && 'opacity-60')}>
          <SandboxPanelHead title="Nothing is added to the fee" />
          <p className={cn('text-text-2 border-b py-3 text-sm leading-5', RULE, INSET)}>
            A crypto trade is charged the fee above and nothing else. If your venue adds a tax or a
            levy to its fee, include it in the fee you enter.
          </p>
        </div>
      ) : (
        <StatutoryCard saved={saved} enabled={enabled} phone={phone} />
      )}

      <div>
        <SandboxPanelHead title="What the sandbox does not charge" />
        <div className={cn('flex flex-col gap-3 py-3', INSET)}>
          <p className="text-sm leading-5">
            {crypto
              ? 'A live account can cost more than the sandbox in these cases.'
              : 'A live account will cost a little more than the sandbox in these cases.'}
          </p>
          <ul className="text-text-2 flex list-disc flex-col gap-2 pl-5 text-sm leading-5">
            {(crypto ? NOT_CHARGED_CRYPTO : NOT_CHARGED_INDIAN).map((line) => (
              <li key={line}>{line}</li>
            ))}
          </ul>
        </div>
      </div>

      <Dialog open={confirmReset} onOpenChange={setConfirmReset}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Reset charges to the defaults?</DialogTitle>
            <DialogDescription>
              {crypto
                ? 'The fee goes back to the default, which is no fee, and charges are switched on. Your trades, positions, funds and the charges already paid are not changed.'
                : 'The brokerage plan goes back to the default for every segment and charges are switched on. Your trades, positions, funds and the charges already paid are not changed.'}
            </DialogDescription>
          </DialogHeader>
          <DialogFooter>
            <Button variant="ghost" onClick={() => setConfirmReset(false)} className="h-11 sm:h-8">
              Cancel
            </Button>
            <Button
              disabled={resetting}
              onClick={() =>
                onReset()
                  .catch(() => undefined)
                  .finally(() => setConfirmReset(false))
              }
              className="h-11 sm:h-8"
            >
              {resetting && <Loader2 className="animate-spin" />}
              Reset charges
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  )
}

/** What a live Indian account pays that the sandbox leaves out. */
const NOT_CHARGED_INDIAN = [
  'Depository (DP) charges when delivery shares are sold.',
  'STT on an option that is held to expiry and exercised. A position settled at expiry is closed without an order and pays no charges.',
  'A delivery buy and sell on the same day pays delivery rates on both. A broker bills that pair at intraday rates.',
  'Agricultural commodities and NCDEX contracts use the MCX rates for other commodities.',
  "STT and stamp duty are rounded to the nearest rupee on each trade. A contract note rounds them once on the day's total, so a day of many small trades can differ from it by a rupee or two.",
]

/** What a live crypto account pays that the sandbox leaves out. */
const NOT_CHARGED_CRYPTO = [
  "Anything at all, until you enter your venue's fee above. That fee is charged as entered, with nothing added to it.",
  'A different fee for an order that adds to the book and one that takes from it. One fee applies to every executed order.',
  'Any tax or levy your venue adds to its fee, unless you include it in the fee you enter.',
]

function StatutoryCard({
  saved,
  enabled,
  phone,
}: {
  saved: ChargeSettings
  enabled: boolean
  phone: boolean
}) {
  return (
    <div className={cn(!enabled && 'opacity-60')}>
      <SandboxPanelHead title="Statutory charges" />
      <p className={cn('text-text-2 max-w-[60rem] py-3 text-sm leading-5', INSET)}>
        Added to every trade on top of brokerage. The exchanges and the government set these and
        they are the same at every broker, so they cannot be changed here. Rates as of{' '}
        {saved.statutory_as_of}.
      </p>
      {phone ? (
        <div className={cn('border-t', RULE)}>
          {saved.segments.map((segment) => (
            <div key={segment.key} className={cn('border-grid border-b py-3', INSET)}>
              <div className="text-sm leading-5 font-medium">{segment.label}</div>
              <KeyValueList
                density={32}
                wrap
                items={[
                  { label: 'STT / CTT', value: sttText(segment.statutory) },
                  { label: 'Exchange transaction charges', value: exchangeText(segment) },
                  { label: 'SEBI charges', value: rateText(segment.statutory.sebi) },
                  { label: 'Stamp duty', value: rateText(segment.statutory.stamp_buy, ' on buy') },
                  { label: 'GST', value: rateText(segment.statutory.gst) },
                ]}
              />
            </div>
          ))}
        </div>
      ) : (
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>Segment</TableHead>
              <TableHead>STT / CTT</TableHead>
              <TableHead>Exchange transaction charges</TableHead>
              <TableHead>SEBI charges</TableHead>
              <TableHead>Stamp duty</TableHead>
              <TableHead>GST</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {saved.segments.map((segment) => (
              <TableRow key={segment.key}>
                <TableCell className="font-medium">{segment.label}</TableCell>
                <TableCell>{sttText(segment.statutory)}</TableCell>
                <TableCell className={FIGURE}>{exchangeText(segment)}</TableCell>
                <TableCell className={FIGURE}>{rateText(segment.statutory.sebi)}</TableCell>
                <TableCell>{rateText(segment.statutory.stamp_buy, ' on buy')}</TableCell>
                <TableCell className={FIGURE}>{rateText(segment.statutory.gst)}</TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      )}
      <p className={cn('text-text-2 border-b py-3 text-xs leading-4', RULE, INSET)}>
        GST is charged on brokerage, exchange transaction charges and SEBI charges. STT, CTT and
        stamp duty are a percentage of the trade value; on options that is the premium. STT and
        stamp duty are rounded to the nearest rupee, as on a contract note.
      </p>
    </div>
  )
}
