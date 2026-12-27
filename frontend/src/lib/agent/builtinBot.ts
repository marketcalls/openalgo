import type { AnyBot, BotListing, BuiltinBot } from '@/api/agent'
import { BUILTIN_LOOK } from './mascot/look'

/** The built-in bot's name until the trader renames it: the server's `BUILTIN_BOT_NAME`. */
export const BUILTIN_NAME = 'OpenAlgo'

/** Draws the built-in bot while the bot listing loads, as a new install keeps it. */
const LOADING: BuiltinBot = {
  id: null,
  name: BUILTIN_NAME,
  description: null,
  instructions: null,
  ...BUILTIN_LOOK,
  model_id: null,
  reasoning_effort: null,
  toolkits: null,
  connectors: null,
  skills: [],
  may_trade: true,
  paper: false,
  archived: false,
  position: 0,
  automations_on: true,
  created_at: '',
  updated_at: '',
}

/** The built-in bot as stored, or as a new install keeps it while `listing` loads. */
export function builtinOf(listing: BotListing | undefined): BuiltinBot {
  return listing?.builtin ?? LOADING
}

/** The bot `botId` names in `listing`, null naming the built-in bot; null when it is gone. */
export function botOf(listing: BotListing | undefined, botId: number | null): AnyBot | null {
  if (botId === null) return builtinOf(listing)
  return listing?.bots.find((bot) => bot.id === botId) ?? null
}
