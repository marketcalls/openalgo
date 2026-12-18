/**
 * The web's two chart sync routes: the save and the summary
 * (docs/prd/chart-sync.md, "Web write path"). Session cookie and CSRF token
 * only: no API key and no `Authorization` header ever go with them.
 *
 * Neither call throws. A refusal comes back as `{ ok: false }` with its status
 * (0 for no answer at all), the server's `reason` when it gave one, and
 * whether the body was not JSON (the default proxy's own HTML 413 page), so
 * the caller decides what it means without parsing anything.
 */
import { fetchCSRFToken } from './client'

export type ChartSyncPartStatus = 'taken' | 'same' | 'kept' | 'too_large' | 'invalid' | 'absent'
export type ChartSyncRemovedReason =
  | 'evicted'
  | 'pruned_empty'
  | 'pruned_context'
  | 'dropped_context'
  | 'deleted_context'
  | 'mirror'

export interface ChartSyncSaveReply {
  store_id: string
  revision: number
  saved_at: string
  workspace: ChartSyncPartStatus
  preferences: ChartSyncPartStatus
  custom_ids: ChartSyncPartStatus
  taken: [string, string, string][]
  kept: [string, string, string][]
  skipped: { context: string; pane: string; instrument: string; reason: string }[]
  removed: { context: string; pane?: string; instrument?: string; reason: ChartSyncRemovedReason }[]
  removed_more: number
  removed_private: number
  removed_credentials: number
  devices_reading: boolean
}

export interface ChartSyncSummary {
  store_id: string
  revision: number
  saved_at: string | null
  writer_id: string | null
  devices_reading: boolean
  pruned_contexts: Record<string, string>
}

export type ChartSyncAnswer<T> =
  | { ok: true; data: T }
  | {
      ok: false
      /** The HTTP status, or 0 when the request got no answer. */
      status: number
      reason?: string
      message?: string
      /** The body was not JSON: a proxy's page, not the server's answer. */
      html?: boolean
    }

const STATE_URL = '/chart-sync/api/state'
const SUMMARY_URL = '/chart-sync/api/summary'

async function answer<T>(response: Response): Promise<ChartSyncAnswer<T>> {
  let body: unknown = null
  let html = false
  try {
    body = await response.json()
  } catch {
    html = true
  }
  const fields = (body && typeof body === 'object' ? body : {}) as {
    status?: unknown
    data?: unknown
    reason?: unknown
    message?: unknown
  }
  if (response.ok && fields.status === 'success' && fields.data && typeof fields.data === 'object')
    return { ok: true, data: fields.data as T }
  return {
    ok: false,
    status: response.ok ? 500 : response.status,
    ...(typeof fields.reason === 'string' ? { reason: fields.reason } : {}),
    ...(typeof fields.message === 'string' ? { message: fields.message } : {}),
    ...(html ? { html } : {}),
  }
}

/** A fresh form token, or null when none could be had. */
export async function chartSyncToken(): Promise<string | null> {
  try {
    const token = await fetchCSRFToken()
    return typeof token === 'string' && token ? token : null
  } catch {
    return null
  }
}

/** One save: `json` is the body as `splitRequests` serialised it. */
export async function putChartSyncState(
  json: string,
  csrfToken: string
): Promise<ChartSyncAnswer<ChartSyncSaveReply>> {
  try {
    const response = await fetch(STATE_URL, {
      method: 'PUT',
      credentials: 'same-origin',
      headers: {
        Accept: 'application/json',
        'Content-Type': 'application/json',
        'X-CSRFToken': csrfToken,
      },
      body: json,
    })
    return await answer<ChartSyncSaveReply>(response)
  } catch {
    return { ok: false, status: 0 }
  }
}

/** What the server holds now, read once per page load after a first run. */
export async function getChartSyncSummary(): Promise<ChartSyncAnswer<ChartSyncSummary>> {
  try {
    const response = await fetch(SUMMARY_URL, {
      credentials: 'same-origin',
      headers: { Accept: 'application/json' },
    })
    return await answer<ChartSyncSummary>(response)
  } catch {
    return { ok: false, status: 0 }
  }
}
