import { mascotFill } from '@/lib/agent/mascot/palette'
import { cn } from '@/lib/utils'

const DELAYS_MS = [0, 200, 400] as const

interface WorkingDotsProps {
  /** The working bot's colour. */
  color: string | null
  /** Each dot's width in pixels. */
  size?: number
  className?: string
}

/** Three dots in the bot's colour, pulsing in turn while it works. */
export function WorkingDots({ color, size = 4, className }: WorkingDotsProps) {
  const fill = mascotFill(color)
  return (
    <span
      aria-hidden
      className={cn('inline-flex items-center', className)}
      style={{ gap: size * 0.75 }}
      data-testid="working-dots"
    >
      {DELAYS_MS.map((delay) => (
        <span
          key={delay}
          className="working-dot rounded-full"
          style={{
            width: size,
            height: size,
            backgroundColor: fill,
            animationDelay: `${delay}ms`,
          }}
        />
      ))}
    </span>
  )
}
