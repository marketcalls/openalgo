import type { CheckedState } from '@radix-ui/react-checkbox'
import { Check, Search } from 'lucide-react'
import { type ChangeEventHandler, useId } from 'react'
import { Checkbox } from '@/components/ui/checkbox'
import { Input } from '@/components/ui/input'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'
import { cn } from '@/lib/utils'
import type { OptionChainRow, SearchInstrument } from '@/types/scalping'
import { Field } from './ScalpParts'
import { CONTROL_H, TRIGGER_H } from './scalpLook'

// An open results list sits under its field on the overlay ground, in the
// source's own markup: plain buttons, one per result. It stacks above the
// phone's order dock (z-20), which would otherwise cover its last rows.
const LIST_BOX =
  'absolute top-full left-0 z-30 mt-1 max-h-60 w-full overflow-auto rounded-lg border border-line bg-overlay p-[3px] shadow-overlay'

interface StrikeSelectProps {
  label: string
  /** Which leg's moneyness label each row shows. */
  side: 'ce' | 'pe'
  value: string
  onValueChange: (value: string) => void
  chain: OptionChainRow[]
  placeholder: string
}

/** A leg's strike, with the chain's ATM, ITM and OTM labels. */
export function StrikeSelect({
  label,
  side,
  value,
  onValueChange,
  chain,
  placeholder,
}: StrikeSelectProps) {
  return (
    <Field label={label} phoneLabel={false}>
      <Select value={value} onValueChange={onValueChange} disabled={chain.length === 0}>
        <SelectTrigger className={cn(TRIGGER_H, 'w-[150px] font-mono md:w-full xl:w-[200px]')}>
          <SelectValue placeholder={placeholder} />
        </SelectTrigger>
        <SelectContent>
          {chain.map((r) => (
            <SelectItem key={`${side}-${r.strike}`} value={String(r.strike)} className="font-mono">
              {r.strike} {r[side].label ? `(${r[side].label})` : ''}
            </SelectItem>
          ))}
        </SelectContent>
      </Select>
    </Field>
  )
}

interface UnderlyingSearchProps {
  value: string
  /** False keeps the label for assistive technology only on a phone's leg row. */
  phoneLabel: boolean
  open: boolean
  matches: string[]
  current: string
  onFocus: () => void
  onChange: ChangeEventHandler<HTMLInputElement>
  onBlur: () => void
  onPick: (underlying: string) => void
}

/** The derivative underlying: a text field that lists every underlying on focus. */
export function UnderlyingSearch({
  value,
  phoneLabel,
  open,
  matches,
  current,
  onFocus,
  onChange,
  onBlur,
  onPick,
}: UnderlyingSearchProps) {
  return (
    // Never narrower than a ten-letter underlying (MIDCPNIFTY), with its label
    // beside it from 1280 up; the expiry wraps under it instead.
    <Field
      label="Underlying"
      phoneLabel={phoneLabel}
      className="flex-1 md:min-w-[6.5rem] xl:min-w-[11rem]"
    >
      <div className="relative min-w-0 xl:flex-1">
        <Input
          value={value}
          placeholder="Select or search e.g. NIFTY / CRUDEOIL"
          onFocus={onFocus}
          onChange={onChange}
          onBlur={onBlur}
          className={cn(CONTROL_H, 'font-mono xl:max-w-[168px] xl:text-xs')}
        />
        {open && matches.length > 0 && (
          <div className={cn(LIST_BOX, 'max-h-72 min-w-[180px]')}>
            {matches.map((nm) => (
              <button
                type="button"
                key={nm}
                className={cn(
                  'flex w-full items-center justify-between gap-2 rounded-sm px-2 py-1.5 text-left font-mono text-sm hover:bg-pressed max-md:min-h-11 xl:text-xs',
                  nm === current && 'bg-pressed'
                )}
                onMouseDown={(ev) => ev.preventDefault()}
                onClick={() => onPick(nm)}
              >
                {nm}
                {nm === current && <Check aria-hidden="true" className="size-4 text-brand" />}
              </button>
            ))}
          </div>
        )}
      </div>
    </Field>
  )
}

interface EquitySearchProps {
  value: string
  onChange: ChangeEventHandler<HTMLInputElement>
  /** Whether the results list is open: a query of two or more letters and no pick yet. */
  showResults: boolean
  results: SearchInstrument[]
  onPick: (instrument: SearchInstrument) => void
}

/** The equity symbol search (NSE/BSE), up to 25 results. */
export function EquitySearch({ value, onChange, showResults, results, onPick }: EquitySearchProps) {
  return (
    <Field label="Symbol" className="flex-1">
      <div className="relative w-full xl:w-[260px]">
        <Search
          aria-hidden="true"
          className="pointer-events-none absolute top-1/2 left-2.5 size-4 -translate-y-1/2 text-text-3"
        />
        <Input
          value={value}
          placeholder="Search e.g. RELIANCE"
          onChange={onChange}
          className={cn(CONTROL_H, 'pl-8 font-mono xl:text-xs')}
        />
        {showResults && (
          <div className={cn(LIST_BOX, 'md:min-w-[340px]')}>
            {results.slice(0, 25).map((r) => (
              <button
                type="button"
                key={`${r.exchange}:${r.symbol}`}
                className="block w-full rounded-sm px-2 py-1.5 text-left font-mono text-sm font-medium hover:bg-pressed max-md:min-h-11 max-md:py-3 xl:text-xs"
                onClick={() => onPick(r)}
              >
                {r.symbol}
                {r.name ? <span className="font-normal text-text-3"> · {r.name}</span> : null}
              </button>
            ))}
          </div>
        )}
      </div>
    </Field>
  )
}

// Checkbox, label, value and unit in one row, except on a tablet, where the
// label sits over the row like every other field's.
const PRESET =
  "grid items-center gap-x-2 gap-y-1.5 grid-cols-[auto_auto_minmax(0,1fr)_auto] [grid-template-areas:'check_label_input_unit'] md:grid-cols-[auto_auto_auto] md:[grid-template-areas:'label_label_label'_'check_input_unit'] xl:grid-cols-[auto_auto_auto_auto] xl:[grid-template-areas:'check_label_input_unit']"
const PRESET_LABEL =
  '[grid-area:label] text-base max-md:min-w-14 md:text-xs md:leading-4 md:font-medium md:tracking-[0.06em] md:uppercase md:font-stretch-[90%] md:text-text-3'

interface PresetFieldProps {
  label: string
  title: string
  checked: boolean
  onCheckedChange: (checked: CheckedState) => void
  value: string
  onChange: ChangeEventHandler<HTMLInputElement>
  unit: string
  onUnitChange: (unit: string) => void
}

/** A pre-set auto-attached to every entry: on or off, a value, points or percent. */
export function PresetField({
  label,
  title,
  checked,
  onCheckedChange,
  value,
  onChange,
  unit,
  onUnitChange,
}: PresetFieldProps) {
  const checkId = useId()
  return (
    <div className={PRESET} title={title}>
      {/* A 20 box with an invisible 44 hit area on a phone; the word beside it
          is its label, so a tap on either turns the pre-set on or off. */}
      <Checkbox
        id={checkId}
        checked={checked}
        onCheckedChange={onCheckedChange}
        className="[grid-area:check] max-md:relative max-md:size-5 max-md:after:absolute max-md:after:-inset-[13px]"
      />
      <label htmlFor={checkId} className={PRESET_LABEL}>
        {label}
      </label>
      <Input
        type="number"
        inputMode="decimal"
        disabled={!checked}
        value={value}
        onChange={onChange}
        placeholder="0"
        className={cn(
          CONTROL_H,
          '[grid-area:input] min-w-0 text-right font-mono md:w-16 xl:text-xs'
        )}
      />
      <Select value={unit} onValueChange={onUnitChange}>
        <SelectTrigger className={cn(TRIGGER_H, '[grid-area:unit] w-20 xl:w-[72px]')}>
          <SelectValue />
        </SelectTrigger>
        <SelectContent>
          <SelectItem value="PTS">Pts</SelectItem>
          <SelectItem value="PCT">%</SelectItem>
        </SelectContent>
      </Select>
    </div>
  )
}
