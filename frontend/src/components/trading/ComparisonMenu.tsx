import { useCallback, useEffect, useId, useRef, useState } from 'react'
import { Button } from '@/components/ui/button'
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/popover'
import { COMPARISON_SCALES, type ComparisonScale } from '@/lib/trading/comparisonScale'
import { ChromeIcon } from '@/lib/trading/glyphs'
import type { SearchRow, TerminalComparisonState } from '@/lib/trading/terminal'
import { cn } from '@/lib/utils'
import { SelectCaret } from './dialogs/DialogParts'
import { FIELD } from './dialogs/dialogLook'
import { SymbolSearchDialog } from './SymbolSearchDialog'
import { Tip } from './Tip'
import { MenuChevron, TB_BTN, TB_COUNT, TB_LABEL_WIDE } from './toolbarStyles'

interface Props {
  state: TerminalComparisonState
  search(query: string, exchange?: string, limit?: number): Promise<SearchRow[]>
  onAdd(symbol: string, exchange: string): Promise<void>
  onRemove(id: string): void
  onModeChange(mode: ComparisonScale): void
  /** Hide or show one line; it stays on the chart either way. */
  onToggle?(id: string, visible: boolean): void
  /** Load a comparison whose history failed again. */
  onRetry?(id: string): Promise<void>
  disabled?: boolean
  container?: HTMLElement | null
}

/** A close the way a legend reads it: grouped, two decimals. */
function price(value: number): string {
  return value.toLocaleString('en-IN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })
}

export function ComparisonMenu({
  state,
  search,
  onAdd,
  onRemove,
  onModeChange,
  onToggle,
  onRetry,
  disabled = false,
  container,
}: Props) {
  const hintId = useId()
  const [open, setOpen] = useState(false)
  const [searchOpen, setSearchOpen] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const alive = useRef(true)
  useEffect(() => {
    alive.current = true
    return () => {
      alive.current = false
    }
  }, [])
  // Disabling the button closes both menus, and they stay closed once it is
  // enabled again. Done while rendering, so they are never drawn open over a
  // disabled button for a frame.
  const [wasDisabled, setWasDisabled] = useState(disabled)
  if (disabled !== wasDisabled) {
    setWasDisabled(disabled)
    if (disabled) {
      setOpen(false)
      setSearchOpen(false)
    }
  }
  const add = useCallback(
    (row: SearchRow) => {
      if (disabled || row.expression) return
      setSearchOpen(false)
      setOpen(true)
      setError(null)
      void onAdd(row.symbol, String(row.exchange)).catch((cause: unknown) => {
        if (alive.current)
          setError(cause instanceof Error ? cause.message : 'Unable to add comparison')
      })
    },
    [disabled, onAdd]
  )
  const retry = (id: string) => {
    setError(null)
    void onRetry?.(id).catch((cause: unknown) => {
      if (alive.current)
        setError(cause instanceof Error ? cause.message : 'The comparison could not be loaded')
    })
  }
  const scale = COMPARISON_SCALES.find((item) => item.value === state.mode) ?? COMPARISON_SCALES[0]
  const action =
    'h-6 shrink-0 rounded-sm px-1.5 text-xs leading-4 font-medium text-text-2 transition-colors duration-120 hover:bg-raised hover:text-foreground focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring active:bg-pressed max-md:h-11 max-md:px-3'

  return (
    <>
      <Popover open={open} onOpenChange={setOpen}>
        <Tip
          disabled={open}
          tip={{
            title: 'Compare',
            sub: 'Overlay another instrument on this chart, in price, percent or its own scale',
          }}
        >
          <PopoverTrigger asChild>
            <button type="button" className={TB_BTN} disabled={disabled} aria-label="Comparisons">
              <ChromeIcon id="compare" />
              <span className={TB_LABEL_WIDE}>Compare</span>
              {/* The same count chip Indicators wears, because it says the same
                thing. `Compare (2)` beside `Indicators 2` was two spellings of
                one idea in one row, and the parenthesised one reads as part of
                the word rather than as a tally. */}
              {state.items.length > 0 && <span className={TB_COUNT}>{state.items.length}</span>}
              <MenuChevron />
            </button>
          </PopoverTrigger>
        </Tip>
        <PopoverContent
          align="start"
          container={container}
          className="w-80 max-w-[calc(100vw-16px)] space-y-3 p-3"
        >
          <div className="flex items-center justify-between gap-3">
            <span className="text-sm leading-5 font-medium text-foreground">Comparisons</span>
            <Button
              type="button"
              variant="outline"
              size="xs"
              className="max-md:h-11 max-md:px-3"
              onClick={() => {
                setOpen(false)
                setSearchOpen(true)
              }}
            >
              Add comparison
            </Button>
          </div>
          <div className="space-y-1">
            <label className="flex items-center justify-between gap-3 text-xs leading-4 font-medium text-foreground">
              Scale
              <span className="relative w-40 shrink-0">
                <select
                  aria-label="Comparison scale"
                  aria-describedby={hintId}
                  value={state.mode}
                  onChange={(event) => onModeChange(event.target.value as ComparisonScale)}
                  className={cn(FIELD, 'w-full cursor-pointer appearance-none truncate pr-6')}
                >
                  {COMPARISON_SCALES.map((item) => (
                    <option key={item.value} value={item.value}>
                      {item.label}
                    </option>
                  ))}
                </select>
                <SelectCaret />
              </span>
            </label>
            <p id={hintId} className="text-xs leading-4 text-text-3">
              {scale.hint}
            </p>
          </div>
          {state.items.length === 0 && (
            <p className="text-xs leading-4 text-text-2">Add symbols to compare with this chart.</p>
          )}
          <ul
            className={cn(
              'max-h-64 space-y-2 overflow-y-auto',
              // Solid in every look: a rule inside one popover, not a
              // boundary between panels, so it does not turn dashed.
              state.items.length > 0 && 'border-t border-line pt-3'
            )}
          >
            {state.items.map((item) => (
              <li key={item.id} className="flex items-start gap-2 text-xs leading-4">
                <span className="flex h-6 shrink-0 items-center" aria-hidden="true">
                  <span
                    className={cn('size-2 rounded-full', !item.visible && 'opacity-30')}
                    style={{ backgroundColor: item.color }}
                  />
                </span>
                <div className="min-w-0 flex-1 py-1">
                  <p
                    className={cn(
                      'font-mono font-medium break-words',
                      item.visible ? 'text-foreground' : 'text-text-3'
                    )}
                  >
                    {item.label}
                  </p>
                  {item.status === 'ready' && item.visible && item.close !== undefined && (
                    <p className="flex flex-wrap gap-x-2 font-mono tabular-nums text-text-2">
                      {price(item.close)}
                      {item.change !== undefined && (
                        <span className={item.change >= 0 ? 'text-profit' : 'text-loss'}>
                          {item.change >= 0 ? '+' : ''}
                          {item.change.toFixed(2)}%
                        </span>
                      )}
                    </p>
                  )}
                  {!item.visible && <p className="text-text-3">Hidden</p>}
                  {item.status === 'loading' && (
                    <output className="block text-text-2">Loading history</output>
                  )}
                  {item.status === 'error' && (
                    <p role="alert" className="text-loss">
                      {item.error || 'Comparison history unavailable'}
                    </p>
                  )}
                </div>
                {item.status === 'error' && onRetry && (
                  <button
                    type="button"
                    aria-label={`Retry ${item.label}`}
                    onClick={() => retry(item.id)}
                    className={action}
                  >
                    Retry
                  </button>
                )}
                {onToggle && (
                  <button
                    type="button"
                    aria-label={`${item.visible ? 'Hide' : 'Show'} ${item.label}`}
                    aria-pressed={!item.visible}
                    onClick={() => onToggle(item.id, !item.visible)}
                    className={action}
                  >
                    {item.visible ? 'Hide' : 'Show'}
                  </button>
                )}
                <button
                  type="button"
                  aria-label={`Remove ${item.label}`}
                  onClick={() => onRemove(item.id)}
                  className={action}
                >
                  Remove
                </button>
              </li>
            ))}
          </ul>
          {error && (
            <p role="alert" className="text-xs leading-4 text-loss">
              {error}
            </p>
          )}
        </PopoverContent>
      </Popover>
      <SymbolSearchDialog
        open={searchOpen}
        onOpenChange={setSearchOpen}
        mode="comparison"
        title="Add comparison symbol"
        search={search}
        onPick={add}
        container={container}
      />
    </>
  )
}
