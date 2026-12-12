import type { MessageOrigin } from '@/api/agent'

const MARKERS: Record<MessageOrigin, string> = {
  check_back: '[Check back] ',
  code_run: '[Routine] ',
  routine: '[Routine] ',
  watch: '[Watch] ',
}

const OUTSIDE_OPEN = /^<outside_event[^>]*>\n?/
const OUTSIDE_CLOSE = /\n?<\/outside_event>$/
const OUTSIDE_SOURCE = /^<outside_event[^>]*\ssource="([^"]*)"/

/** The source of what a code run printed, which the thread shows open. */
export const CODE_OUTPUT = 'code'

export function isMessageOrigin(value: unknown): value is MessageOrigin {
  return typeof value === 'string' && Object.hasOwn(MARKERS, value)
}

/** A server-written opening as the thread shows it, without the marker the model reads. */
export function openingLine(origin: MessageOrigin, content: string): string {
  const marker = MARKERS[origin]
  return content.startsWith(marker) ? content.slice(marker.length) : content
}

export interface OpeningParts {
  /** The first paragraph, shown as the quiet line. */
  line: string
  /** What came after it, such as what a webhook caller sent; empty when nothing did. */
  detail: string
  /** Where the detail came from, such as `webhook` or {@link CODE_OUTPUT}; empty when unnamed. */
  source: string
}

/** An opening split into its quiet line and what started it, without the block's own tags. */
export function openingParts(origin: MessageOrigin, content: string): OpeningParts {
  const text = openingLine(origin, content)
  const gap = text.indexOf('\n\n')
  if (gap < 0) return { line: text, detail: '', source: '' }
  const rest = text.slice(gap + 2)
  const detail = rest.replace(OUTSIDE_OPEN, '').replace(OUTSIDE_CLOSE, '').trim()
  return { line: text.slice(0, gap), detail, source: OUTSIDE_SOURCE.exec(rest)?.[1] ?? '' }
}
