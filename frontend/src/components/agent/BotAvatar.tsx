import { cn } from '@/lib/utils'

/**
 * The colours a bot can wear. The stored value is the key; an unknown or
 * missing key draws the neutral one.
 */
export const BOT_COLORS = {
  slate: 'bg-muted text-foreground',
  blue: 'bg-blue-500/15 text-blue-700 dark:text-blue-300',
  green: 'bg-emerald-500/15 text-emerald-700 dark:text-emerald-300',
  amber: 'bg-amber-500/15 text-amber-700 dark:text-amber-300',
  rose: 'bg-rose-500/15 text-rose-700 dark:text-rose-300',
  violet: 'bg-purple-500/15 text-purple-700 dark:text-purple-300',
} as const

export type BotColor = keyof typeof BOT_COLORS

export function isBotColor(value: string | null | undefined): value is BotColor {
  return value != null && value in BOT_COLORS
}

const SIZES = {
  sm: 'size-6 text-[11px]',
  md: 'size-8 text-xs',
} as const

export interface BotAvatarProps {
  name: string
  color?: string | null
  size?: keyof typeof SIZES
  className?: string
}

/** A bot's initial on its colour. Decorative: the name always sits beside it. */
export function BotAvatar({ name, color, size = 'md', className }: BotAvatarProps) {
  const initial = name.trim().charAt(0).toUpperCase() || '?'
  return (
    <span
      aria-hidden
      className={cn(
        'inline-flex shrink-0 items-center justify-center rounded-full font-medium',
        SIZES[size],
        BOT_COLORS[isBotColor(color) ? color : 'slate'],
        className
      )}
    >
      {initial}
    </span>
  )
}
