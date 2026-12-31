import type { AnyBot, BotValues } from '@/api/agent'

/** What a bot's mascot wears. */
export type BotLook = Required<Pick<BotValues, 'color' | 'face_color' | 'shape'>>

/**
 * The built-in bot's look on a new install, on an upgrade and after Reset
 * look: the server's `BUILTIN_BOT_LOOK`. It also draws the built-in bot while
 * the bot listing loads.
 */
export const BUILTIN_LOOK = {
  color: 'green',
  face_color: null,
  shape: 'hexagon',
} as const satisfies BotLook

/** Another bot's look after Reset look. */
export const RESET_LOOK = {
  color: 'green',
  face_color: null,
  shape: null,
} as const satisfies BotLook

/** The look Reset look gives `bot`. */
export function resetLookOf(bot: Pick<AnyBot, 'id'>): BotLook {
  return bot.id === null ? BUILTIN_LOOK : RESET_LOOK
}
