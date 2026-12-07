import type { MascotBeatCue, MascotState } from '@/lib/agent/mascot/motion'
import { Mascot } from './Mascot'

export interface BotAvatarProps {
  /** Names the mascot for assistive tech when nothing beside it does. */
  name?: string
  /** A palette name or `#rrggbb`. */
  color?: string | null
  /** The ink of the face; null or absent cuts it out of the body. */
  faceColor?: 'white' | 'black' | null
  /** The body's shape; null or absent is the candle. */
  shape?: string | null
  /** Width and height in px. */
  size?: number
  state?: MascotState
  animated?: boolean
  beat?: MascotBeatCue | null
  glance?: { x: number; y: number } | null
  /** True when the bot's name is not written beside the avatar. */
  labelled?: boolean
  className?: string
}

/** A bot's mascot in its colour. Decorative unless `labelled`: the name usually sits beside it. */
export function BotAvatar({ name, color, size = 32, labelled = false, ...rest }: BotAvatarProps) {
  return <Mascot size={size} color={color} label={labelled ? name : undefined} {...rest} />
}
