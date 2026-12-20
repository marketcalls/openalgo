import { Check } from 'lucide-react'
import { cn } from '@/lib/utils'
import { SCHEDULE_DAYS } from '@/types/python-strategy'

/**
 * The seven day toggles of a schedule. The accent stays on the small check
 * box, the one place a selection may use it; the chip itself only presses in.
 * 36 high from 768 and 44 on a phone, where they wrap three to a row.
 */
export function DayChips({
  selected,
  onToggle,
}: {
  selected: string[]
  onToggle(day: string): void
}) {
  return (
    <div className="flex flex-wrap gap-2">
      {SCHEDULE_DAYS.map((day) => {
        const on = selected.includes(day.value)
        return (
          <button
            type="button"
            key={day.value}
            aria-pressed={on}
            className={cn(
              'text-foreground flex h-11 grow cursor-pointer items-center gap-2 rounded-md border px-3 text-sm leading-5 transition-colors duration-120 ease-out motion-reduce:transition-none md:h-9 md:grow-0',
              'focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring',
              on
                ? 'bg-pressed border-line-strong font-medium'
                : 'bg-surface border-edge text-text-2 hover:bg-raised hover:text-foreground'
            )}
            onClick={() => onToggle(day.value)}
          >
            <span
              aria-hidden="true"
              className={cn(
                'flex size-4 shrink-0 items-center justify-center rounded-sm border',
                on ? 'border-brand bg-brand text-on-brand' : 'border-edge bg-raised'
              )}
            >
              {on ? <Check className="size-3.5" strokeWidth={2.5} /> : null}
            </span>
            <span>{day.label}</span>
          </button>
        )
      })}
    </div>
  )
}
