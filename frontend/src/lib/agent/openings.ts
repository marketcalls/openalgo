import type { MessageOrigin } from '@/api/agent'

const MARKERS: Record<MessageOrigin, string> = {
  check_back: '[Check back] ',
  routine: '[Routine] ',
  watch: '[Watch] ',
}

const OUTSIDE_OPEN = /^<outside_event[^>]*>\n?/
const OUTSIDE_CLOSE = /\n?<\/outside_event>$/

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
}

/** An opening split into its quiet line and what started it, without the block's own tags. */
export function openingParts(origin: MessageOrigin, content: string): OpeningParts {
  const text = openingLine(origin, content)
  const gap = text.indexOf('\n\n')
  if (gap < 0) return { line: text, detail: '' }
  const detail = text
    .slice(gap + 2)
    .replace(OUTSIDE_OPEN, '')
    .replace(OUTSIDE_CLOSE, '')
    .trim()
  return { line: text.slice(0, gap), detail }
}
