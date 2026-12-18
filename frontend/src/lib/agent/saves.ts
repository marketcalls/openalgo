/** The bot's tools that save what the trader reads whole on the card before approving it. */
export const SAVE_TOOLS: ReadonlySet<string> = new Set([
  'save_python_strategy',
  'save_openscript',
  'save_flow',
])

export function isSaveTool(tool: string): boolean {
  return SAVE_TOOLS.has(tool)
}
