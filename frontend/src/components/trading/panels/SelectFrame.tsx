/**
 * The frame a panel's native select sits in, so it draws the app's chevron
 * rather than each browser's own arrow.
 *
 * The select itself is untouched: still native, so its keyboard, its option
 * list and its label stay exactly the browser's. Only the arrow is replaced,
 * which is why the select inside carries `appearance-none` and room on its
 * right for the glyph drawn here.
 */
import type { ReactNode } from 'react'
import { ChromeIcon } from '@/lib/trading/glyphs'
import { cn } from '@/lib/utils'

/** Layered onto the select inside a frame: no native arrow, room for the glyph. */
export const FRAMED_SELECT = 'w-full appearance-none pr-7'

export function SelectFrame({ className, children }: { className?: string; children: ReactNode }) {
  return (
    <div className={cn('relative flex min-w-0', className)}>
      {children}
      <ChromeIcon
        id="chevron-down"
        size={12}
        className="pointer-events-none absolute top-1/2 right-2.5 -translate-y-1/2 text-text-3"
      />
    </div>
  )
}
