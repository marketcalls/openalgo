/**
 * The images, videos and audio clips a connector made, as the chat shows them.
 *
 * Security: the markdown renderer drops every image the model writes
 * (`Message.tsx`), because an image address is an exfiltration channel. Media
 * reaches the page only through `readMedia`, from a `media` frame or a stored
 * tool call, and it accepts nothing but a path on OpenAlgo's own media route,
 * then loads it from the same server the chat requests go to. The server
 * fetched the file from the connector's answer, checked it and serves it to the
 * chat's owner alone.
 */

import type { AgentMedia, ToolCall } from '@/api/agent'
import { API_BASE_URL } from './stream'

const MEDIA_ID = /^[A-Za-z0-9_-]{22}$/
const MEDIA_URL = /^\/agent\/api\/media\/\d+\/[A-Za-z0-9_-]{22}$/
const KINDS = new Set<AgentMedia['kind']>(['image', 'video', 'audio'])

/** Most items one tool call shows. */
export const MAX_MEDIA_PER_CALL = 24

const MAX_ALT_CHARS = 200

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

function readOne(value: unknown): AgentMedia | null {
  if (!isRecord(value)) return null
  const { id, kind, mime, alt, state, url, bytes, limit_bytes: limit } = value
  if (typeof id !== 'string' || !MEDIA_ID.test(id)) return null
  if (typeof kind !== 'string' || !KINDS.has(kind as AgentMedia['kind'])) return null
  const item: AgentMedia = {
    id,
    kind: kind as AgentMedia['kind'],
    mime: typeof mime === 'string' ? mime : '',
    alt: typeof alt === 'string' ? alt.slice(0, MAX_ALT_CHARS) : '',
    state: state === 'too_large' ? 'too_large' : 'ready',
    url: '',
    bytes: typeof bytes === 'number' && Number.isFinite(bytes) ? bytes : 0,
  }
  if (item.state === 'too_large') {
    return typeof limit === 'number' && Number.isFinite(limit)
      ? { ...item, limit_bytes: limit }
      : item
  }
  if (typeof url !== 'string' || !MEDIA_URL.test(url) || !url.endsWith(`/${id}`)) return null
  return { ...item, url: `${API_BASE_URL}${url}` }
}

/**
 * The items in a `media` frame or a stored call, each checked; anything else is dropped.
 *
 * @param value - The frame's `items`, or a stored call's `media`.
 * @returns At most {@link MAX_MEDIA_PER_CALL} items, each id once.
 */
export function readMedia(value: unknown): AgentMedia[] {
  if (!Array.isArray(value)) return []
  return mergeMedia(
    [],
    value.map(readOne).filter((item): item is AgentMedia => item !== null)
  )
}

/**
 * `current` with the items of `incoming` it does not have yet.
 *
 * @returns At most {@link MAX_MEDIA_PER_CALL} items, in arrival order.
 */
export function mergeMedia(
  current: readonly AgentMedia[],
  incoming: readonly AgentMedia[]
): AgentMedia[] {
  const seen = new Set(current.map((item) => item.id))
  const merged = [...current]
  for (const item of incoming) {
    if (merged.length >= MAX_MEDIA_PER_CALL) break
    if (seen.has(item.id)) continue
    seen.add(item.id)
    merged.push(item)
  }
  return merged
}

/**
 * Every item a turn's calls carried, each once, in call order: what shows under the answer.
 */
export function turnMedia(tools: readonly ToolCall[]): AgentMedia[] {
  const seen = new Set<string>()
  const items: AgentMedia[] = []
  for (const tool of tools) {
    for (const item of tool.media ?? []) {
      if (seen.has(item.id)) continue
      seen.add(item.id)
      items.push(item)
    }
  }
  return items
}

/** The word for an item in a sentence. */
export function mediaNoun(kind: AgentMedia['kind']): string {
  return kind === 'audio' ? 'audio clip' : kind
}

/** Where the browser saves an item from: the same file, sent as a download. */
export function downloadUrl(item: AgentMedia): string {
  return `${item.url}?download=1`
}

/** A size limit in whole megabytes, such as `20 MB`. */
export function formatLimit(bytes: number | undefined): string {
  if (typeof bytes !== 'number' || bytes <= 0) return 'the size limit'
  return `the ${Math.round(bytes / (1024 * 1024))} MB limit`
}
