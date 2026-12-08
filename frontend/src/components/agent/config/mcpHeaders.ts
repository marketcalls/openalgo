import type { McpSavedHeader } from '@/api/agentMcp'
import { gapIn, headerNameProblem, type PastedHeader, type PasteGap } from './mcpPaste'

export const MAX_HEADERS = 10

/** One header in the form. `value` is write-only: typed or pasted, sent once, never rendered. */
export interface HeaderDraft {
  id: number
  name: string
  value: string
  /** A value for this name is stored on the server; a blank `value` keeps it. */
  saved: boolean
  fingerprint: string | null
  gap?: PasteGap
  label?: string
  help?: string
}

let headerIds = 0

function nextId(): number {
  headerIds += 1
  return headerIds
}

export function newHeader(from: Partial<Omit<HeaderDraft, 'id'>> = {}): HeaderDraft {
  return { name: '', value: '', saved: false, fingerprint: null, ...from, id: nextId() }
}

export function headersFromPaste(headers: PastedHeader[]): HeaderDraft[] {
  return headers.map((header) =>
    newHeader({
      name: header.name,
      value: header.value,
      gap: header.gap,
      label: header.label,
      help: header.help,
    })
  )
}

export function headersFromSaved(headers: McpSavedHeader[]): HeaderDraft[] {
  return headers.map((header) =>
    newHeader({ name: header.name, saved: header.set, fingerprint: header.fingerprint })
  )
}

/** After a save: every named row is stored, its value forgotten, and its input remounted empty. */
export function headersAfterSave(
  rows: HeaderDraft[],
  saved: McpSavedHeader[] | undefined
): HeaderDraft[] {
  return rows
    .filter((row) => row.name.trim())
    .map((row) => {
      const name = row.name.trim()
      const match = saved?.find((header) => header.name.toLowerCase() === name.toLowerCase())
      return newHeader({ name, saved: true, fingerprint: match?.fingerprint ?? null })
    })
}

/** The value to send: what was typed, inside the text a pasted gap left around it. */
export function composedValue(row: HeaderDraft): string {
  const typed = row.value.trim()
  if (!typed) return ''
  return row.gap ? `${row.gap.before}${typed}${row.gap.after}` : typed
}

/** Why the rows cannot be saved, or null. */
export function headerRowsProblem(rows: HeaderDraft[]): string | null {
  const named = rows.filter((row) => row.name.trim() || row.value.trim())
  if (named.length > MAX_HEADERS) return `A connector can send at most ${MAX_HEADERS} headers.`
  const seen = new Set<string>()
  for (const row of named) {
    const name = row.name.trim()
    const nameProblem = headerNameProblem(name)
    if (nameProblem) return nameProblem
    const lower = name.toLowerCase()
    if (seen.has(lower)) return `${name} is listed twice. Keep one.`
    seen.add(lower)
    const value = composedValue(row)
    if (!value && !row.saved) return `Enter the value for ${name}.`
    if (value && gapIn(value))
      return `The value for ${name} still has a placeholder or variable in it. Type the real value.`
  }
  return null
}
