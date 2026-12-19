/** Edit drawing content with only the controls supported by its published schema. */
import { useEffect, useId, useRef, useState } from 'react'
import { Button } from '@/components/ui/button'
import { Textarea } from '@/components/ui/textarea'
import { DRAW_TOOL_METADATA } from '@/lib/trading/drawingToolMetadata'
import { ChromeIcon } from '@/lib/trading/glyphs'
import type { DrawTextStyle } from '@/lib/trading/terminal'
import { cn } from '@/lib/utils'
import { TickBox } from './TickBox'

export interface TextRequest {
  id: string
  tool: string
  style: DrawTextStyle
}

interface Props {
  req: TextRequest | null
  onSubmit(id: string, value: DrawTextStyle): void
  onClose(): void
}

const SIZES = [10, 11, 12, 14, 16, 20, 24, 28, 32, 40]

export function DrawingTextDialog({ req, onSubmit, onClose }: Props) {
  const [v, setV] = useState<DrawTextStyle | null>(null)
  const ref = useRef<HTMLTextAreaElement>(null)
  const wrapId = useId()

  useEffect(() => {
    setV(req ? { ...req.style } : null)
    if (req) {
      // Focus and select, so editing an existing note is type-over.
      const t = setTimeout(() => {
        ref.current?.focus()
        ref.current?.select()
      }, 0)
      return () => clearTimeout(t)
    }
  }, [req])

  if (!req || !v) return null

  const fields = DRAW_TOOL_METADATA[req.tool]?.fields ?? []
  const supports = (field: string) => fields.includes(`text.${field}`)

  const set = <K extends keyof DrawTextStyle>(k: K, val: DrawTextStyle[K]) =>
    setV((p) => (p ? { ...p, [k]: val } : p))

  const commit = () => {
    // finally: this dialog is a full-pane overlay, so if onSubmit throws and
    // onClose is skipped, an invisible overlay swallows every subsequent chart
    // click and the chart looks dead.
    try {
      onSubmit(req.id, v)
    } finally {
      onClose()
    }
  }

  const tog =
    'flex size-7 items-center justify-center rounded-md border border-edge text-sm text-foreground transition-colors duration-120 hover:bg-raised focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring motion-reduce:transition-none'
  const togOn = 'border-brand bg-brand-soft text-brand hover:bg-brand-soft'
  // The browser's colour well, drawn as the 36 by 28 swatch button: the edge
  // and raised ground of a control, the colour inset 28 by 20.
  const swatch =
    'h-7 w-9 shrink-0 cursor-pointer appearance-none rounded-md border border-edge bg-raised p-[3px] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring disabled:cursor-not-allowed [&::-moz-color-swatch]:rounded-sm [&::-moz-color-swatch]:border-0 [&::-webkit-color-swatch-wrapper]:p-0 [&::-webkit-color-swatch]:rounded-sm [&::-webkit-color-swatch]:border-0'
  const line = 'flex h-7 items-center gap-2 text-sm text-foreground'

  return (
    <div
      className="absolute inset-0 z-40 flex items-center justify-center bg-[var(--scrim)]"
      onMouseDown={(e) => e.target === e.currentTarget && onClose()}
      role="presentation"
    >
      {/* Capped to the pane, which in a four-chart grid is shorter than the
          dialog: the body scrolls between the title and the buttons, so Ok and
          Cancel stay on screen. Its rows keep their height (no shrink), so the
          note field scrolls into view rather than being squeezed. */}
      <div className="relative flex max-h-[calc(100%-1rem)] w-80 max-w-[calc(100%-2rem)] flex-col rounded-xl border border-line bg-overlay text-foreground shadow-overlay">
        <div className="flex shrink-0 items-center pl-5 pr-14 pt-5">
          <h3 className="min-w-0 truncate text-base font-semibold">
            {DRAW_TOOL_METADATA[req.tool]?.name ?? 'Text'}
          </h3>
          {/* 32 on a desktop, 36 on a tablet and 44 on a phone, as every
              dialog's close is, with its glyph level with the title. */}
          <button
            type="button"
            onClick={onClose}
            aria-label="Close"
            className="absolute right-2.5 top-2.5 inline-flex size-11 items-center justify-center rounded-md text-text-2 transition-colors duration-120 hover:bg-raised hover:text-foreground focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring active:bg-pressed motion-reduce:transition-none md:right-3.5 md:top-3.5 md:size-9 xl:right-4 xl:top-4 xl:size-8"
          >
            <ChromeIcon id="close" />
          </button>
        </div>

        <div className="flex min-h-0 flex-col gap-3 overflow-y-auto px-5 pb-5 pt-3 *:shrink-0">
          {/* Colour, size, bold, italic: one row, as a text properties panel shows it. */}
          <div className="flex items-center gap-2">
            <input
              type="color"
              value={v.color}
              onChange={(e) => set('color', e.target.value)}
              aria-label="Font colour"
              className={swatch}
            />
            <div className="relative">
              <select
                value={v.fontSize}
                onChange={(e) => set('fontSize', Number(e.target.value))}
                aria-label="Font size"
                className="h-7 w-[68px] cursor-pointer appearance-none rounded-md border border-edge bg-raised pl-2 pr-6 font-mono text-xs text-foreground outline-none transition-colors duration-120 focus-visible:border-brand focus-visible:outline-solid focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring motion-reduce:transition-none"
              >
                {SIZES.map((n) => (
                  <option key={n} value={n}>
                    {n}
                  </option>
                ))}
              </select>
              <ChromeIcon
                id="chevron-down"
                className="pointer-events-none absolute right-1.5 top-1/2 -translate-y-1/2 text-text-3"
              />
            </div>
            <button
              type="button"
              aria-label="Bold"
              aria-pressed={v.bold}
              onClick={() => set('bold', !v.bold)}
              className={cn(tog, 'font-bold', v.bold && togOn)}
            >
              B
            </button>
            <button
              type="button"
              aria-label="Italic"
              aria-pressed={v.italic}
              onClick={() => set('italic', !v.italic)}
              className={cn(tog, 'italic', v.italic && togOn)}
            >
              I
            </button>
          </div>

          {req.tool === 'table' && (
            <p className="text-xs text-text-2">
              Separate columns with | and use Shift+Enter for a new row. The first row is the
              header.
            </p>
          )}
          <Textarea
            ref={ref}
            value={v.text}
            onChange={(e) => set('text', e.target.value)}
            onKeyDown={(e) => {
              // Enter commits; Shift+Enter is a newline, which the renderer
              // honours. Escape abandons.
              if (e.key === 'Enter' && !e.shiftKey) {
                e.preventDefault()
                commit()
              }
              if (e.key === 'Escape') onClose()
            }}
            rows={4}
            placeholder="Type a note. Shift+Enter for a new line."
            className="min-h-0 resize-none"
          />

          {/* Each toggle owns its colour, which stays visible but inert while
              the toggle is off, so its value survives being switched off. */}
          {supports('backgroundColor') && (
            <label className={line}>
              {supports('background') && (
                <TickBox checked={v.background} onChange={(next) => set('background', next)} />
              )}
              <span className="flex-1">Background</span>
              <input
                type="color"
                value={v.backgroundColor}
                onChange={(e) => set('backgroundColor', e.target.value)}
                aria-label="Background colour"
                disabled={!v.background}
                className={cn(swatch, !v.background && 'opacity-50')}
              />
            </label>
          )}

          {supports('border') && (
            <label className={line}>
              <TickBox checked={v.border} onChange={(next) => set('border', next)} />
              <span className="flex-1">Border</span>
              <input
                type="color"
                value={v.borderColor}
                onChange={(e) => set('borderColor', e.target.value)}
                aria-label="Border colour"
                disabled={!v.border}
                className={cn(swatch, !v.border && 'opacity-50')}
              />
            </label>
          )}

          {supports('wrap') && (
            <label htmlFor={wrapId} className={line}>
              <TickBox id={wrapId} checked={v.wrap} onChange={(next) => set('wrap', next)} />
              <span className="flex-1">Text wrap</span>
            </label>
          )}
        </div>

        {/* A rule between parts of the panel, so it dashes in analyzer mode. */}
        <div className="flex shrink-0 justify-end gap-2 border-t border-line px-5 py-3 [--tw-border-style:var(--rule-style)]">
          <Button type="button" variant="outline" onClick={onClose}>
            Cancel
          </Button>
          <Button type="button" onClick={commit}>
            Ok
          </Button>
        </div>
      </div>
    </div>
  )
}
