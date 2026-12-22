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
  opencode: 'OpenCode',
  antigravity: 'Antigravity',
  grok_build: 'Grok Build',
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

/** A run of a command's line as the card shows it: its own text, or one character that
 *  would hide or reorder text, written as an escape. */
export interface CommandPiece {
  /** Where it starts in its line, counted in characters. */
  at: number
  text: string
  escaped: boolean
}

/** Characters that are invisible or reorder the text around them. */
const UNSEEN = new Set([
  0x061c, 0x200b, 0x200c, 0x200d, 0x200e, 0x200f, 0x202a, 0x202b, 0x202c, 0x202d, 0x202e, 0x2060,
  0x2066, 0x2067, 0x2068, 0x2069, 0xfeff,
])

function shownAsEscape(code: number): boolean {
  return (code < 0x20 && code !== 0x09) || (code >= 0x7f && code < 0xa0) || UNSEEN.has(code)
}

function escapeOf(code: number): string {
  if (code === 0x0d) return '\\r'
  const hex = code.toString(16)
  return code < 0x100 ? `\\x${hex.padStart(2, '0')}` : `\\u${hex.padStart(4, '0')}`
}

/** A command's lines, each as pieces, with every hidden or reordering character escaped. */
export function commandLines(command: string): CommandPiece[][] {
  return command.split('\n').map((line) => {
    const pieces: CommandPiece[] = []
    let plain = ''
    let at = 0
    for (const char of line) {
      const code = char.codePointAt(0) ?? 0
      if (shownAsEscape(code)) {
        if (plain) pieces.push({ at: at - plain.length, text: plain, escaped: false })
        plain = ''
        pieces.push({ at, text: escapeOf(code), escaped: true })
      } else {
        plain += char
      }
      at += char.length
    }
    if (plain) pieces.push({ at: at - plain.length, text: plain, escaped: false })
    return pieces
  })
}

/** How long a command is, in words. */
export function commandSize(lines: number, characters: number): string {
  const counted = lines === 1 ? '1 line' : `${lines} lines`
  return `${counted}, ${characters === 1 ? '1 character' : `${characters} characters`}`
}
