import { CircleAlert } from 'lucide-react'
import type { ReactNode } from 'react'
import { Badge } from '@/components/ui/badge'
import { cn } from '@/lib/utils'
import { MICRO, PILL } from './scalpLook'

interface FieldProps {
  label: ReactNode
  children: ReactNode
  /** Where the label moves beside its control: md for toolbar fields, xl elsewhere. */
  inlineFrom?: 'md' | 'xl'
  /** False keeps the label for assistive technology only on a phone, where the row says what it is. */
  phoneLabel?: boolean
  className?: string
}

/** A micro label over its control, or beside it once there is room. */
export function Field({
  label,
  children,
  inlineFrom = 'xl',
  phoneLabel = true,
  className,
}: FieldProps) {
  return (
    <div
      className={cn(
        'flex min-w-0 flex-col gap-1.5',
        inlineFrom === 'md'
          ? 'md:flex-row md:items-center md:gap-2'
          : 'xl:flex-row xl:items-center xl:gap-2',
        className
      )}
    >
      <span className={cn(MICRO, !phoneLabel && 'max-md:sr-only')}>{label}</span>
      {children}
    </div>
  )
}

// The key characters in the hint read as keys: mono, one step stronger.
const KEY_PATTERN = /(↑\/→|↓\/←|↑|↓|→|←|F6|F7)/

/** The keys hint, its key characters set apart. The words are the source's own. */
export function KeysHint({ text, className }: { text: string; className?: string }) {
  return (
    <span className={cn('text-xs leading-4 text-text-3', className)}>
      {/* The hint is a fixed string split once, so a part's place is its identity. */}
      {text.split(KEY_PATTERN).map((part, index) =>
        index % 2 === 1 ? (
          <span key={index} className="font-mono text-text-2">
            {part}
          </span>
        ) : (
          part
        )
      )}
    </span>
  )
}

/** The feed's warning under the order deck, in the source's own words. */
export function FeedBanner({ children, className }: { children: ReactNode; className?: string }) {
  return (
    <div
      className={cn(
        'flex items-start gap-2 rounded-md border border-loss/40 bg-loss-soft px-3 py-2 text-sm leading-5 text-foreground',
        className
      )}
    >
      <CircleAlert aria-hidden="true" className="mt-0.5 size-4 shrink-0 text-loss" />
      <span>{children}</span>
    </div>
  )
}

export type FeedTone = 'status-done' | 'status-working' | 'status-failed'

/** The feed's state as a pill with a dot, never drawn like the mode plate. */
export function FeedPill({ label, tone }: { label: string; tone: FeedTone }) {
  return (
    <Badge variant={tone} className={PILL}>
      {label}
    </Badge>
  )
}
