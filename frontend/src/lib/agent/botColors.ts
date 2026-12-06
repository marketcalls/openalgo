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
