import type { AnyBot, Bot } from '@/api/agent'

/** The jobs a new bot offers to set itself up for, in the order shown. */
export const SETUP_JOBS: readonly string[] = [
  'Watching the market and my watchlist',
  'Options: chains, Greeks and strategies',
  'My positions, orders and P&L',
  'Research on stocks and sectors',
  'Writing and testing strategies',
]

const MEMORY_TOOLKIT = 'memory'

/**
 * Whether a bot opens its first chat on the setup card: one of the trader's
 * own bots, with no description and no instructions yet, that keeps its memory
 * tools (the tool it writes its profile with). The built-in bot is told what
 * to do in a chat instead. The server checks the same.
 */
export function offersSetup(bot: AnyBot | null): bot is Bot {
  if (bot === null || bot.id === null) return false
  if (bot.description?.trim() || bot.instructions?.trim()) return false
  return bot.toolkits === null || bot.toolkits.includes(MEMORY_TOOLKIT)
}
