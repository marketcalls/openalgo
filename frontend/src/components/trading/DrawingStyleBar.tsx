/**
 * Floating properties bar for the selected drawing: what it is, its colour,
 * thickness and dash, fill, extension, levels, order, duplicate, lock, hide
 * and delete. Appears on selection and disappears with it.
 *
 * It floats over the plot beside the selection, above it when there is room
 * and below it when there is not, and never takes a row from the chart. One
 * row at every pane width: in a narrow pane (an eight-chart grid) the less
 * used controls move into More, decided by a container query on the chart
 * area, so the bar measures the pane it sits in rather than the window.
 *
 * Lives inside the pane rather than being portalled, so it stays visible in
 * full screen where only the fullscreen element and its descendants paint.
 */
import type { FibLevel } from 'openalgo-charts/draw'
import { useEffect, useId, useLayoutEffect, useRef, useState } from 'react'
import type { DrawLevels } from '@/lib/trading/drawingActions'
import { ChromeIcon } from '@/lib/trading/glyphs'
import type { DrawSelection } from '@/lib/trading/terminal'
import { cn } from '@/lib/utils'
import { DrawingLevelsEditor } from './DrawingLevelsEditor'
import { TickBox } from './TickBox'
import { TB_HIT } from './toolbarStyles'

export interface DrawStylePatch {
  color?: string
  lineWidth?: number
  lineStyle?: 'solid' | 'dashed' | 'dotted'
  locked?: boolean
}

interface Props {
  sel: DrawSelection | null
  onStyle(patch: DrawStylePatch): void
  /** Settings by path, for the controls a tool may not have (fill, extend, labels). */
  onSettings(values: Record<string, unknown>): void
  onDelete(): void
  /** Edit the content of a text-bearing drawing. */
  onEditText(): void
  onDuplicate(): void
  onOrder(where: 'front' | 'back'): void
  onHide(): void
  /** The selection's levels, read when the editor opens. */
  readLevels(): DrawLevels | null
  onLevels(levels: FibLevel[]): void
}

const SWATCHES = [
  '#4f8cff',
  '#26a69a',
  '#ef5350',
  '#f5a623',
  '#ab47bc',
  '#26c6da',
  '#9aa0b4',
  '#ffffff',
]
const WIDTHS = [1, 1.5, 2, 3, 4]
const DASHES: { value: 'solid' | 'dashed' | 'dotted'; label: string }[] = [
  { value: 'solid', label: '──' },
  { value: 'dashed', label: '- -' },
  { value: 'dotted', label: '···' },
]
/** The engine glyph each dash is drawn with, on the bar and in its list. */
const DASH_GLYPH: Record<string, string> = {
  solid: 'minus',
  dashed: 'line-dashed',
  dotted: 'line-dotted',
}

type Panel = 'color' | 'width' | 'dash' | 'fill' | 'extend' | 'levels' | 'more'

/** Gap between the selection and the bar, and between the bar and the pane edge. */
const GAP = 10
const EDGE = 6
/** The time axis under the plot, which the bar must not cover. */
const AXIS = 28

const clamp = (value: number, min: number, max: number) => Math.min(Math.max(value, min), max)

/**
 * Where the bar goes: centred over the selection, above it, else below it,
 * else at the top of the pane, and always inside the pane.
 */
export function placeBar(
  box: DrawSelection['box'],
  pane: { width: number; height: number },
  bar: { width: number; height: number }
): { left: number; top: number } {
  let left = (pane.width - bar.width) / 2
  let top = EDGE
  if (box) {
    left = (box.left + box.right) / 2 - bar.width / 2
    if (box.top - GAP - bar.height >= EDGE) top = box.top - GAP - bar.height
    else if (box.bottom + GAP + bar.height <= pane.height - AXIS) top = box.bottom + GAP
  }
  return {
    left: clamp(left, EDGE, Math.max(EDGE, pane.width - bar.width - EDGE)),
    top: clamp(top, EDGE, Math.max(EDGE, pane.height - AXIS - bar.height)),
  }
}

export function DrawingStyleBar({
  sel,
  onStyle,
  onSettings,
  onDelete,
  onEditText,
  onDuplicate,
  onOrder,
  onHide,
  readLevels,
  onLevels,
}: Props) {
  const [open, setOpen] = useState<Panel | null>(null)
  const [levels, setLevels] = useState<DrawLevels | null>(null)
  const [pos, setPos] = useState<{ left: number; top: number; upward: boolean } | null>(null)
  /** The fill opacity while its slider is held, before it is written. */
  const [opacity, setOpacity] = useState<number | null>(null)
  const ref = useRef<HTMLDivElement>(null)
  // Each tick box is named by the label beside it, which points at it by id
  // because the box is a component the label cannot see into.
  const uid = useId()

  // A new selection closes whatever was open for the old one, during render so
  // the old selection's panel is never drawn for the new one.
  const selId = sel?.id ?? null
  const [openFor, setOpenFor] = useState(selId)
  if (selId !== openFor) {
    setOpenFor(selId)
    setOpen(null)
  }
  useEffect(() => {
    if (!open) return
    const close = (e: MouseEvent) => {
      if (!ref.current?.contains(e.target as Node)) setOpen(null)
    }
    window.addEventListener('mousedown', close)
    return () => window.removeEventListener('mousedown', close)
  }, [open])

  // Placed once per selection change, before paint. Not on every pointer move:
  // the bar is a DOM element and the chart repaints far more often than this.
  useLayoutEffect(() => {
    const bar = ref.current
    const pane = bar?.parentElement
    if (!sel || !bar || !pane) return
    const at = placeBar(
      sel.box,
      { width: pane.clientWidth, height: pane.clientHeight },
      { width: bar.offsetWidth, height: bar.offsetHeight }
    )
    // In the lower half of the pane a panel opens upward, so it is not cut off.
    setPos({ ...at, upward: at.top > pane.clientHeight / 2 })
  }, [sel])

  if (!sel) return null

  const toggle = (panel: Panel) => {
    if (panel === 'levels' && open !== 'levels') setLevels(readLevels())
    setOpen(open === panel ? null : panel)
  }
  // The bar's cells after the overlay toolbars: 28 high, text-2 at rest, the
  // soft accent when a toggle is on, and the pressed ground while its panel is
  // open. The toolbar's hit layer takes each cell to 36 on a tablet and 44 on
  // a phone; the bar does not clip, so the layer reaches past its edge.
  const btn = cn(
    TB_HIT,
    'flex h-7 min-w-7 shrink-0 items-center justify-center gap-1 rounded-md px-1.5 text-text-2 transition-colors duration-120 hover:bg-raised hover:text-foreground focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring motion-reduce:transition-none'
  )
  const on = 'bg-brand-soft text-brand hover:bg-brand-soft hover:text-brand'
  const opened = (which: Panel) =>
    open === which && 'bg-pressed text-foreground hover:bg-pressed hover:text-foreground'
  const row =
    'flex h-7 w-full items-center gap-2 rounded-sm px-2 text-left text-xs font-medium text-foreground hover:bg-pressed focus-visible:outline-2 focus-visible:outline-offset-[-2px] focus-visible:outline-ring'
  // The current colour is ringed in the accent, so focus on a swatch is ringed
  // in the text colour: on the current swatch the ring then visibly changes,
  // where an accent focus ring would draw exactly the mark already there.
  const swatch =
    'size-6 rounded-sm border border-line-strong focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-foreground'
  const current = 'outline-2 outline-offset-2 outline-brand outline-solid'
  const check = 'flex h-6 items-center gap-2 text-xs text-foreground'
  // The less used controls: on the bar in a wide pane, in More in a narrow one.
  const wide = 'hidden @lg:flex'
  const narrow = '@lg:hidden'
  const sep = 'h-[18px] w-px shrink-0 bg-line'
  const panel = cn(
    'absolute left-0 z-10 rounded-lg border border-line bg-overlay text-foreground shadow-overlay',
    pos?.upward ? 'bottom-full mb-1' : 'top-full mt-1'
  )
  const commitOpacity = () => {
    if (opacity !== null) onSettings({ 'style.fillOpacity': opacity / 100 })
    setOpacity(null)
  }

  return (
    <div
      ref={ref}
      role="toolbar"
      aria-label={`${sel.name} properties`}
      className="absolute z-30 flex h-[38px] items-center gap-0.5 rounded-lg border border-line bg-overlay p-1 text-foreground shadow-overlay"
      style={pos ? { left: pos.left, top: pos.top } : { left: 0, top: 0, visibility: 'hidden' }}
    >
      <span className="hidden max-w-[9rem] truncate px-2 text-xs font-medium @xl:block">
        {sel.name}
      </span>
      <div className={cn(sep, 'hidden @xl:block')} />

      <button
        type="button"
        title="Colour"
        aria-label="Colour"
        onClick={() => toggle('color')}
        className={cn(btn, opened('color'))}
      >
        <span
          className="size-4 rounded-sm border border-line-strong"
          style={{ background: sel.color }}
        />
      </button>
      <button
        type="button"
        title="Thickness"
        aria-label="Thickness"
        onClick={() => toggle('width')}
        className={cn(btn, 'text-foreground', opened('width'))}
      >
        <span className="font-mono text-xs font-medium">{sel.lineWidth}px</span>
      </button>
      <button
        type="button"
        title="Line style"
        aria-label="Line style"
        onClick={() => toggle('dash')}
        className={cn(btn, 'text-foreground', opened('dash'))}
      >
        <ChromeIcon id={DASH_GLYPH[sel.lineStyle] ?? 'minus'} />
      </button>

      {sel.fill && (
        <button
          type="button"
          title="Fill"
          aria-label="Fill"
          onClick={() => toggle('fill')}
          className={cn(btn, wide, sel.fill.on && 'text-foreground', opened('fill'))}
        >
          <ChromeIcon id="fill" />
        </button>
      )}
      {sel.extend && (
        <button
          type="button"
          title="Extend"
          aria-label="Extend"
          onClick={() => toggle('extend')}
          className={cn(btn, wide, (sel.extend.left || sel.extend.right) && on, opened('extend'))}
        >
          <ChromeIcon id="fit" />
        </button>
      )}
      {sel.levels && (
        <button
          type="button"
          title="Levels"
          aria-label="Levels"
          onClick={() => toggle('levels')}
          className={cn(btn, wide, opened('levels'))}
        >
          <ChromeIcon id="legend" />
        </button>
      )}
      {sel.hasText && (
        <button
          type="button"
          title="Edit text"
          aria-label="Edit text"
          onClick={onEditText}
          className={cn(btn, wide)}
        >
          <ChromeIcon id="text" />
        </button>
      )}

      <div className={sep} />

      <button
        type="button"
        title={sel.locked ? 'Unlock' : 'Lock'}
        aria-label={sel.locked ? 'Unlock drawing' : 'Lock drawing'}
        onClick={() => onStyle({ locked: !sel.locked })}
        className={cn(btn, wide, sel.locked && on)}
      >
        <ChromeIcon id={sel.locked ? 'lock' : 'unlock'} />
      </button>
      <button
        type="button"
        title="Delete"
        aria-label="Delete drawing"
        onClick={onDelete}
        className={btn}
      >
        <ChromeIcon id="trash" />
      </button>
      <button
        type="button"
        title="More"
        aria-label="More drawing actions"
        aria-expanded={open === 'more'}
        onClick={() => toggle('more')}
        className={cn(btn, opened('more'))}
      >
        <ChromeIcon id="more" />
      </button>

      {open === 'color' && (
        <div className={cn(panel, 'grid w-[126px] grid-cols-4 gap-1 p-2')}>
          {SWATCHES.map((c) => (
            <button
              type="button"
              key={c}
              aria-label={c}
              onClick={() => {
                onStyle({ color: c })
                setOpen(null)
              }}
              style={{ background: c }}
              className={cn(swatch, c === sel.color && current)}
            />
          ))}
        </div>
      )}

      {open === 'width' && (
        <div className={cn(panel, 'w-32 p-1')}>
          {WIDTHS.map((w) => (
            <button
              type="button"
              key={w}
              onClick={() => {
                onStyle({ lineWidth: w })
                setOpen(null)
              }}
              className={row}
            >
              <span className="flex h-4 w-8 shrink-0 items-center">
                <span className="w-8 rounded-[2px] bg-current" style={{ height: w }} />
              </span>
              <span className="flex-1 font-mono">{w}px</span>
              {w === sel.lineWidth && <ChromeIcon id="check" />}
            </button>
          ))}
        </div>
      )}

      {open === 'dash' && (
        <div className={cn(panel, 'w-32 p-1')}>
          {DASHES.map((d) => (
            <button
              type="button"
              key={d.value}
              onClick={() => {
                onStyle({ lineStyle: d.value })
                setOpen(null)
              }}
              className={row}
            >
              <ChromeIcon id={DASH_GLYPH[d.value]} className="text-text-2" />
              {/* The row's name has always read with the old text glyph in it;
                  kept for assistive technology while the glyph is drawn. */}
              <span className="sr-only">{d.label} </span>
              <span className="flex-1">{d.value}</span>
              {d.value === sel.lineStyle && <ChromeIcon id="check" />}
            </button>
          ))}
        </div>
      )}

      {open === 'fill' && sel.fill && (
        <div className={cn(panel, 'flex w-44 flex-col gap-2 p-2')}>
          <label htmlFor={`${uid}-fill`} className={check}>
            <TickBox
              id={`${uid}-fill`}
              checked={sel.fill.on}
              onChange={(next) => onSettings({ 'style.fill': next })}
            />
            Fill
          </label>
          <div className="grid w-[108px] grid-cols-4 gap-1">
            {SWATCHES.map((c) => (
              <button
                type="button"
                key={c}
                aria-label={`Fill ${c}`}
                onClick={() => onSettings({ 'style.fill': true, 'style.fillColor': c })}
                style={{ background: c }}
                className={cn(swatch, sel.fill?.on && c === sel.fill.color && current)}
              />
            ))}
          </div>
          <label className="flex h-6 items-center gap-2 text-xs text-text-2">
            Opacity
            <input
              type="range"
              min={0}
              max={100}
              step={5}
              aria-label="Fill opacity"
              value={opacity ?? Math.round(sel.fill.opacity * 100)}
              onChange={(e) => setOpacity(Number(e.target.value))}
              // Written when the slider is let go: one undo step per change,
              // not one per pixel of the drag.
              onPointerUp={commitOpacity}
              onKeyUp={commitOpacity}
              className="h-4 min-w-0 flex-1 cursor-pointer accent-brand focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring"
            />
            <span className="w-8 text-right font-mono tabular-nums">
              {opacity ?? Math.round(sel.fill.opacity * 100)}%
            </span>
          </label>
        </div>
      )}

      {open === 'extend' && sel.extend && (
        <div className={cn(panel, 'flex w-36 flex-col gap-1 p-2')}>
          <label htmlFor={`${uid}-extend-left`} className={check}>
            <TickBox
              id={`${uid}-extend-left`}
              checked={sel.extend.left}
              onChange={(next) => onSettings({ 'style.extendLeft': next })}
            />
            Extend left
          </label>
          <label htmlFor={`${uid}-extend-right`} className={check}>
            <TickBox
              id={`${uid}-extend-right`}
              checked={sel.extend.right}
              onChange={(next) => onSettings({ 'style.extendRight': next })}
            />
            Extend right
          </label>
        </div>
      )}

      {open === 'levels' && levels && (
        <div className={cn(panel, 'p-2')}>
          <DrawingLevelsEditor
            levels={levels}
            onChange={onLevels}
            onLabels={(next) => onSettings({ 'style.showLabels': next })}
          />
        </div>
      )}

      {open === 'more' && (
        <div className={cn(panel, 'left-auto right-0 w-48 p-[3px]')}>
          <div className="h-6 truncate px-2 text-xs font-medium uppercase leading-6 tracking-[0.06em] text-text-3 font-stretch-[90%] @xl:hidden">
            {sel.name}
          </div>
          {sel.fill && (
            <button type="button" className={cn(row, narrow)} onClick={() => setOpen('fill')}>
              <ChromeIcon id="fill" className="text-text-2" />
              Fill...
            </button>
          )}
          {sel.extend && (
            <button type="button" className={cn(row, narrow)} onClick={() => setOpen('extend')}>
              <ChromeIcon id="fit" className="text-text-2" />
              Extend...
            </button>
          )}
          {sel.levels && (
            <button type="button" className={cn(row, narrow)} onClick={() => toggle('levels')}>
              <ChromeIcon id="legend" className="text-text-2" />
              Levels...
            </button>
          )}
          {sel.hasText && (
            <button
              type="button"
              className={cn(row, narrow)}
              onClick={() => {
                setOpen(null)
                onEditText()
              }}
            >
              <ChromeIcon id="text" className="text-text-2" />
              {/* The letter that stood in for the glyph stays in the row's name. */}
              <span className="sr-only">T</span>
              Edit text...
            </button>
          )}
          <button
            type="button"
            className={cn(row, narrow)}
            onClick={() => {
              setOpen(null)
              onStyle({ locked: !sel.locked })
            }}
          >
            <ChromeIcon id="lock" className="text-text-2" />
            {sel.locked ? 'Unlock' : 'Lock'}
          </button>
          <button
            type="button"
            className={row}
            onClick={() => {
              setOpen(null)
              onDuplicate()
            }}
          >
            <ChromeIcon id="duplicate" className="text-text-2" />
            Duplicate
          </button>
          <button
            type="button"
            className={row}
            onClick={() => {
              setOpen(null)
              onOrder('front')
            }}
          >
            <ChromeIcon id="front" className="text-text-2" />
            Bring to front
          </button>
          <button
            type="button"
            className={row}
            onClick={() => {
              setOpen(null)
              onOrder('back')
            }}
          >
            <ChromeIcon id="back" className="text-text-2" />
            Send to back
          </button>
          <button
            type="button"
            className={row}
            onClick={() => {
              setOpen(null)
              onHide()
            }}
          >
            <ChromeIcon id="eye-off" className="text-text-2" />
            Hide
          </button>
        </div>
      )}
    </div>
  )
}
