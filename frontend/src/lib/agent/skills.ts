/** "about 230 tokens" */
export function tokenCost(tokens: number): string {
  return `about ${tokens.toLocaleString('en-IN')} token${tokens === 1 ? '' : 's'}`
}

/** The address of a bot's Skills settings; null is the built-in bot. */
export function skillsSettingsPath(botId: number | null): string {
  return botId === null ? '/agent?settings=skills' : `/agent?bot=${botId}&settings=skills`
}
