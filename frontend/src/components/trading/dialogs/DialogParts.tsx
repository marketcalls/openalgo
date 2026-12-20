/**
 * The close button of the chart's short forms that have one (chart settings,
 * the Renko and point and figure form, a study's settings, the study picker
 * and a drawing's text) and of the terminal dialogs that turn the dialog
 * primitive's own close off: the order ticket, symbol search, indicator
 * templates and the custom interval. The short forms' class strings are in
 * `dialogLook.ts`.
 */
import type { ComponentProps } from 'react'
import { ChromeIcon } from '@/lib/trading/glyphs'
import { cn } from '@/lib/utils'

/**
 * The close button: 44 on a phone, 36 on a tablet and 32 from 1280, as the
 * app's own dialogs draw theirs, round the engine's close glyph. It takes a
 * button's props, so a pane form passes its own click and a dialog wraps it in
 * its close primitive, and a caller that pins it to a corner adds the place.
 */
export function CloseButton({ className, ...props }: ComponentProps<'button'>) {
  return (
    <button
      type="button"
      aria-label="Close"
      className={cn(
        'inline-flex size-11 shrink-0 items-center justify-center rounded-md text-text-2 transition-colors duration-120 ease-out hover:bg-raised hover:text-foreground focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring active:bg-pressed disabled:pointer-events-none motion-reduce:transition-none md:size-9 xl:size-8',
        className
      )}
      {...props}
    >
      <ChromeIcon id="close" />
    </button>
  )
}
