/**
 * The price scale's own right-click menu.
 *
 * Opened by a right-click on the price axis, where the chart menu with its
 * order rows used to open. Everything here acts on what the scale shows: how
 * it fits, which way up it reads, its mode, its side, and the levels tagged on
 * it. Every choice goes through the pane's chart settings, so it is kept.
 *
 * A level with no data is greyed and says so rather than being hidden: "no
 * previous session loaded" and "no order book" are information. One that is
 * already on can still be switched off, so a level turned on yesterday is never
 * stuck on a morning with no book yet.
 *
 * The level switches keep the menu open, since a trader usually sets more than
 * one; every other row closes it.
 */
import { ChromeIcon } from '@/lib/trading/glyphs'
import type { PriceAxisCommand, PriceAxisMenu } from '@/lib/trading/priceAxis'
import { AXIS_CHORDS, SCALE_MODES } from '@/lib/trading/priceAxis'
import { cn } from '@/lib/utils'

interface Props {
  menu: PriceAxisMenu
  x: number
  y: number
  /** Run a command. `keepOpen` is set for the level switches. */
  onCommand(command: PriceAxisCommand, keepOpen: boolean): void
  /** Open Chart settings on its Axes tab. */
  onSettings(): void
}

const row =
  'flex h-7 w-full shrink-0 items-center gap-2 rounded-sm px-2 text-left text-sm text-foreground hover:bg-pressed focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-ring max-md:h-11'

function Chord({ text }: { text?: string }) {
  if (!text) return null
  return <span className="ml-auto pl-3 font-mono text-xs text-text-3">{text}</span>
}

/** A drawn checkbox or radio mark, so the state reads without a glyph. */
function Mark({ on, radio }: { on: boolean; radio?: boolean }) {
  return (
    <span
      aria-hidden="true"
      className={cn(
        'flex size-3 shrink-0 items-center justify-center border',
        radio ? 'rounded-full' : 'rounded-[3px]',
        on ? 'border-brand' : 'border-line-strong',
        on && !radio && 'bg-brand text-on-brand'
      )}
    >
      {on && radio && <span className="size-1.5 rounded-full bg-brand" />}
      {on && !radio && <ChromeIcon id="check" size={10} />}
    </span>
  )
}

function Heading({ children }: { children: string }) {
  return (
    <div className="flex h-6 items-center px-2 text-xs leading-4 font-medium tracking-[0.06em] text-text-3 uppercase font-stretch-[90%]">
      {children}
    </div>
  )
}

const Separator = () => (
  <div aria-hidden="true" className="py-1">
    <div className="h-px bg-line" />
  </div>
)

export function PriceScaleMenu({ menu, x, y, onCommand, onSettings }: Props) {
  const run = (command: PriceAxisCommand) => onCommand(command, false)
  const toggle = (label: string, on: boolean, command: PriceAxisCommand, chord?: string) => (
    <button
      type="button"
      role="menuitemcheckbox"
      aria-checked={on}
      className={row}
      onClick={() => run(command)}
    >
      <Mark on={on} />
      {label}
      <Chord text={chord} />
    </button>
  )
  const other = menu.side === 'right' ? 'left' : 'right'

  return (
    <div
      role="menu"
      aria-label="Price scale"
      className="fixed z-50 max-h-[calc(100vh-8px)] w-60 overflow-y-auto rounded-lg border border-line bg-overlay p-[3px] text-foreground shadow-overlay"
      style={{ left: x, top: y }}
    >
      {toggle('Auto-fit to the data', menu.autoFit, { type: 'autoFit' }, AXIS_CHORDS.autoFit)}
      {toggle('Fit to primary prices only', menu.priceOnly, { type: 'priceOnly' })}
      {toggle('Invert scale', menu.inverted, { type: 'invert' }, AXIS_CHORDS.invert)}
      <button type="button" role="menuitem" className={row} onClick={() => run({ type: 'reset' })}>
        <span className="w-3 shrink-0" />
        Reset price scale
        <Chord text={AXIS_CHORDS.reset} />
      </button>

      <Separator />
      <Heading>Scale</Heading>
      {SCALE_MODES.map((mode) => (
        <button
          type="button"
          key={mode.value}
          role="menuitemradio"
          aria-checked={menu.mode === mode.value}
          className={row}
          onClick={() => run({ type: 'mode', mode: mode.value })}
        >
          <Mark on={menu.mode === mode.value} radio />
          {mode.label}
          <Chord text={mode.chord} />
        </button>
      ))}

      <Separator />
      <button
        type="button"
        role="menuitem"
        className={row}
        onClick={() => run({ type: 'side', side: other })}
      >
        <span className="w-3 shrink-0" />
        {other === 'left' ? 'Move scale to the left' : 'Move scale to the right'}
      </button>

      <Separator />
      <Heading>Price levels</Heading>
      {menu.levels.map((level) => (
        <div key={level.kind} className="flex h-7 items-center gap-1 px-2 text-sm max-md:h-11">
          <span className={cn('min-w-0 flex-1 truncate', !level.available && 'opacity-50')}>
            {level.label}
            {!level.available && <span className="ml-1.5 text-xs text-text-3">no data</span>}
          </span>
          {(['line', 'tag'] as const).map((half) => {
            const on = half === 'line' ? level.line : level.tag
            // Off with nothing to draw stays off; on can always be switched off.
            const disabled = !level.available && !on
            return (
              <button
                type="button"
                key={half}
                aria-pressed={on}
                aria-label={`${level.label} ${half === 'line' ? 'line' : 'axis tag'}`}
                disabled={disabled}
                title={disabled ? `No ${level.label.toLowerCase()} to show yet` : undefined}
                className={cn(
                  'relative isolate h-5 rounded-sm border px-1 text-xs leading-4 transition-colors duration-120 ease-out focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-ring motion-reduce:transition-none',
                  "before:absolute before:-inset-y-1 before:inset-x-0 before:-z-10 before:content-[''] max-md:before:-inset-y-3",
                  on
                    ? 'border-brand bg-brand-soft text-foreground'
                    : 'border-line text-text-3 hover:bg-pressed hover:text-foreground',
                  disabled && 'cursor-not-allowed opacity-40 hover:bg-transparent hover:text-text-3'
                )}
                onClick={(e) => {
                  // The menu closes on any window click; this one keeps it.
                  e.stopPropagation()
                  onCommand({ type: 'level', kind: level.kind, half, on: !on }, true)
                }}
              >
                {half === 'line' ? 'Line' : 'Tag'}
              </button>
            )
          })}
        </div>
      ))}

      <Separator />
      <button type="button" role="menuitem" className={row} onClick={onSettings}>
        <span className="w-3 shrink-0" />
        Chart settings...
      </button>
    </div>
  )
}
