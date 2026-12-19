import { cn } from '@/lib/utils'

/**
 * The Analyzer draft tape: a 4px diagonal accent hatch along the top edge, so
 * a page reached in Analyze mode cannot be mistaken for Live. Keyed on the
 * .analyzer class the theme store sets, never on the mode in code.
 */
export function DraftTape({ className }: { className?: string }) {
  return (
    <div
      aria-hidden="true"
      className={cn(
        'hidden h-1 shrink-0 bg-[repeating-linear-gradient(135deg,var(--brand)_0_1.5px,transparent_1.5px_5px)] [.analyzer_&]:block',
        className
      )}
    />
  )
}
