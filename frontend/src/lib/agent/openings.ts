import type { MessageOrigin } from '@/api/agent'

const MARKERS: Record<MessageOrigin, string> = {
  check_back: '[Check back] ',
  routine: '[Routine] ',
  watch: '[Watch] ',
}

export function isMessageOrigin(value: unknown): value is MessageOrigin {
  return typeof value === 'string' && Object.hasOwn(MARKERS, value)
}

/** A server-written opening as the thread shows it, without the marker the model reads. */
export function openingLine(origin: MessageOrigin, content: string): string {
  const marker = MARKERS[origin]
  return content.startsWith(marker) ? content.slice(marker.length) : content
}
