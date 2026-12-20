/**
 * A frame for a native select on the terminal (the replay bar, the dialogs,
 * the chart's short forms and the panels' forms), so it draws the
 * terminal's own chevron rather than the browser's arrow, which differs from
 * one system to the next. The chevron dims with a disabled
 * select, so the pair reads as one control.
 *
 * The select itself is untouched: still native, so its keyboard, its option
 * list, its label and its change event stay exactly the browser's. Only the
 * arrow is replaced, which is why the select inside carries `appearance-none`
 * and room on its right for the glyph drawn here. The frame is a span, so it
 * can sit inside a label that also holds the select's words.
 */
import type { ReactNode } from 'react'
import { ChromeIcon } from '@/lib/trading/glyphs'
import { cn } from '@/lib/utils'

/** Layered onto the select inside a frame: no native arrow, room for the glyph. */
export const FRAMED_SELECT = 'w-full appearance-none pr-7'

export function SelectFrame({ className, children }: { className?: string; children: ReactNode }) {
  return (
    <span className={cn('relative flex min-w-0 has-disabled:[&>svg]:opacity-50', className)}>
      {children}
      <ChromeIcon
        id="chevron-down"
        size={12}
        className="pointer-events-none absolute top-1/2 right-2.5 -translate-y-1/2 text-text-3"
      />
    </span>
  )
}
