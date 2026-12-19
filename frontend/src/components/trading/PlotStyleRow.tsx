/**
 * One plot's row in an indicator's Style tab: an enable checkbox, the plot
 * title, and a combined colour + line preview button that opens the full
 * appearance popover (palette, opacity, thickness, line style).
 *
 * The style inputs the registry generates are flat (`<plot>:color`,
 * `<plot>:opacity`, ...) but each carries the plot title as its `group`, so the
 * form can present them per plot the way a charting package does.
 */
import { useCallback, useEffect, useRef, useState } from 'react'
import { ChromeIcon } from '@/lib/trading/glyphs'
import type { IndicatorField } from '@/lib/trading/terminal'
import { cn } from '@/lib/utils'
import { TickBox } from './TickBox'

/** 10x10 palette: a greyscale row, then hue columns light→dark. */
// biome-ignore format: kept as the two rows of five the palette is read in
const HUES = [
  '#f23645', '#ff9800', '#ffd700', '#4caf50', '#00bcd4',
  '#2196f3', '#3f51b5', '#673ab7', '#9c27b0', '#e91e63',
]
// biome-ignore format: kept as the two rows of five the palette is read in
const GREYS = [
  '#ffffff', '#e0e0e0', '#c7c7c7', '#adadad', '#949494',
  '#7a7a7a', '#616161', '#474747', '#2e2e2e', '#000000',
]
/** Mix a hue toward white (t<0) or black (t>0). */
function shade(hex: string, t: number): string {
  const n = Number.parseInt(hex.slice(1), 16)
  const to = t >= 0 ? 0 : 255
  const k = Math.abs(t)
  const ch = (v: number) => Math.round(v + (to - v) * k)
  const r = ch((n >> 16) & 255)
  const g = ch((n >> 8) & 255)
  const b = ch(n & 255)
  return `#${((r << 16) | (g << 8) | b).toString(16).padStart(6, '0')}`
}
const TINTS = [-0.7, -0.45, -0.2, 0, 0.2, 0.4, 0.55, 0.7]
const WIDTHS = [1, 2, 3, 4]
const DASHES: { value: string; dash: string }[] = [
  { value: 'solid', dash: '' },
  { value: 'dashed', dash: '6 4' },
  { value: 'dotted', dash: '1.5 4' },
]

interface Props {
  title: string
  fields: IndicatorField[]
  values: Record<string, unknown>
  onChange(key: string, v: unknown): void
}

export function PlotStyleRow({ title, fields, values, onChange }: Props) {
  const [open, setOpen] = useState(false)
  const [at, setAt] = useState<{ top: number; left: number }>({ top: 0, left: 0 })
  const ref = useRef<HTMLDivElement>(null)
  const btnRef = useRef<HTMLButtonElement>(null)

  /**
   * The dialog body scrolls, and an absolutely-positioned popover inside it
   * gets clipped, which is also what was forcing a scrollbar to appear. A
   * fixed popover is positioned against the viewport instead, so no ancestor's
   * overflow can touch it; flip it above the button when it would run off the
   * bottom.
   */
  const place = useCallback(() => {
    const r = btnRef.current?.getBoundingClientRect()
    if (!r) return
    // The popover's drawn height: palette, custom colour, and the three
    // labelled rows at the 12 gap and 16 padding the popover is drawn with.
    const H = 436
    const W = 248
    const below = r.bottom + 6
    const top = below + H > window.innerHeight ? Math.max(8, r.top - H - 6) : below
    setAt({ top, left: Math.max(8, Math.min(r.right - W, window.innerWidth - W - 8)) })
  }, [])

  useEffect(() => {
    if (!open) return
    const close = (e: MouseEvent) => {
      if (!ref.current?.contains(e.target as Node)) setOpen(false)
    }
    // Re-place rather than drift: the popover is fixed, so a scroll or resize
    // would otherwise leave it detached from its button.
    const reposition = () => place()
    window.addEventListener('mousedown', close)
    window.addEventListener('resize', reposition)
    window.addEventListener('scroll', reposition, true)
    return () => {
      window.removeEventListener('mousedown', close)
      window.removeEventListener('resize', reposition)
      window.removeEventListener('scroll', reposition, true)
    }
  }, [open, place])

  const find = (t: string, label?: string) =>
    fields.find((f) => (label ? f.label === label : f.type === t))
  const colorF = fields.find((f) => f.type === 'color')
  const opacityF = find('number', 'Opacity')
  const widthF = find('number', 'Thickness')
  const dashF = find('select', 'Line style')

  const color = (colorF && (values[colorF.key] as string)) || '#4f8cff'
  const opacity = opacityF ? Number(values[opacityF.key] ?? 100) : 100
  const width = widthF ? Number(values[widthF.key] ?? 1.5) : 1.5
  const dash = dashF ? String(values[dashF.key] ?? 'solid') : 'solid'
  const dashArray = DASHES.find((d) => d.value === dash)?.dash ?? ''

  /** Choosing a swatch is a decision, so it commits and dismisses. */
  const pickColor = (c: string) => {
    if (colorF) onChange(colorF.key, c)
    setOpen(false)
  }

  // The checkbox is opacity-driven: the registry generates no per-plot visible
  // flag, and zero opacity is exactly "drawn but invisible".
  const enabled = opacity > 0
  const toggle = () => opacityF && onChange(opacityF.key, enabled ? 0 : 100)

  return (
    <div className="flex h-7 items-center gap-2" ref={ref}>
      <TickBox checked={enabled} onChange={toggle} label={`${title} visible`} />
      <span className="flex-1 truncate text-sm text-foreground">{title}</span>

      <div className="relative">
        <button
          type="button"
          ref={btnRef}
          onClick={() => {
            place()
            setOpen((v) => !v)
          }}
          aria-label={`${title} appearance`}
          className={cn(
            'flex h-7 w-[76px] shrink-0 items-center gap-1.5 rounded-md border px-1.5 transition-colors duration-120 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring motion-reduce:transition-none',
            open ? 'border-brand' : 'border-edge hover:border-text-2'
          )}
        >
          <span
            className="size-4 shrink-0 rounded-[3px]"
            style={{ background: color, opacity: Math.max(0.15, opacity / 100) }}
          />
          <svg viewBox="0 0 40 12" className="h-3 flex-1" aria-hidden="true">
            <line
              x1="1"
              y1="6"
              x2="39"
              y2="6"
              stroke={color}
              strokeWidth={Math.min(4, width)}
              strokeDasharray={dashArray}
              opacity={Math.max(0.15, opacity / 100)}
            />
          </svg>
        </button>

        {open && (
          <div
            className="fixed z-[60] flex w-[248px] flex-col gap-3 rounded-lg border border-line bg-overlay px-[15px] py-4 text-foreground shadow-overlay"
            style={{ top: at.top, left: at.left }}
          >
            {/* Palette */}
            <div className="grid grid-cols-[repeat(10,18px)] gap-1">
              {GREYS.map((c) => (
                <Swatch key={c} c={c} on={c === color} pick={() => pickColor(c)} />
              ))}
              {TINTS.map((t) =>
                HUES.map((h) => {
                  const c = shade(h, t)
                  return (
                    <Swatch key={`${h}${t}`} c={c} on={c === color} pick={() => pickColor(c)} />
                  )
                })
              )}
            </div>

            {/* Custom colour */}
            <label className="flex h-5 w-fit cursor-pointer items-center text-text-2 hover:text-foreground has-[:focus-visible]:outline-2 has-[:focus-visible]:outline-offset-2 has-[:focus-visible]:outline-ring">
              <ChromeIcon id="plus" />
              <input
                type="color"
                value={color}
                onChange={(e) => colorF && onChange(colorF.key, e.target.value)}
                aria-label="Custom colour"
                className="h-0 w-0 opacity-0"
              />
            </label>

            {opacityF && (
              <div className="flex flex-col gap-1">
                <p className="text-xs text-text-2">Opacity</p>
                <div className="flex items-center gap-2">
                  <input
                    type="range"
                    min={0}
                    max={100}
                    value={opacity}
                    onChange={(e) => onChange(opacityF.key, Number(e.target.value))}
                    aria-label="Opacity"
                    className="h-1 min-w-0 flex-1 cursor-pointer accent-brand focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring"
                    style={{
                      background: `linear-gradient(to right, transparent, ${color})`,
                      borderRadius: 999,
                    }}
                  />
                  <span className="flex h-6 w-12 shrink-0 items-center justify-center rounded-sm border border-edge font-mono text-xs text-foreground">
                    {opacity}%
                  </span>
                </div>
              </div>
            )}

            {widthF && (
              <div className="flex flex-col gap-1">
                <p className="text-xs text-text-2">Thickness</p>
                <div className="grid grid-cols-4 gap-1">
                  {WIDTHS.map((w) => (
                    <button
                      type="button"
                      key={w}
                      onClick={() => onChange(widthF.key, w)}
                      aria-label={`${w} px`}
                      className={cn(
                        OPTION,
                        Math.round(width) === w ? 'border-brand' : 'border-edge hover:bg-raised'
                      )}
                    >
                      <span className="w-6 rounded-[2px] bg-foreground" style={{ height: w }} />
                    </button>
                  ))}
                </div>
              </div>
            )}

            {dashF && (
              <div className="flex flex-col gap-1">
                <p className="text-xs text-text-2">Line style</p>
                <div className="grid grid-cols-3 gap-1">
                  {DASHES.map((d) => (
                    <button
                      type="button"
                      key={d.value}
                      onClick={() => onChange(dashF.key, d.value)}
                      aria-label={d.value}
                      className={cn(
                        OPTION,
                        dash === d.value ? 'border-brand' : 'border-edge hover:bg-raised'
                      )}
                    >
                      <svg
                        viewBox="0 0 40 8"
                        className="h-2 w-9 text-foreground"
                        aria-hidden="true"
                      >
                        <line
                          x1="1"
                          y1="4"
                          x2="39"
                          y2="4"
                          stroke="currentColor"
                          strokeWidth={2}
                          strokeDasharray={d.dash}
                        />
                      </svg>
                    </button>
                  ))}
                </div>
              </div>
            )}
          </div>
        )}
      </div>
    </div>
  )
}

/** A thickness or line style choice: 28 high on the control edge, the accent edge when chosen. */
const OPTION =
  'flex h-7 items-center justify-center rounded-sm border transition-colors duration-120 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring motion-reduce:transition-none'

/** The two ends of the grey row would vanish into a light or dark ground without an edge. */
const EDGED = new Set(['#ffffff', '#000000'])

/**
 * A palette colour. The current one is ringed in the accent, so focus is ringed
 * in the text colour: on the current swatch the ring then visibly changes,
 * where an accent focus ring would draw exactly the mark already there.
 */
function Swatch({ c, on, pick }: { c: string; on: boolean; pick(): void }) {
  return (
    <button
      type="button"
      onClick={pick}
      aria-label={c}
      style={{ background: c }}
      className={cn(
        'size-[18px] rounded-sm focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-foreground',
        EDGED.has(c) && 'border border-line',
        on && 'outline-2 outline-offset-1 outline-brand outline-solid'
      )}
    />
  )
}
