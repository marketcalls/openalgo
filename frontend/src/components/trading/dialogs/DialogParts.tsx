/**
 * The two drawn parts the chart's short forms share: the select caret and the
 * close button in the title row. Their class strings are in `dialogLook.ts`.
 */
import { ChromeIcon } from '@/lib/trading/glyphs'

/** The caret a select draws in place of the native one. */
export function SelectCaret() {
  return (
    <ChromeIcon
      id="chevron-down"
      className="pointer-events-none absolute top-1/2 right-[5px] -translate-y-1/2 text-text-3"
    />
  )
}

/**
 * The close button in the title row: a 28 glyph button, whose hit area grows
 * to 44 on a phone without changing what is drawn.
 */
export function CloseButton({ onClick }: { onClick(): void }) {
  return (
    <button
      type="button"
      onClick={onClick}
      aria-label="Close"
      className="relative inline-flex size-7 shrink-0 items-center justify-center rounded-md text-text-2 transition-colors duration-120 hover:bg-raised hover:text-foreground focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring active:bg-pressed max-md:after:absolute max-md:after:-inset-2"
    >
      <ChromeIcon id="close" />
    </button>
  )
}
