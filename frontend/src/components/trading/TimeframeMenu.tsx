import { intervalParts } from 'openalgo-charts'
import {
  customTimeframeCode,
  type TimeframePreferences,
  type TimeframeUnit,
} from 'openalgo-charts/widget'
import { useEffect, useId, useRef, useState } from 'react'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogTitle } from '@/components/ui/dialog'
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/popover'
import { ensureCalendarIntervals } from '@/lib/chart/intervalRegistry'
import { ChromeIcon } from '@/lib/trading/glyphs'
import type { IntervalGroup } from '@/lib/trading/intervals'
import { cn } from '@/lib/utils'
import { FRAMED_SELECT, SelectFrame } from './shell/SelectFrame'
import { TB_HIT } from './toolbarStyles'

const PRESETS = [
  '1s',
  '5s',
  '10s',
  '15s',
  '30s',
  '45s',
  '1m',
  '2m',
  '3m',
  '5m',
  '10m',
  '15m',
  '30m',
  '45m',
  '1h',
  '2h',
  '3h',
  '4h',
  'D',
  'W',
  'M',
  'Q',
  'Y',
]
const UNITS: TimeframeUnit[] = [
  'seconds',
  'minutes',
  'hours',
  'days',
  'weeks',
  'months',
  'quarters',
  'years',
]
const NAMES = {
  s: 'second',
  m: 'minute',
  h: 'hour',
  D: 'day',
  W: 'week',
  M: 'month',
  tick: 'tick',
  other: 'interval',
}
const GROUPS = ['s', 'm', 'h', 'D', 'W', 'M', 'tick', 'other'] as const
const GROUP_NAMES = ['Seconds', 'Minutes', 'Hours', 'Days', 'Weeks', 'Months', 'Ticks', 'Other']
function identity(code: string): string {
  const part = intervalParts(code)
  return part ? `${part.unit}:${part.multiplier}` : code
}
function label(code: string): string {
  const part = intervalParts(code)
  return part ? `${part.multiplier} ${NAMES[part.unit]}${part.multiplier === 1 ? '' : 's'}` : code
}
function unique(codes: readonly string[]): string[] {
  const seen = new Set<string>()
  return codes.filter((code) => {
    const key = identity(code)
    if (seen.has(key)) return false
    seen.add(key)
    return true
  })
}

interface Props {
  current: string
  groups: readonly IntervalGroup[]
  preferences: TimeframePreferences
  canSelectInterval(code: string): boolean
  onSelect(code: string): void
  container?: HTMLElement | null
}

/** Stable action columns and a shared store; the active selection remains pane-owned. */
export function TimeframeMenu({
  current,
  groups,
  preferences,
  canSelectInterval,
  onSelect,
  container,
}: Props) {
  const [open, setOpen] = useState(false)
  const [adding, setAdding] = useState(false)
  const [folded, setFolded] = useState<Set<string>>(() => new Set())
  const [, refresh] = useState(0)
  useEffect(() => preferences.subscribe(() => refresh((value) => value + 1)), [preferences])
  ensureCalendarIntervals()
  const favorites = preferences.favorites(),
    custom = preferences.custom()
  const favoriteKeys = new Set(favorites.map(identity)),
    customKeys = new Set(custom.map(identity))
  const codes = unique([
    current,
    ...custom,
    ...favorites,
    ...groups.flatMap((group) => group.items),
    ...PRESETS.filter(canSelectInterval),
  ])
  const choose = (code: string) => {
    if (canSelectInterval(code)) {
      setOpen(false)
      onSelect(code)
    }
  }
  return (
    <div className="flex shrink-0 items-center self-stretch" data-timeframe-controls>
      {/* As tall as the band, so the taller touch target of each interval is not
          clipped by the strip's own scrolling. */}
      <div
        className="no-scrollbar hidden max-w-56 items-center self-stretch overflow-x-auto sm:flex"
        role="toolbar"
        aria-label="Favorite intervals"
      >
        {favorites.map((code) => (
          <button
            key={code}
            type="button"
            aria-label={`Favorite interval ${code}`}
            aria-pressed={identity(current) === identity(code)}
            disabled={!canSelectInterval(code)}
            onClick={() => choose(code)}
            className={cn(
              'h-[var(--tb-size,1.75rem)] min-w-[var(--tb-size,1.5rem)] shrink-0 rounded-md px-1 font-mono text-xs leading-4 font-medium text-text-2 transition-colors duration-120 ease-out hover:bg-surface hover:text-foreground focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-ring disabled:pointer-events-none disabled:opacity-50 motion-reduce:transition-none',
              TB_HIT,
              identity(current) === identity(code) && 'bg-pressed text-foreground hover:bg-pressed'
            )}
          >
            {code}
          </button>
        ))}
        {/* The strip's right end. With room to spare it is a short gap before
            the menu; once there are more favourites than fit, it sticks to the
            edge and fades the ones underneath, so the strip says it scrolls
            without a scrollbar in the band. */}
        {favorites.length > 0 && (
          <span
            aria-hidden="true"
            className="pointer-events-none sticky right-0 w-2 shrink-0 self-stretch bg-linear-to-r from-transparent to-canvas"
          />
        )}
      </div>
      <Popover open={open} onOpenChange={setOpen}>
        <PopoverTrigger asChild>
          <button
            type="button"
            className={cn(
              'inline-flex h-[var(--tb-size,1.75rem)] min-w-6 shrink-0 items-center justify-center gap-0.5 rounded-md px-1 font-mono text-xs leading-4 font-medium text-foreground transition-colors duration-120 ease-out hover:bg-surface focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring data-[state=open]:bg-pressed motion-reduce:transition-none',
              TB_HIT
            )}
            aria-label={`Interval ${current}`}
          >
            {/* The current interval is always named here, even when it is also
                a favourite: a strip with more favourites than fit can scroll
                the lit one out of view, and the toolbar must still say which
                interval the chart is on. */}
            <span>{current || '--'}</span>
            <ChromeIcon
              id="chevron-down"
              size={12}
              className="text-text-3 [[data-state=open]>&]:text-foreground"
            />
          </button>
        </PopoverTrigger>
        <PopoverContent
          container={container}
          align="start"
          className="flex max-h-[min(36rem,var(--radix-popover-content-available-height))] w-72 max-w-[calc(100vw-1rem)] flex-col gap-0 p-[3px]"
          aria-label="Timeframes"
        >
          <button
            type="button"
            className="flex h-8 shrink-0 items-center gap-2 rounded-sm px-2 text-xs font-medium text-foreground hover:bg-pressed focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-ring max-md:h-11"
            onClick={() => {
              setOpen(false)
              setAdding(true)
            }}
          >
            <ChromeIcon id="plus" size={16} className="text-text-2" />
            Add custom interval
          </button>
          <div className="min-h-0 overflow-y-auto overscroll-contain">
            {GROUPS.map((group, index) => {
              const rows = codes
                .filter((code) => (intervalParts(code)?.unit ?? 'other') === group)
                .sort(
                  (a, b) =>
                    (intervalParts(a)?.multiplier ?? 0) - (intervalParts(b)?.multiplier ?? 0)
                )
              if (!rows.length) return null
              return (
                <section key={group} className="mt-1 border-t border-line pt-1">
                  <button
                    type="button"
                    className="flex h-6 w-full items-center justify-between rounded-sm pr-1.5 pl-2 text-xs leading-4 font-medium tracking-[0.06em] text-text-3 uppercase font-stretch-[90%] hover:text-foreground focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-ring max-md:h-11"
                    aria-expanded={!folded.has(group)}
                    onClick={() =>
                      setFolded((before) => {
                        const next = new Set(before)
                        if (next.has(group)) next.delete(group)
                        else next.add(group)
                        return next
                      })
                    }
                  >
                    {GROUP_NAMES[index]}
                    <ChromeIcon id={folded.has(group) ? 'chevron-down' : 'chevron-up'} size={12} />
                  </button>
                  {!folded.has(group) &&
                    rows.map((code) => {
                      const key = identity(code),
                        text = label(code),
                        selected = key === identity(current),
                        enabled = canSelectInterval(code)
                      return (
                        <div
                          key={key}
                          className={cn(
                            'grid grid-cols-[minmax(0,1fr)_1.5rem_1.5rem] items-center rounded-sm pr-0.5 text-foreground hover:bg-pressed max-md:grid-cols-[minmax(0,1fr)_2rem_2rem]',
                            selected && 'bg-brand-soft text-brand hover:bg-brand-soft'
                          )}
                        >
                          <button
                            type="button"
                            className="h-7 truncate rounded-sm px-2 text-left text-xs leading-4 font-medium focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-ring disabled:opacity-50 max-md:h-10"
                            aria-pressed={selected}
                            disabled={!enabled}
                            title={
                              enabled
                                ? undefined
                                : 'The current data source cannot build this interval'
                            }
                            onClick={() => choose(code)}
                          >
                            {text}
                          </button>
                          {customKeys.has(key) ? (
                            <button
                              type="button"
                              className="flex size-6 items-center justify-center rounded-sm text-text-3 hover:text-foreground max-md:size-8"
                              aria-label={`Remove ${text}`}
                              onClick={() => preferences.removeCustom(code)}
                            >
                              <ChromeIcon id="trash" size={16} />
                            </button>
                          ) : (
                            <span />
                          )}
                          <button
                            type="button"
                            className={cn(
                              'flex size-6 items-center justify-center rounded-sm max-md:size-8',
                              favoriteKeys.has(key)
                                ? 'text-brand'
                                : 'text-text-3 hover:text-foreground'
                            )}
                            aria-label={`${favoriteKeys.has(key) ? 'Remove' : 'Add'} ${text} ${favoriteKeys.has(key) ? 'from' : 'to'} favorites`}
                            aria-pressed={favoriteKeys.has(key)}
                            onClick={() => preferences.toggle(code)}
                          >
                            <ChromeIcon
                              id={favoriteKeys.has(key) ? 'star-filled' : 'star'}
                              size={16}
                            />
                          </button>
                        </div>
                      )
                    })}
                </section>
              )
            })}
          </div>
        </PopoverContent>
      </Popover>
      {adding && (
        <CustomIntervalDialog
          container={container}
          canSelect={canSelectInterval}
          onClose={() => setAdding(false)}
          onAdd={(code) => {
            preferences.addCustom(code)
            setAdding(false)
            choose(code)
          }}
        />
      )}
    </div>
  )
}

function CustomIntervalDialog({
  container,
  canSelect,
  onClose,
  onAdd,
}: {
  container?: HTMLElement | null
  canSelect(code: string): boolean
  onClose(): void
  onAdd(code: string): void
}) {
  const id = useId(),
    input = useRef<HTMLInputElement>(null)
  const [unit, setUnit] = useState<TimeframeUnit>('minutes'),
    [count, setCount] = useState(''),
    [failure, setFailure] = useState('')
  let code = '',
    reason = ''
  try {
    code = customTimeframeCode(Number(count), unit)
    if (!canSelect(code)) {
      code = ''
      reason = 'The current data source cannot build this interval.'
    }
  } catch {
    reason = count ? 'Enter a whole number between 1 and 100000.' : ''
  }
  const submit = () => {
    if (code) {
      try {
        onAdd(code)
      } catch (error) {
        setFailure((error as Error).message)
      }
    }
  }
  return (
    <Dialog
      open
      onOpenChange={(value) => {
        if (!value) onClose()
      }}
    >
      <DialogContent
        container={container}
        showCloseButton={false}
        className="max-h-[calc(100dvh-2rem)] gap-0 overflow-y-auto p-0 sm:max-w-md"
        onOpenAutoFocus={(event) => {
          event.preventDefault()
          input.current?.focus()
        }}
      >
        <div className="flex items-center justify-between gap-3 pt-4 pr-4 pb-2 pl-5">
          <DialogTitle>Add custom interval</DialogTitle>
          <button
            type="button"
            aria-label="Close"
            onClick={onClose}
            className="flex size-8 items-center justify-center rounded-md text-text-2 transition-colors duration-120 ease-out hover:bg-raised hover:text-foreground focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring active:bg-pressed motion-reduce:transition-none max-md:size-11"
          >
            <ChromeIcon id="close" size={16} />
          </button>
        </div>
        <DialogDescription className="sr-only">
          Choose the interval type and a positive whole number.
        </DialogDescription>
        <form
          onSubmit={(event) => {
            event.preventDefault()
            submit()
          }}
          className="grid"
        >
          <div className="grid grid-cols-[5rem_minmax(0,1fr)] items-center gap-3 px-5 pt-2">
            <label htmlFor={`${id}-type`} className="text-sm font-medium">
              Type
            </label>
            <SelectFrame>
              <select
                id={`${id}-type`}
                value={unit}
                onChange={(event) => setUnit(event.target.value as TimeframeUnit)}
                className={cn(
                  'h-9 rounded-md border border-edge bg-raised pl-[9px] text-sm text-foreground outline-none focus-visible:border-brand focus-visible:outline-solid focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring max-md:h-11',
                  FRAMED_SELECT
                )}
              >
                {UNITS.map((value) => (
                  <option key={value} value={value}>
                    {value}
                  </option>
                ))}
              </select>
            </SelectFrame>
            <label htmlFor={`${id}-count`} className="text-sm font-medium">
              Interval
            </label>
            <input
              ref={input}
              id={`${id}-count`}
              type="number"
              inputMode="numeric"
              min="1"
              max="100000"
              step="1"
              value={count}
              onChange={(event) => {
                setCount(event.target.value)
                setFailure('')
              }}
              className="h-9 w-full rounded-md border border-edge bg-raised px-[9px] text-right font-mono text-sm text-foreground tabular-nums outline-none focus-visible:border-brand focus-visible:outline-solid focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring max-md:h-11"
            />
          </div>
          <output className="min-h-12 px-5 pt-3 pb-4 text-sm text-text-2">
            {reason || failure}
          </output>
          <div className="flex justify-end gap-2 border-t border-line px-5 py-3 [--tw-border-style:var(--rule-style)] max-sm:flex-col-reverse max-sm:items-stretch">
            <Button type="button" variant="outline" onClick={onClose}>
              Cancel
            </Button>
            <Button type="submit" disabled={!code}>
              Add
            </Button>
          </div>
        </form>
      </DialogContent>
    </Dialog>
  )
}
