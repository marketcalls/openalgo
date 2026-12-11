/** The levels a bot's commands run at, as the server names them. */
export type CommandLevel = 'ask' | 'auto' | 'full'

export const COMMAND_LEVELS: readonly CommandLevel[] = ['ask', 'auto', 'full']

export function isCommandLevel(value: unknown): value is CommandLevel {
  return COMMAND_LEVELS.some((level) => level === value)
}

const LEVEL_LABELS: Record<CommandLevel, string> = {
  ask: 'Ask for approval',
  auto: 'Approve for me',
  full: 'Full access',
}

/** A level in words; empty for one this page does not know. */
export function levelLabel(level: string): string {
  return isCommandLevel(level) ? LEVEL_LABELS[level] : ''
}

const ENGINE_LABELS: Record<string, string> = {
  api: 'API model',
  claude_code: 'Claude Code',
  codex: 'Codex',
}

/** The model kind a command ran on, in words; empty for one this page does not know. */
export function engineLabel(engine: string): string {
  return ENGINE_LABELS[engine] ?? ''
}

/** How long a command took, in words. */
export function durationLabel(ms: number | null): string {
  if (ms === null || !Number.isFinite(ms) || ms < 0) return ''
  if (ms < 1000) return `${Math.round(ms)} ms`
  const seconds = ms / 1000
  return seconds < 60 ? `${seconds.toFixed(1)} s` : `${Math.round(seconds / 60)} min`
}

const APPROVERS: Record<string, string> = {
  trader: 'You',
  saved: 'Saved command',
  level: 'Its level',
  denied: 'Nobody',
}

/** Who let a command run, in words. */
export function approverLabel(approvedBy: string | null): string {
  return (approvedBy && APPROVERS[approvedBy]) || 'Not recorded'
}
