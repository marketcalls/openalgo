/**
 * A broker key typed in boxes: one box for most keys, one per value for a key
 * the broker reads as several values joined (5paisa's User Key, User ID and
 * Client Code). The page joins the boxes the way the broker reads them, so no
 * trader types the separator; the server checks the joined key again.
 */
import type { BrokerKeyField, BrokerKeyPart } from '@/api/broker-config'

/** How a broker reads the values of a key given in parts, in their order. */
export const KEY_PART_SEPARATOR = ':::'

/** What is typed in each box, by the box's draft name. */
export type KeyDrafts = Record<string, string>

/** The draft name of a key's box, or of one of its parts' boxes. */
export function draftName(field: BrokerKeyField, part?: number): string {
  return part === undefined ? field.key : `${field.key}.${part}`
}

function typedParts(field: BrokerKeyField, drafts: KeyDrafts): string[] {
  return (field.parts ?? []).map((_, i) => drafts[draftName(field, i)]?.trim() ?? '')
}

/**
 * What a key sends: its box, or its parts' boxes joined as the broker reads
 * them. Empty when nothing was typed, which keeps the saved key.
 */
export function typedKey(field: BrokerKeyField, drafts: KeyDrafts): string {
  if (!field.parts?.length) return drafts[draftName(field)]?.trim() ?? ''
  const parts = typedParts(field, drafts)
  return parts.some(Boolean) ? parts.join(KEY_PART_SEPARATOR) : ''
}

function named(parts: BrokerKeyPart[]): string {
  const labels = parts.map((p) => p.label)
  return labels.length > 1 ? `${labels.slice(0, -1).join(', ')} and ${labels.at(-1)}` : labels[0]
}

/** Why what is typed for a key given in parts cannot be saved, or null. */
export function partsProblem(
  field: BrokerKeyField,
  drafts: KeyDrafts,
  brokerName: string
): string | null {
  const parts = field.parts ?? []
  const typed = typedParts(field, drafts)
  if (!typed.some(Boolean)) return null
  const joined = parts.find((_, i) => typed[i].includes(KEY_PART_SEPARATOR))
  if (joined) return `Enter only the ${joined.label} in its box.`
  const empty = parts.filter((_, i) => !typed[i])
  if (empty.length === 0) return null
  return `Enter the ${named(empty)} too. ${brokerName} needs the ${named(parts)} together.`
}
