import { BOT_COLORS, isBotColor } from '@/lib/agent/botColors'
import { cn } from '@/lib/utils'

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
