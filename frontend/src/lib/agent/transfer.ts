/**
 * The words and small rules the move-your-agent screens share: what each count
 * is called, how a bot's target travels through a select, and copying the
 * prompt.
 */

import type {
  TransferBotReview,
  TransferCount,
  TransferCountKind,
  TransferTarget,
} from '@/api/agentTransfer'

export const COUNT_LABELS: Record<TransferCountKind, [string, string]> = {
  facts: ['fact', 'facts'],
  skills: ['learned skill', 'learned skills'],
  routines: ['routine', 'routines'],
  watches: ['price watch', 'price watches'],
  calls: ['journal entry', 'journal entries'],
  chats: ['chat', 'chats'],
}

export const COUNT_ORDER: TransferCountKind[] = [
  'facts',
  'skills',
  'routines',
  'watches',
  'calls',
  'chats',
]

export function counted(count: number, [one, many]: [string, string]): string {
  return `${count.toLocaleString('en-IN')} ${count === 1 ? one : many}`
}

/** `3 facts added, 1 already here`, or null when the file has none of this kind. */
export function countLine(kind: TransferCountKind, count: TransferCount): string | null {
  if (count.added === 0 && count.skipped === 0) return null
  const label = COUNT_LABELS[kind]
  if (count.skipped === 0) return `${counted(count.added, label)} added`
  if (count.added === 0) return `${counted(count.skipped, label)} already here`
  return `${counted(count.added, label)} added, ${count.skipped.toLocaleString('en-IN')} already here`
}

/** A target as a select's value, and back. */
export function targetValue(target: TransferTarget): string {
  return typeof target === 'number' ? `bot:${target}` : target
}

export function targetFrom(value: string): TransferTarget {
  if (value.startsWith('bot:')) return Number(value.slice(4))
  return value === 'builtin' ? 'builtin' : 'new'
}

const FIELD_NAMES: Record<string, string> = {
  description: 'job',
  instructions: 'instructions',
  name: 'name',
  color: 'look',
  face_color: 'look',
  shape: 'look',
  toolkits: 'tools',
  connectors: 'connectors',
}
const EMPTY_FILLS = new Set(['description', 'instructions'])

function listed(fields: string[]): string {
  const named = [...new Set(fields.map((field) => FIELD_NAMES[field] ?? field))]
  return named.length < 2 ? named.join('') : `${named.slice(0, -1).join(', ')} and ${named.at(-1)}`
}

/** What a merge brings to the bot's own fields, or null when it keeps them all. */
export function fillLine(bot: TransferBotReview): string | null {
  const empty = bot.fills.filter((field) => EMPTY_FILLS.has(field))
  const asMade = bot.fills.filter((field) => !EMPTY_FILLS.has(field))
  const lines = []
  if (empty.length > 0) lines.push(`Fills its empty ${listed(empty)} from the file.`)
  if (asMade.length > 0) {
    lines.push(`Takes the file's ${listed(asMade)}, where its own are still as they came.`)
  }
  return lines.length > 0 ? lines.join(' ') : null
}

/** The file's switches that an import leaves off, for the trader to turn on themselves. */
export function switchesLeftOff(bot: TransferBotReview): string[] {
  const found: string[] = []
  const switches = bot.switches
  if (switches.may_trade === true) found.push('it may trade')
  if (Array.isArray(switches.skills) && switches.skills.length > 0) {
    found.push(
      `${switches.skills.length} uploaded ${switches.skills.length === 1 ? 'skill is' : 'skills are'} on`
    )
  }
  return found
}

/** Copy `text`; false when the browser refused. */
export async function copyText(text: string): Promise<boolean> {
  if (navigator.clipboard?.writeText) {
    try {
      await navigator.clipboard.writeText(text)
      return true
    } catch {
      return false
    }
  }
  const area = document.createElement('textarea')
  area.value = text
  area.setAttribute('readonly', '')
  area.style.position = 'fixed'
  area.style.opacity = '0'
  document.body.appendChild(area)
  area.select()
  try {
    return document.execCommand('copy')
  } catch {
    return false
  } finally {
    document.body.removeChild(area)
  }
}
